from pathlib import Path
from collections import defaultdict, Counter
from datetime import datetime, timezone
import csv, hashlib, json, math, sys

R = Path('/home/msoylu/alper/FromNCharge')
O = R / 'results/audits/stage20b'

F = {
    'session': O / 'stage20b2_session_20261123T141218686479Z.csv',
    'window': O / 'stage20b2_windows_20261123T141218686479Z.csv',
    'audit': O / 'stage20b2_audit_20261123T141218686479Z.json',
    'raw': R / 'data/processed/energy/epfl_observed_ccs_power.csv',
    'rules': R / 'results/audits/stage20a/h1_decision_rules_frozen.json'
}

def stop(message):
    sys.exit('STOP: ' + message)

def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1048576), b''):
            h.update(block)
    return h.hexdigest()

def read(path):
    with path.open(newline='', encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))

def key(a, b):
    b = str(b).strip()
    if b.endswith('.0') and b[:-2].isdigit():
        b = b[:-2]
    return str(a).strip().upper(), b

def quantile(values, p):
    z = sorted(values)
    if not z:
        return None

    t = (len(z)-1)*p
    i, j = math.floor(t), math.ceil(t)

    return (
        z[i] if i == j
        else z[i]*(j-t)+z[j]*(t-i)
    )

def stats(values):
    return {
        'n': len(values),
        'P10': quantile(values, .10),
        'P50': quantile(values, .50),
        'P90': quantile(values, .90)
    }

def soc_group(x):
    if x is None:
        return 'SOC_MISSING'
    if x < 20:
        return 'SOC_00_20'
    if x < 40:
        return 'SOC_20_40'
    if x < 60:
        return 'SOC_40_60'
    if x < 80:
        return 'SOC_60_80'
    return 'SOC_80_100'

print('=' * 70)
print('FROMNCHARGE STAGE 0.20B-3')
print('FIXED SOC AND MATCHED-WINDOW AUDIT')
print('=' * 70)

for name, path in F.items():
    if not path.is_file():
        stop('Missing input ' + name + ': ' + str(path))

hashes = {name: sha(path) for name, path in F.items()}

audit = json.loads(
    F['audit'].read_text(encoding='utf-8')
)

if audit.get('baseline_status') != 'PASS':
    stop('Stage 20B-2 baseline not verified')

S = defaultdict(dict)
W = defaultdict(dict)
counts = Counter()

for row in read(F['session']):
    group = row['group']
    k = key(row['connector'], row['session'])

    if k in S[group]:
        stop('Duplicate session ' + str((group, k)))

    S[group][k] = row

for row in read(F['window']):
    group = row['group']
    k = key(row['connector'], row['session'])

    if k not in S[group]:
        stop('Window without session')

    # Match absolute window start times to 0.01 second.
    timestamp = round(
        float(row['start_excel_serial'])*86400, 2
    )

    wk = (k, timestamp)

    if wk in W[group]:
        stop('Duplicate window timestamp')

    W[group][wk] = float(row['battery_kwh'])
    counts[group] += 1

A = 'EXCLUDE_447'
B = 'CLIP_SAME_447'
C = 'CLIP_ALL_1620'

if not (
    len(S[A]) == len(S[B]) == 447
    and len(S[C]) == 1620
    and set(S[A]) == set(S[B])
    and set(S[B]).issubset(set(S[C]))
    and counts[A] == 751
    and counts[C] == 3106
):
    stop('Cohort/window counts inconsistent with Stage20B2')

for k in S[B]:
    x = float(S[B][k]['session_median_kwh'])
    y = float(S[C][k]['session_median_kwh'])

    if abs(x-y) > 1e-9:
        stop('Shared session not identical across clip cohorts')

for group, expected in [
    (A, 7.601917),
    (B, 9.456266),
    (C, 11.140162)
]:
    values = [
        float(r['session_median_kwh'])
        for r in S[group].values()
    ]

    if abs(quantile(values, .5)-expected) > 0.00002:
        stop('Historical P50 mismatch: ' + group)

