#!/usr/bin/env python3
"""Equal-164-arc London mission-route robustness.
Counterfactual closures; no observed road failures or EV outcomes.
"""
import csv
import hashlib
import json
import math
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'

B = T / 'stage16cb_london_equal164_closure_audit.json'
P = T / 'stage16c_london_edge_budget_source_preflight_audit.json'
ROAD = R / 'data/processed/roads/london/london_roads.sqlite3'
PAIRS = T / 'london_2025_fire_station_incident_pairs.csv'
HOLDOUT_MANIFEST = T / 'stage16cc_london_holdout_identity_manifest.csv'
INCS = T / 'london_2025_incident_road_snap.csv'

CHECK = T / 'stage16cc_london_equal164_checkpoints'
OUT = T / 'stage16cc_london_equal164_mission_route_sensitivity.csv'
AUD = T / 'stage16cc_london_equal164_mission_route_audit.json'


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(1048576), b''):
            h.update(block)
    return h.hexdigest()


def read(p):
    with p.open(newline='', encoding='utf-8-sig') as f:
        yield from csv.DictReader(f)


def columns(p):
    with p.open(newline='', encoding='utf-8-sig') as f:
        return csv.DictReader(f).fieldnames or []


def save(p, fields, records):
    tmp = p.with_name(p.name + '.part')
    try:
        with tmp.open('w', newline='', encoding='utf-8') as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(records)
        tmp.replace(p)
    finally:
        tmp.unlink(missing_ok=True)


def col(names, choices):
    low = {x.lower(): x for x in names}
    for x in choices:
        if x.lower() in low:
            return low[x.lower()]
    return None


def norm(s):
    return ' '.join(str(s).strip().lower().split())


def node_column(fields):
    options = (
        'nearest_road_node_index',
        'nearest_graph_node_index',
        'nearest_graph_index',
        'road_node_index',
        'graph_node_index',
        'station_graph_node_index',
        'incident_graph_node_index',
        'nearest_osm_node_id',
        'nearest_osm_id',
        'nearest_road_osm_id',
        'nearest_road_node_id',
        'nearest_node_osm_id',
        'road_node_osm_id',
        'osm_node_id',
        'nearest_node_id',
        'road_node_id',
        'node_id'
    )
    c = col(fields, options)
    if c:
        return c, 'index' if 'index' in c.lower() else 'osm'
    return None, None


def index_value(v, kind, nodes):
    x = int(str(v).strip())
    if kind == 'index':
        return x if 0 <= x < len(nodes) else None
    k = int(np.searchsorted(nodes, x))
    if k < len(nodes) and int(nodes[k]) == x:
        return k
    return None


