#!/usr/bin/env python3
"""FromNCharge 0.18S: independent 0.18R replay and charge-essential gains.

Counterfactual Seattle pilot; eta90 model from 447 EPFL session medians.
Read-only sources, immutable outputs, no observed emergency EV charging.
"""
import csv
import hashlib
import io
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

H = T / 'stage18h_seattle_energy_envelope_audit.json'
M = T / 'stage18m_seattle_joint_topology_audit.json'
N = T / 'stage18n_seattle_joint_energy_independent_audit.json'
O = T / 'stage18o_seattle_joint_mechanism_milestone_audit.json'
Q = T / 'stage18q_epfl_measured_15min_coverage_audit.json'
R18 = T / 'stage18r_seattle_measured_window_completion_audit.json'

OUT = T / 'stage18s_seattle_charge_essential_focus_summary.csv'
AUDIT = T / 'stage18s_seattle_measured_completion_independent_audit.json'

STATUS = {
    H: 'SEATTLE_24_SCENARIO_TRANSFERRED_ENERGY_ENVELOPE_PILOT_AUDITED',
    M: 'SEATTLE_119_JOINT_ROAD_DC_TOPOLOGY_OPPORTUNITY_AUDITED',
    N: 'SEATTLE_119_JOINT_CELL_ARRIVAL_RESERVE_EFFECTS_INDEPENDENTLY_AUDITED',
    O: 'SEATTLE_PAIRED_DC_SOURCE_SHIFT_AND_TURKISH_RESULTS_DRAFT_AUDITED',
    Q: 'EPFL_VERIFIED_SESSION_15MIN_MEASURED_AC_WINDOW_COVERAGE_AUDITED',
    R18: 'SEATTLE_EPFL_SESSION_WEIGHTED_15MIN_STOP_AND_DIRECTED_RETURN_AUDITED',
}


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def doc(path):
    if not path.is_file():
        raise RuntimeError('Missing audit: ' + str(path))
    x = json.loads(path.read_text(encoding='utf-8'))
    if x.get('status') != STATUS[path]:
        raise RuntimeError('Audit status mismatch: ' + str(path))
    return x


def checked(relative, digest):
    p = ROOT / relative
    if not p.is_file() or sha(p) != digest:
        raise RuntimeError('Source SHA256 mismatch: ' + str(p))
    return p


