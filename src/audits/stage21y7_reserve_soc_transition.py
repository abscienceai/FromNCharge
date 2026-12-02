from pathlib import Path
from datetime import datetime, timezone
import ast
import csv
import hashlib
import json
import numpy as np

R = Path('/home/msoylu/alper/FromNCharge')
X = R / 'results/audits/stage21x/stage21x_soc_reserve.py'
H = R / 'results/audits/stage21h/stage21h_raca_pilot.py'
P = R / 'results/audits/stage21x/stage21x_soc_reserve_sensitivity_20261125T213905483215Z.json'
O = R / 'results/audits/stage21y'

SOC_GRID = (0.15, 0.16, 0.17, 0.18, 0.19, 0.20, 0.25)
POLICY_GRID = (
    'physical_nonnegative',
    'reserve_at_every_leg'
)
STOP = 'STAGE21Y7_CAPTURE_COMPLETE'
EXPECTED = len(SOC_GRID) * len(POLICY_GRID)

for p in (X, H, P):
    if not p.is_file():
        raise RuntimeError('MISSING_SOURCE: ' + str(p))

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

before = {
    str(p.relative_to(R)): sha(p)
    for p in (X, H, P)
}

def find_rows(obj):
    if isinstance(obj, dict):
        required = {
            'site_loss', 'initial_soc',
            'reserve_policy', 'standard_holdout_total'
        }
        if required <= obj.keys():
            yield obj
        else:
            for v in obj.values():
                yield from find_rows(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from find_rows(v)

prior = list(find_rows(json.loads(P.read_text())))

def vec(matrix, sites):
    matrix = np.asarray(matrix)
    sites = np.asarray(sites, dtype=int)
    result = np.zeros(len(sites), dtype=int)
    ok = np.flatnonzero(sites >= 0)
    result[ok] = matrix[ok, sites[ok]]
    return result

records = []
pending = {}
policy_checks = []

def capture(v):
    loss = float(v.get('loss', -1))
    soc = float(v.get('soc', -1))
    policy = v.get('policy')

    if abs(loss - .9) > 1e-9:
        return

    if not any(abs(soc-x) < 1e-9 for x in SOC_GRID):
        return

    if policy not in POLICY_GRID:
        return

    required = (
        'new_train', 'new_hold', 'base',
        'frozen_train', 'frozen_hold',
        'standard', 'standard_train',
        'standard_hold', 'mm'
    )

    missing = [k for k in required if k not in v]
    if missing:
        raise RuntimeError('MISSING_LOCALS: ' + str(missing))

    train = np.asarray(v['new_train'], dtype=int)
    hold = np.asarray(v['new_hold'], dtype=int)
    base = np.asarray(v['base'], dtype=int)
    frozen_train = np.asarray(v['frozen_train'], dtype=int)
    frozen_hold = np.asarray(v['frozen_hold'], dtype=int)
    standard_sites = np.asarray(v['standard'], dtype=int)
    standard_train = np.asarray(v['standard_train'], dtype=int)
    standard_hold = np.asarray(v['standard_hold'], dtype=int)

    mm = v['mm']
    mm_sites = np.asarray(mm['sites'], dtype=int)
    mm_train = vec(train, mm_sites)
    mm_hold = vec(hold, mm_sites)

    if not (
        train.shape == hold.shape
        and train.shape[0] == len(base)
        == len(frozen_train) == len(frozen_hold)
        == len(standard_sites) == len(mm_sites)
    ):
        raise RuntimeError('SHAPE_MISMATCH')

    if not np.array_equal(
        standard_train, vec(train, standard_sites)
    ):
        raise RuntimeError('STANDARD_TRAIN_RECONCILIATION')

    if not np.array_equal(
        standard_hold, vec(hold, standard_sites)
    ):
        raise RuntimeError('STANDARD_HOLD_RECONCILIATION')

    sd = standard_hold - frozen_hold
    md = mm_hold - frozen_hold

    standard_total = int(base.sum() + standard_hold.sum())
    minimax_total = int(base.sum() + mm_hold.sum())

    existing = [
        r for r in prior
        if abs(float(r['site_loss']) - loss) < 1e-9
        and abs(float(r['initial_soc']) - soc) < 1e-9
        and r['reserve_policy'] == policy
        and int(r.get('site_replicate',1)) == 1
        and int(r.get('ports',1)) == 1
    ]

    if soc in (.15, .20, .25):
        if len(existing) != 1:
            raise RuntimeError('PRIOR_RESULT_NOT_UNIQUE')
        ref = existing[0]
        if (
            standard_total != int(ref['standard_holdout_total'])
            or minimax_total != int(ref['minimax_holdout_total'])
        ):
            raise RuntimeError('PRIOR_TOTAL_RECONCILIATION')

    record = {
        'soc': soc,
        'policy': policy,
        'site_loss': loss,
        'standard_train_gain': int(standard_train.sum()),
        'minimax_train_gain': int(mm_train.sum()),
        'minimax_gain_gap': int(
            standard_train.sum() - mm_train.sum()
        ),
        'standard_train_worst_loss': int(
            np.maximum(frozen_train-standard_train,0).max(initial=0)
        ),
        'minimax_train_worst_loss': int(
            np.maximum(frozen_train-mm_train,0).max(initial=0)
        ),
        'standard_holdout_total': standard_total,
        'minimax_holdout_total': minimax_total,
        'standard_holdout_worst_loss': int(
            np.maximum(-sd,0).max(initial=0)
        ),
        'minimax_holdout_worst_loss': int(
            np.maximum(-md,0).max(initial=0)
        ),
        'standard_holdout_gross_loss': int(
            np.maximum(-sd,0).sum()
        ),
        'minimax_holdout_gross_loss': int(
            np.maximum(-md,0).sum()
        ),
        'standard_holdout_gross_gain': int(
            np.maximum(sd,0).sum()
        ),
        'minimax_holdout_gross_gain': int(
            np.maximum(md,0).sum()
        ),
        'changed_minimax_sites': int(
            np.count_nonzero(standard_sites != mm_sites)
        ),
        'standard_assigned_stations': int(
            np.count_nonzero(standard_sites >= 0)
        ),
        'minimax_assigned_stations': int(
            np.count_nonzero(mm_sites >= 0)
        )
    }

    if any(
        r['soc'] == soc and r['policy'] == policy
        for r in records
    ):
        raise RuntimeError('DUPLICATE_CAPTURE')

    records.append(record)

    group = pending.setdefault(soc, {})
    group[policy] = {
        'train': train.copy(),
        'hold': hold.copy(),
        'sites': standard_sites.copy(),
        'hold_vector': standard_hold.copy()
    }

    if len(group) == 2:
        p = group['physical_nonnegative']
        q = group['reserve_at_every_leg']

        if np.any(q['train'] > p['train']):
            raise RuntimeError('POLICY_TRAIN_CONTAINMENT_FAILED')

        if np.any(q['hold'] > p['hold']):
            raise RuntimeError('POLICY_HOLD_CONTAINMENT_FAILED')

        policy_checks.append({
            'soc': soc,
            'gain_matrix_equal': bool(
                np.array_equal(p['train'],q['train'])
            ),
            'holdout_gain_matrix_equal': bool(
                np.array_equal(p['hold'],q['hold'])
            ),
            'standard_site_maps_equal': bool(
                np.array_equal(p['sites'],q['sites'])
            ),
            'standard_hold_vectors_equal': bool(
                np.array_equal(p['hold_vector'],q['hold_vector'])
            ),
            'train_cells_reduced_by_reserve': int(
                np.count_nonzero(q['train'] < p['train'])
            ),
            'holdout_cells_reduced_by_reserve': int(
                np.count_nonzero(q['hold'] < p['hold'])
            )
        })

        del pending[soc]

    if len(records) == EXPECTED:
        raise SystemExit(STOP)


tree = ast.parse(X.read_text(encoding='utf-8'))

overrides = {
    'SOC_VALUES': SOC_GRID,
    'LOSS_VALUES': (.9,),
    'POLICIES': POLICY_GRID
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
    raise RuntimeError('GRID_OVERRIDE_LAYOUT_CHANGED')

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
                        id='__capture', ctx=ast.Load()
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

            return [node, ast.copy_location(hook,node)]

        return node

instrument = Instrument()
tree = instrument.visit(tree)
ast.fix_missing_locations(tree)

if instrument.matches != 1:
    raise RuntimeError('ENGINE_HOOK_LAYOUT_CHANGED')

env = {
    '__name__': '__main__',
    '__file__': str(X),
    '__capture': capture
}

print('========== STAGE21Y-7 SOC TRANSITION ==========',flush=True)

try:
    exec(compile(tree,str(X),'exec'),env)
except SystemExit as e:
    if e.code != STOP:
        raise

if len(records) != EXPECTED:
    raise RuntimeError(
        f'INCOMPLETE_GRID: {len(records)}/{EXPECTED}'
    )

if len(policy_checks) != len(SOC_GRID):
    raise RuntimeError('INCOMPLETE_POLICY_PAIRS')

if pending:
    raise RuntimeError('UNPAIRED_POLICY_RESULTS')

after = {
    str(p.relative_to(R)): sha(p)
    for p in (X,H,P)
}

if before != after:
    raise RuntimeError('SOURCE_HASH_CHANGED')

records.sort(key=lambda r:(r['soc'],r['policy']))
policy_checks.sort(key=lambda r:r['soc'])

O.mkdir(parents=True,exist_ok=True)

stamp = datetime.now(timezone.utc).strftime(
    '%Y%m%dT%H%M%S%fZ'
)

csv_path = O/f'stage21y7_reserve_soc_{stamp}.csv'
json_path = O/f'stage21y7_reserve_soc_{stamp}.json'

with csv_path.open('x',encoding='utf-8',newline='') as f:
    writer = csv.DictWriter(
        f,fieldnames=list(records[0])
    )
    writer.writeheader()
    writer.writerows(records)

report = {
    'stage':'21Y-7',
    'status':'PASS',
    'mask':'corridor_q75__equal164__rep00',
    'site_loss':.9,
    'profile':'scenario_M',
    'ports':1,
    'soc_grid':SOC_GRID,
    'rows':records,
    'policy_comparisons':policy_checks,
    'source_sha256':before,
    'holdout_used_for_fit':False,
    'notes':[
        'Read-only source execution with in-memory AST grid override',
        'One road mask and site replicate only',
        'Modelled station-incident feasibility, not field outcomes',
        'Reserve checks at modeled charging waypoints do not independently validate every physical mission leg'
    ]
}

with json_path.open('x',encoding='utf-8') as f:
    json.dump(report,f,indent=2,ensure_ascii=False)

print('========== STAGE21Y-7 SUMMARY ==========')
print('STATUS: PASS')
print('RESULT_ROWS:',len(records))

for r in records:
    print('SOC_RESULT:',json.dumps(r))

for r in policy_checks:
    print('POLICY_EQUALITY:',json.dumps(r))

print('REPORT:',json_path.relative_to(R))
print('CSV:',csv_path.relative_to(R))
print('SOURCE_HASHES_UNCHANGED: True')
print('STAGE21Y7_DONE')
