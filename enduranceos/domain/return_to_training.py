"""Graded return to training after illness or injury (no AI needed).

Illness: step back up through light -> easy -> normal easy volume -> intensity, moving on
only while symptom-free. Chest pain, palpitations, unusual breathlessness or fainting during
the return mean stop and see a doctor (post-viral heart involvement must be ruled out).

Injury: pain-monitoring approach widely used in sports physiotherapy: pain during activity
and the next morning should stay at or below ~2/10 and not increase. Lower-limb injuries
progress cross-training -> walk-run -> continuous easy running -> full training; shoulder
injuries progress kick/drills -> easy swimming -> full swimming. Rehabilitation exercises
themselves are for a physiotherapist to prescribe; this governs training load only.

Stages are conservative defaults (longer after longer/severe illness) and are not medical
clearance; anything severe should be assessed before starting.
"""

from dataclasses import dataclass
from enum import StrEnum

from enduranceos.domain.activity import Sport
from enduranceos.domain.schedule import SessionKind

LOWER_LIMB = frozenset(
    {"knee", "hip", "hamstring", "calf", "ankle_achilles", "foot", "shin", "quad"}
)
UPPER_LIMB = frozenset({"shoulder", "elbow", "wrist", "neck"})


class Kind(StrEnum):
    ILLNESS = "illness"
    INJURY = "injury"


class Feedback(StrEnum):
    NONE = "none"  # no symptoms / pain <= 2 and not worse next morning
    MILD = "mild"  # slight symptoms or pain 3-4, stable
    WORSE = "worse"  # symptoms back / pain up or > 4
    RED_FLAG = "red_flag"  # chest pain, palpitations, fainting, severe breathlessness


@dataclass(frozen=True, slots=True)
class SessionPlan:
    sport: Sport
    kind: SessionKind
    minutes: int
    title: str
    note: str


@dataclass(frozen=True, slots=True)
class Stage:
    number: int
    name: str
    min_days: int
    sessions: tuple[SessionPlan, ...]  # per training day; alternate days have none
    alternate_days: bool
    guidance: str


def _illness_stages(days_ill: int) -> tuple[Stage, ...]:
    long_illness = days_ill > 7
    d = 3 if long_illness else 2
    return (
        Stage(
            1,
            "Light activity",
            d,
            (
                SessionPlan(
                    Sport.BIKE,
                    SessionKind.RECOVERY,
                    20,
                    "Easy spin or walk",
                    "RPE 2-3/10, conversational. Stop if symptoms return.",
                ),
            ),
            False,
            "Light activity only. Eat and sleep well.",
        ),
        Stage(
            2,
            "Easy training",
            d,
            (
                SessionPlan(
                    Sport.BIKE,
                    SessionKind.RECOVERY,
                    35,
                    "Easy aerobic session",
                    "RPE 3-4/10. Any discipline you prefer, kept easy.",
                ),
            ),
            False,
            "Easy sessions only; no intervals.",
        ),
        Stage(
            3,
            "Normal easy volume",
            d + 1,
            (
                SessionPlan(
                    Sport.RUN,
                    SessionKind.EASY,
                    40,
                    "Easy session",
                    "Normal duration, still easy; short strides are fine if you feel good.",
                ),
            ),
            False,
            "Normal easy volume; still no hard intervals.",
        ),
        Stage(
            4,
            "Back to the plan",
            1,
            (),
            False,
            "Return to the plan. The first hard session should feel controlled.",
        ),
    )


