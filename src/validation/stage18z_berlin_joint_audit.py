#!/usr/bin/env python3
import csv
import hashlib
import io
import json
import os
from pathlib import Path

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
XA = T / 'stage18x_berlin_fast_registry_site_loss_audit.json'
YA = T / 'stage18y_berlin_joint_road_registry_loss_pilot_audit.json'
OUT = T / 'stage18z_berlin_interaction_18_pairs.csv'
AUD = T / 'stage18z_berlin_joint_independent_audit.json'

def sha(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for block in iter(lambda: f.read(1048576), b''):
            h.update(block)
    return h.hexdigest()

def source(path, digest):
    p = (R / path).resolve()
    assert p.is_relative_to(R.resolve())
    assert p.is_file() and sha(p) == digest, ('SHA_FAIL', p)
    return p

def rows(p):
    with open(p, encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        assert reader.fieldnames
        assert len(set(reader.fieldnames)) == len(reader.fieldnames)
        result = list(reader)
    assert result
    assert all(
        None not in row and None not in row.values()
        for row in result
    )
    return result

def n(row, key):
    value = row[key]
    assert value and value.isdecimal(), ('NONINTEGER', key, value)
    return int(value)

def write_once(path, data):
    if path.exists():
        assert path.read_bytes() == data, ('OUTPUT_CONFLICT', str(path))
        return 'IDENTICAL_REUSED'
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return 'CREATED'

print('========== FROMNCHARGE STAGE 0.18Z ==========', flush=True)

x = json.loads(XA.read_text())
y = json.loads(YA.read_text())

assert x['status'] == (
    'BERLIN_17_REGISTERED_FAST_SITE_LOSS_DIRECTED_ACCESS_SCENARIOS_AUDITED'
)
assert y['status'] == (
    'BERLIN_35_PAIRED_ROAD_ENDPOINT_AND_FAST_REGISTRY_SITE_MASKS_AUDITED'
)
assert y['source_18x_audit_sha256'] == sha(XA)

X = source(x['results_csv'], x['results_sha256'])
Y = source(y['result_csv'], y['result_csv_sha256'])
assert y['source_18x_result_csv_sha256'] == sha(X)

for field, value in {
    'road_nodes': 529618,
    'directed_edges': 1011176,
    'undirected_endpoint_pair_proxy_count': 554389,
    'snap_valid_fast_registry_records': 693,
    'joint_cell_count': 35
}.items():
    assert int(y[field]) == value, ('AUDIT_FIELD', field)

old = {r['mask_id']: r for r in rows(X)}
new = {
    (r['road_mask_id'], r['site_mask_id']): r
    for r in rows(Y)
}

road = ['ROAD_0000BP_R00'] + [
    f'ROAD_{bp:04d}BP_R{k:02d}'
    for bp in (10, 50) for k in range(3)
]
site = ['L000_R00'] + [
    f'L090_R{k:02d}' for k in range(3)
] + ['L100_R00']

assert len(old) == 17
assert len(new) == 35
assert set(new) == {(a, b) for a in road for b in site}

road_info = {}

for (rd, dc), r in sorted(new.items()):
    count = n(r, 'nodes_with_directional_path')

    assert count + n(r, 'nodes_without_directional_path') == 529618
    assert (
        n(r, 'nodes_within_5km')
        <= n(r, 'nodes_within_10km')
        <= count
    )

    survivors = (
        693 if dc == 'L000_R00'
        else 0 if dc == 'L100_R00'
        else 70
    )
    assert n(r, 'surviving_registry_sources') == survivors
    assert n(r, 'unique_surviving_road_nodes') <= survivors

    assert r['actual_emergency_missions_observed'] == 'NO'
    assert r['operational_charger_service_observed'] == 'NO'

    old_reach = n(
        old[dc],
        'nodes_that_can_reach_fast_registry_proxy'
    )
    assert n(
        r, 'newly_unreachable_vs_intact_road_same_site_mask'
    ) == old_reach - count

    if rd == 'ROAD_0000BP_R00':
        assert count == old_reach
        assert n(r, 'nodes_within_5km') == n(
            old[dc], 'nodes_within_5km_directed'
        )
        assert n(r, 'nodes_within_10km') == n(
            old[dc], 'nodes_within_10km_directed'
        )

        for a, b in [
            ('median_distance_reachable_m', 'median_m_among_reachable'),
            ('p90_distance_reachable_m', 'p90_m_among_reachable')
        ]:
            assert (
                r[a] == old[dc][b] == ''
            ) or (
                r[a] and old[dc][b]
                and abs(float(r[a]) - float(old[dc][b])) < 0.0011
            ), (a, dc)
    else:
        assert count <= old_reach

    if dc == 'L100_R00':
        assert count == 0
        assert not r['median_distance_reachable_m']

    details = (
        n(r, 'road_endpoint_pair_loss_basis_points'),
        n(r, 'removed_endpoint_pair_proxies'),
        n(r, 'removed_directed_arcs')
    )

    if rd in road_info:
        assert road_info[rd] == details
    else:
        road_info[rd] = details

for rd, (bp, pairs, arcs) in road_info.items():
    assert pairs == 554389 * bp // 10000
    assert (
        (bp == 0 and arcs == 0)
        or (bp in (10, 50) and pairs <= arcs <= 2 * pairs)
    )

base = n(
    new[('ROAD_0000BP_R00', 'L000_R00')],
    'nodes_with_directional_path'
)
assert base == 518842

contrasts = []

for bp in (10, 50):
    for rp in range(3):
        rd = f'ROAD_{bp:04d}BP_R{rp:02d}'
        nr = n(
            new[(rd, 'L000_R00')],
            'nodes_with_directional_path'
        )

        for sp in range(3):
            dc = f'L090_R{sp:02d}'
            ns = n(
                new[('ROAD_0000BP_R00', dc)],
                'nodes_with_directional_path'
            )
            nj = n(
                new[(rd, dc)],
                'nodes_with_directional_path'
            )

            contrasts.append({
                'road_loss_bp': bp,
                'road_rep': rp,
                'site_loss_percent': 90,
                'site_rep': sp,
                'road_only_loss': base - nr,
                'site_only_loss': base - ns,
                'joint_loss': base - nj,
                'excess_vs_additive_nodes': nr + ns - base - nj
            })

example = next(
    z for z in contrasts
    if (
        z['road_loss_bp'],
        z['road_rep'],
        z['site_rep']
    ) == (50, 1, 1)
)

assert tuple(
    example[k] for k in (
        'road_only_loss',
        'site_only_loss',
        'joint_loss',
        'excess_vs_additive_nodes'
    )
) == (11815, 53, 18284, 6416)

stream = io.StringIO(newline='')
writer = csv.DictWriter(
    stream,
    fieldnames=list(contrasts[0]),
    lineterminator='\n'
)
writer.writeheader()
writer.writerows(contrasts)

output_status = write_once(
    OUT,
    stream.getvalue().encode()
)

values = [z['excess_vs_additive_nodes'] for z in contrasts]

print('REAL_35_JOINT_ROWS_CSV_RECONCILED: VERIFIED', flush=True)
print('FIVE_18X_BASELINES_RECONCILED: VERIFIED', flush=True)
print('SELECTED_6416_EXCESS_NODE_CONTRAST: VERIFIED', flush=True)
print(
    'ALL_18_CONTRASTS_POS_ZERO_NEG:',
    sum(v > 0 for v in values),
    sum(v == 0 for v in values),
    sum(v < 0 for v in values),
    flush=True
)
print(
    'ALL_18_CONTRASTS_MIN_MAX:',
    min(values),
    max(values),
    flush=True
)

audit = {
    'stage': '0.18Z',
    'status':
        'BERLIN_35_CSV_JOINT_CELLS_AND_18_INTERACTION_CONTRASTS_RECONCILED',
    'source_18x_audit_sha256': sha(XA),
    'source_18y_audit_sha256': sha(YA),
    'source_18x_csv_sha256': sha(X),
    'source_18y_csv_sha256': sha(Y),
    'source_out_csv': str(OUT.relative_to(R)),
    'source_out_sha256': sha(OUT),
    'contrasts': 18,
    'interaction_min': min(values),
    'interaction_max': max(values),
    'example': example,
    'limitations': {
        'csv_reconciled': True,
        'full_road_dijkstra_independently_rerun': False,
        'actual_charger_usable': False,
        'observed_emergency_missions': False,
        'observed_cascading_failures': False,
        'prior_data_modified': False,
        'manuscript_modified': False
    }
}

audit_status = write_once(
    AUD,
    (
        json.dumps(
            audit,
            ensure_ascii=False,
            sort_keys=True,
            indent=2
        ) + '\n'
    ).encode()
)

print('STATUS:', audit['status'])
print('INTERACTION_CSV:', output_status, 'SHA256:', sha(OUT))
print('AUDIT:', audit_status, 'SHA256:', sha(AUD))
print('SOURCE_DATA_MODIFIED: NO')
print('MANUSCRIPT_MODIFIED: NO')
print('========== REPORT END =========', flush=True)
