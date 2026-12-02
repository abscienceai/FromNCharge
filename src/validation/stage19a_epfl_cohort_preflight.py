#!/usr/bin/env python3
"""Stage 0.19A: EPFL cohort provenance and decision-study preregistration.

Read-only source inspection. No mission simulation or raw-data changes.
"""
import csv
import hashlib
import json
import os
import re
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge').resolve()
T = ROOT / 'results/tables'

AR = T / 'stage18ar_four_city_evidence_release_gate.json'
A14 = T / 'stage14c_energy_capacity_coupling_audit.json'
AJ = T / 'stage18aj_eta_robustness_independent_audit.json'

OUTPUT = T / 'stage19a_epfl_cohort_source_preflight.json'
PROTOCOL = (
    ROOT / 'results/reports/'
    'stage19a_preregistered_comparisons.md'
)

ENGINES = {
    'london': (
        'src/simulation/stage14c_energy_capacity.py',
        '0769ce92b2b7be6f7e5215cadf6dbf5b254137e353e42aaf18a53d41c4a24359'
    ),
    'seattle': (
        'src/simulation/stage18r_seattle_measured_window_completion.py',
        'fdd4ef1b8a661f5b0cf900f11a81d836e80fa5d7707198c1e9f41d6dae9b0021'
    )
}


