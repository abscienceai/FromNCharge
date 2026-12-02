#!/usr/bin/env python3
"""SHA-verified, English-only, PDF-only essential figure generator."""
import csv, hashlib, json, re, shutil, subprocess
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

R = Path('/home/msoylu/alper/FromNCharge')
T, F = R/'results/tables', R/'results/figures'
OLD = ('sf_reserve_safe', 'seattle_charge_essential', 'london_refit_effect',
       'berlin_excess_access_loss', 'four_city_overview')
NEW = ('fig01_study_workflow', 'fig02_measured_charge_profiles',
       'fig21_audited_sensitivity_overview')
plt.rcParams.update({'font.family':'DejaVu Sans','font.size':9,'pdf.fonttype':42})

def need(ok, message):
    if not ok: raise RuntimeError(message)

def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda:f.read(1<<20),b''): h.update(block)
    return h.hexdigest()

def verified(path, digest=None):
    p=(R/path).resolve()
    need(p.is_relative_to(R.resolve()) and p.is_file(),'FILE_MISSING: '+str(path))
    if digest: need(sha(p)==digest,'SHA_MISMATCH: '+str(path))
    return p

def audit(ar, stage, status):
    meta=ar['audit_sources'][stage]
    obj=json.loads(verified(meta['path'],meta['sha256']).read_text())
    need(obj['status']==status,'AUDIT_STATUS_'+stage)
    return obj

def text_from_pdf(path):
    if shutil.which('pdftotext'):
        out=subprocess.run(['pdftotext','-layout',str(path),'-'],capture_output=True,text=True,timeout=30)
        need(out.returncode==0,'PDF_EXTRACT_FAILED: '+path.name)
        return out.stdout
    try:
        import fitz
        with fitz.open(path) as doc: return '\n'.join(p.get_text() for p in doc)
    except ImportError: return None

def pdf_english(path, words):
    text=text_from_pdf(path)
    if text is None:
        print('PDF_TEXT_INSPECTION_UNAVAILABLE:',path.name,flush=True)
        return False
    text=' '.join(text.split())
    need(bool(text) and not re.search('[çğıöşüÇĞİÖŞÜ]',text),'TURKISH_PDF_TEXT: '+path.name)
    need(all(w in text for w in words),'ENGLISH_LABEL_MISSING: '+path.name)
    print('PDF_ENGLISH_VERIFIED:',path.name,flush=True)
    return True

def publish(fig, stem, words):
    path=F/(stem+'.pdf'); tmp=F/(stem+'.tmp.pdf')
    need(not tmp.exists(),'TEMP_FILE_EXISTS: '+str(tmp))
    try:
        fig.savefig(tmp,format='pdf',bbox_inches='tight',
                    metadata={'Creator':'FromNCharge verified figure','CreationDate':None,'ModDate':None})
        check=pdf_english(tmp,words)
        if path.exists():
            need(sha(path)==sha(tmp),'REFUSE_TO_OVERWRITE_DIFFERENT_PDF: '+str(path))
            tmp.unlink()
        else: tmp.replace(path)
    finally:
        if tmp.exists(): tmp.unlink()
        plt.close(fig)
    print('OUTPUT_PDF:',path.relative_to(R),'SHA256:',sha(path),flush=True)
    return check

def fig01():
    fig,ax=plt.subplots(figsize=(14,7)); ax.set(xlim=(0,1),ylim=(0,1)); ax.axis('off')
    fig.suptitle('FromNCharge: evidence-to-estimand workflow',y=.975,fontsize=16,fontweight='bold')
    ax.text(.5,.94,'Measured source data + stated counterfactual assumptions; four distinct city outcomes',ha='center')
    xs=(.03,.365,.70)
    for x,s in zip(xs,('Source evidence','Conditional modelling','Reported outcome')):
        ax.text(x+.14,.883,s,ha='center',fontweight='bold',fontsize=11)
    items=(
      ('SAN FRANCISCO','Recorded incidents and public\nDC-site proxies','Joint road/site loss;\nreserve-safe access rule','Reserve-safe DC arrivals\n(101 selected incidents)'),
      ('SEATTLE','Recorded incidents / roads;\nEPFL charging sessions','Joint disruptions, SOC,\n15-min charging energy','Charge-essential conditional\ncompletion counts'),
      ('LONDON','Historical mobilisations;\nEPFL/KIT charging sessions','Routes, capacity, reserves;\nsite reassignment','Conditional mission-pair\nfeasibility on holdout'),
      ('BERLIN','Official DC-site registry;\ndirected road graph','Joint road/site removals','Excess inaccessible road nodes\n(not mission completion)'))
    for i,(city,*labels) in enumerate(items):
        y=.755-i*.183
        ax.text(.03,y+.102,city,fontweight='bold',fontsize=9)
        for x,label in zip(xs,labels):
            ax.add_patch(FancyBboxPatch((x,y-.03),.28,.11,boxstyle='round,pad=.012',
                                        fill=False,lw=1.0,edgecolor='0.4'))
            ax.text(x+.14,y+.025,label,ha='center',va='center',fontsize=9)
        for x1,x2 in ((.322,.356),(.657,.691)):
            ax.annotate('',xy=(x2,y+.025),xytext=(x1,y+.025),
                        arrowprops={'arrowstyle':'->','lw':1.2})
    ax.text(.5,.045,'SHA256-verified evidence | Repeated masks are not independent observations',ha='center',fontsize=9)
    ax.text(.5,.014,'No observed emergency-EV fleet completion or live charger service is claimed',ha='center',fontsize=9)
    fig.subplots_adjust(left=.02,right=.98,top=.92,bottom=.04)
    return publish(fig,'fig01_study_workflow',('evidence-to-estimand workflow','SAN FRANCISCO','BERLIN'))

