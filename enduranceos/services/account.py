"""Account: registration with email verification, login protection, password reset/change,
sign-out everywhere, data export and permanent deletion (your data, your control).

Anti-enumeration: registration and password-reset requests always answer the same way,
whether or not the email has an account; the email itself tells the owner what happened.
"""

import re
from datetime import date, timedelta
from typing import Any

from sqlalchemy import delete, func, inspect, select
from sqlalchemy.orm import Session

from enduranceos import security
from enduranceos.db import (
    Activity,
    Anchor,
    AuditEvent,
    AuthToken,
    ChatMessage,
    CheckIn,
    CustomExercise,
    LoginAttempt,
    Plan,
    Profile,
    ProfileSuggestion,
    Race,
    RateEvent,
    RecommendationRow,
    ReturnPlan,
    StrengthLog,
    StrengthRoutine,
    User,
    WellnessDay,
    Workout,
    WorkoutVersion,
    utcnow,
)
from enduranceos.services.email import Mail, public_base_url, send

# Simple, strict shape check (no spaces/newlines: also prevents email header injection).
EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
LOCK_WINDOW = timedelta(minutes=15)
MAX_FAILS_EMAIL_IP = 5  # per account from one address
MAX_FAILS_IP = 20  # per address across accounts (password spraying)
MAX_FAILS_EMAIL = 50  # per account from anywhere (distributed guessing)
MIN_PASSWORD = 10
VERIFY_TTL = timedelta(hours=24)
RESET_TTL = timedelta(hours=1)
LIMITS = {  # kind -> (max events, window)
    "register_ip": (5, timedelta(hours=1)),
    "reset_email": (3, timedelta(hours=1)),
    "reset_ip": (10, timedelta(hours=1)),
    "verify_email": (5, timedelta(hours=1)),
}
COMMON_PASSWORDS = frozenset(
    {
        "password123",
        "1234567890",
        "qwertyuiop",
        "password1234",
        "iloveyou12",
        "123456789a",
        "triathlon1",
        "ironman123",
        "letmein123",
        "welcome123",
    }
)

SECRET_FIELDS = {
    "password_hash",
    "ai_key_encrypted",
    "garmin_key_encrypted",
    "garmin_token_encrypted",
    "intervals_key_encrypted",
    "session_epoch",
}
USER_TABLES = (
    Profile,
    Anchor,
    Activity,
    WellnessDay,
    CheckIn,
    StrengthLog,
    Plan,
    Workout,
    RecommendationRow,
    ChatMessage,
    AuditEvent,
    AuthToken,
    Race,
    ReturnPlan,
    ProfileSuggestion,
    StrengthRoutine,
    CustomExercise,
)


class AccountError(ValueError):
    """Message is safe to show to the user."""


class NotVerified(AccountError):
    pass


# ------------------------------------------------------------------ helpers


def check_password_strength(password: str, email: str = "") -> None:
    if len(password) < MIN_PASSWORD:
        raise AccountError(f"Use at least {MIN_PASSWORD} characters.")
    if len(password) > 256:
        raise AccountError("Password is too long.")
    lowered = password.lower()
    if lowered in COMMON_PASSWORDS or (email and email.split("@")[0].lower() in lowered):
        raise AccountError("That password is too easy to guess; choose another.")


def rate_limited(s: Session, kind: str, key: str) -> bool:
    """Record an event and report whether the limit for this kind/key is exceeded."""
    limit, window = LIMITS[kind]
    hashed = security.keyed_hash(key)
    count = s.scalar(
        select(func.count())
        .select_from(RateEvent)
        .where(RateEvent.kind == kind, RateEvent.key == hashed, RateEvent.at >= utcnow() - window)
    )
    s.add(RateEvent(kind=kind, key=hashed))
    return int(count or 0) >= limit


def _issue_token(s: Session, user: User, purpose: str, ttl: timedelta) -> str:
    # Older unused tokens of the same purpose stop working.
    s.execute(
        delete(AuthToken).where(
            AuthToken.user_id == user.id, AuthToken.purpose == purpose, AuthToken.used_at.is_(None)
        )
    )
    token, hashed = security.new_token()
    s.add(AuthToken(user_id=user.id, purpose=purpose, token_hash=hashed, expires_at=utcnow() + ttl))
    return token


