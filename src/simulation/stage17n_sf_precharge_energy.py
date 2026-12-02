#!/usr/bin/env python3
"""FromNCharge 0.17N: SOC and scene-duty energy feasibility.

Counterfactual minimum-roundtrip station selection.
No observed EV operation, charging, or road failures.
"""
import csv
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

M = T / 'stage17m_sf_directed_roundtrip_geometry_audit.json'
L = T / 'stage17l_sf_directed_incident_accessibility_audit.json'

SUMMARY = T / 'stage17n_sf_energy_scenario_summary.csv'
REFERENCE = T / 'stage17n_sf_reference_event_energy.csv'
AUDIT = T / 'stage17n_sf_precharge_energy_feasibility_audit.json'

# Hypothetical vehicle envelopes, not measured EV fleets.
PROFILES = {
    'scenario_M': {
        'capacity_kwh': 140.0,
        'traction_kwh_per_km': 0.65,
        'auxiliary_kw': 2.5,
        'reserve_soc': 0.15,
        'reference_initial_soc': 0.15
    },
    'scenario_H': {
        'capacity_kwh': 240.0,
        'traction_kwh_per_km': 1.20,
        'auxiliary_kw': 5.0,
        'reserve_soc': 0.20,
        'reference_initial_soc': 0.25
    }
}

SOC_GRID = (0.10, 0.15, 0.20, 0.25, 0.30, 0.50)
SCENE_MINUTES = (30, 90)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(
            lambda: f.read(1048576), b''
        ):
            h.update(block)
    return h.hexdigest()


def read_csv(path):
    with path.open(
        newline='', encoding='utf-8'
    ) as f:
        yield from csv.DictReader(f)


def write_csv(path, fields, records):
    temp = path.with_name(path.name + '.part')
    try:
        with temp.open(
            'w', newline='', encoding='utf-8'
        ) as f:
            writer = csv.DictWriter(
                f, fieldnames=fields
            )
            writer.writeheader()
            writer.writerows(records)

        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def percentage(value, denominator):
    if not denominator:
        return None
    return round(
        100.0 * value / denominator, 6
    )


def percentile(values, q):
    if len(values) == 0:
        return None
    return round(
        float(np.percentile(values, q)), 6
    )


