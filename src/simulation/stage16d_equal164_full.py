#!/usr/bin/env python3
"""FromNCharge 0.16C-D: audited and resumable 33-mask experiment."""
import csv
import hashlib
import json
import os
import statistics
import subprocess
import sys
from pathlib import Path
from datetime import datetime, timezone

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
S = R / 'src/simulation'
PILOT = S / 'stage16d_equal164_pilot.py'
ENGINE = S / 'stage16d_equal164_singlemask.py'
CP = T / 'stage16d_equal164_charging_checkpoints'
CB = T / 'stage16cb_london_equal164_closure_audit.json'
CC = T / 'stage16cc_london_equal164_mission_route_audit.json'
PA = T / 'stage16d_equal164_pilot_audit.json'
OUT = T / 'stage16d_london_equal164_charge_mission_scenarios.csv'
STATIONS = T / 'stage16d_london_equal164_station_outcomes.csv'
AUDIT = T / 'stage16d_london_equal164_charge_mission_audit.json'


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for buf in iter(lambda: f.read(1 << 20), b''):
            h.update(buf)
    return h.hexdigest()


def read_csv(p):
    with p.open(newline='', encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))


def write_csv(p, data):
    if not data:
        raise ValueError('Empty output')
    tmp = p.with_name(p.name + '.part')
    with tmp.open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=list(data[0]))
        w.writeheader()
        w.writerows(data)
    tmp.replace(p)


def write_json(p, obj):
    tmp = p.with_name(p.name + '.part')
    tmp.write_text(
        json.dumps(obj, indent=2, ensure_ascii=False) + '\n',
        encoding='utf-8'
    )
    tmp.replace(p)


def prepare_engine():
    s = PILOT.read_text(encoding='utf-8')

    original = "    maskrow = next(rows(R / b['summary_csv']))"
    if s.count(original) != 1:
        raise ValueError('Pilot mask-selection code changed')

    replacement = '''    requested_mask = os.environ.get(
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
        raise ValueError('Unknown mask: ' + requested_mask)'''

    s = s.replace(original, replacement)

    old_audit = "    q = T / 'stage16d_equal164_pilot_audit.json'"
    if s.count(old_audit) != 1:
        raise ValueError('Pilot audit destination changed')

    s = s.replace(
        old_audit,
        '''    report['mask_engine_sha256'] = sha(Path(__file__))
    q = dest / (mid + '_audit.json')'''
    )

    old_status = "status='PILOT_COMPUTED_NOT_FULL_33'"
    if s.count(old_status) != 1:
        raise ValueError('Pilot status contract changed')

    s = s.replace(
        old_status,
        "status='EQUAL164_SINGLE_MASK_COMPUTED'"
    )

    if s.count('import csv\n') != 1:
        raise ValueError('Pilot imports changed')

    s = s.replace(
        'import csv\n', 'import os\nimport csv\n', 1
    )

    compile(s, str(ENGINE), 'exec')

    if ENGINE.exists():
        if ENGINE.read_text(encoding='utf-8') != s:
            raise ValueError(
                'Existing single-mask engine differs'
            )
    else:
        ENGINE.write_text(s, encoding='utf-8')

    print('ENGINE_SHA256:', sha(ENGINE), flush=True)


def verify_mask(mid, pilot=False):
    ap = PA if pilot else CP / (mid + '_audit.json')
    if not ap.is_file():
        return None

    a = json.loads(ap.read_text(encoding='utf-8'))
    expected = (
        'PILOT_COMPUTED_NOT_FULL_33'
        if pilot else 'EQUAL164_SINGLE_MASK_COMPUTED'
    )

    if (
        a.get('mask_id') != mid
        or a.get('status') != expected
        or a.get('scenarios') != 32
        or a.get('station_rows') != 3232
    ):
        raise ValueError('Audit mismatch: ' + mid)

    if not pilot:
        if a.get('mask_engine_sha256') != sha(ENGINE):
            raise ValueError('Engine hash mismatch: ' + mid)

    if (
        a['source_stage16cb_sha256'] != sha(CB)
        or a['source_stage16cc_sha256'] != sha(CC)
    ):
        raise ValueError('Source chain mismatch: ' + mid)

    p = R / a['scenario_file']
    q = R / a['station_file']

    if (
        not p.is_file()
        or not q.is_file()
        or sha(p) != a['scenario_sha256']
        or sha(q) != a['station_sha256']
    ):
        raise ValueError('Checkpoint hash mismatch: ' + mid)

    sr = read_csv(p)
    st = read_csv(q)

    if len(sr) != 32 or len(st) != 3232:
        raise ValueError('Checkpoint dimensions: ' + mid)

    if (
        {v['mask_id'] for v in sr} != {mid}
        or {v['mask_id'] for v in st} != {mid}
    ):
        raise ValueError('Mask identity mismatch: ' + mid)

    combinations = [
        (
            v['site_loss_fraction'],
            v['site_replicate'],
            v['ports_per_site'],
            v['vehicle_profile'],
            v['starting_soc']
        ) for v in sr
    ]
    if len(set(combinations)) != 32:
        raise ValueError('Duplicate scenario cells: ' + mid)

    for v in sr:
        if (
            int(v['holdout_pairs']) != 3096
            or v['holdout_used_for_fit'] != '0'
            or v['observed_outage'] != '0'
        ):
            raise ValueError('Scientific control mismatch: ' + mid)

        old = int(v['old_charging_feasible'])
        frozen = int(v['frozen_charging_feasible'])
        refit = int(v['refitted_charging_feasible'])

        if not (
            0 <= frozen <= old <= 3096
            and 0 <= refit <= 3096
        ):
            raise ValueError('Invalid feasibility bounds: ' + mid)

    return sr, st


