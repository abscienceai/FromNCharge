from pathlib import Path
from collections import defaultdict
from datetime import datetime, timezone
import ast
import csv
import hashlib
import json
import os
import sys

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'
O = ROOT / 'results/audits/stage20d'
ENGINE = ROOT / 'src/simulation/stage16d_equal164_singlemask.py'
HELPER = ROOT / 'src/simulation/stage15e_joint_dispatch_charge.py'
SCEN = T / 'stage16d_london_equal164_charge_mission_scenarios.csv'
MANIFEST = T / 'stage16cc_london_holdout_identity_manifest.csv'

def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda: f.read(1048576), b''):
            h.update(b)
    return h.hexdigest()

def read(p):
    with p.open(newline='', encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))

def num(v):
    return round(float(v), 8)

inputs = [ENGINE, HELPER, SCEN, MANIFEST]

if not all(p.is_file() for p in inputs):
    raise SystemExit('STOP: Required inputs missing')

input_hashes = {
    str(p.relative_to(ROOT)): sha(p)
    for p in inputs
}

rows = read(SCEN)
group_fields = (
    'road_variant', 'site_loss_fraction',
    'site_replicate', 'ports_per_site',
    'vehicle_profile', 'starting_soc',
    'measured_source', 'reserve_policy'
)

selection_path = O / 'stage20d13_comparator_selection_20261123T172629913671Z.json'
selection = json.loads(selection_path.read_text(encoding='utf-8'))

if selection.get('status') != 'SELECTION_ONLY_PASS':
    raise SystemExit('STOP: Comparator selection status')

comparators = selection['selected']

if (
    len(comparators) != 2
    or {c['sign'] for c in comparators} != {'POSITIVE', 'ZERO'}
):
    raise SystemExit('STOP: Expected positive and zero comparators')

def is_comparator(row, c):
    return (
        row['mask_id'] == c['mask_id']
        and row['road_variant'] == c['road_variant']
        and num(row['site_loss_fraction']) == num(c['site_loss_fraction'])
        and int(row['site_replicate']) == int(c['site_replicate'])
        and int(row['ports_per_site']) == int(c['ports_per_site'])
        and row['vehicle_profile'] == c['vehicle_profile']
        and num(row['starting_soc']) == num(c['starting_soc'])
        and int(row['frozen_charging_feasible']) == int(c['frozen_feasible'])
        and int(row['refitted_charging_feasible']) == int(c['refitted_feasible'])
        and row['measured_source'] == 'EPFL'
        and row['reserve_policy'] == 'physical_nonnegative'
    )

targets = []

for comparator in comparators:
    found = [
        r for r in rows
        if is_comparator(r, comparator)
    ]

    if len(found) != 1:
        raise SystemExit(
            'STOP: Comparator not unique: ' + repr(comparator)
        )

    targets.append(found[0])

def identity(row):
    return (
        row['mask_id'],
        num(row['site_loss_fraction']),
        int(row['site_replicate']),
        int(row['ports_per_site']),
        row['vehicle_profile'],
        num(row['starting_soc'])
    )

target_map = {identity(r): r for r in targets}

if len(target_map) != 2:
    raise SystemExit('STOP: Target identities not unique')

if any(
    r['measured_source'] != 'EPFL'
    or r['reserve_policy'] != 'physical_nonnegative'
    for r in targets
):
    raise SystemExit('STOP: Model settings changed')

site_targets = {
    k[:3] for k in target_map
}
port_targets = {
    k[:4] for k in target_map
}
profile_targets = set(target_map)

by_mask = defaultdict(list)

for k in target_map:
    by_mask[k[0]].append(k)

historical = [
    T / 'stage16d_london_equal164_station_outcomes.csv'
]

for mid in sorted(by_mask):
    for ending in (
        '_audit.json',
        '_scenarios.csv',
        '_stations.csv'
    ):
        historical.append(
            T / 'stage16d_equal164_charging_checkpoints'
            / (mid + ending)
        )

if not all(p.is_file() for p in historical):
    raise SystemExit('STOP: Historical checkpoints missing')

historical_hashes = {
    str(p.relative_to(ROOT)): sha(p)
    for p in historical
}

