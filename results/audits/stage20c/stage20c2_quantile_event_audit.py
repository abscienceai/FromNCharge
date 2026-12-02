from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import csv
import gzip
import hashlib
import json
import math
import sys

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'
O = ROOT / 'results/audits/stage20c'

SOURCE = T / 'stage19l_seattle_holdout_event_decisions.csv.gz'
REF = T / 'stage18r_epfl_session_median_15min_energy.csv'
CASES = T / 'stage19m_p50_false_safe_cases.csv'

INPUTS = (SOURCE, REF, CASES)

for p in INPUTS:
    if not p.is_file():
        sys.exit('STOP_MISSING_INPUT: ' + str(p))

def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(
            lambda: f.read(1024 * 1024), b''
        ):
            h.update(chunk)
    return h.hexdigest()

initial_hashes = {
    str(p.relative_to(ROOT)): sha(p)
    for p in INPUTS
}

def quantile(seq, q):
    v = sorted(seq)
    x = (len(v) - 1) * q
    i, j = math.floor(x), math.ceil(x)
    return (
        v[i] if i == j
        else v[i] * (j - x) + v[j] * (x - i)
    )

with REF.open(
    newline='', encoding='utf-8-sig'
) as f:
    rows = list(csv.DictReader(f))

assert len(rows) == 447, (
    '447 reference session count changed'
)

values = [
    float(
        r['session_median_modelled_battery_kwh_eta90']
    )
    for r in rows
]

Q = {
    'p10': quantile(values, .1),
    'p50': quantile(values, .5),
    'p90': quantile(values, .9)
}

NOMINAL = 11.25

expected_q = {
    'p10': 4.335151,
    'p50': 7.601917,
    'p90': 9.847787
}

if any(
    abs(Q[k] - expected_q[k]) > 0.00005
    for k in Q
):
    sys.exit(
        'STOP: Energy reference mismatch: ' + str(Q)
    )

print('=' * 70)
print('FROMNCHARGE STAGE 0.20C-2')
print('EVENT-LEVEL P10/P50/P90 DECISION AUDIT')
print('=' * 70)

print('REFERENCE_SESSIONS:', len(values))

for k, value in Q.items():
    print(
        k.upper() + '_BATTERY_KWH:',
        f'{value:.9f}'
    )

fields = [
    'postincident_dc_opportunity',
    'reserve_safe_dc_arrival',
    'capacity_eligible_dc_return',
    'direct_nocharge_reserve_safe',
    'charge_essential_nominal_feasible',
    'nominal_direct_or_15min_feasible',
    'measured_direct_or_p50_feasible',
    'nominal_false_safe_p50'
]

needed = fields + [
    'incident_number',
    'temporal_split',
    'charge_required_kwh',
    'profile',
    'initial_soc_fraction',
    'scene_dwell_min',
    'road_mask_id',
    'site_mask_id'
]

def flag(value):
    s = str(value).strip().lower()
    if s in ('1', 'true', 'yes', 'y', '1.0'):
        return True
    if s in ('0', 'false', 'no', 'n', '0.0'):
        return False
    raise ValueError(
        'Unexpected boolean value: ' + repr(value)
    )

cells = 0
by_id = Counter()
gate_counts = Counter()
gate_events = defaultdict(set)

fs_by_event = {
    q: Counter()
    for q in Q
}

fs_by_stratum = {
    q: Counter()
    for q in Q
}

affected_rows = []
inconsistency = Counter()
near_threshold = Counter()

margin_05_events = {
    q: set()
    for q in Q
}

