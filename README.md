# FromNCharge

### Charging availability is not mission feasibility.

**Research software and computational evidence for _Station-Level Feasibility Redistribution and Certified Assignment Limits in Electric Emergency Response_**

## Authors and affiliations

**Alper Bingöl**<sup>1,*</sup>, **Sikiru O. Ismail**<sup>2</sup>, **Mücahit Soylu**<sup>3</sup>, **Sunday T. Oyinbo**<sup>4</sup>

1. Department of Physics, Inonu University, Malatya 44280, Türkiye.
2. Department of Engineering, Centre for Engineering Research, School of Physics, Engineering and Computer Science, University of Hertfordshire, Hatfield AL10 9AB, England, United Kingdom.
3. Department of Software Engineering, Inonu University, Malatya 44280, Türkiye.
4. Department of Mechanical, Environmental, and Civil Engineering, Tarleton State University, Stephenville, TX 76402, United States.

<sup>*</sup> **Corresponding author:** Alper Bingöl ([alper1ton@gmail.com](mailto:alper1ton@gmail.com)).

[GitHub repository](https://github.com/abscienceai/FromNCharge) · [Data sources](docs/data_sources.md) · [Computational audit](results/audits/stage21y/stage21z_factorial_crosssolver_v2/)

## Research overview

An available charging station is not necessarily a feasible charging opportunity for an emergency-response vehicle. Mission feasibility also depends on directed road access, energy delivered during a short charging stop, battery reserves, port capacity, and the way charging opportunities are assigned across response stations.

**FromNCharge** is a retrospective, scenario-based computational framework for examining these coupled constraints. Its primary contribution is to quantify **station-level redistribution of modeled feasible emergency-response opportunities** and to test, with mathematical feasibility certificates, when simultaneous local gains and losses can or cannot be eliminated under explicitly stated assignment restrictions.

The study integrates historical response demand, charging measurements, charging-site inventories, directed road networks, and hypothetical infrastructure disruptions. It uses **four complementary city-specific analyses**. The software is intended for research, verification, and methodological extension.

## Study at a glance

| Study area | Research question | Principal analytical role |
|:--|:--|:--|
| **London (primary study)** | When does reassignment improve aggregate feasibility while reducing opportunities at individual stations? | Station-incident feasibility, road/site stress, capacity-constrained allocation, and ex-post optimization certificates. |
| **Seattle** | Can nominal charging energy label a mission feasible when measured-session energy would not? | Post-incident return feasibility and charging-energy threshold checks. |
| **San Francisco** | Is a charging site merely reachable, or reachable **while preserving battery reserve**? | Directed access and reserve-compatible DC charging opportunities. |
| **Berlin** | How do road-network and charging-site disruptions interact? | Directed connectivity to registered fast-charging proxies. |

For London, the route-computable 2025 analytical cohort contains **16,480 station-incident pairs**, representing **13,328 distinct incidents** across **101 stations**. The primary assignment split uses **13,384 January to September training pairs** and **3,096 October to December assessment pairs**. The latter comprise **2,440 distinct incidents**. These pair counts are not interchangeable with unique-incident counts.

The London primary experiment evaluates **1,024 modeled configurations** (32 directed-road masks crossed with charging-site loss, port-capacity, and vehicle-profile conditions). The same historical assessment pairs recur across conditions; configurations therefore are **not independent emergency events**. The 2025 demand and 2026 charging-location snapshots are combined as a **retrospective counterfactual**.

## Analytical framework

The workflow joins five distinct analytical layers:

1. **Directed accessibility:** outward and return routes are evaluated separately on road networks with specified link-removal masks.
2. **Measured charging energy:** 15-minute energy envelopes are derived from EPFL DC and KIT AC measurement records under hypothetical power caps and an explicit charging-efficiency assumption.
3. **Mission and reserve feasibility:** modeled vehicle energy demand, charging opportunities, auxiliary loads, and battery thresholds determine whether a station-incident opportunity is feasible.
4. **Capacity-constrained assignment:** eligible station, charging-site, and time-slot decisions respect station exclusivity and the modeled number of charging ports.
5. **Conditional feasibility certification:** optimization tests whether a non-mixed station outcome exists without violating the declared training-gain and completion-cost restrictions.

The primary London grid uses hypothetical vehicle envelopes and a **physical-nonnegativity** energy bound. A stronger *reserve-at-every-leg* condition is examined in separate sensitivities. The manuscript and Supplementary Material define each city's energy and assignment calculations in full.

## Principal computational result: when is redistribution unavoidable?

Of the **1,024 London configurations**, **206** exhibit simultaneous positive and negative station-level feasibility changes under the standard reassignment. For each of these 206 initially mixed configurations, an **all-valid-edge, ex-post** assignment audit evaluates two alternative feasibility problems:

- **`NO_LOSS`:** does there exist an eligible assignment with no station below its frozen-reference assessment gain?
- **`NO_GAIN`:** does there exist an eligible assignment with no station above its frozen-reference assessment gain?

A configuration is **conditionally unavoidable** only when **both** problems are proven infeasible. It is **avoidable** if at least one admits a valid non-mixed assignment. The test is conditional on the finite input matrices and the *joint* restrictions; it is **not** a claim that charger scarcity, by itself, causes the observed distribution.

Let $G(x)$ be training-period charging-feasibility gain and $G_{\mathrm{std}}$ the standard assignment's gain. The sensitivity analysis imposes

$$
\max(0,G_{\mathrm{std}}-\delta)\leq G(x)\leq G_{\mathrm{std}},
\qquad \delta\in\{0,1,2,5,10\}.
$$

The completion-cost limit is $C(x)\leq C_{\mathrm{std}}+\alpha M$, where $M=\max\{60,0.05|C_{\mathrm{std}}|\}$ and $\alpha\in\{1,2\}$. **The extra cost margin is doubled, not the entire completion-cost ceiling.** Physical eligibility and assignment-capacity restrictions remain fixed across the tested settings.

### Full-factorial cross-solver verification

The same stored model instances were evaluated with **SciPy/HiGHS** and **Google OR-Tools CP-SAT**:

**206 configurations × 5 gain tolerances × 2 cost margins × 2 sign constraints × 2 solvers = 8,240 direct solver tests.**

| Permitted training-gain shortfall | Unavoidable, original margin | Avoidable, original margin | Unavoidable, doubled margin | Avoidable, doubled margin |
|---:|---:|---:|---:|---:|
| 0 pairs | **152** | 54 | **152** | 54 |
| 1 pair | **112** | 94 | **112** | 94 |
| 2 pairs | **96** | 110 | **96** | 110 |
| 5 pairs | **63** | 143 | **63** | 143 |
| 10 pairs | **38** | 168 | **38** | 168 |

The recorded factorial audit reports **`PASS`**, with no unresolved classifications or cross-solver contradictions. Under the tested restrictions, allowing ten fewer training-feasible pairs reduces the count classified as unavoidable from **152 to 38**; doubling the *added* cost margin changes no classification in this grid. These are **within-model sensitivity findings**.

**What the certificates establish:** agreement of two optimization formulations on the same archived, finite feasibility problems. **What they do not establish:** independent dataset replication, the correctness of upstream source records, real-world charger availability, causal attribution to a single constraint, or deployment-safe dispatch decisions. The alternative assignments use assessment-period outcomes as *retrospective feasibility witnesses*, not information available when an actual dispatch decision would be made.

## Repository guide

The GitHub export is intentionally smaller than the complete server research workspace. The following paths correspond to the verified project inventory; the exact files present depend on the export manifest.

```text
FromNCharge/
├── README.md
├── src/                  Preprocessing, routing, simulation and audit code
│   ├── audits/           Optimization checks and cross-solver verification
│   └── figures/          Figure-generation utilities, where exported
├── configs/              Study configuration
├── docs/                 Data-source and methodological notes
├── tools/                Utility scripts
├── figures/              Manuscript and supplementary vector figures
├── results/              Included tables, diagnostics and audit records
│   └── audits/stage21y/
│       └── stage21z_factorial_crosssolver_v2/
│           ├── summary.json
│           ├── smoke_summary.json
│           └── case_001.json ... case_206.json
├── releases/             Historical research-release artifacts, if exported
├── SHA256SUMS.txt        Exported-file checksums
└── EXPORT_EXCLUSIONS.tsv Files omitted from the export
```

**Key factorial audit artifacts**

| File or directory | Purpose |
|:--|:--|
| [`src/audits/stage21z_factorial_direct_v2.py`](src/audits/stage21z_factorial_direct_v2.py) | Direct HiGHS and CP-SAT sensitivity audit. |
| [`results/audits/stage21y/stage21z_factorial_crosssolver_v2/summary.json`](results/audits/stage21y/stage21z_factorial_crosssolver_v2/summary.json) | Aggregate audit status, counts, and provenance hashes. |
| `results/audits/stage21y/stage21z_factorial_crosssolver_v2/case_001.json` … `case_206.json` | Per-instance, per-setting solver outcomes. |
| `results/audits/stage21y/` | Earlier MILP certificates, fixed inputs and other verification records, subject to export selection. |
| `figures/` | Vector figures used to communicate the study's computational results. |

The root `README.md` is maintained separately from the generated ZIP. The exported **`SHA256SUMS.txt`** and **`EXPORT_EXCLUSIONS.tsv`** are part of the release documentation; consult them before assuming a file is included.

## Verify the released results

From the extracted repository root, verify checksums **if the manifest is present**:

```bash
sha256sum -c SHA256SUMS.txt
```

The following check uses only Python's standard library; it inspects the recorded audit rather than rerunning the optimizers:

```bash
python3 - <<'PY'
import json
from pathlib import Path

p = Path('results/audits/stage21y/stage21z_factorial_crosssolver_v2')
s = json.loads((p / 'summary.json').read_text())
assert (s['status'], s['cases'], s['direct_solver_tests']) == ('PASS', 206, 8240)
assert len(list(p.glob('case_[0-9][0-9][0-9].json'))) == 206
for i in range(1, 207):
    case = json.loads((p / f'case_{i:03d}.json').read_text())
    assert len(case['scenarios']) == 10
    for sc in case['scenarios'].values():
        assert sc['class'] in ('UNAVOIDABLE', 'AVOIDABLE')
        assert set(sc['tests']) == {'NO_LOSS', 'NO_GAIN'}
print('Recorded factorial audit: PASS (206 instances; 8,240 solver tests)')
PY
```

**Recomputing** the experiment, rather than checking recorded JSON results, additionally requires the relevant saved input matrices, upstream model state, compatible solver versions, and processing dependencies. Research dependencies include Python 3, NumPy, SciPy/HiGHS and OR-Tools CP-SAT; routing, data processing, and plotting stages use additional libraries. Some legacy scripts may contain host-specific paths. Consult the scripts and provenance notes for stage-specific execution requirements.

## Source data and licensing

Original downloaded provider datasets in the server's `data/raw/` are **not redistributed** in the GitHub-ready export. Some large processed SQLite databases, large result tables, and files requiring privacy review are also omitted; see `EXPORT_EXCLUSIONS.tsv`. Omission from the public ZIP does **not** mean those datasets were unused in the research.

| Data layer | Original provider or source |
|:--|:--|
| London emergency-response demand | [London Fire Brigade mobilisation records](https://data.london.gov.uk/dataset/london-fire-brigade-mobilisation-records-24r65) and [incident records](https://data.london.gov.uk/dataset/london-fire-brigade-incident-records-em8xy) |
| London registered rapid-charging geography | [Greater London Authority / Transport for London GIS layer](https://gis.london.gov.uk/arcgis/rest/services/apps/Air_Quality_map_service_01/MapServer/14) |
| DC charging measurements | [EPFL DESL Level 3 EV charging dataset](https://github.com/DESL-EPFL/Level-3-EV-charging-dataset) |
| AC charging measurements | [KIT charging-behaviour dataset, Zenodo](https://doi.org/10.5281/zenodo.17866847) |
| Seattle emergency-response demand | [Seattle Real Time Fire 911 Calls](https://data.seattle.gov/Public-Safety/Seattle-Real-Time-Fire-911-Calls/kzjm-xkqj) |
| San Francisco emergency-response demand | [DataSF Fire and EMS Dispatched Calls for Service](https://data.sf.gov/d/nuek-vuh3) |
| US charging-location records | [U.S. DOE Alternative Fuels Data Center](https://afdc.energy.gov/data_download) |
| Directed road geometry | [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) |
| Berlin response / charging geography | [Berliner Feuerwehr open-data materials](https://github.com/Berliner-Feuerwehr/BF-Open-Data) and [Bundesnetzagentur charging register](https://www.bundesnetzagentur.de/DE/Fachthemen/ElektrizitaetundGas/E-Mobilitaet/Ladesaeulenkarte/start.html) |

These sources differ in their recording units, dates, licensing provisions and filtering criteria. Obtain source versions directly from their providers, respect required attribution and redistribution terms, and use the manuscript's methods and `docs/data_sources.md` for local data-selection details. Data access and derived-data redistribution should be evaluated separately, especially for record-level emergency-response extracts.

## Scope, interpretation and responsible use

- **Counterfactual rather than operational:** hypothetical failures and charging assumptions are controlled experiments, not observed emergency outcomes.
- **Model envelopes rather than fleet specifications:** energy consumption, battery size, charging efficiency and reserve thresholds require validation against actual emergency vehicles and use patterns.
- **Scenario dependence:** extreme charging-site removal (including 90% loss) is a stress-test boundary, not an estimated real-world outage probability.
- **Repeated records:** model configurations share incidents, routes and masks; scenario counts should not be used as independent event sample sizes.
- **Conditional certificates:** solver infeasibility applies only to the declared finite assignment and cost/gain restrictions. It does not isolate a single physical cause or guarantee future outcomes.
- **No live validation:** the study does not use synchronized emergency-vehicle telemetry or live charger-operational data.

For the precise estimands, equations, uncertainty treatment, model assumptions, authorship and declarations, the manuscript and Supplementary Material take precedence over this repository summary.


## Research use and contact

For scientific questions or collaboration, contact the **corresponding author, Alper Bingöl**, at [alper1ton@gmail.com](mailto:alper1ton@gmail.com). For redistribution of code and derivative data, consult repository license files (if added) and the original providers' terms. **The presence of a public repository alone does not create permission to relicense third-party data.**
