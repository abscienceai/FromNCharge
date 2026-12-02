#!/usr/bin/env python3
"""FromNCharge 0.18U: read-only manuscript locator and four-city readiness.

Does not change current manuscripts, simulations, upstream evidence, or raw data.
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
OUT = T / 'stage18u_four_city_evidence_inventory.csv'
AUDIT = T / 'stage18u_four_city_and_manuscript_readiness_audit.json'
S = T / 'stage18s_seattle_measured_completion_independent_audit.json'
PREV = T / 'stage18t_seattle_manuscript_version_gate_audit.json'

SMALL_HASH = 8 * 1024 * 1024
MAX_SAMPLE = 10

CITY_ALIASES = {
    'san_francisco': (
        'san_francisco', 'san-francisco',
        'sanfrancisco', 'sf_', '_sf_', '/sf/'
    ),
    'seattle': ('seattle',),
    'berlin': ('berlin',),
    'london': ('london',),
}

EXCLUDE_DIRS = {
    '.git', '.venv', '__pycache__',
    'node_modules', '.ipynb_checkpoints',
    'cache', 'caches'
}

EVIDENCE_SUFFIXES = {
    '.csv', '.tsv', '.json', '.jsonl',
    '.parquet', '.sqlite3', '.db',
    '.xlsx', '.xls', '.geojson',
    '.gpkg', '.zip', '.gz'
}


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1048576), b''):
            h.update(block)
    return h.hexdigest()


def load_audit(path, expected):
    if not path.is_file():
        raise RuntimeError(
            'Required prior audit missing: ' + str(path)
        )

    obj = json.loads(
        path.read_text(encoding='utf-8')
    )

    if obj.get('status') != expected:
        raise RuntimeError(
            'Previous status mismatch: ' + str(path)
        )

    return obj


def commit_once(path, payload):
    if path.exists():
        if path.read_bytes() != payload:
            raise RuntimeError(
                'Existing output differs, no overwrite: '
                + str(path)
            )
        return 'IDENTICAL_REUSED'

    temp = path.with_name(path.name + '.tmp')
    temp.write_bytes(payload)
    os.replace(temp, path)
    return 'CREATED'


def city_of(relative):
    s = '/' + relative.as_posix().lower()

    return [
        city
        for city, names in CITY_ALIASES.items()
        if any(token in s for token in names)
    ]


def group_of(relative):
    s = relative.as_posix()

    for prefix, group in (
        ('data/raw/', 'RAW'),
        ('data/processed/', 'PROCESSED'),
        ('results/tables/', 'AUDIT_OR_TABLE'),
        ('results/manuscript/', 'MANUSCRIPT_FRAGMENT'),
        ('src/', 'SOURCE_CODE'),
    ):
        if s.startswith(prefix):
            return group

    return 'OTHER'


def inventory():
    tex = []
    evidence = []
    errors = []
    seen_files = 0

    for folder, dirs, names in os.walk(
        ROOT,
        followlinks=False
    ):
        dirs[:] = sorted(
            d for d in dirs
            if d not in EXCLUDE_DIRS
        )

        for name in sorted(names):
            path = Path(folder) / name

            if (
                path.is_symlink()
                or not path.is_file()
            ):
                continue

            rel = path.relative_to(ROOT)
            seen_files += 1
            suffix = path.suffix.lower()

            # Include results/manuscript and other
            # project locations previously excluded.

            if suffix == '.tex':
                try:
                    raw = path.read_bytes()
                    content = raw.decode('utf-8')

                    master = (
                        bool(
                            re.search(
                                r'\\documentclass'
                                r'(?:\[[^\]]*\])?'
                                r'\s*\{',
                                content
                            )
                        )
                        and r'\begin{document}' in content
                        and r'\end{document}' in content
                    )

                    tex.append({
                        'path': rel.as_posix(),
                        'sha256':
                            hashlib.sha256(raw).hexdigest(),
                        'bytes': len(raw),
                        'is_complete_standalone_master':
                            master,
                        'contains_18t_section':
                            'sec:fromncharge_seattle_18t'
                            in content,
                    })

                except (
                    OSError,
                    UnicodeDecodeError
                ) as exc:
                    errors.append({
                        'path': rel.as_posix(),
                        'error': str(exc)[:150]
                    })

                continue

            if suffix not in EVIDENCE_SUFFIXES:
                continue

            cities = city_of(rel)

            if not cities:
                continue

            try:
                size = path.stat().st_size

                filehash = (
                    digest(path)
                    if size <= SMALL_HASH
                    else ''
                )

            except OSError as exc:
                errors.append({
                    'path': rel.as_posix(),
                    'error': str(exc)[:150]
                })
                continue

            for city in cities:
                evidence.append({
                    'city': city,
                    'source_group': group_of(rel),
                    'relative_path': rel.as_posix(),
                    'size_bytes': size,
                    'sha256_if_le_8mib': filehash,
                    'hash_status':
                        'FULL_SHA256'
                        if filehash
                        else 'LARGE_FILE_NOT_HASHED',
                    'scientific_role_verified_in_this_stage':
                        'NO',
                })

    return (
        tex,
        evidence,
        errors,
        seen_files
    )


def encode_csv(records):
    headers = [
        'city',
        'source_group',
        'relative_path',
        'size_bytes',
        'sha256_if_le_8mib',
        'hash_status',
        'scientific_role_verified_in_this_stage'
    ]

    stream = io.StringIO(newline='')

    w = csv.DictWriter(
        stream,
        fieldnames=headers,
        lineterminator='\n'
    )

    w.writeheader()

    w.writerows(sorted(
        records,
        key=lambda r: (
            r['city'],
            r['source_group'],
            r['relative_path']
        )
    ))

    return stream.getvalue().encode('utf-8')


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18U ==========',
        flush=True
    )

    old = load_audit(
        PREV,
        'SEATTLE_TURKISH_RESULTS_VERSIONED_MANUSCRIPT_GATE_AUDITED'
    )

    prior = load_audit(
        S,
        'SEATTLE_8568_EPFL_MEASURED_RETURN_AND_CHARGE_ESSENTIAL_GAINS_INDEPENDENTLY_AUDITED'
    )

    if old['source_audit_sha256']['s'] != digest(S):
        raise RuntimeError(
            '18T -> 18S SHA256 lineage mismatch'
        )

    if (
        int(
            prior['joint_scenario_split_rows_replayed']
        ) != 8568
        or int(
            prior['focal_mechanism_rows']
        ) != 70
    ):
        raise RuntimeError(
            'Seattle research cohort changed'
        )

    fragment = ROOT / old['results_fragment_path']

    if (
        not fragment.is_file()
        or digest(fragment)
        != old['results_fragment_sha256']
    ):
        raise RuntimeError(
            'Verified Turkish fragment missing or altered'
        )

    print(
        'SEATTLE_18S_TO_18T_AND_TURKISH_FRAGMENT_SHA256: VERIFIED',
        flush=True
    )

    tex, files, errors, scanned = inventory()

    print(
        'FILES_INSPECTED_BY_NAME:',
        scanned,
        flush=True
    )

    print(
        'TEX_FILES_FOUND_IN_ENTIRE_PROJECT:',
        len(tex),
        flush=True
    )

    masters = [
        x for x in tex
        if x['is_complete_standalone_master']
    ]

    print(
        'COMPLETE_TEX_MASTER_CANDIDATES:',
        len(masters),
        flush=True
    )

    for record in tex[:30]:
        print(
            'TEX_FILE:',
            record['path'],
            'MASTER:',
            record['is_complete_standalone_master'],
            'BYTES:',
            record['bytes'],
            flush=True
        )

    if len(tex) > 30:
        print(
            'ADDITIONAL_TEX_FILES_IN_AUDIT:',
            len(tex) - 30,
            flush=True
        )

    summary = {}

    for city in CITY_ALIASES:
        group = [
            x for x in files
            if x['city'] == city
        ]

        counts = Counter(
            x['source_group']
            for x in group
        )

        summary[city] = {
            'named_evidence_files':
                len(group),
            'by_source_group':
                dict(sorted(counts.items())),
            'examples_by_group': {
                g: [
                    x['relative_path']
                    for x in sorted(
                        group,
                        key=lambda r: r['relative_path']
                    )
                    if x['source_group'] == g
                ][:MAX_SAMPLE]
                for g in (
                    'RAW',
                    'PROCESSED',
                    'AUDIT_OR_TABLE'
                )
            },
        }

        print(
            'CITY_NAMED_EVIDENCE:',
            city,
            'FILES:',
            len(group),
            'GROUPS:',
            dict(counts),
            flush=True
        )

        for section in (
            'RAW',
            'PROCESSED',
            'AUDIT_OR_TABLE'
        ):
            for name in summary[
                city
            ]['examples_by_group'][section][:5]:
                print(
                    '  CITY_FILE:',
                    city,
                    section,
                    name,
                    flush=True
                )

    # Check known sources without making
    # unsupported claims about scientific eligibility.

    anchors = {
        'sf_afdc':
            'data/raw/charging/san_francisco/afdc_station_snapshot.json',
        'seattle_afdc':
            'data/raw/charging/seattle/afdc_station_snapshot.json',
        'seattle_road_graph':
            'data/processed/roads/seattle/seattle_roads.sqlite3',
        'berlin_official_charger_snapshot':
            'data/raw/charging/berlin/bna_charging_snapshot.csv',
        'london_tfl_rapid_chargers':
            'data/raw/charging/london/tfl_rapid_chargers.json',
        'london_station_crosswalk':
            'results/tables/london_station_crosswalk.csv',
    }

    anchor_status = {}

    for label, name in anchors.items():
        p = ROOT / name

        anchor_status[label] = {
            'present': p.is_file(),
            'relative_path': name,
            'size_bytes':
                p.stat().st_size
                if p.is_file()
                else None
        }

        print(
            'KNOWN_SOURCE_ANCHOR:',
            label,
            'PRESENT:',
            p.is_file(),
            flush=True
        )

    csv_status = commit_once(
        OUT,
        encode_csv(files)
    )

    outcome = {
        'stage': '0.18U',
        'status':
            'FOUR_CITY_EVIDENCE_AND_PRISM_TEX_LOCATION_INVENTORY_AUDITED',
        'source_18s_audit_sha256':
            digest(S),
        'source_18t_audit_sha256':
            digest(PREV),
        'source_18t_turkish_fragment_sha256':
            digest(fragment),
        'entire_project_tex_inventory':
            tex,
        'standalone_master_candidate_count':
            len(masters),
        'standalone_master_paths': [
            x['path']
            for x in masters
        ],
        'four_city_filename_evidence':
            summary,
        'known_source_anchors':
            anchor_status,
        'filename_matched_inventory_csv':
            OUT.relative_to(ROOT).as_posix(),
        'filename_matched_inventory_sha256':
            digest(OUT),
        'scan_errors':
            errors,
        'limitations': {
            'no_access_to_prism_cloud_storage':
                True,
            'absence_of_named_file_is_not_proof_of_absence_of_data':
                True,
            'file_presence_does_not_verify_data_eligibility':
                True,
            'source_inventory_only_not_new_city_simulation':
                True,
            'no_existing_manuscript_modified':
                True,
            'no_previous_results_modified':
                True,
            'no_raw_data_modified':
                True,
            'no_github_upload':
                True,
        },
    }

    status = commit_once(
        AUDIT,
        (
            json.dumps(
                outcome,
                ensure_ascii=False,
                sort_keys=True,
                indent=2
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '\n========== FINAL 0.18U ==========',
        flush=True
    )

    print(
        'STATUS:',
        outcome['status']
    )

    print(
        'TEX_FILES_FOUND:',
        len(tex)
    )

    print(
        'STANDALONE_MASTER_CANDIDATES:',
        len(masters)
    )

    print(
        'EVIDENCE_INVENTORY_ROWS:',
        len(files)
    )

    print(
        'SCAN_ERRORS:',
        len(errors)
    )

    print(
        'INVENTORY_STATUS:',
        csv_status
    )

    print(
        'AUDIT_STATUS:',
        status
    )

    print(
        'INVENTORY_SHA256:',
        digest(OUT)
    )

    print(
        'AUDIT_SHA256:',
        digest(AUDIT)
    )

    print('PRIOR_RESULTS_MODIFIED: NO')
    print('ORIGINAL_MANUSCRIPT_MODIFIED: NO')
    print('GITHUB_UPLOAD_PERFORMED: NO')

    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
