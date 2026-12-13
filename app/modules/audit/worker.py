"""Async CSV generation with watermarks.

Order: upon approval, a CSV is generated asynchronously, the filename and
each page's footer bearing a watermark of the requester and timestamp,
stored in private object storage.

- Filename watermark: audit-export-<export_id short>-<requester short>-<timestamp>.csv
- Page footers: a CSV has no intrinsic pages, so the export is rendered in
  fixed pages of PAGE_SIZE data rows; between pages (and after the final
  page) a footer comment line is inserted carrying the requester and the
  export timestamp. Every page therefore carries the watermark.
- The audit rows within the requested time range come from audit_events
  (fictional seed data in tests; the real source is the audit-log table of
  this same module family).
"""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone

from app.integrations import object_storage
from .models import AuditEvent

PAGE_SIZE = 50


def build_filename(export_id: str, requester_id: str, exported_at: datetime) -> str:
    stamp = exported_at.strftime("%Y%m%dT%H%M%SZ")
    return f"audit-export-{export_id[:8]}-{requester_id[:8]}-{stamp}.csv"


def footer_line(requester_id: str, exported_at: datetime) -> str:
    return f"# WATERMARK requester={requester_id} exported_at={exported_at.isoformat()}"


def render_csv(requester_id: str, exported_at: datetime, events: list[AuditEvent]) -> bytes:
    """Render audit events as paginated CSV with a watermark footer per page."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["event_id", "event_type", "actor_id", "occurred_at", "detail"])
    for index, event in enumerate(events, start=1):
        writer.writerow(
            [str(event.id), event.event_type, event.actor_id, event.created_at.isoformat(), event.detail]
        )
        if index % PAGE_SIZE == 0:
            writer.writerow([footer_line(requester_id, exported_at)])
    writer.writerow([footer_line(requester_id, exported_at)])
    return buffer.getvalue().encode("utf-8")


def generate_and_store(
    export_id: str,
    requester_id: str,
    time_from: datetime,
    time_to: datetime,
    session_factory,
) -> tuple[str, datetime]:
    """Worker body: render the CSV for the requested range, store it in the
    private bucket, return (object_key, exported_at)."""
    exported_at = datetime.now(timezone.utc)
    with session_factory() as session:
        events = (
            session.query(AuditEvent)
            .filter(
                AuditEvent.deleted_at.is_(None),
                AuditEvent.created_at >= time_from,
                AuditEvent.created_at <= time_to,
            )
            .order_by(AuditEvent.created_at.asc())
            .all()
        )
        content = render_csv(requester_id, exported_at, events)
    object_key = build_filename(export_id, requester_id, exported_at)
    object_storage.put(object_key, content)
    return object_key, exported_at
