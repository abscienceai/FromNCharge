#!/usr/bin/env python3
"""0.18AG: Seattle holdout SOC/dwell pairwise and quantile envelope audit.

No efficiency sensitivity is inferred from 90%-only aggregate summaries.
"""
import csv
import hashlib
import io
import json
import math
import os
import statistics
from collections import defaultdict, Counter
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'
AB = T / 'stage18ab_four_city_comparability_audit.json'
AF = T / 'stage18af_existing_sensitivity_evidence_audit.json'
PAIRS = T / 'stage18ag_seattle_paired_soc_dwell.csv'
SUMMARY = T / 'stage18ag_seattle_holdout_envelope.csv'
AUDIT = T / 'stage18ag_seattle_soc_dwell_robustness_audit.json'

SPLIT_METRICS = [
    'events', 'dc_topology_opportunities', 'reserve_safe_dc_arrivals',
    'return_leg_reachable_with_capacity', 'dc_stops_requiring_charge',
    'dc_stops_not_requiring_charge', 'direct_nocharge_reserve_safe',
    'one_15min_session_p10_completion', 'one_15min_session_p50_completion',
    'one_15min_session_p90_completion', 'direct_or_one_15min_p50_completion',
]
FOCUS = 'direct_or_one_15min_p50_completion'
DIRECT = 'direct_nocharge_reserve_safe'
GRID = (
    'road_mask_id', 'site_mask_id', 'profile',
    'initial_soc_fraction', 'scene_dwell_min'
)
SOC = [0.1, 0.15, 0.2, 0.25, 0.3, 0.5]
DWELL = [30.0, 90.0]


def require(ok, why):
    if not ok:
        raise RuntimeError(why)


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for part in iter(lambda: f.read(1 << 20), b''):
            h.update(part)
    return h.hexdigest()


def n(row, key):
    v = float(row[key])
    require(
        math.isfinite(v) and v.is_integer(),
        'Not integer ' + key + ': ' + row[key]
    )
    return int(v)


def grid_key(row):
    return (
        row['road_mask_id'],
        row['site_mask_id'],
        row['profile'],
        float(row['initial_soc_fraction']),
        float(row['scene_dwell_min'])
    )


def csv_bytes(records):
    require(records, 'No records')
    s = io.StringIO(newline='')
    w = csv.DictWriter(
        s,
        fieldnames=list(records[0]),
        lineterminator='\n'
    )
    w.writeheader()
    w.writerows(records)
    return s.getvalue().encode('utf-8')


def once(path, payload):
    if path.exists():
        require(
            path.read_bytes() == payload,
            'Refusing replacement: ' + str(path)
        )
        return 'IDENTICAL_REUSED'

    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(payload)
    os.replace(tmp, path)
    return 'CREATED'


