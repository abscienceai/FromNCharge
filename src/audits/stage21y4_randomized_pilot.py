from pathlib import Path
from datetime import datetime, timezone
import ast, hashlib, json, math
import numpy as np
from scipy.optimize import linear_sum_assignment

R = Path('/home/msoylu/alper/FromNCharge')
X = R/'results/audits/stage21x/stage21x_soc_reserve.py'
H = R/'results/audits/stage21h/stage21h_raca_pilot.py'
P = R/'results/audits/stage21x/stage21x_soc_reserve_sensitivity_20261125T213905483215Z.json'
O = R/'results/audits/stage21y'
SEED, STOP = 212024, 'STAGE21Y4_CAPTURE_COMPLETE'

for p in (X,H,P):
    if not p.is_file():
        raise RuntimeError('MISSING: '+str(p))

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

before = {str(p.relative_to(R)):sha(p) for p in (X,H,P)}

def walk(obj):
    if isinstance(obj,dict):
        if {'site_loss','initial_soc','reserve_policy',
            'standard_holdout_total'} <= obj.keys():
            yield obj
        else:
            for v in obj.values():
                yield from walk(v)
    elif isinstance(obj,list):
        for v in obj:
            yield from walk(v)

prior = [
    r for r in walk(json.loads(P.read_text()))
    if float(r['site_loss']) == .9
    and float(r['initial_soc']) == .15
    and r['reserve_policy'] == 'physical_nonnegative'
    and int(r.get('site_replicate',1)) == 1
    and int(r.get('ports',1)) == 1
]

if len(prior) != 1:
    raise RuntimeError('PILOT_REFERENCE_NOT_UNIQUE')

prior = prior[0]
output = {}

