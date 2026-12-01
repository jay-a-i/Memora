import logging
import secrets
import hashlib
from typing import Final

from fastapi import HTTPException, status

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


def _password_hasher(password: str):
    hashed_pasword = _hasher.hash(password)
    return hashed_pasword


def _verify_password(hash: str, password: str):
    try:
        return _hasher.verify(hash=hash, password=password)
    except VerifyMismatchError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password"
        )
    except (VerificationError, InvalidHashError, InvalidHash):
        logger.warning("argon2: unable to verify hash_password and plane_password")
        raise ValueError(
            "Error verifing hash_password and plane_password"
        )

def _create_session_token_hash():
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(
        token.encode("utf-8")
    ).hexdigest()

    return token_hash

