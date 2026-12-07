# Deterministic Coaching Engine

## 1. Scope and contract

The engine turns versioned inputs into versioned outputs:

```text
profile + goals/races + availability + constraints + equipment
+ plan history + completed activity + wellness + check-ins
+ active rule/formula/content versions
    -> assessments, plan/workout versions, recommendations, explanations
```

It does not diagnose, guarantee performance, infer health from one device metric, or let a language model override policy.

All functions are deterministic for the same input snapshot, clock, and version set. Save the input-reference manifest and engine version.

## 2. Decision hierarchy

Evaluate in this exact order:

1. **Emergency/red-flag hard stops**
2. **Illness, pain, professional restrictions, return-to-sport constraints**
3. **Athlete’s current structured report**
4. **Data sufficiency, quality, freshness, contradictions**
5. **Recovery trend and recent workload context**
6. **Plan progression and session objective**
7. **Goal/race specificity and priority**
8. **Preferences and optimization**

A lower layer cannot override a higher layer. A normal HRV value cannot clear sharp pain. Race week cannot clear chest pain. The trace records every evaluated layer, not just the winner.

## 3. Data state

For each required signal produce:

- value and unit
- source/provenance kind
- observed time and athlete-local date
- freshness state: `fresh`, `aging`, `stale`, `missing`
- quality: `complete`, `partial`, `estimated`, `conflicted`, `invalid`
- applicable baseline/version

Never coerce missing to zero. If minimum coverage is not met, readiness is `unknown` or driven by available safety signals only.

## 4. Intensity anchors and fallback order

Each workout carries target alternatives, not a single universal zone:

- **Swim:** verified CSS/critical pace → recent test/race pace → RPE and technique cues.
- **Bike:** verified FTP power → bike LTHR/HR zones → RPE/talk test.
- **Run:** threshold pace in suitable conditions → run LTHR → RPE/talk test.
- **Strength:** recent training max/e1RM where appropriate → prior successful load → RIR/RPE → technique-limited bodyweight.

Pace/HR can be invalidated by heat, altitude, terrain, cardiac drift, medication, sensor quality, or interval duration. The workout text explains which target has priority.

Zone definitions are versioned and named. Do not mix a 3-zone intensity-distribution model with a 5/7-zone workout model without conversion.

## 5. Workload metrics

Metrics are context, not oracles.

### Cycling load when power and a valid FTP are available

For duration in hours and normalized power `NP`:

```text
IF = NP / FTP
bike_load = duration_hours * IF^2 * 100
```

Store FTP version/age, NP algorithm version, pauses, and data coverage. If source TSS is imported, label it provider-derived; do not silently merge definitions.

### Running/swimming/HR load

Use separately versioned models (e.g., pace/threshold or HR impulse) and never compare raw points across models as identical. MVP may use session-RPE load universally:

```text
sRPE_load = session_duration_minutes * athlete_reported_RPE_0_to_10
```

This requires a post-session RPE and is tagged athlete-reported/calculated.

### EWMA fitness/fatigue indicators

For daily load `L_t` and time constant `tau`:

```text
k = 1 - exp(-1/tau)
EWMA_t = EWMA_(t-1) + k * (L_t - EWMA_(t-1))
```

Common configurable defaults may be 42 days for chronic and 7 days for acute, but labels must state formula/configuration. Form/TSB uses a documented convention such as previous-day chronic minus acute; never mix same-day conventions.

### ACWR

If implemented, display as descriptive acute/chronic context only. Do not map a ratio directly to injury probability or a universal safe zone.

### Aerobic decoupling

Eligible only for sufficiently steady, continuous endurance segments with good HR and power/pace coverage. Compute efficiency factor separately for comparable first/second halves after warm-up:

```text
EF_bike = power / HR
EF_run  = speed / HR
change_percent = (EF_second / EF_first - 1) * 100
```

Define sign and UI wording consistently. Hills, stops, heat, dehydration, intervals, sensor dropouts, caffeine, and fatigue are confounders. A threshold such as 5% may create a review flag, never a diagnosis.

## 6. Baselines

Use robust, personal baselines rather than population constants:

- Select eligible observations by source consistency and measurement conditions.
- Require configurable minimum count (for example, 10 valid observations in 21 days).
- Prefer median and median absolute deviation or an explicitly tested robust method.
- Detect device/source changes and start a bridging/recalibration state.
- Show the baseline window and coverage.
- Do not compare unlike HRV statistics (e.g., nightly device metric vs morning spot reading) as one series.

## 7. Readiness state machine

States: `green`, `caution`, `stop`, `unknown`.

### Hard-stop examples

- chest pain/pressure; syncope/fainting
- severe or unusual shortness of breath
- acute neurological symptoms
- sharp/localized pain with altered gait or inability to bear weight
- suspected bone stress pattern
- fever/systemic illness or professional restriction
- severe allergic reaction or other emergency indicators

