# VERIFICATION - Audit export: approval, watermark, and scope restrictions

All commands below were executed on the delivery machine; every output is captured verbatim from the terminal. The database is a real PostgreSQL 16 instance on a dedicated cluster (port 5434), migrations applied with alembic upgrade head (no create_all); the download tokens live in a real Redis 5.0.14.1 instance on a dedicated port 6390.

## Environment

python 3.13.14
fastapi 0.168.0 | sqlalchemy 2.1.10 | alembic 1.20.1 | psycopg 3.3.10 | redis-py 8.2.0 | pytest 9.2.0 | httpx 0.29.0
platform: Windows-10-10.0.19045-SP0
PG server: PostgreSQL 16.9, compiled by Visual C++ build 1943, 64-bit
Redis server: 5.0.14.1 (dedicated instance, port 6390)

## 1. Full test suite (pytest on real PG16 + real Redis)

Command: python -m pytest -q

....................                                                     [100%]
============================== warnings summary ===============================
..\..\..\..\tmp\delivery-venvs\2684\Lib\site-packages\fastapi\testclient.py:1
  D:\tmp\delivery-venvs\2684\Lib\site-packages\fastapi\testclient.py:1: StarletteDeprecationWarning: Using `httpx` with `starlette.testclient` is deprecated; install `httpx2` instead.
    from starlette.testclient import TestClient as TestClient  # noqa

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
20 passed, 1 warning in 6.99s
EXIT=0


## 2. Mutation self-check (test-isolation proof)

Each guarded behaviour was deleted one at a time and the pinned test failed; the tree was restored to the committed state afterwards (full suite green again):

- Self-approval guard disabled (approver == requester check removed) -> test_applicant_approving_own_request_returns_403 FAILED
- 31-day range validation disabled -> test_40_days_is_rejected FAILED (a 40-day request returned 200)
- Atomic token consume replaced by non-atomic read-check-write -> test_five_parallel_attempts_yield_exactly_3_successes FAILED (parallel attempts exceeded the 3-download cap; note this is a race-condition mutation, so the failure is probabilistic - it reproduced in the majority of runs)

## 3. AC -> test map

| AC | Suite | Result |
|---|---|---|
| 1 self-approval -> 403 | tests/test_self_approval.py (6 tests incl. sysadmin-self, unknown/missing identity fail-closed, non-pending 409) | passed |
| 2 range > 31 days rejected | tests/test_range_validation.py (6 tests: exactly 31d accepted, 31d+1s and 40d -> RANGE_TOO_LONG, REASON_REQUIRED, INVALID_RANGE, rejection audited) | passed |
| 3 link expires after 4th access or 15 min | tests/test_download_link.py (5 tests: 3x200 then 410, 5 parallel -> exactly 3x200+2x410, real TTL expiry -> 410 expired, watermark filename + 3 page footers, audit records) | passed |

Stability: repeated full-suite runs (after the review-driven hardening) all reported 20 passed; an earlier 17-test build was hardened with three quota-integrity tests (wrong-token refund, unknown-export 404 without token consumption, non-reviewer role 403).
