from pathlib import Path
from datetime import datetime, timezone
import csv
import hashlib
import json
import os
import sys
import numpy as np

R = Path('/home/msoylu/alper/FromNCharge')
H = R / 'results/audits/stage21h/stage21h_raca_pilot.py'
O = R / 'results/audits/stage21u'

if not H.is_file():
    raise SystemExit('STOP_STAGE21H_MISSING')

stageh_sha = hashlib.sha256(H.read_bytes()).hexdigest()
source = H.read_text(encoding='utf-8')
cut = '\ndef record(loc):\n'
old_dir = "O = R / 'results/audits/stage21h'"

if source.count(cut) != 1 or source.count(old_dir) != 1:
    raise SystemExit('STOP_STAGE21H_SOURCE_LAYOUT')

prefix = source.split(cut, 1)[0].replace(
    old_dir,
    "O = R / 'results/audits/stage21u'",
    1
)

compile(prefix, str(H), 'exec')
exec(compile(prefix, str(H), 'exec'), globals())

# Fixed before looking at benchmark outcomes.
SEED = 20261125
SCALES_SECONDS = (50., 250., 1000., 5000.)
ATTEMPTS_PER_SCALE = 40
COST_TOLERANCE = 0.05
NEAR_TRAIN_GAP_PAIRS = 7

rng = np.random.default_rng(SEED)
results = []
completed = []

