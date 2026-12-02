#!/usr/bin/env python3
"""FromNCharge 0.16C-F: balanced manuscript reporting audit.

Four equally weighted eight-mask road families form
the primary analysis. The additional q50_repeat
mask remains a diagnostic control.

All original research inputs are read-only.
"""
from collections import defaultdict, Counter
from pathlib import Path
from io import StringIO
import csv
import hashlib
import json
import statistics

import numpy as np

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'

D_AUD = T / 'stage16d_london_equal164_charge_mission_audit.json'
E_AUD = T / 'stage16e_london_station_cluster_audit.json'
CB_AUD = T / 'stage16cb_london_equal164_closure_audit.json'

OUT = T / 'stage16f_london_manuscript_ready_comparisons.csv'
REPORT = T / 'stage16f_london_manuscript_ready_audit.json'

SEED = 20261109
B = 2000

FOUR = (
    'original101',
    'corridor_q25',
    'corridor_q50',
    'corridor_q75'
)


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def load(p):
    with p.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def check(meta, key, hashkey):
    p = R / meta[key]
    if not p.exists() or sha(p) != meta[hashkey]:
        raise RuntimeError(
            'Source signature mismatch: ' + str(p)
        )
    return p


def write_if_new(p, data):
    if p.exists():
        if p.read_bytes() != data:
            raise RuntimeError(
                'Refusing to overwrite non-identical output: '
                + str(p)
            )
        return

    temp = p.with_name(p.name + '.tmp')
    temp.write_bytes(data)
    temp.replace(p)


def s_key(v):
    return (
        v['mask_id'],
        float(v['site_loss_fraction']),
        int(v['site_replicate']),
        int(v['ports_per_site']),
        v['vehicle_profile']
    )


def average(rows, field):
    return sum(
        float(r[field]) for r in rows
    ) / len(rows)


