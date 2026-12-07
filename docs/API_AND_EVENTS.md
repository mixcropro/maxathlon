# API, Events, Jobs, and State Machines

## 1. API conventions

- Base `/api/v1`; OpenAPI generated from typed server contracts.
- JSON uses camelCase at public boundary; domain/Python may use snake_case.
- UTC RFC 3339 timestamps; local date/time includes IANA timezone where relevant.
- Cursor pagination; bounded `limit`.
- Standard error body:

```json
{
  "error": {
    "code": "WORKOUT_CONFLICT",
    "message": "The proposed change conflicts with a key run.",
    "correlationId": "...",
    "details": [{"field": "scheduledAt", "reason": "strength_interference"}]
  }
}
```

- `Idempotency-Key` required for imports, recommendation acceptance, provider publishing, exports, and deletion.
- Optimistic concurrency via `version`/`If-Match` for user-edited resources.
- Authorization is derived from principal/membership/grants, never request-supplied tenant alone.

## 2. Resource surface

### Session/account

- `GET /me`
- `GET /me/sessions`, `DELETE /me/sessions/{id}`
- `POST /invites`, `POST /invites/{token}/accept`
- `GET/POST/DELETE /athletes/{athleteId}/grants`

### Athlete/profile

- `GET/PATCH /athletes/{id}`
- `GET/POST /athletes/{id}/profile-versions`
- `GET/PUT /athletes/{id}/availability`
- `GET/POST/PATCH /athletes/{id}/equipment`
- `GET/POST /athletes/{id}/anchors`
- `GET/POST/PATCH /athletes/{id}/constraints`

### Consent/privacy

- `GET /privacy/consents`
- `POST /privacy/consents/{definitionId}/grant`
- `POST /privacy/consents/{definitionId}/withdraw`
- `POST /privacy/exports`, `GET /privacy/exports/{jobId}`
- `POST /privacy/deletion`, `GET /privacy/deletion/{jobId}`

### Goals/races

- `GET/POST/PATCH /athletes/{id}/goals`
- `GET/POST/PATCH /athletes/{id}/races`
- `POST /races/{id}/course-files`

### Plans/calendar/workouts

- `POST /athletes/{id}/plans/generate` → async job
- `GET /athletes/{id}/plans/{planId}`
- `GET /athletes/{id}/plans/{planId}/versions`
- `GET /athletes/{id}/calendar?from=&to=`
- `GET /workouts/{id}`
- `GET /workouts/{id}/versions`
- `POST /workouts/{id}/preview-move`
- `POST /workouts/{id}/preview-substitution`
- `POST /workouts/{id}/status` (skip/manual complete)
- `POST /workouts/{id}/feedback`

### Activities/wellness/strength

- `GET /athletes/{id}/activities`
- `GET /activities/{id}` and `/laps`, `/stream-summary`
- `POST /athletes/{id}/imports`
- `POST /activities/{id}/match`
- `GET /athletes/{id}/wellness`
- `POST /athletes/{id}/checkins`
- `POST /strength-sessions/{id}/sets`
- `GET /athletes/{id}/strength/progression`

### Metrics/coaching

- `GET /athletes/{id}/metrics?keys=&from=&to=&versions=`
- `GET /athletes/{id}/readiness/latest`
- `POST /athletes/{id}/readiness/evaluate`
- `GET /athletes/{id}/recommendations`
- `GET /recommendations/{id}`
- `POST /recommendations/{id}/accept`
- `POST /recommendations/{id}/reject`
- `POST /recommendations/{id}/modify`
- `POST /athletes/{id}/weekly-reviews`

### Knowledge/guided coach

- `GET /knowledge`, `GET /knowledge/{slug}`
- `POST /guided/{flowId}/steps`

### AI

- `POST /athletes/{id}/ai/runs` (task + message; streamed/async)
- `GET /ai/runs/{id}`
- `POST /ai/runs/{id}/cancel`
- `GET/PUT/DELETE /athletes/{id}/ai/provider-config`
- No generic execute-tool endpoint exposed to client.

### Integrations

- `GET /athletes/{id}/integrations`
- `POST /athletes/{id}/integrations/{provider}/connect`
- `GET /integrations/{provider}/callback`
- `POST /integrations/{provider}/webhook`
- `DELETE /athletes/{id}/integrations/{provider}`
- `POST /workouts/{id}/publish/{provider}`

