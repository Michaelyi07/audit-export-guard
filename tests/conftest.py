"""Shared fixtures.

Environment (all configuration via environment variables, per programme
convention): a real PostgreSQL 16 (migrations via alembic upgrade head) and
a real Redis on a dedicated port. AUDIT_LINK_TTL_SECONDS is set to 6 so the
15-minute expiry behaviour can be exercised in real time without waiting
quarter of an hour; the production default is 900.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:5434/audit_test")
os.environ.setdefault("AUDIT_REDIS_URL", "redis://127.0.0.1:6390/1")
os.environ.setdefault("AUDIT_DOWNLOAD_LIMIT", "3")
# AUDIT_LINK_TTL_SECONDS is NOT fixed here: the TTL-expiry test overrides it
# per test (monkeypatch) while all other tests run with the production
# default (900s), keeping the parallel-download test robust on slow boxes.
_storage_dir = tempfile.mkdtemp(prefix="audit-bucket-")
os.environ["AUDIT_STORAGE_DIR"] = _storage_dir

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
import pytest  # noqa: E402
import redis as redis_lib  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.db import engine, SessionLocal  # noqa: E402
from app.main import create_app  # noqa: E402
from app.modules.audit.models import AuditEvent, ExportRequest  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]

# Fictional identities from the S2-IAM mock directory (app/integrations/iam.py)
AUDITOR_A = "11111111-aaaa-4111-8111-111111111111"
AUDITOR_B = "22222222-bbbb-4222-8222-222222222222"
SYSADMIN = "33333333-cccc-4333-8333-333333333333"
UNKNOWN = "99999999-dead-4999-8999-999999999999"
ORG = "00000000-0000-4000-8000-000000000001"
SITE = "00000000-0000-4000-8000-000000000002"


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    shutil.rmtree(_storage_dir, ignore_errors=True)


def _apply_migrations() -> None:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "alembic"))
    command.upgrade(cfg, "head")


@pytest.fixture(scope="session")
def migrated_database():
    _apply_migrations()
    yield


@pytest.fixture()
def clean_state(migrated_database):
    yield
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE TABLE audit_events, audit_export_requests CASCADE"))
    client = redis_lib.Redis.from_url(os.environ["AUDIT_REDIS_URL"], decode_responses=True)
    client.flushdb()


@pytest.fixture()
def client():
    return TestClient(create_app())


def seed_events(count: int, *, base: datetime | None = None) -> None:
    """Fictional audit events inside the request range so the CSV has rows."""
    base = base or datetime(2026, 11, 1, 8, 0, 0, tzinfo=timezone.utc)
    session = SessionLocal()
    try:
        for i in range(count):
            session.add(
                AuditEvent(
                    org_id=ORG,
                    site_id=SITE,
                    created_by=AUDITOR_A,
                    event_type="fixture_event",
                    actor_id=AUDITOR_B,
                    export_id=uuid.uuid4(),
                    detail=json.dumps({"seq": i}),
                    created_at=base + timedelta(minutes=i),
                )
            )
        session.commit()
    finally:
        session.close()


def submit_request(client: TestClient, requester: str, *, from_dt: datetime, to_dt: datetime, reason: str = "compliance review"):
    return client.post(
        "/api/audit/exports",
        headers={"X-User-Id": requester},
        json={
            "time_from": from_dt.isoformat(),
            "time_to": to_dt.isoformat(),
            "reason": reason,
        },
    )


def approve(client: TestClient, export_id: str, approver: str):
    return client.post(f"/api/audit/exports/{export_id}/approve", headers={"X-User-Id": approver})


def latest_token(export_id: str) -> str | None:
    """Read the token recorded on the export_link_issued audit event."""
    session = SessionLocal()
    try:
        event = (
            session.query(AuditEvent)
            .filter(AuditEvent.export_id == uuid.UUID(export_id), AuditEvent.event_type == "export_link_issued")
            .order_by(AuditEvent.created_at.desc())
            .first()
        )
        if event is None:
            return None
        return json.loads(event.detail).get("token")
    finally:
        session.close()


def wait_for_link(export_id: str, timeout_s: float = 6.0) -> str:
    """Poll for the async worker's issued token (real async, bounded wait)."""
    import time

    deadline = time.time() + timeout_s
    while time.time() < deadline:
        token = latest_token(export_id)
        if token:
            return token
        time.sleep(0.15)
    raise TimeoutError(f"no export_link_issued audit event for {export_id} within {timeout_s}s")


def request_row(export_id: str) -> ExportRequest | None:
    session = SessionLocal()
    try:
        return session.get(ExportRequest, uuid.UUID(export_id))
    finally:
        session.close()


def count_rows() -> int:
    session = SessionLocal()
    try:
        return session.query(ExportRequest).count()
    finally:
        session.close()
