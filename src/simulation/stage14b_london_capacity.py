#!/usr/bin/env python3
"""FromNCharge Stage 0.14B.

101 hypothetical simultaneous requests from real fire stations.
2026 charger locations are unverified road-node proxies.
No observed charging, queues, outages or EV fleet assumed.
"""

import csv
import hashlib
import json
import math
import sys

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.optimize import linear_sum_assignment
from scipy.sparse.csgraph import dijkstra

ROOT = Path("/home/msoylu/alper/FromNCharge")
T = ROOT / "results/tables"

GRAPH = (
    ROOT / "data/processed/roads/london/"
    "london_roads.sqlite3"
)

PREV = T / "stage14a_london_charger_network_audit.json"
A13 = T / "stage13a_london_mission_energy_envelope.json"

CHARGERS = T / "london_charging_road_snap.csv"
STATION_ACCESS = T / "stage14a_london_station_charger_access.csv"
MISSIONS = T / "stage13a_london_fire_roundtrip_geometry.csv"

DIST = T / "stage14b_station_site_bidirectional_matrix.csv"
STRESS = T / "stage14b_site_capacity_stress.csv"
ASSIGNMENTS = T / "stage14b_station_assignments.csv"
AUDIT = T / "stage14b_london_capacity_audit.json"

LOSS_FRACTIONS = [0, 0.25, 0.50, 0.75, 0.90, 1.0]
LOSS_UNITS = ["record", "road_node_proxy"]
PORT_OPTIONS = [1, 2]

REPETITIONS = 10
SEED = 20261108

ASSUMED_SPEED_KMH = 30.0
CHARGE_MIN = 15.0
QUEUE_STARTS_MIN = [0, 15, 30, 45]
SERVICE_LIMIT_MIN = 60.0


def digest(path):
    h = hashlib.sha256()

    with path.open("rb") as f:
        for chunk in iter(
            lambda: f.read(2097152), b""
        ):
            h.update(chunk)

    return h.hexdigest()


def checked(path, expected):
    if not path.is_file():
        raise FileNotFoundError(path)

    if digest(path) != expected:
        raise ValueError(
            "SHA256 mismatch: " + str(path)
        )


def write_csv(path, rows):
    if not rows:
        raise ValueError("Cannot write empty output")

    temp = Path(str(path) + ".part")

    try:
        with temp.open(
            "w", newline="", encoding="utf-8"
        ) as f:
            writer = csv.DictWriter(
                f,
                fieldnames=list(rows[0])
            )
            writer.writeheader()
            writer.writerows(rows)

        temp.replace(path)

    finally:
        temp.unlink(missing_ok=True)


def load_previous():
    p = json.loads(
        PREV.read_text(encoding="utf-8")
    )

    a = json.loads(
        A13.read_text(encoding="utf-8")
    )

    if p["status"] != (
        "CROSS_YEAR_CHARGER_ACCESS_STRESS_COMPUTED"
    ):
        raise ValueError("Stage 14A not verified")

    if a["status"] != (
        "COUNTERFACTUAL_ENERGY_ENVELOPE_COMPUTED"
    ):
        raise ValueError("Stage 13A not verified")

    checked(CHARGERS, p["charger_input_sha256"])
    checked(STATION_ACCESS, p["station_csv_sha256"])
    checked(MISSIONS, a["roundtrip_csv_sha256"])

    if (
        p["fire_stations"] != 101
        or a["verified_pairs"] != 16480
        or p["charger_qc"]["source_rows"] != 583
    ):
        raise ValueError("Previous cohort changed")

    demand_weights = Counter()

    with MISSIONS.open(
        newline="", encoding="utf-8-sig"
    ) as f:
        for row in csv.DictReader(f):
            demand_weights[
                row["station_name"]
            ] += 1

    if (
        len(demand_weights) != 101
        or sum(demand_weights.values()) != 16480
    ):
        raise ValueError(
            "Invalid historical station weights"
        )

    nearest = {}

    with STATION_ACCESS.open(
        newline="", encoding="utf-8-sig"
    ) as f:
        for row in csv.DictReader(f):
            nearest[row["station_name"]] = (
                float(
                    row["station_to_charger_km"]
                ),
                float(
                    row["charger_to_station_km"]
                )
            )

    if set(nearest) != set(demand_weights):
        raise ValueError(
            "Station names do not match"
        )

    return p, demand_weights, nearest


