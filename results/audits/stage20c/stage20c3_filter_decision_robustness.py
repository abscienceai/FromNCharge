from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import csv, gzip, hashlib, json, math, sys

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
O = R / 'results/audits/stage20c'
B = R / 'results/audits/stage20b'

F = {
    'decisions': T / 'stage19l_seattle_holdout_event_decisions.csv.gz',
    'reference': T / 'stage18r_epfl_session_median_15min_energy.csv',
    'sessions': B / 'stage20b2_session_20261123T141218686479Z.csv',
    'audit20b2': B / 'stage20b2_audit_20261123T141218686479Z.json',
    'pairs': B / 'stage20b3_same447_pairs_20261123T141737868674Z.csv',
    'audit20c2': O / 'stage20c2_quantile_event_audit_20261123T143706389687Z.json',
    'frozen_rules': R / 'results/audits/stage20a/h1_decision_rules_frozen.json'
}

def stop(message):
    sys.exit('STOP: ' + message)

for name, path in F.items():
    if not path.is_file():
        stop('Missing ' + name + ': ' + str(path))

def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1048576), b''):
            h.update(block)
    return h.hexdigest()

hashes = {name: sha(p) for name, p in F.items()}

def load(path):
    with path.open(newline='', encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))

def load_json(path):
    return json.loads(path.read_text(encoding='utf-8'))

def key(connector, session):
    session = str(session).strip()
    if session.endswith('.0') and session[:-2].isdigit():
        session = session[:-2]
    return (str(connector).strip().upper(), session)

def quantile(values, p):
    z = sorted(values)
    if not z:
        stop('Quantile of empty cohort')
    x = (len(z)-1)*p
    i, j = math.floor(x), math.ceil(x)
    if i == j:
        return z[i]
    return z[i]*(j-x) + z[j]*(x-i)

def flag(value):
    v = str(value).strip().lower()
    if v in ('1', 'true', 'yes', '1.0'):
        return True
    if v in ('0', 'false', 'no', '0.0'):
        return False
    stop('Unrecognized boolean: ' + repr(value))

print('=' * 70)
print('FROMNCHARGE STAGE 0.20C-3')
print('FILTER-ROBUSTNESS REPLAY ON IDENTICAL SEATTLE SCENARIOS')
print('=' * 70)

a = load_json(F['audit20b2'])
c = load_json(F['audit20c2'])
rules = load_json(F['frozen_rules'])

if a.get('baseline_status') != 'PASS':
    stop('Stage20B2 baseline is not PASS')

if c.get('validation') != 'PASS':
    stop('Stage20C2 validation is not PASS')

if not rules.get(
    'not_statistical_significance_thresholds'
):
    stop('Frozen editorial rules cannot be verified')

groups = {
    'EXCLUDE_447': {},
    'CLIP_SAME_447': {},
    'CLIP_ALL_1620': {}
}

for row in load(F['sessions']):
    group = row['group']
    if group not in groups:
        stop('Unknown group ' + group)

    k = key(row['connector'], row['session'])
    if k in groups[group]:
        stop('Duplicate session in ' + group)

    value = float(row['session_median_kwh'])

    if not math.isfinite(value) or value < 0:
        stop('Invalid energy value')

    if value > 11.25 + 1e-6:
        stop('Battery energy exceeds clipped nominal bound')

    groups[group][k] = min(value, 11.25)

A = groups['EXCLUDE_447']
B447 = groups['CLIP_SAME_447']
C1620 = groups['CLIP_ALL_1620']

if not (
    len(A) == len(B447) == 447
    and len(C1620) == 1620
    and set(A) == set(B447)
    and set(B447) <= set(C1620)
):
    stop('Cohort identities failed')

for k in B447:
    if abs(B447[k]-C1620[k]) > 1e-8:
        stop('Same clipping session differs between cohorts')

reference = {
    key(x['connector'], x['observed_session_id']):
    float(x['session_median_modelled_battery_kwh_eta90'])
    for x in load(F['reference'])
}

if set(reference) != set(A):
    stop('Historical 447 session IDs do not match')

if max(abs(reference[k]-A[k]) for k in A) > 1e-5:
    stop('Historical measured energy does not match')

pairs = load(F['pairs'])

if len(pairs) != 447:
    stop('Paired comparison must contain 447 sessions')

for row in pairs:
    k = key(row['connector'], row['session'])
    if k not in A:
        stop('Unexpected paired session')

    if (
        abs(float(row['exclude_session_median_kwh'])-A[k]) > 1e-5
        or
        abs(float(row['clip_session_median_kwh'])-B447[k]) > 1e-5
    ):
        stop('Stage20B3 paired data inconsistency')

