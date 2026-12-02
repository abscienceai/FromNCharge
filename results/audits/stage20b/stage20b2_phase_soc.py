from pathlib import Path
from collections import defaultdict
from datetime import datetime, timezone
import bisect, csv, hashlib, json, math, statistics, sys

R = Path('/home/msoylu/alper/FromNCharge')
T, O = R/'results/tables', R/'results/audits/stage20b'

F = {
    'raw': R/'data/processed/energy/epfl_observed_ccs_power.csv',
    'coverage': T/'stage18q_epfl_verified_session_sampling_coverage.csv',
    'reference': T/'stage18r_epfl_session_median_15min_energy.csv',
    'windows': T/'stage18q_epfl_nonoverlap_15min_ac_input_windows.csv',
    'rules': R/'results/audits/stage20a/h1_decision_rules_frozen.json'
}

for n, p in F.items():
    if not p.is_file():
        sys.exit('STOP_MISSING_' + n + ': ' + str(p))

def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda: f.read(1048576), b''):
            h.update(b)
    return h.hexdigest()

hashes = {n: sha(p) for n, p in F.items()}

def read(p):
    with p.open(newline='', encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))

def key(c, s):
    s = str(s).strip()
    if s.endswith('.0') and s[:-2].isdigit():
        s = s[:-2]
    return str(c).strip().upper(), s

def rkey(r):
    return key(r['connector'], r['observed_session_id'])

q = read(F['coverage'])
r = read(F['reference'])
w = read(F['windows'])

qm = {rkey(x): x for x in q}
rm = {rkey(x): x for x in r}
wm = defaultdict(list)

for x in w:
    wm[rkey(x)].append(x)

if not (
    len(q) == len(qm) == 1878
    and len(r) == len(rm) == 447
    and len(w) == 751
    and set(wm) == set(rm)
    and set(rm) <= set(qm)
):
    sys.exit('STOP: Historical cohorts do not reconcile')

raw = defaultdict(list)
missing_soc = 0
invalid_soc = 0
bad = 0

with F['raw'].open(newline='', encoding='utf-8-sig') as f:
    for x in csv.DictReader(f):
        k = key(x['ccs'], x['session'])
        if k not in qm:
            continue

        try:
            t = float(x['excel_datetime_serial']) * 1440
            p = float(x['ac_power_w'])
            if not (math.isfinite(t) and math.isfinite(p)):
                raise ValueError()
        except (ValueError, TypeError):
            bad += 1
            continue

        try:
            soc = float(x.get('soc_percent', ''))
            if not math.isfinite(soc) or not 0 <= soc <= 100:
                soc = None
                invalid_soc += 1
        except (ValueError, TypeError):
            soc = None
            missing_soc += 1

        raw[k].append((t, p, soc))

if len(raw) != 1878 or bad:
    sys.exit('STOP: Raw data mismatch')

def integrate(run, a, b):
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

    lo = bisect.bisect_right(ts, a)
    hi = bisect.bisect_left(ts, b)

    knots = (
        [(a, at(a))]
        + list(zip(ts[lo:hi], ps[lo:hi]))
        + [(b, at(b))]
    )

    value = 0
    for (t0, p0), (t1, p1) in zip(knots, knots[1:]):
        dt = t1-t0
        if dt > 2+1e-8 or dt < -1e-8:
            raise ValueError('Gap')
        value += (p0+p1)*dt/120000

    return value

def replay(points, mode):
    u = []
    conflict = False

    for t, p, soc in sorted(points, key=lambda x: x[0]):
        if u and t == u[-1][0]:
            if p != u[-1][1]:
                conflict = True
            continue
        u.append((t, p, soc))

    if conflict:
        return []

    runs = []
    current = []

    for t, p, soc in u:
        if p < 0 or (mode == 'exclude' and p > 50000):
            if current:
                runs.append(current)
            current = []
            continue

        p = min(p, 50000) if mode == 'clip' else p

        if current and (
            t-current[-1][0] > 2+1e-8
            or t <= current[-1][0]
        ):
            runs.append(current)
            current = []

        current.append((t, p, soc))

    if current:
        runs.append(current)

    result = []

    for run in runs:
        if len(run) < 2:
            continue

        start0 = run[0][0]
        count = math.floor(
            (run[-1][0]-start0+1e-8)/15
        )

        for i in range(count):
            a = start0+15*i
            b = a+15
            v = integrate(run, a, b)

            sample = next(
                (
                    (soc, max(0, t-a))
                    for t, _, soc in run
                    if t+1e-8 >= a
                    and t <= b+1e-8
                    and soc is not None
                ),
                (None, None)
            )

            result.append({
                'start': a/1440,
                'ac': v,
                'battery': 0.9*v,
                'soc': sample[0],
                'soc_delay': sample[1],
                'offset_min': a-u[0][0]
            })

    return result

