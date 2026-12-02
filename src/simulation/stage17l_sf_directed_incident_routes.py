#!/usr/bin/env python3
"""FromNCharge 0.17L: directed road accessibility.

40 hypothetical station origins and observed 2025 incident locations.
Actual 2025 vehicle departure stations are not known.
No source data or previous results are modified.
"""

import csv
import hashlib
import json
import math
import sqlite3
from array import array
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components, dijkstra
from scipy.spatial import cKDTree

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

DB = ROOT / (
    'data/processed/roads/san_francisco/'
    'san_francisco_roads.sqlite3'
)

E = T / 'stage17e_sf_canonical_cohorts_audit.json'
I = T / 'stage17i_sf_station_road_snap_audit.json'
J = T / 'stage17j_sf_directed_graph_preflight_audit.json'
K = T / 'stage17k_sf_road_orientation_audit.json'

OUT = T / 'stage17l_sf_hypothetical_station_incident_routes.csv'
AUDIT = T / 'stage17l_sf_directed_incident_accessibility_audit.json'


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1048576), b''):
            h.update(block)
    return h.hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def read_csv(path):
    with path.open(newline='', encoding='utf-8') as f:
        yield from csv.DictReader(f)


def xy(lat, lon):
    return np.column_stack((
        (lon + 122.42) * 88000.0,
        (lat - 37.77) * 111200.0
    ))


def percentile(values, q):
    if len(values) == 0:
        return None
    return round(float(np.percentile(values, q)), 3)


def verify_upstream():
    e, i, j, k = [
        read_json(path)
        for path in (E, I, J, K)
    ]

    assert all(
        x['project_root'] == str(ROOT)
        for x in (e, i, j, k)
    )

    assert e['status'] == (
        'SF_INCIDENT_AND_RESPONSE_COHORTS_VERIFIED'
    )
    assert i['status'] == (
        'SF_STATION_TO_ROAD_NODE_PROXIMITY_AUDITED'
    )
    assert j['status'] == (
        'SF_STATION_DIRECTED_EDGE_INCIDENCE_AUDITED'
    )
    assert k['status'] == (
        'SF_STORED_EDGE_ORIENTATION_DIAGNOSED_NOT_ROUTE_VALIDATED'
    )

    assert j['stage17i_audit_sha256'] == sha(I)
    assert k['stage17j_audit_sha256'] == sha(J)
    assert k['road_rows'] == 2754490

    assert sha(ROOT / e['incident_table']) == (
        e['incident_table_sha256']
    )
    assert sha(ROOT / i['snap_csv']) == (
        i['snap_csv_sha256']
    )

    return e, i, j, k


def lookup(sorted_ids, values):
    values = np.asarray(values, dtype=np.int64)
    indices = np.searchsorted(sorted_ids, values)

    if np.any(indices >= len(sorted_ids)):
        raise RuntimeError('OSM node ID outside graph table')

    if not np.array_equal(
        sorted_ids[indices], values
    ):
        raise RuntimeError(
            'OSM node ID not found in graph table'
        )

    return indices


def load_nodes(db):
    ids = array('q')
    latitudes = array('d')
    longitudes = array('d')

    cur = db.execute(
        'SELECT osm_id, lat, lon FROM road_nodes'
    )

    while True:
        batch = cur.fetchmany(150000)
        if not batch:
            break

        for osm, lat, lon in batch:
            ids.append(int(osm))
            latitudes.append(float(lat))
            longitudes.append(float(lon))

    nid = np.frombuffer(
        ids, dtype=np.int64
    ).copy()

    la = np.frombuffer(
        latitudes, dtype=np.float64
    ).copy()

    lo = np.frombuffer(
        longitudes, dtype=np.float64
    ).copy()

    order = np.argsort(nid)

    nid = nid[order]
    la = la[order]
    lo = lo[order]

    if len(nid) != 1443008:
        raise RuntimeError(
            'Road node count changed'
        )

    if np.any(nid[1:] == nid[:-1]):
        raise RuntimeError(
            'Duplicate OSM road-node IDs'
        )

    if not (
        np.isfinite(la).all()
        and np.isfinite(lo).all()
    ):
        raise RuntimeError(
            'Invalid road-node coordinates'
        )

    print(
        '[LIVE] Road nodes verified:',
        len(nid),
        flush=True
    )

    return nid, la, lo


