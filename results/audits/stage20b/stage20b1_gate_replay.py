from pathlib import Path
from collections import defaultdict
from datetime import datetime, timezone
import bisect, csv, hashlib, json, math, statistics, sys

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
O = R / 'results/audits/stage20b'

S = {
    'raw': R / 'data/processed/energy/epfl_observed_ccs_power.csv',
    'coverage': T / 'stage18q_epfl_verified_session_sampling_coverage.csv',
    'reference': T / 'stage18r_epfl_session_median_15min_energy.csv',
    'windows': T / 'stage18q_epfl_nonoverlap_15min_ac_input_windows.csv',
    'source': R / 'src/validation/stage18q_epfl_measured_windows.py'
}

for name, p in S.items():
    if not p.is_file():
        sys.exit('STOP_MISSING_' + name + ': ' + str(p))

def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda: f.read(1048576), b''):
            h.update(b)
    return h.hexdigest()

hashes = {n: sha(p) for n, p in S.items()}

def csvrows(p):
    with p.open(newline='', encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))

def key(a, b):
    b = str(b).strip()
    if b.endswith('.0') and b[:-2].isdigit():
        b = b[:-2]
    return str(a).strip().upper(), b

def rkey(x):
    return key(x['connector'], x['observed_session_id'])

q = csvrows(S['coverage'])
ref = csvrows(S['reference'])
old = csvrows(S['windows'])

qm = {rkey(x): x for x in q}
rm = {rkey(x): x for x in ref}
om = defaultdict(list)

for x in old:
    om[rkey(x)].append(x)

if not (
    len(q) == len(qm) == 1878
    and len(ref) == len(rm) == 447
    and len(old) == 751
    and set(om) == set(rm)
    and set(rm) <= set(qm)
):
    sys.exit('STOP: Historical source identities do not reconcile.')

raw = defaultdict(list)
malformed = 0
not_verified = 0

with S['raw'].open(newline='', encoding='utf-8-sig') as f:
    for x in csv.DictReader(f):
        k = key(x['ccs'], x['session'])
        if k not in qm:
            not_verified += 1
            continue
        try:
            t = float(x['excel_datetime_serial']) * 1440
            p = float(x['ac_power_w'])
        except (TypeError, ValueError):
            malformed += 1
            continue
        if not (math.isfinite(t) and math.isfinite(p)):
            malformed += 1
            continue
        raw[k].append((t, p))

print('STAGE20B1_GATE_REPLAY')
print('RAW_SESSIONS:', len(raw))
print('RAW_POWER_POINTS:', sum(map(len, raw.values())))
print('MALFORMED_ROWS:', malformed)
print('OUTSIDE_VERIFIED_COHORT:', not_verified)

CAP = 50000.0
GAP = 2.0
DURATION = 15.0

def energy(run, a, b):
    ts = [v[0] for v in run]
    ps = [v[1] for v in run]

    def at(t):
        j = bisect.bisect_left(ts, t)
        if j < len(ts) and abs(ts[j]-t) < 1e-8:
            return ps[j]
        if j == 0:
            return ps[0]
        if j == len(ts):
            return ps[-1]
        return ps[j-1] + (ps[j]-ps[j-1]) * (
            (t-ts[j-1])/(ts[j]-ts[j-1])
        )

    start = bisect.bisect_right(ts, a)
    stop = bisect.bisect_left(ts, b)

    z = [(a, at(a))]
    z += list(zip(ts[start:stop], ps[start:stop]))
    z += [(b, at(b))]

    total = 0.0

    for (t0, p0), (t1, p1) in zip(z, z[1:]):
        dt = t1-t0
        if dt > GAP + 1e-8 or dt < -1e-8:
            raise ValueError('Invalid measurement gap')
        total += (p0+p1)*dt/120000.0

    return total

def replay(points, mode):
    unique = []
    conflicts = 0

    for t, p in sorted(points):
        if unique and t == unique[-1][0]:
            if p != unique[-1][1]:
                conflicts += 1
            continue
        unique.append((t, p))

    if conflicts:
        return [], conflicts

    runs = []
    current = []

    for t, p in unique:
        if p < 0 or (mode == 'exclude' and p > CAP):
            if current:
                runs.append(current)
            current = []
            continue

        if mode == 'clip':
            p = min(p, CAP)

        if current and (
            t-current[-1][0] > GAP+1e-8
            or t <= current[-1][0]
        ):
            runs.append(current)
            current = []

        current.append((t, p))

    if current:
        runs.append(current)

    windows = []

    for run in runs:
        if len(run) < 2:
            continue

        a = run[0][0]
        count = math.floor(
            (run[-1][0]-a+1e-8)/DURATION
        )

        for j in range(count):
            start = a+j*DURATION
            stop = start+DURATION
            windows.append((
                start/1440.0,
                energy(run, start, stop)
            ))

    return windows, conflicts

out = {}

for mode in ['exclude', 'clip']:
    out[mode] = {}

    for k in qm:
        ww, conflicts = replay(raw.get(k, []), mode)
        vals = [w[1] for w in ww]
        positive = [v for v in vals if v > 0]

        out[mode][k] = {
            'windows': ww,
            'median_all': statistics.median(vals) if vals else None,
            'median_positive': statistics.median(positive) if positive else None,
            'conflicts': conflicts
        }

def quantile(values, q):
    z = sorted(values)
    if not z:
        return None
    x = (len(z)-1)*q
    i, j = math.floor(x), math.ceil(x)
    if i == j:
        return z[i]
    return z[i]*(j-x) + z[j]*(x-i)

print('\nORIGINAL_EXCLUDE_GATE_REPRODUCTION')
checks = {}

