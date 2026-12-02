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
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()

def source_check():
    preflights = sorted(O.glob('stage21y9_multimask_preflight_*.json'))
    if not preflights:
        raise RuntimeError('MISSING_STAGE21Y9_PREFLIGHT')
    p = preflights[-1]
    data = json.loads(p.read_text(encoding='utf-8'))
    if data.get('status') != 'PASS' or len(data.get('planned_conditions', [])) != 24:
        raise RuntimeError('PREFLIGHT_NOT_PASS')
    source_files = {'stage21h': H, 'stage21x': X, 'stage16d': E, 'scenarios': S}
    hashes = {k: sha(v) for k, v in source_files.items()}
    if hashes != data.get('source_sha256'):
        raise RuntimeError('SOURCE_HASH_CHANGED_SINCE_PREFLIGHT')
    plan = data['planned_conditions']
    keys = {(x['mask_id'], int(x['site_replicate'])) for x in plan}
    if len(keys) != 12 or len(plan) != 24:
        raise RuntimeError('INVALID_PLAN_PAIRS')
    for mask, rep in keys:
        pairs = [x for x in plan if x['mask_id'] == mask and int(x['site_replicate']) == rep]
        if sorted((float(x['initial_soc']) for x in pairs)) != [0.17, 0.18]:
            raise RuntimeError('SOC_PLAN_INVALID')
        if any((x['reserve_policy'] != 'reserve_at_every_leg' or x['vehicle_profile'] != 'scenario_M' or float(x['site_loss']) != 0.9 or (int(x['ports']) != 1) for x in pairs)):
            raise RuntimeError('FIXED_CONFIG_INVALID')
    return (data, hashes, p)

def replace_exact(text, pattern, replacement, tag):
    result, count = re.subn(pattern, lambda _: replacement, text, flags=re.M)
    if count != 1:
        raise RuntimeError('SHADOW_PATCH_FAILED_' + tag + ': ' + str(count))
    return result

