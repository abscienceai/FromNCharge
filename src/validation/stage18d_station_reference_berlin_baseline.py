#!/usr/bin/env python3
"""FromNCharge Stage 0.18D.

Acquire and freeze the City of Seattle's official fire-station
reference points; snap them to the existing directed road graph.
Separately audit the Berlin 2018-2025 aggregate count baseline.

No claimed actual dispatch origins, no route simulations,
no synthetic missions and no existing-source modification.
"""

import csv
import hashlib
import io
import json
import math
import re
import sqlite3
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
TAB = ROOT / 'results/tables'
RAW = ROOT / 'data/raw/seattle/stations'

PREV = TAB / 'stage18c_seattle_berlin_cohort_audit.json'
SNAP = RAW / 'official_seattle_fire_stations_arcgis_snapshot.json'
STATIONS = TAB / 'stage18d_seattle_official_station_road_snaps.csv'
BERLIN = TAB / 'stage18d_berlin_2018_2025_monthly_baseline.csv'
EXCEPTIONS = TAB / 'stage18d_berlin_2026_quality_exceptions.csv'
AUDIT = TAB / 'stage18d_seattle_berlin_reference_audit.json'

LAYER = (
    'https://services.arcgis.com/'
    'ZOyb2t4B0UYuYNYH/arcgis/rest/services/'
    'Fire_Stations/FeatureServer/0'
)

PARAMS = {
    'where': '1=1',
    'outFields': 'OBJECTID,STNID,ADDRESS',
    'returnGeometry': 'true',
    'outSR': '4326',
    'f': 'json'
}

SOURCE_URL = LAYER + '/query?' + urllib.parse.urlencode(PARAMS)

COUNT_FIELDS = [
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


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def save(p, content):
    if p.exists():
        if p.read_bytes() != content:
            raise RuntimeError(
                'Existing file differs; refusing overwrite: ' + str(p)
            )
        return 'IDENTICAL_REUSED'

    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + '.tmp')
    tmp.write_bytes(content)
    tmp.replace(p)
    return 'CREATED'


def encode_csv(rows, fields):
    out = io.StringIO(newline='')
    w = csv.DictWriter(
        out, fieldnames=fields, lineterminator='\n'
    )
    w.writeheader()
    w.writerows(rows)
    return out.getvalue().encode('utf-8')


def load_csv(p):
    with p.open(
        newline='', encoding='utf-8-sig'
    ) as f:
        return list(csv.DictReader(f))


