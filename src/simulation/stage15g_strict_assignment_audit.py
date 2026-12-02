#!/usr/bin/env python3
"""Stage 15G: strict lexicographic assignment audit."""

import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.optimize import linear_sum_assignment

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'
GRAPH = ROOT / 'data/processed/roads/london/london_roads.sqlite3'

INPUT_AUDITS = {
    '13a': T / 'stage13a_london_mission_energy_envelope.json',
    '13b': T / 'stage13b_empirical_charging_envelopes.json',
    '14b': T / 'stage14b_london_capacity_audit.json',
    '15a': T / 'stage15a_full_london_joint_audit.json',
    '15d': T / 'stage15d_dispatch_routes_audit.json',
    '15e': T / 'stage15e_dispatch_charging_coupled_audit.json',
}

OUTPUT = T / 'stage15g_strict_assignment_comparison.csv'
AUDIT = T / 'stage15g_assignment_optimality_audit.json'

sys.path.insert(0, str(ROOT / 'src/simulation'))

from stage14e_joint_mission_capacity import (
    build_thresholds,
    gains_by_site,
    energy_aware_assignment,
    slot_matrix,
    road_variants,
    site_masks,
    remove_arcs,
    reroute,
)

from stage15e_joint_dispatch_charge import (
    mission_tables,
    read_dispatch,
    disrupted_thresholds,
)

# Maximum 101 services, each finished within 60 minutes.
# A total finish-time difference cannot exceed 6060 minutes.
# Consequently BIG=10000 guarantees integer task gain
# is optimized before total finish time.
BIG = 10000.0
INVALID = 1e12


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def checked(meta, file_key, hash_key):
    path = ROOT / meta[file_key]

    if not path.is_file() or sha(path) != meta[hash_key]:
        raise ValueError('SHA256 mismatch: ' + str(path))

    return path


def rows(path):
    with path.open(
        newline='', encoding='utf-8-sig'
    ) as f:
        yield from csv.DictReader(f)


def write(path, records):
    if not records:
        raise ValueError('Empty output')

    tmp = path.with_name(path.name + '.part')

    try:
        with tmp.open(
            'w', newline='', encoding='utf-8'
        ) as f:
            w = csv.DictWriter(
                f, fieldnames=list(records[0])
            )
            w.writeheader()
            w.writerows(records)

        tmp.replace(path)

    finally:
        tmp.unlink(missing_ok=True)


def strict_assignment(valid, finish, slot_sites, gains):
    n, slots = valid.shape
    selected = np.full(n, -1, dtype=np.int32)

    if slots == 0:
        return selected, 0, 0, 0.0

    slot_gain = gains[:, slot_sites]
    eligible = valid & (slot_gain > 0)

    objective = np.where(
        eligible,
        -BIG * slot_gain.astype(float) + finish,
        INVALID,
    )

    dummy = np.zeros((n, n), dtype=float)

    rr, cc = linear_sum_assignment(
        np.hstack((objective, dummy))
    )

    real = cc < slots
    taken_r, taken_c = rr[real], cc[real]

    if len(taken_r) and not np.all(
        eligible[taken_r, taken_c]
    ):
        raise ValueError(
            'Invalid slot in strict assignment'
        )

    selected[taken_r] = slot_sites[taken_c]

    gain = int(
        slot_gain[taken_r, taken_c].sum()
    )

    total_finish = float(
        finish[taken_r, taken_c].sum()
    )

    return (
        selected,
        int(len(taken_r)),
        gain,
        total_finish,
    )


def weighted_finish(valid, finish, slot_sites, gains):
    n, slots = valid.shape

    if slots == 0:
        return 0.0

    eligible = valid & (
        gains[:, slot_sites] > 0
    )

    cost = np.where(
        eligible,
        -1000.0 * gains[:, slot_sites] + finish,
        2000000.0
    )

    rr, cc = linear_sum_assignment(
        np.hstack((
            cost,
            np.zeros((n, n))
        ))
    )

    real = cc < slots
    taken_r, taken_c = rr[real], cc[real]

    if len(taken_r) and not np.all(
        eligible[taken_r, taken_c]
    ):
        raise ValueError(
            'Weighted assignment invalid'
        )

    return float(
        finish[taken_r, taken_c].sum()
    )


def additional_gain(matrix, assigned):
    idx = np.flatnonzero(assigned >= 0)

    return int(
        matrix[idx, assigned[idx]].sum()
    )


