#!/usr/bin/env python3
"""0.16A: Road anchor and charger loss mask sensitivity."""

import csv
import json
import hashlib
import sys
from pathlib import Path
from collections import Counter, defaultdict
from statistics import median
from datetime import datetime, timezone

import numpy as np
from scipy.sparse.csgraph import dijkstra

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'
GRAPH = ROOT / 'data/processed/roads/london/london_roads.sqlite3'

P15A = T / 'stage15a_full_london_joint_audit.json'
P15D = T / 'stage15d_dispatch_routes_audit.json'
P15G = T / 'stage15g_assignment_optimality_audit.json'
P15H = T / 'stage15h_station_cluster_audit.json'
P15I = T / 'stage15i_incident_dependence_audit.json'

ARC_OUT = T / 'stage16a_alternative_corridor_arcs.csv'
MASK_OUT = T / 'stage16a_site_mask_manifest.csv'
RESULTS = T / 'stage16a_anchor_mask_sensitivity.csv'
SUMMARY = T / 'stage16a_paired_road_effects.csv'
AUDIT = T / 'stage16a_anchor_mask_audit.json'

sys.path.insert(0, str(ROOT / 'src/simulation'))

from stage15a_full_london_joint import verify_load, read_csv, sha
from stage14e_joint_mission_capacity import (
    build_thresholds, gains_by_site, slot_matrix,
    remove_arcs, site_masks, reroute
)
from stage15d_dispatch_routes import multi_routes
from stage15e_joint_dispatch_charge import (
    mission_tables, read_dispatch, disrupted_thresholds
)
from stage15g_strict_assignment_audit import strict_assignment
from stage14d_joint_road_site import anchor_path

PROFILES = (
    ('scenario_M', 0.15),
    ('scenario_H', 0.25)
)

FRACTIONS = (
    ('corridor_q25', 0.25, 2611),
    ('corridor_q50', 0.50, 2612),
    ('corridor_q75', 0.75, 2613),
    ('corridor_q50_repeat', 0.50, 2614)
)


def verified(meta, field, hashfield):
    p = ROOT / meta[field]

    if not p.exists() or sha(p) != meta[hashfield]:
        raise ValueError('SHA256 mismatch: ' + str(p))

    return p


def save(path, records):
    if not records:
        raise ValueError('Empty output')

    tmp = path.with_name(path.name + '.part')

    try:
        with tmp.open('w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(
                f, fieldnames=list(records[0])
            )
            writer.writeheader()
            writer.writerows(records)

        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def arc_norm(edge):
    return tuple(sorted(map(int, edge)))


