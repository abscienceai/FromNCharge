#!/usr/bin/env python3
"""Repair Excel dates and evaluate a 2025 temporal holdout."""

import csv
import hashlib
import json
import math
import re
import sqlite3
import statistics

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from scipy.optimize import least_squares

ROOT = Path("/home/msoylu/alper/FromNCharge")
T = ROOT / "results/tables"

DB = (
    ROOT / "data/processed/london/"
    "london_linked.sqlite3"
)

ROUTED = T / "london_2025_fire_routed_dispatches.csv"
OLD_PAIRS = T / "london_2025_fire_station_incident_pairs.csv"
NEW_PAIRS = T / "london_2025_fire_station_incident_pairs_dated.csv"
REPORT = T / "stage10g_london_temporal_holdout.json"

EXCEL_BASE = datetime(1899, 12, 30)


def sha256(path):
    h = hashlib.sha256()

    with path.open("rb") as f:
        for block in iter(
            lambda: f.read(1048576), b""
        ):
            h.update(block)

    return h.hexdigest()


def parse_date(raw):
    value = str(raw or "").strip()

    if not value or value.upper() in {
        "NULL", "NONE", "NAN"
    }:
        return None, "missing"

    if re.fullmatch(
        r"\d{5}(?:\.\d+)?", value
    ):
        serial = float(value)

        if (
            math.isfinite(serial)
            and 30000 <= serial <= 60000
        ):
            date = (
                EXCEL_BASE
                + timedelta(days=serial)
            ).date()

            return date, "excel_1900_serial"

    formats = (
        "%Y-%m-%d",
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%Y/%m/%d",
        "%d/%m/%y",
        "%Y%m%d",
    )

    for fmt in formats:
        try:
            text = (
                value[:10]
                if fmt == "%Y-%m-%d"
                else value
            )

            return (
                datetime.strptime(
                    text, fmt
                ).date(),
                "text_date"
            )

        except ValueError:
            pass

    return None, "unrecognized"


def finite(raw, positive=False):
    try:
        value = float(raw)

        if (
            math.isfinite(value)
            and (not positive or value > 0)
        ):
            return value

    except (ValueError, TypeError):
        pass

    raise ValueError(
        "Invalid numeric observation: "
        + str(raw)[:40]
    )


def read_dates():
    db = sqlite3.connect(
        f"file:{DB}?mode=ro",
        uri=True
    )
    db.execute("PRAGMA query_only=ON")

    dates = {}
    formats = Counter()
    issues = []

    try:
        query = """
            SELECT
                incident_number,
                date_of_call_raw,
                cal_year
            FROM incidents
            WHERE CAST(cal_year AS INTEGER)=2025
        """

        for iid_raw, raw_date, year in db.execute(query):
            iid = str(iid_raw)
            date, fmt = parse_date(raw_date)

            formats[fmt] += 1

            if iid in dates:
                raise ValueError(
                    "Duplicate incident ID: " + iid
                )

            if date is None or date.year != 2025:
                if len(issues) < 12:
                    issues.append({
                        "incident": iid,
                        "raw_date": str(raw_date)[:50],
                        "parsed": str(date),
                        "format": fmt,
                    })
            else:
                dates[iid] = date

    finally:
        db.close()

    return dates, dict(formats), issues