def main():
    print('========== FROMNCHARGE 0.16C-D FULL ==========', flush=True)

    a = json.loads(CB.read_text(encoding='utf-8'))
    b = json.loads(CC.read_text(encoding='utf-8'))

    if (
        a['scenario_masks'] != 33
        or b['mask_count'] != 33
        or b['arcs_removed_per_mask'] != 164
    ):
        raise ValueError('Mask cohort changed')

    if sha(CB) != b['mask_audit_sha256']:
        raise ValueError('16CB/16CC audit chain mismatch')

    summary_path = R / a['summary_csv']
    if sha(summary_path) != a['summary_sha256']:
        raise ValueError('Mask summary hash changed')

    summary = read_csv(summary_path)
    mids = [v['mask_id'] for v in summary]

    if len(mids) != 33 or len(set(mids)) != 33:
        raise ValueError('Incomplete mask identities')

    if any(
        int(v['equal_directed_arc_budget']) != 164
        for v in summary
    ):
        raise ValueError('Unequal closure budget')

    CP.mkdir(exist_ok=True)
    prepare_engine()

    reused = 0
    computed = 0

    for index, mid in enumerate(mids, 1):
        existing = verify_mask(
            mid, pilot=(index == 1)
        )

        if existing is None and index == 1:
            existing = verify_mask(mid, pilot=False)

        if existing is not None:
            reused += 1
            print(
                f'[LIVE] MASK {index}/33 REUSED: {mid}',
                flush=True
            )
            continue

        print(
            f'[LIVE] MASK {index}/33 START: {mid}',
            flush=True
        )

        env = os.environ.copy()
        env['FNCHARGE_16D_MASK_ID'] = mid

        result = subprocess.run(
            [sys.executable, '-u', str(ENGINE)],
            cwd=str(R),
            env=env,
            check=False
        )

        if result.returncode != 0:
            raise RuntimeError(
                f'Mask {index}/33 failed '
                f'with exit {result.returncode}: {mid}'
            )

        if verify_mask(mid) is None:
            raise ValueError('Missing completed audit: ' + mid)

        computed += 1
        print(
            f'[LIVE] MASK {index}/33 VERIFIED: {mid}',
            flush=True
        )

    all_scenarios = []
    all_stations = []

    for index, mid in enumerate(mids, 1):
        result = verify_mask(
            mid, pilot=(index == 1)
        )
        if result is None:
            result = verify_mask(mid, pilot=False)
        if result is None:
            raise ValueError('Missing result: ' + mid)

        sr, st = result
        all_scenarios.extend(sr)
        all_stations.extend(st)

    if (
        len(all_scenarios) != 1056
        or len(all_stations) != 106656
        or len({v['mask_id'] for v in all_scenarios}) != 33
    ):
        raise ValueError('Full experiment dimensions mismatch')

    write_csv(OUT, all_scenarios)
    write_csv(STATIONS, all_stations)

    effects = [
        float(v['refit_vs_frozen_pp'])
        for v in all_scenarios
    ]

    report = {
        'stage': '0.16C-D',
        'status': 'EQUAL164_CHARGING_MISSION_SENSITIVITY_COMPLETED',
        'generated_utc': datetime.now(
            timezone.utc
        ).isoformat(),
        'mask_count': 33,
        'directed_arcs_per_mask': 164,
        'scenario_rows': len(all_scenarios),
        'station_outcome_rows': len(all_stations),
        'holdout_pairs_per_scenario': 3096,
        'reused_validated_masks': reused,
        'newly_computed_masks': computed,
        'source_stage16cb_audit_sha256': sha(CB),
        'source_stage16cc_audit_sha256': sha(CC),
        'engine_sha256': sha(ENGINE),
        'pilot_source_sha256': sha(PILOT),
        'scenario_file': str(OUT.relative_to(R)),
        'scenario_sha256': sha(OUT),
        'station_file': str(STATIONS.relative_to(R)),
        'station_sha256': sha(STATIONS),
        'refit_vs_frozen_min_pp': min(effects),
        'refit_vs_frozen_median_pp': statistics.median(effects),
        'refit_vs_frozen_max_pp': max(effects),
        'observed_emergency_ev_missions': False,
        'observed_road_outages': False,
        'training_incident_routes_recomputed': False,
        'raw_data_modified': False,
        'previous_results_modified': False,
        'manuscript_modified': False,
        'limitations': [
            'Counterfactual road and site closures',
            'Historical missions and unverified charging proxies',
            'Assumed vehicle, SOC and charger parameters',
            'Training incident routes held fixed',
            'Site masks are not independent statistical samples',
            'Station-cluster uncertainty deferred'
        ]
    }

    write_json(AUDIT, report)

    print('\n========== FINAL 0.16C-D FULL ==========', flush=True)
    for key in (
        'status',
        'mask_count',
        'directed_arcs_per_mask',
        'scenario_rows',
        'station_outcome_rows',
        'newly_computed_masks',
        'reused_validated_masks',
        'refit_vs_frozen_min_pp',
        'refit_vs_frozen_median_pp',
        'refit_vs_frozen_max_pp',
        'scenario_sha256',
        'station_sha256'
    ):
        print(key.upper() + ':', report[key], flush=True)

    print('AUDIT_SHA256:', sha(AUDIT))
    print('RAW_DATA_MODIFIED: NO')
    print('PREVIOUS_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('FULL_33_MASKS_COMPLETED: YES')
    print('========== REPORT END ==========', flush=True)


if __name__ == '__main__':
    main()
