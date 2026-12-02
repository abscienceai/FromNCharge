from pathlib import Path
from datetime import datetime, timezone
from collections import defaultdict
import csv
import json
import re

R = Path('/home/msoylu/alper/FromNCharge')
RESULTS = R/'results'
OUT = RESULTS/'audits/stage21a'

PATTERNS = {
    'SAN_FRANCISCO': r'san[_ -]?francisco|(^|[/_.-])sf([/_.-]|$)',
    'SEATTLE': r'seattle',
    'BERLIN': r'berlin',
    'LONDON': r'london',
    'SHARED_ENERGY': r'epfl|kit[_-]|measured[_-]?charg|charge[_-]?session',
    'CROSS_CITY': r'multicity|multi[_-]?city|four[_-]?city|cross[_-]?city'
}

extensions = {'.json', '.csv', '.md', '.txt'}
records = defaultdict(list)

if not RESULTS.is_dir():
    raise SystemExit('STOP: results directory missing')

for path in RESULTS.rglob('*'):
    if not path.is_file() or path.suffix.lower() not in extensions:
        continue

    rel = str(path.relative_to(R))
    if '/stage21a/' in rel:
        continue

    matches = [
        name for name, pattern in PATTERNS.items()
        if re.search(pattern, rel, re.IGNORECASE)
    ]

    if not matches:
        continue

    size = path.stat().st_size
    metadata = {}

    if path.suffix.lower() == '.json' and size <= 2000000:
        try:
            obj = json.loads(path.read_text(
                encoding='utf-8-sig'
            ))
            if isinstance(obj, dict):
                wanted = [
                    'stage', 'status',
                    'city', 'city_name',
                    'total_rows', 'total_incidents',
                    'unique_incidents', 'holdout_pairs',
                    'station_count', 'scenario_count',
                    'scenarios', 'source_type',
                    'validation_status'
                ]
                metadata = {
                    k: obj[k]
                    for k in wanted
                    if k in obj and isinstance(
                        obj[k], (str, int, float, bool)
                    )
                }
        except (ValueError, UnicodeError, OSError):
            metadata = {'read_status': 'UNREADABLE_JSON'}

    if path.suffix.lower() == '.csv' and size <= 500000000:
        try:
            with path.open(
                newline='', encoding='utf-8-sig'
            ) as f:
                metadata['columns'] = next(
                    csv.reader(f), []
                )[:12]
        except (UnicodeError, OSError, csv.Error):
            metadata['columns'] = ['UNREADABLE_HEADER']

    name = path.name.lower()
    score = (
        6*int('audit' in name)
        + 5*int('summary' in name)
        + 4*int('readiness' in name)
        + 3*int('robust' in name)
        + 2*int('scenario' in name)
        + 2*int(path.suffix.lower() == '.json')
        + 2*int('holdout' in name)
        + 2*int('feasib' in name)
    )

    match = re.search(r'stage[_-]?(\d+)', name)
    stage_number = int(match.group(1)) if match else -1

    item = {
        'path': rel,
        'size_bytes': size,
        'stage_number': stage_number,
        'priority_score': score,
        'metadata': metadata
    }

    for city in matches:
        records[city].append(item)

stamp = datetime.now(timezone.utc).strftime(
    '%Y%m%dT%H%M%S%fZ'
)

report = OUT/(
    'stage21a_cross_city_evidence_inventory_'
    + stamp + '.json'
)

result = {
    'stage': '0.21A',
    'status': 'FILE_INVENTORY_ONLY',
    'generated_at_utc': stamp,
    'source_root': str(RESULTS.relative_to(R)),
    'groups': {}
}

print('='*72)
print('FROMNCHARGE STAGE 0.21A')
print('EXISTING EVIDENCE: FOUR-CITY SCIENTIFIC INVENTORY')
print('='*72)

for city in (
    'SAN_FRANCISCO', 'SEATTLE', 'BERLIN',
    'SHARED_ENERGY', 'CROSS_CITY', 'LONDON'
):
    items = sorted(
        records[city],
        key=lambda x: (
            -x['priority_score'],
            -x['stage_number'],
            x['path']
        )
    )

    result['groups'][city] = items

    print('\n[' + city + ']')
    print('MATCHED_FILES:', len(items))

    limit = 20 if city in (
        'SAN_FRANCISCO', 'SEATTLE', 'BERLIN'
    ) else 8

    for v in items[:limit]:
        print(
            'FILE:', v['path'],
            '| BYTES:', v['size_bytes']
        )
        if v['metadata']:
            brief = json.dumps(
                v['metadata'],
                ensure_ascii=False
            )
            print('  CONTENT:', brief[:400])

    if len(items) > limit:
        print('ADDITIONAL_FILES_IN_JSON:', len(items)-limit)

OUT.mkdir(parents=True, exist_ok=True)

with report.open('x', encoding='utf-8') as f:
    json.dump(result, f, indent=2, ensure_ascii=False)

print('\n[FINAL]')
print('STATUS: FILE_INVENTORY_ONLY')
print('REPORT:', report.relative_to(R))
print('SIMULATION_EXECUTED: NO')
print('MANUSCRIPT_MODIFIED: NO')
print('PRIOR_RESULTS_MODIFIED: NO')
print('STAGE21A_DONE')
