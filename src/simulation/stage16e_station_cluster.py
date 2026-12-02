#!/usr/bin/env python3
"""FromNCharge 0.16C-E:
Paired station-cluster robustness of equal-budget closures.

Road and site masks remain fixed. Station clusters are
resampled, preserving paired comparisons and cohort weights.
Intervals are conditional sensitivity intervals, not
confidence intervals for real-world outages.
"""
import csv
import hashlib
import json
from collections import defaultdict
from io import StringIO
from pathlib import Path

import numpy as np

ROOT = Path('/home/msoylu/alper/FromNCharge')
TAB = ROOT / 'results/tables'
AUDIT_IN = TAB / 'stage16d_london_equal164_charge_mission_audit.json'
OUT = TAB / 'stage16e_london_station_cluster_contrasts.csv'
REPORT = TAB / 'stage16e_london_station_cluster_audit.json'

BOOTSTRAPS = 2000
SEED = 20261109

CONTRASTS = (
    'refit_minus_frozen',
    'frozen_minus_old',
    'refit_minus_old'
)


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(1048576), b''):
            h.update(block)
    return h.hexdigest()


def table(p):
    with p.open('r', newline='', encoding='utf-8-sig') as f:
        yield from csv.DictReader(f)


def key(row):
    return (
        row['mask_id'],
        float(row['site_loss_fraction']),
        int(row['site_replicate']),
        int(row['ports_per_site']),
        row['vehicle_profile']
    )


def save_verified(path, data):
    if path.exists():
        if path.read_bytes() == data:
            print(
                '[LIVE] EXISTING IDENTICAL OUTPUT:',
                path.name,
                flush=True
            )
            return
        raise RuntimeError(
            'Refusing to overwrite a different result: '
            + str(path)
        )

    temporary = path.with_name(path.name + '.tmp')
    temporary.write_bytes(data)
    temporary.replace(path)