def fig02():
    a=json.loads(verified('results/tables/stage14c_energy_capacity_coupling_audit.json').read_text())
    need(a['status']=='OPTIONAL_PRE_EVENT_ENERGY_CAPACITY_COUPLING_COMPLETED','14C_STATUS')
    source=verified(a['output_csv'],a['output_sha256'])
    energy=defaultdict(set); counts=defaultdict(set); n=0
    with source.open(newline='',encoding='utf-8-sig') as f:
        reader=csv.DictReader(f)
        req={'measured_charging_group','power_cap_kw','energy_quantile',
             'ac_energy_15min_kwh','measured_charging_sessions'}
        need(req<=set(reader.fieldnames or []),'14C_SCHEMA_CHANGED')
        for row in reader:
            n+=1; group=row['measured_charging_group']; cap=int(float(row['power_cap_kw']))
            energy[group,cap,row['energy_quantile']].add(Decimal(row['ac_energy_15min_kwh']).normalize())
            counts[group].add(int(row['measured_charging_sessions']))
    need(n==48384 and len(energy)==12,'14C_ENERGY_ROWS_OR_GRID_CHANGED')
    need(dict(counts)=={'EPFL_ALL':{1650},'KIT_AC':{18}},'SESSION_COUNTS_CHANGED')
    fig,axes=plt.subplots(1,2,figsize=(12,4.7),sharey=True)
    for ax,group in zip(axes,('EPFL_ALL','KIT_AC')):
        for cap in (11,50):
            values=[]
            for q in ('p10','median','p90'):
                e=energy[group,cap,q]
                need(len(e)==1,'ENERGY_SOURCE_CAP_QUANTILE_NOT_UNIQUE: '+str((group,cap,q)))
                x=float(next(iter(e)))
                need(0<=x<=cap/4+.02,'ENERGY_OVER_CAP')
                values.append(x)
            need(values==sorted(values),'ENERGY_QUANTILE_ORDER_FAILED')
            ax.plot(range(3),values,'o-',label=f'{cap} kW cap')
            for j,v in enumerate(values):
                ax.annotate(f'{v:.2f}',(j,v),xytext=(0,6),textcoords='offset points',ha='center',fontsize=8)
        ax.set_xticks(range(3),('P10','Median','P90'))
        ax.set_title(f'{group} | n={next(iter(counts[group])):,} measured sessions')
        ax.set_xlabel('Energy quantile');ax.grid(axis='y',alpha=.2);ax.legend(frameon=False)
    axes[0].set_ylabel('Meter-side charging energy (kWh / 15 min)')
    fig.suptitle('Measured-session-derived 15-minute charging-energy envelopes',fontsize=13)
    fig.text(.5,.012,'Source: Stage 0.14C verified energy summaries; 11/50 kW are modelled power caps; not emergency-EV field data',
             ha='center',fontsize=8)
    fig.tight_layout(rect=(0,.06,1,.92))
    return publish(fig,'fig02_measured_charge_profiles',('charging-energy envelopes','EPFL_ALL','KIT_AC'))

