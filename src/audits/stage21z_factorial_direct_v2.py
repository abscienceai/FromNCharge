#!/usr/bin/env python3
"""206 cases x 5 gain gaps x 2 cost margins x 2 signs x 2 solvers."""
import importlib.util, hashlib, json, math, os, argparse
from pathlib import Path
from collections import Counter
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING
import numpy as np
from scipy.optimize import milp, Bounds, LinearConstraint
from scipy.sparse import csr_matrix
from ortools.sat.python import cp_model

ROOT=Path('/home/msoylu/alper/FromNCharge')
ENGINE=ROOT/'src/audits/stage21z_independent_cpsat_direct.py'
OUT=ROOT/'results/audits/stage21y/stage21z_factorial_crosssolver_v2'
GAPS=(0,1,2,5,10)
FACTORS=(1,2)
SIGNS=('NO_LOSS','NO_GAIN')
KNOWN={(0,1):152,(1,1):112,(2,1):96,(5,1):63,
       (10,1):38,(0,2):152,(2,2):96}

def require(test,msg):
    if not test:
        raise RuntimeError(msg)

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def save(p,obj):
    t=p.with_suffix('.tmp')
    t.write_text(json.dumps(obj,indent=2))
    os.replace(t,p)

def witness(d,idx,sign,lo,cap):
    rows=d['rr'][idx].astype(int)
    cols=d['cc'][idx].astype(int)
    require(
        len(set(rows))==len(idx) and len(set(cols))==len(idx),
        'CAPACITY_WITNESS_FAILED'
    )
    gain=int(round(d['tg'][idx].sum()))
    cost=math.fsum(float(d['fc'][k]) for k in idx)
    hold=np.bincount(
        rows,weights=d['hg'][idx],minlength=d['n']
    )
    require(
        lo<=gain<=d['train_total'],
        'GAIN_WITNESS_FAILED'
    )
    ok=(
        np.all(hold>=d['frozen'])
        if sign=='NO_LOSS'
        else np.all(hold<=d['frozen'])
    )
    require(bool(ok),'SIGN_WITNESS_FAILED')
    return dict(
        gain=gain,cost=cost,
        valid_cost=(cost<=cap+1e-7),
        edges=len(idx)
    )

def highs(d,sign,lo,cap,seconds):
    n,m,E=d['n'],d['m'],d['E']
    frozen=d['frozen'].astype(float)
    con=[
        LinearConstraint(
            d['cap'],np.zeros(n+m),np.ones(n+m)
        ),
        LinearConstraint(
            csr_matrix(d['tg'].reshape(1,-1)),
            [lo],[d['train_total']]
        ),
        LinearConstraint(
            csr_matrix(d['fc'].reshape(1,-1)),
            [-np.inf],[cap]
        ),
        LinearConstraint(
            d['station_h'],
            frozen if sign=='NO_LOSS' else np.full(n,-np.inf),
            np.full(n,np.inf) if sign=='NO_LOSS' else frozen
        )
    ]
    r=milp(
        c=np.zeros(E),
        integrality=np.ones(E),
        bounds=Bounds(np.zeros(E),np.ones(E)),
        constraints=con,
        options={
            'time_limit':float(seconds),
            'mip_rel_gap':0.0
        }
    )
    if r.status==2:
        return {'verdict':'INFEASIBLE','status':int(r.status)}
    if r.x is None:
        return {'verdict':'UNRESOLVED','status':int(r.status)}
    if not np.all((abs(r.x)<1e-5)|(abs(r.x-1)<1e-5)):
        return {'verdict':'UNRESOLVED','status':int(r.status)}
    w=witness(
        d,np.flatnonzero(r.x>.5),sign,lo,cap
    )
    return dict(
        verdict='WITNESS' if w['valid_cost']
                else 'UNRESOLVED_COST',
        status=int(r.status),**w
    )

