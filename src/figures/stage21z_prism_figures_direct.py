#!/usr/bin/env python3
"""Build seven Prism-ready PDF figures after independent audit PASS."""
import sys
import csv
import json
from pathlib import Path
from collections import defaultdict

import numpy as np

ROOT = Path('/home/msoylu/alper/FromNCharge')
BASE = ROOT / 'results/audits/stage21y'
AUD = BASE / 'independent_cpsat_full206_direct_v1'
FULL = BASE / 'stage21z_full206_v1_20261128T080134521227Z/summary.json'
RISK = ROOT / 'results/audits/stage21e/stage21e_scenario_risk_20261125T172032443962Z.csv'
REL12 = BASE / 'stage21z_gain_cost_relaxation_20261128T140141285646Z/summary.json'
REL510 = BASE / 'stage21z_gain_cost_relaxation_20261129T102926343835Z/summary.json'

NAMES = [
    'fig01_study_workflow',
    'fig02_measured_charge_profiles',
    'fig03_london_local_risk_severity',
    'fig04_london_station_redistribution',
    'fig05_gain_tolerance_response',
    'supp_raca_tradeoff',
    'fig05_seattle_nominal_measured_threshold'
]

def check(ok, message):
    if not ok:
        raise RuntimeError(message)

def read(path):
    check(path.is_file(), 'MISSING: ' + str(path))
    return json.loads(path.read_text())

def sha(path):
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest()