def dist(values):
    z = sorted(values)
    n = len(z)

    if not n:
        return {
            'n': 0,
            'P10': None,
            'P50': None,
            'P90': None
        }

    def quantile(p):
        pos = (n-1)*p
        i = math.floor(pos)
        j = math.ceil(pos)
        return (
            z[i] if i == j
            else z[i]*(j-pos)+z[j]*(pos-i)
        )

    return {
        'n': n,
        'P10': round(quantile(.1), 6),
        'P50': round(quantile(.5), 6),
        'P90': round(quantile(.9), 6)
    }

def bin_soc(x):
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

a = {
    m: {k: replay(raw[k], m) for k in qm}
    for m in ['exclude', 'clip']
}

ex = {
    k for k, v in a['exclude'].items()
    if v and statistics.median(x['ac'] for x in v) > 0
}

cl = {
    k for k, v in a['clip'].items()
    if v and statistics.median(x['ac'] for x in v) > 0
}

maxdiff = max(
    abs(
        statistics.median(
            x['ac'] for x in a['exclude'][k]
        )
        - float(rm[k]['session_median_ac_input_kwh'])
    )
    for k in rm
)

matched = 0
mismatch = 0

for k in rm:
    old = sorted(
        wm[k],
        key=lambda x: float(x['start_excel_serial'])
    )
    new = sorted(
        a['exclude'][k],
        key=lambda x: x['start']
    )

    if len(old) != len(new):
        mismatch += 1
        continue

    for x, y in zip(old, new):
        if (
            abs(
                y['start']
                - float(x['start_excel_serial'])
            )*86400 < .1
            and abs(
                y['ac']
                - float(
                    x['measured_ac_input_kwh_trapezoidal']
                )
            ) < 1e-5
        ):
            matched += 1
        else:
            mismatch += 1

status = (
    'PASS'
    if (
        ex == set(rm)
        and len(cl) == 1620
        and sum(len(a['exclude'][k]) for k in ex) == 751
        and sum(len(a['clip'][k]) for k in cl) == 3106
        and matched == 751
        and mismatch == 0
        and maxdiff < 1e-5
    )
    else 'FAIL_STOP'
)

print('STAGE20B2_PHASE_SOC')
print('BASELINE_REPLAY_STATUS:', status)
print('ORIGINAL_WINDOWS_MATCHED:', matched, '/751')
print('ORIGINAL_MAX_MEDIAN_DELTA_KWH:', maxdiff)
print('EXCLUDE_SESSIONS:', len(ex))
print('CLIP_SESSIONS:', len(cl))
print('SOC_MISSING_RAW_ROWS:', missing_soc)
print('SOC_INVALID_RAW_ROWS:', invalid_soc)

if status != 'PASS':
    sys.exit(4)

summary = {
    'stage': '0.20B-2',
    'baseline_status': status,
    'input_sha256': hashes,
    'SOC_definition': (
        'First observed SOC inside the first eligible '
        '15-minute window, not necessarily arrival SOC'
    ),
    'phase_definition': (
        'First/middle/last eligible windows, not necessarily '
        'early/middle/late physical charging session'
    ),
    'minimum_SOC_group_n': 30,
    'groups': {}
}

rows = []
window_rows = []

groups = [
    ('EXCLUDE_447', 'exclude', ex),
    ('CLIP_SAME_447', 'clip', ex),
    ('CLIP_ALL_1620', 'clip', cl)
]