def rows(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        yield from csv.DictReader(f)


def immutable(path, data):
    if path.exists():
        if path.read_bytes() != data:
            raise RuntimeError('Refusing overwrite: ' + str(path))
        return 'IDENTICAL_REUSED'
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(data)
    tmp.replace(path)
    return 'CREATED'


def csv_data(entries):
    if not entries:
        raise RuntimeError('Empty output')
    buffer = io.StringIO(newline='')
    writer = csv.DictWriter(
        buffer,
        fieldnames=list(entries[0]),
        lineterminator='\n'
    )
    writer.writeheader()
    writer.writerows(entries)
    return buffer.getvalue().encode('utf-8')


def json_data(d):
    return (
        json.dumps(
            d, sort_keys=True, indent=2, ensure_ascii=False
        ) + '\n'
    ).encode('utf-8')


def value(s):
    return float(s) if s else math.inf


def compare_float(label, found, expected, tol=2e-5):
    if not np.isfinite(found) or abs(found - expected) > tol:
        raise RuntimeError(
            f'{label}: calculated={found}, source={expected}'
        )


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18S ==========',
        flush=True
    )

    h, m, n, o, q, r = [
        doc(p) for p in (H, M, N, O, Q, R18)
    ]

    lineage = [
        (r['upstream_audit_sha256']['h'], sha(H)),
        (r['upstream_audit_sha256']['m'], sha(M)),
        (r['upstream_audit_sha256']['n'], sha(N)),
        (r['upstream_audit_sha256']['o'], sha(O)),
        (r['source_18q_sha256'], sha(Q)),
        (n['upstream_18m_audit_sha256'], sha(M)),
        (o['upstream_audit_sha256']['n'], sha(N)),
    ]

    if any(a != b for a, b in lineage):
        raise RuntimeError('0.18H-R lineage mismatch')

    if (
        int(r['qualified_epfl_sessions']) != 447
        or int(r['observed_15min_windows']) != 751
        or int(r['geometry_return_rows']) != 33957
        or int(r['joint_scenario_split_rows']) != 8568
        or int(
            r['independent_18m_arrival_and_18l_direct_replays']
        ) != 8568
    ):
        raise RuntimeError('Source dimensions changed')

    sessions = list(rows(checked(
        r['epfl_session_csv'],
        r['epfl_session_sha256']
    )))

    if (
        len(sessions) != 447
        or len({
            (v['connector'], v['observed_session_id'])
            for v in sessions
        }) != 447
    ):
        raise RuntimeError('EPFL session count/identity changed')

    measured = np.sort(np.array([
        float(v['session_median_modelled_battery_kwh_eta90'])
        for v in sessions
    ]))

    if (
        not np.all(np.isfinite(measured))
        or np.any(measured <= 0)
    ):
        raise RuntimeError('Invalid session energy')

    percentiles = dict(zip(
        ('p10', 'p50', 'p90'),
        np.quantile(measured, (.1, .5, .9))
    ))

    for name, energy in percentiles.items():
        compare_float(
            'EPFL ' + name,
            energy,
            float(
                r['session_median_modelled_battery_kwh_eta90'][name]
            ),
            1e-9
        )

    print(
        'EPFL_447_SESSION_MEDIANS_AND_ENERGY_QUANTILES: VERIFIED',
        flush=True
    )

    geometry = {}

    for v in rows(checked(
        r['directed_return_csv'],
        r['directed_return_sha256']
    )):
        key = (
            v['road_mask_id'],
            v['station_proxy_number'],
            v['dc_source_id']
        )

        if key in geometry:
            raise RuntimeError('Duplicate return route')

        distance = value(v['dc_to_station_directed_m'])

        if (
            math.isfinite(distance)
            != (v['dc_to_station_reachable'] == 'YES')
        ):
            raise RuntimeError('Return reachability mismatch')

        geometry[key] = distance

    if len(geometry) != 33957:
        raise RuntimeError('Incomplete return matrix')

    summary = {}

    for v in rows(checked(
        r['summary_csv'],
        r['summary_sha256']
    )):
        key = (
            v['road_mask_id'],
            v['site_mask_id'],
            v['profile'],
            round(float(v['initial_soc_fraction']), 6),
            int(v['scene_dwell_min']),
            v['temporal_split']
        )

        if key in summary:
            raise RuntimeError('Duplicate energy summary')

        summary[key] = v

    if len(summary) != 8568:
        raise RuntimeError('Incomplete energy summary')

    cells = defaultdict(dict)
    count = 0

    for v in rows(checked(
        m['event_csv'],
        m['event_sha256']
    )):
        count += 1
        key = (
            v['road_mask_id'],
            v['site_mask_id']
        )

        incident = v['incident_number']

        if incident in cells[key]:
            raise RuntimeError('Duplicate incident')

        cells[key][incident] = v

    if (
        count != 121856
        or len(cells) != 119
        or any(len(x) != 1024 for x in cells.values())
    ):
        raise RuntimeError('Joint event matrix changed')

    print(
        'JOINT_EVENT_AND_DIRECTED_RETURN_SOURCE_SHA256: VERIFIED',
        flush=True
    )

    focus = {
        ('scenario_M', .20, 90),
        ('scenario_H', .25, 90)
    }

    grid = [
        (profile, float(soc), int(dwell))
        for profile in sorted(h['profiles'])
        for dwell in sorted(h['dwell_minutes_grid'])
        for soc in sorted(h['soc_grid'])
    ]

    if len(grid) != 24:
        raise RuntimeError('Energy grid changed')

    focus_rows = []
    replayed = 0
    near_threshold = 0
    nocharge_false_gains = 0

    for (road_id, site_id), event_map in sorted(cells.items()):
        events = list(event_map.values())

        split = np.asarray([
            v['temporal_split'] for v in events
        ])

        if Counter(split) != {
            'train': 512,
            'holdout': 512
        }:
            raise RuntimeError('Train/holdout counts changed')

        opportunity = np.asarray([
            v['postincident_dc_opportunity'] == 'YES'
            for v in events
        ])

        forward = np.asarray([
            value(v['station_incident_dc_precharge_path_m'])
            for v in events
        ])

        direct = np.asarray([
            value(v['direct_nocharge_roundtrip_m'])
            for v in events
        ])

        back = np.full(1024, np.inf)

        for i, event in enumerate(events):
            if opportunity[i]:
                key = (
                    road_id,
                    event['adapted_station_proxy'],
                    event['nearest_eligible_dc_source_id']
                )

                if key not in geometry:
                    raise RuntimeError(
                        'Missing directed return: ' + repr(key)
                    )

                back[i] = geometry[key]

                if not (
                    np.isfinite(forward[i])
                    and np.isfinite(back[i])
                ):
                    raise RuntimeError('Unreachable return')

            elif np.isfinite(forward[i]):
                raise RuntimeError('DC distance without opportunity')

        # A detour through DC cannot be shorter than
        # the shortest available direct same-station trip.
        if np.any(
            opportunity
            & (forward + back + .003 < direct)
        ):
            raise RuntimeError(
                'Shortest-route triangle inequality failed'
            )

        for profile, soc, dwell in grid:
            cfg = h['profiles'][profile]

            capacity = float(cfg['battery_kwh'])
            reserve = (
                capacity
                * float(cfg['reserve_soc_fraction'])
            )
            traction = float(cfg['traction_kwh_per_km'])
            auxiliary = (
                float(cfg['scene_aux_kw'])
                * dwell / 60.0
            )
            initial = capacity * soc

            arrival = (
                initial
                - traction * forward / 1000.0
                - auxiliary
            )

            arrival_safe = (
                opportunity
                & (arrival >= reserve - 1e-10)
            )

            direct_safe = (
                np.isfinite(direct)
                & (
                    traction * direct / 1000.0
                    + auxiliary
                    <= initial - reserve + 1e-10
                )
            )

            return_energy = traction * back / 1000.0

            required = np.maximum(
                0.0,
                reserve + return_energy - arrival
            )

            headroom = capacity - arrival

            capacity_ok = (
                arrival_safe
                & np.isfinite(back)
                & (
                    required <= headroom + 1e-10
                )
            )

            needs_charge = (
                capacity_ok
                & (required > 1e-8)
            )

            nocharge_via_dc = (
                capacity_ok
                & ~needs_charge
            )

            completed = {
                label: (
                    capacity_ok
                    & (required <= energy + 1e-9)
                )
                for label, energy in percentiles.items()
            }

            if (
                np.any(
                    completed['p10']
                    & ~completed['p50']
                )
                or np.any(
                    completed['p50']
                    & ~completed['p90']
                )
            ):
                raise RuntimeError('Energy percentile ordering failed')

            false_gain = int(np.count_nonzero(
                nocharge_via_dc & ~direct_safe
            ))

            nocharge_false_gains += false_gain

            if false_gain:
                raise RuntimeError(
                    'A no-charge detour is incorrectly a rescue'
                )

            session_counts = np.zeros(
                1024, dtype=np.int32
            )

            for i in np.flatnonzero(capacity_ok):
                session_counts[i] = (
                    len(measured)
                    - int(np.searchsorted(
                        measured,
                        required[i] - 1e-9,
                        side='left'
                    ))
                )

            for partition in ('all', 'train', 'holdout'):
                select = (
                    np.ones(1024, dtype=bool)
                    if partition == 'all'
                    else split == partition
                )

                key = (
                    road_id,
                    site_id,
                    profile,
                    round(soc, 6),
                    dwell,
                    partition
                )

                if key not in summary:
                    raise RuntimeError(
                        'Missing scenario: ' + repr(key)
                    )

                ref = summary[key]

                calculated = {
                    'events':
                        int(select.sum()),
                    'dc_topology_opportunities':
                        int(np.count_nonzero(
                            opportunity & select
                        )),
                    'reserve_safe_dc_arrivals':
                        int(np.count_nonzero(
                            arrival_safe & select
                        )),
                    'return_leg_reachable_with_capacity':
                        int(np.count_nonzero(
                            capacity_ok & select
                        )),
                    'dc_stops_requiring_charge':
                        int(np.count_nonzero(
                            needs_charge & select
                        )),
                    'dc_stops_not_requiring_charge':
                        int(np.count_nonzero(
                            nocharge_via_dc & select
                        )),
                    'direct_nocharge_reserve_safe':
                        int(np.count_nonzero(
                            direct_safe & select
                        )),
                    'one_15min_session_p10_completion':
                        int(np.count_nonzero(
                            completed['p10'] & select
                        )),
                    'one_15min_session_p50_completion':
                        int(np.count_nonzero(
                            completed['p50'] & select
                        )),
                    'one_15min_session_p90_completion':
                        int(np.count_nonzero(
                            completed['p90'] & select
                        )),
                    'direct_or_one_15min_p50_completion':
                        int(np.count_nonzero(
                            (
                                direct_safe
                                | completed['p50']
                            ) & select
                        ))
                }

                for field, result in calculated.items():
                    if int(ref[field]) != result:
                        raise RuntimeError(
                            'Independent result mismatch: '
                            + repr(key)
                            + ' / ' + field
                            + ' / computed=' + str(result)
                            + ' / stored=' + str(ref[field])
                        )

                expected_mean = (
                    float(session_counts[select].sum())
                    / len(measured)
                )

                compare_float(
                    'Session-weighted completion mean',
                    expected_mean,
                    float(ref[
                        'mean_completion_count_across_447_session_medians'
                    ])
                )

                positive_needed = required[
                    select & needs_charge
                ]

                if len(positive_needed):
                    compare_float(
                        'Required-charge median',
                        float(np.median(positive_needed)),
                        float(ref[
                            'needed_battery_kwh_median_given_charge_required'
                        ])
                    )

                elif ref[
                    'needed_battery_kwh_median_given_charge_required'
                ]:
                    raise RuntimeError(
                        'Unexpected charge energy median'
                    )

                if int(ref['accepted_measured_epfl_sessions']) != 447:
                    raise RuntimeError(
                        'Measured session denominator changed'
                    )

                compare_float(
                    'Charging efficiency',
                    float(ref[
                        'eta_battery_from_meter_ac_assumed'
                    ]),
                    .90,
                    1e-12
                )

                replayed += 1

            if (
                (profile, soc, dwell) in focus
                and (
                    site_id == 'L000_R00'
                    or site_id.startswith('L090_')
                    or site_id == 'L100_R00'
                )
            ):
                direct_n = int(direct_safe.sum())
                p50_n = int(completed['p50'].sum())

                union = int((
                    direct_safe | completed['p50']
                ).sum())

                genuine_gain = int((
                    completed['p50']
                    & needs_charge
                    & ~direct_safe
                ).sum())

                if union - direct_n != genuine_gain:
                    raise RuntimeError(
                        'Incremental P50 benefit not attributable '
                        'to positive charging'
                    )

                near_threshold += int(np.count_nonzero(
                    capacity_ok
                    & (
                        np.abs(
                            required - percentiles['p50']
                        ) < 1e-5
                    )
                ))

                focus_rows.append({
                    'road_mask_id': road_id,
                    'dc_site_mask_id': site_id,
                    'profile': profile,
                    'starting_soc_fraction': f'{soc:.2f}',
                    'scene_dwell_minutes': dwell,
                    'fixed_incident_count': 1024,
                    'dc_topology_opportunity':
                        int(opportunity.sum()),
                    'reserve_safe_arrival':
                        int(arrival_safe.sum()),
                    'direct_nocharge_safe':
                        direct_n,
                    'via_dc_nocharge_safe':
                        int(nocharge_via_dc.sum()),
                    'positive_charge_required_for_dc_return':
                        int(needs_charge.sum()),
                    'dc_p10_completion':
                        int(completed['p10'].sum()),
                    'dc_p50_completion':
                        p50_n,
                    'dc_p90_completion':
                        int(completed['p90'].sum()),
                    'direct_or_dc_p50_completion':
                        union,
                    'incremental_p50_over_direct':
                        union - direct_n,
                    'positive_charging_essential_incremental_p50':
                        genuine_gain,
                    'no_charge_detour_incremental':
                        false_gain,
                    'median_positive_battery_charge_required_kwh':
                        (
                            f'{float(np.median(required[needs_charge])):.6f}'
                            if needs_charge.any()
                            else ''
                        ),
                    'assumed_ac_to_battery_efficiency': '.90',
                    'postcharge_success_observed': 'NO'
                })

        print(
            'AUDITED_ROAD_SITE_CELL:',
            road_id,
            site_id,
            'ENERGY_CONFIGS:',
            len(grid),
            flush=True
        )

    if (
        replayed != 8568
        or len(focus_rows) != 70
        or len(cells) != 119
    ):
        raise RuntimeError(
            'Independent full-design audit incomplete'
        )

    for row in focus_rows:
        if row['road_mask_id'] in (
            'ROAD_0000BP_R00',
            'ROAD_0050BP_R00'
        ):
            print(
                'FOCUS_CHARGE_ESSENTIAL:',
                row['road_mask_id'],
                row['dc_site_mask_id'],
                row['profile'],
                'DIRECT:',
                row['direct_nocharge_safe'],
                'VIA_DC_NOCHARGE:',
                row['via_dc_nocharge_safe'],
                'DC_P50:',
                row['dc_p50_completion'],
                'UNION:',
                row['direct_or_dc_p50_completion'],
                'STRICT_CHARGE_RESCUES:',
                row[
                    'positive_charging_essential_incremental_p50'
                ],
                flush=True
            )

    focus_status = immutable(
        OUT,
        csv_data(focus_rows)
    )

    report = {
        'stage': '0.18S',
        'status':
            'SEATTLE_8568_EPFL_MEASURED_RETURN_AND_CHARGE_ESSENTIAL_GAINS_INDEPENDENTLY_AUDITED',
        'upstream_18r_audit_sha256': sha(R18),
        'upstream_18q_audit_sha256': sha(Q),
        'upstream_18m_audit_sha256': sha(M),
        'epfl_sessions': len(measured),
        'joint_scenario_split_rows_replayed': replayed,
        'road_site_cells_replayed': len(cells),
        'focal_mechanism_rows': len(focus_rows),
        'nocharge_dc_detour_incremental_cases':
            nocharge_false_gains,
        'near_p50_threshold_focal_comparisons':
            near_threshold,
        'epfl_eta90_battery_kwh_percentiles': {
            k: float(v)
            for k, v in percentiles.items()
        },
        'focal_csv': str(OUT.relative_to(ROOT)),
        'focal_csv_sha256': sha(OUT),
        'scientific_contract': {
            'charge_rescue_requires_positive_energy':
                True,
            'direct_return_must_be_infeasible_for_rescue':
                True,
            'nearest_dc_not_optimized_for_completion':
                True,
            'pilot_not_citywide_population':
                True,
            'battery_energy_eta90_assumed':
                True,
            'observed_emergency_ev_charging':
                False,
            'charger_compatibility_verified':
                False,
            'charger_queue_and_idle_auxiliary_modelled':
                False,
            'source_data_modified':
                False,
            'prior_results_modified':
                False,
            'existing_turkish_manuscript_modified':
                False
        }
    }

    audit_status = immutable(
        AUDIT,
        json_data(report)
    )

    print(
        '\n========== FINAL 0.18S ==========',
        flush=True
    )
    print('STATUS:', report['status'])
    print('REPLAYED_ENERGY_SCENARIO_SPLITS:', replayed)
    print('REPLAYED_JOINT_CELLS:', len(cells))
    print('FOCUS_MECHANISM_ROWS:', len(focus_rows))
    print(
        'NOCHARGE_DC_DETOUR_RESCUES:',
        nocharge_false_gains
    )
    print(
        'P50_NEAR_THRESHOLD_FOCUS_CASES:',
        near_threshold
    )
    print('FOCUS_CSV_STATUS:', focus_status)
    print('AUDIT_STATUS:', audit_status)
    print('FOCUS_CSV_SHA256:', sha(OUT))
    print('AUDIT_SHA256:', sha(AUDIT))
    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('GITHUB_UPLOAD_PERFORMED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
