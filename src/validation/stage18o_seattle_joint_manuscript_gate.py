#!/usr/bin/env python3
"""FromNCharge 0.18O: paired DC-energy mechanism + Turkish manuscript milestone.

Independent audit of 0% versus 90% DC loss for matched 1024-event pilot.
Existing manuscript is NOT opened, overwritten or auto-edited.
"""
import csv
import hashlib
import io
import json
import math
import statistics
from collections import Counter, defaultdict
from pathlib import Path

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
M_DIR = R / 'results/manuscript'

SOURCES = {
    'g': (
        T/'stage18g_seattle_directed_roundtrip_audit.json',
        'SEATTLE_33_STATION_1024_INCIDENT_DIRECTED_ROUNDTRIP_PILOT_AUDITED'
    ),
    'h': (
        T/'stage18h_seattle_energy_envelope_audit.json',
        'SEATTLE_24_SCENARIO_TRANSFERRED_ENERGY_ENVELOPE_PILOT_AUDITED'
    ),
    'j': (
        T/'stage18j_seattle_disruption_design_audit.json',
        'SEATTLE_DC_PROXY_AND_PAIRED_DISRUPTION_DESIGN_AUDITED'
    ),
    'k': (
        T/'stage18k_seattle_physical_road_mask_audit.json',
        'SEATTLE_PHYSICAL_ROAD_MASK_DESIGN_AUDITED'
    ),
    'l': (
        T/'stage18l_seattle_road_disruption_audit.json',
        'SEATTLE_SEVEN_PHYSICAL_ROAD_MASK_DIRECTED_ENERGY_PILOT_AUDITED'
    ),
    'm': (
        T/'stage18m_seattle_joint_topology_audit.json',
        'SEATTLE_119_JOINT_ROAD_DC_TOPOLOGY_OPPORTUNITY_AUDITED'
    ),
    'n': (
        T/'stage18n_seattle_joint_energy_independent_audit.json',
        'SEATTLE_119_JOINT_CELL_ARRIVAL_RESERVE_EFFECTS_INDEPENDENTLY_AUDITED'
    ),
}

PAIRED = T / 'stage18o_seattle_dc_loss_source_shift_paired.csv'
TEX = M_DIR / 'stage18o_seattle_validated_results_TR_draft.tex'
AUDIT = T / 'stage18o_seattle_joint_mechanism_milestone_audit.json'

FOCUS = [
    ('scenario_M', .20, 90),
    ('scenario_H', .25, 90)
]


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(1048576), b''):
            h.update(block)
    return h.hexdigest()


def load():
    docs = {}

    for name, (p, status) in SOURCES.items():
        if not p.is_file():
            raise RuntimeError('Missing source: ' + str(p))

        obj = json.loads(p.read_text(encoding='utf-8'))

        if obj.get('status') != status:
            raise RuntimeError('Audit status mismatch: ' + name)

        docs[name] = obj

    checks = [
        (docs['h']['source_18g_audit_sha256'], sha(SOURCES['g'][0])),
        (docs['m']['source_18h_sha256'], sha(SOURCES['h'][0])),
        (docs['m']['source_18j_sha256'], sha(SOURCES['j'][0])),
        (docs['m']['source_18k_sha256'], sha(SOURCES['k'][0])),
        (docs['m']['source_18l_sha256'], sha(SOURCES['l'][0])),
        (docs['n']['upstream_18m_audit_sha256'], sha(SOURCES['m'][0])),
        (docs['n']['upstream_18l_audit_sha256'], sha(SOURCES['l'][0])),
        (docs['n']['upstream_18h_audit_sha256'], sha(SOURCES['h'][0])),
    ]

    if any(a != b for a, b in checks):
        raise RuntimeError('Upstream audit SHA256 mismatch')

    if (
        int(docs['n']['event_rows_validated']) != 121856
        or int(docs['n']['scenario_split_rows_validated']) != 8568
        or int(docs['n']['paired_0_vs_90_focus_rows']) != 42
    ):
        raise RuntimeError('0.18N evidence dimensions changed')

    return docs


