from pathlib import Path
from datetime import datetime, timezone
import csv
import hashlib
import json
import os
import subprocess
import sys

R = Path('/home/msoylu/alper/FromNCharge')
O = R / 'results/audits/stage21q'

CASE = R / (
    'results/audits/stage21p/'
    'stage21p_case.py'
)
PREVIOUS = R / (
    'results/audits/stage21p/'
    'stage21p_four_family_comparison_'
    '20261125T175700941104Z.csv'
)
NEW_CASE = O / 'stage21q_case.py'

MASKS = [
    'original101__equal164__rep00',
    'corridor_q25__equal164__rep00',
    'corridor_q50__equal164__rep00',
    'corridor_q75__equal164__rep00'
]

for p in (CASE, PREVIOUS):
    if not p.is_file():
        raise SystemExit('STOP_MISSING: ' + str(p))

def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()

protected = {
    str(p): sha(p)
    for p in (CASE, PREVIOUS)
}

s = CASE.read_text(encoding='utf-8')

def replace_once(a, b, label):
    global s
    if s.count(a) != 1:
        raise SystemExit('STOP_PATCH_' + label)
    s = s.replace(a, b, 1)

replace_once(
    'STAGE21P_MASK',
    'STAGE21Q_MASK',
    'MASK_ENV'
)

if s.count('results/audits/stage21p') != 2:
    raise SystemExit('STOP_CASE_OUTPUT_PATHS')

s = s.replace(
    'results/audits/stage21p',
    'results/audits/stage21q'
)

rep_patch = r"""
case_rep = os.environ.get('STAGE21Q_REP')

if case_rep not in ('2', '3'):
    raise SystemExit('STOP_REPLICATE_NOT_SUPPORTED')

rep_anchor = '\nREP = 1\n'

if ptext.count(rep_anchor) != 1:
    raise SystemExit('STOP_REPLICATE_SOURCE_ANCHOR')

ptext = ptext.replace(
    rep_anchor,
    '\nREP = ' + case_rep + '\n',
    1
)

"""

replace_once(
    'specific_expectations = (',
    rep_patch + 'specific_expectations = (',
    'REPLICATE_INJECTION'
)

replace_once(
    "'stage21p_crossmask_' + MASK + '_'",
    "'stage21q_raca_' + MASK + '_rep' "
    "+ str(REP) + '_'",
    'REPORT_NAME'
)

replace_once(
    "'stage': '0.21O'",
    "'stage': '0.21Q'",
    'STAGE_NAME'
)

replace_once(
    "print('STAGE21P_CASE_DONE')",
    "print('STAGE21Q_CASE_DONE')",
    'COMPLETION_MARKER'
)

compile(s, str(NEW_CASE), 'exec')

if NEW_CASE.is_file():
    if NEW_CASE.read_text(encoding='utf-8') != s:
        raise SystemExit('STOP_CASE_SCRIPT_CONFLICT')
else:
    NEW_CASE.write_text(s, encoding='utf-8')

with PREVIOUS.open(
    newline='', encoding='utf-8'
) as f:
    previous = list(csv.DictReader(f))

if (
    len(previous) != 4
    or {r['mask_id'] for r in previous} != set(MASKS)
):
    raise SystemExit('STOP_PREVIOUS_COVERAGE')

summaries = []

for r in previous:
    report_path = R / r['case_report']

    if not report_path.is_file():
        raise SystemExit('STOP_PRIOR_CASE_REPORT_MISSING')

    summaries.append({
        'mask': r['mask_id'],
        'site_replicate': 1,
        'source': 'Stage21P verified',
        'selected_lambda': float(
            r['selected_lambda']
        ),
        'standard_total': int(
            r['refit_total_feasible']
        ),
        'fixed_025_total': int(
            r['fixed_lambda_025_total_feasible']
        ),
        'selected_total': int(
            r['selected_total_feasible']
        ),
        'standard_worst_loss': int(
            r['refit_worst_station_loss']
        ),
        'fixed_025_worst_loss': int(
            r['fixed_lambda_025_worst_station_loss']
        ),
        'selected_worst_loss': int(
            r['selected_worst_station_loss']
        ),
        'standard_net_vs_frozen': int(
            r['refit_net_vs_frozen']
        ),
        'fixed_025_net_vs_frozen': int(
            r['fixed_lambda_025_net_vs_frozen']
        ),
        'case_report': r['case_report']
    })

