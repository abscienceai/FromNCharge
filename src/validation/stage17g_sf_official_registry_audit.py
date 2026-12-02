#!/usr/bin/env python3
"""FromNCharge 0.17G: contemporary official SFFD station registry audit.

Present-day station existence and location are NOT evidence
of 2025 CAD unit departure origins.

No input or earlier output is rewritten.
A new municipal source snapshot may be preserved.
"""
import csv
import hashlib
import json
import re

from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'
RAW = ROOT / 'data/raw/infrastructure/san_francisco'

AUD17E = T / 'stage17e_sf_canonical_cohorts_audit.json'
AUD17F = T / 'stage17f_sf_timing_unit_area_audit.json'

REFERENCE = T / 'stage17g_sf_official_station_registry.csv'
CANDIDATES = T / 'stage17g_sf_unit_station_number_candidates.csv'
AUDIT = T / 'stage17g_sf_station_origin_evidence_audit.json'

SNAPSHOT = RAW / 'sf_facilities_fsr_20261108.json'

OFFICIAL_SFFD = (
    'https://sf-fire.org/fire-station-locations'
)

OFFICIAL_FSR = (
    'https://data.sf.gov/City-Infrastructure/'
    'Map-Fire-and-Police-Facilities/nevm-hcgs'
)

FSR_API = (
    'https://data.sfgov.org/resource/'
    'nevm-hcgs.json?%24limit=500'
)

# Manually transcribed contemporary address reference
# from the official SFFD station listing.
# NOT a versioned 2025 station roster.
# No geographical coordinates are invented.

STATIONS = {
    1: '935 Folsom Street',
    2: '1340 Powell Street',
    3: '1067 Post Street',
    4: '449 Mission Rock',
    5: '1301 Turk Street',
    6: '135 Sanchez Street',
    7: '2300 Folsom Street',
    8: '36 Bluxome Street',
    9: '2245 Jerrold Avenue',
    10: '655 Presidio Avenue',
    11: '3880 26th Street',
    12: '1145 Stanyan Street',
    13: '530 Sansome Street',
    14: '551 26th Avenue',
    15: '1000 Ocean Avenue',
    16: '2251 Greenwich Street',
    17: '1295 Shafter Avenue',
    18: '1935 32nd Avenue',
    19: '390 Buckingham Way',
    20: '285 Olympia Way',
    21: '1443 Grove Street',
    22: '1290 16th Avenue',
    23: '1348 45th Avenue',
    24: '100 Hoffman Avenue',
    25: '3305 3rd Street',
    26: '80 Digby Street',
    28: '1814 Stockton Street',
    29: '299 Vermont Street',
    31: '441 12th Avenue',
    32: '194 Park Street',
    33: '8 Capitol Avenue',
    34: '499 41st Avenue',
    35: 'Pier 22.5, The Embarcadero',
    36: '109 Oak Street',
    37: '798 Wisconsin Street',
    38: '2150 California Street',
    39: '1091 Portola Drive',
    40: '2155 18th Avenue',
    41: '1325 Leavenworth Street',
    42: '2430 San Bruno Avenue',
    43: '720 Moscow Street',
    44: '1298 Girard Street',
    48: '800 Avenue I, Treasure Island',
    49: '2241 Jerrold Avenue',
    51: '218 Lincoln Boulevard'
}


def sha(path):
    h = hashlib.sha256()

    with path.open('rb') as f:
        for chunk in iter(
            lambda: f.read(1048576), b''
        ):
            h.update(chunk)

    return h.hexdigest()


def rows(path):
    with path.open(
        newline='', encoding='utf-8-sig'
    ) as f:
        yield from csv.DictReader(f)


def csv_save(path, items):
    if not items:
        raise ValueError('Empty report')

    tmp = path.with_name(path.name + '.part')

    try:
        with tmp.open(
            'w', newline='', encoding='utf-8'
        ) as f:
            writer = csv.DictWriter(
                f, fieldnames=list(items[0])
            )

            writer.writeheader()
            writer.writerows(items)

        tmp.replace(path)

    finally:
        tmp.unlink(missing_ok=True)


