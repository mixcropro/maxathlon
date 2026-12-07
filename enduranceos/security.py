"""Security helpers: password hashing, signed session cookies, secret encryption.

- Passwords: scrypt (stdlib) with per-user salt.
- Sessions: HMAC-signed cookie value "user_id.expiry.signature" (HttpOnly, SameSite=Lax).
- Secrets (AI keys, Garmin/Intervals keys): Fernet encryption with a key derived from
  APP_SECRET_KEY. Secrets are never returned to the browser after saving.
"""

import base64
import hashlib
import hmac
import os
import secrets
import time

from cryptography.fernet import Fernet, InvalidToken

SESSION_DAYS = 30


def app_secret() -> bytes:
    secret = os.environ.get("APP_SECRET_KEY", "")
    if len(secret) < 32:
        if os.environ.get("APP_ENV", "development") == "production":
            raise RuntimeError("APP_SECRET_KEY must be set (32+ chars) in production")
        secret = "development-only-secret-change-me-0123456789"
    return secret.encode()


# ------------------------------------------------------------------ passwords


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt_hex, digest_hex = stored.split("$")
    except ValueError:
        return False
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1)
    return hmac.compare_digest(digest.hex(), digest_hex)


# ------------------------------------------------------------------ sessions


def _sign(message: str) -> str:
    return hmac.new(app_secret(), message.encode(), hashlib.sha256).hexdigest()


def make_session(user_id: int, epoch: int = 0) -> str:
    """Cookie value "user.epoch.expiry.signature". A new epoch invalidates older cookies."""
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


def email_hash(email: str) -> str:
    return hmac.new(app_secret(), email.strip().lower().encode(), hashlib.sha256).hexdigest()


# ------------------------------------------------------------------ secret encryption


def _fernet() -> Fernet:
    key = hashlib.sha256(b"enduranceos-secrets:" + app_secret()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(plaintext: str) -> str:
    return _fernet().encrypt(plaintext.encode()).decode() if plaintext else ""


def decrypt(token: str) -> str:
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        return ""  # e.g. APP_SECRET_KEY changed: user must re-enter the secret


def mask(secret_present: bool) -> str:
    return "saved (hidden)" if secret_present else "not set"


def cron_secret_ok(provided: str | None) -> bool:
    expected = os.environ.get("CRON_SECRET", "")
    return bool(expected) and hmac.compare_digest(expected, provided or "")
