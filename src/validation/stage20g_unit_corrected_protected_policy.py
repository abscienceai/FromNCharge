#!/usr/bin/env python3
"""FromNCharge 0.20G: corrected protected second-port experiment.

The Stage14C station-site matrix is in KILOMETERS.
Stage14B's original scheduler used METERS.

Verify recorded 14B distance, queue and completion times,
then rerun the protected second-port policy with correct units.

Original data and earlier results are never modified.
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

ROOT = Path('/home/msoylu/alper/FromNCharge').resolve()
T = ROOT / 'results/tables'

A14 = T / 'stage14c_energy_capacity_coupling_audit.json'
B14 = T / 'stage14b_london_capacity_audit.json'
E20 = T / 'stage20e_london_protected_second_port_audit.json'
F20 = T / 'stage20f_london_train_selected_policy_holdout_audit.json'

S14 = ROOT / 'src/simulation/stage14c_energy_capacity.py'
S14B = ROOT / 'src/simulation/stage14b_london_capacity.py'

RESULT = T / 'stage20g_london_unit_corrected_protected_policy.csv'
AUDIT = T / 'stage20g_london_unit_corrected_protected_policy_audit.json'

LOCK = {
    str(A14): 'd9f0392e4135d793461d13fddbd0d5fc5ea29a7ad4f42a0528ae0edd3d7c253d',
    str(E20): '9bc7b7d903e521d4788bce081148c78079dcd9899273b54cb066f999de4e072d',
    str(F20): '00cd543cbe7bdd7875f340399a76dcaf23a22d7914f39f4761768b9893df9a8f',
    str(S14): '0769ce92b2b7be6f7e5215cadf6dbf5b254137e353e42aaf18a53d41c4a24359',
    str(S14B): '4ea1e1e643feb7dcfbf62c711ce1ff0e4e48e2a59593982bfd0f57334bbbaa5c'
}

WAITS = (0.0, 15.0, 30.0, 45.0)
KMH = 30.0
CHARGE = 15.0
LIMIT = 60.0
EPS = 1e-9


def need(ok, error):
    if not ok:
        raise RuntimeError(error)


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def verified(p, expected):
    p = Path(p).resolve()
    need(
        p.is_relative_to(ROOT)
        and p.is_file()
        and not p.is_symlink(),
        'MISSING_OR_UNSAFE_SOURCE: ' + str(p)
    )
    need(
        sha(p) == expected,
        'SOURCE_HASH_CHANGED: ' + str(p)
    )
    return p


def read_rows(p, needed, expected):
    with p.open(
        encoding='utf-8-sig',
        newline=''
    ) as f:
        reader = csv.DictReader(f)
        columns = reader.fieldnames or []
        need(
            columns
            and len(columns) == len(set(columns))
            and set(needed) <= set(columns),
            'SOURCE_SCHEMA_CHANGED: ' + str(p)
        )
        rows = list(reader)

    need(
        len(rows) == expected
        and all(
            None not in r
            and None not in r.values()
            for r in rows
        ),
        'SOURCE_ROWS_CHANGED: ' + str(p)
    )
    return rows


def load_module(p):
    spec = importlib.util.spec_from_file_location(
        'fnc_14c_unitchecked', p
    )
    need(
        spec and spec.loader,
        'STAGE14C_IMPORT_FAILED'
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def scenario_key(r, port):
    return (
        r['loss_unit'],
        round(float(r['loss_fraction']), 9),
        int(r['replicate']),
        int(port)
    )


def ekey(r):
    return (
        r['cohort'],
        r['vehicle_profile_assumed'],
        float(r['initial_soc_assumed']),
        r['measured_charging_group'],
        int(r['power_cap_kw']),
        r['energy_quantile'],
        r['reserve_policy']
    )


def evaluate(arr, feasibility, cfg):
    matrix, eligible, positive, ac = feasibility
    stations = np.arange(len(arr))
    assigned = arr >= 0
    indexes = np.maximum(arr, 0)

    vals = np.where(
        assigned,
        matrix[stations, indexes],
        cfg['baseline']
    )
    reach = np.where(
        assigned,
        eligible[stations, indexes],
        False
    )
    pos = np.where(
        assigned,
        positive[stations, indexes],
        False
    )

    return (
        int(vals.sum()),
        int(assigned.sum()),
        int(reach.sum()),
        int(pos.sum()),
        int(cfg['baseline'].sum()),
        int(cfg['denominator'])
    )


def add_protected(
    one, two, original_one_rows,
    names, outward_km, return_km
):
    one = np.asarray(one, dtype=np.int32)
    two = np.asarray(two, dtype=np.int32)

    unassigned = np.flatnonzero(one < 0)

    sites = np.array(
        sorted(
            set(map(int, one[one >= 0]))
            | set(map(int, two[two >= 0]))
        ),
        dtype=np.int32
    )

    protected = one.copy()
    first_occupied = Counter()

    for i, name in enumerate(names):
        r = original_one_rows[name]
        assigned = int(r['assigned'])

        need(
            assigned == int(one[i] >= 0),
            'ONEPORT_MEMBERSHIP_MISMATCH'
        )

        if assigned:
            site = int(r['site_position'])
            wait = float(r['queue_wait_min'])

            need(
                site == int(one[i])
                and wait in WAITS,
                'ONEPORT_SITE_WAIT_MISMATCH'
            )
            first_occupied[(site, wait)] += 1

    need(
        all(x == 1 for x in first_occupied.values()),
        'FIRST_PORT_SLOT_COLLISION'
    )

    if not len(unassigned) or not len(sites):
        return protected, {
            'newly_assigned': 0,
            'candidate_sites': len(sites),
            'max_new_service_finish_min': None
        }

    slot_sites = np.repeat(
        sites, len(WAITS)
    )
    slot_waits = np.tile(
        np.array(WAITS), len(sites)
    )

    # Stage14C distance matrix is in KILOMETERS.
    # Do not divide this distance by 1000 again.
    travel_minutes = (
        outward_km[np.ix_(
            unassigned, slot_sites
        )]
        + return_km[np.ix_(
            unassigned, slot_sites
        )]
    ) / KMH * 60.0

    finishes = (
        travel_minutes
        + slot_waits[None, :]
        + CHARGE
    )

    valid = (
        np.isfinite(finishes)
        & (finishes <= LIMIT + EPS)
    )

    n_free = len(unassigned)
    n_slots = len(slot_sites)

    cost = np.where(
        valid, finishes, 2_000_000.0
    )

    cost = (
        cost
        + np.arange(n_slots)[None, :] * 1e-10
    )

    cost = np.hstack([
        cost,
        np.full(
            (n_free, n_free),
            1_000_000.0
        )
    ])

    inds, cols = linear_sum_assignment(cost)

    second_occupied = Counter()
    new_finishes = []

    for ix, col in zip(inds, cols):
        if col >= n_slots or not valid[ix, col]:
            continue

        station_index = int(unassigned[ix])
        site = int(slot_sites[col])
        wait = float(slot_waits[col])
        finish = float(finishes[ix, col])

        need(
            one[station_index] < 0
            and finish <= LIMIT + EPS,
            'INVALID_NEW_PROTECTED_ASSIGNMENT'
        )

        second_occupied[(site, wait)] += 1
        protected[station_index] = site
        new_finishes.append(finish)

    need(
        all(x == 1 for x in second_occupied.values()),
        'SECOND_PORT_SLOT_COLLISION'
    )

    need(
        all(
            first_occupied[k] + second_occupied[k] <= 2
            for k in (
                set(first_occupied)
                | set(second_occupied)
            )
        ),
        'TWO_PORT_CAPACITY_EXCEEDED'
    )

    need(
        np.array_equal(
            protected[one >= 0],
            one[one >= 0]
        ),
        'ONEPORT_ASSIGNMENTS_OVERWRITTEN'
    )

    return protected, {
        'newly_assigned': len(new_finishes),
        'candidate_sites': len(sites),
        'max_new_service_finish_min':
            max(new_finishes)
            if new_finishes else None
    }


def atomic_once(p, data):
    if p.exists():
        need(
            p.read_bytes() == data,
            'REFUSE_NONIDENTICAL_EXISTING_RESULT: '
            + str(p)
        )
        return 'IDENTICAL_REUSED'

    tmp = p.with_name(p.name + '.tmp')
    need(
        not tmp.exists(),
        'PREEXISTING_TEMP_FILE'
    )
    try:
        tmp.write_bytes(data)
        os.replace(tmp, p)
    finally:
        if tmp.exists():
            tmp.unlink()
    return 'CREATED'


def main():
    print(
        '========== FROMNCHARGE STAGE 0.20G ==========',
        flush=True
    )

    for name, expected in LOCK.items():
        verified(name, expected)

    a14 = json.loads(A14.read_text(encoding='utf-8'))
    e20 = json.loads(E20.read_text(encoding='utf-8'))
    f20 = json.loads(F20.read_text(encoding='utf-8'))

    need(
        e20['old14c_replay_mismatches'] == 0
        and f20['status'] ==
        'LONDON_TRAIN_ONLY_MASK_POLICY_SELECTION_HOLDOUT_EVALUATED'
        and f20['source20e_audit_sha256'] == sha(E20),
        'OLD_AUDIT_CHAIN_CHANGED'
    )

    b14p = verified(
        B14, a14['stage14b_audit_sha256']
    )
    b14 = json.loads(
        b14p.read_text(encoding='utf-8')
    )

    original = verified(
        ROOT / a14['output_csv'],
        a14['output_sha256']
    )
    prior = verified(
        ROOT / e20['output_csv'],
        e20['output_sha256']
    )
    assign = verified(
        ROOT / b14['assignment_csv'],
        b14['assignment_csv_sha256']
    )

    raw = read_rows(
        original,
        (
            'cohort', 'loss_unit',
            'loss_fraction', 'replicate',
            'ports_per_proxy_assumed',
            'vehicle_profile_assumed',
            'initial_soc_assumed',
            'reserve_policy',
            'measured_charging_group',
            'power_cap_kw', 'energy_quantile',
            'service_constrained_feasible_pairs'
        ),
        48384
    )

    old_rows = read_rows(
        prior,
        (
            'cohort', 'loss_unit',
            'loss_fraction', 'replicate',
            'vehicle_profile_assumed',
            'initial_soc_assumed',
            'reserve_policy',
            'measured_charging_group',
            'power_cap_kw', 'energy_quantile',
            'protected_two_port_feasible_pairs'
        ),
        24192
    )

    assign_rows = read_rows(
        assign,
        (
            'loss_unit', 'loss_fraction',
            'replicate', 'assumed_ports_per_proxy',
            'station_name', 'assigned',
            'site_position', 'queue_wait_min',
            'roundtrip_km', 'service_finish_min'
        ),
        16968
    )

    bymask = defaultdict(dict)

    for r in assign_rows:
        key = scenario_key(
            r, r['assumed_ports_per_proxy']
        )
        need(
            r['station_name'] not in bymask[key],
            'DUPLICATE_ASSIGNMENT_ROW'
        )
        bymask[key][r['station_name']] = r

    need(
        len(bymask) == 168
        and all(
            len(v) == 101
            for v in bymask.values()
        ),
        'ASSIGNMENT_GRID_CHANGED'
    )

    module = load_module(S14)

    (
        a, b, c, d, routes, baseline,
        measured, assignment_file,
        stress, distance
    ) = module.validated_inputs()

    need(
        Path(assignment_file).resolve() == assign,
        'SOURCE_ASSIGNMENT_CHANGED'
    )

    names, outward, returning = (
        module.load_site_matrix(distance)
    )

    need(
        len(names) == 101
        and outward.shape == (101, 357)
        and returning.shape == (101, 357),
        'ORIGINAL_DISTANCE_DIMENSIONS_CHANGED'
    )

    original_scenarios = module.load_assignments(
        assignment_file,
        stress,
        names,
        outward,
        returning,
        int(d['stress_configurations'])
    )

    energy = module.load_measured_energy(
        measured, b
    )

    missions, splits = module.load_missions(
        routes, names, a
    )

    thresholds = module.build_mission_thresholds(
        missions,
        names,
        a,
        module.load_original_baselines(baseline)
    )

    feasibility = module.precompute_feasibility(
        thresholds,
        outward,
        returning,
        energy
    )

    need(
        len(original_scenarios) == 168
        and len(feasibility) == 288
        and len(missions) == 16480,
        'ORIGINAL_14C_DIMENSIONS_CHANGED'
    )

    # Independent geometry and service-time validation.
    verified_assigned = 0
    max_roundtrip_difference = 0.0
    max_finish_difference = 0.0

    for scenario, rows in sorted(bymask.items()):
        vec = original_scenarios[
            scenario
        ]['site']

        for i, station in enumerate(names):
            r = rows[station]
            on = int(r['assigned'])

            need(
                on == int(vec[i] >= 0),
                '14B_14C_ASSIGNED_MISMATCH'
            )

            if not on:
                continue

            site = int(r['site_position'])
            wait = float(r['queue_wait_min'])
            finish = float(r['service_finish_min'])
            recorded_roundtrip = float(
                r['roundtrip_km']
            )

            roundtrip = float(
                outward[i, site]
                + returning[i, site]
            )

            predicted_finish = (
                roundtrip / KMH * 60.0
                + wait
                + CHARGE
            )

            need(
                site == int(vec[i])
                and wait in WAITS
                and abs(
                    recorded_roundtrip - roundtrip
                ) <= 0.00011
                and abs(
                    predicted_finish - finish
                ) <= 0.00025
                and predicted_finish
                <= LIMIT + 0.00025,
                'KM_TO_MIN_SERVICE_FINISH_REPLAY_FAILED: '
                + repr((
                    scenario,
                    station,
                    roundtrip,
                    predicted_finish,
                    finish
                ))
            )

            verified_assigned += 1

            max_roundtrip_difference = max(
                max_roundtrip_difference,
                abs(
                    roundtrip
                    - recorded_roundtrip
                )
            )
            max_finish_difference = max(
                max_finish_difference,
                abs(
                    predicted_finish
                    - finish
                )
            )

    need(
        verified_assigned > 0,
        'NO_ASSIGNED_STATIONS_REPLAYED'
    )

    print(
        'ORIGINAL_14B_ASSIGNED_SERVICE_FINISH_REPLAY:',
        verified_assigned,
        'MAX_FINISH_ERROR_MIN:',
        max_finish_difference,
        'MAX_ROUNDTRIP_ERROR_KM:',
        max_roundtrip_difference,
        flush=True
    )

    bypair = defaultdict(dict)
    old_protected = {}

    for r in old_rows:
        key = (
            scenario_key(r, 1)[:-1],
            ekey(r)
        )
        need(
            key not in old_protected,
            'DUPLICATE_PREVIOUS_PROTECTED_KEY'
        )
        old_protected[key] = int(
            r['protected_two_port_feasible_pairs']
        )

    for r in raw:
        sc = scenario_key(
            r, r['ports_per_proxy_assumed']
        )
        e = ekey(r)
        pair_key = (sc[:-1], e)

        need(
            sc in original_scenarios
            and e in feasibility,
            'SOURCE_MODEL_KEY_NOT_FOUND'
        )

        cfg = thresholds[e[:3]]

        actual = evaluate(
            original_scenarios[sc]['site'],
            feasibility[e],
            cfg
        )

        expected = (
            int(r['service_constrained_feasible_pairs']),
            int(r['assigned_stations_from_14b']),
            int(r['energy_reachable_assigned_stations']),
            int(r['net_positive_precharge_stations']),
            int(r['no_precharge_feasible_pairs']),
            int(r['real_station_incident_pairs'])
        )

        need(
            actual == expected,
            'ORIGINAL_14C_REPLAY_MISMATCH: '
            + repr((sc, e, actual, expected))
        )

        need(
            sc[-1] not in bypair[pair_key],
            'DUPLICATE_14C_PAIR_KEY'
        )
        bypair[pair_key][sc[-1]] = r

    need(
        len(bypair) == 24192
        and len(old_protected) == 24192
        and all(
            set(x) == {1, 2}
            for x in bypair.values()
        ),
        'PAIR_GRID_CHANGED'
    )

    print(
        'ORIGINAL_14C_EXACT_REPLAY_ROWS:',
        len(raw),
        'MISMATCHES: 0',
        flush=True
    )

    # Recalculate protected allocations with correct units.
    protected = {}
    mask_info = {}

    for key in sorted(
        s for s in original_scenarios
        if s[-1] == 1
    ):
        other = key[:-1] + (2,)

        vec, info = add_protected(
            original_scenarios[key]['site'],
            original_scenarios[other]['site'],
            bymask[key],
            names,
            outward,
            returning
        )

        protected[key[:-1]] = vec
        mask_info[key[:-1]] = info

    need(
        len(protected) == 84,
        'STRUCTURAL_MASKS_CHANGED'
    )

    print(
        'VALID_NEW_ASSIGNMENT_COUNTS_BY_MASK:',
        json.dumps(
            [
                {'mask': list(k), **v}
                for k, v in sorted(mask_info.items())
                if v['newly_assigned']
            ],
            ensure_ascii=False
        ),
        flush=True
    )

    cols = [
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
        'corrected_protected_two_port_feasible_pairs',
        'previous_unit_incorrect_protected_two_port_feasible_pairs',
        'corrected_protected_minus_one',
        'corrected_protected_minus_reoptimized',
        'corrected_minus_old_protected',
        'corrected_protected_newly_assigned_stations',
        'full_survivor_sites_tested',
        'candidate_policy'
    ]

    recs = []
    totals = Counter()
    cohort_stats = defaultdict(Counter)
    joined = defaultdict(dict)

    for (mask, e), arms in sorted(bypair.items()):
        one, two = arms[1], arms[2]
        cfg = thresholds[e[:3]]

        count = evaluate(
            protected[mask],
            feasibility[e],
            cfg
        )[0]

        c1 = int(
            one['service_constrained_feasible_pairs']
        )
        c2 = int(
            two['service_constrained_feasible_pairs']
        )

        old = old_protected[(mask, e)]

        need(
            count >= c1,
            'PROTECTED_MONOTONICITY_BROKEN'
        )

        totals['pairs'] += 1
        totals['corrected_adverse_vs_one'] += int(
            count < c1
        )
        totals['original_adverse_vs_one'] += int(
            c2 < c1
        )
        totals['corrected_beats_reoptimized'] += int(
            count > c2
        )
        totals['corrected_worse_reoptimized'] += int(
            count < c2
        )
        totals['corrected_equals_reoptimized'] += int(
            count == c2
        )
        totals['corrected_differs_old_20e'] += int(
            count != old
        )
        totals['old_20e_overstates_corrected'] += int(
            old > count
        )
        totals['old_20e_understates_corrected'] += int(
            old < count
        )

        group = cohort_stats[e[0]]
        group['pairs'] += 1

        group['corrected_adverse_vs_one'] += int(
            count < c1
        )
        group['original_adverse_vs_one'] += int(
            c2 < c1
        )
        group['corrected_beats_reoptimized'] += int(
            count > c2
        )
        group['corrected_worse_reoptimized'] += int(
            count < c2
        )
        group['corrected_differs_old_20e'] += int(
            count != old
        )

        key = (mask, e[1:])

        need(
            e[0] not in joined[key],
            'COHORT_PAIR_DUPLICATE'
        )
        joined[key][e[0]] = (
            c1, c2, count
        )

        recs.append(dict(zip(cols, [
            e[0],
            one['loss_unit'],
            one['loss_fraction'],
            one['replicate'],
            e[1],
            one['initial_soc_assumed'],
            e[6],
            e[3],
            e[4],
            e[5],
            c1,
            c2,
            count,
            old,
            count - c1,
            count - c2,
            count - old,
            mask_info[mask]['newly_assigned'],
            'NO',
            'PRESERVE_1PORT_ADD_SECOND_PORT_ON_SITES_IN_EITHER_PRIOR_ARM'
        ])))

    need(
        totals['pairs'] == 24192
        and totals['original_adverse_vs_one'] == 184
        and totals['corrected_adverse_vs_one'] == 0,
        'CORRECTED_PAIR_GRID_NOT_AUDITED'
    )

    need(
        len(joined) == 12096
        and all(
            set(v) == {
                'all_2025',
                'holdout_oct_dec'
            }
            for v in joined.values()
        ),
        'COHORT_SPLIT_CHANGED'
    )

    # Recompute training-only policy selection.
    # No holdout outcome used for selection.
    bymask_training = defaultdict(int)
    bymask_profile_training = defaultdict(int)

    for (mask, feature), both in joined.items():
        tr_all = both['all_2025']
        tr_h = both['holdout_oct_dec']

        train_diff = (
            (tr_all[2] - tr_h[2])
            - (tr_all[1] - tr_h[1])
        )

        bymask_training[mask] += train_diff
        bymask_profile_training[
            (mask, feature[0])
        ] += train_diff

    policy_mask = {
        key: (
            'protected'
            if val > 0
            else 'reoptimized'
        )
        for key, val
        in bymask_training.items()
    }

    policy_profile = {
        key: (
            'protected'
            if val > 0
            else 'reoptimized'
        )
        for key, val
        in bymask_profile_training.items()
    }

    hold = Counter()

    for (mask, feature), both in joined.items():
        a, b, c = both['holdout_oct_dec']

        p1 = policy_mask[mask]
        pp = policy_profile[
            (mask, feature[0])
        ]

        chosen = (
            c if p1 == 'protected'
            else b
        )
        chosen_prof = (
            c if pp == 'protected'
            else b
        )

        hold['configs'] += 1
        hold['reoptimized_total'] += b
        hold['corrected_protected_total'] += c
        hold['train_mask_selected_total'] += chosen
        hold['train_mask_profile_selected_total'] += (
            chosen_prof
        )

        hold['reoptimized_adverse'] += int(b < a)
        hold['corrected_protected_adverse'] += int(
            c < a
        )
        hold['train_mask_selected_adverse'] += int(
            chosen < a
        )
        hold['train_mask_profile_selected_adverse'] += int(
            chosen_prof < a
        )

    need(
        hold['configs'] == 12096
        and hold['reoptimized_total'] == 24295259
        and hold['reoptimized_adverse'] == 70
        and hold['corrected_protected_adverse'] == 0,
        'HOLDOUT_ORIGINAL_REPLAY_MISMATCH'
    )

    print(
        'ORIGINAL_VS_UNIT_CORRECTED_20E:',
        json.dumps(dict(totals), sort_keys=True),
        flush=True
    )

    print(
        'RECOMPUTED_TRAIN_MASK_POLICY_COUNTS:',
        dict(Counter(policy_mask.values())),
        flush=True
    )

    print(
        'RECOMPUTED_TRAIN_MASK_PROFILE_POLICY_COUNTS:',
        dict(Counter(policy_profile.values())),
        flush=True
    )

    print(
        'UNIT_CORRECTED_HOLDOUT_POLICY_COMPARISON:',
        json.dumps(dict(hold), sort_keys=True),
        flush=True
    )

    print(
        'UNIT_CORRECTED_COHORT_STATS:',
        json.dumps(
            {
                k: dict(v)
                for k, v in cohort_stats.items()
            },
            sort_keys=True
        ),
        flush=True
    )

    f = io.StringIO(newline='')
    writer = csv.DictWriter(
        f,
        fieldnames=cols,
        lineterminator='\n'
    )
    writer.writeheader()
    writer.writerows(recs)

    state = atomic_once(
        RESULT,
        f.getvalue().encode('utf-8')
    )

    report = {
        'stage': '0.20G',
        'status':
            'LONDON_KM_SERVICE_TIME_CORRECTED_PROTECTED_SECOND_PORT_AND_TRAIN_HOLDOUT_REPLAY_AUDITED',
        'original14c_reproduced_rows': len(raw),
        'original14c_replay_mismatches': 0,
        'original14b_assigned_service_records_checked':
            verified_assigned,
        'maximum_service_finish_replay_error_min':
            max_finish_difference,
        'original_stage20e_audit_sha256': sha(E20),
        'original_stage20f_audit_sha256': sha(F20),
        'stage14b_source_sha256': sha(S14B),
        'stage14c_source_sha256': sha(S14),
        'source14b_assignment_sha256': sha(assign),
        'source14c_results_sha256': sha(original),
        'source_20e_results_sha256': sha(prior),
        'corrected_pair_totals': dict(totals),
        'corrected_holdout_comparison': dict(hold),
        'mask_train_policy_counts':
            dict(Counter(policy_mask.values())),
        'mask_profile_train_policy_counts':
            dict(Counter(policy_profile.values())),
        'cohort_results': {
            k: dict(v)
            for k, v in sorted(
                cohort_stats.items()
            )
        },
        'per_mask_new_assignment_summary': [
            {'mask': list(k), **v}
            for k, v in sorted(
                mask_info.items()
            )
        ],
        'distance_matrix_unit': 'km',
        'new_assignment_service_finish_formula':
            '(outbound_km + returning_km)/30*60 + wait_min + 15',
        'old_20e_20f_protected_findings_superseded_pending_corrected_validation':
            True,
        'candidate_sites_complete_survivor_universe':
            False,
        'candidate_sites_definition':
            'union of assigned sites in original 1 and 2 port arms',
        'corrected_csv':
            str(RESULT.relative_to(ROOT)),
        'corrected_csv_sha256': sha(RESULT),
        'source_files_modified': False,
        'old_results_modified': False,
        'manuscript_modified': False
    }

    aud = atomic_once(
        AUDIT,
        (
            json.dumps(
                report,
                ensure_ascii=False,
                sort_keys=True,
                indent=2
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '========== FINAL STAGE 0.20G ==========',
        flush=True
    )

    print('STATUS:', report['status'])
    print(
        'ORIGINAL_14C_REPLAY_ROWS:',
        len(raw),
        'MISMATCHES: 0'
    )
    print(
        'ORIGINAL_14B_SERVICE_FINISH_RECORDS:',
        verified_assigned
    )
    print(
        'UNIT_CORRECTED_TOTAL_PAIRS:',
        totals['pairs']
    )
    print(
        'UNIT_CORRECTED_ADVERSE:',
        totals['corrected_adverse_vs_one']
    )
    print(
        'UNIT_CORRECTED_NEW_ASSIGNMENTS_TOTAL_OVER_MASKS:',
        sum(
            v['newly_assigned']
            for v in mask_info.values()
        )
    )
    print(
        'CORRECTED_OUTCOME_DIFFERENCES_FROM_20E:',
        totals['corrected_differs_old_20e']
    )
    print(
        'HOLDOUT:',
        json.dumps(dict(hold), sort_keys=True)
    )
    print(
        'CSV:', state,
        'SHA256:', sha(RESULT)
    )
    print(
        'AUDIT:', aud,
        'SHA256:', sha(AUDIT)
    )
    print('FULL_SURVIVOR_POLICY_TESTED: NO')
    print('OBSERVED_FIELD_EFFECT: NOT_ESTIMATED')
    print('ORIGINAL_DATA_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
