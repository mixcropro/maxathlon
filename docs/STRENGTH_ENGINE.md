# Strength and Gym Programming Engine

## 1. Role in the product

Strength is a first-class discipline, not a note attached to triathlon training. The module plans, displays, records, progresses, substitutes, and analyzes gym/home sessions while respecting swim/bike/run priorities.

Primary aims:

- tissue capacity and durability
- maximal strength and neuromuscular qualities appropriate to the athlete
- movement competency and unilateral control
- sport-relevant force production
- maintenance during race-specific blocks
- return-to-training constraints supplied by qualified professionals

It is not an automated rehabilitation clinician, bodybuilding contest coach, or maximal-lift testing app.

## 2. Onboarding fields

- Strength training age: none, novice, intermediate, advanced
- Technique confidence by movement pattern
- Gym access and session windows
- Equipment inventory: bodyweight, bands, dumbbells, kettlebells, barbell/plates, rack, bench, cables, machines, trap bar, med balls, pull-up bar
- Current/recent loads only when known with method/date
- Restrictions and professional instructions
- History of back/joint/tendon/bone issues
- Exercise dislikes/preferences
- Primary purpose: general health, durability, strength, power, body composition support, maintenance
- Maximum realistic sessions/week and duration

The system must not prescribe loaded high-skill lifts to an untrained athlete without a learning progression.

## 3. Exercise taxonomy

Each exercise is tagged across independent dimensions:

- movement patterns: squat/knee dominant, hinge/hip dominant, horizontal push/pull, vertical push/pull, carry, calf/ankle, trunk anti-extension/rotation/lateral flexion, rotation, shoulder/scapular, foot/intrinsic, plyometric
- modality/equipment
- unilateral/bilateral
- open/closed chain
- primary/secondary muscles
- skill/coordination level
- axial load, grip demand, impact, eccentric demand, local fatigue, systemic fatigue
- range-of-motion variants
- caution/contraindication tags by body area and symptom pattern
- triathlon relevance tags (aero-position tolerance, scapular control, single-leg force, calf/soleus capacity)
- regression/progression relationships

Tags support filtering; they do not replace individual assessment.

## 4. Session architecture

A normal session has:

1. Readiness/symptom check
2. General warm-up (brief, purposeful)
3. Movement preparation/ramp sets
4. Primary strength movement(s)
5. Secondary/unilateral movement(s)
6. Pull/push balance as appropriate
7. Calf/foot/shoulder/trunk durability accessories
8. Optional low-volume power before heavy strength when suitable
9. Cool-down or mobility only when it serves a need

Each prescription shows:

- purpose
- exercise and substitution button
- warm-up sets and working sets
- repetitions or duration
- load basis and target RIR/RPE
- rest interval
- tempo only when it matters
- technique cues and stop criteria
- equipment and estimated session duration

## 5. Phase model

### Onboarding / technique / anatomical adaptation

- 1–2 sessions/week
- simple patterns, low/moderate load, controlled range, generous RIR
- learn logging, bracing, setup, and symptom response
- avoid high eccentric novelty near important runs

### General preparation / base

- usually 2 sessions/week when schedule/recovery allows
- progressive strength across major patterns
- accessories target individual durability needs
- optional low-dose jumps/throws only with suitable history

### Build

- maintain or continue targeted strength with reduced accessory volume
- protect quality endurance sessions
- avoid chasing soreness or gym PRs

### Race-specific / peak

- 1–2 short maintenance exposures depending on athlete
- low volume, adequate intensity for trained athletes, minimal novelty
- remove fatiguing accessories/plyometrics when they impair key work

### Taper/race week

- individualized short neural/technique exposure or omit
- no damaging/new lifts
- schedule far enough from race to preserve freshness

### Transition/off-season

- recover first, then address broader strength goals and movement variety

Phase labels select templates; the engine still considers training age, injury state, and endurance load.

## 6. Placement and concurrent-training rules

Hard constraints and soft preferences are distinct.

### Default preferences