def main():
    print(
        '========== FROMNCHARGE 0.16C-E ==========',
        flush=True
    )

    audit = json.loads(
        AUDIT_IN.read_text(encoding='utf-8')
    )

    if audit.get('status') != (
        'EQUAL164_CHARGING_MISSION_SENSITIVITY_COMPLETED'
    ):
        raise ValueError(
            'Stage 0.16C-D has not been completed'
        )

    if (
        audit['mask_count'],
        audit['scenario_rows'],
        audit['station_outcome_rows']
    ) != (33, 1056, 106656):
        raise ValueError(
            'Stage 0.16C-D dimensions mismatch'
        )

    if (
        audit.get('raw_data_modified')
        or audit.get('manuscript_modified')
    ):
        raise ValueError('Upstream mutation audit mismatch')

    scenario_file = ROOT / audit['scenario_file']
    station_file = ROOT / audit['station_file']

    if (
        sha(scenario_file) != audit['scenario_sha256']
        or sha(station_file) != audit['station_sha256']
    ):
        raise ValueError('Source SHA256 mismatch')

    print(
        '[LIVE] Stage16D SHA256 chain verified',
        flush=True
    )

    scenarios = {}
    family_masks = defaultdict(set)

    for row in table(scenario_file):
        k = key(row)

        if k in scenarios:
            raise ValueError('Duplicate scenario: ' + str(k))

        if (
            int(row['holdout_pairs']) != 3096
            or row['holdout_used_for_fit'] != '0'
            or row['observed_outage'] != '0'
        ):
            raise ValueError('Scientific design mismatch')

        old, frozen, refit = (
            int(row[column])
            for column in (
                'old_charging_feasible',
                'frozen_charging_feasible',
                'refitted_charging_feasible'
            )
        )

        if any(
            value < 0 or value > 3096
            for value in (old, frozen, refit)
        ):
            raise ValueError('Invalid mission counts')

        effect = 100 * (refit - frozen) / 3096

        if abs(
            float(row['refit_vs_frozen_pp']) - effect
        ) > 0.000002:
            raise ValueError('Scenario contrast mismatch')

        scenarios[k] = row
        family_masks[
            row['road_variant']
        ].add(row['mask_id'])

    if (
        len(scenarios) != 1056
        or len({k[0] for k in scenarios}) != 33
    ):
        raise ValueError('Scenario coverage incomplete')

    outcomes = defaultdict(dict)
    weights = {}

    for row in table(station_file):
        k = key(row)

        if k not in scenarios:
            raise ValueError(
                'Unmatched station scenario'
            )

        station = row['station_name']

        if station in outcomes[k]:
            raise ValueError(
                'Duplicate station in a scenario'
            )

        count = int(row['holdout_pairs'])

        if count < 0:
            raise ValueError('Negative station weight')

        if station in weights:
            if weights[station] != count:
                raise ValueError(
                    'Station holdout cohort changed'
                )

        weights[station] = count

        values = tuple(
            int(row[column])
            for column in (
                'old_feasible',
                'frozen_feasible',
                'refitted_feasible'
            )
        )

        if any(
            value < 0 or value > count
            for value in values
        ):
            raise ValueError(
                'Invalid station-level feasibility'
            )

        outcomes[k][station] = values

    names = sorted(weights)

    if (
        len(names) != 101
        or sum(weights.values()) != 3096
        or len(outcomes) != 1056
    ):
        raise ValueError(
            'Station cohort mismatch'
        )

    weight_vector = np.asarray(
        [weights[name] for name in names],
        dtype=np.float64
    )

    groups = defaultdict(list)
    mask_effects = defaultdict(list)
    total_rows = 0

    for k, scenario in scenarios.items():
        block = outcomes[k]

        if (
            len(block) != 101
            or set(block) != set(names)
        ):
            raise ValueError(
                'Incomplete station panel: ' + str(k)
            )

        array = np.asarray(
            [block[name] for name in names],
            dtype=np.float64
        )

        observed_totals = (
            array.sum(axis=0).astype(int).tolist()
        )

        expected_totals = [
            int(scenario[column])
            for column in (
                'old_charging_feasible',
                'frozen_charging_feasible',
                'refitted_charging_feasible'
            )
        ]

        if observed_totals != expected_totals:
            raise ValueError(
                'Station/scenario reconciliation failed: '
                + str(k)
            )

        delta = np.column_stack((
            array[:, 2] - array[:, 1],
            array[:, 1] - array[:, 0],
            array[:, 2] - array[:, 0]
        ))

        group = (
            scenario['road_variant'],
            float(scenario['site_loss_fraction']),
            int(scenario['ports_per_site']),
            scenario['vehicle_profile']
        )

        groups[('condition',) + group].append(delta)
        groups[
            ('family', scenario['road_variant'])
        ].append(delta)
        groups[('all',)].append(delta)

        mask_effects[
            ('condition',) + group
            + (scenario['mask_id'],)
        ].append(
            100.0 * float(delta[:, 0].sum()) / 3096.0
        )

        total_rows += len(block)

    if total_rows != 106656:
        raise ValueError(
            'Station row reconciliation incomplete'
        )

    print(
        '[LIVE] 1056 scenario/101-station sums: EXACT',
        flush=True
    )

    rng = np.random.default_rng(SEED)

    # Paired resampling: the same stations are selected
    # for all contrasts and all fixed scenarios.
    samples = rng.integers(
        0,
        len(names),
        size=(BOOTSTRAPS, len(names))
    )

    sampled_weights = (
        weight_vector[samples].sum(axis=1)
    )

    if np.any(sampled_weights <= 0):
        raise ValueError(
            'Invalid bootstrap denominator'
        )

    records = []

    for group_key, panels in sorted(
        groups.items(),
        key=lambda item: str(item[0])
    ):
        mean_station_delta = np.mean(
            np.stack(panels, axis=0),
            axis=0
        )

        effects = (
            100 * mean_station_delta.sum(axis=0)
            / weight_vector.sum()
        )

        draws = np.empty(
            (BOOTSTRAPS, 3),
            dtype=np.float64
        )

        for j in range(3):
            draws[:, j] = (
                100
                * mean_station_delta[
                    samples, j
                ].sum(axis=1)
                / sampled_weights
            )

        low = np.quantile(
            draws, 0.025, axis=0
        )
        high = np.quantile(
            draws, 0.975, axis=0
        )

        if group_key[0] == 'condition':
            level = 'ROAD_FAMILY_SITE_LOSS_PORTS_PROFILE'
            road, loss, ports, profile = group_key[1:]
            source_masks = family_masks[road]

            by_mask = [
                float(np.mean(values))
                for (
                    typ, r, l, p, pr, mask
                ), values in mask_effects.items()
                if (
                    typ == 'condition'
                    and (r, l, p, pr)
                    == (road, loss, ports, profile)
                )
            ]

            if len(by_mask) != len(source_masks):
                raise ValueError(
                    'Mask aggregation mismatch'
                )

        elif group_key[0] == 'family':
            level = 'ROAD_FAMILY_ALL_SITE_SETTINGS'
            road = group_key[1]
            loss = ports = profile = 'ALL'
            source_masks = family_masks[road]
            by_mask = []

        else:
            level = 'ALL_FIXED_SCENARIOS_DESCRIPTIVE'
            road = loss = ports = profile = 'ALL'
            source_masks = {
                m
                for masks in family_masks.values()
                for m in masks
            }
            by_mask = []

        result = {
            'level': level,
            'road_variant': road,
            'site_loss_fraction': loss,
            'ports_per_site': ports,
            'vehicle_profile': profile,
            'fixed_road_masks': len(source_masks),
            'fixed_scenario_cells': len(panels),
            'station_clusters': len(names),
            'holdout_pairs_per_scenario': 3096,
            'station_bootstrap_draws': BOOTSTRAPS,
            'bootstrap_seed': SEED
        }

        for j, contrast in enumerate(CONTRASTS):
            result[contrast + '_pp'] = round(
                float(effects[j]), 6
            )
            result[
                contrast + '_station_cluster_p025_pp'
            ] = round(float(low[j]), 6)
            result[
                contrast + '_station_cluster_p975_pp'
            ] = round(float(high[j]), 6)

        result[
            'refit_minus_frozen_mask_min_pp'
        ] = round(min(by_mask), 6) if by_mask else ''

        result[
            'refit_minus_frozen_mask_max_pp'
        ] = round(max(by_mask), 6) if by_mask else ''

        result['mask_range_is_confidence_interval'] = 'NO'
        result['road_masks_bootstrapped'] = 'NO'
        result['site_masks_bootstrapped'] = 'NO'
        result['real_outages_observed'] = 'NO'

        records.append(result)

    if len(records) != 86:
        raise ValueError(
            'Expected 80 conditions, 5 families, 1 overall'
        )

    buffer = StringIO()
    writer = csv.DictWriter(
        buffer,
        fieldnames=list(records[0])
    )
    writer.writeheader()
    writer.writerows(records)

    save_verified(
        OUT,
        buffer.getvalue().encode('utf-8')
    )

    overall = next(
        row for row in records
        if row['level']
        == 'ALL_FIXED_SCENARIOS_DESCRIPTIVE'
    )

    report = {
        'stage': '0.16C-E',
        'status': 'STATION_CLUSTER_PAIRED_SENSITIVITY_COMPLETED',
        'source_16d_audit_sha256': sha(AUDIT_IN),
        'source_16d_scenarios_sha256': sha(scenario_file),
        'source_16d_stations_sha256': sha(station_file),
        'road_masks': 33,
        'scenario_cells': 1056,
        'station_rows_reconciled': total_rows,
        'station_clusters': 101,
        'bootstrap_replications': BOOTSTRAPS,
        'bootstrap_seed': SEED,
        'condition_groups': 80,
        'family_groups': 5,
        'report_rows': len(records),
        'scenario_aggregation': (
            'fixed-design arithmetic mean '
            'of scenario-specific paired effects'
        ),
        'resampling_unit': 'fire_station',
        'bootstrap_design': (
            'paired station-cluster resampling '
            'with all masks fixed'
        ),
        'interval_interpretation': (
            'conditional cluster-resampling sensitivity, '
            'not a real-world population confidence interval'
        ),
        'output_csv': str(OUT.relative_to(ROOT)),
        'output_sha256': sha(OUT),
        'overall_refit_minus_frozen_pp': (
            overall['refit_minus_frozen_pp']
        ),
        'overall_refit_minus_frozen_cluster_p025_pp': (
            overall[
                'refit_minus_frozen_station_cluster_p025_pp'
            ]
        ),
        'overall_refit_minus_frozen_cluster_p975_pp': (
            overall[
                'refit_minus_frozen_station_cluster_p975_pp'
            ]
        ),
        'source_data_modified': False,
        'previous_results_modified': False,
        'manuscript_modified': False
    }

    save_verified(
        REPORT,
        (
            json.dumps(
                report,
                indent=2,
                ensure_ascii=False
            ) + '\n'
        ).encode('utf-8')
    )

    scenario_effects = [
        float(s['refit_vs_frozen_pp'])
        for s in scenarios.values()
    ]

    print(
        '\n========== ROAD FAMILY COMPARISON ==========',
        flush=True
    )

    for row in records:
        if row['level'] == 'ROAD_FAMILY_ALL_SITE_SETTINGS':
            print(
                'FAMILY:', row['road_variant'],
                '| MASKS:', row['fixed_road_masks'],
                '| SCENARIOS:', row['fixed_scenario_cells'],
                '| REFIT_MINUS_FROZEN_PP:',
                row['refit_minus_frozen_pp'],
                '| CLUSTER_P025:',
                row['refit_minus_frozen_station_cluster_p025_pp'],
                '| CLUSTER_P975:',
                row['refit_minus_frozen_station_cluster_p975_pp'],
                flush=True
            )

    print(
        'SCENARIO_SIGNS:',
        'POSITIVE=', sum(x > 0 for x in scenario_effects),
        'ZERO=', sum(x == 0 for x in scenario_effects),
        'NEGATIVE=', sum(x < 0 for x in scenario_effects),
        flush=True
    )

    print(
        '\n========== FINAL 0.16C-E ==========',
        flush=True
    )

    for field in (
        'status',
        'road_masks',
        'scenario_cells',
        'station_rows_reconciled',
        'station_clusters',
        'bootstrap_replications',
        'condition_groups',
        'family_groups',
        'overall_refit_minus_frozen_pp',
        'overall_refit_minus_frozen_cluster_p025_pp',
        'overall_refit_minus_frozen_cluster_p975_pp'
    ):
        print(
            field.upper() + ':',
            report[field],
            flush=True
        )

    print('CONTRASTS_CSV_SHA256:', sha(OUT))
    print('AUDIT_SHA256:', sha(REPORT))
    print('MASKS_TREATED_AS_INDEPENDENT: NO')
    print('RAW_DATA_MODIFIED: NO')
    print('PREVIOUS_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
