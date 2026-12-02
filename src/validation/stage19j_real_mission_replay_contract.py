#!/usr/bin/env python3
"""FromNCharge 0.19J:
Locate immutable event-level mission replay contract.

Read-only scientific source and result inspection.
No mission-outcome calculation or source modification.
"""
import csv
import hashlib
import json
import os
import re
from pathlib import Path

R = Path('/home/msoylu/alper/FromNCharge').resolve()
T = R / 'results/tables'

OUT = T / 'stage19j_real_mission_replay_contract.json'

I = T / 'stage19i_energy_threshold_screen_audit.json'
A = T / 'stage18r_seattle_measured_window_completion_audit.json'

ENGINE = R / (
    'src/simulation/'
    'stage18r_seattle_measured_window_completion.py'
)

EXPECTED_I = (
    'e8c1885aaeade5d5ac6dafddd9854d9c6208857342f33a35485f17f3ed60b7eb'
)

EXPECTED_A = (
    '056c65e21b49ef1919660aeef375db2418f95ed4d9b406ecba6ce26c182b088c'
)

EXPECTED_ENGINE = (
    'fdd4ef1b8a661f5b0cf900f11a81d836e80fa5d7707198c1e9f41d6dae9b0021'
)


def need(ok, why):
    if not ok:
        raise RuntimeError(why)


def sha(p):
    h = hashlib.sha256()

    with p.open('rb') as f:
        for chunk in iter(
            lambda: f.read(1048576), b''
        ):
            h.update(chunk)

    return h.hexdigest()


def checked(name, want):
    p = (R / name).resolve()

    need(
        p.is_relative_to(R)
        and p.is_file()
        and not p.is_symlink(),
        'MISSING_OR_UNSAFE: ' + str(name)
    )

    need(
        sha(p) == want,
        'HASH_MISMATCH: ' + str(name)
    )

    return p


def inspect_csv(p, limit=1500000):
    with p.open(
        encoding='utf-8-sig',
        newline=''
    ) as f:
        rd = csv.DictReader(f)
        header = rd.fieldnames or []

        need(
            len(header) > 0
            and len(header) == len(set(header)),
            'INVALID_HEADER: ' + str(p)
        )

        n = 0
        examples = []
        total_complete = True

        for row in rd:
            need(
                None not in row
                and None not in row.values(),
                'BAD_CSV_ROW: ' + str(p)
            )

            n += 1

            if n <= 2:
                examples.append({
                    k: str(v)[:100]
                    for k, v in row.items()
                })

            if n >= limit:
                total_complete = False
                break

    return {
        'sha256': sha(p),
        'size_bytes': p.stat().st_size,
        'row_count_scanned': n,
        'row_count_complete': total_complete,
        'columns': header,
        'first_two_rows': examples
    }


def excerpts(p):
    lines = p.read_text(
        encoding='utf-8'
    ).splitlines()

    needle = re.compile(
        r'needed_battery|charge_required|nocharge|'
        r'reserve_safe|return_leg|e_req|energy_need|'
        r'energy_required|directed_return|dwell|nearest|'
        r'charge_energy|session_median|'
        r'for (.*) in .*event|summary_rows|return_rows',
        re.I
    )

    indices = [
        i for i, line in enumerate(lines)
        if needle.search(line)
    ]

    chosen = set()

    for i in indices:
        for j in range(
            max(0, i - 2),
            min(len(lines), i + 5)
        ):
            chosen.add(j)

    return {
        'source_line_count': len(lines),
        'matching_lines': len(indices),
        'excerpts': [
            {
                'line': j + 1,
                'code': lines[j]
            }
            for j in sorted(chosen)[:190]
        ]
    }


def create_once(p, data):
    if p.exists():
        need(
            p.read_bytes() == data,
            'DIFFERENT_EXISTING_OUTPUT: ' + str(p)
        )
        return 'IDENTICAL_REUSED'

    tmp = p.with_name(p.name + '.tmp')

    need(
        not tmp.exists(),
        'TEMP_EXISTS'
    )

    try:
        tmp.write_bytes(data)
        os.replace(tmp, p)
    finally:
        if tmp.exists():
            tmp.unlink()

    return 'CREATED'


