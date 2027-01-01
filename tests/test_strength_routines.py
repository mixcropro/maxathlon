"""Your own strength routines: any split, rotation, targets, logging, sheet import, isolation."""

import re
from collections.abc import Iterator
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from hypothesis import given
from hypothesis import strategies as st

from maxathlon import db
from maxathlon.content.loader import load_catalog
from maxathlon.domain.strength.catalog import Level
from maxathlon.domain.strength.progression import (
    Action,
    Exposure,
    PerformedSet,
    Prescription,
    next_prescription,
)
from maxathlon.domain.strength.routine import (
    Region,
    Routine,
    RoutineError,
    RoutineExercise,
    custom_exercise,
    next_start,
    rotation,
    set_targets,
    to_template,
    with_exercises,
)
from maxathlon.domain.strength.session import build_session
from maxathlon.domain.strength.substitution import SubstitutionContext
from maxathlon.integrations.spreadsheet import import_strength_csv
from tests.test_app import _profile_form, signup

CAT = load_catalog()
D = date(2026, 12, 7)


# ------------------------------------------------------------------ domain


@given(
    st.lists(st.text(min_size=1, max_size=3), min_size=1, max_size=7, unique=True),
    st.integers(0, 7),
    st.integers(0, 20),
)
def test_rotation_cycles_in_order(keys: list[str], n: int, start: int) -> None:
    got = rotation(keys, n, start)
    assert len(got) == n
    assert all(got[i] == keys[(start + i) % len(keys)] for i in range(n))


def test_next_start_continues_after_last_used() -> None:
    assert next_start(["a", "b", "c"], "c") == 0
    assert next_start(["a", "b", "c"], "a") == 1
    assert next_start(["a", "b", "c"], None) == 0


def test_routine_validation() -> None:
    with pytest.raises(RoutineError):
        RoutineExercise("bench_press", rep_min=12, rep_max=8)
    with pytest.raises(RoutineError):
        Routine("routine:1", " ", (RoutineExercise("bench_press"),))
    with pytest.raises(RoutineError):
        to_template(Routine("routine:1", "X", (RoutineExercise("nope"),)), CAT)


def test_your_exercises_kept_but_pain_area_still_protected() -> None:
    r = Routine(
        "routine:1",
        "Legs",
        (RoutineExercise("back_squat", rep_min=5, rep_max=8), RoutineExercise("leg_extension")),
    )
    tpl = to_template(r, CAT)
    from maxathlon.domain.strength.routine import routine_context

    # no equipment ticked, novice skill limit: your own choice is still used
    ctx = routine_context(tpl, CAT, SubstitutionContext(equipment=frozenset(), max_skill=1))
    built = build_session(tpl, CAT, ctx)
    assert [b.exercise.key for b in built.exercises] == ["back_squat", "leg_extension"]
    assert built.demand.lower == Level.HIGH
    # current knee pain: nothing that loads the knee
    sore = build_session(
        tpl, CAT, ctx.__class__(**{**_ctx_dict(ctx), "restricted_areas": frozenset({"knee"})})
    )
    assert all("knee" not in b.exercise.loads_areas for b in sore.exercises)


def _ctx_dict(ctx: SubstitutionContext) -> dict[str, object]:
    return {f: getattr(ctx, f) for f in ctx.__dataclass_fields__}


def test_custom_exercise_is_conservative() -> None:
    ex = custom_exercise("my_sled_push", "Sled push", Region.LOWER, compound=True, increment_kg=10)
    cat = with_exercises(CAT, [ex])
    assert ex.is_lower_body and "knee" in ex.loads_areas and "my_sled_push" in cat
    with pytest.raises(RoutineError):
        custom_exercise("sled", "Sled", Region.LOWER, compound=False, increment_kg=None)


def _exp(reps: list[int], load: float) -> Exposure:
    return Exposure(D, "bench_press", tuple(PerformedSet(r, load, 2) for r in reps))


