"""AC3: the download link expires after the 4th access (3-download limit)
or after 15 minutes (exercised in real time with AUDIT_LINK_TTL_SECONDS=6).

Also covers: parallel downloads (5 attempts -> exactly 3 successes),
watermarks on filename and page footers, and audit records for
request / approval / download / denial.
"""

from __future__ import annotations

import io
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from tests.conftest import (
    AUDITOR_A,
    AUDITOR_B,
    approve,
    request_row,
    seed_events,
    submit_request,
    wait_for_link,
)


def _approved_export(client, *, event_count: int = 5):
    now = datetime.now(timezone.utc)
    # seed inside the requested range (now-7d .. now) so the CSV has rows
    seed_events(event_count, base=now - timedelta(days=6))
    response = submit_request(
        client, AUDITOR_A, from_dt=now - timedelta(days=7), to_dt=now, reason="quarterly compliance"
    )
    assert response.status_code == 200
    export_id = response.json()["export_id"]
    approval = approve(client, export_id, AUDITOR_B)
    assert approval.status_code == 200
    token = wait_for_link(export_id)
    return export_id, token


def test_download_expires_after_3_successes(client, clean_state):
    export_id, token = _approved_export(client)

    seen = []
    for _ in range(3):
        response = client.get(
            f"/api/audit/exports/{export_id}/download", params={"token": token}, headers={"X-User-Id": AUDITOR_A}
        )
        seen.append(response.status_code)
    assert seen == [200, 200, 200]

    fourth = client.get(
        f"/api/audit/exports/{export_id}/download", params={"token": token}, headers={"X-User-Id": AUDITOR_A}
    )
    assert fourth.status_code == 410
    assert fourth.json()["detail"]["code"] == "LINK_EXPIRED"
    assert fourth.json()["detail"]["reason"] == "limit_exhausted"
    # denied attempts do not consume anything further
    fifth = client.get(
        f"/api/audit/exports/{export_id}/download", params={"token": token}, headers={"X-User-Id": AUDITOR_A}
    )
    assert fifth.status_code == 410


def test_five_parallel_attempts_yield_exactly_3_successes(client, clean_state):
    export_id, token = _approved_export(client, event_count=10)

    def attempt(_):
        return client.get(
            f"/api/audit/exports/{export_id}/download", params={"token": token}, headers={"X-User-Id": AUDITOR_B}
        ).status_code

    with ThreadPoolExecutor(max_workers=5) as pool:
        codes = list(pool.map(attempt, range(5)))

    assert codes.count(200) == 3, codes
    assert codes.count(410) == 2, codes
    row = request_row(export_id)
    assert row.remaining == 0


def test_link_expires_after_ttl(client, clean_state, monkeypatch):
    """Real TTL expiry: the token is issued with a short configured TTL
    (environment override, production default 900s = 15 minutes); once the
    Redis key expires the link returns 410 even with downloads remaining."""
    monkeypatch.setenv("AUDIT_LINK_TTL_SECONDS", "2")
    export_id, token = _approved_export(client)
    row = request_row(export_id)
    assert row.remaining == 3  # untouched before any download

    time.sleep(2.3)  # let the Redis key expire

    response = client.get(
        f"/api/audit/exports/{export_id}/download", params={"token": token}, headers={"X-User-Id": AUDITOR_A}
    )
    assert response.status_code == 410
    assert response.json()["detail"]["reason"] == "expired"


def test_watermark_on_filename_and_page_footers(client, clean_state):
    # 120 events -> pages of 50 -> footers after row 50, row 100, and the
    # final footer: 3 footer lines in total.
    export_id, token = _approved_export(client, event_count=120)

    response = client.get(
        f"/api/audit/exports/{export_id}/download", params={"token": token}, headers={"X-User-Id": AUDITOR_A}
    )
    assert response.status_code == 200

    disposition = response.headers["Content-Disposition"]
    requester_short = AUDITOR_A[:8]
    assert requester_short in disposition
    assert "audit-export-" in disposition
    assert disposition.endswith('.csv"')

    text = response.content.decode("utf-8")
    footers = [line for line in text.splitlines() if line.startswith("# WATERMARK")]
    assert len(footers) == 3, footers  # one per page + final
    for footer in footers:
        assert f"requester={AUDITOR_A}" in footer
        assert "exported_at=" in footer


def test_audit_records_for_request_approval_and_download(client, clean_state):
    import uuid as uuid_lib

    from app.db import SessionLocal
    from app.modules.audit.models import AuditEvent

    export_id, token = _approved_export(client)
    dl = client.get(
        f"/api/audit/exports/{export_id}/download", params={"token": token}, headers={"X-User-Id": AUDITOR_A}
    )
    assert dl.status_code == 200

    session = SessionLocal()
    try:
        types = {
            e.event_type
            for e in session.query(AuditEvent)
            .filter(AuditEvent.export_id == uuid_lib.UUID(export_id))
            .all()
        }
    finally:
        session.close()
    assert {"export_request_submitted", "export_request_approved", "export_downloaded"} <= types

    denied = client.get(
        f"/api/audit/exports/{export_id}/download", params={"token": "nonexistent"}, headers={"X-User-Id": AUDITOR_A}
    )
    assert denied.status_code == 410
    session = SessionLocal()
    try:
        denial_events = (
            session.query(AuditEvent)
            .filter(AuditEvent.export_id == uuid_lib.UUID(export_id), AuditEvent.event_type == "export_download_denied")
            .all()
        )
    finally:
        session.close()
    assert len(denial_events) == 1
