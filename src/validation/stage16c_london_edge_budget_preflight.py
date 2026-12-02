#!/usr/bin/env python3
"""FromNCharge 0.16C-A: London edge-budget source audit.

No network failure simulation, raw source modifications,
previous result modifications, or Prism modifications.
"""
import ast
import csv
import hashlib
import json
import os
import sqlite3

from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(
    os.environ.get(
        'FROMNCHARGE_ROOT',
        '/home/msoylu/alper/FromNCharge'
    )
).resolve()

T = ROOT / 'results/tables'

OUT = T / (
    'stage16c_london_edge_budget_source_preflight_audit.json'
)

SOURCES = {
    'stage15a_audit':
        T / 'stage15a_full_london_joint_audit.json',

    'stage15a_target_arcs':
        T / 'stage15a_full_london_targeted_arcs.csv',

    'stage16b_audit':
        T / 'stage16b_topology_mechanism_audit.json',

    'stage16b_road_diagnostics':
        T / 'stage16b_road_network_diagnostics.csv',

    'stage16b_mechanisms':
        T / 'stage16b_paired_road_mechanisms.csv'
}

OPTIONAL = {
    'stage16a_audit':
        T / 'stage16a_anchor_mask_audit.json',

    'stage15d_audit':
        T / 'stage15d_dispatch_routes_audit.json'
}


def sha(path):
    h = hashlib.sha256()

    with path.open('rb') as f:
        for part in iter(
            lambda: f.read(1048576),
            b''
        ):
            h.update(part)

    return h.hexdigest()


def summarize_csv(path, preview_count=5):
    with path.open(
        newline='',
        encoding='utf-8-sig'
    ) as f:
        reader = csv.DictReader(f)
        columns = list(reader.fieldnames or [])

        if (
            not columns
            or len(set(columns)) != len(columns)
        ):
            raise ValueError(
                'Invalid CSV header: ' + str(path)
            )

        examples = []
        count = 0

        for row in reader:
            count += 1

            if count <= preview_count:
                examples.append({
                    k: str(v)[:160]
                    for k, v in row.items()
                    if k is not None
                })

    return {
        'rows': count,
        'columns': columns,
        'examples': examples
    }


def summarize_json(path):
    a = json.loads(
        path.read_text(encoding='utf-8')
    )

    if not isinstance(a, dict):
        raise ValueError(
            'Expected JSON audit object: '
            + str(path)
        )

    preview = {}

    for key, val in a.items():
        if (
            isinstance(val, (int, float, bool))
            or val is None
        ):
            preview[key] = val

        elif isinstance(val, str):
            preview[key] = val[:200]

        elif isinstance(val, dict):
            preview[key] = {
                'kind': 'dict',
                'keys': list(val)[:40]
            }

        elif isinstance(val, list):
            preview[key] = {
                'kind': 'list',
                'length': len(val),
                'first': (
                    str(val[0])[:250]
                    if val else None
                )
            }

    return {
        'keys': list(a),
        'value_preview': preview
    }


def identify_python():
    result = []
    src = ROOT / 'src'

    if not src.is_dir():
        return result

    for path in sorted(src.rglob('*.py')):
        name = path.name.lower()

        if not any(
            token in name
            for token in (
                'stage16a',
                'stage16b',
                'stage15a',
                'stage15d',
                'stage10c'
            )
        ):
            continue

        try:
            source = path.read_text(
                encoding='utf-8'
            )

            tree = ast.parse(source)

            functions = [
                n.name
                for n in ast.walk(tree)
                if isinstance(
                    n,
                    (
                        ast.FunctionDef,
                        ast.AsyncFunctionDef
                    )
                )
            ]

            result.append({
                'path':
                    str(path.relative_to(ROOT)),
                'sha256': sha(path),
                'functions': functions[:100]
            })

        except (
            OSError,
            UnicodeError,
            SyntaxError
        ) as exc:
            result.append({
                'path':
                    str(path.relative_to(ROOT)),
                'error': repr(exc)[:250]
            })

    return result


def identify_roads():
    base = ROOT / 'data/processed/roads'

    if not base.is_dir():
        return []

    result = []

    for path in sorted(base.rglob('*')):
        if not path.is_file():
            continue

        if path.suffix.lower() not in (
            '.sqlite3', '.db'
        ):
            continue

        if 'london' not in str(
            path.relative_to(base)
        ).lower():
            continue

        report = {
            'path':
                str(path.relative_to(ROOT)),
            'bytes': path.stat().st_size,
            'tables': []
        }

        try:
            connection = sqlite3.connect(
                'file:' + str(path) + '?mode=ro',
                uri=True
            )

            try:
                tables = connection.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type='table' "
                    "AND name NOT LIKE 'sqlite_%' "
                    "ORDER BY name"
                ).fetchall()

                for (table,) in tables[:25]:
                    safe_name = (
                        '"'
                        + table.replace('"', '""')
                        + '"'
                    )

                    columns = [
                        row[1]
                        for row in connection.execute(
                            'PRAGMA table_info('
                            + safe_name + ')'
                        )
                    ]

                    report['tables'].append({
                        'name': table,
                        'columns': columns
                    })

            finally:
                connection.close()

        except sqlite3.DatabaseError as exc:
            report['error'] = str(exc)[:250]

        result.append(report)

    return result


