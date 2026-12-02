#!/usr/bin/env python3
"""FromNCharge Stage 0.20A — corrected matched port audit.

Verify complete 1-port/2-port pairs across all fixed
scenario descriptors. Distinguish changes in incremental
charging gain from changes in completed mission-pair counts.

No frozen-assignment causal claim.
No modification of existing scientific sources.
"""

import csv
import hashlib
import io
import json
import math
import os
import re
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge').resolve()
T = ROOT / 'results/tables'

N = T / 'stage19n_seattle_false_safe_robustness_audit.json'
A = T / 'stage14c_energy_capacity_coupling_audit.json'
ENGINE = ROOT / 'src/simulation/stage14c_energy_capacity.py'

OUT = T / 'stage20a_london_one_vs_two_port_pair_audit.json'
NEG = T / 'stage20a_london_adverse_port_pairs.csv'

LOCK_N = (
    '48645a081cb4b4a901e28ba9b13748a867691f976aced181e32706dc7399f19b'
)

LOCK_A = (
    'd9f0392e4135d793461d13fddbd0d5fc5ea29a7ad4f42a0528ae0edd3d7c253d'
)

LOCK_ENGINE = (
    '0769ce92b2b7be6f7e5215cadf6dbf5b254137e353e42aaf18a53d41c4a24359'
)

LOCK_DATA = (
    '1bf24a3b07ba3bf4cbf06405819df5a4f1fbf8dcd0929ec1d3f69b53669401cd'
)

EXPECTED = {
    'improve': 5047,
    'equal': 18961,
    'worsen': 184
}

# Fixed, pre-treatment scenario descriptors.
# No outcome variable is used as a matching key.
CONDITIONS = [
    'cohort',
    'loss_unit',
    'loss_fraction',
    'replicate',
    'vehicle_profile_assumed',
    'initial_soc_assumed',
    'reserve_policy',
    'measured_charging_group',
    'measured_charging_sessions',
    'power_cap_kw',
    'energy_quantile',
    'ac_energy_15min_kwh',
    'assumed_battery_energy_eta_090_kwh',
    'service_limit_minutes_assumed',
    'scene_minutes_assumed',
    'mission_deadline_minutes_assumed'
]

METRICS = [
    'mission_pair_gain_count',
    'service_constrained_feasible_pairs',
    'no_precharge_feasible_pairs',
    'gain_percentage_points',
    'service_constrained_feasible_fraction',
    'no_precharge_feasible_fraction',
    'assigned_stations_from_14b',
    'energy_reachable_assigned_stations',
    'net_positive_precharge_stations'
]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha(path):
    h = hashlib.sha256()

    with path.open('rb') as f:
        for block in iter(
            lambda: f.read(1048576), b''
        ):
            h.update(block)

    return h.hexdigest()


def checked(path, expected):
    p = path.resolve()

    require(
        p.is_relative_to(ROOT)
        and p.is_file()
        and not p.is_symlink(),
        'MISSING_OR_UNSAFE_SOURCE: ' + str(p)
    )

    require(
        sha(p) == expected,
        'SOURCE_SHA256_CHANGED: ' + str(p)
    )

    return p


def load(path):
    with path.open(
        newline='',
        encoding='utf-8-sig'
    ) as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames or []

        require(
            fields
            and len(fields) == len(set(fields)),
            'INVALID_CSV_HEADER'
        )

        required = set(
            CONDITIONS + METRICS
            + ['ports_per_proxy_assumed']
        )

        require(
            required <= set(fields),
            'REQUIRED_SOURCE_COLUMNS_MISSING'
        )

        records = list(reader)

    require(
        len(records) == 48384,
        'EXPECTED_48384_ROWS_CHANGED'
    )

    require(
        all(
            None not in r
            and None not in r.values()
            for r in records
        ),
        'MALFORMED_SOURCE_CSV'
    )

    return records


def number(x):
    v = float(x)

    require(
        math.isfinite(v),
        'NONFINITE_RESULT'
    )

    return v


def pairs_for(rows, keys):
    groups = defaultdict(dict)
    duplicate_count = 0
    ports = Counter()

    for row in rows:
        port_value = number(
            row['ports_per_proxy_assumed']
        )

        require(
            port_value in (1.0, 2.0),
            'INVALID_PORT_COUNT'
        )

        port = int(port_value)
        ports[port] += 1

        k = tuple(
            row[c] for c in keys
        )

        if port in groups[k]:
            duplicate_count += 1
        else:
            groups[k][port] = row

    diagnostic = {
        'unique_groups': len(groups),
        'complete_pairs': sum(
            set(g) == {1, 2}
            for g in groups.values()
        ),
        'duplicate_rows': duplicate_count,
        'unpaired_groups': sum(
            set(g) != {1, 2}
            for g in groups.values()
        ),
        'port_counts':
            dict(sorted(ports.items()))
    }

    return groups, diagnostic


