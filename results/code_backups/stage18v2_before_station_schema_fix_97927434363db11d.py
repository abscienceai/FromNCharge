#!/usr/bin/env python3
"""FromNCharge 0.18V-R2: independently reconcile real Stage16D schema.

Read-only prior artifacts; source hash checks; no re-routing or simulation.
Do not silently translate unavailable fields into proven facts.
"""
import csv
import hashlib
import io
import json
import math
import os
import statistics
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'
A16 = T / 'stage16d_london_equal164_charge_mission_audit.json'
ACB = T / 'stage16cb_london_equal164_closure_audit.json'
ACC = T / 'stage16cc_london_equal164_mission_route_audit.json'
AU = T / 'stage18u_four_city_and_manuscript_readiness_audit.json'
AS = T / 'stage18s_seattle_measured_completion_independent_audit.json'
OUT = T / 'stage18v2_london_33_mask_actual_schema_summary.csv'
AUDIT = T / 'stage18v2_london_actual_schema_reconciliation_audit.json'

SCENARIO_COLS = {
    'mask_id', 'road_variant', 'site_loss_fraction', 'site_replicate',
    'ports_per_site', 'vehicle_profile', 'starting_soc', 'holdout_pairs',
    'old_nocharge_feasible', 'new_nocharge_feasible',
    'old_charging_feasible', 'frozen_charging_feasible',
    'refitted_charging_feasible', 'frozen_vs_old_pp',
    'refit_vs_frozen_pp', 'refit_vs_old_pp', 'unreachable_pairs',
    'holdout_used_for_fit', 'observed_outage'
}

STATION_ALIASES = {
    'station': ('station_name', 'station', 'station_id', 'deployed_station'),
    'holdout_pairs': ('holdout_pairs',),
    'old_nocharge': ('old_nocharge_feasible',),
    'new_nocharge': ('new_nocharge_feasible',),
    'old_charging': ('old_charging_feasible', 'old_intact_feasible'),
    'frozen': ('frozen_charging_feasible', 'new_frozen_feasible'),
    'refitted': ('refitted_charging_feasible', 'new_refitted_feasible'),
}

COHORT = 3096
STATION_COUNT = 101
MASK_COUNT = 33
SCENARIOS_PER_MASK = 32


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def load_audit(path, required_status):
    if not path.is_file():
        raise RuntimeError('Missing audit: ' + str(path))
    obj = json.loads(path.read_text(encoding='utf-8'))
    if obj.get('status') != required_status:
        raise RuntimeError('Audit status mismatch: ' + str(path))
    return obj


def checked_source(relative_path, digest):
    p = (ROOT / relative_path).resolve()
    if not p.is_relative_to(ROOT.resolve()) or not p.is_file():
        raise RuntimeError('Missing/outside-root source: ' + str(p))
    if sha(p) != digest:
        raise RuntimeError('Source SHA256 mismatch: ' + str(p))
    return p


def header_reader(path, required):
    f = path.open(newline='', encoding='utf-8-sig')
    reader = csv.DictReader(f)
    columns = set(reader.fieldnames or [])

    if None in columns or len(columns) != len(reader.fieldnames or []):
        f.close()
        raise RuntimeError('Duplicate/empty CSV header: ' + str(path))

    print('SOURCE_CSV_HEADER:', path.name, sorted(columns), flush=True)

    absent = required - columns
    if absent:
        f.close()
        raise RuntimeError(
            'Source schema missing columns: ' + repr(sorted(absent))
        )
    return f, reader, columns


def i(value, label):
    try:
        decimal = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise RuntimeError(
            'Invalid integer ' + label + ': ' + repr(value)
        ) from exc
    if not decimal.is_finite() or decimal != decimal.to_integral_value():
        raise RuntimeError('Noninteger ' + label + ': ' + repr(value))
    return int(decimal)


def f(value, label):
    try:
        out = float(value)
    except (ValueError, TypeError) as exc:
        raise RuntimeError(
            'Invalid number ' + label + ': ' + repr(value)
        ) from exc
    if not math.isfinite(out):
        raise RuntimeError('Nonfinite number ' + label)
    return out


