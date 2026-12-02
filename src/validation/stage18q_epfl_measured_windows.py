#!/usr/bin/env python3
"""FromNCharge 0.18Q: EPFL measured 15-minute AC energy windows.

No missing-time filling, DC battery energy assertion,
Seattle charger compatibility assumption, or raw modification.
"""
import bisect
import csv
import hashlib
import io
import json
import math
import statistics
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'

P = T / 'stage18p_measured_charging_readiness_audit.json'
N = T / 'stage18n_seattle_joint_energy_independent_audit.json'
O = T / 'stage18o_seattle_joint_mechanism_milestone_audit.json'
F = T / 'stage09f_verified_energy.json'
R2 = T / 'stage17r2_sf_epfl_coverage_correction_audit.json'

POWER = R / 'data/processed/energy/epfl_observed_ccs_power.csv'
CROSS = T / 'epfl_verified_session_crosswalk.csv'
LINK = T / 'epfl_ccs_session_linkage.csv'
OLD_QC = T / 'stage17r2_sf_epfl_coverage_qc.csv'

BOOK1 = R / 'data/raw/energy/epfl_dc/Measurement_data.xlsx'
BOOK2 = R / 'data/raw/energy/epfl_dc/Session_data.xlsx'

SESSION_OUT = T / 'stage18q_epfl_verified_session_sampling_coverage.csv'
WINDOW_OUT = T / 'stage18q_epfl_nonoverlap_15min_ac_input_windows.csv'
AUDIT_OUT = T / 'stage18q_epfl_measured_15min_coverage_audit.json'

WINDOW_MIN = 15.0
MAX_GAP_MIN = 2.0
POWER_MAX_W = 50000.0


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1048576), b''):
            h.update(chunk)
    return h.hexdigest()


def audit(path, status=None):
    if not path.is_file():
        raise RuntimeError('Missing audit: ' + str(path))

    d = json.loads(path.read_text(encoding='utf-8'))

    if status and d.get('status') != status:
        raise RuntimeError('Unexpected audit status: ' + str(path))

    return d


def connector(s):
    return (
        str(s or '')
        .upper()
        .replace(' ', '')
        .replace('-', '')
        .replace('_', '')
        .strip()
    )


def canonical(s):
    s = str(s or '').strip()

    if not s:
        return ''

    try:
        d = Decimal(s)
        if d.is_finite():
            return format(d.normalize(), 'f')
    except InvalidOperation:
        pass

    return s


def num(value):
    try:
        v = float(str(value).strip())
        return v if math.isfinite(v) else None
    except (ValueError, TypeError):
        return None


def read_csv(path, required):
    if not path.is_file():
        raise RuntimeError('Source missing: ' + str(path))

    with path.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        missing = set(required) - set(reader.fieldnames or [])

        if missing:
            raise RuntimeError(
                'Missing columns: ' + str(path) + ' ' + repr(missing)
            )

        return list(reader)


def percentile(values, q):
    if not values:
        return None

    ordered = sorted(values)
    pos = (len(ordered) - 1) * q
    lower = int(pos)
    alpha = pos - lower

    return (
        ordered[lower] * (1 - alpha)
        + ordered[min(lower + 1, len(ordered) - 1)] * alpha
    )


def fmt(value, decimals=6):
    if value is None or not math.isfinite(value):
        return ''
    return f'{value:.{decimals}f}'


def immutable(path, payload):
    if path.exists():
        if path.read_bytes() != payload:
            raise RuntimeError(
                'Refusing to overwrite existing different output: '
                + str(path)
            )
        return 'IDENTICAL_REUSED'

    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(payload)
    tmp.replace(path)
    return 'CREATED'


def csv_payload(rows, columns):
    buf = io.StringIO(newline='')
    w = csv.DictWriter(
        buf,
        fieldnames=columns,
        lineterminator='\n'
    )
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue().encode('utf-8')