def checked_path(relative, expected):
    p = R / relative

    if not p.is_file() or sha(p) != expected:
        raise RuntimeError('Input file SHA256 mismatch: ' + str(p))

    return p


def read_csv(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def save_immutable(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)

    if path.exists():
        if path.read_bytes() != data:
            raise RuntimeError(
                'Refusing to overwrite changed file: ' + str(path)
            )
        return 'IDENTICAL_REUSED'

    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(data)
    tmp.replace(path)

    return 'CREATED'


def csv_bytes(rows):
    if not rows:
        raise RuntimeError('No output rows')

    buf = io.StringIO(newline='')
    writer = csv.DictWriter(
        buf,
        fieldnames=list(rows[0]),
        lineterminator='\n'
    )
    writer.writeheader()
    writer.writerows(rows)

    return buf.getvalue().encode('utf-8')


def yes(r):
    return r['postincident_dc_opportunity'] == 'YES'


def safe(r, cfg, soc, dwell):
    if not yes(r):
        return False

    capacity = float(cfg['battery_kwh'])
    reserve = float(cfg['reserve_soc_fraction'])
    traction = float(cfg['traction_kwh_per_km'])
    aux = float(cfg['scene_aux_kw']) * dwell / 60

    energy = (
        float(r['station_incident_dc_precharge_path_m'])
        * traction / 1000
        + aux
    )

    return energy <= capacity * (soc - reserve) + .00001


def median(values):
    return (
        float(statistics.median(values))
        if values else math.nan
    )


def fmt(value, decimals=3):
    return (
        ''
        if not math.isfinite(value)
        else f'{value:.{decimals}f}'
    )


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18O ==========',
        flush=True
    )

    d = load()
    m, n, j, h = d['m'], d['n'], d['j'], d['h']

    masks = json.loads(
        checked_path(
            j['dc_mask_json'],
            j['dc_mask_json_sha256']
        ).read_text(encoding='utf-8')
    )['masks']

    zero = [
        x for x in masks
        if float(x['target_loss_fraction']) == 0
    ]

    ninety = [
        x for x in masks
        if float(x['target_loss_fraction']) == .9
    ]

    if len(zero) != 1 or len(ninety) != 3:
        raise RuntimeError('DC loss design mismatch')

    baseline_id = zero[0]['mask_id']

    reps = {
        int(x['replicate']): x['mask_id']
        for x in ninety
    }

    if set(reps) != {0, 1, 2}:
        raise RuntimeError('DC replica IDs mismatch')

    prior_paired = read_csv(
        checked_path(
            n['paired_focus_csv'],
            n['paired_focus_sha256']
        )
    )

    old = {}

    for x in prior_paired:
        key = (
            x['road_mask_id'],
            int(x['site_replicate']),
            x['profile']
        )

        if key in old:
            raise RuntimeError('Repeated 18N focus comparison')

        old[key] = x

    if len(old) != 42:
        raise RuntimeError('Expected 42 prior comparisons')

    focus_sites = {
        baseline_id,
        *reps.values()
    }

    by_cell = defaultdict(dict)
    counter = 0

    event_file = checked_path(
        m['event_csv'],
        m['event_sha256']
    )

    with event_file.open(
        encoding='utf-8-sig',
        newline=''
    ) as f:
        for r in csv.DictReader(f):
            counter += 1

            mid = r['road_mask_id']
            sid = r['site_mask_id']

            if sid not in focus_sites:
                continue

            eid = r['incident_number']

            if eid in by_cell[(mid, sid)]:
                raise RuntimeError('Duplicate joint event')

            by_cell[(mid, sid)][eid] = r

    if (
        counter != 121856
        or len(by_cell) != 28
        or any(len(v) != 1024 for v in by_cell.values())
    ):
        raise RuntimeError('0.18M event matrix changed')

    print(
        'UPSTREAM_18G_TO_18N_SHA256_AND_121856_EVENT_ROWS: VERIFIED',
        flush=True
    )

    rows = []

    for road in sorted({key[0] for key in by_cell}):
        base = by_cell[(road, baseline_id)]

        for rep in range(3):
            lost = by_cell[(road, reps[rep])]

            if base.keys() != lost.keys():
                raise RuntimeError('Unmatched paired incident identities')

            additional_distances = []
            changed_source = 0
            positive_distance = 0
            baseline_sources = Counter()
            remaining_sources = Counter()

            for eid in base:
                a, b = base[eid], lost[eid]

                if a['temporal_split'] != b['temporal_split']:
                    raise RuntimeError('Temporal split mismatch')

                if (
                    a['adapted_station_proxy']
                    != b['adapted_station_proxy']
                ):
                    raise RuntimeError(
                        'Station changed under site-only loss'
                    )

                if not yes(a) and yes(b):
                    raise RuntimeError(
                        'Site loss increased topology reachability'
                    )

                if yes(a):
                    baseline_sources[
                        a['nearest_eligible_dc_source_id']
                    ] += 1

                if yes(b):
                    if not yes(a):
                        raise RuntimeError(
                            'Site opportunity appeared under loss'
                        )

                    remaining_sources[
                        b['nearest_eligible_dc_source_id']
                    ] += 1

                    da = float(a['incident_to_eligible_dc_m'])
                    db = float(b['incident_to_eligible_dc_m'])

                    if db < da - .002:
                        raise RuntimeError(
                            'Site loss shortened nearest DC route'
                        )

                    source_changed = (
                        a['nearest_eligible_dc_source_id']
                        != b['nearest_eligible_dc_source_id']
                    )

                    changed_source += int(source_changed)

                    delta = max(0, db - da)

                    if delta > .002:
                        positive_distance += 1

                    additional_distances.append(delta)

            for profile, soc, dwell in FOCUS:
                cfg = h['profiles'][profile]

                safe0 = sum(
                    safe(x, cfg, soc, dwell)
                    for x in base.values()
                )

                safe90 = sum(
                    safe(x, cfg, soc, dwell)
                    for x in lost.values()
                )

                train0 = sum(
                    safe(x, cfg, soc, dwell)
                    for x in base.values()
                    if x['temporal_split'] == 'train'
                )

                train90 = sum(
                    safe(x, cfg, soc, dwell)
                    for x in lost.values()
                    if x['temporal_split'] == 'train'
                )

                hold0 = safe0 - train0
                hold90 = safe90 - train90

                ref = old[(road, rep, profile)]

                checks = [
                    ('reserve_safe_at_0', safe0),
                    ('reserve_safe_at_90', safe90),
                    ('reserve_safe_lost_train', train0 - train90),
                    ('reserve_safe_lost_holdout', hold0 - hold90),
                    (
                        'topological_opportunity_at_0',
                        sum(map(yes, base.values()))
                    ),
                    (
                        'topological_opportunity_at_90',
                        sum(map(yes, lost.values()))
                    ),
                ]

                for key, value in checks:
                    if int(ref[key]) != value:
                        raise RuntimeError(
                            '18N result mismatch: '
                            + key + ' / '
                            + repr((road, rep, profile))
                        )

                if (
                    ref['site_90_mask_id'] != reps[rep]
                    or ref['site_0_mask_id'] != baseline_id
                ):
                    raise RuntimeError('0.18N mask ID mismatch')

                med = median(additional_distances)

                if (
                    ref['paired_dc_distance_increase_median_m']
                    and abs(
                        float(
                            ref['paired_dc_distance_increase_median_m']
                        ) - med
                    ) > .0011
                ):
                    raise RuntimeError('Paired median differs')

                ordered = sorted(additional_distances)

                p90 = (
                    ordered[math.ceil(.9 * len(ordered)) - 1]
                    if ordered else math.nan
                )

                rows.append({
                    'road_mask_id': road,
                    'dc_90_replicate': rep,
                    'profile': profile,
                    'initial_soc_fraction': f'{soc:.2f}',
                    'scene_dwell_minutes': dwell,
                    'paired_incidents': 1024,
                    'dc_opportunity_0':
                        sum(map(yes, base.values())),
                    'dc_opportunity_90':
                        sum(map(yes, lost.values())),
                    'nearest_dc_source_changed_events':
                        changed_source,
                    'events_with_positive_extra_dc_distance':
                        positive_distance,
                    'unique_selected_dc_sources_0':
                        len(baseline_sources),
                    'unique_selected_dc_sources_90':
                        len(remaining_sources),
                    'top_selected_dc_source_share_0_pct':
                        fmt(
                            100 * max(baseline_sources.values())
                            / sum(baseline_sources.values())
                        ) if baseline_sources else '',
                    'top_selected_dc_source_share_90_pct':
                        fmt(
                            100 * max(remaining_sources.values())
                            / sum(remaining_sources.values())
                        ) if remaining_sources else '',
                    'paired_extra_dc_distance_median_m':
                        fmt(med),
                    'paired_extra_dc_distance_p90_m':
                        fmt(p90),
                    'reserve_safe_at_dc_0': safe0,
                    'reserve_safe_at_dc_90': safe90,
                    'reserve_safe_loss_events': safe0 - safe90,
                    'reserve_safe_loss_train': train0 - train90,
                    'reserve_safe_loss_holdout': hold0 - hold90,
                    'reserve_safe_loss_percentage_points_of_pilot':
                        fmt(100 * (safe0 - safe90) / 1024),
                    'live_dc_availability_observed': 'NO',
                    'postcharge_completion_modelled': 'NO'
                })

            print(
                'ROAD_90_PERCENT_DC_PAIR:',
                road,
                'REPLICATE:',
                rep,
                'CHARGER_SOURCE_CHANGED:',
                changed_source,
                'MEDIAN_EXTRA_M:',
                fmt(median(additional_distances)),
                'UNIQUE_SELECTED_DC_0_90:',
                len(baseline_sources),
                len(remaining_sources),
                flush=True
            )

    if len(rows) != 42:
        raise RuntimeError('Expected 42 paired mechanism rows')

    output_status = save_immutable(
        PAIRED,
        csv_bytes(rows)
    )

    control = [
        r for r in rows
        if r['road_mask_id'] == 'ROAD_0000BP_R00'
    ]

    if len(control) != 6:
        raise RuntimeError('Control road mask absent')

    lines = [
        '% FromNCharge Stage 0.18O - VALIDATED DRAFT ONLY',
        '% DO NOT overwrite the existing Turkish LaTeX manuscript.',
        '% Integrate with the existing references and figure placeholders.',
        r'\subsection{Seattle: yol ve DC şarj kaybı altında enerji erişilebilirliği}',
        'Seattle için 2025 yılına ait 1.024 gerçek olay konumu,',
        '33 resmî istasyon konumu vekili ve AFDC verileriyle seçilen',
        '147 DC kaynak adayı kullanılmıştır.',
        'Yedi fiziksel yol kesimi maskesi ve 17 DC kaynak kaybı',
        'maskesi eşleştirilerek 119 karşı-olgusal ağ durumu',
        'değerlendirilmiştir. Analiz, 512 eğitim ve 512 tutma',
        '(holdout) kaydından oluşan sabit bir pilot alt örnekleme',
        'dayandığından şehir geneline ilişkin bir tahmin değildir.',
        '',
        r'Yol kapanması uygulanmayan durumda, DC kaynaklarının \%90',
        'oranında kaybına rağmen kalan 15 aday kaynağa topolojik',
        'erişim 1.024 olayın tamamında korunmuştur. Buna karşın',
        'şarj noktasına varışta batarya rezervinin korunması',
        'aynı düzeyde devam etmemiştir.',
    ]

    for profile, _, _ in FOCUS:
        focus_rows = sorted(
            [
                r for r in control
                if r['profile'] == profile
            ],
            key=lambda x: x['dc_90_replicate']
        )

        value0 = focus_rows[0]['reserve_safe_at_dc_0']

        value90 = ', '.join(
            str(x['reserve_safe_at_dc_90'])
            for x in focus_rows
        )

        loss_pp = ', '.join(
            x['reserve_safe_loss_percentage_points_of_pilot']
            .replace('.', ',')
            for x in focus_rows
        )

        label = (
            r'M (başlangıç SOC=\%20)'
            if profile == 'scenario_M'
            else r'H (başlangıç SOC=\%25)'
        )

        lines.extend([
            f'{label} ve 90 dakika olay yerinde kalış varsayımında',
            f'rezerv-uyumlu DC varışı {value0}/1.024 düzeyinden',
            f'üç kayıp maskesinde sırasıyla {value90}/1.024',
            'düzeylerine gerilemiştir.',
            f'Bu, sabit pilot için {loss_pp} yüzde puanlık',
            'eşleştirilmiş azalışa karşılık gelmektedir.',
        ])

    lines.extend([
        '',
        r'Bu bulgular, \emph{topolojik olarak erişilebilir}',
        r'bir DC noktasına \emph{batarya rezervini koruyarak}',
        'erişilebilir olmanın farklı kriterler olduğunu',
        'göstermektedir. Yönlü yol ağı kullanılmıştır.',
        'İstasyon vekilleri gerçek tarihsel çıkış noktaları,',
        'DC adayları ise doğrulanmış canlı şarj kaynakları',
        'olarak değerlendirilmemiştir.',
        'Şarj süresi, teslim edilen enerji ve şarj sonrası',
        'görev tamamlanması hesaplanmadığından gerçek görev',
        'başarısı iddiasında bulunulmamaktadır.',
        '',
        '% Existing bibliography keys and figure placeholders',
        '% must be preserved during manuscript integration.',
        ''
    ])

    draft_status = save_immutable(
        TEX,
        '\n'.join(lines).encode('utf-8')
    )

    report = {
        'stage': '0.18O',
        'status':
            'SEATTLE_PAIRED_DC_SOURCE_SHIFT_AND_TURKISH_RESULTS_DRAFT_AUDITED',
        'upstream_audit_sha256': {
            key: sha(path)
            for key, (path, _) in SOURCES.items()
        },
        'joint_events_checked': counter,
        'paired_0_90_event_comparisons': 7 * 3 * 1024,
        'paired_mechanism_rows': len(rows),
        'paired_csv': str(PAIRED.relative_to(R)),
        'paired_sha256': sha(PAIRED),
        'turkish_latex_draft': str(TEX.relative_to(R)),
        'turkish_latex_draft_sha256': sha(TEX),
        'manuscript_original_updated': False,
        'previous_results_modified': False,
        'raw_sources_modified': False,
        'scientific_limitation':
            'Fixed pilot; no live charger status, '
            'charge delivery or postcharge completion'
    }

    audit_status = save_immutable(
        AUDIT,
        (
            json.dumps(
                report,
                ensure_ascii=False,
                sort_keys=True,
                indent=2
            ) + '\n'
        ).encode('utf-8')
    )

    print('\n========== FINAL 0.18O ==========', flush=True)
    print('STATUS:', report['status'])
    print('PAIRED_MECHANISM_ROWS:', len(rows))
    print('TURKISH_LATEX_DRAFT_ONLY: YES')
    print('PAIRED_CSV_STATUS:', output_status)
    print('LATEX_DRAFT_STATUS:', draft_status)
    print('AUDIT_STATUS:', audit_status)
    print('PAIRED_CSV_SHA256:', sha(PAIRED))
    print('DRAFT_SHA256:', sha(TEX))
    print('AUDIT_SHA256:', sha(AUDIT))
    print('RAW_DATA_MODIFIED: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('EXISTING_MANUSCRIPT_MODIFIED: NO')
    print('GITHUB_UPLOAD_PERFORMED: NO')
    print('========== REPORT END ==========', flush=True)


if __name__ == '__main__':
    main()
