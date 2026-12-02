from pathlib import Path
from datetime import datetime, timezone
from contextlib import redirect_stdout
from scipy.optimize import milp, Bounds, LinearConstraint
from scipy.sparse import coo_matrix
from collections import Counter
import ast
import hashlib
import io
import json
import numpy as np

R = Path('/home/msoylu/alper/FromNCharge')
X = R/'results/audits/stage21x/stage21x_soc_reserve.py'
H = R/'results/audits/stage21h/stage21h_raca_pilot.py'
O = R/'results/audits/stage21y'
P = R/'results/audits/stage21x'

STOP = 'STAGE21Y5_CAPTURED'
results = {}

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

reports = sorted(
    P.glob('stage21x_soc_reserve_sensitivity_*.json')
)

random_reports = sorted(
    O.glob('stage21y4_randomized_pilot_*.json')
)

if not reports or not random_reports:
    raise RuntimeError('REQUIRED_AUDIT_REPORT_MISSING')

source_report = reports[-1]
random_report = random_reports[-1]

sources = (X,H,source_report,random_report)

if not all(p.is_file() for p in sources):
    raise RuntimeError('SOURCE_FILE_MISSING')

before = {
    str(p.relative_to(R)):sha(p)
    for p in sources
}

random_data = json.loads(random_report.read_text())

if random_data.get('status') != 'PILOT_COMPUTED':
    raise RuntimeError('RANDOM_PILOT_NOT_COMPLETE')

draws = random_data['random_draws']
gap_counts = Counter(
    int(z['gain_gap']) for z in draws
)

diversity = {
    'draws':len(draws),
    'unique_slot_assignments_exact':
        random_data['exact_5pct_cost']['unique_assignments'],
    'unique_slot_assignments_near':
        random_data['near_5pct_cost']['unique_assignments'],
    'unique_site_maps':
        random_data['distinct_accepted_site_maps'],
    'gain_gap_distribution':dict(sorted(gap_counts.items())),
    'near_gain_tolerance':
        random_data['near_gain_tolerance']
}

print('========== RANDOMIZED ASSIGNMENT DIVERSITY ==========')
print(json.dumps(diversity, indent=2))

