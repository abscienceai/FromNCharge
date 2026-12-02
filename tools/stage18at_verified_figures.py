#!/usr/bin/env python3
"""FromNCharge 0.18AT: verified scientific-figure handoff.

Packages only source-hash-verified figures from 0.18AR.
Other discovered images are inventoried, never automatically approved.
"""
import csv
import hashlib
import io
import json
import os
import zipfile
from collections import defaultdict
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path('/home/msoylu/alper/FromNCharge').resolve()
T = ROOT / 'results/tables'
DEST = ROOT / 'results/release'

AR = T / 'stage18ar_four_city_evidence_release_gate.json'
AD = T / 'stage18ad_four_city_figures_audit.json'

ZIP = DEST / 'stage18at_verified_original_figures.zip'
MAN = DEST / 'stage18at_verified_figures_manifest.csv'
OTHER = DEST / 'stage18at_other_figure_candidates.csv'
AUD = DEST / 'stage18at_verified_figure_handoff_audit.json'

EXPECTED = (
    'FOUR_CITY_SCIENTIFIC_EVIDENCE_LOCKED_WITH_'
    'NONPOOLABLE_AND_HEURISTIC_LIMITATIONS'
)

EXTENSIONS = {'.png', '.svg', '.pdf'}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1048576), b''):
            h.update(block)
    return h.hexdigest()


def located(relative):
    p = (ROOT / relative).resolve()
    require(
        p.is_relative_to(ROOT) and p.is_file(),
        'MISSING_OR_UNSAFE: ' + str(relative)
    )
    return p


def verified(relative, expected_sha):
    p = located(relative)
    require(
        sha(p) == expected_sha,
        'SOURCE_HASH_MISMATCH: ' + str(relative)
    )
    return p


def csvdata(data, columns):
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(
        stream,
        fieldnames=columns,
        lineterminator='\n'
    )
    writer.writeheader()
    writer.writerows(data)
    return stream.getvalue().encode('utf-8')


def save_once(path, data):
    if path.exists():
        require(
            path.read_bytes() == data,
            'REFUSE_NONIDENTICAL_OVERWRITE: ' + str(path)
        )
        return 'IDENTICAL_REUSED'

    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return 'CREATED'


def zipinfo(name):
    info = zipfile.ZipInfo(
        name,
        date_time=(2026, 11, 10, 0, 0, 0)
    )
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    return info


