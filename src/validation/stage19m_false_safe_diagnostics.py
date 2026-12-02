#!/usr/bin/env python3
"""FromNCharge Stage 0.19M.

Diagnose P50 false-safe mission-scenario cells and P10/P90
sensitivity. All prior scientific sources remain unchanged.
Repeated scenario cells are not independent real missions.
"""

import bisect
import csv
import gzip
import hashlib
import io
import json
import math
import os
from collections import Counter, defaultdict
from pathlib import Path

R = Path('/home/msoylu/alper/FromNCharge').resolve()
T = R / 'results/tables'

L = T / 'stage19l_seattle_paired_mission_replay_audit.json'
OUT = T / 'stage19m_false_safe_case_and_reference_sensitivity_audit.json'
CASES = T / 'stage19m_p50_false_safe_cases.csv'
STRATA = T / 'stage19m_profile_soc_dwell_holdout_strata.csv'

LOCK_L = (
    '01cbfd9959fa9084ad6782dff276f45e23b6c61fda742f23149bc3e6f48eb696'
)

EPS = 1e-9


def need(ok, message):
    if not ok:
        raise RuntimeError(message)


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(1048576), b''):
            h.update(block)
    return h.hexdigest()


def checked(path, digest):
    p = (R / path).resolve()

    need(
        p.is_relative_to(R)
        and p.is_file()
        and not p.is_symlink(),
        'MISSING_OR_UNSAFE_SOURCE: ' + str(path)
    )

    need(
        sha(p) == digest,
        'SOURCE_SHA256_CHANGED: ' + str(path)
    )
    return p


def readcsv(path, required, limit):
    with path.open(
        newline='',
        encoding='utf-8-sig'
    ) as f:
        reader = csv.DictReader(f)
        columns = reader.fieldnames or []

        need(
            columns
            and len(columns) == len(set(columns))
            and set(required) <= set(columns),
            'INVALID_CSV_HEADER: ' + str(path)
        )

        result = []

        for row in reader:
            need(
                None not in row
                and None not in row.values(),
                'MALFORMED_CSV'
            )
            result.append(row)
            need(
                len(result) <= limit,
                'CSV_ROW_SAFETY_LIMIT'
            )

    return result


def number(value):
    x = float(value)
    need(math.isfinite(x), 'NONFINITE_NUMBER')
    return x


def quantile(values, q):
    values = sorted(values)
    t = (len(values) - 1) * q
    lo, hi = math.floor(t), math.ceil(t)
    return values[lo] + (t - lo) * (
        values[hi] - values[lo]
    )


def csvbytes(records, fields):
    f = io.StringIO(newline='')
    writer = csv.DictWriter(
        f,
        fieldnames=fields,
        lineterminator='\n'
    )
    writer.writeheader()
    writer.writerows(records)
    return f.getvalue().encode('utf-8')


def save_once(path, content):
    if path.exists():
        need(
            path.read_bytes() == content,
            'REFUSE_NONIDENTICAL_EXISTING_OUTPUT: '
            + str(path)
        )
        return 'IDENTICAL_REUSED'

    tmp = path.with_name(path.name + '.tmp')
    need(not tmp.exists(), 'TEMP_FILE_EXISTS')

    try:
        tmp.write_bytes(content)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()

    return 'CREATED'


