"""Audit export routes.

- POST /api/audit/exports                          (submit request)
- POST /api/audit/exports/{id}/approve             (reviewer approval)
- GET  /api/audit/exports/{id}/download?token=...  (token-gated CSV)

Identity comes from the S2-IAM stub headers (X-User-Id; role resolved from
the stub directory) and fails closed.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Response

from app.db import session_scope
from app.integrations.iam import IdentityDeniedError, resolve_identity
from .service import approve_request, get_download, submit_request

router = APIRouter(prefix="/api/audit", tags=["audit"])


def _identity(x_user_id: str | None) -> object:
    try:
        return resolve_identity(x_user_id, None)
    except IdentityDeniedError as exc:
        raise HTTPException(status_code=403, detail={"code": "IDENTITY_DENIED", "reason": str(exc)}) from exc


@router.post("/exports")
def submit_export(
    background: BackgroundTasks,
    payload: dict,
    x_user_id: str | None = Header(default=None),
    x_org_id: str | None = Header(default=None),
    x_site_id: str | None = Header(default=None),
) -> Response:
    identity = _identity(x_user_id)
    time_from = _parse_dt(payload.get("time_from"))
    time_to = _parse_dt(payload.get("time_to"))
    with session_scope() as session:
        body = submit_request(
            session,
            background,
            identity,  # type: ignore[arg-type]
            org_id=x_org_id or "00000000-0000-4000-8000-000000000001",
            site_id=x_site_id or "00000000-0000-4000-8000-000000000002",
            time_from=time_from,
            time_to=time_to,
            reason=payload.get("reason"),
        )
        return Response(content=json.dumps(body), media_type="application/json", status_code=200)


@router.post("/exports/{export_id}/approve")
def approve_export(
    background: BackgroundTasks,
    export_id: str,
    x_user_id: str | None = Header(default=None),
) -> Response:
    identity = _identity(x_user_id)
    with session_scope() as session:
        body = approve_request(session, background, export_id, identity)  # type: ignore[arg-type]
        return Response(content=json.dumps(body), media_type="application/json")


@router.get("/exports/{export_id}/download")
def download_export(
    export_id: str,
    token: str,
    x_user_id: str | None = Header(default=None),
) -> Response:
    identity = _identity(x_user_id)
    with session_scope() as session:
        content, headers = get_download(session, export_id, token, identity.user_id)  # type: ignore[arg-type]
        return Response(content=content, media_type="text/csv", headers=headers)


def _parse_dt(value: object) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise HTTPException(status_code=422, detail={"code": "INVALID_RANGE", "reason": "time_from/time_to required"})
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "INVALID_RANGE", "reason": "bad timestamp"}) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.UTC)
    return parsed
