from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import csv
import hashlib
import json
import sys

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
O = R / 'results/audits/stage20d'

EVENTS = O / (
    'stage20d8_event_level_outcomes_'
    '20261123T165540554279Z.csv'
)
SUMMARY = O / (
    'stage20d8_event_level_summary_'
    '20261123T165540554279Z.json'
)
STATIONS = T / (
    'stage16d_london_equal164_station_outcomes.csv'
)

FILES = [EVENTS, SUMMARY, STATIONS]

for p in FILES:
    if not p.is_file():
        sys.exit('STOP_MISSING: ' + str(p))

def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda:f.read(1048576), b''):
            h.update(chunk)
    return h.hexdigest()

def read(p):
    with p.open(newline='', encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))

def normalized(v):
    return round(float(v), 8)

def case_key(r):
    return (
        r['mask_id'],
        normalized(r['site_loss_fraction']),
        int(r['site_replicate']),
        int(r['ports_per_site']),
        r['profile'] if 'profile' in r
        else r['vehicle_profile'],
        normalized(r['starting_soc'])
        if 'starting_soc' in r
        else None
    )

def station_key(r):
    return (
        r['mask_id'],
        normalized(r['site_loss_fraction']),
        int(r['site_replicate']),
        int(r['ports_per_site']),
        r['profile'] if 'profile' in r
        else r['vehicle_profile'],
        r['station_name']
    )

def decision(r):
    frozen = int(r['frozen_feasible'])
    refit = int(r['refitted_feasible'])

    if frozen == 1 and refit == 0:
        return 'LOST'
    if frozen == 0 and refit == 1:
        return 'GAINED'
    return 'UNCHANGED'

def site_category(r):
    old = r['frozen_site_osm']
    new = r['refitted_site_osm']

    if old == new:
        return 'SAME_SITE'
    if old == 'NONE':
        return 'NEW_ASSIGNMENT'
    if new == 'NONE':
        return 'ASSIGNMENT_REMOVED'
    return 'DIFFERENT_SITE'

before = {
    str(p.relative_to(R)):sha(p)
    for p in FILES
}

rows = read(EVENTS)
original_stations = read(STATIONS)

report8 = json.loads(
    SUMMARY.read_text(encoding='utf-8')
)

if report8.get('status') != 'EVENT_LEVEL_REPLAY_PASS':
    sys.exit('STOP: Stage20D8 not validated')

expected = {
    case_key(r):r
    for r in report8['targets']
}

grouped = defaultdict(list)

for r in rows:
    grouped[case_key(r)].append(r)

issues = []

if len(rows) != 9288:
    issues.append('EVENT_ROW_COUNT')

if len(grouped) != 3:
    issues.append('CASE_COUNT')

if set(grouped) != set(expected):
    issues.append('CASE_IDENTITIES')

historical = {}

target_station_keys = {
    station_key(r) for r in rows
}

for r in original_stations:
    k = station_key(r)

    if k in target_station_keys:
        if k in historical:
            issues.append('DUPLICATE_HISTORICAL_STATION')
        historical[k] = r

if len(historical) != 303:
    issues.append('HISTORICAL_STATION_COUNT')

print('=' * 70)
print('FROMNCHARGE STAGE 0.20D-9')
print('LONDON EVENT IDENTITY AND ASSIGNMENT MECHANISM AUDIT')
print('=' * 70)

print('\n[1] INPUT RECONCILIATION')
print('EVENT_ROWS:', len(rows))
print('DISTINCT_CASES:', len(grouped))
print('HISTORICAL_STATION_ROWS_MATCHED:', len(historical))

outputs = []
affected = []
global_lost = set()
global_gained = set()
cross_case_incidents = defaultdict(set)