def official_snapshot():
    if SNAP.exists():
        print('[LIVE] Official Seattle source: FROZEN SNAPSHOT REUSED')
    else:
        print('[LIVE] Fetching City of Seattle GIS source', flush=True)

        request = urllib.request.Request(
            SOURCE_URL,
            headers={
                'User-Agent': 'FromNCharge-Research/0.18D',
                'Accept': 'application/json'
            }
        )

        try:
            with urllib.request.urlopen(
                request, timeout=35
            ) as response:
                payload = response.read(5000000)
        except Exception as exc:
            raise RuntimeError(
                'Official station API unavailable. '
                'No station points will be invented. '
                + str(exc)
            ) from exc

        obj = json.loads(payload)

        if (
            'error' in obj
            or not isinstance(obj.get('features'), list)
            or len(obj['features']) < 20
            or len(obj['features']) > 100
        ):
            raise RuntimeError(
                'Unexpected official station API response: '
                + str(list(obj))
            )

        save(SNAP, payload)
        print('[LIVE] Official source snapshot saved', flush=True)

    obj = json.loads(SNAP.read_bytes())

    if (
        'error' in obj
        or not isinstance(obj.get('features'), list)
    ):
        raise RuntimeError('Official snapshot invalid')

    ids = set()
    entries = []

    for item in obj['features']:
        attr = item.get('attributes') or {}
        geo = item.get('geometry') or {}

        oid = attr.get('OBJECTID')

        if oid is None or oid in ids:
            raise RuntimeError(
                'Duplicate/missing official feature OBJECTID'
            )

        ids.add(oid)

        name = str(attr.get('STNID') or '').strip()
        address = str(attr.get('ADDRESS') or '').strip()

        try:
            lon = float(geo['x'])
            lat = float(geo['y'])
        except (KeyError, TypeError, ValueError):
            raise RuntimeError(
                'Official feature lacks WGS84 geometry'
            )

        if not (
            47.3 <= lat <= 47.9
            and -122.65 <= lon <= -122.0
        ):
            raise RuntimeError(
                'Official feature outside Seattle diagnostic region'
            )

        if 'HARBORVIEW' in (
            name + ' ' + address
        ).upper():
            classification = 'HOSPITAL_REFERENCE_EXCLUDED'
            number = ''

        else:
            match = re.search(r'(\d{1,3})', name)

            if match:
                number = str(int(match.group(1)))
                classification = 'NUMERIC_STATION_REFERENCE_CANDIDATE'
            else:
                number = ''
                classification = 'STATION_ID_REQUIRES_MANUAL_REVIEW'

        entries.append({
            'object_id': str(oid),
            'station_id_raw': name,
            'station_number_candidate': number,
            'address': address,
            'longitude': lon,
            'latitude': lat,
            'reference_classification': classification
        })

    entries.sort(
        key=lambda x: (x['station_id_raw'], x['object_id'])
    )

    print('OFFICIAL_FEATURES:', len(entries))
    print(
        'REFERENCE_CLASSIFICATIONS:',
        dict(Counter(
            x['reference_classification']
            for x in entries
        ))
    )
    print(
        'STATION_ID_SAMPLES:',
        [(x['station_id_raw'], x['address']) for x in entries[:12]]
    )
    print('OFFICIAL_SNAPSHOT_SHA256:', sha(SNAP))

    return entries


def distance_m(a_lat, a_lon, b_lat, b_lon):
    rad = math.pi / 180
    phi1 = a_lat * rad
    phi2 = b_lat * rad
    delta_phi = (b_lat - a_lat) * rad
    delta_lambda = (b_lon - a_lon) * rad

    z = (
        math.sin(delta_phi / 2) ** 2
        + math.cos(phi1)
        * math.cos(phi2)
        * math.sin(delta_lambda / 2) ** 2
    )

    return 6371000 * 2 * math.asin(
        min(1, math.sqrt(z))
    )


