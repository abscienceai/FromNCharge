#!/usr/bin/env python3
"""FromNCharge 0.18B — Seattle/Berlin semantic data gate.

Read-only source inspection. No synthetic observations,
no assumed vehicle origins, no scientific-result replacement.
"""

import csv
import hashlib
import json
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
TAB = ROOT / 'results/tables'
OUT = TAB / 'stage18b_seattle_berlin_semantic_gate.json'

SEATTLE_DIR = ROOT / 'data/raw/seattle/calls_2025'

SEATTLE_REQUIRED = {
    'address', 'type', 'datetime', 'latitude',
    'longitude', 'report_location', 'incident_number'
}


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for part in iter(lambda: f.read(1 << 20), b''):
            h.update(part)
    return h.hexdigest()


def save_new_or_identical(path, document):
    content = (
        json.dumps(
            document, indent=2,
            ensure_ascii=False, sort_keys=True
        ) + '\n'
    ).encode('utf-8')

    if path.exists():
        if path.read_bytes() == content:
            return path, 'IDENTICAL_REUSED'

        name = path.stem + '_' + hashlib.sha256(
            content
        ).hexdigest()[:12] + path.suffix

        path = path.with_name(name)

        if path.exists():
            if path.read_bytes() != content:
                raise RuntimeError(
                    'Versioned report hash collision'
                )
            return path, 'VERSIONED_REUSED'

    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(content)
    tmp.replace(path)

    return path, 'CREATED'


def parse_date(text):
    s = text.strip()

    if not s:
        return None

    try:
        return datetime.fromisoformat(
            s.replace('Z', '+00:00')
        )
    except ValueError:
        pass

    formats = (
        '%m/%d/%Y %I:%M:%S %p',
        '%m/%d/%Y %H:%M:%S',
        '%m/%d/%Y',
        '%Y-%m-%d %H:%M:%S',
        '%Y-%m-%d',
        '%m/%d/%y %I:%M:%S %p',
        '%m/%d/%y %H:%M:%S'
    )

    for fmt in formats:
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue

    return None


def coordinate(row):
    try:
        lat = float(row['latitude'])
        lon = float(row['longitude'])

        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return 'INVALID'

        if 47.3 <= lat <= 47.9 and -122.65 <= lon <= -122.0:
            return 'BROAD_SEATTLE_ENVELOPE'

        return 'OUTSIDE_DIAGNOSTIC_ENVELOPE'

    except (TypeError, ValueError, KeyError):
        return 'MISSING_OR_INVALID'


