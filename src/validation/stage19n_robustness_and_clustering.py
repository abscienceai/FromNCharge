#!/usr/bin/env python3
"""FromNCharge 0.19N: false-safe concentration and robustness.

Replays Stage 19L decisions with changed charging eta or
deterministic energy margins. No new routing, optimization,
source modification, or observed field failure claims.
"""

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
M = T / 'stage19m_false_safe_case_and_reference_sensitivity_audit.json'

OUT = T / 'stage19n_seattle_false_safe_robustness_audit.json'
CSVOUT = T / 'stage19n_eta_quantile_margin_sensitivity.csv'

LOCK_L = (
    '01cbfd9959fa9084ad6782dff276f45e23b6c61fda742f23149bc3e6f48eb696'
)
LOCK_M = (
    '4500c4dd097b1780ef8f4d9fd50fd0379cf1bcedf25f3c709978f9cb931a15cb'
)

ETAS = (0.80, 0.90, 0.95)
QUANTILES = (
    ('p10', .10),
    ('p50', .50),
    ('p90', .90)
)
MARGINS = (
    -.25, -.10, -.05, -.02, -.01,
    0., .01, .02, .05, .10, .25
)
EPS = 1e-9


def need(ok, message):
    if not ok:
        raise RuntimeError(message)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(
            lambda: f.read(1048576), b''
        ):
            h.update(chunk)
    return h.hexdigest()


def checked(relative, expected):
    p = (R / relative).resolve()
    need(
        p.is_relative_to(R)
        and p.is_file()
        and not p.is_symlink(),
        'MISSING_OR_UNSAFE_SOURCE: ' + str(relative)
    )
    need(
        sha(p) == expected,
        'SOURCE_SHA_CHANGED: ' + str(relative)
    )
    return p


def percentile(values, q):
    a = sorted(values)
    t = (len(a) - 1) * q
    i = math.floor(t)
    j = math.ceil(t)
    return a[i] + (t - i) * (a[j] - a[i])


def read_sessions(path):
    energies = []
    ids = set()

    with path.open(
        encoding='utf-8-sig',
        newline=''
    ) as f:
        reader = csv.DictReader(f)
        need(
            reader.fieldnames
            and {
                'connector',
                'observed_session_id',
                'session_median_ac_input_kwh',
                'session_median_modelled_battery_kwh_eta90'
            } <= set(reader.fieldnames),
            'SESSION_SCHEMA_CHANGED'
        )

        for row in reader:
            need(
                None not in row and None not in row.values(),
                'BAD_SESSION_ROW'
            )

            identity = (
                row['connector'].strip().casefold(),
                row['observed_session_id'].strip()
            )
            need(
                identity not in ids,
                'DUPLICATE_REFERENCE_SESSION'
            )
            ids.add(identity)

            ac = float(row['session_median_ac_input_kwh'])
            battery = float(
                row['session_median_modelled_battery_kwh_eta90']
            )

            need(
                math.isfinite(ac)
                and math.isfinite(battery)
                and 0 < ac <= 12.500001
                and abs(battery - .90 * ac) < 2e-6,
                'REFERENCE_ENERGY_INVALID'
            )

            energies.append((ac, battery))

    need(len(energies) == 447, 'REFERENCE_447_CHANGED')
    return energies


def fresh():
    return {
        'false_safe': 0,
        'denominator': 0,
        'incidents': set(),
        'masks': set(),
        'profiles': Counter(),
        'strata': Counter(),
        'mask_counts': Counter()
    }


def add_failure(s, incident, road, site, profile, soc, dwell):
    s['false_safe'] += 1
    s['incidents'].add(incident)
    s['masks'].add((road, site))
    s['profiles'][profile] += 1
    s['strata'][(profile, soc, dwell)] += 1
    s['mask_counts'][(road, site)] += 1


