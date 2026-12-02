#!/usr/bin/env python3
"""Stage 0.17B: Four-city source and simulation readiness.

Scope: /home/msoylu/alper/FromNCharge ONLY.
No downloads, no synthetic incidents, no input modifications.
"""

import csv
import hashlib
import json
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'
INVENTORY = T / 'stage17a_multicity_inventory.json'
MONTHLY = T / 'stage17b_source_months_and_files.csv'
CITY_TABLE = T / 'stage17b_four_city_capability_matrix.csv'
AUDIT = T / 'stage17b_four_city_readiness_audit.json'

SOURCES = {
    'san_francisco': (
        'data/raw/san_francisco/calls_2025',
        'san_francisco_2025-*.csv',
        'call_date',
        'incident_number',
    ),
    'seattle': (
        'data/raw/seattle/calls_2025',
        'seattle_2025-*.csv',
        'datetime',
        'incident_number',
    ),
}

COUNT_KEYS = (
    'mission_count_all',
    'mission_count_ems',
    'mission_count_fire',
    'mission_count_technical_rescue',
)

DATE_ISO = re.compile(
    r'^\s*(20\d{2})[-/](0?[1-9]|1[0-2])(?:[-/]|\b)'
)
DATE_US = re.compile(
    r'^\s*(0?[1-9]|1[0-2])[-/]\d{1,2}[-/](20\d{2})\b'
)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for part in iter(
            lambda: f.read(1 << 20), b''
        ):
            h.update(part)
    return h.hexdigest()


def csv_iter(path):
    with path.open(
        newline='',
        encoding='utf-8-sig',
        errors='replace'
    ) as f:
        reader = csv.DictReader(f)

        if not reader.fieldnames:
            raise ValueError(
                'Missing CSV header: ' + str(path)
            )

        for r in reader:
            yield r


def headers(path):
    with path.open(
        newline='',
        encoding='utf-8-sig',
        errors='replace'
    ) as f:
        return csv.DictReader(f).fieldnames or []


def year_month(value):
    value = (value or '').strip()

    m = DATE_ISO.match(value)
    if m:
        return '%s-%02d' % (
            m.group(1), int(m.group(2))
        )

    m = DATE_US.match(value)
    if m:
        return '%s-%02d' % (
            m.group(2), int(m.group(1))
        )

    return None


def normalized(value):
    return re.sub(
        r'[^a-z0-9]', '', value.lower()
    )


def coordinate_columns(h):
    d = {
        normalized(k): k for k in h
    }

    return (
        d.get('latitude') or d.get('lat'),
        d.get('longitude')
        or d.get('lon')
        or d.get('lng')
    )


def valid_position(r, lat, lon):
    if not lat or not lon:
        return False

    try:
        x = float(r.get(lat, ''))
        y = float(r.get(lon, ''))

        return (
            -90 <= x <= 90
            and -180 <= y <= 180
            and not (x == 0 and y == 0)
        )

    except (TypeError, ValueError):
        return False


def source_entry(city, typ, p, count,
                 date_field, incident_field):
    return {
        'city': city,
        'source_type': typ,
        'file': str(p.relative_to(ROOT)),
        'rows': count,
        'bytes': p.stat().st_size,
        'sha256': sha(p),
        'date_column': date_field,
        'incident_id_column': incident_field,
    }


