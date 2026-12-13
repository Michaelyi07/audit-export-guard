# Member Space Platform — Audit Record Export (Approval, Watermark, Scope Restrictions)

Part of the member space platform programme (Stage II data & permission foundation, audit-log module). Implements the audit record export flow end to end:

- `POST /api/audit/exports` — submits an export request; the time range may not exceed 31 days (exactly 31 days is accepted, 31 days + 1 second is rejected with `RANGE_TOO_LONG`), a reason is required (`REASON_REQUIRED`), reversed ranges are rejected (`INVALID_RANGE`); rejections create no export row but are audited.
- Approval by **another auditor or a system administrator** — `POST /api/audit/exports/{id}/approve`; the approver must not be the requester (`403 SELF_APPROVAL_DENIED`, checked before anything else, status stays `pending`, and the denial itself is audited). A sysadmin approving their own request is denied the same way. Unknown or missing identity fails closed (`403 IDENTITY_DENIED`). Approving a non-pending request returns `409 NOT_PENDING`.
- Upon approval a CSV is generated **asynchronously**: the filename and each page's footer carry the requester + timestamp watermark (the CSV is rendered in fixed pages of 50 rows; every page ends with a `# WATERMARK requester=... exported_at=...` footer line), stored in **private object storage**.
- The download link is a Redis token: valid **15 minutes** (TTL 900s) and only **3 downloads**, consumed through an atomic Lua script (5 parallel attempts yield exactly 3 successes and 2 denials; denials never consume the counter). Expired (`expired`) or exhausted (`limit_exhausted`) access returns `410 LINK_EXPIRED`.
- Requests, approvals, downloads and denials all write audit records (`audit_events`).

Stack: Python 3.13 / FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16 / Redis. No third-party SDK sends data anywhere; no outbound-channel code exists in this module.

## Repository layout

```
app/
  main.py                     # FastAPI app factory (mounts the audit router)
  db.py                       # engine/session; DATABASE_URL from environment only
  integrations/
    iam.py                    # S2-IAM stub: identity resolution, fail-closed (integration point)
    object_storage.py         # private-storage adapter over a local bucket (integration point)
  modules/audit/
    models.py                 # unified columns + the order's field list verbatim
    service.py                # validation, approval guard, worker enqueue, audit events
    worker.py                 # async CSV rendering with watermark, storage put
    tokens.py                 # Redis token issue + atomic Lua consume (TTL/limit from env)
    router.py                 # the three HTTP entry points
alembic/                      # migration 0001 mirrors the unified columns
tests/
  test_self_approval.py       # AC1
  test_range_validation.py    # AC2
  test_download_link.py       # AC3 (+ parallel downloads, watermark, audit records)
  conftest.py                 # real PG16 + real Redis fixtures, migration bootstrap
VERIFICATION.md               # captured run outputs + mutation self-check
```

## Run and test

Requirements: Python 3.11+ (verified 3.13.14), PostgreSQL 16, Redis (any 5.x+). All configuration comes from environment variables — nothing is embedded:

```
DATABASE_URL            postgresql+psycopg://postgres@127.0.0.1:5434/audit_test
AUDIT_REDIS_URL         redis://127.0.0.1:6390/1
AUDIT_LINK_TTL_SECONDS  900   (15 minutes, the contracted default)
AUDIT_DOWNLOAD_LIMIT    3     (the contracted default)
AUDIT_STORAGE_DIR       private bucket directory for the storage adapter
```

```bash
python -m venv <venv-dir>
<venv-dir>/Scripts/python.exe -m pip install -r requirements.txt
<venv-dir>/Scripts/python.exe -m pytest -q     # 20 tests, all green
```

The TTL/limit env overrides exist so the 15-minute expiry can be exercised in real time in tests (one test sets `AUDIT_LINK_TTL_SECONDS=2` via monkeypatch and waits out the real Redis key expiry); production defaults are the contracted values.

## Integration points (S2-IAM, stubbed first)

| Stub | Owning ticket | Contract |
|---|---|---|
| `app/integrations/iam.py` `resolve_identity` | S2-IAM (Identity, Roles & Data Scoping) | identity arrives as `X-User-Id` header; role resolved from a fictional mock directory (`auditor`/`sysadmin`); missing or unknown identity fails closed (`IdentityDeniedError` → 403) |
| `app/integrations/object_storage.py` | platform storage ticket | `put(object_key, bytes)` / `get(object_key)`; private-bucket semantics — objects are never served directly, only through the token-gated download |

Re-pointing means replacing the stub implementations; no service or API change.

## Delivery & verification guide

Full evidence (captured pytest run on the real PG16 + Redis, mutation self-check proving each guard is load-bearing, and the AC→test map) is committed at VERIFICATION.md. Consecutive stability: repeated full-suite runs, 20 passed each.
