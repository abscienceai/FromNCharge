#!/usr/bin/env python3
"""FromNCharge 0.21B: validate existing SF and Berlin experiments.

Read-only. No new simulation, no cross-city pooling.
"""
import csv
import hashlib
import io
import json
import os
from collections import Counter, defaultdict
from pathlib import Path

R = Path('/home/msoylu/alper/FromNCharge').resolve()
T = R / 'results/tables'

A21 = T / 'stage21a_sf_berlin_evidence_inventory_audit.json'
SF_A = T / 'stage17t_sf_joint_road_site_loss_audit.json'
BE_Y = T / 'stage18y_berlin_joint_road_registry_loss_pilot_audit.json'
BE_Z = T / 'stage18z_berlin_joint_independent_audit.json'
BE_AB = T / 'stage18ab_four_city_comparability_audit.json'
BE_AC = T / 'stage18ac_four_city_mechanism_readiness_audit.json'
BE_AF = T / 'stage18af_existing_sensitivity_evidence_audit.json'

SFC = T / 'stage21b_sf_joint_scenario_endpoint_audit.csv'
BEC = T / 'stage21b_berlin_joint_scenario_endpoint_audit.csv'
OUT = T / 'stage21b_sf_berlin_existing_experiment_validation_audit.json'

LOCK21 = (
    '1ff8624a48c2a94f8df8014429d9a8b9002d9cfb718a2d7a0b08b9208a007bb2'
)
LOCK_SF_EVENTS = (
    '1dee2df827ff6b9d0d585800c1d3f67fa6f2d5ddb82dbd2f9f374849583dad2f'
)
LOCK_BE_Y = (
    '3ff6d00afbf0a90fc61ce7e8c0ff4b28bb77846b4be30f362167232efb720b65'
)
LOCK_BE_Z = (
    '70a5990f65d8562add4120c2a1e89324d6da3a229d2e1baf3f1f86c0ba38013a'
)


