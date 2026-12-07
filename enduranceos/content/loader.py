"""Load bundled content: exercise catalog, strength templates, workout library, knowledge.

Content ships inside the package (enduranceos/content/...) so it is available on any host,
including serverless platforms. Parsing and validation are done by pure domain functions.
"""

import json
from functools import cache
from pathlib import Path
from typing import Any

from enduranceos.domain.knowledge import Article, parse_article
from enduranceos.domain.plan.workouts import WorkoutTemplate, parse_library
from enduranceos.domain.strength.catalog import Catalog, parse_catalog
from enduranceos.domain.strength.session import StrengthTemplate, parse_templates

CONTENT_DIR = Path(__file__).parent


def _read_json(relative: str) -> Any:
    return json.loads((CONTENT_DIR / relative).read_text(encoding="utf-8"))


@cache
def load_catalog() -> Catalog:
    return parse_catalog(_read_json("exercises/catalog.json"))


@cache
def load_strength_templates() -> dict[str, StrengthTemplate]:
    return parse_templates(_read_json("strength_templates/templates.json"), load_catalog())


@cache
def load_workout_library() -> dict[str, WorkoutTemplate]:
    return parse_library(_read_json("workouts/library.json"))


@cache
def load_knowledge() -> tuple[Article, ...]:
    root = CONTENT_DIR / "knowledge"
    return tuple(
        parse_article(path.relative_to(root).with_suffix("").as_posix(), path.read_text("utf-8"))
        for path in sorted(root.rglob("*.md"))
    )
