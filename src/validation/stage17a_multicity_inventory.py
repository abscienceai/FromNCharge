#!/usr/bin/env python3
"""FromNCharge 0.17A: four-city source and model inventory."""

from __future__ import annotations
import csv
import hashlib
import json
import os
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path.cwd().resolve()
OUT = ROOT / 'results/tables/stage17a_multicity_inventory.json'

EXCLUDE = {
    '.git', '.venv', '__pycache__', 'node_modules',
    '.cache', '_render', '.pytest_cache'
}

CITY_PATTERNS = {
    'san_francisco': re.compile(
        r'san[ _-]?francisco|sanfran|sfgov|nuek[ _-]?vuh3|'
        r'\bsffd\b|(?:^|[/_])sf(?:[/_]|$)|'
        r'sf[_-]?(ems|fire|incident|dispatch|911)', re.I
    ),
    'seattle': re.compile(
        r'seattle|kzjm[ _-]?xkqj|sfd[_-]?911', re.I
    ),
    'berlin': re.compile(
        r'berlin|berliner|bfw[_-]|\bbfw\b', re.I
    ),
    'london': re.compile(
        r'london|\blfb\b|london[_-]2025', re.I
    )
}

DATA_EXT = {
    '.csv', '.tsv', '.parquet', '.feather', '.jsonl',
    '.ndjson', '.db', '.sqlite', '.sqlite3', '.gpkg',
    '.geojson', '.gz', '.zip', '.rar', '.7z',
    '.xlsx', '.xls', '.h5', '.hdf5', '.npy', '.npz'
}

SCRIPT_EXT = {'.py', '.sh', '.ipynb', '.r', '.sql'}

AUDIT_WORDS = (
    'audit', 'manifest', 'provenance',
    'summary', 'inventory', 'validation'
)

MAX_SCAN_FILES = 90000
MAX_AUDIT_SIZE = 3 * 1024 * 1024
MAX_HASH_BYTES = 48 * 1024 * 1024


