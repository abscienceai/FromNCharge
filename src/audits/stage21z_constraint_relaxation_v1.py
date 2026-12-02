#!/usr/bin/env python3
"""Ex-post gain/cost sensitivity using saved Full206 matrices."""

from pathlib import Path
from datetime import datetime, timezone
from collections import Counter, defaultdict
import argparse
import hashlib
import json

import numpy as np
from scipy.optimize import milp, LinearConstraint, Bounds
from scipy.sparse import coo_matrix, csr_matrix


ROOT = Path('/home/msoylu/alper/FromNCharge')

SOURCE = ROOT / (
    'results/audits/stage21y/'
    'stage21z_full206_v1_20261128T080134521227Z'
)

LEGACY = ROOT / (
    'results/audits/stage21y/'
    'stage21z_primary32_exactgain_20261128T053201105293Z'
)

OUTPUT = ROOT / 'results/audits/stage21y'

SCENARIOS = (
    ('GAIN_MINUS_1_BASE_COST', 1, 1.0),
    ('GAIN_MINUS_2_BASE_COST', 2, 1.0),
    ('EXACT_GAIN_DOUBLE_COST_MARGIN', 0, 2.0),
    ('GAIN_MINUS_2_DOUBLE_COST_MARGIN', 2, 2.0),
)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_cases():
    path = SOURCE / 'summary.json'
    require(path.is_file(), 'FULL206_SUMMARY_MISSING')

    summary = json.loads(path.read_text(encoding='utf-8'))
    cases = summary.get('cases', [])

    require(
        summary.get('status') == 'PASS'
        and summary.get('total_mixed') == 206
        and len(cases) == 206,
        'FULL206_SOURCE_NOT_VERIFIED'
    )

    identities = [tuple(c['identity']) for c in cases]
    require(len(set(identities)) == 206, 'DUPLICATE_CASES')

    counts = Counter(c['classification'] for c in cases)

    require(
        counts == {
            'UNAVOIDABLE_ALL_VALID_EDGES': 152,
            'AVOIDABLE_ALL_VALID_EDGES': 54
        },
        'BASELINE_CLASSIFICATION_CHANGED'
    )

    return cases, summary


def get_input(case):
    cert = ROOT / case['certificate_path']

    require(cert.is_file(), 'CERTIFICATE_MISSING')

    report = json.loads(cert.read_text(encoding='utf-8'))

    require(
        report['classification'] == case['classification'],
        'CERTIFICATE_CLASS_MISMATCH'
    )

    if case['source'] == 'NEW':
        inp = cert.parent / 'input.npz'

    elif case['source'] == 'VERIFIED_20261128_ALLVALID':
        identity = case['identity']

        require(
            float(identity[1]) == 0.9
            and int(identity[2]) == 1
            and int(identity[3]) == 1
            and identity[4] == 'scenario_M'
            and float(identity[5]) == 0.15,
            'INVALID_LEGACY_IDENTITY'
        )

        inp = (
            LEGACY
            / f'{identity[0]}_site1'
            / 'input.npz'
        )

    else:
        raise RuntimeError('UNKNOWN_SOURCE')

    require(inp.is_file(), 'INPUT_MISSING')
    require(sha(inp) == case['input_sha256'], 'HASH_MISMATCH')

    return inp


