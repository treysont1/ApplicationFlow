import json

import pytest
from cryptography.fernet import Fernet

from app.models import OAuthAccount
from app.security.tokens import TokenCipher, TokenDecryptionError, TokenEncryptionError


def test_token_cipher_encrypts_and_decrypts_with_the_configured_key() -> None:
    cipher = TokenCipher(Fernet.generate_key().decode("ascii"))

    encrypted = cipher.encrypt("refresh-token-value")

    assert encrypted != b"refresh-token-value"
    assert cipher.decrypt(encrypted) == "refresh-token-value"


def test_token_cipher_rejects_ciphertext_created_with_another_key() -> None:
    first_cipher = TokenCipher(Fernet.generate_key().decode("ascii"))
    second_cipher = TokenCipher(Fernet.generate_key().decode("ascii"))

    with pytest.raises(TokenDecryptionError, match="could not be decrypted"):
        second_cipher.decrypt(first_cipher.encrypt("refresh-token-value"))


@pytest.mark.parametrize("key", ["", "not-a-fernet-key"])
def test_token_cipher_rejects_missing_or_invalid_key(key: str) -> None:
    with pytest.raises(TokenEncryptionError):
        TokenCipher(key)


def test_oauth_account_public_payload_excludes_token_material() -> None:
    cipher = TokenCipher(Fernet.generate_key().decode("ascii"))
    access_token = "access-token-secret"
    refresh_token = "refresh-token-secret"
    account = OAuthAccount(
        gmail_email="person@example.com",
        granted_scopes=["https://www.googleapis.com/auth/gmail.readonly"],
        encrypted_access_token=cipher.encrypt(access_token),
        encrypted_refresh_token=cipher.encrypt(refresh_token),
    )

    public_payload = account.to_public_dict()
    serialized_payload = json.dumps(public_payload)

    assert set(public_payload) == {
        "id",
        "gmail_email",
        "granted_scopes",
        "connection_status",
        "last_successful_sync_at",
    }
    assert access_token not in serialized_payload
    assert refresh_token not in serialized_payload