def probe(v):
    if not (
        v.get('loss') == .9
        and v.get('soc') == .15
        and v.get('policy') == 'physical_nonnegative'
    ):
        return

    if output:
        raise RuntimeError('DUPLICATE_PILOT')

    required = (
        'valid','finish','slots','new_train','new_hold',
        'frozen_train','frozen_hold','standard',
        'standard_indices','standard_train',
        'standard_hold','max_gain','base'
    )

    missing = [x for x in required if x not in v]
    if missing:
        raise RuntimeError('MISSING_ENGINE_LOCALS: '+str(missing))

    valid = np.asarray(v['valid'],bool)
    finish = np.asarray(v['finish'],float)
    slots = np.asarray(v['slots'],int)
    train = np.asarray(v['new_train'],int)
    hold = np.asarray(v['new_hold'],int)
    frozen = np.asarray(v['frozen_hold'],int)
    ftrain = np.asarray(v['frozen_train'],int)
    base = np.asarray(v['base'],int)
    std = np.asarray(v['standard'],int)
    idx = np.asarray(v['standard_indices'],int)

    n,m = valid.shape
    G = int(v['max_gain'])

    if not (
        valid.shape == finish.shape
        and slots.shape == (m,)
        and train.shape == hold.shape
        and n == len(frozen) == len(ftrain) == len(base)
        and n == len(std) == len(idx)
    ):
        raise RuntimeError('MATRIX_SHAPE_MISMATCH')

    if np.any(slots < 0) or np.any(slots >= train.shape[1]):
        raise RuntimeError('SLOT_SITE_RANGE')

    def vec(a,s):
        z = np.zeros(n,dtype=int)
        rows = np.flatnonzero(s >= 0)
        z[rows] = a[rows,s[rows]]
        return z

    def score(s,i):
        rows = np.flatnonzero(i >= 0)

        if len(rows) and (
            np.max(i[rows]) >= m
            or len(np.unique(i[rows])) != len(rows)
            or np.any(~valid[rows,i[rows]])
        ):
            raise RuntimeError('SLOT_CAPACITY_VIOLATION')

        tr = vec(train,s)
        ho = vec(hold,s)

        if len(rows) and np.any(tr[rows] <= 0):
            raise RuntimeError('ZERO_GAIN_SLOT_ASSIGNED')

        delta = ho - frozen

        return {
            'train_gain':int(tr.sum()),
            'train_worst_loss':int(
                np.maximum(ftrain-tr,0).max(initial=0)
            ),
            'train_cost':float(finish[rows,i[rows]].sum()),
            'holdout_total':int(base.sum()+ho.sum()),
            'holdout_worst_loss':int(
                np.maximum(-delta,0).max(initial=0)
            ),
            'holdout_gross_loss':int(
                np.maximum(-delta,0).sum()
            ),
            'holdout_gross_gain':int(
                np.maximum(delta,0).sum()
            ),
            'holdout_net_delta':int(delta.sum())
        }

    standard = score(std,idx)

    if (
        standard['train_gain'] != G
        or standard['holdout_total']
        != int(prior['standard_holdout_total'])
        or int(base.sum()+frozen.sum())
        != int(prior['frozen_holdout_total'])
    ):
        raise RuntimeError('PILOT_REFERENCE_RECONCILIATION_FAILED')

    mm = GLOBALS['minimax'](
        valid,finish,slots,train,ftrain,2,G
    )

    mm_sites = np.asarray(mm['sites'],int)
    mm_train = vec(train,mm_sites)
    mm_hold = vec(hold,mm_sites)
    mm_delta = mm_hold - frozen

    min_report = {
        'train_gain':int(mm_train.sum()),
        'train_worst_loss':int(mm['train_worst_loss']),
        'train_cost':float(mm['train_cost']),
        'holdout_total':int(base.sum()+mm_hold.sum()),
        'holdout_worst_loss':int(
            np.maximum(-mm_delta,0).max(initial=0)
        ),
        'holdout_gross_loss':int(
            np.maximum(-mm_delta,0).sum()
        ),
        'holdout_gross_gain':int(
            np.maximum(mm_delta,0).sum()
        ),
        'holdout_net_delta':int(mm_delta.sum())
    }

    if (
        min_report['holdout_total']
        != int(prior['minimax_holdout_total'])
        or min_report['train_worst_loss']
        != int(prior['minimax_training_worst_station_loss'])
        or min_report['holdout_worst_loss']
        != int(prior['minimax_holdout_worst_station_loss'])
    ):
        raise RuntimeError('MINIMAX_REFERENCE_RECONCILIATION_FAILED')

    eligible = valid & (train[:,slots] > 0)

    finishmax = float(
        np.abs(finish[eligible]).max(initial=0)
    )

    cost_cap = standard['train_cost'] * 1.05 + 1e-7
    near_gap = int(math.floor(.001*G+1e-10))

    rng = np.random.default_rng(SEED)
    draws = []
    seen_exact = set()
    seen_near = set()
    seen_site = set()

    for scale in (.3,2.,10.,30.):
        big = max(
            10000.,
            2*n*(finishmax+5*scale)+1.
        )

        if big*int(train.max(initial=0)) >= 1e11:
            raise RuntimeError('OBJECTIVE_NUMERIC_RANGE')

        for rep in range(20):
            jitter = np.clip(
                rng.gumbel(0,scale,(n,m)),
                -4*scale,4*scale
            )

            cost = np.where(
                eligible,
                -big*train[:,slots]+finish+jitter,
                1e12
            )

            rr,cc = linear_sum_assignment(
                np.hstack((cost,np.zeros((n,n))))
            )

            used = cc < m
            rows,cols = rr[used],cc[used]

            if np.any(~eligible[rows,cols]):
                raise RuntimeError('INVALID_RANDOM_MATCH')

            si = np.full(n,-1,int)
            ix = np.full(n,-1,int)

            si[rows] = slots[cols]
            ix[rows] = cols

            z = score(si,ix)
            gap = G-z['train_gain']

            if gap < 0:
                raise RuntimeError('GAIN_EXCEEDS_REFERENCE')

            ok = z['train_cost'] <= cost_cap
            key = ix.tobytes()

            z.update(
                scale=scale,
                rep=rep,
                gain_gap=gap,
                exact_unique_accepted=False,
                near_unique_accepted=False
            )

            if ok and gap == 0 and key not in seen_exact:
                seen_exact.add(key)
                z['exact_unique_accepted'] = True

            if ok and gap <= near_gap and key not in seen_near:
                seen_near.add(key)
                seen_site.add(si.tobytes())
                z['near_unique_accepted'] = True

            draws.append(z)

    def summary(flag):
        subset = [x for x in draws if x[flag]]
        return {
            'unique_assignments':len(subset),
            'holdout_total_range':[
                min((x['holdout_total'] for x in subset),
                    default=None),
                max((x['holdout_total'] for x in subset),
                    default=None)
            ],
            'worst_station_loss_range':[
                min((x['holdout_worst_loss'] for x in subset),
                    default=None),
                max((x['holdout_worst_loss'] for x in subset),
                    default=None)
            ]
        }

    output.update(
        stage='21Y-4',
        status='PILOT_COMPUTED',
        condition={
            'mask':'corridor_q75__equal164__rep00',
            'site_loss':.9,
            'site_replicate':1,
            'profile':'scenario_M',
            'soc':.15,
            'policy':'physical_nonnegative',
            'ports':1
        },
        baseline=standard,
        minimax=min_report,
        random_draws=draws,
        random_seed=SEED,
        draw_count=len(draws),
        exact_5pct_cost=summary('exact_unique_accepted'),
        near_5pct_cost=summary('near_unique_accepted'),
        distinct_accepted_site_maps=len(seen_site),
        near_gain_tolerance=near_gap,
        training_cost_cap=cost_cap,
        holdout_not_used_for_selection=True,
        method=(
            'Randomized cost perturbation; '
            'NOT uniform feasible-assignment sampling'
        ),
        limitations=[
            'M/15%/nonnegative is not reserve-at-every-leg safe',
            'Repeated historical station-incident pair evaluations',
            'Pilot only; no population-level superiority inference'
        ]
    )

    print('PILOT_STANDARD:',json.dumps(standard),flush=True)
    print('PILOT_MINIMAX:',json.dumps(min_report),flush=True)
    print(
        'RANDOM_EXACT:',
        json.dumps(output['exact_5pct_cost']),
        flush=True
    )
    print(
        'RANDOM_NEAR:',
        json.dumps(output['near_5pct_cost']),
        flush=True
    )

    raise SystemExit(STOP)


