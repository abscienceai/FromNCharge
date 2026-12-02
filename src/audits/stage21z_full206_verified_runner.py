#!/usr/bin/env python3
"""Full-206 all-valid-edge, matched-training MILP certificate audit.

Does not modify original sources, publish, or modify manuscripts.
Requires original Stage21H shadow interface, Stage21Y9 preflight, original engine.
"""
from __future__ import annotations
import argparse, csv, hashlib, json, os, re, subprocess, sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
from scipy.optimize import milp, Bounds, LinearConstraint
from scipy.sparse import coo_matrix, csr_matrix
from scipy.optimize import linear_sum_assignment

R=Path('/home/msoylu/alper/FromNCharge')
O=R/'results/audits/stage21y'
RISK=R/'results/audits/stage21e/stage21e_scenario_risk_20261125T172032443962Z.csv'
S=R/'results/tables/stage16d_london_equal164_charge_mission_scenarios.csv'
H=R/'results/audits/stage21h/stage21h_raca_pilot.py'
X=R/'results/audits/stage21x/stage21x_soc_reserve.py'
E=R/'src/simulation/stage16d_equal164_singlemask.py'
EXPORT=R/'src/audits/stage21z_primary_export_32mask.py'
LEGACY=O/'stage21z_primary32_exactgain_20261128T053201105293Z'
CERT=O/'stage21z_allvalid_certificates_20261128T074053420504Z'
STOP='STAGE21Z_FULL206_CAPTURED'

def check(pred, why):
    if not pred: raise RuntimeError(why)

def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()

def csvrows(p):
    with p.open(newline='',encoding='utf-8-sig') as f: return list(csv.DictReader(f))

def ident(r):
    return (r['mask_id'], round(float(r['site_loss_fraction']),8),
            int(r['site_replicate']),int(r['ports_per_site']),
            r['vehicle_profile'],round(float(r['starting_soc']),8))

def lookup():
    for p in (RISK,S,H,X,E,EXPORT): check(p.is_file(),'REQUIRED_SOURCE_MISSING: '+str(p))
    from importlib.util import spec_from_file_location, module_from_spec
    spec=spec_from_file_location('stage21z_export_readonly',EXPORT)
    mod=module_from_spec(spec); spec.loader.exec_module(mod)
    _, hashes, _ = mod.source_check()
    check(hashes=={'stage21h':sha(H),'stage21x':sha(X),'stage16d':sha(E),'scenarios':sha(S)},
          'PREFLIGHT_SOURCE_HASH_MISMATCH')
    risk=csvrows(RISK); refs=csvrows(S)
    check(len(risk)==1024 and len(refs)==1056,'UNEXPECTED_PRIMARY_ROW_COUNTS')
    mixed=sorted((r for r in risk if int(r['mixed_station_outcomes'])==1),key=ident)
    check(len(mixed)==206 and len({ident(x) for x in mixed})==206,'MIXED_206_IDENTITY_FAILED')
    refmap=defaultdict(list)
    for row in refs:
        if row.get('reserve_policy')=='physical_nonnegative' and row.get('measured_source')=='EPFL':
            refmap[ident(row)].append(row)
    for row in mixed: check(len(refmap[ident(row)])==1,'MISSING_OR_AMBIGUOUS_REFERENCE: '+str(ident(row)))
    return mixed,refmap,{'risk':sha(RISK),'scenario':sha(S),'stage21h':sha(H),'stage21x':sha(X),'stage16d':sha(E),'export':sha(EXPORT)}

def vec(g,sites):
    n=g.shape[0]; v=np.zeros(n,dtype=np.int64)
    jj=np.flatnonzero(sites>=0)
    if len(jj):
        check(np.all(sites[jj]<g.shape[1]),'SITE_OUTSIDE_MATRIX')
        v[jj]=g[jj,sites[jj]]
    return v

