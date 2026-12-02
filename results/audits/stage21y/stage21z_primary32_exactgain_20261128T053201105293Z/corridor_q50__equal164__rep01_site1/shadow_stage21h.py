from pathlib import Path
from datetime import datetime, timezone
import csv, hashlib, json, os, re, sys
import numpy as np
from scipy.optimize import linear_sum_assignment

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
O = R / 'results/audits/stage21h'

ENGINE = R / 'src/simulation/stage16d_equal164_singlemask.py'
SCENARIOS = T / 'stage16d_london_equal164_charge_mission_scenarios.csv'
STATIONS = T / 'stage16d_london_equal164_station_outcomes.csv'
READINESS = R / 'results/audits/stage21g/stage21g_optimizer_readiness_20261125T172359328520Z.json'

FILES = [ENGINE, SCENARIOS, STATIONS, READINESS]

def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda: f.read(1048576), b''):
            h.update(b)
    return h.hexdigest()

def rows(p):
    with p.open(newline='', encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))

for p in FILES:
    if not p.is_file():
        raise SystemExit('STOP_MISSING: ' + str(p))

hash_before = {
    str(p.relative_to(R)): sha(p) for p in FILES
}

if json.loads(
    READINESS.read_text(encoding='utf-8')
)['status'] != 'PASS':
    raise SystemExit('STOP_READINESS_NOT_PASS')

MASK = 'corridor_q50__equal164__rep01'
LOSS = 0.9
REP = 1
PORTS = 1
PROFILE = 'scenario_M'
SOC = 0.15

LAMBDAS = (0.0, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0)
MIN_TRAIN_RETENTION = 0.99

def match(r):
    return (
        r['mask_id'] == MASK
        and abs(float(r['site_loss_fraction'])-LOSS) < 1e-9
        and int(r['site_replicate']) == REP
        and int(r['ports_per_site']) == PORTS
        and r['vehicle_profile'] == PROFILE
    )

reference = [r for r in rows(SCENARIOS) if match(r)]
stations = {
    r['station_name']: r
    for r in rows(STATIONS) if match(r)
}

if len(reference) != 1 or len(stations) != 101:
    raise SystemExit('STOP_TARGET_IDENTITY')

reference = reference[0]

if (
    abs(float(reference['starting_soc'])-SOC) > 1e-9
    or reference['measured_source'] != 'EPFL'
    or reference['reserve_policy'] != 'physical_nonnegative'
    or sum(int(v['frozen_feasible']) for v in stations.values())
       != int(reference['frozen_charging_feasible'])
    or sum(int(v['refitted_feasible']) for v in stations.values())
       != int(reference['refitted_charging_feasible'])
):
    raise SystemExit('STOP_TARGET_REFERENCE_VALUES')

# Construct an in-memory shadow of the original engine.
src = ENGINE.read_text(encoding='utf-8')

def insert_after_line(pattern, following, label):
    global src
    matches = list(re.finditer(pattern, src, flags=re.M))
    if len(matches) != 1:
        raise SystemExit(
            'STOP_ENGINE_ANCHOR_' + label + ': '
            + str(len(matches))
        )

    m = matches[0]
    indent = m.group('indent')

    if label not in ('SITE', 'PORT', 'PROFILE'):
        raise ValueError('UNKNOWN_INSERTION_LABEL')

    if label == 'PROFILE':
        # source = 'EPFL' is an ordinary assignment.
        # The following if must have the same indentation.
        first_indent, second_indent = '', '    '
    else:
        # The SITE and PORT anchors are for-loop headers.
        first_indent, second_indent = '    ', '        '

    inserted = '\n' + '\n'.join(
        indent + (
            first_indent if i == 0 else second_indent
        ) + line
        for i, line in enumerate(following)
    )
    src = src[:m.end()] + inserted + src[m.end():]

insert_after_line(
    r'^(?P<indent>[ \t]*)for loss, rep, seed, keep in mask_items:[ \t]*$',
    [
        'if (mid, round(float(loss), 8), int(rep)) != _SITE_TARGET:',
        'continue'
    ],
    'SITE'
)

insert_after_line(
    r'^(?P<indent>[ \t]*)for ports in \(1, 2\):[ \t]*$',
    [
        'if int(ports) != _TARGET_PORTS:',
        'continue'
    ],
    'PORT'
)