def seattle():
    print(
        '\n========== SEATTLE 2025 FULL RECORD AUDIT ==========',
        flush=True
    )

    files = sorted(SEATTLE_DIR.glob('seattle_2025-??.csv'))

    if len(files) != 12:
        raise RuntimeError(
            'Expected 12 Seattle monthly CSV files'
        )

    names = [p.stem[-7:] for p in files]

    expected = [
        '2025-' + str(i).zfill(2)
        for i in range(1, 13)
    ]

    if names != expected:
        raise RuntimeError(
            'Seattle monthly coverage mismatch: ' + str(names)
        )

    months = []
    types = Counter()
    ids = Counter()
    id_months = defaultdict(set)
    coordinate_counts = Counter()
    date_counts = Counter()
    total_rows = 0

    for file in files:
        month = file.stem[-7:]
        current = Counter()
        first_types = []

        with file.open(
            encoding='utf-8-sig',
            newline='',
            errors='replace'
        ) as stream:

            reader = csv.DictReader(stream)

            if not SEATTLE_REQUIRED.issubset(
                set(reader.fieldnames or [])
            ):
                raise RuntimeError(
                    'Seattle source schema mismatch: ' + file.name
                )

            for row in reader:
                total_rows += 1
                current['rows'] += 1

                ident = (
                    row.get('incident_number') or ''
                ).strip()

                if ident:
                    ids[ident] += 1
                    id_months[ident].add(month)
                else:
                    current['missing_incident_id'] += 1

                event_type = (
                    row.get('type') or ''
                ).strip()

                if event_type:
                    types[event_type] += 1

                    if event_type not in first_types and len(first_types) < 5:
                        first_types.append(event_type)
                else:
                    current['missing_type'] += 1

                geo = coordinate(row)
                coordinate_counts[geo] += 1
                current[geo] += 1

                dt_text = row.get('datetime') or ''
                dt = parse_date(dt_text)

                if dt is None:
                    current['date_missing_or_unparsed'] += 1
                else:
                    detected = dt.strftime('%Y-%m')
                    date_counts[detected] += 1
                    current['date_parsed'] += 1

                    if detected != month:
                        current['date_month_mismatch'] += 1

        if current['rows'] == 0:
            raise RuntimeError(
                'Empty Seattle monthly file: ' + file.name
            )

        rec = {
            'month': month,
            'file': str(file.relative_to(ROOT)),
            'sha256': sha(file),
            'bytes': file.stat().st_size,
            'counts': dict(current),
            'sample_event_types': first_types
        }

        months.append(rec)

        print(
            'MONTH:', month,
            'ROWS:', current['rows'],
            'BROAD_ENVELOPE:',
            current['BROAD_SEATTLE_ENVELOPE'],
            'UNPARSED_DATES:',
            current['date_missing_or_unparsed'],
            'MONTH_MISMATCH:',
            current['date_month_mismatch'],
            flush=True
        )

    cross_month = sum(
        len(value) > 1
        for value in id_months.values()
    )

    repeat_ids = sum(
        value > 1
        for value in ids.values()
    )

    result = {
        'monthly_files': 12,
        'source_rows': total_rows,
        'distinct_nonempty_incident_ids': len(ids),
        'incident_ids_with_multiple_rows': repeat_ids,
        'incident_ids_across_multiple_months': cross_month,
        'coordinate_diagnostics': dict(coordinate_counts),
        'datetime_month_distribution': dict(date_counts),
        'event_type_count': len(types),
        'top_event_types': types.most_common(25),
        'months': months,
        'historical_vehicle_departure_verified': False,
        'observed_response_duration_columns_available': False,
        'coordinate_envelope_is_diagnostic_only': True,
        'duplicates_are_not_automatically_removed': True
    }

    print('SOURCE_ROWS:', total_rows)
    print('DISTINCT_INCIDENT_IDS:', len(ids))
    print('MULTIROW_INCIDENT_IDS:', repeat_ids)
    print('CROSS_MONTH_INCIDENT_IDS:', cross_month)
    print('COORDINATE_COUNTS:', dict(coordinate_counts))
    print('TOP_EVENT_TYPES:', types.most_common(15))

    return result


def table_preview(path):
    raw = path.open('rb').read(65536)

    try:
        sample = raw.decode('utf-8-sig')
        encoding = 'utf-8-sig'
    except UnicodeDecodeError:
        sample = raw.decode('cp1252', errors='replace')
        encoding = 'cp1252'

    lines = [
        line for line in sample.splitlines()
        if line.strip()
    ]

    candidate = lines[:30]

    try:
        delimiter = csv.Sniffer().sniff(
            '\n'.join(candidate),
            delimiters=',;\t|'
        ).delimiter
    except csv.Error:
        delimiter = max(
            ',;\t|',
            key=lambda sep: sum(
                line.count(sep)
                for line in candidate[:8]
            )
        )

    with path.open(
        'r',
        encoding=encoding,
        errors='replace',
        newline=''
    ) as f:
        reader = csv.reader(f, delimiter=delimiter)
        rows = list(reader)

    first_nonempty = next(
        (row for row in rows if any(x.strip() for x in row)),
        []
    )

    widths = Counter(
        len(row) for row in rows
        if any(x.strip() for x in row)
    )

    return {
        'path': str(path.relative_to(ROOT)),
        'bytes': path.stat().st_size,
        'sha256': sha(path),
        'encoding': encoding,
        'delimiter': repr(delimiter),
        'physical_csv_rows': len(rows),
        'first_row_fields': first_nonempty[:35],
        'first_row_field_count': len(first_nonempty),
        'row_width_counts': dict(widths),
        'first_three_nonempty_rows': [
            [x[:95] for x in row[:15]]
            for row in rows
            if any(x.strip() for x in row)
        ][:3]
    }


