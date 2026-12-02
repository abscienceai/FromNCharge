#!/usr/bin/env python3
"""FromNCharge 0.18L — road-only counterfactual Seattle pilot.

Seven precommitted physical-segment masks, same 33 official reference station
proxies and 1024 genuine 2025 incident locations. Directed road weights = metres.
No real dispatch assignment, no observed EV fleet, no observed road failures.
"""
import csv
import gc
import hashlib
import json
import math
import os
import sqlite3
from collections import Counter
from pathlib import Path

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'
G = T / 'stage18g_seattle_directed_roundtrip_audit.json'
H = T / 'stage18h_seattle_energy_envelope_audit.json'
I = T / 'stage18i_seattle_paired_mechanism_audit.json'
J = T / 'stage18j_seattle_disruption_design_audit.json'
K = T / 'stage18k_seattle_physical_road_mask_audit.json'
DB = ROOT / 'data/processed/roads/seattle/seattle_roads.sqlite3'

PAIR_OUT = T / 'stage18l_seattle_mask_station_incident_routes.csv'
EVENT_OUT = T / 'stage18l_seattle_mask_incident_route_summary.csv'
SCEN_OUT = T / 'stage18l_seattle_road_energy_scenarios.csv'
MASK_SUM_OUT = T / 'stage18l_seattle_road_mask_summary.csv'
AUDIT_OUT = T / 'stage18l_seattle_road_disruption_audit.json'


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def require_audit(p, status):
    if not p.is_file():
        raise RuntimeError('Missing upstream audit: ' + str(p))
    obj = json.loads(p.read_text(encoding='utf-8'))
    if obj.get('status') != status:
        raise RuntimeError('Wrong upstream status: ' + str(p))
    return obj


def require_csv(relative_path, digest):
    p = ROOT / relative_path
    if not p.is_file() or sha(p) != digest:
        raise RuntimeError('Source CSV SHA256 mismatch: ' + str(p))
    with p.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def f3(x):
    return f'{float(x):.3f}' if math.isfinite(float(x)) else ''


def f6(x):
    return f'{float(x):.6f}' if math.isfinite(float(x)) else ''


def writer_open(p, headers):
    tmp = p.with_name(p.name + '.tmp')
    stream = tmp.open('w', encoding='utf-8', newline='')
    writer = csv.DictWriter(
        stream, fieldnames=headers, lineterminator='\n'
    )
    writer.writeheader()
    return stream, writer, tmp


def writer_finish(p, stream, tmp):
    stream.close()
    if p.exists():
        if (
            p.stat().st_size != tmp.stat().st_size
            or sha(p) != sha(tmp)
        ):
            raise RuntimeError('Immutable result differs: ' + str(p))
        tmp.unlink()
        return 'IDENTICAL_REUSED'
    os.replace(tmp, p)
    return 'CREATED'


def save_json(p, obj):
    payload = (
        json.dumps(
            obj, ensure_ascii=False, sort_keys=True, indent=2
        ) + '\n'
    ).encode('utf-8')
    if p.is_file():
        if p.read_bytes() != payload:
            raise RuntimeError('Immutable audit differs: ' + str(p))
        return 'IDENTICAL_REUSED'
    tmp = p.with_name(p.name + '.tmp')
    tmp.write_bytes(payload)
    os.replace(tmp, p)
    return 'CREATED'


def parse_mask_key(s):
    bits = s.split(':')
    if len(bits) != 4:
        raise RuntimeError('Malformed physical key: ' + s)
    k = tuple(map(int, bits))
    if k[2] >= k[3] or k[0] <= 0:
        raise RuntimeError('Invalid physical key: ' + s)
    if ':'.join(map(str, k)) != s:
        raise RuntimeError('Noncanonical physical key: ' + s)
    return k


