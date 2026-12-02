#!/usr/bin/env python3
"""FromNCharge 0.16C-G: audited manuscript text preparation."""
import csv
import hashlib
import json
import os
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'
FRAG_DIR = ROOT / 'results/manuscript_fragments'
FRAG = FRAG_DIR / 'stage16g_london_equal164_results.tex'
AUDIT = T / 'stage16g_london_manuscript_bridge_audit.json'


def digest(p):
    h = hashlib.sha256()
    with p.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1048576), b''):
            h.update(chunk)
    return h.hexdigest()


def audit(name, expected):
    p = T / name
    d = json.loads(p.read_text(encoding='utf-8'))
    if d.get('status') != expected:
        raise RuntimeError('Audit status mismatch: ' + name)
    return p, d


def close(label, actual, expected):
    if abs(actual - expected) > 0.000003:
        raise RuntimeError(
            f'Value mismatch for {label}: {actual} / {expected}'
        )


def save(p, text):
    content = text.encode('utf-8')
    if p.exists():
        if p.read_bytes() != content:
            raise RuntimeError(
                'Refusing overwrite of different output: ' + str(p)
            )
        return 'IDENTICAL_REUSED'
    tmp = p.with_name(p.name + '.tmp')
    tmp.write_bytes(content)
    tmp.replace(p)
    return 'CREATED'