def cpsat(d,sign,lo,cap,seconds,workers):
    n,m,E=d['n'],d['m'],d['E']
    model=cp_model.CpModel()
    x=[model.NewBoolVar('x'+str(k)) for k in range(E)]

    for mat in (d['rr'],d['cc']):
        groups={}
        for k,v in enumerate(mat):
            groups.setdefault(int(v),[]).append(k)
        for ids in groups.values():
            model.AddAtMostOne(x[k] for k in ids)

    g=sum(int(d['tg'][k])*x[k] for k in range(E))
    model.Add(g>=lo)
    model.Add(g<=d['train_total'])

    q=Decimal(1000000)
    costints=[
        int(
            (Decimal.from_float(float(c))*q)
            .to_integral_value(rounding=ROUND_FLOOR)
        )
        for c in d['fc']
    ]
    ceiling=int(
        (Decimal.from_float(float(cap))*q)
        .to_integral_value(rounding=ROUND_CEILING)
    )
    require(
        max(costints,default=0)*101<2**62
        and min(costints,default=0)>=0,
        'COST_RANGE'
    )
    model.Add(
        sum(costints[k]*x[k] for k in range(E))<=ceiling
    )

    groups={}
    for k,s in enumerate(d['rr']):
        groups.setdefault(int(s),[]).append(k)

    for i in range(n):
        h=sum(
            int(d['hg'][k])*x[k]
            for k in groups.get(i,[])
        )
        if sign=='NO_LOSS':
            model.Add(h>=int(d['frozen'][i]))
        else:
            model.Add(h<=int(d['frozen'][i]))

    solver=cp_model.CpSolver()
    solver.parameters.max_time_in_seconds=float(seconds)
    solver.parameters.num_search_workers=workers
    solver.parameters.random_seed=0
    status=solver.Solve(model)

    if status==cp_model.INFEASIBLE:
        return {
            'verdict':'INFEASIBLE',
            'status':solver.StatusName(status)
        }

    if status not in (cp_model.FEASIBLE,cp_model.OPTIMAL):
        return {
            'verdict':'UNRESOLVED',
            'status':solver.StatusName(status)
        }

    ids=np.array([
        k for k in range(E)
        if solver.BooleanValue(x[k])
    ],dtype=int)

    w=witness(d,ids,sign,lo,cap)
    return dict(
        verdict='WITNESS' if w['valid_cost']
                else 'UNRESOLVED_ROUNDING',
        status=solver.StatusName(status),**w
    )


def adapt_matrix(e, inp):
    from scipy.sparse import coo_matrix

    n,m,rr,cc,tg,hg,fc,target,_,frozen = e.build_matrix(inp)

    with np.load(inp, allow_pickle=False) as z:
        std = z["standard_indices"].astype(int)
        finish = z["finish"].astype(float)

    assigned = np.flatnonzero(std >= 0)
    standard_cost = float(finish[assigned,std[assigned]].sum())

    E = len(rr)
    j = np.arange(E)

    cap = coo_matrix(
        (np.ones(2*E), (np.r_[rr,n+cc], np.r_[j,j])),
        shape=(n+m,E)
    ).tocsr()

    station_h = coo_matrix(
        (hg,(rr,j)),shape=(n,E)
    ).tocsr()

    return dict(
        n=n,m=m,E=E,rr=rr,cc=cc,
        tg=tg,hg=hg,fc=fc,
        cap=cap,station_h=station_h,
        frozen=frozen,train_total=target,
        standard_cost=standard_cost
    )

