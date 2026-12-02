from pathlib import Path
from datetime import datetime, timezone
import csv
import hashlib
import json
import os
import subprocess
import sys

R = Path('/home/msoylu/alper/FromNCharge')
O = R / 'results/audits/stage21p'
SOURCE = R / (
    'results/audits/stage21o/'
    'stage21o_lambda_sensitivity.py'
)
H_SOURCE = R / (
    'results/audits/stage21h/'
    'stage21h_raca_pilot.py'
)
CASE_SCRIPT = O / 'stage21p_case.py'

MASKS = [
    'original101__equal164__rep00',
    'corridor_q25__equal164__rep00',
    'corridor_q50__equal164__rep00',
    'corridor_q75__equal164__rep00'
]

if not SOURCE.is_file() or not H_SOURCE.is_file():
    raise SystemExit('STOP_REQUIRED_SCRIPT_MISSING')

def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()

original_hashes = {
    str(p.relative_to(R)): sha(p)
    for p in (SOURCE, H_SOURCE)
}

text = SOURCE.read_text(encoding='utf-8')

anchor = "ptext = P.read_text(encoding='utf-8')"

insertion = '''
# Stage21P: parameterize the diagnostic case while
# retaining source, profile, SOC and solver checks.
case_mask = os.environ.get('STAGE21P_MASK')

if not case_mask:
    raise SystemExit('STOP_MASK_NOT_SET')

original_mask = "MASK = 'corridor_q75__equal164__rep00'"
replacement_mask = 'MASK = ' + repr(case_mask)

if ptext.count(original_mask) != 1:
    raise SystemExit('STOP_SHADOW_MASK_ANCHOR')

ptext = ptext.replace(
    original_mask, replacement_mask, 1
)

specific_expectations = (
    "    or int(reference['refitted_charging_feasible'])\\\\n"
    "       - int(reference['frozen_charging_feasible']) != 3\\\\n"
    "    or int(stations['New Cross']['frozen_feasible']) != 11\\\\n"
    "    or int(stations['New Cross']['refitted_feasible']) != 0\\\\n"
)

if ptext.count(specific_expectations) != 1:
    raise SystemExit('STOP_CASE_SPECIFIC_GUARD_ANCHOR')

ptext = ptext.replace(
    specific_expectations, '', 1
)
'''

# The inserted text itself must contain normal
# newline escape sequences inside Python strings.
insertion = insertion.replace('\\\\n"', '\\n"')

if text.count(anchor) != 1:
    raise SystemExit('STOP_STAGE21O_LAYOUT')

text = text.replace(
    anchor, anchor + '\n' + insertion, 1
)

if text.count('results/audits/stage21o') != 2:
    raise SystemExit('STOP_OUTPUT_PATH_LAYOUT')

text = text.replace(
    'results/audits/stage21o',
    'results/audits/stage21p'
)

old_name = "'stage21o_lambda_sensitivity_'"
new_name = "'stage21p_crossmask_' + MASK + '_'"

if text.count(old_name) != 1:
    raise SystemExit('STOP_REPORT_NAME_LAYOUT')

text = text.replace(
    old_name, new_name, 1
)

if text.count("print('STAGE21O_DONE')") != 1:
    raise SystemExit('STOP_COMPLETION_MARKER')

text = text.replace(
    "print('STAGE21O_DONE')",
    "print('STAGE21P_CASE_DONE')",
    1
)

compile(text, str(CASE_SCRIPT), 'exec')

if CASE_SCRIPT.exists():
    existing = CASE_SCRIPT.read_text(encoding='utf-8')
    if existing != text:
        raise SystemExit('STOP_CASE_SCRIPT_CONFLICT')
else:
    CASE_SCRIPT.write_text(text, encoding='utf-8')

print('=' * 72, flush=True)
print('FROMNCHARGE STAGE 0.21P', flush=True)
print('FOUR-ROAD-FAMILY RACA SENSITIVITY', flush=True)
print('=' * 72, flush=True)

summaries = []

