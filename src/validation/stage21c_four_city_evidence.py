#!/usr/bin/env python3
"""FromNCharge Stage 0.21C: four-city evidence matrix.

Reconcile locked London 20I and SF/Berlin 21B.
Compute SF scenario-class counts and Berlin interaction signs.
Verify Seattle 18L; optionally verify 19N by exact SHA256.

No cross-city pooling. No new simulations. No manuscript edits.
"""
import csv
import hashlib
import io
import json
import math
import os
from collections import Counter
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge').resolve()
T = ROOT / 'results/tables'

LONDON = T / 'stage20i_london_hybrid_policy_holdout_explanation_audit.json'
CITY = T / 'stage21b_sf_berlin_existing_experiment_validation_audit.json'
BERLIN_Z = T / 'stage18z_berlin_interaction_18_pairs.csv'
SEATTLE_18L = T / 'stage18l_seattle_road_disruption_audit.json'

OUT = T / 'stage21c_four_city_separate_estimands_evidence_audit.json'
MATRIX = T / 'stage21c_four_city_evidence_matrix.csv'
SF_OUT = T / 'stage21c_sf_joint_scenario_class_counts.csv'
BERLIN_OUT = T / 'stage21c_berlin_interaction_signs.csv'

LOCK_LONDON = (
    'b42a30931f0ff3a9275e16a0fbf209641b0da6347b87604c56f198b4ba869f81'
)
LOCK_CITY = (
    'a591379940b333ef97357b02e92d164243af1a8d30f6a0d1eb92aad9368e4d03'
)
LOCK_SEATTLE_19N = (
    '48645a081cb4b4a901e28ba9b13748a867691f976aced181e32706dc7399f19b'
)

CLASSES = (
    'NO_OUTBOUND_ROUTE_FROM_FIXED_STATION',
    'NO_PHYSICALLY_REACHABLE_DC_PROXY_ROUTE',
    'PHYSICAL_ONLY_RESERVE_BREACHED_BEFORE_CHARGER',
    'RESERVE_SAFE_CHARGER_PATH_EXISTS'
)