print('=' * 70)
print('FROMNCHARGE STAGE 0.20D-14')
print('PRESELECTED POSITIVE AND ZERO EVENT REPLAY')
print('=' * 70)

for i, row in enumerate(targets, 1):
    print(
        'TARGET', i, identity(row),
        'FROZEN=', row['frozen_charging_feasible'],
        'REFITTED=', row['refitted_charging_feasible']
    )

# Create an in-memory version of the original engine.
# Only target filtering and output paths are changed.
src = ENGINE.read_text(encoding='utf-8')

def replace_once(old, new, label):
    global src
    matches = src.count(old)
    if matches != 1:
        raise SystemExit(
            'STOP_ENGINE_ANCHOR_' + label + ': ' + str(matches)
        )
    src = src.replace(old, new, 1)

replace_once(
    '    for loss, rep, seed, keep in mask_items:\n',
    '    for loss, rep, seed, keep in mask_items:\n'
    '        if (mid, round(float(loss), 8), int(rep)) not in _SITE_TARGETS:\n'
    '            continue\n',
    'SITES'
)

replace_once(
    '        for ports in (1, 2):\n',
    '        for ports in (1, 2):\n'
    '            if (mid, round(float(loss), 8), int(rep), int(ports)) not in _PORT_TARGETS:\n'
    '                continue\n',
    'PORTS'
)

replace_once(
    "            ):\n                source = 'EPFL'\n",
    "            ):\n"
    '                if (mid, round(float(loss), 8), int(rep), int(ports), pname, round(float(soc), 8)) not in _PROFILE_TARGETS:\n'
    '                    continue\n'
    "                source = 'EPFL'\n",
    'PROFILES'
)

replace_once(
    '    if len(pilot) != 32 or len(by_station) != 3232:\n',
    '    if len(pilot) != len(_MASK_TARGETS[mid]) or len(by_station) != 101 * len(_MASK_TARGETS[mid]):\n',
    'OUTPUT_COUNTS'
)

replace_once(
    "    dest = T / 'stage16d_equal164_charging_checkpoints'\n",
    '    dest = _AUDIT_OUTPUT_DIR\n',
    'OUTPUT_DESTINATION'
)

replace_once(
    "    report['mask_engine_sha256'] = sha(Path(__file__))\n",
    "    report['mask_engine_sha256'] = _SHADOW_SHA256\n"
    "    report['in_memory_shadow_engine'] = True\n",
    'PROVENANCE'
)

# Reject unexpected engine write sites.
write_sites = [
    line.strip()
    for line in src.splitlines()
    if (
        'write(' in line
        or '.write_text(' in line
        or '.mkdir(' in line
    )
]

allowed = (
    'def write(',
    'write(p, pilot)',
    'write(s, by_station)',
    'q.write_text(',
    'dest.mkdir('
)

if not all(
    any(a in line for a in allowed)
    for line in write_sites
):
    raise SystemExit(
        'STOP: Unexpected write operation in engine: '
        + str(write_sites)
    )

sys.dont_write_bytecode = True
sys.path.insert(
    0, str(ROOT / 'src/simulation')
)

import numpy as np
import stage14e_joint_mission_capacity as m14
import stage15e_joint_dispatch_charge as m15

shadow_hash = hashlib.sha256(
    src.encode('utf-8')
).hexdigest()

O.mkdir(parents=True, exist_ok=True)

stamp = datetime.now(timezone.utc).strftime(
    '%Y%m%dT%H%M%S%fZ'
)

checkpoint_dir = O / (
    'stage20d14_comparator_checkpoints_' + stamp
)

namespace = {
    '__name__': 'stage20d8_shadow_engine',
    '__file__': str(ENGINE),
    '_SITE_TARGETS': site_targets,
    '_PORT_TARGETS': port_targets,
    '_PROFILE_TARGETS': profile_targets,
    '_MASK_TARGETS': by_mask,
    '_AUDIT_OUTPUT_DIR': checkpoint_dir,
    '_SHADOW_SHA256': shadow_hash
}

exec(
    compile(src, str(ENGINE), 'exec'),
    namespace
)

# Locate the original model's threshold-append line.
tree = ast.parse(
    HELPER.read_text(encoding='utf-8')
)

