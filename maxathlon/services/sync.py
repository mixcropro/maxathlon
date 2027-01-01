"""Data sync and imports: Garmin (official Personal API), Intervals.icu, files, spreadsheets.

All imports go through ``store_activity`` so deduplication works across sources:
the same ride from Garmin and Intervals.icu is linked, never double counted.
"""

import os
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from maxathlon import security
from maxathlon.db import (
    Activity,
    AuditEvent,
    User,
    WellnessDay,
    Workout,
    WorkoutVersion,
    utc_today,
    utcnow,
)
from maxathlon.domain.activity import ActivitySummary
from maxathlon.domain.dedupe import Fingerprint, Match, classify
from maxathlon.integrations import garmin, intervals
from maxathlon.integrations.files import ImportRejected, parse_activity_file
from maxathlon.services.data import to_summary

SYNC_LOOKBACK_DAYS = int(os.environ.get("SYNC_LOOKBACK_DAYS", "3"))
FIRST_SYNC_DAYS = 60  # backfill so baselines (HRV, resting HR) work from day one


@dataclass(slots=True)
class SyncResult:
    activities_new: int = 0
    activities_linked: int = 0
    wellness_days: int = 0
    errors: list[str] = field(default_factory=list)

    def text(self) -> str:
        parts = [f"{self.activities_new} new activities", f"{self.wellness_days} wellness days"]
        if self.activities_linked:
            parts.append(f"{self.activities_linked} duplicates linked")
        if self.errors:
            parts.append("errors: " + "; ".join(self.errors))
        return ", ".join(parts)


def store_activity(
    s: Session,
    user_id: int,
    a: ActivitySummary,
    external_id: str,
    extra: dict[str, object] | None = None,
) -> str:
    """Insert or update one activity; returns 'new', 'updated' or 'linked'."""
    existing = s.scalars(
        select(Activity).where(
            Activity.user_id == user_id,
            Activity.source == a.source,
            Activity.external_id == external_id,
        )
    ).first()
    fields = {
        "sport": a.sport.value,
        "start_utc": a.start_utc,
        "local_date": a.local_date,
        "duration_s": a.duration_s,
        "distance_m": a.distance_m,
        "avg_power_w": a.avg_power_w,
        "normalized_power_w": a.normalized_power_w,
        "avg_hr_bpm": a.avg_hr_bpm,
        "avg_speed_mps": a.avg_speed_mps,
        "elevation_gain_m": a.elevation_gain_m,
        "indoor": a.indoor,
        "title": a.title[:200],
    }
    if existing:
        for k, v in fields.items():
            setattr(existing, k, v)
        if extra:
            existing.extra = {**(existing.extra or {}), **extra}
        return "updated"
    row = Activity(
        user_id=user_id,
        source=a.source,
        external_id=external_id,
        rpe=a.rpe,
        extra=dict(extra or {}),
        **fields,
    )
    # Link duplicates from other sources (same session recorded twice).
    window = list(
        s.scalars(
            select(Activity).where(
                Activity.user_id == user_id,
                Activity.local_date.between(
                    a.local_date - timedelta(days=1), a.local_date + timedelta(days=1)
                ),
                Activity.duplicate_of.is_(None),
            )
        ).all()
    )
    for other in window:
        if classify(Fingerprint(a), Fingerprint(to_summary(other))) in (
            Match.LIKELY_SAME,
            Match.DUPLICATE,
        ):
            row.duplicate_of = other.id
            s.add(row)
            return "linked"
    s.add(row)
    return "new"


def _upsert_wellness(
    s: Session, user_id: int, day: date, source: str, **values: float | None
) -> None:
    row = s.scalars(
        select(WellnessDay).where(
            WellnessDay.user_id == user_id, WellnessDay.day == day, WellnessDay.source == source
        )
    ).first()
    if row is None:
        row = WellnessDay(user_id=user_id, day=day, source=source)
        s.add(row)
    for k, v in values.items():
        if v is not None:
            setattr(row, k, v)


