#!/usr/bin/env python3
"""0.18AQ: London port reassignment and weighted-route diagnosis."""
import csv
import hashlib
import io
import json
import math
import os
import statistics
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'

B = T / 'stage14b_london_capacity_audit.json'
C = T / 'stage14c_energy_capacity_coupling_audit.json'
AP = T / 'stage18ap_london_port_mask_mechanism_audit.json'

STATION = T / 'stage18aq_london_port_station_changes.csv'
MASK = T / 'stage18aq_london_port_weighted_routes.csv'
AUD = T / 'stage18aq_london_port_station_diagnostic_audit.json'

ENGINES = (
    (
        'src/simulation/stage14b_london_capacity.py',
        '4ea1e1e643feb7dcfbf62c711ce1ff0e4e48e2a59593982bfd0f57334bbbaa5c'
    ),
    (
        'src/simulation/stage14c_energy_capacity.py',
        '0769ce92b2b7be6f7e5215cadf6dbf5b254137e353e42aaf18a53d41c4a24359'
    )
)


def need(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(1048576), b''):
            h.update(block)
    return h.hexdigest()


def checked(relative, digest):
    p = (R / relative).resolve()
    need(
        p.is_relative_to(R.resolve())
        and p.is_file()
        and sha(p) == digest,
        'SOURCE_INVALID: ' + str(p)
    )
    return p


def read(p, fields, count):
    with p.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        columns = reader.fieldnames or []

        need(
            columns
            and len(set(columns)) == len(columns)
            and set(fields) <= set(columns),
            'SCHEMA_CHANGED: ' + str(p)
        )
        rows = list(reader)

    need(
        len(rows) == count
        and all(
            None not in row and None not in row.values()
            for row in rows
        ),
        'SOURCE_ROWS_CHANGED: ' + str(p)
    )
    return rows


def dec(value):
    return Decimal(value).normalize()


def config(row):
    return (
        row['loss_unit'],
        dec(row['loss_fraction']),
        int(row['replicate'])
    )


def optional_number(value):
    if value == '':
        return None
    result = float(value)
    need(math.isfinite(result), 'NONFINITE_VALUE')
    return result


def once(path, data):
    if path.exists():
        need(
            path.read_bytes() == data,
            'REFUSE_NONIDENTICAL_OUTPUT: ' + str(path)
        )
        return 'IDENTICAL_REUSED'

    temporary = path.with_name(path.name + '.tmp')
    temporary.write_bytes(data)
    os.replace(temporary, path)
    return 'CREATED'


