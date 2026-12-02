from pathlib import Path
from collections import defaultdict, Counter
from datetime import datetime, timezone
import csv
import hashlib
import json
import statistics

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
O = R / 'results/audits/stage21d'

S = T / 'stage16d_london_equal164_charge_mission_scenarios.csv'
U = T / 'stage16d_london_equal164_station_outcomes.csv'
P = R / 'results/audits/stage20d/stage20d12_primary32_audit_20261123T171020611317Z.json'

for p in (S, U, P):
    if not p.is_file():
        raise SystemExit('STOP_MISSING: ' + str(p))

def read_rows(p):
    with p.open(newline='', encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))

def digest(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(1048576), b''):
            h.update(block)
    return h.hexdigest()

def key(r):
    return (
        r['mask_id'],
        round(float(r['site_loss_fraction']), 8),
        int(r['site_replicate']),
        int(r['ports_per_site']),
        r['vehicle_profile']
    )

before = {
    str(p.relative_to(R)): digest(p)
    for p in (S, U, P)
}

prior = json.loads(P.read_text(encoding='utf-8'))

if prior.get('status') != 'PASS':
    raise SystemExit('STOP_PRIOR_AUDIT')

scenarios = read_rows(S)
stations = read_rows(U)

if len(scenarios) != 1056 or len(stations) != 106656:
    raise SystemExit('STOP_INPUT_SIZE')

primary = {
    key(r): r
    for r in scenarios
    if r['road_variant'] != 'corridor_q50_repeat'
}

if len(primary) != 1024:
    raise SystemExit('STOP_PRIMARY_SIZE')

aggregates = defaultdict(lambda: {
    'seen': set(),
    'pairs': 0,
    'old': 0,
    'frozen': 0,
    'refitted': 0,
    'gross_gain': 0,
    'gross_loss': 0,
    'loss_stations': 0,
    'gain_stations': 0,
    'worst': (0, '', 0)
})

case_c = []

for s in stations:
    k = key(s)

    if k not in primary:
        continue

    name = s['station_name']
    a = aggregates[k]

    if name in a['seen']:
        raise SystemExit('STOP_DUPLICATE_STATION')

    a['seen'].add(name)

    n = int(s['holdout_pairs'])
    old = int(s['old_feasible'])
    frozen = int(s['frozen_feasible'])
    refitted = int(s['refitted_feasible'])

    if (
        min(n, old, frozen, refitted) < 0
        or max(old, frozen, refitted) > n
    ):
        raise SystemExit('STOP_BAD_STATION_COUNTS')

    a['pairs'] += n
    a['old'] += old
    a['frozen'] += frozen
    a['refitted'] += refitted

    gain = max(0, refitted - frozen)
    loss = max(0, frozen - refitted)

    a['gross_gain'] += gain
    a['gross_loss'] += loss
    a['gain_stations'] += int(gain > 0)
    a['loss_stations'] += int(loss > 0)

    if loss > a['worst'][0]:
        a['worst'] = (loss, name, n)

    if (
        k == (
            'corridor_q75__equal164__rep00',
            0.9, 3, 1, 'scenario_M'
        )
        and loss > 0
    ):
        case_c.append({
            'station': name,
            'net_loss_pairs': loss,
            'holdout_pairs': n,
            'local_loss_pp': round(
                100 * loss / n, 5
            ) if n else None
        })

records = []

