#!/usr/bin/env python3
"""Stage21Z: all-valid-edge MILP certificates."""

from pathlib import Path
from datetime import datetime, timezone
from collections import Counter, defaultdict
import hashlib
import json
import numpy as np
from scipy.optimize import milp, Bounds, LinearConstraint
from scipy.sparse import coo_matrix, csr_matrix


R = Path('/home/msoylu/alper/FromNCharge')

SOURCE = R / (
    'results/audits/stage21y/'
    'stage21z_primary32_exactgain_20261128T053201105293Z'
)

OUTPUT_ROOT = R / 'results/audits/stage21y'

TIME_LIMIT = 30


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def certify(inp, previous):

    with np.load(inp, allow_pickle=False) as z:
        valid = z['valid'].astype(bool)
        finish = z['finish'].astype(float)
        slots = z['slots'].astype(np.int64)
        train = z['train_gain'].astype(np.int64)
        hold = z['holdout_gain'].astype(np.int64)
        standard = z['standard_indices'].astype(np.int64)
        frozen = z['frozen_holdout'].astype(np.int64)
        base = z['base_holdout'].astype(np.int64)
        names = [str(v) for v in z['station_names']]

    n, m = valid.shape

    check(n == 101, 'INVALID_STATION_COUNT')
    check(finish.shape == (n, m), 'INVALID_FINISH_SHAPE')
    check(slots.shape == (m,), 'INVALID_SLOT_SHAPE')
    check(train.shape == hold.shape, 'GAIN_SHAPE_MISMATCH')
    check(train.shape[0] == n, 'GAIN_STATION_MISMATCH')
    check(standard.shape == (n,), 'INVALID_STANDARD_SHAPE')
    check(frozen.shape == base.shape == (n,), 'INVALID_VECTOR')
    check(len(names) == n and len(set(names)) == n,
          'INVALID_STATION_NAMES')

    check(
        np.all((slots >= 0) & (slots < train.shape[1])),
        'INVALID_SITE_INDEX'
    )

    check(
        np.all(np.isfinite(finish[valid])),
        'NONFINITE_COMPLETION_COST'
    )

    check(
        np.all(train[:, slots][valid] >= 0)
        and np.all(hold[:, slots][valid] >= 0),
        'NEGATIVE_VALID_GAIN_REQUIRES_REVIEW'
    )

    check(
        np.all(frozen >= 0) and np.all(base >= 0),
        'NEGATIVE_REFERENCE_COUNT'
    )

    check(
        np.all(standard >= -1) and np.all(standard < m),
        'INVALID_STANDARD_INDICES'
    )

    assigned = np.flatnonzero(standard >= 0)

    check(
        len(set(standard[assigned].tolist())) == len(assigned),
        'STANDARD_SLOT_COLLISION'
    )

    check(
        np.all(valid[assigned, standard[assigned]]),
        'INVALID_STANDARD_EDGE'
    )

    standard_sites = slots[standard[assigned]]

    target_gain = int(
        train[assigned, standard_sites].sum()
    )

    standard_cost = float(
        finish[assigned, standard[assigned]].sum()
    )

    cost_cap = standard_cost + max(
        60.0,
        0.05 * abs(standard_cost)
    )

    standard_hold = np.zeros(n, dtype=np.int64)

    standard_hold[assigned] = hold[
        assigned,
        standard_sites
    ]

    baseline_delta = standard_hold - frozen

    baseline_mixed = bool(
        np.any(baseline_delta > 0)
        and np.any(baseline_delta < 0)
    )

    baseline_worst = int(
        np.maximum(-baseline_delta, 0).max()
    )

    check(
        target_gain == previous['reference_training_gain'],
        'TRAIN_BASELINE_REPLAY_FAILED'
    )

    check(
        int(base.sum() + standard_hold.sum())
        == previous['baseline']['holdout_total'],
        'HOLDOUT_BASELINE_REPLAY_FAILED'
    )

    check(
        baseline_mixed == previous['baseline']['mixed'],
        'MIXED_BASELINE_REPLAY_FAILED'
    )

    check(
        baseline_worst == previous['baseline']['worst_loss'],
        'WORST_BASELINE_REPLAY_FAILED'
    )

    check(
        abs(standard_cost - previous['reference_cost']) < 1e-5
        and abs(cost_cap - previous['cost_cap']) < 1e-5,
        'COST_BOUND_REPLAY_FAILED'
    )

    # CRITICAL CORRECTION:
    # Include ALL physically valid edges, including train_gain == 0.
    rr, cc = np.where(valid)

    E = len(rr)

    sites = slots[cc]
    tg = train[rr, sites]
    hg = hold[rr, sites]
    costs = finish[rr, cc]

    zero_gain = tg == 0

    result = {
        'baseline_mixed': baseline_mixed,
        'baseline_worst_loss': baseline_worst,
        'baseline_training_gain': target_gain,
        'baseline_holdout_total': int(
            base.sum() + standard_hold.sum()
        ),
        'baseline_cost': standard_cost,
        'cost_cap': cost_cap,
        'valid_edges': int(E),
        'zero_training_edges_included': int(zero_gain.sum()),
        'zero_train_positive_holdout_edges': int(
            np.sum(zero_gain & (hg > 0))
        ),
        'holdout_used_for_ex_post_existence_test': True,
        'tests': {}
    }

    if not baseline_mixed:
        result['classification'] = 'ALREADY_NONMIXED'
        return result

    check(E > 0, 'NO_VALID_EDGES')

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
            hg.astype(float),
            (rr, j)
        ),
        shape=(n, E)
    ).tocsr()

    common = [
        LinearConstraint(
            capacity,
            np.zeros(n + m),
            np.ones(n + m)
        ),
        LinearConstraint(
            csr_matrix(tg.astype(float).reshape(1, -1)),
            [target_gain],
            [target_gain]
        ),
        LinearConstraint(
            csr_matrix(costs.reshape(1, -1)),
            [-np.inf],
            [cost_cap]
        )
    ]

    for label in ('NO_LOSS', 'NO_GAIN'):

        if label == 'NO_LOSS':
            condition = LinearConstraint(
                station_hold,
                frozen.astype(float),
                np.full(n, np.inf)
            )
        else:
            condition = LinearConstraint(
                station_hold,
                np.full(n, -np.inf),
                frozen.astype(float)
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
                'time_limit': TIME_LIMIT,
                'mip_rel_gap': 0.0
            }
        )

        test = {
            'solver_status': int(solution.status),
            'solver_message': str(solution.message)[:250]
        }

        if solution.status == 2:

            test['status'] = 'PROVEN_INFEASIBLE'

        elif solution.x is None:

            test['status'] = 'UNRESOLVED'

        else:

            x = solution.x

            check(
                np.all(
                    (np.abs(x) < 1e-5)
                    | (np.abs(x - 1) < 1e-5)
                ),
                'NONINTEGER_WITNESS'
            )

            chosen = np.flatnonzero(x > 0.5)

            check(
                len(set(rr[chosen].tolist())) == len(chosen),
                'WITNESS_STATION_COLLISION'
            )

            check(
                len(set(cc[chosen].tolist())) == len(chosen),
                'WITNESS_SLOT_COLLISION'
            )

            check(
                int(tg[chosen].sum()) == target_gain,
                'WITNESS_TRAIN_MISMATCH'
            )

            witness_cost = float(costs[chosen].sum())

            check(
                witness_cost <= cost_cap + 1e-5,
                'WITNESS_COST_EXCEEDED'
            )

            hvec = np.bincount(
                rr[chosen],
                weights=hg[chosen],
                minlength=n
            )

            difference = hvec - frozen

            if label == 'NO_LOSS':
                check(
                    np.all(difference >= -1e-6),
                    'NO_LOSS_WITNESS_INVALID'
                )
            else:
                check(
                    np.all(difference <= 1e-6),
                    'NO_GAIN_WITNESS_INVALID'
                )

            site_map = np.full(n, -1, dtype=np.int64)
            site_map[rr[chosen]] = sites[chosen]

            test.update({
                'status': 'FEASIBLE_WITNESS',
                'training_gain': int(tg[chosen].sum()),
                'training_cost': witness_cost,
                'holdout_total': int(round(
                    base.sum() + hvec.sum()
                )),
                'worst_loss': int(
                    max(0, np.max(-difference))
                ),
                'zero_training_edges_used': int(
                    np.sum(tg[chosen] == 0)
                ),
                'zero_train_positive_holdout_used': int(
                    np.sum(
                        (tg[chosen] == 0)
                        & (hg[chosen] > 0)
                    )
                ),
                'site_map_sha256': hashlib.sha256(
                    site_map.astype('<i8').tobytes()
                ).hexdigest(),
                'assignment': [
                    {
                        'station': names[int(rr[e])],
                        'station_index': int(rr[e]),
                        'slot': int(cc[e]),
                        'site': int(sites[e]),
                        'training_gain': int(tg[e]),
                        'holdout_gain': int(hg[e])
                    }
                    for e in chosen
                ]
            })

        result['tests'][label] = test

    statuses = [
        result['tests'][name]['status']
        for name in ('NO_LOSS', 'NO_GAIN')
    ]

    if 'FEASIBLE_WITNESS' in statuses:

        classification = 'AVOIDABLE_ALL_VALID_EDGES'

    elif statuses == [
        'PROVEN_INFEASIBLE',
        'PROVEN_INFEASIBLE'
    ]:

        classification = 'UNAVOIDABLE_ALL_VALID_EDGES'

    else:

        classification = 'UNRESOLVED'

    result['classification'] = classification

    return result