def need(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for part in iter(
            lambda: f.read(1048576), b''
        ):
            h.update(part)
    return h.hexdigest()


def safe(path, expected=None):
    p = Path(path).resolve()

    need(
        p.is_relative_to(ROOT)
        and p.is_file()
        and not p.is_symlink(),
        'MISSING_OR_UNSAFE_SOURCE: ' + str(p)
    )

    if expected:
        need(
            sha(p) == expected,
            'SOURCE_HASH_CHANGED: ' + str(p)
        )

    return p


def readcsv(path, required, count):
    with path.open(
        'r',
        encoding='utf-8-sig',
        newline=''
    ) as f:
        reader = csv.DictReader(f)
        columns = reader.fieldnames or []

        need(
            columns
            and len(columns) == len(set(columns))
            and set(required) <= set(columns),
            'SOURCE_SCHEMA_CHANGED: '
            + str(path)
            + ' ACTUAL: '
            + repr(columns)
        )

        rows = list(reader)

    need(
        len(rows) == count
        and all(
            None not in row
            and None not in row.values()
            for row in rows
        ),
        'SOURCE_ROWS_CHANGED: ' + str(path)
    )

    return rows


def signed(value):
    result = float(value)
    need(
        math.isfinite(result),
        'NONFINITE_INTERACTION_VALUE'
    )
    return result


def csvbytes(records):
    need(records, 'EMPTY_CSV_OUTPUT')

    buffer = io.StringIO(newline='')

    writer = csv.DictWriter(
        buffer,
        fieldnames=list(records[0]),
        lineterminator='\n'
    )

    writer.writeheader()
    writer.writerows(records)

    return buffer.getvalue().encode('utf-8')


def save_once(path, data):
    if path.exists():
        need(
            path.read_bytes() == data,
            'REFUSE_DIFFERENT_EXISTING_OUTPUT: '
            + str(path)
        )
        return 'IDENTICAL_REUSED'

    temp = path.with_name(
        path.name + '.tmp'
    )

    need(
        not temp.exists(),
        'TEMP_FILE_ALREADY_EXISTS'
    )

    try:
        temp.write_bytes(data)
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()

    return 'CREATED'


def seattle_19n():
    candidates = sorted(
        T.glob('stage19n*.json')
    )

    findings = []
    matched = None

    for p in candidates:
        if (
            not p.is_file()
            or p.is_symlink()
        ):
            continue

        current = sha(p)

        findings.append({
            'path': str(p.relative_to(ROOT)),
            'sha256': current
        })

        if current == LOCK_SEATTLE_19N:
            need(
                matched is None,
                'DUPLICATE_SEATTLE_19N_LOCK_MATCH'
            )
            matched = p

    if matched is None:
        return None, findings

    data = json.loads(
        matched.read_text(encoding='utf-8')
    )

    need(
        isinstance(data, dict),
        'SEATTLE_19N_AUDIT_NOT_OBJECT'
    )

    relevant = {}

    for key, value in data.items():
        if not isinstance(
            value, (int, float, str, bool)
        ):
            continue

        if any(
            token in key.lower()
            for token in (
                'incident', 'scenario',
                'false', 'p10', 'p50',
                'session', 'holdout', 'status'
            )
        ):
            relevant[key] = value

    return {
        'path': str(matched.relative_to(ROOT)),
        'sha256': sha(matched),
        'stage': data.get('stage'),
        'status': data.get('status'),
        'verified_scalar_metadata': relevant
    }, findings


def main():
    print(
        '========== FROMNCHARGE STAGE 0.21C ==========',
        flush=True
    )

    safe(LONDON, LOCK_LONDON)
    safe(CITY, LOCK_CITY)

    london = json.loads(
        LONDON.read_text(encoding='utf-8')
    )

    city = json.loads(
        CITY.read_text(encoding='utf-8')
    )

    need(
        london['status'] ==
        'LONDON_FIVE_TRAIN_SELECTED_MASK_PROFILE_GROUPS_AND_HOLDOUT_EFFECT_AUDITED',
        'LONDON_20I_STATUS_CHANGED'
    )

    need(
        city['status'] ==
        'SF_119_JOINT_SCENARIOS_AND_BERLIN_35_ACCESS_CELLS_18_CONTRASTS_SOURCE_REPLAY_AUDITED',
        'SF_BERLIN_21B_STATUS_CHANGED'
    )

    # London verified 20I results.
    lt = london['holdout_independent_replay']

    london_expected = {
        'configs': 12096,
        'reoptimized_score_sum': 24295259,
        'hybrid_score_sum': 24295289,
        'reoptimized_adverse': 70,
        'hybrid_adverse': 32
    }

    for key, value in london_expected.items():
        need(
            lt[key] == value,
            'LONDON_20I_RESULT_CHANGED: ' + key
        )

    need(
        london['selected_group_decomposition'][
            'selected_groups'
        ] == 5
        and london['selected_group_decomposition'][
            'selected_holdout_net_gain'
        ] == 30,
        'LONDON_HYBRID_DECOMPOSITION_CHANGED'
    )

    # San Francisco: source-backed 119x101 classification.
    sf = city['san_francisco']

    categories = sf[
        'outage_class_counts_repeated_cells'
    ]

    need(
        set(categories) == set(CLASSES)
        and sum(categories.values()) == 12019
        and sf['joint_event_scenario_rows'] == 12019
        and sf['joint_scenarios'] == 119
        and sf['unique_pilot_incidents'] == 101,
        'SF_17T_PARTITION_CHANGED'
    )

    sf_rows = []

    for name in CLASSES:
        count = categories[name]

        sf_rows.append({
            'outcome_class': name,
            'repeated_incident_scenario_cells': count,
            'fraction_of_12019_modelled_cells':
                round(count / 12019, 8),
            'distinct_independent_emergency_ev_missions':
                'NOT_ESTIMATED'
        })

    need(
        all(
            values == {'NO': 12019}
            for values
            in sf['observed_outcome_flags'].values()
        ),
        'SF_FIELD_OBSERVATION_FLAGS_CHANGED'
    )

    # Berlin: examine actual interaction CSV values.
    berlin = city['berlin']

    need(
        berlin['joint_cells'] == 35
        and berlin['previous_interaction_contrasts'] == 18,
        'BERLIN_18Y_18Z_GRID_CHANGED'
    )

    berlin_csv = safe(
        BERLIN_Z,
        city['berlin18z_csv_sha256']
    )

    interactions = readcsv(
        berlin_csv,
        (
            'road_loss_bp',
            'road_rep',
            'site_loss_percent',
            'site_rep',
            'road_only_loss',
            'site_only_loss',
            'joint_loss',
            'excess_vs_additive_nodes'
        ),
        18
    )

    signs = Counter()
    berlin_rows = []
    matching_identity = 0

    for record in interactions:
        road = signed(
            record['road_only_loss']
        )
        site = signed(
            record['site_only_loss']
        )
        joint = signed(
            record['joint_loss']
        )
        excess = signed(
            record['excess_vs_additive_nodes']
        )

        expected_difference = (
            joint - road - site
        )

        agrees = math.isclose(
            excess,
            expected_difference,
            rel_tol=0,
            abs_tol=1e-6
        )

        matching_identity += int(agrees)

        sign = (
            'positive' if excess > 0
            else 'negative' if excess < 0
            else 'zero'
        )

        signs[sign] += 1

        berlin_rows.append({
            **record,
            'recorded_excess_sign': sign,
            'joint_minus_road_minus_site':
                expected_difference,
            'stored_excess_matches_simple_difference':
                'YES' if agrees else 'NO'
        })

    need(
        sum(signs.values()) == 18,
        'BERLIN_INTERACTION_COUNT_MISMATCH'
    )

    berlin_summary = {
        'total_interactions': 18,
        'positive_excess': signs['positive'],
        'negative_excess': signs['negative'],
        'zero_excess': signs['zero'],
        'minimum_excess_nodes':
            min(
                signed(r['excess_vs_additive_nodes'])
                for r in interactions
            ),
        'maximum_excess_nodes':
            max(
                signed(r['excess_vs_additive_nodes'])
                for r in interactions
            ),
        'stored_excess_matches_simple_difference':
            matching_identity,
        'field_disaster_interactions_observed':
            False
    }

    # Seattle: independently verified previous pilot.
    seattle18 = safe(SEATTLE_18L)

    sea18 = json.loads(
        seattle18.read_text(encoding='utf-8')
    )

    need(
        sea18['status'] ==
        'SEATTLE_SEVEN_PHYSICAL_ROAD_MASK_DIRECTED_ENERGY_PILOT_AUDITED'
        and sea18['pilot_real_incident_count'] == 1024
        and sea18['road_mask_count'] == 7
        and sea18['incident_route_summary_rows'] == 7168,
        'SEATTLE_18L_PILOT_CHANGED'
    )

    # The later Seattle 19N result is optional here.
    # Never invent its filename or infer hash identity.
    sea19, sea_candidates = seattle_19n()

    matrix = [
        {
            'city': 'London',
            'verified_stage': '0.20I / 0.20H',
            'analysis_unit':
                'Station-incident pair in repeated port-policy scenarios',
            'primary_estimand':
                'Modelled feasible station-incident pairs under alternative 2-port assignments',
            'verified_numeric_anchor':
                '12096 holdout configurations; 24295259 reoptimized versus 24295289 hybrid; 70 versus 32 adverse',
            'observational_limit':
                'Real emergency EV deployment, SOC and charging service not observed',
            'pool_with_other_cities': 'NO'
        },
        {
            'city': 'Seattle',
            'verified_stage':
                '0.18L'
                + (
                    ' / SHA-verified 0.19N'
                    if sea19
                    else ' / 0.19N verification pending'
                ),
            'analysis_unit':
                'Historical incident repeated under road disruption masks',
            'primary_estimand':
                'Modelled directed-road and mission-energy feasibility',
            'verified_numeric_anchor':
                '1024 pilot incidents; 7 road masks; 7168 incident-mask cells',
            'observational_limit':
                'Road disruption and charging outcomes are modelled',
            'pool_with_other_cities': 'NO'
        },
        {
            'city': 'San Francisco',
            'verified_stage': '0.17T / 0.21B',
            'analysis_unit':
                'Historical incident under joint road-DC proxy disruption',
            'primary_estimand':
                'Modelled physical charging access and precharge reserve safety',
            'verified_numeric_anchor':
                '101 pilot incidents; 119 joint masks; 12019 repeated cells; 246 reserve-safe paths',
            'observational_limit':
                'Four hypothetical dispatch origins; charger availability and real EV outcomes not observed',
            'pool_with_other_cities': 'NO'
        },
        {
            'city': 'Berlin',
            'verified_stage':
                '0.18Y / 0.18Z / 0.18AA / 0.21B',
            'analysis_unit':
                'Road-network nodes under joint road and charging-site masks',
            'primary_estimand':
                'Directed topological accessibility and joint-versus-additive node losses',
            'verified_numeric_anchor':
                '35 joint graph cells; 18 interaction contrasts; maximum 18231 newly unreachable nodes',
            'observational_limit':
                'No event-geocoded mission outcomes or observed emergency EV charging service',
            'pool_with_other_cities': 'NO'
        }
    ]

    print(
        'SF_119_MASKS_CLASS_BREAKDOWN:',
        json.dumps(
            {
                'counts': categories,
                'fractions': {
                    k: round(v / 12019, 6)
                    for k, v in categories.items()
                }
            },
            sort_keys=True
        ),
        flush=True
    )

    print(
        'BERLIN_18_INTERACTION_SIGNS:',
        json.dumps(
            berlin_summary,
            sort_keys=True
        ),
        flush=True
    )

    print(
        'SEATTLE_18L_PILOT_VERIFIED:',
        json.dumps({
            'incidents': 1024,
            'road_masks': 7,
            'repeated_rows': 7168,
            'audit_sha256': sha(seattle18)
        }, sort_keys=True),
        flush=True
    )

    print(
        'SEATTLE_19N_LOCKED_AUDIT:',
        json.dumps(
            sea19 if sea19 else {
                'status': 'NOT_SHA_VERIFIED',
                'candidate_audits': sea_candidates
            },
            ensure_ascii=False,
            sort_keys=True
        ),
        flush=True
    )

    print(
        'FOUR_CITY_ESTIMAND_MATRIX:',
        json.dumps(
            matrix,
            ensure_ascii=False
        ),
        flush=True
    )

    state_sf = save_once(
        SF_OUT,
        csvbytes(sf_rows)
    )

    state_berlin = save_once(
        BERLIN_OUT,
        csvbytes(berlin_rows)
    )

    state_matrix = save_once(
        MATRIX,
        csvbytes(matrix)
    )

    audit = {
        'stage': '0.21C',
        'status':
            'FOUR_CITY_SEPARATE_ESTIMAND_MATRIX_AND_SF_BERLIN_MECHANISMS_AUDITED',
        'source20i_london_sha256': sha(LONDON),
        'source21b_city_sha256': sha(CITY),
        'stage18l_seattle_sha256': sha(seattle18),
        'stage19n_seattle_lock_verified':
            bool(sea19),
        'stage19n_seattle_audit':
            sea19,
        'stage19n_candidate_files':
            sea_candidates,
        'berlin18z_csv_sha256': sha(berlin_csv),
        'london_holdout_metrics':
            london_expected,
        'sf_repeated_cell_class_counts':
            dict(categories),
        'sf_joint_scenarios': 119,
        'sf_unique_pilot_incidents': 101,
        'berlin_interaction_summary':
            berlin_summary,
        'four_city_estimands_not_poolable':
            True,
        'cross_city_field_mission_success_estimated':
            False,
        'new_simulations_performed':
            False,
        'matrix_csv':
            str(MATRIX.relative_to(ROOT)),
        'matrix_csv_sha256':
            sha(MATRIX),
        'sf_class_csv':
            str(SF_OUT.relative_to(ROOT)),
        'sf_class_csv_sha256':
            sha(SF_OUT),
        'berlin_interaction_csv':
            str(BERLIN_OUT.relative_to(ROOT)),
        'berlin_interaction_csv_sha256':
            sha(BERLIN_OUT),
        'raw_files_modified':
            False,
        'previous_results_modified':
            False,
        'manuscript_modified':
            False
    }

    audit_state = save_once(
        OUT,
        (
            json.dumps(
                audit,
                ensure_ascii=False,
                sort_keys=True,
                indent=2
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '========== FINAL STAGE 0.21C ==========',
        flush=True
    )

    print('STATUS:', audit['status'])
    print(
        'MATRIX_CSV:', state_matrix,
        'SHA256:', sha(MATRIX)
    )
    print(
        'SF_CSV:', state_sf,
        'SHA256:', sha(SF_OUT)
    )
    print(
        'BERLIN_CSV:', state_berlin,
        'SHA256:', sha(BERLIN_OUT)
    )
    print(
        'AUDIT:', audit_state,
        'SHA256:', sha(OUT)
    )
    print('NO_POOLED_MISSION_EFFECT: YES')
    print('ORIGINAL_DATA_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
