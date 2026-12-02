#!/usr/bin/env python3
"""FromNCharge Stage 0.17O.
Audit H-profile energy tail and discover existing charger sources.
No source modification, charger assignment or outage simulation.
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

A_N = T / 'stage17n_sf_precharge_energy_feasibility_audit.json'
A_M = T / 'stage17m_sf_directed_roundtrip_geometry_audit.json'
A_L = T / 'stage17l_sf_directed_incident_accessibility_audit.json'

OUT_FAILURE = T / 'stage17o_sf_h_holdout_reserve_deficit_events.csv'
OUT_FILES = T / 'stage17o_sf_charging_candidate_source_inventory.csv'
AUDIT = T / 'stage17o_sf_energy_tail_charging_source_audit.json'

KEYWORDS = re.compile(
    r'charg|afdc|evse|dcfc|connector|'
    r'alternative.fuel|stage10d|ev.station|fuel.station',
    re.I
)

SUFFIXES = {
    '.csv', '.tsv', '.json', '.geojson',
    '.parquet', '.sqlite', '.sqlite3',
    '.db', '.xlsx'
}


def sha(path):
    h = hashlib.sha256()

    with path.open('rb') as f:
        for block in iter(
            lambda: f.read(1048576), b''
        ):
            h.update(block)

    return h.hexdigest()


def records(path):
    with path.open(
        'r', newline='', encoding='utf-8-sig'
    ) as f:
        yield from csv.DictReader(f)


def save_csv(path, headers, entries):
    temp = path.with_name(path.name + '.part')

    try:
        with temp.open(
            'w', newline='', encoding='utf-8'
        ) as f:
            writer = csv.DictWriter(
                f, fieldnames=headers
            )
            writer.writeheader()
            writer.writerows(entries)

        temp.replace(path)

    finally:
        temp.unlink(missing_ok=True)


def source_schema(path):
    suffix = path.suffix.lower()
    size = path.stat().st_size

    try:
        if suffix in ('.csv', '.tsv'):
            with path.open(
                'r',
                newline='',
                encoding='utf-8-sig',
                errors='replace'
            ) as f:
                row = next(
                    csv.reader(
                        f,
                        delimiter='\t'
                        if suffix == '.tsv'
                        else ','
                    ),
                    []
                )

            return 'CSV_HEADER', row[:45]

        if suffix in ('.json', '.geojson'):
            if size > 12000000:
                return 'JSON_TOO_LARGE_FOR_PREVIEW', []

            obj = json.loads(
                path.read_text(encoding='utf-8-sig')
            )

            if isinstance(obj, list):
                keys = (
                    sorted(obj[0].keys())[:45]
                    if obj and isinstance(obj[0], dict)
                    else []
                )

                return 'JSON_LIST_FIRST_RECORD_KEYS', keys

            if isinstance(obj, dict):
                props = []
                features = obj.get('features')

                if (
                    isinstance(features, list)
                    and features
                    and isinstance(features[0], dict)
                ):
                    props = list(
                        (
                            features[0].get('properties')
                            or {}
                        ).keys()
                    )[:35]

                return (
                    'JSON_TOP_LEVEL_AND_FIRST_PROPERTIES',
                    list(obj.keys())[:15]
                    + ['properties:' + k for k in props]
                )

        if suffix in ('.sqlite', '.sqlite3', '.db'):
            db = sqlite3.connect(
                'file:' + str(path) + '?mode=ro',
                uri=True,
                timeout=5
            )

            try:
                db.execute('PRAGMA query_only=ON')

                tables = [
                    v[0]
                    for v in db.execute(
                        "SELECT name FROM sqlite_master "
                        "WHERE type='table' LIMIT 20"
                    )
                ]

                return 'SQLITE_TABLES', tables

            finally:
                db.close()

        if suffix == '.parquet':
            try:
                import pyarrow.parquet as pq

                names = pq.ParquetFile(
                    str(path)
                ).schema.names[:45]

                return 'PARQUET_SCHEMA', names

            except ImportError:
                return (
                    'PARQUET_SCHEMA_REQUIRES_PYARROW',
                    []
                )

        if suffix == '.xlsx':
            return 'XLSX_WORKBOOK_NOT_OPENED', []

    except Exception as exc:
        return (
            'SCHEMA_PREVIEW_ERROR_'
            + type(exc).__name__,
            []
        )

    return 'NOT_PARSED', []


def discover_charging_files():
    found = []

    for base in (
        ROOT / 'data',
        ROOT / 'results/tables'
    ):
        if not base.is_dir():
            continue

        for p in base.rglob('*'):
            if (
                not p.is_file()
                or p.suffix.lower() not in SUFFIXES
            ):
                continue

            relative = str(p.relative_to(ROOT))

            if (
                not KEYWORDS.search(relative)
                or 'stage17o_' in relative
            ):
                continue

            rel_lower = relative.lower()

            if any(
                '/' + city + '/' in rel_lower
                for city in (
                    'london', 'seattle', 'berlin'
                )
            ):
                continue

            found.append(p)

    found.sort(
        key=lambda p: str(p.relative_to(ROOT))
    )

    if len(found) > 1000:
        raise RuntimeError(
            'More than 1000 charger candidates; '
            'inventory not silently truncated'
        )

    result = []

    for p in found:
        size = p.stat().st_size
        status, columns = source_schema(p)

        result.append({
            'relative_path':
                str(p.relative_to(ROOT)),
            'size_bytes': size,
            'format': p.suffix.lower(),
            'schema_preview_status': status,
            'schema_or_first_record_keys_json':
                json.dumps(
                    columns, ensure_ascii=False
                ),
            'sha256_if_at_most_64mb':
                sha(p)
                if size <= 64 * 1048576
                else '',
            'charging_station_or_port_count_verified_here':
                'NO',
            'operational_status_verified_here':
                'NO'
        })

    return result


def main():
    n = json.loads(
        A_N.read_text(encoding='utf-8')
    )

    m = json.loads(
        A_M.read_text(encoding='utf-8')
    )

    l = json.loads(
        A_L.read_text(encoding='utf-8')
    )

    if not all(
        x['project_root'] == str(ROOT)
        for x in (n, m, l)
    ):
        raise RuntimeError(
            'Project root mismatch'
        )

    assert n['status'] == (
        'SF_COUNTERFACTUAL_PRECHARGE_ENERGY_ENVELOPE_VERIFIED'
    )
    assert m['status'] == (
        'SF_SAME_STATION_DIRECTED_ROUNDTRIP_GEOMETRY_VERIFIED'
    )

    assert n['stage17m_audit_sha256'] == sha(A_M)
    assert n['stage17l_audit_sha256'] == sha(A_L)

    assert n['summary_row_count'] == 72
    assert n['reference_event_row_count'] == 345670
    assert n['eligible_incidents'] == 172835
    assert n['routable_incidents'] == 172472

    reference_path = ROOT / n['reference_event_csv']
    summary_path = ROOT / n['scenario_summary_csv']

    assert sha(reference_path) == (
        n['reference_event_sha256']
    )
    assert sha(summary_path) == (
        n['scenario_summary_sha256']
    )

    summary = list(records(summary_path))
    controls = {}

    for profile, soc in (
        ('scenario_M', '0.15'),
        ('scenario_H', '0.25')
    ):
        matched = [
            row for row in summary
            if row['vehicle_profile'] == profile
            and row['cohort'] == 'holdout'
            and row['initial_soc_fraction'] == soc
            and row['scene_dwell_minutes'] == '30'
        ]

        assert len(matched) == 1
        controls[profile] = matched[0]

    h_control = controls['scenario_H']
    m_control = controls['scenario_M']

    assert (
        int(h_control['directed_roundtrip_routable']),
        int(h_control['physical_zero_floor_feasible']),
        int(h_control['reserve_floor_feasible'])
    ) == (43963, 43963, 43862)

    assert (
        int(m_control['physical_zero_floor_feasible']),
        int(m_control['reserve_floor_feasible'])
    ) == (43963, 0)

    # H: 240 kWh capacity, 25% starting SOC,
    # 20% preserved SOC and 30 minutes at 5 kW.
    # Available for traction = 12 - 2.5 = 9.5 kWh.
    threshold_km = (
        240.0 * (0.25 - 0.20)
        - 5.0 * (30.0 / 60.0)
    ) / 1.20

    seen = Counter()
    cohort_counts = defaultdict(Counter)
    failures = {}

    for r in records(reference_path):
        profile = r['profile']
        cohort = r['cohort']

        if (
            profile not in ('scenario_M', 'scenario_H')
            or cohort not in ('train', 'holdout')
        ):
            raise RuntimeError(
                'Invalid reference profile or cohort'
            )

        seen[profile] += 1

        counts = cohort_counts[
            (profile, cohort)
        ]

        counts['total'] += 1

        route_ok = (
            r['route_status']
            == 'SAME_STATION_ROUNDTRIP_FOUND'
        )

        if route_ok:
            counts['routable'] += 1

        if r['physical_zero_floor_feasible'] == 'YES':
            counts['physical'] += 1

        if r['reserve_floor_feasible'] == 'YES':
            counts['reserve'] += 1

        if (
            profile == 'scenario_M'
            and r['reserve_floor_feasible'] == 'YES'
        ):
            raise RuntimeError(
                'M profile unexpectedly preserves reserve'
            )

        if (
            profile == 'scenario_H'
            and route_ok
            and r['reserve_floor_feasible'] == 'NO'
        ):
            if r['physical_zero_floor_feasible'] != 'YES':
                raise RuntimeError(
                    'Unexpected H physical energy failure'
                )

            distance = float(r['roundtrip_km'])
            demand = float(
                r['modelled_total_energy_kwh']
            )

            if not (
                distance > threshold_km - 0.00001
                and demand > 12.0 - 0.00001
            ):
                raise RuntimeError(
                    'H reserve failure contradicts energy threshold'
                )

            counts['reserve_fail_routed'] += 1

            if cohort == 'holdout':
                ident = r['incident_number']

                if ident in failures:
                    raise RuntimeError(
                        'Duplicate holdout H incident'
                    )

                remaining = float(
                    r['remaining_energy_kwh']
                )

                reserve = float(
                    r['reserve_energy_kwh']
                )

                failures[ident] = {
                    'incident_number': ident,
                    'cohort': cohort,
                    'modelled_roundtrip_km':
                        r['roundtrip_km'],
                    'total_demand_kwh':
                        r['modelled_total_energy_kwh'],
                    'remaining_energy_kwh':
                        r['remaining_energy_kwh'],
                    'reserve_requirement_kwh':
                        r['reserve_energy_kwh'],
                    'reserve_shortfall_kwh':
                        f'{reserve-remaining:.6f}',
                    'analytical_distance_limit_km':
                        f'{threshold_km:.6f}',
                    'incident_latitude': '',
                    'incident_longitude': '',
                    'incident_snap_distance_m': '',
                    'min_roundtrip_station_number': '',
                    'roundtrip_outbound_m': '',
                    'roundtrip_return_m': '',
                    'actual_departure_origin_observed':
                        'NO'
                }

    assert seen == Counter({
        'scenario_M': 172835,
        'scenario_H': 172835
    })

    assert cohort_counts[
        ('scenario_H', 'holdout')
    ]['reserve_fail_routed'] == 101

    assert len(failures) == 101

    # Join only affected incident IDs to existing
    # geospatial and roundtrip outputs.
    route_path = ROOT / l['result_csv']
    roundtrip_path = ROOT / m['result_csv']

    assert sha(route_path) == l['result_sha256']
    assert sha(roundtrip_path) == m['result_sha256']

    found_geo = set()
    found_route = set()

    for r in records(route_path):
        ident = r['incident_number']

        if ident in failures:
            failures[ident][
                'incident_latitude'
            ] = r['incident_latitude']

            failures[ident][
                'incident_longitude'
            ] = r['incident_longitude']

            failures[ident][
                'incident_snap_distance_m'
            ] = r['incident_snap_distance_m']

            found_geo.add(ident)

    for r in records(roundtrip_path):
        ident = r['incident_number']

        if ident in failures:
            failures[ident][
                'min_roundtrip_station_number'
            ] = r['minimum_roundtrip_station_number']

            failures[ident][
                'roundtrip_outbound_m'
            ] = r['roundtrip_outbound_m']

            failures[ident][
                'roundtrip_return_m'
            ] = r['roundtrip_return_m']

            found_route.add(ident)

    if (
        len(found_geo) != 101
        or len(found_route) != 101
    ):
        raise RuntimeError(
            'Not all 101 cases matched source geometry'
        )

    failure_rows = sorted(
        failures.values(),
        key=lambda r: -float(
            r['modelled_roundtrip_km']
        )
    )

    save_csv(
        OUT_FAILURE,
        list(failure_rows[0]),
        failure_rows
    )

    print(
        '[LIVE] H reserve failures joined:',
        len(failure_rows),
        '| threshold km:',
        round(threshold_km, 6),
        flush=True
    )

    candidates = discover_charging_files()

    inventory_fields = [
        'relative_path',
        'size_bytes',
        'format',
        'schema_preview_status',
        'schema_or_first_record_keys_json',
        'sha256_if_at_most_64mb',
        'charging_station_or_port_count_verified_here',
        'operational_status_verified_here'
    ]

    save_csv(
        OUT_FILES,
        inventory_fields,
        candidates
    )

    print(
        '[LIVE] Charging source candidates:',
        len(candidates),
        flush=True
    )

    failure_distances = sorted(
        float(r['modelled_roundtrip_km'])
        for r in failure_rows
    )

    report = {
        'stage': '0.17O',
        'status':
            'SF_ENERGY_TAIL_AND_CHARGING_SOURCE_DISCOVERY_AUDITED',
        'generated_utc':
            datetime.now(timezone.utc).isoformat(),
        'project_root': str(ROOT),
        'stage17n_audit_sha256': sha(A_N),
        'stage17m_audit_sha256': sha(A_M),
        'stage17l_audit_sha256': sha(A_L),
        'holdout_H_30min_soc25_routable': 43963,
        'holdout_H_30min_soc25_reserve_feasible':
            43862,
        'holdout_H_30min_soc25_reserve_failures':
            len(failures),
        'H_30min_soc25_reserve_distance_threshold_km':
            round(threshold_km, 9),
        'H_failure_roundtrip_km_min':
            failure_distances[0],
        'H_failure_roundtrip_km_median':
            failure_distances[
                len(failure_distances) // 2
            ],
        'H_failure_roundtrip_km_max':
            failure_distances[-1],
        'reference_counts': {
            f'{p}/{c}': dict(v)
            for (p, c), v in cohort_counts.items()
        },
        'charging_file_candidates': len(candidates),
        'charging_sources_are_verified_operational':
            False,
        'charging_access_routing_computed': False,
        'charger_outage_simulated': False,
        'H_failure_csv':
            str(OUT_FAILURE.relative_to(ROOT)),
        'H_failure_csv_sha256':
            sha(OUT_FAILURE),
        'charging_inventory_csv':
            str(OUT_FILES.relative_to(ROOT)),
        'charging_inventory_sha256':
            sha(OUT_FILES),
        'previous_results_modified': False,
        'prism_modified': False,
        'limitations':
            'H energy failures reflect counterfactual '
            'minimum roundtrip and stated energy constraints. '
            'Charging file discovery does not establish '
            'charger operation, compatibility or access.'
    }

    temp = AUDIT.with_name(
        AUDIT.name + '.part'
    )

    try:
        temp.write_text(
            json.dumps(
                report,
                ensure_ascii=False,
                indent=2
            ) + '\n',
            encoding='utf-8'
        )

        temp.replace(AUDIT)

    finally:
        temp.unlink(missing_ok=True)

    print()
    print('========== FROMNCHARGE 0.17O ==========')

    for key in (
        'status',
        'holdout_H_30min_soc25_routable',
        'holdout_H_30min_soc25_reserve_feasible',
        'holdout_H_30min_soc25_reserve_failures',
        'H_30min_soc25_reserve_distance_threshold_km',
        'H_failure_roundtrip_km_min',
        'H_failure_roundtrip_km_median',
        'H_failure_roundtrip_km_max',
        'charging_file_candidates'
    ):
        print(key.upper() + ':', report[key])

    print('CHARGING_FILES_WITH_SCHEMA_PREVIEW:')

    for rec in candidates[:35]:
        print(
            ' ',
            rec['relative_path'],
            '| bytes:', rec['size_bytes'],
            '| schema:',
            rec[
                'schema_or_first_record_keys_json'
            ][:300]
        )

    print(
        'H_FAILURE_SHA256:',
        report['H_failure_csv_sha256']
    )
    print(
        'CHARGING_INVENTORY_SHA256:',
        report['charging_inventory_sha256']
    )
    print('AUDIT_SHA256:', sha(AUDIT))
    print('CHARGER_ACCESS_CALCULATED: NO')
    print('PRISM_MODIFIED: NO')
    print('========== END ==========')


if __name__ == '__main__':
    main()
