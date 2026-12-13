# Test log — audit record export

Captured verbatim from the delivery machine (real PostgreSQL 16 on port 5434 with alembic upgrade head, real Redis 5.0.14.1 on port 6390).

Command: `python -m pytest -q`

```
............................                            [100%]
20 passed, 1 warning in 6.99s
```

Environment:

- Windows-10-10.0.19045-SP0, Python 3.13.14
- fastapi 0.168.0, SQLAlchemy 2.1.10, Alembic 1.20.1, psycopg 3.3.10, redis-py 8.2.0, pytest 9.2.0, httpx 0.29.0
- PG server: PostgreSQL 16.9 (Visual C++ build 1943, 64-bit)

Acceptance coverage (details in ../VERIFICATION.md and the README):

1. Self-approval returns 403 — tests/test_self_approval.py (requester self, sysadmin self, unknown/missing identity fail-closed, non-pending 409; status stays pending and the denial is audited).
2. Time range > 31 days rejected — tests/test_range_validation.py (exactly 31 days accepted; 31 days + 1 second and 40 days -> RANGE_TOO_LONG; REASON_REQUIRED; INVALID_RANGE; rejections audited without an export row).
3. Download link expires after the 4th access or 15 minutes — tests/test_download_link.py + tests/test_quota_integrity.py (3x200 then 410 limit_exhausted; 5 parallel attempts -> exactly 3x200 + 2x410 via atomic Lua consume; real TTL expiry -> 410 expired; wrong-export token denied without burning quota; unknown export 404 without touching the token; watermark on filename and all page footers; audit records for request/approval/download/denial).