def main():
    T.mkdir(parents=True, exist_ok=True)

    discovered = {}
    missing = []

    for key, path in {
        **SOURCES,
        **OPTIONAL
    }.items():

        if not path.is_file():
            if key in SOURCES:
                missing.append(
                    str(path.relative_to(ROOT))
                )

            discovered[key] = {
                'exists': False
            }
            continue

        result = {
            'exists': True,
            'path':
                str(path.relative_to(ROOT)),
            'bytes': path.stat().st_size,
            'sha256': sha(path)
        }

        if path.suffix == '.json':
            result['schema'] = summarize_json(
                path
            )

        else:
            result['schema'] = summarize_csv(
                path,
                preview_count=(
                    6 if key
                    == 'stage16b_road_diagnostics'
                    else 3
                )
            )

        discovered[key] = result

        print(
            '[LIVE] Source:', key,
            '| SHA256:',
            result['sha256'][:16],
            flush=True
        )

    assert not missing, (
        'Required London source files missing: '
        + str(missing)
    )

    target = discovered[
        'stage15a_target_arcs'
    ]['schema']

    diagnostics = discovered[
        'stage16b_road_diagnostics'
    ]['schema']

    mechanisms = discovered[
        'stage16b_mechanisms'
    ]['schema']

    assert target['rows'] == 101, (
        'Unexpected target arc count: '
        + str(target['rows'])
    )

    assert diagnostics['rows'] >= 6, (
        'Incomplete road-state diagnostics'
    )

    assert mechanisms['rows'] > 0, (
        'No paired mechanism records'
    )

    modules = identify_python()
    databases = identify_roads()

    report = {
        'stage': '0.16C-A',
        'status':
            'LONDON_EDGE_BUDGET_SOURCE_PREFLIGHT_VERIFIED',
        'generated_utc':
            datetime.now(timezone.utc).isoformat(),
        'project_root': str(ROOT),
        'required_sources': discovered,
        'candidate_source_modules': modules,
        'london_road_databases': databases,
        'target_arcs': target['rows'],
        'road_diagnostic_rows':
            diagnostics['rows'],
        'paired_mechanism_rows':
            mechanisms['rows'],
        'source_data_modified': False,
        'previous_results_modified': False,
        'prism_modified': False,
        'equal_arc_budget_rerouting_performed':
            False,
        'real_road_failures_observed': False
    }

    temporary = OUT.with_name(
        OUT.name + '.part'
    )

    try:
        temporary.write_text(
            json.dumps(
                report,
                ensure_ascii=False,
                indent=2
            ) + '\n',
            encoding='utf-8'
        )

        temporary.replace(OUT)

    finally:
        temporary.unlink(missing_ok=True)

    assert json.loads(
        OUT.read_text(encoding='utf-8')
    )['status'] == report['status']

    for item in discovered.values():
        if item.get('exists'):
            assert sha(
                ROOT / item['path']
            ) == item['sha256']

    print()
    print('========== FROMNCHARGE 0.16C-A ==========')

    print(
        'STATUS:',
        report['status']
    )
    print(
        'TARGET_ARC_COLUMNS:',
        target['columns']
    )
    print(
        'TARGET_ARC_EXAMPLES:',
        target['examples']
    )
    print(
        'ROAD_DIAGNOSTIC_COLUMNS:',
        diagnostics['columns']
    )
    print(
        'ROAD_DIAGNOSTIC_ROWS:',
        diagnostics['examples']
    )
    print(
        'PAIRED_MECHANISM_COLUMNS:',
        mechanisms['columns']
    )
    print(
        'PYTHON_SOURCE_MODULES:',
        modules
    )
    print(
        'LONDON_ROAD_DATABASES:',
        databases
    )
    print(
        'AUDIT_SHA256:',
        sha(OUT)
    )
    print(
        'EQUAL_BUDGET_ROUTING_PERFORMED: NO'
    )
    print(
        'PREVIOUS_RESULTS_MODIFIED: NO'
    )
    print('PRISM_MODIFIED: NO')
    print('SEMANTIC_VALIDATION: PASSED')


if __name__ == '__main__':
    main()
