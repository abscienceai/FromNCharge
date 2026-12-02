#!/usr/bin/env python3
"""FromNCharge 0.15A: entire 101-station counterfactual joint stress.

2025 London station-incident pairs; 2026 unverified charging proxies.
Road closures, charging slots, failure geography, vehicle parameters are
simulated only. No observed charger outage or EV fire-fleet performance.
"""

import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.sparse.csgraph import dijkstra

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

A13 = T / 'stage13a_london_mission_energy_envelope.json'
B13 = T / 'stage13b_empirical_charging_envelopes.json'
B14 = T / 'stage14b_london_capacity_audit.json'
D14 = T / 'stage14d_joint_road_site_audit.json'
E14 = T / 'stage14e_joint_mission_capacity_audit.json'

GRAPH = ROOT / 'data/processed/roads/london/london_roads.sqlite3'

OUT = T / 'stage15a_full_london_joint_stress.csv'
DETOURS = T / 'stage15a_full_london_detours.csv'
ANCHORS = T / 'stage15a_full_london_targeted_arcs.csv'
AUDIT = T / 'stage15a_full_london_joint_audit.json'

sys.path.insert(0, str(ROOT / 'src/simulation'))

from stage14e_joint_mission_capacity import (
    build_thresholds,
    remove_arcs,
    site_masks,
    road_variants,
    slot_matrix,
    capacity_only,
    gains_by_site,
    energy_aware_assignment,
    save_csv,
)

from stage14d_joint_road_site import anchor_path

COHORTS = (
    'train_jan_sep',
    'holdout_oct_dec'
)

VEHICLES = (
    ('scenario_M', 0.15),
    ('scenario_H', 0.25)
)

SOURCES = (
    'EPFL',
    'KIT'
)

POLICIES = (
    'physical_nonnegative',
    'reserve_at_every_leg'
)


def sha(path):
    h = hashlib.sha256()

    with path.open('rb') as f:
        for chunk in iter(
            lambda: f.read(1 << 20),
            b''
        ):
            h.update(chunk)

    return h.hexdigest()


def trusted(meta, filename, digest_field):
    path = ROOT / meta[filename]

    if (
        not path.is_file()
        or sha(path) != meta[digest_field]
    ):
        raise ValueError(
            'SHA256 mismatch: ' + str(path)
        )

    return path


def read_csv(path):
    with path.open(
        newline='',
        encoding='utf-8-sig'
    ) as f:
        yield from csv.DictReader(f)


