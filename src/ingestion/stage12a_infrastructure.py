#!/usr/bin/env python3
"""FromNCharge 0.12A: official 2025 reliability and street permits."""

import csv
import hashlib
import io
import json
import re
import time
import zipfile
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path('/home/msoylu/alper/FromNCharge')
RAW = ROOT / 'data/raw/infrastructure'
TABLE = ROOT / 'results/tables'
MANIFEST = TABLE / 'stage12a_outage_road_evidence.json'

TASKS = {
    'eia_2025': {
        'url': 'https://www.eia.gov/electricity/data/eia861/zip/f8612025.zip',
        'relative': 'usa/eia861_2025_final.zip',
        'type': 'zip',
        'cap': 300_000_000,
        'evidence_level': 'UTILITY_YEAR_RELIABILITY',
    },
    'cpuc_pge_psps_2025': {
        'url': 'https://www.cpuc.ca.gov/-/media/cpuc-website/divisions/safety-and-enforcement-division/reports/2025-psps-post-season-reports/2025-pge-postsr2b.xlsx',
        'relative': 'california/cpuc_pge_2025_psps_census_tract.xlsx',
        'type': 'xlsx',
        'cap': 80_000_000,
        'evidence_level': 'REPORTED_PSPS_CENSUS_TRACT',
    },
    'san_francisco_road_permits': {
        'urls': [
            'https://data.sfgov.org/api/views/8x25-yybr/rows.csv?accessType=DOWNLOAD',
            'https://data.sf.gov/api/views/8x25-yybr/rows.csv?accessType=DOWNLOAD',
        ],
        'relative': 'san_francisco/sfmta_current_permitted_closures.csv',
        'type': 'csv',
        'cap': 100_000_000,
        'evidence_level': 'CURRENT_PERMIT_DATASET_WITH_DATES',
    },
    'seattle_road_permits': {
        'urls': [
            'https://cos-data.seattle.gov/api/v3/views/ium9-iqtc/export.csv?accessType=DOWNLOAD',
            'https://data.seattle.gov/api/views/ium9-iqtc/rows.csv?accessType=DOWNLOAD',
        ],
        'relative': 'seattle/sdot_current_permitted_closures.csv',
        'type': 'csv',
        'cap': 100_000_000,
        'evidence_level': 'CURRENT_NONCONSTRUCTION_PERMIT_DATASET',
    },
}


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(
            lambda: f.read(4 * 1024 * 1024), b''
        ):
            h.update(chunk)
    return h.hexdigest()


def verify(path, kind):
    if not path.exists() or path.stat().st_size == 0:
        raise ValueError('File absent or empty')

    if kind in ('zip', 'xlsx'):
        if not zipfile.is_zipfile(path):
            raise ValueError(
                'File is not a valid ZIP-based container'
            )

        with zipfile.ZipFile(path) as archive:
            members = archive.namelist()

            if (
                kind == 'xlsx'
                and 'xl/workbook.xml' not in members
            ):
                raise ValueError('XLSX workbook.xml missing')

            if not members:
                raise ValueError('Empty ZIP')

    else:
        with path.open(
            'r',
            encoding='utf-8-sig',
            newline='',
            errors='replace',
        ) as f:
            reader = csv.reader(f)
            head = next(reader, [])

            if (
                len(head) < 2
                or '<html' in str(head).lower()
            ):
                raise ValueError(
                    'CSV header missing or HTML response'
                )

    return True


def download(key, cfg):
    target = RAW / cfg['relative']
    target.parent.mkdir(parents=True, exist_ok=True)

    kind = cfg['type']
    urls = cfg.get('urls') or [cfg['url']]
    errors = []

    if target.exists():
        verify(target, kind)
        action = 'PRESERVED_EXISTING_VALID'
        used = 'Previously downloaded; URL not revalidated'

    else:
        action = None
        used = None

        for url in urls:
            tmp = Path(str(target) + '.part')

            try:
                request = Request(
                    url,
                    headers={
                        'User-Agent': 'FromNCharge-Research/0.12A',
                        'Accept-Encoding': 'identity',
                    },
                )

                with urlopen(
                    request, timeout=120
                ) as resp, tmp.open('wb') as dst:

                    size_header = resp.headers.get(
                        'Content-Length', ''
                    )

                    total = (
                        int(size_header)
                        if size_header.isdigit()
                        else None
                    )

                    if (
                        total is not None
                        and total > cfg['cap']
                    ):
                        raise ValueError(
                            'Source declared larger than cap'
                        )

                    done = 0
                    last = time.monotonic()

                    while True:
                        block = resp.read(1024 * 1024)

                        if not block:
                            break

                        done += len(block)

                        if done > cfg['cap']:
                            raise ValueError(
                                'Downloaded bytes exceed safe cap'
                            )

                        dst.write(block)

                        if time.monotonic() - last >= 3:
                            pct = (
                                f'{done * 100 / total:.1f}%'
                                if total else 'unknown%'
                            )
                            print(
                                f'[LIVE] {key}: '
                                f'{done / 1e6:.1f} MB ({pct})',
                                flush=True,
                            )
                            last = time.monotonic()

                verify(tmp, kind)
                tmp.replace(target)

                action = 'DOWNLOADED_FORMAT_VERIFIED'
                used = url
                break

            except Exception as exc:
                errors.append(
                    f'{type(exc).__name__}: '
                    f'{str(exc)[:130]}'
                )
                tmp.unlink(missing_ok=True)

        if action is None:
            raise RuntimeError('; '.join(errors)[:440])

    return {
        'status': action,
        'type': kind,
        'source_url': used,
        'published_url': urls[0],
        'file': str(target.relative_to(ROOT)),
        'bytes': target.stat().st_size,
        'sha256': sha(target),
        'checksum_type':
            'LOCAL_SHA256_NOT_PUBLISHER_CHECKSUM',
        'evidence_level': cfg['evidence_level'],
    }, target


