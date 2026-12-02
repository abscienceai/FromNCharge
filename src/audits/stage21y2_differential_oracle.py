from pathlib import Path
from datetime import datetime, timezone
import ast
import hashlib
import importlib
import json
import math
import sys
import numpy as np

ROOT = Path('/home/msoylu/alper/FromNCharge')
SRC = ROOT / 'src/simulation'
OUT = ROOT / 'results/audits/stage21y'
OUT.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(SRC))

model = importlib.import_module(
    'stage14e_joint_mission_capacity'
)

eta = float(model.ETA)
eps = float(model.EPS)
assert 0 < eta <= 1
assert 0 <= eps < 1e-4

rng = np.random.default_rng(212022)

battery = 100.0
traction = 1.0
reserve_fraction = 0.15

profile = {
    'battery_kwh': battery,
    'traction_kwh_per_km': traction,
    'arrival_reserve_fraction': reserve_fraction
}

def independent_oracle(
    thresholds, baseline, soc,
    out_m, back_m, charge, policy
):
    floor = (
        0.0 if policy == 'physical_nonnegative'
        else battery * reserve_fraction
    )
    result = np.zeros(out_m.shape, dtype=np.int32)
    initial = battery * soc

    for i in range(out_m.shape[0]):
        for j in range(out_m.shape[1]):
            at_site = (
                initial
                - traction * float(out_m[i, j]) / 1000
            )
            after = (
                min(
                    battery,
                    at_site + eta * float(charge[j])
                )
                - traction * float(back_m[i, j]) / 1000
            )

            if (
                math.isfinite(after)
                and at_site >= floor - eps
                and after >= floor - eps
            ):
                completed = sum(
                    float(t) <= after
                    for t in thresholds[i]
                )
                result[i, j] = max(
                    0, completed - int(baseline[i])
                )

    return result

failures = []
tested_cells = 0
policy_configurations = 0

policies = (
    'physical_nonnegative',
    'reserve_at_every_leg'
)

for soc in (0.15, 0.20, 0.25, 0.45):
    n, m = 6, 7

    thresholds = [
        np.sort(rng.uniform(15.2, 85.0, 24))
        for _ in range(n)
    ]

    baseline = np.asarray([
        sum(
            float(v) <= battery * soc + eps
            for v in values
        )
        for values in thresholds
    ], dtype=np.int32)

    cohort = {
        'thresholds': thresholds,
        'baseline': baseline
    }

    for trial in range(32):
        outbound = rng.uniform(
            0, 90000, (n, m)
        )
        returning = rng.uniform(
            0, 90000, (n, m)
        )

        if trial % 4 == 0:
            outbound[0, 0] = np.inf
            returning[1, 1] = np.inf

        charge = rng.uniform(0, 80, m)
        calculated = {}

        for policy in policies:
            actual = model.gains_by_site(
                cohort, profile, soc, charge,
                outbound, returning, policy
            )

            expected = independent_oracle(
                thresholds, baseline, soc,
                outbound, returning,
                charge, policy
            )

            tested_cells += actual.size
            policy_configurations += 1

            if not np.array_equal(actual, expected):
                failures.append({
                    'test': 'ORACLE_DISAGREEMENT',
                    'soc': soc,
                    'trial': trial,
                    'policy': policy,
                    'cells': np.argwhere(
                        actual != expected
                    )[:5].tolist()
                })

            if np.any(actual < 0):
                failures.append({
                    'test': 'NEGATIVE_GAIN',
                    'soc': soc,
                    'trial': trial,
                    'policy': policy
                })

            calculated[policy] = actual

        physical = calculated[
            'physical_nonnegative'
        ]
        strict = calculated[
            'reserve_at_every_leg'
        ]

        if np.any(strict > physical):
            failures.append({
                'test': 'POLICY_CONTAINMENT',
                'soc': soc,
                'trial': trial
            })

        zero_charge = model.gains_by_site(
            cohort, profile, soc,
            np.zeros(m),
            outbound, returning,
            'physical_nonnegative'
        )

        if np.any(zero_charge != 0):
            failures.append({
                'test': 'ZERO_CHARGE_GAIN',
                'soc': soc,
                'trial': trial
            })

        higher_charge = model.gains_by_site(
            cohort, profile, soc,
            charge + 10,
            outbound, returning,
            'physical_nonnegative'
        )

        if np.any(higher_charge < physical):
            failures.append({
                'test': 'CHARGE_MONOTONICITY',
                'soc': soc,
                'trial': trial
            })

