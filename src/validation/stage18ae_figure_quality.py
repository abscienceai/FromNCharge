#!/usr/bin/env python3
"""FromNCharge 0.18AE: figure integrity and scientific QA."""
import csv
import hashlib
import io
import json
import math
import os
import statistics
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'
F = R / 'results/figures'

AB = T / 'stage18ab_four_city_comparability_audit.json'
AC = T / 'stage18ac_four_city_mechanism_readiness_audit.json'
AD = T / 'stage18ad_four_city_figures_audit.json'

OUT = T / 'stage18ae_figure_scientific_qc.csv'
AUD = T / 'stage18ae_figure_quality_audit.json'
CONTACT = F / 'stage18ae_contact_sheet.png'
NOTES = T / 'stage18ae_figure_captions_TR.md'

FIGS = [
    'sf_reserve_safe',
    'seattle_charge_essential',
    'london_refit_effect',
    'berlin_excess_access_loss',
    'four_city_overview'
]

LABELS = [
    'A  San Francisco',
    'B  Seattle',
    'C  London',
    'D  Berlin',
    'Four-city overview'
]


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(
            lambda: stream.read(1048576), b''
        ):
            h.update(block)
    return h.hexdigest()


def immutable(path, payload):
    if path.exists():
        require(
            path.read_bytes() == payload,
            'Existing output differs: ' + str(path)
        )
        return 'IDENTICAL_REUSED'

    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(payload)
    os.replace(tmp, path)
    return 'CREATED'


def checked_csv(meta):
    p = (R / meta['path']).resolve()

    require(
        p.is_relative_to(R.resolve())
        and p.is_file()
        and sha(p) == meta['sha256'],
        'CSV SHA256 mismatch: ' + str(p)
    )

    with p.open(
        encoding='utf-8-sig', newline=''
    ) as stream:
        reader = csv.DictReader(stream)
        rows = list(reader)

    require(
        len(rows) == int(meta['rows'])
        and all(
            None not in r and None not in r.values()
            for r in rows
        ),
        'Invalid source CSV: ' + str(p)
    )

    return rows


def asint(row, field):
    value = float(row[field])

    require(
        math.isfinite(value)
        and value.is_integer(),
        'Invalid integer field: ' + field
    )

    return int(value)