function = next(
    n for n in tree.body
    if isinstance(n, ast.FunctionDef)
    and n.name == 'disrupted_thresholds'
)

append_lines = []

for node in ast.walk(function):
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == 'append'
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == 'values'
    ):
        append_lines.append(node.lineno)

if len(append_lines) != 1:
    raise SystemExit('STOP: Threshold append not unique')

threshold_line = append_lines[0]

hook_lines = [
    i for i, line in enumerate(src.splitlines(), 1)
    if line.strip() == 'ob = original['
]

if len(hook_lines) != 1:
    raise SystemExit('STOP: Event capture point not unique')

hook_line = hook_lines[0]

manifest_pairs = {
    (r['station_name'], r['incident_number'])
    for r in read(MANIFEST)
}

if len(manifest_pairs) != 3096:
    raise SystemExit('STOP: Holdout identities changed')

EPS = float(m15.EPS)
ETA = float(m14.ETA)

helper_calls = 0
thresholds = {}
captured = {}
duplicate_capture_counts = defaultdict(int)

def capture_events(loc):
    mid = loc['mid']
    loss = num(loc['loss'])
    rep = int(loc['rep'])
    ports = int(loc['ports'])
    profile_name = loc['pname']
    soc = num(loc['soc'])

    key = (mid, loss, rep, ports, profile_name, soc)

    if key not in target_map:
        raise ValueError(
            'UNEXPECTED_REPLAY_TARGET: ' + str(key)
        )

    if key in captured:
        previous = captured[key]['summary']

        current_test = loc['new'][(
            'holdout_oct_dec',
            profile_name,
            float(loc['soc'])
        )]

        current_baseline = current_test['baseline']

        current_frozen = int(
            (current_baseline + loc['frozen']).sum()
        )

        current_refitted = int(
            (current_baseline + loc['ref_gain']).sum()
        )

        if (
            current_frozen != previous['frozen_feasible']
            or current_refitted != previous['refitted_feasible']
        ):
            raise ValueError(
                'CONFLICTING_REPEAT_CAPTURE: '
                + repr((
                    key,
                    current_frozen,
                    current_refitted
                ))
            )

        duplicate_capture_counts[key] += 1
        return

    names = list(loc['names'])
    ids = loc['ids']
    site_ids = list(loc['site_osm'])

    old_sel = np.asarray(loc['old_sel'])
    new_sel = np.asarray(loc['ref_sel'])
    old_slots = np.asarray(loc['slot_sel'])
    valid = np.asarray(loc['valid'])
    slots = np.asarray(loc['slots'])

    outbound = np.asarray(loc['out1'])
    returning = np.asarray(loc['back1'])

    test = loc['new'][(
        'holdout_oct_dec',
        profile_name,
        float(loc['soc'])
    )]

    if (
        not isinstance(test, dict)
        or 'thresholds' not in test
        or 'baseline' not in test
    ):
        raise ValueError(
            'INVALID_HOLDOUT_THRESHOLD_STRUCTURE'
        )

    if len(test['thresholds']) != len(names):
        raise ValueError(
            'HOLDOUT_STATION_DIMENSION_MISMATCH'
        )
    frozen = np.asarray(loc['frozen'])
    refit = np.asarray(loc['ref_gain'])

    profile = loc['profiles'][profile_name]
    battery = float(profile['battery_kwh'])
    traction = float(
        profile['traction_kwh_per_km']
    )
    reserve = (
        battery
        * float(profile['arrival_reserve_fraction'])
    )

    initial = battery * float(loc['soc'])
    floor = (
        0.0
        if loc['policy'] == 'physical_nonnegative'
        else reserve
    )
    measured_ac = float(
        loc['medians'][loc['source']]
    )

    if len(names) != 101 or len(site_ids) != 357:
        raise ValueError('Station/site cohort changed')

    event_rows = []
    station_errors = []
    station_totals = []

    for i, station in enumerate(names):
        incidents = [
            incident
            for incident, split in ids[station]
            if split == 'holdout'
        ]

        values = {
            incident: thresholds[
                (profile_name, station, incident)
            ]
            for incident in incidents
            if (
                profile_name, station, incident
            ) in thresholds
        }

        expected = np.asarray(
            test['thresholds'][i],
            dtype=float
        )
        observed = np.sort(
            np.asarray(
                list(values.values()),
                dtype=float
            )
        )

        if (
            len(expected) != len(observed)
            or not np.allclose(
                expected, observed,
                atol=1e-8, rtol=0
            )
        ):
            raise ValueError(
                'Mission threshold mismatch: ' + station
            )

        direct_n = sum(
            v <= initial + EPS
            for v in values.values()
        )

        if direct_n != int(test['baseline'][i]):
            raise ValueError(
                'No-charge baseline mismatch: ' + station
            )

        def chosen(site_index, is_frozen):
            if site_index < 0:
                return 'NONE', False, None

            site = int(site_index)

            if site >= len(site_ids):
                raise ValueError('Invalid site index')

            if is_frozen:
                slot = int(old_slots[i])
                time_valid = (
                    slot >= 0
                    and bool(valid[i, slot])
                )

                if (
                    slot >= 0
                    and int(slots[slot]) != site
                ):
                    raise ValueError(
                        'Frozen slot/site mismatch'
                    )
            else:
                matches = np.flatnonzero(
                    slots == site
                )
                time_valid = bool(
                    np.any(valid[i, matches])
                )

            at_charger = (
                initial
                - traction * float(outbound[i, site]) / 1000
            )
            after_return = (
                min(
                    battery,
                    at_charger + ETA * measured_ac
                )
                - traction * float(returning[i, site]) / 1000
            )

            energy_valid = (
                np.isfinite(at_charger)
                and np.isfinite(after_return)
                and at_charger >= floor - EPS
                and after_return >= floor - EPS
            )

            return (
                str(site_ids[site]),
                bool(time_valid and energy_valid),
                after_return
            )

        old_site, old_ok, old_energy = chosen(
            int(old_sel[i]), True
        )
        new_site, new_ok, new_energy = chosen(
            int(new_sel[i]), False
        )

        old_count = 0
        new_count = 0

        for incident in incidents:
            required = values.get(incident)

            direct = (
                required is not None
                and required <= initial + EPS
            )

            frozen_ok = bool(
                direct
                or (
                    required is not None
                    and old_ok
                    and required <= old_energy
                )
            )
            refitted_ok = bool(
                direct
                or (
                    required is not None
                    and new_ok
                    and required <= new_energy
                )
            )

            old_count += int(frozen_ok)
            new_count += int(refitted_ok)

            change = (
                'LOST'
                if frozen_ok and not refitted_ok
                else (
                    'GAINED'
                    if refitted_ok and not frozen_ok
                    else 'UNCHANGED'
                )
            )

            event_rows.append({
                'mask_id': mid,
                'site_loss_fraction': loss,
                'site_replicate': rep,
                'ports_per_site': ports,
                'profile': profile_name,
                'starting_soc': soc,
                'station_name': station,
                'incident_number': incident,
                'frozen_site_osm': old_site,
                'refitted_site_osm': new_site,
                'site_assignment_changed': int(
                    old_site != new_site
                ),
                'direct_feasible': int(direct),
                'frozen_feasible': int(frozen_ok),
                'refitted_feasible': int(refitted_ok),
                'decision_change': change,
                'required_kwh': (
                    '' if required is None
                    else f'{required:.9f}'
                ),
                'frozen_available_kwh': (
                    '' if old_energy is None
                    else f'{old_energy:.9f}'
                ),
                'refitted_available_kwh': (
                    '' if new_energy is None
                    else f'{new_energy:.9f}'
                )
            })

        expected_old = (
            int(test['baseline'][i])
            + int(frozen[i])
        )
        expected_new = (
            int(test['baseline'][i])
            + int(refit[i])
        )

        if (
            old_count != expected_old
            or new_count != expected_new
        ):
            station_errors.append((
                station, old_count, new_count,
                expected_old, expected_new
            ))

        station_totals.append((
            station, old_count, new_count
        ))

    if station_errors:
        raise ValueError(
            'EVENT_STATION_RECONCILIATION_FAILED: '
            + str(station_errors[:5])
        )

    old_total = sum(x[1] for x in station_totals)
    new_total = sum(x[2] for x in station_totals)

    target = target_map[key]

    if (
        old_total != int(
            target['frozen_charging_feasible']
        )
        or new_total != int(
            target['refitted_charging_feasible']
        )
    ):
        raise ValueError(
            'EVENT_SCENARIO_RECONCILIATION_FAILED: '
            + str((key, old_total, new_total))
        )

    actual_pairs = {
        (r['station_name'], r['incident_number'])
        for r in event_rows
    }

    if (
        len(event_rows) != 3096
        or actual_pairs != manifest_pairs
    ):
        raise ValueError(
            'EVENT_IDENTITY_RECONCILIATION_FAILED'
        )

    lost = [
        r for r in event_rows
        if r['decision_change'] == 'LOST'
    ]
    gained = [
        r for r in event_rows
        if r['decision_change'] == 'GAINED'
    ]

    result = {
        'mask_id': mid,
        'site_loss_fraction': loss,
        'site_replicate': rep,
        'ports_per_site': ports,
        'profile': profile_name,
        'starting_soc': soc,
        'frozen_feasible': old_total,
        'refitted_feasible': new_total,
        'net_pairs': new_total - old_total,
        'lost_pairs': len(lost),
        'gained_pairs': len(gained),
        'lost_distinct_incidents': len({
            r['incident_number'] for r in lost
        }),
        'gained_distinct_incidents': len({
            r['incident_number'] for r in gained
        }),
        'assignment_changed_stations': len({
            r['station_name']
            for r in event_rows
            if r['site_assignment_changed']
        }),
        'losses_with_site_change': sum(
            r['site_assignment_changed']
            for r in lost
        ),
        'gains_with_site_change': sum(
            r['site_assignment_changed']
            for r in gained
        )
    }

    captured[key] = {
        'summary': result,
        'events': event_rows
    }

    print(
        'EVENT_REPLAY_PASS:',
        key,
        'FROZEN=', old_total,
        'REFITTED=', new_total,
        'LOST_PAIRS=', len(lost),
        'GAINED_PAIRS=', len(gained),
        flush=True
    )