print('=' * 72, flush=True)
print('FROMNCHARGE STAGE 0.21Q', flush=True)
print('CROSS-MASK SITE-SEED REPLICATION AUDIT', flush=True)
print('=' * 72, flush=True)
print('PREVIOUS_VERIFIED_CASES:', len(summaries), flush=True)

for rep in (2, 3):
    for mask in MASKS:
        print(
            '\nRUNNING:', mask,
            'SITE_REPLICATE:', rep,
            flush=True
        )

        expected_name = (
            f'stage21q_raca_{mask}_rep{rep}_*.json'
        )

        existing = list(O.glob(expected_name))

        if len(existing) > 1:
            raise SystemExit('STOP_AMBIGUOUS_CASE_REPORT')

        if len(existing) == 1:
            result_path = existing[0]
            print('REUSING_EXISTING_REPORT:', result_path.name)
        else:
            env = os.environ.copy()
            env['STAGE21Q_MASK'] = mask
            env['STAGE21Q_REP'] = str(rep)

            log = O / f'stage21q_{mask}_rep{rep}.log'

            with log.open(
                'w', encoding='utf-8'
            ) as out:
                proc = subprocess.run(
                    [sys.executable, str(NEW_CASE)],
                    cwd=str(R),
                    env=env,
                    stdout=out,
                    stderr=subprocess.STDOUT
                )

            if proc.returncode != 0:
                print('CASE_FAILED:', mask, rep)
                print(
                    '\n'.join(
                        log.read_text(
                            encoding='utf-8'
                        ).splitlines()[-35:]
                    )
                )
                raise SystemExit('STOP_CASE_FAILED')

            output_text = log.read_text(
                encoding='utf-8'
            )

            if 'STAGE21Q_CASE_DONE' not in output_text:
                raise SystemExit('STOP_CASE_NOT_COMPLETED')

            produced = list(O.glob(expected_name))

            if len(produced) != 1:
                raise SystemExit('STOP_NEW_REPORT_COUNT')

            result_path = produced[0]

        report = json.loads(
            result_path.read_text(encoding='utf-8')
        )

        if (
            report.get('status') != 'PASS'
            or report.get('stage') != '0.21Q'
            or report['pilot_case']['mask'] != mask
            or report['pilot_case']['site_replicate'] != rep
        ):
            raise SystemExit('STOP_CASE_IDENTITY')

        result = report['results']

        candidates = result[
            'all_lambda_assessment_exploratory'
        ]

        def get_candidate(lam):
            found = [
                x for x in candidates
                if float(x['lambda']) == lam
            ]
            if len(found) != 1:
                raise ValueError('LAMBDA_COUNT')
            return found[0]

        standard = get_candidate(0.0)
        fixed = get_candidate(0.25)

        selected_lambda = float(
            result['selected_lambda']
        )
        selected = get_candidate(selected_lambda)

        official = result['assessment'][
            'raca_validation_selected'
        ]

        if (
            int(selected['holdout_total_feasible'])
            != int(official['total_feasible'])
            or int(selected['holdout_worst_station_loss'])
            != int(official['worst_station_net_loss'])
        ):
            raise SystemExit('STOP_OFFICIAL_POLICY_RECONCILIATION')

        row = {
            'mask': mask,
            'site_replicate': rep,
            'source': 'Stage21Q new run',
            'selected_lambda': selected_lambda,
            'standard_total':
                int(standard['holdout_total_feasible']),
            'fixed_025_total':
                int(fixed['holdout_total_feasible']),
            'selected_total':
                int(selected['holdout_total_feasible']),
            'standard_worst_loss':
                int(standard['holdout_worst_station_loss']),
            'fixed_025_worst_loss':
                int(fixed['holdout_worst_station_loss']),
            'selected_worst_loss':
                int(selected['holdout_worst_station_loss']),
            'standard_net_vs_frozen':
                int(standard['holdout_net_vs_frozen']),
            'fixed_025_net_vs_frozen':
                int(fixed['holdout_net_vs_frozen']),
            'case_report': str(result_path.relative_to(R))
        }

        summaries.append(row)

        print(
            'REPLICATE_RESULT:',
            json.dumps(row, ensure_ascii=False),
            flush=True
        )

