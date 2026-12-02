from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import csv
import hashlib
import json
import math
import statistics
import sys

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
O = R / 'results/audits/stage20d'

files = {
    'scenarios':
        T/'stage16d_london_equal164_charge_mission_scenarios.csv',
    'stations':
        T/'stage16d_london_equal164_station_outcomes.csv',
    'upstream':
        T/'stage16d_london_equal164_charge_mission_audit.json',
    'manuscript':
        T/'stage16f_london_manuscript_ready_audit.json',
    'bootstrap':
        T/'stage16e_london_station_cluster_audit.json'
}

for name, p in files.items():
    if not p.is_file():
        sys.exit('STOP_MISSING_INPUT ' + name + ' ' + str(p))

def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(1048576), b''):
            h.update(block)
    return h.hexdigest()

def read(p):
    with p.open(newline='', encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))

def integer(v):
    f = float(v)
    if not math.isfinite(f) or not f.is_integer() or f < 0:
        raise ValueError('Invalid nonnegative integer: ' + repr(v))
    return int(f)

def group_key(r):
    return (
        r['mask_id'],
        round(float(r['site_loss_fraction']), 8),
        integer(r['site_replicate']),
        integer(r['ports_per_site']),
        r['vehicle_profile']
    )

hashes = {name: sha(p) for name, p in files.items()}

upstream = json.loads(
    files['upstream'].read_text(encoding='utf-8-sig')
)
manuscript = json.loads(
    files['manuscript'].read_text(encoding='utf-8-sig')
)
bootstrap = json.loads(
    files['bootstrap'].read_text(encoding='utf-8-sig')
)

if (
    upstream.get('scenario_sha256') != hashes['scenarios']
    or upstream.get('station_sha256') != hashes['stations']
):
    sys.exit('STOP_UPSTREAM_HASH_MISMATCH')

scenarios = read(files['scenarios'])
stations = read(files['stations'])

print('=' * 70)
print('FROMNCHARGE STAGE 0.20D-11')
print('FULL LONDON GRID: SIGNED EFFECT AND STATION AUDIT')
print('=' * 70)

print('SCENARIO_ROWS:', len(scenarios))
print('STATION_ROWS:', len(stations))
print(
    'PRIMARY_MASKS_UPSTREAM:',
    manuscript.get('primary_road_masks')
)
print(
    'CONTROL_MASKS_UPSTREAM:',
    manuscript.get('control_masks')
)

if len(scenarios) != 1056 or len(stations) != 106656:
    sys.exit('STOP_ROW_COUNTS_CHANGED')

scenario_lookup = {}

for row in scenarios:
    k = group_key(row)
    if k in scenario_lookup:
        sys.exit('STOP_DUPLICATE_SCENARIO_KEY')
    scenario_lookup[k] = row

aggregates = defaultdict(Counter)
station_names = defaultdict(set)

for row in stations:
    k = group_key(row)

    if k not in scenario_lookup:
        sys.exit('STOP_UNMATCHED_STATION_GROUP')

    name = row['station_name']

    if name in station_names[k]:
        sys.exit('STOP_DUPLICATE_STATION')

    station_names[k].add(name)

    n = integer(row['holdout_pairs'])
    old = integer(row['old_feasible'])
    frozen = integer(row['frozen_feasible'])
    refit = integer(row['refitted_feasible'])

    if any(x > n for x in (old, frozen, refit)):
        sys.exit('STOP_STATION_OUTCOME_EXCEEDS_PAIRS')

    a = aggregates[k]

    a['pairs'] += n
    a['old'] += old
    a['frozen'] += frozen
    a['refit'] += refit

    if refit > frozen:
        a['gain_stations'] += 1
        a['gross_gain'] += refit - frozen
    elif refit < frozen:
        a['loss_stations'] += 1
        a['gross_loss'] += frozen - refit
    else:
        a['unchanged_stations'] += 1

rows = []

