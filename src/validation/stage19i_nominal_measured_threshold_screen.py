#!/usr/bin/env python3
"""FromNCharge Stage 0.19I.

Read-only nominal versus measured energy threshold screening.
This is NOT an emergency mission simulation.
"""

import csv
import hashlib
import io
import json
import math
import os
from pathlib import Path
from statistics import median

R = Path('/home/msoylu/alper/FromNCharge').resolve()
T = R / 'results/tables'

H = T / 'stage19h_first_window_gate_decomposition_audit.json'
D = T / 'stage19d_epfl_session_join_audit.json'
B = T / 'stage19b_epfl_cohort_reconciliation_audit.json'

OUTPUT = T / 'stage19i_energy_threshold_screen_audit.json'
CSVOUT = T / 'stage19i_energy_threshold_screen.csv'

H_SHA = (
    '0ad8764874d2d336d13db8bd4618bb287551067c9bba4e51005bb49e6a2bf454'
)

D_SHA = (
    '89fb4c15269f089b9c80a07fa4a0c563e859463f9ce3efece108c02a9b606275'
)

ETA = 0.90

GRIDS = {
    '50': (1.0, 2.0, 4.0, 6.0, 8.0, 10.0, 11.25),
    '11': (0.5, 1.0, 1.5, 2.0, 2.475)
}


def need(ok, label):
    if not ok:
        raise RuntimeError(label)


def sha(path):
    h = hashlib.sha256()

    with path.open('rb') as f:
        for part in iter(
            lambda: f.read(1 << 20), b''
        ):
            h.update(part)

    return h.hexdigest()


def safe(relative, expected):
    p = (R / relative).resolve()

    need(
        p.is_relative_to(R)
        and p.is_file()
        and not p.is_symlink(),
        'MISSING_OR_UNSAFE_SOURCE: ' + str(relative)
    )

    need(
        sha(p) == expected,
        'SOURCE_HASH_CHANGED: ' + str(relative)
    )

    return p


def readcsv(path, expected_cols):
    with path.open(
        'r',
        encoding='utf-8-sig',
        newline=''
    ) as f:
        rd = csv.DictReader(f)
        cols = rd.fieldnames or []

        need(
            set(expected_cols) <= set(cols)
            and len(cols) == len(set(cols)),
            'SOURCE_SCHEMA_CHANGED: ' + str(path)
        )

        result = list(rd)

    need(
        all(
            None not in row
            and None not in row.values()
            for row in result
        ),
        'MALFORMED_CSV: ' + str(path)
    )

    return result


def value(s):
    a = float(s)

    need(
        math.isfinite(a),
        'NONFINITE_ENERGY'
    )

    return a


def quantile(values, q):
    a = sorted(values)

    x = (len(a) - 1) * q
    lo = int(math.floor(x))
    hi = int(math.ceil(x))

    return a[lo] + (x - lo) * (
        a[hi] - a[lo]
    )


def save_once(path, data):
    if path.exists():
        need(
            path.read_bytes() == data,
            'REFUSE_NONIDENTICAL_EXISTING_OUTPUT: '
            + str(path)
        )

        return 'IDENTICAL_REUSED'

    tmp = path.with_name(
        path.name + '.tmp'
    )

    need(
        not tmp.exists(),
        'TEMP_ALREADY_EXISTS'
    )

    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()

    return 'CREATED'


def report_schema():
    inventory = []

    names = [
        'stage18r_seattle_measured_window_completion_summary.csv',
        'stage18r_seattle_measured_window_completion_audit.json',
        'stage14c_energy_capacity_coupling_audit.json'
    ]

    for name in names:
        p = T / name

        rec = {
            'path': str(p.relative_to(R)),
            'present': p.is_file()
        }

        if p.is_file():
            rec['sha256'] = sha(p)

            if p.suffix == '.csv':
                with p.open(
                    'r',
                    encoding='utf-8-sig',
                    newline=''
                ) as f:
                    rd = csv.reader(f)
                    rec['columns'] = next(rd, [])

            else:
                data = json.loads(
                    p.read_text(encoding='utf-8')
                )

                rec['json_keys'] = sorted(
                    data.keys()
                )

                rec['status'] = data.get(
                    'status'
                )

                rec['output_like_fields'] = {
                    k: v
                    for k, v in data.items()
                    if (
                        'csv' in k.lower()
                        or 'output' in k.lower()
                    )
                    and isinstance(v, str)
                }

        inventory.append(rec)

    return inventory