def verify_load():
    a, b, c, d, e = [
        json.loads(
            p.read_text(encoding='utf-8')
        )
        for p in (
            A13, B13, B14, D14, E14
        )
    ]

    expected = (
        (
            a,
            'COUNTERFACTUAL_ENERGY_ENVELOPE_COMPUTED'
        ),
        (
            c,
            'SIMULTANEOUS_SITE_CAPACITY_STRESS_COMPLETED'
        ),
        (
            d,
            'HYPOTHETICAL_ROAD_AND_SITE_FAILURE_PILOT_COMPLETED'
        ),
        (
            e,
            'TIME_CONSISTENT_JOINT_ROAD_SITE_CAPACITY_ENERGY_COMPLETED'
        )
    )

    if any(
        m['status'] != status
        for m, status in expected
    ):
        raise ValueError(
            'A required stage is incomplete'
        )

    if (
        sha(B14) != d['input_stage14b_sha256']
        or sha(D14) != e['input_stage14d_audit_sha256']
    ):
        raise ValueError(
            'Prior-stage audit chain broken'
        )

    if (
        int(a['verified_pairs']) != 16480
        or int(a['test_pairs']) != 3096
    ):
        raise ValueError(
            'Historic London cohort changed'
        )

    if (
        int(c['road_node_site_proxies']) != 357
        or int(e['pilot_stations']) != 20
    ):
        raise ValueError(
            'Station or site cohort changed'
        )

    if abs(
        float(b['assumed_charge_efficiency']) - 0.90
    ) > 1e-10:
        raise ValueError(
            'Conversion efficiency assumption changed'
        )

    matrix_file = trusted(
        c,
        'station_site_matrix_file',
        'station_site_matrix_sha256'
    )

    route_file = trusted(
        a,
        'roundtrip_csv',
        'roundtrip_csv_sha256'
    )

    original_file = trusted(
        a,
        'sensitivity_csv',
        'sensitivity_csv_sha256'
    )

    measured_file = trusted(
        b,
        'windows_csv',
        'windows_csv_sha256'
    )

    pilot_arcs_file = trusted(
        d,
        'anchor_csv',
        'anchor_sha256'
    )

    trusted(
        e,
        'out_csv',
        'out_sha256'
    )

    records = defaultdict(list)

    for row in read_csv(matrix_file):
        name = row['station_name']

        records[name].append((
            int(
                row['charger_road_node_osm_id']
            ),
            float(
                row['station_to_site_km']
            ) * 1000,
            float(
                row['site_to_station_km']
            ) * 1000
        ))

    names = sorted(records)

    if len(names) != 101:
        raise ValueError(
            'Expected 101 station rows'
        )

    site_osm = [
        x[0]
        for x in records[names[0]]
    ]

    if (
        len(set(site_osm)) != 357
        or len(site_osm) != 357
    ):
        raise ValueError(
            'Expected 357 unique site nodes'
        )

    if any(
        [x[0] for x in records[name]] != site_osm
        for name in names
    ):
        raise ValueError(
            'Inconsistent node order'
        )

    out_ref = np.asarray([
        [x[1] for x in records[name]]
        for name in names
    ])

    ret_ref = np.asarray([
        [x[2] for x in records[name]]
        for name in names
    ])

    missions = defaultdict(list)
    tally = Counter()

    for row in read_csv(route_file):
        station = row['station_name']

        if station not in records:
            raise ValueError(
                'Unexpected mission station'
            )

        split = row['split']

        if split not in ('train', 'holdout'):
            raise ValueError(
                'Unexpected mission split'
            )

        missions[station].append((
            split,
            float(
                row['roundtrip_distance_m']
            ) / 1000,
            float(
                row['return_distance_m']
            ) / 1000,
            float(
                row['observed_outbound_travel_s']
            )
        ))

        tally[split] += 1

    if (
        sum(tally.values()) != 16480
        or tally['holdout'] != 3096
        or tally['train'] != 13384
    ):
        raise ValueError(
            'Mission records differ from verified cohort'
        )

    profiles = {
        p['label']: p
        for p in a['profiles']
    }

    measured = defaultdict(list)

    for row in read_csv(measured_file):
        source = row['source']

        if source == 'EPFL_DC_AC_INPUT':
            measured['EPFL'].append(
                float(
                    row['observed_ac_kwh_cap_50kw']
                )
            )

        elif source == 'KIT_LF_AC_PHASE_POWER':
            measured['KIT'].append(
                float(
                    row['observed_ac_kwh_cap_50kw']
                )
            )

        else:
            raise ValueError(
                'Unexpected charging source'
            )

    if (
        len(measured['EPFL']) != 1650
        or len(measured['KIT']) != 18
    ):
        raise ValueError(
            'Measured source cohorts changed'
        )

    median_ac = {
        key: float(np.median(data))
        for key, data in measured.items()
    }

    for key in SOURCES:
        if abs(
            median_ac[key]
            - d['source_median_ac_50kw_cap_kwh'][key]
        ) > 1e-5:
            raise ValueError(
                'Measured energy differs from pilot'
            )

    pilot_arcs = {}

    for row in read_csv(pilot_arcs_file):
        key = row['station_name']

        if key in pilot_arcs:
            raise ValueError(
                'Duplicate pilot arc'
            )

        pilot_arcs[key] = (
            int(
                row['from_graph_node_index']
            ),
            int(
                row['to_graph_node_index']
            )
        )

    if (
        len(pilot_arcs) != 20
        or set(pilot_arcs) != set(d['pilot_stations'])
    ):
        raise ValueError(
            'Validated pilot anchors changed'
        )

    base_rows = {}

    for row in read_csv(original_file):
        if (
            row['cohort'] not in COHORTS
            or int(float(
                row['scene_duration_min_assumed']
            )) != 30
            or int(float(
                row['completion_deadline_min_assumed']
            )) != 120
            or int(float(
                row['pre_event_charger_kw_assumed']
            )) != 0
        ):
            continue

        key = (
            row['cohort'],
            row['profile'],
            float(
                row['starting_soc_fraction_assumed']
            )
        )

        if (key[1], key[2]) not in VEHICLES:
            continue

        if key in base_rows:
            raise ValueError(
                'Duplicate reference baseline'
            )

        base_rows[key] = (
            int(
                row['joint_feasible_pairs']
            ),
            int(
                row['station_incident_pairs']
            )
        )

    if len(base_rows) != 4:
        raise ValueError(
            'Missing reference baseline cases'
        )

    return (
        a, b, c, d, e,
        names, site_osm,
        out_ref, ret_ref,
        missions, profiles,
        median_ac,
        pilot_arcs, base_rows
    )