Output: stop relevant/all exercise as appropriate, concise emergency/clinical escalation text, no alternative hard workout. The product must localize emergency language and not imply it monitors emergencies.

### Caution examples

- multiple unfavorable recovery trends with adequate data
- moderate soreness or pain without hard-stop features
- poor sleep plus high recent load
- incomplete recovery from previous key session
- substantial schedule/travel/heat stress

Output: preserve objective conservatively—reduce duration, remove intensity, switch to low-impact, technique/mobility, or rest; request clarifying check-in if signals conflict.

### Green

No safety override, sufficient fresh data or explicitly wellness-neutral context, and planned load fits progression. Green means “no detected reason to modify,” not proof of full recovery.

### Unknown

Insufficient/stale/conflicted data and no hard stop. Show what is missing. The user may proceed using RPE and symptoms with conservative guidance; do not render fake green.

## 8. Plan generation

### Inputs

Goal/race, days to event, discipline experience, current sustainable training, availability, preferred/rest days, equipment/access, anchors, injury restrictions, strength goal, recent adherence, plan risk tolerance.

### Algorithm

1. Validate goal date and minimum feasible preparation; surface infeasible expectations.
2. Classify each discipline and overall training age with evidence/confidence.
3. Choose a plan archetype and phase sequence; keep phase boundaries adjustable.
4. Establish starting weekly frequency/volume from recent tolerable history, not the user’s aspirational maximum.
5. Place immovable events, rest, travel, pool/gym access.
6. Place key race-specific sessions and long sessions with recovery spacing.
7. Place strength using the strength engine and concurrent-training constraints.
8. Fill supporting easy/technique sessions.
9. Select templates by purpose, level, duration, equipment, phase, and restrictions.
10. Scale templates within declared bounds; never arbitrarily truncate interval structure.
11. Run validators: time, frequency, intensity density, monotony, progression, recovery, conflict, equipment, injury, strength interference.
12. Calculate estimated load ranges and uncertainty.
13. Create immutable plan/workout versions and explanation codes.

### Periodization

Support configurable archetypes rather than enforcing one ideology:

- completion/beginner: consistency, technique, frequency, durability
- general pyramidal/polarized variants
- time-crunched variants with strict intensity-density checks
- advanced threshold-oriented blocks only with sufficient history, recovery, and review

Phases may include onboarding/testing, general preparation/base, build, race-specific/peak, taper, transition. Mesocycle loading and deloads are individualized by response/adherence, not hard-coded 3:1 for everyone.

### Weekly validation invariants

- At least one recovery opportunity; exact day/frequency is athlete-specific.
- No two high-impact run quality sessions adjacent unless an advanced reviewed plan explicitly allows it.
- Long run and heavy lower-body strength are not placed to create avoidable fatigue conflict.
- Beginner frequency and intensity progress conservatively.
- Added duration/load does not exceed configured athlete-specific progression bounds.
- Missed volume is not automatically redistributed.
- Availability total and each window are respected.
- Every workout has purpose, steps, target fallback, and equipment.
- Sessions > configured duration/intensity have fueling notes.

## 9. Workout template contract

Each template includes:

- stable ID/version, sport, purpose, level/phase applicability
- duration/distance and scaling range
- physiological/skill objective
- warm-up, main set, recovery, cool-down
- target hierarchy and RPE cues
- prerequisites and invalid conditions
- equipment/location
- estimated load range
- fueling/hydration guidance category
- substitutions preserving objective
- contraindication/caution tags
- evidence/reviewer/next review

Generated workouts are instances of templates, not unconstrained prose.

## 10. Completion and compliance

Match activity to planned workout using time overlap, sport, duration, step similarity, external ID, and athlete confirmation. Distinguish:

- completed as prescribed
- completed modified/approved
- partial
- different session
- skipped with reason
- not enough data

Compliance is multidimensional: completion, duration, purpose/intensity execution, and athlete response. Do not punish an athlete for following an approved reduced workout by comparing only with the original.

## 11. Substitution engine

### Common triggers

Time reduction, equipment/location unavailable, weather, travel, pain/illness, poor recovery, missed session, schedule collision.

### Process

1. Run safety hierarchy.
2. Identify original purpose and non-negotiable stimulus.
3. Determine available time/equipment and acceptable modalities.
4. Select candidate templates sharing purpose and compatible restrictions.
5. Score candidates: safety > purpose preservation > recovery impact > specificity > preference.
6. Validate downstream week; do not solve today by breaking tomorrow.
7. Produce recommendation with what/why/impact/options.

Examples:

- 90-min easy bike → 45-min easy bike: preserve aerobic purpose, do not “compensate” with threshold.
- Pool closed → swim cords/technique only if safe and suitable, or aerobic bike; explicitly state it is not equivalent swim-skill practice.
- Achilles concern → remove aggravating run; low-impact alternative only if symptom rules allow.
- Missed threshold session → usually skip or move only if spacing/load remains valid; never stack automatically.

