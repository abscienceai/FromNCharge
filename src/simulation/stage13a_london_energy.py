#!/usr/bin/env python3
"""Observed London Fire routes and counterfactual energy envelopes."""

import csv
import hashlib
import json
import math
import statistics
import sys

from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.sparse.csgraph import dijkstra

ROOT = Path("/home/msoylu/alper/FromNCharge")
TABLES = ROOT / "results/tables"

sys.path.insert(
    0, str(ROOT / "src/cities")
)

from stage10e_london_incident_pilot import (
    load_graph,
    load_stations,
    read_db,
)

GRAPH = (
    ROOT / "data/processed/roads/london/"
    "london_roads.sqlite3"
)

PAIRS = (
    TABLES /
    "london_2025_fire_station_incident_pairs_dated.csv"
)

SNAPS = (
    TABLES / "london_2025_incident_road_snap.csv"
)

PREVIOUS = (
    TABLES / "stage10g_london_temporal_holdout.json"
)

ROUNDTRIP = (
    TABLES / "stage13a_london_fire_roundtrip_geometry.csv"
)

SENSITIVITY = (
    TABLES /
    "stage13a_london_energy_feasibility_sensitivity.csv"
)

REPORT = (
    TABLES / "stage13a_london_mission_energy_envelope.json"
)

# Hypothetical profiles, NOT measured emergency vehicles.
PROFILES = [
    {
        "label": "scenario_L",
        "battery_kwh": 80.0,
        "traction_kwh_per_km": 0.30,
        "scene_aux_kw": 1.0,
        "arrival_reserve_fraction": 0.10,
    },
    {
        "label": "scenario_M",
        "battery_kwh": 140.0,
        "traction_kwh_per_km": 0.65,
        "scene_aux_kw": 2.5,
        "arrival_reserve_fraction": 0.15,
    },
    {
        "label": "scenario_H",
        "battery_kwh": 240.0,
        "traction_kwh_per_km": 1.20,
        "scene_aux_kw": 5.0,
        "arrival_reserve_fraction": 0.20,
    },
]

START_SOC = [0.10, 0.15, 0.25, 0.50]
SCENE_MIN = [30, 90]
DEADLINE_MIN = [60, 120]
RESERVE_POWER_KW = [0.0, 11.0, 50.0]

PRE_EVENT_CHARGE_MIN = 15.0
ASSUMED_CHARGE_EFFICIENCY = 0.90


def checksum(path):
    h = hashlib.sha256()

    with path.open("rb") as f:
        for block in iter(
            lambda: f.read(2 * 1024 * 1024), b""
        ):
            h.update(block)

    return h.hexdigest()


def atomic_csv(path, rows, columns):
    temp = Path(str(path) + ".part")

    try:
        with temp.open(
            "w", newline="", encoding="utf-8"
        ) as f:
            writer = csv.DictWriter(
                f,
                fieldnames=columns,
                extrasaction="ignore",
            )
            writer.writeheader()
            writer.writerows(rows)

        temp.replace(path)

    finally:
        temp.unlink(missing_ok=True)


