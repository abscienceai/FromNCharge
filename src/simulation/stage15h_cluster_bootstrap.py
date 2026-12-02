#!/usr/bin/env python3
"""Stage 0.15H: station-cluster bootstrap conditional on fixed simulated failures.

Reconstructs station-level coupled outcomes for 640 cells and independently
reproduces Stage 15E weighted and Stage 15G lexicographic totals.
Descriptive uncertainty only. Events can be shared across stations.
"""
import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'
GRAPH = ROOT / 'data/processed/roads/london/london_roads.sqlite3'
PATHS = {
    '13a': T / 'stage13a_london_mission_energy_envelope.json',
    '13b': T / 'stage13b_empirical_charging_envelopes.json',
    '14b': T / 'stage14b_london_capacity_audit.json',
    '15a': T / 'stage15a_full_london_joint_audit.json',
    '15d': T / 'stage15d_dispatch_routes_audit.json',
    '15e': T / 'stage15e_dispatch_charging_coupled_audit.json',
    '15g': T / 'stage15g_assignment_optimality_audit.json',
}
OUT = T / 'stage15h_station_level_coupled_outcomes.csv'
CONTRASTS = T / 'stage15h_station_cluster_bootstrap.csv'
AUDIT = T / 'stage15h_station_cluster_audit.json'
PROFILE_SOC = (('scenario_M', .15), ('scenario_H', .25))
BOOTSTRAPS = 2000
SEED = 20261108
N = 3096

sys.path.insert(0, str(ROOT / 'src/simulation'))
from stage14e_joint_mission_capacity import (
    build_thresholds, gains_by_site, energy_aware_assignment, slot_matrix,
    road_variants, site_masks, remove_arcs, reroute,
)
from stage15e_joint_dispatch_charge import (
    mission_tables, read_dispatch, disrupted_thresholds,
)
from stage15g_strict_assignment_audit import strict_assignment


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as handle:
        for part in iter(lambda: handle.read(1 << 20), b''):
            h.update(part)
    return h.hexdigest()


def validated_file(meta, name, checksum):
    path = ROOT / meta[name]
    if not path.is_file() or digest(path) != meta[checksum]:
        raise ValueError('Input integrity failure: ' + str(path))
    return path


def table_rows(path):
    with path.open(newline='', encoding='utf-8-sig') as handle:
        yield from csv.DictReader(handle)


def write_table(path, records):
    if not records:
        raise ValueError('Empty output')
    temp = path.with_name(path.name + '.part')
    try:
        with temp.open('w', newline='', encoding='utf-8') as handle:
            writer = csv.DictWriter(handle, fieldnames=list(records[0]))
            writer.writeheader()
            writer.writerows(records)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def scenario_key(r, kind):
    if kind == '15e':
        return (
            r['road_case'], int(r['road_replicate']),
            round(float(r['site_loss_fraction']), 2), int(r['site_replicate']),
            int(r['assumed_ports_per_site']), r['vehicle_profile'],
            round(float(r['initial_soc']), 2), r['measured_source'],
            r['reserve_policy'],
        )
    return (
        r['road_case'], int(r['road_replicate']),
        round(float(r['site_loss_fraction']), 2), int(r['site_replicate']),
        int(r['ports_per_site']), r['vehicle_profile'],
        round(float(r['initial_soc_assumed']), 2), r['measured_source'],
        r['reserve_policy'],
    )


def per_station_values(baseline, gains, assignments):
    result = np.array(baseline, dtype=np.int64).copy()
    chosen = np.flatnonzero(assignments >= 0)
    if len(chosen):
        result[chosen] += gains[chosen, assignments[chosen]].astype(np.int64)
    return result


def exact(value, expected, label, key):
    if int(value) != int(expected):
        raise ValueError(
            label + ' mismatch ' + str(key)
            + ': observed=' + str(value)
            + ', expected=' + str(expected)
        )


