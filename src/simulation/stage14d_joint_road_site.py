#!/usr/bin/env python3
"""FromNCharge 0.14D: hypothetical road and charger loss pilot."""

import csv
import hashlib
import json
import math
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.sparse.csgraph import dijkstra

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'

FILES = {
    x: T / x for x in (
        'stage13a_london_mission_energy_envelope.json',
        'stage13b_empirical_charging_envelopes.json',
        'stage14a_london_charger_network_audit.json',
        'stage14b_london_capacity_audit.json',
        'stage14c_energy_capacity_coupling_audit.json',
    )
}

G = R / 'data/processed/roads/london/london_roads.sqlite3'

OUT = T / 'stage14d_joint_road_site_stress.csv'
STATIONS = T / 'stage14d_station_route_changes.csv'
ANCHORS = T / 'stage14d_targeted_road_arcs.csv'
AUDIT = T / 'stage14d_joint_road_site_audit.json'


def sha(path):
    h = hashlib.sha256()

    with path.open('rb') as f:
        for part in iter(
            lambda: f.read(2 ** 21), b''
        ):
            h.update(part)

    return h.hexdigest()


def trusted(meta, file_key, hash_key):
    path = R / meta[file_key]

    if (
        not path.is_file()
        or sha(path) != meta[hash_key]
    ):
        raise RuntimeError(
            'Input provenance mismatch: ' + str(path)
        )

    return path


def rows(path):
    with path.open(
        newline='',
        encoding='utf-8-sig'
    ) as f:
        yield from csv.DictReader(f)


def write(path, data):
    if not data:
        raise RuntimeError(
            'Empty output: ' + str(path)
        )

    temp = Path(str(path) + '.part')

    try:
        with temp.open(
            'w', newline='', encoding='utf-8'
        ) as f:
            writer = csv.DictWriter(
                f,
                fieldnames=list(data[0]),
                extrasaction='ignore'
            )
            writer.writeheader()
            writer.writerows(data)

        temp.replace(path)

    finally:
        temp.unlink(missing_ok=True)


def distances(graph, station_nodes, site_nodes,
              predecessors=False):
    forward = np.empty(
        (len(station_nodes), len(site_nodes))
    )
    backward = np.empty_like(forward)
    backgraph = graph.transpose().tocsr()
    paths = []

    for i, node in enumerate(station_nodes):
        if predecessors:
            result, pred = dijkstra(
                graph,
                indices=node,
                directed=True,
                return_predecessors=True
            )
            paths.append(pred)
        else:
            result = dijkstra(
                graph,
                indices=node,
                directed=True
            )

        backward_result = dijkstra(
            backgraph,
            indices=node,
            directed=True
        )

        forward[i] = result[site_nodes]
        backward[i] = backward_result[site_nodes]

        if i == 0 or (i + 1) % 5 == 0:
            print(
                '[LIVE] Rerouted',
                f'{i+1}/{len(station_nodes)}',
                'stations',
                flush=True
            )

    return forward, backward, paths


def anchor_path(pred, start, target):
    reverse_path = [target]

    while reverse_path[-1] != start:
        parent = int(
            pred[reverse_path[-1]]
        )

        if (
            parent < 0
            or len(reverse_path) > 200000
        ):
            raise RuntimeError(
                'Invalid shortest path'
            )

        reverse_path.append(parent)

    return list(reversed(reverse_path))


def blocked_graph(graph, arcs):
    if not arcs:
        return graph, 0

    altered = graph.copy().tocsr()
    removed = 0

    for u, v in arcs:
        # Remove forward and reverse arcs where present.
        for a, b in ((u, v), (v, u)):
            start = altered.indptr[a]
            end = altered.indptr[a + 1]

            positions = (
                np.flatnonzero(
                    altered.indices[start:end] == b
                ) + start
            )

            for pos in positions:
                if altered.data[pos] != 0:
                    altered.data[pos] = 0
                    removed += 1

    altered.eliminate_zeros()

    if removed == 0:
        raise RuntimeError(
            'Arc removal failed'
        )

    return altered, removed


def nearest(outbound, returning, keep):
    # The same physical proxy must serve both legs.
    total = np.where(
        keep[None, :],
        outbound + returning,
        np.inf
    )

    best_site = np.argmin(total, axis=1)

    best = total[
        np.arange(len(best_site)),
        best_site
    ]

    within5 = np.any(
        keep[None, :]
        & (outbound <= 5000)
        & (returning <= 5000),
        axis=1
    )

    return (
        best,
        best_site,
        np.isfinite(best),
        within5
    )


