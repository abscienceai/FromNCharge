#!/usr/bin/env python3
"""FromNCharge 0.19L: event-level paired nominal vs measured reference energy.

Exact Stage 18R physical equations and fixed routing/assignment, with independent
reproduction of ALL 8,568 published scenario summaries before releasing results.
Primary scientific comparison: 512 held-out selected incidents repeated within
119 road/site masks * 24 profile/SOC/dwell configurations; NOT independent missions.
The EPFL energy is external reference data, not observed emergency EV charging.
"""
import bisect
import csv
import gzip
import hashlib
import io
import json
import math
import os
from collections import Counter, defaultdict
from pathlib import Path

R = Path('/home/msoylu/alper/FromNCharge').resolve()
T = R / 'results/tables'
K = T / 'stage19k_event_level_physics_contract.json'
ORIGINAL = T / 'stage18r_seattle_measured_window_completion_audit.json'
OUT = T / 'stage19l_seattle_paired_mission_replay_audit.json'
TABLE = T / 'stage19l_seattle_holdout_paired_scenario_summary.csv'
EVENTS_GZ = T / 'stage19l_seattle_holdout_event_decisions.csv.gz'

LOCK_K = '6f9d9ca0dc4e0dc932b1b6fefc444f4e214cd2ca4a11a50365acf0d6ae2f06ac'
LOCK_ORIGINAL = '056c65e21b49ef1919660aeef375db2418f95ed4d9b406ecba6ce26c182b088c'
LOCK_ENGINE = 'fdd4ef1b8a661f5b0cf900f11a81d836e80fa5d7707198c1e9f41d6dae9b0021'
EPS = 1e-9
BATTERY_ETA = .90
NOMINAL_KWH = 50.0 * .25 * BATTERY_ETA
OLD_COLUMNS = (
    'dc_topology_opportunities', 'reserve_safe_dc_arrivals',
    'return_leg_reachable_with_capacity', 'dc_stops_requiring_charge',
    'dc_stops_not_requiring_charge', 'direct_nocharge_reserve_safe',
    'one_15min_session_p10_completion', 'one_15min_session_p50_completion',
    'one_15min_session_p90_completion', 'direct_or_one_15min_p50_completion'
)
NEW_COLUMNS = (
    'nominal_direct_or_15min_completion', 'measured_direct_or_p50_completion',
    'false_safe_direct_or_p50', 'false_safe_direct_or_p10',
    'false_safe_direct_or_p90', 'measured_feasible_nominal_infeasible',
    'charge_essential_nominal_feasible',
    'false_safe_reference_session_sum_over_447'
)


def need(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1048576), b''):
            h.update(block)
    return h.hexdigest()


def checked(path, expected_sha):
    p = (R / path).resolve()
    need(p.is_relative_to(R) and p.is_file() and not p.is_symlink(),
         'MISSING_OR_UNSAFE: ' + str(path))
    need(sha(p) == expected_sha, 'SHA_CHANGED: ' + str(path))
    return p


def obj(path):
    return json.loads(path.read_text(encoding='utf-8'))


def readcsv(path, required, limit):
    with path.open(newline='', encoding='utf-8-sig') as f:
        rdr = csv.DictReader(f)
        columns = rdr.fieldnames or []
        need(len(columns) == len(set(columns)) and set(required) <= set(columns),
             'INVALID_CSV_HEADER: ' + str(path))
        rows = []
        for row in rdr:
            need(None not in row and None not in row.values(),
                 'MALFORMED_CSV: ' + str(path))
            rows.append(row)
            need(len(rows) <= limit, 'TOO_MANY_ROWS: ' + str(path))
    return rows


def num(s):
    value = float(s)
    need(math.isfinite(value), 'NONFINITE_NUMBER')
    return value


def quantile(sorted_x, q):
    at = (len(sorted_x) - 1) * q
    lo, hi = math.floor(at), math.ceil(at)
    return sorted_x[lo] + (at - lo) * (sorted_x[hi] - sorted_x[lo])


def groupkey(road, site, profile, soc, dwell, split):
    return (road, site, profile, round(float(soc), 6), int(dwell), split)


