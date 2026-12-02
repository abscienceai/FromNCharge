#!/usr/bin/env python3
"""Stage 0.14C: counterfactual pre-event charging and mission energy."""

import csv
import hashlib
import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

A13 = T / 'stage13a_london_mission_energy_envelope.json'
B13 = T / 'stage13b_empirical_charging_envelopes.json'
C13 = T / 'stage13c_empirical_transfer_audit.json'
B14 = T / 'stage14b_london_capacity_audit.json'

OUT = T / 'stage14c_energy_capacity_coupling.csv'
AUDIT = T / 'stage14c_energy_capacity_coupling_audit.json'

GROUPS = ('EPFL_ALL', 'KIT_AC')
SOCS = (0.15, 0.25)
CAPS = (11, 50)
QUANTILES = (('p10', 0.1), ('median', 0.5), ('p90', 0.9))
POLICIES = ('physical_nonnegative', 'reserve_at_every_leg')

SCENE_MIN = 30
DEADLINE_MIN = 120
ETA = 0.90
EPS = 1e-9


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for part in iter(lambda: f.read(2097152), b''):
            h.update(part)
    return h.hexdigest()


def check_csv(meta, key, hash_key):
    path = ROOT / meta[key]
    if not path.is_file() or sha(path) != meta[hash_key]:
        raise ValueError(f'Provenance failure: {path}')
    return path


def finite(value, label):
    x = float(value)
    if not math.isfinite(x):
        raise ValueError(f'Invalid {label}')
    return x


def read_csv(path):
    with path.open('r', encoding='utf-8-sig', newline='') as f:
        yield from csv.DictReader(f)


def validated_inputs():
    a = json.loads(A13.read_text(encoding='utf-8'))
    b = json.loads(B13.read_text(encoding='utf-8'))
    c = json.loads(C13.read_text(encoding='utf-8'))
    d = json.loads(B14.read_text(encoding='utf-8'))

    if a['status'] != 'COUNTERFACTUAL_ENERGY_ENVELOPE_COMPUTED':
        raise ValueError('Stage 13A incomplete')

    if c['status'] != 'EMPIRICAL_TRANSFER_ANALYSIS_COMPLETED':
        raise ValueError('Stage 13C incomplete')

    if d['status'] != 'SIMULTANEOUS_SITE_CAPACITY_STRESS_COMPLETED':
        raise ValueError('Stage 14B incomplete')

    if int(c['original_scenarios_reproduced']) != 432:
        raise ValueError('Stage 13C scenario count differs')

    if c['input_stage13a_roundtrip_sha256'] != a['roundtrip_csv_sha256']:
        raise ValueError('Stage 13C route provenance mismatch')

    if c['input_stage13b_windows_sha256'] != b['windows_csv_sha256']:
        raise ValueError('Stage 13C energy provenance mismatch')

    if abs(float(b['assumed_charge_efficiency']) - ETA) > EPS:
        raise ValueError('Charging efficiency mismatch')

    if abs(float(a['pre_event_charge_minutes']) - 15.0) > EPS:
        raise ValueError('Charging time mismatch')

    routes = check_csv(a, 'roundtrip_csv', 'roundtrip_csv_sha256')
    original = check_csv(a, 'sensitivity_csv', 'sensitivity_csv_sha256')
    measured = check_csv(b, 'windows_csv', 'windows_csv_sha256')

    assignments = check_csv(
        d, 'assignment_csv', 'assignment_csv_sha256'
    )

    stress = check_csv(
        d, 'stress_csv', 'stress_csv_sha256'
    )

    distance = check_csv(
        d, 'station_site_matrix_file',
        'station_site_matrix_sha256'
    )

    if (
        int(d['road_node_site_proxies']) != 357
        or int(d['fire_stations_with_hypothetical_requests']) != 101
    ):
        raise ValueError('Stage 14B dimensions changed')

    if int(a['verified_pairs']) != 16480 or int(a['test_pairs']) != 3096:
        raise ValueError('Stage 13A population changed')

    return (
        a, b, c, d, routes, original,
        measured, assignments, stress, distance
    )


