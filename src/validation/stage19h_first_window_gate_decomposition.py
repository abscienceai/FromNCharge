#!/usr/bin/env python3
"""FromNCharge 0.19H: matched-interval, cap and window eligibility audit.

Read-only preexisting sources. No emergency mission outcome claimed.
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
PREV = T / 'stage19g_london_first_window_and_seattle_overlap_audit.json'
OUT = T / 'stage19h_first_window_gate_decomposition_audit.json'
DETAIL = T / 'stage19h_first_window_gate_decomposition.csv'
EXPECTED_PREV = 'c984eeb929450ff7e95eb1eba8d5b6532ea0adc66410b0d2a816019bb44c172a'
TOL_MIN = 0.01
TOL_ENERGY = 0.00001


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1048576), b''):
            h.update(block)
    return h.hexdigest()


def checked(relative, expected):
    p = (ROOT / relative).resolve()
    require(
        p.is_relative_to(ROOT)
        and p.is_file()
        and not p.is_symlink(),
        'SOURCE_MISSING_OR_UNSAFE: ' + str(relative)
    )
    require(
        sha(p) == expected,
        'SOURCE_HASH_CHANGED: ' + str(relative)
    )
    return p


def rows(path, required):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        rd = csv.DictReader(stream)
        header = rd.fieldnames or []
        require(
            len(header) == len(set(header))
            and set(required) <= set(header),
            'SOURCE_SCHEMA_CHANGED: ' + str(path)
        )
        result = list(rd)

    require(
        all(
            None not in r and None not in r.values()
            for r in result
        ),
        'MALFORMED_CSV: ' + str(path)
    )
    return result


def val(x):
    v = float(x)
    require(math.isfinite(v), 'NONFINITE_NUMBER')
    return v


def key(connector, sid):
    return connector.strip().casefold(), sid.strip()


def qsummary(x):
    if not x:
        return None

    a = sorted(x)

    def at(q):
        z = (len(a) - 1) * q
        i = math.floor(z)
        j = math.ceil(z)
        return a[i] + (z - i) * (a[j] - a[i])

    return {
        'n': len(a),
        'minimum': a[0],
        'p10': at(.1),
        'median': at(.5),
        'p90': at(.9),
        'maximum': a[-1]
    }


def save_once(path, content):
    if path.exists():
        require(
            path.read_bytes() == content,
            'REFUSE_TO_OVERWRITE_DIFFERENT_OUTPUT: '
            + str(path)
        )
        return 'IDENTICAL_REUSED'

    tmp = path.with_name(path.name + '.tmp')
    require(not tmp.exists(), 'TEMP_FILE_ALREADY_EXISTS')

    try:
        tmp.write_bytes(content)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()

    return 'CREATED'


def csv_bytes(data, fields):
    s = io.StringIO(newline='')
    w = csv.DictWriter(
        s,
        fieldnames=fields,
        lineterminator='\n'
    )
    w.writeheader()
    w.writerows(data)
    return s.getvalue().encode('utf-8')


def main():
    print(
        '========== FROMNCHARGE STAGE 0.19H ==========',
        flush=True
    )

    require(
        sha(PREV) == EXPECTED_PREV,
        'STAGE19G_AUDIT_CHANGED'
    )

    g = json.loads(
        PREV.read_text(encoding='utf-8')
    )

    require(
        g['status'] ==
        'STAGE13B_LONDON_1650_FIRST_WINDOWS_REPRODUCED_AND_18Q_TIME_OVERLAP_SCREENED',
        'STAGE19G_NOT_COMPLETE'
    )

    require(
        g['london_replay_statuses'].get(
            'BOTH_CAPS_EXACT_6_DECIMALS'
        ) == 1650,
        'LONDON_REPLAY_INCOMPLETE'
    )

    require(
        g['common_447_replay_statuses'].get(
            'BOTH_CAPS_EXACT_6_DECIMALS'
        ) == 447,
        'COMMON_REPLAY_INCOMPLETE'
    )

    power = checked(
        'data/processed/energy/epfl_observed_ccs_power.csv',
        g['processed_power_sha256']
    )

    first = checked(
        g['detail_csv'],
        g['detail_csv_sha256']
    )

    windows = checked(
        'results/tables/stage18q_epfl_nonoverlap_15min_ac_input_windows.csv',
        g['original_stage18q_windows_sha256']
    )

    pairs = checked(
        'results/tables/stage19d_epfl_common_session_energy_pairs.csv',
        g['stage19d_paired_csv_sha256']
    )

    pow_rows = rows(
        power,
        {
            'ccs',
            'session',
            'excel_datetime_serial',
            'ac_power_w'
        }
    )

    first_rows = rows(
        first,
        {
            'connector',
            'observed_session_id',
            'in_seattle_447_cohort',
            'first_minute_key',
            'source_replay_cap50_kwh',
            'replay_status'
        }
    )

    win_rows = rows(
        windows,
        {
            'connector',
            'observed_session_id',
            'start_excel_serial',
            'end_excel_serial',
            'measured_ac_input_kwh_trapezoidal'
        }
    )

    pair_rows = rows(
        pairs,
        {
            'connector',
            'observed_session_id',
            'seattle_session_median_15min_ac_kwh'
        }
    )

    require(
        len(pow_rows) == 61816
        and len(first_rows) == 1650
        and len(win_rows) == 751
        and len(pair_rows) == 447,
        'SOURCE_ROW_COUNT_CHANGED'
    )

    samples = defaultdict(dict)

    for r in pow_rows:
        k = key(r['ccs'], r['session'])
        timestamp = (
            val(r['excel_datetime_serial']) * 1440
        )
        minute = round(timestamp)

        require(
            abs(timestamp - minute) <= TOL_MIN,
            'NON_MINUTE_POWER_SAMPLE'
        )

        require(
            minute not in samples[k],
            'DUPLICATE_POWER_MINUTE'
        )

        samples[k][minute] = val(r['ac_power_w'])

    seattle = defaultdict(list)

    for r in win_rows:
        k = key(
            r['connector'],
            r['observed_session_id']
        )

        begin = (
            val(r['start_excel_serial']) * 1440
        )
        end = (
            val(r['end_excel_serial']) * 1440
        )

        require(
            abs(end - begin - 15) < TOL_MIN,
            'SEATTLE_WINDOW_DURATION_CHANGED'
        )

        seattle[k].append((
            begin,
            end,
            val(r['measured_ac_input_kwh_trapezoidal'])
        ))

    common = {}

    for r in first_rows:
        if r['in_seattle_447_cohort'] != 'YES':
            continue

        k = key(
            r['connector'],
            r['observed_session_id']
        )

        require(
            k not in common
            and r['replay_status'] ==
            'BOTH_CAPS_EXACT_6_DECIMALS',
            'INVALID_COMMON_LONDON_KEY'
        )

        common[k] = r

    require(
        len(common) == 447,
        'COMMON_COHORT_CHANGED'
    )

    medians = {}

    for r in pair_rows:
        k = key(
            r['connector'],
            r['observed_session_id']
        )

        require(
            k not in medians and k in common,
            'PAIRED_COHORT_MISMATCH'
        )

        medians[k] = val(
            r['seattle_session_median_15min_ac_kwh']
        )

    require(
        len(medians) == 447
        and set(seattle) == set(common),
        'SEATTLE_COMMON_SESSION_KEYS_CHANGED'
    )

    counts = Counter()
    differences = defaultdict(list)
    detail = []
    mismatches = []

    for k in sorted(common):
        source = common[k]
        t0 = int(source['first_minute_key'])

        seq = [
            samples[k].get(t0 + i)
            for i in range(16)
        ]

        require(
            all(
                p is not None and 0 <= p <= 200000
                for p in seq[:15]
            ),
            'FIRST_15_LONDON_BINS_CHANGED: ' + repr(k)
        )

        clipped = [
            min(p, 50000.0)
            for p in seq[:15]
        ]

        e_left = sum(clipped) / 60000

        e_original = val(
            source['source_replay_cap50_kwh']
        )

        require(
            abs(e_left - e_original) <= 0.0000011,
            'FIRST_WINDOW_REPLAY_CHANGED: ' + repr(k)
        )

        over50 = sum(
            p > 50000
            for p in seq[:15]
        )

        all_ge50 = all(
            p >= 50000
            for p in seq[:15]
        )

        eligible_first15 = over50 == 0

        end_present = (
            seq[15] is not None
            and 0 <= seq[15] <= 200000
        )

        eligible_16 = (
            end_present
            and all(p <= 50000 for p in seq)
        )

        counts['first15_any_over50'] += bool(over50)
        counts['first15_all_at_least50'] += bool(all_ge50)
        counts['first15_gate_pass'] += eligible_first15
        counts['endpoint_observed_valid'] += end_present
        counts['full16_gate_pass'] += eligible_16

        trap = None

        if end_present:
            capped16 = [
                min(p, 50000.0)
                for p in seq
            ]

            trap = sum(
                (
                    capped16[i] + capped16[i + 1]
                ) / 2
                for i in range(15)
            ) / 60000

            differences[
                'left_hold_minus_trapezoid_first_interval'
            ].append(e_left - trap)

        # Exact interval match, not merely shared timestamps.
        matched = [
            w for w in seattle[k]
            if abs(w[0] - t0) <= TOL_MIN
            and abs(w[1] - (t0 + 15)) <= TOL_MIN
        ]

        require(
            len(matched) <= 1,
            'MULTIPLE_EXACT_15MIN_WINDOWS'
        )

        overlap = max(
            (
                max(
                    0.0,
                    min(t0 + 15, w[1])
                    - max(t0, w[0])
                )
                for w in seattle[k]
            ),
            default=0.0
        )

        counts['exact_same_interval'] += bool(matched)

        counts[
            'positive_time_interval_overlap'
        ] += overlap > TOL_MIN

        counts[
            'no_interval_overlap'
        ] += overlap <= TOL_MIN

        counts[
            'at_least_14min_overlap'
        ] += overlap >= 14 - TOL_MIN

        exact_delta = ''

        if matched:
            if not eligible_16 or trap is None:
                mismatches.append((
                    k,
                    'EXACT_MATCH_FAILED_50KW_GATE'
                ))
            else:
                exact_delta = trap - matched[0][2]

                differences[
                    'exact_match_trapezoid_minus_seattle'
                ].append(exact_delta)

                if abs(exact_delta) > TOL_ENERGY:
                    mismatches.append((
                        k,
                        'EXACT_MATCH_ENERGY_MISMATCH'
                    ))

        paired_delta = e_left - medians[k]

        differences[
            'unaligned_london_minus_seattle_median'
        ].append(paired_delta)

        differences[
            'nominal_12p5_minus_london_first'
        ].append(12.5 - e_left)

        detail.append({
            'connector': k[0],
            'observed_session_id': k[1],
            'london_first_interval_start_minute':
                str(t0),
            'london_first15_cap50_left_hold_kwh':
                f'{e_left:.9f}',
            'london_first15_over50_power_bins':
                over50,
            'london_first15_gate_eligible':
                'YES' if eligible_first15 else 'NO',
            'minute15_endpoint_observed_valid':
                'YES' if end_present else 'NO',
            'first16_all_power_at_most50kw':
                'YES' if eligible_16 else 'NO',
            'same_london_interval_cap50_trapezoid_kwh':
                '' if trap is None else f'{trap:.9f}',
            'left_hold_minus_trapezoid_kwh':
                '' if trap is None
                else f'{e_left - trap:.9f}',
            'max_seattle_interval_overlap_min':
                f'{overlap:.6f}',
            'exact_15min_interval_in_seattle_windows':
                'YES' if matched else 'NO',
            'exact_match_trapezoid_minus_reported_kwh':
                '' if exact_delta == ''
                else f'{exact_delta:.9f}',
            'seattle_session_median_kwh':
                f'{medians[k]:.9f}',
            'unaligned_london_minus_seattle_session_median_kwh':
                f'{paired_delta:.9f}',
            'nominal_12p5_minus_london_first_kwh':
                f'{12.5 - e_left:.9f}',
            'is_emergency_ev_observation': 'NO'
        })

    require(
        counts['first15_any_over50'] == 299
        and counts['first15_all_at_least50'] == 116,
        'STAGE19G_GATE_TOTALS_NOT_REPRODUCED'
    )

    require(
        counts['no_interval_overlap']
        + counts['positive_time_interval_overlap']
        == 447,
        'OVERLAP_DENOMINATOR_ERROR'
    )

    require(
        all(
            x >= -0.000002
            for x in differences[
                'nominal_12p5_minus_london_first'
            ]
        ),
        'NOMINAL_CAP_PHYSICS_VIOLATION'
    )

    require(
        len(detail) == 447,
        'OUTPUT_COHORT_SIZE_WRONG'
    )

    status = (
        'EPFL_FIRST_WINDOW_CAP_GATE_AND_SAME_INTERVAL_AUDIT_COMPLETE'
        if not mismatches
        else
        'EPFL_FIRST_WINDOW_AUDIT_REQUIRES_EXACT_MATCH_REVIEW'
    )

    fields = list(detail[0])

    state = save_once(
        DETAIL,
        csv_bytes(detail, fields)
    )

    audit = {
        'stage': '0.19H',
        'status': status,
        'source19g_sha256': sha(PREV),
        'source_london_processed_sha256': sha(power),
        'source_stage19g_details_sha256': sha(first),
        'source_seattle_18q_windows_sha256':
            sha(windows),
        'source_stage19d_pairs_sha256': sha(pairs),
        'common_sessions': 447,
        'counts': dict(sorted(counts.items())),
        'energy_distributions_kwh': {
            k: qsummary(v)
            for k, v in sorted(differences.items())
        },
        'exact_window_mismatch_count':
            len(mismatches),
        'exact_window_mismatch_examples': [
            str(x) for x in mismatches[:12]
        ],
        'detail_csv':
            str(DETAIL.relative_to(ROOT)),
        'detail_sha256': sha(DETAIL),
        'london_15_bin_interpretation':
            '15 samples treated as forward one-minute bins for this methodological comparison; physical meter interval semantics unverified',
        'same_timestamp_interval_is_not_same_selection_policy':
            True,
        'gate_ineligibility_is_not_zero_delivered_energy':
            True,
        'not_a_field_mission_success_estimate':
            True,
        'no_new_mission_simulation':
            True,
        'raw_files_modified': False,
        'previous_results_modified': False,
        'manuscript_modified': False
    }

    audit_state = save_once(
        OUT,
        (
            json.dumps(
                audit,
                indent=2,
                sort_keys=True,
                ensure_ascii=False
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        'FIRST_WINDOW_POLICY_COUNTS:',
        json.dumps(
            audit['counts'],
            sort_keys=True
        )
    )

    for k, v in audit[
        'energy_distributions_kwh'
    ].items():
        print(
            'ENERGY_DECOMPOSITION:',
            k,
            json.dumps(v, sort_keys=True)
        )

    print(
        'EXACT_MATCH_MISMATCH_COUNT:',
        len(mismatches)
    )

    for item in mismatches[:12]:
        print('EXACT_MATCH_REVIEW:', item)

    print(
        '========== FINAL STAGE 0.19H ==========',
        flush=True
    )

    print('STATUS:', status)
    print(
        'DETAIL:', state,
        'SHA256:', sha(DETAIL)
    )
    print(
        'AUDIT:', audit_state,
        'SHA256:', sha(OUT)
    )
    print('MISSION_SIMULATIONS_RUN: NO')
    print('RAW_FILES_MODIFIED: NO')
    print('PREVIOUS_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========')


if __name__ == '__main__':
    main()
