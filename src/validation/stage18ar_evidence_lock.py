#!/usr/bin/env python3
"""Stage 0.18AR: immutable four-city evidence release gate."""
import csv
import hashlib
import io
import json
import os
import statistics
from pathlib import Path

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
REPORT = R / 'results/reports'

MAN = REPORT / 'stage18ar_evidence_manifest.csv'
NOTES = REPORT / 'stage18ar_scientific_claims_TR.md'
AUD = T / 'stage18ar_four_city_evidence_release_gate.json'

SPECS = {
    'AB': (
        'stage18ab_four_city_comparability_audit.json',
        'FOUR_CITY_SOURCE_VERIFIED_NONPOOLABLE_OUTCOME_MATRIX_AUDITED'
    ),
    'AC': (
        'stage18ac_four_city_mechanism_readiness_audit.json',
        'FOUR_CITY_MECHANISM_SCHEMA_AND_LONDON_BERLIN_STRATA_AUDITED'
    ),
    'AD': (
        'stage18ad_four_city_figures_audit.json',
        'FOUR_CITY_SEPARATE_ESTIMAND_PUBLICATION_FIGURES_CREATED'
    ),
    'AF': (
        'stage18af_existing_sensitivity_evidence_audit.json',
        'FOUR_CITY_EXISTING_ENERGY_SOC_AND_TOPOLOGY_SENSITIVITY_COVERAGE_AUDITED'
    ),
    'AG': (
        'stage18ag_seattle_soc_dwell_robustness_audit.json',
        'SEATTLE_2856_SPLIT_QUANTILE_CELLS_AND_3808_MATCHED_SOC_DWELL_CONTRASTS_AUDITED'
    ),
    'AH': (
        'stage18ah_efficiency_engine_preflight.json',
        'SEATTLE_STAGE18R_EFFICIENCY_ENGINE_AND_UPSTREAM_SOURCE_INVENTORIED'
    ),
    'AI': (
        'stage18ai_seattle_eta_sensitivity_audit.json',
        'SEATTLE_ETA80_90_95_EXACT_REFERENCE_REPLAY_AND_2856_HOLDOUT_CONTRASTS_AUDITED'
    ),
    'AJ': (
        'stage18aj_eta_robustness_independent_audit.json',
        'SEATTLE_ETA_REPLAY_447_SESSION_PHYSICS_AND_2856_HOLDOUT_MULTI_METRIC_ROBUSTNESS_AUDITED'
    ),
    'AK': (
        'stage18ak_london_factor_inventory_audit.json',
        'LONDON_13A_FACTOR_CONFOUNDING_AND_14C_ENGINE_CANDIDATES_INVENTORIED'
    ),
    'AL': (
        'stage18al_london14c_evidence_scope_audit.json',
        'LONDON_14C_48384_SOURCE_ROWS_AND_PHYSICAL_FACTOR_IDENTIFIABILITY_AUDITED'
    ),
    'AM': (
        'stage18am_london14c_matched_contrasts_audit.json',
        'LONDON_14C_EXISTING_MATCHED_ENERGY_SOURCE_AND_CAPACITY_CONTRASTS_AUDITED'
    ),
    'AO': (
        'stage18ao_london_port_assignment_diagnostic_audit.json',
        'LONDON_24192_PORT_CONTRASTS_AND_14B_ASSIGNMENT_ASSOCIATION_AUDITED'
    ),
    'AP': (
        'stage18ap_london_port_mask_mechanism_audit.json',
        'LONDON_84_PORT_MASKS_24192_PAIRED_RESULTS_AND_ASSIGNMENT_COVARIATION_AUDITED'
    ),
    'AQ': (
        'stage18aq_london_port_station_diagnostic_audit.json',
        'LONDON_84_MASK_STATION_WEIGHTED_ROUTE_AND_QUEUE_ASSOCIATIONS_RECONCILED'
    ),
    'AA': (
        'stage18aa_berlin_independent_graph_replay_audit.json',
        'BERLIN_35_BFS_REACHABILITY_AND_4_HEAP_DISTANCE_CASES_INDEPENDENTLY_REPLAYED'
    ),
    'Z': (
        'stage18z_berlin_joint_independent_audit.json',
        'BERLIN_35_CSV_JOINT_CELLS_AND_18_INTERACTION_CONTRASTS_RECONCILED'
    ),
}

def check(ok, explanation):
    if not ok:
        raise RuntimeError(explanation)

def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()

def local(p):
    result = (R / p).resolve()
    check(
        result.is_relative_to(R.resolve())
        and result.is_file(),
        'MISSING_OR_UNSAFE: ' + str(p)
    )
    return result

def verify(p, fingerprint):
    path = local(p)
    check(
        sha(path) == fingerprint,
        'SHA_MISMATCH: ' + str(path)
    )
    return path

