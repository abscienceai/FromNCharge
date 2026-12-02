#!/usr/bin/env python3
"""FromNCharge 0.13C: source-separated empirical charging transfer.

Measured passenger-EV charging profiles are used only as
counterfactual envelopes, not as observed emergency-fleet charging.
"""

import csv
import hashlib
import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path('/home/msoylu/alper/FromNCharge')
TABLES = ROOT / 'results/tables'

PREVIOUS_A = TABLES / 'stage13a_london_mission_energy_envelope.json'
PREVIOUS_B = TABLES / 'stage13b_empirical_charging_envelopes.json'

DETAIL = TABLES / 'stage13c_empirical_transfer_sensitivity.csv'
REPORT = TABLES / 'stage13c_empirical_transfer_audit.json'

ETA = 0.90
CHARGE_MIN = 15.0
TOL = 1e-9


def checksum(path):
    h = hashlib.sha256()

    with path.open('rb') as f:
        for block in iter(
            lambda: f.read(2 * 1024 * 1024), b''
        ):
            h.update(block)

    return h.hexdigest()


def verified_csv(meta, key, hash_key):
    relative = meta.get(key)
    expected = meta.get(hash_key)

    if not relative or not expected:
        raise ValueError(
            f'Missing input provenance: {key}'
        )

    path = ROOT / relative

    if (
        not path.is_file()
        or checksum(path) != expected
    ):
        raise ValueError(
            f'Input SHA256 mismatch: {path}'
        )

    return path


def finite(value, label):
    try:
        result = float(value)

    except (ValueError, TypeError):
        raise ValueError(
            f'Non-numeric {label}: {value}'
        ) from None

    if not math.isfinite(result):
        raise ValueError(
            f'Non-finite {label}: {value}'
        )

    return result


def quantiles(data):
    values = np.quantile(
        data, [0.1, 0.5, 0.9]
    )

    return [
        round(float(x), 6)
        for x in values
    ]


def row_key(cohort, profile, soc, scene, deadline, power):
    return (
        cohort,
        profile,
        round(float(soc), 6),
        int(float(scene)),
        int(float(deadline)),
        int(float(power)),
    )


