#!/usr/bin/env python3
"""FromNCharge 0.18W: read-only Berlin source-schema preflight."""
import csv
import hashlib
import json
import sqlite3
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

SOURCES = {
    'berlin_daily':
        ROOT / 'data/raw/berlin/BFw_mission_data_daily.csv',
    'berlin_monthly':
        ROOT / 'data/raw/berlin/BFw_mission_data_monthly.csv',
    'berlin_chargers':
        ROOT / 'data/raw/charging/berlin/bna_charging_snapshot.csv',
    'berlin_roads':
        ROOT / 'data/processed/roads/berlin/berlin_roads.sqlite3',
    'berlin_charging_road_snap':
        T / 'berlin_charging_road_snap.csv',
    'berlin_source_audit':
        T / 'berlin_source_audit.json',
    'london_18v2_audit':
        T / 'stage18v2_london_actual_schema_reconciliation_audit.json',
}

OUT = T / 'stage18w_berlin_source_preflight_audit.json'


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1048576), b''):
            h.update(block)
    return h.hexdigest()


def csv_info(path):
    with path.open('rb') as f:
        prefix = f.read(65536)

    if not prefix:
        raise RuntimeError('Empty CSV: ' + str(path))

    encoding = 'utf-8-sig'
    try:
        sample = prefix.decode(encoding)
    except UnicodeDecodeError:
        encoding = 'cp1252'
        sample = prefix.decode(encoding, errors='replace')

    try:
        dialect = csv.Sniffer().sniff(
            sample,
            delimiters=',;\t|'
        )
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = (
            ';' if sample.count(';') > sample.count(',')
            else ','
        )

    with path.open(
        encoding=encoding,
        errors='replace',
        newline=''
    ) as stream:
        reader = csv.DictReader(
            stream,
            delimiter=delimiter
        )
        header = reader.fieldnames or []

        if len(header) < 2:
            raise RuntimeError(
                'CSV structure unresolved: ' + str(path)
            )

        count = 0
        preview = []

        for row in reader:
            count += 1
            if count <= 2:
                preview.append({
                    key: (value or '')[:75]
                    for key, value in row.items()
                    if key is not None
                })

    return {
        'delimiter': repr(delimiter),
        'encoding': encoding,
        'row_count': count,
        'columns': header,
        'first_two_rows': preview,
    }


def sqlite_info(path):
    uri = path.resolve().as_uri() + '?mode=ro&immutable=1'

    connection = sqlite3.connect(
        uri,
        uri=True
    )

    try:
        connection.execute('PRAGMA query_only=ON')

        table_names = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' "
                "ORDER BY name"
            )
        ]

        tables = {}

        for table in table_names:
            quoted = '"' + table.replace('"', '""') + '"'

            columns = [
                {
                    'name': r[1],
                    'type': r[2],
                    'primary_key': bool(r[5])
                }
                for r in connection.execute(
                    'PRAGMA table_info(' + quoted + ')'
                )
            ]

            tables[table] = {
                'columns': columns,
                'row_count_computed': False
            }

        return {
            'table_count': len(table_names),
            'tables': tables
        }
    finally:
        connection.close()


def safe_output(path, data):
    encoded = (
        json.dumps(
            data,
            indent=2,
            sort_keys=True,
            ensure_ascii=False
        ) + '\n'
    ).encode('utf-8')

    if path.exists():
        if path.read_bytes() != encoded:
            raise RuntimeError(
                'Refusing to overwrite existing audit'
            )
        return 'IDENTICAL_REUSED'

    path.write_bytes(encoded)
    return 'CREATED'


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18W ==========',
        flush=True
    )

    for name, path in SOURCES.items():
        if not path.is_file():
            raise RuntimeError(
                'Missing source ' + name + ': ' + str(path)
            )

    london = json.loads(
        SOURCES['london_18v2_audit'].read_text(
            encoding='utf-8'
        )
    )

    if london.get('status') != (
        'LONDON_1056_REAL_SCHEMA_SCENARIOS_106656_STATIONS_RECONCILED'
    ):
        raise RuntimeError(
            'London Stage18V-R2 has not been validated'
        )

    records = {}

    for name, path in SOURCES.items():
        size = path.stat().st_size

        record = {
            'path': str(path.relative_to(ROOT)),
            'size_bytes': size,
            'sha256': (
                sha(path)
                if size <= 256 * 1024 * 1024
                else None
            ),
            'large_file_sha256_skipped':
                size > 256 * 1024 * 1024
        }

        if path.suffix.lower() == '.csv':
            record['schema'] = csv_info(path)

        elif path.suffix.lower() == '.sqlite3':
            record['schema'] = sqlite_info(path)

        elif path.suffix.lower() == '.json':
            obj = json.loads(
                path.read_text(encoding='utf-8')
            )
            record['top_level_keys'] = sorted(obj)

        records[name] = record

        print(
            'SOURCE:',
            name,
            'BYTES:',
            size,
            'SHA256:',
            record['sha256'] or 'NOT_COMPUTED_LARGE_FILE',
            flush=True
        )

        if 'schema' in record:
            info = record['schema']

            if 'columns' in info:
                print(
                    'CSV_ROWS:',
                    info['row_count'],
                    'COLUMNS:',
                    info['columns'],
                    flush=True
                )

                for row in info['first_two_rows']:
                    print(
                        'CSV_SAMPLE:',
                        row,
                        flush=True
                    )

            if 'tables' in info:
                print(
                    'SQLITE_TABLE_COUNT:',
                    info['table_count'],
                    flush=True
                )

                for table, details in info['tables'].items():
                    print(
                        'SQLITE_TABLE:',
                        table,
                        'COLUMNS:',
                        [
                            x['name']
                            for x in details['columns']
                        ],
                        flush=True
                    )

        if 'top_level_keys' in record:
            print(
                'AUDIT_KEYS:',
                name,
                record['top_level_keys'],
                flush=True
            )

    report = {
        'stage': '0.18W',
        'status':
            'BERLIN_REAL_SOURCE_SCHEMAS_AND_LONDON_LINEAGE_INVENTORIED',
        'verified_london_18v2_audit_sha256':
            sha(SOURCES['london_18v2_audit']),
        'source_records': records,
        'scientific_limits': {
            'berlin_incident_level_coordinates_verified':
                False,
            'berlin_vehicle_mission_energy_simulated':
                False,
            'berlin_charger_operation_live_verified':
                False,
            'berlin_road_dc_counterfactuals_executed':
                False,
            'file_presence_not_equivalent_to_data_eligibility':
                True,
            'raw_sources_modified':
                False,
            'old_results_modified':
                False,
            'manuscript_modified':
                False
        }
    }

    status = safe_output(
        OUT,
        report
    )

    print(
        '\n========== FINAL 0.18W ==========',
        flush=True
    )
    print('STATUS:', report['status'])
    print('BERLIN_SOURCE_RECORDS:', len(records))
    print('AUDIT_STATUS:', status)
    print('AUDIT_SHA256:', sha(OUT))
    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