def sign_summary(deltas, tolerance=1e-7):
    counts = Counter()

    for delta in deltas:
        if delta > tolerance:
            counts['improve'] += 1
        elif delta < -tolerance:
            counts['worsen'] += 1
        else:
            counts['equal'] += 1

    return {
        k: counts.get(k, 0)
        for k in (
            'improve',
            'equal',
            'worsen'
        )
    }


def write_once(path, content):
    if path.exists():
        require(
            path.read_bytes() == content,
            'REFUSE_NONIDENTICAL_EXISTING_OUTPUT: '
            + str(path)
        )

        return 'IDENTICAL_REUSED'

    tmp = path.with_name(
        path.name + '.tmp'
    )

    require(
        not tmp.exists(),
        'PREEXISTING_TEMP_FILE'
    )

    try:
        tmp.write_bytes(content)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()

    return 'CREATED'


def csv_bytes(rows, fields):
    f = io.StringIO(newline='')

    writer = csv.DictWriter(
        f,
        fieldnames=fields,
        lineterminator='\n'
    )

    writer.writeheader()
    writer.writerows(rows)

    return f.getvalue().encode('utf-8')


def source_excerpts(path):
    lines = path.read_text(
        encoding='utf-8'
    ).splitlines()

    needle = re.compile(
        r'ports_per_proxy|mission_pair_gain_count|'
        r'service_constrained|no_precharge|'
        r'assign|capacity|station|greedy',
        re.I
    )

    matches = [
        i for i, line in enumerate(lines)
        if needle.search(line)
    ]

    chosen = set()

    for i in matches:
        chosen.update(
            range(
                max(0, i - 1),
                min(len(lines), i + 3)
            )
        )

    return [
        f'{i+1:04d} {lines[i]}'
        for i in sorted(chosen)[:110]
    ]