def read_dispatch_pairs(dates):
    groups = defaultdict(list)
    counts = Counter()
    missing = []
    source_rows = set()

    with ROUTED.open(
        newline="",
        encoding="utf-8-sig"
    ) as f:

        reader = csv.DictReader(f)

        required = {
            "source_csv_row",
            "incident_number",
            "station_name",
            "observed_travel_s",
            "directed_distance_m",
            "incident_snap_m",
        }

        if not required.issubset(
            reader.fieldnames or []
        ):
            raise ValueError(
                "Routed dispatch columns missing"
            )

        for row in reader:
            counts["input_dispatches"] += 1

            source_id = row["source_csv_row"]

            if source_id in source_rows:
                raise ValueError(
                    "Duplicate source CSV row"
                )

            source_rows.add(source_id)

            iid = row["incident_number"]
            station = row["station_name"]

            seconds = finite(
                row["observed_travel_s"],
                positive=True
            )

            distance = finite(
                row["directed_distance_m"]
            )

            snap = finite(
                row["incident_snap_m"]
            )

            if (
                distance < 0
                or snap > 150.01
                or not (0 < seconds <= 7200)
            ):
                raise ValueError(
                    "Previous validated filters changed"
                )

            if iid not in dates:
                counts[
                    "dispatches_without_valid_2025_date"
                ] += 1

                if len(missing) < 10:
                    missing.append(iid)

                continue

            groups[(iid, station)].append(
                (seconds, distance, snap)
            )

    pairs = []

    for (iid, station), values in sorted(
        groups.items()
    ):
        distances = [
            item[1] for item in values
        ]

        if (
            max(distances) - min(distances)
            > 0.001
        ):
            raise ValueError(
                "Inconsistent station-incident distance"
            )

        day = dates[iid]
        times = [
            item[0] for item in values
        ]

        pairs.append({
            "incident_number": iid,
            "station_name": station,
            "date": day.isoformat(),
            "month": day.month,
            "dispatch_count": len(values),
            "observed_median_travel_s":
                float(statistics.median(times)),
            "directed_distance_m":
                distances[0],
            "median_incident_snap_m":
                float(statistics.median(
                    item[2] for item in values
                )),
        })

    counts["unique_pairs"] = len(pairs)
    counts["multiple_dispatch_pairs"] = sum(
        p["dispatch_count"] > 1
        for p in pairs
    )

    return pairs, dict(counts), missing


def verify_previous_pairs(pairs):
    with OLD_PAIRS.open(
        newline="",
        encoding="utf-8-sig"
    ) as f:
        original = {
            (
                row["incident_number"],
                row["station_name"]
            ): row
            for row in csv.DictReader(f)
        }

    if len(original) != len(pairs):
        raise ValueError(
            "Original pair count differs"
        )

    for p in pairs:
        key = (
            p["incident_number"],
            p["station_name"]
        )

        if key not in original:
            raise ValueError(
                "Previous pair missing"
            )

        old = original[key]

        if (
            int(old["dispatch_count"])
            != p["dispatch_count"]
            or abs(
                float(old["observed_median_travel_s"])
                - p["observed_median_travel_s"]
            ) > 1e-6
            or abs(
                float(old["directed_distance_m"])
                - p["directed_distance_m"]
            ) > 1e-5
        ):
            raise ValueError(
                "Previous pair aggregation mismatch"
            )

    return len(original)


def metrics(y, predicted):
    error = (
        np.asarray(predicted)
        - np.asarray(y)
    )

    absolute = np.abs(error)

    return {
        "n": int(len(error)),
        "mae_s": round(
            float(absolute.mean()), 3
        ),
        "rmse_s": round(
            float(np.sqrt(
                np.mean(error * error)
            )), 3
        ),
        "median_ae_s": round(
            float(np.median(absolute)), 3
        ),
        "p90_ae_s": round(
            float(np.quantile(
                absolute, 0.9
            )), 3
        ),
        "bias_s": round(
            float(error.mean()), 3
        ),
        "within_60s": round(
            float(
                (absolute <= 60).mean()
            ), 5
        ),
        "within_120s": round(
            float(
                (absolute <= 120).mean()
            ), 5
        ),
    }