def main():
    m = json.loads(
        M.read_text(encoding='utf-8')
    )
    l = json.loads(
        L.read_text(encoding='utf-8')
    )

    assert m['status'] == (
        'SF_SAME_STATION_DIRECTED_ROUNDTRIP_GEOMETRY_VERIFIED'
    )
    assert l['status'] == (
        'SF_40_STATION_DIRECTIONAL_INCIDENT_ROUTING_VERIFIED'
    )

    assert m['project_root'] == str(ROOT)
    assert l['project_root'] == str(ROOT)
    assert m['stage17l_sha256'] == sha(L)

    source = ROOT / m['result_csv']

    if sha(source) != m['result_sha256']:
        raise RuntimeError(
            '0.17M source SHA256 mismatch'
        )

    events = list(read_csv(source))
    n = len(events)

    if n != 172835:
        raise RuntimeError(
            'Unexpected incident count'
        )

    incident_ids = [
        r['incident_number'] for r in events
    ]

    if len(set(incident_ids)) != n:
        raise RuntimeError(
            'Duplicate incident IDs'
        )

    splits = np.array([
        r['cohort'] for r in events
    ])

    states = np.array([
        r['route_status'] for r in events
    ])

    expected_splits = Counter({
        'train': 128800,
        'holdout': 44035
    })

    expected_states = Counter({
        'SAME_STATION_ROUNDTRIP_FOUND': 172472,
        'NO_OUTBOUND_ROUTE': 342,
        'SNAP_GT_250M': 21
    })

    if Counter(splits) != expected_splits:
        raise RuntimeError(
            'Train/holdout changed'
        )

    if Counter(states) != expected_states:
        raise RuntimeError(
            'Route status changed'
        )

    routed = (
        states == 'SAME_STATION_ROUNDTRIP_FOUND'
    )

    distance_km = np.full(
        n, np.nan, dtype=np.float64
    )

    for i, event in enumerate(events):
        text = event[
            'minimum_same_station_roundtrip_m'
        ]

        if routed[i]:
            distance_km[i] = float(text) / 1000.0
        elif text:
            raise RuntimeError(
                'Unroutable event contains distance'
            )

    if (
        not np.isfinite(distance_km[routed]).all()
        or np.any(distance_km[routed] < 0)
    ):
        raise RuntimeError(
            'Invalid route distances'
        )

    print(
        '[LIVE] Eligible incidents:', n,
        '| roundtrip routable:', int(routed.sum()),
        flush=True
    )

    scopes = {
        'all': np.ones(n, dtype=bool),
        'train': splits == 'train',
        'holdout': splits == 'holdout'
    }

    summary = []

    for name, p in PROFILES.items():
        capacity = p['capacity_kwh']

        traction = (
            p['traction_kwh_per_km']
            * distance_km
        )

        for dwell in SCENE_MINUTES:
            auxiliary = (
                p['auxiliary_kw'] * dwell / 60.0
            )

            demand = traction + auxiliary

            if (
                not np.isfinite(demand[routed]).all()
                or np.any(demand[routed] < 0)
            ):
                raise RuntimeError(
                    'Invalid energy demand'
                )

            for soc in SOC_GRID:
                initial_kwh = capacity * soc
                reserve_kwh = (
                    capacity * p['reserve_soc']
                )

                remaining = (
                    initial_kwh - demand
                )

                physical = (
                    routed
                    & (remaining >= -1e-9)
                )

                reserve = (
                    routed
                    & (remaining + 1e-9 >= reserve_kwh)
                )

                if np.any(reserve & ~physical):
                    raise RuntimeError(
                        'Reserve feasible but physically infeasible'
                    )

                for cohort, mask in scopes.items():
                    valid = mask & routed

                    eligible_count = int(
                        mask.sum()
                    )
                    route_count = int(
                        valid.sum()
                    )

                    missing_route = int(
                        (
                            mask
                            & (
                                states
                                == 'NO_OUTBOUND_ROUTE'
                            )
                        ).sum()
                    )

                    missing_snap = int(
                        (
                            mask
                            & (
                                states
                                == 'SNAP_GT_250M'
                            )
                        ).sum()
                    )

                    physical_count = int(
                        (mask & physical).sum()
                    )

                    reserve_count = int(
                        (mask & reserve).sum()
                    )

                    if (
                        route_count
                        + missing_route
                        + missing_snap
                        != eligible_count
                    ):
                        raise RuntimeError(
                            'Denominator accounting mismatch'
                        )

                    summary.append({
                        'vehicle_profile': name,
                        'initial_soc_fraction':
                            f'{soc:.2f}',
                        'reserve_soc_fraction':
                            f"{p['reserve_soc']:.2f}",
                        'scene_dwell_minutes':
                            dwell,
                        'cohort': cohort,
                        'eligible_incidents':
                            eligible_count,
                        'directed_roundtrip_routable':
                            route_count,
                        'no_outbound_route':
                            missing_route,
                        'incident_snap_gt_250m':
                            missing_snap,
                        'physical_zero_floor_feasible':
                            physical_count,
                        'reserve_floor_feasible':
                            reserve_count,
                        'physical_share_of_routable_pct':
                            percentage(
                                physical_count,
                                route_count
                            ),
                        'reserve_share_of_routable_pct':
                            percentage(
                                reserve_count,
                                route_count
                            ),
                        'physical_share_of_eligible_pct':
                            percentage(
                                physical_count,
                                eligible_count
                            ),
                        'reserve_share_of_eligible_pct':
                            percentage(
                                reserve_count,
                                eligible_count
                            ),
                        'median_modelled_energy_kwh':
                            percentile(
                                demand[valid], 50
                            ),
                        'p90_modelled_energy_kwh':
                            percentile(
                                demand[valid], 90
                            ),
                        'reference_initial_soc':
                            'YES'
                            if soc == p[
                                'reference_initial_soc'
                            ]
                            else 'NO'
                    })

        print(
            '[LIVE] Profile processed:', name,
            flush=True
        )

    if len(summary) != 72:
        raise RuntimeError(
            'Expected 72 scenario/cohort rows'
        )

    # Scientific monotonicity tests.
    grouped = defaultdict(dict)

    for row in summary:
        key = (
            row['vehicle_profile'],
            row['cohort'],
            int(row['scene_dwell_minutes'])
        )
        grouped[key][
            float(row['initial_soc_fraction'])
        ] = row

    for group in grouped.values():
        for column in (
            'physical_zero_floor_feasible',
            'reserve_floor_feasible'
        ):
            values = [
                int(group[soc][column])
                for soc in SOC_GRID
            ]

            if values != sorted(values):
                raise RuntimeError(
                    'Energy feasibility decreased as SOC increased'
                )

    for row in summary:
        if int(row['scene_dwell_minutes']) != 30:
            continue

        longer = grouped[
            (
                row['vehicle_profile'],
                row['cohort'],
                90
            )
        ][float(row['initial_soc_fraction'])]

        for column in (
            'physical_zero_floor_feasible',
            'reserve_floor_feasible'
        ):
            if int(longer[column]) > int(row[column]):
                raise RuntimeError(
                    'Longer scene duration improved energy feasibility'
                )

    # Stream reference-event evidence; do not cache
    # hundreds of thousands of dictionaries in RAM.
    reference_counts = defaultdict(Counter)

    def reference_records():
        for name, p in PROFILES.items():
            capacity = p['capacity_kwh']
            soc = p['reference_initial_soc']
            reserve_kwh = (
                capacity * p['reserve_soc']
            )
            initial_kwh = capacity * soc
            scene_kwh = (
                p['auxiliary_kw'] * 30 / 60
            )

            traction = (
                p['traction_kwh_per_km']
                * distance_km
            )
            demand = traction + scene_kwh
            remaining = initial_kwh - demand

            physical = (
                routed & (remaining >= -1e-9)
            )
            reserve = (
                routed
                & (remaining + 1e-9 >= reserve_kwh)
            )

            for i, event in enumerate(events):
                valid = bool(routed[i])

                reference_counts[name]['rows'] += 1
                reference_counts[name]['physical_pass'] += (
                    bool(physical[i])
                )
                reference_counts[name]['reserve_pass'] += (
                    bool(reserve[i])
                )

                yield {
                    'incident_number':
                        event['incident_number'],
                    'cohort':
                        event['cohort'],
                    'profile': name,
                    'route_status':
                        event['route_status'],
                    'roundtrip_km':
                        f'{distance_km[i]:.6f}'
                        if valid else '',
                    'initial_soc_fraction':
                        f'{soc:.2f}',
                    'reserve_soc_fraction':
                        f"{p['reserve_soc']:.2f}",
                    'scene_dwell_minutes': 30,
                    'initial_energy_kwh':
                        f'{initial_kwh:.6f}',
                    'reserve_energy_kwh':
                        f'{reserve_kwh:.6f}',
                    'modelled_traction_energy_kwh':
                        f'{traction[i]:.6f}'
                        if valid else '',
                    'modelled_scene_aux_energy_kwh':
                        f'{scene_kwh:.6f}',
                    'modelled_total_energy_kwh':
                        f'{demand[i]:.6f}'
                        if valid else '',
                    'remaining_energy_kwh':
                        f'{remaining[i]:.6f}'
                        if valid else '',
                    'physical_zero_floor_feasible':
                        'YES'
                        if valid and physical[i]
                        else 'NO',
                    'reserve_floor_feasible':
                        'YES'
                        if valid and reserve[i]
                        else 'NO',
                    'actual_vehicle_origin_observed':
                        'NO',
                    'observed_electric_mission_success':
                        'NO'
                }

    reference_fields = [
        'incident_number',
        'cohort',
        'profile',
        'route_status',
        'roundtrip_km',
        'initial_soc_fraction',
        'reserve_soc_fraction',
        'scene_dwell_minutes',
        'initial_energy_kwh',
        'reserve_energy_kwh',
        'modelled_traction_energy_kwh',
        'modelled_scene_aux_energy_kwh',
        'modelled_total_energy_kwh',
        'remaining_energy_kwh',
        'physical_zero_floor_feasible',
        'reserve_floor_feasible',
        'actual_vehicle_origin_observed',
        'observed_electric_mission_success'
    ]

    write_csv(
        SUMMARY,
        list(summary[0]),
        summary
    )

    write_csv(
        REFERENCE,
        reference_fields,
        reference_records()
    )

    expected_reference_rows = n * len(PROFILES)

    if sum(
        x['rows']
        for x in reference_counts.values()
    ) != expected_reference_rows:
        raise RuntimeError(
            'Reference output count mismatch'
        )

    report = {
        'stage': '0.17N',
        'status':
            'SF_COUNTERFACTUAL_PRECHARGE_ENERGY_ENVELOPE_VERIFIED',
        'created_utc':
            datetime.now(timezone.utc).isoformat(),
        'project_root':
            str(ROOT),
        'stage17m_audit_sha256':
            sha(M),
        'stage17l_audit_sha256':
            sha(L),
        'source_roundtrip_csv_sha256':
            sha(source),
        'vehicle_profiles':
            PROFILES,
        'initial_soc_grid':
            list(SOC_GRID),
        'scene_dwell_minutes':
            list(SCENE_MINUTES),
        'eligible_incidents':
            n,
        'routable_incidents':
            int(routed.sum()),
        'route_status_counts':
            dict(Counter(states)),
        'cohort_counts':
            dict(Counter(splits)),
        'simulation_scenarios':
            24,
        'summary_row_count':
            len(summary),
        'reference_event_row_count':
            expected_reference_rows,
        'reference_counts': {
            k: dict(v)
            for k, v in reference_counts.items()
        },
        'scenario_summary_csv':
            str(SUMMARY.relative_to(ROOT)),
        'scenario_summary_sha256':
            sha(SUMMARY),
        'reference_event_csv':
            str(REFERENCE.relative_to(ROOT)),
        'reference_event_sha256':
            sha(REFERENCE),
        'model_definition':
            'E_need = traction_kWh_per_km * '
            'minimum_same_station_roundtrip_km '
            '+ auxiliary_kW * scene_minutes / 60. '
            'No charging or driving auxiliary load.',
        'physical_policy':
            'C * initial_SOC - E_need >= 0',
        'reserve_policy':
            'C * initial_SOC - E_need '
            '>= C * reserve_SOC',
        'route_origin_policy':
            'Retrospective minimum roundtrip '
            'among 40 contemporary station proxies; '
            'optimistic geographical lower bound.',
        'source_incidents_synthetic':
            False,
        'vehicle_classes_measured':
            False,
        'observed_departure_station':
            False,
        'observed_electric_mission_completion':
            False,
        'road_failures_simulated':
            False,
        'chargers_simulated':
            False,
        'previous_outputs_modified':
            False,
        'prism_modified':
            False
    }

    temp = AUDIT.with_name(
        AUDIT.name + '.part'
    )

    try:
        temp.write_text(
            json.dumps(
                report,
                indent=2,
                ensure_ascii=False
            ) + '\n',
            encoding='utf-8'
        )
        temp.replace(AUDIT)
    finally:
        temp.unlink(missing_ok=True)

    print()
    print('========== FROMNCHARGE 0.17N ==========')
    print('STATUS:', report['status'])
    print('ELIGIBLE_INCIDENTS:', n)
    print(
        'ROUNDTRIP_ROUTABLE:',
        report['routable_incidents']
    )
    print(
        'ENERGY_SCENARIOS:',
        report['simulation_scenarios']
    )
    print(
        'SUMMARY_ROWS:',
        report['summary_row_count']
    )
    print(
        'REFERENCE_EVENT_ROWS:',
        report['reference_event_row_count']
    )

    for row in summary:
        if (
            row['cohort'] == 'holdout'
            and row['reference_initial_soc'] == 'YES'
            and int(row['scene_dwell_minutes']) == 30
        ):
            print(
                'REFERENCE_HOLDOUT:',
                row['vehicle_profile'],
                'INITIAL_SOC:',
                row['initial_soc_fraction'],
                'PHYSICAL:',
                row['physical_zero_floor_feasible'],
                'RESERVE:',
                row['reserve_floor_feasible'],
                'ROUTABLE:',
                row['directed_roundtrip_routable']
            )

    print(
        'SUMMARY_SHA256:',
        report['scenario_summary_sha256']
    )
    print(
        'REFERENCE_SHA256:',
        report['reference_event_sha256']
    )
    print('AUDIT_SHA256:', sha(AUDIT))
    print('ACTUAL_EV_MISSION_SUCCESS_OBSERVED: NO')
    print('PRISM_MODIFIED: NO')
    print('========== END ==========')


if __name__ == '__main__':
    main()
