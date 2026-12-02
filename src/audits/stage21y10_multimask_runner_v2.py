from pathlib import Path
from datetime import datetime, timezone
from collections import Counter
import argparse
import ast
import hashlib
import json
import re
import subprocess
import sys
import numpy as np

R = Path('/home/msoylu/alper/FromNCharge')
O = R / 'results/audits/stage21y'
H = R / 'results/audits/stage21h/stage21h_raca_pilot.py'
X = R / 'results/audits/stage21x/stage21x_soc_reserve.py'
E = R / 'src/simulation/stage16d_equal164_singlemask.py'
S = R / 'results/tables/stage16d_london_equal164_charge_mission_scenarios.csv'
STOP = 'STAGE21Y10_CAPTURED'


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1024*1024), b''):
            h.update(chunk)
    return h.hexdigest()


def source_check():
    preflights = sorted(
        O.glob('stage21y9_multimask_preflight_*.json')
    )
    if not preflights:
        raise RuntimeError('MISSING_STAGE21Y9_PREFLIGHT')

    p = preflights[-1]
    data = json.loads(p.read_text(encoding='utf-8'))

    if (
        data.get('status') != 'PASS'
        or len(data.get('planned_conditions', [])) != 24
    ):
        raise RuntimeError('PREFLIGHT_NOT_PASS')

    source_files = {
        'stage21h': H,
        'stage21x': X,
        'stage16d': E,
        'scenarios': S
    }

    hashes = {
        k: sha(v)
        for k, v in source_files.items()
    }

    if hashes != data.get('source_sha256'):
        raise RuntimeError(
            'SOURCE_HASH_CHANGED_SINCE_PREFLIGHT'
        )

    plan = data['planned_conditions']

    keys = {
        (x['mask_id'], int(x['site_replicate']))
        for x in plan
    }

    if len(keys) != 12 or len(plan) != 24:
        raise RuntimeError('INVALID_PLAN_PAIRS')

    for mask, rep in keys:
        pairs = [
            x for x in plan
            if x['mask_id'] == mask
            and int(x['site_replicate']) == rep
        ]

        if sorted(
            float(x['initial_soc']) for x in pairs
        ) != [.17, .18]:
            raise RuntimeError('SOC_PLAN_INVALID')

        if any(
            x['reserve_policy'] != 'reserve_at_every_leg'
            or x['vehicle_profile'] != 'scenario_M'
            or float(x['site_loss']) != .9
            or int(x['ports']) != 1
            for x in pairs
        ):
            raise RuntimeError('FIXED_CONFIG_INVALID')

    return data, hashes, p


def replace_exact(text, pattern, replacement, tag):
    result, count = re.subn(
        pattern,
        lambda _: replacement,
        text,
        flags=re.M
    )

    if count != 1:
        raise RuntimeError(
            'SHADOW_PATCH_FAILED_' + tag + ': ' + str(count)
        )

    return result