def load_verified_inputs():
    previous = json.loads(
        PREVIOUS.read_text(encoding="utf-8")
    )

    if previous.get("status") != (
        "TEMPORAL_HOLDOUT_EVALUATED"
    ):
        raise ValueError(
            "Stage 0.10G validation missing"
        )

    if checksum(PAIRS) != previous["dated_pair_sha256"]:
        raise ValueError(
            "Previously verified pair file changed"
        )

    holdout = previous["holdout"]

    intercept = float(
        holdout["fitted_intercept_s"]
    )

    slope = float(
        holdout["fitted_slope_s_per_km"]
    )

    if not (
        math.isfinite(intercept)
        and math.isfinite(slope)
        and intercept >= 0
        and slope >= 0
    ):
        raise ValueError(
            "Invalid previous travel model"
        )

    pairs = []
    seen_pairs = set()

    with PAIRS.open(
        newline="", encoding="utf-8-sig"
    ) as f:
        for row in csv.DictReader(f):
            key = (
                row["incident_number"],
                row["station_name"],
            )

            if key in seen_pairs:
                raise ValueError(
                    "Duplicate station-incident pair"
                )

            seen_pairs.add(key)

            split = row["split"]

            if split not in ("train", "holdout"):
                raise ValueError(
                    "Unknown temporal split"
                )

            distance = float(
                row["directed_distance_m"]
            )

            seconds = float(
                row["observed_median_travel_s"]
            )

            if not (
                math.isfinite(distance)
                and math.isfinite(seconds)
                and distance >= 0
                and seconds > 0
            ):
                raise ValueError(
                    "Invalid empirical distance or time"
                )

            pairs.append({
                "incident_number":
                    row["incident_number"],
                "station_name":
                    row["station_name"],
                "date": row["date"],
                "split": split,
                "dispatch_count":
                    int(row["dispatch_count"]),
                "outbound_distance_m": distance,
                "observed_outbound_travel_s":
                    seconds,
            })

    if (
        len(pairs)
        != previous["original_pairs_verified"]
    ):
        raise ValueError(
            "Unexpected number of verified pairs"
        )

    train_count = sum(
        p["split"] == "train"
        for p in pairs
    )

    test_count = sum(
        p["split"] == "holdout"
        for p in pairs
    )

    if (
        train_count != holdout["train_pairs"]
        or test_count != holdout["holdout_pairs"]
    ):
        raise ValueError(
            "Training/test population mismatch"
        )

    needed = {
        p["incident_number"]
        for p in pairs
    }

    incident_nodes = {}

    with SNAPS.open(
        newline="", encoding="utf-8-sig"
    ) as f:
        for row in csv.DictReader(f):
            iid = row["incident_number"]

            if iid not in needed:
                continue

            if iid in incident_nodes:
                raise ValueError(
                    "Duplicate incident node"
                )

            if not (
                row["strict_eligible"] == "1"
                and row["in_largest_scc"] == "1"
                and row["within_150m"] == "1"
            ):
                raise ValueError(
                    "Incident outside verified spatial cohort"
                )

            incident_nodes[iid] = int(
                row["nearest_node_id"]
            )

    if set(incident_nodes) != needed:
        raise ValueError(
            "Some verified incidents lack road nodes"
        )

    return (
        pairs,
        incident_nodes,
        intercept,
        slope,
        holdout,
    )


def calculate_directed_returns(pairs, incident_nodes):
    db = read_db(GRAPH)

    try:
        (
            graph,
            node_index,
            labels,
            largest,
            graph_info,
        ) = load_graph(db)

        stations = load_stations(
            node_index, labels, largest
        )

        station_names = {
            value["name"]: value
            for value in stations.values()
        }

        if len(station_names) != len(stations):
            raise ValueError(
                "Ambiguous station names"
            )

        by_station = defaultdict(list)

        for pair in pairs:
            name = pair["station_name"]

            if name not in station_names:
                raise ValueError(
                    "Station absent from verified OSM graph"
                )

            by_station[name].append(pair)

        # Reverse graph distances from station correspond
        # to original graph distances from incident to station.
        reverse_graph = graph.transpose().tocsr()

        counts = Counter()
        processed = 0

        total_stations = len(by_station)

        for position, (name, records) in enumerate(
            sorted(by_station.items()), 1
        ):
            station = station_names[name]

            if not station["scc"]:
                raise ValueError(
                    "Fire station outside main strong component"
                )

            reverse_distances = dijkstra(
                reverse_graph,
                indices=station["index"],
                directed=True,
                return_predecessors=False,
            )

            for pair in records:
                iid = pair["incident_number"]

                osm_id = incident_nodes[iid]

                if osm_id not in node_index:
                    raise ValueError(
                        "Incident node missing in road graph"
                    )

                destination_idx = node_index[osm_id]

                return_m = float(
                    reverse_distances[destination_idx]
                )

                if (
                    not math.isfinite(return_m)
                    or return_m < 0
                ):
                    raise ValueError(
                        "Missing or invalid directed return path"
                    )

                outbound_m = pair["outbound_distance_m"]

                pair["return_distance_m"] = return_m
                pair["roundtrip_distance_m"] = (
                    outbound_m + return_m
                )

                if (
                    outbound_m == 0
                    or return_m == 0
                ):
                    counts[
                        "pairs_with_zero_oneway_distance"
                    ] += 1

                if (
                    outbound_m > 100
                    and return_m > 4 * outbound_m
                ):
                    counts[
                        "return_over_four_times_outbound"
                    ] += 1

            processed += len(records)

            del reverse_distances

            if (
                position == 1
                or position % 10 == 0
                or position == total_stations
            ):
                print(
                    "[LIVE] Directed return routes:",
                    f"{position}/{total_stations}",
                    "stations;",
                    f"{processed:,} pairs",
                    flush=True,
                )

        return (
            graph_info,
            len(stations),
            dict(counts),
        )

    finally:
        db.close()


