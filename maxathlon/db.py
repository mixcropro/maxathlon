"""Database models and session handling (SQLAlchemy 2.0).

- Local: SQLite file (no setup). Production: PostgreSQL via DATABASE_URL (e.g. Neon on Vercel).
- Every athlete-owned row has ``user_id``. Services always filter by the logged-in user's id;
  a user id is never accepted from request input.
- Workouts are versioned: ``Workout`` is the calendar slot, ``WorkoutVersion`` rows are
  immutable prescriptions. ``original_version`` and ``current_version`` point into them.
"""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, time
from typing import Any, ClassVar

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    Time,
    UniqueConstraint,
    create_engine,
    event,
    inspect,
    text,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.pool import NullPool, StaticPool


def utcnow() -> datetime:
    return datetime.now(UTC)


def utc_today() -> date:
    """Fallback "today" when no athlete-local date is available (prefer sync.now_local_date)."""
    return utcnow().date()


class Base(DeclarativeBase):
    type_annotation_map: ClassVar[dict[Any, Any]] = {dict[str, Any]: JSON, list[Any]: JSON}


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    name: Mapped[str] = mapped_column(String(100), default="")
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # AI: provider "none" means no-AI mode. Keys are stored encrypted (see security.py).
    ai_provider: Mapped[str] = mapped_column(String(32), default="none")
    ai_model: Mapped[str] = mapped_column(String(100), default="")
    ai_thinking: Mapped[str] = mapped_column(String(16), default="")
    ai_base_url: Mapped[str] = mapped_column(String(255), default="")
    nutrition_token_hash: Mapped[str] = mapped_column(String(128), default="")
    ai_key_encrypted: Mapped[str] = mapped_column(Text, default="")
    # Integrations (encrypted credentials) and sync state.
    garmin_key_encrypted: Mapped[str] = mapped_column(Text, default="")
    garmin_token_encrypted: Mapped[str] = mapped_column(Text, default="")
    intervals_key_encrypted: Mapped[str] = mapped_column(Text, default="")
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_sync_status: Mapped[str] = mapped_column(String(255), default="")
    auto_apply_reductions: Mapped[bool] = mapped_column(Boolean, default=False)
    # Security: bumping the epoch signs out every existing session (password change etc.).
    session_epoch: Mapped[int] = mapped_column(Integer, default=0)
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    email_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class AuthToken(Base):
    """Single-use email tokens (verify email, reset password). Only a hash is stored."""

    __tablename__ = "auth_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    purpose: Mapped[str] = mapped_column(String(16))  # verify | reset
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RateEvent(Base):
    """Generic rate limiting (registrations, reset requests, emails) by hashed key."""

    __tablename__ = "rate_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), index=True)
    key: Mapped[str] = mapped_column(String(64), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class LoginAttempt(Base):
    """Failed/successful logins, used to lock out password guessing. No passwords stored."""

    __tablename__ = "login_attempts"
    id: Mapped[int] = mapped_column(primary_key=True)
    email_hash: Mapped[str] = mapped_column(String(64), index=True)
    ip: Mapped[str] = mapped_column(String(64), index=True)
    ok: Mapped[bool] = mapped_column(Boolean)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class Profile(Base):
    """Athlete profile (onboarding answers). Each save creates a new version row."""

    __tablename__ = "profiles"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    data: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("user_id", "version"),)


class Anchor(Base):
    """Physiological anchors (FTP, threshold pace, CSS, LTHR...) with method and provenance."""

    __tablename__ = "anchors"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    type: Mapped[str] = mapped_column(String(40))
    value: Mapped[float] = mapped_column(Float)
    method: Mapped[str] = mapped_column(String(40))  # field_test | race | estimate | self_reported
    measured_on: Mapped[date] = mapped_column(Date)
    provenance: Mapped[str] = mapped_column(String(40))  # measured | estimated | calculated ...
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str] = mapped_column(String(255), default="")


class Activity(Base):
    __tablename__ = "activities"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(32))  # garmin | intervals_icu | upload_fit | manual
    external_id: Mapped[str] = mapped_column(String(128))
    sport: Mapped[str] = mapped_column(String(20))
    start_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    local_date: Mapped[date] = mapped_column(Date, index=True)
    duration_s: Mapped[float] = mapped_column(Float)
    distance_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    avg_power_w: Mapped[float | None] = mapped_column(Float, nullable=True)
    normalized_power_w: Mapped[float | None] = mapped_column(Float, nullable=True)
    avg_hr_bpm: Mapped[float | None] = mapped_column(Float, nullable=True)
    avg_speed_mps: Mapped[float | None] = mapped_column(Float, nullable=True)
    elevation_gain_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    rpe: Mapped[float | None] = mapped_column(Float, nullable=True)
    indoor: Mapped[bool] = mapped_column(Boolean, default=False)
    title: Mapped[str] = mapped_column(String(200), default="")  # untrusted text
    duplicate_of: Mapped[int | None] = mapped_column(Integer, nullable=True)
    workout_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # matched plan slot
    extra: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    __table_args__ = (UniqueConstraint("user_id", "source", "external_id"),)


