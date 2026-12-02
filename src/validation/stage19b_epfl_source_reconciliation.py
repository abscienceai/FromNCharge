#!/usr/bin/env python3
"""Stage 0.19B: source-verified London/Seattle EPFL cohort audit.

Identical ID strings are exploratory only until an official
session crosswalk establishes a shared identifier namespace.
No simulations or source modifications.
"""
import csv
import hashlib
import json
import os
from collections import Counter
from pathlib import Path

R = Path('/home/msoylu/alper/FromNCharge').resolve()
T = R / 'results/tables'
OUT = T / 'stage19b_epfl_cohort_reconciliation_audit.json'
REPORT = R / 'results/reports/stage19b_epfl_cohort_findings.md'

A19 = T / 'stage19a_epfl_cohort_source_preflight.json'
A14 = T / 'stage14c_energy_capacity_coupling_audit.json'
Q18 = T / 'stage18q_epfl_measured_15min_coverage_audit.json'
R18 = T / 'stage18r_epfl_session_median_15min_energy.csv'

def need(ok, message):
    if not ok:
        raise RuntimeError(message)

def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1048576), b''):
            h.update(chunk)
    return h.hexdigest()

def safe(relative):
    p = (R / relative).resolve()
    need(
        p.is_relative_to(R) and p.is_file(),
        'SOURCE_MISSING_OR_UNSAFE: ' + str(relative)
    )
    return p

def checked(relative, digest):
    p = safe(relative)
    need(sha(p) == digest, 'SHA256_MISMATCH: ' + str(relative))
    return p

def read_json(p):
    return json.loads(p.read_text(encoding='utf-8'))

def read_csv(p, max_rows=1000000):
    need(p.stat().st_size < 250000000, 'CSV_TOO_LARGE_FOR_PREFLIGHT')
    with p.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        columns = reader.fieldnames or []
        need(
            columns and len(columns) == len(set(columns)),
            'INVALID_CSV_HEADER: ' + str(p)
        )
        records = []
        for row in reader:
            need(
                None not in row and None not in row.values(),
                'MALFORMED_CSV: ' + str(p)
            )
            records.append(row)
            need(len(records) <= max_rows, 'ROW_SAFETY_LIMIT')
    return columns, records

def once(path, content):
    if path.exists():
        need(
            path.read_bytes() == content,
            'REFUSE_OUTPUT_OVERWRITE: ' + str(path)
        )
        return 'IDENTICAL_REUSED'
    tmp = path.with_name(path.name + '.tmp')
    need(not tmp.exists(), 'TEMP_FILE_EXISTS')
    try:
        tmp.write_bytes(content)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
    return 'CREATED'