def graph_from_sqlite():
    db = sqlite3.connect(
        'file:' + str(ROAD) + '?mode=ro',
        uri=True
    )
    try:
        nodes = np.fromiter(
            (int(x[0]) for x in db.execute(
                'SELECT osm_id FROM road_nodes ORDER BY osm_id'
            )),
            dtype=np.int64
        )
        assert len(nodes) > 100000
        assert np.all(np.diff(nodes) > 0)

        batches = []
        cursor = db.execute(
            'SELECT from_node, to_node, length_m FROM road_edges'
        )
        total = 0
        while True:
            batch = cursor.fetchmany(200000)
            if not batch:
                break
            batches.append(np.asarray(batch, dtype=np.float64))
            total += len(batch)
            print('[LIVE] Road edges loaded:', total, flush=True)
    finally:
        db.close()

    edges = np.concatenate(batches)
    source = edges[:, 0].astype(np.int64)
    target = edges[:, 1].astype(np.int64)
    length = edges[:, 2]
    del edges, batches

    ii = np.searchsorted(nodes, source)
    jj = np.searchsorted(nodes, target)
    assert np.all(ii < len(nodes))
    assert np.all(jj < len(nodes))
    assert np.all(nodes[ii] == source)
    assert np.all(nodes[jj] == target)
    assert np.all(np.isfinite(length))
    assert np.all(length > 0)

    n = len(nodes)
    keys = ii.astype(np.int64) * n + jj
    order = np.argsort(keys, kind='stable')
    ordered = keys[order]
    starts = np.r_[0, 1 + np.flatnonzero(np.diff(ordered))]
    unique = ordered[starts]
    weights = np.minimum.reduceat(length[order], starts)

    graph = csr_matrix(
        (
            weights,
            (
                (unique // n).astype(np.int32),
                (unique % n).astype(np.int32)
            )
        ),
        shape=(n, n)
    )
    assert graph.nnz == len(unique)
    assert np.all(graph.data > 0)

    print(
        '[LIVE] Graph nodes:', n,
        '| unique directed arcs:', graph.nnz,
        flush=True
    )
    return nodes, graph


def incident_indices(nodes, wanted):
    fields = columns(INCS)
    key = col(fields, ('incident_number', 'incidentnumber', 'incident_id'))
    node, kind = node_column(fields)
    print('INCIDENT_SNAP_COLUMNS:', fields, flush=True)
    assert key and node, 'Incident-node schema unresolved'

    found = {}
    for row in read(INCS):
        ident = str(row[key]).strip()
        if ident not in wanted:
            continue
        idx = index_value(row[node], kind, nodes)
        if idx is None:
            continue
        if ident in found and found[ident] != idx:
            raise RuntimeError('Conflicting incident node: ' + ident)
        found[ident] = idx

    assert len(found) == len(wanted), (
        'Unmatched incident identifiers',
        len(found), len(wanted)
    )
    return found, node, kind


def station_sources(nodes, required):
    candidates = []
    inspected = []

    for directory in (T, R / 'data/processed/london'):
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob('*.csv')):
            filename = path.name.lower()
            if not any(x in filename for x in ('station', 'fire', 'london')):
                continue
            if any(x in filename for x in (
                'arc', 'anchor', 'mask', 'corridor',
                'stress', 'sensitivity', 'effect', 'case'
            )):
                continue

            fields = columns(path)
            name = col(fields, ('station_name', 'station', 'stationname'))
            if name is None:
                continue
            node, kind = node_column(fields)
            lat = col(fields, ('latitude', 'station_latitude', 'lat'))
            lon = col(fields, ('longitude', 'station_longitude', 'lon', 'lng'))
            inspected.append({
                'path': str(path.relative_to(R)),
                'columns': fields[:25],
                'node_column': node
            })
            if node is None and (lat is None or lon is None):
                continue

            mapping = {}
            conflicting = False

            for row in read(path):
                name_value = norm(row.get(name, ''))
                if name_value not in required:
                    continue
                try:
                    if node:
                        item = index_value(row[node], kind, nodes)
                    else:
                        item = (float(row[lat]), float(row[lon]))
                    if item is None:
                        continue
                    if name_value in mapping and mapping[name_value] != item:
                        conflicting = True
                    mapping[name_value] = item
                except (ValueError, TypeError):
                    continue

            if not conflicting and len(mapping) == len(required):
                candidates.append((path, kind if node else 'coordinates', mapping))

    print('STATION_SCHEMA_DISCOVERY:', inspected[:30], flush=True)
    print(
        'COMPLETE_STATION_SOURCES:',
        [str(p.relative_to(R)) for p, _, _ in candidates],
        flush=True
    )
    return candidates