def capture_case(row, ref, case_dir, hashes):
    """Use only the published H engine's target hook, not X's M-only replay logic."""
    mask,loss,rep,ports,profile,soc=ident(row)
    h0=H.read_text(encoding='utf-8')
    cut='\ndef record(loc):\n'
    check(h0.count(cut)==1,'H_RECORD_ANCHOR_CHANGED')
    replacements={'MASK':repr(mask),'LOSS':repr(loss),'REP':repr(rep),
                  'PORTS':repr(ports),'PROFILE':repr(profile),'SOC':repr(soc)}
    htxt=h0
    for key,val in replacements.items():
        pat=rf'^{key} = (?:[^\n]+)[ \t]*$'
        htxt,n=re.subn(pat,lambda _:f'{key} = {val}',htxt,flags=re.M)
        check(n==1,'H_CONSTANT_PATCH_FAILED_'+key+'_'+str(n))
    old_clause=("    or int(reference['refitted_charging_feasible'])\n"
                "       - int(reference['frozen_charging_feasible']) != 3\n"
                "    or int(stations['New Cross']['frozen_feasible']) != 11\n"
                "    or int(stations['New Cross']['refitted_feasible']) != 0\n")
    generic_clause=("    or sum(int(v['frozen_feasible']) for v in stations.values())\n"
                    "       != int(reference['frozen_charging_feasible'])\n"
                    "    or sum(int(v['refitted_feasible']) for v in stations.values())\n"
                    "       != int(reference['refitted_charging_feasible'])\n")
    check(htxt.count(old_clause)==1,'H_PILOT_REFERENCE_GATE_CHANGED')
    htxt=htxt.replace(old_clause,generic_clause,1)
    prefix=htxt.split(cut,1)[0]
    old_output="O = R / 'results/audits/stage21h'"
    check(prefix.count(old_output)==1,'H_OUTPUT_ROOT_ANCHOR_CHANGED')
    prefix=prefix.replace(old_output, f'O = R / {str(case_dir.relative_to(R))!r}',1)
    compile(prefix,str(H),'exec')
    # H creates `ns`, `hook` and `hash_before`; the original engine is not edited.
    env={'__name__':'__main__','__file__':str(H),
         'R':R,'H':H,'O':case_dir,'Path':Path,
         'np':np,'sys':sys,'os':os,'re':re,'hashlib':hashlib,
         'json':json,'datetime':datetime,'timezone':timezone,'csv':csv,
         'Counter':Counter,'linear_sum_assignment':linear_sum_assignment}
    exec(compile(prefix,str(H),'exec'),env)
    ns=env['ns']; hook=env['hook']; before=env['hash_before']
    check(isinstance(hook,(tuple,list)) and len(hook)>0,'H_INVALID_HOOK')
    check('main' in ns and 'exact' in ns and 'slot_matrix' in ns and 'gains_by_site' in ns,
          'H_MISSING_ENGINE_FUNCTIONS')
    captured=[]
    def take(loc):
        identity=(str(loc['mid']),round(float(loc['loss']),8),int(loc['rep']),
                  int(loc['ports']),str(loc['pname']),round(float(loc['soc']),8))
        check(identity==(mask,loss,rep,ports,profile,soc),
              'ENGINE_CAPTURE_WRONG_CONDITION:'+str(identity))
        check(not captured,'ENGINE_CAPTURE_DUPLICATE')
        entries=[(int(seed),np.flatnonzero(np.asarray(keep,dtype=bool)))
                 for ll,rr,seed,keep in loc['mask_items']
                 if round(float(ll),8)==loss and int(rr)==rep]
        check(len(entries)==1,'SITE_MASK_NOT_UNIQUE')
        seed,retained=entries[0]
        check(np.array_equal(retained,np.asarray(loc['retained'])), 'SITE_MASK_ENGINE_MISMATCH')
        profile_data=loc['profiles'][profile]
        battery=float(profile_data['battery_kwh'])
        check(battery>0,'INVALID_BATTERY')
        measured=float(loc['medians']['EPFL'])
        old=np.asarray(loc['out0']); oldback=np.asarray(loc['back0'])
        new=np.asarray(loc['out1']); newback=np.asarray(loc['back1'])
        n=len(loc['names'])
        check(n==101 and old.shape==new.shape==(n,357) and oldback.shape==newback.shape==(n,357),
              'ROUTE_MATRIX_SHAPES')
        oldvalid,oldfinish,oldslots=ns['slot_matrix'](old,oldback,retained,ports)
        valid,finish,slots=ns['slot_matrix'](new,newback,retained,ports)
        check(np.array_equal(oldslots,slots),'SLOT_SITE_MAP_DIFFERENT')
        oldvalid=np.asarray(oldvalid,dtype=bool)
        valid=np.asarray(valid,dtype=bool)
        finish=np.asarray(finish,dtype=float)
        slots=np.asarray(slots,dtype=np.int64)
        check(valid.shape==finish.shape==(n,len(slots)),'SLOT_MATRIX_SHAPES')
        cohorts=[]
        for d,c in ((loc['original'],'train_jan_sep'),
                    (loc['new'],'train_jan_sep'),
                    (loc['new'],'holdout_oct_dec')):
            key=(c,profile,soc)
            check(key in d,'MISSING_NATIVE_PROFILE_SOC_COHORT: '+str(key))
            cohorts.append(d[key])
        oldc,newc,holdc=cohorts
        gain=ns['gains_by_site']
        oldtrain=np.asarray(gain(oldc,profile_data,soc,measured,old,oldback,
                                 'physical_nonnegative'),dtype=np.int64)
        train=np.asarray(gain(newc,profile_data,soc,measured,new,newback,
                              'physical_nonnegative'),dtype=np.int64)
        hold=np.asarray(gain(holdc,profile_data,soc,measured,new,newback,
                             'physical_nonnegative'),dtype=np.int64)
        base=np.asarray(holdc['baseline'],dtype=np.int64)
        check(train.shape==hold.shape==oldtrain.shape and train.shape[0]==n,
              'GAIN_SHAPE_MISMATCH')
        check(len(base)==n,'BASELINE_LENGTH_MISMATCH')
        oldsites,oldindices=ns['exact'](oldvalid,oldfinish,oldslots,oldtrain)
        sites,indices=ns['exact'](valid,finish,slots,train)
        oldsites=np.asarray(oldsites,dtype=np.int64)
        oldindices=np.asarray(oldindices,dtype=np.int64)
        sites=np.asarray(sites,dtype=np.int64)
        indices=np.asarray(indices,dtype=np.int64)
        check(oldsites.shape==sites.shape==indices.shape==oldindices.shape==(n,),
              'OPTIMUM_VECTOR_SHAPE')
        check(np.all(indices>=-1) and np.all(indices<len(slots)),'BAD_SLOT_INDICES')
        taken=np.flatnonzero(indices>=0)
        check(len(set(indices[taken].tolist()))==len(taken),'DUPLICATE_OPTIMUM_SLOT')
        check(np.all(valid[taken,indices[taken]]),'OPTIMUM_INVALID_EDGE')
        check(np.array_equal(sites[taken],slots[indices[taken]]),'SLOT_SITE_REPLAY_FAILED')
        frozen=vec(hold,oldsites)
        for i,sl in enumerate(oldindices):
            if sl>=0 and not valid[i,sl]: frozen[i]=0
        stdhold=vec(hold,sites)
        stdtrain=vec(train,sites)
        target=int(stdtrain.sum())
        refit=int(base.sum()+stdhold.sum())
        frozen_total=int(base.sum()+frozen.sum())
        check(refit==int(ref['refitted_charging_feasible']) and
              frozen_total==int(ref['frozen_charging_feasible']),
              'REFERENCE_RECONCILIATION_FAILED:'+str((refit,frozen_total,ref['refitted_charging_feasible'],ref['frozen_charging_feasible'])))
        check(refit-frozen_total==int(row['net_gain_pairs']),
              'RISK_NET_GAIN_REPLAY_FAILED')
        check(bool(np.any(stdhold-frozen>0) and np.any(stdhold-frozen<0)),
              'RISK_MIXED_STATIONS_REPLAY_FAILED')
        check(np.all(np.isfinite(finish[valid])),'NONFINITE_VALID_FINISH')
        check(np.all((slots>=0)&(slots<train.shape[1])),'INVALID_SLOT_SITE_INDEX')
        names=np.asarray(loc['names'],dtype=str)
        check(len(set(names.tolist()))==n,'STATION_NAMES_DUPLICATE')
        if ref.get('site_seed') not in ('',None):
            check(int(ref['site_seed'])==seed,'SITE_SEED_MISMATCH')
        label=(f'{mask}|rep={rep}|loss={loss}|ports={ports}|profile={profile}|'
               f'SOC={soc}|physical_nonnegative|EPFL|trainJanSep_holdoutOctDec')
        inp=case_dir/'input.npz'
        np.savez_compressed(inp,valid=valid,finish=finish,slots=slots,
                            train_gain=train,holdout_gain=hold,standard_indices=indices,
                            frozen_holdout=frozen,base_holdout=base,station_names=names,
                            source_label=np.asarray(label))
        provenance={'status':'PASS','identity':label,'risk_source_sha256':hashes['risk'],
                    'scenario_source_sha256':hashes['scenario'],
                    'source_sha256':{k:hashes[k] for k in ('stage21h','stage21x','stage16d')},
                    'reference_training_gain':target,'refitted_holdout':refit,
                    'frozen_holdout':frozen_total,'site_seed':seed,
                    'holdout_used_to_select_assignment':False,
                    'input_sha256':sha(inp)}
        (case_dir/'provenance.json').write_text(json.dumps(provenance,indent=2))
        captured.append((inp,provenance))
        print('PRIMARY_INPUT_PASS:',label,'TRAIN:',target,
              'REFITTED:',refit,'FROZEN:',frozen_total,flush=True)
        raise SystemExit(STOP)
    def tracer(frame,event,arg):
        if event=='call' and frame.f_code is ns['main'].__code__:
            def line_trace(f,ev,unused):
                if ev=='line' and f.f_lineno==hook[0]: take(f.f_locals)
                return line_trace
            return line_trace
        return None
    prior_env=os.environ.get('FNCHARGE_16D_MASK_ID')
    try:
        os.environ['FNCHARGE_16D_MASK_ID']=mask
        sys.settrace(tracer)
        try: ns['main']()
        except SystemExit as e:
            if e.code!=STOP: raise
        finally: sys.settrace(None)
    finally:
        if prior_env is None: os.environ.pop('FNCHARGE_16D_MASK_ID',None)
        else: os.environ['FNCHARGE_16D_MASK_ID']=prior_env
    check(len(captured)==1,'ENGINE_CAPTURE_NOT_ONCE')
    check(sha(H)==hashes['stage21h'] and sha(X)==hashes['stage21x'] and
          sha(E)==hashes['stage16d'] and sha(S)==hashes['scenario'],
          'SOURCE_CHANGED_DURING_WORKER')
    for rel,oldhash in before.items():
        check(sha(R/rel)==oldhash, 'UPSTREAM_SOURCE_CHANGED: '+rel)
    return captured[0]

