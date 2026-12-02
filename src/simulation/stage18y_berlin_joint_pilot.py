#!/usr/bin/env python3
"""Berlin road endpoint-pair closures and registry fast-site losses.

Counterfactual graph accessibility, not real charger uptime
or emergency vehicle mission feasibility.
"""
import csv
import hashlib
import io
import json
import math
import os
import sqlite3
from array import array
from pathlib import Path

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import dijkstra

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'
ROAD = ROOT / 'data/processed/roads/berlin/berlin_roads.sqlite3'
SNAP = T / 'berlin_charging_road_snap.csv'
XA = T / 'stage18x_berlin_fast_registry_site_loss_audit.json'
OUT = T / 'stage18y_berlin_joint_road_registry_loss_pilot.csv'
AUDIT = T / 'stage18y_berlin_joint_road_registry_loss_pilot_audit.json'


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def save_once(path, payload):
    if path.exists():
        if path.read_bytes() != payload:
            raise RuntimeError(
                'REFUSING_REPLACE_EXISTING_OUTPUT: ' + str(path)
            )
        return 'IDENTICAL_REUSED'
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(payload)
    os.replace(tmp, path)
    return 'CREATED'


def csv_data(records):
    if not records:
        raise RuntimeError('No output records')
    s = io.StringIO(newline='')
    writer = csv.DictWriter(
        s, fieldnames=list(records[0]), lineterminator='\n'
    )
    writer.writeheader()
    writer.writerows(records)
    return s.getvalue().encode('utf-8')


def graph_arrays():
    uri = ROAD.resolve().as_uri() + '?mode=ro&immutable=1'
    db = sqlite3.connect(uri, uri=True)
    try:
        db.execute('PRAGMA query_only=ON')
        ids = [
            int(r[0])
            for r in db.execute(
                'SELECT osm_id FROM road_nodes ORDER BY osm_id'
            )
        ]
        if len(ids) != 529618 or len(set(ids)) != len(ids):
            raise RuntimeError('Berlin node cohort changed')

        ix = {node: i for i, node in enumerate(ids)}
        rr, cc = array('i'), array('i')
        ww, physical = array('d'), array('Q')

        query = (
            'SELECT from_node, to_node, MIN(length_m) '
            'FROM road_edges '
            'WHERE length_m IS NOT NULL AND length_m > 0 '
            'GROUP BY from_node, to_node'
        )

        for u, v, length in db.execute(query):
            a = ix.get(int(u))
            b = ix.get(int(v))
            if a is None or b is None:
                raise RuntimeError('Missing road node endpoint')
            length = float(length)
            if not math.isfinite(length) or length <= 0:
                raise RuntimeError('Invalid road edge length')

            # Reverse arcs for original node -> charger distances.
            rr.append(b)
            cc.append(a)
            ww.append(length)

            # Unordered endpoint-pair physical-segment proxy.
            physical.append(
                min(a, b) * len(ids) + max(a, b)
            )

        if len(ww) != 1011176:
            raise RuntimeError('Directed edge count changed')

        return (
            ix,
            np.frombuffer(rr, dtype=np.int32).copy(),
            np.frombuffer(cc, dtype=np.int32).copy(),
            np.frombuffer(ww, dtype=np.float64).copy(),
            np.frombuffer(physical, dtype=np.uint64).copy(),
            len(ids)
        )
    finally:
        db.close()


def source_sites(node_index):
    selected = []
    total = 0
    fast = 0

    with SNAP.open(
        encoding='utf-8-sig', newline=''
    ) as f:
        reader = csv.DictReader(f)
        required = {
            'source_id', 'source_type',
            'nearest_osm_node_id',
            'straight_line_snap_m',
            'source_status',
            'analysis_access_candidate'
        }
        if not required.issubset(reader.fieldnames or []):
            raise RuntimeError('Charger snap schema changed')

        for row in reader:
            total += 1
            if row['source_type'].strip().casefold() != (
                'schnellladeeinrichtung'
            ):
                continue
            fast += 1

            if (
                row['source_status'] != 'not_live_verified'
                or row['analysis_access_candidate'] != '0'
            ):
                raise RuntimeError(
                    'Fast-site eligibility/status changed'
                )

            try:
                snap_m = float(row['straight_line_snap_m'])
                osm = int(row['nearest_osm_node_id'])
            except (ValueError, TypeError):
                continue

            if not math.isfinite(snap_m) or not 0 <= snap_m <= 150:
                continue

            ix = node_index.get(osm)
            if ix is not None:
                selected.append((row['source_id'].strip(), ix))

    if (total, fast, len(selected)) != (4953, 694, 693):
        raise RuntimeError('0.18X site cohort mismatch')
    if len({r[0] for r in selected}) != len(selected):
        raise RuntimeError('Duplicate source identity')

    return selected


