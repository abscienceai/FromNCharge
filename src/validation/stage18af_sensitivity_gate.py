#!/usr/bin/env python3
"""FromNCharge Stage 0.18AF.

Existing-factor coverage and matched sensitivity contrasts.
Read-only scientific verification. No pooled city success rates.
"""

import csv
import hashlib
import io
import json
import math
import os
import statistics
from collections import defaultdict
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
TABLES = ROOT / 'results/tables'

AAB = TABLES / 'stage18ab_four_city_comparability_audit.json'
AAC = TABLES / 'stage18ac_four_city_mechanism_readiness_audit.json'
L13 = TABLES / 'stage13a_london_mission_energy_envelope.json'

OUTPUT = TABLES / 'stage18af_matched_sensitivity_contrasts.csv'
REGISTRY = TABLES / 'stage18af_factor_identifiability.csv'
AUDIT = TABLES / 'stage18af_existing_sensitivity_evidence_audit.json'


def ensure(ok, message):
    if not ok:
        raise RuntimeError(message)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(
            lambda: stream.read(1 << 20),
            b''
        ):
            h.update(block)
    return h.hexdigest()


def checked_path(relative, fingerprint):
    p = (ROOT / relative).resolve()

    ensure(
        p.is_relative_to(ROOT.resolve()) and p.is_file(),
        'Missing or unsafe source: ' + str(p)
    )

    ensure(
        sha(p) == fingerprint,
        'SHA256 conflict: ' + str(p)
    )

    return p


def read_csv(path, count=None, necessary=()):
    with path.open(
        newline='',
        encoding='utf-8-sig'
    ) as handle:
        reader = csv.DictReader(handle)
        cols = reader.fieldnames or []

        ensure(
            cols
            and len(cols) == len(set(cols))
            and set(necessary).issubset(cols),
            'CSV schema mismatch: '
            + str(path) + ' ' + repr(cols)
        )

        rows = list(reader)

    ensure(
        all(
            None not in r and None not in r.values()
            for r in rows
        ),
        'Malformed source CSV: ' + str(path)
    )

    if count is not None:
        ensure(
            len(rows) == int(count),
            'Row count conflict: ' + str(path)
        )

    return rows, cols


def rows_from_metadata(meta, fields):
    path = checked_path(
        meta['path'],
        meta['sha256']
    )

    return read_csv(
        path,
        meta['rows'],
        fields
    )[0]


def number(value):
    n = float(value)

    ensure(
        math.isfinite(n),
        'Nonfinite number: ' + repr(value)
    )

    return n


def integer(value):
    n = number(value)

    ensure(
        n.is_integer(),
        'Noninteger number: ' + repr(value)
    )

    return int(n)


def row_of(
    city, factor, outcome, cohort,
    values, levels, source, notes
):
    if values:
        a = [float(x) for x in values]

        ensure(
            all(math.isfinite(x) for x in a),
            'Invalid sensitivity contrasts'
        )

        return {
            'city': city,
            'factor': factor,
            'outcome': outcome,
            'cohort': cohort,
            'number_of_matched_comparisons': len(a),
            'factor_levels': ';'.join(map(str, levels)),
            'mean_effect': f'{statistics.mean(a):.6f}',
            'median_effect': f'{statistics.median(a):.6f}',
            'min_effect': f'{min(a):.6f}',
            'max_effect': f'{max(a):.6f}',
            'positive': sum(x > 1e-8 for x in a),
            'zero': sum(abs(x) <= 1e-8 for x in a),
            'negative': sum(x < -1e-8 for x in a),
            'source': source,
            'notes': notes
        }

    return {
        'city': city,
        'factor': factor,
        'outcome': outcome,
        'cohort': cohort,
        'number_of_matched_comparisons': 0,
        'factor_levels': ';'.join(map(str, levels)),
        'mean_effect': '',
        'median_effect': '',
        'min_effect': '',
        'max_effect': '',
        'positive': 0,
        'zero': 0,
        'negative': 0,
        'source': source,
        'notes': notes + '; no matched one-factor contrast'
    }


def make_csv(records):
    ensure(bool(records), 'Empty output')

    stream = io.StringIO(newline='')

    writer = csv.DictWriter(
        stream,
        fieldnames=list(records[0]),
        lineterminator='\n'
    )

    writer.writeheader()
    writer.writerows(records)

    return stream.getvalue().encode('utf-8')