def load_candidate_sites(node_index, labels, largest):
    records = []
    qc = Counter()

    with CHARGERS.open(
        newline="", encoding="utf-8-sig"
    ) as f:
        for row in csv.DictReader(f):
            qc["source_rows"] += 1

            qc[
                "access_" +
                str(row["analysis_access_candidate"])
            ] += 1

            qc[
                "status_" +
                str(row["source_status"])
            ] += 1

            try:
                osm = int(
                    row["nearest_osm_node_id"]
                )

                snap = float(
                    row["straight_line_snap_m"]
                )

                idx = int(
                    node_index[osm]
                )

            except (
                KeyError, ValueError, TypeError
            ):
                qc["invalid_road_snap"] += 1
                continue

            if (
                not math.isfinite(snap)
                or snap < 0
                or snap > 500
            ):
                qc["invalid_snap_distance"] += 1
                continue

            if int(labels[idx]) != int(largest):
                qc["outside_main_scc"] += 1
                continue

            records.append({
                "source_id": row["source_id"],
                "osm": osm,
                "index": idx,
            })

    site_indices = sorted({
        record["index"]
        for record in records
    })

    positions = {
        index: i
        for i, index in enumerate(site_indices)
    }

    for record in records:
        record["site_pos"] = positions[
            record["index"]
        ]

    qc["routable_rows"] = len(records)
    qc["road_node_proxies"] = len(site_indices)

    if (
        len(records) != 578
        or len(site_indices) != 357
    ):
        raise ValueError(
            "Stage 14A charger population changed"
        )

    return records, site_indices, dict(qc)


def build_distance_matrix(
    graph,
    stations,
    site_indices,
    nearest,
    site_osm
):
    names = sorted(stations)
    sites = np.asarray(
        site_indices, dtype=np.int64
    )

    n = len(names)
    m = len(sites)

    outbound = np.empty((n, m))
    returning = np.empty((n, m))

    reverse = graph.transpose().tocsr()

    for i, name in enumerate(names):
        station_index = stations[name]

        # Station -> each charger, original directed graph
        forward = dijkstra(
            graph,
            directed=True,
            indices=station_index,
            return_predecessors=False
        )

        # Each charger -> station, via reverse graph
        backward = dijkstra(
            reverse,
            directed=True,
            indices=station_index,
            return_predecessors=False
        )

        outbound[i] = forward[sites]
        returning[i] = backward[sites]

        if not (
            np.all(np.isfinite(outbound[i]))
            and np.all(np.isfinite(returning[i]))
        ):
            raise ValueError(
                "Unexpected disconnected station-site route"
            )

        old_out, old_in = nearest[name]

        if abs(
            outbound[i].min() / 1000 - old_out
        ) > 0.00003:
            raise ValueError(
                "Stage 14A outward distance mismatch"
            )

        if abs(
            returning[i].min() / 1000 - old_in
        ) > 0.00003:
            raise ValueError(
                "Stage 14A return distance mismatch"
            )

        if (
            i == 0
            or (i + 1) % 10 == 0
            or i + 1 == n
        ):
            print(
                "[LIVE] Bidirectional distance matrix:",
                f"{i+1}/{n}",
                flush=True
            )

    rows = []

    for i, name in enumerate(names):
        for j, idx in enumerate(site_indices):
            d_out = outbound[i, j] / 1000
            d_in = returning[i, j] / 1000

            rows.append({
                "station_name": name,
                "charger_road_node_osm_id":
                    site_osm[idx],
                "station_to_site_km":
                    round(float(d_out), 6),
                "site_to_station_km":
                    round(float(d_in), 6),
                "same_site_roundtrip_km":
                    round(float(d_out + d_in), 6),
                "charger_operational_verified": 0,
            })

    write_csv(DIST, rows)

    return names, outbound, returning


def survivor_sites(
    records,
    site_count,
    loss,
    unit,
    seed
):
    rng = np.random.default_rng(seed)

    if unit == "record":
        removed = int(
            round(len(records) * loss)
        )

        keep = np.ones(
            len(records), dtype=bool
        )

        if removed:
            selected = rng.choice(
                len(records),
                size=removed,
                replace=False
            )
            keep[selected] = False

        sites = sorted({
            records[i]["site_pos"]
            for i in np.flatnonzero(keep)
        })

        remaining_records = int(
            keep.sum()
        )

    elif unit == "road_node_proxy":
        removed = int(
            round(site_count * loss)
        )

        keep = np.ones(
            site_count, dtype=bool
        )

        if removed:
            selected = rng.choice(
                site_count,
                size=removed,
                replace=False
            )
            keep[selected] = False

        sites = np.flatnonzero(
            keep
        ).tolist()

        site_set = set(sites)

        remaining_records = sum(
            row["site_pos"] in site_set
            for row in records
        )

    else:
        raise ValueError(
            "Unsupported loss unit"
        )

    return sites, removed, remaining_records


