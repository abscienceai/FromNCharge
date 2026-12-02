#!/usr/bin/env python3
"""FromNCharge Stage 0.18P — measured charging provenance gate.

Read-only discovery of EPFL/KIT measurement evidence.
No charging simulation or raw-data modification.
"""

import csv
import hashlib
import io
import json
import os
import re
from collections import Counter
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

O = T / 'stage18o_seattle_joint_mechanism_milestone_audit.json'
N = T / 'stage18n_seattle_joint_energy_independent_audit.json'
M = T / 'stage18m_seattle_joint_topology_audit.json'

INVENTORY = T / 'stage18p_measured_charging_source_inventory.csv'
AUDIT = T / 'stage18p_measured_charging_readiness_audit.json'

MAX_HASH_BYTES = 64 * 1024 * 1024
JSON_PARSE_BYTES = 5 * 1024 * 1024

ALLOWED_SUFFIXES = {
    '.csv', '.tsv', '.xlsx', '.xls', '.json',
    '.jsonl', '.parquet', '.sqlite3', '.db',
    '.h5', '.hdf5', '.zip', '.gz', '.feather',
    '.txt', '.pkl'
}

IGNORED_DIRS = {
    '.venv', '.git', '__pycache__',
    '.ipynb_checkpoints', 'node_modules',
    'plots', 'figures', 'images', 'log',
    'logs', 'manuscript', 'checkpoints',
    'tmp', 'cache', 'caches'
}


def sha(p):
    h = hashlib.sha256()

    with p.open('rb') as f:
        for part in iter(
            lambda: f.read(1 << 20),
            b''
        ):
            h.update(part)

    return h.hexdigest()


def need_audit(p, expected):
    if not p.is_file():
        raise RuntimeError(
            'Missing audit: ' + str(p)
        )

    d = json.loads(
        p.read_text(encoding='utf-8')
    )

    if d.get('status') != expected:
        raise RuntimeError(
            'Audit status mismatch: ' + str(p)
        )

    return d


def immutable(p, data):
    if p.exists():
        if p.read_bytes() != data:
            raise RuntimeError(
                'Refusing to overwrite different output: '
                + str(p)
            )

        return 'IDENTICAL_REUSED'

    tmp = p.with_name(p.name + '.tmp')
    tmp.write_bytes(data)
    tmp.replace(p)

    return 'CREATED'


def data_csv(rows):
    out = io.StringIO(newline='')

    writer = csv.DictWriter(
        out,
        fieldnames=list(rows[0]),
        lineterminator='\n'
    )

    writer.writeheader()
    writer.writerows(rows)

    return out.getvalue().encode('utf-8')


def data_json(d):
    return (
        json.dumps(
            d,
            ensure_ascii=False,
            sort_keys=True,
            indent=2
        ) + '\n'
    ).encode('utf-8')


def relevant(rel):
    s = rel.as_posix().lower()
    name = rel.name.lower()

    if rel.suffix.lower() not in ALLOWED_SUFFIXES:
        return False

    if s.startswith('results/'):
        return (
            bool(
                re.search(
                    r'stage[_\-.]?0?9[a-z\d_\-.]*',
                    name
                )
            )
            or any(
                x in name
                for x in (
                    'epfl',
                    'kit_',
                    'kit-',
                    'crosswalk',
                    'charging_session',
                    'charge_session',
                    'ccs1',
                    'ccs2',
                    'charge_profile',
                    'charging_profile',
                    'measurement_data'
                )
            )
        )

    return any(
        x in s
        for x in (
            'epfl',
            'kit',
            'ccs',
            'measurement',
            'charging',
            'charge',
            'session',
            'battery'
        )
    )


def classify(rel):
    s = rel.as_posix().lower()
    n = rel.name.lower()

    if any(
        x in s
        for x in (
            'crosswalk',
            'verified_links',
            'session_linkage'
        )
    ):
        return 'SESSION_LINKAGE_CANDIDATE'

    if n.endswith(('.xlsx', '.xls')) and (
        'measurement' in s
        or 'epfl' in s
    ):
        return 'EPFL_MEASUREMENT_WORKBOOK_CANDIDATE'

    if 'kit' in s and any(
        x in s
        for x in (
            '_hf',
            '-hf',
            '/hf',
            'high_freq',
            'highfreq'
        )
    ):
        return 'KIT_HIGH_FREQUENCY_MEASUREMENTS_CANDIDATE'

    if 'kit' in s and any(
        x in s
        for x in (
            '_lf',
            '-lf',
            '/lf',
            'low_freq',
            'lowfreq'
        )
    ):
        return 'KIT_LOW_FREQUENCY_MEASUREMENTS_CANDIDATE'

    if (
        n.endswith('.json')
        and re.search(
            r'stage[_\-.]?0?9',
            n
        )
    ):
        return 'STAGE_09_AUDIT_CANDIDATE'

    if any(
        x in s
        for x in (
            'afdc',
            'bna_',
            'charging_road_snap',
            'station_snapshot'
        )
    ):
        return 'CHARGER_INFRASTRUCTURE_NOT_POWER_TRACE'

    if any(
        x in s
        for x in (
            'epfl',
            'ccs',
            'charging_session',
            'charge_session',
            'session_profile',
            'charging_profile',
            'power_profile'
        )
    ):
        return 'MEASURED_CHARGING_DERIVED_CANDIDATE'

    if re.search(
        r'stage[_\-.]?0?9',
        n
    ):
        return 'STAGE_09_OTHER_ARTIFACT'

    return 'OTHER_RELEVANT_FILE'


