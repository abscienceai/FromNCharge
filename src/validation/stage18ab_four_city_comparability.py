#!/usr/bin/env python3
"""FromNCharge 0.18AB: evidence-grounded four-city comparability gate.

Only validated existing CSVs and audits. Not a new city simulation.
Never pool unlike event cohorts or graph-node outcomes.
"""
import csv
import hashlib
import io
import json
import os
from pathlib import Path

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
OUT = T / 'stage18ab_four_city_comparability_matrix.csv'
AUD = T / 'stage18ab_four_city_comparability_audit.json'

AUDITS = {
    'sf_s': (
        'stage17s_sf_dc_site_loss_sensitivity_audit.json',
        'SF_RANDOM_DC_SITE_LOSS_ALTERNATIVE_REROUTING_AUDITED'
    ),
    'sf_t': (
        'stage17t_sf_joint_road_site_loss_audit.json',
        'SF_PAIRED_RANDOM_ROAD_SEGMENT_AND_DC_SITE_LOSS_AUDITED'
    ),
    'sea_r': (
        'stage18r_seattle_measured_window_completion_audit.json',
        'SEATTLE_EPFL_SESSION_WEIGHTED_15MIN_STOP_AND_DIRECTED_RETURN_AUDITED'
    ),
    'sea_s': (
        'stage18s_seattle_measured_completion_independent_audit.json',
        'SEATTLE_8568_EPFL_MEASURED_RETURN_AND_CHARGE_ESSENTIAL_GAINS_INDEPENDENTLY_AUDITED'
    ),
    'lon_d': (
        'stage16d_london_equal164_charge_mission_audit.json',
        'EQUAL164_CHARGING_MISSION_SENSITIVITY_COMPLETED'
    ),
    'lon_v': (
        'stage18v2_london_actual_schema_reconciliation_audit.json',
        'LONDON_1056_REAL_SCHEMA_SCENARIOS_106656_STATIONS_RECONCILED'
    ),
    'ber_x': (
        'stage18x_berlin_fast_registry_site_loss_audit.json',
        'BERLIN_17_REGISTERED_FAST_SITE_LOSS_DIRECTED_ACCESS_SCENARIOS_AUDITED'
    ),
    'ber_y': (
        'stage18y_berlin_joint_road_registry_loss_pilot_audit.json',
        'BERLIN_35_PAIRED_ROAD_ENDPOINT_AND_FAST_REGISTRY_SITE_MASKS_AUDITED'
    ),
    'ber_z': (
        'stage18z_berlin_joint_independent_audit.json',
        'BERLIN_35_CSV_JOINT_CELLS_AND_18_INTERACTION_CONTRASTS_RECONCILED'
    ),
    'ber_aa': (
        'stage18aa_berlin_independent_graph_replay_audit.json',
        'BERLIN_35_BFS_REACHABILITY_AND_4_HEAP_DISTANCE_CASES_INDEPENDENTLY_REPLAYED'
    ),
}

def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()

def require(test, message):
    if not test:
        raise RuntimeError(message)

def checked_csv(doc, filekey, hashkey, expected, fields):
    require(
        filekey in doc and hashkey in doc,
        'Audit source fields absent: '
        + filekey + '/' + hashkey
        + '; keys=' + repr(sorted(doc))
    )

    p = (R / doc[filekey]).resolve()

    require(
        p.is_relative_to(R.resolve()) and p.is_file(),
        'Invalid/missing source path: ' + str(p)
    )

    require(
        sha(p) == doc[hashkey],
        'CSV fingerprint mismatch: ' + str(p)
    )

    with p.open(newline='', encoding='utf-8-sig') as source:
        rd = csv.DictReader(source)
        cols = rd.fieldnames or []

        require(
            len(cols) == len(set(cols))
            and set(fields) <= set(cols),
            'CSV schema unexpected: '
            + p.name + ', columns=' + repr(cols)
        )

        count = 0
        for row in rd:
            count += 1
            require(
                None not in row and None not in row.values(),
                'Invalid CSV row: '
                + p.name + ', row=' + str(count)
            )

    require(
        count == expected,
        'CSV row count differs: '
        + p.name + ': '
        + str(count) + ' vs ' + str(expected)
    )

    print(
        'SOURCE_CSV_VERIFIED:',
        p.relative_to(R),
        'ROWS:', count,
        flush=True
    )

    return {
        'path': str(p.relative_to(R)),
        'sha256': sha(p),
        'rows': count,
        'columns': cols
    }

def immutable(path, payload):
    if path.exists():
        require(
            path.read_bytes() == payload,
            'Immutable output conflict: ' + str(path)
        )
        return 'IDENTICAL_REUSED'

    temp = path.with_name(path.name + '.tmp')
    temp.write_bytes(payload)
    os.replace(temp, path)
    return 'CREATED'