def load_site_matrix(path):
    grouped = defaultdict(list)

    for row in read_csv(path):
        grouped[row['station_name']].append((
            row['charger_road_node_osm_id'],
            finite(row['station_to_site_km'], 'outbound distance'),
            finite(row['site_to_station_km'], 'return distance')
        ))

    names = sorted(grouped)

    if len(names) != 101:
        raise ValueError('Expected 101 fire stations')

    if any(len(grouped[name]) != 357 for name in names):
        raise ValueError('Incomplete station-site distance matrix')

    nodes = [r[0] for r in grouped[names[0]]]

    if len(set(nodes)) != 357:
        raise ValueError('Duplicate road-node proxy')

    for name in names:
        if [r[0] for r in grouped[name]] != nodes:
            raise ValueError('Inconsistent road-node ordering')

    outbound = np.asarray([
        [r[1] for r in grouped[name]]
        for name in names
    ], dtype=float)

    returning = np.asarray([
        [r[2] for r in grouped[name]]
        for name in names
    ], dtype=float)

    if (
        not np.isfinite(outbound).all()
        or not np.isfinite(returning).all()
        or (outbound < 0).any()
        or (returning < 0).any()
    ):
        raise ValueError('Invalid station-site distances')

    return names, outbound, returning


def load_assignments(path, stress_path, names, outbound, returning, expected):
    station_index = {
        name: i for i, name in enumerate(names)
    }

    scenarios = {}

    for row in read_csv(path):
        key = (
            row['loss_unit'],
            round(float(row['loss_fraction']), 5),
            int(row['replicate']),
            int(row['assumed_ports_per_proxy'])
        )

        if key not in scenarios:
            scenarios[key] = {
                'site': np.full(len(names), -1, dtype=np.int32),
                'seen': np.zeros(len(names), dtype=bool)
            }

        item = scenarios[key]
        i = station_index[row['station_name']]

        if item['seen'][i]:
            raise ValueError('Duplicate station assignment')

        item['seen'][i] = True

        assigned = int(row['assigned'])

        if assigned not in (0, 1):
            raise ValueError('Invalid assigned flag')

        if not assigned:
            continue

        j = int(row['site_position'])

        if not 0 <= j < 357:
            raise ValueError('Invalid site position')

        expected_km = outbound[i, j] + returning[i, j]

        if abs(float(row['roundtrip_km']) - expected_km) > 0.0001:
            raise ValueError('Assigned site distance mismatch')

        wait = float(row['queue_wait_min'])
        finish = float(row['service_finish_min'])

        if (
            wait not in (0, 15, 30, 45)
            or finish > 60.0002
            or finish < 15
        ):
            raise ValueError('Invalid service-time assignment')

        item['site'][i] = j

    for key, item in scenarios.items():
        if not item['seen'].all():
            raise ValueError(f'Incomplete assignments: {key}')
        del item['seen']

    if len(scenarios) != expected:
        raise ValueError('Stage 14B configuration count changed')

    stress_rows = {}

    for row in read_csv(stress_path):
        key = (
            row['loss_unit'],
            round(float(row['loss_fraction']), 5),
            int(row['replicate']),
            int(row['assumed_ports_per_proxy'])
        )

        if key in stress_rows or key not in scenarios:
            raise ValueError('Capacity stress join mismatch')

        served = int(np.sum(scenarios[key]['site'] >= 0))

        if served != int(row['served_stations']):
            raise ValueError('Capacity assignment count mismatch')

        stress_rows[key] = row

    if set(stress_rows) != set(scenarios):
        raise ValueError('Missing capacity stress scenarios')

    return scenarios


