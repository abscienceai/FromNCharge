#!/usr/bin/env python3
"""Stage 0.15C: Initial SOC sensitivity using frozen charging assignments."""

import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

P13 = T / 'stage13a_london_mission_energy_envelope.json'
P13B = T / 'stage13b_empirical_charging_envelopes.json'
P14B = T / 'stage14b_london_capacity_audit.json'
P15A = T / 'stage15a_full_london_joint_audit.json'
P15B = T / 'stage15b_factorial_audit.json'

GRAPH = ROOT / 'data/processed/roads/london/london_roads.sqlite3'

OUT = T / 'stage15c_frozen_assignment_soc_sweep.csv'
AUDIT = T / 'stage15c_soc_sensitivity_audit.json'

SOCS = (0.10, 0.15, 0.20, 0.25, 0.30, 0.50)
VEHICLES = (('scenario_M', 0.15), ('scenario_H', 0.25))
CHARGE_SOURCES = ('EPFL', 'KIT')
CAPS = (11, 50)
POLICIES = ('physical_nonnegative', 'reserve_at_every_leg')
PORTS = (1, 2)
EPS = 1e-8

sys.path.insert(0, str(ROOT / 'src/simulation'))

from stage14e_joint_mission_capacity import (
    remove_arcs,
    reroute,
    site_masks,
    slot_matrix,
    gains_by_site,
    energy_aware_assignment
)


def sha(path):
    h = hashlib.sha256()

    with path.open('rb') as f:
        for chunk in iter(
            lambda: f.read(1 << 20), b''
        ):
            h.update(chunk)

    return h.hexdigest()


def trusted(meta, filename, checksum):
    path = ROOT / meta[filename]

    if (
        not path.is_file()
        or sha(path) != meta[checksum]
    ):
        raise ValueError(
            'SHA256 mismatch: ' + str(path)
        )

    return path


def read_csv(path):
    with path.open(
        newline='',
        encoding='utf-8-sig'
    ) as f:
        yield from csv.DictReader(f)


def save_csv(path, values):
    if not values:
        raise ValueError('Empty results')

    tmp = Path(str(path) + '.part')

    try:
        with tmp.open(
            'w',
            newline='',
            encoding='utf-8'
        ) as f:
            writer = csv.DictWriter(
                f,
                fieldnames=list(values[0])
            )
            writer.writeheader()
            writer.writerows(values)

        tmp.replace(path)

    finally:
        tmp.unlink(missing_ok=True)


