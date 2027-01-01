"""Strength progression (STRENGTH_ENGINE sections 8-10).

Double progression by default: build reps within the range at the target RIR with good
technique; once every work set reaches the top of the range for N exposures, add the
smallest practical increment and return to the bottom of the range.

Hard rules (property-tested):
- Never increase load after an exposure with failed effort, poor technique, or pain.
- No automated 1RM testing; new exercises start with familiarization.
- History is matched per exercise AND equipment id (machine stacks are not comparable).
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from enum import StrEnum

ALGORITHM_VERSION = "double_progression_v1"


@dataclass(frozen=True, slots=True)
class PerformedSet:
    reps: int
    load_kg: float | None = None
    rir: float | None = None
    technique_ok: bool = True
    pain: int = 0  # 0..10 during the set

    def __post_init__(self) -> None:
        if self.reps < 0:
            raise ValueError("reps must be >= 0")
        if self.load_kg is not None and (not math.isfinite(self.load_kg) or self.load_kg < 0):
            raise ValueError("load must be >= 0")
        if self.rir is not None and not 0 <= self.rir <= 10:
            raise ValueError("rir must be within 0..10")
        if not 0 <= self.pain <= 10:
            raise ValueError("pain must be within 0..10")


@dataclass(frozen=True, slots=True)
class Exposure:
    day: date
    exercise_key: str
    sets: tuple[PerformedSet, ...]
    equipment_id: str | None = None  # e.g. "home_db_set", "gym_a_leg_press"


@dataclass(frozen=True, slots=True)
class Prescription:
    exercise_key: str
    sets: int
    rep_min: int
    rep_max: int
    rir_min: float
    rir_max: float
    load_kg: float | None = None  # None = bodyweight/band or not yet established
    equipment_id: str | None = None

    def __post_init__(self) -> None:
        if not 1 <= self.sets <= 10:
            raise ValueError("sets must be 1..10")
        if not 1 <= self.rep_min <= self.rep_max:
            raise ValueError("rep range invalid")
        if not 0 <= self.rir_min <= self.rir_max <= 10:
            raise ValueError("rir range invalid")


class Action(StrEnum):
    START = "start"
    PROGRESS_LOAD = "progress_load"
    PROGRESS_REPS_OR_VARIANT = "progress_reps_or_variant"
    REPEAT = "repeat"
    REGRESS = "regress"
    REDUCE_FOR_READINESS = "reduce_for_readiness"
    DELOAD = "deload"
    STOP = "stop"


@dataclass(frozen=True, slots=True)
class ProgressionPolicy:
    exposures_to_progress: int = 1
    max_relative_jump: float = 0.10
    pain_stop_threshold: int = 4
    regress_fraction: float = 0.90
    deload_window: int = 3
    deload_failures: int = 2


@dataclass(frozen=True, slots=True)
class Decision:
    action: Action
    next: Prescription | None
    reason_codes: tuple[str, ...]
    e1rm_kg: float | None = None  # estimated, for trend only
    algorithm_version: str = ALGORITHM_VERSION


def round_down(value: float, increment: float | None) -> float:
    if not increment:
        return value
    return math.floor(value / increment + 1e-9) * increment


def estimated_1rm(sets: Sequence[PerformedSet]) -> float | None:
    """Epley with reps-in-reserve: load x (1 + (reps + RIR)/30); only reps+RIR <= 12."""
    best: float | None = None
    for s in sets:
        if s.load_kg and s.rir is not None and s.reps > 0 and s.reps + s.rir <= 12:
            est = s.load_kg * (1 + (s.reps + s.rir) / 30.0)
            best = est if best is None else max(best, est)
    return best


def _failed(exposure: Exposure, rx: Prescription) -> bool:
    work = exposure.sets
    if not work:
        return True
    effort_exceeded = all(s.rir is not None and s.rir < rx.rir_min for s in work)
    reps_short = any(s.reps < rx.rep_min for s in work)
    return effort_exceeded or reps_short or len(work) < rx.sets


def _successful_top(exposure: Exposure, rx: Prescription) -> bool:
    work = exposure.sets
    return (
        len(work) >= rx.sets
        and all(s.reps >= rx.rep_max for s in work)
        and all(s.rir is None or s.rir >= rx.rir_min for s in work)
        and all(s.technique_ok and s.pain == 0 for s in work)
        and (rx.load_kg is None or all(s.load_kg == rx.load_kg for s in work))
    )


def next_prescription(
    rx: Prescription,
    history: Sequence[Exposure],
    increment_kg: float | None,
    readiness: str = "green",
    policy: ProgressionPolicy | None = None,
) -> Decision:
    policy = policy or ProgressionPolicy()
    relevant = sorted(
        (
            e
            for e in history
            if e.exercise_key == rx.exercise_key and e.equipment_id == rx.equipment_id
        ),
        key=lambda e: e.day,
    )
    last = relevant[-1] if relevant else None
    e1rm = estimated_1rm(last.sets) if last else None

    if readiness == "stop" or (
        last and any(s.pain >= policy.pain_stop_threshold for s in last.sets)
    ):
        return Decision(Action.STOP, None, ("STRENGTH_PAIN_OR_READINESS_STOP",), e1rm)

    if last is None:
        start = replace(rx, rir_min=max(rx.rir_min, rx.rir_max), sets=min(rx.sets, 2))
        return Decision(Action.START, start, ("STRENGTH_NEW_EXERCISE_FAMILIARIZE",), None)

    if readiness == "caution":
        load = (
            round_down(rx.load_kg * policy.regress_fraction, increment_kg) if rx.load_kg else None
        )
        reduced = replace(
            rx,
            sets=max(1, rx.sets - 1),
            load_kg=load,
            rir_min=min(10.0, rx.rir_min + 1),
            rir_max=min(10.0, rx.rir_max + 1),
        )
        return Decision(
            Action.REDUCE_FOR_READINESS, reduced, ("STRENGTH_READINESS_CAUTION_REDUCE",), e1rm
        )

    window = relevant[-policy.deload_window :]
    if sum(_failed(e, rx) for e in window) >= policy.deload_failures and len(window) >= 2:
        load = (
            round_down(rx.load_kg * policy.regress_fraction, increment_kg) if rx.load_kg else None
        )
        deload = replace(rx, sets=max(1, math.ceil(rx.sets / 2)), load_kg=load)
        return Decision(Action.DELOAD, deload, ("STRENGTH_DELOAD_REPEATED_STRUGGLE",), e1rm)

    technique_bad = any(not s.technique_ok for s in last.sets)
    if technique_bad or _failed(last, rx):
        code = "STRENGTH_TECHNIQUE_REGRESS" if technique_bad else "STRENGTH_EFFORT_EXCEEDED_REGRESS"
        if rx.load_kg:
            lowered = round_down(rx.load_kg - (increment_kg or rx.load_kg * 0.1), increment_kg)
            lowered = max(0.0, min(lowered, rx.load_kg))
            return Decision(Action.REGRESS, replace(rx, load_kg=lowered), (code,), e1rm)
        return Decision(
            Action.REGRESS, replace(rx, rep_max=max(rx.rep_min, rx.rep_max - 2)), (code,), e1rm
        )

    recent = relevant[-policy.exposures_to_progress :]
    if len(recent) >= policy.exposures_to_progress and all(_successful_top(e, rx) for e in recent):
        if rx.load_kg is None or increment_kg is None:
            return Decision(
                Action.PROGRESS_REPS_OR_VARIANT, rx, ("STRENGTH_PROGRESS_VARIANT_OR_REPS",), e1rm
            )
        if increment_kg / rx.load_kg > policy.max_relative_jump:
            return Decision(
                Action.PROGRESS_REPS_OR_VARIANT, rx, ("STRENGTH_INCREMENT_TOO_LARGE",), e1rm
            )
        return Decision(
            Action.PROGRESS_LOAD,
            replace(rx, load_kg=rx.load_kg + increment_kg),
            ("STRENGTH_PROGRESS_LOAD",),
            e1rm,
        )
    return Decision(Action.REPEAT, rx, ("STRENGTH_REPEAT_BUILD_REPS",), e1rm)
