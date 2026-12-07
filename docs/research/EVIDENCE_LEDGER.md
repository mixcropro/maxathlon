# Evidence Ledger (engine design inputs)

Retrieved 2026-12-07 with `tools/research` (PubMed E-utilities and web search). Every rule
or default built from these findings is **draft**: it still needs review by a qualified coach
or sports scientist (see SOURCES_AND_ASSUMPTIONS). Defaults are configurable, versioned
parameters, never universal laws.

| ID | Finding (summary of abstract conclusion) | Source | Engine decision |
|---|---|---|---|
| EV-01 | Concurrent training causes small interference with lower-body strength gains in males, not in females. Only untrained (not trained) endurance athletes showed blunted VO2max gains. | Sports Med 2024, PMID 37847373 | Strength stays in the plan for trained athletes. Interference handled by **placement/spacing**, not by removing strength. |
| EV-02 | Concurrent training improves aerobic and strength outcomes in recreational athletes. Order made no relevant difference; strength-first may favour strength/hypertrophy. | Sports Med 2026 umbrella review, PMID 41762427 | Same-day order follows the athlete's **priority discipline** (hybrid preference). Not a hard rule. |
| EV-03 | Heavy (near-maximal) resistance training may beat plyometrics for improving running economy and time-trial performance. Longer interventions work better. | Sports Med Open 2022, PMID 36370207; Sports Med 2017, PMID 27497600 | Trained lifters may keep heavy, low-rep lower-body work in base/build. Plyometrics are optional and eligibility-gated. |
| EV-04 | In-season strength maintenance preserved strength gains and improved cycling performance; stopping strength training led to a rapid decline in elite cyclists. | EJAP 2010, PMID 20799042; IJSPP 2016, PMID 26641569 | Race-specific phase keeps **1 maintenance exposure/week** (low volume, high intensity, high RIR) rather than dropping strength. |
| EV-05 | Overuse-injury rate rose when a single run exceeded 110% of the longest run in the previous 30 days. | BJSM 2025, PMID 40623829 | Validator `RUN_SINGLE_SESSION_SPIKE`: flag a planned run > 1.10 × the longest run in the last 30 days. Warning, not diagnosis. |
| EV-06 | Novice runners increasing weekly distance > 30% over 2 weeks appeared more vulnerable to distance-related injuries (exploratory). | JOSPT 2014, PMID 25155475 | Weekly run-distance progression capped by an **athlete-specific bound** (novice default more conservative). No universal "10% rule". |
| EV-07 | A ~2-week taper with volume cut 41–60% (exponential), intensity maintained, maximized performance. | MSSE 2007 meta-analysis, PMID 17762369 | Default taper: 7–14 days by race distance, volume −40–60%, keep short intensity touches. Configurable. |
| EV-08 | HRV-guided training had a medium effect on submaximal markers but only a small, non-significant effect on performance/VO2peak; fewer non-responders. | JSAMS 2021, PMID 34489178 | HRV is **one** readiness signal, compared with a personal baseline. Never decisive alone. |
| EV-09 | In elite triathletes, the 7-day rolling ln rMSSD and its coefficient of variation trended down toward non-functional overreaching. | EJAP 2012, PMID 22367011 | Readiness uses a 7-day rolling ln rMSSD vs a personal 60-day baseline (median ± MAD-based band). A single-day value alone never triggers caution. |
| EV-10 | VO2max adaptations depend on performance level. Competitive athletes may benefit from a polarized intensity distribution, recreational athletes from a pyramidal one. | Sports Med 2025, PMID 39888556 | Default intensity distribution: **pyramidal** for recreational/intermediate, polarized option for advanced. Configurable archetype. |
| EV-11 | The ACWR has conceptual and statistical pitfalls; calls to dismiss it as an injury predictor. | IJSPP 2020, PMID 32502973; Sports Med 2021, PMID 33332011 | ACWR is not computed for decisions. CTL/ATL/TSB are shown as descriptive context only. |
| EV-12 | Nutrition and Athletic Performance (ACSM/AND/DC joint position). | MSSE 2016, PMID 26891166 | Nutrition calculator uses ranges from the joint position (daily carbohydrate by training demand, protein distribution, in-session carbohydrate by duration). Advises dietitian referral for individual plans. |
| EV-13 | ISSN protein position stand. | JISSN 2017, PMID 28642676 | Protein guidance as a range (g/kg/day) with per-meal distribution, labelled as general education. |
| EV-14 | Daniels running oxygen-cost equation VO2 = −4.60 + 0.182258·v + 0.000104·v² (v in m/min), with Daniels–Gilbert %VO2max sustainable-duration curve. | Daniels' Running Formula; calculators cross-checked via web search | `vdot_from_race` estimator (label: estimate; requires a maximal effort on a flat course). |

## Practitioner landscape (web search, untrusted)

Hybrid-athlete triathlon coaching (e.g. Scientific Triathlon, 220 Triathlon, Hybrid Endurance)
commonly uses 2–3 strength sessions in base, reduced in-season, and heavy lower body placed on
hard endurance days. This is consistent with EV-01 to EV-04. Marketing claims ("injury-proof")
are **not** encoded.