## 3. Recommendation state machine

```text
draft
  -> policy_rejected (terminal, may spawn revised draft)
  -> pending_confirmation
       -> rejected (terminal)
       -> expired (terminal)
       -> accepted
            -> applied (terminal)
            -> failed (retry/reconcile or terminal with reason)
```

Rules:

- Source cannot accept its own proposal.
- Accepted recommendation stores actor and expected current versions.
- Application transaction checks versions again; stale proposal becomes failed/expired and is regenerated.
- `applied` means a new domain version committed, not merely that a UI button was clicked.

## 4. Plan/workout state

Plan: `draft -> active -> completed | archived | cancelled`.

Workout instance status is independent from versions:

`scheduled`, `pending_change`, `completed`, `partial`, `skipped`, `replaced`, `cancelled`, `unmatched`.

A reschedule creates a new workout version or calendar placement version and keeps `rescheduled_from`; it does not rewrite history.

## 5. Integration state

`disconnected -> connecting -> connected -> degraded -> reauth_required -> revoked`.

Callback state/nonce expiry and replay are tested. Disconnect revokes provider and blocks new jobs before asynchronous cleanup.

## 6. Job model

Job fields: type/version, athlete/tenant, requested_by, idempotency key, payload reference, priority, available_at, attempts/max, lease/heartbeat, state, result/error code, correlation ID.

States: `queued`, `running`, `retry_wait`, `succeeded`, `failed`, `cancelled`, `dead_letter`.

Workers are at-least-once; handlers are idempotent. Use database advisory/row locks where a job must serialize per athlete/plan.

## 7. Outbox

Mutating transaction writes domain rows and `outbox_events` together. Dispatcher publishes after commit and marks delivered. Consumers deduplicate by event ID and handler version.

Avoid dual writes such as “save activity, then publish event” without outbox.

## 8. Event catalog

Envelope:

```json
{
  "eventId": "uuid",
  "eventType": "activity.normalized.v1",
  "occurredAt": "...",
  "tenantId": "uuid",
  "athleteId": "uuid",
  "correlationId": "uuid",
  "producer": "activity-service",
  "schemaVersion": 1,
  "data": {"activityId": "uuid", "activityVersion": 2}
}
```

Core events:

- `athlete.profile_updated.v1`
- `consent.withdrawn.v1`
- `integration.connected|degraded|revoked.v1`
- `provider.event_received.v1`
- `activity.normalized|updated|deleted.v1`
- `wellness.updated.v1`
- `checkin.recorded.v1`
- `metrics.calculated.v1`
- `readiness.assessed.v1`
- `plan.generated|activated.v1`
- `workout.version_created|completed.v1`
- `recommendation.created|accepted|applied|rejected.v1`
- `ai.run_completed|failed.v1`
- `privacy.export_requested|completed.v1`
- `privacy.deletion_requested|completed.v1`

Events carry references, not raw health streams or secrets.

## 9. Scheduled workflows

Scheduler operates in athlete timezone but stores next-run UTC and handles DST explicitly.

- Morning readiness: athlete-configured local time; skip if no planned session and no prompt preference.
- Post-workout: event-driven; reminder only if feedback absent after configured delay.
- Weekly review: configured weekday/time.
- Integration reconciliation: provider-specific cadence.
- Metrics impact recompute: event-driven with window expansion.
- Retention/deletion: daily with audit.
- Equipment alerts: after matching activity/use.

Use uniqueness `(athlete, workflow, local_period, version)` to prevent duplicate DST execution.

## 10. Idempotency examples

- Provider event: provider + account + external event ID.
- File import: athlete + checksum + import intent.
- Activity source: provider account + external activity ID.
- Accept recommendation: recommendation ID + target state/version.
- Publish workout: provider account + workout version ID.
- Weekly review: athlete + week start + engine version.

Return original result for repeated successful key; reject same key with different payload hash.

## 11. API generation

Generate TypeScript client/types from OpenAPI in CI. JSON Schemas for recommendation/workout/events are authoritative cross-language contracts. Breaking changes require a versioned endpoint/schema and migration plan.

## 12. Error taxonomy

- authentication/authorization
- validation/domain conflict
- stale version
- missing/stale data
- safety policy rejection
- provider auth/rate/transient/contract
- AI auth/quota/schema/policy
- job timeout/cancelled
- privacy workflow blocked

Messages are safe for users; internal detail stays correlated, not leaked.