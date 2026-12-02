#!/usr/bin/env python3
"""FromNCharge Stage 0.20C.

Verify modelled charger-site identities in 14B assignments
against 14C paired one-port/two-port mission outcomes.

This is an association audit, not a frozen-assignment
causal experiment. Previous sources remain unchanged.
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
B20 = T / 'stage20b_london_assignment_switch_audit.json'
A14 = T / 'stage14c_energy_capacity_coupling_audit.json'
B14 = T / 'stage14b_london_capacity_audit.json'
ENGINE = ROOT / 'src/simulation/stage14c_energy_capacity.py'

OUT = T / 'stage20c_london_site_identity_mechanism_audit.json'
DETAIL = T / 'stage20c_london_adverse_site_switches.csv'
MASKS = T / 'stage20c_london_structural_mask_changes.csv'

LOCK_A20 = (
    '938bed912353724f7b07f70b022839c735fa669615f646c6b9e4e03e5592fe46'
)
LOCK_B20 = (
    '7bfebfac10fe4c6ddba0728415e4f14d97c7f8a1fc37cd25aea4a4e6272d94df'
)
LOCK_A14 = (
    'd9f0392e4135d793461d13fddbd0d5fc5ea29a7ad4f42a0528ae0edd3d7c253d'
)
LOCK_ENGINE = (
    '0769ce92b2b7be6f7e5215cadf6dbf5b254137e353e42aaf18a53d41c4a24359'
)


def need(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(
            lambda: f.read(1048576), b''
        ):
            h.update(block)
    return h.hexdigest()


def locked(path, expected=None):
    p = Path(path).resolve()
    need(
        p.is_relative_to(ROOT)
        and p.is_file()
        and not p.is_symlink(),
        'MISSING_OR_UNSAFE: ' + str(p)
    )
    if expected:
        need(
            sha(p) == expected,
            'SOURCE_SHA_MISMATCH: ' + str(p)
        )
    return p


def readcsv(path, required, maximum):
    with path.open(
        newline='',
        encoding='utf-8-sig'
    ) as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames or []

        need(
            fields
            and len(fields) == len(set(fields))
            and set(required) <= set(fields),
            'CSV_FIELDS_CHANGED: '
            + str(path)
            + ' ACTUAL: '
            + repr(fields)
        )

        data = []
        for row in reader:
            need(
                None not in row
                and None not in row.values(),
                'MALFORMED_CSV: ' + str(path)
            )
            data.append(row)
            need(
                len(data) <= maximum,
                'CSV_EXCEEDS_EXPECTED_LIMIT'
            )

    return fields, data


def finite(s):
    x = float(s)
    need(math.isfinite(x), 'NONFINITE_VALUE')
    return x


def integer(s):
    x = finite(s)
    need(x == int(x), 'NONINTEGER_FIELD')
    return int(x)


def structural_key(row):
    return (
        row['loss_unit'].strip(),
        round(finite(row['loss_fraction']), 9),
        integer(row['replicate'])
    )


def csv_bytes(records):
    need(records, 'EMPTY_RESULTS')
    buffer = io.StringIO(newline='')
    writer = csv.DictWriter(
        buffer,
        fieldnames=list(records[0]),
        lineterminator='\n'
    )
    writer.writeheader()
    writer.writerows(records)
    return buffer.getvalue().encode('utf-8')


def save_once(path, content):
    if path.exists():
        need(
            path.read_bytes() == content,
            'REFUSE_DIFFERENT_EXISTING_OUTPUT: '
            + str(path)
        )
        return 'IDENTICAL_REUSED'

    tmp = path.with_name(path.name + '.tmp')
    need(not tmp.exists(), 'TEMP_FILE_EXISTS')

    try:
        tmp.write_bytes(content)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
    return 'CREATED'


def main():
    print(
        '========== FROMNCHARGE STAGE 0.20C ==========',
        flush=True
    )

    for path, expected in (
        (A20, LOCK_A20),
        (B20, LOCK_B20),
        (A14, LOCK_A14),
        (ENGINE, LOCK_ENGINE)
    ):
        locked(path, expected)

    a20 = json.loads(
        A20.read_text(encoding='utf-8')
    )
    b20 = json.loads(
        B20.read_text(encoding='utf-8')
    )
    a14 = json.loads(
        A14.read_text(encoding='utf-8')
    )

    need(
        a20['status'] ==
        'LONDON_24192_PORT_PAIRS_AND_184_ADVERSE_CONTRASTS_DECOMPOSED',
        'STAGE20A_CHANGED'
    )

    need(
        b20['status'] ==
        'LONDON_184_ADVERSE_PORT_CONTRASTS_STATION_MEMBERSHIP_AND_WAITS_AUDITED_SITE_UNRESOLVED',
        'STAGE20B_CHANGED'
    )

    need(
        b20['source20a_sha256'] == sha(A20)
        and a20['source14c_audit_sha256'] == sha(A14),
        'AUDIT_LINEAGE_CHANGED'
    )

    locked(
        B14,
        a14['stage14b_audit_sha256']
    )

    b14 = json.loads(
        B14.read_text(encoding='utf-8')
    )

    original = locked(
        ROOT / a14['output_csv'],
        a14['output_sha256']
    )

    assignments = locked(
        ROOT / b14['assignment_csv'],
        b14['assignment_csv_sha256']
    )

    need(
        sha(assignments) ==
        b20['source14b_assignment_csv_sha256'],
        '20B_ASSIGNMENT_HASH_CHANGED'
    )

    source_text = ENGINE.read_text(
        encoding='utf-8'
    )

    need(
        'site_position' in source_text,
        '14C_ENGINE_DOES_NOT_USE_SITE_POSITION'
    )

    keys = a20['matching_condition_columns']

    _, assignment_rows = readcsv(
        assignments,
        (
            'loss_unit',
            'loss_fraction',
            'replicate',
            'assumed_ports_per_proxy',
            'station_name',
            'assigned',
            'site_position',
            'queue_wait_min',
            'service_finish_min'
        ),
        200000
    )

    _, source_rows = readcsv(
        original,
        list(keys) + [
            'ports_per_proxy_assumed',
            'assigned_stations_from_14b',
            'service_constrained_feasible_pairs',
            'mission_pair_gain_count'
        ],
        50000
    )

    need(
        len(assignment_rows) == 16968
        and len(source_rows) == 48384,
        'SOURCE_ROW_COUNTS_CHANGED'
    )

    # Store one station assignment per infrastructure
    # mask and assumed port count.
    assignments_by_mask = defaultdict(dict)

    for row in assignment_rows:
        port = integer(
            row['assumed_ports_per_proxy']
        )

        need(
            port in (1, 2),
            'INVALID_PORT_COUNT'
        )

        mask = structural_key(row) + (port,)
        station = row['station_name'].strip()

        need(
            station
            and station not in assignments_by_mask[mask],
            'DUPLICATE_STATION_ASSIGNMENT'
        )

        assigned = integer(row['assigned'])
        need(
            assigned in (0, 1),
            'NONBINARY_ASSIGNED'
        )

        if assigned:
            site = integer(row['site_position'])
            need(
                0 <= site < 357,
                'INVALID_MODEL_SITE_POSITION'
            )

            wait = finite(row['queue_wait_min'])
            finish = finite(row['service_finish_min'])

            need(
                wait >= 0 and finish >= 0,
                'NEGATIVE_SERVICE_TIME'
            )
        else:
            site = None
            wait = None
            finish = None

        assignments_by_mask[mask][station] = (
            assigned, site, wait, finish
        )

    need(
        len(assignments_by_mask) == 168
        and all(
            len(group) == 101
            for group in assignments_by_mask.values()
        ),
        '84_MASKS_X_2_PORTS_X_101_STATIONS_CHANGED'
    )

    structural = {}

    for mask in sorted({
        key[:-1]
        for key in assignments_by_mask
    }):
        one = assignments_by_mask[mask + (1,)]
        two = assignments_by_mask[mask + (2,)]

        need(
            set(one) == set(two),
            'STATION_SET_CHANGED_WITHIN_MASK'
        )

        gained = []
        lost = []
        switched = []
        wait_up = []
        wait_down = []
        finish_up = []
        finish_down = []

        for station in sorted(one):
            a = one[station]
            b = two[station]

            if not a[0] and b[0]:
                gained.append(station)

            elif a[0] and not b[0]:
                lost.append(station)

            elif a[0] and b[0]:
                if a[1] != b[1]:
                    switched.append(station)

                if b[2] > a[2] + 1e-6:
                    wait_up.append(station)
                elif b[2] < a[2] - 1e-6:
                    wait_down.append(station)

                if b[3] > a[3] + 1e-6:
                    finish_up.append(station)
                elif b[3] < a[3] - 1e-6:
                    finish_down.append(station)

        if gained or lost:
            category = 'station_membership_changed'
        elif switched:
            category = 'charger_site_switched_same_membership'
        elif (
            wait_up or wait_down
            or finish_up or finish_down
        ):
            category = 'same_sites_service_timing_changed'
        else:
            category = 'same_sites_service_timing_unchanged'

        structural[mask] = {
            'category': category,
            'assigned_one': sum(
                x[0] for x in one.values()
            ),
            'assigned_two': sum(
                x[0] for x in two.values()
            ),
            'gained': gained,
            'lost': lost,
            'switched': switched,
            'wait_up': wait_up,
            'wait_down': wait_down,
            'finish_up': finish_up,
            'finish_down': finish_down
        }

    need(
        len(structural) == 84,
        'STRUCTURAL_MASK_COUNT_CHANGED'
    )

    # Reconstruct the original 24,192 port pairs.
    pairs = defaultdict(dict)

    for row in source_rows:
        key = tuple(
            row[c] for c in keys
        )
        port = integer(
            row['ports_per_proxy_assumed']
        )

        need(
            port in (1, 2)
            and port not in pairs[key],
            'DUPLICATE_PAIR_CONDITION'
        )

        pairs[key][port] = row

    need(
        len(pairs) == 24192
        and all(
            set(p) == {1, 2}
            for p in pairs.values()
        ),
        'PORT_PAIR_REPLAY_FAILED'
    )

    sign_counts = Counter()
    category_counts = Counter()
    by_category = defaultdict(Counter)
    adverse_presence = Counter()
    adverse_masks = Counter()
    details = []
    deltas = []

    for _, pair in sorted(pairs.items()):
        one, two = pair[1], pair[2]
        mask = structural_key(one)

        need(
            mask == structural_key(two)
            and mask in structural,
            'UNMATCHED_INFRASTRUCTURE_MASK'
        )

        info = structural[mask]

        need(
            info['assigned_one'] ==
            integer(one['assigned_stations_from_14b'])
            and info['assigned_two'] ==
            integer(two['assigned_stations_from_14b']),
            '14B_14C_ASSIGNMENT_COUNTS_DIFFER'
        )

        delta = (
            integer(
                two['service_constrained_feasible_pairs']
            )
            - integer(
                one['service_constrained_feasible_pairs']
            )
        )

        gain_delta = (
            integer(two['mission_pair_gain_count'])
            - integer(one['mission_pair_gain_count'])
        )

        need(
            delta == gain_delta,
            'SERVICE_GAIN_DECOMPOSITION_CHANGED'
        )

        sign = (
            'worsen' if delta < 0
            else 'improve' if delta > 0
            else 'equal'
        )

        sign_counts[sign] += 1
        category_counts[info['category']] += 1
        by_category[info['category']][sign] += 1

        if sign != 'worsen':
            continue

        deltas.append(delta)
        adverse_masks[mask] += 1

        for kind in (
            'gained',
            'lost',
            'switched',
            'wait_up',
            'wait_down',
            'finish_up',
            'finish_down'
        ):
            adverse_presence[kind] += bool(
                info[kind]
            )

        record = {
            c: one[c]
            for c in keys
        }

        record.update({
            'service_completed_pairs_port1':
                one['service_constrained_feasible_pairs'],
            'service_completed_pairs_port2':
                two['service_constrained_feasible_pairs'],
            'delta_service_completed_two_minus_one':
                delta,
            'assignment_change_category':
                info['category'],
            'newly_assigned_station_count':
                len(info['gained']),
            'stations_losing_assignment_count':
                len(info['lost']),
            'same_station_new_site_count':
                len(info['switched']),
            'queue_wait_increase_station_count':
                len(info['wait_up']),
            'queue_wait_decrease_station_count':
                len(info['wait_down']),
            'service_finish_increase_station_count':
                len(info['finish_up']),
            'service_finish_decrease_station_count':
                len(info['finish_down']),
            'example_site_switched_stations':
                '|'.join(info['switched'][:5]),
            'example_newly_assigned_stations':
                '|'.join(info['gained'][:5]),
            'frozen_assignment_outcome_computed':
                'NO'
        })

        details.append(record)

    need(
        sign_counts == {
            'improve': 5047,
            'equal': 18961,
            'worsen': 184
        }
        and len(details) == 184
        and len(adverse_masks) == 16,
        '20A_20B_COUNTS_NOT_REPRODUCED'
    )

    need(
        sum(category_counts.values()) == 24192
        and sum(
            v['worsen']
            for v in by_category.values()
        ) == 184,
        'GROUP_DENOMINATORS_INVALID'
    )

    mask_records = []

    for mask, info in sorted(
        structural.items()
    ):
        mask_records.append({
            'loss_unit': mask[0],
            'loss_fraction': mask[1],
            'replicate': mask[2],
            'assigned_stations_port1':
                info['assigned_one'],
            'assigned_stations_port2':
                info['assigned_two'],
            'assignment_category':
                info['category'],
            'newly_assigned_stations':
                len(info['gained']),
            'stations_losing_assignment':
                len(info['lost']),
            'stations_changing_charger_site':
                len(info['switched']),
            'stations_wait_increased':
                len(info['wait_up']),
            'stations_wait_decreased':
                len(info['wait_down']),
            'stations_service_finish_increased':
                len(info['finish_up']),
            'stations_service_finish_decreased':
                len(info['finish_down']),
            'adverse_repeated_14c_configurations':
                adverse_masks[mask]
        })

    # Preserve the original model equations for
    # the subsequent frozen-assignment experiment.
    lines = source_text.splitlines()

    ranges = (
        (174, 264),
        (365, 740)
    )

    physics = [
        {
            'line': i + 1,
            'code': line
        }
        for i, line in enumerate(lines)
        if any(
            lo <= i + 1 <= hi
            for lo, hi in ranges
        )
    ]

    print(
        'SITE_IDENTITY_SOURCE_FIELD: site_position',
        flush=True
    )
    print(
        'SOURCE_ASSIGNMENT_ROWS:',
        len(assignment_rows),
        flush=True
    )
    print(
        'STRUCTURAL_MASKS:',
        len(structural),
        flush=True
    )
    print(
        'REPLAYED_14C_PORT_PAIRS:',
        len(pairs),
        flush=True
    )

    print(
        'REPLAYED_SIGN_COUNTS:',
        json.dumps(
            dict(sign_counts),
            sort_keys=True
        ),
        flush=True
    )

    print(
        'SITE_IDENTITY_CATEGORIES_ALL_PAIRS:',
        json.dumps(
            dict(category_counts),
            sort_keys=True
        ),
        flush=True
    )

    print(
        'OUTCOME_BY_VERIFIED_SITE_CATEGORY:',
        json.dumps(
            {
                k: dict(v)
                for k, v
                in sorted(by_category.items())
            },
            sort_keys=True
        ),
        flush=True
    )

    print(
        'ADVERSE_184_CHANGE_PRESENCE:',
        json.dumps(
            dict(adverse_presence),
            sort_keys=True
        ),
        flush=True
    )

    print(
        'ADVERSE_DISTINCT_STRUCTURAL_MASKS:',
        len(adverse_masks),
        flush=True
    )

    print(
        'ADVERSE_TWO_MINUS_ONE_RANGE:',
        min(deltas),
        max(deltas),
        flush=True
    )

    for record in details[:8]:
        print(
            'ADVERSE_VERIFIED_SITE_CASE:',
            json.dumps(
                record,
                sort_keys=True
            ),
            flush=True
        )

    print(
        'ORIGINAL_14C_PHYSICS_EXCERPT_LINES:',
        len(physics),
        flush=True
    )

    for item in physics:
        line = item['line']

        if (
            196 <= line <= 235
            or 420 <= line <= 465
            or 510 <= line <= 550
            or 590 <= line <= 645
        ):
            print(
                'ORIGINAL_14C_L%04d:' % line,
                item['code'],
                flush=True
            )

    detail_status = save_once(
        DETAIL,
        csv_bytes(details)
    )

    mask_status = save_once(
        MASKS,
        csv_bytes(mask_records)
    )

    result = {
        'stage': '0.20C',
        'status':
            'LONDON_84_MASK_357_SITE_POSITION_AND_184_ADVERSE_PAIRS_IDENTITY_AUDITED',
        'source20a_sha256': sha(A20),
        'source20b_sha256': sha(B20),
        'source14b_assignment_sha256':
            sha(assignments),
        'source14c_output_sha256':
            sha(original),
        'source14c_engine_sha256':
            sha(ENGINE),
        'site_identity_column':
            'site_position',
        'site_position_semantics':
            'modelled site index, not observed live charger ID',
        'assignment_rows':
            len(assignment_rows),
        'structural_mask_count':
            len(structural),
        'paired_14c_scenarios':
            len(pairs),
        'sign_counts':
            dict(sign_counts),
        'all_pair_site_categories':
            dict(category_counts),
        'outcome_by_site_category': {
            k: dict(v)
            for k, v in sorted(by_category.items())
        },
        'adverse_change_presence':
            dict(adverse_presence),
        'adverse_distinct_structural_masks':
            len(adverse_masks),
        'adverse_service_feasible_delta_min':
            min(deltas),
        'adverse_service_feasible_delta_max':
            max(deltas),
        'adverse_detail_csv':
            str(DETAIL.relative_to(ROOT)),
        'adverse_detail_csv_sha256':
            sha(DETAIL),
        'structural_mask_csv':
            str(MASKS.relative_to(ROOT)),
        'structural_mask_csv_sha256':
            sha(MASKS),
        'engine_source_excerpt':
            physics,
        'frozen_assignment_outcome_computed':
            False,
        'inference_from_correlational_change_only':
            True,
        'old_results_modified':
            False,
        'raw_data_modified':
            False,
        'manuscript_modified':
            False
    }

    audit_status = save_once(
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
        '========== FINAL STAGE 0.20C ==========',
        flush=True
    )

    print(
        'STATUS:',
        result['status']
    )
    print(
        'SITE_CHANGE_CSV:',
        detail_status,
        'SHA256:', sha(DETAIL)
    )
    print(
        'MASK_CHANGE_CSV:',
        mask_status,
        'SHA256:', sha(MASKS)
    )
    print(
        'AUDIT:',
        audit_status,
        'SHA256:', sha(OUT)
    )
    print(
        'FROZEN_ASSIGNMENT_COUNTERFACTUAL_COMPLETE: NO'
    )
    print('RAW_DATA_MODIFIED: NO')
    print('PREVIOUS_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
