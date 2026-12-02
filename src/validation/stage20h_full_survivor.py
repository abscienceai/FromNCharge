#!/usr/bin/env python3
"""FromNCharge Stage 0.20H. Full-survivor-site protected second port.

Original Stage14B survivor-site selection is called on verified source data
with its exact deterministic seeds. Old 20G restricted results are reproduced
first. Frozen one-port assignments remain frozen; one additional port at each
surviving model site is allocated to initially unassigned stations only.
Retrospective train (Jan-Sep) choice and Oct-Dec holdout evaluation.
No field fleet/charger outcomes and no causal field-effect claim.
"""
import csv
import hashlib
import importlib.util
import io
import json
import math
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from scipy.optimize import linear_sum_assignment

ROOT = Path('/home/msoylu/alper/FromNCharge').resolve()
T = ROOT / 'results/tables'
G = T / 'stage20g_london_unit_corrected_protected_policy_audit.json'
B = T / 'stage14b_london_capacity_audit.json'
C = T / 'stage14c_energy_capacity_coupling_audit.json'
S14B = ROOT / 'src/simulation/stage14b_london_capacity.py'
S14C = ROOT / 'src/simulation/stage14c_energy_capacity.py'
OUT = T / 'stage20h_london_full_survivor_protected_policy.csv'
MASKOUT = T / 'stage20h_london_full_survivor_mask_summary.csv'
AUDIT = T / 'stage20h_london_full_survivor_protected_audit.json'
LOCKS = {
    G: '1d4d364689328c8dd6fb5460efb875609c906351f30632aedcc5c5145b864b5f',
    C: 'd9f0392e4135d793461d13fddbd0d5fc5ea29a7ad4f42a0528ae0edd3d7c253d',
    S14B: '4ea1e1e643feb7dcfbf62c711ce1ff0e4e48e2a59593982bfd0f57334bbbaa5c',
    S14C: '0769ce92b2b7be6f7e5215cadf6dbf5b254137e353e42aaf18a53d41c4a24359'
}
WAITS = (0.0, 15.0, 30.0, 45.0)
EPS = 1e-9


def need(ok, message):
    if not ok:
        raise RuntimeError(message)


def digest(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(1048576), b''):
            h.update(block)
    return h.hexdigest()


def verified(p, expected):
    p = Path(p).resolve()
    need(p.is_relative_to(ROOT) and p.is_file() and not p.is_symlink(),
         'MISSING_OR_UNSAFE: ' + str(p))
    need(digest(p) == expected, 'SOURCE_HASH_CHANGED: ' + str(p))
    return p


def load(p, required, count):
    with p.open('r', newline='', encoding='utf-8-sig') as f:
        reader = csv.DictReader(f)
        cols = reader.fieldnames or []
        need(cols and len(cols) == len(set(cols)) and set(required) <= set(cols),
             'SCHEMA_CHANGED: ' + str(p) + ' ACTUAL: ' + repr(cols))
        rows = list(reader)
    need(len(rows) == count and all(None not in r and None not in r.values() for r in rows),
         'SOURCE_ROW_COUNT_OR_STRUCTURE_CHANGED: ' + str(p))
    return rows