def build_matrices(inp):
    with np.load(inp, allow_pickle=False) as z:
        valid = z['valid'].astype(bool)
        finish = z['finish'].astype(float)
        slots = z['slots'].astype(np.int64)
        train = z['train_gain'].astype(np.int64)
        hold = z['holdout_gain'].astype(np.int64)
        standard = z['standard_indices'].astype(np.int64)
        frozen = z['frozen_holdout'].astype(np.int64)
        base = z['base_holdout'].astype(np.int64)

    n, m = valid.shape

    require(
        n == 101
        and finish.shape == (n, m)
        and slots.shape == (m,)
        and train.shape == hold.shape
        and train.shape[0] == n
        and standard.shape == frozen.shape == base.shape == (n,),
        'INVALID_MATRIX_DIMENSIONS'
    )

    require(
        np.all((slots >= 0) & (slots < train.shape[1])),
        'INVALID_SITE_INDICES'
    )

    require(np.all(np.isfinite(finish[valid])), 'NONFINITE_COST')

    require(
        np.all(train[:, slots][valid] >= 0)
        and np.all(hold[:, slots][valid] >= 0),
        'NEGATIVE_GAIN'
    )

    require(
        np.all(standard >= -1)
        and np.all(standard < m),
        'INVALID_STANDARD_ASSIGNMENT'
    )

    assigned = np.flatnonzero(standard >= 0)

    require(
        len(set(standard[assigned].tolist())) == len(assigned)
        and np.all(valid[assigned, standard[assigned]]),
        'INVALID_STANDARD_CAPACITY'
    )

    selected_sites = slots[standard[assigned]]

    target = int(train[assigned, selected_sites].sum())

    standard_cost = float(
        finish[assigned, standard[assigned]].sum()
    )

    standard_hold = np.zeros(n, dtype=np.int64)

    standard_hold[assigned] = hold[
        assigned, selected_sites
    ]

    difference = standard_hold - frozen

    require(
        np.any(difference > 0) and np.any(difference < 0),
        'BASELINE_NOT_MIXED'
    )

    # Include every valid edge, including zero-training-gain edges.
    rr, cc = np.where(valid)

    E = len(rr)
    edge_sites = slots[cc]

    tg = train[rr, edge_sites].astype(float)
    hg = hold[rr, edge_sites].astype(float)
    fc = finish[rr, cc].astype(float)

    j = np.arange(E)

    capacity = coo_matrix(
        (
            np.ones(2 * E),
            (
                np.r_[rr, n + cc],
                np.r_[j, j]
            )
        ),
        shape=(n + m, E)
    ).tocsr()

    station_hold = coo_matrix(
        (
            hg,
            (rr, j)
        ),
        shape=(n, E)
    ).tocsr()

    return {
        'n': n,
        'm': m,
        'E': E,
        'rr': rr,
        'cc': cc,
        'tg': tg,
        'hg': hg,
        'fc': fc,
        'capacity': capacity,
        'station_hold': station_hold,
        'frozen': frozen,
        'base': base,
        'target': target,
        'standard_cost': standard_cost
    }


def solve_case(data, gain_gap, cost_factor, time_limit):
    n = data['n']
    m = data['m']
    E = data['E']

    target = data['target']
    standard_cost = data['standard_cost']

    margin = max(
        60.0,
        0.05 * abs(standard_cost)
    )

    cost_cap = standard_cost + cost_factor * margin

    tg = data['tg']
    hg = data['hg']
    fc = data['fc']

    lower_gain = max(0, target - gain_gap)

    common = [
        LinearConstraint(
            data['capacity'],
            np.zeros(n + m),
            np.ones(n + m)
        ),
        LinearConstraint(
            csr_matrix(tg.reshape(1, -1)),
            [lower_gain],
            [target]
        ),
        LinearConstraint(
            csr_matrix(fc.reshape(1, -1)),
            [-np.inf],
            [cost_cap]
        )
    ]

    result = {
        'requested_training_gain_gap': gain_gap,
        'cost_margin_multiplier': cost_factor,
        'original_training_gain': target,
        'minimum_allowed_training_gain': lower_gain,
        'original_cost': standard_cost,
        'base_cost_margin': margin,
        'cost_cap': cost_cap,
        'tests': {}
    }

    for name in ('NO_LOSS', 'NO_GAIN'):

        frozen = data['frozen'].astype(float)

        if name == 'NO_LOSS':
            condition = LinearConstraint(
                data['station_hold'],
                frozen,
                np.full(n, np.inf)
            )
        else:
            condition = LinearConstraint(
                data['station_hold'],
                np.full(n, -np.inf),
                frozen
            )

        solution = milp(
            c=np.zeros(E),
            integrality=np.ones(E, dtype=int),
            bounds=Bounds(
                np.zeros(E),
                np.ones(E)
            ),
            constraints=[*common, condition],
            options={
                'time_limit': float(time_limit),
                'mip_rel_gap': 0.0
            }
        )

        test = {
            'solver_status': int(solution.status),
            'solver_message': str(solution.message)[:200]
        }

        if solution.status == 2:
            test['status'] = 'PROVEN_INFEASIBLE'

        elif solution.x is None:
            test['status'] = 'UNRESOLVED'

        else:
            x = solution.x

            if not np.all(
                (np.abs(x) < 1e-5)
                | (np.abs(x - 1) < 1e-5)
            ):
                test['status'] = 'UNRESOLVED'

            else:
                chosen = np.flatnonzero(x > 0.5)

                rr = data['rr']
                cc = data['cc']

                require(
                    len(set(rr[chosen].tolist())) == len(chosen),
                    'WITNESS_STATION_COLLISION'
                )

                require(
                    len(set(cc[chosen].tolist())) == len(chosen),
                    'WITNESS_SLOT_COLLISION'
                )

                actual_gain = int(round(tg[chosen].sum()))
                actual_cost = float(fc[chosen].sum())

                hold_vector = np.bincount(
                    rr[chosen],
                    weights=hg[chosen],
                    minlength=n
                )

                delta = hold_vector - data['frozen']

                valid_sign = (
                    np.all(delta >= -1e-6)
                    if name == 'NO_LOSS'
                    else np.all(delta <= 1e-6)
                )

                require(
                    lower_gain <= actual_gain <= target
                    and actual_cost <= cost_cap + 1e-5
                    and valid_sign,
                    'WITNESS_VERIFICATION_FAILED'
                )

                test.update({
                    'status': 'FEASIBLE_WITNESS',
                    'training_gain': actual_gain,
                    'training_gain_shortfall': target - actual_gain,
                    'training_cost': actual_cost,
                    'holdout_total': int(round(
                        data['base'].sum() + hold_vector.sum()
                    )),
                    'worst_station_loss': int(
                        np.maximum(-delta, 0).max()
                    ),
                    'zero_gain_edges_used': int(
                        (tg[chosen] == 0).sum()
                    ),
                    'selected_edges': [
                        [int(rr[e]), int(cc[e])]
                        for e in chosen
                    ]
                })

        result['tests'][name] = test

        # A verified witness is sufficient for avoidability.
        if test['status'] == 'FEASIBLE_WITNESS':
            break

    statuses = [
        v['status']
        for v in result['tests'].values()
    ]

    if 'FEASIBLE_WITNESS' in statuses:
        classification = 'AVOIDABLE'

    elif (
        len(statuses) == 2
        and statuses == ['PROVEN_INFEASIBLE'] * 2
    ):
        classification = 'UNAVOIDABLE'

    else:
        classification = 'UNRESOLVED'

    result['classification'] = classification

    return result