for k, row in scenario_lookup.items():
    a = aggregates[k]

    if len(station_names[k]) != 101:
        sys.exit('STOP_STATION_COVERAGE')

    n = integer(row['holdout_pairs'])
    old = integer(row['old_charging_feasible'])
    frozen = integer(row['frozen_charging_feasible'])
    refit = integer(row['refitted_charging_feasible'])

    if (
        a['pairs'], a['old'], a['frozen'], a['refit']
    ) != (n, old, frozen, refit):
        sys.exit('STOP_STATION_TOTAL_MISMATCH')

    if n != 3096:
        sys.exit('STOP_HOLDOUT_DENOMINATOR')

    if a['gross_gain'] - a['gross_loss'] != refit - frozen:
        sys.exit('STOP_GAIN_LOSS_BALANCE')

    pp = 100 * (refit - frozen) / n

    if abs(float(row['refit_vs_frozen_pp']) - pp) > 0.00000051:
        sys.exit('STOP_PERCENTAGE_POINT_MISMATCH')

    if str(row['holdout_used_for_fit']).strip() not in ('0', '0.0'):
        sys.exit('STOP_HOLDOUT_FIT_FLAG')

    if str(row['observed_outage']).strip() not in ('0', '0.0'):
        sys.exit('STOP_OBSERVED_OUTAGE_FLAG')

    sign = (
        'POSITIVE' if refit > frozen
        else 'NEGATIVE' if refit < frozen
        else 'ZERO'
    )

    rows.append({
        'mask_id': k[0],
        'road_variant': row['road_variant'],
        'site_loss_fraction': k[1],
        'site_replicate': k[2],
        'ports_per_site': k[3],
        'vehicle_profile': k[4],
        'starting_soc': row['starting_soc'],
        'holdout_pairs': n,
        'frozen_feasible': frozen,
        'refitted_feasible': refit,
        'delta_pairs': refit-frozen,
        'delta_pp': pp,
        'sign': sign,
        'gross_station_gain': a['gross_gain'],
        'gross_station_loss': a['gross_loss'],
        'station_gain_count': a['gain_stations'],
        'station_loss_count': a['loss_stations'],
        'simultaneous_gain_and_loss': int(
            a['gross_gain'] > 0 and a['gross_loss'] > 0
        )
    })

signs = Counter(x['sign'] for x in rows)

if signs != Counter({
    'POSITIVE': 732,
    'ZERO': 302,
    'NEGATIVE': 22
}):
    sys.exit('STOP_HISTORICAL_SIGN_COUNTS: ' + str(signs))

print('\n[1] WHOLE-GRID VERIFICATION')

print('ROAD_VARIANTS:', dict(
    Counter(x['road_variant'] for x in rows)
))
print('DISTINCT_MASKS:', len({
    x['mask_id'] for x in rows
}))
print('POSITIVE:', signs['POSITIVE'])
print('ZERO:', signs['ZERO'])
print('NEGATIVE:', signs['NEGATIVE'])

print(
    'SIMULTANEOUS_GAIN_AND_LOSS_SCENARIOS:',
    sum(x['simultaneous_gain_and_loss'] for x in rows)
)
print(
    'POSITIVE_SCENARIOS_WITH_STATION_LOSS:',
    sum(
        x['sign'] == 'POSITIVE'
        and x['gross_station_loss'] > 0
        for x in rows
    )
)
print(
    'ZERO_SCENARIOS_WITH_OFFSETTING_CHANGES:',
    sum(
        x['sign'] == 'ZERO'
        and x['gross_station_gain'] > 0
        for x in rows
    )
)
print(
    'NEGATIVE_SCENARIOS_WITH_STATION_GAIN:',
    sum(
        x['sign'] == 'NEGATIVE'
        and x['gross_station_gain'] > 0
        for x in rows
    )
)

dimensions = {
    'overall':
        lambda x: ('ALL_33_MASKS',),
    'road_variant':
        lambda x: (x['road_variant'],),
    'site_loss_fraction':
        lambda x: (str(x['site_loss_fraction']),),
    'ports_per_site':
        lambda x: (str(x['ports_per_site']),),
    'vehicle_profile':
        lambda x: (x['vehicle_profile'],),
    'road_and_loss':
        lambda x: (
            x['road_variant'],
            str(x['site_loss_fraction'])
        ),
    'road_loss_and_profile':
        lambda x: (
            x['road_variant'],
            str(x['site_loss_fraction']),
            x['vehicle_profile']
        )
}

summary = []

