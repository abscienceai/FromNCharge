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
X = R/'results/audits/stage21x/stage21x_soc_reserve.py'
H = R/'results/audits/stage21h/stage21h_raca_pilot.py'
O = R/'results/audits/stage21y'
STOP = 'STAGE21Y6_CAPTURE_COMPLETE'

prior_reports = sorted(
    O.glob('stage21y5_independent_milp_*.json')
)
if not prior_reports:
    raise RuntimeError('MISSING_STAGE21Y5')

prior = json.loads(prior_reports[-1].read_text())
if prior.get('status') != 'INDEPENDENT_MINIMAX_BOUND_CONFIRMED':
    raise RuntimeError('STAGE21Y5_NOT_CONFIRMED')

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

sources = (X, H, prior_reports[-1])
before = {str(p.relative_to(R)): sha(p) for p in sources}

if sha(X) != 'b7ac2792146740a4d47cb78c0e1a795af1c27ca07cb4b7719288943eaf3d1cfe':
    raise RuntimeError('STAGE21X_SOURCE_CHANGED')

result_data = {}

def capture(v):
    if not (
        v.get('loss') == .9
        and v.get('soc') == .15
        and v.get('policy') == 'physical_nonnegative'
    ):
        return

    if result_data:
        raise RuntimeError('DUPLICATE_TARGET')

    valid = np.asarray(v['valid'], bool)
    finish = np.asarray(v['finish'], float)
    slots = np.asarray(v['slots'], int)
    train = np.asarray(v['new_train'], int)
    hold = np.asarray(v['new_hold'], int)
    frozen_train = np.asarray(v['frozen_train'], int)
    frozen_hold = np.asarray(v['frozen_hold'], int)
    base = np.asarray(v['base'], int)
    standard_idx = np.asarray(v['standard_indices'], int)
    standard_sites = np.asarray(v['standard'], int)

    n, m = valid.shape
    G = int(v['max_gain'])
    target = G - 2

    if not (
        n == len(frozen_train) == len(frozen_hold)
        == len(base) == len(standard_idx)
        == len(standard_sites)
        and finish.shape == (n, m)
        and slots.shape == (m,)
        and train.shape == hold.shape
    ):
        raise RuntimeError('SHAPE_ERROR')

    used = np.flatnonzero(standard_idx >= 0)
    standard_cost = float(
        finish[used, standard_idx[used]].sum()
    )

    if G != 6657:
        raise RuntimeError('PILOT_GAIN_CHANGED')

    cost_cap = standard_cost * 1.05 + 1e-7

    def solve(cap, limit_cost=False,
              mode='max_gain', min_gain=None):

        eligible = (
            valid
            & (train[:, slots] > 0)
            & (
                train[:, slots]
                >= frozen_train[:, None] - cap
            )
        )

        ri, ci = np.nonzero(eligible)
        count = len(ri)

        edge_gain = train[ri, slots[ci]].astype(float)
        edge_cost = finish[ri, ci].astype(float)

        if count == 0:
            return {
                'cap': cap,
                'status': 'NO_ELIGIBLE_EDGES'
            }

        if not np.all(np.isfinite(edge_cost)):
            raise RuntimeError('NONFINITE_COST')

        rows = [ri, n + ci]
        cols = [
            np.arange(count),
            np.arange(count)
        ]
        values = [
            np.ones(count),
            np.ones(count)
        ]

        lower = list(
            (frozen_train > cap).astype(float)
        ) + [0.0] * m

        upper = [1.0] * (n + m)
        extra_row = n + m

        if limit_cost:
            rows.append(np.full(count, extra_row))
            cols.append(np.arange(count))
            values.append(edge_cost)
            lower.append(-np.inf)
            upper.append(cost_cap)
            extra_row += 1

        if min_gain is not None:
            rows.append(np.full(count, extra_row))
            cols.append(np.arange(count))
            values.append(edge_gain)
            lower.append(float(min_gain))
            upper.append(np.inf)
            extra_row += 1

        A = coo_matrix(
            (
                np.concatenate(values),
                (
                    np.concatenate(rows),
                    np.concatenate(cols)
                )
            ),
            shape=(extra_row, count)
        ).tocsr()

        objective = (
            -edge_gain if mode == 'max_gain'
            else edge_cost
        )

        sol = milp(
            c=objective,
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

        record = {
            'cap': cap,
            'cost_limited': limit_cost,
            'objective': mode,
            'minimum_gain': min_gain,
            'eligible_edges': count,
            'solver_status': int(sol.status),
            'solver_message': str(sol.message),
            'proven_optimal': bool(sol.status == 0),
            'proven_infeasible': bool(sol.status == 2)
        }

        # No optimality claim if the solver stops early.
        if sol.status != 0 or sol.x is None:
            return record

        if np.max(
            np.abs(sol.x - np.rint(sol.x))
        ) > 1e-5:
            raise RuntimeError('NONINTEGER_SOLUTION')

        chosen = np.flatnonzero(
            np.rint(sol.x).astype(int)
        )
        rr = ri[chosen]
        cc = ci[chosen]
        ss = slots[cc]

        if (
            len(set(rr)) != len(rr)
            or len(set(cc)) != len(cc)
        ):
            raise RuntimeError('CAPACITY_VIOLATION')

        train_vec = np.zeros(n, int)
        hold_vec = np.zeros(n, int)
        selected = np.full(n, -1, int)

        train_vec[rr] = train[rr, ss]
        hold_vec[rr] = hold[rr, ss]
        selected[rr] = ss

        gain = int(train_vec.sum())
        cost = float(edge_cost[chosen].sum())
        worst = int(
            np.maximum(
                frozen_train - train_vec, 0
            ).max(initial=0)
        )

        if (
            worst > cap
            or (limit_cost and cost > cost_cap + 1e-5)
            or (min_gain is not None and gain < min_gain)
        ):
            raise RuntimeError('SOLUTION_CONSTRAINT_ERROR')

        delta = hold_vec - frozen_hold

        record.update({
            'training_gain': gain,
            'gap_from_standard': G - gain,
            'training_cost': round(cost, 6),
            'training_worst_loss': worst,
            'holdout_total': int(
                base.sum() + hold_vec.sum()
            ),
            'holdout_worst_loss': int(
                np.maximum(-delta, 0).max(initial=0)
            ),
            'holdout_gross_loss': int(
                np.maximum(-delta, 0).sum()
            ),
            'selected_slots': len(chosen),
            'changed_station_sites_vs_standard':
                int(np.count_nonzero(
                    selected != standard_sites
                ))
        })

        return record

    frontier = []

    for cap, limited in (
        (3, False),
        (4, True),
        (5, True)
    ):
        z = solve(cap, limited)
        frontier.append(z)
        print('FRONTIER:', json.dumps(z), flush=True)

    cap3, cap4, cap5 = frontier

    if cap4['proven_optimal']:
        optimal_gain4 = cap4['training_gain']
        tie = solve(
            4,
            True,
            mode='min_cost',
            min_gain=optimal_gain4
        )
        print(
            'CAP4_MIN_COST_AT_MAX_GAIN:',
            json.dumps(tie),
            flush=True
        )
    else:
        optimal_gain4 = None
        tie = None

    cap3_confirmed = (
        cap3['proven_infeasible']
        or (
            cap3['proven_optimal']
            and cap3['training_gain'] < target
        )
    )

    cap4_confirmed = (
        cap4['proven_optimal']
        and cap4['training_gain'] >= target
        and tie is not None
        and tie['proven_optimal']
    )

    cap5_confirmed = cap5['proven_optimal']

    status = (
        'PARETO_FRONTIER_VERIFIED'
        if (
            cap3_confirmed
            and cap4_confirmed
            and cap5_confirmed
        )
        else 'REVIEW_REQUIRED'
    )

    if optimal_gain4 is None:
        concession = 'NOT_ESTABLISHED'
    elif optimal_gain4 == G:
        concession = 'ZERO_GAIN_CONCESSION_POSSIBLE'
    elif optimal_gain4 == G - 1:
        concession = 'MINIMUM_GAIN_CONCESSION_ONE'
    elif optimal_gain4 == G - 2:
        concession = 'MINIMUM_GAIN_CONCESSION_TWO'
    else:
        concession = 'UNEXPECTED_GAIN_FRONTIER'

    result_data.update({
        'stage': '21Y-6',
        'status': status,
        'standard_training_gain': G,
        'minimum_allowed_training_gain': target,
        'standard_cost': standard_cost,
        'cost_limit_5pct': cost_cap,
        'frontier': frontier,
        'cap4_min_cost_at_max_gain': tie,
        'gain_concession_interpretation': concession,
        'holdout_used_for_selection': False,
        'limitations': [
            'One London road/site-mask pilot',
            'M profile, 15% SOC, nonnegative policy',
            'Not a reserve-safe operational demonstration',
            'Holdout totals evaluate fixed training-selected solutions',
            'Configurations are not independent emergency incidents'
        ]
    })

    raise SystemExit(STOP)


class Instrument(ast.NodeTransformer):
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
            hook = ast.Expr(
                value=ast.Call(
                    func=ast.Name(
                        id='__probe', ctx=ast.Load()
                    ),
                    args=[
                        ast.Call(
                            func=ast.Name(
                                id='locals', ctx=ast.Load()
                            ),
                            args=[], keywords=[]
                        )
                    ],
                    keywords=[]
                )
            )
            return [ast.copy_location(hook, node), node]

        return node


instrument = Instrument()
tree = instrument.visit(ast.parse(X.read_text()))
ast.fix_missing_locations(tree)

if instrument.matches != 1:
    raise RuntimeError('ENGINE_HOOK_MISMATCH')

env = {
    '__name__': '__main__',
    '__file__': str(X),
    '__probe': capture
}

print('========== STAGE 21Y-6 PARETO FRONTIER ==========')

engine_log = io.StringIO()

try:
    with redirect_stdout(engine_log):
        exec(compile(tree, str(X), 'exec'), env)
except SystemExit as e:
    if e.code != STOP:
        print(engine_log.getvalue()[-3000:])
        raise
except Exception:
    print(engine_log.getvalue()[-3000:])
    raise

if not result_data:
    raise RuntimeError('PILOT_NOT_CAPTURED')

after = {
    str(p.relative_to(R)): sha(p)
    for p in sources
}

if before != after:
    raise RuntimeError('SOURCE_SHA256_CHANGED')

result_data['source_sha256'] = before

O.mkdir(exist_ok=True, parents=True)
stamp = datetime.now(timezone.utc).strftime(
    '%Y%m%dT%H%M%S%fZ'
)
out = O/f'stage21y6_pareto_frontier_{stamp}.json'

with out.open('x', encoding='utf-8') as f:
    json.dump(result_data, f, indent=2)

print('========== STAGE 21Y-6 FINAL ==========')
print('STATUS:', result_data['status'])
print(
    'GAIN_CONCESSION:',
    result_data['gain_concession_interpretation']
)
for row in result_data['frontier']:
    print('FRONTIER_RESULT:', json.dumps(row))
print(
    'CAP4_COST_OPTIMUM:',
    json.dumps(result_data['cap4_min_cost_at_max_gain'])
)
print('REPORT:', out.relative_to(R))
print('ORIGINAL_SOURCES_MODIFIED: NO')
print('STAGE21Y6_DONE')