def need(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def safe(relative):
    p = (ROOT / relative).resolve()
    need(
        p.is_relative_to(ROOT) and p.is_file(),
        'MISSING_OR_UNSAFE: ' + str(relative)
    )
    return p


def exact(relative, digest):
    p = safe(relative)
    need(
        sha(p) == digest,
        'SOURCE_SHA_MISMATCH: ' + str(relative)
    )
    return p


def once(path, payload):
    if path.exists():
        need(
            path.read_bytes() == payload,
            'REFUSE_DIFFERENT_EXISTING_OUTPUT: ' + str(path)
        )
        return 'IDENTICAL_REUSED'

    tmp = path.with_name(path.name + '.tmp')
    need(not tmp.exists(), 'TEMP_ALREADY_EXISTS')

    try:
        tmp.write_bytes(payload)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()

    return 'CREATED'


def source_lines(path):
    lines = path.read_text(encoding='utf-8').splitlines()
    pattern = re.compile(
        r'epfl|kit_ac|session|window|quantile|energy_15min',
        re.I
    )
    hits = [
        (i + 1, line.strip()[:140])
        for i, line in enumerate(lines)
        if pattern.search(line)
    ]
    return {
        'count': len(hits),
        'first_25': hits[:25]
    }


def candidates():
    """Find source filenames without reading large raw datasets."""
    found = []
    keys = (
        'epfl',
        'kit_',
        'session',
        'measurement_data',
        'stage09'
    )
    suffixes = {
        '.csv', '.json', '.parquet',
        '.xlsx', '.tsv', '.npz'
    }
    skip = {
        '.venv', '.git', '__pycache__', 'history',
        'node_modules', 'logs', 'release',
        'figures', 'venv', '.mypy_cache'
    }

    for parent, dirs, files in os.walk(ROOT):
        dirs[:] = sorted(
            d for d in dirs
            if d not in skip
            and not (Path(parent) / d).is_symlink()
        )

        for name in sorted(files):
            p = Path(parent) / name

            if (
                p.suffix.lower() not in suffixes
                or not any(k in name.lower() for k in keys)
                or p.is_symlink()
            ):
                continue

            if not p.resolve().is_relative_to(ROOT):
                continue

            found.append({
                'path': str(p.relative_to(ROOT)),
                'size_bytes': p.stat().st_size
            })

    return found[:80], len(found)


def main():
    print(
        '========== FROMNCHARGE STAGE 0.19A ==========',
        flush=True
    )

    ar = json.loads(AR.read_text(encoding='utf-8'))

    need(
        ar['status'] ==
        'FOUR_CITY_SCIENTIFIC_EVIDENCE_LOCKED_WITH_NONPOOLABLE_AND_HEURISTIC_LIMITATIONS',
        'STAGE18AR_NOT_LOCKED'
    )

    aj = json.loads(AJ.read_text(encoding='utf-8'))

    need(
        aj['status'] ==
        'SEATTLE_ETA_REPLAY_447_SESSION_PHYSICS_AND_2856_HOLDOUT_MULTI_METRIC_ROBUSTNESS_AUDITED',
        'STAGE18AJ_STATUS_CHANGED'
    )

    need(
        aj['holdout_cells'] == 2856
        and aj['strata'] == 120,
        'STAGE18AJ_GRID_CHANGED'
    )

    a = json.loads(A14.read_text(encoding='utf-8'))

    need(
        a['status'] ==
        'OPTIONAL_PRE_EVENT_ENERGY_CAPACITY_COUPLING_COMPLETED',
        'STAGE14C_STATUS_CHANGED'
    )

    source = exact(
        a['output_csv'],
        a['output_sha256']
    )

    engine_evidence = {}

    for city, (relative, digest) in ENGINES.items():
        p = exact(relative, digest)

        engine_evidence[city] = {
            'path': relative,
            'sha256': digest,
            'relevant_lines': source_lines(p)
        }

        print(
            'ENGINE_SOURCE_LOCKED:',
            city, digest,
            flush=True
        )

    counts = defaultdict(set)
    energies = defaultdict(set)
    nrows = 0

    with source.open(
        newline='',
        encoding='utf-8-sig'
    ) as f:
        rd = csv.DictReader(f)

        need(
            {
                'measured_charging_group',
                'measured_charging_sessions',
                'energy_quantile',
                'power_cap_kw',
                'ac_energy_15min_kwh'
            } <= set(rd.fieldnames or []),
            'STAGE14C_SCHEMA_CHANGED'
        )

        for row in rd:
            nrows += 1

            group = row['measured_charging_group']
            cap = Decimal(
                row['power_cap_kw']
            ).normalize()

            quantile = row['energy_quantile']
            energy = Decimal(
                row['ac_energy_15min_kwh']
            )

            need(
                energy >= 0,
                'NEGATIVE_CHARGING_ENERGY'
            )

            counts[group].add(
                int(row['measured_charging_sessions'])
            )

            energies[
                (group, str(cap), quantile)
            ].add(energy.normalize())

    need(
        nrows == 48384,
        'STAGE14C_ROWS_CHANGED'
    )

    need(
        dict(counts) == {
            'EPFL_ALL': {1650},
            'KIT_AC': {18}
        },
        'LONDON_SESSION_COUNTS_CHANGED'
    )

    need(
        len(energies) == 12
        and all(len(v) == 1 for v in energies.values()),
        'STAGE14C_ENERGY_GROUPING_CHANGED'
    )

    energy_summary = {
        f'{g}|{p}|{q}': str(next(iter(v)))
        for (g, p, q), v in sorted(energies.items())
    }

    found, total = candidates()

    print(
        'STAGE14C_ROWS_SHA_VERIFIED:',
        nrows, sha(source),
        flush=True
    )

    print(
        'LONDON_EPFL_ACCEPTED_SESSIONS: 1650',
        flush=True
    )
    print(
        'LONDON_KIT_ACCEPTED_SESSIONS: 18',
        flush=True
    )
    print(
        'SEATTLE_EPFL_ACCEPTED_UNIQUE_SESSION_MEDIANS_FROM_18AJ: 447',
        flush=True
    )

    print(
        'SOURCE_RELATED_FILE_CANDIDATES:',
        total,
        flush=True
    )

    for rec in found[:35]:
        print(
            'SOURCE_CANDIDATE:',
            rec['path'],
            'BYTES:', rec['size_bytes'],
            flush=True
        )

    for city, evidence in engine_evidence.items():
        selected = evidence['relevant_lines']

        print(
            'ENGINE_RELEVANT_LINES:',
            city,
            'COUNT:', selected['count'],
            flush=True
        )

        for number, line in selected['first_25']:
            print(
                f'  {city} L{number}: {line}',
                flush=True
            )

    protocol = """# FromNCharge Stage 0.19: Prespecified Comparisons

## Source reconciliation

1. Reconstruct EPFL session IDs, connectors, accepted
   15-minute windows and selection filters for London
   (n=1650) and Seattle (n=447).
2. Check source-level units, timestamps, measurement
   positions, and charging power-cap assumptions.
3. Where session identities permit, compute a
   common-session and common-window comparison.
4. If reliable linkage is impossible, report the
   non-identifiability rather than inventing overlap.

## Primary paired benchmark

- Hold task, road mask, site mask, charge duration,
  power cap, battery efficiency, reserve policy,
  and assignment fixed.
- Compare nominal meter energy = cap * 0.25 hours
  with measured-session energy under the same cap.
- Primary reversal: nominal model feasible but
  measured-energy model infeasible.
- Denominator: all eligible matched model cases.
  Also report the charge-required subset.
- These are counterfactual classifications,
  not observed emergency-EV outcomes.

## Negative controls

- Under an identical capped measurement and fixed
  model assumptions, measured energy cannot exceed
  nominal cap * 0.25 kWh.
- A measured-only feasible decision in that setting
  must be independently investigated.
- Repeat-mask cells and individual measured windows
  are not independent emergency missions.

## Policy comparison

- Frozen one-port policy.
- Two-port policy preserving old feasible assignment.
- Two-port train-optimized policy.
- Evaluate only on fixed, matched holdout cases.
- Never select policies using holdout outcomes.

## Boundaries

- London uses pre-event charging; Seattle uses
  post-event charging. Do not pool mission outcomes.
- Do not claim observed emergency-EV fleet success,
  live DC charger compatibility or actual disaster
  cascading failures.
- This protocol prespecifies the new Stage 0.19
  comparisons, not earlier historical experiments.
"""

    PROTOCOL.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    protocol_status = once(
        PROTOCOL,
        protocol.encode('utf-8')
    )

    record = {
        'stage': '0.19A',
        'status':
            'EPFL_TWO_COHORT_SOURCE_AND_DECISION_PROTOCOL_PREFLIGHT_COMPLETE',
        'source18ar_audit_sha256': sha(AR),
        'source18aj_audit_sha256': sha(AJ),
        'source14c_audit_sha256': sha(A14),
        'source14c_result_path': str(
            source.relative_to(ROOT)
        ),
        'source14c_result_sha256': sha(source),
        'source14c_rows': nrows,
        'london_accepted_session_counts': {
            k: next(iter(v))
            for k, v in sorted(counts.items())
        },
        'seattle_epfl_unique_session_medians_as_reported_in_18aj':
            447,
        'engine_sources': engine_evidence,
        'source_related_candidate_total': total,
        'source_related_file_candidates_first80': found,
        'london_measured_energy_groups': energy_summary,
        'session_id_crosswalk_completed': False,
        'nominal_vs_measured_mission_replay_completed': False,
        'raw_modified': False,
        'prior_results_modified': False,
        'manuscript_modified': False
    }

    record['protocol_path'] = str(
        PROTOCOL.relative_to(ROOT)
    )
    record['protocol_sha256'] = sha(PROTOCOL)

    audit_status = once(
        OUTPUT,
        (
            json.dumps(
                record,
                ensure_ascii=False,
                indent=2,
                sort_keys=True
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '========== FINAL STAGE 0.19A ==========',
        flush=True
    )

    print('STATUS:', record['status'])

    print(
        'PROTOCOL:', protocol_status,
        'SHA256:', sha(PROTOCOL)
    )

    print(
        'AUDIT:', audit_status,
        'SHA256:', sha(OUTPUT)
    )

    print('SIMULATIONS_RERUN: NO')
    print('SOURCE_DATA_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
