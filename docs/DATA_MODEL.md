# Data Model, Provenance, and Tenancy

## 1. Conventions

- PostgreSQL UUID primary keys; UUIDv7 if supported for locality.
- `created_at`, `updated_at` as UTC `timestamptz`.
- Athlete-local dates are stored separately where day semantics matter.
- Canonical units: m, s, kg, W, bpm, kJ, °C; original value/unit preserved in provenance.
- Soft delete only where required for workflows; privacy deletion is a separate erasure/anonymization process.
- Health/workout tables include `athlete_id`; collaborative resources also include `tenant_id`.
- Every externally sourced record has `source_provider`, `source_account_id`, `external_id`, `source_observed_at`, `received_at`, `raw_object_ref`, and `data_quality` when applicable.
- Material domain records have `version`, `status`, and `supersedes_id` or an immutable history table.

## 2. Identity and tenancy

### `principals`

`id`, auth-provider subject, email hash/normalized email, verification state, status, locale, last login. Avoid duplicating provider password data.

### `tenants`

Personal workspace or future coaching organization: `id`, name, deployment profile, owner principal, status.

### `memberships`

`tenant_id`, `principal_id`, role, state, invited_by, accepted_at. Unique tenant/principal.

### `athletes`

`id`, `tenant_id`, `principal_id`, display name, timezone, units, birth year/date according to minimization policy, status. One principal may own one or more profiles only if product deliberately supports dependents later.

### `permission_grants`

Grantor athlete, grantee principal, scope, expires_at, revoked_at. Scopes are explicit: `profile:read`, `calendar:read`, `plan:comment`, `plan:propose`; no wildcard in the UI.

### `invites`

Hashed single-use token, tenant, email, role, expiry, accepted/revoked state, attempt counters.

## 3. Consent and privacy

### `consent_definitions`

Versioned purpose, legal-basis metadata, required/optional, data categories, processors, notice URL.

### `consent_records`

Athlete/principal, definition/version, granted/withdrawn, timestamp, locale, notice hash, capture source. Append-only.

Separate records for core coaching, Garmin/Intervals processing, optional analytics, AI processing, hosted AI, menstrual-cycle data, marketing, and research.

### `data_subject_requests`

Export/delete/correct/restrict/withdraw request, identity verification, state, deadlines, completion evidence, failure reason.

### `retention_policies`

Data class, trigger, duration, action, policy version. Jobs use this table, not hard-coded dates.

## 4. Athlete profile

### `athlete_profiles`

Versioned demographic/minimal body data, experience and goals. Do not overwrite historical versions used to create a plan.

### `availability_windows`

Athlete, weekday/date, start/end local time, max duration, location, recurring/exception, priority.

### `constraints`

Type (`work`, `travel`, `pain`, `medical`, `preference`, `access`), severity, starts/ends, affected sport/movement, notes classification, source.

### `equipment_items`

Category, make/model optional, capabilities/tags, purchase/use dates, maintenance interval, current mileage/time, retired state. Examples: treadmill, smart trainer, barbell, rack, dumbbells, cable, pool access, running shoes.

### `physiological_anchors`

Type (`ftp`, `bike_lthr`, `run_lthr`, `max_hr`, `threshold_pace`, `css`, `vdot_estimate`, `1rm`, `training_max`), value/unit, discipline/exercise, method, measured_at, confidence, expires/retest date, source. Never store multiple meanings in one untyped JSON blob.

### `health_flags`

Current/history condition category, affected area, severity, professional restrictions, start/end, visibility, athlete-reported. Sensitive free text is minimized and separately access-controlled.

## 5. Goals and races

### `goals`

Type, target, target date, priority, status, success definition.

### `races`

Name, date/time/timezone, distance/category, A/B/C priority, location, course refs, target ranges, registration state.

### `course_files`

Private object reference, format, checksum, parsed distance/elevation, validation state.

## 6. Plans and workouts

### `training_plans`

Logical plan identity: athlete, start/end, goal/race, status.

### `plan_versions`

Immutable version number, generated_by (`engine`, `human`, `ai_proposal_applied`), engine/rule/content versions, inputs snapshot ref, reason codes, created_by, approved_at. One active version per plan.

