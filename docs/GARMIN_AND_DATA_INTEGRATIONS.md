# Garmin and Data Integrations

## 1. Critical licensing/access split

Garmin’s current developer program distinguishes:

- **Personal:** secure access to the individual developer’s own Garmin Connect data; pull-only; activity/health/women’s health data.
- **Business Starter:** application integration for multiple users; Activity, Health, Women’s Health, Training, and Courses APIs; push delivery; documented Starter capacity currently up to 1,000 connected users and no historical data.
- **Business Enterprise:** expanded/commercial capabilities, push or ping/pull, historical access options, unlimited capacity, support, and tailored terms.

Therefore:

- Profile A may enable the Personal adapter only for the deployment owner and their own account.
- Inviting friends does not make Personal access a multi-user product API. Friends use manual/FIT/Intervals until Garmin Business is approved, unless Garmin terms explicitly authorize another flow.
- Profile B requires Garmin Business. Do not ask public users for personal API tokens to work around program access.

Terms, exact fields, quotas, and approval can change; integration code and product copy must be reviewed against the signed agreement before launch.

## 2. Provider-independent port

```python
class TrainingDataProvider(Protocol):
    def begin_connection(...): ...
    def handle_callback(...): ...
    def fetch_changes(cursor, window=None): ...
    def fetch_activity(external_id): ...
    def download_activity_file(external_id): ...
    def revoke(...): ...

class WorkoutPublisher(Protocol):
    def publish_workout(workout_version): ...
    def publish_plan(plan_version): ...
    def delete_or_cancel(external_id): ...
```

Capabilities are discovered per account/provider. UI never assumes every provider supports history, streams, wellness, or publishing.

## 3. Garmin Personal adapter

- Owner-only feature flag tied to one principal/athlete ID.
- Token generated through Garmin’s documented personal setup and stored in vault.
- Pull with bounded date windows and provider rate guidance.
- Available documented endpoints include activity list/detail/download plus HRV, sleep, daily HR, Body Battery, stress, weight, steps, hydration, zones, and profile categories; actual access/fields are capability-checked.
- Token revocation/disconnect deletes secret and stops jobs.
- Never share the owner token with invited athletes.

## 4. Garmin Business adapter

### Connection

1. Athlete sees requested data categories and purpose.
2. Athlete grants consent through approved Garmin flow.
3. Callback maps external subject to a pending connection using signed `state`/nonce.
4. Store scopes/external subject and vault token/credential reference.
5. Starter has no historical data; onboarding clearly states data begins after connection unless manual/FIT history is imported.

### Delivery

- Callback endpoint verifies provider requirements, acknowledges quickly, and queues work.
- Store immutable envelope before processing.
- Push notifications may require fetching content or may carry summaries according to the current API contract.
- Training API publishing is a separate capability/consent and must map only validated, accepted workout versions.

### Publishing workouts

1. Athlete accepts an EnduranceOS workout.
2. Renderer converts canonical workout steps to Garmin-supported structures.
3. Capability validator rejects unsupported step types/targets and offers a simplified version.
4. Publish idempotently with external mapping.
5. Store provider response/status.
6. Later plan changes publish a new version or cancel/replace according to Garmin semantics.
7. The EnduranceOS plan remains source of coaching truth; Garmin is a delivery destination.

## 5. Intervals.icu

Current public documentation describes OAuth 2.0/API-key auth, activity upload/download, wellness data, planned workouts, webhooks, and external-ID mapping.

Use cases:

- early multi-athlete data source before Garmin Business
- optional power-user integration
- planned workout/calendar sync where terms permit

Requirements:

- Prefer OAuth with granular scopes for public users; personal API key only for deliberate private configuration.
- Review API terms and upstream-data restrictions; do not assume Garmin-originated data may always be redistributed through a third party.
- Track upstream provider and permitted uses in source provenance.
- Webhooks use idempotency and signature/authentication available from provider.

## 6. Manual file import

Supported initial formats: FIT, TCX, GPX, ZIP/GZ within safe limits.

Pipeline:

1. Pre-signed upload to quarantine bucket.
2. Validate content type by magic bytes, extension, size, archive depth/count, checksum.
3. Malware/archive-bomb checks.
4. Parse in isolated worker with CPU/memory/time limits.
5. Preserve raw file privately when consent/terms allow.
6. Map to canonical activity with parser/version provenance.
7. Dedupe and present ambiguous matches for review.
8. Delete quarantine object on completion/failure according to policy.

GPX may lack HR/power/laps; quality reflects missing fields. Never derive unavailable physiology from route alone.

## 7. Canonical normalization

Canonical activity fields:

- sport/subsport and indoor/outdoor
- UTC start/end plus source timezone/offset
- elapsed/moving time
- distance/elevation/energy
- summary HR/power/cadence/speed
- laps/sets
- stream channels with timestamps and coverage
- device/sensor metadata where permitted
- source and quality

Mapping rules are versioned. Unknown source enums are preserved and mapped to `other`, not discarded.

Health/wellness fields preserve statistic semantics. HRV from different devices/methods is not merged blindly.

## 8. Deduplication

Deterministic layers:

1. Exact provider/account/external ID.
2. Raw checksum/file identity.
3. Existing external-ID mapping.
4. Candidate similarity: athlete, sport, start-time tolerance, elapsed time, distance, device/file fingerprints.
5. High confidence: link as another source to one logical activity.
6. Ambiguous: keep separate pending review; never destructive merge.

Choose a canonical field source by configurable precedence and completeness. Preserve every source and field-level provenance. Deleting one provider connection does not silently delete an activity imported independently from another source; explain ownership/retention.

## 9. Sync cursors and history

Per provider account store cursor/watermark, last success/attempt, earliest available, backfill state, and error category. Use overlap windows to tolerate late updates, relying on idempotency.

Provider deletions/updates are tombstones/versioned source changes. Recompute derived metrics for affected windows through an impact graph.

## 10. Reliability

- Exponential backoff with jitter, provider-specific max attempts, and `Retry-After` support.
- Circuit breaker for sustained provider failure.
- Dead-letter queue with support-safe metadata.
- Separate authentication, permission, rate limit, transient, invalid payload, and contract-change errors.
- Contract fixtures and schema-drift alerts.
- Reconciliation job compares source counts/cursors where APIs permit.

## 11. Security

- OAuth `state` + PKCE where supported; strict redirect URI allowlist.
- Provider secrets in managed vault/KMS.
- Verify webhook/callback signatures exactly per provider docs.
- No credentials in URLs/logs.
- Egress allowlist for provider hosts.
- Short-lived signed object URLs.
- Disconnect/revoke and consent withdrawal are tested end to end.

## 12. Data minimization

Request only fields needed by enabled features. Make sensitive categories separately understandable. Women’s health data is not enabled by default merely because an API offers it. Stream-level data can have shorter retention than summaries if product needs allow.

## 13. UI states

Every integration shows:

- connected/disconnected/error/requires reauth
- scopes/data categories
- last successful sync and freshness
- historical coverage limitation
- import/publish status
- disconnect and delete-imported-data choices
- provider attribution

“No activities” is distinct from “sync failed” and “provider does not provide history.”

## 14. Contract tests

Fixtures for:

- normal activity and wellness payloads
- missing/null/new enum fields
- duplicated deliveries
- update/delete/tombstone
- DST and timezone boundaries
- very long/multisport/strength activity
- partial streams and sensor dropout
- rate limit/auth failure
- unsupported workout publishing step
- revoke/disconnect

Fixtures are synthetic and scrubbed.

## 15. Official references verified 2026-12-07

- Program overview: https://developer.garmin.com/gc-developer-program/
- Business access/features: https://developerportal.garmin.com/developer-programs/connect-developer-api
- Personal OpenAPI surface: https://developer.garmin.com/gc-developer-program/personal/swagger-docs/
- Training API: https://developer.garmin.com/gc-developer-program/enterprise/training-api/
- Intervals.icu Open API: https://www.intervals.icu/features/open-api/
- Intervals.icu API terms: https://www.intervals.icu/api-terms/