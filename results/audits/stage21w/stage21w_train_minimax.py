from pathlib import Path
from datetime import datetime, timezone
import hashlib
import json
import os
import sys
import numpy as np
from scipy.optimize import linear_sum_assignment

R = Path('/home/msoylu/alper/FromNCharge')
H = R / 'results/audits/stage21h/stage21h_raca_pilot.py'
O = R / 'results/audits/stage21w'

if not H.is_file():
    raise SystemExit('STOP_STAGE21H_MISSING')

h_hash = hashlib.sha256(H.read_bytes()).hexdigest()
src = H.read_text(encoding='utf-8')
cut = '\ndef record(loc):\n'
old = "O = R / 'results/audits/stage21h'"

if src.count(cut) != 1 or src.count(old) != 1:
    raise SystemExit('STOP_ENGINE_LAYOUT')

prefix = src.split(cut, 1)[0].replace(
    old, "O = R / 'results/audits/stage21w'", 1
)

exec(compile(prefix, str(H), 'exec'), globals())

# Training-gain tolerances fixed before this run.
BUDGETS = (0, 2, 7)
COST_REL_TOL = 0.05
records = []

def record(loc):
    if records:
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
        raise ValueError('STOP_SCENARIO_IDENTITY')

    names = list(loc['names'])
    valid = np.asarray(loc['valid'], dtype=bool)
    finish = np.asarray(loc['finish'], dtype=float)
    slots = np.asarray(loc['slots'], dtype=int)
    train = np.asarray(loc['new_train'], dtype=np.int64)
    hold = np.asarray(loc['new_test'], dtype=np.int64)
    ref = np.asarray(loc['ref_sel'], dtype=int)
    old_sel = np.asarray(loc['old_sel'], dtype=int)
    old_slot = np.asarray(loc['slot_sel'], dtype=int)

    n, m = valid.shape

    if (
        len(names) != 101
        or n != 101
        or len(set(names)) != n
        or finish.shape != valid.shape
        or slots.shape != (m,)
        or train.shape != hold.shape
        or train.shape[0] != n
        or np.any(slots < 0)
        or np.any(slots >= train.shape[1])
    ):
        raise ValueError('STOP_MATRIX_SHAPES')

    def totals(gain, choice):
        return np.asarray(
            ns['totals'](gain, choice),
            dtype=np.int64
        )

    frozen_train = totals(train, old_sel)
    frozen_hold = totals(hold, old_sel)

    for i, slot in enumerate(old_slot):
        if slot >= 0 and not bool(valid[i, slot]):
            frozen_train[i] = 0
            frozen_hold[i] = 0

    standard, std_idx = ns['exact'](
        valid, finish, slots, train
    )

    if not np.array_equal(standard, ref):
        raise ValueError('STOP_STANDARD_ASSIGNMENT')

    std_train_gain = int(
        totals(train, standard).sum()
    )

    if std_train_gain != 6657:
        raise ValueError('STOP_TRAIN_GAIN_REFERENCE')

    def cost(idx):
        active = np.flatnonzero(idx >= 0)
        return float(
            finish[active, idx[active]].sum()
        )

    std_cost = cost(std_idx)

    cost_limit = std_cost + max(
        60.0, COST_REL_TOL * abs(std_cost)
    )

    permitted = valid & (train[:, slots] > 0)

    if (
        not permitted.any()
        or not np.all(np.isfinite(finish[permitted]))
    ):
        raise ValueError('STOP_PERMITTED_COSTS')

    # Prioritize integer training gain, then
    # minimize completion cost at equal gain.
    M = max(
        10000.0,
        2 * n
        * float(np.max(np.abs(finish[permitted])))
        + 1.0
    )

    forbidden = 1e12

    if M * float(np.max(train)) > 1e11:
        raise ValueError('STOP_NUMERICAL_SEPARATION')

    def solve(loss_cap):
        # Each station must retain enough training
        # gain to respect the imposed local-loss cap.
        allowed = permitted & (
            train[:, slots]
            >= (frozen_train[:, None] - loss_cap)
        )

        real_obj = np.where(
            allowed,
            -M * train[:, slots].astype(float) + finish,
            forbidden
        )

        # A dummy assignment is allowed only when
        # the station's frozen training gain
        # is no greater than the loss cap.
        dummy_costs = np.where(
            frozen_train <= loss_cap,
            0.0,
            forbidden
        )

        dummies = np.repeat(
            dummy_costs[:, None],
            n,
            axis=1
        )

        rr, cc = linear_sum_assignment(
            np.hstack((real_obj, dummies))
        )

        use_real = cc < m
        r, c = rr[use_real], cc[use_real]
        dummy_rows = rr[~use_real]

        if (
            np.any(~allowed[r, c])
            or np.any(
                frozen_train[dummy_rows] > loss_cap
            )
        ):
            return None

        idx = np.full(n, -1, dtype=int)
        idx[r] = c

        selection = np.full(n, -1, dtype=int)
        selection[r] = slots[c]

        train_vec = totals(train, selection)

        losses = np.maximum(
            frozen_train - train_vec, 0
        )

        if int(losses.max()) > loss_cap:
            raise ValueError('STOP_TRAIN_LOSS_CAP')

        return {
            'selection': selection,
            'slot_selection': idx,
            'train_gain': int(train_vec.sum()),
            'train_worst_loss': int(losses.max()),
            'train_gross_loss': int(losses.sum()),
            'completion_cost': cost(idx)
        }

    max_cap = int(frozen_train.max())
    unconstrained = solve(max_cap)

    if (
        unconstrained is None
        or unconstrained['train_gain'] != std_train_gain
    ):
        raise ValueError('STOP_MAX_GAIN_RECONCILIATION')

    base = np.asarray(
        loc['new'][(
            'holdout_oct_dec',
            PROFILE,
            SOC
        )]['baseline'],
        dtype=np.int64
    )

    standard_hold = totals(hold, standard)
    std_loss = np.maximum(
        frozen_hold - standard_hold, 0
    )

    base_stats = {
        'train_gain': std_train_gain,
        'training_worst_station_loss':
            int(np.maximum(
                frozen_train - totals(train, standard),
                0
            ).max()),
        'training_completion_cost': std_cost,
        'holdout_frozen_total':
            int((base + frozen_hold).sum()),
        'holdout_standard_total':
            int((base + standard_hold).sum()),
        'holdout_standard_worst_loss':
            int(std_loss.max())
    }

    if (
        base_stats['holdout_frozen_total'] != 1591
        or base_stats['holdout_standard_total'] != 1594
        or base_stats['holdout_standard_worst_loss'] != 11
    ):
        raise ValueError('STOP_HOLDOUT_REPLAY')

    frontier = []

    for budget in BUDGETS:
        minimum_gain = std_train_gain - budget

        # Feasibility is monotone in the permitted
        # station-loss cap, enabling binary search.
        lo, hi = 0, max_cap

        while lo < hi:
            mid = (lo + hi) // 2
            sol = solve(mid)

            if (
                sol is not None
                and sol['train_gain'] >= minimum_gain
            ):
                hi = mid
            else:
                lo = mid + 1

        candidate = solve(lo)

        if (
            candidate is None
            or candidate['train_gain'] < minimum_gain
        ):
            raise ValueError('STOP_MINIMAX_CAP_SEARCH')

        if lo > 0:
            smaller = solve(lo - 1)

            if (
                smaller is not None
                and smaller['train_gain'] >= minimum_gain
            ):
                raise ValueError('STOP_MINIMAX_MINIMALITY')

        hold_vec = totals(
            hold, candidate['selection']
        )

        hold_loss = np.maximum(
            frozen_hold - hold_vec, 0
        )

        frontier.append({
            'allowed_training_gain_gap': budget,
            'minimum_train_loss_cap': lo,
            'achieved_training_gain':
                candidate['train_gain'],
            'actual_training_gain_gap':
                std_train_gain - candidate['train_gain'],
            'train_worst_station_loss':
                candidate['train_worst_loss'],
            'train_gross_station_loss':
                candidate['train_gross_loss'],
            'training_completion_cost':
                candidate['completion_cost'],
            'cost_within_stage21t_limit':
                bool(
                    candidate['completion_cost']
                    <= cost_limit + 1e-6
                ),
            'holdout_total_feasible':
                int((base + hold_vec).sum()),
            'holdout_worst_station_loss':
                int(hold_loss.max()),
            'holdout_gross_station_loss':
                int(hold_loss.sum()),
            'changed_station_sites_vs_standard':
                int((
                    candidate['selection'] != standard
                ).sum()),
            'changed_slots_vs_standard':
                int((
                    candidate['slot_selection'] != std_idx
                ).sum())
        })

    print(
        'BASELINE:',
        json.dumps(base_stats),
        flush=True
    )

    print(
        'TRAIN_MINIMAX_SCALING:',
        round(M, 3),
        flush=True
    )

    for item in frontier:
        print(
            'TRAIN_ONLY_MINIMAX:',
            json.dumps(item),
            flush=True
        )

    records.append({
        'baseline': base_stats,
        'frontier': frontier
    })

