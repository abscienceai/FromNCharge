#!/usr/bin/env python3
"""FromNCharge 0.17Q: energy requirements & measured-window preflight.

No claims of delivered charging, real-time charger availability,
vehicle compatibility, or observed emergency EV outcomes.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import re

from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

P = T / 'stage17p_sf_charger_detour_audit.json'
O = T / 'stage17o_sf_energy_tail_charging_source_audit.json'
N = T / 'stage17n_sf_precharge_energy_feasibility_audit.json'
B13 = T / 'stage13b_empirical_charging_envelopes.json'

OUT = T / 'stage17q_sf_15min_charge_requirement.csv'
AUDIT = T / (
    'stage17q_sf_charge_requirement_empirical_preflight_audit.json'
)


def sha(path):
    h = hashlib.sha256()

    with path.open('rb') as f:
        for block in iter(
            lambda: f.read(1048576), b''
        ):
            h.update(block)

    return h.hexdigest()


def rows(path):
    with path.open(
        newline='', encoding='utf-8-sig'
    ) as f:
        yield from csv.DictReader(f)


def save_csv(path, columns, data):
    tmp = path.with_name(path.name + '.part')

    try:
        with tmp.open(
            'w', newline='', encoding='utf-8'
        ) as f:
            writer = csv.DictWriter(
                f, fieldnames=columns
            )

            writer.writeheader()
            writer.writerows(data)

        tmp.replace(path)

    finally:
        tmp.unlink(missing_ok=True)


def statistics(values):
    if not values:
        return None

    x = sorted(values)

    def percentile(q):
        v = (len(x) - 1) * q
        a = int(v)
        b = min(a + 1, len(x) - 1)

        return round(
            x[a] * (1 - (v - a))
            + x[b] * (v - a),
            6
        )

    return {
        'count': len(x),
        'minimum': round(x[0], 6),
        'median': percentile(0.5),
        'p90': percentile(0.9),
        'maximum': round(x[-1], 6)
    }


def empirical_source_preflight():
    result = {
        'metadata_file':
            str(B13.relative_to(ROOT)),
        'metadata_exists': B13.is_file(),
        'metadata_sha256': None,
        'metadata_stage': None,
        'source_tasks_keys': [],
        'theoretical_15min_battery_gain_eta_090_kwh':
            None,
        'windows_csv': None,
        'windows_sha256_expected': None,
        'windows_sha256_actual': None,
        'windows_checksum_verified': False,
        'windows_rows': None,
        'window_columns': [],
        'window_energy_candidate_columns': [],
        'window_source_type_counts': {},
        'error': None,
        'empirical_energy_units_verified': False,
        'measured_sufficiency_test_performed': False
    }

    if not B13.is_file():
        result['error'] = 'MISSING_STAGE13B_METADATA'
        return result

    result['metadata_sha256'] = sha(B13)

    try:
        meta = json.loads(
            B13.read_text(encoding='utf-8')
        )

        result['metadata_stage'] = meta.get('stage')

        tasks = meta.get('tasks')

        if isinstance(tasks, dict):
            result['source_tasks_keys'] = list(tasks)[:25]

        elif isinstance(tasks, list):
            result['source_tasks_keys'] = [
                str(
                    v.get('task')
                    if isinstance(v, dict)
                    else v
                )[:80]
                for v in tasks[:15]
            ]

        result[
            'theoretical_15min_battery_gain_eta_090_kwh'
        ] = meta.get(
            'theoretical_15min_battery_gain_eta_090_kwh'
        )

        location = meta.get('windows_csv')
        expected = meta.get('windows_csv_sha256')

        result['windows_sha256_expected'] = expected

        if (
            not isinstance(location, str)
            or not location.strip()
        ):
            raise ValueError(
                'Stage13B windows_csv is not a valid path'
            )

        path = Path(location)

        if not path.is_absolute():
            path = ROOT / path

        path = path.resolve()

        if not path.is_relative_to(ROOT.resolve()):
            raise ValueError(
                'Empirical source path leaves project root'
            )

        result['windows_csv'] = str(
            path.relative_to(ROOT)
        )

        if not path.is_file():
            raise FileNotFoundError(
                'Missing windows CSV: ' + str(path)
            )

        actual_sha = sha(path)

        result['windows_sha256_actual'] = actual_sha

        result['windows_checksum_verified'] = (
            isinstance(expected, str)
            and bool(expected)
            and actual_sha == expected
        )

        if not result['windows_checksum_verified']:
            raise ValueError(
                'Empirical windows SHA256 mismatch'
            )

        source_counts = Counter()
        count = 0

        with path.open(
            newline='', encoding='utf-8-sig'
        ) as f:
            reader = csv.DictReader(f)
            columns = reader.fieldnames or []

            result['window_columns'] = columns

            result[
                'window_energy_candidate_columns'
            ] = [
                col for col in columns
                if re.search(
                    r'kwh|energy|delivered|power',
                    col, re.I
                )
            ]

            source_column = next(
                (
                    col for col in (
                        'source',
                        'dataset',
                        'measurement_source',
                        'measured_source',
                        'source_name'
                    )
                    if col in columns
                ),
                None
            )

            for row in reader:
                count += 1

                if source_column:
                    value = (
                        row.get(source_column)
                        or '<EMPTY>'
                    )[:80]

                    source_counts[value] += 1

        result['windows_rows'] = count
        result['window_source_type_counts'] = dict(
            source_counts.most_common(25)
        )

    except (
        OSError, ValueError, TypeError
    ) as exc:
        result['error'] = (
            type(exc).__name__
            + ': ' + str(exc)[:250]
        )

    return result


def main():
    p = json.loads(
        P.read_text(encoding='utf-8')
    )

    o = json.loads(
        O.read_text(encoding='utf-8')
    )

    n = json.loads(
        N.read_text(encoding='utf-8')
    )

    assert p['status'] == (
        'SF_H_HOLDOUT_DC_PROXY_DETOUR_GEOMETRY_AUDITED'
    )

    assert (
        p['project_root']
        == o['project_root']
        == n['project_root']
        == str(ROOT)
    )

    assert p['upstream_17o_sha256'] == sha(O)
    assert p['upstream_17n_sha256'] == sha(N)
    assert o['stage17n_audit_sha256'] == sha(N)

    source = ROOT / p['outputs_csv']

    assert sha(source) == p['outputs_sha256']
    assert p['incident_targets'] == 101

    assert p['case_status_counts'] == {
        'PHYSICAL_ONLY_RESERVE_BREACHED_BEFORE_CHARGER':
            96,
        'RESERVE_SAFE_CHARGER_PATH_EXISTS':
            5
    }

    data = list(rows(source))

    if (
        len(data) != 101
        or len({
            r['incident_number']
            for r in data
        }) != 101
    ):
        raise RuntimeError(
            'Incident count or uniqueness mismatch'
        )

    output = []
    categories = Counter()
    origin_stations = Counter()

    deficits = defaultdict(list)
    charge_requirements = defaultdict(list)
    required_powers = defaultdict(list)

    for r in data:
        category = r['hypothetical_access_status']
        categories[category] += 1

        if (
            not r['selected_2026_charger_source_id']
            or r['cohort'] != 'holdout'
        ):
            raise RuntimeError(
                'Unexpected missing charger or cohort'
            )

        outbound_m = float(
            r['direct_station_to_incident_m']
        )

        incident_charger_m = float(
            r['incident_to_selected_charger_m']
        )

        charger_return_m = float(
            r['selected_charger_to_same_station_m']
        )

        arrival_energy = float(
            r['energy_at_charger_arrival_kwh']
        )

        required_energy = float(
            r['minimum_battery_side_charge_needed_kwh']
        )

        energy_before = (
            1.2 * (
                outbound_m + incident_charger_m
            ) / 1000.0
            + 2.5
        )

        calculated_arrival = 60.0 - energy_before

        calculated_required = max(
            0.0,
            48.0
            + 1.2 * charger_return_m / 1000.0
            - calculated_arrival
        )

        if (
            abs(
                arrival_energy - calculated_arrival
            ) > 0.00002
            or abs(
                required_energy - calculated_required
            ) > 0.00002
        ):
            raise RuntimeError(
                '0.17P energy identities not reproduced'
            )

        if not (
            0 <= arrival_energy <= 60
            and required_energy > 0
        ):
            raise RuntimeError(
                'Invalid energy state'
            )

        reserve_safe = (
            arrival_energy >= 48.0 - 0.00002
        )

        if reserve_safe != (
            category
            == 'RESERVE_SAFE_CHARGER_PATH_EXISTS'
        ):
            raise RuntimeError(
                'Reserve category mismatch'
            )

        if (
            r['reserve_preserved_before_charger']
            == 'YES'
        ) != reserve_safe:
            raise RuntimeError(
                'Prior reserve flag mismatch'
            )

        # Fifteen-minute transfer = 0.25 hours.
        required_battery_kw = required_energy * 4.0

        # Only an assumed conversion efficiency.
        required_output_kw = (
            required_battery_kw / 0.90
        )

        deficit = max(
            0.0,
            48.0 - arrival_energy
        )

        deficits[category].append(deficit)

        charge_requirements[
            category
        ].append(required_energy)

        required_powers[
            category
        ].append(required_battery_kw)

        origin = r[
            'min_roundtrip_origin_station_number'
        ]

        origin_stations[origin] += 1

        output.append({
            'incident_number':
                r['incident_number'],
            'origin_station_number': origin,
            'selected_dc_proxy_source_id':
                r['selected_2026_charger_source_id'],
            'access_class': category,
            'battery_energy_at_charger_kwh':
                f'{arrival_energy:.6f}',
            'reserve_energy_floor_kwh':
                '48.000000',
            'reserve_deficit_at_charger_kwh':
                f'{deficit:.6f}',
            'minimum_battery_side_charge_for_return_kwh':
                f'{required_energy:.6f}',
            'required_average_battery_side_kw_if_15min':
                f'{required_battery_kw:.6f}',
            'required_average_charger_output_kw_if_eta_0_90':
                f'{required_output_kw:.6f}',
            'charge_transfer_empirically_verified':
                'NO',
            'charger_compatibility_verified':
                'NO',
            'operational_availability_verified':
                'NO',
            'reserve_policy_preserved_before_charging':
                'YES' if reserve_safe else 'NO'
        })

    if (
        len(output) != 101
        or categories[
            'RESERVE_SAFE_CHARGER_PATH_EXISTS'
        ] != 5
        or categories[
            'PHYSICAL_ONLY_RESERVE_BREACHED_BEFORE_CHARGER'
        ] != 96
    ):
        raise RuntimeError(
            '0.17P classification mismatch'
        )

    save_csv(
        OUT,
        list(output[0]),
        output
    )

    empirical = empirical_source_preflight()

    report = {
        'stage': '0.17Q',
        'status':
            'SF_CHARGER_15MIN_REQUIREMENTS_AND_MEASURED_SOURCE_PREFLIGHT_AUDITED',
        'project_root': str(ROOT),
        'created_utc':
            datetime.now(timezone.utc).isoformat(),
        'source_17p_sha256': sha(P),
        'source_17o_sha256': sha(O),
        'source_17n_sha256': sha(N),
        'source_17p_csv_sha256': sha(source),
        'target_holdout_incidents': len(output),
        'reserve_safe_before_charging':
            categories[
                'RESERVE_SAFE_CHARGER_PATH_EXISTS'
            ],
        'physical_only_reserve_breached_before_charging':
            categories[
                'PHYSICAL_ONLY_RESERVE_BREACHED_BEFORE_CHARGER'
            ],
        'access_category_counts': dict(categories),
        'origin_station_counts': dict(origin_stations),
        'reserve_deficit_at_charger_kwh_by_class': {
            k: statistics(v)
            for k, v in deficits.items()
        },
        'minimum_battery_side_charge_needed_kwh_by_class': {
            k: statistics(v)
            for k, v in charge_requirements.items()
        },
        'required_avg_battery_side_kw_15min_by_class': {
            k: statistics(v)
            for k, v in required_powers.items()
        },
        'empirical_window_source_preflight': empirical,
        'output_csv': str(OUT.relative_to(ROOT)),
        'output_csv_sha256': sha(OUT),
        'measurement_to_case_15min_feasibility_claimed':
            False,
        'observed_ev_charging_or_mission_success':
            False,
        'charger_real_time_availability_verified':
            False,
        'vehicle_charger_compatibility_verified':
            False,
        'initial_SOC_fraction': 0.25,
        'reserve_SOC_fraction': 0.20,
        'assumed_scene_duration_min': 30,
        'initial_energy_kwh': 60,
        'reserve_energy_kwh': 48,
        'theoretical_charger_conversion_efficiency':
            0.90,
        'battery_side_power_kw_formula':
            '4 * required_battery_energy_kWh for 15 minutes',
        'limitations':
            'Fixed hypothetical origin station, DC registry '
            'proxies, no measured occupancy or compatibility; '
            'no driving or charging auxiliary demand; '
            'no observed 2025 emergency EV outcomes. '
            'Conversion efficiency 0.90 is an assumption.',
        'previous_results_modified': False,
        'source_data_modified': False,
        'prism_modified': False
    }

    tmp = AUDIT.with_name(
        AUDIT.name + '.part'
    )

    try:
        tmp.write_text(
            json.dumps(
                report,
                indent=2,
                ensure_ascii=False
            ) + '\n',
            encoding='utf-8'
        )

        tmp.replace(AUDIT)

    finally:
        tmp.unlink(missing_ok=True)

    print()
    print('========== FROMNCHARGE 0.17Q ==========')
    print('STATUS:', report['status'])
    print(
        'TARGET_INCIDENTS:',
        report['target_holdout_incidents']
    )
    print(
        'RESERVE_SAFE_BEFORE_CHARGING:',
        report['reserve_safe_before_charging']
    )
    print(
        'RESERVE_BREACHED_BEFORE_CHARGING:',
        report[
            'physical_only_reserve_breached_before_charging'
        ]
    )
    print(
        'ORIGIN_STATION_COUNTS:',
        report['origin_station_counts']
    )
    print(
        'BATTERY_CHARGE_KWH_BY_CLASS:',
        report[
            'minimum_battery_side_charge_needed_kwh_by_class'
        ]
    )
    print(
        'REQUIRED_15MIN_AVERAGE_BATTERY_KW:',
        report[
            'required_avg_battery_side_kw_15min_by_class'
        ]
    )
    print(
        'EMPIRICAL_WINDOWS_METADATA_STAGE:',
        empirical['metadata_stage']
    )
    print(
        'EMPIRICAL_WINDOWS_PATH:',
        empirical['windows_csv']
    )
    print(
        'EMPIRICAL_WINDOWS_CHECKSUM_VERIFIED:',
        empirical['windows_checksum_verified']
    )
    print(
        'EMPIRICAL_WINDOWS_ROWS:',
        empirical['windows_rows']
    )
    print(
        'EMPIRICAL_WINDOWS_COLUMNS:',
        empirical['window_columns']
    )
    print(
        'EMPIRICAL_ENERGY_COLUMN_CANDIDATES:',
        empirical['window_energy_candidate_columns']
    )
    print(
        'EMPIRICAL_WINDOWS_SOURCE_COUNTS:',
        empirical['window_source_type_counts']
    )
    print(
        'EMPIRICAL_SOURCE_ERROR:',
        empirical['error']
    )
    print(
        'OUTPUT_CSV_SHA256:',
        report['output_csv_sha256']
    )
    print('AUDIT_SHA256:', sha(AUDIT))
    print('ACTUAL_CHARGING_VERIFIED: NO')
    print('PRISM_MODIFIED: NO')


if __name__ == '__main__':
    main()