def save_once(path, payload):
    if path.exists():
        ensure(
            path.read_bytes() == payload,
            'Refusing to overwrite different output: '
            + str(path)
        )
        return 'IDENTICAL_REUSED'

    temp = path.with_name(path.name + '.tmp')
    temp.write_bytes(payload)
    os.replace(temp, path)

    return 'CREATED'


def seattle_check(data):
    fields = (
        'road_mask_id',
        'site_mask_id',
        'profile',
        'initial_soc_fraction',
        'scene_dwell_min',
        'temporal_split',
        'events',
        'direct_nocharge_reserve_safe',
        'one_15min_session_p10_completion',
        'one_15min_session_p50_completion',
        'one_15min_session_p90_completion',
        'direct_or_one_15min_p50_completion'
    )

    ensure(
        len(data) == 8568,
        'Seattle source row count changed'
    )

    cells = defaultdict(dict)

    for row in data:
        key = tuple(row[k] for k in fields[:5])
        split = row['temporal_split']

        ensure(
            split in {'all', 'train', 'holdout'}
            and split not in cells[key],
            'Seattle split duplicate'
        )

        cells[key][split] = row

    ensure(
        len(cells) == 2856,
        'Seattle factorial cell count changed'
    )

    count_fields = fields[6:]
    quantile_violations = 0

    for key, splits in cells.items():
        ensure(
            set(splits) == {'all', 'train', 'holdout'},
            'Seattle temporal split incomplete'
        )

        for name in count_fields:
            full = integer(splits['all'][name])
            combined = (
                integer(splits['train'][name])
                + integer(splits['holdout'][name])
            )

            ensure(
                full == combined,
                'Seattle split-additivity mismatch: '
                + name + ' ' + str(key)
            )

        row = splits['holdout']

        quantiles = [
            integer(row[k])
            for k in (
                'one_15min_session_p10_completion',
                'one_15min_session_p50_completion',
                'one_15min_session_p90_completion'
            )
        ]

        if not (
            quantiles[0] <= quantiles[1] <= quantiles[2]
        ):
            quantile_violations += 1

        ensure(
            integer(row['events']) == 512,
            'Seattle holdout denominator changed'
        )

        for name in (
            'direct_nocharge_reserve_safe',
            'direct_or_one_15min_p50_completion'
        ):
            value = integer(row[name])

            ensure(
                0 <= value <= 512,
                'Seattle count out of bounds: ' + name
            )

    print(
        'SEATTLE_ALL_TRAIN_HOLDOUT_ADDITIVITY:',
        len(cells),
        'VERIFIED',
        flush=True
    )

    print(
        'SEATTLE_P10_P50_P90_ORDER_VIOLATIONS:',
        quantile_violations,
        flush=True
    )

    holdout = {
        key: splits['holdout']
        for key, splits in cells.items()
    }

    return holdout, quantile_violations


def matched_seattle(holdout, variable, profile):
    groups = defaultdict(dict)
    levels = set()

    index = (
        3 if variable == 'starting_soc'
        else 4
    )

    for key, row in holdout.items():
        if row['profile'] != profile:
            continue

        level = number(key[index])
        levels.add(level)

        group_key = tuple(
            value
            for i, value in enumerate(key)
            if i != index
        )

        ensure(
            level not in groups[group_key],
            'Repeated Seattle factor level'
        )

        groups[group_key][level] = row

    effects = []

    for group in groups.values():
        if len(group) < 2:
            continue

        low = min(group)
        high = max(group)

        a = integer(
            group[low][
                'direct_or_one_15min_p50_completion'
            ]
        )

        b = integer(
            group[high][
                'direct_or_one_15min_p50_completion'
            ]
        )

        effects.append(b - a)

    return sorted(levels), effects


