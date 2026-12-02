#!/usr/bin/env python3
"""FromNCharge 0.20B: compare 14B assignments and 14C port outcomes.

The original 14B assignment matrix may have no cohort field.
Compare infrastructure masks independently from 14C event cohorts.
No frozen-assignment causal claim. Original data unchanged.
"""
import csv
import hashlib
import io
import json
import math
import os
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge').resolve()
T = ROOT / 'results/tables'

A20 = T / 'stage20a_london_one_vs_two_port_pair_audit.json'
A14 = T / 'stage14c_energy_capacity_coupling_audit.json'
B14 = T / 'stage14b_london_capacity_audit.json'
ENGINE = ROOT / 'src/simulation/stage14c_energy_capacity.py'

OUT = T / 'stage20b_london_assignment_switch_audit.json'
DETAIL = T / 'stage20b_london_adverse_assignment_switches.csv'

LOCK_A20 = (
    '938bed912353724f7b07f70b022839c735fa669615f646c6b9e4e03e5592fe46'
)
LOCK_A14 = (
    'd9f0392e4135d793461d13fddbd0d5fc5ea29a7ad4f42a0528ae0edd3d7c253d'
)
LOCK_ENGINE = (
    '0769ce92b2b7be6f7e5215cadf6dbf5b254137e353e42aaf18a53d41c4a24359'
)

SITE_ALIASES = (
    'charger_road_node_osm_id',
    'assigned_charger_road_node_osm_id',
    'assigned_site_road_node_osm_id',
    'charger_site_osm_node_id',
    'site_road_node_osm_id',
    'charger_site_osm_id',
    'assigned_site_id',
    'assigned_site_proxy_id',
    'charger_site_id',
    'charger_site_proxy',
    'charger_site_index',
    'site_proxy_index',
    'site_proxy_id',
    'site_proxy_number',
    'site_id'
)


