# Security, Privacy, Safety, and Compliance Blueprint

This is engineering guidance, not legal advice. A public launch processing health-related data requires qualified legal/privacy review in the target jurisdictions.

## 1. Data classification

- **Restricted:** health/wellness, injuries, menstrual data, activity/location streams, nutrition, lab/images, AI keys, provider tokens.
- **Confidential:** account/profile, plans, private chat, support records.
- **Internal:** pseudonymous operational metrics, non-sensitive logs.
- **Public:** published knowledge and marketing content.

Controls derive from class. Route maps declare which classes they handle.

## 2. GDPR-oriented model

Health-related data may be special-category personal data. Document both an Article 6 legal basis and an Article 9 condition where required. Explicit consent may be appropriate for optional health/integration/AI processing, but legal counsel must decide and ensure it is specific, informed, freely given, and withdrawable.

Principles implemented:

- purpose limitation and data minimization
- privacy by default
- separate granular consent
- access, correction, export, deletion/restriction workflows
- retention schedules
- processor/subprocessor inventory and agreements
- records of processing and DPIA before public scale
- breach detection/response
- data-transfer/residency assessment
- age/child protection decision

Withdrawing an optional consent stops future processing and revokes the related integration; required service data behavior is explained.

## 3. Threat model

Assets: accounts, health/location data, plans, secrets, integrations, recommendations, audit log, availability.

Threats:

- account takeover, credential stuffing, session theft
- IDOR/cross-tenant access
- malicious invite/share grant
- OAuth callback fixation or token leakage
- webhook spoofing/replay
- file malware/archive bomb/parser exploit
- SQL injection/XSS/CSRF/SSRF
- privilege escalation/support abuse
- prompt injection, tool abuse, sensitive-data disclosure
- model/provider cross-user key mix-up
- poisoned knowledge/workout/rule content
- unsafe recommendation or confirmation bypass
- supply-chain dependency/action compromise
- backup/object exposure
- denial of service and cost exhaustion
- insecure deletion/export

Maintain a living threat model per release.

## 4. Identity and sessions

- OIDC Authorization Code + PKCE for browser flows.
- Verified email for public registration; MFA strongly encouraged and required for admin/support.
- Secure, HttpOnly, SameSite cookies; short access sessions and rotated refresh tokens.
- CSRF protection for cookie-auth mutations.
- Login/invite/recovery rate limiting and anti-enumeration messages.
- Session/device view and revocation.
- High-risk actions require recent authentication.
- Admin/support uses separate role and preferably separate identity boundary.

## 5. Authorization and tenant isolation

- Deny by default; policy checked server-side at use-case boundary and data layer.
- Athlete IDs in path/body are object selectors, not authorization proof.
- Repository methods require an `AccessContext` containing principal, tenant, athlete grants.
- PostgreSQL RLS as defense in depth; API tests must not rely solely on it.
- Object storage keys use opaque IDs; no public bucket.
- Cache keys include tenant/athlete and authorization scope.
- Worker jobs carry signed/validated owner scope and reauthorize before mutation.
- Support access is just-in-time, reason-bound, time-limited, and audited.

## 6. Encryption and secrets

- TLS in transit; encryption at rest for database/object store/backups.
- Envelope encryption/KMS for provider and BYOK secrets with key rotation.
- Secret manager for application credentials; `.env` only local and ignored.
- Field-level encryption for especially sensitive free text if operationally justified.
- No secret/health payload in logs, analytics, traces, URLs, exceptions, or client bundles.
- Automated secret scanning and pre-commit/CI checks.

## 7. API and browser security

- Strict input schemas, size limits, pagination maxima, timeouts.
- Parameterized queries; output encoding; CSP; Trusted Types consideration.
- CORS allowlist; secure headers; dependency/SBOM scanning.
- Rate limits per IP/principal/tenant/provider action.
- Idempotency keys on consequential POST operations.
- SSRF egress allowlist; users cannot configure arbitrary AI/provider base URLs in MVP.
- Signed URLs short-lived and content-disposition safe.
- Do not embed sensitive state in client-readable JWT beyond necessity.

## 8. Files and images

- Quarantine, magic-byte validation, archive limits, malware scan, isolated parser.
- Strip/handle EXIF/geolocation deliberately; tell user.
- Private access, size/type allowlist, retention and deletion.
- Image-analysis providers receive only consented images and minimum context.
- Generated thumbnails inherit authorization and retention.

