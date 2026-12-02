#!/usr/bin/env python3
"""Stage 0.15D: incident dispatch/return rerouting under road loss."""

import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.sparse.csgraph import dijkstra

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

A13 = T / 'stage13a_london_mission_energy_envelope.json'
A15 = T / 'stage15a_full_london_joint_audit.json'
A15C = T / 'stage15c_soc_sensitivity_audit.json'

GRAPH = ROOT / 'data/processed/roads/london/london_roads.sqlite3'

OUT = T / 'stage15d_dispatch_route_diagnostics.csv'
SUMMARY = T / 'stage15d_dispatch_mission_sensitivity.csv'
AUDIT = T / 'stage15d_dispatch_routes_audit.json'

SCENE_MIN = 30.0
DEADLINE_MIN = 120.0
DETOUR_SPEED_KMH = 30.0

PROFILES = (
    ('scenario_M', 0.15),
    ('scenario_M', 0.20),
    ('scenario_H', 0.20),
    ('scenario_H', 0.25),
)

sys.path.insert(0, str(ROOT / 'src/simulation'))

from stage14e_joint_mission_capacity import (
    road_variants,
    remove_arcs
)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(
            lambda: f.read(1048576), b''
        ):
            h.update(chunk)
    return h.hexdigest()


def rows(path):
    with path.open(
        newline='', encoding='utf-8-sig'
    ) as f:
        yield from csv.DictReader(f)


def checked(meta, path_field, sha_field):
    path = ROOT / meta[path_field]

    if (
        not path.is_file()
        or sha(path) != meta[sha_field]
    ):
        raise ValueError(
            'Provenance mismatch: ' + str(path)
        )

    return path


def write(path, data):
    if not data:
        raise ValueError('Empty result rows')

    tmp = Path(str(path) + '.part')

    try:
        with tmp.open(
            'w',
            newline='',
            encoding='utf-8'
        ) as f:
            w = csv.DictWriter(
                f, fieldnames=list(data[0])
            )
            w.writeheader()
            w.writerows(data)

        tmp.replace(path)

    finally:
        tmp.unlink(missing_ok=True)


def multi_routes(
    graph,
    station_lookup,
    station_names,
    incident_nodes,
    groups,
    label
):
    n = len(incident_nodes)

    outward = np.full(
        n, np.inf, dtype=float
    )
    returning = np.full(
        n, np.inf, dtype=float
    )

    reverse = graph.transpose().tocsr()

    for si, name in enumerate(station_names):
        station = station_lookup[name]

        df = dijkstra(
            graph,
            directed=True,
            indices=station
        )

        dr = dijkstra(
            reverse,
            directed=True,
            indices=station
        )

        indices = groups[name]
        nodes = incident_nodes[indices]

        outward[indices] = df[nodes]
        returning[indices] = dr[nodes]

        if (
            si == 0
            or (si + 1) % 10 == 0
            or si + 1 == len(station_names)
        ):
            print(
                '[LIVE]',
                label,
                'routed',
                str(si + 1) + '/' + str(len(station_names)),
                'stations',
                flush=True
            )

    return outward, returning


