"""Arbitrate an externally authored week (e.g. MyWhoosh FTP plan + spreadsheet gym + LLM runs).

EnduranceOS does not replace the athlete's plans here; it checks the combined week and
proposes the smallest validated moves (as recommendations needing confirmation) to resolve
hard conflicts such as heavy legs before key run intervals.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import timedelta

from enduranceos.domain.activity import Sport
from enduranceos.domain.athlete import AthleteProfile
from enduranceos.domain.plan.validators import ValidationContext, Violation, hard, validate_week
from enduranceos.domain.recommendation import Change, RecommendationDraft, RecType, Subject
from enduranceos.domain.schedule import PlannedSession

ARBITRATION_VERSION = "external_plan_arbitration_v1"


@dataclass(frozen=True, slots=True)
class ArbitrationResult:
    violations: tuple[Violation, ...]
    proposals: tuple[RecommendationDraft, ...]
    unresolved: tuple[Violation, ...]


def _candidates(
    s: PlannedSession, profile: AthleteProfile, week_start_offset: int = 0
) -> list[PlannedSession]:
    first = s.local_date - timedelta(days=(s.local_date.weekday() - profile.week_starts_on) % 7)
    out: list[PlannedSession] = []
    for i in range(7):
        day = first + timedelta(days=i + week_start_offset)
        for w in profile.day(day.weekday()).windows:
            if w.minutes * 60 >= s.duration_s and (day, w.start) != (s.local_date, s.start_local):
                out.append(replace(s, local_date=day, start_local=w.start))
    return out


def arbitrate_week(
    sessions: Sequence[PlannedSession],
    profile: AthleteProfile,
    ctx: ValidationContext | None = None,
    *,
    versions: dict[str, int] | None = None,
) -> ArbitrationResult:
    ctx = ctx or ValidationContext()
    versions = versions or {}
    current = list(sessions)
    violations = validate_week(current, profile, ctx)
    proposals: list[RecommendationDraft] = []
    for v in hard(violations):
        # Prefer moving the strength session (most flexible), then non-key sessions.
        movable = sorted(
            (s for s in current if s.id in v.session_ids),
            key=lambda s: (s.sport != Sport.STRENGTH, s.key),
        )
        for s in movable:
            if any(p.subject.id == s.id for p in proposals):
                break
            base = [x for x in current if x.id != s.id]
            before = len(hard(validate_week(current, profile, ctx)))
            best: tuple[int, int, PlannedSession] | None = None
            for cand in _candidates(s, profile):
                after = validate_week([*base, cand], profile, ctx)
                n_hard = len(hard(after))
                if n_hard < before:
                    score = (n_hard, abs((cand.local_date - s.local_date).days))
                    if best is None or score < best[:2]:
                        best = (*score, cand)
            if best is None:
                continue
            cand = best[2]
            proposals.append(
                RecommendationDraft(
                    recommendation_type=RecType.MOVE,
                    athlete_id=profile.athlete_id,
                    subject=Subject("workout", s.id, versions.get(s.id, 1)),
                    summary=(
                        f"Move '{s.title or s.sport.value}' from {s.local_date:%a} to "
                        f"{cand.local_date:%a} {cand.start_local:%H:%M} to resolve: {v.code}."
                    ),
                    reason_codes=(v.code, "STRENGTH_INTERFERENCE_AVOIDED")
                    if s.sport == Sport.STRENGTH
                    else (v.code,),
                    evidence_refs=tuple(f"workout:{i}" for i in v.session_ids),
                    changes=(
                        Change("replace", "/scheduledLocalDate", cand.local_date.isoformat()),
                        Change(
                            "replace",
                            "/scheduledLocalTime",
                            cand.start_local.isoformat() if cand.start_local else None,
                        ),
                    ),
                    impact_text="Same session content; only the day/time changes.",
                )
            )
            current = [*base, cand]
            break
    remaining = hard(validate_week(current, profile, ctx))
    return ArbitrationResult(tuple(violations), tuple(proposals), tuple(remaining))