def run(smoke, time_limit):
    cases, original = load_cases()

    require(
        SOURCE.resolve().is_relative_to(ROOT.resolve()),
        'SOURCE_OUTSIDE_PROJECT'
    )

    OUTPUT.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now(
        timezone.utc
    ).strftime('%Y%m%dT%H%M%S%fZ')

    out = OUTPUT / (
        'stage21z_gain_cost_relaxation_' + timestamp
    )

    out.mkdir(parents=True, exist_ok=False)

    if smoke:
        selected = [
            c for c in cases
            if c['classification'] == 'UNAVOIDABLE_ALL_VALID_EDGES'
        ][:smoke]
    else:
        selected = cases

    counts = defaultdict(Counter)
    records = []

    print(
        '========== GAIN/COST RELAXATION ==========',
        flush=True
    )
    print('BASELINE_MIXED:', len(cases), flush=True)
    print('CASES_THIS_RUN:', len(selected), flush=True)
    print('SCENARIOS:', len(SCENARIOS), flush=True)

    for index, case in enumerate(selected, 1):

        inp = get_input(case)
        data = build_matrices(inp)

        report = {
            'identity': case['identity'],
            'baseline_classification': case['classification'],
            'input_sha256': sha(inp),
            'scenarios': {}
        }

        for label, gain_gap, cost_factor in SCENARIOS:

            if case['classification'] == 'AVOIDABLE_ALL_VALID_EDGES':

                # Relaxing constraints cannot invalidate an existing
                # feasible NO_LOSS witness.
                outcome = {
                    'classification': 'AVOIDABLE',
                    'inferred_by_set_inclusion': True,
                    'reason': 'Baseline feasible witness remains feasible'
                }

            else:
                outcome = solve_case(
                    data,
                    gain_gap,
                    cost_factor,
                    time_limit
                )

            report['scenarios'][label] = outcome
            counts[label][outcome['classification']] += 1

        records.append(report)

        (out / f'case_{index:03d}.json').write_text(
            json.dumps(
                report,
                indent=2,
                ensure_ascii=False
            ),
            encoding='utf-8'
        )

        summary = {
            'status': 'IN_PROGRESS',
            'completed': index,
            'planned': len(selected),
            'original_full206_counts': original['counts'],
            'scenarios': {
                k: dict(v)
                for k, v in counts.items()
            },
            'holdout_oracle_ex_post': True,
            'not_causal_capacity_isolation': True,
            'nonindependent_scenario_configurations': True
        }

        (out / 'summary.json').write_text(
            json.dumps(summary, indent=2),
            encoding='utf-8'
        )

        result_line = ' '.join(
            f'{name}={v["classification"]}'
            for name, v in report['scenarios'].items()
        )

        print(
            f'CASE {index}/{len(selected)}',
            case['identity'],
            result_line,
            flush=True
        )

    unresolved = any(
        counts[label].get('UNRESOLVED', 0) > 0
        for label, _, _ in SCENARIOS
    )

    if smoke:
        status = 'SMOKE_COMPLETE'
    elif unresolved:
        status = 'COMPLETE_WITH_UNRESOLVED'
    else:
        status = 'PASS'

    summary.update({
        'status': status,
        'source_summary_sha256': sha(SOURCE / 'summary.json')
    })

    (out / 'summary.json').write_text(
        json.dumps(summary, indent=2),
        encoding='utf-8'
    )

    print(
        '========== RELAXATION FINAL ==========',
        flush=True
    )

    print('STATUS:', status, flush=True)

    for label, _, _ in SCENARIOS:
        print(
            label,
            dict(counts[label]),
            flush=True
        )

    print('RESULT_DIR:', out.relative_to(ROOT), flush=True)
    print('RELAXATION_DONE', flush=True)