def import_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    need(spec is not None and spec.loader is not None, 'IMPORT_SPEC_FAILURE: ' + str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def mask(r):
    return (r['loss_unit'], round(float(r['loss_fraction']), 9), int(r['replicate']))


def ekey(r):
    return (r['cohort'], r['vehicle_profile_assumed'], float(r['initial_soc_assumed']),
            r['measured_charging_group'], int(r['power_cap_kw']),
            r['energy_quantile'], r['reserve_policy'])


def feasibility_count(site, result, cfg):
    matrix = result[0]
    indices = np.arange(len(site))
    selected = np.maximum(site, 0)
    feasible = np.where(site >= 0, matrix[indices, selected], cfg['baseline'])
    return int(feasible.sum())


def protected_allocate(one, survivors, names, source_one, outbound_km, returning_km):
    one = np.asarray(one, dtype=np.int32)
    site_list = np.asarray(sorted(set(int(s) for s in survivors)), dtype=np.int32)
    available = set(map(int, site_list))
    need(set(map(int, one[one >= 0])) <= available,
         'ONEPORT_ASSIGNED_SITE_NOT_SURVIVING')

    for i, station in enumerate(names):
        r = source_one[station]
        on = int(r['assigned'])
        need(on == int(one[i] >= 0), '14B_14C_MEMBERSHIP_CHANGED')
        if on:
            need(int(r['site_position']) == int(one[i]) and
                 float(r['queue_wait_min']) in WAITS, 'FROZEN_SITE_WAIT_CHANGED')

    result = one.copy()
    free_stations = np.flatnonzero(one < 0)
    info = {'candidate_site_count': len(site_list),
            'new_assignments': 0, 'max_new_service_finish_min': None}

    if not len(site_list) or not len(free_stations):
        return result, info

    # Add second-port slots at original 15-minute queue starts.
    # Stage14C distances are KILOMETERS, speed 30 km/h.
    slot_site = np.repeat(site_list, len(WAITS))
    slot_wait = np.tile(np.asarray(WAITS, dtype=np.float64), len(site_list))

    finish = ((outbound_km[np.ix_(free_stations, slot_site)]
              + returning_km[np.ix_(free_stations, slot_site)])
              / 30.0 * 60.0 + slot_wait[None, :] + 15.0)

    valid = np.isfinite(finish) & (finish <= 60.0 + EPS)

    nslots = len(slot_site)
    nfree = len(free_stations)
    costs = np.where(valid, finish, 2_000_000.0)
    costs = costs + np.arange(nslots)[None, :] * 1e-10
    costs = np.hstack((costs, np.full((nfree, nfree), 1_000_000.0)))

    ridx, cidx = linear_sum_assignment(costs)
    used = set()
    end_times = []

    for i, j in zip(ridx, cidx):
        if j >= nslots or not valid[i, j]:
            continue

        idx = int(free_stations[i])
        s, wait = int(slot_site[j]), float(slot_wait[j])

        need((s, wait) not in used and one[idx] < 0,
             'PROTECTED_EXTRA_SLOT_COLLISION')

        used.add((s, wait))
        result[idx] = s
        end_times.append(float(finish[i, j]))

    need(np.array_equal(result[one >= 0], one[one >= 0]) and
         all(t <= 60.0 + EPS for t in end_times),
         'FROZEN_ASSIGNMENT_OR_60MIN_CONTRACT_BROKEN')

    info['new_assignments'] = len(end_times)
    info['max_new_service_finish_min'] = max(end_times) if end_times else None
    return result, info


def save_once(path, data):
    if path.exists():
        need(path.read_bytes() == data,
             'REFUSE_NONIDENTICAL_EXISTING_RESULT: ' + str(path))
        return 'IDENTICAL_REUSED'

    tmp = path.with_name(path.name + '.tmp')
    need(not tmp.exists(), 'TEMP_ALREADY_EXISTS: ' + str(tmp))

    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
    return 'CREATED'


def csvbytes(rows):
    need(rows, 'EMPTY_OUTPUT')
    buf = io.StringIO(newline='')
    w = csv.DictWriter(buf, fieldnames=list(rows[0]), lineterminator='\n')
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue().encode('utf-8')


def main():
    print('========== FROMNCHARGE STAGE 0.20H ==========', flush=True)

    for p, expected in LOCKS.items():
        verified(p, expected)

    g, b, c = (
        json.loads(p.read_text(encoding='utf-8'))
        for p in (G, B, C)
    )

    need(
        g['status'] ==
        'LONDON_KM_SERVICE_TIME_CORRECTED_PROTECTED_SECOND_PORT_AND_TRAIN_HOLDOUT_REPLAY_AUDITED'
        and g['original14c_replay_mismatches'] == 0
        and g['corrected_pair_totals']['pairs'] == 24192,
        '20G_SCIENTIFIC_GATE_FAILED'
    )

    verified(B, c['stage14b_audit_sha256'])

    need(b['status'] == 'SIMULTANEOUS_SITE_CAPACITY_STRESS_COMPLETED',
         '14B_STATUS_CHANGED')

    original = verified(ROOT / c['output_csv'], c['output_sha256'])
    assignments = verified(ROOT / b['assignment_csv'], b['assignment_csv_sha256'])
    stress_path = verified(ROOT / b['stress_csv'], b['stress_csv_sha256'])
    prior = verified(ROOT / g['corrected_csv'], g['corrected_csv_sha256'])

    oldrows = load(
        original,
        ('cohort', 'loss_unit', 'loss_fraction', 'replicate',
         'ports_per_proxy_assumed', 'vehicle_profile_assumed',
         'initial_soc_assumed', 'reserve_policy',
         'measured_charging_group', 'power_cap_kw',
         'energy_quantile', 'service_constrained_feasible_pairs'),
        48384
    )

    newrows = load(
        prior,
        ('cohort', 'loss_unit', 'loss_fraction', 'replicate',
         'vehicle_profile_assumed', 'initial_soc_assumed',
         'reserve_policy', 'measured_charging_group',
         'power_cap_kw', 'energy_quantile',
         'corrected_protected_two_port_feasible_pairs'),
        24192
    )

    assignrows = load(
        assignments,
        ('loss_unit', 'loss_fraction', 'replicate',
         'assumed_ports_per_proxy', 'station_name', 'assigned',
         'site_position', 'queue_wait_min'),
        16968
    )

    stressrows = load(
        stress_path,
        ('loss_unit', 'loss_fraction', 'replicate',
         'assumed_ports_per_proxy', 'remaining_proxy_sites',
         'remaining_registry_rows', 'removed_units'),
        168
    )

    old = defaultdict(dict)

    for r in oldrows:
        k = (mask(r), ekey(r))
        port = int(r['ports_per_proxy_assumed'])
        need(port in (1, 2) and port not in old[k],
             'OLD_PAIR_DUPLICATE')
        old[k][port] = int(r['service_constrained_feasible_pairs'])

    need(
        len(old) == 24192 and
        all(set(x) == {1, 2} for x in old.values()),
        'OLD_PORT_PAIR_GRID_CHANGED'
    )

    limited_csv = {}

    for r in newrows:
        key = (mask(r), ekey(r))
        need(key not in limited_csv, 'LIMITED_DUPLICATE')
        limited_csv[key] = int(
            r['corrected_protected_two_port_feasible_pairs']
        )

    need(set(limited_csv) == set(old), '20G_PAIR_KEYS_CHANGED')

    assignment_map = defaultdict(dict)

    for r in assignrows:
        k = (mask(r), int(r['assumed_ports_per_proxy']))
        name = r['station_name']
        need(name not in assignment_map[k], 'ASSIGNMENT_DUPLICATE')
        assignment_map[k][name] = r

    need(
        len(assignment_map) == 168 and
        all(len(a) == 101 for a in assignment_map.values()),
        '14B_ASSIGNMENT_GRID_CHANGED'
    )

    stress = {}

    for r in stressrows:
        k = (mask(r), int(r['assumed_ports_per_proxy']))
        need(k not in stress, 'STRESS_DUPLICATE')
        stress[k] = r

    bmod = import_module(S14B, 'fnc_stage14b_verified')
    cmod = import_module(S14C, 'fnc_stage14c_verified')

    # Reconstruct original Stage14B candidate-site order.
    sys.path.insert(0, str(ROOT / 'src/cities'))
    from stage10e_london_incident_pilot import read_db, load_graph

    db = read_db(bmod.GRAPH)

    try:
        graph, node_index, labels, largest, graph_info = load_graph(db)
        records, site_indices, qc = bmod.load_candidate_sites(
            node_index, labels, largest
        )
    finally:
        db.close()

    need(
        len(site_indices) == 357
        and len(set(site_indices)) == 357
        and len(records) == b['routable_registry_rows'],
        '14B_ORIGINAL_CANDIDATE_SITE_ORDER_CHANGED'
    )

    if 'candidate_qc' in b:
        need(qc == b['candidate_qc'], '14B_CANDIDATE_QC_CHANGED')

    print(
        '14B_CANDIDATES_RECONSTRUCTED:',
        len(records),
        'SITE_POSITIONS:',
        len(site_indices),
        flush=True
    )

    del graph, node_index, labels, largest, graph_info

    (
        a, bx, cx, dx, routes, original_baselines, measured,
        assignment_file, stress_file, distance_file
    ) = cmod.validated_inputs()

    need(
        Path(assignment_file).resolve() == assignments
        and Path(stress_file).resolve() == stress_path,
        '14C_14B_INPUT_LINEAGE_CHANGED'
    )

    names, outward, returning = cmod.load_site_matrix(distance_file)

    need(
        len(names) == 101
        and outward.shape == (101, 357)
        and returning.shape == (101, 357),
        '14C_MATRIX_CHANGED'
    )

    scenarios = cmod.load_assignments(
        assignment_file, stress_file, names,
        outward, returning, int(dx['stress_configurations'])
    )

    energy = cmod.load_measured_energy(measured, bx)
    missions, split_counts = cmod.load_missions(routes, names, a)

    thresholds = cmod.build_mission_thresholds(
        missions, names, a,
        cmod.load_original_baselines(original_baselines)
    )

    feasibility = cmod.precompute_feasibility(
        thresholds, outward, returning, energy
    )

    need(
        len(scenarios) == 168
        and len(feasibility) == 288
        and len(missions) == 16480,
        '14C_ORIGINAL_ARRAY_DIMENSIONS_CHANGED'
    )

    print(
        '14C_MODELS:', len(scenarios),
        'ENERGY_MAPS:', len(feasibility),
        'EVENT_PAIRS:', len(missions),
        flush=True
    )

    limited, full, maskrows = {}, {}, []
    limited_added = full_added = 0
    per_mask = {}

    for mk in sorted({x[:-1] for x in scenarios}):
        k1, k2 = mk + (1,), mk + (2,)

        need(
            k1 in scenarios and k2 in scenarios
            and (mk, 1) in stress and (mk, 2) in stress,
            'MASK_OR_ARM_MISSING'
        )

        ss1, ss2 = stress[(mk, 1)], stress[(mk, 2)]

        need(
            ss1['remaining_proxy_sites'] == ss2['remaining_proxy_sites']
            and ss1['remaining_registry_rows'] == ss2['remaining_registry_rows']
            and ss1['removed_units'] == ss2['removed_units'],
            'SURVIVOR_POLICY_DIFFERS_WITH_PORT_COUNT'
        )

        seed = int(
            bmod.SEED + int(mk[1] * 100) * 1000 + mk[2]
        )

        surviving, removed, remaining_rows = bmod.survivor_sites(
            records, len(site_indices), mk[1], mk[0], seed
        )

        surviving = sorted(set(map(int, surviving)))

        need(
            len(surviving) == int(ss1['remaining_proxy_sites'])
            and int(removed) == int(ss1['removed_units'])
            and int(remaining_rows) == int(ss1['remaining_registry_rows'])
            and all(0 <= s < 357 for s in surviving),
            'ORIGINAL_14B_SURVIVOR_REPLAY_MISMATCH: ' + repr(mk)
        )

        one, two = scenarios[k1]['site'], scenarios[k2]['site']

        restricted_sites = sorted(
            set(map(int, one[one >= 0]))
            | set(map(int, two[two >= 0]))
        )

        need(
            set(restricted_sites) <= set(surviving),
            '14B_ASSIGNED_SITE_NOT_IN_SURVIVOR_MASK: ' + repr(mk)
        )

        psmall, sinfo = protected_allocate(
            one, restricted_sites, names,
            assignment_map[(mk, 1)], outward, returning
        )

        pfull, finfo = protected_allocate(
            one, surviving, names,
            assignment_map[(mk, 1)], outward, returning
        )

        limited[mk], full[mk] = psmall, pfull
        limited_added += sinfo['new_assignments']
        full_added += finfo['new_assignments']
        per_mask[mk] = {'restricted': sinfo, 'full': finfo}

        maskrows.append({
            'loss_unit': mk[0],
            'loss_fraction': f'{mk[1]:.2f}',
            'replicate': mk[2],
            'surviving_sites_reproduced': len(surviving),
            'restricted_candidate_sites': len(restricted_sites),
            'newly_assigned_restricted': sinfo['new_assignments'],
            'newly_assigned_full': finfo['new_assignments'],
            'max_new_finish_full_min':
                finfo['max_new_service_finish_min']
                if finfo['max_new_service_finish_min'] is not None else ''
        })

    need(
        len(full) == 84 and limited_added == 29,
        '20G_RESTRICTED_ALLOCATIONS_CHANGED'
    )

    print(
        'SOURCE_14B_SURVIVOR_MASKS_REPRODUCED:',
        len(full),
        flush=True
    )

    print(
        'RESTRICTED_NEW_ASSIGNMENTS:',
        limited_added,
        'FULL_SURVIVOR_NEW_ASSIGNMENTS:',
        full_added,
        flush=True
    )

    output = []
    totals = Counter()
    by_cohort = defaultdict(Counter)
    paired_cohorts = defaultdict(dict)

    for (mk, e), p in sorted(old.items()):
        cfg = thresholds[e[:3]]
        need(e in feasibility, 'ENERGY_MAP_KEY_MISSING')

        one, two = p[1], p[2]

        small = feasibility_count(
            limited[mk], feasibility[e], cfg
        )

        expanded = feasibility_count(
            full[mk], feasibility[e], cfg
        )

        need(
            small == limited_csv[(mk, e)],
            'EXACT_20G_RESTRICTED_REPLAY_MISMATCH: ' + repr((mk, e))
        )

        need(
            expanded >= one and small >= one,
            'FROZEN_ASSIGNMENT_MONOTONICITY_VIOLATED'
        )

        totals.update({
            'pairs': 1,
            'original_adverse': int(two < one),
            'restricted_above_reoptimized': int(small > two),
            'full_above_reoptimized': int(expanded > two),
            'full_below_reoptimized': int(expanded < two),
            'full_equal_reoptimized': int(expanded == two),
            'full_below_restricted': int(expanded < small),
            'full_above_restricted': int(expanded > small),
            'full_equal_restricted': int(expanded == small),
            'full_adverse': int(expanded < one)
        })

        by_cohort[e[0]].update({
            'pairs': 1,
            'original_adverse': int(two < one),
            'full_above_reoptimized': int(expanded > two),
            'full_below_reoptimized': int(expanded < two),
            'full_above_restricted': int(expanded > small),
            'full_below_restricted': int(expanded < small)
        })

        key = (mk, e[1:])

        need(
            e[0] not in paired_cohorts[key],
            'SPLIT_DUPLICATE'
        )

        paired_cohorts[key][e[0]] = (
            one, two, small, expanded
        )

        output.append({
            'cohort': e[0],
            'loss_unit': mk[0],
            'loss_fraction': f'{mk[1]:.2f}',
            'replicate': mk[2],
            'vehicle_profile_assumed': e[1],
            'initial_soc_assumed': f'{e[2]:.6f}',
            'measured_charging_group': e[3],
            'power_cap_kw': e[4],
            'energy_quantile': e[5],
            'reserve_policy': e[6],
            'one_port_feasible': one,
            'reoptimized_two_port_feasible': two,
            'restricted_protected_two_port_feasible': small,
            'full_survivor_protected_two_port_feasible': expanded,
            'full_minus_reoptimized': expanded - two,
            'full_minus_restricted': expanded - small,
            'surviving_site_candidates':
                per_mask[mk]['full']['candidate_site_count'],
            'full_policy_newly_assigned_stations':
                per_mask[mk]['full']['new_assignments']
        })

    need(
        totals['pairs'] == 24192
        and totals['original_adverse'] == 184
        and totals['full_adverse'] == 0
        and totals['restricted_above_reoptimized'] == 184,
        'OLD_OUTCOME_CONTRASTS_NOT_REPRODUCED'
    )

    need(
        len(paired_cohorts) == 12096
        and all(
            set(p) == {'all_2025', 'holdout_oct_dec'}
            for p in paired_cohorts.values()
        ),
        'COHORTS_NOT_EXACTLY_MATCHED'
    )

    print(
        'FULL_SURVIVOR_VS_RESTRICTED_AND_REOPTIMIZED:',
        json.dumps(dict(totals), sort_keys=True),
        flush=True
    )

    # Train-only policy selection. Holdout is not used for selection.
    score_mask, score_profile = Counter(), Counter()

    for (mk, feat), both in paired_cohorts.items():
        a = both['all_2025']
        h = both['holdout_oct_dec']

        need(
            all(a[i] >= h[i] for i in range(4)),
            'HOLDOUT_EXCEEDS_ALL_YEAR_OUTCOME'
        )

        delta_train = (
            (a[3] - h[3]) - (a[1] - h[1])
        )

        score_mask[mk] += delta_train
        score_profile[(mk, feat[0])] += delta_train

    select_mask = {
        mk: 'full' if score > 0 else 'reoptimized'
        for mk, score in score_mask.items()
    }

    select_profile = {
        k: 'full' if score > 0 else 'reoptimized'
        for k, score in score_profile.items()
    }

    need(
        len(select_mask) == 84
        and len(select_profile) == 252,
        'TRAIN_POLICY_SELECTION_GRID_CHANGED'
    )

    hold = Counter()

    for (mk, feat), both in paired_cohorts.items():
        one, reopt, limited_out, full_out = both['holdout_oct_dec']

        mask_choice = (
            full_out if select_mask[mk] == 'full' else reopt
        )

        profile_choice = (
            full_out
            if select_profile[(mk, feat[0])] == 'full'
            else reopt
        )

        outcomes = {
            'one': one,
            'reoptimized': reopt,
            'limited': limited_out,
            'full': full_out,
            'train_mask': mask_choice,
            'train_mask_profile': profile_choice
        }

        hold['configs'] += 1

        for policy, number in outcomes.items():
            hold[policy + '_score_sum'] += number
            hold[policy + '_adverse'] += int(number < one)
            hold[policy + '_improved'] += int(number > one)

    need(
        hold['configs'] == 12096
        and hold['reoptimized_score_sum'] == 24295259
        and hold['reoptimized_adverse'] == 70
        and hold['limited_score_sum'] == 24262619,
        '20G_HOLDOUT_REPLAY_MISMATCH'
    )

    print(
        'TRAIN_SELECTED_MASK_POLICIES:',
        dict(Counter(select_mask.values())),
        flush=True
    )

    print(
        'TRAIN_SELECTED_MASK_PROFILE_POLICIES:',
        dict(Counter(select_profile.values())),
        flush=True
    )

    print(
        'FULL_SURVIVOR_HOLDOUT_POLICY_COMPARISON:',
        json.dumps(dict(hold), sort_keys=True),
        flush=True
    )

    print(
        'FULL_SURVIVOR_COHORT_RESULTS:',
        json.dumps(
            {k: dict(v) for k, v in sorted(by_cohort.items())},
            sort_keys=True
        ),
        flush=True
    )

    state_result = save_once(OUT, csvbytes(output))
    state_masks = save_once(MASKOUT, csvbytes(maskrows))

    audit = {
        'stage': '0.20H',
        'status':
            'LONDON_FULL_14B_SURVIVOR_SITE_PROTECTED_POLICY_AND_TRAIN_HOLDOUT_AUDITED',
        'source20g_sha256': digest(G),
        'source14b_audit_sha256': digest(B),
        'source14c_audit_sha256': digest(C),
        'source14b_code_sha256': digest(S14B),
        'source14c_code_sha256': digest(S14C),
        'source14b_stress_sha256': digest(stress_path),
        'source14b_assignment_sha256': digest(assignments),
        'source14c_results_sha256': digest(original),
        'source20g_result_sha256': digest(prior),
        'full_survivor_masks_exactly_reconstructed': len(full),
        'full_survivor_candidates_from_original_14b': True,
        'restricted_policy_exact_replay_rows': len(output),
        'restricted_new_assignments_over_masks': limited_added,
        'full_survivor_new_assignments_over_masks': full_added,
        'all_paired_repeated_configuration_metrics': dict(totals),
        'cohort_repeated_configuration_metrics': {
            k: dict(v) for k, v in sorted(by_cohort.items())
        },
        'holdout_repeated_configuration_metrics': dict(hold),
        'train_selected_mask_policies':
            dict(Counter(select_mask.values())),
        'train_selected_mask_profile_policies':
            dict(Counter(select_profile.values())),
        'distance_unit': 'km',
        'service_time_limit_min': 60,
        'base_one_port_station_site_wait_allocations_frozen': True,
        'full_survivor_candidate_sites_are_modelled_road_nodes_not_verified_live_chargers':
            True,
        'train_only_selection_uses_holdout_outcomes': False,
        'repeated_configurations_independent_field_missions': False,
        'observed_charger_queue_or_emergency_ev_field_outcomes': False,
        'output_csv': str(OUT.relative_to(ROOT)),
        'output_sha256': digest(OUT),
        'mask_csv': str(MASKOUT.relative_to(ROOT)),
        'mask_sha256': digest(MASKOUT),
        'previous_results_modified': False,
        'raw_data_modified': False,
        'manuscript_modified': False
    }

    state_audit = save_once(
        AUDIT,
        (
            json.dumps(
                audit,
                sort_keys=True,
                ensure_ascii=False,
                indent=2
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '========== FINAL STAGE 0.20H ==========',
        flush=True
    )

    print('STATUS:', audit['status'])
    print(
        'RESTRICTED_REPLAY_ROWS:',
        len(output),
        'MISMATCHES: 0'
    )
    print('FULL_SURVIVOR_NEW_ASSIGNMENTS:', full_added)

    print(
        'HOLDOUT_REOPTIMIZED:',
        hold['reoptimized_score_sum'],
        'ADVERSE:',
        hold['reoptimized_adverse']
    )

    print(
        'HOLDOUT_FULL_SURVIVOR_PROTECTED:',
        hold['full_score_sum'],
        'ADVERSE:',
        hold['full_adverse']
    )

    print(
        'HOLDOUT_TRAIN_SELECTED_MASK_PROFILE:',
        hold['train_mask_profile_score_sum'],
        'ADVERSE:',
        hold['train_mask_profile_adverse']
    )

    print('RESULT_CSV:', state_result, 'SHA256:', digest(OUT))
    print('MASK_CSV:', state_masks, 'SHA256:', digest(MASKOUT))
    print('AUDIT:', state_audit, 'SHA256:', digest(AUDIT))
    print('FIELD_EFFECT_OBSERVED: NO')
    print('RAW_DATA_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========', flush=True)


if __name__ == '__main__':
    main()