for mask in MASKS:
    print('\nRUNNING_MASK:', mask, flush=True)

    prior = set(O.glob(
        'stage21p_crossmask_' + mask + '_*.json'
    ))

    env = os.environ.copy()
    env['STAGE21P_MASK'] = mask

    proc = subprocess.run(
        [sys.executable, str(CASE_SCRIPT)],
        cwd=str(R),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True
    )

    log = O / (
        'stage21p_' + mask + '.log'
    )
    log.write_text(
        proc.stdout, encoding='utf-8'
    )

    if (
        proc.returncode != 0
        or 'STAGE21P_CASE_DONE' not in proc.stdout
    ):
        print('CASE_FAILED:', mask, flush=True)
        print(
            '\n'.join(proc.stdout.splitlines()[-35:]),
            flush=True
        )
        raise SystemExit('STOP_CASE_FAILED')

    produced = set(O.glob(
        'stage21p_crossmask_' + mask + '_*.json'
    )) - prior

    if len(produced) != 1:
        raise SystemExit('STOP_CASE_REPORT_COUNT')

    report_path = produced.pop()
    report = json.loads(
        report_path.read_text(encoding='utf-8')
    )

    if report.get('status') != 'PASS':
        raise SystemExit('STOP_CASE_STATUS')

    result = report['results']
    official = result['assessment'][
        'raca_validation_selected'
    ]
    refitted = result['assessment']['refit_jan_jun']

    candidates = result[
        'all_lambda_assessment_exploratory'
    ]

    zero = next(
        x for x in candidates
        if x['lambda'] == 0.0
    )

    fixed = next(
        x for x in candidates
        if x['lambda'] == 0.25
    )

    if (
        zero['holdout_total_feasible']
        != refitted['total_feasible']
        or zero['holdout_worst_station_loss']
        != refitted['worst_station_net_loss']
    ):
        raise SystemExit(
            'STOP_ZERO_LAMBDA_RECONCILIATION'
        )

    selection = result['selected_lambda']

    selected_row = next(
        x for x in candidates
        if x['lambda'] == selection
    )

    if (
        selected_row['holdout_total_feasible']
        != official['total_feasible']
        or selected_row['holdout_worst_station_loss']
        != official['worst_station_net_loss']
    ):
        raise SystemExit(
            'STOP_SELECTED_POLICY_RECONCILIATION'
        )

    summary = {
        'mask_id': mask,
        'selected_lambda': selection,
        'refit_total_feasible':
            zero['holdout_total_feasible'],
        'refit_net_vs_frozen':
            zero['holdout_net_vs_frozen'],
        'refit_worst_station_loss':
            zero['holdout_worst_station_loss'],
        'selected_total_feasible':
            selected_row['holdout_total_feasible'],
        'selected_worst_station_loss':
            selected_row['holdout_worst_station_loss'],
        'fixed_lambda_025_total_feasible':
            fixed['holdout_total_feasible'],
        'fixed_lambda_025_net_vs_frozen':
            fixed['holdout_net_vs_frozen'],
        'fixed_lambda_025_worst_station_loss':
            fixed['holdout_worst_station_loss'],
        'fixed_lambda_025_gross_station_loss':
            fixed['holdout_gross_station_loss'],
        'fixed_lambda_025_validation_gain':
            fixed['validation_gain'],
        'standard_validation_gain':
            zero['validation_gain'],
        'case_report':
            str(report_path.relative_to(R))
    }

    summaries.append(summary)

    print(
        'MASK_RESULT:',
        json.dumps(
            summary, ensure_ascii=False
        ),
        flush=True
    )

for relative, expected_hash in original_hashes.items():
    if sha(R / relative) != expected_hash:
        raise SystemExit(
            'STOP_ORIGINAL_SOURCE_CHANGED: ' + relative
        )

stamp = datetime.now(
    timezone.utc
).strftime('%Y%m%dT%H%M%S%fZ')

out = O / (
    'stage21p_four_family_comparison_'
    + stamp + '.json'
)

csv_out = O / (
    'stage21p_four_family_comparison_'
    + stamp + '.csv'
)

with csv_out.open(
    'x', newline='', encoding='utf-8'
) as f:
    writer = csv.DictWriter(
        f,
        fieldnames=list(summaries[0])
    )
    writer.writeheader()
    writer.writerows(summaries)

with out.open('x', encoding='utf-8') as f:
    json.dump({
        'stage': '0.21P',
        'status': 'PASS',
        'design': {
            'road_families': 4,
            'site_loss_fraction': 0.9,
            'site_replicate': 1,
            'ports_per_site': 1,
            'vehicle_profile': 'scenario_M',
            'initial_soc_fraction': 0.15,
            'selection_rule_changed': False,
            'fixed_lambda_025_role':
                'Exploratory sensitivity only',
            'independent_external_validation': False
        },
        'original_source_hashes': original_hashes,
        'comparison': summaries,
        'original_sources_modified': False
    }, f, indent=2, ensure_ascii=False)

print('\n[FINAL]')
print('STATUS: PASS')
print('ROAD_FAMILIES_COMPLETED:', len(summaries))
print('ORIGINAL_SOURCES_MODIFIED: NO')
print('COMPARISON:', csv_out.relative_to(R))
print('REPORT:', out.relative_to(R))
print('STAGE21P_DONE')
