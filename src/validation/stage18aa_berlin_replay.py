#!/usr/bin/env python3
"""0.18AA: independent Berlin BFS and heap-Dijkstra checks."""
import csv, hashlib, heapq, io, json, math, os, sqlite3
from array import array
from collections import deque
from pathlib import Path
import numpy as np
from scipy.sparse import csr_matrix

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
ROAD = R / 'data/processed/roads/berlin/berlin_roads.sqlite3'
SNAP = T / 'berlin_charging_road_snap.csv'
X = T / 'stage18x_berlin_fast_registry_site_loss_audit.json'
Y = T / 'stage18y_berlin_joint_road_registry_loss_pilot_audit.json'
Z = T / 'stage18z_berlin_joint_independent_audit.json'
OUT = T / 'stage18aa_berlin_independent_bfs_replay.csv'
AUD = T / 'stage18aa_berlin_independent_graph_replay_audit.json'

def digest(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1048576), b''):
            h.update(b)
    return h.hexdigest()

def rows(p):
    with open(p, encoding='utf-8-sig', newline='') as f:
        rd = csv.DictReader(f)
        if not rd.fieldnames or len(set(rd.fieldnames)) != len(rd.fieldnames):
            raise ValueError('BAD CSV HEADER')
        a = list(rd)
    if any(None in r or None in r.values() for r in a):
        raise ValueError('BAD CSV ROW')
    return a

def save(p, data):
    if p.exists():
        if p.read_bytes() != data:
            raise RuntimeError('REFUSING_OUTPUT_OVERWRITE ' + str(p))
        return 'IDENTICAL_REUSED'
    tmp = p.with_name(p.name + '.tmp')
    tmp.write_bytes(data)
    os.replace(tmp, p)
    return 'CREATED'

def graph():
    uri = ROAD.resolve().as_uri() + '?mode=ro&immutable=1'
    con = sqlite3.connect(uri, uri=True)
    try:
        con.execute('PRAGMA query_only=ON')
        ids = [
            int(r[0]) for r in con.execute(
                'SELECT osm_id FROM road_nodes ORDER BY osm_id'
            )
        ]
        assert len(ids) == 529618 and len(set(ids)) == len(ids)
        m = {v: k for k, v in enumerate(ids)}
        source = array('i')
        dest = array('i')
        weight = array('d')
        pairs = array('Q')
        q = (
            'SELECT from_node,to_node,MIN(length_m) FROM road_edges '
            'WHERE length_m IS NOT NULL AND length_m > 0 '
            'GROUP BY from_node,to_node'
        )
        for u, v, w in con.execute(q):
            a = m.get(int(u))
            b = m.get(int(v))
            w = float(w)
            if a is None or b is None or not math.isfinite(w) or w <= 0:
                raise ValueError('BAD ROAD EDGE')
            source.append(b)
            dest.append(a)
            weight.append(w)
            pairs.append(min(a, b) * len(ids) + max(a, b))
        assert len(source) == 1011176
        return (
            m,
            np.frombuffer(source, dtype=np.int32).copy(),
            np.frombuffer(dest, dtype=np.int32).copy(),
            np.frombuffer(weight, dtype=np.float64).copy(),
            np.frombuffer(pairs, dtype=np.uint64).copy(),
            len(ids)
        )
    finally:
        con.close()

