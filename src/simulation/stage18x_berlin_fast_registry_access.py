#!/usr/bin/env python3
"""FromNCharge 0.18X: Berlin directional registry-fast charger reachability.

Road nodes are a network sampling frame, not EMS incidents or population.
Registered fast-charger locations are hypothetical available-site proxies.
No real charger operational status, missions, vehicle energy or closures inferred.
"""
import csv
import hashlib
import io
import json
import math
import os
import sqlite3
from array import array
from collections import Counter
from pathlib import Path

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import dijkstra

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'
W = T / 'stage18w_berlin_source_preflight_audit.json'
SNAP = T / 'berlin_charging_road_snap.csv'
ROAD = ROOT / 'data/processed/roads/berlin/berlin_roads.sqlite3'
OUT = T / 'stage18x_berlin_fast_registry_site_loss_access.csv'
AUDIT = T / 'stage18x_berlin_fast_registry_site_loss_audit.json'


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def immutable(path, data):
    if path.exists():
        if path.read_bytes() != data:
            raise RuntimeError(
                'Existing output differs; not overwriting: ' + str(path)
            )
        return 'IDENTICAL_REUSED'
    temp = path.with_name(path.name + '.tmp')
    temp.write_bytes(data)
    os.replace(temp, path)
    return 'CREATED'


def csv_payload(rows):
    s = io.StringIO(newline='')
    writer = csv.DictWriter(
        s, fieldnames=list(rows[0]), lineterminator='\n'
    )
    writer.writeheader()
    writer.writerows(rows)
    return s.getvalue().encode('utf-8')


def json_payload(data):
    return (
        json.dumps(
            data, sort_keys=True, ensure_ascii=False, indent=2
        ) + '\n'
    ).encode('utf-8')


def check_source(w, name, path):
    info = w['source_records'][name]
    if info['path'] != str(path.relative_to(ROOT)):
        raise RuntimeError('0.18W source path differs: ' + name)
    if not path.is_file() or path.stat().st_size != info['size_bytes']:
        raise RuntimeError('0.18W source missing/size mismatch: ' + name)
    digest = sha(path)
    if not info['sha256'] or digest != info['sha256']:
        raise RuntimeError('0.18W source SHA256 mismatch: ' + name)
    return digest


def graph():
    uri = ROAD.resolve().as_uri() + '?mode=ro&immutable=1'
    db = sqlite3.connect(uri, uri=True)
    try:
        db.execute('PRAGMA query_only=ON')
        ids = []
        for (node,) in db.execute(
            'SELECT osm_id FROM road_nodes ORDER BY osm_id'
        ):
            ids.append(int(node))

        if not ids or len(ids) != len(set(ids)):
            raise RuntimeError('Road nodes missing or duplicate')

        index = {node: k for k, node in enumerate(ids)}
        print('BERLIN_ROAD_NODES:', len(ids), flush=True)

        rows = array('i')
        cols = array('i')
        weights = array('d')
        absent_endpoints = 0

        query = (
            'SELECT from_node, to_node, MIN(length_m) '
            'FROM road_edges '
            'WHERE length_m IS NOT NULL AND length_m > 0 '
            'GROUP BY from_node, to_node'
        )

        for u, v, length in db.execute(query):
            a = index.get(int(u))
            b = index.get(int(v))
            if a is None or b is None:
                absent_endpoints += 1
                continue

            length = float(length)
            if not math.isfinite(length) or length <= 0:
                raise RuntimeError('Invalid edge length')

            # Reverse graph computes original road-node -> charger paths.
            rows.append(b)
            cols.append(a)
            weights.append(length)

        if not weights or absent_endpoints:
            raise RuntimeError(
                'Invalid road edge endpoints or empty graph: '
                + str(absent_endpoints)
            )

        print(
            'BERLIN_UNIQUE_DIRECTED_EDGES:',
            len(weights),
            flush=True
        )

        reverse = coo_matrix(
            (
                np.frombuffer(weights, dtype=np.float64),
                (
                    np.frombuffer(rows, dtype=np.int32),
                    np.frombuffer(cols, dtype=np.int32)
                )
            ),
            shape=(len(ids), len(ids))
        ).tocsr()

        reverse.sort_indices()

        if reverse.nnz != len(weights):
            raise RuntimeError(
                'Grouped road edges are unexpectedly duplicated'
            )

        return index, reverse, len(weights)
    finally:
        db.close()


