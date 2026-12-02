#!/usr/bin/env python3
"""FromNCharge 0.17T: paired road-segment and DC-site loss audit.

Road loss: unordered graph endpoint-pair proxies.
Both directed arcs are removed when present.
Site loss: matched masks from Stage 0.17S.
No observed cascading failures or EV mission outcomes.
"""
import csv
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.sparse.csgraph import dijkstra

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

AUDITS = {
    's': T / 'stage17s_sf_dc_site_loss_sensitivity_audit.json',
    'p': T / 'stage17p_sf_charger_detour_audit.json',
    'r': T / 'stage17r2_sf_epfl_coverage_correction_audit.json',
    'l': T / 'stage17l_sf_directed_incident_accessibility_audit.json',
    'm': T / 'stage17m_sf_directed_roundtrip_geometry_audit.json',
    'i': T / 'stage17i_sf_station_road_snap_audit.json'
}

C = T / 'san_francisco_charging_road_snap.csv'

EVENT = T / 'stage17t_sf_joint_road_site_event_outcomes.csv'
SUMMARY = T / 'stage17t_sf_joint_road_site_scenarios.csv'
AUDIT = T / 'stage17t_sf_joint_road_site_loss_audit.json'

ROAD_LEVELS = (0.0, 0.001, 0.005)
SITE_LEVELS = (0.0, 0.10, 0.25, 0.50, 0.75, 0.90, 1.0)

SITE_REPS = 3
ROAD_REPS = 3

sys.path.insert(0, str(ROOT / 'src/simulation'))

from stage17m_sf_roundtrip_geometry import (
    load_graph,
    index_lookup
)


def digest(path):
    h = hashlib.sha256()

    with path.open('rb') as f:
        for block in iter(
            lambda: f.read(1048576), b''
        ):
            h.update(block)

    return h.hexdigest()


def rows(path):
    with path.open(
        newline='', encoding='utf-8-sig'
    ) as f:
        yield from csv.DictReader(f)


def save(path, fields, values):
    temp = path.with_name(path.name + '.part')

    try:
        with temp.open(
            'w', newline='', encoding='utf-8'
        ) as f:
            writer = csv.DictWriter(
                f, fieldnames=fields
            )
            writer.writeheader()
            writer.writerows(values)

        temp.replace(path)

    finally:
        temp.unlink(missing_ok=True)


def nonnegative(value):
    try:
        x = float(value)

        if math.isfinite(x) and x >= 0:
            return x

        return None

    except (TypeError, ValueError):
        return None


def charger_candidates():
    result = []

    for x in rows(C):
        access = (
            x['analysis_access_candidate']
            .strip().upper()
        )

        if access not in {
            '1', 'YES', 'TRUE', 'Y'
        }:
            continue

        if (
            x['source_status'].strip().upper()
            != 'E'
        ):
            continue

        ports = nonnegative(x['dc_ports'])
        snap = nonnegative(
            x['straight_line_snap_m']
        )

        if (
            not ports
            or snap is None
            or snap > 250
        ):
            continue

        result.append((
            x['source_id'].strip(),
            int(x['nearest_osm_node_id'])
        ))

    return sorted(result)


def site_masks(all_ids):
    result = []

    for fi, loss in enumerate(SITE_LEVELS):
        repetitions = (
            (0,)
            if loss in (0.0, 1.0)
            else range(SITE_REPS)
        )

        for rep in repetitions:
            seed = 20261108 + fi * 1000 + rep

            remove_count = (
                len(all_ids)
                if loss == 1.0
                else math.floor(
                    loss * len(all_ids)
                )
            )

            if remove_count == 0:
                removed = set()

            elif remove_count == len(all_ids):
                removed = set(all_ids)

            else:
                removed = set(
                    np.random.default_rng(seed)
                    .choice(
                        all_ids,
                        size=remove_count,
                        replace=False
                    ).tolist()
                )

            result.append({
                'name':
                    f'L{int(loss * 100):03d}_R{rep:02d}',
                'fraction': loss,
                'replicate': rep,
                'seed': seed,
                'removed': removed,
                'removed_sha256':
                    hashlib.sha256(
                        '\n'.join(
                            sorted(removed)
                        ).encode()
                    ).hexdigest()
            })

    assert len(result) == 17

    return result


