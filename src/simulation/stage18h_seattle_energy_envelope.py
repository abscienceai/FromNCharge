#!/usr/bin/env python3
"""FromNCharge Stage 0.18H — Seattle transferable battery-energy envelope pilot.

Source: audited 0.18G Seattle directed same-station roundtrips.
Vehicle assumption contract: audited 0.17N San Francisco scenario grid.
No real-world EV missions, historical origins or operational charging asserted.
"""
import csv
import hashlib
import io
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
TAB = ROOT / 'results/tables'
G_AUDIT = TAB / 'stage18g_seattle_directed_roundtrip_audit.json'
SF_AUDIT = TAB / 'stage17n_sf_precharge_energy_feasibility_audit.json'
EVENT_OUT = TAB / 'stage18h_seattle_energy_event_scenarios.csv'
SCENARIO_OUT = TAB / 'stage18h_seattle_energy_scenario_summary.csv'
AUDIT_OUT = TAB / 'stage18h_seattle_energy_envelope_audit.json'

# Explicitly inherited, NOT fitted to Seattle operations.
PROFILES = {
    'scenario_M': {
        'battery_kwh': 140.0,
        'traction_kwh_per_km': 0.65,
        'scene_aux_kw': 2.5,
        'reserve_soc_fraction': 0.15,
        'reference_initial_soc_fraction': 0.15,
    },
    'scenario_H': {
        'battery_kwh': 240.0,
        'traction_kwh_per_km': 1.20,
        'scene_aux_kw': 5.0,
        'reserve_soc_fraction': 0.20,
        'reference_initial_soc_fraction': 0.25,
    },
}
SOCS = (0.10, 0.15, 0.20, 0.25, 0.30, 0.50)
DWELLS_MIN = (30, 90)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def audit_json(path, expected):
    if not path.is_file():
        raise RuntimeError('Missing source audit: ' + str(path))
    obj = json.loads(path.read_text(encoding='utf-8'))
    if obj.get('status') != expected:
        raise RuntimeError('Unexpected source status: ' + str(path))
    return obj