for index, (k, group) in enumerate(sorted(grouped.items()), 1):
    if k not in expected:
        continue

    baseline = expected[k]

    seen = set()
    per_station = defaultdict(Counter)

    lost = []
    gained = []
    categories = defaultdict(Counter)
    transitions = defaultdict(Counter)
    changed_stations = set()
    lost_station_counts = Counter()
    gained_station_counts = Counter()

    for r in group:
        pair = (
            r['station_name'],
            r['incident_number']
        )

        if pair in seen:
            issues.append(
                'DUPLICATE_STATION_INCIDENT_CASE_' + str(index)
            )
        seen.add(pair)

        inc = r['incident_number']
        cross_case_incidents[inc].add(index)

        outcome = decision(r)
        stored = r['decision_change']

        if outcome != stored:
            issues.append(
                'DECISION_FLAG_MISMATCH_CASE_' + str(index)
            )

        if int(r['site_assignment_changed']) != int(
            r['frozen_site_osm'] != r['refitted_site_osm']
        ):
            issues.append(
                'SITE_CHANGE_FLAG_MISMATCH_CASE_' + str(index)
            )

        per_station[r['station_name']]['pairs'] += 1
        per_station[r['station_name']]['frozen'] += int(
            r['frozen_feasible']
        )
        per_station[r['station_name']]['refit'] += int(
            r['refitted_feasible']
        )

        if r['frozen_site_osm'] != r['refitted_site_osm']:
            changed_stations.add(r['station_name'])

        if outcome == 'UNCHANGED':
            continue

        if int(r['direct_feasible']) != 0:
            issues.append(
                'DIRECT_FEASIBILITY_SWITCH_CASE_' + str(index)
            )

        category = site_category(r)
        categories[outcome][category] += 1

        transition = (
            r['frozen_site_osm'],
            r['refitted_site_osm']
        )
        transitions[outcome][transition] += 1

        rec = dict(r)
        rec['assignment_change_type'] = category
        affected.append(rec)

        if outcome == 'LOST':
            lost.append(r)
            lost_station_counts[r['station_name']] += 1
            global_lost.add(inc)
        else:
            gained.append(r)
            gained_station_counts[r['station_name']] += 1
            global_gained.add(inc)

    if len(group) != 3096 or len(seen) != 3096:
        issues.append('CASE_PAIR_COUNT_' + str(index))

    frozen_total = sum(int(r['frozen_feasible']) for r in group)
    refit_total = sum(int(r['refitted_feasible']) for r in group)

    if (
        frozen_total != baseline['frozen_feasible']
        or refit_total != baseline['refitted_feasible']
        or len(lost) != baseline['lost_pairs']
        or len(gained) != baseline['gained_pairs']
    ):
        issues.append('SUMMARY_MISMATCH_CASE_' + str(index))

    station_mismatches = []

    for name, data in per_station.items():
        example = next(
            r for r in group if r['station_name'] == name
        )
        h = historical.get(station_key(example))

        if h is None or any([
            data['pairs'] != int(h['holdout_pairs']),
            data['frozen'] != int(h['frozen_feasible']),
            data['refit'] != int(h['refitted_feasible'])
        ]):
            station_mismatches.append(name)

    if station_mismatches:
        issues.append(
            'STATION_RECONCILIATION_CASE_' + str(index)
        )

    lost_ids = {r['incident_number'] for r in lost}
    gained_ids = {r['incident_number'] for r in gained}

    case_report = {
        'case': index,
        'mask_id': k[0],
        'site_loss_fraction': k[1],
        'site_replicate': k[2],
        'ports_per_site': k[3],
        'profile': k[4],
        'starting_soc': k[5],
        'frozen_feasible': frozen_total,
        'refitted_feasible': refit_total,
        'lost_pairs': len(lost),
        'gained_pairs': len(gained),
        'net_pairs': len(gained)-len(lost),
        'lost_unique_incidents': len(lost_ids),
        'gained_unique_incidents': len(gained_ids),
        'affected_unique_incidents': len(lost_ids | gained_ids),
        'incident_ids_both_lost_and_gained':
            len(lost_ids & gained_ids),
        'lost_incident_ids': sorted(lost_ids),
        'gained_incident_ids': sorted(gained_ids),
        'assignment_changed_stations':
            len(changed_stations),
        'loss_site_categories':
            dict(categories['LOST']),
        'gain_site_categories':
            dict(categories['GAINED']),
        'station_reconciliation_mismatches':
            station_mismatches,
        'top_loss_stations':
            lost_station_counts.most_common(8),
        'top_gain_stations':
            gained_station_counts.most_common(8),
        'top_loss_site_transitions': [
            {'old':old, 'new':new, 'pairs':n}
            for (old,new),n
            in transitions['LOST'].most_common(8)
        ],
        'top_gain_site_transitions': [
            {'old':old, 'new':new, 'pairs':n}
            for (old,new),n
            in transitions['GAINED'].most_common(8)
        ]
    }

    outputs.append(case_report)

    print('\n[2] CASE', index)
    print('MASK:', k[0])
    print('SITE_LOSS:', k[1], 'SITE_REPLICATE:', k[2])
    print('FROZEN:', frozen_total, 'REFITTED:', refit_total)
    print('LOST_PAIRS:', len(lost))
    print('GAINED_PAIRS:', len(gained))
    print('NET_PAIRS:', len(gained)-len(lost))
    print('LOST_UNIQUE_INCIDENTS:', len(lost_ids))
    print('GAINED_UNIQUE_INCIDENTS:', len(gained_ids))
    print('AFFECTED_UNIQUE_INCIDENTS:', len(lost_ids | gained_ids))
    print('BOTH_LOST_AND_GAINED_IDS:', len(lost_ids & gained_ids))
    print('ASSIGNMENT_CHANGED_STATIONS:', len(changed_stations))
    print('LOSS_SITE_CHANGE_TYPES:', dict(categories['LOST']))
    print('GAIN_SITE_CHANGE_TYPES:', dict(categories['GAINED']))
    print('TOP_LOSS_STATIONS:', lost_station_counts.most_common(5))
    print('TOP_GAIN_STATIONS:', gained_station_counts.most_common(5))
    print('STATION_TOTAL_MISMATCHES:', len(station_mismatches))

