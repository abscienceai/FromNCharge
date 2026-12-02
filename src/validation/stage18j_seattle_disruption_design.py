#!/usr/bin/env python3
"""FromNCharge 0.18J — Seattle DC proxy and disruption design.

Creates deterministic, nested DC site-loss masks from verified
snapshot candidates. Road-mask rates are documented but NOT
constructed or simulated in this stage.

No live charger availability, observed EV operations,
actual road failures or synthetic incidents are asserted.
"""
import csv
import hashlib
import io
import json
import math
import random
import sqlite3
from collections import Counter
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
TAB = ROOT / 'results/tables'

B = TAB / 'stage18b_seattle_berlin_semantic_gate.json'
C = TAB / 'stage18c_seattle_berlin_cohort_audit.json'
D = TAB / 'stage18d_seattle_berlin_reference_audit.json'
E = TAB / 'stage18e_seattle_spatial_gate_audit.json'
F = TAB / 'stage18f_seattle_road_semantics_audit.json'
G = TAB / 'stage18g_seattle_directed_roundtrip_audit.json'
H = TAB / 'stage18h_seattle_energy_envelope_audit.json'
I = TAB / 'stage18i_seattle_paired_mechanism_audit.json'

SF = TAB / 'stage17t_sf_joint_road_site_loss_audit.json'

ROAD_DB = ROOT / 'data/processed/roads/seattle/seattle_roads.sqlite3'
CHARGER_CSV = TAB / 'seattle_charging_road_snap.csv'
AFDC_JSON = ROOT / 'data/raw/charging/seattle/afdc_station_snapshot.json'

ELIGIBLE_OUT = TAB / 'stage18j_seattle_dc_proxy_candidates.csv'
MASK_OUT = TAB / 'stage18j_seattle_dc_site_masks.json'
AUDIT_OUT = TAB / 'stage18j_seattle_disruption_design_audit.json'

SITE_LOSSES = (0.0, 0.10, 0.25, 0.50, 0.75, 0.90, 1.0)
ROAD_LOSSES = (0.0, 0.001, 0.005)
SEED = 20261109


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as stream:
        for block in iter(lambda: stream.read(1048576), b''):
            h.update(block)
    return h.hexdigest()


def read_audit(p, expected):
    if not p.is_file():
        raise RuntimeError('Missing audit: ' + str(p))
    data = json.loads(p.read_text(encoding='utf-8'))
    if data.get('status') != expected:
        raise RuntimeError('Audit status mismatch: ' + str(p))
    return data


def read_checked_csv(p, expected_hash):
    if not p.is_file() or sha(p) != expected_hash:
        raise RuntimeError('Source CSV hash mismatch: ' + str(p))
    with p.open(newline='', encoding='utf-8-sig') as stream:
        return list(csv.DictReader(stream))


def encoded_json(data):
    return (
        json.dumps(
            data,
            indent=2,
            ensure_ascii=False,
            sort_keys=True
        ) + '\n'
    ).encode('utf-8')


def encoded_csv(rows):
    if not rows:
        raise RuntimeError('Cannot write an empty CSV')
    text = io.StringIO(newline='')
    writer = csv.DictWriter(
        text,
        fieldnames=list(rows[0]),
        lineterminator='\n'
    )
    writer.writeheader()
    writer.writerows(rows)
    return text.getvalue().encode('utf-8')


def save_immutable(p, payload):
    if p.exists():
        if p.read_bytes() != payload:
            raise RuntimeError(
                'Existing file differs, refusing to overwrite: '
                + str(p)
            )
        return 'IDENTICAL_REUSED'

    temp = p.with_name(p.name + '.tmp')
    temp.write_bytes(payload)
    temp.replace(p)
    return 'CREATED'


