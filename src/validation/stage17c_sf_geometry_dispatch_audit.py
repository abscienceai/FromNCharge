#!/usr/bin/env python3
"""Stage 0.17C: San Francisco geometry and dispatch-to-scene audit.

Uses only the new FromNCharge project.
Inputs are read-only. No data downloads or synthetic incidents.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import re

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

AUDIT17B = T / 'stage17b_four_city_readiness_audit.json'
MONTH = T / 'stage17c_sf_monthly_quality.csv'
AUDIT = T / 'stage17c_sf_geometry_dispatch_audit.json'

GEO_RX = re.compile(
    r'^\s*(?:SRID=4326;)?POINT(?:\s+Z)?\s*'
    r'\(\s*([-+]?\d+(?:\.\d+)?)\s+'
    r'([-+]?\d+(?:\.\d+)?)'
    r'(?:\s+[-+]?\d+(?:\.\d+)?)?\s*\)\s*$',
    re.I
)

TUPLE_RX = re.compile(
    r'^\s*\(\s*([-+]?\d+(?:\.\d+)?)'
    r'\s*,\s*([-+]?\d+(?:\.\d+)?)\s*\)\s*$'
)

DT_FORMATS = (
    '%Y-%m-%dT%H:%M:%S.%f%z',
    '%Y-%m-%dT%H:%M:%S%z',
    '%Y-%m-%dT%H:%M:%S.%f',
    '%Y-%m-%dT%H:%M:%S',
    '%Y-%m-%d %H:%M:%S.%f',
    '%Y-%m-%d %H:%M:%S',
    '%m/%d/%Y %I:%M:%S %p',
    '%m/%d/%Y %H:%M:%S',
    '%m/%d/%Y %H:%M',
    '%Y-%m-%d %H:%M',
)


def sha(path):
    h = hashlib.sha256()

    with path.open('rb') as f:
        for block in iter(
            lambda: f.read(1 << 20),
            b''
        ):
            h.update(block)

    return h.hexdigest()


def geocode(value):
    s = (value or '').strip()

    if not s:
        return 'empty', None

    m = GEO_RX.match(s)

    if m:
        lon = float(m.group(1))
        lat = float(m.group(2))

        return 'wkt_point', (lat, lon)

    m = TUPLE_RX.match(s)

    if m:
        lat = float(m.group(1))
        lon = float(m.group(2))

        return 'latlon_tuple', (lat, lon)

    if s.startswith('{'):
        try:
            obj = json.loads(s)

            if isinstance(obj, dict):
                if (
                    obj.get('type') == 'Point'
                    and isinstance(
                        obj.get('coordinates'), list
                    )
                    and len(obj['coordinates']) >= 2
                ):
                    return 'geojson_point', (
                        float(obj['coordinates'][1]),
                        float(obj['coordinates'][0])
                    )

                if (
                    'latitude' in obj
                    and 'longitude' in obj
                ):
                    return 'json_latlon', (
                        float(obj['latitude']),
                        float(obj['longitude'])
                    )

        except (ValueError, TypeError):
            pass

    return 'unrecognized', None


def dt_parse(s):
    s = (s or '').strip()

    if not s:
        return None

    try:
        return datetime.fromisoformat(
            s.replace('Z', '+00:00')
        )

    except ValueError:
        pass

    for fmt in DT_FORMATS:
        try:
            return datetime.strptime(s, fmt)

        except ValueError:
            continue

    return None


def parse_pair(start, end):
    a = dt_parse(start)
    b = dt_parse(end)

    if a is None or b is None:
        return 'unparseable', None

    try:
        seconds = (b - a).total_seconds()

    except TypeError:
        return 'timezone_mismatch', None

    if not math.isfinite(seconds):
        return 'nonfinite', None

    if seconds < 0:
        return 'negative', seconds

    if seconds > 7200:
        return 'over_2h', seconds

    return 'valid_0_to_2h', seconds


def save_csv(path, data):
    if not data:
        raise ValueError('Empty monthly table')

    tmp = path.with_name(path.name + '.part')

    with tmp.open(
        'w',
        encoding='utf-8',
        newline=''
    ) as f:
        writer = csv.DictWriter(
            f,
            fieldnames=list(data[0])
        )

        writer.writeheader()
        writer.writerows(data)

    tmp.replace(path)


def main():
    if not ROOT.is_dir():
        raise RuntimeError(
            'FromNCharge project root missing'
        )

    previous = json.loads(
        AUDIT17B.read_text(encoding='utf-8')
    )

    if (
        previous.get('status')
        != 'FOUR_CITY_READINESS_AUDITED_NOT_ALL_MODELS_VALIDATED'
        or previous.get('project_root') != str(ROOT)
    ):
        raise RuntimeError(
            'Stage17B or project root mismatch'
        )

    sf_previous = previous[
        'cities'
    ]['san_francisco']['incidents']

    seattle_previous = previous[
        'cities'
    ]['seattle']['incidents']

    if (
        sf_previous['rows_2025'] != 369089
        or not sf_previous['all_12_month_files']
        or seattle_previous['rows_2025'] != 119299
    ):
        raise RuntimeError(
            'Stage17B cohort changed'
        )

    manifest_path = (
        ROOT / previous['monthly_file_manifest']
    )

    if sha(manifest_path) != previous[
        'monthly_file_manifest_sha256'
    ]:
        raise RuntimeError(
            'Source manifest SHA mismatch'
        )

    manifest = {}

    with manifest_path.open(
        newline='',
        encoding='utf-8'
    ) as f:
        for r in csv.DictReader(f):
            if (
                r['city'] == 'san_francisco'
                and r['source_type']
                == 'incident_or_dispatch'
            ):
                manifest[r['file']] = r

    files = sorted(
        (
            ROOT
            / 'data/raw/san_francisco/calls_2025'
        ).glob('san_francisco_2025-*.csv')
    )

    if len(files) != 12 or len(manifest) != 12:
        raise RuntimeError(
            'Expected 12 verified SF monthly files'
        )

    totals = Counter()
    formats = Counter()
    durations = Counter()

    area_counter = Counter()
    unit_counter = Counter()

    missing_coords_with_address = 0

    id_to_coord = {}
    conflicting_incident_positions = set()

    month_rows = []
    intervals = []
    coordinate_pairs = set()

    for path in files:
        rel = str(path.relative_to(ROOT))
        ref = manifest.get(rel)

        if (
            ref is None
            or sha(path) != ref['sha256']
        ):
            raise RuntimeError(
                'Source SHA mismatch: ' + rel
            )

        with path.open(
            newline='',
            encoding='utf-8-sig'
        ) as f:
            reader = csv.DictReader(f)
            columns = reader.fieldnames or []

            required = (
                'incident_number',
                'unit_id',
                'station_area',
                'call_date',
                'case_location',
                'dispatch_dttm',
                'on_scene_dttm'
            )

            if not set(required).issubset(columns):
                raise RuntimeError(
                    'Required columns missing: ' + rel
                )

            local = Counter()
            local_formats = Counter()

            for r in reader:
                totals['rows'] += 1
                local['rows'] += 1

                incident = (
                    r.get('incident_number') or ''
                ).strip()

                unit = (
                    r.get('unit_id') or ''
                ).strip()

                area = (
                    r.get('station_area') or ''
                ).strip()

                if incident:
                    totals['incident_id_present'] += 1

                if unit:
                    totals['unit_id_present'] += 1
                    unit_counter[unit] += 1

                if area:
                    totals['station_area_present'] += 1
                    area_counter[area] += 1

                typ, coordinates = geocode(
                    r.get('case_location')
                )

                local_formats[typ] += 1
                formats[typ] += 1

                valid = False

                if coordinates is not None:
                    lat, lon = coordinates

                    # Regional plausibility bounds only.
                    # These are not city administrative borders.
                    valid = (
                        math.isfinite(lat)
                        and math.isfinite(lon)
                        and 37.3 <= lat <= 38.2
                        and -123.2 <= lon <= -121.6
                    )

                    if valid:
                        local['geocoded_regional'] += 1
                        totals['geocoded_regional'] += 1

                        rounded = (
                            round(lat, 5),
                            round(lon, 5)
                        )

                        coordinate_pairs.add(rounded)

                        if incident:
                            previous_location = (
                                id_to_coord.setdefault(
                                    incident,
                                    rounded
                                )
                            )

                            if previous_location != rounded:
                                conflicting_incident_positions.add(
                                    incident
                                )

                    else:
                        totals[
                            'parsed_but_outside_sf_region'
                        ] += 1

                if (
                    not valid
                    and (r.get('address') or '').strip()
                ):
                    missing_coords_with_address += 1

                start = (
                    r.get('dispatch_dttm') or ''
                ).strip()

                finish = (
                    r.get('on_scene_dttm') or ''
                ).strip()

                if start and finish:
                    local['both_times_present'] += 1
                    totals['both_times_present'] += 1

                    outcome, elapsed = parse_pair(
                        start,
                        finish
                    )

                    durations[outcome] += 1

                    if outcome == 'valid_0_to_2h':
                        intervals.append(elapsed)

                        local[
                            'valid_dispatch_to_scene'
                        ] += 1

                        totals[
                            'valid_dispatch_to_scene'
                        ] += 1

                        if valid:
                            local['geo_and_time'] += 1
                            totals['geo_and_time'] += 1

                else:
                    durations[
                        'missing_one_or_both'
                    ] += 1

            if local['rows'] != int(ref['rows']):
                raise RuntimeError(
                    'Monthly row mismatch: ' + rel
                )

            month_rows.append({
                'month': path.stem[-7:],
                'source_rows': local['rows'],
                'geocoded_regional':
                    local['geocoded_regional'],
                'both_dispatch_scene_times':
                    local['both_times_present'],
                'valid_dispatch_to_scene_0_to_2h':
                    local['valid_dispatch_to_scene'],
                'geocoded_and_valid_time':
                    local['geo_and_time'],
                'location_format_counts_json':
                    json.dumps(
                        dict(local_formats),
                        sort_keys=True
                    ),
                'source_sha256': ref['sha256']
            })

        print(
            '[LIVE] Audited:',
            path.name,
            '| rows:', local['rows'],
            '| geocoded:',
            local['geocoded_regional'],
            '| valid dispatch-scene:',
            local['valid_dispatch_to_scene'],
            flush=True
        )

    if (
        totals['rows'] != sf_previous['rows']
        or totals['both_times_present']
        != sf_previous[
            'rows_with_dispatch_and_arrival'
        ]
    ):
        raise RuntimeError(
            'Stage17B source counts not reproduced'
        )

    intervals.sort()

    def quantile(q):
        if not intervals:
            return None

        index = round(
            (len(intervals) - 1) * q
        )

        return round(
            float(intervals[index]),
            2
        )

    candidate_files = []

    for sub in (
        'data/raw',
        'data/processed',
        'results/tables'
    ):
        base = ROOT / sub

        for p in base.rglob('*'):
            if not p.is_file():
                continue

            if any(
                token in p.name.lower()
                for token in (
                    'fire_station',
                    'firestation',
                    'firehouse',
                    'station_roster',
                    'station_crosswalk',
                    'unit_station',
                    'station_location'
                )
            ):
                candidate_files.append(
                    str(p.relative_to(ROOT))
                )

    result = {
        'stage': '0.17C',
        'status':
            'SF_LOCATION_AND_DISPATCH_TIME_AUDITED',
        'root': str(ROOT),
        'created_utc':
            datetime.now(timezone.utc).isoformat(),
        'source_17b_audit_sha256':
            sha(AUDIT17B),
        'verified_sf_monthly_files':
            len(files),
        'sf_records': totals['rows'],
        'sf_case_location_formats':
            dict(formats),
        'sf_regionally_plausible_geocoded_rows':
            totals['geocoded_regional'],
        'sf_outside_region_coordinate_rows':
            totals['parsed_but_outside_sf_region'],
        'sf_missing_geocode_with_address':
            missing_coords_with_address,
        'sf_unique_rounded_coordinates':
            len(coordinate_pairs),
        'sf_incidents_with_geocoded_rows':
            len(id_to_coord),
        'sf_incidents_with_conflicting_rounded_positions':
            len(conflicting_incident_positions),
        'sf_unique_unit_ids':
            len(unit_counter),
        'sf_unit_id_rows':
            totals['unit_id_present'],
        'sf_unique_station_areas':
            len(area_counter),
        'sf_station_area_rows':
            totals['station_area_present'],
        'sf_dispatch_scene_pairs_present':
            totals['both_times_present'],
        'sf_dispatch_scene_duration_categories':
            dict(durations),
        'sf_valid_dispatch_scene_0_to_2h':
            totals['valid_dispatch_to_scene'],
        'sf_valid_geocoded_and_dispatch_scene':
            totals['geo_and_time'],
        'sf_dispatch_scene_duration_seconds_p10':
            quantile(0.10),
        'sf_dispatch_scene_duration_seconds_median':
            quantile(0.50),
        'sf_dispatch_scene_duration_seconds_p90':
            quantile(0.90),
        'sf_independent_station_origin_proven':
            False,
        'seattle_2025_geocoded_rows_from_stage17b':
            seattle_previous[
                'rows_with_valid_latlon'
            ],
        'seattle_observed_dispatch_to_scene_available':
            False,
        'berlin_incident_level_validation_available':
            False,
        'potential_station_reference_paths':
            sorted(set(candidate_files))[:35],
        'monthly_csv':
            str(MONTH.relative_to(ROOT)),
        'limitations': [
            'Regional coordinates do not independently verify incident locations.',
            'station_area is not a verified responding station origin.',
            'unit_id alone does not prove an origin station.',
            'Dispatch-to-scene is not necessarily pure driving time.',
            'Multiple unit rows may represent one incident.',
            'Incident and infrastructure snapshot years may differ.',
            'Real electric emergency vehicle outcomes are not observed.'
        ],
        'source_data_modified': False,
        'prior_results_modified': False,
        'manuscript_modified': False
    }

    save_csv(MONTH, month_rows)
    result['monthly_sha256'] = sha(MONTH)

    temp = AUDIT.with_name(
        AUDIT.name + '.part'
    )

    temp.write_text(
        json.dumps(
            result,
            indent=2,
            ensure_ascii=False
        ) + '\n',
        encoding='utf-8'
    )

    temp.replace(AUDIT)

    print()
    print('===== VERIFIED STAGE 0.17C =====')

    fields = (
        'status',
        'verified_sf_monthly_files',
        'sf_records',
        'sf_case_location_formats',
        'sf_regionally_plausible_geocoded_rows',
        'sf_outside_region_coordinate_rows',
        'sf_incidents_with_geocoded_rows',
        'sf_incidents_with_conflicting_rounded_positions',
        'sf_unique_unit_ids',
        'sf_unique_station_areas',
        'sf_dispatch_scene_pairs_present',
        'sf_dispatch_scene_duration_categories',
        'sf_valid_dispatch_scene_0_to_2h',
        'sf_valid_geocoded_and_dispatch_scene',
        'sf_dispatch_scene_duration_seconds_median',
        'sf_dispatch_scene_duration_seconds_p90',
        'sf_independent_station_origin_proven',
        'seattle_2025_geocoded_rows_from_stage17b',
        'potential_station_reference_paths',
        'monthly_csv',
        'monthly_sha256'
    )

    for name in fields:
        print(
            name.upper() + ':',
            result[name]
        )

    print(
        'AUDIT:',
        AUDIT.relative_to(ROOT)
    )
    print('AUDIT_SHA256:', sha(AUDIT))
    print('INPUTS_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('PRISM_MODIFIED: NO')
    print('SEMANTIC_VALIDATION: PASSED')


if __name__ == '__main__':
    main()
