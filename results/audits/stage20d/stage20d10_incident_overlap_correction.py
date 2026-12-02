from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import csv
import hashlib
import json
import sys

R = Path('/home/msoylu/alper/FromNCharge')
O = R / 'results/audits/stage20d'

EVENTS = O / (
    'stage20d8_event_level_outcomes_'
    '20261123T165540554279Z.csv'
)

AUDIT9 = O / (
    'stage20d9_mechanism_audit_'
    '20261123T165833040819Z.json'
)

for p in (EVENTS, AUDIT9):
    if not p.is_file():
        sys.exit('STOP_MISSING: ' + str(p))

def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1048576), b''):
            h.update(chunk)
    return h.hexdigest()

def load_csv(path):
    with path.open(newline='', encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))

def case_key(r):
    return (
        r['mask_id'],
        round(float(r['site_loss_fraction']), 8),
        int(r['site_replicate']),
        int(r['ports_per_site']),
        r['profile'],
        round(float(r['starting_soc']), 8)
    )

source_hash = sha(EVENTS)
audit_hash = sha(AUDIT9)

rows = load_csv(EVENTS)
prior = json.loads(AUDIT9.read_text(encoding='utf-8'))

if prior.get('status') != 'PASS':
    sys.exit('STOP: Previous event audit not PASS')

by_case = defaultdict(list)

for r in rows:
    by_case[case_key(r)].append(r)

if len(rows) != 9288 or len(by_case) != 3:
    sys.exit('STOP: Event dataset dimensions changed')

expected = {}

for r in prior['cases']:
    k = case_key(r)
    if k in expected:
        sys.exit('STOP: Duplicate prior case')
    expected[k] = r

if set(expected) != set(by_case):
    sys.exit('STOP: Case identity mismatch')

print('=' * 70)
print('FROMNCHARGE STAGE 0.20D-10')
print('CORRECTED CROSS-SCENARIO INCIDENT OVERLAP')
print('=' * 70)

case_results = []
incident_cases = defaultdict(set)
incident_changes = defaultdict(list)
all_lost = set()
all_gained = set()
issues = []

global_loss_types = Counter()
global_gain_types = Counter()

for index, key in enumerate(sorted(by_case), 1):
    group = by_case[key]
    old = expected[key]

    seen_pairs = set()
    affected_ids = set()
    lost_ids = set()
    gained_ids = set()
    loss_types = Counter()
    gain_types = Counter()
    station_assignments = defaultdict(set)
    station_effects = defaultdict(Counter)
    changed_without_site_switch = 0

    for r in group:
        station = r['station_name']
        incident = r['incident_number'].strip()

        if not incident:
            issues.append('EMPTY_INCIDENT_ID')

        pair = (station, incident)

        if pair in seen_pairs:
            issues.append('DUPLICATE_PAIR_CASE_' + str(index))

        seen_pairs.add(pair)

        old_site = r['frozen_site_osm']
        new_site = r['refitted_site_osm']

        station_assignments[station].add(
            (old_site, new_site)
        )

        frozen = int(r['frozen_feasible'])
        refit = int(r['refitted_feasible'])

        if frozen not in (0, 1) or refit not in (0, 1):
            issues.append('INVALID_BINARY_OUTCOME')

        outcome = (
            'LOST' if frozen == 1 and refit == 0
            else 'GAINED' if frozen == 0 and refit == 1
            else 'UNCHANGED'
        )

        if outcome != r['decision_change']:
            issues.append('OUTCOME_LABEL_MISMATCH')

        if outcome == 'UNCHANGED':
            continue

        affected_ids.add(incident)
        incident_cases[incident].add(index)

        if old_site == new_site:
            kind = 'SAME_SITE'
            changed_without_site_switch += 1
        elif old_site == 'NONE':
            kind = 'NEW_ASSIGNMENT'
        elif new_site == 'NONE':
            kind = 'ASSIGNMENT_REMOVED'
        else:
            kind = 'DIFFERENT_SITE'

        station_effects[station][outcome] += 1

        incident_changes[incident].append({
            'case': index,
            'station': station,
            'outcome': outcome,
            'old_site': old_site,
            'new_site': new_site,
            'change_type': kind
        })

        if outcome == 'LOST':
            lost_ids.add(incident)
            all_lost.add(incident)
            loss_types[kind] += 1
            global_loss_types[kind] += 1
        else:
            gained_ids.add(incident)
            all_gained.add(incident)
            gain_types[kind] += 1
            global_gain_types[kind] += 1

    lost_pairs = sum(loss_types.values())
    gained_pairs = sum(gain_types.values())

    if len(group) != 3096 or len(seen_pairs) != 3096:
        issues.append('CASE_SIZE_' + str(index))

    if any(
        len(v) != 1
        for v in station_assignments.values()
    ):
        issues.append(
            'NONCONSTANT_STATION_ASSIGNMENT_'
            + str(index)
        )

    if (
        lost_pairs != int(old['lost_pairs'])
        or gained_pairs != int(old['gained_pairs'])
        or len(lost_ids) != int(old['lost_unique_incidents'])
        or len(gained_ids) != int(old['gained_unique_incidents'])
        or len(affected_ids) != int(old['affected_unique_incidents'])
    ):
        issues.append(
            'PREVIOUS_AUDIT_RECONCILIATION_'
            + str(index)
        )

    result = {
        'case': index,
        'mask_id': key[0],
        'site_loss_fraction': key[1],
        'site_replicate': key[2],
        'lost_pairs': lost_pairs,
        'gained_pairs': gained_pairs,
        'affected_unique_incidents': len(affected_ids),
        'lost_unique_incidents': len(lost_ids),
        'gained_unique_incidents': len(gained_ids),
        'both_lost_and_gained_incidents':
            len(lost_ids & gained_ids),
        'lost_and_gained_incident_ids':
            sorted(lost_ids & gained_ids),
        'loss_types': dict(loss_types),
        'gain_types': dict(gain_types),
        'changed_outcomes_without_site_switch':
            changed_without_site_switch,
        'stations_with_any_changed_outcome':
            sum(bool(v) for v in station_effects.values())
    }

    case_results.append(result)

    print('\nCASE:', index)
    print('MASK:', key[0])
    print('SITE_REPLICATE:', key[2])
    print('LOST_PAIRS:', lost_pairs)
    print('GAINED_PAIRS:', gained_pairs)
    print('AFFECTED_UNIQUE_INCIDENTS:', len(affected_ids))
    print('BOTH_LOST_AND_GAINED:', len(lost_ids & gained_ids))
    print('LOSS_TYPES:', dict(loss_types))
    print('GAIN_TYPES:', dict(gain_types))
    print(
        'OUTCOME_CHANGES_WITHOUT_SITE_SWITCH:',
        changed_without_site_switch
    )

