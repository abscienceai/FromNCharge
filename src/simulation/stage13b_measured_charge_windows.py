#!/usr/bin/env python3
"""FromNCharge 0.13B: empirical grid-side AC charging envelopes."""

import csv
import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from datetime import datetime, date, timezone
from pathlib import Path

import numpy as np

ROOT = Path('/home/msoylu/alper/FromNCharge')
T = ROOT / 'results/tables'

EPFL = ROOT / 'data/raw/energy/epfl_dc/Measurement_data.xlsx'
CROSS = T / 'epfl_verified_session_crosswalk.csv'
KIT = ROOT / 'data/raw/energy/kit/ev-charging_lf.parquet'

WINDOWS = T / 'stage13b_measured_ac_15min_windows.csv'
REPORT = T / 'stage13b_empirical_charging_envelopes.json'

CROSS_EXPECTED = (
    '09662aa7dbb7a41d4c77687998a8d11cd1695f047e3c209b3b4f37311af4de25'
)

EFFICIENCY_ASSUMED = 0.90


def digest(path):
    h = hashlib.sha256()

    with path.open('rb') as f:
        for block in iter(
            lambda: f.read(2 * 1024 * 1024), b''
        ):
            h.update(block)

    return h.hexdigest()


def norm(x):
    return re.sub(
        r'[^a-z0-9]',
        '',
        str(x or '').lower()
    )


def number(x):
    try:
        value = float(x)
        return (
            value
            if math.isfinite(value)
            else None
        )
    except (ValueError, TypeError):
        return None


def session_id(x):
    if x is None or str(x).strip() == '':
        return None

    if isinstance(x, (int, float)):
        value = float(x)

        if not math.isfinite(value):
            return None

        if value.is_integer():
            value = int(value)
            return str(value) if value > 0 else None

    text = str(x).strip()

    return (
        text
        if text not in ('0', 'nan', 'None')
        else None
    )


def minute_key(value, epoch):
    from openpyxl.utils.datetime import from_excel

    if isinstance(value, datetime):
        dt = value.replace(tzinfo=None)

    elif isinstance(value, date):
        dt = datetime(
            value.year, value.month, value.day
        )

    elif isinstance(value, (int, float)):
        try:
            dt = from_excel(
                value, epoch=epoch
            )

            if not isinstance(dt, datetime):
                return None

        except (
            ValueError,
            OverflowError,
            TypeError
        ):
            return None

    else:
        raw = str(value or '').strip()

        if not raw:
            return None

        dt = None

        try:
            dt = datetime.fromisoformat(
                raw.replace('Z', '+00:00')
            ).replace(tzinfo=None)

        except ValueError:
            for fmt in (
                '%d/%m/%Y %H:%M:%S',
                '%m/%d/%Y %H:%M:%S',
                '%Y-%m-%d %H:%M:%S'
            ):
                try:
                    dt = datetime.strptime(
                        raw, fmt
                    )
                    break
                except ValueError:
                    continue

        if dt is None:
            return None

    return int(
        (dt - datetime(2000, 1, 1))
        .total_seconds() // 60
    )


def earliest_epfl_window(rows):
    rows = sorted(
        rows, key=lambda x: x[0]
    )

    streak = []
    previous = None
    duplicates = 0

    for timestamp, power_w in rows:
        if (
            previous is not None
            and timestamp == previous
        ):
            duplicates += 1
            streak = []

        elif (
            previous is not None
            and timestamp != previous + 1
        ):
            streak = []

        streak.append((
            timestamp, power_w
        ))

        previous = timestamp

        if len(streak) == 15:
            return streak, duplicates

    return None, duplicates


