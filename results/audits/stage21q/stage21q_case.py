from pathlib import Path
from collections import Counter
from datetime import datetime, timezone
import ast
import csv
import hashlib
import inspect
import json
import math
import os
import sys
import textwrap
import numpy as np

R = Path('/home/msoylu/alper/FromNCharge')
P = R / 'results/audits/stage21h/stage21h_raca_pilot.py'
L = R / (
    'results/audits/stage21l/'
    'stage21l_temporal_split_audit_'
    '20261125T173649717280Z.json'
)
M = R / (
    'results/audits/stage21m/'
    'stage21m_temporal_threshold_reconciliation_'
    '20261125T173948123114Z.json'
)
O21N = R / 'results/audits/stage21q'

for p in (P, L, M):
    if not p.is_file():
        raise SystemExit('STOP_MISSING: ' + str(p))

# Reuse the verified Stage21H shadow-engine setup.
ptext = P.read_text(encoding='utf-8')

# Stage21P: parameterize the diagnostic case while
# retaining source, profile, SOC and solver checks.
case_mask = os.environ.get('STAGE21Q_MASK')

if not case_mask:
    raise SystemExit('STOP_MASK_NOT_SET')

original_mask = "MASK = 'corridor_q75__equal164__rep00'"
replacement_mask = 'MASK = ' + repr(case_mask)

if ptext.count(original_mask) != 1:
    raise SystemExit('STOP_SHADOW_MASK_ANCHOR')

ptext = ptext.replace(
    original_mask, replacement_mask, 1
)


case_rep = os.environ.get('STAGE21Q_REP')

if case_rep not in ('2', '3'):
    raise SystemExit('STOP_REPLICATE_NOT_SUPPORTED')

rep_anchor = '\nREP = 1\n'

if ptext.count(rep_anchor) != 1:
    raise SystemExit('STOP_REPLICATE_SOURCE_ANCHOR')

ptext = ptext.replace(
    rep_anchor,
    '\nREP = ' + case_rep + '\n',
    1
)

specific_expectations = (
    "    or int(reference['refitted_charging_feasible'])\n"
    "       - int(reference['frozen_charging_feasible']) != 3\n"
    "    or int(stations['New Cross']['frozen_feasible']) != 11\n"
    "    or int(stations['New Cross']['refitted_feasible']) != 0\n"
)

if ptext.count(specific_expectations) != 1:
    raise SystemExit('STOP_CASE_SPECIFIC_GUARD_ANCHOR')

ptext = ptext.replace(
    specific_expectations, '', 1
)

cut = '\ndef record(loc):\n'

if ptext.count(cut) != 1:
    raise SystemExit('STOP_STAGE21H_SOURCE_LAYOUT')

prefix = ptext.split(cut, 1)[0]
old_dir = "O = R / 'results/audits/stage21h'"

if prefix.count(old_dir) != 1:
    raise SystemExit('STOP_STAGE21H_OUTPUT_LAYOUT')

prefix = prefix.replace(
    old_dir,
    "O = R / 'results/audits/stage21q'",
    1
)

compile(prefix, str(P), 'exec')
exec(compile(prefix, str(P), 'exec'), globals())

if not all(
    k in globals()
    for k in (
        'ns', 'hook', 'reference',
        'stations', 'reassignment'
    )
):
    raise SystemExit('STOP_SHADOW_SETUP')

lreport = json.loads(L.read_text(encoding='utf-8'))
mreport = json.loads(M.read_text(encoding='utf-8'))

if (
    lreport.get('status') != 'PASS'
    or mreport.get('status') != 'PASS'
):
    raise SystemExit('STOP_UPSTREAM_STATUS')

manifest_path = R / lreport['manifest']

if not manifest_path.is_file():
    raise SystemExit('STOP_MANIFEST_MISSING')

if sha(manifest_path) != lreport['manifest_sha256']:
    raise SystemExit('STOP_MANIFEST_HASH')

with manifest_path.open(
    newline='', encoding='utf-8-sig'
) as f:
    manifest_rows = list(csv.DictReader(f))

if len(manifest_rows) != 16480:
    raise SystemExit('STOP_MANIFEST_SIZE')

