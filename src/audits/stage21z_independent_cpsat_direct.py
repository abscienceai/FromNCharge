#!/usr/bin/env python3
"""Independent CP-SAT verification of 206 existing MILP certificates."""
import argparse
import hashlib
import json
import math
from pathlib import Path
from collections import Counter
import numpy as np

ROOT = Path('/home/msoylu/alper/FromNCharge')
BASE = ROOT / 'results/audits/stage21y'
FULL = BASE / 'stage21z_full206_v1_20261128T080134521227Z/summary.json'
LEGACY = BASE / 'stage21z_primary32_exactgain_20261128T053201105293Z'
AUD = BASE / 'independent_cpsat_full206_direct_v1'

def need(ok, message):
    if not ok:
        raise RuntimeError(message)

def load(path):
    need(path.is_file(), 'MISSING: ' + str(path))
    return json.loads(path.read_text())

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def get_cases():
    data = load(FULL)
    cases = data['cases']
    need(data['status'] == 'PASS' and len(cases) == 206,
         'FULL206_NOT_PASS')
    expected = {
        'UNAVOIDABLE_ALL_VALID_EDGES': 152,
        'AVOIDABLE_ALL_VALID_EDGES': 54
    }
    need(Counter(c['classification'] for c in cases) == expected,
         'BASELINE_COUNTS_CHANGED')
    need(len({json.dumps(c['identity']) for c in cases}) == 206,
         'DUPLICATE_IDENTITIES')
    return cases

def get_input(case):
    cert = ROOT / case['certificate_path']
    need(cert.is_file() and cert.resolve().is_relative_to(ROOT),
         'CERTIFICATE_MISSING')
    old = load(cert)
    need(old['classification'] == case['classification'],
         'CERTIFICATE_CHANGED')

    if case['source'] == 'NEW':
        inp = cert.parent / 'input.npz'
    elif case['source'] == 'VERIFIED_20261128_ALLVALID':
        mask, loss, rep, ports, profile, soc = case['identity']
        need(
            (loss, rep, ports, profile, soc) ==
            (0.9, 1, 1, 'scenario_M', 0.15),
            'LEGACY_IDENTITY_MISMATCH'
        )
        inp = LEGACY / (mask + '_site1') / 'input.npz'
    else:
        raise RuntimeError('UNKNOWN_INPUT_SOURCE')

    need(inp.is_file(), 'INPUT_NPZ_MISSING')
    need(sha(inp) == case['input_sha256'] == old['input_sha256'],
         'INPUT_HASH_MISMATCH')
    return inp, old, cert

def build_matrix(inp):
    with np.load(inp, allow_pickle=False) as z:
        valid = z['valid'].astype(bool)
        finish = z['finish'].astype(float)
        slots = z['slots'].astype(int)
        train = z['train_gain'].astype(int)
        hold = z['holdout_gain'].astype(int)
        standard = z['standard_indices'].astype(int)
        frozen = z['frozen_holdout'].astype(int)

    n, m = valid.shape

    need(
        n == 101 and finish.shape == (n, m)
        and len(slots) == m
        and train.shape == hold.shape
        and train.shape[0] == n
        and len(standard) == len(frozen) == n,
        'INVALID_MATRIX_SHAPES'
    )

    need(
        np.all((slots >= 0) & (slots < train.shape[1]))
        and np.all(np.isfinite(finish[valid]))
        and np.all(finish[valid] >= 0),
        'INVALID_SITES_OR_COSTS'
    )

    assigned = np.flatnonzero(standard >= 0)

    need(
        np.all((standard >= -1) & (standard < m))
        and len(set(standard[assigned])) == len(assigned)
        and np.all(valid[assigned, standard[assigned]]),
        'INVALID_STANDARD_ASSIGNMENT'
    )

    sites = slots[standard[assigned]]
    target = int(train[assigned, sites].sum())
    cost = float(finish[assigned, standard[assigned]].sum())
    cap = cost + max(60.0, 0.05 * abs(cost))

    rows, cols = np.where(valid)
    edge_sites = slots[cols]
    gains = train[rows, edge_sites]
    holds = hold[rows, edge_sites]
    costs = finish[rows, cols]

    need(np.all(gains >= 0) and np.all(holds >= 0),
         'NEGATIVE_GAINS')

    standard_hold = np.bincount(
        assigned,
        weights=hold[assigned, sites],
        minlength=n
    )
    difference = standard_hold - frozen

    need(np.any(difference > 0) and np.any(difference < 0),
         'BASELINE_NOT_MIXED')

    return (
        n, m, rows, cols, gains, holds, costs,
        target, cap, frozen
    )