def main(args):
    spec=importlib.util.spec_from_file_location(
        'engine',ENGINE
    )
    e=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(e)

    cases=e.get_cases()
    source_hash=sha(e.FULL)
    script_hash=sha(Path(__file__))
    OUT.mkdir(parents=True,exist_ok=True)

    print(
        'PLAN:',args.max_cases,
        'cases; scenarios=10; signs=2; solvers=2',
        flush=True
    )

    for index,case in enumerate(
        cases[:args.max_cases],1
    ):
        inp,_,_=e.get_input(case)
        cert=ROOT/case['certificate_path']

        sig=dict(
            identity=case['identity'],
            input_hash=sha(inp),
            cert_hash=sha(cert),
            source_hash=source_hash,
            script_hash=script_hash
        )

        path=OUT/f'case_{index:03d}.json'
        rec=(
            json.loads(path.read_text())
            if path.exists()
            else {**sig,'scenarios':{}}
        )

        require(
            all(rec.get(k)==v for k,v in sig.items()),
            'CHECKPOINT_HASH_MISMATCH'
        )

        d=adapt_matrix(e,inp)

        for gap in GAPS:
            for factor in FACTORS:
                key=f'gap{gap}_cost{factor}'

                if (
                    key in rec['scenarios']
                    and rec['scenarios'][key]['class']
                    !='UNRESOLVED'
                ):
                    continue

                low=max(0,d['train_total']-gap)
                cap=(
                    d['standard_cost']
                    +factor*max(
                        60.0,
                        0.05*abs(d['standard_cost'])
                    )
                )

                results={}

                for sign in SIGNS:
                    a=highs(
                        d,sign,low,cap,args.seconds
                    )
                    b=cpsat(
                        d,sign,low,cap,
                        args.seconds,args.workers
                    )

                    require(
                        not (
                            (
                                a['verdict']=='INFEASIBLE'
                                and b['verdict']=='WITNESS'
                            )
                            or (
                                b['verdict']=='INFEASIBLE'
                                and a['verdict']=='WITNESS'
                            )
                        ),
                        f'CONTRADICTION: case={index}, '
                        f'gap={gap}, factor={factor}, sign={sign}'
                    )

                    verdict=(
                        a['verdict']
                        if a['verdict']==b['verdict']
                        else 'UNRESOLVED'
                    )

                    if verdict not in (
                        'WITNESS','INFEASIBLE'
                    ):
                        verdict='UNRESOLVED'

                    results[sign]=dict(
                        HiGHS=a,
                        CP_SAT=b,
                        agreement=verdict
                    )

                nl,ng=(
                    results[k]['agreement']
                    for k in SIGNS
                )

                cls=(
                    'UNAVOIDABLE'
                    if nl==ng=='INFEASIBLE'
                    else (
                        'AVOIDABLE'
                        if 'WITNESS' in (nl,ng)
                        and 'UNRESOLVED' not in (nl,ng)
                        else 'UNRESOLVED'
                    )
                )

                rec['scenarios'][key]=dict(
                    gap=gap,
                    cost_factor=factor,
                    classification=cls,
                    class_label=(
                        'nonmixed feasible'
                        if cls=='AVOIDABLE'
                        else cls
                    ),
                    tests=results,
                    **{'class':cls}
                )

                save(path,rec)

                print(
                    f'CASE {index:03d}/{args.max_cases}',
                    f'gap={gap}',
                    f'cost={factor}',
                    f'NO_LOSS={nl}',
                    f'NO_GAIN={ng}',
                    f'CLASS={cls}',
                    flush=True
                )

        print(
            'CASE_COMPLETE:',
            index,'/',args.max_cases,
            flush=True
        )

    counts={}
    unresolved=0

    for gap in GAPS:
        for factor in FACTORS:
            key=f'gap{gap}_cost{factor}'
            c=Counter()

            for i in range(1,args.max_cases+1):
                r=json.loads(
                    (OUT/f'case_{i:03d}.json').read_text()
                )
                c[r['scenarios'][key]['class']]+=1

            counts[key]=dict(c)
            unresolved+=c['UNRESOLVED']

    if args.max_cases==206 and not unresolved:
        for (gap,factor),expected in KNOWN.items():
            require(
                counts[
                    f'gap{gap}_cost{factor}'
                ].get('UNAVOIDABLE',0)==expected,
                'KNOWN_COUNT_MISMATCH'
            )

        for i in range(1,207):
            r=json.loads(
                (OUT/f'case_{i:03d}.json').read_text()
            )

            for sign in SIGNS:
                for g in GAPS:
                    for f in FACTORS:
                        s=r['scenarios'][
                            f'gap{g}_cost{f}'
                        ]['tests'][sign]['agreement']

                        if s!='WITNESS':
                            continue

                        for gg in GAPS:
                            for ff in FACTORS:
                                if gg>=g and ff>=f:
                                    require(
                                        r['scenarios'][
                                            f'gap{gg}_cost{ff}'
                                        ]['tests'][sign][
                                            'agreement'
                                        ]=='WITNESS',
                                        'MONOTONICITY_FAILURE'
                                    )

    status=(
        'PASS'
        if args.max_cases==206 and not unresolved
        else (
            'SMOKE_COMPLETE'
            if not unresolved
            else 'UNRESOLVED'
        )
    )

    report=dict(
        status=status,
        cases=args.max_cases,
        direct_solver_tests=args.max_cases*40,
        counts=counts,
        unknown_cells=unresolved,
        source_index_sha256=source_hash,
        script_sha256=script_hash
    )

    save(
        OUT/(
            'summary.json'
            if args.max_cases==206
            else 'smoke_summary.json'
        ),
        report
    )

    print('====== FACTORIAL FINAL ======',flush=True)
    print(
        'STATUS:',status,
        'CASES:',args.max_cases,
        'SOLVES:',args.max_cases*40,
        flush=True
    )

    for k,v in counts.items():
        print(k,v,flush=True)

    if status=='UNRESOLVED':
        raise SystemExit(2)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument(
        '--max-cases',type=int,default=206
    )
    p.add_argument(
        '--seconds',type=int,default=90
    )
    p.add_argument(
        '--workers',type=int,default=4
    )
    a=p.parse_args()

    require(
        1<=a.max_cases<=206
        and 5<=a.seconds<=600
        and 1<=a.workers<=16,
        'INVALID_ARGUMENTS'
    )
    main(a)