def london_13a(data, cols):
    outcome = 'joint_feasible_fraction'

    known_controls = (
        'cohort',
        'profile',
        'battery_kwh_assumed',
        'traction_kwh_per_km_assumed',
        'scene_aux_kw_assumed',
        'arrival_reserve_soc_fraction_assumed',
        'starting_soc_fraction_assumed',
        'scene_duration_min_assumed',
        'completion_deadline_min_assumed',
        'pre_event_charger_kw_assumed',
        'pre_event_charge_min_assumed',
        'assumed_charge_efficiency'
    )

    controls = [
        name
        for name in known_controls
        if name in cols
    ]

    ensure(
        outcome in cols
        and 'profile' in controls,
        'London 13A sensitivity schema unsupported'
    )

    results = []

    factors = [
        name
        for name in controls
        if name not in {'cohort', 'profile'}
    ]

    for factor in factors:
        groups = defaultdict(
            lambda: defaultdict(list)
        )

        levels = set()

        for row in data:
            level = number(row[factor])
            levels.add(level)

            other_inputs = tuple(
                row[k]
                for k in controls
                if k != factor
            )

            feasible = number(row[outcome])

            ensure(
                -1e-8 <= feasible <= 1 + 1e-8,
                'London feasible fraction out of range'
            )

            groups[other_inputs][level].append(
                feasible
            )

        differences = []

        for group in groups.values():
            if len(group) < 2:
                continue

            lo = min(group)
            hi = max(group)

            low_value = statistics.mean(group[lo])
            high_value = statistics.mean(group[hi])

            differences.append(
                100 * (high_value - low_value)
            )

        results.append(
            row_of(
                'London',
                'high-minus-low ' + factor,
                'joint-feasibility percentage-point difference',
                '13A model grid, other documented inputs fixed',
                differences,
                sorted(levels),
                '13A SHA256-verified sensitivity CSV',
                'Descriptive matched contrast; not observed EV missions'
            )
        )

        print(
            'LONDON_13A_FACTOR:',
            factor,
            'LEVELS:',
            len(levels),
            'MATCHED:',
            len(differences),
            flush=True
        )

    return results


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18AF ==========',
        flush=True
    )

    ab = json.loads(
        AAB.read_text(encoding='utf-8')
    )

    ac = json.loads(
        AAC.read_text(encoding='utf-8')
    )

    ensure(
        ab['status']
        == 'FOUR_CITY_SOURCE_VERIFIED_NONPOOLABLE_OUTCOME_MATRIX_AUDITED',
        'Stage18AB invalid'
    )

    ensure(
        ac['status']
        == 'FOUR_CITY_MECHANISM_SCHEMA_AND_LONDON_BERLIN_STRATA_AUDITED'
        and ac['source_18ab_audit_sha256'] == sha(AAB),
        'Stage18AC lineage invalid'
    )

    files = ab['verified_csvs']

    sf = rows_from_metadata(
        files['sf_joint_cases'],
        (
            'road_mask_id',
            'site_mask_id',
            'reserve_safe',
            'road_loss_fraction'
        )
    )

    seattle = rows_from_metadata(
        files['seattle_energy_splits'],
        (
            'road_mask_id',
            'site_mask_id',
            'profile',
            'initial_soc_fraction',
            'scene_dwell_min',
            'temporal_split',
            'events',
            'direct_nocharge_reserve_safe',
            'direct_or_one_15min_p50_completion'
        )
    )

    focal = rows_from_metadata(
        files['seattle_focal'],
        ('assumed_ac_to_battery_efficiency',)
    )

    berlin = rows_from_metadata(
        files['berlin_interactions'],
        (
            'road_loss_bp',
            'excess_vs_additive_nodes'
        )
    )

    london = rows_from_metadata(
        files['london_scenarios'],
        (
            'refit_vs_frozen_pp',
            'site_loss_fraction',
            'vehicle_profile'
        )
    )

    london13_doc = json.loads(
        L13.read_text(encoding='utf-8')
    )

    london13_path = checked_path(
        london13_doc['sensitivity_csv'],
        london13_doc['sensitivity_csv_sha256']
    )

    london13, london13_cols = read_csv(
        london13_path,
        necessary=(
            'joint_feasible_fraction',
            'profile'
        )
    )

    print(
        'SOURCES_SHA256_VERIFIED:',
        'SF SEATTLE_FOCAL SEATTLE_GRID',
        'LONDON_16D LONDON_13A BERLIN',
        flush=True
    )

    print(
        'LONDON_13A_ROWS:',
        len(london13),
        'SHA256:',
        sha(london13_path),
        flush=True
    )

    holdout, quantile_violations = seattle_check(
        seattle
    )

    contrasts = []

    for profile in (
        'scenario_M',
        'scenario_H'
    ):
        for variable, factor_name in (
            ('starting_soc', 'initial_soc_fraction'),
            ('dwell', 'scene_dwell_min')
        ):
            levels, effects = matched_seattle(
                holdout,
                variable,
                profile
            )

            contrasts.append(
                row_of(
                    'Seattle',
                    factor_name,
                    'high-minus-low modeled completion count',
                    profile
                    + '; holdout n=512, other parameters fixed',
                    effects,
                    levels,
                    'stage18r verified by stage18AB',
                    'Repeated masks not independent; not observed missions'
                )
            )

            print(
                'SEATTLE_MATCHED:',
                profile,
                variable,
                'LEVELS:',
                levels,
                'PAIRS:',
                len(effects),
                'MEDIAN_DELTA:',
                (
                    statistics.median(effects)
                    if effects else None
                ),
                flush=True
            )

    contrasts.extend(
        london_13a(
            london13,
            london13_cols
        )
    )

    # San Francisco: hold site mask fixed,
    # compare each road mask with intact road.
    sf_road = defaultdict(dict)

    for row in sf:
        site_id = row['site_mask_id']
        road_id = row['road_mask_id']

        ensure(
            site_id not in sf_road[road_id],
            'Duplicate SF mask cell'
        )

        sf_road[road_id][site_id] = integer(
            row['reserve_safe']
        )

    control = sf_road['ROAD_0000BP_R00']
    effects = []

    for road_id, site_cells in sf_road.items():
        if road_id == 'ROAD_0000BP_R00':
            continue

        ensure(
            set(site_cells) == set(control),
            'Incomplete SF paired masks'
        )

        effects.extend(
            site_cells[k] - control[k]
            for k in sorted(control)
        )

    ensure(
        len(effects) == 102,
        'SF expected 102 road contrasts incomplete'
    )

    contrasts.append(
        row_of(
            'San Francisco',
            'road disruption versus intact road',
            'reserve-safe arrival count difference',
            '101 selected incidents; fixed site mask',
            effects,
            sorted({
                number(r['road_loss_fraction'])
                for r in sf
            }),
            'stage17t verified by stage18AB',
            'Counterfactual masks, not independent observations'
        )
    )

    # Berlin: retain separate severity groups.
    for severity in (10, 50):
        values = [
            integer(r['excess_vs_additive_nodes'])
            for r in berlin
            if integer(r['road_loss_bp']) == severity
        ]

        ensure(
            len(values) == 9,
            'Berlin severity grid changed'
        )

        contrasts.append(
            row_of(
                'Berlin',
                f'road endpoint-pair loss {severity} bp',
                'nonadditive extra inaccessible nodes',
                '9 paired masks; network nodes, not missions',
                values,
                [severity],
                'stage18z verified by stage18AB',
                'Descriptive severity stratum; masks not independent'
            )
        )

        print(
            'BERLIN_SEVERITY:',
            severity,
            'MEDIAN_EXTRA:',
            statistics.median(values),
            'MEAN_EXTRA:',
            f'{statistics.mean(values):.6f}',
            flush=True
        )

    efficiency = sorted({
        number(
            r['assumed_ac_to_battery_efficiency']
        )
        for r in focal
    })

    seattle_soc = sorted({
        number(r['initial_soc_fraction'])
        for r in seattle
    })

    seattle_dwell = sorted({
        number(r['scene_dwell_min'])
        for r in seattle
    })

    london_soc = sorted({
        number(r['starting_soc_fraction_assumed'])
        for r in london13
    }) if (
        'starting_soc_fraction_assumed'
        in london13_cols
    ) else []

    london_efficiency = sorted({
        number(r['assumed_charge_efficiency'])
        for r in london13
    }) if (
        'assumed_charge_efficiency'
        in london13_cols
    ) else []

    registry = [
        {
            'city': 'San Francisco',
            'parameter': 'road closure fraction',
            'values': ';'.join(
                map(
                    str,
                    sorted({
                        number(r['road_loss_fraction'])
                        for r in sf
                    })
                )
            ),
            'matched_one_factor': 'YES',
            'comment':
                'Road mask compared within identical DC site mask'
        },
        {
            'city': 'San Francisco',
            'parameter': 'battery SOC and efficiency',
            'values': 'NOT_IN_STAGE17T_CSV',
            'matched_one_factor': 'NO',
            'comment':
                'Joint-mask table alone cannot identify SOC effects'
        },
        {
            'city': 'Seattle',
            'parameter': 'starting SOC',
            'values': ';'.join(map(str, seattle_soc)),
            'matched_one_factor':
                'YES' if len(seattle_soc) > 1 else 'NO',
            'comment':
                'Holdout with other recorded inputs fixed'
        },
        {
            'city': 'Seattle',
            'parameter': 'scene dwell',
            'values': ';'.join(map(str, seattle_dwell)),
            'matched_one_factor':
                'YES' if len(seattle_dwell) > 1 else 'NO',
            'comment':
                'Holdout with other recorded inputs fixed'
        },
        {
            'city': 'Seattle',
            'parameter': 'AC-to-battery efficiency',
            'values': ';'.join(map(str, efficiency)),
            'matched_one_factor':
                'NO' if len(efficiency) == 1 else 'UNKNOWN',
            'comment':
                'Stage18S recorded efficiency levels'
        },
        {
            'city': 'London',
            'parameter': 'starting SOC (13A)',
            'values': ';'.join(map(str, london_soc)),
            'matched_one_factor': 'CHECK_CONTRAST_CSV',
            'comment':
                'Modeled energy feasibility; not field outcomes'
        },
        {
            'city': 'London',
            'parameter': 'charging efficiency (13A)',
            'values': ';'.join(
                map(str, london_efficiency)
            ),
            'matched_one_factor': 'CHECK_CONTRAST_CSV',
            'comment':
                'Verified 13A modeled parameter levels'
        },
        {
            'city': 'Berlin',
            'parameter': 'vehicle energy and SOC',
            'values': 'NO_INCIDENT_LEVEL_SIMULATION',
            'matched_one_factor': 'NO',
            'comment':
                'Network-node reachability only'
        }
    ]

    output_status = save_once(
        OUTPUT,
        make_csv(contrasts)
    )

    registry_status = save_once(
        REGISTRY,
        make_csv(registry)
    )

    audit = {
        'stage': '0.18AF',
        'status':
            'FOUR_CITY_EXISTING_ENERGY_SOC_AND_TOPOLOGY_SENSITIVITY_COVERAGE_AUDITED',
        'stage18ab_sha256': sha(AAB),
        'stage18ac_sha256': sha(AAC),
        'stage13a_audit_sha256': sha(L13),
        'stage13a_sensitivity_sha256':
            sha(london13_path),
        'input_csv_sha256': {
            k: files[k]['sha256']
            for k in (
                'sf_joint_cases',
                'seattle_energy_splits',
                'seattle_focal',
                'london_scenarios',
                'berlin_interactions'
            )
        },
        'seattle_complete_temporal_split_cells':
            len(holdout),
        'seattle_quantile_order_violations':
            quantile_violations,
        'seattle_efficiency_levels': efficiency,
        'seattle_soc_levels': seattle_soc,
        'seattle_dwell_levels': seattle_dwell,
        'london_13a_rows': len(london13),
        'contrast_rows': len(contrasts),
        'contrasts_file': str(
            OUTPUT.relative_to(ROOT)
        ),
        'contrasts_sha256': sha(OUTPUT),
        'registry_file': str(
            REGISTRY.relative_to(ROOT)
        ),
        'registry_sha256': sha(REGISTRY),
        'limitations': {
            'pooled_city_outcomes': False,
            'mask_draws_independent_samples': False,
            'confidence_intervals_computed': False,
            'live_charger_operation_verified': False,
            'observed_emergency_EV_missions': False,
            'new_mission_simulations': False,
            'raw_data_modified': False,
            'prior_results_modified': False,
            'prism_manuscript_modified': False
        }
    }

    audit_status = save_once(
        AUDIT,
        (
            json.dumps(
                audit,
                sort_keys=True,
                ensure_ascii=False,
                indent=2
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '\n========== FINAL STAGE 0.18AF ==========',
        flush=True
    )

    print('STATUS:', audit['status'])

    print(
        'SEATTLE_VALIDATED_SPLIT_CELLS:',
        len(holdout)
    )

    print(
        'SENSITIVITY_CONTRAST_ROWS:',
        len(contrasts)
    )

    print(
        'EFFICIENCY_LEVELS_SEATTLE:',
        efficiency
    )

    print(
        'OUTPUT_STATUS:',
        output_status,
        'SHA256:',
        sha(OUTPUT)
    )

    print(
        'REGISTRY_STATUS:',
        registry_status,
        'SHA256:',
        sha(REGISTRY)
    )

    print(
        'AUDIT_STATUS:',
        audit_status,
        'SHA256:',
        sha(AUDIT)
    )

    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')

    print('========== REPORT END =========', flush=True)


if __name__ == '__main__':
    main()
