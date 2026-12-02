#!/usr/bin/env python3
"""FromNCharge FIG-14/15B: San Francisco verified-results PDF figures.
No synthetic research values; fixed-mask descriptive means, not uncertainty CIs.
"""
from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import csv
import hashlib
import json
import math

ROOT = Path('/home/msoylu/alper/FromNCharge')
TAB = ROOT / 'results/tables'
FIG = ROOT / 'results/figures'
SITE_LEVELS = [0., .10, .25, .50, .75, .90, 1.]
ROAD_LEVELS = [0., .001, .005]


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1048576), b''):
            h.update(chunk)
    return h.hexdigest()


def audited(name, expected):
    p = TAB / name
    obj = json.loads(p.read_text(encoding='utf-8'))
    if obj.get('status') != expected:
        raise RuntimeError('Source audit status mismatch: ' + name)
    return p, obj


def csv_checked(audit, path_key, sha_key):
    p = ROOT / audit[path_key]
    if not p.is_file() or digest(p) != audit[sha_key]:
        raise RuntimeError('Checksum failure: ' + str(p))
    with p.open(newline='', encoding='utf-8-sig') as f:
        return p, list(csv.DictReader(f))


def level(v):
    return round(float(v), 5)


def eq(title, value, expected):
    if value != expected:
        raise RuntimeError(f'{title}: expected {expected}, observed {value}')


def draw_pdf(fig, filename, title):
    path = FIG / filename
    temporary = path.with_name(path.name + '.creating.pdf')
    try:
        fig.savefig(
            temporary, format='pdf', bbox_inches='tight', pad_inches=.18,
            metadata={
                'Title': title,
                'Creator': 'FromNCharge verified-result figure script',
                'CreationDate': datetime(2026, 11, 9, tzinfo=timezone.utc),
                'ModDate': datetime(2026, 11, 9, tzinfo=timezone.utc)
            }
        )
        if temporary.stat().st_size < 3000 or temporary.read_bytes()[:5] != b'%PDF-':
            raise RuntimeError('Invalid PDF: ' + str(temporary))
        if path.exists():
            if digest(path) != digest(temporary):
                raise RuntimeError('Existing different PDF: ' + str(path))
            print('PDF_EXISTING_IDENTICAL:', path.relative_to(ROOT), flush=True)
            temporary.unlink()
        else:
            temporary.replace(path)
        print('PDF:', path.relative_to(ROOT), flush=True)
        print('BYTES:', path.stat().st_size, flush=True)
        print('SHA256:', digest(path), flush=True)
        return path
    finally:
        if temporary.exists():
            temporary.unlink()


