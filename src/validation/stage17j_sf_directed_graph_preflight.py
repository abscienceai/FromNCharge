#!/usr/bin/env python3
"""FromNCharge 0.17J: directed-edge schema and station connectivity.

New server / FromNCharge only.
Read-only source data; no historical departure inference.
"""

import csv
import hashlib
import json
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

UP = T / 'stage17i_sf_station_road_snap_audit.json'
DB = ROOT / (
    'data/processed/roads/san_francisco/'
    'san_francisco_roads.sqlite3'
)

OUT = T / 'stage17j_sf_station_directed_degree.csv'
AUDIT = T / 'stage17j_sf_directed_graph_preflight_audit.json'

ENDPOINT_PAIRS = [
    ('u', 'v'),
    ('source', 'target'),
    ('src', 'dst'),
    ('from_node', 'to_node'),
    ('from_node_id', 'to_node_id'),
    ('source_node', 'target_node'),
    ('source_node_id', 'target_node_id'),
    ('from_osm_id', 'to_osm_id'),
    ('source_osm_id', 'target_osm_id'),
    ('src_osm_id', 'dst_osm_id'),
    ('src_osm', 'dst_osm'),
    ('u_osm_id', 'v_osm_id'),
    ('osm_u', 'osm_v'),
    ('start_node', 'end_node'),
    ('start_node_id', 'end_node_id'),
    ('start_osm_id', 'end_osm_id'),
    ('from_id', 'to_id'),
    ('source_id', 'target_id'),
    ('u_id', 'v_id'),
    ('node_u', 'node_v')
]


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(
            lambda: f.read(1048576), b''
        ):
            h.update(block)
    return h.hexdigest()


def load_csv(path):
    with path.open(
        newline='', encoding='utf-8'
    ) as f:
        return list(csv.DictReader(f))


def quote(identifier):
    return '"' + identifier.replace(
        '"', '""'
    ) + '"'


def schema_info(db):
    result = []

    names = [
        row[0]
        for row in db.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' "
            "ORDER BY name"
        )
    ]

    for name in names:
        columns = [
            r[1] for r in db.execute(
                'PRAGMA table_info('
                + quote(name) + ')'
            )
        ]

        result.append({
            'table': name,
            'columns': columns
        })

    return result


def find_edges(schema):
    candidates = []

    for item in schema:
        table = item['table']
        low = {
            col.lower(): col
            for col in item['columns']
        }

        matches = [
            (low[a], low[b])
            for a, b in ENDPOINT_PAIRS
            if a in low and b in low
        ]

        if not matches:
            continue

        name = table.lower()

        score = (
            (100 if name == 'road_edges' else 0)
            + (25 if 'road' in name else 0)
            + (20 if 'edge' in name else 0)
            + (10 if 'arc' in name else 0)
            + (5 if 'link' in name else 0)
        )

        for src, dst in matches:
            candidates.append({
                'score': score,
                'table': table,
                'source_column': src,
                'target_column': dst
            })

    candidates.sort(
        key=lambda x: (
            -x['score'],
            x['table'],
            x['source_column']
        )
    )

    if not candidates:
        raise RuntimeError(
            'EDGE_SCHEMA_NOT_RECOGNIZED: '
            + json.dumps(schema)[:6000]
        )

    best = candidates[0]

    ties = [
        x for x in candidates
        if x['score'] == best['score']
    ]

    if len(ties) > 1:
        raise RuntimeError(
            'AMBIGUOUS_EDGE_SCHEMA: '
            + json.dumps(ties)[:4000]
        )

    return best, candidates[:10]