def sites(m):
    rr = rows(SNAP)
    assert len(rr) == 4953
    out = []
    fast = 0
    for r in rr:
        if r['source_type'].strip().casefold() != 'schnellladeeinrichtung':
            continue
        fast += 1
        assert (
            r['source_status'],
            r['analysis_access_candidate']
        ) == ('not_live_verified', '0')
        try:
            node = int(r['nearest_osm_node_id'])
            d = float(r['straight_line_snap_m'])
        except (ValueError, TypeError):
            continue
        if node in m and math.isfinite(d) and 0 <= d <= 150:
            out.append((r['source_id'].strip(), m[node]))
    assert fast == 694 and len(out) == 693
    assert len({x for x, _ in out}) == 693
    masks = {}
    for rep in range(3):
        order = sorted(
            out,
            key=lambda x: (
                hashlib.sha256(
                    f'FromNCharge18X-Berlin-site-loss-r{rep}-{x[0]}'
                    .encode()
                ).hexdigest(),
                x[0]
            )
        )
        if rep == 0:
            masks['L000_R00'] = (
                tuple(sorted({v for _, v in order})), 693
            )
            masks['L100_R00'] = ((), 0)
        keep = 693 - (693 * 90 // 100)
        masks[f'L090_R{rep:02d}'] = (
            tuple(sorted({v for _, v in order[:keep]})), keep
        )
    return masks

def road_masks(pairs):
    keys = sorted(set(int(k) for k in pairs))
    assert len(keys) == 554389
    out = {'ROAD_0000BP_R00': None}
    for rep in range(3):
        ranked = heapq.nsmallest(
            len(keys) * 50 // 10000,
            (
                (
                    int.from_bytes(
                        hashlib.sha256(
                            f'FromNCharge18Y-Road-r{rep}-{k}'
                            .encode()
                        ).digest()[:8],
                        'big'
                    ),
                    k
                )
                for k in keys
            )
        )
        out[f'ROAD_0010BP_R{rep:02d}'] = set(
            k for _, k in ranked[:len(keys) * 10 // 10000]
        )
        out[f'ROAD_0050BP_R{rep:02d}'] = set(
            k for _, k in ranked
        )
    return out

def csr(source, dest, weight, pairs, closed, n):
    keep = (
        np.ones(len(source), dtype=np.bool_)
        if closed is None
        else np.fromiter(
            (int(k) not in closed for k in pairs),
            dtype=np.bool_,
            count=len(pairs)
        )
    )
    removed = int(len(source) - np.count_nonzero(keep))
    g = csr_matrix(
        (weight[keep], (source[keep], dest[keep])),
        shape=(n, n)
    )
    g.sort_indices()
    assert g.nnz == len(source) - removed
    return g.indptr, g.indices, g.data, removed

def bfs(ptr, nbr, initial, n):
    if not initial:
        return 0
    visited = bytearray(n)
    q = deque()
    for v in initial:
        if not visited[v]:
            visited[v] = 1
            q.append(v)
    count = len(q)
    while q:
        u = q.popleft()
        for k in range(int(ptr[u]), int(ptr[u + 1])):
            v = int(nbr[k])
            if not visited[v]:
                visited[v] = 1
                count += 1
                q.append(v)
    return count

def heap_paths(ptr, nbr, weight, initial, n):
    d = np.full(n, np.inf)
    q = []
    for v in initial:
        d[v] = 0.
        heapq.heappush(q, (0., v))
    while q:
        du, u = heapq.heappop(q)
        if du > d[u]:
            continue
        for k in range(int(ptr[u]), int(ptr[u + 1])):
            v = int(nbr[k])
            nd = du + float(weight[k])
            if nd < d[v]:
                d[v] = nd
                heapq.heappush(q, (nd, v))
    return d

def main():
    if not __debug__:
        raise RuntimeError('Python optimization must be disabled')

    print('========== FROMNCHARGE STAGE 0.18AA ==========', flush=True)
    x = json.loads(X.read_text())
    y = json.loads(Y.read_text())
    z = json.loads(Z.read_text())

    assert x['status'] == (
        'BERLIN_17_REGISTERED_FAST_SITE_LOSS_DIRECTED_ACCESS_SCENARIOS_AUDITED'
    )
    assert y['status'] == (
        'BERLIN_35_PAIRED_ROAD_ENDPOINT_AND_FAST_REGISTRY_SITE_MASKS_AUDITED'
    )
    assert z['status'] == (
        'BERLIN_35_CSV_JOINT_CELLS_AND_18_INTERACTION_CONTRASTS_RECONCILED'
    )
    assert y['source_18x_audit_sha256'] == digest(X)
    assert z['source_18y_audit_sha256'] == digest(Y)
    assert digest(ROAD) == y['source_road_sqlite_sha256']
    assert digest(SNAP) == y['source_fast_snap_sha256']

    yc = R / y['result_csv']
    zc = R / z['source_out_csv']
    assert digest(yc) == y['result_csv_sha256']
    assert digest(yc) == z['source_18y_csv_sha256']
    assert digest(zc) == z['source_out_sha256']

    expected = {
        (r['road_mask_id'], r['site_mask_id']): r
        for r in rows(yc)
    }
    zz = rows(zc)
    assert len(expected) == 35 and len(zz) == 18
    print('SOURCE_AND_AUDIT_SHA256: VERIFIED', flush=True)

    m, src, dst, w, physical, n = graph()
    sm = sites(m)
    rm = road_masks(physical)
    assert len(rm) == 7 and len(sm) == 5

    print(
        'GRAPH_AND_DETERMINISTIC_MASKS_RECONSTRUCTED:',
        n, len(src), len(rm), len(sm),
        flush=True
    )

    selected = {
        ('ROAD_0000BP_R00', 'L000_R00'),
        ('ROAD_0000BP_R00', 'L090_R01'),
        ('ROAD_0050BP_R01', 'L000_R00'),
        ('ROAD_0050BP_R01', 'L090_R01'),
    }

    distances = {}
    output = []

    for road_id in sorted(rm):
        ptr, nb, weights, removed = csr(
            src, dst, w, physical, rm[road_id], n
        )

        for site_id in sorted(sm):
            nodes, survivors = sm[site_id]
            old = expected[(road_id, site_id)]

            observed = bfs(ptr, nb, nodes, n)
            assert observed == int(old['nodes_with_directional_path'])
            assert removed == int(old['removed_directed_arcs'])
            assert survivors == int(old['surviving_registry_sources'])
            assert len(nodes) == int(old['unique_surviving_road_nodes'])

            distance_checked = False

            if (road_id, site_id) in selected:
                dist = heap_paths(ptr, nb, weights, nodes, n)
                valid = dist[np.isfinite(dist)]

                assert len(valid) == observed
                assert int((dist <= 5000).sum()) == int(old['nodes_within_5km'])
                assert int((dist <= 10000).sum()) == int(old['nodes_within_10km'])

                assert abs(
                    float(np.median(valid)) -
                    float(old['median_distance_reachable_m'])
                ) < .0011

                assert abs(
                    float(np.quantile(valid, .9)) -
                    float(old['p90_distance_reachable_m'])
                ) < .0011

                distances[(road_id, site_id)] = dist
                distance_checked = True
                print(
                    'INDEPENDENT_HEAP_DISTANCE_VERIFIED:',
                    road_id, site_id,
                    flush=True
                )

            output.append({
                'road_mask_id': road_id,
                'site_mask_id': site_id,
                'independent_bfs_reachable': observed,
                'stored_18y_reachable':
                    old['nodes_with_directional_path'],
                'removed_directed_arcs': removed,
                'heap_distances_verified': int(distance_checked)
            })

        print(
            'ALL_FIVE_SITE_MASKS_BFS_VERIFIED:',
            road_id,
            flush=True
        )

    old = distances[('ROAD_0000BP_R00', 'L090_R01')]
    new = distances[('ROAD_0050BP_R01', 'L090_R01')]
    both = np.isfinite(old) & np.isfinite(new)

    paired = float(np.median(new[both] - old[both]))

    assert abs(
        paired -
        float(
            expected[
                ('ROAD_0050BP_R01', 'L090_R01')
            ]['paired_median_road_extra_distance_m']
        )
    ) < .0011

    def reach(rd, dc):
        return int(
            expected[(rd, dc)]['nodes_with_directional_path']
        )

    base = reach('ROAD_0000BP_R00', 'L000_R00')

    assert (
        base,
        reach('ROAD_0050BP_R01', 'L000_R00'),
        reach('ROAD_0000BP_R00', 'L090_R01'),
        reach('ROAD_0050BP_R01', 'L090_R01')
    ) == (518842, 507027, 518789, 500558)

    contrasts = []

    for r in zz:
        rd = (
            f"ROAD_{int(r['road_loss_bp']):04d}"
            f"BP_R{int(r['road_rep']):02d}"
        )
        dc = f"L090_R{int(r['site_rep']):02d}"

        interaction = (
            reach(rd, 'L000_R00')
            + reach('ROAD_0000BP_R00', dc)
            - base
            - reach(rd, dc)
        )

        assert interaction == int(r['excess_vs_additive_nodes'])
        contrasts.append(interaction)

    assert (
        len(contrasts),
        sum(v > 0 for v in contrasts),
        sum(v == 0 for v in contrasts),
        sum(v < 0 for v in contrasts),
        min(contrasts),
        max(contrasts)
    ) == (18, 14, 4, 0, 0, 6416)

    print(
        '35_INDEPENDENT_BFS_REACHABILITY_CELLS: VERIFIED',
        flush=True
    )
    print(
        'FOUR_INDEPENDENT_HEAP_DISTANCE_CASES: VERIFIED',
        flush=True
    )
    print(
        '18_INTERACTION_RECONTRASTS: 14_POSITIVE 4_ZERO 0_NEGATIVE',
        flush=True
    )

    sio = io.StringIO(newline='')
    wr = csv.DictWriter(
        sio,
        fieldnames=list(output[0]),
        lineterminator='\n'
    )
    wr.writeheader()
    wr.writerows(output)
    output_status = save(OUT, sio.getvalue().encode())

    audit = {
        'stage': '0.18AA',
        'status':
            'BERLIN_35_BFS_REACHABILITY_AND_4_HEAP_DISTANCE_CASES_INDEPENDENTLY_REPLAYED',
        'stage18x_audit_sha256': digest(X),
        'stage18y_audit_sha256': digest(Y),
        'stage18z_audit_sha256': digest(Z),
        'source_road_sha256': digest(ROAD),
        'source_registry_sha256': digest(SNAP),
        'bfs_cases': 35,
        'heap_distance_cases': 4,
        'interaction_contrasts': 18,
        'interaction_positive_zero_negative': [14, 4, 0],
        'max_interaction_extra_nodes': 6416,
        'selected_paired_road_extra_median_m': paired,
        'output_csv': str(OUT.relative_to(R)),
        'output_sha256': digest(OUT),
        'limitations': {
            'all_35_distance_distributions_independently_recomputed':
                False,
            'all_35_reachability_counts_independently_recomputed':
                True,
            'operational_fast_DC_chargers_observed': False,
            'real_EV_missions_observed': False,
            'historical_road_closures_observed': False,
            'source_files_modified': False,
            'previous_results_modified': False,
            'manuscript_modified': False
        }
    }

    status = save(
        AUD,
        (
            json.dumps(
                audit,
                sort_keys=True,
                ensure_ascii=False,
                indent=2
            ) + '\n'
        ).encode()
    )

    print('========== FINAL 0.18AA ==========', flush=True)
    print('STATUS:', audit['status'])
    print(
        'BFS_VERIFIED_CELLS:', 35,
        'HEAP_VERIFIED_DISTANCE_CELLS:', 4
    )
    print(
        'SELECTED_JOINT_PAIRED_ROAD_EXTRA_MEDIAN_M:',
        f'{paired:.3f}'
    )
    print(
        'INTERACTION_POS_ZERO_NEG:', 14, 4, 0,
        'MAX_EXTRA_NODES:', 6416
    )
    print(
        'RESULT_STATUS:', output_status,
        'RESULT_SHA256:', digest(OUT)
    )
    print(
        'AUDIT_STATUS:', status,
        'AUDIT_SHA256:', digest(AUD)
    )
    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========', flush=True)

if __name__ == '__main__':
    main()
