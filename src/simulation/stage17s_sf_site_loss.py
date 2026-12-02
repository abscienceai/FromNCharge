import csv, hashlib, json, math, sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
from scipy.sparse.csgraph import dijkstra

R=Path('/home/msoylu/alper/FromNCharge')
T=R/'results/tables'
files={
 'p':T/'stage17p_sf_charger_detour_audit.json',
 'r':T/'stage17r2_sf_epfl_coverage_correction_audit.json',
 'q':T/'stage17q_sf_charge_requirement_empirical_preflight_audit.json',
 'l':T/'stage17l_sf_directed_incident_accessibility_audit.json',
 'm':T/'stage17m_sf_directed_roundtrip_geometry_audit.json',
 'i':T/'stage17i_sf_station_road_snap_audit.json'
}
C=T/'san_francisco_charging_road_snap.csv'
OUT=T/'stage17s_sf_site_loss_event_outcomes.csv'
SUM=T/'stage17s_sf_site_loss_scenarios.csv'
AUD=T/'stage17s_sf_dc_site_loss_sensitivity_audit.json'
LOSS=(0,.10,.25,.50,.75,.90,1)

sys.path.insert(0,str(R/'src/simulation'))
from stage17m_sf_roundtrip_geometry import load_graph,index_lookup

def sha(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1048576),b''):
   h.update(b)
 return h.hexdigest()

def records(p):
 with p.open(newline='',encoding='utf-8-sig') as f:
  yield from csv.DictReader(f)

def save(p,fields,data):
 tmp=p.with_name(p.name+'.part')
 try:
  with tmp.open('w',newline='',encoding='utf-8') as f:
   w=csv.DictWriter(f,fieldnames=fields)
   w.writeheader()
   w.writerows(data)
  tmp.replace(p)
 finally:
  tmp.unlink(missing_ok=True)

def num(s):
 try:
  v=float(s)
  return v if math.isfinite(v) and v>=0 else None
 except (TypeError,ValueError):
  return None

a={k:json.loads(v.read_text(encoding='utf-8'))
   for k,v in files.items()}

assert all(v['project_root']==str(R) for v in a.values())
p,r,q,l,m,i=(a[x] for x in ('p','r','q','l','m','i'))

assert p['status']=='SF_H_HOLDOUT_DC_PROXY_DETOUR_GEOMETRY_AUDITED'
assert r['status']=='SF_EPFL_EXPLICIT_COVERAGE_CORRECTED_COMPARISON_AUDITED'
assert r['source_stage17q_sha256']==sha(files['q'])
assert q['source_17p_sha256']==sha(files['p'])
assert p['upstream_17m_sha256']==sha(files['m'])
assert p['upstream_17l_sha256']==sha(files['l'])
assert m['stage17i_sha256']==sha(files['i'])
assert r['accepted_windows']==1650
assert r['accepted_distinct_sessions']==1650
assert sha(R/r['window_qc_csv'])==r['window_qc_sha256']
assert sha(R/r['case_csv'])==r['case_csv_sha256']
assert sha(C)==p['charger_snap_csv_sha256']

for audit,key in ((p,'outputs'),(l,'result'),(i,'snap')):
 path=R/audit[key+'_csv']
 checksum=(audit['snap_csv_sha256'] if key=='snap' else audit[key+'_sha256'])
 assert sha(path)==checksum

DB=R/'data/processed/roads/san_francisco/san_francisco_roads.sqlite3'
assert sha(DB)==l['road_sqlite_sha256']

ref=sorted(
 float(x['modelled_battery_kwh_eta90'])
 for x in records(R/r['window_qc_csv'])
 if x['qc_decision']=='ACCEPTED_EPFL_15MIN'
)
assert len(ref)==1650
assert 0<=min(ref)<=max(ref)<=11.25001
ref=np.array(ref)

sites=[]
filt=Counter()

for x in records(C):
 filt['all_rows']+=1

 if str(x['analysis_access_candidate']).strip().upper() not in (
  '1','YES','TRUE','Y'
 ):
  filt['excluded_access']+=1
  continue

 if x['source_status'].strip().upper()!='E':
  filt['excluded_status']+=1
  continue

 ports=num(x['dc_ports'])
 if ports is None or ports<=0:
  filt['excluded_no_dc']+=1
  continue

 snap=num(x['straight_line_snap_m'])
 if snap is None or snap>250:
  filt['excluded_snap_gt250']+=1
  continue

 sites.append((
  x['source_id'].strip(),
  int(x['nearest_osm_node_id'])
 ))

sites.sort()

assert len(sites)==p['charger_qc']['strict_proxy_rows']==274
assert len(set(x[1] for x in sites))==243

