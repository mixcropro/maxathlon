"""CSV / Google Sheets importers: strength logs and planned sessions (external plans).

Google Sheets: "File > Download > CSV" or a published CSV export URL. Rows are validated
individually; bad rows are reported with line numbers, never silently dropped. Unknown
exercise names are returned as *unmapped* with suggestions; they are never guessed.
"""

import csv
import difflib
import io
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time

from enduranceos.domain.activity import Sport
from enduranceos.domain.schedule import PlannedSession, PlanSource, SessionKind, StrengthDemand
from enduranceos.domain.strength.catalog import Catalog, Level
from enduranceos.domain.strength.progression import Exposure, PerformedSet
from enduranceos.domain.strength.routine import RoutineExercise

LB_TO_KG = 0.45359237
MAX_ROWS = 20_000

ALIASES = {
    "squat": "back_squat",
    "back squat": "back_squat",
    "bb squat": "back_squat",
    "front squat": "front_squat",
    "goblet": "goblet_squat",
    "bench": "bench_press",
    "bench press": "bench_press",
    "bb bench": "bench_press",
    "db bench": "dumbbell_bench_press",
    "dumbbell bench": "dumbbell_bench_press",
    "deadlift": "deadlift",
    "dl": "deadlift",
    "conventional deadlift": "deadlift",
    "trap bar": "trap_bar_deadlift",
    "hex bar deadlift": "trap_bar_deadlift",
    "rdl": "romanian_deadlift",
    "romanian deadlift": "romanian_deadlift",
    "db rdl": "dumbbell_rdl",
    "ohp": "overhead_press",
    "overhead press": "overhead_press",
    "military press": "overhead_press",
    "pullup": "pull_up",
    "pullups": "pull_up",
    "pull ups": "pull_up",
    "chin up": "chin_up",
    "chinups": "chin_up",
    "chin ups": "chin_up",
    "row": "barbell_row",
    "bent over row": "barbell_row",
    "db row": "one_arm_dumbbell_row",
    "dumbbell row": "one_arm_dumbbell_row",
    "cable row": "cable_row",
    "lat pulldown": "lat_pulldown",
    "pulldown": "lat_pulldown",
    "hip thrust": "hip_thrust",
    "hip thrusts": "hip_thrust",
    "glute bridge": "glute_bridge",
    "lunge": "reverse_lunge",
    "lunges": "reverse_lunge",
    "split squat": "bulgarian_split_squat",
    "bulgarian": "bulgarian_split_squat",
    "bss": "bulgarian_split_squat",
    "step up": "step_up",
    "step ups": "step_up",
    "leg press": "leg_press",
    "leg curl": "leg_curl_machine",
    "hamstring curl": "leg_curl_machine",
    "calf raise": "standing_calf_raise",
    "calf raises": "standing_calf_raise",
    "seated calf raise": "seated_calf_raise",
    "plank": "front_plank",
    "side plank": "side_plank",
    "farmers walk": "farmer_carry",
    "farmer walk": "farmer_carry",
    "face pull": "face_pull",
    "face pulls": "face_pull",
    "push up": "push_up",
    "pushups": "push_up",
    "push ups": "push_up",
    "kb swing": "kettlebell_swing",
    "kettlebell swing": "kettlebell_swing",
    "pallof": "pallof_press",
    "incline db press": "incline_dumbbell_press",
    "incline dumbbell press": "incline_dumbbell_press",
    "incline press": "incline_dumbbell_press",
    "incline bench": "incline_bench_press",
    "incline bench press": "incline_bench_press",
    "fly": "chest_fly",
    "flyes": "chest_fly",
    "flys": "chest_fly",
    "chest fly": "chest_fly",
    "cable fly": "chest_fly",
    "pec deck": "chest_fly",
    "dip": "dips",
    "lateral raise": "lateral_raise",
    "lateral raises": "lateral_raise",
    "side raise": "lateral_raise",
    "side raises": "lateral_raise",
    "lat raise": "lateral_raise",
    "rear delt fly": "rear_delt_fly",
    "reverse fly": "rear_delt_fly",
    "rear delt": "rear_delt_fly",
    "curl": "dumbbell_curl",
    "curls": "dumbbell_curl",
    "bicep curl": "dumbbell_curl",
    "biceps curl": "dumbbell_curl",
    "bicep curls": "dumbbell_curl",
    "db curl": "dumbbell_curl",
    "bb curl": "barbell_curl",
    "barbell curl": "barbell_curl",
    "hammer curl": "hammer_curl",
    "hammer curls": "hammer_curl",
    "cable curl": "cable_curl",
    "tricep pushdown": "triceps_pushdown",
    "triceps pushdown": "triceps_pushdown",
    "pushdown": "triceps_pushdown",
    "rope pushdown": "triceps_pushdown",
    "tricep extension": "overhead_triceps_extension",
    "overhead extension": "overhead_triceps_extension",
    "skull crusher": "skull_crusher",
    "skull crushers": "skull_crusher",
    "skullcrusher": "skull_crusher",
    "leg extension": "leg_extension",
    "leg extensions": "leg_extension",
    "hip abduction": "hip_abduction",
    "abduction": "hip_abduction",
    "abductor": "hip_abduction",
    "hip adduction": "hip_adduction",
    "adduction": "hip_adduction",
    "adductor": "hip_adduction",
    "hack squat": "hack_squat",
    "chest supported row": "chest_supported_row",
    "shrug": "shrug",
    "shrugs": "shrug",
    "back extension": "back_extension",
    "hyperextension": "back_extension",
    "hyperextensions": "back_extension",
    "cable crunch": "cable_crunch",
    "hanging leg raise": "hanging_leg_raise",
    "straight arm pulldown": "straight_arm_pulldown",
    "glute kickback": "glute_kickback",
    "kickback": "glute_kickback",
}


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", text.lower()).strip().replace("  ", " ")


