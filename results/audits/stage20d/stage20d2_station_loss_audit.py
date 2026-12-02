from pathlib import Path
from collections import defaultdict, Counter
from datetime import datetime, timezone
import csv, hashlib, json, sys

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
O = R / 'results/audits/stage20d'

F = {
    'scenario': T/'stage16d_london_equal164_charge_mission_scenarios.csv',
    'station': T/'stage16d_london_equal164_station_outcomes.csv',
    'engine': R/'src/simulation/stage16d_equal164_singlemask.py',
    'audit': T/'stage16d_london_equal164_charge_mission_audit.json'
}

for name, p in F.items():
    if not p.is_file():
        sys.exit('STOP_MISSING: '+name+' '+str(p))

def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1048576),b''):
            h.update(b)
    return h.hexdigest()

def load(p):
    with p.open(newline='', encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))

def integer(row, field):
    try:
        value = float(row[field])
        if (
            not value.is_integer()
            or value < 0
        ):
            raise ValueError()
        return int(value)
    except (KeyError, TypeError, ValueError):
        sys.exit('STOP_BAD_INTEGER: '+field)

hashes = {k:sha(p) for k,p in F.items()}
S = load(F['scenario'])
P = load(F['station'])

AUD = json.loads(
    F['audit'].read_text(encoding='utf-8-sig')
)

GROUP = [
    'mask_id',
    'site_loss_fraction',
    'site_replicate',
    'ports_per_site',
    'vehicle_profile'
]

def groupkey(row):
    return tuple(row[c].strip() for c in GROUP)

print('='*70)
print('FROMNCHARGE STAGE 0.20D-2')
print('LONDON STATION-LEVEL NEGATIVE EFFECT AUDIT')
print('='*70)

scenarios = {}
stations = defaultdict(list)

for row in S:
    k = groupkey(row)
    if k in scenarios:
        sys.exit('STOP_DUPLICATE_SCENARIO_GROUP')
    scenarios[k] = row

for row in P:
    stations[groupkey(row)].append(row)

print('\n[1] INPUT AND GROUP VALIDATION')
print('SCENARIO_ROWS:',len(S))
print('STATION_ROWS:',len(P))
print('SCENARIO_GROUPS:',len(scenarios))
print('STATION_GROUPS:',len(stations))
print('STATION_COUNTS:',dict(Counter(
    len(v) for v in stations.values()
)))
print('SCENARIO_HASH_MATCH:',
      hashes['scenario']==AUD.get('scenario_sha256'))
print('STATION_HASH_MATCH:',
      hashes['station']==AUD.get('station_sha256'))

if (
    len(S)!=1056
    or len(P)!=106656
    or set(scenarios)!=set(stations)
    or hashes['scenario']!=AUD.get('scenario_sha256')
    or hashes['station']!=AUD.get('station_sha256')
):
    sys.exit('STOP_UPSTREAM_RECONCILIATION_FAILED')

provenance=Counter(
    str(r.get('holdout_used_for_fit','MISSING')).strip()
    for r in S
)

print('HOLDOUT_USED_FOR_FIT_VALUES:',dict(provenance))

check=Counter()
negative_rows=[]
station_loss_rows=[]
negative_masks=set()
joint_settings=Counter()
station_names=set()

for k, scenario in scenarios.items():
    station_rows=stations[k]

    n=integer(scenario,'holdout_pairs')
    frozen=integer(scenario,'frozen_charging_feasible')
    refit=integer(scenario,'refitted_charging_feasible')

    aggregate={
        'pairs':0,'frozen':0,'refit':0
    }

    station_changes=[]

    for station in station_rows:
        station_name=station['station_name'].strip()
        station_names.add(station_name)

        pairs=integer(station,'holdout_pairs')
        a=integer(station,'frozen_feasible')
        b=integer(station,'refitted_feasible')

        if a>pairs or b>pairs:
            check['invalid_station_counts']+=1

        aggregate['pairs']+=pairs
        aggregate['frozen']+=a
        aggregate['refit']+=b

        delta=b-a

        if delta:
            station_changes.append({
                'station':station_name,
                'frozen':a,
                'refit':b,
                'delta':delta,
                'holdout_pairs':pairs
            })

    if aggregate['pairs']!=n:
        check['station_pair_sum_mismatch']+=1

    if aggregate['frozen']!=frozen:
        check['station_frozen_sum_mismatch']+=1

    if aggregate['refit']!=refit:
        check['station_refit_sum_mismatch']+=1

    if refit>=frozen:
        continue

    negative_masks.add(scenario['mask_id'])

    losses=[
        x for x in station_changes if x['delta']<0
    ]

    gains=[
        x for x in station_changes if x['delta']>0
    ]

    total_loss=sum(-x['delta'] for x in losses)
    total_gain=sum(x['delta'] for x in gains)

    if total_gain-total_loss!=refit-frozen:
        check['negative_delta_balance_mismatch']+=1

    setting=(
        scenario['road_variant'],
        scenario['site_loss_fraction'],
        scenario['site_replicate'],
        scenario['ports_per_site'],
        scenario['vehicle_profile'],
        scenario['starting_soc'],
        scenario['measured_source']
    )

    joint_settings[setting]+=1

    result={
        'mask_id':scenario['mask_id'],
        'road_variant':scenario['road_variant'],
        'site_loss_fraction':scenario['site_loss_fraction'],
        'site_replicate':scenario['site_replicate'],
        'ports_per_site':scenario['ports_per_site'],
        'vehicle_profile':scenario['vehicle_profile'],
        'starting_soc':scenario['starting_soc'],
        'holdout_pairs':n,
        'frozen_feasible':frozen,
        'refitted_feasible':refit,
        'net_delta_pairs':refit-frozen,
        'stations_with_loss':len(losses),
        'stations_with_gain':len(gains),
        'gross_station_losses':total_loss,
        'gross_station_gains':total_gain,
        'max_station_loss':max(
            (-x['delta'] for x in losses),default=0
        ),
        'max_station_gain':max(
            (x['delta'] for x in gains),default=0
        )
    }

    negative_rows.append(result)

    for x in station_changes:
        station_loss_rows.append({
            **{
                c:result[c] for c in (
                    'mask_id','road_variant',
                    'site_loss_fraction',
                    'ports_per_site',
                    'vehicle_profile','starting_soc'
                )
            },
            'station_name':x['station'],
            'frozen_feasible':x['frozen'],
            'refitted_feasible':x['refit'],
            'delta':x['delta']
        })

