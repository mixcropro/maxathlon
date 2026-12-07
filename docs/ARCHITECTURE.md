# System Architecture

## 1. Architectural principles

1. **Deterministic core, optional intelligence.** Calculations and policy are code; the LLM explains and proposes.
2. **One multi-tenant platform.** Personal and public profiles are configuration, not forks.
3. **Hexagonal boundaries.** Domain code depends on ports, not Garmin, Supabase, Anthropic, Redis, or S3 SDKs.
4. **Event-driven where useful, not event-sourced everywhere.** PostgreSQL is the source of truth; durable events coordinate asynchronous work.
5. **Version everything that changes meaning.** Rules, formulas, knowledge, plans, workouts, recommendations, prompts, and models.
6. **Fail closed for authorization and mutation; fail gracefully for coaching.** Unknown data yields conservative/unknown output, not fabricated certainty.
7. **Observable and replayable.** Imports, calculations, and recommendations can be traced by correlation ID and recomputed from source records.

## 2. Context diagram

```text
Athlete/Coach
    |
    v
Next.js PWA ---- OIDC/Auth provider
    |
    v
FastAPI application API
    |-- Identity & access
    |-- Athlete/profile/consent
    |-- Calendar/plan/workout
    |-- Coaching/recommendation
    |-- Knowledge/guided flows
    |-- Integration control
    |-- AI orchestration facade
    |
    +--> PostgreSQL (source of truth + RLS)
    +--> S3-compatible private object store
    +--> Redis/queue --> Workers/scheduler
                         |-- import/normalize/dedupe
                         |-- metrics/readiness
                         |-- plan generation/review
                         |-- notifications
                         |-- data export/deletion
    +--> Integration adapters
         |-- FIT/TCX/GPX parser
         |-- Garmin Personal (owner only)
         |-- Garmin Business
         |-- Intervals.icu
         |-- email/push
         `-- LLM providers (BYOK/hosted)