## 9. AI-specific controls

- Untrusted-content delimiting and indirect prompt-injection tests.
- Least-privilege tools and subject scoping outside model.
- Schema-constrained output + deterministic validation.
- Confirmation for material changes.
- Model/provider allowlist and fixed egress.
- Token/context/output/tool-loop budgets against cost DoS.
- No training on user data by default; verify provider settings/contracts.
- Red-team cross-tenant extraction, system-prompt requests, exfiltration links, and malicious activity notes.
- Never store hidden chain-of-thought; keep decision/evidence summaries needed for audit.

Use the OWASP GenAI/LLM Top 10 (2026) as one input, plus standard web/API/cloud threat models.

## 10. Safety governance

- Rules/templates/content have owner, reviewer, version, evidence, limitations, review date.
- Hard stops are code and cannot be disabled by model output.
- Safety changes require code review from engineering and domain reviewer.
- Incident classification includes unsafe advice, not only security breach.
- Recommendation audit reconstructs inputs, versions, source, validator, and decision.
- Emergency wording is localized and clear that the app is not monitored emergency care.
- Feedback/report-harm button routes to reviewed operational process.

## 11. Audit logging

Audit:

- auth/security events
- permission and sharing changes
- consent grant/withdrawal
- provider connect/revoke
- export/delete
- plan/workout/recommendation changes
- admin/support access
- rule/content/model configuration changes

Audit values reference records/hashes and avoid copying raw sensitive payloads. Restrict/tamper-protect and monitor access.

## 12. Logging/analytics

Default logs: request/correlation ID, pseudonymous principal/tenant, route, status, latency, error category. Redaction tests prevent email, token, chat, symptoms, precise GPS, raw provider payloads, and signed URLs.

Product analytics are opt-in or legally justified, minimized, and separated from health processing. Do not send restricted fields to generic analytics/session-replay tools.

## 13. Retention and deletion

Define per class. Illustrative—not legal defaults:

- raw callbacks/quarantine: shortest operational window
- high-frequency streams: product-justified duration or user choice
- normalized summaries/plans: while account active plus documented grace
- AI prompts/outputs: minimized; configurable short retention
- audit/security logs: security/legal period with restricted access
- backups: rolling expiry, tested restoration and deletion limitations

Deletion order: lock account/job intake → revoke integrations/keys → delete objects → erase/anonymize rows → clear caches/indexes → completion log. Prevent zombie recreation from delayed callbacks.

## 14. Export

- Re-authenticate and notify account.
- Async generated encrypted archive with short-lived link.
- Include data dictionary and provenance.
- Avoid including another person’s shared data without lawful basis.
- Rate-limit and audit.

## 15. Secure SDLC

CI gates:

- formatting/lint/type/test/build
- migration checks
- dependency and container scan
- SAST/secret scan
- IaC scan
- SBOM and pinned actions
- license policy
- schema compatibility
- authorization and cross-tenant suite
- safety golden scenarios

Protected branches, required review, CODEOWNERS for security/safety/data migrations, signed/restricted releases, separate environments/secrets.

## 16. Operational readiness

- Backups and quarterly restore tests
- RPO/RTO and runbooks
- key/token rotation
- vulnerability and patch process
- provider outage/runaway-cost alerts
- security contact and incident severity
- data-breach assessment workflow
- support identity verification
- deletion/export SLA monitoring
- penetration test before public beta

## 17. Abuse and public-platform controls

- email verification, invitation throttles, bot/automation protection
- per-user AI/import/storage limits
- file and provider connection quotas
- anti-spam for sharing/notifications
- terms enforcement and account suspension with appeal path
- never gamify extreme training or weight loss

## 18. Pre-launch checklist

Personal invite-only still requires: secure auth, tenant tests, private storage, secrets, backups, consent/disclaimer, export/delete, red-flag behavior.

Public beta additionally requires: DPIA/legal review, privacy/terms/cookies, subprocessor list, age policy, incident response, pen test, admin/support controls, abuse/rate limits, SLOs, restore drill, independent coaching/safety review, and Garmin Business agreement compliance.

## 19. References

- European Commission legal grounds: https://commission.europa.eu/law/law-topic/data-protection/information-business-and-organisations/legal-grounds-processing-data_en
- OWASP GenAI Top 10 2026: https://genai.owasp.org/top-10-for-llm-applications-2026/
- IOC REDs consensus: https://bjsm.bmj.com/content/57/17/1073