def validate_graphic(path, ext):
    if ext == 'png':
        require(
            path.open('rb').read(8)
            == b'\x89PNG\r\n\x1a\n',
            'INVALID_PNG: ' + str(path)
        )

    elif ext == 'pdf':
        require(
            b'%PDF-' in path.open('rb').read(1024),
            'INVALID_PDF_HEADER: ' + str(path)
        )

    elif ext == 'svg':
        tree = ElementTree.parse(path)
        require(
            tree.getroot().tag.endswith('svg'),
            'INVALID_SVG: ' + str(path)
        )


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18AT ==========',
        flush=True
    )

    ar = json.loads(
        AR.read_text(encoding='utf-8')
    )

    require(
        ar.get('status') == EXPECTED,
        '18AR_STATUS_INVALID'
    )

    ad = json.loads(
        AD.read_text(encoding='utf-8')
    )

    require(
        ad.get('status') ==
        'FOUR_CITY_SEPARATE_ESTIMAND_PUBLICATION_FIGURES_CREATED',
        '18AD_STATUS_INVALID'
    )

    manifest = verified(
        ar['manifest_path'],
        ar['manifest_sha256']
    )

    notes = verified(
        ar['notes_path'],
        ar['notes_sha256']
    )

    with manifest.open(
        encoding='utf-8-sig',
        newline=''
    ) as f:
        reader = csv.DictReader(f)

        require(
            set(reader.fieldnames or []) == {
                'role', 'path', 'sha256', 'size_bytes'
            },
            'AR_MANIFEST_SCHEMA_CHANGED'
        )

        entries = list(reader)

    require(
        len(entries) == 42,
        'EXPECTED_42_VERIFIED_FILES'
    )

    for row in entries:
        path = verified(
            row['path'],
            row['sha256']
        )
        require(
            path.stat().st_size
            == int(row['size_bytes']),
            'FILE_SIZE_CHANGED'
        )

    figure_entries = sorted(
        (
            row for row in entries
            if row['role'].startswith('FIGURE_')
        ),
        key=lambda row: row['role']
    )

    require(
        len(figure_entries) == 15,
        'EXPECTED_15_FIGURE_FILES'
    )

    package_files = []
    figure_groups = defaultdict(set)
    verified_paths = set()
    total_bytes = 0

    for row in figure_entries:
        suffix = row['role'][len('FIGURE_'):]
        require(
            '_' in suffix,
            'FIGURE_ROLE_FORMAT'
        )

        figure_id, fmt = suffix.rsplit('_', 1)

        require(
            fmt in {'pdf', 'svg', 'png'},
            'FIGURE_FORMAT_UNEXPECTED'
        )

        source = verified(
            row['path'],
            row['sha256']
        )

        require(
            source.suffix.lower() == '.' + fmt,
            'FIGURE_EXTENSION_MISMATCH'
        )

        validate_graphic(source, fmt)

        figure_groups[figure_id].add(fmt)
        verified_paths.add(source)

        total_bytes += source.stat().st_size

        package_files.append({
            'figure_id': figure_id,
            'format': fmt,
            'source_path': str(
                source.relative_to(ROOT)
            ),
            'package_path':
                'figures/' + figure_id + '/'
                + figure_id + '.' + fmt,
            'sha256': row['sha256'],
            'size_bytes': source.stat().st_size,
            'verification': '18AR_SHA256_MATCH'
        })

    require(
        len(figure_groups) == 5
        and all(
            formats == {'pdf', 'svg', 'png'}
            for formats in figure_groups.values()
        ),
        'EXPECTED_FIVE_COMPLETE_FIGURE_SETS'
    )

    require(
        total_bytes <= 300 * 1024 * 1024,
        'FIGURES_EXCEED_SAFE_PACKAGE_LIMIT'
    )

    print(
        'AR_VERIFIED_SOURCE_FILES: 42',
        flush=True
    )

    print(
        'COMPLETE_FIGURE_SETS:',
        len(figure_groups),
        flush=True
    )

    print(
        'VERIFIED_FIGURE_FILES:',
        len(package_files),
        flush=True
    )

    for figure_id in sorted(figure_groups):
        print(
            'VERIFIED_FIGURE:',
            figure_id,
            'FORMATS: pdf,png,svg',
            flush=True
        )

    candidate_rows = []
    seen = set()

    search_roots = [
        ROOT / 'results/figures',
        ROOT / 'results/plots',
        ROOT / 'results/visualizations',
        ROOT / 'figures'
    ]

    for base in search_roots:
        if not base.is_dir() or base.is_symlink():
            continue

        for path in base.rglob('*'):
            if (
                not path.is_file()
                or path.is_symlink()
                or path.suffix.lower() not in EXTENSIONS
            ):
                continue

            resolved = path.resolve()
            if not resolved.is_relative_to(ROOT):
                continue

            if resolved in seen:
                continue

            seen.add(resolved)

            candidate_rows.append({
                'path': str(
                    resolved.relative_to(ROOT)
                ),
                'size_bytes': resolved.stat().st_size,
                'verified_by_18ar':
                    'YES' if resolved in verified_paths
                    else 'NO',
                'included_in_verified_zip':
                    'YES' if resolved in verified_paths
                    else 'NO',
                'interpretation':
                    'OTHER_IMAGE_NOT_YET_SOURCE_AUDITED'
                    if resolved not in verified_paths
                    else 'SOURCE_VERIFIED'
            })

            require(
                len(candidate_rows) <= 10000,
                'TOO_MANY_IMAGES_TO_INVENTORY'
            )

    candidate_rows.sort(key=lambda x: x['path'])

    unverified = [
        r for r in candidate_rows
        if r['verified_by_18ar'] == 'NO'
    ]

    print(
        'OTHER_DISCOVERED_FIGURE_CANDIDATES:',
        len(unverified),
        flush=True
    )

    for row in unverified[:20]:
        print(
            'CANDIDATE_NOT_INCLUDED:',
            row['path'],
            flush=True
        )

    manifest_bytes = csvdata(
        package_files,
        [
            'figure_id', 'format', 'source_path',
            'package_path', 'sha256',
            'size_bytes', 'verification'
        ]
    )

    other_bytes = csvdata(
        candidate_rows,
        [
            'path', 'size_bytes',
            'verified_by_18ar',
            'included_in_verified_zip',
            'interpretation'
        ]
    )

    readme = """# FromNCharge verified figures

This bundle contains 5 distinct SHA256-verified scientific
figures, each in PDF, SVG and PNG formats: 15 files.

Source: Stage 0.18AD and Stage 0.18AR.

The figures have NOT been inserted into the Prism
manuscript by this terminal script.

Scientific interpretation constraints:

- The four city outcomes are not directly poolable.
- San Francisco: DC accessibility, not live service.
- Seattle: conditional measured-session energy, not
  observed emergency-EV operations.
- London: scenario-conditioned feasibility;
  station reassignment is not proven causal.
- Berlin: graph accessibility, not mission completion.
- Repeated masks are not independent observations.

Before journal submission:
- Check captions against the original audit and CSVs.
- Check visual legibility and journal figure requirements.
- Verify all third-party license obligations.
- Do not label modelled results as field EV observations.
"""

    DEST.mkdir(
        parents=True,
        exist_ok=True
    )

    tempzip = ZIP.with_name(
        ZIP.name + '.tmp'
    )

    require(
        not tempzip.exists(),
        'TEMPORARY_ZIP_ALREADY_EXISTS'
    )

    try:
        with zipfile.ZipFile(
            tempzip, 'w',
            compression=zipfile.ZIP_DEFLATED
        ) as archive:

            additions = {
                'README.md': readme.encode(),
                'figure_manifest.csv': manifest_bytes,
                'stage18ad_figures_audit.json':
                    AD.read_bytes(),
                'stage18ar_scientific_claims_TR.md':
                    notes.read_bytes()
            }

            for name, payload in sorted(
                additions.items()
            ):
                archive.writestr(
                    zipinfo(name),
                    payload
                )

            for row in package_files:
                source = located(
                    row['source_path']
                )

                archive.writestr(
                    zipinfo(row['package_path']),
                    source.read_bytes()
                )

        with zipfile.ZipFile(tempzip, 'r') as z:
            require(
                z.testzip() is None,
                'ZIP_INTEGRITY_FAILURE'
            )

            require(
                len(z.namelist()) == 19,
                'ZIP_ENTRY_COUNT'
            )

        if ZIP.exists():
            require(
                sha(ZIP) == sha(tempzip),
                'EXISTING_ZIP_DIFFERENT'
            )
            tempzip.unlink()
            zip_status = 'IDENTICAL_REUSED'
        else:
            os.replace(tempzip, ZIP)
            zip_status = 'CREATED'

    finally:
        if tempzip.exists():
            tempzip.unlink()

    manifest_status = save_once(
        MAN,
        manifest_bytes
    )

    other_status = save_once(
        OTHER,
        other_bytes
    )

    report = {
        'stage': '0.18AT',
        'status':
            'FIVE_VERIFIED_FIGURES_FIFTEEN_FORMATS_PACKAGED_FOR_MANUSCRIPT_HANDOFF',
        'source18ar_audit_sha256': sha(AR),
        'source18ad_audit_sha256': sha(AD),
        'source18ar_manifest_sha256': sha(manifest),
        'source18ar_notes_sha256': sha(notes),
        'distinct_figures': len(figure_groups),
        'verified_figure_files': len(package_files),
        'figure_manifest': str(MAN.relative_to(ROOT)),
        'figure_manifest_sha256': sha(MAN),
        'other_candidate_inventory':
            str(OTHER.relative_to(ROOT)),
        'other_candidate_inventory_sha256': sha(OTHER),
        'unverified_figure_candidates':
            len(unverified),
        'figure_bundle':
            str(ZIP.relative_to(ROOT)),
        'figure_bundle_sha256': sha(ZIP),
        'raw_data_included': False,
        'simulation_rerun': False,
        'manuscript_modified': False,
        'github_published': False,
        'further_figures_automatically_approved': False
    }

    audit_status = save_once(
        AUD,
        (
            json.dumps(
                report,
                ensure_ascii=False,
                sort_keys=True,
                indent=2
            ) + '\n'
        ).encode()
    )

    print(
        '========== FINAL 0.18AT ==========',
        flush=True
    )

    print('STATUS:', report['status'])

    print(
        'FIGURE_ZIP:', zip_status,
        report['figure_bundle']
    )

    print(
        'FIGURE_ZIP_SHA256:',
        report['figure_bundle_sha256']
    )

    print(
        'FIGURE_MANIFEST:',
        manifest_status,
        sha(MAN)
    )

    print(
        'OTHER_FIGURE_INVENTORY:',
        other_status,
        sha(OTHER)
    )

    print(
        'AUDIT:',
        audit_status,
        sha(AUD)
    )

    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('NEW_SIMULATIONS: NO')
    print('GITHUB_PUBLISHED: NO')
    print('========== REPORT END =========')


if __name__ == '__main__':
    main()
