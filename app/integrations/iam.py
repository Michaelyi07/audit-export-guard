"""S2-IAM stub (Identity, Roles & Data Scoping).

Owned by the S2-IAM ticket; consumed here as a stub per the programme
convention. Contract: the caller presents an identity in request headers
(X-User-Id + X-User-Role); this stub resolves it against a fictional mock
user directory and fails closed (unknown or missing identity -> denied).

Integration point: replace `resolve_identity` with the real IAM client
call; the role names (auditor, sysadmin) and the fail-closed behaviour are
the contract the audit module relies on.
"""

from __future__ import annotations

from dataclasses import dataclass

AUDITOR = "auditor"
SYSADMIN = "sysadmin"
VIEWER = "viewer"

# Fictional mock directory (S2-IAM stub). No real identities.
MOCK_USERS: dict[str, str] = {
    "11111111-aaaa-4111-8111-111111111111": AUDITOR,
    "22222222-bbbb-4222-8222-222222222222": AUDITOR,
    "33333333-cccc-4333-8333-333333333333": SYSADMIN,
    "44444444-dddd-4444-8444-444444444444": VIEWER,
}


@dataclass
class Identity:
    user_id: str
    role: str


class IdentityDeniedError(Exception):
    """Raised when the caller has no resolvable identity (fail closed)."""


def resolve_identity(user_id: str | None, role_hint: str | None) -> Identity:
    """Resolve a caller identity; fails closed on missing/unknown users."""
    if not user_id:
        raise IdentityDeniedError("missing identity header")
    role = MOCK_USERS.get(user_id)
    if role is None:
        raise IdentityDeniedError("unknown identity")
    if role_hint and role_hint not in (AUDITOR, SYSADMIN):
        raise IdentityDeniedError("unknown role")
    return Identity(user_id=user_id, role=role)


def is_reviewer(identity: Identity) -> bool:
    """Another auditor or a system administrator may approve."""
    return identity.role in (AUDITOR, SYSADMIN)
