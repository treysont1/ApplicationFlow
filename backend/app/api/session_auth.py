import uuid

from flask import session


def current_user_id() -> uuid.UUID | None:
    raw_user_id = session.get("user_id")
    if not isinstance(raw_user_id, str):
        return None
    try:
        return uuid.UUID(raw_user_id)
    except ValueError:
        return None