# Observe original function execution without
# modifying the scientific calculation functions.
def tracer(frame, event, arg):
    global helper_calls

    if event != 'call':
        return None

    if frame.f_code is m15.disrupted_thresholds.__code__:
        helper_calls += 1
        call_number = helper_calls

        def trace_threshold(f, ev, arg):
            if (
                ev == 'line'
                and f.f_lineno == threshold_line
                and call_number == 1
            ):
                values = f.f_locals

                if values.get('cohort') == 'holdout_oct_dec':
                    key = (
                        values['profile_name'],
                        values['name'],
                        values['incident']
                    )

                    energy = float(
                        values['new_km']
                        * values['traction']
                        + values['auxiliary']
                        + values['reserve']
                    )

                    if key in thresholds:
                        previous = thresholds[key]

                        if abs(previous - energy) > 1e-8:
                            raise ValueError(
                                'CONFLICTING_EVENT_THRESHOLD: '
                                + repr(
                                    (key, previous, energy)
                                )
                            )
                    else:
                        thresholds[key] = energy

            return trace_threshold

        return trace_threshold

    if frame.f_code is namespace['main'].__code__:
        def trace_engine(f, ev, arg):
            if (
                ev == 'line'
                and f.f_lineno == hook_line
            ):
                capture_events(f.f_locals)

            return trace_engine

        return trace_engine

    return None

