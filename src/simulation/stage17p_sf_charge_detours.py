#!/usr/bin/env python3
"""FromNCharge 0.17P: graph-grounded charger detour possibilities.

101 holdout H-profile reserve failures.
No claim of actual charger availability, compatibility,
2025 fleet origin or delivered charging energy.
"""
import csv
import hashlib
import json
import math
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.sparse.csgraph import dijkstra

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

A_O = T / 'stage17o_sf_energy_tail_charging_source_audit.json'
A_N = T / 'stage17n_sf_precharge_energy_feasibility_audit.json'
A_M = T / 'stage17m_sf_directed_roundtrip_geometry_audit.json'
A_L = T / 'stage17l_sf_directed_incident_accessibility_audit.json'
A_I = T / 'stage17i_sf_station_road_snap_audit.json'

CHARGERS = T / 'san_francisco_charging_road_snap.csv'
RAW = ROOT / (
    'data/raw/charging/san_francisco/'
    'afdc_station_snapshot.json'
)

OUT = T / 'stage17p_sf_h_holdout_directed_charger_detours.csv'
QC = T / 'stage17p_sf_charger_filter_qc.csv'
AUDIT = T / 'stage17p_sf_charger_detour_audit.json'

sys.path.insert(0, str(ROOT / 'src/simulation'))

from stage17m_sf_roundtrip_geometry import (
    load_graph,
    index_lookup
)


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for part in iter(
            lambda: f.read(1048576), b''
        ):
            h.update(part)
    return h.hexdigest()


def csvrows(p):
    with p.open(
        newline='', encoding='utf-8-sig'
    ) as f:
        yield from csv.DictReader(f)


def put_csv(p, fields, rows):
    tmp = p.with_name(p.name + '.part')
    try:
        with tmp.open(
            'w', newline='', encoding='utf-8'
        ) as f:
            w = csv.DictWriter(
                f, fieldnames=fields
            )
            w.writeheader()
            w.writerows(rows)
        tmp.replace(p)
    finally:
        tmp.unlink(missing_ok=True)


def flag(v):
    return str(v or '').strip().upper() in {
        'YES', 'TRUE', 'Y', '1'
    }


def existing(v):
    return str(v or '').strip().upper() in {
        'E', 'EXISTING', 'OPEN', 'OPERATING'
    }


def numeric(v):
    try:
        x = float(str(v or '').strip())
        return (
            x if math.isfinite(x) and x >= 0
            else None
        )
    except (TypeError, ValueError):
        return None


