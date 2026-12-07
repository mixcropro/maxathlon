"""Weekly review and training-response profile (no AI needed).

The review compares plan vs completed, summarises volume/load/intensity/readiness and
produces template text from facts. The response profile learns simple, evidence-linked
observations about how *this* athlete tolerates training over time.
"""

import statistics
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

from enduranceos.domain.activity import ActivitySummary, Sport
from enduranceos.domain.analytics import WeekSummary, weekly_summaries
from enduranceos.domain.baselines import Observation
from enduranceos.domain.load import ThresholdAnchors
from enduranceos.domain.units import format_duration


@dataclass(frozen=True, slots=True)
class PlannedItem:
    day: date
    sport: Sport
    duration_s: float
    status: str  # scheduled | completed | skipped | cancelled
    key: bool = False


@dataclass(slots=True)
class WeeklyReview:
    week_start: date
    planned_sessions: int
    completed_sessions: int
    compliance_percent: float | None
    by_sport: dict[str, str]
    readiness_days: dict[str, int]
    highlights: list[str] = field(default_factory=list)
    concerns: list[str] = field(default_factory=list)
    next_focus: list[str] = field(default_factory=list)


def weekly_review(
    week_start: date,
    planned: Sequence[PlannedItem],
    activities: Sequence[ActivitySummary],
    anchors: ThresholdAnchors,
    readiness_states: Sequence[str] = (),
    previous: WeekSummary | None = None,
) -> WeeklyReview:
    week_end = week_start + timedelta(days=7)
    acts = [a for a in activities if week_start <= a.local_date < week_end]
    plan = [p for p in planned if week_start <= p.day < week_end]
    done = [p for p in plan if p.status == "completed"]
    compliance = (len(done) / len(plan) * 100) if plan else None
    [summary] = weekly_summaries(acts, anchors) or [WeekSummary(week_start)]
    by_sport = {
        s.value: f"{w.sessions}x, {format_duration(w.duration_s)}"
        + (f", {w.distance_m / 1000:.1f} km" if w.distance_m else "")
        for s, w in summary.by_sport.items()
    }
    counts: dict[str, int] = {}
    for st in readiness_states:
        counts[st] = counts.get(st, 0) + 1
    review = WeeklyReview(week_start, len(plan), len(done), compliance, by_sport, counts)
    missed_keys = [p for p in plan if p.key and p.status in ("skipped", "scheduled")]
    if compliance is not None and compliance >= 85:
        review.highlights.append("Great consistency: you completed almost everything planned.")
    if missed_keys:
        review.concerns.append(
            f"{len(missed_keys)} key session(s) missed. No make-up needed; "
            "protect next week's key days."
        )
    if counts.get("caution", 0) + counts.get("stop", 0) >= 3:
        review.concerns.append("Several caution/stop days: next week should not increase load.")
        review.next_focus.append("Keep volume steady or reduce it; prioritise sleep.")
    if previous and previous.total_duration_s and summary.total_duration_s:
        change = (summary.total_duration_s / previous.total_duration_s - 1) * 100
        if change > 20:
            review.concerns.append(f"Training time rose {change:.0f}% vs last week.")
    tid = summary.tid3_fractions()
    if tid and tid.get("low", 0) < 0.6:
        review.concerns.append("Less than 60% of training was easy; check easy days stay easy.")
    if not review.next_focus:
        review.next_focus.append("Follow the plan; keep easy days easy and hit the key sessions.")
    return review


@dataclass(frozen=True, slots=True)
class ResponseObservation:
    text: str
    evidence: str
    confidence: str  # low | moderate | high


def response_profile(
    activities: Sequence[ActivitySummary],
    hrv: Sequence[Observation],
    today: date,
) -> list[ResponseObservation]:
    """Simple, evidence-linked observations; never certainties."""
    out: list[ResponseObservation] = []
    weeks = weekly_summaries(
        [a for a in activities if a.local_date >= today - timedelta(weeks=12)], ThresholdAnchors()
    )
    for sport in (Sport.RUN, Sport.BIKE, Sport.SWIM):
        hours = [w.by_sport[sport].duration_s / 3600 for w in weeks if sport in w.by_sport]
        if len(hours) >= 4:
            out.append(
                ResponseObservation(
                    f"Your typical {sport.value} volume is ~{statistics.median(hours):.1f} h/week "
                    f"(range {min(hours):.1f}-{max(hours):.1f}).",
                    f"{len(hours)} weeks of {sport.value} data",
                    "moderate" if len(hours) >= 8 else "low",
                )
            )
    by_day = {o.day: o.value for o in hrv}
    if len(by_day) >= 30:
        base = statistics.median(by_day.values())
        long_runs = [a for a in activities if a.sport == Sport.RUN and a.duration_s >= 75 * 60]
        drops = [
            by_day[a.local_date + timedelta(days=1)] - base
            for a in long_runs
            if a.local_date + timedelta(days=1) in by_day
        ]
        if len(drops) >= 3:
            avg = statistics.mean(drops)
            direction = "drops" if avg < 0 else "stays near normal"
            out.append(
                ResponseObservation(
                    f"After long runs your HRV usually {direction} the next morning.",
                    f"{len(drops)} long runs with next-day HRV",
                    "low" if len(drops) < 6 else "moderate",
                )
            )
    return out