def probe(v):
    if not (
        float(v.get('loss',-1)) == .9
        and float(v.get('soc',-1)) == .15
        and v.get('policy') == 'physical_nonnegative'
    ):
        return

    if results:
        raise RuntimeError('DUPLICATE_TARGET')

    required = (
        'valid','finish','slots','new_train',
        'new_hold','frozen_train','frozen_hold',
        'standard','standard_indices','max_gain','base'
    )

    if any(k not in v for k in required):
        raise RuntimeError('MISSING_REQUIRED_ENGINE_VARIABLE')

    valid = np.asarray(v['valid'],dtype=bool)
    finish = np.asarray(v['finish'],dtype=float)
    slots = np.asarray(v['slots'],dtype=int)
    train = np.asarray(v['new_train'],dtype=int)
    hold = np.asarray(v['new_hold'],dtype=int)
    frozen_train = np.asarray(
        v['frozen_train'],dtype=int
    )
    frozen_hold = np.asarray(
        v['frozen_hold'],dtype=int
    )
    base = np.asarray(v['base'],dtype=int)

    standard = np.asarray(v['standard'],dtype=int)
    standard_idx = np.asarray(
        v['standard_indices'],dtype=int
    )

    n,m = valid.shape
    G = int(v['max_gain'])
    target = G-2

    if not (
        finish.shape == valid.shape
        and slots.shape == (m,)
        and train.shape == hold.shape
        and len(base) == len(frozen_train)
        == len(frozen_hold) == n
    ):
        raise RuntimeError('INPUT_SHAPE_MISMATCH')

    used = np.flatnonzero(standard_idx >= 0)

    if (
        len(np.unique(standard_idx[used])) != len(used)
        or np.any(~valid[used,standard_idx[used]])
        or np.any(
            standard[used] != slots[standard_idx[used]]
        )
    ):
        raise RuntimeError('STANDARD_ASSIGNMENT_INVALID')

    standard_gain = int(
        train[used,standard[used]].sum()
    )

    standard_cost = float(
        finish[used,standard_idx[used]].sum()
    )

    if standard_gain != G or G != 6657:
        raise RuntimeError('STANDARD_GAIN_RECONCILIATION')

    # Same fixed training-cost allowance as the
    # randomized pilot: at most +5%.
    cost_cap = standard_cost*1.05 + 1e-7

    def solve_cap(cap, enforce_cost):
        # Construct the mathematical assignment problem
        # independently of the Stage21X minimax solver.
        eligible = (
            valid & (train[:,slots] > 0)
            & (
                train[:,slots]
                >= frozen_train[:,None]-cap
            )
        )

        ri,ci = np.nonzero(eligible)
        count = len(ri)

        if count == 0:
            return {
                'cap':cap,
                'solver_status':'NO_ELIGIBLE_EDGES',
                'feasible':False
            }

        edge_gain = train[ri,slots[ci]].astype(float)
        edge_cost = finish[ri,ci].astype(float)

        if np.any(~np.isfinite(edge_cost)):
            raise RuntimeError('NONFINITE_EDGE_COST')

        # Row: each station chooses at most one slot.
        # Column: each charger-time slot is used once.
        # Global: training gain and cost restrictions.
        indices = np.tile(np.arange(count),4)

        row_indices = np.concatenate([
            ri,
            n+ci,
            np.full(count,n+m),
            np.full(count,n+m+1)
        ])

        coefficients = np.concatenate([
            np.ones(count),
            np.ones(count),
            edge_gain,
            edge_cost
        ])

        A = coo_matrix(
            (coefficients,(row_indices,indices)),
            shape=(n+m+2,count)
        ).tocsr()

        lower = np.concatenate([
            (frozen_train > cap).astype(float),
            np.zeros(m),
            [float(target),-np.inf]
        ])

        upper = np.concatenate([
            np.ones(n+m),
            [np.inf,
             cost_cap if enforce_cost else np.inf]
        ])

        # Binary selection x_ij.
        objective = (
            edge_cost if enforce_cost
            else -edge_gain
        )

        result = milp(
            c=objective,
            integrality=np.ones(count,dtype=int),
            bounds=Bounds(
                np.zeros(count),
                np.ones(count)
            ),
            constraints=LinearConstraint(
                A,lower,upper
            ),
            options={
                'time_limit':120.0,
                'mip_rel_gap':0.0
            }
        )

        output = {
            'cap':cap,
            'cost_constraint_enabled':enforce_cost,
            'eligible_edges':count,
            'solver_status_code':int(result.status),
            'solver_message':str(result.message),
            'solver_optimal':result.status == 0,
            'solver_proven_infeasible':
                result.status == 2,
            'feasible':False
        }

        if result.x is None:
            return output

        if np.max(
            np.abs(result.x-np.rint(result.x))
        ) > 1e-4:
            raise RuntimeError('NONINTEGRAL_MILP_RESULT')

        chosen = np.flatnonzero(
            np.rint(result.x).astype(int)
        )

        chosen_rows = ri[chosen]
        chosen_cols = ci[chosen]
        chosen_sites = slots[chosen_cols]

        if (
            len(np.unique(chosen_rows)) != len(chosen_rows)
            or len(np.unique(chosen_cols)) != len(chosen_cols)
        ):
            raise RuntimeError('CAPACITY_OR_STATION_VIOLATION')

        training = np.zeros(n,dtype=int)
        testing = np.zeros(n,dtype=int)

        training[chosen_rows] = train[
            chosen_rows,chosen_sites
        ]

        testing[chosen_rows] = hold[
            chosen_rows,chosen_sites
        ]

        gain = int(training.sum())
        cost = float(
            finish[chosen_rows,chosen_cols].sum()
        )

        worst = int(
            np.maximum(
                frozen_train-training,0
            ).max(initial=0)
        )

        hold_delta = testing-frozen_hold

        checks = (
            gain >= target
            and worst <= cap
            and (
                not enforce_cost
                or cost <= cost_cap+1e-5
            )
        )

        if not checks:
            raise RuntimeError('MILP_SOLUTION_VALIDATION_FAILED')

        output.update({
            'feasible':True,
            'training_gain':gain,
            'training_gain_gap':G-gain,
            'training_cost':round(cost,6),
            'training_worst_station_loss':worst,
            'holdout_total':int(
                base.sum()+testing.sum()
            ),
            'holdout_worst_station_loss':int(
                np.maximum(
                    -hold_delta,0
                ).max(initial=0)
            ),
            'holdout_gross_station_loss':int(
                np.maximum(
                    -hold_delta,0
                ).sum()
            ),
            'selected_slots':len(chosen)
        })

        return output

    # Cap 3: no training-cost cap, so infeasibility
    # would establish a stronger lower bound.
    cap3 = solve_cap(3,False)

    # Cap 4: enforce the matched +5% training cost.
    cap4 = solve_cap(4,True)

    if (
        cap3['solver_proven_infeasible']
        and cap4['feasible']
    ):
        verdict = 'INDEPENDENT_MINIMAX_BOUND_CONFIRMED'
    elif cap3['feasible']:
        verdict = 'CAP3_FEASIBLE_REQUIRES_INVESTIGATION'
    else:
        verdict = 'INCONCLUSIVE_SOLVER_OR_FEASIBILITY'

    results.update({
        'stage':'21Y-5',
        'status':verdict,
        'target_training_gain':target,
        'standard_training_gain':G,
        'standard_training_cost':round(
            standard_cost,6
        ),
        'training_cost_limit':round(cost_cap,6),
        'random_diversity':diversity,
        'cap3':cap3,
        'cap4':cap4,
        'holdout_used_in_optimization':False,
        'limitations':[
            'Single London pilot condition',
            'M/15% nonnegative, not reserve-safe operation',
            'Randomized ensemble is not uniform sampling',
            'Shared incident observations across configurations'
        ]
    })

    raise SystemExit(STOP)