def need(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(
            lambda: f.read(1048576), b''
        ):
            h.update(chunk)
    return h.hexdigest()


def checked(path, expected):
    p = (ROOT / path).resolve()
    need(
        p.is_relative_to(ROOT)
        and p.is_file()
        and not p.is_symlink(),
        'MISSING_OR_UNSAFE_SOURCE: ' + str(p)
    )
    need(
        sha(p) == expected,
        'SOURCE_SHA_CHANGED: ' + str(p)
    )
    return p


def load(path, expected, maxrows):
    with path.open(
        newline='',
        encoding='utf-8-sig'
    ) as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames or []

        need(
            fields
            and len(fields) == len(set(fields))
            and set(expected) <= set(fields),
            'SOURCE_SCHEMA_CHANGED: '
            + str(path)
            + '\nACTUAL_COLUMNS: '
            + repr(fields)
        )

        records = []

        for row in reader:
            need(
                None not in row
                and None not in row.values(),
                'MALFORMED_SOURCE_CSV: ' + str(path)
            )
            records.append(row)
            need(
                len(records) <= maxrows,
                'CSV_ROW_SAFETY_LIMIT'
            )

    return fields, records


def num(value):
    x = float(value)
    need(math.isfinite(x), 'NONFINITE_NUMBER')
    return x


def intfield(value):
    x = num(value)
    need(x == int(x), 'NONINTEGER_FIELD')
    return int(x)


def save_once(path, data):
    if path.exists():
        need(
            path.read_bytes() == data,
            'REFUSE_NONIDENTICAL_EXISTING_OUTPUT: '
            + str(path)
        )
        return 'IDENTICAL_REUSED'

    tmp = path.with_name(path.name + '.tmp')
    need(not tmp.exists(), 'TEMP_FILE_EXISTS')

    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()

    return 'CREATED'


def to_csv(records):
    need(records, 'EMPTY_RESULTS')

    buf = io.StringIO(newline='')
    writer = csv.DictWriter(
        buf,
        fieldnames=list(records[0]),
        lineterminator='\n'
    )
    writer.writeheader()
    writer.writerows(records)
    return buf.getvalue().encode('utf-8')


def main():
    print(
        '========== FROMNCHARGE STAGE 0.20B FIXED ==========',
        flush=True
    )

    checked(A20, LOCK_A20)
    checked(A14, LOCK_A14)
    checked(ENGINE, LOCK_ENGINE)

    a20 = json.loads(
        A20.read_text(encoding='utf-8')
    )
    a14 = json.loads(
        A14.read_text(encoding='utf-8')
    )

    need(
        a20['status'] ==
        'LONDON_24192_PORT_PAIRS_AND_184_ADVERSE_CONTRASTS_DECOMPOSED'
        and a20['verified_pairs'] == 24192
        and a20['adverse_pairs'] == 184,
        '20A_SCIENTIFIC_CONTRACT_CHANGED'
    )

    need(
        a20['source14c_audit_sha256'] == sha(A14),
        '20A_TO_14C_LINEAGE_CHANGED'
    )

    need(
        a14['status'] ==
        'OPTIONAL_PRE_EVENT_ENERGY_CAPACITY_COUPLING_COMPLETED',
        '14C_STATUS_CHANGED'
    )

    checked(
        B14,
        a14['stage14b_audit_sha256']
    )

    b14 = json.loads(
        B14.read_text(encoding='utf-8')
    )

    need(
        b14['status'] ==
        'SIMULTANEOUS_SITE_CAPACITY_STRESS_COMPLETED',
        '14B_STATUS_CHANGED'
    )

    original = checked(
        a14['output_csv'],
        a14['output_sha256']
    )

    assignment_file = checked(
        b14['assignment_csv'],
        b14['assignment_csv_sha256']
    )

    _, source_rows = load(
        original,
        a20['matching_condition_columns'] + [
            'ports_per_proxy_assumed',
            'assigned_stations_from_14b',
            'service_constrained_feasible_pairs',
            'mission_pair_gain_count'
        ],
        50000
    )

    fields, assignment_rows = load(
        assignment_file,
        (),
        500000
    )

    print(
        '14B_ASSIGNMENT_COLUMNS:',
        json.dumps(fields, ensure_ascii=False),
        flush=True
    )

    print(
        '14B_ASSIGNMENT_ROWS:',
        len(assignment_rows),
        flush=True
    )

    for row in assignment_rows[:2]:
        print(
            '14B_ASSIGNMENT_SAMPLE:',
            json.dumps(row, ensure_ascii=False),
            flush=True
        )

    required = (
        'loss_unit',
        'loss_fraction',
        'replicate',
        'assumed_ports_per_proxy',
        'station_name',
        'assigned',
        'queue_wait_min'
    )

    need(
        set(required) <= set(fields),
        '14B_REQUIRED_FIELDS_MISSING; '
        'SEE_PRINTED_ACTUAL_COLUMNS'
    )

    # Cohort belongs to the incident population unless
    # the original assignment file itself contains it.
    has_cohort = 'cohort' in fields

    print(
        '14B_COHORT_KEY_PRESENT:',
        'YES' if has_cohort else 'NO',
        flush=True
    )

    candidates = [
        c for c in SITE_ALIASES
        if c in fields
    ]

    site_col = (
        candidates[0]
        if len(candidates) == 1
        else None
    )

    print(
        'SITE_IDENTITY_CANDIDATES:',
        json.dumps(candidates),
        flush=True
    )

    print(
        'SITE_IDENTITY_VERIFIED_COLUMN:',
        site_col or 'UNRESOLVED',
        flush=True
    )

    def mask(row):
        base = (
            row['loss_unit'].strip(),
            round(num(row['loss_fraction']), 9),
            intfield(row['replicate'])
        )
        return (
            (row['cohort'],) + base
            if has_cohort
            else base
        )

    assignments = defaultdict(dict)

    for row in assignment_rows:
        key = mask(row) + (
            intfield(row['assumed_ports_per_proxy']),
        )

        need(
            key[-1] in (1, 2),
            'INVALID_PORT_COUNT'
        )

        station = row['station_name'].strip()

        need(
            station
            and station not in assignments[key],
            'DUPLICATE_STATION_ASSIGNMENT'
        )

        served = intfield(row['assigned'])

        need(
            served in (0, 1),
            'INVALID_ASSIGNED_FLAG'
        )

        wait = (
            num(row['queue_wait_min'])
            if served
            else 0.0
        )

        need(
            wait >= 0,
            'INVALID_QUEUE_WAIT'
        )

        site = (
            row[site_col].strip()
            if served and site_col
            else None
        )

        if served and site_col:
            need(
                bool(site),
                'ASSIGNED_STATION_MISSING_SITE'
            )

        assignments[key][station] = (
            served, site, wait
        )

    need(
        assignments
        and all(
            len(group) == 101
            for group in assignments.values()
        ),
        '14B_101_STATION_GRID_CHANGED'
    )

    # Reproduce the previously validated 24,192 pairs.
    fixed = a20['matching_condition_columns']
    pairs = defaultdict(dict)

    for row in source_rows:
        key = tuple(row[c] for c in fixed)
        port = intfield(
            row['ports_per_proxy_assumed']
        )

        need(
            port in (1, 2)
            and port not in pairs[key],
            'DUPLICATE_14C_PAIR'
        )

        pairs[key][port] = row

    need(
        len(pairs) == 24192
        and all(
            set(v) == {1, 2}
            for v in pairs.values()
        ),
        '20A_24192_PAIRS_NOT_REPRODUCED'
    )

    structures = {}
    signs = Counter()
    categories = Counter()
    by_category = defaultdict(Counter)
    adverse = []
    adverse_structures = Counter()
    change_types = Counter()

    for _, pair in sorted(pairs.items()):
        one, two = pair[1], pair[2]
        mk = mask(one)

        need(
            mk == mask(two),
            'DIFFERENT_INFRASTRUCTURE_MASKS'
        )

        if mk not in structures:
            mk1 = mk + (1,)
            mk2 = mk + (2,)

            need(
                mk1 in assignments
                and mk2 in assignments,
                '14B_MASK_NOT_LINKED: ' + repr(mk)
            )

            a = assignments[mk1]
            b = assignments[mk2]

            need(
                set(a) == set(b),
                'STATION_NAMES_DIFFER'
            )

            gained = []
            lost = []
            switched = []
            waiting_up = []
            waiting_down = []

            for station in sorted(a):
                before = a[station]
                after = b[station]

                if not before[0] and after[0]:
                    gained.append(station)

                elif before[0] and not after[0]:
                    lost.append(station)

                elif before[0] and after[0]:
                    if (
                        site_col
                        and before[1] != after[1]
                    ):
                        switched.append(station)

                    if after[2] > before[2] + 1e-6:
                        waiting_up.append(station)

                    elif after[2] < before[2] - 1e-6:
                        waiting_down.append(station)

            if gained or lost or switched:
                category = (
                    'membership_or_charger_site_changed'
                )
            elif waiting_up or waiting_down:
                category = (
                    'same_sites_wait_changed'
                    if site_col
                    else
                    'same_membership_wait_changed_site_unresolved'
                )
            else:
                category = (
                    'same_sites_same_wait'
                    if site_col
                    else
                    'same_membership_same_wait_site_unresolved'
                )

            structures[mk] = {
                'category': category,
                'count1': sum(
                    x[0] for x in a.values()
                ),
                'count2': sum(
                    x[0] for x in b.values()
                ),
                'gained': gained,
                'lost': lost,
                'switched': switched,
                'wait_up': waiting_up,
                'wait_down': waiting_down
            }

        info = structures[mk]

        need(
            info['count1'] ==
            intfield(one['assigned_stations_from_14b'])
            and info['count2'] ==
            intfield(two['assigned_stations_from_14b']),
            '14B_14C_ASSIGNMENT_COUNTS_MISMATCH'
        )

        service_delta = (
            intfield(
                two['service_constrained_feasible_pairs']
            )
            - intfield(
                one['service_constrained_feasible_pairs']
            )
        )

        gain_delta = (
            intfield(two['mission_pair_gain_count'])
            - intfield(one['mission_pair_gain_count'])
        )

        need(
            service_delta == gain_delta,
            'SERVICE_GAIN_CONTRAST_CHANGED'
        )

        sign = (
            'improve' if service_delta > 0
            else 'worsen' if service_delta < 0
            else 'equal'
        )

        signs[sign] += 1
        categories[info['category']] += 1
        by_category[info['category']][sign] += 1

        if sign != 'worsen':
            continue

        adverse_structures[mk] += 1

        for name in (
            'gained',
            'lost',
            'switched',
            'wait_up',
            'wait_down'
        ):
            change_types[
                'adverse_with_' + name
            ] += bool(info[name])

        record = {
            c: one[c]
            for c in fixed
        }

        record.update({
            'service_feasible_delta_two_minus_one':
                service_delta,
            'one_port_service_feasible':
                one['service_constrained_feasible_pairs'],
            'two_port_service_feasible':
                two['service_constrained_feasible_pairs'],
            'one_port_assigned_stations':
                info['count1'],
            'two_port_assigned_stations':
                info['count2'],
            'assignment_change_category':
                info['category'],
            'newly_assigned_stations':
                len(info['gained']),
            'stations_losing_assignment':
                len(info['lost']),
            'stations_switching_charger_site':
                len(info['switched']) if site_col else '',
            'common_stations_queue_wait_increased':
                len(info['wait_up']),
            'common_stations_queue_wait_decreased':
                len(info['wait_down']),
            'example_switched_stations':
                '|'.join(info['switched'][:4]),
            'example_lost_stations':
                '|'.join(info['lost'][:4]),
            'charger_site_identity_resolved':
                'YES' if site_col else 'NO',
            'frozen_assignment_counterfactual_performed':
                'NO'
        })

        adverse.append(record)

    need(
        signs == {
            'improve': 5047,
            'equal': 18961,
            'worsen': 184
        }
        and len(adverse) == 184,
        '20A_PORT_CONTRASTS_NOT_REPRODUCED'
    )

    need(
        sum(categories.values()) == 24192
        and sum(
            c['worsen']
            for c in by_category.values()
        ) == 184,
        'CATEGORY_DENOMINATOR_ERROR'
    )

    print(
        'STRUCTURAL_MASKS_JOINED:',
        len(structures),
        flush=True
    )

    print(
        'ALL_PAIRS_PORT_CONTRASTS:',
        json.dumps(dict(signs), sort_keys=True),
        flush=True
    )

    print(
        'ALL_24192_ASSIGNMENT_CATEGORIES:',
        json.dumps(dict(categories), sort_keys=True),
        flush=True
    )

    print(
        'OUTCOME_BY_ASSIGNMENT_CATEGORY:',
        json.dumps(
            {
                k: dict(v)
                for k, v in sorted(by_category.items())
            },
            sort_keys=True
        ),
        flush=True
    )

    print(
        'ADVERSE_WITH_STATION_OR_WAIT_CHANGES:',
        json.dumps(
            dict(change_types),
            sort_keys=True
        ),
        flush=True
    )

    print(
        'DISTINCT_ADVERSE_STRUCTURAL_MASKS:',
        len(adverse_structures),
        flush=True
    )

    for record in adverse[:5]:
        print(
            'ADVERSE_ASSIGNMENT_CASE:',
            json.dumps(record, sort_keys=True),
            flush=True
        )

    detail_state = save_once(
        DETAIL,
        to_csv(adverse)
    )

    status = (
        'LONDON_184_ADVERSE_PORT_CONTRASTS_STATION_ASSIGNMENTS_AND_SITES_AUDITED'
        if site_col
        else
        'LONDON_184_ADVERSE_PORT_CONTRASTS_STATION_MEMBERSHIP_AND_WAITS_AUDITED_SITE_UNRESOLVED'
    )

    report = {
        'stage': '0.20B',
        'status': status,
        'source20a_sha256': sha(A20),
        'source14c_audit_sha256': sha(A14),
        'source14b_audit_sha256': sha(B14),
        'source14b_assignment_csv_sha256':
            sha(assignment_file),
        'source14c_output_sha256': sha(original),
        'source14c_engine_sha256': sha(ENGINE),
        'assignment_source_columns': fields,
        'assignment_source_has_cohort':
            has_cohort,
        'candidate_site_columns': candidates,
        'verified_site_column': site_col,
        'assignment_rows': len(assignment_rows),
        'structural_masks_joined': len(structures),
        'paired_port_conditions': len(pairs),
        'port_contrast_sign_counts': dict(signs),
        'all_pair_assignment_categories':
            dict(categories),
        'outcome_by_assignment_category': {
            k: dict(v)
            for k, v in sorted(by_category.items())
        },
        'adverse_change_presence_counts':
            dict(change_types),
        'distinct_adverse_structural_masks':
            len(adverse_structures),
        'adverse_structural_mask_summary': [
            {
                'mask_key': list(k),
                'repeated_adverse_configs': value,
                'assignment_category':
                    structures[k]['category']
            }
            for k, value
            in sorted(adverse_structures.items())
        ],
        'adverse_detail_csv':
            str(DETAIL.relative_to(ROOT)),
        'adverse_detail_sha256':
            sha(DETAIL),
        'site_identity_inference_from_distance':
            False,
        'frozen_assignment_counterfactual_performed':
            False,
        'observational_association_not_causal_decomposition':
            True,
        'source_data_modified': False,
        'old_results_modified': False,
        'manuscript_modified': False
    }

    audit_state = save_once(
        OUT,
        (
            json.dumps(
                report,
                ensure_ascii=False,
                sort_keys=True,
                indent=2
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '========== FINAL STAGE 0.20B FIXED ==========',
        flush=True
    )
    print('STATUS:', status)
    print(
        'ADVERSE_CSV:',
        detail_state,
        'SHA256:', sha(DETAIL)
    )
    print(
        'AUDIT:',
        audit_state,
        'SHA256:', sha(OUT)
    )
    print(
        'FROZEN_ASSIGNMENT_COUNTERFACTUAL_COMPLETE: NO'
    )
    print('RAW_DATA_MODIFIED: NO')
    print('PREVIOUS_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========', flush=True)


if __name__ == '__main__':
    main()