def sync_garmin(
    s: Session, user: User, today: date | None = None, *, lookback_days: int | None = None
) -> SyncResult:
    result = SyncResult()
    key = security.decrypt(user.garmin_key_encrypted)
    if not key:
        return result
    today = today or utc_today()
    first = user.last_sync_at is None
    days_back = (
        max(1, min(FIRST_SYNC_DAYS, lookback_days))
        if lookback_days is not None
        else (FIRST_SYNC_DAYS if first else SYNC_LOOKBACK_DAYS)
    )
    start = today - timedelta(days=days_back)
    cached = None
    token_raw = security.decrypt(user.garmin_token_encrypted)
    if token_raw and "|" in token_raw:
        value, exp = token_raw.rsplit("|", 1)
        try:
            cached = garmin.Token(value, float(exp))
        except ValueError:
            cached = None
    client = garmin.GarminClient(key, cached_token=cached)
    try:
        for raw in client.activities(start, today):
            mapped = garmin.map_activity(raw)
            if mapped is None:
                continue
            outcome = store_activity(
                s,
                user.id,
                mapped.summary,
                mapped.external_id,
                {
                    "garmin_type": mapped.type_key,
                    "provider_tss": mapped.provider_tss,
                    "event_type": mapped.event_type,
                    **mapped.metrics,
                },
            )
            result.activities_new += outcome == "new"
            result.activities_linked += outcome == "linked"
        days = garmin.map_wellness(
            client.hrv(start, today),
            client.sleep(start, today),
            client.daily_summaries(start, today),
        )
        for d in days.values():
            _upsert_wellness(
                s,
                user.id,
                d.day,
                "garmin",
                hrv_ms=d.hrv_ms,
                resting_hr=d.resting_hr,
                sleep_s=d.sleep_s,
                sleep_score=d.sleep_score,
                body_battery=d.body_battery_high,
                stress=d.stress_avg,
                kcal_consumed=d.kcal_consumed,
            )
        result.wellness_days = len(days)
    except garmin.GarminError as exc:
        result.errors.append(str(exc))
    finally:
        if client.token:
            user.garmin_token_encrypted = security.encrypt(
                f"{client.token.value}|{client.token.expires_at}"
            )
        client.close()
    return result


def sync_intervals(
    s: Session, user: User, today: date | None = None, *, lookback_days: int | None = None
) -> SyncResult:
    result = SyncResult()
    key = security.decrypt(user.intervals_key_encrypted)
    if not key:
        return result
    today = today or utc_today()
    days_back = (
        max(1, min(FIRST_SYNC_DAYS, lookback_days))
        if lookback_days is not None
        else (FIRST_SYNC_DAYS if user.last_sync_at is None else SYNC_LOOKBACK_DAYS)
    )
    start = today - timedelta(days=days_back)
    client = intervals.IntervalsClient(key)
    try:
        for raw in client.activities(start, today):
            m = intervals.map_activity(raw)
            if m:
                outcome = store_activity(
                    s, user.id, m.summary, m.external_id, {"upstream": m.upstream}
                )
                result.activities_new += outcome == "new"
                result.activities_linked += outcome == "linked"
        w = intervals.map_wellness(client.wellness(start, today))
        days: dict[date, dict[str, float]] = {}
        for o in w.hrv_ln_rmssd:
            days.setdefault(o.day, {})["hrv_ms"] = round(2.718281828**o.value, 1)
        for o in w.resting_hr:
            days.setdefault(o.day, {})["resting_hr"] = o.value
        for o in w.sleep_seconds:
            days.setdefault(o.day, {})["sleep_s"] = o.value
        for d_nut, nut in w.nutrition.items():
            entry = days.setdefault(d_nut, {})
            if nut.kcal is not None:
                entry["kcal_consumed"] = nut.kcal
            if nut.carbs_g is not None:
                entry["carbs_g"] = nut.carbs_g
            if nut.protein_g is not None:
                entry["protein_g"] = nut.protein_g
            if nut.fat_g is not None:
                entry["fat_g"] = nut.fat_g
        for d, vals in days.items():
            _upsert_wellness(s, user.id, d, "intervals", **vals)
        result.wellness_days = len(days)
        _sync_intervals_events(s, user.id, client, today)
    except intervals.ProviderError as exc:
        result.errors.append(str(exc))
    finally:
        client.close()
    return result


