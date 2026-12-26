from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

from google.oauth2.credentials import Credentials

from app.integrations.google.oauth import GOOGLE_TOKEN_URI


def build_google_credentials(
    config: Mapping[str, object],
    access_token: str,
    refresh_token: str | None,
    expiry: datetime | None,
    scopes: Sequence[str],
) -> Credentials:
    client_id = config.get("GOOGLE_CLIENT_ID")
    client_secret = config.get("GOOGLE_CLIENT_SECRET")
    if not isinstance(client_id, str) or not isinstance(client_secret, str):
        raise ValueError("Google OAuth client credentials are not configured.")
    if expiry is not None and expiry.tzinfo is not None:
        expiry = expiry.astimezone(UTC).replace(tzinfo=None)
    return Credentials(
        token=access_token,
        refresh_token=refresh_token,
        token_uri=GOOGLE_TOKEN_URI,
        client_id=client_id,
        client_secret=client_secret,
        scopes=list(scopes),
        granted_scopes=list(scopes),
        expiry=expiry,
    )
