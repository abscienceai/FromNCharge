#!/usr/bin/env python3
"""Full London 2025 Fire routing and temporal holdout validation."""

import csv
import json
import math
import re
import sqlite3
import statistics
import sys

from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.optimize import least_squares
from scipy.sparse.csgraph import dijkstra

ROOT = Path("/home/msoylu/alper/FromNCharge")
sys.path.insert(0, str(ROOT / "src/cities"))

from stage10e_london_incident_pilot import (
    load_graph,
    load_stations,
    read_db,
    norm,
    number,
)

TABLES = ROOT / "results/tables"

INCDB = (
    ROOT / "data/processed/london/london_linked.sqlite3"
)
GRAPH = (
    ROOT / "data/processed/roads/london/london_roads.sqlite3"
)
SNAP = TABLES / "london_2025_incident_road_snap.csv"
OUT = TABLES / "stage10f_london_temporal_validation.json"

DISPATCH_CSV = (
    TABLES / "london_2025_fire_routed_dispatches.csv"
)
PAIR_CSV = (
    TABLES / "london_2025_fire_station_incident_pairs.csv"
)


def parse_date(value):
    raw = str(value or "").strip()

    if not raw or raw.upper() == "NULL":
        return None

    if re.match(r"^\d{4}-\d{2}-\d{2}", raw):
        try:
            return datetime.strptime(
                raw[:10], "%Y-%m-%d"
            ).date()
        except ValueError:
            return None

    cleaned = raw.split(" ")[0].split("T")[0]

    # UK source date convention: day first.
    formats = (
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%d/%m/%y",
        "%d-%b-%Y",
        "%Y/%m/%d",
        "%Y%m%d",
    )

    for fmt in formats:
        try:
            return datetime.strptime(
                cleaned, fmt
            ).date()
        except ValueError:
            pass

    return None


def load_incident_snaps(index):
    mapping = {}
    stats = Counter()

    with SNAP.open(
        newline="", encoding="utf-8-sig"
    ) as handle:
        for row in csv.DictReader(handle):
            stats["snap_rows"] += 1

            if (
                str(row["cal_year"]) != "2025"
                or row["incident_group"] != "Fire"
            ):
                continue

            stats["fire_snap_rows"] += 1

            iid = str(row["incident_number"])
            node_raw = row["nearest_node_id"].strip()
            distance = number(
                row["straight_line_snap_m"]
            )

            eligible = (
                row["strict_eligible"] == "1"
                and row["in_largest_scc"] == "1"
                and row["within_150m"] == "1"
                and bool(node_raw)
                and distance is not None
                and distance <= 150
            )

            if not eligible:
                stats["excluded_snap_or_strict"] += 1
                continue

            node = int(node_raw)

            if node not in index:
                stats["node_missing"] += 1
                continue

            if iid in mapping:
                raise RuntimeError(
                    "Duplicate incident in snap file: " + iid
                )

            mapping[iid] = {
                "node_index": index[node],
                "snap_distance_m": distance,
            }

    return mapping, dict(stats)


def query_dispatches(db, mapping, stations):
    sql = """
        SELECT
            s.source_csv_row,
            s.mobilisation_id,
            s.incident_number,
            s.station_name,
            s.travel_s,
            i.date_of_call_raw
        FROM strict_spatial_calibration AS s
        JOIN incidents AS i
          ON i.incident_number = s.incident_number
        WHERE CAST(s.cal_year AS INTEGER) = 2025
          AND s.incident_group = 'Fire'
        ORDER BY s.source_csv_row
    """

    eligible = defaultdict(list)
    counts = Counter()
    date_examples = []
    seen = set()

    for (
        source_row, mobilisation_id, incident_id,
        station_name, travel, raw_date
    ) in db.execute(sql):

        counts["strict_2025_fire_dispatch_rows"] += 1

        iid = str(incident_id)
        incident = mapping.get(iid)

        if incident is None:
            counts["incident_outside_analysis_cohort"] += 1
            continue

        station_key = norm(station_name)
        station = stations.get(station_key)

        if station is None or not station["scc"]:
            counts[
                "unmatched_or_outside_scc_station"
            ] += 1
            continue

        seconds = number(travel)

        if seconds is None or not (0 < seconds <= 7200):
            counts["invalid_travel_seconds"] += 1
            continue

        date = parse_date(raw_date)

        if date is None or date.year != 2025:
            counts["unparsed_or_wrong_year_date"] += 1

            if (
                len(date_examples) < 8
                and str(raw_date) not in date_examples
            ):
                date_examples.append(
                    str(raw_date)[:80]
                )

        key = str(source_row)

        if key in seen:
            raise RuntimeError(
                "Duplicate source CSV row in strict view"
            )

        seen.add(key)

        eligible[station_key].append({
            "source_csv_row": key,
            "mobilisation_id": str(
                mobilisation_id or ""
            ),
            "incident_number": iid,
            "station_name": station["name"],
            "station_index": station["index"],
            "incident_index":
                incident["node_index"],
            "incident_snap_m":
                incident["snap_distance_m"],
            "observed_travel_s": float(seconds),
            "date": (
                date.isoformat()
                if date else ""
            ),
            "month": (
                date.month
                if date else None
            ),
        })

        counts["routable_dispatch_candidates"] += 1

    return eligible, dict(counts), date_examples