def _sync_intervals_events(
    s: Session, user_id: int, client: intervals.IntervalsClient, today: date
) -> int:
    """Import upcoming planned workouts (e.g. MyWhoosh) idempotently; respect athlete removals."""
    from maxathlon.services.plan import active_plan, current_content

    events = intervals.map_events(client.events(today, today + timedelta(days=14)))
    if not events:
        return 0
    existing_ids = {
        str(current_content(s, w)[0].get("external_id") or "")
        for w in s.scalars(
            select(Workout).where(Workout.user_id == user_id, Workout.source == "intervals_icu")
        )
    }
    p = active_plan(s, user_id)
    added = 0
    for ev in events:
        k = f"icu:{ev.external_id}"
        if k in existing_ids:
            continue  # keep athlete edits/cancellations intact
        note = f"Planned TSS ~{round(ev.icu_training_load)}" if ev.icu_training_load else ""
        content: dict[str, Any] = {
            "external_id": k,
            "title": ev.title,
            "duration_s": ev.duration_s,
            "sport": ev.sport.value,
            "kind": ev.kind.value,
            "stimulus": ev.description or f"Synced from Intervals.icu ({ev.sport.value}).",
            "note": note,
            "steps": [],
        }
        w = Workout(
            user_id=user_id,
            plan_id=p.id if p else None,
            local_date=ev.local_date,
            sport=ev.sport.value,
            kind=ev.kind.value,
            key=ev.kind.value in ("threshold", "vo2", "race_pace", "tempo"),
            source="intervals_icu",
            status="planned",
            current_version=1,
        )
        s.add(w)
        s.flush()
        s.add(
            WorkoutVersion(
                workout_id=w.id,
                version=1,
                content=content,
                reason_codes=["INTERVALS_CALENDAR_EVENT"],
                created_by="intervals_icu",
            )
        )
        added += 1
    return added


def _link_existing_duplicates(s: Session, user_id: int) -> None:
    """Link any existing unlinked duplicate activities (e.g. Garmin Edge + MyWhoosh)."""
    rows = list(
        s.scalars(
            select(Activity)
            .where(Activity.user_id == user_id, Activity.duplicate_of.is_(None))
            .order_by(Activity.start_utc, Activity.id)
        )
    )
    fps = [(r, Fingerprint(to_summary(r))) for r in rows]
    for i, (r, fp) in enumerate(fps):
        if r.duplicate_of is not None:
            continue
        for other, other_fp in fps[:i]:
            if other.duplicate_of is not None:
                continue
            if abs((r.local_date - other.local_date).days) > 1:
                continue
            if classify(fp, other_fp) in (Match.LIKELY_SAME, Match.DUPLICATE):
                # Prefer keeping Garmin as primary if one is Garmin
                if r.source == "garmin" and other.source != "garmin":
                    other.duplicate_of = r.id
                else:
                    r.duplicate_of = other.id
                break