def inspect_calls(city, folder, pattern,
                  date_field, id_field):
    files = sorted(
        (ROOT / folder).glob(pattern)
    )

    stats = {
        'files': len(files),
        'rows': 0,
        'rows_2025': 0,
        'date_parsed': 0,
        'unique_incident_ids': 0,
        'rows_with_incident_id': 0,
        'rows_with_valid_latlon': 0,
        'rows_with_station_name': 0,
        'rows_with_unit_id': 0,
        'rows_with_dispatch_and_arrival': 0,
        'months_file': [],
        'months_observed': [],
        'schema_drift': False,
        'headers': [],
    }

    ids = set()
    month_counts = Counter()
    manifest = []

    for p in files:
        h = headers(p)

        if not stats['headers']:
            stats['headers'] = h

        elif h != stats['headers']:
            stats['schema_drift'] = True

        lat, lon = coordinate_columns(h)

        station = next(
            (
                c for c in h
                if normalized(c) in (
                    'stationname',
                    'firestation',
                    'stationid',
                    'originstation'
                )
            ), None
        )

        unit = next(
            (
                c for c in h
                if normalized(c) == 'unitid'
            ), None
        )

        missing = [
            c for c in (date_field, id_field)
            if c not in h
        ]

        if missing:
            stats.setdefault(
                'missing_required_columns', []
            ).append({
                'file': str(p.relative_to(ROOT)),
                'columns': missing
            })

        match = re.search(
            r'2025-(0[1-9]|1[0-2])\.csv$',
            p.name
        )

        if match:
            stats['months_file'].append(
                '2025-' + match.group(1)
            )

        n = 0

        for r in csv_iter(p):
            n += 1
            stats['rows'] += 1

            period = year_month(
                r.get(date_field)
            )

            if period:
                stats['date_parsed'] += 1
                month_counts[period] += 1

            if period and period.startswith('2025-'):
                stats['rows_2025'] += 1

            inc = (r.get(id_field) or '').strip()

            if inc:
                stats['rows_with_incident_id'] += 1
                ids.add(inc)

            if valid_position(r, lat, lon):
                stats['rows_with_valid_latlon'] += 1

            if station and (r.get(station) or '').strip():
                stats['rows_with_station_name'] += 1

            if unit and (r.get(unit) or '').strip():
                stats['rows_with_unit_id'] += 1

            if city == 'san_francisco':
                if (
                    (r.get('dispatch_dttm') or '').strip()
                    and
                    (r.get('on_scene_dttm') or '').strip()
                ):
                    stats[
                        'rows_with_dispatch_and_arrival'
                    ] += 1

        manifest.append(
            source_entry(
                city,
                'incident_or_dispatch',
                p, n, date_field, id_field
            )
        )

    expected = [
        f'2025-{i:02d}'
        for i in range(1, 13)
    ]

    stats['unique_incident_ids'] = len(ids)
    stats['months_file'] = sorted(
        set(stats['months_file'])
    )
    stats['months_observed'] = sorted(
        k for k in month_counts
        if k.startswith('2025-')
    )
    stats['monthly_2025_counts'] = {
        k: month_counts[k]
        for k in stats['months_observed']
    }

    stats['all_12_month_files'] = (
        stats['months_file'] == expected
    )
    stats['all_12_months_observed'] = (
        stats['months_observed'] == expected
    )

    return stats, manifest


