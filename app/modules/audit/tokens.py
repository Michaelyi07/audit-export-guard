"""Redis download-link tokens.

Contract (order): the download link is valid for 15 minutes and allows only
3 downloads. The token lives in Redis as a hash {export_id, remaining,
issued_at} with a TTL; consumption is an atomic Lua script (single Redis
thread, no read-then-write race), so 5 parallel attempts on a fresh link
yield exactly 3 successes and 2 denials, and denied attempts never consume
the counter.

TTL and download limit come from environment variables (programme
convention: configuration only from environment) with the contracted
defaults 900s / 3.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone

import redis as redis_lib

REDIS_URL = os.environ.get("AUDIT_REDIS_URL", "redis://127.0.0.1:6390/0")


def link_ttl_seconds() -> int:
    """Read at call time so the environment stays the single config source."""
    return int(os.environ.get("AUDIT_LINK_TTL_SECONDS", "900"))


def download_limit() -> int:
    """Read at call time so the environment stays the single config source."""
    return int(os.environ.get("AUDIT_DOWNLOAD_LIMIT", "3"))

_client: redis_lib.Redis | None = None

# Atomic consume: returns remaining after decrement, -1 when the token is
# gone (expired), -2 when the limit is exhausted (counter not consumed).
CONSUME_SCRIPT = """
local v = redis.call('HGETALL', KEYS[1])
if #v == 0 then return -1 end
local remaining = redis.call('HINCRBY', KEYS[1], 'remaining', -1)
if remaining < 0 then
  redis.call('HINCRBY', KEYS[1], 'remaining', 1)
  return -2
end
return remaining
"""


def get_client() -> redis_lib.Redis:
    global _client
    if _client is None:
        _client = redis_lib.Redis.from_url(REDIS_URL, decode_responses=True)
    return _client


def issue_token(export_id: str) -> tuple[str, datetime]:
    """Issue a fresh download token with the contracted limit and TTL."""
    client = get_client()
    token = uuid.uuid4().hex
    issued_at = datetime.now(timezone.utc)
    key = f"audit:token:{token}"
    client.hset(key, mapping={"export_id": export_id, "remaining": download_limit(), "issued_at": issued_at.isoformat()})
    client.expire(key, link_ttl_seconds())
    return token, issued_at


def consume_token(token: str) -> tuple[bool, str | None, str]:
    """Atomically consume one download slot.

    Returns (allowed, export_id, denial_reason); denial_reason is one of
    "expired" (token gone = TTL elapsed) or "limit_exhausted".
    """
    client = get_client()
    key = f"audit:token:{token}"
    result = client.eval(CONSUME_SCRIPT, 1, key)
    if result == -1:
        return False, None, "expired"
    if result == -2:
        return False, None, "limit_exhausted"
    data = client.hgetall(key)
    return True, (data or {}).get("export_id"), ""


def refund_token(token: str) -> bool:
    """Return one consumed slot to the counter (used when a consumption is
    rejected on validation after the atomic decrement, so a wrong-token or
    mismatched-export attempt never burns the requester's quota)."""
    client = get_client()
    key = f"audit:token:{token}"
    if not client.exists(key):
        return False
    client.hincrby(key, "remaining", 1)
    return True


def peek_token(token: str) -> dict[str, str] | None:
    """Non-consuming read (used by tests/diagnostics)."""
    data = get_client().hgetall(f"audit:token:{token}")
    return data or None


def export_payload(token: str, data: dict[str, str]) -> str:
    return json.dumps(data)
