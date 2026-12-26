import binascii

from cryptography.fernet import Fernet, InvalidToken


class TokenEncryptionError(RuntimeError):
    pass


class TokenDecryptionError(TokenEncryptionError):
    pass


class TokenCipher:
    def __init__(self, key: str) -> None:
        if not key:
            raise TokenEncryptionError("A token encryption key is required.")

        try:
            self._fernet = Fernet(key.encode("ascii"))
        except (binascii.Error, UnicodeEncodeError, ValueError) as error:
            raise TokenEncryptionError("The token encryption key is invalid.") from error

    def encrypt(self, token: str) -> bytes:
        if not token:
            raise ValueError("A non-empty token is required.")
        return self._fernet.encrypt(token.encode("utf-8"))

    def decrypt(self, ciphertext: bytes) -> str:
        try:
            return self._fernet.decrypt(ciphertext).decode("utf-8")
        except (InvalidToken, UnicodeDecodeError) as error:
            raise TokenDecryptionError("The stored token could not be decrypted.") from error
