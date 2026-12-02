#!/usr/bin/env python3
"""FromNCharge 0.18AJ: independent post-audit of 0.18AI."""
import csv
import hashlib
import io
import json
import math
import os
import statistics
from collections import defaultdict
from pathlib import Path

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'

AB = T / 'stage18ab_four_city_comparability_audit.json'
AH = T / 'stage18ah_efficiency_engine_preflight.json'
AI = T / 'stage18ai_seattle_eta_sensitivity_audit.json'

CELLS = T / 'stage18aj_eta_robustness_holdout_cells.csv'
STRATA = T / 'stage18aj_eta_robustness_strata.csv'
AUD = T / 'stage18aj_eta_robustness_independent_audit.json'

ETAS = (80, 90, 95)

KEY = (
    'road_mask_id',
    'site_mask_id',
    'profile',
    'initial_soc_fraction',
    'scene_dwell_min',
    'temporal_split'
)

METRICS = (
    'one_15min_session_p10_completion',
    'one_15min_session_p50_completion',
    'one_15min_session_p90_completion',
    'direct_or_one_15min_p50_completion',
    'mean_completion_count_across_447_session_medians'
)

COUNT_METRICS = METRICS[:4]

STATIC = (
    'events',
    'dc_topology_opportunities',
    'reserve_safe_dc_arrivals',
    'return_leg_reachable_with_capacity',
    'dc_stops_requiring_charge',
    'dc_stops_not_requiring_charge',
    'direct_nocharge_reserve_safe',
    'needed_battery_kwh_median_given_charge_required',
    'accepted_measured_epfl_sessions',
    'charger_live_compatibility_observed',
    'real_emergency_ev_mission_observed'
)


def require(ok, why):
    if not ok:
        raise RuntimeError(why)


def sha(path):
    h = hashlib.sha256()

    with path.open('rb') as f:
        for piece in iter(
            lambda: f.read(1 << 20), b''
        ):
            h.update(piece)

    return h.hexdigest()


def once(path, payload):
    if path.exists():
        require(
            path.read_bytes() == payload,
            'REFUSING_OVERWRITE: ' + str(path)
        )
        return 'IDENTICAL_REUSED'

    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(payload)
    os.replace(tmp, path)
    return 'CREATED'


def csv_bytes(records):
    require(records, 'NO_RECORDS')

    f = io.StringIO(newline='')
    wr = csv.DictWriter(
        f,
        fieldnames=list(records[0]),
        lineterminator='\n'
    )
    wr.writeheader()
    wr.writerows(records)

    return f.getvalue().encode('utf-8')


def source(path, digest, expected, required):
    require(
        path.is_file()
        and path.is_relative_to(R)
        and sha(path) == digest,
        'INPUT_SHA_OR_PATH: ' + str(path)
    )

    with path.open(
        encoding='utf-8-sig',
        newline=''
    ) as f:
        reader = csv.DictReader(f)
        headers = reader.fieldnames or []

        require(
            headers
            and len(set(headers)) == len(headers)
            and set(required) <= set(headers),
            'INPUT_SCHEMA: ' + str(path)
        )
        rows = list(reader)

    require(
        len(rows) == expected
        and all(
            None not in row
            and None not in row.values()
            for row in rows
        ),
        'INPUT_ROW_ERROR: ' + str(path)
    )

    return rows


def metric(row, name):
    v = float(row[name])

    require(
        math.isfinite(v),
        'NONFINITE: ' + name
    )

    if name in COUNT_METRICS:
        require(
            v.is_integer(),
            'COUNT_NOT_INTEGER: ' + name
        )

    return v


def keyed(rows):
    index = {}

    for row in rows:
        key = tuple(row[k] for k in KEY)

        require(
            key not in index and None not in key,
            'DUPLICATE_KEY'
        )

        index[key] = row

    return index