def main():
    print(
        '========== FROMNCHARGE 0.16C-F ==========',
        flush=True
    )

    d = json.loads(D_AUD.read_text())
    e = json.loads(E_AUD.read_text())
    cb = json.loads(CB_AUD.read_text())

    if d['status'] != (
        'EQUAL164_CHARGING_MISSION_SENSITIVITY_COMPLETED'
    ):
        raise RuntimeError('Stage16D not complete')

    if e['status'] != (
        'STATION_CLUSTER_PAIRED_SENSITIVITY_COMPLETED'
    ):
        raise RuntimeError('Stage16E not complete')

    if (
        d['mask_count'],
        d['scenario_rows'],
        d['station_outcome_rows']
    ) != (33, 1056, 106656):
        raise RuntimeError('Stage16D dimensions changed')

    if (
        e['road_masks'],
        e['scenario_cells'],
        e['station_clusters']
    ) != (33, 1056, 101):
        raise RuntimeError('Stage16E dimensions changed')

    if sha(D_AUD) != e['source_16d_audit_sha256']:
        raise RuntimeError('16D/16E lineage mismatch')

    for audit in (d, e):
        if any(audit.get(x) for x in (
            'source_data_modified',
            'previous_results_modified',
            'manuscript_modified'
        )):
            raise RuntimeError('Upstream mutation flag')

    scen = load(check(
        d, 'scenario_file', 'scenario_sha256'
    ))
    stations = load(check(
        d, 'station_file', 'station_sha256'
    ))
    robustness = load(check(
        e, 'output_csv', 'output_sha256'
    ))
    msummary = load(check(
        cb, 'summary_csv', 'summary_sha256'
    ))
    mrows = load(check(
        cb, 'mask_csv', 'mask_csv_sha256'
    ))

    if (
        len(scen), len(stations), len(robustness)
    ) != (1056, 106656, 86):
        raise RuntimeError('Input row count mismatch')

    family = {
        v['mask_id']: v['road_variant']
        for v in msummary
    }

    if (
        len(family) != 33
        or set(family) != {
            v['mask_id'] for v in scen
        }
    ):
        raise RuntimeError('Mask identity mismatch')

    expected = Counter({
        **{v: 8 for v in FOUR},
        'corridor_q50_repeat': 1
    })

    if Counter(family.values()) != expected:
        raise RuntimeError(
            'Noncanonical mask-family balance'
        )

    closure = defaultdict(list)

    for r in mrows:
        closure[r['mask_id']].append((
            int(r['source_graph_node_index']),
            int(r['target_graph_node_index']),
            int(r['directed_arc_count_at_pair'])
        ))

    topology = defaultdict(list)

    for mid, edges in closure.items():
        if (
            sum(n for _, _, n in edges) != 164
            or len(set(edges)) != len(edges)
        ):
            raise RuntimeError(
                'Closure budget mismatch: ' + mid
            )

        signature = hashlib.sha256(
            json.dumps(
                sorted(edges), separators=(',', ':')
            ).encode()
        ).hexdigest()

        topology[signature].append(mid)

    if set(closure) != set(family):
        raise RuntimeError(
            'Closure and summary identities differ'
        )

    duplicate_groups = [
        value for value in topology.values()
        if len(value) > 1
    ]

    data = {}

    for r in scen:
        k = s_key(r)

        if (
            k in data
            or family[k[0]] != r['road_variant']
        ):
            raise RuntimeError(
                'Scenario duplicate or family mismatch'
            )

        if (
            int(r['holdout_pairs']) != 3096
            or r['holdout_used_for_fit'] != '0'
            or r['observed_outage'] != '0'
        ):
            raise RuntimeError(
                'Scientific design flags changed'
            )

        old, frozen, refit = (
            int(r[c]) for c in (
                'old_charging_feasible',
                'frozen_charging_feasible',
                'refitted_charging_feasible'
            )
        )

        nocharge = int(r['new_nocharge_feasible'])

        if not (
            0 <= nocharge <= frozen <= old <= 3096
            and nocharge <= refit <= 3096
        ):
            raise RuntimeError(
                'Feasibility bounds broken'
            )

        delta = 100 * (refit - frozen) / 3096

        if abs(
            delta - float(r['refit_vs_frozen_pp'])
        ) > 2e-6:
            raise RuntimeError(
                'Contrast rounding mismatch'
            )

        if k[1] == 1.0 and refit != frozen:
            raise RuntimeError(
                '100% site-loss null control failed'
            )

        data[k] = r

    if len(data) != 1056:
        raise RuntimeError('Scenario panel incomplete')

    station_panel = defaultdict(dict)
    weights = {}

    for r in stations:
        k = s_key(r)
        name = r['station_name']

        if (
            k not in data
            or name in station_panel[k]
        ):
            raise RuntimeError(
                'Unmatched or repeated station'
            )

        n = int(r['holdout_pairs'])

        vals = tuple(
            int(r[c]) for c in (
                'old_feasible',
                'frozen_feasible',
                'refitted_feasible'
            )
        )

        if (
            n < 0
            or any(v < 0 or v > n for v in vals)
        ):
            raise RuntimeError(
                'Invalid station feasibility'
            )

        if name in weights and weights[name] != n:
            raise RuntimeError(
                'Station cohort changed'
            )

        weights[name] = n
        station_panel[k][name] = vals

    names = sorted(weights)

    if (
        len(names) != 101
        or sum(weights.values()) != 3096
    ):
        raise RuntimeError('Station cohort mismatch')

    deltas = np.zeros(
        (len(names), 3), dtype=np.float64
    )
    primary_count = 0

    for k, r in data.items():
        panel = station_panel[k]

        if (
            len(panel) != 101
            or set(panel) != set(names)
        ):
            raise RuntimeError(
                'Incomplete station panel'
            )

        arr = np.asarray(
            [panel[n] for n in names],
            dtype=np.float64
        )

        totals = list(
            map(int, arr.sum(axis=0))
        )
        expected_totals = [
            int(r[c]) for c in (
                'old_charging_feasible',
                'frozen_charging_feasible',
                'refitted_charging_feasible'
            )
        ]

        if totals != expected_totals:
            raise RuntimeError(
                'Station/scenario reconciliation failed'
            )

        if family[k[0]] in FOUR:
            primary_count += 1

            deltas += np.column_stack((
                arr[:, 2] - arr[:, 1],
                arr[:, 1] - arr[:, 0],
                arr[:, 2] - arr[:, 0]
            ))

    if primary_count != 1024:
        raise RuntimeError(
            'Balanced four-family panel incomplete'
        )

    deltas /= primary_count

    raw_weights = np.asarray(
        [weights[n] for n in names],
        dtype=np.float64
    )

    point = (
        100 * deltas.sum(axis=0)
        / raw_weights.sum()
    )

    rng = np.random.default_rng(SEED)
    resample = rng.integers(
        0, 101, size=(B, 101)
    )

    den = raw_weights[resample].sum(axis=1)

    if np.any(den <= 0):
        raise RuntimeError(
            'Invalid bootstrap denominator'
        )

    draws = (
        100 * deltas[resample].sum(axis=1)
        / den[:, None]
    )

    low = np.quantile(draws, .025, axis=0)
    high = np.quantile(draws, .975, axis=0)

    full_effect = average(
        scen, 'refit_vs_frozen_pp'
    )

    if abs(
        full_effect
        - float(e['overall_refit_minus_frozen_pp'])
    ) > 2e-6:
        raise RuntimeError(
            '16E overall mean not reproduced'
        )

    primary = [
        r for r in scen
        if r['road_variant'] in FOUR
    ]

    if abs(
        point[0]
        - average(primary, 'refit_vs_frozen_pp')
    ) > 2e-6:
        raise RuntimeError(
            'Balanced primary effect mismatch'
        )

    print(
        '[LIVE] 33 closure budgets verified',
        flush=True
    )
    print(
        '[LIVE] 1056 scenario/101-station totals verified',
        flush=True
    )
    print(
        '[LIVE] Four-family balanced bootstrap completed',
        flush=True
    )

    grouped = {
        ('all33', 'ALL', 'ALL'): scen,
        ('primary32', 'ALL', 'ALL'): primary
    }

    for f in (*FOUR, 'corridor_q50_repeat'):
        grouped[('family', f, 'ALL')] = [
            r for r in scen
            if r['road_variant'] == f
        ]

    for loss in (0., .5, .9, 1.):
        grouped[('loss', 'ALL', loss)] = [
            r for r in primary
            if float(r['site_loss_fraction']) == loss
        ]

        for f in FOUR:
            grouped[('family_loss', f, loss)] = [
                r for r in primary
                if (
                    float(r['site_loss_fraction']) == loss
                    and r['road_variant'] == f
                )
            ]

    for profile in ('scenario_M', 'scenario_H'):
        grouped[('profile', 'ALL', profile)] = [
            r for r in primary
            if r['vehicle_profile'] == profile
        ]

    family_16e = {
        r['road_variant']: r
        for r in robustness
        if r['level'] == (
            'ROAD_FAMILY_ALL_SITE_SETTINGS'
        )
    }

    if len(family_16e) != 5:
        raise RuntimeError(
            '16E family summary incomplete'
        )

    records = []

    for (level, f, setting), group in grouped.items():
        if not group:
            raise RuntimeError('Empty result group')

        effects = [
            100 * (
                int(r['refitted_charging_feasible'])
                - int(r['frozen_charging_feasible'])
            ) / 3096
            for r in group
        ]

        counts = Counter(
            1 if x > 0 else (-1 if x < 0 else 0)
            for x in effects
        )

        record = dict(
            level=level,
            road_variant=f,
            setting=setting,
            road_masks=len({
                r['mask_id'] for r in group
            }),
            scenario_cells=len(group),
            refit_minus_frozen_mean_pp=round(
                statistics.mean(effects), 6
            ),
            refit_minus_frozen_median_pp=round(
                statistics.median(effects), 6
            ),
            frozen_minus_old_mean_pp=round(
                statistics.mean(
                    100 * (
                        int(r['frozen_charging_feasible'])
                        - int(r['old_charging_feasible'])
                    ) / 3096
                    for r in group
                ), 6
            ),
            refit_minus_old_mean_pp=round(
                statistics.mean(
                    100 * (
                        int(r['refitted_charging_feasible'])
                        - int(r['old_charging_feasible'])
                    ) / 3096
                    for r in group
                ), 6
            ),
            positive_scenarios=counts[1],
            zero_scenarios=counts[0],
            negative_scenarios=counts[-1],
            min_newly_unreachable=min(
                int(r['unreachable_pairs'])
                for r in group
            ),
            max_newly_unreachable=max(
                int(r['unreachable_pairs'])
                for r in group
            )
        )

        if level == 'family':
            expected_effect = float(
                family_16e[f]['refit_minus_frozen_pp']
            )

            if abs(
                record['refit_minus_frozen_mean_pp']
                - expected_effect
            ) > 2e-6:
                raise RuntimeError(
                    '16E family mismatch: ' + f
                )

        records.append(record)

    buffer = StringIO()
    writer = csv.DictWriter(
        buffer, fieldnames=list(records[0])
    )
    writer.writeheader()
    writer.writerows(records)

    write_if_new(
        OUT, buffer.getvalue().encode('utf-8')
    )

    report = {
        'stage': '0.16C-F',
        'status': 'BALANCED_FAMILY_AND_TOPOLOGY_REPORT_AUDITED',
        'upstream_16d_audit_sha256': sha(D_AUD),
        'upstream_16e_audit_sha256': sha(E_AUD),
        'upstream_16cb_audit_sha256': sha(CB_AUD),
        'mask_count': 33,
        'primary_road_masks': 32,
        'control_masks': 1,
        'unique_topological_masks': len(topology),
        'exact_duplicate_mask_id_groups': duplicate_groups,
        'source_scenarios': len(scen),
        'primary_scenarios': primary_count,
        'source_station_rows': len(stations),
        'primary_station_clusters': len(names),
        'primary_cluster_bootstraps': B,
        'bootstrap_seed': SEED,
        'all33_refit_minus_frozen_mean_pp': round(
            full_effect, 6
        ),
        'primary32_refit_minus_frozen_mean_pp': round(
            float(point[0]), 6
        ),
        'primary32_cluster_p025_pp': round(
            float(low[0]), 6
        ),
        'primary32_cluster_p975_pp': round(
            float(high[0]), 6
        ),
        'primary32_frozen_minus_old_mean_pp': round(
            float(point[1]), 6
        ),
        'primary32_refit_minus_old_mean_pp': round(
            float(point[2]), 6
        ),
        'primary32_refit_minus_old_cluster_p025_pp': round(
            float(low[2]), 6
        ),
        'primary32_refit_minus_old_cluster_p975_pp': round(
            float(high[2]), 6
        ),
        'report_csv': str(OUT.relative_to(R)),
        'report_csv_sha256': sha(OUT),
        'observed_outages': False,
        'observed_emergency_ev_missions': False,
        'inference_scope': (
            'Conditional paired station-cluster '
            'sensitivity for fixed scenario cells'
        ),
        'primary_vs_control_rule': (
            'Four eight-mask families form the '
            'primary analysis; q50_repeat is diagnostic'
        ),
        'raw_data_modified': False,
        'previous_results_modified': False,
        'manuscript_modified': False
    }

    write_if_new(
        REPORT,
        (
            json.dumps(
                report,
                indent=2,
                ensure_ascii=False
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '\n========== BALANCED FAMILY RESULTS ==========',
        flush=True
    )

    for r in records:
        if r['level'] == 'family':
            print(
                'FAMILY:', r['road_variant'],
                '| MASKS:', r['road_masks'],
                '| REFIT_PP:',
                r['refit_minus_frozen_mean_pp'],
                '| NEGATIVE:',
                r['negative_scenarios'],
                flush=True
            )

    for r in records:
        if r['level'] == 'loss':
            print(
                'SITE_LOSS:', r['setting'],
                '| PRIMARY_REFIT_PP:',
                r['refit_minus_frozen_mean_pp'],
                flush=True
            )

    print(
        '\n========== FINAL 0.16C-F ==========',
        flush=True
    )

    for k in (
        'status',
        'mask_count',
        'primary_road_masks',
        'unique_topological_masks',
        'source_scenarios',
        'primary_scenarios',
        'source_station_rows',
        'all33_refit_minus_frozen_mean_pp',
        'primary32_refit_minus_frozen_mean_pp',
        'primary32_cluster_p025_pp',
        'primary32_cluster_p975_pp',
        'primary32_frozen_minus_old_mean_pp',
        'primary32_refit_minus_old_mean_pp'
    ):
        print(
            k.upper() + ':',
            report[k],
            flush=True
        )

    print(
        'EXACT_DUPLICATE_MASK_GROUPS:',
        report['exact_duplicate_mask_id_groups'],
        flush=True
    )
    print('RESULT_CSV_SHA256:', sha(OUT))
    print('AUDIT_SHA256:', sha(REPORT))
    print('SITE_AND_ROAD_MASKS_TREATED_AS_INDEPENDENT: NO')
    print('RAW_DATA_MODIFIED: NO')
    print('PREVIOUS_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END ==========', flush=True)


if __name__ == '__main__':
    main()
