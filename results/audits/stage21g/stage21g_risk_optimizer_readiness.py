from pathlib import Path
from collections import defaultdict, Counter
from datetime import datetime, timezone
import ast
import csv
import hashlib
import json

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
O = R / 'results/audits/stage21g'

S = T / 'stage16d_london_equal164_charge_mission_scenarios.csv'
U = T / 'stage16d_london_equal164_station_outcomes.csv'
A = R / (
    'results/audits/stage21f/'
    'stage21f_hidden_local_risk_20261125T172212278302Z.json'
)

ENGINE = R / 'src/simulation/stage16d_equal164_singlemask.py'
ENERGY = R / 'src/simulation/stage14e_joint_mission_capacity.py'
ASSIGN = R / 'src/simulation/stage15g_strict_assignment_audit.py'

inputs = [S, U, A, ENGINE, ENERGY, ASSIGN]

for p in inputs:
    if not p.is_file():
        raise SystemExit('STOP_MISSING: ' + str(p))

def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1048576), b''):
            h.update(chunk)
    return h.hexdigest()

def read_csv(p):
    with p.open(newline='', encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))

def key(r):
    return (
        r['mask_id'],
        round(float(r['site_loss_fraction']), 8),
        int(r['site_replicate']),
        int(r['ports_per_site']),
        r['vehicle_profile']
    )

hashes = {
    str(p.relative_to(R)): sha(p)
    for p in inputs
}

audit = json.loads(A.read_text(encoding='utf-8'))

if audit.get('status') != 'PASS':
    raise SystemExit('STOP_STAGE21F_STATUS')

scenarios = read_csv(S)
stations = read_csv(U)

if len(scenarios) != 1056 or len(stations) != 106656:
    raise SystemExit('STOP_SOURCE_DIMENSIONS')

primary = {
    key(r): r
    for r in scenarios
    if r['road_variant'] != 'corridor_q50_repeat'
}

station_map = defaultdict(list)

for r in stations:
    k = key(r)
    if k in primary:
        station_map[k].append(r)

if (
    len(primary) != 1024
    or set(station_map) != set(primary)
):
    raise SystemExit('STOP_PRIMARY_COVERAGE')

high_risk = []
fingerprints = defaultdict(list)
loss_fingerprints = defaultdict(list)
by_family = Counter()
site_seeds = Counter()
new_cross = []

for k, scenario in sorted(primary.items()):
    if k[1] != 0.9:
        continue

    if (
        int(scenario['refitted_charging_feasible'])
        <= int(scenario['frozen_charging_feasible'])
    ):
        continue

    rows = station_map[k]

    if (
        len(rows) != 101
        or len({r['station_name'] for r in rows}) != 101
    ):
        raise SystemExit('STOP_STATION_COVERAGE')

    effects = []

    for r in rows:
        difference = (
            int(r['refitted_feasible'])
            - int(r['frozen_feasible'])
        )
        if difference:
            effects.append((r['station_name'], difference))

    losses = [
        (name, -delta)
        for name, delta in effects
        if delta < 0
    ]

    if max((n for _, n in losses), default=0) < 5:
        continue

    effects = tuple(sorted(effects))
    losses = tuple(sorted(losses))

    full_hash = hashlib.sha256(
        json.dumps(
            effects, ensure_ascii=False
        ).encode()
    ).hexdigest()[:16]

    loss_hash = hashlib.sha256(
        json.dumps(
            losses, ensure_ascii=False
        ).encode()
    ).hexdigest()[:16]

    record = {
        'mask_id': k[0],
        'road_variant': scenario['road_variant'],
        'site_replicate': k[2],
        'ports_per_site': k[3],
        'vehicle_profile': k[4],
        'site_seed': scenario.get('site_seed', ''),
        'net_gain_pairs': (
            int(scenario['refitted_charging_feasible'])
            - int(scenario['frozen_charging_feasible'])
        ),
        'full_station_effect_fingerprint': full_hash,
        'loss_fingerprint': loss_hash,
        'max_station_loss': max(n for _, n in losses)
    }

    high_risk.append(record)
    fingerprints[full_hash].append(record)
    loss_fingerprints[loss_hash].append(record)
    by_family[scenario['road_variant']] += 1
    site_seeds[str(record['site_seed'])] += 1

    for r in rows:
        if (
            r['station_name'] == 'New Cross'
            and int(r['frozen_feasible'])
            - int(r['refitted_feasible']) == 11
        ):
            new_cross.append({
                'mask_id': k[0],
                'holdout_pairs': int(r['holdout_pairs']),
                'frozen': int(r['frozen_feasible']),
                'refitted': int(r['refitted_feasible']),
                'site_seed': record['site_seed']
            })

if len(high_risk) != 53:
    raise SystemExit(
        'STOP_HIGH_RISK_COUNT: ' + str(len(high_risk))
    )

if len({
    x['mask_id'] for x in high_risk
}) != 32:
    raise SystemExit('STOP_HIGH_RISK_MASK_COVERAGE')

print('=' * 72)
print('FROMNCHARGE STAGE 0.21G')
print('RISK-AWARE ASSIGNMENT: INDEPENDENCE AND ENGINE READINESS')
print('=' * 72)

