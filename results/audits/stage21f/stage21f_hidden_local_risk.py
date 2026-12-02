from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import csv
import hashlib
import json

R = Path('/home/msoylu/alper/FromNCharge')
O = R / 'results/audits/stage21f'
E = R / 'results/audits/stage21e'

CSV = E / (
    'stage21e_scenario_risk_'
    '20261125T172032443962Z.csv'
)

AUDIT = E / (
    'stage21e_local_risk_audit_'
    '20261125T172032443962Z.json'
)

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

for p in (CSV, AUDIT):
    if not p.is_file():
        raise SystemExit('STOP_MISSING: ' + str(p))

before = {str(p): sha(p) for p in (CSV, AUDIT)}
audit = json.loads(AUDIT.read_text(encoding='utf-8'))

if audit.get('status') != 'PASS':
    raise SystemExit('STOP_STAGE21E_STATUS')

with CSV.open(newline='', encoding='utf-8-sig') as f:
    rows = list(csv.DictReader(f))

if len(rows) != 1024:
    raise SystemExit('STOP_PRIMARY_COVERAGE')

def sign(r):
    n = int(r['net_gain_pairs'])
    return (
        'POSITIVE' if n > 0
        else 'NEGATIVE' if n < 0
        else 'ZERO'
    )

def risk(r):
    return {
        'mixed': int(r['mixed_station_outcomes']) == 1,
        'any_loss': int(r['stations_with_net_loss']) > 0,
        'loss_ge_5':
            int(r['stations_losing_at_least_5_pairs']) > 0,
        'loss_ge_10':
            int(r['stations_losing_at_least_10_pairs']) > 0,
        'local_20pct':
            int(r['stations_with_20pct_net_loss_n20']) > 0,
        'local_50pct':
            int(r['stations_with_50pct_net_loss_n20']) > 0
    }

if Counter(sign(r) for r in rows) != Counter({
    'POSITIVE': 710,
    'ZERO': 292,
    'NEGATIVE': 22
}):
    raise SystemExit('STOP_SCENARIO_SIGNS')

if sum(risk(r)['mixed'] for r in rows) != 206:
    raise SystemExit('STOP_MIXED_COUNT')

if sum(
    sign(r) == 'POSITIVE' and risk(r)['any_loss']
    for r in rows
) != 175:
    raise SystemExit('STOP_POSITIVE_LOCAL_LOSS_COUNT')

levels = defaultdict(list)

for r in rows:
    loss = round(float(r['site_loss_fraction']), 8)
    levels[loss].append(r)

if len(levels[0.9]) != 384:
    raise SystemExit('STOP_90_PERCENT_COVERAGE')

expected_90 = {
    'loss_ge_5': 70,
    'loss_ge_10': 24,
    'local_20pct': 39,
    'local_50pct': 16
}

for field, expected in expected_90.items():
    observed = sum(
        risk(r)[field] for r in levels[0.9]
    )

    if observed != expected:
        raise SystemExit(
            'STOP_PRIOR_RISK_MISMATCH: '
            + field + ' ' + str(observed)
        )

fields = [
    'mixed', 'any_loss', 'loss_ge_5',
    'loss_ge_10', 'local_20pct', 'local_50pct'
]

def summarize(group):
    return {
        'configurations': len(group),
        'distinct_masks': len({
            r['mask_id'] for r in group
        }),
        **{
            name: sum(risk(r)[name] for r in group)
            for name in fields
        }
    }

result = {}
mask_support = {}

print('=' * 72)
print('FROMNCHARGE STAGE 0.21F')
print('HIDDEN LOCAL DOWNSIDE IN AGGREGATE-POSITIVE SCENARIOS')
print('=' * 72)

for level in (0.0, 0.5, 0.9, 1.0):
    group = levels[level]
    result[str(level)] = {}

    print('\nSITE_LOSS:', level)

    for outcome in ('POSITIVE', 'ZERO', 'NEGATIVE'):
        selected = [
            r for r in group if sign(r) == outcome
        ]

        summary = summarize(selected) if selected else {
            'configurations': 0,
            'distinct_masks': 0,
            **{name: 0 for name in fields}
        }

        result[str(level)][outcome] = summary

        print(
            outcome + ':',
            json.dumps(summary, ensure_ascii=False)
        )

    positive_severe = [
        r for r in group
        if sign(r) == 'POSITIVE'
        and risk(r)['loss_ge_5']
    ]

    positive_very_severe = [
        r for r in group
        if sign(r) == 'POSITIVE'
        and risk(r)['loss_ge_10']
    ]

    high_local = [
        r for r in group
        if sign(r) == 'POSITIVE'
        and risk(r)['local_20pct']
    ]

    mask_support[str(level)] = {
        'positive_with_loss_ge_5_masks': sorted({
            r['mask_id'] for r in positive_severe
        }),
        'positive_with_loss_ge_10_masks': sorted({
            r['mask_id'] for r in positive_very_severe
        }),
        'positive_with_local_20pct_masks': sorted({
            r['mask_id'] for r in high_local
        })
    }

    print(
        'POSITIVE_WITH_SEVERE_LOCAL_LOSS_MASK_COUNTS:',
        {
            name: len(mask_support[str(level)][name])
            for name in mask_support[str(level)]
        }
    )

# Inspect the worst local station exposure within
# configurations whose overall result is positive.
positive_90 = [
    r for r in levels[0.9]
    if sign(r) == 'POSITIVE'
]

positive_90_sorted = sorted(
    positive_90,
    key=lambda r: (
        -int(r['maximum_station_net_loss_pairs']),
        r['mask_id'],
        int(r['site_replicate']),
        int(r['ports_per_site']),
        r['vehicle_profile']
    )
)

top = []

for r in positive_90_sorted[:10]:
    top.append({
        'mask_id': r['mask_id'],
        'replicate': int(r['site_replicate']),
        'ports': int(r['ports_per_site']),
        'profile': r['vehicle_profile'],
        'global_net_gain_pairs': int(r['net_gain_pairs']),
        'worst_station': r['largest_absolute_loss_station'],
        'worst_station_net_loss_pairs':
            int(r['maximum_station_net_loss_pairs']),
        'worst_station_holdout_pairs':
            int(r['largest_absolute_loss_station_pairs'])
    })

print('\n[TOP AGGREGATE-POSITIVE LOCAL LOSSES]')

for r in top:
    print(json.dumps(r, ensure_ascii=False))

source_unchanged = all(
    sha(p) == before[str(p)]
    for p in (CSV, AUDIT)
)

if not source_unchanged:
    raise SystemExit('STOP_SOURCE_INTEGRITY')

O.mkdir(parents=True, exist_ok=True)

stamp = datetime.now(timezone.utc).strftime(
    '%Y%m%dT%H%M%S%fZ'
)

out = O / (
    'stage21f_hidden_local_risk_'
    + stamp + '.json'
)

report = {
    'stage': '0.21F',
    'status': 'PASS',
    'input_sha256': before,
    'risk_by_site_loss_and_global_sign': result,
    'mask_support': mask_support,
    'top_positive_scenarios_with_local_loss': top,
    'source_files_unchanged': source_unchanged,
    'scope': (
        'Fixed-design modeled station-level net changes; '
        'repeated scenarios share historical holdout events.'
    )
}

with out.open('x', encoding='utf-8') as f:
    json.dump(
        report, f, indent=2, ensure_ascii=False
    )

print('\nSTATUS: PASS')
print('SOURCE_FILES_UNCHANGED:', source_unchanged)
print('REPORT:', out.relative_to(R))
print('STAGE21F_DONE')
