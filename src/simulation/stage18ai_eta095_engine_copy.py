#!/usr/bin/env python3
"""FromNCharge 0.18R — measured-profile 15-min DC stop, directed return.

Counterfactual completion under measured EPFL session-median AC inputs,
assumed eta=0.95, 50-kW gate, 15-min charger dwell, and fixed Seattle
station/nearest-available-DC choices. Not observed Seattle charging.
"""
import csv
import gc
import hashlib
import importlib.util
import io
import json
import math
import os
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from scipy.sparse.csgraph import dijkstra

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'
R2 = T / 'stage17r2_sf_epfl_coverage_correction_audit.json'
S = {x: T / f'stage18{x}_seattle_{name}.json' for x, name in [
    ('g', 'directed_roundtrip_audit'),
    ('h', 'energy_envelope_audit'),
    ('j', 'disruption_design_audit'),
    ('k', 'physical_road_mask_audit'),
    ('l', 'road_disruption_audit'),
    ('m', 'joint_topology_audit'),
    ('n', 'joint_energy_independent_audit'),
    ('o', 'joint_mechanism_milestone_audit'),
]}
Q = T / 'stage18q_epfl_measured_15min_coverage_audit.json'
HELPER = ROOT / 'src/simulation/stage18l_seattle_road_disruption.py'
SESS = T / 'stage18ai_eta095_epfl_session_median_15min_energy.csv'
GEO = T / 'stage18ai_eta095_seattle_dc_to_station_directed_returns.csv'
SUMMARY = T / 'stage18ai_eta095_seattle_measured_window_completion_summary.csv'
AUDIT = T / 'stage18ai_eta095_engine_audit.json'

STATUS = {
    'g': 'SEATTLE_33_STATION_1024_INCIDENT_DIRECTED_ROUNDTRIP_PILOT_AUDITED',
    'h': 'SEATTLE_24_SCENARIO_TRANSFERRED_ENERGY_ENVELOPE_PILOT_AUDITED',
    'j': 'SEATTLE_DC_PROXY_AND_PAIRED_DISRUPTION_DESIGN_AUDITED',
    'k': 'SEATTLE_PHYSICAL_ROAD_MASK_DESIGN_AUDITED',
    'l': 'SEATTLE_SEVEN_PHYSICAL_ROAD_MASK_DIRECTED_ENERGY_PILOT_AUDITED',
    'm': 'SEATTLE_119_JOINT_ROAD_DC_TOPOLOGY_OPPORTUNITY_AUDITED',
    'n': 'SEATTLE_119_JOINT_CELL_ARRIVAL_RESERVE_EFFECTS_INDEPENDENTLY_AUDITED',
    'o': 'SEATTLE_PAIRED_DC_SOURCE_SHIFT_AND_TURKISH_RESULTS_DRAFT_AUDITED',
}
ETA = 0.95


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def load_json(p, status=None):
    if not p.is_file():
        raise RuntimeError('Missing JSON: ' + str(p))
    v = json.loads(p.read_text(encoding='utf-8'))
    if status and v.get('status') != status:
        raise RuntimeError('Wrong status: ' + str(p))
    return v


def checked(path, digest):
    if not path.is_file() or sha(path) != digest:
        raise RuntimeError('SHA256 mismatch: ' + str(path))
    return path


def csv_lines(path):
    with path.open(newline='', encoding='utf-8-sig') as f:
        yield from csv.DictReader(f)


def immutable(p, data):
    if p.exists():
        if p.read_bytes() != data:
            raise RuntimeError('Refusing overwrite: ' + str(p))
        return 'IDENTICAL_REUSED'
    tmp = p.with_name(p.name + '.tmp')
    tmp.write_bytes(data)
    os.replace(tmp, p)
    return 'CREATED'


def write_csv(p, entries):
    if not entries:
        raise RuntimeError('Empty data for ' + str(p))
    b = io.StringIO(newline='')
    w = csv.DictWriter(
        b, fieldnames=list(entries[0]), lineterminator='\n'
    )
    w.writeheader()
    w.writerows(entries)
    return immutable(p, b.getvalue().encode('utf-8'))


