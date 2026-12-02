#!/usr/bin/env python3
"""FromNCharge 0.18E: Seattle fixed-reference spatial gate.

Audits station GIS classifications, road-edge incidence,
and a deterministic 512-train + 512-holdout incident-to-road
node snap pilot.

No observed departure stations claimed.
No shortest-path or energy simulation performed.
"""
import csv
import hashlib
import io
import json
import math
import re
import sqlite3
from collections import Counter
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
TAB = ROOT / 'results/tables'

C_AUDIT = TAB / 'stage18c_seattle_berlin_cohort_audit.json'
D_AUDIT = TAB / 'stage18d_seattle_berlin_reference_audit.json'

DB = ROOT / 'data/processed/roads/seattle/seattle_roads.sqlite3'

STATION_OUT = TAB / 'stage18e_seattle_station_origin_gate.csv'
SNAP_OUT = TAB / 'stage18e_seattle_incident_snap_pilot.csv'
AUDIT_OUT = TAB / 'stage18e_seattle_spatial_gate_audit.json'

SAMPLE_PER_SPLIT = 512


def sha(path):
    h = hashlib.sha256()

    with path.open('rb') as f:
        for chunk in iter(
            lambda: f.read(1 << 20), b''
        ):
            h.update(chunk)

    return h.hexdigest()


def load_json(path, status):
    obj = json.loads(
        path.read_text(encoding='utf-8')
    )

    if obj.get('status') != status:
        raise RuntimeError(
            'Upstream audit status mismatch: ' + str(path)
        )

    return obj


def source(path, expected):
    if not path.is_file() or sha(path) != expected:
        raise RuntimeError(
            'Source SHA256 mismatch: ' + str(path)
        )

    return path


def load_csv(path):
    with path.open(
        newline='',
        encoding='utf-8-sig'
    ) as f:
        return list(csv.DictReader(f))


def csv_content(rows):
    if not rows:
        raise RuntimeError('No rows to export')

    stream = io.StringIO(newline='')

    writer = csv.DictWriter(
        stream,
        fieldnames=list(rows[0]),
        lineterminator='\n'
    )

    writer.writeheader()
    writer.writerows(rows)

    return stream.getvalue().encode('utf-8')


def save(path, data):
    if path.exists():
        if path.read_bytes() != data:
            raise RuntimeError(
                'Refusing to replace existing non-identical file: '
                + str(path)
            )

        return 'IDENTICAL_REUSED'

    temp = path.with_name(path.name + '.tmp')
    temp.write_bytes(data)
    temp.replace(path)

    return 'CREATED'


def haversine(lat1, lon1, lat2, lon2):
    p = math.pi / 180

    p1 = lat1 * p
    p2 = lat2 * p

    dp = (lat2 - lat1) * p
    dl = (lon2 - lon1) * p

    a = (
        math.sin(dp / 2) ** 2
        + math.cos(p1)
        * math.cos(p2)
        * math.sin(dl / 2) ** 2
    )

    return (
        6371000.0 * 2
        * math.asin(min(1.0, math.sqrt(a)))
    )


