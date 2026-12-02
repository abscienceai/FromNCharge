#!/usr/bin/env python3
"""FromNCharge 0.21A: evidence inventory for SF and Berlin.

File names and audit metadata are discovery leads, NOT scientific
readiness or proof of data lineage. All inputs read-only.
"""
import csv
import hashlib
import json
import os
import re
from collections import Counter
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge').resolve()

PREV = ROOT / (
    'results/tables/'
    'stage20i_london_hybrid_policy_holdout_explanation_audit.json'
)

OUT = ROOT / (
    'results/tables/'
    'stage21a_sf_berlin_evidence_inventory_audit.json'
)

PREV_SHA = (
    'b42a30931f0ff3a9275e16a0fbf209641b0da6347b87604c56f198b4ba869f81'
)

SCAN_DIRS = (
    'results/tables',
    'src/cities',
    'src/simulation',
    'data/processed',
    'data/raw'
)

MAX_FILES = 120000
MAX_RECORDS = 2400

CITY_PATTERNS = {
    'san_francisco': re.compile(
        r'(?i)(san[\s_.-]?francisco|sanfrancisco|sffd|'
        r'(?<![a-z])sf(?![a-z]))'
    ),
    'berlin': re.compile(r'(?i)berlin')
}

CATEGORIES = {
    'incident_or_mission': (
        'incident', 'mobilis', 'fire', 'emergency',
        'ems', 'dispatch', 'mission', 'callout',
        'response', 'sffd'
    ),
    'charging': (
        'charger', 'charging', 'afdc', 'evse',
        'electric_vehicle', 'ladestation',
        'ladesaeule', 'ladepunkt', 'station_register'
    ),
    'road_or_route': (
        'road', 'route', 'graph', 'osm', 'travel',
        'network', 'snap', 'distance', 'topology'
    ),
    'experiment_or_result': (
        'simulation', 'scenario', 'stage', 'holdout',
        'replay', 'audit', 'assignment', 'feasib', 'energy'
    )
}

EXTENSIONS = {
    '.csv', '.json', '.jsonl', '.parquet',
    '.gpkg', '.geojson', '.sqlite', '.sqlite3',
    '.db', '.py', '.tsv', '.gz', '.zip', '.xlsx'
}


def require(ok, why):
    if not ok:
        raise RuntimeError(why)


def sha(p):
    h = hashlib.sha256()

    with p.open('rb') as f:
        for block in iter(
            lambda: f.read(1048576), b''
        ):
            h.update(block)

    return h.hexdigest()


def safe(p):
    p = Path(p)

    return (
        p.is_file()
        and not p.is_symlink()
        and p.resolve().is_relative_to(ROOT)
    )


def csv_header(p):
    try:
        opener = (
            __import__('gzip').open
            if p.name.lower().endswith('.gz')
            else open
        )

        with opener(
            p,
            'rt',
            encoding='utf-8-sig',
            newline='',
            errors='replace'
        ) as f:
            return next(csv.reader(f), [])[:50]

    except (
        OSError, ValueError, UnicodeError, StopIteration
    ) as exc:
        return [
            'HEADER_UNAVAILABLE:'
            + type(exc).__name__
        ]


def audit_probe(p, size):
    if (
        p.suffix.lower() != '.json'
        or size > 2_000_000
    ):
        return None

    try:
        with p.open('r', encoding='utf-8') as f:
            obj = json.load(f)

        if not isinstance(obj, dict):
            return None

        tokens = (
            'stage', 'status', 'source', 'dataset',
            'city', 'incident', 'station', 'charger',
            'row', 'count', 'verified', 'cohort',
            'data', 'event'
        )

        info = {}

        for key, value in obj.items():
            if len(info) >= 22:
                break

            if not any(
                t in key.lower()
                for t in tokens
            ):
                continue

            if (
                isinstance(value, (int, float, bool))
                or value is None
            ):
                info[key] = value

            elif (
                isinstance(value, str)
                and len(value) <= 240
            ):
                info[key] = value

        return info

    except (
        OSError, ValueError, UnicodeError
    ):
        return None


def categories(text):
    low = text.lower()

    return [
        name
        for name, signals in CATEGORIES.items()
        if any(
            signal in low
            for signal in signals
        )
    ]


def rank(record):
    path = record['relative_path'].lower()
    cats = record['categories']

    score = 0

    score += 5 if 'incident_or_mission' in cats else 0
    score += 5 if 'charging' in cats else 0
    score += 4 if 'road_or_route' in cats else 0
    score += 4 if 'experiment_or_result' in cats else 0
    score += 3 if 'audit' in path else 0
    score += 2 if record['extension'] in (
        '.csv', '.parquet', '.json', '.py'
    ) else 0
    score += 2 if record['linkage'] == 'path' else 0

    return score