def safe_snapshot():
    """Reuse an immutable prior snapshot or attempt one official fetch."""

    if SNAPSHOT.exists():
        content = SNAPSHOT.read_bytes()
        origin = 'previously_preserved_snapshot'

    else:
        try:
            req = Request(
                FSR_API,
                headers={
                    'User-Agent':
                        'FromNCharge-academic-source-audit/0.17G',
                    'Accept': 'application/json'
                }
            )

            with urlopen(req, timeout=20) as resp:
                content = resp.read(2000001)

            if len(content) > 2000000:
                raise ValueError(
                    'FSR snapshot size exceeded'
                )

            data = json.loads(content)

            if not isinstance(data, list) or not data:
                raise ValueError(
                    'FSR is not a nonempty JSON list'
                )

            RAW.mkdir(
                parents=True, exist_ok=True
            )

            try:
                with SNAPSHOT.open('xb') as f:
                    f.write(content)

                origin = 'new_preserved_municipal_snapshot'

            except FileExistsError:
                content = SNAPSHOT.read_bytes()

                origin = 'previously_preserved_snapshot'

        except (
            OSError, ValueError,
            HTTPError, URLError
        ) as exc:
            return (
                [],
                'UNAVAILABLE_' + type(exc).__name__,
                None
            )

    try:
        data = json.loads(content)

        if not isinstance(data, list):
            raise ValueError('Expected JSON list')

        return data, origin, sha(SNAPSHOT)

    except (ValueError, OSError):
        return [], 'UNREADABLE_SNAPSHOT', None


def candidate_location(record):
    if not isinstance(record, dict):
        return None

    for a, b in (
        ('latitude', 'longitude'),
        ('lat', 'lon'),
        ('lat', 'lng'),
        ('y', 'x')
    ):
        if (
            record.get(a) not in (None, '')
            and record.get(b) not in (None, '')
        ):
            try:
                lat = float(record[a])
                lon = float(record[b])

                if (
                    37.3 <= lat <= 38.2
                    and -123.2 <= lon <= -121.6
                ):
                    return lat, lon

            except (TypeError, ValueError):
                pass

    for key in (
        'the_geom',
        'geometry',
        'location',
        'point',
        'geocoded_location'
    ):
        obj = record.get(key)

        if isinstance(obj, dict):
            coords = obj.get('coordinates')

            if (
                isinstance(coords, (tuple, list))
                and len(coords) >= 2
            ):
                try:
                    lon = float(coords[0])
                    lat = float(coords[1])

                    if (
                        37.3 <= lat <= 38.2
                        and -123.2 <= lon <= -121.6
                    ):
                        return lat, lon

                except (TypeError, ValueError):
                    pass

            if (
                obj.get('latitude') is not None
                and obj.get('longitude') is not None
            ):
                try:
                    lat = float(obj['latitude'])
                    lon = float(obj['longitude'])

                    if (
                        37.3 <= lat <= 38.2
                        and -123.2 <= lon <= -121.6
                    ):
                        return lat, lon

                except (TypeError, ValueError):
                    pass

        elif isinstance(obj, str):
            m = re.search(
                r'POINT\s*\(\s*([-\d.]+)\s+([-\d.]+)',
                obj,
                re.I
            )

            if m:
                lon, lat = map(float, m.groups())

                if (
                    37.3 <= lat <= 38.2
                    and -123.2 <= lon <= -121.6
                ):
                    return lat, lon

    return None


def pick_station_number(record):
    names = [
        str(record.get(k, ''))
        for k in (
            'common_name',
            'facility_name',
            'name',
            'building_name',
            'facility',
            'site_name'
        )
    ]

    joined = ' | '.join(names)

    if re.search(
        r'\b(old|former|retired|historic|closed)'
        r'\s+fire\s+station\b',
        joined, re.I
    ):
        return None

    m = re.search(
        r'\bfire\s+station\s*'
        r'(?:#|no\.?|number\s*)?\s*(\d{1,3})\b',
        joined, re.I
    )

    return int(m.group(1)) if m else None