def tracer(frame, event, arg):
    if (
        event == 'call'
        and frame.f_code is ns['main'].__code__
    ):
        def lines(f, ev, unused):
            if (
                ev == 'line'
                and f.f_lineno == hook[0]
            ):
                record(f.f_locals)

            return lines

        return lines

    return None

oldenv = os.environ.get(
    'FNCHARGE_16D_MASK_ID'
)

try:
    os.environ['FNCHARGE_16D_MASK_ID'] = MASK
    sys.settrace(tracer)

    try:
        ns['main']()
    finally:
        sys.settrace(None)

finally:
    if oldenv is None:
        os.environ.pop(
            'FNCHARGE_16D_MASK_ID', None
        )
    else:
        os.environ['FNCHARGE_16D_MASK_ID'] = oldenv

if len(records) != 1:
    raise SystemExit('STOP_PILOT_CAPTURE')

if hashlib.sha256(H.read_bytes()).hexdigest() != h_hash:
    raise SystemExit('STOP_STAGE21H_MODIFIED')

for rel, value in hash_before.items():
    if sha(R / rel) != value:
        raise SystemExit(
            'STOP_SOURCE_CHANGED: ' + rel
        )

O.mkdir(parents=True, exist_ok=True)

stamp = datetime.now(
    timezone.utc
).strftime('%Y%m%dT%H%M%S%fZ')

out = O / (
    'stage21w_train_only_minimax_'
    + stamp + '.json'
)

with out.open('x', encoding='utf-8') as f:
    json.dump({
        'stage': '0.21W',
        'status': 'PASS',
        'scope':
            'Selected retrospective boundary-stress condition',
        'training_gain_budgets': BUDGETS,
        'train_only_minimax': True,
        'holdout_used_for_selection': False,
        'holdout_evaluation_exploratory': True,
        'cost_tolerance_checked_after_solution': True,
        'cost_budget_is_optimization_constraint': False,
        'source_files_modified': False,
        'results': records[0]
    }, f, ensure_ascii=False, indent=2)

print('STATUS: PASS')
print('REPORT:', out.relative_to(R))
print('ORIGINAL_SOURCES_MODIFIED: NO')
print('STAGE21W_DONE')
