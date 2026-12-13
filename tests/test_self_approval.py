"""AC1: applicant approving their own request returns 403."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from tests.conftest import (
    AUDITOR_A,
    AUDITOR_B,
    ORG,
    SITE,
    SYSADMIN,
    UNKNOWN,
    approve,
    request_row,
    seed_events,
    submit_request,
)
from app.modules.audit.models import AuditEvent
from app.db import SessionLocal
import uuid


def _pending_request(client):
    seed_events(3)
    now = datetime.now(timezone.utc)
    response = submit_request(client, AUDITOR_A, from_dt=now - timedelta(days=7), to_dt=now)
    assert response.status_code == 200
    return response.json()["export_id"]


def _events_of_type(export_id: str, event_type: str) -> list[AuditEvent]:
    session = SessionLocal()
    try:
        return (
            session.query(AuditEvent)
            .filter(AuditEvent.export_id == uuid.UUID(export_id), AuditEvent.event_type == event_type)
            .all()
        )
    finally:
        session.close()


def test_applicant_approving_own_request_returns_403(client, clean_state):
    export_id = _pending_request(client)

    response = approve(client, export_id, AUDITOR_A)  # requester approves self

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "SELF_APPROVAL_DENIED"
    row = request_row(export_id)
    assert row is not None and row.status == "pending"  # status unchanged
    assert row.approver_id is None  # no approval recorded
    assert len(_events_of_type(export_id, "export_request_approved")) == 0
    # the denial itself is audited
    assert len(_events_of_type(export_id, "export_approval_denied")) == 1


def test_sysadmin_approving_own_request_also_403(client, clean_state):
    seed_events(2)
    now = datetime.now(timezone.utc)
    response = submit_request(client, SYSADMIN, from_dt=now - timedelta(days=2), to_dt=now)
    export_id = response.json()["export_id"]

    response = approve(client, export_id, SYSADMIN)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "SELF_APPROVAL_DENIED"
    assert request_row(export_id).status == "pending"


def test_another_auditor_can_approve(client, clean_state):
    export_id = _pending_request(client)

    response = approve(client, export_id, AUDITOR_B)
    assert response.status_code == 200
    row = request_row(export_id)
    assert row.status == "approved"
    assert row.approver_id == AUDITOR_B
    assert len(_events_of_type(export_id, "export_request_approved")) == 1


def test_sysadmin_other_than_requester_can_approve(client, clean_state):
    export_id = _pending_request(client)
    response = approve(client, export_id, SYSADMIN)
    assert response.status_code == 200
    assert request_row(export_id).status == "approved"


def test_unknown_or_missing_identity_fails_closed(client, clean_state):
    export_id = _pending_request(client)

    unknown = client.post(f"/api/audit/exports/{export_id}/approve", headers={"X-User-Id": UNKNOWN})
    assert unknown.status_code == 403
    assert unknown.json()["detail"]["code"] == "IDENTITY_DENIED"

    missing = client.post(f"/api/audit/exports/{export_id}/approve")
    assert missing.status_code == 403

    assert request_row(export_id).status == "pending"


def test_non_pending_request_cannot_be_approved(client, clean_state):
    export_id = _pending_request(client)
    assert approve(client, export_id, AUDITOR_B).status_code == 200

    again = approve(client, export_id, AUDITOR_A)  # wrong: self, but also non-pending
    assert again.status_code == 403  # separation of duties checked first

    third_party = approve(client, export_id, SYSADMIN)
    assert third_party.status_code == 409
    assert third_party.json()["detail"]["code"] == "NOT_PENDING"
