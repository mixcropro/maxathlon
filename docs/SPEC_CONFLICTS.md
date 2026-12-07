# Specification Conflicts and Open Decisions

Per AGENTS.md: safety/privacy > machine schema > data model > API contract > product prose.
Each item lists the conflict, its implication, and the **proposed** resolution. Items marked
_Needs owner decision_ must be confirmed before the affected epic is implemented.

| # | Conflict | Implication | Proposed resolution | Blocks | Status |
|---|---|---|---|---|---|
| C1 | Kickoff brief: readiness `GREEN/YELLOW/RED`. Docs/data model: `green/caution/stop/unknown`. | Without `unknown`, missing data must map to a colour, violating "missing never becomes green". | Canonical states are the data-model four. UI may render caution amber and stop red, always with a text label; `unknown` is grey with a list of missing signals. | Epic 4 readiness | Proposed |
| C2 | STRENGTH_ENGINE §17 example uses `repRange`, `targetRIR`, `restSeconds`, `allowedSubstitutionGroup`, `estimatedMinutes`; `workout.schema.json` uses `repMin/repMax`, `targetRIRMin/Max`, `restSecondsMin/Max`, `substitutionGroup`. | Two incompatible shapes. | Machine schema wins. Fix the prose example when Epic 3 starts. | Epic 3 | Proposed |
| C3 | Brief §9 and DATA_MODEL `strength_prescriptions` require load basis (absolute/%1RM/%TM/RPE/RIR/bodyweight), weight, tempo, notes; `strengthExercise` in the schema has none of these, and `warmupSets` is untyped `object`. | Schema cannot carry a complete gym prescription. | Additive schema **1.1**: `loadBasis` enum, optional `load` (kg, SI), `tempo`, `cueKeys`, typed `warmupSets`. Contract tests updated; 1.0 documents stay valid. | Epic 3 | _Needs owner decision_ |
| C4 | Schema target type `power_percent_ftp` but the example uses `min: 0.6, max: 0.7, unit: "fraction"`. | "percent" vs fraction is a 100× ambiguity in intensity targets, which is a safety risk. | Canonical is a dimensionless fraction of the anchor. Schema 1.1 requires `unit: "fraction"` for `*_percent_*` types, with a range ≤ 2.0; later rename via a versioned schema. | Epic 2 templates | _Needs owner decision_ |
| C5 | `recommendation.schema.json` requires `athleteId` in the body; AGENTS.md forbids treating a body `athlete_id` as authorization. | Possible IDOR if code trusts the field. | The field is a *claim*, never authority. Validator step 2 compares it with the server-derived subject and rejects any mismatch (`AUTHZ_SUBJECT_MISMATCH`). Covered by cross-tenant tests in Epic 2/8. | Epic 2 | Proposed |
| C6 | Brief §17: every significant change requests confirmation. AGENTS.md: a change that only reduces or cancels unsafe load may skip confirmation under an explicit user preference. | Policy ambiguity. | Default: always confirm. Opt-in preference allows auto-apply **only** for load-reducing/cancel changes, still versioned and audited, and reversible by the athlete. Adding load always requires confirmation. | Epic 2/4 | Proposed |
| C7 | Brief §4 "age or date of birth"; DATA_MODEL/SECURITY favour minimization (birth year/age bracket). | Over-collection of personal data. | Collect birth year plus an adult-eligibility attestation; full DOB only if a reviewed feature needs it. Minors out of MVP (SOURCES_AND_ASSUMPTIONS). | Epic 1 | Proposed |
| C8 | Example templates are `review.status: draft` with a placeholder reviewer; product rules say only approved content ships. | Draft content could reach athletes. | Template loader rejects `draft` in `public` profile; allows it in dev/personal with a visible "unreviewed" label. | Epic 2 | Proposed |
| C9 | README: "Redis + Dramatiq"; ARCHITECTURE/API: jobs, outbox, leases, and retries modelled in PostgreSQL; queue outages must not lose work. | Two sources of truth for jobs. | PostgreSQL `jobs`/`outbox_events` are authoritative; Redis is an optional dispatch accelerator behind a port. ADR at E0-05. | E0-05 | _Needs owner decision_ |
| C10 | TSB convention is left open ("previous-day chronic minus acute" given as an example). | Same-day vs previous-day conventions give different numbers. | Use previous-day CTL − previous-day ATL; formula versioned. ADR when metrics land. | Epic 4 | Proposed |
| C11 | Brief plan goals include single-sport improvement and strength-only development; COACHING_ENGINE archetypes are triathlon-centric. | Scope gap, not a contradiction. | Model goals generically (`goal_type` enum) from Epic 1; single-sport archetypes in Epic 4. | Epic 4 | Noted |
| C12 | Brief §20 (testing requirements) is truncated after "Integration tests". | Possible missing requirements. | Apply TEST_STRATEGY.md in full until the remainder is supplied. | — | _Needs owner input_ |