with gzip.open(
    SOURCE,
    'rt',
    encoding='utf-8-sig',
    newline=''
) as f:
    reader = csv.DictReader(f)

    absent = [
        x for x in needed
        if x not in (reader.fieldnames or [])
    ]

    if absent:
        sys.exit(
            'STOP_MISSING_COLUMNS: ' + repr(absent)
        )

    for row in reader:
        if (
            row['temporal_split'].strip().lower()
            != 'holdout'
        ):
            sys.exit(
                'STOP: Unexpected non-holdout record'
            )

        inc = row['incident_number'].strip()

        if not inc:
            sys.exit('STOP: Missing incident ID')

        cells += 1
        by_id[inc] += 1

        g = {
            name: flag(row[name])
            for name in fields
        }

        for name, value in g.items():
            if value:
                gate_counts[name] += 1
                gate_events[name].add(inc)

        essential = g[
            'charge_essential_nominal_feasible'
        ]

        if essential:
            try:
                req = float(
                    row['charge_required_kwh']
                )
            except Exception:
                sys.exit(
                    'STOP: Missing required energy'
                )

            if not math.isfinite(req):
                sys.exit(
                    'STOP: Nonfinite required energy'
                )

            if (
                req <= 0
                or req > NOMINAL + 1e-6
            ):
                inconsistency[
                    'bad_essential_requirement'
                ] += 1

            if not g[
                'nominal_direct_or_15min_feasible'
            ]:
                inconsistency[
                    'essential_but_nominal_not_feasible'
                ] += 1

            if g[
                'direct_nocharge_reserve_safe'
            ]:
                inconsistency[
                    'essential_and_direct_feasible'
                ] += 1
        else:
            req = None

        # All quantiles use the same eligible nominal
        # charging-dependent scenario cells.
        fs = {
            name: bool(
                essential and req > threshold
            )
            for name, threshold in Q.items()
        }

        if (
            fs['p50']
            != g['nominal_false_safe_p50']
        ):
            inconsistency[
                'p50_derived_vs_stored'
            ] += 1

        expected_p50 = (
            g['nominal_direct_or_15min_feasible']
            and not g[
                'measured_direct_or_p50_feasible'
            ]
        )

        if fs['p50'] != expected_p50:
            inconsistency[
                'p50_derived_vs_feasibility_flags'
            ] += 1

        if essential:
            for name, threshold in Q.items():
                if abs(req - threshold) < 1e-5:
                    near_threshold[name] += 1

        if any(fs.values()):
            result = {
                name: row[name]
                for name in (
                    'road_mask_id',
                    'site_mask_id',
                    'incident_number',
                    'profile',
                    'initial_soc_fraction',
                    'scene_dwell_min'
                )
            }

            result.update({
                'required_charge_kwh':
                    f'{req:.9f}',
                'nominal_minus_required_kwh':
                    f'{NOMINAL - req:.9f}'
            })

            for name in Q:
                result[
                    name + '_false_safe'
                ] = int(fs[name])

                result[
                    name
                    + '_required_minus_reference_kwh'
                ] = f'{req-Q[name]:.9f}'

            affected_rows.append(result)

        for name, value in fs.items():
            if not value:
                continue

            fs_by_event[name][inc] += 1

            stratum = (
                row['profile'].strip(),
                row['initial_soc_fraction'].strip(),
                row['scene_dwell_min'].strip()
            )

            fs_by_stratum[name][stratum] += 1

            if req - Q[name] >= 0.5:
                margin_05_events[name].add(inc)

        if cells % 300000 == 0:
            print(
                'ROWS_READ:', cells,
                flush=True
            )

with CASES.open(
    newline='',
    encoding='utf-8-sig'
) as f:
    previous = list(csv.DictReader(f))

p50_case_ids = {
    r['incident_number'].strip()
    for r in previous
}

expected_fs = {
    'p10': 109,
    'p50': 2,
    'p90': 1
}

observed_fs = {
    q: sum(v.values())
    for q, v in fs_by_event.items()
}

checks = {
    'all_cells':
        cells == 1462272,

    'unique_incidents':
        len(by_id) == 512,

    'fixed_cells_per_incident':
        set(by_id.values()) == {2856},

    'charge_essential_count':
        gate_counts[
            'charge_essential_nominal_feasible'
        ] == 3212,

    'charge_essential_unique_incidents':
        len(
            gate_events[
                'charge_essential_nominal_feasible'
            ]
        ) == 46,

    'direct_feasible_count':
        gate_counts[
            'direct_nocharge_reserve_safe'
        ] == 835567,

    'nominal_feasible_count':
        gate_counts[
            'nominal_direct_or_15min_feasible'
        ] == 838779,

    'measured_p50_feasible_count':
        gate_counts[
            'measured_direct_or_p50_feasible'
        ] == 838777,

    'false_safe_counts':
        observed_fs == expected_fs,

    'p50_case_count':
        len(previous) == 2,

    'p50_case_ids_match':
        set(fs_by_event['p50']) == p50_case_ids,

    'no_internal_inconsistencies':
        not any(inconsistency.values())
}

