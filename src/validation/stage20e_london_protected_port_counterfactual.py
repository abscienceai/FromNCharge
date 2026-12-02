#!/usr/bin/env python3
"""FromNCharge Stage 0.20E.

Reproduce the full original Stage14C results before running
a protected second-port counterfactual.

Original one-port station-site-wait assignments are immutable.
Only previously unassigned stations may use second-port slots.

Conservative candidate sites: verified assigned sites from
the original one-port and two-port arms.

No real-world causal or fleet-success claim.
"""

import csv
import hashlib
import importlib.util
import io
import json
import math
import os
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from scipy.optimize import linear_sum_assignment

ROOT = Path(
    '/home/msoylu/alper/FromNCharge'
).resolve()

T = ROOT / 'results/tables'

C20 = T / 'stage20c_london_site_identity_mechanism_audit.json'
A14 = T / 'stage14c_energy_capacity_coupling_audit.json'
B14 = T / 'stage14b_london_capacity_audit.json'

E14 = ROOT / 'src/simulation/stage14c_energy_capacity.py'
E14B = ROOT / 'src/simulation/stage14b_london_capacity.py'

OUTPUT = T / 'stage20e_london_protected_second_port_counterfactual.csv'
AUDIT = T / 'stage20e_london_protected_second_port_audit.json'

LOCK_C20 = (
    '558314f786670595a7985ef7616f8d54f059aa65faeac7286d2eca9f0a8e8829'
)
LOCK_E14 = (
    '0769ce92b2b7be6f7e5215cadf6dbf5b254137e353e42aaf18a53d41c4a24359'
)
LOCK_E14B = (
    '4ea1e1e643feb7dcfbf62c711ce1ff0e4e48e2a59593982bfd0f57334bbbaa5c'
)
LOCK_A14 = (
    'd9f0392e4135d793461d13fddbd0d5fc5ea29a7ad4f42a0528ae0edd3d7c253d'
)

QUEUE = (0, 15, 30, 45)
SPEED_KMH = 30.0
CHARGE_MIN = 15.0
SERVICE_LIMIT = 60.0
EPS = 1e-9


def require(condition, why):
    if not condition:
        raise RuntimeError(why)


def sha(path):
    h = hashlib.sha256()

    with path.open('rb') as f:
        for block in iter(
            lambda: f.read(1048576), b''
        ):
            h.update(block)

    return h.hexdigest()


def checked(path, expected):
    p = (ROOT / path).resolve()

    require(
        p.is_relative_to(ROOT)
        and p.is_file()
        and not p.is_symlink(),
        'MISSING_OR_UNSAFE_SOURCE: ' + str(path)
    )

    require(
        sha(p) == expected,
        'SOURCE_SHA_CHANGED: ' + str(path)
    )

    return p


def load_csv(path, required, expected_count):
    with path.open(
        'r',
        encoding='utf-8-sig',
        newline=''
    ) as f:
        reader = csv.DictReader(f)
        columns = reader.fieldnames or []

        require(
            columns
            and len(columns) == len(set(columns))
            and set(required) <= set(columns),
            'SOURCE_COLUMNS_CHANGED: '
            + str(path) + ' ' + repr(columns)
        )

        rows = list(reader)

    require(
        len(rows) == expected_count,
        'SOURCE_ROWS_CHANGED: ' + str(path)
    )

    require(
        all(
            None not in r
            and None not in r.values()
            for r in rows
        ),
        'MALFORMED_ROWS: ' + str(path)
    )

    return rows


def import_verified_module(path):
    spec = importlib.util.spec_from_file_location(
        'fromncharge_stage14c_verified',
        path
    )

    require(
        spec is not None
        and spec.loader is not None,
        'IMPORT_SPEC_FAILED'
    )

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    return module


def mask_key(row, ports):
    return (
        row['loss_unit'],
        round(float(row['loss_fraction']), 9),
        int(row['replicate']),
        int(ports)
    )


def energy_key(row):
    return (
        row['cohort'],
        row['vehicle_profile_assumed'],
        float(row['initial_soc_assumed']),
        row['measured_charging_group'],
        int(row['power_cap_kw']),
        row['energy_quantile'],
        row['reserve_policy']
    )


