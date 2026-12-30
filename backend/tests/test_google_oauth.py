import base64
import hashlib
import logging
from datetime import UTC, datetime
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from oauthlib.oauth2.rfc6749.errors import InvalidGrantError

from app.integrations.google import oauth


@pytest.fixture
def oauth_config() -> dict[str, str]:
    return {
        "GOOGLE_CLIENT_ID": "client-id",
        "GOOGLE_CLIENT_SECRET": "client-secret",
        "GOOGLE_REDIRECT_URI": "http://127.0.0.1:5000/api/auth/google/callback",
    }


def test_authorization_url_includes_oidc_scopes_nonce_and_pkce(
    oauth_config: dict[str, str],
) -> None:
    state = "random-state-value"
    nonce = "random-nonce-value"
    verifier = "A" * 64

    url = oauth.build_authorization_url(
        oauth_config,
        state,
        nonce,
        verifier,
        force_consent=True,
    )
    query = parse_qs(urlparse(url).query)

    assert urlparse(url).hostname == "accounts.google.com"
    assert query["state"] == [state]
    assert query["nonce"] == [nonce]
    assert set(query["scope"][0].split()) == set(oauth.OAUTH_SCOPES)
    assert query["code_challenge_method"] == ["S256"]
    assert query["code_challenge"] == [
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .decode("ascii")
        .rstrip("=")
    ]
    assert query["access_type"] == ["offline"]
    assert "include_granted_scopes" not in query
    assert query["prompt"] == ["consent select_account"]


def _mock_authorization_dependencies(
    monkeypatch: pytest.MonkeyPatch,
    *,
    claims: dict[str, object] | None = None,
    scopes: str | None = f"openid email {oauth.GMAIL_READONLY_SCOPE}",
) -> None:
    credentials = SimpleNamespace(
        token="access-token",
        id_token="id-token",
        refresh_token="refresh-token",
        expiry=datetime(2026, 12, 22, tzinfo=UTC),
        granted_scopes=scopes,
        scopes=("openid", "email", oauth.GMAIL_READONLY_SCOPE),
    )

    class FakeFlow:
        def __init__(self) -> None:
            self.credentials = credentials

        def fetch_token(self, **kwargs: str) -> None:
            assert "code=authorization-code" in kwargs["authorization_response"]

    identity_claims = claims or {
        "nonce": "expected-nonce",
        "sub": "google-subject",
        "email": "oidc-alias@example.com",
        "email_verified": True,
    }
    monkeypatch.setattr(oauth, "create_google_flow", lambda *args: FakeFlow())
    def verify_identity_token(token: str, request: object, audience: str) -> dict[str, object]:
        assert token == "id-token"
        assert audience == "client-id"
        return identity_claims

    monkeypatch.setattr(oauth, "verify_oauth2_token", verify_identity_token)


def test_complete_authorization_validates_identity_and_granted_scopes(
    monkeypatch: pytest.MonkeyPatch,
    oauth_config: dict[str, str],
) -> None:
    _mock_authorization_dependencies(monkeypatch)

    grant = oauth.complete_google_authorization(
        oauth_config,
        "expected-state",
        "expected-nonce",
        "code-verifier",
        "http://127.0.0.1:5000/api/auth/google/callback?state=expected-state&code=authorization-code",
    )

    assert grant.identity.subject == "google-subject"
    assert grant.identity.verified_email == "oidc-alias@example.com"
    assert grant.granted_scopes == ("openid", "email", oauth.GMAIL_READONLY_SCOPE)
    assert grant.access_token == "access-token"
    assert "access-token" not in repr(grant)
    assert "refresh-token" not in repr(grant)