print('\n[1] COHORT VERIFICATION')
for group in [A, B, C]:
    print(
        group,
        'SESSIONS=', len(S[group]),
        'WINDOWS=', counts[group]
    )

# Use the same earliest observed raw SOC for every arm.
# This is not assumed to be physical arrival SOC.

first_soc = {}

with F['raw'].open(
    newline='', encoding='utf-8-sig'
) as f:
    for row in csv.DictReader(f):
        k = key(row['ccs'], row['session'])

        if k not in S[C]:
            continue

        try:
            t = float(row['excel_datetime_serial'])
            soc = float(row['soc_percent'])
        except (TypeError, ValueError):
            continue

        if not (
            math.isfinite(t)
            and math.isfinite(soc)
            and 0 <= soc <= 100
        ):
            continue

        if k not in first_soc or t < first_soc[k][0]:
            first_soc[k] = (t, soc)

if set(first_soc) != set(S[C]):
    stop('Missing raw-start SOC for one or more sessions')

# Compare only windows with identical absolute start times.

matched = set(W[A]).intersection(W[B])
matched_rows = []
differences = []

for k, timestamp in sorted(matched):
    x = W[A][(k, timestamp)]
    y = W[B][(k, timestamp)]

    differences.append(abs(y-x))

    matched_rows.append({
        'connector': k[0],
        'session': k[1],
        'window_start_timestamp_key': timestamp,
        'exclude_battery_kwh': x,
        'clip_battery_kwh': y,
        'clip_minus_exclude_kwh': y-x
    })

matched_sessions = {k for k, _ in matched}

print('\n[2] IDENTICAL-TIME WINDOW COMPARISON')
print('MATCHED_WINDOWS:', len(matched))
print(
    'EXCLUDE_ONLY_WINDOWS:',
    len(set(W[A])-matched)
)
print(
    'CLIP_ONLY_WINDOWS_SAME447:',
    len(set(W[B])-matched)
)
print('SESSIONS_WITH_MATCH:', len(matched_sessions))
print('SESSIONS_WITHOUT_MATCH:', 447-len(matched_sessions))

maximum_difference = (
    max(differences) if differences else None
)

print(
    'MAX_MATCHED_WINDOW_DIFFERENCE_KWH:',
    maximum_difference
)

if maximum_difference is not None and maximum_difference > 1e-5:
    stop('Identical-time windows have unexpected energy differences')

# Paired energy change over the identical 447 sessions.

paired_rows = []
deltas = []

for k in sorted(S[A]):
    x = S[A][k]
    y = S[B][k]

    ea = float(x['session_median_kwh'])
    eb = float(y['session_median_kwh'])
    soc = first_soc[k][1]
    delta = eb-ea

    deltas.append(delta)

    paired_rows.append({
        'connector': k[0],
        'session': k[1],
        'raw_first_observed_soc': soc,
        'fixed_soc_group': soc_group(soc),
        'exclude_windows': int(x['n_windows']),
        'clip_windows': int(y['n_windows']),
        'exclude_first_offset_min':
            float(x['first_eligible_window_offset_min']),
        'clip_first_offset_min':
            float(y['first_eligible_window_offset_min']),
        'exclude_session_median_kwh': ea,
        'clip_session_median_kwh': eb,
        'paired_delta_kwh': delta,
        'identical_window_found':
            int(k in matched_sessions)
    })

print('\n[3] PAIRED SESSION-MEDIAN DIFFERENCES')
print('CLIP_MINUS_EXCLUDE:', stats(deltas))
print(
    'POSITIVE:', sum(x > 1e-8 for x in deltas),
    'UNCHANGED:', sum(abs(x) <= 1e-8 for x in deltas),
    'NEGATIVE:', sum(x < -1e-8 for x in deltas)
)
print(
    'EXCLUDE_FIRST_WINDOW_OFFSET_GT0:',
    sum(
        x['exclude_first_offset_min'] > 1e-6
        for x in paired_rows
    )
)
print(
    'CLIP_FIRST_WINDOW_OFFSET_GT0:',
    sum(
        x['clip_first_offset_min'] > 1e-6
        for x in paired_rows
    )
)

