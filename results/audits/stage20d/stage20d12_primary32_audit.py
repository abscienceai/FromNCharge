from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import csv, hashlib, json, math, statistics, sys

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
O = R / 'results/audits/stage20d'

F = {
    'original': T/'stage16d_london_equal164_charge_mission_scenarios.csv',
    'reconciled': O/'stage20d11_full_grid_reconciled_20261123T170639130178Z.csv',
    'audit11': O/'stage20d11_full_grid_audit_20261123T170639130178Z.json',
    'audit16f': T/'stage16f_london_manuscript_ready_audit.json',
    'audit16e': T/'stage16e_london_station_cluster_audit.json'
}

for name,p in F.items():
    if not p.is_file():
        sys.exit('STOP_MISSING: '+name+' '+str(p))

def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1048576),b''):
            h.update(b)
    return h.hexdigest()

def read(p):
    with p.open(newline='',encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))

def data(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))

def key(r):
    return (
        r['mask_id'],
        round(float(r['site_loss_fraction']),8),
        int(r['site_replicate']),
        int(r['ports_per_site']),
        r['vehicle_profile']
    )

before={n:sha(p) for n,p in F.items()}
source=read(F['original'])
rows=read(F['reconciled'])

a11=data(F['audit11'])
a16f=data(F['audit16f'])
a16e=data(F['audit16e'])

if a11.get('status')!='PASS':
    sys.exit('STOP_STAGE20D11_NOT_PASS')

original={key(r):r for r in source}
reconciled={key(r):r for r in rows}

if (
    len(original)!=1056
    or len(reconciled)!=1056
    or set(original)!=set(reconciled)
):
    sys.exit('STOP_SCENARIO_IDENTITY_MISMATCH')

for k,r in reconciled.items():
    old=original[k]

    if (
        r['road_variant']!=old['road_variant']
        or int(r['frozen_feasible'])!=int(old['frozen_charging_feasible'])
        or int(r['refitted_feasible'])!=int(old['refitted_charging_feasible'])
        or int(r['delta_pairs']) != (
            int(old['refitted_charging_feasible'])
            - int(old['frozen_charging_feasible'])
        )
    ):
        sys.exit('STOP_ORIGINAL_RECONCILIATION')

primary=[
    r for r in rows
    if r['road_variant']!='corridor_q50_repeat'
]
control=[
    r for r in rows
    if r['road_variant']=='corridor_q50_repeat'
]

expected_families={
    'original101','corridor_q25',
    'corridor_q50','corridor_q75'
}

if (
    len(primary)!=1024
    or len(control)!=32
    or len({r['mask_id'] for r in primary})!=32
    or len({r['mask_id'] for r in control})!=1
    or {r['road_variant'] for r in primary}!=expected_families
):
    sys.exit('STOP_PRIMARY_CONTROL_SEPARATION')

def describe(data_rows):
    values=[float(r['delta_pp']) for r in data_rows]
    signs=Counter(r['sign'] for r in data_rows)

    return {
        'scenarios':len(data_rows),
        'road_masks':len({r['mask_id'] for r in data_rows}),
        'positive':signs['POSITIVE'],
        'zero':signs['ZERO'],
        'negative':signs['NEGATIVE'],
        'mean_pp':statistics.mean(values),
        'median_pp':statistics.median(values),
        'minimum_pp':min(values),
        'maximum_pp':max(values),
        'both_station_gains_and_losses':sum(
            int(r['simultaneous_gain_and_loss'])
            for r in data_rows
        ),
        'positive_with_local_loss':sum(
            r['sign']=='POSITIVE'
            and int(r['gross_station_loss'])>0
            for r in data_rows
        ),
        'zero_with_offsetting_changes':sum(
            r['sign']=='ZERO'
            and int(r['gross_station_gain'])>0
            for r in data_rows
        ),
        'negative_with_local_gain':sum(
            r['sign']=='NEGATIVE'
            and int(r['gross_station_gain'])>0
            for r in data_rows
        )
    }

whole=describe(rows)
p=describe(primary)
c=describe(control)

def check_previous(field, observed):
    if field not in a16f:
        sys.exit('STOP_MISSING_16F_FIELD: '+field)

    expected=float(a16f[field])

    if abs(expected-observed)>0.000002:
        sys.exit(
            'STOP_16F_MISMATCH: '
            +field+' '+str((expected,observed))
        )

