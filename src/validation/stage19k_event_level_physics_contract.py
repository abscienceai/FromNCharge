#!/usr/bin/env python3
"""FromNCharge 0.19K: event-level physics contract for paired nominal replay.

Hashes locked to 19J; inspects immutable Seattle event records and the
original 18R decision equations. Does not infer mission outcomes from
scenario-level medians, rerun simulations, or rewrite existing files.
"""
import csv
import hashlib
import json
import os
import re
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge').resolve()
T = ROOT / 'results/tables'
J = T / 'stage19j_real_mission_replay_contract.json'
R18 = T / 'stage18r_seattle_measured_window_completion_audit.json'
ENGINE = ROOT / 'src/simulation/stage18r_seattle_measured_window_completion.py'
EVENTS = T / 'stage18m_seattle_joint_dc_event_opportunity.csv'
SUMMARY = T / 'stage18r_seattle_measured_window_completion_summary.csv'
OUT = T / 'stage19k_event_level_physics_contract.json'

EXPECTED_J = 'dc628c104d2a74d3597516232868a57f3fc9ed1522ebdba26aea89f752ca83bb'
EXPECTED_ENGINE = 'fdd4ef1b8a661f5b0cf900f11a81d836e80fa5d7707198c1e9f41d6dae9b0021'
EXPECTED_R18 = '056c65e21b49ef1919660aeef375db2418f95ed4d9b406ecba6ce26c182b088c'


def require(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda: f.read(1048576), b''):
            h.update(b)
    return h.hexdigest()


def checked(p, expected=None):
    p = p.resolve()
    require(
        p.is_relative_to(ROOT) and p.is_file() and not p.is_symlink(),
        'MISSING_OR_UNSAFE_FILE: ' + str(p)
    )
    got = sha(p)
    if expected:
        require(got == expected, 'SOURCE_SHA_CHANGED: ' + str(p))
    return p


def jsonread(p):
    return json.loads(p.read_text(encoding='utf-8'))


def csvscan(p, required=(), max_rows=500000):
    with p.open(newline='', encoding='utf-8-sig') as f:
        rd = csv.DictReader(f)
        cols = rd.fieldnames or []
        require(
            len(cols) == len(set(cols)) and set(required) <= set(cols),
            'SCHEMA_CHANGED: ' + str(p)
        )
        samples = []
        n = 0
        split = Counter()
        mask_counts = Counter()
        mask_splits = defaultdict(Counter)
        identity_counts = Counter()

        for r in rd:
            require(
                None not in r and None not in r.values(),
                'MALFORMED_CSV: ' + str(p)
            )
            n += 1
            require(n <= max_rows, 'CSV_ROW_SAFETY_LIMIT: ' + str(p))

            if n <= 2:
                samples.append({
                    k: str(v)[:110] for k, v in r.items()
                })

            if 'temporal_split' in cols:
                split[r['temporal_split']] += 1

            if {'road_mask_id', 'site_mask_id'} <= set(cols):
                mask = (r['road_mask_id'], r['site_mask_id'])
                mask_counts[mask] += 1

                if 'temporal_split' in cols:
                    mask_splits[mask][r['temporal_split']] += 1

                if 'incident_number' in cols:
                    identity_counts[(mask, r['incident_number'])] += 1

    return {
        'path': str(p.relative_to(ROOT)),
        'sha256': sha(p),
        'rows': n,
        'columns': cols,
        'first_two_rows': samples,
        'temporal_split_counts': dict(split),
        'mask_combinations': len(mask_counts),
        'per_mask_row_counts': dict(Counter(mask_counts.values())),
        'per_mask_split_patterns': dict(Counter(
            json.dumps(dict(sorted(v.items())), sort_keys=True)
            for v in mask_splits.values()
        )),
        'duplicate_mask_incident_keys': sum(
            x > 1 for x in identity_counts.values()
        ),
        'field_candidates_for_energy_and_routing': [
            c for c in cols
            if any(w in c.lower() for w in (
                'energy', 'reserve', 'battery', 'charge', 'soc',
                'incident', 'station', 'route', 'return',
                'mileage', 'forward', 'dwell', 'site'
            ))
        ]
    }