def certify(inp,seconds):
    with np.load(inp,allow_pickle=False) as z:
        valid=z['valid'].astype(bool);finish=z['finish'].astype(float)
        slots=z['slots'].astype(np.int64);train=z['train_gain'].astype(np.int64)
        hold=z['holdout_gain'].astype(np.int64);standard=z['standard_indices'].astype(np.int64)
        frozen=z['frozen_holdout'].astype(np.int64);base=z['base_holdout'].astype(np.int64)
    n,m=valid.shape
    check(n==101 and finish.shape==(n,m) and slots.shape==(m,) and
          train.shape==hold.shape and train.shape[0]==n and
          standard.shape==frozen.shape==base.shape==(n,), 'CERT_MATRIX_SHAPE_INVALID')
    check(np.all((slots>=0)&(slots<train.shape[1])),'CERT_SITE_MAPPING_INVALID')
    check(np.all(np.isfinite(finish[valid])),'CERT_COST_NONFINITE')
    check(np.all(train[:,slots][valid]>=0) and np.all(hold[:,slots][valid]>=0),
          'CERT_NEGATIVE_GAIN_UNSUPPORTED')
    assigned=np.flatnonzero(standard>=0)
    check(np.all(standard>=-1) and np.all(standard<m) and
          len(set(standard[assigned].tolist()))==len(assigned) and
          np.all(valid[assigned,standard[assigned]]),'CERT_INVALID_STANDARD')
    std_sites=slots[standard[assigned]]
    target=int(train[assigned,std_sites].sum())
    stdcost=float(finish[assigned,standard[assigned]].sum())
    cost_cap=stdcost+max(60.0,0.05*abs(stdcost))
    shold=np.zeros(n,dtype=np.int64);shold[assigned]=hold[assigned,std_sites]
    delta=shold-frozen
    check(np.any(delta>0) and np.any(delta<0),'CERT_NOT_MIXED')
    rr,cc=np.where(valid) # ALL edges, including zero-training-gain edges
    E=len(rr);ss=slots[cc];tg=train[rr,ss];hg=hold[rr,ss];fc=finish[rr,cc]
    j=np.arange(E)
    capacity=coo_matrix((np.ones(2*E),(np.r_[rr,n+cc],np.r_[j,j])),shape=(n+m,E)).tocsr()
    station=coo_matrix((hg.astype(float),(rr,j)),shape=(n,E)).tocsr()
    constraints=[LinearConstraint(capacity,np.zeros(n+m),np.ones(n+m)),
                 LinearConstraint(csr_matrix(tg.astype(float).reshape(1,-1)),[target],[target]),
                 LinearConstraint(csr_matrix(fc.reshape(1,-1)),[-np.inf],[cost_cap])]
    tests={}
    for test in ('NO_LOSS','NO_GAIN'):
        if test=='NO_LOSS': extra=LinearConstraint(station,frozen.astype(float),np.full(n,np.inf))
        else: extra=LinearConstraint(station,np.full(n,-np.inf),frozen.astype(float))
        solution=milp(c=np.zeros(E),integrality=np.ones(E,dtype=int),
                      bounds=Bounds(np.zeros(E),np.ones(E)),constraints=[*constraints,extra],
                      options={'time_limit':seconds,'mip_rel_gap':0.0})
        t={'solver_status':int(solution.status),'message':str(solution.message)[:250]}
        if solution.status==2: t['status']='PROVEN_INFEASIBLE'
        elif solution.x is None: t['status']='UNRESOLVED'
        else:
            xx=solution.x
            check(np.all((abs(xx)<1e-5)|(abs(xx-1)<1e-5)),'NONINTEGER_WITNESS')
            pick=np.flatnonzero(xx>0.5)
            check(len(set(rr[pick].tolist()))==len(pick) and
                  len(set(cc[pick].tolist()))==len(pick),'WITNESS_CAPACITY_ERROR')
            check(int(tg[pick].sum())==target,'WITNESS_TRAIN_ERROR')
            check(float(fc[pick].sum())<=cost_cap+1e-5,'WITNESS_COST_ERROR')
            h=np.bincount(rr[pick],weights=hg[pick],minlength=n)
            difference=h-frozen
            check(np.all(difference>=-1e-6) if test=='NO_LOSS' else
                  np.all(difference<=1e-6),'WITNESS_SIGN_ERROR')
            t.update(status='FEASIBLE_WITNESS',training_gain=target,
                     holdout_total=int(round(base.sum()+h.sum())),
                     training_cost=float(fc[pick].sum()),
                     zero_training_edges_used=int(sum(tg[pick]==0)),
                     selected_edges=[[int(rr[e]),int(cc[e])] for e in pick])
        tests[test]=t
    values=[tests[k]['status'] for k in ('NO_LOSS','NO_GAIN')]
    classification=('AVOIDABLE_ALL_VALID_EDGES' if 'FEASIBLE_WITNESS' in values else
                    'UNAVOIDABLE_ALL_VALID_EDGES' if values==['PROVEN_INFEASIBLE']*2 else
                    'UNRESOLVED')
    return {'classification':classification,'baseline_mixed':True,'tests':tests,
            'reference_training_gain':target,'baseline_holdout_total':int(base.sum()+shold.sum()),
            'frozen_holdout_total':int(base.sum()+frozen.sum()),
            'baseline_worst_loss':int(np.maximum(-delta,0).max()),
            'cost_cap':cost_cap,'valid_edges':int(E),'zero_train_edges':int(sum(tg==0))}

