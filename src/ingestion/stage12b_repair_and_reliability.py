#!/usr/bin/env python3
"""FromNCharge Stage 0.12B: repaired permit dates and utility evidence audit."""

import csv
import hashlib
import io
import json
import math
import re
import zipfile
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path('/home/msoylu/alper/FromNCharge')
TABLES = ROOT / 'results/tables'
MANIFEST = TABLES / 'stage12a_outage_road_evidence.json'
OUT = TABLES / 'stage12b_infrastructure_repair.json'


def hash_file(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(
            lambda: stream.read(2 * 1024 * 1024), b''
        ):
            h.update(chunk)
    return h.hexdigest()


def verified_source(manifest, key):
    item = manifest['tasks'][key]
    relative = item.get('file')
    expected = item.get('sha256')

    if not relative or not expected:
        raise ValueError(
            f'Missing prior source proof: {key}'
        )

    path = ROOT / relative

    if (
        not path.is_file()
        or hash_file(path) != expected
    ):
        raise ValueError(
            f'Previous source SHA256 mismatch: {key}'
        )

    return path, item


def parse_day(raw):
    """Interpret confirmed Socrata date formats."""
    value = str(raw or '').strip()

    if not value:
        return None, 'EMPTY'

    patterns = (
        (
            r'^((?:19|20)\d\d)[-/](\d{1,2})'
            r'[-/](\d{1,2})(?=\D|$)',
            'YMD_NUM'
        ),
        (
            r'^(\d{1,2})/(\d{1,2})/'
            r'((?:19|20)\d\d)(?=\D|$)',
            'US_MDY'
        ),
    )

    for pattern, fmt in patterns:
        match = re.match(pattern, value)

        if match:
            parts = tuple(
                map(int, match.groups())
            )

            try:
                if fmt == 'YMD_NUM':
                    return date(*parts), fmt

                month, day, year = parts

                return date(
                    year, month, day
                ), fmt

            except ValueError:
                return None, 'INVALID_CALENDAR_DATE'

    match = re.match(
        r'^((?:19|20)\d\d)\s+'
        r'([A-Za-z]+)\s+'
        r'(\d{1,2})(?=\D|$)',
        value
    )

    if match:
        year, month_name, day = match.groups()

        for month_format in ('%b', '%B'):
            try:
                month = datetime.strptime(
                    month_name, month_format
                ).month

                return date(
                    int(year),
                    month,
                    int(day)
                ), 'Y_MON_D'

            except ValueError:
                pass

        return None, 'INVALID_NAMED_MONTH'

    return None, 'UNSUPPORTED_FORMAT'


def atomic_csv(path, rows, columns):
    temp = Path(str(path) + '.part')

    try:
        with temp.open(
            'w', newline='',
            encoding='utf-8'
        ) as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=columns,
                extrasaction='ignore'
            )

            writer.writeheader()
            writer.writerows(rows)

        temp.replace(path)

    finally:
        temp.unlink(missing_ok=True)


def repair_permits(manifest, key, city):
    path, info = verified_source(
        manifest, key
    )

    with path.open(
        'r',
        encoding='utf-8-sig',
        newline='',
        errors='replace'
    ) as handle:

        reader = csv.DictReader(handle)
        columns = reader.fieldnames or []

        inspection = (
            info.get('inspection') or {}
        )

        start_col = inspection.get(
            'start_column'
        )
        end_col = inspection.get(
            'end_column'
        )

        if (
            not start_col
            or not end_col
            or start_col not in columns
            or end_col not in columns
        ):
            raise ValueError(
                'Exact start/end columns not confirmed'
            )

        counts = Counter()
        formats = Counter()
        bad_examples = []
        overlaps = []

        first = date(2025, 1, 1)
        last = date(2025, 12, 31)

        for row in reader:
            counts['source_rows'] += 1

            start, sfmt = parse_day(
                row.get(start_col)
            )

            end, efmt = parse_day(
                row.get(end_col)
            )

            formats['start_' + sfmt] += 1
            formats['end_' + efmt] += 1

            if start is None or end is None:
                counts[
                    'unparsed_date_pairs'
                ] += 1

                if len(bad_examples) < 6:
                    bad_examples.append({
                        'start': str(
                            row.get(start_col)
                        )[:70],
                        'end': str(
                            row.get(end_col)
                        )[:70],
                    })
                continue

            counts['parsed_date_pairs'] += 1

            if end < start:
                counts[
                    'reversed_date_pairs'
                ] += 1
                continue

            counts[
                'valid_date_intervals'
            ] += 1

            counts[
                f'interval_start_year_{start.year}'
            ] += 1

            if start <= last and end >= first:
                counts['overlap_2025'] += 1

                overlaps.append({
                    **row,
                    'qc_start_date':
                        start.isoformat(),
                    'qc_end_date':
                        end.isoformat(),
                    'qc_2025_overlap': '1',
                    'qc_source_snapshot':
                        '2026-11-08_stage12a',
                })

                kind = str(
                    row.get('type')
                    or row.get('permit_type')
                    or 'UNKNOWN'
                )

                counts[
                    'overlap_type_' + kind[:45]
                ] += 1

            if counts['source_rows'] % 1500 == 0:
                print(
                    f'[LIVE] {city}: '
                    f'{counts["source_rows"]:,} dates',
                    flush=True
                )

    expected = (
        info.get('inspection') or {}
    ).get(
        'counts', {}
    ).get('source_rows')

    if counts['source_rows'] != expected:
        raise ValueError(
            'Source row count differs from 0.12A'
        )

    output = TABLES / (
        f'stage12b_{city}_2025_permit_candidates.csv'
    )

    atomic_csv(
        output,
        overlaps,
        columns + [
            'qc_start_date',
            'qc_end_date',
            'qc_2025_overlap',
            'qc_source_snapshot',
        ]
    )

    return {
        'status': 'SOURCE_DATES_REPAIRED',
        'source_sha256': info['sha256'],
        'start_column': start_col,
        'end_column': end_col,
        'counts': dict(counts),
        'date_formats': dict(formats),
        'unparsed_examples': bad_examples,
        'candidate_csv': str(
            output.relative_to(ROOT)
        ),
        'candidate_sha256':
            hash_file(output),
        'historical_completeness':
            'NOT_ESTABLISHED',
        'disaster_caused_closure':
            'NOT_ESTABLISHED',
        'observed_vehicle_blockage':
            'NOT_ESTABLISHED',
    }


