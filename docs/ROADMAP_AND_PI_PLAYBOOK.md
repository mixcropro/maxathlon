# Roadmap and Pi/Opus 5.5 Execution Playbook

## 1. How to use Pi safely

Pi operates in the current directory and can read/write/edit/run shell commands. Keep the project in Git, inspect diffs, and commit accepted slices. Pi loads `AGENTS.md`; restart or `/reload` after changes. Select Claude Opus 5.5 using `/model`.

Install/auth according to current Pi docs:

```bash
npm install -g --ignore-scripts @earendil-works/pi-coding-agent
cd enduranceos
pi
# /login
# /model -> claude-opus-5-5
```

Recommended interaction pattern:

1. Start one named session per issue: `pi --name "E0-01 bootstrap"`.
2. Reference only needed docs with `@` if context is large.
3. Ask for plan first, then implementation.
4. Require tests and commands.
5. Inspect `git diff`; do not accept unrelated rewrites.
6. Commit after a green, reviewed vertical slice.
7. Use a new/forked session when scope changes.

Never give Pi production secrets, real athlete exports, or unrestricted cloud credentials.

## 2. Branch/PR model

- `main` protected and releasable.
- Short branches: `feat/E2-03-workout-versions`, `fix/...`.
- One issue/vertical slice per PR; migrations in same PR as code.
- Conventional commits optional; PR template requires safety/privacy/testing.
- CODEOWNERS for domain rules, security, migrations, prompts/content.
- Feature flags for incomplete user-facing capabilities.

## 3. Epic order

### Epic 0 — Repository and engineering foundation

**Goal:** reproducible local skeleton with no product behavior.

- E0-01 monorepo: Next.js web, FastAPI coaching package/API, worker, shared schemas
- E0-02 Docker Compose: PostgreSQL, Redis, MinIO, mail catcher
- E0-03 lint/type/test/build scripts and CI
- E0-04 config/secrets validation, structured logging/correlation IDs
- E0-05 migrations, outbox/job primitives, health checks
- E0-06 ADR/CODEOWNERS/PR template/dependency policy

**Exit:** fresh clone bootstrap documented; CI green; no default secrets; restore smoke documented.

### Epic 1 — Identity, tenancy, consent

- OIDC adapter and local dev auth
- tenants/memberships/athletes/invites
- authorization policy and RLS
- profile/availability/equipment/constraints
- versioned consent and privacy settings
- audit events

**Exit:** invite-only flow works; cross-tenant suite proves isolation.

### Epic 2 — Calendar, workout library, versioning

- schema for templates/workout instances/versions
- reviewed synthetic starter templates for swim/bike/run/recovery
- calendar week UI and detail screen
- original/current/completed semantics
- manual status/logging and feedback
- recommendation state machine

**Exit:** user can onboard, generate a basic static week, view, log, and version a change with no AI.

### Epic 3 — Strength first-class

- exercise catalog and substitutions
- equipment filtering
- strength templates and session UI
- set logging and double progression
- placement/interference validator
- strength analytics basics

**Exit:** novice and intermediate golden scenarios pass; gym/home substitution works safely.

### Epic 4 — Deterministic coaching

- unit/anchor service and formulas
- plan archetypes/phases/generator
- data sufficiency and readiness hierarchy
- guided substitutions and no-makeup logic
- weekly review/templates
- nutrition/fueling education calculator boundaries

**Exit:** core coach useful without integrations or AI; golden safety set passes.

### Epic 5 — Activity ingestion

- secure FIT/TCX/GPX upload
- canonical mapping, source provenance, dedupe
- activity/workout matching
- stream/lap summary metrics
- completion and post-workout check-in

**Exit:** duplicate and partial-data scenarios pass; no raw public objects.

### Epic 6 — Integrations

- Intervals.icu OAuth adapter
- Garmin Personal owner-only adapter for Profile A
- Garmin Business adapter after access/contract
- webhooks/cursors/reconciliation
- workout rendering/publishing

**Exit:** sandbox/approved account contract suite; disconnect/revoke verified.

### Epic 7 — Adaptive workflows

- morning readiness schedule
- event-driven post-workout flow
- weekly plan adjustment proposal
- race hub basics
- equipment maintenance tracking
- notification preferences/quiet hours

**Exit:** event/retry/idempotency and DST scenarios pass.

### Epic 8 — AI/BYOK

- provider adapter and encrypted BYOK
- modular prompt assembly
- scoped read tools
- recommendation JSON output and validator
- streaming chat UI with evidence refs
- memory claims and approved knowledge retrieval
- budgets, prompt-injection/cross-tenant evals