print('\n[2] ALL-SCENARIO RECONCILIATION')

print('DISTINCT_STATIONS:',len(station_names))

for name in [
    'invalid_station_counts',
    'station_pair_sum_mismatch',
    'station_frozen_sum_mismatch',
    'station_refit_sum_mismatch',
    'negative_delta_balance_mismatch'
]:
    print(name.upper()+':',check[name])

print('\n[3] NEGATIVE CASE STRUCTURE')
print('NEGATIVE_SCENARIO_ROWS:',len(negative_rows))
print('NEGATIVE_MASK_IDS:',len(negative_masks))
print('NEGATIVE_JOINT_SETTINGS:',len(joint_settings))

for setting,n in joint_settings.most_common():
    print('SETTING:',n,dict(zip([
        'road_variant','site_loss','site_replicate',
        'ports','profile','soc','measured_source'
    ],setting)))

print('\n[4] NEGATIVE STATION BALANCE')

for x in sorted(
    negative_rows,
    key=lambda r:r['net_delta_pairs']
):
    print(
        x['mask_id'],
        'NET=',x['net_delta_pairs'],
        'LOSS_STATIONS=',x['stations_with_loss'],
        'GAIN_STATIONS=',x['stations_with_gain'],
        'GROSS_LOSS=',x['gross_station_losses'],
        'GROSS_GAIN=',x['gross_station_gains']
    )

print('\n[5] ASSIGNMENT ENGINE SOURCE INSPECTION')

lines=F['engine'].read_text(
    encoding='utf-8',
    errors='replace'
).splitlines()

sections=[
    (85,115),
    (500,570),
    (570,635)
]

excerpt=[]

for start,end in sections:
    print(f'--- SOURCE LINES {start}-{end} ---')
    for line_no in range(start,min(end,len(lines))+1):
        line=f'{line_no:04d} {lines[line_no-1]}'
        excerpt.append(line)
        print(line[:220])

O.mkdir(parents=True,exist_ok=True)

stamp=datetime.now(
    timezone.utc
).strftime('%Y%m%dT%H%M%S%fZ')

def write_csv(p,rows):
    if not rows:
        return
    with p.open(
        'x',newline='',encoding='utf-8'
    ) as f:
        w=csv.DictWriter(
            f,fieldnames=list(rows[0])
        )
        w.writeheader()
        w.writerows(rows)

case_file=O/(
    'stage20d2_negative_scenarios_'+stamp+'.csv'
)

station_file=O/(
    'stage20d2_station_changes_'+stamp+'.csv'
)

code_file=O/(
    'stage20d2_engine_excerpt_'+stamp+'.txt'
)

report_file=O/(
    'stage20d2_summary_'+stamp+'.json'
)

write_csv(case_file,negative_rows)
write_csv(station_file,station_loss_rows)

code_file.write_text(
    '\n'.join(excerpt)+'\n',
    encoding='utf-8'
)

report={
    'stage':'0.20D-2',
    'created_utc':datetime.now(
        timezone.utc
    ).isoformat(),
    'input_sha256':hashes,
    'scenario_count':len(S),
    'negative_scenario_count':len(negative_rows),
    'negative_distinct_mask_ids':len(negative_masks),
    'negative_joint_setting_count':len(joint_settings),
    'reconciliation_issues':dict(check),
    'holdout_used_for_fit_values':dict(provenance),
    'negative_scenarios':negative_rows,
    'limitations':[
        'Station-level changes are not unique incident changes.',
        'A net loss can conceal simultaneous gains and losses.',
        'Repeated masks share holdout mission cohorts.',
        'The optimization objective requires source-code review.'
    ]
}

report_file.write_text(
    json.dumps(
        report,indent=2,ensure_ascii=False
    )+'\n',
    encoding='utf-8'
)

integrity=all(
    sha(p)==hashes[name]
    for name,p in F.items()
)

status=(
    'PASS'
    if (
        len(negative_rows)==22
        and not any(check.values())
        and integrity
    )
    else 'REVIEW_REQUIRED'
)

print('\n[6] FINAL STATUS')
print('STATION_RECONCILIATION_STATUS:',status)
print('INPUT_FILES_UNCHANGED:',integrity)
print('NEGATIVE_SCENARIOS_CSV:',case_file.relative_to(R))
print('STATION_CHANGES_CSV:',station_file.relative_to(R))
print('ENGINE_EXCERPT:',code_file.relative_to(R))
print('AUDIT_JSON:',report_file.relative_to(R))
print('PRISM_AND_GITHUB_UNCHANGED')
print('STAGE20D2_DONE')
