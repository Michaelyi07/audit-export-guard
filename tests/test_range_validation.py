"""AC2: requests with a time range exceeding 31 days are rejected.

Boundary per the bid: exactly 31 days passes; 31 days plus 1 second is
rejected; missing reason -> REASON_REQUIRED; reversed range -> INVALID_RANGE;
rejections create no export row but are audited.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from tests.conftest import AUDITOR_A, count_rows, seed_events, submit_request


def _base() -> datetime:
    return datetime(2026, 11, 10, 9, 0, 0, tzinfo=timezone.utc)


def test_exactly_31_days_is_accepted(client, clean_state):
    seed_events(2)
    base = _base()
    response = submit_request(client, AUDITOR_A, from_dt=base, to_dt=base + timedelta(days=31))
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "pending"
    assert body["export_id"]
    assert body["audit_event_id"]


def test_31_days_plus_1_second_is_rejected(client, clean_state):
    base = _base()
    before = count_rows()
    response = submit_request(
        client, AUDITOR_A, from_dt=base, to_dt=base + timedelta(days=31, seconds=1)
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "RANGE_TOO_LONG"
    assert count_rows() == before  # no export row created


def test_40_days_is_rejected(client, clean_state):
    base = _base()
    response = submit_request(client, AUDITOR_A, from_dt=base, to_dt=base + timedelta(days=40))
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "RANGE_TOO_LONG"


def test_missing_reason_is_rejected(client, clean_state):
    base = _base()
    response = submit_request(client, AUDITOR_A, from_dt=base, to_dt=base + timedelta(days=5), reason="   ")
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "REASON_REQUIRED"


def test_reversed_range_is_rejected(client, clean_state):
    base = _base()
    response = submit_request(client, AUDITOR_A, from_dt=base + timedelta(days=5), to_dt=base)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_RANGE"


def test_rejection_is_audited(client, clean_state):
    import uuid as uuid_lib

    from app.db import SessionLocal
    from app.modules.audit.models import AuditEvent

    base = _base()
    response = submit_request(client, AUDITOR_A, from_dt=base, to_dt=base + timedelta(days=31, seconds=1))
    submission_id = response.json()["detail"]["submission_id"]

    session = SessionLocal()
    try:
        events = (
            session.query(AuditEvent)
            .filter(AuditEvent.event_type == "export_request_rejected")
            .all()
        )
    finally:
        session.close()
    assert len(events) == 1
    assert str(events[0].export_id) == submission_id
    assert events[0].actor_id == AUDITOR_A
    assert events[0].org_id == "00000000-0000-4000-8000-000000000001"
    del uuid_lib
