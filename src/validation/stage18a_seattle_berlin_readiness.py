#!/usr/bin/env python3
"""FromNCharge Stage 0.18A.
Read-only Seattle/Berlin data and model readiness inventory.

No simulations, new downloads, synthetic incident records,
or modifications to existing scientific outputs.
"""

import csv
import gzip
import hashlib
import json
import os
import re
import sqlite3
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import quote

ROOT = Path('/home/msoylu/alper/FromNCharge')
OUT_DIR = ROOT / 'results/tables'

SEARCH_ROOTS = [
    ROOT / 'data',
    ROOT / 'results/tables',
    ROOT / 'src',
]

SKIP_DIRS = {
    '.git', '.venv', 'venv', '__pycache__',
    '.ipynb_checkpoints', 'node_modules',
    'figures', 'logs', 'manuscript_fragments'
}

CITY_TERMS = {
    'seattle': (
        'seattle', 'kzjm-xkqj',
        'fire_911', 'seattlefire',
        'city_sea'
    ),
    'berlin': (
        'berlin', 'berliner',
        'feuerwehr', 'bundesnetzagentur',
        'bnetza', 'ladesaeule', 'ladeeinrichtung',
        'city_ber'
    )
}

CATEGORIES = (
    'audits',
    'incidents',
    'charging',
    'roads',
    'scripts',
    'other'
)

EXTENSIONS = (
    '.csv', '.csv.gz', '.json', '.json.gz',
    '.parquet', '.sqlite', '.sqlite3', '.db',
    '.gpkg', '.geojson', '.zip',
    '.py', '.txt', '.gz'
)


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(
            lambda: stream.read(1048576), b''
        ):
            h.update(block)
    return h.hexdigest()


def relative(path):
    return str(path.relative_to(ROOT))


def detect_city(path):
    text = relative(path).lower().replace(
        '-', '_'
    )

    matched = []

    for city, terms in CITY_TERMS.items():
        if any(term in text for term in terms):
            matched.append(city)

    return matched


def category(path):
    text = relative(path).lower()
    name = path.name.lower()

    if name.endswith('_audit.json') or (
        'audit' in name and name.endswith('.json')
    ):
        return 'audits'

    if path.suffix.lower() == '.py':
        return 'scripts'

    if any(term in text for term in (
        'charger', 'charging', 'afdc',
        'lade', 'bnetza', 'bundesnetz',
        'evse', 'dc_fast'
    )):
        return 'charging'

    if any(term in text for term in (
        'road', 'osm', 'street', 'routing',
        'network', 'graph', 'roadway'
    )):
        return 'roads'

    if any(term in text for term in (
        'incident', 'mobilisation', 'dispatch',
        'response', 'fire_911', 'feuerwehr',
        'einsatz', 'emergency', 'call'
    )):
        return 'incidents'

    return 'other'


def csv_header(path):
    if path.name.lower().endswith('.gz'):
        opener = gzip.open
        handle = opener(
            path, 'rt', encoding='utf-8-sig',
            errors='replace', newline=''
        )
    else:
        handle = path.open(
            'r', encoding='utf-8-sig',
            errors='replace', newline=''
        )

    with handle as stream:
        return next(csv.reader(stream), [])


def sqlite_info(path):
    uri = 'file:' + quote(
        str(path), safe='/'
    ) + '?mode=ro'

    conn = sqlite3.connect(
        uri, uri=True, timeout=2
    )

    try:
        names = [
            r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table' "
                "ORDER BY name LIMIT 15"
            )
        ]

        return {'tables': names}
    finally:
        conn.close()