def list_candidates():
    seen = set()
    items = []

    sources = (
        ROOT / 'data/raw',
        ROOT / 'data/processed',
        ROOT / 'results'
    )

    for start in sources:
        if not start.exists():
            continue

        for directory, subdirs, filenames in os.walk(
            start,
            followlinks=False
        ):
            subdirs[:] = sorted(
                x for x in subdirs
                if x.lower() not in IGNORED_DIRS
            )

            for name in sorted(filenames):
                p = Path(directory) / name

                if p.is_symlink() or not p.is_file():
                    continue

                rel = p.relative_to(ROOT)

                if (
                    rel in seen
                    or not relevant(rel)
                ):
                    continue

                seen.add(rel)
                items.append((p, rel))

    return sorted(
        items,
        key=lambda pair: pair[1].as_posix()
    )


def metadata_row(p, rel):
    stat = p.stat()

    data = {
        'relative_path':
            rel.as_posix(),
        'role_candidate_not_verified':
            classify(rel),
        'file_size_bytes':
            stat.st_size,
        'sha256_if_le_64mib': '',
        'sha256_status':
            'SIZE_GATE_NOT_HASHED',
        'csv_header_preview': '',
        'json_status_if_audit': '',
        'json_key_preview': '',
        'inspection_error': ''
    }

    if stat.st_size <= MAX_HASH_BYTES:
        try:
            data['sha256_if_le_64mib'] = sha(p)
            data['sha256_status'] = 'FULL_FILE_SHA256'
        except OSError as e:
            data['sha256_status'] = 'HASH_FAILED'
            data['inspection_error'] = str(e)[:180]

    if p.suffix.lower() in (
        '.csv',
        '.tsv'
    ):
        try:
            delimiter = (
                '\t'
                if p.suffix.lower() == '.tsv'
                else ','
            )

            with p.open(
                'r',
                encoding='utf-8-sig',
                errors='replace',
                newline=''
            ) as f:
                header = next(
                    csv.reader(
                        f,
                        delimiter=delimiter
                    ),
                    []
                )

            data['csv_header_preview'] = (
                '|'.join(header[:32])[:500]
            )

        except (OSError, csv.Error) as e:
            data['inspection_error'] += (
                ' CSV_HEADER: ' + str(e)[:100]
            )

    if (
        p.suffix.lower() == '.json'
        and stat.st_size <= JSON_PARSE_BYTES
    ):
        try:
            obj = json.loads(
                p.read_text(encoding='utf-8')
            )

            if isinstance(obj, dict):
                data['json_status_if_audit'] = str(
                    obj.get('status', '')
                )[:120]

                data['json_key_preview'] = (
                    '|'.join(sorted(obj)[:35])[:500]
                )

        except (OSError, ValueError) as e:
            data['inspection_error'] += (
                ' JSON: ' + str(e)[:100]
            )

    return data


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18P ==========',
        flush=True
    )

    o = need_audit(
        O,
        'SEATTLE_PAIRED_DC_SOURCE_SHIFT_AND_TURKISH_RESULTS_DRAFT_AUDITED'
    )

    n = need_audit(
        N,
        'SEATTLE_119_JOINT_CELL_ARRIVAL_RESERVE_EFFECTS_INDEPENDENTLY_AUDITED'
    )

    m = need_audit(
        M,
        'SEATTLE_119_JOINT_ROAD_DC_TOPOLOGY_OPPORTUNITY_AUDITED'
    )

    draft = ROOT / o['turkish_latex_draft']

    if (
        o['upstream_audit_sha256']['n'] != sha(N)
        or o['upstream_audit_sha256']['m'] != sha(M)
        or n['upstream_18m_audit_sha256'] != sha(M)
        or not draft.is_file()
        or sha(draft) != o['turkish_latex_draft_sha256']
    ):
        raise RuntimeError(
            '0.18M/N/O lineage or Turkish draft mismatch'
        )

    print(
        'SEATTLE_JOINT_ENERGY_AND_TURKISH_DRAFT_SHA256: VERIFIED',
        flush=True
    )

    candidates = list_candidates()

    rows = [
        metadata_row(p, rel)
        for p, rel in candidates
    ]

    counts = Counter(
        r['role_candidate_not_verified']
        for r in rows
    )

    print(
        'CHARGING_RELATED_ARTIFACTS_DISCOVERED:',
        len(rows),
        flush=True
    )

    print(
        'ARTIFACT_CLASSES:',
        dict(counts),
        flush=True
    )

    ranked_roles = [
        'STAGE_09_AUDIT_CANDIDATE',
        'SESSION_LINKAGE_CANDIDATE',
        'EPFL_MEASUREMENT_WORKBOOK_CANDIDATE',
        'KIT_LOW_FREQUENCY_MEASUREMENTS_CANDIDATE',
        'KIT_HIGH_FREQUENCY_MEASUREMENTS_CANDIDATE',
        'MEASURED_CHARGING_DERIVED_CANDIDATE'
    ]

    selected = sorted(
        rows,
        key=lambda r: (
            ranked_roles.index(
                r['role_candidate_not_verified']
            )
            if r['role_candidate_not_verified']
            in ranked_roles
            else 99,
            r['relative_path']
        )
    )

    print(
        '\n========== CHARGING EVIDENCE CANDIDATES ==========',
        flush=True
    )

    for row in selected[:80]:
        print(
            'EVIDENCE_FILE:',
            row['role_candidate_not_verified'],
            row['relative_path'],
            'BYTES:',
            row['file_size_bytes'],
            flush=True
        )

        if row['json_status_if_audit']:
            print(
                '  AUDIT_STATUS_CANDIDATE:',
                row['json_status_if_audit'],
                flush=True
            )

        if (
            row['csv_header_preview']
            and row['role_candidate_not_verified']
            != 'CHARGER_INFRASTRUCTURE_NOT_POWER_TRACE'
        ):
            print(
                '  HEADER:',
                row['csv_header_preview'][:240],
                flush=True
            )

    if len(selected) > 80:
        print(
            'ADDITIONAL_CANDIDATE_ROWS_IN_INVENTORY:',
            len(selected) - 80,
            flush=True
        )

    if not rows:
        print(
            'NO_MATCHING_LOCAL_MEASUREMENT_ARTIFACTS_DISCOVERED',
            flush=True
        )

        rows = [{
            'relative_path': '',
            'role_candidate_not_verified': 'NO_MATCH',
            'file_size_bytes': 0,
            'sha256_if_le_64mib': '',
            'sha256_status': 'NO_MATCH',
            'csv_header_preview': '',
            'json_status_if_audit': '',
            'json_key_preview': '',
            'inspection_error': ''
        }]

    inventory_status = immutable(
        INVENTORY,
        data_csv(rows)
    )

    report = {
        'stage': '0.18P',
        'status':
            'CHARGING_MEASUREMENT_ARTIFACT_PROVENANCE_GATE_AUDITED',
        'source_18m_audit_sha256': sha(M),
        'source_18n_audit_sha256': sha(N),
        'source_18o_audit_sha256': sha(O),
        'source_turkish_draft_sha256':
            o['turkish_latex_draft_sha256'],
        'artifact_count': len(candidates),
        'candidate_role_counts': dict(counts),
        'manifest_csv':
            str(INVENTORY.relative_to(ROOT)),
        'manifest_sha256':
            sha(INVENTORY),
        'inspection_contract': {
            'xlsx_cell_values_read': False,
            'kit_high_frequency_file_contents_read': False,
            'large_files_hashed': False,
            'first_csv_header_only_read': True,
            'measurement_charging_profile_calibrated': False,
            'epfl_session_crosswalk_reconciled_in_this_stage': False,
            'source_files_modified': False,
            'previous_outputs_modified': False,
            'turkish_manuscript_modified': False,
            'github_uploaded': False
        }
    }

    audit_status = immutable(
        AUDIT,
        data_json(report)
    )

    print(
        '\n========== FINAL 0.18P ==========',
        flush=True
    )
    print('STATUS:', report['status'])
    print('ARTIFACT_COUNT:', report['artifact_count'])
    print('INVENTORY_CSV_STATUS:', inventory_status)
    print('AUDIT_STATUS:', audit_status)
    print('INVENTORY_SHA256:', sha(INVENTORY))
    print('AUDIT_SHA256:', sha(AUDIT))
    print('MEASURED_CHARGING_MODEL_CALIBRATED: NO')
    print('HF_FULL_READ_PERFORMED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('GITHUB_UPLOAD_PERFORMED: NO')
    print('========== REPORT END =========', flush=True)


if __name__ == '__main__':
    main()
