#!/usr/bin/env python3
"""FromNCharge Stage 0.18G: Seattle audited directed same-station roundtrip.

Routes over the existing stored directed graph; contemporary official station
reference points and real 2025 Seattle incident coordinates are counterfactual
route endpoints. They are NOT observed 2025 dispatch origins, EV missions,
operational charger routes, or verified motor-vehicle access permissions.
"""
import csv
import gc
import hashlib
import io
import json
import math
import sqlite3
from collections import Counter
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
TAB = ROOT / 'results/tables'
C = TAB / 'stage18c_seattle_berlin_cohort_audit.json'
D = TAB / 'stage18d_seattle_berlin_reference_audit.json'
E = TAB / 'stage18e_seattle_spatial_gate_audit.json'
F = TAB / 'stage18f_seattle_road_semantics_audit.json'
PAIR_OUT = TAB / 'stage18g_seattle_station_incident_directed_pairs.csv'
EVENT_OUT = TAB / 'stage18g_seattle_same_station_roundtrip_pilot.csv'
AUDIT_OUT = TAB / 'stage18g_seattle_directed_roundtrip_audit.json'
DB = ROOT / 'data/processed/roads/seattle/seattle_roads.sqlite3'


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def load_audit(path, status):
    if not path.is_file():
        raise RuntimeError('Missing upstream audit: ' + str(path))
    obj = json.loads(path.read_text(encoding='utf-8'))
    if obj.get('status') != status:
        raise RuntimeError('Upstream status mismatch: ' + str(path))
    return obj


def read_checked_csv(relative, expected_hash):
    p = ROOT / relative
    if not p.is_file() or digest(p) != expected_hash:
        raise RuntimeError('Input CSV SHA256 mismatch: ' + str(p))
    with p.open(newline='', encoding='utf-8-sig') as stream:
        return list(csv.DictReader(stream))


def render_csv(rows):
    if not rows:
        raise RuntimeError('Refusing empty output')
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(
        stream, fieldnames=list(rows[0]), lineterminator='\n'
    )
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode('utf-8')


def save_immutable(path, payload):
    if path.exists():
        if path.read_bytes() != payload:
            raise RuntimeError(
                'Refusing to overwrite differing file: ' + str(path)
            )
        return 'IDENTICAL_REUSED'
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(payload)
    tmp.replace(path)
    return 'CREATED'


def finite_str(value):
    return f'{float(value):.3f}' if math.isfinite(float(value)) else ''


def node_indices(node_values, nodes, np):
    source = np.asarray(node_values, dtype=np.int64)
    loc = np.searchsorted(nodes, source)
    found = np.zeros(len(source), dtype=bool)
    in_range = loc < len(nodes)
    found[in_range] = nodes[loc[in_range]] == source[in_range]
    loc[~found] = -1
    return loc, found