def main():
    print(
        '========== FROMNCHARGE STAGE 0.19M ==========',
        flush=True
    )

    checked(L, LOCK_L)

    audit = json.loads(
        L.read_text(encoding='utf-8')
    )

    need(
        audit['status'] ==
        'SEATTLE_HOLDOUT_PAIRED_NOMINAL_MEASURED_MISSION_REPLAY_AUDITED',
        'STAGE19L_STATUS_CHANGED'
    )

    need(
        audit['old_summary_scenario_rows_reproduced'] == 8568
        and audit['old_summary_mismatch_count'] == 0
        and audit['holdout_scenario_event_cells'] == 1462272
        and audit['external_reference_epfl_sessions'] == 447,
        'STAGE19L_SCIENTIFIC_GATE_FAILED'
    )

    event_path = checked(
        audit['holdout_event_csv_gzip'],
        audit['holdout_event_csv_gzip_sha256']
    )

    scenario_path = checked(
        audit['holdout_scenario_csv'],
        audit['holdout_scenario_csv_sha256']
    )

    session_path = checked(
        'results/tables/stage18r_epfl_session_median_15min_energy.csv',
        audit['source18r_reference_sessions_sha256']
    )

    sessions = readcsv(
        session_path,
        (
            'connector',
            'observed_session_id',
            'session_median_modelled_battery_kwh_eta90'
        ),
        500
    )

    need(len(sessions) == 447, 'REFERENCE_COUNT_CHANGED')

    seen = set()
    energies = []

    for row in sessions:
        identity = (
            row['connector'].casefold(),
            row['observed_session_id']
        )

        need(
            identity not in seen,
            'DUPLICATE_REFERENCE_SESSION'
        )

        seen.add(identity)
        energies.append(
            number(
                row['session_median_modelled_battery_kwh_eta90']
            )
        )

    energies.sort()

    reference = {
        'p10': quantile(energies, 0.10),
        'p50': quantile(energies, 0.50),
        'p90': quantile(energies, 0.90)
    }

    for tag, energy in reference.items():
        need(
            abs(
                energy -
                audit[
                    'measured_reference_eta090_p10_p50_p90_kwh'
                ][tag]
            ) < 1e-7,
            'REFERENCE_QUANTILE_CHANGED'
        )

    nominal = number(
        audit[
            'nominal_50kw_15min_battery_energy_eta090_kwh'
        ]
    )

    need(
        abs(nominal - 11.25) < 1e-9,
        'NOMINAL_ENERGY_CHANGED'
    )

    required_columns = {
        'road_mask_id',
        'site_mask_id',
        'incident_number',
        'temporal_split',
        'profile',
        'initial_soc_fraction',
        'scene_dwell_min',
        'direct_nocharge_reserve_safe',
        'charge_required_kwh',
        'nominal_battery_kwh',
        'measured_session_p50_battery_kwh',
        'nominal_direct_or_15min_feasible',
        'measured_direct_or_p50_feasible',
        'nominal_false_safe_p50',
        'charge_essential_nominal_feasible',
        'false_safe_reference_sessions_of_447',
        'actual_emergency_ev_charging_observed'
    }

    scenario_groups = defaultdict(Counter)
    physical_groups = defaultdict(Counter)
    totals = Counter()

    cases = []
    distinct_incidents = set()
    charge_requirements = []

    # Each reference session receives a count of holdout cells
    # in which its measured energy would be insufficient.
    reference_difference = [0] * 448

    with gzip.open(
        event_path,
        mode='rt',
        encoding='utf-8',
        newline=''
    ) as stream:

        reader = csv.DictReader(stream)
        columns = reader.fieldnames or []

        need(
            len(columns) == len(set(columns))
            and required_columns <= set(columns),
            'EVENT_SCHEMA_CHANGED'
        )

        for row in reader:
            need(
                None not in row
                and None not in row.values(),
                'MALFORMED_EVENT_ROW'
            )

            need(
                row['temporal_split'] == 'holdout'
                and row[
                    'actual_emergency_ev_charging_observed'
                ] == 'NO',
                'FIELD_PROVENANCE_CHANGED'
            )

            distinct_incidents.add(
                row['incident_number']
            )

            need(
                abs(
                    number(row['nominal_battery_kwh'])
                    - nominal
                ) < 1e-7
                and abs(
                    number(
                        row['measured_session_p50_battery_kwh']
                    ) - reference['p50']
                ) < 1e-6,
                'ENERGY_REFERENCE_CHANGED'
            )

            road = row['road_mask_id']
            site = row['site_mask_id']
            profile = row['profile']
            soc = row['initial_soc_fraction']
            dwell = row['scene_dwell_min']

            scenario_key = (
                road, site, profile, soc, dwell
            )
            physical_key = (
                profile, soc, dwell
            )

            direct = int(
                row['direct_nocharge_reserve_safe']
            )

            nominal_ok = int(
                row['nominal_direct_or_15min_feasible']
            )

            measured_ok = int(
                row['measured_direct_or_p50_feasible']
            )

            false_safe = int(
                row['nominal_false_safe_p50']
            )

            essential = int(
                row['charge_essential_nominal_feasible']
            )

            failed_references = int(
                row['false_safe_reference_sessions_of_447']
            )

            need(
                all(
                    x in (0, 1)
                    for x in (
                        direct,
                        nominal_ok,
                        measured_ok,
                        false_safe,
                        essential
                    )
                ),
                'INVALID_BINARY_DECISION'
            )

            need(
                false_safe == int(
                    nominal_ok == 1
                    and measured_ok == 0
                )
                and not (
                    measured_ok == 1
                    and nominal_ok == 0
                ),
                'PAIRED_DECISION_MISMATCH'
            )

            need(
                not false_safe
                or (
                    essential == 1
                    and direct == 0
                ),
                'FALSE_SAFE_OUTSIDE_CHARGE_ESSENTIAL'
            )

            if essential:
                required = number(
                    row['charge_required_kwh']
                )

                need(
                    1e-8 < required <= nominal + EPS
                    and direct == 0
                    and nominal_ok == 1,
                    'ESSENTIAL_ENERGY_CONTRACT_CHANGED'
                )

                fail_p10 = int(
                    required > reference['p10'] + EPS
                )
                fail_p50 = int(
                    required > reference['p50'] + EPS
                )
                fail_p90 = int(
                    required > reference['p90'] + EPS
                )

                need(
                    fail_p50 == false_safe,
                    'P50_THRESHOLD_REPLAY_MISMATCH'
                )

                n_failed = bisect.bisect_left(
                    energies,
                    required - EPS
                )

                need(
                    n_failed == failed_references,
                    '447_SESSION_REPLAY_MISMATCH'
                )

                if n_failed:
                    reference_difference[0] += 1
                    reference_difference[n_failed] -= 1

                charge_requirements.append(required)

            else:
                fail_p10 = 0
                fail_p50 = 0
                fail_p90 = 0

                need(
                    failed_references == 0,
                    'UNEXPECTED_REFERENCE_FAILURE'
                )

            changes = {
                'events': 1,
                'nominal': nominal_ok,
                'measured_p50': measured_ok,
                'false_safe_p10': fail_p10,
                'false_safe_p50': fail_p50,
                'false_safe_p90': fail_p90,
                'charge_essential': essential,
                'reference_false_safe_sum':
                    failed_references
            }

            scenario_groups[
                scenario_key
            ].update(changes)

            physical_groups[
                physical_key
            ].update(changes)

            totals.update(changes)

            if false_safe:
                cases.append({
                    'road_mask_id': road,
                    'site_mask_id': site,
                    'incident_number':
                        row['incident_number'],
                    'profile': profile,
                    'initial_soc_fraction': soc,
                    'scene_dwell_min': dwell,
                    'required_charge_kwh':
                        f'{required:.9f}',
                    'measured_p50_battery_kwh':
                        f"{reference['p50']:.9f}",
                    'nominal_battery_kwh':
                        f'{nominal:.6f}',
                    'required_minus_p50_kwh':
                        f"{required-reference['p50']:.9f}",
                    'nominal_minus_required_kwh':
                        f'{nominal-required:.9f}',
                    'failing_reference_sessions_of_447':
                        failed_references,
                    'failing_reference_fraction':
                        f'{failed_references/447:.9f}',
                    'real_emergency_ev_mission_observed':
                        'NO'
                })

            if totals['events'] % 250000 == 0:
                print(
                    'EVENT_CELLS_VALIDATED:',
                    totals['events'],
                    flush=True
                )

    need(
        totals['events'] == 1462272
        and len(distinct_incidents) == 512
        and len(scenario_groups) == 2856
        and len(physical_groups) == 24,
        'HOLDOUT_POPULATION_CHANGED'
    )

    need(
        totals['false_safe_p50'] == 2
        and len(cases) == 2
        and totals['charge_essential'] == 3212
        and totals['nominal'] == 838779
        and totals['measured_p50'] == 838777,
        'STAGE19L_PRIMARY_COUNTS_CHANGED'
    )

    need(
        totals['false_safe_p10']
        >= totals['false_safe_p50']
        >= totals['false_safe_p90'],
        'P10_P50_P90_MONOTONICITY_FAILED'
    )

    old_totals = audit[
        'holdout_overall_totals_repeated_cells'
    ]

    comparison_fields = (
        (
            'false_safe_direct_or_p10',
            'false_safe_p10'
        ),
        (
            'false_safe_direct_or_p50',
            'false_safe_p50'
        ),
        (
            'false_safe_direct_or_p90',
            'false_safe_p90'
        ),
        (
            'charge_essential_nominal_feasible',
            'charge_essential'
        ),
        (
            'false_safe_reference_session_sum_over_447',
            'reference_false_safe_sum'
        )
    )

    for old_field, current_field in comparison_fields:
        need(
            totals[current_field]
            == int(old_totals[old_field]),
            '19L_AGGREGATION_MISMATCH: ' + old_field
        )

    original_scenarios = readcsv(
        scenario_path,
        (
            'road_mask_id',
            'site_mask_id',
            'profile',
            'initial_soc_fraction',
            'scene_dwell_min',
            'temporal_split',
            'charge_essential_nominal_feasible',
            'false_safe_direct_or_p10',
            'false_safe_direct_or_p50',
            'false_safe_direct_or_p90',
            'mean_false_safe_count_across_447_reference_sessions'
        ),
        3000
    )

    need(
        len(original_scenarios) == 2856,
        'SCENARIO_COUNT_CHANGED'
    )

    checked_keys = set()
    scenario_mismatches = 0

    for row in original_scenarios:
        need(
            row['temporal_split'] == 'holdout',
            'UNEXPECTED_SCENARIO_SPLIT'
        )

        k = (
            row['road_mask_id'],
            row['site_mask_id'],
            row['profile'],
            row['initial_soc_fraction'],
            row['scene_dwell_min']
        )

        need(
            k in scenario_groups
            and k not in checked_keys,
            'SCENARIO_KEY_MISSING_OR_DUPLICATE'
        )

        checked_keys.add(k)
        calculated = scenario_groups[k]

        checks = (
            (
                int(
                    row[
                        'charge_essential_nominal_feasible'
                    ]
                ),
                calculated['charge_essential']
            ),
            (
                int(row['false_safe_direct_or_p10']),
                calculated['false_safe_p10']
            ),
            (
                int(row['false_safe_direct_or_p50']),
                calculated['false_safe_p50']
            ),
            (
                int(row['false_safe_direct_or_p90']),
                calculated['false_safe_p90']
            )
        )

        mean_calculated = (
            calculated['reference_false_safe_sum']
            / 447
        )

        mean_recorded = number(
            row[
                'mean_false_safe_count_across_447_reference_sessions'
            ]
        )

        if (
            any(a != b for a, b in checks)
            or abs(
                mean_calculated - mean_recorded
            ) > 0.000002
        ):
            scenario_mismatches += 1

    need(
        scenario_mismatches == 0
        and len(checked_keys) == 2856,
        'SCENARIO_REPLAY_VALIDATION_FAILED'
    )

    reference_failure_counts = []
    running = 0

    for i in range(447):
        running += reference_difference[i]
        reference_failure_counts.append(running)

    need(
        sum(reference_failure_counts)
        == totals['reference_false_safe_sum'],
        'REFERENCE_SENSITIVITY_TOTAL_MISMATCH'
    )

    strata_rows = []

    for (profile, soc, dwell), counts in sorted(
        physical_groups.items()
    ):
        denominator = counts['charge_essential']

        strata_rows.append({
            'profile': profile,
            'initial_soc_fraction': soc,
            'scene_dwell_min': dwell,
            'holdout_repeated_cells':
                counts['events'],
            'charge_essential_nominal_feasible':
                denominator,
            'false_safe_p10':
                counts['false_safe_p10'],
            'false_safe_p50':
                counts['false_safe_p50'],
            'false_safe_p90':
                counts['false_safe_p90'],
            'p50_fraction_of_charge_essential':
                f"{counts['false_safe_p50']/denominator:.9f}"
                if denominator else '',
            'independent_mission_probability':
                'NOT_ESTIMATED'
        })

    case_status = save_once(
        CASES,
        csvbytes(cases, list(cases[0]))
    )

    strata_status = save_once(
        STRATA,
        csvbytes(strata_rows, list(strata_rows[0]))
    )

    result = {
        'stage': '0.19M',
        'status':
            'SEATTLE_HOLDOUT_FALSE_SAFE_TWO_CASES_AND_REFERENCE_SENSITIVITY_AUDITED',
        'source19l_audit_sha256': sha(L),
        'source19l_event_gzip_sha256':
            sha(event_path),
        'source19l_scenario_csv_sha256':
            sha(scenario_path),
        'reference_sessions_sha256':
            sha(session_path),
        'old_19l_scenario_rows_reproduced':
            len(original_scenarios),
        'scenario_mismatches':
            scenario_mismatches,
        'distinct_selected_holdout_incident_ids':
            len(distinct_incidents),
        'repeated_holdout_cells':
            totals['events'],
        'charge_essential_nominal_feasible':
            totals['charge_essential'],
        'false_safe_by_reference': {
            'p10': totals['false_safe_p10'],
            'p50': totals['false_safe_p50'],
            'p90': totals['false_safe_p90']
        },
        'reference_battery_kwh':
            reference,
        'false_safe_p50_distinct_incident_ids':
            len({
                r['incident_number']
                for r in cases
            }),
        'false_safe_p50_distinct_masks':
            len({
                (
                    r['road_mask_id'],
                    r['site_mask_id']
                )
                for r in cases
            }),
        'charge_essential_required_energy_kwh': {
            'n': len(charge_requirements),
            'minimum': min(charge_requirements),
            'p10': quantile(charge_requirements, .10),
            'median': quantile(charge_requirements, .50),
            'p90': quantile(charge_requirements, .90),
            'maximum': max(charge_requirements)
        },
        'reference_session_false_safe_cell_distribution': {
            'n': len(reference_failure_counts),
            'minimum': min(reference_failure_counts),
            'p10': quantile(reference_failure_counts, .10),
            'median': quantile(reference_failure_counts, .50),
            'p90': quantile(reference_failure_counts, .90),
            'maximum': max(reference_failure_counts),
            'mean':
                sum(reference_failure_counts) / 447
        },
        'cases_csv':
            str(CASES.relative_to(R)),
        'cases_csv_sha256':
            sha(CASES),
        'strata_csv':
            str(STRATA.relative_to(R)),
        'strata_csv_sha256':
            sha(STRATA),
        'interpretation':
            'Repeated counterfactual scenario-event cells, not independent observed missions',
        'source_data_modified': False,
        'previous_results_modified': False,
        'manuscript_modified': False
    }

    audit_status = save_once(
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
        'EXISTING_19L_SCENARIO_REPLAY:',
        len(original_scenarios),
        'MISMATCHES:',
        scenario_mismatches,
        flush=True
    )

    print(
        'SELECTED_DISTINCT_HOLDOUT_INCIDENTS:',
        len(distinct_incidents),
        flush=True
    )

    print(
        'FALSE_SAFE_P10_P50_P90:',
        json.dumps(
            result['false_safe_by_reference'],
            sort_keys=True
        ),
        flush=True
    )

    print(
        'CHARGE_ESSENTIAL_NOMINAL_FEASIBLE:',
        totals['charge_essential'],
        flush=True
    )

    print(
        'FALSE_SAFE_P50_DISTINCT_INCIDENT_IDS:',
        result['false_safe_p50_distinct_incident_ids'],
        flush=True
    )

    print(
        'FALSE_SAFE_P50_DISTINCT_MASKS:',
        result['false_safe_p50_distinct_masks'],
        flush=True
    )

    for row in cases:
        print(
            'FALSE_SAFE_CASE:',
            json.dumps(
                row,
                sort_keys=True,
                ensure_ascii=False
            ),
            flush=True
        )

    print(
        'REQUIRED_ENERGY_CHARGE_ESSENTIAL:',
        json.dumps(
            result['charge_essential_required_energy_kwh'],
            sort_keys=True
        ),
        flush=True
    )

    print(
        'REFERENCE_SESSION_FALSE_SAFE_CELL_DISTRIBUTION:',
        json.dumps(
            result[
                'reference_session_false_safe_cell_distribution'
            ],
            sort_keys=True
        ),
        flush=True
    )

    for row in strata_rows:
        if (
            int(row['false_safe_p10']) > 0
            or int(row['false_safe_p50']) > 0
        ):
            print(
                'ACTIVE_PROFILE_SOC_DWELL:',
                json.dumps(row, sort_keys=True),
                flush=True
            )

    print(
        '========== FINAL STAGE 0.19M ==========',
        flush=True
    )

    print('STATUS:', result['status'])
    print(
        'CASES_CSV:', case_status,
        'SHA256:', sha(CASES)
    )
    print(
        'STRATA_CSV:', strata_status,
        'SHA256:', sha(STRATA)
    )
    print(
        'AUDIT:', audit_status,
        'SHA256:', sha(OUT)
    )

    print('OBSERVED_FIELD_FAILURE_RATE_ESTIMATED: NO')
    print('RAW_DATA_MODIFIED: NO')
    print('PREVIOUS_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========', flush=True)


if __name__ == '__main__':
    main()
