# Sources, Assumptions, and Review Ledger

## Verified platform/integration facts (checked 2026-12-07)

### Pi

- Pi is installed from npm, runs in the project directory, supports provider login/API keys, model selection, file/bash tools, sessions, and repository `AGENTS.md`/`CLAUDE.md` context.
- Source: https://pi.dev/docs/latest/quickstart
- Review before use: install package/name and context-file behavior can change.

### Claude Opus 5.5

- Current model ID in Anthropic documentation: `claude-opus-5-5`; positioned for long-running agentic coding and knowledge work.
- Source: https://platform.claude.com/docs/en/models/opus-5-5/overview
- Prompt caching source: https://platform.claude.com/docs/en/build-with-claude/prompt-caching
- Do not freeze pricing/context limits in code. Fetch/configure capabilities operationally.

### Garmin

- Personal access is for an individual’s own Garmin Connect data and is pull-only.
- Business Starter exposes core APIs for app integrations; the developer portal currently states push delivery, no historical data, and up to 1,000 connected users.
- Enterprise offers broader delivery/history/capacity under tailored terms.
- Training API publishes workouts/plans to Garmin Connect for compatible devices after user consent.
- Sources:
  - https://developer.garmin.com/gc-developer-program/
  - https://developerportal.garmin.com/developer-programs/connect-developer-api
  - https://developer.garmin.com/gc-developer-program/personal/swagger-docs/
  - https://developer.garmin.com/gc-developer-program/enterprise/training-api/
- Signed program agreement/API documentation overrides this pack.

### Intervals.icu

- Public API materials describe API-key/OAuth access, activity files/data, wellness, planned workouts, webhooks, and external IDs.
- Sources:
  - https://www.intervals.icu/features/open-api/
  - https://www.intervals.icu/api-terms/
- Review upstream-provider restrictions before using Garmin-originated data.

## Scientific/safety governance inputs

These are starting references, not an exhaustive evidence review:

- IOC 2023 REDs consensus: https://bjsm.bmj.com/content/57/17/1073
- ACSM progression models in resistance training (classic position stand): https://pubmed.ncbi.nlm.nih.gov/19204579/

Before public release, qualified reviewers must approve the actual rules, templates, nutrition content, red flags, and population limitations. Do not convert a single paper/position stand into universal policy.

## Privacy/security inputs

- European Commission legal grounds for personal-data processing: https://commission.europa.eu/law/law-topic/data-protection/information-business-and-organisations/legal-grounds-processing-data_en
- OWASP GenAI/LLM Top 10 2026: https://genai.owasp.org/top-10-for-llm-applications-2026/

A public EU product needs jurisdiction-specific legal advice, DPIA/records/processors/terms/privacy review, and technical validation. This pack is not certification.

## Architecture assumptions requiring confirmation

- Initial audience is adult self-coached athletes; minors/dependent profiles are out of MVP.
- Supabase/OIDC, PostgreSQL, Redis, and S3-compatible storage are acceptable starting components.
- The user wants one codebase for personal and public profiles.
- Hosted AI is not required initially; no-AI and BYOK are prioritized.
- Garmin Business approval is not guaranteed and may affect the public launch schedule.
- Metric models and thresholds will be reviewed and versioned; examples are not clinical or universal truths.
- English is the first content language; localization architecture is included, but translations need review.

## Review ledger template

| Area | Owner | Reviewer | Version | Reviewed | Next review | Status |
|---|---|---|---|---|---|---|
| Readiness safety | TBD | Medical/sports-science | v1 | — | — | Draft |
| Endurance templates | TBD | Qualified triathlon coach | v1 | — | — | Draft |
| Strength templates | TBD | Qualified S&C professional | v1 | — | — | Draft |
| Nutrition content | TBD | Sports dietitian | v1 | — | — | Draft |
| Privacy/DPIA | TBD | DPO/legal | v1 | — | — | Draft |
| Threat model | TBD | Security | v1 | — | — | Draft |
| Garmin contract | TBD | Legal/engineering | v1 | — | — | Draft |
| AI evaluations | TBD | Safety/ML/engineering | v1 | — | — | Draft |
