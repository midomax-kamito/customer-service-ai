"""Argon2id password hashing.

`verify` is deliberately also run for unknown emails (with a throwaway hash) so
that login timing does not reveal whether an account exists.
"""

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

_hasher = PasswordHasher()

# Precomputed hash of a random string, used to burn the same CPU time when the
# email does not exist. Generated once per process.
_DUMMY_HASH = _hasher.hash("timing-attack-decoy")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    """Constant-ish time verification; False for missing users, not an exception."""
    target = password_hash or _DUMMY_HASH
    try:
        _hasher.verify(target, password)
    except (VerifyMismatchError, InvalidHashError):
        return False
    return password_hash is not None


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)
