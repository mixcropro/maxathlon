# GEMINI.md — Maxathlon Workspace Context

This file retains project goals, architecture decisions, conventions, and roadmap priorities across sessions. Binding safety, privacy, and engineering invariants live in `AGENTS.md`.

## 1. Identity & Mission

- **Project name:** **Maxathlon** (originally EnduranceOS; fully renamed to `maxathlon`).
- **Goal:** Evidence-informed triathlon and hybrid strength coaching platform whose core works fully without an LLM, with optional bring-your-own-key (BYOK) AI coaching.
- **Immediate priority:** Fix bugs, improve reliability/UX, and prepare the app for the owner's own daily training—unifying **MyWhoosh** indoor cycling, **Garmin Forerunner 955**, **Garmin Edge 840**, and **Google Sheets** strength/run/swim tracking into one coaching system with real training load and progression—before deploying to **Vercel + Neon Postgres**.

## 2. Authoritative Rules & Spec Decisions

- **Safety, privacy & isolation:** `AGENTS.md` invariants remain strictly binding (hard-stop medical/illness rules, no direct calendar mutation from AI, recommendation validation + confirmation, zero cross-tenant access, no logging secrets/raw health payloads, UTC in storage, IANA time zones for scheduling, SI units internally).
- **Architecture & stack authority (decided):** The live single-app FastAPI + Jinja2 + PWA + SQLAlchemy codebase and `docs/adr/0002-single-app-vercel-garmin-personal-byo-ai.md` supersede the earlier multi-service spec scaffolding (Next.js/Turbo/Redis/Dramatiq/separate worker in older `docs/*` files). Do **not** reintroduce multi-service infrastructure unless explicitly requested.
- **Domain purity:** Keep `maxathlon/domain/` free of web, DB, AI, network, and I/O imports. Enforced by `tests/test_architecture.py`.
- **Scope:** All areas of the codebase are open for improvement. Deliver one small, focused vertical slice at a time.

## 3. Tech Stack & Conventions

- **Runtime & tooling:** Python 3.12+, `uv`, Ruff, Mypy (`strict = true`), Pytest + Hypothesis.
- **Web / UI:** FastAPI + server-rendered Jinja2 templates + lightweight PWA (`static/manifest.json`, `static/sw.js`). No JS build step.
  - Strict CSP enforces `script-src 'self'` — **never** add inline `<script>`, inline styles, or inline `on*=` event handlers to templates.
- **Database:** SQLAlchemy 2.0 (SQLite locally, Neon Postgres in production via `DATABASE_URL`).
  - Uses Alembic (`alembic.ini`, `migrations/versions/0001_initial_initial_schema.py`; run `uv run alembic upgrade head` for Postgres upgrades) alongside `Base.metadata.create_all()` + Postgres-safe `_ensure_additive_columns()` for seamless local dev. Any additive DDL must be **PostgreSQL-compatible** (e.g., `TIMESTAMP WITH TIME ZONE`, not `DATETIME`).
- **Integrations:**
  - **Garmin Connect Personal API:** Official personal key → cached JWT bearer token (`garmin_token_encrypted`).
  - **Intervals.icu:** API key personal mode (activities, wellness, and nutrition macros).
  - **Manual inputs:** FIT/GPX/TCX uploads and CSV strength sheet imports.
  - **Zero blob storage:** FIT/GPX/TCX files are parsed strictly in memory and immediately discarded; never store raw activity files on disk or object storage.
- **Future product & monetization direction:** Keep the design extensible beyond triathletes to active runners, cyclists, and gym-goers. Planned model: **Free core** → **Pro "Smart Coach" subscription** (automated coaching/AI convenience) → **TrainingPeaks-style Coach/Team tier** (human coach reviews athlete data and sends structured workouts/proposals through the existing `WorkoutVersion` + `Recommendation` workflow).
- **AI Coach:** Optional BYOK via OpenAI-compatible and Anthropic Messages adapters (`ai/providers.py`). Model defaults are only fallback suggestions used in Settings → AI Coach when a user leaves the model field blank; never hard-code a required model or assume AI is enabled.
- **Local OS:** Windows PowerShell 5.1. Do not use `&&` or `||` chaining in shell commands; use `;` and check exit status.
- **Tests:** Running the full `pytest` suite after changes is fast and uses minimal tokens, so always run it; keep newly written tests compact and high-signal.

## 4. Verification Commands

Before declaring any code change complete, run:

```powershell
uv run ruff check .
uv run ruff format --check .
uv run mypy maxathlon app.py
uv run pytest
```

If `uv` is unavailable in the environment, report that explicitly and never claim checks ran.

## 5. Planned Roadmap Order

1. **Task 1 — Core Bugfixes & Quick Wins (Done)**
   - Propagated `injury_history_areas` in `to_athlete()`.
   - Removed inline `<script>` in `coach.html` (CSP fix) and persisted AI error/fallback replies as `ChatMessage` rows.
   - Fixed Postgres-incompatible `DATETIME` DDL in `_ensure_additive_columns()`.
   - Fixed `messages_today()` to use the athlete's IANA time zone (and aligned `data.py` lookbacks with athlete-local date).
   - Reused cached `garmin_token_encrypted` in `profile_sources`.
   - Caught invalid form/query values (`ValueError`) gracefully instead of returning HTTP 500s.
2. **Task 2 — Full Rename to Maxathlon (Done)**
   - Dedicated rename slice: Python package `enduranceos` → `maxathlon`, cookies (`maxathlon_session`, `maxathlon_flash`), export filename (`maxathlon-export.json`), default SQLite filename (`maxathlon.db`), `.env.example`, `README.md`, `AGENTS.md`, `pyproject.toml`, schemas, research tools, CI, and tests.
3. **Task 3 — Personal Training Workflow & Performance Polish (Done)**
   - Hardened email error handling (`EmailError` / `EmailDeliveryError`) and cleaned inline comments in `.env.example`.
   - Kept FIT downloads out of `GET /` sync (`include_files=True` only on `/api/cron/sync` and explicit refresh).
   - Batch-loaded `WorkoutVersion` rows (`current_contents()`) and removed duplicate/looped PMC calculations in `today_view()`, `calendar._days()`, `insights.py`, and `plan.py`.
   - Fixed indoor dual-recording deduplication (`MyWhoosh` + `Edge 840` / `Forerunner 955`) when virtual distances differ or one is zero.
   - Stabilized the 2 weekday-sensitive tests by freezing Monday as `now_local_date`.
   - Combined with `origin/main` features: Excel-style Week Sheet builder (`/calendar?view=sheet`), repeat/deload week, manual daily kcal/macro entry on `/nutrition` (with Garmin kcal & Intervals.icu merging), Garmin kcal/load/TE & 30-day re-sync, planned MyWhoosh/Intervals.icu workouts, Gemini `thought_signature` & thinking level setting, and compact gym logger.
4. **Task 4 — Vercel + Neon Postgres Launch Prep**
   - Add Alembic migrations, verify production env & email backend, and configure hourly GitHub Actions sync.
