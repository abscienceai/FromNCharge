from pathlib import Path
from datetime import datetime, timezone
from contextlib import redirect_stdout
import ast
import hashlib
import io
import json
import numpy as np
from scipy.optimize import milp, Bounds, LinearConstraint
from scipy.sparse import coo_matrix

R = Path('/home/msoylu/alper/FromNCharge')
X = R / 'results/audits/stage21x/stage21x_soc_reserve.py'
H = R / 'results/audits/stage21h/stage21h_raca_pilot.py'
O = R / 'results/audits/stage21y'

reports = sorted(O.glob('stage21y7_reserve_soc_*.json'))

if not reports:
    raise RuntimeError('STAGE21Y7_REPORT_MISSING')

Y7 = reports[-1]
STOP = 'STAGE21Y8_CAPTURED'

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

sources = (X, H, Y7)

if not all(p.is_file() for p in sources):
    raise RuntimeError('SOURCE_MISSING')

before = {
    str(p.relative_to(R)): sha(p)
    for p in sources
}

audit7 = json.loads(Y7.read_text(encoding='utf-8'))

if audit7.get('status') != 'PASS' or len(audit7['rows']) != 14:
    raise RuntimeError('STAGE21Y7_INVALID')

prior = {
    round(float(r['soc']), 2): r
    for r in audit7['rows']
    if r['policy'] == 'reserve_at_every_leg'
    and round(float(r['soc']), 2) in (.17, .18)
}

if set(prior) != {.17, .18}:
    raise RuntimeError('TARGET_ROWS_MISSING')

findings = {}

