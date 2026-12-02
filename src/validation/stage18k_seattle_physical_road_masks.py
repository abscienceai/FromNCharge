#!/usr/bin/env python3
"""FromNCharge 0.18K: audited physical-segment road closure masks."""
import hashlib
import heapq
import json
import math
import sqlite3
import struct
from collections import Counter
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
TAB = ROOT / 'results/tables'

F = TAB / 'stage18f_seattle_road_semantics_audit.json'
G = TAB / 'stage18g_seattle_directed_roundtrip_audit.json'
I = TAB / 'stage18i_seattle_paired_mechanism_audit.json'
J = TAB / 'stage18j_seattle_disruption_design_audit.json'

MASK_OUT = TAB / 'stage18k_seattle_physical_road_masks.json'
AUDIT_OUT = TAB / 'stage18k_seattle_physical_road_mask_audit.json'

DB = ROOT / 'data/processed/roads/seattle/seattle_roads.sqlite3'

SEED = 20261109
LEVELS = (0.0, 0.001, 0.005)
REPLICATES = 3
EDGE_EXPECTED = 3605778


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for part in iter(lambda: f.read(1 << 20), b''):
            h.update(part)
    return h.hexdigest()


def read_audit(path, status):
    if not path.is_file():
        raise RuntimeError(
            'Missing upstream audit: ' + str(path)
        )

    obj = json.loads(
        path.read_text(encoding='utf-8')
    )

    if obj.get('status') != status:
        raise RuntimeError(
            'Unexpected audit status: ' + str(path)
        )

    return obj


def immutable(path, payload):
    if path.exists():
        if path.read_bytes() != payload:
            raise RuntimeError(
                'Existing result differs; refusing overwrite: '
                + str(path)
            )
        return 'IDENTICAL_REUSED'

    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(payload)
    tmp.replace(path)
    return 'CREATED'


def encoded(obj):
    return (
        json.dumps(
            obj,
            ensure_ascii=False,
            indent=2,
            sort_keys=True
        ) + '\n'
    ).encode('utf-8')


def key_text(k):
    return ':'.join(str(v) for v in k)


def priority(k, replicate):
    packed = struct.pack('>qqqq', *k)

    value = hashlib.blake2b(
        packed,
        digest_size=8,
        key=str(SEED + replicate).encode('ascii'),
        person=b'FN18Kroadmask'
    ).digest()

    return int.from_bytes(value, 'big')


def gate():
    f = read_audit(
        F,
        'SEATTLE_DIRECTED_ROAD_SEMANTICS_PREFLIGHT_AUDITED'
    )

    g = read_audit(
        G,
        'SEATTLE_33_STATION_1024_INCIDENT_DIRECTED_ROUNDTRIP_PILOT_AUDITED'
    )

    i = read_audit(
        I,
        'SEATTLE_PAIRED_ASSIGNMENT_CONTINUOUS_SOC_THRESHOLDS_AUDITED'
    )

    j = read_audit(
        J,
        'SEATTLE_DC_PROXY_AND_PAIRED_DISRUPTION_DESIGN_AUDITED'
    )

    if (
        g['upstream_18f_sha256'] != sha(F)
        or i['upstream_18g_audit_sha256'] != sha(G)
        or j['upstream_18i_sha256'] != sha(I)
        or j['seattle_road_graph_sha256']
        != f['source_road_db_sha256']
        or j['road_mask_planned_count'] != 7
        or j['dc_site_loss_mask_count'] != 17
        or j['planned_joint_scenario_cells'] != 119
    ):
        raise RuntimeError(
            '18F/G/I/J research lineage or design mismatch'
        )

    if (
        not DB.exists()
        or DB.stat().st_size
        != f['source_road_db_size_bytes']
    ):
        raise RuntimeError(
            'Seattle road graph missing or changed size'
        )

    if sha(DB) != f['source_road_db_sha256']:
        raise RuntimeError(
            'Seattle road graph checksum mismatch'
        )

    dc_mask = ROOT / j['dc_mask_json']
    dc_sites = ROOT / j['eligible_dc_site_csv']

    if (
        sha(dc_mask) != j['dc_mask_json_sha256']
        or sha(dc_sites)
        != j['eligible_dc_site_csv_sha256']
    ):
        raise RuntimeError(
            'DC loss mask input checksum mismatch'
        )

    dc = json.loads(
        dc_mask.read_text(encoding='utf-8')
    )

    if (
        len(dc['masks']) != 17
        or dc['site_count'] != 147
    ):
        raise RuntimeError(
            'DC source mask design changed'
        )

    if (
        int(f['directed_stored_edge_rows'])
        != EDGE_EXPECTED
        or f['invalid_edge_rows']
    ):
        raise RuntimeError(
            'Unexpected 0.18F topology'
        )

    print(
        'SOURCE_LINEAGE_AND_SHA256: VERIFIED',
        flush=True
    )
    print(
        'DC_SITE_MASK_COUNT:',
        len(dc['masks']),
        flush=True
    )

    return f, j


