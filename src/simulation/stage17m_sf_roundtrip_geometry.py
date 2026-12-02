#!/usr/bin/env python3
"""FromNCharge 0.17M: directed return-to-same-station geometry.

Observed 2025 incident locations and contemporary station proxies.
Historical vehicle departures and EV success are NOT observed.
"""
import csv
import hashlib
import json
import sqlite3
from array import array
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

DB = ROOT / (
    'data/processed/roads/san_francisco/'
    'san_francisco_roads.sqlite3'
)

L = T / (
    'stage17l_sf_directed_incident_accessibility_audit.json'
)

I = T / (
    'stage17i_sf_station_road_snap_audit.json'
)

OUT = T / (
    'stage17m_sf_directed_roundtrip_mission_geometry.csv'
)

AUDIT = T / (
    'stage17m_sf_directed_roundtrip_geometry_audit.json'
)


def sha(path):
    h = hashlib.sha256()

    with path.open('rb') as f:
        for part in iter(
            lambda: f.read(1048576), b''
        ):
            h.update(part)

    return h.hexdigest()


def load_audits():
    l = json.loads(L.read_text(encoding='utf-8'))
    i = json.loads(I.read_text(encoding='utf-8'))

    if l.get('status') != (
        'SF_40_STATION_DIRECTIONAL_INCIDENT_ROUTING_VERIFIED'
    ):
        raise RuntimeError('Stage17L not verified')

    if (
        l.get('project_root') != str(ROOT)
        or i.get('project_root') != str(ROOT)
    ):
        raise RuntimeError('Wrong project root')

    if l.get('source_17i_audit_sha256') != sha(I):
        raise RuntimeError('17I provenance mismatch')

    if sha(ROOT / l['result_csv']) != l['result_sha256']:
        raise RuntimeError('17L output SHA mismatch')

    if sha(ROOT / i['snap_csv']) != i['snap_csv_sha256']:
        raise RuntimeError('17I station SHA mismatch')

    if sha(DB) != l['road_sqlite_sha256']:
        raise RuntimeError('Road database SHA mismatch')

    if (
        l['road_node_count'] != 1443008
        or l['road_edge_rows'] != 2754490
        or l['station_count'] != 40
        or l['eligible_2025_incidents'] != 172835
    ):
        raise RuntimeError('Unexpected upstream cohort')

    return l, i


def load_csv(path):
    with path.open(
        newline='', encoding='utf-8'
    ) as f:
        yield from csv.DictReader(f)


def index_lookup(sorted_ids, requested):
    requested = np.asarray(
        requested, dtype=np.int64
    )

    result = np.searchsorted(
        sorted_ids, requested
    )

    if np.any(result >= len(sorted_ids)):
        raise RuntimeError(
            'Graph node outside search range'
        )

    if not np.array_equal(
        sorted_ids[result], requested
    ):
        raise RuntimeError('Graph node ID mismatch')

    return result


def load_graph():
    conn = sqlite3.connect(
        'file:' + str(DB) + '?mode=ro',
        uri=True,
        timeout=30
    )

    try:
        conn.execute('PRAGMA query_only=ON')

        node_arr = array('q')

        for (node,) in conn.execute(
            'SELECT osm_id FROM road_nodes'
        ):
            node_arr.append(int(node))

        ids = np.frombuffer(
            node_arr, dtype=np.int64
        ).copy()

        ids.sort()

        if (
            len(ids) != 1443008
            or np.any(ids[1:] == ids[:-1])
        ):
            raise RuntimeError('Invalid road-node IDs')

        print(
            '[LIVE] Road nodes verified:',
            len(ids),
            flush=True
        )

        u_arr = array('q')
        v_arr = array('q')
        w_arr = array('d')

        cursor = conn.execute(
            'SELECT from_node,to_node,length_m '
            'FROM road_edges'
        )

        n = 0

        while True:
            batch = cursor.fetchmany(150000)

            if not batch:
                break

            n += len(batch)

            for u, v, w in batch:
                u_arr.append(int(u))
                v_arr.append(int(v))
                w_arr.append(float(w))

            if n % 600000 < len(batch):
                print(
                    '[LIVE] Road edges loaded:',
                    n,
                    flush=True
                )

        if n != 2754490:
            raise RuntimeError(
                'Changed road-edge count'
            )

    finally:
        conn.close()

    u = index_lookup(
        ids,
        np.frombuffer(u_arr, dtype=np.int64)
    )

    v = index_lookup(
        ids,
        np.frombuffer(v_arr, dtype=np.int64)
    )

    w = np.frombuffer(
        w_arr, dtype=np.float64
    )

    if not np.all(
        np.isfinite(w) & (w > 0)
    ):
        raise RuntimeError(
            'Invalid directed edge weights'
        )

    # Preserve the minimum weight among parallel arcs.
    order = np.lexsort((v, u))

    u = u[order]
    v = v[order]
    w = w[order]

    start = np.empty(len(u), dtype=bool)
    start[0] = True
    start[1:] = (
        (u[1:] != u[:-1])
        | (v[1:] != v[:-1])
    )

    first = np.flatnonzero(start)

    graph = csr_matrix(
        (
            np.minimum.reduceat(w, first),
            (u[first], v[first])
        ),
        shape=(len(ids), len(ids))
    )

    graph.sort_indices()

    if graph.nnz != 2754488:
        raise RuntimeError(
            'Directed arc count differs from 17L'
        )

    # Dijkstra on the reversed graph, starting at a station,
    # equals incident -> station distance in the original.
    reverse = graph.transpose().tocsr()

    print(
        '[LIVE] Directed graph and reverse ready:',
        graph.nnz,
        flush=True
    )

    return ids, graph, reverse


