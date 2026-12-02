#!/usr/bin/env python3
"""Stage 0.19D: EPFL composite-ID join and method-specific energy comparison.

No timestamp equivalence assumed. Read-only old sources.
"""
import csv
import hashlib
import io
import json
import os
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

R = Path('/home/msoylu/alper/FromNCharge').resolve()
T = R / 'results/tables'

C19 = T / 'stage19c_epfl_distribution_lineage_audit.json'
B19 = T / 'stage19b_epfl_cohort_reconciliation_audit.json'
F09 = T / 'stage09f_verified_energy.json'

OUT = T / 'stage19d_epfl_session_join_audit.json'
PAIRS = T / 'stage19d_epfl_common_session_energy_pairs.csv'

EXPECTED_19C_SHA = (
    '2fb9171afc6c4ef3ada2e8b20dff88115b02e2595d4cfc700818311d6f233309'
)


def need(ok, message):
    if not ok:
        raise RuntimeError(message)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1048576), b''):
            h.update(chunk)
    return h.hexdigest()


def checked(relative, digest):
    p = (R / relative).resolve()
    need(
        p.is_relative_to(R)
        and p.is_file()
        and sha(p) == digest,
        'FILE_OR_SHA_MISMATCH: ' + str(relative)
    )
    return p


def readcsv(path, required):
    with path.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        cols = reader.fieldnames or []
        need(
            len(cols) == len(set(cols))
            and set(required) <= set(cols),
            'CSV_SCHEMA_INVALID: ' + str(path)
        )
        records = list(reader)

    need(
        all(
            None not in x and None not in x.values()
            for x in records
        ),
        'MALFORMED_CSV: ' + str(path)
    )
    return records


def key(connector, sid):
    return (
        connector.strip().casefold(),
        sid.strip()
    )


def london_key(value):
    parts = value.strip().split('|')
    need(
        len(parts) == 2
        and all(parts),
        'UNRECOGNIZED_LONDON_SESSION_KEY: ' + value
    )
    return key(parts[0], parts[1])


def summary(values):
    if not values:
        return None

    a = np.asarray(values, dtype=float)
    need(
        np.isfinite(a).all(),
        'NONFINITE_ENERGY'
    )

    return {
        'n': len(a),
        'minimum': float(np.min(a)),
        'p10': float(np.quantile(a, 0.1)),
        'median': float(np.quantile(a, 0.5)),
        'p90': float(np.quantile(a, 0.9)),
        'maximum': float(np.max(a))
    }


def once(path, content):
    if path.exists():
        need(
            path.read_bytes() == content,
            'REFUSE_DIFFERENT_EXISTING_OUTPUT: ' + str(path)
        )
        return 'IDENTICAL_REUSED'

    tmp = path.with_name(path.name + '.tmp')
    need(not tmp.exists(), 'TEMP_EXISTS')
    try:
        tmp.write_bytes(content)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()

    return 'CREATED'


def csvbytes(records, cols):
    f = io.StringIO(newline='')
    writer = csv.DictWriter(
        f, fieldnames=cols, lineterminator='\n'
    )
    writer.writeheader()
    writer.writerows(records)
    return f.getvalue().encode('utf-8')


