import os
from collections.abc import Mapping
from urllib.parse import urlsplit


def _environment_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default

    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes"}:
        return True
    if normalized in {"0", "false", "no"}:
        return False
    raise RuntimeError(f"{name} must be set to a boolean value.")


class Config:
    DATABASE_URL = os.environ.get("DATABASE_URL")
    SECRET_KEY = os.environ.get("FLASK_SECRET_KEY")
    GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID")
    GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET")
    GOOGLE_REDIRECT_URI = os.environ.get(
        "GOOGLE_REDIRECT_URI",
        "http://localhost:5000/api/auth/google/callback",
    )
    FRONTEND_URL = os.environ.get("FRONTEND_URL", "http://localhost:5173")
    GOOGLE_TOKEN_ENCRYPTION_KEY = os.environ.get("GOOGLE_TOKEN_ENCRYPTION_KEY")
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _environment_bool("SESSION_COOKIE_SECURE", False)


def validate_google_oauth_settings(config: Mapping[str, object]) -> None:
    required_settings = (
        "SECRET_KEY",
        "GOOGLE_CLIENT_ID",
        "GOOGLE_CLIENT_SECRET",
        "GOOGLE_REDIRECT_URI",
        "FRONTEND_URL",
        "GOOGLE_TOKEN_ENCRYPTION_KEY",
    )
    missing_settings = [name for name in required_settings if not config.get(name)]
    if missing_settings:
        missing = ", ".join(missing_settings)
        raise RuntimeError(f"Missing required Google OAuth settings: {missing}.")

    frontend_url = config.get("FRONTEND_URL")
    try:
        parsed_frontend_url = urlsplit(frontend_url) if isinstance(frontend_url, str) else None
        is_valid_frontend_url = (
            parsed_frontend_url is not None
            and parsed_frontend_url.scheme in {"http", "https"}
            and bool(parsed_frontend_url.hostname)
            and parsed_frontend_url.username is None
            and parsed_frontend_url.password is None
            and not parsed_frontend_url.query
            and not parsed_frontend_url.fragment
        )
    except ValueError:
        is_valid_frontend_url = False
    if not is_valid_frontend_url:
        raise RuntimeError("FRONTEND_URL must be an absolute HTTP or HTTPS origin.")
