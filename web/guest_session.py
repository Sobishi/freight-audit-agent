"""Anonymous guest identity for browser audit sessions."""

import re
import secrets
from collections.abc import MutableMapping


SESSION_ID_KEY = "_freight_audit_guest_session_id"

SESSION_ID_PATTERN = re.compile(r"[0-9a-f]{64}")


def validate_guest_session_id(session_id: str) -> None:
    """Reject malformed guest session identifiers."""

    if not isinstance(session_id, str):
        raise TypeError("Guest session identifier must be a string.")

    if SESSION_ID_PATTERN.fullmatch(session_id) is None:
        raise ValueError("Invalid guest session identifier.")


def get_or_create_guest_session(
    session_state: MutableMapping,
) -> str:
    """Return the existing identity or create a secure guest identity."""

    if SESSION_ID_KEY in session_state:
        session_id = session_state[SESSION_ID_KEY]
        validate_guest_session_id(session_id)
        return session_id

    session_id = secrets.token_hex(32)
    validate_guest_session_id(session_id)

    session_state[SESSION_ID_KEY] = session_id

    return session_id