def stats(values):
    require(
        values and all(math.isfinite(v) for v in values),
        'Invalid distribution'
    )

    return {
        'n': len(values),
        'mean': statistics.mean(values),
        'median': statistics.median(values),
        'min': min(values),
        'max': max(values)
    }


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18AE ==========',
        flush=True
    )

    ab = json.loads(AB.read_text(encoding='utf-8'))
    ac = json.loads(AC.read_text(encoding='utf-8'))
    ad = json.loads(AD.read_text(encoding='utf-8'))

    require(
        ab['status'] ==
        'FOUR_CITY_SOURCE_VERIFIED_NONPOOLABLE_OUTCOME_MATRIX_AUDITED',
        'Stage18AB invalid'
    )

    require(
        ac['status'] ==
        'FOUR_CITY_MECHANISM_SCHEMA_AND_LONDON_BERLIN_STRATA_AUDITED',
        'Stage18AC invalid'
    )

    require(
        ad['status'] ==
        'FOUR_CITY_SEPARATE_ESTIMAND_PUBLICATION_FIGURES_CREATED',
        'Stage18AD invalid'
    )

    require(
        ac['source_18ab_audit_sha256'] == sha(AB)
        and ad['18ab_sha256'] == sha(AB)
        and ad['18ac_sha256'] == sha(AC),
        'Upstream SHA256 lineage broken'
    )

    mapping = {
        'sf': 'sf_joint_cases',
        'seattle': 'seattle_focal',
        'london': 'london_scenarios',
        'berlin': 'berlin_interactions'
    }

    sources = {}

    for city, key in mapping.items():
        metadata = ab['verified_csvs'][key]

        require(
            metadata['sha256']
            == ad['source_csv_sha256'][city],
            'Figure source lineage mismatch: ' + city
        )

        sources[city] = checked_csv(metadata)

        print(
            'SCIENTIFIC_SOURCE_VERIFIED:',
            city,
            len(sources[city]),
            flush=True
        )

    require(
        len(ad['figures']) == 5
        and set(ad['figures']) == set(FIGS),
        'Figure inventory changed'
    )

    paths = {}

    for stem in FIGS:
        paths[stem] = {}

        require(
            set(ad['figures'][stem])
            == {'png', 'pdf', 'svg'},
            'Figure formats incomplete'
        )

        for extension in ('png', 'pdf', 'svg'):
            metadata = ad['figures'][stem][extension]
            p = (R / metadata['path']).resolve()

            require(
                p.is_relative_to(R.resolve())
                and p.is_file()
                and sha(p) == metadata['sha256']
                and p.stat().st_size == int(metadata['bytes']),
                'Figure integrity mismatch: ' + str(p)
            )

            if extension == 'png':
                with Image.open(p) as im:
                    require(
                        im.format == 'PNG'
                        and im.width >= 600
                        and im.height >= 400,
                        'Invalid PNG dimensions'
                    )

                    sample = ImageOps.contain(
                        im.convert('RGB'),
                        (128, 128)
                    )

                    require(
                        len(set(sample.getdata())) > 10,
                        'Blank-looking PNG: ' + stem
                    )

            elif extension == 'pdf':
                with p.open('rb') as stream:
                    require(
                        stream.read(5) == b'%PDF-',
                        'Invalid PDF signature'
                    )

                    stream.seek(
                        max(0, p.stat().st_size - 2048)
                    )

                    require(
                        b'%%EOF' in stream.read(),
                        'Invalid PDF trailer'
                    )

            else:
                require(
                    ET.parse(p).getroot().tag.endswith('svg'),
                    'Invalid SVG structure'
                )

            paths[stem][extension] = p

        print(
            'FIGURE_FILES_CHECKED:',
            stem,
            'PNG PDF SVG',
            flush=True
        )

    # San Francisco
    sf = defaultdict(list)

    for r in sources['sf']:
        if abs(float(r['road_loss_fraction'])) < 1e-12:
            loss = round(
                100 * float(r['site_loss_fraction'])
            )

            value = asint(r, 'reserve_safe')

            require(
                0 <= value <= 101
                and r['observed_mission_success'] == 'NO',
                'SF scientific interpretation mismatch'
            )

            sf[loss].append(value)

    require(
        len(sf) == 7
        and sum(len(v) for v in sf.values()) == 17,
        'SF baseline cohort mismatch'
    )

    # Seattle
    sea = defaultdict(list)

    for r in sources['seattle']:
        profile = r['profile']
        denominator = asint(r, 'fixed_incident_count')
        value = asint(
            r,
            'positive_charging_essential_incremental_p50'
        )

        require(
            profile in ('scenario_M', 'scenario_H')
            and 0 <= value <= denominator <= 1024
            and r['postcharge_success_observed'] == 'NO',
            'Seattle scientific interpretation mismatch'
        )

        sea[profile].append(value)

    require(
        len(sea['scenario_M']) == 35
        and len(sea['scenario_H']) == 35,
        'Seattle focal cohort mismatch'
    )

    # London
    lon = defaultdict(list)
    all_lon = []

    for r in sources['london']:
        denominator = asint(r, 'holdout_pairs')

        require(
            denominator == 3096,
            'London denominator mismatch'
        )

        effect = 100 * (
            asint(r, 'refitted_charging_feasible')
            - asint(r, 'frozen_charging_feasible')
        ) / denominator

        require(
            abs(effect - float(r['refit_vs_frozen_pp']))
            < 1.1e-6,
            'London arithmetic mismatch'
        )

        key = (
            r['vehicle_profile'],
            round(100 * float(r['site_loss_fraction']))
        )

        lon[key].append(effect)
        all_lon.append(effect)

    require(
        len(all_lon) == 1056
        and {k[1] for k in lon} == {0, 50, 90, 100},
        'London sensitivity cohort mismatch'
    )

    signs = (
        sum(v > 1e-6 for v in all_lon),
        sum(abs(v) <= 1e-6 for v in all_lon),
        sum(v < -1e-6 for v in all_lon)
    )

    require(
        signs == (732, 302, 22),
        'London sign counts mismatch'
    )

    # Berlin
    ber = defaultdict(list)

    for r in sources['berlin']:
        severity = asint(r, 'road_loss_bp')
        effect = asint(r, 'excess_vs_additive_nodes')

        require(
            effect == (
                asint(r, 'joint_loss')
                - asint(r, 'road_only_loss')
                - asint(r, 'site_only_loss')
            ),
            'Berlin interaction arithmetic mismatch'
        )

        ber[severity].append(effect)

    require(
        set(ber) == {10, 50}
        and all(len(v) == 9 for v in ber.values())
        and sum(
            x > 0 for values in ber.values() for x in values
        ) == 14
        and max(ber[50]) == 6416,
        'Berlin interaction cohort mismatch'
    )

    # Scientific summaries
    qc = []

    for loss, values in sorted(sf.items()):
        qc.append({
            'city': 'San Francisco',
            'group': f'DC site loss {loss}%',
            'unit': 'reserve-safe count among 101 selected incidents',
            **stats(values)
        })

    for profile, values in sorted(sea.items()):
        qc.append({
            'city': 'Seattle',
            'group': profile,
            'unit': 'positive charge-essential incremental count',
            **stats(values)
        })

    for (profile, loss), values in sorted(lon.items()):
        qc.append({
            'city': 'London',
            'group': f'{profile} | site loss {loss}%',
            'unit': 'refit minus frozen, percentage points',
            **stats(values)
        })

    for bp, values in sorted(ber.items()):
        qc.append({
            'city': 'Berlin',
            'group': f'road loss {bp / 100:.1f}%',
            'unit': 'excess inaccessible network nodes',
            **stats(values)
        })

    stream = io.StringIO(newline='')
    writer = csv.DictWriter(
        stream,
        fieldnames=list(qc[0]),
        lineterminator='\n'
    )

    writer.writeheader()

    for row in qc:
        writer.writerow({
            k: (
                f'{v:.6f}'
                if isinstance(v, float)
                else v
            )
            for k, v in row.items()
        })

    qc_status = immutable(
        OUT,
        stream.getvalue().encode('utf-8')
    )

    print(
        'SCIENTIFIC_STRATA_VERIFIED:',
        len(qc),
        flush=True
    )

    for severity in (10, 50):
        values = stats(ber[severity])

        print(
            'BERLIN_SEVERITY:',
            severity,
            'N:', values['n'],
            'MEAN:', f"{values['mean']:.6f}",
            'MEDIAN:', values['median'],
            'MAX:', values['max'],
            flush=True
        )

    # Combined visual preview
    cell_w, cell_h = 1060, 760

    contact = Image.new(
        'RGB',
        (2 * cell_w, 3 * cell_h),
        'white'
    )

    draw = ImageDraw.Draw(contact)

    for index, (stem, label) in enumerate(
        zip(FIGS, LABELS)
    ):
        xx = (index % 2) * cell_w
        yy = (index // 2) * cell_h

        draw.text(
            (xx + 28, yy + 18),
            label,
            fill=(15, 15, 15)
        )

        with Image.open(paths[stem]['png']) as im:
            thumb = ImageOps.contain(
                im.convert('RGB'),
                (cell_w - 48, cell_h - 80)
            )

            contact.paste(
                thumb,
                (
                    xx + 24 + (cell_w - 48 - thumb.width) // 2,
                    yy + 54 + (cell_h - 80 - thumb.height) // 2
                )
            )

    buffer = io.BytesIO()
    contact.save(buffer, format='PNG')

    contact_status = immutable(
        CONTACT,
        buffer.getvalue()
    )

    captions = """# FromNCharge — Şekil alt yazıları (taslak)

San Francisco: 101 seçilmiş olayda, yol kapanması yokken kayıtlı DC konumu kaybına göre rezerv-güvenli erişim. Noktalar ortalama, çubuklar min–maks aralığıdır.

Seattle: M ve H profillerinin 70 odak senaryosunda, EPFL p50 enerji varsayımıyla pozitif şarj gerektiren ilave model tamamlanabilirliği. Gözlemlenmiş görev başarısı değildir.

London: Sabit atamaya kıyasla yeniden atamanın fizibilite farkı (yüzde puan). Gölge alan senaryo aralığıdır; güven aralığı değildir.

Berlin: 18 eşlenik maskede yol–şarj kaybı etkileşiminden doğan ilave erişilemez yol düğümleri. Bunlar ambulans görevleri veya nüfus değildir.

Genel şekil: Dört panelin paydaları ve ölçütleri farklıdır. Ortak bir başarı yüzdesi hesaplanamaz.

Durum: Dosya ve sayı denetimi tamamlandı. Görsel okunabilirlik değerlendirmesi bekliyor.
"""

    notes_status = immutable(
        NOTES,
        captions.encode('utf-8')
    )

    audit = {
        'stage': '0.18AE',
        'status':
            'FOUR_CITY_15_FIGURE_FILES_AND_SCIENTIFIC_CAPTIONS_STRUCTURALLY_AUDITED',
        'input_18ab_sha256': sha(AB),
        'input_18ac_sha256': sha(AC),
        'input_18ad_sha256': sha(AD),
        'figure_sets': 5,
        'verified_figure_files': 15,
        'scientific_strata': len(qc),
        'contact_sheet': str(CONTACT.relative_to(R)),
        'contact_sheet_sha256': sha(CONTACT),
        'qc_csv': str(OUT.relative_to(R)),
        'qc_csv_sha256': sha(OUT),
        'caption_notes': str(NOTES.relative_to(R)),
        'caption_notes_sha256': sha(NOTES),
        'limitations': {
            'programmatic_check_not_visual_editorial_review': True,
            'repeated_conditions_not_independent': True,
            'no_new_simulations': True,
            'previous_results_modified': False,
            'manuscript_modified': False
        }
    }

    audit_status = immutable(
        AUD,
        (
            json.dumps(
                audit,
                sort_keys=True,
                ensure_ascii=False,
                indent=2
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '\n========== FINAL STAGE 0.18AE ==========',
        flush=True
    )

    print('STATUS:', audit['status'])
    print('FIGURE_FILES_VERIFIED:', 15)
    print('SCIENTIFIC_STRATA:', len(qc))

    print(
        'CONTACT_SHEET:',
        CONTACT.relative_to(R),
        'SHA256:', sha(CONTACT)
    )

    print('QC_CSV_STATUS:', qc_status)
    print('CAPTION_NOTES_STATUS:', notes_status)
    print('AUDIT_STATUS:', audit_status)
    print('AUDIT_SHA256:', sha(AUD))
    print('VISUAL_EDITORIAL_REVIEW_COMPLETE: NO')
    print('PRIOR_RESULTS_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print('========== REPORT END =========', flush=True)


if __name__ == '__main__':
    main()