def main():

    check(SOURCE.is_dir(), 'SOURCE_DIRECTORY_MISSING')

    files = sorted(SOURCE.glob('*.result.json'))

    check(
        len(files) == 32,
        f'EXPECTED_32_CASES_FOUND_{len(files)}'
    )

    stamp = datetime.now(
        timezone.utc
    ).strftime('%Y%m%dT%H%M%S%fZ')

    out = OUTPUT_ROOT / (
        'stage21z_allvalid_certificates_' + stamp
    )

    out.mkdir(parents=True, exist_ok=False)

    reports = []

    print(
        '========== ALL-VALID-EDGE CERTIFICATES ==========',
        flush=True
    )

    for index, file in enumerate(files, 1):

        mask = file.name.removesuffix('.result.json')

        inp = (
            SOURCE / f'{mask}_site1' / 'input.npz'
        )

        meta_file = (
            SOURCE / f'{mask}_site1' / 'provenance.json'
        )

        check(
            inp.is_file() and meta_file.is_file(),
            'MISSING_INPUT_OR_PROVENANCE_' + mask
        )

        meta = json.loads(
            meta_file.read_text(encoding='utf-8')
        )

        check(
            meta.get('status') == 'PASS'
            and meta.get('input_sha256') == digest(inp),
            'INVALID_SOURCE_PROVENANCE_' + mask
        )

        previous = json.loads(
            file.read_text(encoding='utf-8')
        )

        check(
            previous.get('status') == 'PASS',
            'PREVIOUS_REPORT_NOT_PASS_' + mask
        )

        result = certify(inp, previous)

        check(
            result['baseline_training_gain']
            == int(meta['training_gain']),
            'PROVENANCE_TRAIN_MISMATCH_' + mask
        )

        check(
            result['baseline_holdout_total']
            == int(meta['refitted_holdout']),
            'PROVENANCE_HOLDOUT_MISMATCH_' + mask
        )

        result['mask'] = mask
        result['input_sha256'] = digest(inp)

        reports.append(result)

        (out / (mask + '.json')).write_text(
            json.dumps(
                result,
                indent=2,
                ensure_ascii=False
            ),
            encoding='utf-8'
        )

        print(
            f'CASE: {index}/32',
            mask,
            'CLASS:', result['classification'],
            'ZERO_EDGES:',
            result['zero_training_edges_included'],
            'NO_LOSS:',
            result['tests'].get(
                'NO_LOSS', {}
            ).get('status', '-'),
            'NO_GAIN:',
            result['tests'].get(
                'NO_GAIN', {}
            ).get('status', '-'),
            flush=True
        )

    counts = Counter(
        x['classification']
        for x in reports
    )

    by_family = defaultdict(Counter)

    for r in reports:
        family = r['mask'].split('__')[0]
        by_family[family][r['classification']] += 1

    summary = {
        'status': 'PASS',
        'scope': (
            '32 primary masks; M SOC=0.15; '
            'site loss=0.9; port=1; '
            'site replicate=1; physical_nonnegative'
        ),
        'all_valid_edges_including_zero_train': True,
        'exact_training_gain': True,
        'holdout_oracle_ex_post': True,
        'not_prospective_policy': True,
        'not_result_for_all_206': True,
        'cases': len(reports),
        'baseline_mixed': sum(
            x['baseline_mixed']
            for x in reports
        ),
        'zero_training_edges_total': sum(
            x['zero_training_edges_included']
            for x in reports
        ),
        'zero_train_positive_holdout_total': sum(
            x['zero_train_positive_holdout_edges']
            for x in reports
        ),
        'counts': dict(counts),
        'by_family': {
            k: dict(v)
            for k, v in by_family.items()
        }
    }

    (out / 'summary.json').write_text(
        json.dumps(
            summary,
            indent=2,
            ensure_ascii=False
        ),
        encoding='utf-8'
    )

    print(
        '========== ALL-VALID-EDGE SUMMARY ==========',
        flush=True
    )

    print(
        'BASELINE_MIXED:',
        summary['baseline_mixed']
    )

    for name, number in sorted(counts.items()):
        print(name + ':', number)

    print(
        'ZERO_TRAIN_EDGES_INCLUDED:',
        summary['zero_training_edges_total']
    )

    print(
        'ZERO_TRAIN_POSITIVE_HOLDOUT:',
        summary['zero_train_positive_holdout_total']
    )

    print(
        'RESULT_DIR:',
        out.relative_to(R)
    )

    print('STATUS: PASS')
    print('STAGE21Z_ALLVALID_DONE')


if __name__ == '__main__':
    main()