def test_targets_add_a_rep_then_weight() -> None:
    rx = Prescription("bench_press", 3, 8, 10, 2, 3, 60)
    last = _exp([9, 8, 8], 60)
    d = next_prescription(rx, [last], 2.5)
    assert d.action == Action.REPEAT
    assert [t.reps for t in set_targets(d, last)] == [10, 9, 9]
    top = _exp([10, 10, 10], 60)
    d2 = next_prescription(rx, [top], 2.5)
    assert d2.action == Action.PROGRESS_LOAD
    assert {(t.reps, t.load_kg) for t in set_targets(d2, top)} == {(8, 62.5)}


def test_pain_stops_targets() -> None:
    rx = Prescription("bench_press", 3, 8, 10, 2, 3, 60)
    hurt = Exposure(D, "bench_press", (PerformedSet(8, 60, 2, pain=5),))
    assert set_targets(next_prescription(rx, [hurt], 2.5), hurt) == ()


def test_sheet_with_routines_and_ranges() -> None:
    csv = "Day,Exercise,Sets,Reps,Kg\nPush,Bench,3,8-10,60\nPush,Lateral raises,3,12,8\nLegs,Squat,4,6,90\nLegs,Sissy thing,3,10,\n"
    res = import_strength_csv(csv, CAT)
    assert [r.name for r in res.routines] == ["Push", "Legs"]
    push = res.routines[0].exercises
    assert (push[0].exercise_key, push[0].rep_min, push[0].rep_max, push[0].start_load_kg) == (
        "bench_press",
        8,
        10,
        60,
    )
    assert (push[1].rep_min, push[1].rep_max) == (12, 14)
    assert not res.exposures  # no dates: definitions only
    assert [u.name for u in res.unmapped] == ["Sissy thing"]


def test_sheet_history_with_dates() -> None:
    csv = "Date,Workout,Exercise,Set,Reps,Weight\n2026-12-01,Upper,Bench,1,8,60\n2026-12-01,Upper,Bench,2,8,60\n"
    res = import_strength_csv(csv, CAT)
    assert len(res.exposures) == 1 and len(res.exposures[0].sets) == 2
    assert res.routines[0].exercises[0].sets == 2


# ------------------------------------------------------------------ app


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("APP_ENV", "test")
    db.reset_for_tests("sqlite://")
    from maxathlon.web.app import create_app

    yield TestClient(create_app(), headers={"origin": "http://testserver"})
    db.reset_for_tests("sqlite://")


SHEET = (
    "Routine,Exercise,Sets,Reps,Kg\n"
    "Push,Bench press,3,8-10,60\nPush,Triceps pushdown,3,10-12,25\n"
    "Pull,Lat pulldown,3,8-10,50\nPull,Cable curl,3,10-12,15\n"
    "Legs,Back squat,3,5-8,90\nLegs,Leg extension,3,10-12,40\n"
)


def _routine_keys(c: TestClient) -> list[str]:
    from maxathlon.db import Workout, WorkoutVersion

    with db.session() as s:
        rows = (
            s.query(Workout, WorkoutVersion)
            .join(WorkoutVersion, WorkoutVersion.workout_id == Workout.id)
            .filter(Workout.sport == "strength")
            .order_by(Workout.local_date)
            .all()
        )
        return [v.content.get("template_id", "") for _, v in rows]