def schema(path):
    name = path.name.lower()

    try:
        if name.endswith(('.csv', '.csv.gz')):
            return {
                'column_names': csv_header(path)[:70]
            }

        if name.endswith(('.sqlite', '.sqlite3', '.db')):
            return sqlite_info(path)

        if name.endswith('.zip'):
            with zipfile.ZipFile(path) as z:
                return {
                    'archive_file_count': len(z.infolist()),
                    'archive_first_names': z.namelist()[:8]
                }

        if name.endswith('.parquet'):
            try:
                import pyarrow.parquet as pq
                pf = pq.ParquetFile(path)
                return {
                    'column_names': pf.schema.names[:70],
                    'row_groups': pf.num_row_groups,
                    'metadata_row_count': pf.metadata.num_rows
                }
            except ImportError:
                return {
                    'status': 'PYARROW_NOT_INSTALLED'
                }

        if name.endswith('.json') and path.stat().st_size < 3000000:
            value = json.loads(
                path.read_text(encoding='utf-8-sig')
            )

            if isinstance(value, dict):
                result = {
                    'json_keys': list(value)[:35]
                }

                if 'status' in value:
                    result['audit_status'] = value['status']

                for field in (
                    'verified_months',
                    'source_months_verified',
                    'source_files_verified',
                    'station_count',
                    'incident_count',
                    'row_count',
                    'scenario_count'
                ):
                    if field in value and isinstance(
                        value[field],
                        (str, int, float, bool)
                    ):
                        result[field] = value[field]

                return result

            if isinstance(value, list):
                return {
                    'json_list_length': len(value),
                    'first_record_keys': (
                        list(value[0])[:40]
                        if value and isinstance(value[0], dict)
                        else []
                    )
                }

        return {'status': 'METADATA_ONLY'}

    except Exception as exc:
        return {
            'inspection_error': type(exc).__name__
            + ': ' + str(exc)[:200]
        }


def scan():
    records = []
    total_scanned = 0
    total_dirs = 0

    for base in SEARCH_ROOTS:
        if not base.exists():
            print(
                'SEARCH_ROOT_NOT_FOUND:',
                relative(base),
                flush=True
            )
            continue

        for directory, dirs, files in os.walk(base):
            total_dirs += 1

            dirs[:] = sorted(
                name for name in dirs
                if (
                    name not in SKIP_DIRS
                    and not (Path(directory) / name).is_symlink()
                )
            )

            for filename in sorted(files):
                total_scanned += 1
                p = Path(directory) / filename

                if p.is_symlink() or not p.is_file():
                    continue

                cities = detect_city(p)

                if not cities:
                    continue

                if not p.name.lower().endswith(EXTENSIONS):
                    continue

                size = p.stat().st_size

                entry = {
                    'path': relative(p),
                    'cities': cities,
                    'category': category(p),
                    'bytes': size,
                    'sha256': (
                        digest(p) if size <= 1048576
                        else None
                    ),
                    'sha256_policy': (
                        'FULL_SMALL_FILE'
                        if size <= 1048576
                        else 'NOT_HASHED_LARGE_FILE'
                    )
                }

                records.append(entry)

    print('SCANNED_DIRECTORIES:', total_dirs)
    print('SCANNED_FILES:', total_scanned)
    print('CITY_MATCHED_FILES:', len(records))

    return records


def show_city(city, records):
    matched = [
        r for r in records
        if city in r['cities']
    ]

    groups = defaultdict(list)

    for r in matched:
        groups[r['category']].append(r)

    print(
        '\n==========',
        city.upper(),
        'READINESS ==========',
        flush=True
    )

    print('MATCHED_FILES:', len(matched))
    print(
        'CATEGORIES:',
        dict(Counter(
            r['category'] for r in matched
        ))
    )

    for kind in CATEGORIES:
        group = sorted(
            groups[kind],
            key=lambda r: r['path']
        )

        print(
            '\nCATEGORY:', kind.upper(),
            'COUNT:', len(group)
        )

        maximum = {
            'audits': 20,
            'incidents': 20,
            'charging': 12,
            'roads': 12,
            'scripts': 12,
            'other': 10
        }[kind]

        for entry in group[:maximum]:
            print(
                'FILE:',
                entry['path'],
                'BYTES:', entry['bytes']
            )

            # Small or schema-bearing files are inspected
            # without reading complete incident datasets.
            p = ROOT / entry['path']

            if kind == 'audits' or kind in (
                'incidents', 'charging', 'roads'
            ):
                info = schema(p)
                entry['schema_preview'] = info

                if 'audit_status' in info:
                    print(
                        'AUDIT_STATUS:',
                        info['audit_status']
                    )

                if 'column_names' in info:
                    print(
                        'COLUMNS:',
                        json.dumps(
                            info['column_names'],
                            ensure_ascii=False
                        )
                    )

                if 'tables' in info:
                    print(
                        'SQLITE_TABLES:',
                        info['tables']
                    )

                if 'inspection_error' in info:
                    print(
                        'INSPECTION_WARNING:',
                        info['inspection_error']
                    )

        if len(group) > maximum:
            print(
                'ADDITIONAL_FILES_IN_MANIFEST:',
                len(group) - maximum
            )

    audit_statuses = Counter()

    for entry in groups['audits']:
        if 'schema_preview' not in entry:
            entry['schema_preview'] = schema(
                ROOT / entry['path']
            )

        status = entry['schema_preview'].get(
            'audit_status', 'UNSPECIFIED'
        )
        audit_statuses[status] += 1

    raw_candidates = [
        r for r in matched
        if r['path'].startswith('data/')
    ]

    print(
        '\nAUDIT_STATUS_COUNTS:',
        json.dumps(
            dict(audit_statuses),
            ensure_ascii=False
        )
    )
    print(
        'DATA_DIRECTORY_CANDIDATES:',
        len(raw_candidates)
    )

    print(
        'CITY_READY_FOR_MISSION_ENERGY_SIMULATION:',
        'NOT_YET_DETERMINED'
    )
    print(
        'OBSERVED_EV_MISSIONS_VERIFIED:',
        'NOT_ESTABLISHED_BY_FILE_INVENTORY'
    )


