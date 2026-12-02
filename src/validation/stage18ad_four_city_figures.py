#!/usr/bin/env python3
"""FromNCharge 0.18AD: figures of distinct city estimands.

All sources SHA256 verified.
No pooled city success rates.
No modifications to existing results or Prism manuscript.
"""

import csv
import hashlib
import json
import math
import os
import statistics
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use('Agg')

import matplotlib.pyplot as plt
import numpy as np

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
F = R / 'results/figures'

AB = T / 'stage18ab_four_city_comparability_audit.json'
AC = T / 'stage18ac_four_city_mechanism_readiness_audit.json'
AUD = T / 'stage18ad_four_city_figures_audit.json'

plt.rcParams.update({
    'font.family': 'DejaVu Sans',
    'font.size': 10,
    'axes.titlesize': 11,
    'axes.labelsize': 10,
    'savefig.dpi': 220,
    'svg.hashsalt': 'FromNCharge-stage18AD',
    'pdf.fonttype': 42,
    'ps.fonttype': 42,
})


def check(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def source(doc, key, required):
    meta = doc['verified_csvs'][key]
    p = (R / meta['path']).resolve()

    check(
        p.is_relative_to(R.resolve()) and p.is_file(),
        'Missing source: ' + key
    )

    check(
        sha(p) == meta['sha256'],
        'SHA256 mismatch: ' + key
    )

    with p.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        columns = reader.fieldnames or []

        check(
            len(columns) == len(set(columns)),
            'Duplicate columns: ' + key
        )

        check(
            set(required) <= set(columns),
            'Missing columns: ' + key
        )

        rows = list(reader)

    check(
        len(rows) == int(meta['rows']),
        'Unexpected row count: ' + key
    )

    check(
        all(None not in r and None not in r.values() for r in rows),
        'Malformed CSV: ' + key
    )

    print(
        'PLOT_SOURCE_VERIFIED:',
        key,
        len(rows),
        flush=True
    )

    return rows, p


def decimal(row, field):
    v = float(row[field])
    check(math.isfinite(v), 'Non-finite ' + field)
    return v


def integer(row, field):
    x = decimal(row, field)
    check(x.is_integer(), 'Non-integer ' + field)
    return int(x)


def stage_files():
    ab = json.loads(AB.read_text(encoding='utf-8'))
    ac = json.loads(AC.read_text(encoding='utf-8'))

    check(
        ab.get('status') ==
        'FOUR_CITY_SOURCE_VERIFIED_NONPOOLABLE_OUTCOME_MATRIX_AUDITED',
        'Stage18AB unverified'
    )

    check(
        ac.get('status') ==
        'FOUR_CITY_MECHANISM_SCHEMA_AND_LONDON_BERLIN_STRATA_AUDITED',
        'Stage18AC unverified'
    )

    check(
        ac['source_18ab_audit_sha256'] == sha(AB),
        '18AB to 18AC SHA256 mismatch'
    )

    for name, fp in [
        ('london_strata_csv', 'london_strata_sha256'),
        ('berlin_severity_csv', 'berlin_severity_sha256'),
    ]:
        p = (R / ac[name]).resolve()
        check(
            p.is_relative_to(R.resolve())
            and p.is_file()
            and sha(p) == ac[fp],
            '18AC artifact SHA256 mismatch'
        )

    s, ps = source(
        ab,
        'sf_joint_cases',
        (
            'road_loss_fraction',
            'site_loss_fraction',
            'reserve_safe',
            'observed_mission_success',
            'joint_case_id',
        )
    )

    e, pe = source(
        ab,
        'seattle_focal',
        (
            'profile',
            'positive_charging_essential_incremental_p50',
            'fixed_incident_count',
            'postcharge_success_observed',
        )
    )

    l, pl = source(
        ab,
        'london_scenarios',
        (
            'vehicle_profile',
            'site_loss_fraction',
            'refit_vs_frozen_pp',
            'frozen_charging_feasible',
            'refitted_charging_feasible',
            'holdout_pairs',
        )
    )

    b, pb = source(
        ab,
        'berlin_interactions',
        (
            'road_loss_bp',
            'road_rep',
            'site_rep',
            'excess_vs_additive_nodes',
            'road_only_loss',
            'site_only_loss',
            'joint_loss',
        )
    )

    return (
        ab,
        ac,
        (s, e, l, b),
        dict(
            sf=ps,
            seattle=pe,
            london=pl,
            berlin=pb,
        )
    )


def data_tables(rows):
    sf, sea, lon, ber = rows

    # San Francisco: only zero-road-loss controls.
    sf_bins = defaultdict(list)
    sf_control = []

    for r in sf:
        road_loss = decimal(r, 'road_loss_fraction')
        count = integer(r, 'reserve_safe')

        check(0 <= count <= 101, 'SF cohort count invalid')
        check(
            r['observed_mission_success'] == 'NO',
            'SF observation status changed'
        )

        if abs(road_loss) <= 1e-12:
            site_loss = round(
                100 * decimal(r, 'site_loss_fraction'),
                6
            )
            sf_bins[site_loss].append(count)
            sf_control.append(r)

    check(
        len(sf_control) == 17 and len(sf_bins) == 7,
        'SF baseline design unexpected'
    )

    check(
        sorted(len(v) for v in sf_bins.values())
        == [1, 1, 3, 3, 3, 3, 3],
        'SF repetition design unexpected'
    )

    # Seattle: positive measured-energy-essential benefits.
    sea_bins = defaultdict(list)

    for r in sea:
        profile = r['profile']

        check(
            profile in ('scenario_M', 'scenario_H'),
            'Unexpected Seattle vehicle profile'
        )

        count = integer(
            r,
            'positive_charging_essential_incremental_p50'
        )

        denominator = integer(r, 'fixed_incident_count')

        check(
            0 <= count <= denominator <= 1024,
            'Seattle cohort count invalid'
        )

        check(
            r['postcharge_success_observed'] == 'NO',
            'Seattle observation status changed'
        )

        sea_bins[profile].append(count)

    check(
        len(sea) == 70
        and set(sea_bins) == {'scenario_M', 'scenario_H'},
        'Seattle focal cohort mismatch'
    )

    # London: independent arithmetic.
    lon_bins = defaultdict(list)
    lon_values = []

    for r in lon:
        profile = r['vehicle_profile']

        check(
            profile in ('scenario_M', 'scenario_H'),
            'London vehicle profile changed'
        )

        site_loss = round(
            100 * decimal(r, 'site_loss_fraction'),
            6
        )

        denominator = integer(r, 'holdout_pairs')

        check(
            denominator == 3096,
            'London holdout denominator changed'
        )

        frozen = integer(
            r, 'frozen_charging_feasible'
        )

        refitted = integer(
            r, 'refitted_charging_feasible'
        )

        effect = (
            100 * (refitted - frozen) / denominator
        )

        check(
            abs(effect - decimal(r, 'refit_vs_frozen_pp'))
            <= 1.1e-6,
            'London effect arithmetic mismatch'
        )

        lon_bins[(profile, site_loss)].append(effect)
        lon_values.append(effect)

    check(
        len(lon) == 1056,
        'London scenario count changed'
    )

    signs = (
        sum(v > 1e-6 for v in lon_values),
        sum(abs(v) <= 1e-6 for v in lon_values),
        sum(v < -1e-6 for v in lon_values),
    )

    check(
        signs == (732, 302, 22),
        'London sign summary changed'
    )

    # Berlin: independent interaction arithmetic.
    ber_bins = defaultdict(list)

    for r in ber:
        bp = integer(r, 'road_loss_bp')

        check(
            bp in (10, 50),
            'Berlin road severity changed'
        )

        effect = integer(
            r, 'excess_vs_additive_nodes'
        )

        expected = (
            integer(r, 'joint_loss')
            - integer(r, 'road_only_loss')
            - integer(r, 'site_only_loss')
        )

        check(
            effect == expected,
            'Berlin interaction arithmetic changed'
        )

        ber_bins[bp].append((
            integer(r, 'road_rep'),
            integer(r, 'site_rep'),
            effect,
        ))

    check(
        len(ber_bins[10]) == 9
        and len(ber_bins[50]) == 9,
        'Berlin contrast grid incomplete'
    )

    values = [
        x
        for group in ber_bins.values()
        for _, _, x in group
    ]

    signs = (
        sum(x > 0 for x in values),
        sum(x == 0 for x in values),
        sum(x < 0 for x in values),
        max(values),
    )

    check(
        signs == (14, 4, 0, 6416),
        'Berlin interaction summary changed'
    )

    return sf_bins, sea_bins, lon_bins, ber_bins


def panel_sf(ax, bins):
    xs = sorted(bins)

    centers = [
        statistics.mean(bins[x])
        for x in xs
    ]

    lows = [
        min(bins[x])
        for x in xs
    ]

    highs = [
        max(bins[x])
        for x in xs
    ]

    ax.errorbar(
        xs,
        centers,
        yerr=[
            [a-b for a, b in zip(centers, lows)],
            [b-a for a, b in zip(centers, highs)],
        ],
        fmt='o-',
        capsize=3
    )

    ax.set(
        xlabel='Registered DC site loss (%)',
        ylabel='Reserve-safe arrivals (of 101)',
        title='A  San Francisco | selected incidents'
    )

    ax.set_xticks(xs)
    ax.grid(axis='y', alpha=.2)

    ax.text(
        .02, .98,
        'Road loss fixed at 0%\n'
        'Dots: descriptive mean; bars: min-max\n'
        'Not completed EV missions',
        transform=ax.transAxes,
        va='top',
        fontsize=8
    )


def panel_seattle(ax, bins):
    for j, key in enumerate(
        ('scenario_M', 'scenario_H')
    ):
        values = sorted(bins[key])

        offsets = [
            ((k % 9) - 4) * .018
            for k in range(len(values))
        ]

        ax.scatter(
            np.full(len(values), j) + offsets,
            values,
            s=21,
            alpha=.62,
            label=f'{key} (n={len(values)})'
        )

        ax.plot(
            [j-.23, j+.23],
            [statistics.median(values)] * 2,
            lw=2.4
        )

    ax.set(
        xlabel='Vehicle-energy scenario',
        ylabel='Charge-essential incremental count',
        title='B  Seattle | selected focus conditions'
    )

    ax.set_xticks([0, 1], ['M', 'H'])
    ax.set_xlim(-.5, 1.5)
    ax.grid(axis='y', alpha=.2)

    ax.text(
        .02, .98,
        'Points: focal scenario rows; line: median\n'
        'EPFL p50 15-min energy assumption\n'
        'Not observed completions',
        transform=ax.transAxes,
        va='top',
        fontsize=8
    )


def panel_london(ax, bins):
    for profile in ('scenario_M', 'scenario_H'):
        xs = sorted(
            x
            for p, x in bins
            if p == profile
        )

        means = [
            statistics.mean(bins[(profile, x)])
            for x in xs
        ]

        lows = [
            min(bins[(profile, x)])
            for x in xs
        ]

        highs = [
            max(bins[(profile, x)])
            for x in xs
        ]

        ax.plot(
            xs,
            means,
            'o-',
            label=profile.replace('scenario_', '')
        )

        ax.fill_between(
            xs,
            lows,
            highs,
            alpha=.13
        )

    ax.axhline(
        0,
        linewidth=.8,
        color='gray'
    )

    ax.set(
        xlabel='Charging site loss (%)',
        ylabel='Refit - frozen (percentage points)',
        title='C  London | 3,096 held-out pairs'
    )

    ax.legend(
        title='Profile',
        loc='best',
        fontsize=8
    )

    ax.grid(axis='y', alpha=.2)

    ax.text(
        .02, .03,
        'Means across repeated masks and port conditions\n'
        'Shading: full observed scenario range (not CI)',
        transform=ax.transAxes,
        va='bottom',
        fontsize=8
    )


def panel_berlin(ax, bins):
    for j, bp in enumerate((10, 50)):
        group = sorted(bins[bp])

        values = [
            x for _, _, x in group
        ]

        positions = [
            j + (i - 4) * .035
            for i in range(len(group))
        ]

        ax.scatter(
            positions,
            values,
            s=34,
            alpha=.7
        )

        ax.plot(
            [j-.24, j+.24],
            [statistics.median(values)] * 2,
            lw=2.4
        )

    ax.set_xticks(
        [0, 1],
        ['0.1%', '0.5%']
    )

    ax.set_xlim(-.5, 1.5)
    ax.set_yscale('symlog', linthresh=10)

    ax.set(
        xlabel='Endpoint-pair road loss',
        ylabel='Excess inaccessible road nodes (symlog)',
        title='D  Berlin | 18 mask contrasts'
    )

    ax.grid(axis='y', alpha=.2)

    ax.text(
        .02, .98,
        '9 mask contrasts per severity\n'
        'Line: median; 0 allowed\n'
        'Registry proxies, not operational DC',
        transform=ax.transAxes,
        va='top',
        fontsize=8
    )


def save_figure(fig, stem):
    outputs = {}

    for extension in ('png', 'pdf', 'svg'):
        p = F / (stem + '.' + extension)
        tmp = F / (stem + '.tmp.' + extension)

        opts = {}

        if extension == 'pdf':
            opts['metadata'] = {
                'Creator': 'FromNCharge 0.18AD',
                'CreationDate': None,
                'ModDate': None,
            }

        elif extension == 'svg':
            opts['metadata'] = {
                'Date': None,
            }

        elif extension == 'png':
            opts['metadata'] = {
                'Software': 'FromNCharge 0.18AD',
            }

        fig.savefig(
            tmp,
            format=extension,
            dpi=220,
            bbox_inches='tight',
            **opts
        )

        if p.exists():
            if p.read_bytes() != tmp.read_bytes():
                tmp.unlink()
                raise RuntimeError(
                    'Refusing different figure overwrite: '
                    + str(p)
                )
            tmp.unlink()

        else:
            os.replace(tmp, p)

        outputs[extension] = {
            'path': str(p.relative_to(R)),
            'sha256': sha(p),
            'bytes': p.stat().st_size,
        }

    return outputs


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18AD ==========',
        flush=True
    )

    F.mkdir(parents=True, exist_ok=True)

    ab, ac, rows, paths = stage_files()
    bins = data_tables(rows)

    print(
        'SF_BASELINE_SITE_LOSS_LEVELS:',
        sorted(bins[0]),
        flush=True
    )

    print(
        'SEATTLE_FOCAL_PROFILE_COUNTS:',
        {k: len(v) for k, v in bins[1].items()},
        flush=True
    )

    print(
        'LONDON_SITE_LOSS_LEVELS:',
        sorted(set(s for _, s in bins[2])),
        flush=True
    )

    print(
        'BERLIN_INTERACTION_MEANS:',
        {
            k: round(
                statistics.mean(
                    x for _, _, x in v
                ),
                6
            )
            for k, v in bins[3].items()
        },
        flush=True
    )

    panels = (
        (
            'sf_reserve_safe',
            panel_sf,
            bins[0]
        ),
        (
            'seattle_charge_essential',
            panel_seattle,
            bins[1]
        ),
        (
            'london_refit_effect',
            panel_london,
            bins[2]
        ),
        (
            'berlin_excess_access_loss',
            panel_berlin,
            bins[3]
        )
    )

    images = {}

    # Four independent city-specific figures.
    for stem, draw, values in panels:
        fig, ax = plt.subplots(
            figsize=(8.1, 5.1)
        )

        draw(ax, values)
        fig.tight_layout()

        images[stem] = save_figure(
            fig,
            'stage18ad_' + stem
        )

        plt.close(fig)

        print(
            'CITY_FIGURE:',
            stem,
            'PNG_SHA256:',
            images[stem]['png']['sha256'],
            flush=True
        )

    # One composite figure with four separate estimands.
    fig, axes = plt.subplots(
        2, 2,
        figsize=(15.8, 10.5)
    )

    for (_, draw, values), ax in zip(
        panels,
        axes.flat
    ):
        draw(ax, values)

    fig.suptitle(
        'Four cities, four distinct estimands — '
        'no pooled mission success rate',
        fontsize=14
    )

    fig.tight_layout(
        rect=(0, 0, 1, .967),
        h_pad=3.6,
        w_pad=2.5
    )

    images['four_city_overview'] = save_figure(
        fig,
        'stage18ad_four_city_overview'
    )

    plt.close(fig)

    report = {
        'stage': '0.18AD',
        'status':
            'FOUR_CITY_SEPARATE_ESTIMAND_PUBLICATION_FIGURES_CREATED',
        '18ab_sha256': sha(AB),
        '18ac_sha256': sha(AC),
        'source_csv_sha256': {
            k: sha(v)
            for k, v in paths.items()
        },
        'figures': images,
        'city_specific_figures': 4,
        'combined_overview_figures': 1,
        'sf_baseline_road_scenarios': 17,
        'seattle_focal_rows': len(rows[1]),
        'london_scenarios': len(rows[2]),
        'berlin_contrasts': len(rows[3]),
        'limitations': {
            'statistics_are_descriptive_not_confidence_intervals':
                True,
            'city_outcomes_pooled': False,
            'operational_chargers_observed': False,
            'observed_emergency_vehicle_mission_success': False,
            'berlin_not_incident_level': True,
            'simulations_rerun_at_this_stage': False,
            'figure_content_visual_peer_review_complete': False,
            'prior_results_modified': False,
            'prism_manuscript_modified': False,
        }
    }

    payload = (
        json.dumps(
            report,
            ensure_ascii=False,
            indent=2,
            sort_keys=True
        ) + '\n'
    ).encode('utf-8')

    if AUD.exists():
        check(
            AUD.read_bytes() == payload,
            'Refusing non-identical audit overwrite'
        )
        audit_status = 'IDENTICAL_REUSED'

    else:
        tmp = AUD.with_name(AUD.name + '.tmp')
        tmp.write_bytes(payload)
        os.replace(tmp, AUD)
        audit_status = 'CREATED'

    print(
        '========== FINAL 0.18AD ==========',
        flush=True
    )

    print('STATUS:', report['status'])

    print(
        'FIGURE_SETS:',
        len(images),
        'FORMATS_EACH: PNG PDF SVG'
    )

    print(
        'AUDIT_STATUS:',
        audit_status,
        'AUDIT_SHA256:',
        sha(AUD)
    )

    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')

    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