def allocate(
    names,
    weights,
    outward,
    returning,
    surviving_sites,
    ports
):
    n = len(names)
    assignments = []

    if not surviving_sites:
        for name in names:
            assignments.append({
                "station_name": name,
                "historical_pair_weight":
                    weights[name],
                "assigned": 0,
                "site_position": "",
                "roundtrip_km": "",
                "queue_wait_min": "",
                "service_finish_min": "",
            })

        return assignments, {
            "served_stations": 0,
            "served_station_fraction": 0.0,
            "served_pair_weight": 0,
            "served_pair_weight_fraction": 0.0,
            "stations_with_wait": 0,
            "median_roundtrip_km": None,
            "median_service_finish_min": None,
            "unique_sites_used": 0,
        }

    sites = np.asarray(
        surviving_sites, dtype=np.int64
    )

    travel_minutes = (
        outward[:, sites]
        + returning[:, sites]
    ) / 1000 / ASSUMED_SPEED_KMH * 60

    slots_per_site = (
        ports * len(QUEUE_STARTS_MIN)
    )

    slot_site = np.repeat(
        np.arange(len(sites)),
        slots_per_site
    )

    waits = np.tile(
        np.repeat(
            np.asarray(QUEUE_STARTS_MIN),
            ports
        ),
        len(sites)
    )

    completion = (
        travel_minutes[:, slot_site]
        + waits[None, :]
        + CHARGE_MIN
    )

    valid = (
        completion
        <= SERVICE_LIMIT_MIN + 1e-9
    )

    # Every station can also remain unassigned.
    # Valid service is cheaper than an unserved station.
    cost = np.where(
        valid,
        completion,
        2_000_000.0
    )

    # Deterministic tie breaking.
    cost += (
        np.arange(cost.shape[1])[None, :]
        * 1e-10
    )

    dummy = np.full(
        (n, n),
        1_000_000.0
    )

    cost = np.hstack(
        (cost, dummy)
    )

    row_indices, col_indices = (
        linear_sum_assignment(cost)
    )

    chosen = dict(zip(
        map(int, row_indices),
        map(int, col_indices)
    ))

    trip_values = []
    finish_values = []
    queue_values = []
    used_sites = set()
    served_weight = 0

    for i, name in enumerate(names):
        j = chosen[i]

        if (
            j >= completion.shape[1]
            or not valid[i, j]
        ):
            assignments.append({
                "station_name": name,
                "historical_pair_weight":
                    weights[name],
                "assigned": 0,
                "site_position": "",
                "roundtrip_km": "",
                "queue_wait_min": "",
                "service_finish_min": "",
            })
            continue

        site = int(
            sites[slot_site[j]]
        )

        km = float(
            (
                outward[i, site]
                + returning[i, site]
            ) / 1000
        )

        wait = float(waits[j])
        finish = float(completion[i, j])

        trip_values.append(km)
        queue_values.append(wait)
        finish_values.append(finish)

        used_sites.add(site)
        served_weight += weights[name]

        assignments.append({
            "station_name": name,
            "historical_pair_weight":
                weights[name],
            "assigned": 1,
            "site_position": site,
            "roundtrip_km":
                round(km, 5),
            "queue_wait_min": wait,
            "service_finish_min":
                round(finish, 4),
        })

    served = len(trip_values)

    return assignments, {
        "served_stations": served,
        "served_station_fraction":
            round(served / n, 6),
        "served_pair_weight":
            served_weight,
        "served_pair_weight_fraction":
            round(
                served_weight / sum(weights.values()),
                6
            ),
        "stations_with_wait":
            sum(x > 0 for x in queue_values),
        "median_roundtrip_km":
            round(float(
                np.median(trip_values)
            ), 4) if served else None,
        "median_service_finish_min":
            round(float(
                np.median(finish_values)
            ), 4) if served else None,
        "unique_sites_used":
            len(used_sites),
    }