for name, mode, cohort in groups:
    series = {
        k: [] for k in [
            'session_median', 'first', 'middle', 'last'
        ]
    }

    strata = defaultdict(list)
    one = 0
    socn = 0
    offsets = []

    for k in sorted(cohort):
        ww = a[mode][k]
        n = len(ww)
        middle = ww[(n-1)//2]

        picks = {
            'first': ww[0],
            'middle': middle,
            'last': ww[-1]
        }

        med = statistics.median(
            x['battery'] for x in ww
        )

        series['session_median'].append(med)

        for phase, win in picks.items():
            series[phase].append(win['battery'])

        one += (n == 1)

        firstsoc = ww[0]['soc']
        socn += (firstsoc is not None)

        strata[bin_soc(firstsoc)].append(med)
        offsets.append(ww[0]['offset_min'])

        rows.append({
            'group': name,
            'connector': k[0],
            'session': k[1],
            'n_windows': n,
            'first_kwh': ww[0]['battery'],
            'middle_kwh': middle['battery'],
            'last_kwh': ww[-1]['battery'],
            'session_median_kwh': med,
            'first_eligible_window_soc_percent': firstsoc,
            'first_eligible_window_soc_observation_delay_min':
                ww[0]['soc_delay'],
            'soc_group': bin_soc(firstsoc),
            'first_eligible_window_offset_min':
                ww[0]['offset_min']
        })

        for i, win in enumerate(ww):
            window_rows.append({
                'group': name,
                'connector': k[0],
                'session': k[1],
                'window_number': i+1,
                'n_windows': n,
                'start_excel_serial': win['start'],
                'battery_kwh': win['battery'],
                'first_observed_soc_percent': win['soc'],
                'soc_observation_delay_min':
                    win['soc_delay'],
                'offset_from_raw_start_min':
                    win['offset_min']
            })

    summary['groups'][name] = {
        'n_sessions': len(cohort),
        'one_window_sessions': one,
        'observed_SOC_sessions': socn,
        'median_first_eligible_window_offset_min':
            statistics.median(offsets),
        'phase': {
            p: dist(v)
            for p, v in series.items()
        },
        'SOC_groups': {
            b: {
                **dist(v),
                'status': (
                    'N_OK' if len(v) >= 30
                    else 'DESCRIPTIVE_N_LT30'
                )
            }
            for b, v in sorted(strata.items())
        }
    }

print('\n[1] PHASE P10 P50 P90, kWh')

for name, g in summary['groups'].items():
    print(
        'GROUP:', name,
        'N=', g['n_sessions'],
        'ONE_WINDOW=', g['one_window_sessions'],
        'SOC_AVAILABLE=', g['observed_SOC_sessions']
    )

    for p, d in g['phase'].items():
        print(' ', p.upper(), d)

    print(
        'MEDIAN_FIRST_ELIGIBLE_OFFSET_MIN:',
        round(
            g['median_first_eligible_window_offset_min'],
            2
        )
    )

print('\n[2] SOC GROUP P10 P50 P90, kWh')

for name, g in summary['groups'].items():
    print('GROUP:', name)
    for b, d in g['SOC_groups'].items():
        print(' ', b, d)

print('\nCAUTION: One-window sessions appear in all three phases.')
print('CAUTION: First eligible window need not be early in the real charging session.')

O.mkdir(parents=True, exist_ok=True)

stamp = datetime.now(
    timezone.utc
).strftime('%Y%m%dT%H%M%S%fZ')

def save_csv(path, data):
    with path.open(
        'x', encoding='utf-8', newline=''
    ) as f:
        writer = csv.DictWriter(
            f, fieldnames=list(data[0])
        )
        writer.writeheader()
        writer.writerows(data)

sp = O/('stage20b2_session_'+stamp+'.csv')
wp = O/('stage20b2_windows_'+stamp+'.csv')
jp = O/('stage20b2_audit_'+stamp+'.json')

save_csv(sp, rows)
save_csv(wp, window_rows)

jp.write_text(
    json.dumps(
        summary, indent=2, ensure_ascii=False
    )+'\n',
    encoding='utf-8'
)

print('\nORIGINAL_INPUTS_UNCHANGED:', all(
    sha(p) == hashes[k]
    for k, p in F.items()
))
print('SESSION_TABLE:', sp.relative_to(R))
print('WINDOW_TABLE:', wp.relative_to(R))
print('AUDIT_JSON:', jp.relative_to(R))
print('MANUSCRIPT_AND_GITHUB_UNCHANGED')
print('STAGE20B2_DONE')