def load_sources():
    a, b, d, e, f = [
        json.loads(
            p.read_text(encoding='utf-8')
        )
        for p in (
            P13, P13B, P14B, P15A, P15B
        )
    ]

    if (
        a['status'] !=
        'COUNTERFACTUAL_ENERGY_ENVELOPE_COMPUTED'
        or e['status'] !=
        'FULL_101_STATION_JOINT_COUNTERFACTUAL_STRESS_COMPLETED'
        or f['status'] !=
        'PAIRED_FACTORIAL_EFFECT_AUDIT_COMPLETED'
    ):
        raise ValueError(
            'Required input audit incomplete'
        )

    if sha(P15A) != f['verified_source_stage15a_sha256']:
        raise ValueError(
            'Stage 15A to 15B audit chain mismatch'
        )

    if (
        int(e['station_count']) != 101
        or int(e['verified_2025_pairs']) != 16480
        or int(e['train_pairs']) != 13384
        or int(e['holdout_pairs']) != 3096
        or int(e['scenario_rows']) != 640
    ):
        raise ValueError(
            'Input mission cohort differs'
        )

    if abs(
        float(b['assumed_charge_efficiency']) - 0.9
    ) > 1e-12:
        raise ValueError(
            'AC efficiency assumption changed'
        )

    helper = (
        ROOT / 'src/simulation/'
        'stage14e_joint_mission_capacity.py'
    )

    if sha(helper) != e['source_stage14e_program_sha256']:
        raise ValueError(
            'Stage 14E computational helpers changed'
        )

    matrix = trusted(
        d,
        'station_site_matrix_file',
        'station_site_matrix_sha256'
    )

    routes = trusted(
        a,
        'roundtrip_csv',
        'roundtrip_csv_sha256'
    )

    measured = trusted(
        b,
        'windows_csv',
        'windows_csv_sha256'
    )

    anchors = trusted(
        e,
        'anchors_csv',
        'anchors_sha256'
    )

    original = trusted(
        e,
        'results_csv',
        'results_sha256'
    )

    by_station = defaultdict(list)

    for row in read_csv(matrix):
        by_station[
            row['station_name']
        ].append((
            int(row['charger_road_node_osm_id']),
            float(row['station_to_site_km']) * 1000,
            float(row['site_to_station_km']) * 1000
        ))

    names = sorted(by_station)

    if len(names) != 101:
        raise ValueError(
            'Expected 101 stations'
        )

    sites_osm = [
        x[0]
        for x in by_station[names[0]]
    ]

    if (
        len(sites_osm) != 357
        or len(set(sites_osm)) != 357
    ):
        raise ValueError(
            'Expected 357 site proxies'
        )

    if any(
        [x[0] for x in by_station[name]] != sites_osm
        for name in names
    ):
        raise ValueError(
            'Inconsistent site ordering'
        )

    ref_out = np.asarray([
        [x[1] for x in by_station[name]]
        for name in names
    ])

    ref_back = np.asarray([
        [x[2] for x in by_station[name]]
        for name in names
    ])

    anchor_rows = list(read_csv(anchors))

    if len(anchor_rows) != 101:
        raise ValueError(
            'Expected 101 targeted arcs'
        )

    edges = [
        (
            int(x['source_graph_node_index']),
            int(x['target_graph_node_index'])
        )
        for x in anchor_rows
    ]

    if len(set(edges)) != 101:
        raise ValueError(
            'Targeted road arc set changed'
        )

    profiles = {
        p['label']: p
        for p in a['profiles']
    }

    if not all(
        name in profiles
        for name, _ in VEHICLES
    ):
        raise ValueError(
            'Missing vehicle profile'
        )

    energy_values = defaultdict(list)
    seen_sessions = set()

    for row in read_csv(measured):
        source = row['source']

        name = {
            'EPFL_DC_AC_INPUT': 'EPFL',
            'KIT_LF_AC_PHASE_POWER': 'KIT'
        }.get(source)

        if name is None:
            raise ValueError(
                'Unexpected measurement source'
            )

        session = (
            source, row['session_key']
        )

        if session in seen_sessions:
            raise ValueError(
                'Duplicate measured session'
            )

        seen_sessions.add(session)

        e11 = float(
            row['observed_ac_kwh_cap_11kw']
        )

        e50 = float(
            row['observed_ac_kwh_cap_50kw']
        )

        if not (
            0 <= e11 <= e50 + 1e-7
            and e11 <= 2.75001
            and e50 <= 12.50001
        ):
            raise ValueError(
                'Measured energy cap bounds invalid'
            )

        energy_values[(name, 11)].append(e11)
        energy_values[(name, 50)].append(e50)

    if (
        len(energy_values[('EPFL', 50)]) != 1650
        or len(energy_values[('KIT', 50)]) != 18
    ):
        raise ValueError(
            'Measured session population changed'
        )

    medians = {
        k: float(np.median(v))
        for k, v in energy_values.items()
    }

    for source in CHARGE_SOURCES:
        if abs(
            medians[(source, 50)]
            - e['measured_charge_sources'][source]
        ) > 1e-5:
            raise ValueError(
                'Stage 15A energy median mismatch'
            )

    missions = defaultdict(list)
    split_count = Counter()

    for row in read_csv(routes):
        name = row['station_name']

        if name not in by_station:
            raise ValueError(
                'Unknown mission station'
            )

        split = row['split']

        if split not in ('train', 'holdout'):
            raise ValueError(
                'Unexpected mission split'
            )

        split_count[split] += 1

        missions[name].append((
            split,
            float(
                row['roundtrip_distance_m']
            ) / 1000,
            float(
                row['return_distance_m']
            ) / 1000,
            float(
                row['observed_outbound_travel_s']
            )
        ))

    if split_count != Counter({
        'train': 13384,
        'holdout': 3096
    }):
        raise ValueError(
            'Mission split changed'
        )

    original_lookup = {}

    for row in read_csv(original):
        road = row['road_case']

        loss = round(
            float(row['charger_site_loss']), 2
        )

        if (
            road not in (
                'intact', 'all_anchor_arcs'
            )
            or loss not in (0.0, 0.9)
        ):
            continue

        k = (
            road,
            loss,
            int(row['site_replicate']),
            int(row['ports_per_site_assumed']),
            row['vehicle_profile'],
            float(row['starting_soc']),
            row['measured_source'],
            row['reserve_policy']
        )

        if k in original_lookup:
            raise ValueError(
                'Duplicate Stage 15A reference'
            )

        original_lookup[k] = (
            int(row['train_gain_mission_pairs']),
            int(
                row[
                    'holdout_gain_on_fixed_train_assignment'
                ]
            ),
            int(
                row[
                    'train_optimized_useful_charging_stations'
                ]
            ),
            int(row['holdout_feasible_pairs']),
            int(row['site_seed'])
        )

    if len(original_lookup) != 128:
        raise ValueError(
            'Expected 128 reference cells'
        )

    return (
        a,
        e,
        names,
        sites_osm,
        ref_out,
        ref_back,
        edges,
        profiles,
        medians,
        missions,
        original_lookup
    )


