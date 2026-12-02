import base64
import hashlib
import secrets

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def encrypt_sensitive(value: str, key: str, associated_data: str) -> str:
    derived_key = hashlib.sha256(key.encode("utf-8")).digest()
    nonce = secrets.token_bytes(12)
    ciphertext = AESGCM(derived_key).encrypt(
        nonce,
        value.encode("utf-8"),
        associated_data.encode("utf-8"),
    )
    return base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")


def decrypt_sensitive(value: str, key: str, associated_data: str) -> str:
    derived_key = hashlib.sha256(key.encode("utf-8")).digest()
    raw = base64.urlsafe_b64decode(value.encode("ascii"))
    plaintext = AESGCM(derived_key).decrypt(
        raw[:12],
        raw[12:],
        associated_data.encode("utf-8"),
    )
    return plaintext.decode("utf-8")