for convention in ['all', 'positive']:
    f = 'median_' + convention

    cohort = {
        k for k, x in out['exclude'].items()
        if x[f] is not None and x[f] > 0
    }

    differences = []

    for k in cohort & set(rm):
        differences.append(abs(
            out['exclude'][k][f]
            - float(rm[k]['session_median_ac_input_kwh'])
        ))

    checks[convention] = {
        'sessions': len(cohort),
        'windows': sum(
            len(out['exclude'][k]['windows'])
            for k in cohort
        ),
        'missing_original': len(set(rm)-cohort),
        'additional': len(cohort-set(rm)),
        'max_median_difference_kwh': (
            max(differences) if differences else None
        )
    }

    print(convention.upper(), json.dumps(checks[convention]))

chosen = next((
    name for name, x in checks.items()
    if x['sessions'] == 447
    and x['windows'] == 751
    and x['missing_original'] == 0
    and x['additional'] == 0
    and x['max_median_difference_kwh'] is not None
    and x['max_median_difference_kwh'] < 1e-5
), None)

mismatch = []
matched = 0

for k in rm:
    current = sorted(out['exclude'][k]['windows'])
    previous = sorted(
        om[k],
        key=lambda x: float(x['start_excel_serial'])
    )

    if len(current) != len(previous):
        mismatch.append({
            'key': k,
            'old_windows': len(previous),
            'replayed_windows': len(current)
        })
        continue

    for (start, value), prev in zip(current, previous):
        old_start = float(prev['start_excel_serial'])
        old_value = float(
            prev['measured_ac_input_kwh_trapezoidal']
        )

        if (
            abs(start-old_start)*86400 < 0.1
            and abs(value-old_value) < 1e-5
        ):
            matched += 1
        elif len(mismatch) < 10:
            mismatch.append({
                'key': k,
                'new_start': start,
                'old_start': old_start,
                'new_kwh': value,
                'old_kwh': old_value
            })

status = (
    'PASS'
    if chosen is not None
    and not mismatch
    and matched == 751
    else 'UNVERIFIED_STOP_BEFORE_INTERPRETATION'
)

print('MATCHED_ORIGINAL_WINDOWS:', matched)
print('WINDOW_MISMATCH_EXAMPLES:', json.dumps(mismatch[:5]))
print('BASELINE_REPLAY_STATUS:', status)

f = 'median_' + (chosen or 'positive')

base = {
    k for k, x in out['exclude'].items()
    if x[f] is not None and x[f] > 0
}

clipped = {
    k for k, x in out['clip'].items()
    if x[f] is not None and x[f] > 0
}

paired = base & clipped

print('\nPOWER_GATE_SENSITIVITY')
print('VALIDATION_STATUS:', status)
print('EXCLUDE_SESSIONS:', len(base))
print('CLIP_SESSIONS:', len(clipped))
print('ADDED_BY_CLIPPING:', len(clipped-base))
print('CLIP_WINDOWS:', sum(
    len(out['clip'][k]['windows'])
    for k in clipped
))

for name, keys, mode in [
    ('EXCLUDE', base, 'exclude'),
    ('CLIP', clipped, 'clip'),
    ('PAIRED_EXCLUDE', paired, 'exclude'),
    ('PAIRED_CLIP', paired, 'clip')
]:
    values = [
        0.90*out[mode][k][f]
        for k in keys
    ]

    qs = [
        round(quantile(values, x), 6)
        if values else None
        for x in [0.10, 0.50, 0.90]
    ]

    print(
        name,
        'N=', len(values),
        'P10_P50_P90_BATTERY_KWH=', qs
    )

O.mkdir(parents=True, exist_ok=True)
stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')

ledger = O / ('stage20b1_gate_comparison_' + stamp + '.csv')
report = O / ('stage20b1_audit_' + stamp + '.json')

fields = [
    'connector', 'session',
    'historical_447',
    'exclude_eligible', 'clip_eligible',
    'over50_count', 'historical_coverage_decision',
    'exclude_windows', 'clip_windows',
    'exclude_session_median_ac_kwh',
    'clip_session_median_ac_kwh'
]

with ledger.open('x', newline='', encoding='utf-8') as file:
    writer = csv.DictWriter(file, fieldnames=fields)
    writer.writeheader()

    for k in sorted(qm):
        x = out['exclude'][k]
        y = out['clip'][k]

        values = [
            k[0], k[1], int(k in rm),
            int(k in base), int(k in clipped),
            qm[k].get('over_50kw_points_excluded', ''),
            qm[k]['coverage_decision'],
            len(x['windows']), len(y['windows']),
            x[f], y[f]
        ]

        writer.writerow(dict(zip(fields, values)))

report.write_text(
    json.dumps({
        'stage': '0.20B-1',
        'baseline_status': status,
        'selection_convention': chosen,
        'baseline_checks': checks,
        'matched_original_windows': matched,
        'mismatch_examples': mismatch[:10],
        'exclude_sessions': len(base),
        'clip_sessions': len(clipped),
        'clip_added_sessions': len(clipped-base),
        'source_sha256': hashes,
        'warning': (
            'Do not interpret sensitivity results as confirmed '
            'unless baseline_status is PASS.'
        )
    }, indent=2) + '\n',
    encoding='utf-8'
)

print('\nOUTPUT_LEDGER:', ledger.relative_to(R))
print('OUTPUT_AUDIT:', report.relative_to(R))

print('ORIGINAL_FILES_UNCHANGED:', all(
    sha(p) == hashes[k] for k, p in S.items()
))

print('MAIN_TEX_AND_SUPPLEMENTARY_UNCHANGED')
print('STAGE20B1_DONE')