def main():
    a = json.loads(
        A13.read_text(encoding='utf-8')
    )
    x = json.loads(
        A15.read_text(encoding='utf-8')
    )
    soc = json.loads(
        A15C.read_text(encoding='utf-8')
    )

    if (
        a.get('status') !=
        'COUNTERFACTUAL_ENERGY_ENVELOPE_COMPUTED'
        or x.get('status') !=
        'FULL_101_STATION_JOINT_COUNTERFACTUAL_STRESS_COMPLETED'
        or soc.get('status') !=
        'FROZEN_ASSIGNMENT_SOC_SWEEP_VERIFIED'
    ):
        raise ValueError(
            'Required input audit incomplete'
        )

    if sha(A15) != soc['stage15a_audit_sha256']:
        raise ValueError(
            'Stage15C/15A audit chain mismatch'
        )

    helper = (
        ROOT / 'src/simulation/'
        'stage14e_joint_mission_capacity.py'
    )

    if sha(helper) != x['source_stage14e_program_sha256']:
        raise ValueError(
            'Road variant helper changed'
        )

    if (
        int(x['station_count']) != 101
        or int(x['verified_2025_pairs']) != 16480
        or int(x['holdout_pairs']) != 3096
    ):
        raise ValueError(
            'Historical cohort changed'
        )

    mission_file = checked(
        a, 'roundtrip_csv', 'roundtrip_csv_sha256'
    )

    sensitivity_file = checked(
        a, 'sensitivity_csv', 'sensitivity_csv_sha256'
    )

    anchors_file = checked(
        x, 'anchors_csv', 'anchors_sha256'
    )

    snaps = T / 'london_2025_incident_road_snap.csv'

    if not snaps.is_file():
        raise FileNotFoundError(snaps)

    missions = list(rows(mission_file))

    if len(missions) != 16480:
        raise ValueError(
            'Mission count mismatch'
        )

    station_names = sorted({
        r['station_name']
        for r in missions
    })

    if len(station_names) != 101:
        raise ValueError(
            'Station count mismatch'
        )

    incident_ids = {
        r['incident_number']
        for r in missions
    }

    if len(incident_ids) != 13328:
        raise ValueError(
            'Incident count mismatch'
        )

    snaps_by_id = {}

    for r in rows(snaps):
        iid = r['incident_number']

        if iid not in incident_ids:
            continue

        if iid in snaps_by_id:
            raise ValueError(
                'Duplicate incident snap: ' + iid
            )

        for flag in (
            'strict_eligible',
            'in_largest_scc',
            'within_150m'
        ):
            if r[flag] != '1':
                raise ValueError(
                    'Incident eligibility changed: ' + iid
                )

        snaps_by_id[iid] = int(
            r['nearest_node_id']
        )

    if set(snaps_by_id) != incident_ids:
        raise ValueError(
            'Missing incident road-node snaps'
        )

    base_out = np.array([
        float(r['outbound_distance_m'])
        for r in missions
    ])

    base_return = np.array([
        float(r['return_distance_m'])
        for r in missions
    ])

    base_roundtrip = np.array([
        float(r['roundtrip_distance_m'])
        for r in missions
    ])

    observed_time = np.array([
        float(r['observed_outbound_travel_s'])
        for r in missions
    ])

    if (
        np.max(np.abs(
            base_out + base_return - base_roundtrip
        )) > 0.05
        or np.min(base_roundtrip) < 0
        or np.min(observed_time) <= 0
    ):
        raise ValueError(
            'Original mission geometry inconsistency'
        )

    splits = np.array([
        r['split'] for r in missions
    ])

    if Counter(splits) != Counter({
        'train': 13384,
        'holdout': 3096
    }):
        raise ValueError(
            'Temporal split changed'
        )

    groups = defaultdict(list)

    for i, r in enumerate(missions):
        groups[r['station_name']].append(i)

    groups = {
        k: np.array(v, dtype=np.int64)
        for k, v in groups.items()
    }

    anchors = []

    for r in rows(anchors_file):
        anchors.append((
            int(r['source_graph_node_index']),
            int(r['target_graph_node_index'])
        ))

    if (
        len(anchors) != 101
        or len(set(anchors)) != 101
    ):
        raise ValueError(
            'Original road anchors changed'
        )

    cases = road_variants(anchors)

    if len(cases) != 5:
        raise ValueError(
            'Road scenario design changed'
        )

    slope = float(
        a['return_time_proxy_slope_s_per_km']
    )

    intercept = float(
        a['return_time_proxy_intercept_s']
    )

    if slope < 0:
        raise ValueError(
            'Negative return-time slope'
        )

    profiles = {
        p['label']: p
        for p in a['profiles']
    }

    if not all(
        name in profiles for name, _ in PROFILES
    ):
        raise ValueError(
            'Vehicle profile missing'
        )

    reference = {}

    for r in rows(sensitivity_file):
        if (
            r['cohort'] not in (
                'train_jan_sep',
                'holdout_oct_dec'
            )
            or int(float(
                r['scene_duration_min_assumed']
            )) != 30
            or int(float(
                r['completion_deadline_min_assumed']
            )) != 120
            or int(float(
                r['pre_event_charger_kw_assumed']
            )) != 0
        ):
            continue

        profile_key = (
            r['profile'],
            round(float(
                r['starting_soc_fraction_assumed']
            ), 2)
        )

        if profile_key not in PROFILES:
            continue

        k = (r['cohort'],) + profile_key

        if k in reference:
            raise ValueError(
                'Duplicate original baseline'
            )

        reference[k] = int(
            r['joint_feasible_pairs']
        )

    if len(reference) != 4:
        raise ValueError(
            'Stage13A must contain four reference cases: '
            'M 15% and H 25% across both temporal cohorts'
        )

    # Stage 13A did not include 20% initial SOC.
    # Reuse the independently audited Stage 15C baseline counts.
    # Validate the Stage 15C CSV against its recorded SHA256.
    soc_csv = checked(
        soc, 'output_csv', 'output_sha256'
    )

    soc20_reference = {}

    for item in rows(soc_csv):
        if (
            item['road_case'] != 'intact'
            or float(item['charger_site_loss']) != 0.0
            or int(item['site_replicate']) != 1
            or int(item['ports_per_site_assumed']) != 1
            or item['measured_source'] != 'EPFL'
            or int(item['power_cap_kw']) != 50
            or item['reserve_policy'] != 'physical_nonnegative'
        ):
            continue

        name = item['vehicle_profile']
        starting_soc = round(
            float(item['evaluated_starting_soc']), 2
        )

        if (name, starting_soc) not in (
            ('scenario_M', 0.20),
            ('scenario_H', 0.20)
        ):
            continue

        for cohort, column in (
            (
                'train_jan_sep',
                'train_no_charge_feasible_pairs'
            ),
            (
                'holdout_oct_dec',
                'holdout_no_charge_feasible_pairs'
            )
        ):
            k = (cohort, name, starting_soc)

            if k in soc20_reference:
                raise ValueError(
                    'Duplicate Stage15C reference: ' + str(k)
                )

            soc20_reference[k] = int(item[column])

    if len(soc20_reference) != 4:
        raise ValueError(
            'Stage15C 20% SOC reference cases incomplete'
        )

    if set(reference).intersection(soc20_reference):
        raise ValueError(
            'Overlapping baseline provenance'
        )

    reference.update(soc20_reference)

    if len(reference) != 8:
        raise ValueError(
            'Combined reference baseline count is not eight'
        )

    print(
        '[LIVE] Baseline references loaded: '
        '4 from Stage13A, 4 from Stage15C',
        flush=True
    )

    sys.path.insert(
        0, str(ROOT / 'src/cities')
    )

    from stage10e_london_incident_pilot import (
        read_db,
        load_graph,
        load_stations
    )

    db = read_db(GRAPH)

    try:
        (
            graph,
            node_index,
            labels,
            largest,
            graph_info
        ) = load_graph(db)

        stations_all = load_stations(
            node_index, labels, largest
        )

    finally:
        db.close()

    station_lookup = {
        r['name']: int(r['index'])
        for r in stations_all.values()
    }

    if not set(station_names).issubset(
        station_lookup
    ):
        raise ValueError(
            'Station missing in road graph'
        )

    incident_nodes = np.array([
        int(
            node_index[
                snaps_by_id[r['incident_number']]
            ]
        )
        for r in missions
    ], dtype=np.int64)

    if any(
        int(labels[n]) != int(largest)
        for n in incident_nodes
    ):
        raise ValueError(
            'Incident outside main road component'
        )

    out0, ret0 = multi_routes(
        graph,
        station_lookup,
        station_names,
        incident_nodes,
        groups,
        'baseline'
    )

    if not np.all(np.isfinite(out0 + ret0)):
        raise ValueError(
            'Original route graph disconnected'
        )

    max_out_err = float(
        np.max(np.abs(out0 - base_out))
    )

    max_ret_err = float(
        np.max(np.abs(ret0 - base_return))
    )

    print(
        '[LIVE] Original route geometry maximum '
        'distance mismatch (metres):',
        max_out_err,
        max_ret_err,
        flush=True
    )

    if max(max_out_err, max_ret_err) > 1.0:
        raise ValueError(
            'Stage13A incident paths do not match '
            'current directed graph. '
            'Geometry audit required.'
        )

    baseline_duration = (
        observed_time
        + intercept
        + slope * base_return / 1000
        + SCENE_MIN * 60
    )

    original_feasible = {}

    for name, soc in PROFILES:
        p = profiles[name]

        required = (
            base_roundtrip / 1000
            * float(p['traction_kwh_per_km'])
            + float(p['scene_aux_kw'])
            * SCENE_MIN / 60
            + float(p['arrival_reserve_fraction'])
            * float(p['battery_kwh'])
        )

        initial = (
            float(p['battery_kwh']) * soc
        )

        original_feasible[(name, soc)] = (
            (baseline_duration <= DEADLINE_MIN * 60 + 1e-7)
            & (initial + 1e-8 >= required)
        )

    for split, cohort in (
        ('train', 'train_jan_sep'),
        ('holdout', 'holdout_oct_dec')
    ):
        for name, soc in PROFILES:
            count = int(np.sum(
                original_feasible[(name, soc)]
                & (splits == split)
            ))

            if count != reference[(cohort, name, soc)]:
                raise ValueError(
                    'Original mission baseline mismatch: '
                    + str((cohort, name, soc, count))
                )

    print(
        '[LIVE] Eight mission baselines reproduced '
        '(4 Stage13A + 4 Stage15C)',
        flush=True
    )

    details = []
    summary = []

    for case_no, (
        road_case,
        fraction,
        rep,
        arcs,
        seed
    ) in enumerate(cases, 1):

        altered, removed = remove_arcs(
            graph, arcs
        )

        if not arcs:
            new_out, new_ret = out0, ret0

        else:
            new_out, new_ret = multi_routes(
                altered,
                station_lookup,
                station_names,
                incident_nodes,
                groups,
                road_case + '_rep' + str(rep)
            )

        reachable = (
            np.isfinite(new_out)
            & np.isfinite(new_ret)
        )

        if np.any(
            reachable
            & (
                (new_out < out0 - 0.03)
                | (new_ret < ret0 - 0.03)
            )
        ):
            raise ValueError(
                'Road loss shortened an incident route'
            )

        delta_out = np.where(
            reachable,
            np.maximum(0, new_out - out0),
            np.nan
        )

        delta_ret = np.where(
            reachable,
            np.maximum(0, new_ret - ret0),
            np.nan
        )

        extra_seconds = (
            delta_out
            / (DETOUR_SPEED_KMH * 1000 / 3600)
            + slope * delta_ret / 1000
        )

        changed_duration = (
            baseline_duration + extra_seconds
        )

        for i, r in enumerate(missions):
            details.append({
                'road_case': road_case,
                'road_replicate': rep,
                'incident_number':
                    r['incident_number'],
                'station_name':
                    r['station_name'],
                'cohort':
                    r['split'],
                'path_reachable_after_loss':
                    int(reachable[i]),
                'original_outbound_m':
                    round(base_out[i], 3),
                'original_return_m':
                    round(base_return[i], 3),
                'extra_outbound_m':
                    round(float(delta_out[i]), 3)
                    if reachable[i] else '',
                'extra_return_m':
                    round(float(delta_ret[i]), 3)
                    if reachable[i] else '',
                'extra_roundtrip_m':
                    round(
                        float(delta_out[i] + delta_ret[i]),
                        3
                    ) if reachable[i] else '',
                'added_time_seconds_assumed':
                    round(float(extra_seconds[i]), 3)
                    if reachable[i] else '',
                'new_mission_time_seconds_assumed':
                    round(float(changed_duration[i]), 3)
                    if reachable[i] else '',
                'real_road_closure_observed': 0
            })

        for split, cohort in (
            ('train', 'train_jan_sep'),
            ('holdout', 'holdout_oct_dec')
        ):
            mask = splits == split

            for name, soc in PROFILES:
                p = profiles[name]

                required = (
                    base_roundtrip / 1000
                    * float(p['traction_kwh_per_km'])
                    + float(p['scene_aux_kw'])
                    * SCENE_MIN / 60
                    + float(p['arrival_reserve_fraction'])
                    * float(p['battery_kwh'])
                )

                new_required = (
                    required
                    + float(p['traction_kwh_per_km'])
                    * (delta_out + delta_ret) / 1000
                )

                initial = (
                    float(p['battery_kwh']) * soc
                )

                feasible = (
                    reachable
                    & (
                        changed_duration
                        <= DEADLINE_MIN * 60 + 1e-7
                    )
                    & (
                        initial + 1e-8
                        >= new_required
                    )
                )

                old = original_feasible[(name, soc)]

                old_n = int(
                    np.sum(mask & old)
                )

                new_n = int(
                    np.sum(mask & feasible)
                )

                if new_n > old_n:
                    raise ValueError(
                        'Road closure unexpectedly improved '
                        'no-charge mission feasibility'
                    )

                valid = reachable & mask

                changed = (
                    valid
                    & (
                        (delta_out + delta_ret) > 10
                    )
                )

                deltas = (
                    delta_out[valid]
                    + delta_ret[valid]
                ) / 1000

                summary.append({
                    'road_case': road_case,
                    'road_replicate': rep,
                    'road_anchor_fraction_removed':
                        fraction,
                    'selected_anchor_arcs':
                        len(arcs),
                    'graph_directed_arcs_removed':
                        removed,
                    'cohort':
                        cohort,
                    'vehicle_profile':
                        name,
                    'starting_soc':
                        soc,
                    'real_station_incident_pairs':
                        int(mask.sum()),
                    'baseline_no_charge_feasible_pairs':
                        old_n,
                    'disrupted_no_charge_feasible_pairs':
                        new_n,
                    'lost_feasible_pairs_due_to_road':
                        old_n - new_n,
                    'disrupted_feasible_fraction':
                        round(new_n / int(mask.sum()), 6),
                    'loss_percentage_points':
                        round(
                            100 * (old_n - new_n)
                            / int(mask.sum()),
                            6
                        ),
                    'newly_unreachable_pairs':
                        int(
                            np.sum(mask & ~reachable)
                        ),
                    'pairs_with_roundtrip_detour_over_10m':
                        int(np.sum(changed)),
                    'median_added_roundtrip_km_on_reachable':
                        round(
                            float(np.median(deltas)), 6
                        ) if len(deltas) else '',
                    'max_added_roundtrip_km_on_reachable':
                        round(
                            float(np.max(deltas)), 6
                        ) if len(deltas) else '',
                    'outbound_extra_time_speed_kmh_assumed':
                        DETOUR_SPEED_KMH,
                    'return_time_proxy_slope_s_per_km':
                        slope,
                    'actual_road_failures_observed': 0
                })

        print(
            '[LIVE] Road variant',
            str(case_no) + '/5',
            'pair rows:', len(details),
            'summaries:', len(summary),
            flush=True
        )

    if (
        len(details) != 82400
        or len(summary) != 40
    ):
        raise ValueError(
            'Unexpected output dimensions'
        )

    for r in summary:
        if (
            r['road_case'] == 'intact'
            and (
                r['lost_feasible_pairs_due_to_road']
                or r['newly_unreachable_pairs']
                or r['pairs_with_roundtrip_detour_over_10m']
            )
        ):
            raise ValueError(
                'Original road baseline failed'
            )

    write(OUT, details)
    write(SUMMARY, summary)

    report = {
        'stage': '0.15D',
        'status':
            'DISPATCH_ROUTE_RECOMPUTATION_VALIDATED',
        'utc':
            datetime.now(timezone.utc).isoformat(),
        'stations': 101,
        'unique_incidents': len(incident_ids),
        'real_station_incident_pairs':
            len(missions),
        'holdout_pairs': 3096,
        'train_pairs': 13384,
        'road_graph_variants': 5,
        'targeted_arcs': 101,
        'pair_diagnostic_rows':
            len(details),
        'mission_feasibility_summary_rows':
            len(summary),
        'baseline_max_outbound_distance_error_m':
            max_out_err,
        'baseline_max_return_distance_error_m':
            max_ret_err,
        'original_no_charge_baseline_checks': 8,
        'detour_outbound_speed_kmh_assumed':
            DETOUR_SPEED_KMH,
        'return_time_proxy_slope_s_per_km':
            slope,
        'source_stage13a_sha256':
            sha(A13),
        'source_stage15a_sha256':
            sha(A15),
        'source_stage15c_sha256':
            sha(A15C),
        'details_csv':
            str(OUT.relative_to(ROOT)),
        'details_sha256':
            sha(OUT),
        'summary_csv':
            str(SUMMARY.relative_to(ROOT)),
        'summary_sha256':
            sha(SUMMARY),
        'caveats': [
            'Observed 2025 outbound times retained '
            'as baseline; added travel time modeled.',
            'Return travel time is a proxy.',
            'Road link removals are hypothetical.',
            'Only no-precharge mission feasibility '
            'is evaluated in this stage.',
            'Charger queues and gains are not '
            'recoupled in this stage.',
            'Vehicle batteries and SOC are assumed.',
            'Real outage or mission success not observed.'
        ],
        'original_road_graph_modified': False,
        'raw_sources_modified': False,
        'manuscript_modified': False
    }

    tmp = Path(str(AUDIT) + '.part')

    tmp.write_text(
        json.dumps(
            report,
            indent=2,
            ensure_ascii=False
        ) + '\n',
        encoding='utf-8'
    )

    tmp.replace(AUDIT)


if __name__ == '__main__':
    main()