checkpoint_dir.mkdir(exist_ok=False)

previous_env = os.environ.get(
    'FNCHARGE_16D_MASK_ID'
)

try:
    for mask_id in sorted(by_mask):
        thresholds = {}
        helper_calls = 0

        os.environ[
            'FNCHARGE_16D_MASK_ID'
        ] = mask_id

        print(
            '\nRUNNING_MASK:', mask_id,
            flush=True
        )

        sys.settrace(tracer)

        try:
            namespace['main']()
        finally:
            sys.settrace(None)

        if helper_calls != 2:
            raise ValueError(
                'Unexpected threshold calculation count: '
                + str(helper_calls)
            )

finally:
    sys.settrace(None)

    if previous_env is None:
        os.environ.pop(
            'FNCHARGE_16D_MASK_ID', None
        )
    else:
        os.environ[
            'FNCHARGE_16D_MASK_ID'
        ] = previous_env

if len(captured) != 2:
    raise SystemExit(
        'STOP: Expected two comparator replays'
    )

selected_lookup = {
    (
        c['mask_id'],
        num(c['site_loss_fraction']),
        int(c['site_replicate']),
        int(c['ports_per_site']),
        c['vehicle_profile'],
        num(c['starting_soc'])
    ): c
    for c in comparators
}

if set(captured) != set(selected_lookup):
    raise SystemExit(
        'STOP: Captured cases differ from selected comparators'
    )

