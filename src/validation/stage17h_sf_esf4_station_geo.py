#!/usr/bin/env python3
"""FromNCharge 0.17H: independent station geospatial audit.

Only the current FromNCharge project.
No observed 2025 unit departure locations inferred.
Existing source snapshots remain immutable.
"""
import csv
import hashlib
import json
import math
import re

from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'
RAW = ROOT / 'data/raw/infrastructure/san_francisco'

UPSTREAM = T / (
    'stage17g_sf_station_origin_evidence_audit.json'
)

FSR = RAW / 'sf_facilities_fsr_20261108.json'
GEO = RAW / 'sf_dem_esf4_fire_stations_layer0.json'

OUT = T / 'stage17h_sf_independent_station_geocoding.csv'
AUDIT = T / 'stage17h_sf_station_geocoding_audit.json'

LAYER = (
    'https://services.arcgis.com/'
    'Zs2aNLFN00jrS4gG/ArcGIS/rest/services/'
    'Firefighting_ESF_4/FeatureServer/0'
)


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(
            lambda: f.read(1 << 20), b''
        ):
            h.update(block)
    return h.hexdigest()


def fetch_json(endpoint, params=None, maxbytes=3000000):
    url = endpoint + '?' + urlencode(
        params or {'f': 'json'}
    )

    req = Request(
        url,
        headers={
            'User-Agent': 'FromNCharge-research-0.17H',
            'Accept': 'application/json'
        }
    )

    with urlopen(req, timeout=25) as response:
        raw = response.read(maxbytes + 1)

    if len(raw) > maxbytes:
        raise ValueError(
            'ArcGIS response exceeds byte limit'
        )

    obj = json.loads(raw)

    if not isinstance(obj, dict) or obj.get('error'):
        raise ValueError(
            'ArcGIS source returned invalid/error JSON'
        )

    return obj, raw


def station_number(value):
    value = str(value or '').strip()

    if not value:
        return None

    if re.fullmatch(r'0*\d{1,3}', value):
        return int(value)

    m = re.search(
        r'(?i)\b(?:fire\s*station|station|stn|fs)'
        r'\s*[#:\-]?\s*0*(\d{1,3})\b',
        value
    )

    return int(m.group(1)) if m else None


def valid_point(lat, lon):
    return (
        math.isfinite(lat)
        and math.isfinite(lon)
        and 37.68 <= lat <= 37.84
        and -122.54 <= lon <= -122.34
    )


def point(feature):
    a = feature.get('attributes') or {}
    geom = feature.get('geometry') or {}
    candidates = []

    try:
        la = float(a['lat'])
        lo = float(a['long_'])

        if valid_point(la, lo):
            candidates.append(
                (la, lo, 'ATTR_LAT_LONG')
            )

    except (KeyError, ValueError, TypeError):
        pass

    try:
        la = float(geom['y'])
        lo = float(geom['x'])

        if valid_point(la, lo):
            candidates.append(
                (la, lo, 'GEOMETRY_WGS84')
            )

    except (KeyError, ValueError, TypeError):
        pass

    if not candidates:
        return None, 'MISSING_OR_INVALID_GEOMETRY'

    if len(candidates) == 2:
        la1, lo1, _ = candidates[0]
        la2, lo2, _ = candidates[1]

        approximate_m = (
            ((la1 - la2) * 111000) ** 2
            + ((lo1 - lo2) * 88000) ** 2
        ) ** 0.5

        if approximate_m > 100:
            return None, 'COORDINATE_FIELDS_CONFLICT'

    return (
        candidates[-1][:2],
        candidates[-1][2]
    )


def normalize_address(value):
    value = str(value or '').upper().strip()

    substitutions = (
        (r'\bST\.?\b', 'STREET'),
        (r'\bAVE\.?\b', 'AVENUE'),
        (r'\bBLVD\.?\b', 'BOULEVARD'),
        (r'\bDR\.?\b', 'DRIVE'),
        (r'\bRD\.?\b', 'ROAD')
    )

    for pattern, replacement in substitutions:
        value = re.sub(pattern, replacement, value)

    return re.sub(
        r'\s+', ' ',
        re.sub(r'[^A-Z0-9]+', ' ', value)
    ).strip()