def need(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for part in iter(lambda: f.read(1 << 20), b''):
            h.update(part)
    return h.hexdigest()


def check(p, expected=None):
    p = (R / p).resolve()
    need(
        p.is_relative_to(R)
        and p.is_file()
        and not p.is_symlink(),
        'MISSING_OR_UNSAFE: ' + str(p)
    )
    if expected:
        need(
            sha(p) == expected,
            'SOURCE_HASH_MISMATCH: ' + str(p)
        )
    return p


def read(p, columns, expected_count):
    with p.open(
        newline='',
        encoding='utf-8-sig'
    ) as f:
        rd = csv.DictReader(f)
        header = rd.fieldnames or []

        need(
            header
            and len(header) == len(set(header))
            and set(columns) <= set(header),
            'UNEXPECTED_SCHEMA: '
            + str(p) + ' ' + repr(header)
        )
        rows = list(rd)

    need(
        len(rows) == expected_count
        and all(
            None not in row
            and None not in row.values()
            for row in rows
        ),
        'CSV_ROWS_CHANGED: ' + str(p)
    )
    return header, rows


def integer(x, label):
    try:
        v = int(x)
    except (ValueError, TypeError):
        raise RuntimeError(
            'NOT_INTEGER: ' + label + ' ' + repr(x)
        )
    need(v >= 0, 'NEGATIVE_COUNT: ' + label)
    return v


def write_once(p, content):
    if p.exists():
        need(
            p.read_bytes() == content,
            'REFUSE_OVERWRITE_DIFFERENT_OUTPUT: '
            + str(p)
        )
        return 'IDENTICAL_REUSED'

    tmp = p.with_name(p.name + '.tmp')
    need(
        not tmp.exists(),
        'PREEXISTING_TEMP_FILE: ' + str(tmp)
    )
    try:
        tmp.write_bytes(content)
        os.replace(tmp, p)
    finally:
        if tmp.exists():
            tmp.unlink()
    return 'CREATED'


def csvbytes(rows):
    need(rows, 'EMPTY_CSV_OUTPUT')

    buf = io.StringIO(newline='')
    writer = csv.DictWriter(
        buf,
        fieldnames=list(rows[0]),
        lineterminator='\n'
    )
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode('utf-8')


def main():
    print(
        '========== FROMNCHARGE STAGE 0.21B ==========',
        flush=True
    )

    check(A21, LOCK21)
    inv = json.loads(
        A21.read_text(encoding='utf-8')
    )

    need(
        inv['status'] ==
        'SF_BERLIN_EVIDENCE_DISCOVERY_ONLY_NOT_MISSION_REPLAY'
        and not inv['scan_capped'],
        '21A_DISCOVERY_GATE_CHANGED'
    )

    sf_a, by_a, bz_a, ab_a, ac_a, af_a = [
        json.loads(
            check(p).read_text(encoding='utf-8')
        )
        for p in (
            SF_A, BE_Y, BE_Z,
            BE_AB, BE_AC, BE_AF
        )
    ]

    need(
        sf_a['status'] ==
        'SF_PAIRED_RANDOM_ROAD_SEGMENT_AND_DC_SITE_LOSS_AUDITED',
        'SF_17T_STATUS_CHANGED'
    )

    need(
        by_a['status'] ==
        'BERLIN_35_PAIRED_ROAD_ENDPOINT_AND_FAST_REGISTRY_SITE_MASKS_AUDITED',
        'BERLIN_18Y_STATUS_CHANGED'
    )

    need(
        bz_a['status'] ==
        'BERLIN_35_CSV_JOINT_CELLS_AND_18_INTERACTION_CONTRASTS_RECONCILED',
        'BERLIN_18Z_STATUS_CHANGED'
    )

    need(
        ab_a['status'] ==
        'FOUR_CITY_SOURCE_VERIFIED_NONPOOLABLE_OUTCOME_MATRIX_AUDITED'
        and ac_a['status'] ==
        'FOUR_CITY_MECHANISM_SCHEMA_AND_LONDON_BERLIN_STRATA_AUDITED',
        'FOUR_CITY_NONPOOLABLE_AUDITS_CHANGED'
    )

    need(
        ac_a.get('source_18ab_audit_sha256') == sha(BE_AB)
        and af_a.get('stage18ac_sha256') == sha(BE_AC),
        'FOUR_CITY_AUDIT_HASH_CHAIN_CHANGED'
    )

    sf_event = check(
        sf_a['event_csv'],
        sf_a['event_sha256']
    )

    need(
        sha(sf_event) == LOCK_SF_EVENTS,
        'SF_EVENT_MANIFEST_HASH_CHANGED'
    )

    sf_scen = check(
        T / 'stage17t_sf_joint_road_site_scenarios.csv'
    )

    be_y_csv = check(
        T / 'stage18y_berlin_joint_road_registry_loss_pilot.csv',
        LOCK_BE_Y
    )

    be_z_csv = check(
        bz_a['source_out_csv'],
        bz_a['source_out_sha256']
    )

    need(
        sha(be_z_csv) == LOCK_BE_Z
        and bz_a['source_18y_csv_sha256'] ==
        sha(be_y_csv),
        'BERLIN_18Y_18Z_LINEAGE_CHANGED'
    )

    need(
        bz_a['source_18y_audit_sha256'] ==
        sha(BE_Y),
        'BERLIN_AUDIT_LINEAGE_CHANGED'
    )

    # San Francisco: original scenario-to-event linkage.
    _, sf_events = read(
        sf_event,
        (
            'joint_case_id',
            'road_mask_id',
            'site_mask_id',
            'incident_number',
            'outage_class',
            'origin_station_number',
            'actual_dispatch_origin_observed',
            'site_availability_observed',
            'observed_ev_mission_completion'
        ),
        12019
    )

    _, sf_scenarios = read(
        sf_scen,
        (
            'joint_case_id',
            'road_mask_id',
            'site_mask_id',
            'road_loss_fraction',
            'site_loss_fraction',
            'reserve_safe',
            'physical_only_reserve_breached',
            'no_physical_dc_route',
            'no_outbound_route',
            'reserve_safe_epfl_reference_match',
            'observed_mission_success'
        ),
        119
    )

    sf_cases = {}
    pair_ids = set()

    for r in sf_scenarios:
        k = r['joint_case_id']

        need(
            k and k not in sf_cases,
            'SF_SCENARIO_DUPLICATE'
        )

        sf_cases[k] = r
        pair_ids.add((
            r['road_mask_id'],
            r['site_mask_id']
        ))

    need(
        len(pair_ids) == 119,
        'SF_MASK_CARTESIAN_PAIR_GRID_CHANGED'
    )

    sf_by_case = defaultdict(list)

    for r in sf_events:
        k = r['joint_case_id']

        need(
            k in sf_cases,
            'SF_EVENT_UNLINKED_CASE'
        )

        need(
            r['road_mask_id'] ==
            sf_cases[k]['road_mask_id']
            and r['site_mask_id'] ==
            sf_cases[k]['site_mask_id'],
            'SF_EVENT_CASE_MASK_MISMATCH'
        )

        sf_by_case[k].append(r)

    need(
        set(sf_by_case) == set(sf_cases)
        and all(
            len(rows) == 101
            for rows in sf_by_case.values()
        ),
        'SF_101_EVENTS_PER_119_CASES_NOT_REPRODUCED'
    )

    incidents = {
        r['incident_number']
        for r in sf_events
    }

    need(
        len(incidents) == 101
        and all(
            len({
                r['incident_number']
                for r in rows
            }) == 101
            for rows in sf_by_case.values()
        ),
        'SF_EVENT_REPLICATION_NOT_EXACT'
    )

    sf_road = {
        r['road_mask_id']
        for r in sf_scenarios
    }

    sf_site = {
        r['site_mask_id']
        for r in sf_scenarios
    }

    need(
        len(sf_road) == 7
        and len(sf_site) == 17
        and len(sf_road) * len(sf_site) ==
        len(pair_ids),
        'SF_7_BY_17_MASK_UNIVERSE_CHANGED'
    )

    observed_cols = (
        'actual_dispatch_origin_observed',
        'site_availability_observed',
        'observed_ev_mission_completion'
    )

    observed_values = {
        name: dict(Counter(
            r[name]
            for r in sf_events
        ))
        for name in observed_cols
    }

    sf_categories = dict(Counter(
        r['outage_class']
        for r in sf_events
    ))

    sf_rows = []
    flags = (
        'reserve_safe',
        'physical_only_reserve_breached',
        'no_physical_dc_route',
        'no_outbound_route',
        'reserve_safe_epfl_reference_match'
    )

    for case_id, s in sorted(sf_cases.items()):
        events = sf_by_case[case_id]

        row = {
            'joint_case_id': case_id,
            'road_mask_id': s['road_mask_id'],
            'site_mask_id': s['site_mask_id'],
            'road_loss_fraction':
                s['road_loss_fraction'],
            'site_loss_fraction':
                s['site_loss_fraction'],
            'historical_incidents_repeated':
                len(events),
            'distinct_historical_incidents':
                len({
                    r['incident_number']
                    for r in events
                }),
            'outage_class_counts_json':
                json.dumps(
                    dict(Counter(
                        r['outage_class']
                        for r in events
                    )),
                    sort_keys=True
                )
        }

        for k in flags:
            row[k] = s[k]

        sf_rows.append(row)

    # Berlin: independently audited topology outcomes.
    _, be_rows = read(
        be_y_csv,
        (
            'road_mask_id',
            'site_mask_id',
            'road_nodes',
            'nodes_with_directional_path',
            'nodes_without_directional_path',
            'newly_unreachable_vs_intact_road_same_site_mask',
            'operational_charger_service_observed',
            'actual_emergency_missions_observed'
        ),
        35
    )

    be_z_header, be_interactions = read(
        be_z_csv,
        (),
        18
    )

    be_road = {
        r['road_mask_id']
        for r in be_rows
    }

    be_site = {
        r['site_mask_id']
        for r in be_rows
    }

    be_pairs = {
        (r['road_mask_id'], r['site_mask_id'])
        for r in be_rows
    }

    need(
        len(be_road) == 7
        and len(be_site) == 5
        and len(be_pairs) == 35,
        'BERLIN_7_BY_5_MASK_GRID_CHANGED'
    )

    fields = (
        'road_nodes',
        'nodes_with_directional_path',
        'nodes_without_directional_path',
        'newly_unreachable_vs_intact_road_same_site_mask'
    )

    be_aggregates = {
        f: [
            integer(r[f], 'BERLIN_' + f)
            for r in be_rows
        ]
        for f in fields
    }

    be_outcomes = {
        field: dict(Counter(
            r[field]
            for r in be_rows
        ))
        for field in (
            'operational_charger_service_observed',
            'actual_emergency_missions_observed'
        )
    }

    be_indep = check(
        T / 'stage18aa_berlin_independent_graph_replay_audit.json'
    )

    indep = json.loads(
        be_indep.read_text(encoding='utf-8')
    )

    need(
        indep['status'] ==
        'BERLIN_35_BFS_REACHABILITY_AND_4_HEAP_DISTANCE_CASES_INDEPENDENTLY_REPLAYED',
        'BERLIN_INDEPENDENT_GRAPH_CHECK_CHANGED'
    )

    be_summary = {
        'joint_cells': len(be_rows),
        'distinct_road_masks': len(be_road),
        'distinct_site_masks': len(be_site),
        'previous_interaction_contrasts':
            len(be_interactions),
        'interaction_csv_column_names':
            be_z_header,
        'per_cell_reachable_node_min':
            min(be_aggregates[
                'nodes_with_directional_path'
            ]),
        'per_cell_reachable_node_max':
            max(be_aggregates[
                'nodes_with_directional_path'
            ]),
        'per_cell_newly_unreachable_min':
            min(be_aggregates[
                'newly_unreachable_vs_intact_road_same_site_mask'
            ]),
        'per_cell_newly_unreachable_max':
            max(be_aggregates[
                'newly_unreachable_vs_intact_road_same_site_mask'
            ]),
        'observed_outcome_flags':
            be_outcomes,
        'independent_graph_replay_audit_sha256':
            sha(be_indep)
    }

    sf_summary = {
        'joint_event_scenario_rows':
            len(sf_events),
        'unique_pilot_incidents':
            len(incidents),
        'joint_scenarios':
            len(sf_cases),
        'road_masks':
            len(sf_road),
        'site_masks':
            len(sf_site),
        'outage_class_counts_repeated_cells':
            sf_categories,
        'observed_outcome_flags':
            observed_values,
        'four_hypothetical_origins_not_dispatched_origins':
            sf_a.get('station_origins_fixed'),
        'sf_event_data_sha256':
            sha(sf_event),
        'sf_scenario_data_sha256':
            sha(sf_scen)
    }

    print(
        'SF_17T_REPLAY:',
        json.dumps(
            sf_summary, sort_keys=True
        ),
        flush=True
    )

    print(
        'BERLIN_18Y_18Z_REPLAY:',
        json.dumps(
            be_summary, sort_keys=True
        ),
        flush=True
    )

    print(
        'FOUR_CITY_ESTIMANDS_NONPOOLABLE: YES',
        flush=True
    )

    print(
        'SF_ACTUAL_EV_MISSION_COMPLETION_OBSERVED: '
        'NO_VERIFIED_FIELD_EVIDENCE',
        flush=True
    )

    print(
        'BERLIN_EVENT_LEVEL_GEOCODED_MISSIONS: '
        'NOT_ESTABLISHED',
        flush=True
    )

    sf_state = write_once(
        SFC, csvbytes(sf_rows)
    )
    be_state = write_once(
        BEC, csvbytes(be_rows)
    )

    report = {
        'stage': '0.21B',
        'status':
            'SF_119_JOINT_SCENARIOS_AND_BERLIN_35_ACCESS_CELLS_18_CONTRASTS_SOURCE_REPLAY_AUDITED',
        'source21a_sha256':
            sha(A21),
        'sf17t_audit_sha256':
            sha(SF_A),
        'sf17t_event_sha256':
            sha(sf_event),
        'sf17t_scenario_sha256':
            sha(sf_scen),
        'berlin18y_audit_sha256':
            sha(BE_Y),
        'berlin18z_audit_sha256':
            sha(BE_Z),
        'berlin18y_csv_sha256':
            sha(be_y_csv),
        'berlin18z_csv_sha256':
            sha(be_z_csv),
        'berlin18aa_independent_audit_sha256':
            sha(be_indep),
        'four_city_18ab_audit_sha256':
            sha(BE_AB),
        'four_city_18ac_audit_sha256':
            sha(BE_AC),
        'san_francisco':
            sf_summary,
        'berlin':
            be_summary,
        'sf_scenario_csv':
            str(SFC.relative_to(R)),
        'sf_scenario_csv_sha256':
            sha(SFC),
        'berlin_scenario_csv':
            str(BEC.relative_to(R)),
        'berlin_scenario_csv_sha256':
            sha(BEC),
        'sf_17t_pilot_not_a_citywide_emergency_ev_sample':
            True,
        'berlin_aggregate_mission_counts_not_event_geocodes':
            True,
        'no_pooled_cross_city_mission_completion_estimate':
            True,
        'raw_files_modified':
            False,
        'prior_results_modified':
            False,
        'manuscript_modified':
            False,
        'new_mission_simulation_run':
            False
    }

    report_state = write_once(
        OUT,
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
        '========== FINAL STAGE 0.21B ==========',
        flush=True
    )

    print('STATUS:', report['status'])

    print(
        'SF_JOINT_CASES:', len(sf_cases),
        'SF_EVENT_CASE_ROWS:', len(sf_events)
    )

    print(
        'BERLIN_JOINT_CELLS:', len(be_rows),
        'BERLIN_INTERACTIONS:', len(be_interactions)
    )

    print(
        'SF_SUMMARY_CSV:', sf_state,
        'SHA256:', sha(SFC)
    )

    print(
        'BERLIN_SUMMARY_CSV:', be_state,
        'SHA256:', sha(BEC)
    )

    print(
        'AUDIT:', report_state,
        'SHA256:', sha(OUT)
    )

    print(
        'OBSERVED_EMERGENCY_EV_EFFECT: NOT_ESTIMATED'
    )
    print('SOURCE_DATA_MODIFIED: NO')
    print('PREVIOUS_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')

    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