def sha256(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(
            lambda: f.read(1024 * 1024), b''
        ):
            h.update(chunk)
    return h.hexdigest()


def kind(p):
    suffix = p.suffix.lower()

    if suffix in SCRIPT_EXT:
        return 'script'

    if (
        suffix == '.json'
        and any(
            w in p.name.lower() for w in AUDIT_WORDS
        )
    ):
        return 'audit'

    if suffix in DATA_EXT:
        return 'data_or_results'

    if suffix in {'.md', '.tex', '.bib', '.txt'}:
        return 'document'

    return 'other'


def json_excerpt(path):
    try:
        if path.stat().st_size > MAX_AUDIT_SIZE:
            return None

        obj = json.loads(
            path.read_text(encoding='utf-8-sig')
        )

        if not isinstance(obj, dict):
            return None

        wanted = (
            'status', 'city', 'dataset', 'data_type',
            'record_count', 'records', 'rows',
            'source', 'source_url',
            'first_month', 'last_month',
            'start_date', 'end_date',
            'station_count', 'stations',
            'holdout_pairs', 'scenario_rows',
            'raw_file', 'sha256',
            'raw_sha256', 'source_sha256'
        )

        return {
            k: obj[k]
            for k in wanted
            if k in obj
            and isinstance(
                obj[k], (str, int, float, bool)
            )
        } or None

    except (OSError, UnicodeError, ValueError):
        return None


def csv_header(path):
    try:
        with path.open(
            encoding='utf-8-sig', newline=''
        ) as f:
            line = f.readline(16384)

        return next(csv.reader([line]), [])[:15]

    except (OSError, UnicodeError, csv.Error):
        return None


def city_tag(relative, path):
    name = str(relative).replace(
        '\\', '/'
    ).lower()

    found = [
        city
        for city, rx in CITY_PATTERNS.items()
        if rx.search(name)
    ]

    if (
        not found
        and path.suffix.lower()
        in ('.json', '.py', '.md', '.sh')
        and path.stat().st_size <= MAX_AUDIT_SIZE
    ):
        try:
            source = path.read_text(
                encoding='utf-8',
                errors='replace'
            )[:32000]

            found = [
                city
                for city, rx in CITY_PATTERNS.items()
                if rx.search(source)
            ]

        except OSError:
            pass

    if (
        not found
        and path.suffix.lower() == '.json'
        and path.stat().st_size <= MAX_AUDIT_SIZE
    ):
        meta = json_excerpt(path)

        if meta:
            clues = ' '.join(
                str(meta.get(k, ''))
                for k in (
                    'city', 'dataset', 'source_url'
                )
            )

            found = [
                city
                for city, rx in CITY_PATTERNS.items()
                if rx.search(clues)
            ]

    return found


roots = [('current', ROOT)]

legacy = ROOT.parent / 'From_Nominal'

if legacy.is_dir() and legacy.resolve() != ROOT:
    roots.append((
        'legacy_from_nominal',
        legacy.resolve()
    ))

root_lookup = dict(roots)

report = {
    'stage': '0.17A',
    'generated_utc':
        datetime.now(timezone.utc).isoformat(),
    'scope':
        'File evidence inventory, not complete city validation',
    'search_roots': {},
    'cities': {
        city: {
            'files': [],
            'counts': {},
            'audit_details': [],
            'raw_sha_checks': []
        }
        for city in CITY_PATTERNS
    },
    'unclassified_count': 0,
    'scan_truncated': False,
    'limitations': [
        'File names and audit statuses do not prove complete city validation.',
        'Files above 48 MB are not hashed in this inventory.',
        'No real electric emergency mission success is inferred.'
    ]
}

n_total = 0

for alias, base in roots:
    containers = [
        base / x
        for x in (
            'data', 'results/tables',
            'src', 'docs',
            'configs', 'experiments'
        )
    ]

    containers = [
        p for p in containers if p.exists()
    ]

    report['search_roots'][alias] = {
        'path': str(base),
        'present_sections': [
            str(p.relative_to(base))
            for p in containers
        ],
        'files_seen': 0
    }

    for directory in containers:
        for dirpath, dirnames, filenames in os.walk(
            directory, followlinks=False
        ):
            dirnames[:] = [
                n for n in dirnames
                if n not in EXCLUDE
                and not n.startswith('.')
            ]

            for filename in filenames:
                n_total += 1

                report['search_roots'][
                    alias
                ]['files_seen'] += 1

                if n_total > MAX_SCAN_FILES:
                    report['scan_truncated'] = True
                    break

                path = Path(dirpath) / filename

                if path.name in (
                    'stage17a_multicity_inventory.py',
                    'stage17a_multicity_inventory.json'
                ):
                    continue

                try:
                    if (
                        not path.is_file()
                        or path.is_symlink()
                    ):
                        continue

                    st = path.stat()
                    relative = path.relative_to(base)
                    cities = city_tag(relative, path)

                    if not cities:
                        report[
                            'unclassified_count'
                        ] += 1
                        continue

                    entry = {
                        'origin': alias,
                        'path': str(relative),
                        'bytes': st.st_size,
                        'kind': kind(path)
                    }

                    if entry['kind'] == 'audit':
                        meta = json_excerpt(path)

                        if meta:
                            entry[
                                'audit_excerpt'
                            ] = meta

                    for city in cities:
                        report['cities'][
                            city
                        ]['files'].append(entry)

                except (
                    PermissionError,
                    FileNotFoundError,
                    OSError
                ):
                    continue

            if report['scan_truncated']:
                break

        if report['scan_truncated']:
            break

    if report['scan_truncated']:
        break


for city, section in report['cities'].items():
    section['counts'] = dict(Counter(
        x['kind'] for x in section['files']
    ))

    for entry in section['files']:
        if (
            entry['kind'] != 'audit'
            or 'audit_excerpt' not in entry
        ):
            continue

        meta = entry['audit_excerpt']

        section['audit_details'].append({
            'origin': entry['origin'],
            'path': entry['path'],
            'fields': meta
        })

        ref = meta.get('raw_file')
        expected = (
            meta.get('sha256')
            or meta.get('raw_sha256')
        )

        if not (
            isinstance(ref, str)
            and isinstance(expected, str)
            and len(expected) == 64
        ):
            continue

        base = root_lookup[entry['origin']]
        target = (base / ref).resolve()

        try:
            if not target.is_relative_to(base):
                status = 'UNSAFE_PATH_NOT_CHECKED'
            elif not target.exists():
                status = 'MISSING'
            elif target.stat().st_size > MAX_HASH_BYTES:
                status = 'PRESENT_HASH_SKIPPED_LARGE_FILE'
            else:
                status = (
                    'MATCH'
                    if sha256(target).lower()
                    == expected.lower()
                    else 'SHA_MISMATCH'
                )

        except (OSError, ValueError):
            status = 'CHECK_ERROR'

        section['raw_sha_checks'].append({
            'audit': entry['path'],
            'raw_file': ref,
            'status': status
        })


OUT.parent.mkdir(parents=True, exist_ok=True)

tmp = OUT.with_suffix('.json.part')
tmp.write_text(
    json.dumps(
        report,
        ensure_ascii=False,
        indent=2
    ) + '\n',
    encoding='utf-8'
)
tmp.replace(OUT)

print()
print('========== FROMNCHARGE MULTI-CITY INVENTORY ==========')
print('STATUS: INVENTORY_COMPLETED_NOT_CITY_VALIDATION')
print('ROOT:', ROOT)
print('LEGACY_ROOT_PRESENT:', legacy.is_dir())
print('SCANNED_FILES:', n_total)
print('SCAN_TRUNCATED:', report['scan_truncated'])

for city, section in report['cities'].items():
    print()
    print('===== CITY:', city.upper(), '=====')
    print('MATCHING_FILES:', len(section['files']))
    print('FILE_KINDS:', section['counts'])

    groups = (
        (
            'AUDITS',
            [
                x for x in section['files']
                if x['kind'] == 'audit'
            ],
            12
        ),
        (
            'DATA',
            [
                x for x in section['files']
                if x['kind'] == 'data_or_results'
            ],
            12
        ),
        (
            'SCRIPTS',
            [
                x for x in section['files']
                if x['kind'] == 'script'
            ],
            12
        )
    )

    for tag, group, maximum in groups:
        print(tag + '_COUNT:', len(group))

        selected = sorted(
            group,
            key=lambda x: (
                x['origin'] != 'current',
                x['path']
            )
        )[:maximum]

        for entry in selected:
            print(
                ' ',
                entry['origin'] + ':' + entry['path'],
                'SIZE_MB:',
                round(entry['bytes'] / 1e6, 3)
            )

            if (
                tag == 'AUDITS'
                and 'audit_excerpt' in entry
            ):
                print(
                    '   FIELDS:',
                    str(
                        entry['audit_excerpt']
                    )[:300]
                )

        if len(group) > maximum:
            print(
                ' ...',
                len(group) - maximum,
                'additional paths in JSON audit'
            )

    csv_candidates = [
        entry
        for entry in section['files']
        if (
            entry['path'].lower().endswith('.csv')
            and entry['bytes'] > 0
        )
    ]

    selected_csv = sorted(
        csv_candidates,
        key=lambda x: (
            x['origin'] != 'current',
            x['path']
        )
    )[:5]

    for entry in selected_csv:
        path = (
            root_lookup[entry['origin']]
            / entry['path']
        )

        columns = csv_header(path)

        if columns:
            print(
                'CSV_COLUMNS:',
                entry['origin'] + ':' + entry['path'],
                columns
            )

    for check in section['raw_sha_checks'][:10]:
        print(
            'RAW_SHA:',
            check['status'],
            'AUDIT:',
            check['audit']
        )

    print(
        'CITY_FULL_MODEL_VALIDATED:',
        'NOT_DETERMINED_BY_INVENTORY'
    )

for rel in ('README.md', 'docs/data_sources.md'):
    doc = ROOT / rel

    if doc.is_file():
        print()
        print('===== PROJECT PLAN:', rel, '=====')

        print('\n'.join(
            doc.read_text(
                encoding='utf-8',
                errors='replace'
            ).splitlines()[:65]
        ))

print()
print('AUDIT_JSON:', OUT.relative_to(ROOT))
print('AUDIT_SHA256:', sha256(OUT))
print('SOURCE_DATA_MODIFIED: NO')
print('PREVIOUS_RESULTS_MODIFIED: NO')
print('PRISM_MANUSCRIPT_MODIFIED: NO')
print('========== INVENTORY END ==========')