## Gaps found in the original spec (added 2026-12-07)

| # | Gap | Resolution | Status |
|---|---|---|---|
| G1 | Spec assumes EnduranceOS authors the plan; real athletes often follow external plans (gym sheet, MyWhoosh FTP plan, LLM-written run/swim). | **Plan sources**: workouts can be `engine`, `manual`, or `external_import`. The engine acts as arbiter: cross-discipline load, interference, spacing, readiness. It may propose changes to imported sessions via the same Recommendation flow. | Accepted |
| G2 | No spreadsheet/CSV import (strength logs, planned sessions). | CSV import (Google Sheets "Download as CSV"/published CSV URL) with a declared column mapping; rows validated, provenance `athlete_reported`. | Accepted |
| G3 | Strength treated as support only; no hybrid priority. | Athlete `discipline_priorities` (endurance-first / balanced / strength-first) feeds placement scoring and conflict resolution. | Accepted |
| G4 | Anchors not estimated from data/races. | Anchor estimators (VDOT/threshold pace from race, FTP from 20-min test, CSS from 400/200) produce `estimated` anchors pending athlete confirmation. | Accepted |
| G5 | Garmin value arrives late (Epic 5–6). | Personal fast-track: Intervals.icu (syncs from Garmin) + FIT upload moved earlier. | Accepted |
| G6 | No single-session run spike or evidence ledger. | See `docs/research/EVIDENCE_LEDGER.md` (EV-05 etc.). | Accepted |

## Integration findings (researched 2026-12-07)

| # | Finding | Source | Decision |
|---|---|---|---|
| I1 | Intervals.icu (9 Oct 2026): Garmin's updated terms mean Intervals.icu "will likely have to block access to Garmin data via the API soon"; (14 Oct 2026) Garmin is reopening its Connect Developer Program with "an easier path for individuals". | forum.intervals.icu/t/api-access-to-intervals-icu/609 | Intervals.icu is **not** a guaranteed Garmin data path. Priority: (1) FIT export/upload works today; (2) Intervals.icu adapter for non-Garmin and still-permitted data; (3) re-evaluate the official Garmin individual path when published. Provenance records `upstream_provider`. |
| I2 | Intervals.icu API: Basic auth `API_KEY:<key>` for personal use, OAuth for multi-user; athlete id `0` = self; rate limits (API key 5000/day, 2500/15 min) with `Retry-After` on 429; Cloudflare may block default library user agents. | Same thread; OpenAPI at intervals.icu/api/v1/docs (v3.0.1) | Adapter uses a fixed base URL, explicit user agent, honours `Retry-After`, and never logs the key. |
| I3 | Intervals.icu subjective wellness fields (`sleepQuality`, `fatigue`, `soreness`, `stress`, `mood`, `motivation`) are integers 1–4 (some 0–4). The direction/labels could only be found in a 2020 design post; current semantics are unverified. | OpenAPI schema; forum thread 1504 (2020) | Imported **raw** with `scale_unverified`; not fed into readiness. Readiness uses EnduranceOS check-ins (known direction). Objective fields used: `hrv` (rMSSD, ms → ln), `restingHR`, `sleepSecs`. |
