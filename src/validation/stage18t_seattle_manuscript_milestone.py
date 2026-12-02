#!/usr/bin/env python3
"""FromNCharge 0.18T: lossless, versioned Turkish manuscript milestone."""

import csv
import hashlib
import json
import os
import re
from pathlib import Path

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'
MAN = ROOT / 'results/manuscript'

FILES = {
    'h': (
        'stage18h_seattle_energy_envelope_audit.json',
        'SEATTLE_24_SCENARIO_TRANSFERRED_ENERGY_ENVELOPE_PILOT_AUDITED'
    ),
    'm': (
        'stage18m_seattle_joint_topology_audit.json',
        'SEATTLE_119_JOINT_ROAD_DC_TOPOLOGY_OPPORTUNITY_AUDITED'
    ),
    'n': (
        'stage18n_seattle_joint_energy_independent_audit.json',
        'SEATTLE_119_JOINT_CELL_ARRIVAL_RESERVE_EFFECTS_INDEPENDENTLY_AUDITED'
    ),
    'o': (
        'stage18o_seattle_joint_mechanism_milestone_audit.json',
        'SEATTLE_PAIRED_DC_SOURCE_SHIFT_AND_TURKISH_RESULTS_DRAFT_AUDITED'
    ),
    'q': (
        'stage18q_epfl_measured_15min_coverage_audit.json',
        'EPFL_VERIFIED_SESSION_15MIN_MEASURED_AC_WINDOW_COVERAGE_AUDITED'
    ),
    'r': (
        'stage18r_seattle_measured_window_completion_audit.json',
        'SEATTLE_EPFL_SESSION_WEIGHTED_15MIN_STOP_AND_DIRECTED_RETURN_AUDITED'
    ),
    's': (
        'stage18s_seattle_measured_completion_independent_audit.json',
        'SEATTLE_8568_EPFL_MEASURED_RETURN_AND_CHARGE_ESSENTIAL_GAINS_INDEPENDENTLY_AUDITED'
    ),
}

FRAG = MAN / 'stage18t_seattle_verified_results_TR.tex'
AUDIT = T / 'stage18t_seattle_manuscript_version_gate_audit.json'

FOCUS_ROADS = (
    'ROAD_0000BP_R00',
    'ROAD_0050BP_R00'
)

FOCUS_SITES = (
    'L000_R00',
    'L090_R00',
    'L090_R01',
    'L090_R02',
    'L100_R00'
)