def load_sources():
    g = require_audit(
        G,
        'SEATTLE_33_STATION_1024_INCIDENT_DIRECTED_ROUNDTRIP_PILOT_AUDITED'
    )
    h = require_audit(
        H,
        'SEATTLE_24_SCENARIO_TRANSFERRED_ENERGY_ENVELOPE_PILOT_AUDITED'
    )
    i = require_audit(
        I,
        'SEATTLE_PAIRED_ASSIGNMENT_CONTINUOUS_SOC_THRESHOLDS_AUDITED'
    )
    j = require_audit(
        J,
        'SEATTLE_DC_PROXY_AND_PAIRED_DISRUPTION_DESIGN_AUDITED'
    )
    k = require_audit(
        K,
        'SEATTLE_PHYSICAL_ROAD_MASK_DESIGN_AUDITED'
    )

    checks = [
        (h['source_18g_audit_sha256'], sha(G)),
        (i['upstream_18g_audit_sha256'], sha(G)),
        (i['upstream_18h_audit_sha256'], sha(H)),
        (j['upstream_18i_sha256'], sha(I)),
        (k['source_18g_audit_sha256'], sha(G)),
        (k['source_18i_audit_sha256'], sha(I)),
        (k['source_18j_audit_sha256'], sha(J)),
        (
            k['source_road_sqlite_sha256'],
            g['source_road_graph_sha256']
        ),
    ]

    if not all(a == b for a, b in checks):
        raise RuntimeError('18G-K audit lineage failure')

    mask_path = ROOT / k['mask_file']
    if (
        not mask_path.is_file()
        or sha(mask_path) != k['mask_file_sha256']
    ):
        raise RuntimeError(
            'Frozen physical masks SHA256 mismatch'
        )

    mask_doc = json.loads(
        mask_path.read_text(encoding='utf-8')
    )

    if mask_doc.get('status') != (
        'SEATTLE_PHYSICAL_ROAD_CLOSURE_MASKS_PREPARED'
    ):
        raise RuntimeError(
            'Frozen physical mask status mismatch'
        )

    masks = mask_doc['masks']

    if (
        len(masks) != 7
        or int(k['physical_road_mask_count']) != 7
    ):
        raise RuntimeError('Unexpected road mask count')

    expected_counts = Counter({
        0.0: 1,
        0.001: 3,
        0.005: 3
    })

    if Counter(
        float(x['target_physical_segment_loss_fraction'])
        for x in masks
    ) != expected_counts:
        raise RuntimeError(
            'Road mask design levels changed'
        )

    if (
        not DB.is_file()
        or sha(DB) != g['source_road_graph_sha256']
    ):
        raise RuntimeError(
            'Directed road SQLite SHA256 changed'
        )

    if int(g['raw_stored_edge_rows']) != 3605778:
        raise RuntimeError('Stored edge count changed')

    routes = require_csv(
        g['event_summary_csv'],
        g['event_summary_sha256']
    )
    base_pairs = require_csv(
        g['station_event_csv'],
        g['station_event_sha256']
    )
    old_summaries = require_csv(
        h['summary_csv'],
        h['summary_csv_sha256']
    )

    if (
        len(routes) != 1024
        or len(base_pairs) != 33792
        or len(old_summaries) != 24
    ):
        raise RuntimeError(
            'Unexpected 18G/18H source dimensions'
        )

    station_map = {}
    pair_map = {}
    event_nodes = {}

    for r in routes:
        eid = r['incident_number']
        if eid in event_nodes:
            raise RuntimeError('Duplicate incident ID')
        event_nodes[eid] = int(
            r['incident_road_node_osm_id']
        )

    for p in base_pairs:
        eid = p['incident_number']
        sid = int(p['station_number_candidate'])
        key = (eid, sid)

        if key in pair_map:
            raise RuntimeError(
                'Duplicate original station/event pair'
            )

        pair_map[key] = p
        sn = int(p['station_road_node_osm_id'])

        if sid in station_map and station_map[sid] != sn:
            raise RuntimeError(
                'Station node ID inconsistent'
            )

        station_map[sid] = sn

        if event_nodes.get(eid) != int(
            p['incident_road_node_osm_id']
        ):
            raise RuntimeError(
                'Event node ID inconsistent'
            )

    station_numbers = sorted(station_map)

    if (
        len(station_numbers) != 33
        or len(pair_map) != 33 * 1024
    ):
        raise RuntimeError(
            '33 x 1024 design mismatch'
        )

    if Counter(
        r['temporal_split'] for r in routes
    ) != {'train': 512, 'holdout': 512}:
        raise RuntimeError(
            'Training/holdout cohort changed'
        )

    if h['event_scenario_rows'] != 24576:
        raise RuntimeError(
            'Energy scenario provenance changed'
        )

    key_groups = {}

    for m in masks:
        keys = [
            parse_mask_key(s)
            for s in m['removed_physical_segment_keys']
        ]

        if (
            len(keys) != m['removed_physical_segment_count']
            or len(set(keys)) != len(keys)
        ):
            raise RuntimeError(
                'Mask physical-key count or uniqueness mismatch'
            )

        signature = hashlib.sha256(
            '\n'.join(
                m['removed_physical_segment_keys']
            ).encode('utf-8')
        ).hexdigest()

        if signature != m['removed_key_list_sha256']:
            raise RuntimeError(
                'Individual road mask list checksum mismatch'
            )

        key_groups[m['road_mask_id']] = keys

    print(
        'UPSTREAM_SHA256_AND_7_FROZEN_PHYSICAL_MASKS: VERIFIED',
        flush=True
    )

    return (
        g, h, i, j, k, masks, key_groups,
        routes, pair_map, station_numbers,
        station_map, old_summaries
    )