def calculate(precomputed, cfg, sites):
    matrix, eligible, positive, _ = precomputed

    assigned = sites >= 0
    indices = np.arange(len(sites))
    safe_indices = np.maximum(sites, 0)

    feasible = np.where(
        assigned,
        matrix[indices, safe_indices],
        cfg['baseline']
    )

    reachable = np.where(
        assigned,
        eligible[indices, safe_indices],
        False
    )

    positive_sites = np.where(
        assigned,
        positive[indices, safe_indices],
        False
    )

    return {
        'service': int(feasible.sum()),
        'assigned': int(assigned.sum()),
        'reachable': int(reachable.sum()),
        'positive': int(positive_sites.sum()),
        'baseline': int(cfg['baseline'].sum()),
        'denominator': int(cfg['denominator'])
    }


def protected_allocate(
    original_one,
    original_two,
    assignment_rows,
    names,
    outbound,
    returning
):
    """Freeze first-port allocations; allocate additional second-port slots."""

    one = np.asarray(
        original_one,
        dtype=np.int32
    )

    two = np.asarray(
        original_two,
        dtype=np.int32
    )

    unassigned = np.flatnonzero(
        one < 0
    )

    # Sites appearing in an original assignment are
    # known to survive the same disruption mask.
    surviving = sorted(
        set(map(int, one[one >= 0]))
        | set(map(int, two[two >= 0]))
    )

    protected = one.copy()
    occupied_first = Counter()

    for i, station in enumerate(names):
        record = assignment_rows[station]
        is_assigned = int(record['assigned'])

        if one[i] >= 0:
            require(
                is_assigned == 1
                and int(record['site_position']) == int(one[i]),
                '14B_14C_ONEPORT_SITE_DISAGREEMENT'
            )

            wait = float(
                record['queue_wait_min']
            )

            require(
                wait in QUEUE,
                'ONEPORT_WAIT_CHANGED'
            )

            occupied_first[
                (int(one[i]), wait)
            ] += 1

        else:
            require(
                is_assigned == 0,
                'ONEPORT_UNASSIGNED_DISAGREEMENT'
            )

    require(
        all(
            x <= 1
            for x in occupied_first.values()
        ),
        'ONEPORT_SLOT_CAPACITY_BROKEN'
    )

    summary = {
        'newly_assigned': 0,
        'preserved': int((one >= 0).sum()),
        'formerly_unassigned': len(unassigned),
        'known_survivor_site_count':
            len(surviving)
    }

    if not len(unassigned) or not surviving:
        return protected, summary

    # One additional slot at every 15-minute start
    # represents the second port.
    #
    # Existing first-port assignments are unchanged.
    slot_sites = np.repeat(
        np.asarray(surviving, dtype=np.int32),
        len(QUEUE)
    )

    slot_waits = np.tile(
        np.asarray(QUEUE, dtype=np.float64),
        len(surviving)
    )

    travel = (
        outbound[np.ix_(
            unassigned, slot_sites
        )]
        + returning[np.ix_(
            unassigned, slot_sites
        )]
    ) / 1000.0 / SPEED_KMH * 60.0

    finish = (
        travel
        + slot_waits[None, :]
        + CHARGE_MIN
    )

    valid = (
        np.isfinite(finish)
        & (
            finish
            <= SERVICE_LIMIT + EPS
        )
    )

    nslots = len(slot_sites)
    nfree = len(unassigned)

    cost = np.where(
        valid,
        finish,
        2000000.0
    )

    cost += (
        np.arange(
            nslots,
            dtype=np.float64
        )[None, :]
        * 1e-10
    )

    # Every unassigned station may remain unassigned.
    dummy = np.full(
        (nfree, nfree),
        1000000.0
    )

    cost = np.hstack(
        (cost, dummy)
    )

    rows, columns = linear_sum_assignment(
        cost
    )

    occupied_second = Counter()
    new_count = 0

    for i, j in zip(rows, columns):
        if (
            j >= nslots
            or not valid[i, j]
        ):
            continue

        station_index = int(
            unassigned[i]
        )

        site = int(
            slot_sites[j]
        )

        wait = float(
            slot_waits[j]
        )

        require(
            one[station_index] < 0,
            'PROTECTED_POLICY_OVERWROTE_STATION'
        )

        protected[station_index] = site

        occupied_second[
            (site, wait)
        ] += 1

        new_count += 1

    require(
        all(
            v <= 1
            for v in occupied_second.values()
        ),
        'SECOND_PORT_SLOT_COLLISION'
    )

    require(
        all(
            occupied_first[k]
            + occupied_second[k]
            <= 2
            for k in (
                set(occupied_first)
                | set(occupied_second)
            )
        ),
        'TWO_PORT_CAPACITY_EXCEEDED'
    )

    require(
        np.array_equal(
            protected[one >= 0],
            one[one >= 0]
        ),
        'ORIGINAL_ASSIGNMENTS_NOT_FROZEN'
    )

    summary['newly_assigned'] = new_count

    return protected, summary


