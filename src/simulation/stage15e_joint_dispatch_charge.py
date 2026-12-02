#!/usr/bin/env python3
"""15E: Frozen/refitted charging assignments with disrupted dispatch.

Historical fire demand: 2025 London.
Charger location proxies: unverified 2026 inventory.
Road closures, charging service and vehicle profiles: hypothetical.
"""

import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'
GRAPH = ROOT / 'data/processed/roads/london/london_roads.sqlite3'

A13 = T / 'stage13a_london_mission_energy_envelope.json'
B13 = T / 'stage13b_empirical_charging_envelopes.json'
B14 = T / 'stage14b_london_capacity_audit.json'
A15 = T / 'stage15a_full_london_joint_audit.json'
D15 = T / 'stage15d_dispatch_routes_audit.json'

OUT = T / 'stage15e_dispatch_charging_coupled.csv'
AUDIT = T / 'stage15e_dispatch_charging_coupled_audit.json'

VEHICLES = (
    ('scenario_M', 0.15),
    ('scenario_H', 0.25)
)

CHECK_VEHICLES = (
    ('scenario_M', 0.15),
    ('scenario_M', 0.20),
    ('scenario_H', 0.20),
    ('scenario_H', 0.25)
)

SOURCES = ('EPFL', 'KIT')

POLICIES = (
    'physical_nonnegative',
    'reserve_at_every_leg'
)

COHORTS = (
    ('train', 'train_jan_sep'),
    ('holdout', 'holdout_oct_dec')
)

EPS = 1e-8

sys.path.insert(
    0, str(ROOT / 'src/simulation')
)

from stage14e_joint_mission_capacity import (
    build_thresholds,
    gains_by_site,
    energy_aware_assignment,
    slot_matrix,
    capacity_only,
    road_variants,
    site_masks,
    remove_arcs,
    reroute
)


def sha(path):
    h = hashlib.sha256()

    with path.open('rb') as f:
        for block in iter(
            lambda: f.read(1048576), b''
        ):
            h.update(block)

    return h.hexdigest()


def source(meta, file_field, hash_field):
    path = ROOT / meta[file_field]

    if (
        not path.is_file()
        or sha(path) != meta[hash_field]
    ):
        raise ValueError(
            'Source provenance mismatch: ' + str(path)
        )

    return path


def read(path):
    with path.open(
        'r',
        encoding='utf-8-sig',
        newline=''
    ) as f:
        yield from csv.DictReader(f)


def write(path, records):
    if not records:
        raise ValueError('No result rows')

    temp = Path(str(path) + '.part')

    try:
        with temp.open(
            'w',
            encoding='utf-8',
            newline=''
        ) as f:
            w = csv.DictWriter(
                f,
                fieldnames=list(records[0])
            )
            w.writeheader()
            w.writerows(records)

        temp.replace(path)

    finally:
        temp.unlink(missing_ok=True)


def mission_tables(route_file, names):
    tasks = defaultdict(list)
    ids = defaultdict(list)
    counts = Counter()
    seen = set()

    for r in read(route_file):
        name = r['station_name']
        incident = r['incident_number']
        split = r['split']

        if (
            name not in names
            or split not in ('train', 'holdout')
        ):
            raise ValueError(
                'Unknown mission station/split'
            )

        k = (name, incident)

        if k in seen:
            raise ValueError(
                'Repeated station-incident key'
            )

        seen.add(k)

        tasks[name].append((
            split,
            float(r['roundtrip_distance_m']) / 1000,
            float(r['return_distance_m']) / 1000,
            float(r['observed_outbound_travel_s'])
        ))

        ids[name].append((incident, split))
        counts[split] += 1

    if (
        len(seen) != 16480
        or counts != Counter({
            'train': 13384,
            'holdout': 3096
        })
    ):
        raise ValueError(
            '2025 task cohort mismatch'
        )

    return tasks, ids