def energy(outbound, returning, keep,
           profile, soc, measured_ac):
    battery = float(
        profile['battery_kwh']
    )

    consumption = float(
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
        - consumption * outbound / 1000
    )

    after_return = (
        np.minimum(
            battery,
            at_charger + 0.9 * measured_ac
        )
        - consumption * returning / 1000
    )

    service_minutes = (
        (outbound + returning)
        / 1000 / 30 * 60 + 15
    )

    common = (
        keep[None, :]
        & np.isfinite(at_charger)
        & np.isfinite(after_return)
        & (service_minutes <= 60 + 1e-9)
    )

    physical = (
        common
        & (at_charger >= -1e-9)
        & (after_return >= -1e-9)
    )

    strict = (
        common
        & (at_charger >= reserve - 1e-9)
        & (after_return >= reserve - 1e-9)
    )

    positive = (
        physical
        & (after_return > initial + 1e-9)
    )

    return tuple(
        int(np.any(mask, axis=1).sum())
        for mask in (
            physical, strict, positive
        )
    )


def main():
    a, b, c, d, e = [
        json.loads(
            path.read_text(encoding='utf-8')
        )
        for path in FILES.values()
    ]

    if (
        a['status'] !=
        'COUNTERFACTUAL_ENERGY_ENVELOPE_COMPUTED'
        or c['status'] !=
        'CROSS_YEAR_CHARGER_ACCESS_STRESS_COMPUTED'
        or d['status'] !=
        'SIMULTANEOUS_SITE_CAPACITY_STRESS_COMPLETED'
        or e['status'] !=
        'OPTIONAL_PRE_EVENT_ENERGY_CAPACITY_COUPLING_COMPLETED'
    ):
        raise RuntimeError(
            'Previous audit not completed'
        )

    if sha(FILES[
        'stage14a_london_charger_network_audit.json'
    ]) != d['stage14a_audit_sha256']:
        raise RuntimeError(
            'Stage 14A to 14B audit chain broken'
        )

    if sha(FILES[
        'stage14b_london_capacity_audit.json'
    ]) != e['stage14b_audit_sha256']:
        raise RuntimeError(
            'Stage 14B to 14C audit chain broken'
        )

    if (
        int(d['road_node_site_proxies']) != 357
        or int(a['verified_pairs']) != 16480
    ):
        raise RuntimeError(
            'Historical sample dimensions changed'
        )

    accessfile = trusted(
        c, 'station_csv', 'station_csv_sha256'
    )
    matrixfile = trusted(
        d,
        'station_site_matrix_file',
        'station_site_matrix_sha256'
    )
    assignmentfile = trusted(
        d, 'assignment_csv', 'assignment_csv_sha256'
    )
    routesfile = trusted(
        a, 'roundtrip_csv', 'roundtrip_csv_sha256'
    )

    if abs(
        float(b['assumed_charge_efficiency']) - 0.9
    ) > 1e-10:
        raise RuntimeError(
            'Charging efficiency differs'
        )

    # Select 20 stations across the accessibility range.
    station_access = [
        (
            row['station_name'],
            float(row['station_to_charger_km'])
        )
        for row in rows(accessfile)
    ]

    if (
        len(station_access) != 101
        or len(set(
            name for name, _ in station_access
        )) != 101
    ):
        raise RuntimeError(
            '101-station population changed'
        )

    ranked = sorted(
        station_access,
        key=lambda item: (item[1], item[0])
    )

    ranks = np.rint(
        np.linspace(0, 100, 20)
    ).astype(int)

    names = sorted(
        ranked[int(rank)][0]
        for rank in ranks
    )

    selected = set(names)

    matrix = {
        name: [] for name in names
    }

    for row in rows(matrixfile):
        name = row['station_name']

        if name in selected:
            matrix[name].append((
                int(row['charger_road_node_osm_id']),
                float(row['station_to_site_km']),
                float(row['site_to_station_km'])
            ))

    sites_osm = [
        record[0]
        for record in matrix[names[0]]
    ]

    if (
        len(sites_osm) != 357
        or len(set(sites_osm)) != 357
    ):
        raise RuntimeError(
            'Charger site count changed'
        )

    if any(
        [record[0] for record in matrix[name]]
        != sites_osm
        for name in names
    ):
        raise RuntimeError(
            'Matrix site order differs'
        )

    out_ref = np.asarray([
        [
            item[1]
            for item in matrix[name]
        ]
        for name in names
    ]) * 1000

    back_ref = np.asarray([
        [
            item[2]
            for item in matrix[name]
        ]
        for name in names
    ]) * 1000

    assignments = {}

    for row in rows(assignmentfile):
        if (
            row['station_name'] in selected
            and row['loss_unit'] == 'road_node_proxy'
            and float(row['loss_fraction']) == 0
            and int(row['replicate']) == 1
            and int(row['assumed_ports_per_proxy']) == 1
        ):
            name = row['station_name']

            if (
                name in assignments
                or int(row['assigned']) != 1
            ):
                raise RuntimeError(
                    'Bad baseline site assignment'
                )

            assignments[name] = int(
                row['site_position']
            )

    if set(assignments) != selected:
        raise RuntimeError(
            'Baseline assignment incomplete'
        )

    weights = Counter(
        row['station_name']
        for row in rows(routesfile)
    )

    if (
        sum(weights.values()) != 16480
        or len(weights) != 101
    ):
        raise RuntimeError(
            'Real 2025 pair weights changed'
        )

    pilot_weights = np.asarray([
        weights[name]
        for name in names
    ])

    print(
        '[LIVE] Pilot:',
        len(names),
        'stations;',
        int(pilot_weights.sum()),
        'historical station-incident pairs represented',
        flush=True
    )

    sys.path.insert(
        0,
        str(R / 'src/cities')
    )

    from stage10e_london_incident_pilot import (
        read_db,
        load_graph,
        load_stations
    )

    db = read_db(G)

    try:
        graph, index, labels, largest, graph_info = (
            load_graph(db)
        )

        stations = load_stations(
            index, labels, largest
        )

    finally:
        db.close()

    station_nodes = {}

    for item in stations.values():
        if item['name'] in selected:
            if (
                item['name'] in station_nodes
                or not item['scc']
            ):
                raise RuntimeError(
                    'Invalid fire station snap'
                )

            station_nodes[item['name']] = int(
                item['index']
            )

    if set(station_nodes) != selected:
        raise RuntimeError(
            'Not all pilot stations snapped'
        )

    station_indices = [
        station_nodes[name]
        for name in names
    ]

    site_indices = [
        int(index[osm])
        for osm in sites_osm
    ]

    if (
        len(set(site_indices)) != 357
        or any(
            int(labels[i]) != int(largest)
            for i in site_indices
        )
    ):
        raise RuntimeError(
            'Site proxy SCC mismatch'
        )

    # Recompute and verify the original directed graph.
    o0, r0, predecessors = distances(
        graph,
        station_indices,
        site_indices,
        True
    )

    delta_out = float(
        np.max(np.abs(o0 - out_ref))
    )
    delta_back = float(
        np.max(np.abs(r0 - back_ref))
    )

    if max(delta_out, delta_back) > 0.02:
        raise RuntimeError(
            f'Stage 14B graph mismatch '
            f'{delta_out},{delta_back} metres'
        )

    # Select one representative road arc per station.
    anchors = []
    anchor_rows = []

    for i, name in enumerate(names):
        j = assignments[name]

        if station_indices[i] == site_indices[j]:
            j = next(
                int(k)
                for k in np.argsort(o0[i] + r0[i])
                if station_indices[i] != site_indices[int(k)]
            )

        path = anchor_path(
            predecessors[i],
            station_indices[i],
            site_indices[j]
        )

        midpoint = (len(path) - 1) // 2

        edge = (
            int(path[midpoint]),
            int(path[midpoint + 1])
        )

        duplicate = int(
            edge in anchors
        )

        if not duplicate:
            anchors.append(edge)

        anchor_rows.append({
            'station_name': name,
            'site_position': j,
            'path_directed_edges': len(path) - 1,
            'from_graph_node_index': edge[0],
            'to_graph_node_index': edge[1],
            'duplicate_anchor': duplicate,
            'observed_road_closure': 0
        })

    write(ANCHORS, anchor_rows)
    del predecessors

    print(
        '[LIVE] Original graph revalidated;',
        'targeted arcs:',
        len(anchors),
        flush=True
    )

    profiles = {
        profile['label']: profile
        for profile in a['profiles']
    }

    medians = {
        source: float(
            b['tasks'][key]['distribution'][
                'observed_ac_kwh_cap_50kw'
            ]['median']
        )
        for source, key in (
            ('EPFL', 'epfl'),
            ('KIT', 'kit')
        )
    }

    cases = [
        (
            tag,
            source,
            pname,
            soc,
            medians[source]
        )
        for tag, pname, soc in (
            ('M_15', 'scenario_M', 0.15),
            ('H_25', 'scenario_H', 0.25)
        )
        for source in ('EPFL', 'KIT')
    ]

    # Paired site-loss masks reused across road designs.
    site_masks = []

    for loss, reps in (
        (0.0, 1),
        (0.5, 3),
        (0.9, 3),
        (1.0, 1)
    ):
        for rep in range(1, reps + 1):
            seed = (
                20261108
                + int(100 * loss) * 100
                + rep
            )

            keep = np.ones(
                357, dtype=bool
            )

            if loss:
                removed = np.random.default_rng(
                    seed
                ).choice(
                    357,
                    size=round(357 * loss),
                    replace=False
                )

                keep[removed] = False

            site_masks.append(
                (loss, rep, seed, keep)
            )

    summary = []
    station_results = []
    road_variants = 0

    for road_label, fraction, reps in (
        ('intact', 0.0, 1),
        ('half_anchor_arcs', 0.5, 3),
        ('all_anchor_arcs', 1.0, 1)
    ):
        for road_rep in range(1, reps + 1):
            seed = (
                20261108
                + int(fraction * 100) * 1000
                + road_rep
            )

            if fraction == 0:
                selected_arcs = []

            elif fraction == 1:
                selected_arcs = list(anchors)

            else:
                ids = np.random.default_rng(
                    seed
                ).choice(
                    len(anchors),
                    size=round(len(anchors) * fraction),
                    replace=False
                )

                selected_arcs = [
                    anchors[int(k)]
                    for k in sorted(ids)
                ]

            disrupted, removed_count = blocked_graph(
                graph,
                selected_arcs
            )

            if not selected_arcs:
                outbound, returning = o0, r0

            else:
                print(
                    '[LIVE] Road scenario:',
                    road_label,
                    'rep:',
                    road_rep,
                    'closed directed arcs:',
                    removed_count,
                    flush=True
                )

                outbound, returning, _ = distances(
                    disrupted,
                    station_indices,
                    site_indices
                )

                if (
                    np.any(outbound + 0.02 < o0)
                    or np.any(returning + 0.02 < r0)
                ):
                    raise RuntimeError(
                        'Removing arcs shortened a route'
                    )

            road_variants += 1

            for (
                site_loss,
                site_rep,
                site_seed,
                keep
            ) in site_masks:

                best, chosen_site, reachable, within5 = (
                    nearest(
                        outbound, returning, keep
                    )
                )

                initial, _, previous_reachable, _ = (
                    nearest(o0, r0, keep)
                )

                paired = (
                    reachable & previous_reachable
                )

                delta = (
                    best[paired] - initial[paired]
                ) / 1000

                if (
                    len(delta)
                    and np.min(delta) < -0.00005
                ):
                    raise RuntimeError(
                        'Road failure made a route shorter'
                    )

                median_delta = (
                    float(np.median(delta))
                    if len(delta) else None
                )

                median_best = (
                    float(
                        np.median(
                            best[reachable]
                        ) / 1000
                    )
                    if np.any(reachable)
                    else None
                )

                for i, name in enumerate(names):
                    site_j = (
                        int(chosen_site[i])
                        if reachable[i]
                        else -1
                    )

                    station_results.append({
                        'road_design': road_label,
                        'road_rep': road_rep,
                        'site_loss': site_loss,
                        'site_rep': site_rep,
                        'station_name': name,
                        'historical_pair_weight':
                            int(pilot_weights[i]),
                        'selected_site_osm':
                            sites_osm[site_j]
                            if site_j >= 0 else '',
                        'original_roundtrip_km':
                            round(
                                float(initial[i] / 1000), 6
                            )
                            if previous_reachable[i] else '',
                        'disrupted_roundtrip_km':
                            round(
                                float(best[i] / 1000), 6
                            )
                            if reachable[i] else '',
                        'newly_unreachable':
                            int(
                                previous_reachable[i]
                                and not reachable[i]
                            ),
                        'within_5km_each_leg':
                            int(within5[i])
                    })

                for (
                    tag,
                    source,
                    profile_name,
                    soc,
                    ac
                ) in cases:

                    physical, strict, positive = energy(
                        outbound,
                        returning,
                        keep,
                        profiles[profile_name],
                        soc,
                        ac
                    )

                    summary.append({
                        'road_design': road_label,
                        'road_anchor_fraction_removed':
                            fraction,
                        'road_rep': road_rep,
                        'road_seed': seed,
                        'road_anchor_arcs_chosen':
                            len(selected_arcs),
                        'directed_graph_arcs_removed':
                            removed_count,
                        'site_loss': site_loss,
                        'site_rep': site_rep,
                        'site_seed': site_seed,
                        'site_proxies_remaining':
                            int(keep.sum()),
                        'pilot_stations': len(names),
                        'historical_pair_weight_total':
                            int(pilot_weights.sum()),
                        'reachable_same_site_stations':
                            int(reachable.sum()),
                        'within_5km_each_leg_stations':
                            int(within5.sum()),
                        'roundtrip_at_most_10km_stations':
                            int((best <= 10000).sum()),
                        'weighted_reachable_fraction':
                            round(
                                float(
                                    pilot_weights[reachable].sum()
                                    / pilot_weights.sum()
                                ),
                                6
                            ),
                        'newly_disconnected_by_roads':
                            int(
                                (
                                    previous_reachable
                                    & ~reachable
                                ).sum()
                            ),
                        'median_paired_roundtrip_increase_km':
                            round(median_delta, 6)
                            if median_delta is not None else '',
                        'median_roundtrip_km':
                            round(median_best, 6)
                            if median_best is not None else '',
                        'vehicle_assumption': tag,
                        'measured_source': source,
                        'median_measured_ac_15min_kwh': ac,
                        'battery_gain_eta_090_kwh':
                            round(ac * 0.9, 6),
                        'physically_energy_reachable_stations':
                            physical,
                        'strict_reserve_reachable_stations':
                            strict,
                        'positive_net_energy_stations':
                            positive,
                        'observed_outage': 0,
                        'queues_included': 0
                    })

            print(
                '[LIVE] Road graph variants:',
                road_variants,
                '/ 5;',
                'scenario results:',
                len(summary),
                flush=True
            )

    if (
        road_variants != 5
        or len(summary) != 160
        or len(station_results) != 800
    ):
        raise RuntimeError(
            'Stage 14D scenario dimensions failed'
        )

    if any(
        item['site_proxies_remaining'] == 0
        and (
            item['reachable_same_site_stations']
            or item['positive_net_energy_stations']
        )
        for item in summary
    ):
        raise RuntimeError(
            '100% site loss sanity test failed'
        )

    write(OUT, summary)
    write(STATIONS, station_results)

    audit = {
        'stage': '0.14D',
        'status':
            'HYPOTHETICAL_ROAD_AND_SITE_FAILURE_PILOT_COMPLETED',
        'generated_utc':
            datetime.now(timezone.utc).isoformat(),
        'pilot_stations': names,
        'station_selection':
            '20 evenly spaced ranks by 2026 '
            'nearest-charger distance',
        'selected_2025_station_incident_pair_weight':
            int(pilot_weights.sum()),
        'full_2025_station_incident_pairs': 16480,
        'site_proxies': 357,
        'anchor_directed_arcs': len(anchors),
        'road_graph_variants': road_variants,
        'paired_site_loss_masks': len(site_masks),
        'paired_geography_scenarios': 40,
        'energy_scenario_rows': len(summary),
        'station_diagnostic_rows':
            len(station_results),
        'input_stage14b_sha256':
            sha(FILES[
                'stage14b_london_capacity_audit.json'
            ]),
        'input_stage14c_sha256':
            sha(FILES[
                'stage14c_energy_capacity_coupling_audit.json'
            ]),
        'graph_baseline_matrix_max_abs_error_m':
            max(delta_out, delta_back),
        'source_median_ac_50kw_cap_kwh': medians,
        'assumed_speed_kmh': 30,
        'assumed_charge_minutes': 15,
        'assumed_service_limit_minutes': 60,
        'measured_emergency_ev_charging': False,
        'real_outage_or_road_closure': False,
        'modeled_queues': False,
        'mission_completion_recomputed': False,
        'raw_sources_modified': False,
        'original_road_graph_modified': False,
        'caveats': [
            '20-station targeted corridor pilot, not citywide cascade evidence.',
            'Selected shortest-path arcs are hypothetical failures.',
            'Reverse directed arc removed where present.',
            '2026 chargers are not verified as available or compatible.',
            'Site loss masks are paired across road configurations.',
            'Passenger-car AC profiles use assumed 90% conversion.',
            'Best-site access excludes queues and simultaneous competition.',
            'Net positive energy does not establish mission completion.',
            'Pilot weighting is not a confidence interval.'
        ],
        'anchor_csv': str(
            ANCHORS.relative_to(R)
        ),
        'anchor_sha256': sha(ANCHORS),
        'summary_csv': str(
            OUT.relative_to(R)
        ),
        'summary_sha256': sha(OUT),
        'station_csv': str(
            STATIONS.relative_to(R)
        ),
        'station_sha256': sha(STATIONS)
    }

    temp = Path(str(AUDIT) + '.part')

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