def scan_physical(f):
    # Keep sufficient bottom-hash candidates for
    # exact 0.5% physical-segment sampling.
    cap = math.floor(
        EDGE_EXPECTED * max(LEVELS) + 0.5
    )

    heaps = [[] for _ in range(REPLICATES)]
    stats = Counter()

    source_rows = 0
    last_way = None
    per_way = {}
    next_report = 250000

    def flush(way, segments):
        nonlocal next_report

        if way is None:
            return

        for (
            index, low, high
        ), (
            n_arcs, direction_bits
        ) in segments.items():

            stats[
                'distinct_physical_segment_keys'
            ] += 1

            key_count = (
                'arcs_per_physical_'
                + str(min(n_arcs, 3))
                + ('plus' if n_arcs > 3 else '')
            )
            stats[key_count] += 1

            if (direction_bits & 3) == 3:
                stats[
                    'physical_segments_with_both_recorded_directions'
                ] += 1
            else:
                stats[
                    'physical_segments_with_one_recorded_direction'
                ] += 1

            if n_arcs > 2:
                stats[
                    'physical_segments_with_more_than_two_edge_rows'
                ] += 1

            if low == high:
                stats[
                    'self_loop_physical_keys_excluded'
                ] += 1
                stats[
                    'self_loop_directed_rows_excluded'
                ] += n_arcs
                continue

            stats[
                'mask_eligible_physical_segments'
            ] += 1

            stats[
                'mask_eligible_directed_edge_rows'
            ] += n_arcs

            physical_key = (
                way, index, low, high
            )

            for rep in range(REPLICATES):
                score = priority(
                    physical_key,
                    rep
                )

                item = (
                    -score,
                    -way,
                    -index,
                    -low,
                    -high,
                    n_arcs
                )

                heap = heaps[rep]

                if len(heap) < cap:
                    heapq.heappush(
                        heap,
                        item
                    )

                elif item[:5] > heap[0][:5]:
                    heapq.heapreplace(
                        heap,
                        item
                    )

            if (
                stats[
                    'mask_eligible_physical_segments'
                ] >= next_report
            ):
                print(
                    'PHYSICAL_SEGMENTS_INSPECTED:',
                    stats[
                        'mask_eligible_physical_segments'
                    ],
                    flush=True
                )

                next_report += 250000

    connection = sqlite3.connect(
        DB.as_uri() + '?mode=ro',
        uri=True,
        timeout=30
    )

    connection.execute(
        'PRAGMA query_only=ON'
    )

    try:
        cursor = connection.execute(
            'SELECT osm_way_id, segment_index, '
            'from_node, to_node '
            'FROM road_edges '
            'ORDER BY osm_way_id'
        )

        while True:
            batch = cursor.fetchmany(100000)

            if not batch:
                break

            for way, idx, u, v in batch:
                source_rows += 1

                if any(
                    x is None
                    for x in (way, idx, u, v)
                ):
                    raise RuntimeError(
                        'Null physical segment identity found'
                    )

                way, idx, u, v = (
                    int(way),
                    int(idx),
                    int(u),
                    int(v)
                )

                if last_way != way:
                    flush(
                        last_way,
                        per_way
                    )

                    last_way = way
                    per_way = {}

                low, high = (
                    (u, v)
                    if u <= v
                    else (v, u)
                )

                key = (
                    idx, low, high
                )

                bit = (
                    4 if low == high
                    else 1 if u == low
                    else 2
                )

                record = per_way.get(key)

                if record is None:
                    per_way[key] = [
                        1, bit
                    ]
                else:
                    record[0] += 1
                    record[1] |= bit

            if (
                source_rows % 500000
                < len(batch)
            ):
                print(
                    'STORED_EDGE_ROWS_SCANNED:',
                    source_rows,
                    flush=True
                )

        flush(
            last_way,
            per_way
        )

    finally:
        connection.close()

    if source_rows != EDGE_EXPECTED:
        raise RuntimeError(
            'Raw directed-edge count mismatch'
        )

    reconciled = (
        stats[
            'mask_eligible_directed_edge_rows'
        ]
        + stats[
            'self_loop_directed_rows_excluded'
        ]
    )

    if reconciled != source_rows:
        raise RuntimeError(
            'Physical-to-directed edge-count reconciliation failed'
        )

    if (
        stats[
            'mask_eligible_physical_segments'
        ] < 100000
    ):
        raise RuntimeError(
            'Unexpectedly few physical segments'
        )

    return heaps, stats, cap


