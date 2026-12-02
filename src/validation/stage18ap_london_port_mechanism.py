#!/usr/bin/env python3
"""0.18AP: London 14B/14C paired mask-wide port-assignment diagnostic.

Read-only sources. Correlation between remapping and nonmonotonic output
is not interpreted as causation. No new simulation and no manuscript edits.
"""
import csv
import hashlib
import io
import json
import math
import os
import statistics
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
B = T / 'stage14b_london_capacity_audit.json'
C = T / 'stage14c_energy_capacity_coupling_audit.json'
AO = T / 'stage18ao_london_port_assignment_diagnostic_audit.json'
RESULT = T / 'stage18ap_london_port_mask_mechanism.csv'
AUDIT = T / 'stage18ap_london_port_mask_mechanism_audit.json'

DESIGN = (
    'cohort', 'loss_unit', 'loss_fraction', 'replicate',
    'vehicle_profile_assumed', 'initial_soc_assumed', 'reserve_policy',
    'measured_charging_group', 'power_cap_kw', 'energy_quantile',
    'service_limit_minutes_assumed', 'scene_minutes_assumed',
    'mission_deadline_minutes_assumed'
)
NUMERIC = {
    'loss_fraction', 'replicate', 'initial_soc_assumed', 'power_cap_kw',
    'service_limit_minutes_assumed', 'scene_minutes_assumed',
    'mission_deadline_minutes_assumed'
}

def need(condition, description):
    if not condition:
        raise RuntimeError(description)

def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for part in iter(lambda: f.read(1048576), b''):
            h.update(part)
    return h.hexdigest()

def checked(relative, expected):
    p = (R / relative).resolve()
    need(p.is_relative_to(R.resolve()) and p.is_file(), 'MISSING_FILE ' + str(p))
    need(sha(p) == expected, 'SHA256_MISMATCH ' + str(p))
    return p

