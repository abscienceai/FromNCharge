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
U = R / (
    'results/audits/stage21u/'
    'stage21u_site_assignment_diversity_'
    '20261125T192536189389Z.json'
)
O = R / 'results/audits/stage21v'

for path in (H, U):
    if not path.is_file():
        raise SystemExit('STOP_MISSING: ' + str(path))

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

protected = {str(p): digest(p) for p in (H, U)}

audit = json.loads(U.read_text(encoding='utf-8'))
div = audit['results']['structural_diversity']

if (
    div['equal_training_gain']['distinct_station_site_assignments'] != 8
    or div['near_training_gain']['distinct_station_site_assignments'] != 11
):
    raise SystemExit('STOP_STAGE21U_RECONCILIATION')

source = H.read_text(encoding='utf-8')
cut = '\ndef record(loc):\n'
old = "O = R / 'results/audits/stage21h'"

if source.count(cut) != 1 or source.count(old) != 1:
    raise SystemExit('STOP_SHADOW_ENGINE_LAYOUT')

prefix = source.split(cut, 1)[0].replace(
    old,
    "O = R / 'results/audits/stage21v'",
    1
)

exec(compile(prefix, str(H), 'exec'), globals())

captured = []

def record(loc):
    if captured:
        return

    identity = (
        loc['mid'],
        round(float(loc['loss']), 8),
        int(loc['rep']),
        int(loc['ports']),
        loc['pname'],
        round(float(loc['soc']), 8)
    )

    expected = (MASK, LOSS, REP, PORTS, PROFILE, SOC)

    if identity != expected:
        raise ValueError('STOP_CASE_IDENTITY')

    names = list(loc['names'])
    valid = np.asarray(loc['valid'], dtype=bool)
    finish = np.asarray(loc['finish'], dtype=float)
    slots = np.asarray(loc['slots'], dtype=int)
    gain = np.asarray(loc['new_train'])
    test = np.asarray(loc['new_test'])

    oldsel = np.asarray(loc['old_sel'], dtype=int)
    oldslot = np.asarray(loc['slot_sel'], dtype=int)
    refsel = np.asarray(loc['ref_sel'], dtype=int)

    if (
        len(names) != 101
        or valid.shape != finish.shape
        or valid.shape[1] != len(slots)
    ):
        raise ValueError('STOP_MODEL_DIMENSIONS')

    def totals(matrix, choice):
        return np.asarray(
            ns['totals'](matrix, choice), dtype=int
        )

    frozen_train = totals(gain, oldsel)
    frozen_test = totals(test, oldsel)

    for i, idx in enumerate(oldslot):
        if idx >= 0 and not valid[i, idx]:
            frozen_train[i] = 0
            frozen_test[i] = 0

    standard, standard_idx = ns['exact'](
        valid, finish, slots, gain
    )

    if not np.array_equal(standard, refsel):
        raise ValueError('STOP_STANDARD_REPLAY')

    lam = 0.25

    raca = reassignment(
        valid, finish, slots, gain, frozen_train, lam
    )

    n, m = valid.shape
    slot_gain = gain[:, slots]
    permitted = valid & (slot_gain > 0)
    bonus = np.minimum(
        slot_gain, frozen_train[:, None]
    )

    objective = np.where(
        permitted,
        -10000.0 * (
            slot_gain.astype(float)
            + lam * bonus.astype(float)
        ) + finish,
        1e12
    )

    rr, cc = linear_sum_assignment(
        np.hstack((objective, np.zeros((n, n))))
    )

    take = cc < m
    row, col = rr[take], cc[take]

    if np.any(~permitted[row, col]):
        raise ValueError('STOP_RACA_FEASIBILITY')

    raca_idx = np.full(n, -1, dtype=int)
    raca_idx[row] = col

    reconstructed = np.full(n, -1, dtype=int)
    reconstructed[row] = slots[col]

    if not np.array_equal(reconstructed, raca):
        raise ValueError('STOP_RACA_SLOT_RECONCILIATION')

    def completion_cost(selection):
        active = np.flatnonzero(selection >= 0)
        return float(
            finish[active, selection[active]].sum()
        )

    standard_cost = completion_cost(standard_idx)
    raca_cost = completion_cost(raca_idx)

    cost_limit = standard_cost + max(
        60.0, 0.05 * abs(standard_cost)
    )

    std_train = int(totals(gain, standard).sum())
    raca_train = int(totals(gain, raca).sum())

    std_test = totals(test, standard)
    raca_test = totals(test, raca)

    baseline = np.asarray(
        loc['new'][(
            'holdout_oct_dec', PROFILE, SOC
        )]['baseline'],
        dtype=int
    )

    std_loss = np.maximum(frozen_test - std_test, 0)
    raca_loss = np.maximum(frozen_test - raca_test, 0)

    std_total = int((baseline + std_test).sum())
    raca_total = int((baseline + raca_test).sum())
    frozen_total = int((baseline + frozen_test).sum())

    if (
        std_train != 6657
        or raca_train != 6655
        or frozen_total != 1591
        or std_total != 1594
        or raca_total != 1593
        or int(std_loss.max()) != 11
        or int(raca_loss.max()) != 0
    ):
        raise ValueError('STOP_STAGE21H_REPLAY')

    difference = raca - standard
    changed = [
        {
            'station': name,
            'standard_site': int(standard[i]),
            'raca_site': int(raca[i]),
            'training_gain_difference': int(
                totals(gain, raca)[i]
                - totals(gain, standard)[i]
            ),
            'holdout_gain_difference': int(
                raca_test[i] - std_test[i]
            )
        }
        for i, name in enumerate(names)
        if difference[i] != 0
    ]

    matched = (
        std_train - raca_train <= 7
        and raca_cost <= cost_limit + 1e-7
    )

    result = {
        'standard_training_gain': std_train,
        'raca_training_gain': raca_train,
        'training_gain_gap': std_train - raca_train,
        'standard_completion_cost_seconds': standard_cost,
        'raca_completion_cost_seconds': raca_cost,
        'maximum_allowed_cost_seconds': cost_limit,
        'raca_within_original_cost_budget':
            bool(raca_cost <= cost_limit + 1e-7),
        'raca_within_original_training_gain_budget':
            bool(std_train - raca_train <= 7),
        'matched_benchmark_eligibility': bool(matched),
        'standard_holdout_total': std_total,
        'raca_holdout_total': raca_total,
        'standard_worst_station_loss':
            int(std_loss.max()),
        'raca_worst_station_loss':
            int(raca_loss.max()),
        'changed_station_site_assignments':
            len(changed),
        'changed_station_slot_assignments':
            int((standard_idx != raca_idx).sum()),
        'station_changes': changed,
        'random_equal_gain_distinct_site_assignments': 8,
        'random_near_gain_distinct_site_assignments': 11,
        'interpretation':
            'Selected diagnostic case; holdout outcomes '
            'previously inspected; comparison is exploratory.'
    }

    print(
        'MATCHED_COMPARATOR_RESULT:',
        json.dumps({
            k: v for k, v in result.items()
            if k != 'station_changes'
        }, ensure_ascii=False),
        flush=True
    )

    for item in changed:
        print(
            'STATION_CHANGE:',
            json.dumps(item, ensure_ascii=False),
            flush=True
        )

    captured.append(result)