def sha(path):
    h = hashlib.sha256()

    with path.open('rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)

    return h.hexdigest()


def checked(path, digest):
    if not path.is_file() or sha(path) != digest:
        raise RuntimeError(
            'Input missing or changed: ' + str(path)
        )

    return path


def immutable(path, payload):
    path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    if path.exists():
        if path.read_bytes() != payload:
            raise RuntimeError(
                'Refusing to overwrite existing different file: '
                + str(path)
            )
        return 'IDENTICAL_REUSED'

    tmp = path.with_name(
        path.name + '.tmp'
    )

    tmp.write_bytes(payload)
    os.replace(tmp, path)

    return 'CREATED'


def load_audits():
    docs = {}

    for key, (name, status) in FILES.items():
        p = T / name

        if not p.is_file():
            raise RuntimeError(
                'Missing audit: ' + str(p)
            )

        x = json.loads(
            p.read_text(encoding='utf-8')
        )

        if x.get('status') != status:
            raise RuntimeError(
                'Unexpected audit status: ' + str(p)
            )

        docs[key] = x

    checks = [
        (
            docs['r']['upstream_audit_sha256']['h'],
            sha(T / FILES['h'][0])
        ),
        (
            docs['r']['upstream_audit_sha256']['m'],
            sha(T / FILES['m'][0])
        ),
        (
            docs['r']['upstream_audit_sha256']['n'],
            sha(T / FILES['n'][0])
        ),
        (
            docs['r']['upstream_audit_sha256']['o'],
            sha(T / FILES['o'][0])
        ),
        (
            docs['r']['source_18q_sha256'],
            sha(T / FILES['q'][0])
        ),
        (
            docs['s']['upstream_18r_audit_sha256'],
            sha(T / FILES['r'][0])
        ),
        (
            docs['s']['upstream_18q_audit_sha256'],
            sha(T / FILES['q'][0])
        ),
        (
            docs['s']['upstream_18m_audit_sha256'],
            sha(T / FILES['m'][0])
        ),
        (
            docs['n']['upstream_18m_audit_sha256'],
            sha(T / FILES['m'][0])
        ),
        (
            docs['o']['upstream_audit_sha256']['n'],
            sha(T / FILES['n'][0])
        ),
    ]

    if any(a != b for a, b in checks):
        raise RuntimeError(
            '0.18H-S SHA256 lineage mismatch'
        )

    if (
        int(
            docs['s']['joint_scenario_split_rows_replayed']
        ) != 8568
        or int(docs['s']['focal_mechanism_rows']) != 70
        or int(
            docs['s']['nocharge_dc_detour_incremental_cases']
        ) != 0
    ):
        raise RuntimeError(
            'Charge-essential validation changed'
        )

    checked(
        ROOT / docs['o']['turkish_latex_draft'],
        docs['o']['turkish_latex_draft_sha256']
    )

    return docs


def load_focus(s):
    p = checked(
        ROOT / s['focal_csv'],
        s['focal_csv_sha256']
    )

    records = {}

    with p.open(
        encoding='utf-8-sig',
        newline=''
    ) as f:
        for row in csv.DictReader(f):
            key = (
                row['road_mask_id'],
                row['dc_site_mask_id'],
                row['profile']
            )

            if key in records:
                raise RuntimeError(
                    'Duplicate focus result'
                )

            if row['profile'] not in (
                'scenario_M',
                'scenario_H'
            ):
                raise RuntimeError(
                    'Unexpected vehicle model'
                )

            soc = (
                .20
                if row['profile'] == 'scenario_M'
                else .25
            )

            if (
                float(
                    row['starting_soc_fraction']
                ) != soc
                or int(
                    row['scene_dwell_minutes']
                ) != 90
                or int(
                    row['fixed_incident_count']
                ) != 1024
            ):
                raise RuntimeError(
                    'Focus model assumptions changed'
                )

            direct = int(
                row['direct_nocharge_safe']
            )

            combined = int(
                row['direct_or_dc_p50_completion']
            )

            gain = int(
                row[
                    'positive_charging_essential_incremental_p50'
                ]
            )

            if (
                combined - direct != gain
                or gain < 0
                or int(
                    row['incremental_p50_over_direct']
                ) != gain
                or int(
                    row['no_charge_detour_incremental']
                ) != 0
            ):
                raise RuntimeError(
                    'Charge-essential mechanism inconsistent'
                )

            records[key] = (
                direct,
                combined,
                gain
            )

    if len(records) != 70:
        raise RuntimeError(
            'Expected 70 focus rows'
        )

    for road in FOCUS_ROADS:
        for site in FOCUS_SITES:
            for model in (
                'scenario_M',
                'scenario_H'
            ):
                if (
                    road,
                    site,
                    model
                ) not in records:
                    raise RuntimeError(
                        'Missing manuscript result'
                    )

    known = {
        (
            'ROAD_0000BP_R00',
            'L000_R00',
            'scenario_M'
        ): (978, 981, 3),
        (
            'ROAD_0000BP_R00',
            'L000_R00',
            'scenario_H'
        ): (871, 920, 49),
        (
            'ROAD_0050BP_R00',
            'L000_R00',
            'scenario_M'
        ): (966, 973, 7),
        (
            'ROAD_0050BP_R00',
            'L000_R00',
            'scenario_H'
        ): (852, 906, 54),
    }

    for key, value in known.items():
        if records[key] != value:
            raise RuntimeError(
                'Verified milestone number changed: '
                + repr(key)
            )

    return records


def render_fragment(records, docs):
    q = docs['q']
    r = docs['r']

    p = r[
        'session_median_modelled_battery_kwh_eta90'
    ]

    epfl = ', '.join(
        f'{p[k]:.3f}'.replace('.', ',')
        for k in ('p10', 'p50', 'p90')
    )

    qualified = q[
        'session_coverage_status'
    ]['COMPLETE_15MIN_WINDOWS']

    windows = q['complete_15min_windows']

    lines = [
        '% FROMNCHARGE STAGE 0.18T',
        '% Generated from immutable 0.18S evidence.',
        r'\subsection{Seattle: birleşik yol ve DC kaynak kaybında görev enerjisi}',
        r'\label{sec:fromncharge_seattle_18t}',
        '',
        'Seattle için 2025 yılına ait 1.024 gerçek olay konumu',
        '(512 eğitim, 512 tutma kümesi), 33 resmî istasyon',
        'konumu vekili ve AFDC meta verilerinden filtrelenen',
        '147 DC şarj kaynak adayı kullanılmıştır.',
        'Bunlar gerçek tarihsel araç çıkış noktaları veya',
        'doğrulanmış operasyonel şarj durumları değildir.',
        'Yönlü yol ağında 1.908.884 fiziksel kesim ve',
        '3.605.778 yönlü kenar kaydı esas alınmıştır.',
        'Yedi fiziksel yol maskesi ve 17 DC kaynak maskesi',
        'eşleştirilerek 119 birleşik karşı-olgusal ağ durumu',
        'incelenmiştir. Her hücre için 24 enerji koşulu,',
        'tüm pilot ve eğitim/tutma ayrımları hesaplanmıştır.',
        '',
        r'\paragraph{Ölçümle desteklenen şarj varsayımı.}',
        f'EPFL veri kümesindeki 1.878 doğrulanmış oturumun {qualified}',
        f'tanesinde yeterli kapsama ve toplam {windows} adet',
        'çakışmayan 15 dakikalık AC giriş enerjisi',
        'penceresi bulunmuştur. Oturumların pencere',
        'medyanları temel alınmış, bataryaya aktarım için',
        r'varsayımsal \%90 verim uygulanmıştır.',
        'Buna göre 447 oturumun modellenen P10, P50',
        f've P90 batarya enerjileri sırasıyla {epfl} kWh',
        'olmuştur. Bunlar Seattle acil müdahale',
        'araçlarında gözlenen DC batarya enerjileri değildir.',
        'Model, DC noktasına rezerv korunarak varmayı,',
        '15 dakikalık aktarım varsayımını, batarya',
        'kapasitesini ve yönlü ağ üzerinden aynı',
        'istasyon vekiline rezervle dönüşü ayrı sınar.',
        '',
        r'\paragraph{Şarjın marjinal görev katkısı.}',
        'Doğrudan rezerv-uyumlu dönüşü mümkün olmayan',
        'bir olayın ancak pozitif şarj enerjisi ile',
        'dönüşü mümkün oluyorsa şarjla ilave',
        'tamamlanabilir kabul edilmiştir.',
        'Şarj yapmadan DC üzerinden dolaşabilen olaylar',
        'bu kazanım kapsamında sayılmamıştır.',
        'Tablodaki birleşik sonuç, doğrudan dönüş',
        've ölçümle desteklenen P50 şarj durağı',
        'seçeneklerinden en az birinin mümkün olmasıdır.',
        '',
        r'\begin{table*}[t]',
        r'\centering',
        r'\small',
        r'\caption{Seattle pilotunda 90 dakika olay süresi için',
        'P50 enerji zarfıyla modellenen rezerv-uyumlu dönüş.',
        'Kazanç, doğrudan dönüşü mümkün olmayan ve pozitif',
        'şarj gerektiren ilave olay sayısıdır. Tekrarlar',
        'bağımsız olay örnekleri değildir.}',
        r'\label{tab:fromncharge_seattle_18t_charge_essential}',
        r'\begin{tabular}{llrrrrrr}',
        r'\hline',
        r'Yol kaybı & DC kaybı & M doğrudan & M birleşik & M kazanç & H doğrudan & H birleşik & H kazanç \\',
        r'\hline'
    ]

    configurations = (
        (FOCUS_ROADS[0], r'\%0'),
        (FOCUS_ROADS[1], r'\%0,5 (t1)')
    )

    site_labels = (
        ('L000_R00', r'\%0'),
        ('L090_R00', r'\%90 (t1)'),
        ('L090_R01', r'\%90 (t2)'),
        ('L090_R02', r'\%90 (t3)'),
        ('L100_R00', r'\%100')
    )

    for road, road_label in configurations:
        for site, site_label in site_labels:
            dm, um, gm = records[
                (road, site, 'scenario_M')
            ]

            dh, uh, gh = records[
                (road, site, 'scenario_H')
            ]

            lines.append(
                f'{road_label} & {site_label} & '
                f'{dm} & {um} & {gm} & '
                f'{dh} & {uh} & {gh} '
                + r'\\'
            )

        lines.append(r'\hline')

    lines.extend([
        r'\end{tabular}',
        r'\end{table*}',
        '',
        'Yol kaybı bulunmadığında ve olay yerinde',
        '90 dakika kalındığında M için başlangıç',
        r'SOC=\%20, H için SOC=\%25 kabul edilmiştir.',
        'Doğrudan dönüş sırasıyla 978 ve 871 olayda',
        'mümkündür. DC kaynaklarının tamamı korunduğunda',
        'P50 şarj seçeneğinin ilave katkısı sırasıyla',
        '3 ve 49 olaydır.',
        r'Yol kesimlerinin \%0,5 oranında kapatıldığı',
        'birinci maskede bu katkılar 7 ve 54 olaya',
        'ulaşmaktadır. Aynı yol maskesinde DC kaynak',
        r'kaybı \%90 olduğunda M için 2, H için',
        '21--32 ilave olaya gerilemektedir.',
        '',
        r'\paragraph{Topoloji--rezerv ayrımı.}',
        r'Kesintisiz yol ağında DC kaynak kaybı \%90',
        'olduğunda bile kalan 15 aday kaynak tüm',
        '1.024 olay için topolojik erişim fırsatı',
        'sunmuştur. Ancak rezerv korunarak DC varışı',
        'M modelinde 946 olaydan 567--655 olaya,',
        'H modelinde ise 815 olaydan 409--536',
        'olaya düşmüştür. Dolayısıyla topolojik',
        'erişim enerji veya görev tamamlanabilirliği',
        'ile özdeş değildir.',
        '',
        r'\paragraph{Bilimsel sınırlamalar.}',
        'Bu sonuçlar gözlemlenmiş acil elektrikli',
        'araç görevleri değil, sabit pilot üzerinde',
        'kurulmuş karşı-olgusal enerji senaryolarıdır.',
        'Oturum P50 enerji zarfı bağlantı uyumluluğunu,',
        'gerçek şarj cihazı durumunu, kuyrukları,',
        'şarj sırasındaki yardımcı enerji tüketimini',
        've gerçek görev süresini doğrulamaz.',
        'Seçilen en yakın DC kaynağı görev enerjisi',
        'açısından küresel optimum olmayabilir.',
        'Aynı olayların tekrar eden kayıp maskelerinde',
        'kullanılması bağımsız olay sayısını artırmaz;',
        'bulgular şehir geneline genellenmemelidir.',
        '',
        '% SOURCE 0.18S AUDIT SHA256:',
        '% ' + sha(T / FILES['s'][0]),
        ''
    ])

    return '\n'.join(lines).encode('utf-8')


def discover_latex():
    inventory = []

    skip = {
        '.git',
        '.venv',
        'data',
        'results',
        '__pycache__',
        'node_modules',
        'backups',
        'backup',
        'archive'
    }

    for base, dirs, names in os.walk(
        ROOT,
        followlinks=False
    ):
        dirs[:] = sorted(
            d for d in dirs
            if d not in skip
            and not d.startswith('.')
        )

        for name in sorted(names):
            if (
                not name.lower().endswith('.tex')
                or '.stage18t_' in name
            ):
                continue

            p = Path(base) / name

            if p.is_symlink() or not p.is_file():
                continue

            data = p.read_bytes()

            entry = {
                'path': str(p.relative_to(ROOT)),
                'sha256': hashlib.sha256(
                    data
                ).hexdigest(),
                'bytes': len(data),
                'main_candidate': False,
                'readable_utf8': False
            }

            try:
                source = data.decode('utf-8')
            except UnicodeDecodeError:
                inventory.append(entry)
                continue

            entry['readable_utf8'] = True

            has_class = bool(
                re.search(
                    r'\\documentclass(?:\[[^]]*\])?\s*\{',
                    source
                )
            )

            entry['main_candidate'] = (
                has_class
                and r'\begin{document}' in source
                and r'\end{document}' in source
            )

            inventory.append(entry)

    return inventory


def create_version(inventory, fragment):
    candidates = [
        x for x in inventory
        if x['main_candidate']
    ]

    result = {
        'integration_status':
            'FRAGMENT_ONLY_NO_SAFE_UNAMBIGUOUS_MASTER',
        'candidate_main_paths': [
            x['path'] for x in candidates
        ],
        'source_master_path': None,
        'source_master_sha256': None,
        'versioned_master_path': None,
        'versioned_master_sha256': None,
        'insertion_anchor': None
    }

    if len(candidates) != 1:
        return result

    source = ROOT / candidates[0]['path']
    original = source.read_bytes()

    if sha(source) != candidates[0]['sha256']:
        raise RuntimeError(
            'Manuscript changed during inventory'
        )

    text = original.decode('utf-8')

    if 'sec:fromncharge_seattle_18t' in text:
        result['integration_status'] = (
            'FRAGMENT_ONLY_STAGE_ALREADY_PRESENT_IN_MASTER'
        )
        return result

    lines = text.splitlines(
        keepends=True
    )

    patterns = [
        (
            'conclusion_section',
            r'\\(?:section|section\*)\s*\{\s*'
            r'(?:Conclusions?|Conclusion and Future Work|'
            r'Sonuç|Sonuç ve Öneriler)\s*\}'
        ),
        (
            'bibliography',
            r'\\(?:bibliography|printbibliography|'
            r'begin\s*\{thebibliography\})'
        ),
        (
            'appendix',
            r'^\s*\\appendix\b'
        )
    ]

    anchor = None

    for label, pattern in patterns:
        for index, line in enumerate(lines):
            if line.lstrip().startswith('%'):
                continue

            if re.search(
                pattern,
                line,
                re.IGNORECASE
            ):
                anchor = (index, label)
                break

        if anchor:
            break

    if anchor is None:
        result['integration_status'] = (
            'FRAGMENT_ONLY_NO_SAFE_INSERTION_ANCHOR'
        )
        return result

    insertion = (
        b'\n% FROMNCHARGE STAGE 0.18T INSERT START\n'
        + fragment
        + b'% FROMNCHARGE STAGE 0.18T INSERT END\n\n'
    )

    before = ''.join(
        lines[:anchor[0]]
    ).encode('utf-8')

    after = ''.join(
        lines[anchor[0]:]
    ).encode('utf-8')

    version_bytes = (
        before + insertion + after
    )

    # Removing only the newly inserted block must
    # reproduce the original manuscript byte-for-byte.

    if (
        version_bytes.replace(
            insertion,
            b'',
            1
        ) != original
    ):
        raise RuntimeError(
            'Lossless manuscript preservation failed'
        )

    version = source.with_name(
        source.stem
        + '.stage18t_TR'
        + source.suffix
    )

    status = immutable(
        version,
        version_bytes
    )

    if sha(source) != candidates[0]['sha256']:
        raise RuntimeError(
            'Original manuscript was unexpectedly changed'
        )

    result.update({
        'integration_status': (
            'VERSIONED_MASTER_CREATED'
            if status == 'CREATED'
            else 'VERSIONED_MASTER_IDENTICAL_REUSED'
        ),
        'source_master_path':
            str(source.relative_to(ROOT)),
        'source_master_sha256':
            sha(source),
        'versioned_master_path':
            str(version.relative_to(ROOT)),
        'versioned_master_sha256':
            sha(version),
        'insertion_anchor':
            anchor[1],
        'source_bytes_losslessly_preserved':
            True
    })

    return result


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18T ==========',
        flush=True
    )

    docs = load_audits()
    records = load_focus(docs['s'])

    print(
        'SOURCE_18H_TO_18S_SHA256: VERIFIED',
        flush=True
    )

    print(
        'STRICT_CHARGE_ESSENTIAL_FOCUS_ROWS: 70',
        flush=True
    )

    fragment = render_fragment(
        records,
        docs
    )

    fragment_status = immutable(
        FRAG,
        fragment
    )

    inventory = discover_latex()

    integration = create_version(
        inventory,
        fragment
    )

    report = {
        'stage': '0.18T',
        'status':
            'SEATTLE_TURKISH_RESULTS_VERSIONED_MANUSCRIPT_GATE_AUDITED',
        'source_audit_sha256': {
            key: sha(T / FILES[key][0])
            for key in FILES
        },
        'source_18o_turkish_draft_sha256':
            docs['o']['turkish_latex_draft_sha256'],
        'verified_18s_focal_rows': 70,
        'selected_manuscript_table_scenarios': 20,
        'results_fragment_path':
            str(FRAG.relative_to(ROOT)),
        'results_fragment_sha256':
            sha(FRAG),
        'existing_tex_inventory':
            inventory,
        'versioned_integration':
            integration,
        'existing_master_modified': False,
        'existing_scientific_tables_modified': False,
        'latex_compilation_performed': False,
        'git_push_performed': False,
        'scientific_constraints': {
            'observed_emergency_vehicle_missions':
                False,
            'true_charger_operational_status_known':
                False,
            'modelled_p50_measured_session_envelope_only':
                True,
            'strict_charge_gains_require_positive_charge':
                True,
            'sample_is_fixed_pilot_not_city_population':
                True
        }
    }

    audit_status = immutable(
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

    print(
        'TURKISH_FRAGMENT_STATUS:',
        fragment_status,
        flush=True
    )

    print(
        'LATEX_FILES_INVENTORIED:',
        len(inventory),
        flush=True
    )

    print(
        'MAIN_MASTER_CANDIDATES:',
        len(
            integration['candidate_main_paths']
        ),
        flush=True
    )

    for p in integration['candidate_main_paths']:
        print(
            'MASTER_CANDIDATE:',
            p,
            flush=True
        )

    print(
        'VERSIONED_INTEGRATION_STATUS:',
        integration['integration_status'],
        flush=True
    )

    if integration['versioned_master_path']:
        print(
            'VERSIONED_MASTER_PATH:',
            integration['versioned_master_path'],
            flush=True
        )

        print(
            'VERSIONED_MASTER_SHA256:',
            integration['versioned_master_sha256'],
            flush=True
        )

    print(
        '\n========== FINAL 0.18T ==========',
        flush=True
    )

    print(
        'STATUS:',
        report['status']
    )

    print(
        'FRAGMENT_PATH:',
        report['results_fragment_path']
    )

    print(
        'FRAGMENT_SHA256:',
        report['results_fragment_sha256']
    )

    print(
        'AUDIT_STATUS:',
        audit_status
    )

    print(
        'AUDIT_SHA256:',
        sha(AUDIT)
    )

    print('PRIOR_RESULTS_MODIFIED: NO')
    print('EXISTING_MANUSCRIPT_MODIFIED: NO')
    print('GITHUB_UPLOAD_PERFORMED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