class Capture(ast.NodeTransformer):
    def __init__(self):
        self.in_record = False
        self.count = 0

    def visit_FunctionDef(self,node):
        previous = self.in_record
        self.in_record = node.name == 'record'
        self.generic_visit(node)
        self.in_record = previous
        return node

    def visit_Assign(self,node):
        self.generic_visit(node)

        if (
            self.in_record
            and len(node.targets) == 1
            and isinstance(node.targets[0],ast.Name)
            and node.targets[0].id == 'mm'
            and isinstance(node.value,ast.Call)
            and isinstance(node.value.func,ast.Name)
            and node.value.func.id == 'minimax'
        ):
            self.count += 1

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
                ast.copy_location(call,node),
                node
            ]

        return node

hook = Capture()
tree = hook.visit(ast.parse(X.read_text()))
ast.fix_missing_locations(tree)

if hook.count != 1:
    raise RuntimeError('SOURCE_HOOK_LAYOUT_CHANGED')

environment = {
    '__name__':'__main__',
    '__file__':str(X),
    '__capture':probe
}

print('========== STAGE 21Y-5 INDEPENDENT MILP ==========')

log = io.StringIO()

try:
    with redirect_stdout(log):
        exec(
            compile(tree,str(X),'exec'),
            environment
        )
except SystemExit as error:
    if error.code != STOP:
        print('ENGINE_LOG_TAIL:',log.getvalue()[-2500:])
        raise
except Exception:
    print('ENGINE_LOG_TAIL:',log.getvalue()[-2500:])
    raise

if not results:
    raise RuntimeError('PILOT_CAPTURE_NOT_REACHED')

after = {
    str(p.relative_to(R)):sha(p)
    for p in sources
}

if before != after:
    raise RuntimeError('SOURCE_HASH_CHANGED')

results['source_sha256'] = before

O.mkdir(parents=True,exist_ok=True)

stamp = datetime.now(timezone.utc).strftime(
    '%Y%m%dT%H%M%S%fZ'
)

report = O/f'stage21y5_independent_milp_{stamp}.json'

with report.open('x',encoding='utf-8') as f:
    json.dump(results,f,indent=2)

print('STATUS:',results['status'])
print('TRAINING_GAIN_TARGET:',results['target_training_gain'])
print('CAP3:',json.dumps(results['cap3']))
print('CAP4:',json.dumps(results['cap4']))
print(
    'RANDOM_DISTINCT_SITE_MAPS:',
    diversity['unique_site_maps']
)
print(
    'RANDOM_GAIN_GAP_DISTRIBUTION:',
    diversity['gain_gap_distribution']
)
print('REPORT:',report.relative_to(R))
print('ORIGINAL_SOURCES_MODIFIED: NO')
print('STAGE21Y5_DONE')
