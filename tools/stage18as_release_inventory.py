#!/usr/bin/env python3
"""FromNCharge Stage 0.18AS — offline reproducibility inventory."""
import csv
import hashlib
import io
import json
import os
import platform
import re
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge').resolve()
T = ROOT / 'results/tables'
OUT = ROOT / 'results/release'
AR = T / 'stage18ar_four_city_evidence_release_gate.json'

EXPECTED_STATUS = (
    'FOUR_CITY_SCIENTIFIC_EVIDENCE_LOCKED_WITH_'
    'NONPOOLABLE_AND_HEURISTIC_LIMITATIONS'
)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1048576), b''):
            h.update(block)
    return h.hexdigest()


def require(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def project_file(relative):
    p = (ROOT / relative).resolve()
    require(
        p.is_relative_to(ROOT),
        'OUTSIDE_PROJECT_ROOT: ' + str(relative)
    )
    require(
        p.is_file(),
        'MISSING_FILE: ' + str(relative)
    )
    return p


def command(args):
    try:
        result = subprocess.run(
            args,
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
            timeout=30
        )
        return {
            'returncode': result.returncode,
            'stdout': result.stdout.strip(),
            'stderr': result.stderr.strip()[:1000]
        }
    except (OSError, subprocess.TimeoutExpired):
        return {
            'returncode': None,
            'stdout': '',
            'stderr': 'UNAVAILABLE'
        }


def csv_bytes(records, columns):
    buf = io.StringIO(newline='')
    writer = csv.DictWriter(
        buf,
        fieldnames=columns,
        lineterminator='\n'
    )
    writer.writeheader()
    writer.writerows(records)
    return buf.getvalue().encode('utf-8')


def zipinfo(name):
    info = zipfile.ZipInfo(str(name))
    info.date_time = (2026, 11, 10, 0, 0, 0)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    return info


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18AS ==========',
        flush=True
    )

    require(
        AR.is_file(),
        'MISSING_STAGE18AR_AUDIT'
    )

    audit = json.loads(
        AR.read_text(encoding='utf-8')
    )

    require(
        audit.get('status') == EXPECTED_STATUS,
        'STAGE18AR_STATUS_CHANGED'
    )

    manifest = project_file(
        audit['manifest_path']
    )

    require(
        sha(manifest) == audit['manifest_sha256'],
        'MANIFEST_SHA256_MISMATCH'
    )

    with manifest.open(
        newline='',
        encoding='utf-8-sig'
    ) as f:
        reader = csv.DictReader(f)
        require(
            set(reader.fieldnames or []) == {
                'role',
                'path',
                'sha256',
                'size_bytes'
            },
            'MANIFEST_SCHEMA_CHANGED'
        )
        entries = list(reader)

    require(
        len(entries) == 42
        and len(entries) == audit['manifest_entries'],
        'MANIFEST_FILE_COUNT_CHANGED'
    )

    figure_count = 0

    for row in entries:
        source = project_file(row['path'])

        require(
            sha(source) == row['sha256'],
            'FILE_SHA256_MISMATCH: ' + row['path']
        )

        require(
            source.stat().st_size
            == int(row['size_bytes']),
            'FILE_SIZE_MISMATCH: ' + row['path']
        )

        if row['role'].startswith('FIGURE_'):
            figure_count += 1

    require(
        figure_count == 15,
        'EXPECTED_15_FIGURE_FILES'
    )

    print(
        '18AR_SOURCE_FILES_SHA256_VERIFIED:',
        len(entries),
        flush=True
    )

    print(
        '18AD_ORIGINAL_FIGURE_FILES_VERIFIED:',
        figure_count,
        flush=True
    )

    git_head = command([
        'git', 'rev-parse', 'HEAD'
    ])

    git_status = command([
        'git', 'status', '--porcelain'
    ])

    pip_result = command([
        sys.executable, '-m', 'pip', 'freeze'
    ])

    python_files = sorted(
        p for p in (ROOT / 'src').rglob('*.py')
        if p.is_file() and not p.is_symlink()
    )

    require(
        python_files,
        'NO_PYTHON_SOURCE_FILES'
    )

    seeds = []
    sources = []
    secret_flags = []

    seed_pattern = re.compile(
        r'(?i)(?:\brandom_state\b|\bseed\b)'
        r'\s*(?:=|:)\s*([0-9]+)'
    )

    secret_pattern = re.compile(
        r'(?i)(?:password\s*=|api_key\s*=|'
        r'client_secret\s*=|access_token\s*=)'
    )

    for path in python_files:
        relative = str(
            path.relative_to(ROOT)
        )

        require(
            path.stat().st_size <= 2000000,
            'UNEXPECTED_LARGE_SCRIPT: ' + relative
        )

        content = path.read_text(
            encoding='utf-8',
            errors='replace'
        )

        sources.append({
            'path': relative,
            'sha256': sha(path),
            'bytes': path.stat().st_size
        })

        for line_no, line in enumerate(
            content.splitlines(), 1
        ):
            m = seed_pattern.search(line)

            if m:
                seeds.append({
                    'path': relative,
                    'line': line_no,
                    'literal': m.group(1),
                    'status':
                        'STATIC_SOURCE_TEXT_NOT_EXECUTION_PROOF'
                })

            if secret_pattern.search(line):
                secret_flags.append({
                    'path': relative,
                    'line': line_no
                })

    print(
        'PYTHON_SOURCE_FILES:',
        len(sources),
        flush=True
    )

    print(
        'STATIC_RANDOM_SEED_REFERENCES:',
        len(seeds),
        flush=True
    )

    print(
        'POSSIBLE_SECRET_ASSIGNMENTS:',
        len(secret_flags),
        flush=True
    )

    env = {
        'stage': '0.18AS',
        'status':
            'OFFLINE_CODE_AND_EVIDENCE_INVENTORY_RC_NOT_PUBLISHED',
        'python_version': sys.version,
        'python_executable': sys.executable,
        'platform': platform.platform(),
        'git_commit': (
            git_head['stdout']
            if git_head['returncode'] == 0
            else None
        ),
        'git_status_clean': (
            git_status['stdout'] == ''
            if git_status['returncode'] == 0
            else None
        ),
        'git_status_summary':
            git_status['stdout'][:3000],
        'pip_freeze_success':
            pip_result['returncode'] == 0,
        'stage18ar_audit_sha256': sha(AR),
        'stage18ar_manifest_sha256': sha(manifest),
        'manifest_entries_verified': len(entries),
        'original_figure_files_verified': figure_count,
        'python_source_files': len(sources),
        'static_seed_references': len(seeds),
        'possible_secret_assignments':
            secret_flags[:200],
        'raw_data_redistributed': False,
        'source_code_published': False,
        'field_validation_observed': False,
        'license_clearance_complete': False,
        'full_independent_reproduction_performed': False
    }

    source_csv = csv_bytes(
        sources,
        ['path', 'sha256', 'bytes']
    )

    seeds_csv = csv_bytes(
        seeds,
        ['path', 'line', 'literal', 'status']
    )

    env['source_code_inventory_sha256'] = (
        hashlib.sha256(source_csv).hexdigest()
    )

    readme = """# FromNCharge — offline release candidate

This is a private inventory, NOT a published
GitHub or Zenodo release.

Verified evidence:
- 42 Stage 0.18AR manifest entries
- 15 figure files
- local Python source code and SHA256 inventory
- Python environment snapshot
- literal random-seed references

Not included:
- external raw data
- incident-level CSV files
- full road graph datasets
- third-party charging measurement datasets
- actual emergency-EV field validation

Required before publication:
- inspect all scripts for secrets and personal data
- review data licenses and ODbL requirements
- freeze a versioned Git commit
- provide source-specific download instructions
- verify all independent rerun commands
- review and approve original figures
- complete authorship and funding disclosures
- publish a DOI only after release approval
"""

    OUT.mkdir(
        parents=True,
        exist_ok=True
    )

    timestamp = datetime.now(
        timezone.utc
    ).strftime('%Y%m%dT%H%M%SZ')

    zip_path = OUT / (
        'stage18as_offline_code_inventory_RC_'
        + timestamp + '.zip'
    )

    json_path = OUT / (
        'stage18as_inventory_'
        + timestamp + '.json'
    )

    require(
        not zip_path.exists()
        and not json_path.exists(),
        'OUTPUT_PATH_ALREADY_EXISTS'
    )

    with zipfile.ZipFile(
        zip_path, 'w'
    ) as archive:

        archive.writestr(
            zipinfo('README_RELEASE_CANDIDATE.md'),
            readme.encode('utf-8')
        )

        archive.writestr(
            zipinfo('stage18ar_evidence_manifest.csv'),
            manifest.read_bytes()
        )

        archive.writestr(
            zipinfo('environment.json'),
            (
                json.dumps(
                    env,
                    indent=2,
                    sort_keys=True,
                    ensure_ascii=False
                ) + '\n'
            ).encode('utf-8')
        )

        archive.writestr(
            zipinfo('requirements_snapshot.txt'),
            pip_result['stdout'].encode('utf-8')
        )

        archive.writestr(
            zipinfo('source_python_hashes.csv'),
            source_csv
        )

        archive.writestr(
            zipinfo('static_seed_inventory.csv'),
            seeds_csv
        )

        for path in python_files:
            archive.writestr(
                zipinfo(str(path.relative_to(ROOT))),
                path.read_bytes()
            )

    with zipfile.ZipFile(
        zip_path, 'r'
    ) as archive:
        require(
            archive.testzip() is None,
            'ZIP_INTEGRITY_FAILED'
        )

    env['offline_rc_zip_path'] = str(
        zip_path.relative_to(ROOT)
    )

    env['offline_rc_zip_sha256'] = sha(
        zip_path
    )

    json_path.write_text(
        json.dumps(
            env,
            indent=2,
            ensure_ascii=False,
            sort_keys=True
        ) + '\n',
        encoding='utf-8'
    )

    print(
        '========== FINAL 0.18AS ==========',
        flush=True
    )

    print(
        'STATUS:',
        env['status'],
        flush=True
    )

    print(
        'GIT_COMMIT:',
        env['git_commit'],
        flush=True
    )

    print(
        'GIT_CLEAN:',
        env['git_status_clean'],
        flush=True
    )

    print(
        'PIP_FREEZE_SUCCESS:',
        env['pip_freeze_success'],
        flush=True
    )

    print(
        'OFFLINE_RELEASE_CANDIDATE:',
        env['offline_rc_zip_path'],
        flush=True
    )

    print(
        'OFFLINE_ZIP_SHA256:',
        env['offline_rc_zip_sha256'],
        flush=True
    )

    print(
        'INVENTORY_JSON:',
        str(json_path.relative_to(ROOT)),
        flush=True
    )

    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('GITHUB_PUBLISHED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