def _header_map(headers: Iterable[str], wanted: Mapping[str, tuple[str, ...]]) -> dict[str, str]:
    norm = {_norm(h).replace(" ", "_"): h for h in headers if h}
    out: dict[str, str] = {}
    for key, options in wanted.items():
        for opt in options:
            if opt in norm:
                out[key] = norm[opt]
                break
    return out


def _parse_date(text: str) -> date:
    t = text.strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%m/%d/%Y", "%d.%m.%y", "%Y/%m/%d"):
        try:
            return datetime.strptime(t, fmt).date()  # noqa: DTZ007 - calendar date only
        except ValueError:
            continue
    raise ValueError(f"unrecognised date {text!r}")


def _float(text: str | None) -> float | None:
    if text is None or not text.strip():
        return None
    return float(text.strip().replace(",", "."))


@dataclass(frozen=True, slots=True)
class RowError:
    line: int
    message: str


@dataclass(frozen=True, slots=True)
class Unmapped:
    name: str
    lines: tuple[int, ...]
    suggestions: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RoutineDraft:
    """A routine read from the sheet: exercises in sheet order with sets/reps/last weight."""

    name: str
    exercises: tuple[RoutineExercise, ...]
    assumed_ranges: tuple[str, ...] = ()  # exercise keys whose rep range was inferred


@dataclass(slots=True)
class StrengthImport:
    exposures: list[Exposure] = field(default_factory=list)
    routines: list[RoutineDraft] = field(default_factory=list)
    errors: list[RowError] = field(default_factory=list)
    unmapped: list[Unmapped] = field(default_factory=list)
    rows_read: int = 0


def resolve_exercise(name: str, catalog: Catalog, user_aliases: Mapping[str, str]) -> str | None:
    n = _norm(name)
    if n in user_aliases:
        return user_aliases[n]
    key = n.replace(" ", "_")
    if key in catalog:
        return key
    for ex in catalog.exercises.values():
        if _norm(ex.name) == n:
            return ex.key
    return ALIASES.get(n)


STRENGTH_HEADERS = {
    "date": ("date", "day", "datum"),
    "routine": (
        "routine",
        "workout",
        "session",
        "split",
        "day_name",
        "training_day",
        "program_day",
        "day",
    ),
    "exercise": ("exercise", "movement", "lift", "exercise_name"),
    "set": ("set", "set_number", "set_no"),
    "sets": ("sets",),
    "reps": ("reps", "repetitions", "rep", "rep_range", "target_reps"),
    "weight_kg": ("weight_kg", "kg", "load_kg"),
    "weight_lb": ("weight_lb", "lb", "lbs", "weight_lbs"),
    "weight": ("weight", "load"),
    "rir": ("rir", "reps_in_reserve"),
    "rpe": ("rpe",),
    "technique": ("technique_ok", "technique", "form_ok"),
    "pain": ("pain", "pain_0_10"),
    "equipment": ("equipment", "equipment_id", "machine"),
}

