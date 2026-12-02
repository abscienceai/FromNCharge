#!/usr/bin/env python3
"""FromNCharge 0.19F.

Independently recompute Stage 18Q accepted 15-minute windows
from the original processed EPFL power observations.

Compare trapezoidal integration against left-hold integration
on identical observed intervals.

No imputation over gaps >2 minutes.
No assumption that this reproduces London's first-window rule.
No changes to any previous data or result.
"""
import bisect
import csv
import hashlib
import io
import json
import math
import os
import statistics
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge').resolve()
T = ROOT / 'results/tables'

E = T / 'stage19e_epfl_timestamp_preflight_audit.json'
D = T / 'stage19d_epfl_session_join_audit.json'

OUT = T / 'stage19f_same_window_replay_audit.json'
DETAIL = T / 'stage19f_same_window_integration_comparison.csv'

EXPECTED_E_SHA = (
    '193cedda28da7d111384e24e947c36095dcd9c4bd0a57dae1cadf905b7508194'
)

EXPECTED_SEATTLE_ENGINE_SHA = (
    '52f9319c39d5442bba61ff4663a535ce6d22d42e00e988d4ee4131d1773d8e0a'
)

MAX_GAP_MIN = 2.000001
MAX_POWER_W = 50000.0
TIME_TOL_MIN = 0.00001
ENERGY_TOL_KWH = 0.001


