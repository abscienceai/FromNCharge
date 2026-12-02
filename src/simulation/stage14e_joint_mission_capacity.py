#!/usr/bin/env python3
"""FromNCharge 0.14E: time-consistent joint network and energy pilot.

Twenty selected stations. Real 2025 fire mission geometry.
Unverified 2026 charger site proxies.
All losses, vehicle parameters, charging slots and fleet requests
are explicitly counterfactual.
"""

import csv
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.optimize import linear_sum_assignment
from scipy.sparse.csgraph import dijkstra

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'
G = ROOT / 'data/processed/roads/london/london_roads.sqlite3'

P13 = T / 'stage13a_london_mission_energy_envelope.json'
P13B = T / 'stage13b_empirical_charging_envelopes.json'
P14B = T / 'stage14b_london_capacity_audit.json'
P14D = T / 'stage14d_joint_road_site_audit.json'

OUTPUT = T / 'stage14e_joint_mission_capacity_results.csv'
DIAG = T / 'stage14e_road_detour_diagnostics.csv'
AUDIT = T / 'stage14e_joint_mission_capacity_audit.json'

SPEED_KMH = 30.0
STARTS = (0., 15., 30., 45.)
CHARGE_MIN = 15.0
SERVICE_LIMIT = 60.0
SCENE_MIN = 30.0
MISSION_DEADLINE = 120.0
ETA = 0.90
EPS = 1e-8

COHORTS = ('train_jan_sep', 'holdout_oct_dec')
POLICIES = ('physical_nonnegative', 'reserve_at_every_leg')
VEHICLES = (
    ('scenario_M', 0.15),
    ('scenario_H', 0.25),
)
SOURCES = ('EPFL', 'KIT')


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(
            lambda: f.read(1 << 20), b''
        ):
            h.update(chunk)
    return h.hexdigest()


def checked(meta, path_field, hash_field):
    path = ROOT / meta[path_field]

    if (
        not path.is_file()
        or digest(path) != meta[hash_field]
    ):
        raise ValueError(
            'Input SHA256 validation failed: '
            + str(path)
        )

    return path


def read_csv(path):
    with path.open(
        newline='',
        encoding='utf-8-sig'
    ) as f:
        yield from csv.DictReader(f)


def save_csv(path, records):
    if not records:
        raise RuntimeError(
            'Empty output: ' + str(path)
        )

    temp = Path(str(path) + '.part')

    try:
        with temp.open(
            'w',
            newline='',
            encoding='utf-8'
        ) as f:
            writer = csv.DictWriter(
                f,
                fieldnames=list(records[0])
            )
            writer.writeheader()
            writer.writerows(records)

        temp.replace(path)

    finally:
        temp.unlink(missing_ok=True)


