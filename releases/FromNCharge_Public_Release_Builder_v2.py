#!/usr/bin/env python3
"""Create a publication-oriented FromNCharge GitHub ZIP, never altering research files."""
from __future__ import annotations

import ast
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge').resolve()
STAMP = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')
OUT = ROOT / 'releases' / ('github_public_' + STAMP)
ZIP = ROOT / 'releases' / ('FromNCharge_GitHub_Public_' + STAMP + '.zip')
REPO = 'https://github.com/abscienceai/FromNCharge'
PROVENANCE = []
WARNINGS = []
RELATIVE_ROOT_SUBSTITUTIONS = []
HOME_PATH_REDACTIONS = []

# Exact model-level summaries, rather than entire raw or row-level result directories.
SUMMARY_CSV = [
    'stage19i_energy_threshold_screen.csv',
    'stage19l_seattle_holdout_paired_scenario_summary.csv',
    'stage19m_profile_soc_dwell_holdout_strata.csv',
    'stage19n_eta_quantile_margin_sensitivity.csv',
    'stage20f_london_mask_train_policy_selection.csv',
    'stage20f_london_holdout_policy_comparison.csv',
    'stage20g_london_unit_corrected_protected_policy.csv',
    'stage20h_london_full_survivor_mask_summary.csv',
    'stage20h_london_full_survivor_protected_policy.csv',
    'stage20i_london_five_selected_mask_profiles.csv',
    'stage20i_london_mask_profile_policy_scores.csv',
    'stage21b_berlin_joint_scenario_endpoint_audit.csv',
    'stage21b_sf_joint_scenario_endpoint_audit.csv',
    'stage21c_berlin_interaction_signs.csv',
    'stage21c_four_city_evidence_matrix.csv',
    'stage21c_sf_joint_scenario_class_counts.csv',
]
CRITICAL = {
    'src/validation/stage19n_robustness_and_clustering.py',
    'src/validation/stage20g_unit_corrected_protected_policy.py',
    'src/validation/stage20i_london_policy_explanation.py',
    'src/validation/stage21c_four_city_evidence.py',
    'results/tables/stage19n_seattle_false_safe_robustness_audit.json',
    'results/tables/stage20i_london_hybrid_policy_holdout_explanation_audit.json',
    'results/tables/stage21c_four_city_separate_estimands_evidence_audit.json',
    'results/tables/stage21c_four_city_evidence_matrix.csv',
}
SECRET_PATTERNS = [
    ('private key', re.compile(r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----', re.I)),
    ('AWS credential', re.compile(r'AKIA[0-9A-Z]{16}')),
    ('GitHub personal token', re.compile(r'\b(?:gh[pousr]_[A-Za-z0-9]{25,}|github_pat_[A-Za-z0-9_]{25,})\b')),
    ('assigned secret', re.compile(r'(?im)^\s*(?:api_key|access_token|secret_key|password|passwd)\s*[:=]\s*[\'\"][^\'\"\n]{8,}[\'\"]')),
]

def checksum(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()

def write(rel: str, data: str | bytes, *, original: Path | None = None, role: str = 'generated') -> None:
    path = OUT / rel
    if path.exists():
        raise RuntimeError('Duplicate destination: ' + rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = data.encode('utf-8') if isinstance(data, str) else data
    if len(payload) > 25_000_000:
        raise RuntimeError('File exceeds publication limit: ' + rel)
    path.write_bytes(payload)
    entry = {'path': rel, 'sha256': checksum(payload), 'size_bytes': len(payload), 'role': role}
    if original is not None:
        entry['source_path'] = original.relative_to(ROOT).as_posix()
        entry['source_sha256'] = checksum(original.read_bytes())
        entry['modified_for_portability'] = entry['source_sha256'] != entry['sha256']
    PROVENANCE.append(entry)

def copy_source(path: Path, *, text_mode: bool = False, role: str) -> None:
    if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(ROOT):
        raise RuntimeError('Unsafe or missing source path: ' + str(path))
    rel = path.relative_to(ROOT).as_posix()
    raw = path.read_bytes()
    if text_mode:
        try:
            original = raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            raise RuntimeError('Source is not UTF-8 text: ' + rel)
        # Replace only the known research-server root. Never modify project originals.
        updated = original.replace(str(ROOT), '.')
        if updated != original:
            RELATIVE_ROOT_SUBSTITUTIONS.append(rel)
        # An additional hard-coded user-home path may refer to an older local
        # data source, rather than this research root. Redact the login name
        # ONLY in the PUBLIC COPY; do not claim such source is now runnable.
        # Keep the remainder of its path so users can recognize the dependency.
        extra_home = re.compile(r'(?<![A-Za-z0-9_])/home/[A-Za-z0-9_.-]+(?=/|\b)')
        updated, nred = extra_home.subn('__REDACTED_LOCAL_HOME__', updated)
        if nred:
            HOME_PATH_REDACTIONS.append({'path': rel, 'occurrences': nred})
            WARNINGS.append(f'Local home path redacted in {rel} ({nred} reference(s)); check before attempting to run that stage')
        raw = updated.encode('utf-8')
    write(rel, raw, original=path, role=role)

def inspect_csv_header(p: Path) -> None:
    with p.open('r', encoding='utf-8-sig', newline='') as f:
        headers = next(csv.reader(f), [])
    risky = [name for name in headers if re.search(
        r'(?i)(?:^|_)(?:incident_id|patient|email|phone|address|latitude|longitude|mobilisation_id|call_number)(?:$|_)', name
    )]
    if risky:
        raise RuntimeError(f'Potential row-level/private columns in {p.name}: {risky}')

def scan_staged() -> None:
    problems = []
    for p in OUT.rglob('*'):
        if not p.is_file() or p.is_symlink():
            continue
        if p.suffix.lower() not in {'.py', '.json', '.md', '.txt', '.yml', '.yaml', '.toml', '.csv', '.cff'} and p.name not in {'requirements.txt', '.gitignore'}:
            continue
        contents = p.read_text(encoding='utf-8', errors='replace')
        for label, pattern in SECRET_PATTERNS:
            if pattern.search(contents):
                problems.append(f'{p.relative_to(OUT)}: {label}')
        # Private absolute home paths must not be present in public files.
        if re.search(r'/home/[A-Za-z0-9_.-]+/', contents):
            problems.append(f'{p.relative_to(OUT)}: absolute home path')
        if re.search(r'(?i)\b(?:\.env|id_rsa|id_ed25519)\b', p.name):
            problems.append(f'{p.relative_to(OUT)}: sensitive filename')
    if problems:
        (ROOT / 'releases' / ('PUBLIC_SECURITY_REVIEW_' + STAMP + '.txt')).write_text(
            '\n'.join(problems) + '\n', encoding='utf-8')
        raise RuntimeError('Potentially private data found; ZIP withheld:\n' + '\n'.join(problems[:30]))

def markdown_table(rows: list[tuple[str, str]]) -> str:
    return '\n'.join(f'| `{name}` | {description} |' for name, description in rows)

README = '''# FromNCharge

**From nominal charging power to mission-usable energy: counterfactual evidence from four cities**

FromNCharge is the research-code and selected-evidence companion to a study of mission-specific energy and directed-road accessibility for hypothetical electric emergency-response operations. Historical dispatch demand, public charger-location registers and **independent measured charging sessions** are combined with explicit physical and operational assumptions. It does **not** report observed mission completion by an electric emergency fleet, live charging availability or realized disaster failures.

## Research question

When historical emergency dispatches, directed road geometry and short-duration measured charging energy are considered together, which road, charging-site and allocation constraints limit mission or reserve feasibility? The four case studies test different links of this mechanism; their endpoints and denominators are **not pooled**.

## Four city-specific outcomes

| Case study | Conditional outcome | Study scope / interpretation |
|---|---|---|
| London | Station–incident pair feasibility under pre-mission charging, capacity limits and alternative assignment policies | 16,480 validated 2025 pairs; 3,096 October–December holdout pairs. In 24,192 paired one-versus-two-port comparisons, 184 showed decreased feasibility under reassignment; these involved changes in charger-location assignment. |
| Seattle | Charge-essential conditional model completion after a dispatch, with measured 15-minute charging-energy envelopes | Fixed 1,024-incident pilot, split 512/512 into training/holdout. Outcomes are repeated scenario decisions, not 1,024 independent electric-vehicle tests. |
| San Francisco | Reserve-safe access to registered DC-source location proxies | 101 selected 2025 incidents across 119 combined road/site-loss scenarios (12,019 repeated incident-scenario cells). This is not an overall city-wide emergency response rate. |
| Berlin | Excess directed road-network node inaccessibility under combined road and registered rapid-charging-location removals | 35 combined scenarios and 18 interaction contrasts. This is a *graph accessibility* outcome, **not** mission completion. |

The manuscript reports 8,058 reserve violations and 246 reserve-safe routes across the 12,019 San Francisco cells; for Berlin, 14 of 18 interactions had positive additional accessibility loss and four were zero. These are model-derived counts with repeated scenarios, not independent field observations. See `docs/MANUSCRIPT_EVIDENCE.md`.

## Evidence levels and critical boundaries

1. **Observed:** historical dispatch and station records (when available), charger registry snapshots and independent EV charging power measurements.
2. **Derived:** directional shortest-path geometry, selection and linkage of charging windows, source-audited cohort and count tables.
3. **Counterfactual:** hypothetical vehicle parameters, SOC, reserve requirements, station/charger assignment, port capacity, assumed charging conversion efficiency, and road/charger location removals.
4. **Not observed:** real emergency-electric-vehicle telemetry, live connector suitability/uptime, actual fleet mission success, real-time outage propagation or field validation of a disaster response.

Measured 15-minute energy envelopes come from EPFL charging-station **AC input** measurements and KIT AC sessions. Battery-delivered energy is modelled using stated conversion-efficiency assumptions; it is not measured emergency-EV battery telemetry. Data vintages differ (notably 2025 dispatch demand versus 2026 charger registries).

## Repository map

- `src/`: the project's original research Python files, covering ingestion, city networks, charging-energy modelling, scenario simulations, independent validations and figure construction. Original-vs-export SHA256 hashes are recorded.
- `tools/`: research support scripts, plus `verify_release.py` for offline package integrity checks.
- `configs/`: source study configuration; historical status flags are **not** assertions of current scientific readiness.
- `results/tables/`: curated aggregate/scenario-level results and audit records, **not** raw dispatch or charging-session time series.
- `results/figures/`: available scientific PDF figure exports.
- `docs/`: data-source guidance, evidence-to-code map, provenance, limitations and reproduction instructions.
- `provenance/`: per-file source/export checksums and the release-wide SHA256 inventory.
- `environment/`: detected source-server package versions, when obtainable.

## Quick integrity check (no data download required)

```bash
python3 tools/verify_release.py
python3 -m compileall -q src tools
```

Passing the integrity check verifies that the **release files are internally consistent**. It does not reproduce model results or independently validate the science.

## Reproducing scientific results

Original raw input files and intermediate directed-road databases are **not redistributed**. For a full replay, retrieve licensed datasets, match their source snapshots and SHA256 identifiers, prepare the directed routing graphs and verified charging windows, and execute the relevant source-stage scripts in dependency order. Many source-stage scripts were developed for the original server layout and include pre-existing audit locks. Some paths were changed to repository-relative strings during export; the full list and both hashes are in `provenance/file_manifest.json`. No claim is made that a fresh clone can reproduce every reported number with a single command. See `docs/REPRODUCIBILITY.md` and `docs/RESULTS_INDEX.md`.

## Data availability and licensing

See `docs/DATA_ACCESS.md` for providers and conditions. The providers retain copyright and licensing control over their own datasets. No dataset is relicensed by releasing this code. **A code license has not yet been selected**; contact the author for permission where applicable. Do not interpret the absence of a license as permission to redistribute or modify code.

## Manuscript and citation

The associated manuscript is being finalized in English; the current Turkish draft is intentionally not included in this code release. Cite the manuscript once its bibliographic details become available. Use the repository link in the meantime: https://github.com/abscienceai/FromNCharge

**Researcher:** Alper Bingöl, Department of Physics, İnönü University, Türkiye.
'''

DATA = '''# Data sources, snapshots and redistribution boundaries

The repository contains **no raw incident record collections, charging-session measurements, multi-gigabyte OSM extracts, routing SQLite databases or live charging-service records**. Obtain inputs independently, preserve provider attribution and verify the exact source release, collection date, usage terms and SHA256 hashes. Several analytic steps require original historical snapshots that may have changed since acquisition.

| Source family | Public provider or entry point | Scientific role / caution |
|---|---|---|
| London incident/mobilisation | [London Fire Brigade data](https://data.london.gov.uk/) | 2025 historical dispatch demand, not emergency-EV telemetry |
| Seattle Fire 911 calls | [Seattle Open Data, kzjm-xkqj](https://data.seattle.gov/resource/kzjm-xkqj) | Fixed pilot based on dispatch records; station origin may be modelled |
| San Francisco Fire/EMS | [SF Open Data, nuek-vuh3](https://data.sfgov.org/d/nuek-vuh3) | Selected 2025 dispatch geometries, not fleet-wide electric success rate |
| Berlin fire service aggregates | [Berliner Feuerwehr open data](https://github.com/Berliner-Feuerwehr/BF-Open-Data) | Aggregated incident activity, not event-level vehicle outcomes |
| London charging-location records | [Transport for London](https://api.tfl.gov.uk/) | 2026 location/capacity proxies, not verified live service |
| US DC charger inventories | [Alternative Fuels Data Center](https://afdc.energy.gov/) | 2026 geospatial snapshots; registered sources are not necessarily available |
| Berlin registered charging points | [Bundesnetzagentur](https://www.bundesnetzagentur.de/DE/Fachthemen/ElektrizitaetundGas/E-Mobilitaet/start.html) | Registry-level fast-charge locations, not live connector operation |
| Measured DC charging station | [EPFL Level-3 charging dataset](https://github.com/DESL-EPFL/Level-3-EV-charging-dataset) | Independent AC-input charging-power sessions |
| Measured LF/HF charging | KIT dataset; exact local acquisition metadata under `data/raw/energy/kit/` on the research server | Independent measured AC data; validate individual dataset terms |
| Directed road networks | [OpenStreetMap](https://www.openstreetmap.org/copyright) | OSM-derived graph geometry; attribution and ODbL obligations apply where relevant |

Do not publicly redistribute raw provider data without reviewing the individual licence, collection agreement and disclosure risk. Named places or public coordinates in a government source do not prove that every derived event-level row is unrestricted for redistribution. See the manuscript for research-specific eligibility and unit rules.
'''

EVIDENCE = '''# Manuscript evidence and distinct estimands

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
'''

REPRO = '''# Reproducibility and computational contract

## Scope of this release

This is a **broad source-and-selected-evidence release**, rather than the old 15-script minimal release. It includes the available original `src/` Python research stages (unless explicitly excluded and recorded), `tools/`, source configuration, available figure PDFs, selected *aggregate/scenario-level* result tables, and the recorded audit JSONs from substantive modelling stages. Large/raw/case-level inputs are omitted. The package builder is intentionally read-only with respect to original research files.

## What can be checked immediately

```bash
python3 tools/verify_release.py
python3 -m compileall -q src tools
```

This verifies stage/package integrity and Python parsing only. It does not claim experimental re-execution. Python package versions in `environment/research_server_packages.json` are captured from the source machine when available; the pinned `requirements.txt` is an indicative subset of installed scientific dependencies, not a container image or formally solved lockfile.

## Requirements for computational replication

1. Obtain the exact LFB, Seattle, SF, Berlin, AFDC, TfL, BNetzA, OSM, EPFL and KIT provider versions under their terms. Preserve checksums and access/collection dates.
2. Restore the research input tree under `data/raw/` and the derived preprocessing artifacts under `data/processed/`. Repository-relative replacements do not create the missing datasets or SQLite schemas.
3. Run `src/ingestion/` preparation and graph-related `src/cities/` stages, then measured-energy source checks in `src/validation/` before model scenarios.
4. Reconstruct and verify London 2025 identities/routes and training/holdout split, Seattle 512/512 fixed pilot, SF selected H-profile events and 119 scenarios, and Berlin charging-registry/road-node matching.
5. Run only the model stages relevant to each manuscript endpoint. Check stage-specific model contracts, random seeds, capacity constraints, power clipping, source session linkage, SOC and reserve assumptions against the corresponding audits.
6. Re-evaluate aggregated outputs and compare them to the checked result tables. Include manuscript-vs-output denominator checks and preserve source/export SHA256 provenance for debugging.

## Core lineage by outcome

| Outcome | Source family | Validation family |
|---|---|---|
| London | `src/cities/stage10*`, `src/simulation/stage14*`, `stage15*`, `stage16*` | `src/validation/stage16*`, `stage20*` |
| Seattle | `src/simulation/stage18*` | `src/validation/stage18*`, `stage19*` |
| San Francisco | `src/simulation/stage17*` | `src/validation/stage17*`, `stage21*` |
| Berlin | `src/simulation/stage18x*`, `stage18y*` | `src/validation/stage18w*`, `stage18z*`, `stage18aa*`, `stage21*` |
| Charging source identity and windows | `src/ingestion/stage09*`, `src/simulation/stage13*` | `src/validation/stage09*`, `stage18q*`, `stage19a*`–`stage19h*` |

## Source fidelity

`provenance/file_manifest.json` records **both** the exact source-file SHA256 and the exported-file SHA256 for each copied file. Original scripts are not edited. Some research-server absolute-root string literals have been changed to `.` in exported copies to avoid disclosing local paths; this can affect script expectations, embedded hash locks and working-directory semantics. Always run from the repository root, and inspect the original vs exported hashes before making numerical reproducibility claims. **No source-stage script is described as fully portable unless independently executed and verified.**

## Local source-path anonymization

The public release builder anonymizes absolute user-home references that do
not belong to the known research root. See `docs/LOCAL_PATH_REDACTIONS.md`
for affected files. The placeholder is **not** a runnable local path and must
be configured using appropriate source data before any experiment is rerun.
Original-to-exported SHA256 differences are recorded in the manifest.

## Missing data and limitations

Excluding provider datasets and intermediate road graphs necessarily prevents one-command independent reproduction from an empty clone. Third-party licensing, historical snapshot availability, large compute/memory requirements and code-level stage ordering can restrict replication. Even a successful replay would validate the implementation under its modelling assumptions, not actual electric emergency-fleet operations.
'''

VERIFY = '''#!/usr/bin/env python3
"""Offline integrity check for the public FromNCharge source/evidence release."""
from pathlib import Path
import hashlib, json, sys
ROOT = Path(__file__).resolve().parents[1]
manifest = json.loads((ROOT / 'provenance/file_manifest.json').read_text(encoding='utf-8'))
bad = []
for item in manifest['files']:
    p = ROOT / item['path']
    if not p.is_file():
        bad.append('missing: ' + item['path'])
    elif hashlib.sha256(p.read_bytes()).hexdigest() != item['sha256']:
        bad.append('sha256 mismatch: ' + item['path'])
for rel in manifest['critical_files']:
    if not (ROOT / rel).is_file():
        bad.append('critical file missing: ' + rel)
# Check the independent release checksum inventory, including the manifest itself.
sums_file = ROOT / 'provenance/SHA256SUMS.txt'
if sums_file.exists():
    for line in sums_file.read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        digest, sep, rel = line.partition('  ')
        if not sep:
            bad.append('malformed checksum entry: ' + line[:100])
            continue
        file = ROOT / rel
        if not file.is_file() or hashlib.sha256(file.read_bytes()).hexdigest() != digest:
            bad.append('release checksum mismatch: ' + rel)
else:
    bad.append('missing SHA256SUMS.txt')
print('Expected files:', len(manifest['files']))
print('Exported source path substitutions:', len(manifest['root_substitutions']))
if bad:
    print('CHECK FAILED')
    print('\\n'.join(bad))
    sys.exit(1)
print('CHECK PASSED: files and critical artifacts match the manifest.')
print('Scientific model reruns and independent field validation: NOT PERFORMED.')
'''

GITIGNORE = '''# Experimental source data and server-only artifacts
data/raw/
data/processed/
data/interim/
.venv/
venv/
__pycache__/
*.py[cod]
.pytest_cache/
.mypy_cache/
.ipynb_checkpoints/
.env
.env.*
!.env.example
*.pem
*.key
*.p12
*.pfx
*.sqlite
*.sqlite3
*.pbf
*.parquet
*.xlsx
*.zip
*.log
*.tmp
*.bak
releases/
results/logs/
results/code_backups/
'''


def environment_capture() -> None:
    venv_python = ROOT / '.venv/bin/python'
    python = str(venv_python) if venv_python.exists() else sys.executable
    info = {'capture_interpreter': 'project_virtual_environment' if venv_python.exists() else 'builder_python',
            'capture_status': 'unavailable', 'packages': {}}
    try:
        cmd = [python, '-m', 'pip', 'list', '--format=json']
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=35, check=True)
        installed = {p['name'].lower(): p['version'] for p in json.loads(out.stdout)}
        wanted = ['numpy','pandas','scipy','networkx','matplotlib','openpyxl',
                  'pyarrow','duckdb','osmnx','requests','geopandas','shapely','pyproj',
                  'scikit-learn','plotly','pytz','tqdm']
        info['packages'] = {p:installed[p] for p in wanted if p in installed}
        info['capture_status'] = 'recorded'
    except Exception as exc:
        WARNINGS.append('Package capture unavailable: ' + type(exc).__name__)
    write('environment/research_server_packages.json', json.dumps(info, indent=2) + '\n')
    lines = [
        '# Versions observed in the research environment, when capture was available.',
        '# This is not a complete dependency lock or proof of fresh-clone execution.',
    ] + [f'{k}=={v}' for k,v in sorted(info['packages'].items())]
    write('requirements.txt', '\n'.join(lines) + '\n')


def main() -> None:
    if not (ROOT / 'src').is_dir():
        raise RuntimeError('Expected original project root not found: ' + str(ROOT))
    OUT.mkdir(parents=True, exist_ok=False)

    for folder in ('src', 'tools'):
        for p in sorted((ROOT / folder).rglob('*.py')):
            if '__pycache__' in p.parts or p.is_symlink():
                continue
            copy_source(p, text_mode=True, role='research-code')

    for p in sorted((ROOT / 'configs').glob('*.json')):
        copy_source(p, text_mode=True, role='historical-config')

    # Selected audit JSONs from research Stages 14-21; exclude checkpoint subtrees.
    tabledir = ROOT / 'results/tables'
    count_audits = 0
    for p in sorted(tabledir.glob('*.json')):
        if re.match(r'^stage(?:1[4-9]|20|21)', p.name) and (
            p.name.endswith(('_audit.json', '_contract.json', '_gate.json', '_preflight.json'))
        ):
            copy_source(p, text_mode=True, role='scientific-audit')
            count_audits += 1

    for name in SUMMARY_CSV:
        p = tabledir / name
        if not p.is_file():
            WARNINGS.append('Selected summary missing: ' + name)
            continue
        inspect_csv_header(p)
        copy_source(p, role='selected-model-summary')

    figs = sorted((ROOT / 'results/figures').glob('*.pdf'))
    for p in figs:
        copy_source(p, role='scientific-figure')
    if len(figs) < 8:
        raise RuntimeError('Figure gate: expected at least eight PDF figures, found ' + str(len(figs)))

    write('README.md', README)
    write('docs/DATA_ACCESS.md', DATA)
    write('docs/REPRODUCIBILITY.md', REPRO)
    write('docs/MANUSCRIPT_EVIDENCE.md', EVIDENCE)
    write('tools/verify_release.py', VERIFY)
    write('.gitignore', GITIGNORE)
    write('CITATION.cff', '''cff-version: 1.2.0
message: "Please cite the associated manuscript when its bibliographic information becomes available."
title: "FromNCharge: Mission-energy feasibility and charging infrastructure resilience"
authors:
  - family-names: "Bingöl"
    given-names: "Alper"
repository-code: "https://github.com/abscienceai/FromNCharge"
''')
    environment_capture()

    code_index = ['# Original research code index', '', 'This inventory lists included source files without claiming all stages are required by the final manuscript.', '']
    grouped = {}
    for e in PROVENANCE:
        if e['role'] == 'research-code' and e['path'].startswith('src/'):
            grouped.setdefault(str(Path(e['path']).parent), []).append(e['path'])
    for dirname, files in sorted(grouped.items()):
        code_index.extend(['## ' + dirname, ''])
        code_index.extend('- `' + p + '`' for p in sorted(files))
        code_index.append('')
    write('docs/CODE_INDEX.md', '\n'.join(code_index) + '\n')
    res_index = ['# Selected evidence / figure index', '', 'All files listed here are exported from the project. Refer to source and export SHA256 hashes in `provenance/file_manifest.json`.', '',
                 '## Selected results', '']
    res_index.extend('- `' + e['path'] + '` (' + str(e['size_bytes']) + ' bytes; ' + e['role'] + ')' for e in PROVENANCE if e['path'].startswith('results/tables/'))
    res_index.extend(['', '## Available PDF figures', ''])
    res_index.extend('- `' + e['path'] + '`' for e in PROVENANCE if e['role'] == 'scientific-figure')
    write('docs/RESULTS_INDEX.md', '\n'.join(res_index) + '\n')

    redaction_notes = [
        '# Local path redactions in public source copies', '',
        'The builder replaced the known research-server project root with `.` '
        'and anonymized any additional absolute Linux user-home prefix as '
        '`__REDACTED_LOCAL_HOME__`. These changes affect **only exported copies**, '
        'not the research server originals.', '',
        'The placeholder is intentionally **not a functioning file path**. '
        'Any affected script needs manual data-path configuration and fresh '
        'scientific replay before it can be claimed reproducible.', '',
        'The `provenance/file_manifest.json` records original and exported '
        'SHA256 values, as well as which files were altered.', '',
        '## Additional home-prefix redactions', '',
    ]
    if HOME_PATH_REDACTIONS:
        redaction_notes += [f'- `{e["path"]}`: {e["occurrences"]} occurrence(s)' for e in HOME_PATH_REDACTIONS]
    else:
        redaction_notes += ['None found.']
    write('docs/LOCAL_PATH_REDACTIONS.md', '\n'.join(redaction_notes) + '\n')

    found = {e['path'] for e in PROVENANCE}
    missing = sorted(CRITICAL - found)
    if missing:
        raise RuntimeError('Critical evidence gate FAILED; no ZIP: ' + ', '.join(missing))

    # Verify that every exported Python module at least parses.
    parse_errors = []
    for p in OUT.rglob('*.py'):
        try:
            ast.parse(p.read_text(encoding='utf-8'), filename=p.name)
        except (SyntaxError, UnicodeError) as exc:
            parse_errors.append(str(p.relative_to(OUT)) + ': ' + str(exc))
    if parse_errors:
        raise RuntimeError('Python syntax gate FAILED:\n' + '\n'.join(parse_errors[:20]))

    scan_staged()
    manifest = {
        'project': 'FromNCharge', 'repository': REPO,
        'release_created_utc': datetime.now(timezone.utc).isoformat(),
        'scope': 'public source, selected aggregate results, audits and figures; no raw datasets',
        'files': sorted(PROVENANCE, key=lambda e: e['path']),
        'critical_files': sorted(CRITICAL),
        'root_substitutions': sorted(RELATIVE_ROOT_SUBSTITUTIONS),
        'other_home_path_redactions': HOME_PATH_REDACTIONS,
        'warnings': WARNINGS,
        'validation': {'syntax': 'passed', 'external_input_replay': 'not performed', 'field_validation': 'not performed'}
    }
    manifest_content = json.dumps(manifest, ensure_ascii=False, indent=2) + '\n'
    path = OUT / 'provenance/file_manifest.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(manifest_content, encoding='utf-8')
    # SHA256SUMS covers every release file except itself to avoid recursion.
    file_paths = sorted(p for p in OUT.rglob('*') if p.is_file())
    sums = ''.join(checksum(p.read_bytes()) + '  ' + p.relative_to(OUT).as_posix() + '\n' for p in file_paths)
    (OUT / 'provenance/SHA256SUMS.txt').write_text(sums, encoding='utf-8')

    with zipfile.ZipFile(ZIP, mode='x', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for p in sorted(p for p in OUT.rglob('*') if p.is_file()):
            zf.write(p, arcname=p.relative_to(OUT).as_posix())
    with zipfile.ZipFile(ZIP, 'r') as zf:
        if zf.testzip() is not None:
            raise RuntimeError('ZIP verification failed')
    verifier = subprocess.run([sys.executable, str(OUT / 'tools/verify_release.py')], capture_output=True, text=True)
    if verifier.returncode:
        raise RuntimeError('Release integrity validation failed: ' + verifier.stdout + verifier.stderr)

    roles = Counter(e['role'] for e in PROVENANCE)
    print('\n' + '='*72)
    print('FROMNCHARGE PUBLIC RELEASE CREATED / RESEARCH ORIGINALS UNCHANGED')
    print('ZIP:', ZIP)
    print('UNPACKED:', OUT)
    print('ZIP bytes:', ZIP.stat().st_size)
    for kind, n in sorted(roles.items()):
        print(f'  {kind}: {n}')
    print('All exported code modules parsed: YES')
    print('All critical outputs included: YES')
    print('Offline package integrity check: PASSED')
    print('Project-root substitutions in staged source:', len(RELATIVE_ROOT_SUBSTITUTIONS))
    print('Other local-home path redactions:', sum(e['occurrences'] for e in HOME_PATH_REDACTIONS))
    print('Research reproductions executed: NO')
    print('Manual pre-publication privacy/licensing review: REQUIRED')
    for warning in WARNINGS:
        print('WARNING:', warning)
    print('Run locally: python3 ' + str(OUT / 'tools/verify_release.py'))
    print('='*72)

if __name__ == '__main__':
    main()
