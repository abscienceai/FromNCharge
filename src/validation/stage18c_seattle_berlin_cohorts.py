#!/usr/bin/env python3
"""FromNCharge 0.18C:
Seattle candidate cohort and Berlin aggregate reconciliation.

Read-only source access.
No inferred historical vehicle origins.
No synthetic mission records or energy simulations.
"""

import calendar
import csv
import hashlib
import io
import json
import os
import sqlite3
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
TAB = ROOT / 'results/tables'

PREV = TAB / 'stage18b_seattle_berlin_semantic_gate.json'

SOUT = TAB / 'stage18c_seattle_2025_candidate_incidents.csv'
BOUT = TAB / 'stage18c_berlin_daily_monthly_reconciliation.csv'
AUDIT = TAB / 'stage18c_seattle_berlin_cohort_audit.json'

COUNTS = [
    'mission_count_all',
    'mission_count_ems',
    'mission_count_ems_critical',
    'mission_count_ems_critical_cpr',
    'mission_count_fire',
    'mission_count_technical_rescue',
    'mission_count_rd1',
    'mission_count_rd2',
    'mission_count_rd3',
    'mission_count_rd4',
    'mission_count_rd5'
]

REPORT_FIELDS = [
    'mission_count_all',
    'mission_count_ems',
    'mission_count_ems_critical',
    'mission_count_fire',
    'mission_count_technical_rescue'
]


def sha(p):
    h = hashlib.sha256()

    with p.open('rb') as f:
        for chunk in iter(
            lambda: f.read(1 << 20), b''
        ):
            h.update(chunk)

    return h.hexdigest()


def checked_file(rel, expected_hash):
    p = ROOT / rel

    if not p.is_file() or sha(p) != expected_hash:
        raise RuntimeError(
            'Source SHA256 mismatch: ' + rel
        )

    return p


def read_rows(p):
    with p.open(
        encoding='utf-8-sig',
        newline=''
    ) as f:
        return list(csv.DictReader(f))


def csv_bytes(rows, fields):
    f = io.StringIO(newline='')

    writer = csv.DictWriter(
        f,
        fieldnames=fields,
        lineterminator='\n'
    )

    writer.writeheader()
    writer.writerows(rows)

    return f.getvalue().encode('utf-8')


def save(p, content):
    if p.is_file():
        if p.read_bytes() != content:
            raise RuntimeError(
                'Refusing to overwrite different result: '
                + str(p)
            )

        return 'IDENTICAL_REUSED'

    tmp = p.with_name(p.name + '.tmp')

    tmp.write_bytes(content)
    tmp.replace(p)

    return 'CREATED'


def timestamp(s):
    s = s.strip()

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

    raise ValueError(
        'Cannot parse Seattle datetime: ' + s[:50]
    )


def candidate_type(s):
    """
    Exploratory categories only.
    These do not establish actual responding vehicle types.
    """

    t = ' '.join(s.casefold().split())

    if 'rescue' in t:
        return 'TECHNICAL_RESCUE_CALL_CANDIDATE'

    if (
        'motor vehicle incident' in t
        or t.startswith('mvi')
    ):
        return 'ROAD_TRAFFIC_CALL_REVIEW'

    if any(x in t for x in (
        'aid response',
        'medic response',
        'nurseline',
        'low acuity',
        'cpr',
        'medical'
    )):
        return 'MEDICAL_CALL_CANDIDATE'

    if 'alarm' in t:
        return 'FIRE_ALARM_CALL_CANDIDATE'

    if any(x in t for x in (
        'fire',
        'smoke',
        'burn'
    )):
        return 'FIRE_RELATED_CALL_CANDIDATE'

    return 'OTHER_UNMAPPED_CALL'


def location_status(row):
    try:
        lat = float(row['latitude'])
        lon = float(row['longitude'])

        if not (
            -90 <= lat <= 90
            and -180 <= lon <= 180
        ):
            return 'MISSING_OR_INVALID'

        if (
            47.3 <= lat <= 47.9
            and -122.65 <= lon <= -122.0
        ):
            return 'BROAD_SEATTLE_ENVELOPE'

        return 'OUTSIDE_DIAGNOSTIC_ENVELOPE'

    except (ValueError, TypeError):
        return 'MISSING_OR_INVALID'


