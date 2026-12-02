#!/usr/bin/env python3
"""FromNCharge 0.18AO: source-verified one-versus-two-port regression diagnosis.

Does not presume heuristic reassignment explains a non-monotonic outcome.
Preserves all original sources and previous result files.
"""
import csv
import hashlib
import io
import json
import os
import statistics
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'
B14 = T / 'stage14b_london_capacity_audit.json'
C14 = T / 'stage14c_energy_capacity_coupling_audit.json'
AM = T / 'stage18am_london14c_matched_contrasts_audit.json'
NEG = T / 'stage18ao_london_two_port_negative_pairs.csv'
AUD = T / 'stage18ao_london_port_assignment_diagnostic_audit.json'

DESIGN = (
    'cohort', 'loss_unit', 'loss_fraction', 'replicate',
    'vehicle_profile_assumed', 'initial_soc_assumed',
    'reserve_policy', 'measured_charging_group', 'power_cap_kw',
    'energy_quantile', 'service_limit_minutes_assumed',
    'scene_minutes_assumed', 'mission_deadline_minutes_assumed'
)

NUMERIC = {
    'loss_fraction', 'replicate', 'initial_soc_assumed',
    'power_cap_kw', 'service_limit_minutes_assumed',
    'scene_minutes_assumed', 'mission_deadline_minutes_assumed'
}

ASSIGN_REQ = {
    'loss_unit', 'loss_fraction', 'replicate',
    'assumed_ports_per_proxy', 'station_name',
    'assigned', 'site_position', 'queue_wait_min'
}


def need(cond, msg):
    if not cond:
        raise RuntimeError(msg)


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def checked(relative, fingerprint):
    p = (ROOT / relative).resolve()
    need(
        p.is_relative_to(ROOT.resolve()) and p.is_file(),
        'SOURCE_MISSING: ' + str(p)
    )
    need(
        sha(p) == fingerprint,
        'SHA_MISMATCH: ' + str(p)
    )
    return p


def rows(p, required):
    with p.open(newline='', encoding='utf-8-sig') as f:
        r = csv.DictReader(f)
        columns = r.fieldnames or []
        need(
            len(columns) == len(set(columns))
            and set(required) <= set(columns),
            'SCHEMA_CHANGED: ' + str(p) + ' ' + repr(columns)
        )
        data = list(r)
    need(
        all(None not in r and None not in r.values() for r in data),
        'MALFORMED_CSV: ' + str(p)
    )
    return data


def dec(v):
    return Decimal(v).normalize()


def key14c(r):
    return tuple(
        dec(r[f]) if f in NUMERIC else r[f]
        for f in DESIGN
    )


def key14b(r):
    return (
        r['loss_unit'],
        dec(r['loss_fraction']),
        int(r['replicate']),
        int(r['assumed_ports_per_proxy'])
    )


def config(k):
    return (k[1], k[2], int(k[3]))


def once(p, data):
    if p.exists():
        need(
            p.read_bytes() == data,
            'REFUSE_DIFFERENT_OUTPUT: ' + str(p)
        )
        return 'IDENTICAL_REUSED'
    tmp = p.with_name(p.name + '.tmp')
    tmp.write_bytes(data)
    os.replace(tmp, p)
    return 'CREATED'


