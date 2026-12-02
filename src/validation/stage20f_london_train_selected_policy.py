#!/usr/bin/env python3
"""FromNCharge 0.20F: train-only policy selection, held-out evaluation.

Derive Jan-Sep 2025 train counts by subtracting Oct-Dec holdout from
all-2025, for exactly matched scenario/mask configurations. Select
one protected-versus-reoptimized 2-port policy per structural mask
(primary), and mask + vehicle profile (exploratory), using train only.

This is scenario-conditioned retrospective analysis, NOT an observed
fleet-effect estimate or a deployable controller.
"""
import csv
import hashlib
import io
import json
import os
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge').resolve()
T = ROOT / 'results/tables'
E = T / 'stage20e_london_protected_second_port_audit.json'
OUT = T / 'stage20f_london_train_selected_policy_holdout_audit.json'
DETAIL = T / 'stage20f_london_holdout_policy_comparison.csv'
MASKS = T / 'stage20f_london_mask_train_policy_selection.csv'
LOCK_E = '9bc7b7d903e521d4788bce081148c78079dcd9899273b54cb066f999de4e072d'
COHORTS = ('all_2025', 'holdout_oct_dec')


def demand(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def digest(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(1048576), b''):
            h.update(block)
    return h.hexdigest()


def verify(path, expected):
    p = (ROOT / path).resolve()
    demand(p.is_relative_to(ROOT) and p.is_file() and not p.is_symlink(),
           'MISSING_OR_UNSAFE_SOURCE: ' + str(path))
    demand(digest(p) == expected, 'SOURCE_SHA_MISMATCH: ' + str(path))
    return p


def read_csv(p, required, expected_count):
    with p.open('r', newline='', encoding='utf-8-sig') as f:
        reader = csv.DictReader(f)
        header = reader.fieldnames or []
        demand(len(header) == len(set(header)) and set(required) <= set(header),
               'INVALID_SOURCE_CSV_HEADER: ' + str(p))
        rows = list(reader)
    demand(len(rows) == expected_count and
           all(None not in r and None not in r.values() for r in rows),
           'SOURCE_CSV_ROWS_CHANGED: ' + str(p))
    return rows


def mask(row):
    return (row['loss_unit'], round(float(row['loss_fraction']), 9),
            int(row['replicate']))


def variant(row):
    return (row['vehicle_profile_assumed'], row['initial_soc_assumed'],
            row['reserve_policy'], row['measured_charging_group'],
            row['power_cap_kw'], row['energy_quantile'])


def counts(row):
    out = {}
    cols = ('one_port_feasible_pairs',
            'reoptimized_two_port_feasible_pairs',
            'protected_two_port_feasible_pairs')
    for c in cols:
        raw = row[c]
        demand(raw.isdigit(), 'BAD_COUNT: ' + c)
        out[c] = int(raw)
    return out


def write_csv(rows, columns):
    data = io.StringIO(newline='')
    writer = csv.DictWriter(data, fieldnames=columns, lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return data.getvalue().encode('utf-8')


def save_once(p, data):
    if p.exists():
        demand(p.read_bytes() == data,
               'DIFFERENT_EXISTING_OUTPUT_REFUSED: ' + str(p))
        return 'IDENTICAL_REUSED'
    tmp = p.with_name(p.name + '.tmp')
    demand(not tmp.exists(), 'TEMP_FILE_ALREADY_EXISTS: ' + str(tmp))
    try:
        tmp.write_bytes(data)
        os.replace(tmp, p)
    finally:
        if tmp.exists():
            tmp.unlink()
    return 'CREATED'


def main():
    print('========== FROMNCHARGE STAGE 0.20F ==========', flush=True)
    verify(E, LOCK_E)
    audit = json.loads(E.read_text(encoding='utf-8'))
    demand(audit['status'] ==
           'LONDON_PROTECTED_SECOND_PORT_POLICY_AND_14C_EXACT_REPLAY_AUDITED'
           and audit['old14c_rows_exactly_reproduced'] == 48384
           and audit['old14c_replay_mismatches'] == 0
           and audit['original_reoptimized_two_port_adverse_pairs'] == 184
           and audit['protected_two_port_adverse_pairs'] == 0,
           '20E_SCIENTIFIC_GATE_FAILED')

    src = verify(audit['output_csv'], audit['output_sha256'])
    orig = verify('results/tables/stage14c_energy_capacity_coupling.csv',
                  audit['source14c_results_sha256'])

    required = ('cohort', 'loss_unit', 'loss_fraction', 'replicate',
                'vehicle_profile_assumed', 'initial_soc_assumed',
                'reserve_policy', 'measured_charging_group',
                'power_cap_kw', 'energy_quantile',
                'one_port_feasible_pairs',
                'reoptimized_two_port_feasible_pairs',
                'protected_two_port_feasible_pairs')

    rows = read_csv(src, required, 24192)
    old = read_csv(orig, required[:10] + (
        'ports_per_proxy_assumed',
        'service_constrained_feasible_pairs',
        'real_station_incident_pairs',
        'no_precharge_feasible_pairs'
    ), 48384)

    original = {}
    denom = {}

    for r in old:
        key = (
            r['cohort'],
            mask(r),
            variant(r),
            int(r['ports_per_proxy_assumed'])
        )
        demand(key not in original, 'DUPLICATE_14C_SOURCE_KEY')
        demand(key[3] in (1, 2), 'INVALID_SOURCE_PORT')

        original[key] = int(r['service_constrained_feasible_pairs'])
        den = int(r['real_station_incident_pairs'])
        dkey = (r['cohort'], mask(r), variant(r))

        if dkey in denom:
            demand(denom[dkey] == den, 'PORT_DENOMINATOR_MISMATCH')
        denom[dkey] = den

        demand(
            int(r['no_precharge_feasible_pairs'])
            <= original[key] <= den,
            '14C_COMPLETION_BOUND_CHANGED'
        )

    demand(
        len(original) == 48384 and len(denom) == 24192,
        'ORIGINAL_14C_REFERENCE_GRID_CHANGED'
    )

    grouped = defaultdict(dict)
    structures = defaultdict(set)

    for r in rows:
        cohort = r['cohort']
        demand(cohort in COHORTS, 'UNEXPECTED_COHORT')

        m, v = mask(r), variant(r)
        key = (m, v)

        demand(cohort not in grouped[key], 'DUPLICATE_20E_COHORT_KEY')

        c = counts(r)
        dkey = (cohort, m, v)

        for port, field in (
            (1, 'one_port_feasible_pairs'),
            (2, 'reoptimized_two_port_feasible_pairs')
        ):
            demand(
                c[field] == original[(cohort, m, v, port)],
                '20E_SOURCE_OUTCOME_MISMATCH'
            )

        d = denom[dkey]

        demand(
            all(0 <= x <= d for x in c.values())
            and c['protected_two_port_feasible_pairs']
            >= c['one_port_feasible_pairs'],
            '20E_PROTECTED_RESULT_BOUND_CHANGED'
        )

        grouped[key][cohort] = (c, d)
        structures[m].add(v)

    demand(
        len(grouped) == 12096
        and len(structures) == 84
        and all(len(v) == 144 for v in structures.values())
        and all(set(v) == set(COHORTS) for v in grouped.values()),
        'MATCHED_COHORT_GRID_NOT_84x144'
    )

    joint = {}
    mask_training = defaultdict(Counter)
    profile_training = defaultdict(Counter)
    check_old = Counter()

    for key, records in grouped.items():
        m, v = key
        allc, all_d = records['all_2025']
        holdc, hold_d = records['holdout_oct_dec']

        demand(
            all_d == 16480 and hold_d == 3096,
            '2025_VS_HOLDOUT_DENOMINATORS_CHANGED'
        )

        train_d = all_d - hold_d
        train = {}

        for field in allc:
            train[field] = allc[field] - holdc[field]

            demand(
                0 <= train[field] <= train_d
                and holdc[field] <= hold_d,
                'TRAIN_SUBTRACTION_NOT_ADDITIVE'
            )

        demand(
            train['protected_two_port_feasible_pairs']
            >= train['one_port_feasible_pairs'],
            'TRAIN_PROTECTED_MONOTONICITY_BROKEN'
        )

        joint[key] = (train, holdc)

        pdiff = (
            train['protected_two_port_feasible_pairs']
            - train['reoptimized_two_port_feasible_pairs']
        )

        mask_training[m]['train_protected_minus_reoptimized_sum'] += pdiff
        profile_training[
            (m, v[0])
        ]['train_protected_minus_reoptimized_sum'] += pdiff

        mask_training[m]['train_configs'] += 1
        profile_training[(m, v[0])]['train_configs'] += 1

        check_old['paired'] += 2

        for c in (allc, holdc):
            check_old['original_adverse'] += int(
                c['reoptimized_two_port_feasible_pairs']
                < c['one_port_feasible_pairs']
            )

            check_old['protected_beats_reoptimized'] += int(
                c['protected_two_port_feasible_pairs']
                > c['reoptimized_two_port_feasible_pairs']
            )

            check_old['protected_worse_reoptimized'] += int(
                c['protected_two_port_feasible_pairs']
                < c['reoptimized_two_port_feasible_pairs']
            )

    demand(
        check_old == {
            'paired': 24192,
            'original_adverse': 184,
            'protected_beats_reoptimized': 493,
            'protected_worse_reoptimized': 4879
        },
        '20E_REPRODUCTION_COUNTS_CHANGED'
    )

    demand(
        all(x['train_configs'] == 144 for x in mask_training.values())
        and all(x['train_configs'] == 48 for x in profile_training.values())
        and len(profile_training) == 252,
        'TRAIN_CONDITION_COUNT_CHANGED'
    )

    choose_mask = {
        m: (
            'protected_two'
            if c['train_protected_minus_reoptimized_sum'] > 0
            else 'reoptimized_two'
        )
        for m, c in mask_training.items()
    }

    choose_profile = {
        m: (
            'protected_two'
            if c['train_protected_minus_reoptimized_sum'] > 0
            else 'reoptimized_two'
        )
        for m, c in profile_training.items()
    }

    cfield = {
        'one_port': 'one_port_feasible_pairs',
        'reoptimized_two': 'reoptimized_two_port_feasible_pairs',
        'protected_two': 'protected_two_port_feasible_pairs'
    }

    results = Counter()
    by_profile = defaultdict(Counter)
    by_loss = defaultdict(Counter)
    mask_holdout = defaultdict(Counter)
    details = []
    adverse_masks = defaultdict(set)

    for (m, v), (train, hold) in sorted(joint.items()):
        selected = choose_mask[m]
        selected_prof = choose_profile[(m, v[0])]

        outcomes = {
            'one_port':
                hold[cfield['one_port']],
            'reoptimized_two':
                hold[cfield['reoptimized_two']],
            'protected_two':
                hold[cfield['protected_two']],
            'train_selected_mask':
                hold[cfield[selected]],
            'train_selected_mask_profile':
                hold[cfield[selected_prof]],
            'holdout_row_oracle_upper_bound': max(
                hold[cfield['protected_two']],
                hold[cfield['reoptimized_two']]
            )
        }

        baseline = outcomes['one_port']

        for p, value in outcomes.items():
            results['total_feasible_' + p] += value
            results['adverse_vs_one_' + p] += int(value < baseline)
            results['improve_vs_one_' + p] += int(value > baseline)

            results['better_than_reoptimized_' + p] += int(
                value > outcomes['reoptimized_two']
            )

            results['worse_than_reoptimized_' + p] += int(
                value < outcomes['reoptimized_two']
            )

            by_profile[v[0]]['sum_' + p] += value
            by_loss[(m[0], m[1])]['sum_' + p] += value

        mask_holdout[m]['total_reoptimized'] += outcomes['reoptimized_two']
        mask_holdout[m]['total_protected'] += outcomes['protected_two']
        mask_holdout[m]['total_selected'] += outcomes['train_selected_mask']
        mask_holdout[m]['configs'] += 1

        if outcomes['reoptimized_two'] < baseline:
            adverse_masks[m].add(v)

        record = {
            'loss_unit': m[0],
            'loss_fraction': f'{m[1]:.2f}',
            'replicate': m[2],
            'vehicle_profile_assumed': v[0],
            'initial_soc_assumed': v[1],
            'reserve_policy': v[2],
            'measured_charging_group': v[3],
            'power_cap_kw': v[4],
            'energy_quantile': v[5],
            'train_event_pairs': 13384,
            'holdout_event_pairs': 3096,
            'train_protected_minus_reoptimized': (
                train['protected_two_port_feasible_pairs']
                - train['reoptimized_two_port_feasible_pairs']
            ),
            'mask_train_score_protected_minus_reoptimized':
                mask_training[m][
                    'train_protected_minus_reoptimized_sum'
                ],
            'mask_profile_train_score_protected_minus_reoptimized':
                profile_training[(m, v[0])][
                    'train_protected_minus_reoptimized_sum'
                ],
            'mask_train_selected_policy': selected,
            'mask_profile_train_selected_policy': selected_prof,
            'holdout_one_port': outcomes['one_port'],
            'holdout_reoptimized_two_port': outcomes['reoptimized_two'],
            'holdout_protected_two_port': outcomes['protected_two'],
            'holdout_train_selected_mask':
                outcomes['train_selected_mask'],
            'holdout_train_selected_mask_profile':
                outcomes['train_selected_mask_profile'],
            'holdout_oracle_row_upper_bound_not_deployable':
                outcomes['holdout_row_oracle_upper_bound']
        }

        details.append(record)
        results['holdout_configuration_rows'] += 1

    demand(
        len(details) == 12096
        and results['adverse_vs_one_reoptimized_two'] == 70
        and results['adverse_vs_one_protected_two'] == 0
        and results['better_than_reoptimized_protected_two'] == 221,
        'HOLDOUT_BASELINE_GATE_FAILED'
    )

    demand(
        all(c['configs'] == 144 for c in mask_holdout.values()),
        'HOLDOUT_MASK_CONFIG_GRID_CHANGED'
    )

    mask_rows = []

    for m in sorted(structures):
        score = mask_training[m]['train_protected_minus_reoptimized_sum']
        result = mask_holdout[m]

        mask_rows.append({
            'loss_unit': m[0],
            'loss_fraction': f'{m[1]:.2f}',
            'replicate': m[2],
            'train_configurations': 144,
            'train_policy_score_protected_minus_reoptimized': score,
            'selected_policy_from_train_only': choose_mask[m],
            'holdout_score_protected_minus_reoptimized':
                result['total_protected'] - result['total_reoptimized'],
            'holdout_total_selected': result['total_selected'],
            'holdout_total_reoptimized': result['total_reoptimized'],
            'holdout_total_protected': result['total_protected'],
            'holdout_reoptimized_adverse_configuration_count':
                len(adverse_masks[m]),
            'policy_selection_uses_holdout': 'NO'
        })

    p_counts = Counter(choose_mask.values())
    prof_counts = Counter(choose_profile.values())

    print(
        'TRAIN_ONLY_SELECTED_MASK_POLICIES:',
        json.dumps(dict(p_counts), sort_keys=True),
        flush=True
    )

    print(
        'TRAIN_ONLY_SELECTED_MASK_PROFILE_POLICIES:',
        json.dumps(dict(prof_counts), sort_keys=True),
        flush=True
    )

    print(
        'HOLDOUT_POLICY_COMPARISON_REPEATED_SCORES:',
        json.dumps(dict(results), sort_keys=True),
        flush=True
    )

    print(
        'HOLDOUT_BY_VEHICLE_PROFILE:',
        json.dumps(
            {k: dict(v) for k, v in sorted(by_profile.items())},
            sort_keys=True
        ),
        flush=True
    )

    print(
        'HOLDOUT_BY_LOSS_LEVEL:',
        json.dumps(
            [
                {
                    'loss_unit': k[0],
                    'loss_fraction': k[1],
                    **dict(v)
                }
                for k, v in sorted(by_loss.items())
            ],
            sort_keys=True
        ),
        flush=True
    )

    detail_state = save_once(
        DETAIL,
        write_csv(details, list(details[0]))
    )

    mask_state = save_once(
        MASKS,
        write_csv(mask_rows, list(mask_rows[0]))
    )

    report = {
        'stage': '0.20F',
        'status':
            'LONDON_TRAIN_ONLY_MASK_POLICY_SELECTION_HOLDOUT_EVALUATED',
        'source20e_audit_sha256': digest(E),
        'source20e_results_sha256': digest(src),
        'source14c_results_sha256': digest(orig),
        'original20e_replayed_counts': dict(check_old),
        'training_split':
            '2025 Jan-Sep = all_2025 counts minus Oct-Dec holdout counts',
        'train_station_incident_pairs_per_config': 13384,
        'holdout_station_incident_pairs_per_config': 3096,
        'holdout_scenarios': len(details),
        'structural_masks': len(structures),
        'variations_per_mask': 144,
        'primary_policy_selection_unit':
            'structural mask (loss unit/fraction/replicate)',
        'primary_policy_score':
            'uniform sum of 144 training-model configuration completion counts',
        'tie_break': 'reoptimized_two',
        'secondary_mask_profile_selection_exploratory': True,
        'selected_mask_policies': dict(p_counts),
        'selected_mask_profile_policies': dict(prof_counts),
        'holdout_repeated_configuration_metrics': dict(results),
        'holdout_by_vehicle_profile': {
            k: dict(v)
            for k, v in sorted(by_profile.items())
        },
        'holdout_by_loss_level': [
            {
                'loss_unit': k[0],
                'loss_fraction': k[1],
                **dict(v)
            }
            for k, v in sorted(by_loss.items())
        ],
        'holdout_oracle_not_deployable': True,
        'scenario_conditioned_retrospective_policy_not_operational_controller':
            True,
        'source_site_candidates_conservatively_limited_in_20e': True,
        'repeated_configurations_not_independent_missions': True,
        'field_ev_outcomes_observed': False,
        'policy_selection_used_holdout_labels': False,
        'holdout_csv': str(DETAIL.relative_to(ROOT)),
        'holdout_csv_sha256': digest(DETAIL),
        'mask_csv': str(MASKS.relative_to(ROOT)),
        'mask_csv_sha256': digest(MASKS),
        'previous_results_modified': False,
        'manuscript_modified': False
    }

    audit_state = save_once(
        OUT,
        (
            json.dumps(
                report,
                ensure_ascii=False,
                sort_keys=True,
                indent=2
            ) + '\n'
        ).encode()
    )

    print('========== FINAL STAGE 0.20F ==========', flush=True)
    print('STATUS:', report['status'])
    print(
        'OLD_20E_REPLAY:',
        json.dumps(dict(check_old), sort_keys=True)
    )
    print(
        'HOLDOUT_ROWS:', len(details),
        'MASKS:', len(structures)
    )
    print(
        'SELECTED_MASK_POLICY_COUNTS:',
        dict(p_counts)
    )
    print(
        'HOLDOUT_ADVERSE_MASK_TRAIN_SELECTED:',
        results['adverse_vs_one_train_selected_mask']
    )
    print(
        'HOLDOUT_ADVERSE_REOPTIMIZED:',
        results['adverse_vs_one_reoptimized_two']
    )
    print(
        'HOLDOUT_ADVERSE_PROTECTED:',
        results['adverse_vs_one_protected_two']
    )
    print(
        'HOLDOUT_TOTAL_COMPLETIONS_MASK_SELECTED:',
        results['total_feasible_train_selected_mask']
    )
    print(
        'HOLDOUT_TOTAL_COMPLETIONS_REOPTIMIZED:',
        results['total_feasible_reoptimized_two']
    )
    print(
        'HOLDOUT_TOTAL_COMPLETIONS_PROTECTED:',
        results['total_feasible_protected_two']
    )
    print(
        'HOLDOUT_CSV:', detail_state,
        'SHA256:', digest(DETAIL)
    )
    print(
        'MASK_CSV:', mask_state,
        'SHA256:', digest(MASKS)
    )
    print(
        'AUDIT:', audit_state,
        'SHA256:', digest(OUT)
    )
    print('ACTUAL_FIELD_EFFECT_ESTIMATED: NO')
    print('SOURCE_DATA_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========', flush=True)


if __name__ == '__main__':
    main()
