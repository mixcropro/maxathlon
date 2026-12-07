# EnduranceOS — AI-Assisted Triathlon & Strength Coach

A GitHub-ready implementation specification for a coaching platform that supports two launch profiles from one codebase:

- **Profile A — Personal / Invite-only:** owner plus invited friends; manual/FIT imports immediately; owner-only Garmin Personal API adapter; Garmin Business adapter when multiple athletes connect.
- **Profile B — Public Free Platform:** self-service registration, tenant-isolated athlete data, Garmin Business integration, deterministic coaching without paid AI, optional bring-your-own-key (BYOK), and an optional hosted-AI tier later.

The architecture intentionally makes the LLM optional. Training plans, strength sessions, metrics, readiness, substitutions, safety rules, and educational content must work when no AI provider is configured.

## What is in this pack

| File | Purpose |
|---|---|
| `AGENTS.md` | Binding repository instructions for Pi and other coding agents |
| `docs/PRODUCT_AND_SCOPE.md` | Product requirements, actors, modes, screens, and acceptance criteria |
| `docs/ARCHITECTURE.md` | System boundaries, components, deployment profiles, decisions, and failure modes |
| `docs/DATA_MODEL.md` | PostgreSQL model, tenancy, auditability, data provenance, and retention |
| `docs/COACHING_ENGINE.md` | Deterministic plan generation, readiness, load, substitutions, nutrition, and safety |
| `docs/STRENGTH_ENGINE.md` | Strength/gym programming, exercise model, progression, interference management, and safety |
| `docs/AI_AGENT.md` | Opus 5.5 orchestration, tools, memory, prompting, schemas, guardrails, and cost control |
| `docs/GARMIN_AND_DATA_INTEGRATIONS.md` | Personal vs Business Garmin paths, Intervals.icu, FIT, deduplication, and sync design |
| `docs/API_AND_EVENTS.md` | HTTP surface, events, jobs, idempotency, and state machines |
| `docs/SECURITY_PRIVACY.md` | Threat model, GDPR-oriented controls, BYOK handling, and multi-tenant isolation |
| `docs/TEST_STRATEGY.md` | Unit, property, integration, scenario, security, and model evaluations |
| `docs/ROADMAP_AND_PI_PLAYBOOK.md` | Epics, issue order, Pi prompts, Definition of Done, and release gates |
| `prompts/` | Modular runtime prompt contract; not a monolithic coaching prompt |
| `schemas/` | Machine-checkable recommendation and workout contracts |
| `examples/` | Example rule and workout definitions |

## Recommended stack

- **Monorepo:** pnpm workspaces + Turborepo
- **Web/PWA:** Next.js, React, TypeScript, Tailwind, accessible component library
- **API and coaching engine:** Python, FastAPI, Pydantic, SQLAlchemy/Alembic
- **Database:** PostgreSQL; row-level security (RLS) where supported
- **Jobs:** Redis + Dramatiq (or equivalent durable queue behind an adapter)
- **Object storage:** S3-compatible storage for FIT/GPX/images; private buckets only
- **Auth:** OIDC-compatible provider; Supabase Auth is the first adapter, not a hard dependency
- **Observability:** OpenTelemetry, structured logs, error tracking, metrics
- **Local development:** Docker Compose
- **AI:** provider adapter; Claude Opus 5.5 (`claude-opus-5-5`) as the high-capability coding/runtime option; deterministic mode remains default-safe

## Non-negotiable product rules

1. Safety overrides performance optimization.
2. The LLM cannot directly mutate a training calendar, health record, or credential store.
3. Every plan change is a versioned `Recommendation`, validated by deterministic policy and confirmed when material.
4. Missing or stale data never becomes invented data.
5. Health, activity, and AI-key data are isolated per athlete/tenant.
6. A missed workout is not automatically crammed into later days.
7. Strength work is a first-class discipline with its own templates, load, progression, substitutions, and readiness logic.
8. Medical diagnosis is out of scope. Red flags stop training advice and trigger appropriate escalation text.
9. The public product must not use Garmin Personal API credentials as a substitute for Garmin Business access.
10. Every formula, rule, and generated explanation carries provenance and a version.

## Bootstrap with Pi + Opus 5.5

Pi’s current quickstart uses:

```bash
npm install -g --ignore-scripts @earendil-works/pi-coding-agent
cd enduranceos
pi
```

Authenticate with `/login` or `ANTHROPIC_API_KEY`, then choose `claude-opus-5-5` with `/model`. Pi loads `AGENTS.md` from the repository. Keep the repository in Git and checkpoint each accepted slice.

Suggested first session:

```text
Read AGENTS.md, README.md, docs/PRODUCT_AND_SCOPE.md, docs/ARCHITECTURE.md,
docs/DATA_MODEL.md, and docs/ROADMAP_AND_PI_PLAYBOOK.md. Implement only Epic 0,
including tests and local verification. Do not start Epic 1. Summarize changed files,
commands run, and unresolved risks.
```

Do not ask Pi to “build the whole app” in one turn. Use the ordered, acceptance-tested slices in `docs/ROADMAP_AND_PI_PLAYBOOK.md`.

## Launch sequence

1. **Foundation:** auth, tenancy, audit log, consent, profile, constraints.
2. **No-AI coach:** workout library, plan generator, calendar, manual logs, guided flows.
3. **Strength:** exercise catalog, gym session builder, progression, substitutions.
4. **Data:** FIT import and dedupe, then owner Garmin Personal adapter, then Garmin Business.
5. **Adaptive engine:** readiness, completion analysis, weekly review, recommendation workflow.
6. **AI:** read-only tools, structured proposals, validator, confirmations, BYOK vault.
7. **Public hardening:** abuse controls, DPIA/legal review, support tools, SLOs, deletion/export.

## External facts verified for this specification (2026-12-07)

- Pi quickstart and `AGENTS.md`: https://pi.dev/docs/latest/quickstart
- Claude Opus 5.5 model ID/capabilities: https://platform.claude.com/docs/en/models/opus-5-5/overview
- Garmin Personal vs Business overview: https://developer.garmin.com/gc-developer-program/
- Garmin Business access limits/features: https://developerportal.garmin.com/developer-programs/connect-developer-api
- Garmin Training API: https://developer.garmin.com/gc-developer-program/enterprise/training-api/
- Intervals.icu Open API: https://www.intervals.icu/features/open-api/
- European Commission GDPR legal grounds: https://commission.europa.eu/law/law-topic/data-protection/information-business-and-organisations/legal-grounds-processing-data_en
- IOC REDs consensus: https://bjsm.bmj.com/content/57/17/1073
- OWASP GenAI/LLM Top 10 (2026): https://genai.owasp.org/top-10-for-llm-applications-2026/

## Status

This is an implementation pack, not a claim that the application is already production-ready. Garmin access, legal documentation, clinical/sports-science review, penetration testing, and production operations remain launch gates.