def main():
    print('========== FROMNCHARGE STAGE 0.19D ==========', flush=True)

    need(
        sha(C19) == EXPECTED_19C_SHA,
        '19C_AUDIT_SHA_CHANGED'
    )

    c = json.loads(C19.read_text(encoding='utf-8'))
    b = json.loads(B19.read_text(encoding='utf-8'))

    need(
        c['status'] ==
        'EPFL_COHORT_DISTRIBUTIONS_CAP_SATURATION_AND_PROVENANCE_EXAMINED',
        '19C_STATUS'
    )
    need(
        c['stage19b_audit_sha256'] == sha(B19),
        '19B_19C_LINEAGE'
    )
    need(
        c['stage09f_crosswalk_sha_referenced_in_audit'] is True,
        '09F_CROSSWALK_NOT_AUDITED'
    )
    need(
        c['stage09f_audit_sha256'] == sha(F09),
        '09F_AUDIT_CHANGED'
    )

    lp = checked(
        b['london_13b_windows_path'],
        b['london_13b_windows_sha256']
    )
    cp = checked(
        'results/tables/epfl_verified_session_crosswalk.csv',
        c['stage09f_crosswalk_sha256']
    )
    sp = checked(
        b['seattle_coverage_path'],
        b['seattle_coverage_sha256']
    )
    wp = checked(
        b['seattle_windows_path'],
        b['seattle_windows_sha256']
    )
    mp = checked(
        b['seattle_median_path'],
        b['seattle_median_sha256']
    )

    london = readcsv(lp, {
        'source', 'session_key',
        'observed_ac_kwh_cap_11kw',
        'observed_ac_kwh_cap_50kw'
    })
    crosswalk = readcsv(cp, {
        'connector', 'observed_session_id',
        'official_session_id', 'linkage_method'
    })
    coverage = readcsv(sp, {
        'connector', 'observed_session_id',
        'official_session_id', 'coverage_decision'
    })
    windows = readcsv(wp, {
        'connector', 'observed_session_id',
        'official_session_id',
        'measured_ac_input_kwh_trapezoidal'
    })
    medians = readcsv(mp, {
        'connector', 'observed_session_id',
        'official_session_id',
        'accepted_15min_windows',
        'session_median_ac_input_kwh'
    })

    need(
        len(london) == 1668
        and len(crosswalk) == 1878
        and len(coverage) == 1878
        and len(windows) == 751
        and len(medians) == 447,
        'SOURCE_COUNTS_CHANGED'
    )

    lw = {}
    for row in london:
        if row['source'] != 'EPFL_DC_AC_INPUT':
            continue
        k = london_key(row['session_key'])
        need(k not in lw, 'LONDON_DUPLICATE_COMPOSITE_KEY')
        lw[k] = row

    need(len(lw) == 1650, 'LONDON_EPFL_COUNT')

    xwalk = {}
    methods = Counter()
    for row in crosswalk:
        k = key(row['connector'], row['observed_session_id'])
        need(k not in xwalk, 'CROSSWALK_DUPLICATE')
        need(row['official_session_id'].strip(), 'EMPTY_OFFICIAL_ID')
        xwalk[k] = row
        methods[row['linkage_method']] += 1

    cov = {}
    for row in coverage:
        k = key(row['connector'], row['observed_session_id'])
        need(k not in cov, 'COVERAGE_DUPLICATE')
        need(k in xwalk, 'COVERAGE_NOT_IN_CROSSWALK')
        need(
            row['official_session_id'] ==
            xwalk[k]['official_session_id'],
            'OFFICIAL_ID_DISAGREEMENT'
        )
        cov[k] = row

    need(
        len(cov) == len(xwalk) == 1878,
        'CROSSWALK_COVERAGE_INCOMPLETE'
    )

    win = defaultdict(list)
    for row in windows:
        k = key(row['connector'], row['observed_session_id'])
        need(k in cov, 'WINDOW_NOT_IN_COVERAGE')
        need(
            row['official_session_id'] ==
            cov[k]['official_session_id'],
            'WINDOW_OFFICIAL_ID_MISMATCH'
        )
        v = float(row['measured_ac_input_kwh_trapezoidal'])
        need(0 < v <= 12.500001, 'BAD_SEATTLE_WINDOW_ENERGY')
        win[k].append(v)

    sm = {}
    for row in medians:
        k = key(row['connector'], row['observed_session_id'])
        need(k not in sm, 'MEDIAN_DUPLICATE')
        need(k in cov, 'MEDIAN_NOT_IN_COVERAGE')
        need(
            row['official_session_id'] ==
            cov[k]['official_session_id'],
            'MEDIAN_OFFICIAL_ID_MISMATCH'
        )
        need(
            len(win[k]) == int(row['accepted_15min_windows']),
            'MEDIAN_WINDOW_COUNT_MISMATCH'
        )
        m = float(row['session_median_ac_input_kwh'])
        need(
            abs(float(np.median(win[k])) - m) < 0.00001,
            'MEDIAN_NOT_REPRODUCED'
        )
        sm[k] = row

    need(
        len(sm) == 447
        and sum(map(len, win.values())) == 751,
        'MEDIAN_WINDOW_TOTAL_CHANGED'
    )

    all_london = set(lw)
    all_seattle = set(sm)
    common = sorted(all_london & all_seattle)

    print(
        'SESSION_KEY_FORMAT_COMPATIBLE: YES',
        flush=True
    )
    print(
        'CROSSWALK_OFFICIAL_IDS_RECONCILED:',
        len(cov),
        flush=True
    )
    print(
        'CROSSWALK_LINKAGE_METHODS:',
        json.dumps(dict(methods), sort_keys=True),
        flush=True
    )
    print(
        'LONDON_EPFL_SESSIONS:',
        len(all_london),
        flush=True
    )
    print(
        'SEATTLE_ELIGIBLE_SESSION_MEDIANS:',
        len(all_seattle),
        flush=True
    )
    print(
        'COMMON_COMPOSITE_SESSION_KEYS:',
        len(common),
        flush=True
    )
    print(
        'LONDON_ONLY_KEYS:',
        len(all_london - all_seattle),
        flush=True
    )
    print(
        'SEATTLE_ONLY_KEYS:',
        len(all_seattle - all_london),
        flush=True
    )
    print(
        'LONDON_KEYS_ABSENT_FROM_09F_CROSSWALK:',
        len(all_london - set(xwalk)),
        flush=True
    )

    pair_rows = []
    for k in common:
        a, s = lw[k], sm[k]
        lo = float(a['observed_ac_kwh_cap_50kw'])
        hi = float(s['session_median_ac_input_kwh'])

        need(
            0 <= lo <= 12.500001
            and 0 < hi <= 12.500001,
            'PAIRED_ENERGY_OUT_OF_BOUNDS'
        )

        pair_rows.append({
            'connector': k[0],
            'observed_session_id': k[1],
            'official_session_id':
                xwalk[k]['official_session_id'],
            'crosswalk_linkage_method':
                xwalk[k]['linkage_method'],
            'seattle_coverage_decision':
                cov[k]['coverage_decision'],
            'london_first_15min_cap50_ac_kwh':
                a['observed_ac_kwh_cap_50kw'],
            'london_first_15min_cap11_ac_kwh':
                a['observed_ac_kwh_cap_11kw'],
            'seattle_session_median_15min_ac_kwh':
                s['session_median_ac_input_kwh'],
            'seattle_accepted_windows':
                s['accepted_15min_windows'],
            'london_minus_seattle_method_delta_kwh':
                f'{lo - hi:.6f}',
            'same_15min_timestamp_window_verified': 'NO',
            'difference_is_charger_or_city_effect': 'NOT_ESTABLISHED'
        })

    cols = [
        'connector', 'observed_session_id',
        'official_session_id', 'crosswalk_linkage_method',
        'seattle_coverage_decision',
        'london_first_15min_cap50_ac_kwh',
        'london_first_15min_cap11_ac_kwh',
        'seattle_session_median_15min_ac_kwh',
        'seattle_accepted_windows',
        'london_minus_seattle_method_delta_kwh',
        'same_15min_timestamp_window_verified',
        'difference_is_charger_or_city_effect'
    ]

    output_status = once(
        PAIRS,
        csvbytes(pair_rows, cols)
    )

    london_all = [
        float(r['observed_ac_kwh_cap_50kw'])
        for r in lw.values()
    ]
    london_common = [
        float(lw[k]['observed_ac_kwh_cap_50kw'])
        for k in common
    ]
    seattle_common = [
        float(sm[k]['session_median_ac_input_kwh'])
        for k in common
    ]
    delta_common = [
        x - y
        for x, y in zip(london_common, seattle_common)
    ]

    stats = {
        'london_all_1650_cap50': summary(london_all),
        'london_common_keys_cap50': summary(london_common),
        'seattle_common_keys_session_median': summary(seattle_common),
        'paired_method_delta_london_minus_seattle':
            summary(delta_common)
    }

    for label, value in stats.items():
        print(
            'COHORT_COMPARISON:',
            label,
            json.dumps(value, sort_keys=True),
            flush=True
        )

    if common:
        signs = {
            'london_higher':
                sum(x > 0.00001 for x in delta_common),
            'equal_within_1e5':
                sum(abs(x) <= 0.00001 for x in delta_common),
            'seattle_higher':
                sum(x < -0.00001 for x in delta_common)
        }
    else:
        signs = {}

    print(
        'PAIRED_METHOD_DELTA_SIGNS:',
        json.dumps(signs, sort_keys=True),
        flush=True
    )
    print(
        'PAIRED_SAME_TIMESTAMPS_VERIFIED: NO',
        flush=True
    )

    record = {
        'stage': '0.19D',
        'status':
            'EPFL_COMPOSITE_SESSION_KEYS_CROSSWALK_AND_UNALIGNED_METHODS_RECONCILED',
        'source19c_sha256': sha(C19),
        'source19b_sha256': sha(B19),
        'london13b_sha256': sha(lp),
        'crosswalk09f_sha256': sha(cp),
        'seattle18q_coverage_sha256': sha(sp),
        'seattle18q_windows_sha256': sha(wp),
        'seattle18r_medians_sha256': sha(mp),
        'london_epfl_sessions': len(lw),
        'seattle_eligible_session_medians': len(sm),
        'common_composite_session_keys': len(common),
        'crosswalk_linkage_methods': dict(methods),
        'london_keys_absent_from_crosswalk':
            len(all_london - set(xwalk)),
        'distribution_comparisons': stats,
        'paired_difference_signs': signs,
        'paired_csv_path': str(PAIRS.relative_to(R)),
        'paired_csv_sha256': sha(PAIRS),
        'identity_match_basis':
            'NORMALIZED_CONNECTOR_AND_OBSERVED_ID_WITH_09F_OFFICIAL_ID',
        'same_15min_timestamps_verified': False,
        'method_differences_have_causal_attribution': False,
        'new_mission_simulations': False,
        'raw_data_modified': False,
        'previous_results_modified': False,
        'manuscript_modified': False
    }

    audit_status = once(
        OUT,
        (
            json.dumps(
                record, indent=2,
                sort_keys=True,
                ensure_ascii=False
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '========== FINAL STAGE 0.19D ==========',
        flush=True
    )
    print('STATUS:', record['status'])
    print(
        'PAIRED_CSV:', output_status,
        'SHA256:', sha(PAIRS),
        flush=True
    )
    print(
        'AUDIT:', audit_status,
        'SHA256:', sha(OUT),
        flush=True
    )
    print('NEW_SIMULATIONS: NO')
    print('RAW_DATA_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========', flush=True)


if __name__ == '__main__':
    main()