quantiles = {}

for group, cohort in groups.items():
    quantiles[group] = {
        name: quantile(list(cohort.values()), level)
        for name, level in [
            ('P10', .10), ('P50', .50), ('P90', .90)
        ]
    }

expected_quantiles = {
    'EXCLUDE_447': (4.3351516, 7.601917, 9.8477868),
    'CLIP_SAME_447': (5.243121, 9.456266, 11.236165),
    'CLIP_ALL_1620': (8.17214, 11.140162, 11.25)
}

for name, expected in expected_quantiles.items():
    observed = tuple(
        quantiles[name][q]
        for q in ('P10', 'P50', 'P90')
    )
    if any(
        abs(x-y) > 0.00005
        for x, y in zip(observed, expected)
    ):
        stop('Energy quantiles mismatch: ' + name)

print('\n[1] VERIFIED ENERGY REFERENCES')

for group, levels in quantiles.items():
    print(group, 'N=', len(groups[group]))
    for q, value in levels.items():
        print(' ', q, '=', f'{value:.6f}', 'kWh')

counts = {
    group: Counter()
    for group in groups
}

events = {
    group: defaultdict(Counter)
    for group in groups
}

margins = {
    group: defaultdict(dict)
    for group in groups
}

affected_rows = []
total = 0
eligible = 0
eligible_incidents = set()
all_incidents = set()
p50_source_mismatch = 0
nominal = 11.25

with gzip.open(
    F['decisions'], 'rt',
    encoding='utf-8-sig', newline=''
) as f:
    reader = csv.DictReader(f)
    required = [
        'incident_number', 'temporal_split',
        'road_mask_id', 'site_mask_id',
        'profile', 'initial_soc_fraction',
        'scene_dwell_min',
        'charge_essential_nominal_feasible',
        'charge_required_kwh',
        'nominal_false_safe_p50'
    ]

    absent = [
        x for x in required
        if x not in (reader.fieldnames or [])
    ]

    if absent:
        stop('Missing event fields: ' + str(absent))

    for row in reader:
        if row['temporal_split'].strip().lower() != 'holdout':
            stop('Unexpected non-holdout event')

        incident = row['incident_number'].strip()
        if not incident:
            stop('Empty incident ID')

        total += 1
        all_incidents.add(incident)

        if not flag(
            row['charge_essential_nominal_feasible']
        ):
            if flag(row['nominal_false_safe_p50']):
                p50_source_mismatch += 1
            continue

        eligible += 1
        eligible_incidents.add(incident)

        try:
            requirement = float(row['charge_required_kwh'])
        except (ValueError, TypeError):
            stop('Missing charge requirement')

        if (
            not math.isfinite(requirement)
            or requirement <= 0
            or requirement > nominal + 1e-6
        ):
            stop('Invalid nominal charge requirement')

        baseline_flag = (
            requirement > quantiles['EXCLUDE_447']['P50']
        )

        if baseline_flag != flag(
            row['nominal_false_safe_p50']
        ):
            p50_source_mismatch += 1

        for group, levels in quantiles.items():
            for q, threshold in levels.items():
                margin = requirement-threshold

                if margin <= 0:
                    continue

                counts[group][q] += 1
                events[group][q][incident] += 1

                current = margins[group][q].get(
                    incident, float('-inf')
                )

                if margin > current:
                    margins[group][q][incident] = margin

                affected_rows.append({
                    'cohort': group,
                    'quantile': q,
                    'incident_number': incident,
                    'road_mask_id': row['road_mask_id'],
                    'site_mask_id': row['site_mask_id'],
                    'profile': row['profile'],
                    'initial_soc_fraction':
                        row['initial_soc_fraction'],
                    'scene_dwell_min':
                        row['scene_dwell_min'],
                    'required_kwh': f'{requirement:.9f}',
                    'reference_kwh': f'{threshold:.9f}',
                    'required_minus_reference_kwh':
                        f'{margin:.9f}',
                    'nominal_minus_required_kwh':
                        f'{nominal-requirement:.9f}'
                })

        if total % 300000 == 0:
            print('ROWS_READ:', total, flush=True)

print('\n[2] SCENARIO GATE VERIFICATION')
print('ALL_SCENARIO_CELLS:', total)
print('DISTINCT_HOLDOUT_INCIDENTS:', len(all_incidents))
print('CHARGE_ESSENTIAL_NOMINAL_CELLS:', eligible)
print('CHARGE_ESSENTIAL_DISTINCT_INCIDENTS:',
      len(eligible_incidents))