def integrate(run, start, stop):
    """Piecewise trapezoidal AC meter input from real observations."""
    times = [p[0] for p in run]
    powers = [p[1] for p in run]

    if start < times[0] - 1e-7 or stop > times[-1] + 1e-7:
        raise RuntimeError('Integration endpoint not covered')

    def power_at(t):
        j = bisect.bisect_left(times, t)

        if j < len(times) and abs(times[j] - t) < 1e-7:
            return powers[j]

        if j == len(times) and abs(t - times[-1]) < 1e-7:
            return powers[-1]

        if j == 0 or j >= len(times):
            raise RuntimeError('No measured bracket for interpolation')

        gap = times[j] - times[j - 1]

        if gap > MAX_GAP_MIN + 1e-8:
            raise RuntimeError('Forbidden interpolation across gap')

        return (
            powers[j - 1]
            + (powers[j] - powers[j - 1])
            * (t - times[j - 1]) / gap
        )

    left = bisect.bisect_right(times, start)
    right = bisect.bisect_left(times, stop)

    knots = [(start, power_at(start))]
    knots.extend(run[left:right])
    knots.append((stop, power_at(stop)))

    energy_wh = 0.0
    biggest_gap = 0.0

    for (t1, p1), (t2, p2) in zip(knots, knots[1:]):
        gap = max(0.0, t2 - t1)

        if gap > MAX_GAP_MIN + 1e-8:
            raise RuntimeError('Large gap in accepted window')

        energy_wh += 0.5 * (p1 + p2) * gap / 60
        biggest_gap = max(biggest_gap, gap)

    if (
        energy_wh < -1e-8
        or energy_wh > POWER_MAX_W * (stop - start) / 60 + 1e-5
    ):
        raise RuntimeError('Integrated energy beyond accepted bounds')

    return energy_wh / 1000, biggest_gap


def make_windows(samples):
    """Exclude invalid points and discontinuities; never fill gaps."""
    invalid = 0
    negative = 0
    above_50kw = 0
    duplicates = 0
    conflicts = 0

    unique = []
    last_t = None
    last_p = None

    for t, p in sorted(samples, key=lambda x: x[0]):
        if last_t is not None and abs(t - last_t) <= 1e-7:
            duplicates += 1

            if (
                (p is None) != (last_p is None)
                or (
                    p is not None
                    and last_p is not None
                    and abs(p - last_p) > 1
                )
            ):
                conflicts += 1

            continue

        last_t, last_p = t, p
        unique.append((t, p))

        if p is None:
            invalid += 1
        elif p < 0:
            negative += 1
        elif p > POWER_MAX_W:
            above_50kw += 1

    # Conflicting duplicates cannot be resolved without source inspection.
    if conflicts:
        return [], {
            'invalid': invalid,
            'negative': negative,
            'above_50kw': above_50kw,
            'duplicates': duplicates,
            'conflicts': conflicts,
            'valid_points': 0,
            'median_gap': None,
            'p90_gap': None,
            'span': (
                unique[-1][0] - unique[0][0]
                if unique else None
            )
        }

    runs = []
    current = []
    gaps = []
    valid_count = 0

    for t, p in unique:
        if p is None or p < 0 or p > POWER_MAX_W:
            if current:
                runs.append(current)
            current = []
            continue

        valid_count += 1

        if current:
            gap = t - current[-1][0]
            gaps.append(gap)

            if gap > MAX_GAP_MIN + 1e-8 or gap <= 0:
                runs.append(current)
                current = []

        current.append((t, p))

    if current:
        runs.append(current)

    windows = []

    for run in runs:
        if len(run) < 2:
            continue

        first = run[0][0]
        last = run[-1][0]

        count = int(
            math.floor((last - first + 1e-8) / WINDOW_MIN)
        )

        for i in range(count):
            start = first + i * WINDOW_MIN
            end = start + WINDOW_MIN

            kwh, gap = integrate(run, start, end)
            windows.append((start, end, kwh, gap))

    return windows, {
        'invalid': invalid,
        'negative': negative,
        'above_50kw': above_50kw,
        'duplicates': duplicates,
        'conflicts': conflicts,
        'valid_points': valid_count,
        'median_gap': percentile(gaps, .5),
        'p90_gap': percentile(gaps, .9),
        'span': (
            unique[-1][0] - unique[0][0]
            if unique else None
        )
    }


