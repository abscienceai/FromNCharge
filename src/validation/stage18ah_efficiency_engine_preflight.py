#!/usr/bin/env python3
"""FromNCharge 0.18AH: read-only Stage18R efficiency engine preflight."""
import ast
import hashlib
import json
import os
import re
from pathlib import Path

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'

AB = T / 'stage18ab_four_city_comparability_audit.json'
AF = T / 'stage18af_existing_sensitivity_evidence_audit.json'
AG = T / 'stage18ag_seattle_soc_dwell_robustness_audit.json'

ENGINE = R / 'src/simulation/stage18r_seattle_measured_window_completion.py'
OUTPUT = T / 'stage18ah_efficiency_engine_preflight.json'
EXCERPTS = T / 'stage18ah_efficiency_code_excerpts.txt'

EXPECTED_ENGINE_SHA = (
    'fdd4ef1b8a661f5b0cf900f11a81d836e80fa5d7707198c1e9f41d6dae9b0021'
)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1048576), b''):
            h.update(block)
    return h.hexdigest()


def immutable(path, payload):
    if path.exists():
        require(
            path.read_bytes() == payload,
            'Refusing nonidentical overwrite: ' + str(path)
        )
        return 'IDENTICAL_REUSED'

    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(payload)
    os.replace(tmp, path)
    return 'CREATED'