def rows(path, required):
    with path.open('r', encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        headers = reader.fieldnames or []
        need(len(headers) == len(set(headers)) and set(required) <= set(headers),
             'SCHEMA_MISMATCH ' + str(path))
        rr = list(reader)
    need(all(None not in r and None not in r.values() for r in rr),
         'INVALID_CSV_RECORDS ' + str(path))
    return rr

def once(path, payload):
    if path.exists():
        need(path.read_bytes() == payload, 'OUTPUT_CONFLICT ' + str(path))
        return 'IDENTICAL_REUSED'
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(payload)
    os.replace(tmp, path)
    return 'CREATED'

def d(value):
    return Decimal(value).normalize()

def ckey(r):
    return tuple(d(r[k]) if k in NUMERIC else r[k] for k in DESIGN)

def conf14c(r):
    return (r['loss_unit'], d(r['loss_fraction']), int(r['replicate']))

def conf14b(r):
    return (r['loss_unit'], d(r['loss_fraction']), int(r['replicate']),
            int(r['assumed_ports_per_proxy']))

def val(r, key):
    if not r[key]:
        return None
    x = float(r[key])
    need(math.isfinite(x), 'NONFINITE ' + key)
    return x

def main():
    print('========== FROMNCHARGE STAGE 0.18AP ==========', flush=True)
    b, c, ao = [json.loads(p.read_text(encoding='utf-8')) for p in (B, C, AO)]
    need(c['status'] == 'OPTIONAL_PRE_EVENT_ENERGY_CAPACITY_COUPLING_COMPLETED',
         '14C_STATUS')
    need(ao['status'] == 'LONDON_24192_PORT_CONTRASTS_AND_14B_ASSIGNMENT_ASSOCIATION_AUDITED',
         '18AO_STATUS')
    need(c['stage14b_audit_sha256'] == sha(B) and
         ao['source_14b_audit_sha256'] == sha(B) and
         ao['source_14c_audit_sha256'] == sha(C), 'AUDIT_LINEAGE')
    bp = checked(b['assignment_csv'], b['assignment_csv_sha256'])
    cp = checked(c['output_csv'], c['output_sha256'])
    negp = checked(ao['negative_csv'], ao['negative_csv_sha256'])
    br = rows(bp, ('loss_unit', 'loss_fraction', 'replicate',
                   'assumed_ports_per_proxy', 'station_name', 'assigned',
                   'site_position', 'roundtrip_km', 'queue_wait_min',
                   'historical_pair_weight'))
    cr = rows(cp, DESIGN + ('ports_per_proxy_assumed',
                            'real_station_incident_pairs',
                            'no_precharge_feasible_pairs',
                            'service_constrained_feasible_pairs'))
    negative_source = rows(negp, DESIGN + ('delta_feasible_pairs_2_minus_1',))
    need((len(br), len(cr), len(negative_source)) == (16968, 48384, 184),
         'SOURCE_ROWS_CHANGED')
    print('ORIGINAL_14B_14C_18AO_SOURCE_SHA256: VERIFIED', flush=True)

    maps = defaultdict(dict)
    for r in br:
        conf = conf14b(r)
        need(r['station_name'] not in maps[conf], 'DUPLICATE_STATION ' + str(conf))
        maps[conf][r['station_name']] = r
    need(len(maps) == 168 and all(len(v) == 101 for v in maps.values()),
         '14B_ASSIGNMENT_MASK_INVENTORY_CHANGED')

    p = defaultdict(dict)
    for r in cr:
        k = ckey(r)
        ports = int(r['ports_per_proxy_assumed'])
        need(ports in (1, 2) and ports not in p[k], '14C_DUPLICATE_PORT_CASE')
        p[k][ports] = r
    need(len(p) == 24192 and all(set(v) == {1, 2} for v in p.values()),
         '14C_PAIRED_SCENARIO_COUNT_CHANGED')

    scenarios = defaultdict(Counter)
    observed_neg = set()
    for k, x in p.items():
        a, z = x[1], x[2]
        n1 = int(a['real_station_incident_pairs'])
        n2 = int(z['real_station_incident_pairs'])
        need(n1 == n2 and n1 > 0, 'DENOMINATOR_CHANGED')
        need(a['no_precharge_feasible_pairs'] == z['no_precharge_feasible_pairs'],
             'REFERENCE_BASE_CHANGED')
        delta = int(z['service_constrained_feasible_pairs']) - int(a['service_constrained_feasible_pairs'])
        conf = conf14c(a)
        group = scenarios[conf]
        group['positive' if delta > 0 else 'negative' if delta < 0 else 'zero'] += 1
        group['worst_pair_delta'] = min(delta, group.get('worst_pair_delta', 0))
        if delta < 0:
            observed_neg.add((k, delta))
    need(len(scenarios) == 84 and all(sum(v[x] for x in ('positive', 'zero', 'negative')) == 288
                                      for v in scenarios.values()),
         'EXPECTED_84_MASKS_X_288_CASES')
    negatives_replayed = {
        (ckey(r), int(r['delta_feasible_pairs_2_minus_1']))
        for r in negative_source
    }
    need(len(observed_neg) == 184 and observed_neg == negatives_replayed,
         '18AO_184_NEGATIVE_CASES_NOT_EXACT')

    out = []
    summary = Counter()
    for conf in sorted(scenarios, key=lambda x: (x[0], x[1], x[2])):
        one, two = maps[conf + (1,)], maps[conf + (2,)]
        need(set(one) == set(two), 'STATION_SET_CHANGED')
        relocated, lost, gained = [], [], []
        weights_relocated = 0
        route_changes = []
        queue_changes = []
        same_route_changes = []
        for station in sorted(one):
            a, z = one[station], two[station]
            a_on, z_on = int(a['assigned']), int(z['assigned'])
            need(a_on in (0, 1) and z_on in (0, 1), 'INVALID_ASSIGNED_FLAG')
            if a_on and not z_on:
                lost.append(station)
            if z_on and not a_on:
                gained.append(station)
            if a_on and z_on:
                changed = a['site_position'] != z['site_position']
                if changed:
                    relocated.append(station)
                    weights_relocated += int(a['historical_pair_weight'])
                r1, r2 = val(a, 'roundtrip_km'), val(z, 'roundtrip_km')
                if r1 is not None and r2 is not None:
                    (route_changes if changed else same_route_changes).append(r2 - r1)
                q1, q2 = val(a, 'queue_wait_min'), val(z, 'queue_wait_min')
                if q1 is not None and q2 is not None:
                    queue_changes.append(q2 - q1)
        changed = bool(relocated or lost or gained)
        counts = scenarios[conf]
        summary['masks_with_changed_station_assignment' if changed else 'masks_with_unchanged_station_assignment'] += 1
        summary['negative_in_changed_assignment_masks' if changed else 'negative_in_unchanged_assignment_masks'] += counts['negative']
        summary['positive_in_changed_assignment_masks' if changed else 'positive_in_unchanged_assignment_masks'] += counts['positive']
        summary['zero_in_changed_assignment_masks' if changed else 'zero_in_unchanged_assignment_masks'] += counts['zero']
        if counts['negative']:
            summary['masks_with_any_negative_case'] += 1
        out.append({
            'loss_unit': conf[0], 'loss_fraction': str(conf[1]), 'replicate': conf[2],
            'paired_energy_cases': 288, 'positive_cases': counts['positive'],
            'zero_cases': counts['zero'], 'negative_cases': counts['negative'],
            'worst_delta_feasible_pairs': counts['worst_pair_delta'],
            'assignment_changed': 'YES' if changed else 'NO',
            'stations_lost_assignment': len(lost),
            'stations_gained_assignment': len(gained),
            'stations_relocated': len(relocated),
            'historical_pair_weight_of_relocated_stations': weights_relocated,
            'relocated_station_median_roundtrip_change_km': (
                f'{statistics.median(route_changes):.6f}' if route_changes else ''),
            'relocated_station_route_worsened_count': sum(v > 1e-8 for v in route_changes),
            'relocated_station_route_improved_count': sum(v < -1e-8 for v in route_changes),
            'unchanged_station_median_roundtrip_change_km': (
                f'{statistics.median(same_route_changes):.6f}' if same_route_changes else ''),
            'both_assigned_station_median_queue_wait_change_min': (
                f'{statistics.median(queue_changes):.6f}' if queue_changes else ''),
            'interpretation': 'MASK_LEVEL_ASSOCIATION_NOT_CAUSAL_PROOF'
        })
    need((summary['masks_with_any_negative_case'],
          summary['negative_in_changed_assignment_masks'],
          summary['negative_in_unchanged_assignment_masks']) == (16, 184, 0),
         '18AO_NEGATIVE_ASSIGNMENT_ASSOCIATION_NOT_REPRODUCED')
    need(sum(row['negative_cases'] + row['positive_cases'] + row['zero_cases'] for row in out) == 24192,
         'TOTAL_CASES_CHANGED')
    need(sum(row['negative_cases'] for row in out) == 184 and
         sum(row['positive_cases'] for row in out) == 5047 and
         sum(row['zero_cases'] for row in out) == 18961,
         'TOTAL_SIGNS_CHANGED')
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=list(out[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(out)
    output_status = once(RESULT, stream.getvalue().encode('utf-8'))
    for x in sorted(out, key=lambda r: (r['negative_cases'], -r['worst_delta_feasible_pairs']), reverse=True)[:12]:
        if not x['negative_cases']:
            break
        print('NEGATIVE_MASK:', x['loss_unit'], x['loss_fraction'],
              'REP:', x['replicate'], 'NEG_CASES:', x['negative_cases'],
              'WORST_PAIR_DELTA:', x['worst_delta_feasible_pairs'],
              'RELOCATED_STATIONS:', x['stations_relocated'],
              'ROUTE_UP_DOWN:', x['relocated_station_route_worsened_count'],
              x['relocated_station_route_improved_count'], flush=True)
    print('MASKS_TOTAL:', len(out), 'WITH_ANY_NEGATIVE:', summary['masks_with_any_negative_case'], flush=True)
    print('ASSIGNMENT_MASK_ASSOCIATION:', json.dumps(dict(summary), sort_keys=True), flush=True)
    audit = {
        'stage': '0.18AP',
        'status': 'LONDON_84_PORT_MASKS_24192_PAIRED_RESULTS_AND_ASSIGNMENT_COVARIATION_AUDITED',
        'source14b_audit_sha256': sha(B), 'source14c_audit_sha256': sha(C),
        'source18ao_audit_sha256': sha(AO),
        'source14b_assignment_sha256': sha(bp),
        'source14c_result_sha256': sha(cp),
        'source18ao_negative_csv_sha256': sha(negp),
        'mask_counts': dict(summary), 'mask_count': len(out),
        'case_count': 24192,
        'mask_csv': str(RESULT.relative_to(R)), 'mask_csv_sha256': sha(RESULT),
        'limits': {
            'association_proves_reassignment_caused_loss': False,
            'site_position_proves_live_service': False,
            'rerun_with_frozen_assignment_performed': False,
            'new_simulation_performed': False,
            'original_sources_modified': False,
            'previous_results_modified': False,
            'manuscript_modified': False
        }
    }
    audit_status = once(AUDIT, (json.dumps(audit, sort_keys=True, indent=2, ensure_ascii=False) + '\n').encode())
    print('========== FINAL STAGE 0.18AP ==========', flush=True)
    print('STATUS:', audit['status'], flush=True)
    print('MASK_CSV:', output_status, 'SHA256:', sha(RESULT), flush=True)
    print('AUDIT:', audit_status, 'SHA256:', sha(AUDIT), flush=True)
    print('SOURCE_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========', flush=True)

if __name__ == '__main__':
    main()
