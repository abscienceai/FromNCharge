#!/usr/bin/env python3
"""FromNCharge 0.18AK: London 13A/14C physical model inventory.

Read-only. No new mission simulations or manuscript edits.
"""
import csv
import hashlib
import json
import os
from collections import Counter, defaultdict
from pathlib import Path

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
A13 = T / 'stage13a_london_mission_energy_envelope.json'
AF = T / 'stage18af_existing_sensitivity_evidence_audit.json'
OUT = T / 'stage18ak_london_factor_inventory_audit.json'

FACTORS = (
    'battery_kwh_assumed',
    'traction_kwh_per_km_assumed',
    'scene_aux_kw_assumed',
    'arrival_reserve_soc_fraction_assumed',
    'starting_soc_fraction_assumed',
    'scene_duration_min_assumed',
    'completion_deadline_min_assumed',
    'pre_event_charger_kw_assumed',
    'pre_event_charge_min_assumed',
    'assumed_charge_efficiency'
)


def require(ok, why):
    if not ok:
        raise RuntimeError(why)


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def checked(relative, fingerprint):
    p = (R / relative).resolve()
    require(
        p.is_relative_to(R.resolve()) and p.is_file(),
        'MISSING_SOURCE: ' + str(p)
    )
    require(
        sha(p) == fingerprint,
        'SHA256_MISMATCH: ' + str(p)
    )
    return p


def read_csv(p):
    with p.open(
        newline='',
        encoding='utf-8-sig'
    ) as f:
        reader = csv.DictReader(f)
        columns = reader.fieldnames or []
        require(
            columns and len(columns) == len(set(columns)),
            'INVALID_CSV_HEADER: ' + str(p)
        )
        rows = list(reader)

    require(
        all(
            None not in row and None not in row.values()
            for row in rows
        ),
        'INVALID_CSV_ROWS: ' + str(p)
    )
    return rows, columns


