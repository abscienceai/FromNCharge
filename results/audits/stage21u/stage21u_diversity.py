from pathlib import Path
import ast
import hashlib
import subprocess
import sys

R = Path('/home/msoylu/alper/FromNCharge')
SRC = R / (
    'results/audits/stage21t/'
    'stage21t_randomized_benchmark.py'
)
OUT = R / (
    'results/audits/stage21u/'
    'stage21u_replay_with_site_signatures.py'
)

if not SRC.is_file():
    raise SystemExit('STOP_STAGE21T_SOURCE_MISSING')

original = SRC.read_bytes()
source_sha = hashlib.sha256(original).hexdigest()
s = original.decode('utf-8')

def change(old, new, label):
    global s
    count = s.count(old)
    if count != 1:
        raise SystemExit(
            f'STOP_{label}_ANCHOR_COUNT: {count}'
        )
    s = s.replace(old, new, 1)

old_path = "O = R / 'results/audits/stage21t'"
new_path = "O = R / 'results/audits/stage21u'"

if s.count(old_path) != 2:
    raise SystemExit(
        'STOP_OUTPUT_DIRECTORY_ANCHOR_COUNT: '
        + str(s.count(old_path))
    )

s = s.replace(old_path, new_path)

extra_fields = """
                'changed_station_sites':
                    int((choice != refsel).sum()),
                'site_signature_sha256':
                    hashlib.sha256(
                        np.asarray(
                            choice, dtype=np.int32
                        ).tobytes()
                    ).hexdigest()[:16],
                'train_gain_vector_sha256':
                    hashlib.sha256(
                        np.asarray(
                            totals(newtrain, choice),
                            dtype=np.int32
                        ).tobytes()
                    ).hexdigest()[:16],
                'holdout_gain_vector_sha256':
                    hashlib.sha256(
                        np.asarray(
                            test, dtype=np.int32
                        ).tobytes()
                    ).hexdigest()[:16],
                'holdout_loss_vector_sha256':
                    hashlib.sha256(
                        np.asarray(
                            loss, dtype=np.int32
                        ).tobytes()
                    ).hexdigest()[:16],
"""

change(
    "                'slot_signature_sha256':",
    extra_fields + "                'slot_signature_sha256':",
    'SIGNATURE_FIELDS'
)

diversity_code = """
    def diversity(group):
        if not group:
            return {'candidate_count': 0}

        return {
            'candidate_count': len(group),
            'distinct_slot_assignments': len({
                x['slot_signature_sha256']
                for x in group
            }),
            'distinct_station_site_assignments': len({
                x['site_signature_sha256']
                for x in group
            }),
            'distinct_train_gain_vectors': len({
                x['train_gain_vector_sha256']
                for x in group
            }),
            'distinct_holdout_gain_vectors': len({
                x['holdout_gain_vector_sha256']
                for x in group
            }),
            'distinct_holdout_loss_vectors': len({
                x['holdout_loss_vector_sha256']
                for x in group
            }),
            'same_station_sites_as_standard': sum(
                x['changed_station_sites'] == 0
                for x in group
            ),
            'site_changes_min': min(
                x['changed_station_sites']
                for x in group
            ),
            'site_changes_median': float(
                np.median([
                    x['changed_station_sites']
                    for x in group
                ])
            ),
            'site_changes_max': max(
                x['changed_station_sites']
                for x in group
            )
        }

    summary['structural_diversity'] = {
        'equal_training_gain': diversity([
            x for x in results
            if x['stratum'] == 'equal_training_gain'
        ]),
        'near_training_gain': diversity([
            x for x in results
            if x['stratum'] == 'near_training_gain'
        ]),
        'all_accepted': diversity(results)
    }

    print(
        'SITE_ASSIGNMENT_DIVERSITY:',
        json.dumps(
            summary['structural_diversity'],
            ensure_ascii=False
        ),
        flush=True
    )

"""

change(
    "    print(\n        'BASELINE_REPLAY_PASS:',",
    diversity_code +
    "    print(\n        'BASELINE_REPLAY_PASS:',",
    'DIVERSITY_SUMMARY'
)

change(
    "'stage': '0.21T'",
    "'stage': '0.21U'",
    'STAGE_ID'
)

change(
    "'stage21t_randomized_assignment_benchmark_'",
    "'stage21u_site_assignment_diversity_'",
    'REPORT_NAME'
)

change(
    "'stage21t_randomized_assignment_candidates_'",
    "'stage21u_site_assignment_candidates_'",
    'CSV_NAME'
)

change(
    "print('STAGE21T_DONE')",
    "print('STAGE21U_DONE')",
    'COMPLETION'
)

ast.parse(s)
compile(s, str(OUT), 'exec')

if OUT.exists():
    if OUT.read_text(encoding='utf-8') != s:
        raise SystemExit('STOP_EXISTING_SCRIPT_CONFLICT')
else:
    OUT.write_text(s, encoding='utf-8')

print('STAGE21U_REPLAY_PREPARED: PASS', flush=True)
print('STAGE21T_SOURCE_SHA256:', source_sha, flush=True)

run = subprocess.run(
    [sys.executable, str(OUT)],
    cwd=str(R)
)

if run.returncode:
    raise SystemExit(
        'STOP_STAGE21U_REPLAY_FAILED'
    )

if hashlib.sha256(
    SRC.read_bytes()
).hexdigest() != source_sha:
    raise SystemExit(
        'STOP_STAGE21T_SOURCE_CHANGED'
    )

print('STAGE21U_SOURCE_INTEGRITY: PASS')