def refkey(r):
    return (
        r['road_case'],
        int(r['road_replicate']),
        round(float(r['site_loss_fraction']), 2),
        int(r['site_replicate']),
        int(r['assumed_ports_per_site']),
        r['vehicle_profile'],
        round(float(r['initial_soc']), 2),
        r['measured_source'],
        r['reserve_policy'],
    )


def main():
    audit = {
        k: json.loads(
            p.read_text(encoding='utf-8')
        )
        for k, p in INPUT_AUDITS.items()
    }

    a, b, c, s15, d15, e15 = (
        audit[k]
        for k in (
            '13a', '13b', '14b',
            '15a', '15d', '15e'
        )
    )

    if (
        s15['status'] !=
        'FULL_101_STATION_JOINT_COUNTERFACTUAL_STRESS_COMPLETED'
        or d15['status'] !=
        'DISPATCH_ROUTE_RECOMPUTATION_VALIDATED'
        or e15['status'] !=
        'FULL_DISPATCH_CHARGING_COUPLING_VERIFIED'
        or sha(INPUT_AUDITS['15a'])
        != e15['source_stage15a_audit_sha256']
        or sha(INPUT_AUDITS['15d'])
        != e15['source_stage15d_audit_sha256']
    ):
        raise ValueError(
            'Upstream audits inconsistent'
        )

    if not (
        s15['station_count'] == 101
        and s15['holdout_pairs'] == 3096
        and e15['scenario_rows'] == 640
    ):
        raise ValueError(
            'Population dimensions changed'
        )

    helper = (
        ROOT / 'src/simulation/'
        'stage14e_joint_mission_capacity.py'
    )

    if sha(helper) != s15['source_stage14e_program_sha256']:
        raise ValueError(
            'Original assignment helper changed'
        )

    matrix_file = checked(
        c, 'station_site_matrix_file',
        'station_site_matrix_sha256'
    )

    routes_file = checked(
        a, 'roundtrip_csv',
        'roundtrip_csv_sha256'
    )

    charge_file = checked(
        b, 'windows_csv',
        'windows_csv_sha256'
    )

    arc_file = checked(
        s15, 'anchors_csv',
        'anchors_sha256'
    )

    old_file = checked(
        e15, 'results_csv',
        'results_sha256'
    )

    prior = {}

    for r in rows(old_file):
        k = refkey(r)

        if k in prior:
            raise ValueError(
                'Duplicate Stage 15E result'
            )

        prior[k] = r

    if len(prior) != 640:
        raise ValueError(
            'Stage 15E result count changed'
        )

    matrix = defaultdict(list)

    for r in rows(matrix_file):
        matrix[r['station_name']].append((
            int(r['charger_road_node_osm_id']),
            float(r['station_to_site_km']) * 1000,
            float(r['site_to_station_km']) * 1000,
        ))

    names = sorted(matrix)

    site_osm = [
        row[0] for row in matrix[names[0]]
    ]

    if (
        len(names) != 101
        or len(site_osm) != 357
        or len(set(site_osm)) != 357
    ):
        raise ValueError(
            'Road nodes not as audited'
        )

    if any(
        [r[0] for r in matrix[name]] != site_osm
        for name in names
    ):
        raise ValueError(
            'Site column order inconsistent'
        )

    ref_out = np.array([
        [r[1] for r in matrix[n]]
        for n in names
    ])

    ref_back = np.array([
        [r[2] for r in matrix[n]]
        for n in names
    ])

    arcs = [
        (
            int(r['source_graph_node_index']),
            int(r['target_graph_node_index'])
        )
        for r in rows(arc_file)
    ]

    if len(arcs) != 101 or len(set(arcs)) != 101:
        raise ValueError(
            'Road closure anchors changed'
        )

    missions, mission_ids = mission_tables(
        routes_file, set(names)
    )

    dispatch, d15_baselines = read_dispatch(
        d15, set(names), mission_ids
    )

    profiles = {
        p['label']: p
        for p in a['profiles']
    }

    old_thresholds = build_thresholds(
        a, names, missions, profiles
    )

    measures = defaultdict(list)

    for r in rows(charge_file):
        name = {
            'EPFL_DC_AC_INPUT': 'EPFL',
            'KIT_LF_AC_PHASE_POWER': 'KIT'
        }.get(r['source'])

        if name is None:
            raise ValueError(
                'Unknown measured source'
            )

        measures[name].append(
            float(r['observed_ac_kwh_cap_50kw'])
        )

    if (
        len(measures['EPFL']) != 1650
        or len(measures['KIT']) != 18
    ):
        raise ValueError(
            'Measured charging session mismatch'
        )

    medians = {
        s: float(np.median(v))
        for s, v in measures.items()
    }

    if any(
        abs(
            medians[s]
            - s15['measured_charge_sources'][s]
        ) > 1e-5
        for s in ('EPFL', 'KIT')
    ):
        raise ValueError(
            'Measured charging energy mismatch'
        )

    sys.path.insert(
        0, str(ROOT / 'src/cities')
    )

    from stage10e_london_incident_pilot import (
        read_db,
        load_graph,
        load_stations
    )

    db = read_db(GRAPH)

    try:
        (
            graph, node_index,
            labels, largest, _
        ) = load_graph(db)

        station_rows = load_stations(
            node_index, labels, largest
        )

    finally:
        db.close()

    lookup = {
        r['name']: int(r['index'])
        for r in station_rows.values()
    }

    if not set(names).issubset(lookup):
        raise ValueError(
            'Station road nodes missing'
        )

    stations = [
        lookup[n] for n in names
    ]

    sites = [
        int(node_index[o])
        for o in site_osm
    ]

    if any(
        int(labels[i]) != int(largest)
        for i in stations + sites
    ):
        raise ValueError(
            'Station/site outside main road SCC'
        )

    out0, back0 = reroute(
        graph, stations, sites
    )

    distance_error = max(
        float(
            np.max(
                np.abs(out0 - ref_out)
            )
        ),
        float(
            np.max(
                np.abs(back0 - ref_back)
            )
        ),
    )

    if distance_error > .02:
        raise ValueError(
            'Road distance provenance mismatch'
        )

    result = []
    old_reproductions = 0
    new_reproductions = 0
    baseline_checks = 0

    for (
        road, fraction, rr,
        lost_arcs, seed
    ) in road_variants(arcs):

        thresholds = disrupted_thresholds(
            names,
            missions,
            mission_ids,
            dispatch[(road, rr)],
            profiles
        )

        for (
            cohort, profile, soc
        ), item in thresholds.items():

            expected = d15_baselines[
                road, rr, cohort, profile, soc
            ]

            if int(item['baseline'].sum()) != expected:
                raise ValueError(
                    'Stage 15D baseline reproduction mismatch'
                )

            baseline_checks += 1

        altered, removed = remove_arcs(
            graph, lost_arcs
        )

        if lost_arcs:
            outward, returning = reroute(
                altered, stations, sites
            )

        else:
            outward, returning = out0, back0

        if (
            np.any(outward + .03 < out0)
            or np.any(returning + .03 < back0)
        ):
            raise ValueError(
                'Road removal shortened a path'
            )

        for (
            loss, lossrep,
            maskseed, keep
        ) in site_masks():

            surviving = np.flatnonzero(keep)

            for ports in (1, 2):
                valid, finish, slot_sites = slot_matrix(
                    outward,
                    returning,
                    surviving,
                    ports
                )

                for pname, soc in (
                    ('scenario_M', .15),
                    ('scenario_H', .25)
                ):
                    old_train = old_thresholds[
                        'train_jan_sep', pname, soc
                    ]

                    old_hold = old_thresholds[
                        'holdout_oct_dec', pname, soc
                    ]

                    new_train = thresholds[
                        'train_jan_sep', pname, soc
                    ]

                    new_hold = thresholds[
                        'holdout_oct_dec', pname, soc
                    ]

                    old_base = int(
                        old_hold['baseline'].sum()
                    )

                    new_base = int(
                        new_hold['baseline'].sum()
                    )

                    for source in ('EPFL', 'KIT'):
                        for policy in (
                            'physical_nonnegative',
                            'reserve_at_every_leg'
                        ):

                            old_g = gains_by_site(
                                old_train,
                                profiles[pname],
                                soc,
                                medians[source],
                                outward,
                                returning,
                                policy
                            )

                            old_h = gains_by_site(
                                old_hold,
                                profiles[pname],
                                soc,
                                medians[source],
                                outward,
                                returning,
                                policy
                            )

                            new_g = gains_by_site(
                                new_train,
                                profiles[pname],
                                soc,
                                medians[source],
                                outward,
                                returning,
                                policy
                            )

                            new_h = gains_by_site(
                                new_hold,
                                profiles[pname],
                                soc,
                                medians[source],
                                outward,
                                returning,
                                policy
                            )

                            (
                                weighted_old,
                                weighted_old_n,
                                weighted_old_gain,
                                _, _
                            ) = energy_aware_assignment(
                                valid, finish, slot_sites, old_g
                            )

                            (
                                weighted_new,
                                weighted_new_n,
                                weighted_new_gain,
                                _, _
                            ) = energy_aware_assignment(
                                valid, finish, slot_sites, new_g
                            )

                            (
                                strict_old,
                                strict_old_n,
                                strict_old_gain,
                                strict_old_time
                            ) = strict_assignment(
                                valid, finish, slot_sites, old_g
                            )

                            (
                                strict_new,
                                strict_new_n,
                                strict_new_gain,
                                strict_new_time
                            ) = strict_assignment(
                                valid, finish, slot_sites, new_g
                            )

                            weighted_old_time = weighted_finish(
                                valid, finish, slot_sites, old_g
                            )

                            weighted_new_time = weighted_finish(
                                valid, finish, slot_sites, new_g
                            )

                            if (
                                strict_old_gain < weighted_old_gain
                                or strict_new_gain < weighted_new_gain
                            ):
                                raise ValueError(
                                    'Strict solver reduced train gain'
                                )

                            if (
                                strict_old_gain == weighted_old_gain
                                and strict_old_time
                                > weighted_old_time + 1e-5
                            ):
                                raise ValueError(
                                    'Strict old tie-break worse'
                                )

                            if (
                                strict_new_gain == weighted_new_gain
                                and strict_new_time
                                > weighted_new_time + 1e-5
                            ):
                                raise ValueError(
                                    'Strict new tie-break worse'
                                )

                            k = (
                                road, rr, loss, lossrep,
                                ports, pname, soc,
                                source, policy
                            )

                            r = prior[k]

                            old_count = (
                                old_base
                                + additional_gain(
                                    old_h, weighted_old
                                )
                            )

                            new_frozen = (
                                new_base
                                + additional_gain(
                                    new_h, weighted_old
                                )
                            )

                            new_count = (
                                new_base
                                + additional_gain(
                                    new_h, weighted_new
                                )
                            )

                            if (
                                int(r['old_nocharge_feasible'])
                                != old_base
                                or int(r['new_nocharge_feasible'])
                                != new_base
                                or int(
                                    r['old_charging_feasible_stage15a']
                                ) != old_count
                                or int(
                                    r['new_charging_feasible_frozen_assignment']
                                ) != new_frozen
                                or int(
                                    r['new_charging_feasible_refitted_train']
                                ) != new_count
                                or int(
                                    r['old_train_selected_sites']
                                ) != weighted_old_n
                                or int(
                                    r['refitted_train_selected_sites']
                                ) != weighted_new_n
                                or int(
                                    r['old_train_gain']
                                ) != weighted_old_gain
                                or int(
                                    r['refitted_new_train_gain']
                                ) != weighted_new_gain
                                or int(r['site_seed']) != maskseed
                                or int(
                                    r['road_arcs_removed']
                                ) != removed
                            ):
                                raise ValueError(
                                    'Stage 15E reproduction mismatch: '
                                    + str(k)
                                )

                            old_reproductions += 1
                            new_reproductions += 1

                            strict_old_count = (
                                old_base
                                + additional_gain(
                                    old_h, strict_old
                                )
                            )

                            strict_new_frozen = (
                                new_base
                                + additional_gain(
                                    new_h, strict_old
                                )
                            )

                            strict_new_count = (
                                new_base
                                + additional_gain(
                                    new_h, strict_new
                                )
                            )

                            if not all(
                                0 <= value <= 3096
                                for value in (
                                    old_count,
                                    new_count,
                                    strict_old_count,
                                    strict_new_frozen,
                                    strict_new_count,
                                )
                            ):
                                raise ValueError(
                                    'Invalid feasible-pair count'
                                )

                            if (
                                loss == 1
                                and any((
                                    strict_old_n,
                                    strict_new_n,
                                    strict_old_gain,
                                    strict_new_gain
                                ))
                            ):
                                raise ValueError(
                                    'Assignment without surviving sites'
                                )

                            result.append({
                                'road_case': road,
                                'road_replicate': rr,
                                'site_loss_fraction': loss,
                                'site_replicate': lossrep,
                                'ports_per_site': ports,
                                'vehicle_profile': pname,
                                'initial_soc_assumed': soc,
                                'measured_source': source,
                                'reserve_policy': policy,
                                'weighted_old_train_gain_pairs':
                                    weighted_old_gain,
                                'strict_old_train_gain_pairs':
                                    strict_old_gain,
                                'strict_old_train_gain_advantage_pairs':
                                    strict_old_gain - weighted_old_gain,
                                'weighted_old_train_selected_stations':
                                    weighted_old_n,
                                'strict_old_train_selected_stations':
                                    strict_old_n,
                                'weighted_old_holdout_pairs':
                                    old_count,
                                'strict_old_holdout_pairs':
                                    strict_old_count,
                                'strict_old_holdout_delta_pairs':
                                    strict_old_count - old_count,
                                'weighted_new_train_gain_pairs':
                                    weighted_new_gain,
                                'strict_new_train_gain_pairs':
                                    strict_new_gain,
                                'strict_new_train_gain_advantage_pairs':
                                    strict_new_gain - weighted_new_gain,
                                'weighted_new_train_selected_stations':
                                    weighted_new_n,
                                'strict_new_train_selected_stations':
                                    strict_new_n,
                                'weighted_new_holdout_pairs':
                                    new_count,
                                'strict_new_holdout_pairs':
                                    strict_new_count,
                                'strict_new_holdout_delta_pairs':
                                    strict_new_count - new_count,
                                'strict_old_assignment_new_routes_holdout_pairs':
                                    strict_new_frozen,
                                'strict_new_routes_refit_vs_strict_old_frozen_pairs':
                                    strict_new_count - strict_new_frozen,
                                'weighted_old_finish_sum_min':
                                    round(weighted_old_time, 6),
                                'strict_old_finish_sum_min':
                                    round(strict_old_time, 6),
                                'weighted_new_finish_sum_min':
                                    round(weighted_new_time, 6),
                                'strict_new_finish_sum_min':
                                    round(strict_new_time, 6),
                                'holdout_used_to_choose_assignment': 0,
                            })

        print(
            '[LIVE] Road case:',
            road,
            'replicate:',
            rr,
            'validated scenarios:',
            len(result),
            flush=True
        )

    if (
        len(result),
        old_reproductions,
        new_reproductions,
        baseline_checks
    ) != (640, 640, 640, 40):
        raise ValueError(
            'Stage 15G dimensions incomplete'
        )

    write(OUTPUT, result)

    report = {
        'stage': '0.15G',
        'status':
            'STRICT_LEXICOGRAPHIC_ASSIGNMENT_AUDIT_COMPLETED',
        'generated_utc':
            datetime.now(timezone.utc).isoformat(),
        'stations': 101,
        'holdout_pairs': 3096,
        'scenario_rows': len(result),
        'stage15e_weighted_reproductions':
            old_reproductions,
        'stage15e_refitted_reproductions':
            new_reproductions,
        'stage15d_nocharge_checks':
            baseline_checks,
        'strict_big_m': BIG,
        'max_total_finish_span_minutes':
            101 * 60,
        'strict_old_train_gain_improved_cases':
            sum(
                r['strict_old_train_gain_advantage_pairs'] > 0
                for r in result
            ),
        'strict_new_train_gain_improved_cases':
            sum(
                r['strict_new_train_gain_advantage_pairs'] > 0
                for r in result
            ),
        'strict_old_holdout_effect_sign_counts':
            dict(Counter(
                'better'
                if r['strict_old_holdout_delta_pairs'] > 0
                else 'worse'
                if r['strict_old_holdout_delta_pairs'] < 0
                else 'same'
                for r in result
            )),
        'strict_new_holdout_effect_sign_counts':
            dict(Counter(
                'better'
                if r['strict_new_holdout_delta_pairs'] > 0
                else 'worse'
                if r['strict_new_holdout_delta_pairs'] < 0
                else 'same'
                for r in result
            )),
        'input_stage15e_audit_sha256':
            sha(INPUT_AUDITS['15e']),
        'input_stage15a_audit_sha256':
            sha(INPUT_AUDITS['15a']),
        'original_graph_distance_error_m':
            distance_error,
        'output_csv':
            str(OUTPUT.relative_to(ROOT)),
        'output_sha256':
            sha(OUTPUT),
        'algorithm_note':
            '10000 exceeds 101*60; integer training gain '
            'is primary, aggregate finish time secondary.',
        'limitations': [
            'Train optimality does not establish holdout superiority.',
            'Optimality applies to fixed assumed charging slots and travel times.',
            'Vehicle profiles and infrastructure failures are hypothetical.',
            'Real electric emergency fleet performance not observed.',
            'Clustered statistical uncertainty not yet calculated.'
        ],
        'previous_results_modified': False,
        'manuscript_modified': False,
    }

    tmp = AUDIT.with_name(
        AUDIT.name + '.part'
    )

    tmp.write_text(
        json.dumps(
            report,
            indent=2,
            ensure_ascii=False
        ) + '\n',
        encoding='utf-8'
    )

    tmp.replace(AUDIT)


if __name__ == '__main__':
    main()