def _lower_limb_stages() -> tuple[Stage, ...]:
    return (
        Stage(
            1,
            "Cross-train, protect the area",
            4,
            (
                SessionPlan(
                    Sport.BIKE,
                    SessionKind.ENDURANCE,
                    40,
                    "Easy ride (or swim)",
                    "Only if pedalling is pain-free (<=2/10).",
                ),
            ),
            False,
            "No running. Keep fitness with pain-free cycling or swimming.",
        ),
        Stage(
            2,
            "Walk-run",
            6,
            (
                SessionPlan(
                    Sport.RUN,
                    SessionKind.RECOVERY,
                    25,
                    "Walk-run",
                    "6 x (2 min easy run + 1 min walk). Pain <=2/10 during and next morning.",
                ),
            ),
            True,
            "Every other day, flat and soft surfaces.",
        ),
        Stage(
            3,
            "Continuous easy running",
            6,
            (
                SessionPlan(
                    Sport.RUN,
                    SessionKind.EASY,
                    30,
                    "Easy continuous run",
                    "Conversational pace, flat route.",
                ),
            ),
            True,
            "Every other day; add 5 minutes per run if pain stays <=2/10.",
        ),
        Stage(
            4,
            "Back to the plan",
            1,
            (),
            False,
            "Return to the plan; hills and fast running come back gradually.",
        ),
    )


def _upper_limb_stages() -> tuple[Stage, ...]:
    return (
        Stage(
            1,
            "Kick and drills",
            4,
            (
                SessionPlan(
                    Sport.SWIM,
                    SessionKind.TECHNIQUE,
                    25,
                    "Kick and easy drills",
                    "Kick with a board/fins; only pain-free arm movement.",
                ),
            ),
            False,
            "Cycling and running can continue if they don't hurt.",
        ),
        Stage(
            2,
            "Easy swimming",
            6,
            (
                SessionPlan(
                    Sport.SWIM,
                    SessionKind.TECHNIQUE,
                    30,
                    "Easy technique swim",
                    "Short repeats with rest; no paddles.",
                ),
            ),
            True,
            "Every other swim day; pain <=2/10.",
        ),
        Stage(
            3,
            "Normal easy swimming",
            5,
            (
                SessionPlan(
                    Sport.SWIM,
                    SessionKind.ENDURANCE,
                    40,
                    "Easy endurance swim",
                    "Build towards normal volume; no paddles yet.",
                ),
            ),
            False,
            "Then return to the plan.",
        ),
        Stage(4, "Back to the plan", 1, (), False, "Return to the plan."),
    )


def stages_for(kind: Kind, area: str | None = None, days_off: int = 3) -> tuple[Stage, ...]:
    if kind == Kind.ILLNESS:
        return _illness_stages(days_off)
    if area in UPPER_LIMB:
        return _upper_limb_stages()
    return _lower_limb_stages()


@dataclass(frozen=True, slots=True)
class Progress:
    stage: int
    action: str  # advance | stay | step_back | stop | done
    message: str


def next_stage(
    stages: tuple[Stage, ...], current: int, days_in_stage: int, feedback: Feedback
) -> Progress:
    """Move through stages based on how the last session(s) felt."""
    if feedback == Feedback.RED_FLAG:
        return Progress(current, "stop", "Stop training and see a doctor before continuing.")
    if feedback == Feedback.WORSE:
        back = max(1, current - 1)
        return Progress(
            back,
            "step_back",
            "Symptoms/pain increased: going back one stage. "
            "If it keeps happening, get it assessed.",
        )
    stage = stages[current - 1]
    if feedback == Feedback.MILD:
        return Progress(current, "stay", "Some symptoms: staying at this stage a bit longer.")
    if days_in_stage + 1 >= stage.min_days:
        if current >= len(stages) - 1:
            return Progress(len(stages), "done", "Return complete: back to your normal plan.")
        return Progress(
            current + 1, "advance", f"Well tolerated: moving to '{stages[current].name}'."
        )
    return Progress(current, "stay", "Going well; keep going at this stage.")


def run_history_caution(history_areas: frozenset[str]) -> bool:
    """Past lower-leg injuries: progress running (long-run length) more cautiously."""
    return bool(history_areas & {"ankle_achilles", "calf", "shin", "foot", "knee"})