def need(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(
            lambda: stream.read(1048576), b''
        ):
            h.update(chunk)
    return h.hexdigest()


def checked(relative, digest):
    p = (ROOT / relative).resolve()
    need(
        p.is_relative_to(ROOT)
        and p.is_file()
        and not p.is_symlink(),
        'MISSING_OR_UNSAFE: ' + str(relative)
    )
    need(
        sha(p) == digest,
        'SOURCE_SHA256_CHANGED: ' + str(relative)
    )
    return p


def loadcsv(path, expected):
    with path.open(
        newline='',
        encoding='utf-8-sig'
    ) as f:
        reader = csv.DictReader(f)
        columns = reader.fieldnames or []
        need(
            len(columns) == len(set(columns))
            and set(expected) <= set(columns),
            'CSV_SCHEMA_CHANGED: ' + str(path)
        )
        rr = list(reader)
    need(
        all(
            None not in r
            and None not in r.values()
            for r in rr
        ),
        'MALFORMED_CSV: ' + str(path)
    )
    return rr


def number(value):
    try:
        x = float(value)
        if math.isfinite(x):
            return x
    except (ValueError, TypeError):
        pass
    return None


def key(connector, sid):
    return (
        connector.strip().casefold(),
        sid.strip()
    )


def minute(serial):
    x = number(serial)
    need(x is not None, 'INVALID_EXCEL_TIMESTAMP')
    return x * 1440.0


def distribution(v):
    if not v:
        return None

    v = sorted(v)
    n = len(v)

    def percentile(q):
        index = (n - 1) * q
        lo = math.floor(index)
        hi = math.ceil(index)
        return v[lo] + (index - lo) * (
            v[hi] - v[lo]
        )

    return {
        'n': n,
        'minimum': v[0],
        'p10': percentile(0.10),
        'median': percentile(0.50),
        'p90': percentile(0.90),
        'maximum': v[-1]
    }


def once(path, payload):
    if path.exists():
        need(
            path.read_bytes() == payload,
            'REFUSE_NONIDENTICAL_EXISTING_OUTPUT: '
            + str(path)
        )
        return 'IDENTICAL_REUSED'

    temp = path.with_name(path.name + '.tmp')
    need(not temp.exists(), 'TEMP_FILE_EXISTS')

    try:
        temp.write_bytes(payload)
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()

    return 'CREATED'


def csvbytes(rows):
    need(rows, 'EMPTY_WINDOW_RESULTS')
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(
        stream,
        fieldnames=list(rows[0]),
        lineterminator='\n'
    )
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode('utf-8')


def prepare_observations(rows):
    groups = defaultdict(list)
    invalid = 0

    for row in rows:
        k = key(row['ccs'], row['session'])
        t = minute(row['excel_datetime_serial'])
        p = number(row['ac_power_w'])

        if p is None:
            invalid += 1

        groups[k].append((t, p))

    result = {}
    duplicate_equal = 0
    duplicate_conflicts = 0

    for k, series in groups.items():
        series.sort(key=lambda x: x[0])
        unique = []

        for t, p in series:
            if (
                unique
                and abs(t - unique[-1][0])
                <= TIME_TOL_MIN
            ):
                old = unique[-1][1]

                if (
                    old is not None
                    and p is not None
                    and abs(old - p) <= 0.0001
                ):
                    duplicate_equal += 1
                else:
                    duplicate_conflicts += 1
                    unique[-1] = (t, None)
                continue

            unique.append((t, p))

        result[k] = {
            'times': [x[0] for x in unique],
            'powers': [x[1] for x in unique]
        }

    return result, {
        'processed_power_rows': len(rows),
        'processed_sessions': len(result),
        'invalid_power_rows': invalid,
        'identical_duplicate_timestamps': duplicate_equal,
        'conflicting_duplicate_timestamps':
            duplicate_conflicts
    }


def valid_power(p):
    return (
        p is not None
        and 0 <= p <= MAX_POWER_W
    )


def replay_one(series, start, stop):
    if series is None:
        return None, 'SESSION_ABSENT_FROM_PROCESSED_INPUT'

    times = series['times']
    powers = series['powers']

    if not times:
        return None, 'EMPTY_SESSION'

    def at(t):
        j = bisect.bisect_left(times, t)

        if (
            j < len(times)
            and abs(times[j] - t) <= TIME_TOL_MIN
        ):
            p = powers[j]
            if not valid_power(p):
                raise ValueError('INVALID_ENDPOINT_POWER')
            return p

        if (
            j > 0
            and abs(times[j - 1] - t)
            <= TIME_TOL_MIN
        ):
            p = powers[j - 1]
            if not valid_power(p):
                raise ValueError('INVALID_ENDPOINT_POWER')
            return p

        if j == 0 or j >= len(times):
            raise ValueError('ENDPOINT_NOT_BRACKETED')

        t0, t1 = times[j - 1], times[j]
        p0, p1 = powers[j - 1], powers[j]

        if (
            t1 - t0 <= 0
            or t1 - t0 > MAX_GAP_MIN
        ):
            raise ValueError('ENDPOINT_GAP_TOO_LARGE')

        if not (valid_power(p0) and valid_power(p1)):
            raise ValueError('INVALID_BRACKETING_POWER')

        return p0 + (
            (p1 - p0) * (t - t0) / (t1 - t0)
        )

    try:
        start_power = at(start)
        stop_power = at(stop)

        left = bisect.bisect_right(
            times, start + TIME_TOL_MIN
        )
        right = bisect.bisect_left(
            times, stop - TIME_TOL_MIN
        )

        knots = [(start, start_power)]

        for j in range(left, right):
            if not valid_power(powers[j]):
                raise ValueError(
                    'INVALID_INTERIOR_POWER'
                )
            knots.append(
                (times[j], powers[j])
            )

        knots.append((stop, stop_power))

        trapezoid = 0.0
        left_hold = 0.0
        max_gap = 0.0

        for (t0, p0), (t1, p1) in zip(
            knots, knots[1:]
        ):
            dt = t1 - t0

            if dt < -TIME_TOL_MIN:
                raise ValueError(
                    'REVERSED_TIME'
                )

            if dt < 0:
                dt = 0.0

            if dt > MAX_GAP_MIN:
                raise ValueError(
                    'OBSERVATION_GAP_TOO_LARGE'
                )

            trapezoid += (
                0.5 * (p0 + p1) * dt / 60000
            )

            left_hold += (
                p0 * dt / 60000
            )

            max_gap = max(max_gap, dt)

        if not (
            0 <= trapezoid <= 12.5001
            and 0 <= left_hold <= 12.5001
        ):
            raise ValueError(
                'ENERGY_OUTSIDE_50KW_BOUND'
            )

        return {
            'trapezoidal_kwh': trapezoid,
            'left_hold_kwh': left_hold,
            'max_gap_min': max_gap,
            'knots': len(knots)
        }, 'REPLAYED'

    except ValueError as exc:
        return None, str(exc)


def main():
    print(
        '========== FROMNCHARGE STAGE 0.19F ==========',
        flush=True
    )

    need(
        sha(E) == EXPECTED_E_SHA,
        'STAGE19E_AUDIT_CHANGED'
    )

    e = json.loads(
        E.read_text(encoding='utf-8')
    )
    d = json.loads(
        D.read_text(encoding='utf-8')
    )

    need(
        e['status'] ==
        'EPFL_447_COMMON_SESSIONS_TIMESTAMP_SOURCE_READINESS_AUDITED',
        'STAGE19E_STATUS'
    )
    need(
        d['status'] ==
        'EPFL_COMPOSITE_SESSION_KEYS_CROSSWALK_AND_UNALIGNED_METHODS_RECONCILED',
        'STAGE19D_STATUS'
    )
    need(
        e['source19d_audit_sha256'] == sha(D),
        '19D_TO_19E_LINEAGE'
    )
    need(
        d['common_composite_session_keys'] == 447,
        'COMMON_COHORT_CHANGED'
    )

    power_path = checked(
        'data/processed/energy/epfl_observed_ccs_power.csv',
        e['london_processed']['sha256']
    )

    window_path = checked(
        'results/tables/stage18q_epfl_nonoverlap_15min_ac_input_windows.csv',
        e['seattle_windows']['sha256']
    )

    paired_path = checked(
        d['paired_csv_path'],
        d['paired_csv_sha256']
    )

    checked(
        'src/validation/stage18q_epfl_measured_windows.py',
        EXPECTED_SEATTLE_ENGINE_SHA
    )

    power_rows = loadcsv(
        power_path,
        (
            'ccs', 'session',
            'excel_datetime_serial',
            'ac_power_w'
        )
    )

    windows = loadcsv(
        window_path,
        (
            'connector', 'observed_session_id',
            'official_session_id', 'window_number',
            'start_excel_serial', 'end_excel_serial',
            'duration_min', 'max_observation_gap_min',
            'measured_ac_input_kwh_trapezoidal',
            'positive_energy', 'power_50kw_gate_applied',
            'battery_delivered_energy_verified'
        )
    )

    paired = loadcsv(
        paired_path,
        (
            'connector', 'observed_session_id',
            'official_session_id',
            'seattle_session_median_15min_ac_kwh',
            'seattle_accepted_windows'
        )
    )

    need(
        len(windows) == 751
        and len(paired) == 447,
        'EXPECTED_COHORT_SIZE_CHANGED'
    )

    observations, input_quality = (
        prepare_observations(power_rows)
    )

    pairs = {}

    for row in paired:
        k = key(
            row['connector'],
            row['observed_session_id']
        )

        need(
            k not in pairs,
            'DUPLICATE_PAIRED_SESSION'
        )

        pairs[k] = row

    window_counts = Counter()
    seen_windows = set()
    outcomes = []
    replay_status = Counter()
    replay_deltas = []
    integration_deltas = []
    by_session = defaultdict(list)

    for row in windows:
        k = key(
            row['connector'],
            row['observed_session_id']
        )

        need(
            k in pairs,
            'WINDOW_OUTSIDE_447_COMMON_SESSIONS'
        )
        need(
            pairs[k]['official_session_id']
            == row['official_session_id'],
            'OFFICIAL_SESSION_ID_MISMATCH'
        )

        identity = (
            k,
            row['window_number']
        )

        need(
            identity not in seen_windows,
            'DUPLICATE_WINDOW_NUMBER'
        )
        seen_windows.add(identity)

        start = minute(
            row['start_excel_serial']
        )
        stop = minute(
            row['end_excel_serial']
        )

        need(
            abs(stop - start - 15) < 0.0001
            and abs(
                float(row['duration_min']) - 15
            ) < 0.0001,
            'WINDOW_DURATION_CHANGED'
        )

        need(
            row['positive_energy'] == 'YES'
            and row['power_50kw_gate_applied'] == 'YES'
            and row['battery_delivered_energy_verified'] == 'NO',
            'WINDOW_ACCEPTANCE_CONTRACT_CHANGED'
        )

        recorded = float(
            row['measured_ac_input_kwh_trapezoidal']
        )

        computed, status = replay_one(
            observations.get(k),
            start,
            stop
        )

        result = {
            'connector': k[0],
            'observed_session_id': k[1],
            'official_session_id':
                row['official_session_id'],
            'window_number': row['window_number'],
            'start_excel_serial':
                row['start_excel_serial'],
            'end_excel_serial':
                row['end_excel_serial'],
            'reported_trapezoidal_kwh':
                row['measured_ac_input_kwh_trapezoidal'],
            'independently_recomputed_trapezoidal_kwh': '',
            'same_window_left_hold_kwh': '',
            'replay_minus_reported_kwh': '',
            'left_hold_minus_trapezoid_kwh': '',
            'replay_status': status,
            'same_interval_verified': 'NO',
            'is_original_london_first_window': 'NOT_ESTABLISHED'
        }

        if computed is not None:
            calculated = computed[
                'trapezoidal_kwh'
            ]
            left = computed['left_hold_kwh']
            delta = calculated - recorded

            if abs(delta) > ENERGY_TOL_KWH:
                status = 'REPLAY_ENERGY_MISMATCH'
            else:
                replay_deltas.append(delta)
                integration_deltas.append(
                    left - calculated
                )
                by_session[k].append(calculated)

            result.update({
                'independently_recomputed_trapezoidal_kwh':
                    f'{calculated:.9f}',
                'same_window_left_hold_kwh':
                    f'{left:.9f}',
                'replay_minus_reported_kwh':
                    f'{delta:.9f}',
                'left_hold_minus_trapezoid_kwh':
                    f'{left-calculated:.9f}',
                'replay_status': status,
                'same_interval_verified': 'YES'
            })

        replay_status[status] += 1
        window_counts[k] += 1
        outcomes.append(result)

    need(
        len(window_counts) == 447
        and sum(window_counts.values()) == 751,
        '447_SESSION_WINDOW_GRID_CHANGED'
    )

    for k, row in pairs.items():
        need(
            window_counts[k]
            == int(row['seattle_accepted_windows']),
            'WINDOW_COUNT_PER_SESSION_CHANGED'
        )

    median_replayed = 0
    median_failed = 0

    for k, row in pairs.items():
        if len(by_session[k]) != window_counts[k]:
            continue

        observed = float(
            row['seattle_session_median_15min_ac_kwh']
        )

        calculated = statistics.median(
            by_session[k]
        )

        if abs(observed - calculated) <= ENERGY_TOL_KWH:
            median_replayed += 1
        else:
            median_failed += 1

    all_replayed = (
        replay_status['REPLAYED'] == 751
        and median_replayed == 447
        and median_failed == 0
    )

    stage_status = (
        'EPFL_751_SAME_WINDOW_TRAPEZOIDAL_ENERGIES_INDEPENDENTLY_REPRODUCED'
        if all_replayed
        else
        'EPFL_SAME_WINDOW_REPLAY_PARTIAL_DIAGNOSTIC_REQUIRES_REVIEW'
    )

    outcome_state = once(
        DETAIL,
        csvbytes(outcomes)
    )

    result = {
        'stage': '0.19F',
        'status': stage_status,
        'source19e_sha256': sha(E),
        'source19d_sha256': sha(D),
        'processed_epfl_power_sha256': sha(power_path),
        'stage18q_window_csv_sha256': sha(window_path),
        'stage19d_common_session_csv_sha256': sha(paired_path),
        'stage18q_generator_sha256':
            EXPECTED_SEATTLE_ENGINE_SHA,
        'processed_input_quality': input_quality,
        'eligible_common_sessions': len(pairs),
        'accepted_windows': len(windows),
        'window_replay_status_counts': dict(replay_status),
        'session_medians_reproduced': median_replayed,
        'session_medians_mismatched': median_failed,
        'same_window_replay_error_kwh':
            distribution(replay_deltas),
        'same_window_left_hold_minus_trapezoid_kwh':
            distribution(integration_deltas),
        'window_detail_csv':
            str(DETAIL.relative_to(ROOT)),
        'window_detail_sha256': sha(DETAIL),
        'interpretation': {
            'trapezoid_and_left_hold_share_time_bounds': True,
            'left_hold_is_exact_original_london_method': False,
            'original_london_first_window_time_verified': False,
            'measured_battery_delivered_energy_observed': False,
            'independent_raw_xlsx_reintegration_performed': False,
            'repeated_windows_are_independent_missions': False
        },
        'source_data_modified': False,
        'old_results_modified': False,
        'new_mission_simulations': False,
        'manuscript_modified': False
    }

    audit_state = once(
        OUT,
        (
            json.dumps(
                result,
                ensure_ascii=False,
                indent=2,
                sort_keys=True
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        'SOURCE_19D_19E_AND_ORIGINAL_18Q_SHA256: VERIFIED',
        flush=True
    )

    print(
        'PROCESSED_EPFL_INPUT_QUALITY:',
        json.dumps(
            input_quality,
            sort_keys=True
        ),
        flush=True
    )

    print(
        'WINDOW_REPLAY_STATUS_COUNTS:',
        json.dumps(
            dict(replay_status),
            sort_keys=True
        ),
        flush=True
    )

    print(
        'SESSION_MEDIANS_REPRODUCED:',
        median_replayed,
        'OF: 447',
        flush=True
    )

    print(
        'REPLAY_MINUS_REPORTED_KWH:',
        json.dumps(
            result['same_window_replay_error_kwh'],
            sort_keys=True
        ),
        flush=True
    )

    print(
        'SAME_WINDOW_LEFT_HOLD_MINUS_TRAPEZOID_KWH:',
        json.dumps(
            result['same_window_left_hold_minus_trapezoid_kwh'],
            sort_keys=True
        ),
        flush=True
    )

    for row in outcomes:
        if row['replay_status'] != 'REPLAYED':
            print(
                'UNRESOLVED_WINDOW:',
                row['connector'],
                row['observed_session_id'],
                row['window_number'],
                row['replay_status'],
                'DELTA_KWH:',
                row['replay_minus_reported_kwh'],
                flush=True
            )
            if sum(
                r['replay_status'] != 'REPLAYED'
                for r in outcomes[:outcomes.index(row)+1]
            ) >= 12:
                break

    print(
        '========== FINAL STAGE 0.19F ==========',
        flush=True
    )
    print('STATUS:', stage_status)
    print(
        'DETAIL_CSV:', outcome_state,
        'SHA256:', sha(DETAIL)
    )
    print(
        'AUDIT:', audit_state,
        'SHA256:', sha(OUT)
    )
    print('ORIGINAL_LONDON_FIRST_WINDOW_ALIGNED: NO')
    print('NEW_MISSION_SIMULATIONS: NO')
    print('RAW_DATA_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
