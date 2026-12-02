#!/usr/bin/env python3
"""FromNCharge 0.18AM: actual matched scenario contrasts for London 14C.

No causal identification of correlated vehicle-profile assumptions.
"""
import csv, hashlib, io, json, math, os, statistics
from collections import defaultdict
from pathlib import Path

R = Path('/home/msoylu/alper/FromNCharge')
T = R / 'results/tables'

A14 = T / 'stage14c_energy_capacity_coupling_audit.json'
AL = T / 'stage18al_london14c_evidence_scope_audit.json'

OUT = T / 'stage18am_london14c_matched_scenario_contrasts.csv'
AUD = T / 'stage18am_london14c_matched_contrasts_audit.json'

DESIGN = (
    'cohort',
    'loss_unit',
    'loss_fraction',
    'replicate',
    'ports_per_proxy_assumed',
    'vehicle_profile_assumed',
    'initial_soc_assumed',
    'reserve_policy',
    'measured_charging_group',
    'power_cap_kw',
    'energy_quantile',
    'service_limit_minutes_assumed',
    'scene_minutes_assumed',
    'mission_deadline_minutes_assumed'
)

NUMERIC = {
    'loss_fraction',
    'ports_per_proxy_assumed',
    'initial_soc_assumed',
    'power_cap_kw',
    'service_limit_minutes_assumed',
    'scene_minutes_assumed',
    'mission_deadline_minutes_assumed'
}

REQUIRED = set(DESIGN) | {
    'real_station_incident_pairs',
    'no_precharge_feasible_pairs',
    'service_constrained_feasible_pairs',
    'no_precharge_feasible_fraction',
    'service_constrained_feasible_fraction',
    'mission_pair_gain_count',
    'gain_percentage_points',
    'ac_energy_15min_kwh',
    'assumed_battery_energy_eta_090_kwh',
    'interpretation'
}

FACTOR_NAMES = (
    'measured_charging_group',
    'energy_quantile',
    'power_cap_kw',
    'initial_soc_assumed',
    'ports_per_proxy_assumed',
    'loss_fraction',
    'reserve_policy'
)


