#!/usr/bin/env python3
"""FromNCharge 0.15F: paired decomposition audit, not inferential CI."""

import csv
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import median

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

P15A = T / 'stage15a_full_london_joint_audit.json'
P15D = T / 'stage15d_dispatch_routes_audit.json'
P15E = T / 'stage15e_dispatch_charging_coupled_audit.json'

OUT = T / 'stage15f_paired_route_energy_decomposition.csv'
SUMMARY = T / 'stage15f_paired_decomposition_summary.csv'
AUDIT = T / 'stage15f_decomposition_audit.json'

N = 3096


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for part in iter(lambda: f.read(1048576), b''):
            h.update(part)
    return h.hexdigest()


def rows(path):
    with path.open(
        'r', encoding='utf-8-sig', newline=''
    ) as f:
        yield from csv.DictReader(f)


def checked(meta, file_field, hash_field):
    p = ROOT / meta[file_field]

    if not p.is_file() or sha(p) != meta[hash_field]:
        raise RuntimeError(
            'File provenance mismatch: ' + str(p)
        )

    return p


def save(path, data):
    if not data:
        raise RuntimeError('Cannot save empty data')

    tmp = path.with_name(path.name + '.part')

    try:
        with tmp.open(
            'w', newline='', encoding='utf-8'
        ) as f:
            w = csv.DictWriter(
                f, fieldnames=list(data[0])
            )
            w.writeheader()
            w.writerows(data)

        tmp.replace(path)

    finally:
        tmp.unlink(missing_ok=True)


def case_key(row, is_15e):
    if is_15e:
        return (
            row['road_case'],
            int(row['road_replicate']),
            round(float(row['site_loss_fraction']), 2),
            int(row['site_replicate']),
            int(row['assumed_ports_per_site']),
            row['vehicle_profile'],
            round(float(row['initial_soc']), 2),
            row['measured_source'],
            row['reserve_policy']
        )

    return (
        row['road_case'],
        int(row['road_replicate']),
        round(float(row['charger_site_loss']), 2),
        int(row['site_replicate']),
        int(row['ports_per_site_assumed']),
        row['vehicle_profile'],
        round(float(row['starting_soc']), 2),
        row['measured_source'],
        row['reserve_policy']
    )


def pp(count):
    return 100.0 * count / N


