#!/usr/bin/env python3
"""FromNCharge 0.15B: paired factorial contrasts of Stage 0.15A.

Reads verified simulation outputs, not raw measurements.
Does not generate historical observations or new failure scenarios.
"""

import csv
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import median

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

A = T / 'stage15a_full_london_joint_audit.json'
PAIRED = T / 'stage15b_paired_failure_contrasts.csv'
CAPACITY = T / 'stage15b_paired_port_comparison.csv'
SUMMARY = T / 'stage15b_contrast_summary.csv'
AUDIT = T / 'stage15b_factorial_audit.json'

ROAD_REPS = {
    'intact': (1,),
    'half_anchor_arcs': (1, 2, 3),
    'all_anchor_arcs': (1,)
}

LOSS_REPS = {
    0.0: (1,),
    0.5: (1, 2, 3),
    0.9: (1, 2, 3),
    1.0: (1,)
}

PROFILES = (
    ('scenario_M', 0.15),
    ('scenario_H', 0.25)
)

SOURCES = ('EPFL', 'KIT')

POLICIES = (
    'physical_nonnegative',
    'reserve_at_every_leg'
)

PORTS = (1, 2)

N_HOLDOUT = 3096
N_TRAIN = 13384


def digest(path):
    h = hashlib.sha256()

    with path.open('rb') as f:
        for block in iter(
            lambda: f.read(1 << 20),
            b''
        ):
            h.update(block)

    return h.hexdigest()


def read(path):
    with path.open(
        'r',
        encoding='utf-8-sig',
        newline=''
    ) as f:
        yield from csv.DictReader(f)


def write(path, data):
    if not data:
        raise ValueError('Empty output')

    tmp = Path(str(path) + '.part')

    try:
        with tmp.open(
            'w',
            encoding='utf-8',
            newline=''
        ) as f:
            w = csv.DictWriter(
                f,
                fieldnames=list(data[0])
            )

            w.writeheader()
            w.writerows(data)

        tmp.replace(path)

    finally:
        tmp.unlink(missing_ok=True)


def key(
    road, rr, loss, lr, ports,
    profile, soc, source, policy
):
    return (
        road,
        int(rr),
        round(float(loss), 2),
        int(lr),
        int(ports),
        profile,
        round(float(soc), 2),
        source,
        policy
    )


def calc_pp(value):
    return 100.0 * value / N_HOLDOUT


def bounds(numbers):
    return {
        'median': round(median(numbers), 6),
        'min': round(min(numbers), 6),
        'max': round(max(numbers), 6),
        'n': len(numbers)
    }