def hashes(obj):
    if isinstance(obj, dict):
        for value in obj.values():
            yield from hashes(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from hashes(value)
    elif isinstance(obj, str):
        if len(obj) == 64 and all(
            c in '0123456789abcdef' for c in obj.lower()
        ):
            yield obj.lower()

def find_london_windows(a14):
    """Find Stage 13B's self-audited windows, no guessed filename."""
    candidates = []

    paths = sorted(T.glob('*13b*.json'))
    if not paths:
        paths = sorted(T.glob('*.json'))

    for p in paths:
        try:
            d = read_json(p)
        except (ValueError, UnicodeError):
            continue

        if not isinstance(d, dict):
            continue

        if not (
            isinstance(d.get('windows_csv'), str)
            and isinstance(d.get('windows_csv_sha256'), str)
        ):
            continue

        w = checked(d['windows_csv'], d['windows_csv_sha256'])
        candidates.append((p, d, w))

    need(candidates, 'STAGE13B_WINDOWS_AUDIT_NOT_FOUND')

    references = set(hashes(a14))
    linked = [
        item for item in candidates
        if item[1]['windows_csv_sha256'].lower() in references
    ]

    if len(linked) == 1:
        return linked[0], '14C_HASH_REFERENCED'

    need(
        len(candidates) == 1,
        'AMBIGUOUS_13B_WINDOWS_AUDITS: ' +
        ','.join(p.name for p, _, _ in candidates)
    )
    return candidates[0], '13B_SELF_AUDITED_14C_LINK_NOT_PROVEN'

def distinct(records, field):
    return {
        row[field].strip()
        for row in records
        if row.get(field) and row[field].strip()
    }

def main():
    print('========== FROMNCHARGE STAGE 0.19B ==========', flush=True)

    a19, a14, q = (
        read_json(A19), read_json(A14), read_json(Q18)
    )

    need(
        a19['status'] ==
        'EPFL_TWO_COHORT_SOURCE_AND_DECISION_PROTOCOL_PREFLIGHT_COMPLETE',
        '19A_STATUS_CHANGED'
    )
    need(
        a14['status'] ==
        'OPTIONAL_PRE_EVENT_ENERGY_CAPACITY_COUPLING_COMPLETED',
        '14C_STATUS_CHANGED'
    )
    need(
        q['status'] ==
        'EPFL_VERIFIED_SESSION_15MIN_MEASURED_AC_WINDOW_COVERAGE_AUDITED',
        '18Q_STATUS_CHANGED'
    )

    need(
        a19['source14c_audit_sha256'] == sha(A14),
        '19A_TO_14C_LINEAGE_CHANGED'
    )
    need(
        a19['protocol_sha256'] ==
        sha(safe(a19['protocol_path'])),
        '19A_PREREGISTERED_PROTOCOL_CHANGED'
    )

    (bp, b, bw), linkage = find_london_windows(a14)

    q_session = checked(q['session_csv'], q['session_sha256'])
    q_window = checked(q['window_csv'], q['window_sha256'])

    london_cols, london = read_csv(bw)
    coverage_cols, coverage = read_csv(q_session)
    window_cols, windows = read_csv(q_window)
    median_cols, medians = read_csv(R18)

    need('session_key' in london_cols, 'LONDON_SESSION_KEY_MISSING')
    need(
        'observed_session_id' in coverage_cols
        and 'observed_session_id' in window_cols,
        'SEATTLE_SESSION_ID_SCHEMA_CHANGED'
    )
    need(
        len(coverage) == q['verified_crosswalk_sessions'] == 1878,
        'SEATTLE_CROSSWALK_COUNT_CHANGED'
    )
    need(
        len(windows) == q['complete_15min_windows'] == 751,
        'SEATTLE_WINDOW_COUNT_CHANGED'
    )
    need(len(medians) == 447, 'SEATTLE_447_MEDIANS_CHANGED')

    source_field = next(
        (
            field for field in (
                'source', 'measurement_source',
                'source_group', 'input_source'
            )
            if field in london_cols
        ),
        None
    )

    population = (
        Counter(r[source_field] for r in london)
        if source_field else {}
    )

    london_epfl = (
        [r for r in london
         if r[source_field] == 'EPFL_DC_AC_INPUT']
        if source_field else []
    )

    london_epfl_ids = distinct(london_epfl, 'session_key')
    seattle_observed = distinct(coverage, 'observed_session_id')
    seattle_official = (
        distinct(coverage, 'official_session_id')
        if 'official_session_id' in coverage_cols
        else set()
    )
    seattle_windows = distinct(windows, 'observed_session_id')

    need(
        seattle_windows <= seattle_observed,
        'SEATTLE_WINDOW_ID_NOT_IN_VERIFIED_COVERAGE'
    )

    text_overlap = {
        'london_vs_seattle_observed':
            len(london_epfl_ids & seattle_observed),
        'london_vs_seattle_official':
            len(london_epfl_ids & seattle_official)
    }

    print('LONDON_13B_AUDIT:', bp.relative_to(R), flush=True)
    print('LONDON_13B_LINKAGE:', linkage, flush=True)
    print('LONDON_13B_WINDOW_ROWS:', len(london), flush=True)
    print('LONDON_13B_COLUMNS:', json.dumps(london_cols), flush=True)
    print('LONDON_13B_SOURCE_GROUPS:', dict(population), flush=True)
    print('LONDON_13B_EPFL_SESSION_IDS:', len(london_epfl_ids), flush=True)

    print('SEATTLE_18Q_COVERAGE_ROWS:', len(coverage), flush=True)
    print('SEATTLE_18Q_COMPLETE_WINDOW_ROWS:', len(windows), flush=True)
    print('SEATTLE_18R_SESSION_MEDIAN_ROWS:', len(medians), flush=True)

    print('SEATTLE_COVERAGE_COLUMNS:', json.dumps(coverage_cols), flush=True)
    print('SEATTLE_WINDOW_COLUMNS:', json.dumps(window_cols), flush=True)
    print('SEATTLE_MEDIAN_COLUMNS:', json.dumps(median_cols), flush=True)

    print(
        'UNVALIDATED_ID_STRING_OVERLAP:',
        json.dumps(text_overlap, sort_keys=True),
        flush=True
    )

    print(
        'SESSION_IDENTITY_CROSSWALK_PROVEN: NO',
        flush=True
    )

    for name, p in (
        ('LONDON_13B_WINDOWS', bw),
        ('SEATTLE_18Q_COVERAGE', q_session),
        ('SEATTLE_18Q_WINDOWS', q_window),
        ('SEATTLE_18R_MEDIANS', R18)
    ):
        print(
            'SOURCE_SHA256:', name, sha(p),
            flush=True
        )

    london_engine = safe(
        'src/simulation/stage14c_energy_capacity.py'
    )
    seattle_engine = safe(
        'src/simulation/stage18r_seattle_measured_window_completion.py'
    )

    excerpts = {}

    for label, path, start, stop in (
        ('LONDON_SELECTION', london_engine, 260, 337),
        ('SEATTLE_SELECTION', seattle_engine, 165, 260)
    ):
        lines = path.read_text(encoding='utf-8').splitlines()
        excerpts[label] = [
            {'line': i + 1, 'code': lines[i]}
            for i in range(start - 1, min(stop, len(lines)))
        ]
        print('========== ENGINE:', label, '==========', flush=True)
        for item in excerpts[label]:
            print(
                f"{item['line']:04d}: {item['code']}",
                flush=True
            )

    report = {
        'stage': '0.19B',
        'status':
            'LONDON_SEATTLE_EPFL_WINDOW_AND_ID_NAMESPACE_PREFLIGHT_AUDITED',
        'stage19a_sha256': sha(A19),
        'london_13b_audit_path': str(bp.relative_to(R)),
        'london_13b_audit_sha256': sha(bp),
        'london_13b_windows_path': str(bw.relative_to(R)),
        'london_13b_windows_sha256': sha(bw),
        'london_13b_to_14c_linkage': linkage,
        'london_window_rows': len(london),
        'london_columns': london_cols,
        'london_source_population_counts': dict(population),
        'london_epfl_unique_source_keys': len(london_epfl_ids),
        'seattle_18q_audit_sha256': sha(Q18),
        'seattle_coverage_path': str(q_session.relative_to(R)),
        'seattle_coverage_sha256': sha(q_session),
        'seattle_windows_path': str(q_window.relative_to(R)),
        'seattle_windows_sha256': sha(q_window),
        'seattle_median_path': str(R18.relative_to(R)),
        'seattle_median_sha256': sha(R18),
        'seattle_coverage_rows': len(coverage),
        'seattle_window_rows': len(windows),
        'seattle_session_median_rows': len(medians),
        'seattle_coverage_columns': coverage_cols,
        'seattle_window_columns': window_cols,
        'seattle_session_median_columns': median_cols,
        'unvalidated_string_overlap': text_overlap,
        'shared_session_identity_proven': False,
        'source_engine_excerpts': excerpts,
        'raw_data_modified': False,
        'old_results_modified': False,
        'new_simulations': False,
        'manuscript_modified': False
    }

    audit_status = once(
        OUT,
        (
            json.dumps(
                report, indent=2, sort_keys=True,
                ensure_ascii=False
            ) + '\n'
        ).encode('utf-8')
    )

    markdown = (
        '# FromNCharge Stage 0.19B — EPFL cohort preflight\n\n'
        f'- London Stage 13B source rows: {len(london)}\n'
        f'- London EPFL unique source keys: {len(london_epfl_ids)}\n'
        f'- Seattle verified crosswalk rows: {len(coverage)}\n'
        f'- Seattle complete 15-minute windows: {len(windows)}\n'
        f'- Seattle eligible unique session medians: {len(medians)}\n'
        f'- London Stage 13B to 14C audit linkage: {linkage}\n\n'
        '## Interpretation\n\n'
        'String equality is not proof of session identity. '
        'The verified EPFL crosswalk and the original '
        'selection rules must establish a common namespace '
        'before any paired cross-city energy comparison.\n\n'
        'No new mission simulation or measured-energy '
        're-estimation was performed in Stage 0.19B.\n'
    )

    note_status = once(REPORT, markdown.encode('utf-8'))

    print('========== FINAL STAGE 0.19B ==========', flush=True)
    print('STATUS:', report['status'])
    print('AUDIT:', audit_status, 'SHA256:', sha(OUT))
    print('REPORT:', note_status, 'SHA256:', sha(REPORT))
    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('NEW_SIMULATIONS: NO')
    print('========== REPORT END =========', flush=True)

if __name__ == '__main__':
    main()