def selftest():
    points = [(float(i), 10000.) for i in range(16)]
    energy, gap = integrate(points, 0., 15.)

    if abs(energy - 2.5) > 1e-10 or gap > 1.000001:
        raise RuntimeError('Constant power integration test failed')

    windows, _ = make_windows(
        [(float(i), 10000.) for i in range(31)]
    )

    if (
        len(windows) != 2
        or any(abs(w[2] - 2.5) > 1e-10 for w in windows)
    ):
        raise RuntimeError('Nonoverlapping windows test failed')

    gaps = (
        [(float(i), 10000.) for i in range(8)]
        + [(float(i), 10000.) for i in range(11, 20)]
    )

    windows, _ = make_windows(gaps)

    if windows:
        raise RuntimeError('Missing-time rejection test failed')

    print(
        'INTEGRATION_AND_GAP_REJECTION_SELFTEST: PASSED',
        flush=True
    )


def main():
    print('========== FROMNCHARGE STAGE 0.18Q ==========', flush=True)

    selftest()

    p = audit(
        P, 'CHARGING_MEASUREMENT_ARTIFACT_PROVENANCE_GATE_AUDITED'
    )
    n = audit(
        N, 'SEATTLE_119_JOINT_CELL_ARRIVAL_RESERVE_EFFECTS_INDEPENDENTLY_AUDITED'
    )
    o = audit(
        O, 'SEATTLE_PAIRED_DC_SOURCE_SHIFT_AND_TURKISH_RESULTS_DRAFT_AUDITED'
    )

    f = audit(F)
    r2 = audit(
        R2,
        'SF_EPFL_EXPLICIT_COVERAGE_CORRECTED_COMPARISON_AUDITED'
    )

    if (
        p['source_18n_audit_sha256'] != sha(N)
        or p['source_18o_audit_sha256'] != sha(O)
        or o['upstream_audit_sha256']['n'] != sha(N)
    ):
        raise RuntimeError('0.18N-P lineage mismatch')

    for fp in (POWER, CROSS, LINK, OLD_QC, BOOK1, BOOK2):
        if not fp.is_file():
            raise RuntimeError('Measurement source missing: ' + str(fp))

    print('SOURCE_LINEAGE_18N_TO_18P: VERIFIED', flush=True)
    print('STAGE09F_AUDIT_KEYS:', sorted(f), flush=True)
    print('STAGE17R2_AUDIT_KEYS:', sorted(r2), flush=True)
    print('KIT_HF_FULL_READ: NO', flush=True)

    cross = read_csv(
        CROSS,
        ('connector', 'observed_session_id', 'official_session_id')
    )

    link = read_csv(
        LINK,
        ('ccs', 'session')
    )

    old_qc = read_csv(
        OLD_QC,
        ('source', 'session_key', 'coverage_status', 'qc_decision')
    )

    if len(cross) != 1878:
        raise RuntimeError(
            'Unexpected verified EPFL crosswalk count: '
            + str(len(cross))
        )

    verified = {}

    for row in cross:
        key = (
            connector(row['connector']),
            canonical(row['observed_session_id'])
        )

        if not all(key) or key in verified:
            raise RuntimeError('Duplicate/blank crosswalk key')

        if not row['official_session_id'].strip():
            raise RuntimeError('Missing official session ID')

        verified[key] = row

    link_keys = {
        (
            connector(r['ccs']),
            canonical(r['session'])
        )
        for r in link
    }

    print(
        'VERIFIED_EPFL_CROSSWALK_SESSIONS:',
        len(verified),
        flush=True
    )
    print(
        'SESSION_LINKAGE_ROWS:',
        len(link),
        'UNIQUE_KEYS:',
        len(link_keys),
        flush=True
    )
    print(
        'STAGE17R2_QC_DECISIONS:',
        dict(Counter(r['qc_decision'] for r in old_qc)),
        flush=True
    )

    measurements = defaultdict(list)
    total_rows = 0
    bad_time = 0
    missing_power = 0

    with POWER.open(
        encoding='utf-8-sig',
        newline=''
    ) as f:
        reader = csv.DictReader(f)

        required = {
            'ccs', 'session',
            'excel_datetime_serial', 'ac_power_w'
        }

        if not required.issubset(reader.fieldnames or []):
            raise RuntimeError('Measured-power CSV schema changed')

        for row in reader:
            total_rows += 1

            key = (
                connector(row['ccs']),
                canonical(row['session'])
            )

            serial = num(row['excel_datetime_serial'])

            if (
                serial is None
                or serial < 20000
                or serial > 100000
            ):
                bad_time += 1
                continue

            power = num(row['ac_power_w'])

            if power is None:
                missing_power += 1

            measurements[key].append(
                (serial * 1440., power)
            )

    matched = set(measurements) & set(verified)
    extra = set(measurements) - set(verified)
    absent = set(verified) - set(measurements)

    print('OBSERVED_POWER_ROWS:', total_rows, flush=True)
    print('BAD_TIMESTAMP_ROWS:', bad_time, flush=True)
    print('INVALID_POWER_VALUES:', missing_power, flush=True)
    print(
        'MEASURED_SESSION_KEYS:',
        len(measurements),
        'MATCHED_VERIFIED:',
        len(matched),
        'UNMATCHED:',
        len(extra),
        'VERIFIED_WITHOUT_POWER:',
        len(absent),
        flush=True
    )
    print('SAMPLE_UNMATCHED_KEYS:', sorted(extra)[:8], flush=True)

    session_rows = []
    window_rows = []
    quality = Counter()
    connector_windows = Counter()

    for key in sorted(verified):
        reference = verified[key]
        source_points = measurements.get(key, [])

        windows, qc = make_windows(source_points)

        for i, (start, end, kwh, gap) in enumerate(windows, 1):
            window_rows.append({
                'connector': key[0],
                'observed_session_id': key[1],
                'official_session_id':
                    reference['official_session_id'],
                'window_number': i,
                'start_excel_serial': fmt(start / 1440, 10),
                'end_excel_serial': fmt(end / 1440, 10),
                'duration_min': 15,
                'max_observation_gap_min': fmt(gap),
                'measured_ac_input_kwh_trapezoidal':
                    fmt(kwh, 8),
                'positive_energy':
                    'YES' if kwh > 1e-8 else 'NO',
                'power_50kw_gate_applied': 'YES',
                'battery_delivered_energy_verified': 'NO'
            })

        if not source_points:
            status = 'NO_POWER_POINTS'
        elif qc['conflicts']:
            status = 'CONFLICTING_TIMESTAMPS_EXCLUDED'
        elif windows:
            status = 'COMPLETE_15MIN_WINDOWS'
        else:
            status = 'INSUFFICIENT_CONTIGUOUS_COVERAGE'

        quality[status] += 1
        connector_windows[key[0]] += len(windows)

        session_rows.append({
            'connector': key[0],
            'observed_session_id': key[1],
            'official_session_id':
                reference['official_session_id'],
            'raw_power_points': len(source_points),
            'accepted_power_points': qc['valid_points'],
            'invalid_power_points': qc['invalid'],
            'negative_power_points': qc['negative'],
            'over_50kw_points_excluded': qc['above_50kw'],
            'duplicated_timestamps': qc['duplicates'],
            'conflicting_timestamps': qc['conflicts'],
            'median_sample_gap_min': fmt(qc['median_gap']),
            'p90_sample_gap_min': fmt(qc['p90_gap']),
            'observed_span_min': fmt(qc['span']),
            'complete_15min_windows': len(windows),
            'positive_energy_windows':
                sum(w[2] > 1e-8 for w in windows),
            'coverage_decision': status,
            'in_existing_linkage_table':
                'YES' if key in link_keys else 'NO'
        })

    if len(session_rows) != 1878:
        raise RuntimeError('Verified cohort not preserved')

    session_columns = list(session_rows[0])

    window_columns = [
        'connector', 'observed_session_id',
        'official_session_id', 'window_number',
        'start_excel_serial', 'end_excel_serial',
        'duration_min', 'max_observation_gap_min',
        'measured_ac_input_kwh_trapezoidal',
        'positive_energy', 'power_50kw_gate_applied',
        'battery_delivered_energy_verified'
    ]

    session_status = immutable(
        SESSION_OUT,
        csv_payload(session_rows, session_columns)
    )

    window_status = immutable(
        WINDOW_OUT,
        csv_payload(window_rows, window_columns)
    )

    inputs = (
        POWER, CROSS, LINK, OLD_QC, BOOK1, BOOK2, F, R2
    )

    report = {
        'stage': '0.18Q',
        'status':
            'EPFL_VERIFIED_SESSION_15MIN_MEASURED_AC_WINDOW_COVERAGE_AUDITED',
        'source_18p_sha256': sha(P),
        'source_18n_sha256': sha(N),
        'source_18o_sha256': sha(O),
        'input_sha256': {
            str(x.relative_to(R)): sha(x)
            for x in inputs
        },
        'stage09f_status': audit(F).get('status'),
        'stage17r2_status': r2.get('status'),
        'verified_crosswalk_sessions': len(verified),
        'power_measurement_rows': total_rows,
        'matched_measured_sessions': len(matched),
        'unmatched_measured_session_keys': len(extra),
        'verified_sessions_without_power': len(absent),
        'session_coverage_status': dict(quality),
        'complete_15min_windows': len(window_rows),
        'positive_energy_windows':
            sum(r['positive_energy'] == 'YES' for r in window_rows),
        'windows_by_connector': dict(connector_windows),
        'maximum_allowed_measurement_gap_minutes': MAX_GAP_MIN,
        'measurement_power_ceiling_w': POWER_MAX_W,
        'session_csv': str(SESSION_OUT.relative_to(R)),
        'session_sha256': sha(SESSION_OUT),
        'window_csv': str(WINDOW_OUT.relative_to(R)),
        'window_sha256': sha(WINDOW_OUT),
        'scientific_limits': {
            'missing_intervals_filled': False,
            'power_above_50kw_clipped': False,
            'nonoverlapping_window_design': True,
            'ac_meter_energy_not_battery_dc_energy': True,
            'observed_seattle_emergency_ev_charging': False,
            'actual_charger_compatibility_verified': False,
            'kit_hf_entire_file_read': False,
            'previous_results_modified': False,
            'raw_data_modified': False,
            'manuscript_modified': False
        }
    }

    audit_status = immutable(
        AUDIT_OUT,
        (
            json.dumps(
                report,
                ensure_ascii=False,
                sort_keys=True,
                indent=2
            ) + '\n'
        ).encode('utf-8')
    )

    energies = [
        float(r['measured_ac_input_kwh_trapezoidal'])
        for r in window_rows
    ]

    print('SESSION_COVERAGE_STATUS:', dict(quality), flush=True)
    print(
        'COMPLETE_15MIN_AC_WINDOWS:',
        len(window_rows),
        flush=True
    )
    print(
        'POSITIVE_ENERGY_WINDOWS:',
        report['positive_energy_windows'],
        flush=True
    )
    print(
        'WINDOWS_PER_CONNECTOR:',
        dict(connector_windows),
        flush=True
    )
    print(
        'MEASURED_15MIN_ENERGY_KWH_MEDIAN:',
        fmt(percentile(energies, .5)),
        flush=True
    )
    print(
        'MEASURED_15MIN_ENERGY_KWH_P90:',
        fmt(percentile(energies, .9)),
        flush=True
    )

    print('\n========== FINAL 0.18Q ==========', flush=True)
    print('STATUS:', report['status'])
    print('CROSSWALK_VERIFIED_SESSIONS:', len(verified))
    print('MATCHED_POWER_SESSIONS:', len(matched))
    print('WINDOWS_15MIN:', len(window_rows))
    print('SESSION_CSV_STATUS:', session_status)
    print('WINDOW_CSV_STATUS:', window_status)
    print('AUDIT_STATUS:', audit_status)
    print('SESSION_SHA256:', sha(SESSION_OUT))
    print('WINDOW_SHA256:', sha(WINDOW_OUT))
    print('AUDIT_SHA256:', sha(AUDIT_OUT))
    print('DELIVERED_DC_ENERGY_VERIFIED: NO')
    print('KIT_HF_FULL_READ_PERFORMED: NO')
    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('GITHUB_UPLOAD_PERFORMED: NO')
    print('========== REPORT END ==========', flush=True)


if __name__ == '__main__':
    main()
