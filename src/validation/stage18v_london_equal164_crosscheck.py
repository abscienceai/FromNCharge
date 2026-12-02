#!/usr/bin/env python3
"""FromNCharge 0.18V — independent London 16D scenario/station audit.

Reconcile 1056 scenario rows against 106656 station outcomes,
without rerouting, altering previous outputs or claiming
that Seattle and London closure intensities are equivalent.
"""

import csv
import hashlib
import io
import json
import math
import statistics
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

D = T / 'stage16d_london_equal164_charge_mission_audit.json'
CB = T / 'stage16cb_london_equal164_closure_audit.json'
CC = T / 'stage16cc_london_equal164_mission_route_audit.json'
U = T / 'stage18u_four_city_and_manuscript_readiness_audit.json'
S = T / 'stage18s_seattle_measured_completion_independent_audit.json'

SUMMARY = T / 'stage18v_london_equal164_mask_reconciliation.csv'
AUDIT = T / 'stage18v_london_equal164_independent_reconciliation_audit.json'

LONDON_TEX = (
    ROOT /
    'results/manuscript_fragments/'
    'stage16g_london_equal164_results.tex'
)

REQUIRED_SCENARIO = {
    'mask_id', 'road_variant', 'road_replicate',
    'directed_arcs_removed', 'site_loss_fraction',
    'site_replicate', 'ports_per_site',
    'vehicle_profile', 'holdout_pairs',
    'old_nocharge_feasible',
    'new_nocharge_feasible',
    'old_intact_charging_feasible',
    'new_frozen_slot_charging_feasible',
    'new_refitted_train_charging_feasible',
    'refit_vs_frozen_pp',
    'refit_vs_intact_change_pp',
}

REQUIRED_STATION = {
    'mask_id', 'site_loss_fraction', 'site_replicate',
    'ports_per_site', 'vehicle_profile',
    'station_name', 'holdout_pairs',
    'old_nocharge_feasible', 'new_nocharge_feasible',
    'old_intact_feasible', 'new_frozen_feasible',
    'new_refitted_feasible',
}

COUNTS = {
    'old_nocharge_feasible': 'old_nocharge_feasible',
    'new_nocharge_feasible': 'new_nocharge_feasible',
    'old_intact_charging_feasible': 'old_intact_feasible',
    'new_frozen_slot_charging_feasible': 'new_frozen_feasible',
    'new_refitted_train_charging_feasible': 'new_refitted_feasible',
}


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda: f.read(1048576), b''):
            h.update(b)
    return h.hexdigest()


def audit(path, expected):
    if not path.is_file():
        raise RuntimeError('Missing audit: ' + str(path))

    d = json.loads(path.read_text(encoding='utf-8'))

    if d.get('status') != expected:
        raise RuntimeError(
            'Unexpected status in ' + str(path)
            + ': ' + repr(d.get('status'))
        )

    return d


def checked(relative, digest):
    path = ROOT / relative

    if not path.is_file() or sha(path) != digest:
        raise RuntimeError(
            'Source SHA256 mismatch: ' + str(path)
        )

    return path


def read_rows(path, required):
    with path.open(
        encoding='utf-8-sig',
        newline=''
    ) as f:
        reader = csv.DictReader(f)
        columns = set(reader.fieldnames or [])

        missing = required - columns
        if missing:
            raise RuntimeError(
                'Required columns absent from '
                + str(path) + ': '
                + repr(sorted(missing))
                + ' AVAILABLE: '
                + repr(sorted(columns))
            )

        return list(reader)


def immutable(path, payload):
    if path.exists():
        if path.read_bytes() != payload:
            raise RuntimeError(
                'Refusing overwrite: ' + str(path)
            )

        return 'IDENTICAL_REUSED'

    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(payload)
    tmp.replace(path)
    return 'CREATED'


def group_key(row):
    # Equivalent identities in both existing source tables.
    return (
        row['mask_id'],
        format(float(row['site_loss_fraction']), '.9g'),
        int(row['site_replicate']),
        int(row['ports_per_site']),
        row['vehicle_profile'],
    )