def bootstrap(test, y, model, other):
    ids = np.array([
        p["incident_number"]
        for p in test
    ])

    unique, inverse = np.unique(
        ids,
        return_inverse=True
    )

    delta = (
        np.abs(model - y)
        - np.abs(other - y)
    )

    sums = np.bincount(
        inverse,
        weights=delta
    )

    sizes = np.bincount(inverse)

    rng = np.random.default_rng(20261108)
    repetitions = 800
    draws = np.empty(repetitions)

    for i in range(repetitions):
        selection = rng.integers(
            0,
            len(unique),
            size=len(unique)
        )

        draws[i] = (
            sums[selection].sum()
            / sizes[selection].sum()
        )

    return {
        "delta_mae_s": round(
            float(delta.mean()), 4
        ),
        "cluster_bootstrap_95ci_s": [
            round(float(q), 4)
            for q in np.quantile(
                draws, [0.025, 0.975]
            )
        ],
        "bootstrap_incident_clusters":
            int(len(unique)),
        "bootstrap_repetitions":
            repetitions,
        "seed": 20261108,
    }


def validate(pairs):
    train = [
        p for p in pairs
        if p["month"] <= 9
    ]

    test = [
        p for p in pairs
        if p["month"] >= 10
    ]

    train_ids = {
        p["incident_number"]
        for p in train
    }

    test_ids = {
        p["incident_number"]
        for p in test
    }

    overlap = train_ids & test_ids

    report = {
        "status": "NOT_EVALUATED",
        "split":
            "Jan-Sep 2025 training; "
            "Oct-Dec 2025 holdout",
        "evaluation_unit":
            "median travel time per station-incident pair",
        "train_pairs": len(train),
        "holdout_pairs": len(test),
        "train_unique_incidents":
            len(train_ids),
        "holdout_unique_incidents":
            len(test_ids),
        "train_test_incident_overlap":
            len(overlap),
        "month_pair_counts": dict(
            sorted(
                Counter(
                    str(p["month"]).zfill(2)
                    for p in pairs
                ).items()
            )
        ),
    }

    if overlap:
        report["status"] = (
            "FAILED_INCIDENT_LEAKAGE"
        )
        return report

    if len(train) < 100 or len(test) < 30:
        report["status"] = (
            "INSUFFICIENT_DATED_DATA"
        )
        return report

    x_train = np.array([
        p["directed_distance_m"] / 1000
        for p in train
    ])

    y_train = np.array([
        p["observed_median_travel_s"]
        for p in train
    ])

    x_test = np.array([
        p["directed_distance_m"] / 1000
        for p in test
    ])

    y_test = np.array([
        p["observed_median_travel_s"]
        for p in test
    ])

    global_median = float(
        np.median(y_train)
    )

    grouped = defaultdict(list)

    for p in train:
        grouped[
            p["station_name"]
        ].append(
            p["observed_median_travel_s"]
        )

    station_median = {
        key: float(np.median(values))
        for key, values in grouped.items()
    }

    initial_slope = min(
        max(
            (global_median - 60)
            / max(
                float(np.median(x_train)),
                0.05
            ),
            1.0
        ),
        3599.0
    )

    fitted = least_squares(
        lambda params:
            params[0]
            + params[1] * x_train
            - y_train,
        x0=[60.0, initial_slope],
        bounds=(
            [0.0, 0.0],
            [1800.0, 3600.0]
        ),
        loss="soft_l1",
        f_scale=60.0,
        max_nfev=200,
    )

    if not fitted.success:
        report["status"] = (
            "OPTIMIZER_FAILED"
        )
        report["message"] = str(
            fitted.message
        )
        return report

    intercept, slope = map(
        float, fitted.x
    )

    prediction_model = (
        intercept + slope * x_test
    )

    prediction_global = np.full_like(
        y_test,
        global_median
    )

    prediction_station = np.array([
        station_median.get(
            p["station_name"],
            global_median
        )
        for p in test
    ])

    report.update({
        "status":
            "TEMPORAL_HOLDOUT_EVALUATED",
        "fitted_intercept_s":
            round(intercept, 5),
        "fitted_slope_s_per_km":
            round(slope, 5),
        "global_train_median_s":
            round(global_median, 5),
        "stations_with_train_data":
            len(station_median),
        "holdout_station_fallback_pairs":
            sum(
                p["station_name"]
                not in station_median
                for p in test
            ),
        "train_distance_model":
            metrics(
                y_train,
                intercept
                + slope * x_train
            ),
        "holdout_global_median":
            metrics(
                y_test, prediction_global
            ),
        "holdout_station_median":
            metrics(
                y_test, prediction_station
            ),
        "holdout_distance_model":
            metrics(
                y_test, prediction_model
            ),
        "model_minus_global":
            bootstrap(
                test,
                y_test,
                prediction_model,
                prediction_global
            ),
        "model_minus_station":
            bootstrap(
                test,
                y_test,
                prediction_model,
                prediction_station
            ),
        "test_data_used_to_fit": False,
    })

    for p in train:
        p["split"] = "train"
        p["prediction_distance_s"] = round(
            intercept
            + slope * p["directed_distance_m"]
            / 1000,
            5
        )
        p["prediction_global_s"] = round(
            global_median, 5
        )
        p["prediction_station_median_s"] = round(
            station_median[p["station_name"]],
            5
        )

    for p, model, global_p, station_p in zip(
        test,
        prediction_model,
        prediction_global,
        prediction_station
    ):
        p["split"] = "holdout"
        p["prediction_distance_s"] = round(
            float(model), 5
        )
        p["prediction_global_s"] = round(
            float(global_p), 5
        )
        p["prediction_station_median_s"] = round(
            float(station_p), 5
        )

    return report