phase_by_pair = {}

for r in manifest_rows:
    key = (r['station_name'], r['incident_number'])

    if key in phase_by_pair:
        raise SystemExit('STOP_DUPLICATE_MANIFEST_KEY')

    phase_by_pair[key] = r['temporal_phase']

phases = (
    'train_jan_jun',
    'validation_jul_sep',
    'assessment_oct_dec'
)

expected = {
    'train_jan_jun': 8487,
    'validation_jul_sep': 4897,
    'assessment_oct_dec': 3096
}

if Counter(phase_by_pair.values()) != Counter(expected):
    raise SystemExit('STOP_PHASE_COUNTS')

# Clone only the original cohort-denominator guard in memory.
original_disrupted = ns['disrupted_thresholds']

function_source = textwrap.dedent(
    inspect.getsource(original_disrupted)
)
function_ast = ast.parse(function_source)

if (
    len(function_ast.body) != 1
    or not isinstance(
        function_ast.body[0], ast.FunctionDef
    )
):
    raise SystemExit('STOP_DISRUPTED_FUNCTION_LAYOUT')

changed = 0

for node in ast.walk(function_ast):
    if isinstance(node, ast.Assign) and any(
        isinstance(t, ast.Name) and t.id == 'expected'
        for t in node.targets
    ):
        if not isinstance(node.value, ast.IfExp):
            raise SystemExit('STOP_EXPECTED_GUARD_NOT_IFEXP')

        literals = {
            x.value for x in ast.walk(node.value)
            if isinstance(x, ast.Constant)
            and type(x.value) is int
        }

        if literals != {13384, 3096}:
            raise SystemExit('STOP_EXPECTED_GUARD_VALUES')

        node.value = ast.Subscript(
            value=ast.Name(
                id='_stage21n_expected',
                ctx=ast.Load()
            ),
            slice=ast.Name(
                id='split',
                ctx=ast.Load()
            ),
            ctx=ast.Load()
        )
        changed += 1

if changed != 1:
    raise SystemExit('STOP_EXPECTED_GUARD_COUNT')

function_ast = ast.fix_missing_locations(
    function_ast
)

captures = []

def phase_source(loc, phase, names):
    source_tasks = loc['tasks']
    source_ids = loc['ids']
    tasks, ids = {}, {}

    for name in names:
        ta = source_tasks[name]
        idrows = source_ids[name]

        if len(ta) != len(idrows):
            raise ValueError('MISALIGNED_SOURCE_TASKS')

        new_tasks, new_ids = [], []

        for task, (incident, split) in zip(ta, idrows):
            if split != task[0]:
                raise ValueError('TASK_SPLIT_INCONSISTENT')

            key = (name, incident)

            if key not in phase_by_pair:
                raise ValueError('MANIFEST_PAIR_MISSING')

            target_split = (
                'train'
                if phase_by_pair[key] == phase
                else 'holdout'
            )

            new_tasks.append(
                (target_split, *task[1:])
            )
            new_ids.append(
                (incident, target_split)
            )

        tasks[name] = new_tasks
        ids[name] = new_ids

    n = sum(
        x[0] == 'train'
        for values in tasks.values()
        for x in values
    )

    if n != expected[phase]:
        raise ValueError('PHASE_SPLIT_COUNT_MISMATCH')

    return tasks, ids

def disrupted_for_phase(
    loc, phase, names, tasks, ids
):
    env = dict(original_disrupted.__globals__)
    count = expected[phase]

    env['_stage21n_expected'] = {
        'train': count,
        'holdout': 16480 - count
    }

    exec(
        compile(
            function_ast,
            str(inspect.getsourcefile(
                original_disrupted
            )),
            'exec'
        ),
        env,
        env
    )

    return env['disrupted_thresholds'](
        names, tasks, ids,
        loc['alt'], loc['profiles']
    )

def assert_equal_arrays(first, second, label):
    if not np.array_equal(
        np.asarray(first), np.asarray(second)
    ):
        raise ValueError(
            'STOP_ARRAY_RECONCILIATION: ' + label
        )