def seattle(prev):
    print(
        '\n========== SEATTLE 2025 COHORT ==========',
        flush=True
    )

    output = []
    ids = set()

    monthly_counts = []

    type_counts = Counter()
    categories = Counter()
    geo = Counter()
    splits = Counter()

    for month_record in prev['months']:
        p = checked_file(
            month_record['file'],
            month_record['sha256']
        )

        month = month_record['month']
        rows_this_month = 0

        with p.open(
            encoding='utf-8-sig',
            newline=''
        ) as f:

            reader = csv.DictReader(f)

            required = {
                'incident_number',
                'datetime',
                'type',
                'latitude',
                'longitude'
            }

            if not required.issubset(
                reader.fieldnames or []
            ):
                raise RuntimeError(
                    'Seattle columns missing: ' + month
                )

            for r in reader:
                rows_this_month += 1

                ident = (
                    r.get('incident_number') or ''
                ).strip()

                if not ident or ident in ids:
                    raise RuntimeError(
                        'Missing/duplicate Seattle ID: ' + ident
                    )

                ids.add(ident)

                dt = timestamp(r['datetime'])

                if dt.strftime('%Y-%m') != month:
                    raise RuntimeError(
                        'Seattle date-month mismatch: ' + ident
                    )

                cl = candidate_type(
                    r.get('type') or ''
                )

                loc = location_status(r)

                split = (
                    'train'
                    if month <= '2025-09'
                    else 'holdout'
                )

                source_type = (
                    r.get('type') or ''
                ).strip()

                type_counts[source_type] += 1
                categories[cl] += 1
                geo[loc] += 1
                splits[split] += 1

                output.append({
                    'incident_number': ident,
                    'source_month': month,
                    'source_datetime': r['datetime'],
                    'source_type': source_type,
                    'exploratory_call_category': cl,
                    'latitude': r.get('latitude') or '',
                    'longitude': r.get('longitude') or '',
                    'coordinate_diagnostic': loc,
                    'temporal_split': split,
                    'historical_departure_station_verified': 'NO',
                    'emergency_vehicle_electric_verified': 'NO'
                })

        if rows_this_month != int(
            month_record['counts']['rows']
        ):
            raise RuntimeError(
                'Seattle monthly row count changed: ' + month
            )

        monthly_counts.append(
            (month, rows_this_month)
        )

        print(
            'MONTH:', month,
            'ROWS:', rows_this_month,
            flush=True
        )

    if (
        len(output) != prev['source_rows']
        or len(ids) != prev['distinct_nonempty_incident_ids']
    ):
        raise RuntimeError(
            'Seattle 18B cohort mismatch'
        )

    if geo != Counter(
        prev['coordinate_diagnostics']
    ):
        raise RuntimeError(
            'Seattle coordinate diagnostics mismatch'
        )

    print(
        'TRAIN_ROWS:', splits['train'],
        'HOLDOUT_ROWS:', splits['holdout']
    )

    print(
        'CALL_CANDIDATE_COUNTS:',
        dict(categories)
    )

    print(
        'COORDINATE_DIAGNOSTICS:',
        dict(geo)
    )

    print(
        'TYPE_CLASSIFICATION_IS_PROVISIONAL: YES'
    )

    return (
        output,
        dict(categories),
        dict(geo),
        dict(splits),
        monthly_counts,
        type_counts.most_common(20)
    )


def count_value(raw, label):
    text = (raw or '').strip()

    if not text:
        return None

    try:
        value = Decimal(text)
    except InvalidOperation:
        raise ValueError(
            'Invalid count ' + label + ': ' + text[:30]
        )

    if (
        not value.is_finite()
        or value != value.to_integral_value()
        or value < 0
    ):
        raise ValueError(
            'Negative/fractional count ' + label
        )

    return int(value)


