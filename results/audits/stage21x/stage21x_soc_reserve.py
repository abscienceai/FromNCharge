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
O = R / 'results/audits/stage21x'

if not H.is_file():
    raise SystemExit('STOP_STAGE21H_MISSING')

h_sha = hashlib.sha256(H.read_bytes()).hexdigest()
src = H.read_text(encoding='utf-8')

cut = '\ndef record(loc):\n'
old_output = "O = R / 'results/audits/stage21h'"

if src.count(cut) != 1 or src.count(old_output) != 1:
    raise SystemExit('STOP_STAGE21H_LAYOUT')

prefix = src.split(cut, 1)[0].replace(
    old_output,
    "O = R / 'results/audits/stage21x'",
    1
)

exec(compile(prefix, str(H), 'exec'), globals())

if (MASK, LOSS, REP, PORTS, PROFILE, SOC) != (
    'corridor_q75__equal164__rep00',
    0.9, 1, 1, 'scenario_M', 0.15
):
    raise SystemExit('STOP_PILOT_IDENTITY')

SOC_VALUES = (0.15, 0.20, 0.25)
LOSS_VALUES = (0.5, 0.9)
POLICIES = (
    'physical_nonnegative',
    'reserve_at_every_leg'
)
GAIN_BUDGET = 2

RESULTS = []
CAPTURED = []


def vectors(matrix, chosen):
    matrix = np.asarray(matrix)
    chosen = np.asarray(chosen)
    n = matrix.shape[0]
    out = np.zeros(n, dtype=np.int64)

    rows = np.flatnonzero(chosen >= 0)

    if len(rows):
        if np.any(chosen[rows] >= matrix.shape[1]):
            raise ValueError('STOP_CHOICE_OUTSIDE_MATRIX')

        out[rows] = matrix[rows, chosen[rows]]

    return out


def cohort(cohort_dict, cohort_name, soc, battery):
    key = (cohort_name, 'scenario_M', soc)
    anchor = (cohort_name, 'scenario_M', 0.15)

    if anchor not in cohort_dict:
        raise ValueError(
            'STOP_THRESHOLD_ANCHOR_MISSING: '
            + cohort_name
        )

    base = cohort_dict[anchor]
    thresholds = base['thresholds']

    expected = np.array([
        np.searchsorted(
            t, battery * 0.15 + 1e-8,
            side='right'
        )
        for t in thresholds
    ], dtype=np.int64)

    if not np.array_equal(
        expected, np.asarray(base['baseline'])
    ):
        raise ValueError(
            'STOP_BASELINE_RECONSTRUCTION'
        )

    if key in cohort_dict:
        given = cohort_dict[key]

        for a, b in zip(
            given['thresholds'], thresholds
        ):
            if not np.array_equal(
                np.asarray(a), np.asarray(b)
            ):
                raise ValueError(
                    'STOP_SOC_DEPENDENT_THRESHOLDS'
                )

        return given

    return {
        'thresholds': thresholds,
        'baseline': np.array([
            np.searchsorted(
                t, battery * soc + 1e-8,
                side='right'
            )
            for t in thresholds
        ], dtype=np.int64)
    }


