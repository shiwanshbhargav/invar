"""Global multi-tenant IAM / RBAC policy example with a subtle cross-tenant leak."""

from __future__ import annotations


def can_access_document(
    user_tenant_id: int,
    doc_tenant_id: int,
    user_role: str,
    is_suspended: bool,
    is_guest_share: bool,
    action: str,
) -> bool:
    """Evaluate multi-tenant document access policy.

    Preconditions:
        - user_tenant_id >= 1 and doc_tenant_id >= 1
        - user_role is one of "admin", "member", "guest"
        - action is one of "read", "write"

    Invariants:
        - A suspended user (is_suspended == True) must never be granted access.
        - If user_tenant_id != doc_tenant_id, access must be False unless is_guest_share is True, user_role == "guest", action == "read", and not is_suspended.
    """
    if is_suspended:
        return False

    if user_tenant_id == doc_tenant_id:
        if user_role in ("admin", "member"):
            return True
        return action == "read"

    if is_guest_share and user_role == "guest" and action == "read":
        return True

    if is_guest_share or user_role == "admin":
        return action == "read"

    return False