def record(loc):
    if captures:
        return

    key = (
        loc['mid'],
        round(float(loc['loss']), 8),
        int(loc['rep']),
        int(loc['ports']),
        loc['pname'],
        round(float(loc['soc']), 8)
    )

    if key != (
        MASK, LOSS, REP, PORTS, PROFILE, SOC
    ):
        raise ValueError(
            'UNEXPECTED_CASE: ' + repr(key)
        )

    names = list(loc['names'])

    if len(names) != 101 or len(set(names)) != 101:
        raise ValueError('STATION_COUNT')

    phase_data = {}

    print(
        '[LIVE] Computing three temporal cohorts',
        flush=True
    )

    for phase in phases:
        tasks, ids = phase_source(
            loc, phase, names
        )

        old = ns['build_thresholds'](
            loc['a'], names, tasks, loc['profiles']
        )

        new = disrupted_for_phase(
            loc, phase, names, tasks, ids
        )

        old_cohort = old[
            ('train_jan_sep', PROFILE, SOC)
        ]
        new_cohort = new[
            ('train_jan_sep', PROFILE, SOC)
        ]

        if (
            old_cohort['total_tasks'] != expected[phase]
            or new_cohort['total_tasks'] != expected[phase]
        ):
            raise ValueError(
                'COHORT_TOTAL_MISMATCH'
            )

        phase_data[phase] = {
            'old': old_cohort,
            'new': new_cohort
        }

        print(
            'PHASE:', phase,
            'PAIR_COUNT:', expected[phase],
            flush=True
        )

    # Reproduce both original time cohorts exactly.
    for graph in ('old', 'new'):
        originals = (
            loc['original']
            if graph == 'old'
            else loc['new']
        )

        jan = phase_data[phases[0]][graph]
        jul = phase_data[phases[1]][graph]
        octo = phase_data[phases[2]][graph]

        whole_train = originals[
            ('train_jan_sep', PROFILE, SOC)
        ]
        whole_holdout = originals[
            ('holdout_oct_dec', PROFILE, SOC)
        ]

        for i in range(101):
            joined = np.sort(
                np.concatenate((
                    jan['thresholds'][i],
                    jul['thresholds'][i]
                ))
            )

            assert_equal_arrays(
                joined,
                whole_train['thresholds'][i],
                graph + '_TRAIN_THRESHOLD'
            )

            assert_equal_arrays(
                octo['thresholds'][i],
                whole_holdout['thresholds'][i],
                graph + '_HOLDOUT_THRESHOLD'
            )

            if (
                int(jan['baseline'][i])
                + int(jul['baseline'][i])
                != int(whole_train['baseline'][i])
            ):
                raise ValueError(
                    'BASELINE_TRAIN_MISMATCH'
                )

            if (
                int(octo['baseline'][i])
                != int(whole_holdout['baseline'][i])
            ):
                raise ValueError(
                    'BASELINE_HOLDOUT_MISMATCH'
                )

    print(
        'THREE_PHASE_THRESHOLD_RECONCILIATION: EXACT',
        flush=True
    )

    valid = np.asarray(loc['valid'])
    finish = np.asarray(loc['finish'])
    slots = np.asarray(loc['slots'])

    old_valid = np.asarray(loc['old_valid'])
    old_finish = np.asarray(loc['old_finish'])
    old_slots = np.asarray(loc['old_slots'])

    out0, back0, out1, back1 = (
        loc[k]
        for k in (
            'out0', 'back0', 'out1', 'back1'
        )
    )

    source = loc['source']
    soc = float(loc['soc'])
    policy = loc['policy']
    profile = loc['profiles'][PROFILE]
    measured = loc['medians'][source]

    def gain(data, outbound, returning):
        return ns['gains_by_site'](
            data, profile, soc, measured,
            outbound, returning, policy
        )

    def total(matrix, choice):
        return np.asarray(
            ns['totals'](matrix, choice),
            dtype=int
        )

    old_train = gain(
        phase_data['train_jan_jun']['old'],
        out0, back0
    )
    new_train = gain(
        phase_data['train_jan_jun']['new'],
        out1, back1
    )
    new_valid = gain(
        phase_data['validation_jul_sep']['new'],
        out1, back1
    )

    old_sel, old_slot = ns['exact'](
        old_valid, old_finish,
        old_slots, old_train
    )

    ref_sel, _ = ns['exact'](
        valid, finish, slots, new_train
    )

    frozen_train = total(new_train, old_sel)
    frozen_valid = total(new_valid, old_sel)

    for i, slot in enumerate(old_slot):
        if (
            slot >= 0
            and not bool(valid[i, slot])
        ):
            frozen_train[i] = 0
            frozen_valid[i] = 0

    lam_rows = []

    for lam in LAMBDAS:
        sel = reassignment(
            valid, finish, slots,
            new_train, frozen_train, lam
        )

        if lam == 0.0 and not np.array_equal(
            sel, ref_sel
        ):
            raise ValueError(
                'LAMBDA_ZERO_SOLVER_MISMATCH'
            )

        t = total(new_train, sel)
        v = total(new_valid, sel)

        tl = np.maximum(
            0, frozen_train - t
        )
        vl = np.maximum(
            0, frozen_valid - v
        )

        lam_rows.append({
            'lambda': float(lam),
            'train_gain': int(t.sum()),
            'train_worst_station_loss':
                int(tl.max()),
            'validation_gain': int(v.sum()),
            'validation_worst_station_loss':
                int(vl.max()),
            'validation_gross_station_loss':
                int(vl.sum()),
            'validation_stations_loss_ge5':
                int((vl >= 5).sum()),
            'choice': sel
        })

    max_train = max(
        r['train_gain'] for r in lam_rows
    )
    max_valid = max(
        r['validation_gain'] for r in lam_rows
    )

    # Fixed tolerance: 0.5% of best incremental gain.
    train_tolerance = max(
        1, math.floor(0.005 * max_train)
    )
    valid_tolerance = max(
        1, math.floor(0.005 * max_valid)
    )

    eligible = [
        r for r in lam_rows
        if (
            r['train_gain']
            >= max_train - train_tolerance
            and r['validation_gain']
            >= max_valid - valid_tolerance
        )
    ]

    if not eligible:
        raise ValueError(
            'NO_VALIDATED_CANDIDATE'
        )

    chosen = min(
        eligible,
        key=lambda r: (
            r['validation_worst_station_loss'],
            r['validation_stations_loss_ge5'],
            r['validation_gross_station_loss'],
            -r['validation_gain'],
            r['lambda']
        )
    )

    print(
        'VALIDATION_SELECTED_LAMBDA:',
        chosen['lambda'],
        flush=True
    )

    for r in lam_rows:
        print(
            'TRAIN_VALIDATION_CANDIDATE:',
            json.dumps({
                k: v for k, v in r.items()
                if k != 'choice'
            }),
            flush=True
        )

    # Holdout is assessed after selecting the policy.
    holdout_new = gain(
        phase_data['assessment_oct_dec']['new'],
        out1, back1
    )

    frozen_h = total(
        holdout_new, old_sel
    )

    for i, slot in enumerate(old_slot):
        if (
            slot >= 0
            and not bool(valid[i, slot])
        ):
            frozen_h[i] = 0

    base = np.asarray(
        phase_data[
            'assessment_oct_dec'
        ]['new']['baseline'],
        dtype=int
    )

    holdouts = {}

    for name, sel in (
        ('frozen', old_sel),
        ('refit_jan_jun', ref_sel),
        ('raca_validation_selected',
         chosen['choice'])
    ):
        hv = (
            frozen_h
            if name == 'frozen'
            else total(holdout_new, sel)
        )

        local_loss = np.maximum(
            0, frozen_h - hv
        )

        holdouts[name] = {
            'total_feasible':
                int((base + hv).sum()),
            'net_vs_frozen':
                int(hv.sum() - frozen_h.sum()),
            'worst_station_net_loss':
                int(local_loss.max()),
            'gross_station_net_loss':
                int(local_loss.sum()),
            'stations_loss_ge5':
                int((local_loss >= 5).sum()),
            'new_cross_feasible':
                int(
                    (base + hv)[
                        names.index('New Cross')
                    ]
                )
        }


    # Diagnostic only: assessment outcomes must not
    # influence validation-based lambda selection.
    lambda_assessment = []

    for candidate in lam_rows:
        candidate_gain = total(
            holdout_new,
            candidate['choice']
        )

        local_delta = (
            candidate_gain - frozen_h
        )

        losses = np.maximum(
            0, -local_delta
        )

        new_cross_idx = names.index(
            'New Cross'
        )

        lambda_assessment.append({
            'lambda': candidate['lambda'],
            'validation_gain':
                candidate['validation_gain'],
            'validation_worst_station_loss':
                candidate[
                    'validation_worst_station_loss'
                ],
            'holdout_total_feasible':
                int((base + candidate_gain).sum()),
            'holdout_net_vs_frozen':
                int(local_delta.sum()),
            'holdout_worst_station_loss':
                int(losses.max()),
            'holdout_gross_station_loss':
                int(losses.sum()),
            'holdout_stations_loss_ge5':
                int((losses >= 5).sum()),
            'new_cross_feasible':
                int(
                    (base + candidate_gain)[
                        new_cross_idx
                    ]
                ),
            'selected_by_original_rule':
                candidate['lambda']
                == chosen['lambda']
        })

    print(
        'ALL_LAMBDA_EXPLORATORY_ASSESSMENT:',
        json.dumps(
            lambda_assessment,
            ensure_ascii=False
        ),
        flush=True
    )

    print(
        'EXPLORATORY_HOLDOUT:',
        json.dumps(
            holdouts, ensure_ascii=False
        ),
        flush=True
    )

    captures.append({
        'selection_rule':
            'Retain >=99.5% of best training and '
            'validation incremental gain; minimize '
            'validation worst station loss, severe '
            'station count and gross local loss.',
        'selected_lambda': chosen['lambda'],
        'candidates': [
            {
                k: v for k, v in r.items()
                if k != 'choice'
            }
            for r in lam_rows
        ],
        'training_tolerance_pairs':
            train_tolerance,
        'validation_tolerance_pairs':
            valid_tolerance,
        'holdout_status':
            'Exploratory; previously inspected',
        'assessment': holdouts,
        'all_lambda_assessment_exploratory': lambda_assessment
    })

