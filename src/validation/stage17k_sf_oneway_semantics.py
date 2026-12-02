#!/usr/bin/env python3
"""FromNCharge 0.17K: stored edge orientation audit.

This is NOT directed route validation.
All original databases are accessed read-only.
"""
import csv
import hashlib
import json
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

UP = T / (
    'stage17j_sf_directed_graph_preflight_audit.json'
)

DB = ROOT / (
    'data/processed/roads/san_francisco/'
    'san_francisco_roads.sqlite3'
)

OUT = T / 'stage17k_sf_reverse_edge_sample.csv'
AUDIT = T / 'stage17k_sf_road_orientation_audit.json'

STRIDE = {
    '<EMPTY>': 1500,
    'yes': 250,
    'no': 65,
    '-1': 1,
    'alternating': 1,
    'reversible': 1
}

EXPECTED = {
    '<EMPTY>': 2298892,
    'yes': 359220,
    'no': 95624,
    '-1': 528,
    'alternating': 146,
    'reversible': 80
}


def sha(path):
    h = hashlib.sha256()

    with path.open('rb') as f:
        for chunk in iter(
            lambda: f.read(1048576), b''
        ):
            h.update(chunk)

    return h.hexdigest()


def save_csv(path, records):
    tmp = path.with_name(
        path.name + '.part'
    )

    with tmp.open(
        'w',
        newline='',
        encoding='utf-8'
    ) as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                'from_node',
                'to_node',
                'oneway_tag',
                'reverse_row_present'
            ]
        )

        writer.writeheader()
        writer.writerows(records)

    tmp.replace(path)


def code_evidence(relative, patterns):
    path = ROOT / relative

    if not path.is_file():
        return {
            'file': relative,
            'found': False
        }

    lines = path.read_text(
        encoding='utf-8',
        errors='replace'
    ).splitlines()

    matches = [
        i for i, line in enumerate(lines)
        if any(
            token in line.lower()
            for token in patterns
        )
    ]

    selected = set()

    for i in matches[:16]:
        selected.update(
            range(
                max(0, i - 2),
                min(len(lines), i + 5)
            )
        )

    return {
        'file': relative,
        'found': True,
        'sha256': sha(path),
        'snippets': [
            f'{i+1}: {lines[i][:180]}'
            for i in sorted(selected)
        ][:85]
    }