def main():
    require(__debug__, 'Do not run Python with -O')
    print(
        '========== FROMNCHARGE STAGE 0.18AG ==========',
        flush=True
    )

    ab = json.loads(AB.read_text(encoding='utf-8'))
    af = json.loads(AF.read_text(encoding='utf-8'))

    require(
        ab['status'] ==
        'FOUR_CITY_SOURCE_VERIFIED_NONPOOLABLE_OUTCOME_MATRIX_AUDITED',
        '18AB status'
    )

    require(
        af['status'] ==
        'FOUR_CITY_EXISTING_ENERGY_SOC_AND_TOPOLOGY_SENSITIVITY_COVERAGE_AUDITED',
        '18AF status'
    )

    require(
        af['stage18ab_sha256'] == sha(AB),
        '18AF lineage'
    )

    require(
        af['seattle_efficiency_levels'] == [0.9],
        'Efficiency setting changed'
    )

    meta = ab['verified_csvs']['seattle_energy_splits']
    src = (ROOT / meta['path']).resolve()

    require(
        src.is_relative_to(ROOT.resolve()) and src.is_file(),
        'Unsafe/missing source'
    )

    require(
        sha(src) == meta['sha256']
        == af['input_csv_sha256']['seattle_energy_splits'],
        'Source SHA256'
    )

    with src.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        require(
            set(
                GRID + ('temporal_split',)
                + tuple(SPLIT_METRICS)
            ) <= set(reader.fieldnames or []),
            'Source columns'
        )
        rows = list(reader)

    require(
        len(rows) == 8568 == int(meta['rows']),
        'Source rows'
    )

    require(
        all(
            None not in r and None not in r.values()
            for r in rows
        ),
        'Broken CSV'
    )

    cells = defaultdict(dict)

    for r in rows:
        k = grid_key(r)
        sp = r['temporal_split']

        require(
            sp in ('all', 'train', 'holdout')
            and sp not in cells[k],
            'Duplicate split'
        )

        cells[k][sp] = r

    require(
        len(cells) == 2856
        and all(
            set(v) == {'all', 'train', 'holdout'}
            for v in cells.values()
        ),
        'Incomplete cells'
    )

    holdout = {}

    for key, rs in cells.items():
        require(
            key[2] in ('scenario_M', 'scenario_H')
            and key[3] in SOC
            and key[4] in DWELL,
            'Unexpected design'
        )

        for metric in SPLIT_METRICS:
            total = n(rs['all'], metric)
            train = n(rs['train'], metric)
            test = n(rs['holdout'], metric)

            require(
                total == train + test
                and 0 <= train <= 512
                and 0 <= test <= 512,
                'Split ' + metric + ' ' + repr(key)
            )

        for split in ('all', 'train', 'holdout'):
            a = rs[split]

            require(
                n(a, 'one_15min_session_p10_completion')
                <= n(a, 'one_15min_session_p50_completion')
                <= n(a, 'one_15min_session_p90_completion'),
                'P10 P50 P90 order'
            )

            require(
                n(a, FOCUS) >= n(a, DIRECT),
                'Direct or via DC below direct'
            )

        require(
            n(rs['holdout'], 'events') == 512,
            'Holdout size'
        )

        holdout[key] = rs['holdout']

    masks = {
        (k[0], k[1])
        for k in holdout
    }

    require(
        len(masks) == 119,
        'Mask count'
    )

    print(
        'SPLIT_ADDITIVITY_AND_QUANTILE_ORDER:',
        '2856 CELLS VERIFIED',
        flush=True
    )

    comparisons = []
    outcomes = defaultdict(Counter)
    high_low_soc = defaultdict(list)
    dwell_deltas = defaultdict(list)
    soc_blocks = defaultdict(dict)
    dwell_blocks = defaultdict(dict)
    aggregate = defaultdict(list)

    for key, row in holdout.items():
        road, site, profile, soc, dwell = key

        soc_blocks[
            (road, site, profile, dwell)
        ][soc] = row

        dwell_blocks[
            (road, site, profile, soc)
        ][dwell] = row

        aggregate[
            (profile, soc, dwell)
        ].append(row)

    require(
        len(soc_blocks) == 476
        and len(dwell_blocks) == 1428,
        'Group dimensions'
    )

    def add(
        group_type,
        road, site, profile,
        fixed_name, fixed_val,
        low, high, a, b, expected
    ):
        delta = n(b, FOCUS) - n(a, FOCUS)
        direct_delta = n(b, DIRECT) - n(a, DIRECT)

        violation = (
            delta < 0
            if expected == 'nondecreasing'
            else delta > 0
        )

        outcomes[group_type][
            'violations' if violation else 'passes'
        ] += 1

        outcomes[group_type][
            'positive' if delta > 0
            else 'negative' if delta < 0
            else 'zero'
        ] += 1

        comparisons.append({
            'factor': group_type,
            'road_mask_id': road,
            'site_mask_id': site,
            'profile': profile,
            'fixed_parameter': fixed_name,
            'fixed_value': fixed_val,
            'low_level': low,
            'high_level': high,
            'p50_completion_delta_high_minus_low': delta,
            'direct_nocharge_delta_high_minus_low': direct_delta,
            'expected_direction': expected,
            'direction_violation': int(violation),
            'events_per_holdout_cell': 512,
        })

    for (
        road, site, profile, dwell
    ), by_soc in sorted(soc_blocks.items()):

        require(
            set(by_soc) == set(SOC),
            'SOC grid incomplete'
        )

        for a, b in zip(SOC[:-1], SOC[1:]):
            add(
                'SOC', road, site, profile,
                'scene_dwell_min', dwell,
                a, b, by_soc[a], by_soc[b],
                'nondecreasing'
            )

        high_low_soc[profile].append(
            n(by_soc[0.5], FOCUS)
            - n(by_soc[0.1], FOCUS)
        )

    for (
        road, site, profile, soc
    ), by_dwell in sorted(dwell_blocks.items()):

        require(
            set(by_dwell) == set(DWELL),
            'Dwell grid incomplete'
        )

        add(
            'DWELL', road, site, profile,
            'initial_soc_fraction', soc,
            DWELL[0], DWELL[1],
            by_dwell[DWELL[0]],
            by_dwell[DWELL[1]],
            'nonincreasing'
        )

        dwell_deltas[profile].append(
            n(by_dwell[DWELL[1]], FOCUS)
            - n(by_dwell[DWELL[0]], FOCUS)
        )

    require(
        len(comparisons) == 3808,
        'Comparison count'
    )

    for profile in ('scenario_M', 'scenario_H'):
        require(
            len(high_low_soc[profile]) == 238
            and statistics.median(
                high_low_soc[profile]
            ) == 510,
            'SOC replay'
        )

        require(
            len(dwell_deltas[profile]) == 714
            and statistics.median(
                dwell_deltas[profile]
            ) == 0,
            'Dwell replay'
        )

    report_rows = []

    for (
        profile, soc, dwell
    ), group in sorted(aggregate.items()):

        require(
            len(group) == 119,
            'Missing scenario mask'
        )

        def median(key):
            return statistics.median(
                n(r, key) for r in group
            )

        def mean(key):
            return statistics.mean(
                n(r, key) for r in group
            )

        p10 = 'one_15min_session_p10_completion'
        p50 = 'one_15min_session_p50_completion'
        p90 = 'one_15min_session_p90_completion'

        report_rows.append({
            'profile': profile,
            'initial_soc_fraction': soc,
            'scene_dwell_min': dwell,
            'paired_masks': len(group),
            'holdout_events_per_mask': 512,
            'median_direct_nocharge': median(DIRECT),
            'median_one_15min_p10': median(p10),
            'median_one_15min_p50': median(p50),
            'median_one_15min_p90': median(p90),
            'median_direct_or_p50': median(FOCUS),
            'mean_direct_or_p50': f'{mean(FOCUS):.6f}',
            'mean_quantile_p90_minus_p10': (
                f'{statistics.mean(n(r,p90)-n(r,p10) for r in group):.6f}'
            ),
            'not_independent_mask_draws': 'YES',
        })

    require(
        len(report_rows) == 24,
        'Aggregate grid'
    )

    ps = once(
        PAIRS,
        csv_bytes(comparisons)
    )

    ss = once(
        SUMMARY,
        csv_bytes(report_rows)
    )

    scripts = []

    for pattern in (
        'stage18r*.py',
        'stage18s*.py'
    ):
        for p in sorted(
            (ROOT / 'src/simulation').glob(pattern)
        ):
            scripts.append({
                'path': str(p.relative_to(ROOT)),
                'sha256': sha(p)
            })

    audit = {
        'stage': '0.18AG',
        'status':
            'SEATTLE_2856_SPLIT_QUANTILE_CELLS_AND_3808_MATCHED_SOC_DWELL_CONTRASTS_AUDITED',
        'stage18ab_sha256': sha(AB),
        'stage18af_sha256': sha(AF),
        'source18r_csv_sha256': sha(src),
        'source18r_rows': len(rows),
        'unique_scenario_energy_cells': 2856,
        'holdout_rows': 2856,
        'holdout_mask_pairs': 119,
        'soc_level_count': 6,
        'dwell_levels': DWELL,
        'matched_comparisons': len(comparisons),
        'comparison_direction_stats': {
            k: dict(v)
            for k, v in sorted(outcomes.items())
        },
        'soc_high_minus_low_replay': {
            k: {
                'n': len(v),
                'median': statistics.median(v),
                'min': min(v),
                'max': max(v)
            }
            for k, v in sorted(high_low_soc.items())
        },
        'dwell_high_minus_low_replay': {
            k: {
                'n': len(v),
                'median': statistics.median(v),
                'min': min(v),
                'max': max(v)
            }
            for k, v in sorted(dwell_deltas.items())
        },
        'energy_efficiency_tested': [0.9],
        'efficiency_robustness_test_performed': False,
        'simulation_engine_candidates': scripts,
        'paired_csv': str(PAIRS.relative_to(ROOT)),
        'paired_sha256': sha(PAIRS),
        'envelope_csv': str(SUMMARY.relative_to(ROOT)),
        'envelope_sha256': sha(SUMMARY),
        'limitations': {
            'all_masks_statistically_independent': False,
            'p10_p90_interval_is_confidence_interval': False,
            'new_charging_experiment_run': False,
            'operational_charger_verified': False,
            'real_emergency_EV_completion_observed': False,
            'previous_results_modified': False,
            'manuscript_modified': False
        }
    }

    ast = once(
        AUDIT,
        (
            json.dumps(
                audit,
                ensure_ascii=False,
                sort_keys=True,
                indent=2
            ) + '\n'
        ).encode('utf-8')
    )

    for factor in ('SOC', 'DWELL'):
        print(
            'MONOTONICITY_DESCRIPTIVE:',
            factor,
            'PAIRS:',
            sum(outcomes[factor].values()) // 2,
            'PASS:',
            outcomes[factor]['passes'],
            'VIOLATIONS:',
            outcomes[factor]['violations'],
            'DELTA_POS_ZERO_NEG:',
            outcomes[factor]['positive'],
            outcomes[factor]['zero'],
            outcomes[factor]['negative'],
            flush=True
        )

    print(
        'SOC_EXTREMES_M_AND_H_MEDIAN_DELTA: 510 510',
        flush=True
    )

    print(
        'DWELL_EXTREMES_M_AND_H_MEDIAN_DELTA: 0 0',
        flush=True
    )

    for x in scripts:
        print(
            'ENGINE_CANDIDATE:',
            x['path'],
            'SHA256:',
            x['sha256'],
            flush=True
        )

    print(
        'EFFICIENCY_SENSITIVITY_ACTUALLY_TESTED:',
        'NO (ONLY 0.90)',
        flush=True
    )

    print(
        '========== FINAL 0.18AG ==========',
        flush=True
    )

    print(
        'STATUS:',
        audit['status'],
        flush=True
    )

    print(
        'PAIRWISE_CSV_STATUS:',
        ps,
        'SHA256:',
        sha(PAIRS),
        flush=True
    )

    print(
        'ENVELOPE_CSV_STATUS:',
        ss,
        'SHA256:',
        sha(SUMMARY),
        flush=True
    )

    print(
        'AUDIT_STATUS:',
        ast,
        'SHA256:',
        sha(AUDIT),
        flush=True
    )

    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========', flush=True)


if __name__ == '__main__':
    main()