def read_dispatch(d, names, ids):
    detail_file = source(
        d, 'details_csv', 'details_sha256'
    )

    summary_file = source(
        d, 'summary_csv', 'summary_sha256'
    )

    details = defaultdict(dict)

    for r in read(detail_file):
        case = (
            r['road_case'],
            int(r['road_replicate'])
        )

        k = (
            r['station_name'],
            r['incident_number']
        )

        if (
            r['station_name'] not in names
            or k in details[case]
        ):
            raise ValueError(
                'Duplicate or unknown 15D route'
            )

        if r['cohort'] not in (
            'train', 'holdout'
        ):
            raise ValueError(
                'Unexpected 15D cohort'
            )

        active = (
            int(r['path_reachable_after_loss']) == 1
        )

        details[case][k] = (
            r['cohort'],
            active,
            float(
                r['new_mission_time_seconds_assumed']
            ) if active else float('inf'),
            float(
                r['extra_roundtrip_m']
            ) if active else float('inf')
        )

    if (
        len(details) != 5
        or any(
            len(v) != 16480
            for v in details.values()
        )
    ):
        raise ValueError(
            '15D route records incomplete'
        )

    reference = {}

    for r in read(summary_file):
        k = (
            r['road_case'],
            int(r['road_replicate']),
            r['cohort'],
            r['vehicle_profile'],
            round(float(r['starting_soc']), 2)
        )

        if k in reference:
            raise ValueError(
                'Duplicate 15D summary'
            )

        reference[k] = int(
            r['disrupted_no_charge_feasible_pairs']
        )

    if len(reference) != 40:
        raise ValueError(
            '15D summary incomplete'
        )

    for case, values in details.items():
        for name in names:
            for incident, split in ids[name]:
                if (
                    (name, incident) not in values
                    or values[name, incident][0] != split
                ):
                    raise ValueError(
                        'Mission identity mismatch'
                    )

    return details, reference


def disrupted_thresholds(
    names, mission_data, mission_ids,
    detail, profiles
):
    result = {}

    for profile_name in (
        'scenario_M', 'scenario_H'
    ):
        p = profiles[profile_name]

        battery = float(p['battery_kwh'])
        traction = float(
            p['traction_kwh_per_km']
        )

        reserve = (
            battery
            * float(
                p['arrival_reserve_fraction']
            )
        )

        auxiliary = (
            float(p['scene_aux_kw']) * 0.5
        )

        for split, cohort in COHORTS:
            thresholds = []
            denominator = 0

            for name in names:
                values = []

                for task, (
                    incident,
                    own_split
                ) in zip(
                    mission_data[name],
                    mission_ids[name]
                ):
                    if task[0] != own_split:
                        raise ValueError(
                            'Mission alignment mismatch'
                        )

                    if own_split != split:
                        continue

                    denominator += 1

                    (
                        _,
                        active,
                        new_time,
                        extra_m
                    ) = detail[name, incident]

                    if (
                        active
                        and new_time <= 7200 + EPS
                    ):
                        new_km = (
                            task[1]
                            + extra_m / 1000
                        )

                        values.append(
                            new_km * traction
                            + auxiliary
                            + reserve
                        )

                thresholds.append(
                    np.sort(
                        np.asarray(
                            values,
                            dtype=float
                        )
                    )
                )

            expected = (
                13384 if split == 'train'
                else 3096
            )

            if denominator != expected:
                raise ValueError(
                    'Disrupted cohort changed'
                )

            for pname, soc in CHECK_VEHICLES:
                if pname != profile_name:
                    continue

                initial = battery * soc

                baseline = np.array([
                    np.searchsorted(
                        v,
                        initial + EPS,
                        side='right'
                    )
                    for v in thresholds
                ], dtype=np.int32)

                result[
                    (cohort, profile_name, soc)
                ] = {
                    'thresholds': thresholds,
                    'baseline': baseline,
                    'total_tasks': denominator
                }

    return result


def stage15a_index(meta):
    path = source(
        meta, 'results_csv', 'results_sha256'
    )

    index = {}

    for r in read(path):
        k = (
            r['road_case'],
            int(r['road_replicate']),
            float(r['charger_site_loss']),
            int(r['site_replicate']),
            int(r['ports_per_site_assumed']),
            r['vehicle_profile'],
            round(float(r['starting_soc']), 2),
            r['measured_source'],
            r['reserve_policy']
        )

        if k in index:
            raise ValueError(
                'Duplicate Stage15A scenario'
            )

        index[k] = r

    if len(index) != 640:
        raise ValueError(
            'Stage15A scenarios incomplete'
        )

    return index


