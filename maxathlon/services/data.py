"""Read the athlete's stored data as engine (domain) objects."""

import math
from dataclasses import dataclass
from datetime import UTC, date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from maxathlon.db import Activity, Anchor, CheckIn, StrengthLog, WellnessDay, utc_today
from maxathlon.domain.activity import ActivitySummary, Sport
from maxathlon.domain.anchors import Anchor as DomainAnchor
from maxathlon.domain.anchors import AnchorType, select_anchor
from maxathlon.domain.baselines import Observation
from maxathlon.domain.load import ThresholdAnchors
from maxathlon.domain.plan.workouts import AnchorValues
from maxathlon.domain.provenance import Provenance, ProvenanceKind
from maxathlon.domain.readiness import CheckIn as DomainCheckIn
from maxathlon.domain.readiness import PainQuality, PainReport, Symptom, WellnessSeries
from maxathlon.domain.strength.progression import Exposure, PerformedSet


def activities(
    s: Session, user_id: int, days: int = 120, today: date | None = None
) -> list[ActivitySummary]:
    since = (today or utc_today()) - timedelta(days=days)
    rows = s.scalars(
        select(Activity)
        .where(
            Activity.user_id == user_id,
            Activity.local_date >= since,
            Activity.duplicate_of.is_(None),
        )
        .order_by(Activity.start_utc)
    ).all()
    return [to_summary(r) for r in rows]


def to_summary(r: Activity) -> ActivitySummary:
    start = r.start_utc if r.start_utc.tzinfo else r.start_utc.replace(tzinfo=UTC)
    return ActivitySummary(
        id=f"{r.source}:{r.external_id}",
        sport=Sport(r.sport),
        start_utc=start,
        local_date=r.local_date,
        duration_s=r.duration_s,
        distance_m=r.distance_m,
        avg_power_w=r.avg_power_w,
        normalized_power_w=r.normalized_power_w,
        avg_hr_bpm=r.avg_hr_bpm,
        avg_speed_mps=r.avg_speed_mps,
        elevation_gain_m=r.elevation_gain_m,
        rpe=r.rpe,
        indoor=r.indoor,
        source=r.source,
        title=r.title,
    )


def wellness(s: Session, user_id: int, days: int = 90, today: date | None = None) -> WellnessSeries:
    since = (today or utc_today()) - timedelta(days=days)
    rows = s.scalars(
        select(WellnessDay).where(WellnessDay.user_id == user_id, WellnessDay.day >= since)
    ).all()
    hrv, rhr, sleep = [], [], []
    for r in rows:
        if r.hrv_ms and r.hrv_ms > 0:
            hrv.append(Observation(r.day, math.log(r.hrv_ms), r.source, "hrv_ln"))
        if r.resting_hr:
            rhr.append(Observation(r.day, r.resting_hr, r.source, "resting_hr_daily"))
        if r.sleep_s:
            sleep.append(Observation(r.day, r.sleep_s, r.source, "sleep_total"))
    return WellnessSeries(hrv, rhr, sleep)


def checkin_for(s: Session, user_id: int, day: date) -> DomainCheckIn | None:
    row = s.scalars(select(CheckIn).where(CheckIn.user_id == user_id, CheckIn.day == day)).first()
    return to_checkin(row.day, row.data) if row else None


def _list(d: dict[str, Any], key: str) -> list[Any]:
    value = d.get(key)
    return value if isinstance(value, list) else []