insert_after_line(
    r"^(?P<indent>[ \t]*)source = 'EPFL'[ \t]*$",
    [
        'if (pname, round(float(soc), 8)) != _TARGET_PROFILE_SOC:',
        'continue'
    ],
    'PROFILE'
)

def replace_unique(old, new, label):
    global src
    count = src.count(old)
    if count != 1:
        raise SystemExit(
            'STOP_ENGINE_ANCHOR_' + label + ': '
            + str(count)
        )
    src = src.replace(old, new, 1)

replace_unique(
    '    if len(pilot) != 32 or len(by_station) != 3232:\n',
    '    if len(pilot) != 1 or len(by_station) != 101:\n',
    'COUNT'
)

replace_unique(
    "    dest = T / 'stage16d_equal164_charging_checkpoints'\n",
    '    dest = _PILOT_CHECKPOINT_DIR\n',
    'DEST'
)

replace_unique(
    "    report['mask_engine_sha256'] = sha(Path(__file__))\n",
    "    report['mask_engine_sha256'] = _SHADOW_SOURCE_HASH\n"
    "    report['scientific_engine_shadow'] = True\n",
    'SHA'
)

write_sites = [
    x.strip()
    for x in src.splitlines()
    if (
        'write(' in x
        or '.write_text(' in x
        or '.mkdir(' in x
    )
]

allowed = (
    'def write(',
    'write(p, pilot)',
    'write(s, by_station)',
    'q.write_text(',
    'dest.mkdir('
)

if any(
    not any(a in x for a in allowed)
    for x in write_sites
):
    raise SystemExit(
        'STOP_UNEXPECTED_ENGINE_WRITE: ' + repr(write_sites)
    )

hook = [
    i for i, line in enumerate(src.splitlines(), 1)
    if line.strip() == 'ob = original['
]

if len(hook) != 1:
    raise SystemExit('STOP_CAPTURE_POINT')

O.mkdir(parents=True, exist_ok=True)

stamp = datetime.now(timezone.utc).strftime(
    '%Y%m%dT%H%M%S%fZ'
)

checkpoints = O / (
    'stage21h_pilot_checkpoints_' + stamp
)
checkpoints.mkdir(exist_ok=False)

source_hash = hashlib.sha256(
    src.encode('utf-8')
).hexdigest()

sys.dont_write_bytecode = True
sys.path.insert(
    0, str(R / 'src/simulation')
)

ns = {
    '__name__': 'stage21h_shadow_engine',
    '__file__': str(ENGINE),
    '_SITE_TARGET': (MASK, LOSS, REP),
    '_TARGET_PORTS': PORTS,
    '_TARGET_PROFILE_SOC': (PROFILE, SOC),
    '_PILOT_CHECKPOINT_DIR': checkpoints,
    '_SHADOW_SOURCE_HASH': source_hash
}

exec(
    compile(src, str(ENGINE), 'exec'),
    ns
)

captures = []

def reassignment(
    valid, finish, slots, gain,
    frozen_train, lam
):
    n, m = valid.shape

    if m == 0:
        return np.full(n, -1, dtype=int)

    if slots.shape != (m,) or gain.shape[0] != n:
        raise ValueError('INVALID_SLOT_MATRICES')

    slot_gain = gain[:, slots]
    eligible = valid & (slot_gain > 0)

    # Equivalent to a frozen-loss penalty with
    # a constant station-specific term removed.
    bonus = np.minimum(
        slot_gain,
        frozen_train[:, None]
    )

    objective = np.where(
        eligible,
        -10000.0 * (
            slot_gain.astype(float)
            + lam * bonus
        ) + finish,
        1e12
    )

    rr, cc = linear_sum_assignment(
        np.hstack((
            objective,
            np.zeros((n, n))
        ))
    )

    chosen = cc < m
    row, col = rr[chosen], cc[chosen]

    if np.any(~eligible[row, col]):
        raise ValueError('INVALID_RACA_ASSIGNMENT')

    ans = np.full(n, -1, dtype=int)
    ans[row] = slots[col]
    return ans