### `workout_templates`

Stable template key, semantic version, sport, purpose, level range, duration scaling bounds, equipment tags, contraindication tags, step definition, target fallback order, evidence refs, review state.

### `workout_instances`

Logical calendar item: athlete, plan, local date/time, sport, status. Links current approved version and original version.

### `workout_versions`

Immutable prescribed details: purpose, duration/distance/load estimates, template version, steps JSON validated by schema, fueling note, placement constraints, reason codes, supersedes. Never mutate steps in place.

### `workout_links`

Relationships: brick pair, same-day hard/strength pairing, prerequisite test, replacement-of, rescheduled-from.

### `workout_completion_matches`

Planned workout, normalized activity, algorithm version, confidence, features, confirmed_by athlete.

## 7. Strength-specific

### `exercises`

Stable key, name, movement patterns, primary/secondary muscles, modality, equipment, unilateral/bilateral, skill level, impact/eccentric/systemic demand, contraindication/caution tags, coaching cues, media refs, version/review state.

### `exercise_substitutions`

From/to exercise, preserved pattern/goal, required equipment, limitation tags, score/rationale, review version. A graph may have multiple valid replacements; no single universal substitute.

### `strength_templates`

Goal/phase/experience, exercises/slots, set-rep/rest/RIR ranges, weekly frequency, duration bounds, progression scheme, endurance placement constraints.

### `strength_prescriptions`

Contained in a workout version or normalized table: exercise/slot, order, warm-up sets, work sets, reps/time, load basis (`absolute`, `%1RM`, `%training_max`, `RPE`, `RIR`, `bodyweight`), rest, tempo/cues, substitutions.

### `performed_sets`

Activity/session, exercise, set index, load, reps/time, RPE/RIR, pain, technique flag, source/manual. Corrections are versioned.

### `strength_progression_states`

Athlete/exercise or movement pattern, active progression, recent successful exposures, training max/e1RM if appropriate, deload state, next recommendation, algorithm version.

## 8. Raw and normalized activity

### `provider_accounts`

Athlete, provider, external subject, encrypted token reference, scopes, status, last sync, cursor, consent version. Token material is in a secret vault, not this table.

### `provider_events`

Immutable callback/poll envelope metadata, provider event ID/idempotency key, signature status, received time, processing state, raw object reference, attempts.

### `raw_objects`

Object path, checksum, media type, encrypted/key version, size, provider, retention class, malware/parse state.

### `activities`

Canonical logical activity: athlete, sport/subsport, start/end, elapsed/moving time, distance, elevation, energy, summary HR/power/pace/cadence, source priority, quality, deleted state.

### `activity_sources`

Many sources per activity: provider/external ID, checksum, raw ref, observed fields, import method. Unique provider/account/external ID.

### `activity_laps` and `activity_stream_chunks`

Laps in relational rows; high-frequency streams compressed/chunked in object/columnar storage with index metadata. Do not put huge sample arrays in a normal JSON column.

### `daily_wellness`

Athlete-local date, sleep duration/stages if available, RHR, HRV and device statistic type, stress/body battery, weight, steps, source, quality. Multiple sources may coexist; a resolver selects canonical values with provenance.

### `subjective_checkins`

Date/time, sleep quality, fatigue, motivation, stress, soreness locations/scores, illness symptoms, time available, gut comfort, comments classification. The safety engine consumes structured fields; free text cannot directly trigger a mutation without extraction/confirmation.

## 9. Metrics

### `metric_definitions`

Stable key, semantic meaning, formula/version, units, eligibility rules, expected inputs, limitations, review state.

### `metric_runs`

Calculation version, athlete, input range, source hashes, started/completed, status/error code.

### `metric_values`

Metric key/version, athlete, optional activity/workout, window start/end, numeric/text value, unit, confidence/quality, provenance refs, calculated_at. Unique by subject/window/version.

Examples: sport-specific daily load, 7/28/42-day sums, CTL/ATL/TSB, compliance, eligible-session decoupling, efficiency factor, intensity distribution, sleep/HRV baseline deviations.

