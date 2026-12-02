from pathlib import Path
from collections import defaultdict
from datetime import datetime, timezone
import csv
import hashlib
import json

R = Path('/home/msoylu/alper/FromNCharge')
S = R / (
    'results/audits/stage21e/'
    'stage21e_scenario_risk_20261125T172032443962Z.csv'
)
O = R / 'results/audits/stage21s'

if not S.is_file():
    raise SystemExit('STOP_SOURCE_MISSING')

before = hashlib.sha256(S.read_bytes()).hexdigest()

with S.open(newline='', encoding='utf-8-sig') as f:
    reader = csv.DictReader(f)
    required = {
        'vehicle_profile',
        'site_loss_fraction',
        'mixed_station_outcomes',
        'stations_losing_at_least_5_pairs',
        'stations_losing_at_least_10_pairs',
        'stations_with_20pct_net_loss_n20',
        'mask_id'
    }
    missing = required - set(reader.fieldnames or [])
    if missing:
        raise SystemExit('STOP_COLUMNS: ' + str(missing))
    rows = list(reader)

if len(rows) != 1024:
    raise SystemExit('STOP_PRIMARY_COVERAGE')

groups = defaultdict(list)

for r in rows:
    loss = round(float(r['site_loss_fraction']), 8)
    profile = r['vehicle_profile']
    if loss not in (0., 0.5, 0.9, 1.):
        raise SystemExit('STOP_SITE_LOSS')
    if profile not in ('scenario_M', 'scenario_H'):
        raise SystemExit('STOP_PROFILE')
    groups[(loss, profile)].append(r)

summary = []

for loss in (0., 0.5, 0.9, 1.):
    for profile in ('scenario_M', 'scenario_H'):
        group = groups[(loss, profile)]
        expected = 64 if loss in (0., 1.) else 192

        if len(group) != expected:
            raise SystemExit('STOP_UNBALANCED_GRID')

        def count(column):
            return sum(int(r[column]) > 0 for r in group)

        severe = [
            r for r in group
            if int(r['stations_losing_at_least_5_pairs']) > 0
        ]

        summary.append({
            'site_loss': loss,
            'profile': profile,
            'configurations': len(group),
            'mixed': count('mixed_station_outcomes'),
            'loss_ge5': len(severe),
            'loss_ge10': count(
                'stations_losing_at_least_10_pairs'
            ),
            'local_20pct_n20': count(
                'stations_with_20pct_net_loss_n20'
            ),
            'distinct_masks_with_loss_ge5': len({
                r['mask_id'] for r in severe
            })
        })

at90 = [x for x in summary if x['site_loss'] == 0.9]

if (
    sum(x['mixed'] for x in at90) != 166
    or sum(x['loss_ge5'] for x in at90) != 70
    or sum(x['loss_ge10'] for x in at90) != 24
):
    raise SystemExit('STOP_STAGE21E_RECONCILIATION')

if [x['mixed'] for x in at90] != [120, 46]:
    raise SystemExit('STOP_PROFILE_MIXED_RECONCILIATION')

if hashlib.sha256(S.read_bytes()).hexdigest() != before:
    raise SystemExit('STOP_SOURCE_CHANGED')

O.mkdir(parents=True, exist_ok=True)

stamp = datetime.now(timezone.utc).strftime(
    '%Y%m%dT%H%M%S%fZ'
)

output = O / ('stage21s_profile_risk_' + stamp + '.json')

with output.open('x', encoding='utf-8') as f:
    json.dump({
        'status': 'PASS',
        'source_sha256': before,
        'scope': 'Primary 1024 configurations only',
        'reserve_policy': 'physical_nonnegative',
        'soc': {'scenario_M': 0.15, 'scenario_H': 0.25},
        'results': summary,
        'other_soc_and_reserve_policies_computed': False
    }, f, indent=2, ensure_ascii=False)

print('=' * 70)
print('FROMNCHARGE PROFILE × SITE-LOSS RISK')
print('=' * 70)

for item in summary:
    print('PROFILE_RISK:', json.dumps(item))

print('STATUS: PASS')
print('REPORT:', output.relative_to(R))
print('STAGE21S_DONE')