def berlin(prev):
    print(
        '\n========== BERLIN DAILY/MONTHLY RECONCILIATION ==========',
        flush=True
    )

    sources = {
        Path(s['path']).name: s
        for s in prev['mission_sources']
    }

    dmeta = sources['BFw_mission_data_daily.csv']
    mmeta = sources['BFw_mission_data_monthly.csv']

    daily = read_rows(
        checked_file(
            dmeta['path'],
            dmeta['sha256']
        )
    )

    monthly = read_rows(
        checked_file(
            mmeta['path'],
            mmeta['sha256']
        )
    )

    if (
        len(daily) != dmeta['physical_csv_rows'] - 1
        or len(monthly) != mmeta['physical_csv_rows'] - 1
    ):
        raise RuntimeError(
            'Berlin source row count differs from 18B'
        )

    if not daily or not monthly:
        raise RuntimeError(
            'Berlin aggregate sources empty'
        )

    if any(
        column not in daily[0]
        or column not in monthly[0]
        for column in COUNTS
    ):
        raise RuntimeError(
            'Berlin daily/monthly count schemas differ'
        )

    by_month = defaultdict(list)
    seen_days = set()
    missing_counts = Counter()

    for row in daily:
        day = date.fromisoformat(
            row['mission_created_date'].strip()
        )

        if day in seen_days:
            raise RuntimeError(
                'Duplicate Berlin day: ' + str(day)
            )

        seen_days.add(day)
        month = day.strftime('%Y-%m')

        by_month[month].append(row)

        for field in COUNTS:
            if count_value(
                row[field], field
            ) is None:
                missing_counts[field] += 1

    monthly_by_month = {}

    for row in monthly:
        month = row['mission_created_month'].strip()

        if (
            len(month) != 7
            or date.fromisoformat(
                month + '-01'
            ).strftime('%Y-%m') != month
        ):
            raise RuntimeError(
                'Invalid Berlin month: ' + month
            )

        if month in monthly_by_month:
            raise RuntimeError(
                'Duplicate Berlin month: ' + month
            )

        monthly_by_month[month] = row

    comparison = []
    status_counts = Counter()
    year_days = Counter()
    year_missions = Counter()
    mismatches = []

    all_months = sorted(
        set(by_month) | set(monthly_by_month)
    )

    for month in all_months:
        year, month_number = map(
            int, month.split('-')
        )

        expected_days = calendar.monthrange(
            year, month_number
        )[1]

        daily_rows = by_month.get(
            month, []
        )

        monthly_row = monthly_by_month.get(
            month
        )

        actual_days = len(daily_rows)

        year_days[str(year)] += actual_days

        for row in daily_rows:
            n = count_value(
                row['mission_count_all'],
                'daily mission_count_all'
            )

            if n is not None:
                year_missions[str(year)] += n

        item = {
            'month': month,
            'unique_daily_dates': actual_days,
            'expected_calendar_dates': expected_days,
            'daily_calendar_coverage_complete': (
                'YES'
                if actual_days == expected_days
                else 'NO'
            ),
            'official_monthly_row_available': (
                'YES' if monthly_row else 'NO'
            )
        }

        mismatch_fields = []

        for field in COUNTS:
            values = [
                count_value(r[field], field)
                for r in daily_rows
            ]

            complete = (
                bool(values)
                and all(v is not None for v in values)
            )

            daily_sum = sum(
                v for v in values
                if v is not None
            )

            monthly_value = (
                count_value(
                    monthly_row[field],
                    field
                )
                if monthly_row
                else None
            )

            if field in REPORT_FIELDS:
                item['sum_daily_' + field] = (
                    daily_sum if complete else ''
                )

                item['monthly_' + field] = (
                    monthly_value
                    if monthly_value is not None
                    else ''
                )

                item['difference_' + field] = (
                    daily_sum - monthly_value
                    if (
                        complete
                        and monthly_value is not None
                    )
                    else ''
                )

            if monthly_row:
                if (
                    not complete
                    or monthly_value is None
                ):
                    mismatch_fields.append(
                        field + '_NOT_COMPARABLE'
                    )

                elif daily_sum != monthly_value:
                    mismatch_fields.append(
                        field
                    )

        if not monthly_row:
            status = 'NO_MONTHLY_RECORD'

        elif actual_days != expected_days:
            status = 'PARTIAL_DAILY_COVERAGE'

        elif mismatch_fields:
            status = 'FULL_MONTH_COUNTS_MISMATCH'

        else:
            status = 'FULL_MONTH_COUNTS_MATCH'

        item['reconciliation_status'] = status
        item['different_fields'] = ';'.join(
            mismatch_fields
        )

        comparison.append(item)
        status_counts[status] += 1

        if (
            mismatch_fields
            and actual_days == expected_days
        ):
            mismatches.append(
                (month, mismatch_fields)
            )

    print(
        'DAILY_DATA_ROWS:', len(daily),
        'MONTHLY_DATA_ROWS:', len(monthly)
    )

    print(
        'DAILY_DATE_MIN:', min(seen_days),
        'DAILY_DATE_MAX:', max(seen_days)
    )

    print(
        'YEAR_DAY_COVERAGE:',
        dict(sorted(year_days.items()))
    )

    print(
        'YEAR_TOTAL_REPORTED_MISSIONS_FROM_DAILY:',
        dict(sorted(year_missions.items()))
    )

    print(
        'RECONCILIATION_STATUS_COUNTS:',
        dict(status_counts)
    )

    print(
        'COUNT_FIELD_MISSING_VALUES:',
        dict(missing_counts)
    )

    print(
        'FIRST_FULL_MONTH_MISMATCHES:',
        mismatches[:8]
    )

    print(
        'BERLIN_INDIVIDUAL_MISSION_ROUTES_PRESENT_IN_SOURCES: NO'
    )

    return comparison, {
        'daily_data_rows': len(daily),
        'monthly_data_rows': len(monthly),
        'min_day': str(min(seen_days)),
        'max_day': str(max(seen_days)),
        'year_day_coverage': dict(year_days),
        'year_missions_daily': dict(year_missions),
        'reconciliation_status_counts': dict(status_counts),
        'missing_count_fields': dict(missing_counts),
        'first_full_month_mismatches': mismatches[:8],
        'source_resolution': (
            'daily_and_monthly_citywide_aggregates_not_event_records'
        )
    }


