#!/usr/bin/env python3
"""FromNCharge 0.18AI: controlled eta 0.80/0.90/0.95 engine replay.

The original Stage18R engine remains unchanged.
Every variant writes to separate stage18ai files.
"""
import ast
import csv
import hashlib
import io
import json
import math
import os
import statistics
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'
ENGINE = ROOT / 'src/simulation/stage18r_seattle_measured_window_completion.py'

AB = T / 'stage18ab_four_city_comparability_audit.json'
AH = T / 'stage18ah_efficiency_engine_preflight.json'

RESULT = T / 'stage18ai_seattle_eta_holdout_contrasts.csv'
AUDIT = T / 'stage18ai_seattle_eta_sensitivity_audit.json'

ORIGINAL_ENGINE_SHA = (
    'fdd4ef1b8a661f5b0cf900f11a81d836e80fa5d7707198c1e9f41d6dae9b0021'
)

# The exact historical reference is replayed first.
ETAS = (90, 80, 95)

OUTPUT_NAMES = {
    'SESS': 'epfl_session_median_15min_energy.csv',
    'GEO': 'seattle_dc_to_station_directed_returns.csv',
    'SUMMARY': 'seattle_measured_window_completion_summary.csv',
    'AUDIT': 'engine_audit.json',
}

PRIMARY = (
    'one_15min_session_p10_completion',
    'one_15min_session_p50_completion',
    'one_15min_session_p90_completion',
    'direct_or_one_15min_p50_completion'
)

STATIC = (
    'events',
    'dc_topology_opportunities',
    'reserve_safe_dc_arrivals',
    'return_leg_reachable_with_capacity',
    'dc_stops_requiring_charge',
    'dc_stops_not_requiring_charge',
    'direct_nocharge_reserve_safe',
    'needed_battery_kwh_median_given_charge_required',
    'accepted_measured_epfl_sessions',
    'charger_live_compatibility_observed',
    'real_emergency_ev_mission_observed'
)

KEY = (
    'road_mask_id',
    'site_mask_id',
    'profile',
    'initial_soc_fraction',
    'scene_dwell_min',
    'temporal_split'
)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(
            lambda: stream.read(1048576), b''
        ):
            h.update(block)
    return h.hexdigest()


def immutable(path, payload):
    if path.exists():
        require(
            path.read_bytes() == payload,
            'REFUSING_NONIDENTICAL_OVERWRITE: ' + str(path)
        )
        return 'IDENTICAL_REUSED'

    temporary = path.with_name(path.name + '.tmp')
    temporary.write_bytes(payload)
    os.replace(temporary, path)
    return 'CREATED'


def read_csv(path, expected_rows=None):
    with path.open(
        encoding='utf-8-sig',
        newline=''
    ) as source:
        reader = csv.DictReader(source)
        columns = reader.fieldnames or []

        require(
            columns and len(columns) == len(set(columns)),
            'BAD_CSV_HEADER: ' + str(path)
        )

        rows = list(reader)

    require(
        all(
            None not in row
            and None not in row.values()
            for row in rows
        ),
        'BAD_CSV_RECORD: ' + str(path)
    )

    if expected_rows is not None:
        require(
            len(rows) == expected_rows,
            'UNEXPECTED_CSV_ROWS: '
            + str(path)
            + ' count=' + str(len(rows))
        )

    return rows


def destinations(eta):
    tag = f'eta{eta:03d}'

    return {
        name: T / f'stage18ai_{tag}_{filename}'
        for name, filename in OUTPUT_NAMES.items()
    }


