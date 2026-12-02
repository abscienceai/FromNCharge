#!/usr/bin/env python3
"""FromNCharge 0.18I: Paired Seattle station-choice SOC threshold audit.

Only audited 0.18G/0.18H data are used.
No actual dispatch origins, observed EV missions, new road closures
or representative-city inference are asserted.
"""
import csv
import hashlib
import io
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

G = T / 'stage18g_seattle_directed_roundtrip_audit.json'
H = T / 'stage18h_seattle_energy_envelope_audit.json'

EVENT_OUT = T / 'stage18i_seattle_continuous_soc_thresholds.csv'
GROUP_OUT = T / 'stage18i_seattle_paired_threshold_summary.csv'
AUDIT_OUT = T / 'stage18i_seattle_paired_mechanism_audit.json'


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1048576), b''):
            h.update(block)
    return h.hexdigest()


def checked_audit(path, status):
    if not path.is_file():
        raise RuntimeError('Missing audit: ' + str(path))

    d = json.loads(path.read_text(encoding='utf-8'))

    if d.get('status') != status:
        raise RuntimeError('Unexpected audit status: ' + str(path))

    return d


def checked_csv(rel, expected):
    p = ROOT / rel

    if not p.is_file() or sha(p) != expected:
        raise RuntimeError('Source SHA256 mismatch: ' + str(p))

    with p.open(newline='', encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))


def close(a, b, label, tolerance=0.00002):
    if not math.isclose(
        float(a),
        float(b),
        abs_tol=tolerance,
        rel_tol=0
    ):
        raise RuntimeError(
            f'{label}: {a} vs {b}'
        )


def csv_bytes(rows):
    if not rows:
        raise RuntimeError('Refusing empty CSV')

    out = io.StringIO(newline='')

    writer = csv.DictWriter(
        out,
        fieldnames=list(rows[0]),
        lineterminator='\n'
    )

    writer.writeheader()
    writer.writerows(rows)

    return out.getvalue().encode('utf-8')


def save_immutable(path, payload):
    if path.exists():
        if path.read_bytes() != payload:
            raise RuntimeError(
                'Existing output differs; not overwriting: '
                + str(path)
            )
        return 'IDENTICAL_REUSED'

    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(payload)
    tmp.replace(path)

    return 'CREATED'