def select_target_arcs(
    graph,
    station_nodes,
    site_nodes,
    names,
    out_ref,
    ret_ref,
    prior
):
    anchor_rows = []
    target = []
    seen = set()
    prior_reused = 0

    for i, name in enumerate(names):
        if name in prior:
            edge = prior[name]

            provenance = (
                'STAGE14D_PILOT_ANCHOR'
            )

            prior_reused += 1

        else:
            distances, pred = dijkstra(
                graph,
                indices=station_nodes[i],
                directed=True,
                return_predecessors=True
            )

            if np.max(
                np.abs(
                    distances[site_nodes] - out_ref[i]
                )
            ) > 0.02:
                raise ValueError(
                    'Forward route validation mismatch: '
                    + name
                )

            choices = np.argsort(
                out_ref[i] + ret_ref[i]
            )

            target_j = next(
                (
                    int(j)
                    for j in choices
                    if station_nodes[i]
                    != site_nodes[int(j)]
                ),
                None
            )

            if target_j is None:
                raise ValueError(
                    'Station lacks distinct charging node'
                )

            path = anchor_path(
                pred,
                station_nodes[i],
                site_nodes[target_j]
            )

            if len(path) < 2:
                raise ValueError(
                    'Selected target path too short'
                )

            pos = (len(path) - 1) // 2

            edge = (
                int(path[pos]),
                int(path[pos + 1])
            )

            provenance = (
                'BASELINE_NEAREST_ROUNDTRIP_PATH'
            )

        duplicated = edge in seen

        if not duplicated:
            seen.add(edge)
            target.append(edge)

        anchor_rows.append({
            'station_name': name,
            'source_graph_node_index': edge[0],
            'target_graph_node_index': edge[1],
            'anchor_selection_method': provenance,
            'duplicate_across_stations':
                int(duplicated),
            'real_observed_closure': 0
        })

    if prior_reused != 20:
        raise ValueError(
            'Not all pilot anchors reused'
        )

    if len(target) < 20:
        raise ValueError(
            'Too few unique target arcs'
        )

    return target, anchor_rows


def reroute_with_progress(
    graph,
    station_nodes,
    site_nodes,
    label
):
    backward_graph = (
        graph.transpose().tocsr()
    )

    out = np.empty((
        len(station_nodes),
        len(site_nodes)
    ))

    ret = np.empty_like(out)

    for i, station in enumerate(station_nodes):
        out[i] = dijkstra(
            graph,
            directed=True,
            indices=station
        )[site_nodes]

        ret[i] = dijkstra(
            backward_graph,
            directed=True,
            indices=station
        )[site_nodes]

        if (
            i == 0
            or (i + 1) % 10 == 0
            or i + 1 == len(station_nodes)
        ):
            print(
                '[LIVE]',
                label,
                'routed',
                f'{i+1}/{len(station_nodes)}',
                'stations',
                flush=True
            )

    return out, ret