def make_graph(db_path, expected_edges, np, csr_matrix):
    print(
        '[LIVE] Reading existing Seattle directed edges (read-only)',
        flush=True
    )

    conn = sqlite3.connect(
        db_path.as_uri() + '?mode=ro', uri=True, timeout=30
    )
    conn.execute('PRAGMA query_only=ON')

    try:
        count = conn.execute(
            'SELECT COUNT(*) FROM road_edges'
        ).fetchone()[0]

        if count != expected_edges:
            raise RuntimeError('Source road edge count changed')

        src = np.empty(count, dtype=np.int64)
        dst = np.empty(count, dtype=np.int64)
        weight = np.empty(count, dtype=np.float64)

        cursor = conn.execute(
            'SELECT from_node, to_node, length_m FROM road_edges'
        )

        pos = 0
        while True:
            batch = cursor.fetchmany(100000)
            if not batch:
                break

            for u, v, w in batch:
                src[pos] = u
                dst[pos] = v
                weight[pos] = w
                pos += 1

            if pos % 500000 < len(batch):
                print('EDGES_LOADED:', pos, flush=True)

        if (
            pos != count
            or not np.all(np.isfinite(weight))
            or np.any(weight <= 0)
        ):
            raise RuntimeError(
                'Road graph weights/record count invalid'
            )

    finally:
        conn.close()

    # Stored directed arcs already encode the road builder's
    # one-way policy. Never invent reverse arcs here.
    nodes = np.unique(np.concatenate((src, dst)))
    n = int(len(nodes))

    if n < 2 or n >= (1 << 31):
        raise RuntimeError('Unsupported graph node count')

    print('GRAPH_NODES_INCIDENT_TO_EDGES:', n, flush=True)

    r = np.searchsorted(nodes, src).astype(np.int32)
    c = np.searchsorted(nodes, dst).astype(np.int32)

    del src, dst
    gc.collect()

    # For parallel directed edges, shortest-path analysis
    # requires MIN length, not the COO duplicate SUM.
    key = r.astype(np.int64) * n + c.astype(np.int64)
    del r, c

    order = np.argsort(key, kind='stable')
    ordered_key = key[order]
    del key

    boundaries = np.empty(count, dtype=bool)
    boundaries[0] = True
    boundaries[1:] = (
        ordered_key[1:] != ordered_key[:-1]
    )

    starts = np.flatnonzero(boundaries)
    del boundaries

    unique_key = ordered_key[starts]
    min_weight = np.minimum.reduceat(
        weight[order], starts
    )

    del weight, order, ordered_key, starts
    gc.collect()

    parallel_excess = count - len(unique_key)

    print(
        'PARALLEL_DIRECTED_ROWS_COLLAPSED_BY_MIN_LENGTH:',
        parallel_excess, flush=True
    )

    r = (unique_key // n).astype(np.int32)
    c = (unique_key % n).astype(np.int32)
    del unique_key

    graph = csr_matrix(
        (min_weight, (r, c)),
        shape=(n, n),
        dtype=np.float64
    )
    graph.sum_duplicates()
    graph.sort_indices()

    del r, c, min_weight
    gc.collect()

    if (
        graph.nnz != count - parallel_excess
        or np.any(graph.data <= 0)
    ):
        raise RuntimeError(
            'CSR directed graph consistency failure'
        )

    rev = graph.transpose().tocsr()
    rev.sort_indices()

    print('CSR_DIRECTED_ARCS:', int(graph.nnz), flush=True)

    return nodes, graph, rev, int(parallel_excess)


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18G ==========',
        flush=True
    )

    c = load_audit(
        C,
        'SEATTLE_CANDIDATE_COHORT_BERLIN_AGGREGATES_AUDITED'
    )
    d = load_audit(
        D,
        'STATION_REFERENCE_AND_BERLIN_BASELINE_AUDITED'
    )
    e = load_audit(
        E,
        'SEATTLE_STATION_ORIGIN_AND_SPATIAL_PILOT_AUDITED'
    )
    f = load_audit(
        F,
        'SEATTLE_DIRECTED_ROAD_SEMANTICS_PREFLIGHT_AUDITED'
    )

    if (
        d['upstream_18c_sha256'] != digest(C)
        or e['upstream_18c_sha256'] != digest(C)
        or e['upstream_18d_sha256'] != digest(D)
        or f['upstream_18c_sha256'] != digest(C)
        or f['upstream_18d_sha256'] != digest(D)
        or f['upstream_18e_sha256'] != digest(E)
        or f['source_station_gate_sha256']
        != e['station_gate_sha256']
        or f['source_incident_pilot_sha256']
        != e['incident_snap_pilot_sha256']
    ):
        raise RuntimeError(
            'Stage 0.18C-F lineage mismatch'
        )

    if (
        not DB.is_file()
        or DB.stat().st_size != f['source_road_db_size_bytes']
    ):
        raise RuntimeError('Road database size changed')

    if digest(DB) != f['source_road_db_sha256']:
        raise RuntimeError(
            'Source directed road graph SHA256 changed'
        )

    if (
        f['invalid_edge_rows'] != 0
        or f['directed_stored_edge_rows'] != 3605778
    ):
        raise RuntimeError(
            'Road topology upstream QC changed'
        )

    stations = read_checked_csv(
        e['station_gate_csv'],
        e['station_gate_sha256']
    )
    incidents = read_checked_csv(
        e['incident_snap_pilot_csv'],
        e['incident_snap_pilot_sha256']
    )

    stations = sorted(
        [
            s for s in stations
            if s['eligible_for_proxy_pilot'] == 'YES'
        ],
        key=lambda r: (
            int(r['station_number_candidate']),
            r['official_object_id']
        )
    )

    if len(stations) != 33 or len(incidents) != 1024:
        raise RuntimeError(
            'Unexpected 33 station x 1024 incident pilot design'
        )

    if len({
        s['station_number_candidate']
        for s in stations
    }) != 33:
        raise RuntimeError('Duplicate station numbers')

    if len({
        r['incident_number']
        for r in incidents
    }) != 1024:
        raise RuntimeError('Duplicate pilot incident ID')

    if Counter(
        r['temporal_split'] for r in incidents
    ) != {'train': 512, 'holdout': 512}:
        raise RuntimeError(
            'Pilot temporal split changed'
        )

    try:
        import numpy as np
        from scipy.sparse import csr_matrix
        from scipy.sparse.csgraph import dijkstra
    except ImportError as exc:
        raise RuntimeError(
            'NumPy and SciPy are required in .venv'
        ) from exc

    print(
        'INPUT_LINEAGE_AND_GRAPH_SHA256: VERIFIED',
        flush=True
    )

    nodes, graph, reverse_graph, parallel_rows = make_graph(
        DB, f['directed_stored_edge_rows'], np, csr_matrix
    )

    station_osm = [
        int(s['nearest_osm_node_id'])
        for s in stations
    ]

    incident_osm = [
        int(r['nearest_road_osm_node_id'])
        for r in incidents
    ]

    sidx, sfound = node_indices(
        station_osm, nodes, np
    )
    iidx, ifound = node_indices(
        incident_osm, nodes, np
    )

    if not np.all(sfound):
        raise RuntimeError(
            'A candidate station has no road-graph incidence'
        )

    print(
        'INCIDENT_NODES_IN_GRAPH:',
        int(ifound.sum()), '/', len(incidents),
        flush=True
    )

    ns, ni = len(stations), len(incidents)

    outward = np.full(
        (ns, ni), np.inf, dtype=np.float64
    )
    returning = np.full(
        (ns, ni), np.inf, dtype=np.float64
    )

    positions = np.flatnonzero(ifound)
    unique_origins = sorted(
        set(int(i) for i in sidx)
    )

    print(
        'UNIQUE_STATION_ROAD_NODES:',
        len(unique_origins), flush=True
    )

    cache = {}

    for k, origin in enumerate(
        unique_origins, 1
    ):
        forward = dijkstra(
            graph,
            directed=True,
            indices=origin,
            return_predecessors=False
        )

        backward = dijkstra(
            reverse_graph,
            directed=True,
            indices=origin,
            return_predecessors=False
        )

        cache[origin] = (
            np.asarray(
                forward[iidx[positions]],
                dtype=np.float64
            ),
            np.asarray(
                backward[iidx[positions]],
                dtype=np.float64
            )
        )

        del forward, backward

        if (
            k == 1
            or k % 3 == 0
            or k == len(unique_origins)
        ):
            print(
                'ROUTED_STATION_NODES:',
                k, '/', len(unique_origins),
                flush=True
            )

    for k, source in enumerate(sidx):
        outward[k, positions], returning[k, positions] = (
            cache[int(source)]
        )

    del cache

    # Independent direction check: incident -> station on
    # G must equal station -> incident on transposed G.
    qa_count = 0

    for j in positions[:3]:
        origin = int(iidx[j])

        direct_from_incident = dijkstra(
            graph,
            directed=True,
            indices=origin
        )

        reverse_from_incident = dijkstra(
            reverse_graph,
            directed=True,
            indices=origin
        )

        got_return = direct_from_incident[sidx]
        got_outbound = reverse_from_incident[sidx]

        for expected, actual in (
            (returning[:, j], got_return),
            (outward[:, j], got_outbound)
        ):
            agree_inf = np.array_equal(
                np.isinf(expected),
                np.isinf(actual)
            )

            finite = np.isfinite(expected)

            if (
                not agree_inf
                or not np.allclose(
                    expected[finite],
                    actual[finite],
                    rtol=1e-10,
                    atol=0.002
                )
            ):
                raise RuntimeError(
                    'Independent route direction cross-check failed'
                )

        qa_count += 1

    print(
        'INDEPENDENT_INCIDENT_DIRECTION_CHECKS:',
        qa_count, 'PASSED',
        flush=True
    )

    pairs = []
    per_incident = []

    counters = Counter()
    per_split = Counter()
    by_category = Counter()

    for j, event in enumerate(incidents):
        forward_col = outward[:, j]
        return_col = returning[:, j]

        f_ok = np.isfinite(forward_col)
        r_ok = np.isfinite(return_col)
        both_ok = f_ok & r_ok

        n_out = int(f_ok.sum())
        n_in = int(r_ok.sum())
        n_both = int(both_ok.sum())

        counters['forward_reachable_pairs'] += n_out
        counters['return_reachable_pairs'] += n_in
        counters['same_station_roundtrip_pairs'] += n_both

        if n_both:
            counters['events_with_roundtrip'] += 1
            per_split[event['temporal_split']] += 1
            by_category[
                event['exploratory_call_category']
            ] += 1
        else:
            counters['events_without_roundtrip'] += 1

        if n_out:
            jbest_f = min(
                np.flatnonzero(f_ok),
                key=lambda k: (
                    forward_col[k], k
                )
            )

            best_forward_station = stations[
                jbest_f
            ]['station_number_candidate']

            best_forward_m = forward_col[jbest_f]
            return_from_forward_best = return_col[jbest_f]

        else:
            jbest_f = None
            best_forward_station = ''
            best_forward_m = math.inf
            return_from_forward_best = math.inf

        if n_both:
            jbest_pair = min(
                np.flatnonzero(both_ok),
                key=lambda k: (
                    forward_col[k] + return_col[k],
                    k
                )
            )

            chosen = stations[jbest_pair]

            best_rt_station = chosen[
                'station_number_candidate'
            ]

            best_rt_out = forward_col[jbest_pair]
            best_rt_ret = return_col[jbest_pair]
            best_rt_total = best_rt_out + best_rt_ret

            if (
                jbest_f is not None
                and jbest_f != jbest_pair
            ):
                counters[
                    'outbound_best_differs_from_roundtrip_best'
                ] += 1

            if best_rt_total == 0:
                counters[
                    'zero_length_roundtrip_snap_aliases'
                ] += 1

        else:
            best_rt_station = ''
            best_rt_out = math.inf
            best_rt_ret = math.inf
            best_rt_total = math.inf

        per_incident.append({
            'incident_number':
                event['incident_number'],
            'temporal_split':
                event['temporal_split'],
            'exploratory_call_category':
                event['exploratory_call_category'],
            'incident_road_node_osm_id':
                event['nearest_road_osm_node_id'],
            'incident_snap_distance_m':
                event['snap_distance_m'],
            'proxy_stations_tested': ns,
            'outbound_reachable_stations': n_out,
            'return_reachable_stations': n_in,
            'bidirectionally_reachable_same_stations':
                n_both,
            'outbound_best_station_number':
                best_forward_station,
            'outbound_best_m':
                finite_str(best_forward_m),
            'outbound_best_station_return_m':
                finite_str(return_from_forward_best),
            'minimum_same_station_roundtrip_station_number':
                best_rt_station,
            'minimum_same_station_roundtrip_outbound_m':
                finite_str(best_rt_out),
            'minimum_same_station_roundtrip_return_m':
                finite_str(best_rt_ret),
            'minimum_same_station_roundtrip_total_m':
                finite_str(best_rt_total),
            'outbound_best_equals_roundtrip_best': (
                'YES'
                if jbest_f is not None
                and n_both
                and jbest_f == jbest_pair
                else 'NO'
                if jbest_f is not None and n_both
                else 'NOT_COMPARABLE'
            ),
            'actual_2025_departure_station_observed':
                'NO',
            'electric_vehicle_mission_observed':
                'NO',
            'road_access_permission_verified':
                'NO'
        })

        for k, station in enumerate(stations):
            pairs.append({
                'incident_number':
                    event['incident_number'],
                'temporal_split':
                    event['temporal_split'],
                'exploratory_call_category':
                    event['exploratory_call_category'],
                'station_number_candidate':
                    station['station_number_candidate'],
                'station_road_node_osm_id':
                    station['nearest_osm_node_id'],
                'incident_road_node_osm_id':
                    event['nearest_road_osm_node_id'],
                'outbound_m':
                    finite_str(forward_col[k]),
                'incident_to_same_station_return_m':
                    finite_str(return_col[k]),
                'same_station_roundtrip_m': (
                    finite_str(
                        forward_col[k] + return_col[k]
                    )
                    if both_ok[k] else ''
                ),
                'directional_roundtrip_reachable':
                    'YES' if both_ok[k] else 'NO',
                'actual_2025_vehicle_origin_observed':
                    'NO'
            })

    if (
        len(pairs) != 33 * 1024
        or len(per_incident) != 1024
    ):
        raise RuntimeError(
            'Source pilot pairing counts differ'
        )

    print(
        'DIRECTIONAL_STATION_EVENT_PAIRS:',
        len(pairs), flush=True
    )
    print(
        'OUTBOUND_REACHABLE_PAIRS:',
        counters['forward_reachable_pairs'],
        flush=True
    )
    print(
        'RETURN_REACHABLE_PAIRS:',
        counters['return_reachable_pairs'],
        flush=True
    )
    print(
        'ROUNDTRIP_REACHABLE_PAIRS:',
        counters['same_station_roundtrip_pairs'],
        flush=True
    )
    print(
        'EVENTS_WITH_ROUNDTRIP:',
        counters['events_with_roundtrip'],
        flush=True
    )
    print(
        'EVENTS_WITHOUT_ROUNDTRIP:',
        counters['events_without_roundtrip'],
        flush=True
    )
    print(
        'OUTBOUND_VS_ROUNDTRIP_STATION_CHANGED:',
        counters[
            'outbound_best_differs_from_roundtrip_best'
        ],
        flush=True
    )
    print(
        'ZERO_LENGTH_ROUNDTRIP_SNAP_ALIASES:',
        counters[
            'zero_length_roundtrip_snap_aliases'
        ],
        flush=True
    )
    print(
        'ROUNDTRIP_EVENTS_BY_SPLIT:',
        dict(per_split),
        flush=True
    )

    pairs_status = save_immutable(
        PAIR_OUT, render_csv(pairs)
    )
    event_status = save_immutable(
        EVENT_OUT, render_csv(per_incident)
    )

    report = {
        'stage': '0.18G',
        'status':
            'SEATTLE_33_STATION_1024_INCIDENT_DIRECTED_ROUNDTRIP_PILOT_AUDITED',
        'upstream_18c_sha256': digest(C),
        'upstream_18d_sha256': digest(D),
        'upstream_18e_sha256': digest(E),
        'upstream_18f_sha256': digest(F),
        'source_road_graph_sha256':
            f['source_road_db_sha256'],
        'graph_nodes_with_directed_edge':
            int(len(nodes)),
        'raw_stored_edge_rows':
            int(f['directed_stored_edge_rows']),
        'distinct_directed_node_pairs':
            int(graph.nnz),
        'parallel_directed_edge_rows_collapsed_by_min':
            parallel_rows,
        'candidate_station_count': ns,
        'unique_station_road_nodes':
            len(unique_origins),
        'real_incident_pilot_count': ni,
        'incident_nodes_with_directed_edge':
            int(ifound.sum()),
        'independent_incident_direction_check_count':
            qa_count,
        'directional_station_event_pairs':
            len(pairs),
        'reachability_counts':
            dict(counters),
        'roundtrip_reachable_events_by_split':
            dict(per_split),
        'roundtrip_reachable_events_by_exploratory_class':
            dict(by_category),
        'station_event_csv':
            str(PAIR_OUT.relative_to(ROOT)),
        'station_event_sha256':
            digest(PAIR_OUT),
        'event_summary_csv':
            str(EVENT_OUT.relative_to(ROOT)),
        'event_summary_sha256':
            digest(EVENT_OUT),
        'science_contract': {
            'route_weight':
                'length_m of stored directed OSM graph, metres',
            'parallel_arcs':
                'minimum positive length per directed node pair',
            'return':
                'incident to same station along stored directed graph',
            'station_origin':
                'contemporary GIS station proxy, not actual 2025 origin',
            'records':
                'real 2025 incident coordinates with a deterministic 1024-event QA sample',
            'historical_route_observed': False,
            'motor_vehicle_access_permissions_verified':
                False,
            'graph_direction_policy':
                'as encoded in earlier stage10c road builder, no new mirror edges',
            'energy_simulated': False,
            'road_closures_simulated': False,
            'raw_data_modified': False,
            'prior_results_modified': False,
            'manuscript_modified': False
        }
    }

    audit_status = save_immutable(
        AUDIT_OUT,
        (
            json.dumps(
                report,
                ensure_ascii=False,
                indent=2,
                sort_keys=True
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '\n========== FINAL 0.18G ==========',
        flush=True
    )
    print('STATUS:', report['status'])
    print('PAIRS_CSV_STATUS:', pairs_status)
    print('EVENT_CSV_STATUS:', event_status)
    print('AUDIT_STATUS:', audit_status)
    print('PAIRS_CSV_SHA256:', digest(PAIR_OUT))
    print('EVENT_CSV_SHA256:', digest(EVENT_OUT))
    print('AUDIT_SHA256:', digest(AUDIT_OUT))
    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('ENERGY_SIMULATION_PERFORMED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