def val(x):
    return f'{float(x):.6f}' if np.isfinite(x) else ''


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18R ==========',
        flush=True
    )
    d = {x: load_json(p, STATUS[x]) for x, p in S.items()}
    q = load_json(
        Q,
        'EPFL_VERIFIED_SESSION_15MIN_MEASURED_AC_WINDOW_COVERAGE_AUDITED'
    )
    r2 = load_json(
        R2,
        'SF_EPFL_EXPLICIT_COVERAGE_CORRECTED_COMPARISON_AUDITED'
    )
    chain = [
        (d['h']['source_18g_audit_sha256'], sha(S['g'])),
        (d['m']['source_18h_sha256'], sha(S['h'])),
        (d['m']['source_18j_sha256'], sha(S['j'])),
        (d['m']['source_18k_sha256'], sha(S['k'])),
        (d['m']['source_18l_sha256'], sha(S['l'])),
        (d['n']['upstream_18m_audit_sha256'], sha(S['m'])),
        (d['o']['upstream_audit_sha256']['n'], sha(S['n'])),
        (q['source_18o_sha256'], sha(S['o'])),
        (
            d['l']['road_graph_sha256'],
            d['m']['road_graph_sha256']
        ),
    ]
    if any(a != b for a, b in chain):
        raise RuntimeError('Stage SHA lineage mismatch')

    if (
        float(r2['charging_efficiency_assumed']) != 0.90
        or float(r2['ac_power_cap_kw_assumed']) != 50
    ):
        raise RuntimeError(
            'Inconsistent 0.17R2 reference assumptions'
        )

    if (
        q['verified_crosswalk_sessions'] != 1878
        or q['complete_15min_windows'] != 751
    ):
        raise RuntimeError('EPFL Q population changed')

    if (
        q['input_sha256'][str(R2.relative_to(ROOT))]
        != sha(R2)
    ):
        raise RuntimeError(
            'Q input 17R2 provenance changed'
        )

    print(
        '18G_TO_18Q_LINEAGE_AND_ETA90_REFERENCE: VERIFIED',
        flush=True
    )

    # Each verified charging session is one reference unit.
    session_path = checked(
        ROOT / q['session_csv'], q['session_sha256']
    )
    window_path = checked(
        ROOT / q['window_csv'], q['window_sha256']
    )

    coverage = {}
    for row in csv_lines(session_path):
        key = (
            row['connector'],
            row['observed_session_id']
        )
        if key in coverage:
            raise RuntimeError('Duplicate measured session')
        coverage[key] = row

    windows = defaultdict(list)
    n_windows = 0

    for row in csv_lines(window_path):
        key = (
            row['connector'],
            row['observed_session_id']
        )

        if (
            key not in coverage
            or row['official_session_id']
            != coverage[key]['official_session_id']
        ):
            raise RuntimeError(
                'Unknown verified EPFL session/window'
            )

        if (
            row['power_50kw_gate_applied'],
            row['battery_delivered_energy_verified']
        ) != ('YES', 'NO'):
            raise RuntimeError(
                'EPFL window contract changed'
            )

        if (
            float(row['duration_min']) != 15
            or float(
                row['max_observation_gap_min']
            ) > 2.000001
        ):
            raise RuntimeError(
                'Invalid 15min observed window'
            )

        kwh = float(
            row['measured_ac_input_kwh_trapezoidal']
        )

        if (
            not 0 < kwh <= 12.5000001
            or row['positive_energy'] != 'YES'
        ):
            raise RuntimeError(
                'Invalid accepted AC energy'
            )

        windows[key].append(kwh)
        n_windows += 1

    if (
        len(coverage) != 1878
        or len(windows) != 447
        or n_windows != 751
    ):
        raise RuntimeError(
            'EPFL session/window coverage differs from 0.18Q'
        )

    session_rows = []

    for key, row in sorted(coverage.items()):
        v = windows.get(key, [])

        if len(v) != int(
            row['complete_15min_windows']
        ):
            raise RuntimeError(
                'Session window count inconsistent'
            )

        if (
            row['coverage_decision']
            == 'COMPLETE_15MIN_WINDOWS'
        ) != bool(v):
            raise RuntimeError(
                'Session coverage decision inconsistent'
            )

        if v:
            session_rows.append({
                'connector': key[0],
                'observed_session_id': key[1],
                'official_session_id':
                    row['official_session_id'],
                'accepted_15min_windows': len(v),
                'session_median_ac_input_kwh':
                    val(np.median(v)),
                'session_median_modelled_battery_kwh_eta95':
                    val(ETA * np.median(v)),
                'source_is_measured_ccs_not_seattle_ev':
                    'YES',
            })

    session_battery = np.sort(
        np.array([
            float(
                r['session_median_modelled_battery_kwh_eta95']
            )
            for r in session_rows
        ])
    )

    # These values are modelled battery energy, not
    # observed delivered DC energy of emergency vehicles.
    p10, p50, p90 = np.quantile(
        session_battery, [.1, .5, .9]
    )

    print(
        'EPFL_SESSION_MEDIAN_15MIN_ENVELOPES:',
        len(session_rows),
        'WINDOWS:', n_windows,
        'ETA95_KWH_P10_P50_P90:',
        val(p10), val(p50), val(p90),
        flush=True
    )

    k = d['k']
    j = d['j']
    g = d['g']
    m = d['m']
    h = d['h']

    road_masks = load_json(
        checked(
            ROOT / k['mask_file'],
            k['mask_file_sha256']
        )
    )['masks']

    site_masks = load_json(
        checked(
            ROOT / j['dc_mask_json'],
            j['dc_mask_json_sha256']
        )
    )['masks']

    if len(road_masks) != 7 or len(site_masks) != 17:
        raise RuntimeError(
            'Frozen 7*17 scenario mask count changed'
        )

    site_info = {
        r['source_id']:
            int(r['nearest_osm_node_id'])
        for r in csv_lines(
            checked(
                ROOT / j['eligible_dc_site_csv'],
                j['eligible_dc_site_csv_sha256']
            )
        )
    }

    stations = {}
    station_pair_count = 0

    for r in csv_lines(
        checked(
            ROOT / g['station_event_csv'],
            g['station_event_sha256']
        )
    ):
        station_pair_count += 1
        s = int(r['station_number_candidate'])
        node = int(r['station_road_node_osm_id'])

        if s in stations and stations[s] != node:
            raise RuntimeError(
                'Conflicting original station reference'
            )

        stations[s] = node

    if (
        station_pair_count != 33792
        or len(stations) != 33
        or len(site_info) != 147
    ):
        raise RuntimeError(
            'Original station/DC inventory mismatch'
        )

    road_db = (
        ROOT
        / 'data/processed/roads/seattle/seattle_roads.sqlite3'
    )

    if (
        not HELPER.is_file()
        or sha(road_db) != d['l']['road_graph_sha256']
    ):
        raise RuntimeError(
            'Source road network hash mismatch'
        )

    spec = importlib.util.spec_from_file_location(
        'fromncharge_18l', HELPER
    )
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)

    road_keys = {
        r['road_mask_id']: [
            helper.parse_mask_key(x)
            for x in r['removed_physical_segment_keys']
        ]
        for r in road_masks
    }

    union = set(
        x
        for values in road_keys.values()
        for x in values
    )

    (
        nodes, matching, weight, raw_keys,
        order, starts, unique_keys, base_weights,
        rows, cols
    ) = helper.read_graph_and_closure_map(
        union,
        int(g['raw_stored_edge_rows'])
    )

    station_numbers = sorted(stations)
    site_ids = sorted(site_info)

    station_idx = helper.mapped_indices(
        [stations[s] for s in station_numbers],
        nodes
    )

    dc_idx = helper.mapped_indices(
        [site_info[s] for s in site_ids],
        nodes
    )

    source_idx = {
        name: idx
        for idx, name in enumerate(site_ids)
    }

    station_number_idx = {
        s: idx
        for idx, s in enumerate(station_numbers)
    }

    print(
        'ROAD_GRAPH_AND_ALL_147_DC_NODE_REFERENCES: VERIFIED',
        flush=True
    )

    # Load previously audited incident-to-nearest-DC decisions.
    events_by_road = defaultdict(
        lambda: defaultdict(list)
    )

    joint_event_count = 0

    for r in csv_lines(
        checked(
            ROOT / m['event_csv'],
            m['event_sha256']
        )
    ):
        events_by_road[
            r['road_mask_id']
        ][r['site_mask_id']].append(r)

        joint_event_count += 1

    if (
        joint_event_count != 121856
        or len(events_by_road) != 7
    ):
        raise RuntimeError(
            '0.18M joint event matrix changed'
        )

    ref_summary = {}

    for r in csv_lines(
        checked(
            ROOT / m['scenario_csv'],
            m['scenario_sha256']
        )
    ):
        key = (
            r['road_mask_id'],
            r['site_mask_id'],
            r['profile'],
            round(
                float(r['initial_soc_fraction']), 6
            ),
            int(r['scene_dwell_minutes']),
            r['temporal_split']
        )

        if key in ref_summary:
            raise RuntimeError(
                'Repeated 0.18M scenario'
            )

        ref_summary[key] = r

    if len(ref_summary) != 8568:
        raise RuntimeError(
            '0.18M scenario matrix incomplete'
        )

    geometry = []
    results = []
    checked_arrivals = 0
    eligibility_tests = 0
    road_summary = {}

    splits = ('all', 'train', 'holdout')

    grid = [
        (p, float(soc), int(dw))
        for p in ('scenario_M', 'scenario_H')
        for dw in sorted(h['dwell_minutes_grid'])
        for soc in sorted(h['soc_grid'])
    ]

    if len(grid) != 24:
        raise RuntimeError(
            '0.18H 24 energy scenarios changed'
        )

    for road in road_masks:
        rid = road['road_mask_id']

        (
            graph, reverse, closed, _
        ) = helper.build_masked_graph(
            road,
            road_keys[rid],
            matching,
            weight,
            raw_keys,
            order,
            starts,
            unique_keys,
            base_weights,
            rows,
            cols,
            len(nodes)
        )

        # Directed return:
        # station -> DC in reversed network
        # equals DC -> station in original network.

        dc_to_station = np.empty(
            (
                len(station_numbers),
                len(site_ids)
            ),
            dtype=np.float64
        )

        for k0, origin in enumerate(station_idx):
            dist = dijkstra(
                reverse,
                indices=int(origin),
                directed=True
            )

            dc_to_station[k0, :] = dist[dc_idx]
            del dist

        del graph, reverse
        gc.collect()

        print(
            'RETURN_ROUTES:',
            rid,
            'STATIONS:', len(station_numbers),
            'DC_SOURCES:', len(site_ids),
            flush=True
        )

        road_summary[rid] = {
            'dc_station_pairs_reachable':
                int(np.isfinite(dc_to_station).sum())
        }

        for k0, sn in enumerate(station_numbers):
            for c0, sid in enumerate(site_ids):
                distance = dc_to_station[k0, c0]

                geometry.append({
                    'road_mask_id': rid,
                    'station_proxy_number': sn,
                    'dc_source_id': sid,
                    'dc_to_station_directed_m':
                        val(distance),
                    'dc_to_station_reachable':
                        'YES'
                        if np.isfinite(distance)
                        else 'NO',
                    'actual_dispatch_or_charger_status_observed':
                        'NO'
                })

        for site_mask in site_masks:
            cid = site_mask['mask_id']

            event_list = events_by_road[
                rid
            ].get(cid, [])

            if (
                len(event_list) != 1024
                or len({
                    x['incident_number']
                    for x in event_list
                }) != 1024
            ):
                raise RuntimeError(
                    'Incomplete joint cohort: '
                    + rid + ' ' + cid
                )

            splits_array = np.array([
                r['temporal_split']
                for r in event_list
            ])

            if Counter(splits_array) != Counter({
                'train': 512,
                'holdout': 512
            }):
                raise RuntimeError(
                    'Temporal split count mismatch'
                )

            eligible_dc = np.array([
                r['postincident_dc_opportunity'] == 'YES'
                for r in event_list
            ], dtype=bool)

            forward_m = np.full(
                1024, np.inf, dtype=np.float64
            )

            back_m = np.full(
                1024, np.inf, dtype=np.float64
            )

            direct_m = np.full(
                1024, np.inf, dtype=np.float64
            )

            for ix, evt in enumerate(event_list):
                if evt['direct_nocharge_roundtrip_m']:
                    direct_m[ix] = float(
                        evt['direct_nocharge_roundtrip_m']
                    )

                if not eligible_dc[ix]:
                    if evt['nearest_eligible_dc_source_id']:
                        raise RuntimeError(
                            'Unreachable event assigned DC source'
                        )
                    continue

                s = int(
                    evt['adapted_station_proxy']
                )

                dc = evt[
                    'nearest_eligible_dc_source_id'
                ]

                if (
                    s not in station_number_idx
                    or dc not in source_idx
                ):
                    raise RuntimeError(
                        'Unknown station/charger identity'
                    )

                forward_m[ix] = float(
                    evt[
                        'station_incident_dc_precharge_path_m'
                    ]
                )

                back_m[ix] = dc_to_station[
                    station_number_idx[s],
                    source_idx[dc]
                ]

                if not math.isfinite(back_m[ix]):
                    raise RuntimeError(
                        '0.18M topological return claim '
                        'incompatible with directed route'
                    )

            for profile, soc, dwell in grid:
                cfg = h['profiles'][profile]

                cap = float(
                    cfg['battery_kwh']
                )

                floor = cap * float(
                    cfg['reserve_soc_fraction']
                )

                traction = float(
                    cfg['traction_kwh_per_km']
                )

                aux = (
                    float(cfg['scene_aux_kw'])
                    * dwell / 60.0
                )

                initial = cap * soc

                # Energy remaining upon arrival at DC source.
                arr = initial - (
                    traction * forward_m / 1000.0
                    + aux
                )

                arr_safe = (
                    eligible_dc
                    & (arr >= floor - 1e-10)
                )

                # Alternative: incident directly back to station.
                direct_safe = (
                    np.isfinite(direct_m)
                    & (
                        traction * direct_m / 1000.0
                        + aux
                        <= initial - floor + 1e-10
                    )
                )

                return_cost = (
                    traction * back_m / 1000.0
                )

                required_charge = np.maximum(
                    0.0,
                    floor + return_cost - arr
                )

                headroom = cap - arr

                capacity_ok = (
                    arr_safe
                    & np.isfinite(back_m)
                    & (
                        required_charge
                        <= headroom + 1e-10
                    )
                )

                need_charge = (
                    capacity_ok
                    & (required_charge > 1e-8)
                )

                nocharge_via_dc = (
                    capacity_ok
                    & ~need_charge
                )

                completion = {}

                for tag, available_energy in (
                    ('p10', p10),
                    ('p50', p50),
                    ('p90', p90)
                ):
                    completion[tag] = (
                        capacity_ok
                        & (
                            required_charge
                            <= available_energy + 1e-9
                        )
                    )

                # Match each task to 447 session-median
                # measured charging envelopes, without
                # treating 751 windows as 751 sessions.

                eligible_session_counts = np.zeros(
                    1024, dtype=np.int32
                )

                for ix in np.flatnonzero(capacity_ok):
                    eligible_session_counts[ix] = (
                        len(session_battery)
                        - int(
                            np.searchsorted(
                                session_battery,
                                required_charge[ix] - 1e-9,
                                side='left'
                            )
                        )
                    )

                for split in splits:
                    ids = (
                        np.arange(1024)
                        if split == 'all'
                        else np.flatnonzero(
                            splits_array == split
                        )
                    )

                    key = (
                        rid,
                        cid,
                        profile,
                        round(soc, 6),
                        dwell,
                        split
                    )

                    ref = ref_summary.get(key)

                    if ref is None:
                        raise RuntimeError(
                            'Missing 0.18M split reference'
                        )

                    accepted = int(
                        arr_safe[ids].sum()
                    )

                    if accepted != int(
                        ref[
                            'dc_arrival_reserve_safe_events'
                        ]
                    ):
                        raise RuntimeError(
                            '0.18M DC arrival replay mismatch: '
                            + repr(key)
                        )

                    if int(
                        direct_safe[ids].sum()
                    ) != int(
                        ref[
                            'direct_nocharge_reserve_safe_events'
                        ]
                    ):
                        raise RuntimeError(
                            '0.18L no-charge replay mismatch: '
                            + repr(key)
                        )

                    checked_arrivals += 1

                    vals = required_charge[ids][
                        need_charge[ids]
                    ]

                    results.append({
                        'road_mask_id': rid,
                        'site_mask_id': cid,
                        'profile': profile,
                        'initial_soc_fraction':
                            f'{soc:.6f}',
                        'scene_dwell_min': dwell,
                        'temporal_split': split,
                        'events': len(ids),
                        'dc_topology_opportunities':
                            int(eligible_dc[ids].sum()),
                        'reserve_safe_dc_arrivals':
                            accepted,
                        'return_leg_reachable_with_capacity':
                            int(capacity_ok[ids].sum()),
                        'dc_stops_requiring_charge':
                            int(need_charge[ids].sum()),
                        'dc_stops_not_requiring_charge':
                            int(nocharge_via_dc[ids].sum()),
                        'direct_nocharge_reserve_safe':
                            int(direct_safe[ids].sum()),
                        'one_15min_session_p10_completion':
                            int(completion['p10'][ids].sum()),
                        'one_15min_session_p50_completion':
                            int(completion['p50'][ids].sum()),
                        'one_15min_session_p90_completion':
                            int(completion['p90'][ids].sum()),
                        'direct_or_one_15min_p50_completion':
                            int(
                                (
                                    direct_safe
                                    | completion['p50']
                                )[ids].sum()
                            ),
                        'mean_completion_count_across_447_session_medians':
                            val(
                                float(
                                    eligible_session_counts[ids].sum()
                                ) / len(session_battery)
                            ),
                        'needed_battery_kwh_median_given_charge_required':
                            val(np.median(vals))
                            if len(vals)
                            else '',
                        'accepted_measured_epfl_sessions':
                            len(session_battery),
                        'eta_battery_from_meter_ac_assumed':
                            ETA,
                        'charger_live_compatibility_observed':
                            'NO',
                        'real_emergency_ev_mission_observed':
                            'NO'
                    })

                    eligibility_tests += int(
                        np.count_nonzero(
                            capacity_ok[ids]
                        )
                    )

            print(
                'JOINT_RETURN_AND_EPFL:',
                rid, cid,
                'OPPORTUNITIES:',
                int(eligible_dc.sum()),
                'RETURN_REACHABLE:',
                int(
                    np.isfinite(
                        back_m[eligible_dc]
                    ).sum()
                ),
                flush=True
            )

        del dc_to_station
        gc.collect()

    if (
        len(geometry) != 7 * 33 * 147
        or len(results) != 7 * 17 * 24 * 3
        or checked_arrivals != 8568
    ):
        raise RuntimeError(
            'Output dimensions mismatch'
        )

    # With all DC sources lost, no DC stop is possible.
    # The direct no-charge option can remain feasible.
    for r in results:
        if (
            r['site_mask_id'] == 'L100_R00'
            and (
                r['dc_topology_opportunities'] != 0
                or r['one_15min_session_p50_completion'] != 0
            )
        ):
            raise RuntimeError(
                'Total DC loss control failed'
            )

    for r in results:
        if (
            r['road_mask_id']
            in ('ROAD_0000BP_R00', 'ROAD_0050BP_R00')
            and r['site_mask_id']
            in (
                'L000_R00',
                'L090_R00',
                'L090_R01',
                'L090_R02'
            )
            and r['temporal_split'] == 'all'
            and (
                r['profile'],
                float(r['initial_soc_fraction']),
                r['scene_dwell_min']
            ) in (
                ('scenario_M', .20, 90),
                ('scenario_H', .25, 90)
            )
        ):
            print(
                'FOCUS_COMPLETION:',
                r['road_mask_id'],
                r['site_mask_id'],
                r['profile'],
                'DC_ARRIVAL_SAFE:',
                r['reserve_safe_dc_arrivals'],
                'RETURN_P50_15MIN:',
                r[
                    'one_15min_session_p50_completion'
                ],
                'DIRECT_NOCHARGE:',
                r[
                    'direct_nocharge_reserve_safe'
                ],
                'DIRECT_OR_DC_P50:',
                r[
                    'direct_or_one_15min_p50_completion'
                ],
                flush=True
            )

    session_status = write_csv(
        SESS, session_rows
    )

    geo_status = write_csv(
        GEO, geometry
    )

    result_status = write_csv(
        SUMMARY, results
    )

    report = {
        'stage': '0.18R',
        'status':
            'SEATTLE_EPFL_SESSION_WEIGHTED_15MIN_STOP_AND_DIRECTED_RETURN_AUDITED',
        'upstream_audit_sha256': {
            name: sha(path)
            for name, path in S.items()
        },
        'source_18q_sha256': sha(Q),
        'source_epfl_window_csv_sha256':
            sha(window_path),
        'source_epfl_session_coverage_csv_sha256':
            sha(session_path),
        'source_17r2_sha256': sha(R2),
        'source_road_db_sha256':
            d['l']['road_graph_sha256'],
        'verified_epfl_sessions': 1878,
        'qualified_epfl_sessions':
            len(session_rows),
        'observed_15min_windows': n_windows,
        'session_median_modelled_battery_kwh_eta95': {
            'p10': float(p10),
            'p50': float(p50),
            'p90': float(p90)
        },
        'geometry_return_rows':
            len(geometry),
        'joint_scenario_split_rows':
            len(results),
        'independent_18m_arrival_and_18l_direct_replays':
            checked_arrivals,
        'modelled_capacity_eligibility_test_reuses':
            eligibility_tests,
        'road_return_route_summary':
            road_summary,
        'epfl_session_csv':
            str(SESS.relative_to(ROOT)),
        'epfl_session_sha256':
            sha(SESS),
        'directed_return_csv':
            str(GEO.relative_to(ROOT)),
        'directed_return_sha256':
            sha(GEO),
        'summary_csv':
            str(SUMMARY.relative_to(ROOT)),
        'summary_sha256':
            sha(SUMMARY),
        'scientific_contract': {
            'outbound_route':
                '0.18M nearest available DC after 0.18L station selection',
            'return_route':
                'directed DC to same selected station, recomputed per road mask',
            'energy':
                '30/90-min scene auxiliary plus traction and one measured 15-min EPFL AC session-median envelope times eta=0.95',
            'charging_auxiliary_energy':
                'not modelled; zero additional charging-dwell load assumption',
            'battery_headroom_and_reserve_floor_enforced':
                True,
            'measured_session_median_not_actual_emergency_ev_charge':
                True,
            'charging_availability_connector_compatibility_queueing_uncertainty_not_verified':
                True,
            'charging_further_than_one_window_not_modelled':
                True,
            'selected_nearest_dc_not_necessarily_globally_optimal_for_completion':
                True,
            '447_measured_sessions_selected_by_15min_coverage_not_representative_of_all_1878':
                True,
            'fixed_incident_cohort_not_city_population_estimate':
                True,
            'raw_data_modified':
                False,
            'prior_results_modified':
                False,
            'manuscript_modified':
                False
        }
    }

    audit_status = immutable(
        AUDIT,
        (
            json.dumps(
                report,
                sort_keys=True,
                indent=2,
                ensure_ascii=False
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '\n========== FINAL 0.18R ==========',
        flush=True
    )
    print('STATUS:', report['status'])
    print(
        'QUALIFIED_EPFL_SESSIONS:',
        len(session_rows)
    )
    print(
        'EPFL_WINDOWS_15MIN:',
        n_windows
    )
    print(
        'DIRECTED_RETURN_GEOMETRY_ROWS:',
        len(geometry)
    )
    print(
        'JOINT_ENERGY_SPLIT_ROWS:',
        len(results)
    )
    print(
        'ARRIVAL_AND_DIRECT_CONTROL_REPLAYS:',
        checked_arrivals
    )
    print('SESSION_CSV_STATUS:', session_status)
    print('RETURN_CSV_STATUS:', geo_status)
    print('SUMMARY_CSV_STATUS:', result_status)
    print('AUDIT_STATUS:', audit_status)
    print('SESSION_SHA256:', sha(SESS))
    print('RETURN_SHA256:', sha(GEO))
    print('SUMMARY_SHA256:', sha(SUMMARY))
    print('AUDIT_SHA256:', sha(AUDIT))
    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