def make_alternatives(
    graph, names, stations, sites, outward, returning, original
):
    banned = {
        arc_norm(edge) for edge in original.values()
    }

    candidates = {}

    for i, name in enumerate(names):
        distances, predecessors = dijkstra(
            graph,
            indices=stations[i],
            directed=True,
            return_predecessors=True
        )

        if np.max(
            np.abs(distances[sites] - outward[i])
        ) > 0.02:
            raise ValueError('Path mismatch: ' + name)

        options = {}

        nearest = np.argsort(
            outward[i] + returning[i]
        )[:12]

        for rank, j in enumerate(nearest):
            target = sites[int(j)]

            if target == stations[i]:
                continue

            path = anchor_path(
                predecessors,
                stations[i],
                target
            )

            segments = len(path) - 1

            for pos in range(segments):
                edge = (
                    int(path[pos]),
                    int(path[pos + 1])
                )

                normalized = arc_norm(edge)

                if normalized in banned or normalized in options:
                    continue

                options[normalized] = (
                    edge,
                    float((pos + 0.5) / segments),
                    rank
                )

        if not options:
            raise ValueError(
                'No alternative corridor at ' + name
            )

        candidates[name] = list(options.values())

        if i in (0, 24, 49, 74, 100):
            print(
                '[LIVE] Candidate corridors:',
                i + 1, '/101',
                flush=True
            )

    variants = []
    records = []
    used_sets = set()

    for label, quantile, seed in FRACTIONS:
        rng = np.random.default_rng(seed)
        assigned = {}
        occupied = set()

        order = sorted(
            names,
            key=lambda name: (
                len(candidates[name]), name
            )
        )

        for name in order:
            options = sorted(
                candidates[name],
                key=lambda x: (
                    abs(x[1] - quantile) * 100
                    + x[2] * 1.5
                    + rng.random() * 0.75
                )
            )

            choice = next(
                (
                    option for option in options
                    if arc_norm(option[0]) not in occupied
                ),
                None
            )

            if choice is None:
                raise ValueError(
                    'Insufficient unique corridor arcs: ' + name
                )

            assigned[name] = choice
            occupied.add(arc_norm(choice[0]))

        edges = [
            assigned[name][0] for name in names
        ]

        normalized = frozenset(
            arc_norm(edge) for edge in edges
        )

        if (
            len(edges) != 101
            or len(normalized) != 101
            or normalized & banned
            or normalized in used_sets
        ):
            raise ValueError(
                'Alternative road selection invalid: ' + label
            )

        used_sets.add(normalized)
        variants.append((label, edges, seed))

        for name in names:
            edge, position, rank = assigned[name]

            records.append({
                'road_variant': label,
                'station_name': name,
                'from_graph_node': edge[0],
                'to_graph_node': edge[1],
                'path_position_fraction': round(position, 6),
                'charger_candidate_rank_zero_based': rank,
                'selection_quantile_target': quantile,
                'seed': seed,
                'observed_road_failure': 0
            })

        print(
            '[LIVE] Built alternative:',
            label,
            'ARCS:', len(edges),
            'MEDIAN_PATH_POSITION:',
            round(
                median(x[1] for x in assigned.values()), 3
            ),
            flush=True
        )

    return variants, records


def extended_masks():
    original = list(site_masks())

    if len(original) != 8:
        raise ValueError(
            'Original site loss masks changed'
        )

    records = []
    seen = set()
    counts = Counter()

    for loss, rep, seed, keep in original:
        loss = round(float(loss), 2)
        keep = np.asarray(keep, dtype=bool)

        if keep.shape != (357,):
            raise ValueError('Wrong mask dimensions')

        key = (loss, int(rep))

        if key in seen:
            raise ValueError('Duplicate original mask')

        seen.add(key)
        counts[loss] += 1

        records.append((
            loss,
            int(rep),
            int(seed),
            keep.copy(),
            'original_15A'
        ))

    if counts != Counter({
        0.0: 1,
        0.5: 3,
        0.9: 3,
        1.0: 1
    }):
        raise ValueError(
            'Original loss mask groups changed'
        )

    for rep in range(4, 13):
        seed = 2026111000 + rep

        permutation = np.random.default_rng(
            seed
        ).permutation(357)

        for loss in (0.5, 0.9):
            keep = np.ones(357, dtype=bool)

            n_drop = int(round(loss * 357))
            keep[permutation[:n_drop]] = False

            key = (loss, rep)

            if key in seen:
                raise ValueError('Duplicate extended mask')

            seen.add(key)

            records.append((
                loss,
                rep,
                seed,
                keep,
                'new_nesting'
            ))

    if len(records) != 26:
        raise ValueError('Expected 26 masks')

    records.sort(key=lambda x: (x[0], x[1]))

    manifest = []

    for loss, rep, seed, keep, provenance in records:
        manifest.append({
            'loss_fraction': loss,
            'replicate': rep,
            'random_seed': seed,
            'retained_site_proxies': int(keep.sum()),
            'mask_sha256': hashlib.sha256(
                keep.tobytes()
            ).hexdigest(),
            'mask_provenance': provenance,
            'observed_site_outage': 0
        })

    return records, manifest