def save_once(path, content):
    if path.exists():
        require(
            path.read_bytes() == content,
            'REFUSE_NONIDENTICAL_EXISTING_RESULT: '
            + str(path)
        )
        return 'IDENTICAL_REUSED'

    temp = path.with_name(
        path.name + '.tmp'
    )

    require(
        not temp.exists(),
        'TEMP_FILE_ALREADY_EXISTS'
    )

    try:
        temp.write_bytes(content)
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()

    return 'CREATED'


def main():
    print(
        '========== FROMNCHARGE STAGE 0.20E ==========',
        flush=True
    )

    checked(C20, LOCK_C20)
    checked(A14, LOCK_A14)
    checked(E14, LOCK_E14)
    checked(E14B, LOCK_E14B)

    c20 = json.loads(
        C20.read_text(encoding='utf-8')
    )

    a14 = json.loads(
        A14.read_text(encoding='utf-8')
    )

    require(
        c20['status'] ==
        'LONDON_84_MASK_357_SITE_POSITION_AND_184_ADVERSE_PAIRS_IDENTITY_AUDITED',
        '20C_STATUS_CHANGED'
    )

    require(
        c20['source14c_engine_sha256'] == LOCK_E14,
        '20C_14C_LINEAGE_CHANGED'
    )

    checked(
        B14,
        a14['stage14b_audit_sha256']
    )

    b14 = json.loads(
        B14.read_text(encoding='utf-8')
    )

    original_csv = checked(
        a14['output_csv'],
        a14['output_sha256']
    )

    assignment_csv = checked(
        b14['assignment_csv'],
        b14['assignment_csv_sha256']
    )

    require(
        sha(assignment_csv)
        == c20['source14b_assignment_sha256'],
        '20C_ASSIGNMENT_LINEAGE_CHANGED'
    )

    original_rows = load_csv(
        original_csv,
        (
            'cohort',
            'loss_unit',
            'loss_fraction',
            'replicate',
            'ports_per_proxy_assumed',
            'vehicle_profile_assumed',
            'initial_soc_assumed',
            'measured_charging_group',
            'power_cap_kw',
            'energy_quantile',
            'reserve_policy',
            'service_constrained_feasible_pairs',
            'no_precharge_feasible_pairs',
            'assigned_stations_from_14b',
            'energy_reachable_assigned_stations',
            'net_positive_precharge_stations',
            'real_station_incident_pairs'
        ),
        48384
    )

    assignment_rows = load_csv(
        assignment_csv,
        (
            'loss_unit',
            'loss_fraction',
            'replicate',
            'assumed_ports_per_proxy',
            'station_name',
            'assigned',
            'site_position',
            'queue_wait_min'
        ),
        16968
    )

    assignment_map = defaultdict(dict)

    for row in assignment_rows:
        key = mask_key(
            row,
            row['assumed_ports_per_proxy']
        )

        station = row['station_name']

        require(
            station not in assignment_map[key],
            'DUPLICATE_14B_STATION_ROW'
        )

        assignment_map[key][station] = row

    require(
        len(assignment_map) == 168
        and all(
            len(group) == 101
            for group in assignment_map.values()
        ),
        '14B_STATION_GRID_CHANGED'
    )

    # Import verified Stage14C helper functions.
    # Its main() is NOT executed.
    module = import_verified_module(E14)

    (
        a, b, c, d,
        routes, original, measured,
        assignment_file, stress_file,
        distance_file
    ) = module.validated_inputs()

    require(
        Path(assignment_file).resolve()
        == assignment_csv,
        '14C_ASSIGNMENT_INPUT_CHANGED'
    )

    require(
        Path(distance_file).resolve()
        == (
            ROOT
            / b14['station_site_matrix_file']
        ).resolve(),
        '14C_DISTANCE_INPUT_CHANGED'
    )

    names, outbound, returning = (
        module.load_site_matrix(
            distance_file
        )
    )

    scenarios = module.load_assignments(
        assignment_file,
        stress_file,
        names,
        outbound,
        returning,
        int(d['stress_configurations'])
    )

    energy = module.load_measured_energy(
        measured,
        b
    )

    missions, split_counts = (
        module.load_missions(
            routes,
            names,
            a
        )
    )

    thresholds = (
        module.build_mission_thresholds(
            missions,
            names,
            a,
            module.load_original_baselines(
                original
            )
        )
    )

    feasibility = (
        module.precompute_feasibility(
            thresholds,
            outbound,
            returning,
            energy
        )
    )

    require(
        len(names) == 101
        and outbound.shape == (101, 357)
        and returning.shape == (101, 357)
        and len(scenarios) == 168
        and len(feasibility) == 288,
        '14C_ORIGINAL_DIMENSIONS_CHANGED'
    )

    print(
        'ORIGINAL_14C_HELPER_FUNCTIONS_USED: YES',
        flush=True
    )

    print(
        'ORIGINAL_14C_DIMENSIONS:',
        'SCENARIOS:', len(scenarios),
        'ENERGY_MAPS:', len(feasibility),
        'MISSION_PAIRS:', len(missions),
        flush=True
    )

    # Reproduce every original 14C row first.
    bypair = defaultdict(dict)
    mismatches = []

    for row in original_rows:
        scenario = mask_key(
            row,
            row['ports_per_proxy_assumed']
        )

        ekey = energy_key(row)

        require(
            scenario in scenarios
            and ekey in feasibility,
            'ORIGINAL_14C_KEY_NOT_FOUND: '
            + repr((scenario, ekey))
        )

        cfg = thresholds[ekey[:3]]

        reproduced = calculate(
            feasibility[ekey],
            cfg,
            scenarios[scenario]['site']
        )

        expected = {
            'service':
                'service_constrained_feasible_pairs',
            'assigned':
                'assigned_stations_from_14b',
            'reachable':
                'energy_reachable_assigned_stations',
            'positive':
                'net_positive_precharge_stations',
            'baseline':
                'no_precharge_feasible_pairs',
            'denominator':
                'real_station_incident_pairs'
        }

        for key, column in expected.items():
            if (
                reproduced[key]
                != int(row[column])
            ):
                mismatches.append((
                    scenario,
                    ekey,
                    key,
                    reproduced[key],
                    row[column]
                ))

                if len(mismatches) >= 12:
                    break

        bypair[
            (scenario[:-1], ekey)
        ][scenario[-1]] = row

        if len(mismatches) >= 12:
            break

    print(
        'ORIGINAL_14C_REPLAY_MISMATCHES:',
        len(mismatches),
        flush=True
    )

    for mismatch in mismatches:
        print(
            'REPLAY_MISMATCH:',
            repr(mismatch),
            flush=True
        )

    require(
        not mismatches
        and len(bypair) == 24192
        and all(
            set(arms) == {1, 2}
            for arms in bypair.values()
        ),
        '14C_REPLAY_FAILED_NO_COUNTERFACTUAL_RELEASE'
    )

    # Protected second-port allocations, once per mask.
    protected = {}
    capacity_info = {}

    one_port_masks = sorted(
        scenario
        for scenario in scenarios
        if scenario[-1] == 1
    )

    for scenario_one in one_port_masks:
        scenario_two = (
            scenario_one[:-1] + (2,)
        )

        require(
            scenario_two in scenarios
            and scenario_one in assignment_map,
            'ORIGINAL_PORT_ARM_MISSING'
        )

        new_assignment, information = (
            protected_allocate(
                scenarios[scenario_one]['site'],
                scenarios[scenario_two]['site'],
                assignment_map[scenario_one],
                names,
                outbound,
                returning
            )
        )

        protected[
            scenario_one[:-1]
        ] = new_assignment

        capacity_info[
            scenario_one[:-1]
        ] = information

        print(
            'PROTECTED_MASK:',
            scenario_one[:-1],
            'NEW_ASSIGNED:',
            information['newly_assigned'],
            'KNOWN_SURVIVING_SITES:',
            information[
                'known_survivor_site_count'
            ],
            flush=True
        )

    require(
        len(protected) == 84,
        'PROTECTED_MASK_COUNT_CHANGED'
    )

    columns = [
        'cohort',
        'loss_unit',
        'loss_fraction',
        'replicate',
        'vehicle_profile_assumed',
        'initial_soc_assumed',
        'reserve_policy',
        'measured_charging_group',
        'power_cap_kw',
        'energy_quantile',
        'one_port_feasible_pairs',
        'reoptimized_two_port_feasible_pairs',
        'protected_two_port_feasible_pairs',
        'reoptimized_two_minus_one',
        'protected_two_minus_one',
        'protected_two_minus_reoptimized_two',
        'one_port_assigned_stations',
        'reoptimized_two_port_assigned_stations',
        'protected_two_port_assigned_stations',
        'protected_newly_assigned_stations',
        'known_surviving_site_candidate_count',
        'counterfactual_scope'
    ]

    records = []
    overall = Counter()
    by_cohort = defaultdict(Counter)

    original_adverse = 0
    protected_adverse = 0
    protected_above_adverse = 0
    protected_below_reoptimized = 0

    for (mask, ekey), arms in sorted(
        bypair.items()
    ):
        one, two = arms[1], arms[2]

        original_one = int(
            one[
                'service_constrained_feasible_pairs'
            ]
        )

        original_two = int(
            two[
                'service_constrained_feasible_pairs'
            ]
        )

        cfg = thresholds[ekey[:3]]

        protected_result = calculate(
            feasibility[ekey],
            cfg,
            protected[mask]
        )

        protected_total = (
            protected_result['service']
        )

        require(
            protected_total >= original_one,
            'PROTECTED_MONOTONICITY_FAILED'
        )

        delta_original = (
            original_two - original_one
        )

        delta_protected = (
            protected_total - original_one
        )

        original_adverse += (
            delta_original < 0
        )

        protected_adverse += (
            delta_protected < 0
        )

        protected_above_adverse += (
            delta_original < 0
            and protected_total > original_two
        )

        protected_below_reoptimized += (
            protected_total < original_two
        )

        overall['paired'] += 1

        overall['original_adverse'] += (
            delta_original < 0
        )

        overall['protected_improved'] += (
            delta_protected > 0
        )

        overall[
            'protected_beats_reoptimized'
        ] += (
            protected_total > original_two
        )

        overall[
            'protected_equals_reoptimized'
        ] += (
            protected_total == original_two
        )

        group = by_cohort[
            one['cohort']
        ]

        group['paired'] += 1

        group['original_adverse'] += (
            delta_original < 0
        )

        group['protected_improved'] += (
            delta_protected > 0
        )

        group[
            'protected_beats_reoptimized'
        ] += (
            protected_total > original_two
        )

        records.append({
            'cohort':
                one['cohort'],
            'loss_unit':
                one['loss_unit'],
            'loss_fraction':
                one['loss_fraction'],
            'replicate':
                one['replicate'],
            'vehicle_profile_assumed':
                one['vehicle_profile_assumed'],
            'initial_soc_assumed':
                one['initial_soc_assumed'],
            'reserve_policy':
                one['reserve_policy'],
            'measured_charging_group':
                one['measured_charging_group'],
            'power_cap_kw':
                one['power_cap_kw'],
            'energy_quantile':
                one['energy_quantile'],
            'one_port_feasible_pairs':
                original_one,
            'reoptimized_two_port_feasible_pairs':
                original_two,
            'protected_two_port_feasible_pairs':
                protected_total,
            'reoptimized_two_minus_one':
                delta_original,
            'protected_two_minus_one':
                delta_protected,
            'protected_two_minus_reoptimized_two':
                protected_total - original_two,
            'one_port_assigned_stations':
                one['assigned_stations_from_14b'],
            'reoptimized_two_port_assigned_stations':
                two['assigned_stations_from_14b'],
            'protected_two_port_assigned_stations':
                protected_result['assigned'],
            'protected_newly_assigned_stations':
                capacity_info[mask][
                    'newly_assigned'
                ],
            'known_surviving_site_candidate_count':
                capacity_info[mask][
                    'known_survivor_site_count'
                ],
            'counterfactual_scope':
                'FIX_1PORT_AND_ADD_VERIFIED_SURVIVOR_SECOND_PORT_SLOTS'
        })

    print(
        'PAIRED_CONTRAST_ROWS:',
        len(records),
        flush=True
    )

    print(
        'ORIGINAL_REOPTIMIZED_ADVERSE:',
        original_adverse,
        flush=True
    )

    print(
        'PROTECTED_ADVERSE:',
        protected_adverse,
        flush=True
    )

    print(
        'PROTECTED_ABOVE_REOPTIMIZED_IN_ORIGINAL_ADVERSE:',
        protected_above_adverse,
        flush=True
    )

    print(
        'PROTECTED_WORSE_THAN_REOPTIMIZED_OTHER_CONFIGS:',
        protected_below_reoptimized,
        flush=True
    )

    require(
        len(records) == 24192
        and original_adverse == 184
        and protected_adverse == 0
        and protected_above_adverse == 184,
        'PROTECTED_COUNTERFACTUAL_GATE_FAILED'
    )

    # Save newly computed outputs only after all gates.
    buffer = io.StringIO(newline='')

    writer = csv.DictWriter(
        buffer,
        fieldnames=columns,
        lineterminator='\n'
    )

    writer.writeheader()
    writer.writerows(records)

    csv_status = save_once(
        OUTPUT,
        buffer.getvalue().encode('utf-8')
    )

    result = {
        'stage': '0.20E',
        'status':
            'LONDON_PROTECTED_SECOND_PORT_POLICY_AND_14C_EXACT_REPLAY_AUDITED',
        'source20c_sha256':
            sha(C20),
        'source14c_audit_sha256':
            sha(A14),
        'source14b_audit_sha256':
            sha(B14),
        'source14c_engine_sha256':
            sha(E14),
        'source14b_engine_sha256':
            sha(E14B),
        'source14c_results_sha256':
            sha(original_csv),
        'source14b_assignments_sha256':
            sha(assignment_csv),
        'old14c_rows_exactly_reproduced':
            len(original_rows),
        'old14c_replay_mismatches':
            len(mismatches),
        'paired_1port_vs_2port_comparisons':
            len(records),
        'structural_masks':
            len(protected),
        'original_reoptimized_two_port_adverse_pairs':
            original_adverse,
        'protected_two_port_adverse_pairs':
            protected_adverse,
        'original_adverse_pairs_protected_above_reoptimized':
            protected_above_adverse,
        'protected_worse_than_reoptimized_other_configs':
            protected_below_reoptimized,
        'repeated_config_total_counts':
            dict(overall),
        'cohort_repeated_config_counts': {
            k: dict(v)
            for k, v in by_cohort.items()
        },
        'per_mask_new_assignment_counts': [
            {
                'loss_unit': key[0],
                'loss_fraction': key[1],
                'replicate': key[2],
                **information
            }
            for key, information
            in sorted(capacity_info.items())
        ],
        'protected_policy':
            'Preserve all original one-port station-site-wait assignments; assign previously unserved stations to additional second-port time slots using Hungarian matching',
        'surviving_site_candidates':
            'Conservative union of sites appearing in verified original one-port or two-port assignments within each mask; not the full surviving site universe',
        'protected_monotonicity_structurally_enforced':
            True,
        'source_charger_registry_is_2026_proxy':
            True,
        'real_charger_queues_observed':
            False,
        'real_emergency_ev_missions_observed':
            False,
        'comparison_is_model_counterfactual':
            True,
        'output_csv':
            str(OUTPUT.relative_to(ROOT)),
        'output_sha256':
            sha(OUTPUT),
        'raw_data_modified':
            False,
        'prior_results_modified':
            False,
        'manuscript_modified':
            False
    }

    audit_status = save_once(
        AUDIT,
        (
            json.dumps(
                result,
                indent=2,
                sort_keys=True,
                ensure_ascii=False
            ) + '\n'
        ).encode('utf-8')
    )

    for cohort, counts in sorted(
        by_cohort.items()
    ):
        print(
            'COHORT_PROTECTED_VS_REOPTIMIZED:',
            cohort,
            json.dumps(dict(counts)),
            flush=True
        )

    print(
        '========== FINAL STAGE 0.20E ==========',
        flush=True
    )

    print(
        'STATUS:',
        result['status']
    )

    print(
        'SOURCE_14C_REPLAY_ROWS:',
        len(original_rows)
    )

    print(
        'SOURCE_14C_REPLAY_MISMATCHES:',
        len(mismatches)
    )

    print(
        'ORIGINAL_ADVERSE:',
        original_adverse
    )

    print(
        'PROTECTED_ADVERSE:',
        protected_adverse
    )

    print(
        'PROTECTED_BEATS_REOPTIMIZED_IN_ORIGINAL_ADVERSE:',
        protected_above_adverse
    )

    print(
        'PROTECTED_VS_REOPTIMIZED_COUNTS:',
        json.dumps(
            dict(overall),
            sort_keys=True
        )
    )

    print(
        'COUNTERFACTUAL_CSV:',
        csv_status,
        'SHA256:',
        sha(OUTPUT)
    )

    print(
        'AUDIT:',
        audit_status,
        'SHA256:',
        sha(AUDIT)
    )

    print('OBSERVED_FIELD_EFFECT: NOT_ESTIMATED')
    print('SOURCE_DATA_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