class WellnessDay(Base):
    __tablename__ = "wellness_days"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    day: Mapped[date] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(32))
    hrv_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    resting_hr: Mapped[float | None] = mapped_column(Float, nullable=True)
    sleep_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    sleep_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    body_battery: Mapped[float | None] = mapped_column(Float, nullable=True)
    stress: Mapped[float | None] = mapped_column(Float, nullable=True)
    weight_kg: Mapped[float | None] = mapped_column(Float, nullable=True)
    kcal_consumed: Mapped[float | None] = mapped_column(Float, nullable=True)
    carbs_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    protein_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    fat_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    __table_args__ = (UniqueConstraint("user_id", "day", "source"),)


class CheckIn(Base):
    __tablename__ = "checkins"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    day: Mapped[date] = mapped_column(Date)
    data: Mapped[dict[str, Any]] = mapped_column(JSON)  # structured fields only
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("user_id", "day"),)


class StrengthLog(Base):
    __tablename__ = "strength_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    exercise_key: Mapped[str] = mapped_column(String(64))
    equipment_id: Mapped[str] = mapped_column(String(64), default="")
    sets: Mapped[list[Any]] = mapped_column(JSON)  # [{reps, load_kg, rir, technique_ok, pain}]
    source: Mapped[str] = mapped_column(String(32), default="manual")
    note: Mapped[str] = mapped_column(String(255), default="")


class StrengthRoutine(Base):
    """One of your own strength days (e.g. "Push", "Legs", "Upper A"); any number of them."""

    __tablename__ = "strength_routines"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(60))
    position: Mapped[int] = mapped_column(Integer, default=0)  # rotation order
    # [{exercise_key, sets, rep_min, rep_max, rir, increment_kg, start_load_kg}]
    exercises: Mapped[list[Any]] = mapped_column(JSON, default=list)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("user_id", "name"),)


class CustomExercise(Base):
    """An exercise you added that isn't in the catalog (key starts with "my_")."""

    __tablename__ = "custom_exercises"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(80))
    region: Mapped[str] = mapped_column(String(10))  # lower | upper | core | full
    compound: Mapped[bool] = mapped_column(Boolean, default=False)
    increment_kg: Mapped[float | None] = mapped_column(Float, nullable=True)
    __table_args__ = (UniqueConstraint("user_id", "key"),)


class Plan(Base):
    __tablename__ = "plans"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    goal: Mapped[dict[str, Any]] = mapped_column(JSON)
    weeks: Mapped[list[Any]] = mapped_column(JSON)  # periodization summary
    notes: Mapped[list[Any]] = mapped_column(JSON, default=list)  # feasibility/reason codes


class Workout(Base):
    """A calendar slot. Content lives in immutable WorkoutVersion rows."""

    __tablename__ = "workouts"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    plan_id: Mapped[int | None] = mapped_column(
        ForeignKey("plans.id", ondelete="SET NULL"), nullable=True
    )
    local_date: Mapped[date] = mapped_column(Date, index=True)
    start_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    sport: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(20))
    key: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default="scheduled")
    source: Mapped[str] = mapped_column(
        String(20), default="engine"
    )  # engine|manual|external_import
    original_version: Mapped[int] = mapped_column(Integer, default=1)
    current_version: Mapped[int] = mapped_column(Integer, default=1)
    feedback: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # RPE, notes after


class WorkoutVersion(Base):
    __tablename__ = "workout_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    workout_id: Mapped[int] = mapped_column(
        ForeignKey("workouts.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    content: Mapped[dict[str, Any]] = mapped_column(JSON)  # title, duration, steps, strength...
    reason_codes: Mapped[list[Any]] = mapped_column(JSON, default=list)
    created_by: Mapped[str] = mapped_column(String(32), default="engine")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("workout_id", "version"),)


class RecommendationRow(Base):
    __tablename__ = "recommendations"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    workout_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(String(16))  # engine | ai | human
    status: Mapped[str] = mapped_column(String(32))
    draft: Mapped[dict[str, Any]] = mapped_column(JSON)  # recommendation.schema.json document
    policy: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Race(Base):
    """Races in the season besides (or including) the goal race: priority A, B or C."""

    __tablename__ = "races"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100), default="")
    day: Mapped[date] = mapped_column(Date, index=True)
    goal_type: Mapped[str] = mapped_column(String(32))  # GoalType value (distance/type)
    priority: Mapped[str] = mapped_column(String(1))  # A | B | C
    notes: Mapped[str] = mapped_column(String(300), default="")


