"""Architecture guard: enforce hexagonal layering by static import analysis.

The domain must stay pure (AGENTS.md rule 4, ARCHITECTURE.md section 1/3). This test fails
if a domain module imports a framework, I/O library, provider SDK, or an outer layer, and
if the application layer imports infrastructure.
"""

import ast
from collections.abc import Iterator
from pathlib import Path

import enduranceos

PACKAGE_ROOT = Path(enduranceos.__file__).parent

# Top-level modules the pure domain may never import.
DOMAIN_FORBIDDEN_TOP_LEVEL = frozenset(
    {
        "fastapi",
        "starlette",
        "sqlalchemy",
        "alembic",
        "psycopg",
        "redis",
        "dramatiq",
        "boto3",
        "httpx",
        "httpx2",
        "requests",
        "anthropic",
        "openai",
        "socket",
        "subprocess",
        "urllib",
    }
)


def _imported_modules(path: Path) -> Iterator[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            yield node.module


def _modules_in(layer: str) -> list[Path]:
    files = sorted((PACKAGE_ROOT / layer).rglob("*.py"))
    assert files, f"layer {layer!r} has no modules; package layout changed?"
    return files


def test_package_exposes_version() -> None:
    assert isinstance(enduranceos.__version__, str)


def test_domain_has_no_framework_io_or_outer_layer_imports() -> None:
    violations: list[str] = []
    for path in _modules_in("domain"):
        for module in _imported_modules(path):
            top = module.split(".")[0]
            if top in DOMAIN_FORBIDDEN_TOP_LEVEL or module.startswith(
                ("enduranceos.application", "enduranceos.infrastructure")
            ):
                violations.append(f"{path.relative_to(PACKAGE_ROOT)} imports {module}")
    assert violations == []


def test_application_does_not_import_infrastructure() -> None:
    violations = [
        f"{path.relative_to(PACKAGE_ROOT)} imports {module}"
        for path in _modules_in("application")
        for module in _imported_modules(path)
        if module.startswith("enduranceos.infrastructure")
    ]
    assert violations == []


def test_guard_detects_forbidden_import(tmp_path: Path) -> None:
    """Regression: the guard itself must flag a violation, not silently pass."""
    bad = tmp_path / "bad.py"
    bad.write_text("import fastapi\nfrom enduranceos.infrastructure import x\n", encoding="utf-8")
    found = list(_imported_modules(bad))
    assert "fastapi" in found
    assert "enduranceos.infrastructure" in found