ids=sorted(set(x[0] for x in sites))
assert ids and all(ids)

node_ids=[x[1] for x in sites]
site_id=np.array([x[0] for x in sites],dtype=str)

print(
 '[LIVE] DC rows:',len(sites),
 '| unique source IDs:',len(ids),
 '| road nodes:',len(set(node_ids)),
 flush=True
)

base={
 x['incident_number']:x
 for x in records(R/p['outputs_csv'])
}
assert len(base)==101

inc_node={
 x['incident_number']:int(x['incident_road_node_osm_id'])
 for x in records(R/l['result_csv'])
 if x['incident_number'] in base
}

station={
 int(x['station_number']):int(x['nearest_osm_node_id'])
 for x in records(R/i['snap_csv'])
}

assert len(inc_node)==101
assert len(station)==40

incidents=sorted(base)
origins=sorted({
 int(x['min_roundtrip_origin_station_number'])
 for x in base.values()
})
assert len(origins)==p['station_origins_used']==4

node_index,G,GT=load_graph()
charger_ix=index_lookup(node_index,node_ids)
incident_ix=index_lookup(
 node_index,[inc_node[x] for x in incidents]
)

return_dist={}

for k,origin in enumerate(origins,1):
 si=int(index_lookup(node_index,[station[origin]])[0])
 d=dijkstra(
  GT,indices=si,directed=True,
  return_predecessors=False
 )
 return_dist[origin]=d[charger_ix].copy()
 del d
 print(
  '[LIVE] Charger -> station:',k,'/',len(origins),
  flush=True
 )

n=len(incidents)
z=len(sites)

need=np.full((n,z),np.inf)
arriving=np.full((n,z),-np.inf)
reserve=np.zeros((n,z),dtype=bool)
physical=np.zeros((n,z),dtype=bool)

for k,event in enumerate(incidents):
 b=base[event]
 origin=int(b['min_roundtrip_origin_station_number'])
 outward=float(b['direct_station_to_incident_m'])

 d=dijkstra(
  G,indices=int(incident_ix[k]),
  directed=True,return_predecessors=False
 )

 to_charge=d[charger_ix]
 back=return_dist[origin]
 feasible=np.isfinite(to_charge)&np.isfinite(back)

 before=1.2*(outward+to_charge)/1000+2.5
 after=1.2*back/1000

 arriving[k,feasible]=60-before[feasible]
 need[k,feasible]=np.maximum(
  0,before[feasible]+after[feasible]-12
 )

 reserve[k]=feasible&(before<=12+1e-9)
 physical[k]=feasible&(before<=60+1e-9)

 del d

 if (k+1)%20==0 or k+1==n:
  print(
   '[LIVE] Incident routes:',k+1,'/',n,
   flush=True
  )

def select(k,eligible):
 mask=eligible&reserve[k]
 if mask.any():
  return (
   'RESERVE_SAFE_CHARGER_PATH_EXISTS',
   int(np.argmin(np.where(mask,need[k],np.inf)))
  )

 mask=eligible&physical[k]
 if mask.any():
  return (
   'PHYSICAL_ONLY_RESERVE_BREACHED_BEFORE_CHARGER',
   int(np.argmin(np.where(mask,need[k],np.inf)))
  )

 return 'NO_PHYSICALLY_REACHABLE_DC_PROXY_ROUTE',None

reference_cases={
 x['incident_number']:x
 for x in records(R/r['case_csv'])
}
assert len(reference_cases)==5

all_alive=np.ones(z,dtype=bool)

for k,event in enumerate(incidents):
 state,j=select(k,all_alive)
 old=base[event]

 assert j is not None
 assert state==old['hypothetical_access_status'],event
 assert sites[j][0]==old['selected_2026_charger_source_id'],event

 assert abs(
  need[k,j]-
  float(old['minimum_battery_side_charge_needed_kwh'])
 )<2e-5,event

 assert abs(
  arriving[k,j]-
  float(old['energy_at_charger_arrival_kwh'])
 )<2e-5,event

 if event in reference_cases:
  matches=int(
   len(ref)-np.searchsorted(
    ref,need[k,j]-1e-6,side='left'
   )
  )
  assert matches==int(
   reference_cases[event][
    'window_energy_meets_requirement'
   ]
  )

print(
 '[LIVE] Baseline 0.17P exact replay: 101/101 PASSED',
 flush=True
)

