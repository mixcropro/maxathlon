"""Account: registration, login protection, password change, sign-out everywhere,
data export and permanent deletion (your data, your control)."""

from datetime import timedelta
from typing import Any

from sqlalchemy import delete, func, inspect, select
from sqlalchemy.orm import Session

from enduranceos import security
from enduranceos.db import (
    Activity,
    Anchor,
    AuditEvent,
    ChatMessage,
    CheckIn,
    LoginAttempt,
    Plan,
    Profile,
    RecommendationRow,
    StrengthLog,
    User,
    WellnessDay,
    Workout,
    WorkoutVersion,
    utcnow,
)

MAX_FAILS_PER_EMAIL = 5
MAX_FAILS_PER_IP = 20
LOCK_WINDOW = timedelta(minutes=15)
MIN_PASSWORD = 10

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
)


class AccountError(ValueError):
    """Message is safe to show to the user."""


def register(s: Session, email: str, password: str, consent: bool) -> User:
    email = email.strip().lower()
    if not consent:
        raise AccountError("Please accept the terms to create an account.")
    if len(password) < MIN_PASSWORD:
        raise AccountError(f"Use at least {MIN_PASSWORD} characters for the password.")
    if s.scalars(select(User).where(User.email == email)).first():
        raise AccountError("An account with this email exists; please log in.")
    user = User(email=email, password_hash=security.hash_password(password), consent_at=utcnow())
    s.add(user)
    s.flush()
    s.add(AuditEvent(user_id=user.id, action="account.registered", details={"consent": True}))
    return user


def _recent_failures(s: Session, *, email_hash: str | None = None, ip: str | None = None) -> int:
    query = (
        select(func.count())
        .select_from(LoginAttempt)
        .where(LoginAttempt.ok.is_(False), LoginAttempt.at >= utcnow() - LOCK_WINDOW)
    )
    if email_hash:
        query = query.where(LoginAttempt.email_hash == email_hash)
    if ip:
        query = query.where(LoginAttempt.ip == ip)
    return int(s.scalar(query) or 0)


def login(s: Session, email: str, password: str, ip: str) -> User:
    """Check credentials with lockout against password guessing (per account and per IP)."""
    key = security.email_hash(email)
    if (
        _recent_failures(s, email_hash=key) >= MAX_FAILS_PER_EMAIL
        or _recent_failures(s, ip=ip) >= MAX_FAILS_PER_IP
    ):
        raise AccountError("Too many failed attempts. Please wait 15 minutes and try again.")
    user = s.scalars(select(User).where(User.email == email.strip().lower())).first()
    ok = user is not None and security.verify_password(password, user.password_hash)
    s.add(LoginAttempt(email_hash=key, ip=ip[:64], ok=ok))
    if not ok or user is None:
        raise AccountError("Wrong email or password.")
    s.add(AuditEvent(user_id=user.id, action="account.login"))
    return user


def change_password(s: Session, user: User, current: str, new: str) -> None:
    if not security.verify_password(current, user.password_hash):
        raise AccountError("Current password is wrong.")
    if len(new) < MIN_PASSWORD:
        raise AccountError(f"Use at least {MIN_PASSWORD} characters for the new password.")
    user.password_hash = security.hash_password(new)
    user.session_epoch += 1  # signs out all other devices
    s.add(AuditEvent(user_id=user.id, action="account.password_changed"))


def sign_out_everywhere(s: Session, user: User) -> None:
    user.session_epoch += 1
    s.add(AuditEvent(user_id=user.id, action="account.signed_out_everywhere"))


def _row(obj: object) -> dict[str, Any]:
    mapper = inspect(obj).mapper
    out: dict[str, Any] = {}
    for column in mapper.column_attrs:
        if column.key in SECRET_FIELDS:
            continue
        value = getattr(obj, column.key)
        out[column.key] = value.isoformat() if hasattr(value, "isoformat") else value
    return out


def export_data(s: Session, user: User) -> dict[str, Any]:
    """Everything stored about you, machine-readable. API keys/passwords are never exported."""
    workouts = list(s.scalars(select(Workout).where(Workout.user_id == user.id)))
    versions = list(
        s.scalars(
            select(WorkoutVersion).where(WorkoutVersion.workout_id.in_([w.id for w in workouts]))
        )
    )
    data: dict[str, Any] = {
        "format": "enduranceos-export-v1",
        "exported_at": utcnow().isoformat(),
        "account": _row(user),
        "workout_versions": [_row(v) for v in versions],
    }
    for table in USER_TABLES:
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