def thresholds(
    a, names, missions, profiles
):
    result = {}

    for profile_name, _ in VEHICLES:
        profile = profiles[profile_name]

        battery = float(
            profile['battery_kwh']
        )

        traction = float(
            profile['traction_kwh_per_km']
        )

        auxiliary = float(
            profile['scene_aux_kw']
        )

        reserve = (
            battery
            * float(
                profile['arrival_reserve_fraction']
            )
        )

        for cohort in (
            'train_jan_sep',
            'holdout_oct_dec'
        ):
            split = (
                'train'
                if cohort == 'train_jan_sep'
                else 'holdout'
            )

            grouped = []
            denominator = 0

            for name in names:
                required = []

                for (
                    record_split,
                    km,
                    return_km,
                    outbound_s
                ) in missions[name]:

                    if record_split != split:
                        continue

                    denominator += 1

                    task_minutes = (
                        outbound_s
                        + float(
                            a['return_time_proxy_intercept_s']
                        )
                        + float(
                            a['return_time_proxy_slope_s_per_km']
                        ) * return_km
                    ) / 60.0 + 30.0

                    if task_minutes <= 120.0 + EPS:
                        required.append(
                            km * traction
                            + auxiliary * 30.0 / 60.0
                            + reserve
                        )

                grouped.append(
                    np.sort(
                        np.asarray(
                            required, dtype=float
                        )
                    )
                )

            expected_n = (
                13384
                if split == 'train'
                else 3096
            )

            if denominator != expected_n:
                raise ValueError(
                    'Temporal cohort size mismatch'
                )

            for soc in SOCS:
                initial = battery * soc

                base = np.asarray([
                    np.searchsorted(
                        values,
                        initial + EPS,
                        side='right'
                    )
                    for values in grouped
                ], dtype=np.int32)

                result[
                    (cohort, profile_name, soc)
                ] = {
                    'thresholds': grouped,
                    'baseline': base,
                    'total_tasks': denominator
                }

    return result


