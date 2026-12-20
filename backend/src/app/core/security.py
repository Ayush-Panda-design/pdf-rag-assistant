"""Password hashing and session tokens. Uses only the standard library.

Passwords are hashed with scrypt and a random salt, and the cost is stored inside each hash, so
the cost can be raised later without locking anyone out. Session tokens are random and only their
SHA-256 digest is stored, so a leaked database cannot be used to sign in.
"""

import base64
import hashlib
import hmac
import secrets

_N = 2**15  # CPU/memory cost: about 32 MiB and under 0.1 s on a laptop
_R = 8
_P = 1
_MAX_MEMORY = 2**26
_KEY_BYTES = 32
_SALT_BYTES = 16

# A password this common is refused however long it is.
_COMMON_PASSWORDS = frozenset(
    {
        "password", "password1", "password123", "12345678", "123456789", "1234567890",
        "qwertyui", "qwerty123", "iloveyou", "11111111", "00000000", "abc12345",
        "letmein1", "welcome1", "admin123", "changeme", "passw0rd", "zaq12wsx",
    }
)  # fmt: skip


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _derive(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=_MAX_MEMORY, dklen=_KEY_BYTES
    )


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(_SALT_BYTES)
    key = _derive(password, salt, _N, _R, _P)
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(key)}"


def verify_password(password: str, stored: str) -> bool:
    """True when `password` matches a hash made by hash_password. Never raises on bad input."""
    try:
        scheme, n, r, p, salt, key = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(key)
        actual = _derive(password, base64.b64decode(salt), int(n), int(r), int(p))
    except ValueError:
        return False
    return hmac.compare_digest(actual, expected)


# Checked when an email is unknown, so "no such account" takes as long as "wrong password".
DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def password_problem(password: str, *, email: str, min_length: int) -> str | None:
    """Why this password is not acceptable, or None when it is fine."""
    if len(password) < min_length:
        return f"Use at least {min_length} characters."
    if len(password) > 128:
        return "Use at most 128 characters."
    if password.lower() in _COMMON_PASSWORDS:
        return "That password is too common. Choose another."
    if password.lower() == email.lower() or password.lower() == email.split("@")[0].lower():
        return "Your password cannot be your email."
    if len(set(password)) < 4:
        return "Use a mix of different characters."
    return None


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