def load_directed_graph(db, nodes):
    src = array('q')
    dst = array('q')
    lengths = array('d')

    cur = db.execute(
        'SELECT from_node, to_node, length_m '
        'FROM road_edges'
    )

    total = 0

    while True:
        batch = cur.fetchmany(150000)
        if not batch:
            break

        total += len(batch)

        for u, v, length in batch:
            src.append(int(u))
            dst.append(int(v))
            lengths.append(float(length))

        if total % 500000 < len(batch):
            print(
                '[LIVE] Road edges loaded:',
                total,
                flush=True
            )

    if total != 2754490:
        raise RuntimeError(
            'Road edge count changed'
        )

    u = lookup(
        nodes,
        np.frombuffer(src, dtype=np.int64)
    )
    v = lookup(
        nodes,
        np.frombuffer(dst, dtype=np.int64)
    )
    w = np.frombuffer(
        lengths, dtype=np.float64
    )

    if not np.all(
        np.isfinite(w) & (w > 0)
    ):
        raise RuntimeError(
            'Invalid road-edge length'
        )

    # Parallel directed arcs must use minimum length.
    # Summing duplicate arcs would create false distances.
    order = np.lexsort((v, u))

    u = u[order]
    v = v[order]
    w = w[order]

    beginning = np.empty(
        len(u), dtype=bool
    )
    beginning[0] = True
    beginning[1:] = (
        (u[1:] != u[:-1])
        | (v[1:] != v[:-1])
    )

    starts = np.flatnonzero(beginning)

    graph = csr_matrix(
        (
            np.minimum.reduceat(w, starts),
            (u[starts], v[starts])
        ),
        shape=(len(nodes), len(nodes))
    )

    graph.sort_indices()

    if graph.nnz != len(starts):
        raise RuntimeError(
            'Unexpected directed-arc aggregation'
        )

    print(
        '[LIVE] Directed graph constructed:',
        graph.shape,
        '| unique arcs:',
        graph.nnz,
        flush=True
    )

    return graph, total, graph.nnz


def load_events(path):
    events = []
    splits = Counter()
    all_rows = 0

    for r in read_csv(path):
        all_rows += 1
        cohort = r['cohort']
        splits[cohort] += 1

        if int(
            r['geocoded_valid_time_response_rows']
        ) < 1:
            continue

        lat = float(r['incident_latitude'])
        lon = float(r['incident_longitude'])

        if not (
            math.isfinite(lat)
            and math.isfinite(lon)
            and 37.3 <= lat <= 38.2
            and -123.2 <= lon <= -121.6
        ):
            raise RuntimeError(
                'Invalid eligible incident coordinate'
            )

        events.append((
            r['incident_number'],
            cohort,
            lat,
            lon,
            r['minimum_observed_dispatch_to_scene_seconds'],
            r['median_observed_dispatch_to_scene_seconds']
        ))

    if all_rows != 183325 or len(events) != 172835:
        raise RuntimeError(
            'Stage17E event counts changed'
        )

    if splits != Counter({
        'train': 136782,
        'holdout': 46543
    }):
        raise RuntimeError(
            'Train/holdout cohort changed'
        )

    if len({
        e[0] for e in events
    }) != len(events):
        raise RuntimeError(
            'Duplicate eligible incident'
        )

    print(
        '[LIVE] Eligible independent incidents:',
        len(events),
        flush=True
    )

    return events, all_rows, splits


