#!/usr/bin/env python3
"""FromNCharge 0.17R: EPFL DC-system AC-input energy envelope.

Source measurement is not a San Francisco station observation.
No inference of charger availability or actual emergency-EV completion.
"""
import csv
import hashlib
import json
import math
import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

Q = T / 'stage17q_sf_charge_requirement_empirical_preflight_audit.json'
P = T / 'stage17p_sf_charger_detour_audit.json'
B = T / 'stage13b_empirical_charging_envelopes.json'

CASES = T / 'stage17r_sf_reserve_safe_empirical_charge_envelope.csv'
WINDOWS = T / 'stage17r_sf_epfl_measured_window_qc.csv'
AUDIT = T / 'stage17r_sf_epfl_15min_envelope_audit.json'

# Unknown coverage labels are not silently accepted.
COMPLETE_LABELS = {
    'complete', 'full', 'valid', 'pass', 'passed', 'ok',
    'complete_15min', 'complete_15_min',
    '15min_complete', '15_min_complete',
    'full_15min', 'full_15_min',
    'full_window', 'complete_window',
    'fully_observed', 'fully_covered',
    'complete_15_min_window', 'full_15_min_window',
    'observed_complete',
    'contiguous_15min', 'contiguous_15_min',
    'continuous_15min', 'continuous_15_min',
}


def sha(p):
    h = hashlib.sha256()

    with p.open('rb') as f:
        for chunk in iter(
            lambda: f.read(1048576), b''
        ):
            h.update(chunk)

    return h.hexdigest()


def load(path):
    with path.open(
        newline='', encoding='utf-8-sig'
    ) as f:
        yield from csv.DictReader(f)


def write(path, fields, rows):
    tmp = path.with_name(path.name + '.part')

    try:
        with tmp.open(
            'w', newline='', encoding='utf-8'
        ) as f:
            writer = csv.DictWriter(
                f, fieldnames=fields
            )
            writer.writeheader()
            writer.writerows(rows)

        tmp.replace(path)

    finally:
        tmp.unlink(missing_ok=True)


def value(s):
    try:
        x = float(s)
        return x if math.isfinite(x) else None
    except (ValueError, TypeError):
        return None


def quantiles(values):
    if not values:
        return None

    v = sorted(values)

    def pct(q):
        pos = (len(v) - 1) * q
        i = int(pos)
        j = min(i + 1, len(v) - 1)

        return round(
            v[i] * (1 - (pos - i))
            + v[j] * (pos - i), 6
        )

    return {
        'count': len(v),
        'min': round(v[0], 6),
        'p50': pct(0.5),
        'p90': pct(0.9),
        'max': round(v[-1], 6)
    }