def tree():
    print(
        '\n========== PROJECT DATA STRUCTURE =========='
    )

    for root_name in (
        'data/raw',
        'data/processed',
        'data/interim',
        'data/external',
        'src/cities',
        'results/tables'
    ):
        p = ROOT / root_name

        print(
            'DIRECTORY:',
            root_name,
            'EXISTS:', p.is_dir()
        )

        if p.is_dir() and root_name != 'results/tables':
            names = sorted(
                child.name
                for child in p.iterdir()
            )

            print(
                'IMMEDIATE_CHILDREN:',
                json.dumps(
                    names[:45],
                    ensure_ascii=False
                )
            )


def save_manifest(entries):
    output = {
        'stage': '0.18A',
        'status': 'SEATTLE_BERLIN_SOURCE_READINESS_INVENTORIED',
        'project_root': str(ROOT),
        'city_scope': ['Seattle', 'Berlin'],
        'files': sorted(
            entries,
            key=lambda e: e['path']
        ),
        'rules': {
            'observed_vs_modelled': 'DISTINGUISHED',
            'large_files_sha256': 'DEFERRED',
            'data_files_written': False,
            'existing_scientific_results_written': False,
            'manuscript_written': False,
            'energy_simulations_performed': False
        }
    }

    payload = (
        json.dumps(
            output,
            indent=2,
            ensure_ascii=False,
            sort_keys=True
        ) + '\n'
    ).encode('utf-8')

    target = OUT_DIR / (
        'stage18a_seattle_berlin_readiness_inventory.json'
    )

    if target.exists() and target.read_bytes() != payload:
        suffix = hashlib.sha256(
            payload
        ).hexdigest()[:12]

        target = OUT_DIR / (
            'stage18a_seattle_berlin_readiness_'
            + suffix + '.json'
        )

    if not target.exists():
        temp = target.with_name(
            target.name + '.tmp'
        )
        temp.write_bytes(payload)
        temp.replace(target)

    if target.read_bytes() != payload:
        raise RuntimeError(
            'Inventory report verification failed'
        )

    return target


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18A ==========',
        flush=True
    )

    if not (ROOT / 'results/tables').is_dir():
        raise RuntimeError('Project tables directory missing')

    tree()

    records = scan()

    for city in ('seattle', 'berlin'):
        show_city(city, records)

    report = save_manifest(records)

    for city in ('seattle', 'berlin'):
        selected = [
            r for r in records
            if city in r['cities']
        ]
        print(
            '\nFINAL_CITY:',
            city.upper(),
            'FILES:',
            len(selected),
            'AUDITS:',
            sum(
                r['category'] == 'audits'
                for r in selected
            )
        )

    print(
        '\n========== FINAL 0.18A ==========',
        flush=True
    )
    print(
        'STATUS:',
        'SEATTLE_BERLIN_SOURCE_READINESS_INVENTORIED'
    )
    print(
        'MANIFEST:',
        report.relative_to(ROOT)
    )
    print(
        'MANIFEST_SHA256:',
        digest(report)
    )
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