```

## 3. Monorepo target

```text
/
├── AGENTS.md
├── README.md
├── apps/
│   ├── web/                    # Next.js PWA
│   ├── api/                    # FastAPI composition root/routes
│   └── worker/                 # queue consumers/scheduler
├── packages/
│   ├── ui/                     # shared design system
│   ├── contracts/              # generated TS clients/JSON schemas
│   └── config/                 # lint/ts/build config
├── services/
│   └── coaching/
│       └── src/enduranceos/
│           ├── domain/         # pure entities/value objects/rules
│           ├── application/    # use cases/ports
│           ├── infrastructure/ # DB/provider adapters
│           └── tests/
├── content/
│   ├── knowledge/              # reviewed Markdown + front matter
│   ├── workouts/               # versioned YAML/JSON templates
│   ├── exercises/              # exercise catalog/substitutions
│   ├── rules/                  # declarative rule definitions
│   └── references/             # bibliography/licensing metadata
├── prompts/                    # runtime prompt modules
├── schemas/                    # recommendation/workout/event schemas
├── infra/
│   ├── compose/
│   ├── terraform/              # later
│   └── monitoring/
├── migrations/
├── docs/
└── .github/workflows/
```

The Python service is importable by the API and worker. Do not build an internal HTTP call for logic that can be called in-process until independent scaling justifies it.

## 4. Bounded contexts

### Identity and tenancy

Principals, tenants, memberships, roles, permission grants, sessions, invites. It does not own athlete health data.

### Athlete profile and consent

Profile, constraints, equipment, anchors, injury history, preferences, consents, sharing grants.

### Training planning

Goals, races, phases, plan versions, workout instances, structured workout steps, calendar conflicts.

### Activity and wellness

Raw source envelopes, normalized activities, streams/laps, daily wellness, subjective check-ins, provenance, data quality.

### Metrics

Calculation definitions, runs, windows, outputs, eligibility, confidence/freshness. Metrics are immutable by calculation version; latest views point to the active version.

### Coaching

Rule evaluation, readiness, substitutions, weekly review, recommendations, validation, explanations, acceptance/rejection.

### Strength

Exercise catalog, equipment, contraindication tags, strength templates, session prescription, performed sets, progression state.

### Knowledge

Reviewed articles, evidence grade, applicability, limitations, review date, language, content version.

### Integrations

Provider accounts, consent/scopes, cursors, callbacks, idempotency, import/export mappings, dead letters.

### AI orchestration

Provider configuration, prompt assembly, tool authorization, run records, structured outputs, budget enforcement. It stores references/redacted telemetry, not unrestricted hidden reasoning.

## 5. Sync versus async

### Synchronous

- Auth and authorization
- Profile/calendar reads
- Manual check-in and validation
- Preview a substitution or recommendation
- Accept/reject recommendation
- Small deterministic calculations required for a page

### Asynchronous

- Provider callbacks and file parsing
- Stream-level metrics
- Plan generation/recalculation
- Weekly reviews
- AI narrative generation
- Notifications
- Exports/deletion
- Bulk backfill and rule-version recomputation

Return `202 Accepted` and a job resource for asynchronous operations. UI subscribes through polling/SSE; WebSocket is unnecessary initially.

## 6. Request and job flow examples

### Imported activity

1. Provider callback is authenticated and persisted as an immutable envelope.
2. Idempotency key prevents duplicate receipt.
3. Worker retrieves payload/file using provider cursor.
4. Adapter maps to canonical units and provenance.
5. Dedupe links or merges matching sources; raw sources remain preserved.
6. Activity transaction commits; `activity.normalized.v1` is emitted via outbox.
7. Metric workers calculate eligible outputs.
8. Completion matcher associates planned workout, with confidence and review option.
9. Post-workout check-in notification is queued.
10. Readiness/weekly state recomputes if relevant.

### AI plan-change request

1. API authenticates user and creates an AI run with subject scope.
2. Orchestrator loads prompt modules and grants specific read tools.
3. Model retrieves facts; untrusted notes are delimited as data.
4. Model returns a `RecommendationDraft` only.
5. Schema parser rejects invalid output.
6. Deterministic validator checks safety, availability, load, equipment, permissions, and stale inputs.
7. Accepted proposal is persisted as `pending_confirmation`; rejection is explained with policy codes.
8. Athlete accepts; application service creates a new plan/workout version transactionally.
9. Audit event records actor, model, evidence references, validator version, and before/after.

## 7. Deployment profiles

### Local/personal

- Docker Compose: web, API, worker, PostgreSQL, Redis, object storage, mail catcher.
- `registration_mode=invite_only`.
- Garmin Personal adapter enabled only for configured owner identity.
- Secrets in local environment or secret manager; not repository.

### Public

- Managed PostgreSQL, Redis, object storage, OIDC, secret manager.
- Separate web/API/worker autoscaling.
- WAF/rate limits, managed email, centralized observability.
- Garmin Business callback endpoints.
- Regional deployment/data-residency decision documented.
- Staging and production accounts separated for every external provider.

## 8. Availability and degradation

| Failure | Required behavior |
|---|---|
| LLM down/quota exceeded | Deterministic product continues; guided flow/template explanation |
| Garmin unavailable | Last sync shown; no “ready” inference from missing data; retry with backoff |
| Queue unavailable | API stores outbox/job request transactionally; user sees pending |
| Object store unavailable | Metadata remains; parsing retries; no partial normalized activity |
| Metric calculation fails | Prior metric remains with version/freshness; error visible internally |
| Notification fails | Coaching state remains valid; delivery retries and preference respected |
| Partial provider payload | Store source, mark quality, calculate only eligible metrics |
| DB read replica stale | Mutations and safety decisions use primary/consistent read |

## 9. Architecture decision records (ADRs)

Create an ADR for changes to:

- runtime/framework/database/queue
- tenancy strategy
- canonical units or metric formulas
- plan versioning semantics
- provider integration flow
- AI tool permissions/model routing
- storage/retention/encryption
- safety rules or confirmation policy

ADR template: context, decision, alternatives, consequences, migration/rollback, security/privacy, date/owner.

## 10. Data and control planes

Keep raw/normalized data processing separate from recommendation control:

- **Data plane:** receives activities/wellness, normalizes, calculates metrics.
- **Control plane:** evaluates rules, creates/validates recommendations, versions plans.
- **Narrative plane:** no-AI templates or LLM explanations over references from the other planes.

Narrative text cannot create new facts. A displayed number is rendered from a metric/workout object, not parsed back from prose.

## 11. Configuration and flags

Typed config validated at startup:

- deployment profile and registration mode
- provider enablement and credentials
- public URL/callback allowlist
- job concurrency and rate limits
- active rule/formula/content versions
- AI modes/models/budgets
- retention periods
- notification windows

No behavior-critical flag is read ad hoc deep in domain code. Inject a typed policy/config object.

## 12. Observability

- Correlation ID from HTTP/callback through outbox and worker.
- Structured events: tenant/athlete identifiers are pseudonymous internal IDs.
- Metrics: import lag, callback failure, queue age, plan generation latency, recommendation rejection reason, AI schema failure, token cost, cross-tenant denial.
- Traces exclude sensitive payloads by default.
- Audit log is not the application log and has separate retention/access.
- Alerts for stalled imports, repeated authorization failures, budget anomaly, deletion/export backlog, backup failure.

## 13. Performance budgets

Initial targets, measured in staging:

- Cached dashboard p95 < 500 ms server time
- Calendar week p95 < 700 ms
- Recommendation preview p95 < 2 s without AI
- Provider callback acknowledge < 2 s; processing async
- Activity normalization median < 30 s after receipt
- AI requests async/streamed; explicit timeout and cancellation

Never trade authorization or validation for latency.

## 14. Build-versus-buy guidance

Buy/managed first for auth, email, object storage, database backups, and monitoring. Build the differentiating domain: coaching engine, workout/strength library, recommendation semantics, explainability, and athlete experience. Keep adapters so a self-hosted profile remains possible.