def read_graph_and_closure_map(keys_union, expected_edges):
    print(
        '[LIVE] Reading Seattle directed network and matching closure keys',
        flush=True
    )

    src = np.empty(expected_edges, dtype=np.int64)
    dst = np.empty(expected_edges, dtype=np.int64)
    weight = np.empty(expected_edges, dtype=np.float64)

    matching = {k: [] for k in keys_union}

    db = sqlite3.connect(
        DB.as_uri() + '?mode=ro',
        uri=True,
        timeout=40
    )
    db.execute('PRAGMA query_only=ON')

    pos = 0

    try:
        cursor = db.execute(
            'SELECT osm_way_id, segment_index, '
            'from_node, to_node, length_m FROM road_edges'
        )

        while True:
            batch = cursor.fetchmany(100000)
            if not batch:
                break

            for way, seg, u, v, length in batch:
                if pos >= expected_edges:
                    raise RuntimeError(
                        'More graph rows than audited'
                    )

                if any(
                    x is None
                    for x in (way, seg, u, v, length)
                ):
                    raise RuntimeError(
                        'Null road identity/weight'
                    )

                src[pos] = int(u)
                dst[pos] = int(v)
                weight[pos] = float(length)

                lo, hi = (
                    (int(u), int(v))
                    if u < v
                    else (int(v), int(u))
                )

                key = (
                    int(way),
                    int(seg),
                    lo,
                    hi
                )

                if key in matching:
                    matching[key].append(pos)

                pos += 1

            if pos % 500000 < len(batch):
                print(
                    'NETWORK_EDGES_READ:',
                    pos,
                    flush=True
                )

    finally:
        db.close()

    if (
        pos != expected_edges
        or not np.all(np.isfinite(weight))
        or np.any(weight <= 0)
    ):
        raise RuntimeError(
            'Graph edge data integrity failed'
        )

    unmatched = [
        k for k, arr in matching.items()
        if not arr
    ]

    if unmatched:
        raise RuntimeError(
            'Some frozen physical closure segments absent: '
            + repr(unmatched[:3])
        )

    if any(len(v) > 2 for v in matching.values()):
        raise RuntimeError(
            'Unexpected >2 stored arcs for physical segment'
        )

    print(
        'CLOSURE_KEYS_MATCHED_TO_GRAPH:',
        len(matching),
        flush=True
    )

    nodes = np.unique(
        np.concatenate((src, dst))
    )
    n = len(nodes)

    if not (0 < n < (1 << 31)):
        raise RuntimeError(
            'Unsupported graph size'
        )

    r = np.searchsorted(
        nodes, src
    ).astype(np.int32)

    c = np.searchsorted(
        nodes, dst
    ).astype(np.int32)

    del src, dst
    gc.collect()

    raw_key = (
        r.astype(np.int64) * n
        + c.astype(np.int64)
    )

    del r, c

    order = np.argsort(
        raw_key, kind='stable'
    )

    sorted_keys = raw_key[order]

    starts = np.flatnonzero(
        np.r_[
            True,
            sorted_keys[1:] != sorted_keys[:-1]
        ]
    )

    unique_keys = sorted_keys[starts]

    base_weights = np.minimum.reduceat(
        weight[order],
        starts
    )

    del sorted_keys
    gc.collect()

    duplicate_excess = (
        expected_edges - len(unique_keys)
    )

    if duplicate_excess != 2:
        raise RuntimeError(
            'Parallel directed-edge collapse differs from 18G'
        )

    pair_rows = (
        unique_keys // n
    ).astype(np.int32)

    pair_cols = (
        unique_keys % n
    ).astype(np.int32)

    print(
        'GRAPH_NODES:',
        n,
        'UNIQUE_DIRECTED_PAIRS:',
        len(unique_keys),
        flush=True
    )

    return (
        nodes, matching, weight, raw_key,
        order, starts, unique_keys,
        base_weights, pair_rows, pair_cols
    )


def mapped_indices(values, nodes):
    ids = np.asarray(
        values, dtype=np.int64
    )
    pos = np.searchsorted(nodes, ids)

    if (
        np.any(pos >= len(nodes))
        or not np.array_equal(
            nodes[pos], ids
        )
    ):
        raise RuntimeError(
            'Station/event node is absent from graph'
        )

    return pos.astype(np.int32)


def build_masked_graph(
    mask, keys, matching,
    weight, raw_key, order, starts,
    unique_keys, base_weights,
    rows, cols, n
):
    raw_closed = np.fromiter(
        (
            index
            for key in keys
            for index in matching[key]
        ),
        dtype=np.int32
    )

    expected_removed = int(
        mask['removed_stored_directed_arc_rows']
    )

    if (
        len(raw_closed) != expected_removed
        or len(set(raw_closed.tolist())) != len(raw_closed)
    ):
        raise RuntimeError(
            'Directed edge count inconsistent with physical mask: '
            + mask['road_mask_id']
        )

    removed = np.zeros(
        len(weight), dtype=bool
    )
    removed[raw_closed] = True

    w = base_weights.copy()

    if len(raw_closed):
        touched = np.unique(
            np.searchsorted(
                unique_keys,
                raw_key[raw_closed]
            )
        )

        for gi in touched:
            end = (
                starts[gi + 1]
                if gi + 1 < len(starts)
                else len(order)
            )

            raw_positions = order[
                starts[gi]:end
            ]

            surviving = raw_positions[
                ~removed[raw_positions]
            ]

            w[gi] = (
                float(np.min(weight[surviving]))
                if len(surviving)
                else 0.0
            )

    alive = w > 0

    graph = csr_matrix(
        (
            w[alive],
            (rows[alive], cols[alive])
        ),
        shape=(n, n),
        dtype=np.float64
    )

    graph.sum_duplicates()
    graph.sort_indices()

    if (
        graph.nnz != int(np.count_nonzero(alive))
        or np.any(graph.data <= 0)
    ):
        raise RuntimeError(
            'Directed masked-graph CSR consistency failure'
        )

    reverse = graph.transpose().tocsr()
    reverse.sort_indices()

    return (
        graph,
        reverse,
        len(raw_closed),
        int(graph.nnz)
    )