class Hook(ast.NodeTransformer):
    def __init__(self):
        self.active = False
        self.count = 0

    def visit_FunctionDef(self,node):
        old = self.active
        self.active = node.name == 'record'
        self.generic_visit(node)
        self.active = old
        return node

    def visit_Assign(self,node):
        self.generic_visit(node)

        if (
            self.active
            and len(node.targets) == 1
            and isinstance(node.targets[0],ast.Name)
            and node.targets[0].id == 'mm'
            and isinstance(node.value,ast.Call)
            and isinstance(node.value.func,ast.Name)
            and node.value.func.id == 'minimax'
        ):
            self.count += 1

            action = ast.Expr(value=ast.Call(
                func=ast.Name(id='__y4_probe',ctx=ast.Load()),
                args=[ast.Call(
                    func=ast.Name(id='locals',ctx=ast.Load()),
                    args=[],keywords=[]
                )],
                keywords=[]
            ))

            return [ast.copy_location(action,node),node]

        return node


hook = Hook()
tree = hook.visit(
    ast.parse(X.read_text(),filename=str(X))
)
ast.fix_missing_locations(tree)

if hook.count != 1:
    raise RuntimeError(
        'UNEXPECTED_HOOK_COUNT: '+str(hook.count)
    )

GLOBALS = {
    '__name__':'__main__',
    '__file__':str(X),
    '__y4_probe':probe
}

print(
    '========== STAGE 21Y-4 REAL-LONDON PILOT ==========',
    flush=True
)

try:
    exec(compile(tree,str(X),'exec'),GLOBALS)
except SystemExit as e:
    if e.code != STOP:
        raise

if not output:
    raise RuntimeError(
        'TARGET_NOT_REACHED; PRINT_STAGE21X_SOURCE_LINES_630_TO_END'
    )

if before != {
    str(p.relative_to(R)):sha(p)
    for p in (X,H,P)
}:
    raise RuntimeError('SOURCE_HASH_CHANGED')

O.mkdir(parents=True,exist_ok=True)

stamp = datetime.now(timezone.utc).strftime(
    '%Y%m%dT%H%M%S%fZ'
)
report = O/f'stage21y4_randomized_pilot_{stamp}.json'
output['source_sha256'] = before

with report.open('x',encoding='utf-8') as f:
    json.dump(output,f,indent=2)

print('========== STAGE 21Y-4 FINAL ==========')
print('STATUS:',output['status'])
print('DRAWS:',output['draw_count'])
print(
    'EXACT_UNIQUE:',
    output['exact_5pct_cost']['unique_assignments']
)
print(
    'NEAR_UNIQUE:',
    output['near_5pct_cost']['unique_assignments']
)
print('REPORT:',report.relative_to(R))
print('ORIGINAL_SOURCES_MODIFIED: NO')
print('STAGE21Y4_DONE')
