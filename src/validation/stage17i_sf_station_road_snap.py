#!/usr/bin/env python3
"""FromNCharge 0.17I: station-to-road-node proximity audit.

Does not infer historical departure origins or directed routability.
"""

import csv
import hashlib
import json
import math
import re
import sqlite3

from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

A17H = T / 'stage17h_sf_station_geocoding_audit.json'

DB = ROOT / (
    'data/processed/roads/san_francisco/'
    'san_francisco_roads.sqlite3'
)

GEO = ROOT / (
    'data/raw/infrastructure/san_francisco/'
    'sf_dem_esf4_fire_stations_layer0.json'
)

OUT = T / 'stage17i_sf_station_nearest_road_nodes.csv'
EXCEPTIONS = T / 'stage17i_sf_unresolved_station_evidence.csv'
AUDIT = T / 'stage17i_sf_station_road_snap_audit.json'

LIMIT = 3500000


def sha(path):
    h = hashlib.sha256()

    with path.open('rb') as f:
        for block in iter(
            lambda: f.read(1 << 20), b''
        ):
            h.update(block)

    return h.hexdigest()


def rows(path):
    with path.open(
        newline='', encoding='utf-8-sig'
    ) as f:
        return list(csv.DictReader(f))


def save_csv(path, items, columns):
    temp = path.with_name(
        path.name + '.part'
    )

    try:
        with temp.open(
            'w', newline='', encoding='utf-8'
        ) as f:
            writer = csv.DictWriter(
                f, fieldnames=columns
            )
            writer.writeheader()
            writer.writerows(items)

        temp.replace(path)

    finally:
        temp.unlink(missing_ok=True)


def quote(name):
    return '"' + name.replace(
        '"', '""'
    ) + '"'