def test_import_creates_routines_plan_rotates_and_logging_progresses(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monday = date.today() - timedelta(days=date.today().weekday())
    monkeypatch.setattr("maxathlon.services.sync.now_local_date", lambda _user: monday)
    signup(client)
    client.post("/onboarding", data=_profile_form(strength_sessions="5", priority="strength_first"))
    r = client.post("/strength/import", files={"file": ("s.csv", SHEET, "text/csv")})
    assert "Routines: Push, Pull, Legs" in r.text
    again = client.post("/strength/import", files={"file": ("s.csv", SHEET, "text/csv")})
    assert "Routines: Push, Pull, Legs" in again.text  # idempotent: updated, not duplicated
    from maxathlon.db import StrengthRoutine

    with db.session() as s:
        assert s.query(StrengthRoutine).count() == 3
    client.post("/plan/choose", data={"choice": "strength"})
    keys = [k for k in _routine_keys(client) if k]
    assert keys and all(k.startswith("routine:") for k in keys)
    ids = sorted({int(k.split(":")[1]) for k in keys})
    assert len(ids) == 3
    counts = [keys.count(f"routine:{i}") for i in ids]
    assert min(counts) >= 2 and max(counts) - min(counts) <= 1  # balanced rotation

    # start Push now: targets from the sheet, then log -> next time adds reps
    page = client.get(f"/strength/session?routine={ids[0]}").text
    assert "60 kg" in page and "Starting from the weight in your routine" in page
    token = re.search(r'name="token" value="(\w+)"', page).group(1)  # type: ignore[union-attr]
    form = {
        "token": token,
        "routine_id": str(ids[0]),
        "day": monday.isoformat(),
        "key0": "bench_press",
        "r0_0": "9",
        "w0_0": "60",
        "r0_1": "8",
        "w0_1": "60",
        "r0_2": "8",
        "w0_2": "60",
    }
    assert "Saved 1 exercises" in client.post("/strength/session", data=form).text
    assert "Already saved" in client.post("/strength/session", data=form).text
    page = client.get(f"/strength/session?routine={ids[0]}").text
    assert "9\u00d760 kg" in page and "10, 9, 9 reps" in page


def test_other_users_routines_are_not_accessible(client: TestClient) -> None:
    signup(client)
    client.post("/onboarding", data=_profile_form())
    client.post("/strength/import", files={"file": ("s.csv", SHEET, "text/csv")})
    from maxathlon.db import StrengthRoutine

    with db.session() as s:
        rid = s.query(StrengthRoutine).first().id  # type: ignore[union-attr]
    client.post("/logout")
    signup(client, "other@example.com")
    client.post("/onboarding", data=_profile_form())
    assert "Bench press" not in client.get(f"/strength/routine/{rid}").text
    assert "Nothing to log" in client.get(f"/strength/session?routine={rid}").text
    client.post(f"/strength/routine/{rid}/delete")
    client.post(
        "/strength/routine", data={"routine_id": str(rid), "name": "Hijack", "ex0": "push_up"}
    )
    with db.session() as s:
        row = s.get(StrengthRoutine, rid)
        assert row is not None and row.active and row.name == "Push"


def test_routine_editor_and_sessions_per_week(client: TestClient) -> None:
    signup(client)
    client.post("/onboarding", data=_profile_form())
    r = client.post(
        "/strength/routine",
        data={
            "name": "Full body",
            "ex0": "goblet_squat",
            "sets0": "3",
            "rmin0": "8",
            "rmax0": "12",
        },
    )
    assert "saved" in r.text
    assert "Full body" in client.get("/strength").text
    client.post("/strength/frequency", data={"per_week": "7"})
    from maxathlon.services.profile import latest_profile

    with db.session() as s:
        from maxathlon.db import User

        uid = s.query(User).one().id
        assert latest_profile(s, uid).strength_sessions == 7  # type: ignore[union-attr]
    _ = timedelta


def test_compact_reps_notation_and_exercise_note_persists(client: TestClient) -> None:
    signup(client)
    client.post("/onboarding", data=_profile_form())
    client.post(
        "/strength/routine",
        data={
            "name": "Gym A",
            "ex0": "bench_press",
            "sets0": "3",
            "rmin0": "8",
            "rmax0": "10",
            "load0": "60",
        },
    )
    from maxathlon.db import StrengthRoutine

    with db.session() as s:
        rid = s.query(StrengthRoutine).one().id
    page = client.get(f"/strength/session?routine={rid}").text
    token = re.search(r'name="token" value="(\w+)"', page).group(1)  # type: ignore[union-attr]
    # Submit compact 10/9/9 notation + exercise swap note without per-set r0_* fields
    resp = client.post(
        "/strength/session",
        data={
            "token": token,
            "routine_id": str(rid),
            "day": date.today().isoformat(),
            "key0": "bench_press",
            "target_sets0": "3",
            "reps_line0": "10/9/9",
            "kg_line0": "60",
            "note0": "Left shoulder felt tight on set 3",
        },
    )
    assert "Saved 1 exercises" in resp.text
    next_page = client.get(f"/strength/session?routine={rid}").text
    assert "Left shoulder felt tight on set 3" in next_page
    assert "3 &times; 10" in next_page and "60 kg" in next_page
