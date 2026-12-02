#!/usr/bin/env python3
"""FromNCharge 0.18AL: London 14C factor and evidence audit.

Read-only verification of previous research artifacts.
"""
import csv
import hashlib
import io
import json
import math
import os
import statistics
from collections import Counter, defaultdict
from pathlib import Path

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'

A13 = T / 'stage13a_london_mission_energy_envelope.json'
A14 = T / 'stage14c_energy_capacity_coupling_audit.json'
A14B = T / 'stage14b_london_capacity_audit.json'
AK = T / 'stage18ak_london_factor_inventory_audit.json'

ENGINE = R / 'src/simulation/stage14c_energy_capacity.py'

INV = T / 'stage18al_london14c_column_factor_inventory.csv'
GROUP = T / 'stage18al_london14c_grouped_outcome_summary.csv'
AUD = T / 'stage18al_london14c_evidence_scope_audit.json'

EXPECTED_ENGINE_SHA = (
    '0769ce92b2b7be6f7e5215cadf6dbf5b254137e353e42aaf18a53d41c4a24359'
)


def require(test, message):
    if not test:
        raise RuntimeError(message)


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as handle:
        for block in iter(
            lambda: handle.read(1 << 20), b''
        ):
            h.update(block)
    return h.hexdigest()


def checked(relative, digest):
    p = (R / relative).resolve()
    require(
        p.is_relative_to(R.resolve()) and p.is_file(),
        'SOURCE_MISSING_OR_UNSAFE: ' + str(p)
    )
    require(
        sha(p) == digest,
        'SOURCE_SHA256_MISMATCH: ' + str(p)
    )
    return p


def write_once(p, data):
    if p.exists():
        require(
            p.read_bytes() == data,
            'REFUSE_DIFFERENT_OUTPUT: ' + str(p)
        )
        return 'IDENTICAL_REUSED'

    temporary = p.with_name(p.name + '.tmp')
    temporary.write_bytes(data)
    os.replace(temporary, p)
    return 'CREATED'


