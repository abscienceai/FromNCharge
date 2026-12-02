#!/usr/bin/env python3
"""Stage 0.19C: verified EPFL distribution and source-lineage diagnostics.

Read-only inputs. No inferred crosswalk, no mission simulation.
"""
import csv
import hashlib
import json
import os
from collections import Counter, deque
from pathlib import Path

import numpy as np

R = Path('/home/msoylu/alper/FromNCharge').resolve()
T = R / 'results/tables'
OUT = T / 'stage19c_epfl_distribution_lineage_audit.json'

B19 = T / 'stage19b_epfl_cohort_reconciliation_audit.json'
A14 = T / 'stage14c_energy_capacity_coupling_audit.json'
F09 = T / 'stage09f_verified_energy.json'


def need(ok, message):
    if not ok:
        raise RuntimeError(message)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1048576), b''):
            h.update(chunk)
    return h.hexdigest()


def safe(relative):
    p = (R / relative).resolve()
    need(
        p.is_relative_to(R) and p.is_file(),
        'MISSING_OR_UNSAFE: ' + str(relative)
    )
    return p


def exact(relative, digest):
    p = safe(relative)
    need(
        sha(p) == digest,
        'SOURCE_SHA_MISMATCH: ' + str(relative)
    )
    return p


def readcsv(path, required):
    with path.open(newline='', encoding='utf-8-sig') as f:
        reader = csv.DictReader(f)
        columns = reader.fieldnames or []

        need(
            len(columns) == len(set(columns))
            and set(required) <= set(columns),
            'SOURCE_SCHEMA_CHANGED: ' + str(path)
        )

        data = list(reader)

    need(
        all(
            None not in row
            and None not in row.values()
            for row in data
        ),
        'MALFORMED_CSV: ' + str(path)
    )

    return columns, data


def numbers(records, field):
    a = np.asarray(
        [float(r[field]) for r in records],
        dtype=float
    )
    need(
        len(a) > 0 and np.isfinite(a).all(),
        'INVALID_NUMERIC: ' + field
    )
    return a


def distribution(values, cap=None):
    x = np.asarray(values, dtype=float)

    result = {
        'n': len(x),
        'minimum': float(np.min(x)),
        'p10': float(np.quantile(x, .10)),
        'p25': float(np.quantile(x, .25)),
        'median': float(np.quantile(x, .50)),
        'p75': float(np.quantile(x, .75)),
        'p90': float(np.quantile(x, .90)),
        'maximum': float(np.max(x)),
        'zero_or_negative': int(np.sum(x <= 0))
    }

    if cap is not None:
        result['at_theoretical_cap'] = int(
            np.sum(np.abs(x - cap) <= 0.00001)
        )
        result['fraction_at_cap'] = (
            result['at_theoretical_cap'] / len(x)
        )

    return result


def digests(value):
    if isinstance(value, dict):
        for v in value.values():
            yield from digests(v)
    elif isinstance(value, list):
        for v in value:
            yield from digests(v)
    elif isinstance(value, str):
        v = value.lower()
        if (
            len(v) == 64
            and all(c in '0123456789abcdef'
                    for c in v)
        ):
            yield v


def lineage_path(target):
    """Metadata-only SHA path, if one exists."""
    index = {}

    for p in sorted(T.glob('stage1[34]*.json')):
        if p.stat().st_size > 3000000:
            continue

        try:
            obj = json.loads(
                p.read_text(encoding='utf-8')
            )
        except (ValueError, UnicodeError):
            continue

        index[sha(p)] = {
            'file': str(p.relative_to(R)),
            'refs': set(digests(obj))
        }

    start = sha(A14)
    target = target.lower()

    queue = deque([(start, [])])
    visited = set()

    while queue:
        current, path = queue.popleft()

        if current in visited:
            continue

        visited.add(current)
        node = index.get(current)

        if node is None:
            continue

        newpath = path + [node['file']]

        if target in node['refs']:
            return newpath

        for ref in sorted(node['refs']):
            if ref in index and ref not in visited:
                queue.append((ref, newpath))

    return None


