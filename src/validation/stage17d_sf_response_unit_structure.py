#!/usr/bin/env python3
"""FromNCharge 0.17D: event/unit multiplicity and time-split structural audit.
Read-only inputs, no downloads, no inference of unit station origins.
"""
import csv
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'
A17B = T / 'stage17b_four_city_readiness_audit.json'
A17C = T / 'stage17c_sf_geometry_dispatch_audit.json'
OUTPUT = T / 'stage17d_sf_unit_area_summary.csv'
AUDIT = T / 'stage17d_sf_response_unit_structure_audit.json'

sys.path.insert(0, str(ROOT / 'src/validation'))
from stage17c_sf_geometry_dispatch_audit import geocode, parse_pair


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def source_rows(path):
    with path.open(newline='', encoding='utf-8-sig') as f:
        yield from csv.DictReader(f)


def month(value):
    s = (value or '').strip()

    x = re.match(
        r'^(20\d{2})[-/](0?[1-9]|1[0-2])(?:[-/]|\b)', s
    )
    if x:
        return f'{x.group(1)}-{int(x.group(2)):02d}'

    x = re.match(
        r'^(0?[1-9]|1[0-2])[-/]\d{1,2}[-/](20\d{2})\b',
        s
    )
    if x:
        return f'{x.group(2)}-{int(x.group(1)):02d}'

    return None


def write_csv_atomic(path, records):
    if not records:
        raise ValueError('Cannot write empty report')

    tmp = path.with_name(path.name + '.part')

    try:
        with tmp.open(
            'w', newline='', encoding='utf-8'
        ) as f:
            wr = csv.DictWriter(
                f, fieldnames=list(records[0])
            )
            wr.writeheader()
            wr.writerows(records)

        tmp.replace(path)

    finally:
        tmp.unlink(missing_ok=True)