def main():
    (
        a,
        a15,
        names,
        sites_osm,
        ref_out,
        ref_back,
        target_edges,
        profiles,
        medians,
        missions,
        originals
    ) = load_sources()

    task_sets = thresholds(
        a, names, missions, profiles
    )

    for profile, ref_soc in VEHICLES:
        expected = {
            'scenario_M': 0,
            'scenario_H': 2467
        }[profile]

        base = int(
            task_sets[
                (
                    'holdout_oct_dec',
                    profile,
                    ref_soc
                )
            ]['baseline'].sum()
        )

        if base != expected:
            raise ValueError(
                'Stage 15A baseline mismatch'
            )

    sys.path.insert(
        0,
        str(ROOT / 'src/cities')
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
            info
        ) = load_graph(db)

        station_records = load_stations(
            node_index, labels, largest
        )

    finally:
        db.close()

    lookup = {
        x['name']: int(x['index'])
        for x in station_records.values()
    }

    if not set(names).issubset(lookup):
        raise ValueError(
            'Missing station graph nodes'
        )

    stations = [
        lookup[n]
        for n in names
    ]

    sites = [
        int(node_index[osm])
        for osm in sites_osm
    ]

    if any(
        int(labels[idx]) != int(largest)
        for idx in stations + sites
    ):
        raise ValueError(
            'Graph SCC mismatch'
        )

    o0, r0 = reroute(
        graph, stations, sites
    )

    matrix_error = max(
        float(
            np.max(
                np.abs(o0 - ref_out)
            )
        ),
        float(
            np.max(
                np.abs(r0 - ref_back)
            )
        )
    )

    if matrix_error > 0.02:
        raise ValueError(
            'Stage 14B road matrix mismatch'
        )

    print(
        '[LIVE] 101 stations, 357 site proxies, '
        'original route matrix verified',
        flush=True
    )

    masks = [
        x for x in site_masks()
        if x[0] in (0.0, 0.9)
    ]

    if len(masks) != 4:
        raise ValueError(
            'Paired site mask count mismatch'
        )

    outputs = []
    reference_checks = 0

    for road_name, links in (
        ('intact', []),
        ('all_anchor_arcs', target_edges)
    ):
        altered, removed = remove_arcs(
            graph, links
        )

        if links:
            outward, returning = reroute(
                altered, stations, sites
            )
        else:
            outward, returning = o0, r0

        if (
            np.any(outward + 0.03 < o0)
            or np.any(returning + 0.03 < r0)
        ):
            raise ValueError(
                'Road loss shortened a route'
            )

        for (
            loss,
            loss_rep,
            mask_seed,
            keep
        ) in masks:

            surviving = np.flatnonzero(
                keep
            )

            slot_cache = {
                ports: slot_matrix(
                    outward,
                    returning,
                    surviving,
                    ports
                )
                for ports in PORTS
            }

            for profile, reference_soc in VEHICLES:
                for source in CHARGE_SOURCES:
                    for cap in CAPS:
                        ac = medians[
                            (source, cap)
                        ]

                        for policy in POLICIES:
                            reference_train = task_sets[
                                (
                                    'train_jan_sep',
                                    profile,
                                    reference_soc
                                )
                            ]

                            fixed_train_gains = (
                                gains_by_site(
                                    reference_train,
                                    profiles[profile],
                                    reference_soc,
                                    ac,
                                    outward,
                                    returning,
                                    policy
                                )
                            )

                            for ports in PORTS:
                                (
                                    valid,
                                    finish,
                                    slot_sites
                                ) = slot_cache[ports]

                                (
                                    assigned,
                                    assigned_count,
                                    train_gain,
                                    potential_count,
                                    median_finish
                                ) = energy_aware_assignment(
                                    valid,
                                    finish,
                                    slot_sites,
                                    fixed_train_gains
                                )

                                idx = np.flatnonzero(
                                    assigned >= 0
                                )

                                frozen_sites = assigned[
                                    idx
                                ]

                                for soc in SOCS:
                                    train_data = task_sets[
                                        (
                                            'train_jan_sep',
                                            profile,
                                            soc
                                        )
                                    ]

                                    holdout_data = task_sets[
                                        (
                                            'holdout_oct_dec',
                                            profile,
                                            soc
                                        )
                                    ]

                                    train_gains = gains_by_site(
                                        train_data,
                                        profiles[profile],
                                        soc,
                                        ac,
                                        outward,
                                        returning,
                                        policy
                                    )

                                    test_gains = gains_by_site(
                                        holdout_data,
                                        profiles[profile],
                                        soc,
                                        ac,
                                        outward,
                                        returning,
                                        policy
                                    )

                                    t_gain = int(
                                        train_gains[
                                            idx,
                                            frozen_sites
                                        ].sum()
                                    )

                                    h_gain = int(
                                        test_gains[
                                            idx,
                                            frozen_sites
                                        ].sum()
                                    )

                                    t_base = int(
                                        train_data[
                                            'baseline'
                                        ].sum()
                                    )

                                    h_base = int(
                                        holdout_data[
                                            'baseline'
                                        ].sum()
                                    )

                                    train_n = int(
                                        train_data[
                                            'total_tasks'
                                        ]
                                    )

                                    holdout_n = int(
                                        holdout_data[
                                            'total_tasks'
                                        ]
                                    )

                                    t_feasible = (
                                        t_base + t_gain
                                    )

                                    h_feasible = (
                                        h_base + h_gain
                                    )

                                    if not (
                                        0 <= t_feasible <= train_n
                                        and 0 <= h_feasible <= holdout_n
                                    ):
                                        raise ValueError(
                                            'SOC feasibility count invalid'
                                        )

                                    if (
                                        soc == reference_soc
                                        and cap == 50
                                    ):
                                        old = originals[(
                                            road_name,
                                            loss,
                                            loss_rep,
                                            ports,
                                            profile,
                                            soc,
                                            source,
                                            policy
                                        )]

                                        current = (
                                            t_gain,
                                            h_gain,
                                            assigned_count,
                                            h_feasible,
                                            mask_seed
                                        )

                                        if current != old:
                                            raise ValueError(
                                                'Stage 15A reproduction failed: '
                                                + str((
                                                    road_name,
                                                    loss,
                                                    loss_rep,
                                                    ports,
                                                    profile,
                                                    soc,
                                                    source,
                                                    policy
                                                ))
                                                + ' observed: '
                                                + str(current)
                                                + ' expected: '
                                                + str(old)
                                            )

                                        reference_checks += 1

                                    outputs.append({
                                        'road_case': road_name,
                                        'directed_arcs_removed':
                                            removed,
                                        'charger_site_loss': loss,
                                        'site_replicate': loss_rep,
                                        'site_seed': mask_seed,
                                        'surviving_site_proxies':
                                            len(surviving),
                                        'ports_per_site_assumed':
                                            ports,
                                        'vehicle_profile': profile,
                                        'reference_soc_used_to_fit_assignment':
                                            reference_soc,
                                        'evaluated_starting_soc':
                                            soc,
                                        'measured_source': source,
                                        'power_cap_kw': cap,
                                        'median_observed_ac_15min_kwh':
                                            round(ac, 6),
                                        'reserve_policy': policy,
                                        'reference_soc_train_selected_stations':
                                            assigned_count,
                                        'reference_soc_train_gain_pairs':
                                            train_gain,
                                        'train_pairs':
                                            train_n,
                                        'train_no_charge_feasible_pairs':
                                            t_base,
                                        'train_feasible_pairs_frozen_assignment':
                                            t_feasible,
                                        'holdout_pairs':
                                            holdout_n,
                                        'holdout_no_charge_feasible_pairs':
                                            h_base,
                                        'holdout_gain_pairs_frozen_assignment':
                                            h_gain,
                                        'holdout_feasible_pairs_frozen_assignment':
                                            h_feasible,
                                        'holdout_no_charge_fraction':
                                            round(
                                                h_base / holdout_n,
                                                6
                                            ),
                                        'holdout_feasible_fraction':
                                            round(
                                                h_feasible / holdout_n,
                                                6
                                            ),
                                        'holdout_gain_pp':
                                            round(
                                                100 * h_gain / holdout_n,
                                                6
                                            ),
                                        'assignment_reoptimized_at_test_soc':
                                            0,
                                        'holdout_outcomes_used_for_assignment':
                                            0
                                    })

            print(
                '[LIVE]',
                road_name,
                'site loss:', loss,
                'rep:', loss_rep,
                'rows:', len(outputs),
                flush=True
            )

    if (
        len(outputs) != 1536
        or reference_checks != 128
    ):
        raise ValueError(
            'Unexpected result dimensions: '
            + str(len(outputs))
            + ' rows, '
            + str(reference_checks)
            + ' exact checks'
        )

    grouped = defaultdict(list)

    for row in outputs:
        k = tuple(
            row[x]
            for x in (
                'road_case',
                'charger_site_loss',
                'site_replicate',
                'ports_per_site_assumed',
                'vehicle_profile',
                'measured_source',
                'power_cap_kw',
                'reserve_policy'
            )
        )

        grouped[k].append(row)

    if len(grouped) != 256:
        raise ValueError(
            'Unexpected number of SOC curves'
        )

    monotonic_failures = []

    for k, values in grouped.items():
        ordered = sorted(
            values,
            key=lambda x:
                x['evaluated_starting_soc']
        )

        counts = [
            x['holdout_feasible_pairs_frozen_assignment']
            for x in ordered
        ]

        if any(
            counts[i] > counts[i + 1]
            for i in range(len(counts) - 1)
        ):
            monotonic_failures.append(
                (k, counts)
            )

    if monotonic_failures:
        raise ValueError(
            'Frozen-assignment SOC monotonicity failed: '
            + str(monotonic_failures[:2])
        )

    save_csv(OUT, outputs)

    audit = {
        'stage': '0.15C',
        'status':
            'FROZEN_ASSIGNMENT_SOC_SWEEP_VERIFIED',
        'created_utc':
            datetime.now(
                timezone.utc
            ).isoformat(),
        'stations': 101,
        'train_pairs': 13384,
        'holdout_pairs': 3096,
        'soc_values': list(SOCS),
        'vehicle_reference_socs': {
            k: v for k, v in VEHICLES
        },
        'measured_sources': {
            f'{source}_{cap}kW':
                medians[(source, cap)]
            for source in CHARGE_SOURCES
            for cap in CAPS
        },
        'power_caps_kw': list(CAPS),
        'road_cases': [
            'intact',
            'all_anchor_arcs'
        ],
        'site_loss_fractions': [
            0, 0.9
        ],
        'ports_assumed': list(PORTS),
        'reserve_policies':
            list(POLICIES),
        'scenario_rows':
            len(outputs),
        'soc_curve_groups':
            len(grouped),
        'holdout_soc_monotonicity_violations':
            len(monotonic_failures),
        'stage15a_exact_reproduction_checks':
            reference_checks,
        'original_graph_matrix_max_abs_error_m':
            matrix_error,
        'assignment_policy':
            'Fit on Jan-Sep at reference SOC; '
            'freeze assignments for all SOC values '
            'and Oct-Dec holdout evaluation.',
        'stage15a_audit_sha256':
            sha(P15A),
        'stage15b_audit_sha256':
            sha(P15B),
        'output_csv':
            str(OUT.relative_to(ROOT)),
        'output_sha256':
            sha(OUT),
        'limitations': [
            '2025 incidents and unverified 2026 charger locations.',
            'Vehicle battery capacities and SOC are hypothetical.',
            'Measured charging data are from non-emergency EVs.',
            'SOC-specific charging assignments are not reoptimized.',
            'Road losses affect charger access, not incident routes.',
            'Charging appointments, travel speed and ports are assumed.',
            'No real road, charger or power-grid outages are observed.',
            'Repeated station-incident pairs are not independent vehicles.'
        ],
        'raw_sources_modified': False,
        'old_results_modified': False,
        'manuscript_modified': False
    }

    temp = Path(
        str(AUDIT) + '.part'
    )

    temp.write_text(
        json.dumps(
            audit,
            indent=2,
            ensure_ascii=False
        ) + '\n',
        encoding='utf-8'
    )

    temp.replace(AUDIT)

    print(
        '[LIVE] Complete:',
        len(outputs),
        'results;',
        len(grouped),
        'SOC curves;',
        'Stage15A exact checks:',
        reference_checks,
        flush=True
    )


if __name__ == '__main__':
    main()