def main():
    print('========== FROMNCHARGE STAGE 0.18AH ==========', flush=True)

    ab = json.loads(AB.read_text(encoding='utf-8'))
    af = json.loads(AF.read_text(encoding='utf-8'))
    ag = json.loads(AG.read_text(encoding='utf-8'))

    require(
        ab['status'] ==
        'FOUR_CITY_SOURCE_VERIFIED_NONPOOLABLE_OUTCOME_MATRIX_AUDITED',
        'Stage18AB status mismatch'
    )

    require(
        af['status'] ==
        'FOUR_CITY_EXISTING_ENERGY_SOC_AND_TOPOLOGY_SENSITIVITY_COVERAGE_AUDITED',
        'Stage18AF status mismatch'
    )

    require(
        ag['status'] ==
        'SEATTLE_2856_SPLIT_QUANTILE_CELLS_AND_3808_MATCHED_SOC_DWELL_CONTRASTS_AUDITED',
        'Stage18AG status mismatch'
    )

    require(
        af['stage18ab_sha256'] == sha(AB)
        and ag['stage18ab_sha256'] == sha(AB)
        and ag['stage18af_sha256'] == sha(AF),
        'Source audit lineage mismatch'
    )

    require(
        ENGINE.is_file()
        and sha(ENGINE) == EXPECTED_ENGINE_SHA,
        'Original Stage18R engine SHA256 mismatch'
    )

    candidates = ag['simulation_engine_candidates']
    require(
        any(
            x['path'] == str(ENGINE.relative_to(R))
            and x['sha256'] == sha(ENGINE)
            for x in candidates
        ),
        'Stage18AG engine candidate mismatch'
    )

    ra = ab['verified_audits']['sea_r']
    rpath = (R / ra['path']).resolve()

    require(
        rpath.is_relative_to(R.resolve())
        and rpath.is_file()
        and sha(rpath) == ra['sha256'],
        'Stage18R audit SHA256 mismatch'
    )

    rd = json.loads(rpath.read_text(encoding='utf-8'))

    source = ENGINE.read_text(encoding='utf-8')
    lines = source.splitlines()
    tree = ast.parse(source, filename=str(ENGINE))

    functions = [
        {
            'name': node.name,
            'start': node.lineno,
            'end': node.end_lineno
        }
        for node in tree.body
        if isinstance(
            node, (ast.FunctionDef, ast.AsyncFunctionDef)
        )
    ]

    literals = [
        {
            'line': node.lineno,
            'value': node.value
        }
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, (int, float))
        and not isinstance(node.value, bool)
        and abs(float(node.value) - 0.9) < 1e-12
    ]

    # Collect exact implementation-context excerpts.
    primary = re.compile(
        r'efficien|0\.90?\b|battery_from|ac_to_battery|'
        r'eta_|eta\b',
        re.IGNORECASE
    )

    secondary = re.compile(
        r'needed_battery|measured.*energy|'
        r'completion|p10|p50|p90|session_median',
        re.IGNORECASE
    )

    primary_hits = [
        i for i, line in enumerate(lines)
        if primary.search(line)
    ]

    secondary_hits = [
        i for i, line in enumerate(lines)
        if secondary.search(line)
    ]

    # Focus on all direct efficiency occurrences and
    # a representative set of completion calculation lines.
    selected = set(primary_hits)

    for i in secondary_hits[:35]:
        selected.add(i)

    included = set()

    for i in selected:
        for j in range(
            max(0, i - 3),
            min(len(lines), i + 5)
        ):
            included.add(j)

    excerpt_lines = [
        f'{i + 1:05d}: {lines[i]}'
        for i in sorted(included)
    ]

    excerpt_text = (
        '\n'.join(excerpt_lines) + '\n'
    ).encode('utf-8')

    excerpt_status = immutable(
        EXCERPTS,
        excerpt_text
    )

    relevant_audit = {}

    for key, value in sorted(rd.items()):
        if re.search(
            r'efficien|energy|session|window|battery|'
            r'summary|source|status|scenario|median',
            key,
            re.IGNORECASE
        ):
            relevant_audit[key] = value

    report = {
        'stage': '0.18AH',
        'status':
            'SEATTLE_STAGE18R_EFFICIENCY_ENGINE_AND_UPSTREAM_SOURCE_INVENTORIED',
        'engine_path': str(ENGINE.relative_to(R)),
        'engine_sha256': sha(ENGINE),
        'engine_lines': len(lines),
        '18r_audit_path': str(rpath.relative_to(R)),
        '18r_audit_sha256': sha(rpath),
        '18r_audit_status': rd.get('status'),
        '18ab_audit_sha256': sha(AB),
        '18af_audit_sha256': sha(AF),
        '18ag_audit_sha256': sha(AG),
        'numeric_point9_literals': literals,
        'efficiency_keyword_line_numbers': [
            i + 1 for i in primary_hits
        ],
        'calculation_keyword_line_numbers': [
            i + 1 for i in secondary_hits
        ],
        'top_level_functions': functions,
        'selected_upstream_audit_fields': relevant_audit,
        'source_excerpt_path': str(EXCERPTS.relative_to(R)),
        'source_excerpt_sha256': sha(EXCERPTS),
        'proposed_efficiency_values': [0.80, 0.90, 0.95],
        'simulation_performed': False,
        'engine_modified': False,
        'existing_results_modified': False,
        'manuscript_modified': False
    }

    audit_status = immutable(
        OUTPUT,
        (
            json.dumps(
                report,
                indent=2,
                sort_keys=True,
                ensure_ascii=False
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        'ENGINE_SHA256_VERIFIED:',
        sha(ENGINE),
        flush=True
    )

    print(
        'UPSTREAM_18R_AUDIT_SHA256_VERIFIED:',
        sha(rpath),
        flush=True
    )

    print(
        'ENGINE_LINES:',
        len(lines),
        'FUNCTIONS:',
        len(functions),
        flush=True
    )

    print(
        'NUMERIC_0_90_LITERAL_LINES:',
        [x['line'] for x in literals],
        flush=True
    )

    print(
        'EFFICIENCY_RELATED_LINES:',
        [i + 1 for i in primary_hits],
        flush=True
    )

    print(
        'FUNCTIONS:',
        [(x['name'], x['start'], x['end'])
         for x in functions],
        flush=True
    )

    print(
        'STAGE18R_RELEVANT_AUDIT_FIELDS:',
        flush=True
    )

    for key, value in relevant_audit.items():
        val = repr(value)
        print(
            '18R_FIELD:',
            key,
            val[:280],
            flush=True
        )

    print(
        '========== EFFICIENCY CODE EXCERPTS ==========',
        flush=True
    )

    # Emit enough source context to develop the
    # next targeted experiment without guessing.
    for line in excerpt_lines[:170]:
        print(line, flush=True)

    print(
        '========== FINAL 0.18AH ==========',
        flush=True
    )
    print('STATUS:', report['status'])
    print(
        'EXCERPTS:',
        excerpt_status,
        'SHA256:',
        sha(EXCERPTS)
    )
    print(
        'AUDIT_STATUS:',
        audit_status,
        'SHA256:',
        sha(OUTPUT)
    )
    print('EFFICIENCY_080_095_SIMULATED: NO')
    print('SOURCE_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========', flush=True)


if __name__ == '__main__':
    main()