def solve(instance, kind, time_limit):
    from ortools.sat.python import cp_model

    n, m, rows, cols, gains, holds, costs, target, cap, frozen = instance
    number = len(rows)

    model = cp_model.CpModel()
    x = [model.NewBoolVar(f'e{i}') for i in range(number)]

    station_edges = [[] for _ in range(n)]
    slot_edges = [[] for _ in range(m)]

    for k, (station, slot) in enumerate(zip(rows, cols)):
        station_edges[int(station)].append(k)
        slot_edges[int(slot)].append(k)

    for group in station_edges + slot_edges:
        if group:
            model.AddAtMostOne(x[k] for k in group)

    model.Add(
        sum(int(gains[k]) * x[k] for k in range(number)) == target
    )

    # Relax the cost constraint in the infeasibility-proof direction.
    # Thus INFEASIBLE here also proves original-model infeasibility.
    scale = 1_000_000
    coefficients = [
        math.floor(float(c) * scale) for c in costs
    ]
    upper = math.ceil(cap * scale)

    need(max(coefficients, default=0) * 101 < 2**62,
         'COST_INTEGER_OVERFLOW')

    model.Add(
        sum(coefficients[k] * x[k] for k in range(number)) <= upper
    )

    for station, group in enumerate(station_edges):
        gain_expr = sum(int(holds[k]) * x[k] for k in group)

        if kind == 'NO_LOSS':
            model.Add(gain_expr >= int(frozen[station]))
        else:
            model.Add(gain_expr <= int(frozen[station]))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = float(time_limit)
    solver.parameters.num_search_workers = 4
    solver.parameters.random_seed = 0

    status = solver.Solve(model)

    result = {
        'backend': 'OR-Tools CP-SAT',
        'solver_status': solver.StatusName(status),
        'cost_test': 'relaxed integer cost, scale 1e6'
    }

    if status == cp_model.INFEASIBLE:
        result['verdict'] = 'INFEASIBLE_PROVED'
        return result

    if status not in (cp_model.FEASIBLE, cp_model.OPTIMAL):
        result['verdict'] = 'UNRESOLVED'
        return result

    selected = [
        k for k in range(number) if solver.BooleanValue(x[k])
    ]

    actual_hold = np.bincount(
        rows[selected],
        weights=holds[selected],
        minlength=n
    )

    actual_cost = math.fsum(float(costs[k]) for k in selected)

    need(
        len(set(rows[selected])) == len(selected)
        and len(set(cols[selected])) == len(selected)
        and int(gains[selected].sum()) == target,
        'INVALID_CP_SAT_WITNESS'
    )

    if kind == 'NO_LOSS':
        need(np.all(actual_hold >= frozen), 'WITNESS_SIGN_ERROR')
    else:
        need(np.all(actual_hold <= frozen), 'WITNESS_SIGN_ERROR')

    result.update({
        'actual_unrounded_cost': actual_cost,
        'original_cost_cap': cap,
        'selected_edge_count': len(selected)
    })

    result['verdict'] = (
        'WITNESS' if actual_cost <= cap + 1e-7
        else 'UNRESOLVED_ROUNDING'
    )

    return result

def run(time_limit, smoke):
    import ortools

    cases = get_cases()
    AUD.mkdir(parents=True, exist_ok=True)

    original_hash = sha(FULL)
    script_hash = sha(Path(__file__).resolve())
    counts = Counter()
    total = 3 if smoke else 206

    for index, case in enumerate(cases[:total], 1):
        inp, old, cert = get_input(case)

        output = AUD / f'case_{index:03d}.json'

        signature = {
            'identity': case['identity'],
            'input_sha256': sha(inp),
            'primary_certificate_sha256': sha(cert),
            'primary_index_sha256': original_hash,
            'auditor_script_sha256': script_hash
        }

        if output.exists():
            previous = load(output)
            if (
                all(previous.get(k) == v for k, v in signature.items())
                and previous.get('status') == 'CONFIRMED'
            ):
                counts['CONFIRMED'] += 1
                print('RESUMED:', index, flush=True)
                continue

        instance = build_matrix(inp)
        tests = {}
        agreements = []

        for kind in ('NO_LOSS', 'NO_GAIN'):
            result = solve(instance, kind, time_limit)
            tests[kind] = result

            old_status = old['tests'][kind]['status']

            need(
                old_status in ('PROVEN_INFEASIBLE', 'FEASIBLE_WITNESS'),
                'UNKNOWN_PRIMARY_SOLVER_STATUS'
            )

            expected = (
                'INFEASIBLE_PROVED'
                if old_status == 'PROVEN_INFEASIBLE'
                else 'WITNESS'
            )

            opposite = (
                'WITNESS'
                if expected == 'INFEASIBLE_PROVED'
                else 'INFEASIBLE_PROVED'
            )

            need(
                result['verdict'] != opposite,
                f'CRITICAL_SOLVER_DISAGREEMENT_{index}_{kind}'
            )

            agreements.append(result['verdict'] == expected)

            print(
                'CASE:', index,
                'TEST:', kind,
                'RESULT:', result['verdict'],
                flush=True
            )

        status = 'CONFIRMED' if all(agreements) else 'UNRESOLVED'

        report = {
            **signature,
            'primary_classification': case['classification'],
            'tests': tests,
            'status': status
        }

        output.write_text(json.dumps(report, indent=2))

        counts[status] += 1

        (AUD / 'checkpoint.json').write_text(json.dumps({
            'completed': index,
            'counts': dict(counts)
        }, indent=2))

        need(status == 'CONFIRMED',
             f'INDEPENDENT_UNRESOLVED_CASE_{index}')

    need(counts['CONFIRMED'] == total, 'AUDIT_INCOMPLETE')

    final_status = 'SMOKE_COMPLETE' if smoke else 'PASS'

    summary = {
        'status': final_status,
        'completed': total,
        'counts': dict(counts),
        'original_index_sha256': original_hash,
        'script_sha256': script_hash,
        'solver_version': ortools.__version__
    }

    (AUD / 'summary.json').write_text(json.dumps(summary, indent=2))

    print(
        '========== INDEPENDENT CP-SAT FINAL ==========',
        flush=True
    )
    print(
        'STATUS:', final_status,
        'CONFIRMED:', counts['CONFIRMED'],
        '/', total,
        flush=True
    )

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--smoke', action='store_true')
    parser.add_argument('--time-limit', type=int, default=180)
    args = parser.parse_args()

    need(5 <= args.time_limit <= 600, 'INVALID_TIME_LIMIT')
    run(args.time_limit, args.smoke)