def build_masks(heaps, stats, cap):
    total = stats[
        'mask_eligible_physical_segments'
    ]

    maximum = math.floor(
        total * max(LEVELS) + 0.5
    )

    if maximum > cap:
        raise RuntimeError(
            'Bottom-hash heap too small'
        )

    ranks = []

    for heap in heaps:
        ranked = sorted(
            [
                (
                    -item[0],
                    (
                        -item[1],
                        -item[2],
                        -item[3],
                        -item[4]
                    ),
                    item[5]
                )
                for item in heap
            ],
            key=lambda x: (
                x[0], x[1]
            )
        )

        if len(ranked) < maximum:
            raise RuntimeError(
                'Incomplete physical segment selection'
            )

        ranks.append(ranked)

    masks = []

    for rate in LEVELS:
        reps = (
            [0]
            if rate == 0
            else range(REPLICATES)
        )

        n_remove = math.floor(
            total * rate + 0.5
        )

        for rep in reps:
            selected = ranks[rep][
                :n_remove
            ]

            keys = [
                key_text(k)
                for _, k, _ in selected
            ]

            removed_arcs = sum(
                count
                for _, _, count in selected
            )

            mask_id = (
                f'ROAD_{round(rate*10000):04d}'
                f'BP_R{rep:02d}'
            )

            masks.append({
                'road_mask_id': mask_id,
                'target_physical_segment_loss_fraction':
                    rate,
                'realized_physical_segment_loss_fraction':
                    n_remove / total,
                'replicate': rep,
                'seed': SEED + rep,
                'eligible_physical_segment_count':
                    total,
                'removed_physical_segment_count':
                    n_remove,
                'removed_stored_directed_arc_rows':
                    removed_arcs,
                'removed_physical_segment_keys':
                    keys,
                'removed_key_list_sha256':
                    hashlib.sha256(
                        '\n'.join(keys).encode('utf-8')
                    ).hexdigest(),
                'actual_road_failure_observed':
                    False
            })

            print(
                'MASK:',
                mask_id,
                'PHYSICAL_REMOVED:',
                n_remove,
                'DIRECTED_ROWS_REMOVED:',
                removed_arcs,
                flush=True
            )

    if (
        len(masks) != 7
        or len({
            m['road_mask_id']
            for m in masks
        }) != 7
    ):
        raise RuntimeError(
            'Seven-mask design failed'
        )

    for rep in range(REPLICATES):
        small = next(
            m for m in masks
            if (
                m['replicate'] == rep
                and m[
                    'target_physical_segment_loss_fraction'
                ] == 0.001
            )
        )

        big = next(
            m for m in masks
            if (
                m['replicate'] == rep
                and m[
                    'target_physical_segment_loss_fraction'
                ] == 0.005
            )
        )

        if not set(
            small['removed_physical_segment_keys']
        ).issubset(
            big['removed_physical_segment_keys']
        ):
            raise RuntimeError(
                'Road masks not nested within replicate'
            )

    if (
        masks[0][
            'removed_physical_segment_count'
        ] != 0
    ):
        raise RuntimeError(
            'No-loss road control not empty'
        )

    positive_hashes = [
        m['removed_key_list_sha256']
        for m in masks
        if m[
            'removed_physical_segment_count'
        ] > 0
    ]

    if len(set(positive_hashes)) != 6:
        raise RuntimeError(
            'Nonzero road masks are not distinct'
        )

    print(
        'ROAD_MASKS_NESTED_AND_DISTINCT: PASSED',
        flush=True
    )

    return masks


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18K ==========',
        flush=True
    )

    f, j = gate()

    heaps, stats, cap = scan_physical(f)

    print(
        'MASK_ELIGIBLE_PHYSICAL_SEGMENTS:',
        stats[
            'mask_eligible_physical_segments'
        ],
        flush=True
    )

    print(
        'PHYSICAL_DIRECTION_COUNTS:',
        {
            'both': stats[
                'physical_segments_with_both_recorded_directions'
            ],
            'one_direction': stats[
                'physical_segments_with_one_recorded_direction'
            ],
            'more_than_two_rows': stats[
                'physical_segments_with_more_than_two_edge_rows'
            ],
            'self_loops_excluded': stats[
                'self_loop_physical_keys_excluded'
            ]
        },
        flush=True
    )

    masks = build_masks(
        heaps, stats, cap
    )

    mask_doc = {
        'stage': '0.18K',
        'status':
            'SEATTLE_PHYSICAL_ROAD_CLOSURE_MASKS_PREPARED',
        'source_road_sqlite_sha256':
            f['source_road_db_sha256'],
        'physical_key':
            'osm_way_id:segment_index:min(from_node,to_node):max(from_node,to_node)',
        'physical_segment_universe':
            'all non-self-loop segments stored in the existing motor-highway road graph',
        'closure_policy':
            'remove ALL stored directed arcs with the listed physical key',
        'sampling':
            'exact bottom-k BLAKE2b(64bit) priority over physical keys; nested levels',
        'seed_base': SEED,
        'mask_eligible_physical_segments':
            stats[
                'mask_eligible_physical_segments'
            ],
        'mask_eligible_directed_edge_rows':
            stats[
                'mask_eligible_directed_edge_rows'
            ],
        'masks': masks,
        'observed_road_failures': False
    }

    mask_status = immutable(
        MASK_OUT,
        encoded(mask_doc)
    )

    report = {
        'stage': '0.18K',
        'status':
            'SEATTLE_PHYSICAL_ROAD_MASK_DESIGN_AUDITED',
        'source_18f_audit_sha256': sha(F),
        'source_18g_audit_sha256': sha(G),
        'source_18i_audit_sha256': sha(I),
        'source_18j_audit_sha256': sha(J),
        'source_road_sqlite_sha256': sha(DB),
        'source_18j_site_masks_sha256':
            j['dc_mask_json_sha256'],
        'physical_road_segment_counts':
            dict(stats),
        'physical_road_mask_count':
            len(masks),
        'dc_site_mask_count':
            int(j['dc_site_loss_mask_count']),
        'planned_joint_mask_combinations':
            len(masks)
            * int(j['dc_site_loss_mask_count']),
        'mask_file':
            str(MASK_OUT.relative_to(ROOT)),
        'mask_file_sha256':
            sha(MASK_OUT),
        'mask_source_uses_actual_road_graph_only':
            True,
        'road_disruptions_are_counterfactual':
            True,
        'real_dispatch_origins_observed':
            False,
        'charger_live_availability_observed':
            False,
        'road_routes_under_closure_computed':
            False,
        'charger_detours_computed':
            False,
        'raw_source_data_modified':
            False,
        'previous_results_modified':
            False,
        'manuscript_modified':
            False
    }

    audit_status = immutable(
        AUDIT_OUT,
        encoded(report)
    )

    print(
        '\n========== FINAL 0.18K ==========',
        flush=True
    )

    print(
        'STATUS:',
        report['status']
    )
    print(
        'STORED_DIRECTED_EDGE_ROWS:',
        EDGE_EXPECTED
    )
    print(
        'ELIGIBLE_PHYSICAL_SEGMENTS:',
        stats[
            'mask_eligible_physical_segments'
        ]
    )
    print(
        'PHYSICAL_ROAD_MASKS:',
        len(masks)
    )
    print(
        'DC_SITE_MASKS:',
        j['dc_site_loss_mask_count']
    )
    print(
        'JOINT_COMBINATIONS_PLANNED:',
        report[
            'planned_joint_mask_combinations'
        ]
    )
    print(
        'MASK_JSON_STATUS:',
        mask_status
    )
    print(
        'AUDIT_STATUS:',
        audit_status
    )
    print(
        'MASK_SHA256:',
        sha(MASK_OUT)
    )
    print(
        'AUDIT_SHA256:',
        sha(AUDIT_OUT)
    )
    print('RAW_DATA_MODIFIED: NO')
    print('PREVIOUS_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('ROUTE_SIMULATION_PERFORMED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
