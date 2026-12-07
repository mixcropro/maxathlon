from datetime import UTC, date, datetime, time, timedelta

import pytest

from enduranceos.domain.activity import Sport
from enduranceos.domain.adapt import AdaptationInput, Trigger, WorkoutRef, adapt
from enduranceos.domain.plan.arbitrate import arbitrate_week
from enduranceos.domain.readiness import (
    CheckIn,
    LoadContext,
    PainQuality,
    PainReport,
    Symptom,
    WellnessSeries,
    assess_readiness,
)
from enduranceos.domain.recommendation import (
    Change,
    Decision,
    InvalidTransition,
    PolicyContext,
    Recommendation,
    RecommendationDraft,
    RecType,
    Source,
    Status,
    Subject,
    submit,
    transition,
    validate_recommendation,
)
from enduranceos.domain.schedule import PlannedSession, PlanSource, SessionKind, StrengthDemand
from enduranceos.domain.strength.catalog import Level as Demand
from enduranceos.fixtures.personas import hybrid_owner_like
from enduranceos.infrastructure.content import load_workout_library

LIB = load_workout_library()
PROFILE = hybrid_owner_like()
ATHLETE = PROFILE.athlete_id
MON = date(2026, 12, 7)
NOW = datetime(2026, 12, 7, 6, tzinfo=UTC)


def ref(
    sport: Sport, kind: SessionKind, minutes: int, template: str | None, key: bool = False
) -> WorkoutRef:
    s = PlannedSession("wk1", sport, kind, MON, minutes * 60, time(6), key=key)
    return WorkoutRef(s, LIB[template] if template else None, version=3)


def ctx(**kw: object) -> PolicyContext:
    base: dict[str, object] = {
        "owner_athlete_id": ATHLETE,
        "current_version": 3,
        "current_duration_s": 90 * 60,
        "readiness_state": "green",
        "evidence_exists": lambda r: r.startswith("workout:wk1") or r.startswith("checkin:"),
        "template_exists": lambda t: t in LIB or t == "travel_no_gym",
    }
    base.update(kw)
    return PolicyContext(**base)  # type: ignore[arg-type]


def schema_check(draft: RecommendationDraft) -> None:
    # Contract: serialized drafts use only allowed paths and required fields.
    doc = draft.to_schema()
    assert doc["schemaVersion"] == "1.0"
    assert doc["reasonCodes"]
    assert all(c["path"].startswith("/") for c in doc["changes"])


# ------------------------------------------------------------------ guided flows


def test_90_min_endurance_ride_becomes_45_preserving_purpose() -> None:
    r = ref(Sport.BIKE, SessionKind.ENDURANCE, 90, "bike_endurance")
    d = adapt(AdaptationInput(Trigger.LESS_TIME, 45), ATHLETE, r, LIB, PROFILE)
    assert d.recommendation_type == RecType.MODIFY
    assert d.changes == (Change("replace", "/durationSeconds", 45 * 60),)
    assert "PURPOSE_AEROBIC_PRESERVED" in d.reason_codes
    assert validate_recommendation(d, ctx()).ok
    schema_check(d)


def test_too_little_time_for_intervals_offers_easy_or_skip() -> None:
    r = ref(Sport.BIKE, SessionKind.THRESHOLD, 75, "bike_threshold", key=True)
    d = adapt(AdaptationInput(Trigger.LESS_TIME, 35), ATHLETE, r, LIB, PROFILE)
    assert d.recommendation_type == RecType.REPLACE
    assert "PURPOSE_DOWNGRADED_TO_AEROBIC" in d.reason_codes
    assert d.alternatives


def test_missed_workout_is_never_made_up_automatically() -> None:
    r = ref(Sport.RUN, SessionKind.THRESHOLD, 55, "run_threshold", key=True)
    d = adapt(
        AdaptationInput(Trigger.MISSED), ATHLETE, r, LIB, PROFILE, week=[r.session], today=MON
    )
    assert d.recommendation_type == RecType.KEEP
    assert "MISSED_NO_MAKEUP" in d.reason_codes
    assert all(c.path == "/status" for c in d.changes)  # no added sessions or extra load


def test_tired_replaces_intervals_with_easy() -> None:
    r = ref(Sport.RUN, SessionKind.THRESHOLD, 55, "run_threshold", key=True)
    d = adapt(AdaptationInput(Trigger.TIRED), ATHLETE, r, LIB, PROFILE)
    assert d.recommendation_type == RecType.REPLACE
    assert "INTENSITY_REMOVED_FOR_RECOVERY" in d.reason_codes


