"""Load reviewed content (exercise catalog, strength templates) from the repository.

Content location: ``ENDURANCEOS_CONTENT_DIR`` or the nearest ``content/`` directory above
this file. Parsing/validation is done by pure domain functions.
"""

import json
import os
from functools import cache
from pathlib import Path
from typing import Any

from enduranceos.domain.plan.workouts import WorkoutTemplate, parse_library
from enduranceos.domain.strength.catalog import Catalog, parse_catalog
from enduranceos.domain.strength.session import StrengthTemplate, parse_templates


def content_dir() -> Path:
    env = os.environ.get("ENDURANCEOS_CONTENT_DIR")
    if env:
        return Path(env)
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "content"
        if (candidate / "exercises" / "catalog.json").is_file():
            return candidate
    raise FileNotFoundError("content directory not found; set ENDURANCEOS_CONTENT_DIR")


def _read(path: Path) -> Any:
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


@cache
def load_catalog() -> Catalog:
    return parse_catalog(_read(content_dir() / "exercises" / "catalog.json"))


@cache
def load_strength_templates() -> dict[str, StrengthTemplate]:
    return parse_templates(
        _read(content_dir() / "strength_templates" / "templates.json"), load_catalog()
    )


@cache
def load_workout_library() -> dict[str, WorkoutTemplate]:
    return parse_library(_read(content_dir() / "workouts" / "library.json"))
