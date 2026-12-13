"""SQLAlchemy 2 models for the audit export module.

Unified technical conventions: every business table carries, verbatim,
id (UUID), org_id, site_id, created_at, created_by, updated_at,
deleted_at (soft delete). The order's field list (export_id, org_id,
site_id, requester_id, approver_id, status, time_from, time_to, reason,
object_key, issued_at, remaining, audit_event_id) is mirrored one-for-one
in the request table columns and the API payloads (export_id and
audit_event_id are the API names for the row id and the related audit
event).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import BigInteger, DateTime, Integer, String, Text, Uuid
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> uuid.UUID:
    return uuid.uuid4()


class Base(DeclarativeBase):
    pass


class TimestampedMixin:
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    org_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    site_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ExportRequest(TimestampedMixin, Base):
    """One audit-record export request and its lifecycle."""

    __tablename__ = "audit_export_requests"

    requester_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    approver_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # pending | approved | rejected (withdrawn is reserved for the
    # withdrawal entry point owned by another ticket; approving any
    # non-pending request returns 409)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    time_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    time_to: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    object_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    remaining: Mapped[int | None] = mapped_column(Integer, nullable=True)
    audit_event_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)


class AuditEvent(TimestampedMixin, Base):
    """Immutable audit trail for request / approval / download events."""

    __tablename__ = "audit_events"

    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    actor_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    export_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    detail: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    sequence: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