for k, row in sorted(primary.items()):
    a = aggregates[k]

    if len(a['seen']) != 101 or a['pairs'] != 3096:
        raise SystemExit('STOP_STATION_COVERAGE')

    historical = (
        int(row['old_charging_feasible']),
        int(row['frozen_charging_feasible']),
        int(row['refitted_charging_feasible'])
    )

    calculated = (
        a['old'],
        a['frozen'],
        a['refitted']
    )

    if calculated != historical:
        raise SystemExit(
            'STOP_SCENARIO_RECONCILIATION'
        )

    delta = a['refitted'] - a['frozen']

    if a['gross_gain'] - a['gross_loss'] != delta:
        raise SystemExit('STOP_GAIN_LOSS_BALANCE')

    records.append({
        'mask': k[0],
        'road_variant': row['road_variant'],
        'site_loss': k[1],
        'replicate': k[2],
        'ports': k[3],
        'profile': k[4],
        'delta_pairs': delta,
        'effect_pp': 100 * delta / 3096,
        'gross_station_gain': a['gross_gain'],
        'gross_station_loss': a['gross_loss'],
        'stations_gained': a['gain_stations'],
        'stations_lost': a['loss_stations'],
        'mixed': int(
            a['gross_gain'] > 0
            and a['gross_loss'] > 0
        ),
        'any_local_loss': int(
            a['gross_loss'] > 0
        ),
        'old_minus_frozen_pp':
            100 * (a['old'] - a['frozen']) / 3096,
        'old_minus_refitted_pp':
            100 * (a['old'] - a['refitted']) / 3096,
        'worst_station_loss_pairs':
            a['worst'][0],
        'worst_station':
            a['worst'][1],
        'worst_station_holdout_pairs':
            a['worst'][2]
    })

signs = Counter(
    'positive' if r['delta_pairs'] > 0
    else 'negative' if r['delta_pairs'] < 0
    else 'zero'
    for r in records
)

if signs != Counter({
    'positive': 710,
    'zero': 292,
    'negative': 22
}):
    raise SystemExit('STOP_SIGN_COUNTS')

by_loss = defaultdict(list)

for r in records:
    by_loss[r['site_loss']].append(r)

if (
    len(by_loss[0.5]) != 384
    or len(by_loss[0.9]) != 384
):
    raise SystemExit('STOP_SITE_LOSS_COUNTS')

if (
    sum(r['mixed'] for r in by_loss[0.5]) != 31
    or sum(r['mixed'] for r in by_loss[0.9]) != 166
):
    raise SystemExit('STOP_MIXED_COUNTS')

mean_effect = statistics.mean(
    r['effect_pp'] for r in records
)

mean_road_loss = statistics.mean(
    r['old_minus_frozen_pp']
    for r in records
)

mean_remaining_loss = statistics.mean(
    r['old_minus_refitted_pp']
    for r in records
)

if abs(
    mean_effect - prior['primary32']['mean_pp']
) > 0.000001:
    raise SystemExit('STOP_MEAN_RECONCILIATION')

if (
    abs(mean_road_loss - 2.210766) > 0.00001
    or abs(mean_remaining_loss - 1.876129) > 0.00001
):
    raise SystemExit(
        'STOP_ROAD_EFFECT_RECONCILIATION'
    )

mask_comparisons = []

for mask in sorted({
    r['mask'] for r in records
}):
    count50 = sum(
        r['mixed']
        for r in by_loss[0.5]
        if r['mask'] == mask
    )

    count90 = sum(
        r['mixed']
        for r in by_loss[0.9]
        if r['mask'] == mask
    )

    mask_comparisons.append({
        'mask': mask,
        'mixed_50_of_12': count50,
        'mixed_90_of_12': count90,
        'difference': count90 - count50
    })

if len(mask_comparisons) != 32:
    raise SystemExit('STOP_MASK_PAIRING')

risk_by_loss = {}

for level, group in sorted(by_loss.items()):
    risk_by_loss[str(level)] = {
        'configurations': len(group),
        'mixed': sum(
            r['mixed'] for r in group
        ),
        'any_station_loss': sum(
            r['any_local_loss'] for r in group
        ),
        'mean_gross_station_loss_pairs':
            round(statistics.mean(
                r['gross_station_loss']
                for r in group
            ), 5),
        'mean_gross_station_gain_pairs':
            round(statistics.mean(
                r['gross_station_gain']
                for r in group
            ), 5),
        'max_station_net_loss_pairs': max(
            r['worst_station_loss_pairs']
            for r in group
        )
    }

case_c.sort(
    key=lambda x: -x['net_loss_pairs']
)

