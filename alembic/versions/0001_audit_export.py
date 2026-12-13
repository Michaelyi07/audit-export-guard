"""Initial schema for the audit export module.

Unified columns on every business table, verbatim: id (UUID), org_id,
site_id, created_at, created_by, updated_at, deleted_at (soft delete).
The order's field list for the export request (export_id, org_id, site_id,
requester_id, approver_id, status, time_from, time_to, reason, object_key,
issued_at, remaining, audit_event_id) is mirrored: export_id and
audit_event_id are the API names of the row id and the linked audit event.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0001_audit_export"
down_revision = None
branch_labels = None
depends_on = None


def _unified_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("org_id", sa.String(length=36), nullable=False, index=True),
        sa.Column("site_id", sa.String(length=36), nullable=False, index=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=36), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    ]


def upgrade() -> None:
    op.create_table(
        "audit_export_requests",
        *_unified_columns(),
        sa.Column("requester_id", sa.String(length=36), nullable=False, index=True),
        sa.Column("approver_id", sa.String(length=36), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("time_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("time_to", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("object_key", sa.String(length=255), nullable=True),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("remaining", sa.Integer(), nullable=True),
        sa.Column("audit_event_id", sa.Uuid(), nullable=True),
    )
    op.create_table(
        "audit_events",
        *_unified_columns(),
        sa.Column("event_type", sa.String(length=64), nullable=False, index=True),
        sa.Column("actor_id", sa.String(length=36), nullable=False, index=True),
        sa.Column("export_id", sa.Uuid(), nullable=False, index=True),
        sa.Column("detail", sa.Text(), nullable=False),
        sa.Column("sequence", sa.BigInteger(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("audit_events")
    op.drop_table("audit_export_requests")