- Pair demanding lower-body strength with an existing hard endurance day when tolerated, preserving easier days (“hard days hard”).
- If same day, perform the priority discipline first; separate by several hours when practical.
- Avoid heavy/eccentric lower-body work shortly before key run intervals, long run, race, or technique-sensitive session.
- Place upper-body/scapular strength so it does not compromise key swim quality.
- Long ride/brick and heavy lower body need individualized spacing.
- New exercises create more soreness risk and require conservative placement.

Six-to-eight-hour separation can be a useful operational preference, not a universal safety law. If life only allows back-to-back sessions, reduce volume and order by priority.

### Placement score

Candidate slot score:

```text
safety eligibility (pass/fail)
+ objective priority match
+ recovery spacing
+ same-day consolidation benefit
+ equipment/access
+ athlete preference/adherence
- interference risk
- novelty/eccentric risk
- travel/time conflict
```

The trace explains why a slot was chosen.

## 7. Template families

Minimum reviewed library:

- novice full-body A/B (bodyweight/bands, dumbbells, machine, barbell variants)
- endurance athlete full-body base
- lower-body strength + trunk
- upper/scapular + trunk
- short 20–30-minute maintenance
- travel/no-gym
- swim durability
- bike force/posture durability
- run/calf/soleus/foot durability
- masters athlete conservative onset
- power introduction and maintenance for eligible athletes
- mobility/preparation session distinct from strength load

Do not label generic strength work as injury prevention with certainty.

## 8. Starting-load logic

Priority: technique and repetitions in reserve.

1. If recent, reliable successful load exists for the exact exercise/variant, derive a conservative working load from it.
2. If only an estimated 1RM/training max exists and the athlete is experienced, use a conservative percentage range plus RIR cap.
3. If exercise/athlete is new, use an unloaded/light familiarization set and target RIR; no automated 1RM test.
4. Bodyweight exercises use regression/assistance/range/tempo before external load.
5. Stop set when technique degrades, target RIR is exceeded, or concerning pain occurs.

The engine may estimate e1RM for trend using a versioned formula only from suitable sets, but it must label it estimated and avoid high-rep/noisy sets.

## 9. Progression algorithms

### Double progression (default)

For a prescription such as 3 × 6–8 at 2–3 RIR:

- Keep load while building reps within range with acceptable technique/RIR.
- When all work sets reach top reps for the configured number of exposures, increase by smallest practical increment.
- If equipment jump is too large, add reps/set only within template bounds or choose a harder variant.
- After load increase, return toward lower rep bound.

### Session-by-session decision

```text
if hard-stop symptom -> stop/substitute/escalate
elif readiness caution or major endurance load -> reduce sets/load or use maintenance
elif all sets exceed target effort/technique poor -> regress load/variant
elif all sets meet top range at target RIR for N exposures -> progress
else -> repeat and learn
```

### Volume progression

Change one primary variable at a time: skill/range, reps, load, sets, density—not all simultaneously. Cap weekly hard sets by template, training age, and endurance phase. There is no universal optimal set count in the engine.

### Deload

Triggered by planned mesocycle context or repeated performance/recovery signals, not a rigid calendar alone. Reduce volume first; trained athletes may keep some intensity with fewer sets if safe.

## 10. Readiness modifications

- **Green:** perform prescribed session.
- **Caution—general fatigue:** remove last accessory sets, lower load, increase RIR, or use short maintenance.
- **Caution—localized soreness:** filter affected patterns; substitute only if alternative is symptom-neutral and appropriate.
- **Stop:** no loaded alternative for red-flag pain/illness; follow escalation.
- **Unknown:** conservative familiar session with symptom/RPE monitoring or request check-in.

Do not use “pain-free” from one warm-up set to clear a known professional restriction.

## 11. Substitution graph

A valid substitution preserves the session’s goal while satisfying equipment and restriction filters.

Examples (conditional, not universal):

- barbell back squat → goblet squat, leg press, split squat depending on goal/restrictions
- conventional deadlift → trap-bar deadlift, RDL, hip thrust depending on hinge/axial-load needs
- pull-up → assisted pull-up, pulldown, band pulldown
- bench press → dumbbell press, push-up, machine press
- standing calf raise → seated/bent-knee variant only if the intended muscle emphasis is acceptable

Algorithm:

1. Remove candidates with incompatible caution tags/equipment/skill.
2. Match primary pattern and goal.
3. Match unilateral/systemic/eccentric demand appropriate to day.
4. Prefer familiar exercises.
5. Present top 2–3 with what changes.
6. Require user confirmation for material goal change.

The system never suggests an exercise purely because the same muscle is listed.

## 12. Plyometrics and power

Eligibility requires adequate training history, symptom-free readiness, appropriate surface/equipment, and low enough current impact load. Start with low contacts/simple landing and submaximal intent; progress complexity/volume separately. Do not place novel plyometrics near key run/race. Masters/beginner status is not an automatic exclusion but demands conservative individualization.

Olympic lift variants are not required. Jumps, throws, kettlebell or simple ballistic options may provide lower-skill alternatives when reviewed.

## 13. Mobility

Mobility is goal- and restriction-specific. The app distinguishes:

- warm-up dynamic preparation
- range-of-motion skill/control
- recovery/relaxation preference
- clinician-directed mobility

It does not prescribe broad static stretching as a cure or chase arbitrary symmetry. Long static stretching immediately before maximal/power work is not the default.

## 14. Performance logging

Per set: actual load/reps/time, RPE or RIR (choose one primary UI), pain 0–10 and location when present, technique flag, notes. Quick logging copies prior set but requires confirmation.

Derived views:

- adherence by session and movement pattern
- working-load/e1RM trend with confidence
- volume/load trend by exercise/pattern
- repeated pain/substitution pattern
- interference signal: endurance-quality decline after strength, treated as hypothesis

Do not compare machine weights across different equipment as equivalent.

## 15. Strength load in overall planning

Strength is represented by:

- scheduled duration
- session RPE load when reported
- hard sets by pattern
- systemic/eccentric/impact demand categories
- novelty score
- proximity to key endurance work

It should not be naively converted to cycling TSS. Weekly planner uses separate dimensions and a combined fatigue heuristic with explicit versioning.

## 16. Safety rules

Stop or seek qualified assessment according to severity for acute sharp pain, suspected bone/joint injury, neurological symptoms, loss of function, severe swelling, chest pain, fainting, or unusual severe breathlessness. No automatic return-to-lift protocol after surgery, fracture, pregnancy/postpartum complication, cardiac condition, or clinician restriction.

The application may implement a conservative traffic-light check but does not diagnose tissue injury. Tendon isometrics/heavy-slow resistance or rehabilitation protocols are content only when prescribed/reviewed for the individual; they are not generic automatic substitutions.

## 17. Example prescription object

```json
{
  "sessionPurpose": "base_full_body_strength",
  "estimatedMinutes": 45,
  "exercises": [
    {
      "exerciseKey": "goblet_squat",
      "order": 1,
      "warmupSets": [{"reps": 8, "loadInstruction": "light"}],
      "workSets": 3,
      "repRange": [6, 8],
      "targetRIR": [2, 3],
      "restSeconds": [120, 180],
      "stopCriteria": ["sharp_pain", "technique_breakdown"],
      "allowedSubstitutionGroup": "knee_dominant_base_v1"
    }
  ]
}
```

All fields validate against the workout schema. Athlete-facing cues come from approved exercise content.

## 18. Acceptance scenarios

1. Novice with dumbbells only receives a teachable full-body plan, no 1RM test.
2. Advanced athlete in base gets two strength exposures placed around key endurance work.
3. Race-week plan removes novel/eccentric volume.
4. Gym closure yields equipment-compatible substitutions preserving purpose.
5. Sharp knee pain blocks squat/lunge alternatives rather than playing “exercise roulette.”
6. Failed top-range sets do not trigger load progression.
7. Successful repeated exposures progress by available equipment increment.
8. Heavy lower-body session moved before key run is rejected or adjusted.
9. Strength plan remains useful with no LLM key.
10. AI-proposed exercise is rejected if missing from reviewed catalog or incompatible with restrictions.

## 19. Evidence governance

Use reviewed sources such as current consensus/position statements and qualified practitioners. The classic ACSM progression position stand is a useful foundation, not a complete 2026 product policy. Every template names reviewer, population, limitations, and review date.