def main():
    meta = {k: json.loads(p.read_text(encoding='utf-8')) for k, p in PATHS.items()}
    a, b, c, d, e, f, g = (meta[k] for k in
                            ('13a', '13b', '14b', '15a', '15d', '15e', '15g'))
    if any((
        d.get('status') != 'FULL_101_STATION_JOINT_COUNTERFACTUAL_STRESS_COMPLETED',
        e.get('status') != 'DISPATCH_ROUTE_RECOMPUTATION_VALIDATED',
        f.get('status') != 'FULL_DISPATCH_CHARGING_COUPLING_VERIFIED',
        g.get('status') != 'STRICT_LEXICOGRAPHIC_ASSIGNMENT_AUDIT_COMPLETED',
    )):
        raise ValueError('Upstream stage not completed')
    if (digest(PATHS['15e']) != g['input_stage15e_audit_sha256']
            or digest(PATHS['15a']) != f['source_stage15a_audit_sha256']
            or digest(PATHS['15d']) != f['source_stage15d_audit_sha256']):
        raise ValueError('Audit chain failed')
    if not (d['station_count'] == 101 and d['holdout_pairs'] == N
            and f['scenario_rows'] == 640 and g['scenario_rows'] == 640):
        raise ValueError('Cohort changed')
    helper = ROOT / 'src/simulation/stage14e_joint_mission_capacity.py'
    if digest(helper) != d['source_stage14e_program_sha256']:
        raise ValueError('Original computation helper changed')
    matrix_file = validated_file(c, 'station_site_matrix_file', 'station_site_matrix_sha256')
    routes_file = validated_file(a, 'roundtrip_csv', 'roundtrip_csv_sha256')
    charge_file = validated_file(b, 'windows_csv', 'windows_csv_sha256')
    arc_file = validated_file(d, 'anchors_csv', 'anchors_sha256')
    old_file = validated_file(f, 'results_csv', 'results_sha256')
    strict_file = validated_file(g, 'output_csv', 'output_sha256')
    orig = {scenario_key(row, '15e'): row for row in table_rows(old_file)}
    improved = {scenario_key(row, '15g'): row for row in table_rows(strict_file)}
    if len(orig) != 640 or len(improved) != 640 or set(orig) != set(improved):
        raise ValueError('Stage15E / Stage15G scenario grid incomplete')

    matrix = defaultdict(list)
    for row in table_rows(matrix_file):
        matrix[row['station_name']].append((
            int(row['charger_road_node_osm_id']),
            float(row['station_to_site_km']) * 1000,
            float(row['site_to_station_km']) * 1000,
        ))
    names = sorted(matrix)
    if len(names) != 101:
        raise ValueError('Expected 101 stations')
    sites_osm = [x[0] for x in matrix[names[0]]]
    if (len(sites_osm) != 357 or len(set(sites_osm)) != 357
            or any([x[0] for x in matrix[n]] != sites_osm for n in names)):
        raise ValueError('Charging node ordering changed')
    reference_out = np.asarray([[x[1] for x in matrix[n]] for n in names])
    reference_back = np.asarray([[x[2] for x in matrix[n]] for n in names])
    anchor_edges = [(
        int(row['source_graph_node_index']),
        int(row['target_graph_node_index'])
    ) for row in table_rows(arc_file)]
    if len(anchor_edges) != 101 or len(set(anchor_edges)) != 101:
        raise ValueError('Road link set changed')

    missions, ids = mission_tables(routes_file, set(names))
    dispatch, summaries_15d = read_dispatch(e, set(names), ids)
    station_n = np.array([
        sum(split == 'holdout' for _, split in ids[name]) for name in names
    ], dtype=np.int64)
    if station_n.sum() != N:
        raise ValueError('Station-level denominator not equal 3096')
    profiles = {x['label']: x for x in a['profiles']}
    original_thresholds = build_thresholds(a, names, missions, profiles)
    measure = defaultdict(list)
    for r in table_rows(charge_file):
        name = {'EPFL_DC_AC_INPUT': 'EPFL', 'KIT_LF_AC_PHASE_POWER': 'KIT'}.get(r['source'])
        if name is None:
            raise ValueError('Unknown measured energy source')
        measure[name].append(float(r['observed_ac_kwh_cap_50kw']))
    if len(measure['EPFL']) != 1650 or len(measure['KIT']) != 18:
        raise ValueError('Measured cohorts changed')
    ac = {name: float(np.median(values)) for name, values in measure.items()}
    if any(abs(ac[name] - d['measured_charge_sources'][name]) > 1e-5
           for name in ('EPFL', 'KIT')):
        raise ValueError('Charging medians changed')

    sys.path.insert(0, str(ROOT / 'src/cities'))
    from stage10e_london_incident_pilot import read_db, load_graph, load_stations
    db = read_db(GRAPH)
    try:
        graph, node_idx, labels, largest, _ = load_graph(db)
        st_info = load_stations(node_idx, labels, largest)
    finally:
        db.close()
    lookup = {row['name']: int(row['index']) for row in st_info.values()}
    if not set(names).issubset(lookup):
        raise ValueError('Missing road graph fire station')
    st_nodes = [lookup[n] for n in names]
    site_nodes = [int(node_idx[x]) for x in sites_osm]
    if any(int(labels[x]) != int(largest) for x in st_nodes + site_nodes):
        raise ValueError('Nodes outside largest SCC')
    out0, back0 = reroute(graph, st_nodes, site_nodes)
    error = max(float(np.max(np.abs(out0 - reference_out))),
                float(np.max(np.abs(back0 - reference_back))))
    if error > 0.02:
        raise ValueError('Original road distances differ')
    print('[LIVE] Original graph and 101 holdout station clusters verified', flush=True)

    station_outcomes = {}
    exact_weighted = 0
    exact_strict = 0
    baseline_check = 0
    for road, frac, rr, closed, road_seed in road_variants(anchor_edges):
        route_data = disrupted_thresholds(names, missions, ids, dispatch[(road, rr)], profiles)
        for (cohort, pname, soc), v in route_data.items():
            exact(int(v['baseline'].sum()),
                  summaries_15d[(road, rr, cohort, pname, soc)],
                  'Stage15D no-charging baseline', (road, rr, cohort, pname, soc))
            baseline_check += 1
        altered, arcs_removed = remove_arcs(graph, closed)
        outward, returning = (reroute(altered, st_nodes, site_nodes)
                              if closed else (out0, back0))
        if np.any(outward + 0.03 < out0) or np.any(returning + 0.03 < back0):
            raise ValueError('A removed road link shortened the path')
        for loss, loss_rep, loss_seed, keep in site_masks():
            surviving = np.flatnonzero(keep)
            for ports in (1, 2):
                valid, finish, slot_sites = slot_matrix(
                    outward, returning, surviving, ports)
                for pname, soc in PROFILE_SOC:
                    old_train = original_thresholds[('train_jan_sep', pname, soc)]
                    old_test = original_thresholds[('holdout_oct_dec', pname, soc)]
                    new_train = route_data[('train_jan_sep', pname, soc)]
                    new_test = route_data[('holdout_oct_dec', pname, soc)]
                    for source in ('EPFL', 'KIT'):
                        for policy in ('physical_nonnegative', 'reserve_at_every_leg'):
                            k = (road, rr, loss, loss_rep, ports, pname,
                                 soc, source, policy)
                            old_t_gain = gains_by_site(
                                old_train, profiles[pname], soc, ac[source],
                                outward, returning, policy)
                            old_h_gain = gains_by_site(
                                old_test, profiles[pname], soc, ac[source],
                                outward, returning, policy)
                            new_t_gain = gains_by_site(
                                new_train, profiles[pname], soc, ac[source],
                                outward, returning, policy)
                            new_h_gain = gains_by_site(
                                new_test, profiles[pname], soc, ac[source],
                                outward, returning, policy)
                            weighted_old, weighted_old_count, weighted_old_train, _, _ = (
                                energy_aware_assignment(valid, finish, slot_sites, old_t_gain))
                            weighted_new, weighted_new_count, weighted_new_train, _, _ = (
                                energy_aware_assignment(valid, finish, slot_sites, new_t_gain))
                            strict_old, strict_old_count, strict_old_train, _ = (
                                strict_assignment(valid, finish, slot_sites, old_t_gain))
                            strict_new, strict_new_count, strict_new_train, _ = (
                                strict_assignment(valid, finish, slot_sites, new_t_gain))
                            weighted_old_v = per_station_values(
                                old_test['baseline'], old_h_gain, weighted_old)
                            weighted_frozen_v = per_station_values(
                                new_test['baseline'], new_h_gain, weighted_old)
                            weighted_refit_v = per_station_values(
                                new_test['baseline'], new_h_gain, weighted_new)
                            strict_old_v = per_station_values(
                                old_test['baseline'], old_h_gain, strict_old)
                            strict_frozen_v = per_station_values(
                                new_test['baseline'], new_h_gain, strict_old)
                            strict_refit_v = per_station_values(
                                new_test['baseline'], new_h_gain, strict_new)
                            old = orig[k]
                            exact(int(weighted_old_v.sum()),
                                  old['old_charging_feasible_stage15a'],
                                  'Weighted old', k)
                            exact(int(weighted_frozen_v.sum()),
                                  old['new_charging_feasible_frozen_assignment'],
                                  'Weighted frozen', k)
                            exact(int(weighted_refit_v.sum()),
                                  old['new_charging_feasible_refitted_train'],
                                  'Weighted refit', k)
                            exact(weighted_old_train, old['old_train_gain'],
                                  'Weighted old training gain', k)
                            exact(weighted_new_train, old['refitted_new_train_gain'],
                                  'Weighted new training gain', k)
                            exact(weighted_old_count, old['old_train_selected_sites'],
                                  'Weighted old selected stations', k)
                            exact(weighted_new_count, old['refitted_train_selected_sites'],
                                  'Weighted new selected stations', k)
                            exact(loss_seed, old['site_seed'], 'Site seed', k)
                            exact(arcs_removed, old['road_arcs_removed'],
                                  'Road arcs removed', k)
                            exact_weighted += 1
                            st = improved[k]
                            for observed, field in (
                                (strict_old_v.sum(), 'strict_old_holdout_pairs'),
                                (strict_frozen_v.sum(),
                                 'strict_old_assignment_new_routes_holdout_pairs'),
                                (strict_refit_v.sum(), 'strict_new_holdout_pairs'),
                                (strict_old_train, 'strict_old_train_gain_pairs'),
                                (strict_new_train, 'strict_new_train_gain_pairs'),
                                (strict_old_count, 'strict_old_train_selected_stations'),
                                (strict_new_count, 'strict_new_train_selected_stations'),
                            ):
                                exact(int(observed), st[field], 'Strict reproduction', k)
                            if any(np.any(arr < 0) or np.any(arr > station_n)
                                   for arr in (strict_old_v, strict_frozen_v, strict_refit_v)):
                                raise ValueError('Station feasibility exceeds its holdout pairs')
                            exact_strict += 1
                            station_outcomes[k] = {
                                'strict_old': strict_old_v,
                                'strict_frozen': strict_frozen_v,
                                'strict_refit': strict_refit_v,
                            }
        print('[LIVE] Audited road', road, 'rep', rr,
              '| scenario cells:', len(station_outcomes), flush=True)

    if (len(station_outcomes), exact_weighted, exact_strict, baseline_check) != (
            640, 640, 640, 40):
        raise ValueError('Unexpected reproduction counts')

    # Save per-station audit data so individual cluster contributions can be reproduced.
    st_rows = []
    for k, values in sorted(station_outcomes.items()):
        road, rr, loss, loss_rep, ports, pname, soc, source, policy = k
        for i, name in enumerate(names):
            st_rows.append({
                'road_case': road, 'road_replicate': rr,
                'site_loss_fraction': loss, 'site_replicate': loss_rep,
                'ports_per_site': ports, 'vehicle_profile': pname,
                'starting_soc': soc, 'measured_source': source,
                'reserve_policy': policy, 'station_name': name,
                'holdout_pairs_at_station': int(station_n[i]),
                'strict_old_geometry_feasible': int(values['strict_old'][i]),
                'strict_disrupted_frozen_feasible': int(values['strict_frozen'][i]),
                'strict_disrupted_refitted_feasible': int(values['strict_refit'][i]),
            })
    if len(st_rows) != 64640:
        raise ValueError('Station outcomes size mismatch')
    write_table(OUT, st_rows)

    rng = np.random.default_rng(SEED)
    draws = rng.integers(0, len(names), size=(BOOTSTRAPS, len(names)))
    boot_denom = station_n[draws].sum(axis=1)
    if np.any(boot_denom == 0):
        raise ValueError('Bootstrap denominator zero')

    def outcome(road, loss, loss_rep, ports, profile, soc):
        return station_outcomes[(road, 1, loss, loss_rep, ports,
                                 profile, soc, 'EPFL', 'physical_nonnegative')]

    def do_contrast(contrast_name, road, loss, ports, pname, soc):
        repeat_ids = (1, 2, 3) if loss == .9 else (1,)
        deltas = []
        old_rates = []
        new_rates = []
        for maskrep in repeat_ids:
            if contrast_name == 'road_total':
                left = outcome('intact', loss, maskrep, ports, pname, soc)['strict_refit']
                right = outcome('all_anchor_arcs', loss, maskrep, ports, pname, soc)['strict_refit']
            elif contrast_name == 'dispatch_increment':
                cell = outcome('all_anchor_arcs', loss, maskrep, ports, pname, soc)
                left = cell['strict_old']
                right = cell['strict_frozen']
            elif contrast_name == 'train_refit':
                cell = outcome('all_anchor_arcs', loss, maskrep, ports, pname, soc)
                left = cell['strict_frozen']
                right = cell['strict_refit']
            elif contrast_name == 'second_port':
                left = outcome(road, loss, maskrep, 1, pname, soc)['strict_refit']
                right = outcome(road, loss, maskrep, 2, pname, soc)['strict_refit']
            else:
                raise ValueError('Unexpected contrast')
            deltas.append((right - left).astype(float))
            old_rates.append(100 * float(left.sum()) / N)
            new_rates.append(100 * float(right.sum()) / N)
        matrix_deltas = np.stack(deltas)
        station_mean_delta = matrix_deltas.mean(axis=0)
        point = 100 * float(station_mean_delta.sum()) / N
        replicates = 100 * station_mean_delta[draws].sum(axis=1) / boot_denom
        lo, hi = np.percentile(replicates, (2.5, 97.5))
        mask_values = 100 * matrix_deltas.sum(axis=1) / N
        return {
            'contrast': contrast_name, 'road_case': road,
            'site_loss_fraction': loss, 'ports_per_site': ports,
            'vehicle_profile': pname, 'initial_soc': soc,
            'measured_source': 'EPFL', 'reserve_policy': 'physical_nonnegative',
            'holdout_pairs': N, 'station_clusters': len(names),
            'fixed_site_masks': len(repeat_ids),
            'paired_mean_effect_pp': round(point, 6),
            'station_bootstrap_95pct_low_pp': round(float(lo), 6),
            'station_bootstrap_95pct_high_pp': round(float(hi), 6),
            'mask_specific_effect_min_pp': round(float(min(mask_values)), 6),
            'mask_specific_effect_max_pp': round(float(max(mask_values)), 6),
            'mean_left_feasibility_pct': round(float(np.mean(old_rates)), 6),
            'mean_right_feasibility_pct': round(float(np.mean(new_rates)), 6),
            'bootstraps': BOOTSTRAPS, 'bootstrap_seed': SEED,
            'bootstrap_cluster': 'fire_station',
            'masks_treated_as_independent_samples': 0,
            'claim_prospective_validity': 0,
        }

    contrasts = []
    for profile, soc in PROFILE_SOC:
        for loss in (0.0, 0.9):
            for ports in (1, 2):
                for comparison in ('road_total', 'dispatch_increment', 'train_refit'):
                    contrasts.append(do_contrast(
                        comparison, 'all_anchor_arcs', loss, ports, profile, soc))
            for road in ('intact', 'all_anchor_arcs'):
                contrasts.append(do_contrast('second_port', road, loss, 2, profile, soc))
    if len(contrasts) != 32:
        raise ValueError('Unexpected number of contrasts')
    write_table(CONTRASTS, contrasts)

    report = {
        'stage': '0.15H',
        'status': 'STATION_CLUSTER_PAIRED_BOOTSTRAP_COMPLETED',
        'created_utc': datetime.now(timezone.utc).isoformat(),
        'stations': len(names), 'holdout_pairs': int(station_n.sum()),
        'input_scenarios': len(station_outcomes),
        'weighted_stage15e_reproductions': exact_weighted,
        'strict_stage15g_reproductions': exact_strict,
        'stage15d_baseline_checks': baseline_check,
        'station_outcome_rows': len(st_rows),
        'paired_contrasts': len(contrasts),
        'bootstrap_replications': BOOTSTRAPS,
        'bootstrap_seed': SEED,
        'station_cluster_count': len(names),
        'quantile_interval': [0.025, 0.975],
        'fixed_loss_mask_repetitions_at_90pct': 3,
        'effect_aggregation_across_fixed_masks': 'paired mean, not pooled mask samples',
        'source_stage15e_sha256': digest(PATHS['15e']),
        'source_stage15g_sha256': digest(PATHS['15g']),
        'station_csv': str(OUT.relative_to(ROOT)),
        'station_sha256': digest(OUT),
        'contrasts_csv': str(CONTRASTS.relative_to(ROOT)),
        'contrasts_sha256': digest(CONTRASTS),
        'original_road_distance_error_m': error,
        'caveats': [
            'Station-bootstrap intervals describe station resampling conditional on the scenario model and fixed outage masks.',
            'These are not 95% confidence intervals for actual London infrastructure reliability.',
            'One incident can be represented by multiple stations, so dependence across stations remains unaddressed.',
            'Three outage masks do not support outage-distribution confidence intervals.',
            'Station-incident pairs are not independent real EV deployments.',
            'Charger sites are unverified 2026 road-node proxies, matched with 2025 dispatches.',
            'Vehicle parameters, road closures, charging slots, power and efficiency are assumptions.',
            'Strict lexicographic assignment is optimized on train only; holdout is evaluation only.',
        ],
        'raw_files_modified': False,
        'previous_results_modified': False,
        'manuscript_modified': False,
    }
    temp = AUDIT.with_name(AUDIT.name + '.part')
    temp.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n',
                    encoding='utf-8')
    temp.replace(AUDIT)
    print('[LIVE] Bootstrap finished:', len(contrasts), 'contrasts,',
          BOOTSTRAPS, 'station-cluster replicates', flush=True)


if __name__ == '__main__':
    main()
