from pathlib import Path
from datetime import datetime, timezone
from collections import defaultdict
import ast
import csv
import hashlib
import json

R = Path('/home/msoylu/alper/FromNCharge')
O = R / 'results/audits/stage21y'

files = {
    'stage21h': R / 'results/audits/stage21h/stage21h_raca_pilot.py',
    'stage21x': R / 'results/audits/stage21x/stage21x_soc_reserve.py',
    'stage16d': R / 'src/simulation/stage16d_equal164_singlemask.py',
    'scenarios': R / 'results/tables/stage16d_london_equal164_charge_mission_scenarios.csv',
}

for name, path in files.items():
    if not path.is_file():
        raise RuntimeError(f'MISSING_SOURCE: {name}: {path}')

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

hashes = {
    name: sha(path) for name, path in files.items()
}

with files['scenarios'].open(
    newline='', encoding='utf-8-sig'
) as f:
    reader = csv.DictReader(f)
    required = {
        'mask_id', 'road_variant',
        'site_loss_fraction', 'site_replicate',
        'ports_per_site', 'vehicle_profile'
    }
    if not required.issubset(reader.fieldnames or []):
        raise RuntimeError('SCENARIO_SCHEMA_CHANGED')
    scenarios = list(reader)

families = defaultdict(set)
site_reps = defaultdict(set)

for r in scenarios:
    if r['road_variant'] == 'corridor_q50_repeat':
        continue

    families[r['road_variant']].add(r['mask_id'])

    if (
        abs(float(r['site_loss_fraction']) - .9) < 1e-9
        and int(r['ports_per_site']) == 1
        and r['vehicle_profile'] == 'scenario_M'
    ):
        site_reps[r['mask_id']].add(
            int(r['site_replicate'])
        )

if (
    len(families) != 4
    or sum(map(len, families.values())) != 32
    or any(len(x) != 8 for x in families.values())
):
    raise RuntimeError('EXPECTED_FOUR_FAMILIES_EIGHT_MASKS')

plan = []

for family in sorted(families):
    mask = sorted(families[family])[0]

    if site_reps[mask] != {1, 2, 3}:
        raise RuntimeError(
            f'SITE_REPLICATES_INCOMPLETE: {mask}'
        )

    for rep in (1, 2, 3):
        for soc in (.17, .18):
            plan.append({
                'road_family': family,
                'mask_id': mask,
                'site_loss': .9,
                'site_replicate': rep,
                'ports': 1,
                'vehicle_profile': 'scenario_M',
                'initial_soc': soc,
                'reserve_policy': 'reserve_at_every_leg'
            })

def inspect_source(path, name):
    content = path.read_text(encoding='utf-8')
    lines = content.splitlines()
    tree = ast.parse(content, filename=str(path))

    functions = [
        {
            'name': n.name,
            'start': n.lineno,
            'end': n.end_lineno
        }
        for n in tree.body
        if isinstance(
            n, (ast.FunctionDef, ast.AsyncFunctionDef)
        )
    ]

    print(f'========== {name} FUNCTIONS ==========')
    for fn in functions:
        print(
            'FUNCTION:',
            fn['name'],
            fn['start'],
            fn['end']
        )

    important = (
        'MASK', 'LOSS', 'REP', 'PORTS',
        'PROFILE', 'SOC', 'site_masks(',
        'record(', 'checkpoint', 'stage16d',
        'main(', 'manifest', 'site_seed',
        'return loc', 'return {'
    )

    hits = [
        i for i, line in enumerate(lines)
        if any(token in line for token in important)
    ]

    selected = set()

    for i in hits[:40]:
        selected.update(
            range(
                max(0, i - 2),
                min(len(lines), i + 3)
            )
        )

    excerpt = [
        f'{i+1:04d}: {lines[i]}'
        for i in sorted(selected)
    ]

    print(f'========== {name} SOURCE CONTEXT ==========')
    for line in excerpt:
        print(line)

    return {
        'functions': functions,
        'source_excerpt': excerpt,
        'line_count': len(lines)
    }

print('========== STAGE 21Y-9 MULTIMASK PREFLIGHT ==========')

print('========== INPUT SOURCE HASHES ==========')
for name, digest in hashes.items():
    print('SOURCE_SHA256:', name, digest)

print('========== VERIFIED ROAD FAMILIES ==========')

for family in sorted(families):
    masks = sorted(families[family])
    print(
        'ROAD_FAMILY:',
        family,
        'MASK_COUNT:',
        len(masks)
    )
    print('SELECTED_MASK:', masks[0])
    print('ALL_MASKS:', json.dumps(masks))

print('========== PREDECLARED TEST GRID ==========')
print('PLANNED_CONDITIONS:', len(plan))

for row in plan:
    print('PLANNED_CASE:', json.dumps(row))

inspection = {}

for name in ('stage21h', 'stage21x', 'stage16d'):
    inspection[name] = inspect_source(
        files[name], name
    )

after = {
    name: sha(path) for name, path in files.items()
}

if hashes != after:
    raise RuntimeError('SOURCE_CHANGED_DURING_PREFLIGHT')

report = {
    'stage': '21Y-9-preflight',
    'status': 'PASS',
    'source_sha256': hashes,
    'road_families': {
        k: sorted(v) for k, v in families.items()
    },
    'planned_conditions': plan,
    'source_inspection': inspection,
    'experiment_executed': False,
    'selection_rule': (
        'Lexicographically first mask in each '
        'of four primary road families; '
        'three site replicates, two fixed SOC values.'
    ),
    'limitations': [
        'SOC=0.17 was selected after exploratory holdout review',
        'Historical holdout incidents are shared across masks',
        'This preflight provides no new model outcomes'
    ]
}

O.mkdir(parents=True, exist_ok=True)

stamp = datetime.now(timezone.utc).strftime(
    '%Y%m%dT%H%M%S%fZ'
)
out = O / f'stage21y9_multimask_preflight_{stamp}.json'

with out.open('x', encoding='utf-8') as f:
    json.dump(report, f, indent=2, ensure_ascii=False)

print('========== STAGE21Y-9 FINAL ==========')
print('STATUS: PASS')
print('ROAD_FAMILIES:', len(families))
print('PRIMARY_MASKS:', sum(map(len, families.values())))
print('PLANNED_CONDITIONS:', len(plan))
print('REPORT:', out.relative_to(R))
print('SIMULATION_EXECUTED: NO')
print('SOURCE_MODIFIED: NO')
print('STAGE21Y9_PREFLIGHT_DONE')