for key in sorted(captured):
    result = captured[key]['summary']
    selected_case = selected_lookup[key]

    if (
        result['net_pairs'] != int(selected_case['net_pairs'])
        or result['frozen_feasible'] != int(
            selected_case['frozen_feasible']
        )
        or result['refitted_feasible'] != int(
            selected_case['refitted_feasible']
        )
        or result['gained_pairs'] - result['lost_pairs']
            != int(selected_case['net_pairs'])
    ):
        raise SystemExit(
            'STOP: Comparator counts differ from selection'
        )

    print(
        'COMPARATOR_MECHANISM:',
        selected_case['sign'],
        'LOST_PAIRS=', result['lost_pairs'],
        'GAINED_PAIRS=', result['gained_pairs'],
        'LOST_DISTINCT_INCIDENTS=',
        result['lost_distinct_incidents'],
        'GAINED_DISTINCT_INCIDENTS=',
        result['gained_distinct_incidents'],
        'ASSIGNMENT_CHANGED_STATIONS=',
        result['assignment_changed_stations'],
        flush=True
    )

stamp2 = datetime.now(timezone.utc).strftime(
    '%Y%m%dT%H%M%S%fZ'
)

case_path = O / (
    'stage20d14_comparator_event_outcomes_'
    + stamp2 + '.csv'
)

report_path = O / (
    'stage20d14_comparator_event_summary_'
    + stamp2 + '.json'
)

all_events = [
    event
    for key in sorted(captured)
    for event in captured[key]['events']
]

with case_path.open(
    'x', newline='', encoding='utf-8'
) as f:
    writer = csv.DictWriter(
        f, fieldnames=list(all_events[0])
    )
    writer.writeheader()
    writer.writerows(all_events)

report = {
    'stage': '0.20D-14',
    'status': 'EVENT_LEVEL_REPLAY_PASS',
    'input_sha256': input_hashes,
    'historical_sha256': historical_hashes,
    'comparator_selection_sha256': sha(selection_path),
    'shadow_engine_sha256': shadow_hash,
    'shadow_engine_used': True,
    'historical_results_modified': False,
    'checkpoint_directory': str(
        checkpoint_dir.relative_to(ROOT)
    ),
    'holdout_pairs_per_case': 3096,
    'targets': [
        captured[k]['summary']
        for k in sorted(captured)
    ],
    'limitations': [
        'Results concern modelled station-incident pairs.',
        'They are not observed emergency EV failures.',
        'One incident can occur in multiple station pairs.',
        'Site reassignment is not alone proof of causality.'
    ]
}

report_path.write_text(
    json.dumps(
        report, indent=2,
        ensure_ascii=False
    ) + '\n',
    encoding='utf-8'
)

if any(
    sha(ROOT / relative) != value
    for relative, value in input_hashes.items()
):
    raise SystemExit(
        'STOP: Original input hash changed'
    )

if any(
    sha(ROOT / relative) != value
    for relative, value in historical_hashes.items()
):
    raise SystemExit(
        'STOP: Historical output hash changed'
    )

print('DUPLICATE_TRACE_CALLBACKS:', sum(
    duplicate_capture_counts.values()
))
print('\n[FINAL VERIFICATION]')
print('EVENT_LEVEL_REPLAY_STATUS: PASS')
print('EVENT_ROWS:', len(all_events))
print('EVENT_CSV:', case_path.relative_to(ROOT))
print('SUMMARY_JSON:', report_path.relative_to(ROOT))
print('ORIGINAL_INPUT_HASHES_UNCHANGED: True')
print('HISTORICAL_RESULT_HASHES_UNCHANGED: True')
print('STAGE20D14_DONE')
