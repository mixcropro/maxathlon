"""Plain-language explanations for reason codes (no AI needed).

Every engine decision carries stable reason codes; this module turns them into short,
consistent text: what changed, why, and what to do. The AI coach may rephrase, but the
facts come from here.
"""

from collections.abc import Iterable
from dataclasses import dataclass

REASON_TEXT: dict[str, str] = {
    # safety
    "SAFETY_CARDIORESPIRATORY_RED_FLAG": "You reported chest pain/pressure, fainting, unusual palpitations or severe breathlessness.",
    "SAFETY_NEUROLOGICAL_RED_FLAG": "You reported neurological symptoms.",
    "SAFETY_ALLERGIC_RED_FLAG": "You reported signs of a severe allergic reaction.",
    "SAFETY_SYSTEMIC_ILLNESS": "Fever or whole-body illness symptoms: training can make illness worse.",
    "SAFETY_PROFESSIONAL_RESTRICTION": "A clinician has restricted your training.",
    "SAFETY_SHARP_PAIN": "Sharp, localized pain with altered gait or trouble bearing weight.",
    "SAFETY_SUSPECTED_BONE_STRESS": "Pinpoint bone tenderness that worsens with impact can indicate a bone stress injury.",
    "SAFETY_SEVERE_PAIN": "Severe pain (7/10 or more).",
    "SAFETY_NO_LOADED_ALTERNATIVE": "No substitute workout is offered for the painful area.",
    "SAFETY_CHECKIN_REQUIRED": "A quick symptom check-in is needed before advising.",
    # pain / illness
    "PAIN_MODIFY_AFFECTED_AREA": "Moderate or sharp pain: avoid loading the affected area.",
    "PAIN_MILD_MONITOR": "Mild discomfort: monitor it and stop if it gets worse.",
    "PAIN_LOW_IMPACT_SUBSTITUTE": "A low-impact option keeps fitness while protecting the painful area.",
    "ILLNESS_MILD_EASY_ONLY": "Mild above-the-neck cold or stomach upset: easy training only.",
    "PROFESSIONAL_RESTRICTION_AREA": "A clinician has restricted a body area.",
    # subjective
    "SUBJECTIVE_HIGH_FATIGUE": "You reported high fatigue.",
    "SUBJECTIVE_HIGH_SORENESS": "You reported high muscle soreness.",
    "SUBJECTIVE_POOR_SLEEP": "You reported poor sleep.",
    "SUBJECTIVE_HIGH_STRESS": "You reported very high life stress.",
    "SUBJECTIVE_CYCLE_SYMPTOMS": "Strong cycle symptoms today; easier training is fine. Heavy bleeding with fatigue is worth discussing with a doctor (e.g. iron status).",
    "STRENGTH_PREHAB_FOR_INJURY_HISTORY": "Extra durability work for an area you've injured before.",
    "PLAN_RACE_A": "Goal race day.",
    "PLAN_RACE_B": "B race: easier days before and after, no strength in the last 4 days.",
    "PLAN_RACE_C": "C race: treated as a hard training session, easy days around it.",
    "RETURN_TO_TRAINING": "Graded return to training: sessions replace the plan until you're back.",
    "SUBJECTIVE_SEVERE_FATIGUE": "Exhaustion plus very poor sleep.",
    # recovery
    "RECOVERY_HRV_BELOW_PERSONAL_BASELINE": "Your HRV trend is below your personal normal range.",
    "RECOVERY_RHR_ABOVE_PERSONAL_BASELINE": "Your resting heart rate is above your personal normal range.",
    "RECOVERY_SLEEP_SHORT_VS_BASELINE": "You slept clearly less than usual.",
    "RECOVERY_MULTI_SIGNAL_CAUTION": "Several recovery signals point the same way.",
    "RECOVERY_SINGLE_SIGNAL_NOTE": "One signal is off, but on its own it doesn't justify changing the plan.",
    "READINESS_NO_MODIFY_REASON": "No reason found to change today's plan.",
    "LOAD_RECENT_HIGH_CONTEXT": "Your recent training load is high relative to your usual.",
    # data
    "DATA_INSUFFICIENT_FOR_READINESS": "Not enough recent data to judge readiness. A quick check-in helps.",
    "DATA_NO_CHECKIN": "No check-in today.",
    "DATA_BASELINE_INSUFFICIENT": "Not enough history yet to know your normal range.",
    "DATA_BASELINE_BRIDGING": "New device or data source: rebuilding your normal range.",
    "DATA_HRV_STALE": "No HRV reading from last night.",
    "DATA_RESTING_HR_STALE": "No resting heart rate for today.",
    "DATA_SLEEP_STALE": "No sleep data from last night.",
    # schedule / purpose
    "SCHEDULE_TIME_REDUCED": "You have less time than planned.",
    "SCHEDULE_TIME_SUFFICIENT": "You have enough time for the full session.",
    "PURPOSE_AEROBIC_PRESERVED": "The session's aerobic purpose is kept; nothing is made harder to compensate.",
    "PURPOSE_RECOVERY_PRESERVED": "It stays a recovery session.",
    "PURPOSE_TECHNIQUE_PRESERVED": "The technique focus is kept.",
    "PURPOSE_PRESERVED_SHORTER": "Same purpose and intensity, just shorter.",
    "PURPOSE_DOWNGRADED_TO_AEROBIC": "Too short for the planned intervals, so it becomes easy aerobic work.",
    "INTENSITY_REMOVED_FOR_RECOVERY": "Hard intervals are swapped for easy training to support recovery.",
    "VOLUME_REDUCED_FOR_RECOVERY": "Shorter and easier to support recovery.",
    "MISSED_NO_MAKEUP": "Missed sessions are not crammed into later days; consistency matters more than one session.",
    "ACCESS_POOL_UNAVAILABLE": "Pool unavailable.",
    "ACCESS_GYM_UNAVAILABLE": "Gym unavailable.",
    "ACCESS_BIKE_UNAVAILABLE": "Bike unavailable.",
    "ACCESS_UNAVAILABLE": "Equipment or location unavailable.",
    "ACCESS_WEATHER_INDOOR": "Bad weather: moved indoors with the same purpose.",
    "SKILL_PRACTICE_LOST": "This is not equivalent to swim-skill practice.",
    "IMPACT_LIMITED": "Running is higher impact, so the substitute is shorter.",
    # strength
    "STRENGTH_LOWER_BEFORE_KEY_RUN": "Heavy leg work too close before a key run would reduce run quality.",
    "STRENGTH_LOWER_BEFORE_KEY_BIKE": "Heavy leg work shortly before a key ride may reduce its quality.",
    "STRENGTH_UPPER_BEFORE_KEY_SWIM": "Heavy upper-body work shortly before a key swim may reduce its quality.",
    "STRENGTH_ORDER_PRIORITY": "Do the priority endurance session before strength on the same day.",
    "STRENGTH_SAME_DAY_SEPARATION": "Try to leave a few hours between sessions on the same day.",
    "STRENGTH_TOO_CLOSE_TO_RACE": "No strength training in the last days before the race.",
    "STRENGTH_HEAVY_LOWER_NEAR_RACE": "No heavy leg work in the final days before the race.",
    "STRENGTH_NOVELTY_NEAR_RACE": "No new exercises in the two weeks before a race.",
    "STRENGTH_INTERFERENCE_AVOIDED": "Moved to protect your key endurance session.",
    "STRENGTH_MAINTENANCE_PHASE": "Race-specific phase: short maintenance strength keeps gains with little fatigue.",
    "STRENGTH_REDUCED_FOR_PHASE": "Fewer strength sessions in this phase to protect key endurance work.",
    "STRENGTH_READINESS_CAUTION_REDUCE": "Lighter strength today: fewer sets, more reps in reserve.",
    "STRENGTH_SUBSTITUTED_FOR_CONSTRAINTS": "Exercise swapped for your equipment or restrictions.",
    "STRENGTH_SLOT_SKIPPED_NO_SAFE_OPTION": "An exercise was left out because no safe option fits today.",
    "STRENGTH_SESSION_CANCELLED_SAFETY": "Strength session cancelled for safety.",
    "STRENGTH_PROGRESS_LOAD": "All sets hit the top of the rep range at the target effort: add a small amount of weight.",
    "STRENGTH_PROGRESS_VARIANT_OR_REPS": "Ready to progress: add reps or use a harder variation.",
    "STRENGTH_INCREMENT_TOO_LARGE": "The next weight jump is too big; add reps or a set instead.",
    "STRENGTH_REPEAT_BUILD_REPS": "Repeat the weight and aim for one more rep per set.",
    "STRENGTH_EFFORT_EXCEEDED_REGRESS": "Sets were harder than intended: reduce the weight slightly.",
    "STRENGTH_TECHNIQUE_REGRESS": "Technique broke down: reduce the weight and own the movement.",
    "STRENGTH_DELOAD_REPEATED_STRUGGLE": "Repeated tough sessions: a lighter week will help you bounce back.",
    "STRENGTH_PAIN_OR_READINESS_STOP": "Pain or a safety stop: no loading today.",
    "STRENGTH_START_FROM_KNOWN_LIFT": "Starting load estimated from the lift you entered in your profile; adjust to hit the target reps in reserve.",
    "STRENGTH_START_FROM_YOUR_SHEET": "Starting from the weight in your routine/sheet; once you log it, targets follow your sessions.",
    "STRENGTH_NEW_EXERCISE_FAMILIARIZE": "New exercise: learn it with light weight first (no max testing).",
    # plan
    "PLAN_RECOVERY_WEEK": "Recovery week: lower volume so your body can absorb the training.",
    "PLAN_TAPER_VOLUME_REDUCED": "Taper: volume reduced, a little intensity kept so you arrive fresh.",
    "PLAN_BRICK_ADDED": "Brick run added after the long ride to practise running off the bike.",
    "PLAN_AUTO_RECOVERY_DAY": "Your lightest day is kept as a recovery day.",
    "PLAN_EXTRA_SWIM_FOR_SKILL": "Extra swim time because swimming is your developing discipline.",
    "PLAN_TIMELINE_SHORT": "The time to your race is short for this distance; expectations are adjusted.",
    "PLAN_AVAILABILITY_LIMITS_GOAL": "Your available time limits how much this plan can build.",
    "PLAN_CAPACITY_EXCEEDS_AVAILABILITY": "Your recent training is more than your available time.",
    "PLAN_SESSION_DROPPED_NO_SLOT": "A session didn't fit your availability and was left out.",
    "PLAN_KEY_SESSION_DROPPED_NO_SLOT": "A key session didn't fit your availability; consider adding time.",
    "PLAN_SESSION_SHORTENED_TO_FIT": "A session was shortened to fit your availability.",
    "PLAN_SESSION_KIND_DOWNGRADED_TO_FIT": "A session was made easier because the slot was short.",
    "PLAN_FREQUENCY_REDUCED_FOR_MIN_DURATION": "Fewer, longer sessions so each one is worthwhile.",
    "PLAN_ENDURANCE_LIMITED_BY_STRENGTH_TIME": "Strength sessions use part of your weekly time.",
    "PLAN_CONSERVATIVE_LIFESTYLE": "Short sleep, high stress or shift work: training builds more gradually.",
    "PLAN_RUNS_PAUSED_FOR_PAIN": "Runs are replaced with riding while you have lower-limb pain; get it assessed if it persists.",
    "PLAN_INTENSITY_HELD_FOR_CLEARANCE": "Your health screening suggests checking with a doctor first; hard sessions are held until you confirm clearance.",
    "PLAN_PROGRESSION_HELD": "Last week was tough (fatigue, pain or missed sessions), so this week doesn't increase volume.",
    "RUN_SINGLE_SESSION_SPIKE": "This run is much longer than your longest run in the last 30 days.",
    "RUN_KEY_SESSIONS_ADJACENT": "Two hard or long runs on consecutive days increase injury risk.",
    # execution (planned vs done)
    "EXEC_ON_TARGET": "Completed as planned.",
    "EXEC_PARTIAL": "Completed only partially (less than ~70% of the planned time).",
    "EXEC_HARDER_THAN_PLANNED": "Done harder than planned; easy days done hard cost recovery for key sessions.",
    "EXEC_EASIER_THAN_PLANNED": "Done easier than planned; the intended training stimulus may be missing.",
    "EXEC_LONGER_THAN_PLANNED": "Done clearly longer than planned.",
    "EXEC_SHORTER_THAN_PLANNED": "Done somewhat shorter than planned.",
    "EXEC_DURATION_ONLY": "Intensity couldn't be checked; add FTP, threshold pace, CSS or threshold HR.",
    "ATHLETE_ADDED_SESSION": "You added this session.",
    "ATHLETE_MOVED_SESSION": "You moved this session.",
    "CONTENT_UNREVIEWED_DRAFT": "This workout template has not yet been reviewed by a qualified coach.",
}

ESCALATION_TEXT = {
    "emergency": (
        "If you have chest pain, fainting, severe breathlessness or neurological symptoms now, "
        "call your local emergency number. This app cannot monitor emergencies."
    ),
    "medical_soon": "Please see a doctor before training again.",
    "qualified_assessment": "Get this checked by a physiotherapist or sports doctor if it persists.",
}


def describe(code: str) -> str:
    return REASON_TEXT.get(code, code.replace("_", " ").capitalize() + ".")


def describe_all(codes: Iterable[str]) -> list[str]:
    return [describe(c) for c in dict.fromkeys(codes)]


@dataclass(frozen=True, slots=True)
class Explanation:
    headline: str
    why: tuple[str, ...]
    todo: str


def explain_change(summary: str, codes: Iterable[str], todo: str = "") -> Explanation:
    return Explanation(summary, tuple(describe_all(codes)), todo)
