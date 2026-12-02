from pathlib import Path
from collections import defaultdict, Counter
from datetime import datetime, timezone
import csv
import hashlib
import json
import math

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
O = R / 'results/audits/stage21y'
O.mkdir(parents=True, exist_ok=True)

A = T / 'stage16d_london_equal164_charge_mission_scenarios.csv'
B = T / 'stage16d_london_equal164_station_outcomes.csv'

def stop(message):
    raise RuntimeError('STOP_' + message)

def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1048576), b''):
            h.update(chunk)
    return h.hexdigest()

def read(path, fields):
    if not path.is_file():
        stop('MISSING_' + str(path))
    with path.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        missing = set(fields) - set(reader.fieldnames or [])
        if missing:
            stop('MISSING_COLUMNS_' + repr(sorted(missing)))
        return list(reader)

def integer(x):
    v = float(x)
    if not math.isfinite(v) or v < 0 or not v.is_integer():
        stop('INVALID_INTEGER_' + str(x))
    return int(v)

def key(r):
    return (
        r['mask_id'],
        round(float(r['site_loss_fraction']), 8),
        integer(r['site_replicate']),
        integer(r['ports_per_site']),
        r['vehicle_profile']
    )

sf = [
    'mask_id', 'road_variant', 'site_loss_fraction',
    'site_replicate', 'ports_per_site',
    'vehicle_profile', 'starting_soc',
    'reserve_policy', 'holdout_pairs',
    'frozen_charging_feasible',
    'refitted_charging_feasible'
]

stf = [
    'mask_id', 'site_loss_fraction', 'site_replicate',
    'ports_per_site', 'vehicle_profile', 'station_name',
    'holdout_pairs', 'frozen_feasible', 'refitted_feasible'
]

before = {str(p.relative_to(R)): sha(p) for p in (A, B)}
scenarios = read(A, sf)
stations = read(B, stf)

if len(scenarios) != 1056:
    stop('EXPECTED_1056_SCENARIOS')

if len(stations) != 1056 * 101:
    stop('EXPECTED_106656_STATION_ROWS')

primary = {}

for r in scenarios:
    if r['road_variant'] == 'corridor_q50_repeat':
        continue

    k = key(r)
    if k in primary:
        stop('DUPLICATE_SCENARIO')

    profile = r['vehicle_profile']
    if profile not in ('scenario_M', 'scenario_H'):
        stop('UNKNOWN_PROFILE')

    expected_soc = .15 if profile == 'scenario_M' else .25

    if not math.isclose(
        float(r['starting_soc']), expected_soc,
        abs_tol=1e-9
    ):
        stop('PROFILE_SOC_MISMATCH')

    if r['reserve_policy'] != 'physical_nonnegative':
        stop('PRIMARY_RESERVE_POLICY_MISMATCH')

    if integer(r['holdout_pairs']) != 3096:
        stop('INVALID_HOLDOUT_DENOMINATOR')

    primary[k] = r

if len(primary) != 1024:
    stop('EXPECTED_1024_PRIMARY_SCENARIOS')

if len({k[0] for k in primary}) != 32:
    stop('EXPECTED_32_PRIMARY_ROAD_MASKS')

grouped = defaultdict(list)

for r in stations:
    k = key(r)
    if k in primary:
        grouped[k].append(r)

records = []

for k, scenario in sorted(primary.items()):
    ss = grouped.get(k, [])

    if len(ss) != 101:
        stop('EXPECTED_101_STATIONS_' + str(k))

    names = [r['station_name'] for r in ss]

    if len(set(names)) != 101:
        stop('DUPLICATE_STATION_' + str(k))

    n_total = 0
    frozen_total = 0
    refit_total = 0
    gross_loss = 0
    gross_gain = 0
    worst_loss = 0
    worst_fraction_n20 = 0.0
    gained = 0
    lost = 0

    for r in ss:
        n = integer(r['holdout_pairs'])
        f = integer(r['frozen_feasible'])
        t = integer(r['refitted_feasible'])

        if not (0 <= f <= n and 0 <= t <= n):
            stop('STATION_FEASIBILITY_BOUND')

        n_total += n
        frozen_total += f
        refit_total += t

        loss = max(0, f - t)
        gain = max(0, t - f)

        gross_loss += loss
        gross_gain += gain

        gained += int(gain > 0)
        lost += int(loss > 0)

        worst_loss = max(worst_loss, loss)

        if n >= 20:
            worst_fraction_n20 = max(
                worst_fraction_n20,
                100.0 * loss / n
            )

    if n_total != 3096:
        stop('STATION_DENOMINATOR_RECONCILIATION')

    if frozen_total != integer(
        scenario['frozen_charging_feasible']
    ):
        stop('FROZEN_TOTAL_RECONCILIATION')

    if refit_total != integer(
        scenario['refitted_charging_feasible']
    ):
        stop('REFITTED_TOTAL_RECONCILIATION')

    delta = refit_total - frozen_total

    if delta != gross_gain - gross_loss:
        stop('SIGNED_STATION_DECOMPOSITION')

    records.append({
        'mask_id': k[0],
        'site_loss': k[1],
        'site_replicate': k[2],
        'ports': k[3],
        'profile': k[4],
        'soc': float(scenario['starting_soc']),
        'holdout_pairs': n_total,
        'frozen': frozen_total,
        'refitted': refit_total,
        'delta_pairs': delta,
        'delta_pp': 100.0 * delta / n_total,
        'gross_station_loss': gross_loss,
        'gross_station_gain': gross_gain,
        'stations_gained': gained,
        'stations_lost': lost,
        'mixed': int(gained > 0 and lost > 0),
        'worst_station_loss': worst_loss,
        'material_ge5': int(worst_loss >= 5),
        'material_ge10': int(worst_loss >= 10),
        'relative_ge20_n20': int(
            worst_fraction_n20 >= 20.0 - 1e-9
        ),
        'positive_with_ge5': int(
            delta > 0 and worst_loss >= 5
        )
    })

