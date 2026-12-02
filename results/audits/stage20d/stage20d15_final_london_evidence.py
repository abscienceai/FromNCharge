from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import csv, hashlib, json

R = Path('/home/msoylu/alper/FromNCharge')
O = R/'results/audits/stage20d'
T = R/'results/tables'

F = {
 'neg_csv': O/'stage20d8_event_level_outcomes_20261123T165540554279Z.csv',
 'neg_json': O/'stage20d8_event_level_summary_20261123T165540554279Z.json',
 'cmp_csv': O/'stage20d14_comparator_event_outcomes_20261123T173143468338Z.csv',
 'cmp_json': O/'stage20d14_comparator_event_summary_20261123T173143468338Z.json',
 'primary': O/'stage20d12_primary32_audit_20261123T171020611317Z.json',
 'selection': O/'stage20d13_comparator_selection_20261123T172629913671Z.json',
 'manifest': T/'stage16cc_london_holdout_identity_manifest.csv',
 'grid': O/'stage20d11_full_grid_reconciled_20261123T170639130178Z.csv'
}

for name,p in F.items():
    if not p.is_file():
        raise SystemExit('STOP_MISSING '+name)

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def rows(p):
    with p.open(encoding='utf-8-sig',newline='') as h:
        return list(csv.DictReader(h))

def key(r):
    return (
        r['mask_id'],
        round(float(r['site_loss_fraction']),8),
        int(r['site_replicate']),
        int(r['ports_per_site']),
        r.get('profile',r.get('vehicle_profile')),
        round(float(r['starting_soc']),8)
    )

checksums = {n:sha(p) for n,p in F.items()}

neg = json.loads(F['neg_json'].read_text())
cmp = json.loads(F['cmp_json'].read_text())
primary = json.loads(F['primary'].read_text())
selection = json.loads(F['selection'].read_text())

if (
    neg.get('status')!='EVENT_LEVEL_REPLAY_PASS'
    or cmp.get('status')!='EVENT_LEVEL_REPLAY_PASS'
    or primary.get('status')!='PASS'
    or selection.get('status')!='SELECTION_ONLY_PASS'
):
    raise SystemExit('STOP_UPSTREAM_STATUS')

source = rows(F['neg_csv']) + rows(F['cmp_csv'])

if len(source)!=15480:
    raise SystemExit('STOP_EVENT_ROWS')

targets = {}

for label,s in [('NEGATIVE',neg),('COMPARATOR',cmp)]:
    for v in s['targets']:
        k = key(v)
        if k in targets:
            raise SystemExit('STOP_DUPLICATE_TARGET')
        targets[k] = (label,v)

if len(targets)!=5:
    raise SystemExit('STOP_TARGET_COUNT')

actual = defaultdict(list)

for r in source:
    actual[key(r)].append(r)

if set(actual)!=set(targets):
    raise SystemExit('STOP_TARGET_IDENTITIES')

manifest = {
    (r['station_name'],r['incident_number'])
    for r in rows(F['manifest'])
}

if len(manifest)!=3096:
    raise SystemExit('STOP_MANIFEST')

grid = {key(r):r for r in rows(F['grid'])}

if len(grid)!=1056:
    raise SystemExit('STOP_GRID')

selected = {key(r):r for r in selection['selected']}

if len(selected)!=2:
    raise SystemExit('STOP_SELECTION')

results = []
affected_by_case = defaultdict(set)
neg_affected = set()

for k,events in sorted(actual.items()):
    label,old = targets[k]

    pairs = {
        (r['station_name'],r['incident_number'])
        for r in events
    }

    if len(events)!=3096 or pairs!=manifest:
        raise SystemExit('STOP_PAIR_IDENTITIES')

    frozen = refit = 0
    losses = []
    gains = []
    mechanisms = Counter()

    for r in events:
        a = int(r['frozen_feasible'])
        b = int(r['refitted_feasible'])

        if a not in (0,1) or b not in (0,1):
            raise SystemExit('STOP_BINARY')

        frozen += a
        refit += b

        sign = (
            'LOST' if a>b
            else 'GAINED' if b>a
            else 'UNCHANGED'
        )

        if sign!=r['decision_change']:
            raise SystemExit('STOP_EVENT_SIGN')

        if sign=='UNCHANGED':
            continue

        if (
            int(r['direct_feasible'])!=0
            or r['frozen_site_osm']==r['refitted_site_osm']
        ):
            raise SystemExit('STOP_EVENT_MECHANISM')

        incident = r['incident_number']
        affected_by_case[k].add(incident)

        if label=='NEGATIVE':
            neg_affected.add(incident)

        if sign=='LOST':
            losses.append(r)
        else:
            gains.append(r)

        mode = (
            'NEW_ASSIGNMENT'
            if r['frozen_site_osm']=='NONE'
            else 'ASSIGNMENT_REMOVED'
            if r['refitted_site_osm']=='NONE'
            else 'DIFFERENT_SITE'
        )

        mechanisms[sign+'/'+mode] += 1

    if (
        frozen!=int(old['frozen_feasible'])
        or refit!=int(old['refitted_feasible'])
        or len(losses)!=int(old['lost_pairs'])
        or len(gains)!=int(old['gained_pairs'])
        or len({r['incident_number'] for r in losses})
            !=int(old['lost_distinct_incidents'])
        or len({r['incident_number'] for r in gains})
            !=int(old['gained_distinct_incidents'])
    ):
        raise SystemExit('STOP_REPLAY_RECONCILIATION')

    if (
        frozen!=int(grid[k]['frozen_feasible'])
        or refit!=int(grid[k]['refitted_feasible'])
    ):
        raise SystemExit('STOP_FULL_GRID_RECONCILIATION')

    if label=='COMPARATOR' and (
        k not in selected
        or refit-frozen!=int(selected[k]['net_pairs'])
    ):
        raise SystemExit('STOP_COMPARATOR_SELECTION')

    results.append({
        'group':label,
        'mask_id':k[0],
        'site_loss_fraction':k[1],
        'site_replicate':k[2],
        'ports_per_site':k[3],
        'profile':k[4],
        'starting_soc':k[5],
        'frozen':frozen,
        'refitted':refit,
        'net_pairs':refit-frozen,
        'lost_pairs':len(losses),
        'gained_pairs':len(gains),
        'affected_unique_incidents':
            len(affected_by_case[k]),
        'change_mechanisms':dict(mechanisms)
    })

