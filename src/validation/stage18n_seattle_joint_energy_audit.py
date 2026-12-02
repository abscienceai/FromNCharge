#!/usr/bin/env python3
"""FromNCharge Stage 0.18N.

Independent cross-file verification of Seattle 0.18M
DC arrival energy, site-loss monotonicity, and paired effects.

No real charging or post-charge mission completion asserted.
"""

import csv
import hashlib
import io
import json
import math
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

P = {
    'h': T / 'stage18h_seattle_energy_envelope_audit.json',
    'j': T / 'stage18j_seattle_disruption_design_audit.json',
    'k': T / 'stage18k_seattle_physical_road_mask_audit.json',
    'l': T / 'stage18l_seattle_road_disruption_audit.json',
    'm': T / 'stage18m_seattle_joint_topology_audit.json',
}

STATUS = {
    'h': 'SEATTLE_24_SCENARIO_TRANSFERRED_ENERGY_ENVELOPE_PILOT_AUDITED',
    'j': 'SEATTLE_DC_PROXY_AND_PAIRED_DISRUPTION_DESIGN_AUDITED',
    'k': 'SEATTLE_PHYSICAL_ROAD_MASK_DESIGN_AUDITED',
    'l': 'SEATTLE_SEVEN_PHYSICAL_ROAD_MASK_DIRECTED_ENERGY_PILOT_AUDITED',
    'm': 'SEATTLE_119_JOINT_ROAD_DC_TOPOLOGY_OPPORTUNITY_AUDITED',
}

COMPARE = T / 'stage18n_seattle_joint_paired_0_vs_90.csv'
AGGREGATE = T / 'stage18n_seattle_joint_site_loss_descriptive.csv'
AUDIT = T / 'stage18n_seattle_joint_energy_independent_audit.json'


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda: f.read(1048576), b''):
            h.update(b)
    return h.hexdigest()


def get_doc(p, status):
    if not p.is_file():
        raise RuntimeError('Missing audit: ' + str(p))

    obj = json.loads(p.read_text(encoding='utf-8'))

    if obj.get('status') != status:
        raise RuntimeError('Unexpected audit status: ' + str(p))

    return obj


def checked(p, expected):
    if not p.is_file() or sha(p) != expected:
        raise RuntimeError('Source SHA256 mismatch: ' + str(p))
    return p


def read_csv(p):
    with p.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def csv_bytes(rows):
    if not rows:
        raise RuntimeError('Empty CSV result')

    stream = io.StringIO(newline='')
    writer = csv.DictWriter(
        stream,
        fieldnames=list(rows[0]),
        lineterminator='\n'
    )
    writer.writeheader()
    writer.writerows(rows)

    return stream.getvalue().encode('utf-8')


def save_immutable(p, content):
    if p.exists():
        if p.read_bytes() != content:
            raise RuntimeError(
                'Refusing to overwrite different output: ' + str(p)
            )
        return 'IDENTICAL_REUSED'

    tmp = p.with_name(p.name + '.tmp')
    tmp.write_bytes(content)
    tmp.replace(p)
    return 'CREATED'