def test_sharp_achilles_pain_gives_no_loaded_alternative() -> None:
    readiness = assess_readiness(
        MON,
        CheckIn(MON, pains=(PainReport("left_achilles", 6, PainQuality.SHARP, altered_gait=True),)),
        WellnessSeries(),
        LoadContext(),
    )
    r = ref(Sport.RUN, SessionKind.LONG, 75, "run_long", key=True)
    d = adapt(AdaptationInput(Trigger.PAIN, readiness=readiness), ATHLETE, r, LIB, PROFILE)
    assert d.recommendation_type == RecType.SAFETY_STOP
    assert "SAFETY_NO_LOADED_ALTERNATIVE" in d.reason_codes
    assert not any(c.path == "/templateId" for c in d.changes)


def test_moderate_knee_ache_swaps_run_for_symptom_free_ride() -> None:
    readiness = assess_readiness(
        MON,
        CheckIn(MON, pains=(PainReport("right_knee", 4, PainQuality.ACHE),)),
        WellnessSeries(),
        LoadContext(),
    )
    r = ref(Sport.RUN, SessionKind.ENDURANCE, 45, "run_easy")
    d = adapt(AdaptationInput(Trigger.PAIN, readiness=readiness), ATHLETE, r, LIB, PROFILE)
    assert "PAIN_LOW_IMPACT_SUBSTITUTE" in d.reason_codes
    assert d.uncertainties


def test_chest_pain_overrides_any_trigger() -> None:
    readiness = assess_readiness(
        MON, CheckIn(MON, symptoms=frozenset({Symptom.CHEST_PAIN})), WellnessSeries(), LoadContext()
    )
    r = ref(Sport.BIKE, SessionKind.ENDURANCE, 60, "bike_endurance")
    d = adapt(AdaptationInput(Trigger.LESS_TIME, 30, readiness), ATHLETE, r, LIB, PROFILE)
    assert d.recommendation_type == RecType.SAFETY_STOP


def test_pool_closed_says_not_equivalent() -> None:
    r = ref(Sport.SWIM, SessionKind.ENDURANCE, 45, "swim_endurance")
    d = adapt(AdaptationInput(Trigger.POOL_UNAVAILABLE), ATHLETE, r, LIB, PROFILE)
    assert "SKILL_PRACTICE_LOST" in d.reason_codes
    assert "not equivalent" in d.summary


def test_pain_without_checkin_requests_information() -> None:
    r = ref(Sport.RUN, SessionKind.ENDURANCE, 45, "run_easy")
    d = adapt(AdaptationInput(Trigger.PAIN), ATHLETE, r, LIB, PROFILE)
    assert d.recommendation_type == RecType.REQUEST_INFO


# ------------------------------------------------------------------ policy + state machine


def draft(**kw: object) -> RecommendationDraft:
    base: dict[str, object] = {
        "recommendation_type": RecType.MODIFY,
        "athlete_id": ATHLETE,
        "subject": Subject("workout", "wk1", 3),
        "summary": "x",
        "reason_codes": ("SCHEDULE_TIME_REDUCED",),
        "evidence_refs": ("workout:wk1",),
        "changes": (Change("replace", "/durationSeconds", 2700),),
    }
    base.update(kw)
    return RecommendationDraft(**base)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("d", "c", "code"),
    [
        (draft(athlete_id="other-athlete"), ctx(), "AUTHZ_SUBJECT_MISMATCH"),
        (draft(subject=Subject("workout", "wk1", 2)), ctx(), "POLICY_STALE_VERSION"),
        (draft(evidence_refs=("activity:someone-else",)), ctx(), "POLICY_EVIDENCE_NOT_FOUND"),
        (
            draft(changes=(Change("replace", "/consent/ai", True),)),
            ctx(),
            "POLICY_PATH_NOT_ALLOWED",
        ),
        (
            draft(changes=(Change("replace", "/templateId", "ai_invented"),)),
            ctx(),
            "POLICY_TEMPLATE_NOT_IN_REVIEWED_LIBRARY",
        ),
        (
            draft(changes=(Change("replace", "/durationSeconds", 7200),)),
            ctx(readiness_state="caution"),
            "SAFETY_NO_LOAD_INCREASE_WHEN_NOT_GREEN",
        ),
        (draft(), ctx(readiness_state="stop"), "SAFETY_STOP_ONLY_ALLOWS_CANCEL"),
        (
            draft(changes=(Change("replace", "/durationSeconds", 10),)),
            ctx(),
            "POLICY_DURATION_INVALID",
        ),
    ],
)
def test_policy_rejections(d: RecommendationDraft, c: PolicyContext, code: str) -> None:
    res = validate_recommendation(d, c)
    assert not res.ok
    assert code in res.codes