def code_inventory():
    hits = []

    for path in sorted((R / 'src').rglob('*.py')):
        if path.is_symlink():
            continue

        if '/stage19' in str(path).lower():
            continue

        if path.stat().st_size > 2000000:
            continue

        lines = path.read_text(
            encoding='utf-8',
            errors='replace'
        ).splitlines()

        combined = '\n'.join(lines)

        if not (
            'observed_ac_kwh_cap_50kw' in combined
            and 'session_key' in combined
        ):
            continue

        selected = []

        for i, line in enumerate(lines):
            if any(term in line for term in (
                'session_key',
                'observed_ac_kwh_cap_50kw',
                'observed_ac_kwh_cap_11kw',
                'observed_interval_min',
                'sample_resolution',
                'coverage_status'
            )):
                selected.append(i)

        entries = []

        for i in selected[:30]:
            start = max(0, i - 3)
            end = min(len(lines), i + 4)

            entries.append({
                'matching_line': i + 1,
                'context': [
                    {
                        'line': j + 1,
                        'code': lines[j]
                    }
                    for j in range(start, end)
                ]
            })

        hits.append({
            'path': str(path.relative_to(R)),
            'sha256': sha(path),
            'matching_lines': len(selected),
            'source_excerpts': entries
        })

    return hits


def save_once(path, payload):
    if path.exists():
        need(
            path.read_bytes() == payload,
            'REFUSE_DIFFERENT_OUTPUT'
        )
        return 'IDENTICAL_REUSED'

    temp = path.with_name(path.name + '.tmp')
    need(not temp.exists(), 'TEMP_EXISTS')

    try:
        temp.write_bytes(payload)
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()

    return 'CREATED'


