from pathlib import Path
from collections import defaultdict, Counter
from datetime import datetime, timezone
import csv
import json
import hashlib
import statistics

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
O = R / 'results/audits/stage21e'

FILES = {
    'scenarios': T / 'stage16d_london_equal164_charge_mission_scenarios.csv',
    'stations': T / 'stage16d_london_equal164_station_outcomes.csv',
    'prior': R / 'results/audits/stage21d/stage21d_practical_impact_20261125T171639203575Z.json'
}

for name, path in FILES.items():
    if not path.is_file():
        raise SystemExit('STOP_MISSING_' + name)

def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1048576), b''):
            h.update(chunk)
    return h.hexdigest()

def load(path):
    with path.open(newline='', encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))

def key(r):
    return (
        r['mask_id'],
        round(float(r['site_loss_fraction']), 8),
        int(r['site_replicate']),
        int(r['ports_per_site']),
        r['vehicle_profile']
    )

def save_csv(path, rows):
    with path.open('x', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

hashes = {n: sha(p) for n, p in FILES.items()}

prior = json.loads(FILES['prior'].read_text(encoding='utf-8'))

if prior.get('status') != 'PASS':
    raise SystemExit('STOP_PREVIOUS_STAGE_STATUS')

source = load(FILES['scenarios'])
stations = load(FILES['stations'])

if len(source) != 1056 or len(stations) != 106656:
    raise SystemExit('STOP_SOURCE_COVERAGE')

primary = {
    key(r): r
    for r in source
    if r['road_variant'] != 'corridor_q50_repeat'
}

if len(primary) != 1024:
    raise SystemExit('STOP_PRIMARY_SCENARIOS')

groups = defaultdict(list)

for row in stations:
    k = key(row)
    if k in primary:
        groups[k].append(row)

if set(groups) != set(primary):
    raise SystemExit('STOP_STATION_SCENARIO_KEYS')

scenario_records = []
affected_station_records = []
station_frequency = Counter()
mixed_total = 0

for k, scenario in sorted(primary.items()):
    group = groups[k]

    if (
        len(group) != 101
        or len({x['station_name'] for x in group}) != 101
    ):
        raise SystemExit('STOP_STATION_IDENTITY')

    total_n = 0
    total_old = 0
    total_frozen = 0
    total_refit = 0

    gained_stations = 0
    lost_stations = 0
    gross_station_gain = 0
    gross_station_loss = 0

    severe_5 = 0
    severe_10 = 0
    relative_20 = 0
    relative_50 = 0
    maximum_loss = 0
    maximum_loss_fraction = 0.0

    worst_station = ''
    worst_denominator = 0
    eligible_relative_stations = 0

    for row in group:
        name = row['station_name']
        n = int(row['holdout_pairs'])
        old = int(row['old_feasible'])
        frozen = int(row['frozen_feasible'])
        refit = int(row['refitted_feasible'])

        if not (
            0 <= old <= n
            and 0 <= frozen <= n
            and 0 <= refit <= n
        ):
            raise SystemExit('STOP_INVALID_STATION_COUNT')

        total_n += n
        total_old += old
        total_frozen += frozen
        total_refit += refit

        net = refit - frozen
        loss = max(0, -net)
        gain = max(0, net)

        if gain:
            gained_stations += 1
            gross_station_gain += gain

        if loss:
            lost_stations += 1
            gross_station_loss += loss
            station_frequency[name] += 1

            if loss > maximum_loss:
                maximum_loss = loss
                worst_station = name
                worst_denominator = n

        if loss >= 5:
            severe_5 += 1

        if loss >= 10:
            severe_10 += 1

        # A separate stability threshold for local percentages.
        if n >= 20:
            eligible_relative_stations += 1
            rate = loss / n

            if rate >= 0.20:
                relative_20 += 1

            if rate >= 0.50:
                relative_50 += 1

            maximum_loss_fraction = max(
                maximum_loss_fraction, rate
            )

        if loss:
            affected_station_records.append({
                'mask_id': k[0],
                'site_loss_fraction': k[1],
                'site_replicate': k[2],
                'ports_per_site': k[3],
                'vehicle_profile': k[4],
                'station_name': name,
                'holdout_pairs': n,
                'frozen_feasible': frozen,
                'refitted_feasible': refit,
                'station_net_loss_pairs': loss,
                'net_loss_per_holdout_pair_pct':
                    round(100 * loss / n, 6) if n else '',
                'station_relative_count_reduction_pct':
                    round(100 * loss / frozen, 6)
                    if frozen else '',
                'at_least_20_holdout_pairs': int(n >= 20)
            })

    historical = (
        int(scenario['holdout_pairs']),
        int(scenario['old_charging_feasible']),
        int(scenario['frozen_charging_feasible']),
        int(scenario['refitted_charging_feasible'])
    )

    recalculated = (
        total_n,
        total_old,
        total_frozen,
        total_refit
    )

    if historical != recalculated or total_n != 3096:
        raise SystemExit('STOP_SCENARIO_TOTALS')

    delta = total_refit - total_frozen

    if gross_station_gain - gross_station_loss != delta:
        raise SystemExit('STOP_SIGNED_BALANCE')

    mixed = int(
        gained_stations > 0 and lost_stations > 0
    )
    mixed_total += mixed

    scenario_records.append({
        'mask_id': k[0],
        'road_variant': scenario['road_variant'],
        'site_loss_fraction': k[1],
        'site_replicate': k[2],
        'ports_per_site': k[3],
        'vehicle_profile': k[4],
        'starting_soc': scenario['starting_soc'],
        'net_gain_pairs': delta,
        'net_effect_pp': 100 * delta / 3096,
        'mixed_station_outcomes': mixed,
        'stations_with_net_gain': gained_stations,
        'stations_with_net_loss': lost_stations,
        'gross_station_gain_pairs': gross_station_gain,
        'gross_station_loss_pairs': gross_station_loss,
        'stations_losing_at_least_5_pairs': severe_5,
        'stations_losing_at_least_10_pairs': severe_10,
        'stations_with_20pct_net_loss_n20': relative_20,
        'stations_with_50pct_net_loss_n20': relative_50,
        'stations_eligible_n20': eligible_relative_stations,
        'maximum_station_net_loss_pairs': maximum_loss,
        'maximum_station_net_loss_pct_n20':
            round(100 * maximum_loss_fraction, 6),
        'largest_absolute_loss_station': worst_station,
        'largest_absolute_loss_station_pairs': worst_denominator
    })

if mixed_total != 206:
    raise SystemExit('STOP_MIXED_SCENARIOS')

signs = Counter(
    'POSITIVE' if r['net_gain_pairs'] > 0
    else 'NEGATIVE' if r['net_gain_pairs'] < 0
    else 'ZERO'
    for r in scenario_records
)

if signs != Counter({
    'POSITIVE': 710,
    'ZERO': 292,
    'NEGATIVE': 22
}):
    raise SystemExit('STOP_SIGN_COUNTS')

by_loss = defaultdict(list)

for r in scenario_records:
    by_loss[r['site_loss_fraction']].append(r)

def summarize(group):
    return {
        'configurations': len(group),
        'mixed_station_outcomes': sum(
            r['mixed_station_outcomes'] for r in group
        ),
        'configurations_with_loss_ge_5': sum(
            r['stations_losing_at_least_5_pairs'] > 0
            for r in group
        ),
        'configurations_with_loss_ge_10': sum(
            r['stations_losing_at_least_10_pairs'] > 0
            for r in group
        ),
        'configurations_with_20pct_local_loss_n20': sum(
            r['stations_with_20pct_net_loss_n20'] > 0
            for r in group
        ),
        'configurations_with_50pct_local_loss_n20': sum(
            r['stations_with_50pct_net_loss_n20'] > 0
            for r in group
        ),
        'max_station_loss_pairs': max(
            r['maximum_station_net_loss_pairs']
            for r in group
        ),
        'mean_worst_station_loss_pairs':
            round(statistics.mean(
                r['maximum_station_net_loss_pairs']
                for r in group
            ), 6),
        'mean_gross_station_loss_pairs':
            round(statistics.mean(
                r['gross_station_loss_pairs']
                for r in group
            ), 6)
    }

loss_reports = {
    str(k): summarize(v)
    for k, v in sorted(by_loss.items())
}

# Match the same road mask, replicate, ports and profile
# at 50% and 90% infrastructure loss.
matched = defaultdict(dict)

for r in scenario_records:
    if r['site_loss_fraction'] not in (0.5, 0.9):
        continue

    comparison_key = (
        r['mask_id'],
        r['site_replicate'],
        r['ports_per_site'],
        r['vehicle_profile'],
        r['starting_soc']
    )

    level = r['site_loss_fraction']

    if level in matched[comparison_key]:
        raise SystemExit('STOP_DUPLICATE_MATCHED_CONDITION')

    matched[comparison_key][level] = r

if len(matched) != 384 or any(
    set(v) != {0.5, 0.9}
    for v in matched.values()
):
    raise SystemExit('STOP_MATCHED_PAIR_COVERAGE')

transitions = Counter()
profile_transitions = defaultdict(Counter)

for comparison_key, pair in matched.items():
    a = pair[0.5]
    b = pair[0.9]

    transition = (
        int(a['mixed_station_outcomes']),
        int(b['mixed_station_outcomes'])
    )

    transitions[transition] += 1
    profile_transitions[a['vehicle_profile']][transition] += 1

if (
    transitions[(1, 0)] + transitions[(1, 1)] != 31
    or transitions[(0, 1)] + transitions[(1, 1)] != 166
):
    raise SystemExit('STOP_PAIRED_MIXED_RECONCILIATION')

# Verify the previously identified high-impact example.
negative_c = [
    r for r in affected_station_records
    if r['mask_id'] == 'corridor_q75__equal164__rep00'
    and r['site_loss_fraction'] == 0.9
    and r['site_replicate'] == 3
    and r['ports_per_site'] == 1
    and r['vehicle_profile'] == 'scenario_M'
]

expected_c = {
    'Dockhead': (22, 23),
    'Brixton': (12, 49),
    'Islington': (1, 51)
}

if {
    r['station_name']: (
        r['station_net_loss_pairs'],
        r['holdout_pairs']
    )
    for r in negative_c
} != expected_c:
    raise SystemExit('STOP_NEGATIVE_C_RECONCILIATION')

source_intact = all(
    sha(p) == hashes[name]
    for name, p in FILES.items()
)

if not source_intact:
    raise SystemExit('STOP_SOURCE_HASH')

O.mkdir(parents=True, exist_ok=True)
stamp = datetime.now(timezone.utc).strftime(
    '%Y%m%dT%H%M%S%fZ'
)

case_csv = O / (
    'stage21e_scenario_risk_' + stamp + '.csv'
)
station_csv = O / (
    'stage21e_station_net_losses_' + stamp + '.csv'
)
audit_json = O / (
    'stage21e_local_risk_audit_' + stamp + '.json'
)

save_csv(case_csv, scenario_records)
save_csv(station_csv, affected_station_records)

report = {
    'stage': '0.21E',
    'status': 'PASS',
    'input_sha256': hashes,
    'scenario_count': len(scenario_records),
    'signs': dict(signs),
    'risk_by_site_loss': loss_reports,
    'paired_50_90_scenario_count': len(matched),
    'paired_mixed_outcome_transitions': {
        'neither': transitions[(0, 0)],
        'only_50': transitions[(1, 0)],
        'only_90': transitions[(0, 1)],
        'both': transitions[(1, 1)]
    },
    'paired_transitions_by_profile': {
        profile: {
            f'{a}_to_{b}': count
            for (a, b), count in counter.items()
        }
        for profile, counter in profile_transitions.items()
    },
    'stations_most_frequently_showing_net_loss':
        station_frequency.most_common(10),
    'negative_c_station_losses': negative_c,
    'local_percent_denominator_threshold': 20,
    'source_files_unchanged': source_intact,
    'interpretation': (
        'Station net-count effects under repeated '
        'counterfactual configurations. The local percentage '
        'is normalized by each stations historical holdout '
        'pair count, and the secondary rate by its frozen '
        'feasible count.'
    )
}

with audit_json.open('x', encoding='utf-8') as f:
    json.dump(
        report,
        f,
        indent=2,
        ensure_ascii=False
    )

print('=' * 72)
print('FROMNCHARGE STAGE 0.21E')
print('LOCAL IMPACT DISTRIBUTION AND PAIRED SITE-LOSS AUDIT')
print('=' * 72)

print('STATUS: PASS')
print('PRIMARY_SCENARIOS:', len(scenario_records))
print('MIXED_SCENARIOS:', mixed_total)
print('SIGN_COUNTS:', dict(signs))

for level, values in loss_reports.items():
    print('SITE_LOSS:', level)
    print('RISK_SUMMARY:', json.dumps(values))

print('MATCHED_50_90_PAIRS:', len(matched))
print('PAIRED_MIXED_TRANSITIONS:', {
    'NEITHER': transitions[(0, 0)],
    'ONLY_50': transitions[(1, 0)],
    'ONLY_90': transitions[(0, 1)],
    'BOTH': transitions[(1, 1)]
})

print(
    'PROFILE_TRANSITIONS:',
    json.dumps(
        report['paired_transitions_by_profile']
    )
)

print(
    'MOST_FREQUENTLY_AFFECTED_STATIONS:',
    station_frequency.most_common(10)
)

print(
    'NEGATIVE_C_EXAMPLE:',
    [(r['station_name'],
      r['station_net_loss_pairs'],
      r['holdout_pairs'])
     for r in negative_c]
)

print('SOURCE_FILES_UNCHANGED:', source_intact)
print('SCENARIO_CSV:', case_csv.relative_to(R))
print('STATION_CSV:', station_csv.relative_to(R))
print('AUDIT_JSON:', audit_json.relative_to(R))
print('STAGE21E_DONE')