def percentile(values, fraction):
    if not values:
        raise RuntimeError('Empty percentile input')

    s = sorted(values)
    pos = (len(s) - 1) * fraction
    index = math.floor(pos)
    alpha = pos - index

    return (
        s[index] * (1 - alpha)
        + s[min(index + 1, len(s) - 1)] * alpha
    )


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18I ==========',
        flush=True
    )

    g = checked_audit(
        G,
        'SEATTLE_33_STATION_1024_INCIDENT_DIRECTED_ROUNDTRIP_PILOT_AUDITED'
    )

    h = checked_audit(
        H,
        'SEATTLE_24_SCENARIO_TRANSFERRED_ENERGY_ENVELOPE_PILOT_AUDITED'
    )

    if h['source_18g_audit_sha256'] != sha(G):
        raise RuntimeError('18G/18H lineage mismatch')

    if h['source_route_events_sha256'] != g['event_summary_sha256']:
        raise RuntimeError('18H route source mismatch')

    if (
        int(g['directional_station_event_pairs']) != 33792
        or int(h['event_scenario_rows']) != 24576
        or int(h['scenario_count']) != 24
        or int(h['pilot_incidents']) != 1024
    ):
        raise RuntimeError('Experiment dimensions changed')

    routes = checked_csv(
        g['event_summary_csv'],
        g['event_summary_sha256']
    )

    pairs = checked_csv(
        g['station_event_csv'],
        g['station_event_sha256']
    )

    events = checked_csv(
        h['event_csv'],
        h['event_csv_sha256']
    )

    summaries = checked_csv(
        h['summary_csv'],
        h['summary_csv_sha256']
    )

    if [
        len(routes), len(pairs), len(events), len(summaries)
    ] != [1024, 33792, 24576, 24]:
        raise RuntimeError('Source CSV row count mismatch')

    if set(h['profiles']) != {'scenario_M', 'scenario_H'}:
        raise RuntimeError('Unexpected profile contract')

    if sorted(h['soc_grid']) != [
        .10, .15, .20, .25, .30, .50
    ]:
        raise RuntimeError('SOC grid changed')

    if sorted(h['dwell_minutes_grid']) != [30, 90]:
        raise RuntimeError('Dwell-time grid changed')

    print(
        'SOURCE_LINEAGE_AND_SHA256: VERIFIED',
        flush=True
    )

    # Independently recheck shortest-station choices
    # against all 33 station-pair rows per incident.

    by_incident = defaultdict(list)

    for p in pairs:
        if p['directional_roundtrip_reachable'] != 'YES':
            raise RuntimeError('Unexpected unreachable pair')

        by_incident[p['incident_number']].append(p)

    routes_by_id = {}

    for r in routes:
        incident = r['incident_number']

        if incident in routes_by_id:
            raise RuntimeError('Duplicate route incident')

        routes_by_id[incident] = r
        station_pairs = by_incident[incident]

        if (
            len(station_pairs) != 33
            or len({
                x['station_number_candidate']
                for x in station_pairs
            }) != 33
        ):
            raise RuntimeError(
                'Station-pair count mismatch: ' + incident
            )

        min_forward = min(
            float(x['outbound_m'])
            for x in station_pairs
        )

        min_roundtrip = min(
            float(x['same_station_roundtrip_m'])
            for x in station_pairs
        )

        close(
            min_forward,
            r['outbound_best_m'],
            'Forward minimum',
            .0011
        )

        close(
            min_roundtrip,
            r['minimum_same_station_roundtrip_total_m'],
            'Roundtrip minimum',
            .0011
        )

        outbound_station = next(
            x for x in station_pairs
            if x['station_number_candidate']
            == r['outbound_best_station_number']
        )

        optimal_station = next(
            x for x in station_pairs
            if x['station_number_candidate']
            == r['minimum_same_station_roundtrip_station_number']
        )

        close(
            outbound_station['outbound_m'],
            min_forward,
            'Selected outbound station',
            .0011
        )

        close(
            float(outbound_station['outbound_m'])
            + float(
                outbound_station[
                    'incident_to_same_station_return_m'
                ]
            ),
            float(r['outbound_best_m'])
            + float(r['outbound_best_station_return_m']),
            'Outbound-choice return',
            .0021
        )

        close(
            optimal_station['same_station_roundtrip_m'],
            min_roundtrip,
            'Selected optimal station',
            .0011
        )

    if set(routes_by_id) != set(by_incident):
        raise RuntimeError('Route/pair identities mismatch')

    print(
        'STATION_PAIR_MINIMUM_RECOMPUTATION: PASSED',
        flush=True
    )

    # Independently verify all binary reserve feasibility
    # flags and original scenario counts.

    profiles = h['profiles']
    source_results = {}
    gained_ids = set()
    gain_cases = Counter()

    for v in events:
        key = (
            v['incident_number'],
            v['vehicle_profile_scenario'],
            round(float(v['initial_soc_fraction']), 6),
            int(v['scene_dwell_minutes_assumed'])
        )

        if key in source_results:
            raise RuntimeError('Duplicate event-scenario row')

        if key[0] not in routes_by_id:
            raise RuntimeError('Event without route source')

        route = routes_by_id[key[0]]
        cfg = profiles.get(key[1])

        if cfg is None:
            raise RuntimeError('Unknown energy profile')

        if (
            v['temporal_split'] != route['temporal_split']
            or v['min_roundtrip_station_proxy']
            != route[
                'minimum_same_station_roundtrip_station_number'
            ]
            or v['outbound_shortest_station_proxy']
            != route['outbound_best_station_number']
        ):
            raise RuntimeError('Source alignment mismatch')

        for field in (
            'observed_2025_dispatch_origin',
            'observed_electric_emergency_mission',
            'observed_real_world_charger_availability'
        ):
            if v[field] != 'NO':
                raise RuntimeError(
                    'Unexpected observation claim'
                )

        cap = float(cfg['battery_kwh'])
        traction = float(cfg['traction_kwh_per_km'])
        auxiliary = float(cfg['scene_aux_kw'])
        reserve = float(cfg['reserve_soc_fraction'])

        optimal_km = (
            float(
                route['minimum_same_station_roundtrip_total_m']
            ) / 1000.0
        )

        outbound_choice_km = (
            float(route['outbound_best_m'])
            + float(route['outbound_best_station_return_m'])
        ) / 1000.0

        dwell = key[3]

        e_opt = (
            traction * optimal_km
            + auxiliary * dwell / 60.0
        )

        e_out = (
            traction * outbound_choice_km
            + auxiliary * dwell / 60.0
        )

        if e_opt > e_out + 0.00001:
            raise RuntimeError(
                'Optimized route worse than comparator'
            )

        close(
            e_opt,
            v['total_mission_energy_modelled_kwh'],
            'Energy recomputation',
            .000005
        )

        close(
            max(0, e_out - e_opt),
            v['roundtrip_reassignment_energy_saving_kwh'],
            'Energy saving recomputation',
            .000005
        )

        soc = key[2]

        feasible_opt = (
            cap * soc - e_opt
            >= cap * reserve - 1e-10
        )

        feasible_out = (
            cap * soc - e_out
            >= cap * reserve - 1e-10
        )

        if (
            feasible_opt
            != (v['reserve_floor_feasible'] == 'YES')
            or feasible_out
            != (
                v[
                    'outbound_shortest_choice_reserve_floor_feasible'
                ] == 'YES'
            )
        ):
            raise RuntimeError(
                'Reserve feasibility flag mismatch'
            )

        if feasible_out and not feasible_opt:
            raise RuntimeError(
                'Optimization reduced feasibility'
            )

        if feasible_opt and not feasible_out:
            gain_cases[(key[1], dwell, soc)] += 1
            gained_ids.add(key[0])

        source_results[key] = (
            feasible_opt,
            feasible_out
        )

    if len(source_results) != 24576:
        raise RuntimeError(
            'Unexpected unique event-scenario rows'
        )

    counts = Counter()
    gains = Counter()

    for key, (opt, out) in source_results.items():
        scenario = (
            key[1],
            key[2],
            key[3]
        )

        counts[scenario] += int(opt)
        gains[scenario] += int(opt and not out)

    for row in summaries:
        key = (
            row['profile'],
            round(float(row['initial_soc_fraction']), 6),
            int(row['scene_dwell_minutes'])
        )

        if (
            counts[key]
            != int(row['reserve_floor_feasible_events'])
        ):
            raise RuntimeError(
                'Scenario feasible count mismatch'
            )

        if (
            gains[key]
            != int(
                row[
                    'reserve_safe_event_gain_of_roundtrip_minimization'
                ]
            )
        ):
            raise RuntimeError(
                'Scenario gain count mismatch'
            )

    if len(counts) != 24:
        raise RuntimeError('Not all 24 scenarios found')

    expected_gains = {
        ('scenario_M', 0.20, 30): 10,
        ('scenario_M', 0.20, 90): 23,
        ('scenario_H', 0.25, 30): 24,
        ('scenario_H', 0.25, 90): 6,
        ('scenario_H', 0.30, 90): 1
    }

    nonzero_gains = {
        k: v
        for k, v in gains.items()
        if v
    }

    if nonzero_gains != expected_gains:
        raise RuntimeError(
            '0.18H reported gain distribution changed'
        )

    if int(
        g['reachability_counts'][
            'outbound_best_differs_from_roundtrip_best'
        ]
    ) != 52:
        raise RuntimeError(
            'Expected 52 station-choice changes'
        )

    print(
        'INDEPENDENT_24576_FEASIBILITY_CHECKS: PASSED',
        flush=True
    )

    print(
        'GAINED_EVENT_SCENARIO_CASES:',
        sum(gains.values()),
        flush=True
    )

    print(
        'DISTINCT_GAINED_INCIDENTS:',
        len(gained_ids),
        flush=True
    )

    # Continuous SOC threshold calculation.

    threshold_rows = []
    group_rows = []

    for profile in ('scenario_M', 'scenario_H'):
        cfg = profiles[profile]

        cap = float(cfg['battery_kwh'])
        traction = float(cfg['traction_kwh_per_km'])
        aux = float(cfg['scene_aux_kw'])
        reserve = float(cfg['reserve_soc_fraction'])

        for dwell in (30, 90):
            current = []

            for r in routes:
                optimal_km = (
                    float(
                        r['minimum_same_station_roundtrip_total_m']
                    ) / 1000.0
                )

                outbound_km = (
                    float(r['outbound_best_m'])
                    + float(r['outbound_best_station_return_m'])
                ) / 1000.0

                optimal_energy = (
                    traction * optimal_km
                    + aux * dwell / 60.0
                )

                outbound_energy = (
                    traction * outbound_km
                    + aux * dwell / 60.0
                )

                saving = max(
                    0.0,
                    outbound_energy - optimal_energy
                )

                changed = (
                    r['outbound_best_station_number']
                    != r[
                        'minimum_same_station_roundtrip_station_number'
                    ]
                )

                item = {
                    'incident_number':
                        r['incident_number'],
                    'temporal_split':
                        r['temporal_split'],
                    'exploratory_call_category':
                        r['exploratory_call_category'],
                    'profile': profile,
                    'dwell_min_assumed': dwell,
                    'optimized_station_proxy':
                        r[
                            'minimum_same_station_roundtrip_station_number'
                        ],
                    'outbound_best_station_proxy':
                        r['outbound_best_station_number'],
                    'station_choice_differs':
                        'YES' if changed else 'NO',
                    'optimized_roundtrip_km':
                        f'{optimal_km:.6f}',
                    'outbound_choice_roundtrip_km':
                        f'{outbound_km:.6f}',
                    'energy_saved_by_roundtrip_choice_kwh':
                        f'{saving:.6f}',
                    'required_start_soc_optimized_fraction':
                        f'{reserve + optimal_energy / cap:.8f}',
                    'required_start_soc_outbound_choice_fraction':
                        f'{reserve + outbound_energy / cap:.8f}',
                    'required_soc_reduction_percentage_points':
                        f'{100 * saving / cap:.8f}',
                    'modelled_geometry_not_historical_route':
                        'YES',
                    'observed_emergency_ev_mission':
                        'NO'
                }

                threshold_rows.append(item)
                current.append(item)

            for split in ('all', 'train', 'holdout'):
                subset = [
                    v for v in current
                    if (
                        split == 'all'
                        or v['temporal_split'] == split
                    )
                ]

                expected_n = (
                    1024 if split == 'all' else 512
                )

                if len(subset) != expected_n:
                    raise RuntimeError(
                        'Unexpected group size'
                    )

                soc_values = [
                    float(
                        v[
                            'required_start_soc_optimized_fraction'
                        ]
                    )
                    for v in subset
                ]

                savings = [
                    float(
                        v[
                            'energy_saved_by_roundtrip_choice_kwh'
                        ]
                    )
                    for v in subset
                ]

                changed_rows = [
                    v for v in subset
                    if v['station_choice_differs'] == 'YES'
                ]

                changed_savings = [
                    float(
                        v[
                            'energy_saved_by_roundtrip_choice_kwh'
                        ]
                    )
                    for v in changed_rows
                ]

                group_rows.append({
                    'profile': profile,
                    'dwell_min_assumed': dwell,
                    'temporal_split': split,
                    'events': len(subset),
                    'station_assignment_changed_events':
                        len(changed_rows),
                    'events_with_positive_energy_saving':
                        sum(x > .000001 for x in savings),
                    'minimum_initial_soc_mean_pct':
                        f'{100 * sum(soc_values) / len(soc_values):.6f}',
                    'minimum_initial_soc_median_pct':
                        f'{100 * percentile(soc_values, .5):.6f}',
                    'minimum_initial_soc_p90_pct':
                        f'{100 * percentile(soc_values, .9):.6f}',
                    'energy_saving_mean_all_kwh':
                        f'{sum(savings) / len(savings):.8f}',
                    'energy_saving_median_changed_kwh':
                        f'{percentile(changed_savings, .5):.8f}'
                        if changed_rows else '',
                    'energy_saving_p90_changed_kwh':
                        f'{percentile(changed_savings, .9):.8f}'
                        if changed_rows else '',
                    'energy_saving_max_kwh':
                        f'{max(savings):.8f}',
                    'descriptive_fixed_pilot_not_population_CI':
                        'YES'
                })

            print(
                'CONTINUOUS_THRESHOLD:',
                profile,
                'DWELL_MIN:',
                dwell,
                'EVENTS:',
                len(current),
                flush=True
            )

    if (
        len(threshold_rows) != 4096
        or len(group_rows) != 12
    ):
        raise RuntimeError(
            'Threshold output dimension mismatch'
        )

    changed_rows = sum(
        r['station_choice_differs'] == 'YES'
        for r in threshold_rows
    )

    if changed_rows != 52 * 4:
        raise RuntimeError(
            'Station-choice change count mismatch'
        )

    for r in threshold_rows:
        if float(
            r['required_soc_reduction_percentage_points']
        ) < 0:
            raise RuntimeError(
                'Negative SOC-threshold improvement'
            )

    for row in group_rows:
        if row['temporal_split'] == 'all':
            print(
                'SOC_THRESHOLD_SUMMARY:',
                row['profile'],
                'DWELL_MIN:',
                row['dwell_min_assumed'],
                'P90_REQUIRED_SOC_PCT:',
                row['minimum_initial_soc_p90_pct'],
                'MEDIAN_SAVING_CHANGED_KWH:',
                row['energy_saving_median_changed_kwh'],
                flush=True
            )

    threshold_status = save_immutable(
        EVENT_OUT,
        csv_bytes(threshold_rows)
    )

    group_status = save_immutable(
        GROUP_OUT,
        csv_bytes(group_rows)
    )

    report = {
        'stage': '0.18I',
        'status':
            'SEATTLE_PAIRED_ASSIGNMENT_CONTINUOUS_SOC_THRESHOLDS_AUDITED',
        'upstream_18g_audit_sha256': sha(G),
        'upstream_18h_audit_sha256': sha(H),
        'source_18g_pairs_sha256':
            g['station_event_sha256'],
        'source_18g_events_sha256':
            g['event_summary_sha256'],
        'source_18h_events_sha256':
            h['event_csv_sha256'],
        'source_18h_scenarios_sha256':
            h['summary_csv_sha256'],
        'pair_rows_rechecked': len(pairs),
        'binary_event_scenario_rows_rechecked':
            len(events),
        'continuous_threshold_rows':
            len(threshold_rows),
        'descriptive_group_rows':
            len(group_rows),
        'station_choice_changed_incidents': 52,
        'distinct_incidents_with_reserve_gain_in_any_grid_scenario':
            len(gained_ids),
        'reserve_gain_event_scenario_count':
            sum(gains.values()),
        'distinct_gained_incidents_by_temporal_split':
            dict(Counter(
                routes_by_id[x]['temporal_split']
                for x in gained_ids
            )),
        'distinct_gained_incidents_by_exploratory_call_category':
            dict(Counter(
                routes_by_id[x]['exploratory_call_category']
                for x in gained_ids
            )),
        'reserve_gain_by_grid_scenario': [
            {
                'profile': profile,
                'dwell_min': dwell,
                'initial_soc': soc,
                'gain_events': number
            }
            for (profile, dwell, soc), number
            in sorted(gain_cases.items())
        ],
        'threshold_event_csv':
            str(EVENT_OUT.relative_to(ROOT)),
        'threshold_event_sha256': sha(EVENT_OUT),
        'threshold_group_csv':
            str(GROUP_OUT.relative_to(ROOT)),
        'threshold_group_sha256': sha(GROUP_OUT),
        'interpretation': {
            'continuous_required_soc':
                'reserve_soc + modelled_mission_energy/battery_capacity',
            'comparator':
                'shortest outbound station with directed return to that same station',
            'paired_fixed_pilot_not_population_estimate': True,
            'station_reference_not_observed_dispatch_origin': True,
            'real_ev_mission_outcomes_observed': False,
            'charging_availability_observed': False,
            'road_or_charger_failure_simulated': False,
            'prior_results_modified': False,
            'raw_sources_modified': False,
            'manuscript_modified': False
        }
    }

    audit_status = save_immutable(
        AUDIT_OUT,
        (
            json.dumps(
                report,
                ensure_ascii=False,
                indent=2,
                sort_keys=True
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '\n========== FINAL 0.18I ==========',
        flush=True
    )
    print('STATUS:', report['status'])
    print('DISTINCT_GAINED_INCIDENTS:', len(gained_ids))
    print(
        'GAINED_EVENT_SCENARIO_CASES:',
        sum(gains.values())
    )
    print(
        'CONTINUOUS_THRESHOLD_ROWS:',
        len(threshold_rows)
    )
    print('GROUP_SUMMARY_ROWS:', len(group_rows))
    print('THRESHOLD_CSV_STATUS:', threshold_status)
    print('GROUP_CSV_STATUS:', group_status)
    print('AUDIT_STATUS:', audit_status)
    print('THRESHOLD_CSV_SHA256:', sha(EVENT_OUT))
    print('GROUP_CSV_SHA256:', sha(GROUP_OUT))
    print('AUDIT_SHA256:', sha(AUDIT_OUT))
    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
