#!/usr/bin/env python3
"""FromNCharge Stage 0.19G.

Replay London's first consecutive 15 one-minute EPFL bins
from verified processed data, and screen timestamp overlap
with Seattle's accepted 15-minute windows.

No original files, simulations, or manuscript modifications.
"""

import csv
import hashlib
import io
import json
import math
import os
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge').resolve()
T = ROOT / 'results/tables'

F19 = T / 'stage19f_same_window_replay_audit.json'
E19 = T / 'stage19e_epfl_timestamp_preflight_audit.json'
D19 = T / 'stage19d_epfl_session_join_audit.json'
B19 = T / 'stage19b_epfl_cohort_reconciliation_audit.json'

OUTPUT = T / 'stage19g_london_first_window_and_seattle_overlap_audit.json'
DETAIL = T / 'stage19g_london_first_window_and_seattle_overlap.csv'

F19_EXPECTED = (
    'e95dc94d715e9fc6503aefada564f916744d8c39258116f22b3cd81bf4777cb3'
)


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(
            lambda: stream.read(1024 * 1024), b''
        ):
            h.update(chunk)
    return h.hexdigest()


def safe(relative, expected_hash):
    p = (ROOT / relative).resolve()

    check(
        p.is_relative_to(ROOT)
        and p.is_file(),
        'UNSAFE_OR_MISSING: ' + str(relative)
    )

    check(
        digest(p) == expected_hash,
        'SOURCE_SHA_MISMATCH: ' + str(relative)
    )

    return p


def load(path, columns):
    with path.open(
        newline='',
        encoding='utf-8-sig'
    ) as stream:
        reader = csv.DictReader(stream)
        header = reader.fieldnames or []

        check(
            len(header) == len(set(header))
            and set(columns) <= set(header),
            'CSV_HEADER_CHANGED: ' + str(path)
        )

        rows = list(reader)

    check(
        all(
            None not in r
            and None not in r.values()
            for r in rows
        ),
        'CSV_MALFORMED: ' + str(path)
    )

    return rows


def key(connector, session):
    return (
        connector.strip().casefold(),
        session.strip()
    )


def london_key(s):
    parts = s.split('|')

    check(
        len(parts) == 2
        and all(p.strip() for p in parts),
        'LONDON_SESSION_FORMAT_CHANGED'
    )

    return key(parts[0], parts[1])


def numeric(x, field):
    v = float(x)
    check(math.isfinite(v), 'NONFINITE_' + field)
    return v


def save_once(path, payload):
    if path.exists():
        check(
            path.read_bytes() == payload,
            'EXISTING_OUTPUT_DIFFERS_REFUSE_OVERWRITE: '
            + str(path)
        )
        return 'IDENTICAL_REUSED'

    tmp = path.with_name(path.name + '.tmp')
    check(not tmp.exists(), 'OUTPUT_TMP_ALREADY_EXISTS')

    try:
        tmp.write_bytes(payload)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()

    return 'CREATED'


def as_csv(rows, fields):
    f = io.StringIO(newline='')

    writer = csv.DictWriter(
        f,
        fieldnames=fields,
        lineterminator='\n'
    )

    writer.writeheader()
    writer.writerows(rows)

    return f.getvalue().encode('utf-8')


def first_run(observations):
    """Find first 15 consecutive one-minute observations.

    This does not establish a common integration interval
    with Seattle's trapezoidal energy calculation.
    """
    last_minute = None
    streak = []

    for minute, power, _ in sorted(
        observations,
        key=lambda x: x[0]
    ):
        if not (0 <= power <= 200000):
            continue

        if (
            last_minute is not None
            and minute != last_minute + 1
        ):
            streak = []

        streak.append((minute, power))
        last_minute = minute

        if len(streak) == 15:
            return streak

    return None