def norm(value):
    return re.sub(
        r'[^a-z0-9]', '', str(value).lower()
    )


def parse_day(raw):
    s = str(raw or '').strip()

    if not s:
        return None

    iso = re.match(
        r'^((?:19|20)\d\d)-(\d\d)-(\d\d)', s
    )

    if iso:
        try:
            return date(*map(int, iso.groups()))
        except ValueError:
            return None

    us = re.match(
        r'^(\d{1,2})/(\d{1,2})/((?:19|20)\d\d)', s
    )

    if us:
        month, day, year = map(int, us.groups())

        try:
            return date(year, month, day)
        except ValueError:
            return None

    return None


def closure_inspection(city, path):
    options_start = (
        'startdt', 'startdate',
        'startdatetime', 'closurestartdate',
        'closurestart', 'fromdate',
        'eventstartdate', 'starttime',
    )

    options_end = (
        'enddt', 'enddate',
        'enddatetime', 'closureenddate',
        'closureend', 'todate',
        'eventenddate', 'endtime',
    )

    with path.open(
        'r',
        newline='',
        encoding='utf-8-sig',
        errors='replace',
    ) as f:
        reader = csv.DictReader(f)
        cols = reader.fieldnames or []
        normalized = {
            norm(k): k for k in cols
        }

        start = next(
            (
                normalized[k]
                for k in options_start
                if k in normalized
            ),
            None,
        )

        end = next(
            (
                normalized[k]
                for k in options_end
                if k in normalized
            ),
            None,
        )

        count = Counter()
        examples = []

        candidates_path = TABLE / (
            f'stage12a_{city}_2025_permit_date_candidates.csv'
        )

        tmp = Path(str(candidates_path) + '.part')

        with tmp.open(
            'w', encoding='utf-8', newline=''
        ) as out:
            writer = csv.DictWriter(
                out,
                fieldnames=cols,
                extrasaction='ignore',
            )

            writer.writeheader()

            for row in reader:
                count['source_rows'] += 1

                if not start or not end:
                    if len(examples) < 2:
                        examples.append({
                            k: str(v)[:100]
                            for k, v in list(row.items())[:12]
                        })
                    continue

                a = parse_day(row.get(start))
                b = parse_day(row.get(end))

                if a is None or b is None:
                    count[
                        'unparsed_or_missing_date_pairs'
                    ] += 1

                    if len(examples) < 3:
                        examples.append({
                            'start_raw': str(
                                row.get(start)
                            )[:90],
                            'end_raw': str(
                                row.get(end)
                            )[:90],
                        })
                    continue

                count['parsed_date_pairs'] += 1

                if b < a:
                    count['reversed_dates'] += 1
                    continue

                if a.year <= 2025 <= b.year:
                    count[
                        'date_interval_overlaps_2025'
                    ] += 1
                    writer.writerow(row)

        tmp.replace(candidates_path)

    return {
        'status': (
            'DATE_OVERLAP_AUDITED'
            if start and end
            else 'SCHEMA_REVIEW_REQUIRED'
        ),
        'columns': cols[:45],
        'start_column': start,
        'end_column': end,
        'counts': dict(count),
        'raw_examples': examples,
        '2025_candidate_file': str(
            candidates_path.relative_to(ROOT)
        ),
        '2025_candidate_sha256': sha(
            candidates_path
        ),
        'meaning': (
            'Permits with date intervals overlapping 2025 '
            'in a 2026-updated view, NOT a complete observed '
            '2025 road-closure archive'
        ),
        'observed_disaster_caused_closure': False,
    }