def record(loc):
    if completed:
        return

    identity = (
        loc['mid'],
        round(float(loc['loss']), 8),
        int(loc['rep']),
        int(loc['ports']),
        loc['pname'],
        round(float(loc['soc']), 8)
    )

    if identity != (
        MASK, LOSS, REP, PORTS, PROFILE, SOC
    ):
        raise ValueError(
            'STOP_CASE_IDENTITY: ' + str(identity)
        )

    names = list(loc['names'])

    if len(names) != 101 or len(set(names)) != 101:
        raise ValueError('STOP_STATION_IDS')

    newtrain = np.asarray(
        loc['new_train'], dtype=np.int64
    )
    newtest = np.asarray(
        loc['new_test'], dtype=np.int64
    )
    oldsel = np.asarray(
        loc['old_sel'], dtype=int
    )
    oldslot = np.asarray(
        loc['slot_sel'], dtype=int
    )
    refsel = np.asarray(
        loc['ref_sel'], dtype=int
    )
    valid = np.asarray(
        loc['valid'], dtype=bool
    )
    finish = np.asarray(
        loc['finish'], dtype=float
    )
    slots = np.asarray(
        loc['slots'], dtype=int
    )

    base = np.asarray(
        loc['new'][(
            'holdout_oct_dec', PROFILE, SOC
        )]['baseline'],
        dtype=int
    )

    n, m = valid.shape

    if (
        newtrain.shape != newtest.shape
        or newtrain.shape[0] != n
        or n != 101
        or finish.shape != valid.shape
        or slots.shape != (m,)
    ):
        raise ValueError('STOP_MATRIX_DIMENSIONS')

    if not np.all(
        (slots >= 0)
        & (slots < newtrain.shape[1])
    ):
        raise ValueError('STOP_SLOT_MAPPING')

    def totals(gain, sel):
        return np.asarray(
            ns['totals'](gain, sel),
            dtype=np.int64
        )

    frozen_test = totals(newtest, oldsel)

    for i, idx in enumerate(oldslot):
        if idx >= 0 and not valid[i, idx]:
            frozen_test[i] = 0

    frozen_total = int(
        base.sum() + frozen_test.sum()
    )

    std_test = totals(newtest, refsel)
    standard_total = int(
        base.sum() + std_test.sum()
    )

    if (frozen_total, standard_total) != (1591, 1594):
        raise ValueError('STOP_HISTORICAL_REPLAY')

    baseline_sel, baseline_idx = ns['exact'](
        valid, finish, slots, newtrain
    )

    if not np.array_equal(
        baseline_sel, refsel
    ):
        raise ValueError(
            'STOP_ORIGINAL_OPTIMIZER_REPLAY'
        )

    def total_cost(idx):
        rr = np.flatnonzero(idx >= 0)
        return float(
            finish[rr, idx[rr]].sum()
        )

    std_train_gain = int(
        totals(newtrain, refsel).sum()
    )
    std_cost = total_cost(baseline_idx)

    std_loss = np.maximum(
        frozen_test - std_test, 0
    )

    std_worst = int(std_loss.max())
    std_gross = int(std_loss.sum())

    permitted = (
        valid
        & (newtrain[:, slots] > 0)
    )

    slotgain = newtrain[:, slots].astype(float)

    core = np.where(
        permitted,
        -10000.0 * slotgain + finish,
        1e12
    )

    blank = np.zeros((n, n), dtype=float)

    if (
        std_train_gain != 6657
        or std_worst != 11
        or std_gross != 11
    ):
        raise ValueError(
            'STOP_PRIMARY_BASELINE_REPLAY'
        )

    baseline_signature = tuple(
        map(int, baseline_idx.tolist())
    )

    seen = {baseline_signature}

    counts = {
        'attempts': 0,
        'same_as_standard': 0,
        'higher_train_gain': 0,
        'below_near_gain': 0,
        'cost_too_high': 0,
        'accepted_duplicate': 0,
        'accepted_exact': 0,
        'accepted_near_only': 0
    }

    cost_limit = (
        std_cost
        + max(
            60.0,
            COST_TOLERANCE * abs(std_cost)
        )
    )

    for scale in SCALES_SECONDS:
        for draw in range(ATTEMPTS_PER_SCALE):
            counts['attempts'] += 1

            jitter = (
                rng.standard_normal((n, m))
                * scale
            )

            objective = np.where(
                permitted,
                core + jitter,
                1e12
            )

            rr, cc = linear_sum_assignment(
                np.hstack((objective, blank))
            )

            take = cc < m
            r, c = rr[take], cc[take]

            if np.any(~permitted[r, c]):
                raise ValueError(
                    'STOP_INELIGIBLE_ASSIGNMENT'
                )

            idx = np.full(n, -1, dtype=int)
            idx[r] = c

            signature = tuple(
                map(int, idx.tolist())
            )

            if signature == baseline_signature:
                counts['same_as_standard'] += 1
                continue

            choice = np.full(n, -1, dtype=int)
            choice[r] = slots[c]

            train_gain = int(
                totals(newtrain, choice).sum()
            )

            completion_cost = total_cost(idx)

            if train_gain > std_train_gain:
                counts['higher_train_gain'] += 1
                continue

            if (
                std_train_gain - train_gain
                > NEAR_TRAIN_GAP_PAIRS
            ):
                counts['below_near_gain'] += 1
                continue

            if completion_cost > cost_limit:
                counts['cost_too_high'] += 1
                continue

            if signature in seen:
                counts['accepted_duplicate'] += 1
                continue

            seen.add(signature)

            if train_gain == std_train_gain:
                counts['accepted_exact'] += 1
                stratum = 'equal_training_gain'
            else:
                counts['accepted_near_only'] += 1
                stratum = 'near_training_gain'

            test = totals(newtest, choice)

            loss = np.maximum(
                frozen_test - test,
                0
            )

            results.append({
                'jitter_scale_seconds': scale,
                'draw': draw,
                'stratum': stratum,
                'train_gain': train_gain,
                'train_gap_pairs':
                    std_train_gain - train_gain,
                'training_completion_cost':
                    round(completion_cost, 4),
                'training_cost_difference':
                    round(
                        completion_cost - std_cost,
                        4
                    ),
                'changed_station_slots':
                    int(
                        (idx != baseline_idx).sum()
                    ),
                'holdout_total_feasible':
                    int(base.sum() + test.sum()),
                'holdout_net_vs_frozen':
                    int(
                        test.sum() - frozen_test.sum()
                    ),
                'holdout_worst_station_loss':
                    int(loss.max()),
                'holdout_gross_station_loss':
                    int(loss.sum()),
                'holdout_stations_loss_ge5':
                    int((loss >= 5).sum()),

                'changed_station_sites':
                    int((choice != refsel).sum()),
                'site_signature_sha256':
                    hashlib.sha256(
                        np.asarray(
                            choice, dtype=np.int32
                        ).tobytes()
                    ).hexdigest()[:16],
                'train_gain_vector_sha256':
                    hashlib.sha256(
                        np.asarray(
                            totals(newtrain, choice),
                            dtype=np.int32
                        ).tobytes()
                    ).hexdigest()[:16],
                'holdout_gain_vector_sha256':
                    hashlib.sha256(
                        np.asarray(
                            test, dtype=np.int32
                        ).tobytes()
                    ).hexdigest()[:16],
                'holdout_loss_vector_sha256':
                    hashlib.sha256(
                        np.asarray(
                            loss, dtype=np.int32
                        ).tobytes()
                    ).hexdigest()[:16],
                'slot_signature_sha256':
                    hashlib.sha256(
                        np.asarray(
                            idx, dtype=np.int32
                        ).tobytes()
                    ).hexdigest()[:16]
            })

    def summarize(group):
        if not group:
            return {'unique_candidates': 0}

        worst = np.array([
            r['holdout_worst_station_loss']
            for r in group
        ])

        total = np.array([
            r['holdout_total_feasible']
            for r in group
        ])

        return {
            'unique_candidates': len(group),
            'worst_station_loss_min':
                int(worst.min()),
            'worst_station_loss_median':
                float(np.median(worst)),
            'worst_station_loss_max':
                int(worst.max()),
            'holdout_total_min':
                int(total.min()),
            'holdout_total_median':
                float(np.median(total)),
            'holdout_total_max':
                int(total.max()),
            'fewer_local_losses_than_standard':
                int((worst < std_worst).sum()),
            'at_least_standard_holdout_total_and_less_local_loss':
                int(
                    (
                        (total >= standard_total)
                        & (worst < std_worst)
                    ).sum()
                )
        }

    summary = {
        'baseline': {
            'train_gain': std_train_gain,
            'train_completion_cost': std_cost,
            'holdout_frozen_total': frozen_total,
            'holdout_standard_total': standard_total,
            'holdout_standard_worst_station_loss':
                std_worst,
            'holdout_standard_gross_station_loss':
                std_gross
        },
        'generation': counts,
        'equal_training_gain': summarize([
            r for r in results
            if r['stratum'] == 'equal_training_gain'
        ]),
        'near_training_gain': summarize([
            r for r in results
            if r['stratum'] == 'near_training_gain'
        ])
    }


    def diversity(group):
        if not group:
            return {'candidate_count': 0}

        return {
            'candidate_count': len(group),
            'distinct_slot_assignments': len({
                x['slot_signature_sha256']
                for x in group
            }),
            'distinct_station_site_assignments': len({
                x['site_signature_sha256']
                for x in group
            }),
            'distinct_train_gain_vectors': len({
                x['train_gain_vector_sha256']
                for x in group
            }),
            'distinct_holdout_gain_vectors': len({
                x['holdout_gain_vector_sha256']
                for x in group
            }),
            'distinct_holdout_loss_vectors': len({
                x['holdout_loss_vector_sha256']
                for x in group
            }),
            'same_station_sites_as_standard': sum(
                x['changed_station_sites'] == 0
                for x in group
            ),
            'site_changes_min': min(
                x['changed_station_sites']
                for x in group
            ),
            'site_changes_median': float(
                np.median([
                    x['changed_station_sites']
                    for x in group
                ])
            ),
            'site_changes_max': max(
                x['changed_station_sites']
                for x in group
            )
        }

    summary['structural_diversity'] = {
        'equal_training_gain': diversity([
            x for x in results
            if x['stratum'] == 'equal_training_gain'
        ]),
        'near_training_gain': diversity([
            x for x in results
            if x['stratum'] == 'near_training_gain'
        ]),
        'all_accepted': diversity(results)
    }

    print(
        'SITE_ASSIGNMENT_DIVERSITY:',
        json.dumps(
            summary['structural_diversity'],
            ensure_ascii=False
        ),
        flush=True
    )

    print(
        'BASELINE_REPLAY_PASS:',
        json.dumps(summary['baseline']),
        flush=True
    )

    print(
        'GENERATION_AUDIT:',
        json.dumps(counts),
        flush=True
    )

    print(
        'EQUAL_TRAINING_GAIN:',
        json.dumps(summary['equal_training_gain']),
        flush=True
    )

    print(
        'NEAR_TRAINING_GAIN:',
        json.dumps(summary['near_training_gain']),
        flush=True
    )

    completed.append(summary)