def sensitivity_analysis(pairs, intercept, slope):
    outward_km = np.asarray(
        [p["outbound_distance_m"] for p in pairs],
        dtype=float,
    ) / 1000.0

    return_km = np.asarray(
        [p["return_distance_m"] for p in pairs],
        dtype=float,
    ) / 1000.0

    observed_outbound_s = np.asarray(
        [p["observed_outbound_travel_s"] for p in pairs],
        dtype=float,
    )

    # Outbound-calibrated model used only as an
    # unvalidated illustrative return-time proxy.
    modeled_return_s = (
        intercept + slope * return_km
    )

    splits = np.asarray([
        p["split"] for p in pairs
    ])

    cohorts = {
        "all_2025":
            np.ones(len(pairs), dtype=bool),
        "train_jan_sep":
            splits == "train",
        "holdout_oct_dec":
            splits == "holdout",
    }

    output = []

    for profile in PROFILES:
        battery = profile["battery_kwh"]
        consumption = profile["traction_kwh_per_km"]

        minimum_arrival_kwh = (
            battery
            * profile["arrival_reserve_fraction"]
        )

        for starting_soc in START_SOC:
            initial_kwh = battery * starting_soc

            for scene_min in SCENE_MIN:
                required_kwh = (
                    (outward_km + return_km) * consumption
                    + profile["scene_aux_kw"]
                    * (scene_min / 60.0)
                )

                completion_min = (
                    observed_outbound_s
                    + modeled_return_s
                ) / 60.0 + scene_min

                for deadline in DEADLINE_MIN:
                    time_ok = completion_min <= deadline

                    baseline_energy_ok = (
                        initial_kwh - required_kwh
                        >= minimum_arrival_kwh - 1e-9
                    )

                    baseline_feasible = (
                        baseline_energy_ok & time_ok
                    )

                    for power_kw in RESERVE_POWER_KW:
                        theoretical_add_kwh = min(
                            battery - initial_kwh,
                            power_kw
                            * PRE_EVENT_CHARGE_MIN / 60.0
                            * ASSUMED_CHARGE_EFFICIENCY,
                        )

                        energy_ok = (
                            initial_kwh
                            + theoretical_add_kwh
                            - required_kwh
                            >= minimum_arrival_kwh - 1e-9
                        )

                        feasible = energy_ok & time_ok

                        for cohort, mask in cohorts.items():
                            n = int(mask.sum())

                            if n == 0:
                                raise ValueError(
                                    "Empty verified temporal cohort"
                                )

                            rescued = (
                                feasible
                                & ~baseline_feasible
                            )

                            output.append({
                                "cohort": cohort,
                                "profile": profile["label"],
                                "battery_kwh_assumed": battery,
                                "traction_kwh_per_km_assumed":
                                    consumption,
                                "scene_aux_kw_assumed":
                                    profile["scene_aux_kw"],
                                "arrival_reserve_soc_fraction_assumed":
                                    profile["arrival_reserve_fraction"],
                                "starting_soc_fraction_assumed":
                                    starting_soc,
                                "scene_duration_min_assumed":
                                    scene_min,
                                "completion_deadline_min_assumed":
                                    deadline,
                                "pre_event_charger_kw_assumed":
                                    power_kw,
                                "pre_event_charge_min_assumed":
                                    PRE_EVENT_CHARGE_MIN,
                                "assumed_charge_efficiency":
                                    ASSUMED_CHARGE_EFFICIENCY,
                                "added_battery_energy_kwh_upper_bound":
                                    round(theoretical_add_kwh, 4),
                                "station_incident_pairs": n,
                                "energy_feasible_pairs":
                                    int((energy_ok & mask).sum()),
                                "time_feasible_pairs":
                                    int((time_ok & mask).sum()),
                                "joint_feasible_pairs":
                                    int((feasible & mask).sum()),
                                "joint_feasible_fraction":
                                    round(
                                        float(feasible[mask].mean()),
                                        6,
                                    ),
                                "baseline_no_charge_joint_feasible_fraction":
                                    round(
                                        float(
                                            baseline_feasible[mask].mean()
                                        ),
                                        6,
                                    ),
                                "gain_percentage_points_vs_no_charge":
                                    round(
                                        100.0 * float(
                                            rescued[mask].mean()
                                        ),
                                        4,
                                    ),
                                "median_energy_required_kwh":
                                    round(
                                        float(
                                            np.median(
                                                required_kwh[mask]
                                            )
                                        ),
                                        4,
                                    ),
                                "p90_energy_required_kwh":
                                    round(
                                        float(
                                            np.quantile(
                                                required_kwh[mask],
                                                0.9,
                                            )
                                        ),
                                        4,
                                    ),
                            })

    return output


