#!/usr/bin/env python3
"""FromNCharge 0.18F: Seattle routing preflight (no route simulation).
Read-only OSM orientation, likely motor-vehicle edge classes and station incidence.
"""
import csv
import hashlib
import io
import json
import math
import sqlite3
from collections import Counter
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
TAB = ROOT / 'results/tables'
DB = ROOT / 'data/processed/roads/seattle/seattle_roads.sqlite3'
E = TAB / 'stage18e_seattle_spatial_gate_audit.json'
D = TAB / 'stage18d_seattle_berlin_reference_audit.json'
C = TAB / 'stage18c_seattle_berlin_cohort_audit.json'
SAMPLE_OUT = TAB / 'stage18f_seattle_reverse_arc_sample.csv'
STATION_OUT = TAB / 'stage18f_seattle_station_motor_incidence.csv'
AUDIT_OUT = TAB / 'stage18f_seattle_road_semantics_audit.json'
EXPECTED_EDGE_ROWS = 3605778
MODULUS = 997
MOTOR_TYPES = {
    'motorway', 'motorway_link', 'trunk', 'trunk_link',
    'primary', 'primary_link', 'secondary', 'secondary_link',
    'tertiary', 'tertiary_link', 'unclassified', 'residential',
    'living_street', 'service', 'road'
}


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for part in iter(lambda: f.read(1048576), b''):
            h.update(part)
    return h.hexdigest()


def audit(path, required):
    if not path.is_file():
        raise RuntimeError('Missing audit: ' + str(path))
    doc = json.loads(path.read_text(encoding='utf-8'))
    if doc.get('status') != required:
        raise RuntimeError('Audit status mismatch: ' + str(path))
    return doc


def checked_csv(relative_path, expected_sha):
    path = ROOT / relative_path
    if not path.is_file() or sha(path) != expected_sha:
        raise RuntimeError('CSV SHA256 mismatch: ' + str(path))
    with path.open(newline='', encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))


def save_immutable(path, data):
    if path.exists():
        if path.read_bytes() != data:
            raise RuntimeError('Refusing different existing output: ' + str(path))
        return 'IDENTICAL_REUSED'
    temp = path.with_name(path.name + '.tmp')
    temp.write_bytes(data)
    temp.replace(path)
    return 'CREATED'


def csv_bytes(rows):
    if not rows:
        raise RuntimeError('CSV has no rows')
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode('utf-8')


def tag_class(value):
    v = (value or '').strip().lower()
    if v in {'yes', 'true', '1'}:
        return 'EXPLICIT_ONEWAY_FORWARD'
    if v in {'-1', 'reverse'}:
        return 'EXPLICIT_ONEWAY_REVERSE'
    if v in {'no', 'false', '0'}:
        return 'EXPLICIT_TWOWAY'
    if v == '':
        return 'UNSPECIFIED'
    return 'UNRECOGNIZED_TAG'


def pipeline_evidence():
    path = ROOT / 'src/cities/stage10c_graphs.py'
    if not path.is_file():
        return []
    lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
    hits = []
    for i, line in enumerate(lines, 1):
        if any(term in line.lower() for term in (
            'oneway', 'road_edges', 'reverse', 'bidirect', 'direction'
        )):
            hits.append({'line': i, 'text': line.strip()[:180]})
    return hits[:25]