def main():
    e, i, j, k = verify_upstream()

    stations = sorted(
        list(read_csv(ROOT / i['snap_csv'])),
        key=lambda x: int(x['station_number'])
    )

    if len(stations) != 40:
        raise RuntimeError(
            'Expected 40 station points'
        )

    if any(
        float(s['straight_line_snap_m']) > 100
        for s in stations
    ):
        raise RuntimeError(
            'Station geometric snap exceeds 100m'
        )

    events, all_rows, splits = load_events(
        ROOT / e['incident_table']
    )

    db = sqlite3.connect(
        'file:' + str(DB) + '?mode=ro',
        uri=True,
        timeout=30
    )

    try:
        db.execute('PRAGMA query_only=ON')
        nodes, lat, lon = load_nodes(db)
        graph, edges, unique_arcs = (
            load_directed_graph(db, nodes)
        )
    finally:
        db.close()

    tree = cKDTree(xy(lat, lon))

    event_lat = np.array(
        [r[2] for r in events]
    )
    event_lon = np.array(
        [r[3] for r in events]
    )

    _, event_indices = tree.query(
        xy(event_lat, event_lon),
        k=1,
        workers=1
    )

    event_indices = np.asarray(
        event_indices, dtype=np.int64
    )

    # Spherical distance to the selected graph node.
    a = np.radians(event_lat)
    b = np.radians(lat[event_indices])

    dlat = b - a
    dlon = np.radians(
        lon[event_indices] - event_lon
    )

    h = (
        np.sin(dlat / 2) ** 2
        + np.cos(a) * np.cos(b)
        * np.sin(dlon / 2) ** 2
    )

    snap_m = (
        12742017.6
        * np.arcsin(
            np.sqrt(np.minimum(1.0, h))
        )
    )

    station_osm = np.array(
        [
            int(s['nearest_osm_node_id'])
            for s in stations
        ],
        dtype=np.int64
    )

    station_indices = lookup(
        nodes, station_osm
    )

    print(
        '[LIVE] Incident snap distances p50/p90/p99:',
        percentile(snap_m, 50),
        percentile(snap_m, 90),
        percentile(snap_m, 99),
        flush=True
    )

    component_count, component_labels = (
        connected_components(
            graph,
            directed=True,
            connection='strong'
        )
    )

    component_sizes = np.bincount(
        component_labels
    )

    largest_component = int(
        np.argmax(component_sizes)
    )

    stations_largest = int(
        np.sum(
            component_labels[station_indices]
            == largest_component
        )
    )

    print(
        '[LIVE] Strong components:',
        component_count,
        '| largest component nodes:',
        int(component_sizes[largest_component]),
        '| stations in largest component:',
        stations_largest,
        flush=True
    )

    best_distance = np.full(
        len(events),
        np.inf,
        dtype=np.float64
    )

    best_station = np.full(
        len(events),
        -1,
        dtype=np.int16
    )

    station_reach = {}

    for position, (station, source) in enumerate(
        zip(stations, station_indices),
        start=1
    ):
        distances = dijkstra(
            graph,
            directed=True,
            indices=int(source),
            return_predecessors=False
        )

        event_distances = distances[
            event_indices
        ]

        reachable_count = int(
            np.count_nonzero(
                np.isfinite(event_distances)
            )
        )

        station_reach[
            station['station_number']
        ] = reachable_count

        better = (
            event_distances < best_distance
        )

        best_distance[better] = (
            event_distances[better]
        )

        best_station[better] = int(
            station['station_number']
        )

        print(
            f'[LIVE] Directed routing {position}/40',
            '| station:',
            station['station_number'],
            '| reachable events:',
            reachable_count,
            flush=True
        )

        del distances, event_distances

    reachable = np.isfinite(
        best_distance
    )

    thresholds = {}

    for threshold in (100, 250, 500):
        selected = (
            snap_m <= threshold
        )

        thresholds[str(threshold)] = {
            'event_count': int(
                np.count_nonzero(selected)
            ),
            'reachable_any_station': int(
                np.count_nonzero(
                    selected & reachable
                )
            ),
            'unreachable_all_stations': int(
                np.count_nonzero(
                    selected & ~reachable
                )
            )
        }

    core = (
        (snap_m <= 250)
        & reachable
    )

    if not core.any():
        raise RuntimeError(
            'No incident routable under 250m gate'
        )

    fields = [
        'incident_number',
        'cohort',
        'incident_latitude',
        'incident_longitude',
        'incident_road_node_osm_id',
        'incident_snap_distance_m',
        'nearest_hypothetical_station_number',
        'station_to_incident_directed_route_m',
        'road_graph_reachability',
        'observed_min_dispatch_to_scene_s',
        'observed_median_dispatch_to_scene_s',
        'real_vehicle_departure_station_verified'
    ]

    status_counts = Counter()
    tmp_csv = OUT.with_name(
        OUT.name + '.part'
    )

    try:
        with tmp_csv.open(
            'w', newline='', encoding='utf-8'
        ) as f:
            writer = csv.DictWriter(
                f, fieldnames=fields
            )
            writer.writeheader()

            for n, event in enumerate(events):
                if snap_m[n] > 250:
                    status = 'INCIDENT_SNAP_GT_250M'
                    station = ''
                    distance = ''

                elif not reachable[n]:
                    status = 'NO_DIRECTED_PATH_FROM_ANY_40'
                    station = ''
                    distance = ''

                else:
                    status = 'DIRECTED_ROUTE_FOUND'
                    station = str(
                        int(best_station[n])
                    )
                    distance = (
                        f'{best_distance[n]:.3f}'
                    )

                status_counts[status] += 1

                writer.writerow({
                    'incident_number': event[0],
                    'cohort': event[1],
                    'incident_latitude':
                        f'{event[2]:.6f}',
                    'incident_longitude':
                        f'{event[3]:.6f}',
                    'incident_road_node_osm_id':
                        str(nodes[event_indices[n]]),
                    'incident_snap_distance_m':
                        f'{snap_m[n]:.3f}',
                    'nearest_hypothetical_station_number':
                        station,
                    'station_to_incident_directed_route_m':
                        distance,
                    'road_graph_reachability':
                        status,
                    'observed_min_dispatch_to_scene_s':
                        event[4],
                    'observed_median_dispatch_to_scene_s':
                        event[5],
                    'real_vehicle_departure_station_verified':
                        'NO'
                })

        tmp_csv.replace(OUT)

    finally:
        tmp_csv.unlink(missing_ok=True)

    report = {
        'stage': '0.17L',
        'status':
            'SF_40_STATION_DIRECTIONAL_INCIDENT_ROUTING_VERIFIED',
        'project_root': str(ROOT),
        'generated_utc':
            datetime.now(timezone.utc).isoformat(),
        'source_17e_audit_sha256': sha(E),
        'source_17i_audit_sha256': sha(I),
        'source_17j_audit_sha256': sha(J),
        'source_17k_audit_sha256': sha(K),
        'road_sqlite_sha256': sha(DB),
        'road_node_count': len(nodes),
        'road_edge_rows': edges,
        'unique_directed_node_pairs':
            unique_arcs,
        'strongly_connected_component_count':
            int(component_count),
        'largest_strong_component_nodes':
            int(component_sizes[largest_component]),
        'stations_in_largest_strong_component':
            stations_largest,
        'station_count': 40,
        'other_unresolved_stations':
            [25, 33, 37, 48, 49],
        'all_2025_independent_incidents':
            all_rows,
        'eligible_2025_incidents':
            len(events),
        'source_incident_splits':
            dict(splits),
        'incident_snap_median_m':
            percentile(snap_m, 50),
        'incident_snap_p90_m':
            percentile(snap_m, 90),
        'incident_snap_p99_m':
            percentile(snap_m, 99),
        'incident_snap_max_m':
            round(float(snap_m.max()), 3),
        'snap_threshold_sensitivity_m':
            thresholds,
        'core_snap_threshold_m': 250,
        'core_incident_status_counts':
            dict(status_counts),
        'core_routable_event_count':
            int(np.count_nonzero(core)),
        'core_route_median_m':
            percentile(best_distance[core], 50),
        'core_route_p90_m':
            percentile(best_distance[core], 90),
        'station_reachable_event_counts':
            station_reach,
        'result_csv':
            str(OUT.relative_to(ROOT)),
        'result_sha256': sha(OUT),
        'hypothetical_origin_definition':
            'Minimum directed road distance among '
            '40 contemporary station points; '
            'not actual 2025 unit origins',
        'route_travel_time_observed_from_assigned_station':
            False,
        'electric_emergency_vehicle_mission_observed':
            False,
        'time_dependent_reversible_direction_modelled':
            False,
        'original_sources_modified': False,
        'previous_results_modified': False,
        'prism_modified': False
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

    print()
    print('========== FROMNCHARGE 0.17L ==========')

    for name in (
        'status',
        'road_node_count',
        'road_edge_rows',
        'unique_directed_node_pairs',
        'station_count',
        'eligible_2025_incidents',
        'core_incident_status_counts',
        'snap_threshold_sensitivity_m',
        'core_routable_event_count',
        'core_route_median_m',
        'core_route_p90_m',
        'stations_in_largest_strong_component'
    ):
        print(
            name.upper() + ':',
            report[name]
        )

    print(
        'RESULT_SHA256:',
        report['result_sha256']
    )
    print(
        'AUDIT_SHA256:',
        sha(AUDIT)
    )
    print('ACTUAL_DEPARTURE_STATION_VERIFIED: NO')
    print('SOURCE_DATA_MODIFIED: NO')
    print('PRISM_MODIFIED: NO')


if __name__ == '__main__':
    main()