def main():
    paths = {
        'O': A_O,
        'N': A_N,
        'M': A_M,
        'L': A_L,
        'I': A_I
    }

    a = {
        key: json.loads(
            path.read_text(encoding='utf-8')
        )
        for key, path in paths.items()
    }

    o, n, m, l, i = (
        a['O'], a['N'], a['M'],
        a['L'], a['I']
    )

    assert all(
        item['project_root'] == str(ROOT)
        for item in a.values()
    )

    assert o['stage17n_audit_sha256'] == sha(A_N)
    assert o['stage17m_audit_sha256'] == sha(A_M)
    assert o['stage17l_audit_sha256'] == sha(A_L)
    assert m['stage17l_sha256'] == sha(A_L)
    assert m['stage17i_sha256'] == sha(A_I)

    assert (
        o['holdout_H_30min_soc25_reserve_failures']
        == 101
    )

    assert l['eligible_2025_incidents'] == 172835
    assert CHARGERS.is_file() and RAW.is_file()

    charger_sha = sha(CHARGERS)
    raw_sha = sha(RAW)

    raw = json.loads(
        RAW.read_text(encoding='utf-8')
    )

    source_count = (
        len(raw['fuel_stations'])
        if isinstance(raw, dict)
        and isinstance(raw.get('fuel_stations'), list)
        else None
    )

    source_total = (
        raw.get('total_results')
        if isinstance(raw, dict)
        else None
    )

    failure_path = ROOT / o['H_failure_csv']

    assert sha(failure_path) == (
        o['H_failure_csv_sha256']
    )

    failures = list(csvrows(failure_path))

    assert len(failures) == 101

    ids = {
        r['incident_number']
        for r in failures
    }

    assert len(ids) == 101

    station_path = ROOT / i['snap_csv']

    assert sha(station_path) == (
        i['snap_csv_sha256']
    )

    stations = {
        int(r['station_number']):
            int(r['nearest_osm_node_id'])
        for r in csvrows(station_path)
    }

    assert len(stations) == 40

    mission_path = ROOT / m['result_csv']
    route_path = ROOT / l['result_csv']

    assert sha(mission_path) == m['result_sha256']
    assert sha(route_path) == l['result_sha256']

    mission = {
        r['incident_number']: r
        for r in csvrows(mission_path)
        if r['incident_number'] in ids
    }

    routes = {
        r['incident_number']: r
        for r in csvrows(route_path)
        if r['incident_number'] in ids
    }

    assert len(mission) == 101
    assert len(routes) == 101

    # Strict registry-proxy filtering.
    # Registry flags are not real-time availability.
    candidates = []
    qc = Counter()
    access_flags = Counter()
    statuses = Counter()
    snap_qualities = Counter()

    for r in csvrows(CHARGERS):
        qc['all_rows'] += 1

        access_flags[
            str(r['analysis_access_candidate']).strip()
            or '<EMPTY>'
        ] += 1

        statuses[
            str(r['source_status']).strip()
            or '<EMPTY>'
        ] += 1

        snap_qualities[
            str(r['snap_quality']).strip()
            or '<EMPTY>'
        ] += 1

        if not flag(
            r['analysis_access_candidate']
        ):
            qc['excluded_access_flag'] += 1
            continue

        if not existing(r['source_status']):
            qc['excluded_status'] += 1
            continue

        ports = numeric(r['dc_ports'])

        if ports is None or ports <= 0:
            qc['excluded_no_dc_ports'] += 1
            continue

        snap = numeric(
            r['straight_line_snap_m']
        )

        if snap is None or snap > 250:
            qc[
                'excluded_invalid_or_over_250m_snap'
            ] += 1
            continue

        try:
            node = int(
                str(r['nearest_osm_node_id']).strip()
            )
        except (TypeError, ValueError):
            qc['excluded_no_node'] += 1
            continue

        candidates.append({
            'source_id': r['source_id'],
            'node': node,
            'dc_ports': ports
        })

        qc['strict_proxy_rows'] += 1

    candidates.sort(
        key=lambda x: (
            x['source_id'],
            x['node']
        )
    )

    qc['strict_unique_nodes'] = len({
        x['node'] for x in candidates
    })

    assert qc['all_rows'] > 0

    print(
        '[LIVE] Charging registry rows:',
        qc['all_rows'],
        '| strict DC proxy rows:',
        len(candidates),
        flush=True
    )

    print(
        '[LIVE] Access flags:',
        dict(access_flags),
        '| source status:',
        dict(statuses),
        flush=True
    )

    print(
        '[LIVE] Charger snap quality:',
        dict(snap_qualities),
        flush=True
    )

    # Reuse the verified 0.17M directed graph builder.
    nodes, graph, reverse_graph = load_graph()

    charger_indices = (
        index_lookup(
            nodes,
            [x['node'] for x in candidates]
        )
        if candidates
        else np.empty(0, dtype=np.int64)
    )

    origin_stations = sorted({
        int(
            mission[ident][
                'minimum_roundtrip_station_number'
            ]
        )
        for ident in ids
    })

    # Directed charger -> same station distances.
    # Reversed graph from station gives this exactly.
    return_distances = {}

    for ix, station in enumerate(
        origin_stations, 1
    ):
        origin = int(
            index_lookup(
                nodes, [stations[station]]
            )[0]
        )

        distances = dijkstra(
            reverse_graph,
            directed=True,
            indices=origin,
            return_predecessors=False
        )

        return_distances[station] = (
            distances[charger_indices].copy()
        )

        del distances

        print(
            f'[LIVE] Charger-to-station '
            f'{ix}/{len(origin_stations)}',
            '| station:', station,
            flush=True
        )

    output = []
    counts = Counter()

    initial_energy = 60.0
    required_reserve = 48.0
    usable_before_reserve = 12.0

    for ix, failure in enumerate(
        sorted(
            failures,
            key=lambda x: x['incident_number']
        ),
        1
    ):
        ident = failure['incident_number']

        mr = mission[ident]
        lr = routes[ident]

        assert mr['cohort'] == 'holdout'
        assert lr['cohort'] == 'holdout'

        assert mr['route_status'] == (
            'SAME_STATION_ROUNDTRIP_FOUND'
        )

        station = int(
            mr['minimum_roundtrip_station_number']
        )

        outbound = float(
            mr['roundtrip_outbound_m']
        )

        direct_return = float(
            mr['roundtrip_return_m']
        )

        direct_total = float(
            mr['minimum_same_station_roundtrip_m']
        )

        assert abs(
            outbound + direct_return - direct_total
        ) <= 0.002

        assert abs(
            direct_total / 1000
            - float(failure['modelled_roundtrip_km'])
        ) < 0.00001

        incident_node = int(
            lr['incident_road_node_osm_id']
        )

        incident_idx = int(
            index_lookup(
                nodes,
                [incident_node]
            )[0]
        )

        if candidates:
            # Observed incident -> candidate DC sites.
            distances = dijkstra(
                graph,
                directed=True,
                indices=incident_idx,
                return_predecessors=False
            )

            to_charger = (
                distances[charger_indices].copy()
            )

            del distances

            back = return_distances[station]

            routable = (
                np.isfinite(to_charger)
                & np.isfinite(back)
            )

            # Energy spent BEFORE arriving at charger.
            energy_before = (
                1.2 * (
                    outbound + to_charger
                ) / 1000.0
                + 2.5
            )

            reserve_safe = (
                routable
                & (
                    energy_before
                    <= usable_before_reserve + 1e-9
                )
            )

            physical_safe = (
                routable
                & (
                    energy_before
                    <= initial_energy + 1e-9
                )
            )

            # Minimum battery-side delivered energy
            # required at charger to return with reserve.
            required_charge = np.maximum(
                0.0,
                energy_before
                + 1.2 * back / 1000.0
                - usable_before_reserve
            )

            if reserve_safe.any():
                scores = np.where(
                    reserve_safe,
                    required_charge,
                    np.inf
                )

                winner = int(
                    np.argmin(scores)
                )

                selected = candidates[winner]

                state = (
                    'RESERVE_SAFE_CHARGER_PATH_EXISTS'
                )

            elif physical_safe.any():
                scores = np.where(
                    physical_safe,
                    required_charge,
                    np.inf
                )

                winner = int(
                    np.argmin(scores)
                )

                selected = candidates[winner]

                state = (
                    'PHYSICAL_ONLY_RESERVE_BREACHED_BEFORE_CHARGER'
                )

            else:
                winner = None
                selected = None

                state = (
                    'NO_PHYSICALLY_REACHABLE_DC_PROXY_ROUTE'
                )

            reachable_count = int(
                routable.sum()
            )

            reserve_safe_count = int(
                reserve_safe.sum()
            )

            physically_reachable_count = int(
                physical_safe.sum()
            )

        else:
            winner = None
            selected = None

            state = 'NO_STRICT_DC_PROXY_IN_SNAPSHOT'

            reachable_count = 0
            reserve_safe_count = 0
            physically_reachable_count = 0

        counts[state] += 1

        output.append({
            'incident_number': ident,
            'cohort': 'holdout',
            'min_roundtrip_origin_station_number':
                station,
            'direct_station_to_incident_m':
                f'{outbound:.3f}',
            'direct_incident_to_station_m':
                f'{direct_return:.3f}',
            'direct_same_station_roundtrip_m':
                f'{direct_total:.3f}',
            'routable_dc_proxy_rows':
                reachable_count,
            'reserve_safe_precharge_proxy_rows':
                reserve_safe_count,
            'physically_reachable_proxy_rows':
                physically_reachable_count,
            'hypothetical_access_status': state,
            'selected_2026_charger_source_id':
                selected['source_id']
                if selected else '',
            'selected_charger_dc_ports_reported':
                int(selected['dc_ports'])
                if selected else '',
            'incident_to_selected_charger_m':
                f'{to_charger[winner]:.3f}'
                if selected else '',
            'selected_charger_to_same_station_m':
                f'{back[winner]:.3f}'
                if selected else '',
            'energy_at_charger_arrival_kwh':
                f'{initial_energy-energy_before[winner]:.6f}'
                if selected else '',
            'minimum_battery_side_charge_needed_kwh':
                f'{required_charge[winner]:.6f}'
                if selected else '',
            'reserve_preserved_before_charger':
                'YES'
                if state == (
                    'RESERVE_SAFE_CHARGER_PATH_EXISTS'
                )
                else 'NO',
            'charging_power_and_availability_verified':
                'NO',
            'specific_2025_dispatch_origin_verified':
                'NO',
            'actual_electric_mission_outcome_observed':
                'NO'
        })

        if ix % 20 == 0 or ix == 101:
            print(
                f'[LIVE] Target incident routing {ix}/101',
                '| reserve-safe:',
                counts[
                    'RESERVE_SAFE_CHARGER_PATH_EXISTS'
                ],
                '| physical-only:',
                counts[
                    'PHYSICAL_ONLY_RESERVE_BREACHED_BEFORE_CHARGER'
                ],
                flush=True
            )

    assert len(output) == 101

    qc_rows = [
        {'filter_metric': key, 'value': value}
        for key, value in sorted(qc.items())
    ]

    for category, values in (
        ('access_flag_', access_flags),
        ('source_status_', statuses),
        ('snap_quality_', snap_qualities)
    ):
        qc_rows.extend({
            'filter_metric': category + key,
            'value': value
        } for key, value in sorted(values.items()))

    put_csv(
        OUT, list(output[0]), output
    )

    put_csv(
        QC, ['filter_metric', 'value'], qc_rows
    )

    audit = {
        'stage': '0.17P',
        'status':
            'SF_H_HOLDOUT_DC_PROXY_DETOUR_GEOMETRY_AUDITED',
        'project_root': str(ROOT),
        'generated_utc':
            datetime.now(timezone.utc).isoformat(),
        'upstream_17o_sha256': sha(A_O),
        'upstream_17n_sha256': sha(A_N),
        'upstream_17m_sha256': sha(A_M),
        'upstream_17l_sha256': sha(A_L),
        'charger_snapshot_path':
            str(RAW.relative_to(ROOT)),
        'charger_snapshot_sha256': raw_sha,
        'charger_snapshot_fuel_stations_count':
            source_count,
        'charger_snapshot_total_results':
            source_total,
        'charger_snap_csv_path':
            str(CHARGERS.relative_to(ROOT)),
        'charger_snap_csv_sha256':
            charger_sha,
        'charger_qc': dict(qc),
        'charger_access_flag_counts':
            dict(access_flags),
        'charger_status_counts':
            dict(statuses),
        'charger_snap_quality_counts':
            dict(snap_qualities),
        'incident_targets': 101,
        'station_origins_used':
            len(origin_stations),
        'case_status_counts': dict(counts),
        'reserve_preserved_precharge_kwh':
            usable_before_reserve,
        'vehicle_capacity_kwh': 240.0,
        'initial_soc': 0.25,
        'reserve_soc': 0.20,
        'scene_dwell_min': 30,
        'traction_kwh_per_km': 1.2,
        'scene_aux_kwh': 2.5,
        'outputs_csv':
            str(OUT.relative_to(ROOT)),
        'outputs_sha256': sha(OUT),
        'qc_csv':
            str(QC.relative_to(ROOT)),
        'qc_sha256': sha(QC),
        'charging_delivered_or_scheduled': False,
        'charger_real_time_available': False,
        'charger_compatibility_verified': False,
        'failure_simulation_performed': False,
        'actual_emergency_ev_vehicle_departure_known':
            False,
        'existing_results_modified': False,
        'source_data_modified': False,
        'prism_modified': False,
        'limitations':
            'Charger proxies use registry access-flag, '
            'status and DC-port filters. Routes are '
            'station to incident to charger to the same '
            'station. Real-time occupancy, compatibility, '
            'power delivery and departure origins are '
            'not verified. The original minimum-roundtrip '
            'station is held fixed.'
    }

    tmp = AUDIT.with_name(
        AUDIT.name + '.part'
    )

    try:
        tmp.write_text(
            json.dumps(
                audit,
                indent=2,
                ensure_ascii=False
            ) + '\n',
            encoding='utf-8'
        )

        tmp.replace(AUDIT)

    finally:
        tmp.unlink(missing_ok=True)

    print()
    print('========== FROMNCHARGE 0.17P ==========')

    for key in (
        'status',
        'incident_targets',
        'station_origins_used',
        'charger_qc',
        'case_status_counts'
    ):
        print(key.upper() + ':', audit[key])

    print(
        'CHARGER_SNAPSHOT_SHA256:',
        audit['charger_snapshot_sha256']
    )
    print(
        'OUTPUT_SHA256:',
        audit['outputs_sha256']
    )
    print('QC_SHA256:', audit['qc_sha256'])
    print('AUDIT_SHA256:', sha(AUDIT))
    print('ACTUAL_CHARGING_VERIFIED: NO')
    print('PRISM_MODIFIED: NO')


if __name__ == '__main__':
    main()