## 10. Rules, readiness, recommendations

### `rule_definitions`

Stable key/version, category, priority, declarative conditions/actions, hard-stop flag, explanation template key, evidence/review metadata.

### `rule_evaluations`

Athlete/time context, rule/version, input references, result, reason code, severity, trace JSON (non-sensitive structured values), engine version.

### `readiness_assessments`

Athlete/local date/time, state (`green`, `caution`, `stop`, `unknown`), contributing evaluations, data coverage, freshness, engine version. Avoid a false-precision 0–100 score in MVP.

### `recommendations`

ID, athlete, type, status (`draft`, `policy_rejected`, `pending_confirmation`, `accepted`, `rejected`, `expired`, `applied`, `failed`), priority, reason codes, evidence refs, uncertainty, requires confirmation, source (`engine`, `human`, `ai`), source run/model, validator version, expires_at.

### `recommendation_changes`

Typed JSON Patch-like operations restricted to allowed domain fields, with before/after hashes and schema version.

### `recommendation_decisions`

Actor, decision, timestamp, optional reason, UI/source.

### `audit_events`

Actor type/id, action, subject type/id, tenant/athlete, before/after refs, reason/correlation, IP/device metadata according to policy. Append-only/tamper-evident controls.

## 11. AI and knowledge

### `knowledge_articles`

Slug/version, title, domain, audience/level, body object/ref, claims/references, limitations, reviewer, reviewed_at, next_review, status. Only approved versions enter retrieval.

### `ai_provider_configs`

Athlete or platform scope, provider/model preference, encrypted secret reference, budget, status, last validation. Never store plaintext keys.

### `ai_runs`

Athlete, principal, task type, model, prompt bundle version, tool grants, input reference IDs (not full sensitive prompt), token/cost metrics, status, output schema version, recommendation ID, policy result. Do not store hidden chain-of-thought.

### `coaching_memories`

Structured claim, category, evidence refs, confidence, first/last observed, expiry/review, athlete confirmation, status. Example: “GI discomfort reported in 3 sessions above 80 g/h” is evidence-linked; “cannot tolerate carbs” is too absolute.

## 12. Notifications and jobs

`notification_preferences`, `notification_events`, `deliveries`, `jobs`, `job_attempts`, `outbox_events`, `dead_letters`. Every job has owner scope, idempotency key, type/version, payload reference, attempts, next retry, and terminal state.

## 13. Key constraints and indexes

- Unique provider account/external ID for source records.
- Partial unique active plan version and active workout version.
- Unique idempotency keys per provider/job/action.
- Composite indexes begin with tenant/athlete for common queries.
- Exclusion/validation for impossible time ranges.
- Check constraints for nonnegative duration/distance/load and bounded RPE/RIR/pain values.
- Foreign keys never cross tenant without an explicit grant table.
- RLS policies derive principal from trusted session context.

## 14. Provenance object

Every displayed fact can resolve to:

```json
{
  "kind": "calculated",
  "value": 42.7,
  "unit": "TSS-like points",
  "source_refs": ["activity:uuid"],
  "definition": "bike_load_v2",
  "calculated_at": "...",
  "quality": "complete",
  "limitations": ["estimated FTP anchor is 80 days old"]
}
```

Kinds: `measured`, `provider_summary`, `calculated`, `athlete_reported`, `estimated`, `interpreted`. UI styling must not present all kinds as equivalent certainty.

## 15. Deletion/export

- Export joins normalized data, versions, recommendations, consents, and source metadata into machine-readable archives; raw provider files are included when rights/terms allow.
- Deletion revokes providers and AI keys first, blocks new jobs, deletes private objects, erases or anonymizes rows according to legal retention, then produces completion evidence.
- Aggregate product analytics must be irreversibly anonymized before source deletion if retained.
- Backups follow documented expiry; deletion notice explains backup latency.

## 16. Seed data

Use synthetic personas spanning beginner/advanced, no sensors, missing data, disabilities/constraints, pool/gym unavailability, travel, inconsistent sleep, pain red flags, duplicated imports, and strength-only weeks. Never copy a real athlete export into Git.