def save_csv(path, records):
    temp = path.with_name(
        path.name + '.part'
    )

    try:
        with temp.open(
            'w', newline='', encoding='utf-8'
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


def main():
    previous = json.loads(
        UP.read_text(encoding='utf-8')
    )

    if (
        previous['status']
        != 'SF_STATION_TO_ROAD_NODE_PROXIMITY_AUDITED'
        or previous['project_root'] != str(ROOT)
    ):
        raise RuntimeError(
            'Stage17I verification failed'
        )

    snap_path = ROOT / previous['snap_csv']

    if sha(snap_path) != previous[
        'snap_csv_sha256'
    ]:
        raise RuntimeError(
            'Station snap SHA256 mismatch'
        )

    stations = load_csv(snap_path)

    if len(stations) != 40:
        raise RuntimeError(
            'Expected 40 station nodes'
        )

    station_nodes = {
        r['nearest_osm_node_id'].strip()
        for r in stations
    }

    if len(station_nodes) != 40:
        raise RuntimeError(
            'Station road-node IDs are not unique'
        )

    conn = sqlite3.connect(
        'file:' + str(DB) + '?mode=ro',
        uri=True,
        timeout=30
    )

    try:
        conn.execute('PRAGMA query_only=ON')

        schema = schema_info(conn)

        print(
            'DATABASE_TABLES:',
            [(x['table'], x['columns'][:18])
             for x in schema],
            flush=True
        )

        selected, candidates = find_edges(schema)

        table = selected['table']
        src = selected['source_column']
        dst = selected['target_column']

        print(
            'SELECTED_DIRECTED_EDGE_SCHEMA:',
            selected,
            flush=True
        )

        sample = conn.execute(
            f'SELECT {quote(src)}, {quote(dst)} '
            f'FROM {quote(table)} LIMIT 5'
        ).fetchall()

        print(
            'EDGE_ENDPOINT_SAMPLES:',
            sample,
            flush=True
        )

        incoming = Counter()
        outgoing = Counter()

        total_edges = 0
        self_loops = 0
        station_incident_edges = 0

        cur = conn.execute(
            f'SELECT {quote(src)}, {quote(dst)} '
            f'FROM {quote(table)}'
        )

        while True:
            chunk = cur.fetchmany(100000)

            if not chunk:
                break

            for u, v in chunk:
                total_edges += 1

                if u is None or v is None:
                    continue

                u = str(u).strip()
                v = str(v).strip()

                if u == v:
                    self_loops += 1

                if u in station_nodes:
                    outgoing[u] += 1
                    station_incident_edges += 1

                if v in station_nodes:
                    incoming[v] += 1
                    station_incident_edges += 1

            if total_edges % 1000000 < len(chunk):
                print(
                    '[LIVE] EDGE_ROWS_SCANNED:',
                    total_edges,
                    flush=True
                )

        output = []

        for r in sorted(
            stations,
            key=lambda x: int(x['station_number'])
        ):
            node = r[
                'nearest_osm_node_id'
            ].strip()

            nout = outgoing[node]
            nin = incoming[node]

            if nout > 0 and nin > 0:
                state = 'HAS_INCOMING_AND_OUTGOING'

            elif nout > 0:
                state = 'OUTGOING_ONLY'

            elif nin > 0:
                state = 'INCOMING_ONLY'

            else:
                state = 'NO_MATCHING_EDGE_ENDPOINT'

            output.append({
                'station_number': r['station_number'],
                'nearest_osm_node_id': node,
                'station_point_snap_m':
                    r['straight_line_snap_m'],
                'outgoing_edge_rows': nout,
                'incoming_edge_rows': nin,
                'edge_connectivity_status': state,
                'directed_route_to_incident_verified':
                    'NO',
                'observed_2025_departure_verified':
                    'NO'
            })

        save_csv(OUT, output)

        categories = dict(Counter(
            row['edge_connectivity_status']
            for row in output
        ))

        unresolved = ROOT / previous[
            'unresolved_csv'
        ]

        unresolved_rows = load_csv(unresolved)

        report = {
            'stage': '0.17J',
            'status':
                'SF_STATION_DIRECTED_EDGE_INCIDENCE_AUDITED',
            'created_utc':
                datetime.now(timezone.utc).isoformat(),
            'project_root': str(ROOT),
            'stage17i_audit_sha256': sha(UP),
            'stage17i_snap_sha256': sha(snap_path),
            'road_graph_database_bytes': DB.stat().st_size,
            'road_graph_tables': schema,
            'selected_edge_schema': selected,
            'edge_schema_candidates': candidates,
            'sample_edge_endpoints': sample,
            'edge_rows_scanned': total_edges,
            'self_loop_edge_rows': self_loops,
            'station_endpoint_incidence_total':
                station_incident_edges,
            'stations_inspected': len(output),
            'station_connection_categories':
                categories,
            'stations_with_outgoing_edges':
                sum(
                    int(r['outgoing_edge_rows'] > 0)
                    for r in output
                ),
            'stations_with_incoming_edges':
                sum(
                    int(r['incoming_edge_rows'] > 0)
                    for r in output
                ),
            'remaining_unresolved_station_numbers':
                [
                    x['station_number']
                    for x in unresolved_rows
                ],
            'result_csv': str(OUT.relative_to(ROOT)),
            'result_csv_sha256': sha(OUT),
            'directed_station_to_incident_routes_validated':
                False,
            'historical_unit_origins_validated': False,
            'raw_sources_modified': False,
            'previous_results_modified': False,
            'prism_modified': False,
            'limitation':
                'Direct edge incidence is a necessary local '
                'connectivity check, not proof of reachability '
                'to incidents. Edge direction semantics must '
                'be checked against the graph construction code.'
        }

        temp = AUDIT.with_name(
            AUDIT.name + '.part'
        )

        try:
            temp.write_text(
                json.dumps(
                    report,
                    indent=2,
                    ensure_ascii=False
                ) + '\n',
                encoding='utf-8'
            )
            temp.replace(AUDIT)

        finally:
            temp.unlink(missing_ok=True)

        print()
        print('===== FROMNCHARGE 0.17J =====')

        for name in (
            'status',
            'selected_edge_schema',
            'edge_rows_scanned',
            'self_loop_edge_rows',
            'stations_inspected',
            'station_connection_categories',
            'stations_with_outgoing_edges',
            'stations_with_incoming_edges',
            'remaining_unresolved_station_numbers',
            'result_csv_sha256'
        ):
            print(name.upper() + ':', report[name])

        print('AUDIT_JSON:', AUDIT.relative_to(ROOT))
        print('AUDIT_SHA256:', sha(AUDIT))
        print('DIRECTED_MISSION_ROUTES_VERIFIED: NO')
        print('HISTORICAL_DEPARTURE_ORIGINS_VERIFIED: NO')
        print('RAW_SOURCES_MODIFIED: NO')
        print('PRISM_MODIFIED: NO')

    finally:
        conn.close()


if __name__ == '__main__':
    main()