if sum(
    r['net_loss_pairs'] for r in case_c
) != 35:
    raise SystemExit(
        'STOP_NEGATIVE_C_STATION_LOSS'
    )

source_unchanged = all(
    digest(R / relative) == value
    for relative, value in before.items()
)

if not source_unchanged:
    raise SystemExit('STOP_SOURCE_HASH_CHANGED')

report = {
    'stage': '0.21D',
    'status': 'PASS',
    'input_sha256': before,
    'primary_scenarios': 1024,
    'mean_refit_gain_pp': mean_effect,
    'average_extra_feasible_pairs_per_configuration':
        mean_effect * 3096 / 100,
    'mean_modeled_road_loss_frozen_pp':
        mean_road_loss,
    'mean_modeled_road_loss_refitted_pp':
        mean_remaining_loss,
    'percent_of_modeled_road_loss_offset':
        100 * mean_effect / mean_road_loss,
    'risk_by_site_loss': risk_by_loss,
    'mixed_station_scenarios': sum(
        r['mixed'] for r in records
    ),
    'positive_with_local_loss': sum(
        r['delta_pairs'] > 0
        and r['any_local_loss']
        for r in records
    ),
    'mask_pairing': mask_comparisons,
    'mask_more_mixed_at_90': sum(
        r['difference'] > 0
        for r in mask_comparisons
    ),
    'mask_same_mixed_at_90': sum(
        r['difference'] == 0
        for r in mask_comparisons
    ),
    'mask_fewer_mixed_at_90': sum(
        r['difference'] < 0
        for r in mask_comparisons
    ),
    'negative_c_local_station_effects':
        case_c,
    'scientific_scope':
        'Repeated counterfactual scenarios on shared historical holdout pairs.'
}

stamp = datetime.now(
    timezone.utc
).strftime('%Y%m%dT%H%M%S%fZ')

output = O / (
    'stage21d_practical_impact_'
    + stamp + '.json'
)

O.mkdir(parents=True, exist_ok=True)

with output.open(
    'x', encoding='utf-8'
) as f:
    json.dump(
        report,
        f,
        ensure_ascii=False,
        indent=2
    )

print('=' * 72)
print('FROMNCHARGE STAGE 0.21D')
print('PRACTICAL IMPACT AND LOCAL STATION LOSSES')
print('=' * 72)

print('RECONCILIATION: PASS')
print('PRIMARY_SCENARIOS:', len(records))
print('SCENARIO_SIGNS:', dict(signs))

print(
    'AVERAGE_EXTRA_FEASIBLE_PAIRS:',
    round(mean_effect * 3096 / 100, 5)
)

print(
    'MODELED_ROAD_LOSS_OFFSET_PERCENT:',
    round(100 * mean_effect / mean_road_loss, 4)
)

print(
    'MEAN_FROZEN_ROAD_LOSS_PP:',
    round(mean_road_loss, 6)
)

print(
    'MEAN_REFITTED_ROAD_LOSS_PP:',
    round(mean_remaining_loss, 6)
)

print(
    'MIXED_STATION_SCENARIOS:',
    report['mixed_station_scenarios']
)

print(
    'POSITIVE_WITH_LOCAL_LOSS:',
    report['positive_with_local_loss']
)

print(
    'BY_LOSS:',
    json.dumps(
        risk_by_loss, ensure_ascii=False
    )
)

print(
    'MASK_COMPARISON_INCREASE_SAME_DECREASE:',
    report['mask_more_mixed_at_90'],
    report['mask_same_mixed_at_90'],
    report['mask_fewer_mixed_at_90']
)

print(
    'NEGATIVE_C_LOCAL_STATION_EFFECTS:',
    json.dumps(
        case_c, ensure_ascii=False
    )
)

print(
    'REPORT:',
    output.relative_to(R)
)

print('SOURCE_FILES_UNCHANGED: True')
print('NEW_SIMULATIONS: NO')
print('MANUSCRIPT_MODIFIED: NO')
print('STAGE21D_DONE')