def incident_details(
    graph,
    station_lookup,
    names,
    incident_nodes,
    station_groups,
    source_rows,
    base_out,
    base_return,
    label
):
    new_out, new_return = multi_routes(
        graph,
        station_lookup,
        names,
        incident_nodes,
        station_groups,
        label
    )

    reachable = (
        np.isfinite(new_out)
        & np.isfinite(new_return)
    )

    if np.any(
        reachable
        & (
            (new_out < base_out - 0.03)
            | (new_return < base_return - 0.03)
        )
    ):
        raise ValueError(
            'Closing a road shortened an incident route'
        )

    a = json.loads(
        (T / 'stage13a_london_mission_energy_envelope.json')
        .read_text(encoding='utf-8')
    )

    intercept = float(
        a['return_time_proxy_intercept_s']
    )
    slope = float(
        a['return_time_proxy_slope_s_per_km']
    )

    result = {}

    for i, row in enumerate(source_rows):
        key = (
            row['station_name'],
            row['incident_number']
        )

        active = bool(reachable[i])

        if active:
            delta_out = max(
                0.0,
                float(new_out[i] - base_out[i])
            )
            delta_return = max(
                0.0,
                float(new_return[i] - base_return[i])
            )

            extra_distance = delta_out + delta_return

            original_duration = (
                float(row['observed_outbound_travel_s'])
                + intercept
                + slope
                * float(row['return_distance_m']) / 1000
                + 1800.0
            )

            added_time = (
                delta_out / (30 * 1000 / 3600)
                + slope * delta_return / 1000
            )

            new_duration = round(
                original_duration + added_time, 3
            )
            extra_distance = round(extra_distance, 3)

        else:
            new_duration = float('inf')
            extra_distance = float('inf')

        if key in result:
            raise ValueError(
                'Duplicate station-incident pair'
            )

        result[key] = (
            row['split'],
            active,
            new_duration,
            extra_distance
        )

    if len(result) != 16480:
        raise ValueError(
            'Incomplete incident routing result'
        )

    detoured = int(np.sum(
        reachable
        & (
            (
                new_out - base_out
                + new_return - base_return
            ) > 10
        )
    ))

    return (
        result,
        int(np.sum(~reachable)),
        detoured
    )


def gain_sum(gains, assigned):
    idx = np.flatnonzero(assigned >= 0)

    return int(
        gains[idx, assigned[idx]].sum()
    )


def original_index(meta):
    index = {}

    p = verified(
        meta,
        'output_csv',
        'output_sha256'
    )

    for r in read_csv(p):
        key = (
            r['road_case'],
            int(r['road_replicate']),
            round(float(r['site_loss_fraction']), 2),
            int(r['site_replicate']),
            int(r['ports_per_site']),
            r['vehicle_profile'],
            round(float(r['initial_soc_assumed']), 2),
            r['measured_source'],
            r['reserve_policy']
        )

        if key in index:
            raise ValueError(
                'Duplicate Stage15G reference'
            )

        index[key] = r

    if len(index) != 640:
        raise ValueError(
            'Stage15G scenario grid incomplete'
        )

    return index