def route_all(graph, eligible):
    routed = []
    counts = Counter()

    station_names = sorted(eligible)

    for j, key in enumerate(station_names, 1):
        recs = eligible[key]
        origin = recs[0]["station_index"]

        distances = dijkstra(
            graph,
            directed=True,
            indices=origin,
            return_predecessors=False,
        )

        for rec in recs:
            distance = float(
                distances[rec["incident_index"]]
            )

            if not math.isfinite(distance):
                counts[
                    "unexpected_unreachable_route"
                ] += 1
                continue

            if distance == 0:
                counts["zero_length_route"] += 1

            rec["directed_distance_m"] = distance
            rec["implied_speed_kmh"] = (
                distance / rec["observed_travel_s"] * 3.6
            )

            if rec["implied_speed_kmh"] > 150:
                counts[
                    "implied_speed_over_150_kmh"
                ] += 1

            if rec["implied_speed_kmh"] < 3:
                counts[
                    "implied_speed_under_3_kmh"
                ] += 1

            routed.append(rec)

        if (
            j == 1
            or j % 10 == 0
            or j == len(station_names)
        ):
            print(
                f"[LIVE] Routed {j}/{len(station_names)} "
                f"stations; dispatches {len(routed):,}",
                flush=True
            )

    counts["stations_routed"] = len(station_names)
    counts["dispatch_rows_routed"] = len(routed)

    return routed, dict(counts)


def group_pairs(routed):
    groups = defaultdict(list)

    for row in routed:
        key = (
            row["incident_number"],
            row["station_name"],
        )
        groups[key].append(row)

    pairs = []

    for (iid, station), records in sorted(groups.items()):
        distances = [
            r["directed_distance_m"]
            for r in records
        ]
        dates = {
            r["date"] for r in records
        }

        if (
            len(dates) != 1
            or max(distances) - min(distances) > 0.001
        ):
            raise RuntimeError(
                "Inconsistent station-incident pair"
            )

        times = [
            r["observed_travel_s"]
            for r in records
        ]

        pairs.append({
            "incident_number": iid,
            "station_name": station,
            "date": records[0]["date"],
            "month": records[0]["month"],
            "dispatch_count": len(records),
            "observed_median_travel_s":
                float(statistics.median(times)),
            "observed_min_travel_s": float(min(times)),
            "observed_max_travel_s": float(max(times)),
            "directed_distance_m": distances[0],
        })

    return pairs


def evaluate(y, predicted):
    error = predicted - y
    absolute = np.abs(error)

    return {
        "n": int(y.size),
        "mae_s": round(
            float(absolute.mean()), 3
        ),
        "rmse_s": round(
            float(np.sqrt(np.mean(error ** 2))), 3
        ),
        "median_absolute_error_s": round(
            float(np.median(absolute)), 3
        ),
        "p90_absolute_error_s": round(
            float(np.quantile(absolute, 0.9)), 3
        ),
        "mean_bias_s": round(
            float(error.mean()), 3
        ),
        "within_60s_fraction": round(
            float((absolute <= 60).mean()), 5
        ),
        "within_120s_fraction": round(
            float((absolute <= 120).mean()), 5
        ),
    }