def csv_bytes(rows):
    if not rows:
        raise RuntimeError('Empty output')

    f = io.StringIO(newline='')
    w = csv.DictWriter(
        f,
        fieldnames=list(rows[0]),
        lineterminator='\n'
    )
    w.writeheader()
    w.writerows(rows)
    return f.getvalue().encode('utf-8')


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18V ==========',
        flush=True
    )

    d = audit(
        D,
        'EQUAL164_CHARGING_MISSION_SENSITIVITY_COMPLETED'
    )

    cb = audit(
        CB,
        'LONDON_EQUAL_164_DIRECTED_ARC_CLOSURE_MASKS_VERIFIED'
    )

    cc = audit(
        CC,
        'LONDON_EQUAL164_HOLDOUT_DIRECTED_ROUTES_AUDITED'
    )

    u = audit(
        U,
        'FOUR_CITY_EVIDENCE_AND_PRISM_TEX_LOCATION_INVENTORY_AUDITED'
    )

    s = audit(
        S,
        'SEATTLE_8568_EPFL_MEASURED_RETURN_AND_CHARGE_ESSENTIAL_GAINS_INDEPENDENTLY_AUDITED'
    )

    if (
        d['source_stage16cb_audit_sha256'] != sha(CB)
        or d['source_stage16cc_audit_sha256'] != sha(CC)
        or cc['mask_audit_sha256'] != sha(CB)
        or u['source_18s_audit_sha256'] != sha(S)
    ):
        raise RuntimeError(
            'London/Seattle source lineage mismatch'
        )

    if (
        int(d['scenario_rows']) != 1056
        or int(d['station_outcome_rows']) != 106656
        or int(d['mask_count']) != 33
        or int(d['directed_arcs_per_mask']) != 164
        or (
            'holdout_pairs' in d
            and int(d['holdout_pairs']) != 3096
        )
        or (
            'train_incident_routes_recomputed' in d
            and d['train_incident_routes_recomputed'] is not False
        )
        or (
            'training_only_charger_access_refit' in d
            and d['training_only_charger_access_refit'] is not True
        )
    ):
        raise RuntimeError(
            'London Stage16D experiment contract changed'
        )

    print(
        'LONDON_STAGE16CB_CC_D_SOURCE_SHA256: VERIFIED',
        flush=True
    )

    scenario_path = checked(
        d['output_csv'],
        d['output_sha256']
    )

    station_path = checked(
        d['station_output_csv'],
        d['station_output_sha256']
    )

    scenarios = read_rows(
        scenario_path,
        REQUIRED_SCENARIO
    )

    stations = read_rows(
        station_path,
        REQUIRED_STATION
    )

    if (
        len(scenarios) != 1056
        or len(stations) != 106656
    ):
        raise RuntimeError(
            'Full London output matrix dimensions changed'
        )

    scenario_index = {}

    for row in scenarios:
        key = group_key(row)

        if key in scenario_index:
            raise RuntimeError(
                'Duplicate scenario identity: ' + repr(key)
            )

        if (
            int(row['holdout_pairs']) != 3096
            or int(row['directed_arcs_removed']) != 164
        ):
            raise RuntimeError(
                'Holdout denominator or directed arc budget changed'
            )

        values = [
            int(row[k])
            for k in COUNTS
        ]

        if any(
            x < 0 or x > 3096
            for x in values
        ):
            raise RuntimeError(
                'Scenario feasibility count outside bounds'
            )

        old_nocharge, new_nocharge, old_charging, frozen, refit = values

        if not (
            new_nocharge <= frozen
            and new_nocharge <= refit
            and frozen <= old_charging
            and old_nocharge <= old_charging
        ):
            raise RuntimeError(
                'London scenario feasibility ordering failed'
            )

        expected_refit_pp = (
            100 * (refit - frozen) / 3096
        )

        expected_impact_pp = (
            100 * (refit - old_charging) / 3096
        )

        if (
            abs(
                float(row['refit_vs_frozen_pp'])
                - expected_refit_pp
            ) > 1.1e-6
            or abs(
                float(row['refit_vs_intact_change_pp'])
                - expected_impact_pp
            ) > 1.1e-6
        ):
            raise RuntimeError(
                'Percentage point arithmetic mismatch'
            )

        scenario_index[key] = row

    print(
        'LONDON_1056_SCENARIOS_ARITHMETIC: VERIFIED',
        flush=True
    )

    # Independently aggregate the 101 station outcomes
    # back to each one of the 1056 scenario identities.

    station_groups = defaultdict(
        lambda: {
            'count': 0,
            'station_names': set(),
            'holdout_pairs': 0,
            'totals': {
                k: 0 for k in COUNTS
            }
        }
    )

    for row in stations:
        key = group_key(row)

        if key not in scenario_index:
            raise RuntimeError(
                'Station outcome without scenario identity'
            )

        entry = station_groups[key]

        name = row['station_name']

        if not name or name in entry['station_names']:
            raise RuntimeError(
                'Missing or duplicated station within scenario'
            )

        entry['station_names'].add(name)
        entry['count'] += 1

        entry['holdout_pairs'] += int(
            row['holdout_pairs']
        )

        for scenario_field, station_field in COUNTS.items():
            entry['totals'][scenario_field] += int(
                row[station_field]
            )

    if len(station_groups) != 1056:
        raise RuntimeError(
            'Not all London scenarios have station groups'
        )

    for key, source in scenario_index.items():
        group = station_groups[key]

        if (
            group['count'] != 101
            or group['holdout_pairs'] != 3096
        ):
            raise RuntimeError(
                'Station or holdout group mismatch: '
                + repr(key)
            )

        for field in COUNTS:
            if (
                int(source[field])
                != group['totals'][field]
            ):
                raise RuntimeError(
                    '101-station reconciliation failure: '
                    + field + ' ' + repr(key)
                )

    print(
        'LONDON_106656_STATION_OUTCOMES_TO_1056_SCENARIOS: VERIFIED',
        flush=True
    )

    by_mask = defaultdict(list)

    for source in scenarios:
        by_mask[source['mask_id']].append(source)

    if (
        len(by_mask) != 33
        or any(
            len(rows) != 32
            for rows in by_mask.values()
        )
    ):
        raise RuntimeError(
            '33 masks x 32 scenario cells not reproduced'
        )

    output = []
    all_changes = []

    for mask_id in sorted(by_mask):
        group = by_mask[mask_id]

        refit_changes = [
            float(row['refit_vs_frozen_pp'])
            for row in group
        ]

        intact_changes = [
            float(row['refit_vs_intact_change_pp'])
            for row in group
        ]

        all_changes.extend(refit_changes)

        positive = sum(
            x > 0.000001 for x in refit_changes
        )

        zero = sum(
            abs(x) <= 0.000001
            for x in refit_changes
        )

        negative = sum(
            x < -0.000001 for x in refit_changes
        )

        if positive + zero + negative != 32:
            raise RuntimeError(
                'Refit sign classification incomplete'
            )

        inaccessible = {
            int(row['newly_unreachable_pairs'])
            for row in group
        }

        if len(inaccessible) != 1:
            raise RuntimeError(
                'Route reachability differs across '
                'site masks for the same road closure'
            )

        output.append({
            'mask_id': mask_id,
            'road_variant': group[0]['road_variant'],
            'road_replicate': group[0]['road_replicate'],
            'removed_directed_arcs': 164,
            'holdout_pairs_per_scenario': 3096,
            'distinct_scenarios': 32,
            'newly_unreachable_holdout_pairs':
                next(iter(inaccessible)),
            'refit_minus_frozen_positive_scenarios':
                positive,
            'refit_minus_frozen_zero_scenarios':
                zero,
            'refit_minus_frozen_negative_scenarios':
                negative,
            'refit_minus_frozen_mean_pp':
                f'{statistics.mean(refit_changes):.6f}',
            'refit_minus_frozen_median_pp':
                f'{statistics.median(refit_changes):.6f}',
            'refit_minus_frozen_min_pp':
                f'{min(refit_changes):.6f}',
            'refit_minus_frozen_max_pp':
                f'{max(refit_changes):.6f}',
            'refit_minus_intact_mean_pp':
                f'{statistics.mean(intact_changes):.6f}',
            'mask_replicates_not_independent_holdout_events':
                'YES',
            'seattle_road_loss_metric_directly_comparable':
                'NO',
        })

        print(
            'LONDON_MASK:',
            mask_id,
            'UNREACHABLE_HOLDOUT:',
            next(iter(inaccessible)),
            'REFIT_POS_ZERO_NEG:',
            positive, zero, negative,
            'MEAN_REFIT_PP:',
            f'{statistics.mean(refit_changes):.6f}',
            flush=True
        )

    print(
        'LONDON_OVERALL_REFIT_POS_ZERO_NEG:',
        sum(x > 0.000001 for x in all_changes),
        sum(abs(x) <= 0.000001 for x in all_changes),
        sum(x < -0.000001 for x in all_changes),
        flush=True
    )

    print(
        'LONDON_OVERALL_REFIT_MEAN_PP:',
        f'{statistics.mean(all_changes):.6f}',
        flush=True
    )

    source_fragment = {
        'present': LONDON_TEX.is_file(),
        'relative_path': str(
            LONDON_TEX.relative_to(ROOT)
        ),
        'sha256': (
            sha(LONDON_TEX)
            if LONDON_TEX.is_file()
            else None
        ),
    }

    fragment_count = len(
        source_fragment['sha256'] or ''
    )

    if source_fragment['present'] and fragment_count != 64:
        raise RuntimeError(
            'London manuscript fragment SHA256 invalid'
        )

    summary_status = immutable(
        SUMMARY,
        csv_bytes(output)
    )

    report = {
        'stage': '0.18V',
        'status':
            'LONDON_1056_SCENARIO_106656_STATION_RECONCILIATION_AUDITED',
        'source_stage16d_sha256': sha(D),
        'source_stage16cb_sha256': sha(CB),
        'source_stage16cc_sha256': sha(CC),
        'source_stage18u_sha256': sha(U),
        'source_stage18s_seattle_sha256': sha(S),
        'scenario_count': len(scenarios),
        'station_outcome_rows': len(stations),
        'mask_count': len(by_mask),
        'holdout_pairs_per_scenario': 3096,
        'directed_arcs_removed_per_road_mask': 164,
        'refit_positive_zero_negative_scenarios': {
            'positive': sum(
                x > .000001 for x in all_changes
            ),
            'zero': sum(
                abs(x) <= .000001 for x in all_changes
            ),
            'negative': sum(
                x < -.000001 for x in all_changes
            )
        },
        'refit_minus_frozen_mean_pp':
            statistics.mean(all_changes),
        'london_fragment': source_fragment,
        'mask_summary_csv':
            str(SUMMARY.relative_to(ROOT)),
        'mask_summary_sha256': sha(SUMMARY),
        'scientific_constraints': {
            'london_holdout_pairs_not_independent_between_masks':
                True,
            'london_training_incident_routes_rerouted':
                d.get('train_incident_routes_recomputed'),
            'london_charger_assignment_refit_uses_training_only':
                d.get('training_only_charger_access_refit'),
            'london_164_directed_arcs_not_same_as_seattle_physical_segment_masks':
                True,
            'london_and_seattle_pilot_counts_not_directly_pooled':
                True,
            'actual_road_closures_observed':
                False,
            'real_emergency_ev_charging_observed':
                False,
            'raw_data_modified':
                False,
            'previous_results_modified':
                False,
            'existing_prism_manuscript_modified':
                False,
        }
    }

    audit_status = immutable(
        AUDIT,
        (
            json.dumps(
                report,
                ensure_ascii=False,
                sort_keys=True,
                indent=2
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '\n========== FINAL 0.18V ==========',
        flush=True
    )

    print('STATUS:', report['status'])
    print('LONDON_SCENARIOS_REPLAYED:', len(scenarios))
    print('STATION_OUTCOMES_RECONCILED:', len(stations))
    print('ROAD_MASKS:', len(by_mask))
    print('HOLDOUT_PAIRS:', 3096)
    print('LONDON_FRAGMENT_PRESENT:',
          source_fragment['present'])
    print('MASK_SUMMARY_STATUS:', summary_status)
    print('AUDIT_STATUS:', audit_status)
    print('MASK_SUMMARY_SHA256:', sha(SUMMARY))
    print('AUDIT_SHA256:', sha(AUDIT))
    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('GITHUB_UPLOAD_PERFORMED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