affected_multiple = {
    incident: sorted(cases)
    for incident, cases in incident_cases.items()
    if len(cases) > 1
}

global_affected = set(incident_cases)

print('\n[CROSS-SCENARIO CORRECTION]')
print('LOST_PAIR_TOTAL:', sum(global_loss_types.values()))
print('GAINED_PAIR_TOTAL:', sum(global_gain_types.values()))
print('GLOBAL_DISTINCT_LOST_INCIDENTS:', len(all_lost))
print('GLOBAL_DISTINCT_GAINED_INCIDENTS:', len(all_gained))
print('GLOBAL_DISTINCT_AFFECTED_INCIDENTS:', len(global_affected))
print('INCIDENTS_AFFECTED_IN_MULTIPLE_CASES:', len(affected_multiple))
print('INCIDENTS_BOTH_LOST_AND_GAINED:', len(all_lost & all_gained))
print('GLOBAL_LOSS_TYPES:', dict(global_loss_types))
print('GLOBAL_GAIN_TYPES:', dict(global_gain_types))

checks = {
    '9288_event_rows': len(rows) == 9288,
    'three_cases': len(case_results) == 3,
    '58_lost_pairs': sum(global_loss_types.values()) == 58,
    '40_gained_pairs': sum(global_gain_types.values()) == 40,
    '95_distinct_affected_incidents': len(global_affected) == 95,
    'zero_cross_case_affected_overlap':
        len(affected_multiple) == 0,
    'three_both_lost_and_gained_incidents':
        len(all_lost & all_gained) == 3,
    'all_changed_outcomes_have_site_switch':
        all(
            r['changed_outcomes_without_site_switch'] == 0
            for r in case_results
        ),
    'prior_case_counts_reproduced': not issues
}

integrity = (
    sha(EVENTS) == source_hash
    and sha(AUDIT9) == audit_hash
)

checks['inputs_unchanged'] = integrity

status = (
    'PASS' if all(checks.values())
    else 'REVIEW_REQUIRED'
)

O.mkdir(parents=True, exist_ok=True)

stamp = datetime.now(timezone.utc).strftime(
    '%Y%m%dT%H%M%S%fZ'
)

report_path = O / (
    'stage20d10_corrected_incident_overlap_'
    + stamp + '.json'
)

incident_path = O / (
    'stage20d10_affected_incident_map_'
    + stamp + '.csv'
)

report = {
    'stage': '0.20D-10',
    'status': status,
    'source_sha256': source_hash,
    'prior_audit_sha256': audit_hash,
    'validation_checks': checks,
    'issues': issues,
    'cases': case_results,
    'global_unique_affected_incidents': len(global_affected),
    'affected_incidents_in_multiple_cases': affected_multiple,
    'global_loss_types': dict(global_loss_types),
    'global_gain_types': dict(global_gain_types),
    'corrects_stage20d9_console_overlap_count': True,
    'note': (
        'Cross-case overlap is computed using changed '
        'outcomes only, not all evaluated incident rows.'
    ),
    'limitations': [
        'Selected negative scenarios are not a random sample.',
        'Station-incident pairs are not independent actual missions.',
        'Site switching is a modeled policy change.',
        'Real emergency EV charging outcomes were not observed.'
    ]
}

report_path.write_text(
    json.dumps(
        report,
        indent=2,
        ensure_ascii=False
    ) + '\n',
    encoding='utf-8'
)

with incident_path.open(
    'x', newline='', encoding='utf-8'
) as f:
    writer = csv.writer(f)
    writer.writerow([
        'incident_number',
        'affected_case_count',
        'affected_cases',
        'lost_pair_count',
        'gained_pair_count',
        'affected_station_count'
    ])

    for incident in sorted(global_affected):
        changes = incident_changes[incident]

        writer.writerow([
            incident,
            len(incident_cases[incident]),
            ';'.join(
                map(str, sorted(incident_cases[incident]))
            ),
            sum(x['outcome'] == 'LOST' for x in changes),
            sum(x['outcome'] == 'GAINED' for x in changes),
            len({x['station'] for x in changes})
        ])

print('\n[VALIDATION]')
for name, valid in checks.items():
    print(name.upper(), 'PASS' if valid else 'FAIL')

print('STATUS:', status)
print('ISSUES:', issues)
print('REPORT:', report_path.relative_to(R))
print('INCIDENT_MAP:', incident_path.relative_to(R))
print('STAGE20D10_DONE')