for level, make_key in dimensions.items():
    buckets = defaultdict(list)

    for row in rows:
        buckets[make_key(row)].append(row)

    for key, group in sorted(buckets.items()):
        effects = [r['delta_pp'] for r in group]
        counts = Counter(r['sign'] for r in group)

        summary.append({
            'level': level,
            'group': ' | '.join(key),
            'scenario_rows': len(group),
            'distinct_masks': len({
                r['mask_id'] for r in group
            }),
            'positive': counts['POSITIVE'],
            'zero': counts['ZERO'],
            'negative': counts['NEGATIVE'],
            'mean_pp': round(statistics.mean(effects), 9),
            'median_pp': round(statistics.median(effects), 9),
            'min_pp': round(min(effects), 9),
            'max_pp': round(max(effects), 9),
            'both_gain_and_loss_scenarios': sum(
                r['simultaneous_gain_and_loss']
                for r in group
            ),
            'positive_with_station_losses': sum(
                r['sign'] == 'POSITIVE'
                and r['gross_station_loss'] > 0
                for r in group
            ),
            'negative_with_station_gains': sum(
                r['sign'] == 'NEGATIVE'
                and r['gross_station_gain'] > 0
                for r in group
            )
        })

for level in (
    'overall',
    'road_variant',
    'site_loss_fraction',
    'vehicle_profile'
):
    print('\n[2] STRATUM:', level)

    for r in summary:
        if r['level'] != level:
            continue

        print(
            r['group'],
            'N=', r['scenario_rows'],
            'MASKS=', r['distinct_masks'],
            'POS/ZERO/NEG=',
            (r['positive'], r['zero'], r['negative']),
            'MEAN_PP=', r['mean_pp'],
            'MEDIAN_PP=', r['median_pp'],
            'POSITIVE_WITH_STATION_LOSS=',
            r['positive_with_station_losses']
        )

print('\n[3] EXISTING BOOTSTRAP DESIGN')

for field in (
    'resampling_unit',
    'bootstrap_design',
    'road_masks_bootstrapped',
    'site_masks_bootstrapped',
    'overall_refit_minus_frozen_pp',
    'overall_refit_minus_frozen_cluster_p025_pp',
    'overall_refit_minus_frozen_cluster_p975_pp'
):
    if field in bootstrap:
        print(field.upper()+':', str(bootstrap[field])[:300])

print(
    'INTERPRETATION: Repeated scenario rows are '
    'not independent missions.'
)

O.mkdir(parents=True, exist_ok=True)

stamp = datetime.now(timezone.utc).strftime(
    '%Y%m%dT%H%M%S%fZ'
)

detail_path = O/(
    'stage20d11_full_grid_reconciled_' + stamp + '.csv'
)
strata_path = O/(
    'stage20d11_full_grid_strata_' + stamp + '.csv'
)
audit_path = O/(
    'stage20d11_full_grid_audit_' + stamp + '.json'
)

def save_csv(path, data):
    with path.open(
        'x', newline='', encoding='utf-8'
    ) as f:
        writer = csv.DictWriter(
            f, fieldnames=list(data[0])
        )
        writer.writeheader()
        writer.writerows(data)

save_csv(detail_path, rows)
save_csv(strata_path, summary)

unchanged = all(
    sha(p) == hashes[name]
    for name, p in files.items()
)

status = (
    'PASS' if unchanged
    else 'REVIEW_REQUIRED'
)

report = {
    'stage': '0.20D-11',
    'status': status,
    'source_sha256': hashes,
    'scenario_rows': len(rows),
    'station_rows': len(stations),
    'scenario_sign_counts': dict(signs),
    'full_grid_strata': summary,
    'station_reconciliation_pass': True,
    'input_files_unchanged': unchanged,
    'limitations': [
        'All 33 masks include one control mask.',
        'Repeated scenario rows share historical missions.',
        'Station aggregates are not distinct mission counts.',
        'Primary 32-mask results require separate interpretation.',
        'No observed emergency EV outcomes or road outages.'
    ]
}

with audit_path.open(
    'x', encoding='utf-8'
) as f:
    json.dump(
        report, f, indent=2, ensure_ascii=False
    )

print('\n[4] FINAL')
print('STATUS:', status)
print('DETAIL_CSV:', detail_path.relative_to(R))
print('STRATA_CSV:', strata_path.relative_to(R))
print('AUDIT_JSON:', audit_path.relative_to(R))
print('ORIGINAL_INPUTS_UNCHANGED:', unchanged)
print('STAGE20D11_DONE')