def worker(idx,outdir,seconds):
    mixed,refs,hashes=lookup()
    check(0<=idx<len(mixed),'BAD_INDEX')
    row=mixed[idx];ref=refs[ident(row)][0]
    out=Path(outdir).resolve()
    check(out.is_relative_to(O.resolve()) and not out.exists(),'UNSAFE_OR_EXISTING_WORKER_DIR')
    out.mkdir(parents=True,exist_ok=False)
    inp,provenance=capture_case(row,ref,out,hashes)
    result=certify(inp,seconds)
    result.update(identity=list(ident(row)),input_sha256=sha(inp),source_sha256=hashes,
                  provenance_sha256=sha(out/'provenance.json'))
    (out/'certificate.json').write_text(json.dumps(result,indent=2,ensure_ascii=False))
    print('CERT_RESULT:',ident(row),'CLASS:',result['classification'],
          'NO_LOSS:',result['tests']['NO_LOSS']['status'],
          'NO_GAIN:',result['tests']['NO_GAIN']['status'],flush=True)

def primary32_comparison(inp,mask):
    previous=LEGACY/f'{mask}_site1'/'input.npz'
    check(previous.is_file(),'LEGACY_NPZ_NOT_FOUND')
    with np.load(inp,allow_pickle=False) as new,np.load(previous,allow_pickle=False) as old:
        for name in ('valid','finish','slots','train_gain','holdout_gain',
                     'standard_indices','frozen_holdout','base_holdout','station_names'):
            check(np.array_equal(new[name],old[name]), 'LEGACY_REPLAY_MISMATCH_'+name)
    print('LEGACY_32_INPUT_REPLAY_PASS:',mask,flush=True)