check_previous(
    'all33_refit_minus_frozen_mean_pp',
    whole['mean_pp']
)
check_previous(
    'primary32_refit_minus_frozen_mean_pp',
    p['mean_pp']
)

lo_field='primary32_cluster_p025_pp'
hi_field='primary32_cluster_p975_pp'

if lo_field not in a16f or hi_field not in a16f:
    sys.exit('STOP_MISSING_PRIMARY_BOOTSTRAP_INTERVAL')

lower=float(a16f[lo_field])
upper=float(a16f[hi_field])

if not (
    math.isfinite(lower)
    and math.isfinite(upper)
    and lower<=p['mean_pp']<=upper
):
    sys.exit('STOP_PRIMARY_INTERVAL_INCONSISTENCY')

print('='*70)
print('FROMNCHARGE STAGE 0.20D-12')
print('PRIMARY32 VERSUS REPEAT CONTROL')
print('='*70)

for label,result in [
    ('ALL33',whole),
    ('PRIMARY32',p),
    ('REPEAT_CONTROL',c)
]:
    print('\n['+label+']')

    for field,value in result.items():
        if isinstance(value,float):
            print(field.upper()+':',f'{value:.9f}')
        else:
            print(field.upper()+':',value)

print('\n[PRIMARY32 REPORTED BOOTSTRAP]')
print('RESAMPLING_UNIT:',a16e.get('resampling_unit'))
print('DESIGN:',a16e.get('bootstrap_design'))
print('P025_PP:',lower)
print('P975_PP:',upper)
print('INTERVAL_RECOMPUTED: NO')
print('ORIGINAL_16F_MEAN_REPRODUCED: YES')

print('\n[PRIMARY32 ROAD FAMILIES]')

by_road=defaultdict(list)
by_loss=defaultdict(list)

for r in primary:
    by_road[r['road_variant']].append(r)
    by_loss[r['site_loss_fraction']].append(r)

for family,group in sorted(by_road.items()):
    s=describe(group)
    print(
        family,
        'N=',s['scenarios'],
        'MASKS=',s['road_masks'],
        'POS/ZERO/NEG=',
        (s['positive'],s['zero'],s['negative']),
        'MEAN_PP=',round(s['mean_pp'],9),
        'POS_WITH_LOCAL_LOSS=',
        s['positive_with_local_loss']
    )

print('\n[PRIMARY32 INFRASTRUCTURE LOSS]')

for loss,group in sorted(
    by_loss.items(),key=lambda x:float(x[0])
):
    s=describe(group)
    print(
        'SITE_LOSS=',loss,
        'N=',s['scenarios'],
        'POS/ZERO/NEG=',
        (s['positive'],s['zero'],s['negative']),
        'MEAN_PP=',round(s['mean_pp'],9),
        'BOTH_STATION_GAINS_AND_LOSSES=',
        s['both_station_gains_and_losses']
    )

unchanged=all(
    sha(path)==before[name]
    for name,path in F.items()
)

status='PASS' if unchanged else 'REVIEW_REQUIRED'

O.mkdir(parents=True,exist_ok=True)

stamp=datetime.now(timezone.utc).strftime(
    '%Y%m%dT%H%M%S%fZ'
)

output=O/(
    'stage20d12_primary32_audit_'+stamp+'.json'
)

report={
    'stage':'0.20D-12',
    'status':status,
    'input_sha256':before,
    'all33':whole,
    'primary32':p,
    'repeat_control':c,
    'primary_road_families':{
        name:describe(group)
        for name,group in by_road.items()
    },
    'primary_site_loss':{
        name:describe(group)
        for name,group in by_loss.items()
    },
    'previous_16f_means_reproduced':True,
    'previous_primary32_bootstrap_interval_pp':[
        lower,upper
    ],
    'bootstrap_recomputed':False,
    'bootstrap_resampling_unit':
        a16e.get('resampling_unit'),
    'limitations':[
        'The 32 primary masks form a fixed scenario design.',
        'Station-cluster bootstrap does not resample road or site masks.',
        'Scenario repetitions do not represent independent missions.',
        'No real-world emergency EV outcome validation.'
    ]
}

with output.open('x',encoding='utf-8') as f:
    json.dump(
        report,f,indent=2,ensure_ascii=False
    )

print('\n[FINAL]')
print('STATUS:',status)
print('INPUT_FILES_UNCHANGED:',unchanged)
print('REPORT:',output.relative_to(R))
print('STAGE20D12_DONE')