def numeric(value):
    try:
        if (
            value is None
            or str(value).strip()
            in ('', '.', 'NA', 'N/A')
        ):
            return None

        x = float(value)

        return x if math.isfinite(x) else None

    except (TypeError, ValueError):
        return None


def audit_eia(manifest):
    path, info = verified_source(
        manifest, 'eia_2025'
    )

    member = info[
        'inspection'
    ]['workbook_member']

    with zipfile.ZipFile(path) as archive:
        if member not in archive.namelist():
            raise ValueError(
                'EIA reliability workbook missing'
            )

        bookbytes = archive.read(member)

    workbook = load_workbook(
        io.BytesIO(bookbytes),
        data_only=True,
        read_only=True
    )

    try:
        ws = workbook['Reliability_States']

        row3 = next(
            ws.iter_rows(
                min_row=3,
                max_row=3,
                values_only=True
            )
        )

        checks = {
            0: 'Data Year',
            2: 'Utility Name',
            3: 'State',
        }

        if any(
            str(row3[i] or '').strip() != name
            for i, name in checks.items()
        ):
            raise ValueError(
                'EIA utility header differs from expected schema'
            )

        rows = []
        years = Counter()
        targets = []
        city_light_candidates = []

        for row_no, vals in enumerate(
            ws.iter_rows(
                min_row=4,
                values_only=True
            ),
            4
        ):
            if len(vals) < 15:
                continue

            year = str(
                vals[0] or ''
            ).strip()

            if not year:
                continue

            years[year] += 1

            if year != '2025':
                continue

            name = str(
                vals[2] or ''
            ).strip()

            state = str(
                vals[3] or ''
            ).strip()

            if not name:
                continue

            record = {
                'utility_id': str(
                    vals[1] or ''
                ),
                'utility_name': name,
                'state': state,
                'data_year': year,
                'ownership': str(
                    vals[4] or ''
                ),
                'saidi_all_with_major_days_min_per_year':
                    numeric(vals[5]),
                'saifi_all_with_major_days_per_year':
                    numeric(vals[6]),
                'caidi_all_with_major_days_min_per_interruption':
                    numeric(vals[7]),
                'saidi_without_major_days_min_per_year':
                    numeric(vals[8]),
                'saifi_without_major_days_per_year':
                    numeric(vals[9]),
                'reported_customers':
                    numeric(vals[14]),
                'source_sheet_row':
                    row_no,
            }

            lname = name.casefold()

            if state in ('CA', 'WA'):
                rows.append(record)

            if (
                state == 'CA'
                and (
                    'pacific gas' in lname
                    or 'pg&e' in lname
                )
            ):
                targets.append(record)

            elif (
                state == 'WA'
                and any(
                    term in lname
                    for term in (
                        'puget sound energy',
                        'city light',
                        'seattle'
                    )
                )
            ):
                targets.append(record)

            if (
                state == 'WA'
                and (
                    'seattle' in lname
                    or 'city light' in lname
                )
            ):
                city_light_candidates.append(
                    record
                )

    finally:
        workbook.close()

    output = TABLES / (
        'stage12b_eia_2025_ca_wa_utility_reliability.csv'
    )

    if not rows:
        raise ValueError(
            'No 2025 CA/WA utility rows'
        )

    atomic_csv(
        output,
        rows,
        list(rows[0])
    )

    return {
        'status': 'UTILITY_YEAR_ROWS_EXTRACTED',
        'source_sha256': info['sha256'],
        'workbook_member': member,
        'workbook_member_sha256':
            hashlib.sha256(bookbytes).hexdigest(),
        'sheet': 'Reliability_States',
        'year_counts': dict(years),
        'ca_wa_rows': len(rows),
        'target_utilities': targets,
        'seattle_or_city_light_candidates':
            city_light_candidates[:15],
        'csv': str(
            output.relative_to(ROOT)
        ),
        'csv_sha256': hash_file(output),
        'geocoded_outage_timestamps_available':
            False,
        'utility_service_territory_equals_city':
            False,
    }