def tracer(frame, event, arg):
    if (
        event == 'call'
        and frame.f_code is ns['main'].__code__
    ):
        def trace_line(f, ev, unused):
            if (
                ev == 'line'
                and f.f_lineno == hook[0]
            ):
                record(f.f_locals)

            return trace_line

        return trace_line

    return None

old_env = os.environ.get(
    'FNCHARGE_16D_MASK_ID'
)

try:
    os.environ[
        'FNCHARGE_16D_MASK_ID'
    ] = MASK

    sys.settrace(tracer)

    try:
        ns['main']()
    finally:
        sys.settrace(None)

finally:
    if old_env is None:
        os.environ.pop(
            'FNCHARGE_16D_MASK_ID',
            None
        )
    else:
        os.environ[
            'FNCHARGE_16D_MASK_ID'
        ] = old_env

if len(completed) != 1:
    raise SystemExit(
        'STOP_NO_SINGLE_CASE_AUDIT'
    )

if hashlib.sha256(
    H.read_bytes()
).hexdigest() != stageh_sha:
    raise SystemExit(
        'STOP_STAGE21H_SOURCE_CHANGED'
    )

for rel, expected_hash in hash_before.items():
    if sha(R / rel) != expected_hash:
        raise SystemExit(
            'STOP_UPSTREAM_SOURCE_CHANGED: '
            + rel
        )