**Exit:** AI can explain/propose but cannot mutate directly; invalid/unsafe outputs fail closed; no-AI fallback remains.

### Epic 9 — Public hardening

- open signup/email verification/abuse controls
- export/delete/restriction production workflows
- support/admin JIT access
- observability/SLOs/backups/restore/DR
- DPIA/legal/subprocessors/age policy
- accessibility/load/pen test/domain review

**Exit:** public beta launch checklist signed.

### Epic 10 — Advanced (after evidence)

Course/physics simulator, weather/air quality, advanced race fueling, richer analytics, coach portal, mobile native, video/form assistance, lab trend extraction. Each needs a separate risk/benefit decision.

## 4. First 20 issues

1. Bootstrap pnpm/Turbo + Python workspace
2. Add Docker Compose dev dependencies
3. Add CI and root verification scripts
4. Implement typed config and health endpoints
5. Implement migration/outbox/job base
6. Add principal/tenant/membership schema
7. Add auth adapter and dev login
8. Add authorization service and isolation tests
9. Implement invite flow
10. Implement athlete/profile/timezone/units
11. Implement availability/equipment/constraints
12. Implement consent definitions/records
13. Define workout JSON Schema and generated types
14. Add template loader/content validation
15. Add plan/workout version tables
16. Calendar API/week UI
17. Workout detail UI
18. Recommendation state machine/accept transaction
19. Manual workout status and check-in
20. Seed synthetic beginner athlete and E2E path

Do not start Garmin or chat before these foundations.

## 5. Reusable Pi prompt template

```text
You are implementing issue <ID> only.

Read AGENTS.md and these authoritative files: <paths>.
Inspect the repository before selecting commands or dependencies.

Acceptance criteria:
- <behavior>
- <failure behavior>
- <authorization/safety/privacy behavior>
- <tests>

First return a concise plan listing files, migrations, tests, and risks.
Then implement the smallest vertical slice. Do not edit unrelated files or start later epics.
Run all relevant repository checks. If a command cannot run, report the exact reason.
At the end report changed files, commands/results, decisions, and follow-ups.
```

## 6. Bootstrap prompt

```text
Implement E0-01 only. Read AGENTS.md, README.md, docs/ARCHITECTURE.md,
docs/TEST_STRATEGY.md, and this roadmap. Create the minimal monorepo skeleton:
Next.js TypeScript web app, FastAPI Python app with importable coaching package,
worker entry point, shared schema package, root pnpm/Turbo scripts, and placeholder tests.
No auth, DB tables, coaching rules, AI, or provider integration yet.
Use current stable dependencies after verifying package metadata. Pin lockfiles.
Acceptance: documented dev commands; root format/lint/type/test/build delegate correctly;
health route unit test; web smoke test; no secrets; CI-friendly.
```

## 7. Domain implementation prompts

### Workout/versioning

```text
Implement E2 plan/workout version persistence and recommendation application.
Read DATA_MODEL, API_AND_EVENTS, COACHING_ENGINE, SECURITY_PRIVACY, and schemas.
A workout has immutable original/current versions. Accepting a validated recommendation
creates a new version in one transaction with audit/outbox and optimistic concurrency.
Add cross-tenant, idempotency, stale-version, and rollback tests. No AI.
```

### Strength

```text
Implement the first vertical slice of Epic 3: exercise catalog validation, equipment
filtering, novice full-body template, prescription rendering, and set logging.
Read STRENGTH_ENGINE and DATA_MODEL. Use synthetic catalog data. Do not implement
medical rehab or e1RM progression yet. Test unsupported equipment, novice no-1RM,
cross-tenant denial, and schema validation.
```

### Readiness

```text
Implement readiness v1 as a pure domain service with Green/Caution/Stop/Unknown.
Read COACHING_ENGINE and TEST_STRATEGY. Add typed signals with provenance/freshness.
Hard-stop structured symptoms dominate all other signals; missing data never becomes
Green. Return trace/reason codes, not prose only. Add property and priority-matrix tests.
Do not add device integration or AI.
```

### Import/dedupe

```text
Implement secure FIT import metadata flow plus synthetic parser adapter and dedupe core.
Read GARMIN_AND_DATA_INTEGRATIONS, SECURITY_PRIVACY, DATA_MODEL, API_AND_EVENTS.
Use quarantine/private object abstractions and strict limits. Preserve source provenance.
Do not use real Garmin files. Test checksum duplicate, ambiguous candidate, parser timeout,
archive limit, tenant isolation, and idempotency.
```

### AI