def csv_rows(path):
    with path.open(
        newline='',
        encoding='utf-8-sig'
    ) as stream:
        rdr = csv.DictReader(stream)
        check(
            rdr.fieldnames
            and len(rdr.fieldnames) == len(set(rdr.fieldnames)),
            'BAD_CSV_HEADER'
        )
        result = list(rdr)

    check(
        result and all(
            None not in x
            and None not in x.values()
            for x in result
        ),
        'BAD_CSV_ROWS'
    )
    return result

def write_once(path, data):
    if path.exists():
        check(
            path.read_bytes() == data,
            'REFUSE_NONIDENTICAL_OVERWRITE: ' + str(path)
        )
        return 'IDENTICAL_REUSED'

    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return 'CREATED'

def csv_data(rows):
    s = io.StringIO(newline='')
    w = csv.DictWriter(
        s,
        fieldnames=list(rows[0]),
        lineterminator='\n'
    )
    w.writeheader()
    w.writerows(rows)
    return s.getvalue().encode('utf-8')

def main():
    print(
        '========== FROMNCHARGE STAGE 0.18AR ==========',
        flush=True
    )

    check(__debug__, 'PYTHON_OPTIMIZATION_NOT_ALLOWED')
    REPORT.mkdir(parents=True, exist_ok=True)

    docs = {}
    files = []

    def evidence(label, path, expected):
        p = verify(path, expected)
        files.append({
            'role': label,
            'path': str(p.relative_to(R)),
            'sha256': expected,
            'size_bytes': p.stat().st_size
        })
        return p

    for tag, (name, status) in SPECS.items():
        path = T / name
        d = json.loads(path.read_text(encoding='utf-8'))

        check(
            d.get('status') == status,
            'AUDIT_STATUS: ' + tag
        )

        docs[tag] = d
        evidence(
            'AUDIT_' + tag,
            path.relative_to(R),
            sha(path)
        )

        print('AUDIT_LOCK_VERIFIED:', tag, flush=True)

    def fingerprint(tag):
        return sha(T / SPECS[tag][0])

    checks = [
        (
            docs['AC']['source_18ab_audit_sha256'],
            fingerprint('AB')
        ),
        (
            docs['AD']['18ab_sha256'],
            fingerprint('AB')
        ),
        (
            docs['AD']['18ac_sha256'],
            fingerprint('AC')
        ),
        (
            docs['AF']['stage18ab_sha256'],
            fingerprint('AB')
        ),
        (
            docs['AG']['stage18af_sha256'],
            fingerprint('AF')
        ),
        (
            docs['AI']['source_18ah_audit_sha256'],
            fingerprint('AH')
        ),
        (
            docs['AJ']['source_18ai_sha256'],
            fingerprint('AI')
        ),
        (
            docs['AL']['source_stage18ak_sha256'],
            fingerprint('AK')
        ),
        (
            docs['AM']['stage18al_audit_sha256'],
            fingerprint('AL')
        ),
        (
            docs['AO']['source_18am_audit_sha256'],
            fingerprint('AM')
        ),
        (
            docs['AP']['source18ao_audit_sha256'],
            fingerprint('AO')
        ),
        (
            docs['AQ']['18ap_audit_sha256'],
            fingerprint('AP')
        ),
        (
            docs['AA']['stage18z_audit_sha256'],
            fingerprint('Z')
        ),
    ]

    check(
        all(a == b for a, b in checks),
        'CROSS_STAGE_SHA256_LINEAGE_BROKEN'
    )

    ab = docs['AB']

    check(
        ab['cities'] == 4
        and ab['source_csv_files'] == 9,
        'FOUR_CITY_SOURCE_COUNT'
    )

    for name, metadata in sorted(
        ab['verified_csvs'].items()
    ):
        p = evidence(
            'RESULT_CSV_' + name,
            metadata['path'],
            metadata['sha256']
        )

        check(
            len(csv_rows(p)) == metadata['rows'],
            'SOURCE_ROW_COUNT_' + name
        )

    figures = docs['AD']['figures']
    check(len(figures) == 5, 'FIGURE_COUNT')

    for fig, formats in sorted(figures.items()):
        check(
            set(formats) == {'png', 'pdf', 'svg'},
            'FIGURE_FORMATS_' + fig
        )

        for fmt, record in sorted(formats.items()):
            evidence(
                'FIGURE_' + fig + '_' + fmt,
                record['path'],
                record['sha256']
            )

    ag = docs['AG']
    aj = docs['AJ']
    aa = docs['AA']

    check(
        ag['matched_comparisons'] == 3808
        and ag['unique_scenario_energy_cells'] == 2856,
        'SEATTLE_SOC_GRID'
    )

    for factor, total in (
        ('SOC', 2380),
        ('DWELL', 1428)
    ):
        tally = ag['comparison_direction_stats'][factor]

        check(
            tally.get('passes', 0) == total
            and tally.get('violations', 0) == 0,
            'MONOTONICITY_' + factor
        )

    check(
        aj['holdout_cells'] == 2856
        and aj['strata'] == 120,
        'ETA_GRID'
    )

    metrics = aj['metric_cell_change_counts']

    p50 = metrics[
        'direct_or_one_15min_p50_completion'
    ]

    p10 = metrics[
        'one_15min_session_p10_completion'
    ]

    mean = metrics[
        'mean_completion_count_across_447_session_medians'
    ]

    check(
        (p50['80to90'], p50['90to95']) == (13, 1),
        'ETA_P50'
    )

    check(
        (p10['80to90'], p10['90to95']) == (344, 220),
        'ETA_P10'
    )

    check(
        (mean['80to90'], mean['90to95']) == (699, 680),
        'ETA_MEAN'
    )

    check(
        aa['bfs_cases'] == 35
        and aa['heap_distance_cases'] == 4
        and aa['interaction_positive_zero_negative']
        == [14, 4, 0],
        'BERLIN_GRAPH'
    )

    aq = docs['AQ']
    ap = docs['AP']
    ao = docs['AO']

    mp = evidence(
        'LONDON_MASK_DIAGNOSTIC',
        aq['mask_csv'],
        aq['mask_csv_sha256']
    )

    sp = evidence(
        'LONDON_STATION_CHANGES',
        aq['station_csv'],
        aq['station_csv_sha256']
    )

    masks = csv_rows(mp)
    stations = csv_rows(sp)

    check(
        len(masks) == 84
        and len(stations) == aq['station_change_rows'] == 2576,
        'LONDON_MASK_STATIONS'
    )

    signs = {
        k: sum(int(x[k]) for x in masks)
        for k in (
            'positive_cases',
            'zero_cases',
            'negative_cases'
        )
    }

    check(
        (
            signs['positive_cases'],
            signs['zero_cases'],
            signs['negative_cases']
        ) == (5047, 18961, 184),
        'LONDON_PORT_SIGNS'
    )

    changed = [
        x for x in masks
        if x['assignment_changed'] == 'YES'
    ]

    negative = [
        x for x in masks
        if int(x['negative_cases']) > 0
    ]

    check(
        len(changed) == 82
        and len(negative) == 16
        and all(
            x['assignment_changed'] == 'YES'
            for x in negative
        ),
        'LONDON_PORT_ASSOCIATION'
    )

    check(
        ap['mask_count'] == 84
        and ao['matched_port_contrasts'] == 24192,
        'PORT_LINEAGE_COUNT'
    )

    other = [
        x for x in masks
        if int(x['negative_cases']) == 0
    ]

    def median(rows, col):
        return statistics.median(
            float(x[col]) for x in rows
        )

    up_negative = median(
        negative,
        'weighted_route_increase_pair_km'
    )
    down_negative = median(
        negative,
        'weighted_route_decrease_pair_km'
    )
    up_other = median(
        other,
        'weighted_route_increase_pair_km'
    )
    down_other = median(
        other,
        'weighted_route_decrease_pair_km'
    )

    manifest_status = write_once(
        MAN,
        csv_data(
            sorted(
                files,
                key=lambda v: (
                    v['role'],
                    v['path']
                )
            )
        )
    )

    notes = f"""# FromNCharge — 0.18AR bilimsel kanıt kilidi

## Doğrulanmış sonuçlar

- Dört şehrin dokuz temel sonuç CSV'si ve beş şekil seti SHA256 ile doğrulandı.
- **San Francisco:** 101 seçilmiş olayda rezerv-güvenli DC konumu erişimi vekili.
- **Seattle:** 2.856 model hücresi; SOC için 2.380 ve olay yerinde kalış süresi için 1.428 karşılaştırmada beklenen yönün tersine sonuç yok.
- **Seattle verimlilik:** %80/%90/%95 koşullarında doğrudan veya P50 şarj ölçütü 13 ve 1 hücrede değişirken P10 ölçütü 344 ve 220 hücrede değişti. Oturum ortalaması 699 ve 680 hücrede değişti.
- **London:** 48.384 enerji-kapasite senaryosu. Port karşılaştırmalarında 5.047 olumlu, 18.961 değişmeyen, 184 olumsuz sonuç.
- **London yeniden atama:** 84 maskenin 82'sinde yeniden atama mevcut; 16 maskede olumsuz sonuç var. Olumsuz karşılaştırmaların tamamı yeniden atama bulunan maskelerde.
- **London ağırlıklı rota:** Olumsuz 16 maskede medyan uzama {up_negative:.3f} çift-km, medyan kısalma {down_negative:.3f} çift-km. Diğer 68 maskede sırasıyla {up_other:.3f} ve {down_other:.3f} çift-km.
- **Berlin:** 35 ağ erişilebilirliği durumu bağımsız BFS ile, dört mesafe durumu ayrı Dijkstra uygulamasıyla doğrulandı. 18 etkileşimin 14'ü pozitif, dördü sıfır; maksimum 6.416 ek erişilemez yol düğümü.

## Makalede korunması zorunlu sınırlamalar

1. Dört şehir farklı payda ve sonuç ölçütleri kullanıyor. Ortak görev başarısı yüzdesi hesaplanamaz.
2. Berlin olay düzeyinde görev verisi değil, yol düğümü erişilebilirliği sağlıyor. Hızlı şarj konumlarının canlı çalışırlığı doğrulanmadı.
3. London'da batarya, çekiş enerjisi, yardımcı güç ve rezerv SOC profil ile birlikte değişiyor. Bağımsız etkileri belirlenmedi.
4. Port sayısı artışı altında bazı olumsuz sonuçlar yeniden atamayla ilişkili. Sabit-atama karşı-olgusu yapılmadığı için nedensel açıklama kanıtlanmadı.
5. Maskeler ve tekrarlanan olay çiftleri bağımsız istatistiksel gözlemler değildir.
6. P10-P90 enerji aralığı güven aralığı değildir.
7. Gerçek acil müdahale EV görevlerinin tamamlanması, tarihsel yol arızaları, canlı şarj hizmeti veya kapsamlı güç kalitesi etkileri gözlemlenmiş gibi sunulamaz.

## Toplu makale güncellemesi

Mevcut sonuçlar ve sınırlamalar tek seferde LaTeX'e aktarılmalı. Şekillerin yayın kalitesindeki son düzenlemesi ve kaynak kontrolü yapılmalı.

Yeni Prism ZIP dosyasına eski ZIP arşivleri veya history/ klasörü konulmamalı.
"""

    notes_status = write_once(
        NOTES,
        notes.encode('utf-8')
    )

    report = {
        'stage': '0.18AR',
        'status':
            'FOUR_CITY_SCIENTIFIC_EVIDENCE_LOCKED_WITH_NONPOOLABLE_AND_HEURISTIC_LIMITATIONS',
        'audit_sources': {
            k: {
                'path': str(
                    (T / v[0]).relative_to(R)
                ),
                'sha256': fingerprint(k)
            }
            for k, v in SPECS.items()
        },
        'manifest_path': str(MAN.relative_to(R)),
        'manifest_sha256': sha(MAN),
        'manifest_entries': len(files),
        'notes_path': str(NOTES.relative_to(R)),
        'notes_sha256': sha(NOTES),
        'four_cities': 4,
        'source_csvs': 9,
        'figure_files': 15,
        'berlin_bfs': 35,
        'berlin_heap': 4,
        'port_signs': signs,
        'port_negative_masks': 16,
        'port_reassigned_masks': 82,
        'eta_p50_changed_cells': {
            '80to90': 13,
            '90to95': 1
        },
        'unresolved_limits': [
            'London port monotonicity associated with heuristic reassignment, not causally proven',
            'London vehicle physical factors profile-aliased',
            'Berlin not mission-level and chargers not live verified',
            'Four city outcomes nonpoolable',
            'No independently verified field EV mission completion'
        ],
        'source_data_modified': False,
        'previous_results_modified': False,
        'manuscript_modified': False,
        'new_simulations': False
    }

    audit_status = write_once(
        AUD,
        (
            json.dumps(
                report,
                indent=2,
                sort_keys=True,
                ensure_ascii=False
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        'FOUR_CITY_EVIDENCE_FILES_SHA256_VERIFIED:',
        len(files),
        flush=True
    )

    print(
        'LONDON_PORT_POS_ZERO_NEG:',
        signs['positive_cases'],
        signs['zero_cases'],
        signs['negative_cases'],
        flush=True
    )

    print(
        'LONDON_NEGATIVE_MASKS:',
        len(negative),
        'REASSIGNED_MASKS:',
        len(changed),
        flush=True
    )

    print(
        'SEATTLE_ETA_P50_CHANGED_80_TO_90_AND_90_TO_95:',
        13, 1,
        flush=True
    )

    print(
        'BERLIN_INDEPENDENT_BFS_35_HEAP_4: VERIFIED',
        flush=True
    )

    print(
        '========== FINAL 0.18AR ==========',
        flush=True
    )

    print('STATUS:', report['status'])

    print(
        'MANIFEST:', manifest_status,
        'SHA256:', sha(MAN)
    )

    print(
        'SCIENCE_NOTES:', notes_status,
        'SHA256:', sha(NOTES)
    )

    print(
        'AUDIT:', audit_status,
        'SHA256:', sha(AUD)
    )

    print('NEW_SIMULATIONS: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========', flush=True)

if __name__ == '__main__':
    main()
