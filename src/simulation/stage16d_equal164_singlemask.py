#!/usr/bin/env python3
"""FromNCharge 0.16C-D: equal-budget charging pilot.

Historical London fire missions: 2025.
Charging locations: unverified proxies.
Road closures and emergency EV operation: counterfactual.
Training incident paths remain fixed; holdout paths from 16CC.
"""
import os
import csv
import hashlib
import json
import math
import sys
from collections import Counter
from pathlib import Path

import numpy as np
from scipy.optimize import linear_sum_assignment

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
S = R / 'src/simulation'
sys.path[:0] = [str(S), str(R / 'src/cities')]

from stage10e_london_incident_pilot import (
    read_db, load_graph, load_stations
)
from stage15a_full_london_joint import verify_load
from stage14e_joint_mission_capacity import (
    build_thresholds, gains_by_site, slot_matrix,
    remove_arcs, reroute, site_masks
)
from stage15e_joint_dispatch_charge import (
    mission_tables, disrupted_thresholds
)
from stage15g_strict_assignment_audit import strict_assignment


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def rows(p):
    with p.open(encoding='utf-8-sig', newline='') as f:
        yield from csv.DictReader(f)


def metadata(name, status):
    p = T / name
    d = json.loads(p.read_text(encoding='utf-8'))
    if d['status'] != status:
        raise ValueError('Incomplete audit: ' + name)
    return d


def checked(d, pathfield, sha_field):
    p = R / d[pathfield]
    if not p.is_file() or sha(p) != d[sha_field]:
        raise ValueError('Source hash: ' + str(p))
    return p


def write(p, data):
    if not data:
        raise ValueError('Empty output')
    tmp = p.with_suffix(p.suffix + '.tmp')
    with tmp.open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(data[0]))
        w.writeheader()
        w.writerows(data)
    tmp.replace(p)


def totals(gain, selected):
    out = np.zeros(len(selected), dtype=int)
    ok = np.flatnonzero(selected >= 0)
    out[ok] = gain[ok, selected[ok]]
    return out


def exact(valid, finish, slots, gain):
    n, m = valid.shape
    if m == 0:
        return np.full(n, -1, int), np.full(n, -1, int)

    permitted = valid & (gain[:, slots] > 0)
    objective = np.where(
        permitted,
        -10000. * gain[:, slots] + finish,
        1e12
    )
    rr, cc = linear_sum_assignment(
        np.hstack((objective, np.zeros((n, n))))
    )
    take = cc < m
    r, c = rr[take], cc[take]

    if np.any(~permitted[r, c]):
        raise ValueError('Invalid assignment')

    sel = np.full(n, -1, int)
    sidx = np.full(n, -1, int)
    sel[r] = slots[c]
    sidx[r] = c

    chk, count, score, cost = strict_assignment(
        valid, finish, slots, gain
    )
    if not (
        np.array_equal(chk, sel)
        and count == len(r)
        and score == int(gain[r, sel[r]].sum())
        and abs(cost - float(finish[r, c].sum())) < 1e-5
    ):
        raise ValueError('Stage15G solver mismatch')
    return sel, sidx