def load_data():
    a = json.loads(
        P13.read_text(encoding='utf-8')
    )
    b = json.loads(
        P13B.read_text(encoding='utf-8')
    )
    c = json.loads(
        P14B.read_text(encoding='utf-8')
    )
    d = json.loads(
        P14D.read_text(encoding='utf-8')
    )

    checks = (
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
    )

    if any(
        item.get('status') != status
        for item, status in checks
    ):
        raise ValueError(
            'Previous stage incomplete'
        )

    if digest(P14B) != d['input_stage14b_sha256']:
        raise ValueError(
            '14B to 14D audit chain mismatch'
        )

    if (
        int(d['anchor_directed_arcs']) != 20
        or len(d['pilot_stations']) != 20
    ):
        raise ValueError(
            'Pilot station dimensions changed'
        )

    if abs(
        float(b['assumed_charge_efficiency'])
        - ETA
    ) > EPS:
        raise ValueError(
            'Charging efficiency changed'
        )

    matrix = checked(
        c,
        'station_site_matrix_file',
        'station_site_matrix_sha256'
    )

    routes = checked(
        a,
        'roundtrip_csv',
        'roundtrip_csv_sha256'
    )

    anchors = checked(
        d,
        'anchor_csv',
        'anchor_sha256'
    )

    chargerdata = checked(
        b,
        'windows_csv',
        'windows_csv_sha256'
    )

    names = sorted(
        d['pilot_stations']
    )

    name_idx = {
        name: i
        for i, name in enumerate(names)
    }

    matrix_rows = defaultdict(list)

    for row in read_csv(matrix):
        if row['station_name'] not in name_idx:
            continue

        matrix_rows[
            row['station_name']
        ].append((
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

    sites_osm = [
        record[0]
        for record in matrix_rows[names[0]]
    ]

    if (
        len(sites_osm) != 357
        or len(set(sites_osm)) != 357
    ):
        raise ValueError(
            'Charger proxy population changed'
        )

    if any(
        [record[0] for record in matrix_rows[name]]
        != sites_osm
        for name in names
    ):
        raise ValueError(
            'Station-site matrix order mismatch'
        )

    original_out = np.asarray([
        [
            record[1]
            for record in matrix_rows[name]
        ]
        for name in names
    ])

    original_back = np.asarray([
        [
            record[2]
            for record in matrix_rows[name]
        ]
        for name in names
    ])

    anchor_edges = []

    for row in read_csv(anchors):
        if row['station_name'] not in name_idx:
            raise ValueError(
                'Unknown pilot anchor station'
            )

        anchor_edges.append((
            int(row['from_graph_node_index']),
            int(row['to_graph_node_index'])
        ))

    if (
        len(anchor_edges) != 20
        or len(set(anchor_edges)) != 20
    ):
        raise ValueError(
            'Targeted road arcs changed'
        )

    profiles = {
        p['label']: p
        for p in a['profiles']
    }

    measurements = defaultdict(list)

    for row in read_csv(chargerdata):
        source = row['source']
        value = float(
            row['observed_ac_kwh_cap_50kw']
        )

        if source == 'EPFL_DC_AC_INPUT':
            measurements['EPFL'].append(value)

        elif source == 'KIT_LF_AC_PHASE_POWER':
            measurements['KIT'].append(value)

        else:
            raise ValueError(
                'Unexpected charging source'
            )

    if (
        len(measurements['EPFL']) != 1650
        or len(measurements['KIT']) != 18
    ):
        raise ValueError(
            'Measured session population changed'
        )

    median_ac = {
        key: float(np.median(values))
        for key, values in measurements.items()
    }

    if any(
        abs(
            median_ac[source]
            - d['source_median_ac_50kw_cap_kwh'][source]
        ) > 1e-5
        for source in SOURCES
    ):
        raise ValueError(
            'Measured AC energy differs from 14D'
        )

    missions = defaultdict(list)
    weights = Counter()
    total = 0

    for row in read_csv(routes):
        total += 1

        station = row['station_name']

        if station not in name_idx:
            continue

        weights[station] += 1

        missions[station].append((
            row['split'],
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

    if (
        total != 16480
        or sum(weights.values()) != 3080
        or sorted(weights) != names
    ):
        raise ValueError(
            'Historical London pilot cohort changed'
        )

    return (
        a, b, c, d, names, sites_osm,
        original_out, original_back,
        anchor_edges, profiles,
        median_ac, missions
    )


def build_thresholds(a, names, missions, profiles):
    result = {}

    for cohort in COHORTS:
        for pname, soc in VEHICLES:
            profile = profiles[pname]

            battery = float(
                profile['battery_kwh']
            )

            reserve = (
                battery
                * float(
                    profile['arrival_reserve_fraction']
                )
            )

            consumption = float(
                profile['traction_kwh_per_km']
            )

            auxiliary = float(
                profile['scene_aux_kw']
            )

            initial = battery * soc

            by_station = []
            denominators = []
            baselines = []

            for name in names:
                required = []

                for (
                    split,
                    km,
                    return_km,
                    observed_s
                ) in missions[name]:

                    if (
                        cohort == 'train_jan_sep'
                        and split != 'train'
                    ):
                        continue

                    if (
                        cohort == 'holdout_oct_dec'
                        and split != 'holdout'
                    ):
                        continue

                    duration = (
                        observed_s
                        + float(
                            a['return_time_proxy_intercept_s']
                        )
                        + float(
                            a['return_time_proxy_slope_s_per_km']
                        ) * return_km
                    ) / 60 + SCENE_MIN

                    denominators.append(1)

                    if duration <= MISSION_DEADLINE + EPS:
                        required.append(
                            km * consumption
                            + auxiliary * SCENE_MIN / 60
                            + reserve
                        )

                values = np.sort(
                    np.asarray(
                        required,
                        dtype=float
                    )
                )

                by_station.append(values)

                baselines.append(
                    int(
                        np.searchsorted(
                            values,
                            initial + EPS,
                            side='right'
                        )
                    )
                )

            result[
                (cohort, pname, soc)
            ] = {
                'thresholds': by_station,
                'baseline': np.asarray(
                    baselines,
                    dtype=np.int32
                ),
                'total_tasks': len(
                    denominators
                )
            }

    return result


def reroute(graph, stations, sites):
    outbound = np.empty((
        len(stations),
        len(sites)
    ))

    returning = np.empty_like(
        outbound
    )

    reverse = graph.transpose().tocsr()

    for i, station in enumerate(stations):
        outbound[i] = dijkstra(
            graph,
            indices=station,
            directed=True
        )[sites]

        returning[i] = dijkstra(
            reverse,
            indices=station,
            directed=True
        )[sites]

    return outbound, returning


def remove_arcs(graph, edges):
    if not edges:
        return graph, 0

    altered = graph.copy().tocsr()
    removed = 0

    for u, v in edges:
        for a, b in ((u, v), (v, u)):
            lo = altered.indptr[a]
            hi = altered.indptr[a + 1]

            matches = (
                np.flatnonzero(
                    altered.indices[lo:hi] == b
                ) + lo
            )

            for k in matches:
                if altered.data[k] != 0:
                    altered.data[k] = 0
                    removed += 1

    altered.eliminate_zeros()

    if not removed:
        raise RuntimeError(
            'Road arc removal failed'
        )

    return altered, removed


def site_masks():
    masks = []

    for fraction, repeats in (
        (0.0, 1),
        (0.5, 3),
        (0.9, 3),
        (1.0, 1)
    ):
        for rep in range(1, repeats + 1):
            keep = np.ones(
                357,
                dtype=bool
            )

            seed = (
                20261108
                + int(100 * fraction) * 100
                + rep
            )

            if fraction > 0:
                removed = np.random.default_rng(
                    seed
                ).choice(
                    357,
                    size=round(357 * fraction),
                    replace=False
                )

                keep[removed] = False

            masks.append((
                fraction,
                rep,
                seed,
                keep
            ))

    return masks


def road_variants(anchors):
    variants = [
        ('intact', 0.0, 1, [], 20261109)
    ]

    for rep in (1, 2, 3):
        seed = 20261108 + 50000 + rep

        chosen = np.random.default_rng(
            seed
        ).choice(
            len(anchors),
            size=round(
                len(anchors) * 0.5
            ),
            replace=False
        )

        variants.append((
            'half_anchor_arcs',
            0.5,
            rep,
            [
                anchors[int(i)]
                for i in sorted(chosen)
            ],
            seed
        ))

    variants.append((
        'all_anchor_arcs',
        1.0,
        1,
        list(anchors),
        20361109
    ))

    return variants


def slot_matrix(outbound, returning, sites, ports):
    sites = np.asarray(
        sites,
        dtype=np.int32
    )

    n = outbound.shape[0]

    if not len(sites):
        return (
            np.empty((n, 0), dtype=bool),
            np.empty((n, 0)),
            np.asarray([], dtype=int)
        )

    slot_sites = np.repeat(
        sites,
        ports * len(STARTS)
    )

    slot_starts = np.tile(
        np.repeat(
            np.asarray(STARTS),
            ports
        ),
        len(sites)
    )

    arrival_min = (
        outbound[:, slot_sites]
        / 1000
        / SPEED_KMH
        * 60
    )

    return_min = (
        returning[:, slot_sites]
        / 1000
        / SPEED_KMH
        * 60
    )

    finish_min = (
        slot_starts[None, :]
        + CHARGE_MIN
        + return_min
    )

    valid = (
        (arrival_min <= slot_starts[None, :] + EPS)
        & (finish_min <= SERVICE_LIMIT + EPS)
        & np.isfinite(arrival_min)
        & np.isfinite(return_min)
    )

    return valid, finish_min, slot_sites


def capacity_only(valid, finish):
    n, slots = valid.shape

    if slots == 0:
        return 0

    cost = np.where(
        valid,
        finish,
        2000000.0
    )

    dummy = np.full(
        (n, n),
        1000000.0
    )

    rr, cc = linear_sum_assignment(
        np.hstack((cost, dummy))
    )

    real = cc < slots

    return int(
        np.sum(
            valid[
                rr[real],
                cc[real]
            ]
        )
    )


def gains_by_site(
    cohort_data,
    profile,
    soc,
    measured_ac,
    outbound,
    returning,
    policy
):
    n, m = outbound.shape

    battery = float(
        profile['battery_kwh']
    )

    traction = float(
        profile['traction_kwh_per_km']
    )

    reserve = (
        battery
        * float(
            profile['arrival_reserve_fraction']
        )
    )

    initial = battery * soc

    at_charger = (
        initial
        - traction * outbound / 1000
    )

    after_return = (
        np.minimum(
            battery,
            at_charger + ETA * measured_ac
        )
        - traction * returning / 1000
    )

    floor = (
        0.0
        if policy == 'physical_nonnegative'
        else reserve
    )

    eligible = (
        np.isfinite(after_return)
        & (at_charger >= floor - EPS)
        & (after_return >= floor - EPS)
    )

    gains = np.zeros(
        (n, m),
        dtype=np.int32
    )

    for i in range(n):
        completed = np.searchsorted(
            cohort_data['thresholds'][i],
            after_return[i],
            side='right'
        )

        gains[i] = np.where(
            eligible[i],
            np.maximum(
                completed
                - cohort_data['baseline'][i],
                0
            ),
            0
        )

    return gains


def energy_aware_assignment(
    valid,
    finish,
    slot_sites,
    site_gains
):
    n, slots = valid.shape

    if slots == 0:
        return (
            np.full(n, -1, dtype=np.int32),
            0, 0, 0, 0.0
        )

    gains = site_gains[
        :, slot_sites
    ]

    allowed = valid & (gains > 0)

    # Primary: maximize train-set mission feasibility gain.
    # Secondary: minimize service completion time.
    cost = np.where(
        allowed,
        -1000.0 * gains + finish,
        2000000.0
    )

    dummy = np.zeros((n, n))

    rr, cc = linear_sum_assignment(
        np.hstack((cost, dummy))
    )

    real = cc < slots

    selected_rows = rr[real]
    selected_cols = cc[real]

    if (
        len(selected_rows)
        and not np.all(
            allowed[
                selected_rows,
                selected_cols
            ]
        )
    ):
        raise RuntimeError(
            'Infeasible charging slot assigned'
        )

    used = len(selected_rows)

    train_gain = (
        int(
            gains[
                selected_rows,
                selected_cols
            ].sum()
        )
        if used else 0
    )

    median_finish = (
        float(
            np.median(
                finish[
                    selected_rows,
                    selected_cols
                ]
            )
        )
        if used else 0.0
    )

    assigned_sites = np.full(
        n,
        -1,
        dtype=np.int32
    )

    assigned_sites[selected_rows] = (
        slot_sites[selected_cols]
    )

    potential_stations = int(
        np.sum(
            site_gains.max(axis=1) > 0
        )
    )

    return (
        assigned_sites,
        used,
        train_gain,
        potential_stations,
        median_finish
    )


def main():
    (
        a, b, c, d, names, sites_osm,
        ref_out, ref_back, anchors,
        profiles, median_ac, missions
    ) = load_data()

    cohorts = build_thresholds(
        a, names, missions, profiles
    )

    masks = site_masks()
    road_cases = road_variants(anchors)

    sys.path.insert(
        0,
        str(ROOT / 'src/cities')
    )

    from stage10e_london_incident_pilot import (
        read_db,
        load_graph,
        load_stations
    )

    db = read_db(G)

    try:
        (
            graph,
            node_index,
            labels,
            largest,
            graph_info
        ) = load_graph(db)

        station_objects = load_stations(
            node_index,
            labels,
            largest
        )

    finally:
        db.close()

    lookup = {
        item['name']: int(item['index'])
        for item in station_objects.values()
    }

    if not set(names).issubset(lookup):
        raise ValueError(
            'Pilot station node lookup failed'
        )

    station_nodes = [
        lookup[name]
        for name in names
    ]

    site_nodes = [
        int(node_index[osm])
        for osm in sites_osm
    ]

    original_out, original_back = reroute(
        graph,
        station_nodes,
        site_nodes
    )

    graph_error = max(
        float(
            np.max(
                np.abs(ref_out - original_out)
            )
        ),
        float(
            np.max(
                np.abs(ref_back - original_back)
            )
        )
    )

    if graph_error > 0.02:
        raise ValueError(
            'Historical routing matrix mismatch: '
            + str(graph_error)
        )

    print(
        '[LIVE] Verified baseline:',
        len(names),
        'stations;',
        len(site_nodes),
        'site proxies',
        flush=True
    )

    output_rows = []
    diagnostic_rows = []

    for (
        road_name,
        road_fraction,
        road_rep,
        arcs,
        road_seed
    ) in road_cases:

        altered, arcs_removed = remove_arcs(
            graph,
            arcs
        )

        if arcs:
            outbound, returning = reroute(
                altered,
                station_nodes,
                site_nodes
            )
        else:
            outbound = original_out
            returning = original_back

        if (
            np.any(
                outbound + 0.03 < original_out
            )
            or np.any(
                returning + 0.03 < original_back
            )
        ):
            raise RuntimeError(
                'Road failure shortened a route'
            )

        energy_gains = {}

        for key, cohort_data in cohorts.items():
            cohort, pname, soc = key

            for source in SOURCES:
                for policy in POLICIES:
                    energy_gains[
                        key + (source, policy)
                    ] = gains_by_site(
                        cohort_data,
                        profiles[pname],
                        soc,
                        median_ac[source],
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
                baseline_dist = np.min(
                    (
                        original_out[:, surviving]
                        + original_back[:, surviving]
                    ),
                    axis=1
                )

                new_dist = np.min(
                    (
                        outbound[:, surviving]
                        + returning[:, surviving]
                    ),
                    axis=1
                )

            else:
                baseline_dist = np.full(
                    len(names), np.inf
                )

                new_dist = baseline_dist.copy()

            paired = (
                np.isfinite(baseline_dist)
                & np.isfinite(new_dist)
            )

            detours = (
                new_dist[paired]
                - baseline_dist[paired]
            ) / 1000

            if (
                len(detours)
                and detours.min() < -0.00005
            ):
                raise RuntimeError(
                    'Unexpected negative detour'
                )

            diagnostic_rows.append({
                'road_case': road_name,
                'road_replicate': road_rep,
                'road_arcs_removed': arcs_removed,
                'site_loss': loss,
                'site_replicate': loss_rep,
                'surviving_sites':
                    len(surviving),
                'stations_with_detour_over_10m':
                    int(np.sum(detours > 0.01)),
                'mean_paired_detour_km':
                    round(
                        float(np.mean(detours)),
                        6
                    ) if len(detours) else 0,
                'max_paired_detour_km':
                    round(
                        float(np.max(detours)),
                        6
                    ) if len(detours) else 0,
                'stations_newly_disconnected':
                    int(
                        np.sum(
                            np.isfinite(baseline_dist)
                            & ~np.isfinite(new_dist)
                        )
                    )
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

                service_possible = capacity_only(
                    valid,
                    finish
                )

                for pname, soc in VEHICLES:
                    train = cohorts[(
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
                        train['baseline'].sum()
                    )

                    holdout_base = int(
                        holdout['baseline'].sum()
                    )

                    train_n = int(
                        train['total_tasks']
                    )

                    holdout_n = int(
                        holdout['total_tasks']
                    )

                    if not (
                        0 <= train_base <= train_n
                        and 0 <= holdout_base <= holdout_n
                        and train_n > 0
                        and holdout_n > 0
                    ):
                        raise ValueError(
                            'Invalid temporal cohorts'
                        )

                    for source in SOURCES:
                        for policy in POLICIES:
                            train_gains = energy_gains[(
                                'train_jan_sep',
                                pname,
                                soc,
                                source,
                                policy
                            )]

                            test_gains = energy_gains[(
                                'holdout_oct_dec',
                                pname,
                                soc,
                                source,
                                policy
                            )]

                            (
                                selected_sites,
                                used,
                                train_gain,
                                potential,
                                median_finish
                            ) = energy_aware_assignment(
                                valid,
                                finish,
                                slot_sites,
                                train_gains
                            )

                            assigned_rows = np.flatnonzero(
                                selected_sites >= 0
                            )

                            # Frozen train-selected sites.
                            # No holdout outcome is used for assignment.
                            holdout_gain = int(
                                test_gains[
                                    assigned_rows,
                                    selected_sites[assigned_rows]
                                ].sum()
                            )

                            if not (
                                0 <= train_base + train_gain <= train_n
                                and 0 <= holdout_base + holdout_gain <= holdout_n
                                and used <= service_possible
                            ):
                                raise ValueError(
                                    'Mission feasibility consistency failure'
                                )

                            if (
                                not len(surviving)
                                and (
                                    used
                                    or train_gain
                                    or holdout_gain
                                )
                            ):
                                raise ValueError(
                                    'Charging without surviving site'
                                )

                            output_rows.append({
                                'road_case': road_name,
                                'road_replicate': road_rep,
                                'road_seed': road_seed,
                                'graph_arcs_removed':
                                    arcs_removed,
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
                                    service_possible,
                                'vehicle_profile':
                                    pname,
                                'starting_soc':
                                    soc,
                                'measured_source':
                                    source,
                                'median_measured_ac_kwh':
                                    round(
                                        median_ac[source], 6
                                    ),
                                'reserve_policy':
                                    policy,
                                'train_mission_pairs_in_pilot':
                                    train_n,
                                'train_no_charge_feasible_pairs':
                                    train_base,
                                'energy_benefit_potential_stations':
                                    potential,
                                'train_optimized_useful_charging_stations':
                                    used,
                                'train_gain_mission_pairs':
                                    train_gain,
                                'train_feasible_fraction':
                                    round(
                                        (train_base + train_gain)
                                        / train_n,
                                        6
                                    ),
                                'holdout_mission_pairs_in_pilot':
                                    holdout_n,
                                'holdout_no_charge_feasible_pairs':
                                    holdout_base,
                                'holdout_gain_on_fixed_train_assignment':
                                    holdout_gain,
                                'holdout_feasible_pairs_on_train_assignment':
                                    holdout_base + holdout_gain,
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
                                'median_service_finish_min_for_charged':
                                    round(
                                        median_finish, 4
                                    ) if used else '',
                                'appointment_grid_min':
                                    '0;15;30;45',
                                'pre_event_service_limit_min':
                                    SERVICE_LIMIT,
                                'assignment_uses_holdout_outcomes':
                                    0,
                                'scenario_is_counterfactual':
                                    1
                            })

        print(
            '[LIVE] Road:',
            road_name,
            'replicate:',
            road_rep,
            'completed rows:',
            len(output_rows),
            flush=True
        )

    if (
        len(road_cases) != 5
        or len(masks) != 8
        or len(output_rows) != 640
        or len(diagnostic_rows) != 40
    ):
        raise ValueError(
            'Unexpected output dimensions'
        )

    save_csv(
        OUTPUT,
        output_rows
    )

    save_csv(
        DIAG,
        diagnostic_rows
    )

    audit = {
        'stage': '0.14E',
        'status':
            'TIME_CONSISTENT_JOINT_ROAD_SITE_CAPACITY_ENERGY_COMPLETED',
        'generated_utc':
            datetime.now(
                timezone.utc
            ).isoformat(),
        'pilot_stations':
            len(names),
        'real_2025_station_incident_pairs_in_pilot':
            sum(
                len(v)
                for v in missions.values()
            ),
        'pilot_holdout_station_incident_pairs':
            sum(
                sum(
                    x[0] == 'holdout'
                    for x in v
                )
                for v in missions.values()
            ),
        'charger_site_proxies':
            len(site_nodes),
        'road_graph_variants':
            len(road_cases),
        'paired_site_loss_masks':
            len(masks),
        'geography_scenarios':
            len(diagnostic_rows),
        'port_options':
            [1, 2],
        'vehicle_soc_profiles':
            [
                list(x)
                for x in VEHICLES
            ],
        'charging_sources':
            list(SOURCES),
        'reserve_policies':
            list(POLICIES),
        'coupled_rows':
            len(output_rows),
        'median_measured_ac_50kw_energy':
            median_ac,
        'charging_efficiency_assumed':
            ETA,
        'fixed_nonoverlapping_slot_starts_minutes':
            list(STARTS),
        'simultaneous_station_departure_time_min':
            0,
        'arrive_before_slot_start_enforced':
            True,
        'service_return_within_60min_enforced':
            True,
        'optimization':
            'Train Jan-Sep: maximize additional feasible mission pairs, '
            'then minimize service completion time. '
            'Holdout Oct-Dec scored on frozen assignments.',
        'train_only_assignment':
            True,
        'heldout_oct_dec_not_used_in_assignment':
            True,
        'road_graph_baseline_max_abs_error_metres':
            graph_error,
        'input_stage14d_audit_sha256':
            digest(P14D),
        'input_stage14b_matrix_sha256':
            c['station_site_matrix_sha256'],
        'input_stage13a_routes_sha256':
            a['roundtrip_csv_sha256'],
        'input_stage13b_windows_sha256':
            b['windows_csv_sha256'],
        'out_csv':
            str(
                OUTPUT.relative_to(ROOT)
            ),
        'out_sha256':
            digest(OUTPUT),
        'detour_csv':
            str(
                DIAG.relative_to(ROOT)
            ),
        'detour_sha256':
            digest(DIAG),
        'limitations': [
            '20-station pilot, not a London-wide resilience estimate.',
            '2025 missions are combined with unverified 2026 chargers.',
            'Road and charger losses are hypothetical.',
            'Fixed 15-minute charging slots, not observed queue behavior.',
            'Assignments learn from Jan-Sep mission frequencies.',
            'Oct-Dec mission outcomes are excluded from assignment.',
            '2026 charger geography makes this a retrospective cross-year transfer.',
            'One simultaneous hypothetical request per station.',
            'Vehicle battery, SOC, reserve and travel speed are assumptions.',
            'EPFL/KIT charging does not measure emergency fleet charging.',
            'Real charger availability, power and compatibility are unknown.',
            'Real incident return journey times are not observed.',
            'Historical station-incident pairs are not independent missions.',
            'No empirical electric emergency mission success is established.',
            'No actual infrastructure failure cascade is observed.'
        ],
        'raw_source_files_modified':
            False,
        'original_graph_modified':
            False
    }

    temp = Path(str(AUDIT) + '.part')

    temp.write_text(
        json.dumps(
            audit,
            ensure_ascii=False,
            indent=2
        ) + '\n',
        encoding='utf-8'
    )

    temp.replace(AUDIT)


if __name__ == '__main__':
    main()