def select_station_mapping(nodes, graph, candidates, missions, incidents):
    sample = missions[::max(1, len(missions) // 30)][:30]
    scored = []
    for path, kind, original in candidates:
        mapping = original
        if kind == 'coordinates':
            db = sqlite3.connect(
                'file:' + str(ROAD) + '?mode=ro', uri=True
            )
            try:
                locations = np.asarray(db.execute(
                    'SELECT lon, lat FROM road_nodes ORDER BY osm_id'
                ).fetchall(), dtype=np.float64)
            finally:
                db.close()

            assert len(locations) == len(nodes)
            scale = math.cos(math.radians(51.5))
            tree = cKDTree(
                np.column_stack((
                    locations[:, 0] * scale,
                    locations[:, 1]
                ))
            )
            names = sorted(mapping)
            points = np.asarray([
                [mapping[n][1] * scale, mapping[n][0]]
                for n in names
            ])
            distances, locations_idx = tree.query(points)
            if float(np.max(distances)) * 111000 > 250:
                continue
            mapping = dict(zip(
                names, [int(x) for x in locations_idx]
            ))

        errors = []
        for name in sorted(set(norm(x['station_name']) for x in sample)):
            d = dijkstra(
                graph, directed=True, indices=int(mapping[name])
            )
            for row in sample:
                if norm(row['station_name']) == name:
                    expected = float(row['directed_distance_m'])
                    actual = float(d[incidents[row['incident_number']]])
                    errors.append(abs(actual - expected))

        if errors:
            scored.append((max(errors), float(np.median(errors)), path, mapping))

    print(
        'STATION_MAPPING_BASELINE_ERRORS:',
        [(str(p.relative_to(R)), a, b) for a, b, p, _ in scored],
        flush=True
    )
    scored.sort(key=lambda x: (x[0], x[1]))
    if not scored or scored[0][0] > 0.5:
        raise RuntimeError(
            'No station mapping reproduces baseline within 0.5m. '
            'Closure routing was not started.'
        )
    _, _, path, mapping = scored[0]
    return path, mapping


def main():
    audit = json.loads(B.read_text(encoding='utf-8'))
    pre = json.loads(P.read_text(encoding='utf-8'))

    assert audit['status'] == (
        'LONDON_EQUAL_164_DIRECTED_ARC_CLOSURE_MASKS_VERIFIED'
    )
    assert pre['status'] == (
        'LONDON_EDGE_BUDGET_SOURCE_PREFLIGHT_VERIFIED'
    )
    assert audit['equal_directed_arc_budget'] == 164
    assert audit['scenario_masks'] == 33
    assert sha(ROAD) == audit['road_sqlite_sha256']
    assert sha(R / audit['mask_csv']) == audit['mask_csv_sha256']
    assert sha(R / audit['summary_csv']) == audit['summary_sha256']
    for filename, fingerprint in audit['upstream_sha256'].items():
        assert sha(T / filename) == fingerprint

    fields = columns(PAIRS)
    print('MISSION_PAIR_COLUMNS:', fields, flush=True)
    assert {
        'incident_number', 'station_name',
        'split', 'directed_distance_m'
    }.issubset(fields)

    # Verified source-identity crosswalk: preserve
    # original routing distances, select holdout IDs
    # from the independently dated source.
    manifest_rows = list(read(HOLDOUT_MANIFEST))
    manifest_keys = {
        (
            str(x['incident_number']).strip(),
            norm(x['station_name'])
        )
        for x in manifest_rows
    }
    assert len(manifest_rows) == len(manifest_keys) == 3096

    all_missions = list(read(PAIRS))
    assert len(all_missions) == 16480
    missions = [
        row for row in all_missions
        if (
            str(row['incident_number']).strip(),
            norm(row['station_name'])
        ) in manifest_keys
    ]
    assert len(missions) == 3096
    assert {
        (
            str(x['incident_number']).strip(),
            norm(x['station_name'])
        )
        for x in missions
    } == manifest_keys
    assert len({
        (x['incident_number'], x['station_name'])
        for x in missions
    }) == 3096
    # A zero may represent coincident snapped nodes.
    # Accept only finite non-negative source distances.
    # The mandatory full 3096-route Dijkstra replay
    # below determines whether any zero is genuine.
    assert all(
        math.isfinite(float(x['directed_distance_m']))
        and float(x['directed_distance_m']) >= 0
        for x in missions
    )
    print(
        'HOLDOUT_ZERO_DISTANCE_SOURCE_ROWS:',
        sum(
            float(x['directed_distance_m']) == 0
            for x in missions
        ),
        flush=True
    )

    missions.sort(
        key=lambda x: (norm(x['station_name']), x['incident_number'])
    )
    stations_needed = set(norm(x['station_name']) for x in missions)
    print(
        '[LIVE] Holdout pairs:', len(missions),
        '| stations:', len(stations_needed),
        flush=True
    )

    nodes, graph = graph_from_sqlite()
    incidents, incident_column, incident_kind = incident_indices(
        nodes, set(x['incident_number'] for x in missions)
    )
    station_candidates = station_sources(nodes, stations_needed)
    assert station_candidates, (
        'No complete station-node source. '
        'Inspect STATION_SCHEMA_DISCOVERY.'
    )
    station_source, station_nodes = select_station_mapping(
        nodes, graph, station_candidates, missions, incidents
    )
    print(
        '[LIVE] Station source selected:',
        station_source.relative_to(R),
        flush=True
    )

    groups = {name: [] for name in stations_needed}
    for index, row in enumerate(missions):
        groups[norm(row['station_name'])].append(index)

    initial_out = np.full(len(missions), np.inf)
    initial_back = np.full(len(missions), np.inf)
    reverse = graph.transpose().tocsr()

    for number, name in enumerate(sorted(stations_needed), 1):
        idx = groups[name]
        targets = np.asarray([
            incidents[missions[j]['incident_number']]
            for j in idx
        ], dtype=np.int64)
        origin = int(station_nodes[name])
        outbound = dijkstra(graph, directed=True, indices=origin)
        returning = dijkstra(reverse, directed=True, indices=origin)
        initial_out[idx] = outbound[targets]
        initial_back[idx] = returning[targets]

        if number % 20 == 0 or number == len(stations_needed):
            print(
                '[LIVE] Intact baseline station:',
                number, '/', len(stations_needed),
                flush=True
            )

    reference = np.asarray([
        float(x['directed_distance_m'])
        for x in missions
    ])
    assert np.all(np.isfinite(initial_out))
    assert np.all(np.isfinite(initial_back))

    max_error = float(np.max(np.abs(initial_out - reference)))
    if max_error > 0.5:
        raise RuntimeError(
            'Full 3096-pair baseline mismatch: '
            + str(max_error) + ' m. No closures simulated.'
        )

    print(
        '[LIVE] 3096 intact outbound routes reproduced.',
        'Maximum error m:', round(max_error, 6),
        flush=True
    )

    n = len(nodes)
    row_numbers = np.repeat(
        np.arange(n, dtype=np.int32),
        np.diff(graph.indptr)
    )
    col_numbers = graph.indices.astype(np.int64)
    physical_keys = (
        np.minimum(row_numbers, col_numbers).astype(np.int64) * n
        + np.maximum(row_numbers, col_numbers).astype(np.int64)
    )
    del row_numbers, col_numbers

    masks = defaultdict(list)
    for row in read(R / audit['mask_csv']):
        masks[row['mask_id']].append((
            int(row['source_graph_node_index']),
            int(row['target_graph_node_index']),
            int(row['directed_arc_count_at_pair'])
        ))

    mask_summary = list(read(R / audit['summary_csv']))
    assert len(mask_summary) == 33
    assert len(masks) == 33
    CHECK.mkdir(exist_ok=True)

    result = []

    for index, mask_row in enumerate(mask_summary, 1):
        identifier = mask_row['mask_id']
        checkpoint = CHECK / (identifier + '.csv')
        metadata_path = CHECK / (identifier + '.json')

        links = masks[identifier]
        assert sum(w for _, _, w in links) == 164

        selected = np.asarray([
            min(a, b) * n + max(a, b)
            for a, b, _ in links
        ], dtype=np.int64)

        signature = hashlib.sha256(
            (
                sha(B) + sha(ROAD) + sha(PAIRS) + sha(HOLDOUT_MANIFEST)
                + sha(INCS) + sha(station_source)
                + identifier + str(sorted(links))
            ).encode()
        ).hexdigest()

        if checkpoint.is_file() or metadata_path.is_file():
            assert checkpoint.is_file() and metadata_path.is_file()
            meta = json.loads(metadata_path.read_text(encoding='utf-8'))
            assert meta['source_signature'] == signature
            assert meta['csv_sha256'] == sha(checkpoint)
            current = list(read(checkpoint))
            assert len(current) == 3096
            assert all(x['mask_id'] == identifier for x in current)
            print(
                '[LIVE] Verified prior checkpoint:', identifier,
                flush=True
            )

        else:
            removed = np.isin(physical_keys, selected)
            arc_count = int(np.count_nonzero(removed))
            assert arc_count == 164, (identifier, arc_count)

            working = graph.copy()
            working.data[removed] = 0.0
            working.eliminate_zeros()
            backward = working.transpose().tocsr()

            print(
                '[LIVE] Routing mask', index, '/33:',
                identifier, '| removed arcs:', arc_count,
                flush=True
            )

            computed = []

            for station_number, name in enumerate(
                sorted(stations_needed), 1
            ):
                sample_ids = groups[name]
                targets = np.asarray([
                    incidents[missions[j]['incident_number']]
                    for j in sample_ids
                ], dtype=np.int64)
                origin = int(station_nodes[name])

                outward_dist = dijkstra(
                    working, directed=True, indices=origin
                )
                inward_dist = dijkstra(
                    backward, directed=True, indices=origin
                )

                for j, target in zip(sample_ids, targets):
                    outward = float(outward_dist[target])
                    inward = float(inward_dist[target])
                    reference_out = float(initial_out[j])
                    reference_in = float(initial_back[j])

                    reachable = (
                        math.isfinite(outward)
                        and math.isfinite(inward)
                    )

                    if reachable:
                        assert outward + 1e-4 >= reference_out
                        assert inward + 1e-4 >= reference_in

                    computed.append((j, {
                        'mask_id': identifier,
                        'road_variant': mask_row['road_variant'],
                        'replicate': mask_row['replicate'],
                        'incident_number': missions[j]['incident_number'],
                        'station_name': missions[j]['station_name'],
                        'outbound_baseline_m': f'{reference_out:.6f}',
                        'return_baseline_m': f'{reference_in:.6f}',
                        'outbound_masked_m':
                            f'{outward:.6f}' if math.isfinite(outward) else '',
                        'return_masked_m':
                            f'{inward:.6f}' if math.isfinite(inward) else '',
                        'newly_unreachable': 'NO' if reachable else 'YES',
                        'roundtrip_extra_m':
                            f'{outward + inward - reference_out - reference_in:.6f}'
                            if reachable else '',
                        'real_road_outage_observed': 'NO',
                        'real_ev_mission_observed': 'NO'
                    }))

                if (
                    station_number % 20 == 0
                    or station_number == len(stations_needed)
                ):
                    print(
                        '[LIVE] Mask', index, '/33 | station',
                        station_number, '/', len(stations_needed),
                        flush=True
                    )

            computed.sort(key=lambda x: x[0])
            payload = [x[1] for x in computed]
            assert len(payload) == 3096
            save(checkpoint, list(payload[0]), payload)

            meta = {
                'mask_id': identifier,
                'source_signature': signature,
                'csv_sha256': sha(checkpoint),
                'row_count': 3096
            }
            tempmeta = metadata_path.with_suffix('.json.part')
            tempmeta.write_text(
                json.dumps(meta, indent=2) + '\n',
                encoding='utf-8'
            )
            tempmeta.replace(metadata_path)
            del working, backward, removed

        current = list(read(checkpoint))
        reachable = [
            x for x in current
            if x['newly_unreachable'] == 'NO'
        ]
        extra = np.asarray([
            float(x['roundtrip_extra_m'])
            for x in reachable
        ])
        assert len(extra) > 0
        assert np.all(extra >= -0.001)

        result.append({
            'mask_id': identifier,
            'road_variant': mask_row['road_variant'],
            'replicate': mask_row['replicate'],
            'retained_target_pairs': int(mask_row['kept_target_pairs']),
            'removed_directed_arcs': 164,
            'holdout_pairs': 3096,
            'newly_unreachable': 3096 - len(reachable),
            'detoured_gt10m': int(np.sum(extra > 10)),
            'median_extra_km_reachable':
                round(float(np.median(extra) / 1000), 6),
            'p95_extra_km_reachable':
                round(float(np.percentile(extra, 95) / 1000), 6),
            'checkpoint_sha256': sha(checkpoint)
        })

        print(
            '[LIVE] MASK COMPLETED:', index, '/33',
            '| unreachable:', result[-1]['newly_unreachable'],
            '| detoured >10m:', result[-1]['detoured_gt10m'],
            flush=True
        )

    save(OUT, list(result[0]), result)

    report = {
        'stage': '0.16C-C',
        'status': 'LONDON_EQUAL164_HOLDOUT_DIRECTED_ROUTES_AUDITED',
        'project_root': str(R),
        'generated_utc': datetime.now(timezone.utc).isoformat(),
        'mask_audit_sha256': sha(B),
        'preflight_sha256': sha(P),
        'road_sqlite_sha256': sha(ROAD),
        'mission_pairs_sha256': sha(PAIRS),
        'holdout_manifest_sha256': sha(HOLDOUT_MANIFEST),
        'dated_mission_pairs_sha256': 'cfac0eb81eaaa51d1ff3a2a168d2682acdc76ee998892a70e76fc89984453d49',
        'incident_snap_sha256': sha(INCS),
        'station_source': str(station_source.relative_to(R)),
        'station_source_sha256': sha(station_source),
        'incident_index_column': incident_column,
        'incident_index_kind': incident_kind,
        'original_outbound_max_abs_error_m': round(max_error, 6),
        'holdout_pairs': 3096,
        'station_count': len(stations_needed),
        'mask_count': len(result),
        'arcs_removed_per_mask': 164,
        'summary_csv': str(OUT.relative_to(R)),
        'summary_sha256': sha(OUT),
        'checkpoint_dir': str(CHECK.relative_to(R)),
        'source_data_modified': False,
        'previous_results_modified': False,
        'prism_modified': False,
        'observed_road_outages': False,
        'observed_ev_missions': False
    }

    tmp = AUD.with_name(AUD.name + '.part')
    tmp.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + '\n',
        encoding='utf-8'
    )
    tmp.replace(AUD)

    print()
    print('========== FROMNCHARGE 0.16C-C ==========')
    print('STATUS:', report['status'])
    print('HOLDOUT_PAIRS:', report['holdout_pairs'])
    print('MASK_COUNT:', report['mask_count'])
    print('BASELINE_MAX_ABS_ERROR_M:', max_error)

    for variant in sorted(set(x['road_variant'] for x in result)):
        values = [x for x in result if x['road_variant'] == variant]
        failures = [x['newly_unreachable'] for x in values]
        detours = [x['detoured_gt10m'] for x in values]
        print(
            'VARIANT:', variant,
            '| MASKS:', len(values),
            '| NEWLY_UNREACHABLE_MIN_MEDIAN_MAX:',
            min(failures), float(np.median(failures)), max(failures),
            '| DETOURED_GT10M_MEDIAN:',
            float(np.median(detours))
        )

    print('SUMMARY_SHA256:', report['summary_sha256'])
    print('AUDIT_SHA256:', sha(AUD))
    print('OBSERVED_ROAD_FAILURES: NO')
    print('OBSERVED_EV_MISSION_SUCCESS: NO')
    print('PRISM_MODIFIED: NO')
    print('SEMANTIC_VALIDATION: PASSED')


if __name__ == '__main__':
    main()
