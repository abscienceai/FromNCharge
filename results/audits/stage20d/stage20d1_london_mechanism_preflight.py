from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import csv, hashlib, json, re, sys

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
O = R / 'results/audits/stage20d'

F = {
    'scenarios': T/'stage16d_london_equal164_charge_mission_scenarios.csv',
    'stations': T/'stage16d_london_equal164_station_outcomes.csv',
    'mask_summary': T/'stage16cb_london_equal164_closure_summary.csv',
    'holdout_manifest': T/'stage16cc_london_holdout_identity_manifest.csv',
    'audit16d': T/'stage16d_london_equal164_charge_mission_audit.json',
    'audit16f': T/'stage16f_london_manuscript_ready_audit.json',
    'script16d': R/'src/simulation/stage16d_equal164_singlemask.py',
}

for name, path in F.items():
    if not path.is_file():
        sys.exit('STOP_MISSING: '+name+' '+str(path))

def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for x in iter(lambda:f.read(1048576),b''):
            h.update(x)
    return h.hexdigest()

def read(path):
    with path.open(newline='',encoding='utf-8-sig') as f:
        r=csv.DictReader(f)
        return list(r), r.fieldnames or []

def number(row,col):
    try:
        return float(row[col])
    except (KeyError,ValueError,TypeError):
        sys.exit('STOP_INVALID_NUMBER: '+col+' '+str(row)[:180])

def key(row, fields):
    return tuple(str(row[x]).strip() for x in fields)

initial={name:sha(path) for name,path in F.items()}

S, scols=read(F['scenarios'])
P, pcols=read(F['stations'])
M, mcols=read(F['mask_summary'])
H, hcols=read(F['holdout_manifest'])

A=json.loads(F['audit16d'].read_text(encoding='utf-8-sig'))
B=json.loads(F['audit16f'].read_text(encoding='utf-8-sig'))

required=(
    'mask_id','road_variant','site_loss_fraction',
    'site_replicate','ports_per_site','vehicle_profile',
    'starting_soc','measured_source','reserve_policy',
    'holdout_pairs','frozen_charging_feasible',
    'refitted_charging_feasible','refit_vs_frozen_pp'
)

if any(x not in scols for x in required):
    sys.exit('STOP_SCENARIO_SCHEMA: '+str(
        [x for x in required if x not in scols]
    ))

print('='*68)
print('FROMNCHARGE STAGE 0.20D-1: LONDON MECHANISM AUDIT')
print('='*68)

print('\n[1] UPSTREAM FILE INTEGRITY')

for field, name in [
    ('scenario_sha256','scenarios'),
    ('station_sha256','stations')
]:
    expected=A.get(field)
    print(
        field.upper(),
        'PASS' if expected==initial[name] else 'REVIEW_REQUIRED',
        'AUDIT_VALUE_PRESENT=',bool(expected)
    )

print('SCENARIO_ROWS:',len(S),
      'AUDIT_EXPECTED:',A.get('scenario_rows'))
print('STATION_ROWS:',len(P),
      'AUDIT_EXPECTED:',A.get('station_outcome_rows'))

full_key=(
    'mask_id','site_loss_fraction','site_replicate',
    'ports_per_site','vehicle_profile','starting_soc',
    'measured_source','reserve_policy'
)

keys=Counter(key(s,full_key) for s in S)

print('DUPLICATED_FULL_SCENARIO_KEYS:',
      sum(n>1 for n in keys.values()))
print('ROAD_MASKS:',len({s['mask_id'] for s in S}))

counts=Counter()
family=defaultdict(Counter)
negative=[]
max_pp_error=0.0
bad_counts=0