def selftest():
    # Synthetic test:
    # Exact training gain prevents NO_LOSS;
    # allowing one fewer training pair permits NO_LOSS.

    valid = np.ones((2, 2), dtype=bool)

    train = np.array([
        [2, 1],
        [1, 1]
    ], dtype=np.int64)

    hold = np.array([
        [0, 1],
        [0, 1]
    ], dtype=np.int64)

    rr, cc = np.where(valid)
    n = m = 2
    E = len(rr)
    j = np.arange(E)

    capacity = coo_matrix(
        (
            np.ones(2 * E),
            (np.r_[rr, n + cc], np.r_[j, j])
        ),
        shape=(n + m, E)
    ).tocsr()

    hs = coo_matrix(
        (
            hold[rr, cc].astype(float),
            (rr, j)
        ),
        shape=(n, E)
    ).tocsr()

    gains = train[rr, cc].astype(float)

    def solve(gap):
        return milp(
            c=np.zeros(E),
            integrality=np.ones(E, dtype=int),
            bounds=Bounds(np.zeros(E), np.ones(E)),
            constraints=[
                LinearConstraint(
                    capacity,
                    np.zeros(n + m),
                    np.ones(n + m)
                ),
                LinearConstraint(
                    gains.reshape(1, -1),
                    [3 - gap],
                    [3]
                ),
                LinearConstraint(
                    hs,
                    [1, 0],
                    [np.inf, np.inf]
                )
            ],
            options={'time_limit': 5}
        )

    require(
        solve(0).status == 2,
        'SELFTEST_EXACT_NOT_INFEASIBLE'
    )

    relaxed = solve(1)

    require(
        relaxed.x is not None,
        'SELFTEST_RELAXED_NO_WITNESS'
    )

    chosen = np.flatnonzero(relaxed.x > 0.5)

    require(
        int(gains[chosen].sum()) == 2,
        'SELFTEST_WRONG_GAIN'
    )

    print(
        'SELFTEST_EXACT_INFEASIBLE_RELAXED_FEASIBLE_PASS',
        flush=True
    )


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        '--time-limit',
        type=int,
        default=30
    )

    parser.add_argument(
        '--smoke',
        type=int,
        default=0
    )

    parser.add_argument(
        '--selftest',
        action='store_true'
    )

    args = parser.parse_args()

    require(
        5 <= args.time_limit <= 300,
        'INVALID_TIME_LIMIT'
    )

    require(
        0 <= args.smoke <= 152,
        'INVALID_SMOKE_COUNT'
    )

    if args.selftest:
        selftest()
    else:
        run(args.smoke, args.time_limit)


if __name__ == '__main__':
    main()