def run_worker(mask, rep, case_dir):
    pre, hashes, _ = source_check()

    allowed = {
        (z['mask_id'], int(z['site_replicate']))
        for z in pre['planned_conditions']
    }

    if (mask, rep) not in allowed:
        raise RuntimeError('CASE_NOT_IN_PREDECLARED_PLAN')

    case_dir = Path(case_dir).resolve()

    if not case_dir.is_relative_to(O.resolve()):
        raise RuntimeError('UNSAFE_OUTPUT_DIR')

    case_dir.mkdir(parents=True, exist_ok=False)

    h_text = H.read_text(encoding='utf-8')

    h_text = replace_exact(
        h_text,
        r"^MASK = 'corridor_q75__equal164__rep00'[ \t]*$",
        f'MASK = {mask!r}',
        'MASK'
    )

    h_text = replace_exact(
        h_text,
        r'^REP = 1[ \t]*$',
        f'REP = {rep}',
        'REP'
    )

    fixed_reference_clause = "    or int(reference['refitted_charging_feasible'])\n       - int(reference['frozen_charging_feasible']) != 3\n    or int(stations['New Cross']['frozen_feasible']) != 11\n    or int(stations['New Cross']['refitted_feasible']) != 0\n"
    generic_reference_clause = "    or sum(int(v['frozen_feasible']) for v in stations.values())\n       != int(reference['frozen_charging_feasible'])\n    or sum(int(v['refitted_feasible']) for v in stations.values())\n       != int(reference['refitted_charging_feasible'])\n"
    if h_text.count(fixed_reference_clause) != 1:
        raise RuntimeError('UNEXPECTED_STAGE21H_REFERENCE_GATE')
    h_text = h_text.replace(
        fixed_reference_clause,
        generic_reference_clause,
        1
    )
    ast.parse(h_text, filename=str(H))
    shadow_h = case_dir / 'shadow_stage21h.py'
    shadow_h.write_text(h_text, encoding='utf-8')

    x_ast = ast.parse(
        X.read_text(encoding='utf-8'),
        filename=str(X)
    )

    counts = Counter()

    shadow_output = str(
        case_dir.relative_to(R)
    ).replace('\\', '/')

    new_output_literal = (
        f"O = R / {shadow_output!r}"
    )

    class Transform(ast.NodeTransformer):
        def __init__(self):
            self.in_record = False

        def visit_FunctionDef(self, node):
            old = self.in_record
            self.in_record = node.name == 'record'
            self.generic_visit(node)
            self.in_record = old
            return node

        def visit_Assign(self, node):
            self.generic_visit(node)

            if (
                len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
            ):
                name = node.targets[0].id

                replace = {
                    'SOC_VALUES': (.17, .18),
                    'LOSS_VALUES': (.9,),
                    'POLICIES': ('reserve_at_every_leg',)
                }

                if name in replace:
                    node.value = ast.parse(
                        repr(replace[name]),
                        mode='eval'
                    ).body
                    counts[name] += 1

                elif name == 'H' and not self.in_record:
                    node.value = ast.Call(
                        func=ast.Name(
                            id='Path',
                            ctx=ast.Load()
                        ),
                        args=[
                            ast.Constant(value=str(shadow_h))
                        ],
                        keywords=[]
                    )
                    counts['H'] += 1

                elif (
                    self.in_record
                    and name == 'mm'
                    and isinstance(node.value, ast.Call)
                    and isinstance(node.value.func, ast.Name)
                    and node.value.func.id == 'minimax'
                ):
                    counts['HOOK'] += 1

                    call = ast.Expr(
                        value=ast.Call(
                            func=ast.Name(
                                id='__capture',
                                ctx=ast.Load()
                            ),
                            args=[
                                ast.Call(
                                    func=ast.Name(
                                        id='locals',
                                        ctx=ast.Load()
                                    ),
                                    args=[],
                                    keywords=[]
                                )
                            ],
                            keywords=[]
                        )
                    )

                    return [
                        node,
                        ast.copy_location(call, node)
                    ]

            return node

        def visit_Constant(self, node):
            if (
                node.value ==
                "O = R / 'results/audits/stage21x'"
            ):
                counts['OUTPUT_STRING'] += 1

                return ast.copy_location(
                    ast.Constant(
                        value=new_output_literal
                    ),
                    node
                )

            return node

        def visit_Compare(self, node):
            self.generic_visit(node)

            if (
                len(node.ops) == 1
                and isinstance(node.ops[0], ast.NotEq)
                and isinstance(node.left, ast.Tuple)
                and [
                    x.id if isinstance(x, ast.Name) else None
                    for x in node.left.elts
                ] == [
                    'MASK', 'LOSS', 'REP',
                    'PORTS', 'PROFILE', 'SOC'
                ]
            ):
                node.comparators = [
                    ast.parse(
                        repr((
                            mask, .9, rep, 1,
                            'scenario_M', .15
                        )),
                        mode='eval'
                    ).body
                ]

                counts['PILOT_IDENTITY'] += 1

            if (
                self.in_record
                and len(node.ops) == 1
                and isinstance(node.ops[0], ast.Eq)
                and isinstance(node.left, ast.Call)
                and isinstance(node.left.func, ast.Name)
                and node.left.func.id == 'int'
                and len(node.left.args) == 1
                and isinstance(
                    node.left.args[0],
                    ast.Name
                )
                and node.left.args[0].id == 'rep'
                and len(node.comparators) == 1
                and isinstance(
                    node.comparators[0],
                    ast.Constant
                )
                and node.comparators[0].value == 1
            ):
                node.comparators = [
                    ast.Name(
                        id='REP',
                        ctx=ast.Load()
                    )
                ]

                counts['REPLICATE_FILTER'] += 1

            return node

    x_ast = Transform().visit(x_ast)
    ast.fix_missing_locations(x_ast)

    required = {
        'SOC_VALUES',
        'LOSS_VALUES',
        'POLICIES',
        'H',
        'HOOK',
        'OUTPUT_STRING',
        'PILOT_IDENTITY',
        'REPLICATE_FILTER'
    }

    if counts != Counter({
        k: 1 for k in required
    }):
        raise RuntimeError(
            'UNSAFE_ENGINE_TRANSFORM_COUNTS: '
            + repr(dict(counts))
        )

    rows = []

    def vec(g, s):
        out = np.zeros(
            len(s),
            dtype=np.int64
        )

        ok = np.flatnonzero(s >= 0)
        out[ok] = g[ok, s[ok]]

        return out

    def capture(v):
        if (
            float(v.get('loss', -1)) != .9
            or v.get('policy') != 'reserve_at_every_leg'
        ):
            return

        soc = round(float(v['soc']), 2)

        if soc not in (.17, .18):
            raise RuntimeError('UNEXPECTED_SOC')

        if any(x['soc'] == soc for x in rows):
            raise RuntimeError('DUPLICATE_CAPTURE')

        train = np.asarray(
            v['new_train'],
            dtype=np.int64
        )
        hold = np.asarray(
            v['new_hold'],
            dtype=np.int64
        )
        frozen_train = np.asarray(
            v['frozen_train'],
            dtype=np.int64
        )
        frozen_hold = np.asarray(
            v['frozen_hold'],
            dtype=np.int64
        )
        base = np.asarray(
            v['base'],
            dtype=np.int64
        )
        standard = np.asarray(
            v['standard'],
            dtype=int
        )
        idx = np.asarray(
            v['standard_indices'],
            dtype=int
        )
        slots = np.asarray(
            v['slots'],
            dtype=int
        )
        valid = np.asarray(
            v['valid'],
            dtype=bool
        )
        finish = np.asarray(
            v['finish'],
            dtype=float
        )

        mm = v['mm']
        mm_sites = np.asarray(
            mm['sites'],
            dtype=int
        )

        n, m = valid.shape

        if not (
            train.shape == hold.shape
            and train.shape[0] == n
            and finish.shape == valid.shape
            and slots.shape == (m,)
            and all(
                len(a) == n
                for a in (
                    frozen_train,
                    frozen_hold,
                    base,
                    standard,
                    idx,
                    mm_sites
                )
            )
        ):
            raise RuntimeError(
                'ENGINE_DIMENSION_MISMATCH'
            )

        chosen = np.flatnonzero(idx >= 0)

        if (
            np.any(
                ~valid[chosen, idx[chosen]]
            )
            or len(np.unique(idx[chosen])) != len(chosen)
            or np.any(
                standard[chosen] != slots[idx[chosen]]
            )
        ):
            raise RuntimeError(
                'INVALID_STANDARD_CAPACITY'
            )

        std_tr = vec(train, standard)
        std_ho = vec(hold, standard)

        mm_tr = vec(train, mm_sites)
        mm_ho = vec(hold, mm_sites)

        G = int(v['max_gain'])

        if (
            int(std_tr.sum()) != G
            or int(mm_tr.sum()) != int(mm['train_gain'])
        ):
            raise RuntimeError(
                'TRAIN_GAIN_INCONSISTENT'
            )

        if G - int(mm_tr.sum()) not in (0, 1, 2):
            raise RuntimeError(
                'TRAIN_GAIN_BUDGET_EXCEEDED'
            )

        std_train_loss = np.maximum(
            frozen_train - std_tr,
            0
        )

        mm_train_loss = np.maximum(
            frozen_train - mm_tr,
            0
        )

        std_delta = std_ho - frozen_hold
        mm_delta = mm_ho - frozen_hold

        cost = float(
            finish[chosen, idx[chosen]].sum()
        )

        cap_cost = cost + max(
            60.,
            .05 * abs(cost)
        )

        if (
            float(mm['train_cost'])
            > cap_cost + 1e-5
        ):
            raise RuntimeError(
                'MATCHED_COST_LIMIT_EXCEEDED'
            )

        record = {
            'mask_id': mask,
            'site_replicate': rep,
            'soc': soc,
            'standard_train_gain': int(
                std_tr.sum()
            ),
            'minimax_train_gain': int(
                mm_tr.sum()
            ),
            'standard_train_worst_loss': int(
                std_train_loss.max(initial=0)
            ),
            'minimax_train_worst_loss': int(
                mm_train_loss.max(initial=0)
            ),
            'standard_holdout_total': int(
                base.sum() + std_ho.sum()
            ),
            'minimax_holdout_total': int(
                base.sum() + mm_ho.sum()
            ),
            'frozen_holdout_total': int(
                base.sum() + frozen_hold.sum()
            ),
            'standard_holdout_worst_loss': int(
                np.maximum(
                    -std_delta, 0
                ).max(initial=0)
            ),
            'minimax_holdout_worst_loss': int(
                np.maximum(
                    -mm_delta, 0
                ).max(initial=0)
            ),
            'standard_holdout_gross_loss': int(
                np.maximum(
                    -std_delta, 0
                ).sum()
            ),
            'minimax_holdout_gross_loss': int(
                np.maximum(
                    -mm_delta, 0
                ).sum()
            ),
            'standard_holdout_gross_gain': int(
                np.maximum(
                    std_delta, 0
                ).sum()
            ),
            'minimax_holdout_gross_gain': int(
                np.maximum(
                    mm_delta, 0
                ).sum()
            ),
            'standard_training_cost': round(
                cost, 6
            ),
            'minimax_training_cost': round(
                float(mm['train_cost']), 6
            ),
            'changed_station_sites': int(
                np.count_nonzero(
                    standard != mm_sites
                )
            )
        }

        rows.append(record)

        print(
            'CAPTURE:',
            json.dumps(record, sort_keys=True),
            flush=True
        )

        if len(rows) == 2:
            raise SystemExit(STOP)

    env = {
        '__name__': '__main__',
        '__file__': str(X),
        '__capture': capture
    }

    try:
        exec(
            compile(x_ast, str(X), 'exec'),
            env
        )
    except SystemExit as e:
        if e.code != STOP:
            raise

    if (
        len(rows) != 2
        or sorted(
            x['soc'] for x in rows
        ) != [.17, .18]
    ):
        raise RuntimeError(
            'INCOMPLETE_CASE_CAPTURE'
        )

    if (
        mask, rep
    ) == (
        'corridor_q75__equal164__rep00', 1
    ):
        expected = {
            .17: (1614, 1619, 15, 0),
            .18: (2427, 2427, 19, 19)
        }

        for z in rows:
            observed = (
                z['standard_holdout_total'],
                z['minimax_holdout_total'],
                z['standard_holdout_worst_loss'],
                z['minimax_holdout_worst_loss']
            )

            if observed != expected[z['soc']]:
                raise RuntimeError(
                    'PREVIOUS_PILOT_RECONCILIATION_FAILURE'
                )

    _, after, _ = source_check()

    if hashes != after:
        raise RuntimeError(
            'SOURCE_CHANGED_DURING_CASE'
        )

    result = {
        'stage': '21Y-10',
        'status': 'PASS',
        'case': {
            'mask': mask,
            'replicate': rep
        },
        'rows': sorted(
            rows,
            key=lambda x: x['soc']
        ),
        'original_source_sha256': hashes,
        'shadow_h_sha256': sha(shadow_h),
        'engine_patch_counts': dict(counts),
        'holdout_used_for_policy_selection': False,
        'interpretation': (
            'Exploratory within-2025 multi-mask '
            'sensitivity, not independent incidents'
        )
    }

    with (
        case_dir / 'case_result.json'
    ).open('x', encoding='utf-8') as f:
        json.dump(result, f, indent=2)

    print(
        'CASE_PASS:',
        mask,
        rep,
        flush=True
    )


