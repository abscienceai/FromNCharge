#!/usr/bin/env python3
"""FromNCharge 0.20I: audit the hybrid policy from Stage 20H.

No new simulation. All sums refer to repeated model
configurations, not independent emergency missions.
"""
import csv
import hashlib
import io
import json
import os
from collections import Counter, defaultdict
from pathlib import Path

R = Path('/home/msoylu/alper/FromNCharge').resolve()
T = R / 'results/tables'

H = T / 'stage20h_london_full_survivor_protected_audit.json'
G = T / 'stage20g_london_unit_corrected_protected_policy_audit.json'

OUT = T / 'stage20i_london_hybrid_policy_holdout_explanation_audit.json'
PROFILE_CSV = T / 'stage20i_london_mask_profile_policy_scores.csv'
SELECTED_CSV = T / 'stage20i_london_five_selected_mask_profiles.csv'

LOCK_H = (
    'fa0f4d661ea644f5719b0aaae91045a4cbfbf4f12d6173025ce1d328c358c9fc'
)
LOCK_G = (
    '1d4d364689328c8dd6fb5460efb875609c906351f30632aedcc5c5145b864b5f'
)

COHORTS = {'all_2025', 'holdout_oct_dec'}


def need(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for part in iter(lambda: f.read(1048576), b''):
            h.update(part)
    return h.hexdigest()


def check(path, expected):
    p = (R / path).resolve()
    need(
        p.is_relative_to(R)
        and p.is_file()
        and not p.is_symlink(),
        'MISSING_OR_UNSAFE_SOURCE: ' + str(path)
    )
    need(
        sha(p) == expected,
        'SOURCE_HASH_CHANGED: ' + str(path)
    )
    return p


def read_csv(p, required, count):
    with p.open(
        'r', encoding='utf-8-sig', newline=''
    ) as f:
        rd = csv.DictReader(f)
        cols = rd.fieldnames or []
        need(
            len(cols) == len(set(cols))
            and set(required) <= set(cols),
            'UNEXPECTED_SCHEMA: ' + str(p)
            + ' ' + repr(cols)
        )
        rows = list(rd)

    need(
        len(rows) == count
        and all(
            None not in r
            and None not in r.values()
            for r in rows
        ),
        'UNEXPECTED_ROW_COUNT_OR_MALFORMED_CSV: '
        + str(p)
    )
    return rows


def mask(r):
    return (
        r['loss_unit'],
        round(float(r['loss_fraction']), 9),
        int(r['replicate'])
    )


def variant(r):
    return (
        r['vehicle_profile_assumed'],
        r['initial_soc_assumed'],
        r['measured_charging_group'],
        r['power_cap_kw'],
        r['energy_quantile'],
        r['reserve_policy']
    )


def save_once(path, content):
    if path.exists():
        need(
            path.read_bytes() == content,
            'REFUSE_NONIDENTICAL_EXISTING_OUTPUT: '
            + str(path)
        )
        return 'IDENTICAL_REUSED'

    tmp = path.with_name(path.name + '.tmp')
    need(
        not tmp.exists(),
        'TEMP_ALREADY_EXISTS: ' + str(tmp)
    )
    try:
        tmp.write_bytes(content)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
    return 'CREATED'


def csv_content(rows):
    need(rows, 'EMPTY_RESULT')
    out = io.StringIO(newline='')
    w = csv.DictWriter(
        out,
        fieldnames=list(rows[0]),
        lineterminator='\n'
    )
    w.writeheader()
    w.writerows(rows)
    return out.getvalue().encode('utf-8')


def main():
    print(
        '========== FROMNCHARGE STAGE 0.20I ==========',
        flush=True
    )

    check(H, LOCK_H)
    check(G, LOCK_G)

    h, g = (
        json.loads(x.read_text(encoding='utf-8'))
        for x in (H, G)
    )

    need(
        h['status'] ==
        'LONDON_FULL_14B_SURVIVOR_SITE_PROTECTED_POLICY_AND_TRAIN_HOLDOUT_AUDITED'
        and h['source20g_sha256'] == sha(G)
        and h['restricted_policy_exact_replay_rows'] == 24192
        and h['full_survivor_masks_exactly_reconstructed'] == 84
        and h['full_survivor_new_assignments_over_masks'] == 29,
        'SOURCE_20H_SCIENTIFIC_GATE_CHANGED'
    )

    p = check(
        h['output_csv'],
        h['output_sha256']
    )
    m = check(
        h['mask_csv'],
        h['mask_sha256']
    )

    mask_source = read_csv(
        m,
        (
            'loss_unit',
            'loss_fraction',
            'replicate',
            'surviving_sites_reproduced',
            'restricted_candidate_sites',
            'newly_assigned_full'
        ),
        84
    )

    mask_data = {}
    for r in mask_source:
        k = mask(r)
        need(k not in mask_data, 'MASK_DUPLICATE')
        mask_data[k] = r

    need(len(mask_data) == 84, 'MASK_INDEX_CHANGED')

    fields = (
        'cohort',
        'loss_unit',
        'loss_fraction',
        'replicate',
        'vehicle_profile_assumed',
        'initial_soc_assumed',
        'measured_charging_group',
        'power_cap_kw',
        'energy_quantile',
        'reserve_policy',
        'one_port_feasible',
        'reoptimized_two_port_feasible',
        'restricted_protected_two_port_feasible',
        'full_survivor_protected_two_port_feasible'
    )

    rows = read_csv(p, fields, 24192)
    records = defaultdict(dict)
    configurations = defaultdict(set)

    for r in rows:
        need(
            r['cohort'] in COHORTS,
            'UNKNOWN_COHORT'
        )

        mk, v = mask(r), variant(r)
        need(mk in mask_data, 'MASK_NOT_FOUND')

        k = (mk, v)
        need(
            r['cohort'] not in records[k],
            'DUPLICATE_COHORT_CONDITION'
        )

        counts = tuple(
            int(r[x])
            for x in (
                'one_port_feasible',
                'reoptimized_two_port_feasible',
                'restricted_protected_two_port_feasible',
                'full_survivor_protected_two_port_feasible'
            )
        )

        maximum = (
            16480
            if r['cohort'] == 'all_2025'
            else 3096
        )

        need(
            all(0 <= x <= maximum for x in counts),
            'COMPLETION_BOUNDS_CHANGED'
        )

        need(
            counts[0] <= counts[3]
            and counts[2] == counts[3],
            'PROTECTED_REPLAY_CHANGED'
        )

        records[k][r['cohort']] = counts
        configurations[mk].add(v)

    need(
        len(records) == 12096
        and len(configurations) == 84
        and all(
            len(vs) == 144
            for vs in configurations.values()
        )
        and all(
            set(d) == COHORTS
            for d in records.values()
        ),
        'COHORT_OR_MASK_CONFIG_GRID_CHANGED'
    )

    mp_train = defaultdict(Counter)
    mp_hold = defaultdict(Counter)
    mask_train = Counter()
    n_variants = Counter()

    for (mk, v), d in records.items():
        allc = d['all_2025']
        holdc = d['holdout_oct_dec']

        train = tuple(
            a - b
            for a, b in zip(allc, holdc)
        )

        need(
            all(0 <= x <= 13384 for x in train),
            'INVALID_JAN_SEP_SUBTRACTION'
        )

        profile_key = (mk, v[0])
        n_variants[profile_key] += 1

        train_delta = train[3] - train[1]
        hold_delta = holdc[3] - holdc[1]

        mask_train[mk] += train_delta

        mp_train[profile_key][
            'score_protected'
        ] += train[3]

        mp_train[profile_key][
            'score_reoptimized'
        ] += train[1]

        mp_train[profile_key][
            'delta'
        ] += train_delta

        mp_hold[profile_key][
            'score_protected'
        ] += holdc[3]

        mp_hold[profile_key][
            'score_reoptimized'
        ] += holdc[1]

        mp_hold[profile_key][
            'delta'
        ] += hold_delta

        mp_hold[profile_key][
            'reoptimized_adverse_configs'
        ] += int(holdc[1] < holdc[0])

        mp_hold[profile_key][
            'protected_adverse_configs'
        ] += int(holdc[3] < holdc[0])

        mp_hold[profile_key][
            'protected_beats_reoptimized_configs'
        ] += int(hold_delta > 0)

        mp_hold[profile_key][
            'protected_loses_to_reoptimized_configs'
        ] += int(hold_delta < 0)

    need(
        len(mp_train) == 252
        and all(
            n == 48
            for n in n_variants.values()
        ),
        'MASK_PROFILE_GRID_NOT_252x48'
    )

    choice = {
        k: (
            'protected'
            if s['delta'] > 0
            else 'reoptimized'
        )
        for k, s in mp_train.items()
    }

    choice_mask = {
        k: (
            'protected'
            if d > 0
            else 'reoptimized'
        )
        for k, d in mask_train.items()
    }

    need(
        Counter(choice.values()) ==
        {'protected': 5, 'reoptimized': 247}
        and Counter(choice_mask.values()) ==
        {'reoptimized': 84},
        'TRAIN_POLICY_SELECTION_CHANGED'
    )

    group_rows = []
    selected = []
    aggregate = Counter()
    heldout_by_profile = defaultdict(Counter)

    for (mk, profile), d in sorted(mp_train.items()):
        held = mp_hold[(mk, profile)]

        selected_flag = (
            choice[(mk, profile)] == 'protected'
        )

        gain = (
            held['delta']
            if selected_flag
            else 0
        )

        adverse_prevented = (
            held['reoptimized_adverse_configs']
            - held['protected_adverse_configs']
        ) if selected_flag else 0

        record = {
            'loss_unit': mk[0],
            'loss_fraction': f'{mk[1]:.2f}',
            'replicate': mk[2],
            'vehicle_profile': profile,
            'training_configuration_count': 48,
            'holdout_configuration_count': 48,
            'jan_sep_train_protected_minus_reoptimized_sum':
                d['delta'],
            'train_chosen_policy':
                choice[(mk, profile)],
            'holdout_protected_minus_reoptimized_sum':
                held['delta'],
            'holdout_hybrid_minus_reoptimized_sum':
                gain,
            'holdout_reoptimized_adverse_configurations':
                held['reoptimized_adverse_configs'],
            'holdout_hybrid_adverse_configurations':
                (
                    0 if selected_flag
                    else held['reoptimized_adverse_configs']
                ),
            'holdout_protected_wins_configurations':
                held['protected_beats_reoptimized_configs'],
            'holdout_reoptimized_wins_configurations':
                held['protected_loses_to_reoptimized_configs'],
            'holdout_train_and_holdout_policy_preference_agree':
                (
                    'YES'
                    if (
                        (d['delta'] > 0)
                        == (held['delta'] > 0)
                    )
                    else 'NO'
                ),
            'distinct_real_emergency_missions':
                'NOT_ESTIMATED'
        }

        group_rows.append(record)

        if selected_flag:
            selected.append(record)
            aggregate['selected_groups'] += 1

            aggregate[
                'selected_holdout_net_gain'
            ] += gain

            aggregate[
                'selected_adverse_prevented'
            ] += adverse_prevented

            aggregate[
                'selected_groups_positive_holdout_gain'
            ] += int(gain > 0)

            aggregate[
                'selected_groups_zero_holdout_gain'
            ] += int(gain == 0)

            aggregate[
                'selected_groups_negative_holdout_gain'
            ] += int(gain < 0)

            heldout_by_profile[profile][
                'selected_groups'
            ] += 1

            heldout_by_profile[profile][
                'holdout_gain'
            ] += gain

            heldout_by_profile[profile][
                'adverse_prevented'
            ] += adverse_prevented

    totals = Counter()

    for (mk, v), d in records.items():
        one, reopt, limited, full = (
            d['holdout_oct_dec']
        )

        policy = choice[(mk, v[0])]
        picked = (
            full
            if policy == 'protected'
            else reopt
        )

        totals['configs'] += 1
        totals['one_score_sum'] += one
        totals['reoptimized_score_sum'] += reopt
        totals['full_score_sum'] += full
        totals['hybrid_score_sum'] += picked

        totals['reoptimized_adverse'] += int(
            reopt < one
        )

        totals['full_adverse'] += int(
            full < one
        )

        totals['hybrid_adverse'] += int(
            picked < one
        )

        totals['reoptimized_improved'] += int(
            reopt > one
        )

        totals['full_improved'] += int(
            full > one
        )

        totals['hybrid_improved'] += int(
            picked > one
        )

    expected = {
        'configs': 12096,
        'one_score_sum': 24262019,
        'reoptimized_score_sum': 24295259,
        'full_score_sum': 24262619,
        'hybrid_score_sum': 24295289,
        'reoptimized_adverse': 70,
        'full_adverse': 0,
        'hybrid_adverse': 32,
        'reoptimized_improved': 2054,
        'full_improved': 80,
        'hybrid_improved': 2040
    }

    need(
        dict(totals) == expected,
        'INDEPENDENT_20H_HOLDOUT_REPLAY_CHANGED: '
        + repr(dict(totals))
    )

    need(
        aggregate['selected_groups'] == 5
        and aggregate['selected_holdout_net_gain'] == 30
        and aggregate['selected_adverse_prevented'] == 38
        and totals['hybrid_score_sum']
        - totals['reoptimized_score_sum'] == 30
        and totals['reoptimized_adverse']
        - totals['hybrid_adverse'] == 38,
        'SELECTED_GROUP_DECOMPOSITION_FAILED'
    )

    # Descriptive, post-hoc upper bound only.
    # This oracle uses holdout outcomes and cannot be deployed.
    oracle_gain = sum(
        max(0, d['delta'])
        for d in mp_hold.values()
    )

    oracle_score = (
        totals['reoptimized_score_sum']
        + oracle_gain
    )

    train_selected_regret = (
        oracle_score
        - totals['hybrid_score_sum']
    )

    need(
        train_selected_regret >= 0,
        'ORACLE_BOUND_INVALID'
    )

    csv_state = save_once(
        PROFILE_CSV,
        csv_content(group_rows)
    )

    selected_state = save_once(
        SELECTED_CSV,
        csv_content(selected)
    )

    report = {
        'stage': '0.20I',
        'status':
            'LONDON_FIVE_TRAIN_SELECTED_MASK_PROFILE_GROUPS_AND_HOLDOUT_EFFECT_AUDITED',
        'source20h_sha256': sha(H),
        'source20g_sha256': sha(G),
        'source20h_results_sha256': sha(p),
        'source20h_mask_sha256': sha(m),
        'matched_scenario_variants':
            len(records),
        'structural_masks':
            len(configurations),
        'mask_profile_groups':
            len(mp_train),
        'train_only_policy_counts':
            dict(Counter(choice.values())),
        'mask_only_policy_counts':
            dict(Counter(choice_mask.values())),
        'holdout_independent_replay':
            dict(totals),
        'selected_group_decomposition':
            dict(aggregate),
        'selected_by_profile': {
            k: dict(v)
            for k, v in sorted(
                heldout_by_profile.items()
            )
        },
        'posthoc_holdout_mask_profile_oracle_score_not_deployable':
            oracle_score,
        'selected_policy_regret_to_posthoc_oracle':
            train_selected_regret,
        'selected_mask_profile_rows':
            selected,
        'group_csv':
            str(PROFILE_CSV.relative_to(R)),
        'group_csv_sha256':
            sha(PROFILE_CSV),
        'selected_csv':
            str(SELECTED_CSV.relative_to(R)),
        'selected_csv_sha256':
            sha(SELECTED_CSV),
        'train_source':
            'all_2025_minus_holdout_oct_dec',
        'train_selection_uses_holdout_outcomes':
            False,
        'aggregated_scores_are_repeated_counterfactual_configurations':
            True,
        'observed_emergency_ev_field_effect':
            False,
        'new_simulations_performed':
            False,
        'old_results_modified':
            False,
        'raw_data_modified':
            False,
        'manuscript_modified':
            False
    }

    audit_state = save_once(
        OUT,
        (
            json.dumps(
                report,
                indent=2,
                ensure_ascii=False,
                sort_keys=True
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        'SOURCE_20H_ROWS_REPLAYED:',
        len(rows),
        'MISMATCHES: 0',
        flush=True
    )

    print(
        'TRAIN_ONLY_POLICY_COUNTS:',
        dict(Counter(choice.values())),
        flush=True
    )

    for record in selected:
        print(
            'TRAIN_SELECTED_PROTECTED_GROUP:',
            json.dumps(
                record,
                sort_keys=True
            ),
            flush=True
        )

    print(
        'SELECTED_GROUP_DECOMPOSITION:',
        json.dumps(
            dict(aggregate),
            sort_keys=True
        ),
        flush=True
    )

    print(
        'SELECTED_BY_PROFILE:',
        json.dumps(
            {
                k: dict(v)
                for k, v in sorted(
                    heldout_by_profile.items()
                )
            },
            sort_keys=True
        ),
        flush=True
    )

    print(
        'HOLDOUT_REPLAY_TOTALS:',
        json.dumps(
            dict(totals),
            sort_keys=True
        ),
        flush=True
    )

    print(
        'POSTHOC_ORACLE_NOT_DEPLOYABLE:',
        oracle_score,
        'REGRET:',
        train_selected_regret,
        flush=True
    )

    print(
        '========== FINAL STAGE 0.20I ==========',
        flush=True
    )

    print('STATUS:', report['status'])
    print(
        'PROFILE_CSV:', csv_state,
        'SHA256:', sha(PROFILE_CSV)
    )
    print(
        'FIVE_GROUP_CSV:', selected_state,
        'SHA256:', sha(SELECTED_CSV)
    )
    print(
        'AUDIT:', audit_state,
        'SHA256:', sha(OUT)
    )

    print('REAL_FIELD_EFFECT_OBSERVED: NO')
    print('SOURCE_DATA_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========', flush=True)


if __name__ == '__main__':
    main()
