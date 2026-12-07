# Coaching-team review (2026-12-07)

The app is meant to act like a coaching team. This review looks at it through each
specialist's eyes: what they need from the athlete, what the app does with it, and what is
still missing. "Used" means the answer changes the coaching, not just that it's stored.

## Physio / medical screening

| Need | Status |
|---|---|
| Pre-exercise health screening (heart, chest pain, dizziness, chronic disease, medication, bone/joint, pregnancy, supervision) | **Done.** Any "yes" without confirmed clearance holds all intensity (easy/steady only), adds a dashboard note, and no field tests are suggested. |
| Red-flag symptoms during training (chest pain, fainting, neurological, severe illness, sharp pain with altered gait, bone stress) | **Done.** Daily check-in → stop + escalation text; cannot be overridden by AI or plan. |
| Medication affecting heart rate | **Done.** Heart-rate targets and HR-based execution checks switched off; power/pace/RPE used. |
| Current pain areas | **Done.** Strength avoids loading them; lower-limb pain pauses running (bike instead) with assessment advice. |
| Injury history | Stored and given to the coach; **not yet** used to pre-emptively adjust exercise choice. |
| Age gate | **Done.** 18+ checkbox at sign-up and birth-year check at onboarding. |
| Return-to-training after illness/injury protocol | **Gap.** Readiness stops training but there's no graded return plan yet. |

## Head coach (endurance)

| Need | Status |
|---|---|
| Classification per discipline, years of training, races done | Done (levels drive templates and intensity; years/races are context). |
| Can't swim continuously yet | **Done.** Forces the beginner swim progression. |
| Start from current, tolerated volume; individual progression; recovery weeks; taper | Done. |
| Adaptive progression (hold volume after a tough week) | Done. |
| Lifestyle load (sleep < 7 h, stress ≥ 4/5, shift work) | **Done.** Slower progression with an explanation. |
| Preferred long-session day | **Done.** |
| Field tests (FTP, 30-min run, CSS) and result entry → zones | **Done.** Suggested when missing/stale and cleared; results become measured benchmarks. |
| Zones overview | **Done** (power, HR from threshold or estimated max HR, run paces, swim paces). |
| Planned vs done recognition from Garmin, execution verdict | Done. |
| Session RPE after training | **Done.** Feeds training load; gym sessions without Garmin are logged when marked done. |
| B/C races, multi-race season | **Gap.** One goal race per plan. |
| Course profile / weather-adjusted pacing | **Gap** (needs trusted data sources). |

## Strength coach

| Need | Status |
|---|---|
| Experience, years, priority vs endurance, sessions/week | Done. |
| Known lifts (5RM) for starting loads | **Done** for squat/deadlift/bench families. |
| Double progression, deloads, substitutions, interference with key runs | Done. |
| Exercise demo media | **Gap** (cues only). |

## Nutritionist

| Need | Status |
|---|---|
| Body mass, daily carbohydrate/protein by training load | Done. |
| Diet pattern, allergies, gut sensitivity, salty sweat, caffeine habit, body goal | **Done.** Personal notes on the nutrition page; practised carbohydrate intake sets the race fuelling plan. |
| REDs warning signs (incl. cycle irregularity) | **Done.** Dashboard note and referral; never a weight-loss prescription. |
| Meal plans / food logging | Not planned (out of scope by design; refer to a dietitian). |

## Recovery / lifestyle and psychology

| Need | Status |
|---|---|
| Daily check-in, HRV/RHR/sleep baselines | Done. |
| Typical sleep, work type, stress, travel | **Done** (progression and coach context). |
| Motivation ("why"), coaching tone and detail | **Done** (AI coach uses them). |
| Cycle-symptom logging in check-ins | **Gap**: opt-in flag is stored, but symptom logging isn't built yet. |

## Still to do (ranked)

1. Graded return-to-training plan after illness/injury stops.
2. B/C races and multi-race seasons.
3. Injury history → pre-emptive exercise choices (e.g. extra calf work after Achilles history).
4. Cycle-symptom logging (opt-in).
5. Qualified review of all workouts, rules and nutrition content (launch gate).