fields=[
 'scenario_id','site_loss_fraction','replicate','seed',
 'site_count','site_removed_count','site_surviving_count',
 'incident_number','baseline_class','outage_class',
 'origin_station_number','selected_dc_proxy_source_id',
 'battery_energy_at_charger_kwh',
 'minimum_battery_side_charge_needed_kwh',
 'reserve_safe_before_charging',
 'theoretical_50kw_15min_energy_cap_met',
 'epfl_reference_windows_meeting_requirement',
 'epfl_reference_window_fraction',
 'historical_departure_observed',
 'charger_real_time_available_verified',
 'sf_site_charge_delivered_observed'
]

summary=[]
written=0
tmp=OUT.with_name(OUT.name+'.part')

try:
 with tmp.open('w',newline='',encoding='utf-8') as f:
  w=csv.DictWriter(f,fieldnames=fields)
  w.writeheader()

  for fi,loss in enumerate(LOSS):
   reps=(0,) if loss in (0,1) else range(32)

   for rep in reps:
    seed=20261108+fi*1000+rep

    remove_n=(
     len(ids) if loss==1
     else math.floor(loss*len(ids))
    )

    if remove_n==0:
     removed=set()
    elif remove_n==len(ids):
     removed=set(ids)
    else:
     removed=set(
      np.random.default_rng(seed).choice(
       ids,size=remove_n,replace=False
      ).tolist()
     )

    remaining=set(ids)-removed
    alive=np.array(
     [x in remaining for x in site_id],
     dtype=bool
    )

    counter=Counter()
    matched=0
    changed=0
    retained=0
    scenario=f'L{int(loss*100):03d}_R{rep:02d}'

    for k,event in enumerate(incidents):
     old=base[event]
     state,j=select(k,alive)
     counter[state]+=1

     if state!=old['hypothetical_access_status']:
      changed+=1

     if (
      old['hypothetical_access_status']
      =='RESERVE_SAFE_CHARGER_PATH_EXISTS'
      and state=='RESERVE_SAFE_CHARGER_PATH_EXISTS'
     ):
      retained+=1

     required=(
      float(need[k,j])
      if j is not None else None
     )

     comparable=(
      j is not None
      and required<=11.25+1e-9
     )

     matches=(
      int(
       len(ref)-np.searchsorted(
        ref,required-1e-6,side='left'
       )
      )
      if j is not None else 0
     )

     if (
      state=='RESERVE_SAFE_CHARGER_PATH_EXISTS'
      and matches>0
     ):
      matched+=1

     w.writerow({
      'scenario_id':scenario,
      'site_loss_fraction':f'{loss:.2f}',
      'replicate':rep,
      'seed':seed,
      'site_count':len(ids),
      'site_removed_count':len(removed),
      'site_surviving_count':len(remaining),
      'incident_number':event,
      'baseline_class':old['hypothetical_access_status'],
      'outage_class':state,
      'origin_station_number':
       old['min_roundtrip_origin_station_number'],
      'selected_dc_proxy_source_id':
       sites[j][0] if j is not None else '',
      'battery_energy_at_charger_kwh':
       f'{arriving[k,j]:.6f}' if j is not None else '',
      'minimum_battery_side_charge_needed_kwh':
       f'{required:.6f}' if j is not None else '',
      'reserve_safe_before_charging':
       'YES' if state==
       'RESERVE_SAFE_CHARGER_PATH_EXISTS' else 'NO',
      'theoretical_50kw_15min_energy_cap_met':
       'YES' if comparable else 'NO',
      'epfl_reference_windows_meeting_requirement':
       matches if j is not None else '',
      'epfl_reference_window_fraction':
       f'{matches/len(ref):.6f}' if j is not None else '',
      'historical_departure_observed':'NO',
      'charger_real_time_available_verified':'NO',
      'sf_site_charge_delivered_observed':'NO'
     })

     written+=1

    assert sum(counter.values())==101
    assert counter['RESERVE_SAFE_CHARGER_PATH_EXISTS']<=5

    summary.append({
     'scenario_id':scenario,
     'site_loss_fraction':f'{loss:.2f}',
     'replicate':rep,
     'seed':seed,
     'source_site_count':len(ids),
     'removed_site_count':len(removed),
     'surviving_site_count':len(remaining),
     'reserve_safe_precharge_events':
      counter['RESERVE_SAFE_CHARGER_PATH_EXISTS'],
     'physical_only_reserve_breached_events':
      counter[
       'PHYSICAL_ONLY_RESERVE_BREACHED_BEFORE_CHARGER'
      ],
     'no_physically_reachable_dc_proxy_events':
      counter[
       'NO_PHYSICALLY_REACHABLE_DC_PROXY_ROUTE'
      ],
     'original_reserve_safe_cases_still_reserve_safe':
      retained,
     'reserve_safe_with_epfl_reference_window_match':
      matched,
     'class_changes_from_no_loss':changed,
     'observed_charging_or_mission_completion':'NO'
    })

   v=[
    x['reserve_safe_precharge_events']
    for x in summary
    if x['site_loss_fraction']==f'{loss:.2f}'
   ]

   print(
    '[LIVE] SITE LOSS:',f'{loss:.0%}',
    '| masks:',len(v),
    '| reserve-safe range:',min(v),max(v),
    flush=True
   )

 tmp.replace(OUT)