def to_checkin(day: date, d: dict[str, Any]) -> DomainCheckIn:
    def opt_int(key: str) -> int | None:
        v = d.get(key)
        return int(v) if isinstance(v, (int, float, str)) and str(v).strip() != "" else None

    pains = []
    for p in _list(d, "pains"):
        if isinstance(p, dict) and p.get("area"):
            pains.append(
                PainReport(
                    area=str(p["area"]),
                    severity=int(p.get("severity", 0)),
                    quality=PainQuality(p.get("quality", "ache")),
                    altered_gait=bool(p.get("altered_gait")),
                    cannot_bear_weight=bool(p.get("cannot_bear_weight")),
                    bony_point_tenderness=bool(p.get("bony_point_tenderness")),
                    worsens_with_impact=bool(p.get("worsens_with_impact")),
                )
            )
    known = Symptom._value2member_map_
    symptoms = frozenset(Symptom(x) for x in _list(d, "symptoms") if x in known)
    restrictions = frozenset(str(x) for x in _list(d, "restrictions"))
    raw_cycle = d.get("cycle")
    cycle: dict[str, Any] = raw_cycle if isinstance(raw_cycle, dict) else {}
    return DomainCheckIn(
        local_date=day,
        symptoms=symptoms,
        pains=tuple(pains),
        fatigue=opt_int("fatigue"),
        soreness=opt_int("soreness"),
        sleep_quality=opt_int("sleep_quality"),
        stress=opt_int("stress"),
        motivation=opt_int("motivation"),
        professional_restrictions=restrictions,
        cycle_severity=int(cycle["severity"]) if str(cycle.get("severity", "")).isdigit() else None,
        cycle_symptoms=frozenset(str(x) for x in cycle.get("symptoms", []) if isinstance(x, str)),
    )


@dataclass(frozen=True, slots=True)
class CurrentAnchors:
    ftp: DomainAnchor | None
    run_threshold: DomainAnchor | None
    css: DomainAnchor | None
    run_lthr: DomainAnchor | None
    bike_lthr: DomainAnchor | None
    vdot: DomainAnchor | None

    def threshold(self) -> ThresholdAnchors:
        return ThresholdAnchors(
            ftp_w=self.ftp.value if self.ftp else None,
            run_threshold_speed_mps=self.run_threshold.value if self.run_threshold else None,
            css_mps=self.css.value if self.css else None,
        )

    def targets(self, sport: Sport) -> AnchorValues:
        lthr = self.bike_lthr if sport == Sport.BIKE else self.run_lthr
        return AnchorValues(
            ftp_w=self.ftp.value if self.ftp else None,
            run_threshold_mps=self.run_threshold.value if self.run_threshold else None,
            css_mps=self.css.value if self.css else None,
            lthr_bpm=lthr.value if lthr else None,
        )


def anchors(s: Session, user_id: int, today: date | None = None) -> CurrentAnchors:
    today = today or utc_today()
    rows = s.scalars(select(Anchor).where(Anchor.user_id == user_id)).all()
    pool = [
        DomainAnchor(
            AnchorType(r.type),
            r.value,
            r.method,
            r.measured_on,
            Provenance(ProvenanceKind(r.provenance), r.note or r.method),
            r.confirmed,
        )
        for r in rows
        if r.type in AnchorType._value2member_map_
    ]

    def pick(t: AnchorType) -> DomainAnchor | None:
        return select_anchor(pool, t, today)

    from maxathlon.services.profile import latest_profile

    form = latest_profile(s, user_id)
    hr_ok = not (form and form.hr_medication)  # e.g. beta-blockers: HR targets unreliable
    return CurrentAnchors(
        pick(AnchorType.FTP),
        pick(AnchorType.RUN_THRESHOLD_SPEED),
        pick(AnchorType.CSS),
        pick(AnchorType.RUN_LTHR) if hr_ok else None,
        pick(AnchorType.BIKE_LTHR) if hr_ok else None,
        pick(AnchorType.VDOT),
    )


def strength_history(s: Session, user_id: int) -> list[Exposure]:
    rows = s.scalars(
        select(StrengthLog).where(StrengthLog.user_id == user_id).order_by(StrengthLog.day)
    ).all()
    return [
        Exposure(
            r.day,
            r.exercise_key,
            tuple(
                PerformedSet(
                    int(x.get("reps", 0)),
                    x.get("load_kg"),
                    x.get("rir"),
                    bool(x.get("technique_ok", True)),
                    int(x.get("pain", 0)),
                )
                for x in r.sets
            ),
            r.equipment_id or None,
        )
        for r in rows
    ]