def main():
    print(
        '========== FROMNCHARGE STAGE 0.19J ==========',
        flush=True
    )

    checked(I, EXPECTED_I)
    checked(A, EXPECTED_A)
    checked(ENGINE, EXPECTED_ENGINE)

    audit = json.loads(
        A.read_text(encoding='utf-8')
    )

    i = json.loads(
        I.read_text(encoding='utf-8')
    )

    need(
        i['status'] ==
        'ENERGY_ONLY_NOMINAL_MEASURED_THRESHOLD_SCREEN_COMPLETE',
        '19I_STATUS_CHANGED'
    )

    need(
        audit['status'] ==
        'SEATTLE_EPFL_SESSION_WEIGHTED_15MIN_STOP_AND_DIRECTED_RETURN_AUDITED',
        '18R_STATUS_CHANGED'
    )

    named = {
        'EVENT_RETURN': (
            'directed_return_csv',
            'directed_return_sha256'
        ),
        'SCENARIO_SUMMARY': (
            'summary_csv',
            'summary_sha256'
        ),
        'MEASURED_SESSIONS': (
            'epfl_session_csv',
            'epfl_session_sha256'
        )
    }

    reports = {}

    for label, (filename, checksum) in named.items():
        need(
            filename in audit
            and checksum in audit,
            '18R_METADATA_FIELD_MISSING: ' + label
        )

        p = checked(
            audit[filename],
            audit[checksum]
        )

        reports[label] = inspect_csv(p)

        print(
            'DATASET:', label,
            'PATH:', audit[filename],
            flush=True
        )

        print(
            'SCHEMA:', label,
            json.dumps(
                reports[label]['columns'],
                ensure_ascii=False
            ),
            flush=True
        )

        print(
            'ROWS:', label,
            reports[label]['row_count_scanned'],
            'COMPLETE:',
            reports[label]['row_count_complete'],
            flush=True
        )

        for sample in reports[label]['first_two_rows']:
            print(
                'ROW_EXAMPLE:', label,
                json.dumps(
                    sample,
                    ensure_ascii=False
                ),
                flush=True
            )

    need(
        reports['SCENARIO_SUMMARY']['row_count_complete']
        and
        reports['SCENARIO_SUMMARY']['row_count_scanned']
        == 8568,
        '18R_SCENARIO_ROWS_CHANGED'
    )

    need(
        reports['MEASURED_SESSIONS']['row_count_complete']
        and
        reports['MEASURED_SESSIONS']['row_count_scanned']
        == 447,
        '18R_SESSIONS_CHANGED'
    )

    code = excerpts(ENGINE)

    print(
        'ENGINE_RELEVANT_SOURCE_LINES:',
        code['matching_lines'],
        flush=True
    )

    for rec in code['excerpts']:
        print(
            'ENGINE_L%04d:' % rec['line'],
            rec['code'],
            flush=True
        )

    candidates = []

    for p in sorted(T.glob('stage18*.csv')):
        if any(
            s in p.name.lower()
            for s in (
                'return',
                'energy',
                'charge',
                'event',
                'mission',
                'route'
            )
        ):
            candidates.append({
                'path': str(p.relative_to(R)),
                'size_bytes': p.stat().st_size
            })

    print(
        'ADDITIONAL_EVENT_RELATED_CSVS:',
        json.dumps(
            candidates[:45],
            ensure_ascii=False
        ),
        flush=True
    )

    report = {
        'stage': '0.19J',
        'status':
            'REAL_MISSION_REPLAY_SOURCE_CONTRACT_INVENTORIED',
        'source19i_sha256': sha(I),
        'source18r_audit_sha256': sha(A),
        'source18r_engine_sha256': sha(ENGINE),
        'source_datasets': reports,
        'original_engine_excerpts': code,
        'candidate_files': candidates,
        'exact_per_event_energy_thresholds_validated': False,
        'mission_level_false_safe_rate_calculated': False,
        'previous_data_modified': False,
        'manuscript_modified': False
    }

    status = create_once(
        OUT,
        (
            json.dumps(
                report,
                ensure_ascii=False,
                indent=2,
                sort_keys=True
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '========== FINAL STAGE 0.19J ==========',
        flush=True
    )

    print('STATUS:', report['status'])

    print(
        'AUDIT:', status,
        'SHA256:', sha(OUT)
    )

    print(
        'MISSION_LEVEL_FALSE_SAFE_ANALYSIS_COMPLETED: NO'
    )

    print('RAW_DATA_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========', flush=True)


if __name__ == '__main__':
    main()