def _consume_token(s: Session, token: str, purpose: str) -> User:
    row = s.scalars(
        select(AuthToken).where(
            AuthToken.token_hash == security.token_hash(token), AuthToken.purpose == purpose
        )
    ).first()
    expires = row.expires_at if row else None
    if expires is not None and expires.tzinfo is None:
        expires = expires.replace(tzinfo=utcnow().tzinfo)
    if row is None or row.used_at is not None or expires is None or expires < utcnow():
        raise AccountError("This link is invalid or has expired. Please request a new one.")
    user = s.get(User, row.user_id)
    if user is None:
        raise AccountError("This link is invalid or has expired.")
    row.used_at = utcnow()
    return user


def _send_verification(s: Session, user: User, base_url: str) -> None:
    token = _issue_token(s, user, "verify", VERIFY_TTL)
    link = f"{public_base_url(base_url)}/verify-email?token={token}"
    send(
        Mail(
            user.email,
            "Confirm your EnduranceOS email",
            f"Welcome to EnduranceOS!\n\nConfirm your email address to start: {link}\n\n"
            "The link is valid for 24 hours. If you didn't sign up, ignore this email.",
        )
    )


# ------------------------------------------------------------------ registration & verification


def register(
    s: Session, email: str, password: str, *, consent: bool, adult: bool, ip: str, base_url: str
) -> None:
    """Creates the account and emails a verification link. Same outcome shown either way."""
    email = email.strip().lower()
    if not EMAIL_PATTERN.fullmatch(email) or len(email) > 254:
        raise AccountError("Enter a valid email address.")
    if not consent:
        raise AccountError("Please accept the terms to create an account.")
    if not adult:
        raise AccountError("EnduranceOS is for adults (18+).")
    check_password_strength(password, email)
    if rate_limited(s, "register_ip", ip):
        raise AccountError("Too many sign-ups from this network. Try again later.")
    existing = s.scalars(select(User).where(User.email == email)).first()
    if existing is not None:
        send(
            Mail(
                email,
                "EnduranceOS sign-up attempt",
                "Someone tried to create an EnduranceOS account with this email. You already "
                f"have one: log in at {public_base_url(base_url)}/login or reset your password "
                "there. If this wasn't you, you can ignore this email.",
            )
        )
        return
    user = User(email=email, password_hash=security.hash_password(password), consent_at=utcnow())
    s.add(user)
    s.flush()
    s.add(AuditEvent(user_id=user.id, action="account.registered", details={"consent": True}))
    _send_verification(s, user, base_url)


def verify_email(s: Session, token: str) -> User:
    user = _consume_token(s, token, "verify")
    user.email_verified_at = user.email_verified_at or utcnow()
    s.add(AuditEvent(user_id=user.id, action="account.email_verified"))
    return user


def resend_verification(s: Session, user: User, base_url: str) -> None:
    if user.email_verified_at:
        return
    if rate_limited(s, "verify_email", user.email):
        raise AccountError("Too many emails requested. Please wait an hour.")
    _send_verification(s, user, base_url)


# ------------------------------------------------------------------ login


def _failures(s: Session, **where: str) -> int:
    query = (
        select(func.count())
        .select_from(LoginAttempt)
        .where(LoginAttempt.ok.is_(False), LoginAttempt.at >= utcnow() - LOCK_WINDOW)
    )
    for column, value in where.items():
        query = query.where(getattr(LoginAttempt, column) == value)
    return int(s.scalar(query) or 0)


def login(s: Session, email: str, password: str, ip: str) -> User:
    key, ip_key = security.email_hash(email), security.keyed_hash(ip)
    if (
        _failures(s, email_hash=key, ip=ip_key) >= MAX_FAILS_EMAIL_IP
        or _failures(s, ip=ip_key) >= MAX_FAILS_IP
        or _failures(s, email_hash=key) >= MAX_FAILS_EMAIL
    ):
        raise AccountError(
            "Too many failed attempts. Please wait 15 minutes or reset your password."
        )
    user = s.scalars(select(User).where(User.email == email.strip().lower())).first()
    if user is None:
        security.dummy_verify(password)  # same timing as a real account
        ok = False
    else:
        ok = security.verify_password(password, user.password_hash)
    s.add(LoginAttempt(email_hash=key, ip=ip_key, ok=ok))
    if not ok or user is None:
        raise AccountError("Wrong email or password.")
    if security.needs_rehash(user.password_hash):
        user.password_hash = security.hash_password(password)
    s.add(AuditEvent(user_id=user.id, action="account.login"))
    return user