def model_holdout(pairs):
    train = [
        p for p in pairs
        if p["month"] is not None
        and p["month"] <= 9
    ]
    test = [
        p for p in pairs
        if p["month"] is not None
        and p["month"] >= 10
    ]

    train_incidents = {
        p["incident_number"] for p in train
    }
    test_incidents = {
        p["incident_number"] for p in test
    }

    result = {
        "status": "NOT_FITTED",
        "split":
            "TRAIN Jan-Sep 2025 / HOLDOUT Oct-Dec 2025",
        "evaluation_unit":
            "unique station-incident pair",
        "target":
            "median observed travel time per pair",
        "train_pairs": len(train),
        "test_pairs": len(test),
        "train_unique_incidents":
            len(train_incidents),
        "test_unique_incidents":
            len(test_incidents),
        "unparsed_date_pairs": sum(
            p["month"] is None for p in pairs
        ),
    }

    if len(train) < 100 or len(test) < 30:
        result["status"] = (
            "SKIPPED_INSUFFICIENT_TEMPORAL_DATA"
        )
        return result

    if train_incidents & test_incidents:
        result["status"] = "FAILED_INCIDENT_LEAKAGE"
        return result

    def arrays(items):
        x = np.array([
            p["directed_distance_m"] / 1000
            for p in items
        ], dtype=float)

        y = np.array([
            p["observed_median_travel_s"]
            for p in items
        ], dtype=float)

        return x, y

    x_train, y_train = arrays(train)
    x_test, y_test = arrays(test)

    baseline = float(
        np.median(y_train)
    )

    slope_initial = max(
        1.0,
        (np.median(y_train) - 60)
        / max(np.median(x_train), 0.05)
    )
    slope_initial = min(slope_initial, 3599.0)

    solution = least_squares(
        lambda theta:
            theta[0] + theta[1] * x_train - y_train,
        x0=np.array([60.0, slope_initial]),
        bounds=(
            [0.0, 0.0],
            [1800.0, 3600.0]
        ),
        loss="soft_l1",
        f_scale=60.0,
        max_nfev=150,
    )

    if not solution.success:
        result["status"] = "FAILED_OPTIMIZER"
        result["optimizer_message"] = str(
            solution.message
        )
        return result

    intercept, slope = map(
        float, solution.x
    )

    predicted_train = (
        intercept + slope * x_train
    )
    predicted_test = (
        intercept + slope * x_test
    )
    constant_test = np.full(
        len(y_test), baseline
    )

    model_error = np.abs(
        y_test - predicted_test
    )
    constant_error = np.abs(
        y_test - constant_test
    )

    result.update({
        "status": "TEMPORAL_HOLDOUT_EVALUATED",
        "model":
            "nonnegative robust affine distance model",
        "optimizer":
            "soft_l1, f_scale=60 seconds",
        "training_median_constant_s":
            round(baseline, 4),
        "fitted_intercept_s":
            round(intercept, 5),
        "fitted_slope_s_per_km":
            round(slope, 5),
        "train_distance_model":
            evaluate(y_train, predicted_train),
        "test_constant_baseline":
            evaluate(y_test, constant_test),
        "test_distance_model":
            evaluate(y_test, predicted_test),
        "test_mae_delta_model_minus_constant_s":
            round(
                float(
                    model_error.mean()
                    - constant_error.mean()
                ), 4
            ),
        "incident_overlap_with_train": False,
        "test_used_to_fit_parameters": False,
    })

    # Cluster-resampling uncertainty calculation,
    # using only existing real observations.
    ids = np.array([
        p["incident_number"] for p in test
    ])

    unique, inverse = np.unique(
        ids, return_inverse=True
    )

    differences = (
        model_error - constant_error
    )

    sums = np.bincount(
        inverse, weights=differences
    )
    sizes = np.bincount(inverse)

    rng = np.random.default_rng(20261108)
    draws = []

    for _ in range(300):
        sample = rng.integers(
            0, len(unique),
            size=len(unique)
        )
        draws.append(
            float(
                sums[sample].sum()
                / sizes[sample].sum()
            )
        )

    result[
        "test_mae_delta_cluster_bootstrap_95pct_ci_s"
    ] = [
        round(
            float(np.quantile(draws, q)), 4
        )
        for q in (0.025, 0.975)
    ]

    result["bootstrap_clusters"] = len(unique)
    result["bootstrap_repetitions"] = 300

    for row in train:
        row["split"] = "train"
        row["predicted_distance_s"] = (
            intercept
            + slope * row["directed_distance_m"] / 1000
        )
        row["predicted_constant_s"] = baseline

    for row in test:
        row["split"] = "holdout"
        row["predicted_distance_s"] = (
            intercept
            + slope * row["directed_distance_m"] / 1000
        )
        row["predicted_constant_s"] = baseline

    return result