def fractional(value):
    try:
        d = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise RuntimeError('Invalid fraction') from exc
    if not d.is_finite() or not 0 <= d <= 1:
        raise RuntimeError('Site loss fraction outside [0,1]')
    return format(d.normalize(), 'f')


def false_flag(value, label):
    if str(value).strip().lower() not in ('0', 'false', 'no'):
        raise RuntimeError(
            'Expected explicit false for '
            + label + ': ' + repr(value)
        )


def group_key(r):
    return (
        r['mask_id'],
        fractional(r['site_loss_fraction']),
        i(r['site_replicate'], 'site_replicate'),
        i(r['ports_per_site'], 'ports_per_site'),
        r['vehicle_profile'],
    )


def immutable(path, payload):
    if path.exists():
        if path.read_bytes() != payload:
            raise RuntimeError('Refusing overwrite: ' + str(path))
        return 'IDENTICAL_REUSED'

    temp = path.with_name(path.name + '.tmp')
    temp.write_bytes(payload)
    os.replace(temp, path)
    return 'CREATED'


def csv_bytes(rows):
    output = io.StringIO(newline='')
    writer = csv.DictWriter(
        output,
        fieldnames=list(rows[0]),
        lineterminator='\n'
    )
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode('utf-8')


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18V-R2 ==========',
        flush=True
    )

    d = load_audit(
        A16, 'EQUAL164_CHARGING_MISSION_SENSITIVITY_COMPLETED'
    )
    cb = load_audit(
        ACB, 'LONDON_EQUAL_164_DIRECTED_ARC_CLOSURE_MASKS_VERIFIED'
    )
    cc = load_audit(
        ACC, 'LONDON_EQUAL164_HOLDOUT_DIRECTED_ROUTES_AUDITED'
    )
    u = load_audit(
        AU, 'FOUR_CITY_EVIDENCE_AND_PRISM_TEX_LOCATION_INVENTORY_AUDITED'
    )
    s = load_audit(
        AS,
        'SEATTLE_8568_EPFL_MEASURED_RETURN_AND_CHARGE_ESSENTIAL_GAINS_INDEPENDENTLY_AUDITED'
    )

    for left, right in (
        (d['source_stage16cb_audit_sha256'], sha(ACB)),
        (d['source_stage16cc_audit_sha256'], sha(ACC)),
        (cc['mask_audit_sha256'], sha(ACB)),
        (u['source_18s_audit_sha256'], sha(AS)),
    ):
        if left != right:
            raise RuntimeError('Upstream SHA256 lineage mismatch')

    contract = {
        'scenario_rows': MASK_COUNT * SCENARIOS_PER_MASK,
        'station_outcome_rows':
            MASK_COUNT * SCENARIOS_PER_MASK * STATION_COUNT,
        'mask_count': MASK_COUNT,
        'directed_arcs_per_mask': 164,
        'holdout_pairs_per_scenario': COHORT,
    }

    for field, expected in contract.items():
        if i(d[field], field) != expected:
            raise RuntimeError(
                'Stage16D contract mismatch: ' + field
            )

    if d['training_incident_routes_recomputed'] is not False:
        raise RuntimeError('Prior method changed: training routes')

    print(
        'REAL_STAGE16D_JSON_AND_UPSTREAM_SHA256: VERIFIED',
        flush=True
    )

    scenario_path = checked_source(
        d['scenario_file'], d['scenario_sha256']
    )
    station_path = checked_source(
        d['station_file'], d['station_sha256']
    )

    sf, sr, scol = header_reader(
        scenario_path, SCENARIO_COLS
    )

    scenarios = {}
    by_mask = defaultdict(list)
    count = 0
    source_labels = Counter()
    reserve_labels = Counter()

    try:
        for row in sr:
            count += 1
            key = group_key(row)

            if key in scenarios:
                raise RuntimeError(
                    'Duplicate scenario identity: ' + repr(key)
                )

            if not key[0] or not key[4]:
                raise RuntimeError('Blank mask/profile identity')

            if key[3] not in (1, 2):
                raise RuntimeError('Unexpected ports per site')

            if i(row['holdout_pairs'], 'scenario holdout') != COHORT:
                raise RuntimeError(
                    'Scenario holdout denominator mismatch'
                )

            false_flag(
                row['holdout_used_for_fit'],
                'holdout_used_for_fit'
            )
            false_flag(
                row['observed_outage'],
                'observed_outage'
            )

            soc = f(row['starting_soc'], 'starting_soc')
            if not (0 <= soc <= 1):
                raise RuntimeError('SOC outside [0,1]')

            old_base = i(
                row['old_nocharge_feasible'], 'old_nocharge'
            )
            new_base = i(
                row['new_nocharge_feasible'], 'new_nocharge'
            )
            old_total = i(
                row['old_charging_feasible'], 'old_charging'
            )
            frozen = i(
                row['frozen_charging_feasible'], 'frozen'
            )
            refit = i(
                row['refitted_charging_feasible'], 'refitted'
            )
            unreachable = i(
                row['unreachable_pairs'], 'unreachable_pairs'
            )

            if not all(
                0 <= z <= COHORT
                for z in (
                    old_base, new_base, old_total,
                    frozen, refit, unreachable
                )
            ):
                raise RuntimeError(
                    'Counts outside holdout denominator'
                )

            if not (
                old_base <= old_total
                and new_base <= frozen
                and new_base <= refit
            ):
                raise RuntimeError(
                    'Charge/detour feasibility ordering failed'
                )

            for label, result in (
                (
                    'frozen_vs_old_pp',
                    100.0 * (frozen - old_total) / COHORT
                ),
                (
                    'refit_vs_frozen_pp',
                    100.0 * (refit - frozen) / COHORT
                ),
                (
                    'refit_vs_old_pp',
                    100.0 * (refit - old_total) / COHORT
                ),
            ):
                if abs(f(row[label], label) - result) > 1.1e-6:
                    raise RuntimeError(
                        'Percentage-point arithmetic mismatch: '
                        + repr((key, label))
                    )

            if 'measured_source' in row:
                source_labels[row['measured_source']] += 1
            if 'reserve_policy' in row:
                reserve_labels[row['reserve_policy']] += 1

            scenarios[key] = row
            by_mask[key[0]].append(row)
    finally:
        sf.close()

    if (
        count != 1056
        or len(by_mask) != MASK_COUNT
        or any(len(v) != 32 for v in by_mask.values())
    ):
        raise RuntimeError(
            'London scenario grid not 33 x 32'
        )

    print(
        'REAL_1056_SCENARIOS_AND_PP_ARITHMETIC: VERIFIED',
        flush=True
    )
    print(
        'MEASURED_SOURCE_VALUES:',
        dict(source_labels),
        flush=True
    )
    print(
        'RESERVE_POLICY_VALUES:',
        dict(reserve_labels),
        flush=True
    )

    # Station CSV is checked against explicit known aliases.
    # Missing/ambiguous meanings cause a hard failure.
    required_station_keys = {
        'mask_id', 'site_loss_fraction', 'site_replicate',
        'ports_per_site', 'vehicle_profile'
    }

    tf, tr, tcols = header_reader(
        station_path, required_station_keys
    )

    station_map = {}

    for role, candidates in STATION_ALIASES.items():
        found = [x for x in candidates if x in tcols]

        if len(found) != 1:
            tf.close()
            raise RuntimeError(
                'Station role ambiguous/missing: '
                + role + ' candidates=' + repr(found)
            )

        station_map[role] = found[0]

    print(
        'STATION_FIELDS_MAPPED:',
        station_map,
        flush=True
    )

    totals = defaultdict(lambda: {
        'stations': set(),
        'holdout': 0,
        'old_nocharge': 0,
        'new_nocharge': 0,
        'old_charging': 0,
        'frozen': 0,
        'refitted': 0,
    })

    station_rows = 0

    try:
        for row in tr:
            station_rows += 1
            key = group_key(row)

            if key not in scenarios:
                raise RuntimeError(
                    'Station row lacks scenario identity: '
                    + repr(key)
                )

            group = totals[key]
            name = row[station_map['station']].strip()

            if not name or name in group['stations']:
                raise RuntimeError(
                    'Duplicate or blank station: '
                    + repr((key, name))
                )

            group['stations'].add(name)
            group['holdout'] += i(
                row[station_map['holdout_pairs']],
                'station holdout'
            )

            for role in (
                'old_nocharge', 'new_nocharge',
                'old_charging', 'frozen', 'refitted'
            ):
                z = i(
                    row[station_map[role]],
                    'station ' + role
                )

                if not 0 <= z <= COHORT:
                    raise RuntimeError(
                        'Station feasibility count invalid'
                    )

                group[role] += z
    finally:
        tf.close()

    if (
        station_rows != 106656
        or set(totals) != set(scenarios)
    ):
        raise RuntimeError('Station table incomplete')

    same_station_sets = None

    for key, source in scenarios.items():
        aggregated = totals[key]

        if (
            len(aggregated['stations']) != STATION_COUNT
            or aggregated['holdout'] != COHORT
        ):
            raise RuntimeError(
                'Missing station or holdout denominator: '
                + repr(key)
            )

        for role, field in (
            ('old_nocharge', 'old_nocharge_feasible'),
            ('new_nocharge', 'new_nocharge_feasible'),
            ('old_charging', 'old_charging_feasible'),
            ('frozen', 'frozen_charging_feasible'),
            ('refitted', 'refitted_charging_feasible')
        ):
            if aggregated[role] != i(source[field], field):
                raise RuntimeError(
                    'Station/scenario aggregate mismatch: '
                    + repr((key, role))
                )

        names = frozenset(aggregated['stations'])

        if same_station_sets is None:
            same_station_sets = names
        elif same_station_sets != names:
            raise RuntimeError(
                'Station cohort differs across scenario masks'
            )

    print(
        'REAL_106656_STATION_ROWS_TO_1056_SCENARIOS: VERIFIED',
        flush=True
    )

    output = []
    all_changes = []

    for mask_id in sorted(by_mask):
        group = by_mask[mask_id]

        combos = {
            (
                fractional(row['site_loss_fraction']),
                i(row['site_replicate'], 'rep'),
                i(row['ports_per_site'], 'ports'),
                row['vehicle_profile']
            )
            for row in group
        }

        if len(combos) != 32:
            raise RuntimeError(
                'Duplicated mask design combinations'
            )

        losses = {c[:2] for c in combos}
        ports = {c[2] for c in combos}
        profiles = {c[3] for c in combos}

        if (
            len(losses) != 8
            or ports != {1, 2}
            or profiles != {'scenario_M', 'scenario_H'}
        ):
            raise RuntimeError(
                '8 site masks x 2 ports x 2 profiles design mismatch'
            )

        unreachable = {
            i(row['unreachable_pairs'], 'unreachable')
            for row in group
        }

        if len(unreachable) != 1:
            raise RuntimeError(
                'Road closure reachability depends on site mask'
            )

        variants = {row['road_variant'] for row in group}

        if len(variants) != 1:
            raise RuntimeError(
                'Different road variants within same mask'
            )

        diffs = [
            f(x['refit_vs_frozen_pp'], 'refit_vs_frozen_pp')
            for x in group
        ]

        base_diffs = [
            f(x['refit_vs_old_pp'], 'refit_vs_old_pp')
            for x in group
        ]

        all_changes.extend(diffs)

        pos = sum(x > 1e-6 for x in diffs)
        neg = sum(x < -1e-6 for x in diffs)
        zero = len(diffs) - pos - neg

        output.append({
            'mask_id': mask_id,
            'road_variant': next(iter(variants)),
            'directed_arcs_removed_per_mask': 164,
            'holdout_pairs_per_scenario': COHORT,
            'site_loss_masks': 8,
            'scenarios': len(group),
            'newly_unreachable_holdout_pairs':
                next(iter(unreachable)),
            'refit_vs_frozen_positive_scenarios': pos,
            'refit_vs_frozen_zero_scenarios': zero,
            'refit_vs_frozen_negative_scenarios': neg,
            'refit_vs_frozen_mean_pp':
                f'{statistics.mean(diffs):.6f}',
            'refit_vs_frozen_median_pp':
                f'{statistics.median(diffs):.6f}',
            'refit_vs_frozen_min_pp':
                f'{min(diffs):.6f}',
            'refit_vs_frozen_max_pp':
                f'{max(diffs):.6f}',
            'refit_vs_old_mean_pp':
                f'{statistics.mean(base_diffs):.6f}',
            'repeat_masks_reuse_same_holdout_pairs': 'YES',
            'comparable_seattle_road_closure_definition': 'NO',
        })

        print(
            'LONDON_MASK:',
            mask_id,
            'UNREACHABLE:',
            next(iter(unreachable)),
            'REFIT_POS_ZERO_NEG:',
            pos, zero, neg,
            'MEAN_REFIT_PP:',
            f'{statistics.mean(diffs):.6f}',
            flush=True
        )

    overall = {
        'positive': sum(x > 1e-6 for x in all_changes),
        'zero': sum(abs(x) <= 1e-6 for x in all_changes),
        'negative': sum(x < -1e-6 for x in all_changes),
    }

    print(
        'LONDON_OVERALL_REFIT_POS_ZERO_NEG:',
        *(
            overall[x]
            for x in ('positive', 'zero', 'negative')
        ),
        flush=True
    )
    print(
        'LONDON_OVERALL_REFIT_MEAN_PP:',
        f'{statistics.mean(all_changes):.6f}',
        flush=True
    )

    output_status = immutable(
        OUT, csv_bytes(output)
    )

    record = {
        'stage': '0.18V-R2',
        'status':
            'LONDON_1056_REAL_SCHEMA_SCENARIOS_106656_STATIONS_RECONCILED',
        'source_16d_audit_sha256': sha(A16),
        'source_16cb_audit_sha256': sha(ACB),
        'source_16cc_audit_sha256': sha(ACC),
        'source_18u_audit_sha256': sha(AU),
        'source_18s_audit_sha256': sha(AS),
        'scenario_file':
            str(scenario_path.relative_to(ROOT)),
        'scenario_sha256': sha(scenario_path),
        'station_file':
            str(station_path.relative_to(ROOT)),
        'station_sha256': sha(station_path),
        'station_column_map': station_map,
        'scenario_rows': count,
        'station_outcome_rows': station_rows,
        'masks': len(output),
        'holdout_pairs_per_scenario': COHORT,
        'refit_vs_frozen_sign_counts': overall,
        'refit_vs_frozen_mean_pp':
            statistics.mean(all_changes),
        'measured_source_labels': dict(source_labels),
        'reserve_policy_labels': dict(reserve_labels),
        'summary_csv':
            str(OUT.relative_to(ROOT)),
        'summary_sha256': sha(OUT),
        'method_limits': {
            'actual_stage16d_engine_source_file_located_and_hash_verified':
                False,
            'training_route_not_recomputed_as_declared_in_stage16d_audit':
                True,
            'holdout_not_used_for_fit_as_recorded_in_every_scenario':
                True,
            'real_emergency_EV_missions_observed': False,
            'real_road_outages_observed': False,
            'seattle_physical_segment_masks_equivalent_to_london_164_arcs':
                False,
            'same_holdout_observations_repeated_across_masks':
                True,
            'previous_outputs_modified': False,
            'raw_data_modified': False,
            'manuscript_modified': False,
            'git_push_performed': False,
        }
    }

    audit_status = immutable(
        AUDIT,
        (
            json.dumps(
                record,
                sort_keys=True,
                ensure_ascii=False,
                indent=2
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '\n========== FINAL 0.18V-R2 ==========',
        flush=True
    )
    print('STATUS:', record['status'])
    print('REAL_SCENARIO_ROWS:', count)
    print('REAL_STATION_ROWS:', station_rows)
    print('ROAD_MASKS:', len(output))
    print('HOLDOUT_PAIRS_PER_SCENARIO:', COHORT)
    print('SOURCE_ENGINE_HASH_VERIFIED: NO')
    print('MASK_SUMMARY_STATUS:', output_status)
    print('AUDIT_STATUS:', audit_status)
    print('MASK_SUMMARY_SHA256:', sha(OUT))
    print('AUDIT_SHA256:', sha(AUDIT))
    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('GITHUB_UPLOAD_PERFORMED: NO')
    print('========== REPORT END =========', flush=True)


if __name__ == '__main__':
    main()