def main():
    output = {
        "stage": "0.10G",
        "created_utc":
            datetime.now(timezone.utc).isoformat(),
        "status": "STARTED",
        "date_origin":
            "Excel 1900 system, 1899-12-30",
        "new_route_calculation": False,
        "raw_sources_modified": False,
        "road_graphs_modified": False,
        "synthetic_empirical_records_generated":
            False,
    }

    try:
        output["routed_dispatches_sha256"] = (
            sha256(ROUTED)
        )

        output["original_pairs_sha256"] = (
            sha256(OLD_PAIRS)
        )

        dates, formats, problems = read_dates()

        output["date_formats"] = formats
        output["date_issue_examples"] = problems

        output["excel_45658_converted"] = str(
            parse_date("45658")[0]
        )

        pairs, counts, missing = (
            read_dispatch_pairs(dates)
        )

        output["dispatch_validation"] = counts
        output["missing_date_examples"] = missing

        output["original_pairs_verified"] = (
            verify_previous_pairs(pairs)
        )

        if counts.get(
            "dispatches_without_valid_2025_date",
            0
        ):
            output["status"] = (
                "FAILED_MISSING_DATES"
            )

        else:
            output["holdout"] = validate(pairs)
            output["status"] = (
                output["holdout"]["status"]
            )

            fields = [
                "incident_number",
                "station_name",
                "date",
                "month",
                "dispatch_count",
                "observed_median_travel_s",
                "directed_distance_m",
                "median_incident_snap_m",
                "split",
                "prediction_distance_s",
                "prediction_global_s",
                "prediction_station_median_s",
            ]

            temporary = NEW_PAIRS.with_suffix(
                ".csv.part"
            )

            with temporary.open(
                "w",
                newline="",
                encoding="utf-8"
            ) as f:
                writer = csv.DictWriter(
                    f,
                    fieldnames=fields,
                    extrasaction="ignore"
                )

                writer.writeheader()
                writer.writerows(pairs)

            temporary.replace(NEW_PAIRS)

            output["dated_pair_file"] = str(
                NEW_PAIRS.relative_to(ROOT)
            )

            output["dated_pair_sha256"] = (
                sha256(NEW_PAIRS)
            )

    except Exception as exc:
        output["status"] = "FAILED"
        output["error"] = (
            f"{type(exc).__name__}: "
            f"{str(exc)[:500]}"
        )

    temporary = REPORT.with_suffix(
        ".json.part"
    )

    temporary.write_text(
        json.dumps(
            output,
            indent=2,
            ensure_ascii=False
        ) + "\n",
        encoding="utf-8"
    )

    temporary.replace(REPORT)


if __name__ == "__main__":
    main()