def tracer(frame, event, arg):
    if (
        event == 'call'
        and frame.f_code is ns['main'].__code__
    ):
        def line_tracer(f, evt, unused):
            if (
                evt == 'line'
                and f.f_lineno == hook[0]
            ):
                record(f.f_locals)
            return line_tracer
        return line_tracer
    return None

prior_env = os.environ.get('FNCHARGE_16D_MASK_ID')

try:
    os.environ['FNCHARGE_16D_MASK_ID'] = MASK
    sys.settrace(tracer)
    try:
        ns['main']()
    finally:
        sys.settrace(None)
finally:
    if prior_env is None:
        os.environ.pop('FNCHARGE_16D_MASK_ID', None)
    else:
        os.environ['FNCHARGE_16D_MASK_ID'] = prior_env

if len(captured) != 1:
    raise SystemExit('STOP_CAPTURE_COUNT')

if any(digest(Path(p)) != h for p, h in protected.items()):
    raise SystemExit('STOP_PROTECTED_SOURCE_CHANGED')

for rel, value in hash_before.items():
    if sha(R / rel) != value:
        raise SystemExit('STOP_UPSTREAM_HASH_CHANGED')

O.mkdir(parents=True, exist_ok=True)
stamp = datetime.now(timezone.utc).strftime(
    '%Y%m%dT%H%M%S%fZ'
)

output = O / ('stage21v_matched_comparator_' + stamp + '.json')

with output.open('x', encoding='utf-8') as f:
    json.dump({
        'stage': '0.21V',
        'status': 'PASS',
        'case': {
            'mask': MASK,
            'site_loss': LOSS,
            'site_replicate': REP,
            'ports': PORTS,
            'profile': PROFILE,
            'soc': SOC
        },
        'comparison': captured[0],
        'source_files_unchanged': True
    }, f, indent=2, ensure_ascii=False)

print('STATUS: PASS')
print('REPORT:', output.relative_to(R))
print('STAGE21V_DONE')
