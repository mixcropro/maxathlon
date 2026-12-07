# Development Guide

## Prerequisites

- Node.js ≥ 24 with Corepack (provides the pinned pnpm). If `corepack enable` cannot write to
  the Node install directory (e.g. Windows Program Files), run
  `corepack enable --install-directory ~/bin` and put `~/bin` on `PATH`.
- [uv](https://docs.astral.sh/uv/) ≥ 0.13 on `PATH` (`pipx install uv` or `pip install --user uv`).
- Python 3.14 (uv can install it: `uv python install 3.14`).
- Docker is **not** required yet; local infrastructure arrives in E0-02.

## Bootstrap (fresh clone)

```bash
pnpm run bootstrap # pnpm install --frozen-lockfile && uv sync --all-packages --locked
```

## Verification commands

| Command | Delegates to |
|---|---|
| `pnpm format:check` | Prettier `--check` + `ruff format --check` |
| `pnpm lint` | ESLint (web, contracts) + `ruff check` (Python packages) via Turbo |
| `pnpm typecheck` | `next typegen && tsc` (web), `tsc` (contracts), `mypy --strict` (Python) |
| `pnpm test` | Vitest (web, contracts) + Pytest excluding `integration` marker |
| `pnpm test:integration` | Packages' `test:integration` scripts. **None exist yet**; Turbo reports "No tasks were executed". Added with PostgreSQL in E0-05. |
| `pnpm build` | `next build` + `uv build --wheel` per Python package |
| `pnpm format` | Apply Prettier + Ruff formatting |

## Run locally

```bash
pnpm --filter @enduranceos/web dev      # http://localhost:3000
pnpm --filter @enduranceos/api dev      # http://127.0.0.1:8000/api/v1/health
uv run enduranceos-worker --once        # worker smoke check
```

## Layout

```text
apps/web            Next.js PWA (no athlete features yet)
apps/api            FastAPI composition root (enduranceos_api)
apps/worker         Worker entry point (enduranceos_worker)
services/coaching   Importable core: enduranceos.{domain,application,infrastructure}
packages/contracts  Validators for authoritative /schemas JSON Schemas
schemas/, examples/ Authoritative contracts and synthetic examples (spec pack)
docs/adr/           Architecture decision records
docs/SPEC_CONFLICTS.md  Conflict log and pending owner decisions
```

See `docs/adr/0001-monorepo-toolchain.md` for version and tool choices.