def nearest_node(conn, lat, lon):
    sql = """
        SELECT n.osm_id, n.lon, n.lat
        FROM node_rtree AS r
        JOIN road_nodes AS n
          ON n.osm_id = r.osm_id
        WHERE r.max_lon >= ?
          AND r.min_lon <= ?
          AND r.max_lat >= ?
          AND r.min_lat <= ?
    """

    def candidates(radius_m):
        dy = radius_m / 110000.0

        dx = (
            radius_m /
            (
                110000.0 *
                max(
                    0.2,
                    math.cos(math.radians(lat))
                )
            )
        )

        return conn.execute(
            sql,
            (
                lon - dx,
                lon + dx,
                lat - dy,
                lat + dy
            )
        ).fetchall()

    for radius in (
        100, 250, 500, 1000, 2000
    ):
        rows = candidates(radius)

        if not rows:
            continue

        best = min(
            rows,
            key=lambda r: haversine(
                lat, lon,
                float(r[2]), float(r[1])
            )
        )

        distance = haversine(
            lat, lon,
            float(best[2]), float(best[1])
        )

        if distance > radius + 2:
            continue

        # Independent final search in the nearest-node
        # distance envelope.
        rows = candidates(
            max(distance + 15.0, 30.0)
        )

        best = min(
            rows,
            key=lambda r: haversine(
                lat, lon,
                float(r[2]), float(r[1])
            )
        )

        distance = haversine(
            lat, lon,
            float(best[2]), float(best[1])
        )

        if distance <= 100:
            quality = 'LE_100M'
        elif distance <= 250:
            quality = 'LE_250M'
        elif distance <= 500:
            quality = 'LE_500M'
        elif distance <= 2000:
            quality = 'LE_2000M'
        else:
            quality = 'GT_2000M'

        return str(best[0]), distance, quality

    return '', None, 'NO_NODE_WITHIN_2KM'


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18E ==========',
        flush=True
    )

    c = load_json(
        C_AUDIT,
        'SEATTLE_CANDIDATE_COHORT_BERLIN_AGGREGATES_AUDITED'
    )

    d = load_json(
        D_AUDIT,
        'STATION_REFERENCE_AND_BERLIN_BASELINE_AUDITED'
    )

    if d['upstream_18c_sha256'] != sha(C_AUDIT):
        raise RuntimeError(
            '0.18C/0.18D audit chain changed'
        )

    if (
        d['seattle_official_feature_count'],
        c['seattle_source_rows']
    ) != (36, 119299):
        raise RuntimeError(
            'Unexpected station/incident cohort'
        )

    stations = load_csv(
        source(
            ROOT / d['seattle_station_snap_csv'],
            d['seattle_station_snap_sha256']
        )
    )

    snapshot = source(
        ROOT / d['seattle_snapshot_path'],
        d['seattle_snapshot_sha256']
    )

    events_path = source(
        ROOT / c['seattle_output_csv'],
        c['seattle_output_sha256']
    )

    if len(stations) != 36:
        raise RuntimeError(
            'Seattle station snapshot count changed'
        )

    classifications = Counter(
        x['reference_classification']
        for x in stations
    )

    expected_classifications = Counter({
        'NUMERIC_STATION_REFERENCE_CANDIDATE': 34,
        'STATION_ID_REQUIRES_MANUAL_REVIEW': 2
    })

    if classifications != expected_classifications:
        raise RuntimeError(
            'Seattle reference classification changed'
        )

    selected = [
        x for x in stations
        if x['reference_classification']
        == 'NUMERIC_STATION_REFERENCE_CANDIDATE'
    ]

    unclassified = [
        x for x in stations
        if x['reference_classification']
        != 'NUMERIC_STATION_REFERENCE_CANDIDATE'
    ]

    print(
        'REFERENCE_UNCLASSIFIED:',
        [
            (x['station_id_raw'], x['official_address'])
            for x in unclassified
        ],
        flush=True
    )

    regex_warnings = []
    station_numbers = []

    for x in selected:
        label = x['station_id_raw']

        match = re.fullmatch(
            r'(?i)SFD\s*(\d{1,3})',
            label.strip()
        )

        if (
            match is None
            or str(int(match.group(1)))
            != x['station_number_candidate']
        ):
            regex_warnings.append(label)

        station_numbers.append(
            x['station_number_candidate']
        )

    if len(set(station_numbers)) != len(station_numbers):
        raise RuntimeError(
            'Duplicate station candidate numbers'
        )

    print(
        'STATION_ID_FORMAT_WARNINGS:',
        regex_warnings,
        flush=True
    )

    if not DB.is_file():
        raise RuntimeError(
            'Seattle graph database missing'
        )

    conn = sqlite3.connect(
        DB.as_uri() + '?mode=ro',
        uri=True,
        timeout=30
    )

    conn.execute('PRAGMA query_only=ON')

    graph_count = 0
    edge_qc = Counter()

    try:
        station_nodes = set()
        station_geom = {}

        for row in stations:
            node = row['nearest_osm_node_id'].strip()

            if not node:
                raise RuntimeError(
                    'Station reference lacks snap: '
                    + row['station_id_raw']
                )

            osm = int(node)

            rec = conn.execute(
                'SELECT lon, lat FROM road_nodes '
                'WHERE osm_id = ?',
                (osm,)
            ).fetchone()

            if rec is None:
                raise RuntimeError(
                    'Station road node absent: ' + node
                )

            distance_recomputed = haversine(
                float(row['official_latitude']),
                float(row['official_longitude']),
                float(rec[1]),
                float(rec[0])
            )

            if abs(
                distance_recomputed -
                float(row['straight_line_snap_m'])
            ) > 3.0:
                raise RuntimeError(
                    'Independent station snap mismatch: '
                    + row['station_id_raw']
                )

            station_geom[
                row['official_object_id']
            ] = distance_recomputed

            if row in selected:
                station_nodes.add(osm)

        indegree = Counter()
        outdegree = Counter()

        # Stream the edge table; no full graph is loaded
        # into memory and the SQLite file is read-only.
        for src, tgt, length in conn.execute(
            'SELECT from_node, to_node, length_m '
            'FROM road_edges'
        ):
            graph_count += 1

            if src in station_nodes:
                outdegree[src] += 1

            if tgt in station_nodes:
                indegree[tgt] += 1

            if (
                length is None
                or not math.isfinite(float(length))
                or float(length) <= 0
            ):
                edge_qc[
                    'nonpositive_or_invalid_length_rows'
                ] += 1

        station_rows = []

        for row in stations:
            nid = int(
                row['nearest_osm_node_id']
            )

            is_candidate = row in selected

            indeg = indegree[nid]
            outdeg = outdegree[nid]

            if indeg > 0 and outdeg > 0:
                road_status = 'BOTH_DIRECTIONS_PRESENT'
            else:
                road_status = (
                    'DIRECTIONAL_INCIDENCE_INCOMPLETE'
                )

            station_rows.append({
                'official_object_id':
                    row['official_object_id'],
                'station_id_raw':
                    row['station_id_raw'],
                'station_number_candidate':
                    row['station_number_candidate'],
                'reference_classification':
                    row['reference_classification'],
                'eligible_for_proxy_pilot':
                    'YES'
                    if (
                        is_candidate
                        and road_status
                        == 'BOTH_DIRECTIONS_PRESENT'
                        and not regex_warnings
                    ) else 'NO',
                'official_address':
                    row['official_address'],
                'nearest_osm_node_id':
                    row['nearest_osm_node_id'],
                'indegree_at_node':
                    indeg,
                'outdegree_at_node':
                    outdeg,
                'road_incidence_status':
                    road_status,
                'snap_distance_m_verified':
                    f'{station_geom[row["official_object_id"]]:.3f}',
                'snap_quality':
                    row['snap_quality'],
                'official_layer_not_2025_validation':
                    'YES',
                'observed_departure_origin':
                    'NO'
            })

        print(
            'STATION_GRAPH_INCIDENCE:',
            dict(
                Counter(
                    x['road_incidence_status']
                    for x in station_rows
                    if x['reference_classification']
                    == 'NUMERIC_STATION_REFERENCE_CANDIDATE'
                )
            ),
            flush=True
        )

        print(
            'ROAD_GRAPH_DIRECTED_EDGE_ROWS:',
            graph_count,
            flush=True
        )

        print(
            'ROAD_EDGE_QC:',
            dict(edge_qc),
            flush=True
        )

        # Deterministic, unfitted sample from existing
        # 2025 Seattle training and holdout cohorts.
        subsets = {
            'train': [],
            'holdout': []
        }

        with events_path.open(
            newline='',
            encoding='utf-8-sig'
        ) as f:
            for record in csv.DictReader(f):
                split = record['temporal_split']

                if split not in subsets:
                    raise RuntimeError(
                        'Unknown temporal split'
                    )

                if record['coordinate_diagnostic'] != (
                    'BROAD_SEATTLE_ENVELOPE'
                ):
                    continue

                key = hashlib.sha256(
                    (
                        split + '|' +
                        record['incident_number']
                    ).encode()
                ).hexdigest()

                subsets[split].append(
                    (key, record)
                )

        pilot_events = []

        for split in ('train', 'holdout'):
            selected_events = sorted(
                subsets[split],
                key=lambda item: item[0]
            )[:SAMPLE_PER_SPLIT]

            if len(selected_events) != SAMPLE_PER_SPLIT:
                raise RuntimeError(
                    'Insufficient Seattle pilot events'
                )

            for _, record in selected_events:
                lat = float(record['latitude'])
                lon = float(record['longitude'])

                nearest, distance, quality = nearest_node(
                    conn, lat, lon
                )

                pilot_events.append({
                    'incident_number':
                        record['incident_number'],
                    'temporal_split':
                        split,
                    'exploratory_call_category':
                        record['exploratory_call_category'],
                    'source_latitude':
                        record['latitude'],
                    'source_longitude':
                        record['longitude'],
                    'nearest_road_osm_node_id':
                        nearest,
                    'snap_distance_m':
                        f'{distance:.3f}'
                        if distance is not None else '',
                    'snap_quality':
                        quality,
                    'actual_departure_station_observed':
                        'NO',
                    'directed_route_computed':
                        'NO'
                })

        print(
            'INCIDENT_SNAP_PILOT_ROWS:',
            len(pilot_events),
            flush=True
        )

        print(
            'INCIDENT_SNAP_QUALITY:',
            dict(
                Counter(
                    x['snap_quality']
                    for x in pilot_events
                )
            ),
            flush=True
        )

    finally:
        conn.close()

    station_status = save(
        STATION_OUT,
        csv_content(station_rows)
    )

    pilot_status = save(
        SNAP_OUT,
        csv_content(pilot_events)
    )

    report = {
        'stage': '0.18E',
        'status':
            'SEATTLE_STATION_ORIGIN_AND_SPATIAL_PILOT_AUDITED',
        'upstream_18c_sha256':
            sha(C_AUDIT),
        'upstream_18d_sha256':
            sha(D_AUDIT),
        'official_snapshot_sha256':
            sha(snapshot),
        'road_graph_path':
            str(DB.relative_to(ROOT)),
        'road_graph_size_bytes':
            DB.stat().st_size,
        'road_graph_directed_edge_rows':
            graph_count,
        'road_edge_qc':
            dict(edge_qc),
        'station_reference_features':
            len(stations),
        'numeric_station_candidates':
            len(selected),
        'other_station_reference_features':
            len(unclassified),
        'unclassified_reference_labels':
            [
                x['station_id_raw']
                for x in unclassified
            ],
        'numeric_id_format_warnings':
            regex_warnings,
        'station_graph_incidence_counts':
            dict(
                Counter(
                    x['road_incidence_status']
                    for x in station_rows
                    if x['reference_classification']
                    == 'NUMERIC_STATION_REFERENCE_CANDIDATE'
                )
            ),
        'eligible_station_proxy_count':
            sum(
                x['eligible_for_proxy_pilot'] == 'YES'
                for x in station_rows
            ),
        'station_gate_csv':
            str(STATION_OUT.relative_to(ROOT)),
        'station_gate_sha256':
            sha(STATION_OUT),
        'incident_snap_pilot_csv':
            str(SNAP_OUT.relative_to(ROOT)),
        'incident_snap_pilot_sha256':
            sha(SNAP_OUT),
        'incident_snap_pilot_rows':
            len(pilot_events),
        'incident_snap_quality':
            dict(
                Counter(
                    x['snap_quality']
                    for x in pilot_events
                )
            ),
        'pilot_samples_by_split':
            dict(
                Counter(
                    x['temporal_split']
                    for x in pilot_events
                )
            ),
        'source_data_modified': False,
        'previous_results_modified': False,
        'manuscript_modified': False,
        'observed_vehicle_departure_stations': False,
        'directed_route_simulation_performed': False,
        'note': (
            'Official station GIS is a reference/proxy, '
            'not an observed 2025 dispatch origin. '
            'The coordinate envelope and selected pilot '
            'are diagnostic, not real vehicle missions.'
        )
    }

    audit_status = save(
        AUDIT_OUT,
        (
            json.dumps(
                report,
                indent=2,
                ensure_ascii=False,
                sort_keys=True
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '\n========== FINAL 0.18E ==========',
        flush=True
    )

    for field in (
        'status',
        'station_reference_features',
        'numeric_station_candidates',
        'other_station_reference_features',
        'eligible_station_proxy_count',
        'road_graph_directed_edge_rows',
        'incident_snap_pilot_rows'
    ):
        print(
            field.upper() + ':',
            report[field],
            flush=True
        )

    print(
        'PILOT_SPLITS:',
        report['pilot_samples_by_split'],
        flush=True
    )

    print(
        'INCIDENT_SNAP_QUALITY:',
        report['incident_snap_quality'],
        flush=True
    )

    print('STATION_CSV_STATUS:', station_status)
    print('PILOT_CSV_STATUS:', pilot_status)
    print('AUDIT_STATUS:', audit_status)
    print('AUDIT_SHA256:', sha(AUDIT_OUT))
    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('OBSERVED_DISPATCH_ORIGIN_VERIFIED: NO')
    print('DIRECTED_MISSION_ROUTES_COMPUTED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