def run_worker(mask, rep, case_dir):
    pre, hashes, _ = source_check()
    import csv as _csv32
    _risk32 = R / 'results/audits/stage21e/stage21e_scenario_risk_20261125T172032443962Z.csv'
    with _risk32.open(newline='', encoding='utf-8-sig') as _file32:
        _rows32 = list(_csv32.DictReader(_file32))
    if len(_rows32) != 1024:
        raise RuntimeError('PRIMARY32_RISK_ROWS_NOT_1024')
    _allowed_masks32 = set()
    _families32 = {}
    for _row32 in _rows32:
        if abs(float(_row32['site_loss_fraction']) - 0.9) < 1e-09 and int(_row32['site_replicate']) == 1 and (int(_row32['ports_per_site']) == 1) and (_row32['vehicle_profile'] == 'scenario_M') and (abs(float(_row32['starting_soc']) - 0.15) < 1e-09):
            _name32 = _row32['mask_id']
            if _name32 in _allowed_masks32:
                raise RuntimeError('PRIMARY32_DUPLICATE_MASK_' + _name32)
            _allowed_masks32.add(_name32)
            _family32 = _row32['road_variant']
            _families32[_family32] = _families32.get(_family32, 0) + 1
    _expected32 = {'corridor_q25': 8, 'corridor_q50': 8, 'corridor_q75': 8, 'original101': 8}
    if len(_allowed_masks32) != 32 or _families32 != _expected32:
        raise RuntimeError('PRIMARY32_MASK_SET_NOT_VERIFIED: ' + str(_families32))
    allowed = {(_name32, 1) for _name32 in _allowed_masks32}
    if (mask, rep) not in allowed:
        raise RuntimeError('CASE_NOT_IN_PREDECLARED_PLAN')
    case_dir = Path(case_dir).resolve()
    if not case_dir.is_relative_to(O.resolve()):
        raise RuntimeError('UNSAFE_OUTPUT_DIR')
    case_dir.mkdir(parents=True, exist_ok=False)
    h_text = H.read_text(encoding='utf-8')
    h_text = replace_exact(h_text, "^MASK = 'corridor_q75__equal164__rep00'[ \\t]*$", f'MASK = {mask!r}', 'MASK')
    h_text = replace_exact(h_text, '^REP = 1[ \\t]*$', f'REP = {rep}', 'REP')
    fixed_reference_clause = "    or int(reference['refitted_charging_feasible'])\n       - int(reference['frozen_charging_feasible']) != 3\n    or int(stations['New Cross']['frozen_feasible']) != 11\n    or int(stations['New Cross']['refitted_feasible']) != 0\n"
    generic_reference_clause = "    or sum(int(v['frozen_feasible']) for v in stations.values())\n       != int(reference['frozen_charging_feasible'])\n    or sum(int(v['refitted_feasible']) for v in stations.values())\n       != int(reference['refitted_charging_feasible'])\n"
    if h_text.count(fixed_reference_clause) != 1:
        raise RuntimeError('UNEXPECTED_STAGE21H_REFERENCE_GATE')
    h_text = h_text.replace(fixed_reference_clause, generic_reference_clause, 1)
    ast.parse(h_text, filename=str(H))
    shadow_h = case_dir / 'shadow_stage21h.py'
    shadow_h.write_text(h_text, encoding='utf-8')
    x_ast = ast.parse(X.read_text(encoding='utf-8'), filename=str(X))
    counts = Counter()
    shadow_output = str(case_dir.relative_to(R)).replace('\\', '/')
    new_output_literal = f'O = R / {shadow_output!r}'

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
            if len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                name = node.targets[0].id
                replace = {'SOC_VALUES': (0.17, 0.18), 'LOSS_VALUES': (0.9,), 'POLICIES': ('reserve_at_every_leg',)}
                if name in replace:
                    node.value = ast.parse(repr(replace[name]), mode='eval').body
                    counts[name] += 1
                elif name == 'H' and (not self.in_record):
                    node.value = ast.Call(func=ast.Name(id='Path', ctx=ast.Load()), args=[ast.Constant(value=str(shadow_h))], keywords=[])
                    counts['H'] += 1
                elif self.in_record and name == 'mm' and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name) and (node.value.func.id == 'minimax'):
                    counts['HOOK'] += 1
                    call = ast.Expr(value=ast.Call(func=ast.Name(id='__capture', ctx=ast.Load()), args=[ast.Call(func=ast.Name(id='locals', ctx=ast.Load()), args=[], keywords=[])], keywords=[]))
                    return [node, ast.copy_location(call, node)]
            return node

        def visit_Constant(self, node):
            if node.value == "O = R / 'results/audits/stage21x'":
                counts['OUTPUT_STRING'] += 1
                return ast.copy_location(ast.Constant(value=new_output_literal), node)
            return node

        def visit_Compare(self, node):
            self.generic_visit(node)
            if len(node.ops) == 1 and isinstance(node.ops[0], ast.NotEq) and isinstance(node.left, ast.Tuple) and ([x.id if isinstance(x, ast.Name) else None for x in node.left.elts] == ['MASK', 'LOSS', 'REP', 'PORTS', 'PROFILE', 'SOC']):
                node.comparators = [ast.parse(repr((mask, 0.9, rep, 1, 'scenario_M', 0.15)), mode='eval').body]
                counts['PILOT_IDENTITY'] += 1
            if self.in_record and len(node.ops) == 1 and isinstance(node.ops[0], ast.Eq) and isinstance(node.left, ast.Call) and isinstance(node.left.func, ast.Name) and (node.left.func.id == 'int') and (len(node.left.args) == 1) and isinstance(node.left.args[0], ast.Name) and (node.left.args[0].id == 'rep') and (len(node.comparators) == 1) and isinstance(node.comparators[0], ast.Constant) and (node.comparators[0].value == 1):
                node.comparators = [ast.Name(id='REP', ctx=ast.Load())]
                counts['REPLICATE_FILTER'] += 1
            return node
    x_ast = Transform().visit(x_ast)
    primary_patch_counts = {'SOC_VALUES': 0, 'POLICIES': 0}
    for node in ast.walk(x_ast):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            if isinstance(node.targets[0], ast.Name):
                key = node.targets[0].id
                if key in primary_patch_counts:
                    primary_patch_counts[key] += 1
                    value = '(0.15,)' if key == 'SOC_VALUES' else "('physical_nonnegative',)"
                    node.value = ast.parse(value, mode='eval').body
    if primary_patch_counts != {'SOC_VALUES': 1, 'POLICIES': 1}:
        raise RuntimeError('PRIMARY_GRID_PATCH_FAILED')
    ast.fix_missing_locations(x_ast)
    required = {'SOC_VALUES', 'LOSS_VALUES', 'POLICIES', 'H', 'HOOK', 'OUTPUT_STRING', 'PILOT_IDENTITY', 'REPLICATE_FILTER'}
    if counts != Counter({k: 1 for k in required}):
        raise RuntimeError('UNSAFE_ENGINE_TRANSFORM_COUNTS: ' + repr(dict(counts)))
    rows = []

    def vec(g, s):
        out = np.zeros(len(s), dtype=np.int64)
        ok = np.flatnonzero(s >= 0)
        out[ok] = g[ok, s[ok]]
        return out

    def capture(v):
        if round(float(v.get('loss', -1)), 5) != 0.9 or v.get('policy') != 'physical_nonnegative' or round(float(v.get('soc', -1)), 5) != 0.15:
            return
        if (case_dir / 'input.npz').exists():
            raise RuntimeError('DUPLICATE_CAPTURE')
        train = np.asarray(v['new_train'], dtype=np.int64)
        hold = np.asarray(v['new_hold'], dtype=np.int64)
        frozen = np.asarray(v['frozen_hold'], dtype=np.int64)
        base = np.asarray(v['base'], dtype=np.int64)
        valid = np.asarray(v['valid'], dtype=bool)
        finish = np.asarray(v['finish'], dtype=float)
        slots = np.asarray(v['slots'], dtype=np.int64)
        idx = np.asarray(v['standard_indices'], dtype=np.int64)
        names = np.asarray(v['loc']['names'], dtype=str)
        n, m = valid.shape
        if not (n == 101 and len(set(names.tolist())) == n and (train.shape == hold.shape) and (train.shape[0] == n) and (valid.shape == finish.shape) and (slots.shape == (m,)) and (idx.shape == (n,)) and (frozen.shape == (n,)) and (base.shape == (n,))):
            raise RuntimeError('PRIMARY_MATRIX_SHAPES')
        chosen = np.flatnonzero(idx >= 0)
        if np.any(idx < -1) or np.any(idx >= m) or len(np.unique(idx[chosen])) != len(chosen) or np.any(~valid[chosen, idx[chosen]]):
            raise RuntimeError('INVALID_STANDARD_ASSIGNMENT')
        sites = slots[idx[chosen]]
        if np.any(train[chosen, sites] <= 0):
            raise RuntimeError('ZERO_GAIN_ASSIGNED')
        if np.any(~np.isfinite(finish[valid])):
            raise RuntimeError('NONFINITE_FINISH')
        G = int(train[chosen, sites].sum())
        H = int(base.sum() + hold[chosen, sites].sum())
        F = int(base.sum() + frozen.sum())
        if G != int(v['max_gain']):
            raise RuntimeError('TRAIN_GAIN_REPLAY')
        import csv
        with S.open(newline='', encoding='utf-8-sig') as f:
            references = [r for r in csv.DictReader(f) if r['mask_id'] == mask and int(r['site_replicate']) == rep and (abs(float(r['site_loss_fraction']) - 0.9) < 1e-09) and (int(r['ports_per_site']) == 1) and (r['vehicle_profile'] == 'scenario_M')]
        if len(references) != 1:
            raise RuntimeError('REFERENCE_IDENTITY')
        ref = references[0]
        if abs(float(ref['starting_soc']) - 0.15) > 1e-09 or ref['reserve_policy'] != 'physical_nonnegative' or ref['measured_source'] != 'EPFL' or (H != int(ref['refitted_charging_feasible'])) or (F != int(ref['frozen_charging_feasible'])):
            raise RuntimeError('REFERENCE_RECONCILIATION_FAILED: ' + str((G, H, F)))
        label = f'{mask}|rep={rep}|loss=.9|ports=1|M|SOC=.15|physical_nonnegative|EPFL|trainJanSep_holdoutOctDec'
        np.savez_compressed(case_dir / 'input.npz', valid=valid, finish=finish, slots=slots, train_gain=train, holdout_gain=hold, standard_indices=idx, frozen_holdout=frozen, base_holdout=base, station_names=names, source_label=np.asarray(label))
        provenance = {'status': 'PASS', 'identity': label, 'training_gain': G, 'refitted_holdout': H, 'frozen_holdout': F, 'site_seed': ref['site_seed'], 'source_sha256': hashes, 'input_sha256': sha(case_dir / 'input.npz'), 'holdout_used_to_select_assignment': False}
        with (case_dir / 'provenance.json').open('x', encoding='utf-8') as f:
            json.dump(provenance, f, indent=2)
        print('PRIMARY_INPUT_PASS:', label, 'TRAIN:', G, 'REFITTED:', H, 'FROZEN:', F, flush=True)
        raise SystemExit(STOP)
    env = {'__name__': '__main__', '__file__': str(X), '__capture': capture}
    try:
        exec(compile(x_ast, str(X), 'exec'), env)
    except SystemExit as e:
        if e.code != STOP:
            raise
    _, after, _ = source_check()
    if hashes != after:
        raise RuntimeError('SOURCE_HASH_CHANGED')
    if not (case_dir / 'input.npz').is_file():
        raise RuntimeError('INPUT_NOT_SAVED')
    if not (case_dir / 'provenance.json').is_file():
        raise RuntimeError('PROVENANCE_NOT_SAVED')
    print('PRIMARY_EXPORT_COMPLETE:', mask, rep, flush=True)