def snap_cohort(index):
    with SNAP.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)

        required = {
            'source_id',
            'source_type',
            'nearest_osm_node_id',
            'straight_line_snap_m',
            'source_status',
            'analysis_access_candidate',
            'snap_quality'
        }

        if not required.issubset(reader.fieldnames or []):
            raise RuntimeError('Processed snap CSV schema changed')

        all_rows = 0
        registered_fast = 0
        rejected = Counter()
        source_status = Counter()
        access_flags = Counter()
        candidates = []
        seen = set()

        for row in reader:
            all_rows += 1

            if (
                row['source_type'].strip().casefold()
                != 'schnellladeeinrichtung'
            ):
                continue

            registered_fast += 1
            source_status[row['source_status']] += 1
            access_flags[row['analysis_access_candidate']] += 1

            name = row['source_id'].strip()

            if not name or name in seen:
                raise RuntimeError('Duplicate/missing fast-site ID')
            seen.add(name)

            try:
                dist = float(row['straight_line_snap_m'])
                osm_id = int(row['nearest_osm_node_id'])
            except (ValueError, TypeError):
                rejected['missing_snap_data'] += 1
                continue

            if not math.isfinite(dist) or dist < 0 or dist > 150:
                rejected['snap_distance_gt150m'] += 1
                continue

            if osm_id not in index:
                rejected['road_node_not_found'] += 1
                continue

            candidates.append((name, index[osm_id]))

    if all_rows != 4953:
        raise RuntimeError('Berlin 4953-row source cohort changed')

    if len(candidates) < 10:
        raise RuntimeError(
            'Insufficient source-type fast-site proxies'
        )

    print(
        'BERLIN_REGISTERED_FAST_SOURCES:',
        registered_fast,
        flush=True
    )
    print(
        'BERLIN_FAST_SNAP_VALID:',
        len(candidates),
        flush=True
    )
    print(
        'BERLIN_FAST_SNAP_EXCLUSIONS:',
        dict(rejected),
        flush=True
    )
    print(
        'BERLIN_FAST_ACCESS_FLAG_VALUES:',
        dict(access_flags),
        flush=True
    )
    print(
        'BERLIN_FAST_SOURCE_STATUS_VALUES:',
        dict(source_status),
        flush=True
    )

    return (
        candidates,
        all_rows,
        registered_fast,
        rejected,
        source_status,
        access_flags
    )