def run_driver(mode):
    pre, hashes, _ = source_check()

    pairs = sorted({
        (
            x['mask_id'],
            int(x['site_replicate'])
        )
        for x in pre['planned_conditions']
    })

    if mode == 'smoke':
        pairs = [
            ('corridor_q75__equal164__rep00', 1),
            ('corridor_q25__equal164__rep00', 2)
        ]

    stamp = datetime.now(timezone.utc).strftime(
        '%Y%m%dT%H%M%S%fZ'
    )

    run_dir = O / f'stage21y10_{mode}_{stamp}'
    run_dir.mkdir(parents=True, exist_ok=False)

    print(
        '========== STAGE21Y10',
        mode.upper(),
        '==========',
        flush=True
    )

    print(
        'CONDITIONS:',
        len(pairs)*2,
        flush=True
    )

    summaries = []

    for k, (mask, rep) in enumerate(pairs, 1):
        case_dir = run_dir / (
            f'{mask}_site{rep}'
        )

        log = run_dir / (
            f'case_{k:02d}.log'
        )

        print(
            f'RUNNING {k}/{len(pairs)}: '
            f'{mask} rep={rep}',
            flush=True
        )

        with log.open('x', encoding='utf-8') as f:
            status = subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).resolve()),
                    '--worker',
                    mask,
                    str(rep),
                    str(case_dir)
                ],
                cwd=str(R),
                stdout=f,
                stderr=subprocess.STDOUT,
                check=False
            )

        if status.returncode != 0:
            print(
                'CASE_FAILED:',
                mask,
                rep,
                'CODE:',
                status.returncode,
                flush=True
            )

            print(
                'LOG_TAIL:',
                log.read_text()[-7000:],
                flush=True
            )

            raise SystemExit(1)

        case = json.loads(
            (
                case_dir / 'case_result.json'
            ).read_text()
        )

        if case['status'] != 'PASS':
            raise RuntimeError(
                'WORKER_STATUS_NOT_PASS'
            )

        summaries.extend(case['rows'])

        for row in case['rows']:
            print(
                'RESULT:',
                json.dumps(
                    row,
                    sort_keys=True
                ),
                flush=True
            )

    result = {
        'stage': '21Y-10',
        'status': 'PASS',
        'mode': mode,
        'planned_pairs': len(pairs),
        'completed_rows': len(summaries),
        'rows': summaries,
        'source_sha256': hashes,
        'exploratory_soc_after_holdout_review': True,
        'same_holdout_incidents_across_masks': True,
        'not_1024_primary_grid': True
    }

    path = run_dir / 'summary.json'

    with path.open('x', encoding='utf-8') as f:
        json.dump(result, f, indent=2)

    print(
        '========== STAGE21Y10 FINAL ==========',
        flush=True
    )

    print(
        'STATUS: PASS',
        flush=True
    )

    print(
        'RESULT_ROWS:',
        len(summaries),
        flush=True
    )

    print(
        'REPORT:',
        path.relative_to(R),
        flush=True
    )

    print(
        'STAGE21Y10_DONE',
        flush=True
    )


if __name__ == '__main__':
    p = argparse.ArgumentParser()

    group = p.add_mutually_exclusive_group(
        required=True
    )

    group.add_argument(
        '--smoke',
        action='store_true'
    )

    group.add_argument(
        '--all',
        action='store_true'
    )

    group.add_argument(
        '--worker',
        nargs=3,
        metavar=(
            'MASK',
            'REP',
            'OUTPUT_DIR'
        )
    )

    args = p.parse_args()

    if args.worker:
        run_worker(
            args.worker[0],
            int(args.worker[1]),
            args.worker[2]
        )
    else:
        run_driver(
            'smoke' if args.smoke else 'all'
        )