# Fixed initial observed SOC: the first two groups
# use exactly the same sessions in every SOC stratum.

strata = []

for soc_bin in [
    'SOC_00_20', 'SOC_20_40',
    'SOC_40_60', 'SOC_60_80', 'SOC_80_100'
]:
    for group in [A, B, C]:
        keys = [
            k for k in S[group]
            if soc_group(first_soc[k][1]) == soc_bin
        ]

        values = [
            float(S[group][k]['session_median_kwh'])
            for k in keys
        ]

        result = {
            'group': group,
            'raw_start_soc_group': soc_bin,
            **stats(values),
            'status': (
                'ADEQUATE_N' if len(values) >= 30
                else 'DESCRIPTIVE_N_LT30'
            )
        }

        strata.append(result)

print('\n[4] FIXED RAW-START SOC P10/P50/P90')

for row in strata:
    print(row)

# Phase comparisons on the same sessions, excluding
# single-window sessions. Both >=2 and >=3 are reported.

phase_results = []

for group in [A, B, C]:
    for threshold in [2, 3]:
        subset = [
            row for row in S[group].values()
            if int(row['n_windows']) >= threshold
        ]

        first = [float(x['first_kwh']) for x in subset]
        last = [float(x['last_kwh']) for x in subset]

        delta = [
            x-y for x, y in zip(first, last)
        ]

        result = {
            'group': group,
            'minimum_windows': threshold,
            'session_count': len(subset),
            'first': stats(first),
            'last': stats(last),
            'paired_first_minus_last': stats(delta),
            'first_greater_than_last':
                sum(x > 1e-8 for x in delta),
            'first_less_than_last':
                sum(x < -1e-8 for x in delta),
            'status': (
                'ADEQUATE_N' if len(subset) >= 30
                else 'DESCRIPTIVE_N_LT30'
            )
        }

        phase_results.append(result)

print('\n[5] SAME-SESSION FIRST/LAST CONTRASTS')

for result in phase_results:
    print(json.dumps(result, ensure_ascii=False))

O.mkdir(parents=True, exist_ok=True)

stamp = datetime.now(
    timezone.utc
).strftime('%Y%m%dT%H%M%S%fZ')

paths = {
    'pairs': O / f'stage20b3_same447_pairs_{stamp}.csv',
    'matched': O / f'stage20b3_matched_windows_{stamp}.csv',
    'soc': O / f'stage20b3_fixed_soc_groups_{stamp}.csv',
    'summary': O / f'stage20b3_summary_{stamp}.json'
}

def save_csv(path, rows):
    if not rows:
        return

    with path.open(
        'x', newline='', encoding='utf-8'
    ) as f:
        writer = csv.DictWriter(
            f, fieldnames=list(rows[0])
        )
        writer.writeheader()
        writer.writerows(rows)

save_csv(paths['pairs'], paired_rows)
save_csv(paths['matched'], matched_rows)
save_csv(paths['soc'], strata)

report = {
    'stage': '0.20B-3',
    'input_sha256': hashes,
    'matched_windows': len(matched),
    'max_matched_difference_kwh': maximum_difference,
    'paired_median_delta': stats(deltas),
    'fixed_soc_strata': strata,
    'phase_results': phase_results,
    'limitations': [
        'First observed raw SOC is not verified arrival SOC.',
        'Different window anchors are not time-aligned comparisons.',
        'P10/P50/P90 are descriptive quantiles.',
        'Clipping is counterfactual, not observed charger response.'
    ]
}

paths['summary'].write_text(
    json.dumps(
        report, indent=2, ensure_ascii=False
    ) + '\n',
    encoding='utf-8'
)

print('\n[6] OUTPUT FILES')

for name, path in paths.items():
    print(name.upper() + ':', path.relative_to(R))

changed = [
    name for name, path in F.items()
    if sha(path) != hashes[name]
]

print('INPUTS_CHANGED:', changed)
print('PRISM_AND_GITHUB_UNCHANGED')
print('STAGE20B3_DONE')