def need(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as fh:
        for buf in iter(lambda: fh.read(1048576), b''):
            h.update(buf)
    return h.hexdigest()


def save(path, data):
    if path.exists():
        need(
            path.read_bytes() == data,
            'NONIDENTICAL_OUTPUT: ' + str(path)
        )
        return 'IDENTICAL_REUSED'

    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return 'CREATED'


def num(s):
    x = float(s)
    need(math.isfinite(x), 'NONFINITE_INPUT: ' + str(s))
    return x


def normalized(row, c):
    if c in NUMERIC:
        return num(row[c])
    return row[c]


def getlevels(records, factor):
    values = {
        normalized(row, factor)
        for row in records
    }

    if factor == 'measured_charging_group':
        return 'KIT_AC', 'EPFL_ALL', values

    if factor == 'energy_quantile':
        return 'p10', 'p90', values

    if factor == 'reserve_policy':
        return (
            'physical_nonnegative',
            'reserve_at_every_leg',
            values
        )

    levels = sorted(values)

    if (
        factor == 'loss_fraction'
        and 0.0 in values
        and 0.9 in values
    ):
        return 0.0, 0.9, values

    return levels[0], levels[-1], values


def parse_csv(path):
    with path.open(
        newline='',
        encoding='utf-8-sig'
    ) as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []

        need(
            len(headers) == len(set(headers))
            and REQUIRED <= set(headers),
            '14C_SCHEMA_UNEXPECTED: ' + repr(headers)
        )

        rows = list(reader)

    need(
        len(rows) == 48384
        and all(
            None not in row
            and None not in row.values()
            for row in rows
        ),
        'INVALID_SOURCE_ROWS'
    )

    return rows


def check_row(row):
    n = int(row['real_station_incident_pairs'])
    base = int(row['no_precharge_feasible_pairs'])
    completed = int(row['service_constrained_feasible_pairs'])
    gain = int(row['mission_pair_gain_count'])

    need(
        n > 0
        and 0 <= base <= n
        and 0 <= completed <= n,
        'OUTCOME_OUT_OF_BOUNDS'
    )

    need(
        completed - base == gain,
        'GAIN_COUNT_ARITHMETIC'
    )

    need(
        abs(
            num(row['no_precharge_feasible_fraction'])
            - base / n
        ) <= 1.1e-6,
        'BASE_FRACTION_ARITHMETIC'
    )

    need(
        abs(
            num(row['service_constrained_feasible_fraction'])
            - completed / n
        ) <= 1.1e-6,
        'SERVICE_FRACTION_ARITHMETIC'
    )

    need(
        abs(
            num(row['gain_percentage_points'])
            - 100 * gain / n
        ) <= 1.1e-4,
        'GAIN_PP_ARITHMETIC'
    )

    need(
        abs(
            num(row['assumed_battery_energy_eta_090_kwh'])
            - 0.9 * num(row['ac_energy_15min_kwh'])
        ) <= 1.5e-4,
        'ETA90_BATTERY_ENERGY_ARITHMETIC'
    )

    return n, base, completed, gain


def to_csv(data):
    output = io.StringIO(newline='')

    writer = csv.DictWriter(
        output,
        fieldnames=list(data[0]),
        lineterminator='\n'
    )

    writer.writeheader()
    writer.writerows(data)

    return output.getvalue().encode('utf-8')


def main():
    print(
        '========== FROMNCHARGE STAGE 0.18AM ==========',
        flush=True
    )

    a14 = json.loads(
        A14.read_text(encoding='utf-8')
    )

    al = json.loads(
        AL.read_text(encoding='utf-8')
    )

    need(
        a14['status'] ==
        'OPTIONAL_PRE_EVENT_ENERGY_CAPACITY_COUPLING_COMPLETED',
        '14C_AUDIT_STATUS'
    )

    need(
        al['status'] ==
        'LONDON_14C_48384_SOURCE_ROWS_AND_PHYSICAL_FACTOR_IDENTIFIABILITY_AUDITED',
        '18AL_STATUS'
    )

    need(
        al['source_stage14c_sha256'] == sha(A14),
        '14C_TO_18AL_LINEAGE'
    )

    source = (R / a14['output_csv']).resolve()

    need(
        source.is_relative_to(R.resolve())
        and source.is_file()
        and sha(source) == a14['output_sha256']
        == al['source_14c_result_sha256'],
        '14C_SOURCE_SHA256'
    )

    records = parse_csv(source)

    evaluated = [
        check_row(row)
        for row in records
    ]

    print(
        'SOURCE_14C_48384_ROWS_AND_PHYSICAL_ENERGY_ARITHMETIC:',
        'VERIFIED',
        flush=True
    )

    factors = {}
    results = []

    for factor in FACTOR_NAMES:
        lo, hi, available = getlevels(
            records, factor
        )

        need(
            lo in available and hi in available,
            'FACTOR_LEVELS_MISSING: ' + factor
        )

        index = defaultdict(dict)

        for i, row in enumerate(records):
            key = tuple(
                normalized(row, c)
                for c in DESIGN
                if c != factor
            )

            level = normalized(row, factor)

            need(
                level not in index[key],
                'DUPLICATE_DESIGN: '
                + factor + ' ' + repr(key)
            )

            index[key][level] = i

        pairs = []

        for key, levels in index.items():
            if (
                lo not in levels
                or hi not in levels
                or lo == hi
            ):
                continue

            i = levels[lo]
            j = levels[hi]

            a = records[i]
            b = records[j]

            na, ba, ca, ga = evaluated[i]
            nb, bb, cb, gb = evaluated[j]

            need(
                na == nb,
                'PAIRED_DENOMINATOR_CONFLICT: '
                + factor
            )

            pairs.append({
                'cohort': a['cohort'],
                'vehicle_profile':
                    a['vehicle_profile_assumed'],
                'delta_pp': 100 * (cb - ca) / na,
                'delta_gain_pp':
                    100 * (gb - ga) / na,
                'baseline_changed': int(ba != bb),
                'source_energy_delta_kwh': (
                    num(
                        b['assumed_battery_energy_eta_090_kwh']
                    )
                    - num(
                        a['assumed_battery_energy_eta_090_kwh']
                    )
                )
            })

        factors[factor] = {
            'low': lo,
            'high': hi,
            'levels': sorted(
                available,
                key=str
            ),
            'matched_scenario_pairs': len(pairs)
        }

        print(
            'FACTOR_MATCHES:',
            factor,
            'LOW:', lo,
            'HIGH:', hi,
            'PAIRS:', len(pairs),
            'BASELINE_DIFFERENCES:',
            sum(
                p['baseline_changed']
                for p in pairs
            ),
            flush=True
        )

        groups = sorted({
            (
                p['cohort'],
                p['vehicle_profile']
            )
            for p in pairs
        })

        for cohort, profile in groups:
            subset = [
                p for p in pairs
                if (
                    p['cohort'] == cohort
                    and p['vehicle_profile'] == profile
                )
            ]

            values = [
                p['delta_pp']
                for p in subset
            ]

            gains = [
                p['delta_gain_pp']
                for p in subset
            ]

            results.append({
                'factor': factor,
                'low_level': str(lo),
                'high_level': str(hi),
                'cohort': cohort,
                'vehicle_profile': profile,
                'matched_scenario_pairs':
                    len(subset),
                'mean_service_feasibility_delta_pp':
                    f'{statistics.mean(values):.6f}',
                'median_service_feasibility_delta_pp':
                    f'{statistics.median(values):.6f}',
                'min_delta_pp':
                    f'{min(values):.6f}',
                'max_delta_pp':
                    f'{max(values):.6f}',
                'positive_zero_negative':
                    '/'.join(
                        str(x)
                        for x in (
                            sum(
                                v > 1e-8
                                for v in values
                            ),
                            sum(
                                abs(v) <= 1e-8
                                for v in values
                            ),
                            sum(
                                v < -1e-8
                                for v in values
                            )
                        )
                    ),
                'median_incremental_gain_delta_pp':
                    f'{statistics.median(gains):.6f}',
                'baseline_changed_pairs':
                    sum(
                        p['baseline_changed']
                        for p in subset
                    ),
                'independent_observations': 'NO',
                'effect_claim':
                    'MATCHED_COUNTERFACTUAL_SCENARIO_CONTRAST'
            })

    need(
        bool(results),
        'NO_MATCHED_CONTRASTS'
    )

    output_status = save(
        OUT,
        to_csv(results)
    )

    report = {
        'stage': '0.18AM',
        'status':
            'LONDON_14C_EXISTING_MATCHED_ENERGY_SOURCE_AND_CAPACITY_CONTRASTS_AUDITED',
        'stage14c_audit_sha256': sha(A14),
        'stage18al_audit_sha256': sha(AL),
        'source14c_csv_sha256': sha(source),
        'source_rows': len(records),
        'factor_summary': factors,
        'matched_group_rows': len(results),
        'group_csv': str(
            OUT.relative_to(R)
        ),
        'group_csv_sha256': sha(OUT),
        'limits': {
            'repeated_masks_not_independent': True,
            'measured_EV_energy_from_external_sessions_not_emergency_fleet':
                True,
            'vehicle_profile_battery_traction_aux_reserve_confounding_persists':
                True,
            'marginal_battery_or_traction_effect_identified':
                False,
            'real_charger_operational_availability_observed':
                False,
            'raw_data_modified': False,
            'prior_results_modified': False,
            'manuscript_modified': False
        }
    }

    audit_status = save(
        AUD,
        (
            json.dumps(
                report,
                indent=2,
                ensure_ascii=False,
                sort_keys=True
            ) + '\n'
        ).encode('utf-8')
    )

    print(
        '========== FINAL 0.18AM ==========',
        flush=True
    )

    print(
        'STATUS:',
        report['status']
    )

    print(
        'GROUPED_CONTRAST_ROWS:',
        len(results)
    )

    print(
        'GROUP_CSV:',
        output_status,
        'SHA256:',
        sha(OUT)
    )

    print(
        'AUDIT:',
        audit_status,
        'SHA256:',
        sha(AUD)
    )

    print('ORIGINAL_SOURCE_MODIFIED: NO')
    print('MANUSCRIPT_MODIFIED: NO')
    print(
        '========== REPORT END ==========',
        flush=True
    )


if __name__ == '__main__':
    main()