# Mission energy thresholds include reserve.
# This checks policy separation at a charging waypoint.
mission_cohort = {
    'thresholds': [
        np.array([16.0, 25.0, 35.0])
    ],
    'baseline': np.array([1], dtype=np.int32)
}

mission_out = np.array([[6000.0]])
mission_back = np.array([[1000.0]])
mission_charge = np.array([20.0])

mission_results = {}

for policy in policies:
    value = model.gains_by_site(
        mission_cohort, profile,
        0.20, mission_charge,
        mission_out, mission_back,
        policy
    )
    mission_results[policy] = int(value[0, 0])

expected_mission = {
    'physical_nonnegative': 1,
    'reserve_at_every_leg': 0
}

if mission_results != expected_mission:
    failures.append({
        'test': 'MISSION_POLICY_SEPARATION',
        'observed': mission_results
    })

def source_excerpt(path, function, terms):
    content = path.read_text(encoding='utf-8')
    lines = content.splitlines()
    tree = ast.parse(content)

    nodes = [
        node for node in ast.walk(tree)
        if isinstance(
            node, (ast.FunctionDef, ast.AsyncFunctionDef)
        )
        and node.name == function
    ]

    if not nodes:
        return {'error': 'FUNCTION_NOT_FOUND'}

    node = nodes[0]
    start = node.lineno - 1
    end = node.end_lineno

    hits = [
        i for i in range(start, end)
        if any(term in lines[i] for term in terms)
    ]

    selected = set()
    for i in hits[:9]:
        selected.update(
            range(
                max(start, i - 3),
                min(end, i + 5)
            )
        )

    return {
        'function': function,
        'line_span': [start + 1, end],
        'match_count': len(hits),
        'context': [
            f'{i+1:04d}: {lines[i]}'
            for i in sorted(selected)
        ]
    }

specs = [
    (
        SRC / 'stage14e_joint_mission_capacity.py',
        'build_thresholds',
        ('consumption', 'SCENE_MIN', 'reserve', 'baseline')
    ),
    (
        SRC / 'stage15e_joint_dispatch_charge.py',
        'disrupted_thresholds',
        ('traction', 'auxiliary', 'reserve', 'baseline')
    ),
    (
        ROOT / 'results/audits/stage21x/stage21x_soc_reserve.py',
        'minimax',
        ('budget', 'worst', 'loss', 'cost', 'gain')
    )
]

contexts = []
fingerprints = {}

for path, function, terms in specs:
    if not path.is_file():
        failures.append({
            'test': 'MISSING_SOURCE',
            'path': str(path)
        })
        continue

    relative = str(path.relative_to(ROOT))
    fingerprints[relative] = hashlib.sha256(
        path.read_bytes()
    ).hexdigest()

    contexts.append({
        'source': relative,
        **source_excerpt(path, function, terms)
    })

status = (
    'PASS_ORACLE_AND_INVARIANTS'
    if not failures else 'REVIEW_REQUIRED'
)

report = {
    'stage': '21Y-2',
    'status': status,
    'random_seed': 212022,
    'eta': eta,
    'oracle_matrix_cells': tested_cells,
    'policy_configurations': policy_configurations,
    'mission_policy_separation': mission_results,
    'source_fingerprints': fingerprints,
    'source_contexts': contexts,
    'failures': failures,
    'limitations': [
        'Synthetic differential tests only',
        'Real mission assignment equivalence not yet verified',
        'Independent vehicle telemetry not used'
    ]
}

stamp = datetime.now(timezone.utc).strftime(
    '%Y%m%dT%H%M%S%fZ'
)
output = OUT / f'stage21y2_oracle_{stamp}.json'

with output.open('x', encoding='utf-8') as f:
    json.dump(
        report, f, indent=2,
        ensure_ascii=False
    )

print('========== STAGE 21Y-2 DIFFERENTIAL AUDIT ==========')
print('STATUS:', status)
print('ORACLE_MATRIX_CELLS:', tested_cells)
print('POLICY_CONFIGURATIONS:', policy_configurations)
print('MISSION_POLICY_SEPARATION:', mission_results)
print('FAILURES:', failures[:10])

for context in contexts:
    print(
        '========== SOURCE AUDIT:',
        context['source'],
        context.get('function'),
        '=========='
    )
    print('MATCH_COUNT:', context.get('match_count'))
    for line in context.get('context', []):
        print(line)

print('REPORT:', output.relative_to(ROOT))
print('ORIGINAL_SOURCES_MODIFIED: NO')
print('STAGE21Y2_DONE')

if failures:
    raise SystemExit(1)