def main():
    print('========== FROMNCHARGE 0.16C-G ==========', flush=True)

    pd, d = audit(
        'stage16d_london_equal164_charge_mission_audit.json',
        'EQUAL164_CHARGING_MISSION_SENSITIVITY_COMPLETED'
    )
    pe, e = audit(
        'stage16e_london_station_cluster_audit.json',
        'STATION_CLUSTER_PAIRED_SENSITIVITY_COMPLETED'
    )
    pf, f = audit(
        'stage16f_london_manuscript_ready_audit.json',
        'BALANCED_FAMILY_AND_TOPOLOGY_REPORT_AUDITED'
    )

    if digest(pd) != e['source_16d_audit_sha256']:
        raise RuntimeError('16D/16E lineage mismatch')

    if (
        digest(pd) != f['upstream_16d_audit_sha256']
        or digest(pe) != f['upstream_16e_audit_sha256']
    ):
        raise RuntimeError('16F lineage mismatch')

    if (
        f['mask_count'],
        f['primary_road_masks'],
        f['primary_scenarios'],
        f['source_station_rows']
    ) != (33, 32, 1024, 106656):
        raise RuntimeError('Unexpected study dimensions')

    if (
        f['unique_topological_masks'] != 33
        or f['exact_duplicate_mask_id_groups']
    ):
        raise RuntimeError('Topological mask mismatch')

    comparison = ROOT / f['report_csv']
    if digest(comparison) != f['report_csv_sha256']:
        raise RuntimeError('Comparison file hash mismatch')

    with comparison.open(
        encoding='utf-8-sig', newline=''
    ) as file:
        records = list(csv.DictReader(file))

    def get(level, road='ALL', setting='ALL'):
        found = [
            r for r in records
            if (
                r['level'] == level
                and r['road_variant'] == road
                and r['setting'] == setting
            )
        ]
        if len(found) != 1:
            raise RuntimeError(
                f'Missing or duplicate comparison: {level}/{road}/{setting}'
            )
        return found[0]

    primary = get('primary32')
    all33 = get('all33')

    close(
        'primary mean',
        float(primary['refit_minus_frozen_mean_pp']),
        float(f['primary32_refit_minus_frozen_mean_pp'])
    )
    close(
        'all33 mean',
        float(all33['refit_minus_frozen_mean_pp']),
        float(f['all33_refit_minus_frozen_mean_pp'])
    )
    close(
        'frozen loss',
        float(primary['frozen_minus_old_mean_pp']),
        float(f['primary32_frozen_minus_old_mean_pp'])
    )
    close(
        'refitted loss',
        float(primary['refit_minus_old_mean_pp']),
        float(f['primary32_refit_minus_old_mean_pp'])
    )
    close(
        'paired decomposition',
        float(f['primary32_frozen_minus_old_mean_pp'])
        + float(f['primary32_refit_minus_frozen_mean_pp']),
        float(f['primary32_refit_minus_old_mean_pp'])
    )

    families = (
        'original101',
        'corridor_q25',
        'corridor_q50',
        'corridor_q75'
    )
    gains = {}

    for name in families:
        r = get('family', name)
        if (
            int(r['road_masks']),
            int(r['scenario_cells'])
        ) != (8, 256):
            raise RuntimeError('Unbalanced family: ' + name)
        gains[name] = float(r['refit_minus_frozen_mean_pp'])

    control = get('family', 'corridor_q50_repeat')
    if (
        int(control['road_masks']),
        int(control['scenario_cells'])
    ) != (1, 32):
        raise RuntimeError('Diagnostic mask mismatch')

    losses = {}

    for fraction in ('0.0', '0.5', '0.9', '1.0'):
        r = get('loss', 'ALL', fraction)
        losses[fraction] = float(
            r['refit_minus_frozen_mean_pp']
        )

    if losses['1.0'] != 0:
        raise RuntimeError('100% site-loss control failed')

    loss_frozen = abs(
        float(f['primary32_frozen_minus_old_mean_pp'])
    )
    loss_refitted = abs(
        float(f['primary32_refit_minus_old_mean_pp'])
    )
    recovery = float(
        f['primary32_refit_minus_frozen_mean_pp']
    )
    low = float(f['primary32_cluster_p025_pp'])
    high = float(f['primary32_cluster_p975_pp'])

    text = (
        r'\subsubsection{Equal-budget road closures and charger reassignment}'
        + '\n'
        + r'\label{sec:london_equal164_reassignment}'
        + '\n'
        + 'Under a fixed budget of 164 removed directed road arcs '
        'per mask, four closure families with eight masks each '
        '(32 topologically distinct primary masks) were evaluated '
        'across 1,024 paired operational scenario cells. '
        'Each cell was assessed using the same 3,096 held-out '
        'London station--incident pairs. Relative to intact-network '
        'charging assignments under the corresponding site-availability '
        'conditions, retaining the original assignments after road '
        'closures reduced modeled joint mission feasibility by '
        f'{loss_frozen:.6f} percentage points on average. '
        'Reoptimizing the charger assignments using the training '
        'cohort reduced the average deficit to '
        f'{loss_refitted:.6f} percentage points, '
        'corresponding to a paired mean recovery of '
        f'{recovery:.6f} percentage points. '
        'The conditional paired station-cluster resampling interval '
        '(2,000 resamples of 101 stations; 2.5th--97.5th percentiles) '
        f'was {low:.6f}--{high:.6f} percentage points. '
        'Road and charger-site loss masks remained fixed.'
        + '\n\n'
        + 'Across the four closure families, fixed-design mean '
        'reassignment gains were '
        f'{gains["original101"]:.6f} (original101), '
        f'{gains["corridor_q25"]:.6f} (corridor\\_q25), '
        f'{gains["corridor_q50"]:.6f} (corridor\\_q50), and '
        f'{gains["corridor_q75"]:.6f} (corridor\\_q75) '
        'percentage points. For assumed charger-site losses of '
        r'0\%, 50\%, 90\%, and 100\%, '
        'the primary-design mean gains were '
        f'{losses["0.0"]:.6f}, {losses["0.5"]:.6f}, '
        f'{losses["0.9"]:.6f}, and {losses["1.0"]:.6f} '
        'percentage points, respectively. '
        'The additional corridor\\_q50\\_repeat mask was retained '
        'as a diagnostic control and excluded from the balanced '
        'primary aggregate; all 33 masks had distinct directed-edge '
        'configurations. The scenarios represent counterfactual '
        'road closures, charger availability, and assumed vehicle '
        'parameters, rather than observed electric emergency-vehicle '
        'missions or actual road failures. Therefore, these '
        'intervals quantify conditional station-level sensitivity '
        'and should not be interpreted as population-level '
        'confidence intervals or causal effects of real outages.'
        + '\n'
    )

    FRAG_DIR.mkdir(parents=True, exist_ok=True)
    result = save(FRAG, text)

    candidates = []
    excluded = {
        '.venv', 'venv', '.git', 'data', 'results',
        'node_modules', '__pycache__', 'cache', 'tmp'
    }

    for base, dirs, files in os.walk(ROOT):
        relative = Path(base).relative_to(ROOT)

        if len(relative.parts) >= 6:
            dirs[:] = []
            continue

        dirs[:] = [
            name for name in dirs
            if name not in excluded
        ]

        for name in files:
            if name.lower().endswith('.tex'):
                p = Path(base) / name
                candidates.append((
                    str(p.relative_to(ROOT)),
                    p.stat().st_size
                ))

    candidates.sort()

    report = {
        'stage': '0.16C-G',
        'status': 'AUDITED_LATEX_FRAGMENT_PREPARED',
        'source_16d_sha256': digest(pd),
        'source_16e_sha256': digest(pe),
        'source_16f_sha256': digest(pf),
        'source_16f_csv_sha256': digest(comparison),
        'primary_masks': 32,
        'primary_scenarios': 1024,
        'station_clusters': 101,
        'latex_fragment': str(FRAG.relative_to(ROOT)),
        'latex_sha256': digest(FRAG),
        'manuscript_candidates': candidates,
        'raw_data_modified': False,
        'previous_results_modified': False,
        'prism_manuscript_modified': False
    }

    save(
        AUDIT,
        json.dumps(
            report, indent=2, ensure_ascii=False
        ) + '\n'
    )

    print('SOURCE_LINEAGE: PASSED')
    print('PAIRED_DECOMPOSITION: PASSED')
    print('BALANCED_PRIMARY_MASKS: 32')
    print('PRIMARY_SCENARIOS: 1024')
    print('LATEX_FRAGMENT_STATUS:', result)
    print('LATEX_FRAGMENT:', FRAG.relative_to(ROOT))
    print('LATEX_SHA256:', digest(FRAG))
    print('MANUSCRIPT_CANDIDATES:', len(candidates))

    for name, size in candidates[:25]:
        print('TEX_CANDIDATE:', name, 'BYTES:', size)

    print('RAW_DATA_MODIFIED: NO')
    print('PREVIOUS_RESULTS_MODIFIED: NO')
    print('PRISM_MANUSCRIPT_MODIFIED: NO')
    print('STATUS: AUDITED_LATEX_FRAGMENT_PREPARED')
    print('========== FINAL 0.16C-G ==========', flush=True)


if __name__ == '__main__':
    main()