def inspect_berlin():
    daily = ROOT / (
        'data/raw/berlin/'
        'BFw_mission_data_daily.csv'
    )
    monthly = ROOT / (
        'data/raw/berlin/'
        'BFw_mission_data_monthly.csv'
    )

    info = {
        'daily_file_present': daily.is_file(),
        'monthly_file_present': monthly.is_file(),
        'daily_days_2025': 0,
        'daily_duplicate_dates_2025': 0,
        'daily_vs_monthly_mismatch': [],
    }

    files = []
    daily_totals = defaultdict(Counter)
    dates = set()
    monthly_totals = {}

    for p, typ, date_field in (
        (
            daily, 'daily_aggregate',
            'mission_created_date'
        ),
        (
            monthly, 'monthly_aggregate',
            'mission_created_month'
        ),
    ):
        if not p.is_file():
            continue

        info[typ + '_headers'] = headers(p)
        n = 0

        for r in csv_iter(p):
            n += 1

            period = year_month(
                r.get(date_field)
            )

            if not period or not period.startswith('2025-'):
                continue

            if typ == 'daily_aggregate':
                info['daily_days_2025'] += 1

                date = (
                    r.get(date_field) or ''
                ).strip()

                if date in dates:
                    info[
                        'daily_duplicate_dates_2025'
                    ] += 1

                dates.add(date)

            try:
                counts = {
                    k: int(r[k])
                    for k in COUNT_KEYS
                }

                if any(v < 0 for v in counts.values()):
                    raise ValueError('Negative count')

            except (ValueError, KeyError, TypeError):
                info.setdefault(
                    'invalid_2025_count_rows', []
                ).append({
                    'file': str(p.relative_to(ROOT)),
                    'period': period,
                })
                continue

            if typ == 'daily_aggregate':
                daily_totals[period].update(counts)

            else:
                if period in monthly_totals:
                    info.setdefault(
                        'duplicate_months', []
                    ).append(period)

                monthly_totals[period] = counts

        files.append(
            source_entry(
                'berlin', typ, p,
                n, date_field, ''
            )
        )

    expected = [
        f'2025-{i:02d}'
        for i in range(1, 13)
    ]

    for month in sorted(
        set(daily_totals) | set(monthly_totals)
    ):
        for field in COUNT_KEYS:
            a = daily_totals.get(
                month, {}
            ).get(field)

            b = monthly_totals.get(
                month, {}
            ).get(field)

            if (
                a is None
                or b is None
                or int(a) != int(b)
            ):
                info[
                    'daily_vs_monthly_mismatch'
                ].append({
                    'month': month,
                    'metric': field,
                    'daily': a,
                    'monthly': b,
                })

    info['daily_dates_2025'] = len(dates)
    info['daily_months_2025'] = sorted(
        daily_totals
    )

    info['daily_2025_dates_complete'] = (
        len(dates) == 365
        and info['daily_duplicate_dates_2025'] == 0
    )

    info['monthly_2025_months_complete'] = (
        sorted(monthly_totals) == expected
    )

    info['daily_monthly_2025_consistent'] = (
        info['daily_2025_dates_complete']
        and info['monthly_2025_months_complete']
        and not info['daily_vs_monthly_mismatch']
    )

    return info, files


def inspect_london():
    p = T / (
        'london_2025_fire_station_'
        'incident_pairs_dated.csv'
    )

    info = {
        'file_present': p.is_file(),
        'rows': 0,
        'train_pairs': 0,
        'holdout_pairs': 0,
        'distinct_stations': 0,
        'distinct_incidents': 0,
        'travel_time_populated_rows': 0,
    }

    files = []

    if not p.is_file():
        return info, files

    h = headers(p)
    info['headers'] = h

    stations = set()
    incidents = set()
    splits = Counter()

    travel = next(
        (
            x for x in (
                'observed_median_travel_s',
                'observed_travel_s',
                'observed_min_travel_s'
            )
            if x in h
        ), None
    )

    for r in csv_iter(p):
        info['rows'] += 1

        station = (
            r.get('station_name') or ''
        ).strip()

        incident = (
            r.get('incident_number') or ''
        ).strip()

        split = (
            r.get('split') or ''
        ).strip()

        if station:
            stations.add(station)

        if incident:
            incidents.add(incident)

        splits[split] += 1

        if travel and (
            r.get(travel) or ''
        ).strip():
            info[
                'travel_time_populated_rows'
            ] += 1

    info['distinct_stations'] = len(stations)
    info['distinct_incidents'] = len(incidents)
    info['splits'] = dict(splits)

    info['train_pairs'] = sum(
        v for k, v in splits.items()
        if 'train' in k.lower()
    )

    info['holdout_pairs'] = sum(
        v for k, v in splits.items()
        if (
            'holdout' in k.lower()
            or 'test' in k.lower()
        )
    )

    files.append(
        source_entry(
            'london',
            'linked_station_incident_pairs',
            p,
            info['rows'],
            'date',
            'incident_number'
        )
    )

    for name in (
        'stage15e_dispatch_charging_coupled_audit.json',
        'stage15i_incident_dependence_audit.json',
        'stage16b_topology_mechanism_audit.json'
    ):
        path = T / name

        if path.is_file():
            try:
                audit = json.loads(
                    path.read_text(encoding='utf-8')
                )

                info[name] = {
                    'status': audit.get('status'),
                    'sha256': sha(path)
                }

            except (ValueError, OSError):
                info[name] = {
                    'status': 'AUDIT_READ_ERROR'
                }

    return info, files