def load_inputs():
    a = json.loads(
        PREVIOUS_A.read_text(encoding='utf-8')
    )

    b = json.loads(
        PREVIOUS_B.read_text(encoding='utf-8')
    )

    if a.get('status') != (
        'COUNTERFACTUAL_ENERGY_ENVELOPE_COMPUTED'
    ):
        raise ValueError(
            'Stage 0.13A not completed'
        )

    for source in ('epfl', 'kit'):
        status = (
            b.get('tasks', {})
            .get(source, {})
            .get('status')
        )

        if status != 'MEASURED_WINDOWS_EXTRACTED':
            raise ValueError(
                f'Stage 0.13B incomplete: {source}'
            )

    for audit in (a, b):
        efficiency = finite(
            audit['assumed_charge_efficiency'],
            'charging efficiency'
        )

        if abs(efficiency - ETA) > TOL:
            raise ValueError(
                'Charging efficiency mismatch'
            )

    if abs(
        finite(
            a['pre_event_charge_minutes'],
            'pre-event charging minutes'
        ) - CHARGE_MIN
    ) > TOL:
        raise ValueError(
            'Charging duration mismatch'
        )

    route_file = verified_csv(
        a,
        'roundtrip_csv',
        'roundtrip_csv_sha256'
    )

    sensitivity_file = verified_csv(
        a,
        'sensitivity_csv',
        'sensitivity_csv_sha256'
    )

    measured_file = verified_csv(
        b,
        'windows_csv',
        'windows_csv_sha256'
    )

    routes = []
    observed_keys = set()

    with route_file.open(
        newline='',
        encoding='utf-8-sig'
    ) as f:
        for row in csv.DictReader(f):
            key = (
                row['station_name'],
                row['incident_number']
            )

            if key in observed_keys:
                raise ValueError(
                    'Duplicate real station-incident pair'
                )

            observed_keys.add(key)

            split = row['split']

            if split not in ('train', 'holdout'):
                raise ValueError(
                    'Unexpected temporal cohort'
                )

            outbound = finite(
                row['outbound_distance_m'],
                'outbound distance'
            )

            inbound = finite(
                row['return_distance_m'],
                'return distance'
            )

            total = finite(
                row['roundtrip_distance_m'],
                'roundtrip distance'
            )

            seconds = finite(
                row['observed_outbound_travel_s'],
                'observed travel seconds'
            )

            if (
                outbound < 0
                or inbound < 0
                or seconds <= 0
                or abs(outbound + inbound - total) > 0.001
            ):
                raise ValueError(
                    'Inconsistent route geometry'
                )

            routes.append((
                split,
                total / 1000,
                inbound / 1000,
                seconds,
            ))

    if len(routes) != int(a['verified_pairs']):
        raise ValueError(
            'Real mission population changed'
        )

    if sum(
        r[0] == 'train' for r in routes
    ) != int(a['train_pairs']):
        raise ValueError(
            'Training cohort changed'
        )

    if sum(
        r[0] == 'holdout' for r in routes
    ) != int(a['test_pairs']):
        raise ValueError(
            'Test cohort changed'
        )

    original = {}

    with sensitivity_file.open(
        newline='',
        encoding='utf-8-sig'
    ) as f:
        for row in csv.DictReader(f):
            key = row_key(
                row['cohort'],
                row['profile'],
                row['starting_soc_fraction_assumed'],
                row['scene_duration_min_assumed'],
                row['completion_deadline_min_assumed'],
                row['pre_event_charger_kw_assumed']
            )

            if key in original:
                raise ValueError(
                    'Duplicate original scenario'
                )

            original[key] = row

    if len(original) != int(a['scenario_rows']):
        raise ValueError(
            'Original scenario count changed'
        )

    measured = defaultdict(list)
    seen = set()
    counts = Counter()

    with measured_file.open(
        newline='',
        encoding='utf-8-sig'
    ) as f:
        for row in csv.DictReader(f):
            source = row['source']
            session = row['session_key']

            key = (source, session)

            if key in seen:
                raise ValueError(
                    'Duplicate measured charging session'
                )

            seen.add(key)

            if int(row['observed_bins']) not in (15, 900):
                raise ValueError(
                    'Unexpected measurement cadence'
                )

            window_min = finite(
                row['observed_interval_min'],
                'measurement window'
            )

            if abs(window_min - 15) > TOL:
                raise ValueError(
                    'Unexpected charging window'
                )

            uncapped = finite(
                row['observed_ac_kwh_uncapped'],
                'uncapped AC energy'
            )

            cap11 = finite(
                row['observed_ac_kwh_cap_11kw'],
                '11 kW AC envelope'
            )

            cap50 = finite(
                row['observed_ac_kwh_cap_50kw'],
                '50 kW AC envelope'
            )

            if not (
                -TOL <= cap11
                <= cap50 + TOL
                <= uncapped + 2*TOL
            ):
                raise ValueError(
                    'Measured energy cap ordering invalid'
                )

            if (
                cap11 > 2.75 + 2e-5
                or cap50 > 12.5 + 2e-5
            ):
                raise ValueError(
                    'Measured cap exceeds power-time bound'
                )

            if source == 'EPFL_DC_AC_INPUT':
                measured['EPFL_ALL'].append(
                    (cap11, cap50)
                )

                plug = session.split(
                    '|', 1
                )[0].lower()

                if plug not in ('ccs1', 'ccs2'):
                    raise ValueError(
                        'Unknown EPFL charger group'
                    )

                measured[
                    'EPFL_' + plug.upper()
                ].append(
                    (cap11, cap50)
                )

                counts['epfl_sessions'] += 1

            elif source == 'KIT_LF_AC_PHASE_POWER':
                measured['KIT_AC'].append(
                    (cap11, cap50)
                )

                counts['kit_sessions'] += 1

            else:
                raise ValueError(
                    'Unknown measured data source'
                )

    expected_epfl = b['tasks']['epfl'][
        'counts'
    ]['sessions_with_15min_window']

    expected_kit = b['tasks']['kit'][
        'counts'
    ]['sessions_with_15min_window']

    if (
        counts['epfl_sessions'] != expected_epfl
        or counts['kit_sessions'] != expected_kit
    ):
        raise ValueError(
            'Measured session population changed'
        )

    for group in (
        'EPFL_ALL',
        'EPFL_CCS1',
        'EPFL_CCS2',
        'KIT_AC'
    ):
        if not measured[group]:
            raise ValueError(
                'Empty measured charging group: '
                + group
            )

    return a, b, routes, original, measured, dict(counts)