REP_RANGE = re.compile(r"^\s*(\d{1,2})\s*(?:[-\u2013/]|to)\s*(\d{1,2})\s*$")


def _reps(text: str) -> tuple[int, int | None]:
    """'8' -> (8, None); '8-10' / '8 to 10' -> (8, 10)."""
    m = REP_RANGE.match(text or "")
    if m:
        low, high = int(m.group(1)), int(m.group(2))
        return min(low, high), max(low, high)
    return int(float(text.strip().replace(",", "."))), None


def _is_date(text: str) -> bool:
    try:
        _parse_date(text)
    except ValueError:
        return False
    return True


def import_strength_csv(
    text: str,
    catalog: Catalog,
    *,
    default_unit: str = "kg",
    user_aliases: Mapping[str, str] | None = None,
) -> StrengthImport:
    """Strength history and/or routines from a sheet.

    - Rows with a date are history (one row per set, or a ``sets`` column).
    - A routine column (``routine``/``workout``/``session``/``split``, or ``day`` holding
      names like "Push" or "Day 1") groups exercises into routines. Without dates, each row
      defines an exercise of a routine; with dates, the latest session of each routine does.
    - ``reps`` may be a range ("8-10"); a single number becomes a 2-rep range (8 -> 8-10).
    """
    user_aliases = {_norm(k): v for k, v in (user_aliases or {}).items()}
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    rows = list(reader)
    headers = reader.fieldnames or []
    cols = _header_map(headers, STRENGTH_HEADERS)
    # "day" can be a date column or a routine name ("Day 1", "Push"): decide from the values.
    if cols.get("date") and cols.get("date") == cols.get("routine"):
        values = [(r.get(cols["date"]) or "").strip() for r in rows[:50]]
        if any(values) and all(_is_date(v) for v in values if v):
            cols.pop("routine")
        else:
            cols.pop("date")
    out = StrengthImport()
    if "exercise" not in cols or "reps" not in cols:
        out.errors.append(RowError(1, "required columns: exercise, reps (+ date and/or routine)"))
        return out
    if "date" not in cols and "routine" not in cols:
        out.errors.append(RowError(1, "add a date column (history) or a routine column"))
        return out
    grouped: dict[tuple[date, str, str | None], list[PerformedSet]] = defaultdict(list)
    # routine -> latest date (None = definition rows) -> ordered exercise rows
    plans: dict[str, dict[date | None, dict[str, list[tuple[int, int | None, float | None]]]]]
    plans = defaultdict(lambda: defaultdict(dict))
    unknown: dict[str, list[int]] = defaultdict(list)
    for line, row in enumerate(rows, start=2):
        out.rows_read += 1
        if out.rows_read > MAX_ROWS:
            out.errors.append(RowError(line, "row limit reached; remaining rows ignored"))
            break
        name = (row.get(cols["exercise"]) or "").strip()
        if not name:
            continue
        key = resolve_exercise(name, catalog, user_aliases)
        if key is None:
            unknown[name].append(line)
            continue
        try:
            day_text = (row.get(cols["date"]) or "").strip() if "date" in cols else ""
            day = _parse_date(day_text) if day_text else None
            routine = (row.get(cols["routine"]) or "").strip()[:60] if "routine" in cols else ""
            if day is None and not routine:
                raise ValueError("row has neither a date nor a routine")
            reps, rep_high = _reps(row[cols["reps"]])
            weight = None
            if "weight_kg" in cols:
                weight = _float(row.get(cols["weight_kg"]))
            elif "weight_lb" in cols:
                lb = _float(row.get(cols["weight_lb"]))
                weight = None if lb is None else lb * LB_TO_KG
            elif "weight" in cols:
                w = _float(row.get(cols["weight"]))
                weight = None if w is None else (w * LB_TO_KG if default_unit == "lb" else w)
            rir = _float(row.get(cols["rir"])) if "rir" in cols else None
            if rir is None and "rpe" in cols:
                rpe = _float(row.get(cols["rpe"]))
                rir = None if rpe is None else max(0.0, 10.0 - rpe)  # RPE 10 = 0 RIR
            tech_raw = (
                (row.get(cols["technique"]) or "").strip().lower() if "technique" in cols else ""
            )
            technique = tech_raw not in ("no", "false", "0", "bad", "poor")
            pain = int(_float(row.get(cols["pain"])) or 0) if "pain" in cols else 0
            n_sets = int(_float(row.get(cols["sets"])) or 1) if "sets" in cols else 1
            n_sets = max(1, min(n_sets, 20))
            equipment = (
                (row.get(cols["equipment"]) or "").strip() or None if "equipment" in cols else None
            )
            s = PerformedSet(reps, weight, rir, technique, pain)
        except (ValueError, KeyError, TypeError) as exc:
            out.errors.append(RowError(line, str(exc)))
            continue
        if day is not None and rep_high is None:  # a range is a target, not what was done
            grouped[(day, key, equipment)].extend([s] * n_sets)
        if routine:
            entries = plans[routine][day].setdefault(key, [])
            entries.extend([(reps, rep_high, weight)] * n_sets)
    for (day, key, equipment), sets in sorted(grouped.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        out.exposures.append(Exposure(day, key, tuple(sets), equipment))
    for name, by_day in plans.items():
        dated = [d for d in by_day if d is not None]
        rows_for = by_day[max(dated)] if dated else by_day[None]
        exercises, assumed = [], []
        for key, planned in rows_for.items():
            highs = [h for _, h, _ in planned if h is not None]
            low = min(r for r, _, _ in planned)
            high = max(highs) if highs else low + 2
            if not highs:
                assumed.append(key)
            loads = [w for _, _, w in planned if w is not None]
            try:
                exercises.append(
                    RoutineExercise(
                        key,
                        sets=min(len(planned), 10),
                        rep_min=max(1, low),
                        rep_max=min(50, max(high, low)),
                        start_load_kg=max(loads) if loads else None,
                    )
                )
            except ValueError as exc:
                out.errors.append(RowError(1, f"{name}: {key}: {exc}"))
        if exercises:
            out.routines.append(RoutineDraft(name, tuple(exercises[:20]), tuple(assumed)))
    names = [ex.name for ex in catalog.exercises.values()]
    for name, lines in unknown.items():
        sugg = difflib.get_close_matches(name.title(), names, n=3, cutoff=0.5)
        keys = tuple(next(e.key for e in catalog.exercises.values() if e.name == s) for s in sugg)
        out.unmapped.append(Unmapped(name, tuple(lines), keys))
    return out


# ------------------------------------------------------------------ planned sessions

PLAN_HEADERS = {
    "date": ("date", "day", "datum"),
    "time": ("time", "start", "start_time"),
    "sport": ("sport", "discipline", "type", "activity"),
    "title": ("title", "workout", "name", "session", "description"),
    "duration": ("duration", "duration_min", "minutes", "time_min", "length"),
    "kind": ("kind", "intensity", "session_type", "category"),
    "key": ("key", "priority", "key_session"),
    "distance_km": ("distance_km", "km", "distance"),
    "lower": ("lower_body", "legs", "lower_intensity"),
    "source": ("source", "plan", "from"),
}

SPORT_WORDS = {
    Sport.BIKE: ("bike", "ride", "cycling", "cycle", "mywhoosh", "zwift", "trainer", "ftp"),
    Sport.RUN: ("run", "running", "jog"),
    Sport.SWIM: ("swim", "swimming", "pool"),
    Sport.STRENGTH: ("gym", "strength", "weights", "lifting", "full body", "fullbody"),
}
KIND_WORDS: tuple[tuple[SessionKind, tuple[str, ...]], ...] = (
    (SessionKind.BRICK, ("brick",)),
    (SessionKind.VO2, ("vo2", "v02", "max aerobic", "hill repeats")),
    (SessionKind.THRESHOLD, ("threshold", "ftp", "lactate", "cruise interval", "css")),
    (SessionKind.TEMPO, ("tempo", "sweet spot", "sweetspot", "steady state", "intervals")),
    (SessionKind.RACE_PACE, ("race pace", "race-pace", "race sim")),
    (SessionKind.LONG, ("long",)),
    (SessionKind.RECOVERY, ("recovery", "recover", "regen")),
    (SessionKind.TECHNIQUE, ("technique", "drill", "drills")),
    (SessionKind.EASY, ("easy", "z2", "zone 2", "endurance", "aerobic")),
)


HEAVY_LOWER_WORDS = ("legs", "lower", "squat", "deadlift", "heavy", "full body", "fullbody")


@dataclass(slots=True)
class PlanImport:
    sessions: list[PlannedSession] = field(default_factory=list)
    errors: list[RowError] = field(default_factory=list)
    interpreted: list[str] = field(default_factory=list)  # fields inferred from text


def _duration_minutes(text: str) -> float:
    t = text.strip().lower().replace(",", ".")
    if ":" in t:
        parts = [float(p) for p in t.split(":")]
        return parts[0] * 60 + parts[1] + (parts[2] / 60 if len(parts) > 2 else 0)
    m = re.fullmatch(r"(?:(\d+(?:\.\d+)?)\s*h)?\s*(?:(\d+(?:\.\d+)?)\s*(?:m|min|mins)?)?", t)
    if m and (m.group(1) or m.group(2)):
        return float(m.group(1) or 0) * 60 + float(m.group(2) or 0)
    raise ValueError(f"unrecognised duration {text!r}")


def _detect(text: str, table: Iterable[tuple[object, tuple[str, ...]]]) -> object | None:
    low = f" {_norm(text)} "
    for value, words in table:
        if any(f" {w} " in low or (" " in w and w in low) for w in words):
            return value
    return None


def import_plan_csv(text: str, *, id_prefix: str = "ext") -> PlanImport:
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    cols = _header_map(reader.fieldnames or [], PLAN_HEADERS)
    out = PlanImport()
    if "date" not in cols or "duration" not in cols:
        out.errors.append(RowError(1, "required columns: date, duration (+ sport or title)"))
        return out
    for line, row in enumerate(reader, start=2):
        if line > MAX_ROWS:
            out.errors.append(RowError(line, "row limit reached"))
            break
        title = (row.get(cols.get("title", ""), "") or "").strip()[:120]
        sport_text = (row.get(cols.get("sport", ""), "") or "").strip()
        try:
            day = _parse_date(row[cols["date"]])
            minutes = _duration_minutes(row[cols["duration"]])
            sport = _detect(sport_text, SPORT_WORDS.items()) or _detect(title, SPORT_WORDS.items())
            if not isinstance(sport, Sport):
                raise ValueError("could not determine sport (bike/run/swim/strength)")
            kind_text = (row.get(cols.get("kind", ""), "") or "") + " " + title
            kind = _detect(kind_text, KIND_WORDS)
            if sport == Sport.STRENGTH:
                kind = SessionKind.STRENGTH
            if not isinstance(kind, SessionKind):
                kind = SessionKind.ENDURANCE
                out.interpreted.append(f"line {line}: intensity not stated; assumed endurance")
            start = None
            if "time" in cols and (row.get(cols["time"]) or "").strip():
                hh, mm = [*row[cols["time"]].strip().split(":"), "0"][:2]
                start = time(int(hh), int(mm))
            key_raw = (row.get(cols.get("key", ""), "") or "").strip().lower()
            key = key_raw in ("1", "yes", "true", "key", "a", "high") or kind in (
                SessionKind.THRESHOLD,
                SessionKind.VO2,
                SessionKind.LONG,
                SessionKind.RACE_PACE,
            )
            dist = _float(row.get(cols["distance_km"])) if "distance_km" in cols else None
            demand = None
            if sport == Sport.STRENGTH:
                lower_txt = (row.get(cols.get("lower", ""), "") or "").strip().lower()
                lower = {"low": Level.LOW, "moderate": Level.MODERATE, "high": Level.HIGH}.get(
                    lower_txt
                )
                if lower is None:
                    heavy = _detect(title, ((Level.HIGH, HEAVY_LOWER_WORDS),))
                    lower = heavy if isinstance(heavy, Level) else Level.MODERATE
                    out.interpreted.append(
                        f"line {line}: lower-body demand inferred as {lower.value} from title"
                    )
                demand = StrengthDemand(lower, Level.MODERATE)
            out.sessions.append(
                PlannedSession(
                    id=f"{id_prefix}-{line}",
                    sport=sport,
                    kind=kind,
                    local_date=day,
                    duration_s=minutes * 60,
                    start_local=start,
                    key=key,
                    strength=demand,
                    source=PlanSource.EXTERNAL_IMPORT,
                    title=title,
                    distance_m=None if dist is None else dist * 1000,
                )
            )
        except (ValueError, KeyError, TypeError) as exc:
            out.errors.append(RowError(line, str(exc)))
    return out