for row in S:
    n=number(row,'holdout_pairs')
    frozen=number(row,'frozen_charging_feasible')
    refit=number(row,'refitted_charging_feasible')
    pp=number(row,'refit_vs_frozen_pp')

    if not (
        n>0 and
        0<=frozen<=n and
        0<=refit<=n
    ):
        bad_counts+=1
        continue

    derived=100*(refit-frozen)/n
    max_pp_error=max(max_pp_error,abs(derived-pp))

    label=(
        'NEGATIVE' if refit<frozen else
        'POSITIVE' if refit>frozen else 'ZERO'
    )

    counts[label]+=1

    for dimension in (
        'road_variant','site_loss_fraction',
        'ports_per_site','vehicle_profile',
        'starting_soc','measured_source','reserve_policy'
    ):
        family[dimension][(row[dimension],label)]+=1

    if label=='NEGATIVE':
        negative.append({
            'mask_id':row['mask_id'],
            'road_variant':row['road_variant'],
            'site_loss_fraction':row['site_loss_fraction'],
            'site_replicate':row['site_replicate'],
            'ports_per_site':row['ports_per_site'],
            'vehicle_profile':row['vehicle_profile'],
            'starting_soc':row['starting_soc'],
            'measured_source':row['measured_source'],
            'reserve_policy':row['reserve_policy'],
            'holdout_pairs':int(n),
            'frozen_pairs':int(frozen),
            'refitted_pairs':int(refit),
            'delta_pairs':int(refit-frozen),
            'delta_pp':pp
        })

print('\n[2] PAIRED SCENARIO EFFECTS')
print('SCENARIOS:',len(S))
print('POSITIVE:',counts['POSITIVE'])
print('ZERO:',counts['ZERO'])
print('NEGATIVE:',counts['NEGATIVE'])
print('NEGATIVE_DISTINCT_MASK_IDS:',
      len({x['mask_id'] for x in negative}))
print('BAD_FEASIBILITY_COUNTS:',bad_counts)
print('MAX_RECOMPUTED_PP_DIFFERENCE:',max_pp_error)
print('NOTE: NEGATIVE SCENARIOS ARE NOT DISTINCT INCIDENTS')

print('MOST_NEGATIVE_SCENARIOS:')
for row in sorted(
    negative,key=lambda x:x['delta_pp']
)[:8]:
    print(json.dumps(row,ensure_ascii=True))

print('\n[3] NEGATIVES BY SCENARIO FACTOR')

for dimension in (
    'road_variant','site_loss_fraction','ports_per_site',
    'vehicle_profile','starting_soc','measured_source'
):
    neg=Counter({
        v:n for (v,label),n
        in family[dimension].items()
        if label=='NEGATIVE'
    })
    print(
        dimension.upper(),
        json.dumps(dict(neg.most_common(16)))
    )

print('\n[4] ROAD MASK TOPOLOGY')

topology=defaultdict(list)

if {
    'mask_id','kept_endpoint_pairs_sha256'
} <= set(mcols):

    for row in M:
        topology[
            row['kept_endpoint_pairs_sha256']
        ].append(row['mask_id'])

    duplicates=[
        v for v in topology.values()
        if len(v)>1
    ]

    print('MASK_MANIFEST_ROWS:',len(M))
    print('UNIQUE_TOPOLOGY_HASHES:',len(topology))
    print('DUPLICATED_TOPOLOGY_GROUPS:',len(duplicates))

    for group in duplicates[:8]:
        print('DUPLICATE_MASK_IDS:',','.join(group[:12]))
else:
    duplicates=[]
    print('NO TOPOLOGY HASH FIELD: REVIEW_REQUIRED')

print('STAGE16F_PRIMARY_MASKS:',
      B.get('primary_road_masks'))
print('STAGE16F_CONTROL_MASKS:',
      B.get('control_masks'))
print('STAGE16F_PRIMARY_SCENARIOS:',
      B.get('primary_scenarios'))
print('STAGE16F_DUPLICATE_MASK_GROUPS:',
      str(B.get('exact_duplicate_mask_id_groups'))[:400])

print('\n[5] STATION OUTPUT GRAIN CHECK')
print('STATION_COLUMNS:',','.join(pcols))

common=(
    'mask_id','site_loss_fraction','site_replicate',
    'ports_per_site','vehicle_profile'
)

if all(x in pcols for x in common):
    scenario_groups=Counter(
        key(x,common) for x in S
    )
    station_groups=Counter(
        key(x,common) for x in P
    )

    print('COMMON_GROUPS_SCENARIOS:',
          len(scenario_groups))
    print('SCENARIO_GROUPS_WITH_MULTIPLE_ROWS:',
          sum(n>1 for n in scenario_groups.values()))
    print('MAX_SCENARIOS_PER_STATION_GROUP:',
          max(scenario_groups.values(),default=0))
    print('STATION_GROUPS_MISSING_SCENARIO:',
          len(set(station_groups)-set(scenario_groups)))
    print('SCENARIO_GROUPS_MISSING_STATIONS:',
          len(set(scenario_groups)-set(station_groups)))