def prepare_engine_copy(source, eta, output_paths):
    """Apply only verified, narrowly scoped source substitutions."""

    tree = ast.parse(source)

    assignments = {
        node.targets[0].id: node
        for node in tree.body
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
    }

    for name in ('ETA',) + tuple(OUTPUT_NAMES):
        require(
            name in assignments,
            'ORIGINAL_ENGINE_SCHEMA_CHANGED: ' + name
        )

    eta_value = assignments['ETA'].value

    require(
        isinstance(eta_value, ast.Constant)
        and eta_value.value == 0.90,
        'ORIGINAL_ETA_CONSTANT_CHANGED'
    )

    lines = source.splitlines(keepends=True)

    eta_line = assignments['ETA'].lineno - 1

    require(
        lines[eta_line].strip() == 'ETA = 0.90',
        'ORIGINAL_ETA_LINE_CHANGED'
    )

    lines[eta_line] = lines[eta_line].replace(
        'ETA = 0.90',
        f'ETA = {eta / 100:.2f}'
    )

    for name in OUTPUT_NAMES:
        node = assignments[name]
        value = node.value

        require(
            isinstance(value, ast.BinOp)
            and isinstance(value.op, ast.Div)
            and isinstance(value.left, ast.Name)
            and value.left.id == 'T'
            and isinstance(value.right, ast.Constant)
            and isinstance(value.right.value, str),
            'UNEXPECTED_ENGINE_OUTPUT_EXPRESSION: ' + name
        )

        line_number = node.lineno - 1

        original = (
            f"{name} = T / '{value.right.value}'"
        )

        replacement = (
            f"{name} = T / '{output_paths[name].name}'"
        )

        require(
            lines[line_number].strip() == original,
            'ORIGINAL_OUTPUT_ASSIGNMENT_CHANGED: ' + name
        )

        lines[line_number] = lines[line_number].replace(
            original,
            replacement
        )

    modified = ''.join(lines)

    # The 0.17R2 source reference must retain its own
    # historical 90% assumption. This is a source-lineage
    # check, not the eta used by the new sensitivity run.
    historical_guard = (
        "float(r2['charging_efficiency_assumed']) != ETA"
    )

    require(
        modified.count(historical_guard) == 1,
        'HISTORICAL_REFERENCE_GUARD_CHANGED'
    )

    modified = modified.replace(
        historical_guard,
        "float(r2['charging_efficiency_assumed']) != 0.90"
    )

    if eta != 90:
        original_column = (
            'session_median_modelled_battery_kwh_eta90'
        )

        require(
            modified.count(original_column) >= 3,
            'ORIGINAL_EPFL_COLUMN_CONTRACT_CHANGED'
        )

        modified = modified.replace(
            original_column,
            f'session_median_modelled_battery_kwh_eta{eta}'
        )

        modified = modified.replace(
            'ETA90_KWH_P10_P50_P90',
            f'ETA{eta}_KWH_P10_P50_P90'
        )

        modified = modified.replace(
            'eta=0.90',
            f'eta={eta / 100:.2f}'
        )

    # Fail before execution if the generated Python is invalid.
    ast.parse(modified)

    return modified.encode('utf-8')