status = (
    'PASS'
    if all(checks.values())
    else 'REVIEW_REQUIRED'
)

print('\n[1] GATE COUNTS AND DISTINCT INCIDENTS')

for name in fields:
    print(
        name.upper(),
        'CELLS=', gate_counts[name],
        'INCIDENTS=', len(gate_events[name])
    )

print('\n[2] FALSE-SAFE DECISION RESULTS')

for name in ('p10', 'p50', 'p90'):
    c = fs_by_event[name]

    print(
        name.upper(),
        'CELLS=', observed_fs[name],
        'DISTINCT_INCIDENTS=', len(c),
        'DISTINCT_WITH_MARGIN_AT_LEAST_0.5_KWH=',
        len(margin_05_events[name]),
        'NEAR_THRESHOLD_1E-5_KWH=',
        near_threshold[name]
    )

    print(
        'PER_INCIDENT:',
        json.dumps(c.most_common(30))
    )

    top_strata = [
        {
            'profile': a,
            'soc': b,
            'dwell': d,
            'cells': n
        }
        for (a, b, d), n
        in fs_by_stratum[name].most_common(15)
    ]

    print(
        'PROFILE_SOC_DWELL:',
        json.dumps(top_strata)
    )

print('\n[3] VERIFICATION')

for name, ok in checks.items():
    print(
        name.upper(),
        'PASS' if ok else 'FAIL'
    )

print(
    'INCONSISTENCIES:',
    dict(inconsistency)
)
print('STATUS:', status)

O.mkdir(parents=True, exist_ok=True)

stamp = datetime.now(
    timezone.utc
).strftime('%Y%m%dT%H%M%S%fZ')

report_path = O / (
    'stage20c2_quantile_event_audit_'
    + stamp + '.json'
)

case_path = O / (
    'stage20c2_quantile_false_safe_cases_'
    + stamp + '.csv'
)

report = {
    'stage': '0.20C-2',
    'validation': status,
    'reference_quantiles_kwh': Q,
    'input_sha256': initial_hashes,
    'checks': checks,
    'gate_cells': dict(gate_counts),
    'gate_unique_incidents': {
        n: len(s)
        for n, s in gate_events.items()
    },
    'false_safe_cells': observed_fs,
    'false_safe_distinct_incidents': {
        q: len(c)
        for q, c in fs_by_event.items()
    },
    'false_safe_by_incident': {
        q: dict(c)
        for q, c in fs_by_event.items()
    },
    'distinct_incidents_with_at_least_0p5_kwh_margin': {
        q: sorted(s)
        for q, s in margin_05_events.items()
    },
    'near_threshold_cells_1e_minus5_kwh':
        dict(near_threshold),
    'internal_inconsistencies':
        dict(inconsistency),
    'notes': [
        'Scenario cells are not independent missions.',
        'The 46 incidents are eligible somewhere in the defined scenario grid.',
        'P10/P50/P90 are descriptive energy quantiles, not mission failure probabilities.',
        'Historical routing and energy inputs were not changed.'
    ]
}

with report_path.open(
    'x', encoding='utf-8'
) as f:
    json.dump(
        report,
        f,
        indent=2,
        ensure_ascii=False
    )

with case_path.open(
    'x',
    newline='',
    encoding='utf-8'
) as f:
    names = [
        'road_mask_id',
        'site_mask_id',
        'incident_number',
        'profile',
        'initial_soc_fraction',
        'scene_dwell_min',
        'required_charge_kwh',
        'nominal_minus_required_kwh'
    ]

    for q in ('p10', 'p50', 'p90'):
        names.extend([
            q + '_false_safe',
            q + '_required_minus_reference_kwh'
        ])

    writer = csv.DictWriter(
        f, fieldnames=names
    )
    writer.writeheader()
    writer.writerows(affected_rows)

print('\n[4] SAVED OUTPUTS')
print(
    'REPORT:',
    report_path.relative_to(ROOT)
)
print(
    'FALSE_SAFE_CASES:',
    case_path.relative_to(ROOT)
)
print(
    'INPUTS_UNCHANGED:',
    all(
        sha(p) == initial_hashes[
            str(p.relative_to(ROOT))
        ]
        for p in INPUTS
    )
)
print('MANUSCRIPT_AND_GITHUB_UNCHANGED')
print('STAGE20C2_DONE')
