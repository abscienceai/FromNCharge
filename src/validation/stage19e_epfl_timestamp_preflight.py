#!/usr/bin/env python3
"""FromNCharge Stage 0.19E — EPFL timestamp alignment preflight.

Inspects original input schemas and time-processing code.
Does not assert same-window identity or rerun simulations.
"""
import csv
import hashlib
import json
import os
from collections import Counter
from pathlib import Path

R = Path('/home/msoylu/alper/FromNCharge').resolve()
T = R / 'results/tables'

D = T / 'stage19d_epfl_session_join_audit.json'
B = T / 'stage19b_epfl_cohort_reconciliation_audit.json'
O = T / 'stage19e_epfl_timestamp_preflight_audit.json'

EXPECTED_19D = (
    '89fb4c15269f089b9c80a07fa4a0c563e859463f9ce3efece108c02a9b606275'
)

LONDON_ENGINE = R / (
    'src/simulation/stage13b_measured_charge_windows.py'
)

LONDON_ENGINE_SHA = (
    '20882ead36d23edff52d93df617b3551d746f2ed9bdfce040abadf647c8958a7'
)

PROCESSED = R / (
    'data/processed/energy/epfl_observed_ccs_power.csv'
)

WINDOWS = T / (
    'stage18q_epfl_nonoverlap_15min_ac_input_windows.csv'
)