# ------------------------------------------------------------------ password reset / change


def request_password_reset(s: Session, email: str, ip: str, base_url: str) -> None:
    """Always looks the same to the requester; only the real owner gets a link."""
    email = email.strip().lower()
    if rate_limited(s, "reset_ip", ip) or rate_limited(s, "reset_email", email):
        return
    user = s.scalars(select(User).where(User.email == email)).first()
    if user is None:
        return
    token = _issue_token(s, user, "reset", RESET_TTL)
    link = f"{public_base_url(base_url)}/reset-password?token={token}"
    send(
        Mail(
            email,
            "Reset your EnduranceOS password",
            f"Use this link within 1 hour to choose a new password: {link}\n\n"
            "If you didn't ask for this, ignore this email; your password stays the same.",
        )
    )
    s.add(AuditEvent(user_id=user.id, action="account.reset_requested"))


def reset_password(s: Session, token: str, new: str) -> User:
    user = _consume_token(s, token, "reset")
    check_password_strength(new, user.email)
    user.password_hash = security.hash_password(new)
    user.session_epoch += 1  # signs out every device
    user.email_verified_at = user.email_verified_at or utcnow()  # they proved inbox access
    s.add(AuditEvent(user_id=user.id, action="account.password_reset"))
    return user


def change_password(s: Session, user: User, current: str, new: str) -> None:
    if not security.verify_password(current, user.password_hash):
        raise AccountError("Current password is wrong.")
    check_password_strength(new, user.email)
    user.password_hash = security.hash_password(new)
    user.session_epoch += 1  # signs out all other devices
    s.add(AuditEvent(user_id=user.id, action="account.password_changed"))
    send(
        Mail(
            user.email,
            "Your EnduranceOS password was changed",
            "Your password was just changed and other devices were signed out. If this wasn't "
            "you, reset your password immediately.",
        )
    )


def sign_out_everywhere(s: Session, user: User) -> None:
    user.session_epoch += 1
    s.add(AuditEvent(user_id=user.id, action="account.signed_out_everywhere"))


# ------------------------------------------------------------------ export / delete


def _row(obj: object) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for column in inspect(obj).mapper.column_attrs:
        if column.key in SECRET_FIELDS or column.key == "token_hash":
            continue
        value = getattr(obj, column.key)
        out[column.key] = value.isoformat() if isinstance(value, date) else value
    return out


def export_data(s: Session, user: User) -> dict[str, Any]:
    """Everything stored about you, machine-readable. Passwords and keys are never exported."""
    workouts = list(s.scalars(select(Workout).where(Workout.user_id == user.id)))
    versions = s.scalars(
        select(WorkoutVersion).where(WorkoutVersion.workout_id.in_([w.id for w in workouts]))
    )
    data: dict[str, Any] = {
        "format": "enduranceos-export-v1",
        "exported_at": utcnow().isoformat(),
        "account": _row(user),
        "workout_versions": [_row(v) for v in versions],
    }
    for table in USER_TABLES:
        if table is AuthToken:
            continue
        rows = s.scalars(select(table).where(table.user_id == user.id))
        data[table.__tablename__] = [_row(r) for r in rows]
    s.add(AuditEvent(user_id=user.id, action="account.exported"))
    return data


def delete_account(s: Session, user: User, password: str, confirm: str) -> None:
    """Permanently delete the account and all its data (activities, plans, keys, chats...)."""
    if confirm.strip().upper() != "DELETE":
        raise AccountError("Type DELETE to confirm.")
    if not security.verify_password(password, user.password_hash):
        raise AccountError("Password is wrong.")
    workout_ids = select(Workout.id).where(Workout.user_id == user.id)
    s.execute(delete(WorkoutVersion).where(WorkoutVersion.workout_id.in_(workout_ids)))
    for table in USER_TABLES:
        s.execute(delete(table).where(table.user_id == user.id))
    s.execute(
        delete(LoginAttempt).where(LoginAttempt.email_hash == security.email_hash(user.email))
    )
    s.delete(user)
