# Maxathlon: your triathlon, strength, recovery & nutrition coach

A complete coaching team in one app: endurance coach, strength coach, nutrition coach,
recovery and race-preparation advisor. It plans your training, syncs your Garmin data
automatically, checks your readiness every day, adapts sessions when life happens, and
explains every decision.

**Works without AI.** All coaching (plans, readiness, adaptations, strength progression,
nutrition, race prep, knowledge library) is deterministic, evidence-informed code.
**Optional AI coach:** each user can connect *any* provider with their own key (Google
Gemini, OpenAI, Anthropic Claude, OpenRouter, Groq, Mistral, DeepSeek, or any
OpenAI-compatible endpoint), or choose "No AI".

> Training guidance, not medical advice. Red-flag symptoms always stop training advice and
> point to professional help.

## What it does

| Area | What you get |
|---|---|
| **Today** | Readiness (🟢 good / 🟡 easier / 🔴 stop / ⚪ unknown) from your own HRV, resting HR, sleep and a 15-second check-in, with reasons; today's sessions and a coach note |
| **Plan** | After onboarding, choose: the coach's full plan, a suggested alternative (endurance focus, strength/hybrid focus, time-crunched; each previewed), or build your own. Periodised (base → build → race-specific → taper) from *your current* training, time windows, pool/gym access and equipment; recovery weeks; volume is held, not increased, after a tough week. Add, move or remove any session; the coach re-checks the week every time |
| **Calendar** | Month view (phase + target hours per week, every session with status icons), week view (with the coach's check of the week), day view (sessions, what Garmin recorded, readiness, nutrition, add a session) |
| **Done = recognised** | Each Garmin activity is matched to the planned session (same day, same sport, closest duration), marked done/partial and analysed: "Planned 60 min endurance ride; did 62 min, IF 0.68 (expected 0.55-0.78): done as planned". Extra activities show as extra and still count. Wrong match? Unlink/relink in one tap. The coach (AI or not) reads all of this |
| **Workouts** | 24 structured swim/bike/run workouts with targets in watts / pace / heart rate / RPE (automatic fallback when you have no FTP, CSS or threshold yet) and fuelling notes |
| **Strength** | ~50-exercise catalog, your sessions split into lower-heavy / upper-heavy / moderate days, double progression with suggested loads, deloads, equipment and pain-aware substitutions; never heavy legs the day before key runs; maintenance near races |
| **Adjust** | Less time, tired, poor sleep, soreness, pain, illness, missed, pool/gym/bike unavailable, bad weather, travel: the session keeps its purpose; missed sessions are never crammed in; you confirm every change; history is kept |
| **Nutrition** | Daily carbohydrate/protein by training load, before/during/after fuelling, sweat-rate calculator, gut training, race fuelling, medical/REDs safeguards |
| **Race** | Season with A/B/C races (B: mini-taper; C: hard session) shaping the days around them; pacing ranges from your FTP/CSS/race results, race fuelling timeline, countdown, checklists, contingencies |
| **Return to training** | Graded return after illness or injury, offered after a safety stop; advances only when your check-ins are symptom-free, steps back otherwise |
| **Profile from your data** | Fill in and keep up to date from Garmin, Intervals.icu and your training history (FTP from your best rides, threshold HR, threshold pace, weight, training days, current volume); review each change or let benchmarks update automatically. Every profile field is optional and editable any time |
| **Progress** | Weekly volume by sport, fitness/fatigue/form, benchmarks, run paces, running efficiency, weekly review, "how you respond to training" observations |
| **Knowledge** | 38 articles across training, swimming, cycling, running, strength, recovery, nutrition, race, injury and equipment, with references |
| **Account & privacy** | Email verification, password reset by email, login with lockout after repeated failures, consent and 18+ at sign-up, change password, sign out on all devices, download all your data (JSON), permanently delete your account; API keys encrypted and never shown again |
| **Optional manual data** | Upload a FIT/GPX/TCX file or past strength history if something wasn't recorded on Garmin |

## Garmin: automatic sync

Uses Garmin's **official Personal API** (your own data; no password sharing, no scraping):

1. In Garmin Connect (web) open the **Personal API Key** page → **Create Key** → accept terms →
   choose an expiry → copy the key (shown once).
2. In the app: **Settings → Garmin personal API key** → paste → Save.
3. Sync runs automatically (see below) and whenever you open the app. The first sync backfills
   60 days so your HRV/resting-HR baselines work immediately.

Synced: activities (power, NP, HR, speed, distance, elevation), overnight HRV, resting HR,
sleep, Body Battery and stress. Personal API access covers *your own* account; letting other
athletes connect their Garmin requires Garmin's Business program.

## Deploy to Vercel (≈15 minutes, free tier works)

1. Push this repository to GitHub.
2. In Vercel: **Add New → Project → import the repo** (framework: auto-detects FastAPI).
3. **Storage → Create → Neon Postgres** (Vercel Marketplace) and connect it to the project:
   this sets `DATABASE_URL` automatically.
4. **Settings → Environment Variables**:
   - `APP_ENV` = `production`
   - `APP_SECRET_KEY` = 40+ random characters (e.g. `python -c "import secrets;print(secrets.token_urlsafe(40))"`)
   - `CRON_SECRET` = another random string
   - `INVITE_CODE` = optional; set it to keep registration private
   - `PUBLIC_BASE_URL` = your app URL (used in email links)
   - Database migrations: run `uv run alembic upgrade head` against production Postgres before opening registration to the public (baseline: `migrations/versions/0001_initial_initial_schema.py`)
   - Email for verification/password reset: `EMAIL_BACKEND=smtp` with `SMTP_HOST`, `SMTP_USER`,
     `SMTP_PASSWORD`, `EMAIL_FROM` (e.g. Gmail with an app password), or `EMAIL_BACKEND=resend`
     with `RESEND_API_KEY`
5. **Deploy**, open the URL, create your account, fill in the profile → your plan is generated.
6. Frequent sync (free): in GitHub **Settings → Secrets → Actions** add `APP_URL`
   (your Vercel URL) and `CRON_SECRET`. The included workflow `.github/workflows/sync.yml`
   triggers a sync every hour. (Vercel's own cron in `vercel.json` also runs daily.)
7. On your phone, open the URL and "Add to Home Screen". It works like an app.

## Run locally

```bash
uv sync
uv run uvicorn app:app --reload     # http://127.0.0.1:8000
```

No database setup needed locally (SQLite file). Emails (verification, reset) are printed in
the terminal in development. Checks:

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy maxathlon app.py && uv run pytest
```

Reviews: `docs/COACHING_TEAM_REVIEW.md` (what each coaching specialist needs and what's built)
and `docs/SECURITY_REVIEW.md`.

## Code map (one Python package)

```text
app.py                      Vercel/uvicorn entrypoint
maxathlon/
  domain/                   the coaching engine: pure, no I/O (readiness, plans, strength,
                            nutrition, race, load metrics, adaptations, recommendations)
  content/                  exercise catalog, strength templates, workout library, knowledge
  integrations/             Garmin Personal API, Intervals.icu, FIT/GPX/TCX, spreadsheets
  services/                 use cases connecting database + engine for the logged-in user
  ai/                       provider adapters (BYO key), coach tools, prompt modules
  web/                      FastAPI routes, templates, static files (PWA)
  db.py, security.py        database models; passwords, sessions, key encryption
tests/                      engine, integrations and end-to-end app checks
docs/                       original specification, evidence ledger, decisions (ADRs)
```

Rules that keep it safe and maintainable: the engine never imports web/db/AI code; every
change is a validated recommendation you confirm; AI can only read data and propose; API
keys are encrypted and never shown again; every athlete only sees their own data.