def minimax(
    valid, finish, slots, gain,
    frozen_train, budget, max_gain
):
    n, m = valid.shape

    g_slot = (
        gain[:, slots]
        if m else np.empty((n, 0), dtype=np.int64)
    )

    allowed_base = valid & (g_slot > 0)

    if np.any(allowed_base):
        big = max(
            10000.,
            2 * n * float(
                np.max(np.abs(finish[allowed_base]))
            ) + 1.
        )
    else:
        big = 10000.

    if (
        g_slot.size
        and big * float(np.max(g_slot)) >= 1e11
    ):
        raise ValueError(
            'STOP_OBJECTIVE_NUMERICAL_SEPARATION'
        )

    def solve(cap):
        allowed = allowed_base & (
            g_slot >= frozen_train[:, None] - cap
        )

        real_cost = np.where(
            allowed,
            -big * g_slot.astype(float) + finish,
            1e12
        )

        dummy_ok = frozen_train <= cap

        dummy_cost = np.repeat(
            np.where(
                dummy_ok[:, None],
                0.,
                1e12
            ),
            n,
            axis=1
        )

        rr, cc = linear_sum_assignment(
            np.hstack((real_cost, dummy_cost))
        )

        take = cc < m
        real_rows = rr[take]
        real_cols = cc[take]

        if (
            np.any(~allowed[real_rows, real_cols])
            or np.any(~dummy_ok[rr[~take]])
        ):
            return None

        indices = np.full(n, -1, dtype=int)
        indices[real_rows] = real_cols

        sites = np.full(n, -1, dtype=int)
        sites[real_rows] = slots[real_cols]

        train_vector = vectors(gain, sites)

        loss_vector = np.maximum(
            frozen_train - train_vector, 0
        )

        if (
            loss_vector.size
            and int(loss_vector.max()) > cap
        ):
            raise ValueError(
                'STOP_LOSS_CAP_VIOLATION'
            )

        cost = float(
            finish[real_rows, real_cols].sum()
        )

        return {
            'sites': sites,
            'train_gain': int(train_vector.sum()),
            'train_worst_loss': int(
                loss_vector.max(initial=0)
            ),
            'train_gross_loss': int(
                loss_vector.sum()
            ),
            'train_cost': cost
        }

    target = max_gain - budget
    lo = 0
    hi = int(frozen_train.max(initial=0))

    while lo < hi:
        mid = (lo + hi) // 2
        sol = solve(mid)

        if (
            sol is not None
            and sol['train_gain'] >= target
        ):
            hi = mid
        else:
            lo = mid + 1

    found = solve(lo)

    if (
        found is None
        or found['train_gain'] < target
    ):
        raise ValueError(
            'STOP_MINIMAX_GAIN_BUDGET'
        )

    if lo > 0:
        prior = solve(lo - 1)

        if (
            prior is not None
            and prior['train_gain'] >= target
        ):
            raise ValueError(
                'STOP_NONMINIMAL_LOSS_BOUND'
            )

    found['minimum_train_loss_bound'] = lo
    return found