def need(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def safe(p):
    p = p.resolve()
    need(
        p.is_relative_to(R)
        and p.is_file()
        and not p.is_symlink(),
        'MISSING_OR_UNSAFE_FILE: ' + str(p)
    )
    return p


def verified(p, digest):
    p = safe(p)
    need(sha(p) == digest, 'SHA256_MISMATCH: ' + str(p))
    return p


def schema_preview(path, limit=3):
    with path.open(
        newline='', encoding='utf-8-sig'
    ) as f:
        rd = csv.DictReader(f)
        cols = rd.fieldnames or []

        need(
            cols and len(cols) == len(set(cols)),
            'INVALID_CSV_SCHEMA'
        )

        examples = []
        for i, row in enumerate(rd):
            if i >= limit:
                break

            need(
                None not in row
                and None not in row.values(),
                'INVALID_CSV_ROW'
            )

            examples.append({
                k: str(v)[:90]
                for k, v in row.items()
            })

    return {
        'columns': cols,
        'first_rows': examples,
        'sha256': sha(path),
        'size_bytes': path.stat().st_size
    }


def relevant_source_lines(path, terms, max_lines=110):
    lines = path.read_text(
        encoding='utf-8'
    ).splitlines()

    hits = [
        i for i, line in enumerate(lines)
        if any(t in line.casefold() for t in terms)
    ]

    chosen = set()

    for i in hits:
        for j in range(
            max(0, i - 3),
            min(len(lines), i + 5)
        ):
            chosen.add(j)

    chosen = sorted(chosen)[:max_lines]

    return {
        'sha256': sha(path),
        'matching_lines': len(hits),
        'excerpts': [
            {
                'line': j + 1,
                'code': lines[j]
            }
            for j in chosen
        ]
    }


def discover_seattle_generators():
    hits = []

    for parent in (R / 'src', R / 'tools'):
        if not parent.is_dir():
            continue

        for p in sorted(parent.rglob('*.py')):
            if p.is_symlink() or p.stat().st_size > 2000000:
                continue

            if 'stage19' in p.name.lower():
                continue

            text = p.read_text(
                encoding='utf-8',
                errors='replace'
            )

            if not (
                'start_excel_serial' in text
                and (
                    'max_observation_gap_min' in text
                    or 'complete_15min_windows' in text
                )
            ):
                continue

            hits.append({
                'path': str(p.relative_to(R)),
                'details': relevant_source_lines(
                    p,
                    (
                        'excel',
                        'serial',
                        'window',
                        'gap_min',
                        'timestamp',
                        'trapezoid',
                        'power'
                    ),
                    max_lines=130
                )
            })

    return hits


def once(path, content):
    if path.exists():
        need(
            path.read_bytes() == content,
            'REFUSE_NONIDENTICAL_OUTPUT'
        )
        return 'IDENTICAL_REUSED'

    tmp = path.with_name(path.name + '.tmp')
    need(not tmp.exists(), 'TEMP_EXISTS')

    try:
        tmp.write_bytes(content)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()

    return 'CREATED'


def main():
    print(
        '========== FROMNCHARGE STAGE 0.19E ==========',
        flush=True
    )

    verified(D, EXPECTED_19D)

    d = json.loads(D.read_text(encoding='utf-8'))
    b = json.loads(B.read_text(encoding='utf-8'))

    need(
        d['status'] ==
        'EPFL_COMPOSITE_SESSION_KEYS_CROSSWALK_AND_UNALIGNED_METHODS_RECONCILED',
        '19D_STATUS_INVALID'
    )

    need(
        d['source19b_sha256'] == sha(B),
        '19B_19D_LINEAGE'
    )

    need(
        d['common_composite_session_keys'] == 447,
        '447_COMMON_SESSIONS_CHANGED'
    )

    verified(LONDON_ENGINE, LONDON_ENGINE_SHA)
    verified(WINDOWS, d['seattle18q_windows_sha256'])

    processed = schema_preview(safe(PROCESSED))
    window_schema = schema_preview(safe(WINDOWS))

    london_code = relevant_source_lines(
        LONDON_ENGINE,
        (
            'timestamp',
            'serial',
            'minute',
            'bin',
            'session',
            'watts',
            'first',
            'consecutive'
        ),
        max_lines=130
    )

    seattle_generators = discover_seattle_generators()

    pairpath = verified(
        R / d['paired_csv_path'],
        d['paired_csv_sha256']
    )

    with pairpath.open(
        newline='', encoding='utf-8-sig'
    ) as f:
        pair_reader = csv.DictReader(f)
        pairs = list(pair_reader)

    need(len(pairs) == 447, 'PAIRED_COUNT_CHANGED')

    reference = pairs[0]

    reference_key = (
        reference['connector'].strip().casefold(),
        reference['observed_session_id'].strip()
    )

    sample_windows = []
    rows_read = 0

    with WINDOWS.open(
        newline='', encoding='utf-8-sig'
    ) as f:
        reader = csv.DictReader(f)

        for row in reader:
            rows_read += 1

            k = (
                row['connector'].strip().casefold(),
                row['observed_session_id'].strip()
            )

            if k == reference_key:
                sample_windows.append({
                    'window_number': row['window_number'],
                    'start_excel_serial':
                        row['start_excel_serial'],
                    'end_excel_serial':
                        row['end_excel_serial'],
                    'duration_min':
                        row['duration_min'],
                    'max_observation_gap_min':
                        row['max_observation_gap_min'],
                    'measured_ac_input_kwh_trapezoidal':
                        row['measured_ac_input_kwh_trapezoidal']
                })

    need(rows_read == 751, '18Q_WINDOW_COUNT_CHANGED')

    print(
        'COMMON_SOURCE_SESSIONS:',
        len(pairs),
        flush=True
    )

    print(
        'LONDON_PROCESSED_COLUMNS:',
        json.dumps(processed['columns']),
        flush=True
    )

    print(
        'LONDON_PROCESSED_SAMPLE:',
        json.dumps(
            processed['first_rows'],
            ensure_ascii=False
        ),
        flush=True
    )

    print(
        'SEATTLE_WINDOW_COLUMNS:',
        json.dumps(window_schema['columns']),
        flush=True
    )

    print(
        'REFERENCE_COMMON_SESSION:',
        json.dumps({
            'connector': reference_key[0],
            'observed_session_id': reference_key[1]
        }),
        flush=True
    )

    print(
        'REFERENCE_SEATTLE_WINDOWS:',
        json.dumps(sample_windows),
        flush=True
    )

    print(
        'SEATTLE_GENERATOR_CANDIDATES:',
        len(seattle_generators),
        flush=True
    )

    for generator in seattle_generators:
        print(
            'SEATTLE_GENERATOR:',
            generator['path'],
            'SHA256:',
            generator['details']['sha256'],
            flush=True
        )

        for line in generator['details']['excerpts']:
            print(
                'SEATTLE_CODE:',
                line['line'],
                line['code'],
                flush=True
            )

    print(
        'LONDON_TIMESTAMP_SOURCE_EXCERPTS:',
        len(london_code['excerpts']),
        flush=True
    )

    for line in london_code['excerpts']:
        print(
            'LONDON_CODE:',
            line['line'],
            line['code'],
            flush=True
        )

    result = {
        'stage': '0.19E',
        'status':
            'EPFL_447_COMMON_SESSIONS_TIMESTAMP_SOURCE_READINESS_AUDITED',
        'source19d_audit_sha256': sha(D),
        'source19b_audit_sha256': sha(B),
        'source19d_paired_csv_sha256': sha(pairpath),
        'common_source_sessions': len(pairs),
        'london_processed': processed,
        'seattle_windows': window_schema,
        'london_original_generator':
            str(LONDON_ENGINE.relative_to(R)),
        'london_generator_excerpts': london_code,
        'seattle_generator_candidates': seattle_generators,
        'reference_session': {
            'connector': reference_key[0],
            'observed_session_id': reference_key[1]
        },
        'reference_seattle_windows': sample_windows,
        'same_timestamp_window_alignment_completed': False,
        'energy_recalculation_completed': False,
        'new_mission_simulations': False,
        'source_data_modified': False,
        'previous_results_modified': False,
        'manuscript_modified': False
    }

    status = once(
        O,
        (
            json.dumps(
                result,
                sort_keys=True,
                indent=2,
                ensure_ascii=False
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '========== FINAL STAGE 0.19E ==========',
        flush=True
    )
    print('STATUS:', result['status'])
    print(
        'AUDIT:', status,
        'SHA256:', sha(O),
        flush=True
    )
    print('SAME_WINDOW_COMPARISON_COMPLETED: NO')
    print('NEW_SIMULATIONS: NO')
    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========')


if __name__ == '__main__':
    main()
