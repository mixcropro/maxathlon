"""Architecture guard: the coaching engine (enduranceos.domain) stays pure.

It may not import the web layer, database, AI providers, integrations, or I/O libraries.
This keeps the engine readable, testable, and usable without AI or network access.
"""

import ast
from pathlib import Path

import enduranceos

DOMAIN = Path(enduranceos.__file__).parent / "domain"
FORBIDDEN = (
    "fastapi",
    "starlette",
    "sqlalchemy",
    "httpx",
    "requests",
    "socket",
    "subprocess",
    "urllib",
    "enduranceos.web",
    "enduranceos.db",
    "enduranceos.ai",
    "enduranceos.integrations",
    "enduranceos.services",
)


def imported_modules(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
    return names


def test_domain_is_pure() -> None:
    violations = [
        f"{path.name} imports {module}"
        for path in DOMAIN.rglob("*.py")
        for module in imported_modules(path)
        if module.startswith(FORBIDDEN)
    ]
    assert violations == []