finally:
 tmp.unlink(missing_ok=True)

assert len(summary)==162
assert written==16362

base0=next(
 x for x in summary
 if x['site_loss_fraction']=='0.00'
)
last=next(
 x for x in summary
 if x['site_loss_fraction']=='1.00'
)

assert (
 base0['reserve_safe_precharge_events'],
 base0['physical_only_reserve_breached_events'],
 base0['no_physically_reachable_dc_proxy_events']
)==(5,96,0)

assert last['no_physically_reachable_dc_proxy_events']==101

save(SUM,list(summary[0]),summary)

by_loss={}
for loss in LOSS:
 v=[
  x for x in summary
  if x['site_loss_fraction']==f'{loss:.2f}'
 ]
 by_loss[f'{loss:.2f}']={
  'masks':len(v),
  'reserve_safe_mean':round(
   float(np.mean([
    x['reserve_safe_precharge_events'] for x in v
   ])),4
  ),
  'reserve_safe_min':min(
   x['reserve_safe_precharge_events'] for x in v
  ),
  'reserve_safe_max':max(
   x['reserve_safe_precharge_events'] for x in v
  ),
  'physical_only_mean':round(
   float(np.mean([
    x['physical_only_reserve_breached_events'] for x in v
   ])),4
  ),
  'no_physical_route_mean':round(
   float(np.mean([
    x['no_physically_reachable_dc_proxy_events']
    for x in v
   ])),4
  )
 }

report={
 'stage':'0.17S',
 'status':'SF_RANDOM_DC_SITE_LOSS_ALTERNATIVE_REROUTING_AUDITED',
 'project_root':str(R),
 'generated_utc':datetime.now(timezone.utc).isoformat(),
 'baseline_replay_101_exact':True,
 'stage17p_audit_sha256':sha(files['p']),
 'stage17r2_audit_sha256':sha(files['r']),
 'stage17q_audit_sha256':sha(files['q']),
 'stage17l_audit_sha256':sha(files['l']),
 'stage17m_audit_sha256':sha(files['m']),
 'stage17i_audit_sha256':sha(files['i']),
 'charger_snap_sha256':sha(C),
 'strict_dc_proxy_rows':len(sites),
 'strict_dc_proxy_unique_nodes':len(set(node_ids)),
 'outage_site_count':len(ids),
 'outage_unit':'unique_source_id',
 'loss_fractions':list(LOSS),
 'replicates_per_interior_fraction':32,
 'scenario_count':len(summary),
 'incident_count':101,
 'event_scenario_rows':written,
 'by_loss':by_loss,
 'incident_scenario_csv':str(OUT.relative_to(R)),
 'incident_scenario_sha256':sha(OUT),
 'summary_csv':str(SUM.relative_to(R)),
 'summary_sha256':sha(SUM),
 'road_edges_removed':0,
 'random_site_loss_not_observed_cascading':True,
 'empirical_reference_not_site_specific':True,
 'real_time_availability_verified':False,
 'vehicle_compatibility_verified':False,
 'historical_departures_observed':False,
 'observed_ev_mission_success':False,
 'raw_data_modified':False,
 'previous_results_modified':False,
 'prism_modified':False
}

tmpa=AUD.with_name(AUD.name+'.part')
try:
 tmpa.write_text(
  json.dumps(report,ensure_ascii=False,indent=2)+'\n',
  encoding='utf-8'
 )
 tmpa.replace(AUD)
finally:
 tmpa.unlink(missing_ok=True)

print('\n========== FROMNCHARGE 0.17S ==========')
for k in (
 'status','strict_dc_proxy_rows',
 'strict_dc_proxy_unique_nodes','outage_site_count',
 'scenario_count','event_scenario_rows',
 'baseline_replay_101_exact','by_loss'
):
 print(k.upper()+':',report[k])

print('INCIDENT_SCENARIO_SHA256:',
      report['incident_scenario_sha256'])
print('SUMMARY_SHA256:',report['summary_sha256'])
print('AUDIT_SHA256:',sha(AUD))
print('ROAD_FAILURE_SIMULATED: NO')
print('OBSERVED_CHARGER_SUCCESS: NO')
print('PRISM_MODIFIED: NO')
