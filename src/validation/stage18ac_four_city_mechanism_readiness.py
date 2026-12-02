#!/usr/bin/env python3
"""0.18AC: independent London/Berlin strata and SF/Seattle schema gate."""
import csv
import hashlib
import io
import json
import math
import os
import statistics
from collections import defaultdict
from pathlib import Path

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
AB = T / 'stage18ab_four_city_comparability_audit.json'
L_OUT = T / 'stage18ac_london_refit_mechanism_strata.csv'
B_OUT = T / 'stage18ac_berlin_interaction_by_severity.csv'
AUD = T / 'stage18ac_four_city_mechanism_readiness_audit.json'


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1048576), b''):
            h.update(chunk)
    return h.hexdigest()


def require(cond, why):
    if not cond:
        raise RuntimeError(why)


def read_checked(meta):
    p = (R / meta['path']).resolve()
    require(
        p.is_relative_to(R.resolve()) and p.is_file(),
        'Missing/unsafe CSV: ' + str(p)
    )
    require(
        sha(p) == meta['sha256'],
        'SHA256 mismatch: ' + str(p)
    )

    with p.open(newline='', encoding='utf-8-sig') as stream:
        reader = csv.DictReader(stream)
        header = reader.fieldnames or []
        require(
            header and len(header) == len(set(header)),
            'Invalid CSV columns: ' + str(p)
        )
        rows = list(reader)

    require(
        len(rows) == int(meta['rows']),
        'Row count differs: ' + str(p)
    )
    require(
        all(
            None not in row and None not in row.values()
            for row in rows
        ),
        'Invalid CSV rows: ' + str(p)
    )
    return rows, header


def serialize_csv(rows):
    require(rows, 'Empty results')
    s = io.StringIO(newline='')
    writer = csv.DictWriter(
        s,
        fieldnames=list(rows[0]),
        lineterminator='\n'
    )
    writer.writeheader()
    writer.writerows(rows)
    return s.getvalue().encode('utf-8')


def write_once(p, data):
    if p.exists():
        require(
            p.read_bytes() == data,
            'Do not overwrite non-identical output: ' + str(p)
        )
        return 'IDENTICAL_REUSED'

    tmp = p.with_name(p.name + '.tmp')
    tmp.write_bytes(data)
    os.replace(tmp, p)
    return 'CREATED'