def main():
    require(
        __debug__,
        'PYTHON_OPTIMIZED_NOT_ALLOWED'
    )

    print(
        '========== FROMNCHARGE STAGE 0.18AJ ==========',
        flush=True
    )

    ab = json.loads(AB.read_text(encoding='utf-8'))
    ah = json.loads(AH.read_text(encoding='utf-8'))
    ai = json.loads(AI.read_text(encoding='utf-8'))

    require(
        ab['status'] ==
        'FOUR_CITY_SOURCE_VERIFIED_NONPOOLABLE_OUTCOME_MATRIX_AUDITED',
        '18AB_STATUS'
    )

    require(
        ah['status'] ==
        'SEATTLE_STAGE18R_EFFICIENCY_ENGINE_AND_UPSTREAM_SOURCE_INVENTORIED',
        '18AH_STATUS'
    )

    require(
        ai['status'] ==
        'SEATTLE_ETA80_90_95_EXACT_REFERENCE_REPLAY_AND_2856_HOLDOUT_CONTRASTS_AUDITED',
        '18AI_STATUS'
    )

    require(
        ai['source_18ab_audit_sha256'] == sha(AB)
        and ai['source_18ah_audit_sha256'] == sha(AH),
        'AUDIT_LINEAGE'
    )

    all_grids = {}
    sessions = {}
    geometries = {}

    for eta in ETAS:
        fingerprints = (
            ai['per_efficiency_engine_replays']
              [str(eta)]['files_sha256']
        )

        tag = f'eta{eta:03d}'

        summary_path = (
            T /
            f'stage18ai_{tag}_seattle_measured_window_completion_summary.csv'
        )

        session_path = (
            T /
            f'stage18ai_{tag}_epfl_session_median_15min_energy.csv'
        )

        geometry_path = (
            T /
            f'stage18ai_{tag}_seattle_dc_to_station_directed_returns.csv'
        )

        engine_audit_path = (
            T /
            f'stage18ai_{tag}_engine_audit.json'
        )

        for p, name in (
            (summary_path, 'SUMMARY'),
            (session_path, 'SESS'),
            (geometry_path, 'GEO'),
            (engine_audit_path, 'AUDIT')
        ):
            require(
                p.is_file()
                and sha(p) == fingerprints[name],
                f'ETA_{eta}_{name}_HASH'
            )

        rows = source(
            summary_path,
            fingerprints['SUMMARY'],
            8568,
            KEY + METRICS + STATIC
            + ('eta_battery_from_meter_ac_assumed',)
        )

        all_grids[eta] = keyed(rows)

        sessions[eta] = source(
            session_path,
            fingerprints['SESS'],
            447,
            (
                'official_session_id',
                'session_median_ac_input_kwh',
                f'session_median_modelled_battery_kwh_eta{eta}'
            )
        )

        geometries[eta] = fingerprints['GEO']

        require(
            all(
                abs(
                    float(
                        row['eta_battery_from_meter_ac_assumed']
                    ) - eta / 100
                ) < 1e-12
                for row in rows
            ),
            f'ETA_{eta}_MARKER'
        )

        print(
            'ETA_REPLAY_SOURCE_SHA256_VERIFIED:',
            eta,
            'ROWS:', len(rows),
            'SESSIONS:', len(sessions[eta]),
            flush=True
        )

    require(
        len(set(geometries.values())) == 1,
        'GEOMETRY_CHANGED_ACROSS_ETA'
    )

    oldmeta = (
        ab['verified_csvs']['seattle_energy_splits']
    )

    require(
        ai['historical_summary_sha256']
        == oldmeta['sha256']
        == ai['per_efficiency_engine_replays']
             ['90']['files_sha256']['SUMMARY'],
        'ETA90_REFERENCE_NOT_EXACT'
    )

    base_ids = [
        r['official_session_id']
        for r in sessions[90]
    ]

    require(
        len(set(base_ids)) == 447,
        'SESSION_DUPLICATES'
    )

    baseline_ac = {
        r['official_session_id']:
        float(r['session_median_ac_input_kwh'])
        for r in sessions[90]
    }

    for eta in ETAS:
        these = {
            r['official_session_id']: r
            for r in sessions[eta]
        }

        require(
            set(these) == set(baseline_ac),
            'SESSION_ID_MISMATCH'
        )

        for sid, row in these.items():
            ac = float(
                row['session_median_ac_input_kwh']
            )

            battery = float(
                row[
                    f'session_median_modelled_battery_kwh_eta{eta}'
                ]
            )

            require(
                abs(ac - baseline_ac[sid]) <= 1e-6
                and abs(
                    battery - ac * eta / 100
                ) <= 2e-5,
                'SESSION_AC_ENERGY_SCALING_MISMATCH'
            )

    print(
        'ALL_447_SESSION_AC_INPUTS_IDENTICAL_AND_BATTERY_CONVERSION_VERIFIED',
        flush=True
    )

    require(
        set(all_grids[80])
        == set(all_grids[90])
        == set(all_grids[95])
        and len(all_grids[90]) == 8568,
        'GRID_NOT_ALIGNED'
    )

    changed = defaultdict(
        lambda: {
            '80to90': 0,
            '90to95': 0,
            '80to95': 0,
            'max80to90': 0.,
            'max90to95': 0.
        }
    )

    grouped = defaultdict(list)
    detail = []

    for key in sorted(all_grids[90]):
        a, b, c = (
            all_grids[eta][key]
            for eta in ETAS
        )

        for name in STATIC:
            require(
                a[name] == b[name] == c[name],
                'NONENERGY_FIELD_CHANGED: '
                + name + ' ' + repr(key)
            )

        events = int(b['events'])
        split = key[-1]

        require(
            events == (
                1024 if split == 'all' else 512
            ),
            'BAD_SPLIT_DENOMINATOR'
        )

        for name in METRICS:
            x, y, z = (
                metric(row, name)
                for row in (a, b, c)
            )

            require(
                -1e-6 <= x <= events + 1e-6
                and x <= y + 2e-6
                and y <= z + 2e-6
                and z <= events + 1e-6,
                'ENERGY_RESPONSE_NOT_MONOTONE: '
                + name + ' ' + repr(key)
            )

        if split != 'holdout':
            continue

        record = {
            'road_mask_id': key[0],
            'site_mask_id': key[1],
            'profile': key[2],
            'initial_soc_fraction': key[3],
            'scene_dwell_min': key[4],
            'holdout_events': events
        }

        for name in METRICS:
            x, y, z = (
                metric(row, name)
                for row in (a, b, c)
            )

            d1 = y - x
            d2 = z - y

            record[name + '_eta80'] = f'{x:.6f}'
            record[name + '_eta90'] = f'{y:.6f}'
            record[name + '_eta95'] = f'{z:.6f}'
            record[name + '_gain80to90'] = f'{d1:.6f}'
            record[name + '_gain90to95'] = f'{d2:.6f}'

            tally = changed[name]

            if d1 > 2e-6:
                tally['80to90'] += 1

            if d2 > 2e-6:
                tally['90to95'] += 1

            if z - x > 2e-6:
                tally['80to95'] += 1

            tally['max80to90'] = max(
                tally['max80to90'], d1
            )

            tally['max90to95'] = max(
                tally['max90to95'], d2
            )

            grouped[
                (key[2], key[3], key[4], name)
            ].append((d1, d2))

        detail.append(record)

    require(
        len(detail) == 2856,
        'HOLDOUT_COUNT'
    )

    p50 = changed[
        'direct_or_one_15min_p50_completion'
    ]

    require(
        p50['80to90'] == 13
        and p50['90to95'] == 1,
        'STAGE18AI_P50_COUNTS_NOT_REPRODUCED'
    )

    print(
        'P50_DIRECT_OR_CHARGE_CHANGED_CELLS:',
        '80_TO_90:', 13,
        '90_TO_95:', 1,
        flush=True
    )

    for name in METRICS:
        print(
            'METRIC_CHANGED_CELLS:',
            name,
            json.dumps(
                changed[name],
                sort_keys=True
            ),
            flush=True
        )

    strata = []

    for (
        profile, soc, dwell, name
    ), pairs in sorted(grouped.items()):
        require(
            len(pairs) == 119,
            'STRATUM_NOT_119_MASKS'
        )

        d1 = [x for x, _ in pairs]
        d2 = [y for _, y in pairs]

        strata.append({
            'profile': profile,
            'soc': soc,
            'scene_dwell_min': dwell,
            'metric': name,
            'repeated_masks': 119,
            'eta80to90_changed_cells':
                sum(x > 2e-6 for x in d1),
            'eta90to95_changed_cells':
                sum(x > 2e-6 for x in d2),
            'eta80to90_median_delta':
                f'{statistics.median(d1):.6f}',
            'eta90to95_median_delta':
                f'{statistics.median(d2):.6f}',
            'eta80to90_max_delta':
                f'{max(d1):.6f}',
            'eta90to95_max_delta':
                f'{max(d2):.6f}',
            'statistically_independent_masks': 'NO'
        })

    require(
        len(strata) == 120,
        'EXPECTED_24_X_5_STRATA'
    )

    detail_status = once(
        CELLS,
        csv_bytes(detail)
    )

    strata_status = once(
        STRATA,
        csv_bytes(strata)
    )

    audit = {
        'stage': '0.18AJ',
        'status':
            'SEATTLE_ETA_REPLAY_447_SESSION_PHYSICS_AND_2856_HOLDOUT_MULTI_METRIC_ROBUSTNESS_AUDITED',
        'source_18ab_sha256': sha(AB),
        'source_18ah_sha256': sha(AH),
        'source_18ai_sha256': sha(AI),
        'verified_replay_etas': list(ETAS),
        'holdout_cells': len(detail),
        'strata': len(strata),
        'metric_cell_change_counts': dict(changed),
        'cell_csv': str(
            CELLS.relative_to(R)
        ),
        'cell_sha256': sha(CELLS),
        'strata_csv': str(
            STRATA.relative_to(R)
        ),
        'strata_sha256': sha(STRATA),
        'limits': {
            'no_new_simulations': True,
            'independent_event_level_outcomes_available': False,
            'masks_independent_observations': False,
            'observed_ev_service': False,
            'source_files_modified': False,
            'previous_results_modified': False,
            'manuscript_modified': False
        }
    }

    audit_status = once(
        AUD,
        (
            json.dumps(
                audit,
                ensure_ascii=False,
                sort_keys=True,
                indent=2
            ) + '\n'
        ).encode()
    )

    print(
        '========== FINAL 0.18AJ ==========',
        flush=True
    )

    print('STATUS:', audit['status'])

    print(
        'SOURCE_AND_SCENARIO_ROWS_VERIFIED:',
        '3 ETAS X 8568 ROWS'
    )

    print(
        'SESSION_ENERGY_CONVERSION_VERIFIED:',
        '447 PER ETA'
    )

    print(
        'HOLDOUT_CELLS:', len(detail),
        'STRATA:', len(strata)
    )

    print(
        'CELL_CSV:', detail_status,
        'SHA256:', sha(CELLS)
    )

    print(
        'STRATA_CSV:', strata_status,
        'SHA256:', sha(STRATA)
    )

    print(
        'AUDIT:', audit_status,
        'SHA256:', sha(AUD)
    )

    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========', flush=True)


if __name__ == '__main__':
    main()