def station_snap(entries):
    db = ROOT / (
        'data/processed/roads/seattle/seattle_roads.sqlite3'
    )

    if not db.is_file():
        raise RuntimeError('Seattle road graph not found')

    con = sqlite3.connect(
        db.as_uri() + '?mode=ro',
        uri=True,
        timeout=20
    )

    con.execute('PRAGMA query_only=ON')

    query = """
        SELECT n.osm_id, n.lon, n.lat
        FROM node_rtree AS r
        JOIN road_nodes AS n ON n.osm_id = r.osm_id
        WHERE r.max_lon >= ?
          AND r.min_lon <= ?
          AND r.max_lat >= ?
          AND r.min_lat <= ?
    """

    def nearby(lat, lon, radius):
        lat_delta = radius / 111000.0
        lon_delta = (
            radius /
            (111000.0 * max(0.2, math.cos(math.radians(lat))))
        )

        return con.execute(
            query,
            (
                lon - lon_delta, lon + lon_delta,
                lat - lat_delta, lat + lat_delta
            )
        ).fetchall()

    output = []
    quality = Counter()

    try:
        for entry in entries:
            lat = entry['latitude']
            lon = entry['longitude']

            candidates = []

            for radius in (100, 300, 1000, 3000, 10000):
                candidates = nearby(lat, lon, radius)

                if candidates:
                    break

            if candidates:
                first = min(
                    candidates,
                    key=lambda p: distance_m(
                        lat, lon, float(p[2]), float(p[1])
                    )
                )

                first_distance = distance_m(
                    lat, lon, float(first[2]), float(first[1])
                )

                # Recheck every road node in the distance
                # envelope so the selected node is not just
                # the nearest member of an arbitrary first box.
                candidates = nearby(
                    lat, lon, first_distance + 2
                )

                best = min(
                    candidates,
                    key=lambda p: distance_m(
                        lat, lon, float(p[2]), float(p[1])
                    )
                )

                snap_distance = distance_m(
                    lat, lon, float(best[2]), float(best[1])
                )

                node = str(best[0])

                if snap_distance <= 100:
                    snap_status = 'LE_100M'
                elif snap_distance <= 250:
                    snap_status = 'LE_250M'
                elif snap_distance <= 500:
                    snap_status = 'LE_500M'
                else:
                    snap_status = 'GT_500M'

            else:
                node = ''
                snap_distance = None
                snap_status = 'NO_NEARBY_GRAPH_NODE'

            quality[snap_status] += 1

            output.append({
                'official_object_id': entry['object_id'],
                'station_id_raw': entry['station_id_raw'],
                'station_number_candidate': (
                    entry['station_number_candidate']
                ),
                'official_address': entry['address'],
                'official_longitude': f'{lon:.8f}',
                'official_latitude': f'{lat:.8f}',
                'nearest_osm_node_id': node,
                'straight_line_snap_m': (
                    f'{snap_distance:.3f}'
                    if snap_distance is not None else ''
                ),
                'snap_quality': snap_status,
                'reference_classification': (
                    entry['reference_classification']
                ),
                'actual_2025_dispatch_origin_verified': 'NO',
                'directed_station_incident_route_verified': 'NO',
                'official_registry_reference_year': '2023'
            })
    finally:
        con.close()

    print('ROAD_SNAP_QUALITY:', dict(quality))
    return output