def save_once(p, doc):
    data = (
        json.dumps(
            doc,
            sort_keys=True,
            ensure_ascii=False,
            indent=2
        ) + '\n'
    ).encode('utf-8')

    if p.exists():
        require(
            p.read_bytes() == data,
            'REFUSING_NONIDENTICAL_OVERWRITE'
        )
        return 'IDENTICAL_REUSED'

    temporary = p.with_name(p.name + '.tmp')
    temporary.write_bytes(data)
    os.replace(temporary, p)
    return 'CREATED'


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18AK ==========',
        flush=True
    )

    a13 = json.loads(A13.read_text(encoding='utf-8'))
    af = json.loads(AF.read_text(encoding='utf-8'))

    require(
        af['status'] ==
        'FOUR_CITY_EXISTING_ENERGY_SOC_AND_TOPOLOGY_SENSITIVITY_COVERAGE_AUDITED',
        '18AF_STATUS_INVALID'
    )

    require(
        af['stage13a_audit_sha256'] == sha(A13),
        '13A_LINEAGE_INVALID'
    )

    p13 = checked(
        a13['sensitivity_csv'],
        a13['sensitivity_csv_sha256']
    )

    pg = checked(
        a13['roundtrip_csv'],
        a13['roundtrip_csv_sha256']
    )

    rows, columns = read_csv(p13)
    geometry, geometry_columns = read_csv(pg)

    require(
        len(rows) == 432,
        '13A_ROW_COUNT_CHANGED'
    )

    require(
        set(FACTORS) | {'profile'}
        <= set(columns),
        '13A_FACTOR_SCHEMA_CHANGED'
    )

    print(
        '13A_SENSITIVITY_SHA256_VERIFIED:',
        sha(p13),
        'ROWS:', len(rows),
        flush=True
    )

    print(
        '13A_GEOMETRY_SHA256_VERIFIED:',
        sha(pg),
        'ROWS:', len(geometry),
        flush=True
    )

    profiles = sorted({
        r['profile'] for r in rows
    })

    factor_report = {}

    for factor in FACTORS:
        all_levels = sorted({
            float(r[factor])
            for r in rows
        })

        by_profile = {
            profile: sorted({
                float(r[factor])
                for r in rows
                if r['profile'] == profile
            })
            for profile in profiles
        }

        factor_report[factor] = {
            'all_levels': all_levels,
            'levels_by_profile': by_profile,
            'varies_within_a_profile': any(
                len(v) > 1
                for v in by_profile.values()
            )
        }

        print(
            'LONDON_13A_FACTOR:',
            factor,
            'ALL:', all_levels,
            'BY_PROFILE:', by_profile,
            flush=True
        )

    # The previously completed London capacity-coupling
    # studies may already contain useful energy variation.
    audit_candidates = sorted({
        *T.glob('stage14c*json'),
        *T.glob('stage14C*json'),
    })

    stage14 = []

    for p in audit_candidates:
        try:
            doc = json.loads(
                p.read_text(encoding='utf-8')
            )
        except (ValueError, UnicodeError):
            continue

        summary = {
            'path': str(p.relative_to(R)),
            'sha256': sha(p),
            'status': doc.get('status'),
            'keys': sorted(doc.keys()),
            'source_files_verified_this_stage': False
        }

        stage14.append(summary)

        print(
            '14C_AUDIT_CANDIDATE:',
            summary['path'],
            'STATUS:', summary['status'],
            flush=True
        )

        for key in sorted(doc):
            if any(token in key.casefold() for token in (
                'energy', 'scenario', 'pair',
                'source', 'holdout', 'profile',
                'output', 'efficien', 'audit',
                'csv', 'battery', 'capacity'
            )):
                preview = repr(doc[key])
                print(
                    '14C_FIELD:',
                    key,
                    preview[:350],
                    flush=True
                )

    # Locate source engines by their actual output names,
    # without guessing the Python filenames.
    engine_candidates = []

    needles = (
        'stage13a_london_energy_feasibility_sensitivity.csv',
        'stage13a_london_fire_roundtrip_geometry.csv',
        'stage14c',
        'stage14C'
    )

    for p in sorted(
        (R / 'src').rglob('*.py')
    ):
        if p.stat().st_size > 2000000:
            continue

        try:
            content = p.read_text(
                encoding='utf-8'
            )
        except UnicodeError:
            continue

        matches = [
            needle
            for needle in needles
            if needle in content
        ]

        if not matches:
            continue

        lines = content.splitlines()

        candidate = {
            'path': str(p.relative_to(R)),
            'sha256': sha(p),
            'matched_output_identifiers': matches,
            'relevant_excerpts': []
        }

        # Only relevant lines and limited source context.
        for i, line in enumerate(lines):
            if any(
                needle in line
                for needle in matches
            ):
                for j in range(
                    max(0, i - 3),
                    min(len(lines), i + 4)
                ):
                    entry = {
                        'line': j + 1,
                        'text': lines[j]
                    }

                    if (
                        entry not in candidate['relevant_excerpts']
                        and len(candidate['relevant_excerpts']) < 50
                    ):
                        candidate['relevant_excerpts'].append(entry)

        engine_candidates.append(candidate)

        print(
            'ENGINE_CANDIDATE:',
            candidate['path'],
            'SHA256:', candidate['sha256'],
            'MATCHES:', matches,
            flush=True
        )

        for excerpt in candidate['relevant_excerpts'][:24]:
            print(
                f"ENGINE_LINE {excerpt['line']}:",
                excerpt['text'],
                flush=True
            )

    # Identify profile-linked parameters without claiming
    # that a new causal sensitivity result exists.
    aliased = []

    for factor, details in factor_report.items():
        if (
            len(details['all_levels']) > 1
            and not details['varies_within_a_profile']
        ):
            aliased.append(factor)

    print(
        'POTENTIALLY_PROFILE_ALIASED_FACTORS:',
        aliased,
        flush=True
    )

    report = {
        'stage': '0.18AK',
        'status':
            'LONDON_13A_FACTOR_CONFOUNDING_AND_14C_ENGINE_CANDIDATES_INVENTORIED',
        'source_13a_audit_sha256': sha(A13),
        'source_18af_audit_sha256': sha(AF),
        'source_13a_sensitivity_sha256': sha(p13),
        'source_13a_geometry_sha256': sha(pg),
        'source_13a_rows': len(rows),
        'geometry_rows': len(geometry),
        'profiles': profiles,
        'factors': factor_report,
        'potentially_profile_aliased_factors': aliased,
        'stage14c_audit_candidates': stage14,
        'source_engine_candidates': engine_candidates,
        'limitations': {
            'stage14c_candidate_files_not_yet_reconciled': True,
            'independent_capacity_effect_demonstrated': False,
            'independent_traction_effect_demonstrated': False,
            'new_energy_simulation_performed': False,
            'raw_data_modified': False,
            'previous_results_modified': False,
            'manuscript_modified': False
        }
    }

    status = save_once(OUT, report)

    print(
        '========== FINAL STAGE 0.18AK ==========',
        flush=True
    )

    print('STATUS:', report['status'])

    print(
        '13A_SOURCE_ROWS:', len(rows),
        'GEOMETRY_ROWS:', len(geometry)
    )

    print(
        '14C_AUDIT_CANDIDATES:',
        len(stage14),
        'SOURCE_ENGINE_CANDIDATES:',
        len(engine_candidates)
    )

    print(
        'AUDIT_STATUS:', status,
        'SHA256:', sha(OUT)
    )

    print('NEW_SIMULATIONS: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========', flush=True)


if __name__ == '__main__':
    main()