def audit_cpuc(manifest):
    path, info = verified_source(
        manifest, 'cpuc_pge_psps_2025'
    )

    workbook = load_workbook(
        path,
        read_only=True,
        data_only=True
    )

    try:
        if 'Response' not in workbook.sheetnames:
            raise ValueError(
                'CPUC Response tab not found'
            )

        ws = workbook['Response']

        all_rows = []
        samples = []
        hints = []
        first_col_counts = Counter()
        nonempty = 0

        for row_no, values in enumerate(
            ws.iter_rows(
                values_only=True
            ),
            1
        ):
            cleaned = [
                str(v).strip()[:160]
                if v is not None else ''
                for v in list(values[:35])
            ]

            cleaned += (
                [''] * (35 - len(cleaned))
            )

            if not any(cleaned):
                continue

            nonempty += 1

            first = cleaned[0]

            if first:
                first_col_counts[
                    first[:60]
                ] += 1

            record = {'xlsx_row': row_no}

            for k in range(1, 36):
                record[
                    f'col_{k:02d}'
                ] = cleaned[k - 1]

            all_rows.append(record)

            brief = [
                f'{i+1}:{v[:85]}'
                for i, v in enumerate(cleaned)
                if v
            ]

            if len(samples) < 14:
                samples.append({
                    'row': row_no,
                    'nonempty_cells':
                        brief[:12]
                })

            if any(
                re.search(
                    r'(census|tract|county|impact|customer|fips)',
                    v,
                    re.I
                )
                for v in cleaned
            ):
                if len(hints) < 16:
                    hints.append({
                        'row': row_no,
                        'nonempty_cells':
                            brief[:12]
                    })

        output = TABLES / (
            'stage12b_cpuc_pge_2025_response_schema_rows.csv'
        )

        fields = ['xlsx_row'] + [
            f'col_{k:02d}'
            for k in range(1, 36)
        ]

        atomic_csv(
            output,
            all_rows,
            fields
        )

        return {
            'status':
                'RESPONSE_SCHEMA_AUDITED_NOT_GEOASSIGNED',
            'source_sha256':
                info['sha256'],
            'sheet': 'Response',
            'excel_total_rows':
                ws.max_row,
            'nonempty_rows':
                nonempty,
            'first_column_values_top':
                first_col_counts.most_common(12),
            'first_14_nonempty_rows':
                samples,
            'schema_keyword_rows':
                hints,
            'raw_response_review_csv':
                str(output.relative_to(ROOT)),
            'review_csv_sha256':
                hash_file(output),
            'tracts_assigned_to_san_francisco':
                False,
            'observed_charger_power_loss_established':
                False,
            'numeric_total_impacted_customers_computed':
                False,
        }

    finally:
        workbook.close()


def main():
    manifest = json.loads(
        MANIFEST.read_text(
            encoding='utf-8'
        )
    )

    report = {
        'stage': '0.12B',
        'generated_utc':
            datetime.now(
                timezone.utc
            ).isoformat(),
        'input_manifest_sha256':
            hash_file(MANIFEST),
        'tasks': {},
        'raw_data_modified': False,
        'road_graphs_modified': False,
        'synthetic_empirical_records_generated':
            False,
    }

    tasks = [
        (
            'san_francisco_permits',
            lambda: repair_permits(
                manifest,
                'san_francisco_road_permits',
                'san_francisco'
            )
        ),
        (
            'seattle_permits',
            lambda: repair_permits(
                manifest,
                'seattle_road_permits',
                'seattle'
            )
        ),
        (
            'eia_2025_utility',
            lambda: audit_eia(manifest)
        ),
        (
            'cpuc_pge_2025_psps',
            lambda: audit_cpuc(manifest)
        ),
    ]

    for key, task in tasks:
        try:
            report['tasks'][key] = task()

        except Exception as exc:
            report['tasks'][key] = {
                'status': 'FAILED',
                'error':
                    f'{type(exc).__name__}: '
                    f'{str(exc)[:400]}'
            }

        temporary = Path(
            str(OUT) + '.part'
        )

        temporary.write_text(
            json.dumps(
                report,
                indent=2,
                ensure_ascii=False
            ) + '\n',
            encoding='utf-8'
        )

        temporary.replace(OUT)

        print(
            f'[LIVE] {key}: '
            f'{report["tasks"][key]["status"]}',
            flush=True
        )


if __name__ == '__main__':
    main()