def main():
    print(
        '========== FROMNCHARGE STAGE 0.18AB ==========',
        flush=True
    )

    data = {}
    lineage = {}

    for key, (filename, status) in AUDITS.items():
        p = T / filename

        require(
            p.is_file(),
            'Missing audit: ' + str(p)
        )

        d = json.loads(
            p.read_text(encoding='utf-8')
        )

        require(
            d.get('status') == status,
            'Unexpected audit status: '
            + filename + ': ' + str(d.get('status'))
        )

        data[key] = d
        lineage[key] = {
            'path': str(p.relative_to(R)),
            'sha256': sha(p)
        }

        print(
            'AUDIT_STATUS_SHA256_VERIFIED:',
            key,
            flush=True
        )

    require(
        data['sea_s']['upstream_18r_audit_sha256']
        == lineage['sea_r']['sha256'],
        'Seattle 18R->18S lineage broken'
    )

    require(
        data['lon_v']['source_16d_audit_sha256']
        == lineage['lon_d']['sha256'],
        'London 16D->18V lineage broken'
    )

    require(
        data['ber_y']['source_18x_audit_sha256']
        == lineage['ber_x']['sha256'],
        'Berlin 18X->18Y lineage broken'
    )

    require(
        data['ber_z']['source_18y_audit_sha256']
        == lineage['ber_y']['sha256'],
        'Berlin 18Y->18Z lineage broken'
    )

    for key, earlier in (
        ('stage18x_audit_sha256', 'ber_x'),
        ('stage18y_audit_sha256', 'ber_y'),
        ('stage18z_audit_sha256', 'ber_z')
    ):
        require(
            data['ber_aa'][key] == lineage[earlier]['sha256'],
            'Berlin 18AA lineage broken: ' + key
        )

    dimensions = (
        ('sf_t', 'joint_scenario_count', 119),
        ('sf_t', 'event_scenario_rows', 12019),
        ('sf_t', 'stage17s_replayed_event_scenarios_exact', 1717),
        ('sea_s', 'joint_scenario_split_rows_replayed', 8568),
        ('sea_s', 'road_site_cells_replayed', 119),
        ('sea_s', 'focal_mechanism_rows', 70),
        ('lon_v', 'scenario_rows', 1056),
        ('lon_v', 'station_outcome_rows', 106656),
        ('lon_v', 'masks', 33),
        ('lon_v', 'holdout_pairs_per_scenario', 3096),
        ('ber_aa', 'bfs_cases', 35),
        ('ber_aa', 'heap_distance_cases', 4),
        ('ber_aa', 'interaction_contrasts', 18),
    )

    for key, field, value in dimensions:
        require(
            int(data[key][field]) == value,
            'Unexpected scientific denominator: '
            + key + '.' + field
        )

    files = {}

    files['sf_joint_cases'] = checked_csv(
        data['sf_t'],
        'summary_csv', 'summary_sha256',
        119, ['joint_case_id', 'reserve_safe']
    )

    files['sf_events'] = checked_csv(
        data['sf_t'],
        'event_csv', 'event_sha256',
        12019, []
    )

    files['seattle_energy_splits'] = checked_csv(
        data['sea_r'],
        'summary_csv', 'summary_sha256',
        8568, []
    )

    files['seattle_focal'] = checked_csv(
        data['sea_s'],
        'focal_csv', 'focal_csv_sha256',
        70,
        ['positive_charging_essential_incremental_p50']
    )

    files['london_scenarios'] = checked_csv(
        data['lon_d'],
        'scenario_file', 'scenario_sha256',
        1056,
        ['refit_vs_frozen_pp', 'holdout_pairs']
    )

    files['london_stations'] = checked_csv(
        data['lon_d'],
        'station_file', 'station_sha256',
        106656,
        ['old_feasible', 'frozen_feasible', 'refitted_feasible']
    )

    files['berlin_joint_cases'] = checked_csv(
        data['ber_y'],
        'result_csv', 'result_csv_sha256',
        35,
        [
            'road_mask_id', 'site_mask_id',
            'nodes_with_directional_path'
        ]
    )

    files['berlin_interactions'] = checked_csv(
        data['ber_z'],
        'source_out_csv', 'source_out_sha256',
        18, ['excess_vs_additive_nodes']
    )

    files['berlin_independent_replay'] = checked_csv(
        data['ber_aa'],
        'output_csv', 'output_sha256',
        35,
        [
            'independent_bfs_reachable',
            'heap_distances_verified'
        ]
    )

    require(
        data['lon_v']['refit_vs_frozen_sign_counts']
        == {'positive': 732, 'zero': 302, 'negative': 22},
        'London refit sign counts changed'
    )

    require(
        data['ber_aa']['interaction_positive_zero_negative']
        == [14, 4, 0],
        'Berlin interaction sign counts changed'
    )

    # No pooled rate: each city has a distinct estimand.
    matrix = [
        {
            'city': 'San Francisco',
            'stage': '0.17T',
            'unit': '101 selected energy-deficit incidents (H profile)',
            'scenario_cells': 119,
            'verified_output_rows': 12019,
            'outcome':
                'reserve-safe arrival at a DC source proxy',
            'charge_stage': 'post-incident DC access',
            'road_mask_semantics':
                'unordered road endpoint-pair proxy',
            'charger_mask_semantics':
                '274 AFDC DC source identities',
            'mission_level_proxy':
                'YES_CONDITIONAL_SELECTED_INCIDENTS',
            'cross_city_outcome_poolable': 'NO'
        },
        {
            'city': 'Seattle',
            'stage': '0.18S',
            'unit':
                '1024 selected incidents, 24 vehicle/energy settings and three EPFL quantiles',
            'scenario_cells': 119,
            'verified_output_rows': 8568,
            'outcome':
                'strict incremental completion requiring positive measured-envelope charging',
            'charge_stage':
                'post-incident DC and directed return to origin',
            'road_mask_semantics':
                'unordered road endpoint-pair proxy',
            'charger_mask_semantics':
                '147 AFDC DC source proxies',
            'mission_level_proxy':
                'YES_CONDITIONAL_SELECTED_INCIDENTS',
            'cross_city_outcome_poolable': 'NO'
        },
        {
            'city': 'London',
            'stage': '0.18V-R2',
            'unit':
                '3096 held-out station-incident pairs, repeated per scenario',
            'scenario_cells': 1056,
            'verified_output_rows': 106656,
            'outcome':
                'refitted-versus-frozen charging assignment difference in percentage points',
            'charge_stage':
                'pre-mission charging and shared-slot assignment',
            'road_mask_semantics':
                '164 directed arcs removed per closure',
            'charger_mask_semantics':
                'site availability and port-capacity assumptions',
            'mission_level_proxy':
                'YES_CONDITIONAL_HOLDOUT_PAIRS',
            'cross_city_outcome_poolable': 'NO'
        },
        {
            'city': 'Berlin',
            'stage': '0.18AA',
            'unit':
                '529618 road network nodes, not emergency incidents',
            'scenario_cells': 35,
            'verified_output_rows': 35,
            'outcome':
                'directional network reachability and nonadditive access loss',
            'charge_stage':
                'registered fast-site location proxy only',
            'road_mask_semantics':
                'unordered road endpoint-pair proxy',
            'charger_mask_semantics':
                '693 snapped fast registry sources; access flag 0',
            'mission_level_proxy':
                'NO_NETWORK_NODES_ONLY',
            'cross_city_outcome_poolable': 'NO'
        }
    ]

    s = io.StringIO(newline='')
    writer = csv.DictWriter(
        s,
        fieldnames=list(matrix[0]),
        lineterminator='\n'
    )
    writer.writeheader()
    writer.writerows(matrix)

    csv_status = immutable(
        OUT,
        s.getvalue().encode('utf-8')
    )

    report = {
        'stage': '0.18AB',
        'status':
            'FOUR_CITY_SOURCE_VERIFIED_NONPOOLABLE_OUTCOME_MATRIX_AUDITED',
        'verified_audits': lineage,
        'verified_csvs': files,
        'matrix_csv': str(OUT.relative_to(R)),
        'matrix_sha256': sha(OUT),
        'cities': 4,
        'source_csv_files': len(files),
        'shared_estimator_across_four_cities': False,
        'forbidden_comparison':
            'Do not pool SF/Seattle/London mission results with Berlin road-node reachability',
        'limitations': {
            'no_new_mission_simulations': True,
            'no_intercity_pooled_feasibility_or_success_rate': True,
            'no_inference_of_operational_chargers_or_real_EV_fleet': True,
            'berlin_no_incident_level_geography': True,
            'seattle_EPFL_modelled_battery_energy_not_field_delivery': True,
            'london_engine_execution_sha256_unverified': True,
            'sources_modified': False,
            'prior_results_modified': False,
            'manuscript_modified': False,
            'github_push_performed': False
        }
    }

    audit_status = immutable(
        AUD,
        (
            json.dumps(
                report,
                sort_keys=True,
                ensure_ascii=False,
                indent=2
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        'FOUR_CITY_DIFFERENT_ESTIMANDS_AND_DENOMINATORS: VERIFIED',
        flush=True
    )
    print(
        'COMMON_POOLED_MISSION_SUCCESS_PERCENTAGE: NOT_ALLOWED',
        flush=True
    )
    print('CITY_EVIDENCE_ROWS:', len(matrix))
    print(
        'SOURCE_CSV_FILES_SHA256_AND_ROWS_VERIFIED:',
        len(files)
    )
    print('STATUS:', report['status'])
    print(
        'MATRIX_STATUS:', csv_status,
        'SHA256:', sha(OUT)
    )
    print(
        'AUDIT_STATUS:', audit_status,
        'SHA256:', sha(AUD)
    )
    print('MANUSCRIPT_MODIFIED: NO')
    print('RAW_DATA_MODIFIED: NO')
    print('========== REPORT END =========', flush=True)

if __name__ == '__main__':
    main()