def verify_lineage():
    b = read_audit(
        B, 'SEATTLE_BERLIN_SEMANTIC_GATE_COMPLETED'
    )
    c = read_audit(
        C, 'SEATTLE_CANDIDATE_COHORT_BERLIN_AGGREGATES_AUDITED'
    )
    d = read_audit(
        D, 'STATION_REFERENCE_AND_BERLIN_BASELINE_AUDITED'
    )
    e = read_audit(
        E, 'SEATTLE_STATION_ORIGIN_AND_SPATIAL_PILOT_AUDITED'
    )
    f = read_audit(
        F, 'SEATTLE_DIRECTED_ROAD_SEMANTICS_PREFLIGHT_AUDITED'
    )
    g = read_audit(
        G, 'SEATTLE_33_STATION_1024_INCIDENT_DIRECTED_ROUNDTRIP_PILOT_AUDITED'
    )
    h = read_audit(
        H, 'SEATTLE_24_SCENARIO_TRANSFERRED_ENERGY_ENVELOPE_PILOT_AUDITED'
    )
    i = read_audit(
        I, 'SEATTLE_PAIRED_ASSIGNMENT_CONTINUOUS_SOC_THRESHOLDS_AUDITED'
    )
    sf = read_audit(
        SF, 'SF_PAIRED_RANDOM_ROAD_SEGMENT_AND_DC_SITE_LOSS_AUDITED'
    )

    checks = [
        (c['upstream_18b_report_sha256'], sha(B)),
        (d['upstream_18c_sha256'], sha(C)),
        (e['upstream_18d_sha256'], sha(D)),
        (f['upstream_18e_sha256'], sha(E)),
        (g['upstream_18f_sha256'], sha(F)),
        (h['source_18g_audit_sha256'], sha(G)),
        (i['upstream_18h_audit_sha256'], sha(H)),
        (i['upstream_18g_audit_sha256'], sha(G)),
        (
            b['infrastructure']['seattle']['charging_snap_sha256'],
            sha(CHARGER_CSV)
        ),
        (f['source_road_db_sha256'], sha(ROAD_DB))
    ]

    if not all(left == right for left, right in checks):
        raise RuntimeError('Source lineage SHA256 mismatch')

    if (
        int(g['candidate_station_count']) != 33
        or int(g['real_incident_pilot_count']) != 1024
        or int(h['scenario_count']) != 24
        or int(i['continuous_threshold_rows']) != 4096
        or int(i['distinct_incidents_with_reserve_gain_in_any_grid_scenario']) != 37
    ):
        raise RuntimeError('Seattle research cohort changed')

    read_checked_csv(
        ROOT / i['threshold_event_csv'],
        i['threshold_event_sha256']
    )

    sf_rows = read_checked_csv(
        ROOT / sf['summary_csv'],
        sf['summary_sha256']
    )

    if (
        len(sf_rows) != 119
        or int(sf['road_mask_count']) != 7
        or int(sf['site_mask_count']) != 17
    ):
        raise RuntimeError('San Francisco comparator design changed')

    sf_road_levels = {
        round(float(r['road_loss_fraction']), 5)
        for r in sf_rows
    }

    sf_site_levels = {
        round(float(r['site_loss_fraction']), 5)
        for r in sf_rows
    }

    if (
        sf_road_levels != set(ROAD_LOSSES)
        or sf_site_levels != set(SITE_LOSSES)
    ):
        raise RuntimeError('SF comparator grid changed')

    print('SOURCE_LINEAGE_18B_TO_18I: VERIFIED', flush=True)
    print('SF_17T_DESIGN_LEVELS: VERIFIED', flush=True)

    return b, g, h, i, sf