def load_measured_energy(path, metadata):
    groups = defaultdict(list)
    seen = set()

    for row in read_csv(path):
        source = row['source']
        session = row['session_key']

        key = (source, session)

        if key in seen:
            raise ValueError('Duplicate measured session')

        seen.add(key)

        e11 = finite(
            row['observed_ac_kwh_cap_11kw'], '11kW AC energy'
        )
        e50 = finite(
            row['observed_ac_kwh_cap_50kw'], '50kW AC energy'
        )

        if not (
            0 <= e11 <= e50 + EPS
            and e11 <= 2.75001
            and e50 <= 12.50001
        ):
            raise ValueError('Measured energy bounds invalid')

        if source == 'EPFL_DC_AC_INPUT':
            groups['EPFL_ALL'].append((e11, e50))

        elif source == 'KIT_LF_AC_PHASE_POWER':
            groups['KIT_AC'].append((e11, e50))

        else:
            raise ValueError('Unknown measured charging source')

    for group, source in (
        ('EPFL_ALL', 'epfl'),
        ('KIT_AC', 'kit')
    ):
        expected = metadata['tasks'][source]['counts'][
            'sessions_with_15min_window'
        ]

        if len(groups[group]) != int(expected):
            raise ValueError(f'Measured source count changed: {group}')

    output = {}

    for name in GROUPS:
        values = np.asarray(groups[name], dtype=float)

        output[name] = {
            'count': len(values)
        }

        for cap, column in ((11, 0), (50, 1)):
            quant = np.quantile(
                values[:, column],
                [q[1] for q in QUANTILES]
            )

            output[name][str(cap)] = {
                QUANTILES[i][0]: float(quant[i])
                for i in range(len(QUANTILES))
            }

    return output


def load_missions(path, names, metadata):
    lookup = {
        name: i for i, name in enumerate(names)
    }

    rows = []
    counts = Counter()
    seen = set()

    for row in read_csv(path):
        station = row['station_name']

        if station not in lookup:
            raise ValueError('Unknown station in mission file')

        key = (
            row['incident_number'],
            station
        )

        if key in seen:
            raise ValueError('Duplicate station-incident pair')

        seen.add(key)

        split = row['split']

        if split not in ('train', 'holdout'):
            raise ValueError('Unexpected temporal split')

        km = finite(
            row['roundtrip_distance_m'], 'roundtrip'
        ) / 1000

        return_km = finite(
            row['return_distance_m'], 'return'
        ) / 1000

        observed_seconds = finite(
            row['observed_outbound_travel_s'], 'outbound travel'
        )

        if km < 0 or return_km < 0 or observed_seconds <= 0:
            raise ValueError('Invalid mission geometry')

        rows.append((
            lookup[station],
            split,
            km,
            return_km,
            observed_seconds
        ))

        counts[split] += 1

    if (
        len(rows) != int(metadata['verified_pairs'])
        or counts['holdout'] != int(metadata['test_pairs'])
        or counts['train'] != int(metadata['train_pairs'])
    ):
        raise ValueError('Mission cohort changed')

    return rows, counts


def load_original_baselines(path):
    original = {}

    for row in read_csv(path):
        cohort = row['cohort']
        soc = float(row['starting_soc_fraction_assumed'])

        if (
            cohort not in ('all_2025', 'holdout_oct_dec')
            or int(float(row['scene_duration_min_assumed'])) != SCENE_MIN
            or int(float(row['completion_deadline_min_assumed'])) != DEADLINE_MIN
            or int(float(row['pre_event_charger_kw_assumed'])) != 0
            or soc not in SOCS
        ):
            continue

        key = (
            cohort,
            row['profile'],
            round(soc, 4)
        )

        if key in original:
            raise ValueError('Duplicate original baseline')

        original[key] = int(
            row['joint_feasible_pairs']
        )

    if len(original) != 12:
        raise ValueError('Expected 12 original baseline cases')

    return original