def epfl_windows():
    from openpyxl import load_workbook

    if not EPFL.is_file():
        raise FileNotFoundError(EPFL)

    cross_hash = (
        digest(CROSS)
        if CROSS.is_file()
        else None
    )

    if cross_hash != CROSS_EXPECTED:
        raise ValueError(
            'Verified EPFL session crosswalk '
            'is missing or SHA256 has changed'
        )

    wb = load_workbook(
        EPFL,
        read_only=True,
        data_only=True
    )

    runs = defaultdict(list)
    counts = Counter()
    sheets = []

    try:
        for ws in wb.worksheets:
            header = None
            columns = None
            previews = []
            scanned = 0

            for row in ws.iter_rows(
                values_only=True
            ):
                scanned += 1

                if header is None:
                    if (
                        any(
                            v is not None
                            and str(v).strip()
                            for v in row
                        )
                        and len(previews) < 6
                    ):
                        previews.append([
                            str(v)[:60]
                            for v in row[:16]
                        ])

                    if scanned <= 80:
                        names = [
                            norm(c) for c in row
                        ]

                        time_names = (
                            'dateandtime',
                            'dataandtime',
                            'datetime',
                            'timestamp',
                            'date',
                            'datatime',
                        )

                        if (
                            'session' in names
                            and ('pw' in names or 'p' in names)
                            and any(
                                c in names
                                for c in time_names
                            )
                        ):
                            columns = {
                                'session':
                                    names.index('session'),
                                'power':
                                    (names.index('pw') if 'pw' in names else names.index('p')),
                                'time': next(
                                    names.index(c)
                                    for c in time_names
                                    if c in names
                                ),
                                'ccs': (
                                    names.index('ccs')
                                    if 'ccs' in names
                                    else None
                                ),
                            }

                            header = scanned

                    continue

                if scanned % 200000 == 0:
                    print(
                        f'[LIVE] EPFL {ws.title}: '
                        f'{scanned:,} rows examined',
                        flush=True
                    )

                def val(key):
                    col = columns[key]
                    return (
                        row[col]
                        if (
                            col is not None
                            and col < len(row)
                        )
                        else None
                    )

                sid = session_id(
                    val('session')
                )

                if sid is None:
                    continue

                counts[
                    'rows_with_session_id'
                ] += 1

                timestamp = minute_key(
                    val('time'),
                    wb.epoch
                )

                power = number(
                    val('power')
                )

                if (
                    timestamp is None
                    or power is None
                    or power < 0
                    or power > 200000
                ):
                    counts[
                        'invalid_time_or_power'
                    ] += 1
                    continue

                ccs = val('ccs')

                plug = (
                    str(ccs).strip()
                    if (
                        ccs is not None
                        and str(ccs).strip()
                    )
                    else ws.title
                )

                key = (norm(plug), sid)

                runs[key].append((
                    timestamp, power
                ))

                counts[
                    'usable_ac_power_rows'
                ] += 1

            sheets.append({
                'sheet_name': ws.title,
                'grid_rows_scanned': scanned,
                'header_row': header,
                'columns': columns,
                'first_nonempty_rows': previews,
            })

        missing_headers = [
            s['sheet_name']
            for s in sheets
            if s['header_row'] is None
        ]

        if missing_headers:
            raise ValueError(
                'EPFL required columns not identified '
                'in sheets: '
                + str(missing_headers)
                + '; samples: '
                + json.dumps(
                    sheets, default=str
                )[:1300]
            )

    finally:
        wb.close()

    results = []

    for (plug, sid), samples in sorted(
        runs.items()
    ):
        window, duplicates = (
            earliest_epfl_window(samples)
        )

        counts[
            'duplicate_minute_events'
        ] += duplicates

        if window is None:
            counts[
                'sessions_without_complete_15min'
            ] += 1
            continue

        watts = np.asarray(
            [row[1] for row in window],
            dtype=float
        )

        results.append({
            'source': 'EPFL_DC_AC_INPUT',
            'session_key': plug + '|' + sid,
            'sample_resolution': '1min',
            'observed_bins': 15,
            'observed_interval_min': 15,
            'observed_ac_kwh_uncapped':
                round(
                    float(
                        watts.sum() / 60000
                    ), 6
                ),
            'observed_ac_kwh_cap_11kw':
                round(
                    float(
                        np.minimum(
                            watts, 11000
                        ).sum() / 60000
                    ), 6
                ),
            'observed_ac_kwh_cap_50kw':
                round(
                    float(
                        np.minimum(
                            watts, 50000
                        ).sum() / 60000
                    ), 6
                ),
            'coverage_status':
                'FIRST_COMPLETE_CONSECUTIVE_15MIN',
            'peak_measured_kw':
                round(
                    float(watts.max() / 1000),
                    4
                ),
        })

    counts[
        'distinct_plug_session_pairs'
    ] = len(runs)

    counts[
        'sessions_with_15min_window'
    ] = len(results)

    info = {
        'status': 'MEASURED_WINDOWS_EXTRACTED',
        'source_file':
            str(EPFL.relative_to(ROOT)),
        'source_sha256': digest(EPFL),
        'verified_crosswalk_sha256':
            cross_hash,
        'sheets': sheets,
        'counts': dict(counts),
        'interpretation':
            'Measured grid-side AC station input. '
            'Swiss DC charging sessions, 2022-2023. '
            'No battery energy or London emergency '
            'fleet charging observed.',
    }

    return results, info