def sync_user(
    s: Session, user: User, *, lookback_days: int | None = None, include_files: bool = False
) -> SyncResult:
    total = SyncResult()
    for fn in (sync_garmin, sync_intervals):
        r = fn(s, user, lookback_days=lookback_days)
        total.activities_new += r.activities_new
        total.activities_linked += r.activities_linked
        total.wellness_days += r.wellness_days
        total.errors += r.errors
    _link_existing_duplicates(s, user.id)
    from maxathlon.services.matching import match_recent

    today = now_local_date(user)
    matched = match_recent(s, user.id, today)
    _maybe_refresh_profile(s, user, today, allow_files=include_files)
    user.last_sync_at = utcnow()
    user.last_sync_status = (
        total.text() + (f", {matched} workouts recognised" if matched else "")
    )[:255]
    s.add(AuditEvent(user_id=user.id, action="sync", details={"result": total.text()[:500]}))
    return total


MANUAL_SYNC_MIN_INTERVAL = timedelta(minutes=2)


def recently_synced(user: User) -> bool:
    """Throttle manual syncs so the app can't be used to hammer provider APIs."""
    last = user.last_sync_at
    if last is None:
        return False
    if last.tzinfo is None:
        last = last.replace(tzinfo=utcnow().tzinfo)
    return utcnow() - last < MANUAL_SYNC_MIN_INTERVAL


def _last_event(s: Session, user_id: int, action: str) -> datetime | None:
    last = s.scalars(
        select(AuditEvent.created_at)
        .where(AuditEvent.user_id == user_id, AuditEvent.action == action)
        .order_by(AuditEvent.id.desc())
    ).first()
    if last is not None and last.tzinfo is None:
        last = last.replace(tzinfo=utcnow().tzinfo)
    return last


def _maybe_refresh_profile(
    s: Session, user: User, today: date, *, allow_files: bool = False
) -> None:
    """Daily: look for changed benchmarks/profile values; weekly (cron): FTP from ride files."""
    from maxathlon.services import profile_sources

    now = utcnow()
    last_check = _last_event(s, user.id, "profile_sources.checked")
    if last_check is not None and now - last_check < timedelta(hours=24):
        return
    last_files = _last_event(s, user.id, "profile_sources.files_checked")
    with_files = allow_files and (last_files is None or now - last_files > timedelta(days=7))
    try:
        profile_sources.refresh(s, user, today, include_files=with_files)
    except Exception:  # noqa: BLE001 - a profile check must never break the sync itself
        s.add(AuditEvent(user_id=user.id, action="profile_sources.error"))
    s.add(AuditEvent(user_id=user.id, action="profile_sources.checked"))
    if with_files:
        s.add(AuditEvent(user_id=user.id, action="profile_sources.files_checked"))


def sync_due(user: User, minutes: int = 30) -> bool:
    if not (user.garmin_key_encrypted or user.intervals_key_encrypted):
        return False
    last = user.last_sync_at
    if last is None:
        return True
    if last.tzinfo is None:
        last = last.replace(tzinfo=utcnow().tzinfo)
    return utcnow() - last > timedelta(minutes=minutes)


def import_file(s: Session, user: User, data: bytes) -> str:
    try:
        parsed = parse_activity_file(data, user.timezone)
    except ImportRejected as exc:
        return f"Import rejected: {exc}"
    except Exception:  # noqa: BLE001 - malformed files must never crash the app
        return "Import rejected: the file could not be read."
    outcome = store_activity(
        s,
        user.id,
        parsed.summary,
        parsed.checksum_sha256[:32],
        {"quality": list(parsed.quality_flags), "decoupling_percent": parsed.decoupling_percent},
    )
    from maxathlon.services.matching import match_recent

    matched = match_recent(s, user.id, now_local_date(user))
    if matched:
        return "Activity imported and recognised as your planned workout."
    return {
        "new": "Activity imported.",
        "updated": "Activity updated.",
        "linked": "Already had this session from another source; linked it.",
    }[outcome]


def now_local_date(user: User) -> date:
    from zoneinfo import ZoneInfo

    try:
        return datetime.now(ZoneInfo(user.timezone)).date()
    except Exception:  # noqa: BLE001 - invalid timezone setting falls back to UTC
        return datetime.now(ZoneInfo("UTC")).date()