def build_mission_thresholds(missions, names, metadata, original):
    n = len(names)

    station = np.asarray(
        [r[0] for r in missions], dtype=np.int32
    )
    split = np.asarray([r[1] for r in missions])
    km = np.asarray([r[2] for r in missions])
    returning = np.asarray([r[3] for r in missions])
    observed = np.asarray([r[4] for r in missions])

    return_seconds = (
        float(metadata['return_time_proxy_intercept_s'])
        + float(metadata['return_time_proxy_slope_s_per_km'])
        * returning
    )

    time_ok = (
        (observed + return_seconds) / 60 + SCENE_MIN
        <= DEADLINE_MIN
    )

    cohort_masks = {
        'all_2025': np.ones(len(missions), dtype=bool),
        'holdout_oct_dec': split == 'holdout'
    }

    data = {}

    for profile in metadata['profiles']:
        name = profile['label']
        battery = float(profile['battery_kwh'])
        traction = float(profile['traction_kwh_per_km'])
        auxiliary = float(profile['scene_aux_kw'])

        reserve = (
            battery
            * float(profile['arrival_reserve_fraction'])
        )

        required_with_reserve = (
            km * traction
            + auxiliary * SCENE_MIN / 60
            + reserve
        )

        for soc in SOCS:
            initial = battery * soc

            for cohort, mask in cohort_masks.items():
                thresholds = []
                baseline = np.zeros(n, dtype=np.int32)

                for i in range(n):
                    values = np.sort(
                        required_with_reserve[
                            (station == i) & mask & time_ok
                        ]
                    )

                    thresholds.append(values)

                    baseline[i] = np.searchsorted(
                        values,
                        initial + EPS,
                        side='right'
                    )

                previous = original[(cohort, name, soc)]

                if int(baseline.sum()) != previous:
                    raise ValueError(
                        f'Stage 13A baseline mismatch: '
                        f'{cohort}, {name}, {soc}: '
                        f'{int(baseline.sum())} vs {previous}'
                    )

                data[(cohort, name, soc)] = {
                    'battery': battery,
                    'traction': traction,
                    'reserve': reserve,
                    'initial': initial,
                    'thresholds': thresholds,
                    'baseline': baseline,
                    'denominator': int(mask.sum())
                }

    return data


def precompute_feasibility(data, outbound, returning, energy):
    n, m = outbound.shape
    output = {}

    for key, cfg in data.items():
        cohort, profile, soc = key

        initial = cfg['initial']
        battery = cfg['battery']
        traction = cfg['traction']
        reserve = cfg['reserve']

        # Energy after driving from station to charger.
        at_charger = (
            initial - traction * outbound
        )

        baseline = cfg['baseline']

        for source in GROUPS:
            for power in CAPS:
                for quantile, _ in QUANTILES:
                    ac = energy[source][str(power)][quantile]

                    # Hypothetical AC to battery efficiency.
                    battery_gain = ETA * ac

                    at_charger_after_charge = np.minimum(
                        battery,
                        at_charger + battery_gain
                    )

                    after_return = (
                        at_charger_after_charge
                        - traction * returning
                    )

                    for policy in POLICIES:
                        floor = (
                            0.0
                            if policy == 'physical_nonnegative'
                            else reserve
                        )

                        eligible = (
                            (at_charger >= floor - EPS)
                            & (after_return >= floor - EPS)
                        )

                        counts = np.zeros(
                            (n, m), dtype=np.int32
                        )

                        for i in range(n):
                            counts[i, :] = np.searchsorted(
                                cfg['thresholds'][i],
                                after_return[i, :] + EPS,
                                side='right'
                            )

                        # Charging is optional. Preserve baseline.
                        counts = np.where(
                            eligible,
                            np.maximum(
                                counts,
                                baseline[:, None]
                            ),
                            baseline[:, None]
                        )

                        net_positive = (
                            eligible
                            & (after_return > initial + EPS)
                        )

                        result_key = (
                            cohort, profile, soc,
                            source, power, quantile, policy
                        )

                        output[result_key] = (
                            counts,
                            eligible,
                            net_positive,
                            ac
                        )

    return output