def audited_rows(audit, path_field, hash_field):
    p = ROOT / audit[path_field]
    if not p.is_file() or sha(p) != audit[hash_field]:
        raise RuntimeError('Source CSV hash mismatch: ' + str(p))
    with p.open('r', encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def assert_close(actual, expected, label, tolerance=0.00005):
    if not math.isclose(actual, expected, rel_tol=0, abs_tol=tolerance):
        raise RuntimeError(
            f'{label}: observed={actual}, expected={expected}'
        )


def f6(x):
    return f'{x:.6f}'


def immutable_csv(rows, path):
    if not rows:
        raise RuntimeError('Empty output CSV: ' + str(path))
    text = io.StringIO(newline='')
    writer = csv.DictWriter(text, fieldnames=list(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return immutable_save(path, text.getvalue().encode('utf-8'))


def immutable_save(path, payload):
    if path.exists():
        if path.read_bytes() != payload:
            raise RuntimeError('Different output exists; not overwriting: ' + str(path))
        return 'IDENTICAL_REUSED'
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(payload)
    tmp.replace(path)
    return 'CREATED'


def check_sf_model(sf):
    grid = audited_rows(sf, 'scenario_summary_csv', 'scenario_summary_sha256')
    triples = set()
    reference_by_profile = defaultdict(set)
    for row in grid:
        if (row.get('cohort') or '').strip().lower() != 'all':
            continue
        profile = row['vehicle_profile']
        if profile not in PROFILES:
            raise RuntimeError('Unexpected SF profile: ' + profile)
        soc = round(float(row['initial_soc_fraction']), 6)
        dwell = int(float(row['scene_dwell_minutes']))
        reserve = float(row['reserve_soc_fraction'])
        assert_close(
            reserve, PROFILES[profile]['reserve_soc_fraction'],
            'SF reserve fraction ' + profile
        )
        if soc not in SOCS or dwell not in DWELLS_MIN:
            raise RuntimeError('Unexpected SF grid value')
        key = (profile, soc, dwell)
        if key in triples:
            raise RuntimeError('Duplicate SF all-cohort scenario: ' + str(key))
        triples.add(key)
        if str(row.get('reference_initial_soc', '')).upper() == 'YES':
            reference_by_profile[profile].add(soc)

    expected = {
        (p, s, d)
        for p in PROFILES for s in SOCS for d in DWELLS_MIN
    }
    if triples != expected:
        raise RuntimeError(
            'SF scenario grid differs from declared 24-case contract. '
            f'Missing={len(expected-triples)}, extra={len(triples-expected)}'
        )
    if int(sf.get('simulation_scenarios', 24)) != 24:
        raise RuntimeError('SF source scenario count differs')
    for profile in PROFILES:
        if reference_by_profile[profile] != {
            PROFILES[profile]['reference_initial_soc_fraction']
        }:
            raise RuntimeError(
                'SF reference SOC flag mismatch: ' + profile
            )

    # Verify numerical model parameters independently in the audited
    # SF event-level reference file; do not use Seattle to fit them.
    source = ROOT / sf['reference_event_csv']
    if not source.is_file() or sha(source) != sf['reference_event_sha256']:
        raise RuntimeError('SF reference event source SHA256 mismatch')
    counts = Counter()
    with source.open('r', encoding='utf-8-sig', newline='') as f:
        for row in csv.DictReader(f):
            profile = row.get('profile', '')
            if profile not in PROFILES or counts[profile] >= 30:
                continue
            if not row.get('modelled_total_energy_kwh') or not row.get('roundtrip_km'):
                continue
            cfg = PROFILES[profile]
            km = float(row['roundtrip_km'])
            dwell = float(row['scene_dwell_minutes'])
            energy = cfg['traction_kwh_per_km'] * km + cfg['scene_aux_kw'] * dwell/60.0
            assert_close(
                float(row['modelled_total_energy_kwh']), energy,
                'SF reference total energy ' + profile, 0.00005
            )
            assert_close(
                float(row['modelled_traction_energy_kwh']),
                cfg['traction_kwh_per_km'] * km,
                'SF reference traction ' + profile, 0.00005
            )
            assert_close(
                float(row['modelled_scene_aux_energy_kwh']),
                cfg['scene_aux_kw'] * dwell/60.0,
                'SF reference auxiliary ' + profile, 0.00005
            )
            assert_close(
                float(row['initial_energy_kwh']),
                cfg['battery_kwh'] * float(row['initial_soc_fraction']),
                'SF battery capacity contract ' + profile, 0.00005
            )
            assert_close(
                float(row['reserve_energy_kwh']),
                cfg['battery_kwh'] * cfg['reserve_soc_fraction'],
                'SF reserve energy ' + profile, 0.00005
            )
            counts[profile] += 1
            if all(counts[p] >= 30 for p in PROFILES):
                break

    if any(counts[p] == 0 for p in PROFILES):
        raise RuntimeError(
            'Could not verify both profile formulas against SF reference events: '
            + repr(dict(counts))
        )
    print('SF_17N_PROFILE_GRID: 24 CASES VERIFIED', flush=True)
    print('SF_REFERENCE_ENERGY_FORMULA_CHECKS:', dict(counts), flush=True)
    return counts


def load_seattle_events(g):
    rows = audited_rows(g, 'event_summary_csv', 'event_summary_sha256')
    if (
        len(rows) != 1024
        or int(g['candidate_station_count']) != 33
        or int(g['directional_station_event_pairs']) != 33792
        or int(g['reachability_counts']['events_with_roundtrip']) != 1024
    ):
        raise RuntimeError('Seattle routing pilot cohort changed')
    if Counter(r['temporal_split'] for r in rows) != {
        'train': 512, 'holdout': 512
    }:
        raise RuntimeError('Seattle pilot split changed')
    if len({r['incident_number'] for r in rows}) != 1024:
        raise RuntimeError('Duplicate Seattle incident ID')
    checked = []
    changed_count = 0
    for r in rows:
        for key in (
            'actual_2025_departure_station_observed',
            'electric_vehicle_mission_observed',
            'road_access_permission_verified'
        ):
            if r[key] != 'NO':
                raise RuntimeError('Unexpected observed-fleet claim: ' + key)
        if int(r['bidirectionally_reachable_same_stations']) != 33:
            raise RuntimeError('Pilot directional reachability changed')
        km = float(r['minimum_same_station_roundtrip_total_m']) / 1000
        out_km = (
            float(r['outbound_best_m'])
            + float(r['outbound_best_station_return_m'])
        ) / 1000
        if not (math.isfinite(km) and math.isfinite(out_km)) or km < 0:
            raise RuntimeError('Invalid Seattle route geometry')
        if out_km + 0.00001 < km:
            raise RuntimeError('Roundtrip minimum worse than outbound-only assignment')
        changed = (
            r['outbound_best_station_number']
            != r['minimum_same_station_roundtrip_station_number']
        )
        if changed != (r['outbound_best_equals_roundtrip_best'] == 'NO'):
            raise RuntimeError('Seattle station assignment flag inconsistent')
        changed_count += int(changed)
        checked.append((r, km, out_km, changed))
    if changed_count != g['reachability_counts']['outbound_best_differs_from_roundtrip_best']:
        raise RuntimeError('Assignment-change count differs from 18G')
    print('SEATTLE_18G_GEOMETRY_EVENTS: 1024 VERIFIED', flush=True)
    print('STATION_ASSIGNMENT_CHANGED:', changed_count, flush=True)
    return checked


def main():
    print('========== FROMNCHARGE STAGE 0.18H ==========', flush=True)
    g = audit_json(
        G_AUDIT,
        'SEATTLE_33_STATION_1024_INCIDENT_DIRECTED_ROUNDTRIP_PILOT_AUDITED'
    )
    sf = audit_json(
        SF_AUDIT,
        'SF_COUNTERFACTUAL_PRECHARGE_ENERGY_ENVELOPE_VERIFIED'
    )
    upstream_f = TAB / 'stage18f_seattle_road_semantics_audit.json'
    if sha(upstream_f) != g['upstream_18f_sha256']:
        raise RuntimeError('18G/18F lineage mismatch')
    crosschecks = check_sf_model(sf)
    events = load_seattle_events(g)

    result_rows = []
    summaries = []
    for profile, cfg in PROFILES.items():
        cap = cfg['battery_kwh']
        reserve = cap * cfg['reserve_soc_fraction']
        for dwell in DWELLS_MIN:
            for soc in SOCS:
                initial = cap * soc
                physical = 0
                reserve_count = 0
                outbound_physical = 0
                outbound_reserve = 0
                split_counts = defaultdict(Counter)
                modelled_energies = []
                improvements = []
                for r, km, out_km, changed in events:
                    aux = cfg['scene_aux_kw'] * dwell / 60.0
                    traction = cfg['traction_kwh_per_km'] * km
                    energy = traction + aux
                    energy_out = cfg['traction_kwh_per_km'] * out_km + aux
                    improvement = max(0.0, energy_out - energy)
                    remain = initial - energy
                    remain_out = initial - energy_out
                    phys = remain >= -1e-10
                    reserved = remain >= reserve - 1e-10
                    phys_out = remain_out >= -1e-10
                    reserved_out = remain_out >= reserve - 1e-10
                    physical += int(phys)
                    reserve_count += int(reserved)
                    outbound_physical += int(phys_out)
                    outbound_reserve += int(reserved_out)
                    split_counts[r['temporal_split']]['n'] += 1
                    split_counts[r['temporal_split']]['reserve_safe'] += int(reserved)
                    split_counts[r['temporal_split']]['physical'] += int(phys)
                    modelled_energies.append(energy)
                    improvements.append(improvement)
                    result_rows.append({
                        'incident_number': r['incident_number'],
                        'temporal_split': r['temporal_split'],
                        'exploratory_call_category': r['exploratory_call_category'],
                        'vehicle_profile_scenario': profile,
                        'initial_soc_fraction': f6(soc),
                        'reserve_soc_fraction': f6(cfg['reserve_soc_fraction']),
                        'scene_dwell_minutes_assumed': dwell,
                        'min_roundtrip_station_proxy':
                            r['minimum_same_station_roundtrip_station_number'],
                        'outbound_shortest_station_proxy':
                            r['outbound_best_station_number'],
                        'proxy_assignment_changed': 'YES' if changed else 'NO',
                        'minimum_same_station_roundtrip_km': f6(km),
                        'outbound_best_station_roundtrip_km': f6(out_km),
                        'battery_capacity_assumed_kwh': f6(cap),
                        'traction_kwh_per_km_assumed': f6(cfg['traction_kwh_per_km']),
                        'scene_aux_kw_assumed': f6(cfg['scene_aux_kw']),
                        'initial_energy_kwh': f6(initial),
                        'reserve_floor_kwh': f6(reserve),
                        'traction_energy_modelled_kwh': f6(traction),
                        'scene_aux_energy_modelled_kwh': f6(aux),
                        'total_mission_energy_modelled_kwh': f6(energy),
                        'remaining_energy_modelled_kwh': f6(remain),
                        'reserve_shortfall_kwh': f6(max(0., reserve-remain)),
                        'physical_zero_floor_feasible': 'YES' if phys else 'NO',
                        'reserve_floor_feasible': 'YES' if reserved else 'NO',
                        'outbound_shortest_choice_reserve_floor_feasible':
                            'YES' if reserved_out else 'NO',
                        'roundtrip_reassignment_energy_saving_kwh': f6(improvement),
                        'observed_2025_dispatch_origin': 'NO',
                        'observed_electric_emergency_mission': 'NO',
                        'observed_real_world_charger_availability': 'NO',
                    })
                n = len(events)
                if sum(split_counts[k]['n'] for k in split_counts) != n:
                    raise RuntimeError('Seattle split reconciliation failed')
                ordered = sorted(modelled_energies)
                summaries.append({
                    'profile': profile,
                    'initial_soc_fraction': f6(soc),
                    'reserve_soc_fraction': f6(cfg['reserve_soc_fraction']),
                    'scene_dwell_minutes': dwell,
                    'pilot_events': n,
                    'train_events': split_counts['train']['n'],
                    'holdout_events': split_counts['holdout']['n'],
                    'physical_zero_floor_feasible_events': physical,
                    'reserve_floor_feasible_events': reserve_count,
                    'reserve_feasible_train_events': split_counts['train']['reserve_safe'],
                    'reserve_feasible_holdout_events': split_counts['holdout']['reserve_safe'],
                    'reserve_feasible_pct_of_pilot': f6(100 * reserve_count / n),
                    'outbound_choice_reserve_feasible_events': outbound_reserve,
                    'reserve_safe_event_gain_of_roundtrip_minimization':
                        reserve_count-outbound_reserve,
                    'physical_feasible_outbound_choice_events': outbound_physical,
                    'mean_modelled_energy_kwh': f6(sum(ordered)/n),
                    'median_modelled_energy_kwh': f6((ordered[(n-1)//2]+ordered[n//2])/2),
                    'p90_modelled_energy_kwh': f6(ordered[math.ceil(.9*n)-1]),
                    'mean_roundtrip_minimization_energy_saving_kwh': f6(sum(improvements)/n),
                    'station_assignment_changed_events':
                        g['reachability_counts']['outbound_best_differs_from_roundtrip_best'],
                    'pilot_nonrepresentative_balanced_train_holdout_sample': 'YES',
                    'real_world_mission_success_observed': 'NO'
                })
                print(
                    'SCENARIO:', profile, 'SOC:', soc,
                    'DWELL_MIN:', dwell,
                    'RESERVE_SAFE:', reserve_count, '/', n,
                    'GAIN_OVER_OUTBOUND:', reserve_count-outbound_reserve,
                    flush=True
                )

    if len(summaries) != 24 or len(result_rows) != 24576:
        raise RuntimeError('Unexpected scenario dimensions')
    if any(int(r['reserve_safe_event_gain_of_roundtrip_minimization']) < 0 for r in summaries):
        raise RuntimeError('Roundtrip minimization unexpectedly loses feasible missions')

    event_status = immutable_csv(result_rows, EVENT_OUT)
    summary_status = immutable_csv(summaries, SCENARIO_OUT)
    report = {
        'stage': '0.18H',
        'status': 'SEATTLE_24_SCENARIO_TRANSFERRED_ENERGY_ENVELOPE_PILOT_AUDITED',
        'source_18g_audit_sha256': sha(G_AUDIT),
        'source_17n_audit_sha256': sha(SF_AUDIT),
        'sf_profile_formula_crosscheck_rows': dict(crosschecks),
        'source_route_events_sha256': g['event_summary_sha256'],
        'source_sf_scenario_summary_sha256': sf['scenario_summary_sha256'],
        'source_sf_reference_events_sha256': sf['reference_event_sha256'],
        'profiles': PROFILES,
        'soc_grid': list(SOCS),
        'dwell_minutes_grid': list(DWELLS_MIN),
        'scenario_count': len(summaries),
        'event_scenario_rows': len(result_rows),
        'pilot_incidents': len(events),
        'candidate_station_proxies': 33,
        'station_assignment_changed_events':
            g['reachability_counts']['outbound_best_differs_from_roundtrip_best'],
        'event_csv': str(EVENT_OUT.relative_to(ROOT)),
        'event_csv_sha256': sha(EVENT_OUT),
        'summary_csv': str(SCENARIO_OUT.relative_to(ROOT)),
        'summary_csv_sha256': sha(SCENARIO_OUT),
        'scientific_contract': {
            'geometry': 'minimum directed same-station roundtrip of contemporary GIS reference stations on OSM road graph',
            'energy_formula': 'traction_kWh_per_km*roundtrip_km + scene_aux_kW*dwell_min/60',
            'battery_energy_kwh': 'capacity_kwh*starting_soc_fraction',
            'reserve_feasible': 'battery_energy_kwh - modelled_energy_kwh >= battery_capacity_kwh*reserve_fraction',
            'vehicle_profiles_are_san_francisco_model_assumptions_transferred_not_calibrated_seattle_ev_fleets': True,
            'observed_vehicle_origins': False,
            'observed_real_world_ev_missions': False,
            'observed_operational_charging': False,
            'charging_route_or_road_outage_modelled': False,
            'pilot_is_balanced_512_train_512_holdout_not_random_city_representative': True,
            'observed_road_access_permissions': False,
            'raw_data_modified': False,
            'previous_results_modified': False,
            'manuscript_modified': False
        }
    }
    audit_status = immutable_save(
        AUDIT_OUT,
        (json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2)+'\n').encode('utf-8')
    )
    print('\n========== FINAL 0.18H ==========', flush=True)
    print('STATUS:', report['status'])
    print('SCENARIOS:', report['scenario_count'])
    print('EVENT_SCENARIO_ROWS:', report['event_scenario_rows'])
    print('STATION_ASSIGNMENT_CHANGED:', report['station_assignment_changed_events'])
    print('EVENT_CSV_STATUS:', event_status)
    print('SUMMARY_CSV_STATUS:', summary_status)
    print('AUDIT_STATUS:', audit_status)
    print('EVENT_CSV_SHA256:', sha(EVENT_OUT))
    print('SUMMARY_CSV_SHA256:', sha(SCENARIO_OUT))
    print('AUDIT_SHA256:', sha(AUDIT_OUT))
    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('OBSERVED_EV_MISSIONS_CLAIMED: NO')
    print('========== REPORT END ==========', flush=True)


if __name__ == '__main__':
    main()
