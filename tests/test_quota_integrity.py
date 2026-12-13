"""Quota integrity and role guard (review-driven hardening).

- A download attempt whose token belongs to a different export is denied
  410 AND refunded: the wrong-export attempt never burns the quota.
- A download attempt on an unknown export returns 404 without touching the
  token (the requester's quota stays intact).
- Approval by a non-reviewer role (viewer) fails closed with 403.
"""

from __future__ import annotations

import uuid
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
from app.integrations.iam import MOCK_USERS

VIEWER = next(uid for uid, role in MOCK_USERS.items() if role == "viewer")


def _two_exports(client):
    now = datetime.now(timezone.utc)
    ids = []
    for _ in range(2):
        seed_events(5, base=now - timedelta(days=6))
        response = submit_request(
            client, AUDITOR_A, from_dt=now - timedelta(days=7), to_dt=now, reason="quota integrity case"
        )
        export_id = response.json()["export_id"]
        assert approve(client, export_id, AUDITOR_B).status_code == 200
        ids.append((export_id, wait_for_link(export_id)))
    return ids


def test_wrong_export_token_is_denied_without_burning_quota(client, clean_state):
    (export_a, token_a), (export_b, _token_b) = _two_exports(client)

    # Use export A's token against export B -> 410, and B's quota untouched.
    wrong = client.get(
        f"/api/audit/exports/{export_b}/download", params={"token": token_a}, headers={"X-User-Id": AUDITOR_A}
    )
    assert wrong.status_code == 410
    assert wrong.json()["detail"]["code"] == "LINK_EXPIRED"
    row_b = request_row(export_b)
    assert row_b.remaining == 3  # nothing burned by the mismatched attempt

    # Export B can still be downloaded its full contracted 3 times.
    ok = [
        client.get(
            f"/api/audit/exports/{export_b}/download", params={"token": _token_b}, headers={"X-User-Id": AUDITOR_A}
        ).status_code
        for _ in range(3)
    ]
    assert ok == [200, 200, 200]


def test_unknown_export_download_returns_404_without_touching_token(client, clean_state):
    (export_a, token_a), _ = _two_exports(client)
    unknown_id = uuid.uuid4()

    response = client.get(
        f"/api/audit/exports/{unknown_id}/download", params={"token": token_a}, headers={"X-User-Id": AUDITOR_A}
    )
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "NOT_FOUND"

    # Export A's quota is fully intact afterwards.
    ok = [
        client.get(
            f"/api/audit/exports/{export_a}/download", params={"token": token_a}, headers={"X-User-Id": AUDITOR_A}
        ).status_code
        for _ in range(3)
    ]
    assert ok == [200, 200, 200]
    assert request_row(export_a).remaining == 0


def test_non_reviewer_role_cannot_approve(client, clean_state):
    now = datetime.now(timezone.utc)
    seed_events(2, base=now - timedelta(days=6))
    response = submit_request(client, AUDITOR_A, from_dt=now - timedelta(days=7), to_dt=now)
    export_id = response.json()["export_id"]

    approval = client.post(
        f"/api/audit/exports/{export_id}/approve", headers={"X-User-Id": VIEWER}
    )
    assert approval.status_code == 403
    assert approval.json()["detail"]["code"] == "IDENTITY_DENIED"
    assert request_row(export_id).status == "pending"