def main():
    print(
        '========== FROMNCHARGE STAGE 0.20A FIXED ==========',
        flush=True
    )

    checked(N, LOCK_N)
    checked(A, LOCK_A)
    checked(ENGINE, LOCK_ENGINE)

    audit = json.loads(
        A.read_text(encoding='utf-8')
    )

    require(
        audit['status'] ==
        'OPTIONAL_PRE_EVENT_ENERGY_CAPACITY_COUPLING_COMPLETED',
        'SOURCE_14C_STATUS_CHANGED'
    )

    require(
        audit['output_sha256'] == LOCK_DATA,
        '14C_AUDIT_DATA_SHA_CHANGED'
    )

    original_csv = checked(
        ROOT / audit['output_csv'],
        LOCK_DATA
    )

    rows = load(original_csv)

    initial_keys = [
        'cohort',
        'loss_fraction',
        'replicate',
        'vehicle_profile_assumed',
        'initial_soc_assumed',
        'measured_charging_group',
        'power_cap_kw',
        'energy_quantile'
    ]

    _, initial = pairs_for(
        rows, initial_keys
    )

    _, reserve = pairs_for(
        rows,
        initial_keys + ['reserve_policy']
    )

    _, loss_unit = pairs_for(
        rows,
        initial_keys + [
            'reserve_policy',
            'loss_unit'
        ]
    )

    pairs, final = pairs_for(
        rows, CONDITIONS
    )

    print(
        'INITIAL_KEY_DIAGNOSTIC:',
        json.dumps(initial, sort_keys=True),
        flush=True
    )

    print(
        'PLUS_RESERVE_POLICY:',
        json.dumps(reserve, sort_keys=True),
        flush=True
    )

    print(
        'PLUS_LOSS_UNIT:',
        json.dumps(loss_unit, sort_keys=True),
        flush=True
    )

    print(
        'FINAL_PAIR_KEYS:',
        json.dumps(CONDITIONS),
        flush=True
    )

    print(
        'FINAL_PAIR_DIAGNOSTIC:',
        json.dumps(final, sort_keys=True),
        flush=True
    )

    expected_pairs = {
        'unique_groups': 24192,
        'complete_pairs': 24192,
        'duplicate_rows': 0,
        'unpaired_groups': 0,
        'port_counts': {
            1: 24192,
            2: 24192
        }
    }

    require(
        final == expected_pairs,
        'PAIR_CONTRACT_NOT_EXACT_24192'
    )

    contrasts = {}

    for metric in METRICS:
        deltas = [
            number(p[2][metric])
            - number(p[1][metric])
            for p in pairs.values()
        ]

        contrasts[metric] = sign_summary(
            deltas
        )

    print(
        'ALL_PORT_CONTRASTS:',
        json.dumps(
            contrasts,
            sort_keys=True
        ),
        flush=True
    )

    matching = [
        m for m in METRICS
        if contrasts[m] == EXPECTED
    ]

    print(
        'CONTRAST_METRICS_MATCHING_5047_18961_184:',
        json.dumps(matching),
        flush=True
    )

    require(
        matching,
        'PREVIOUS_5047_18961_184_CONTRAST_NOT_REPRODUCED'
    )

    if 'mission_pair_gain_count' in matching:
        primary = 'mission_pair_gain_count'
    elif len(matching) == 1:
        primary = matching[0]
    else:
        raise RuntimeError(
            'AMBIGUOUS_PRIMARY_CONTRAST_METRIC'
        )

    adverse = []
    service_directions = Counter()
    adverse_by_cohort = Counter()
    adverse_by_loss_unit = Counter()
    adverse_by_mask = Counter()

    all_service_decreases = 0
    max_identity_error = 0.0

    for k, pair in sorted(
        pairs.items()
    ):
        one, two = pair[1], pair[2]

        gain_delta = (
            number(two['mission_pair_gain_count'])
            - number(one['mission_pair_gain_count'])
        )

        service_delta = (
            number(
                two['service_constrained_feasible_pairs']
            )
            - number(
                one['service_constrained_feasible_pairs']
            )
        )

        baseline_delta = (
            number(
                two['no_precharge_feasible_pairs']
            )
            - number(
                one['no_precharge_feasible_pairs']
            )
        )

        # Exact definitional consistency in both arms.
        for r in (one, two):
            identity_error = (
                number(r['mission_pair_gain_count'])
                - (
                    number(
                        r['service_constrained_feasible_pairs']
                    )
                    - number(
                        r['no_precharge_feasible_pairs']
                    )
                )
            )

            max_identity_error = max(
                max_identity_error,
                abs(identity_error)
            )

            require(
                abs(identity_error) < 1e-7,
                'MISSION_GAIN_IDENTITY_VIOLATION'
            )

        require(
            abs(
                gain_delta
                - (service_delta - baseline_delta)
            ) < 1e-7,
            'GAIN_DELTA_DECOMPOSITION_VIOLATION'
        )

        if service_delta < -1e-7:
            all_service_decreases += 1

        selected_delta = (
            number(two[primary])
            - number(one[primary])
        )

        if selected_delta >= -1e-7:
            continue

        if service_delta < -1e-7:
            service_directions['decrease'] += 1
        elif service_delta > 1e-7:
            service_directions['increase'] += 1
        else:
            service_directions['equal'] += 1

        adverse_by_cohort[
            one['cohort']
        ] += 1

        adverse_by_loss_unit[
            one['loss_unit']
        ] += 1

        mask = (
            one['cohort'],
            one['loss_unit'],
            one['loss_fraction'],
            one['replicate']
        )

        adverse_by_mask[mask] += 1

        record = {
            c: one[c]
            for c in CONDITIONS
        }

        record.update({
            'selected_contrast_metric':
                primary,
            'selected_contrast_two_minus_one':
                f'{selected_delta:.9f}',
            'gain_two_minus_one':
                f'{gain_delta:.9f}',
            'service_feasible_two_minus_one':
                f'{service_delta:.9f}',
            'no_precharge_feasible_two_minus_one':
                f'{baseline_delta:.9f}',
            'service_feasibility_decreased':
                'YES' if service_delta < -1e-7 else 'NO',
            'assignment_identity_changed':
                'NOT_IDENTIFIED',
            'frozen_assignment_counterfactual':
                'NOT_PERFORMED'
        })

        for column in (
            'assigned_stations_from_14b',
            'energy_reachable_assigned_stations',
            'net_positive_precharge_stations',
            'real_station_incident_pairs',
            'no_precharge_feasible_pairs',
            'service_constrained_feasible_pairs',
            'mission_pair_gain_count',
            'gain_percentage_points'
        ):
            record[column + '_port1'] = (
                one[column]
            )

            record[column + '_port2'] = (
                two[column]
            )

        adverse.append(record)

    print(
        'PRIMARY_CONTRAST_METRIC:',
        primary,
        flush=True
    )

    print(
        'ADVERSE_PAIRS:',
        len(adverse),
        flush=True
    )

    print(
        'ADVERSE_PAIRS_SERVICE_FEASIBLE_DIRECTION:',
        json.dumps(
            dict(service_directions),
            sort_keys=True
        ),
        flush=True
    )

    print(
        'ALL_PAIRS_SERVICE_FEASIBLE_DECREASES:',
        all_service_decreases,
        flush=True
    )

    print(
        'ADVERSE_BY_COHORT:',
        json.dumps(
            dict(adverse_by_cohort),
            sort_keys=True
        ),
        flush=True
    )

    print(
        'ADVERSE_BY_LOSS_UNIT:',
        json.dumps(
            dict(adverse_by_loss_unit),
            sort_keys=True
        ),
        flush=True
    )

    top_masks = [
        {
            'cohort': k[0],
            'loss_unit': k[1],
            'loss_fraction': k[2],
            'replicate': k[3],
            'adverse_pairs': n
        }
        for k, n
        in adverse_by_mask.most_common(12)
    ]

    print(
        'ADVERSE_TOP_MASK_DESCRIPTORS:',
        json.dumps(top_masks, sort_keys=True),
        flush=True
    )

    for record in adverse[:5]:
        print(
            'ADVERSE_CASE_SAMPLE:',
            json.dumps(
                record,
                sort_keys=True
            ),
            flush=True
        )

    require(
        len(adverse) == 184
        and max_identity_error < 1e-7,
        'ADVERSE_COUNT_OR_ALGEBRA_CHANGED'
    )

    excerpts = source_excerpts(ENGINE)

    print(
        'ENGINE_SOURCE_EXCERPTS:',
        len(excerpts),
        flush=True
    )

    for line in excerpts:
        print(
            '14C_CODE:',
            line,
            flush=True
        )

    adverse_state = write_once(
        NEG,
        csv_bytes(
            adverse,
            list(adverse[0])
        )
    )

    output = {
        'stage': '0.20A',
        'status':
            'LONDON_24192_PORT_PAIRS_AND_184_ADVERSE_CONTRASTS_DECOMPOSED',
        'source19n_sha256':
            sha(N),
        'source14c_audit_sha256':
            sha(A),
        'source14c_engine_sha256':
            sha(ENGINE),
        'source14c_csv_sha256':
            sha(original_csv),
        'matching_condition_columns':
            CONDITIONS,
        'rows':
            len(rows),
        'verified_pairs':
            len(pairs),
        'port_contrast_metric':
            primary,
        'port_contrast_sign_counts_by_metric':
            contrasts,
        'metrics_matching_previous_counts':
            matching,
        'adverse_pairs':
            len(adverse),
        'adverse_pairs_service_feasible_direction':
            dict(service_directions),
        'overall_service_feasibility_decrease_pairs':
            all_service_decreases,
        'max_abs_gain_identity_error':
            max_identity_error,
        'adverse_by_cohort':
            dict(adverse_by_cohort),
        'adverse_by_loss_unit':
            dict(adverse_by_loss_unit),
        'adverse_mask_descriptors': [
            {
                'cohort': k[0],
                'loss_unit': k[1],
                'loss_fraction': k[2],
                'replicate': k[3],
                'adverse_pairs': n
            }
            for k, n
            in adverse_by_mask.most_common()
        ],
        'adverse_pairs_csv':
            str(NEG.relative_to(ROOT)),
        'adverse_pairs_sha256':
            sha(NEG),
        'original_engine_excerpts':
            excerpts,
        'increase_in_capacity_proven_to_cause_harm':
            False,
        'frozen_assignment_counterfactual_performed':
            False,
        'assignment_identity_changes_directly_verified':
            False,
        'raw_data_modified':
            False,
        'previous_results_modified':
            False,
        'manuscript_modified':
            False
    }

    audit_state = write_once(
        OUT,
        (
            json.dumps(
                output,
                sort_keys=True,
                indent=2,
                ensure_ascii=False
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '========== FINAL STAGE 0.20A FIXED ==========',
        flush=True
    )

    print(
        'STATUS:',
        output['status']
    )

    print(
        'MATCHED_PAIRS:',
        len(pairs)
    )

    print(
        'EXPECTED_IMPROVE_EQUAL_WORSEN:',
        json.dumps(
            EXPECTED,
            sort_keys=True
        )
    )

    print(
        'NEGATIVE_CSV:',
        adverse_state,
        'SHA256:',
        sha(NEG)
    )

    print(
        'AUDIT:',
        audit_state,
        'SHA256:',
        sha(OUT)
    )

    print(
        'FROZEN_ASSIGNMENT_COUNTERFACTUAL_COMPLETE: NO'
    )

    print('RAW_DATA_MODIFIED: NO')
    print('PREVIOUS_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