def main():
    a, b, c, a15, d = [
        json.loads(
            p.read_text(encoding='utf-8')
        )
        for p in (
            A13, B13, B14, A15, D15
        )
    ]

    if (
        a['status'] !=
        'COUNTERFACTUAL_ENERGY_ENVELOPE_COMPUTED'
        or a15['status'] !=
        'FULL_101_STATION_JOINT_COUNTERFACTUAL_STRESS_COMPLETED'
        or d['status'] !=
        'DISPATCH_ROUTE_RECOMPUTATION_VALIDATED'
    ):
        raise ValueError(
            'Previous research stage incomplete'
        )

    if sha(A15) != d['source_stage15a_sha256']:
        raise ValueError(
            'Stage15D/15A audit chain mismatch'
        )

    helper = (
        ROOT / 'src/simulation/'
        'stage14e_joint_mission_capacity.py'
    )

    if (
        sha(helper)
        != a15['source_stage14e_program_sha256']
    ):
        raise ValueError(
            'Stage14E helper changed'
        )

    if (
        d['real_station_incident_pairs'] != 16480
        or d['holdout_pairs'] != 3096
        or d['pair_diagnostic_rows'] != 82400
        or d[
            'mission_feasibility_summary_rows'
        ] != 40
    ):
        raise ValueError(
            'Stage15D cohort audit changed'
        )

    matrix_file = source(
        c,
        'station_site_matrix_file',
        'station_site_matrix_sha256'
    )

    route_file = source(
        a,
        'roundtrip_csv',
        'roundtrip_csv_sha256'
    )

    charge_file = source(
        b,
        'windows_csv',
        'windows_csv_sha256'
    )

    anchor_file = source(
        a15,
        'anchors_csv',
        'anchors_sha256'
    )

    old_index = stage15a_index(a15)

    matrix = defaultdict(list)

    for r in read(matrix_file):
        matrix[
            r['station_name']
        ].append((
            int(
                r['charger_road_node_osm_id']
            ),
            float(
                r['station_to_site_km']
            ) * 1000,
            float(
                r['site_to_station_km']
            ) * 1000
        ))

    names = sorted(matrix)

    sites_osm = [
        x[0]
        for x in matrix[names[0]]
    ]

    if (
        len(names) != 101
        or len(sites_osm) != 357
        or len(set(sites_osm)) != 357
    ):
        raise ValueError(
            'Station/site dimensions changed'
        )

    if any(
        [x[0] for x in matrix[name]]
        != sites_osm
        for name in names
    ):
        raise ValueError(
            'Inconsistent charger site ordering'
        )

    ref_out = np.array([
        [x[1] for x in matrix[name]]
        for name in names
    ])

    ref_back = np.array([
        [x[2] for x in matrix[name]]
        for name in names
    ])

    anchor_rows = list(
        read(anchor_file)
    )

    arcs = [
        (
            int(x['source_graph_node_index']),
            int(x['target_graph_node_index'])
        )
        for x in anchor_rows
    ]

    if (
        len(arcs) != 101
        or len(set(arcs)) != 101
    ):
        raise ValueError(
            'Target road arc population changed'
        )

    missions, mission_ids = mission_tables(
        route_file, set(names)
    )

    details, d15_references = read_dispatch(
        d, set(names), mission_ids
    )

    profiles = {
        x['label']: x
        for x in a['profiles']
    }

    original_thresholds = build_thresholds(
        a, names, missions, profiles
    )

    ac = defaultdict(list)

    for r in read(charge_file):
        s = {
            'EPFL_DC_AC_INPUT': 'EPFL',
            'KIT_LF_AC_PHASE_POWER': 'KIT'
        }.get(r['source'])

        if s is None:
            raise ValueError(
                'Unexpected measured EV source'
            )

        ac[s].append(
            float(
                r['observed_ac_kwh_cap_50kw']
            )
        )

    if (
        len(ac['EPFL']) != 1650
        or len(ac['KIT']) != 18
    ):
        raise ValueError(
            'Measured charging population changed'
        )

    medians = {
        s: float(np.median(v))
        for s, v in ac.items()
    }

    if any(
        abs(
            medians[s]
            - a15['measured_charge_sources'][s]
        ) > 1e-5
        for s in SOURCES
    ):
        raise ValueError(
            'Charging median mismatch'
        )

    print(
        '[LIVE] Verified source SHA256 values '
        'and all dispatch-pair identities',
        flush=True
    )

    sys.path.insert(
        0, str(ROOT / 'src/cities')
    )

    from stage10e_london_incident_pilot import (
        read_db, load_graph, load_stations
    )

    db = read_db(GRAPH)

    try:
        (
            graph,
            node_index,
            labels,
            largest,
            info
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
            'Station absent from road graph'
        )

    stations = [
        lookup[n]
        for n in names
    ]

    sites = [
        int(node_index[o])
        for o in sites_osm
    ]

    if any(
        int(labels[i]) != int(largest)
        for i in stations + sites
    ):
        raise ValueError(
            'Station/site outside largest SCC'
        )

    o0, r0 = reroute(
        graph, stations, sites
    )

    max_error = max(
        float(
            np.max(
                np.abs(o0 - ref_out)
            )
        ),
        float(
            np.max(
                np.abs(r0 - ref_back)
            )
        )
    )

    if max_error > 0.02:
        raise ValueError(
            'Original road matrix mismatch'
        )

    output = []
    exact_checks = 0
    baseline_checks = 0

    for step, (
        road,
        fraction,
        road_rep,
        lost_arcs,
        road_seed
    ) in enumerate(
        road_variants(arcs), 1
    ):
        route_key = (
            road, road_rep
        )

        if route_key not in details:
            raise ValueError(
                'Stage15D road variant mismatch'
            )

        new_thresholds = disrupted_thresholds(
            names,
            missions,
            mission_ids,
            details[route_key],
            profiles
        )

        for (
            cohort,
            profile,
            soc
        ), item in new_thresholds.items():
            expected = d15_references[
                road,
                road_rep,
                cohort,
                profile,
                soc
            ]

            if int(
                item['baseline'].sum()
            ) != expected:
                raise ValueError(
                    'Stage15D no-charge baseline mismatch: '
                    + str((
                        road, road_rep,
                        cohort, profile, soc
                    ))
                )

            baseline_checks += 1

        altered, n_arcs = remove_arcs(
            graph, lost_arcs
        )

        if lost_arcs:
            outward, returning = reroute(
                altered, stations, sites
            )
        else:
            outward, returning = o0, r0

        if (
            np.any(outward + 0.03 < o0)
            or np.any(returning + 0.03 < r0)
        ):
            raise ValueError(
                'Road removal shortened charger trips'
            )

        for (
            site_loss,
            site_rep,
            site_seed,
            keep
        ) in site_masks():

            surviving = np.flatnonzero(
                keep
            )

            for ports in (1, 2):
                (
                    valid,
                    finish,
                    slot_sites
                ) = slot_matrix(
                    outward,
                    returning,
                    surviving,
                    ports
                )

                capacity = capacity_only(
                    valid, finish
                )

                for pname, soc in VEHICLES:
                    old_train = original_thresholds[
                        'train_jan_sep', pname, soc
                    ]

                    old_hold = original_thresholds[
                        'holdout_oct_dec', pname, soc
                    ]

                    new_train = new_thresholds[
                        'train_jan_sep', pname, soc
                    ]

                    new_hold = new_thresholds[
                        'holdout_oct_dec', pname, soc
                    ]

                    old_base = int(
                        old_hold['baseline'].sum()
                    )

                    new_base = int(
                        new_hold['baseline'].sum()
                    )

                    for s in SOURCES:
                        for policy in POLICIES:

                            train_old_gain = gains_by_site(
                                old_train,
                                profiles[pname],
                                soc,
                                medians[s],
                                outward,
                                returning,
                                policy
                            )

                            test_old_gain = gains_by_site(
                                old_hold,
                                profiles[pname],
                                soc,
                                medians[s],
                                outward,
                                returning,
                                policy
                            )

                            train_new_gain = gains_by_site(
                                new_train,
                                profiles[pname],
                                soc,
                                medians[s],
                                outward,
                                returning,
                                policy
                            )

                            test_new_gain = gains_by_site(
                                new_hold,
                                profiles[pname],
                                soc,
                                medians[s],
                                outward,
                                returning,
                                policy
                            )

                            (
                                old_sites,
                                old_used,
                                old_train_gain,
                                _,
                                _
                            ) = energy_aware_assignment(
                                valid,
                                finish,
                                slot_sites,
                                train_old_gain
                            )

                            idx_old = np.flatnonzero(
                                old_sites >= 0
                            )

                            old_hgain = int(
                                test_old_gain[
                                    idx_old,
                                    old_sites[idx_old]
                                ].sum()
                            )

                            new_hgain_frozen = int(
                                test_new_gain[
                                    idx_old,
                                    old_sites[idx_old]
                                ].sum()
                            )

                            new_train_gain_frozen = int(
                                train_new_gain[
                                    idx_old,
                                    old_sites[idx_old]
                                ].sum()
                            )

                            (
                                new_sites,
                                new_used,
                                new_train_gain,
                                _,
                                _
                            ) = energy_aware_assignment(
                                valid,
                                finish,
                                slot_sites,
                                train_new_gain
                            )

                            idx_new = np.flatnonzero(
                                new_sites >= 0
                            )

                            new_hgain_refit = int(
                                test_new_gain[
                                    idx_new,
                                    new_sites[idx_new]
                                ].sum()
                            )

                            k = (
                                road, road_rep,
                                site_loss, site_rep,
                                ports, pname, soc,
                                s, policy
                            )

                            old = old_index[k]

                            expected_old = (
                                int(
                                    old[
                                        'holdout_no_charge_feasible_pairs'
                                    ]
                                ),
                                int(
                                    old[
                                        'holdout_feasible_pairs'
                                    ]
                                ),
                                int(
                                    old[
                                        'train_gain_mission_pairs'
                                    ]
                                ),
                                int(
                                    old[
                                        'train_optimized_useful_charging_stations'
                                    ]
                                ),
                                int(
                                    old[
                                        'service_possible_stations'
                                    ]
                                ),
                                int(old['site_seed']),
                                int(
                                    old[
                                        'directed_graph_arcs_removed'
                                    ]
                                )
                            )

                            observed_old = (
                                old_base,
                                old_base + old_hgain,
                                old_train_gain,
                                old_used,
                                capacity,
                                site_seed,
                                n_arcs
                            )

                            if observed_old != expected_old:
                                raise ValueError(
                                    'Stage15A reproduction failed: '
                                    + str(k)
                                    + ' observed '
                                    + str(observed_old)
                                    + ' expected '
                                    + str(expected_old)
                                )

                            exact_checks += 1

                            old_feas = (
                                old_base + old_hgain
                            )

                            new_frozen = (
                                new_base
                                + new_hgain_frozen
                            )

                            new_refit = (
                                new_base
                                + new_hgain_refit
                            )

                            if not (
                                0 <= new_frozen
                                <= old_feas <= 3096
                                and 0 <= new_refit <= 3096
                            ):
                                raise ValueError(
                                    'Frozen assignment feasibility ordering failed'
                                )

                            if not (
                                0 <= new_train_gain_frozen <= 13384
                                and 0 <= new_train_gain <= 13384
                            ):
                                raise ValueError(
                                    'Invalid train gain'
                                )

                            if (
                                old_used > capacity
                                or new_used > capacity
                            ):
                                raise ValueError(
                                    'Charging assignments exceed capacity'
                                )

                            if (
                                site_loss == 1.0
                                and (
                                    new_frozen != new_base
                                    or new_refit != new_base
                                )
                            ):
                                raise ValueError(
                                    'Charging gain with no surviving sites'
                                )

                            if (
                                road == 'intact'
                                and (
                                    new_frozen != old_feas
                                    or new_refit != old_feas
                                )
                            ):
                                raise ValueError(
                                    'Intact road must reproduce Stage15A'
                                )

                            output.append({
                                'road_case': road,
                                'road_replicate': road_rep,
                                'road_arcs_removed': n_arcs,
                                'site_loss_fraction': site_loss,
                                'site_replicate': site_rep,
                                'site_seed': site_seed,
                                'surviving_site_proxies':
                                    len(surviving),
                                'assumed_ports_per_site': ports,
                                'vehicle_profile': pname,
                                'initial_soc': soc,
                                'measured_source': s,
                                'median_ac_15min_kwh':
                                    round(medians[s], 6),
                                'reserve_policy': policy,
                                'holdout_pairs': 3096,
                                'old_nocharge_feasible': old_base,
                                'new_nocharge_feasible': new_base,
                                'old_charging_feasible_stage15a':
                                    old_feas,
                                'new_charging_feasible_frozen_assignment':
                                    new_frozen,
                                'new_charging_feasible_refitted_train':
                                    new_refit,
                                'new_nocharge_fraction':
                                    round(new_base / 3096, 6),
                                'old_charging_fraction':
                                    round(old_feas / 3096, 6),
                                'new_charging_frozen_fraction':
                                    round(new_frozen / 3096, 6),
                                'new_charging_refitted_fraction':
                                    round(new_refit / 3096, 6),
                                'mission_route_effect_frozen_pp':
                                    round(
                                        100 * (
                                            new_frozen - old_feas
                                        ) / 3096,
                                        6
                                    ),
                                'train_refitting_holdout_effect_pp':
                                    round(
                                        100 * (
                                            new_refit - new_frozen
                                        ) / 3096,
                                        6
                                    ),
                                'old_train_selected_sites': old_used,
                                'refitted_train_selected_sites':
                                    new_used,
                                'old_train_gain': old_train_gain,
                                'frozen_assignment_new_train_gain':
                                    new_train_gain_frozen,
                                'refitted_new_train_gain':
                                    new_train_gain,
                                'holdout_used_in_assignment': 0,
                                'actual_outages_observed': 0
                            })

        print(
            '[LIVE] 15E road variant',
            f'{step}/5',
            road,
            'rep',
            road_rep,
            'results:',
            len(output),
            flush=True
        )

    if (
        exact_checks != 640
        or baseline_checks != 40
        or len(output) != 640
    ):
        raise ValueError(
            'Audit dimensions failed'
        )

    write(OUT, output)

    audit = {
        'stage': '0.15E',
        'status':
            'FULL_DISPATCH_CHARGING_COUPLING_VERIFIED',
        'created_utc':
            datetime.now(timezone.utc).isoformat(),
        'stations': 101,
        'observed_station_incident_pairs': 16480,
        'holdout_station_incident_pairs': 3096,
        'train_station_incident_pairs': 13384,
        'road_cases': 5,
        'site_loss_masks': 8,
        'scenario_rows': len(output),
        'original_stage15a_exact_reproductions':
            exact_checks,
        'stage15d_nocharge_reference_checks':
            baseline_checks,
        'source_stage15a_audit_sha256':
            sha(A15),
        'source_stage15d_audit_sha256':
            sha(D15),
        'road_matrix_max_error_metres':
            max_error,
        'results_csv':
            str(OUT.relative_to(ROOT)),
        'results_sha256': sha(OUT),
        'model_conditions': [
            'Historical 2025 dispatch baseline '
            'with modeled detour time.',
            '2026 unverified charger location proxies.',
            'Train-only pre-event charger assignment; '
            'frozen and refitted variants.',
            'Hypothetical simultaneous charging requests, '
            'service slots, battery reserves.',
            'EPFL/KIT passenger EV energy transferred '
            'to hypothetical emergency EVs.',
            'No observed charger outages, road closures '
            'or actual electric fire missions.',
            'Repeated station-incident pairs are not '
            'independent events.',
            'Stage15D decimal-rounded route diagnostics '
            'reused for disrupted mission thresholds.'
        ],
        'raw_sources_modified': False,
        'manuscript_modified': False,
        'previous_results_modified': False
    }

    tmp = Path(str(AUDIT) + '.part')

    tmp.write_text(
        json.dumps(
            audit,
            indent=2,
            ensure_ascii=False
        ) + '\n',
        encoding='utf-8'
    )

    tmp.replace(AUDIT)


if __name__ == '__main__':
    main()