def make_csv(entries, columns=None):
    require(entries or columns, 'EMPTY_OUTPUT')

    cols = columns or list(entries[0])
    s = io.StringIO(newline='')

    wr = csv.DictWriter(
        s,
        fieldnames=cols,
        lineterminator='\n'
    )
    wr.writeheader()
    wr.writerows(entries)
    return s.getvalue().encode('utf-8')


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18AL ==========',
        flush=True
    )

    a13 = json.loads(A13.read_text(encoding='utf-8'))
    a14 = json.loads(A14.read_text(encoding='utf-8'))
    ak = json.loads(AK.read_text(encoding='utf-8'))

    require(
        a14.get('status') ==
        'OPTIONAL_PRE_EVENT_ENERGY_CAPACITY_COUPLING_COMPLETED',
        '14C_STATUS_CHANGED'
    )
    require(
        ak.get('status') ==
        'LONDON_13A_FACTOR_CONFOUNDING_AND_14C_ENGINE_CANDIDATES_INVENTORIED',
        '18AK_STATUS_CHANGED'
    )
    require(
        ak['source_13a_audit_sha256'] == sha(A13),
        '18AK_13A_LINEAGE'
    )
    require(
        a14['stage13a_audit_sha256'] == sha(A13),
        '14C_13A_LINEAGE'
    )
    require(
        a14['stage14b_audit_sha256'] == sha(A14B),
        '14C_14B_LINEAGE'
    )
    require(
        ENGINE.is_file()
        and sha(ENGINE) == EXPECTED_ENGINE_SHA,
        '14C_ENGINE_CHANGED'
    )
    require(
        int(a14['counterfactual_energy_sensitivity_rows']) == 48384,
        '14C_AUDIT_N'
    )
    require(
        int(a14['capacity_configurations_reused']) == 168,
        '14C_CAPACITY_COUNT'
    )
    require(
        sorted(a14['vehicle_profiles']) ==
        ['scenario_H', 'scenario_L', 'scenario_M'],
        '14C_PROFILES'
    )

    input_path = checked(
        a14['output_csv'],
        a14['output_sha256']
    )
    reference_13a = checked(
        a13['sensitivity_csv'],
        a13['sensitivity_csv_sha256']
    )

    sources_before = {
        str(p.relative_to(R)): sha(p)
        for p in (
            A13, A14, A14B, AK,
            ENGINE, input_path, reference_13a
        )
    }

    with input_path.open(
        'r', newline='', encoding='utf-8-sig'
    ) as handle:
        reader = csv.DictReader(handle)
        columns = reader.fieldnames or []

        require(
            columns and len(columns) == len(set(columns)),
            'BAD_14C_CSV_COLUMNS'
        )
        rows = list(reader)

    require(len(rows) == 48384, 'EXPECTED_48384_ROWS')
    require(
        all(
            None not in r and None not in r.values()
            for r in rows
        ),
        'MALFORMED_14C_RECORD'
    )

    print(
        '14C_SHA256_AND_48384_ROWS: VERIFIED',
        flush=True
    )
    print(
        '14C_CSV_COLUMNS:',
        json.dumps(columns, ensure_ascii=False),
        flush=True
    )

    for row in rows[:2]:
        print(
            '14C_EXAMPLE_ROW:',
            json.dumps(
                row, ensure_ascii=False, sort_keys=True
            ),
            flush=True
        )

    profile_col = next(
        (
            c for c in (
                'profile',
                'vehicle_profile',
                'vehicle_scenario',
                'vehicle_profile_assumed'
            )
            if c in columns
        ),
        None
    )

    require(
        profile_col is not None,
        'PROFILE_FIELD_UNKNOWN_NEEDS_MANUAL_SCHEMA_CHECK'
    )

    profiles = sorted({
        r[profile_col] for r in rows
    })

    require(
        profiles == [
            'scenario_H', 'scenario_L', 'scenario_M'
        ],
        'PROFILE_ROWS_CHANGED'
    )

    print(
        '14C_PROFILE_COUNTS:',
        dict(Counter(r[profile_col] for r in rows)),
        flush=True
    )

    inventory = []
    small_levels = {}

    for c in columns:
        unique = set()
        truncated = False
        nulls = 0

        for r in rows:
            v = r[c]
            if v == '':
                nulls += 1

            if len(unique) < 101:
                unique.add(v)
            elif v not in unique:
                truncated = True

        if len(unique) <= 100 and not truncated:
            small_levels[c] = sorted(unique)

        by_profile = {}

        if c != profile_col and c in small_levels:
            by_profile = {
                p: sorted({
                    r[c] for r in rows
                    if r[profile_col] == p
                })
                for p in profiles
            }

        repeated_one_level = bool(
            by_profile
            and all(
                len(values) == 1
                for values in by_profile.values()
            )
        )

        inventory.append({
            'column': c,
            'distinct_count_or_lower_bound':
                '>100'
                if truncated or len(unique) > 100
                else len(unique),
            'empty_rows': nulls,
            'levels_when_at_most_100':
                json.dumps(
                    small_levels.get(c, []),
                    ensure_ascii=False
                ),
            'levels_by_profile_when_available':
                json.dumps(
                    by_profile,
                    ensure_ascii=False,
                    sort_keys=True
                ),
            'constant_within_each_profile':
                'YES' if repeated_one_level
                else 'NO_OR_NOT_ESTABLISHED',
            'interpretation':
                'COLUMN_INVENTORY_NOT_CAUSAL_EFFECT'
        })

    factor_names = (
        'battery_kwh_assumed',
        'traction_kwh_per_km_assumed',
        'scene_aux_kw_assumed',
        'arrival_reserve_soc_fraction_assumed'
    )

    evidence = {}

    for f in factor_names:
        if f in columns and f in small_levels:
            vals = {
                p: sorted({
                    r[f] for r in rows
                    if r[profile_col] == p
                })
                for p in profiles
            }

            independent_within_profile = any(
                len(v) > 1
                for v in vals.values()
            )

            evidence[f] = {
                'in_14c_csv': True,
                'levels_by_profile': vals,
                'within_profile_variation':
                    independent_within_profile,
                'causal_effect_established': False
            }
        else:
            evidence[f] = {
                'in_14c_csv': f in columns,
                'within_profile_variation':
                    'NOT_DETERMINABLE_FROM_THIS_CSV',
                'causal_effect_established': False
            }

        print(
            '14C_PHYSICAL_FACTOR_IDENTIFIABILITY:',
            f,
            json.dumps(
                evidence[f], ensure_ascii=False
            ),
            flush=True
        )

    # Find real output columns, without assuming names.
    outcomes = [
        c for c in columns
        if (
            'feasib' in c.casefold()
            or 'completion' in c.casefold()
        )
        and any(
            w in c.casefold()
            for w in (
                'fraction', 'rate',
                'ratio', 'percent'
            )
        )
    ]

    grouping_candidates = (
        'vehicle_profile_assumed',
        'measured_charging_group',
        'energy_quantile',
        'loss_fraction',
        'initial_soc_assumed'
    )

    grouping = [
        c for c in grouping_candidates
        if c in columns
        and c in small_levels
        and len(small_levels[c]) <= 20
    ]

    grouping = list(
        dict.fromkeys(
            [profile_col]
            + [c for c in grouping if c != profile_col]
        )
    )[:5]

    print(
        '14C_NUMERIC_OUTCOME_CANDIDATES:',
        outcomes,
        flush=True
    )
    print(
        '14C_DESCRIPTIVE_GROUPING_COLUMNS:',
        grouping,
        flush=True
    )

    descriptive = []

    for outcome in outcomes[:4]:
        by = defaultdict(list)
        invalid = 0

        for r in rows:
            try:
                value = float(r[outcome])
                if not math.isfinite(value):
                    raise ValueError()
            except (TypeError, ValueError):
                invalid += 1
                continue

            by[
                tuple(r[k] for k in grouping)
            ].append(value)

        print(
            '14C_OUTCOME_NUMERIC:',
            outcome,
            'VALID:',
            sum(map(len, by.values())),
            'INVALID_OR_EMPTY:',
            invalid,
            flush=True
        )

        require(
            invalid == 0,
            'INVALID_NUMERIC_OUTCOME: ' + outcome
        )

        for keys, vals in sorted(by.items()):
            descriptive.append({
                'outcome_field': outcome,
                'grouping_fields':
                    '|'.join(grouping),
                'group_values':
                    '|'.join(keys),
                'scenario_rows':
                    len(vals),
                'mean':
                    f'{statistics.mean(vals):.9f}',
                'median':
                    f'{statistics.median(vals):.9f}',
                'min':
                    f'{min(vals):.9f}',
                'max':
                    f'{max(vals):.9f}',
                'claim':
                    'DESCRIPTIVE_COUNTERFACTUAL_CELLS_NOT_INDEPENDENT'
            })

        require(
            len(descriptive) <= 1200,
            'TOO_MANY_GROUPS_REVIEW_FIRST'
        )

    inventory_status = write_once(
        INV,
        make_csv(inventory)
    )

    grouped_status = write_once(
        GROUP,
        make_csv(
            descriptive,
            columns=[
                'outcome_field',
                'grouping_fields',
                'group_values',
                'scenario_rows',
                'mean',
                'median',
                'min',
                'max',
                'claim'
            ]
        )
    )

    for rel, digest in sources_before.items():
        require(
            sha(R / rel) == digest,
            'SOURCE_MODIFIED: ' + rel
        )

    audit = {
        'stage': '0.18AL',
        'status':
            'LONDON_14C_48384_SOURCE_ROWS_AND_PHYSICAL_FACTOR_IDENTIFIABILITY_AUDITED',
        'source_stage13a_sha256': sha(A13),
        'source_stage14c_sha256': sha(A14),
        'source_stage14b_sha256': sha(A14B),
        'source_stage18ak_sha256': sha(AK),
        'source_14c_engine_sha256': sha(ENGINE),
        'source_14c_result_sha256': sha(input_path),
        'scenario_rows': len(rows),
        'capacity_configurations': 168,
        'profiles': dict(Counter(
            r[profile_col] for r in rows
        )),
        'csv_columns': columns,
        'factor_identifiability': evidence,
        'descriptive_outcome_candidates': outcomes,
        'descriptive_grouping': grouping,
        'factor_inventory_csv':
            str(INV.relative_to(R)),
        'factor_inventory_sha256': sha(INV),
        'grouped_outcome_csv':
            str(GROUP.relative_to(R)),
        'grouped_outcome_sha256': sha(GROUP),
        'limitations': {
            'no_new_simulations': True,
            'real_vehicle_charging_observed': False,
            'profile_attributes_not_independent_effects': True,
            'descriptive_groups_are_not_independent_observations': True,
            'original_sources_modified': False,
            'prior_results_modified': False,
            'manuscript_modified': False
        }
    }

    status = write_once(
        AUD,
        (
            json.dumps(
                audit,
                ensure_ascii=False,
                sort_keys=True,
                indent=2
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '========== FINAL STAGE 0.18AL ==========',
        flush=True
    )
    print('STATUS:', audit['status'])
    print(
        'SOURCE_14C_ROWS:',
        len(rows),
        'COLUMNS:',
        len(columns)
    )
    print(
        'PHYSICAL_FACTORS_REVIEWED:',
        len(evidence)
    )
    print(
        'DESCRIPTIVE_GROUPS:',
        len(descriptive),
        'OUTCOMES:',
        len(outcomes)
    )
    print(
        'INVENTORY_STATUS:', inventory_status,
        'SHA256:', sha(INV)
    )
    print(
        'GROUPED_STATUS:', grouped_status,
        'SHA256:', sha(GROUP)
    )
    print(
        'AUDIT_STATUS:', status,
        'SHA256:', sha(AUD)
    )
    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========', flush=True)


if __name__ == '__main__':
    main()