def main():
    a = json.loads(
        UP.read_text(encoding='utf-8')
    )

    if not (
        a['stage'] == '0.17J'
        and a['project_root'] == str(ROOT)
        and a['status']
        == 'SF_STATION_DIRECTED_EDGE_INCIDENCE_AUDITED'
    ):
        raise RuntimeError(
            'Stage17J provenance check failed'
        )

    assert a['edge_rows_scanned'] == 2754490

    assert a[
        'selected_edge_schema'
    ]['table'] == 'road_edges'

    snap = ROOT / a['result_csv']

    if sha(snap) != a['result_csv_sha256']:
        raise RuntimeError(
            'Stage17J CSV checksum mismatch'
        )

    db = sqlite3.connect(
        'file:' + str(DB) + '?mode=ro',
        uri=True,
        timeout=30
    )

    try:
        db.execute('PRAGMA query_only=ON')

        indexes = {}

        for index in db.execute(
            'PRAGMA index_list(road_edges)'
        ):
            name = index[1]
            quoted = name.replace('"', '""')

            indexes[name] = [
                row[2]
                for row in db.execute(
                    f'PRAGMA index_info("{quoted}")'
                )
            ]

        has_index = any(
            columns
            and columns[0].lower() == 'from_node'
            for columns in indexes.values()
        )

        print('ROAD_INDEXES:', indexes, flush=True)
        print(
            'REVERSE_LOOKUP_INDEX_AVAILABLE:',
            has_index,
            flush=True
        )

        counts = Counter()
        samples = []
        total = 0

        cursor = db.execute(
            'SELECT from_node, to_node, oneway_tag '
            'FROM road_edges'
        )

        while True:
            chunk = cursor.fetchmany(100000)

            if not chunk:
                break

            for u, v, tag in chunk:
                total += 1

                label = (
                    str(tag).strip().lower()
                    if tag is not None
                    and str(tag).strip()
                    else '<EMPTY>'
                )

                counts[label] += 1

                step = STRIDE.get(
                    label, 250
                )

                if (
                    (counts[label] - 1) % step == 0
                    and u is not None
                    and v is not None
                ):
                    samples.append(
                        (int(u), int(v), label)
                    )

            if total % 1000000 < len(chunk):
                print(
                    '[LIVE] ROAD_ROWS_SCANNED:',
                    total,
                    flush=True
                )

        if total != 2754490:
            raise RuntimeError(
                'Unexpected road edge count'
            )

        for label, expected in EXPECTED.items():
            if counts[label] != expected:
                raise RuntimeError(
                    'Stage17J tag count changed: '
                    + label
                )

        if sum(counts.values()) != total:
            raise RuntimeError(
                'One-way category accounting mismatch'
            )

        records = []
        grouped = defaultdict(Counter)

        for u, v, label in samples:
            if has_index:
                reverse = bool(
                    db.execute(
                        'SELECT 1 FROM road_edges '
                        'WHERE from_node=? '
                        'AND to_node=? LIMIT 1',
                        (v, u)
                    ).fetchone()
                )

                answer = (
                    'YES' if reverse else 'NO'
                )

                grouped[label][
                    'reverse_yes'
                    if reverse
                    else 'reverse_no'
                ] += 1

            else:
                answer = 'SKIPPED_INDEX_MISSING'
                grouped[label]['skipped'] += 1

            grouped[label]['sampled'] += 1

            records.append({
                'from_node': u,
                'to_node': v,
                'oneway_tag': label,
                'reverse_row_present': answer
            })

        save_csv(OUT, records)

        fractions = {}

        for label, values in sorted(
            grouped.items()
        ):
            n = values['sampled']

            fractions[label] = {
                'sampled': n,
                'reverse_yes': values['reverse_yes'],
                'reverse_no': values['reverse_no'],
                'reciprocal_fraction': (
                    round(
                        values['reverse_yes'] / n,
                        5
                    )
                    if has_index and n
                    else None
                )
            }

        sources = [
            code_evidence(
                'src/cities/stage10c_graphs.py',
                (
                    'oneway', 'road_edges',
                    'insert into', 'from_node',
                    'to_node', 'segment_index'
                )
            ),
            code_evidence(
                'src/cities/stage10e_london_incident_pilot.py',
                (
                    'directed', 'csr_matrix',
                    'coo_matrix', 'from_node',
                    'to_node', 'dijkstra',
                    'road_edges'
                )
            )
        ]

        report = {
            'stage': '0.17K',
            'status':
                'SF_STORED_EDGE_ORIENTATION_DIAGNOSED_NOT_ROUTE_VALIDATED',
            'created_utc':
                datetime.now(timezone.utc).isoformat(),
            'project_root': str(ROOT),
            'stage17j_audit_sha256':
                sha(UP),
            'road_db_bytes':
                DB.stat().st_size,
            'road_rows': total,
            'raw_oneway_tag_counts':
                dict(counts),
            'reverse_lookup_has_index':
                has_index,
            'road_indexes': indexes,
            'sampled_reciprocal_rows':
                fractions,
            'sample_csv':
                str(OUT.relative_to(ROOT)),
            'sample_sha256':
                sha(OUT),
            'graph_construction_code_evidence':
                sources,
            'directed_routability_validated':
                False,
            'historical_vehicle_departures_validated':
                False,
            'raw_sources_modified':
                False,
            'previous_outputs_modified':
                False,
            'prism_modified':
                False,
            'interpretation_limit':
                'Missing reverse rows in raw SQLite '
                'do not necessarily mean that reverse arcs '
                'are absent from the in-memory routing graph. '
                'Graph construction code must be audited.'
        }

        tmp = AUDIT.with_name(
            AUDIT.name + '.part'
        )

        tmp.write_text(
            json.dumps(
                report,
                ensure_ascii=False,
                indent=2
            ) + '\n',
            encoding='utf-8'
        )

        tmp.replace(AUDIT)

        print()
        print('========== FROMNCHARGE 0.17K ==========')
        print('STATUS:', report['status'])
        print('ROAD_ROWS:', total)
        print(
            'ONEWAY_COUNTS:',
            dict(counts)
        )
        print(
            'SAMPLED_RECIPROCAL_ROWS:',
            json.dumps(
                fractions,
                ensure_ascii=False
            )
        )

        for item in sources:
            print()
            print(
                'CONSTRUCTION_CODE:',
                item['file']
            )
            print(
                'SOURCE_SHA256:',
                item.get('sha256')
            )

            for line in item.get(
                'snippets', []
            ):
                print(' ', line)

        print(
            'RESULT_CSV_SHA256:',
            report['sample_sha256']
        )
        print(
            'AUDIT_JSON:',
            AUDIT.relative_to(ROOT)
        )
        print(
            'AUDIT_SHA256:',
            sha(AUDIT)
        )
        print('DIRECTED_ROUTABILITY_VERIFIED: NO')
        print('HISTORICAL_DEPARTURES_VERIFIED: NO')
        print('PRISM_MODIFIED: NO')

    finally:
        db.close()


if __name__ == '__main__':
    main()
