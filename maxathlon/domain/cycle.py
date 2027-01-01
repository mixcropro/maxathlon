"""Menstrual-cycle tracking (opt-in): symptoms in check-ins and cycle regularity.

Evidence does not support prescribing training by cycle phase for everyone, so the plan is
not phase-based. Instead the coach listens to *your* symptoms (like any other check-in
signal) and watches for irregular or missing cycles, which can be an early sign of low
energy availability (REDs) and needs a qualified professional, never a diagnosis here.
"""

import itertools
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

SYMPTOMS = (
    "cramps",
    "heavy_bleeding",
    "fatigue",
    "bloating",
    "headache",
    "low_mood",
    "breast_pain",
)
NORMAL_RANGE_DAYS = (21, 35)  # typical adult cycle length range
MISSED_AFTER_DAYS = 90


@dataclass(frozen=True, slots=True)
class CycleStatus:
    last_start: date | None
    cycle_day: int | None
    lengths: tuple[int, ...]
    irregular: bool
    missing: bool
    message: str | None


def cycle_status(period_starts: Sequence[date], today: date) -> CycleStatus:
    starts = sorted(set(period_starts))
    lengths = tuple((b - a).days for a, b in itertools.pairwise(starts))
    last = starts[-1] if starts else None
    day = (today - last).days + 1 if last else None
    lo, hi = NORMAL_RANGE_DAYS
    irregular = len(lengths) >= 2 and any(not lo <= n <= hi for n in lengths[-3:])
    missing = last is not None and (today - last).days > MISSED_AFTER_DAYS
    message = None
    if missing or irregular:
        message = (
            "Your logged cycles look irregular or a period seems to be missing. This can have many "
            "causes, including under-fuelling for your training (REDs). Please talk to a doctor or "
            "sports dietitian; don't cut food intake to train more."
        )
    return CycleStatus(last, day, lengths, irregular, missing, message)


def symptom_signal(severity: int | None, symptoms: Sequence[str]) -> str | None:
    """Reason code when cycle symptoms should count as an unfavourable readiness signal."""
    if severity is not None and severity >= 6:
        return "SUBJECTIVE_CYCLE_SYMPTOMS"
    if "heavy_bleeding" in symptoms and "fatigue" in symptoms:
        return "SUBJECTIVE_CYCLE_SYMPTOMS"
    return None