def earliest_kit_window(samples):
    # Require at least 25 valid LF samples
    # per second, with 900 consecutive bins.

    streak = []
    previous = None

    for second, power_kw, n in samples:
        if (
            n < 25
            or power_kw < 0
            or power_kw > 300
            or (
                previous is not None
                and second != previous + 1
            )
        ):
            streak = []

        previous = second

        if (
            n < 25
            or power_kw < 0
            or power_kw > 300
        ):
            continue

        streak.append((
            second, power_kw, n
        ))

        if len(streak) >= 900:
            start = len(streak) - 900

            # Charging activity must be sustained
            # at the start of the chosen window.
            if all(
                r[1] > 0.1
                for r in streak[
                    start:start + 30
                ]
            ):
                return streak[
                    start:start + 900
                ]

            if len(streak) > 930:
                streak = streak[-930:]

    return None


def kit_windows():
    import duckdb

    if not KIT.is_file():
        raise FileNotFoundError(KIT)

    connection = duckdb.connect(
        database=':memory:'
    )

    connection.execute(
        'SET threads=4'
    )

    connection.execute(
        "SET memory_limit='3GB'"
    )

    counts = Counter()
    results = []
    distinct_sessions = set()

    try:
        schema = [
            row[0]
            for row in connection.execute(
                'DESCRIBE SELECT * '
                'FROM read_parquet(?)',
                [str(KIT)]
            ).fetchall()
        ]

        required = {
            'charging_uuid',
            'timestamp_ns',
            'p_l1_w',
            'p_l2_w',
            'p_l3_w',
        }

        if not required.issubset(schema):
            raise ValueError(
                'KIT LF power columns do not '
                'match expected dataset schema: '
                + str(schema)
            )

        print(
            '[LIVE] KIT: aggregating LF measured '
            'phase power into one-second bins',
            flush=True
        )

        query = """
            SELECT
                charging_uuid,
                CAST(FLOOR(epoch(timestamp_ns)) AS BIGINT)
                    AS unix_second,
                AVG(
                    GREATEST(
                        CAST(p_l1_w AS DOUBLE)
                      + CAST(p_l2_w AS DOUBLE)
                      + CAST(p_l3_w AS DOUBLE),
                        0.0
                    )
                ) / 1000.0
                    AS mean_positive_ac_kw,
                COUNT(*) AS sample_count
            FROM read_parquet(?)
            WHERE p_l1_w IS NOT NULL
              AND p_l2_w IS NOT NULL
              AND p_l3_w IS NOT NULL
              AND isfinite(
                  CAST(p_l1_w AS DOUBLE)
              )
              AND isfinite(
                  CAST(p_l2_w AS DOUBLE)
              )
              AND isfinite(
                  CAST(p_l3_w AS DOUBLE)
              )
              AND ABS(
                  CAST(p_l1_w AS DOUBLE)
                + CAST(p_l2_w AS DOUBLE)
                + CAST(p_l3_w AS DOUBLE)
              ) <= 300000
            GROUP BY 1, 2
            ORDER BY 1, 2
        """

        cursor = connection.execute(
            query, [str(KIT)]
        )

        previous_sid = None
        buffer = []

        def finish_session(sid, samples):
            if sid is None:
                return

            distinct_sessions.add(sid)
            counts[
                'one_second_bins'
            ] += len(samples)

            window = earliest_kit_window(
                samples
            )

            if window is None:
                counts[
                    'sessions_without_900s_window'
                ] += 1
                return

            kw = np.asarray(
                [row[1] for row in window],
                dtype=float
            )

            results.append({
                'source': 'KIT_LF_AC_PHASE_POWER',
                'session_key': sid,
                'sample_resolution':
                    '1sec_means',
                'observed_bins': 900,
                'observed_interval_min': 15,
                'observed_ac_kwh_uncapped':
                    round(
                        float(
                            kw.sum() / 3600
                        ), 6
                    ),
                'observed_ac_kwh_cap_11kw':
                    round(
                        float(
                            np.minimum(
                                kw, 11
                            ).sum() / 3600
                        ), 6
                    ),
                'observed_ac_kwh_cap_50kw':
                    round(
                        float(
                            np.minimum(
                                kw, 50
                            ).sum() / 3600
                        ), 6
                    ),
                'coverage_status':
                    'FIRST_900_CONSECUTIVE_'
                    '1SEC_BINS_MIN_25_SAMPLES',
                'peak_measured_kw':
                    round(
                        float(kw.max()),
                        4
                    ),
            })

            print(
                '[LIVE] KIT sessions:',
                len(distinct_sessions),
                'valid windows:',
                len(results),
                flush=True
            )

        while True:
            batch = cursor.fetchmany(
                20000
            )

            if not batch:
                break

            for sid, second, power, n in batch:
                sid = str(sid)

                if (
                    previous_sid is not None
                    and sid != previous_sid
                ):
                    finish_session(
                        previous_sid, buffer
                    )
                    buffer = []

                previous_sid = sid

                buffer.append((
                    int(second),
                    float(power),
                    int(n),
                ))

        finish_session(
            previous_sid, buffer
        )

    finally:
        connection.close()

    counts[
        'distinct_sessions'
    ] = len(distinct_sessions)

    counts[
        'sessions_with_15min_window'
    ] = len(results)

    info = {
        'status': 'MEASURED_WINDOWS_EXTRACTED',
        'source_file':
            str(KIT.relative_to(ROOT)),
        'source_bytes': KIT.stat().st_size,
        'schema_columns': schema,
        'counts': dict(counts),
        'interpretation':
            'KIT LF phase active-power measurements. '
            'One-second bin averaging approximation; '
            '25 or more valid samples per second. '
            'Passenger EV AC charging, not electric '
            'emergency fleet battery energy.',
    }

    return results, info


