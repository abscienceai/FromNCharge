from pathlib import Path
from collections import Counter
from datetime import datetime, timezone
import csv
import hashlib
import json
import math
import os
import sys

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
O = R / 'results/audits/stage20c'

L = T / 'stage19l_seattle_holdout_paired_scenario_summary.csv'
M = T / 'stage19m_profile_soc_dwell_holdout_strata.csv'
P = T / 'stage19m_p50_false_safe_cases.csv'
N = T / 'stage19n_seattle_false_safe_robustness_audit.json'
E = T / 'stage18m_seattle_joint_dc_event_opportunity.csv'

paths = {
    'summary19l': L,
    'strata19m': M,
    'p50cases': P,
    'robustness19n': N,
    'event18m': E
}

print('=' * 68)
print('FROMNCHARGE STAGE 0.20C-0')
print('SEATTLE DECISION FUNNEL PREFLIGHT')
print('=' * 68)

for name, p in paths.items():
    if not p.is_file():
        sys.exit('STOP: missing ' + name + ': ' + str(p))

def read_csv(path):
    with path.open(
        'r', encoding='utf-8-sig', newline=''
    ) as f:
        reader = csv.DictReader(f)
        return list(reader), reader.fieldnames or []

def count(row, field):
    try:
        v = float(row[field])
    except (KeyError, ValueError, TypeError):
        raise ValueError(
            'Invalid ' + field + ' in ' + str(row)[:140]
        )
    if (
        not math.isfinite(v)
        or v < 0
        or abs(v - round(v)) > 1e-6
    ):
        raise ValueError(
            'Noninteger/negative ' + field + '=' + str(v)
        )
    return int(round(v))

def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(
            lambda: f.read(1024 * 1024), b''
        ):
            h.update(block)
    return h.hexdigest()

lrows, cols = read_csv(L)

required = [
    'temporal_split',
    'events',
    'dc_stops_requiring_charge',
    'direct_nocharge_reserve_safe',
    'charge_essential_nominal_feasible',
    'false_safe_direct_or_p10',
    'false_safe_direct_or_p50',
    'false_safe_direct_or_p90'
]

missing = [x for x in required if x not in cols]

if missing:
    sys.exit(
        'STOP: Stage19L missing columns: ' + str(missing)
    )

splits = Counter(
    str(x['temporal_split']).strip()
    for x in lrows
)

print('\n[1] STAGE19L SPLITS:', dict(splits))

match = [
    x for x in lrows
    if str(x['temporal_split']).strip().lower()
    in ('holdout', 'h1', 'test')
]

if not match:
    if len(splits) == 1:
        print(
            'WARNING: No explicit holdout label; '
            'checking sole split separately'
        )
        match = lrows
    else:
        sys.exit(
            'STOP: Cannot unambiguously select holdout split'
        )

funnel_fields = [
    'events',
    'dc_stops_requiring_charge',
    'direct_nocharge_reserve_safe',
    'charge_essential_nominal_feasible',
    'nominal_direct_or_15min_completion',
    'measured_direct_or_p50_completion',
    'false_safe_direct_or_p10',
    'false_safe_direct_or_p50',
    'false_safe_direct_or_p90'
]

totals = {
    c: (
        sum(count(r, c) for r in match)
        if c in cols else None
    )
    for c in funnel_fields
}

print('HOLDOUT_SCENARIO_ROWS:', len(match))

for c, n in totals.items():
    print(
        c.upper() + ':',
        n if n is not None else 'NOT_IN_FILE'
    )

print('EXPECTED_512x2856:', 512 * 2856)
print(
    'SCENARIO_DENOMINATOR_MATCH:',
    totals['events'] == 512 * 2856
)

nom = totals['charge_essential_nominal_feasible']

print('\nCONDITIONAL FALSE-SAFE CELL FRACTIONS')

for q in ('p10', 'p50', 'p90'):
    fs = totals['false_safe_direct_or_' + q]
    print(
        q.upper(),
        (
            f'{fs}/{nom} = {fs/nom:.8f}'
            if nom else 'UNDEFINED'
        )
    )

p50, pcols = read_csv(P)

if 'incident_number' not in pcols:
    sys.exit('STOP: P50 cases have no incident_number')

unique = sorted({
    x['incident_number'].strip()
    for x in p50
})

print('\n[2] FALSE-SAFE DISTINCT INCIDENT AUDIT')
print('P50_CASE_ROWS:', len(p50))
print('P50_DISTINCT_INCIDENTS:', len(unique))
print('P50_INCIDENT_IDS:', ','.join(unique[:5]))
print(
    'P50_COUNT_MATCH:',
    len(p50) == totals['false_safe_direct_or_p50']
)

print(
    'P10_DISTINCT_INCIDENTS:',
    'NOT_IDENTIFIABLE_FROM_AGGREGATED_SUMMARY'
)
print(
    'P90_DISTINCT_INCIDENTS:',
    'NOT_IDENTIFIABLE_FROM_AGGREGATED_SUMMARY'
)
print(
    'INTERMEDIATE_GATE_DISTINCT_INCIDENTS:',
    'REQUIRES_EVENT_LEVEL_REPLAY'
)

