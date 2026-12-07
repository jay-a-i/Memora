from __future__ import annotations

import logging
import unicodedata
from dataclasses import dataclass
from typing import Final

from argon2 import PasswordHasher, Type
from argon2.exceptions import (
    InvalidHashError,
    VerificationError,
    VerifyMismatchError,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

# OWASP 2024 baseline for Argon2id: m=19 MiB, t=2, p=1.
# Bump these as hardware improves; rehash handles migration on next login.
_TIME_COST: Final[int] = 2
_MEMORY_COST: Final[int] = 19_456   # KiB (19 MiB)
_PARALLELISM: Final[int] = 1
_HASH_LEN: Final[int] = 32
_SALT_LEN: Final[int] = 16

# Hard cap on plaintext to prevent CPU exhaustion. Argon2 has no internal
# limit; this keeps a rogue client from paying you a 100 MB POST.
MAX_PASSWORD_BYTES: Final[int] = 1024


class PasswordPolicyError(ValueError):
    """Supplied password violates policy (empty, too long, wrong type)."""


# ---------------------------------------------------------------------------
# Hasher singleton
# ---------------------------------------------------------------------------
#
# PasswordHasher instances are thread-safe and reusable; do NOT construct
# one per request (the derivation is expensive, the constructor is not,
# but the object holds config you want consistent across the process).
#
# If using a pepper: pass `secret=<bytes>` here, sourced from your KMS /
# secrets manager at startup. WARNING: losing the pepper = losing every
# hash. Rotating it requires rehashing under the new secret (old hashes
# become un-verifiable otherwise). Plan accordingly.

_hasher = PasswordHasher(
    time_cost=_TIME_COST,
    memory_cost=_MEMORY_COST,
    parallelism=_PARALLELISM,
    hash_len=_HASH_LEN,
    salt_len=_SALT_LEN,
    type=Type.ID,          # Argon2id — hybrid, recommended default
    # secret=...,           # enable pepper in prod
)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _normalize(password: str) -> bytes:
    """Normalize to NFC, encode to UTF-8, enforce size policy.

    NFC (not NFKC) is deliberate: NFKC is lossy for some scripts and
    would silently collapse distinct passwords. The only invariant that
    matters is that signup and login use the *same* normalization.
    """
    if not isinstance(password, str):
        raise TypeError("password must be str")
    if not password:
        raise PasswordPolicyError("password must not be empty")
    normalized = unicodedata.normalize("NFC", password).encode("utf-8")
    if len(normalized) > MAX_PASSWORD_BYTES:
        raise PasswordPolicyError(
            f"password exceeds {MAX_PASSWORD_BYTES} bytes"
        )
    return normalized


# Precomputed once at import — used to equalize timing when the user
# doesn't exist or the input was rejected by policy.
_TIMING_GUARD_PASSWORD: Final[bytes] = b"__argon2_timing_guard__"
_TIMING_GUARD_HASH: Final[str] = _hasher.hash(_TIMING_GUARD_PASSWORD)


def _burn_verification_cycle() -> None:
    """Perform a full (wasted) Argon2 verify to mask timing."""
    try:
        _hasher.verify(_TIMING_GUARD_HASH, _TIMING_GUARD_PASSWORD)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class VerifyResult:
    valid: bool
    needs_rehash: bool = False


def hash_password(password: str) -> str:
    """Hash a plaintext password for storage.

    Returns the PHC-encoded string, e.g.:
        $argon2id$v=19$m=19456,t=2,p=1$<salt>$<digest>

    Store verbatim in a VARCHAR(255) (hashes are ~100 chars). Never
    re-encode, trim, or otherwise touch the string in your DB layer.
    """
    return _hasher.hash(_normalize(password))


def verify_password(stored_hash: str, password: str) -> VerifyResult:
    """Verify a password against a stored hash.

    This function is safe to call on attacker-controlled input:
      * Bad password shape → burns a verification cycle, returns invalid.
      * Malformed stored hash → logged, returns invalid.
      * Wrong password → returns invalid.
    None of these paths leak *which* failure occurred via timing or
    error type. TypeErrors on programmer mistakes (non-str args) are
    re-raised because they indicate a bug, not an attack.
    """
    if not isinstance(stored_hash, str):
        raise TypeError("stored_hash must be str")

    try:
        pw = _normalize(password)
    except PasswordPolicyError:
        _burn_verification_cycle()
        return VerifyResult(valid=False)

    try:
        _hasher.verify(stored_hash, pw)
    except VerifyMismatchError:
        return VerifyResult(valid=False)
    except (VerificationError, InvalidHashError):
        # Corrupt row / unsupported params / truncated column.
        # Treat as auth failure; alert ops — this means data corruption.
        logger.error("argon2: malformed stored hash", exc_info=True)
        return VerifyResult(valid=False)

    return VerifyResult(
        valid=True,
        needs_rehash=_hasher.check_needs_rehash(stored_hash),
    )


def spend_verification_time() -> None:
    """Call when a user lookup fails.

    Do this on the user-not-found path *before* returning the auth
    error, so an attacker cannot enumerate accounts by response time.
    """
    _burn_verification_cycle()


def hash_for_storage(password: str) -> tuple[str, None]:
    """Signup-time helper: produce a hash ready to persist.

    Returned as a tuple to mirror verify_and_rehash's shape and to
    discourage accidental reuse of plaintext.
    """
    return hash_password(password), None


def verify_and_rehash(
    stored_hash: str, password: str
) -> tuple[bool, str | None]:
    """Login-time helper.

    Returns (is_valid, new_hash_or_None). If new_hash is not None the
    caller MUST persist it (in the same transaction as any other login
    side effects). Keeping the rehash policy here means callers never
    have to know about parameter rotation.
    """
    result = verify_password(stored_hash, password)
    if not result.valid:
        return False, None
    if result.needs_rehash:
        return True, hash_password(password)
    return True, None