#!/usr/bin/env python3
"""Stage 0.15I: incident-cluster and crossed-cluster sensitivity.

Binary pair outcomes are recovered by monotone mission-energy ranking.
All station totals and Stage15H contrasts must be reproduced.
These are conditional model sensitivity intervals, not outage CIs.
"""

import csv
import hashlib
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

A13 = T / 'stage13a_london_mission_energy_envelope.json'
D15 = T / 'stage15d_dispatch_routes_audit.json'
H15 = T / 'stage15h_station_cluster_audit.json'

OUT = T / 'stage15i_cross_cluster_sensitivity.csv'
AUDIT = T / 'stage15i_incident_dependence_audit.json'

N = 3096
B = 2000
SEED = 20261109
EPS = 1e-8


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for part in iter(lambda: f.read(1 << 20), b''):
            h.update(part)
    return h.hexdigest()


def verified(meta, path_key, hash_key):
    path = ROOT / meta[path_key]
    if not path.is_file() or sha(path) != meta[hash_key]:
        raise ValueError('SHA256 mismatch: ' + str(path))
    return path


def get_rows(path):
    with path.open(newline='', encoding='utf-8-sig') as f:
        yield from csv.DictReader(f)


def write_csv(path, data):
    if not data:
        raise ValueError('Empty output')

    tmp = Path(str(path) + '.part')

    try:
        with tmp.open(
            'w', encoding='utf-8', newline=''
        ) as f:
            w = csv.DictWriter(
                f, fieldnames=list(data[0])
            )
            w.writeheader()
            w.writerows(data)

        tmp.replace(path)

    finally:
        tmp.unlink(missing_ok=True)


def case_key(row):
    return (
        row['road_case'],
        int(row['road_replicate']),
        round(float(row['site_loss_fraction']), 2),
        int(row['site_replicate']),
        int(row['ports_per_site']),
        row['vehicle_profile'],
        round(float(row['starting_soc']), 2),
        row['measured_source'],
        row['reserve_policy']
    )