print('\n[3] CROSS-SCENARIO INCIDENT OVERLAP')
print('GLOBAL_LOST_UNIQUE_INCIDENTS:', len(global_lost))
print('GLOBAL_GAINED_UNIQUE_INCIDENTS:', len(global_gained))
print(
    'GLOBAL_AFFECTED_UNIQUE_INCIDENTS:',
    len(global_lost | global_gained)
)
print(
    'INCIDENTS_AFFECTED_IN_MULTIPLE_CASES:',
    sum(
        len(set(r['incident_number'] for r in affected)
            & {inc}) > 0 and len(cases)>1
        for inc,cases in cross_case_incidents.items()
    )
)

input_integrity = all(
    sha(p) == before[str(p.relative_to(R))]
    for p in FILES
)

if not input_integrity:
    issues.append('INPUT_HASH_CHANGED')

status = 'PASS' if not issues else 'REVIEW_REQUIRED'

O.mkdir(parents=True, exist_ok=True)

stamp = datetime.now(timezone.utc).strftime(
    '%Y%m%dT%H%M%S%fZ'
)

report_path = O / (
    'stage20d9_mechanism_audit_' + stamp + '.json'
)
affected_path = O / (
    'stage20d9_affected_pairs_' + stamp + '.csv'
)

report = {
    'stage': '0.20D-9',
    'status': status,
    'input_sha256': before,
    'issues': issues,
    'cases': outputs,
    'global_lost_unique_incidents': len(global_lost),
    'global_gained_unique_incidents': len(global_gained),
    'global_affected_unique_incidents':
        len(global_lost | global_gained),
    'limitations': [
        'The same historical incident can occur at multiple stations.',
        'Scenario repetitions are not independent missions.',
        'A changed site is an assignment association, not by itself a causal explanation.',
        'The outcomes are simulated counterfactuals, not observed EV mission outcomes.'
    ]
}

with report_path.open(
    'x', encoding='utf-8'
) as f:
    json.dump(report, f, indent=2, ensure_ascii=False)

if affected:
    with affected_path.open(
        'x', newline='', encoding='utf-8'
    ) as f:
        writer = csv.DictWriter(
            f, fieldnames=list(affected[0])
        )
        writer.writeheader()
        writer.writerows(affected)

print('\n[4] VALIDATION')
print('STATUS:', status)
print('ISSUES:', issues)
print('AFFECTED_PAIR_ROWS:', len(affected))
print('REPORT:', report_path.relative_to(R))
print('AFFECTED_PAIRS:', affected_path.relative_to(R))
print('INPUT_FILES_UNCHANGED:', input_integrity)
print('STAGE20D9_DONE')