def write_once(path, payload):
    if path.exists():
        need(path.read_bytes() == payload,
             'REFUSE_NONIDENTICAL_OUTPUT: ' + str(path))
        return 'IDENTICAL_REUSED'
    temp = path.with_name(path.name + '.tmp')
    need(not temp.exists(), 'TEMP_EXISTS: ' + str(temp))
    try:
        temp.write_bytes(payload)
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()
    return 'CREATED'


def csv_bytes(records, columns):
    f = io.StringIO(newline='')
    w = csv.DictWriter(f, fieldnames=columns, lineterminator='\n')
    w.writeheader()
    w.writerows(records)
    return f.getvalue().encode('utf-8')


def new_aggregate():
    result = Counter()
    for k in OLD_COLUMNS + NEW_COLUMNS + ('events', 'mean_session_success_sum'):
        result[k] = 0
    return result


def main():
    print('========== FROMNCHARGE STAGE 0.19L ==========', flush=True)
    checked(K, LOCK_K)
    checked(ORIGINAL, LOCK_ORIGINAL)
    checked('src/simulation/stage18r_seattle_measured_window_completion.py', LOCK_ENGINE)
    k, r18 = obj(K), obj(ORIGINAL)
    need(k['status'] == 'EVENT_LEVEL_FIXED_POLICY_ENERGY_REPLAY_CONTRACT_EXTRACTED',
         '19K_CONTRACT_CHANGED')
    need(k['stage18r_audit_sha256'] == sha(ORIGINAL), '18R_CHAIN_BROKEN')
    need(k['stage18r_engine_sha256'] == LOCK_ENGINE, 'ENGINE_CHAIN_BROKEN')

    evmeta = k['event_source']
    event_path = checked(evmeta['path'], evmeta['sha256'])
    m_candidates = [x for x in k['stage18m_lineage_candidates']
                    if x['references_event_csv_sha256']]
    need(len(m_candidates) == 1, '18M_EVENT_SOURCE_NOT_UNIQUELY_LINKED')
    mpath = checked(m_candidates[0]['path'], m_candidates[0]['sha256'])
    m = obj(mpath)
    need(m['event_sha256'] == sha(event_path), '18M_EVENT_SHA_NOT_MATCHED')
    need(m['event_csv'] == str(event_path.relative_to(R)), '18M_EVENT_PATH_CHANGED')

    h_candidates = [x for x in k['vehicle_physics_audit_candidates']
                    if x['path'] == 'results/tables/stage18h_seattle_energy_envelope_audit.json']
    need(len(h_candidates) == 1, 'PHYSICAL_PROFILE_NOT_UNIQUELY_LOCKED')
    hpath = checked(h_candidates[0]['path'], h_candidates[0]['sha256'])
    h = obj(hpath)
    need(set(h['profiles']) >= {'scenario_M', 'scenario_H'}, 'PHYSICAL_PROFILES_CHANGED')
    need(len(h['soc_grid']) == 6 and len(h['dwell_minutes_grid']) == 2,
         'PHYSICS_GRID_CHANGED')

    return_path = checked(r18['directed_return_csv'], r18['directed_return_sha256'])
    summary_path = checked(r18['summary_csv'], r18['summary_sha256'])
    session_path = checked(r18['epfl_session_csv'], r18['epfl_session_sha256'])
    returns = readcsv(return_path, ('road_mask_id', 'station_proxy_number',
                                     'dc_source_id', 'dc_to_station_directed_m',
                                     'dc_to_station_reachable'), 50000)
    source_events = readcsv(event_path, ('road_mask_id', 'site_mask_id',
                                         'incident_number', 'temporal_split',
                                         'adapted_station_proxy',
                                         'postincident_dc_opportunity',
                                         'nearest_eligible_dc_source_id',
                                         'station_incident_dc_precharge_path_m',
                                         'direct_nocharge_roundtrip_m'), 200000)
    prior_summary = readcsv(summary_path, ('road_mask_id', 'site_mask_id', 'profile',
                                           'initial_soc_fraction', 'scene_dwell_min',
                                           'temporal_split', 'events') + OLD_COLUMNS +
                                           ('mean_completion_count_across_447_session_medians',),
                            10000)
    sessions = readcsv(session_path, ('connector', 'observed_session_id',
                                      'session_median_ac_input_kwh',
                                      'session_median_modelled_battery_kwh_eta90',
                                      'source_is_measured_ccs_not_seattle_ev'), 1000)
    need(len(returns) == 33957 and len(source_events) == 121856 and
         len(prior_summary) == 8568 and len(sessions) == 447,
         'SOURCE_POPULATION_CHANGED')

    battery = []
    unique_sessions = set()
    for s in sessions:
        identity = (s['connector'].casefold(), s['observed_session_id'])
        need(identity not in unique_sessions, 'DUPLICATE_EPFL_SESSION')
        unique_sessions.add(identity)
        ac = num(s['session_median_ac_input_kwh'])
        b = num(s['session_median_modelled_battery_kwh_eta90'])
        need(0 < ac <= 12.500001 and abs(b - BATTERY_ETA * ac) <= 2e-6 and
             b <= NOMINAL_KWH + EPS and
             s['source_is_measured_ccs_not_seattle_ev'] == 'YES',
             'EPFL_ENERGY_OR_PROVENANCE_CHANGED')
        battery.append(b)
    battery.sort()
    measured = {tag: quantile(battery, q)
                for tag, q in [('p10', .10), ('p50', .50), ('p90', .90)]}
    need(all(0 < x <= NOMINAL_KWH + EPS for x in measured.values()),
         'NOMINAL_ENERGY_BOUND_VIOLATED')
    print('SESSION_REFERENCES:', len(battery),
          'MODELLED_BATTERY_ENERGY_P10_P50_P90:', measured, flush=True)

    geom = {}
    for r in returns:
        idx = (r['road_mask_id'], str(int(r['station_proxy_number'])), r['dc_source_id'])
        need(idx not in geom, 'DUPLICATE_DC_RETURN_ROUTE')
        if r['dc_to_station_reachable'] == 'YES':
            d = num(r['dc_to_station_directed_m'])
            need(d >= 0, 'NEGATIVE_DISTANCE')
            geom[idx] = d
        else:
            geom[idx] = math.inf

    bymask = defaultdict(list)
    for event in source_events:
        need(event['temporal_split'] in ('train', 'holdout'), 'UNKNOWN_SPLIT')
        bymask[(event['road_mask_id'], event['site_mask_id'])].append(event)
    need(len(bymask) == 119, '119_JOINT_MASKS_CHANGED')
    for mk, events in bymask.items():
        need(len(events) == 1024 and
             Counter(e['temporal_split'] for e in events) ==
             {'train': 512, 'holdout': 512} and
             len({e['incident_number'] for e in events}) == 1024,
             'MASK_EVENT_COHORT_CHANGED: ' + repr(mk))

    baseline = {}
    for r in prior_summary:
        ix = groupkey(r['road_mask_id'], r['site_mask_id'], r['profile'],
                      r['initial_soc_fraction'], r['scene_dwell_min'],
                      r['temporal_split'])
        need(ix not in baseline, 'DUPLICATE_BASELINE_SUMMARY_KEY')
        baseline[ix] = r
    need(len(baseline) == 8568, 'BASELINE_SUMMARY_UNEXPECTED')

    grid = [(name, float(soc), int(dwell))
            for name in ('scenario_M', 'scenario_H')
            for dwell in sorted(h['dwell_minutes_grid'])
            for soc in sorted(h['soc_grid'])]
    need(len(grid) == 24, 'SCENARIO_GRID_NOT_24')

    detail_cols = [
        'road_mask_id', 'site_mask_id', 'incident_number', 'temporal_split',
        'profile', 'initial_soc_fraction', 'scene_dwell_min',
        'postincident_dc_opportunity', 'direct_nocharge_reserve_safe',
        'reserve_safe_dc_arrival', 'capacity_eligible_dc_return',
        'charge_required_kwh', 'nominal_battery_kwh',
        'measured_session_p50_battery_kwh',
        'nominal_direct_or_15min_feasible',
        'measured_direct_or_p50_feasible', 'nominal_false_safe_p50',
        'charge_essential_nominal_feasible',
        'false_safe_reference_sessions_of_447',
        'false_safe_reference_session_fraction',
        'actual_emergency_ev_charging_observed'
    ]
    gztemp = EVENTS_GZ.with_name(EVENTS_GZ.name + '.tmp')
    need(not gztemp.exists(), 'EVENT_TEMP_ALREADY_EXISTS')
    aggregated = {}
    holdout_rows_written = 0
    try:
        with gztemp.open('wb') as binary:
            with gzip.GzipFile(fileobj=binary, filename='', mode='wb', mtime=0) as zipped:
                with io.TextIOWrapper(zipped, encoding='utf-8', newline='') as text_stream:
                    detail_writer = csv.DictWriter(text_stream, fieldnames=detail_cols,
                                                   lineterminator='\n')
                    detail_writer.writeheader()
                    for (road, site), events in sorted(bymask.items()):
                        for profile, soc, dwell in grid:
                            cfg = h['profiles'][profile]
                            cap = num(cfg['battery_kwh'])
                            floor = cap * num(cfg['reserve_soc_fraction'])
                            traction = num(cfg['traction_kwh_per_km'])
                            aux = num(cfg['scene_aux_kw']) * dwell / 60.0
                            initial = cap * soc
                            groups = {split: new_aggregate()
                                      for split in ('all', 'train', 'holdout')}
                            for event in events:
                                eligible = event['postincident_dc_opportunity'] == 'YES'
                                forward = back = math.inf
                                if eligible:
                                    station = str(int(event['adapted_station_proxy']))
                                    dc = event['nearest_eligible_dc_source_id']
                                    need(bool(dc), 'ELIGIBLE_WITHOUT_DC_ID')
                                    forward = num(event['station_incident_dc_precharge_path_m'])
                                    back = geom.get((road, station, dc), math.inf)
                                    need(math.isfinite(back),
                                         'TOPOLOGICAL_DC_RETURN_NOT_REACHABLE')
                                else:
                                    need(not event['nearest_eligible_dc_source_id'],
                                         'INELIGIBLE_WITH_DC_ID')
                                direct_str = event['direct_nocharge_roundtrip_m']
                                direct_m = num(direct_str) if direct_str else math.inf
                                direct_safe = math.isfinite(direct_m) and (
                                    traction * direct_m / 1000 + aux <=
                                    initial - floor + 1e-10)
                                arr = initial - (traction * forward / 1000 + aux)
                                arr_safe = eligible and arr >= floor - 1e-10
                                return_cost = traction * back / 1000
                                req = max(0.0, floor + return_cost - arr) if (
                                    math.isfinite(back) and math.isfinite(arr)) else math.inf
                                headroom = cap - arr
                                capacity = (arr_safe and math.isfinite(back) and
                                            req <= headroom + 1e-10)
                                need_charge = capacity and req > 1e-8
                                nocharge_dc = capacity and not need_charge
                                percentile_complete = {
                                    tag: capacity and req <= amount + 1e-9
                                    for tag, amount in measured.items()
                                }
                                session_successes = (
                                    len(battery) - bisect.bisect_left(battery, req - 1e-9)
                                    if capacity else 0
                                )
                                nominal_charge = capacity and req <= NOMINAL_KWH + 1e-9
                                nominal_direct = direct_safe or nominal_charge
                                measured_direct = direct_safe or percentile_complete['p50']
                                false_safe = nominal_direct and not measured_direct
                                false_safe_sessions = (
                                    len(battery) - session_successes
                                    if nominal_direct and not direct_safe else 0
                                )
                                charge_essential = (need_charge and not direct_safe and
                                                    nominal_charge)
                                reverse_flip = measured_direct and not nominal_direct
                                need(not reverse_flip and
                                     (not false_safe or charge_essential) and
                                     (not direct_safe or not false_safe_sessions),
                                     'COUNTERFACTUAL_MONOTONICITY_VIOLATION')
                                contribution = {
                                    'events': 1,
                                    'dc_topology_opportunities': int(eligible),
                                    'reserve_safe_dc_arrivals': int(arr_safe),
                                    'return_leg_reachable_with_capacity': int(capacity),
                                    'dc_stops_requiring_charge': int(need_charge),
                                    'dc_stops_not_requiring_charge': int(nocharge_dc),
                                    'direct_nocharge_reserve_safe': int(direct_safe),
                                    'one_15min_session_p10_completion': int(percentile_complete['p10']),
                                    'one_15min_session_p50_completion': int(percentile_complete['p50']),
                                    'one_15min_session_p90_completion': int(percentile_complete['p90']),
                                    'direct_or_one_15min_p50_completion': int(measured_direct),
                                    'mean_session_success_sum': session_successes,
                                    'nominal_direct_or_15min_completion': int(nominal_direct),
                                    'measured_direct_or_p50_completion': int(measured_direct),
                                    'false_safe_direct_or_p50': int(false_safe),
                                    'false_safe_direct_or_p10': int(nominal_direct and not
                                                                   (direct_safe or percentile_complete['p10'])),
                                    'false_safe_direct_or_p90': int(nominal_direct and not
                                                                   (direct_safe or percentile_complete['p90'])),
                                    'measured_feasible_nominal_infeasible': int(reverse_flip),
                                    'charge_essential_nominal_feasible': int(charge_essential),
                                    'false_safe_reference_session_sum_over_447': false_safe_sessions
                                }
                                for split in ('all', event['temporal_split']):
                                    groups[split].update(contribution)
                                if event['temporal_split'] == 'holdout':
                                    detail_writer.writerow({
                                        'road_mask_id': road, 'site_mask_id': site,
                                        'incident_number': event['incident_number'],
                                        'temporal_split': 'holdout', 'profile': profile,
                                        'initial_soc_fraction': f'{soc:.6f}',
                                        'scene_dwell_min': dwell,
                                        'postincident_dc_opportunity': event['postincident_dc_opportunity'],
                                        'direct_nocharge_reserve_safe': int(direct_safe),
                                        'reserve_safe_dc_arrival': int(arr_safe),
                                        'capacity_eligible_dc_return': int(capacity),
                                        'charge_required_kwh': f'{req:.9f}' if math.isfinite(req) else '',
                                        'nominal_battery_kwh': f'{NOMINAL_KWH:.6f}',
                                        'measured_session_p50_battery_kwh': f"{measured['p50']:.9f}",
                                        'nominal_direct_or_15min_feasible': int(nominal_direct),
                                        'measured_direct_or_p50_feasible': int(measured_direct),
                                        'nominal_false_safe_p50': int(false_safe),
                                        'charge_essential_nominal_feasible': int(charge_essential),
                                        'false_safe_reference_sessions_of_447': false_safe_sessions,
                                        'false_safe_reference_session_fraction':
                                            f'{false_safe_sessions / len(battery):.9f}',
                                        'actual_emergency_ev_charging_observed': 'NO'
                                    })
                                    holdout_rows_written += 1
                            for split, sums in groups.items():
                                ix = groupkey(road, site, profile, soc, dwell, split)
                                need(ix not in aggregated, 'DUPLICATE_COMPUTED_SUMMARY')
                                aggregated[ix] = sums
                        print('MASK_COMPLETE:', road, site, 'HOLDOUT_ROWS:',
                              holdout_rows_written, flush=True)

        need(len(aggregated) == 8568 and set(aggregated) == set(baseline),
             'BASELINE_GRID_NOT_IDENTICAL')
        need(holdout_rows_written == 119 * 24 * 512,
             'HOLDOUT_EVENT_CELL_COUNT_CHANGED')
        mismatches = []
        max_mean_error = 0.0
        for key, agg in aggregated.items():
            ref = baseline[key]
            if agg['events'] != int(ref['events']):
                mismatches.append((key, 'events', agg['events'], ref['events']))
            for col in OLD_COLUMNS:
                if agg[col] != int(ref[col]):
                    mismatches.append((key, col, agg[col], ref[col]))
            mean_calculated = agg['mean_session_success_sum'] / len(battery)
            err = abs(mean_calculated - num(ref['mean_completion_count_across_447_session_medians']))
            max_mean_error = max(max_mean_error, err)
            if err > 0.000002:
                mismatches.append((key, 'mean_session_success', mean_calculated,
                                   ref['mean_completion_count_across_447_session_medians']))
        print('ORIGINAL_18R_REPLAY_MISMATCHES:', len(mismatches), flush=True)
        for failure in mismatches[:12]:
            print('REPLAY_MISMATCH:', repr(failure), flush=True)
        need(not mismatches, 'ORIGINAL_18R_REPLAY_FAILED_NO_RESULT_RELEASE')

        columns = ['road_mask_id', 'site_mask_id', 'profile',
                   'initial_soc_fraction', 'scene_dwell_min', 'temporal_split',
                   'events', 'dc_stops_requiring_charge', 'direct_nocharge_reserve_safe',
                   'charge_essential_nominal_feasible',
                   'nominal_direct_or_15min_completion',
                   'measured_direct_or_p50_completion', 'false_safe_direct_or_p50',
                   'false_safe_direct_or_p10', 'false_safe_direct_or_p90',
                   'false_safe_fraction_of_all_selected_events',
                   'false_safe_fraction_of_charge_essential_nominal_feasible',
                   'mean_false_safe_count_across_447_reference_sessions',
                   'measured_feasible_nominal_infeasible']
        table_rows = []
        profile_totals = defaultdict(Counter)
        overall = Counter()
        for key, agg in sorted(aggregated.items()):
            road, site, profile, soc, dwell, split = key
            if split != 'holdout':
                continue
            charge_denom = agg['charge_essential_nominal_feasible']
            row = {
                'road_mask_id': road, 'site_mask_id': site, 'profile': profile,
                'initial_soc_fraction': f'{soc:.6f}', 'scene_dwell_min': dwell,
                'temporal_split': 'holdout', 'events': agg['events'],
                'dc_stops_requiring_charge': agg['dc_stops_requiring_charge'],
                'direct_nocharge_reserve_safe': agg['direct_nocharge_reserve_safe'],
                'charge_essential_nominal_feasible': charge_denom,
                'nominal_direct_or_15min_completion': agg['nominal_direct_or_15min_completion'],
                'measured_direct_or_p50_completion': agg['measured_direct_or_p50_completion'],
                'false_safe_direct_or_p50': agg['false_safe_direct_or_p50'],
                'false_safe_direct_or_p10': agg['false_safe_direct_or_p10'],
                'false_safe_direct_or_p90': agg['false_safe_direct_or_p90'],
                'false_safe_fraction_of_all_selected_events':
                    f"{agg['false_safe_direct_or_p50'] / agg['events']:.9f}",
                'false_safe_fraction_of_charge_essential_nominal_feasible':
                    f"{agg['false_safe_direct_or_p50'] / charge_denom:.9f}"
                    if charge_denom else '',
                'mean_false_safe_count_across_447_reference_sessions':
                    f"{agg['false_safe_reference_session_sum_over_447'] / len(battery):.9f}",
                'measured_feasible_nominal_infeasible': agg['measured_feasible_nominal_infeasible']
            }
            table_rows.append(row)
            profile_totals[profile].update(agg)
            overall.update(agg)
        need(len(table_rows) == 2856 and overall['events'] == holdout_rows_written,
             'HOLDOUT_TABLE_AGGREGATION_CHANGED')
        need(overall['measured_feasible_nominal_infeasible'] == 0,
             'MONOTONICITY_NEGATIVE_CONTROL_FAILED')

        gzip_state = 'CREATED'
        if EVENTS_GZ.exists():
            need(EVENTS_GZ.stat().st_size == gztemp.stat().st_size and
                 sha(EVENTS_GZ) == sha(gztemp),
                 'REFUSE_NONIDENTICAL_EXISTING_EVENT_FILE')
            gzip_state = 'IDENTICAL_REUSED'
            gztemp.unlink()
        else:
            os.replace(gztemp, EVENTS_GZ)

        table_state = write_once(TABLE, csv_bytes(table_rows, columns))
        outcome = {
            'stage': '0.19L',
            'status': 'SEATTLE_HOLDOUT_PAIRED_NOMINAL_MEASURED_MISSION_REPLAY_AUDITED',
            'source19k_sha256': sha(K),
            'source18r_audit_sha256': sha(ORIGINAL),
            'source18r_engine_sha256': LOCK_ENGINE,
            'source18m_event_sha256': sha(event_path),
            'source18m_audit_sha256': sha(mpath),
            'source18h_profiles_sha256': sha(hpath),
            'source18r_directed_returns_sha256': sha(return_path),
            'source18r_scenario_summary_sha256': sha(summary_path),
            'source18r_reference_sessions_sha256': sha(session_path),
            'old_summary_scenario_rows_reproduced': len(aggregated),
            'old_summary_mismatch_count': len(mismatches),
            'old_summary_max_measured_session_mean_absolute_error': max_mean_error,
            'road_site_masks': len(bymask),
            'distinct_selected_holdout_events_per_mask': 512,
            'holdout_scenario_rows': len(table_rows),
            'holdout_scenario_event_cells': holdout_rows_written,
            'external_reference_epfl_sessions': len(battery),
            'nominal_50kw_15min_battery_energy_eta090_kwh': NOMINAL_KWH,
            'measured_reference_eta090_p10_p50_p90_kwh': measured,
            'holdout_profile_totals_repeated_cells': {
                p: dict(counts) for p, counts in sorted(profile_totals.items())
            },
            'holdout_overall_totals_repeated_cells': dict(overall),
            'primary_outcome':
                'nominal_direct_or_15min_feasible AND NOT measured_direct_or_p50_feasible',
            'primary_denominator':
                'charge_essential_nominal_feasible, excluding reserve-safe direct alternatives',
            'unit_of_measure':
                'modelled scenario-event cell; repeated incidents and masks are not independent',
            'session_fraction_interpretation':
                'finite external EPFL reference-energy sensitivity, not a fleet failure probability',
            'no_observed_seattle_electric_emergency_vehicle_missions': True,
            'no_observed_live_charger_compatibility_or_queueing': True,
            'no_independent_mask_based_inferential_confidence_intervals': True,
            'holdout_scenario_csv': str(TABLE.relative_to(R)),
            'holdout_scenario_csv_sha256': sha(TABLE),
            'holdout_event_csv_gzip': str(EVENTS_GZ.relative_to(R)),
            'holdout_event_csv_gzip_sha256': sha(EVENTS_GZ),
            'source_data_modified': False,
            'previous_results_modified': False,
            'manuscript_modified': False
        }
        audit_state = write_once(OUT, (json.dumps(outcome, ensure_ascii=False,
                                                  indent=2, sort_keys=True) + '\n').encode('utf-8'))
        print('========== FINAL STAGE 0.19L ==========', flush=True)
        print('STATUS:', outcome['status'])
        print('ORIGINAL_18R_SCENARIO_ROWS_REPRODUCED:', len(aggregated))
        print('ORIGINAL_18R_MISMATCHES:', len(mismatches))
        print('HOLDOUT_REPEATED_SCENARIO_EVENT_CELLS:', holdout_rows_written)
        print('HOLDOUT_NOMINAL_FEASIBLE:', overall['nominal_direct_or_15min_completion'])
        print('HOLDOUT_MEASURED_P50_FEASIBLE:', overall['measured_direct_or_p50_completion'])
        print('HOLDOUT_P50_FALSE_SAFE:', overall['false_safe_direct_or_p50'])
        print('HOLDOUT_CHARGE_ESSENTIAL_NOMINAL_FEASIBLE:',
              overall['charge_essential_nominal_feasible'])
        print('NEGATIVE_CONTROL_REVERSE_FLIPS:',
              overall['measured_feasible_nominal_infeasible'])
        for profile, counts in sorted(profile_totals.items()):
            print('PROFILE_HOLDOUT_FALSE_SAFE:', profile,
                  counts['false_safe_direct_or_p50'], 'OF_CHARGE_ESSENTIAL:',
                  counts['charge_essential_nominal_feasible'])
        print('EVENT_FILE:', gzip_state, 'SHA256:', sha(EVENTS_GZ))
        print('SCENARIO_FILE:', table_state, 'SHA256:', sha(TABLE))
        print('AUDIT_FILE:', audit_state, 'SHA256:', sha(OUT))
        print('ACTUAL_FIELD_MISSION_OBSERVED: NO')
        print('RAW_DATA_MODIFIED: NO')
        print('PREVIOUS_RESULTS_MODIFIED: NO')
        print('MANUSCRIPT_MODIFIED: NO')
        print('========== REPORT END ==========', flush=True)
    finally:
        if gztemp.exists():
            gztemp.unlink()


if __name__ == '__main__':
    main()