def main():
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyBboxPatch

    audit = read(AUD / 'summary.json')

    check(
        audit['status'] == 'PASS'
        and audit['completed'] == 206
        and audit['counts'] == {'CONFIRMED': 206}
        and audit['original_index_sha256'] == sha(FULL),
        'INDEPENDENT_206_AUDIT_REQUIRED'
    )

    with RISK.open(newline='', encoding='utf-8-sig') as f:
        risk = list(csv.DictReader(f))

    check(len(risk) == 1024, 'RISK_SOURCE_NOT_1024')

    by_loss = defaultdict(list)

    for row in risk:
        by_loss[float(row['site_loss_fraction'])].append(row)

    expected_risk = [
        (0.0, 128, 128, 0, 0, 9),
        (0.5, 384, 358, 19, 7, 31),
        (0.9, 384, 224, 145, 15, 166),
        (1.0, 128, 0, 128, 0, 0)
    ]

    for loss, total, positive, zero, negative, mixed in expected_risk:
        rows = by_loss[loss]
        values = [int(r['net_gain_pairs']) for r in rows]

        observed = (
            len(rows),
            sum(x > 0 for x in values),
            sum(x == 0 for x in values),
            sum(x < 0 for x in values),
            sum(int(r['mixed_station_outcomes']) == 1 for r in rows)
        )

        check(
            observed == (total, positive, zero, negative, mixed),
            f'PRIMARY_RISK_SOURCE_MISMATCH_{loss}'
        )

    for path, expected in [
        (REL12, {
            'GAIN_MINUS_1_BASE_COST': 112,
            'GAIN_MINUS_2_BASE_COST': 96
        }),
        (REL510, {
            'GAIN_MINUS_5_BASE_COST': 63,
            'GAIN_MINUS_10_BASE_COST': 38
        })
    ]:
        doc = read(path)
        check(
            doc['status'] == 'PASS' and doc['completed'] == 206,
            'RELAXATION_SOURCE_NOT_PASS'
        )

        for tag, count in expected.items():
            s = doc['scenarios'][tag]

            check(
                s['UNAVOIDABLE'] == count
                and s['AVOIDABLE'] == 206 - count,
                'RELAXATION_RESULTS_CHANGED_' + tag
            )

    DEST = ROOT / 'figures'
    DEST.mkdir(exist_ok=True)

    plt.rcParams.update({
        'font.family': 'DejaVu Sans',
        'font.size': 10,
        'pdf.fonttype': 42,
        'axes.spines.top': False,
        'axes.spines.right': False
    })

    BLUE = '#214A72'
    TEAL = '#138E86'
    ORANGE = '#DC9434'
    RED = '#B34D45'
    GRAY = '#66788B'

    paths = []

    def save(fig, name):
        path = DEST / (name + '.pdf')
        fig.savefig(
            path,
            format='pdf',
            bbox_inches='tight',
            pad_inches=0.2
        )
        plt.close(fig)

        check(
            path.is_file() and path.stat().st_size > 3000,
            'INVALID_PDF_' + name
        )

        paths.append(path)
        print('PDF_READY:', path, flush=True)

    # FIGURE 1 — Study workflow
    fig, ax = plt.subplots(figsize=(11.5, 5))
    ax.set(xlim=(0, 11.5), ylim=(0, 5))
    ax.axis('off')

    blocks = [
        (.2, 3, 3, 'Directed road access', '32 London network masks'),
        (4.1, 3, 3, 'Measured charging energy', 'EPFL DC / KIT AC'),
        (8, 3, 3.3, 'London primary', '1,024 scenarios; 206 mixed'),
        (.35, .5, 3, 'Seattle', 'Energy threshold checks'),
        (4.3, .5, 3, 'San Francisco', 'Charging reserve'),
        (8.2, .5, 3, 'Berlin', 'Fast-charge reachability')
    ]

    for x, y, width, title, subtitle in blocks:
        ax.add_patch(FancyBboxPatch(
            (x, y), width, 1.2,
            boxstyle='round,pad=.1',
            facecolor='#F2F6FA',
            edgecolor=BLUE,
            lw=1.1
        ))
        ax.text(x+.12, y+.75, title, weight='bold', fontsize=11)
        ax.text(x+.12, y+.3, subtitle, fontsize=9)

    for x1, x2 in [(3.25, 4.02), (7.15, 7.94)]:
        ax.annotate(
            '', xy=(x2, 3.6), xytext=(x1, 3.6),
            arrowprops=dict(arrowstyle='->', lw=1.7, color=GRAY)
        )

    ax.text(
        5.75, 2.15,
        'Independent city-specific checks; no pooled inference',
        ha='center', color=GRAY
    )
    save(fig, NAMES[0])

    # FIGURE 2 — Measured energy quantiles
    rows = [
        ('EPFL DC / 11 kW', 2.5667, 2.7500, 2.7500, 1650),
        ('EPFL DC / 50 kW', 10.3059, 12.5000, 12.5000, 1650),
        ('KIT AC / 11 kW', .6151, 1.4500, 1.5576, 18),
        ('KIT AC / 50 kW', .6151, 1.4500, 1.5594, 18)
    ]

    fig, ax = plt.subplots(figsize=(9.5, 4.3))
    ys = [3, 2, 1, 0]

    for y, (label, p10, med, p90, n) in zip(ys, rows):
        color = TEAL if label.startswith('EPFL') else ORANGE
        ax.plot([p10, p90], [y, y], lw=6, color=color, alpha=.5)
        ax.plot(med, y, 'o', color=color, ms=9)
        ax.text(p90+.19, y, f'{med:.3f} kWh', va='center', fontsize=9)

    ax.set(
        yticks=ys,
        yticklabels=[f'{r[0]} (n={r[4]})' for r in rows],
        xlabel='15-minute delivered energy (kWh)',
        xlim=(0, 14.5),
        title='P10–median–P90 under hypothetical power caps'
    )
    ax.grid(axis='x', alpha=.18)
    fig.tight_layout()
    save(fig, NAMES[1])

    # FIGURE 3 — London 1,024 scenarios
    positive = np.array([128, 358, 224, 0])
    zero = np.array([0, 19, 145, 128])
    negative = np.array([0, 7, 15, 0])
    mixed = [9, 31, 166, 0]
    x = np.arange(4)

    fig, (ax, bx) = plt.subplots(1, 2, figsize=(11, 4.5))

    ax.bar(x, positive, color=TEAL, label='Positive net')
    ax.bar(x, zero, bottom=positive, color=GRAY, label='Zero net')
    ax.bar(
        x, negative, bottom=positive+zero,
        color=RED, label='Negative net'
    )
    ax.set(
        xticks=x,
        xticklabels=['0%', '50%', '90%', '100%'],
        ylabel='Scenarios',
        title='Net aggregate gain'
    )
    ax.legend(frameon=False, fontsize=8)

    bx.bar(x, mixed, color=BLUE)
    bx.set(
        xticks=x,
        xticklabels=['0%', '50%', '90%', '100%'],
        ylabel='Mixed station outcomes',
        title='Mixed station-level signs'
    )
    fig.tight_layout()
    save(fig, NAMES[2])

    # FIGURE 4 — Descriptive station redistribution examples
    paired = [142, 7, 24, 211]
    labels = ['90% only', '50% only', 'Both', 'Neither']

    fig, (ax, bx) = plt.subplots(1, 2, figsize=(11, 4.5))

    ax.bar(range(4), paired, color=[ORANGE, BLUE, TEAL, GRAY])
    ax.set(
        xticks=range(4),
        xticklabels=labels,
        ylabel='Matched configurations',
        title='Mixed signs: 50% versus 90% site loss'
    )

    stations = ['Dockhead', 'Brixton', 'Islington', 'New Cross']
    losses = [22, 12, 1, 11]
    y = np.arange(4)

    bx.barh(y, losses, color=RED)
    bx.set(
        yticks=y,
        yticklabels=stations,
        xlabel='Net lost feasible holdout pairs',
        title='Illustrative station losses'
    )
    bx.invert_yaxis()
    fig.tight_layout()
    save(fig, NAMES[3])

    # FIGURE 5 — MILP gain-tolerance response
    gaps = [0, 1, 2, 5, 10]
    unavoidable = [152, 112, 96, 63, 38]
    avoidable = [206-v for v in unavoidable]

    fig, ax = plt.subplots(figsize=(8.8, 4.8))

    ax.plot(
        gaps, unavoidable, 'o-',
        color=BLUE, lw=2.4,
        label='Conditionally unavoidable'
    )
    ax.plot(
        gaps, avoidable, 's-',
        color=TEAL, lw=2.4,
        label='Loss-free alternative exists'
    )
    ax.set(
        xticks=gaps,
        ylim=(0, 215),
        xlabel='Permitted training-feasible-pair shortfall',
        ylabel='Configurations (n=206)',
        title='Ex-post MILP feasibility: gain-tolerance response'
    )
    ax.grid(axis='y', alpha=.2)
    ax.legend(frameon=False)

    for gap, value in zip(gaps, unavoidable):
        ax.annotate(
            f'{value}/206', (gap, value),
            textcoords='offset points',
            xytext=(0, 9),
            ha='center',
            fontsize=9
        )

    fig.tight_layout()
    save(fig, NAMES[4])

    # SUPPLEMENTARY — RACA exploratory comparison
    raca = [
        ('O101/1',1568,1566,0,0),
        ('Q25/1',1547,1547,0,0),
        ('Q50/1',1583,1583,26,26),
        ('Q75/1',1591,1591,24,24),
        ('O101/2',1662,1669,29,11),
        ('Q25/2',1630,1626,5,0),
        ('Q50/2',1678,1678,15,15),
        ('Q75/2',1627,1627,17,17),
        ('O101/3',1805,1802,8,0),
        ('Q25/3',1800,1785,8,1),
        ('Q50/3',1828,1815,8,0),
        ('Q75/3',1817,1831,22,1)
    ]

    changes = [z[2]-z[1] for z in raca]
    reductions = [z[3]-z[4] for z in raca]

    check(
        sum(changes) == -16 and sum(reductions) == 67,
        'RACA_TABLE_RECONCILIATION_FAILED'
    )

    fig, (ax, bx) = plt.subplots(
        1, 2, figsize=(10.5, 5.6), sharey=True
    )
    y = np.arange(12)

    ax.barh(
        y, changes,
        color=[TEAL if v >= 0 else RED for v in changes]
    )
    bx.barh(y, reductions, color=TEAL)

    ax.set(
        yticks=y,
        yticklabels=[z[0] for z in raca],
        xlabel='Change in holdout-feasible pairs',
        title='Selected versus standard'
    )
    bx.set(
        xlabel='Reduction in worst-station loss',
        title='RACA sensitivity'
    )
    ax.invert_yaxis()
    fig.tight_layout()
    save(fig, NAMES[5])

    # SUPPLEMENTARY — Seattle energy thresholds
    fig, ax = plt.subplots(figsize=(9.2, 4.2))

    for label, value, color in [
        ('P10', 4.335, TEAL),
        ('P50', 7.602, TEAL),
        ('P90', 9.848, TEAL),
        ('Nominal', 11.25, BLUE)
    ]:
        ax.axvline(value, ls='--', color=color)
        ax.text(
            value+.08,
            .85 if label != 'P90' else .92,
            label + ' ' + str(value),
            rotation=90,
            fontsize=9,
            va='bottom'
        )

    for label, required, y, color in [
        ('H', 10.095, .5, RED),
        ('M', 7.615, .2, ORANGE)
    ]:
        ax.plot([0, required], [y, y], lw=3, color=color)
        ax.plot([required], [y], 'o', ms=10, color=color)
        ax.text(
            required+.13, y,
            label + f' {required:.3f} kWh',
            va='center'
        )

    ax.set(
        xlim=(0, 13.6),
        ylim=(0, 1.45),
        yticks=[],
        xlabel='15-minute battery-side energy (kWh)',
        title='Seattle: nominal vs measured threshold (one incident)'
    )
    ax.grid(axis='x', alpha=.2)
    fig.tight_layout()
    save(fig, NAMES[6])

    # Write final reproducibility manifest
    manifest = {
        'status': 'PASS',
        'figure_count': len(paths),
        'pdf_sha256': {p.name: sha(p) for p in paths},
        'source_sha256': {
            'risk_csv': sha(RISK),
            'full206': sha(FULL),
            'relax_1_2': sha(REL12),
            'relax_5_10': sha(REL510),
            'independent_cpsat': sha(AUD / 'summary.json')
        }
    }

    report_dir = ROOT / 'results/audits/figure_builds'
    report_dir.mkdir(parents=True, exist_ok=True)

    (report_dir / 'prism_v11_direct_manifest.json').write_text(
        json.dumps(manifest, indent=2)
    )

    check(len(paths) == 7, 'EXPECTED_SEVEN_PDFS')

    print('========== FIGURES FINAL ==========', flush=True)
    print('FIGURES_FINAL_STATUS: PASS', flush=True)
    print('PDF_COUNT: 7', flush=True)
    print('DIRECTORY:', DEST, flush=True)

if __name__ == '__main__':
    main()