def main():
    (
        a, b, c, d, e,
        names, site_osm,
        out_ref, ret_ref,
        missions, profiles,
        measured_ac,
        pilot_arcs,
        base_rows
    ) = verify_load()

    cohorts = build_thresholds(
        a,
        names,
        missions,
        profiles
    )

    for (
        cohort,
        pname,
        soc
    ), item in cohorts.items():

        expected_count, expected_denom = (
            base_rows[(cohort, pname, soc)]
        )

        if (
            int(
                np.sum(item['baseline'])
            ) != expected_count
            or item['total_tasks'] != expected_denom
        ):
            raise ValueError(
                'Stage13A full-city baseline mismatch'
            )

    print(
        '[LIVE] 101 stations, 16,480 missions, '
        'temporal baselines verified',
        flush=True
    )

    sys.path.insert(
        0,
        str(ROOT / 'src/cities')
    )

    from stage10e_london_incident_pilot import (
        read_db,
        load_graph,
        load_stations
    )

    db = read_db(GRAPH)

    try:
        (
            graph,
            node_index,
            labels,
            largest,
            graph_info
        ) = load_graph(db)

        station_records = load_stations(
            node_index,
            labels,
            largest
        )

    finally:
        db.close()

    station_lookup = {
        item['name']: int(item['index'])
        for item in station_records.values()
    }

    if not set(names).issubset(
        station_lookup
    ):
        raise ValueError(
            'Some stations missing from graph'
        )

    station_nodes = [
        station_lookup[name]
        for name in names
    ]

    site_nodes = [
        int(node_index[osm])
        for osm in site_osm
    ]

    if any(
        int(labels[i]) != int(largest)
        for i in (
            station_nodes + site_nodes
        )
    ):
        raise ValueError(
            'Site or station outside main SCC'
        )

    base_out, base_ret = (
        reroute_with_progress(
            graph,
            station_nodes,
            site_nodes,
            'Baseline'
        )
    )

    base_error = max(
        float(np.max(
            np.abs(
                base_out - out_ref
            )
        )),
        float(np.max(
            np.abs(
                base_ret - ret_ref
            )
        ))
    )

    if base_error > 0.02:
        raise ValueError(
            'Stage14B road matrix mismatch'
        )

    print(
        '[LIVE] Complete directed routing '
        'matrix verified',
        flush=True
    )

    anchors, anchor_rows = (
        select_target_arcs(
            graph,
            station_nodes,
            site_nodes,
            names,
            base_out,
            base_ret,
            pilot_arcs
        )
    )

    save_csv(
        ANCHORS,
        anchor_rows
    )

    print(
        '[LIVE] Unique targeted road arcs:',
        len(anchors),
        flush=True
    )

    road_cases = road_variants(
        anchors
    )

    masks = site_masks()

    if (
        len(road_cases) != 5
        or len(masks) != 8
    ):
        raise ValueError(
            'Scenario design differs from pilot'
        )

    results = []
    detour_rows = []

    for step, (
        road_name,
        road_fraction,
        road_rep,
        arcs,
        road_seed
    ) in enumerate(road_cases, 1):

        altered, removed_count = (
            remove_arcs(
                graph,
                arcs
            )
        )

        if arcs:
            outbound, returning = (
                reroute_with_progress(
                    altered,
                    station_nodes,
                    site_nodes,
                    road_name + '_rep' + str(road_rep)
                )
            )

        else:
            outbound = base_out
            returning = base_ret

        if (
            np.any(
                outbound + 0.03 < base_out
            )
            or np.any(
                returning + 0.03 < base_ret
            )
        ):
            raise ValueError(
                'Removing links shortened routes'
            )

        gains = {}

        for key, item in cohorts.items():
            cohort, pname, soc = key

            for source in SOURCES:
                for policy in POLICIES:
                    gains[
                        key + (source, policy)
                    ] = gains_by_site(
                        item,
                        profiles[pname],
                        soc,
                        measured_ac[source],
                        outbound,
                        returning,
                        policy
                    )

        for (
            loss,
            loss_rep,
            loss_seed,
            keep
        ) in masks:

            surviving = np.flatnonzero(
                keep
            )

            if len(surviving):
                initial_best = np.min(
                    (
                        base_out[:, surviving]
                        + base_ret[:, surviving]
                    ),
                    axis=1
                )

                disrupted_best = np.min(
                    (
                        outbound[:, surviving]
                        + returning[:, surviving]
                    ),
                    axis=1
                )

            else:
                initial_best = np.full(
                    len(names),
                    np.inf
                )

                disrupted_best = (
                    initial_best.copy()
                )

            paired = (
                np.isfinite(initial_best)
                & np.isfinite(disrupted_best)
            )

            detours = (
                disrupted_best[paired]
                - initial_best[paired]
            ) / 1000

            if (
                len(detours)
                and float(
                    detours.min()
                ) < -0.00005
            ):
                raise ValueError(
                    'Negative matched road detour'
                )

            detour_rows.append({
                'road_case': road_name,
                'road_replicate': road_rep,
                'selected_anchor_arcs':
                    len(arcs),
                'directed_arcs_removed':
                    removed_count,
                'site_loss_fraction': loss,
                'site_replicate': loss_rep,
                'remaining_site_proxies':
                    len(surviving),
                'stations_newly_disconnected':
                    int(np.sum(
                        np.isfinite(initial_best)
                        & ~np.isfinite(disrupted_best)
                    )),
                'stations_detour_over_10m':
                    int(np.sum(
                        detours > 0.01
                    )),
                'median_paired_detour_km':
                    round(
                        float(np.median(detours)),
                        6
                    ) if len(detours) else '',
                'max_paired_detour_km':
                    round(
                        float(np.max(detours)),
                        6
                    ) if len(detours) else ''
            })

            for ports in (1, 2):
                (
                    valid,
                    finish,
                    slot_sites
                ) = slot_matrix(
                    outbound,
                    returning,
                    surviving,
                    ports
                )

                capacity_bound = (
                    capacity_only(
                        valid,
                        finish
                    )
                )

                for pname, soc in VEHICLES:
                    training = cohorts[(
                        'train_jan_sep',
                        pname,
                        soc
                    )]

                    holdout = cohorts[(
                        'holdout_oct_dec',
                        pname,
                        soc
                    )]

                    train_base = int(
                        training[
                            'baseline'
                        ].sum()
                    )

                    holdout_base = int(
                        holdout[
                            'baseline'
                        ].sum()
                    )

                    train_n = int(
                        training['total_tasks']
                    )

                    holdout_n = int(
                        holdout['total_tasks']
                    )

                    for source in SOURCES:
                        for policy in POLICIES:
                            train_gains = gains[(
                                'train_jan_sep',
                                pname,
                                soc,
                                source,
                                policy
                            )]

                            holdout_gains = gains[(
                                'holdout_oct_dec',
                                pname,
                                soc,
                                source,
                                policy
                            )]

                            (
                                assigned,
                                used,
                                train_gain,
                                potential,
                                med_finish
                            ) = energy_aware_assignment(
                                valid,
                                finish,
                                slot_sites,
                                train_gains
                            )

                            idx = np.flatnonzero(
                                assigned >= 0
                            )

                            holdout_gain = int(
                                holdout_gains[
                                    idx,
                                    assigned[idx]
                                ].sum()
                            )

                            if not (
                                0 <= train_base + train_gain <= train_n
                                and 0 <= holdout_base + holdout_gain <= holdout_n
                                and used <= capacity_bound
                            ):
                                raise ValueError(
                                    'Mission or capacity constraint violated'
                                )

                            if (
                                len(surviving) == 0
                                and (
                                    used
                                    or train_gain
                                    or holdout_gain
                                )
                            ):
                                raise ValueError(
                                    'Success without surviving sites'
                                )

                            results.append({
                                'road_case': road_name,
                                'road_replicate': road_rep,
                                'road_seed': road_seed,
                                'target_road_arcs':
                                    len(arcs),
                                'directed_graph_arcs_removed':
                                    removed_count,
                                'charger_site_loss':
                                    loss,
                                'site_replicate':
                                    loss_rep,
                                'site_seed':
                                    loss_seed,
                                'surviving_site_proxies':
                                    len(surviving),
                                'ports_per_site_assumed':
                                    ports,
                                'service_possible_stations':
                                    capacity_bound,
                                'vehicle_profile': pname,
                                'starting_soc': soc,
                                'measured_source': source,
                                'median_measured_ac_kwh':
                                    round(
                                        measured_ac[source],
                                        6
                                    ),
                                'reserve_policy': policy,
                                'train_mission_pairs':
                                    train_n,
                                'train_no_charge_feasible_pairs':
                                    train_base,
                                'train_potential_charging_stations':
                                    potential,
                                'train_optimized_useful_charging_stations':
                                    used,
                                'train_gain_mission_pairs':
                                    train_gain,
                                'train_feasible_fraction':
                                    round(
                                        (
                                            train_base
                                            + train_gain
                                        ) / train_n,
                                        6
                                    ),
                                'holdout_mission_pairs':
                                    holdout_n,
                                'holdout_no_charge_feasible_pairs':
                                    holdout_base,
                                'holdout_gain_on_fixed_train_assignment':
                                    holdout_gain,
                                'holdout_feasible_pairs':
                                    holdout_base
                                    + holdout_gain,
                                'holdout_feasible_fraction':
                                    round(
                                        (
                                            holdout_base
                                            + holdout_gain
                                        ) / holdout_n,
                                        6
                                    ),
                                'holdout_gain_percentage_points':
                                    round(
                                        100 * holdout_gain
                                        / holdout_n,
                                        4
                                    ),
                                'median_service_finish_min':
                                    round(
                                        med_finish, 4
                                    ) if used else '',
                                'arrival_before_slot_start_enforced':
                                    1,
                                'return_within_60min_enforced':
                                    1,
                                'holdout_outcomes_used_in_assignment':
                                    0,
                                'empirical_observed_outage':
                                    0
                            })

        print(
            '[LIVE] Full-city road variant',
            f'{step}/{len(road_cases)}:',
            road_name,
            'repeat',
            road_rep,
            'result rows:',
            len(results),
            flush=True
        )

    if (
        len(results) != 640
        or len(detour_rows) != 40
    ):
        raise ValueError(
            'Unexpected full-city scenario count'
        )

    if any(
        x['holdout_mission_pairs'] != 3096
        or x['train_mission_pairs'] != 13384
        for x in results
    ):
        raise ValueError(
            'Temporal denominators incorrect'
        )

    save_csv(
        OUT,
        results
    )

    save_csv(
        DETOURS,
        detour_rows
    )

    audit = {
        'stage': '0.15A',
        'status':
            'FULL_101_STATION_JOINT_COUNTERFACTUAL_STRESS_COMPLETED',
        'created_utc':
            datetime.now(
                timezone.utc
            ).isoformat(),
        'station_count':
            len(names),
        'verified_2025_pairs':
            sum(
                map(
                    len,
                    missions.values()
                )
            ),
        'train_pairs':
            13384,
        'holdout_pairs':
            3096,
        'unverified_2026_charger_site_proxies':
            len(site_nodes),
        'target_anchor_arcs_unique':
            len(anchors),
        'prior_pilot_anchor_arcs_reused':
            len(pilot_arcs),
        'road_graph_variants':
            len(road_cases),
        'site_loss_masks':
            len(masks),
        'geography_scenarios':
            len(detour_rows),
        'scenario_rows':
            len(results),
        'ports_per_proxy_assumed':
            [1, 2],
        'vehicle_soc_scenarios':
            [list(x) for x in VEHICLES],
        'measured_charge_sources':
            measured_ac,
        'reserve_policies':
            list(POLICIES),
        'baseline_matrix_error_metres':
            base_error,
        'arrive_before_charging_slot_enforced':
            True,
        'charge_duration_min':
            15,
        'maximum_pre_event_service_min':
            60,
        'train_only_assignment':
            True,
        'heldout_outcomes_not_used_to_choose_sites':
            True,
        'road_closures_observed':
            False,
        'charger_outages_observed':
            False,
        'chargers_verified_operational':
            False,
        'electric_fire_fleet_observed':
            False,
        'real_mission_completion_observed':
            False,
        'source_stage13a_audit_sha256':
            sha(A13),
        'source_stage13b_audit_sha256':
            sha(B13),
        'source_stage14b_audit_sha256':
            sha(B14),
        'source_stage14d_audit_sha256':
            sha(D14),
        'source_stage14e_audit_sha256':
            sha(E14),
        'source_stage14e_program_sha256':
            sha(
                ROOT / 'src/simulation/'
                'stage14e_joint_mission_capacity.py'
            ),
        'anchors_csv':
            str(ANCHORS.relative_to(ROOT)),
        'anchors_sha256':
            sha(ANCHORS),
        'detours_csv':
            str(DETOURS.relative_to(ROOT)),
        'detours_sha256':
            sha(DETOURS),
        'results_csv':
            str(OUT.relative_to(ROOT)),
        'results_sha256':
            sha(OUT),
        'limitations': [
            '101-station full London model with unverified 2026 charger proxies.',
            '101 simultaneous requests, 1/2 ports and 30 km/h travel speed are hypothetical.',
            'Road links removed deliberately, not a physical cascading-failure process.',
            'Random charger site failures are not observed outages.',
            'Charger power, compatibility, physical ports and grid supply unverified.',
            'EPFL/KIT energy measured on non-emergency vehicles.',
            'Battery-side efficiency is assumed to be 90%.',
            'Train-set assignments frozen for Oct-Dec holdout evaluation.',
            'Station-incident pairs are not independent vehicles.',
            'Neither measured emergency EV charging nor real mission success is established.',
            'Random repetitions are not statistical confidence intervals.',
            'Road-node proxies are not validated physical charging sites.'
        ],
        'raw_source_files_modified': False,
        'road_graph_modified': False
    }

    temp = Path(
        str(AUDIT) + '.part'
    )

    temp.write_text(
        json.dumps(
            audit,
            indent=2,
            ensure_ascii=False
        ) + '\n',
        encoding='utf-8'
    )

    temp.replace(AUDIT)


if __name__ == '__main__':
    main()