def main():
    (
        a, b, c, d, routes, original,
        measured, assignments_file,
        stress_file, distance_file
    ) = validated_inputs()

    names, outbound, returning = load_site_matrix(
        distance_file
    )

    scenarios = load_assignments(
        assignments_file,
        stress_file,
        names,
        outbound,
        returning,
        int(d['stress_configurations'])
    )

    energy = load_measured_energy(measured, b)

    missions, split_counts = load_missions(
        routes, names, a
    )

    thresholds = build_mission_thresholds(
        missions,
        names,
        a,
        load_original_baselines(original)
    )

    print(
        '[LIVE] Input SHA256 values and '
        'Stage 13A baselines verified',
        flush=True
    )

    print(
        '[LIVE] 14B capacity scenarios:',
        len(scenarios),
        'real mission pairs:',
        len(missions),
        flush=True
    )

    precomputed = precompute_feasibility(
        thresholds,
        outbound,
        returning,
        energy
    )

    print(
        '[LIVE] Energy feasibility maps:',
        len(precomputed),
        flush=True
    )

    indices = np.arange(len(names))
    output_rows = []

    for position, (scenario, assignment) in enumerate(
        sorted(scenarios.items()), 1
    ):
        sites = assignment['site']
        assigned = sites >= 0

        safe_indices = np.maximum(
            sites, 0
        )

        for key, (
            matrix, eligible, positive, ac
        ) in precomputed.items():

            (
                cohort, profile, soc,
                source, power, quantile, policy
            ) = key

            cfg = thresholds[
                (cohort, profile, soc)
            ]

            baseline = int(
                cfg['baseline'].sum()
            )

            # Choose assigned charger or keep no-charge baseline.
            feasible = np.where(
                assigned,
                matrix[indices, safe_indices],
                cfg['baseline']
            )

            energy_reachable = np.where(
                assigned,
                eligible[indices, safe_indices],
                False
            )

            net_positive = np.where(
                assigned,
                positive[indices, safe_indices],
                False
            )

            total = int(feasible.sum())
            denominator = cfg['denominator']

            if not baseline <= total <= denominator:
                raise ValueError(
                    'Optional charging feasibility ordering failed'
                )

            if scenario[1] == 1.0 and total != baseline:
                raise ValueError(
                    '100% charger loss must reproduce baseline'
                )

            output_rows.append({
                'cohort': cohort,
                'loss_unit': scenario[0],
                'loss_fraction': scenario[1],
                'replicate': scenario[2],
                'ports_per_proxy_assumed': scenario[3],
                'assigned_stations_from_14b':
                    int(assigned.sum()),
                'energy_reachable_assigned_stations':
                    int(energy_reachable.sum()),
                'net_positive_precharge_stations':
                    int(net_positive.sum()),
                'vehicle_profile_assumed': profile,
                'initial_soc_assumed': soc,
                'reserve_policy': policy,
                'measured_charging_group': source,
                'measured_charging_sessions':
                    energy[source]['count'],
                'power_cap_kw': power,
                'energy_quantile': quantile,
                'ac_energy_15min_kwh': round(ac, 6),
                'assumed_battery_energy_eta_090_kwh':
                    round(ETA * ac, 6),
                'service_limit_minutes_assumed':
                    float(d['maximum_service_minutes']),
                'scene_minutes_assumed': SCENE_MIN,
                'mission_deadline_minutes_assumed':
                    DEADLINE_MIN,
                'real_station_incident_pairs':
                    denominator,
                'no_precharge_feasible_pairs':
                    baseline,
                'service_constrained_feasible_pairs':
                    total,
                'no_precharge_feasible_fraction':
                    round(baseline / denominator, 6),
                'service_constrained_feasible_fraction':
                    round(total / denominator, 6),
                'gain_percentage_points':
                    round(
                        100 * (total - baseline) / denominator,
                        4
                    ),
                'mission_pair_gain_count':
                    total - baseline,
                'interpretation':
                    'COUNTERFACTUAL_OPTIONAL_PRE_EVENT_CHARGING'
            })

        if (
            position == 1
            or position % 20 == 0
            or position == len(scenarios)
        ):
            print(
                '[LIVE] Capacity scenarios coupled:',
                position,
                '/',
                len(scenarios),
                'results:',
                len(output_rows),
                flush=True
            )

    expected = (
        len(scenarios)
        * len(precomputed)
    )

    if len(output_rows) != expected:
        raise ValueError(
            'Unexpected number of scenario results'
        )

    temporary = Path(str(OUT) + '.part')

    try:
        with temporary.open(
            'w', encoding='utf-8', newline=''
        ) as f:
            writer = csv.DictWriter(
                f,
                fieldnames=list(output_rows[0])
            )

            writer.writeheader()
            writer.writerows(output_rows)

        temporary.replace(OUT)

    finally:
        temporary.unlink(missing_ok=True)

    audit = {
        'stage': '0.14C',
        'status':
            'OPTIONAL_PRE_EVENT_ENERGY_CAPACITY_COUPLING_COMPLETED',
        'generated_utc':
            datetime.now(timezone.utc).isoformat(),
        'verified_2025_station_incident_pairs':
            len(missions),
        'holdout_2025_station_incident_pairs':
            split_counts['holdout'],
        'simultaneous_hypothetical_station_requests':
            len(names),
        'charger_registry_year': 2026,
        'verified_live_chargers': 0,
        'charger_site_proxies': outbound.shape[1],
        'capacity_configurations_reused':
            len(scenarios),
        'counterfactual_energy_sensitivity_rows':
            len(output_rows),
        'measured_energy_quantiles': energy,
        'vehicle_profiles': [
            profile['label']
            for profile in a['profiles']
        ],
        'initial_socs': list(SOCS),
        'charge_caps_kw': list(CAPS),
        'energy_quantiles': [
            label for label, _ in QUANTILES
        ],
        'reserve_policies': list(POLICIES),
        'policy_definitions': {
            'physical_nonnegative':
                'Energy must remain nonnegative during '
                'outbound charger access and station return. '
                'Mission completion must retain its reserve.',
            'reserve_at_every_leg':
                'Battery must retain the minimum reserve at '
                'charger arrival, station return, and mission '
                'completion.'
        },
        'pre_event_charging_optional': True,
        'charging_before_emergency_dispatch_assumed': True,
        'charge_time_added_to_mission_deadline': False,
        'observed_emergency_vehicle_soc': False,
        'observed_charger_queue': False,
        'historical_charger_operational_status': False,
        'actual_charger_vehicle_compatibility': False,
        'observed_power_outage_timelines': False,
        'observed_road_failure_timelines': False,
        'stage13a_audit_sha256': sha(A13),
        'stage13b_audit_sha256': sha(B13),
        'stage13c_audit_sha256': sha(C13),
        'stage14b_audit_sha256': sha(B14),
        'output_csv': str(
            OUT.relative_to(ROOT)
        ),
        'output_sha256': sha(OUT),
        'limitations': [
            'Emergency charging is assumed to occur before the call.',
            'Charging locations come from a 2026 inventory.',
            'Operational charger availability is not verified.',
            'Site proxies are not validated physical charging sites.',
            '101 simultaneous requests are hypothetical.',
            'Vehicle batteries, consumption and reserve are assumed.',
            'Measured EPFL/KIT AC charging is not emergency fleet charging.',
            'AC-to-battery efficiency is assumed to be 90%.',
            'No compatibility or power sharing is validated.',
            'P10, median and P90 refer to source charging energy.',
            'No measured incident-specific return journey is available.',
            'Historical missions are not simultaneous independent vehicles.',
            'No actual 2025 road or electricity outages are recreated.',
            'Random loss repetitions are not statistical confidence intervals.'
        ],
        'raw_source_data_modified': False,
        'road_graph_modified': False,
        'counterfactual_scenarios_generated': True
    }

    temporary = Path(str(AUDIT) + '.part')

    temporary.write_text(
        json.dumps(
            audit,
            indent=2,
            ensure_ascii=False
        ) + '\n',
        encoding='utf-8'
    )

    temporary.replace(AUDIT)

    print(
        '[LIVE] Completed output rows:',
        len(output_rows),
        flush=True
    )


if __name__ == '__main__':
    main()