def road_masks(physical_keys):
    result = []

    for level, fraction in enumerate(
        ROAD_LEVELS
    ):
        repetitions = (
            (0,)
            if fraction == 0
            else range(ROAD_REPS)
        )

        for rep in repetitions:
            seed = (
                20261109
                + level * 1000
                + rep
            )

            count = math.floor(
                fraction * len(physical_keys)
            )

            if count:
                chosen = np.sort(
                    np.random.default_rng(seed)
                    .choice(
                        len(physical_keys),
                        size=count,
                        replace=False
                    )
                )
            else:
                chosen = np.empty(
                    0, dtype=np.int64
                )

            result.append({
                'name':
                    f'ROAD_{int(fraction * 10000):04d}BP_R{rep:02d}',
                'fraction': fraction,
                'replicate': rep,
                'seed': seed,
                'indices': chosen,
                'sampled_segments': count,
                'keys_sha256':
                    hashlib.sha256(
                        physical_keys[chosen].tobytes()
                    ).hexdigest()
            })

    assert len(result) == 7

    return result


def choose(k, alive, outbound_ok, energy, arrival):
    if not outbound_ok[k]:
        return (
            'NO_OUTBOUND_ROUTE_FROM_FIXED_STATION',
            None
        )

    reserve_mask = (
        alive
        & (arrival[k] >= 48.0 - 1e-9)
        & np.isfinite(energy[k])
    )

    if reserve_mask.any():
        selected = int(
            np.argmin(
                np.where(
                    reserve_mask,
                    energy[k],
                    np.inf
                )
            )
        )

        return (
            'RESERVE_SAFE_CHARGER_PATH_EXISTS',
            selected
        )

    physical_mask = (
        alive
        & (arrival[k] >= -1e-9)
        & np.isfinite(energy[k])
    )

    if physical_mask.any():
        selected = int(
            np.argmin(
                np.where(
                    physical_mask,
                    energy[k],
                    np.inf
                )
            )
        )

        return (
            'PHYSICAL_ONLY_RESERVE_BREACHED_BEFORE_CHARGER',
            selected
        )

    return (
        'NO_PHYSICALLY_REACHABLE_DC_PROXY_ROUTE',
        None
    )