def main():
    a = json.loads(
        P15A.read_text(encoding='utf-8')
    )
    d = json.loads(
        P15D.read_text(encoding='utf-8')
    )
    e = json.loads(
        P15E.read_text(encoding='utf-8')
    )

    if (
        a['status'] !=
        'FULL_101_STATION_JOINT_COUNTERFACTUAL_STRESS_COMPLETED'
        or d['status'] !=
        'DISPATCH_ROUTE_RECOMPUTATION_VALIDATED'
        or e['status'] !=
        'FULL_DISPATCH_CHARGING_COUPLING_VERIFIED'
    ):
        raise RuntimeError(
            'Upstream stage status not completed'
        )

    if (
        sha(P15A) != e['source_stage15a_audit_sha256']
        or sha(P15D) != e['source_stage15d_audit_sha256']
    ):
        raise RuntimeError(
            'Upstream audit chain SHA mismatch'
        )

    if (
        a['station_count'] != 101
        or a['holdout_pairs'] != N
        or d['holdout_pairs'] != N
        or e['holdout_station_incident_pairs'] != N
    ):
        raise RuntimeError(
            'Historical holdout cohort mismatch'
        )

    a_path = checked(
        a, 'results_csv', 'results_sha256'
    )

    d_path = checked(
        d, 'summary_csv', 'summary_sha256'
    )

    e_path = checked(
        e, 'results_csv', 'results_sha256'
    )

    previous = {}

    for r in rows(a_path):
        k = case_key(r, False)

        if k in previous:
            raise RuntimeError(
                'Duplicated Stage 15A scenario'
            )

        previous[k] = r

    incident_baselines = {}

    for r in rows(d_path):
        if r['cohort'] != 'holdout_oct_dec':
            continue

        k = (
            r['road_case'],
            int(r['road_replicate']),
            r['vehicle_profile'],
            round(float(r['starting_soc']), 2)
        )

        if k in incident_baselines:
            raise RuntimeError(
                'Duplicated Stage 15D reference'
            )

        incident_baselines[k] = int(
            r['disrupted_no_charge_feasible_pairs']
        )

    current = {}

    for r in rows(e_path):
        k = case_key(r, True)

        if k in current or k not in previous:
            raise RuntimeError(
                'Duplicate or missing scenario key'
            )

        old = previous[k]

        old_count = int(
            r['old_charging_feasible_stage15a']
        )

        baseline = int(
            r['new_nocharge_feasible']
        )

        frozen = int(
            r['new_charging_feasible_frozen_assignment']
        )

        refitted = int(
            r['new_charging_feasible_refitted_train']
        )

        old_nocharge = int(
            r['old_nocharge_feasible']
        )

        if old_count != int(old['holdout_feasible_pairs']):
            raise RuntimeError(
                'Stage 15A reproduction failed'
            )

        if old_nocharge != int(
            old['holdout_no_charge_feasible_pairs']
        ):
            raise RuntimeError(
                'Original baseline mismatch'
            )

        dk = (k[0], k[1], k[5], k[6])

        if baseline != incident_baselines[dk]:
            raise RuntimeError(
                'Stage 15D reference mismatch'
            )

        if not (
            0 <= baseline <= frozen <= old_count <= N
            and 0 <= refitted <= N
        ):
            raise RuntimeError(
                'Feasibility consistency failed'
            )

        if (
            int(r['holdout_used_in_assignment']) != 0
            or int(
                old['holdout_outcomes_used_in_assignment']
            ) != 0
        ):
            raise RuntimeError(
                'Potential holdout leakage'
            )

        if int(r['site_seed']) != int(old['site_seed']):
            raise RuntimeError(
                'Site masks not paired'
            )

        if (
            k[0] == 'intact'
            and (
                old_count != frozen
                or frozen != refitted
            )
        ):
            raise RuntimeError(
                'Intact road control failed'
            )

        if (
            k[2] == 1.0
            and (
                frozen != baseline
                or refitted != baseline
            )
        ):
            raise RuntimeError(
                'Charging despite total site loss'
            )

        current[k] = {
            'old': old_count,
            'new_base': baseline,
            'frozen': frozen,
            'refit': refitted,
            'site_seed': int(r['site_seed']),
            'train_refit_gain':
                int(r['refitted_new_train_gain']),
            'train_frozen_gain':
                int(r['frozen_assignment_new_train_gain'])
        }

    if not (
        len(previous) == 640
        and len(current) == 640
        and len(incident_baselines) == 20
    ):
        raise RuntimeError(
            'Upstream scenario dimensions wrong'
        )

    detailed = []
    grouping = defaultdict(list)

    refit_sign = Counter()
    train_refit_sign = Counter()

    for k, item in sorted(current.items()):
        (
            road, rrep, loss, lrep, ports,
            profile, soc, source, policy
        ) = k

        zero_key = (
            'intact', 1, loss, lrep,
            ports, profile, soc, source, policy
        )

        control = current.get(zero_key)

        if (
            control is None
            or control['site_seed'] != item['site_seed']
        ):
            raise RuntimeError(
                'Missing paired intact control'
            )

        f0 = control['old']
        f1 = item['old']
        f2 = item['frozen']
        f3 = item['refit']

        road_access = f1 - f0
        incident_route = f2 - f1
        train_refit = f3 - f2
        overall = f3 - f0

        if (
            road_access
            + incident_route
            + train_refit
            != overall
        ):
            raise RuntimeError(
                'Nonadditive effect decomposition'
            )

        train_effect = (
            item['train_refit_gain']
            - item['train_frozen_gain']
        )

        train_refit_sign[
            'positive' if train_effect > 0
            else 'negative' if train_effect < 0
            else 'zero'
        ] += 1

        if train_refit > 0:
            refit_sign[
                'refit_better_on_holdout'
            ] += 1

        elif train_refit < 0:
            refit_sign[
                'refit_worse_on_holdout'
            ] += 1

        else:
            refit_sign[
                'refit_equal_on_holdout'
            ] += 1

        data = {
            'road_case': road,
            'road_replicate': rrep,
            'charger_site_loss_fraction': loss,
            'site_replicate': lrep,
            'site_seed': item['site_seed'],
            'ports_per_site': ports,
            'vehicle_profile': profile,
            'initial_soc_assumed': soc,
            'measured_source': source,
            'reserve_policy': policy,
            'holdout_pairs': N,
            'same_site_mask_intact_road_pairs': f0,
            'road_charger_access_only_pairs': f1,
            'disrupted_dispatch_frozen_pairs': f2,
            'disrupted_dispatch_refitted_pairs': f3,
            'road_charger_access_effect_pairs':
                road_access,
            'dispatch_route_additional_effect_pairs':
                incident_route,
            'train_refitting_holdout_effect_pairs':
                train_refit,
            'total_effect_pairs': overall,
            'road_charger_access_effect_pp':
                round(pp(road_access), 6),
            'dispatch_route_additional_effect_pp':
                round(pp(incident_route), 6),
            'train_refitting_holdout_effect_pp':
                round(pp(train_refit), 6),
            'total_effect_pp':
                round(pp(overall), 6),
            'observed_road_outage': 0,
            'observed_emergency_EV_operation': 0
        }

        detailed.append(data)

        grouping[(
            road, loss, ports,
            profile, soc, source, policy
        )].append(data)

    if (
        len(detailed) != 640
        or len(grouping) != 192
    ):
        raise RuntimeError(
            'Decomposition dimensions incorrect'
        )

    save(OUT, detailed)

    metrics = (
        'road_charger_access_effect_pairs',
        'dispatch_route_additional_effect_pairs',
        'train_refitting_holdout_effect_pairs',
        'total_effect_pairs'
    )

    summaries = []

    for k, group in sorted(grouping.items()):
        (
            road, loss, ports,
            profile, soc, source, policy
        ) = k

        row = {
            'road_case': road,
            'charger_site_loss_fraction': loss,
            'ports_per_site': ports,
            'vehicle_profile': profile,
            'initial_soc_assumed': soc,
            'measured_source': source,
            'reserve_policy': policy,
            'replicates': len(group),
            'intact_median_fraction':
                round(median(
                    x['same_site_mask_intact_road_pairs']
                    for x in group
                ) / N, 6),
            'old_charger_access_median_fraction':
                round(median(
                    x['road_charger_access_only_pairs']
                    for x in group
                ) / N, 6),
            'new_dispatch_frozen_median_fraction':
                round(median(
                    x['disrupted_dispatch_frozen_pairs']
                    for x in group
                ) / N, 6),
            'new_dispatch_refitted_median_fraction':
                round(median(
                    x['disrupted_dispatch_refitted_pairs']
                    for x in group
                ) / N, 6)
        }

        for metric in metrics:
            vals = [x[metric] for x in group]
            label = metric.removesuffix('_pairs') + '_pp'

            row[label + '_paired_median'] = round(
                pp(median(vals)), 6
            )

            row[label + '_paired_min'] = round(
                pp(min(vals)), 6
            )

            row[label + '_paired_max'] = round(
                pp(max(vals)), 6
            )

        summaries.append(row)

    save(SUMMARY, summaries)

    report = {
        'stage': '0.15F',
        'status':
            'PAIRED_DISPATCH_AND_CHARGING_DECOMPOSITION_VALIDATED',
        'generated_utc':
            datetime.now(timezone.utc).isoformat(),
        'london_stations': 101,
        'real_station_incident_pairs': 16480,
        'holdout_pairs': N,
        'upstream_scenarios_checked': 640,
        'paired_decomposition_rows': len(detailed),
        'summary_rows': len(summaries),
        'refitting_holdout_directions':
            dict(refit_sign),
        'refitting_training_gain_directions':
            dict(train_refit_sign),
        'stage15a_audit_sha256': sha(P15A),
        'stage15d_audit_sha256': sha(P15D),
        'stage15e_audit_sha256': sha(P15E),
        'decomposition_csv':
            str(OUT.relative_to(ROOT)),
        'decomposition_sha256': sha(OUT),
        'summary_csv':
            str(SUMMARY.relative_to(ROOT)),
        'summary_sha256': sha(SUMMARY),
        'limitations': [
            'Paired count contrasts, not causal estimates.',
            'Three masks at 50% and 90% are not confidence intervals.',
            'This stage does not estimate clustered uncertainty.',
            'The existing assignment minimizes a finite weighted objective.',
            'Strict lexicographic optimality has not been established.',
            '2026 charger locations are not operationally verified.',
            'No real observed road or charger failures.',
            'No real electric fire-vehicle mission outcomes.'
        ],
        'prior_results_modified': False,
        'manuscript_modified': False,
        'raw_data_modified': False
    }

    tmp = AUDIT.with_name(
        AUDIT.name + '.part'
    )

    tmp.write_text(
        json.dumps(
            report, ensure_ascii=False, indent=2
        ) + '\n',
        encoding='utf-8'
    )

    tmp.replace(AUDIT)

    print(
        '[LIVE] Validated 640 scenarios '
        'and 20 holdout no-charge references',
        flush=True
    )

    print(
        '[LIVE] Created 640 paired decompositions '
        'and 192 summaries',
        flush=True
    )


if __name__ == '__main__':
    main()