def record(loc):
    key = (
        loc['mid'],
        round(float(loc['loss']), 8),
        int(loc['rep']),
        int(loc['ports']),
        loc['pname'],
        round(float(loc['soc']), 8)
    )

    expected = (
        MASK, LOSS, REP, PORTS, PROFILE, SOC
    )

    if key != expected:
        raise ValueError(
            'UNEXPECTED_CAPTURE: ' + str(key)
        )

    if captures:
        return

    names = list(loc['names'])
    n = len(names)

    if n != 101 or len(set(names)) != 101:
        raise ValueError('STATION_LIST')

    oldsel = np.asarray(
        loc['old_sel'], dtype=int
    )
    oldslot = np.asarray(
        loc['slot_sel'], dtype=int
    )
    refsel = np.asarray(
        loc['ref_sel'], dtype=int
    )

    newtrain = np.asarray(loc['new_train'])
    newtest = np.asarray(loc['new_test'])
    valid = np.asarray(loc['valid'])
    finish = np.asarray(loc['finish'])
    slots = np.asarray(
        loc['slots'], dtype=int
    )

    if (
        newtrain.shape != newtest.shape
        or newtrain.shape[0] != n
        or valid.shape != finish.shape
        or valid.shape[1] != len(slots)
    ):
        raise ValueError('MODEL_MATRIX_SHAPES')

    def aggregate(matrix, selection):
        return np.asarray(
            ns['totals'](matrix, selection),
            dtype=int
        )

    frozen_train = aggregate(newtrain, oldsel)
    frozen_test = aggregate(newtest, oldsel)

    for i, slot in enumerate(oldslot):
        if slot >= 0 and not bool(valid[i, slot]):
            frozen_train[i] = 0
            frozen_test[i] = 0

    original_train = aggregate(
        newtrain, refsel
    )
    original_test = aggregate(
        newtest, refsel
    )

    holdout_baseline = np.asarray(
        loc['new'][(
            'holdout_oct_dec',
            PROFILE,
            SOC
        )]['baseline'],
        dtype=int
    )

    for i, name in enumerate(names):
        h = stations[name]

        if (
            int(h['frozen_feasible'])
            != int(holdout_baseline[i] + frozen_test[i])
            or int(h['refitted_feasible'])
            != int(holdout_baseline[i] + original_test[i])
        ):
            raise ValueError(
                'HISTORICAL_STATION_MISMATCH: ' + name
            )

    historical_frozen = int(
        (holdout_baseline + frozen_test).sum()
    )
    historical_refit = int(
        (holdout_baseline + original_test).sum()
    )

    if (
        historical_frozen
        != int(reference['frozen_charging_feasible'])
        or historical_refit
        != int(reference['refitted_charging_feasible'])
    ):
        raise ValueError(
            'HISTORICAL_SCENARIO_MISMATCH'
        )

    # Training-only policy selection.
    train_records = []
    reopt_train_gain = int(original_train.sum())

    for lam in LAMBDAS:
        selection = reassignment(
            valid, finish, slots, newtrain,
            frozen_train, lam
        )

        gain = aggregate(
            newtrain, selection
        )

        losses = np.maximum(
            0, frozen_train - gain
        )

        if lam == 0 and not np.array_equal(
            selection, refsel
        ):
            raise ValueError(
                'LAMBDA_ZERO_BASELINE_MISMATCH'
            )

        train_records.append({
            'lambda': lam,
            'selection': selection,
            'train_gain': int(gain.sum()),
            'train_worst_station_loss':
                int(losses.max()),
            'train_stations_loss_ge5':
                int((losses >= 5).sum()),
            'train_gross_station_loss':
                int(losses.sum()),
            'train_assigned_stations':
                int((selection >= 0).sum())
        })

    eligible = [
        x for x in train_records
        if x['train_gain']
        >= MIN_TRAIN_RETENTION * reopt_train_gain
    ]

    if not eligible:
        raise ValueError(
            'NO_TRAIN_FEASIBLE_POLICY'
        )

    selected = min(
        eligible,
        key=lambda x: (
            x['train_worst_station_loss'],
            x['train_stations_loss_ge5'],
            x['train_gross_station_loss'],
            -x['train_gain'],
            x['lambda']
        )
    )

    # Holdout evaluation follows the completed selection.
    result = []
    new_cross_index = names.index('New Cross')

    for x in train_records:
        selection = x['selection']
        holdout_gain = aggregate(
            newtest, selection
        )

        losses = np.maximum(
            0,
            frozen_test - holdout_gain
        )

        gains = np.maximum(
            0,
            holdout_gain - frozen_test
        )

        row = {
            **{
                k: v for k, v in x.items()
                if k != 'selection'
            },
            'train_only_selected':
                x['lambda'] == selected['lambda'],
            'holdout_total_feasible':
                int(
                    holdout_baseline.sum()
                    + holdout_gain.sum()
                ),
            'holdout_net_vs_frozen':
                int(
                    holdout_gain.sum()
                    - frozen_test.sum()
                ),
            'holdout_net_vs_refit':
                int(
                    holdout_gain.sum()
                    - original_test.sum()
                ),
            'holdout_worst_station_loss':
                int(losses.max()),
            'holdout_stations_loss_ge5':
                int((losses >= 5).sum()),
            'holdout_gross_station_losses':
                int(losses.sum()),
            'holdout_gross_station_gains':
                int(gains.sum()),
            'new_cross_frozen_feasible':
                int(
                    holdout_baseline[new_cross_index]
                    + frozen_test[new_cross_index]
                ),
            'new_cross_policy_feasible':
                int(
                    holdout_baseline[new_cross_index]
                    + holdout_gain[new_cross_index]
                ),
            'new_cross_net_vs_frozen':
                int(
                    holdout_gain[new_cross_index]
                    - frozen_test[new_cross_index]
                )
        }

        result.append(row)

    captures.append({
        'selected_lambda': selected['lambda'],
        'base_reoptimized_train_gain':
            reopt_train_gain,
        'train_retention_fraction':
            MIN_TRAIN_RETENTION,
        'frozen_holdout': historical_frozen,
        'original_refitted_holdout':
            historical_refit,
        'lambda_sensitivity': result
    })

    print(
        'BASELINE_REPLAY_PASS:',
        'FROZEN=', historical_frozen,
        'REFITTED=', historical_refit,
        flush=True
    )

    print(
        'TRAIN_ONLY_SELECTED_LAMBDA:',
        selected['lambda'],
        flush=True
    )

    for row in result:
        print(
            'LAMBDA_RESULT:',
            json.dumps(
                row, ensure_ascii=False
            ),
            flush=True
        )

