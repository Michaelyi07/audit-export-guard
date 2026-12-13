"""Private object-storage adapter.

The order requires the generated CSV to be stored in private object
storage. This adapter implements the storage interface over a local
directory bucket (the order's materials note allows "private object-storage
test bucket or local adapter"); re-pointing to the real private bucket
means swapping this class — no API or service change. Objects are never
served from here directly: downloads go through the short-lived Redis
token + this adapter's read.
"""

from __future__ import annotations

import os
from pathlib import Path

BUCKET_DIR = Path(os.environ.get("AUDIT_STORAGE_DIR", "./storage-bucket"))


def put(object_key: str, content: bytes) -> None:
    """Store content under object_key (private bucket semantics)."""
    path = BUCKET_DIR / object_key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def get(object_key: str) -> bytes | None:
    path = BUCKET_DIR / object_key
    if not path.is_file():
        return None
    return path.read_bytes()