def berlin_baseline(prev):
    source = ROOT / prev['berlin_output_csv']

    if sha(source) != prev['berlin_output_sha256']:
        raise RuntimeError('Berlin 0.18C hash mismatch')

    rows = load_csv(source)

    primary = []
    exceptions = []
    years = defaultdict(lambda: Counter())

    for r in rows:
        year = int(r['month'][:4])

        if 2018 <= year <= 2025:
            if (
                r['reconciliation_status']
                != 'FULL_MONTH_COUNTS_MATCH'
            ):
                raise RuntimeError(
                    'Unreconciled primary Berlin month: '
                    + r['month']
                )

            primary.append(r)

            for field in COUNT_FIELDS:
                key = 'sum_daily_' + field

                if key in r and r[key]:
                    years[year][field] += int(r[key])

        elif year == 2026:
            exceptions.append(r)

    if len(primary) != 96:
        raise RuntimeError(
            'Expected 96 fully reconciled Berlin months'
        )

    result_2025 = years[2025]['mission_count_all']

    expected_2025 = int(
        prev['berlin_aggregate_reconciliation']
        ['year_missions_daily']['2025']
    )

    if result_2025 != expected_2025:
        raise RuntimeError(
            'Berlin 2025 annual total mismatch'
        )

    for year in range(2018, 2026):
        if (
            years[year]['mission_count_all']
            != int(
                prev['berlin_aggregate_reconciliation']
                ['year_missions_daily'][str(year)]
            )
        ):
            raise RuntimeError(
                'Berlin annual checksum of counts failed'
            )

    print('BERLIN_PRIMARY_MONTHS:', len(primary))
    print('BERLIN_2026_EXCEPTIONS:', len(exceptions))
    print('BERLIN_2025_TOTAL_MISSIONS:', result_2025)
    print(
        'BERLIN_ANNUAL_TOTALS:',
        {
            y: years[y]['mission_count_all']
            for y in range(2018, 2026)
        }
    )
    print(
        'BERLIN_2026_STATUS:',
        dict(Counter(
            r['reconciliation_status']
            for r in exceptions
        ))
    )

    return primary, exceptions


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18D ==========',
        flush=True
    )

    if not PREV.exists():
        raise RuntimeError('Stage 0.18C audit missing')

    prev = json.loads(PREV.read_text(encoding='utf-8'))

    if (
        prev.get('status') !=
        'SEATTLE_CANDIDATE_COHORT_BERLIN_AGGREGATES_AUDITED'
    ):
        raise RuntimeError('Stage 0.18C status mismatch')

    official = official_snapshot()
    snapped = station_snap(official)
    baseline, exceptions = berlin_baseline(prev)

    station_status = save(
        STATIONS,
        encode_csv(snapped, list(snapped[0]))
    )

    baseline_status = save(
        BERLIN,
        encode_csv(baseline, list(baseline[0]))
    )

    exception_status = save(
        EXCEPTIONS,
        encode_csv(exceptions, list(exceptions[0]))
    )

    report = {
        'stage': '0.18D',
        'status': 'STATION_REFERENCE_AND_BERLIN_BASELINE_AUDITED',
        'upstream_18c_sha256': sha(PREV),
        'seattle_official_source_url': SOURCE_URL,
        'seattle_source_catalog_last_updated': '2023-11-30',
        'seattle_snapshot_path': str(SNAP.relative_to(ROOT)),
        'seattle_snapshot_sha256': sha(SNAP),
        'seattle_official_feature_count': len(official),
        'seattle_reference_classifications': dict(
            Counter(
                r['reference_classification']
                for r in official
            )
        ),
        'seattle_station_snap_csv': str(STATIONS.relative_to(ROOT)),
        'seattle_station_snap_sha256': sha(STATIONS),
        'seattle_snap_quality_counts': dict(
            Counter(r['snap_quality'] for r in snapped)
        ),
        'berlin_primary_years': '2018-2025',
        'berlin_primary_months': len(baseline),
        'berlin_2026_review_months': len(exceptions),
        'berlin_primary_csv': str(BERLIN.relative_to(ROOT)),
        'berlin_primary_sha256': sha(BERLIN),
        'berlin_exception_csv': str(EXCEPTIONS.relative_to(ROOT)),
        'berlin_exception_sha256': sha(EXCEPTIONS),
        'historical_2025_vehicle_origins_known': False,
        'seattle_station_locations_2025_verified': False,
        'historical_electric_vehicle_fleet_verified': False,
        'road_route_simulation_completed': False,
        'charging_availability_verified': False,
        'existing_raw_sources_modified': False,
        'previous_results_modified': False,
        'manuscript_modified': False
    }

    report_status = save(
        AUDIT,
        (
            json.dumps(
                report, indent=2,
                ensure_ascii=False, sort_keys=True
            ) + '\n'
        ).encode('utf-8')
    )

    print('\n========== FINAL 0.18D ==========')
    print('STATUS:', report['status'])
    print('SEATTLE_OFFICIAL_FEATURES:', len(official))
    print(
        'SEATTLE_REFERENCE_CANDIDATES:',
        sum(
            x['reference_classification']
            == 'NUMERIC_STATION_REFERENCE_CANDIDATE'
            for x in official
        )
    )
    print(
        'SEATTLE_SNAP_QUALITY:',
        report['seattle_snap_quality_counts']
    )
    print('BERLIN_PRIMARY_MONTHS:', len(baseline))
    print('BERLIN_2026_REVIEW_MONTHS:', len(exceptions))
    print('STATION_CSV_STATUS:', station_status)
    print('BERLIN_CSV_STATUS:', baseline_status)
    print('EXCEPTIONS_CSV_STATUS:', exception_status)
    print('AUDIT_STATUS:', report_status)
    print('AUDIT_SHA256:', sha(AUDIT))
    print('EXISTING_RAW_SOURCES_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('ACTUAL_HISTORICAL_DISPATCH_ORIGINS_CLAIMED: NO')
    print('NEW_MISSION_SIMULATION_PERFORMED: NO')
    print('========== REPORT END ==========', flush=True)


if __name__ == '__main__':
    main()
