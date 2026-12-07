# Product and Scope

## 1. Product statement

EnduranceOS is a self-coaching platform for triathlon and strength. It converts athlete goals, availability, equipment, training history, wellness, and subjective feedback into a versioned plan and explainable daily recommendations. A deterministic engine provides the baseline product; an optional LLM adds natural-language interaction and synthesis without becoming the source of truth.

## 2. One product, two launch profiles

### Profile A — Personal / invite-only

- Registration requires an invitation or owner allowlist.
- Owner can use Garmin Personal API for the owner’s own data only.
- Friends can use manual entry, FIT/TCX/GPX upload, Intervals.icu OAuth, or a Garmin Business connection when approved.
- Small-scale hosted deployment or self-hosting.
- Admin UI can be minimal but still uses tenant isolation and audit logs.
- BYOK can be enabled; hosted AI is off by default.

### Profile B — Public free

- Self-service registration with email verification, age gate, consent, rate limits, abuse controls, and support flows.
- Garmin Business Starter/Enterprise—not harvested Personal tokens—for multi-user integration.
- Free deterministic coaching has no LLM requirement.
- Optional BYOK per athlete. Hosted AI is a later, separately budgeted capability.
- Export, deletion, consent withdrawal, privacy notices, retention, incident response, and operational SLOs are launch gates.

A deployment setting controls registration and integrations:

```yaml
deployment_profile: personal | public
registration_mode: invite_only | open
ai_modes: [none, byok]        # hosted is later
integration_flags:
  fit_upload: true
  intervals_icu: true
  garmin_personal_owner_only: true
  garmin_business: false
```

## 3. Primary actors and permissions

| Actor | Capabilities |
|---|---|
| Athlete | Own profile, integrations, plan, workouts, feedback, recommendations, data export/delete |
| Inviter/owner | Invite/revoke members in personal deployment; cannot read health data without explicit athlete grant |
| Coach (future) | Read or propose changes for explicitly assigned athletes; cannot silently mutate plans |
| Support | Account metadata and integration status only by default; time-bound break-glass access is audited |
| System worker | Least-privilege processing for a specific athlete/job |
| AI runtime | Tool-mediated read and proposal access only; no direct database or credential access |

Relationships use grants, not implicit friendship. An athlete can grant `calendar:read`, `plan:comment`, or `plan:propose` to a coach/friend and revoke at any time.

## 4. User outcomes

1. **Today:** “What should I do, and why?”
2. **This week:** “Is the plan feasible and balanced across swim, bike, run, strength, and recovery?”
3. **After training:** “What did I execute, how did it compare, and what should change?”
4. **When life intervenes:** “Preserve the session objective within my time, equipment, pain, and recovery constraints.”
5. **Toward a race:** “Progress from general preparation to specific execution, taper, fueling practice, and logistics.”
6. **Without AI:** Receive the same core calculations, plan, guided substitutions, rules, and knowledge.
7. **With AI:** Ask open-ended questions grounded in traceable athlete data and receive structured, validated proposals.

## 5. Athlete onboarding

### Required

- Local time zone and units
- Date of birth/age bracket and age eligibility
- Training experience: beginner/intermediate/advanced, plus evidence fields
- Primary goal: finish/improve/compete/health
- Goal event(s), date, distance, priority A/B/C
- Weekly availability by day and time window
- Current frequency and recent volume by discipline
- Swim environment and skill confidence
- Bike type, indoor trainer, power meter, HR sensor
- Run access/surfaces and recent race/time trial if available
- Strength experience, equipment, gym access, movement restrictions
- Current pain/illness flag and injury history
- Consent selections and disclaimer acknowledgement

### Optional

- Height, mass, body composition trend
- FTP, LTHR, max HR, threshold pace, CSS, recent performances
- Work stress, sleep opportunity, travel pattern
- Nutrition preferences/allergies and sweat/fueling observations
- Menstrual-cycle data only via separate, granular, revocable consent
- Accessibility needs

### Classification

Classification is a transparent feature vector, not a hidden label. Each discipline may differ. Example: `overall=intermediate`, `swim=beginner`, `bike=advanced`, `run=intermediate`, `strength=novice`.

The engine stores evidence and confidence for each anchor. Unverified self-entered FTP is not equivalent to a recent protocol-derived estimate.

## 6. Core screens

### Dashboard

- Today’s workout cards including strength
- Readiness state: Green / Caution / Stop / Unknown, with contributing signals
- Data freshness badges
- Accepted/pending recommendations
- Short no-AI coaching observation
- Upcoming race and current phase
- Quick check-in: sleep quality, fatigue, motivation, soreness map, illness, time available

### Calendar

- Week/month views; planned, approved, completed, skipped, replaced
- Original vs current workout version
- Drag/move creates a proposal and runs validators
- Load preview and conflict warnings
- Structured details and export/push status

