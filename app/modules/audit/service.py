"""Audit export service: submit validation, approval guard, worker enqueue,
audit events for request / approval / download / denial."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy.orm import Session

from app.integrations.iam import Identity, is_reviewer
from .models import AuditEvent, ExportRequest
from .tokens import consume_token, issue_token
from .worker import generate_and_store

MAX_RANGE_SECONDS = 31 * 24 * 3600


def write_event(
    session: Session,
    *,
    org_id: str,
    site_id: str,
    actor_id: str,
    event_type: str,
    export_id: uuid.UUID,
    detail: dict[str, object],
    created_by: str | None = None,
) -> AuditEvent:
    event = AuditEvent(
        org_id=org_id,
        site_id=site_id,
        created_by=created_by or actor_id,
        event_type=event_type,
        actor_id=actor_id,
        export_id=export_id,
        detail=json.dumps(detail, ensure_ascii=False),
    )
    session.add(event)
    session.flush()  # materialize event.id so callers can link it immediately
    return event


def request_payload(request: ExportRequest) -> dict[str, object]:
    return {
        "export_id": str(request.id),
        "org_id": request.org_id,
        "site_id": request.site_id,
        "requester_id": request.requester_id,
        "approver_id": request.approver_id,
        "status": request.status,
        "time_from": request.time_from.isoformat(),
        "time_to": request.time_to.isoformat(),
        "reason": request.reason,
        "object_key": request.object_key,
        "issued_at": request.issued_at.isoformat() if request.issued_at else None,
        "remaining": request.remaining,
        "audit_event_id": str(request.audit_event_id) if request.audit_event_id else None,
    }


def submit_request(
    session: Session,
    background: BackgroundTasks,
    identity: Identity,
    org_id: str,
    site_id: str,
    time_from: datetime,
    time_to: datetime,
    reason: str | None,
) -> dict[str, object]:
    """Validate and record an export request; rejections are audited too."""
    now = datetime.now(timezone.utc)
    submission_uuid = uuid.uuid4()

    def reject(code: str) -> dict[str, object]:
        write_event(
            session,
            org_id=org_id,
            site_id=site_id,
            actor_id=identity.user_id,
            event_type="export_request_rejected",
            export_id=submission_uuid,
            detail={"code": code, "submission_id": str(submission_uuid)},
        )
        session.commit()
        raise HTTPException(status_code=422, detail={"code": code, "submission_id": str(submission_uuid)})

    if not isinstance(reason, str) or not reason.strip():
        reject("REASON_REQUIRED")
    if time_to < time_from:
        reject("INVALID_RANGE")
    if (time_to - time_from).total_seconds() > MAX_RANGE_SECONDS:
        reject("RANGE_TOO_LONG")

    request = ExportRequest(
        org_id=org_id,
        site_id=site_id,
        created_by=identity.user_id,
        requester_id=identity.user_id,
        status="pending",
        time_from=time_from,
        time_to=time_to,
        reason=reason.strip(),
    )
    session.add(request)
    session.flush()
    event = write_event(
        session,
        org_id=org_id,
        site_id=site_id,
        actor_id=identity.user_id,
        event_type="export_request_submitted",
        export_id=request.id,
        detail={"reason": request.reason},
    )
    request.audit_event_id = event.id
    session.commit()
    del background  # kept for symmetry; the worker is enqueued at approval
    return request_payload(request)


def approve_request(session: Session, background: BackgroundTasks, export_id: str, approver: Identity) -> dict[str, object]:
    request = session.get(ExportRequest, uuid.UUID(export_id))
    if request is None or request.deleted_at is not None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND"})

    # Only another auditor or a system administrator may approve (S2-IAM
    # data scoping; fail closed for any other role).
    if not is_reviewer(approver):
        raise HTTPException(status_code=403, detail={"code": "IDENTITY_DENIED", "reason": "role may not approve"})

    # Separation of duties: the approver must not be the requester, whatever
    # their role (a sysadmin approving their own request is denied too).
    if approver.user_id == request.requester_id:
        write_event(
            session,
            org_id=request.org_id,
            site_id=request.site_id,
            actor_id=approver.user_id,
            event_type="export_approval_denied",
            export_id=request.id,
            detail={"code": "SELF_APPROVAL_DENIED"},
        )
        session.commit()
        raise HTTPException(status_code=403, detail={"code": "SELF_APPROVAL_DENIED"})

    if request.status != "pending":
        raise HTTPException(status_code=409, detail={"code": "NOT_PENDING", "status": request.status})

    request.status = "approved"
    request.approver_id = approver.user_id
    event = write_event(
        session,
        org_id=request.org_id,
        site_id=request.site_id,
        actor_id=approver.user_id,
        event_type="export_request_approved",
        export_id=request.id,
        detail={"approver_role": approver.role},
    )
    request.audit_event_id = event.id
    session.commit()

    # Async generation: the worker renders the watermarked CSV, stores it in
    # the private bucket and issues the Redis download token.
    from app.db import SessionLocal

    background.add_task(
        _run_worker,
        str(request.id),
        request.requester_id,
        request.time_from,
        request.time_to,
        SessionLocal,
    )
    return request_payload(request)


def _run_worker(export_id: str, requester_id: str, time_from: datetime, time_to: datetime, session_factory) -> None:
    from .tokens import download_limit

    object_key, issued_at = generate_and_store(export_id, requester_id, time_from, time_to, session_factory)
    token, _ = issue_token(export_id)
    with session_factory() as session:
        request = session.get(ExportRequest, uuid.UUID(export_id))
        if request is None:
            return
        request.object_key = object_key
        request.issued_at = issued_at
        request.remaining = download_limit()
        event = write_event(
            session,
            org_id=request.org_id,
            site_id=request.site_id,
            actor_id="system",
            event_type="export_link_issued",
            export_id=request.id,
            # The issued token is recorded on the audit trail: link issuance
            # is itself an auditable act, and the value enables exactly the
            # contracted 3 downloads within the TTL.
            detail={"object_key": object_key, "token": token},
        )
        request.audit_event_id = event.id
        session.commit()


def get_download(session: Session, export_id: str, token: str, requester_hint: str) -> tuple[bytes, dict[str, str]]:
    """Consume one token slot atomically; denials and downloads are audited.

    Order of checks: the export row is resolved first (404 touches no token
    and consumes nothing); a valid token whose export does not match the
    requested export is refunded so a mismatched attempt never burns quota.
    """
    from app.integrations import object_storage
    from app.modules.audit.tokens import refund_token

    if not _is_uuid(export_id):
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND"})
    request = session.get(ExportRequest, uuid.UUID(export_id))
    if request is None or request.deleted_at is not None:
        # Unknown export: no token consumption, no quota burn. There is no
        # export context to attach an audit event to; the denial of an
        # existing export is audited below.
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND"})

    allowed, token_export_id, denial = consume_token(token)

    if allowed and token_export_id != str(request.id):
        # The token belongs to a different export: refund the slot and deny.
        refund_token(token)
        allowed, token_export_id, denial = False, None, "token_export_mismatch"

    if not allowed:
        write_event(
            session,
            org_id=request.org_id,
            site_id=request.site_id,
            actor_id=requester_hint or "unknown",
            event_type="export_download_denied",
            export_id=request.id,
            detail={"reason": denial if not token_export_id else denial},
        )
        session.commit()
        raise HTTPException(status_code=410, detail={"code": "LINK_EXPIRED", "reason": denial})

    content = object_storage.get(request.object_key or "")
    if content is None:
        # Object gone from the bucket: refund the consumed slot and report.
        refund_token(token)
        raise HTTPException(status_code=404, detail={"code": "OBJECT_NOT_FOUND"})

    request.remaining = max(0, (request.remaining or 0) - 1)
    write_event(
        session,
        org_id=request.org_id,
        site_id=request.site_id,
        actor_id=requester_hint or "unknown",
        event_type="export_downloaded",
        export_id=request.id,
        detail={"object_key": request.object_key, "remaining_after": request.remaining},
    )
    session.commit()
    headers = {
        "Content-Disposition": f'attachment; filename="{request.object_key}"',
        "X-Remaining-Downloads": str(request.remaining),
    }
    return content, headers


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
        return True
    except (ValueError, AttributeError, TypeError):
        return False