def address_evidence(a, b):
    a = normalize_address(a)
    b = normalize_address(b)

    if not a or not b:
        return 'UNVERIFIED_ADDRESS'

    x = a.split()
    y = b.split()

    if x[0].isdigit() and y[0].isdigit():
        if x[0] != y[0]:
            return 'CONFLICT_HOUSE_NUMBER'

        if (
            len(x) > 1
            and len(y) > 1
            and x[1] != y[1]
        ):
            return 'CONFLICT_STREET'

        return 'MATCH_HOUSE_AND_STREET'

    if (
        a.startswith('PIER')
        and b.startswith('PIER')
        and '22' in a
        and '22' in b
    ):
        return 'MATCH_PIER_22'

    return 'UNVERIFIED_ADDRESS'


def save_csv(path, fields, records):
    temp = path.with_name(path.name + '.part')

    try:
        with temp.open(
            'w', newline='', encoding='utf-8'
        ) as f:
            writer = csv.DictWriter(
                f, fieldnames=fields
            )
            writer.writeheader()
            writer.writerows(records)

        temp.replace(path)

    finally:
        temp.unlink(missing_ok=True)


def main():
    if not ROOT.is_dir():
        raise RuntimeError(
            'FromNCharge root not found'
        )

    upstream = json.loads(
        UPSTREAM.read_text(encoding='utf-8')
    )

    if (
        upstream['stage'] != '0.17G'
        or upstream['project_root'] != str(ROOT)
    ):
        raise ValueError(
            'Upstream root/audit mismatch'
        )

    stations_file = ROOT / upstream[
        'official_station_registry_csv'
    ]

    if sha(stations_file) != upstream[
        'official_station_registry_sha256'
    ]:
        raise ValueError(
            'Stage17G station registry SHA mismatch'
        )

    with stations_file.open(
        newline='', encoding='utf-8'
    ) as f:
        stations = list(csv.DictReader(f))

    station_ref = {
        int(s['station_number']): s
        for s in stations
    }

    if (
        len(station_ref) != 45
        or len(stations) != 45
    ):
        raise ValueError(
            'Expected 45 unique station references'
        )

    # Diagnose existing municipal FSR snapshot.
    # Never overwrite the previous 500-row file.
    fsr_diag = {
        'snapshot_present': FSR.is_file(),
        'previous_snapshot_sha256': None,
        'rows': 0,
        'field_frequencies': {},
        'fire_related_rows': 0
    }

    if FSR.is_file():
        fsr_diag['previous_snapshot_sha256'] = sha(FSR)

        try:
            entries = json.loads(FSR.read_bytes())

            if isinstance(entries, list):
                fsr_diag['rows'] = len(entries)

                fields = Counter(
                    k
                    for entry in entries
                    if isinstance(entry, dict)
                    for k in entry.keys()
                )

                fsr_diag['field_frequencies'] = dict(
                    fields.most_common(35)
                )

                for entry in entries:
                    if not isinstance(entry, dict):
                        continue

                    terms = ' '.join(
                        str(v)[:120]
                        for k, v in entry.items()
                        if isinstance(
                            v, (str, int, float)
                        )
                        and any(
                            token in k.lower()
                            for token in (
                                'name', 'type', 'facility',
                                'agency', 'department'
                            )
                        )
                    )

                    if re.search(
                        r'(?i)fire\s*(station|department)',
                        terms
                    ):
                        fsr_diag['fire_related_rows'] += 1

        except (OSError, ValueError):
            fsr_diag['unreadable'] = True

    source = {
        'service': LAYER,
        'snapshot_state': 'NOT_AVAILABLE',
        'snapshot_sha256': None,
        'metadata_last_edit_ms': None,
        'features_reported_count': None,
        'features_in_snapshot': 0,
        'snapshot_complete': False,
        'error': None
    }

    features = []

    try:
        metadata, _ = fetch_json(
            LAYER, {'f': 'json'}
        )

        source['metadata_last_edit_ms'] = (
            metadata.get('editingInfo') or {}
        ).get('lastEditDate')

        count_reply, _ = fetch_json(
            LAYER + '/query',
            {
                'where': '1=1',
                'returnCountOnly': 'true',
                'f': 'json'
            }
        )

        expected_count = count_reply.get('count')

        if (
            not isinstance(expected_count, int)
            or expected_count <= 0
        ):
            raise ValueError(
                'Invalid ArcGIS feature count'
            )

        source['features_reported_count'] = (
            expected_count
        )

        if GEO.exists():
            obj = json.loads(GEO.read_bytes())

            source['snapshot_state'] = (
                'EXISTING_IMMUTABLE_SNAPSHOT'
            )

        else:
            obj, payload = fetch_json(
                LAYER + '/query',
                {
                    'where': '1=1',
                    'outFields': '*',
                    'outSR': '4326',
                    'returnGeometry': 'true',
                    'f': 'json',
                    'resultRecordCount': '2000'
                },
                maxbytes=5000000
            )

            if (
                not isinstance(
                    obj.get('features'), list
                )
                or not obj['features']
            ):
                raise ValueError(
                    'ArcGIS returned no features'
                )

            RAW.mkdir(
                parents=True, exist_ok=True
            )

            try:
                with GEO.open('xb') as f:
                    f.write(payload)

                source['snapshot_state'] = (
                    'NEW_IMMUTABLE_SNAPSHOT'
                )

            except FileExistsError:
                obj = json.loads(
                    GEO.read_bytes()
                )

                source['snapshot_state'] = (
                    'EXISTING_IMMUTABLE_SNAPSHOT'
                )

        features = obj.get('features')

        if not isinstance(features, list):
            raise ValueError(
                'Missing ArcGIS feature array'
            )

        source['features_in_snapshot'] = len(
            features
        )

        source['snapshot_complete'] = (
            len(features) == expected_count
            and not obj.get('exceededTransferLimit')
        )

        source['snapshot_sha256'] = sha(GEO)

    except Exception as exc:
        source['error'] = (
            type(exc).__name__
            + ': '
            + str(exc)[:200]
        )

    by_station = defaultdict(list)
    unknown_ids = Counter()
    address_counts = Counter()

    for item in features:
        if not isinstance(item, dict):
            continue

        attr = item.get('attributes') or {}

        number = station_number(
            attr.get('station')
        )

        if number is None:
            number = station_number(
                attr.get('fs_text')
            )

        if number not in station_ref:
            unknown_ids[
                str(attr.get('station', ''))[:65]
            ] += 1
            continue

        coordinates, geo_status = point(item)

        evidence = address_evidence(
            station_ref[number]['listed_address'],
            attr.get('address')
        )

        by_station[number].append({
            'coords': coordinates,
            'geo_status': geo_status,
            'address_status': evidence
        })

        address_counts[evidence] += 1

    outputs = []
    evidence_counts = Counter()

    for number in sorted(station_ref):
        ref = station_ref[number]
        items = by_station[number]

        admissible = [
            entry
            for entry in items
            if (
                entry['coords'] is not None
                and entry['address_status'] in (
                    'MATCH_HOUSE_AND_STREET',
                    'MATCH_PIER_22'
                )
            )
        ]

        if not source['snapshot_complete']:
            state = 'INCOMPLETE_OR_UNAVAILABLE_LAYER'
            coordinates = None

        elif len(admissible) == 1:
            state = (
                'ADDRESS_CORROBORATED_GEOGRAPHIC_POINT'
            )
            coordinates = admissible[0]['coords']

        elif len(admissible) > 1:
            state = (
                'AMBIGUOUS_MULTIPLE_MATCHING_FEATURES'
            )
            coordinates = None

        elif not items:
            state = 'NO_STATION_NUMBER_MATCH'
            coordinates = None

        elif any(
            entry['address_status'].startswith(
                'CONFLICT'
            )
            for entry in items
        ):
            state = 'ADDRESS_CONFLICT_REVIEW'
            coordinates = None

        else:
            state = (
                'UNVERIFIED_OR_MISSING_GEOGRAPHIC_POINT'
            )
            coordinates = None

        evidence_counts[state] += 1

        outputs.append({
            'station_number': number,
            'sffd_current_address':
                ref['listed_address'],
            'independent_layer_feature_count':
                len(items),
            'address_corrob_matching_features':
                len(admissible),
            'latitude':
                f'{coordinates[0]:.7f}'
                if coordinates else '',
            'longitude':
                f'{coordinates[1]:.7f}'
                if coordinates else '',
            'geographical_evidence_status': state,
            'verified_2025_departure_origin': 'NO',
            'station_point_validated_as_of_2025':
                'NO',
            'geographic_source': LAYER
        })

    save_csv(
        OUT, list(outputs[0]), outputs
    )

    report = {
        'stage': '0.17H',
        'status':
            'SF_INDEPENDENT_STATION_GEO_EVIDENCE_AUDITED',
        'created_utc':
            datetime.now(timezone.utc).isoformat(),
        'project_root': str(ROOT),
        'stage17g_audit_sha256': sha(UPSTREAM),
        'stage17g_registry_sha256':
            sha(stations_file),
        'prior_fsr_diagnostic': fsr_diag,
        'arcgis_layer': source,
        'unparsed_station_labels':
            unknown_ids.most_common(15),
        'address_evidence_counts':
            dict(address_counts),
        'station_evidence_counts':
            dict(evidence_counts),
        'independently_geocoded_stations':
            evidence_counts[
                'ADDRESS_CORROBORATED_GEOGRAPHIC_POINT'
            ],
        'station_reference_count': len(outputs),
        'out_csv':
            str(OUT.relative_to(ROOT)),
        'out_sha256': sha(OUT),
        'verified_2025_departure_origins': 0,
        'source_CAD_data_modified': False,
        'prior_stage_results_modified': False,
        'prism_manuscript_modified': False,
        'limitations': [
            'ArcGIS station points do not independently '
            'establish historical locations for each 2025 dispatch.',
            'Station/address matches do not establish '
            'specific vehicle departure origins.',
            'Incomplete source retrieval cannot '
            'be interpreted as complete station coverage.',
            'The original 500-row municipal snapshot '
            'is inspected without modification.'
        ]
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
    print('========== FROMNCHARGE 0.17H ==========')
    print('STATUS:', report['status'])
    print('PREVIOUS_FSR_ROWS:', fsr_diag['rows'])
    print(
        'PREVIOUS_FSR_FIELD_KEYS:',
        list(
            fsr_diag['field_frequencies']
        )[:25]
    )
    print(
        'PREVIOUS_FSR_FIRE_RELATED_ROWS:',
        fsr_diag['fire_related_rows']
    )

    for key, value in source.items():
        print('ARCGIS_' + key.upper() + ':', value)

    print(
        'ADDRESS_EVIDENCE_COUNTS:',
        dict(address_counts)
    )
    print(
        'UNPARSED_STATION_LABELS:',
        unknown_ids.most_common(15)
    )
    print(
        'STATION_EVIDENCE_COUNTS:',
        dict(evidence_counts)
    )
    print(
        'GEOCODED_STATIONS:',
        report['independently_geocoded_stations']
    )
    print('VERIFIED_2025_DEPARTURE_ORIGINS: 0')
    print('RESULT_CSV:', report['out_csv'])
    print('RESULT_SHA256:', report['out_sha256'])
    print(
        'AUDIT_JSON:',
        str(AUDIT.relative_to(ROOT))
    )
    print('AUDIT_SHA256:', sha(AUDIT))
    print('ORIGINAL_DATA_MODIFIED: NO')
    print('PREVIOUS_RESULTS_MODIFIED: NO')
    print('PRISM_MODIFIED: NO')
    print('========== END ==========')


if __name__ == '__main__':
    main()