def graph_metadata(city):
    p = ROOT / (
        f'data/processed/roads/{city}/'
        f'{city}_roads.sqlite3'
    )

    if not p.is_file():
        raise RuntimeError(
            'Missing road SQLite: ' + city
        )

    conn = sqlite3.connect(
        p.as_uri() + '?mode=ro',
        uri=True,
        timeout=10
    )

    try:
        conn.execute(
            'PRAGMA query_only=ON'
        )

        metadata = {}

        for table in (
            'road_nodes',
            'road_edges',
            'node_rtree'
        ):
            columns = [
                x[1]
                for x in conn.execute(
                    f'PRAGMA table_info("{table}")'
                )
            ]

            if not columns:
                raise RuntimeError(
                    'Missing graph table: '
                    + city + '/' + table
                )

            first = conn.execute(
                f'SELECT * FROM "{table}" LIMIT 1'
            ).fetchone()

            metadata[table] = {
                'columns': columns,
                'first_row': (
                    list(first) if first else None
                )
            }

        return metadata

    finally:
        conn.close()


def seattle_station_candidates():
    found = []

    for start in (
        ROOT / 'data',
        ROOT / 'results/tables'
    ):
        for directory, dirs, filenames in os.walk(start):

            dirs[:] = [
                d for d in dirs
                if d not in (
                    '.git',
                    '__pycache__',
                    '.venv'
                )
            ]

            for filename in filenames:
                rel = str(
                    (
                        Path(directory) / filename
                    ).relative_to(ROOT)
                )

                low = rel.casefold()

                if (
                    'seattle' in low
                    and any(
                        x in low
                        for x in (
                            'station',
                            'firehouse',
                            'fire_station'
                        )
                    )
                ):
                    found.append(rel)

    return sorted(set(found))


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18C ==========',
        flush=True
    )

    if not PREV.is_file():
        raise RuntimeError(
            'Stage 0.18B audit not found'
        )

    prev = json.loads(
        PREV.read_text(encoding='utf-8')
    )

    if prev.get('status') != (
        'SEATTLE_BERLIN_SEMANTIC_GATE_COMPLETED'
    ):
        raise RuntimeError(
            'Stage 0.18B audit status mismatch'
        )

    source_digest = sha(PREV)

    (
        seattle_rows,
        categories,
        geo,
        splits,
        monthly_counts,
        top_types
    ) = seattle(
        prev['seattle']
    )

    berlin_rows, berlin_stats = berlin(
        prev['berlin']
    )

    print(
        '\n========== GRAPH AND ORIGIN GATE ==========',
        flush=True
    )

    graphs = {
        city: graph_metadata(city)
        for city in ('seattle', 'berlin')
    }

    for city, metadata in graphs.items():
        print(
            'GRAPH:', city.upper(),
            flush=True
        )

        for table in (
            'road_nodes',
            'road_edges',
            'node_rtree'
        ):
            print(
                'TABLE:', table,
                'COLUMNS:',
                metadata[table]['columns'],
                'SAMPLE:',
                metadata[table]['first_row'],
                flush=True
            )

    found = seattle_station_candidates()

    print(
        'SEATTLE_STATION_FILE_CANDIDATES:',
        found[:20]
    )

    print(
        'SEATTLE_VERIFIED_HISTORICAL_DEPARTURE_STATIONS: NO'
    )

    print(
        'GRAPH_SHORTEST_PATH_SIMULATED: NO'
    )

    seattle_file_status = save(
        SOUT,
        csv_bytes(
            seattle_rows,
            list(seattle_rows[0])
        )
    )

    berlin_file_status = save(
        BOUT,
        csv_bytes(
            berlin_rows,
            list(berlin_rows[0])
        )
    )

    audit = {
        'stage': '0.18C',
        'status': (
            'SEATTLE_CANDIDATE_COHORT_BERLIN_AGGREGATES_AUDITED'
        ),
        'upstream_18b_report_sha256': source_digest,
        'seattle_source_rows': len(seattle_rows),
        'seattle_candidate_type_counts': categories,
        'seattle_coordinate_diagnostics': geo,
        'seattle_temporal_split': splits,
        'seattle_holdout_months': (
            '2025-10_to_2025-12'
        ),
        'seattle_month_rows': monthly_counts,
        'seattle_top_types': top_types,
        'seattle_output_csv': str(
            SOUT.relative_to(ROOT)
        ),
        'seattle_output_sha256': sha(SOUT),
        'berlin_aggregate_reconciliation': berlin_stats,
        'berlin_output_csv': str(
            BOUT.relative_to(ROOT)
        ),
        'berlin_output_sha256': sha(BOUT),
        'seattle_station_file_candidates': found,
        'graph_metadata': graphs,
        'science_constraints': {
            'seattle_type_labels_exploratory': True,
            'seattle_coordinate_box_not_official_boundary': True,
            'seattle_dispatch_origin_not_verified': True,
            'berlin_aggregates_not_event_level': True,
            'charging_station_operational_not_verified': True,
            'no_route_or_energy_simulation': True,
            'no_synthetic_events': True
        },
        'raw_data_modified': False,
        'prior_results_modified': False,
        'manuscript_modified': False
    }

    audit_status = save(
        AUDIT,
        (
            json.dumps(
                audit,
                indent=2,
                ensure_ascii=False,
                sort_keys=True
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '\n========== FINAL 0.18C ==========',
        flush=True
    )

    print('STATUS:', audit['status'])
    print('SEATTLE_ROWS:', len(seattle_rows))
    print('SEATTLE_TRAIN:', splits['train'])
    print('SEATTLE_HOLDOUT:', splits['holdout'])

    print(
        'SEATTLE_VALID_REGIONAL_COORDINATES:',
        geo['BROAD_SEATTLE_ENVELOPE']
    )

    print(
        'SEATTLE_STATION_FILE_CANDIDATES:',
        len(found)
    )

    print(
        'BERLIN_DAILY_ROWS:',
        berlin_stats['daily_data_rows']
    )

    print(
        'BERLIN_MONTHLY_ROWS:',
        berlin_stats['monthly_data_rows']
    )

    print(
        'BERLIN_RECONCILIATION:',
        berlin_stats['reconciliation_status_counts']
    )

    print(
        'SEATTLE_CSV_STATUS:',
        seattle_file_status
    )

    print(
        'BERLIN_CSV_STATUS:',
        berlin_file_status
    )

    print('AUDIT_STATUS:', audit_status)
    print('SEATTLE_CSV_SHA256:', sha(SOUT))
    print('BERLIN_CSV_SHA256:', sha(BOUT))
    print('AUDIT_SHA256:', sha(AUDIT))
    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('NEW_SIMULATION_PERFORMED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