def fig21(ar):
    ao=audit(ar,'AO','LONDON_24192_PORT_CONTRASTS_AND_14B_ASSIGNMENT_ASSOCIATION_AUDITED')
    aj=audit(ar,'AJ','SEATTLE_ETA_REPLAY_447_SESSION_PHYSICS_AND_2856_HOLDOUT_MULTI_METRIC_ROBUSTNESS_AUDITED')
    signs=ao['signs']; need(tuple(int(signs[k]) for k in ('positive','zero','negative'))==(5047,18961,184),
                            'LONDON_PORT_COUNTS_CHANGED')
    measures=(('Charge-only P10','one_15min_session_p10_completion',(344,220)),
              ('Direct-or-charge P50','direct_or_one_15min_p50_completion',(13,1)),
              ('Across-session mean','mean_completion_count_across_447_session_medians',(699,680)))
    for label,key,values in measures:
        m=aj['metric_cell_change_counts'][key]
        need((m['80to90'],m['90to95'])==values,'SEATTLE_ETA_COUNTS_CHANGED: '+key)
    fig,(a,b)=plt.subplots(1,2,figsize=(13,4.9),gridspec_kw={'width_ratios':[1,1.25]})
    vals=[5047,18961,184];a.barh(range(3),vals)
    a.set_yticks(range(3),('Improved','Unchanged','Worsened'));a.invert_yaxis()
    a.set_xlim(0,27000);a.set_xlabel('Paired model scenarios (count)')
    a.set_title('London | 1 versus 2 ports');a.grid(axis='x',alpha=.2)
    for j,v in enumerate(vals):a.annotate(f'{v:,} ({100*v/24192:.2f}%)',(v,j),
                                            xytext=(4,0),textcoords='offset points',va='center',fontsize=8)
    xs=range(3); width=.33
    for offset,idx,label in ((-width/2,0,'80% to 90% efficiency'),
                             (width/2,1,'90% to 95% efficiency')):
        yy=[v[2][idx] for v in measures]
        b.bar([x+offset for x in xs],yy,width,label=label)
        for x,v in zip(xs,yy):b.annotate(str(v),(x+offset,v),xytext=(0,3),
                                         textcoords='offset points',ha='center',fontsize=8)
    b.set_xticks(list(xs),('Charge-only\nP10','Direct-or-charge\nP50','Across-session\nmean'))
    b.set_ylim(0,850);b.set_title('Seattle | efficiency sensitivity')
    b.set_ylabel('Changed holdout cells (count)');b.grid(axis='y',alpha=.2)
    b.legend(frameon=False,fontsize=8)
    fig.suptitle('Audited sensitivity: distinct endpoints and scenario units',fontsize=13)
    fig.text(.5,.015,'London: 24,192 paired cases | Seattle: 2,856 holdout cells per setting | Repeated masks are not independent; no confidence intervals',
             ha='center',fontsize=8)
    fig.tight_layout(rect=(0,.07,1,.92),w_pad=2.2)
    return publish(fig,'fig21_audited_sensitivity_overview',('Audited sensitivity','London','Seattle'))

def main():
    print('========== FROMNCHARGE STAGE 0.18AU ==========',flush=True)
    ar=json.loads(verified('results/tables/stage18ar_four_city_evidence_release_gate.json').read_text())
    need(ar['status']=='FOUR_CITY_SCIENTIFIC_EVIDENCE_LOCKED_WITH_NONPOOLABLE_AND_HEURISTIC_LIMITATIONS',
         'EVIDENCE_NOT_LOCKED')
    ad=audit(ar,'AD','FOUR_CITY_SEPARATE_ESTIMAND_PUBLICATION_FIGURES_CREATED')
    src=verified('src/validation/stage18ad_four_city_figures.py').read_text()
    for phrase in ('Registered DC site loss (%)','Charge-essential incremental count',
                   'Refit - frozen (percentage points)','Excess inaccessible road nodes',
                   'Four cities, four distinct estimands'):
        need(phrase in src,'EXISTING_GENERATOR_NOT_ENGLISH: '+phrase)
    labels={'sf_reserve_safe':('Registered DC site loss',),
            'seattle_charge_essential':('Charge-essential incremental count',),
            'london_refit_effect':('Refit - frozen',),
            'berlin_excess_access_loss':('Excess inaccessible road nodes',),
            'four_city_overview':('Four cities, four distinct estimands',)}
    verified_text=0
    for stem in OLD:
        data=ad['figures'][stem]['pdf']; path=verified(data['path'],data['sha256'])
        need(path.name=='stage18ad_'+stem+'.pdf','OLD_FIGURE_NAME_CHANGED')
        verified_text+=pdf_english(path,labels[stem])
        print('ORIGINAL_PDF_SHA256_VERIFIED:',path.name,flush=True)
    verified_text+=fig01()+fig02()+fig21(ar)
    expected={'stage18ad_'+v+'.pdf' for v in OLD}|{v+'.pdf' for v in NEW}
    actual={p.name for p in F.iterdir() if p.is_file() and p.suffix.lower()=='.pdf'}
    need(expected<=actual,'EIGHT_ESSENTIAL_PDFS_NOT_PRESENT')
    print('========== FINAL STAGE 0.18AU ==========',flush=True)
    print('STATUS: EIGHT_ENGLISH_ESSENTIAL_PDF_FIGURES_READY')
    print('ENGLISH_PDF_TEXT_VERIFIED:',verified_text,'OF: 8')
    print('ORIGINAL_FIVE_PDFS_MODIFIED: NO')
    print('ONLY_THREE_NEW_PDFS_CREATED: YES')
    print('PNG_SVG_GENERATED: NO')
    print('SOURCE_DATA_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========',flush=True)

if __name__=='__main__':main()