def write_csv(path, rows, fields):
    temp = path.with_suffix(
        path.suffix + ".part"
    )

    try:
        with temp.open(
            "w",
            newline="",
            encoding="utf-8"
        ) as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=fields,
                extrasaction="ignore",
            )
            writer.writeheader()
            writer.writerows(rows)

        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def main():
    roads = read_db(GRAPH)
    incidents_db = read_db(INCDB)

    try:
        (
            graph, index, labels,
            largest, graph_info
        ) = load_graph(roads)

        stations = load_stations(
            index, labels, largest
        )

        incident_mapping, snap_report = (
            load_incident_snaps(index)
        )

        (
            eligible, dispatch_report, date_examples
        ) = query_dispatches(
            incidents_db,
            incident_mapping,
            stations
        )

        routed, routing_report = route_all(
            graph, eligible
        )

        pairs = group_pairs(routed)

        holdout = model_holdout(pairs)

    finally:
        roads.close()
        incidents_db.close()

    write_csv(
        DISPATCH_CSV,
        routed,
        [
            "source_csv_row",
            "mobilisation_id",
            "incident_number",
            "station_name",
            "date",
            "observed_travel_s",
            "directed_distance_m",
            "incident_snap_m",
            "implied_speed_kmh",
        ],
    )

    write_csv(
        PAIR_CSV,
        pairs,
        [
            "incident_number",
            "station_name",
            "date",
            "dispatch_count",
            "observed_median_travel_s",
            "observed_min_travel_s",
            "observed_max_travel_s",
            "directed_distance_m",
            "split",
            "predicted_distance_s",
            "predicted_constant_s",
        ],
    )

    report = {
        "stage": "0.10F",
        "created_utc":
            datetime.now(timezone.utc).isoformat(),
        "study_population":
            "London 2025 Fire strict spatial dispatches",
        "graph": graph_info,
        "station_count": len(stations),
        "incident_snap_cohort": snap_report,
        "dispatch_screening": dispatch_report,
        "unparsed_date_examples": date_examples,
        "routing": routing_report,
        "station_incident_pairs": len(pairs),
        "pairs_with_multiple_dispatches": sum(
            p["dispatch_count"] > 1
            for p in pairs
        ),
        "median_pair_route_distance_m": (
            round(
                float(statistics.median(
                    p["directed_distance_m"]
                    for p in pairs
                )), 3
            )
            if pairs else None
        ),
        "holdout": holdout,
        "artifacts": {
            "routed_dispatches":
                str(DISPATCH_CSV.relative_to(ROOT)),
            "station_incident_pairs":
                str(PAIR_CSV.relative_to(ROOT)),
        },
        "limitations": [
            "2025 events linked to near-2026 OSM roads",
            "Nearest OSM nodes rather than road access points",
            "Turn restrictions not applied",
            "Historical traffic not reconstructed",
            "Emergency access and vehicle clearance not modeled",
            "Incident coordinate availability is selective",
            "Shortest route is not observed vehicle trajectory",
            "Travel-time calibration is not mission validation",
        ],
        "raw_data_modified": False,
        "road_graph_modified": False,
        "synthetic_empirical_records_generated": False,
    }

    temporary = OUT.with_suffix(".json.part")

    try:
        temporary.write_text(
            json.dumps(
                report,
                indent=2,
                ensure_ascii=False
            ) + "\n",
            encoding="utf-8"
        )
        temporary.replace(OUT)
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