def first_number(s):
    m = re.match(
        r'^\s*(\d+)\b',
        str(s or '')
    )

    return int(m.group(1)) if m else None


def main():
    e = json.loads(
        AUD17E.read_text(encoding='utf-8')
    )

    f = json.loads(
        AUD17F.read_text(encoding='utf-8')
    )

    if (
        e['project_root'] != str(ROOT)
        or f['project_root'] != str(ROOT)
    ):
        raise ValueError('Project root mismatch')

    if f['status'] != (
        'SF_CAD_TIME_COMPONENTS_AND_UNIT_AREA_STABILITY_VERIFIED'
    ):
        raise ValueError('Stage17F incomplete')

    if f['source_17e_sha256'] != sha(AUD17E):
        raise ValueError(
            '17E to 17F SHA chain mismatch'
        )

    unit_table = ROOT / f['unit_area_csv']

    if sha(unit_table) != f['unit_area_sha256']:
        raise ValueError(
            '17F unit-area table SHA mismatch'
        )

    if len(STATIONS) != 45:
        raise ValueError(
            'Official station reference count incorrect'
        )

    dataset, fsr_status, fsr_sha = safe_snapshot()

    stations_by_number = defaultdict(list)

    for record in dataset:
        n = pick_station_number(record)

        if n not in STATIONS:
            continue

        station_name = next(
            (
                str(record.get(k, ''))
                for k in (
                    'common_name',
                    'facility_name',
                    'name'
                )
                if record.get(k)
            ),
            ''
        )

        latlon = candidate_location(record)

        address = next(
            (
                str(record.get(k, ''))
                for k in (
                    'address',
                    'street_address',
                    'site_address',
                    'property_address',
                    'facility_address'
                )
                if record.get(k)
            ),
            ''
        )

        stations_by_number[n].append(
            (latlon, address, station_name)
        )

    station_rows = []
    no_coord = 0
    ambiguous = 0
    matched = 0
    conflicts = 0

    for number, address in sorted(
        STATIONS.items()
    ):
        found = stations_by_number[number]
        valid = []

        for coords, fsr_addr, fsr_name in found:
            if coords is None:
                continue

            official_no = first_number(address)
            fsr_no = first_number(fsr_addr)

            if (
                official_no
                and fsr_no
                and official_no != fsr_no
            ):
                conflicts += 1
                continue

            valid.append(
                (coords, fsr_addr, fsr_name)
            )

        unique = {
            (
                round(v[0][0], 6),
                round(v[0][1], 6)
            )
            for v in valid
        }

        if len(unique) == 1:
            lat, lon = next(iter(unique))

            geo_status = (
                'SINGLE_PRESENT_DAY_CITY_FACILITY_POINT'
            )

            matched += 1

        elif len(unique) > 1:
            lat = lon = ''

            geo_status = 'AMBIGUOUS_MULTIPLE_POINTS'
            ambiguous += 1

        else:
            lat = lon = ''

            geo_status = 'NO_INDEPENDENT_CITY_GEO_MATCH'
            no_coord += 1

        station_rows.append({
            'station_number': number,
            'listed_address': address,
            'latitude': lat,
            'longitude': lon,
            'city_fsr_record_matches': len(found),
            'city_fsr_unique_usable_points':
                len(unique),
            'geolocation_evidence': geo_status,
            'reference_scope':
                'SFFD current public station listing',
            'official_station_listing_url':
                OFFICIAL_SFFD,
            'municipal_facilities_url':
                OFFICIAL_FSR,
            'independent_2025_address_confirmation':
                'NO',
            '2025_CAD_departure_station_proven':
                'NO'
        })

    station_set = set(STATIONS)
    candidates = []
    unmatched_codes = Counter()

    for r in rows(unit_table):
        unit = r['unit_id'].strip().upper()

        m = re.fullmatch(
            r'([ET])0*(\d{1,3})',
            unit
        )

        if not m:
            continue

        number = int(m.group(2))

        if number in station_set:
            candidates.append({
                'unit_id': unit,
                'naming_hypothesis_station_number':
                    number,
                'unit_code_group':
                    'ENGINE' if m.group(1) == 'E'
                    else 'TRUCK',
                'official_station_reference_address':
                    STATIONS[number],
                'train_unit_incident_pairs':
                    r['train_unique_unit_incident_pairs'],
                'holdout_unit_incident_pairs':
                    r['holdout_unique_unit_incident_pairs'],
                'train_modal_incident_area':
                    r['train_modal_incident_area'],
                'holdout_modal_area_match_fraction':
                    r['holdout_modal_match_share'],
                'evidence':
                    'UNIT_NAME_NUMBER_MATCH_ONLY',
                'geographic_origin_confirmed':
                    'NO',
                'specific_2025_dispatch_origin_confirmed':
                    'NO'
            })

        else:
            unmatched_codes[unit] += 1

    if not candidates:
        raise ValueError(
            'No E/T unit-code hypotheses found; '
            'inspect unit IDs'
        )

    csv_save(REFERENCE, station_rows)
    csv_save(CANDIDATES, candidates)

    report = {
        'stage': '0.17G',
        'status':
            'SF_PRESENT_DAY_STATION_REGISTRY_EVIDENCE_AUDITED',
        'generated_utc':
            datetime.now(timezone.utc).isoformat(),
        'project_root': str(ROOT),
        'source_stage17e_sha256': sha(AUD17E),
        'source_stage17f_sha256': sha(AUD17F),
        'official_station_reference_url':
            OFFICIAL_SFFD,
        'official_facility_dataset_url':
            OFFICIAL_FSR,
        'facility_api_url': FSR_API,
        'facility_snapshot_state': fsr_status,
        'facility_snapshot_sha256': fsr_sha,
        'facility_snapshot_path':
            str(SNAPSHOT.relative_to(ROOT))
            if fsr_sha else None,
        'facility_rows_received': len(dataset),
        'current_official_listed_stations':
            len(STATIONS),
        'current_geocoded_city_facility_matches':
            matched,
        'stations_without_unique_geo_match':
            no_coord,
        'stations_with_multiple_geo_matches':
            ambiguous,
        'fsr_address_conflict_records':
            conflicts,
        'naming_only_unit_station_candidates':
            len(candidates),
        'unmatched_engine_or_truck_number_codes':
            dict(unmatched_codes),
        'verified_2025_unit_departure_stations': 0,
        'official_station_registry_csv':
            str(REFERENCE.relative_to(ROOT)),
        'official_station_registry_sha256':
            sha(REFERENCE),
        'unit_candidate_csv':
            str(CANDIDATES.relative_to(ROOT)),
        'unit_candidate_sha256':
            sha(CANDIDATES),
        'limitation':
            'Contemporary facility locations and '
            'E/T numeric code matching do not establish '
            '2025 unit origin or realized travel paths.',
        'earlier_results_modified': False,
        'original_city_CAD_data_modified': False,
        'prism_manuscript_modified': False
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
    print('===== FROMNCHARGE 0.17G =====')

    for field in (
        'status',
        'facility_snapshot_state',
        'facility_rows_received',
        'current_official_listed_stations',
        'current_geocoded_city_facility_matches',
        'stations_without_unique_geo_match',
        'stations_with_multiple_geo_matches',
        'fsr_address_conflict_records',
        'naming_only_unit_station_candidates',
        'verified_2025_unit_departure_stations',
        'official_station_registry_sha256',
        'unit_candidate_sha256'
    ):
        print(
            field.upper() + ':',
            report[field]
        )

    print(
        'REGISTRY_CSV:',
        report['official_station_registry_csv']
    )
    print(
        'CANDIDATE_CSV:',
        report['unit_candidate_csv']
    )
    print(
        'AUDIT_JSON:',
        AUDIT.relative_to(ROOT)
    )
    print('AUDIT_SHA256:', sha(AUDIT))
    print('PREVIOUS_RESULTS_MODIFIED: NO')
    print('ORIGINAL_CAD_DATA_MODIFIED: NO')
    print('PRISM_MODIFIED: NO')


if __name__ == '__main__':
    main()
