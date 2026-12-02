from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime
import csv
import hashlib
import json
import re

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
A = T / 'stage13a_london_mission_energy_envelope.json'

print('=' * 68)
print('FROMNCHARGE STAGE 0.21K')
print('HISTORICAL DATE PROVENANCE AND TEMPORAL SPLIT READINESS')
print('=' * 68)

if not A.is_file():
    raise SystemExit('STOP_STAGE13A_METADATA_MISSING')

meta = json.loads(A.read_text(encoding='utf-8'))

raw_path = meta.get('roundtrip_csv')

if not isinstance(raw_path, str) or not raw_path.strip():
    raise SystemExit('STOP_ROUNDTRIP_REFERENCE_MISSING')

ref = Path(raw_path)

candidates = [
    ref,
    R / ref,
    T / ref,
    T / ref.name,
    R / 'data/processed' / ref
]

route = next(
    (p.resolve() for p in candidates if p.is_file()),
    None
)

if route is None:
    raise SystemExit(
        'STOP_ROUNDTRIP_FILE_NOT_RESOLVED: ' + raw_path
    )

def sha(path):
    h = hashlib.sha256()

    with path.open('rb') as f:
        for block in iter(
            lambda: f.read(1048576), b''
        ):
            h.update(block)

    return h.hexdigest()

expected_hash = meta.get('roundtrip_csv_sha256')

if expected_hash and sha(route) != expected_hash:
    raise SystemExit('STOP_SOURCE_SHA256_MISMATCH')

print('SOURCE_FILE:', route)
print('SOURCE_HASH:', 'PASS' if expected_hash else 'NOT_RECORDED')

def parse_date(value):
    value = str(value or '').strip()

    if not value:
        return None

    for candidate in (
        value,
        value.replace('Z', '+00:00')
    ):
        try:
            return datetime.fromisoformat(candidate).date()
        except ValueError:
            pass

    formats = (
        '%d/%m/%Y %H:%M:%S',
        '%d/%m/%Y',
        '%m/%d/%Y %H:%M:%S',
        '%m/%d/%Y',
        '%Y/%m/%d %H:%M:%S',
        '%Y/%m/%d',
        '%d-%b-%Y'
    )

    for fmt in formats:
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            pass

    return None

date_pattern = re.compile(
    r'date|datetime|timestamp|call_?time|'
    r'incident_?time|mobilis.*time|'
    r'started_?at|year|month',
    re.I
)

split_counts = Counter()
incident_splits = defaultdict(set)
incident_months = defaultdict(set)
month_counts = Counter()
date_attempts = Counter()
date_success = Counter()
date_failures = Counter()

with route.open(
    newline='',
    encoding='utf-8-sig'
) as f:
    reader = csv.DictReader(f)
    columns = reader.fieldnames or []

    date_columns = [
        c for c in columns
        if date_pattern.search(c)
    ]

    for row in reader:
        split = row.get('split', '')
        incident = row.get('incident_number', '')

        split_counts[split] += 1
        incident_splits[incident].add(split)

        for col in date_columns:
            raw = row.get(col, '')

            if not raw:
                continue

            date_attempts[col] += 1
            date = parse_date(raw)

            if date is None:
                date_failures[col] += 1
                continue

            date_success[col] += 1

            month = date.strftime('%Y-%m')
            month_counts[(col, month, split)] += 1
            incident_months[(col, incident)].add(month)

print('\n[CANONICAL MISSION FILE]')
print('COLUMNS:', json.dumps(columns, ensure_ascii=False))
print('SPLIT_COUNTS:', dict(split_counts))
print('DISTINCT_INCIDENTS:', len(incident_splits))
print(
    'INCIDENTS_IN_BOTH_ORIGINAL_SPLITS:',
    sum(
        len(splits) > 1
        for splits in incident_splits.values()
    )
)

if split_counts != Counter({
    'train': 13384,
    'holdout': 3096
}):
    raise SystemExit('STOP_ORIGINAL_COHORT_COUNTS')

print('\n[DATE READINESS]')
print('DATE_LIKE_COLUMNS:', date_columns)
print('DATE_PARSE_ATTEMPTS:', dict(date_attempts))
print('DATE_PARSE_SUCCESSES:', dict(date_success))
print('DATE_PARSE_FAILURES:', dict(date_failures))

ready_column = next(
    (
        col for col in date_columns
        if date_success[col] == 16480
    ),
    None
)

if ready_column:
    print('DATE_COLUMN_READY:', ready_column)

    for (col, month, split), count in sorted(
        month_counts.items()
    ):
        if col == ready_column:
            print('MONTH_SPLIT:', month, split, count)

    inconsistent_months = sum(
        len(months) > 1
        for (col, incident), months
        in incident_months.items()
        if col == ready_column
    )

    print(
        'INCIDENT_IDENTIFIERS_ACROSS_MONTHS:',
        inconsistent_months
    )
else:
    print('DATE_COLUMN_READY: NO')
    print('NEXT_REQUIREMENT: FIND_UPSTREAM_INCIDENT_DATES')

print('\n[UPSTREAM LONDON SOURCE DISCOVERY]')
print('INSPECTION_MODE: HEADERS_ONLY')

roots = [
    R / 'data/processed',
    R / 'data/raw',
    R / 'results/tables'
]

found = []

for root in roots:
    if not root.is_dir():
        continue

    for path in root.rglob('*'):
        if not path.is_file():
            continue

        if path.suffix.lower() not in (
            '.csv', '.parquet'
        ):
            continue

        pathname = str(path).lower()

        if not any(
            token in pathname
            for token in (
                'london', 'lfb', 'stage12',
                'stage13', 'stage14a',
                'stage15e', 'mobilisation'
            )
        ):
            continue

        if path.resolve() == route:
            continue

        try:
            if path.suffix.lower() == '.csv':
                with path.open(
                    encoding='utf-8-sig',
                    newline=''
                ) as f:
                    cols = next(csv.reader(f))
            else:
                try:
                    import pyarrow.parquet as pq
                    cols = pq.read_schema(str(path)).names
                except Exception:
                    cols = ['PARQUET_SCHEMA_UNAVAILABLE']

            dates = [
                col for col in cols
                if date_pattern.search(col)
            ]

            identities = [
                col for col in cols
                if re.search(
                    r'incident.*(num|id)|'
                    r'station.*(name|id)|'
                    r'mobilisation.*(id|num)',
                    col,
                    re.I
                )
            ]

            score = (
                10 * bool(dates)
                + 5 * bool(identities)
                + min(3, len(identities))
            )

            if dates or (
                identities and 'london' in pathname
            ):
                found.append((
                    score,
                    str(path.relative_to(R)),
                    dates,
                    identities,
                    path.stat().st_size
                ))

        except (
            OSError, UnicodeError,
            StopIteration, csv.Error
        ):
            continue

found.sort(key=lambda x: (-x[0], x[1]))

for score, name, dates, identities, size in found[:25]:
    print(
        'SOURCE_CANDIDATE:',
        json.dumps({
            'file': name,
            'date_columns': dates,
            'id_columns': identities,
            'size_MB': round(size / 1e6, 2)
        }, ensure_ascii=False)
    )

print('UPSTREAM_CANDIDATE_COUNT:', len(found))

print('\n[FINAL]')
print('ORIGINAL_SPLIT_VALIDATED: PASS')
print('DATE_COLUMN_READY:', ready_column or 'NO')
print('SIMULATION_EXECUTED: NO')
print('SOURCE_FILES_MODIFIED: NO')
print('STAGE21K_DONE')