def capture(v):
    soc = round(float(v.get('soc', -1)), 2)

    if not (
        float(v.get('loss', -1)) == .9
        and v.get('policy') == 'reserve_at_every_leg'
        and soc in (.17, .18)
    ):
        return

    if soc in findings:
        raise RuntimeError('DUPLICATE_CAPTURE')

    required = (
        'valid', 'finish', 'slots', 'new_train',
        'new_hold', 'frozen_train', 'frozen_hold',
        'base', 'standard', 'standard_indices',
        'max_gain', 'mm'
    )

    if any(k not in v for k in required):
        raise RuntimeError('ENGINE_LOCALS_CHANGED')

    valid = np.asarray(v['valid'], bool)
    finish = np.asarray(v['finish'], float)
    slots = np.asarray(v['slots'], int)
    train = np.asarray(v['new_train'], int)
    hold = np.asarray(v['new_hold'], int)
    frozen = np.asarray(v['frozen_train'], int)
    frozen_h = np.asarray(v['frozen_hold'], int)
    base = np.asarray(v['base'], int)
    std_sites = np.asarray(v['standard'], int)
    std_idx = np.asarray(v['standard_indices'], int)

    n, m = valid.shape
    G = int(v['max_gain'])

    if not (
        finish.shape == valid.shape
        and slots.shape == (m,)
        and train.shape == hold.shape
        and train.shape[0] == n
        and len(frozen) == len(frozen_h)
        == len(base) == len(std_sites) == len(std_idx) == n
    ):
        raise RuntimeError('SHAPE_MISMATCH')

    used = np.flatnonzero(std_idx >= 0)

    if (
        len(set(std_idx[used])) != len(used)
        or np.any(~valid[used, std_idx[used]])
        or np.any(std_sites[used] != slots[std_idx[used]])
    ):
        raise RuntimeError('STANDARD_ASSIGNMENT_INVALID')

    std_cost = float(
        finish[used, std_idx[used]].sum()
    )

    cost_limit = std_cost + max(
        60.0, .05 * abs(std_cost)
    )

    ref = prior[soc]

    if (
        G != int(ref['standard_train_gain'])
        or int(v['mm']['train_gain'])
        != int(ref['minimax_train_gain'])
        or int(v['mm']['train_worst_loss'])
        != int(ref['minimax_train_worst_loss'])
    ):
        raise RuntimeError('STAGE21Y7_RECONCILIATION_FAILED')

    def solve(cap, objective, min_gain=None,
              enforce_cost=False):

        eligible = (
            valid
            & (train[:, slots] > 0)
            & (train[:, slots] >= frozen[:, None] - cap)
        )

        sr, sc = np.nonzero(eligible)
        count = len(sr)

        if count == 0:
            return {
                'cap': cap,
                'status': 'NO_ELIGIBLE_EDGES'
            }

        gain = train[sr, slots[sc]].astype(float)
        cost = finish[sr, sc].astype(float)

        if not np.all(np.isfinite(cost)):
            raise RuntimeError('NONFINITE_COST')

        row_ids = [sr, n + sc]
        col_ids = [
            np.arange(count),
            np.arange(count)
        ]
        coeffs = [
            np.ones(count),
            np.ones(count)
        ]

        lower = list(
            (frozen > cap).astype(float)
        ) + [0.0] * m

        upper = [1.0] * (n + m)
        dimension = n + m

        if min_gain is not None:
            row_ids.append(np.full(count, dimension))
            col_ids.append(np.arange(count))
            coeffs.append(gain)

            lower.append(float(min_gain))
            upper.append(np.inf)
            dimension += 1

        if enforce_cost:
            row_ids.append(np.full(count, dimension))
            col_ids.append(np.arange(count))
            coeffs.append(cost)

            lower.append(-np.inf)
            upper.append(cost_limit)
            dimension += 1

        A = coo_matrix(
            (
                np.concatenate(coeffs),
                (
                    np.concatenate(row_ids),
                    np.concatenate(col_ids)
                )
            ),
            shape=(dimension, count)
        ).tocsr()

        objective_vector = (
            -gain if objective == 'max_gain'
            else cost
        )

        solution = milp(
            c=objective_vector,
            integrality=np.ones(count, int),
            bounds=Bounds(
                np.zeros(count),
                np.ones(count)
            ),
            constraints=LinearConstraint(
                A,
                np.asarray(lower, float),
                np.asarray(upper, float)
            ),
            options={
                'time_limit': 120.0,
                'mip_rel_gap': 0.0
            }
        )

        result = {
            'soc': soc,
            'cap': cap,
            'objective': objective,
            'eligible_edges': count,
            'solver_status': int(solution.status),
            'proven_optimal': bool(
                solution.status == 0
            ),
            'proven_infeasible': bool(
                solution.status == 2
            ),
            'message': str(solution.message)
        }

        if solution.status != 0 or solution.x is None:
            return result

        if np.any(
            abs(solution.x - np.rint(solution.x)) > 1e-5
        ):
            raise RuntimeError('NONINTEGRAL_SOLUTION')

        selected = np.flatnonzero(
            np.rint(solution.x)
        )

        rr = sr[selected]
        cc = sc[selected]
        sites = slots[cc]

        if (
            len(set(rr)) != len(rr)
            or len(set(cc)) != len(cc)
        ):
            raise RuntimeError('CAPACITY_VIOLATION')

        tr = np.zeros(n, int)
        ho = np.zeros(n, int)

        tr[rr] = train[rr, sites]
        ho[rr] = hold[rr, sites]

        actual_gain = int(tr.sum())
        actual_cost = float(cost[selected].sum())

        train_loss = np.maximum(
            frozen - tr, 0
        )
        hold_delta = ho - frozen_h

        if (
            train_loss.max(initial=0) > cap
            or (
                min_gain is not None
                and actual_gain < min_gain
            )
            or (
                enforce_cost
                and actual_cost > cost_limit + 1e-5
            )
        ):
            raise RuntimeError('SOLUTION_VALIDATION_FAILED')

        result.update({
            'training_gain': actual_gain,
            'training_cost': round(actual_cost, 6),
            'training_worst_loss': int(
                train_loss.max(initial=0)
            ),
            'holdout_total': int(
                base.sum() + ho.sum()
            ),
            'holdout_worst_loss': int(
                np.maximum(
                    -hold_delta, 0
                ).max(initial=0)
            ),
            'holdout_gross_loss': int(
                np.maximum(-hold_delta, 0).sum()
            ),
            'assigned_slots': len(selected)
        })

        return result

    if soc == .17:
        maximum = solve(
            cap=0,
            objective='max_gain'
        )

        if maximum.get('proven_optimal'):
            minimum_cost = solve(
                cap=0,
                objective='min_cost',
                min_gain=maximum['training_gain'],
                enforce_cost=True
            )
        else:
            minimum_cost = {
                'status': 'NOT_RUN_MAXIMUM_UNCERTIFIED'
            }

        findings['soc17'] = {
            'standard_gain': G,
            'standard_cost': std_cost,
            'cost_limit': cost_limit,
            'maximum_at_cap0': maximum,
            'min_cost_at_maximum': minimum_cost
        }

    else:
        maximum = solve(
            cap=83,
            objective='max_gain'
        )

        findings['soc18'] = {
            'standard_gain': G,
            'required_gain': G - 2,
            'unrestricted_max_at_cap83': maximum
        }

    if len(findings) == 2:
        raise SystemExit(STOP)