class ReturnPlan(Base):
    """Graded return to training after illness or injury (one active at a time)."""

    __tablename__ = "return_plans"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # illness | injury
    area: Mapped[str] = mapped_column(String(32), default="")
    days_off: Mapped[int] = mapped_column(Integer, default=3)
    stage: Mapped[int] = mapped_column(Integer, default=1)
    stage_started: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | done | stopped
    history: Mapped[list[Any]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ProfileSuggestion(Base):
    """A value found in Garmin/Intervals/your history that could update your profile."""

    __tablename__ = "profile_suggestions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    field: Mapped[str] = mapped_column(String(48))  # profile field name or "anchor:<type>"
    value: Mapped[dict[str, Any]] = mapped_column(JSON)  # {"value": ..., "display": "..."}
    source: Mapped[str] = mapped_column(String(48))
    note: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(
        String(16), default="pending"
    )  # pending | applied | dismissed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(16))  # user | assistant
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    action: Mapped[str] = mapped_column(String(64))
    subject: Mapped[str] = mapped_column(String(64), default="")
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # no raw health text
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ------------------------------------------------------------------ engine / sessions

_engine: Engine | None = None
_factory: sessionmaker[Session] | None = None


def database_url() -> str:
    url = (
        os.environ.get("DATABASE_URL")
        or os.environ.get("POSTGRES_URL")  # name used by some Vercel storage integrations
        or "sqlite:///./maxathlon.db"
    )
    # Neon/Vercel provide postgres:// or postgresql:// URLs; use the psycopg 3 driver.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


def engine() -> Engine:
    global _engine, _factory
    if _engine is None:
        url = database_url()
        # Serverless: no long-lived pool (use the provider's pooled connection string).
        kwargs: dict[str, Any] = {}
        if url.startswith("postgresql"):
            kwargs = {"poolclass": NullPool}
        elif url.startswith("sqlite"):
            kwargs = {"connect_args": {"check_same_thread": False}}
            if url in ("sqlite://", "sqlite:///:memory:"):
                kwargs["poolclass"] = StaticPool  # one shared in-memory database
        _engine = create_engine(url, **kwargs)
        if url.startswith("sqlite"):
            # Enforce foreign keys (ON DELETE CASCADE) like PostgreSQL does.
            event.listen(_engine, "connect", lambda conn, _: conn.execute("PRAGMA foreign_keys=ON"))
        Base.metadata.create_all(_engine)
        _ensure_additive_columns(_engine)
        _factory = sessionmaker(_engine, expire_on_commit=False)
    return _engine


def _timestamp_ddl(dialect_name: str) -> str:
    return "TIMESTAMP WITH TIME ZONE" if dialect_name == "postgresql" else "DATETIME"


def _ensure_additive_columns(eng: Engine) -> None:
    """Add columns introduced after initial DB creation (SQLite/Postgres)."""
    insp = inspect(eng)
    ts = _timestamp_ddl(eng.dialect.name)
    migrations: dict[str, list[tuple[str, str]]] = {
        "users": [
            ("session_epoch", "INTEGER NOT NULL DEFAULT 1"),
            ("consent_at", ts),
            ("email_verified_at", ts),
            ("ai_thinking", "VARCHAR(16) NOT NULL DEFAULT ''"),
            ("nutrition_token_hash", "VARCHAR(128) NOT NULL DEFAULT ''"),
        ],
        "wellness_days": [
            ("kcal_consumed", "FLOAT"),
            ("carbs_g", "FLOAT"),
            ("protein_g", "FLOAT"),
            ("fat_g", "FLOAT"),
        ],
        "strength_logs": [
            ("note", "VARCHAR(255) NOT NULL DEFAULT ''"),
        ],
    }
    with eng.begin() as conn:
        for table, columns in migrations.items():
            if not insp.has_table(table):
                continue
            existing = {c["name"] for c in insp.get_columns(table)}
            for name, ddl in columns:
                if name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


@contextmanager
def session() -> Iterator[Session]:
    engine()
    if _factory is None:  # pragma: no cover - engine() always sets it
        raise RuntimeError("database not initialised")
    with _factory() as s, s.begin():
        yield s


def reset_for_tests(url: str = "sqlite://") -> None:
    global _engine, _factory
    os.environ["DATABASE_URL"] = url
    _engine = None
    _factory = None
