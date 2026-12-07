"""Security helpers: password hashing, signed session cookies, secret encryption, tokens.

- Passwords: scrypt (stdlib) with per-user salt; cost parameters are stored in the hash so
  they can be raised later (old hashes still verify and are upgraded at next login).
- Sessions: HMAC-signed cookie "user.epoch.expiry.signature" (HttpOnly, SameSite=Lax,
  Secure in production). Bumping the user's epoch invalidates every existing session.
- Secrets (AI keys, Garmin/Intervals keys): Fernet encryption, key derived with HKDF from
  APP_SECRET_KEY. Secrets are never sent back to the browser.
- Email tokens: 32 random bytes; only a SHA-256 hash is stored; single use; short expiry.
"""

import base64
import hashlib
import hmac
import os
import secrets
import time

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

SESSION_DAYS = 30
# OWASP password storage guidance for scrypt: N=2^17, r=8, p=1 (~128 MiB per hash).
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**17, 8, 1
SCRYPT_MAXMEM = 256 * 1024 * 1024


def is_production() -> bool:
    return os.environ.get("APP_ENV", "development") == "production"


def app_secret() -> bytes:
    secret = os.environ.get("APP_SECRET_KEY", "")
    if len(secret) < 32:
        if is_production():
            raise RuntimeError("APP_SECRET_KEY must be set (32+ chars) in production")
        secret = "development-only-secret-change-me-0123456789"
    return secret.encode()


def _derive(purpose: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=purpose).derive(app_secret())


# ------------------------------------------------------------------ passwords


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=SCRYPT_MAXMEM)


def _cost() -> int:
    # Fast hashing only for the automated test suite; never in development or production.
    return 2**12 if os.environ.get("APP_ENV") == "test" else SCRYPT_N


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    n = _cost()
    digest = _scrypt(password, salt, n, SCRYPT_R, SCRYPT_P)
    return f"scrypt${n}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    parts = stored.split("$")
    try:
        if len(parts) == 6:  # current format with parameters
            _, n, r, p, salt_hex, digest_hex = parts
            digest = _scrypt(password, bytes.fromhex(salt_hex), int(n), int(r), int(p))
        elif len(parts) == 3:  # earlier format (n=2^14)
            _, salt_hex, digest_hex = parts
            digest = _scrypt(password, bytes.fromhex(salt_hex), 2**14, 8, 1)
        else:
            return False
    except ValueError:
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


def needs_rehash(stored: str) -> bool:
    return not stored.startswith(f"scrypt${_cost()}${SCRYPT_R}${SCRYPT_P}$")


# A fixed hash used when the account doesn't exist, so login takes the same time either way
# (prevents discovering which emails have accounts by timing).
_DUMMY_HASH: str | None = None


def dummy_verify(password: str) -> None:
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password("dummy-password-for-timing")
    verify_password(password, _DUMMY_HASH)


# ------------------------------------------------------------------ sessions


def _sign(message: str) -> str:
    return hmac.new(_derive(b"session-cookie"), message.encode(), hashlib.sha256).hexdigest()


def make_session(user_id: int, epoch: int = 0) -> str:
    expires = int(time.time()) + SESSION_DAYS * 86400
    message = f"{user_id}.{epoch}.{expires}"
    return f"{message}.{_sign(message)}"


def read_session(value: str | None) -> tuple[int, int] | None:
    """Returns (user_id, epoch) for a valid, unexpired, correctly signed cookie."""
    if not value or value.count(".") != 3:
        return None
    user_id, epoch, expires, signature = value.split(".")
    if not hmac.compare_digest(_sign(f"{user_id}.{epoch}.{expires}"), signature):
        return None
    if not (user_id.isdigit() and epoch.isdigit() and expires.isdigit()):
        return None
    if int(expires) < time.time():
        return None
    return int(user_id), int(epoch)


def keyed_hash(value: str) -> str:
    """Stable, non-reversible identifier for emails/IPs in rate-limit and attempt tables."""
    return hmac.new(
        _derive(b"keyed-hash"), value.strip().lower().encode(), hashlib.sha256
    ).hexdigest()


def email_hash(email: str) -> str:
    return keyed_hash(email)


# ------------------------------------------------------------------ one-time tokens


def new_token() -> tuple[str, str]:
    """(token for the email link, hash to store)."""
    token = secrets.token_urlsafe(32)
    return token, token_hash(token)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ------------------------------------------------------------------ secret encryption


def _fernet() -> Fernet:
    return Fernet(base64.urlsafe_b64encode(_derive(b"secret-encryption")))


def encrypt(plaintext: str) -> str:
    return _fernet().encrypt(plaintext.encode()).decode() if plaintext else ""


def decrypt(token: str) -> str:
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        return ""  # e.g. APP_SECRET_KEY changed: the user must re-enter the secret


def cron_secret_ok(provided: str | None) -> bool:
    expected = os.environ.get("CRON_SECRET", "")
    return bool(expected) and hmac.compare_digest(expected, provided or "")