def main():
    a = json.loads(A13.read_text(encoding='utf-8'))
    d = json.loads(D15.read_text(encoding='utf-8'))
    h = json.loads(H15.read_text(encoding='utf-8'))

    if (
        a.get('status') !=
        'COUNTERFACTUAL_ENERGY_ENVELOPE_COMPUTED'
        or d.get('status') !=
        'DISPATCH_ROUTE_RECOMPUTATION_VALIDATED'
        or h.get('status') !=
        'STATION_CLUSTER_PAIRED_BOOTSTRAP_COMPLETED'
    ):
        raise ValueError('Upstream stage incomplete')

    if d['source_stage13a_sha256'] != sha(A13):
        raise ValueError('Mission provenance changed')

    if not (
        h['stations'] == 101
        and h['holdout_pairs'] == N
        and h['station_outcome_rows'] == 64640
        and h['paired_contrasts'] == 32
    ):
        raise ValueError('Stage15H dimensions changed')

    mission_file = verified(
        a, 'roundtrip_csv', 'roundtrip_csv_sha256'
    )

    diagnostics_file = verified(
        d, 'details_csv', 'details_sha256'
    )

    stations_file = verified(
        h, 'station_csv', 'station_sha256'
    )

    contrasts_file = verified(
        h, 'contrasts_csv', 'contrasts_sha256'
    )

    missions = {}

    for r in get_rows(mission_file):
        if r['split'] != 'holdout':
            continue

        key = (
            r['station_name'],
            r['incident_number']
        )

        if key in missions:
            raise ValueError('Duplicate historical pair')

        missions[key] = r

    if len(missions) != N:
        raise ValueError('Holdout mission count differs')

    pair_keys = sorted(missions)

    names = sorted({
        key[0] for key in pair_keys
    })

    incidents = sorted({
        key[1] for key in pair_keys
    })

    if len(names) != 101:
        raise ValueError('Expected 101 stations')

    station_pos = {
        name: i for i, name in enumerate(names)
    }

    incident_pos = {
        name: i for i, name in enumerate(incidents)
    }

    pair_idx = {
        key: i for i, key in enumerate(pair_keys)
    }

    station_idx = np.array([
        station_pos[key[0]]
        for key in pair_keys
    ], dtype=int)

    event_idx = np.array([
        incident_pos[key[1]]
        for key in pair_keys
    ], dtype=int)

    station_counts = np.bincount(
        station_idx, minlength=len(names)
    )

    incident_counts = np.bincount(
        event_idx, minlength=len(incidents)
    )

    if (
        station_counts.sum() != N
        or incident_counts.sum() != N
    ):
        raise ValueError('Cluster denominator invalid')

    print(
        '[LIVE] Holdout:',
        N, 'pairs,',
        len(incidents), 'unique incidents,',
        len(names), 'stations',
        flush=True
    )

    geom = defaultdict(dict)

    target_cases = {
        ('intact', 1),
        ('all_anchor_arcs', 1)
    }

    for r in get_rows(diagnostics_file):
        if r['cohort'] != 'holdout':
            continue

        case = (
            r['road_case'],
            int(r['road_replicate'])
        )

        if case not in target_cases:
            continue

        key = (
            r['station_name'],
            r['incident_number']
        )

        if key not in pair_idx or key in geom[case]:
            raise ValueError(
                'Stage15D incident join failed'
            )

        active = (
            r['path_reachable_after_loss'] == '1'
        )

        geom[case][key] = (
            active,
            float(
                r['new_mission_time_seconds_assumed']
            ) if active else np.inf,
            float(
                r['extra_roundtrip_m']
            ) if active else np.inf
        )

    if (
        set(geom) != target_cases
        or any(len(v) != N for v in geom.values())
    ):
        raise ValueError(
            'Incident-level geometry incomplete'
        )

    profiles = {
        v['label']: v for v in a['profiles']
    }

    for name in ('scenario_M', 'scenario_H'):
        if name not in profiles:
            raise ValueError('Vehicle profile missing')

    grouped_indices = {
        name: np.flatnonzero(
            station_idx == station_pos[name]
        )
        for name in names
    }

    old_distance = np.array([
        float(missions[k]['roundtrip_distance_m'])
        / 1000
        for k in pair_keys
    ])

    intercept = float(
        a['return_time_proxy_intercept_s']
    )

    slope = float(
        a['return_time_proxy_slope_s_per_km']
    )

    old_time = np.array([
        float(
            missions[k]['observed_outbound_travel_s']
        )
        + intercept
        + slope * float(
            missions[k]['return_distance_m']
        ) / 1000
        + 1800.0
        for k in pair_keys
    ])

    ordered = {}
    energies = {}
    baseline_by_geom = {}

    for case in target_cases:
        active = np.array([
            geom[case][k][0]
            for k in pair_keys
        ])

        new_time = np.array([
            geom[case][k][1]
            for k in pair_keys
        ])

        extra_km = np.array([
            geom[case][k][2] / 1000
            for k in pair_keys
        ])

        new_distance = old_distance + extra_km

        for pname, soc in (
            ('scenario_M', .15),
            ('scenario_H', .25)
        ):
            p = profiles[pname]

            required = (
                new_distance
                * float(p['traction_kwh_per_km'])
                + float(p['scene_aux_kw']) * .5
                + float(
                    p['arrival_reserve_fraction']
                ) * float(p['battery_kwh'])
            )

            initial = (
                float(p['battery_kwh']) * soc
            )

            valid = (
                active
                & (new_time <= 7200 + EPS)
                & np.isfinite(required)
            )

            for name, ids in grouped_indices.items():
                chosen = ids[valid[ids]]

                chosen = sorted(
                    chosen,
                    key=lambda i: (
                        required[i],
                        pair_keys[i][1]
                    )
                )

                chosen = np.asarray(
                    chosen, dtype=int
                )

                ordered[
                    (case, pname, name)
                ] = chosen

                baseline_by_geom[
                    (case, pname, name)
                ] = int(np.sum(
                    required[chosen]
                    <= initial + EPS
                ))

            energies[(case, pname)] = required

    old_ordered = {}
    old_base = {}

    for pname, soc in (
        ('scenario_M', .15),
        ('scenario_H', .25)
    ):
        p = profiles[pname]

        required = (
            old_distance
            * float(p['traction_kwh_per_km'])
            + float(p['scene_aux_kw']) * .5
            + float(
                p['arrival_reserve_fraction']
            ) * float(p['battery_kwh'])
        )

        initial = (
            float(p['battery_kwh']) * soc
        )

        for name, ids in grouped_indices.items():
            eligible = ids[
                old_time[ids] <= 7200 + EPS
            ]

            chosen = sorted(
                eligible,
                key=lambda i: (
                    required[i],
                    pair_keys[i][1]
                )
            )

            chosen = np.asarray(
                chosen, dtype=int
            )

            old_ordered[
                (pname, name)
            ] = chosen

            old_base[
                (pname, name)
            ] = int(np.sum(
                required[chosen]
                <= initial + EPS
            ))

        energies[
            ('old', pname)
        ] = required

    desired = {}

    for r in get_rows(stations_file):
        key = case_key(r)

        (
            road, rr, loss, lossrep,
            ports, pname, soc, source, policy
        ) = key

        if not (
            (road, rr) in target_cases
            and loss in (0.0, 0.9)
            and (
                lossrep == 1
                if loss == 0
                else lossrep in (1, 2, 3)
            )
            and ports in (1, 2)
            and (pname, soc) in (
                ('scenario_M', .15),
                ('scenario_H', .25)
            )
            and source == 'EPFL'
            and policy == 'physical_nonnegative'
        ):
            continue

        name = r['station_name']

        if name not in station_pos:
            raise ValueError('Unexpected station')

        desired.setdefault(key, {})

        if name in desired[key]:
            raise ValueError(
                'Duplicate station-scenario row'
            )

        if (
            int(r['holdout_pairs_at_station'])
            != station_counts[station_pos[name]]
        ):
            raise ValueError(
                'Station denominators changed'
            )

        desired[key][name] = r

    if (
        len(desired) != 32
        or any(
            len(v) != 101
            for v in desired.values()
        )
    ):
        raise ValueError(
            'Expected 32 scenarios x 101 stations'
        )

    recovered = {}
    verified_rows = 0
    boundary_checks = 0

    for case, per_station in sorted(
        desired.items()
    ):
        (
            road, rr, loss, lossrep,
            ports, pname, soc, source, policy
        ) = case

        geom_case = (road, rr)

        old_binary = np.zeros(
            N, dtype=np.int8
        )

        frozen_binary = np.zeros(
            N, dtype=np.int8
        )

        refit_binary = np.zeros(
            N, dtype=np.int8
        )

        for name in names:
            r = per_station[name]

            candidate_sets = (
                (
                    'strict_old_geometry_feasible',
                    old_ordered[(pname, name)],
                    energies[('old', pname)],
                    old_binary
                ),
                (
                    'strict_disrupted_frozen_feasible',
                    ordered[(geom_case, pname, name)],
                    energies[(geom_case, pname)],
                    frozen_binary
                ),
                (
                    'strict_disrupted_refitted_feasible',
                    ordered[(geom_case, pname, name)],
                    energies[(geom_case, pname)],
                    refit_binary
                )
            )

            for column, ranking, energy, dest in candidate_sets:
                count = int(r[column])

                if column == 'strict_old_geometry_feasible':
                    baseline = old_base[
                        (pname, name)
                    ]
                else:
                    baseline = baseline_by_geom[
                        (geom_case, pname, name)
                    ]

                if not (
                    baseline <= count <= len(ranking)
                ):
                    raise ValueError(
                        'Station count violates threshold: '
                        + str(
                            (case, name, column,
                             baseline, count, len(ranking))
                        )
                    )

                if 0 < count < len(ranking):
                    left = ranking[count - 1]
                    right = ranking[count]

                    if abs(
                        float(energy[left])
                        - float(energy[right])
                    ) <= 1e-10:
                        raise ValueError(
                            'Ambiguous equal-energy '
                            'mission boundary: '
                            + str((case, name, column))
                        )

                boundary_checks += 1

                dest[
                    ranking[:count]
                ] = 1

                if int(
                    dest[
                        grouped_indices[name]
                    ].sum()
                ) != count:
                    raise ValueError(
                        'Binary outcome reconstruction failed'
                    )

            verified_rows += 1

        if road == 'intact' and (
            not np.array_equal(
                old_binary, frozen_binary
            )
            or not np.array_equal(
                frozen_binary, refit_binary
            )
        ):
            raise ValueError(
                'Intact-road binary outcomes changed'
            )

        recovered[case] = {
            'old': old_binary,
            'frozen': frozen_binary,
            'refit': refit_binary
        }

    if (
        verified_rows != 3232
        or boundary_checks != 9696
    ):
        raise ValueError(
            'Unexpected reconstruction audit dimensions'
        )

    print(
        '[LIVE] Reconstructed 32 scenario cells;',
        verified_rows, 'station rows checked',
        flush=True
    )

    previous = {}

    for r in get_rows(contrasts_file):
        key = (
            r['contrast'],
            r['road_case'],
            round(float(r['site_loss_fraction']), 2),
            int(r['ports_per_site']),
            r['vehicle_profile'],
            round(float(r['initial_soc']), 2)
        )

        if key in previous:
            raise ValueError(
                'Duplicate Stage15H contrast'
            )

        previous[key] = r

    if len(previous) != 32:
        raise ValueError(
            'Stage15H contrasts incomplete'
        )

    rng_station = np.random.default_rng(
        int(h['bootstrap_seed'])
    )

    station_draw = rng_station.integers(
        0, len(names),
        size=(B, len(names))
    )

    station_denom = station_counts[
        station_draw
    ].sum(axis=1)

    rng_incident = np.random.default_rng(SEED)

    incident_draw = rng_incident.integers(
        0, len(incidents),
        size=(B, len(incidents))
    )

    incident_denom = incident_counts[
        incident_draw
    ].sum(axis=1)

    station_weights = rng_incident.poisson(
        1.0,
        size=(B, len(names))
    )

    incident_weights = rng_incident.poisson(
        1.0,
        size=(B, len(incidents))
    )

    crossed_weights = (
        station_weights[:, station_idx]
        * incident_weights[:, event_idx]
    )

    crossed_denom = crossed_weights.sum(
        axis=1
    )

    if (
        np.any(station_denom == 0)
        or np.any(incident_denom == 0)
        or np.any(crossed_denom == 0)
    ):
        raise ValueError(
            'Bootstrap denominator became zero'
        )

    def select(
        road, loss, rep, ports,
        pname, soc, column
    ):
        return recovered[
            (
                road, 1, loss, rep, ports,
                pname, soc,
                'EPFL', 'physical_nonnegative'
            )
        ][column]

    def calculate(label, road, loss, ports, pname, soc):
        repetitions = (
            (1, 2, 3) if loss == .9 else (1,)
        )

        differences = []

        for rep in repetitions:
            if label == 'road_total':
                left = select(
                    'intact', loss, rep,
                    ports, pname, soc, 'refit'
                )

                right = select(
                    'all_anchor_arcs', loss, rep,
                    ports, pname, soc, 'refit'
                )

            elif label == 'dispatch_increment':
                left = select(
                    'all_anchor_arcs', loss, rep,
                    ports, pname, soc, 'old'
                )

                right = select(
                    'all_anchor_arcs', loss, rep,
                    ports, pname, soc, 'frozen'
                )

            elif label == 'train_refit':
                left = select(
                    'all_anchor_arcs', loss, rep,
                    ports, pname, soc, 'frozen'
                )

                right = select(
                    'all_anchor_arcs', loss, rep,
                    ports, pname, soc, 'refit'
                )

            elif label == 'second_port':
                left = select(
                    road, loss, rep,
                    1, pname, soc, 'refit'
                )

                right = select(
                    road, loss, rep,
                    2, pname, soc, 'refit'
                )

            else:
                raise ValueError(
                    'Unsupported effect'
                )

            differences.append(
                right.astype(np.int16)
                - left.astype(np.int16)
            )

        paired_delta = np.mean(
            np.stack(differences, axis=0),
            axis=0
        )

        by_station = np.bincount(
            station_idx,
            weights=paired_delta,
            minlength=len(names)
        )

        by_incident = np.bincount(
            event_idx,
            weights=paired_delta,
            minlength=len(incidents)
        )

        point = (
            100 * paired_delta.sum() / N
        )

        station_sample = (
            100
            * by_station[station_draw].sum(axis=1)
            / station_denom
        )

        incident_sample = (
            100
            * by_incident[incident_draw].sum(axis=1)
            / incident_denom
        )

        crossed_sample = (
            100
            * (crossed_weights @ paired_delta)
            / crossed_denom
        )

        station_interval = np.percentile(
            station_sample, (2.5, 97.5)
        )

        incident_interval = np.percentile(
            incident_sample, (2.5, 97.5)
        )

        crossed_interval = np.percentile(
            crossed_sample, (2.5, 97.5)
        )

        old = previous[
            (
                label, road, loss,
                ports, pname, soc
            )
        ]

        if (
            abs(
                point
                - float(old['paired_mean_effect_pp'])
            ) > 0.000001
            or abs(
                station_interval[0]
                - float(
                    old[
                        'station_bootstrap_95pct_low_pp'
                    ]
                )
            ) > 0.000001
            or abs(
                station_interval[1]
                - float(
                    old[
                        'station_bootstrap_95pct_high_pp'
                    ]
                )
            ) > 0.000001
        ):
            raise ValueError(
                'Stage15H exact interval '
                'reproduction failed: '
                + str((
                    label, road, loss,
                    ports, pname, soc
                ))
            )

        return {
            'contrast': label,
            'road_case': road,
            'site_loss_fraction': loss,
            'ports_per_site': ports,
            'vehicle_profile': pname,
            'initial_soc': soc,
            'fixed_site_masks': len(repetitions),
            'station_clusters': len(names),
            'incident_clusters': len(incidents),
            'holdout_pairs': N,
            'paired_mean_effect_pp':
                round(point, 6),
            'station_bootstrap_95pct_low_pp':
                round(float(station_interval[0]), 6),
            'station_bootstrap_95pct_high_pp':
                round(float(station_interval[1]), 6),
            'incident_bootstrap_95pct_low_pp':
                round(float(incident_interval[0]), 6),
            'incident_bootstrap_95pct_high_pp':
                round(float(incident_interval[1]), 6),
            'crossed_poisson_95pct_low_pp':
                round(float(crossed_interval[0]), 6),
            'crossed_poisson_95pct_high_pp':
                round(float(crossed_interval[1]), 6),
            'bootstrap_replications': B,
            'site_masks_as_independent_observations': 0,
            'confidence_interval_for_actual_outages': 0
        }

    output = []

    for pname, soc in (
        ('scenario_M', .15),
        ('scenario_H', .25)
    ):
        for loss in (0.0, .9):
            for ports in (1, 2):
                for label in (
                    'road_total',
                    'dispatch_increment',
                    'train_refit'
                ):
                    output.append(
                        calculate(
                            label,
                            'all_anchor_arcs',
                            loss, ports, pname, soc
                        )
                    )

            for road in (
                'intact',
                'all_anchor_arcs'
            ):
                output.append(
                    calculate(
                        'second_port',
                        road, loss, 2,
                        pname, soc
                    )
                )

    if len(output) != 32:
        raise ValueError(
            'Expected 32 paired effects'
        )

    write_csv(OUT, output)

    print(
        '[LIVE] All 32 Stage15H station '
        'intervals reproduced',
        flush=True
    )

    repeats = (
        incident_counts > 1
    )

    report = {
        'stage': '0.15I',
        'status':
            'INCIDENT_AND_CROSSED_CLUSTER_SENSITIVITY_VERIFIED',
        'created_utc':
            datetime.now(timezone.utc).isoformat(),
        'historical_holdout_pairs': N,
        'station_clusters': len(names),
        'unique_holdout_incidents': len(incidents),
        'incidents_with_multiple_station_pairs':
            int(repeats.sum()),
        'pairs_in_multi_station_incidents':
            int(incident_counts[repeats].sum()),
        'max_station_pairs_per_incident':
            int(incident_counts.max()),
        'reconstructed_scenario_cells':
            len(recovered),
        'verified_station_scenario_rows':
            verified_rows,
        'energy_threshold_boundary_checks':
            boundary_checks,
        'paired_effects': len(output),
        'bootstrap_iterations': B,
        'station_bootstrap_seed_reused':
            int(h['bootstrap_seed']),
        'incident_and_crossed_bootstrap_seed':
            SEED,
        'source_stage13a_sha256': sha(A13),
        'source_stage15d_sha256': sha(D15),
        'source_stage15h_sha256': sha(H15),
        'result_csv':
            str(OUT.relative_to(ROOT)),
        'result_sha256': sha(OUT),
        'limitations': [
            'Individual outcomes reconstructed from energy rank, not observed electric vehicle missions.',
            'Crossed Poisson weights are descriptive sensitivity, not a calibrated population confidence interval.',
            'Site loss masks remain fixed and are not independent bootstrap clusters.',
            '2026 charger proxies are operationally unverified.',
            'Vehicle parameters and outages are hypothetical.'
        ],
        'original_data_modified': False,
        'existing_audits_modified': False,
        'manuscript_modified': False
    }

    tmp = Path(
        str(AUDIT) + '.part'
    )

    tmp.write_text(
        json.dumps(
            report,
            indent=2,
            ensure_ascii=False
        ) + '\n',
        encoding='utf-8'
    )

    tmp.replace(AUDIT)

    print(
        '[LIVE] Incident and crossed-cluster '
        'analysis completed',
        flush=True
    )


if __name__ == '__main__':
    main()
