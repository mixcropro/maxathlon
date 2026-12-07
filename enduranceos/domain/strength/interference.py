"""Strength-endurance interference validator (STRENGTH_ENGINE section 6, EVIDENCE EV-01..04).

Interference is mostly a performance concern, so severity depends on the athlete's
priority. ``hard`` conflicts are rejected by validators; ``soft`` ones are warnings that
lower placement scores. Hours are configurable policy, not universal laws.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from enduranceos.domain.activity import Sport
from enduranceos.domain.schedule import (
    PlannedSession,
    SessionKind,
    StrengthDemand,
    hours_between_end_and_start,
)
from enduranceos.domain.strength.catalog import Level


class Priority(StrEnum):
    ENDURANCE_FIRST = "endurance_first"
    BALANCED = "balanced"
    STRENGTH_FIRST = "strength_first"


class Severity(StrEnum):
    HARD = "hard"
    SOFT = "soft"


@dataclass(frozen=True, slots=True)
class InterferencePolicy:
    heavy_lower_before_key_run_h: float = 24.0
    novel_extra_h: float = 24.0
    moderate_lower_before_key_run_h: float = 12.0
    heavy_lower_before_key_bike_h: float = 18.0
    heavy_upper_before_key_swim_h: float = 12.0
    same_day_preferred_separation_h: float = 6.0
    race_heavy_lower_buffer_days: int = 5
    race_any_strength_buffer_days: int = 2
    race_novelty_buffer_days: int = 14


@dataclass(frozen=True, slots=True)
class Conflict:
    code: str
    severity: Severity
    strength_id: str
    other_id: str | None
    detail: str


def _sev(priority: Priority) -> Severity:
    return Severity.SOFT if priority == Priority.STRENGTH_FIRST else Severity.HARD


def check_interference(
    sessions: Sequence[PlannedSession],
    *,
    priority: Priority = Priority.BALANCED,
    race_dates: Sequence[date] = (),
    policy: InterferencePolicy | None = None,
) -> list[Conflict]:
    policy = policy or InterferencePolicy()
    conflicts: list[Conflict] = []
    strength = [s for s in sessions if s.sport == Sport.STRENGTH and s.strength]
    endurance = [s for s in sessions if s.sport != Sport.STRENGTH]
    for st in strength:
        demand = st.strength
        if demand is None:
            continue
        for other in endurance:
            if not other.is_key_or_quality:
                continue
            gap = hours_between_end_and_start(st, other)
            same_day = st.local_date == other.local_date
            if gap is not None and gap < 0 and not same_day:
                continue  # endurance session is before the strength session
            if same_day:
                conflicts.extend(
                    _same_day(st, demand, other, gap=gap, priority=priority, policy=policy)
                )
                continue
            if gap is None:
                continue
            conflicts.extend(
                _before_key(st, demand, other, gap=gap, priority=priority, policy=policy)
            )
        for race in race_dates:
            days = (race - st.local_date).days
            if 0 <= days < policy.race_any_strength_buffer_days:
                conflicts.append(
                    Conflict(
                        "STRENGTH_TOO_CLOSE_TO_RACE",
                        Severity.HARD,
                        st.id,
                        None,
                        f"{days} day(s) before race",
                    )
                )
            elif 0 <= days < policy.race_heavy_lower_buffer_days and demand.lower == Level.HIGH:
                conflicts.append(
                    Conflict(
                        "STRENGTH_HEAVY_LOWER_NEAR_RACE",
                        Severity.HARD,
                        st.id,
                        None,
                        f"heavy lower-body {days} day(s) before race",
                    )
                )
            if 0 <= days < policy.race_novelty_buffer_days and demand.novel:
                conflicts.append(
                    Conflict(
                        "STRENGTH_NOVELTY_NEAR_RACE",
                        Severity.HARD,
                        st.id,
                        None,
                        f"new exercises {days} day(s) before race",
                    )
                )
    return conflicts


def _before_key(
    st: PlannedSession,
    demand: StrengthDemand,
    other: PlannedSession,
    *,
    gap: float,
    priority: Priority,
    policy: InterferencePolicy,
) -> list[Conflict]:
    out: list[Conflict] = []
    run_like = other.sport == Sport.RUN or other.kind == SessionKind.BRICK
    if run_like:
        limit = policy.heavy_lower_before_key_run_h + (policy.novel_extra_h if demand.novel else 0)
        if demand.lower == Level.HIGH and gap < limit:
            out.append(
                Conflict(
                    "STRENGTH_LOWER_BEFORE_KEY_RUN",
                    _sev(priority),
                    st.id,
                    other.id,
                    f"heavy lower-body {gap:.0f} h before key run",
                )
            )
        elif demand.lower == Level.MODERATE and gap < policy.moderate_lower_before_key_run_h:
            out.append(
                Conflict(
                    "STRENGTH_LOWER_BEFORE_KEY_RUN",
                    Severity.SOFT,
                    st.id,
                    other.id,
                    f"moderate lower-body {gap:.0f} h before key run",
                )
            )
    elif other.sport == Sport.BIKE:
        if demand.lower == Level.HIGH and gap < policy.heavy_lower_before_key_bike_h:
            out.append(
                Conflict(
                    "STRENGTH_LOWER_BEFORE_KEY_BIKE",
                    Severity.SOFT,
                    st.id,
                    other.id,
                    f"heavy lower-body {gap:.0f} h before key ride",
                )
            )
    elif other.sport == Sport.SWIM and (
        demand.upper == Level.HIGH and gap < policy.heavy_upper_before_key_swim_h
    ):
        out.append(
            Conflict(
                "STRENGTH_UPPER_BEFORE_KEY_SWIM",
                Severity.SOFT,
                st.id,
                other.id,
                f"heavy upper-body {gap:.0f} h before key swim",
            )
        )
    return out


def _same_day(
    st: PlannedSession,
    demand: StrengthDemand,
    other: PlannedSession,
    *,
    gap: float | None,
    priority: Priority,
    policy: InterferencePolicy,
) -> list[Conflict]:
    out: list[Conflict] = []
    st_start, other_start = st.start_dt(), other.start_dt()
    strength_first = st_start is not None and other_start is not None and st_start < other_start
    if strength_first and priority != Priority.STRENGTH_FIRST:
        heavy_lower = demand.lower == Level.HIGH
        run_like = other.sport == Sport.RUN or other.kind == SessionKind.BRICK
        severity = Severity.HARD if heavy_lower and run_like else Severity.SOFT
        out.append(
            Conflict(
                "STRENGTH_ORDER_PRIORITY",
                severity,
                st.id,
                other.id,
                "strength scheduled before the priority endurance session",
            )
        )
    if strength_first:
        separation = gap
    elif st_start is not None and other_start is not None:
        separation = hours_between_end_and_start(other, st)
    else:
        separation = None
    if separation is not None and 0 <= separation < policy.same_day_preferred_separation_h:
        out.append(
            Conflict(
                "STRENGTH_SAME_DAY_SEPARATION",
                Severity.SOFT,
                st.id,
                other.id,
                f"only {separation:.1f} h between sessions",
            )
        )
    return out