def percentile(values, q):
    if len(values) == 0:
        return None

    return round(
        float(np.percentile(values, q)),
        3
    )


def main():
    l, i = load_audits()

    stations = sorted(
        load_csv(ROOT / i['snap_csv']),
        key=lambda x: int(x['station_number'])
    )

    if len(stations) != 40:
        raise RuntimeError('Expected 40 stations')

    events = list(
        load_csv(ROOT / l['result_csv'])
    )

    if len(events) != 172835:
        raise RuntimeError(
            'Stage17L incident count mismatch'
        )

    ids, graph, reverse_graph = load_graph()

    station_indices = index_lookup(
        ids,
        [
            int(s['nearest_osm_node_id'])
            for s in stations
        ]
    )

    incident_indices = index_lookup(
        ids,
        [
            int(x['incident_road_node_osm_id'])
            for x in events
        ]
    )

    n = len(events)

    snap = np.array([
        float(r['incident_snap_distance_m'])
        for r in events
    ])

    valid_snap = snap <= 250

    if int(valid_snap.sum()) != l[
        'snap_threshold_sensitivity_m'
    ]['250']['event_count']:
        raise RuntimeError(
            '17L incident snap gate mismatch'
        )

    old_status = np.array([
        r['road_graph_reachability']
        for r in events
    ])

    old_out = np.array([
        float(
            r['station_to_incident_directed_route_m']
        )
        if r['station_to_incident_directed_route_m']
        else np.inf
        for r in events
    ])

    old_station = np.array([
        int(
            r['nearest_hypothetical_station_number']
        )
        if r['nearest_hypothetical_station_number']
        else -1
        for r in events
    ], dtype=np.int16)

    best_out = np.full(n, np.inf)

    best_out_station = np.full(
        n, -1, dtype=np.int16
    )

    best_out_return = np.full(n, np.inf)
    best_total = np.full(n, np.inf)

    best_roundtrip_station = np.full(
        n, -1, dtype=np.int16
    )

    best_roundtrip_out = np.full(n, np.inf)
    best_roundtrip_return = np.full(n, np.inf)

    station_info = {}

    for pos, (station, source) in enumerate(
        zip(stations, station_indices), 1
    ):
        number = int(station['station_number'])

        # Station -> incident
        outbound = dijkstra(
            graph,
            indices=int(source),
            directed=True,
            return_predecessors=False
        )[incident_indices]

        # Incident -> same station
        inbound = dijkstra(
            reverse_graph,
            indices=int(source),
            directed=True,
            return_predecessors=False
        )[incident_indices]

        finite_out = np.isfinite(outbound)
        finite_back = np.isfinite(inbound)

        station_info[str(number)] = {
            'outbound_reachable':
                int(finite_out.sum()),
            'return_reachable':
                int(finite_back.sum()),
            'same_station_roundtrip_reachable':
                int(
                    (finite_out & finite_back).sum()
                )
        }

        changed_out = outbound < best_out

        best_out[changed_out] = (
            outbound[changed_out]
        )

        best_out_station[changed_out] = number

        best_out_return[changed_out] = (
            inbound[changed_out]
        )

        # The same station must serve both legs.
        trip = outbound + inbound

        changed_roundtrip = trip < best_total

        best_total[changed_roundtrip] = (
            trip[changed_roundtrip]
        )

        best_roundtrip_station[
            changed_roundtrip
        ] = number

        best_roundtrip_out[
            changed_roundtrip
        ] = outbound[changed_roundtrip]

        best_roundtrip_return[
            changed_roundtrip
        ] = inbound[changed_roundtrip]

        info = station_info[str(number)]

        print(
            f'[LIVE] Roundtrip {pos}/40',
            '| station:', number,
            '| outbound:',
            info['outbound_reachable'],
            '| complete return:',
            info['same_station_roundtrip_reachable'],
            flush=True
        )

        del outbound, inbound, trip

    # Reproduce every previously eligible 17L
    # minimum outward route before accepting results.
    old_routable = (
        old_status == 'DIRECTED_ROUTE_FOUND'
    )

    if int(old_routable.sum()) != l[
        'core_routable_event_count'
    ]:
        raise RuntimeError(
            '17L core route count mismatch'
        )

    if not np.isfinite(
        best_out[old_routable]
    ).all():
        raise RuntimeError(
            'Previously routable incident lost route'
        )

    max_difference = float(
        np.max(
            np.abs(
                best_out[old_routable]
                - old_out[old_routable]
            )
        )
    )

    if max_difference > 0.002:
        raise RuntimeError(
            '17L shortest outbound mismatch: '
            + str(max_difference)
        )

    if np.any(
        best_out_station[old_routable]
        != old_station[old_routable]
    ):
        raise RuntimeError(
            '17L minimum-outbound station mismatch'
        )

    previously_unreachable = (
        (old_status == 'NO_DIRECTED_PATH_FROM_ANY_40')
        & valid_snap
    )

    if np.any(
        np.isfinite(
            best_out[previously_unreachable]
        )
    ):
        raise RuntimeError(
            '17L unreachable classification differs'
        )

    if np.any(
        old_status[~valid_snap]
        != 'INCIDENT_SNAP_GT_250M'
    ):
        raise RuntimeError(
            '17L off-gate classification differs'
        )

    complete_roundtrip = np.isfinite(
        best_total
    )

    status = Counter()
    split_status = defaultdict(Counter)

    different_station = 0

    fields = [
        'incident_number',
        'cohort',
        'incident_snap_distance_m',
        'route_status',
        'nearest_outbound_station_number',
        'shortest_outbound_m',
        'outbound_station_return_m',
        'minimum_roundtrip_station_number',
        'roundtrip_outbound_m',
        'roundtrip_return_m',
        'minimum_same_station_roundtrip_m',
        'return_to_same_station_required',
        'actual_2025_departure_station_verified'
    ]

    temp = OUT.with_name(
        OUT.name + '.part'
    )

    def numeric(value):
        return (
            f'{value:.3f}'
            if np.isfinite(value)
            else ''
        )

    try:
        with temp.open(
            'w',
            newline='',
            encoding='utf-8'
        ) as f:
            writer = csv.DictWriter(
                f, fieldnames=fields
            )

            writer.writeheader()

            for ix, event in enumerate(events):
                if not valid_snap[ix]:
                    state = 'SNAP_GT_250M'

                elif not np.isfinite(best_out[ix]):
                    state = 'NO_OUTBOUND_ROUTE'

                elif not complete_roundtrip[ix]:
                    state = (
                        'NO_COMPLETE_SAME_STATION_ROUNDTRIP'
                    )

                else:
                    state = 'SAME_STATION_ROUNDTRIP_FOUND'

                status[state] += 1
                split_status[
                    event['cohort']
                ][state] += 1

                if (
                    state == 'SAME_STATION_ROUNDTRIP_FOUND'
                    and best_roundtrip_station[ix]
                    != best_out_station[ix]
                ):
                    different_station += 1

                allowed_out = valid_snap[ix]
                allowed_trip = (
                    valid_snap[ix]
                    and complete_roundtrip[ix]
                )

                writer.writerow({
                    'incident_number':
                        event['incident_number'],
                    'cohort':
                        event['cohort'],
                    'incident_snap_distance_m':
                        event['incident_snap_distance_m'],
                    'route_status': state,
                    'nearest_outbound_station_number':
                        int(best_out_station[ix])
                        if allowed_out
                        and best_out_station[ix] >= 0
                        else '',
                    'shortest_outbound_m':
                        numeric(best_out[ix])
                        if allowed_out else '',
                    'outbound_station_return_m':
                        numeric(best_out_return[ix])
                        if allowed_out else '',
                    'minimum_roundtrip_station_number':
                        int(best_roundtrip_station[ix])
                        if allowed_trip else '',
                    'roundtrip_outbound_m':
                        numeric(best_roundtrip_out[ix])
                        if allowed_trip else '',
                    'roundtrip_return_m':
                        numeric(best_roundtrip_return[ix])
                        if allowed_trip else '',
                    'minimum_same_station_roundtrip_m':
                        numeric(best_total[ix])
                        if allowed_trip else '',
                    'return_to_same_station_required':
                        'YES',
                    'actual_2025_departure_station_verified':
                        'NO'
                })

        temp.replace(OUT)

    finally:
        temp.unlink(missing_ok=True)

    core = (
        valid_snap
        & complete_roundtrip
    )

    if (
        status['SAME_STATION_ROUNDTRIP_FOUND']
        != int(core.sum())
        or sum(status.values()) != n
    ):
        raise RuntimeError(
            'Roundtrip cohort accounting failed'
        )

    original = l['core_incident_status_counts']

    if (
        status['SNAP_GT_250M']
        != original['INCIDENT_SNAP_GT_250M']
        or status['NO_OUTBOUND_ROUTE']
        != original['NO_DIRECTED_PATH_FROM_ANY_40']
    ):
        raise RuntimeError(
            '17L status reproduction failed'
        )

    return_check = (
        np.isfinite(best_out_return)
        & valid_snap
        & np.isfinite(best_out)
    )

    report = {
        'stage': '0.17M',
        'status':
            'SF_SAME_STATION_DIRECTED_ROUNDTRIP_GEOMETRY_VERIFIED',
        'generated_utc':
            datetime.now(timezone.utc).isoformat(),
        'project_root': str(ROOT),
        'stage17l_sha256': sha(L),
        'stage17i_sha256': sha(I),
        'stage17l_csv_sha256':
            l['result_sha256'],
        'station_count': 40,
        'eligible_incidents': n,
        'status_counts': dict(status),
        'split_status_counts': {
            k: dict(v)
            for k, v in split_status.items()
        },
        'roundtrip_routable_incidents':
            int(core.sum()),
        'outbound_minimum_station_has_return_route':
            int(return_check.sum()),
        'different_station_min_roundtrip_vs_min_outbound':
            different_station,
        'minimum_roundtrip_median_m':
            percentile(best_total[core], 50),
        'minimum_roundtrip_p90_m':
            percentile(best_total[core], 90),
        'minimum_roundtrip_outbound_median_m':
            percentile(best_roundtrip_out[core], 50),
        'minimum_roundtrip_return_median_m':
            percentile(best_roundtrip_return[core], 50),
        'max_17l_shortest_outbound_difference_m':
            round(max_difference, 9),
        'per_station_reachability':
            station_info,
        'result_csv':
            str(OUT.relative_to(ROOT)),
        'result_sha256': sha(OUT),
        'same_station_return_required': True,
        'origin_scenario':
            'Minimum directed roundtrip among 40 '
            'contemporary station proxies; counterfactual '
            'not reconstructed actual vehicle origins.',
        'actual_dispatch_origin_observed': False,
        'observed_ev_success': False,
        'charging_calculated': False,
        'energy_calculated': False,
        'raw_data_modified': False,
        'previous_results_modified': False,
        'prism_modified': False
    }

    tmp_audit = AUDIT.with_name(
        AUDIT.name + '.part'
    )

    try:
        tmp_audit.write_text(
            json.dumps(
                report,
                indent=2,
                ensure_ascii=False
            ) + '\n',
            encoding='utf-8'
        )

        tmp_audit.replace(AUDIT)

    finally:
        tmp_audit.unlink(
            missing_ok=True
        )

    print()
    print('========== FROMNCHARGE 0.17M ==========')

    for key in (
        'status',
        'eligible_incidents',
        'status_counts',
        'split_status_counts',
        'roundtrip_routable_incidents',
        'outbound_minimum_station_has_return_route',
        'different_station_min_roundtrip_vs_min_outbound',
        'minimum_roundtrip_median_m',
        'minimum_roundtrip_p90_m',
        'minimum_roundtrip_outbound_median_m',
        'minimum_roundtrip_return_median_m',
        'max_17l_shortest_outbound_difference_m',
        'result_sha256'
    ):
        print(
            key.upper() + ':',
            report[key]
        )

    print('AUDIT_SHA256:', sha(AUDIT))
    print('ACTUAL_2025_UNIT_DEPARTURES_VERIFIED: NO')
    print('REAL_EV_MISSION_SUCCESS_VERIFIED: NO')
    print('RAW_SOURCES_MODIFIED: NO')
    print('PRISM_MODIFIED: NO')


if __name__ == '__main__':
    main()