def charger_inventory(b):
    if not AFDC_JSON.is_file():
        raise RuntimeError('Seattle AFDC source snapshot missing')

    expected_rows = int(
        b['infrastructure']['seattle']
        ['charging_counts']['rows']
    )

    if expected_rows != 1814:
        raise RuntimeError('Seattle charger source row count changed')

    raw = read_checked_csv(
        CHARGER_CSV,
        b['infrastructure']['seattle']['charging_snap_sha256']
    )

    if len(raw) != expected_rows:
        raise RuntimeError('Charger row count differs')

    identifiers = set()
    reasons = Counter()
    accepted = []

    for r in raw:
        source_id = r['source_id'].strip()

        if not source_id:
            raise RuntimeError('Blank charging source ID')

        if source_id in identifiers:
            raise RuntimeError(
                'Repeated charging source ID: ' + source_id
            )

        identifiers.add(source_id)

        flags = []

        if r['source_type'] != 'AFDC station':
            flags.append('SOURCE_TYPE')

        if r['access_code'].strip().lower() != 'public':
            flags.append('NOT_PUBLIC_IN_SNAPSHOT')

        if r['analysis_access_candidate'].strip() != '1':
            flags.append('NOT_ANALYSIS_ACCESS_CANDIDATE')

        if r['source_status'].strip().upper() != 'E':
            flags.append('NOT_SNAPSHOT_E_STATUS')

        try:
            dc_ports = float(r['dc_ports'])
            if not math.isfinite(dc_ports) or dc_ports <= 0:
                flags.append('NO_POSITIVE_DC_PORT')
        except (ValueError, TypeError):
            dc_ports = 0.0
            flags.append('NO_POSITIVE_DC_PORT')

        try:
            distance = float(r['straight_line_snap_m'])
            if not math.isfinite(distance) or distance > 150 or distance < 0:
                flags.append('SNAP_OVER_150M_OR_INVALID')
        except (ValueError, TypeError):
            distance = None
            flags.append('SNAP_OVER_150M_OR_INVALID')

        if r['snap_quality'] != 'LE_150M':
            flags.append('SNAP_QUALITY_NOT_LE150M')

        try:
            lat = float(r['latitude'])
            lon = float(r['longitude'])
            if not (
                math.isfinite(lat) and math.isfinite(lon)
                and 47.3 <= lat <= 47.9
                and -122.65 <= lon <= -122.0
            ):
                flags.append('OUTSIDE_DIAGNOSTIC_REGION')
        except (ValueError, TypeError):
            flags.append('INVALID_COORDINATES')

        try:
            node = int(r['nearest_osm_node_id'])
            if node <= 0:
                raise ValueError()
        except (ValueError, TypeError):
            node = None
            flags.append('INVALID_ROAD_NODE')

        for flag in set(flags):
            reasons[flag] += 1

        if flags:
            continue

        accepted.append({
            'source_id': source_id,
            'source_type': 'AFDC station',
            'access_code_snapshot': r['access_code'],
            'snapshot_status': r['source_status'],
            'latitude': r['latitude'],
            'longitude': r['longitude'],
            'reported_dc_ports': r['dc_ports'],
            'nearest_osm_node_id': str(node),
            'snap_distance_m': f'{distance:.3f}',
            'snap_quality': r['snap_quality'],
            'actual_live_availability_verified': 'NO',
            'emergency_vehicle_connector_verified': 'NO',
            'emergency_vehicle_access_verified': 'NO'
        })

    if not accepted:
        raise RuntimeError('No qualified DC proxy candidates')

    conn = sqlite3.connect(
        ROAD_DB.as_uri() + '?mode=ro',
        uri=True,
        timeout=20
    )
    conn.execute('PRAGMA query_only=ON')

    try:
        missing_nodes = []

        for record in accepted:
            found = conn.execute(
                'SELECT 1 FROM road_nodes WHERE osm_id = ?',
                (int(record['nearest_osm_node_id']),)
            ).fetchone()

            if found is None:
                missing_nodes.append(record['source_id'])

        if missing_nodes:
            raise RuntimeError(
                'Qualified DC source road node missing: '
                + repr(missing_nodes[:10])
            )
    finally:
        conn.close()

    accepted.sort(key=lambda r: r['source_id'])

    print('SEATTLE_AFDC_SNAPSHOT_ROWS:', len(raw))
    print('SEATTLE_UNIQUE_SOURCE_IDS:', len(identifiers))
    print(
        'QUALIFIED_DC_PROXY_SITES:',
        len(accepted),
        flush=True
    )
    print(
        'REJECTION_DIAGNOSTICS:',
        dict(reasons),
        flush=True
    )
    print(
        'LIVE_CHARGER_OPERATIONAL_STATUS_VERIFIED: NO'
    )

    return accepted, reasons


