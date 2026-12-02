# Manuscript evidence and distinct estimands

This document maps the manuscript's main inference boundaries to code and selected results; values below are **reported manuscript/model values**, not fresh independent replications executed by this release builder.

## London — pre-mission charging and policy response

- Historical analytical set: 16,480 validated station–incident pairs; 13,328 unique incidents; 101 stations. January–September training and October–December holdout (3,096 station–incident pairs) are separate time cohorts.
- In 24,192 paired model comparisons of one versus two ports, **184 cases had lower conditional feasibility** when the allocation was recalculated. The decrease coincided with charger-location reassignment.
- A protected second-port policy preserves first-port allocations by design, preventing negative differences relative to its frozen one-port baseline. This monotonicity is **structural**, not independent evidence of operational superiority.
- The training-selected hybrid reduced adverse holdout configurations from 70 to 32 and increased the aggregated model feasibility score by 30 compared with the selected reference as described in the manuscript. These are repeated configuration-level scores, not field event counts.
- Relevant source stages: `stage14*`, `stage15*`, `stage16*` and `stage20*`; selected audited model outputs are under `results/tables/`.

## Seattle — conditional charging-dependent completion

- Fixed pilot: 1,024 historical 2025 incidents, 512 training and 512 holdout; scenarios repeat the same holdout cases under model stressors.
- Measured 15-minute envelopes and assumed conversion efficiency affect nominal-versus-measured false-safe classifications. False-safe decisions were concentrated in two holdout incidents in the reported model comparison.
- Do not interpret repeated scenario cells as independent dispatched electric vehicles. Relevant stages: `stage18*` and `stage19*`.

## San Francisco — reserve-safe access to DC proxies

- The reported scope is 101 **selected** H-profile energy-deficit incidents and 119 infrastructure scenarios, yielding **12,019 repeated cells**.
- The manuscript reports **8,058 reserve violations** and **246 reserve-safe routes** over these cells, defined under modelled directionality and a stated reserve threshold.
- Charger-location records are geographic proxies, not measured live site uptime or connector compatibility. Relevant stages: `stage17*` and `stage21*`.

## Berlin — directed graph accessibility

- Registry includes 694 fast-charging-source records; 693 match nearest road nodes within 150 m under the reported preprocessing rule.
- The selected combined scenario analysis contains 35 scenarios. Across 18 interaction contrasts, 14 had positive and four zero *additional directed node-accessibility loss*.
- The endpoint is graph-node access, **not** emergency-mission completion. Relevant stages: `stage18*` and `stage21*`.

## Measured charging source interpretation

EPFL source: 1,878 recorded sessions, of which 1,650 supplied usable uninterrupted 15-minute windows for the cited London envelope. KIT comparison: 18 qualifying 900-second windows. These meter-side AC input observations must not be presented as measured emergency-fleet battery delivery. Clip power at the model cap, integrate using source sampling intervals, and apply explicitly assumed battery conversion efficiency where required.

## Repeated observations and uncertainty

Do not pool city denominators. Mask repetitions, policy configurations and scenario variants are coupled counterfactual evaluations; they are not independent incident datasets. Source verification, idempotent counts and SHA256 audit checks support provenance; they do not substitute for prospective field validation.
