from pathlib import Path
from collections import defaultdict, Counter
from datetime import datetime, timezone
import csv
import hashlib
import json
import sys
import numpy as np

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
OUT = R / 'results/audits/stage21m'

CANON = T / 'stage13a_london_fire_roundtrip_geometry.csv'
META = T / 'stage13a_london_mission_energy_envelope.json'

L_AUDIT = R / (
    'results/audits/stage21l/'
    'stage21l_temporal_split_audit_'
    '20261125T173649717280Z.json'
)

MODEL = R / (
    'src/simulation/stage14e_joint_mission_capacity.py'
)

for p in (CANON, META, L_AUDIT, MODEL):
    if not p.is_file():
        raise SystemExit('STOP_MISSING_FILE: ' + str(p))

def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()

def read(p):
    with p.open(newline='', encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))

prior = json.loads(
    L_AUDIT.read_text(encoding='utf-8')
)

meta = json.loads(
    META.read_text(encoding='utf-8')
)

if (
    prior.get('status') != 'PASS'
    or prior.get('canonical_sha256') != sha(CANON)
):
    raise SystemExit('STOP_PRIOR_PROVENANCE')

if sha(CANON) != meta.get('roundtrip_csv_sha256'):
    raise SystemExit('STOP_CANONICAL_SHA')

manifest_file = R / prior['manifest']

if (
    not manifest_file.is_file()
    or sha(manifest_file) != prior['manifest_sha256']
):
    raise SystemExit('STOP_MANIFEST_SHA')

manifest = read(manifest_file)
canon = read(CANON)

if len(manifest) != 16480 or len(canon) != 16480:
    raise SystemExit('STOP_COHORT_SIZE')

PHASES = (
    'train_jan_jun',
    'validation_jul_sep',
    'assessment_oct_dec'
)

expected = {
    'train_jan_jun': 8487,
    'validation_jul_sep': 4897,
    'assessment_oct_dec': 3096
}

by_key = {}

for r in manifest:
    k = (
        r['station_name'],
        r['incident_number']
    )

    if (
        k in by_key
        or r['temporal_phase'] not in PHASES
    ):
        raise SystemExit('STOP_MANIFEST_KEY')

    by_key[k] = (
        r['temporal_phase'],
        r['canonical_date'],
        r['split']
    )

names = sorted({
    r['station_name'] for r in canon
})

if len(names) != 101:
    raise SystemExit('STOP_STATION_COUNT')

def normalized_date(value):
    s = str(value).strip()

    try:
        return datetime.fromisoformat(
            s.replace('Z', '+00:00')
        ).date().isoformat()
    except ValueError:
        pass

    for fmt in (
        '%d/%m/%Y',
        '%m/%d/%Y',
        '%d-%b-%Y'
    ):
        try:
            return datetime.strptime(
                s, fmt
            ).date().isoformat()
        except ValueError:
            pass

    raise SystemExit(
        'STOP_UNRECOGNIZED_DATE: ' + repr(s)
    )

records = defaultdict(list)
counts = Counter()

for r in canon:
    k = (
        r['station_name'],
        r['incident_number']
    )

    if k not in by_key:
        raise SystemExit(
            'STOP_CANONICAL_MANIFEST_JOIN'
        )

    phase, date, split = by_key[k]

    if (
        normalized_date(r['date']),
        r['split']
    ) != (date, split):
        raise SystemExit(
            'STOP_DATE_OR_SPLIT_INCONSISTENT'
        )

    records[r['station_name']].append((
        phase,
        r['split'],
        float(r['roundtrip_distance_m']) / 1000.0,
        float(r['return_distance_m']) / 1000.0,
        float(r['observed_outbound_travel_s'])
    ))

    counts[phase] += 1

if dict(counts) != expected:
    raise SystemExit('STOP_EXPECTED_COUNTS')

sys.path.insert(
    0, str(R / 'src/simulation')
)

from stage14e_joint_mission_capacity import (
    build_thresholds,
    VEHICLES,
    COHORTS
)

if not {
    'train_jan_sep',
    'holdout_oct_dec'
}.issubset(set(COHORTS)):
    raise SystemExit(
        'STOP_MODEL_COHORT_INTERFACE'
    )

profiles = {
    'scenario_L': {
        'battery_kwh': 80.0,
        'traction_kwh_per_km': 0.30,
        'scene_aux_kw': 1.0,
        'arrival_reserve_fraction': 0.10
    },
    'scenario_M': {
        'battery_kwh': 140.0,
        'traction_kwh_per_km': 0.65,
        'scene_aux_kw': 2.5,
        'arrival_reserve_fraction': 0.15
    },
    'scenario_H': {
        'battery_kwh': 240.0,
        'traction_kwh_per_km': 1.20,
        'scene_aux_kw': 5.0,
        'arrival_reserve_fraction': 0.20
    }
}

if not all(
    p in profiles for p, soc in VEHICLES
):
    raise SystemExit(
        'STOP_UNRECOGNIZED_VEHICLE_PROFILE'
    )