def main():
    a = json.loads(
        A17B.read_text(encoding='utf-8')
    )
    b = json.loads(
        A17C.read_text(encoding='utf-8')
    )

    if (
        a['project_root'] != str(ROOT)
        or b['root'] != str(ROOT)
    ):
        raise ValueError(
            'FromNCharge project root check failed'
        )

    if a['status'] != (
        'FOUR_CITY_READINESS_AUDITED_NOT_ALL_MODELS_VALIDATED'
    ):
        raise ValueError('Stage17B is not validated')

    if b['status'] != (
        'SF_LOCATION_AND_DISPATCH_TIME_AUDITED'
    ):
        raise ValueError('Stage17C is not validated')

    if b['source_17b_audit_sha256'] != sha(A17B):
        raise ValueError(
            '17B to 17C SHA provenance mismatch'
        )

    manifest = ROOT / a['monthly_file_manifest']

    if sha(manifest) != a['monthly_file_manifest_sha256']:
        raise ValueError('Manifest hash mismatch')

    source_manifest = {
        r['file']: r
        for r in source_rows(manifest)
        if (
            r['city'] == 'san_francisco'
            and r['source_type']
            == 'incident_or_dispatch'
        )
    }

    source_files = sorted(
        (
            ROOT / 'data/raw/san_francisco/calls_2025'
        ).glob('san_francisco_2025-*.csv')
    )

    if (
        len(source_files) != 12
        or len(source_manifest) != 12
    ):
        raise ValueError(
            'Expected exactly 12 source files'
        )

    # Each event: response rows, units, incident areas,
    # call numbers, data splits, geo+time rows, time rows.
    events = {}

    unit_areas = defaultdict(Counter)
    unit_types = Counter()
    type_groups = Counter()
    monthly_rows = Counter()
    totals = Counter()

    no_incident_id = 0

    for file in source_files:
        rel = str(file.relative_to(ROOT))
        ref = source_manifest.get(rel)

        if (
            not ref
            or sha(file) != ref['sha256']
        ):
            raise ValueError(
                'Source SHA mismatch: ' + rel
            )

        count = 0

        for row in source_rows(file):
            count += 1
            totals['response_rows'] += 1

            mo = month(row.get('call_date'))

            if (
                mo is None
                or not mo.startswith('2025-')
            ):
                raise ValueError(
                    'Unparseable/non-2025 call_date: '
                    + str(row.get('call_date'))
                )

            monthly_rows[mo] += 1

            split = (
                'train_jan_sep'
                if int(mo[-2:]) <= 9
                else 'holdout_oct_dec'
            )

            incident = (
                row.get('incident_number') or ''
            ).strip()
            unit = (
                row.get('unit_id') or ''
            ).strip()
            area = (
                row.get('station_area') or ''
            ).strip()
            call = (
                row.get('call_number') or ''
            ).strip()

            if unit and area:
                unit_areas[unit][area] += 1

            if row.get('unit_type'):
                unit_types[
                    row['unit_type'].strip()
                ] += 1

            if row.get('call_type_group'):
                type_groups[
                    row['call_type_group'].strip()
                ] += 1

            fmt, coordinates = geocode(
                row.get('case_location')
            )

            geo_ok = False

            if coordinates is not None:
                lat, lon = coordinates

                geo_ok = (
                    37.3 <= lat <= 38.2
                    and -123.2 <= lon <= -121.6
                )

            if geo_ok:
                totals['valid_geo_rows'] += 1

            start = (
                row.get('dispatch_dttm') or ''
            ).strip()

            end = (
                row.get('on_scene_dttm') or ''
            ).strip()

            if start and end:
                totals['present_both_times'] += 1

                cat, elapsed = parse_pair(
                    start, end
                )

                if cat == 'valid_0_to_2h':
                    totals['valid_time_rows'] += 1

                    if geo_ok:
                        totals['valid_geo_time_rows'] += 1

            else:
                cat = 'missing_one_or_both'

            if not incident:
                no_incident_id += 1
                continue

            event = events.get(incident)

            if event is None:
                event = [
                    0, set(), set(), set(), set(), 0, 0
                ]
                events[incident] = event

            event[0] += 1

            if unit:
                event[1].add(unit)

            if area:
                event[2].add(area)

            if call:
                event[3].add(call)

            event[4].add(split)

            event[5] += int(
                cat == 'valid_0_to_2h'
                and geo_ok
            )

            event[6] += int(
                cat == 'valid_0_to_2h'
            )

        if count != int(ref['rows']):
            raise ValueError(
                'Monthly row count mismatch: ' + rel
            )

        print(
            '[LIVE] Verified:', file.name,
            '| response rows:', count,
            flush=True
        )

    expected = {
        'response_rows': 369089,
        'valid_geo_rows': 369075,
        'present_both_times': 287886,
        'valid_time_rows': 287854,
        'valid_geo_time_rows': 287843
    }

    for k, v in expected.items():
        if totals[k] != v:
            raise ValueError(
                'Stage17C reproduction failed for '
                + k + ': '
                + str(totals[k])
                + ' != ' + str(v)
            )

    if (
        len(events) != 183325
        or len(unit_areas) > b['sf_unique_unit_ids']
    ):
        raise ValueError(
            'Unique incident/unit counts changed'
        )

    if (
        sum(monthly_rows.values())
        != totals['response_rows']
        or len(monthly_rows) != 12
    ):
        raise ValueError(
            'Monthly partition mismatch'
        )

    summary = Counter()
    max_rows = 0

    for (
        count, units, areas, calls,
        splits, geo_times, valid_times
    ) in events.values():

        max_rows = max(max_rows, count)

        summary['events'] += 1

        summary[
            'events_multi_response_rows'
        ] += int(count > 1)

        summary[
            'events_multiple_unique_units'
        ] += int(len(units) > 1)

        summary[
            'events_multiple_station_areas'
        ] += int(len(areas) > 1)

        summary[
            'events_multiple_call_numbers'
        ] += int(len(calls) > 1)

        summary[
            'events_crossing_split_boundary'
        ] += int(len(splits) > 1)

        summary[
            'events_with_any_geo_valid_dispatch_scene'
        ] += int(geo_times > 0)

        summary[
            'events_with_multiple_geo_valid_responses'
        ] += int(geo_times > 1)

        summary[
            'events_with_any_valid_dispatch_scene'
        ] += int(valid_times > 0)

        summary['events_train'] += int(
            'train_jan_sep' in splits
        )

        summary['events_holdout'] += int(
            'holdout_oct_dec' in splits
        )

    unit_rows = []

    for unit, areas in unit_areas.items():
        total = sum(areas.values())
        top_area, top_count = (
            areas.most_common(1)[0]
        )

        unit_rows.append({
            'unit_id': unit,
            'response_rows_with_area': total,
            'unique_incident_areas': len(areas),
            'most_frequent_incident_area': top_area,
            'most_frequent_incident_area_share':
                round(top_count / total, 6),
            'verified_departure_station': 'NO',
            'interpretation':
                'incident area association only'
        })

    unit_rows.sort(
        key=lambda r: (
            -r['response_rows_with_area'],
            r['unit_id']
        )
    )

    write_csv_atomic(OUTPUT, unit_rows)

    result = {
        'stage': '0.17D',
        'status':
            'SF_RESPONSE_UNIT_AND_INCIDENT_STRUCTURE_VERIFIED',
        'generated_utc':
            datetime.now(timezone.utc).isoformat(),
        'project_root': str(ROOT),
        'source_17b_audit_sha256': sha(A17B),
        'source_17c_audit_sha256': sha(A17C),
        'source_files_sha256_checked':
            len(source_files),
        'row_controls': dict(totals),
        'incident_summary': dict(summary),
        'missing_incident_id_rows':
            no_incident_id,
        'max_response_rows_per_incident':
            max_rows,
        'distinct_unit_ids_in_source':
            b['sf_unique_unit_ids'],
        'unit_ids_with_nonempty_incident_area':
            len(unit_rows),
        'incident_areas_from_17c':
            b['sf_unique_station_areas'],
        'top_unit_types':
            unit_types.most_common(12),
        'top_call_type_groups':
            type_groups.most_common(12),
        'unit_incident_area_table':
            str(OUTPUT.relative_to(ROOT)),
        'unit_incident_area_sha256':
            sha(OUTPUT),
        'station_area_official_meaning':
            'Fire Station First Response Area associated with incident address',
        'station_area_proves_dispatch_origin':
            False,
        'unit_area_mode_proves_dispatch_origin':
            False,
        'official_station_coordinates_loaded':
            False,
        'observed_electric_emergency_vehicle_missions':
            False,
        'limitations': [
            'Source rows represent deployments, not independent incidents.',
            'Station area is associated with incident location, not vehicle origin.',
            'A unit most frequent incident area does not prove its home station.',
            'Dispatch-to-scene may include non-driving time.',
            'Smallest individual dispatch-to-scene interval does not prove first arrival.',
            'Split incidents, not individual response rows, between training and testing.'
        ],
        'source_files_modified': False,
        'existing_results_modified': False,
        'prism_modified': False
    }

    tmp = AUDIT.with_name(
        AUDIT.name + '.part'
    )

    tmp.write_text(
        json.dumps(
            result,
            ensure_ascii=False,
            indent=2
        ) + '\n',
        encoding='utf-8'
    )

    tmp.replace(AUDIT)

    print()
    print('========== STAGE 0.17D REPORT ==========')
    print('STATUS:', result['status'])
    print(
        'VERIFIED_SOURCE_MONTHS:',
        result['source_files_sha256_checked']
    )
    print(
        'TOTAL_RESPONSE_ROWS:',
        totals['response_rows']
    )

    for k, v in sorted(summary.items()):
        print(k.upper() + ':', v)

    print('MAX_RESPONSES_PER_INCIDENT:', max_rows)
    print('UNIT_IDS_WITH_AREA:', len(unit_rows))
    print('TOP_UNIT_TYPES:', result['top_unit_types'])
    print(
        'TOP_CALL_GROUPS:',
        result['top_call_type_groups']
    )
    print('INCIDENT_AREA_IS_DEPARTURE_STATION: NO')
    print(
        'UNIT_MODAL_AREA_IS_PROVEN_DEPARTURE_STATION: NO'
    )
    print(
        'UNIT_AREA_TABLE:',
        result['unit_incident_area_table']
    )
    print(
        'UNIT_AREA_SHA256:',
        result['unit_incident_area_sha256']
    )
    print('AUDIT:', str(AUDIT.relative_to(ROOT)))
    print('AUDIT_SHA256:', sha(AUDIT))
    print('DATA_MODIFIED: NO')
    print('PRISM_MODIFIED: NO')
    print('========== END ==========')


if __name__ == '__main__':
    main()