def workbook_audit(file, kind):
    try:
        from openpyxl import load_workbook
    except ImportError:
        return {
            'status': 'XLSX_OPENPYXL_NOT_INSTALLED'
        }

    if kind == 'eia':
        with zipfile.ZipFile(file) as arc:
            names = [
                name for name in arc.namelist()
                if (
                    'reliab' in name.lower()
                    and name.lower().endswith('.xlsx')
                )
            ]

            all_candidates = [
                name for name in arc.namelist()
                if name.lower().endswith(
                    ('.xlsx', '.xls')
                )
            ]

            if not names:
                return {
                    'status':
                        'RELIABILITY_WORKBOOK_NOT_FOUND',
                    'candidate_workbooks':
                        all_candidates[:30],
                }

            if len(names) != 1:
                return {
                    'status':
                        'MULTIPLE_RELIABILITY_WORKBOOKS',
                    'candidates': names,
                }

            content = io.BytesIO(
                arc.read(names[0])
            )

            origin = names[0]

    else:
        content = file
        origin = file.name

    wb = load_workbook(
        content, read_only=True, data_only=True
    )

    try:
        sheets = []

        for ws in wb.worksheets:
            examples = []
            utility_hits = []

            for j, row in enumerate(
                ws.iter_rows(values_only=True), 1
            ):
                vals = [
                    str(v).strip()[:90]
                    if v is not None else ''
                    for v in row[:22]
                ]

                if any(vals) and len(examples) < 5:
                    examples.append(vals[:16])

                if kind == 'eia':
                    joined = ' '.join(vals).upper()

                    if any(
                        token in joined
                        for token in (
                            'SEATTLE CITY LIGHT',
                            'PACIFIC GAS AND ELECTRIC',
                            'PACIFIC GAS & ELECTRIC',
                            'PUGET SOUND ENERGY',
                        )
                    ):
                        if len(utility_hits) < 15:
                            utility_hits.append({
                                'row_number': j,
                                'first_22_values': vals,
                            })

                if kind != 'eia' and j >= 12:
                    break

            sheets.append({
                'sheet_name': ws.title,
                'worksheet_reported_max_row':
                    ws.max_row,
                'header_examples': examples,
                'target_utility_row_samples':
                    utility_hits[:15],
            })

        return {
            'status': 'XLSX_SCHEMA_INSPECTED',
            'workbook_member': origin,
            'sheets': sheets[:20],
            'sheet_count': len(wb.sheetnames),
            'interpretation': (
                'Utility-year reported SAIDI/SAIFI, '
                'not geocoded event outages'
                if kind == 'eia'
                else
                'Reported PSPS tract-level impact, '
                'not proof of an affected charger'
            ),
        }

    finally:
        wb.close()


def main():
    TABLE.mkdir(parents=True, exist_ok=True)

    result = {
        'stage': '0.12A',
        'created_utc':
            datetime.now(timezone.utc).isoformat(),
        'tasks': {},
        'raw_files_modified': False,
        'historical_grid_outage_locations_reconstructed':
            False,
        '2025_citywide_road_closure_history_proven_complete':
            False,
        'synthetic_records_created': False,
    }

    for key, cfg in TASKS.items():
        try:
            entry, path = download(key, cfg)

            try:
                if key in (
                    'eia_2025',
                    'cpuc_pge_psps_2025',
                ):
                    entry['inspection'] = workbook_audit(
                        path,
                        'eia' if key == 'eia_2025'
                        else 'cpuc',
                    )
                else:
                    city = (
                        'san_francisco'
                        if key.startswith('san_')
                        else 'seattle'
                    )

                    entry['inspection'] = (
                        closure_inspection(city, path)
                    )

            except Exception as exc:
                entry['inspection'] = {
                    'status': 'INSPECTION_FAILED',
                    'error': (
                        f'{type(exc).__name__}: {exc}'
                    )[:350],
                }

        except Exception as exc:
            entry = {
                'status': 'FAILED',
                'error': (
                    f'{type(exc).__name__}: {exc}'
                )[:440],
            }

        result['tasks'][key] = entry

        temporary = Path(
            str(MANIFEST) + '.part'
        )

        temporary.write_text(
            json.dumps(
                result,
                ensure_ascii=False,
                indent=2,
            ) + '\n',
            encoding='utf-8',
        )

        temporary.replace(MANIFEST)

        print(
            f'[LIVE] {key}: {entry["status"]}; '
            f'inspection='
            f'{entry.get("inspection", {}).get("status")}',
            flush=True,
        )


if __name__ == '__main__':
    main()
