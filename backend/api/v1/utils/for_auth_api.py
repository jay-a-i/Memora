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


def verify_password(hash: str, password: str):
    try:
        return _hasher.verify(hash=hash, password=password)
    except VerifyMismatchError:
        return False
    except (VerificationError, InvalidHashError, InvalidHash):
        logger.warning("argon2: unable to verify hash_password and plane_password")
        raise ValueError(
            "Error verifing hash_password and plane_password"
        )   

def create_session_token():
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(
        token.encode("utf-8")
    ).hexdigest()

    return token, token_hash

def hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()