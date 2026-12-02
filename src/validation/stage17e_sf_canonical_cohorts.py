#!/usr/bin/env python3
"""FromNCharge 0.17E: canonical SF incident and response tables.

Only the current FromNCharge project is used.
Source snapshots are read-only.
Real vehicle departure stations are NOT inferred.
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

A17B = T / 'stage17b_four_city_readiness_audit.json'
A17C = T / 'stage17c_sf_geometry_dispatch_audit.json'
A17D = T / 'stage17d_sf_response_unit_structure_audit.json'

INCIDENTS = T / 'stage17e_sf_incident_cohorts.csv'
RESPONSES = T / 'stage17e_sf_measured_unit_responses.csv'
AUDIT = T / 'stage17e_sf_canonical_cohorts_audit.json'

sys.path.insert(0, str(ROOT / 'src/validation'))

from stage17c_sf_geometry_dispatch_audit import (
    geocode, parse_pair
)

PATTERN = re.compile(
    r'^([A-Z]{1,5})[\s_-]?0*(\d{1,3})([A-Z]?)$'
)

MONTH = re.compile(
    r'^2025-(0[1-9]|1[0-2])(?:-|$)'
)

RESPONSE_FIELDS = [
    'incident_number',
    'call_number',
    'call_date',
    'split',
    'unit_id',
    'unit_type',
    'call_type_group',
    'incident_first_response_area',
    'incident_latitude',
    'incident_longitude',
    'dispatch_dttm',
    'on_scene_dttm',
    'observed_dispatch_to_scene_seconds',
    'unit_code_prefix',
    'unit_code_number_token',
    'verified_departure_station'
]

INCIDENT_FIELDS = [
    'incident_number',
    'cohort',
    'first_recorded_month',
    'last_recorded_month',
    'response_rows',
    'unique_unit_ids',
    'distinct_incident_first_response_areas',
    'unique_call_numbers',
    'geocoded_response_rows',
    'valid_time_response_rows',
    'geocoded_valid_time_response_rows',
    'incident_latitude',
    'incident_longitude',
    'geocoded_coordinate_consistent',
    'minimum_observed_dispatch_to_scene_seconds',
    'median_observed_dispatch_to_scene_seconds',
    'maximum_observed_dispatch_to_scene_seconds',
    'verified_departure_station'
]


def sha(p):
    h = hashlib.sha256()

    with p.open('rb') as f:
        for block in iter(
            lambda: f.read(1 << 20), b''
        ):
            h.update(block)

    return h.hexdigest()


def rows(p):
    with p.open(
        newline='',
        encoding='utf-8-sig'
    ) as f:
        yield from csv.DictReader(f)


def parse_month(s):
    s = (s or '').strip()

    m = MONTH.match(s)

    if m:
        return '2025-' + m.group(1)

    m = re.match(
        r'^(0?[1-9]|1[0-2])[-/]\d{1,2}[-/]2025\b',
        s
    )

    if m:
        return '2025-' + f'{int(m.group(1)):02d}'

    return None


def valid_coordinate(coords):
    return (
        coords is not None
        and 37.3 <= coords[0] <= 38.2
        and -123.2 <= coords[1] <= -121.6
    )


def unit_code(s):
    m = PATTERN.fullmatch(
        s.upper().strip()
    )

    if m:
        return (
            m.group(1),
            str(int(m.group(2)))
        )

    return '', ''


def make_event():
    return {
        'rows': 0,
        'units': set(),
        'areas': set(),
        'calls': set(),
        'splits': set(),
        'months': set(),
        'geo': 0,
        'time': 0,
        'both': 0,
        'coord': None,
        'conflicting': False,
        'intervals': []
    }


def main():
    b, c, d = [
        json.loads(
            p.read_text(encoding='utf-8')
        )
        for p in (A17B, A17C, A17D)
    ]

    if not (
        b.get('project_root')
        == c.get('root')
        == d.get('project_root')
        == str(ROOT)
    ):
        raise RuntimeError(
            'Project root mismatch'
        )

    if not (
        c['source_17b_audit_sha256'] == sha(A17B)
        and d['source_17b_audit_sha256'] == sha(A17B)
        and d['source_17c_audit_sha256'] == sha(A17C)
    ):
        raise RuntimeError(
            'Audit SHA256 chain mismatch'
        )

    if not (
        c['status']
        == 'SF_LOCATION_AND_DISPATCH_TIME_AUDITED'
        and d['status']
        == 'SF_RESPONSE_UNIT_AND_INCIDENT_STRUCTURE_VERIFIED'
    ):
        raise RuntimeError(
            'Upstream stage not verified'
        )

    manifest_path = (
        ROOT / b['monthly_file_manifest']
    )

    if sha(manifest_path) != b[
        'monthly_file_manifest_sha256'
    ]:
        raise RuntimeError(
            'Source manifest mismatch'
        )

    manifest = {
        r['file']: r
        for r in rows(manifest_path)
        if (
            r['city'] == 'san_francisco'
            and r['source_type']
            == 'incident_or_dispatch'
        )
    }

    files = sorted(
        (
            ROOT
            / 'data/raw/san_francisco/calls_2025'
        ).glob('san_francisco_2025-*.csv')
    )

    if len(files) != 12 or len(manifest) != 12:
        raise RuntimeError(
            'Expected 12 verified monthly files'
        )

    events = {}
    counts = Counter()
    prefixes = Counter()
    month_mismatches = Counter()
    unparsed_units = Counter()

    temporary_responses = RESPONSES.with_name(
        RESPONSES.name + '.part'
    )

    temporary_incidents = INCIDENTS.with_name(
        INCIDENTS.name + '.part'
    )

    try:
        with temporary_responses.open(
            'w',
            newline='',
            encoding='utf-8'
        ) as f:

            writer = csv.DictWriter(
                f,
                fieldnames=RESPONSE_FIELDS
            )

            writer.writeheader()

            for p in files:
                relative = str(
                    p.relative_to(ROOT)
                )

                reference = manifest.get(relative)

                if (
                    reference is None
                    or sha(p) != reference['sha256']
                ):
                    raise RuntimeError(
                        'Source SHA mismatch: '
                        + relative
                    )

                source_month = p.stem[-7:]
                file_rows = 0

                for r in rows(p):
                    file_rows += 1
                    counts['all_response_rows'] += 1

                    incident = (
                        r.get('incident_number') or ''
                    ).strip()

                    month = parse_month(
                        r.get('call_date')
                    )

                    if month is None:
                        raise RuntimeError(
                            'Unrecognized call_date'
                        )

                    if month != source_month:
                        month_mismatches[
                            source_month
                        ] += 1

                    cohort = (
                        'train'
                        if int(month[-2:]) <= 9
                        else 'holdout'
                    )

                    if not incident:
                        counts[
                            'rows_missing_incident_id'
                        ] += 1
                        continue

                    event = events.setdefault(
                        incident,
                        make_event()
                    )

                    event['rows'] += 1
                    event['splits'].add(cohort)
                    event['months'].add(month)

                    unit = (
                        r.get('unit_id') or ''
                    ).strip()

                    area = (
                        r.get('station_area') or ''
                    ).strip()

                    call = (
                        r.get('call_number') or ''
                    ).strip()

                    if unit:
                        event['units'].add(unit)

                    if area:
                        event['areas'].add(area)

                    if call:
                        event['calls'].add(call)

                    _, coord = geocode(
                        r.get('case_location')
                    )

                    geo_ok = valid_coordinate(coord)

                    if geo_ok:
                        counts['geocoded_rows'] += 1
                        event['geo'] += 1

                        rounded = (
                            round(coord[0], 5),
                            round(coord[1], 5)
                        )

                        if event['coord'] is None:
                            event['coord'] = rounded

                        elif event['coord'] != rounded:
                            event['conflicting'] = True

                    start = (
                        r.get('dispatch_dttm') or ''
                    ).strip()

                    end = (
                        r.get('on_scene_dttm') or ''
                    ).strip()

                    if start and end:
                        counts[
                            'both_times_present_rows'
                        ] += 1

                        category, seconds = parse_pair(
                            start,
                            end
                        )

                    else:
                        category, seconds = (
                            'missing_one_or_both',
                            None
                        )

                    if category != 'valid_0_to_2h':
                        continue

                    counts['valid_time_rows'] += 1
                    event['time'] += 1

                    if not geo_ok:
                        continue

                    counts['geo_valid_time_rows'] += 1
                    event['both'] += 1

                    event['intervals'].append(
                        seconds
                    )

                    prefix, number = unit_code(unit)

                    if prefix:
                        prefixes[prefix] += 1
                    else:
                        unparsed_units[
                            unit[:24]
                        ] += 1

                    writer.writerow({
                        'incident_number': incident,
                        'call_number': call,
                        'call_date':
                            r.get('call_date') or '',
                        'split': cohort,
                        'unit_id': unit,
                        'unit_type':
                            r.get('unit_type') or '',
                        'call_type_group':
                            r.get('call_type_group') or '',
                        'incident_first_response_area':
                            area,
                        'incident_latitude':
                            f'{coord[0]:.6f}',
                        'incident_longitude':
                            f'{coord[1]:.6f}',
                        'dispatch_dttm': start,
                        'on_scene_dttm': end,
                        'observed_dispatch_to_scene_seconds':
                            f'{seconds:.3f}',
                        'unit_code_prefix': prefix,
                        'unit_code_number_token': number,
                        'verified_departure_station':
                            'NO'
                    })

                if file_rows != int(
                    reference['rows']
                ):
                    raise RuntimeError(
                        'Monthly source count mismatch'
                    )

                print(
                    '[LIVE] Verified:',
                    p.name,
                    '| rows:',
                    file_rows,
                    flush=True
                )

        expected = {
            'all_response_rows':
                c['sf_records'],
            'geocoded_rows':
                c['sf_regionally_plausible_geocoded_rows'],
            'both_times_present_rows':
                c['sf_dispatch_scene_pairs_present'],
            'valid_time_rows':
                c['sf_valid_dispatch_scene_0_to_2h'],
            'geo_valid_time_rows':
                c['sf_valid_geocoded_and_dispatch_scene']
        }

        for field, value in expected.items():
            if counts[field] != value:
                raise RuntimeError(
                    'Stage17C reproduction failed: '
                    + field
                )

        if len(events) != d[
            'incident_summary'
        ]['events']:
            raise RuntimeError(
                'Stage17D incident count mismatch'
            )

        incident_counts = Counter()

        with temporary_incidents.open(
            'w',
            newline='',
            encoding='utf-8'
        ) as f:

            writer = csv.DictWriter(
                f,
                fieldnames=INCIDENT_FIELDS
            )

            writer.writeheader()

            for incident, v in sorted(
                events.items()
            ):
                incident_counts['incidents'] += 1

                incident_counts[
                    'multiunit_incidents'
                ] += int(len(v['units']) > 1)

                incident_counts[
                    'cross_split_incidents'
                ] += int(len(v['splits']) > 1)

                incident_counts[
                    'eligible_incidents'
                ] += int(v['both'] > 0)

                incident_counts[
                    'geocode_conflicts'
                ] += int(v['conflicting'])

                incident_counts[
                    'area_conflicts'
                ] += int(len(v['areas']) > 1)

                incident_counts[
                    'multiple_call_numbers'
                ] += int(len(v['calls']) > 1)

                incident_counts[
                    'train_incidents'
                ] += int('train' in v['splits'])

                incident_counts[
                    'holdout_incidents'
                ] += int('holdout' in v['splits'])

                intervals = sorted(
                    v['intervals']
                )

                if intervals:
                    middle = len(intervals) // 2

                    if len(intervals) % 2:
                        med = intervals[middle]

                    else:
                        med = (
                            intervals[middle - 1]
                            + intervals[middle]
                        ) / 2

                else:
                    med = None

                writer.writerow({
                    'incident_number': incident,
                    'cohort':
                        next(iter(v['splits']))
                        if len(v['splits']) == 1
                        else 'CROSS_SPLIT',
                    'first_recorded_month':
                        min(v['months']),
                    'last_recorded_month':
                        max(v['months']),
                    'response_rows':
                        v['rows'],
                    'unique_unit_ids':
                        len(v['units']),
                    'distinct_incident_first_response_areas':
                        len(v['areas']),
                    'unique_call_numbers':
                        len(v['calls']),
                    'geocoded_response_rows':
                        v['geo'],
                    'valid_time_response_rows':
                        v['time'],
                    'geocoded_valid_time_response_rows':
                        v['both'],
                    'incident_latitude':
                        v['coord'][0]
                        if v['coord'] else '',
                    'incident_longitude':
                        v['coord'][1]
                        if v['coord'] else '',
                    'geocoded_coordinate_consistent':
                        'NO' if v['conflicting'] else 'YES',
                    'minimum_observed_dispatch_to_scene_seconds':
                        min(intervals)
                        if intervals else '',
                    'median_observed_dispatch_to_scene_seconds':
                        med if intervals else '',
                    'maximum_observed_dispatch_to_scene_seconds':
                        max(intervals)
                        if intervals else '',
                    'verified_departure_station':
                        'NO'
                })

        reference = d['incident_summary']

        controls = {
            'incidents': 'events',
            'multiunit_incidents':
                'events_multiple_unique_units',
            'cross_split_incidents':
                'events_crossing_split_boundary',
            'eligible_incidents':
                'events_with_any_geo_valid_dispatch_scene',
            'area_conflicts':
                'events_multiple_station_areas',
            'multiple_call_numbers':
                'events_multiple_call_numbers',
            'train_incidents':
                'events_train',
            'holdout_incidents':
                'events_holdout'
        }

        for new_field, old_field in controls.items():
            if (
                incident_counts[new_field]
                != reference[old_field]
            ):
                raise RuntimeError(
                    'Stage17D reproduction failed: '
                    + new_field
                )

        if (
            incident_counts['geocode_conflicts']
            != c['sf_incidents_with_conflicting_rounded_positions']
        ):
            raise RuntimeError(
                'Coordinate consistency mismatch'
            )

        if (
            counts['rows_missing_incident_id']
            != d['missing_incident_id_rows']
        ):
            raise RuntimeError(
                'Missing incident ID count mismatch'
            )

        if incident_counts['cross_split_incidents']:
            raise RuntimeError(
                'Train/holdout incident leakage'
            )

        temporary_responses.replace(RESPONSES)
        temporary_incidents.replace(INCIDENTS)

    finally:
        temporary_responses.unlink(
            missing_ok=True
        )

        temporary_incidents.unlink(
            missing_ok=True
        )

    report = {
        'stage': '0.17E',
        'status':
            'SF_INCIDENT_AND_RESPONSE_COHORTS_VERIFIED',
        'generated_utc':
            datetime.now(timezone.utc).isoformat(),
        'project_root': str(ROOT),
        'source_stage17b_sha256': sha(A17B),
        'source_stage17c_sha256': sha(A17C),
        'source_stage17d_sha256': sha(A17D),
        'source_months_verified_sha256':
            len(files),
        'response_counts': dict(counts),
        'incident_counts': dict(incident_counts),
        'source_file_month_mismatch_counts':
            dict(month_mismatches),
        'parsed_unit_code_prefixes':
            dict(prefixes.most_common()),
        'unparsed_unit_codes_examples':
            unparsed_units.most_common(15),
        'incident_table':
            str(INCIDENTS.relative_to(ROOT)),
        'incident_table_sha256':
            sha(INCIDENTS),
        'response_table':
            str(RESPONSES.relative_to(ROOT)),
        'response_table_sha256':
            sha(RESPONSES),
        'verified_departure_stations': 0,
        'unit_code_numbers_are_not_proven_station_origins':
            True,
        'station_area_is_incident_first_response_area':
            True,
        'observed_time_is_dispatch_to_scene_not_pure_driving':
            True,
        'observed_electric_emergency_vehicle_missions':
            False,
        'source_files_modified': False,
        'previous_results_modified': False,
        'prism_modified': False
    }

    tmp = AUDIT.with_name(
        AUDIT.name + '.part'
    )

    tmp.write_text(
        json.dumps(
            report,
            indent=2,
            ensure_ascii=False
        ) + '\n',
        encoding='utf-8'
    )

    tmp.replace(AUDIT)

    print()
    print('========== STAGE 0.17E REPORT ==========')
    print('STATUS:', report['status'])
    print('RESPONSE_COUNTS:', report['response_counts'])
    print('INCIDENT_COUNTS:', report['incident_counts'])
    print(
        'SOURCE_MONTH_MISMATCHES:',
        report['source_file_month_mismatch_counts']
    )
    print(
        'TOP_UNIT_CODE_PREFIXES:',
        prefixes.most_common(15)
    )
    print(
        'UNPARSED_UNIT_CODE_EXAMPLES:',
        report['unparsed_unit_codes_examples']
    )
    print('INCIDENT_TABLE:', report['incident_table'])
    print('INCIDENT_SHA256:', report['incident_table_sha256'])
    print('RESPONSE_TABLE:', report['response_table'])
    print('RESPONSE_SHA256:', report['response_table_sha256'])
    print('AUDIT:', AUDIT.relative_to(ROOT))
    print('AUDIT_SHA256:', sha(AUDIT))
    print('DEPARTURE_STATIONS_VERIFIED: NO')
    print('SOURCE_DATA_MODIFIED: NO')
    print('PRISM_MODIFIED: NO')
    print('========== END ==========')


if __name__ == '__main__':
    main()