## 12. Daily adaptation

Daily assessment may:

- keep as planned
- shorten volume
- remove/replace intensity
- replace modality
- switch to technique/mobility/recovery
- rest/stop and escalate

When modifying, protect the week’s priority structure. One cautious change should not trigger a cascade of extra load later.

## 13. Weekly review

Inputs: plan versions, completion status, load by discipline/model, intensity distribution, key-workout quality, wellness/check-ins, pain/illness, strength progression, schedule changes, race proximity.

Outputs:

- facts with exact windows
- achievements without hype
- missed/modified context
- adaptation signals and uncertainty
- next-week plan recommendation
- anchor/retest suggestions
- fueling/equipment reminders
- safety flags

The no-AI narrative uses templates populated from structured facts. AI may improve prose but not numbers or decisions.

## 14. Nutrition module boundaries

Provide planning calculators and education, not individualized medical nutrition therapy.

### Daily

- Estimate energy demand with uncertainty; do not present wearable calories as exact.
- Periodize carbohydrate bands by training demand and tolerance.
- Provide protein distribution guidance and meal timing as reviewed content.
- Flag persistent under-fueling indicators for qualified-professional discussion; do not diagnose REDs.

### During session

Rules use duration, intensity, environment, gut-training history, body size where appropriate, and prior tolerance. Prescriptions are ranges with rehearsal steps. High carbohydrate rates require progressive gut training; hydration avoids both dehydration and overdrinking.

### Race fueling

Create a versioned product/amount timeline from athlete-tested intake, course aid stations, carrying capacity, conditions, and estimated duration. New products/rates are rehearsed before race day. Allergies, diabetes, kidney/cardiac conditions, pregnancy, eating-disorder concerns, or clinician restrictions route out of generic calculation.

## 15. Heat, altitude, travel, and environment

MVP supports structured modifiers:

- heat/humidity: widen pace targets, prioritize RPE/HR context, hydration rehearsal, heat-acclimation education
- altitude: conservative intensity/pace and acclimatization notes
- poor air quality/extreme weather: indoor/cancel flow based on trusted external data once integrated
- travel/time zones: reduce load around disruption and preserve sleep opportunity

External environment data must include source/time/location and may be unavailable; never fabricate weather.

## 16. Race strategy

Inputs: race/course, athlete anchors and recent evidence, expected conditions, equipment, goal range, prior pacing/fueling tolerance.

Outputs are ranges and contingencies:

- swim effort/positioning/skill notes
- bike power/HR/RPE ranges, climbing/cornering/coasting rules, variability target as course-dependent
- run pacing by segment and conditions
- transition checklist
- fueling/hydration timeline
- failure contingencies (heat, GI distress, dropped bottle, power meter failure)

A future physics simulator must document CdA, Crr, mass, wind, drivetrain, and elevation assumptions; it is not an LLM calculation.

## 17. Equipment and maintenance

Track use from matched activities and manual confirmation. Alerts use configurable manufacturer/user intervals, not a universal replacement claim. Categories: shoes, tires, chain/lube/wax, brake pads, wetsuit, goggles, batteries, bike fit measurements. Maintenance alerts never infer mechanical safety solely from mileage.

## 18. Explanation codes

Stable codes drive templates and analytics, e.g.:

- `SAFETY_SHARP_PAIN`
- `DATA_HRV_STALE`
- `RECOVERY_MULTI_SIGNAL_CAUTION`
- `SCHEDULE_TIME_REDUCED`
- `PURPOSE_AEROBIC_PRESERVED`
- `MISSED_NO_MAKEUP`
- `STRENGTH_INTERFERENCE_AVOIDED`
- `ANCHOR_EXPIRED_USE_RPE`

Each code has athlete-facing text, technical detail, localization, severity, and version.

## 19. Pseudocode

```python
def assess_and_recommend(ctx, versions, now):
    data = resolve_inputs(ctx, now)
    safety = evaluate_safety(data, versions.rules)
    if safety.hard_stop:
        return stop_recommendation(safety, data.provenance)

    sufficiency = assess_data_sufficiency(data)
    subjective = evaluate_subjective(data)
    recovery = evaluate_recovery(data, sufficiency, versions.formulas)
    plan_fit = evaluate_planned_workout(ctx.workout, data, recovery)

    state = combine_with_priority(
        safety=safety,
        subjective=subjective,
        sufficiency=sufficiency,
        recovery=recovery,
        plan_fit=plan_fit,
    )
    draft = choose_action_preserving_objective(state, ctx)
    validated = validate_recommendation(draft, ctx, versions.policy)
    return persist_with_trace(validated, data.input_manifest, versions)
```

## 20. Scientific review

Before public release, a qualified endurance coach/sports scientist reviews formula semantics, template library, progression defaults, readiness messaging, strength integration, nutrition content, and red flags. Clinical content receives appropriate medical/dietetic review. Reviews have owners and expiry dates.