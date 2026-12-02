#!/usr/bin/env python3
"""FromNCharge 0.17F: CAD timing and unit-area stability.
Read-only sources. No departure station inferred.
"""
import csv
import hashlib
import json
import math
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'
A17B = T / 'stage17b_four_city_readiness_audit.json'
A17C = T / 'stage17c_sf_geometry_dispatch_audit.json'
A17D = T / 'stage17d_sf_response_unit_structure_audit.json'
A17E = T / 'stage17e_sf_canonical_cohorts_audit.json'
OUT_TIME = T / 'stage17f_sf_cad_timing_by_unit_type.csv'
OUT_UNIT = T / 'stage17f_sf_unit_area_train_holdout.csv'
AUDIT = T / 'stage17f_sf_timing_unit_area_audit.json'

sys.path.insert(0, str(ROOT / 'src/validation'))
from stage17c_sf_geometry_dispatch_audit import (
    geocode, parse_pair
)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1048576), b''):
            h.update(block)
    return h.hexdigest()


def rows(path):
    with path.open(
        newline='', encoding='utf-8-sig'
    ) as f:
        yield from csv.DictReader(f)


def write_csv(path, records):
    if not records:
        raise ValueError('Empty result table')

    temp = path.with_name(path.name + '.part')

    try:
        with temp.open(
            'w', newline='', encoding='utf-8'
        ) as f:
            writer = csv.DictWriter(
                f, fieldnames=list(records[0])
            )
            writer.writeheader()
            writer.writerows(records)

        temp.replace(path)

    finally:
        temp.unlink(missing_ok=True)


def percentile(values, q):
    if not values:
        return None

    x = sorted(values)
    index = (len(x) - 1) * q
    lower = int(index)
    upper = min(lower + 1, len(x) - 1)
    fraction = index - lower

    return round(
        x[lower] * (1 - fraction)
        + x[upper] * fraction, 3
    )


def area_number(value):
    match = re.fullmatch(
        r'\s*(?:station\s*)?0*(\d{1,3})\s*',
        value or '',
        flags=re.I
    )
    return str(int(match.group(1))) if match else None