def tracer(frame, event, arg):
    if (
        event == 'call'
        and frame.f_code is ns['main'].__code__
    ):
        def line_tracer(f, evt, arg):
            if (
                evt == 'line'
                and f.f_lineno == hook[0]
            ):
                record(f.f_locals)
            return line_tracer

        return line_tracer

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
    raise SystemExit(
        'STOP_NO_UNIQUE_PILOT_CAPTURE'
    )

if any(
    sha(R / rel) != value
    for rel, value in hash_before.items()
):
    raise SystemExit(
        'STOP_SOURCE_HASH_CHANGED'
    )

report = {
    'stage': '0.21H',
    'status':
        'TRAIN_ONLY_SELECTION_AND_HOLDOUT_REPLAY_PASS',
    'selection_basis':
        'January-September 2025 training only',
    'holdout_period':
        'October-December 2025',
    'pilot_case': {
        'mask_id': MASK,
        'site_loss': LOSS,
        'site_replicate': REP,
        'ports_per_site': PORTS,
        'vehicle_profile': PROFILE,
        'starting_soc': SOC
    },
    'lambda_grid_predeclared': LAMBDAS,
    'optimization_objective':
        'maximize training gain minus lambda times '
        'station losses relative to frozen training gain',
    'train_selection_rule':
        'retain at least 99% of reoptimized training '
        'gain; minimize worst training station loss, '
        'severe station count and total station losses',
    'input_sha256': hash_before,
    'shadow_source_sha256': source_hash,
    'original_sources_modified': False,
    'pilot_is_diagnostic': True,
    'results': captures[0]
}

output = O / (
    'stage21h_raca_train_only_pilot_'
    + stamp + '.json'
)

with output.open(
    'x', encoding='utf-8'
) as f:
    json.dump(
        report, f,
        indent=2,
        ensure_ascii=False
    )

print('\n[FINAL]')
print(
    'STATUS:',
    'TRAIN_ONLY_SELECTION_AND_HOLDOUT_REPLAY_PASS'
)
print(
    'REPORT:',
    output.relative_to(R)
)
print('HISTORICAL_INPUTS_UNCHANGED: True')
print('STAGE21H_DONE')
