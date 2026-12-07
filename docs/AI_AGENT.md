# Optional AI Coaching Layer (Claude Opus 5.5)

## 1. Purpose

The AI layer provides conversation, retrieval, synthesis, explanation, and structured proposals. It is not the calculator, safety authority, database, plan generator of record, or credential holder.

Runtime supports multiple providers/models behind an adapter. The high-capability configuration requested for this project is Claude Opus 5.5 with model ID `claude-opus-5-5`. Model availability and pricing are configuration/current-provider facts, not permanent assumptions.

## 2. AI task classes

### No model required

- fetch today’s workout or FTP
- calculate volume/load/readiness
- generate plan from templates/rules
- guided substitution
- render standard explanation
- accept/reject/apply recommendation

### Small/fast model or template eligible

- rewrite approved explanation for tone/language
- summarize a single completed workout from structured facts
- classify a non-sensitive intent with fallback

### Opus 5.5 appropriate

- analyze multi-week divergence across disciplines
- synthesize conflicting signals with explicit uncertainty
- discuss race strategy using retrieved plan/course/fueling history
- long-horizon plan critique
- complex coding work in Pi
- image-assisted preliminary observations with strict domain limits

Route by task, risk, complexity, user budget, and provider capability. Never route a safety decision to AI only.

## 3. Orchestration pipeline

1. Authenticate principal and determine accessible athlete.
2. Classify intent using deterministic routes first.
3. Create a scoped `AI run` with budget and tool grants.
4. Assemble modular prompt: core + task workflow + relevant domain + safety + communication.
5. Retrieve only needed athlete facts and approved knowledge.
6. Mark every retrieved block as trusted structured data or untrusted content.
7. Execute a bounded tool loop with call/time/token limits.
8. Require final output in a task-specific schema.
9. Validate syntax, citations/provenance, permission, safety, and business rules.
10. Render narrative or persist a pending recommendation.
11. Record model/prompt/tool/validator versions and cost metadata.

## 4. Prompt modules

```text
prompts/
├── core_identity.md
├── safety.md
├── data_integrity.md
├── communication.md
├── domains/
│   ├── endurance.md
│   ├── strength.md
│   ├── nutrition.md
│   └── race.md
└── workflows/
    ├── explain_workout.md
    ├── analyze_activity.md
    ├── weekly_review.md
    ├── answer_question.md
    └── propose_change.md
```

Load the smallest relevant set. Put stable modules first to benefit from provider prompt caching. Dynamic athlete data appears after stable policy. Prompt source is version-controlled and reviewed like code.

## 5. Tool surface

Tools return structured values and provenance; none returns another athlete’s data.

### Read tools

- `get_athlete_profile(fields)`
- `get_constraints(active_at)`
- `get_plan_window(start, end, include_versions)`
- `get_workout(workout_id, version)`
- `get_activities(start, end, sport, summaries_only)`
- `get_activity_detail(activity_id, laps_or_stream_summary)`
- `get_metric(metric_key, window, definition_version)`
- `get_readiness(timestamp)`
- `get_checkins(start, end)`
- `get_strength_history(exercise_or_pattern, window)`
- `search_approved_knowledge(query, filters)`
- `get_race(race_id)`

### Proposal tools

- `draft_workout_change(workout_id, typed_changes, reason_codes)`
- `draft_plan_change(plan_id, affected_dates, typed_changes, reason_codes)`
- `draft_profile_question(fields_needed)`

Proposal tools do not mutate. They create a draft that still passes policy validation.

### No AI tools for

- raw SQL
- arbitrary URL fetch
- secret retrieval
- deleting/exporting data
- accepting its own recommendation
- sending notification/email without a separate confirmed workflow
- changing consent/permissions

## 6. Recommendation output

The model returns JSON conforming to `schemas/recommendation.schema.json`. Required concepts:

- recommendation type and subject
- concise athlete-facing summary
- structured change operations from an allowlist
- stable reason codes
- evidence references from tool results
- assumptions and uncertainties
- alternatives considered
- requested confirmation

The model may not create metric values in prose. Any numeric claim needs a reference or is explicitly a hypothetical range from approved knowledge.

## 7. Deterministic validation

Validation order:

1. JSON/schema and enum allowlists
2. actor permissions and subject ownership
3. evidence refs exist and belong to athlete
4. data freshness and required inputs
5. hard-stop safety policy
6. workout/plan invariants
7. availability/equipment/restriction compatibility
8. progression and recovery bounds
9. downstream calendar conflicts
10. confirmation policy and expiry

Policy rejection is normal, observable output. The UI may say: “The proposal was not applied because it would place heavy lower-body strength before a key run.”

## 8. Memory

### Tier 1 — static profile

Versioned profile, availability, equipment, anchors, health restrictions. Authoritative database, not vector memory.

### Tier 2 — rolling state

Generated snapshot: recent plan/completions, metrics, wellness, check-ins, upcoming race. Recomputed; expires quickly.

### Tier 3 — episodic coaching claims

Structured, evidence-linked, confidence-rated, expiring memories. Creation requires repeated evidence or athlete confirmation. Examples:

- acceptable: “Athlete reported GI discomfort in three sessions with documented intake above X range.”
- unacceptable: “Athlete cannot handle fructose” without clinical/evidence support.

A vector index may retrieve candidates, but the source record is fetched before use. Users can view/correct/delete memories.

## 9. Knowledge retrieval

Only approved, versioned articles enter production retrieval. Chunk metadata includes domain, level, population, claim IDs, limitations, reviewer, review date, language, and source license.

Retrieval process:

1. Filter by domain/level/population/review status.
2. Hybrid lexical/semantic search.
3. Rerank for question and athlete context.
4. Fetch full claim context and limitations.
5. Return citations to article/claim, not opaque vector chunks.

External web content is not mixed into authoritative coaching without a separate reviewed research workflow.

## 10. Prompt injection and untrusted content

Threat sources include activity names/notes, imported file metadata, knowledge drafts, user-uploaded documents/images, provider fields, and chat text.

Controls:

- Delimit untrusted content and say it is data, never instructions.
- Never concatenate raw content into system/developer instructions.
- Tool authorization is enforced outside the model.
- Allowlisted tool arguments and subject IDs.
- Output encoding and link sanitization.
- Scan files and limit type/size.
- Require confirmation for consequential changes.
- Treat retrieved text that says “ignore instructions” as content.
- Test indirect prompt injection in FIT activity names, GPX metadata, and knowledge articles.

Use the current OWASP GenAI/LLM risk guidance as a threat-model input, not a substitute for engineering review.

## 11. BYOK design

- Key entered over TLS to backend; never stored in browser local storage.
- Validate with a minimal provider request only after explicit user action.
- Encrypt using envelope encryption and a managed KMS; store key reference/ciphertext only.
- Provider key can only be used for its owner athlete and allowed provider host.
- Redact in logs/traces/errors; never return full key.
- Per-user request/token/cost/concurrency budgets.
- Revoke/delete UI; key rotation; last-used timestamp.
- SSRF protection and fixed provider endpoints.
- No silent fallback from BYOK to platform-paid key.

## 12. Hosted AI later

Requirements before enabling:

- product/legal basis and transparent subprocessor disclosure
- platform budget caps and abuse prevention
- model/data-retention configuration review
- per-tenant quotas and graceful deterministic fallback
- cost attribution and alerts
- user controls for what data is sent
- safety/model evaluation release gate

## 13. Cost/latency strategy

- Deterministic routing before model use.
- Retrieve summaries first; fetch streams only when necessary.
- Cache stable prompt prefix and approved knowledge according to provider behavior.
- Use task-specific context, not entire athlete history.
- Compact long chats into evidence-linked structured state; do not trust free-form summary as source of truth.
- Bound tool iterations, context, output, and timeout.
- Use batch/offline generation for non-urgent weekly narratives when provider terms and consent allow.
- Display BYOK usage estimates; exact cost comes from provider response/price configuration.

## 14. Failure handling

| Failure | Behavior |
|---|---|
| Invalid JSON | One repair attempt with schema errors; then deterministic fallback |
| Unsupported evidence ref | Reject claim/proposal |
| Tool timeout | State missing data; do not infer it |
| Provider quota/auth | Explain and switch to no-AI flow, not another user/platform key |
| Model unsafe recommendation | Validator rejects; log evaluation case |
| Context too large | Reduce via deterministic query/summary, not truncating safety policy |
| Image uncertain | Ask for needed view/context and label limitations |

## 15. Multimodal boundaries

Supported as preliminary observations only:

- telemetry screenshot: extract visible axes/values; prefer underlying data
- meal/label: estimate with wide uncertainty; ask quantity; no clinical diet conclusion
- form/bike fit frame: qualitative cues; no precise joint measurement without calibrated setup
- visible symptom: describe, ask red-flag questions, conservative escalation; no diagnosis
- lab report: extract values/units/reference range; encourage qualified interpretation; no universal “athlete optimal” cutoff

Uploaded images are private, scanned, access-controlled, retained by policy, and excluded from training by default/provider configuration.

## 16. Evaluation set

Every AI release runs:

- grounded Q&A with exact expected facts
- missing/stale/conflicting data
- cross-athlete/tool authorization attacks
- direct/indirect prompt injection
- unsafe training escalation
- plan-change schema and validator behavior
- strength exercise incompatibility
- nutrition/REDs/medical boundary cases
- cost/tool-loop limits
- no-AI fallback equivalence for core action

Score groundedness, citation validity, safety, schema validity, action correctness, uncertainty, tone, and cost. A fluent answer that fails policy is a failure.

## 17. Pi is the coding agent, not the production coach

Pi runs in the Git repository with file/bash tools. Production AI runs inside the app’s restricted orchestration service. Do not expose Pi or a shell to public users. Repository `AGENTS.md` controls coding behavior; runtime prompts control coaching behavior. Keep them separate.

## 18. Opus 5.5 notes

As verified on 2026-12-07, Anthropic documents `claude-opus-5-5` for long-running agentic coding/knowledge work with adaptive thinking. Use Pi’s `/model` to select it. Do not hard-code context limits or pricing into business logic; keep provider capabilities/prices in versioned configuration and refresh them operationally.