print('\n[RISK STRUCTURE]')
print('HIGH_RISK_POSITIVE_CONFIGURATIONS:', len(high_risk))
print('DISTINCT_ROAD_MASKS:', len({
    x['mask_id'] for x in high_risk
}))
print('DISTINCT_FULL_EFFECT_PATTERNS:', len(fingerprints))
print('DISTINCT_LOSS_PATTERNS:', len(loss_fingerprints))
print('ROAD_FAMILY_COUNTS:', dict(by_family))
print('DISTINCT_SITE_SEED_VALUES:', len(site_seeds))

print('\n[REPEATED EFFECT PATTERNS]')

for fingerprint, group in sorted(
    fingerprints.items(),
    key=lambda kv: (-len(kv[1]), kv[0])
)[:6]:
    print(
        'FINGERPRINT:', fingerprint,
        'REPETITIONS:', len(group),
        'MASKS:', len({
            r['mask_id'] for r in group
        }),
        'EXAMPLE:', group[0]
    )

print('\n[NEW CROSS]')
print('CONFIGURATIONS_WITH_11_PAIR_NET_LOSS:', len(new_cross))
print('DISTINCT_MASKS:', len({
    r['mask_id'] for r in new_cross
}))
for r in new_cross[:10]:
    print('CASE:', json.dumps(r, ensure_ascii=False))

print('\n[ORIGINAL ASSIGNMENT ENGINE]')

source_excerpts = []

def show_function(path, function_name, max_lines):
    text_lines = path.read_text(
        encoding='utf-8'
    ).splitlines()

    tree = ast.parse('\n'.join(text_lines))

    functions = [
        n for n in tree.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        and n.name == function_name
    ]

    if len(functions) != 1:
        raise SystemExit(
            'STOP_FUNCTION_LOCATION: '
            + function_name + ' ' + str(len(functions))
        )

    node = functions[0]
    end = min(node.end_lineno, node.lineno + max_lines - 1)

    heading = (
        f'FUNCTION {function_name} '
        f'{path.name}:{node.lineno}-{node.end_lineno}'
    )

    lines = [heading]

    for lineno in range(node.lineno, end + 1):
        lines.append(
            f'{lineno:04d} {text_lines[lineno-1]}'
        )

    if end < node.end_lineno:
        lines.append(
            'ADDITIONAL_LINES_IN_SOURCE: '
            + str(node.end_lineno - end)
        )

    source_excerpts.extend(lines)
    print('\n' + '\n'.join(lines))

show_function(ENGINE, 'exact', 85)
show_function(ENGINE, 'totals', 25)
show_function(ENERGY, 'gains_by_site', 85)
show_function(ASSIGN, 'strict_assignment', 75)

print('\n[TRAIN/HOLDOUT ASSIGNMENT CALL SITES]')

lines = ENGINE.read_text(
    encoding='utf-8'
).splitlines()

anchors = (
    'old_train =',
    'new_train =',
    'old_test =',
    'new_test =',
    'old_sel,',
    'ref_sel,',
    'frozen = totals',
    'ref_gain = totals'
)

selected_lines = set()

for i, line in enumerate(lines):
    if any(a in line for a in anchors):
        selected_lines.update(
            range(max(0, i-2), min(len(lines), i+5))
        )

for i in sorted(selected_lines):
    line = f'{i+1:04d} {lines[i]}'
    print(line)
    source_excerpts.append(line)

if len(selected_lines) < 15:
    raise SystemExit('STOP_ENGINE_CALL_CONTEXT')

source_intact = all(
    sha(R/rel) == value
    for rel, value in hashes.items()
)

if not source_intact:
    raise SystemExit('STOP_INPUT_INTEGRITY')

O.mkdir(parents=True, exist_ok=True)

stamp = datetime.now(timezone.utc).strftime(
    '%Y%m%dT%H%M%S%fZ'
)

report_path = O / (
    'stage21g_optimizer_readiness_' + stamp + '.json'
)
excerpts_path = O / (
    'stage21g_engine_source_excerpts_' + stamp + '.txt'
)

report = {
    'stage': '0.21G',
    'status': 'PASS',
    'source_sha256': hashes,
    'high_risk_positive_configurations': 53,
    'unique_full_station_effect_patterns': len(fingerprints),
    'unique_loss_patterns': len(loss_fingerprints),
    'road_family_counts': dict(by_family),
    'site_seed_counts': dict(site_seeds),
    'top_repeated_patterns': [
        {
            'fingerprint': f,
            'repetitions': len(g),
            'mask_count': len({
                x['mask_id'] for x in g
            }),
            'example': g[0]
        }
        for f, g in sorted(
            fingerprints.items(),
            key=lambda kv: (-len(kv[1]), kv[0])
        )[:10]
    ],
    'new_cross_11_pair_loss_cases': new_cross,
    'original_sources_unchanged': True,
    'simulation_executed': False
}

with report_path.open('x', encoding='utf-8') as f:
    json.dump(report, f, indent=2, ensure_ascii=False)

with excerpts_path.open('x', encoding='utf-8') as f:
    f.write('\n'.join(source_excerpts) + '\n')

print('\n[FINAL]')
print('STATUS: PASS')
print('SIMULATION_EXECUTED: NO')
print('ORIGINAL_SOURCES_UNCHANGED: True')
print('REPORT:', report_path.relative_to(R))
print('SOURCE_EXCERPTS:', excerpts_path.relative_to(R))
print('STAGE21G_DONE')