def site_masks(accepted):
    ids = [x['source_id'] for x in accepted]
    n = len(ids)

    ordered_by_replicate = {}

    for replicate in range(3):
        ordered = list(ids)
        rng = random.Random(SEED + replicate)
        rng.shuffle(ordered)
        ordered_by_replicate[replicate] = ordered

    masks = []
    seen_ids = set()

    for fraction in SITE_LOSSES:
        reps = (
            (0,)
            if fraction in (0.0, 1.0)
            else (0, 1, 2)
        )

        for rep in reps:
            mask_id = (
                f'L{int(round(fraction*100)):03d}_R{rep:02d}'
            )

            if mask_id in seen_ids:
                raise RuntimeError('Duplicate DC site mask ID')

            seen_ids.add(mask_id)

            count = math.floor(fraction*n + 0.5)

            removed = sorted(
                ordered_by_replicate[rep][:count]
            )

            if len(removed) != len(set(removed)):
                raise RuntimeError('Duplicate removed source')

            signature = hashlib.sha256(
                '\n'.join(removed).encode('utf-8')
            ).hexdigest()

            masks.append({
                'mask_id': mask_id,
                'target_loss_fraction': fraction,
                'replicate': rep,
                'seed': SEED + rep,
                'qualified_site_count': n,
                'removed_site_count': count,
                'surviving_site_count': n - count,
                'realized_loss_fraction': count / n,
                'removed_source_ids': removed,
                'removed_source_ids_sha256': signature,
                'observed_real_world_outage': False
            })

    if len(masks) != 17:
        raise RuntimeError('Unexpected site mask count')

    if masks[0]['removed_site_count'] != 0:
        raise RuntimeError('No-loss control invalid')

    if masks[-1]['removed_site_count'] != n:
        raise RuntimeError('Total-loss control invalid')

    for replicate in range(3):
        previous = set()

        for mask in masks:
            if mask['replicate'] != replicate:
                continue

            selected = set(mask['removed_source_ids'])

            if not previous.issubset(selected):
                raise RuntimeError(
                    'Nested source-loss masks not monotone'
                )

            previous = selected

    print('DETERMINISTIC_SITE_LOSS_MASKS:', len(masks))
    print(
        'MASK_LEVEL_COUNTS:',
        dict(Counter(
            str(m['target_loss_fraction'])
            for m in masks
        ))
    )
    print('NESTED_MASK_MONOTONICITY: PASSED')

    return masks


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18J ==========',
        flush=True
    )

    b, g, h, i, sf = verify_lineage()

    eligible, rejected = charger_inventory(b)
    masks = site_masks(eligible)

    eligible_status = save_immutable(
        ELIGIBLE_OUT,
        encoded_csv(eligible)
    )

    mask_file = {
        'stage': '0.18J',
        'status': 'SEATTLE_DETERMINISTIC_DC_SITE_MASKS_PREPARED',
        'site_count': len(eligible),
        'seed_base': SEED,
        'source_csv_sha256': sha(CHARGER_CSV),
        'site_loss_levels': list(SITE_LOSSES),
        'nested_within_replicate': True,
        'site_is_source_id_not_individual_port': True,
        'masks': masks,
        'observed_outages': False
    }

    mask_status = save_immutable(
        MASK_OUT,
        encoded_json(mask_file)
    )

    road_plan = [
        {
            'loss_fraction': fraction,
            'replicates': (
                1 if fraction == 0 else 3
            )
        }
        for fraction in ROAD_LOSSES
    ]

    report = {
        'stage': '0.18J',
        'status': 'SEATTLE_DC_PROXY_AND_PAIRED_DISRUPTION_DESIGN_AUDITED',
        'upstream_18b_sha256': sha(B),
        'upstream_18i_sha256': sha(I),
        'sf_17t_comparator_sha256': sha(SF),
        'seattle_road_graph_sha256':
            g['source_road_graph_sha256'],
        'afdc_raw_snapshot_sha256': sha(AFDC_JSON),
        'seattle_charging_snap_sha256': sha(CHARGER_CSV),
        'source_charger_rows':
            int(b['infrastructure']['seattle']
                ['charging_counts']['rows']),
        'eligible_dc_proxy_sites': len(eligible),
        'source_rejection_diagnostics': dict(rejected),
        'eligible_dc_site_csv':
            str(ELIGIBLE_OUT.relative_to(ROOT)),
        'eligible_dc_site_csv_sha256': sha(ELIGIBLE_OUT),
        'dc_mask_json': str(MASK_OUT.relative_to(ROOT)),
        'dc_mask_json_sha256': sha(MASK_OUT),
        'dc_site_loss_mask_count': len(masks),
        'road_mask_planned_count': 7,
        'road_mask_levels_and_replicates': road_plan,
        'road_masks_generated_here': False,
        'planned_joint_scenario_cells':
            7 * len(masks),
        'modelled_pilot_incidents':
            int(g['real_incident_pilot_count']),
        'energy_profiles_from_18h':
            list(h['profiles']),
        'scientific_constraints': {
            'proxy_status': (
                'Public AFDC metadata with positive DC ports, '
                'snapshot E status and <=150m graph snap'
            ),
            'observed_live_availability': False,
            'vehicle_charger_compatibility_verified': False,
            'observed_2025_departure_origins': False,
            'road_masks_must_remove_both_directions_of_same_physical_segment':
                True,
            'site_masks_fixed_before_experiment': True,
            'road_masks_fixed_before_experiment': False,
            'mask_replications_not_independent_incidents':
                True,
            'site_loss_units_are_sites_not_ports':
                True,
            'road_closure_simulation_completed': False,
            'charger_detour_simulation_completed': False,
            'raw_data_modified': False,
            'prior_results_modified': False,
            'manuscript_modified': False
        }
    }

    audit_status = save_immutable(
        AUDIT_OUT,
        encoded_json(report)
    )

    print(
        '\n========== FINAL 0.18J ==========',
        flush=True
    )
    print('STATUS:', report['status'])
    print(
        'QUALIFIED_DC_PROXY_SITES:',
        report['eligible_dc_proxy_sites']
    )
    print(
        'DC_SITE_MASKS:',
        report['dc_site_loss_mask_count']
    )
    print(
        'ROAD_MASKS_PLANNED:',
        report['road_mask_planned_count']
    )
    print(
        'JOINT_SCENARIO_CELLS_PLANNED:',
        report['planned_joint_scenario_cells']
    )
    print('ELIGIBLE_CSV_STATUS:', eligible_status)
    print('MASK_JSON_STATUS:', mask_status)
    print('AUDIT_STATUS:', audit_status)
    print('ELIGIBLE_CSV_SHA256:', sha(ELIGIBLE_OUT))
    print('MASK_JSON_SHA256:', sha(MASK_OUT))
    print('AUDIT_SHA256:', sha(AUDIT_OUT))
    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('ROAD_SIMULATION_PERFORMED: NO')
    print('CHARGER_DETOUR_SIMULATION_PERFORMED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