def main():
    TABLES.mkdir(parents=True, exist_ok=True)

    (
        pairs,
        incident_nodes,
        intercept,
        slope,
        holdout,
    ) = load_verified_inputs()

    print(
        "[LIVE] Verified empirical pairs:",
        len(pairs),
        flush=True,
    )

    graph_info, station_count, flags = (
        calculate_directed_returns(
            pairs, incident_nodes
        )
    )

    atomic_csv(
        ROUNDTRIP,
        pairs,
        [
            "incident_number",
            "station_name",
            "date",
            "split",
            "dispatch_count",
            "observed_outbound_travel_s",
            "outbound_distance_m",
            "return_distance_m",
            "roundtrip_distance_m",
        ],
    )

    scenarios = sensitivity_analysis(
        pairs, intercept, slope
    )

    atomic_csv(
        SENSITIVITY,
        scenarios,
        list(scenarios[0]),
    )

    roundtrips = np.asarray(
        [
            p["roundtrip_distance_m"]
            for p in pairs
        ],
        dtype=float,
    )

    report = {
        "stage": "0.13A",
        "status":
            "COUNTERFACTUAL_ENERGY_ENVELOPE_COMPUTED",
        "created_utc":
            datetime.now(timezone.utc).isoformat(),
        "verified_pairs": len(pairs),
        "unique_incident_ids": len(set(
            p["incident_number"] for p in pairs
        )),
        "stations": station_count,
        "train_pairs": holdout["train_pairs"],
        "test_pairs": holdout["holdout_pairs"],
        "graph": graph_info,
        "road_quality_flags": flags,
        "observed_outbound_time_available": True,
        "observed_return_time_available": False,
        "return_time_proxy_intercept_s": intercept,
        "return_time_proxy_slope_s_per_km": slope,
        "median_outbound_km": round(
            statistics.median(
                p["outbound_distance_m"] for p in pairs
            ) / 1000.0, 4
        ),
        "median_inbound_km": round(
            statistics.median(
                p["return_distance_m"] for p in pairs
            ) / 1000.0, 4
        ),
        "median_roundtrip_km": round(
            float(np.median(roundtrips)) / 1000.0,
            4,
        ),
        "p90_roundtrip_km": round(
            float(np.quantile(roundtrips, 0.9))
            / 1000.0, 4
        ),
        "max_roundtrip_km": round(
            float(roundtrips.max()) / 1000.0,
            4,
        ),
        "scenario_rows": len(scenarios),
        "profiles": PROFILES,
        "starting_soc_fractions": START_SOC,
        "scene_duration_minutes": SCENE_MIN,
        "deadline_minutes": DEADLINE_MIN,
        "reserved_power_kw": RESERVE_POWER_KW,
        "pre_event_charge_minutes":
            PRE_EVENT_CHARGE_MIN,
        "assumed_charge_efficiency":
            ASSUMED_CHARGE_EFFICIENCY,
        "roundtrip_csv":
            str(ROUNDTRIP.relative_to(ROOT)),
        "roundtrip_csv_sha256":
            checksum(ROUNDTRIP),
        "sensitivity_csv":
            str(SENSITIVITY.relative_to(ROOT)),
        "sensitivity_csv_sha256":
            checksum(SENSITIVITY),
        "empirical_pair_input_sha256":
            checksum(PAIRS),
        "limitations": [
            "No observed electric emergency fleet",
            "Vehicle and charger parameters hypothetical",
            "Actual return journeys unobserved",
            "Return duration inferred from outbound model",
            "Pre-event backup charger assumed available",
            "Charging power is an optimistic upper bound",
            "Charger access and grid connection unverified",
            "Real traffic, road failures and outage timelines absent",
            "No vehicle-level multi-mission scheduling",
            "Not an observed mission completion rate",
        ],
        "raw_source_files_modified": False,
        "existing_road_graph_modified": False,
        "synthetic_empirical_records_generated": False,
        "counterfactual_scenario_results_generated": True,
    }

    temp = Path(str(REPORT) + ".part")
    temp.write_text(
        json.dumps(
            report,
            indent=2,
            ensure_ascii=False,
        ) + "\n",
        encoding="utf-8",
    )
    temp.replace(REPORT)


if __name__ == "__main__":
    main()