def main():
    a15 = json.loads(
        P15A.read_text(encoding='utf-8')
    )
    d15 = json.loads(
        P15D.read_text(encoding='utf-8')
    )
    g15 = json.loads(
        P15G.read_text(encoding='utf-8')
    )
    h15 = json.loads(
        P15H.read_text(encoding='utf-8')
    )
    i15 = json.loads(
        P15I.read_text(encoding='utf-8')
    )

    expected = (
        (
            a15,
            'FULL_101_STATION_JOINT_COUNTERFACTUAL_STRESS_COMPLETED'
        ),
        (
            d15,
            'DISPATCH_ROUTE_RECOMPUTATION_VALIDATED'
        ),
        (
            g15,
            'STRICT_LEXICOGRAPHIC_ASSIGNMENT_AUDIT_COMPLETED'
        ),
        (
            h15,
            'STATION_CLUSTER_PAIRED_BOOTSTRAP_COMPLETED'
        ),
        (
            i15,
            'INCIDENT_AND_CROSSED_CLUSTER_SENSITIVITY_VERIFIED'
        )
    )

    if any(
        data['status'] != status
        for data, status in expected
    ):
        raise ValueError('Previous stages incomplete')

    if (
        sha(P15A) != d15['source_stage15a_sha256']
        or sha(P15H) != i15['source_stage15h_sha256']
        or sha(P15G) != h15['source_stage15g_sha256']
    ):
        raise ValueError(
            'Previous audit SHA256 chain mismatch'
        )

    strict_references = original_index(g15)

    (
        a, b, c, d, e,
        names, site_osm,
        ref_out, ref_return,
        original_missions, profiles,
        medians, pilots, base_rows
    ) = verify_load()

    route_file = verified(
        a,
        'roundtrip_csv',
        'roundtrip_csv_sha256'
    )

    missions, mission_ids = mission_tables(
        route_file,
        set(names)
    )

    original_thresholds = build_thresholds(
        a, names, missions, profiles
    )

    for key, item in original_thresholds.items():
        actual = (
            int(item['baseline'].sum()),
            int(item['total_tasks'])
        )

        if actual != base_rows[key]:
            raise ValueError(
                'Stage13A reference mismatch'
            )

    existing_dispatch, d15_baselines = read_dispatch(
        d15, set(names), mission_ids
    )

    anchors_file = verified(
        a15,
        'anchors_csv',
        'anchors_sha256'
    )

    anchor_rows = list(read_csv(anchors_file))

    anchors = {
        row['station_name']: (
            int(row['source_graph_node_index']),
            int(row['target_graph_node_index'])
        )
        for row in anchor_rows
    }

    if len(anchors) != 101 or len(anchor_rows) != 101:
        raise ValueError(
            'Original 101 anchors incomplete'
        )

    matrix = defaultdict(list)

    matrix_path = verified(
        c,
        'station_site_matrix_file',
        'station_site_matrix_sha256'
    )

    for row in read_csv(matrix_path):
        matrix[row['station_name']].append(
            int(row['charger_road_node_osm_id'])
        )

    if (
        sorted(matrix) != names
        or any(matrix[name] != site_osm for name in names)
    ):
        raise ValueError('Charger site ordering mismatch')

    masks, manifest = extended_masks()

    print(
        '[LIVE] Verified site masks:',
        len(masks),
        '| Original masks:',
        8,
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
            info
        ) = load_graph(db)

        station_records = load_stations(
            node_index, labels, largest
        )

    finally:
        db.close()

    lookup = {
        row['name']: int(row['index'])
        for row in station_records.values()
    }

    if not set(names).issubset(lookup):
        raise ValueError(
            'Station missing from graph'
        )

    station_nodes = [
        lookup[name] for name in names
    ]

    site_nodes = [
        int(node_index[osm])
        for osm in site_osm
    ]

    if any(
        int(labels[i]) != int(largest)
        for i in station_nodes + site_nodes
    ):
        raise ValueError(
            'Road component mismatch'
        )

    out0, back0 = reroute(
        graph, station_nodes, site_nodes
    )

    matrix_error = max(
        float(np.max(np.abs(out0 - ref_out))),
        float(np.max(np.abs(back0 - ref_return)))
    )

    if matrix_error > 0.02:
        raise ValueError(
            'Original station-charger road matrix changed'
        )

    alternative_sets, alternative_rows = make_alternatives(
        graph,
        names,
        station_nodes,
        site_nodes,
        out0,
        back0,
        anchors
    )

    save(ARC_OUT, alternative_rows)
    save(MASK_OUT, manifest)

    original_edges = [
        anchors[name] for name in names
    ]

    road_sets = [
        ('intact', [], 0),
        ('original101', original_edges, 0)
    ] + alternative_sets

    if len(road_sets) != 6:
        raise ValueError(
            'Road experiment dimensions changed'
        )

    source_rows = list(read_csv(route_file))

    if len(source_rows) != 16480:
        raise ValueError(
            'Original mission cohort changed'
        )

    source_ids = {
        row['incident_number']
        for row in source_rows
    }

    snapped = {}

    snaps_file = (
        T / 'london_2025_incident_road_snap.csv'
    )

    for row in read_csv(snaps_file):
        incident = row['incident_number']

        if incident not in source_ids:
            continue

        for field in (
            'strict_eligible',
            'in_largest_scc',
            'within_150m'
        ):
            if row[field] != '1':
                raise ValueError(
                    'Incident eligibility differs'
                )

        if incident in snapped:
            raise ValueError(
                'Duplicate incident road snap'
            )

        snapped[incident] = int(
            row['nearest_node_id']
        )

    if set(snapped) != source_ids:
        raise ValueError(
            'Missing incident road nodes'
        )

    incident_nodes = np.asarray([
        int(node_index[
            snapped[row['incident_number']]
        ])
        for row in source_rows
    ], dtype=np.int64)

    station_groups = defaultdict(list)

    for i, row in enumerate(source_rows):
        station_groups[
            row['station_name']
        ].append(i)

    station_groups = {
        name: np.asarray(indices, dtype=np.int64)
        for name, indices in station_groups.items()
    }

    original_out = np.asarray([
        float(row['outbound_distance_m'])
        for row in source_rows
    ])

    original_return = np.asarray([
        float(row['return_distance_m'])
        for row in source_rows
    ])

    baseline_out, baseline_return = multi_routes(
        graph,
        lookup,
        names,
        incident_nodes,
        station_groups,
        'baseline'
    )

    max_error = max(
        float(np.max(np.abs(
            baseline_out - original_out
        ))),
        float(np.max(np.abs(
            baseline_return - original_return
        )))
    )

    if max_error > 0.01:
        raise ValueError(
            'Original incident route geometry changed'
        )

    print(
        '[LIVE] Original mission geometry verified',
        flush=True
    )

    results = []
    exact_controls = 0
    baseline_controls = 0

    for road_label, edges, road_seed in road_sets:
        altered, removed = remove_arcs(
            graph, edges
        )

        if edges:
            outward, returning = reroute(
                altered, station_nodes, site_nodes
            )
        else:
            outward, returning = out0, back0

        if (
            np.any(outward + 0.03 < out0)
            or np.any(returning + 0.03 < back0)
        ):
            raise ValueError(
                'Road closure shortened charger routes'
            )

        if road_label in ('intact', 'original101'):
            prior_case = (
                ('intact', 1)
                if road_label == 'intact'
                else ('all_anchor_arcs', 1)
            )

            dispatch = existing_dispatch[prior_case]
            unreachable = None
            detoured = None

        else:
            dispatch, unreachable, detoured = incident_details(
                altered,
                lookup,
                names,
                incident_nodes,
                station_groups,
                source_rows,
                baseline_out,
                baseline_return,
                road_label
            )

        thresholds = disrupted_thresholds(
            names,
            missions,
            mission_ids,
            dispatch,
            profiles
        )

        if road_label in ('intact', 'original101'):
            reference_name = (
                'intact'
                if road_label == 'intact'
                else 'all_anchor_arcs'
            )

            for (cohort, pname, soc), table in thresholds.items():
                count = int(
                    table['baseline'].sum()
                )

                expected = d15_baselines[(
                    reference_name,
                    1,
                    cohort,
                    pname,
                    soc
                )]

                if count != expected:
                    raise ValueError(
                        'Stage15D reproduction mismatch'
                    )

                baseline_controls += 1

        gains = {}

        for pname, soc in PROFILES:
            for cohort in (
                'train_jan_sep',
                'holdout_oct_dec'
            ):
                for geometry, source_thresholds in (
                    ('baseline', original_thresholds),
                    ('rerouted', thresholds)
                ):
                    gains[
                        (pname, cohort, geometry)
                    ] = gains_by_site(
                        source_thresholds[
                            (cohort, pname, soc)
                        ],
                        profiles[pname],
                        soc,
                        medians['EPFL'],
                        outward,
                        returning,
                        'physical_nonnegative'
                    )

        for (
            site_loss,
            site_rep,
            site_seed,
            keep,
            mask_source
        ) in masks:

            surviving = np.flatnonzero(keep)

            for ports in (1, 2):
                valid, finish, slot_sites = slot_matrix(
                    outward,
                    returning,
                    surviving,
                    ports
                )

                for pname, soc in PROFILES:
                    old_train = gains[(
                        pname,
                        'train_jan_sep',
                        'baseline'
                    )]

                    old_test = gains[(
                        pname,
                        'holdout_oct_dec',
                        'baseline'
                    )]

                    new_train = gains[(
                        pname,
                        'train_jan_sep',
                        'rerouted'
                    )]

                    new_test = gains[(
                        pname,
                        'holdout_oct_dec',
                        'rerouted'
                    )]

                    (
                        old_assigned,
                        old_used,
                        old_train_gain,
                        old_finish
                    ) = strict_assignment(
                        valid,
                        finish,
                        slot_sites,
                        old_train
                    )

                    (
                        new_assigned,
                        new_used,
                        new_train_gain,
                        new_finish
                    ) = strict_assignment(
                        valid,
                        finish,
                        slot_sites,
                        new_train
                    )

                    old_base = int(
                        original_thresholds[(
                            'holdout_oct_dec',
                            pname,
                            soc
                        )]['baseline'].sum()
                    )

                    new_base = int(
                        thresholds[(
                            'holdout_oct_dec',
                            pname,
                            soc
                        )]['baseline'].sum()
                    )

                    old_feasible = (
                        old_base
                        + gain_sum(
                            old_test,
                            old_assigned
                        )
                    )

                    frozen_feasible = (
                        new_base
                        + gain_sum(
                            new_test,
                            old_assigned
                        )
                    )

                    refitted_feasible = (
                        new_base
                        + gain_sum(
                            new_test,
                            new_assigned
                        )
                    )

                    if not (
                        0 <= new_base
                        <= frozen_feasible
                        <= old_feasible
                        <= 3096
                        and 0 <= refitted_feasible <= 3096
                    ):
                        raise ValueError(
                            'Mission feasibility ordering failed'
                        )

                    if (
                        len(surviving) == 0
                        and (
                            old_used
                            or new_used
                            or old_train_gain
                            or new_train_gain
                        )
                    ):
                        raise ValueError(
                            'Assignment without surviving charger'
                        )

                    if road_label == 'intact':
                        if not (
                            old_feasible
                            == frozen_feasible
                            == refitted_feasible
                        ):
                            raise ValueError(
                                'Intact road scenario mismatch'
                            )

                    if (
                        mask_source == 'original_15A'
                        and road_label in (
                            'intact',
                            'original101'
                        )
                    ):
                        old_road = (
                            'intact'
                            if road_label == 'intact'
                            else 'all_anchor_arcs'
                        )

                        key = (
                            old_road,
                            1,
                            site_loss,
                            site_rep,
                            ports,
                            pname,
                            soc,
                            'EPFL',
                            'physical_nonnegative'
                        )

                        reference = strict_references[key]

                        comparisons = (
                            (
                                old_feasible,
                                'strict_old_holdout_pairs'
                            ),
                            (
                                frozen_feasible,
                                'strict_old_assignment_new_routes_holdout_pairs'
                            ),
                            (
                                refitted_feasible,
                                'strict_new_holdout_pairs'
                            ),
                            (
                                old_train_gain,
                                'strict_old_train_gain_pairs'
                            ),
                            (
                                new_train_gain,
                                'strict_new_train_gain_pairs'
                            ),
                            (
                                old_used,
                                'strict_old_train_selected_stations'
                            ),
                            (
                                new_used,
                                'strict_new_train_selected_stations'
                            )
                        )

                        for observed, field in comparisons:
                            if int(observed) != int(
                                reference[field]
                            ):
                                raise ValueError(
                                    'Stage15G reproduction failed: '
                                    + str(key)
                                    + ' '
                                    + field
                                )

                        exact_controls += 1

                    results.append({
                        'road_variant': road_label,
                        'anchor_count': len(edges),
                        'directed_graph_arcs_removed': removed,
                        'road_variant_seed': road_seed,
                        'site_loss_fraction': site_loss,
                        'site_replicate': site_rep,
                        'site_seed': site_seed,
                        'site_mask_source': mask_source,
                        'surviving_site_proxies':
                            int(keep.sum()),
                        'ports_per_site': ports,
                        'vehicle_profile': pname,
                        'starting_soc': soc,
                        'measured_source': 'EPFL',
                        'assumed_power_cap_kw': 50,
                        'reserve_policy':
                            'physical_nonnegative',
                        'train_gain_old_geometry':
                            old_train_gain,
                        'train_gain_new_geometry':
                            new_train_gain,
                        'holdout_pairs': 3096,
                        'old_nocharge_feasible_pairs':
                            old_base,
                        'new_nocharge_feasible_pairs':
                            new_base,
                        'old_geometry_strict_feasible_pairs':
                            old_feasible,
                        'disrupted_geometry_frozen_strict_feasible_pairs':
                            frozen_feasible,
                        'disrupted_geometry_refit_strict_feasible_pairs':
                            refitted_feasible,
                        'disrupted_geometry_refit_fraction':
                            round(refitted_feasible / 3096, 6),
                        'incident_unreachable_pairs_in_full_cohort':
                            unreachable
                            if unreachable is not None else '',
                        'incident_detoured_pairs_in_full_cohort':
                            detoured
                            if detoured is not None else '',
                        'observed_road_outage': 0,
                        'observed_charger_outage': 0,
                        'holdout_used_for_fit': 0
                    })

        print(
            '[LIVE] Road variant completed:',
            road_label,
            'RESULT_ROWS:',
            len(results),
            flush=True
        )

    if (
        len(results) != 624
        or exact_controls != 64
        or baseline_controls != 16
    ):
        raise ValueError(
            'Unexpected audit dimensions: '
            + str((
                len(results),
                exact_controls,
                baseline_controls
            ))
        )

    save(RESULTS, results)

    index = {
        (
            r['road_variant'],
            r['site_loss_fraction'],
            r['site_replicate'],
            r['ports_per_site'],
            r['vehicle_profile']
        ): r
        for r in results
    }

    if len(index) != 624:
        raise ValueError(
            'Duplicate scenario result'
        )

    summaries = []

    for road_label, edges, seed in road_sets[1:]:
        for loss in (0.0, 0.5, 0.9, 1.0):
            for ports in (1, 2):
                for pname, soc in PROFILES:
                    repetitions = (
                        (1,)
                        if loss in (0.0, 1.0)
                        else tuple(range(1, 13))
                    )

                    effects = []

                    for rep in repetitions:
                        key = (
                            road_label,
                            loss,
                            rep,
                            ports,
                            pname
                        )

                        control_key = (
                            'intact',
                            loss,
                            rep,
                            ports,
                            pname
                        )

                        altered = index[key]
                        control = index[control_key]

                        if (
                            altered['site_seed']
                            != control['site_seed']
                        ):
                            raise ValueError(
                                'Unmatched site masks'
                            )

                        delta = (
                            altered[
                                'disrupted_geometry_refit_strict_feasible_pairs'
                            ]
                            - control[
                                'disrupted_geometry_refit_strict_feasible_pairs'
                            ]
                        )

                        effects.append(
                            100 * delta / 3096
                        )

                    summaries.append({
                        'road_variant': road_label,
                        'site_loss_fraction': loss,
                        'ports_per_site': ports,
                        'vehicle_profile': pname,
                        'starting_soc': soc,
                        'mask_replicates': len(effects),
                        'paired_mean_road_effect_pp':
                            round(float(np.mean(effects)), 6),
                        'paired_median_road_effect_pp':
                            round(float(np.median(effects)), 6),
                        'min_road_effect_pp':
                            round(float(np.min(effects)), 6),
                        'max_road_effect_pp':
                            round(float(np.max(effects)), 6),
                        'these_values_are_confidence_intervals': 0
                    })

    if len(summaries) != 80:
        raise ValueError(
            'Expected 80 paired summaries'
        )

    save(SUMMARY, summaries)

    report = {
        'stage': '0.16A',
        'status':
            'ALTERNATE_ROAD_ANCHOR_AND_SITE_MASK_SENSITIVITY_VERIFIED',
        'created_utc':
            datetime.now(timezone.utc).isoformat(),
        'fire_stations': 101,
        'full_station_incident_pairs': 16480,
        'holdout_pairs': 3096,
        'road_variants': len(road_sets),
        'alternative_target_road_variants':
            len(alternative_sets),
        'target_arcs_per_failed_road_variant': 101,
        'charger_site_masks': len(masks),
        'scenario_results': len(results),
        'paired_road_summaries': len(summaries),
        'exact_stage15g_scenario_controls':
            exact_controls,
        'exact_stage15d_baseline_controls':
            baseline_controls,
        'graph_matrix_error_m':
            matrix_error,
        'input_stage15a_audit_sha256':
            sha(P15A),
        'input_stage15d_audit_sha256':
            sha(P15D),
        'input_stage15g_audit_sha256':
            sha(P15G),
        'input_stage15i_audit_sha256':
            sha(P15I),
        'script_sha256':
            sha(
                ROOT
                / 'src/simulation/stage16a_anchor_mask_robustness.py'
            ),
        'alternatives_csv':
            str(ARC_OUT.relative_to(ROOT)),
        'alternatives_sha256':
            sha(ARC_OUT),
        'site_masks_csv':
            str(MASK_OUT.relative_to(ROOT)),
        'site_masks_sha256':
            sha(MASK_OUT),
        'scenarios_csv':
            str(RESULTS.relative_to(ROOT)),
        'scenarios_sha256':
            sha(RESULTS),
        'summary_csv':
            str(SUMMARY.relative_to(ROOT)),
        'summary_sha256':
            sha(SUMMARY),
        'scientific_caveats': [
            'Alternative links are selected along charging corridors, not matched on network criticality.',
            'Road closures and charger losses are hypothetical.',
            'Only EPFL 50kW and physical_nonnegative are analyzed.',
            'Twelve loss masks are descriptive stress draws, not confidence intervals.',
            '2025 events are combined with unverified 2026 charger proxies.',
            'Emergency vehicle batteries and charger capacities are assumptions.',
            'Charging assignments are optimized on training data only.',
            'Results are not observations of emergency EV fleet success.'
        ],
        'source_data_modified': False,
        'previous_results_modified': False,
        'manuscript_modified': False
    }

    temp = AUDIT.with_name(
        AUDIT.name + '.part'
    )

    temp.write_text(
        json.dumps(
            report,
            ensure_ascii=False,
            indent=2
        ) + '\n',
        encoding='utf-8'
    )

    temp.replace(AUDIT)

    print(
        '[LIVE] Completed:',
        len(results),
        'strict assignment scenarios;',
        len(summaries),
        'paired summaries',
        flush=True
    )


if __name__ == '__main__':
    main()