def inspect_charger_snap(city):
    p = T / (
        city + '_charging_road_snap.csv'
    )

    info = {
        'file_present': p.is_file(),
        'rows': 0,
        'road_snap_populated': 0,
        'unique_site_ids': 0,
    }

    if not p.is_file():
        return info

    info['headers'] = headers(p)
    sites = set()

    for r in csv_iter(p):
        info['rows'] += 1

        site = (
            r.get('nearest_osm_node_id')
            or r.get('charger_road_node_osm_id')
            or ''
        ).strip()

        if site:
            info['road_snap_populated'] += 1
            sites.add(site)

    info['unique_site_ids'] = len(sites)
    info['sha256'] = sha(p)

    return info


def inspect_road_graph(city):
    p = ROOT / (
        'data/processed/roads/'
        + city + '/'
        + city + '_roads.sqlite3'
    )

    info = {
        'file_present': p.is_file(),
        'sqlite_responds': False,
    }

    if not p.is_file():
        return info

    info['bytes'] = p.stat().st_size

    try:
        db = sqlite3.connect(
            'file:' + str(p) + '?mode=ro',
            uri=True,
            timeout=10
        )

        try:
            db.execute('PRAGMA query_only=ON')

            info['tables'] = [
                row[0]
                for row in db.execute(
                    'SELECT name FROM sqlite_master '
                    'WHERE type IN ("table","view") '
                    'ORDER BY name'
                ).fetchall()
            ][:30]

            info['sqlite_responds'] = True

        finally:
            db.close()

    except (sqlite3.Error, OSError) as exc:
        info['error'] = str(exc)

    return info


def write_csv(path, records):
    if not records:
        raise ValueError('Empty output')

    temp = path.with_name(
        path.name + '.part'
    )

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