def detect_node_table(db):
    tables = [
        r[0]
        for r in db.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%'"
        )
    ]

    candidates = []
    diagnostics = []

    for table in tables:
        if table.lower().startswith(
            ('rtree_', 'idx_')
        ):
            continue

        cols = [
            r[1]
            for r in db.execute(
                f'PRAGMA table_info({quote(table)})'
            )
        ]

        low = {
            x.lower(): x
            for x in cols
        }

        idcol = next(
            (
                low[x]
                for x in (
                    'node_id',
                    'osm_node_id',
                    'node_osm_id',
                    'osmid',
                    'osm_id',
                    'nodeid',
                    'id',
                    'node',
                    'vertex_id'
                )
                if x in low
            ),
            None
        )

        coord = next(
            (
                (low[a], low[b])
                for a, b in (
                    ('lat', 'lon'),
                    ('latitude', 'longitude'),
                    ('lat_deg', 'lon_deg'),
                    ('latitude_deg', 'longitude_deg'),
                    ('lat', 'lng'),
                    ('y', 'x')
                )
                if a in low and b in low
            ),
            None
        )

        diagnostics.append({
            'table': table,
            'columns': cols[:30]
        })

        if not idcol or not coord:
            continue

        score = (
            (12 if 'node' in table.lower() else 0)
            + (
                6 if coord[0].lower() in (
                    'lat',
                    'latitude',
                    'lat_deg',
                    'latitude_deg'
                ) else 0
            )
        )

        try:
            sample = db.execute(
                f'SELECT {quote(idcol)}, '
                f'{quote(coord[0])}, '
                f'{quote(coord[1])} '
                f'FROM {quote(table)} '
                f'WHERE {quote(coord[0])} IS NOT NULL '
                f'AND {quote(coord[1])} IS NOT NULL '
                f'LIMIT 8'
            ).fetchall()

            good = sum(
                1
                for _, lat, lon in sample
                if (
                    37.1 <= float(lat) <= 38.3
                    and -123.4 <= float(lon) <= -121.4
                )
            )

            if (
                not sample
                or good < max(1, len(sample) // 2)
            ):
                continue

            score += 5

        except (
            ValueError, TypeError, sqlite3.Error
        ):
            continue

        candidates.append(
            (
                score, table, idcol,
                *coord
            )
        )

    if not candidates:
        raise RuntimeError(
            'No confidently identified WGS84 '
            'road-node table. SCHEMA='
            + json.dumps(diagnostics)[:3000]
        )

    candidates.sort(
        key=lambda item: (
            -item[0], item[1]
        )
    )

    winner = candidates[0]

    if (
        len(candidates) > 1
        and candidates[1][0] == winner[0]
    ):
        raise RuntimeError(
            'Ambiguous road-node tables: '
            + str(candidates[:5])
        )

    return winner


def metric_xy(lat, lon):
    return (
        (lon + 122.42) * 88000.0,
        (lat - 37.77) * 111200.0
    )


def haversine_m(lat1, lon1, lat2, lon2):
    a, b, c, d = map(
        math.radians,
        (lat1, lon1, lat2, lon2)
    )

    q = (
        math.sin((c-a)/2)**2
        + math.cos(a)
        * math.cos(c)
        * math.sin((d-b)/2)**2
    )

    return (
        6371008.8
        * 2
        * math.asin(
            min(1.0, math.sqrt(q))
        )
    )


def arcgis_number(value):
    s = str(value or '').strip()

    if re.fullmatch(r'0*\d{1,3}', s):
        return int(s)

    m = re.search(
        r'(?i)\b(?:fire\s*station|station|stn|fs)'
        r'\s*[#:\-]?\s*0*(\d{1,3})\b',
        s
    )

    return (
        int(m.group(1))
        if m else None
    )


def main():
    a = json.loads(
        A17H.read_text(encoding='utf-8')
    )

    if (
        a.get('stage') != '0.17H'
        or a.get('project_root') != str(ROOT)
        or not a['arcgis_layer']['snapshot_complete']
    ):
        raise RuntimeError(
            'Stage17H incomplete or project mismatch'
        )

    csv_path = ROOT / a['out_csv']

    if (
        sha(csv_path) != a['out_sha256']
        or sha(GEO)
        != a['arcgis_layer']['snapshot_sha256']
    ):
        raise RuntimeError(
            'Stage17H source SHA256 mismatch'
        )

    stations = rows(csv_path)

    if (
        len(stations) != 45
        or len({
            x['station_number']
            for x in stations
        }) != 45
    ):
        raise RuntimeError(
            'Expected 45 unique station references'
        )

    accepted = [
        r
        for r in stations
        if r['geographical_evidence_status']
        == 'ADDRESS_CORROBORATED_GEOGRAPHIC_POINT'
    ]

    unresolved = [
        r
        for r in stations
        if r['geographical_evidence_status']
        != 'ADDRESS_CORROBORATED_GEOGRAPHIC_POINT'
    ]

    if len(accepted) != a[
        'independently_geocoded_stations'
    ]:
        raise RuntimeError(
            'Stage17H station count changed'
        )

    source = json.loads(
        GEO.read_text(encoding='utf-8')
    )

    attrs = defaultdict(list)

    for feature in source.get('features', []):
        entry = (
            feature.get('attributes') or {}
        )

        n = arcgis_number(
            entry.get('station')
        )

        if n is None:
            n = arcgis_number(
                entry.get('fs_text')
            )

        if n is not None:
            attrs[n].append(entry)

    exceptions = []

    for r in unresolved:
        n = int(r['station_number'])
        candidates = attrs.get(n, [])

        exceptions.append({
            'station_number': n,
            'official_list_address':
                r['sffd_current_address'],
            'previous_evidence_status':
                r['geographical_evidence_status'],
            'arcgis_candidate_count':
                len(candidates),
            'arcgis_candidate_fields_json':
                json.dumps(
                    [
                        {
                            k: v
                            for k, v in x.items()
                            if k.lower() in (
                                'station',
                                'fs_text',
                                'address',
                                'lat',
                                'long_',
                                'location',
                                'name'
                            )
                        }
                        for x in candidates
                    ],
                    ensure_ascii=False
                )[:1500],
            'verified_2025_departure': 'NO'
        })

    save_csv(
        EXCEPTIONS,
        exceptions,
        list(exceptions[0])
        if exceptions
        else ['station_number']
    )

    if not DB.is_file():
        raise RuntimeError(
            'San Francisco road graph missing'
        )

    conn = sqlite3.connect(
        f'file:{DB}?mode=ro',
        uri=True,
        timeout=30
    )

    try:
        conn.execute(
            'PRAGMA query_only=ON'
        )

        selected = detect_node_table(conn)

        _, table, idcol, latcol, loncol = selected

        print(
            'ROAD_NODE_SOURCE:',
            table,
            idcol,
            latcol,
            loncol,
            flush=True
        )

        query = (
            f'SELECT {quote(idcol)}, '
            f'{quote(latcol)}, '
            f'{quote(loncol)} '
            f'FROM {quote(table)}'
        )

        cursor = conn.execute(query)

        point_chunks = []
        id_chunks = []
        total_seen = 0

        while True:
            chunk = cursor.fetchmany(100000)

            if not chunk:
                break

            total_seen += len(chunk)

            if total_seen > LIMIT:
                raise RuntimeError(
                    'Road-node scan exceeds '
                    f'{LIMIT:,} row safety limit'
                )

            coords = []
            ids = []

            for node_id, lat, lon in chunk:
                try:
                    lat = float(lat)
                    lon = float(lon)

                    if (
                        node_id is not None
                        and math.isfinite(lat)
                        and math.isfinite(lon)
                        and 37.1 <= lat <= 38.3
                        and -123.4 <= lon <= -121.4
                    ):
                        coords.append(
                            (lat, lon)
                        )
                        ids.append(
                            str(node_id)
                        )

                except (ValueError, TypeError):
                    pass

            if coords:
                point_chunks.append(
                    np.asarray(
                        coords,
                        dtype=np.float64
                    )
                )

                id_chunks.extend(ids)

            if (
                total_seen % 500000
                < len(chunk)
            ):
                print(
                    'ROAD_NODE_ROWS_SCANNED:',
                    total_seen,
                    flush=True
                )

        if not point_chunks:
            raise RuntimeError(
                'No geographically plausible road nodes'
            )

        ll = np.vstack(point_chunks)

        xy = np.column_stack((
            (ll[:, 1] + 122.42) * 88000.0,
            (ll[:, 0] - 37.77) * 111200.0
        ))

        tree = cKDTree(xy)
        entries = []

        for r in accepted:
            lat = float(r['latitude'])
            lon = float(r['longitude'])

            _, idx = tree.query(
                metric_xy(lat, lon),
                k=1
            )

            idx = int(idx)
            nearest_lat, nearest_lon = ll[idx]

            distance = haversine_m(
                lat, lon,
                float(nearest_lat),
                float(nearest_lon)
            )

            quality = (
                'NEAR_100M'
                if distance <= 100
                else (
                    'NEAR_250M'
                    if distance <= 250
                    else 'REVIEW_OVER_250M'
                )
            )

            entries.append({
                'station_number':
                    r['station_number'],
                'official_list_address':
                    r['sffd_current_address'],
                'arcgis_latitude':
                    f'{lat:.7f}',
                'arcgis_longitude':
                    f'{lon:.7f}',
                'nearest_osm_node_id':
                    id_chunks[idx],
                'nearest_node_latitude':
                    f'{nearest_lat:.7f}',
                'nearest_node_longitude':
                    f'{nearest_lon:.7f}',
                'straight_line_snap_m':
                    f'{distance:.3f}',
                'geometric_snap_quality':
                    quality,
                'directed_graph_reachability_proven':
                    'NO',
                'historical_2025_unit_departure_proven':
                    'NO'
            })

        save_csv(
            OUT,
            entries,
            list(entries[0])
        )

        quality = Counter(
            x['geometric_snap_quality']
            for x in entries
        )

        distances = sorted(
            float(
                x['straight_line_snap_m']
            )
            for x in entries
        )

        report = {
            'stage': '0.17I',
            'status':
                'SF_STATION_TO_ROAD_NODE_PROXIMITY_AUDITED',
            'created_utc':
                datetime.now(timezone.utc).isoformat(),
            'project_root':
                str(ROOT),
            'source_stage17h_audit_sha256':
                sha(A17H),
            'source_stage17h_csv_sha256':
                sha(csv_path),
            'source_arcgis_snapshot_sha256':
                sha(GEO),
            'road_database_bytes':
                DB.stat().st_size,
            'road_node_table':
                table,
            'road_node_id_column':
                idcol,
            'road_node_lat_column':
                latcol,
            'road_node_lon_column':
                loncol,
            'road_node_rows_scanned':
                total_seen,
            'road_node_rows_geographically_plausible':
                len(ll),
            'reference_station_count':
                45,
            'geographically_corroborated_station_count':
                len(accepted),
            'unresolved_station_count':
                len(unresolved),
            'station_snap_quality_counts':
                dict(quality),
            'median_geometric_snap_m':
                distances[
                    len(distances)//2
                ] if distances else None,
            'max_geometric_snap_m':
                max(distances)
                if distances else None,
            'stations_unique_nearest_nodes':
                len({
                    x['nearest_osm_node_id']
                    for x in entries
                }),
            'snap_csv':
                str(OUT.relative_to(ROOT)),
            'snap_csv_sha256':
                sha(OUT),
            'unresolved_csv':
                str(EXCEPTIONS.relative_to(ROOT)),
            'unresolved_csv_sha256':
                sha(EXCEPTIONS),
            'directed_network_connectivity_validated':
                False,
            'historical_2025_dispatch_origins_validated':
                False,
            'raw_sources_modified':
                False,
            'previous_results_modified':
                False,
            'prism_modified':
                False,
            'caveat':
                'Nearest road-node proximity does not '
                'establish directed routability, '
                'historical departure origins, '
                'or observed electric vehicle operations.'
        }

        temp = AUDIT.with_name(
            AUDIT.name + '.part'
        )

        try:
            temp.write_text(
                json.dumps(
                    report,
                    ensure_ascii=False,
                    indent=2
                ) + '\n',
                encoding='utf-8'
            )

            temp.replace(AUDIT)

        finally:
            temp.unlink(
                missing_ok=True
            )

        print()
        print('========== FROMNCHARGE 0.17I ==========')

        for key in (
            'status',
            'road_node_table',
            'road_node_rows_scanned',
            'road_node_rows_geographically_plausible',
            'geographically_corroborated_station_count',
            'unresolved_station_count',
            'station_snap_quality_counts',
            'median_geometric_snap_m',
            'max_geometric_snap_m',
            'stations_unique_nearest_nodes'
        ):
            print(
                key.upper() + ':',
                report[key]
            )

        print(
            'UNRESOLVED_STATIONS:',
            [
                (
                    x['station_number'],
                    x['previous_evidence_status']
                )
                for x in exceptions
            ]
        )

        print(
            'SNAP_CSV:',
            report['snap_csv']
        )
        print(
            'UNRESOLVED_CSV:',
            report['unresolved_csv']
        )
        print(
            'AUDIT_JSON:',
            AUDIT.relative_to(ROOT)
        )
        print(
            'AUDIT_SHA256:',
            sha(AUDIT)
        )

        print(
            'HISTORICAL_2025_DEPARTURE_ORIGINS_VERIFIED: NO'
        )
        print(
            'DIRECTED_ROUTABILITY_VERIFIED: NO'
        )
        print('PRISM_MODIFIED: NO')

    finally:
        conn.close()


if __name__ == '__main__':
    main()
