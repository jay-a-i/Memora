import hashlib

from api.v1.utils import (
    create_user_session_token_and_token_hash,
    generate_auth_token,
    hash_password,
    hash_session_token,
    verify_password,
)


def test_password_hash_is_argon2id_and_verifies():
    password = "correct horse battery staple"
    hashed = hash_password(password)

    assert hashed != password
    assert hashed.startswith("$argon2id$")
    assert verify_password(hashed, password) is True
    assert verify_password(hashed, password + "!") is False


def test_session_token_hashing_matches_sha256():
    token, digest = create_user_session_token_and_token_hash()

    assert token != digest
    assert len(token) >= 40
    assert digest == hashlib.sha256(token.encode("utf-8")).hexdigest()
    assert hash_session_token(token) == digest


def test_generated_tokens_are_unique():
    first, first_digest = generate_auth_token()
    second, second_digest = generate_auth_token()

    assert first != second
    assert first_digest != second_digest
    assert first_digest == hash_session_token(first)