def main():
    print(
        '========== FROMNCHARGE STAGE 0.21A ==========',
        flush=True
    )

    require(
        safe(PREV) and sha(PREV) == PREV_SHA,
        '20I_LINEAGE_CHANGED_OR_MISSING'
    )

    prior = json.loads(
        PREV.read_text(encoding='utf-8')
    )

    require(
        prior.get('status') ==
        'LONDON_FIVE_TRAIN_SELECTED_MASK_PROFILE_GROUPS_AND_HOLDOUT_EFFECT_AUDITED',
        '20I_INCOMPLETE'
    )

    total_scanned = 0
    matching = {
        city: [] for city in CITY_PATTERNS
    }
    capped = False
    scanned_roots = []

    for dirname in SCAN_DIRS:
        base = ROOT / dirname

        if not base.is_dir():
            continue

        scanned_roots.append(dirname)

        for dirpath, dirs, files in os.walk(base):
            dirs[:] = sorted(
                d for d in dirs
                if d not in (
                    '.git', '.venv', 'venv',
                    '__pycache__',
                    'node_modules', '.cache'
                )
            )

            for fn in sorted(files):
                total_scanned += 1

                if total_scanned > MAX_FILES:
                    capped = True
                    break

                p = Path(dirpath) / fn

                if (
                    p.suffix.lower() not in EXTENSIONS
                    or not safe(p)
                ):
                    continue

                rel = str(p.relative_to(ROOT))

                matched = [
                    city
                    for city, rx in CITY_PATTERNS.items()
                    if rx.search(rel)
                ]

                linkage = 'path'

                if (
                    not matched
                    and p.suffix.lower() == '.json'
                    and p.stat().st_size < 500000
                ):
                    try:
                        sample = p.read_text(
                            encoding='utf-8'
                        )[:100000]

                        matched = [
                            city
                            for city, rx in CITY_PATTERNS.items()
                            if rx.search(sample)
                        ]

                        linkage = 'json_text_only'

                    except (OSError, UnicodeError):
                        pass

                if not matched:
                    continue

                st = p.stat()

                record = {
                    'relative_path': rel,
                    'size_bytes': st.st_size,
                    'extension': p.suffix.lower(),
                    'linkage': linkage,
                    'categories': categories(rel)
                }

                if p.suffix.lower() in (
                    '.csv', '.tsv', '.gz'
                ):
                    record['header_preview'] = csv_header(p)

                if p.suffix.lower() == '.json':
                    record['audit_metadata_preview'] = (
                        audit_probe(p, st.st_size)
                    )

                if (
                    st.st_size <= 20_000_000
                    and p.suffix.lower() in (
                        '.json', '.csv', '.py'
                    )
                ):
                    record['sha256'] = sha(p)

                for city in matched:
                    if len(matching[city]) < MAX_RECORDS:
                        matching[city].append(record)

            if capped:
                break

        if capped:
            break

    summaries = {}

    for city, items in matching.items():
        ordered = sorted(
            items,
            key=lambda r: (
                -rank(r),
                r['relative_path']
            )
        )

        kinds = Counter(
            c
            for record in ordered
            for c in record['categories']
        )

        summaries[city] = {
            'candidate_file_count': len(ordered),
            'category_occurrences': dict(kinds),
            'path_linked': sum(
                x['linkage'] == 'path'
                for x in ordered
            ),
            'text_linked_only': sum(
                x['linkage'] == 'json_text_only'
                for x in ordered
            ),
            'candidate_files': ordered
        }

        print(
            'CITY:', city,
            'FILES:', len(ordered),
            'CATEGORY_COUNTS:',
            json.dumps(
                dict(kinds),
                sort_keys=True
            ),
            flush=True
        )

        for record in ordered[:32]:
            detail = {
                'path': record['relative_path'],
                'size_bytes': record['size_bytes'],
                'categories': record['categories'],
                'linkage': record['linkage']
            }

            if record.get('header_preview'):
                detail['header'] = (
                    record['header_preview'][:32]
                )

            metadata = record.get(
                'audit_metadata_preview'
            )

            if metadata:
                detail['audit'] = metadata

            print(
                'CITY_CANDIDATE:',
                city,
                json.dumps(
                    detail,
                    ensure_ascii=False,
                    sort_keys=True
                ),
                flush=True
            )

    result = {
        'stage': '0.21A',
        'status':
            'SF_BERLIN_EVIDENCE_DISCOVERY_ONLY_NOT_MISSION_REPLAY',
        'prior20i_sha256': sha(PREV),
        'scanned_roots': scanned_roots,
        'scanned_file_entries': total_scanned,
        'scan_capped': capped,
        'max_records_per_city': MAX_RECORDS,
        'city_candidates': summaries,
        'discovery_not_verified_source_suitability': True,
        'existing_berlin_incident_mission_data_not_assumed': True,
        'cross_city_feasibility_not_computed': True,
        'observed_emergency_ev_field_effect_not_estimated': True,
        'source_files_modified': False,
        'manuscript_modified': False
    }

    payload = (
        json.dumps(
            result,
            ensure_ascii=False,
            indent=2,
            sort_keys=True
        ) + '\n'
    ).encode('utf-8')

    if OUT.exists():
        require(
            OUT.read_bytes() == payload,
            'REFUSE_REPLACING_DIFFERENT_21A_RESULT'
        )
        state = 'IDENTICAL_REUSED'
    else:
        tmp = OUT.with_name(
            OUT.name + '.tmp'
        )

        require(
            not tmp.exists(),
            'TEMP_FILE_ALREADY_EXISTS'
        )

        try:
            tmp.write_bytes(payload)
            os.replace(tmp, OUT)
        finally:
            if tmp.exists():
                tmp.unlink()

        state = 'CREATED'

    print(
        '========== FINAL STAGE 0.21A ==========',
        flush=True
    )

    print('STATUS:', result['status'])
    print(
        'SCAN_CAPPED:', capped,
        'SCANNED_FILES:', total_scanned
    )
    print(
        'SF_CANDIDATES:',
        len(matching['san_francisco'])
    )
    print(
        'BERLIN_CANDIDATES:',
        len(matching['berlin'])
    )
    print(
        'AUDIT:', state,
        'SHA256:', sha(OUT)
    )
    print('MISSION_SIMULATION_COMPLETED: NO')
    print('RAW_DATA_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