def run_both(mode,seconds):
    mixed,refs,hashes=lookup()
    check(LEGACY.is_dir() and CERT.is_dir(),'LEGACY_RESULTS_NOT_FOUND')
    previous={}
    for p in CERT.glob('*.json'):
        if p.name=='summary.json':continue
        row=json.loads(p.read_text())
        if row.get('baseline_mixed'):
            check(row['classification'] in ('UNAVOIDABLE_ALL_VALID_EDGES','AVOIDABLE_ALL_VALID_EDGES'),
                  'OLD_CERT_NOT_FINAL')
            mask=p.stem
            oldinp=LEGACY/f'{mask}_site1'/'input.npz'
            check(oldinp.is_file() and row['input_sha256']==sha(oldinp),'OLD_CERT_INPUT_CHANGED')
            previous[mask]=row
    check(len(previous)==24,'EXPECTED_24_PROVEN_OLD_CASES')
    newdir=O/('stage21z_full206_v1_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    newdir.mkdir(parents=True,exist_ok=False)
    manifest={'status':'IN_PROGRESS','source_sha256':hashes,'total_mixed':206,
              'previous_24_allvalid_reused':True,'holdout_oracle_ex_post':True,
              'matched_training_gain_and_cost':True,'cases':[]}
    # One original 32-mask identity replay, one H/two-port, one M/50%/two-port,
    # and one H/no-loss condition. All must pass before bulk processing.
    def select(pred):
        hits=[i for i,r in enumerate(mixed) if pred(r)]
        check(bool(hits),'SMOKE_SELECTION_EMPTY')
        return hits[0]
    smoke=[select(lambda r:r['mask_id']=='corridor_q75__equal164__rep00' and
                  float(r['site_loss_fraction'])==0.9 and r['vehicle_profile']=='scenario_M' and
                  int(r['ports_per_site'])==1 and int(r['site_replicate'])==1),
           select(lambda r:r['vehicle_profile']=='scenario_H' and float(r['site_loss_fraction'])==0.9 and
                  int(r['ports_per_site'])==2),
           select(lambda r:r['vehicle_profile']=='scenario_M' and float(r['site_loss_fraction'])==0.5 and
                  int(r['ports_per_site'])==2),
           select(lambda r:r['vehicle_profile']=='scenario_H' and float(r['site_loss_fraction'])==0.0)]
    smoke=list(dict.fromkeys(smoke))
    check(len(smoke)==4,'SMOKE_NOT_FOUR_DISTINCT')
    print('========== FULL206 SOURCE AND SMOKE ==========',flush=True)
    print('PRECHECK: 206/206 UNIQUE REFERENCES; HASHES PASS',flush=True)
    def do_case(idx):
        row=mixed[idx]
        base=(f'{idx:03d}_'+row['mask_id']+'__L'+str(float(row['site_loss_fraction']))+
              '__R'+str(int(row['site_replicate']))+'__P'+str(int(row['ports_per_site']))+
              '__'+row['vehicle_profile'])
        casedir=newdir/base
        log=newdir/(base+'.log')
        with log.open('x') as fd:
            rc=subprocess.run([sys.executable,str(Path(__file__).resolve()),'--worker',str(idx),str(casedir),
                               '--time-limit',str(seconds)],cwd=R,stdout=fd,stderr=subprocess.STDOUT,check=False)
        if rc.returncode!=0:
            print('CASE_FAILED:',idx,ident(row),'LOG_TAIL:',log.read_text()[-8000:],flush=True)
            raise RuntimeError('CASE_WORKER_FAILED_'+str(idx))
        result=json.loads((casedir/'certificate.json').read_text())
        if idx==smoke[0]:primary32_comparison(casedir/'input.npz',row['mask_id'])
        print('CASE_RESULT:',idx,'CLASS:',result['classification'],
              'NO_LOSS:',result['tests']['NO_LOSS']['status'],
              'NO_GAIN:',result['tests']['NO_GAIN']['status'],flush=True)
        return {'identity':list(ident(row)),'classification':result['classification'],
                'certificate_path':str((casedir/'certificate.json').relative_to(R)),
                'input_sha256':result['input_sha256'],'source':'NEW'}
    finished={}
    for idx in smoke:finished[idx]=do_case(idx)
    print('SMOKE_STATUS: PASS',flush=True)
    if mode=='smoke':
        manifest.update(status='SMOKE_PASS',cases=list(finished.values()))
        (newdir/'summary.json').write_text(json.dumps(manifest,indent=2))
        print('SMOKE_REPORT:',newdir.relative_to(R),flush=True)
        return
    for idx,row in enumerate(mixed):
        if idx in finished: continue
        key=ident(row)
        if (row['vehicle_profile']=='scenario_M' and abs(float(row['starting_soc'])-.15)<1e-9
           and abs(float(row['site_loss_fraction'])-.9)<1e-9
           and int(row['ports_per_site'])==1 and int(row['site_replicate'])==1):
            old=previous.get(row['mask_id'])
            if old:
                finished[idx]={'identity':list(key),'classification':old['classification'],
                              'certificate_path':str((CERT/(row['mask_id']+'.json')).relative_to(R)),
                              'input_sha256':old['input_sha256'],'source':'VERIFIED_20261128_ALLVALID'}
                print('REUSED_VERIFIED:',idx,row['mask_id'],old['classification'],flush=True)
                continue
        print(f'RUNNING {len(finished)+1}/206:',key,flush=True)
        finished[idx]=do_case(idx)
        if len(finished)%10==0:
            snapshot={'status':'IN_PROGRESS','completed':len(finished),'counts':dict(Counter(
                       x['classification'] for x in finished.values()))}
            (newdir/'checkpoint.json').write_text(json.dumps(snapshot,indent=2))
    check(len(finished)==206,'NOT_ALL_206_CLASSIFIED')
    summary=dict(Counter(x['classification'] for x in finished.values()))
    manifest.update(status='PASS',counts=summary,cases=[finished[i] for i in range(206)])
    (newdir/'summary.json').write_text(json.dumps(manifest,indent=2))
    print('========== FULL206 FINAL ==========',flush=True)
    print('STATUS: PASS','MIXED_TOTAL: 206',flush=True)
    for k,v in sorted(summary.items()):print(k+':',v,flush=True)
    print('RESULT_DIR:',newdir.relative_to(R),flush=True)
    print('FULL206_ALLVALID_CERTIFICATES_DONE',flush=True)

def main():
    ap=argparse.ArgumentParser()
    g=ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--smoke',action='store_true')
    g.add_argument('--all',action='store_true')
    g.add_argument('--worker',nargs=2,metavar=('INDEX','OUTPUT'))
    ap.add_argument('--time-limit',type=int,default=30)
    args=ap.parse_args()
    check(5<=args.time_limit<=300,'TIME_LIMIT_OUT_OF_RANGE')
    if args.worker:worker(int(args.worker[0]),args.worker[1],args.time_limit)
    else:run_both('smoke' if args.smoke else 'all',args.time_limit)

if __name__=='__main__':main()
