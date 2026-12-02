#!/usr/bin/env python3

"""
FromNCharge — 32-mask exact-training-gain MILP comparison.

Scientific design:
- 32 primary road masks
- One site-loss replicate per mask
- 90% charging-site loss
- One port per site
- Vehicle profile M
- Initial SOC = 0.15
- physical_nonnegative policy
- EPFL measured-energy source
- Exact preservation of standard training gain
- Six MILP alternatives per mask
- Holdout excluded from candidate selection

Only new audit outputs are written.
Original model sources and existing results are unchanged.
"""

from __future__ import annotations

import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:

    p = argparse.ArgumentParser()

    p.add_argument(
        '--trials',
        type=int,
        default=6
    )

    p.add_argument(
        '--time-limit',
        type=int,
        default=20
    )

    p.add_argument(
        '--limit-masks',
        type=int,
        default=32
    )

    a = p.parse_args()

    if not (
        1 <= a.trials <= 50
        and 1 <= a.time_limit <= 300
        and 1 <= a.limit_masks <= 32
    ):
        raise SystemExit(
            'STOP_INVALID_RUN_PARAMETERS'
        )

    R = Path(
        '/home/msoylu/alper/FromNCharge'
    )

    if not R.is_dir():
        raise SystemExit(
            'STOP_NOT_ON_VALIDATED_REMOTE_SERVER'
        )

    S = R / (
        'results/audits/stage21e/'
        'stage21e_scenario_risk_'
        '20261125T172032443962Z.csv'
    )

    EX = R / (
        'src/audits/'
        'stage21z_primary_export_32mask.py'
    )

    REF = R / (
        'src/audits/'
        'stage21z_matched_gain_reference_v2.py'
    )

    for path in (S, EX, REF):
        if not path.is_file():
            raise SystemExit(
                'STOP_REQUIRED_SOURCE_MISSING: '
                + str(path)
            )

    hashes = {
        str(path.relative_to(R)): sha(path)
        for path in (S, EX, REF)
    }

    with S.open(
        newline='',
        encoding='utf-8-sig'
    ) as f:
        data = list(csv.DictReader(f))

    if len(data) != 1024:
        raise SystemExit(
            'STOP_UNEXPECTED_PRIMARY_GRID_'
            + str(len(data))
        )

    selected = {}

    for r in data:

        if (
            abs(
                float(r['site_loss_fraction'])
                - 0.9
            ) < 1e-9
            and int(r['site_replicate']) == 1
            and int(r['ports_per_site']) == 1
            and r['vehicle_profile'] == 'scenario_M'
            and abs(
                float(r['starting_soc']) - 0.15
            ) < 1e-9
        ):

            name = r['mask_id']

            if name in selected:
                raise RuntimeError(
                    'DUPLICATE_SOURCE_CONFIGURATION_'
                    + name
                )

            selected[name] = r

    families = Counter(
        r['road_variant']
        for r in selected.values()
    )

    expected_families = {
        'corridor_q25': 8,
        'corridor_q50': 8,
        'corridor_q75': 8,
        'original101': 8
    }

    if (
        len(selected) != 32
        or families != expected_families
    ):
        raise SystemExit(
            'STOP_32_MASKS_OR_FAMILIES_NOT_CONFIRMED: '
            + str(families)
        )

    # Fixed lexical order; no selection based on holdout.
    masks = sorted(selected)[:a.limit_masks]

    sys.path.insert(
        0,
        str(R / 'src/audits')
    )

    import stage21z_matched_gain_reference_v2 as comparator

    timestamp = datetime.now(
        timezone.utc
    ).strftime(
        '%Y%m%dT%H%M%S%fZ'
    )

    out = (
        R
        / 'results/audits/stage21y'
        / ('stage21z_primary32_exactgain_' + timestamp)
    )

    out.mkdir(
        parents=True,
        exist_ok=False
    )

    report = []

    print(
        '========== PRIMARY 32-MASK MILP ==========',
        flush=True
    )

    print(
        'SELECTED_MASKS:', len(masks),
        'TRIALS_PER_MASK:', a.trials,
        flush=True
    )

    for index, mask in enumerate(masks):

        case = out / f'{mask}_site1'

        print(
            f'RUNNING {index + 1}/{len(masks)}:',
            mask,
            flush=True
        )

        cmd = [
            sys.executable,
            str(EX),
            '--worker',
            mask,
            '1',
            str(case)
        ]

        proc = subprocess.run(
            cmd,
            cwd=str(R),
            capture_output=True,
            text=True,
            check=False
        )

        log_path = out / (
            mask + '.export.log'
        )

        log_path.write_text(
            proc.stdout + '\n' + proc.stderr,
            encoding='utf-8'
        )

        if proc.returncode:

            print(
                'EXPORT_FAILED:',
                mask,
                'RETURN_CODE:',
                proc.returncode,
                flush=True
            )

            print(
                (proc.stdout + '\n' + proc.stderr)[-6000:],
                flush=True
            )

            raise SystemExit(1)

        inp = case / 'input.npz'

        meta_file = case / 'provenance.json'

        if (
            not inp.is_file()
            or not meta_file.is_file()
        ):
            raise RuntimeError(
                'STOP_EXPORT_OUTPUT_MISSING_'
                + mask
            )

        meta = json.loads(
            meta_file.read_text(
                encoding='utf-8'
            )
        )

        if (
            meta['status'] != 'PASS'
            or sha(inp) != meta['input_sha256']
        ):
            raise RuntimeError(
                'STOP_EXPORT_PROVENANCE_INVALID_'
                + mask
            )

        result = comparator.audit(
            inp,
            n_trials=a.trials,
            per_solve_seconds=a.time_limit,
            seed=20261128 + index
        )

        if (
            result['reference_training_gain']
            != int(meta['training_gain'])
            or result['baseline']['holdout_total']
            != int(meta['refitted_holdout'])
            or result['frozen_holdout_total']
            != int(meta['frozen_holdout'])
        ):
            raise RuntimeError(
                'STOP_BASELINE_RECONCILIATION_'
                + mask
            )

        if (
            result['baseline']['holdout_net_gain']
            != int(
                selected[mask]['net_gain_pairs']
            )
        ):
            raise RuntimeError(
                'STOP_RISK_CSV_NET_GAIN_MISMATCH_'
                + mask
            )

        if result[
            'holdout_used_in_candidate_selection'
        ]:
            raise RuntimeError(
                'STOP_HOLDOUT_LEAKAGE_FLAG'
            )

        result['mask_id'] = mask

        result['road_variant'] = (
            selected[mask]['road_variant']
        )

        result['original_source_sha256'] = hashes

        result_path = out / (
            mask + '.result.json'
        )

        result_path.write_text(
            json.dumps(
                result,
                indent=2,
                ensure_ascii=False
            ),
            encoding='utf-8'
        )

        report.append(result)

        print(
            'CASE_RESULT:',
            mask,
            'STATUS:', result['status'],
            'ALTERNATIVES:',
            result['alternative_maps'],
            'MIXED:',
            result['mixed_alternatives'],
            'EFFECT_PATTERNS:',
            result[
                'different_station_effect_patterns'
            ],
            'BASE_WORST:',
            result['baseline']['worst_loss'],
            'STOP:',
            result['stop_reason'],
            flush=True
        )

        for path in (S, EX, REF):

            original_key = str(
                path.relative_to(R)
            )

            if sha(path) != hashes[original_key]:
                raise RuntimeError(
                    'STOP_SOURCE_FILE_CHANGED_DURING_RUN'
                )

    n_alternatives = sum(
        x['alternative_maps']
        for x in report
    )

    total_mixed = sum(
        x['mixed_alternatives']
        for x in report
    )

    same_effect = sum(
        sum(
            alternative['outcome_digest']
            == result['baseline']['outcome_digest']
            for alternative in result['alternatives']
        )
        for result in report
    )

    higher_loss = sum(
        sum(
            alternative['worst_loss']
            > result['baseline']['worst_loss']
            for alternative in result['alternatives']
        )
        for result in report
    )

    lower_loss = sum(
        sum(
            alternative['worst_loss']
            < result['baseline']['worst_loss']
            for alternative in result['alternatives']
        )
        for result in report
    )

    baseline_mixed = sum(
        bool(x['baseline']['mixed'])
        for x in report
    )

    successful = (
        len(report) == a.limit_masks
        and all(
            x['status'] == 'PASS'
            and x['alternative_maps'] == a.trials
            for x in report
        )
    )

    status = (
        'PASS'
        if successful
        else 'REVIEW_REQUIRED'
    )

    summary = {
        'status': status,
        'design': (
            '32 primary masks, replicate 1, '
            '90% site loss, one port, M/15%, '
            'physical_nonnegative, EPFL'
        ),
        'masks_checked': len(report),
        'full_mask_set': len(report) == 32,
        'trials_per_mask_requested': a.trials,
        'masks_with_primary_mixed_result':
            baseline_mixed,
        'generated_alternative_maps':
            n_alternatives,
        'generated_alternatives_with_mixed_station_outcomes':
            total_mixed,
        'generated_alternatives_equal_to_baseline_vector':
            same_effect,
        'generated_alternatives_higher_worst_loss':
            higher_loss,
        'generated_alternatives_lower_worst_loss':
            lower_loss,
        'data_not_independent': True,
        'not_uniform_sampling': True,
        'does_not_prove_unavoidability': True,
        'posthoc_expansion': True,
        'source_sha256': hashes,
        'cases': [
            {
                'mask_id': x['mask_id'],
                'status': x['status'],
                'alternative_maps':
                    x['alternative_maps'],
                'baseline_mixed':
                    x['baseline']['mixed'],
                'baseline_worst':
                    x['baseline']['worst_loss'],
                'mixed_alternatives':
                    x['mixed_alternatives'],
                'effect_patterns':
                    x['different_station_effect_patterns'],
                'stop_reason':
                    x['stop_reason']
            }
            for x in report
        ]
    }

    summary_path = out / 'summary.json'

    summary_path.write_text(
        json.dumps(
            summary,
            indent=2,
            ensure_ascii=False
        ),
        encoding='utf-8'
    )

    print(
        '========== PRIMARY 32-MASK FINAL ==========',
        flush=True
    )

    for key in (
        'status',
        'masks_checked',
        'generated_alternative_maps',
        'masks_with_primary_mixed_result',
        'generated_alternatives_with_mixed_station_outcomes',
        'generated_alternatives_equal_to_baseline_vector',
        'generated_alternatives_higher_worst_loss',
        'generated_alternatives_lower_worst_loss'
    ):

        print(
            key.upper() + ':',
            summary[key],
            flush=True
        )

    print(
        'RESULT_DIR:',
        out.relative_to(R),
        flush=True
    )

    print(
        'ORIGINAL_SOURCES_MODIFIED: NO',
        flush=True
    )

    print(
        'STAGE21Z_PRIMARY32_DONE',
        flush=True
    )

    return 0 if status == 'PASS' else 2


if __name__ == '__main__':
    raise SystemExit(main())