def berlin():
    print(
        '\n========== BERLIN MISSION DATA RESOLUTION ==========',
        flush=True
    )

    paths = [
        ROOT / 'data/raw/berlin/BFw_mission_data_daily.csv',
        ROOT / 'data/raw/berlin/BFw_mission_data_monthly.csv'
    ]

    results = []

    for path in paths:
        if not path.is_file():
            raise RuntimeError(
                'Missing Berlin mission data: ' + str(path)
            )

        info = table_preview(path)
        results.append(info)

        print(
            'SOURCE:', info['path'],
            'ROWS:', info['physical_csv_rows'],
            'DELIMITER:', info['delimiter'],
            'ENCODING:', info['encoding'],
            flush=True
        )
        print(
            'FIELDS:',
            json.dumps(
                info['first_row_fields'],
                ensure_ascii=False
            ),
            flush=True
        )
        print(
            'FIRST_ROWS:',
            json.dumps(
                info['first_three_nonempty_rows'],
                ensure_ascii=False
            ),
            flush=True
        )

    # Identify the likely header section in the BNetzA
    # registry without treating the first banner row as data.
    bna = ROOT / (
        'data/raw/charging/berlin/'
        'bna_charging_snapshot.csv'
    )

    if not bna.is_file():
        raise RuntimeError(
            'Berlin BNetzA source missing'
        )

    with bna.open('rb') as f:
        prefix = f.read(70000)

    try:
        text = prefix.decode('utf-8-sig')
        encoding = 'utf-8-sig'
    except UnicodeDecodeError:
        text = prefix.decode(
            'cp1252', errors='replace'
        )
        encoding = 'cp1252'

    first_lines = text.splitlines()[:35]

    header_candidates = []

    for index, line in enumerate(first_lines, start=1):
        words = line.lower()

        if (
            line.count(';') >= 5
            and any(x in words for x in (
                'betreiber', 'postleitzahl',
                'breitengrad', 'bundesland',
                'ladeeinrichtung'
            ))
        ):
            header_candidates.append({
                'line_number': index,
                'preview': line[:550]
            })

    print(
        '\nBERLIN_BNA_ENCODING:',
        encoding
    )
    print(
        'BERLIN_BNA_HEADER_CANDIDATES:',
        json.dumps(
            header_candidates[:8],
            ensure_ascii=False
        )
    )

    return {
        'mission_sources': results,
        'bna_source': str(bna.relative_to(ROOT)),
        'bna_source_bytes': bna.stat().st_size,
        'bna_encoding_preview': encoding,
        'bna_header_candidates': header_candidates,
        'incident_level_data_confirmed': False,
        'individual_mission_routes_confirmed': False,
        'semantic_status': 'AWAITING_COLUMN_INTERPRETATION'
    }