def main():
    print('========== FROMNCHARGE STAGE 0.18F ==========', flush=True)
    c = audit(C, 'SEATTLE_CANDIDATE_COHORT_BERLIN_AGGREGATES_AUDITED')
    d = audit(D, 'STATION_REFERENCE_AND_BERLIN_BASELINE_AUDITED')
    e = audit(E, 'SEATTLE_STATION_ORIGIN_AND_SPATIAL_PILOT_AUDITED')

    if (
        d['upstream_18c_sha256'] != sha(C)
        or e['upstream_18d_sha256'] != sha(D)
        or e['upstream_18c_sha256'] != sha(C)
    ):
        raise RuntimeError('0.18C/D/E lineage SHA256 mismatch')

    stations = checked_csv(e['station_gate_csv'], e['station_gate_sha256'])
    incidents = checked_csv(
        e['incident_snap_pilot_csv'],
        e['incident_snap_pilot_sha256']
    )

    if len(stations) != 36 or len(incidents) != 1024:
        raise RuntimeError('0.18E pilot cohort changed')

    eligible = [
        r for r in stations
        if r['eligible_for_proxy_pilot'] == 'YES'
    ]

    if len(eligible) != 33 or e['eligible_station_proxy_count'] != 33:
        raise RuntimeError('Expected 33 preliminary station proxies')

    if any(r['nearest_road_osm_node_id'] == '' for r in incidents):
        raise RuntimeError('0.18E pilot lacks a node')

    if (
        not DB.is_file()
        or DB.stat().st_size != e['road_graph_size_bytes']
    ):
        raise RuntimeError('Road graph missing or size changed')

    print('UPSTREAM_LINEAGE: VERIFIED', flush=True)
    print('PRELIMINARY_STATION_PROXIES:', len(eligible), flush=True)
    print('SNAPPED_INCIDENT_PILOT:', len(incidents), flush=True)

    station_nodes = {
        int(r['nearest_osm_node_id'])
        for r in stations if r['nearest_osm_node_id']
    }

    motor_in = Counter()
    motor_out = Counter()
    raw_oneway = Counter()
    classes = Counter()
    highways = Counter()
    ways_by_class = Counter()
    motor_by_tag = Counter()
    speed_missing = Counter()
    sample = {}
    invalid_rows = 0
    self_loops = 0
    edge_rows = 0

    conn = sqlite3.connect(
        DB.as_uri() + '?mode=ro',
        uri=True,
        timeout=30
    )
    conn.execute('PRAGMA query_only=ON')

    try:
        indices = [
            r[1]
            for r in conn.execute('PRAGMA index_list("road_edges")')
        ]
        print('ROAD_EDGE_INDICES:', indices, flush=True)

        cursor = conn.execute(
            'SELECT edge_id, from_node, to_node, length_m, '
            'highway, oneway_tag, maxspeed_tag FROM road_edges'
        )

        while True:
            batch = cursor.fetchmany(50000)
            if not batch:
                break

            for eid, src, dst, length, highway, oneway, speed in batch:
                edge_rows += 1

                if (
                    src is None or dst is None or length is None
                    or not math.isfinite(float(length))
                    or float(length) <= 0
                ):
                    invalid_rows += 1
                    continue

                if src == dst:
                    self_loops += 1

                road_type = str(highway or '').strip().lower()
                tag = str(oneway or '').strip().lower()
                kind = tag_class(tag)

                raw_oneway[tag if tag else '<EMPTY>'] += 1
                classes[kind] += 1
                highways[road_type if road_type else '<EMPTY>'] += 1

                is_motor_candidate = road_type in MOTOR_TYPES

                ways_by_class[
                    'MOTOR_HIGHWAY_TYPE_CANDIDATE'
                    if is_motor_candidate
                    else 'OTHER_HIGHWAY_TYPE'
                ] += 1

                if is_motor_candidate:
                    motor_by_tag[kind] += 1

                    if src in station_nodes:
                        motor_out[src] += 1

                    if dst in station_nodes:
                        motor_in[dst] += 1

                    if not str(speed or '').strip():
                        speed_missing[
                            'MOTOR_EDGE_ROWS_WITHOUT_MAXSPEED'
                        ] += 1

                if int(eid) % MODULUS == 0:
                    sample[int(eid)] = {
                        'edge_id': int(eid),
                        'from_node': int(src),
                        'to_node': int(dst),
                        'highway': road_type,
                        'oneway_tag': tag,
                        'oneway_semantics': kind,
                        'motor_highway_candidate': (
                            'YES' if is_motor_candidate else 'NO'
                        )
                    }

            if edge_rows % 500000 < len(batch):
                print(
                    'EDGE_ROWS_INSPECTED:',
                    edge_rows,
                    flush=True
                )

        if edge_rows != EXPECTED_EDGE_ROWS or invalid_rows:
            raise RuntimeError(
                f'Graph QC unexpected: rows={edge_rows}, invalid={invalid_rows}'
            )

        if not sample:
            raise RuntimeError('No deterministic reverse-arc samples')

        targets = {
            (v['to_node'], v['from_node'])
            for v in sample.values()
        }

        found = set()
        count = 0

        cursor = conn.execute(
            'SELECT from_node, to_node FROM road_edges'
        )

        while True:
            batch = cursor.fetchmany(50000)
            if not batch:
                break

            count += len(batch)

            for u, v in batch:
                if (u, v) in targets:
                    found.add((u, v))

            if count % 1000000 < len(batch):
                print(
                    'REVERSE_SCAN_ROWS:',
                    count,
                    flush=True
                )

        if count != edge_rows:
            raise RuntimeError('Reverse scan edge count differs')

    finally:
        conn.close()

    sample_rows = []
    by_kind = Counter()

    for r in sorted(sample.values(), key=lambda x: x['edge_id']):
        mirrored = (
            r['to_node'], r['from_node']
        ) in found

        r['reverse_stored_arc_present'] = (
            'YES' if mirrored else 'NO'
        )

        by_kind[
            (r['oneway_semantics'], r['reverse_stored_arc_present'])
        ] += 1

        sample_rows.append(r)

    station_rows = []

    for r in stations:
        node = int(r['nearest_osm_node_id'])
        a, b = motor_in[node], motor_out[node]

        station_rows.append({
            'official_object_id': r['official_object_id'],
            'station_id_raw': r['station_id_raw'],
            'station_number_candidate': r['station_number_candidate'],
            'reference_classification': r['reference_classification'],
            'stage18e_proxy_eligible': r['eligible_for_proxy_pilot'],
            'nearest_osm_node_id': str(node),
            'motor_candidate_incoming_edge_rows': a,
            'motor_candidate_outgoing_edge_rows': b,
            'motor_candidate_both_in_and_out': (
                'YES' if a > 0 and b > 0 else 'NO'
            ),
            'whole_network_reachability_proven': 'NO',
            'actual_2025_vehicle_origin_proven': 'NO'
        })

    station_counts = Counter(
        r['motor_candidate_both_in_and_out']
        for r in station_rows
        if r['stage18e_proxy_eligible'] == 'YES'
    )

    evidence = pipeline_evidence()

    print('STORED_EDGE_ROWS:', edge_rows, flush=True)
    print('EXPLICIT_ONEWAY_CLASS_COUNTS:', dict(classes), flush=True)
    print('TOP_HIGHWAY_TYPES:', highways.most_common(25), flush=True)
    print(
        'MOTOR_CANDIDATE_EDGE_ROWS:',
        ways_by_class['MOTOR_HIGHWAY_TYPE_CANDIDATE'],
        flush=True
    )
    print(
        'MOTOR_CANDIDATE_ONEWAY_CLASSES:',
        dict(motor_by_tag),
        flush=True
    )
    print(
        'MOTOR_CANDIDATE_STATION_IN_OUT:',
        dict(station_counts),
        flush=True
    )
    print(
        'DETERMINISTIC_REVERSE_SAMPLES:',
        len(sample_rows),
        flush=True
    )
    print(
        'REVERSE_STORED_ARC_BY_ONEWAY:',
        sorted(
            [
                {'class': k[0], 'mirror': k[1], 'n': v}
                for k, v in by_kind.items()
            ],
            key=lambda x: (x['class'], x['mirror'])
        ),
        flush=True
    )
    print(
        'STAGE10C_ORIENTATION_CODE_LINES:',
        evidence,
        flush=True
    )

    sample_status = save_immutable(
        SAMPLE_OUT, csv_bytes(sample_rows)
    )
    station_status = save_immutable(
        STATION_OUT, csv_bytes(station_rows)
    )

    report = {
        'stage': '0.18F',
        'status': 'SEATTLE_DIRECTED_ROAD_SEMANTICS_PREFLIGHT_AUDITED',
        'upstream_18c_sha256': sha(C),
        'upstream_18d_sha256': sha(D),
        'upstream_18e_sha256': sha(E),
        'source_road_db': str(DB.relative_to(ROOT)),
        'source_road_db_sha256': sha(DB),
        'source_road_db_size_bytes': DB.stat().st_size,
        'source_station_gate_sha256': e['station_gate_sha256'],
        'source_incident_pilot_sha256': e['incident_snap_pilot_sha256'],
        'directed_stored_edge_rows': edge_rows,
        'raw_oneway_tags': dict(raw_oneway),
        'oneway_tag_classes': dict(classes),
        'highway_type_top_40': highways.most_common(40),
        'motor_highway_candidate_edge_rows':
            ways_by_class['MOTOR_HIGHWAY_TYPE_CANDIDATE'],
        'motor_candidate_tag_classes': dict(motor_by_tag),
        'motor_candidate_speed_missing': dict(speed_missing),
        'self_loops': self_loops,
        'invalid_edge_rows': invalid_rows,
        'sample_modulus': MODULUS,
        'sample_row_count': len(sample_rows),
        'reverse_pair_presence_sample_counts': sorted(
            [
                {
                    'oneway_semantics': k[0],
                    'reverse_stored_arc_present': k[1],
                    'count': v
                }
                for k, v in by_kind.items()
            ],
            key=lambda x: (
                x['oneway_semantics'],
                x['reverse_stored_arc_present']
            )
        ),
        'station_motor_candidate_incidence_counts': dict(station_counts),
        'graph_builder_orientation_code_lines': evidence,
        'sample_csv': str(SAMPLE_OUT.relative_to(ROOT)),
        'sample_csv_sha256': sha(SAMPLE_OUT),
        'station_csv': str(STATION_OUT.relative_to(ROOT)),
        'station_csv_sha256': sha(STATION_OUT),
        'interpretation': {
            'stored_reverse_arc_absence_does_not_prove_oneway': True,
            'motor_highway_type_does_not_prove_vehicle_access': True,
            'tag_blank_direction_unresolved_until_graph_policy_specified': True,
            'actual_dispatch_origins_known': False,
            'route_computation_completed': False,
            'no_synthetic_events_created': True
        },
        'raw_data_modified': False,
        'previous_results_modified': False,
        'manuscript_modified': False
    }

    payload = (
        json.dumps(
            report,
            indent=2,
            ensure_ascii=False,
            sort_keys=True
        ) + '\n'
    ).encode('utf-8')

    audit_status = save_immutable(AUDIT_OUT, payload)

    print('\n========== FINAL 0.18F ==========', flush=True)
    print('STATUS:', report['status'])
    print('SOURCE_EDGE_ROWS:', edge_rows)
    print('REVERSE_SAMPLES:', len(sample_rows))
    print('STATION_MOTOR_INCIDENCE:', dict(station_counts))
    print('SAMPLE_CSV_STATUS:', sample_status)
    print('STATION_CSV_STATUS:', station_status)
    print('AUDIT_STATUS:', audit_status)
    print('AUDIT_SHA256:', sha(AUDIT_OUT))
    print('RAW_DATA_MODIFIED: NO')
    print('PREVIOUS_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('ROUTE_SIMULATION_PERFORMED: NO')
    print('========== REPORT END ==========', flush=True)


if __name__ == '__main__':
    main()