def sign_stats(values):
    require(
        values and all(math.isfinite(float(v)) for v in values),
        'Bad effect values'
    )
    return {
        'n': len(values),
        'positive': sum(v > 1.0e-6 for v in values),
        'zero': sum(abs(v) <= 1.0e-6 for v in values),
        'negative': sum(v < -1.0e-6 for v in values),
        'mean': f'{statistics.mean(values):.6f}',
        'median': f'{statistics.median(values):.6f}',
        'min': f'{min(values):.6f}',
        'max': f'{max(values):.6f}',
    }


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18AC ==========',
        flush=True
    )

    ab = json.loads(AB.read_text(encoding='utf-8'))

    require(
        ab.get('status') ==
        'FOUR_CITY_SOURCE_VERIFIED_NONPOOLABLE_OUTCOME_MATRIX_AUDITED',
        'Stage18AB not validated'
    )

    files = ab['verified_csvs']
    needed = (
        'sf_joint_cases',
        'sf_events',
        'seattle_energy_splits',
        'seattle_focal',
        'london_scenarios',
        'berlin_interactions',
    )

    records = {}
    schemas = {}

    for name in needed:
        records[name], schemas[name] = read_checked(files[name])
        print(
            'SOURCE_VERIFIED:',
            name,
            'ROWS:',
            len(records[name]),
            flush=True
        )

    # London: independent paired arithmetic, followed by
    # descriptive mechanism-specific stratification.
    lrows = records['london_scenarios']

    require(
        len(lrows) == 1056,
        'London cohort mismatch'
    )

    require(
        {
            'vehicle_profile',
            'ports_per_site',
            'road_variant',
            'site_loss_fraction',
            'mask_id',
            'holdout_pairs',
            'frozen_charging_feasible',
            'refitted_charging_feasible',
            'refit_vs_frozen_pp',
        } <= set(schemas['london_scenarios']),
        'London stratification schema changed'
    )

    strata = defaultdict(list)

    for r in lrows:
        require(
            int(r['holdout_pairs']) == 3096,
            'London holdout changed'
        )

        frozen = int(r['frozen_charging_feasible'])
        refit = int(r['refitted_charging_feasible'])
        effect = 100 * (refit - frozen) / 3096

        require(
            abs(effect - float(r['refit_vs_frozen_pp'])) <= 1.1e-6,
            'London effect arithmetic mismatch'
        )

        road = r['road_variant']
        veh = r['vehicle_profile']
        ports = r['ports_per_site']
        fraction = f'{float(r["site_loss_fraction"]):.6g}'

        for category, value in (
            ('PROFILE_X_PORT', f'{veh}|ports={ports}'),
            ('ROAD_VARIANT', road),
            ('SITE_LOSS_FRACTION', fraction),
            ('PROFILE_X_ROAD', f'{veh}|{road}'),
        ):
            strata[(category, value)].append(
                (effect, r['mask_id'])
            )

    out = []

    for (category, value), vals in sorted(strata.items()):
        z = sign_stats([a for a, _ in vals])

        out.append({
            'stratum_type': category,
            'stratum_value': value,
            'scenario_rows': z['n'],
            'distinct_road_masks':
                len({m for _, m in vals}),
            'positive_scenarios': z['positive'],
            'zero_scenarios': z['zero'],
            'negative_scenarios': z['negative'],
            'mean_pp': z['mean'],
            'median_pp': z['median'],
            'min_pp': z['min'],
            'max_pp': z['max'],
            'statistical_independence_claimed': 'NO',
        })

    all_london = [
        100 * (
            int(r['refitted_charging_feasible']) -
            int(r['frozen_charging_feasible'])
        ) / 3096
        for r in lrows
    ]

    ls = sign_stats(all_london)

    require(
        (
            ls['positive'],
            ls['zero'],
            ls['negative']
        ) == (732, 302, 22),
        'London sign counts changed'
    )

    require(
        abs(float(ls['mean']) - 0.329451) < 0.000003,
        'London mean changed'
    )

    print(
        'LONDON_OVERALL_POS_ZERO_NEG:',
        ls['positive'],
        ls['zero'],
        ls['negative'],
        flush=True
    )

    print(
        'LONDON_STRATIFICATION_ROWS:',
        len(out),
        flush=True
    )

    # Berlin: interaction contrast by road-loss severity.
    b_rows = records['berlin_interactions']

    require(
        len(b_rows) == 18,
        'Berlin interaction cohort mismatch'
    )

    grouped = defaultdict(list)

    for r in b_rows:
        require(
            {
                'road_loss_bp',
                'road_rep',
                'site_rep',
                'road_only_loss',
                'site_only_loss',
                'joint_loss',
                'excess_vs_additive_nodes',
            } <= set(r),
            'Berlin interaction schema changed'
        )

        value = int(r['excess_vs_additive_nodes'])

        require(
            value == (
                int(r['joint_loss']) -
                int(r['road_only_loss']) -
                int(r['site_only_loss'])
            ),
            'Interaction arithmetic mismatch'
        )

        severity = int(r['road_loss_bp'])

        require(
            severity in (10, 50),
            'Unexpected Berlin road severity'
        )

        grouped[severity].append(value)
        grouped['ALL'].append(value)

    bout = []

    for severity in (10, 50, 'ALL'):
        z = sign_stats(grouped[severity])

        bout.append({
            'road_loss_basis_points': severity,
            'paired_road_site_masks': z['n'],
            'positive_contrasts': z['positive'],
            'zero_contrasts': z['zero'],
            'negative_contrasts': z['negative'],
            'mean_extra_nodes': z['mean'],
            'median_extra_nodes': z['median'],
            'minimum_extra_nodes': z['min'],
            'maximum_extra_nodes': z['max'],
            'independent_samples': 'NO',
            'operational_dc_service_claimed': 'NO',
        })

    b = sign_stats(grouped['ALL'])

    require(
        (
            b['positive'],
            b['zero'],
            b['negative'],
            int(max(grouped['ALL']))
        ) == (14, 4, 0, 6416),
        'Berlin contrast summary changed'
    )

    print(
        'BERLIN_18_CONTRASTS_POS_ZERO_NEG:',
        b['positive'],
        b['zero'],
        b['negative'],
        flush=True
    )

    for row in bout:
        print(
            'BERLIN_SEVERITY:',
            row['road_loss_basis_points'],
            'N:',
            row['paired_road_site_masks'],
            'POS_ZERO_NEG:',
            row['positive_contrasts'],
            row['zero_contrasts'],
            row['negative_contrasts'],
            'MEAN_EXTRA_NODES:',
            row['mean_extra_nodes'],
            flush=True
        )

    # Actual SF/Seattle columns for the next figure-building stage.
    for name in (
        'sf_joint_cases',
        'sf_events',
        'seattle_energy_splits',
        'seattle_focal',
    ):
        print(
            'NEXT_FIGURE_SCHEMA:',
            name,
            json.dumps(
                schemas[name],
                ensure_ascii=False
            ),
            flush=True
        )

    l_status = write_once(
        L_OUT,
        serialize_csv(out)
    )
    b_status = write_once(
        B_OUT,
        serialize_csv(bout)
    )

    report = {
        'stage': '0.18AC',
        'status':
            'FOUR_CITY_MECHANISM_SCHEMA_AND_LONDON_BERLIN_STRATA_AUDITED',
        'source_18ab_audit_sha256': sha(AB),
        'verified_source_csvs': {
            name: {
                'path': files[name]['path'],
                'sha256': files[name]['sha256'],
                'rows': len(records[name]),
                'columns': schemas[name],
            }
            for name in needed
        },
        'london_strata_csv': str(L_OUT.relative_to(R)),
        'london_strata_sha256': sha(L_OUT),
        'berlin_severity_csv': str(B_OUT.relative_to(R)),
        'berlin_severity_sha256': sha(B_OUT),
        'london_sign_counts': {
            k: ls[k]
            for k in ('positive', 'zero', 'negative')
        },
        'berlin_sign_counts': {
            k: b[k]
            for k in ('positive', 'zero', 'negative')
        },
        'limits': {
            'no_city_outcomes_pooled': True,
            'london_repeated_masks_not_independent_samples': True,
            'berlin_repeated_road_site_masks_not_independent_samples': True,
            'sf_seattle_numerical_sensitivity_not_claimed_this_stage': True,
            'only_existing_source_tables_read': True,
            'prior_outputs_modified': False,
            'prism_manuscript_modified': False,
        }
    }

    a_status = write_once(
        AUD,
        (
            json.dumps(
                report,
                ensure_ascii=False,
                indent=2,
                sort_keys=True
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '\n========== FINAL STAGE 0.18AC ==========',
        flush=True
    )
    print('STATUS:', report['status'])
    print(
        'LONDON_STRATA_CSV:',
        l_status,
        'SHA256:',
        sha(L_OUT)
    )
    print(
        'BERLIN_SEVERITY_CSV:',
        b_status,
        'SHA256:',
        sha(B_OUT)
    )
    print(
        'AUDIT:',
        a_status,
        'SHA256:',
        sha(AUD)
    )
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========', flush=True)


if __name__ == '__main__':
    main()
