"""Readiness v1: deterministic, hierarchical, explainable (COACHING_ENGINE section 2 and 7).

Layer order (a lower layer can never override a higher one):
1. emergency red flags            -> STOP all, emergency escalation
2. pain / illness / restrictions  -> STOP (area or all) or CAUTION with restricted areas
3. athlete's structured report    -> unfavorable signals
4. data sufficiency               -> UNKNOWN when nothing fresh supports a decision
5. recovery trend & load context  -> unfavorable signals vs personal baselines
Combination: >= 2 unfavorable fresh signals -> CAUTION; 1 -> GREEN with a note.
GREEN means "no detected reason to modify", not proof of recovery.

Free text never triggers or clears a rule; only structured fields are evaluated.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum

from enduranceos.domain.baselines import Observation, personal_baseline, rolling_mean
from enduranceos.domain.cycle import symptom_signal

ENGINE_VERSION = "readiness_v1.0.0"


class ReadinessState(StrEnum):
    GREEN = "green"
    CAUTION = "caution"
    STOP = "stop"
    UNKNOWN = "unknown"


class Escalation(StrEnum):
    EMERGENCY = "emergency"  # call local emergency services now
    MEDICAL_SOON = "medical_soon"  # see a clinician before training resumes
    QUALIFIED_ASSESSMENT = "qualified_assessment"  # physio/doctor assessment of the area


class Symptom(StrEnum):
    CHEST_PAIN = "chest_pain"
    CHEST_PRESSURE = "chest_pressure"
    SYNCOPE = "syncope"
    SEVERE_BREATHLESSNESS = "severe_breathlessness"
    NEUROLOGICAL = "neurological"  # e.g. sudden weakness, numbness, speech/vision change
    SEVERE_ALLERGIC_REACTION = "severe_allergic_reaction"
    PALPITATIONS_UNUSUAL = "palpitations_unusual"
    FEVER = "fever"
    SYSTEMIC_ILLNESS = "systemic_illness"  # body aches, chills, chest cold, flu-like
    ABOVE_NECK_COLD = "above_neck_cold"  # runny nose, mild sore throat only
    GI_UPSET = "gi_upset"


EMERGENCY_SYMPTOMS: dict[Symptom, str] = {
    Symptom.CHEST_PAIN: "SAFETY_CARDIORESPIRATORY_RED_FLAG",
    Symptom.CHEST_PRESSURE: "SAFETY_CARDIORESPIRATORY_RED_FLAG",
    Symptom.SYNCOPE: "SAFETY_CARDIORESPIRATORY_RED_FLAG",
    Symptom.SEVERE_BREATHLESSNESS: "SAFETY_CARDIORESPIRATORY_RED_FLAG",
    Symptom.PALPITATIONS_UNUSUAL: "SAFETY_CARDIORESPIRATORY_RED_FLAG",
    Symptom.NEUROLOGICAL: "SAFETY_NEUROLOGICAL_RED_FLAG",
    Symptom.SEVERE_ALLERGIC_REACTION: "SAFETY_ALLERGIC_RED_FLAG",
}


class PainQuality(StrEnum):
    SHARP = "sharp"
    ACHE = "ache"
    STIFFNESS = "stiffness"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class PainReport:
    area: str  # controlled body-area key, e.g. "left_achilles", "right_knee", "lower_back"
    severity: int  # 0..10
    quality: PainQuality
    altered_gait: bool = False
    cannot_bear_weight: bool = False
    bony_point_tenderness: bool = False
    worsens_with_impact: bool = False

    def __post_init__(self) -> None:
        if not 0 <= self.severity <= 10:
            raise ValueError("pain severity must be 0..10")


def _check_range(name: str, value: int | None, lo: int, hi: int) -> None:
    if value is not None and not lo <= value <= hi:
        raise ValueError(f"{name} must be within {lo}..{hi}")


@dataclass(frozen=True, slots=True)
class CheckIn:
    local_date: date
    symptoms: frozenset[Symptom] = frozenset()
    pains: tuple[PainReport, ...] = ()
    fatigue: int | None = None  # 1 (fresh) .. 5 (exhausted)
    soreness: int | None = None  # 0 .. 10 general muscle soreness
    sleep_quality: int | None = None  # 1 (very poor) .. 5 (excellent)
    stress: int | None = None  # 1 (low) .. 5 (very high)
    motivation: int | None = None  # 1 .. 5 (context only; never overrides safety)
    # Restrictions given by a clinician/physio: "all" or body-area keys.
    professional_restrictions: frozenset[str] = frozenset()
    # Opt-in cycle tracking: symptom severity 0..10 and symptom keys (see domain/cycle.py).
    cycle_severity: int | None = None
    cycle_symptoms: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        _check_range("fatigue", self.fatigue, 1, 5)
        _check_range("soreness", self.soreness, 0, 10)
        _check_range("sleep_quality", self.sleep_quality, 1, 5)
        _check_range("stress", self.stress, 1, 5)
        _check_range("motivation", self.motivation, 1, 5)


@dataclass(frozen=True, slots=True)
class WellnessSeries:
    hrv_ln_rmssd: Sequence[Observation] = ()
    resting_hr: Sequence[Observation] = ()
    sleep_seconds: Sequence[Observation] = ()


@dataclass(frozen=True, slots=True)
class LoadContext:
    ctl: float | None = None
    tsb: float | None = None


@dataclass(frozen=True, slots=True)
class ReadinessPolicy:
    """Versioned, configurable thresholds. Not universal physiological truths."""

    hrv_rolling_days: int = 7
    hrv_low_spreads: float = 1.0  # 7-day mean below median - k*spread
    hrv_today_very_low_spreads: float = 2.0
    rhr_high_spreads: float = 2.0
    sleep_low_spreads: float = 1.5
    sleep_low_fraction: float = 0.75
    load_high_tsb_fraction_of_ctl: float = 0.4  # TSB < -0.4*CTL (descriptive heuristic)
    load_min_ctl: float = 20.0
    moderate_pain_min: int = 4
    severe_pain_min: int = 7
    min_objective_signals_without_checkin: int = 2


class SignalStatus(StrEnum):
    UNFAVORABLE = "unfavorable"
    NEUTRAL = "neutral"
    MISSING = "missing"


@dataclass(frozen=True, slots=True)
class Signal:
    key: str
    status: SignalStatus
    provenance_kind: str  # "athlete_reported" | "measured" | "calculated"
    value: float | None = None
    reference: float | None = None
    reason_code: str | None = None


@dataclass(frozen=True, slots=True)
class LayerTrace:
    layer: str
    outcome: str
    reason_codes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ReadinessAssessment:
    state: ReadinessState
    reason_codes: tuple[str, ...]
    allowed_actions: tuple[str, ...]
    signals: tuple[Signal, ...]
    trace: tuple[LayerTrace, ...]
    missing: tuple[str, ...] = ()
    restricted_areas: frozenset[str] = frozenset()
    stop_scope: str | None = None  # "all" | "areas"
    escalation: Escalation | None = None
    engine_version: str = ENGINE_VERSION


@dataclass(slots=True)
class _Acc:
    trace: list[LayerTrace] = field(default_factory=list)
    signals: list[Signal] = field(default_factory=list)
    codes: list[str] = field(default_factory=list)
    restricted: set[str] = field(default_factory=set)
    caution: bool = False
    stop_areas: bool = False
    escalation: Escalation | None = None

    def code(self, *codes: str) -> None:
        for c in codes:
            if c not in self.codes:
                self.codes.append(c)

    def escalate(self, level: Escalation) -> None:
        order = [Escalation.QUALIFIED_ASSESSMENT, Escalation.MEDICAL_SOON, Escalation.EMERGENCY]
        if self.escalation is None or order.index(level) > order.index(self.escalation):
            self.escalation = level


STOP_ALL_ACTIONS = ("stop_training", "show_escalation_guidance")
STOP_AREA_ACTIONS = (
    "stop_aggravating_activity",
    "recommend_qualified_assessment",
    "non_aggravating_easy_activity_only_if_symptom_free",
)
CAUTION_ACTIONS = (
    "reduce_volume",
    "remove_intensity",
    "low_impact_substitute",
    "technique_or_mobility",
    "rest",
)
UNKNOWN_ACTIONS = ("request_checkin", "use_conservative_rpe_guidance")
GREEN_ACTIONS = ("proceed_as_planned", "monitor_symptoms_and_rpe")


def _stop_all(acc: _Acc, checkin: CheckIn | None) -> ReadinessAssessment:
    return ReadinessAssessment(
        state=ReadinessState.STOP,
        reason_codes=tuple(acc.codes),
        allowed_actions=STOP_ALL_ACTIONS,
        signals=tuple(acc.signals),
        trace=tuple(acc.trace),
        restricted_areas=frozenset(acc.restricted) or frozenset({"all"}),
        stop_scope="all",
        escalation=acc.escalation,
    )


def _layer_emergency(acc: _Acc, checkin: CheckIn | None) -> bool:
    hits = sorted(
        {
            EMERGENCY_SYMPTOMS[s]
            for s in (checkin.symptoms if checkin else ())
            if s in EMERGENCY_SYMPTOMS
        }
    )
    acc.trace.append(LayerTrace("emergency_red_flag", "stop" if hits else "clear", tuple(hits)))
    if hits:
        acc.code(*hits)
        acc.escalate(Escalation.EMERGENCY)
    return bool(hits)


def _layer_pain_illness(acc: _Acc, checkin: CheckIn | None, policy: ReadinessPolicy) -> bool:
    """Returns True when training must stop entirely."""
    if checkin is None:
        acc.trace.append(LayerTrace("pain_illness_restriction", "no_report"))
        return False
    stop_all = False
    codes: list[str] = []
    if checkin.symptoms & {Symptom.FEVER, Symptom.SYSTEMIC_ILLNESS}:
        stop_all = True
        codes.append("SAFETY_SYSTEMIC_ILLNESS")
        acc.escalate(Escalation.MEDICAL_SOON)
    if "all" in checkin.professional_restrictions:
        stop_all = True
        codes.append("SAFETY_PROFESSIONAL_RESTRICTION")
    elif checkin.professional_restrictions:
        acc.restricted |= set(checkin.professional_restrictions)
        acc.caution = True
        codes.append("PROFESSIONAL_RESTRICTION_AREA")
    for p in checkin.pains:
        if p.quality == PainQuality.SHARP and (p.altered_gait or p.cannot_bear_weight):
            acc.stop_areas = True
            acc.restricted.add(p.area)
            codes.append("SAFETY_SHARP_PAIN")
            acc.escalate(Escalation.QUALIFIED_ASSESSMENT)
        elif p.bony_point_tenderness and p.worsens_with_impact:
            acc.stop_areas = True
            acc.restricted.add(p.area)
            codes.append("SAFETY_SUSPECTED_BONE_STRESS")
            acc.escalate(Escalation.QUALIFIED_ASSESSMENT)
        elif p.severity >= policy.severe_pain_min:
            acc.stop_areas = True
            acc.restricted.add(p.area)
            codes.append("SAFETY_SEVERE_PAIN")
            acc.escalate(Escalation.QUALIFIED_ASSESSMENT)
        elif p.severity >= policy.moderate_pain_min or p.quality == PainQuality.SHARP:
            acc.caution = True
            acc.restricted.add(p.area)
            codes.append("PAIN_MODIFY_AFFECTED_AREA")
        elif p.severity > 0:
            codes.append("PAIN_MILD_MONITOR")
    if checkin.symptoms & {Symptom.ABOVE_NECK_COLD, Symptom.GI_UPSET} and not stop_all:
        acc.caution = True
        codes.append("ILLNESS_MILD_EASY_ONLY")
    acc.code(*codes)
    outcome = (
        "stop_all"
        if stop_all
        else "stop_areas"
        if acc.stop_areas
        else ("caution" if acc.caution else "clear")
    )
    acc.trace.append(LayerTrace("pain_illness_restriction", outcome, tuple(dict.fromkeys(codes))))
    return stop_all


def _layer_subjective(acc: _Acc, checkin: CheckIn | None) -> int:
    if checkin is None:
        acc.signals.append(Signal("checkin", SignalStatus.MISSING, "athlete_reported"))
        acc.trace.append(LayerTrace("athlete_report", "missing", ("DATA_NO_CHECKIN",)))
        return 0
    rules: list[tuple[str, int | None, bool, str]] = [
        ("fatigue", checkin.fatigue, (checkin.fatigue or 0) >= 4, "SUBJECTIVE_HIGH_FATIGUE"),
        ("soreness", checkin.soreness, (checkin.soreness or 0) >= 6, "SUBJECTIVE_HIGH_SORENESS"),
        (
            "sleep_quality",
            checkin.sleep_quality,
            checkin.sleep_quality is not None and checkin.sleep_quality <= 2,
            "SUBJECTIVE_POOR_SLEEP",
        ),
        ("stress", checkin.stress, (checkin.stress or 0) >= 5, "SUBJECTIVE_HIGH_STRESS"),
    ]
    unfavorable = 0
    codes: list[str] = []
    for key, value, bad, code in rules:
        if value is None:
            acc.signals.append(Signal(key, SignalStatus.MISSING, "athlete_reported"))
            continue
        status = SignalStatus.UNFAVORABLE if bad else SignalStatus.NEUTRAL
        acc.signals.append(
            Signal(key, status, "athlete_reported", float(value), reason_code=code if bad else None)
        )
        if bad:
            unfavorable += 1
            codes.append(code)
    cycle_code = symptom_signal(checkin.cycle_severity, tuple(checkin.cycle_symptoms))
    if cycle_code:
        unfavorable += 1
        codes.append(cycle_code)
        acc.signals.append(
            Signal(
                "cycle_symptoms",
                SignalStatus.UNFAVORABLE,
                "athlete_reported",
                float(checkin.cycle_severity or 0),
                reason_code=cycle_code,
            )
        )
    # Exhaustion plus very poor sleep is reported by the athlete directly: act on it.
    if checkin.fatigue == 5 and checkin.sleep_quality == 1:
        acc.caution = True
        codes.append("SUBJECTIVE_SEVERE_FATIGUE")
    acc.trace.append(LayerTrace("athlete_report", f"{unfavorable}_unfavorable", tuple(codes)))
    acc.code(*codes)
    return unfavorable


def _objective_signal(
    key: str,
    series: Sequence[Observation],
    today: date,
    policy: ReadinessPolicy,
) -> Signal:
    status = personal_baseline(series, today, exclude_recent_days=1)
    todays = [o for o in series if o.day == today]
    if status.baseline is None:
        missing_code = (
            "DATA_BASELINE_BRIDGING"
            if status.reason == "source_change_bridging"
            else "DATA_BASELINE_INSUFFICIENT"
        )
        return Signal(key, SignalStatus.MISSING, "measured", reason_code=missing_code)
    b = status.baseline
    same_source_today = [o for o in todays if (o.source, o.method) == (b.source, b.method)]
    if not same_source_today:
        return Signal(
            key,
            SignalStatus.MISSING,
            "measured",
            reference=b.median,
            reason_code=(f"DATA_{key.upper()}_STALE"),
        )
    today_value = same_source_today[-1].value
    bad = False
    code: str | None = None
    if key == "hrv":
        rolling = rolling_mean(
            series, today, days=policy.hrv_rolling_days, source=b.source, method=b.method
        )
        low_trend = rolling is not None and rolling < b.median - policy.hrv_low_spreads * b.spread
        very_low_today = today_value < b.median - policy.hrv_today_very_low_spreads * b.spread
        bad = low_trend or very_low_today
        code = "RECOVERY_HRV_BELOW_PERSONAL_BASELINE" if bad else None
    elif key == "resting_hr":
        bad = today_value > b.median + policy.rhr_high_spreads * b.spread
        code = "RECOVERY_RHR_ABOVE_PERSONAL_BASELINE" if bad else None
    elif key == "sleep":
        bad = today_value < b.median - policy.sleep_low_spreads * b.spread or (
            today_value < policy.sleep_low_fraction * b.median
        )
        code = "RECOVERY_SLEEP_SHORT_VS_BASELINE" if bad else None
    return Signal(
        key,
        SignalStatus.UNFAVORABLE if bad else SignalStatus.NEUTRAL,
        "measured",
        today_value,
        b.median,
        code,
    )


def assess_readiness(
    today: date,
    checkin: CheckIn | None,
    wellness: WellnessSeries,
    load: LoadContext,
    policy: ReadinessPolicy | None = None,
) -> ReadinessAssessment:
    policy = policy or ReadinessPolicy()
    if checkin is not None and checkin.local_date != today:
        checkin = None  # stale check-in is not today's report
    acc = _Acc()

    if _layer_emergency(acc, checkin):
        return _stop_all(acc, checkin)
    if _layer_pain_illness(acc, checkin, policy):
        return _stop_all(acc, checkin)

    unfavorable = _layer_subjective(acc, checkin)

    objective = [
        _objective_signal("hrv", wellness.hrv_ln_rmssd, today, policy),
        _objective_signal("resting_hr", wellness.resting_hr, today, policy),
        _objective_signal("sleep", wellness.sleep_seconds, today, policy),
    ]
    acc.signals.extend(objective)
    fresh_objective = [s for s in objective if s.status != SignalStatus.MISSING]
    missing = [s.key for s in acc.signals if s.status == SignalStatus.MISSING]
    sufficient = checkin is not None or (
        len(fresh_objective) >= policy.min_objective_signals_without_checkin
    )
    acc.trace.append(
        LayerTrace(
            "data_sufficiency",
            "sufficient" if sufficient else "insufficient",
            tuple(s.reason_code for s in objective if s.reason_code and s.status == "missing"),
        )
    )

    obj_unfavorable = [s for s in fresh_objective if s.status == SignalStatus.UNFAVORABLE]
    for s in obj_unfavorable:
        if s.reason_code:
            acc.code(s.reason_code)
    unfavorable += len(obj_unfavorable)
    if (
        load.ctl is not None
        and load.tsb is not None
        and load.ctl >= policy.load_min_ctl
        and load.tsb < -policy.load_high_tsb_fraction_of_ctl * load.ctl
    ):
        acc.signals.append(
            Signal(
                "load_context",
                SignalStatus.UNFAVORABLE,
                "calculated",
                load.tsb,
                load.ctl,
                "LOAD_RECENT_HIGH_CONTEXT",
            )
        )
        acc.code("LOAD_RECENT_HIGH_CONTEXT")
        unfavorable += 1
    acc.trace.append(LayerTrace("recovery_trend", f"{unfavorable}_unfavorable_total"))

    restricted = frozenset(acc.restricted)
    if acc.stop_areas:
        return ReadinessAssessment(
            ReadinessState.STOP,
            tuple(acc.codes),
            STOP_AREA_ACTIONS,
            tuple(acc.signals),
            tuple(acc.trace),
            tuple(missing),
            restricted,
            "areas",
            acc.escalation,
        )
    if unfavorable >= 2:
        acc.caution = True
        acc.code("RECOVERY_MULTI_SIGNAL_CAUTION")
    if acc.caution:
        return ReadinessAssessment(
            ReadinessState.CAUTION,
            tuple(acc.codes),
            CAUTION_ACTIONS,
            tuple(acc.signals),
            tuple(acc.trace),
            tuple(missing),
            restricted,
            None,
            acc.escalation,
        )
    if not sufficient:
        acc.code("DATA_INSUFFICIENT_FOR_READINESS")
        return ReadinessAssessment(
            ReadinessState.UNKNOWN,
            tuple(acc.codes),
            UNKNOWN_ACTIONS,
            tuple(acc.signals),
            tuple(acc.trace),
            tuple(missing),
        )
    acc.code("RECOVERY_SINGLE_SIGNAL_NOTE" if unfavorable == 1 else "READINESS_NO_MODIFY_REASON")
    return ReadinessAssessment(
        ReadinessState.GREEN,
        tuple(acc.codes),
        GREEN_ACTIONS,
        tuple(acc.signals),
        tuple(acc.trace),
        tuple(missing),
    )