def run_analysis(a, routes, original, measured):
    total_km = np.asarray([
        r[1] for r in routes
    ])

    return_km = np.asarray([
        r[2] for r in routes
    ])

    observed_seconds = np.asarray([
        r[3] for r in routes
    ])

    labels = np.asarray([
        r[0] for r in routes
    ])

    cohorts = {
        'all_2025':
            np.ones(len(routes), dtype=bool),
        'train_jan_sep':
            labels == 'train',
        'holdout_oct_dec':
            labels == 'holdout',
    }

    intercept = finite(
        a['return_time_proxy_intercept_s'],
        'return model intercept'
    )

    slope = finite(
        a['return_time_proxy_slope_s_per_km'],
        'return model slope'
    )

    predicted_return_s = (
        intercept + slope * return_km
    )

    rows = []
    reference_checks = 0

    for profile in a['profiles']:
        name = profile['label']

        battery = finite(
            profile['battery_kwh'], 'battery'
        )

        consumption = finite(
            profile['traction_kwh_per_km'],
            'consumption'
        )

        auxiliary = finite(
            profile['scene_aux_kw'],
            'auxiliary power'
        )

        reserve = finite(
            profile['arrival_reserve_fraction'],
            'reserve SOC'
        )

        if (
            battery <= 0
            or consumption < 0
            or auxiliary < 0
            or not 0 <= reserve <= 1
        ):
            raise ValueError(
                'Invalid hypothetical vehicle profile'
            )

        for soc in a['starting_soc_fractions']:
            soc = finite(soc, 'initial SOC')

            if not 0 <= soc <= 1:
                raise ValueError(
                    'Invalid hypothetical initial SOC'
                )

            stored = battery * soc
            headroom = battery - stored

            for scene in a['scene_duration_minutes']:
                scene = int(scene)

                required_kwh = (
                    total_km * consumption
                    + auxiliary * scene / 60.0
                )

                # Energy needed beyond initially usable energy.
                deficits = (
                    required_kwh
                    + reserve * battery
                    - stored
                )

                for deadline in a['deadline_minutes']:
                    deadline = int(deadline)

                    # Outbound observation plus unvalidated
                    # return-time model, including scene duration.
                    time_ok = (
                        (
                            observed_seconds
                            + predicted_return_s
                        ) / 60.0 + scene
                        <= deadline
                    )

                    for cohort, mask in cohorts.items():
                        n = int(mask.sum())

                        if n == 0:
                            raise ValueError(
                                'Empty verified mission cohort'
                            )

                        # Only time-feasible tasks can succeed.
                        eligible = deficits[
                            mask & time_ok
                        ]

                        sorted_deficits = np.sort(
                            eligible
                        )

                        baseline_count = int(
                            np.searchsorted(
                                sorted_deficits,
                                TOL,
                                side='right'
                            )
                        )

                        baseline = baseline_count / n

                        for power in a['reserved_power_kw']:
                            power = int(power)

                            ideal_ac_kwh = (
                                power * CHARGE_MIN / 60.0
                            )

                            ideal_gain = min(
                                headroom,
                                ETA * ideal_ac_kwh
                            )

                            ideal_count = int(
                                np.searchsorted(
                                    sorted_deficits,
                                    ideal_gain + TOL,
                                    side='right'
                                )
                            )

                            ideal_fraction = (
                                ideal_count / n
                            )

                            key = row_key(
                                cohort, name, soc,
                                scene, deadline, power
                            )

                            if key not in original:
                                raise ValueError(
                                    'Original scenario missing: '
                                    + str(key)
                                )

                            old = original[key]

                            if int(
                                old['station_incident_pairs']
                            ) != n:
                                raise ValueError(
                                    'Scenario denominator mismatch'
                                )

                            if int(
                                old['joint_feasible_pairs']
                            ) != ideal_count:
                                raise ValueError(
                                    '0.13A ideal result not reproduced: '
                                    + str(key)
                                )

                            previous_baseline = float(
                                old[
                                    'baseline_no_charge_joint_feasible_fraction'
                                ]
                            )

                            if abs(
                                baseline - previous_baseline
                            ) > 1.1e-6:
                                raise ValueError(
                                    '0.13A baseline not reproduced'
                                )

                            reference_checks += 1

                            for source, windows in measured.items():
                                sample = np.asarray(
                                    windows, dtype=float
                                )

                                if power == 0:
                                    measured_ac = np.zeros(
                                        len(sample)
                                    )
                                elif power == 11:
                                    measured_ac = sample[:, 0]
                                elif power == 50:
                                    measured_ac = sample[:, 1]
                                else:
                                    raise ValueError(
                                        'Unsupported power cap'
                                    )

                                # Measured AC input converted using
                                # an explicit hypothetical efficiency.
                                added_energy = np.minimum(
                                    headroom,
                                    ETA * measured_ac
                                )

                                # Apply each empirical window to
                                # the same fixed set of real tasks.
                                feasible_counts = np.searchsorted(
                                    sorted_deficits,
                                    added_energy + TOL,
                                    side='right'
                                )

                                per_window_fraction = (
                                    feasible_counts / n
                                )

                                mean_fraction = float(
                                    per_window_fraction.mean()
                                )

                                if (
                                    mean_fraction
                                    > ideal_fraction + 1e-10
                                ):
                                    raise ValueError(
                                        'Empirical exceeds ideal cap'
                                    )

                                if (
                                    mean_fraction + 1e-10
                                    < baseline
                                ):
                                    raise ValueError(
                                        'Charging worse than baseline'
                                    )

                                if (
                                    power == 0
                                    and abs(
                                        mean_fraction - baseline
                                    ) > 1e-10
                                ):
                                    raise ValueError(
                                        'Zero-power baseline mismatch'
                                    )

                                p10, med, p90 = quantiles(
                                    per_window_fraction
                                )

                                rows.append({
                                    'cohort': cohort,
                                    'charging_profile': source,
                                    'measured_charging_sessions':
                                        len(sample),
                                    'vehicle_profile_assumed': name,
                                    'initial_soc_fraction_assumed':
                                        soc,
                                    'scene_duration_min_assumed':
                                        scene,
                                    'deadline_min_assumed':
                                        deadline,
                                    'grid_power_cap_kw_assumed':
                                        power,
                                    'mission_pair_count': n,
                                    'missions_time_feasible':
                                        len(sorted_deficits),
                                    'baseline_no_charge_feasible_fraction':
                                        round(baseline, 6),
                                    'ideal_constant_power_feasible_fraction':
                                        round(ideal_fraction, 6),
                                    'empirical_session_mean_feasible_fraction':
                                        round(mean_fraction, 6),
                                    'empirical_session_p10_feasible_fraction':
                                        p10,
                                    'empirical_session_median_feasible_fraction':
                                        med,
                                    'empirical_session_p90_feasible_fraction':
                                        p90,
                                    'empirical_gain_vs_no_charge_pp':
                                        round(
                                            100 * (
                                                mean_fraction - baseline
                                            ), 4
                                        ),
                                    'ideal_minus_empirical_pp':
                                        round(
                                            100 * (
                                                ideal_fraction
                                                - mean_fraction
                                            ), 4
                                        ),
                                    'median_empirical_grid_ac_kwh':
                                        round(
                                            float(
                                                np.median(measured_ac)
                                            ), 6
                                        ),
                                    'median_assumed_battery_gain_kwh':
                                        round(
                                            float(
                                                np.median(added_energy)
                                            ), 6
                                        ),
                                    'max_ideal_battery_gain_kwh':
                                        round(ideal_gain, 6),
                                    'scenario_type':
                                        'COUNTERFACTUAL_MEASURED_POWER_TRANSFER',
                                })

                    print(
                        '[LIVE]',
                        f'profile={name}',
                        f'SOC={soc:.2f}',
                        f'scene={scene}min',
                        f'deadline={deadline}min',
                        f'rows={len(rows)}',
                        flush=True
                    )

    if reference_checks != len(original):
        raise ValueError(
            'Not all original scenarios reproduced'
        )

    expected = len(original) * len(measured)

    if len(rows) != expected:
        raise ValueError(
            'Source-specific scenario count mismatch'
        )

    return rows, reference_checks