```text
Implement AI proposal orchestration v1, not general autonomous chat. Read AI_AGENT,
SECURITY_PRIVACY, API_AND_EVENTS, and recommendation schema. Add one provider fake and
one Claude adapter behind a port; scoped read tools; structured output parser; deterministic
validator; pending-confirmation persistence. The model cannot mutate. Test prompt injection,
foreign athlete IDs, invalid JSON, unsupported evidence refs, provider quota, and safe fallback.
```

## 8. Review prompts

### Code review

```text
Review this branch against AGENTS.md and the authoritative docs for the issue. Look for
incorrect domain semantics, missing tenant checks, non-idempotent jobs, unsafe defaults,
secret/health logging, migration risk, untested error paths, and scope creep. Do not rewrite.
Report findings by severity with file/line and a concrete fix; then list missing tests.
```

### Rule review

```text
Trace each readiness/recommendation branch from inputs to reason codes and output.
Construct counterexamples with conflicting signals, stale/missing data, and hard stops.
Verify lower-priority optimization can never override safety and that Unknown is preserved.
Add failing tests before fixes.
```

### Data-model review

```text
Audit the migration for tenant ownership, foreign keys, uniqueness/idempotency, indexes,
RLS, deletion/export impact, provenance, and immutable version semantics. Compare with
DATA_MODEL.md. Do not approve if any athlete-owned row lacks enforceable ownership.
```

## 9. Implementation discipline

- Build vertical slices: schema/domain/repository/API/UI/test together.
- Prefer boring, inspectable code over agent-generated abstraction forests.
- No generic rules engine until at least two rule families demonstrate the need.
- No microservices until scaling/team boundaries require them.
- No vector database before approved knowledge corpus and retrieval evaluation exist.
- No Kubernetes for initial personal/public beta unless operations justify it.
- No health score black box.

## 10. Definition of Ready for an issue

- user outcome and non-goals
- authoritative docs and schema identified
- acceptance and failure cases
- tenant/safety/privacy impact
- test fixture and observability
- external dependency/access available or mocked

## 11. Release gates

### Every release

Green CI, migration rehearsal, security/dependency review, golden safety scenarios, changelog, rollback plan, synthetic smoke test, no unresolved critical/high findings.

### Coaching logic release

Domain reviewer signoff, rule/formula versioning, backward comparison, explanation updates, monitoring.

### AI model/prompt release

Full eval, budget/latency, prompt-injection suite, policy rejection review, deterministic fallback, canary/rollback.

### Public launch

See PRODUCT and SECURITY launch checklists; code completion alone is not approval.

## 12. GitHub labels/milestones

Labels: `epic:*`, `area:web|api|domain|data|integration|ai|security`, `risk:safety|privacy|migration`, `type:feature|bug|chore|adr`, `blocked:external-access`, `needs:domain-review`.

Milestones: Foundation, Invite Alpha, Deterministic Coach, Data Alpha, AI Alpha, Public Beta.

## 13. What to ask Opus 5.5 versus a cheaper model

Use Opus for architecture-sensitive slices, migrations/authorization review, deterministic coaching/strength logic, complex provider mapping, AI orchestration, and broad refactors. Use a faster/lower-cost model for localized UI copy, straightforward tests, documentation formatting, and isolated mechanical edits—still under CI/review. The repository contract and tests matter more than model prestige.
## 14. Personal fast-track (added 2026-12-07, owner instruction: build all capabilities)

Domain logic is built first as pure, tested modules so every later surface (API, worker, UI,
AI) reuses it. Order:

- **F1 Domain core:** units/provenance, anchor estimators and zones, load metrics (NP/IF/TSS,
  run/swim threshold load, sRPE), PMC (CTL/ATL/TSB), decoupling, run spike check.
- **F2 Readiness v1:** hierarchy with hard stops, personal baselines, unknown handling.
- **F3 Strength engine:** reviewed-draft exercise catalog, equipment filter, substitution,
  double progression, deload, interference/placement validator.
- **F4 Planning:** phases, weekly builder from availability/priorities, validators,
  substitutions (time/equipment/pain), missed-no-makeup, external-plan arbitration.
- **F5 Ingestion:** CSV/Sheets strength + planned-session import, FIT parsing, Intervals.icu
  adapter (fake-tested), dedupe.
- **F6 Persistence/API:** PostgreSQL schema, tenancy/authorization, recommendation workflow.
- **F7 Web UI:** dashboard, calendar, workout detail, strength logger, analytics, readiness.
- **F8 Optional AI:** provider port, scoped tools, schema-validated proposals.

Each step keeps the Definition of Done in TEST_STRATEGY.