def main():
    print('========== FROMNCHARGE FIGURES 14-15 ==========', flush=True)
    ps, a_s = audited(
        'stage17s_sf_dc_site_loss_sensitivity_audit.json',
        'SF_RANDOM_DC_SITE_LOSS_ALTERNATIVE_REROUTING_AUDITED'
    )
    pt, a_t = audited(
        'stage17t_sf_joint_road_site_loss_audit.json',
        'SF_PAIRED_RANDOM_ROAD_SEGMENT_AND_DC_SITE_LOSS_AUDITED'
    )
    eq('0.17S scenario count', int(a_s['scenario_count']), 162)
    eq('0.17S event rows', int(a_s['event_scenario_rows']), 16362)
    eq('0.17T scenario count', int(a_t['joint_scenario_count']), 119)
    eq('0.17T event rows', int(a_t['event_scenario_rows']), 12019)
    eq('0.17T road masks', int(a_t['road_mask_count']), 7)
    eq('0.17T site masks', int(a_t['site_mask_count']), 17)
    eq('0.17T source sites', int(a_t['dc_unique_source_ids']), 274)
    eq('0.17T no-road replay', int(a_t['stage17s_replayed_event_scenarios_exact']), 1717)

    ps_csv, s = csv_checked(a_s, 'summary_csv', 'summary_sha256')
    ps_events_csv, se = csv_checked(a_s, 'incident_scenario_csv', 'incident_scenario_sha256')
    pt_csv, t = csv_checked(a_t, 'summary_csv', 'summary_sha256')
    pt_events_csv, te = csv_checked(a_t, 'event_csv', 'event_sha256')

    eq('site-loss summary rows', len(s), 162)
    eq('site-loss event rows', len(se), 16362)
    eq('joint-loss summary rows', len(t), 119)
    eq('joint-loss event rows', len(te), 12019)

    if len({r['scenario_id'] for r in s}) != 162 or len({r['joint_case_id'] for r in t}) != 119:
        raise RuntimeError('Duplicate scenario IDs')

    print('[LIVE] 0.17S/0.17T source SHA256: VERIFIED', flush=True)

    sgroup = defaultdict(list)
    for row in s:
        f = level(row['site_loss_fraction'])
        if f not in SITE_LEVELS:
            raise RuntimeError('Unexpected 0.17S loss fraction: ' + str(f))
        if int(row['source_site_count']) != 274:
            raise RuntimeError('0.17S source-site count changed')
        if row['observed_charging_or_mission_completion'] != 'NO':
            raise RuntimeError('0.17S observation flag changed')
        categories = sum(int(row[k]) for k in (
            'reserve_safe_precharge_events',
            'physical_only_reserve_breached_events',
            'no_physically_reachable_dc_proxy_events'
        ))
        eq('0.17S event categories', categories, 101)
        sgroup[f].append(row)

    expected_s = {0.:1, .10:32, .25:32, .50:32, .75:32, .90:32, 1.:1}
    eq('0.17S loss levels', {k:len(v) for k,v in sgroup.items()}, expected_s)

    tgroup = defaultdict(list)
    for row in t:
        road = level(row['road_loss_fraction'])
        site = level(row['site_loss_fraction'])
        if road not in ROAD_LEVELS or site not in SITE_LEVELS:
            raise RuntimeError('0.17T unrecognized loss level')
        if row['observed_mission_success'] != 'NO':
            raise RuntimeError('0.17T observation flag changed')
        categories = sum(int(row[k]) for k in (
            'reserve_safe', 'physical_only_reserve_breached',
            'no_physical_dc_route', 'no_outbound_route'
        ))
        eq('0.17T event categories', categories, 101)
        tgroup[(road,site)].append(row)

    expected_t = {
        (r,z): (1 if r==0 else 3) * (1 if z in (0.,1.) else 3)
        for r in ROAD_LEVELS for z in SITE_LEVELS
    }
    eq('0.17T scenario cell counts', {k:len(v) for k,v in tgroup.items()}, expected_t)
    eq('0.17T road mask IDs', len({v['road_mask_id'] for v in t}), 7)
    eq('0.17T site mask IDs', len({v['site_mask_id'] for v in t}), 17)
    print('[LIVE] 162 and 119 scenario structures: VERIFIED', flush=True)

    # Verify each scenario contains exactly 101 unique events.
    # Reproduce 1717 zero-road event decisions from Stage 0.17S.
    s_events = {}
    s_count = Counter()
    for row in se:
        key = (row['scenario_id'], row['incident_number'])
        if key in s_events:
            raise RuntimeError('Duplicate 0.17S event')
        s_events[key] = row
        s_count[row['scenario_id']] += 1

    if set(s_count) != {r['scenario_id'] for r in s} or set(s_count.values()) != {101}:
        raise RuntimeError('0.17S event panel mismatch')

    t_count = Counter()
    replay = 0
    seen = set()
    for row in te:
        key = (row['joint_case_id'], row['incident_number'])
        if key in seen:
            raise RuntimeError('Duplicate 0.17T event')
        seen.add(key)
        t_count[row['joint_case_id']] += 1

        if level(row['road_loss_fraction']) == 0.:
            original = s_events.get((row['site_mask_id'], row['incident_number']))
            if original is None:
                raise RuntimeError('0.17S zero-road event missing')
            if (
                row['outage_class'] != original['outage_class']
                or row['selected_dc_source_id'] != original['selected_dc_proxy_source_id']
            ):
                raise RuntimeError('0.17T zero-road replay not exact')
            replay += 1

    if set(t_count) != {r['joint_case_id'] for r in t} or set(t_count.values()) != {101}:
        raise RuntimeError('0.17T event panel mismatch')

    eq('Exact zero-road replay events', replay, 1717)
    print('[LIVE] 1717 paired no-road event replays: EXACT', flush=True)

    # Independently check the published manuscript table values.
    expected_s_mean = {
        0:5., .10:4.875, .25:4.2188,
        .50:3.5938, .75:1.75, .90:.6562, 1:0.
    }
    fig14_stats = []
    for z in SITE_LEVELS:
        nums = [int(v['reserve_safe_precharge_events']) for v in sgroup[z]]
        avg = sum(nums)/len(nums)

        if abs(avg - expected_s_mean[z]) > .0001:
            raise RuntimeError('Figure14 manuscript/table mismatch: ' + str(z))

        fig14_stats.append((z, avg, min(nums), max(nums), len(nums)))
        print(
            f'SF_SITE_LOSS {z:.2f} N={len(nums)} '
            f'MEAN={avg:.6f} MIN={min(nums)} MAX={max(nums)}',
            flush=True
        )

    expected_t_means = [
        [5.,5.,5.,4.3333,1.6667,0.,0.],
        [3.6667,3.6667,3.6667,2.7778,1.2222,0.,0.],
        [2.6667,2.6667,2.6667,1.7778,.8889,0.,0.]
    ]
    grid = []
    for i, r in enumerate(ROAD_LEVELS):
        line = []
        for j, z in enumerate(SITE_LEVELS):
            grp = tgroup[(r,z)]
            mean = sum(int(v['reserve_safe']) for v in grp) / len(grp)

            if abs(mean-expected_t_means[i][j]) > .0001:
                raise RuntimeError(f'Figure15 manuscript/table mismatch: {r}/{z}')

            line.append(mean)
        grid.append(line)

    print('[LIVE] Figure14/15 manuscript table means: VERIFIED', flush=True)

    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import numpy as np

    plt.rcParams.update({
        'font.family':'DejaVu Sans',
        'font.size':10,
        'axes.spines.top':False,
        'axes.spines.right':False,
        'pdf.fonttype':42,
        'ps.fonttype':42,
        'savefig.facecolor':'white'
    })
    FIG.mkdir(parents=True, exist_ok=True)

    # FIGURE 14: mean and fixed-mask min-max range.
    fig, ax = plt.subplots(figsize=(8.8,5.9))

    x = [100*z for z,*_ in fig14_stats]
    y = [m for _,m,*_ in fig14_stats]
    lo = [m-low for _,m,low,*_ in fig14_stats]
    hi = [high-m for _,m,low,high,_ in fig14_stats]

    ax.errorbar(
        x, y, yerr=[lo,hi], fmt='o-',
        linewidth=2, capsize=6, markersize=7,
        label='Maske ortalaması ve min–maks aralığı'
    )
    ax.axhline(
        5, linestyle='--', linewidth=1,
        color='gray', label='Kayıpsız kontrol: 5 olay'
    )
    ax.set_xticks(x, [f'%{z:g}' for z in x])
    ax.set_ylim(-.35,6.1)
    ax.set_yticks(range(0,6))
    ax.set_ylabel('Rezerv-uyumlu olay sayısı (101 olay içinden)')
    ax.set_xlabel('Varsayımsal DC kaynak kaybı')
    ax.set_title(
        'San Francisco · DC kaynak kaybı duyarlılığı (0.17S)',
        loc='left', weight='bold'
    )
    ax.grid(axis='y',alpha=.2)
    ax.legend(loc='upper right', fontsize=9, frameon=False)

    for z,m,low,high,n in fig14_stats:
        ax.annotate(
            f'n={n}', (100*z,high),
            textcoords='offset points',
            xytext=(0,6), ha='center', fontsize=8
        )

    fig.subplots_adjust(left=.15,right=.97,bottom=.23,top=.87)
    fig.text(
        .03,.025,
        '274 DC kaynak kimliği · 101 model olayı · 162 sabit senaryo. '
        'Hata çubukları maske min–maks aralığıdır, güven aralığı değildir.\n'
        'Gözlenmiş şarj hizmeti veya gerçek afet olasılığı temsil edilmez.',
        fontsize=8, va='bottom'
    )

    p14 = draw_pdf(
        fig, 'fig14_sf_site_loss.pdf',
        'FromNCharge Şekil 14 - SF DC kaynak kaybı'
    )
    plt.close(fig)

    # FIGURE 15: matched 3 x 7 road/site-loss matrix.
    fig, ax = plt.subplots(figsize=(9.0,5.2))
    z = np.asarray(grid)

    im = ax.imshow(
        z, cmap='viridis',
        vmin=0, vmax=5,
        aspect='auto'
    )
    ax.set_xticks(
        range(7),
        [f'%{100*w:g}' for w in SITE_LEVELS]
    )
    ax.set_yticks(range(3), ['%0','%0,1','%0,5'])
    ax.set_xlabel('Varsayımsal DC kaynak kaybı')
    ax.set_ylabel('Varsayımsal fiziksel yol kesimi kaybı')
    ax.set_title(
        'San Francisco · eşlenik yol ve DC kaybı (0.17T)',
        loc='left', weight='bold'
    )

    for i,r in enumerate(ROAD_LEVELS):
        for j,site in enumerate(SITE_LEVELS):
            n = len(tgroup[(r,site)])
            ax.text(
                j,i,f'{grid[i][j]:.2f}\nn={n}',
                ha='center',va='center',
                fontsize=9,
                color=('white' if grid[i][j]<3.5 else 'black')
            )

    cbar = fig.colorbar(im,ax=ax,shrink=.87,pad=.03)
    cbar.set_label(
        'Rezerv-uyumlu olay sayısı (101 olay içinden)'
    )
    fig.subplots_adjust(left=.15,right=.92,bottom=.24,top=.85)
    fig.text(
        .025,.025,
        '119 eşlenik senaryo (7 yol × 17 DC maskesi); '
        'hücreler sabit-maskeli aritmetik ortalamadır.\n'
        'n = hücredeki eşlenik senaryo sayısı, '
        'bağımsız gözlem veya güven aralığı değildir.',
        fontsize=8,va='bottom'
    )

    p15 = draw_pdf(
        fig, 'fig15_sf_joint_loss.pdf',
        'FromNCharge Şekil 15 - SF birleşik kayıp'
    )
    plt.close(fig)

    audit = {
        'stage':'FIG-14-15B',
        'status':'SF_FIG14_FIG15_AUDITED_PDF_CREATED',
        'source_17s_audit_sha256':digest(ps),
        'source_17t_audit_sha256':digest(pt),
        'source_17s_summary_sha256':digest(ps_csv),
        'source_17s_event_sha256':digest(ps_events_csv),
        'source_17t_summary_sha256':digest(pt_csv),
        'source_17t_event_sha256':digest(pt_events_csv),
        'site_loss_scenarios':162,
        'joint_road_site_scenarios':119,
        'event_rows_17s':16362,
        'event_rows_17t':12019,
        'zero_road_replay_events':1717,
        'figure14_pdf':str(p14.relative_to(ROOT)),
        'figure14_sha256':digest(p14),
        'figure15_pdf':str(p15.relative_to(ROOT)),
        'figure15_sha256':digest(p15),
        'fixed_mask_ranges_not_confidence_intervals':True,
        'observed_emergency_ev_outcome':False,
        'prior_results_modified':False,
        'manuscript_modified':False,
        'raw_sources_modified':False
    }

    out = TAB / 'stage_fig14_15_sf_pdf_audit.json'
    payload = (
        json.dumps(audit,indent=2,ensure_ascii=False) + '\n'
    ).encode('utf-8')

    if out.exists() and out.read_bytes() != payload:
        raise RuntimeError(
            'Existing figure audit differs: ' + str(out)
        )
    if not out.exists():
        out.write_bytes(payload)

    print('\n========== FINAL SF FIGURES 14-15 ==========',flush=True)
    print('STATUS:',audit['status'])
    print('FIG14_SHA256:',audit['figure14_sha256'])
    print('FIG15_SHA256:',audit['figure15_sha256'])
    print('AUDIT_SHA256:',digest(out))
    print('SOURCE_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END ==========',flush=True)


if __name__ == '__main__':
    main()
