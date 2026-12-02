#!/usr/bin/env python3

"""
Stage 21Z: Exact-training-gain MILP reference.

- Preserve the standard training gain exactly.
- Enforce one assignment per station and one per slot.
- Retain the predefined training-cost ceiling.
- Generate alternative station-to-site maps.
- Never use holdout outcomes to select alternatives.
- Preserve all original research files.
"""

from pathlib import Path
from datetime import datetime, timezone
import argparse
import hashlib
import json

import numpy as np
from scipy.optimize import milp, LinearConstraint, Bounds
from scipy.sparse import coo_matrix


def sha(data):
    return hashlib.sha256(data).hexdigest()


def audit(path, n_trials=6, per_solve_seconds=20, seed=20261126):

    with np.load(path, allow_pickle=False) as z:

        required = {
            'valid',
            'finish',
            'slots',
            'train_gain',
            'holdout_gain',
            'standard_indices',
            'frozen_holdout',
            'base_holdout',
            'station_names'
        }

        missing = required - set(z.files)

        if missing:
            raise RuntimeError(
                'NPZ_FIELDS_MISSING_' + str(sorted(missing))
            )

        valid = z['valid'].astype(bool)
        finish = z['finish'].astype(float)
        slots = z['slots'].astype(int)
        train = z['train_gain'].astype(np.int64)
        hold = z['holdout_gain'].astype(np.int64)
        standard = z['standard_indices'].astype(int)
        frozen = z['frozen_holdout'].astype(np.int64)
        base = z['base_holdout'].astype(np.int64)

        names = [
            str(v) for v in z['station_names']
        ]

    n, m = valid.shape

    if not (
        n == 101
        and finish.shape == (n, m)
        and slots.shape == (m,)
        and train.shape == hold.shape
        and train.shape[0] == n
        and standard.shape == (n,)
        and frozen.shape == (n,)
        and base.shape == (n,)
        and len(names) == n
        and len(set(names)) == n
    ):
        raise RuntimeError('INVALID_INPUT_SHAPES')

    if not (
        np.all(slots >= 0)
        and np.all(slots < train.shape[1])
    ):
        raise RuntimeError('INVALID_SITE_MAPPING')

    if not np.all(np.isfinite(finish[valid])):
        raise RuntimeError('INVALID_COMPLETION_COST')

    assigned = np.flatnonzero(standard >= 0)

    if (
        np.any(standard < -1)
        or np.any(standard >= m)
        or len(set(standard[assigned].tolist())) != len(assigned)
    ):
        raise RuntimeError('STANDARD_CAPACITY_INVALID')

    if np.any(~valid[assigned, standard[assigned]]):
        raise RuntimeError('STANDARD_INVALID_EDGES')

    base_train = int(
        train[
            assigned,
            slots[standard[assigned]]
        ].sum()
    )

    if base_train <= 0:
        raise RuntimeError('EMPTY_TRAIN_BASELINE')

    base_cost = float(
        finish[assigned, standard[assigned]].sum()
    )

    cost_cap = base_cost + max(
        60.0,
        abs(base_cost) * 0.05
    )

    rr, cc = np.where(
        valid & (train[:, slots] > 0)
    )

    E = len(rr)

    if E == 0:
        raise RuntimeError('EMPTY_MILP')

    edge_site = slots[cc]
    gains = train[rr, edge_site].astype(float)
    cost = finish[rr, cc]

    matrix = coo_matrix(
        (
            np.ones(2 * E),
            (
                np.r_[rr, n + cc],
                np.r_[
                    np.arange(E),
                    np.arange(E)
                ]
            )
        ),
        shape=(n + m, E)
    ).tocsr()

    constraints = [
        LinearConstraint(
            matrix,
            np.zeros(n + m),
            np.ones(n + m)
        ),
        LinearConstraint(
            gains[None, :],
            base_train,
            base_train
        ),
        LinearConstraint(
            cost[None, :],
            -np.inf,
            cost_cap
        )
    ]

    def evaluate(pick):

        selected = np.flatnonzero(pick >= 0)

        sites = np.full(n, -1, dtype=int)

        sites[selected] = slots[pick[selected]]

        charging = np.zeros(n, dtype=np.int64)

        charging[selected] = hold[
            selected,
            sites[selected]
        ]

        difference = charging - frozen

        losing = np.flatnonzero(difference < 0)

        worst_loss = int(
            max(0, (-difference).max(initial=0))
        )

        return {
            'training_gain': int(
                train[
                    selected,
                    sites[selected]
                ].sum()
            ),
            'holdout_total': int(
                base.sum() + charging.sum()
            ),
            'holdout_net_gain': int(
                difference.sum()
            ),
            'gross_loss': int(
                np.maximum(-difference, 0).sum()
            ),
            'worst_loss': worst_loss,
            'mixed': bool(
                np.any(difference > 0)
                and np.any(difference < 0)
            ),
            'stations_with_loss': int(
                len(losing)
            ),
            'site_map_digest': sha(
                np.asarray(
                    sites,
                    dtype='<i8'
                ).tobytes()
            ),
            'outcome_digest': sha(
                np.asarray(
                    difference,
                    dtype='<i8'
                ).tobytes()
            ),
            'worst_stations': [
                names[i] for i in losing
                if -difference[i] == worst_loss
            ],
            'site_map': sites
        }

    baseline = evaluate(standard)

    if baseline['training_gain'] != base_train:
        raise RuntimeError(
            'STANDARD_TRAIN_REPLAY_FAILED'
        )

    rng = np.random.default_rng(seed)

    known = {
        baseline['site_map_digest']
    }

    alternatives = []
    stop_reason = 'TRIAL_LIMIT'

    def exclude_site_map(site_map):

        old_assigned = int(
            np.count_nonzero(site_map >= 0)
        )

        if old_assigned == 0:
            raise RuntimeError(
                'EMPTY_BASELINE_MAP'
            )

        coeff = np.where(
            site_map[rr] == edge_site,
            1.0,
            np.where(
                site_map[rr] < 0,
                -1.0,
                0.0
            )
        )

        return LinearConstraint(
            coeff[None, :],
            -np.inf,
            old_assigned - 1
        )

    constraints.append(
        exclude_site_map(baseline['site_map'])
    )

    for t in range(n_trials):

        # Randomized training-time cost only.
        # Holdout never enters the MILP objective.

        scale = max(
            1.0,
            float(np.std(cost))
        ) * 0.7

        trial_cost = (
            cost
            + scale * rng.normal(size=E)
        )

        result = milp(
            c=trial_cost,
            integrality=np.ones(E, dtype=int),
            bounds=Bounds(
                np.zeros(E),
                np.ones(E)
            ),
            constraints=constraints,
            options={
                'time_limit': float(
                    per_solve_seconds
                ),
                'mip_rel_gap': 0.0
            }
        )

        if result.status == 2:

            stop_reason = (
                'EXHAUSTED_EXACT_GAIN_'
                'AND_COST_FEASIBLE_MAPS'
            )
            break

        if result.status != 0 or result.x is None:

            stop_reason = (
                'UNRESOLVED_SOLVER_STATUS_'
                + str(result.status)
            )
            break

        chosen = np.flatnonzero(
            result.x > 0.5
        )

        if (
            len(set(rr[chosen])) != len(chosen)
            or len(set(cc[chosen])) != len(chosen)
        ):
            raise RuntimeError(
                'CAPACITY_VIOLATION'
            )

        pick = np.full(
            n,
            -1,
            dtype=int
        )

        pick[rr[chosen]] = cc[chosen]

        candidate = evaluate(pick)

        actual_cost = float(
            cost[chosen].sum()
        )

        if candidate['training_gain'] != base_train:
            raise RuntimeError('GAIN_MISMATCH')

        if actual_cost > cost_cap + 1e-5:
            raise RuntimeError('COST_CAP_MISMATCH')

        if candidate['site_map_digest'] in known:
            raise RuntimeError('NOGOOD_DUPLICATE')

        known.add(
            candidate['site_map_digest']
        )

        constraints.append(
            exclude_site_map(
                candidate['site_map']
            )
        )

        candidate.pop('site_map')

        candidate['training_cost'] = round(
            actual_cost,
            6
        )

        alternatives.append(candidate)

    baseline.pop('site_map')

    return {
        'status': (
            'INCOMPLETE'
            if stop_reason.startswith('UNRESOLVED_')
            else 'PASS'
        ),
        'method': (
            'Exact training-gain MILP; '
            'randomized training-cost objective; '
            'nonuniform alternative search; '
            'site-map exclusion'
        ),
        'holdout_used_in_candidate_selection': False,
        'input': str(path),
        'input_sha256': sha(path.read_bytes()),
        'n_stations': n,
        'n_slots': m,
        'n_eligible_edges': E,
        'seed': seed,
        'trials_requested': n_trials,
        'trials_solved': len(alternatives),
        'stop_reason': stop_reason,
        'reference_training_gain': base_train,
        'reference_cost': round(base_cost, 6),
        'cost_cap': round(cost_cap, 6),
        'frozen_holdout_total': int(
            base.sum() + frozen.sum()
        ),
        'baseline': baseline,
        'alternative_maps': len(alternatives),
        'different_station_effect_patterns': len({
            x['outcome_digest']
            for x in alternatives
        }),
        'mixed_alternatives': sum(
            x['mixed']
            for x in alternatives
        ),
        'alternatives': alternatives
    }


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        '--input-dir',
        type=Path,
        required=True
    )

    parser.add_argument(
        '--trials',
        type=int,
        default=6
    )

    parser.add_argument(
        '--time-limit',
        type=int,
        default=20
    )

    args = parser.parse_args()

    d = args.input_dir

    expected = [
        'corridor_q25__equal164__rep00',
        'corridor_q50__equal164__rep00',
        'corridor_q75__equal164__rep00',
        'original101__equal164__rep00'
    ]

    out = d.parent / (
        'stage21z_exact_gain_reference_'
        + datetime.now(timezone.utc).strftime(
            '%Y%m%dT%H%M%S%fZ'
        )
    )

    out.mkdir(
        parents=True,
        exist_ok=False
    )

    reports = []

    for i, mask in enumerate(expected):

        source = (
            d
            / f'{mask}_site1'
            / 'input.npz'
        )

        provenance = (
            d
            / f'{mask}_site1'
            / 'provenance.json'
        )

        if (
            not source.is_file()
            or not provenance.is_file()
        ):
            raise RuntimeError(
                'INPUT_OR_PROVENANCE_MISSING_'
                + mask
            )

        meta = json.loads(
            provenance.read_text(
                encoding='utf-8'
            )
        )

        if (
            meta.get('status') != 'PASS'
            or meta.get('input_sha256')
            != sha(source.read_bytes())
        ):
            raise RuntimeError(
                'PROVENANCE_MISMATCH_' + mask
            )

        print(
            'CASE_RUNNING:',
            mask,
            flush=True
        )

        result = audit(
            source,
            args.trials,
            args.time_limit,
            seed=20261126 + i
        )

        if (
            result['reference_training_gain']
            != int(meta['training_gain'])
            or result['baseline']['holdout_total']
            != int(meta['refitted_holdout'])
            or result['frozen_holdout_total']
            != int(meta['frozen_holdout'])
        ):
            raise RuntimeError(
                'PRIMARY_SOURCE_TOTAL_MISMATCH_'
                + mask
            )

        result['mask'] = mask

        reports.append(result)

        (out / (mask + '.json')).write_text(
            json.dumps(
                result,
                ensure_ascii=False,
                indent=2
            ),
            encoding='utf-8'
        )

        print(
            'CASE_RESULT:',
            mask,
            'STATUS:', result['status'],
            'UNIQUE_ALTERNATIVES:',
            result['alternative_maps'],
            'EFFECT_PATTERNS:',
            result[
                'different_station_effect_patterns'
            ],
            'MIXED:',
            result['mixed_alternatives'],
            'BASE_WORST:',
            result['baseline']['worst_loss'],
            'STOP:',
            result['stop_reason'],
            flush=True
        )

    all_ok = all(
        r['status'] == 'PASS'
        for r in reports
    )

    (out / 'summary.json').write_text(
        json.dumps(
            {
                'status': (
                    'PASS' if all_ok else 'INCOMPLETE'
                ),
                'cases': [
                    {
                        k: v
                        for k, v in r.items()
                        if k != 'alternatives'
                    }
                    for r in reports
                ]
            },
            ensure_ascii=False,
            indent=2
        ),
        encoding='utf-8'
    )

    print(
        '========== STAGE21Z FINAL ==========',
        flush=True
    )

    print(
        'STATUS:',
        'PASS' if all_ok else 'INCOMPLETE',
        flush=True
    )

    print(
        'RESULT_DIR:',
        out,
        flush=True
    )

    print(
        'STAGE21Z_EXACT_GAIN_DONE',
        flush=True
    )


if __name__ == '__main__':
    main()
