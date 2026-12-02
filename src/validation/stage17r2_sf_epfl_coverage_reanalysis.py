#!/usr/bin/env python3
"""FromNCharge Stage 0.17R2: corrected EPFL coverage audit.

Independent EPFL AC-input energy comparison.
Not evidence of actual San Francisco charging success.
"""
import csv
import hashlib
import json
import math
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

Q = T / 'stage17q_sf_charge_requirement_empirical_preflight_audit.json'
R = T / 'stage17r_sf_epfl_15min_envelope_audit.json'
B = T / 'stage13b_empirical_charging_envelopes.json'

OUT = T / 'stage17r2_sf_epfl_reference_energy_comparison.csv'
QC = T / 'stage17r2_sf_epfl_coverage_qc.csv'
AUDIT = T / 'stage17r2_sf_epfl_coverage_correction_audit.json'

COVERAGE = 'FIRST_COMPLETE_CONSECUTIVE_15MIN'
SOURCE = 'EPFL_DC_AC_INPUT'
ETA = 0.90


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for part in iter(
            lambda: f.read(1048576), b''
        ):
            h.update(part)
    return h.hexdigest()


def read_csv(path):
    with path.open(
        newline='', encoding='utf-8-sig'
    ) as f:
        yield from csv.DictReader(f)


def write_csv(path, columns, records):
    temp = path.with_name(path.name + '.part')
    try:
        with temp.open(
            'w', newline='', encoding='utf-8'
        ) as f:
            writer = csv.DictWriter(
                f, fieldnames=columns
            )
            writer.writeheader()
            writer.writerows(records)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def finite_float(value):
    try:
        x = float(value)
        return x if math.isfinite(x) else None
    except (ValueError, TypeError):
        return None


def stats(values):
    if not values:
        return None

    v = sorted(values)

    def percentile(p):
        i = (len(v) - 1) * p
        k = int(i)
        j = min(k + 1, len(v) - 1)
        return round(
            v[k] * (1 - i + k)
            + v[j] * (i - k), 6
        )

    return {
        'n': len(v),
        'minimum': round(v[0], 6),
        'median': percentile(.5),
        'p90': percentile(.9),
        'maximum': round(v[-1], 6)
    }


