"""Password hashing, password rules and session tokens."""

import pytest

from app.core.security import (
    DUMMY_HASH,
    hash_password,
    new_session_token,
    password_problem,
    token_digest,
    verify_password,
)


def test_a_password_verifies_against_its_own_hash_only() -> None:
    stored = hash_password("correct horse battery")
    assert verify_password("correct horse battery", stored)
    assert not verify_password("correct horse batterz", stored)


def test_two_hashes_of_one_password_differ_and_hide_the_password() -> None:
    first, second = hash_password("same-password-1"), hash_password("same-password-1")
    assert first != second
    assert "same-password-1" not in first


@pytest.mark.parametrize(
    "stored", ["", "nonsense", "scrypt$1$2", "bcrypt$x$y$z$a$b", "a$b$c$d$e$f"]
)
def test_a_malformed_stored_hash_is_simply_a_mismatch(stored: str) -> None:
    assert verify_password("anything", stored) is False


def test_the_dummy_hash_never_matches() -> None:
    assert verify_password("anything", DUMMY_HASH) is False


@pytest.mark.parametrize(
    ("password", "expected"),
    [
        ("short1", "at least 8"),
        ("password123", "too common"),
        ("a" * 129, "at most 128"),
        ("aaaaaaaaaa", "mix"),
        ("jane.doe@example.com", "cannot be your email"),
        ("janed", "at least 8"),
    ],
)
def test_weak_passwords_are_explained(password: str, expected: str) -> None:
    problem = password_problem(password, email="jane.doe@example.com", min_length=8)
    assert problem is not None and expected in problem


def test_a_reasonable_password_passes() -> None:
    assert password_problem("blue-lantern-42", email="a@b.co", min_length=8) is None


def test_session_tokens_are_unique_and_only_their_digest_is_comparable() -> None:
    first, second = new_session_token(), new_session_token()
    assert first != second and len(first) >= 40
    assert token_digest(first) != first and token_digest(first) == token_digest(first)