def find_profile_audit():
    matches = []

    for p in sorted(T.glob('stage18*.json')):
        if p.stat().st_size > 2000000:
            continue

        try:
            d = jsonread(p)
        except (ValueError, UnicodeError):
            continue

        if (
            isinstance(d, dict)
            and isinstance(d.get('profiles'), dict)
            and isinstance(d.get('soc_grid'), list)
            and isinstance(d.get('dwell_minutes_grid'), list)
        ):
            profiles = {
                k: v for k, v in d['profiles'].items()
                if k in ('scenario_M', 'scenario_H')
            }

            matches.append({
                'path': str(p.relative_to(ROOT)),
                'sha256': sha(p),
                'status': d.get('status'),
                'profiles': profiles,
                'soc_grid': d['soc_grid'],
                'dwell_minutes_grid': d['dwell_minutes_grid']
            })

    return matches


def sha_literals(obj):
    if isinstance(obj, dict):
        for v in obj.values():
            yield from sha_literals(v)

    elif isinstance(obj, list):
        for v in obj:
            yield from sha_literals(v)

    elif isinstance(obj, str) and re.fullmatch(
        r'[0-9a-fA-F]{64}', obj
    ):
        yield obj.lower()


def stage18m_lineage(event_sha):
    candidates = []

    for p in sorted(T.glob('stage18m*.json')):
        if p.stat().st_size > 2000000:
            continue

        try:
            d = jsonread(p)
        except (ValueError, UnicodeError):
            continue

        candidates.append({
            'path': str(p.relative_to(ROOT)),
            'sha256': sha(p),
            'references_event_csv_sha256':
                event_sha in set(sha_literals(d)),
            'status': d.get('status'),
            'output_csv_like_fields': {
                k: v for k, v in d.items()
                if isinstance(v, str) and (
                    'csv' in k.lower() or 'output' in k.lower()
                )
            }
        })

    return candidates


def source_blocks(p):
    lines = p.read_text(encoding='utf-8').splitlines()

    blocks = {
        'event_record_join_and_filters': (437, 480),
        'per_event_energy_and_feasibility': (625, 809),
        'result_aggregation_and_old_replay_checks': (809, 902),
    }

    return {
        name: [
            {'line': n, 'code': lines[n - 1]}
            for n in range(start, min(end, len(lines)) + 1)
        ]
        for name, (start, end) in blocks.items()
    }


def write_new_or_identical(p, data):
    if p.exists():
        require(
            p.read_bytes() == data,
            'REFUSE_NONIDENTICAL_EXISTING_OUTPUT'
        )
        return 'IDENTICAL_REUSED'

    tmp = p.with_name(p.name + '.tmp')
    require(not tmp.exists(), 'PREEXISTING_TEMP_FILE')

    try:
        tmp.write_bytes(data)
        os.replace(tmp, p)
    finally:
        if tmp.exists():
            tmp.unlink()

    return 'CREATED'


