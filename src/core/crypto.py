"""Channel credential encryption with a rotatable key ring (H7).

`APP_ENCRYPTION_KEYS` is a comma-separated Fernet key ring, NEWEST FIRST, and is
fed to `MultiFernet`: the first key encrypts, every key can decrypt.

Key versioning counts from the *oldest* key so that prepending a new key never
renumbers existing rows:

    ring    = [k_new, k_old1, k_old0]
    version =    3       2       1        <- stored in channel.key_version

`current_key_version()` is therefore just the ring length, and rotation means
"re-encrypt every row whose key_version is below it".
"""

import logging

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from src.app.settings import get_settings

logger = logging.getLogger(__name__)


class EncryptionNotConfiguredError(RuntimeError):
    """Raised when a credential operation is attempted without a key ring."""


def _key_ring() -> list[str]:
    keys = get_settings().encryption_key_list
    if not keys:
        raise EncryptionNotConfiguredError(
            "APP_ENCRYPTION_KEYS is empty — cannot encrypt or decrypt channel credentials"
        )
    return keys


def _multi_fernet() -> MultiFernet:
    return MultiFernet([Fernet(k.encode()) for k in _key_ring()])


def current_key_version() -> int:
    """Version number assigned to anything encrypted right now."""
    return len(_key_ring())


def encrypt(plaintext: str) -> tuple[bytes, int]:
    """Encrypt with the primary key; returns (ciphertext, key_version)."""
    token = _multi_fernet().encrypt(plaintext.encode("utf-8"))
    return token, current_key_version()


def decrypt(ciphertext: bytes) -> str:
    """Decrypt using any key in the ring."""
    try:
        return _multi_fernet().decrypt(ciphertext).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Không giải mã được credential — sai khoá hoặc dữ liệu hỏng") from exc


def rotate(ciphertext: bytes) -> tuple[bytes, int]:
    """Re-encrypt an existing blob under the primary key."""
    token = _multi_fernet().rotate(ciphertext)
    return token, current_key_version()


def generate_key() -> str:
    """Convenience for operators bootstrapping a new key ring."""
    return Fernet.generate_key().decode()


def mask_secret(value: str | None, keep: int = 4) -> str:
    """Render a secret safe for logs and for admin APIs: ``••••1234``."""
    if not value:
        return ""
    if len(value) <= keep:
        return "•" * len(value)
    return "•" * (len(value) - keep) + value[-keep:]
