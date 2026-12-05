import logging
import secrets
import hashlib
from typing import Final

from argon2 import PasswordHasher
from argon2.exceptions import (
    VerifyMismatchError, 
    VerificationError, 
    InvalidHashError, 
    InvalidHash
)

logger = logging.getLogger(__name__)

_TIME_COST: Final[int] = 2
_MEMORY_COST: Final[int] = 19_456
_PARALLELISM: Final[int] = 1
_HASH_LEN: Final[int] = 32
_SALT_LEN: Final[int] = 16


_hasher = PasswordHasher(
    time_cost=_TIME_COST,
    memory_cost=_MEMORY_COST,
    parallelism=_PARALLELISM,
    hash_len=_HASH_LEN,
    salt_len=_SALT_LEN,
)


def hash_password(password: str):
    hashed_pasword = _hasher.hash(password)
    return hashed_pasword


def verify_password(hashed_password: str, raw_password: str):
    try:
        return _hasher.verify(
            hash=hashed_password, 
            password=raw_password)
    except VerifyMismatchError:
        return False
    except (VerificationError, InvalidHashError, InvalidHash) as exc:
        logger.warning("argon2: unable to verify hash_password and plane_password")
        raise ValueError(
            f"Error verifing hash_password and plane_password\nError: [{str(exc)}]"
        )  from exc


def create_user_session_token_and_token_hash() -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(
        token.encode("utf-8")
    ).hexdigest()

    return token, token_hash


def hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_auth_token() -> tuple[str, str]:
    """Returns (raw_token, token_hash). Raw goes in the email; hash goes in DB."""
    raw = secrets.token_urlsafe(32)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return raw, digest