def main():
    audits = {
        'B': json.loads(A17B.read_text(encoding='utf-8')),
        'C': json.loads(A17C.read_text(encoding='utf-8')),
        'D': json.loads(A17D.read_text(encoding='utf-8')),
        'E': json.loads(A17E.read_text(encoding='utf-8'))
    }

    b, c, d, e = (
        audits['B'], audits['C'],
        audits['D'], audits['E']
    )

    if not (
        b['project_root'] == str(ROOT)
        and c['root'] == str(ROOT)
        and d['project_root'] == str(ROOT)
        and e['project_root'] == str(ROOT)
    ):
        raise RuntimeError('Project root mismatch')

    if not (
        c['source_17b_audit_sha256'] == sha(A17B)
        and d['source_17b_audit_sha256'] == sha(A17B)
        and d['source_17c_audit_sha256'] == sha(A17C)
        and e['source_stage17b_sha256'] == sha(A17B)
        and e['source_stage17c_sha256'] == sha(A17C)
        and e['source_stage17d_sha256'] == sha(A17D)
    ):
        raise RuntimeError('Audit SHA256 chain mismatch')

    if e['status'] != (
        'SF_INCIDENT_AND_RESPONSE_COHORTS_VERIFIED'
    ):
        raise RuntimeError('Stage17E not verified')

    response_path = ROOT / e['response_table']

    if sha(response_path) != e['response_table_sha256']:
        raise RuntimeError('Response table SHA mismatch')

    manifest_path = ROOT / b['monthly_file_manifest']

    if sha(manifest_path) != b[
        'monthly_file_manifest_sha256'
    ]:
        raise RuntimeError('Source manifest SHA mismatch')

    manifest = {
        r['file']: r
        for r in rows(manifest_path)
        if r['city'] == 'san_francisco'
        and r['source_type'] == 'incident_or_dispatch'
    }

    source_files = sorted(
        (ROOT / 'data/raw/san_francisco/calls_2025')
        .glob('san_francisco_2025-*.csv')
    )

    if len(source_files) != 12 or len(manifest) != 12:
        raise RuntimeError('Expected 12 source files')

    # Training-only association between unit and
    # INCIDENT first-response area, not departure station.
    seen = set()
    by_unit = defaultdict(
        lambda: {
            'train': Counter(),
            'holdout': Counter()
        }
    )

    unit_number = {}
    associations = Counter()
    eligible_rows = 0

    for r in rows(response_path):
        eligible_rows += 1

        unit = (r['unit_id'] or '').strip()
        incident = (r['incident_number'] or '').strip()
        area = (
            r['incident_first_response_area'] or ''
        ).strip()
        split = r['split']

        if split not in ('train', 'holdout'):
            raise RuntimeError('Invalid cohort')

        if not unit or not incident or not area:
            associations[
                'missing_unit_incident_or_area'
            ] += 1
            continue

        key = (unit, incident)

        if key in seen:
            associations[
                'duplicate_unit_incident_rows'
            ] += 1
            continue

        seen.add(key)
        by_unit[unit][split][area] += 1
        unit_number[unit] = r['unit_code_number_token']

        associations[
            'distinct_unit_incident_area_pairs'
        ] += 1

    if (
        eligible_rows != 287843
        or eligible_rows
        != e['response_counts']['geo_valid_time_rows']
    ):
        raise RuntimeError('Stage17E response count mismatch')

    unit_results = []
    supported = []

    for unit in sorted(by_unit):
        train = by_unit[unit]['train']
        holdout = by_unit[unit]['holdout']

        ntrain = sum(train.values())
        ntest = sum(holdout.values())

        mode = (
            sorted(
                train,
                key=lambda a: (-train[a], a)
            )[0]
            if train else ''
        )

        matches = holdout.get(mode, 0) if mode else 0
        peak = max(train.values()) if train else 0

        number = unit_number.get(unit, '')

        train_numeric_matches = sum(
            n for area, n in train.items()
            if number and area_number(area) == number
        )

        test_numeric_matches = sum(
            n for area, n in holdout.items()
            if number and area_number(area) == number
        )

        sufficient = ntrain >= 50 and ntest >= 20

        if sufficient:
            supported.append((matches, ntest))

        unit_results.append({
            'unit_id': unit,
            'train_unique_unit_incident_pairs': ntrain,
            'holdout_unique_unit_incident_pairs': ntest,
            'train_distinct_incident_areas': len(train),
            'holdout_distinct_incident_areas': len(holdout),
            'train_modal_incident_area': mode,
            'train_modal_share':
                round(peak / ntrain, 6) if ntrain else '',
            'holdout_matches_train_modal_incident_area':
                matches,
            'holdout_modal_match_share':
                round(matches / ntest, 6) if ntest else '',
            'numeric_unit_token': number,
            'train_area_equals_unit_number':
                train_numeric_matches,
            'holdout_area_equals_unit_number':
                test_numeric_matches,
            'minimum_support_met': int(sufficient),
            'departure_station_verified': 'NO'
        })

    write_csv(OUT_UNIT, unit_results)

    print(
        '[LIVE] Unit-area associations completed:',
        len(unit_results),
        flush=True
    )

    # Independent reproduction of 17E eligible records.
    # Inspect response_dttm from original source snapshots.
    timing = Counter()

    by_type = defaultdict(
        lambda: {
            'counts': Counter(),
            'turnout': [],
            'travel': [],
            'total': []
        }
    )

    all_turnout = []
    all_travel = []
    all_total = []

    for path in source_files:
        rel = str(path.relative_to(ROOT))
        ref = manifest.get(rel)

        if ref is None or sha(path) != ref['sha256']:
            raise RuntimeError(
                'Raw source SHA mismatch: ' + rel
            )

        local_rows = 0

        for r in rows(path):
            local_rows += 1
            timing['raw_response_rows'] += 1

            _, coordinate = geocode(
                r.get('case_location')
            )

            geo_ok = (
                coordinate is not None
                and 37.3 <= coordinate[0] <= 38.2
                and -123.2 <= coordinate[1] <= -121.6
            )

            dispatch = (
                r.get('dispatch_dttm') or ''
            ).strip()

            scene = (
                r.get('on_scene_dttm') or ''
            ).strip()

            if not dispatch or not scene:
                continue

            category, total = parse_pair(
                dispatch, scene
            )

            if (
                category != 'valid_0_to_2h'
                or not geo_ok
            ):
                continue

            timing[
                'stage17e_eligible_reproduced'
            ] += 1

            unit_type = (
                r.get('unit_type') or ''
            ).strip() or 'UNSPECIFIED'

            group = by_type[unit_type]
            group['counts']['eligible'] += 1

            enroute = (
                r.get('response_dttm') or ''
            ).strip()

            if not enroute:
                timing[
                    'enroute_timestamp_missing'
                ] += 1

                group['counts']['missing_enroute'] += 1
                continue

            first_status, turnout = parse_pair(
                dispatch, enroute
            )

            second_status, travel = parse_pair(
                enroute, scene
            )

            if (
                first_status != 'valid_0_to_2h'
                or second_status != 'valid_0_to_2h'
            ):
                timing[
                    'enroute_timestamp_invalid_order_or_parse'
                ] += 1

                group['counts']['invalid_enroute'] += 1
                continue

            if not (
                math.isclose(
                    turnout + travel,
                    total,
                    abs_tol=0.001
                )
                and 0 <= turnout <= total
                and 0 <= travel <= total
            ):
                raise RuntimeError(
                    'CAD timing identity failed'
                )

            timing['valid_three_timestamp_rows'] += 1
            group['counts']['valid_triplet'] += 1

            group['turnout'].append(turnout)
            group['travel'].append(travel)
            group['total'].append(total)

            all_turnout.append(turnout)
            all_travel.append(travel)
            all_total.append(total)

        if local_rows != int(ref['rows']):
            raise RuntimeError(
                'Monthly source row mismatch'
            )

        print(
            '[LIVE] CAD times audited:',
            path.name,
            '| rows:', local_rows,
            flush=True
        )

    if timing['raw_response_rows'] != 369089:
        raise RuntimeError(
            'Original response count changed'
        )

    if (
        timing['stage17e_eligible_reproduced']
        != eligible_rows
    ):
        raise RuntimeError(
            'Stage17E eligible subset mismatch'
        )

    if (
        timing['valid_three_timestamp_rows']
        + timing['enroute_timestamp_missing']
        + timing[
            'enroute_timestamp_invalid_order_or_parse'
        ]
        != eligible_rows
    ):
        raise RuntimeError(
            'Timing categories do not partition cohort'
        )

    type_results = []

    for name, group in sorted(
        by_type.items(),
        key=lambda item: (
            -item[1]['counts']['eligible'],
            item[0]
        )
    ):
        counts = group['counts']

        type_results.append({
            'unit_type': name,
            'eligible_response_rows': counts['eligible'],
            'missing_enroute_rows':
                counts['missing_enroute'],
            'invalid_enroute_rows':
                counts['invalid_enroute'],
            'valid_three_timestamp_rows':
                counts['valid_triplet'],
            'dispatch_to_enroute_median_s':
                percentile(group['turnout'], .5),
            'enroute_to_scene_p10_s':
                percentile(group['travel'], .1),
            'enroute_to_scene_median_s':
                percentile(group['travel'], .5),
            'enroute_to_scene_p90_s':
                percentile(group['travel'], .9),
            'dispatch_to_scene_median_triplet_s':
                percentile(group['total'], .5),
            'departure_station_verified': 'NO'
        })

    write_csv(OUT_TIME, type_results)

    total_support = sum(
        n for _, n in supported
    )

    report = {
        'stage': '0.17F',
        'status':
            'SF_CAD_TIME_COMPONENTS_AND_UNIT_AREA_STABILITY_VERIFIED',
        'project_root': str(ROOT),
        'created_utc':
            datetime.now(timezone.utc).isoformat(),
        'source_17b_sha256': sha(A17B),
        'source_17c_sha256': sha(A17C),
        'source_17d_sha256': sha(A17D),
        'source_17e_sha256': sha(A17E),
        'verified_2025_source_months': len(source_files),
        'raw_response_rows':
            timing['raw_response_rows'],
        'reproduced_17e_eligible_response_rows':
            eligible_rows,
        'time_classification': dict(timing),
        'cad_dispatch_to_enroute_median_s':
            percentile(all_turnout, .5),
        'cad_enroute_to_scene_median_s':
            percentile(all_travel, .5),
        'cad_enroute_to_scene_p90_s':
            percentile(all_travel, .9),
        'cad_dispatch_to_scene_median_triplet_s':
            percentile(all_total, .5),
        'units_with_incident_area': len(unit_results),
        'units_min_support_50_train_20_holdout':
            len(supported),
        'supported_unit_holdout_pairs': total_support,
        'supported_unit_train_modal_area_holdout_match_fraction':
            (
                round(
                    sum(m for m, n in supported)
                    / total_support, 6
                )
                if total_support else None
            ),
        'unit_event_pair_counts': dict(associations),
        'unit_area_csv': str(OUT_UNIT.relative_to(ROOT)),
        'unit_area_sha256': sha(OUT_UNIT),
        'cad_timing_csv': str(OUT_TIME.relative_to(ROOT)),
        'cad_timing_sha256': sha(OUT_TIME),
        'departure_station_verified': False,
        'response_dttm_is_not_GPS': True,
        'station_area_is_incident_area_not_origin': True,
        'electric_emergency_fleet_outcomes_observed': False,
        'original_sources_modified': False,
        'previous_results_modified': False,
        'prism_manuscript_modified': False
    }

    temp = AUDIT.with_name(AUDIT.name + '.part')

    try:
        temp.write_text(
            json.dumps(
                report,
                indent=2,
                ensure_ascii=False
            ) + '\n',
            encoding='utf-8'
        )
        temp.replace(AUDIT)
    finally:
        temp.unlink(missing_ok=True)

    print()
    print('===== VERIFIED FROMNCHARGE 0.17F =====')

    for field in (
        'status',
        'raw_response_rows',
        'reproduced_17e_eligible_response_rows',
        'time_classification',
        'cad_dispatch_to_enroute_median_s',
        'cad_enroute_to_scene_median_s',
        'cad_enroute_to_scene_p90_s',
        'units_with_incident_area',
        'units_min_support_50_train_20_holdout',
        'supported_unit_train_modal_area_holdout_match_fraction',
        'unit_event_pair_counts',
        'unit_area_sha256',
        'cad_timing_sha256'
    ):
        print(
            field.upper() + ':',
            report[field]
        )

    print('AUDIT:', AUDIT.relative_to(ROOT))
    print('AUDIT_SHA256:', sha(AUDIT))
    print('DEPARTURE_STATION_VERIFIED: NO')
    print('PREVIOUS_RESULTS_MODIFIED: NO')
    print('PRISM_MODIFIED: NO')


if __name__ == '__main__':
    main()
