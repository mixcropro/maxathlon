# ADR-0001: Monorepo layout and toolchain

- **Status:** Accepted (E0-01)
- **Date:** 2026-12-07
- **Owner:** Engineering

## Context

The specification (README, ARCHITECTURE §3) asks for a pnpm + Turborepo monorepo containing a
Next.js PWA, a FastAPI API, a worker, and an importable Python coaching package, with root
commands `format:check`, `lint`, `typecheck`, `test`, `test:integration`, `build`.

## Decision

| Concern | Choice | Notes |
|---|---|---|
| JS package manager | pnpm 10.34.9 (pinned via `packageManager`, via Corepack) | Lockfile `pnpm-lock.yaml` |
| Task runner | Turborepo 2.11 | Python packages get a thin `package.json` shim so Turbo orchestrates every language uniformly |
| Python env/lock | uv 0.13 workspace (virtual root), `uv.lock` | Members: `services/coaching`, `apps/api`, `apps/worker` |
| Python | 3.14 (`.python-version`, `requires-python >=3.14`) | Only version verified locally; widen only with CI matrix proof |
| Python quality | Ruff (lint + format), MyPy `--strict` + Pydantic plugin, Pytest | Config centralised in root `pyproject.toml` |
| API | FastAPI 0.165 + Pydantic 2.14 | `/api/v1` prefix per API_AND_EVENTS |
| Web | Next.js 16.5 (App Router), React 19.3, Tailwind 4.3, TypeScript 5.9 | TS 7 rejected: `eslint-config-next` requires `<6.1` |
| Web/contract tests | Vitest 5 + Testing Library + jsdom | |
| Contracts | `packages/contracts` loads `/schemas/*.json` in place (no copies) and validates with Ajv 2020-12 strict | Generated TS types/OpenAPI client deferred to issue #13 |
| Formatting | Prettier for TS/JSON/config; Ruff format for Python | Spec pack (`docs/`, `prompts/`, `schemas/`, `examples/`, `AGENTS.md`, `README.md`) excluded from Prettier to avoid rewriting reviewed content |

Python tests live in `<package>/tests/` (outside `src/`) rather than
`src/enduranceos/tests/` as sketched in ARCHITECTURE §3, so tests are not shipped in wheels.

A static import-boundary test (`services/coaching/tests/test_architecture.py`) enforces that
`enduranceos.domain` imports no framework/I/O/provider SDK and no outer layer, and that
`application` does not import `infrastructure`.

## Alternatives

- Poetry/pip-tools instead of uv: slower, weaker workspace support.
- Nx instead of Turbo: heavier; not needed.
- Separate Python task runner (Makefile/nox): two orchestrators; Windows friction.

## Consequences

- Contributors need Node ≥ 24 (Corepack) and uv on `PATH`. Documented in `docs/DEVELOPMENT.md`.
- Bleeding-edge majors (Next 16, Python 3.14) may have ecosystem gaps; re-evaluate if a required
  library lacks 3.14 wheels.
- Turbo strict env mode: Python tasks need `UV_*`, `APPDATA`, `LOCALAPPDATA`, etc. passed
  through (`globalPassThroughEnv`).

## Migration / rollback

No data. Reverting the commit removes the skeleton.

## Security / privacy

No secrets introduced. Lockfiles pin transitive versions. Web sets baseline security headers
and disables `X-Powered-By`. Next.js anonymous telemetry is on by default — disable locally with
`pnpm --filter @enduranceos/web exec next telemetry disable` and in CI with
`NEXT_TELEMETRY_DISABLED=1` (E0-03).