def test_token_exchange_logs_only_sanitized_provider_error(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    oauth_config: dict[str, str],
) -> None:
    class FailedFlow:
        def fetch_token(self, **kwargs: str) -> None:
            raise InvalidGrantError(description="sensitive provider response")

    monkeypatch.setattr(oauth, "create_google_flow", lambda *args: FailedFlow())

    with caplog.at_level(logging.WARNING, logger=oauth.__name__):
        with pytest.raises(
            oauth.GoogleOAuthError,
            match="authorization_exchange_failed",
        ):
            oauth.complete_google_authorization(
                oauth_config,
                "expected-state",
                "expected-nonce",
                "code-verifier",
                "http://127.0.0.1:5000/api/auth/google/callback"
                "?state=expected-state&code=authorization-code",
            )

    assert "invalid_grant" in caplog.text
    assert "sensitive provider response" not in caplog.text
    assert "authorization-code" not in caplog.text


@pytest.mark.parametrize(
    ("claims", "expected_code"),
    [
        (
            {
                "nonce": "wrong-nonce",
                "sub": "google-subject",
                "email": "person@example.com",
                "email_verified": True,
            },
            "invalid_nonce",
        ),
        (
            {
                "nonce": "expected-nonce",
                "sub": "google-subject",
                "email": "person@example.com",
                "email_verified": False,
            },
            "unverified_email",
        ),
        (
            {
                "nonce": "expected-nonce",
                "sub": "google-subject",
                "email": "invalid email@example.com",
                "email_verified": True,
            },
            "invalid_identity",
        ),
    ],
)
def test_complete_authorization_rejects_bad_nonce_or_unverified_email(
    monkeypatch: pytest.MonkeyPatch,
    oauth_config: dict[str, str],
    claims: dict[str, object],
    expected_code: str,
) -> None:
    _mock_authorization_dependencies(monkeypatch, claims=claims)

    with pytest.raises(oauth.GoogleOAuthError) as error:
        oauth.complete_google_authorization(
            oauth_config,
            "expected-state",
            "expected-nonce",
            "code-verifier",
            "http://127.0.0.1:5000/api/auth/google/callback?state=expected-state&code=authorization-code",
        )

    assert error.value.code == expected_code


def test_complete_authorization_rejects_missing_gmail_readonly_scope(
    monkeypatch: pytest.MonkeyPatch,
    oauth_config: dict[str, str],
) -> None:
    _mock_authorization_dependencies(
        monkeypatch,
        scopes="openid email",
    )

    with pytest.raises(oauth.GoogleOAuthError) as error:
        oauth.complete_google_authorization(
            oauth_config,
            "expected-state",
            "expected-nonce",
            "code-verifier",
            "http://127.0.0.1:5000/api/auth/google/callback?state=expected-state&code=authorization-code",
        )

    assert error.value.code == "gmail_readonly_scope_required"


def test_complete_authorization_does_not_infer_granted_scope_from_requested_scopes(
    monkeypatch: pytest.MonkeyPatch,
    oauth_config: dict[str, str],
) -> None:
    _mock_authorization_dependencies(monkeypatch, scopes=None)

    with pytest.raises(oauth.GoogleOAuthError) as error:
        oauth.complete_google_authorization(
            oauth_config,
            "expected-state",
            "expected-nonce",
            "code-verifier",
            "http://127.0.0.1:5000/api/auth/google/callback?state=expected-state&code=authorization-code",
        )

    assert error.value.code == "invalid_granted_scopes"


@pytest.mark.parametrize(
    "scope",
    [
        "https://www.googleapis.com/auth/gmail.modify",
        "https://www.googleapis.com/auth/gmail.metadata",
        "https://mail.google.com/",
    ],
)
def test_complete_authorization_rejects_unapproved_gmail_scopes(
    monkeypatch: pytest.MonkeyPatch,
    oauth_config: dict[str, str],
    scope: str,
) -> None:
    _mock_authorization_dependencies(
        monkeypatch,
        scopes=f"openid email {oauth.GMAIL_READONLY_SCOPE} {scope}",
    )

    with pytest.raises(oauth.GoogleOAuthError) as error:
        oauth.complete_google_authorization(
            oauth_config,
            "expected-state",
            "expected-nonce",
            "code-verifier",
            "http://127.0.0.1:5000/api/auth/google/callback?state=expected-state&code=authorization-code",
        )

    assert error.value.code == "unapproved_gmail_scope"
