import pytest

from app.config import validate_google_oauth_settings


def test_validate_google_oauth_settings_reports_missing_names_only() -> None:
    with pytest.raises(RuntimeError) as error:
        validate_google_oauth_settings({})

    assert str(error.value) == (
        "Missing required Google OAuth settings: SECRET_KEY, GOOGLE_CLIENT_ID, "
        "GOOGLE_CLIENT_SECRET, GOOGLE_REDIRECT_URI, FRONTEND_URL, "
        "GOOGLE_TOKEN_ENCRYPTION_KEY."
    )


def test_validate_google_oauth_settings_accepts_complete_configuration() -> None:
    config = {
        "SECRET_KEY": "session-key",
        "GOOGLE_CLIENT_ID": "client-id",
        "GOOGLE_CLIENT_SECRET": "client-secret",
        "GOOGLE_REDIRECT_URI": "http://localhost:5000/api/auth/google/callback",
        "FRONTEND_URL": "http://localhost:5173",
        "GOOGLE_TOKEN_ENCRYPTION_KEY": "token-key",
    }

    validate_google_oauth_settings(config)


def test_validate_google_oauth_settings_rejects_unsafe_frontend_redirect() -> None:
    config = {
        "SECRET_KEY": "session-key",
        "GOOGLE_CLIENT_ID": "client-id",
        "GOOGLE_CLIENT_SECRET": "client-secret",
        "GOOGLE_REDIRECT_URI": "http://localhost:5000/api/auth/google/callback",
        "FRONTEND_URL": "javascript:alert(1)",
        "GOOGLE_TOKEN_ENCRYPTION_KEY": "token-key",
    }

    with pytest.raises(RuntimeError, match="FRONTEND_URL"):
        validate_google_oauth_settings(config)