p = primary['primary32']

if (
    len(neg_affected)!=95
    or p['scenarios']!=1024
    or (p['positive'],p['zero'],p['negative'])
        !=(710,292,22)
    or p['both_station_gains_and_losses']!=206
):
    raise SystemExit('STOP_PREVIOUS_MILESTONE')

incident_cases = defaultdict(set)

for k,incidents in affected_by_case.items():
    for incident in incidents:
        incident_cases[incident].add(k)

repeated = sum(
    len(v)>1 for v in incident_cases.values()
)

if any(
    sha(path)!=checksums[name]
    for name,path in F.items()
):
    raise SystemExit('STOP_INPUT_HASH')

stamp = datetime.now(timezone.utc).strftime(
    '%Y%m%dT%H%M%S%fZ'
)

report = O/(
    'stage20d15_final_london_evidence_'
    +stamp+'.json'
)
notes = O/(
    'stage20d15_london_results_draft_'
    +stamp+'.md'
)

with report.open('x',encoding='utf-8') as f:
    json.dump({
        'stage':'0.20D-15',
        'status':'PASS',
        'source_sha256':checksums,
        'primary32':p,
        'five_event_level_cases':results,
        'distinct_affected_incidents_across_five':
            len(incident_cases),
        'affected_incidents_in_multiple_cases':
            repeated,
        'negative_three_distinct_affected_incidents':
            len(neg_affected),
        'limitations':[
            'Selected conditions are illustrative, not random.',
            'Holdout incidents are reused across configurations.',
            'No observed emergency EV charging outcomes.',
            'Fixed-mask bootstrap omits mask uncertainty.'
        ]
    },f,indent=2,ensure_ascii=False)

with notes.open('x',encoding='utf-8') as f:
    f.write(
        '# London — Bilimsel sonuç taslağı\n\n'
        f"32 birincil yol maskesi kapsamındaki 1.024 "
        f"senaryonun {p['positive']} tanesinde net iyileşme, "
        f"{p['zero']} tanesinde net sıfır değişim, "
        f"{p['negative']} tanesinde net kötüleşme görüldü. "
        f"Ortalama fark +{p['mean_pp']:.6f} yüzde puandı. "
        f"{p['both_station_gains_and_losses']} senaryoda "
        "istasyon düzeyinde eşzamanlı fizibilite kazanımı "
        "ve kaybı vardı. Olay düzeyinde yeniden hesaplanan "
        "üç negatif, bir pozitif ve bir net-sıfır "
        "karşılaştırma koşulunun tamamı tarihsel sonuçlarla "
        "eşleşti. Bulgular modellenmiş istasyon–olay "
        "eşleşmelerine aittir; gerçek elektrikli acil "
        "müdahale aracı görev sonuçları değildir.\n\n"
        "Bu taslak makaleye otomatik uygulanmamıştır.\n"
    )

print('FROMNCHARGE STAGE 0.20D-15')

for r in results:
    print(
        'CASE',r['group'],
        'SITE_REP',r['site_replicate'],
        'PORTS',r['ports_per_site'],
        'PROFILE',r['profile'],
        'NET',r['net_pairs'],
        'LOST',r['lost_pairs'],
        'GAINED',r['gained_pairs'],
        'UNIQUE_AFFECTED',r['affected_unique_incidents']
    )

print('PRIMARY32_MEAN_PP:',p['mean_pp'])
print(
    'PRIMARY32_MIXED_STATION_CASES:',
    p['both_station_gains_and_losses']
)
print(
    'DISTINCT_AFFECTED_INCIDENTS_ACROSS_FIVE:',
    len(incident_cases)
)
print(
    'AFFECTED_INCIDENTS_IN_MULTIPLE_CASES:',
    repeated
)
print('INPUT_SHA256_UNCHANGED: True')
print('STATUS: PASS')
print('REPORT:',report.relative_to(R))
print('DRAFT_NOT_APPLIED:',notes.relative_to(R))
print('STAGE20D15_DONE')