def site_order(sites, replicate):
    return sorted(
        sites,
        key=lambda item: (
            hashlib.sha256(
                (
                    f'FromNCharge18X-Berlin-site-loss-'
                    f'r{replicate}-{item[0]}'
                ).encode()
            ).hexdigest(),
            item[0]
        )
    )


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18X ==========',
        flush=True
    )

    w = json.loads(W.read_text(encoding='utf-8'))

    if w.get('status') != (
        'BERLIN_REAL_SOURCE_SCHEMAS_AND_LONDON_LINEAGE_INVENTORIED'
    ):
        raise RuntimeError('0.18W is not validated')

    anchors = {
        'berlin_charging_road_snap': SNAP,
        'berlin_roads': ROAD
    }

    hashes = {
        name: check_source(w, name, path)
        for name, path in anchors.items()
    }

    print(
        'BERLIN_18W_SOURCE_SHA256: VERIFIED',
        flush=True
    )

    node_index, reverse, directed_edges = graph()

    (
        sites,
        source_count,
        fast_count,
        reject,
        statuses,
        flags
    ) = snap_cohort(node_index)

    n_nodes = len(node_index)
    total = len(sites)

    # Nested within replicate, not observed historical outages.
    cases = (
        [(0, 0)]
        + [
            (loss, rep)
            for loss in (10, 25, 50, 75, 90)
            for rep in range(3)
        ]
        + [(100, 0)]
    )

    previous = {}
    results = []
    baseline_reachable = None

    for loss, rep in cases:
        keep = total - math.floor(total * loss / 100)

        if loss == 100:
            keep = 0

        kept = site_order(sites, rep)[:keep]

        selected = np.asarray(
            sorted({node for _, node in kept}),
            dtype=np.int32
        )

        if len(selected):
            dist = dijkstra(
                reverse,
                directed=True,
                indices=selected,
                min_only=True,
                return_predecessors=False
            )

            dist = np.asarray(dist, dtype=np.float64)

            if dist.shape != (n_nodes,):
                raise RuntimeError(
                    'Wrong directional shortest path shape'
                )
        else:
            dist = np.full(n_nodes, np.inf)

        finite = np.isfinite(dist)

        if baseline_reachable is None:
            baseline_reachable = int(np.count_nonzero(finite))

        prior = previous.get(rep)

        if prior is not None:
            if np.any(finite & ~np.isfinite(prior)):
                raise RuntimeError(
                    'More road nodes reachable after DC site loss'
                )

            if np.any(finite & (dist + 1e-6 < prior)):
                raise RuntimeError(
                    'Distance decreased after nested site loss'
                )

        previous[rep] = dist

        observed = dist[finite]
        reachable = int(finite.sum())
        mask_id = f'L{loss:03d}_R{rep:02d}'

        result = {
            'mask_id': mask_id,
            'fast_registry_source_loss_percent': loss,
            'replicate': rep,
            'registered_fast_sources_validly_snapped': total,
            'hypothetical_surviving_sites': len(kept),
            'unique_surviving_road_nodes': len(selected),
            'directed_road_edges': directed_edges,
            'total_road_nodes': n_nodes,
            'nodes_that_can_reach_fast_registry_proxy': reachable,
            'nodes_without_directed_access': n_nodes - reachable,
            'reachable_node_percent':
                f'{100 * reachable / n_nodes:.6f}',
            'nodes_within_5km_directed':
                int(np.count_nonzero(dist <= 5000)),
            'nodes_within_10km_directed':
                int(np.count_nonzero(dist <= 10000)),
            'median_m_among_reachable':
                f'{np.median(observed):.3f}'
                if reachable else '',
            'p90_m_among_reachable':
                f'{np.quantile(observed, .9):.3f}'
                if reachable else '',
            'network_nodes_not_population_or_incidents': 'YES',
            'live_charger_availability_verified': 'NO',
            'road_closures_included': 'NO',
        }

        results.append(result)

        print(
            'BERLIN_FAST_SITE_LOSS:',
            mask_id,
            'SITES:',
            len(kept),
            'REACHABLE_NODES:',
            reachable,
            'MEDIAN_M:',
            result['median_m_among_reachable'],
            flush=True
        )

    if (
        len(results) != 17
        or results[0]['mask_id'] != 'L000_R00'
        or results[-1]['nodes_that_can_reach_fast_registry_proxy'] != 0
    ):
        raise RuntimeError(
            'Site-loss scenario design invalid'
        )

    output_status = immutable(
        OUT,
        csv_payload(results)
    )

    report = {
        'stage': '0.18X',
        'status':
            'BERLIN_17_REGISTERED_FAST_SITE_LOSS_DIRECTED_ACCESS_SCENARIOS_AUDITED',
        'upstream_18w_sha256': sha(W),
        'input_sha256': hashes,
        'processed_registry_rows': source_count,
        'registered_fast_rows': fast_count,
        'valid_150m_fast_site_proxies': total,
        'fast_sites_excluded': dict(reject),
        'source_status_counts': dict(statuses),
        'analysis_access_candidate_flag_counts': dict(flags),
        'road_nodes': n_nodes,
        'unique_directed_road_edges': directed_edges,
        'site_loss_scenarios': len(results),
        'baseline_nodes_with_directed_site_path':
            baseline_reachable,
        'results_csv':
            str(OUT.relative_to(ROOT)),
        'results_sha256': sha(OUT),
        'scientific_limits': {
            'registry_fast_proxy_not_verified_usable_DC_power':
                True,
            'analysis_access_candidate_field_not_overridden_or_used_as_operational_evidence':
                True,
            'no_observed_site_outages': True,
            'no_actual_mission_routes_or_vehicle_battery_results':
                True,
            'no_road_closure_counterfactuals_in_this_stage':
                True,
            'node_fractions_not_population_or_emergency_response_coverage':
                True,
            'no_original_sources_modified': True,
            'no_previous_results_modified': True,
            'manuscript_not_modified': True,
        },
    }

    audit_status = immutable(
        AUDIT,
        json_payload(report)
    )

    print(
        '\n========== FINAL 0.18X ==========',
        flush=True
    )
    print('STATUS:', report['status'])
    print('ROAD_NODES:', n_nodes)
    print('ROAD_DIRECTED_EDGES:', directed_edges)
    print('FAST_REGISTRY_ROWS:', fast_count)
    print('VALID_FAST_SITE_PROXIES:', total)
    print('SCENARIO_ROWS:', len(results))
    print('RESULT_CSV_STATUS:', output_status)
    print('AUDIT_STATUS:', audit_status)
    print('RESULT_CSV_SHA256:', sha(OUT))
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