def create_tasks(target=None):
    return {
        station: [
            (
                split if target is None
                else (
                    'train' if phase == target
                    else 'holdout'
                ),
                km,
                return_km,
                observed_s
            )
            for (
                phase, split, km,
                return_km, observed_s
            ) in records[station]
        ]
        for station in names
    }

# Original two-period computation.
original = build_thresholds(
    meta,
    names,
    create_tasks(),
    profiles
)

# Three temporal phases using the same model.
parts = {}

for phase in PHASES:
    output = build_thresholds(
        meta,
        names,
        create_tasks(phase),
        profiles
    )

    parts[phase] = {
        key: output[('train_jan_sep', *key)]
        for key in VEHICLES
    }

    for key in VEHICLES:
        if (
            parts[phase][key]['total_tasks']
            != expected[phase]
        ):
            raise SystemExit(
                'STOP_PHASE_MODEL_DENOMINATOR: '
                + phase + ' ' + repr(key)
            )

summary = []

for profile, soc in VEHICLES:
    k = (profile, soc)

    a = original[('train_jan_sep', *k)]
    b = original[('holdout_oct_dec', *k)]

    if (
        a['total_tasks'] != 13384
        or b['total_tasks'] != 3096
    ):
        raise SystemExit(
            'STOP_ORIGINAL_MODEL_DENOMINATOR'
        )

    for i, name in enumerate(names):
        first = parts[
            'train_jan_jun'
        ][k]['thresholds'][i]

        second = parts[
            'validation_jul_sep'
        ][k]['thresholds'][i]

        third = parts[
            'assessment_oct_dec'
        ][k]['thresholds'][i]

        merged = np.sort(
            np.concatenate((first, second))
        )

        if not np.array_equal(
            merged,
            a['thresholds'][i]
        ):
            raise SystemExit(
                'STOP_TRAIN_THRESHOLD_RECONSTRUCTION: '
                + name + ' ' + repr(k)
            )

        if not np.array_equal(
            third,
            b['thresholds'][i]
        ):
            raise SystemExit(
                'STOP_ASSESS_THRESHOLD_RECONSTRUCTION: '
                + name + ' ' + repr(k)
            )

        train_base = (
            int(parts['train_jan_jun'][k]['baseline'][i])
            + int(parts['validation_jul_sep'][k]['baseline'][i])
        )

        if train_base != int(a['baseline'][i]):
            raise SystemExit(
                'STOP_TRAIN_BASELINE_RECONSTRUCTION: '
                + name
            )

        if (
            int(parts['assessment_oct_dec'][k]['baseline'][i])
            != int(b['baseline'][i])
        ):
            raise SystemExit(
                'STOP_ASSESS_BASELINE_RECONSTRUCTION: '
                + name
            )

    for phase in PHASES:
        data = parts[phase][k]

        summary.append({
            'profile': profile,
            'initial_soc': soc,
            'phase': phase,
            'pairs': expected[phase],
            'baseline_feasible_pairs':
                int(data['baseline'].sum()),
            'mission_energy_threshold_values':
                int(sum(
                    len(x)
                    for x in data['thresholds']
                )),
            'stations_with_zero_baseline_feasible_pairs':
                int((data['baseline'] == 0).sum())
        })

if (
    sha(CANON) != prior['canonical_sha256']
    or sha(manifest_file) != prior['manifest_sha256']
):
    raise SystemExit('STOP_INPUT_CHANGED')

OUT.mkdir(parents=True, exist_ok=True)

stamp = datetime.now(
    timezone.utc
).strftime('%Y%m%dT%H%M%S%fZ')

path = OUT / (
    'stage21m_temporal_threshold_reconciliation_'
    + stamp + '.json'
)

report = {
    'stage': '0.21M',
    'status': 'PASS',
    'canonical_sha256': sha(CANON),
    'manifest_sha256': sha(manifest_file),
    'source_model_sha256': sha(MODEL),
    'phase_pair_counts': expected,
    'model_profile_results': summary,
    'stationwise_threshold_reconstruction': 'EXACT',
    'stationwise_baseline_reconstruction': 'EXACT',
    'reoptimized_assignments_computed': False,
    'original_sources_modified': False
}

with path.open(
    'x', encoding='utf-8'
) as f:
    json.dump(
        report,
        f,
        indent=2,
        ensure_ascii=False
    )

print('=' * 70)
print('FROMNCHARGE STAGE 0.21M')
print('THREE-PHASE MISSION-ENERGY THRESHOLD RECONCILIATION')
print('=' * 70)

print('STATUS: PASS')
print('COHORT_PAIRS:', expected)
print('MODEL_VEHICLES:', repr(VEHICLES))

for item in summary:
    print(
        'PHASE_MODEL:',
        json.dumps(item, ensure_ascii=False)
    )

print('JAN_JUN_PLUS_JUL_SEP_EQUALS_ORIGINAL_TRAIN: EXACT')
print('OCT_DEC_EQUALS_ORIGINAL_HOLDOUT: EXACT')
print('ORIGINAL_SOURCES_MODIFIED: NO')
print('REPORT:', path.relative_to(R))
print('STAGE21M_DONE')