def compute_distances(
    graph, reverse, station_indices,
    event_indices, mask_id
):
    s = len(station_indices)
    e = len(event_indices)

    outbound = np.empty(
        (s, e), dtype=np.float64
    )
    inbound = np.empty(
        (s, e), dtype=np.float64
    )

    for k, origin in enumerate(
        station_indices
    ):
        fwd = dijkstra(
            graph,
            indices=int(origin),
            directed=True
        )

        rev = dijkstra(
            reverse,
            indices=int(origin),
            directed=True
        )

        outbound[k, :] = fwd[event_indices]
        inbound[k, :] = rev[event_indices]

        del fwd, rev

        if (
            (k + 1) % 5 == 0
            or k == 0
            or k + 1 == s
        ):
            print(
                'MASK_ROUTED_STATIONS:',
                mask_id,
                k + 1,
                '/',
                s,
                flush=True
            )

    return outbound, inbound


def check_control(
    outbound, inbound, routes,
    pairs, station_numbers
):
    sn_index = {
        sid: k
        for k, sid in enumerate(station_numbers)
    }

    for j, route in enumerate(routes):
        incident = route['incident_number']

        for sid in station_numbers:
            k = sn_index[sid]
            row = pairs[(incident, sid)]

            a = outbound[k, j]
            b = inbound[k, j]

            if not (
                np.isfinite(a)
                and np.isfinite(b)
            ):
                raise RuntimeError(
                    'Control reachability differs from 18G'
                )

            if (
                abs(
                    a - float(row['outbound_m'])
                ) > .00055
                or abs(
                    b - float(
                        row[
                            'incident_to_same_station_return_m'
                        ]
                    )
                ) > .00055
                or abs(
                    a + b - float(
                        row['same_station_roundtrip_m']
                    )
                ) > .00055
            ):
                raise RuntimeError(
                    '0-road exact route replay differs from 18G: '
                    + incident
                    + '/'
                    + str(sid)
                )

        both = (
            outbound[:, j]
            + inbound[:, j]
        )
        winner = int(np.argmin(both))

        if (
            station_numbers[winner]
            != int(
                route[
                    'minimum_same_station_roundtrip_station_number'
                ]
            )
            or abs(
                both[winner] - float(
                    route[
                        'minimum_same_station_roundtrip_total_m'
                    ]
                )
            ) > .00055
        ):
            raise RuntimeError(
                'Control chosen station mismatches 18G: '
                + incident
            )

    print(
        'CONTROL_33792_DIRECTED_ROUTE_PAIRS: REPLAYED_18G_TO_0.001M',
        flush=True
    )


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18L ==========',
        flush=True
    )

    (
        g, h, i, j, k, masks, key_groups,
        routes, pair_map, station_numbers,
        station_map, old_summaries
    ) = load_sources()

    all_keys = set(
        key
        for group in key_groups.values()
        for key in group
    )

    (
        nodes, matching, weight, raw_key,
        order, starts, unique_keys,
        base_weights, pair_rows, pair_cols
    ) = read_graph_and_closure_map(
        all_keys,
        int(g['raw_stored_edge_rows'])
    )

    station_indices = mapped_indices(
        [
            station_map[s]
            for s in station_numbers
        ],
        nodes
    )

    incident_indices = mapped_indices(
        [
            int(r['incident_road_node_osm_id'])
            for r in routes
        ],
        nodes
    )

    profiles = h['profiles']
    soc_values = sorted(
        float(x)
        for x in h['soc_grid']
    )
    dwell_values = sorted(
        int(x)
        for x in h['dwell_minutes_grid']
    )

    if (
        set(profiles) != {'scenario_M', 'scenario_H'}
        or len(soc_values)
        * len(dwell_values)
        * len(profiles) != 24
    ):
        raise RuntimeError(
            'Transferred SF energy assumption grid changed'
        )

    station_number_to_index = {
        s: k
        for k, s in enumerate(station_numbers)
    }

    original_idx = np.asarray(
        [
            station_number_to_index[
                int(
                    r[
                        'minimum_same_station_roundtrip_station_number'
                    ]
                )
            ]
            for r in routes
        ],
        dtype=np.int32
    )

    baseline_m = np.asarray(
        [
            float(
                r[
                    'minimum_same_station_roundtrip_total_m'
                ]
            )
            for r in routes
        ]
    )

    splits = [
        r['temporal_split']
        for r in routes
    ]

    all_idx = np.arange(len(routes))

    split_indices = {
        'all': all_idx,
        'train': np.flatnonzero(
            np.asarray(splits) == 'train'
        ),
        'holdout': np.flatnonzero(
            np.asarray(splits) == 'holdout'
        )
    }

    if (
        len(split_indices['train']) != 512
        or len(split_indices['holdout']) != 512
    ):
        raise RuntimeError(
            'Unexpected pilot split dimensions'
        )

    pair_headers = [
        'road_mask_id',
        'road_loss_fraction',
        'incident_number',
        'temporal_split',
        'station_proxy_number',
        'outbound_m',
        'return_to_same_station_m',
        'same_station_roundtrip_m',
        'outbound_reachable',
        'return_reachable',
        'same_station_roundtrip_reachable'
    ]

    event_headers = [
        'road_mask_id',
        'road_loss_fraction',
        'incident_number',
        'temporal_split',
        'exploratory_call_category',
        'baseline_optimal_station_proxy',
        'adapted_optimal_station_proxy',
        'baseline_station_reachable_after_closure',
        'any_station_roundtrip_reachable',
        'bidirectional_station_count',
        'baseline_optimal_roundtrip_m',
        'frozen_station_roundtrip_after_closure_m',
        'adapted_optimal_roundtrip_m',
        'adapted_distance_increase_from_intact_m',
        'adaptation_distance_saving_vs_frozen_m',
        'station_proxy_changed',
        'actual_vehicle_origin_observed',
        'road_failures_observed'
    ]

    scen_headers = [
        'road_mask_id',
        'road_loss_fraction',
        'profile',
        'initial_soc_fraction',
        'scene_dwell_minutes',
        'temporal_split',
        'events',
        'reserve_safe_adaptive',
        'reserve_safe_frozen_intact_station',
        'adaptive_reserve_gain_vs_frozen',
        'unreachable_no_station',
        'adaptation_recovers_unreachable_frozen_station',
        'station_reference_not_actual_dispatch',
        'pilot_not_population_estimate'
    ]

    mask_summary_headers = [
        'road_mask_id',
        'road_loss_fraction',
        'replicate',
        'removed_physical_segments',
        'removed_directed_arc_rows',
        'remaining_directed_node_pairs',
        'station_event_pairs',
        'outbound_reachable_pairs',
        'return_reachable_pairs',
        'bidirectional_pairs',
        'incidents_with_any_bidirectional_station',
        'incidents_without_bidirectional_station',
        'incidents_frozen_station_unreachable',
        'incidents_recovered_by_station_reassignment',
        'incidents_station_proxy_changed',
        'mean_adapted_distance_increase_m',
        'median_adapted_distance_increase_m',
        'p90_adapted_distance_increase_m',
        'mean_station_adaptation_saving_m'
    ]

    pair_stream, pair_writer, pair_tmp = writer_open(
        PAIR_OUT, pair_headers
    )
    event_stream, event_writer, event_tmp = writer_open(
        EVENT_OUT, event_headers
    )
    scen_stream, scen_writer, scen_tmp = writer_open(
        SCEN_OUT, scen_headers
    )
    mask_stream, mask_writer, mask_tmp = writer_open(
        MASK_SUM_OUT, mask_summary_headers
    )

    total_pair_rows = 0
    total_event_rows = 0
    total_scenario_rows = 0

    road_summaries = []
    control_checked = False
    original_route_out = None
    original_route_back = None

    original_summary = {
        (
            r['profile'],
            round(
                float(r['initial_soc_fraction']),
                6
            ),
            int(r['scene_dwell_minutes'])
        ): r
        for r in old_summaries
    }

    for mask in masks:
        mask_id = mask['road_mask_id']

        print(
            '\n========== ROAD MASK',
            mask_id,
            '==========',
            flush=True
        )

        (
            graph,
            reverse,
            n_closed,
            n_remain
        ) = build_masked_graph(
            mask,
            key_groups[mask_id],
            matching,
            weight,
            raw_key,
            order,
            starts,
            unique_keys,
            base_weights,
            pair_rows,
            pair_cols,
            len(nodes)
        )

        out, back = compute_distances(
            graph,
            reverse,
            station_indices,
            incident_indices,
            mask_id
        )

        del graph, reverse
        gc.collect()

        if mask['removed_physical_segment_count'] == 0:
            check_control(
                out,
                back,
                routes,
                pair_map,
                station_numbers
            )

            original_route_out = out.copy()
            original_route_back = back.copy()
            control_checked = True

        if not control_checked:
            raise RuntimeError(
                'Non-control mask processed before intact replay'
            )

        # Removing edges must never shorten a shortest
        # route between the same station and incident.
        bad_fwd = (
            np.isfinite(out)
            & (out + .002 < original_route_out)
        )

        bad_back = (
            np.isfinite(back)
            & (back + .002 < original_route_back)
        )

        if bool(
            np.any(bad_fwd)
            or np.any(bad_back)
        ):
            raise RuntimeError(
                'Closure unexpectedly shortened an existing directed route'
            )

        full = out + back
        round_ok = np.isfinite(full)

        has_any = np.any(
            round_ok, axis=0
        )

        best_idx = np.argmin(
            full, axis=0
        )

        best_m = full[
            best_idx, all_idx
        ]

        frozen_m = full[
            original_idx, all_idx
        ]

        frozen_ok = np.isfinite(frozen_m)

        if bool(
            np.any(
                ~has_any
                & np.isfinite(best_m)
            )
        ):
            raise RuntimeError(
                'Unreachable incident has finite best roundtrip'
            )

        if bool(
            np.any(
                np.isfinite(best_m)
                & (
                    best_m + .002
                    < baseline_m
                )
            )
        ):
            raise RuntimeError(
                'Closure shorter than intact optimal roundtrip'
            )

        if bool(
            np.any(
                np.isfinite(frozen_m)
                & np.isfinite(best_m)
                & (
                    best_m
                    > frozen_m + .002
                )
            )
        ):
            raise RuntimeError(
                'Reassignment worse than frozen station'
            )

        changes = (
            has_any
            & (best_idx != original_idx)
        )

        fixed_lost = ~frozen_ok
        recovery = fixed_lost & has_any

        deltas = [
            float(
                best_m[x] - baseline_m[x]
            )
            for x in all_idx
            if has_any[x]
        ]

        adapt_savings = [
            float(
                frozen_m[x] - best_m[x]
            )
            for x in all_idx
            if frozen_ok[x]
        ]

        out_pairs = int(
            np.isfinite(out).sum()
        )

        back_pairs = int(
            np.isfinite(back).sum()
        )

        both_pairs = int(
            round_ok.sum()
        )

        print(
            'REMOVED_PHYSICAL_SEGMENTS:',
            mask['removed_physical_segment_count']
        )

        print(
            'REMOVED_DIRECTED_ARCS:',
            n_closed
        )

        print(
            'REACHABLE_STATION_PAIRS:',
            both_pairs,
            '/',
            len(station_numbers) * len(routes)
        )

        print(
            'INCIDENTS_REACHABLE:',
            int(has_any.sum()),
            '/',
            len(routes)
        )

        print(
            'FROZEN_STATION_DISCONNECTED:',
            int(fixed_lost.sum())
        )

        print(
            'STATION_REASSIGNMENT_RECOVERS:',
            int(recovery.sum())
        )

        print(
            'OPTIMAL_STATION_CHANGED:',
            int(changes.sum())
        )

        for j0, incident in enumerate(routes):
            for k0, snum in enumerate(station_numbers):
                pair_writer.writerow({
                    'road_mask_id': mask_id,
                    'road_loss_fraction':
                        mask[
                            'target_physical_segment_loss_fraction'
                        ],
                    'incident_number':
                        incident['incident_number'],
                    'temporal_split':
                        incident['temporal_split'],
                    'station_proxy_number':
                        snum,
                    'outbound_m':
                        f3(out[k0, j0]),
                    'return_to_same_station_m':
                        f3(back[k0, j0]),
                    'same_station_roundtrip_m':
                        f3(full[k0, j0]),
                    'outbound_reachable':
                        'YES'
                        if math.isfinite(out[k0, j0])
                        else 'NO',
                    'return_reachable':
                        'YES'
                        if math.isfinite(back[k0, j0])
                        else 'NO',
                    'same_station_roundtrip_reachable':
                        'YES'
                        if round_ok[k0, j0]
                        else 'NO'
                })

                total_pair_rows += 1

            event_writer.writerow({
                'road_mask_id':
                    mask_id,
                'road_loss_fraction':
                    mask[
                        'target_physical_segment_loss_fraction'
                    ],
                'incident_number':
                    incident['incident_number'],
                'temporal_split':
                    incident['temporal_split'],
                'exploratory_call_category':
                    incident['exploratory_call_category'],
                'baseline_optimal_station_proxy':
                    station_numbers[original_idx[j0]],
                'adapted_optimal_station_proxy':
                    station_numbers[best_idx[j0]]
                    if has_any[j0] else '',
                'baseline_station_reachable_after_closure':
                    'YES'
                    if frozen_ok[j0] else 'NO',
                'any_station_roundtrip_reachable':
                    'YES'
                    if has_any[j0] else 'NO',
                'bidirectional_station_count':
                    int(round_ok[:, j0].sum()),
                'baseline_optimal_roundtrip_m':
                    f3(baseline_m[j0]),
                'frozen_station_roundtrip_after_closure_m':
                    f3(frozen_m[j0]),
                'adapted_optimal_roundtrip_m':
                    f3(best_m[j0]),
                'adapted_distance_increase_from_intact_m':
                    f3(best_m[j0] - baseline_m[j0]),
                'adaptation_distance_saving_vs_frozen_m':
                    f3(frozen_m[j0] - best_m[j0]),
                'station_proxy_changed':
                    'YES'
                    if changes[j0] else 'NO',
                'actual_vehicle_origin_observed':
                    'NO',
                'road_failures_observed':
                    'NO'
            })

            total_event_rows += 1

        for profile, cfg in profiles.items():
            capacity = float(
                cfg['battery_kwh']
            )
            reserve_fraction = float(
                cfg['reserve_soc_fraction']
            )
            traction = float(
                cfg['traction_kwh_per_km']
            )
            aux_kw = float(
                cfg['scene_aux_kw']
            )

            for dwell in dwell_values:
                aux_kwh = aux_kw * dwell / 60.0

                for soc in soc_values:
                    budget = capacity * (
                        soc - reserve_fraction
                    )

                    safe_adapt = (
                        has_any
                        & (
                            best_m * traction / 1000.0
                            + aux_kwh
                            <= budget + 1e-10
                        )
                    )

                    safe_frozen = (
                        frozen_ok
                        & (
                            frozen_m * traction / 1000.0
                            + aux_kwh
                            <= budget + 1e-10
                        )
                    )

                    if np.any(
                        safe_frozen & ~safe_adapt
                    ):
                        raise RuntimeError(
                            'Station optimization decreased reserve feasibility'
                        )

                    for split in (
                        'all',
                        'train',
                        'holdout'
                    ):
                        ids = split_indices[split]

                        adap = int(
                            safe_adapt[ids].sum()
                        )

                        fixed = int(
                            safe_frozen[ids].sum()
                        )

                        scen_writer.writerow({
                            'road_mask_id':
                                mask_id,
                            'road_loss_fraction':
                                mask[
                                    'target_physical_segment_loss_fraction'
                                ],
                            'profile':
                                profile,
                            'initial_soc_fraction':
                                f6(soc),
                            'scene_dwell_minutes':
                                dwell,
                            'temporal_split':
                                split,
                            'events':
                                len(ids),
                            'reserve_safe_adaptive':
                                adap,
                            'reserve_safe_frozen_intact_station':
                                fixed,
                            'adaptive_reserve_gain_vs_frozen':
                                adap - fixed,
                            'unreachable_no_station':
                                int(
                                    (~has_any)[ids].sum()
                                ),
                            'adaptation_recovers_unreachable_frozen_station':
                                int(
                                    recovery[ids].sum()
                                ),
                            'station_reference_not_actual_dispatch':
                                'YES',
                            'pilot_not_population_estimate':
                                'YES'
                        })

                        total_scenario_rows += 1

                        if (
                            split == 'all'
                            and (
                                (
                                    profile == 'scenario_M'
                                    and abs(soc - .20) < 1e-9
                                    and dwell == 90
                                )
                                or (
                                    profile == 'scenario_H'
                                    and abs(soc - .25) < 1e-9
                                    and dwell == 90
                                )
                            )
                        ):
                            print(
                                'FOCUS_RESERVE_SAFE:',
                                mask_id,
                                profile,
                                'SOC:',
                                soc,
                                'DWELL:',
                                dwell,
                                'ADAPT:',
                                adap,
                                'FROZEN:',
                                fixed,
                                flush=True
                            )

                        if (
                            mask[
                                'removed_physical_segment_count'
                            ] == 0
                        ):
                            key = (
                                profile,
                                round(soc, 6),
                                dwell
                            )

                            prior = original_summary.get(key)

                            if prior is None:
                                raise RuntimeError(
                                    '0.18H reference scenario absent'
                                )

                            expected = {
                                'all':
                                    'reserve_floor_feasible_events',
                                'train':
                                    'reserve_feasible_train_events',
                                'holdout':
                                    'reserve_feasible_holdout_events'
                            }[split]

                            if (
                                adap != int(prior[expected])
                                or fixed != adap
                            ):
                                raise RuntimeError(
                                    '0-road energy replay differs from 18H: '
                                    + repr(key)
                                    + ' '
                                    + split
                                )

        mask_row = {
            'road_mask_id':
                mask_id,
            'road_loss_fraction':
                mask[
                    'target_physical_segment_loss_fraction'
                ],
            'replicate':
                mask['replicate'],
            'removed_physical_segments':
                mask['removed_physical_segment_count'],
            'removed_directed_arc_rows':
                n_closed,
            'remaining_directed_node_pairs':
                n_remain,
            'station_event_pairs':
                int(out.size),
            'outbound_reachable_pairs':
                out_pairs,
            'return_reachable_pairs':
                back_pairs,
            'bidirectional_pairs':
                both_pairs,
            'incidents_with_any_bidirectional_station':
                int(has_any.sum()),
            'incidents_without_bidirectional_station':
                int((~has_any).sum()),
            'incidents_frozen_station_unreachable':
                int(fixed_lost.sum()),
            'incidents_recovered_by_station_reassignment':
                int(recovery.sum()),
            'incidents_station_proxy_changed':
                int(changes.sum()),
            'mean_adapted_distance_increase_m':
                f6(sum(deltas) / len(deltas))
                if deltas else '',
            'median_adapted_distance_increase_m':
                f6(float(np.median(deltas)))
                if deltas else '',
            'p90_adapted_distance_increase_m':
                f6(float(np.quantile(deltas, .9)))
                if deltas else '',
            'mean_station_adaptation_saving_m':
                f6(
                    sum(adapt_savings)
                    / len(adapt_savings)
                )
                if adapt_savings else ''
        }

        mask_writer.writerow(mask_row)
        road_summaries.append(mask_row)

        del out, back, full, round_ok
        gc.collect()

    if (
        total_pair_rows != 7 * 33792
        or total_event_rows != 7 * 1024
        or total_scenario_rows != 7 * 24 * 3
        or len(road_summaries) != 7
    ):
        raise RuntimeError(
            'Output design dimensions do not match'
        )

    pair_status = writer_finish(
        PAIR_OUT, pair_stream, pair_tmp
    )
    event_status = writer_finish(
        EVENT_OUT, event_stream, event_tmp
    )
    scen_status = writer_finish(
        SCEN_OUT, scen_stream, scen_tmp
    )
    mask_status = writer_finish(
        MASK_SUM_OUT, mask_stream, mask_tmp
    )

    report = {
        'stage':
            '0.18L',
        'status':
            'SEATTLE_SEVEN_PHYSICAL_ROAD_MASK_DIRECTED_ENERGY_PILOT_AUDITED',
        'upstream_18g_sha256':
            sha(G),
        'upstream_18h_sha256':
            sha(H),
        'upstream_18i_sha256':
            sha(I),
        'upstream_18j_sha256':
            sha(J),
        'upstream_18k_sha256':
            sha(K),
        'road_graph_sha256':
            sha(DB),
        'physical_road_mask_json_sha256':
            k['mask_file_sha256'],
        'station_reference_count':
            33,
        'pilot_real_incident_count':
            1024,
        'road_mask_count':
            len(masks),
        'road_mask_summary_rows':
            len(road_summaries),
        'pair_route_rows':
            total_pair_rows,
        'incident_route_summary_rows':
            total_event_rows,
        'scenario_summary_rows':
            total_scenario_rows,
        'baseline_33792_pair_route_replay_passed':
            True,
        'baseline_24_energy_scenario_train_holdout_replay_passed':
            True,
        'physical_mask_all_direction_arc_deletion_audited':
            True,
        'parallel_directed_arc_policy':
            'minimum surviving positive length',
        'route_energy_policy':
            'same-station directed out-and-back; '
            'dynamic best station versus '
            'frozen intact-network best station',
        'mask_summary':
            road_summaries,
        'pair_csv':
            str(PAIR_OUT.relative_to(ROOT)),
        'pair_sha256':
            sha(PAIR_OUT),
        'event_csv':
            str(EVENT_OUT.relative_to(ROOT)),
        'event_sha256':
            sha(EVENT_OUT),
        'scenario_csv':
            str(SCEN_OUT.relative_to(ROOT)),
        'scenario_sha256':
            sha(SCEN_OUT),
        'mask_summary_csv':
            str(MASK_SUM_OUT.relative_to(ROOT)),
        'mask_summary_sha256':
            sha(MASK_SUM_OUT),
        'science_constraints': {
            'road_masks_are_counterfactual_not_observed':
                True,
            'station_locations_proxy_not_actual_2025_departures':
                True,
            'energy_profile_transfer_from_sf_not_seattle_ev_measurement':
                True,
            'mask_replicates_not_independent_incidents':
                True,
            'snap_access_and_road_rules_not_exhaustively_verified':
                True,
            'dc_site_loss_not_modelled_here':
                True,
            'traffic_travel_times_not_modelled':
                True,
            'raw_sources_modified':
                False,
            'prior_results_modified':
                False,
            'manuscript_modified':
                False
        }
    }

    audit_status = save_json(
        AUDIT_OUT, report
    )

    print(
        '\n========== FINAL 0.18L ==========',
        flush=True
    )
    print('STATUS:', report['status'])
    print('ROAD_MASKS:', len(masks))
    print(
        'DIRECTED_ROUTE_PAIR_ROWS:',
        total_pair_rows
    )
    print(
        'INCIDENT_ROUTE_ROWS:',
        total_event_rows
    )
    print(
        'ENERGY_SCENARIO_SUMMARY_ROWS:',
        total_scenario_rows
    )

    for r in road_summaries:
        print(
            'MASK_SUMMARY:',
            r['road_mask_id'],
            'ROUNDTRIP_PAIRS:',
            r['bidirectional_pairs'],
            'EVENTS_ANY_STATION:',
            r['incidents_with_any_bidirectional_station'],
            'FROZEN_LOST:',
            r['incidents_frozen_station_unreachable'],
            'REASSIGNMENT_RECOVERS:',
            r['incidents_recovered_by_station_reassignment'],
            'STATION_CHANGED:',
            r['incidents_station_proxy_changed'],
            'MEDIAN_EXTRA_M:',
            r['median_adapted_distance_increase_m'],
            flush=True
        )

    print('CONTROL_18G_18H_REPLAY: PASSED')
    print('PAIR_CSV_STATUS:', pair_status)
    print('EVENT_CSV_STATUS:', event_status)
    print('SCENARIO_CSV_STATUS:', scen_status)
    print('MASK_SUMMARY_CSV_STATUS:', mask_status)
    print('AUDIT_STATUS:', audit_status)
    print('PAIR_CSV_SHA256:', sha(PAIR_OUT))
    print('EVENT_CSV_SHA256:', sha(EVENT_OUT))
    print('SCENARIO_CSV_SHA256:', sha(SCEN_OUT))
    print('MASK_SUMMARY_CSV_SHA256:', sha(MASK_SUM_OUT))
    print('AUDIT_SHA256:', sha(AUDIT_OUT))
    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('DC_CHARGER_LOSS_SIMULATED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