def serial(s):
    return {
        'false_safe_cells': s['false_safe'],
        'charge_essential_nominal_feasible_cells':
            s['denominator'],
        'fraction_in_selected_repeated_cells':
            (
                s['false_safe'] / s['denominator']
                if s['denominator'] else None
            ),
        'distinct_incident_ids':
            len(s['incidents']),
        'distinct_road_site_masks':
            len(s['masks']),
        'profile_counts':
            dict(sorted(s['profiles'].items())),
        'incident_ids':
            sorted(s['incidents'])[:30],
        'top_strata': [
            {
                'profile': k[0],
                'soc': k[1],
                'dwell_min': k[2],
                'cells': v
            }
            for k, v in s['strata'].most_common(15)
        ],
        'top_masks': [
            {
                'road_mask_id': k[0],
                'site_mask_id': k[1],
                'cells': v
            }
            for k, v in s['mask_counts'].most_common(15)
        ]
    }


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
        '========== FROMNCHARGE STAGE 0.19N ==========',
        flush=True
    )

    checked(L, LOCK_L)
    checked(M, LOCK_M)

    l = json.loads(L.read_text(encoding='utf-8'))
    m = json.loads(M.read_text(encoding='utf-8'))

    need(
        l['status'] ==
        'SEATTLE_HOLDOUT_PAIRED_NOMINAL_MEASURED_MISSION_REPLAY_AUDITED',
        '19L_STATUS_CHANGED'
    )

    need(
        m['status'] ==
        'SEATTLE_HOLDOUT_FALSE_SAFE_TWO_CASES_AND_REFERENCE_SENSITIVITY_AUDITED',
        '19M_STATUS_CHANGED'
    )

    need(
        m['source19l_audit_sha256'] == sha(L),
        '19M_TO_19L_LINEAGE_CHANGED'
    )

    events_path = checked(
        l['holdout_event_csv_gzip'],
        l['holdout_event_csv_gzip_sha256']
    )

    sessions_path = checked(
        'results/tables/stage18r_epfl_session_median_15min_energy.csv',
        l['source18r_reference_sessions_sha256']
    )

    sessions = read_sessions(sessions_path)

    reference = {}

    for eta in ETAS:
        values = sorted(
            battery if eta == .90 else eta * ac
            for ac, battery in sessions
        )

        reference[eta] = {
            tag: percentile(values, q)
            for tag, q in QUANTILES
        }

        need(
            all(
                0 < x <= 12.5 * eta + 1e-8
                for x in reference[eta].values()
            ),
            'REFERENCE_EXCEEDS_NOMINAL_CAP'
        )

    for tag in ('p10', 'p50', 'p90'):
        need(
            abs(
                reference[.90][tag] -
                l['measured_reference_eta090_p10_p50_p90_kwh'][tag]
            ) < 1e-7,
            'ETA90_REFERENCE_CHANGED: ' + tag
        )

    stats = {
        (eta, tag): fresh()
        for eta in ETAS
        for tag, _ in QUANTILES
    }

    shifts = {
        delta: fresh()
        for delta in MARGINS
    }

    total = Counter()
    incident_ids = set()
    mask_counts = Counter()
    primary_cases = set()

    with gzip.open(
        events_path,
        'rt',
        encoding='utf-8',
        newline=''
    ) as f:

        reader = csv.DictReader(f)
        need(
            reader.fieldnames
            and {
                'road_mask_id',
                'site_mask_id',
                'incident_number',
                'temporal_split',
                'profile',
                'initial_soc_fraction',
                'scene_dwell_min',
                'direct_nocharge_reserve_safe',
                'capacity_eligible_dc_return',
                'charge_required_kwh',
                'nominal_false_safe_p50',
                'charge_essential_nominal_feasible',
                'nominal_direct_or_15min_feasible',
                'measured_direct_or_p50_feasible'
            } <= set(reader.fieldnames),
            'EVENT_SCHEMA_CHANGED'
        )

        for row in reader:
            need(
                None not in row
                and None not in row.values()
                and row['temporal_split'] == 'holdout',
                'BAD_HOLDOUT_EVENT_ROW'
            )

            total['cells'] += 1

            incident = row['incident_number']
            road = row['road_mask_id']
            site = row['site_mask_id']
            profile = row['profile']
            soc = row['initial_soc_fraction']
            dwell = int(row['scene_dwell_min'])

            incident_ids.add(incident)
            mask_counts[(road, site)] += 1

            direct = int(
                row['direct_nocharge_reserve_safe']
            )
            capacity = int(
                row['capacity_eligible_dc_return']
            )
            nominal_flag = int(
                row['nominal_direct_or_15min_feasible']
            )
            measured_flag = int(
                row['measured_direct_or_p50_feasible']
            )
            false_flag = int(
                row['nominal_false_safe_p50']
            )
            essential_flag = int(
                row['charge_essential_nominal_feasible']
            )

            need(
                all(
                    x in (0, 1)
                    for x in (
                        direct, capacity, nominal_flag,
                        measured_flag, false_flag,
                        essential_flag
                    )
                ),
                'NONBINARY_EVENT_FIELD'
            )

            required = None

            if capacity:
                required = float(
                    row['charge_required_kwh']
                )
                need(
                    math.isfinite(required)
                    and required >= 0,
                    'INVALID_REQUIRED_ENERGY'
                )

            nominal_ok = bool(
                direct or (
                    capacity
                    and required <= 11.25 + EPS
                )
            )

            measured_ok = bool(
                direct or (
                    capacity
                    and required <=
                    reference[.90]['p50'] + EPS
                )
            )

            false_safe = nominal_ok and not measured_ok

            essential = bool(
                capacity
                and not direct
                and required > 1e-8
                and required <= 11.25 + EPS
            )

            need(
                int(nominal_ok) == nominal_flag
                and int(measured_ok) == measured_flag
                and int(false_safe) == false_flag
                and int(essential) == essential_flag,
                'ROW_LEVEL_19L_REPLAY_MISMATCH'
            )

            total['nominal'] += nominal_flag
            total['measured_p50'] += measured_flag
            total['p50_false_safe'] += false_flag
            total['charge_essential'] += essential_flag

            if false_safe:
                primary_cases.add((
                    incident, road, site,
                    profile, soc, dwell
                ))

            # No direct-safe alternative and positive
            # charge requirement: candidate for flip.
            if not (
                capacity
                and not direct
                and required > 1e-8
            ):
                continue

            for eta in ETAS:
                nominal_energy = 12.5 * eta

                if required > nominal_energy + EPS:
                    continue

                for tag, _ in QUANTILES:
                    s = stats[(eta, tag)]
                    s['denominator'] += 1

                    if (
                        required >
                        reference[eta][tag] + EPS
                    ):
                        add_failure(
                            s, incident, road, site,
                            profile, soc, dwell
                        )

            if required <= 11.25 + EPS:
                for delta, s in shifts.items():
                    s['denominator'] += 1

                    adjusted = min(
                        11.25,
                        max(
                            0.0,
                            reference[.90]['p50'] + delta
                        )
                    )

                    if required > adjusted + EPS:
                        add_failure(
                            s, incident, road, site,
                            profile, soc, dwell
                        )

    need(
        total['cells'] == 1462272
        and len(incident_ids) == 512,
        'HOLDOUT_POPULATION_CHANGED'
    )

    need(
        len(mask_counts) == 119
        and set(mask_counts.values()) == {12288},
        'ROAD_SITE_MASK_GRID_CHANGED'
    )

    need(
        total['nominal'] == 838779
        and total['measured_p50'] == 838777
        and total['p50_false_safe'] == 2
        and total['charge_essential'] == 3212,
        'STAGE19L_TOTALS_CHANGED'
    )

    need(
        len(primary_cases) == 2
        and len({x[0] for x in primary_cases}) == 1,
        'P50_CASE_CONCENTRATION_CHANGED'
    )

    need(
        [
            stats[(.90, tag)]['false_safe']
            for tag in ('p10', 'p50', 'p90')
        ] == [109, 2, 1],
        'STAGE19M_P10_P50_P90_CHANGED'
    )

    need(
        all(
            stats[(.90, tag)]['denominator'] == 3212
            for tag in ('p10', 'p50', 'p90')
        ),
        'PRIMARY_DENOMINATOR_CHANGED'
    )

    need(
        shifts[0.]['false_safe'] == 2
        and shifts[0.]['denominator'] == 3212,
        'ZERO_MARGIN_REPLAY_FAILED'
    )

    rows = []

    for eta in ETAS:
        for tag, _ in QUANTILES:
            s = stats[(eta, tag)]

            rows.append({
                'experiment': 'eta_quantile',
                'assumed_eta': f'{eta:.2f}',
                'reference_quantile': tag,
                'p50_energy_shift_kwh': '',
                'nominal_battery_kwh':
                    f'{12.5 * eta:.9f}',
                'measured_reference_battery_kwh':
                    f'{reference[eta][tag]:.9f}',
                'charge_essential_nominal_cells':
                    s['denominator'],
                'false_safe_cells':
                    s['false_safe'],
                'fraction_of_charge_essential_cells':
                    f"{s['false_safe']/s['denominator']:.9f}"
                    if s['denominator'] else '',
                'distinct_incident_ids':
                    len(s['incidents']),
                'distinct_road_site_masks':
                    len(s['masks']),
                'profile_M_cells':
                    s['profiles']['scenario_M'],
                'profile_H_cells':
                    s['profiles']['scenario_H'],
                'observed_fleet_failure_probability':
                    'NOT_ESTIMATED'
            })

    for delta in MARGINS:
        s = shifts[delta]
        adjusted = min(
            11.25,
            max(0.0, reference[.90]['p50'] + delta)
        )

        rows.append({
            'experiment':
                'deterministic_p50_energy_shift',
            'assumed_eta': '0.90',
            'reference_quantile': 'p50',
            'p50_energy_shift_kwh':
                f'{delta:+.3f}',
            'nominal_battery_kwh':
                '11.250000000',
            'measured_reference_battery_kwh':
                f'{adjusted:.9f}',
            'charge_essential_nominal_cells':
                s['denominator'],
            'false_safe_cells':
                s['false_safe'],
            'fraction_of_charge_essential_cells':
                f"{s['false_safe']/s['denominator']:.9f}"
                if s['denominator'] else '',
            'distinct_incident_ids':
                len(s['incidents']),
            'distinct_road_site_masks':
                len(s['masks']),
            'profile_M_cells':
                s['profiles']['scenario_M'],
            'profile_H_cells':
                s['profiles']['scenario_H'],
            'observed_fleet_failure_probability':
                'NOT_ESTIMATED'
        })

    buffer = io.StringIO(newline='')
    writer = csv.DictWriter(
        buffer,
        fieldnames=list(rows[0]),
        lineterminator='\n'
    )
    writer.writeheader()
    writer.writerows(rows)

    csv_status = save_once(
        CSVOUT,
        buffer.getvalue().encode('utf-8')
    )

    sensitivity = {
        f'eta_{eta:.2f}_{tag}':
            serial(stats[(eta, tag)])
        for eta in ETAS
        for tag, _ in QUANTILES
    }

    margin_sensitivity = {
        f'{delta:+.3f}':
            serial(shifts[delta])
        for delta in MARGINS
    }

    audit = {
        'stage': '0.19N',
        'status':
            'SEATTLE_FALSE_SAFE_ETA_ENERGY_MARGIN_AND_INCIDENT_CLUSTER_ROBUSTNESS_AUDITED',
        'source19l_sha256': sha(L),
        'source19m_sha256': sha(M),
        'source_event_gzip_sha256':
            sha(events_path),
        'reference_sessions_sha256':
            sha(sessions_path),
        'distinct_holdout_incident_ids':
            len(incident_ids),
        'holdout_repeated_scenario_event_cells':
            total['cells'],
        'road_site_masks': len(mask_counts),
        'eta_grid': list(ETAS),
        'eta90_reference_battery_quantiles_kwh':
            reference[.90],
        'eta_quantile_sensitivity':
            sensitivity,
        'deterministic_p50_margin_sensitivity':
            margin_sensitivity,
        'primary_p50_distinct_case_count':
            len(primary_cases),
        'primary_p50_case_keys': [
            {
                'incident_number': x[0],
                'road_mask_id': x[1],
                'site_mask_id': x[2],
                'profile': x[3],
                'soc': x[4],
                'dwell_min': x[5]
            }
            for x in sorted(primary_cases)
        ],
        'sensitivity_csv':
            str(CSVOUT.relative_to(R)),
        'sensitivity_csv_sha256':
            sha(CSVOUT),
        'fixed_event_routes_and_assignment':
            True,
        'repeated_masks_are_independent_missions':
            False,
        'deterministic_shifts_are_estimated_measurement_error':
            False,
        'observed_seattle_emergency_ev_outcomes':
            False,
        'new_routing_or_optimization':
            False,
        'source_data_modified':
            False,
        'previous_results_modified':
            False,
        'manuscript_modified':
            False
    }

    audit_status = save_once(
        OUT,
        (
            json.dumps(
                audit,
                sort_keys=True,
                indent=2,
                ensure_ascii=False
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        'ORIGINAL_19L_AND_19M_REPLAY: VERIFIED',
        flush=True
    )

    print(
        'TOTAL_HOLDOUT_REPEATED_CELLS:',
        total['cells'],
        flush=True
    )

    for eta in ETAS:
        for tag, _ in QUANTILES:
            s = stats[(eta, tag)]

            print(
                'ETA_QUANTILE_FALSE_SAFE:',
                f'eta={eta:.2f}',
                tag,
                'FALSE_SAFE:', s['false_safe'],
                'OF_CHARGE_ESSENTIAL:', s['denominator'],
                'DISTINCT_INCIDENTS:',
                len(s['incidents']),
                'DISTINCT_MASKS:',
                len(s['masks']),
                flush=True
            )

    for delta in MARGINS:
        s = shifts[delta]

        print(
            'P50_ENERGY_SHIFT:',
            f'{delta:+.3f}',
            'FALSE_SAFE:', s['false_safe'],
            'DISTINCT_INCIDENTS:',
            len(s['incidents']),
            flush=True
        )

    print(
        'ETA090_P10_TOP_STRATA:',
        json.dumps(
            sensitivity['eta_0.90_p10']['top_strata'],
            ensure_ascii=False
        ),
        flush=True
    )

    print(
        'ETA090_P10_TOP_MASKS:',
        json.dumps(
            sensitivity['eta_0.90_p10']['top_masks'],
            ensure_ascii=False
        ),
        flush=True
    )

    print(
        'PRIMARY_P50_CASES:',
        json.dumps(
            audit['primary_p50_case_keys'],
            ensure_ascii=False
        ),
        flush=True
    )

    print(
        '========== FINAL STAGE 0.19N ==========',
        flush=True
    )

    print('STATUS:', audit['status'])
    print(
        'SENSITIVITY_CSV:', csv_status,
        'SHA256:', sha(CSVOUT)
    )
    print(
        'AUDIT:', audit_status,
        'SHA256:', sha(OUT)
    )

    print(
        'OBSERVED_MISSION_FAILURE_PROBABILITY: NOT_ESTIMATED'
    )
    print('SOURCE_DATA_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========')


if __name__ == '__main__':
    main()