def main():
    q = json.loads(
        Q.read_text(encoding='utf-8')
    )
    r = json.loads(
        R.read_text(encoding='utf-8')
    )
    b = json.loads(
        B.read_text(encoding='utf-8')
    )

    assert (
        q['project_root']
        == r['project_root']
        == str(ROOT)
    )

    assert q['status'] == (
        'SF_CHARGER_15MIN_REQUIREMENTS_AND_MEASURED_SOURCE_PREFLIGHT_AUDITED'
    )

    assert r['status'] == (
        'SF_EPFL_COVERAGE_GATE_UNRESOLVED_NO_CAPACITY_COMPARISON'
    )

    assert r['source_stage17q_sha256'] == sha(Q)
    assert r['source_stage13b_sha256'] == sha(B)
    assert r['epfl_valid_15min_windows'] == 0

    assert q['reserve_safe_before_charging'] == 5
    assert (
        q['physical_only_reserve_breached_before_charging']
        == 96
    )

    pre = q['empirical_window_source_preflight']

    assert pre['windows_checksum_verified'] is True
    assert pre['windows_rows'] == 1668

    measured = (
        ROOT / pre['windows_csv']
    ).resolve()

    assert measured.is_relative_to(
        ROOT.resolve()
    )

    assert sha(measured) == (
        pre['windows_sha256_expected']
    )

    assert sha(measured) == (
        b['windows_csv_sha256']
    )

    assert sha(measured) == (
        r['measured_windows_source_sha256']
    )

    requirement_file = ROOT / q['output_csv']

    assert sha(requirement_file) == (
        q['output_csv_sha256']
    )

    requirements = list(
        read_csv(requirement_file)
    )

    assert len(requirements) == 101
    assert len({
        x['incident_number']
        for x in requirements
    }) == 101

    cases = [
        x for x in requirements
        if x['access_class']
        == 'RESERVE_SAFE_CHARGER_PATH_EXISTS'
    ]

    excluded = [
        x for x in requirements
        if x['access_class']
        == 'PHYSICAL_ONLY_RESERVE_BREACHED_BEFORE_CHARGER'
    ]

    assert len(cases) == 5
    assert len(excluded) == 96

    accepted = []
    sessions = defaultdict(list)

    qc = Counter()
    source_counts = Counter()
    coverage_counts = Counter()
    resolution_counts = Counter()
    window_rows = []

    for row in read_csv(measured):
        source = (
            row.get('source') or ''
        ).strip()

        coverage = (
            row.get('coverage_status') or ''
        ).strip()

        resolution = (
            row.get('sample_resolution') or ''
        ).strip()

        source_counts[source] += 1
        coverage_counts[coverage] += 1
        resolution_counts[resolution] += 1

        interval = finite_float(
            row.get('observed_interval_min')
        )

        bins = finite_float(
            row.get('observed_bins')
        )

        energy_ac = finite_float(
            row.get('observed_ac_kwh_cap_50kw')
        )

        energy_uncapped = finite_float(
            row.get('observed_ac_kwh_uncapped')
        )

        energy_11 = finite_float(
            row.get('observed_ac_kwh_cap_11kw')
        )

        session = (
            row.get('session_key') or ''
        ).strip()

        if source != SOURCE:
            decision = 'EXCLUDED_NOT_EPFL_DC'

        elif coverage != COVERAGE:
            decision = (
                'EXCLUDED_NOT_EXPLICIT_COMPLETE_COVERAGE'
            )

        elif resolution != '1min':
            decision = (
                'EXCLUDED_NOT_1MIN_RESOLUTION'
            )

        elif (
            interval is None
            or abs(interval - 15.0) > 0.01
        ):
            decision = (
                'EXCLUDED_NOT_15MIN_OBSERVED_INTERVAL'
            )

        elif (
            bins is None
            or abs(bins - 15) > 0.01
        ):
            decision = (
                'EXCLUDED_NOT_15_CONSECUTIVE_1MIN_BINS'
            )

        elif (
            energy_ac is None
            or not (0 <= energy_ac <= 12.50001)
            or energy_uncapped is None
            or energy_uncapped < 0
            or energy_11 is None
            or not (0 <= energy_11 <= 2.75001)
            or energy_ac > energy_uncapped + 0.00001
            or energy_11 > energy_ac + 0.00001
        ):
            decision = (
                'EXCLUDED_INCONSISTENT_AC_KWH_CAPS'
            )

        elif not session:
            decision = (
                'EXCLUDED_MISSING_SESSION_KEY'
            )

        else:
            decision = 'ACCEPTED_EPFL_15MIN'

            # Model-assumed AC-to-battery conversion.
            battery_kwh = ETA * energy_ac

            accepted.append(battery_kwh)
            sessions[session].append(battery_kwh)

        qc[decision] += 1

        window_rows.append({
            'source': source,
            'session_key': session,
            'coverage_status': coverage,
            'sample_resolution': resolution,
            'observed_interval_min':
                row.get('observed_interval_min', ''),
            'observed_bins':
                row.get('observed_bins', ''),
            'observed_ac_kwh_cap_50kw':
                row.get('observed_ac_kwh_cap_50kw', ''),
            'qc_decision': decision,
            'modelled_battery_kwh_eta90':
                f'{ETA * energy_ac:.6f}'
                if decision == 'ACCEPTED_EPFL_15MIN'
                else ''
        })

    assert len(window_rows) == 1668

    assert source_counts == Counter({
        SOURCE: 1650,
        'KIT_LF_AC_PHASE_POWER': 18
    })

    assert coverage_counts[COVERAGE] == 1650
    assert sum(qc.values()) == 1668

    session_medians = [
        statistics.median(values)
        for values in sessions.values()
    ]

    comparisons = []

    for x in sorted(
        cases,
        key=lambda row: row['incident_number']
    ):
        required = float(
            x['minimum_battery_side_charge_for_return_kwh']
        )

        assert (
            required > 0
            and required <= 11.25 + 0.000001
        )

        matches = sum(
            y + 0.000001 >= required
            for y in accepted
        )

        session_matches = sum(
            y + 0.000001 >= required
            for y in session_medians
        )

        comparisons.append({
            'incident_number':
                x['incident_number'],
            'origin_station_number':
                x['origin_station_number'],
            'selected_dc_proxy_source_id':
                x['selected_dc_proxy_source_id'],
            'battery_energy_required_kwh':
                f'{required:.6f}',
            'ac_input_required_kwh_eta90':
                f'{required / ETA:.6f}',
            'valid_epfl_15min_windows':
                len(accepted),
            'valid_epfl_session_count':
                len(session_medians),
            'window_energy_meets_requirement':
                matches,
            'window_fraction':
                f'{matches / len(accepted):.6f}'
                if accepted else '',
            'session_median_energy_meets_requirement':
                session_matches,
            'session_median_fraction':
                f'{session_matches / len(session_medians):.6f}'
                if session_medians else '',
            'interpretation':
                'INDEPENDENT_MEASURED_ENERGY_ENVELOPE'
                if accepted
                else 'NO_QUALIFYING_MEASUREMENT',
            'reserve_preserved_precharge': 'YES',
            'sf_site_energy_delivered_observed': 'NO',
            'real_time_availability_verified': 'NO',
            'vehicle_connector_compatibility_verified':
                'NO',
            'mission_completion_observed': 'NO'
        })

    write_csv(
        QC,
        list(window_rows[0]),
        window_rows
    )

    write_csv(
        OUT,
        list(comparisons[0]),
        comparisons
    )

    report = {
        'stage': '0.17R2',
        'status': (
            'SF_EPFL_EXPLICIT_COVERAGE_CORRECTED_COMPARISON_AUDITED'
            if accepted
            else 'SF_EPFL_EXPLICIT_COVERAGE_GATED_NO_VALID_WINDOWS'
        ),
        'project_root': str(ROOT),
        'created_utc':
            datetime.now(timezone.utc).isoformat(),
        'source_stage17q_sha256': sha(Q),
        'source_stage17r_sha256': sha(R),
        'source_stage13b_sha256': sha(B),
        'source_windows_sha256': sha(measured),
        'source_window_path':
            str(measured.relative_to(ROOT)),
        'explicit_accepted_coverage_label':
            COVERAGE,
        'source_counts': dict(source_counts),
        'coverage_counts': dict(coverage_counts),
        'resolution_counts': dict(resolution_counts),
        'qc_counts': dict(qc),
        'accepted_windows': len(accepted),
        'accepted_distinct_sessions':
            len(session_medians),
        'measured_battery_kwh_eta90_stats':
            stats(accepted),
        'session_median_battery_kwh_eta90_stats':
            stats(session_medians),
        'reserve_safe_cases': 5,
        'precharge_reserve_breached_cases_excluded': 96,
        'case_csv':
            str(OUT.relative_to(ROOT)),
        'case_csv_sha256': sha(OUT),
        'window_qc_csv':
            str(QC.relative_to(ROOT)),
        'window_qc_sha256': sha(QC),
        'charging_efficiency_assumed': ETA,
        'ac_power_cap_kw_assumed': 50,
        'case_comparison_is_observed_sf_charging_success':
            False,
        'charger_availability_verified': False,
        'charger_compatibility_verified': False,
        'observed_ev_missions': False,
        'previous_stage_outputs_modified': False,
        'original_sources_modified': False,
        'prism_modified': False
    }

    temp = AUDIT.with_name(
        AUDIT.name + '.part'
    )

    try:
        temp.write_text(
            json.dumps(
                report,
                indent=2,
                ensure_ascii=False
            ) + '\n',
            encoding='utf-8'
        )
        temp.replace(AUDIT)
    finally:
        temp.unlink(missing_ok=True)

    print()
    print('========== FROMNCHARGE 0.17R2 ==========')

    for key in (
        'status',
        'source_counts',
        'coverage_counts',
        'resolution_counts',
        'qc_counts',
        'accepted_windows',
        'accepted_distinct_sessions',
        'measured_battery_kwh_eta90_stats',
        'session_median_battery_kwh_eta90_stats'
    ):
        print(key.upper() + ':', report[key])

    for x in comparisons:
        print(
            'EVENT:',
            x['incident_number'],
            '| REQUIRED_KWH:',
            x['battery_energy_required_kwh'],
            '| MATCHED_WINDOWS:',
            x['window_energy_meets_requirement'],
            '/',
            x['valid_epfl_15min_windows'],
            '| MATCHED_SESSION_MEDIANS:',
            x['session_median_energy_meets_requirement'],
            '/',
            x['valid_epfl_session_count']
        )

    print('CASE_SHA256:', report['case_csv_sha256'])
    print('WINDOW_QC_SHA256:', report['window_qc_sha256'])
    print('AUDIT_SHA256:', sha(AUDIT))
    print('PREVIOUS_OUTPUTS_MODIFIED: NO')
    print('PRISM_MODIFIED: NO')
    print('========== END ==========')


if __name__ == '__main__':
    main()
