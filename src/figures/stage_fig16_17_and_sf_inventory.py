#!/usr/bin/env python3
"""FromNCharge manuscript Figure 16/17 generator and
San Francisco Figure 14/15 source discovery.

Read-only access to audited research results.
No manuscript modification and no synthetic research data.
"""

import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
TAB = ROOT / 'results/tables'
FIG = ROOT / 'results/figures'

FAMILY = [
    'original101',
    'corridor_q25',
    'corridor_q50',
    'corridor_q75',
    'corridor_q50_repeat',
]

LABELS = [
    'Özgün 101',
    'Koridor %25',
    'Koridor %50',
    'Koridor %75',
    'Koridor %50 (kontrol)',
]


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for buf in iter(lambda: f.read(1048576), b''):
            h.update(buf)
    return h.hexdigest()


def checked_json(name, expected_status):
    p = TAB / name
    d = json.loads(p.read_text(encoding='utf-8'))

    if d.get('status') != expected_status:
        raise RuntimeError(
            'Invalid audit: ' + name
        )

    return p, d


def checked_csv(audit, field, hash_field):
    p = ROOT / audit[field]

    if not p.is_file() or sha(p) != audit[hash_field]:
        raise RuntimeError(
            'CSV SHA256 mismatch: ' + str(p)
        )

    with p.open(
        encoding='utf-8-sig',
        newline=''
    ) as f:
        return list(csv.DictReader(f))


def inventory_sf():
    print(
        '\n========== SF FIGURE 14/15 SOURCE INVENTORY ==========',
        flush=True
    )

    files = sorted(TAB.glob('*'))

    terms = (
        '17s',
        '17t',
        'sf_',
        'san_francisco',
        'sanfrancisco',
        'site_loss',
        'joint_loss',
    )

    candidates = [
        p for p in files
        if p.suffix.lower() in ('.csv', '.json')
        and any(t in p.name.lower() for t in terms)
    ]

    print('SF_CANDIDATE_FILES:', len(candidates))

    for p in candidates:
        print(
            '\nSOURCE:',
            p.relative_to(ROOT),
            'BYTES:',
            p.stat().st_size
        )

        if p.suffix.lower() == '.csv':
            try:
                with p.open(
                    encoding='utf-8-sig',
                    newline=''
                ) as f:
                    reader = csv.DictReader(f)

                    print(
                        'COLUMNS:',
                        reader.fieldnames
                    )
                    print(
                        'FIRST_ROW:',
                        next(reader, None)
                    )
            except Exception as exc:
                print('SOURCE_ERROR:', str(exc))

        elif p.stat().st_size < 2000000:
            try:
                obj = json.loads(
                    p.read_text(encoding='utf-8')
                )

                if isinstance(obj, dict):
                    for k, v in obj.items():
                        if any(t in k.lower() for t in (
                            'status',
                            'scenario',
                            'csv',
                            'sha256',
                            'source',
                            'mask',
                            'file',
                        )):
                            if isinstance(
                                v,
                                (str, int, float, bool, type(None))
                            ):
                                print('AUDIT:', k, '=', v)

            except Exception as exc:
                print('SOURCE_ERROR:', str(exc))

    print(
        '\nSF_FIG14_GENERATED: NO - source column contract pending'
    )
    print(
        'SF_FIG15_GENERATED: NO - source column contract pending'
    )