def test_flow_pending_then_athlete_accepts_then_applied() -> None:
    rec = submit(Recommendation("r1", draft(), Source.ENGINE), ctx(), NOW)
    assert rec.status == Status.PENDING
    rec = transition(rec, Decision("athlete", ATHLETE, Status.ACCEPTED, NOW))
    rec = transition(rec, Decision("system", "apply", Status.APPLIED, NOW))
    assert [d.to for d in rec.decisions] == [Status.PENDING, Status.ACCEPTED, Status.APPLIED]


def test_ai_cannot_accept_its_own_or_any_recommendation() -> None:
    rec = submit(Recommendation("r2", draft(), Source.AI), ctx(), NOW)
    with pytest.raises(InvalidTransition):
        transition(rec, Decision("ai", "model", Status.ACCEPTED, NOW))


def test_policy_rejected_cannot_be_accepted() -> None:
    rec = submit(Recommendation("r3", draft(athlete_id="x"), Source.AI), ctx(), NOW)
    assert rec.status == Status.POLICY_REJECTED
    with pytest.raises(InvalidTransition):
        transition(rec, Decision("athlete", ATHLETE, Status.ACCEPTED, NOW))


def test_reduction_auto_applies_only_with_opt_in() -> None:
    reduce = draft(changes=(Change("replace", "/durationSeconds", 2700),))
    assert submit(Recommendation("a", reduce, Source.ENGINE), ctx(), NOW).status == Status.PENDING
    auto = submit(Recommendation("b", reduce, Source.ENGINE), ctx(auto_apply_reductions=True), NOW)
    assert auto.status == Status.ACCEPTED
    increase = draft(changes=(Change("replace", "/durationSeconds", 7200),))
    inc = submit(Recommendation("c", increase, Source.ENGINE), ctx(auto_apply_reductions=True), NOW)
    assert inc.status == Status.PENDING  # adding load always needs confirmation


def test_terminal_states_are_terminal() -> None:
    rec = submit(Recommendation("r4", draft(), Source.ENGINE), ctx(), NOW)
    rec = transition(rec, Decision("athlete", ATHLETE, Status.REJECTED, NOW))
    with pytest.raises(InvalidTransition):
        transition(rec, Decision("athlete", ATHLETE, Status.ACCEPTED, NOW))


# ------------------------------------------------------------------ external plan arbitration


def test_arbitration_moves_heavy_gym_away_from_key_run() -> None:
    week = [
        PlannedSession(
            "gym-legs",
            Sport.STRENGTH,
            SessionKind.STRENGTH,
            MON + timedelta(days=1),
            3600,
            time(18),
            strength=StrengthDemand(Demand.HIGH, Demand.MODERATE),
            source=PlanSource.EXTERNAL_IMPORT,
            title="Full body (sheet)",
        ),
        PlannedSession(
            "mywhoosh-ftp",
            Sport.BIKE,
            SessionKind.THRESHOLD,
            MON,
            3600,
            time(6),
            key=True,
            source=PlanSource.EXTERNAL_IMPORT,
            title="MyWhoosh FTP builder",
        ),
        PlannedSession(
            "gemini-intervals",
            Sport.RUN,
            SessionKind.THRESHOLD,
            MON + timedelta(days=2),
            3300,
            time(6),
            key=True,
            source=PlanSource.EXTERNAL_IMPORT,
        ),
    ]
    res = arbitrate_week(week, PROFILE)
    assert any(v.code == "STRENGTH_LOWER_BEFORE_KEY_RUN" for v in res.violations)
    assert res.proposals
    p = res.proposals[0]
    assert p.subject.id == "gym-legs"
    assert p.recommendation_type == RecType.MOVE
    assert "STRENGTH_INTERFERENCE_AVOIDED" in p.reason_codes
    assert res.unresolved == ()