def main():
    print('========== FROMNCHARGE 0.16C-D PILOT ==========', flush=True)

    a = metadata(
        'stage13a_london_mission_energy_envelope.json',
        'COUNTERFACTUAL_ENERGY_ENVELOPE_COMPUTED'
    )
    x = metadata(
        'stage15a_full_london_joint_audit.json',
        'FULL_101_STATION_JOINT_COUNTERFACTUAL_STRESS_COMPLETED'
    )
    c = metadata(
        'stage14b_london_capacity_audit.json',
        'SIMULTANEOUS_SITE_CAPACITY_STRESS_COMPLETED'
    )
    b = metadata(
        'stage16cb_london_equal164_closure_audit.json',
        'LONDON_EQUAL_164_DIRECTED_ARC_CLOSURE_MASKS_VERIFIED'
    )
    d = metadata(
        'stage16cc_london_equal164_mission_route_audit.json',
        'LONDON_EQUAL164_HOLDOUT_DIRECTED_ROUTES_AUDITED'
    )

    helper = S / 'stage14e_joint_mission_capacity.py'
    road = R / 'data/processed/roads/london/london_roads.sqlite3'

    if sha(helper) != x['source_stage14e_program_sha256']:
        raise ValueError('Model source hash mismatch')
    if (
        sha(road) != b['road_sqlite_sha256']
        or sha(road) != d['road_sqlite_sha256']
    ):
        raise ValueError('Road hash mismatch')
    if sha(T / 'stage16cb_london_equal164_closure_audit.json') != d['mask_audit_sha256']:
        raise ValueError('Closure audit chain mismatch')

    for audit, key, check in [
        (a, 'roundtrip_csv', 'roundtrip_csv_sha256'),
        (c, 'station_site_matrix_file', 'station_site_matrix_sha256'),
        (b, 'mask_csv', 'mask_csv_sha256'),
        (b, 'summary_csv', 'summary_sha256'),
        (d, 'summary_csv', 'summary_sha256')
    ]:
        checked(audit, key, check)

    if (
        b['scenario_masks'],
        d['mask_count'],
        d['arcs_removed_per_mask']
    ) != (33, 33, 164):
        raise ValueError('Mask count mismatch')

    print('[LIVE] Upstream SHA256 and 33 masks verified', flush=True)

    (
        _, _, _, _, _, names, site_osm,
        ref_out, ref_back, _, profiles,
        medians, _, _
    ) = verify_load()

    names = list(names)
    if len(names) != 101 or len(site_osm) != 357:
        raise ValueError('Station/charger cohort mismatch')

    mission_file = checked(
        a, 'roundtrip_csv', 'roundtrip_csv_sha256'
    )
    tasks, ids = mission_tables(mission_file, set(names))
    original = build_thresholds(a, names, tasks, profiles)

    pairs = {
        (v['station_name'], v['incident_number']): v
        for v in rows(mission_file)
    }
    if len(pairs) != 16480:
        raise ValueError('Historical mission identities not unique')

    holdout = {
        (name, incident)
        for name in names
        for incident, split in ids[name]
        if split == 'holdout'
    }
    manifest = {
        (v['station_name'], v['incident_number'])
        for v in rows(
            T / 'stage16cc_london_holdout_identity_manifest.csv'
        )
    }
    if (
        len(holdout) != 3096
        or len(manifest) != 3096
        or holdout != manifest
    ):
        raise ValueError('Holdout identity mismatch')

    requested_mask = os.environ.get(
        'FNCHARGE_16D_MASK_ID'
    )
    if not requested_mask:
        raise ValueError('Mask selection required')
    maskrow = next(
        (r for r in rows(R / b['summary_csv'])
         if r['mask_id'] == requested_mask),
        None
    )
    if maskrow is None:
        raise ValueError('Unknown mask: ' + requested_mask)
    mid = maskrow['mask_id']
    mrows = [
        v for v in rows(R / b['mask_csv'])
        if v['mask_id'] == mid
    ]
    summary = {
        v['mask_id']: v
        for v in rows(R / d['summary_csv'])
    }[mid]

    route = R / d['checkpoint_dir'] / (mid + '.csv')
    meta = route.with_suffix('.json')
    if not route.is_file() or not meta.is_file():
        raise ValueError('Route checkpoint missing')

    note = json.loads(meta.read_text())
    if (
        sha(route) != summary['checkpoint_sha256']
        or note['csv_sha256'] != sha(route)
        or note['mask_id'] != mid
        or int(note['row_count']) != 3096
    ):
        raise ValueError('Checkpoint hash mismatch')

    croutes = list(rows(route))
    if len(croutes) != 3096:
        raise ValueError('Checkpoint size')

    print(
        '[LIVE] Pilot mask:', mid,
        '| Holdout routes:', len(croutes),
        flush=True
    )

    alt = {}
    unreachable = 0
    detoured = 0
    slope = float(a['return_time_proxy_slope_s_per_km'])
    intercept = float(a['return_time_proxy_intercept_s'])

    for v in croutes:
        key = (v['station_name'], v['incident_number'])
        if (
            key in alt
            or key not in holdout
            or v['mask_id'] != mid
        ):
            raise ValueError('Checkpoint identity invalid')

        source = pairs[key]
        old_out = float(source['outbound_distance_m'])
        old_back = float(source['return_distance_m'])
        ro = float(v['outbound_baseline_m'])
        rb = float(v['return_baseline_m'])

        if abs(old_out - ro) > 0.02 or abs(old_back - rb) > 0.02:
            raise ValueError('Original incident geometry mismatch')

        if v['newly_unreachable'] == 'YES':
            unreachable += 1
            alt[key] = ('holdout', False, math.inf, math.inf)

        elif v['newly_unreachable'] == 'NO':
            extra_out = float(v['outbound_masked_m']) - ro
            extra_back = float(v['return_masked_m']) - rb

            if min(extra_out, extra_back) < -0.02:
                raise ValueError('Closure shortened mission')

            extra_out = max(0., extra_out)
            extra_back = max(0., extra_back)
            delta = extra_out + extra_back

            if abs(float(v['roundtrip_extra_m']) - delta) > 0.05:
                raise ValueError('Detour mismatch')

            detoured += delta > 10.
            total = (
                float(source['observed_outbound_travel_s'])
                + intercept + slope * old_back / 1000
                + 1800
            )
            total += (
                extra_out / (30 * 1000 / 3600)
                + slope * extra_back / 1000
            )
            alt[key] = ('holdout', True, total, delta)
        else:
            raise ValueError('Unknown closure flag')

    if (
        set(alt) != holdout
        or unreachable != int(summary['newly_unreachable'])
        or detoured != int(summary['detoured_gt10m'])
    ):
        raise ValueError('0.16C-C route counts mismatch')

    for key, v in pairs.items():
        if v['split'] == 'holdout':
            continue
        old_back = float(v['return_distance_m'])
        seconds = (
            float(v['observed_outbound_travel_s'])
            + intercept + slope * old_back / 1000
            + 1800
        )
        alt[key] = ('train', True, seconds, 0.)

    if len(alt) != 16480:
        raise ValueError('Mission threshold input incomplete')

    new = disrupted_thresholds(
        names, tasks, ids, alt, profiles
    )

    # Intact mission baseline reproduction control.
    reference = {}
    for key, v in pairs.items():
        old_back = float(v['return_distance_m'])
        seconds = (
            float(v['observed_outbound_travel_s'])
            + intercept + slope * old_back / 1000
            + 1800
        )
        reference[key] = (
            v['split'], True, seconds, 0.
        )

    intact_thresholds = disrupted_thresholds(
        names, tasks, ids, reference, profiles
    )

    for cohort in ('train_jan_sep', 'holdout_oct_dec'):
        for pname, soc in (
            ('scenario_M', .15), ('scenario_H', .25)
        ):
            k = (cohort, pname, soc)
            if not np.array_equal(
                intact_thresholds[k]['baseline'],
                original[k]['baseline']
            ):
                raise ValueError(
                    'Intact baseline does not reproduce Stage13A'
                )

    print(
        '[LIVE] Unreachable:', unreachable,
        '| Detoured >10m:', detoured,
        flush=True
    )

    db = read_db(road)
    try:
        graph, node_index, labels, largest, _ = load_graph(db)
        mapped = load_stations(node_index, labels, largest)
    finally:
        db.close()

    stations_by_name = {
        v['name']: int(v['index'])
        for v in mapped.values()
    }
    if not set(names).issubset(stations_by_name):
        raise ValueError('Station graph indices incomplete')

    station_nodes = [
        stations_by_name[name] for name in names
    ]
    site_nodes = [
        int(node_index[osm]) for osm in site_osm
    ]

    if any(
        int(labels[i]) != int(largest)
        for i in station_nodes + site_nodes
    ):
        raise ValueError('Graph component mismatch')

    out0, back0 = reroute(
        graph, station_nodes, site_nodes
    )
    max_error = max(
        float(np.max(np.abs(out0 - ref_out))),
        float(np.max(np.abs(back0 - ref_back)))
    )
    if not math.isfinite(max_error) or max_error > .02:
        raise ValueError('Intact charger graph mismatch')

    print(
        '[LIVE] Charger baseline max error m:',
        round(max_error, 6),
        flush=True
    )

    sorted_osm = sorted(map(int, node_index))
    if len(sorted_osm) != graph.shape[0]:
        raise ValueError('OSM index order mismatch')

    edges = []
    for v in mrows:
        u = int(v['source_graph_node_index'])
        w = int(v['target_graph_node_index'])
        if not (
            0 <= u < len(sorted_osm)
            and 0 <= w < len(sorted_osm)
        ):
            raise ValueError('Closure index outside graph')

        edges.append((
            int(node_index[sorted_osm[u]]),
            int(node_index[sorted_osm[w]]),
            int(v['directed_arc_count_at_pair'])
        ))

    if (
        len({tuple(sorted((u, v))) for u, v, _ in edges})
        != len(edges)
        or sum(z for _, _, z in edges) != 164
    ):
        raise ValueError('Closure endpoints/budget mismatch')

    altered, removed = remove_arcs(
        graph, [(u, v) for u, v, _ in edges]
    )
    if removed != 164:
        raise ValueError(
            'Graph removed arc count: ' + str(removed)
        )

    out1, back1 = reroute(
        altered, station_nodes, site_nodes
    )

    for base, changed in (
        (out0, out1), (back0, back1)
    ):
        finite = np.isfinite(base) & np.isfinite(changed)
        if np.any(changed[finite] < base[finite] - .03):
            raise ValueError('Closure shortened charger route')

    print(
        '[LIVE] Charger routes recomputed;',
        'directed arcs removed:', removed,
        flush=True
    )

    mask_items = list(site_masks())
    expected = Counter({
        0.: 1, .5: 3, .9: 3, 1.: 1
    })

    if (
        len(mask_items) != 8
        or Counter(
            round(float(loss), 2)
            for loss, _, _, _ in mask_items
        ) != expected
    ):
        raise ValueError('Site masks changed')

    pilot = []
    by_station = []

    for loss, rep, seed, keep in mask_items:
        keep = np.asarray(keep, dtype=bool)
        if keep.shape != (357,):
            raise ValueError('Site mask dimension')

        retained = np.flatnonzero(keep)

        for ports in (1, 2):
            old_valid, old_finish, old_slots = slot_matrix(
                out0, back0, retained, ports
            )
            valid, finish, slots = slot_matrix(
                out1, back1, retained, ports
            )

            if not np.array_equal(old_slots, slots):
                raise ValueError('Paired capacity slots moved')

            for pname, soc in (
                ('scenario_M', .15),
                ('scenario_H', .25)
            ):
                source = 'EPFL'
                policy = 'physical_nonnegative'

                old_train = gains_by_site(
                    original[('train_jan_sep', pname, soc)],
                    profiles[pname], soc, medians[source],
                    out0, back0, policy
                )
                old_test = gains_by_site(
                    original[('holdout_oct_dec', pname, soc)],
                    profiles[pname], soc, medians[source],
                    out0, back0, policy
                )
                new_train = gains_by_site(
                    new[('train_jan_sep', pname, soc)],
                    profiles[pname], soc, medians[source],
                    out1, back1, policy
                )
                new_test = gains_by_site(
                    new[('holdout_oct_dec', pname, soc)],
                    profiles[pname], soc, medians[source],
                    out1, back1, policy
                )

                old_sel, slot_sel = exact(
                    old_valid, old_finish,
                    old_slots, old_train
                )
                ref_sel, _ = exact(
                    valid, finish, slots, new_train
                )

                old_gain = totals(old_test, old_sel)
                frozen = totals(new_test, old_sel)

                for i, sl in enumerate(slot_sel):
                    if sl >= 0 and not valid[i, sl]:
                        frozen[i] = 0

                ref_gain = totals(new_test, ref_sel)

                ob = original[
                    ('holdout_oct_dec', pname, soc)
                ]['baseline']
                nb = new[
                    ('holdout_oct_dec', pname, soc)
                ]['baseline']

                old_n = int(ob.sum())
                new_n = int(nb.sum())
                old_f = int((ob + old_gain).sum())
                fr = int((nb + frozen).sum())
                re = int((nb + ref_gain).sum())

                if not (
                    0 <= new_n <= fr <= old_f <= 3096
                    and new_n <= re <= 3096
                ):
                    raise ValueError(
                        'Feasibility monotonicity broken'
                    )

                pilot.append(dict(
                    mask_id=mid,
                    road_variant=maskrow['road_variant'],
                    site_loss_fraction=float(loss),
                    site_replicate=int(rep),
                    site_seed=int(seed),
                    ports_per_site=ports,
                    vehicle_profile=pname,
                    starting_soc=soc,
                    measured_source=source,
                    reserve_policy=policy,
                    holdout_pairs=3096,
                    unreachable_pairs=unreachable,
                    old_nocharge_feasible=old_n,
                    new_nocharge_feasible=new_n,
                    old_charging_feasible=old_f,
                    frozen_charging_feasible=fr,
                    refitted_charging_feasible=re,
                    frozen_vs_old_pp=round(
                        100 * (fr - old_f) / 3096, 6
                    ),
                    refit_vs_old_pp=round(
                        100 * (re - old_f) / 3096, 6
                    ),
                    refit_vs_frozen_pp=round(
                        100 * (re - fr) / 3096, 6
                    ),
                    holdout_used_for_fit=0,
                    observed_outage=0
                ))

                for i, name in enumerate(names):
                    by_station.append(dict(
                        mask_id=mid,
                        site_loss_fraction=float(loss),
                        site_replicate=int(rep),
                        ports_per_site=ports,
                        vehicle_profile=pname,
                        station_name=name,
                        holdout_pairs=sum(
                            split == 'holdout'
                            for _, split in ids[name]
                        ),
                        old_feasible=int(
                            ob[i] + old_gain[i]
                        ),
                        frozen_feasible=int(
                            nb[i] + frozen[i]
                        ),
                        refitted_feasible=int(
                            nb[i] + ref_gain[i]
                        )
                    ))

        print(
            '[LIVE] Completed site mask:',
            loss, 'rep', rep,
            '| scenarios:', len(pilot),
            flush=True
        )

    if len(pilot) != 32 or len(by_station) != 3232:
        raise ValueError('Pilot output count mismatch')

    dest = T / 'stage16d_equal164_charging_checkpoints'
    dest.mkdir(exist_ok=True)

    p = dest / (mid + '_scenarios.csv')
    s = dest / (mid + '_stations.csv')
    write(p, pilot)
    write(s, by_station)

    report = dict(
        stage='0.16C-D-PILOT',
        status='EQUAL164_SINGLE_MASK_COMPUTED',
        mask_id=mid,
        directed_arcs_removed=removed,
        scenarios=len(pilot),
        station_rows=len(by_station),
        holdout_pairs=len(holdout),
        holdout_newly_unreachable=unreachable,
        holdout_detoured_gt10m=detoured,
        source_stage16cb_sha256=sha(
            T / 'stage16cb_london_equal164_closure_audit.json'
        ),
        source_stage16cc_sha256=sha(
            T / 'stage16cc_london_equal164_mission_route_audit.json'
        ),
        scenario_file=str(p.relative_to(R)),
        scenario_sha256=sha(p),
        station_file=str(s.relative_to(R)),
        station_sha256=sha(s),
        intact_charger_max_error_m=max_error,
        training_incident_routes_recomputed=False,
        observed_emergency_ev_outcomes=False,
        raw_source_modified=False,
        prior_results_modified=False,
        manuscript_modified=False
    )

    report['mask_engine_sha256'] = sha(Path(__file__))
    q = dest / (mid + '_audit.json')
    q.write_text(
        json.dumps(report, indent=2) + '\n',
        encoding='utf-8'
    )

    print('\n========== FINAL 0.16C-D PILOT ==========', flush=True)
    for k in (
        'status', 'mask_id',
        'directed_arcs_removed', 'scenarios',
        'station_rows', 'holdout_pairs',
        'holdout_newly_unreachable',
        'holdout_detoured_gt10m',
        'scenario_sha256', 'station_sha256'
    ):
        print(k.upper() + ':', report[k], flush=True)

    print(
        'BEST_REFIT_MINUS_FROZEN_PP:',
        max(v['refit_vs_frozen_pp'] for v in pilot)
    )
    print(
        'WORST_REFIT_MINUS_FROZEN_PP:',
        min(v['refit_vs_frozen_pp'] for v in pilot)
    )
    print('AUDIT_SHA256:', sha(q))
    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('FULL_33_MASKS_COMPLETED: NO')
    print('========== REPORT END ==========', flush=True)


if __name__ == '__main__':
    main()