def record(loc):
    if CAPTURED:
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
            'STOP_CAPTURE_IDENTITY: '
            + str(identity)
        )

    original = loc['original']
    disrupted = loc['new']

    profile = loc['profiles']['scenario_M']
    battery = float(profile['battery_kwh'])
    measured = float(loc['medians']['EPFL'])

    out0 = np.asarray(loc['out0'])
    back0 = np.asarray(loc['back0'])
    out1 = np.asarray(loc['out1'])
    back1 = np.asarray(loc['back1'])

    n = len(loc['names'])

    if (
        n != 101
        or out0.shape != (n, 357)
        or out1.shape != out0.shape
        or back0.shape != out0.shape
        or back1.shape != out0.shape
    ):
        raise ValueError(
            'STOP_ROUTE_MATRIX_SHAPES'
        )

    masks = {}

    for loss, rep, seed, keep in loc['mask_items']:
        loss = round(float(loss), 8)

        if int(rep) == 1 and loss in LOSS_VALUES:
            sites = np.flatnonzero(
                np.asarray(keep, dtype=bool)
            )

            if loss in masks:
                raise ValueError(
                    'STOP_DUPLICATE_SITE_MASK'
                )

            masks[loss] = sites

    if set(masks) != set(LOSS_VALUES):
        raise ValueError(
            'STOP_SITE_MASK_COVERAGE: '
            + str(list(masks))
        )

    if not np.array_equal(
        masks[0.9],
        np.asarray(loc['retained'])
    ):
        raise ValueError(
            'STOP_ORIGINAL_PILOT_SITE_MASK'
        )

    slot_builder = ns['slot_matrix']
    gain_builder = ns['gains_by_site']
    optimizer = ns['exact']

    for loss in LOSS_VALUES:
        retained = masks[loss]

        old_valid, old_finish, old_slots = (
            slot_builder(
                out0, back0, retained, 1
            )
        )

        valid, finish, slots = slot_builder(
            out1, back1, retained, 1
        )

        if not np.array_equal(old_slots, slots):
            raise ValueError(
                'STOP_SITE_SLOTS_CHANGED'
            )

        for soc in SOC_VALUES:
            intact_train = cohort(
                original, 'train_jan_sep',
                soc, battery
            )

            stress_train = cohort(
                disrupted, 'train_jan_sep',
                soc, battery
            )

            stress_hold = cohort(
                disrupted, 'holdout_oct_dec',
                soc, battery
            )

            base = np.asarray(
                stress_hold['baseline'],
                dtype=np.int64
            )

            if len(base) != n:
                raise ValueError(
                    'STOP_BASELINE_DIMENSION'
                )

            for policy in POLICIES:
                old_train = gain_builder(
                    intact_train, profile,
                    soc, measured,
                    out0, back0, policy
                )

                new_train = gain_builder(
                    stress_train, profile,
                    soc, measured,
                    out1, back1, policy
                )

                new_hold = gain_builder(
                    stress_hold, profile,
                    soc, measured,
                    out1, back1, policy
                )

                old_selection, old_indices = (
                    optimizer(
                        old_valid, old_finish,
                        old_slots, old_train
                    )
                )

                standard, standard_indices = (
                    optimizer(
                        valid, finish,
                        slots, new_train
                    )
                )

                frozen_train = vectors(
                    new_train, old_selection
                )

                frozen_hold = vectors(
                    new_hold, old_selection
                )

                for i, sl in enumerate(old_indices):
                    if sl >= 0 and not valid[i, sl]:
                        frozen_train[i] = 0
                        frozen_hold[i] = 0

                standard_train = vectors(
                    new_train, standard
                )

                standard_hold = vectors(
                    new_hold, standard
                )

                max_gain = int(
                    standard_train.sum()
                )

                mm = minimax(
                    valid, finish, slots,
                    new_train, frozen_train,
                    GAIN_BUDGET, max_gain
                )

                mm_hold = vectors(
                    new_hold, mm['sites']
                )

                used = np.flatnonzero(
                    standard_indices >= 0
                )

                std_cost = float(
                    finish[
                        used,
                        standard_indices[used]
                    ].sum()
                )

                cost_limit = std_cost + max(
                    60.,
                    0.05 * abs(std_cost)
                )

                std_dif = (
                    standard_hold - frozen_hold
                )

                mm_dif = (
                    mm_hold - frozen_hold
                )

                std_loss = np.maximum(
                    -std_dif, 0
                )

                mm_loss = np.maximum(
                    -mm_dif, 0
                )

                std_train_loss = np.maximum(
                    frozen_train - standard_train,
                    0
                )

                positive_slots = (
                    valid
                    & (new_train[:, slots] > 0)
                )

                if (
                    loss == 0.9
                    and soc == 0.15
                    and policy == 'physical_nonnegative'
                ):
                    target = (
                        int(
                            (base + frozen_hold).sum()
                        ),
                        int(
                            (base + standard_hold).sum()
                        ),
                        max_gain,
                        int(std_loss.max())
                    )

                    if target != (
                        1591, 1594, 6657, 11
                    ):
                        raise ValueError(
                            'STOP_STAGE21W_REPLAY: '
                            + str(target)
                        )

                    if not np.array_equal(
                        standard,
                        np.asarray(loc['ref_sel'])
                    ):
                        raise ValueError(
                            'STOP_STANDARD_SITE_REPLAY'
                        )

                    if (
                        mm['train_gain'] != 6655
                        or mm[
                            'minimum_train_loss_bound'
                        ] != 4
                        or int(mm_loss.max()) != 0
                    ):
                        raise ValueError(
                            'STOP_MINIMAX_STAGE21W_REPLAY'
                        )

                entry = {
                    'site_loss': loss,
                    'site_replicate': 1,
                    'initial_soc': soc,
                    'reserve_policy': policy,
                    'ports': 1,
                    'holdout_baseline_without_charging':
                        int(base.sum()),
                    'charge_eligible_training_station_count':
                        int(
                            positive_slots.any(axis=1).sum()
                        ),
                    'charge_eligible_training_station_slot_count':
                        int(positive_slots.sum()),
                    'standard_training_gain':
                        max_gain,
                    'standard_training_completion_cost':
                        round(std_cost, 4),
                    'standard_training_worst_station_loss':
                        int(
                            std_train_loss.max(initial=0)
                        ),
                    'standard_holdout_total':
                        int(
                            (base + standard_hold).sum()
                        ),
                    'frozen_holdout_total':
                        int(
                            (base + frozen_hold).sum()
                        ),
                    'standard_holdout_worst_station_loss':
                        int(std_loss.max(initial=0)),
                    'standard_holdout_stations_loss_ge5':
                        int((std_loss >= 5).sum()),
                    'standard_holdout_mixed_station_signs':
                        bool(
                            np.any(std_dif > 0)
                            and np.any(std_dif < 0)
                        ),
                    'minimax_allowed_training_gain_gap':
                        GAIN_BUDGET,
                    'minimax_minimum_training_loss_cap':
                        mm['minimum_train_loss_bound'],
                    'minimax_actual_training_gain_gap':
                        max_gain - mm['train_gain'],
                    'minimax_training_worst_station_loss':
                        mm['train_worst_loss'],
                    'minimax_training_completion_cost':
                        round(mm['train_cost'], 4),
                    'minimax_within_matched_cost_budget':
                        bool(
                            mm['train_cost']
                            <= cost_limit + 1e-7
                        ),
                    'minimax_holdout_total':
                        int(
                            (base + mm_hold).sum()
                        ),
                    'minimax_holdout_worst_station_loss':
                        int(mm_loss.max(initial=0)),
                    'minimax_holdout_stations_loss_ge5':
                        int((mm_loss >= 5).sum()),
                    'minimax_changed_station_sites':
                        int(
                            (
                                mm['sites'] != standard
                            ).sum()
                        ),
                    'standard_assigned_stations':
                        int((standard >= 0).sum()),
                    'minimax_assigned_stations':
                        int((mm['sites'] >= 0).sum())
                }

                RESULTS.append(entry)

                print(
                    'SOC_RESERVE_RESULT:',
                    json.dumps(entry),
                    flush=True
                )

    CAPTURED.append(True)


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


