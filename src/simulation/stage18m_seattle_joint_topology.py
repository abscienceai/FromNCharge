#!/usr/bin/env python3
"""FromNCharge 0.18M: Seattle road + DC proxy-loss topology.

119 joint cells, 1024 observed incident locations.
Counterfactual DC arrival and reserve, not post-charge completion.
"""

import csv
import gc
import hashlib
import importlib.util
import json
import math
import os
from collections import Counter
from pathlib import Path

import numpy as np
from scipy.sparse.csgraph import connected_components, dijkstra

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'

P = {
    s: T / f'stage18{s}_seattle_{name}.json'
    for s, name in (
        ('g', 'directed_roundtrip_audit'),
        ('h', 'energy_envelope_audit'),
        ('j', 'disruption_design_audit'),
        ('k', 'physical_road_mask_audit'),
        ('l', 'road_disruption_audit'),
    )
}

IMPL = R / 'src/simulation/stage18l_seattle_road_disruption.py'

EVENT = T / 'stage18m_seattle_joint_dc_event_opportunity.csv'
SCEN = T / 'stage18m_seattle_joint_dc_reserve_summary.csv'
CELL = T / 'stage18m_seattle_joint_mask_summary.csv'
AUDIT = T / 'stage18m_seattle_joint_topology_audit.json'

STATES = {
    'g': 'SEATTLE_33_STATION_1024_INCIDENT_DIRECTED_ROUNDTRIP_PILOT_AUDITED',
    'h': 'SEATTLE_24_SCENARIO_TRANSFERRED_ENERGY_ENVELOPE_PILOT_AUDITED',
    'j': 'SEATTLE_DC_PROXY_AND_PAIRED_DISRUPTION_DESIGN_AUDITED',
    'k': 'SEATTLE_PHYSICAL_ROAD_MASK_DESIGN_AUDITED',
    'l': 'SEATTLE_SEVEN_PHYSICAL_ROAD_MASK_DIRECTED_ENERGY_PILOT_AUDITED',
}


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def checked(path, digest):
    if not path.is_file() or sha(path) != digest:
        raise RuntimeError(
            'Missing or altered SHA256 source: ' + str(path)
        )
    return path


def load_audits():
    docs = {}

    for key, path in P.items():
        if not path.is_file():
            raise RuntimeError('Missing audit: ' + str(path))

        docs[key] = json.loads(
            path.read_text(encoding='utf-8')
        )

        if docs[key].get('status') != STATES[key]:
            raise RuntimeError(
                'Unexpected stage status: ' + key
            )

    g, h, j, k, l = [
        docs[key] for key in 'ghjkl'
    ]

    checks = [
        (h['source_18g_audit_sha256'], sha(P['g'])),
        (l['upstream_18g_sha256'], sha(P['g'])),
        (l['upstream_18h_sha256'], sha(P['h'])),
        (l['upstream_18j_sha256'], sha(P['j'])),
        (l['upstream_18k_sha256'], sha(P['k'])),
        (k['source_18j_audit_sha256'], sha(P['j'])),
        (
            g['source_road_graph_sha256'],
            l['road_graph_sha256']
        ),
        (
            j['seattle_road_graph_sha256'],
            l['road_graph_sha256']
        ),
    ]

    if any(a != b for a, b in checks):
        raise RuntimeError(
            '0.18G-0.18L SHA256 lineage mismatch'
        )

    if not IMPL.is_file():
        raise RuntimeError(
            'Audited 0.18L routing implementation missing'
        )

    road_doc = json.loads(
        checked(
            R / k['mask_file'],
            k['mask_file_sha256']
        ).read_text(encoding='utf-8')
    )

    dc_doc = json.loads(
        checked(
            R / j['dc_mask_json'],
            j['dc_mask_json_sha256']
        ).read_text(encoding='utf-8')
    )

    if (
        road_doc.get('status')
        != 'SEATTLE_PHYSICAL_ROAD_CLOSURE_MASKS_PREPARED'
        or dc_doc.get('status')
        != 'SEATTLE_DETERMINISTIC_DC_SITE_MASKS_PREPARED'
        or len(road_doc['masks']) != 7
        or len(dc_doc['masks']) != 17
    ):
        raise RuntimeError(
            'Road/DC frozen mask structure changed'
        )

    if (
        int(j['eligible_dc_proxy_sites']) != 147
        or int(l['pair_route_rows']) != 236544
        or int(l['incident_route_summary_rows']) != 7168
        or int(l['scenario_summary_rows']) != 504
    ):
        raise RuntimeError(
            'Source cohort dimensions changed'
        )

    return docs, road_doc, dc_doc