def main():
    print(
        '========== FROMNCHARGE FIGURES 14-17 ==========',
        flush=True
    )

    _, a_cc = checked_json(
        'stage16cc_london_equal164_mission_route_audit.json',
        'LONDON_EQUAL164_HOLDOUT_DIRECTED_ROUTES_AUDITED'
    )

    a_d_path, a_d = checked_json(
        'stage16d_london_equal164_charge_mission_audit.json',
        'EQUAL164_CHARGING_MISSION_SENSITIVITY_COMPLETED'
    )

    a_e_path, a_e = checked_json(
        'stage16e_london_station_cluster_audit.json',
        'STATION_CLUSTER_PAIRED_SENSITIVITY_COMPLETED'
    )

    _, a_f = checked_json(
        'stage16f_london_manuscript_ready_audit.json',
        'BALANCED_FAMILY_AND_TOPOLOGY_REPORT_AUDITED'
    )

    if (
        a_e['source_16d_audit_sha256']
        != sha(a_d_path)
    ):
        raise RuntimeError('16D/16E lineage mismatch')

    if (
        a_f['upstream_16d_audit_sha256'] != sha(a_d_path)
        or a_f['upstream_16e_audit_sha256'] != sha(a_e_path)
    ):
        raise RuntimeError('16F lineage mismatch')

    if (
        a_cc['mask_count'],
        a_cc['arcs_removed_per_mask'],
        a_cc['holdout_pairs']
    ) != (33, 164, 3096):
        raise RuntimeError('16CC cohort changed')

    if (
        a_f['primary_road_masks'],
        a_f['primary_scenarios']
    ) != (32, 1024):
        raise RuntimeError('16F primary design changed')

    routes = checked_csv(
        a_cc, 'summary_csv', 'summary_sha256'
    )
    cluster = checked_csv(
        a_e, 'output_csv', 'output_sha256'
    )
    comparison = checked_csv(
        a_f, 'report_csv', 'report_csv_sha256'
    )

    if len(routes) != 33 or len(cluster) != 86:
        raise RuntimeError(
            'Figure source rowcounts mismatch'
        )

    groups = defaultdict(list)

    for v in routes:
        groups[v['road_variant']].append(v)

        if (
            int(v['removed_directed_arcs']) != 164
            or int(v['holdout_pairs']) != 3096
        ):
            raise RuntimeError(
                'Route mask budget mismatch'
            )

    counts = Counter({
        x: len(groups[x]) for x in FAMILY
    })

    if [counts[x] for x in FAMILY] != [
        8, 8, 8, 8, 1
    ]:
        raise RuntimeError(
            'Figure16 mask family mismatch'
        )

    fam = {
        r['road_variant']: r
        for r in cluster
        if r['level'] == 'ROAD_FAMILY_ALL_SITE_SETTINGS'
    }

    if set(fam) != set(FAMILY):
        raise RuntimeError(
            'Figure17 family contrast missing'
        )

    for k in FAMILY:
        if int(
            fam[k]['fixed_road_masks']
        ) != len(groups[k]):
            raise RuntimeError(
                'Figure17 family mask count mismatch'
            )

    lossrows = [
        r for r in comparison
        if r['level'] == 'loss'
        and r['road_variant'] == 'ALL'
    ]

    losses = {
        float(r['setting']): r
        for r in lossrows
    }

    if set(losses) != {0.0, 0.5, 0.9, 1.0}:
        raise RuntimeError(
            'Figure17 site-loss levels mismatch'
        )

    if float(
        losses[1.0]['refit_minus_frozen_mean_pp']
    ) != 0.0:
        raise RuntimeError(
            '100 percent site-loss control failed'
        )

    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    plt.rcParams.update({
        'font.family': 'DejaVu Sans',
        'font.size': 10,
        'axes.spines.top': False,
        'axes.spines.right': False,
        'pdf.fonttype': 42,
        'ps.fonttype': 42,
        'savefig.facecolor': 'white'
    })

    FIG.mkdir(parents=True, exist_ok=True)

    # FIGURE 16: Equal road-closure budget,
    # paired London mission-route outcomes.

    fig, axes = plt.subplots(
        2, 1,
        figsize=(9.2, 7.7),
        sharex=True
    )

    fig.subplots_adjust(
        left=0.16,
        right=0.97,
        top=0.92,
        bottom=0.23,
        hspace=0.17
    )

    metrics = [
        (
            'newly_unreachable',
            'Yeni erişilemeyen istasyon–olay çifti (sayı)'
        ),
        (
            'detoured_gt10m',
            '10 m üzerinde uzayan erişilebilir çift (sayı)'
        ),
    ]

    for ax, (column, ylabel) in zip(axes, metrics):
        for j, name in enumerate(FAMILY):
            values = sorted(
                float(r[column])
                for r in groups[name]
            )

            n = len(values)

            if n == 1:
                shift = [0.0]
            else:
                shift = [
                    -0.16 + 0.32 * i / (n - 1)
                    for i in range(n)
                ]

            ax.scatter(
                [j + s for s in shift],
                values,
                s=28 if n == 1 else 22,
                alpha=0.80,
                zorder=3
            )

            if n % 2:
                median = values[n // 2]
            else:
                median = (
                    values[n // 2 - 1]
                    + values[n // 2]
                ) / 2

            ax.plot(
                [j - 0.25, j + 0.25],
                [median, median],
                color='black',
                lw=2.3,
                zorder=4
            )

        ax.set_ylabel(ylabel)
        ax.grid(axis='y', alpha=0.2)

    axes[0].set_title(
        'Londra · eşit 164 yönlü kenar kaybı',
        loc='left',
        fontweight='bold'
    )

    axes[1].set_xticks(
        range(len(FAMILY)),
        LABELS,
        rotation=10,
        ha='right'
    )

    axes[1].set_xlabel(
        'Yol-kapanma maskesi ailesi'
    )

    fig.text(
        0.035, 0.03,
        'Nokta: sabit tohumlu bir maske; '
        'siyah çizgi: aile medyanı.\n'
        '3.096 test çifti/maske; toplam 33 maske. '
        'Gerçek arıza sıklığı veya güven aralığı değildir.',
        fontsize=8,
        va='bottom'
    )

    p16 = FIG / 'fig16_london_equal164_routes.pdf'

    fig.savefig(
        p16,
        format='pdf',
        bbox_inches='tight',
        pad_inches=0.27,
        metadata={
            'Title':
            'FromNCharge Figure 16 - London equal-164 routes'
        }
    )
    plt.close(fig)

    # FIGURE 17: Paired station-cluster sensitivity
    # and site-loss-conditional reassignment gains.

    f4 = FAMILY[:4]

    means = [
        float(fam[k]['refit_minus_frozen_pp'])
        for k in f4
    ]

    low = [
        float(
            fam[k]['refit_minus_frozen_station_cluster_p025_pp']
        )
        for k in f4
    ]

    high = [
        float(
            fam[k]['refit_minus_frozen_station_cluster_p975_pp']
        )
        for k in f4
    ]

    y = list(range(len(f4)))

    fig, (ax1, ax2) = plt.subplots(
        1, 2,
        figsize=(11.5, 6.2),
        gridspec_kw={'width_ratios': [1.3, 1]}
    )

    fig.subplots_adjust(
        left=0.16,
        right=0.96,
        top=0.82,
        bottom=0.29,
        wspace=0.54
    )

    left_error = [
        m - l for m, l in zip(means, low)
    ]
    right_error = [
        h - m for m, h in zip(means, high)
    ]

    if any(
        x < -1e-9
        for x in left_error + right_error
    ):
        raise RuntimeError(
            'Invalid cluster sensitivity bounds'
        )

    ax1.errorbar(
        means,
        y,
        xerr=[left_error, right_error],
        fmt='o',
        capsize=4,
        markersize=6,
        linewidth=1.5
    )

    ax1.axvline(
        0,
        ls='--',
        lw=1,
        color='black',
        alpha=0.5
    )

    ax1.set_yticks(y, LABELS[:4])
    ax1.invert_yaxis()

    ax1.set_xlabel(
        'Yeniden atama − sabit atama\n(yüzde puan)'
    )

    ax1.set_title(
        'A · Yol ailesi',
        loc='left',
        fontweight='bold'
    )
    ax1.grid(axis='x', alpha=0.2)

    xv = [0, 50, 90, 100]

    values = [
        float(
            losses[x / 100.0]['refit_minus_frozen_mean_pp']
        )
        for x in xv
    ]

    ax2.plot(
        xv, values,
        'o-',
        linewidth=2,
        markersize=6
    )

    ax2.axhline(
        0,
        ls='--',
        lw=1,
        color='black',
        alpha=0.5
    )

    ax2.set_xticks(
        xv,
        ['%0', '%50', '%90', '%100'],
        rotation=20,
        ha='right'
    )

    ax2.set_ylabel(
        'Ortalama katkı (yüzde puan)'
    )

    ax2.set_xlabel(
        'Varsayımsal şarj konumu kaybı'
    )

    ax2.set_title(
        'B · Şarj konumu kaybı',
        loc='left',
        fontweight='bold'
    )
    ax2.grid(axis='y', alpha=0.2)

    fig.suptitle(
        'Londra · eşit bütçeli kapanmalarda '
        'atama yeniden optimizasyonu',
        fontweight='bold',
        fontsize=13
    )

    fig.text(
        0.035, 0.03,
        'Dengeli ana analiz: 32 maske × 32 senaryo = '
        '1.024 eşleştirilmiş hücre. '
        'Sol aralıklar: 101 istasyonun\n'
        '2.000 kez yeniden örneklenmesinin koşullu '
        '%2,5–%97,5 yüzdelikleri; '
        'yol ve şarj maskeleri sabit.\n'
        'Ek Q50-tekrar maskesi yalnız kontrol amaçlıdır. '
        'Gerçek arıza güven aralığı değildir.',
        fontsize=8,
        va='bottom'
    )

    p17 = FIG / 'fig17_london_equal164_assignment.pdf'

    fig.savefig(
        p17,
        format='pdf',
        bbox_inches='tight',
        pad_inches=0.30,
        metadata={
            'Title':
            'FromNCharge Figure 17 - London charger reassignment'
        }
    )
    plt.close(fig)

    for label, p in [
        ('16', p16),
        ('17', p17)
    ]:
        if (
            p.stat().st_size < 3000
            or p.read_bytes()[:5] != b'%PDF-'
        ):
            raise RuntimeError(
                'Invalid PDF: Figure ' + label
            )

        print(
            'FIG_' + label + '_PDF:',
            p.relative_to(ROOT)
        )
        print(
            'FIG_' + label + '_BYTES:',
            p.stat().st_size
        )
        print(
            'FIG_' + label + '_SHA256:',
            sha(p)
        )

    print(
        'LONDON_FIGURES_STATUS: '
        'GENERATED_FROM_CHECKSUMMED_CSV'
    )

    inventory_sf()

    print('\nSOURCE_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END ==========', flush=True)


if __name__ == '__main__':
    main()
