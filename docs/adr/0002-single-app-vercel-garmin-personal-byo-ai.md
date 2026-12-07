# ADR-0002: Single Python app on Vercel; official Garmin Personal API; any AI provider

- **Status:** Accepted (supersedes the stack/layout parts of ADR-0001)
- **Date:** 2026-12-07
- **Owner:** Product owner request: "runs without my PC", "readable and maintainable",
  "any AI provider or none", "automatic Garmin sync"

## Context

The original spec targeted a large multi-service platform (Next.js + FastAPI + worker, Redis,
object storage, Docker). The owner needs an always-on personal coach deployable to Vercel,
easy to read and maintain, with automatic Garmin sync and optional bring-your-own-key AI.

## Decisions

1. **One Python package, one deployable.** FastAPI serves server-rendered pages (Jinja2,
   no JS build) and the API. Vercel deploys it zero-config (`app.py` exposes `app`).
   The Next.js/TypeScript/pnpm/Turbo/worker scaffolding was removed.
2. **Engine stays pure** (`enduranceos/domain`), enforced by `tests/test_architecture.py`.
3. **Database:** SQLAlchemy models, SQLite locally, Neon Postgres on Vercel (`DATABASE_URL`).
   Tables are created on start-up; Alembic migrations can be added when the schema stabilises.
4. **Garmin:** the official Garmin Connect **Personal API** (personal API key → bearer token;
   endpoints from Garmin's published OpenAPI 1.0.0). The unofficial route (garth/garminconnect)
   is deprecated and broken for new logins, so it is not used. Multi-user Garmin access needs
   Garmin's Business program (OAuth); the integration layer allows adding it later.
5. **Scheduling:** Vercel Cron (daily on Hobby), a free hourly GitHub Actions trigger, and
   sync-on-open (if last sync > 30 min). All call the same protected sync code.
6. **AI:** two adapters cover all providers: OpenAI-compatible (Gemini via Google's
   OpenAI-compatible endpoint, OpenAI, OpenRouter, Groq, Mistral, DeepSeek, custom https URL)
   and Anthropic Messages. Per-user encrypted keys, daily message budget, read-only tools,
   proposals only (validated + confirmed). "No AI" mode uses the guided coach.
7. **Strength split:** a hybrid athlete's three full-body sessions become lower-heavy,
   upper-heavy and moderate days so heavy leg work can be placed away from key runs.

## Consequences

- Much smaller surface; a single developer can maintain it.
- Background work is request-driven (cron/sync endpoints) rather than a queue; acceptable at
  personal/small-group scale. A queue can be reintroduced behind the services layer if needed.
- Multi-user Garmin sync requires Business-program access before inviting other athletes to
  connect Garmin (they can still use the app, Intervals.icu, files and spreadsheets).

## Security / privacy

Passwords: scrypt. Sessions: HMAC-signed HttpOnly cookies. Secrets: Fernet-encrypted with a
key derived from `APP_SECRET_KEY`; never returned to the browser. Cross-site form posts are
blocked by an Origin check. Every query is scoped to the logged-in user (end-to-end test).
Untrusted text (activity names, notes) is never treated as instructions by the AI coach.
