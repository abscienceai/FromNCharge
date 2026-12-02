from pathlib import Path
from datetime import datetime, timezone
import ast
import csv
import gzip
import hashlib
import json
import re
import zipfile

R = Path('/home/msoylu/alper/FromNCharge')
O = R / 'results/audits/stage20d'
SRC = R / 'src/simulation/stage16d_equal164_singlemask.py'
CP = R / 'results/tables/stage16d_equal164_charging_checkpoints'

print('=' * 70)
print('FROMNCHARGE STAGE 0.20D-3')
print('READ-ONLY EVENT-LEVEL REPLAY PREPARATION')
print('=' * 70)

if not SRC.is_file():
    raise SystemExit('STOP: Source engine not found')

content = SRC.read_text(
    encoding='utf-8',
    errors='replace'
)

lines = content.splitlines()
tree = ast.parse(content)

def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda: f.read(1048576), b''):
            h.update(b)
    return h.hexdigest()

original_sha = sha(SRC)

functions = sorted(
    [
        n for n in ast.walk(tree)
        if isinstance(
            n, (ast.FunctionDef, ast.AsyncFunctionDef)
        )
    ],
    key=lambda n: n.lineno
)

print('\n[1] ENGINE FUNCTION MAP')

function_map = []

for n in functions:
    info = {
        'name': n.name,
        'first_line': n.lineno,
        'last_line': n.end_lineno
    }

    function_map.append(info)

    print(
        f"{n.lineno:04d}-{n.end_lineno:04d}",
        n.name
    )

print('\n[2] FUNCTIONS REQUIRED FOR EVENT-LEVEL REPLAY')

wanted = {
    'exact',
    'totals',
    'gains_by_site',
    'slot_matrix'
}

excerpts = []

for n in functions:
    if n.name not in wanted:
        continue

    print(
        f'\n--- FUNCTION {n.name} '
        f'LINES {n.lineno}-{n.end_lineno} ---'
    )

    for i in range(
        n.lineno,
        min(n.end_lineno, n.lineno + 79) + 1
    ):
        text = f'{i:04d} {lines[i-1]}'
        print(text[:210])
        excerpts.append(text)

    if n.end_lineno > n.lineno + 79:
        print('FUNCTION_PRINT_TRUNCATED')

print('\n[3] EVENT ID AND TRAIN/TEST DATA STRUCTURES')

patterns = re.compile(
    r'\bids\b|ids\[|incident_number|'
    r'train_jan_sep|holdout_oct_dec|'
    r'new_test|new_train|old_sel|ref_sel|'
    r'original\s*=|new\s*=|'
    r'np\.load|read_csv|checkpoint',
    re.I
)

hits = [
    i for i, line in enumerate(lines)
    if patterns.search(line)
]

indices = sorted({
    j
    for i in hits
    for j in range(
        max(0, i-1),
        min(len(lines), i+2)
    )
})

print('MATCHING_SOURCE_LINES:', len(indices))

source_excerpt = [
    f'{i+1:04d} {lines[i]}'
    for i in indices
]

for line in source_excerpt[:105]:
    print(line[:210])

if len(source_excerpt) > 105:
    print(
        'ADDITIONAL_SOURCE_LINES_SAVED:',
        len(source_excerpt)-105
    )

print('\n[4] EXISTING CHARGING CHECKPOINTS')

checkpoint_info = []