def sites_for_mask(sites, rep, loss):
    survivors = len(sites) - len(sites) * loss // 100
    if loss == 100:
        survivors = 0

    ordering = sorted(
        sites,
        key=lambda item: (
            hashlib.sha256(
                f'FromNCharge18X-Berlin-site-loss-r{rep}-{item[0]}'
                .encode()
            ).hexdigest(),
            item[0]
        )
    )
    nodes = np.asarray(
        sorted({node for _, node in ordering[:survivors]}),
        dtype=np.int32
    )
    return nodes, survivors


def build_graph(rr, cc, ww, physical, closed, n):
    keep = (
        np.ones(len(ww), dtype=bool)
        if closed is None
        else ~np.isin(physical, closed)
    )
    remaining = int(keep.sum())

    reverse = coo_matrix(
        (ww[keep], (rr[keep], cc[keep])),
        shape=(n, n)
    ).tocsr()
    reverse.sort_indices()

    if reverse.nnz != remaining:
        raise RuntimeError('Unexpected duplicate arcs')

    return reverse, len(ww) - remaining


def shortest(reverse, nodes, n):
    if not len(nodes):
        return np.full(n, np.inf, dtype=np.float64)

    distances = np.asarray(
        dijkstra(
            reverse,
            directed=True,
            indices=nodes,
            min_only=True,
            return_predecessors=False
        ),
        dtype=np.float64
    )
    if distances.shape != (n,):
        raise RuntimeError('Dijkstra output shape mismatch')
    return distances


def check_monotonic(new, old, label):
    new_ok = np.isfinite(new)
    old_ok = np.isfinite(old)

    if np.any(new_ok & ~old_ok):
        raise RuntimeError(
            'Reachability improved after loss: ' + label
        )

    paired = new_ok & old_ok
    if np.any(new[paired] + 1e-6 < old[paired]):
        raise RuntimeError(
            'Shortest distance decreased after loss: ' + label
        )