tree = ast.parse(
    X.read_text(encoding='utf-8'),
    filename=str(X)
)

overrides = {
    'SOC_VALUES': (.17, .18),
    'LOSS_VALUES': (.9,),
    'POLICIES': ('reserve_at_every_leg',)
}

changed = set()

for node in tree.body:
    if (
        isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
    ):
        name = node.targets[0].id

        if name in overrides:
            node.value = ast.parse(
                repr(overrides[name]),
                mode='eval'
            ).body
            changed.add(name)

if changed != set(overrides):
    raise RuntimeError('ENGINE_GRID_LAYOUT_CHANGED')

class Hook(ast.NodeTransformer):
    def __init__(self):
        self.inside = False
        self.matches = 0

    def visit_FunctionDef(self, node):
        old = self.inside
        self.inside = node.name == 'record'
        self.generic_visit(node)
        self.inside = old
        return node

    def visit_Assign(self, node):
        self.generic_visit(node)

        if (
            self.inside
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == 'mm'
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Name)
            and node.value.func.id == 'minimax'
        ):
            self.matches += 1

            call = ast.Expr(
                value=ast.Call(
                    func=ast.Name(
                        id='__audit', ctx=ast.Load()
                    ),
                    args=[
                        ast.Call(
                            func=ast.Name(
                                id='locals', ctx=ast.Load()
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

hook = Hook()
tree = hook.visit(tree)
ast.fix_missing_locations(tree)

if hook.matches != 1:
    raise RuntimeError('HOOK_LAYOUT_CHANGED')

environment = {
    '__name__': '__main__',
    '__file__': str(X),
    '__audit': capture
}

print('========== STAGE21Y-8 RESERVE MILP ==========')

log = io.StringIO()

try:
    with redirect_stdout(log):
        exec(
            compile(tree, str(X), 'exec'),
            environment
        )
except SystemExit as error:
    if error.code != STOP:
        print(log.getvalue()[-2000:])
        raise
except Exception:
    print(log.getvalue()[-2000:])
    raise

if set(findings) != {'soc17', 'soc18'}:
    raise RuntimeError('CAPTURE_INCOMPLETE')

after = {
    str(p.relative_to(R)): sha(p)
    for p in sources
}

if before != after:
    raise RuntimeError('SOURCE_HASH_CHANGED')

a = findings['soc17']
b = findings['soc18']

max17 = a['maximum_at_cap0']
cost17 = a['min_cost_at_maximum']
max18 = b['unrestricted_max_at_cap83']

proof17 = bool(
    max17.get('proven_optimal')
    and max17['training_gain'] == 4931
    and cost17.get('proven_optimal')
    and cost17.get('training_gain') == 4931
    and abs(
        cost17['training_cost'] - 1719.7818
    ) < .01
)

proof18 = bool(
    max18.get('proven_infeasible')
    or (
        max18.get('proven_optimal')
        and max18['training_gain'] < b['required_gain']
    )
)

status = (
    'BOTH_INDEPENDENT_CHECKS_CONFIRMED'
    if proof17 and proof18
    else 'REVIEW_REQUIRED'
)

report = {
    'stage': '21Y-8',
    'status': status,
    'findings': findings,
    'independent_cap0_verified': proof17,
    'independent_cap83_limit_verified': proof18,
    'source_sha256': before,
    'holdout_used_in_training_optimization': False,
    'soc_cases_selected_exploratorily_after_reviewing_holdout': True,
    'limitations': [
        'Single road mask and site replicate',
        'Results are model-based, not vehicle telemetry',
        'MILP time-limit termination is not an optimality proof',
        'Equal-cost assignments can have different holdout outcomes'
    ]
}

O.mkdir(parents=True, exist_ok=True)

stamp = datetime.now(timezone.utc).strftime(
    '%Y%m%dT%H%M%S%fZ'
)

output = O / f'stage21y8_reserve_milp_{stamp}.json'

with output.open('x', encoding='utf-8') as f:
    json.dump(report, f, indent=2)

print('========== STAGE21Y-8 FINAL ==========')
print('STATUS:', status)
print('SOC17_CAP0_MAX_GAIN:', json.dumps(max17))
print('SOC17_CAP0_MIN_COST:', json.dumps(cost17))
print('SOC18_CAP83_MAX_GAIN:', json.dumps(max18))
print('REPORT:', output.relative_to(R))
print('ORIGINAL_SOURCES_MODIFIED: NO')
print('STAGE21Y8_DONE')