def main():
    previous, weights, nearest = load_previous()

    sys.path.insert(
        0, str(ROOT / "src/cities")
    )

    from stage10e_london_incident_pilot import (
        read_db,
        load_graph,
        load_stations
    )

    db = read_db(GRAPH)

    try:
        (
            graph,
            node_index,
            labels,
            largest,
            graph_info
        ) = load_graph(db)

        records, site_indices, qc = load_candidate_sites(
            node_index,
            labels,
            largest
        )

        station_data = load_stations(
            node_index,
            labels,
            largest
        )

        stations = {}

        for item in station_data.values():
            name = item["name"]

            if name in stations:
                raise ValueError(
                    "Duplicate station name"
                )

            if not item["scc"]:
                raise ValueError(
                    "Station outside largest SCC"
                )

            stations[name] = int(
                item["index"]
            )

        if set(stations) != set(weights):
            raise ValueError(
                "Real station population changed"
            )

        target_sites = set(site_indices)

        site_osm = {
            int(idx): int(osm)
            for osm, idx in node_index.items()
            if int(idx) in target_sites
        }

        if len(site_osm) != len(site_indices):
            raise ValueError(
                "Cannot map all site indices to OSM IDs"
            )

        print(
            "[LIVE] Real stations:",
            len(stations),
            "routable charger records:",
            len(records),
            "road-node proxies:",
            len(site_indices),
            flush=True
        )

        names, outward, returning = (
            build_distance_matrix(
                graph,
                stations,
                site_indices,
                nearest,
                site_osm
            )
        )

    finally:
        db.close()

    summary = []
    assignment_rows = []

    for unit in LOSS_UNITS:
        for loss in LOSS_FRACTIONS:
            reps = (
                1 if loss in (0.0, 1.0)
                else REPETITIONS
            )

            for rep in range(1, reps + 1):
                seed = (
                    SEED
                    + int(loss * 100) * 1000
                    + rep
                )

                sites, removed, remaining = (
                    survivor_sites(
                        records,
                        len(site_indices),
                        loss,
                        unit,
                        seed
                    )
                )

                for ports in PORT_OPTIONS:
                    assigned, result = allocate(
                        names,
                        weights,
                        outward,
                        returning,
                        sites,
                        ports
                    )

                    metadata = {
                        "loss_unit": unit,
                        "loss_fraction": loss,
                        "replicate": rep,
                        "seed": seed,
                        "assumed_ports_per_proxy":
                            ports,
                        "remaining_proxy_sites":
                            len(sites),
                        "remaining_registry_rows":
                            remaining,
                        "removed_units":
                            removed,
                    }

                    summary.append({
                        **metadata,
                        **result,
                    })

                    for item in assigned:
                        assignment_rows.append({
                            **metadata,
                            **item,
                        })

            print(
                "[LIVE]",
                unit,
                "loss:",
                f"{loss*100:.0f}%",
                "replicates:",
                reps,
                flush=True
            )

    write_csv(STRESS, summary)
    write_csv(ASSIGNMENTS, assignment_rows)

    audit = {
        "stage": "0.14B",
        "status":
            "SIMULTANEOUS_SITE_CAPACITY_STRESS_COMPLETED",
        "generated_utc":
            datetime.now(timezone.utc).isoformat(),
        "real_station_incident_pair_weights":
            sum(weights.values()),
        "fire_stations_with_hypothetical_requests":
            len(names),
        "charger_registry_year": 2026,
        "routable_registry_rows":
            len(records),
        "road_node_site_proxies":
            len(site_indices),
        "candidate_qc": qc,
        "assumed_simultaneous_requests":
            len(names),
        "assumed_ports_per_proxy":
            PORT_OPTIONS,
        "assumed_speed_kmh":
            ASSUMED_SPEED_KMH,
        "assumed_charge_minutes":
            CHARGE_MIN,
        "queue_start_minutes":
            QUEUE_STARTS_MIN,
        "maximum_service_minutes":
            SERVICE_LIMIT_MIN,
        "loss_units":
            LOSS_UNITS,
        "loss_fractions":
            LOSS_FRACTIONS,
        "intermediate_loss_repetitions":
            REPETITIONS,
        "stress_configurations":
            len(summary),
        "station_assignment_rows":
            len(assignment_rows),
        "station_site_matrix_file":
            str(DIST.relative_to(ROOT)),
        "station_site_matrix_sha256":
            digest(DIST),
        "stress_csv":
            str(STRESS.relative_to(ROOT)),
        "stress_csv_sha256":
            digest(STRESS),
        "assignment_csv":
            str(ASSIGNMENTS.relative_to(ROOT)),
        "assignment_csv_sha256":
            digest(ASSIGNMENTS),
        "stage14a_audit_sha256":
            digest(PREV),
        "limitations": [
            "2026 chargers combined with 2025 station data.",
            "All charger access flags are unverified.",
            "Road-node proxies are not verified physical sites.",
            "One simultaneous hypothetical request per station.",
            "One or two ports per site are assumptions.",
            "Charging duration fixed at 15 minutes.",
            "Transit speed 30 km/h is an assumption.",
            "No observed real charger queues.",
            "No actual vehicle-to-charger compatibility validation.",
            "Road-node failures are correlated scenario assumptions.",
            "Ten random replicates are not confidence intervals.",
            "Pair-weighted results are not observed mission success.",
            "Battery SOC and mission energy not yet coupled.",
            "Road network remains fully functional.",
            "No historical power outages reconstructed.",
        ],
        "raw_data_modified": False,
        "road_graph_modified": False,
        "empirical_missions_modified": False,
    }

    temp = Path(str(AUDIT) + ".part")

    temp.write_text(
        json.dumps(
            audit,
            indent=2,
            ensure_ascii=False
        ) + "\n",
        encoding="utf-8"
    )

    temp.replace(AUDIT)

    print(
        "[LIVE] Completed:",
        len(summary),
        "capacity stress configurations;",
        len(assignment_rows),
        "station assignment records",
        flush=True
    )


if __name__ == "__main__":
    main()