def main():
    print('========== FROMNCHARGE STAGE 0.18Y ==========', flush=True)

    x = json.loads(XA.read_text(encoding='utf-8'))
    if x.get('status') != (
        'BERLIN_17_REGISTERED_FAST_SITE_LOSS_DIRECTED_ACCESS_SCENARIOS_AUDITED'
    ):
        raise RuntimeError('Stage18X status changed')

    for key, file in (
        ('berlin_roads', ROAD),
        ('berlin_charging_road_snap', SNAP)
    ):
        if sha(file) != x['input_sha256'][key]:
            raise RuntimeError('Stage18X source SHA256 mismatch: ' + key)

    ref_csv = ROOT / x['results_csv']
    if sha(ref_csv) != x['results_sha256']:
        raise RuntimeError('Stage18X result SHA256 mismatch')

    with ref_csv.open(
        encoding='utf-8-sig', newline=''
    ) as f:
        reference_rows = {
            row['mask_id']: row
            for row in csv.DictReader(f)
        }

    if len(reference_rows) != 17:
        raise RuntimeError('Stage18X reference incomplete')

    print(
        'BERLIN_18X_SOURCE_AND_REFERENCE_SHA256: VERIFIED',
        flush=True
    )

    ix, rr, cc, ww, physical, n = graph_arrays()
    sites = source_sites(ix)
    pair_keys = np.unique(physical)

    print(
        'ROAD_NODES:', n,
        'DIRECTED_EDGES:', len(ww),
        'UNDIRECTED_ENDPOINT_PAIR_PROXIES:', len(pair_keys),
        'REGISTERED_FAST_SITE_PROXIES:', len(sites),
        flush=True
    )

    dc_masks = (
        [('L000_R00', 0, 0)]
        + [
            (f'L090_R{rep:02d}', 90, rep)
            for rep in range(3)
        ]
        + [('L100_R00', 100, 0)]
    )

    site_sets = {
        mask: sites_for_mask(sites, rep, loss)
        for mask, loss, rep in dc_masks
    }

    road_masks = [('ROAD_0000BP_R00', 0, 0, None)]

    for bp in (10, 50):
        for rep in range(3):
            scores = np.fromiter(
                (
                    int.from_bytes(
                        hashlib.sha256(
                            f'FromNCharge18Y-Road-r{rep}-{int(key)}'
                            .encode()
                        ).digest()[:8],
                        'big'
                    )
                    for key in pair_keys
                ),
                dtype=np.uint64,
                count=len(pair_keys)
            )

            order = np.lexsort((pair_keys, scores))
            nclose = len(pair_keys) * bp // 10000
            closed = pair_keys[order[:nclose]]

            road_masks.append(
                (f'ROAD_{bp:04d}BP_R{rep:02d}',
                 bp, rep, closed)
            )

            print(
                'PHYSICAL_ENDPOINT_PAIR_MASK:',
                bp, rep,
                'PAIRS_TO_REMOVE:', len(closed),
                flush=True
            )

    intact_reference = {}
    results = []

    for road_id, bp, road_rep, closed in road_masks:
        reverse, removed_arcs = build_graph(
            rr, cc, ww, physical, closed, n
        )

        if bp and removed_arcs <= 0:
            raise RuntimeError('Road closure removed no arcs')

        same_road_all_sites = None

        for dc_id, loss, dc_rep in dc_masks:
            nodes, survivor_count = site_sets[dc_id]
            distances = shortest(reverse, nodes, n)

            if same_road_all_sites is None:
                same_road_all_sites = distances
            else:
                check_monotonic(
                    distances, same_road_all_sites,
                    road_id + '/' + dc_id
                )

            if bp == 0:
                intact_reference[dc_id] = distances.copy()
                old = reference_rows[dc_id]

                count = int(np.isfinite(distances).sum())
                if count != int(
                    old['nodes_that_can_reach_fast_registry_proxy']
                ):
                    raise RuntimeError(
                        'Stage18X reachability replay mismatch: ' + dc_id
                    )

                old_median = old['median_m_among_reachable']
                actual_median = (
                    float(np.median(distances[np.isfinite(distances)]))
                    if count else None
                )

                if old_median:
                    if (
                        actual_median is None
                        or abs(float(old_median)-actual_median) > .001
                    ):
                        raise RuntimeError(
                            'Stage18X median replay mismatch: ' + dc_id
                        )
                elif actual_median is not None:
                    raise RuntimeError('Stage18X empty-domain mismatch')
            else:
                check_monotonic(
                    distances, intact_reference[dc_id],
                    road_id + '/' + dc_id
                )

            reachable_mask = np.isfinite(distances)
            reachable = int(reachable_mask.sum())

            paired = (
                reachable_mask
                & np.isfinite(intact_reference[dc_id])
            )
            paired_extra = (
                distances[paired] - intact_reference[dc_id][paired]
            )

            if np.any(paired_extra < -1e-6):
                raise RuntimeError('Negative paired road detour')

            row = {
                'road_mask_id': road_id,
                'road_endpoint_pair_loss_basis_points': bp,
                'road_mask_replicate': road_rep,
                'removed_endpoint_pair_proxies':
                    0 if closed is None else len(closed),
                'removed_directed_arcs': removed_arcs,
                'site_mask_id': dc_id,
                'registry_fast_source_loss_percent': loss,
                'site_mask_replicate': dc_rep,
                'surviving_registry_sources': survivor_count,
                'unique_surviving_road_nodes': len(nodes),
                'road_nodes': n,
                'nodes_with_directional_path': reachable,
                'nodes_without_directional_path': n-reachable,
                'nodes_within_5km':
                    int(np.count_nonzero(distances <= 5000)),
                'nodes_within_10km':
                    int(np.count_nonzero(distances <= 10000)),
                'median_distance_reachable_m':
                    f'{np.median(distances[reachable_mask]):.3f}'
                    if reachable else '',
                'p90_distance_reachable_m':
                    f'{np.quantile(distances[reachable_mask], .9):.3f}'
                    if reachable else '',
                'newly_unreachable_vs_intact_road_same_site_mask':
                    int(np.count_nonzero(
                        np.isfinite(intact_reference[dc_id])
                        & ~reachable_mask
                    )),
                'paired_median_road_extra_distance_m':
                    f'{np.median(paired_extra):.3f}'
                    if len(paired_extra) else '',
                'operational_charger_service_observed': 'NO',
                'actual_emergency_missions_observed': 'NO'
            }
            results.append(row)

            print(
                'BERLIN_JOINT:', road_id, dc_id,
                'REMOVED_ARCS:', removed_arcs,
                'ACCESS_NODES:', reachable,
                'ROAD_NEWLY_UNREACHABLE:',
                    row[
                        'newly_unreachable_vs_intact_road_same_site_mask'
                    ],
                'MEDIAN_M:',
                    row['median_distance_reachable_m'],
                flush=True
            )

    if len(results) != 35:
        raise RuntimeError('Incomplete 7 x 5 joint design')

    print(
        'EXACT_18X_INTACT_ROAD_REPLAY_FOR_5_SITE_MASKS: VERIFIED',
        flush=True
    )

    output_status = save_once(OUT, csv_data(results))

    report = {
        'stage': '0.18Y',
        'status':
            'BERLIN_35_PAIRED_ROAD_ENDPOINT_AND_FAST_REGISTRY_SITE_MASKS_AUDITED',
        'source_18x_audit_sha256': sha(XA),
        'source_18x_result_csv_sha256': sha(ref_csv),
        'source_road_sqlite_sha256': sha(ROAD),
        'source_fast_snap_sha256': sha(SNAP),
        'road_nodes': n,
        'directed_edges': len(ww),
        'undirected_endpoint_pair_proxy_count': len(pair_keys),
        'snap_valid_fast_registry_records': len(sites),
        'road_mask_count': len(road_masks),
        'site_mask_count': len(dc_masks),
        'joint_cell_count': len(results),
        'intact_road_18x_result_replay': True,
        'result_csv': str(OUT.relative_to(ROOT)),
        'result_csv_sha256': sha(OUT),
        'scientific_limits': {
            'endpoint_pairs_are_physical_road_segment_proxies_not_verified_unique_street_segments': True,
            'road_closures_are_hypothetical_not_historical': True,
            'source_site_outages_are_hypothetical': True,
            'registry_access_flag_zero_for_all_fast_sources': True,
            'live_dc_status_verified': False,
            'measured_emergency_vehicle_missions': False,
            'road_node_coverage_is_not_population_or_ems_incident_coverage': True,
            'paired_road_extra_is_only_among_jointly_reachable_nodes': True,
            'source_files_modified': False,
            'prior_outputs_modified': False,
            'manuscript_modified': False
        }
    }

    audit_status = save_once(
        AUDIT,
        (
            json.dumps(
                report, sort_keys=True,
                ensure_ascii=False, indent=2
            ) + '\n'
        ).encode('utf-8')
    )

    print('\n========== FINAL 0.18Y ==========', flush=True)
    print('STATUS:', report['status'])
    print('ROAD_MASKS:', len(road_masks))
    print('DC_SITE_MASKS:', len(dc_masks))
    print('JOINT_ROWS:', len(results))
    print('INTACT_18X_REPLAY: VERIFIED')
    print('RESULT_STATUS:', output_status)
    print('AUDIT_STATUS:', audit_status)
    print('RESULT_SHA256:', sha(OUT))
    print('AUDIT_SHA256:', sha(AUDIT))
    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========', flush=True)


if __name__ == '__main__':
    main()