### Workout detail

- Purpose, prerequisites, duration, warm-up, steps, cool-down
- Targets by power/pace/HR/RPE with fallback hierarchy
- Fuel/hydration note when applicable
- Strength: exercise, sets, reps/time, load/RIR/RPE, rest, tempo, cues, substitutions
- Completion comparison, subjective feedback, provenance

### Guided coach (no AI)

Entry flows:

- I have less time
- I missed a workout
- I feel tired
- I have pain or illness symptoms
- Pool/gym/equipment is unavailable
- I need an indoor alternative
- Explain this session
- What should I eat before/during/after?
- How should I pace/fuel my race?

### AI coach

- Chat grounded in approved tools
- Shows sources such as workout dates and metric windows
- Explicitly labels facts, calculations, self-reports, and interpretations
- Proposal cards require validation/confirmation
- Usage/cost status for BYOK

### Progress

- Consistency and planned-vs-completed
- Discipline volume/frequency and intensity distribution
- Anchor trends with test provenance
- Aerobic efficiency/decoupling only on eligible sessions
- Strength adherence, volume by movement pattern, estimated load trends, pain substitutions
- Recovery/wellness trends with freshness and missing-data visibility

### Race hub

- Phase timeline, course profile import, weather placeholder until trusted feed is added
- Pacing ranges, not false precision
- Fueling rehearsal and race-day schedule
- Equipment, maintenance, travel, transitions, taper, emergency contacts
- Readiness summary without a magical single “race score”

### Settings/privacy

- Integrations, AI provider, permissions, consent, export, deletion
- Data retention and processing history
- Connected apps and revocation
- Security sessions and MFA

## 7. Functional requirements by capability

| Capability | Free deterministic | BYOK AI | Hosted AI later |
|---|---:|---:|---:|
| Onboarding/profile | Yes | Yes | Yes |
| Calendar and plan versions | Yes | Yes | Yes |
| Workout/strength library | Yes | Yes | Yes |
| Rules/readiness/substitution | Yes | Yes | Yes |
| Metrics and progress | Yes | Yes | Yes |
| Knowledge articles/guided flows | Yes | Yes | Yes |
| Open-ended grounded chat | No | Yes | Yes |
| Narrative weekly synthesis | Template | Yes | Yes |
| Image analysis | No | Provider-dependent | Provider-dependent |
| Direct calendar mutation by AI | Never | Never | Never |

## 8. Recommendation UX

Every material change answers:

- **What changed?** Original and proposed workout/plan fields.
- **Why?** Stable reason codes plus human explanation.
- **Evidence?** Freshness-tagged facts and calculations.
- **Impact?** Duration/load and affected future sessions.
- **Options?** Accept, reject, modify, or defer.
- **Confidence/uncertainty?** Known limitations and missing signals.

Reducing/canceling unsafe load may be surfaced as a safety action; adding load always requires confirmation.

## 9. Notifications

Events, not noisy cron spam:

- Morning check-in prompt at athlete-configured time
- Data-driven caution before the planned session
- Post-workout 15-second check-in
- Weekly review at selected time
- Integration failure or stale data
- Shoe/component mileage warning
- Upcoming race checklist milestones

Notification preferences are channel- and category-specific. Quiet hours and time zones are mandatory.

## 10. Non-goals for MVP

- Medical diagnosis, treatment, rehabilitation prescription, or emergency service
- Automated eating-disorder screening conclusions
- Precision bike fit from one image
- Full video biomechanics lab
- Social feed/leaderboard
- Marketplace or coach billing
- Native iOS/Android apps
- Real-time device control
- Proprietary universal readiness/fitness score

## 11. Product metrics

Measure usefulness and safety, not engagement alone:

- Onboarding completion
- Plan activation and weekly adherence
- Share of sessions modified for time/equipment/recovery
- Recommendation acceptance/rejection and reason
- Unknown/stale data rate
- Integration import success/deduplication rate
- Safety-rule trigger and correct escalation review
- Cross-tenant access violations (target: zero)
- Deterministic mode retention
- AI proposal schema-valid rate and policy rejection rate
- User-reported helpfulness and explanation clarity

Never optimize for training volume or streaks in a way that encourages unsafe behavior.

## 12. Launch acceptance

### Invite-only alpha

- Complete Epic 0–5 in the roadmap
- Manual/FIT data path; owner Garmin Personal optional
- 20+ golden athlete scenarios pass
- Export/delete and consent controls work
- Restore test completed
- No high/critical security findings

### Public beta

- Garmin Business approval/integration or clearly scoped alternative
- Open registration abuse controls and verified email
- DPIA/legal review, terms/privacy/disclaimer, subprocessors
- Support/admin access controls and incident runbook
- Load test, SLOs, backups, disaster recovery
- At least 100 golden scenarios including strength and red flags
- Independent sports-science review of shipped knowledge/rules