def main():
    print(
        '========== FROMNCHARGE STAGE 0.19K ==========',
        flush=True
    )

    checked(J, EXPECTED_J)
    checked(R18, EXPECTED_R18)
    checked(ENGINE, EXPECTED_ENGINE)

    j = jsonread(J)
    r18 = jsonread(R18)

    require(
        j['status'] ==
        'REAL_MISSION_REPLAY_SOURCE_CONTRACT_INVENTORIED',
        'STAGE19J_STATUS_CHANGED'
    )

    require(
        j['source18r_audit_sha256'] == sha(R18),
        '19J_TO_18R_LINEAGE_CHANGED'
    )

    require(
        j['source18r_engine_sha256'] == sha(ENGINE),
        '19J_TO_18R_ENGINE_CHANGED'
    )

    checked(SUMMARY, r18['summary_sha256'])

    events = csvscan(
        checked(EVENTS),
        max_rows=300000
    )

    summary = csvscan(
        SUMMARY,
        required={
            'road_mask_id',
            'site_mask_id',
            'temporal_split',
            'events',
            'profile',
            'initial_soc_fraction',
            'scene_dwell_min'
        },
        max_rows=20000
    )

    require(
        summary['rows'] == 8568,
        '18R_SUMMARY_ROWS_CHANGED'
    )

    profiles = find_profile_audit()
    lineage = stage18m_lineage(events['sha256'])
    code = source_blocks(ENGINE)

    print(
        'EVENT_SOURCE:', events['path'],
        'SHA256:', events['sha256'],
        flush=True
    )

    print(
        'EVENT_ROW_COUNT:', events['rows'],
        flush=True
    )

    print(
        'EVENT_COLUMNS:',
        json.dumps(events['columns']),
        flush=True
    )

    for r in events['first_two_rows']:
        print(
            'EVENT_ROW_SAMPLE:',
            json.dumps(r, ensure_ascii=False),
            flush=True
        )

    print(
        'EVENT_MASK_COMBINATIONS:',
        events['mask_combinations'],
        flush=True
    )

    print(
        'EVENT_ROWS_PER_MASK_PATTERN:',
        json.dumps(events['per_mask_row_counts']),
        flush=True
    )

    print(
        'EVENT_TEMPORAL_SPLITS:',
        json.dumps(events['temporal_split_counts']),
        flush=True
    )

    print(
        'EVENT_DUPLICATE_MASK_INCIDENT_KEYS:',
        events['duplicate_mask_incident_keys'],
        flush=True
    )

    print(
        'SUMMARY_SPLIT_ROWS:',
        json.dumps(summary['temporal_split_counts']),
        flush=True
    )

    print(
        'PROFILE_AUDIT_CANDIDATES:',
        json.dumps(profiles, ensure_ascii=False),
        flush=True
    )

    print(
        '18M_AUDIT_LINEAGE_CANDIDATES:',
        json.dumps(lineage, ensure_ascii=False),
        flush=True
    )

    print(
        'ENERGY_AND_ROUTE_FIELD_CANDIDATES:',
        json.dumps(events['field_candidates_for_energy_and_routing']),
        flush=True
    )

    for label, block in code.items():
        print(
            '========== ORIGINAL_18R_SECTION:',
            label, '==========',
            flush=True
        )

        for x in block:
            print(
                f"ENGINE_L{x['line']:04d}: {x['code']}",
                flush=True
            )

    result = {
        'stage': '0.19K',
        'status':
            'EVENT_LEVEL_FIXED_POLICY_ENERGY_REPLAY_CONTRACT_EXTRACTED',
        'stage19j_sha256': sha(J),
        'stage18r_audit_sha256': sha(R18),
        'stage18r_engine_sha256': sha(ENGINE),
        'event_source': events,
        'summary_source': summary,
        'vehicle_physics_audit_candidates': profiles,
        'stage18m_lineage_candidates': lineage,
        'original_engine_decision_source_blocks': code,
        'no_assumption_that_all_masks_are_independent_events': True,
        'split_policy':
            'PRIMARY_HOLDOUT; TRAIN_AND_ALL_FOR_QC_ONLY',
        'measured_charging_is_external_EPFL_not_observed_seattle_service':
            True,
        'mission_level_false_safe_computed': False,
        'old_results_modified': False,
        'raw_data_modified': False,
        'manuscript_modified': False
    }

    saved = write_new_or_identical(
        OUT,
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
        '========== FINAL STAGE 0.19K ==========',
        flush=True
    )

    print(
        'STATUS:', result['status'],
        flush=True
    )

    print(
        'AUDIT:', saved,
        'SHA256:', sha(OUT),
        flush=True
    )

    print('MISSION_LEVEL_FALSE_SAFE_COMPUTED: NO')
    print('SOURCE_DATA_MODIFIED: NO')
    print('PREVIOUS_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========')


if __name__ == '__main__':
    main()
