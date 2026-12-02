#!/usr/bin/env python3
"""Stage 0.16B: Topological route impact and exact 0.16A effect decomposition.

Pure counterfactual sensitivity, not empirical road-closure failure statistics.
No prior files are modified.
"""
import csv
import hashlib
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'
GRAPH = ROOT / 'data/processed/roads/london/london_roads.sqlite3'
A13 = T / 'stage13a_london_mission_energy_envelope.json'
A14B = T / 'stage14b_london_capacity_audit.json'
A15A = T / 'stage15a_full_london_joint_audit.json'
A15D = T / 'stage15d_dispatch_routes_audit.json'
A16A = T / 'stage16a_anchor_mask_audit.json'
NETWORK = T / 'stage16b_road_network_diagnostics.csv'
MECHANISMS = T / 'stage16b_paired_road_mechanisms.csv'
AUDIT = T / 'stage16b_topology_mechanism_audit.json'
N = 3096

sys.path.insert(0, str(ROOT / 'src/simulation'))
from stage14e_joint_mission_capacity import reroute, remove_arcs
from stage15d_dispatch_routes import multi_routes


def digest(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def read(p):
    with p.open(newline='', encoding='utf-8-sig') as f:
        yield from csv.DictReader(f)


def verify(meta, pathfield, hashfield):
    p = ROOT / meta[pathfield]
    if not p.is_file() or digest(p) != meta[hashfield]:
        raise ValueError('SHA256 provenance mismatch: ' + str(p))
    return p


def save(p, data):
    if not data:
        raise ValueError('Cannot save empty table')
    tmp = p.with_name(p.name + '.part')
    try:
        with tmp.open('w', encoding='utf-8', newline='') as f:
            w = csv.DictWriter(f, fieldnames=list(data[0]))
            w.writeheader()
            w.writerows(data)
        tmp.replace(p)
    finally:
        tmp.unlink(missing_ok=True)


def key(row):
    return (
        row['road_variant'],
        round(float(row['site_loss_fraction']), 2),
        int(row['site_replicate']),
        int(row['ports_per_site']),
        row['vehicle_profile']
    )


def pp(n):
    return 100.0 * n / N


def main():
    metas = [
        json.loads(p.read_text(encoding='utf-8'))
        for p in (A13, A14B, A15A, A15D, A16A)
    ]
    a, b, c, d, e = metas

    if (
        c.get('status') !=
        'FULL_101_STATION_JOINT_COUNTERFACTUAL_STRESS_COMPLETED'
        or d.get('status') !=
        'DISPATCH_ROUTE_RECOMPUTATION_VALIDATED'
        or e.get('status') !=
        'ALTERNATE_ROAD_ANCHOR_AND_SITE_MASK_SENSITIVITY_VERIFIED'
    ):
        raise ValueError('Upstream validation failed')

    if (
        e['input_stage15a_audit_sha256'] != digest(A15A)
        or e['input_stage15d_audit_sha256'] != digest(A15D)
    ):
        raise ValueError('Previous audit SHA chain mismatch')

    if not (
        e['scenario_results'] == 624
        and e['paired_road_summaries'] == 80
        and e['fire_stations'] == 101
        and e['holdout_pairs'] == N
        and e['exact_stage15g_scenario_controls'] == 64
        and e['exact_stage15d_baseline_controls'] == 16
    ):
        raise ValueError('Upstream cohort or reference counts changed')

    scenarios = list(
        read(verify(e, 'scenarios_csv', 'scenarios_sha256'))
    )
    summaries = list(
        read(verify(e, 'summary_csv', 'summary_sha256'))
    )
    original_arcs = list(
        read(verify(c, 'anchors_csv', 'anchors_sha256'))
    )
    alternatives = list(
        read(verify(e, 'alternatives_csv', 'alternatives_sha256'))
    )
    original_missions = list(
        read(verify(a, 'roundtrip_csv', 'roundtrip_csv_sha256'))
    )
    original_matrix = list(
        read(verify(
            b, 'station_site_matrix_file',
            'station_site_matrix_sha256'
        ))
    )
    previous_dispatch = list(
        read(verify(d, 'details_csv', 'details_sha256'))
    )

    if not (
        len(scenarios) == 624
        and len(summaries) == 80
        and len(original_arcs) == 101
        and len(alternatives) == 404
        and len(original_missions) == 16480
    ):
        raise ValueError('Unexpected upstream table sizes')

    lookup = {}

    for row in scenarios:
        k = key(row)
        if k in lookup:
            raise ValueError('Duplicate 0.16A scenario: ' + str(k))
        lookup[k] = row

    if len(lookup) != 624:
        raise ValueError('Incomplete unique scenario grid')

    summary_lookup = {}

    for row in summaries:
        k = (
            row['road_variant'],
            round(float(row['site_loss_fraction']), 2),
            int(row['ports_per_site']),
            row['vehicle_profile']
        )
        if k in summary_lookup:
            raise ValueError('Duplicate 0.16A summary')
        summary_lookup[k] = row

    mechanism_rows = []
    summary_checks = 0

    for k, previous in sorted(summary_lookup.items()):
        road, loss, ports, profile = k
        reps = (
            (1,) if loss in (0., 1.)
            else tuple(range(1, 13))
        )

        effects = defaultdict(list)

        for rep in reps:
            target = lookup[
                (road, loss, rep, ports, profile)
            ]
            control = lookup[
                ('intact', loss, rep, ports, profile)
            ]

            if (
                int(target['site_seed']) !=
                int(control['site_seed'])
                or target['site_mask_source'] !=
                control['site_mask_source']
            ):
                raise ValueError('Site mask pairing mismatch')

            f0 = int(
                control[
                    'disrupted_geometry_refit_strict_feasible_pairs'
                ]
            )
            f1 = int(
                target['old_geometry_strict_feasible_pairs']
            )
            f2 = int(
                target[
                    'disrupted_geometry_frozen_strict_feasible_pairs'
                ]
            )
            f3 = int(
                target[
                    'disrupted_geometry_refit_strict_feasible_pairs'
                ]
            )

            # F0 and F1 use separately trained assignments.
            # F1 > F0 can occur through training-only reassignment
            # even though no physical road route is improved.
            # F2 and F1 share the same assignment, so F2 <= F1.
            if not (
                0 <= f0 <= N
                and 0 <= f2 <= f1 <= N
                and 0 <= f3 <= N
            ):
                raise ValueError(
                    'Invalid physical feasibility ordering: '
                    + str((k, f0, f1, f2, f3))
                )

            pieces = {
                'charger_access': f1 - f0,
                'dispatch_route': f2 - f1,
                'train_refit': f3 - f2,
                'total': f3 - f0
            }

            if (
                pieces['charger_access']
                + pieces['dispatch_route']
                + pieces['train_refit']
                != pieces['total']
            ):
                raise ValueError('Non-additive decomposition')

            for name, value in pieces.items():
                effects[name].append(pp(value))

        observed = np.asarray(
            effects['total'], dtype=float
        )

        for name, value in (
            ('paired_mean_road_effect_pp', np.mean(observed)),
            ('paired_median_road_effect_pp', np.median(observed)),
            ('min_road_effect_pp', np.min(observed)),
            ('max_road_effect_pp', np.max(observed))
        ):
            if abs(
                float(previous[name])
                - round(float(value), 6)
            ) > 1e-6:
                raise ValueError(
                    '0.16A summary mismatch: ' + str(k) + ' ' + name
                )

        if len(reps) != int(previous['mask_replicates']):
            raise ValueError('Missing replicates')

        summary_checks += 1

        row = {
            'road_variant': road,
            'site_loss_fraction': loss,
            'ports_per_site': ports,
            'vehicle_profile': profile,
            'mask_replicates': len(reps)
        }

        for name, values in effects.items():
            z = np.asarray(values, dtype=float)
            row[name + '_mean_pp'] = round(
                float(np.mean(z)), 6
            )
            row[name + '_median_pp'] = round(
                float(np.median(z)), 6
            )
            row[name + '_min_pp'] = round(
                float(np.min(z)), 6
            )
            row[name + '_max_pp'] = round(
                float(np.max(z)), 6
            )

        mechanism_rows.append(row)

    if summary_checks != 80:
        raise ValueError('Incomplete paired summary checks')

    print(
        '[LIVE] Exactly reproduced all 80 '
        'Stage16A paired road effects',
        flush=True
    )

    names = sorted({
        r['station_name']
        for r in original_arcs
    })

    if len(names) != 101:
        raise ValueError('Original station names changed')

    group = defaultdict(list)

    for row in original_matrix:
        group[row['station_name']].append(row)

    sites_osm = [
        int(r['charger_road_node_osm_id'])
        for r in group[names[0]]
    ]

    if (
        len(sites_osm) != 357
        or len(set(sites_osm)) != 357
        or any(
            [
                int(r['charger_road_node_osm_id'])
                for r in group[name]
            ] != sites_osm
            for name in names
        )
    ):
        raise ValueError('Charger matrix ordering changed')

    reference_out = np.asarray([
        [
            float(r['station_to_site_km']) * 1000
            for r in group[name]
        ]
        for name in names
    ])

    reference_back = np.asarray([
        [
            float(r['site_to_station_km']) * 1000
            for r in group[name]
        ]
        for name in names
    ])

    edge_sets = {
        'original101': [
            (
                int(r['source_graph_node_index']),
                int(r['target_graph_node_index'])
            )
            for r in original_arcs
        ]
    }

    positions = {}

    for r in alternatives:
        road = r['road_variant']
        edge_sets.setdefault(road, []).append((
            int(r['from_graph_node']),
            int(r['to_graph_node'])
        ))
        positions.setdefault(road, []).append(
            float(r['path_position_fraction'])
        )

    if set(edge_sets) != {
        'original101',
        'corridor_q25',
        'corridor_q50',
        'corridor_q75',
        'corridor_q50_repeat'
    }:
        raise ValueError('Alternative road set names changed')

    if any(
        len(edges) != 101
        or len(set(edges)) != 101
        for edges in edge_sets.values()
    ):
        raise ValueError('Road sets contain duplicate arcs')

    holdout = [
        r for r in original_missions
        if r['split'] == 'holdout'
    ]

    if len(holdout) != N:
        raise ValueError('Holdout population changed')

    wanted = {
        r['incident_number']
        for r in holdout
    }

    incident_snaps = {}

    snap_path = (
        T / 'london_2025_incident_road_snap.csv'
    )

    for r in read(snap_path):
        incident = r['incident_number']

        if incident not in wanted:
            continue

        if (
            incident in incident_snaps
            or any(
                r[field] != '1'
                for field in (
                    'strict_eligible',
                    'in_largest_scc',
                    'within_150m'
                )
            )
        ):
            raise ValueError('Bad incident road snap')

        incident_snaps[incident] = int(
            r['nearest_node_id']
        )

    if wanted != set(incident_snaps):
        raise ValueError('Incident snapping incomplete')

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
            graph,
            node_index,
            labels,
            largest,
            info
        ) = load_graph(db)

        stations = load_stations(
            node_index, labels, largest
        )

    finally:
        db.close()

    station_lookup = {
        r['name']: int(r['index'])
        for r in stations.values()
    }

    if not set(names).issubset(station_lookup):
        raise ValueError('Fire station lookup mismatch')

    st_nodes = [
        station_lookup[name]
        for name in names
    ]

    site_nodes = [
        int(node_index[osm])
        for osm in sites_osm
    ]

    incident_nodes = np.asarray([
        int(node_index[
            incident_snaps[r['incident_number']]
        ])
        for r in holdout
    ], dtype=np.int64)

    all_nodes = (
        st_nodes
        + site_nodes
        + list(incident_nodes)
    )

    if any(
        int(labels[i]) != int(largest)
        for i in all_nodes
    ):
        raise ValueError('Nodes outside largest SCC')

    mission_groups = defaultdict(list)

    for i, r in enumerate(holdout):
        mission_groups[
            r['station_name']
        ].append(i)

    mission_groups = {
        name: np.asarray(indices, dtype=np.int64)
        for name, indices in mission_groups.items()
    }

    base_out, base_back = multi_routes(
        graph,
        station_lookup,
        names,
        incident_nodes,
        mission_groups,
        'original_holdout'
    )

    expected_out = np.asarray([
        float(r['outbound_distance_m'])
        for r in holdout
    ])

    expected_back = np.asarray([
        float(r['return_distance_m'])
        for r in holdout
    ])

    original_error = max(
        float(np.max(abs(base_out - expected_out))),
        float(np.max(abs(base_back - expected_back)))
    )

    if original_error > .02:
        raise ValueError('Original mission paths differ')

    site_out0, site_back0 = reroute(
        graph,
        st_nodes,
        site_nodes
    )

    station_site_error = max(
        float(np.max(abs(site_out0 - reference_out))),
        float(np.max(abs(site_back0 - reference_back)))
    )

    if station_site_error > .02:
        raise ValueError('Station-site matrix differs')

    original_holdout = {}

    for r in previous_dispatch:
        if (
            r['road_case'] != 'all_anchor_arcs'
            or r['cohort'] != 'holdout'
        ):
            continue

        k = (
            r['station_name'],
            r['incident_number']
        )

        if k in original_holdout:
            raise ValueError('Duplicate 15D reference')

        original_holdout[k] = r

    if len(original_holdout) != N:
        raise ValueError('Incomplete 15D reference')

    in_degree = np.diff(
        graph.tocsc().indptr
    )
    out_degree = np.diff(
        graph.indptr
    )

    network_rows = []

    scenario_order = (
        'intact',
        'original101',
        'corridor_q25',
        'corridor_q50',
        'corridor_q75',
        'corridor_q50_repeat'
    )

    for road in scenario_order:
        edges = edge_sets.get(road, [])
        altered, removed = remove_arcs(
            graph, edges
        )

        if edges:
            site_out, site_back = reroute(
                altered,
                st_nodes,
                site_nodes
            )

            mission_out, mission_back = multi_routes(
                altered,
                station_lookup,
                names,
                incident_nodes,
                mission_groups,
                road + '_holdout'
            )

        else:
            site_out, site_back = (
                site_out0, site_back0
            )
            mission_out, mission_back = (
                base_out, base_back
            )

        site_ok = (
            np.isfinite(site_out)
            & np.isfinite(site_back)
        )
        mission_ok = (
            np.isfinite(mission_out)
            & np.isfinite(mission_back)
        )

        if np.any(
            site_ok
            & (
                (site_out < site_out0 - .03)
                | (site_back < site_back0 - .03)
            )
        ):
            raise ValueError(
                'Closure shortened a charger route'
            )

        if np.any(
            mission_ok
            & (
                (mission_out < base_out - .03)
                | (mission_back < base_back - .03)
            )
        ):
            raise ValueError(
                'Closure shortened a mission route'
            )

        site_delta = (
            site_out + site_back
            - site_out0 - site_back0
        )[site_ok]

        mission_delta = (
            mission_out + mission_back
            - base_out - base_back
        )[mission_ok]

        if road == 'original101':
            for i, r in enumerate(holdout):
                prev = original_holdout[
                    (
                        r['station_name'],
                        r['incident_number']
                    )
                ]

                if (
                    int(prev['path_reachable_after_loss'])
                    != int(mission_ok[i])
                ):
                    raise ValueError(
                        'Stage15D reachability mismatch'
                    )

                if mission_ok[i]:
                    extra = (
                        mission_out[i] + mission_back[i]
                        - base_out[i] - base_back[i]
                    )

                    if abs(
                        float(prev['extra_roundtrip_m'])
                        - float(extra)
                    ) > .02:
                        raise ValueError(
                            'Stage15D detour mismatch'
                        )

        src_degree = [
            int(out_degree[i])
            for i, j in edges
        ]

        dst_degree = [
            int(in_degree[j])
            for i, j in edges
        ]

        record = {
            'road_variant': road,
            'targeted_directed_edges': len(edges),
            'directed_graph_edges_removed': removed,
            'median_selected_corridor_position':
                round(
                    float(np.median(positions[road])), 6
                ) if road in positions else '',
            'median_edge_source_outdegree':
                round(
                    float(np.median(src_degree)), 3
                ) if src_degree else '',
            'median_edge_target_indegree':
                round(
                    float(np.median(dst_degree)), 3
                ) if dst_degree else '',
            'station_site_pairs':
                len(names) * len(sites_osm),
            'station_site_newly_inaccessible_pairs':
                int((~site_ok).sum()),
            'station_site_pairs_roundtrip_detoured_over_10m':
                int(np.sum(site_delta > 10)),
            'station_site_median_extra_km_reachable':
                round(
                    float(np.median(site_delta / 1000)), 6
                ),
            'station_site_p95_extra_km_reachable':
                round(
                    float(np.percentile(site_delta / 1000, 95)), 6
                ),
            'stations_without_any_reachable_site':
                int(np.sum(~site_ok.any(axis=1))),
            'holdout_mission_pairs': N,
            'holdout_newly_unreachable_pairs':
                int((~mission_ok).sum()),
            'holdout_detoured_over_10m_pairs':
                int(np.sum(mission_delta > 10)),
            'holdout_median_extra_km_reachable':
                round(
                    float(np.median(mission_delta / 1000)), 6
                ),
            'holdout_p95_extra_km_reachable':
                round(
                    float(np.percentile(
                        mission_delta / 1000, 95
                    )), 6
                ),
            'observed_road_outages': 0
        }

        network_rows.append(record)

        print(
            '[LIVE] Road:', road,
            '| Charger route detours:',
            record[
                'station_site_pairs_roundtrip_detoured_over_10m'
            ],
            '| Incident route detours:',
            record['holdout_detoured_over_10m_pairs'],
            '| Newly unreachable incidents:',
            record['holdout_newly_unreachable_pairs'],
            flush=True
        )

    if (
        len(network_rows) != 6
        or len(mechanism_rows) != 80
    ):
        raise ValueError('Final dimensions mismatch')

    if (
        network_rows[0][
            'holdout_detoured_over_10m_pairs'
        ] != 0
    ):
        raise ValueError('Intact-road control failed')

    save(NETWORK, network_rows)
    save(MECHANISMS, mechanism_rows)

    report = {
        'stage': '0.16B',
        'status':
            'ROAD_TOPOLOGY_AND_PAIRED_MECHANISMS_VERIFIED',
        'utc': datetime.now(timezone.utc).isoformat(),
        'stations': 101,
        'holdout_pairs': N,
        'road_variants': len(network_rows),
        'scenario_cells_reused': len(lookup),
        'paired_decomposition_groups':
            len(mechanism_rows),
        'exact_stage16a_summary_checks':
            summary_checks,
        'stage15d_incident_geometry_checks':
            len(original_holdout),
        'original_mission_distance_max_error_m':
            original_error,
        'original_station_site_matrix_max_error_m':
            station_site_error,
        'source_stage16a_audit_sha256':
            digest(A16A),
        'network_csv':
            str(NETWORK.relative_to(ROOT)),
        'network_sha256':
            digest(NETWORK),
        'mechanisms_csv':
            str(MECHANISMS.relative_to(ROOT)),
        'mechanisms_sha256':
            digest(MECHANISMS),
        'limitations': [
            'Road sets are constructed corridor scenarios, not observed failures.',
            'Degrees and detours are descriptions, not causal explanations.',
            'Five closure sets do not establish a population relationship with corridor position.',
            'Loss masks are fixed descriptive draws, not independent outage-rate observations.',
            'Real operational status of charger proxies is unverified.',
            'Vehicle and route timing assumptions are hypothetical.'
        ],
        'raw_sources_modified': False,
        'earlier_results_modified': False,
        'manuscript_modified': False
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

    print(
        '[LIVE] 0.16B completed:',
        len(network_rows),
        'topology rows and',
        len(mechanism_rows),
        'paired mechanism groups',
        flush=True
    )


if __name__ == '__main__':
    main()