def run_driver(mode):
    pre, hashes, _ = source_check()
    pairs = sorted({(x['mask_id'], int(x['site_replicate'])) for x in pre['planned_conditions']})
    if mode == 'smoke':
        pairs = [('corridor_q75__equal164__rep00', 1), ('corridor_q25__equal164__rep00', 2)]
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    run_dir = O / f'stage21y10_{mode}_{stamp}'
    run_dir.mkdir(parents=True, exist_ok=False)
    print('========== STAGE21Y10', mode.upper(), '==========', flush=True)
    print('CONDITIONS:', len(pairs) * 2, flush=True)
    summaries = []
    for k, (mask, rep) in enumerate(pairs, 1):
        case_dir = run_dir / f'{mask}_site{rep}'
        log = run_dir / f'case_{k:02d}.log'
        print(f'RUNNING {k}/{len(pairs)}: {mask} rep={rep}', flush=True)
        with log.open('x', encoding='utf-8') as f:
            status = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--worker', mask, str(rep), str(case_dir)], cwd=str(R), stdout=f, stderr=subprocess.STDOUT, check=False)
        if status.returncode != 0:
            print('CASE_FAILED:', mask, rep, 'CODE:', status.returncode, flush=True)
            print('LOG_TAIL:', log.read_text()[-7000:], flush=True)
            raise SystemExit(1)
        case = json.loads((case_dir / 'case_result.json').read_text())
        if case['status'] != 'PASS':
            raise RuntimeError('WORKER_STATUS_NOT_PASS')
        summaries.extend(case['rows'])
        for row in case['rows']:
            print('RESULT:', json.dumps(row, sort_keys=True), flush=True)
    result = {'stage': '21Y-10', 'status': 'PASS', 'mode': mode, 'planned_pairs': len(pairs), 'completed_rows': len(summaries), 'rows': summaries, 'source_sha256': hashes, 'exploratory_soc_after_holdout_review': True, 'same_holdout_incidents_across_masks': True, 'not_1024_primary_grid': True}
    path = run_dir / 'summary.json'
    with path.open('x', encoding='utf-8') as f:
        json.dump(result, f, indent=2)
    print('========== STAGE21Y10 FINAL ==========', flush=True)
    print('STATUS: PASS', flush=True)
    print('RESULT_ROWS:', len(summaries), flush=True)
    print('REPORT:', path.relative_to(R), flush=True)
    print('STAGE21Y10_DONE', flush=True)
if __name__ == '__main__':
    p = argparse.ArgumentParser()
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument('--smoke', action='store_true')
    group.add_argument('--all', action='store_true')
    group.add_argument('--worker', nargs=3, metavar=('MASK', 'REP', 'OUTPUT_DIR'))
    args = p.parse_args()
    if args.worker:
        run_worker(args.worker[0], int(args.worker[1]), args.worker[2])
    else:
        run_driver('smoke' if args.smoke else 'all')