def read_csv(path):
    with path.open(
        encoding='utf-8-sig',
        newline=''
    ) as f:
        return list(csv.DictReader(f))


def immutable_writer(path, columns):
    temp = path.with_name(
        path.name + '.tmp'
    )

    f = temp.open(
        'w',
        encoding='utf-8',
        newline=''
    )

    writer = csv.DictWriter(
        f,
        fieldnames=columns,
        lineterminator='\n'
    )

    writer.writeheader()
    return f, writer, temp


def finish_writer(path, file, temp):
    file.close()

    if path.exists():
        if (
            path.stat().st_size
            != temp.stat().st_size
            or sha(path) != sha(temp)
        ):
            raise RuntimeError(
                'Refusing overwrite of different output: '
                + str(path)
            )

        temp.unlink()
        return 'IDENTICAL_REUSED'

    os.replace(temp, path)
    return 'CREATED'


def save_audit(document):
    data = (
        json.dumps(
            document,
            ensure_ascii=False,
            sort_keys=True,
            indent=2
        ) + '\n'
    ).encode('utf-8')

    if AUDIT.exists():
        if AUDIT.read_bytes() != data:
            raise RuntimeError(
                'Refusing altered existing audit'
            )
        return 'IDENTICAL_REUSED'

    temp = AUDIT.with_name(
        AUDIT.name + '.tmp'
    )

    temp.write_bytes(data)
    os.replace(temp, AUDIT)

    return 'CREATED'


def f3(x):
    return (
        f'{float(x):.3f}'
        if math.isfinite(float(x))
        else ''
    )