def main():
    if not A.is_file():
        raise FileNotFoundError(A)

    audit = json.loads(
        A.read_text(encoding='utf-8')
    )

    if (
        audit.get('status') !=
        'FULL_101_STATION_JOINT_COUNTERFACTUAL_STRESS_COMPLETED'
        or audit.get('station_count') != 101
        or audit.get('train_pairs') != N_TRAIN
        or audit.get('holdout_pairs') != N_HOLDOUT
        or audit.get('scenario_rows') != 640
    ):
        raise ValueError(
            'Stage 0.15A verification failed'
        )

    datafile = ROOT / audit['results_csv']

    if (
        not datafile.is_file()
        or digest(datafile) != audit['results_sha256']
    ):
        raise ValueError(
            'Stage 0.15A CSV SHA256 mismatch'
        )

    detourfile = ROOT / audit['detours_csv']

    if (
        not detourfile.is_file()
        or digest(detourfile) != audit['detours_sha256']
    ):
        raise ValueError(
            'Stage 0.15A detour SHA256 mismatch'
        )

    records = {}
    baseline_by_profile = {}

    for r in read(datafile):
        k = key(
            r['road_case'],
            r['road_replicate'],
            r['charger_site_loss'],
            r['site_replicate'],
            r['ports_per_site_assumed'],
            r['vehicle_profile'],
            r['starting_soc'],
            r['measured_source'],
            r['reserve_policy']
        )

        if k in records:
            raise ValueError(
                'Duplicate scenario ' + str(k)
            )

        if (
            k[0] not in ROAD_REPS
            or k[1] not in ROAD_REPS[k[0]]
            or k[2] not in LOSS_REPS
            or k[3] not in LOSS_REPS[k[2]]
            or k[4] not in PORTS
            or (k[5], k[6]) not in PROFILES
            or k[7] not in SOURCES
            or k[8] not in POLICIES
        ):
            raise ValueError(
                'Unexpected factorial cell ' + str(k)
            )

        if (
            int(r['holdout_mission_pairs']) != N_HOLDOUT
            or int(r['train_mission_pairs']) != N_TRAIN
            or int(
                r['holdout_outcomes_used_in_assignment']
            ) != 0
        ):
            raise ValueError(
                'Cohort or holdout leakage metadata changed'
            )

        n = int(r['holdout_feasible_pairs'])
        base = int(
            r['holdout_no_charge_feasible_pairs']
        )
        g = int(
            r['holdout_gain_on_fixed_train_assignment']
        )

        train_base = int(
            r['train_no_charge_feasible_pairs']
        )

        train_gain = int(
            r['train_gain_mission_pairs']
        )

        assigned = int(
            r['train_optimized_useful_charging_stations']
        )

        capacity = int(
            r['service_possible_stations']
        )

        surviving = int(
            r['surviving_site_proxies']
        )

        if (
            n != base + g
            or not (0 <= base <= n <= N_HOLDOUT)
            or not (
                0 <= train_base + train_gain <= N_TRAIN
            )
            or not (
                0 <= assigned <= capacity <= 101
            )
            or not (0 <= surviving <= 357)
            or abs(
                float(r['holdout_feasible_fraction'])
                - n / N_HOLDOUT
            ) > 0.00000051
        ):
            raise ValueError(
                'Internal count consistency failed: '
                + str(k)
            )

        if (
            k[2] == 1
            and (
                n != base
                or surviving != 0
                or assigned != 0
            )
        ):
            raise ValueError(
                '100% site loss sanity check failed'
            )

        pkey = (k[5], k[6])

        if (
            pkey in baseline_by_profile
            and baseline_by_profile[pkey] != base
        ):
            raise ValueError(
                'Baseline changed between scenarios'
            )

        baseline_by_profile[pkey] = base

        records[k] = {
            'n': n,
            'baseline': base,
            'train_gain': train_gain,
            'holdout_gain': g,
            'assignments': assigned,
            'capacity': capacity,
            'surviving': surviving,
            'site_seed': int(r['site_seed'])
        }

    expected = sum(
        len(a) * len(b)
        * len(PORTS)
        * len(PROFILES)
        * len(SOURCES)
        * len(POLICIES)
        for a in ROAD_REPS.values()
        for b in LOSS_REPS.values()
    )

    if len(records) != expected or expected != 640:
        raise ValueError(
            'Factorial grid incomplete'
        )

    if baseline_by_profile != {
        ('scenario_M', 0.15): 0,
        ('scenario_H', 0.25): 2467
    }:
        raise ValueError(
            'Full London holdout baseline differs'
        )

    print(
        '[LIVE] All 640 unique factorial cells validated',
        flush=True
    )

    contrast_rows = []
    grouped = defaultdict(list)

    for ports in PORTS:
        for profile, soc in PROFILES:
            for source in SOURCES:
                for policy in POLICIES:

                    f00 = records[key(
                        'intact', 1, 0, 1,
                        ports, profile, soc,
                        source, policy
                    )]

                    f10 = records[key(
                        'all_anchor_arcs', 1, 0, 1,
                        ports, profile, soc,
                        source, policy
                    )]

                    for loss, mask_reps in LOSS_REPS.items():
                        for lr in mask_reps:

                            f01 = records[key(
                                'intact', 1, loss, lr,
                                ports, profile, soc,
                                source, policy
                            )]

                            f11 = records[key(
                                'all_anchor_arcs', 1,
                                loss, lr, ports,
                                profile, soc,
                                source, policy
                            )]

                            if (
                                f01['site_seed']
                                != f11['site_seed']
                            ):
                                raise ValueError(
                                    'Site loss masks are not paired'
                                )

                            road_only = (
                                f10['n'] - f00['n']
                            )

                            site_only = (
                                f01['n'] - f00['n']
                            )

                            both = (
                                f11['n'] - f00['n']
                            )

                            marginal_road = (
                                f11['n'] - f01['n']
                            )

                            interaction = (
                                f11['n']
                                - f10['n']
                                - f01['n']
                                + f00['n']
                            )

                            out = {
                                'vehicle_profile': profile,
                                'soc': soc,
                                'measured_source': source,
                                'reserve_policy': policy,
                                'ports_per_site': ports,
                                'site_loss': loss,
                                'site_replicate': lr,
                                'site_seed':
                                    f01['site_seed'],
                                'holdout_denominator':
                                    N_HOLDOUT,
                                'intact_no_loss_pairs':
                                    f00['n'],
                                'roads_only_pairs':
                                    f10['n'],
                                'sites_only_pairs':
                                    f01['n'],
                                'joint_loss_pairs':
                                    f11['n'],
                                'road_only_effect_pp':
                                    round(
                                        calc_pp(road_only), 6
                                    ),
                                'site_only_effect_pp':
                                    round(
                                        calc_pp(site_only), 6
                                    ),
                                'joint_effect_pp':
                                    round(
                                        calc_pp(both), 6
                                    ),
                                'road_effect_given_site_loss_pp':
                                    round(
                                        calc_pp(marginal_road), 6
                                    ),
                                'factorial_interaction_pp':
                                    round(
                                        calc_pp(interaction), 6
                                    ),
                                'factorial_interaction_pairs':
                                    interaction
                            }

                            contrast_rows.append(out)

                            grouped[(
                                profile, soc, source,
                                policy, ports, loss
                            )].append(out)

    if (
        len(contrast_rows) != 128
        or len(grouped) != 64
    ):
        raise ValueError(
            'Factorial contrast dimensions wrong'
        )

    write(PAIRED, contrast_rows)

    summary_rows = []

    for gkey, group in sorted(grouped.items()):
        (
            profile, soc, source,
            policy, ports, loss
        ) = gkey

        fields = (
            'road_only_effect_pp',
            'site_only_effect_pp',
            'joint_effect_pp',
            'road_effect_given_site_loss_pp',
            'factorial_interaction_pp'
        )

        row = {
            'vehicle_profile': profile,
            'soc': soc,
            'measured_source': source,
            'reserve_policy': policy,
            'ports_per_site': ports,
            'site_loss': loss,
            'replicates': len(group)
        }

        for field in fields:
            values = [
                float(item[field])
                for item in group
            ]

            stats = bounds(values)

            row[field + '_median'] = stats['median']
            row[field + '_min'] = stats['min']
            row[field + '_max'] = stats['max']

        summary_rows.append(row)

    write(SUMMARY, summary_rows)

    port_rows = []
    port_directions = Counter()

    for road in ('intact', 'all_anchor_arcs'):
        for loss, mask_reps in LOSS_REPS.items():
            for lr in mask_reps:
                for profile, soc in PROFILES:
                    for source in SOURCES:
                        for policy in POLICIES:

                            one = records[key(
                                road, 1, loss, lr, 1,
                                profile, soc,
                                source, policy
                            )]

                            two = records[key(
                                road, 1, loss, lr, 2,
                                profile, soc,
                                source, policy
                            )]

                            if (
                                one['site_seed']
                                != two['site_seed']
                            ):
                                raise ValueError(
                                    'Port comparison not paired'
                                )

                            if (
                                two['train_gain']
                                < one['train_gain']
                            ):
                                raise ValueError(
                                    'Second port reduced optimized train gain'
                                )

                            delta = (
                                two['n'] - one['n']
                            )

                            if delta < 0:
                                port_directions[
                                    'negative_holdout_delta_cases'
                                ] += 1
                            elif delta > 0:
                                port_directions[
                                    'positive_holdout_delta_cases'
                                ] += 1
                            else:
                                port_directions[
                                    'zero_holdout_delta_cases'
                                ] += 1

                            port_rows.append({
                                'road_case': road,
                                'site_loss': loss,
                                'site_replicate': lr,
                                'site_seed':
                                    one['site_seed'],
                                'vehicle_profile':
                                    profile,
                                'soc': soc,
                                'measured_source':
                                    source,
                                'reserve_policy':
                                    policy,
                                'one_port_feasible_pairs':
                                    one['n'],
                                'two_port_feasible_pairs':
                                    two['n'],
                                'two_minus_one_port_pairs':
                                    delta,
                                'two_minus_one_port_pp':
                                    round(
                                        calc_pp(delta), 6
                                    ),
                                'one_port_useful_stations':
                                    one['assignments'],
                                'two_port_useful_stations':
                                    two['assignments']
                            })

    if len(port_rows) != 128:
        raise ValueError(
            'Port comparison dimensions wrong'
        )

    write(CAPACITY, port_rows)

    detours = list(read(detourfile))

    if len(detours) != 40:
        raise ValueError(
            'Road detour rows changed'
        )

    worst_detour = max(
        (
            float(r['max_paired_detour_km'])
            for r in detours
            if r['max_paired_detour_km']
            not in ('', 'None')
        ),
        default=None
    )

    worst_disconnect = max(
        int(r['stations_newly_disconnected'])
        for r in detours
    )

    audit_out = {
        'stage': '0.15B',
        'status':
            'PAIRED_FACTORIAL_EFFECT_AUDIT_COMPLETED',
        'generated_utc':
            datetime.now(timezone.utc).isoformat(),
        'verified_source_stage15a_sha256':
            digest(A),
        'verified_source_stage15a_results_sha256':
            digest(datafile),
        'input_scenario_rows':
            len(records),
        'full_london_fire_stations': 101,
        'full_holdout_pairs': N_HOLDOUT,
        'paired_factorial_rows':
            len(contrast_rows),
        'contrast_summary_rows':
            len(summary_rows),
        'paired_port_comparison_rows':
            len(port_rows),
        'baseline_holdout_feasible_pairs': {
            str(k): v
            for k, v in baseline_by_profile.items()
        },
        'road_detour_max_km':
            worst_detour,
        'road_new_disconnect_max':
            worst_disconnect,
        'two_port_comparison_directions':
            dict(port_directions),
        'paired_csv':
            str(PAIRED.relative_to(ROOT)),
        'paired_sha256':
            digest(PAIRED),
        'summary_csv':
            str(SUMMARY.relative_to(ROOT)),
        'summary_sha256':
            digest(SUMMARY),
        'ports_csv':
            str(CAPACITY.relative_to(ROOT)),
        'ports_sha256':
            digest(CAPACITY),
        'interpretation':
            'Descriptive differences in percentage points, '
            'not causal estimates. Paired site-loss masks '
            'are compared across intact and targeted-road-loss '
            'configurations. Factorial interaction = '
            'F(road+site)-F(road)-F(site)+F(neither).',
        'limitations': [
            'Only three masks at 50% and 90% site loss.',
            'No statistical confidence intervals.',
            'Vehicle, ports and travel speed are assumptions.',
            '2025 missions combined with 2026 charger locations.',
            'Road loss affects station-to-charger access, not incident travel.',
            'Station-incident pairs are not independent observations.',
            'No observed EV fleet mission outcome or real outages.',
            'Holdout benefit can decline even when train benefit improves.',
            'Factorial interaction is not physical causal synergy.'
        ],
        'source_data_modified': False,
        'road_graph_modified': False,
        'previous_results_modified': False
    }

    tmp = Path(str(AUDIT) + '.part')

    tmp.write_text(
        json.dumps(
            audit_out,
            indent=2,
            ensure_ascii=False
        ) + '\n',
        encoding='utf-8'
    )

    tmp.replace(AUDIT)

    print(
        '[LIVE] Paired factorial rows:',
        len(contrast_rows),
        flush=True
    )
    print(
        '[LIVE] Summary rows:',
        len(summary_rows),
        flush=True
    )
    print(
        '[LIVE] Paired port rows:',
        len(port_rows),
        flush=True
    )


if __name__ == '__main__':
    main()