expected_counts = {0.0:128, .5:384, .9:384, 1.0:128}
expected_mixed = {0.0:9, .5:31, .9:166, 1.0:0}
expected_ge5 = {0.0:0, .5:0, .9:70, 1.0:0}
expected_ge10 = {0.0:0, .5:0, .9:24, 1.0:0}
expected_ge20 = {0.0:0, .5:0, .9:39, 1.0:0}

def summarize(items):
    n = len(items)
    return {
        'configurations': n,
        'positive': sum(x['delta_pairs'] > 0 for x in items),
        'zero': sum(x['delta_pairs'] == 0 for x in items),
        'negative': sum(x['delta_pairs'] < 0 for x in items),
        'mixed': sum(x['mixed'] for x in items),
        'material_ge5': sum(x['material_ge5'] for x in items),
        'material_ge10': sum(x['material_ge10'] for x in items),
        'relative_ge20_n20': sum(
            x['relative_ge20_n20'] for x in items
        ),
        'positive_with_ge5': sum(
            x['positive_with_ge5'] for x in items
        ),
        'mean_delta_pp': round(
            sum(x['delta_pp'] for x in items) / n, 6
        ) if n else None,
        'mean_gross_station_loss': round(
            sum(x['gross_station_loss'] for x in items) / n, 6
        ) if n else None
    }

overview = summarize(records)

if (
    overview['positive'],
    overview['zero'],
    overview['negative']
) != (710, 292, 22):
    stop('PRIMARY_OUTCOME_SIGN_COUNTS')

strata = []

for loss in (0.0, .5, .9, 1.0):
    subset = [
        x for x in records if x['site_loss'] == loss
    ]
    s = summarize(subset)

    if s['configurations'] != expected_counts[loss]:
        stop('SITE_LOSS_COUNT')

    if s['mixed'] != expected_mixed[loss]:
        stop('MIXED_COUNT')

    if s['material_ge5'] != expected_ge5[loss]:
        stop('GE5_COUNT')

    if s['material_ge10'] != expected_ge10[loss]:
        stop('GE10_COUNT')

    if s['relative_ge20_n20'] != expected_ge20[loss]:
        stop('GE20_RELATIVE_COUNT')

    if loss == .9 and s['positive_with_ge5'] != 53:
        stop('POSITIVE_GE5_COUNT')

    strata.append({
        'site_loss': loss,
        'profile': 'ALL',
        **s
    })

    for profile in ('scenario_M', 'scenario_H'):
        sub = [
            x for x in subset
            if x['profile'] == profile
        ]
        detail = summarize(sub)

        if len(sub) != expected_counts[loss] // 2:
            stop('PROFILE_BALANCE')

        strata.append({
            'site_loss': loss,
            'profile': profile,
            **detail
        })

after = {str(p.relative_to(R)): sha(p) for p in (A, B)}

if before != after:
    stop('SOURCE_HASH_CHANGED')

stamp = datetime.now(timezone.utc).strftime(
    '%Y%m%dT%H%M%S%fZ'
)

csv_path = O / f'stage21y3_profile_risk_{stamp}.csv'
json_path = O / f'stage21y3_profile_risk_{stamp}.json'

with csv_path.open('x', newline='', encoding='utf-8') as f:
    w = csv.DictWriter(f, fieldnames=list(strata[0]))
    w.writeheader()
    w.writerows(strata)

report = {
    'stage': '21Y-3',
    'status': 'PASS',
    'source_sha256': before,
    'primary': overview,
    'strata': strata,
    'interpretation': (
        'Repeated modeled station-incident feasibility '
        'configurations, not independent emergency events.'
    ),
    'primary_policy': 'physical_nonnegative',
    'limitations': [
        'M and H use different SOC assumptions',
        'Profile effects cannot be separated from SOC effects',
        'Reserve-at-every-leg is not evaluated on this full grid',
        'Site losses are hypothetical, not measured outage rates'
    ]
}

with json_path.open('x', encoding='utf-8') as f:
    json.dump(report, f, indent=2, ensure_ascii=False)

print('========== STAGE 21Y-3 PROFILE RISK ==========')
print('STATUS: PASS')
print('PRIMARY:', json.dumps(overview))

for s in strata:
    print('STRATUM:', json.dumps(s))

print('SOURCE_HASHES_UNCHANGED:', before == after)
print('REPORT:', json_path.relative_to(R))
print('CSV:', csv_path.relative_to(R))
print('SIMULATIONS_EXECUTED: NO')
print('STAGE21Y3_DONE')