def describe(rows):
    if not rows:
        return {
            'sessions_with_windows': 0
        }

    result = {
        'sessions_with_windows': len(rows)
    }

    fields = (
        'observed_ac_kwh_uncapped',
        'observed_ac_kwh_cap_11kw',
        'observed_ac_kwh_cap_50kw',
    )

    for field in fields:
        values = np.asarray(
            [row[field] for row in rows],
            dtype=float
        )

        percentiles = np.quantile(
            values,
            [0.10, 0.50, 0.90, 1.00]
        )

        result[field] = {
            'p10': round(
                float(percentiles[0]), 5
            ),
            'median': round(
                float(percentiles[1]), 5
            ),
            'p90': round(
                float(percentiles[2]), 5
            ),
            'max': round(
                float(percentiles[3]), 5
            ),
            'illustrative_battery_gain_'
            'median_eta_090_kwh':
                round(
                    float(percentiles[1])
                    * EFFICIENCY_ASSUMED,
                    5
                ),
        }

    return result


def main():
    T.mkdir(
        parents=True, exist_ok=True
    )

    audit = {
        'stage': '0.13B',
        'generated_utc':
            datetime.now(
                timezone.utc
            ).isoformat(),
        'tasks': {},
        'theoretical_15min_battery_gain_'
        'eta_090_kwh': {
            '11kw': 2.475,
            '50kw': 11.25,
        },
        'source_raw_modified': False,
        'existing_road_graphs_modified': False,
        'synthetic_measurements_generated': False,
        'assumed_charge_efficiency': 0.90,
        'caveats': [
            'Measured AC power is not battery-side energy.',
            'One 15-minute observation per charging session.',
            'Clipping to 11 or 50 kW is counterfactual.',
            'Charger power response to clipping not observed.',
            'No observed emergency vehicle charging.',
            'No real London charger availability confirmed.',
            'No observed mission completion inferred.',
        ],
    }

    all_rows = []

    for name, function in (
        ('epfl', epfl_windows),
        ('kit', kit_windows),
    ):
        try:
            rows, info = function()

            info['distribution'] = (
                describe(rows)
            )

            audit['tasks'][name] = info

            all_rows.extend(rows)

        except Exception as exc:
            audit['tasks'][name] = {
                'status': 'FAILED',
                'error':
                    f'{type(exc).__name__}: '
                    f'{str(exc)[:1000]}',
            }

        print(
            '[LIVE]',
            name,
            audit['tasks'][name]['status'],
            flush=True
        )

    if all_rows:
        columns = [
            'source',
            'session_key',
            'sample_resolution',
            'observed_bins',
            'observed_interval_min',
            'observed_ac_kwh_uncapped',
            'observed_ac_kwh_cap_11kw',
            'observed_ac_kwh_cap_50kw',
            'coverage_status',
            'peak_measured_kw',
        ]

        temp = Path(
            str(WINDOWS) + '.part'
        )

        with temp.open(
            'w',
            newline='',
            encoding='utf-8'
        ) as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=columns
            )
            writer.writeheader()
            writer.writerows(all_rows)

        temp.replace(WINDOWS)

        audit['windows_csv'] = (
            str(WINDOWS.relative_to(ROOT))
        )

        audit['windows_csv_sha256'] = (
            digest(WINDOWS)
        )

    temp = Path(
        str(REPORT) + '.part'
    )

    temp.write_text(
        json.dumps(
            audit,
            indent=2,
            ensure_ascii=False
        ) + '\n',
        encoding='utf-8'
    )

    temp.replace(REPORT)


if __name__ == '__main__':
    main()