def main():
    q = json.loads(
        Q.read_text(encoding='utf-8')
    )
    p = json.loads(
        P.read_text(encoding='utf-8')
    )
    b = json.loads(
        B.read_text(encoding='utf-8')
    )

    assert (
        q['project_root']
        == p['project_root']
        == str(ROOT)
    )
    assert q['source_17p_sha256'] == sha(P)
    assert q['target_holdout_incidents'] == 101
    assert q['reserve_safe_before_charging'] == 5
    assert (
        q['physical_only_reserve_breached_before_charging']
        == 96
    )

    pre = q['empirical_window_source_preflight']

    assert pre['windows_checksum_verified'] is True
    assert pre['windows_rows'] == 1668
    assert pre['metadata_sha256'] == sha(B)

    requirement_path = ROOT / q['output_csv']

    assert sha(requirement_path) == (
        q['output_csv_sha256']
    )

    measured_path = (
        ROOT / pre['windows_csv']
    ).resolve()

    if not measured_path.is_relative_to(
        ROOT.resolve()
    ):
        raise RuntimeError(
            'Measured source outside project root'
        )

    assert sha(measured_path) == (
        pre['windows_sha256_expected']
    )
    assert sha(measured_path) == (
        b['windows_csv_sha256']
    )

    requirements = list(
        load(requirement_path)
    )

    assert len(requirements) == 101
    assert len({
        r['incident_number']
        for r in requirements
    }) == 101

    reserve_safe = [
        r for r in requirements
        if r['access_class']
        == 'RESERVE_SAFE_CHARGER_PATH_EXISTS'
    ]

    reserve_breached = [
        r for r in requirements
        if r['access_class']
        == 'PHYSICAL_ONLY_RESERVE_BREACHED_BEFORE_CHARGER'
    ]

    assert len(reserve_safe) == 5
    assert len(reserve_breached) == 96

    qc = Counter()
    source_counts = Counter()
    coverage_counts = Counter()
    resolution_counts = Counter()

    accepted_battery_kwh = []
    by_session = defaultdict(list)
    window_rows = []

    for r in load(measured_path):
        source = r['source']

        source_counts[source] += 1

        coverage = str(
            r['coverage_status'] or ''
        ).strip()

        normalized = re.sub(
            r'[^a-z0-9]+',
            '_',
            coverage.lower()
        ).strip('_')

        coverage_counts[
            coverage or '<EMPTY>'
        ] += 1

        resolution_counts[
            str(
                r['sample_resolution']
                or '<EMPTY>'
            )
        ] += 1

        ac_kwh = value(
            r['observed_ac_kwh_cap_50kw']
        )

        minutes = value(
            r['observed_interval_min']
        )

        bins = value(
            r['observed_bins']
        )

        session = str(
            r['session_key'] or ''
        ).strip()

        if source != 'EPFL_DC_AC_INPUT':
            decision = 'EXCLUDED_NON_EPFL_DC'

        elif normalized not in COMPLETE_LABELS:
            decision = (
                'EXCLUDED_COVERAGE_LABEL_NOT_EXPLICITLY_VERIFIED'
            )

        elif (
            minutes is None
            or not (14.95 <= minutes <= 15.05)
        ):
            decision = 'EXCLUDED_NOT_FULL_15_MIN_INTERVAL'

        elif bins is None or bins <= 0:
            decision = 'EXCLUDED_NO_OBSERVED_BINS'

        elif (
            ac_kwh is None
            or ac_kwh < 0
            or ac_kwh > 12.5001
        ):
            decision = (
                'EXCLUDED_BAD_OR_OVER_50KW_AC_ENERGY'
            )

        elif not session:
            decision = 'EXCLUDED_MISSING_SESSION_KEY'

        else:
            decision = (
                'EPFL_15MIN_MEASURED_ENVELOPE_ACCEPTED'
            )

            # Assumed AC-input-to-battery efficiency.
            battery_kwh = 0.90 * ac_kwh

            accepted_battery_kwh.append(
                battery_kwh
            )

            by_session[session].append(
                battery_kwh
            )

        qc[decision] += 1

        window_rows.append({
            'source': source,
            'session_key': session,
            'sample_resolution':
                r['sample_resolution'],
            'coverage_status': coverage,
            'observed_interval_min':
                r['observed_interval_min'],
            'observed_bins':
                r['observed_bins'],
            'observed_ac_kwh_cap_50kw':
                r['observed_ac_kwh_cap_50kw'],
            'qc_decision': decision,
            'battery_kwh_eta_0_90':
                f'{0.90 * ac_kwh:.6f}'
                if decision == (
                    'EPFL_15MIN_MEASURED_ENVELOPE_ACCEPTED'
                )
                else ''
        })

    assert len(window_rows) == 1668

    assert source_counts == Counter({
        'EPFL_DC_AC_INPUT': 1650,
        'KIT_LF_AC_PHASE_POWER': 18
    })

    write(
        WINDOWS,
        list(window_rows[0]),
        window_rows
    )

    # One median per measurement session is a
    # sensitivity check, not an observed success rate.
    session_medians = [
        statistics.median(values)
        for values in by_session.values()
    ]

    comparisons = []

    for r in sorted(
        reserve_safe,
        key=lambda x: x['incident_number']
    ):
        required = float(
            r[
                'minimum_battery_side_charge_for_return_kwh'
            ]
        )

        assert 0 < required < 12.0

        assert r[
            'reserve_policy_preserved_before_charging'
        ] == 'YES'

        matched_windows = sum(
            energy + 1e-9 >= required
            for energy in accepted_battery_kwh
        )

        matched_sessions = sum(
            energy + 1e-9 >= required
            for energy in session_medians
        )

        comparisons.append({
            'incident_number':
                r['incident_number'],
            'origin_station_number':
                r['origin_station_number'],
            'selected_dc_proxy_source_id':
                r['selected_dc_proxy_source_id'],
            'battery_energy_needed_kwh':
                f'{required:.6f}',
            'ac_input_kwh_needed_at_eta_0_90':
                f'{required / 0.90:.6f}',
            'theoretical_battery_kwh_cap_50kw_15min_eta_0_90':
                '11.250000',
            'theoretical_limit_satisfied':
                'YES'
                if required <= 11.25 + 1e-9
                else 'NO',
            'epfl_qc_accepted_windows':
                len(accepted_battery_kwh),
            'epfl_qc_accepted_sessions':
                len(session_medians),
            'epfl_windows_energy_at_least_requirement':
                matched_windows,
            'epfl_windows_matching_fraction':
                (
                    f'{matched_windows / len(accepted_battery_kwh):.6f}'
                    if accepted_battery_kwh
                    else ''
                ),
            'epfl_session_medians_at_least_requirement':
                matched_sessions,
            'epfl_session_median_matching_fraction':
                (
                    f'{matched_sessions / len(session_medians):.6f}'
                    if session_medians
                    else ''
                ),
            'measurement_evidence_status':
                'EPFL_REFERENCE_ENVELOPE_COMPARABLE'
                if accepted_battery_kwh
                else 'NO_EXPLICITLY_QUALIFIED_EPFL_WINDOWS',
            'reserve_policy_preserved_before_charging':
                'YES',
            'charger_availability_verified': 'NO',
            'vehicle_compatibility_verified': 'NO',
            'delivered_charging_at_sf_site_verified':
                'NO',
            'actual_emergency_ev_mission_completed':
                'NO'
        })

    write(
        CASES,
        list(comparisons[0]),
        comparisons
    )

    if accepted_battery_kwh:
        status = (
            'SF_EPFL_15MIN_REFERENCE_ENVELOPE_COMPARISON_AUDITED'
        )
    else:
        status = (
            'SF_EPFL_COVERAGE_GATE_UNRESOLVED_NO_CAPACITY_COMPARISON'
        )

    report = {
        'stage': '0.17R',
        'status': status,
        'project_root': str(ROOT),
        'generated_utc':
            datetime.now(timezone.utc).isoformat(),
        'source_stage17q_sha256': sha(Q),
        'source_stage17p_sha256': sha(P),
        'source_stage13b_sha256': sha(B),
        'measured_windows_source_sha256':
            sha(measured_path),
        'measured_windows_source_path':
            str(measured_path.relative_to(ROOT)),
        'source_counts':
            dict(source_counts),
        'coverage_status_counts':
            dict(coverage_counts),
        'sample_resolution_counts':
            dict(resolution_counts),
        'explicit_coverage_label_whitelist':
            sorted(COMPLETE_LABELS),
        'qc_counts':
            dict(qc),
        'epfl_valid_15min_windows':
            len(accepted_battery_kwh),
        'epfl_distinct_sessions':
            len(session_medians),
        'epfl_battery_kwh_eta90_distribution':
            quantiles(accepted_battery_kwh),
        'epfl_session_median_battery_kwh_distribution':
            quantiles(session_medians),
        'reserve_safe_events_compared': 5,
        'reserve_breached_precharge_events_excluded': 96,
        'per_event_csv':
            str(CASES.relative_to(ROOT)),
        'per_event_csv_sha256': sha(CASES),
        'window_qc_csv':
            str(WINDOWS.relative_to(ROOT)),
        'window_qc_sha256': sha(WINDOWS),
        'theoretical_50kw_15min_ac_kwh': 12.5,
        'assumed_ac_to_battery_efficiency': 0.90,
        'inference_scope':
            'Comparison to independent EPFL DC '
            'AC-input 15min reference windows, not '
            'probability of San Francisco charger '
            'availability or mission completion.',
        'empirical_site_specific_transfer_verified': False,
        'charger_real_time_availability_verified': False,
        'vehicle_charger_compatibility_verified': False,
        'observed_2025_electric_emergency_vehicle_outcome': False,
        'source_files_modified': False,
        'previous_results_modified': False,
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
    print('========== FROMNCHARGE 0.17R ==========')
    print('STATUS:', status)
    print('MEASURED_SOURCE_COUNTS:',
          dict(source_counts))
    print('COVERAGE_STATUS_COUNTS:',
          dict(coverage_counts))
    print('SAMPLE_RESOLUTION_COUNTS:',
          dict(resolution_counts))
    print('WINDOW_QC_COUNTS:',
          dict(qc))
    print('EPFL_VALID_15MIN_WINDOWS:',
          len(accepted_battery_kwh))
    print('EPFL_DISTINCT_SESSIONS:',
          len(session_medians))
    print(
        'BATTERY_EQUIVALENT_KWH_STATS:',
        report['epfl_battery_kwh_eta90_distribution']
    )

    for r in comparisons:
        print(
            'RESERVE_SAFE_EVENT:',
            r['incident_number'],
            '| REQUIRED_KWH:',
            r['battery_energy_needed_kwh'],
            '| QUALIFYING_WINDOWS:',
            r['epfl_windows_energy_at_least_requirement'],
            '/',
            r['epfl_qc_accepted_windows'],
            '| QUALIFYING_SESSION_MEDIANS:',
            r['epfl_session_medians_at_least_requirement'],
            '/',
            r['epfl_qc_accepted_sessions']
        )

    print('CASE_CSV_SHA256:', sha(CASES))
    print('WINDOW_QC_SHA256:', sha(WINDOWS))
    print('AUDIT_SHA256:', sha(AUDIT))
    print('SITE_SPECIFIC_CHARGING_VERIFIED: NO')
    print('PRISM_MODIFIED: NO')
    print('========== END ==========')


if __name__ == '__main__':
    main()