else:
    print('NO_SHARED_STATION_GROUP_KEY')

print(
    'CAN_IDENTIFY_NEGATIVE_INCIDENTS_FROM_STATION_ROWS:',
    'incident_number' in pcols and 'starting_soc' in pcols
)

if {'incident_number','station_name'} <= set(hcols):
    print('HOLDOUT_MANIFEST_ROWS:',len(H))
    print(
        'HOLDOUT_UNIQUE_INCIDENT_IDS:',
        len({r['incident_number'] for r in H})
    )
    print(
        'HOLDOUT_UNIQUE_STATION_INCIDENT_PAIRS:',
        len({
            (r['station_name'],r['incident_number'])
            for r in H
        })
    )

print(
    'NOTE: A ROUTE-LEVEL INCIDENT ID IS NOT AN '
    'EVENT-LEVEL FEASIBILITY OUTCOME'
)

print('\n[6] EVENT-LEVEL OUTCOME FILE DISCOVERY')

found=[]

for p in T.rglob('*.csv'):
    if p.stat().st_size>35000000:
        continue

    if not any(
        x in p.name.lower()
        for x in (
            'london','stage16','stage15',
            'assignment','refit'
        )
    ):
        continue

    try:
        with p.open(
            newline='',encoding='utf-8-sig'
        ) as f:
            cols=next(csv.reader(f),[])
    except Exception:
        continue

    if (
        'incident_number' in cols
        and any(
            'feasible' in c or 'assignment' in c
            for c in cols
        )
    ):
        found.append((
            str(p.relative_to(R)),cols
        ))

for path,cols in found[:12]:
    print(
        'EVENT_CANDIDATE:',path,
        'COLUMNS:',','.join(cols[:28])
    )

if not found:
    print('NO_EVENT_LEVEL_FEASIBILITY_CSV_DISCOVERED')

print('\n[7] ORIGINAL ASSIGNMENT ENGINE INSPECTION')

lines=F['script16d'].read_text(
    encoding='utf-8',errors='replace'
).splitlines()

rx=re.compile(
    r'strict_assignment|linear_sum_assignment|'
    r'frozen|refitt|station_rows|writerow|'
    r'starting_soc|incident_number',re.I
)

hits=[
    i for i,l in enumerate(lines)
    if rx.search(l)
]

for i in hits[:24]:
    print(
        f'LINE {i+1:04d}:',
        lines[i].strip()[:180]
    )

print('MORE_ENGINE_HITS:',max(0,len(hits)-24))

O.mkdir(parents=True,exist_ok=True)

stamp=datetime.now(
    timezone.utc
).strftime('%Y%m%dT%H%M%S%fZ')

path=O/(
    'stage20d1_london_mechanism_preflight_'
    +stamp+'.json'
)

report={
    'stage':'0.20D-1',
    'source_sha256':initial,
    'scenario_rows':len(S),
    'scenario_effect_counts':dict(counts),
    'negative_mask_count':
        len({r['mask_id'] for r in negative}),
    'negative_examples':
        sorted(
            negative,key=lambda x:x['delta_pp']
        )[:20],
    'max_percentage_point_recomputation_error':
        max_pp_error,
    'invalid_feasibility_count_rows':bad_counts,
    'duplicate_full_scenario_keys':
        sum(n>1 for n in keys.values()),
    'duplicate_road_topology_groups':duplicates,
    'station_rows_have_event_id':
        'incident_number' in pcols,
    'event_level_feasibility_csv_candidates':
        [x[0] for x in found],
    'limitations':[
        'Scenario negatives do not identify unique incidents.',
        'Aggregate differences do not prove which assignment switches caused lost mission feasibility.',
        'Stations, masks and scenarios may share event identities.'
    ]
}

with path.open(
    'x',encoding='utf-8'
) as f:
    json.dump(
        report,f,indent=2,ensure_ascii=False
    )

changed=[
    name for name,p in F.items()
    if sha(p)!=initial[name]
]

print('\n[8] SAVED')
print('AUDIT:',path.relative_to(R))
print('INPUTS_CHANGED:',changed)
print('MANUSCRIPT_GITHUB_UNCHANGED')
print('STAGE20D1_DONE')