def main():
    print(
        '========== FROMNCHARGE STAGE 0.19I ==========',
        flush=True
    )

    need(
        sha(H) == H_SHA,
        'STAGE19H_HASH_CHANGED'
    )

    need(
        sha(D) == D_SHA,
        'STAGE19D_HASH_CHANGED'
    )

    h = json.loads(
        H.read_text(encoding='utf-8')
    )

    d = json.loads(
        D.read_text(encoding='utf-8')
    )

    b = json.loads(
        B.read_text(encoding='utf-8')
    )

    need(
        h['status']
        == 'EPFL_FIRST_WINDOW_CAP_GATE_AND_SAME_INTERVAL_AUDIT_COMPLETE',
        'STAGE19H_STATUS_CHANGED'
    )

    need(
        d['status']
        == 'EPFL_COMPOSITE_SESSION_KEYS_CROSSWALK_AND_UNALIGNED_METHODS_RECONCILED',
        'STAGE19D_STATUS_CHANGED'
    )

    need(
        d['source19b_sha256'] == sha(B),
        '19B_TO_19D_LINK_CHANGED'
    )

    need(
        h['common_sessions']
        == d['common_composite_session_keys']
        == 447,
        'COMMON_COHORT_CHANGED'
    )

    need(
        h['counts']['exact_same_interval'] == 147
        and h['counts']['no_interval_overlap'] == 220,
        'TIMESTAMP_DIAGNOSTICS_CHANGED'
    )

    london_path = safe(
        b['london_13b_windows_path'],
        b['london_13b_windows_sha256']
    )

    pairs_path = safe(
        d['paired_csv_path'],
        d['paired_csv_sha256']
    )

    hdetail_path = safe(
        h['detail_csv'],
        h['detail_sha256']
    )

    london = readcsv(
        london_path,
        (
            'source',
            'session_key',
            'observed_ac_kwh_cap_11kw',
            'observed_ac_kwh_cap_50kw'
        )
    )

    pairs = readcsv(
        pairs_path,
        (
            'connector',
            'observed_session_id',
            'london_first_15min_cap50_ac_kwh',
            'london_first_15min_cap11_ac_kwh',
            'seattle_session_median_15min_ac_kwh'
        )
    )

    hdetail = readcsv(
        hdetail_path,
        (
            'connector',
            'observed_session_id',
            'exact_15min_interval_in_seattle_windows'
        )
    )

    need(
        len(london) == 1668
        and len(pairs) == 447
        and len(hdetail) == 447,
        'COHORT_COUNTS_CHANGED'
    )

    l_all = [
        r for r in london
        if r['source'] == 'EPFL_DC_AC_INPUT'
    ]

    need(
        len(l_all) == 1650
        and len({
            r['session_key']
            for r in l_all
        }) == 1650,
        'LONDON_1650_CHANGED'
    )

    london_index = {
        r['session_key'].casefold(): r
        for r in l_all
    }

    detail_index = {
        (
            r['connector'].casefold(),
            r['observed_session_id']
        ): r
        for r in hdetail
    }

    need(
        len(detail_index) == 447,
        'HDETAIL_COMPOSITE_KEYS_NOT_UNIQUE'
    )

    need(
        len({
            (
                r['connector'].casefold(),
                r['observed_session_id']
            )
            for r in pairs
        }) == 447,
        'PAIRED_COMPOSITE_KEYS_NOT_UNIQUE'
    )

    groups = {
        (
            'LONDON_ALL_FIRST_WINDOW',
            '50'
        ): [
            value(
                r['observed_ac_kwh_cap_50kw']
            )
            for r in l_all
        ],

        (
            'LONDON_ALL_FIRST_WINDOW',
            '11'
        ): [
            value(
                r['observed_ac_kwh_cap_11kw']
            )
            for r in l_all
        ],

        (
            'LONDON_COMMON_447_FIRST_WINDOW',
            '50'
        ): [],

        (
            'LONDON_COMMON_447_FIRST_WINDOW',
            '11'
        ): [],

        (
            'SEATTLE_COMMON_447_SESSION_MEDIAN',
            '50'
        ): [],

        (
            'LONDON_EXACT_INTERVAL_147_FIRST_WINDOW',
            '50'
        ): []
    }

    for row in pairs:
        k = (
            row['connector'].casefold(),
            row['observed_session_id']
        )

        lk = (
            k[0] + '|' + k[1]
        ).casefold()

        need(
            lk in london_index
            and k in detail_index,
            'JOIN_KEY_NOT_FOUND'
        )

        a = london_index[lk]

        e50 = value(
            row[
                'london_first_15min_cap50_ac_kwh'
            ]
        )

        e11 = value(
            row[
                'london_first_15min_cap11_ac_kwh'
            ]
        )

        need(
            abs(
                e50 - value(
                    a['observed_ac_kwh_cap_50kw']
                )
            ) <= 1e-6
            and abs(
                e11 - value(
                    a['observed_ac_kwh_cap_11kw']
                )
            ) <= 1e-6,
            'LONDON_JOINED_ENERGY_CHANGED'
        )

        groups[
            (
                'LONDON_COMMON_447_FIRST_WINDOW',
                '50'
            )
        ].append(e50)

        groups[
            (
                'LONDON_COMMON_447_FIRST_WINDOW',
                '11'
            )
        ].append(e11)

        groups[
            (
                'SEATTLE_COMMON_447_SESSION_MEDIAN',
                '50'
            )
        ].append(
            value(
                row[
                    'seattle_session_median_15min_ac_kwh'
                ]
            )
        )

        if (
            detail_index[k][
                'exact_15min_interval_in_seattle_windows'
            ] == 'YES'
        ):
            groups[
                (
                    'LONDON_EXACT_INTERVAL_147_FIRST_WINDOW',
                    '50'
                )
            ].append(e50)

    need(
        len(
            groups[
                (
                    'LONDON_EXACT_INTERVAL_147_FIRST_WINDOW',
                    '50'
                )
            ]
        ) == 147,
        'EXACT_INTERVAL_COHORT_CHANGED'
    )

    need(
        all(
            len(v) > 0
            for v in groups.values()
        ),
        'EMPTY_ENERGY_GROUP'
    )

    output_rows = []

    for (group, cap), energies in sorted(
        groups.items()
    ):
        nominal_ac = float(cap) * 0.25

        nominal_battery = (
            ETA * nominal_ac
        )

        need(
            all(
                -1e-7 <= e <= nominal_ac + 1e-5
                for e in energies
            ),
            'ENERGY_EXCEEDS_NOMINAL_CAP: '
            + group
        )

        print(
            'GROUP:', group,
            'CAP_KW:', cap,
            'N:', len(energies),
            'MEDIAN_AC_KWH:',
            round(median(energies), 6),
            flush=True
        )

        for threshold in GRIDS[cap]:
            need(
                0 < threshold
                <= nominal_battery + 1e-9,
                'INVALID_THRESHOLD'
            )

            nominal_feasible = len(
                energies
            )

            measured_feasible = sum(
                ETA * e + 1e-10 >= threshold
                for e in energies
            )

            shortfall = (
                nominal_feasible
                - measured_feasible
            )

            output_rows.append({
                'measurement_cohort': group,
                'power_cap_kw': cap,
                'eta_assumption':
                    f'{ETA:.2f}',
                'battery_energy_requirement_kwh':
                    f'{threshold:.6f}',
                'session_units':
                    len(energies),
                'nominal_energy_only_feasible_sessions':
                    nominal_feasible,
                'measured_energy_only_feasible_sessions':
                    measured_feasible,
                'nominal_feasible_but_measured_short_sessions':
                    shortfall,
                'short_fraction_in_selected_session_cohort':
                    f'{shortfall / len(energies):.8f}',
                'this_is_mission_failure_count':
                    'NO',
                'this_is_observed_emergency_ev_success':
                    'NO'
            })

    fields = list(output_rows[0])

    buffer = io.StringIO(newline='')

    writer = csv.DictWriter(
        buffer,
        fieldnames=fields,
        lineterminator='\n'
    )

    writer.writeheader()
    writer.writerows(output_rows)

    row_status = save_once(
        CSVOUT,
        buffer.getvalue().encode('utf-8')
    )

    inventory = report_schema()

    for item in inventory:
        print(
            'MISSION_INPUT_SCHEMA:',
            json.dumps(
                item,
                sort_keys=True
            ),
            flush=True
        )

    focus = [
        r for r in output_rows
        if r['measurement_cohort'] in (
            'LONDON_ALL_FIRST_WINDOW',
            'SEATTLE_COMMON_447_SESSION_MEDIAN'
        )
        and r[
            'battery_energy_requirement_kwh'
        ] in (
            '6.000000',
            '8.000000',
            '10.000000'
        )
    ]

    for row in focus:
        print(
            'ENERGY_ONLY_THRESHOLD_RESULT:',
            json.dumps(
                row,
                sort_keys=True
            ),
            flush=True
        )

    audit = {
        'stage': '0.19I',
        'status':
            'ENERGY_ONLY_NOMINAL_MEASURED_THRESHOLD_SCREEN_COMPLETE',
        'source19h_sha256': sha(H),
        'source19d_sha256': sha(D),
        'source19b_sha256': sha(B),
        'source_london_windows_sha256':
            sha(london_path),
        'source_common_pairs_sha256':
            sha(pairs_path),
        'source_same_interval_detail_sha256':
            sha(hdetail_path),
        'assumed_ac_to_battery_efficiency':
            ETA,
        'nominal_meter_energy_rule':
            'P_cap_kW * 0.25_hours',
        'decision_rule':
            'battery_energy >= required_battery_kWh',
        'thresholds_are_exploratory_not_observed_mission_demands':
            True,
        'london_1650_vs_seattle_447_have_different_selection_and_window_rules':
            True,
        'london_147_are_exact_timestamps_not_seattle_session_median_equivalent':
            True,
        'same_session_measured_energy_exceeds_nominal_cap':
            False,
        'new_mission_simulations':
            False,
        'session_shortfall_is_not_mission_false_safe_rate':
            True,
        'mission_input_schema_inventory':
            inventory,
        'threshold_csv':
            str(CSVOUT.relative_to(R)),
        'threshold_csv_sha256':
            sha(CSVOUT),
        'group_summaries': {
            group + '|' + cap: {
                'sessions': len(v),
                'ac_p10_kwh':
                    quantile(v, .1),
                'ac_median_kwh':
                    quantile(v, .5),
                'ac_p90_kwh':
                    quantile(v, .9),
                'at_nominal_cap_count': sum(
                    abs(
                        e - float(cap) * .25
                    ) <= 1e-5
                    for e in v
                )
            }
            for (group, cap), v
            in sorted(groups.items())
        },
        'original_data_modified':
            False,
        'old_results_modified':
            False,
        'manuscript_modified':
            False
    }

    audit_status = save_once(
        OUTPUT,
        (
            json.dumps(
                audit,
                indent=2,
                ensure_ascii=False,
                sort_keys=True
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '========== FINAL STAGE 0.19I ==========',
        flush=True
    )

    print(
        'STATUS:',
        audit['status']
    )

    print(
        'ENERGY_THRESHOLD_ROWS:',
        len(output_rows)
    )

    print(
        'THRESHOLD_CSV:',
        row_status,
        'SHA256:',
        sha(CSVOUT)
    )

    print(
        'AUDIT:',
        audit_status,
        'SHA256:',
        sha(OUTPUT)
    )

    print(
        'ACTUAL_MISSION_FALSE_SAFE_ANALYSIS_COMPLETED: NO'
    )

    print('RAW_DATA_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========')


if __name__ == '__main__':
    main()