print('ORIGINAL_P50_FLAG_MISMATCHES:',
      p50_source_mismatch)

baseline_expected = {
    'P10': 109, 'P50': 2, 'P90': 1
}

checks = {
    'scenario_total': total == 1462272,
    'holdout_incidents': len(all_incidents) == 512,
    'charge_essential_cells': eligible == 3212,
    'charge_essential_incidents':
        len(eligible_incidents) == 46,
    'historical_p50_flags':
        p50_source_mismatch == 0,
    'baseline_false_safe_counts':
        all(
            counts['EXCLUDE_447'][q] == n
            for q, n in baseline_expected.items()
        ),
    'baseline_false_safe_unique_incidents':
        (
            len(events['EXCLUDE_447']['P10']) == 2
            and len(events['EXCLUDE_447']['P50']) == 1
            and len(events['EXCLUDE_447']['P90']) == 1
        )
}

print('\n[3] FILTER ROBUSTNESS OF DECISIONS')

output = {}

for group in groups:
    output[group] = {}

    print('\nCOHORT:', group)

    for q in ('P10', 'P50', 'P90'):
        incident_counter = events[group][q]
        strong = sorted([
            incident for incident, margin
            in margins[group][q].items()
            if margin >= 0.5
        ])

        result = {
            'reference_kwh': quantiles[group][q],
            'false_safe_cells': counts[group][q],
            'distinct_incidents': len(incident_counter),
            'distinct_incidents_margin_ge_0p5kwh':
                len(strong),
            'incident_counts': dict(incident_counter),
            'margin_ge_0p5_incident_ids': strong,
            'fraction_of_3212_eligible_cells':
                counts[group][q]/eligible
        }

        output[group][q] = result

        print(
            q,
            'CELLS=', result['false_safe_cells'],
            'INCIDENTS=', result['distinct_incidents'],
            'INCIDENTS_MARGIN_GE_0.5=',
            result['distinct_incidents_margin_ge_0p5kwh'],
            'FRACTION_OF_ELIGIBLE_CELLS=',
            f"{100*result['fraction_of_3212_eligible_cells']:.4f}%"
        )

        print(
            '  PER_INCIDENT:',
            json.dumps(
                incident_counter.most_common(12)
            )
        )

status = (
    'PASS'
    if all(checks.values())
    else 'REVIEW_REQUIRED'
)

print('\n[4] VALIDATION')
for name, ok in checks.items():
    print(name.upper(), 'PASS' if ok else 'FAIL')

print('OVERALL_STATUS:', status)

O.mkdir(parents=True, exist_ok=True)

stamp = datetime.now(
    timezone.utc
).strftime('%Y%m%dT%H%M%S%fZ')

report_path = O / (
    'stage20c3_filter_decision_audit_' + stamp + '.json'
)

cases_path = O / (
    'stage20c3_filter_decision_cases_' + stamp + '.csv'
)

report = {
    'stage': '0.20C-3',
    'status': status,
    'input_sha256': hashes,
    'validation_checks': checks,
    'unique_holdout_incidents': len(all_incidents),
    'eligible_nominal_charge_dependent_cells': eligible,
    'eligible_nominal_charge_dependent_incidents':
        len(eligible_incidents),
    'cohorts': output,
    'warnings': [
        '50 kW clipping is a counterfactual processing rule.',
        'The expanded 1620-session cohort is selected.',
        'Scenario cells are not independent real missions.',
        'Observed emergency EV charging is unavailable.',
        'P10/P50/P90 are descriptive charging-energy quantiles.'
    ],
    'original_manuscript_modified': False
}

with report_path.open('x', encoding='utf-8') as f:
    json.dump(
        report, f, indent=2, ensure_ascii=False
    )

case_columns = [
    'cohort', 'quantile',
    'incident_number', 'road_mask_id', 'site_mask_id',
    'profile', 'initial_soc_fraction', 'scene_dwell_min',
    'required_kwh', 'reference_kwh',
    'required_minus_reference_kwh',
    'nominal_minus_required_kwh'
]

with cases_path.open(
    'x', newline='', encoding='utf-8'
) as f:
    writer = csv.DictWriter(
        f, fieldnames=case_columns
    )
    writer.writeheader()
    writer.writerows(affected_rows)

print('\n[5] OUTPUT FILES')
print('AUDIT_JSON:', report_path.relative_to(R))
print('CASES_CSV:', cases_path.relative_to(R))
print(
    'ORIGINAL_INPUTS_UNCHANGED:',
    all(sha(p) == hashes[k] for k, p in F.items())
)
print('PRISM_AND_GITHUB_UNCHANGED')
print('STAGE20C3_DONE')