def main():
    print(
        '========== FROMNCHARGE STAGE 0.19C ==========',
        flush=True
    )

    b19 = json.loads(
        B19.read_text(encoding='utf-8')
    )

    need(
        b19['status'] ==
        'LONDON_SEATTLE_EPFL_WINDOW_AND_ID_NAMESPACE_PREFLIGHT_AUDITED',
        'STAGE19B_STATUS_CHANGED'
    )

    need(
        b19['stage19a_sha256'] ==
        sha(T / 'stage19a_epfl_cohort_source_preflight.json'),
        '19A_TO_19B_LINEAGE'
    )

    need(
        b19['london_13b_to_14c_linkage'] ==
        '13B_SELF_AUDITED_14C_LINK_NOT_PROVEN',
        '13B_LINEAGE_STATE_CHANGED'
    )

    lb = exact(
        b19['london_13b_audit_path'],
        b19['london_13b_audit_sha256']
    )

    lw = exact(
        b19['london_13b_windows_path'],
        b19['london_13b_windows_sha256']
    )

    sw = exact(
        b19['seattle_windows_path'],
        b19['seattle_windows_sha256']
    )

    sm = exact(
        b19['seattle_median_path'],
        b19['seattle_median_sha256']
    )

    cross = safe(
        'results/tables/epfl_verified_session_crosswalk.csv'
    )

    need(F09.is_file(), 'STAGE09F_AUDIT_MISSING')

    f09 = json.loads(
        F09.read_text(encoding='utf-8')
    )

    _, london = readcsv(lw, {
        'source',
        'session_key',
        'sample_resolution',
        'observed_bins',
        'observed_interval_min',
        'observed_ac_kwh_uncapped',
        'observed_ac_kwh_cap_11kw',
        'observed_ac_kwh_cap_50kw',
        'coverage_status',
        'peak_measured_kw'
    })

    _, seattle = readcsv(sm, {
        'observed_session_id',
        'official_session_id',
        'accepted_15min_windows',
        'session_median_ac_input_kwh'
    })

    _, windows = readcsv(sw, {
        'observed_session_id',
        'measured_ac_input_kwh_trapezoidal'
    })

    cross_cols, cross_rows = readcsv(
        cross, set()
    )

    need(
        len(london) == 1668
        and len(seattle) == 447
        and len(windows) == 751,
        'EXPECTED_POPULATION_CHANGED'
    )

    london_epfl = [
        x for x in london
        if x['source'] == 'EPFL_DC_AC_INPUT'
    ]

    london_kit = [
        x for x in london
        if x['source'] == 'KIT_LF_AC_PHASE_POWER'
    ]

    need(
        len(london_epfl) == 1650
        and len(london_kit) == 18,
        'LONDON_SOURCE_POPULATION_CHANGED'
    )

    distributions = {}

    for label, subset in (
        ('LONDON_EPFL', london_epfl),
        ('LONDON_KIT', london_kit)
    ):
        for col, cap in (
            ('observed_ac_kwh_cap_11kw', 2.75),
            ('observed_ac_kwh_cap_50kw', 12.50)
        ):
            distributions[label + '|' + col] = (
                distribution(numbers(subset, col), cap)
            )

    distributions['SEATTLE_447_SESSION_MEDIANS'] = (
        distribution(
            numbers(
                seattle,
                'session_median_ac_input_kwh'
            ),
            12.50
        )
    )

    distributions['SEATTLE_751_WINDOWS'] = (
        distribution(
            numbers(
                windows,
                'measured_ac_input_kwh_trapezoidal'
            ),
            12.50
        )
    )

    quality = {}

    for label, subset in (
        ('LONDON_EPFL', london_epfl),
        ('LONDON_KIT', london_kit)
    ):
        quality[label] = {}

        for field in (
            'sample_resolution',
            'coverage_status',
            'observed_bins',
            'observed_interval_min'
        ):
            quality[label][field] = dict(
                Counter(r[field] for r in subset)
            )

    london_identity = {
        r['session_key'].strip()
        for r in london_epfl
    }

    # Seattle's original Stage 18R engine identifies a
    # measured session using (connector, observed_session_id).
    # observed_session_id alone is not a guaranteed global key.
    need(
        all(
            r['connector'].strip()
            and r['observed_session_id'].strip()
            for r in seattle
        ),
        'SEATTLE_EMPTY_COMPOSITE_ID'
    )

    seattle_composite_identity = {
        (
            r['connector'].strip(),
            r['observed_session_id'].strip()
        )
        for r in seattle
    }

    seattle_identity = {
        r['observed_session_id'].strip()
        for r in seattle
    }

    need(
        len(london_identity) == 1650,
        'LONDON_EPFL_SESSION_KEY_NOT_UNIQUE'
    )

    need(
        len(seattle_composite_identity) == 447,
        'SEATTLE_COMPOSITE_SESSION_KEY_NOT_UNIQUE'
    )

    repeated_observed_ids = (
        len(seattle_composite_identity)
        - len(seattle_identity)
    )

    print(
        'LONDON_UNIQUE_SOURCE_SESSION_KEYS:',
        len(london_identity),
        flush=True
    )

    print(
        'SEATTLE_UNIQUE_COMPOSITE_SESSION_KEYS:',
        len(seattle_composite_identity),
        flush=True
    )

    print(
        'SEATTLE_DISTINCT_OBSERVED_ID_STRINGS:',
        len(seattle_identity),
        flush=True
    )

    print(
        'SEATTLE_OBSERVED_ID_DUPLICATION_ACROSS_CONNECTORS:',
        repeated_observed_ids,
        flush=True
    )

    # String comparison is exploratory, not a crosswalk.
    overlap = len(
        london_identity & seattle_identity
    )

    linked = lineage_path(
        b19['london_13b_windows_sha256']
    )

    cross_sha = sha(cross)

    cross_in_09f = (
        cross_sha in set(digests(f09))
    )

    generator_matches = code_inventory()

    print(
        'SOURCE_HASHES:',
        '19B', sha(B19),
        'LONDON', sha(lw),
        'SEATTLE', sha(sm),
        flush=True
    )

    print(
        '09F_CROSSWALK_ROWS:',
        len(cross_rows),
        'COLUMNS:',
        json.dumps(cross_cols),
        flush=True
    )

    print(
        '09F_CROSSWALK_SHA_REFERENCED:',
        cross_in_09f,
        flush=True
    )

    print(
        'LONDON_TO_14C_METADATA_SHA_CHAIN:',
        json.dumps(linked),
        flush=True
    )

    for key, values in distributions.items():
        print(
            'ENERGY_DISTRIBUTION:',
            key,
            json.dumps(values, sort_keys=True),
            flush=True
        )

    for label, fields in quality.items():
        for field, values in fields.items():
            print(
                'LONDON_COHORT_QUALITY:',
                label, field,
                json.dumps(values, sort_keys=True),
                flush=True
            )

    print(
        'DIRECT_ID_OVERLAP_NOT_VALIDATED:',
        overlap,
        flush=True
    )

    print(
        'LONDON_ID_EXAMPLES:',
        json.dumps(
            sorted(london_identity)[:5]
        ),
        flush=True
    )

    print(
        'SEATTLE_ID_EXAMPLES:',
        json.dumps(
            sorted(seattle_identity)[:5]
        ),
        flush=True
    )

    for record in generator_matches:
        print(
            'SOURCE_GENERATOR:',
            record['path'],
            'SHA256:', record['sha256'],
            flush=True
        )

        for entry in record['source_excerpts'][:18]:
            print(
                'GENERATOR_MATCH_LINE:',
                entry['matching_line'],
                flush=True
            )

            for line in entry['context']:
                print(
                    f"  {line['line']:04d}: {line['code']}",
                    flush=True
                )

    report = {
        'stage': '0.19C',
        'status':
            'EPFL_COHORT_DISTRIBUTIONS_CAP_SATURATION_AND_PROVENANCE_EXAMINED',
        'stage19b_audit_sha256': sha(B19),
        'stage13b_audit_sha256': sha(lb),
        'stage13b_windows_sha256': sha(lw),
        'stage18q_windows_sha256': sha(sw),
        'stage18r_medians_sha256': sha(sm),
        'stage09f_audit_sha256': sha(F09),
        'stage09f_crosswalk_sha256': cross_sha,
        'stage09f_crosswalk_sha_referenced_in_audit':
            cross_in_09f,
        'stage09f_crosswalk_columns': cross_cols,
        'stage09f_crosswalk_rows': len(cross_rows),
        'measured_energy_distributions': distributions,
        'london_quality_factors': quality,
        'london_to_14c_metadata_sha_chain': linked,
        'generator_evidence': generator_matches,
        'direct_id_string_overlap_not_validated': overlap,
        'seattle_composite_session_keys':
            len(seattle_composite_identity),
        'seattle_distinct_observed_id_strings':
            len(seattle_identity),
        'seattle_observed_id_duplication_across_connectors':
            repeated_observed_ids,
        'shared_session_identity_proven': False,
        'independent_source_reintegration_completed': False,
        'new_mission_simulations': False,
        'original_sources_modified': False,
        'previous_results_modified': False,
        'manuscript_modified': False
    }

    status = save_once(
        OUT,
        (
            json.dumps(
                report,
                sort_keys=True,
                indent=2,
                ensure_ascii=False
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '========== FINAL STAGE 0.19C ==========',
        flush=True
    )

    print('STATUS:', report['status'])
    print(
        'AUDIT:', status,
        'SHA256:', sha(OUT)
    )
    print('SHARED_SESSION_IDENTITY_PROVEN: NO')
    print('NEW_MISSION_SIMULATIONS: NO')
    print('SOURCE_DATA_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========', flush=True)


if __name__ == '__main__':
    main()