def csv_payload(records):
    need(records, 'EMPTY_RESULTS')

    f = io.StringIO(newline='')
    writer = csv.DictWriter(
        f,
        fieldnames=list(records[0]),
        lineterminator='\n'
    )
    writer.writeheader()
    writer.writerows(records)
    return f.getvalue().encode('utf-8')


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18AQ ==========',
        flush=True
    )

    b = json.loads(B.read_text(encoding='utf-8'))
    c = json.loads(C.read_text(encoding='utf-8'))
    ap = json.loads(AP.read_text(encoding='utf-8'))

    need(
        c['status'] ==
        'OPTIONAL_PRE_EVENT_ENERGY_CAPACITY_COUPLING_COMPLETED',
        '14C_STATUS'
    )
    need(
        ap['status'] ==
        'LONDON_84_PORT_MASKS_24192_PAIRED_RESULTS_AND_ASSIGNMENT_COVARIATION_AUDITED',
        '18AP_STATUS'
    )
    need(
        c['stage14b_audit_sha256'] == sha(B)
        and ap['source14b_audit_sha256'] == sha(B)
        and ap['source14c_audit_sha256'] == sha(C),
        'AUDIT_LINEAGE'
    )

    bp = checked(
        b['assignment_csv'],
        b['assignment_csv_sha256']
    )
    cp = checked(
        c['output_csv'],
        c['output_sha256']
    )
    mp = checked(
        ap['mask_csv'],
        ap['mask_csv_sha256']
    )

    assignments_raw = read(
        bp,
        (
            'loss_unit', 'loss_fraction', 'replicate',
            'assumed_ports_per_proxy', 'station_name',
            'assigned', 'site_position',
            'historical_pair_weight',
            'roundtrip_km', 'queue_wait_min'
        ),
        16968
    )

    masks_raw = read(
        mp,
        (
            'loss_unit', 'loss_fraction', 'replicate',
            'negative_cases', 'positive_cases', 'zero_cases',
            'assignment_changed', 'stations_relocated',
            'stations_lost_assignment',
            'stations_gained_assignment',
            'relocated_station_route_worsened_count',
            'relocated_station_route_improved_count'
        ),
        84
    )

    print(
        '14B_14C_18AP_SHA256: VERIFIED',
        flush=True
    )
    print(
        '14C_RESULT_SHA256:', sha(cp),
        flush=True
    )

    assignments = defaultdict(dict)

    for row in assignments_raw:
        key = config(row) + (
            int(row['assumed_ports_per_proxy']),
        )
        station = row['station_name']

        need(
            station not in assignments[key],
            'DUPLICATE_STATION'
        )
        assignments[key][station] = row

    need(
        len(assignments) == 168
        and all(
            len(v) == 101
            for v in assignments.values()
        ),
        'ASSIGNMENT_GRID_CHANGED'
    )

    masks = {}

    for row in masks_raw:
        key = config(row)
        need(key not in masks, 'DUPLICATE_MASK')
        masks[key] = row

    station_rows = []
    mask_rows = []

    for key in sorted(masks):
        one = assignments[key + (1,)]
        two = assignments[key + (2,)]
        mask = masks[key]

        need(
            set(one) == set(two),
            'STATION_SET_CHANGED'
        )

        relocated = 0
        lost = 0
        gained = 0
        route_up = 0
        route_down = 0
        weight_up = 0
        weight_down = 0
        weighted_up = 0.0
        weighted_down = 0.0
        changed_rows = 0
        route_deltas = []
        queue_deltas = []

        for station in sorted(one):
            a = one[station]
            z = two[station]

            p = int(a['assigned'])
            q = int(z['assigned'])
            weight = int(a['historical_pair_weight'])

            need(
                p in (0, 1)
                and q in (0, 1)
                and weight >= 0,
                'INVALID_ASSIGNMENT'
            )

            if p and not q:
                status = 'lost'
                lost += 1
            elif q and not p:
                status = 'gained'
                gained += 1
            elif (
                p and q
                and a['site_position'] != z['site_position']
            ):
                status = 'relocated'
                relocated += 1
            else:
                status = 'unchanged'

            distance_a = optional_number(
                a['roundtrip_km']
            )
            distance_z = optional_number(
                z['roundtrip_km']
            )

            wait_a = optional_number(
                a['queue_wait_min']
            )
            wait_z = optional_number(
                z['queue_wait_min']
            )

            dr = (
                distance_z - distance_a
                if p and q
                and distance_a is not None
                and distance_z is not None
                else None
            )

            dq = (
                wait_z - wait_a
                if p and q
                and wait_a is not None
                and wait_z is not None
                else None
            )

            if dr is not None:
                route_deltas.append(dr)

            if dq is not None:
                queue_deltas.append(dq)

            if status == 'relocated' and dr is not None:
                if dr > 1e-8:
                    route_up += 1
                    weight_up += weight
                    weighted_up += weight * dr

                elif dr < -1e-8:
                    route_down += 1
                    weight_down += weight
                    weighted_down += weight * (-dr)

            changed = (
                status != 'unchanged'
                or (
                    dr is not None
                    and abs(dr) > 1e-8
                )
                or (
                    dq is not None
                    and abs(dq) > 1e-8
                )
            )

            if not changed:
                continue

            changed_rows += 1

            station_rows.append({
                'loss_unit': key[0],
                'loss_fraction': str(key[1]),
                'replicate': key[2],
                'negative_mask':
                    'YES' if int(mask['negative_cases'])
                    else 'NO',
                'station_name': station,
                'change_class': status,
                'historical_pair_weight': weight,
                'one_port_site': a['site_position'],
                'two_port_site': z['site_position'],
                'one_port_roundtrip_km':
                    a['roundtrip_km'],
                'two_port_roundtrip_km':
                    z['roundtrip_km'],
                'roundtrip_delta_km':
                    f'{dr:.6f}' if dr is not None else '',
                'one_port_queue_wait_min':
                    a['queue_wait_min'],
                'two_port_queue_wait_min':
                    z['queue_wait_min'],
                'queue_delta_min':
                    f'{dq:.6f}' if dq is not None else '',
                'historically_weighted_route_delta_pair_km':
                    f'{weight * dr:.6f}'
                    if dr is not None else '',
                'site_operational_status_verified': 'NO'
            })

        expected = tuple(
            int(mask[name])
            for name in (
                'stations_relocated',
                'stations_lost_assignment',
                'stations_gained_assignment',
                'relocated_station_route_worsened_count',
                'relocated_station_route_improved_count'
            )
        )

        need(
            (
                relocated,
                lost,
                gained,
                route_up,
                route_down
            ) == expected,
            '18AP_COUNTS_DIFFER: ' + str(key)
        )

        mask_rows.append({
            'loss_unit': key[0],
            'loss_fraction': str(key[1]),
            'replicate': key[2],
            'negative_cases': int(mask['negative_cases']),
            'positive_cases': int(mask['positive_cases']),
            'zero_cases': int(mask['zero_cases']),
            'assignment_changed':
                mask['assignment_changed'],
            'station_changes_including_queue_or_route':
                changed_rows,
            'relocated_stations': relocated,
            'lost_assignment': lost,
            'gained_assignment': gained,
            'relocated_route_worsened_stations': route_up,
            'relocated_route_improved_stations': route_down,
            'historical_pair_weight_worsened': weight_up,
            'historical_pair_weight_improved': weight_down,
            'weighted_route_increase_pair_km':
                f'{weighted_up:.6f}',
            'weighted_route_decrease_pair_km':
                f'{weighted_down:.6f}',
            'net_weighted_route_change_pair_km':
                f'{weighted_up-weighted_down:.6f}',
            'median_route_delta_both_assigned_km':
                f'{statistics.median(route_deltas):.6f}'
                if route_deltas else '',
            'median_queue_delta_both_assigned_min':
                f'{statistics.median(queue_deltas):.6f}'
                if queue_deltas else '',
            'causal_attribution_established': 'NO'
        })

    need(
        len(mask_rows) == 84
        and sum(
            r['negative_cases']
            for r in mask_rows
        ) == 184,
        'MASK_REPLAY_INCOMPLETE'
    )

    need(
        sum(
            r['negative_cases'] > 0
            for r in mask_rows
        ) == 16,
        'NEGATIVE_MASK_COUNT'
    )

    need(
        sum(
            r['assignment_changed'] == 'YES'
            for r in mask_rows
        ) == 82,
        'ASSIGNMENT_MASK_COUNT'
    )

    groups = defaultdict(list)

    for row in mask_rows:
        name = (
            'negative_mask'
            if row['negative_cases']
            else 'nonnegative_mask'
        )
        groups[name].append(row)

    for name, subset in sorted(groups.items()):
        increase = statistics.median(
            float(
                row['weighted_route_increase_pair_km']
            )
            for row in subset
        )

        decrease = statistics.median(
            float(
                row['weighted_route_decrease_pair_km']
            )
            for row in subset
        )

        print(
            'MASK_GROUP:', name,
            'N:', len(subset),
            'MEDIAN_WEIGHTED_ROUTE_INCREASE_PAIR_KM:',
            f'{increase:.3f}',
            'MEDIAN_WEIGHTED_ROUTE_DECREASE_PAIR_KM:',
            f'{decrease:.3f}',
            flush=True
        )

    worst = sorted(
        mask_rows,
        key=lambda r: -r['negative_cases']
    )

    for row in worst[:5]:
        print(
            'NEGATIVE_MASK_DETAILS:',
            row['loss_unit'],
            row['loss_fraction'],
            'REP:', row['replicate'],
            'NEG_CASES:', row['negative_cases'],
            'WORSENED_STATION_PAIR_WEIGHT:',
            row['historical_pair_weight_worsened'],
            'IMPROVED_STATION_PAIR_WEIGHT:',
            row['historical_pair_weight_improved'],
            'WEIGHTED_UP_DOWN:',
            row['weighted_route_increase_pair_km'],
            row['weighted_route_decrease_pair_km'],
            flush=True
        )

    topmask = worst[0]

    top = [
        row for row in station_rows
        if (
            row['loss_unit'],
            row['loss_fraction'],
            row['replicate']
        ) == (
            topmask['loss_unit'],
            topmask['loss_fraction'],
            topmask['replicate']
        )
        and row['change_class'] == 'relocated'
        and row['roundtrip_delta_km']
    ]

    top.sort(
        key=lambda row:
            int(row['historical_pair_weight'])
            * max(float(row['roundtrip_delta_km']), 0),
        reverse=True
    )

    for row in top[:8]:
        print(
            'TOP_WEIGHTED_ROUTE_CHANGE:',
            row['station_name'],
            'WEIGHT:', row['historical_pair_weight'],
            'DELTA_KM:', row['roundtrip_delta_km'],
            'DELTA_QUEUE_MIN:',
            row['queue_delta_min'],
            flush=True
        )

    station_status = once(
        STATION,
        csv_payload(station_rows)
    )

    mask_status = once(
        MASK,
        csv_payload(mask_rows)
    )

    engine_lines = {}

    for relative, expected_sha in ENGINES:
        engine = checked(relative, expected_sha)
        lines = engine.read_text(
            encoding='utf-8'
        ).splitlines()

        hits = [
            i for i, line in enumerate(lines)
            if any(
                term in line
                for term in (
                    'site_position',
                    'queue_wait_min',
                    'roundtrip_km',
                    'service_constrained',
                    'assignment_csv',
                    'assigned_stations',
                    'reserve_at_every_leg'
                )
            )
        ]

        engine_lines[relative] = [
            i + 1 for i in hits
        ]

        print(
            'ENGINE_RELEVANT_LINES:',
            relative,
            'SHA256:', sha(engine),
            'LINE_NUMBERS:',
            [i + 1 for i in hits[:40]],
            flush=True
        )

        for i in hits[:12]:
            for j in range(
                max(0, i - 1),
                min(len(lines), i + 2)
            ):
                print(
                    'CODE:',
                    relative,
                    f'{j + 1:04d}:',
                    lines[j],
                    flush=True
                )

    audit = {
        'stage': '0.18AQ',
        'status':
            'LONDON_84_MASK_STATION_WEIGHTED_ROUTE_AND_QUEUE_ASSOCIATIONS_RECONCILED',
        '14b_audit_sha256': sha(B),
        '14c_audit_sha256': sha(C),
        '18ap_audit_sha256': sha(AP),
        '14b_assignment_csv_sha256': sha(bp),
        '14c_result_csv_sha256': sha(cp),
        '18ap_mask_csv_sha256': sha(mp),
        'engine_relevant_line_numbers': engine_lines,
        'all_masks': len(mask_rows),
        'negative_masks': 16,
        'station_change_rows': len(station_rows),
        'station_csv': str(STATION.relative_to(R)),
        'station_csv_sha256': sha(STATION),
        'mask_csv': str(MASK.relative_to(R)),
        'mask_csv_sha256': sha(MASK),
        'limits': {
            'not_a_frozen_assignment_counterfactual': True,
            'no_causal_mechanism_proven': True,
            'source_files_modified': False,
            'manuscript_modified': False
        }
    }

    audit_status = once(
        AUD,
        (
            json.dumps(
                audit,
                sort_keys=True,
                ensure_ascii=False,
                indent=2
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '========== FINAL STAGE 0.18AQ ==========',
        flush=True
    )
    print('STATUS:', audit['status'])
    print(
        'STATION_CHANGE_ROWS:',
        len(station_rows)
    )
    print(
        'MASK_CSV:', mask_status,
        'SHA256:', sha(MASK)
    )
    print(
        'STATION_CSV:', station_status,
        'SHA256:', sha(STATION)
    )
    print(
        'AUDIT:', audit_status,
        'SHA256:', sha(AUD)
    )
    print('NEW_SIMULATIONS: NO')
    print('SOURCE_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========', flush=True)


if __name__ == '__main__':
    main()