if len(summaries) != 12:
    raise SystemExit('STOP_BALANCED_GRID')

if len({
    (r['mask'], r['site_replicate'])
    for r in summaries
}) != 12:
    raise SystemExit('STOP_DUPLICATE_GRID_CASE')

risk_cases = [
    r for r in summaries
    if r['standard_worst_loss'] >= 5
]

fixed_improvements = [
    r for r in risk_cases
    if r['fixed_025_worst_loss']
       < r['standard_worst_loss']
]

official_improvements = [
    r for r in risk_cases
    if r['selected_worst_loss']
       < r['standard_worst_loss']
]

fixed_preservation = [
    r for r in summaries
    if r['fixed_025_total']
       >= r['standard_total'] - 5
]

fixed_pareto = [
    r for r in summaries
    if (
        r['fixed_025_total'] >= r['standard_total']
        and r['fixed_025_worst_loss']
            < r['standard_worst_loss']
    )
]

aggregate = {
    'total_configurations': 12,
    'standard_material_risk_cases': len(risk_cases),
    'fixed_025_reduced_risk_cases':
        len(fixed_improvements),
    'official_selected_reduced_risk_cases':
        len(official_improvements),
    'fixed_025_total_within_five_cases':
        len(fixed_preservation),
    'fixed_025_pareto_dominance_cases':
        len(fixed_pareto),
    'fixed_025_total_difference_sum':
        sum(
            r['fixed_025_total'] - r['standard_total']
            for r in summaries
        ),
    'fixed_025_worst_loss_difference_sum':
        sum(
            r['fixed_025_worst_loss']
            - r['standard_worst_loss']
            for r in summaries
        ),
}

for path, h in protected.items():
    if sha(Path(path)) != h:
        raise SystemExit('STOP_ORIGINAL_FILE_CHANGED')

stamp = datetime.now(
    timezone.utc
).strftime('%Y%m%dT%H%M%S%fZ')

report_path = O / (
    'stage21q_replication_summary_'
    + stamp + '.json'
)
csv_path = O / (
    'stage21q_replication_summary_'
    + stamp + '.csv'
)

with csv_path.open(
    'x', newline='', encoding='utf-8'
) as f:
    writer = csv.DictWriter(
        f, fieldnames=list(summaries[0])
    )
    writer.writeheader()
    writer.writerows(summaries)

with report_path.open(
    'x', encoding='utf-8'
) as f:
    json.dump({
        'stage': '0.21Q',
        'status': 'PASS',
        'scope': (
            'Internal sensitivity across four road '
            'families and three site-loss replicates. '
            'Fixed lambda 0.25 is post-hoc exploratory.'
        ),
        'preexisting_cases': 4,
        'new_cases': 8,
        'aggregate': aggregate,
        'cases': summaries,
        'protected_sources_unchanged': True
    }, f, indent=2, ensure_ascii=False)

print('\n[FINAL]', flush=True)
print(
    'AGGREGATE:',
    json.dumps(aggregate, ensure_ascii=False),
    flush=True
)
print('STATUS: PASS', flush=True)
print('ORIGINAL_SOURCES_MODIFIED: NO', flush=True)
print('CSV:', csv_path.relative_to(R), flush=True)
print('REPORT:', report_path.relative_to(R), flush=True)
print('STAGE21Q_DONE', flush=True)