def main():
    print('========== FROMNCHARGE STAGE 0.18N ==========', flush=True)

    d = {
        key: get_doc(P[key], STATUS[key])
        for key in P
    }

    h, j, k, l, m = [d[x] for x in 'hjklm']

    lineage = [
        (m['source_18h_sha256'], sha(P['h'])),
        (m['source_18j_sha256'], sha(P['j'])),
        (m['source_18k_sha256'], sha(P['k'])),
        (m['source_18l_sha256'], sha(P['l'])),
        (l['upstream_18h_sha256'], sha(P['h'])),
        (l['upstream_18k_sha256'], sha(P['k'])),
        (k['source_18j_audit_sha256'], sha(P['j'])),
    ]

    if any(a != b for a, b in lineage):
        raise RuntimeError('Research SHA256 lineage mismatch')

    road_masks = json.loads(
        checked(
            ROOT / k['mask_file'],
            k['mask_file_sha256']
        ).read_text(encoding='utf-8')
    )['masks']

    site_masks = json.loads(
        checked(
            ROOT / j['dc_mask_json'],
            j['dc_mask_json_sha256']
        ).read_text(encoding='utf-8')
    )['masks']

    candidates = read_csv(
        checked(
            ROOT / j['eligible_dc_site_csv'],
            j['eligible_dc_site_csv_sha256']
        )
    )

    if (
        len(road_masks) != 7
        or len(site_masks) != 17
        or len(candidates) != 147
    ):
        raise RuntimeError('Frozen design dimensions changed')

    site_ids = {
        r['source_id']
        for r in candidates
    }

    if len(site_ids) != 147:
        raise RuntimeError('Duplicate qualified DC source')

    roads = {
        r['road_mask_id']: r
        for r in road_masks
    }

    sites = {
        s['mask_id']: s
        for s in site_masks
    }

    if len(roads) != 7 or len(sites) != 17:
        raise RuntimeError('Duplicate mask ID')

    alive = {}

    for mask in site_masks:
        removed = set(mask['removed_source_ids'])

        if (
            len(removed) != int(mask['removed_site_count'])
            or not removed.issubset(site_ids)
        ):
            raise RuntimeError('Invalid DC mask membership')

        alive[mask['mask_id']] = site_ids - removed

    events = read_csv(
        checked(ROOT / m['event_csv'], m['event_sha256'])
    )
    scenarios = read_csv(
        checked(ROOT / m['scenario_csv'], m['scenario_sha256'])
    )
    cells = read_csv(
        checked(ROOT / m['cell_csv'], m['cell_sha256'])
    )
    road_events = read_csv(
        checked(ROOT / l['event_csv'], l['event_sha256'])
    )
    road_scenarios = read_csv(
        checked(ROOT / l['scenario_csv'], l['scenario_sha256'])
    )

    if tuple(map(len, (
        events, scenarios, cells, road_events, road_scenarios
    ))) != (121856, 8568, 119, 7168, 504):
        raise RuntimeError('Source table dimensions changed')

    print('SOURCE_LINEAGE_AND_TABLE_DIMENSIONS: VERIFIED', flush=True)

    previous_events = {}

    for r in road_events:
        key = (r['road_mask_id'], r['incident_number'])

        if key in previous_events:
            raise RuntimeError('Duplicate road event')

        previous_events[key] = r

    # Independently recover selected station outbound legs
    # from 0.18L station-event pair table.

    chosen_outbound = {}

    selected_station = {
        key: row['adapted_optimal_station_proxy']
        for key, row in previous_events.items()
    }

    pair_path = checked(
        ROOT / l['pair_csv'],
        l['pair_sha256']
    )

    pair_count = 0

    with pair_path.open(
        encoding='utf-8-sig',
        newline=''
    ) as f:
        for p in csv.DictReader(f):
            pair_count += 1
            key = (
                p['road_mask_id'],
                p['incident_number']
            )

            if key not in selected_station:
                raise RuntimeError('Unknown road pair')

            if p['station_proxy_number'] == selected_station[key]:
                if key in chosen_outbound or not p['outbound_m']:
                    raise RuntimeError('Selected outgoing leg missing/duplicate')

                chosen_outbound[key] = float(p['outbound_m'])

    reachable_previous = sum(
        r['any_station_roundtrip_reachable'] == 'YES'
        for r in previous_events.values()
    )

    if (
        pair_count != 236544
        or len(chosen_outbound) != reachable_previous
    ):
        raise RuntimeError('Selected outbound route replay incomplete')

    print('SELECTED_OUTBOUND_18L_PAIR_CROSSCHECK: PASSED', flush=True)

    old_energy = {}

    for r in road_scenarios:
        key = (
            r['road_mask_id'],
            r['profile'],
            round(float(r['initial_soc_fraction']), 6),
            int(r['scene_dwell_minutes']),
            r['temporal_split']
        )

        if key in old_energy:
            raise RuntimeError('Duplicate old energy scenario')

        old_energy[key] = int(r['reserve_safe_adaptive'])

    # Validate every 0.18M event against 0.18L,
    # active DC masks, and independent path arithmetic.

    by_cell = defaultdict(list)
    unique = set()

    for r in events:
        road_id = r['road_mask_id']
        site_id = r['site_mask_id']
        eid = r['incident_number']

        cell_key = (road_id, site_id)
        event_key = (road_id, eid)

        if (
            road_id not in roads
            or site_id not in sites
            or event_key not in previous_events
        ):
            raise RuntimeError('Unknown road/site/event identity')

        if (road_id, site_id, eid) in unique:
            raise RuntimeError('Duplicate joint event')

        unique.add((road_id, site_id, eid))

        ref = previous_events[event_key]

        if r['temporal_split'] != ref['temporal_split']:
            raise RuntimeError('Train/holdout mismatch')

        if (
            r['adapted_station_proxy']
            != ref['adapted_optimal_station_proxy']
        ):
            raise RuntimeError('Station proxy assignment mismatch')

        if int(r['candidate_dc_sites_surviving']) != len(alive[site_id]):
            raise RuntimeError('DC survivor count mismatch')

        if (
            r['real_charger_available_observed'] != 'NO'
            or r['real_ev_mission_observed'] != 'NO'
        ):
            raise RuntimeError('Invalid observed-operation claim')

        road_ok = ref['any_station_roundtrip_reachable'] == 'YES'

        if road_ok:
            if not r['station_to_incident_m']:
                raise RuntimeError('Selected outbound leg missing')

            if abs(
                float(r['station_to_incident_m'])
                - chosen_outbound[event_key]
            ) > .0011:
                raise RuntimeError('0.18L outbound distance mismatch')

            if abs(
                float(r['direct_nocharge_roundtrip_m'])
                - float(ref['adapted_optimal_roundtrip_m'])
            ) > .0011:
                raise RuntimeError('Direct roundtrip distance mismatch')
        else:
            if (
                r['station_to_incident_m']
                or r['direct_nocharge_roundtrip_m']
            ):
                raise RuntimeError('Unreachable road with route distance')

        opportunity = r['postincident_dc_opportunity'] == 'YES'

        if r['postincident_dc_opportunity'] not in ('YES', 'NO'):
            raise RuntimeError('Invalid opportunity state')

        if opportunity and not road_ok:
            raise RuntimeError('DC opportunity without road access')

        if (
            r['dc_to_origin_station_topologically_reachable'] == 'YES'
        ) != opportunity:
            raise RuntimeError('DC return topology flag differs')

        selected_dc = r['nearest_eligible_dc_source_id']

        if opportunity:
            if selected_dc not in alive[site_id]:
                raise RuntimeError('Selected DC site is unavailable')

            a = float(r['station_to_incident_m'])
            b = float(r['incident_to_eligible_dc_m'])
            total = float(r['station_incident_dc_precharge_path_m'])

            if (
                not all(
                    math.isfinite(x) and x >= 0
                    for x in (a, b, total)
                )
                or abs(a + b - total) > .0016
            ):
                raise RuntimeError('DC precharge path arithmetic mismatch')

            if int(
                r['dc_sites_in_selected_station_strong_component']
            ) < 1:
                raise RuntimeError('DC available outside selected component')
        else:
            if (
                selected_dc
                or r['incident_to_eligible_dc_m']
                or r['station_incident_dc_precharge_path_m']
            ):
                raise RuntimeError('No DC opportunity but DC route recorded')

            total = math.inf

        by_cell[cell_key].append(
            (
                eid,
                r['temporal_split'],
                opportunity,
                total,
                r
            )
        )

    if len(unique) != 121856 or len(by_cell) != 119:
        raise RuntimeError('Joint incident matrix incomplete')

    cell_index = {}

    for r in cells:
        key = (r['road_mask_id'], r['site_mask_id'])

        if key in cell_index or key not in by_cell:
            raise RuntimeError('Invalid joint cell')

        records = by_cell[key]

        if (
            len(records) != 1024
            or len({x[0] for x in records}) != 1024
        ):
            raise RuntimeError('Incomplete incident cohort in cell')

        available = sum(x[2] for x in records)

        road_available = sum(
            x['any_station_roundtrip_reachable'] == 'YES'
            for (rid, _), x in previous_events.items()
            if rid == key[0]
        )

        if (
            available != int(r['dc_opportunity_incidents'])
            or road_available != int(r['road_reachable_incidents'])
            or int(r['remaining_dc_proxy_sites']) != len(alive[key[1]])
        ):
            raise RuntimeError('Joint cell count mismatch')

        distances = [
            float(x[4]['incident_to_eligible_dc_m'])
            for x in records
            if x[2]
        ]

        if distances:
            if abs(
                float(r['dc_arrival_distance_median_m'])
                - float(np.median(distances))
            ) > .0011:
                raise RuntimeError('Median DC distance mismatch')

            if abs(
                float(r['dc_arrival_distance_p90_m'])
                - float(np.quantile(distances, .90))
            ) > .0011:
                raise RuntimeError('P90 DC distance mismatch')
        elif (
            r['dc_arrival_distance_median_m']
            or r['dc_arrival_distance_p90_m']
        ):
            raise RuntimeError('Empty opportunity has distance')

        cell_index[key] = r

    site_zero = next(
        s for s in site_masks
        if float(s['target_loss_fraction']) == 0
    )

    site_full = next(
        s for s in site_masks
        if float(s['target_loss_fraction']) == 1
    )

    for rid in roads:
        base = cell_index[(rid, site_zero['mask_id'])]
        lost = cell_index[(rid, site_full['mask_id'])]

        if (
            int(base['dc_opportunity_incidents'])
            != int(base['road_reachable_incidents'])
        ):
            raise RuntimeError('No-loss topology control failed')

        if (
            int(lost['dc_opportunity_incidents'])
            or int(lost['remaining_dc_proxy_sites'])
        ):
            raise RuntimeError('Total-site-loss control failed')

    print('JOINT_EVENT_AND_CELL_INDEPENDENT_AUDIT: PASSED', flush=True)
    print('DC_0_AND_100_PERCENT_CONTROLS: PASSED', flush=True)

    # Recompute all reserve-safe DC arrival counts.

    source_scenarios = {}

    for r in scenarios:
        key = (
            r['road_mask_id'],
            r['site_mask_id'],
            r['profile'],
            round(float(r['initial_soc_fraction']), 6),
            int(r['scene_dwell_minutes']),
            r['temporal_split']
        )

        if key in source_scenarios:
            raise RuntimeError('Duplicate energy scenario')

        source_scenarios[key] = r

    if len(source_scenarios) != 8568:
        raise RuntimeError('Incomplete scenario grid')

    grid = [
        (
            profile,
            round(float(soc), 6),
            int(dwell)
        )
        for profile in sorted(h['profiles'])
        for dwell in sorted(h['dwell_minutes_grid'])
        for soc in sorted(h['soc_grid'])
    ]

    if len(grid) != 24:
        raise RuntimeError('Original 24-case grid changed')

    validated = 0
    boundary_cases = 0

    for (rid, sid), records in by_cell.items():
        split_array = np.array([x[1] for x in records])

        opportunity = np.array(
            [x[2] for x in records],
            dtype=bool
        )

        distance = np.array(
            [x[3] for x in records],
            dtype=np.float64
        )

        for profile, soc, dwell in grid:
            cfg = h['profiles'][profile]

            capacity = float(cfg['battery_kwh'])
            traction = float(cfg['traction_kwh_per_km'])
            reserve = float(cfg['reserve_soc_fraction'])
            auxiliary = float(cfg['scene_aux_kw']) * dwell / 60.0

            remaining_margin = (
                capacity * (soc - reserve)
                - distance * traction / 1000.0
                - auxiliary
            )

            for split in ('all', 'train', 'holdout'):
                selected = (
                    np.ones(1024, dtype=bool)
                    if split == 'all'
                    else split_array == split
                )

                key = (rid, sid, profile, soc, dwell, split)

                if key not in source_scenarios:
                    raise RuntimeError('Energy scenario missing')

                ref = source_scenarios[key]

                eligible = selected & opportunity

                # Source distances are rounded to 0.001 m.
                # Allow a narrow numerical boundary guard.
                certain_safe = (
                    eligible & (remaining_margin > .00001)
                )

                possible_safe = (
                    eligible & (remaining_margin >= -.00001)
                )

                uncertain = (
                    eligible & (np.abs(remaining_margin) <= .00001)
                )

                actual = int(
                    ref['dc_arrival_reserve_safe_events']
                )

                if not (
                    int(certain_safe.sum())
                    <= actual
                    <= int(possible_safe.sum())
                ):
                    raise RuntimeError(
                        'Independent energy count mismatch: '
                        + repr(key)
                    )

                boundary_cases += int(uncertain.sum())

                if (
                    int(ref['dc_opportunity_reachable_events'])
                    != int(eligible.sum())
                    or int(ref['events']) != int(selected.sum())
                    or int(ref['available_dc_proxy_sites'])
                    != len(alive[sid])
                ):
                    raise RuntimeError('Scenario cohort count mismatch')

                old_key = (
                    rid,
                    profile,
                    soc,
                    dwell,
                    split
                )

                if (
                    int(ref['direct_nocharge_reserve_safe_events'])
                    != old_energy[old_key]
                ):
                    raise RuntimeError('0.18L no-charge control mismatch')

                if ref['charging_completion_or_charge_time_modelled'] != 'NO':
                    raise RuntimeError('Charging completion incorrectly claimed')

                validated += 1

    if validated != 8568:
        raise RuntimeError('Energy audit did not cover all scenarios')

    print('INDEPENDENT_8568_ENERGY_AND_SPLIT_RECONCILIATIONS: PASSED',
          flush=True)
    print('NEAR_RESERVE_THRESHOLD_ROUNDED_COMPARISONS:',
          boundary_cases, flush=True)

    # Compare the same incidents at 0% versus 90% DC loss.
    focus = [
        ('scenario_M', .20, 90),
        ('scenario_H', .25, 90)
    ]

    paired = []

    for road in road_masks:
        rid = road['road_mask_id']

        zero_events = {
            x[0]: x
            for x in by_cell[(rid, site_zero['mask_id'])]
        }

        for rep in range(3):
            chain = [site_zero] + sorted(
                [
                    s for s in site_masks
                    if int(s['replicate']) == rep
                    and 0 < float(s['target_loss_fraction']) < 1
                ],
                key=lambda x: float(x['target_loss_fraction'])
            ) + [site_full]

            if len(chain) != 7:
                raise RuntimeError('Incomplete nested DC mask sequence')

            previous = {
                eid: (True, -math.inf, math.inf)
                for eid in zero_events
            }

            for sm in chain:
                sid = sm['mask_id']

                current = {
                    x[0]: x
                    for x in by_cell[(rid, sid)]
                }

                for eid, x in current.items():
                    was_available, old_dist, old_count = previous[eid]

                    if x[2] and not was_available:
                        raise RuntimeError('DC loss restored connectivity')

                    if x[2] and x[3] + .002 < old_dist:
                        raise RuntimeError('DC loss shortened nearest route')

                    n_scc = int(
                        x[4]['dc_sites_in_selected_station_strong_component']
                    )

                    if n_scc > old_count:
                        raise RuntimeError('DC loss increased SCC source count')

                    previous[eid] = (x[2], x[3], n_scc)

            ninety = next(
                s for s in chain
                if math.isclose(
                    float(s['target_loss_fraction']),
                    .90
                )
            )

            sid90 = ninety['mask_id']

            ninety_events = {
                x[0]: x
                for x in by_cell[(rid, sid90)]
            }

            extra_distances = [
                ninety_events[eid][3] - zero_events[eid][3]
                for eid in zero_events
                if zero_events[eid][2] and ninety_events[eid][2]
            ]

            if any(v < -.002 for v in extra_distances):
                raise RuntimeError('Paired DC distance improvement invalid')

            for profile, soc, dwell in focus:
                base_key = (
                    rid,
                    site_zero['mask_id'],
                    profile,
                    soc,
                    dwell
                )

                loss_key = (
                    rid,
                    sid90,
                    profile,
                    soc,
                    dwell
                )

                def safe(key, split):
                    return int(
                        source_scenarios[
                            (*key, split)
                        ]['dc_arrival_reserve_safe_events']
                    )

                safe0 = safe(base_key, 'all')
                safe90 = safe(loss_key, 'all')

                train0 = safe(base_key, 'train')
                train90 = safe(loss_key, 'train')
                hold0 = safe(base_key, 'holdout')
                hold90 = safe(loss_key, 'holdout')

                if (
                    safe90 > safe0
                    or train0 + hold0 != safe0
                    or train90 + hold90 != safe90
                ):
                    raise RuntimeError('Paired reserve reconciliation failed')

                paired.append({
                    'road_mask_id': rid,
                    'road_loss_fraction':
                        road['target_physical_segment_loss_fraction'],
                    'site_replicate': rep,
                    'site_0_mask_id': site_zero['mask_id'],
                    'site_90_mask_id': sid90,
                    'profile': profile,
                    'initial_soc_fraction': f'{soc:.2f}',
                    'scene_dwell_minutes': dwell,
                    'events': 1024,
                    'topological_opportunity_at_0':
                        sum(x[2] for x in zero_events.values()),
                    'topological_opportunity_at_90':
                        sum(x[2] for x in ninety_events.values()),
                    'reserve_safe_at_0': safe0,
                    'reserve_safe_at_90': safe90,
                    'reserve_safe_lost_due_to_site_loss':
                        safe0 - safe90,
                    'reserve_safe_lost_train':
                        train0 - train90,
                    'reserve_safe_lost_holdout':
                        hold0 - hold90,
                    'paired_dc_distance_increase_median_m':
                        f'{np.median(extra_distances):.3f}'
                        if extra_distances else '',
                    'paired_dc_distance_increase_p90_m':
                        f'{np.quantile(extra_distances, .9):.3f}'
                        if extra_distances else '',
                    'fixed_pilot_not_population_ci': 'YES',
                    'observed_emergency_ev_charging': 'NO'
                })

    if len(paired) != 42:
        raise RuntimeError('Expected 42 paired 0%-90% rows')

    print(
        'NESTED_SITE_LOSS_DISTANCE_AND_TOPOLOGY_MONOTONICITY: PASSED',
        flush=True
    )

    # Print focal outcomes for every road mask.

    for road in road_masks:
        rid = road['road_mask_id']

        for profile, soc, dwell in focus:
            current = [
                r for r in paired
                if r['road_mask_id'] == rid
                and r['profile'] == profile
            ]

            print(
                'FOCUS_PAIRED:',
                rid,
                profile,
                'SOC:', soc,
                'DWELL_MIN:', dwell,
                'SAFE_DC0:', current[0]['reserve_safe_at_0'],
                'SAFE_DC90_REPS:',
                [r['reserve_safe_at_90'] for r in current],
                'MEDIAN_EXTRA_DC_M_REPS:',
                [
                    r['paired_dc_distance_increase_median_m']
                    for r in current
                ],
                flush=True
            )

    descriptive = []

    for road in road_masks:
        rid = road['road_mask_id']

        for loss in sorted({
            float(s['target_loss_fraction'])
            for s in site_masks
        }):
            group = [
                s for s in site_masks
                if float(s['target_loss_fraction']) == loss
            ]

            for profile, soc, dwell in focus:
                values = [
                    int(
                        source_scenarios[
                            (
                                rid,
                                s['mask_id'],
                                profile,
                                soc,
                                dwell,
                                'all'
                            )
                        ]['dc_arrival_reserve_safe_events']
                    )
                    for s in group
                ]

                opportunities = [
                    int(
                        cell_index[
                            (rid, s['mask_id'])
                        ]['dc_opportunity_incidents']
                    )
                    for s in group
                ]

                descriptive.append({
                    'road_mask_id': rid,
                    'physical_road_loss_fraction':
                        road['target_physical_segment_loss_fraction'],
                    'dc_loss_fraction': loss,
                    'dc_mask_replicates': len(group),
                    'profile': profile,
                    'starting_soc_fraction': f'{soc:.2f}',
                    'dwell_minutes': dwell,
                    'topology_opportunities_min': min(opportunities),
                    'topology_opportunities_max': max(opportunities),
                    'reserve_safe_arrival_min': min(values),
                    'reserve_safe_arrival_max': max(values),
                    'reserve_safe_arrival_mean_over_fixed_masks':
                        f'{np.mean(values):.3f}',
                    'replicate_range_not_ci': 'YES'
                })

    if len(descriptive) != 98:
        raise RuntimeError('Descriptive grouping dimensions changed')

    paired_status = save_immutable(
        COMPARE,
        csv_bytes(paired)
    )

    descriptive_status = save_immutable(
        AGGREGATE,
        csv_bytes(descriptive)
    )

    report = {
        'stage': '0.18N',
        'status':
            'SEATTLE_119_JOINT_CELL_ARRIVAL_RESERVE_EFFECTS_INDEPENDENTLY_AUDITED',
        'upstream_18m_audit_sha256': sha(P['m']),
        'upstream_18l_audit_sha256': sha(P['l']),
        'upstream_18h_audit_sha256': sha(P['h']),
        'event_rows_validated': len(events),
        'scenario_split_rows_validated': validated,
        'joint_cells_validated': len(cells),
        'near_threshold_rounded_comparisons': boundary_cases,
        'paired_0_vs_90_focus_rows': len(paired),
        'descriptive_loss_rows': len(descriptive),
        'dc_zero_percent_reference_mask_id': site_zero['mask_id'],
        'dc_full_loss_mask_id': site_full['mask_id'],
        'paired_focus_csv': str(COMPARE.relative_to(ROOT)),
        'paired_focus_sha256': sha(COMPARE),
        'descriptive_site_loss_csv':
            str(AGGREGATE.relative_to(ROOT)),
        'descriptive_site_loss_sha256': sha(AGGREGATE),
        'scientific_constraints': {
            'outcome':
                'Battery reserve at arrival to an eligible AFDC DC proxy',
            'charging_energy_delivered_modelled': False,
            'postcharge_mission_completion_modelled': False,
            'fixed_pilot_not_citywide_population': True,
            'mask_replicates_not_independent_events': True,
            'topological_charger_opportunity_not_live_availability':
                True,
            'source_route_distances_rounded_to_0_001_m': True,
            'near_threshold_independent_check_guard_kwh': 0.00001,
            'raw_sources_modified': False,
            'prior_results_modified': False,
            'manuscript_modified': False
        }
    }

    audit_status = save_immutable(
        AUDIT,
        (
            json.dumps(
                report,
                ensure_ascii=False,
                indent=2,
                sort_keys=True
            ) + '\n'
        ).encode('utf-8')
    )

    print('\n========== FINAL 0.18N ==========', flush=True)
    print('STATUS:', report['status'])
    print('VALIDATED_JOINT_EVENTS:', len(events))
    print('VALIDATED_SCENARIO_SPLITS:', validated)
    print('PAIRED_FOCUS_ROWS:', len(paired))
    print('SITE_LOSS_DESCRIPTIVE_ROWS:', len(descriptive))
    print('NEAR_THRESHOLD_ROUNDING_GUARD_CASES:', boundary_cases)
    print('PAIRED_CSV_STATUS:', paired_status)
    print('DESCRIPTIVE_CSV_STATUS:', descriptive_status)
    print('AUDIT_STATUS:', audit_status)
    print('PAIRED_CSV_SHA256:', sha(COMPARE))
    print('DESCRIPTIVE_CSV_SHA256:', sha(AGGREGATE))
    print('AUDIT_SHA256:', sha(AUDIT))
    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('CHARGING_COMPLETION_MODELLED: NO')
    print('========== REPORT END ==========', flush=True)


if __name__ == '__main__':
    main()