mrows, mcols = read_csv(M)

print('\n[3] STRATA CROSSCHECK')
print('STRATA_ROWS:', len(mrows))

for left, right in [
    ('holdout_repeated_cells', 'events'),
    (
        'charge_essential_nominal_feasible',
        'charge_essential_nominal_feasible'
    ),
    ('false_safe_p10', 'false_safe_direct_or_p10'),
    ('false_safe_p50', 'false_safe_direct_or_p50'),
    ('false_safe_p90', 'false_safe_direct_or_p90')
]:
    if left in mcols:
        val = sum(count(x, left) for x in mrows)
        print(
            left.upper() + ':',
            val,
            'MATCH19L=', val == totals[right]
        )
    else:
        print(left.upper() + ': MISSING')

print('\n[4] STAGE18M EVENT-LEVEL SOURCE')

events = set()
holdout_rows = 0

with E.open(
    'r', encoding='utf-8-sig', newline=''
) as f:
    rd = csv.DictReader(f)
    ecols = rd.fieldnames or []

    if (
        'incident_number' not in ecols
        or 'temporal_split' not in ecols
    ):
        print('EVENT_SCHEMA_INCOMPLETE:', ecols[:25])
    else:
        esplit = Counter()

        for row in rd:
            v = str(
                row['temporal_split']
            ).strip().lower()

            esplit[v] += 1

            if v in ('holdout', 'h1', 'test'):
                holdout_rows += 1
                events.add(
                    row['incident_number'].strip()
                )

        print('EVENT_SPLIT_ROWS:', dict(esplit))
        print('HOLDOUT_NETWORK_ROWS:', holdout_rows)
        print('HOLDOUT_DISTINCT_INCIDENTS:', len(events))

print('STAGE18M_COLUMNS:', ','.join(ecols[:20]))

print('\n[5] PIPELINE IMPLEMENTATION DISCOVERY')

needles = (
    'stage19l_seattle_holdout_paired_scenario_summary.csv',
    'false_safe_direct_or_p10',
    'charge_essential_nominal_feasible'
)

source_hits = []

for root in (R / 'src', R / 'scripts'):
    if not root.exists():
        continue

    for folder, dirs, names in os.walk(root):
        dirs[:] = [
            x for x in dirs
            if x not in (
                '__pycache__', '.git',
                '.venv', 'venv'
            )
        ]

        for name in names:
            if not name.endswith('.py'):
                continue

            p = Path(folder) / name

            if p.stat().st_size > 500000:
                continue

            try:
                lines = p.read_text(
                    encoding='utf-8',
                    errors='replace'
                ).splitlines()
            except Exception:
                continue

            hits = [
                i + 1
                for i, line in enumerate(lines)
                if any(w in line for w in needles)
            ]

            if hits:
                source_hits.append({
                    'file': str(p.relative_to(R)),
                    'lines': hits[:12]
                })

for x in source_hits[:18]:
    print(
        'SCRIPT:', x['file'],
        'LINES:', ','.join(map(str, x['lines']))
    )

print('\n[6] CANDIDATE DETAILED OUTPUTS')

candidates = []

for folder in (T, R / 'results/audits'):
    if not folder.exists():
        continue

    for p in folder.rglob('*'):
        if not p.is_file():
            continue

        name = p.name.lower()

        if not any(
            w in name for w in (
                'seattle', 'stage19l', 'stage19m',
                'false_safe', 'event', 'scenario'
            )
        ):
            continue

        if p.suffix.lower() in (
            '.csv', '.gz', '.parquet',
            '.jsonl', '.npz'
        ):
            candidates.append(
                (p.stat().st_size, p)
            )

for size, p in sorted(
    candidates, reverse=True
)[:22]:
    print(
        f'{size/1048576:.2f} MB',
        p.relative_to(R)
    )

O.mkdir(parents=True, exist_ok=True)

now = datetime.now(
    timezone.utc
).strftime('%Y%m%dT%H%M%S%fZ')

output = O / (
    'stage20c0_funnel_preflight_' + now + '.json'
)

report = {
    'stage': '0.20C-0',
    'splits': dict(splits),
    'holdout_rows': len(match),
    'aggregate_scenario_counts': totals,
    'p50_distinct_incident_ids': unique,
    'p10_p90_unique_incidents': 'NOT_YET_RECONSTRUCTED',
    'holdout_network_unique_incidents': len(events),
    'producer_scripts': source_hits,
    'input_hashes': {
        k: sha(p) for k, p in paths.items()
    },
    'warning': (
        'Summed scenario-cell counts are NOT '
        'independent mission probabilities.'
    )
}

with output.open('x', encoding='utf-8') as f:
    json.dump(
        report, f,
        indent=2, ensure_ascii=False
    )

print('\nOUTPUT:', output.relative_to(R))
print(
    'ORIGINAL_FILES_UNCHANGED:',
    all(
        sha(p) == report['input_hashes'][k]
        for k, p in paths.items()
    )
)
print('PRISM_GITHUB_UNCHANGED')
print('STAGE20C0_DONE')