if CP.is_dir():
    entries = sorted(
        p for p in CP.rglob('*')
        if p.is_file()
    )

    print('CHECKPOINT_FILE_COUNT:', len(entries))

    for p in entries[:15]:
        info = {
            'path': str(p.relative_to(R)),
            'size_bytes': p.stat().st_size
        }

        print(
            'FILE:', info['path'],
            'SIZE_MB:',
            round(info['size_bytes']/1048576, 3)
        )

        try:
            if p.suffix.lower() == '.csv':
                with p.open(
                    encoding='utf-8-sig',
                    newline=''
                ) as f:
                    cols = next(csv.reader(f), [])
                info['columns'] = cols
                print('COLUMNS:', cols[:22])

            elif p.name.endswith('.csv.gz'):
                with gzip.open(
                    p, 'rt',
                    encoding='utf-8-sig',
                    newline=''
                ) as f:
                    cols = next(csv.reader(f), [])
                info['columns'] = cols
                print('COLUMNS:', cols[:22])

            elif p.suffix.lower() == '.json':
                if p.stat().st_size < 500000:
                    obj = json.loads(
                        p.read_text(encoding='utf-8')
                    )
                    if isinstance(obj, dict):
                        info['keys'] = list(obj)
                        print('JSON_KEYS:', list(obj)[:20])

            elif p.suffix.lower() == '.npz':
                with zipfile.ZipFile(p) as z:
                    info['array_names'] = z.namelist()
                    print(
                        'NPZ_ARRAYS:',
                        info['array_names'][:20]
                    )

        except Exception as exc:
            info['inspection_error'] = str(exc)[:120]
            print('INSPECTION_ERROR:', str(exc)[:120])

        checkpoint_info.append(info)
else:
    print('CHARGING_CHECKPOINT_DIRECTORY_NOT_FOUND')

print('\n[5] EVENT-LEVEL OUTPUT DISCOVERY')

keywords = (
    'london', 'stage16d', 'stage15g',
    'assignment', 'refit'
)

candidates = []

for base in [
    R/'results/tables',
    R/'results/audits'
]:
    if not base.is_dir():
        continue

    for p in base.rglob('*'):
        if not p.is_file():
            continue

        if not any(
            x in p.name.lower()
            for x in keywords
        ):
            continue

        if p.suffix.lower() not in (
            '.csv', '.gz', '.npz', '.parquet'
        ):
            continue

        if any(
            x in p.name.lower()
            for x in (
                'event', 'incident', 'assignment',
                'outcome', 'checkpoint'
            )
        ):
            candidates.append(p)

print('CANDIDATE_COUNT:', len(candidates))

for p in sorted(
    candidates,
    key=lambda x: x.stat().st_size,
    reverse=True
)[:18]:
    print(
        'CANDIDATE:',
        str(p.relative_to(R)),
        'MB=',
        round(p.stat().st_size/1048576, 3)
    )

O.mkdir(parents=True, exist_ok=True)

stamp = datetime.now(
    timezone.utc
).strftime('%Y%m%dT%H%M%S%fZ')

report_file = O/(
    'stage20d3_engine_inspection_' + stamp + '.json'
)

excerpt_file = O/(
    'stage20d3_engine_source_excerpt_' + stamp + '.txt'
)

report = {
    'stage': '0.20D-3',
    'engine_sha256': original_sha,
    'functions': function_map,
    'checkpoint_directory_exists': CP.is_dir(),
    'checkpoint_examples': checkpoint_info,
    'event_level_file_candidates': [
        str(p.relative_to(R))
        for p in candidates
    ],
    'simulation_executed': False,
    'upstream_files_modified': False
}

report_file.write_text(
    json.dumps(
        report, indent=2,
        ensure_ascii=False
    ) + '\n',
    encoding='utf-8'
)

excerpt_file.write_text(
    '\n'.join(
        ['ENGINE FUNCTIONS']
        + excerpts
        + ['EVENT AND TRAIN TEST REFERENCES']
        + source_excerpt
    ) + '\n',
    encoding='utf-8'
)

print('\n[6] FINAL')
print('ENGINE_UNCHANGED:', sha(SRC) == original_sha)
print('SIMULATION_EXECUTED: NO')
print('REPORT:', report_file.relative_to(R))
print('EXCERPT:', excerpt_file.relative_to(R))
print('PRISM_AND_GITHUB_UNCHANGED')
print('STAGE20D3_DONE')