def main():
    inv = json.loads(
        INVENTORY.read_text(encoding='utf-8')
    )

    if (
        inv.get('stage') != '0.17A'
        or inv.get('scan_truncated')
    ):
        raise ValueError(
            'Stage17A inventory incomplete'
        )

    roots = inv.get('search_roots', {})

    if (
        set(roots) != {'current'}
        or Path(
            roots['current']['path']
        ).resolve() != ROOT
    ):
        raise ValueError(
            'Unexpected project root. '
            'Only the current FromNCharge project is allowed.'
        )

    report = {
        'stage': '0.17B',
        'status':
            'FOUR_CITY_READINESS_AUDITED_NOT_ALL_MODELS_VALIDATED',
        'generated_utc':
            datetime.now(timezone.utc).isoformat(),
        'project_root': str(ROOT),
        'source_inventory_sha256': sha(INVENTORY),
        'cities': {},
        'limitations': [
            'Source presence is not full mission validation.',
            'Unit IDs alone do not prove station origins.',
            'Incident coordinates alone do not prove travel times.',
            'Daily aggregates are not incident trajectories.',
            'No real electric emergency vehicle outcomes observed.',
            'Infrastructure snapshots may differ in year from incidents.',
            'No new data downloaded or fabricated.',
        ],
    }

    manifest = []

    for city, config in SOURCES.items():
        print(
            '[LIVE] Profiling', city,
            '2025 event files',
            flush=True
        )

        data, entries = inspect_calls(
            city, *config
        )

        report['cities'][city] = {
            'incidents': data
        }

        manifest.extend(entries)

    print(
        '[LIVE] Profiling Berlin daily/monthly records',
        flush=True
    )

    data, entries = inspect_berlin()

    report['cities']['berlin'] = {
        'aggregates': data
    }

    manifest.extend(entries)

    print(
        '[LIVE] Profiling London linked missions',
        flush=True
    )

    data, entries = inspect_london()

    report['cities']['london'] = {
        'linked_pairs': data
    }

    manifest.extend(entries)

    matrix = []

    for city in (
        'san_francisco',
        'seattle',
        'berlin',
        'london'
    ):
        section = report['cities'][city]

        section['charger_snap'] = (
            inspect_charger_snap(city)
        )

        section['road_graph'] = (
            inspect_road_graph(city)
        )

        inventory_files = inv.get(
            'cities', {}
        ).get(city, {}).get('files', [])

        section['related_files_in_17a'] = (
            len(inventory_files)
        )

        section['station_named_artifacts'] = [
            x['path']
            for x in inventory_files
            if any(
                term in x.get('path', '').lower()
                for term in (
                    'station',
                    'firehouse',
                    'unit_base',
                    'facility'
                )
            )
        ][:20]

        section['hazard_named_artifacts'] = [
            x['path']
            for x in inventory_files
            if (
                'hazard' in x.get('path', '').lower()
                or 'psps' in x.get('path', '').lower()
            )
        ][:12]

        if city == 'london':
            x = section['linked_pairs']

            ready = (
                x['rows'] == 16480
                and x['holdout_pairs'] == 3096
                and x['distinct_stations'] == 101
                and x['travel_time_populated_rows']
                == x['rows']
            )

            status = (
                'LINKED_MISSION_MODEL_READY'
                if ready
                else 'LINKED_PAIRS_NEED_REVIEW'
            )

            observed = x['rows']
            unique = x['distinct_incidents']
            months = '2025 linked cohort'
            spatial = 'snapped routes'
            time_rows = x[
                'travel_time_populated_rows'
            ]

            next_action = (
                'Reuse validated London simulations; '
                'verify date splits'
            )

        elif city == 'berlin':
            x = section['aggregates']

            status = (
                'DAILY_AGGREGATE_ONLY'
                if x['daily_2025_dates_complete']
                else 'DAILY_AGGREGATES_NEED_REVIEW'
            )

            observed = x['daily_days_2025']
            unique = 'not available'
            months = len(
                x['daily_months_2025']
            )

            spatial = 0
            time_rows = 0

            next_action = (
                'Use demand aggregates; seek verified '
                'geocoded incidents before mission modelling'
            )

        else:
            x = section['incidents']

            status = (
                'INCIDENT_DATA_GEOCODED'
                if x['rows_with_valid_latlon'] > 0
                else 'INCIDENT_DATA_LOCATION_CHECK'
            )

            observed = x['rows_2025']
            unique = x['unique_incident_ids']
            months = len(
                x['months_observed']
            )

            spatial = x[
                'rows_with_valid_latlon'
            ]

            time_rows = x[
                'rows_with_dispatch_and_arrival'
            ]

            if city == 'san_francisco':
                next_action = (
                    'Validate unit-to-station mapping '
                    'and dispatch-to-scene times'
                )

            else:
                next_action = (
                    'Find station origins and observed '
                    'travel times; otherwise use demand model'
                )

        section['readiness_assessment'] = status

        matrix.append({
            'city': city,
            'analysis_readiness': status,
            'observed_2025_rows_or_days': observed,
            'distinct_incident_ids': unique,
            'months_2025': months,
            'valid_latlon_rows': spatial,
            'dispatch_arrival_fields_present_rows':
                time_rows,
            'road_graph_file_exists': int(
                section['road_graph']['file_present']
            ),
            'road_graph_sqlite_open': int(
                section['road_graph']['sqlite_responds']
            ),
            'charger_snap_rows':
                section['charger_snap']['rows'],
            'station_linkage_proven': int(
                city == 'london'
                and status == 'LINKED_MISSION_MODEL_READY'
            ),
            'next_action': next_action,
        })

        print(
            '[LIVE]', city,
            '| status:', status,
            '| rows/days:', observed,
            '| graph:', section[
                'road_graph'
            ]['sqlite_responds'],
            flush=True
        )

    write_csv(MONTHLY, manifest)
    write_csv(CITY_TABLE, matrix)

    report['source_file_count'] = len(manifest)

    report['monthly_file_manifest'] = str(
        MONTHLY.relative_to(ROOT)
    )

    report['monthly_file_manifest_sha256'] = (
        sha(MONTHLY)
    )

    report['capability_matrix'] = str(
        CITY_TABLE.relative_to(ROOT)
    )

    report['capability_matrix_sha256'] = (
        sha(CITY_TABLE)
    )

    report['source_files_modified'] = False
    report['previous_results_modified'] = False
    report['manuscript_modified'] = False

    temp = AUDIT.with_name(
        AUDIT.name + '.part'
    )

    temp.write_text(
        json.dumps(
            report, ensure_ascii=False, indent=2
        ) + '\n',
        encoding='utf-8'
    )

    temp.replace(AUDIT)

    print()
    print('========== FROMNCHARGE 0.17B REPORT ==========')
    print('STATUS:', report['status'])
    print('ONLY_PROJECT_ROOT:', ROOT)
    print('SOURCE_FILE_COUNT:', len(manifest))

    for row in matrix:
        city = row['city']
        section = report['cities'][city]

        print()
        print('CITY:', city.upper())
        print(
            'READINESS:',
            row['analysis_readiness']
        )
        print(
            '2025_ROWS_OR_DAYS:',
            row['observed_2025_rows_or_days']
        )
        print(
            'UNIQUE_INCIDENTS:',
            row['distinct_incident_ids']
        )
        print(
            '2025_MONTHS:',
            row['months_2025']
        )
        print(
            'VALID_COORDINATE_ROWS:',
            row['valid_latlon_rows']
        )
        print(
            'DISPATCH_ARRIVAL_ROWS:',
            row[
                'dispatch_arrival_fields_present_rows'
            ]
        )
        print(
            'ROAD_GRAPH_SQLITE:',
            row['road_graph_sqlite_open']
        )
        print(
            'CHARGER_SNAP_ROWS:',
            row['charger_snap_rows']
        )
        print(
            'STATION_LINKAGE_PROVEN:',
            row['station_linkage_proven']
        )
        print('NEXT_ACTION:', row['next_action'])

        if 'incidents' in section:
            x = section['incidents']

            print(
                'ALL_12_FILES:',
                x['all_12_month_files']
            )
            print(
                'ALL_12_OBSERVED_MONTHS:',
                x['all_12_months_observed']
            )
            print(
                'DATE_PARSED:',
                x['date_parsed'],
                '/', x['rows']
            )
            print(
                'SCHEMA_DRIFT:',
                x['schema_drift']
            )
            print('HEADERS:', x['headers'])

        if 'aggregates' in section:
            x = section['aggregates']

            print(
                'DAILY_DATES_COMPLETE:',
                x['daily_2025_dates_complete']
            )
            print(
                'DAILY_MONTHLY_SUMS_MATCH:',
                x['daily_monthly_2025_consistent']
            )
            print(
                'MONTHLY_MISMATCH_COUNT:',
                len(
                    x['daily_vs_monthly_mismatch']
                )
            )
            print(
                'MISMATCH_EXAMPLES:',
                x['daily_vs_monthly_mismatch'][:4]
            )

        if 'linked_pairs' in section:
            print(
                'LONDON_SPLITS:',
                section['linked_pairs'].get('splits')
            )

        print(
            'STATION_RELATED_ARTIFACTS:',
            section['station_named_artifacts'][:8]
        )

    print()
    print(
        'SOURCE_MANIFEST:',
        MONTHLY.relative_to(ROOT)
    )
    print(
        'SOURCE_MANIFEST_SHA256:',
        report['monthly_file_manifest_sha256']
    )
    print(
        'CAPABILITY_MATRIX:',
        CITY_TABLE.relative_to(ROOT)
    )
    print(
        'CAPABILITY_SHA256:',
        report['capability_matrix_sha256']
    )
    print('AUDIT_JSON:', AUDIT.relative_to(ROOT))
    print('AUDIT_SHA256:', sha(AUDIT))
    print('INPUTS_MODIFIED: NO')
    print('PREVIOUS_RESULTS_MODIFIED: NO')
    print('PRISM_MODIFIED: NO')
    print('========== REPORT END ==========')


if __name__ == '__main__':
    main()