def indexed(rows):
    output = {}

    for row in rows:
        key = tuple(row.get(k) for k in KEY)

        require(
            None not in key and key not in output,
            'DUPLICATE_SCENARIO_KEY: ' + repr(key)
        )

        output[key] = row

    return output


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18AI ==========',
        flush=True
    )

    require(__debug__, 'PYTHON_OPTIMIZATION_NOT_ALLOWED')

    require(
        sha(ENGINE) == ORIGINAL_ENGINE_SHA,
        'ORIGINAL_18R_ENGINE_SHA256_MISMATCH'
    )

    ab = json.loads(
        AB.read_text(encoding='utf-8')
    )

    ah = json.loads(
        AH.read_text(encoding='utf-8')
    )

    require(
        ab['status']
        == 'FOUR_CITY_SOURCE_VERIFIED_NONPOOLABLE_OUTCOME_MATRIX_AUDITED',
        'STAGE18AB_INVALID'
    )

    require(
        ah['status']
        == 'SEATTLE_STAGE18R_EFFICIENCY_ENGINE_AND_UPSTREAM_SOURCE_INVENTORIED',
        'STAGE18AH_INVALID'
    )

    require(
        ah['engine_sha256'] == ORIGINAL_ENGINE_SHA
        and ah['18ab_audit_sha256'] == sha(AB),
        'STAGE18AH_LINEAGE_MISMATCH'
    )

    metadata = ab['verified_csvs']['seattle_energy_splits']
    reference = (ROOT / metadata['path']).resolve()

    require(
        reference.is_relative_to(ROOT.resolve())
        and reference.is_file()
        and sha(reference) == metadata['sha256'],
        'HISTORICAL_18R_SUMMARY_SHA256_MISMATCH'
    )

    original_source = ENGINE.read_text(
        encoding='utf-8'
    )

    paths = {
        eta: destinations(eta)
        for eta in ETAS
    }

    # Generate all controlled copies before starting.
    for eta in ETAS:
        target_paths = paths[eta]

        generated_source = prepare_engine_copy(
            original_source,
            eta,
            target_paths
        )

        script = (
            ROOT / 'src/simulation'
            / f'stage18ai_eta{eta:03d}_engine_copy.py'
        )

        existing = [
            str(path)
            for path in target_paths.values()
            if path.exists()
        ]

        require(
            len(existing) in (0, len(target_paths)),
            'PARTIAL_PREVIOUS_EXPERIMENT_OUTPUTS: '
            + repr(existing)
        )

        status = immutable(
            script,
            generated_source
        )

        print(
            'ENGINE_COPY_PREPARED:',
            eta,
            'SHA256:',
            sha(script),
            'STATUS:',
            status,
            flush=True
        )

    original_hashes = {
        str(path): sha(path)
        for path in (ENGINE, reference)
    }

    results = {}

    for eta in ETAS:
        script = (
            ROOT / 'src/simulation'
            / f'stage18ai_eta{eta:03d}_engine_copy.py'
        )

        targets = paths[eta]

        if all(
            path.is_file()
            for path in targets.values()
        ):
            print(
                'REUSING_COMPLETE_VARIANT:',
                eta,
                flush=True
            )

        else:
            print(
                '========== ENGINE REPLAY ETA:',
                eta,
                '==========',
                flush=True
            )

            process = subprocess.run(
                [
                    sys.executable,
                    '-u',
                    str(script)
                ],
                cwd=str(ROOT),
                check=False
            )

            require(
                process.returncode == 0,
                f'ENGINE_REPLAY_FAILED_ETA_{eta}_RC_{process.returncode}'
            )

        require(
            all(
                path.is_file()
                for path in targets.values()
            ),
            'INCOMPLETE_ENGINE_OUTPUTS_ETA_' + str(eta)
        )

        summary = read_csv(
            targets['SUMMARY'],
            8568
        )

        sessions = read_csv(
            targets['SESS'],
            447
        )

        read_csv(targets['GEO'])

        engine_audit = json.loads(
            targets['AUDIT'].read_text(encoding='utf-8')
        )

        require(
            engine_audit['status']
            == 'SEATTLE_EPFL_SESSION_WEIGHTED_15MIN_STOP_AND_DIRECTED_RETURN_AUDITED',
            'ENGINE_AUDIT_STATUS_CHANGED'
        )

        require(
            all(
                abs(
                    float(row['eta_battery_from_meter_ac_assumed'])
                    - eta / 100
                ) < 1e-12
                for row in summary
            ),
            'RECORDED_EFFICIENCY_MISMATCH'
        )

        if eta == 90:
            require(
                sha(targets['SUMMARY']) == sha(reference),
                'ETA90_EXACT_SUMMARY_REPLAY_FAILED'
            )

            historical_audit_path = (
                ROOT
                / ab['verified_audits']['sea_r']['path']
            )

            historical_audit = json.loads(
                historical_audit_path.read_text(
                    encoding='utf-8'
                )
            )

            original_sessions = (
                ROOT / historical_audit['epfl_session_csv']
            ).resolve()

            require(
                sha(targets['SESS'])
                == historical_audit['epfl_session_sha256']
                == sha(original_sessions),
                'ETA90_EXACT_EPFL_SESSION_REPLAY_FAILED'
            )

            print(
                'EXACT_ETA90_REFERENCE_REPLAY:',
                'VERIFIED',
                flush=True
            )

        results[eta] = {
            'rows': indexed(summary),
            'script_sha256': sha(script),
            'files_sha256': {
                name: sha(path)
                for name, path in targets.items()
            },
            'engine_status': engine_audit['status']
        }

        print(
            'ENGINE_REPLAY_COMPLETE:',
            eta,
            'SUMMARY_ROWS:',
            len(summary),
            'EPFL_SESSIONS:',
            len(sessions),
            flush=True
        )

    r80 = results[80]['rows']
    r90 = results[90]['rows']
    r95 = results[95]['rows']

    require(
        set(r80) == set(r90) == set(r95)
        and len(r90) == 8568,
        'SCENARIO_GRID_CHANGED_ACROSS_EFFICIENCIES'
    )

    contrast_rows = []
    counts = Counter()

    for key in sorted(r90):
        low = r80[key]
        reference_row = r90[key]
        high = r95[key]

        for field in STATIC:
            require(
                low[field]
                == reference_row[field]
                == high[field],
                'NONENERGY_PARAMETER_CHANGED: '
                + field + ' ' + repr(key)
            )

        for field in PRIMARY:
            a = int(low[field])
            b = int(reference_row[field])
            c = int(high[field])

            require(
                0 <= a <= b <= c
                <= int(reference_row['events']),
                'NONMONOTONIC_EFFICIENCY_RESPONSE: '
                + field + ' ' + repr(key)
            )

        # Report holdout contrasts only; train and all
        # are still checked above.
        if key[-1] != 'holdout':
            continue

        v80 = int(
            low['direct_or_one_15min_p50_completion']
        )

        v90 = int(
            reference_row[
                'direct_or_one_15min_p50_completion'
            ]
        )

        v95 = int(
            high['direct_or_one_15min_p50_completion']
        )

        counts['holdout_cells'] += 1
        counts['eta80_below90'] += int(v80 < v90)
        counts['eta95_above90'] += int(v95 > v90)

        contrast_rows.append({
            'road_mask_id': key[0],
            'site_mask_id': key[1],
            'profile': key[2],
            'initial_soc_fraction': key[3],
            'scene_dwell_min': key[4],
            'events': int(reference_row['events']),
            'p50_direct_or_charge_eta80': v80,
            'p50_direct_or_charge_eta90': v90,
            'p50_direct_or_charge_eta95': v95,
            'delta_80_minus90': v80 - v90,
            'delta_95_minus90': v95 - v90,
            'direct_nocharge_unchanged': int(
                reference_row['direct_nocharge_reserve_safe']
            ),
            'observed_emergency_ev_missions': 'NO'
        })

    require(
        len(contrast_rows) == 2856,
        'HOLDOUT_CELL_COUNT_CHANGED'
    )

    stream = io.StringIO(newline='')

    writer = csv.DictWriter(
        stream,
        fieldnames=list(contrast_rows[0]),
        lineterminator='\n'
    )

    writer.writeheader()
    writer.writerows(contrast_rows)

    output_status = immutable(
        RESULT,
        stream.getvalue().encode('utf-8')
    )

    delta80 = [
        row['delta_80_minus90']
        for row in contrast_rows
    ]

    delta95 = [
        row['delta_95_minus90']
        for row in contrast_rows
    ]

    audit = {
        'stage': '0.18AI',
        'status':
            'SEATTLE_ETA80_90_95_EXACT_REFERENCE_REPLAY_AND_2856_HOLDOUT_CONTRASTS_AUDITED',
        'original_18r_engine_sha256': sha(ENGINE),
        'source_18ab_audit_sha256': sha(AB),
        'source_18ah_audit_sha256': sha(AH),
        'historical_summary_sha256': sha(reference),
        'per_efficiency_engine_replays': {
            str(eta): {
                k: v
                for k, v in result.items()
                if k != 'rows'
            }
            for eta, result in results.items()
        },
        'holdout_cells': len(contrast_rows),
        'counts': dict(counts),
        'median_delta_80_minus90': statistics.median(delta80),
        'median_delta_95_minus90': statistics.median(delta95),
        'contrast_csv': str(RESULT.relative_to(ROOT)),
        'contrast_csv_sha256': sha(RESULT),
        'limitations': {
            'original_engine_replayed_with_separate_outputs': True,
            'operational_charger_efficiency_observed': False,
            'charging_dwell_auxiliary_load_modelled': False,
            'mask_conditions_independent_observations': False,
            'original_engine_modified': False,
            'previous_results_modified': False,
            'manuscript_modified': False
        }
    }

    audit_status = immutable(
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

    require(
        all(
            sha(Path(path)) == fingerprint
            for path, fingerprint in original_hashes.items()
        ),
        'ORIGINAL_FILES_CHANGED'
    )

    print(
        '\n========== FINAL STAGE 0.18AI ==========',
        flush=True
    )

    print(
        'STATUS:',
        audit['status'],
        flush=True
    )

    print(
        'ETA80_BELOW90_HOLDOUT_CELLS:',
        counts['eta80_below90']
    )

    print(
        'ETA95_ABOVE90_HOLDOUT_CELLS:',
        counts['eta95_above90']
    )

    print(
        'MEDIAN_DELTA80_MINUS90:',
        audit['median_delta_80_minus90']
    )

    print(
        'MEDIAN_DELTA95_MINUS90:',
        audit['median_delta_95_minus90']
    )

    print(
        'CONTRAST_CSV:',
        output_status,
        'SHA256:',
        sha(RESULT)
    )

    print(
        'AUDIT:',
        audit_status,
        'SHA256:',
        sha(AUDIT)
    )

    print('ORIGINAL_ENGINE_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========', flush=True)


if __name__ == '__main__':
    main()