def main():
    audits = {
        key: json.loads(
            path.read_text(encoding='utf-8')
        )
        for key, path in AUDITS.items()
    }

    s, p, r, l, m, i = (
        audits[key]
        for key in (
            's', 'p', 'r', 'l', 'm', 'i'
        )
    )

    assert all(
        a['project_root'] == str(ROOT)
        for a in audits.values()
    )

    assert s['status'] == (
        'SF_RANDOM_DC_SITE_LOSS_ALTERNATIVE_REROUTING_AUDITED'
    )

    assert s['baseline_replay_101_exact'] is True

    for label, audit_key in (
        ('p', 'stage17p_audit_sha256'),
        ('r', 'stage17r2_audit_sha256'),
        ('l', 'stage17l_audit_sha256'),
        ('m', 'stage17m_audit_sha256'),
        ('i', 'stage17i_audit_sha256')
    ):
        assert (
            s[audit_key]
            == digest(AUDITS[label])
        )

    assert p['upstream_17m_sha256'] == (
        digest(AUDITS['m'])
    )

    assert m['stage17l_sha256'] == (
        digest(AUDITS['l'])
    )

    assert m['stage17i_sha256'] == (
        digest(AUDITS['i'])
    )

    assert r['accepted_windows'] == 1650

    assert digest(C) == (
        p['charger_snap_csv_sha256']
    )

    ROAD_DB = ROOT / (
        'data/processed/roads/san_francisco/'
        'san_francisco_roads.sqlite3'
    )

    assert digest(ROAD_DB) == (
        l['road_sqlite_sha256']
    ), 'Road graph source changed'

    for audit, path_key, hash_key in (
        (s, 'incident_scenario_csv',
         'incident_scenario_sha256'),
        (s, 'summary_csv',
         'summary_sha256'),
        (p, 'outputs_csv',
         'outputs_sha256'),
        (l, 'result_csv',
         'result_sha256'),
        (m, 'result_csv',
         'result_sha256'),
        (i, 'snap_csv',
         'snap_csv_sha256'),
        (r, 'window_qc_csv',
         'window_qc_sha256')
    ):
        assert (
            digest(ROOT / audit[path_key])
            == audit[hash_key]
        )

    sites = charger_candidates()

    assert len(sites) == s['strict_dc_proxy_rows'] == 274

    assert len({
        node for _, node in sites
    }) == 243

    all_ids = sorted({
        source for source, _ in sites
    })

    assert len(all_ids) == s['outage_site_count'] == 274

    site_cases = site_masks(all_ids)

    site_names = {
        item['name']
        for item in site_cases
    }

    # Reuse Stage0.17S as an independent
    # event-by-event baseline reference.
    original_cases = {
        (
            x['scenario_id'],
            x['incident_number']
        ): x
        for x in rows(
            ROOT / s['incident_scenario_csv']
        )
        if x['scenario_id'] in site_names
    }

    assert len(original_cases) == 17 * 101

    baseline = {
        x['incident_number']: x
        for x in rows(
            ROOT / p['outputs_csv']
        )
    }

    assert len(baseline) == 101
    assert all(
        x['cohort'] == 'holdout'
        for x in baseline.values()
    )

    incidents = sorted(baseline)

    origins = sorted({
        int(
            x['min_roundtrip_origin_station_number']
        )
        for x in baseline.values()
    })

    assert len(origins) == p['station_origins_used'] == 4

    incident_nodes = {
        x['incident_number']:
            int(
                x['incident_road_node_osm_id']
            )
        for x in rows(
            ROOT / l['result_csv']
        )
        if x['incident_number'] in baseline
    }

    station_nodes = {
        int(x['station_number']):
            int(x['nearest_osm_node_id'])
        for x in rows(
            ROOT / i['snap_csv']
        )
    }

    assert len(incident_nodes) == 101
    assert len(station_nodes) == 40

    empirical = sorted(
        float(
            x['modelled_battery_kwh_eta90']
        )
        for x in rows(
            ROOT / r['window_qc_csv']
        )
        if x['qc_decision']
        == 'ACCEPTED_EPFL_15MIN'
    )

    assert len(empirical) == 1650

    empirical = np.array(
        empirical, dtype=np.float64
    )

    nodes, graph, _ = load_graph()

    assert graph.shape[0] == (
        l['road_node_count']
    )

    assert graph.nnz == (
        l['unique_directed_node_pairs']
    )

    charger_indices = index_lookup(
        nodes,
        [node for _, node in sites]
    )

    incident_indices = index_lookup(
        nodes,
        [
            incident_nodes[event]
            for event in incidents
        ]
    )

    station_indices = {
        station: int(
            index_lookup(
                nodes,
                [station_nodes[station]]
            )[0]
        )
        for station in origins
    }

    # The physical segment proxy is an unordered
    # endpoint pair. Both arcs are removed together.
    graph_rows = np.repeat(
        np.arange(
            graph.shape[0],
            dtype=np.int32
        ),
        np.diff(graph.indptr)
    )

    endpoint_keys = (
        np.minimum(
            graph_rows,
            graph.indices
        ).astype(np.int64)
        * graph.shape[0]
        + np.maximum(
            graph_rows,
            graph.indices
        ).astype(np.int64)
    )

    physical_keys, group_index = np.unique(
        endpoint_keys,
        return_inverse=True
    )

    del endpoint_keys, graph_rows

    assert len(group_index) == graph.nnz

    road_cases = road_masks(
        physical_keys
    )

    print(
        '[LIVE] Physical road-segment proxies:',
        len(physical_keys),
        '| road masks:',
        len(road_cases),
        '| site masks:',
        len(site_cases),
        flush=True
    )

    event_fields = [
        'joint_case_id',
        'road_mask_id',
        'site_mask_id',
        'road_loss_fraction',
        'site_loss_fraction',
        'incident_number',
        'origin_station_number',
        'outage_class',
        'selected_dc_source_id',
        'battery_at_charger_kwh',
        'minimum_battery_charge_needed_kwh',
        'epfl_reference_windows_meeting_requirement',
        'actual_dispatch_origin_observed',
        'site_availability_observed',
        'observed_ev_mission_completion'
    ]

    summaries = []
    road_inventory = []

    baseline_replays = 0
    event_rows = 0

    temp = EVENT.with_name(
        EVENT.name + '.part'
    )

    try:
        with temp.open(
            'w',
            newline='',
            encoding='utf-8'
        ) as f:
            writer = csv.DictWriter(
                f,
                fieldnames=event_fields
            )

            writer.writeheader()

            for roadcase in road_cases:
                if roadcase['sampled_segments']:
                    removed_arcs = np.isin(
                        group_index,
                        roadcase['indices']
                    )

                    removed_arc_count = int(
                        np.count_nonzero(
                            removed_arcs
                        )
                    )

                    working_graph = graph.copy()

                    working_graph.data[
                        removed_arcs
                    ] = 0.0

                    working_graph.eliminate_zeros()

                    del removed_arcs

                else:
                    working_graph = graph
                    removed_arc_count = 0

                assert working_graph.nnz == (
                    graph.nnz
                    - removed_arc_count
                )

                reverse_graph = (
                    working_graph.transpose()
                    .tocsr()
                )

                road_inventory.append({
                    'road_mask_id':
                        roadcase['name'],
                    'loss_fraction_of_unique_endpoint_pairs':
                        roadcase['fraction'],
                    'road_rep':
                        roadcase['replicate'],
                    'seed':
                        roadcase['seed'],
                    'physical_endpoint_pair_total':
                        len(physical_keys),
                    'physical_endpoint_pairs_removed':
                        roadcase['sampled_segments'],
                    'directed_arcs_removed':
                        removed_arc_count,
                    'removed_pair_keys_sha256':
                        roadcase['keys_sha256']
                })

                print(
                    '[LIVE] Road mask:',
                    roadcase['name'],
                    '| physical segments removed:',
                    roadcase['sampled_segments'],
                    '| directed arcs removed:',
                    removed_arc_count,
                    flush=True
                )

                outbound_distances = {}
                return_distances = {}

                for origin in origins:
                    source_index = (
                        station_indices[origin]
                    )

                    outbound = dijkstra(
                        working_graph,
                        indices=source_index,
                        directed=True,
                        return_predecessors=False
                    )

                    outbound_distances[
                        origin
                    ] = outbound[
                        incident_indices
                    ].copy()

                    del outbound

                    returning = dijkstra(
                        reverse_graph,
                        indices=source_index,
                        directed=True,
                        return_predecessors=False
                    )

                    return_distances[
                        origin
                    ] = returning[
                        charger_indices
                    ].copy()

                    del returning

                n = len(incidents)
                z = len(sites)

                energy = np.full(
                    (n, z),
                    np.inf,
                    dtype=np.float64
                )

                arrival = np.full(
                    (n, z),
                    -np.inf,
                    dtype=np.float64
                )

                outbound_ok = np.zeros(
                    n, dtype=bool
                )

                # Every road mask requires new
                # directed incident-to-charger routes.
                for k, event in enumerate(
                    incidents
                ):
                    origin = int(
                        baseline[event][
                            'min_roundtrip_origin_station_number'
                        ]
                    )

                    outward = (
                        outbound_distances[origin][k]
                    )

                    if not np.isfinite(outward):
                        continue

                    outbound_ok[k] = True

                    # Match Stage0.17P/0.17S's
                    # rounded outward input.
                    outward = round(
                        float(outward), 3
                    )

                    distances = dijkstra(
                        working_graph,
                        indices=int(
                            incident_indices[k]
                        ),
                        directed=True,
                        return_predecessors=False
                    )

                    to_charger = distances[
                        charger_indices
                    ]

                    back = return_distances[
                        origin
                    ]

                    feasible = (
                        np.isfinite(
                            to_charger
                        )
                        & np.isfinite(back)
                    )

                    if feasible.any():
                        energy_before = (
                            1.2 * (
                                outward
                                + to_charger[feasible]
                            ) / 1000.0
                            + 2.5
                        )

                        energy_after = (
                            1.2
                            * back[feasible]
                            / 1000.0
                        )

                        arrival[
                            k, feasible
                        ] = (
                            60.0 - energy_before
                        )

                        energy[
                            k, feasible
                        ] = np.maximum(
                            0.0,
                            energy_before
                            + energy_after
                            - 12.0
                        )

                    del distances

                    if (
                        (k + 1) % 25 == 0
                        or k + 1 == 101
                    ):
                        print(
                            '[LIVE] Road mask:',
                            roadcase['name'],
                            '| incidents:',
                            k + 1,
                            '/101',
                            flush=True
                        )

                for sitecase in site_cases:
                    alive = np.array(
                        [
                            source not in (
                                sitecase['removed']
                            )
                            for source, _ in sites
                        ],
                        dtype=bool
                    )

                    counter = Counter()
                    reference_matches = 0

                    joint_id = (
                        roadcase['name']
                        + '__'
                        + sitecase['name']
                    )

                    for k, event in enumerate(
                        incidents
                    ):
                        state, selected = choose(
                            k,
                            alive,
                            outbound_ok,
                            energy,
                            arrival
                        )

                        counter[state] += 1

                        source = (
                            sites[selected][0]
                            if selected is not None
                            else ''
                        )

                        required = (
                            float(
                                energy[k, selected]
                            )
                            if selected is not None
                            else None
                        )

                        matches = (
                            int(
                                len(empirical)
                                - np.searchsorted(
                                    empirical,
                                    required - 1e-6,
                                    side='left'
                                )
                            )
                            if selected is not None
                            else 0
                        )

                        if (
                            state
                            == 'RESERVE_SAFE_CHARGER_PATH_EXISTS'
                            and matches > 0
                        ):
                            reference_matches += 1

                        # Mandatory exact reproduction
                        # of Stage0.17S for zero road loss.
                        if roadcase['fraction'] == 0:
                            previous = original_cases[
                                (
                                    sitecase['name'],
                                    event
                                )
                            ]

                            assert state == (
                                previous['outage_class']
                            ), (
                                sitecase['name'],
                                event,
                                'classification'
                            )

                            assert source == (
                                previous[
                                    'selected_dc_proxy_source_id'
                                ]
                            ), (
                                sitecase['name'],
                                event,
                                'selected charger'
                            )

                            if selected is not None:
                                assert abs(
                                    required
                                    - float(
                                        previous[
                                            'minimum_battery_side_charge_needed_kwh'
                                        ]
                                    )
                                ) < 2e-5

                            baseline_replays += 1

                        writer.writerow({
                            'joint_case_id':
                                joint_id,
                            'road_mask_id':
                                roadcase['name'],
                            'site_mask_id':
                                sitecase['name'],
                            'road_loss_fraction':
                                f"{roadcase['fraction']:.4f}",
                            'site_loss_fraction':
                                f"{sitecase['fraction']:.2f}",
                            'incident_number':
                                event,
                            'origin_station_number':
                                baseline[event][
                                    'min_roundtrip_origin_station_number'
                                ],
                            'outage_class':
                                state,
                            'selected_dc_source_id':
                                source,
                            'battery_at_charger_kwh':
                                f'{arrival[k,selected]:.6f}'
                                if selected is not None
                                else '',
                            'minimum_battery_charge_needed_kwh':
                                f'{required:.6f}'
                                if selected is not None
                                else '',
                            'epfl_reference_windows_meeting_requirement':
                                matches
                                if selected is not None
                                else '',
                            'actual_dispatch_origin_observed':
                                'NO',
                            'site_availability_observed':
                                'NO',
                            'observed_ev_mission_completion':
                                'NO'
                        })

                        event_rows += 1

                    assert sum(
                        counter.values()
                    ) == 101

                    summaries.append({
                        'joint_case_id':
                            joint_id,
                        'road_mask_id':
                            roadcase['name'],
                        'site_mask_id':
                            sitecase['name'],
                        'road_loss_fraction':
                            f"{roadcase['fraction']:.4f}",
                        'site_loss_fraction':
                            f"{sitecase['fraction']:.2f}",
                        'road_seed':
                            roadcase['seed'],
                        'site_seed':
                            sitecase['seed'],
                        'physical_segments_removed':
                            roadcase['sampled_segments'],
                        'directed_arcs_removed':
                            removed_arc_count,
                        'source_sites_removed':
                            len(
                                sitecase['removed']
                            ),
                        'reserve_safe':
                            counter[
                                'RESERVE_SAFE_CHARGER_PATH_EXISTS'
                            ],
                        'physical_only_reserve_breached':
                            counter[
                                'PHYSICAL_ONLY_RESERVE_BREACHED_BEFORE_CHARGER'
                            ],
                        'no_physical_dc_route':
                            counter[
                                'NO_PHYSICALLY_REACHABLE_DC_PROXY_ROUTE'
                            ],
                        'no_outbound_route':
                            counter[
                                'NO_OUTBOUND_ROUTE_FROM_FIXED_STATION'
                            ],
                        'reserve_safe_epfl_reference_match':
                            reference_matches,
                        'observed_mission_success':
                            'NO'
                    })

                print(
                    '[LIVE] Completed road mask:',
                    roadcase['name'],
                    '| joint scenarios:',
                    len(summaries),
                    flush=True
                )

                del reverse_graph
                del outbound_distances
                del return_distances
                del energy
                del arrival
                del outbound_ok

                if working_graph is not graph:
                    del working_graph

        temp.replace(EVENT)

    finally:
        temp.unlink(missing_ok=True)

    assert len(summaries) == 119
    assert event_rows == 12019
    assert baseline_replays == 1717

    assert all(
        sum(
            x[key]
            for key in (
                'reserve_safe',
                'physical_only_reserve_breached',
                'no_physical_dc_route',
                'no_outbound_route'
            )
        ) == 101
        for x in summaries
    )

    # For a fixed site mask, removing roads
    # cannot create a new shorter valid path.
    controls = {
        x['site_mask_id']: x
        for x in summaries
        if x['road_loss_fraction']
        == '0.0000'
    }

    assert len(controls) == 17

    for x in summaries:
        if (
            x['road_loss_fraction']
            != '0.0000'
        ):
            assert (
                x['reserve_safe']
                <= controls[
                    x['site_mask_id']
                ]['reserve_safe']
            )

    initial = next(
        x for x in summaries
        if (
            x['road_loss_fraction']
            == '0.0000'
            and x['site_loss_fraction']
            == '0.00'
        )
    )

    assert (
        initial['reserve_safe'],
        initial[
            'physical_only_reserve_breached'
        ],
        initial['no_physical_dc_route'],
        initial['no_outbound_route']
    ) == (5, 96, 0, 0)

    save(
        SUMMARY,
        list(summaries[0]),
        summaries
    )

    grouped = defaultdict(list)

    for x in summaries:
        key = (
            x['road_loss_fraction'],
            x['site_loss_fraction']
        )

        grouped[key].append(
            x['reserve_safe']
        )

    overview = {}

    for (road, site), values in sorted(
        grouped.items()
    ):
        overview[
            f'road={road},site={site}'
        ] = {
            'n': len(values),
            'reserve_safe_mean':
                round(
                    float(
                        np.mean(values)
                    ), 4
                ),
            'reserve_safe_min':
                min(values),
            'reserve_safe_max':
                max(values)
        }

    report = {
        'stage': '0.17T',
        'status':
            'SF_PAIRED_RANDOM_ROAD_SEGMENT_AND_DC_SITE_LOSS_AUDITED',
        'generated_utc':
            datetime.now(timezone.utc).isoformat(),
        'project_root': str(ROOT),
        'upstream_audit_sha256': {
            key: digest(path)
            for key, path in AUDITS.items()
        },
        'charger_snapshot_sha256':
            digest(C),
        'road_graph_sqlite_sha256':
            l['road_sqlite_sha256'],
        'incident_count': 101,
        'station_origins_fixed':
            len(origins),
        'dc_proxy_rows': len(sites),
        'dc_unique_source_ids':
            len(all_ids),
        'road_unique_undirected_endpoint_pair_proxies':
            len(physical_keys),
        'road_mask_inventory':
            road_inventory,
        'site_mask_inventory': [
            {
                key: value
                for key, value in mask.items()
                if key != 'removed'
            }
            for mask in site_cases
        ],
        'road_mask_count':
            len(road_cases),
        'site_mask_count':
            len(site_cases),
        'joint_scenario_count':
            len(summaries),
        'event_scenario_rows':
            event_rows,
        'stage17s_replayed_event_scenarios_exact':
            baseline_replays,
        'by_road_site':
            overview,
        'event_csv':
            str(EVENT.relative_to(ROOT)),
        'event_sha256':
            digest(EVENT),
        'summary_csv':
            str(SUMMARY.relative_to(ROOT)),
        'summary_sha256':
            digest(SUMMARY),
        'road_failure_model':
            'Random unordered graph endpoint-pair '
            'segment proxies; remove all directed '
            'arcs for each selected pair.',
        'site_failure_model':
            'Independent random unique source_id '
            'masks; Stage0.17S seeds paired across '
            'all road masks.',
        'road_site_failures_correlated_or_cascading_observed':
            False,
        'observed_electric_missions':
            False,
        'charger_current_availability_verified':
            False,
        'vehicle_connector_compatibility_verified':
            False,
        'previous_results_modified':
            False,
        'source_data_modified':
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
    print('========== FROMNCHARGE 0.17T ==========')

    for key in (
        'status',
        'incident_count',
        'road_mask_count',
        'site_mask_count',
        'joint_scenario_count',
        'event_scenario_rows',
        'stage17s_replayed_event_scenarios_exact'
    ):
        print(
            key.upper() + ':',
            report[key]
        )

    print(
        'ROAD_MASK_INVENTORY:',
        road_inventory
    )
    print(
        'BY_ROAD_AND_SITE:',
        overview
    )
    print(
        'EVENT_SHA256:',
        report['event_sha256']
    )
    print(
        'SUMMARY_SHA256:',
        report['summary_sha256']
    )
    print(
        'AUDIT_SHA256:',
        digest(AUDIT)
    )
    print('OBSERVED_CASCADING_FAILURE: NO')
    print('OBSERVED_EV_MISSION_COMPLETION: NO')
    print('PRISM_MODIFIED: NO')


if __name__ == '__main__':
    main()