def infrastructure(city):
    print(
        '\n==========',
        city.upper(),
        'GRAPH AND CHARGING PROXY ==========',
        flush=True
    )

    database = ROOT / (
        f'data/processed/roads/{city}/{city}_roads.sqlite3'
    )

    if not database.is_file():
        raise RuntimeError(
            'Missing road graph: ' + str(database)
        )

    conn = sqlite3.connect(
        database.as_uri() + '?mode=ro',
        uri=True, timeout=5
    )
    conn.execute('PRAGMA query_only=ON')

    try:
        tables = {
            row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }

        if not {'road_nodes', 'road_edges'}.issubset(tables):
            raise RuntimeError(
                city + ': required road tables absent'
            )

        fields = {}

        for name in ('road_nodes', 'road_edges'):
            fields[name] = [
                row[1] for row in conn.execute(
                    'PRAGMA table_info("' + name + '")'
                )
            ]
    finally:
        conn.close()

    snap = ROOT / (
        f'results/tables/{city}_charging_road_snap.csv'
    )

    if not snap.is_file():
        raise RuntimeError(
            'Missing charger snaps: ' + str(snap)
        )

    counts = Counter()
    ids = set()
    source_types = Counter()
    status = Counter()
    snap_quality = Counter()

    with snap.open(
        newline='', encoding='utf-8-sig'
    ) as stream:
        reader = csv.DictReader(stream)

        required = {
            'source_id', 'source_type',
            'dc_ports', 'access_code',
            'source_status',
            'analysis_access_candidate',
            'nearest_osm_node_id',
            'snap_quality'
        }

        if not required.issubset(reader.fieldnames or []):
            raise RuntimeError(
                'Charger snap schema mismatch: ' + city
            )

        for row in reader:
            counts['rows'] += 1

            ident = row['source_id']

            if ident in ids:
                counts['repeated_source_id_rows'] += 1

            ids.add(ident)

            source_types[row['source_type']] += 1
            status[row['source_status']] += 1
            snap_quality[row['snap_quality']] += 1

            if row['nearest_osm_node_id'].strip():
                counts['has_nearest_road_node'] += 1

            if row['analysis_access_candidate'].strip() == '1':
                counts['analysis_access_candidate'] += 1

            dc_text = row['dc_ports'].strip()

            if dc_text:
                counts['dc_ports_reported_rows'] += 1

                try:
                    if float(dc_text) > 0:
                        counts['positive_dc_ports_rows'] += 1
                except ValueError:
                    counts['non_numeric_dc_ports_rows'] += 1

    print('ROAD_NODE_FIELDS:', fields['road_nodes'])
    print('ROAD_EDGE_FIELDS:', fields['road_edges'])
    print('CHARGER_COUNTS:', dict(counts))
    print('CHARGER_SOURCE_TYPES:', dict(source_types))
    print('CHARGER_SOURCE_STATUS:', dict(status))
    print('CHARGER_SNAP_QUALITY:', dict(snap_quality))

    return {
        'road_db': str(database.relative_to(ROOT)),
        'road_db_bytes': database.stat().st_size,
        'road_table_columns': fields,
        'charging_snap_file': str(snap.relative_to(ROOT)),
        'charging_snap_sha256': sha(snap),
        'charging_counts': dict(counts),
        'charging_source_types': dict(source_types),
        'charging_source_status': dict(status),
        'charging_snap_quality': dict(snap_quality),
        'charging_operational_status_verified': False,
        'route_connectivity_verified_here': False
    }


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18B ==========',
        flush=True
    )

    earlier = TAB / (
        'stage18a_seattle_berlin_readiness_inventory.json'
    )

    if not earlier.is_file():
        raise RuntimeError(
            'Stage 0.18A inventory not found'
        )

    report = {
        'stage': '0.18B',
        'status': 'SEATTLE_BERLIN_SEMANTIC_GATE_COMPLETED',
        'input_18a_sha256': sha(earlier),
        'seattle': seattle(),
        'berlin': berlin(),
        'infrastructure': {
            'seattle': infrastructure('seattle'),
            'berlin': infrastructure('berlin')
        },
        'scientific_constraints': {
            'no_synthetic_missions': True,
            'historical_station_departure_not_assumed': True,
            'observed_electric_fleet_not_assumed': True,
            'charging_registry_not_operational_proof': True,
            'aggregate_berlin_records_not_disaggregated': True,
            'individual_mission_energy_not_yet_calculated': True
        },
        'raw_data_modified': False,
        'previous_results_modified': False,
        'manuscript_modified': False
    }

    path, result = save_new_or_identical(
        OUT, report
    )

    print(
        '\n========== FINAL 0.18B ==========',
        flush=True
    )
    print('STATUS:', report['status'])
    print(
        'SEATTLE_SOURCE_ROWS:',
        report['seattle']['source_rows']
    )
    print(
        'SEATTLE_DISTINCT_INCIDENT_IDS:',
        report['seattle']['distinct_nonempty_incident_ids']
    )
    print(
        'SEATTLE_CROSS_MONTH_IDS:',
        report['seattle']['incident_ids_across_multiple_months']
    )
    print(
        'BERLIN_MISSION_FILES:',
        len(report['berlin']['mission_sources'])
    )
    print('REPORT_STATUS:', result)
    print('REPORT_PATH:', path.relative_to(ROOT))
    print('REPORT_SHA256:', sha(path))
    print('RAW_DATA_MODIFIED: NO')
    print('PREVIOUS_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('NEW_MISSION_SIMULATION_PERFORMED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