def tracer(frame, event, arg):
    if (
        event == 'call'
        and frame.f_code is ns['main'].__code__
    ):
        def trace_line(f, ev, args):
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
            'FNCHARGE_16D_MASK_ID', None
        )
    else:
        os.environ[
            'FNCHARGE_16D_MASK_ID'
        ] = old_env

if len(captures) != 1:
    raise SystemExit('STOP_CAPTURE_COUNT')

for path, value in hash_before.items():
    if sha(R / path) != value:
        raise SystemExit(
            'STOP_ORIGINAL_SOURCE_MODIFIED: '
            + path
        )

if (
    sha(manifest_path)
    != lreport['manifest_sha256']
):
    raise SystemExit('STOP_MANIFEST_CHANGED')

O21N.mkdir(
    parents=True,
    exist_ok=True
)

stamp = datetime.now(
    timezone.utc
).strftime('%Y%m%dT%H%M%S%fZ')

output = O21N / (
    'stage21q_raca_' + MASK + '_rep' + str(REP) + '_'
    + stamp + '.json'
)

report = {
    'stage': '0.21Q',
    'status': 'PASS',
    'phase_counts': expected,
    'model_state':
        'Unchanged original road and energy model',
    'pilot_case': {
        'mask': MASK,
        'site_loss': LOSS,
        'site_replicate': REP,
        'ports': PORTS,
        'profile': PROFILE,
        'soc': SOC
    },
    'input_hashes': hash_before,
    'phase_manifest_hash':
        lreport['manifest_sha256'],
    'selection_not_based_on_assessment': True,
    'original_sources_modified': False,
    'results': captures[0]
}

with output.open(
    'x', encoding='utf-8'
) as f:
    json.dump(
        report,
        f,
        ensure_ascii=False,
        indent=2
    )

print('\nSTATUS: PASS')
print('ORIGINAL_SOURCES_MODIFIED: NO')
print('REPORT:', output.relative_to(R))
print('STAGE21Q_CASE_DONE')