O.mkdir(parents=True, exist_ok=True)

stamp = datetime.now(
    timezone.utc
).strftime('%Y%m%dT%H%M%S%fZ')

report_file = O / (
    'stage21u_site_assignment_diversity_'
    + stamp + '.json'
)

csv_file = O / (
    'stage21u_site_assignment_candidates_'
    + stamp + '.csv'
)

if results:
    with csv_file.open(
        'x', newline='', encoding='utf-8'
    ) as f:
        writer = csv.DictWriter(
            f, fieldnames=list(results[0])
        )
        writer.writeheader()
        writer.writerows(results)

report = {
    'stage': '0.21U',
    'status': 'PASS',
    'scope':
        'One extreme boundary-sensitive London pilot',
    'mask_id': MASK,
    'site_loss': LOSS,
    'site_replicate': REP,
    'ports': PORTS,
    'profile': PROFILE,
    'soc': SOC,
    'sampler': {
        'random_seed': SEED,
        'jitter_scales_seconds': SCALES_SECONDS,
        'draws_per_scale': ATTEMPTS_PER_SCALE,
        'train_gain_max_gap_pairs':
            NEAR_TRAIN_GAP_PAIRS,
        'training_completion_cost_relative_tolerance':
            COST_TOLERANCE,
        'candidate_selection_uses_holdout': False,
        'uniform_over_feasible_assignments': False
    },
    'results': completed[0],
    'candidate_count': len(results),
    'candidate_csv':
        str(csv_file.relative_to(R))
        if results else None,
    'source_stage21h_sha256': stageh_sha,
    'historical_inputs_unchanged': True
}

with report_file.open(
    'x', encoding='utf-8'
) as f:
    json.dump(
        report, f,
        indent=2,
        ensure_ascii=False
    )

print('STATUS: PASS')
print('CANDIDATE_COUNT:', len(results))
print(
    'CANDIDATE_CSV:',
    csv_file.relative_to(R)
    if results else 'NONE'
)
print('REPORT:', report_file.relative_to(R))
print('ORIGINAL_SOURCES_MODIFIED: NO')
print('STAGE21U_DONE')