def csv_payload(data):
    need(data, 'NO_NEGATIVE_CASES')
    s = io.StringIO(newline='')
    w = csv.DictWriter(
        s,
        fieldnames=list(data[0]),
        lineterminator='\n'
    )
    w.writeheader()
    w.writerows(data)
    return s.getvalue().encode('utf-8')


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18AO ==========',
        flush=True
    )

    a14b = json.loads(
        B14.read_text(encoding='utf-8')
    )
    a14c = json.loads(
        C14.read_text(encoding='utf-8')
    )
    am = json.loads(
        AM.read_text(encoding='utf-8')
    )

    need(
        a14c['status'] ==
        'OPTIONAL_PRE_EVENT_ENERGY_CAPACITY_COUPLING_COMPLETED',
        '14C_STATUS_CHANGED'
    )
    need(
        am['status'] ==
        'LONDON_14C_EXISTING_MATCHED_ENERGY_SOURCE_AND_CAPACITY_CONTRASTS_AUDITED',
        '18AM_STATUS_CHANGED'
    )
    need(
        a14c['stage14b_audit_sha256'] == sha(B14),
        '14B_TO_14C_LINEAGE'
    )
    need(
        am['stage14c_audit_sha256'] == sha(C14),
        '14C_TO_18AM_LINEAGE'
    )

    cpath = checked(
        a14c['output_csv'],
        a14c['output_sha256']
    )
    bpath = checked(
        a14b['assignment_csv'],
        a14b['assignment_csv_sha256']
    )

    crows = rows(
        cpath,
        DESIGN + (
            'ports_per_proxy_assumed',
            'real_station_incident_pairs',
            'no_precharge_feasible_pairs',
            'service_constrained_feasible_pairs',
            'assigned_stations_from_14b',
            'energy_reachable_assigned_stations',
            'net_positive_precharge_stations',
            'mission_pair_gain_count'
        )
    )
    brows = rows(bpath, ASSIGN_REQ)

    need(
        len(crows) == 48384,
        '14C_ROW_COUNT_CHANGED'
    )

    print(
        '14C_48384_SHA256_VERIFIED: YES',
        flush=True
    )
    print(
        '14B_ASSIGNMENTS_SHA256_VERIFIED: YES ROWS:',
        len(brows),
        flush=True
    )

    assignments = defaultdict(dict)

    for r in brows:
        conf = key14b(r)
        station = r['station_name']
        need(
            station not in assignments[conf],
            'DUPLICATE_14B_ASSIGNMENT'
        )
        assignments[conf][station] = r

    paired = defaultdict(dict)

    for r in crows:
        k = key14c(r)
        p = int(dec(r['ports_per_proxy_assumed']))
        need(
            p in (1, 2) and p not in paired[k],
            '14C_PORT_DESIGN_DUPLICATE'
        )
        paired[k][p] = r

    need(
        len(paired) == 24192
        and all(
            set(x) == {1, 2}
            for x in paired.values()
        ),
        '14C_24192_PAIRED_DESIGN_CHANGED'
    )

    assignment_changes = {}

    for k in paired:
        conf = config(k)

        if conf in assignment_changes:
            continue

        one = assignments.get(conf + (1,))
        two = assignments.get(conf + (2,))

        need(
            one is not None and two is not None,
            '14B_CONFIG_MISSING: ' + repr(conf)
        )
        need(
            set(one) == set(two) and len(one) > 0,
            '14B_STATION_SET_DIFFERENT: ' + repr(conf)
        )

        lost = gained = site_changed = 0
        waiting_changes = 0

        for station in one:
            a, b = one[station], two[station]
            x, y = int(a['assigned']), int(b['assigned'])

            need(
                x in (0, 1) and y in (0, 1),
                'BAD_14B_ASSIGNED_FLAG'
            )

            if x == 1 and y == 0:
                lost += 1
            elif x == 0 and y == 1:
                gained += 1
            elif (
                x == y == 1
                and a['site_position'] != b['site_position']
            ):
                site_changed += 1

            if (
                x == y == 1
                and a['queue_wait_min']
                and b['queue_wait_min']
            ):
                if abs(
                    float(a['queue_wait_min'])
                    - float(b['queue_wait_min'])
                ) > 1e-7:
                    waiting_changes += 1

        assignment_changes[conf] = {
            'stations_lost_assignment': lost,
            'stations_gained_assignment': gained,
            'assigned_site_index_changed': site_changed,
            'queue_wait_changed_stations': waiting_changes,
            'station_count': len(one)
        }

    negative = []
    signs = Counter()
    strata = defaultdict(Counter)
    conf_negative = set()
    assoc = Counter()
    deltas = []

    for k, pair in paired.items():
        a, b = pair[1], pair[2]

        n1, n2 = (
            int(r['real_station_incident_pairs'])
            for r in (a, b)
        )
        need(
            n1 == n2 and n1 > 0,
            'DENOMINATOR_CHANGED'
        )

        p1, p2 = (
            int(r['service_constrained_feasible_pairs'])
            for r in (a, b)
        )
        base1, base2 = (
            int(r['no_precharge_feasible_pairs'])
            for r in (a, b)
        )

        need(
            base1 == base2
            and 0 <= p1 <= n1
            and 0 <= p2 <= n1,
            'BASELINE_OR_BOUNDS_CHANGED'
        )

        d = p2 - p1
        deltas.append(d)

        sign = (
            'negative' if d < 0
            else 'positive' if d > 0
            else 'zero'
        )

        signs[sign] += 1
        strata[
            (a['cohort'], a['vehicle_profile_assumed'])
        ][sign] += 1

        if d >= 0:
            continue

        conf = config(k)
        conf_negative.add(conf)
        changes = assignment_changes[conf]

        mapping_change = (
            changes['stations_lost_assignment']
            + changes['stations_gained_assignment']
            + changes['assigned_site_index_changed']
        )

        assoc[
            'negative_with_assignment_changed'
            if mapping_change
            else 'negative_with_same_assignment_indices'
        ] += 1

        neg = {
            field: a[field]
            for field in DESIGN
        }

        neg.update({
            'ports_1_feasible_pairs': p1,
            'ports_2_feasible_pairs': p2,
            'delta_feasible_pairs_2_minus_1': d,
            'delta_percentage_points':
                f'{100 * d / n1:.6f}',
            'no_precharge_feasible_pairs': base1,
            'assigned_stations_port1':
                a['assigned_stations_from_14b'],
            'assigned_stations_port2':
                b['assigned_stations_from_14b'],
            'energy_reachable_stations_port1':
                a['energy_reachable_assigned_stations'],
            'energy_reachable_stations_port2':
                b['energy_reachable_assigned_stations'],
            'net_positive_precharge_stations_port1':
                a['net_positive_precharge_stations'],
            'net_positive_precharge_stations_port2':
                b['net_positive_precharge_stations'],
            **changes,
            'assignment_changed':
                'YES' if mapping_change else 'NO',
            'causal_origin_proven': 'NO'
        })

        negative.append(neg)

    need(
        sum(signs.values()) == 24192,
        'SIGN_COUNTS_INCOMPLETE'
    )
    need(
        signs['negative'] > 0,
        'EXPECTED_NEGATIVE_CASES_ABSENT'
    )

    negative.sort(
        key=lambda r: (
            int(r['delta_feasible_pairs_2_minus_1']),
            r['cohort'],
            r['vehicle_profile_assumed']
        )
    )

    status = once(
        NEG,
        csv_payload(negative)
    )

    print(
        'PORT_1_TO_2_PAIRED_CASES:',
        len(paired),
        flush=True
    )
    print(
        'PORT_1_TO_2_POS_ZERO_NEG:',
        signs['positive'],
        signs['zero'],
        signs['negative'],
        flush=True
    )
    print(
        'PORT_1_TO_2_MEDIAN_DELTA_PAIRS:',
        statistics.median(deltas),
        flush=True
    )
    print(
        'NEGATIVE_UNIQUE_14B_CONFIGURATION_MASKS:',
        len(conf_negative),
        flush=True
    )
    print(
        'NEGATIVE_ASSOCIATION:',
        dict(assoc),
        flush=True
    )

    for (cohort, profile), tally in sorted(
        strata.items()
    ):
        print(
            'PROFILE_COHORT:',
            cohort,
            profile,
            'POS_ZERO_NEG:',
            tally['positive'],
            tally['zero'],
            tally['negative'],
            flush=True
        )

    for row in negative[:8]:
        print(
            'MOST_NEGATIVE:',
            row['cohort'],
            row['vehicle_profile_assumed'],
            'LOSS_UNIT:', row['loss_unit'],
            'LOSS_FRACTION:', row['loss_fraction'],
            'REPLICATE:', row['replicate'],
            'DELTA_PAIRS:',
            row['delta_feasible_pairs_2_minus_1'],
            'ASSIGNMENT_CHANGED:',
            row['assignment_changed'],
            'LOST_GAINED_REASSIGNED:',
            row['stations_lost_assignment'],
            row['stations_gained_assignment'],
            row['assigned_site_index_changed'],
            flush=True
        )

    audit = {
        'stage': '0.18AO',
        'status':
            'LONDON_24192_PORT_CONTRASTS_AND_14B_ASSIGNMENT_ASSOCIATION_AUDITED',
        'source_14b_audit_sha256': sha(B14),
        'source_14c_audit_sha256': sha(C14),
        'source_18am_audit_sha256': sha(AM),
        'source_14b_station_assignments_sha256':
            sha(bpath),
        'source_14c_csv_sha256': sha(cpath),
        'matched_port_contrasts': len(paired),
        'signs': dict(signs),
        'negative_unique_14b_configurations':
            len(conf_negative),
        'assignment_change_associations':
            dict(assoc),
        'strata_sign_counts': {
            '|'.join(k): dict(v)
            for k, v in sorted(strata.items())
        },
        'negative_csv': str(
            NEG.relative_to(ROOT)
        ),
        'negative_csv_sha256': sha(NEG),
        'limits': {
            'assignment_change_proves_causation': False,
            'same_site_position_guarantees_identical_dispatch': False,
            'station_site_index_is_verified_live_charger': False,
            'increasing_port_capacity_must_improve_greedy_heuristic': False,
            'source_files_modified': False,
            'prior_outputs_modified': False,
            'manuscript_modified': False
        }
    }

    payload = (
        json.dumps(
            audit,
            sort_keys=True,
            ensure_ascii=False,
            indent=2
        ) + '\n'
    ).encode('utf-8')

    ast = once(
        AUD,
        payload
    )

    print(
        '========== FINAL 0.18AO ==========',
        flush=True
    )
    print('STATUS:', audit['status'], flush=True)
    print(
        'NEGATIVE_PAIR_CSV:', status,
        'SHA256:', sha(NEG),
        flush=True
    )
    print(
        'AUDIT:', ast,
        'SHA256:', sha(AUD),
        flush=True
    )
    print('NEW_SIMULATION: NO', flush=True)
    print('PRIOR_RESULTS_MODIFIED: NO', flush=True)
    print('MANUSCRIPT_MODIFIED: NO', flush=True)
    print('========== REPORT END =========', flush=True)


if __name__ == '__main__':
    main()