def build_inputs(docs, road_doc, dc_doc):
    g, h, j, k, l = [
        docs[x] for x in 'ghjkl'
    ]

    sites = read_csv(
        checked(
            R / j['eligible_dc_site_csv'],
            j['eligible_dc_site_csv_sha256']
        )
    )

    sites.sort(
        key=lambda x: x['source_id']
    )

    ids = [
        r['source_id'] for r in sites
    ]

    if (
        len(ids) != 147
        or len(set(ids)) != 147
    ):
        raise RuntimeError(
            'Expected 147 unique DC proxy sites'
        )

    index = {
        name: i
        for i, name in enumerate(ids)
    }

    dc_masks = []

    for m in dc_doc['masks']:
        removed = m['removed_source_ids']

        signature = hashlib.sha256(
            '\n'.join(removed).encode('utf-8')
        ).hexdigest()

        if (
            len(set(removed)) != len(removed)
            or len(removed) != int(
                m['removed_site_count']
            )
            or any(
                r not in index
                for r in removed
            )
            or signature
            != m['removed_source_ids_sha256']
        ):
            raise RuntimeError(
                'DC mask altered: '
                + m['mask_id']
            )

        active = np.ones(
            147,
            dtype=bool
        )

        active[
            [index[n] for n in removed]
        ] = False

        if (
            int(active.sum())
            != int(m['surviving_site_count'])
        ):
            raise RuntimeError(
                'DC mask count mismatch'
            )

        dc_masks.append(
            (m, active)
        )

    expected_grid = Counter({
        0.0: 1,
        .10: 3,
        .25: 3,
        .50: 3,
        .75: 3,
        .90: 3,
        1.0: 1
    })

    if Counter(
        float(
            m['target_loss_fraction']
        )
        for m, _ in dc_masks
    ) != expected_grid:
        raise RuntimeError(
            'Unexpected DC mask replicate grid'
        )

    origin_events = read_csv(
        checked(
            R / g['event_summary_csv'],
            g['event_summary_sha256']
        )
    )

    if len(origin_events) != 1024:
        raise RuntimeError(
            'Expected 1024 real incident locations'
        )

    event_ids = [
        r['incident_number']
        for r in origin_events
    ]

    if len(set(event_ids)) != 1024:
        raise RuntimeError(
            'Nonunique incident identifiers'
        )

    event_index = {
        name: i
        for i, name in enumerate(event_ids)
    }

    event_nodes = [
        int(
            r['incident_road_node_osm_id']
        )
        for r in origin_events
    ]

    splits = [
        r['temporal_split']
        for r in origin_events
    ]

    if Counter(splits) != {
        'train': 512,
        'holdout': 512
    }:
        raise RuntimeError(
            'Seattle cohort split changed'
        )

    stations = {}

    pair_path = checked(
        R / g['station_event_csv'],
        g['station_event_sha256']
    )

    with pair_path.open(
        encoding='utf-8-sig',
        newline=''
    ) as f:
        n = 0

        for row in csv.DictReader(f):
            n += 1

            num = int(
                row['station_number_candidate']
            )

            node = int(
                row['station_road_node_osm_id']
            )

            if (
                num in stations
                and stations[num] != node
            ):
                raise RuntimeError(
                    'Station road node conflict'
                )

            stations[num] = node

    if (
        n != 33792
        or len(stations) != 33
    ):
        raise RuntimeError(
            'Original station-pair matrix changed'
        )

    road_ids = [
        m['road_mask_id']
        for m in road_doc['masks']
    ]

    road_events = {
        mask: [None] * 1024
        for mask in road_ids
    }

    p = checked(
        R / l['event_csv'],
        l['event_sha256']
    )

    with p.open(
        encoding='utf-8-sig',
        newline=''
    ) as f:
        seen = 0

        for r in csv.DictReader(f):
            mask = r['road_mask_id']

            if (
                mask not in road_events
                or r['incident_number']
                not in event_index
            ):
                raise RuntimeError(
                    'Unknown road-event pair'
                )

            ix = event_index[
                r['incident_number']
            ]

            if road_events[mask][ix] is not None:
                raise RuntimeError(
                    'Duplicate road-event pair'
                )

            road_events[mask][ix] = r
            seen += 1

    if (
        seen != 7168
        or any(
            any(x is None for x in v)
            for v in road_events.values()
        )
    ):
        raise RuntimeError(
            'Incomplete road-event matrix'
        )

    chosen_out = {
        mask: np.full(
            1024,
            np.inf
        )
        for mask in road_ids
    }

    p = checked(
        R / l['pair_csv'],
        l['pair_sha256']
    )

    with p.open(
        encoding='utf-8-sig',
        newline=''
    ) as f:
        seen = 0

        for r in csv.DictReader(f):
            seen += 1
            mask = r['road_mask_id']

            if (
                mask not in road_events
                or r['incident_number']
                not in event_index
            ):
                raise RuntimeError(
                    'Unknown 0.18L road pair'
                )

            ix = event_index[
                r['incident_number']
            ]

            selected = road_events[
                mask
            ][ix]['adapted_optimal_station_proxy']

            if (
                r['station_proxy_number']
                == selected
            ):
                if (
                    not r['outbound_m']
                    or math.isfinite(
                        chosen_out[mask][ix]
                    )
                ):
                    raise RuntimeError(
                        'Selected outbound path '
                        'missing or duplicated'
                    )

                chosen_out[mask][ix] = float(
                    r['outbound_m']
                )

    if seen != 236544:
        raise RuntimeError(
            'Incomplete road-pair matrix'
        )

    for mask in road_ids:
        for ix, row in enumerate(
            road_events[mask]
        ):
            connected = (
                row[
                    'any_station_roundtrip_reachable'
                ] == 'YES'
            )

            if connected != math.isfinite(
                chosen_out[mask][ix]
            ):
                raise RuntimeError(
                    '0.18L selected station inconsistent'
                )

    scenarios = {}

    p = checked(
        R / l['scenario_csv'],
        l['scenario_sha256']
    )

    with p.open(
        encoding='utf-8-sig',
        newline=''
    ) as f:
        for row in csv.DictReader(f):
            key = (
                row['road_mask_id'],
                row['profile'],
                round(
                    float(
                        row['initial_soc_fraction']
                    ),
                    6
                ),
                int(
                    row['scene_dwell_minutes']
                ),
                row['temporal_split']
            )

            if key in scenarios:
                raise RuntimeError(
                    'Duplicate prior energy scenario'
                )

            scenarios[key] = int(
                row['reserve_safe_adaptive']
            )

    if len(scenarios) != 504:
        raise RuntimeError(
            'Incomplete 0.18L energy reference'
        )

    print(
        'SOURCE_18G_TO_18L_AND_ALL_FROZEN_MASK_SHA256: VERIFIED',
        flush=True
    )

    return (
        sites,
        dc_masks,
        event_ids,
        event_nodes,
        splits,
        stations,
        road_events,
        chosen_out,
        scenarios
    )


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18M ==========',
        flush=True
    )

    docs, roads, dc = load_audits()

    (
        sites,
        dc_masks,
        event_ids,
        event_nodes,
        splits,
        stations,
        road_events,
        chosen_out,
        previous_energy
    ) = build_inputs(
        docs,
        roads,
        dc
    )

    spec = importlib.util.spec_from_file_location(
        'fromncharge_18l',
        IMPL
    )

    helper = importlib.util.module_from_spec(
        spec
    )

    spec.loader.exec_module(
        helper
    )

    road_keys = {
        m['road_mask_id']: [
            helper.parse_mask_key(k)
            for k in m[
                'removed_physical_segment_keys'
            ]
        ]
        for m in roads['masks']
    }

    all_keys = set(
        k
        for arr in road_keys.values()
        for k in arr
    )

    g = docs['g']

    (
        nodes,
        matching,
        weights,
        raw_keys,
        order,
        starts,
        unique_keys,
        base_weights,
        rows,
        cols
    ) = helper.read_graph_and_closure_map(
        all_keys,
        int(g['raw_stored_edge_rows'])
    )

    nums = sorted(
        stations
    )

    station_ix = helper.mapped_indices(
        [
            stations[n]
            for n in nums
        ],
        nodes
    )

    event_ix = helper.mapped_indices(
        event_nodes,
        nodes
    )

    charger_osm = np.array(
        [
            int(
                r['nearest_osm_node_id']
            )
            for r in sites
        ],
        dtype=np.int64
    )

    lookup = np.searchsorted(
        nodes,
        charger_osm
    )

    found = np.zeros(
        147,
        dtype=bool
    )

    inside = lookup < len(nodes)

    found[inside] = (
        nodes[lookup[inside]]
        == charger_osm[inside]
    )

    charger_ix = np.where(
        found,
        lookup,
        -1
    ).astype(np.int32)

    print(
        'DC_SOURCES_IN_ROUTING_GRAPH:',
        int(found.sum()),
        '/147',
        flush=True
    )

    slices = {
        'all': np.arange(
            1024,
            dtype=np.int32
        ),
        'train': np.flatnonzero(
            np.asarray(splits) == 'train'
        ),
        'holdout': np.flatnonzero(
            np.asarray(splits) == 'holdout'
        )
    }

    grid = [
        (p, float(s), int(d))
        for p in (
            'scenario_M',
            'scenario_H'
        )
        for d in sorted(
            docs['h']['dwell_minutes_grid']
        )
        for s in sorted(
            docs['h']['soc_grid']
        )
    ]

    if (
        len(grid) != 24
        or any(
            len(slices[x]) != n
            for x, n in (
                ('all', 1024),
                ('train', 512),
                ('holdout', 512)
            )
        )
    ):
        raise RuntimeError(
            'Energy grid or split changed'
        )

    ec = [
        'road_mask_id',
        'site_mask_id',
        'incident_number',
        'temporal_split',
        'adapted_station_proxy',
        'candidate_dc_sites_surviving',
        'dc_sites_in_selected_station_strong_component',
        'postincident_dc_opportunity',
        'nearest_eligible_dc_source_id',
        'station_to_incident_m',
        'incident_to_eligible_dc_m',
        'station_incident_dc_precharge_path_m',
        'dc_to_origin_station_topologically_reachable',
        'direct_nocharge_roundtrip_m',
        'real_charger_available_observed',
        'real_ev_mission_observed'
    ]

    sc = [
        'road_mask_id',
        'road_loss_fraction',
        'site_mask_id',
        'site_loss_fraction',
        'profile',
        'initial_soc_fraction',
        'scene_dwell_minutes',
        'temporal_split',
        'events',
        'available_dc_proxy_sites',
        'dc_opportunity_reachable_events',
        'dc_arrival_reserve_safe_events',
        'direct_nocharge_reserve_safe_events',
        'charging_completion_or_charge_time_modelled',
        'fixed_pilot_not_population_ci'
    ]

    cc = [
        'road_mask_id',
        'road_loss_fraction',
        'site_mask_id',
        'site_loss_fraction',
        'remaining_dc_proxy_sites',
        'road_reachable_incidents',
        'dc_opportunity_incidents',
        'dc_arrival_distance_median_m',
        'dc_arrival_distance_p90_m',
        'zero_site_control',
        'real_dc_operation_observed'
    ]

    ef, ew, et = immutable_writer(
        EVENT,
        ec
    )

    sf, sw, st = immutable_writer(
        SCEN,
        sc
    )

    cf, cw, ct = immutable_writer(
        CELL,
        cc
    )

    counts = Counter()
    cell_rows = {}
    scenario_counts = {}
    independent_qa = 0

    for road in roads['masks']:
        mid = road['road_mask_id']

        print(
            '\n========== ROAD MASK:',
            mid,
            '==========',
            flush=True
        )

        (
            graph,
            reverse,
            closed,
            _
        ) = helper.build_masked_graph(
            road,
            road_keys[mid],
            matching,
            weights,
            raw_keys,
            order,
            starts,
            unique_keys,
            base_weights,
            rows,
            cols,
            len(nodes)
        )

        n_components, labels = connected_components(
            graph,
            directed=True,
            connection='strong',
            return_labels=True
        )

        ix_by_station = {
            n: i
            for i, n in enumerate(nums)
        }

        chosen = np.array(
            [
                ix_by_station[
                    int(
                        r['adapted_optimal_station_proxy']
                    )
                ]
                if r['adapted_optimal_station_proxy']
                else -1
                for r in road_events[mid]
            ],
            dtype=np.int32
        )

        reachable = chosen >= 0

        station_component = labels[
            station_ix
        ]

        event_component = labels[
            event_ix
        ]

        charger_component = np.full(
            147,
            -1,
            dtype=np.int32
        )

        charger_component[found] = labels[
            charger_ix[found]
        ]

        if np.any(
            event_component[reachable]
            != station_component[
                chosen[reachable]
            ]
        ):
            raise RuntimeError(
                '0.18L reachability differs '
                'from strong connectivity'
            )

        print(
            'STRONG_COMPONENTS:',
            n_components,
            'ROAD_REACHABLE_EVENTS:',
            int(reachable.sum()),
            '/1024',
            flush=True
        )

        # Independent direction check.
        # Never use a missing graph node (-1).

        if closed == 0:
            valid_chargers = charger_ix[
                found
            ]

            if len(valid_chargers) == 0:
                raise RuntimeError(
                    'No routable charger candidates'
                )

            for incident_node in event_ix[:2]:
                direct = dijkstra(
                    graph,
                    directed=True,
                    indices=int(incident_node)
                )

                for charger_node in valid_chargers[:2]:
                    dual = dijkstra(
                        reverse,
                        directed=True,
                        indices=int(charger_node)
                    )

                    a = direct[
                        charger_node
                    ]

                    b = dual[
                        incident_node
                    ]

                    if (
                        np.isfinite(a)
                        != np.isfinite(b)
                        or (
                            np.isfinite(a)
                            and abs(a-b) > .002
                        )
                    ):
                        raise RuntimeError(
                            'Independent direction mismatch'
                        )

                    independent_qa += 1

            print(
                'INDEPENDENT_DC_DIRECTION_CHECKS:',
                independent_qa,
                'PASSED',
                flush=True
            )

        needed = sorted(
            set(
                station_component[
                    chosen[reachable]
                ].tolist()
            )
        )

        for smask, active in dc_masks:
            sid = smask['mask_id']

            near = np.full(
                1024,
                np.inf
            )

            chosen_source_node = np.full(
                1024,
                -1,
                dtype=np.int32
            )

            same_scc_counts = np.zeros(
                1024,
                dtype=np.int32
            )

            active_pos = np.flatnonzero(
                active & found
            )

            # Find the nearest available DC
            # within the selected origin station's
            # strongly connected road component.

            for component in needed:
                relevant = active_pos[
                    charger_component[
                        active_pos
                    ] == component
                ]

                evt = np.flatnonzero(
                    reachable
                    & (
                        event_component
                        == component
                    )
                )

                same_scc_counts[evt] = len(
                    relevant
                )

                if (
                    len(relevant) == 0
                    or len(evt) == 0
                ):
                    continue

                origins = np.unique(
                    charger_ix[relevant]
                )

                (
                    distances,
                    predecessors,
                    origins_selected
                ) = dijkstra(
                    reverse,
                    directed=True,
                    indices=origins,
                    min_only=True,
                    return_predecessors=True
                )

                near[evt] = distances[
                    event_ix[evt]
                ]

                chosen_source_node[evt] = (
                    origins_selected[
                        event_ix[evt]
                    ]
                )

                del (
                    distances,
                    predecessors,
                    origins_selected
                )

            has_dc = (
                reachable
                & np.isfinite(near)
            )

            if np.any(
                has_dc
                & (
                    same_scc_counts == 0
                )
            ):
                raise RuntimeError(
                    'Reachable DC without '
                    'eligible active source'
                )

            site_by_node = {}

            for ki in active_pos:
                if (
                    charger_component[ki]
                    in needed
                ):
                    site_by_node.setdefault(
                        int(charger_ix[ki]),
                        sites[ki]['source_id']
                    )

            for ix, eid in enumerate(
                event_ids
            ):
                if (
                    has_dc[ix]
                    and int(
                        chosen_source_node[ix]
                    ) not in site_by_node
                ):
                    raise RuntimeError(
                        'Dijkstra source not active'
                    )

                station_name = (
                    nums[chosen[ix]]
                    if reachable[ix]
                    else ''
                )

                outbound = float(
                    chosen_out[mid][ix]
                )

                ew.writerow({
                    'road_mask_id': mid,
                    'site_mask_id': sid,
                    'incident_number': eid,
                    'temporal_split': splits[ix],
                    'adapted_station_proxy':
                        station_name,
                    'candidate_dc_sites_surviving':
                        int(active.sum()),
                    'dc_sites_in_selected_station_strong_component':
                        int(same_scc_counts[ix]),
                    'postincident_dc_opportunity':
                        'YES'
                        if has_dc[ix]
                        else 'NO',
                    'nearest_eligible_dc_source_id':
                        site_by_node.get(
                            int(
                                chosen_source_node[ix]
                            ),
                            ''
                        )
                        if has_dc[ix]
                        else '',
                    'station_to_incident_m':
                        f3(outbound),
                    'incident_to_eligible_dc_m':
                        f3(near[ix]),
                    'station_incident_dc_precharge_path_m':
                        f3(
                            outbound + near[ix]
                        ),
                    'dc_to_origin_station_topologically_reachable':
                        'YES'
                        if has_dc[ix]
                        else 'NO',
                    'direct_nocharge_roundtrip_m':
                        road_events[mid][ix][
                            'adapted_optimal_roundtrip_m'
                        ],
                    'real_charger_available_observed':
                        'NO',
                    'real_ev_mission_observed':
                        'NO'
                })

                counts['events'] += 1

            ds = near[has_dc]

            cell = {
                'road_mask_id': mid,
                'road_loss_fraction':
                    road[
                        'target_physical_segment_loss_fraction'
                    ],
                'site_mask_id': sid,
                'site_loss_fraction':
                    smask[
                        'target_loss_fraction'
                    ],
                'remaining_dc_proxy_sites':
                    int(active.sum()),
                'road_reachable_incidents':
                    int(reachable.sum()),
                'dc_opportunity_incidents':
                    int(has_dc.sum()),
                'dc_arrival_distance_median_m':
                    f3(np.median(ds))
                    if len(ds)
                    else '',
                'dc_arrival_distance_p90_m':
                    f3(np.quantile(ds, .9))
                    if len(ds)
                    else '',
                'zero_site_control':
                    'YES'
                    if not active.any()
                    else 'NO',
                'real_dc_operation_observed':
                    'NO'
            }

            cw.writerow(cell)

            cell_rows[
                (mid, sid)
            ] = cell

            counts['cells'] += 1

            for profile, soc, dwell in grid:
                cfg = docs['h']['profiles'][
                    profile
                ]

                budget = (
                    float(
                        cfg['battery_kwh']
                    )
                    * (
                        soc - float(
                            cfg[
                                'reserve_soc_fraction'
                            ]
                        )
                    )
                )

                aux = (
                    float(
                        cfg['scene_aux_kw']
                    )
                    * dwell / 60.0
                )

                required = (
                    (
                        chosen_out[mid]
                        + near
                    )
                    * float(
                        cfg[
                            'traction_kwh_per_km'
                        ]
                    ) / 1000.0
                    + aux
                )

                arrival_safe = (
                    has_dc
                    & (
                        required
                        <= budget + 1e-10
                    )
                )

                for split, ix in slices.items():
                    key = (
                        mid,
                        profile,
                        round(soc, 6),
                        dwell,
                        split
                    )

                    if key not in previous_energy:
                        raise RuntimeError(
                            '0.18L energy benchmark missing'
                        )

                    row = {
                        'road_mask_id': mid,
                        'road_loss_fraction':
                            road[
                                'target_physical_segment_loss_fraction'
                            ],
                        'site_mask_id': sid,
                        'site_loss_fraction':
                            smask[
                                'target_loss_fraction'
                            ],
                        'profile': profile,
                        'initial_soc_fraction':
                            f'{soc:.6f}',
                        'scene_dwell_minutes':
                            dwell,
                        'temporal_split': split,
                        'events': len(ix),
                        'available_dc_proxy_sites':
                            int(active.sum()),
                        'dc_opportunity_reachable_events':
                            int(
                                has_dc[ix].sum()
                            ),
                        'dc_arrival_reserve_safe_events':
                            int(
                                arrival_safe[ix].sum()
                            ),
                        'direct_nocharge_reserve_safe_events':
                            previous_energy[key],
                        'charging_completion_or_charge_time_modelled':
                            'NO',
                        'fixed_pilot_not_population_ci':
                            'YES'
                    }

                    sw.writerow(row)

                    scenario_counts[
                        (
                            mid,
                            sid,
                            profile,
                            soc,
                            dwell,
                            split
                        )
                    ] = row[
                        'dc_arrival_reserve_safe_events'
                    ]

                    counts['scenarios'] += 1

            print(
                'JOINT_CELL:',
                mid,
                sid,
                'SURVIVING_DC:',
                int(active.sum()),
                'TOPOLOGY_OPPORTUNITIES:',
                int(has_dc.sum()),
                flush=True
            )

        del graph, reverse, labels
        gc.collect()

    expected = (
        121856,
        8568,
        119
    )

    actual = (
        counts['events'],
        counts['scenarios'],
        counts['cells']
    )

    if actual != expected:
        raise RuntimeError(
            'Joint matrix dimensions mismatch'
        )

    dc_info = [
        m for m, _ in dc_masks
    ]

    # Increasing nested site loss cannot
    # increase charger opportunity.

    for road in roads['masks']:
        mid = road['road_mask_id']

        for rep in (0, 1, 2):
            seq = sorted(
                (
                    m for m in dc_info
                    if int(
                        m['replicate']
                    ) == rep
                ),
                key=lambda m: float(
                    m['target_loss_fraction']
                )
            )

            prev_count = 1025
            prev_safes = {}

            for m in seq:
                count = int(
                    cell_rows[
                        (
                            mid,
                            m['mask_id']
                        )
                    ]['dc_opportunity_incidents']
                )

                if count > prev_count:
                    raise RuntimeError(
                        'Nested DC loss increased opportunity'
                    )

                prev_count = count

                for profile, soc, dwell in grid:
                    for split in slices:
                        key = (
                            profile,
                            soc,
                            dwell,
                            split
                        )

                        current = scenario_counts[
                            (
                                mid,
                                m['mask_id'],
                                *key
                            )
                        ]

                        if (
                            key in prev_safes
                            and current > prev_safes[key]
                        ):
                            raise RuntimeError(
                                'Nested loss increased '
                                'reserve-safe arrival'
                            )

                        prev_safes[key] = current

    for cell in cell_rows.values():
        if (
            float(
                cell['site_loss_fraction']
            ) == 1.0
            and int(
                cell['dc_opportunity_incidents']
            ) != 0
        ):
            raise RuntimeError(
                'All-site-loss control failed'
            )

    print(
        'NESTED_SITE_LOSS_REACHABILITY_AND_RESERVE_MONOTONICITY: PASSED',
        flush=True
    )

    e_status = finish_writer(
        EVENT,
        ef,
        et
    )

    s_status = finish_writer(
        SCEN,
        sf,
        st
    )

    c_status = finish_writer(
        CELL,
        cf,
        ct
    )

    report = {
        'stage': '0.18M',
        'status':
            'SEATTLE_119_JOINT_ROAD_DC_TOPOLOGY_OPPORTUNITY_AUDITED',
        'source_18g_sha256':
            sha(P['g']),
        'source_18h_sha256':
            sha(P['h']),
        'source_18j_sha256':
            sha(P['j']),
        'source_18k_sha256':
            sha(P['k']),
        'source_18l_sha256':
            sha(P['l']),
        'source_18l_implementation_sha256':
            sha(IMPL),
        'road_graph_sha256':
            docs['l']['road_graph_sha256'],
        'road_mask_count':
            len(roads['masks']),
        'dc_mask_count':
            len(dc_masks),
        'joint_cells':
            counts['cells'],
        'joint_event_rows':
            counts['events'],
        'joint_scenario_split_rows':
            counts['scenarios'],
        'station_proxies':
            33,
        'historical_incident_coordinates':
            1024,
        'candidate_dc_sources':
            147,
        'dc_sources_in_routing_graph':
            int(found.sum()),
        'independent_direction_check_pairs':
            independent_qa,
        'event_csv':
            str(EVENT.relative_to(R)),
        'event_sha256':
            sha(EVENT),
        'scenario_csv':
            str(SCEN.relative_to(R)),
        'scenario_sha256':
            sha(SCEN),
        'cell_csv':
            str(CELL.relative_to(R)),
        'cell_sha256':
            sha(CELL),
        'science_contract': {
            'dc_candidate':
                'AFDC metadata proxy, not live charger or connector validation',
            'route':
                'Adaptive shortest same-station roundtrip under road closure, followed by directed incident-to-active-DC routing within station SCC',
            'reserve':
                'Reserve checked at DC arrival; postcharge mission not modelled',
            'site_loss_units':
                'Source IDs, not individual ports',
            'road_loss_units':
                'Physical road segments and all stored directions',
            'observed_dispatch_origin':
                False,
            'observed_emergency_ev_mission':
                False,
            'observed_charging_session':
                False,
            'actual_closures':
                False,
            'pilot_population_representative':
                False,
            'no_prior_results_overwritten':
                True,
            'no_manuscript_updated_here':
                True
        }
    }

    a_status = save_audit(
        report
    )

    print(
        '\n========== FINAL 0.18M ==========',
        flush=True
    )

    print(
        'STATUS:',
        report['status']
    )
    print(
        'JOINT_CELLS:',
        counts['cells']
    )
    print(
        'JOINT_EVENT_ROWS:',
        counts['events']
    )
    print(
        'JOINT_SCENARIO_SPLIT_ROWS:',
        counts['scenarios']
    )
    print(
        'INDEPENDENT_DIRECTION_CHECKS:',
        independent_qa
    )
    print('EVENT_CSV_STATUS:', e_status)
    print('SCENARIO_CSV_STATUS:', s_status)
    print('CELL_CSV_STATUS:', c_status)
    print('AUDIT_STATUS:', a_status)
    print('EVENT_SHA256:', sha(EVENT))
    print('SCENARIO_SHA256:', sha(SCEN))
    print('CELL_SHA256:', sha(CELL))
    print('AUDIT_SHA256:', sha(AUDIT))
    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('CHARGING_COMPLETION_MODELLED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