def main():
    (
        a,
        b,
        routes,
        original,
        measured,
        sample_counts,
    ) = load_inputs()

    print(
        '[LIVE] Source hashes, mission cohorts, '
        'previous scenarios and measured sessions verified',
        flush=True
    )

    for name, windows in measured.items():
        print(
            '[LIVE] Measured group:',
            name,
            'sessions:',
            len(windows),
            flush=True
        )

    rows, reference_checks = run_analysis(
        a, routes, original, measured
    )

    tmp = Path(str(DETAIL) + '.part')

    try:
        with tmp.open(
            'w',
            newline='',
            encoding='utf-8'
        ) as f:
            writer = csv.DictWriter(
                f,
                fieldnames=list(rows[0])
            )

            writer.writeheader()
            writer.writerows(rows)

        tmp.replace(DETAIL)

    finally:
        tmp.unlink(missing_ok=True)

    distributions = {}

    for name, windows in measured.items():
        arr = np.asarray(
            windows, dtype=float
        )

        distributions[name] = {
            'session_count': len(windows),
            'ac_15min_cap11_kwh_p10_p50_p90':
                quantiles(arr[:, 0]),
            'ac_15min_cap50_kwh_p10_p50_p90':
                quantiles(arr[:, 1]),
            'assumed_battery_gain_cap11_kwh_p10_p50_p90':
                quantiles(ETA * arr[:, 0]),
            'assumed_battery_gain_cap50_kwh_p10_p50_p90':
                quantiles(ETA * arr[:, 1]),
        }

    audit = {
        'stage': '0.13C',
        'status':
            'EMPIRICAL_TRANSFER_ANALYSIS_COMPLETED',
        'created_utc':
            datetime.now(
                timezone.utc
            ).isoformat(),
        'empirical_mission_pair_count':
            len(routes),
        'original_scenarios_reproduced':
            reference_checks,
        'source_specific_scenario_rows':
            len(rows),
        'charging_groups':
            distributions,
        'measured_original_source_counts':
            sample_counts,
        'assumed_ac_to_battery_efficiency':
            ETA,
        'pre_event_charge_minutes':
            CHARGE_MIN,
        'input_stage13a_audit_sha256':
            checksum(PREVIOUS_A),
        'input_stage13b_audit_sha256':
            checksum(PREVIOUS_B),
        'input_stage13a_roundtrip_sha256':
            a['roundtrip_csv_sha256'],
        'input_stage13a_sensitivity_sha256':
            a['sensitivity_csv_sha256'],
        'input_stage13b_windows_sha256':
            b['windows_csv_sha256'],
        'output_csv':
            str(DETAIL.relative_to(ROOT)),
        'output_csv_sha256':
            checksum(DETAIL),
        'uncertainty_definition':
            'P10/median/P90 are descriptive percentiles '
            'across observed charging-session windows '
            'hypothetically applied to fixed real missions. '
            'They are not statistical confidence intervals.',
        'limitations': [
            'EPFL and KIT technologies are different and are not pooled.',
            'No observed electric emergency vehicle charging.',
            'Measured AC input is not measured battery-side energy.',
            '90% AC-to-battery efficiency is an assumption.',
            'Clipping a measured profile does not validate charger control.',
            'KIT low-power charging does not validate 50 kW charging.',
            'Charging is assumed possible before the emergency call.',
            'No depot-level backup power or charger access verified.',
            'Return travel time is predicted, not observed.',
            'No observed mission completion, road failure or charger outage.',
            'Repeated station-incident pairs are not independent vehicles.',
        ],
        'raw_energy_files_modified': False,
        'existing_road_graphs_modified': False,
        'synthetic_empirical_records_generated': False,
        'counterfactual_scenario_outputs_generated': True,
    }

    tmp = Path(str(REPORT) + '.part')

    tmp.write_text(
        json.dumps(
            audit,
            indent=2,
            ensure_ascii=False
        ) + '\n',
        encoding='utf-8'
    )

    tmp.replace(REPORT)

    print(
        '[LIVE] Original configurations reproduced:',
        reference_checks,
        flush=True
    )

    print(
        '[LIVE] Source-specific results:',
        len(rows),
        flush=True
    )


if __name__ == '__main__':
    main()