def main():
    print(
        '========== FROMNCHARGE STAGE 0.19G ==========',
        flush=True
    )

    check(
        digest(F19) == F19_EXPECTED,
        'STAGE19F_AUDIT_HASH_CHANGED'
    )

    f19 = json.loads(F19.read_text(encoding='utf-8'))
    e19 = json.loads(E19.read_text(encoding='utf-8'))
    d19 = json.loads(D19.read_text(encoding='utf-8'))
    b19 = json.loads(B19.read_text(encoding='utf-8'))

    check(
        f19['status'] ==
        'EPFL_751_SAME_WINDOW_TRAPEZOIDAL_ENERGIES_INDEPENDENTLY_REPRODUCED',
        'STAGE19F_STATUS_CHANGED'
    )

    check(
        f19['source19e_sha256'] == digest(E19),
        '19F_19E_LINK_CHANGED'
    )

    check(
        e19['source19d_audit_sha256'] == digest(D19),
        '19E_19D_LINK_CHANGED'
    )

    check(
        d19['source19b_sha256'] == digest(B19),
        '19D_19B_LINK_CHANGED'
    )

    check(
        d19['common_composite_session_keys'] == 447,
        'COMMON_COHORT_CHANGED'
    )

    safe(
        'src/simulation/stage13b_measured_charge_windows.py',
        '20882ead36d23edff52d93df617b3551d746f2ed9bdfce040abadf647c8958a7'
    )

    processed = safe(
        'data/processed/energy/epfl_observed_ccs_power.csv',
        f19['processed_epfl_power_sha256']
    )

    original = safe(
        b19['london_13b_windows_path'],
        b19['london_13b_windows_sha256']
    )

    windows = safe(
        b19['seattle_windows_path'],
        b19['seattle_windows_sha256']
    )

    pairs = safe(
        d19['paired_csv_path'],
        d19['paired_csv_sha256']
    )

    obs_rows = load(
        processed,
        (
            'ccs',
            'session',
            'excel_datetime_serial',
            'ac_power_w'
        )
    )

    original_rows = load(
        original,
        (
            'source',
            'session_key',
            'observed_ac_kwh_cap_11kw',
            'observed_ac_kwh_cap_50kw'
        )
    )

    window_rows = load(
        windows,
        (
            'connector',
            'observed_session_id',
            'start_excel_serial',
            'end_excel_serial'
        )
    )

    pair_rows = load(
        pairs,
        (
            'connector',
            'observed_session_id',
            'official_session_id',
            'london_first_15min_cap50_ac_kwh',
            'seattle_session_median_15min_ac_kwh'
        )
    )

    check(
        len(original_rows) == 1668
        and len(window_rows) == 751
        and len(pair_rows) == 447,
        'INPUT_ROW_COUNTS_CHANGED'
    )

    check(
        len(obs_rows) ==
        f19['processed_input_quality']['processed_power_rows'],
        'PROCESSED_ROW_COUNT_CHANGED'
    )

    measurements = defaultdict(list)

    for order, row in enumerate(obs_rows):
        t = numeric(
            row['excel_datetime_serial'],
            'SERIAL'
        ) * 1440.0

        minute = int(round(t))

        check(
            abs(t - minute) <= 0.01,
            'NON_MINUTE_TIMESTAMP_IN_PROCESSED_DATA'
        )

        power = numeric(
            row['ac_power_w'],
            'POWER'
        )

        measurements[
            key(row['ccs'], row['session'])
        ].append((minute, power, order))

    originals = {}

    for row in original_rows:
        if row['source'] != 'EPFL_DC_AC_INPUT':
            continue

        k = london_key(row['session_key'])

        check(
            k not in originals,
            'DUPLICATE_13B_KEY'
        )

        originals[k] = row

    check(
        len(originals) == 1650,
        '13B_EPFL_COUNT_CHANGED'
    )

    pair_map = {}

    for row in pair_rows:
        k = key(
            row['connector'],
            row['observed_session_id']
        )

        check(
            k not in pair_map and k in originals,
            '19D_PAIR_KEY_UNMATCHED'
        )

        pair_map[k] = row

    check(
        len(pair_map) == 447,
        '19D_PAIR_COUNT_CHANGED'
    )

    seattle_windows = defaultdict(list)

    for row in window_rows:
        k = key(
            row['connector'],
            row['observed_session_id']
        )

        check(
            k in pair_map,
            '18Q_WINDOW_OUTSIDE_COMMON_COHORT'
        )

        start = numeric(
            row['start_excel_serial'],
            'WINDOW_START'
        ) * 1440.0

        end = numeric(
            row['end_excel_serial'],
            'WINDOW_END'
        ) * 1440.0

        check(
            abs(end - start - 15.0) < 0.001,
            'WINDOW_DURATION_CHANGED'
        )

        seattle_windows[k].append((start, end))

    check(
        len(seattle_windows) == 447,
        '18Q_COMMON_SESSION_COUNT_CHANGED'
    )

    statuses = Counter()
    matched_447 = Counter()
    gate = Counter()
    overlap_counts = Counter()

    details = []

    for k, row in sorted(originals.items()):
        streak = first_run(
            measurements.get(k, [])
        )

        common = k in pair_map

        if streak is None:
            status = 'NO_MATCHING_FIRST_15_BINS'

            result = {
                'first_minute_key': '',
                'source_replay_cap50_kwh': '',
                'source_replay_cap11_kwh': '',
                'first_15_bins_above_50kw': '',
                'first_15_bins_at_or_above_50kw': '',
                'max_first_bin_timestamp_overlap_with_18q': ''
            }

        else:
            cap50 = round(
                sum(
                    min(p, 50000.0)
                    for _, p in streak
                ) / 60000.0,
                6
            )

            cap11 = round(
                sum(
                    min(p, 11000.0)
                    for _, p in streak
                ) / 60000.0,
                6
            )

            delta50 = (
                cap50 - numeric(
                    row['observed_ac_kwh_cap_50kw'],
                    '13B_50'
                )
            )

            delta11 = (
                cap11 - numeric(
                    row['observed_ac_kwh_cap_11kw'],
                    '13B_11'
                )
            )

            status = (
                'BOTH_CAPS_EXACT_6_DECIMALS'
                if abs(delta50) <= 0.000001
                and abs(delta11) <= 0.000001
                else 'FIRST_RUN_ENERGY_MISMATCH'
            )

            above = sum(
                p > 50000
                for _, p in streak
            )

            at_or_above = sum(
                p >= 50000
                for _, p in streak
            )

            result = {
                'first_minute_key': streak[0][0],
                'source_replay_cap50_kwh':
                    f'{cap50:.6f}',
                'source_replay_cap11_kwh':
                    f'{cap11:.6f}',
                'first_15_bins_above_50kw':
                    above,
                'first_15_bins_at_or_above_50kw':
                    at_or_above,
                'max_first_bin_timestamp_overlap_with_18q':
                    ''
            }

            if common:
                gate[
                    'common_sessions_first_run_has_over_50kw'
                ] += int(above > 0)

                gate[
                    'common_sessions_first_run_all_15_at_least_50kw'
                ] += int(at_or_above == 15)

                # Compare observed timestamps, not
                # assumed identical integration intervals.
                matches = [
                    sum(
                        start - 0.02 <= minute <= end + 0.02
                        for minute, _ in streak
                    )
                    for start, end
                    in seattle_windows[k]
                ]

                biggest = max(matches, default=0)

                result[
                    'max_first_bin_timestamp_overlap_with_18q'
                ] = biggest

                overlap_counts[
                    'common_sessions_with_at_least_one_shared_timestamp'
                ] += int(biggest > 0)

                overlap_counts[
                    'common_sessions_with_14_or_more_shared_timestamps'
                ] += int(biggest >= 14)

                overlap_counts[
                    'common_sessions_with_no_shared_timestamp'
                ] += int(biggest == 0)

        statuses[status] += 1

        if common:
            matched_447[status] += 1

        details.append({
            'connector': k[0],
            'observed_session_id': k[1],
            'in_seattle_447_cohort':
                'YES' if common else 'NO',
            '13b_reported_cap11_kwh':
                row['observed_ac_kwh_cap_11kw'],
            '13b_reported_cap50_kwh':
                row['observed_ac_kwh_cap_50kw'],
            **result,
            'replay_status': status,
            'same_integration_time_window_verified': 'NO'
        })

    check(
        sum(statuses.values()) == 1650,
        'LONDON_EXPECTED_COUNT_MISMATCH'
    )

    check(
        sum(matched_447.values()) == 447,
        'COMMON_447_COUNT_MISMATCH'
    )

    check(
        overlap_counts[
            'common_sessions_with_at_least_one_shared_timestamp'
        ] +
        overlap_counts[
            'common_sessions_with_no_shared_timestamp'
        ] == 447,
        'OVERLAP_CLASSIFICATION_INCOMPLETE'
    )

    fields = [
        'connector',
        'observed_session_id',
        'in_seattle_447_cohort',
        '13b_reported_cap11_kwh',
        '13b_reported_cap50_kwh',
        'first_minute_key',
        'source_replay_cap50_kwh',
        'source_replay_cap11_kwh',
        'first_15_bins_above_50kw',
        'first_15_bins_at_or_above_50kw',
        'max_first_bin_timestamp_overlap_with_18q',
        'replay_status',
        'same_integration_time_window_verified'
    ]

    detail_state = save_once(
        DETAIL,
        as_csv(details, fields)
    )

    verified_all = (
        statuses['BOTH_CAPS_EXACT_6_DECIMALS'] == 1650
    )

    status = (
        'STAGE13B_LONDON_1650_FIRST_WINDOWS_REPRODUCED_AND_18Q_TIME_OVERLAP_SCREENED'
        if verified_all
        else
        'STAGE13B_LONDON_FIRST_WINDOW_PARTIAL_REPLAY_REQUIRES_INVESTIGATION'
    )

    record = {
        'stage': '0.19G',
        'status': status,
        'original_19f_audit_sha256':
            digest(F19),
        'original_19d_audit_sha256':
            digest(D19),
        'processed_power_sha256':
            digest(processed),
        'original_stage13b_windows_sha256':
            digest(original),
        'original_stage18q_windows_sha256':
            digest(windows),
        'stage19d_paired_csv_sha256':
            digest(pairs),
        'london_total_epfl_sessions': 1650,
        'seattle_common_sessions': 447,
        'london_replay_statuses':
            dict(statuses),
        'common_447_replay_statuses':
            dict(matched_447),
        'first_window_power_gate_diagnostics':
            dict(gate),
        'selected_bin_timestamp_overlap':
            dict(overlap_counts),
        'method_of_replay':
            '15_CONSECUTIVE_ONE_MINUTE_POWER_SAMPLES_CLIPPED_TO_11_OR_50_KW',
        'bin_overlap_is_equivalent_to_same_integral':
            False,
        'raw_xlsx_reintegrated': False,
        'mission_simulations_run': False,
        'original_files_modified': False,
        'manuscript_modified': False,
        'detail_csv':
            str(DETAIL.relative_to(ROOT)),
        'detail_csv_sha256':
            digest(DETAIL)
    }

    audit_state = save_once(
        OUTPUT,
        (
            json.dumps(
                record,
                sort_keys=True,
                indent=2,
                ensure_ascii=False
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        'LONDON_13B_REPLAY:',
        json.dumps(dict(statuses), sort_keys=True),
        flush=True
    )

    print(
        'SEATTLE_COMMON_447_REPLAY:',
        json.dumps(dict(matched_447), sort_keys=True),
        flush=True
    )

    print(
        'ORIGINAL_13B_FIRST_WINDOW_POWER_GATE:',
        json.dumps(dict(gate), sort_keys=True),
        flush=True
    )

    print(
        'ORIGINAL_13B_VS_SEATTLE_TIMESTAMP_OVERLAP:',
        json.dumps(dict(overlap_counts), sort_keys=True),
        flush=True
    )

    if not verified_all:
        misses = [
            r for r in details
            if r['replay_status'] !=
            'BOTH_CAPS_EXACT_6_DECIMALS'
        ]

        for r in misses[:10]:
            print(
                'INVESTIGATE_LONDON_REPLAY:',
                json.dumps(r, sort_keys=True),
                flush=True
            )

    print(
        '========== FINAL STAGE 0.19G ==========',
        flush=True
    )

    print('STATUS:', status)

    print(
        'DETAIL:', detail_state,
        'SHA256:', digest(DETAIL)
    )

    print(
        'AUDIT:', audit_state,
        'SHA256:', digest(OUTPUT)
    )

    print('EXACT_SAME_TIME_WINDOW_ESTABLISHED: NO')
    print('RAW_DATA_MODIFIED: NO')
    print('OLD_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========')


if __name__ == '__main__':
    main()