prior_env = os.environ.get(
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
    if prior_env is None:
        os.environ.pop(
            'FNCHARGE_16D_MASK_ID',
            None
        )
    else:
        os.environ[
            'FNCHARGE_16D_MASK_ID'
        ] = prior_env


if len(CAPTURED) != 1 or len(RESULTS) != 12:
    raise SystemExit(
        'STOP_EXPECTED_12_CONDITIONS'
    )

if hashlib.sha256(
    H.read_bytes()
).hexdigest() != h_sha:
    raise SystemExit(
        'STOP_STAGE21H_SOURCE_CHANGED'
    )

for rel, before in hash_before.items():
    if sha(R / rel) != before:
        raise SystemExit(
            'STOP_UPSTREAM_SOURCE_CHANGED: '
            + rel
        )

O.mkdir(parents=True, exist_ok=True)

stamp = datetime.now(
    timezone.utc
).strftime('%Y%m%dT%H%M%S%fZ')

report = O / (
    'stage21x_soc_reserve_sensitivity_'
    + stamp + '.json'
)

with report.open(
    'x', encoding='utf-8'
) as f:
    json.dump({
        'status': 'PASS',
        'case': MASK,
        'site_replicate': 1,
        'site_loss_values': LOSS_VALUES,
        'soc_values': SOC_VALUES,
        'policies': POLICIES,
        'profile': 'scenario_M',
        'minimax_training_gain_budget_pairs':
            GAIN_BUDGET,
        'holdout_used_in_selection': False,
        'holdout_is_exploratory': True,
        'interpretation':
            'One mask and site seed; hypothetical '
            'vehicle profile and infrastructure losses',
        'original_sources_modified': False,
        'rows': RESULTS
    }, f, indent=2, ensure_ascii=False)

print('RESULT_ROWS:', len(RESULTS))
print('STATUS: PASS')
print('REPORT:', report.relative_to(R))
print('ORIGINAL_SOURCES_MODIFIED: NO')
print('STAGE21X_DONE')
