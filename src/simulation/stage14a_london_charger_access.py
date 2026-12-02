#!/usr/bin/env python3
"""FromNCharge Stage 0.14A: London charging accessibility.

2025 observed incident sites, 2026 charging registry.
Counterfactual charger loss only; not measured outages.
"""

import csv
import hashlib
import json
import math
import sys

from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from scipy.sparse import (
    csr_matrix, hstack, vstack
)
from scipy.sparse.csgraph import dijkstra

ROOT = Path("/home/msoylu/alper/FromNCharge")
T = ROOT / "results/tables"

META = T / "stage13a_london_mission_energy_envelope.json"
ROUTES = T / "stage13a_london_fire_roundtrip_geometry.csv"
INCIDENTS = T / "london_2025_incident_road_snap.csv"
CHARGERS = T / "london_charging_road_snap.csv"

GRAPH = (
    ROOT / "data/processed/roads/london/"
    "london_roads.sqlite3"
)

OUT_STATIONS = T / "stage14a_london_station_charger_access.csv"
OUT_INCIDENTS = T / "stage14a_london_incident_charger_access.csv"
OUT_STRESS = T / "stage14a_london_charger_loss_stress.csv"
AUDIT = T / "stage14a_london_charger_network_audit.json"

VIRTUAL_EDGE_M = 0.001

STRESS = [
    (0.00, 1),
    (0.25, 3),
    (0.50, 3),
    (0.75, 3),
    (0.90, 3),
    (1.00, 1),
]


def digest(path):
    h = hashlib.sha256()

    with path.open("rb") as f:
        for chunk in iter(
            lambda: f.read(2 * 1024 * 1024),
            b""
        ):
            h.update(chunk)

    return h.hexdigest()


def save_csv(path, rows, fields):
    tmp = Path(str(path) + ".part")

    try:
        with tmp.open(
            "w", newline="", encoding="utf-8"
        ) as f:
            writer = csv.DictWriter(
                f,
                fieldnames=fields,
                extrasaction="ignore"
            )

            writer.writeheader()
            writer.writerows(rows)

        tmp.replace(path)

    finally:
        tmp.unlink(missing_ok=True)


def load_real_cohort():
    meta = json.loads(
        META.read_text(encoding="utf-8")
    )

    if meta.get("status") != (
        "COUNTERFACTUAL_ENERGY_ENVELOPE_COMPUTED"
    ):
        raise ValueError(
            "Stage 0.13A not validated"
        )

    if digest(ROUTES) != meta["roundtrip_csv_sha256"]:
        raise ValueError(
            "Previous real route hash mismatch"
        )

    incidents = {}
    station_names = set()
    splits = Counter()
    pair_count = 0

    with ROUTES.open(
        newline="", encoding="utf-8-sig"
    ) as f:
        for row in csv.DictReader(f):
            pair_count += 1

            iid = row["incident_number"]
            station_names.add(row["station_name"])
            splits[row["split"]] += 1

            if (
                iid in incidents
                and incidents[iid]["date"] != row["date"]
            ):
                raise ValueError(
                    "Conflicting incident dates"
                )

            incidents[iid] = {
                "date": row["date"]
            }

    if (
        pair_count != int(meta["verified_pairs"])
        or len(incidents)
        != int(meta["unique_incident_ids"])
        or len(station_names) != int(meta["stations"])
        or splits["train"] != int(meta["train_pairs"])
        or splits["holdout"] != int(meta["test_pairs"])
    ):
        raise ValueError(
            "Validated London cohort has changed"
        )

    found = set()

    with INCIDENTS.open(
        newline="", encoding="utf-8-sig"
    ) as f:
        for row in csv.DictReader(f):
            iid = row["incident_number"]

            if iid not in incidents:
                continue

            if iid in found:
                raise ValueError(
                    "Duplicate incident snap"
                )

            found.add(iid)

            flags = (
                "strict_eligible",
                "in_largest_scc",
                "within_150m",
            )

            if not all(
                row.get(flag) == "1"
                for flag in flags
            ):
                raise ValueError(
                    "Incident outside verified cohort"
                )

            incidents[iid]["osm_node"] = int(
                row["nearest_node_id"]
            )

    if found != set(incidents):
        raise ValueError(
            "Some verified incidents lack road nodes"
        )

    return (
        meta,
        incidents,
        station_names,
        pair_count,
        dict(splits)
    )


def optional_number(value):
    try:
        x = float(value)

        return (
            x if math.isfinite(x)
            else None
        )

    except (ValueError, TypeError):
        return None


def load_chargers(node_index, labels, largest):
    stats = Counter()
    access = Counter()
    statuses = Counter()
    qualities = Counter()
    source_ids = Counter()

    candidates = []

    with CHARGERS.open(
        newline="", encoding="utf-8-sig"
    ) as f:
        reader = csv.DictReader(f)

        required = {
            "source_id",
            "nearest_osm_node_id",
            "straight_line_snap_m",
            "analysis_access_candidate",
            "source_status",
            "snap_quality",
        }

        if not required.issubset(
            reader.fieldnames or []
        ):
            raise ValueError(
                "Unexpected charger snap columns"
            )

        for row_number, row in enumerate(
            reader, 1
        ):
            stats["source_rows"] += 1

            access[
                str(row["analysis_access_candidate"])
            ] += 1

            statuses[
                str(row["source_status"])
            ] += 1

            qualities[
                str(row["snap_quality"])
            ] += 1

            sid = (
                str(row["source_id"]).strip()
                or f"blank_row_{row_number}"
            )

            source_ids[sid] += 1

            snap_m = optional_number(
                row["straight_line_snap_m"]
            )

            try:
                osm_id = int(
                    row["nearest_osm_node_id"]
                )

            except (ValueError, TypeError):
                stats["missing_road_node"] += 1
                continue

            if (
                snap_m is None
                or snap_m < 0
                or snap_m > 500
            ):
                stats[
                    "invalid_or_over_500m_snap"
                ] += 1
                continue

            if osm_id not in node_index:
                stats["node_missing_in_graph"] += 1
                continue

            index = int(
                node_index[osm_id]
            )

            if int(labels[index]) != int(largest):
                stats["outside_largest_scc"] += 1
                continue

            candidates.append({
                "source_id": sid,
                "node_index": index,
                "source_row": row_number,
                "snap_m": snap_m,
            })

    stats["routing_candidates"] = len(candidates)

    stats["candidate_unique_road_nodes"] = len({
        item["node_index"]
        for item in candidates
    })

    stats["duplicate_source_id_values"] = sum(
        count > 1
        for count in source_ids.values()
    )

    if not candidates:
        raise ValueError(
            "No routable London charger candidates"
        )

    return (
        candidates,
        dict(stats),
        dict(access),
        dict(statuses),
        dict(qualities)
    )


def shortest_to_any(graph, nodes, with_predecessors=False):
    """Multi-source Dijkstra using one virtual node."""

    n = graph.shape[0]

    nodes = np.unique(
        np.asarray(nodes, dtype=np.int64)
    )

    if len(nodes) == 0:
        return (
            np.full(n, np.inf),
            np.full(n, -9999, dtype=np.int32)
            if with_predecessors else None
        )

    if (
        int(nodes.min()) < 0
        or int(nodes.max()) >= n
    ):
        raise ValueError(
            "Charger index outside graph"
        )

    zero_row = np.zeros(
        len(nodes), dtype=np.int64
    )

    source_row = csr_matrix(
        (
            np.full(
                len(nodes),
                VIRTUAL_EDGE_M
            ),
            (zero_row, nodes)
        ),
        shape=(1, n)
    )

    top = hstack(
        (
            graph,
            csr_matrix((n, 1))
        ),
        format="csr"
    )

    bottom = hstack(
        (
            source_row,
            csr_matrix((1, 1))
        ),
        format="csr"
    )

    augmented = vstack(
        (top, bottom),
        format="csr"
    )

    if with_predecessors:
        distances, predecessors = dijkstra(
            augmented,
            directed=True,
            indices=n,
            return_predecessors=True
        )

        return (
            np.maximum(
                distances[:n] - VIRTUAL_EDGE_M,
                0
            ),
            predecessors[:n]
        )

    distances = dijkstra(
        augmented,
        directed=True,
        indices=n,
        return_predecessors=False
    )

    return (
        np.maximum(
            distances[:n] - VIRTUAL_EDGE_M,
            0
        ),
        None
    )


def charger_root(
    index,
    predecessors,
    virtual_node,
    root_map,
    cache
):
    """Identify the source charger of a shortest path."""

    current = int(index)
    chain = []

    while current not in cache:
        chain.append(current)

        if len(chain) > len(predecessors):
            raise ValueError(
                "Unexpected predecessor cycle"
            )

        previous = int(
            predecessors[current]
        )

        if previous == virtual_node:
            if current not in root_map:
                raise ValueError(
                    "Predecessor root is not a charger"
                )

            cache[current] = root_map[current]
            break

        if previous < 0 or previous >= virtual_node:
            cache[current] = ""
            break

        current = previous

    result = cache[current]

    for node in chain:
        cache[node] = result

    return result


def describe_distances(distances):
    values = np.asarray(
        distances, dtype=float
    )

    if len(values) == 0:
        raise ValueError("Empty analysis cohort")

    valid = values[
        np.isfinite(values)
    ]

    return {
        "n": int(len(values)),
        "reachable_n": int(len(valid)),
        "reachable_fraction": round(
            float(len(valid) / len(values)), 6
        ),
        "within_2km_fraction": round(
            float(np.mean(values <= 2000)), 6
        ),
        "within_5km_fraction": round(
            float(np.mean(values <= 5000)), 6
        ),
        "within_10km_fraction": round(
            float(np.mean(values <= 10000)), 6
        ),
        "median_reachable_km": (
            round(
                float(np.median(valid) / 1000), 4
            )
            if len(valid) else None
        ),
        "p90_reachable_km": (
            round(
                float(
                    np.quantile(valid, 0.9)
                    / 1000
                ), 4
            )
            if len(valid) else None
        ),
    }


def main():
    (
        metadata,
        incidents,
        required_stations,
        pair_count,
        split_counts
    ) = load_real_cohort()

    print(
        "[LIVE] Verified 2025 missions:",
        pair_count,
        "pairs;",
        len(incidents),
        "unique incidents",
        flush=True
    )

    sys.path.insert(
        0,
        str(ROOT / "src/cities")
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

        stations_all = load_stations(
            node_index,
            labels,
            largest
        )

    finally:
        db.close()

    stations = {}

    for item in stations_all.values():
        name = item["name"]

        if name not in required_stations:
            continue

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

    if set(stations) != required_stations:
        raise ValueError(
            "Not all 101 fire stations were recovered"
        )

    incident_indices = {}

    for iid, item in incidents.items():
        osm_id = item["osm_node"]

        if osm_id not in node_index:
            raise ValueError(
                "Incident road node missing"
            )

        index = int(
            node_index[osm_id]
        )

        if int(labels[index]) != int(largest):
            raise ValueError(
                "Incident outside largest SCC"
            )

        incident_indices[iid] = index

    (
        chargers,
        charger_stats,
        access_flags,
        status_flags,
        snap_quality
    ) = load_chargers(
        node_index,
        labels,
        largest
    )

    if charger_stats["source_rows"] != 583:
        raise ValueError(
            "London charger record count "
            "differs from Stage 0.10D"
        )

    print(
        "[LIVE] Charging registry:",
        charger_stats["source_rows"],
        "rows;",
        len(chargers),
        "routable candidate rows",
        flush=True
    )

    by_node = defaultdict(list)

    for item in chargers:
        by_node[
            item["node_index"]
        ].append(
            item["source_id"]
        )

    root_map = {
        index: sorted(ids)[0]
        for index, ids in by_node.items()
    }

    charger_nodes = list(
        root_map.keys()
    )

    reverse = graph.transpose().tocsr()

    print(
        "[LIVE] Computing directed station/incident "
        "to charger distances",
        flush=True
    )

    to_charger, predecessors = shortest_to_any(
        reverse,
        charger_nodes,
        with_predecessors=True
    )

    print(
        "[LIVE] Computing directed charger to "
        "station/incident distances",
        flush=True
    )

    from_charger, _ = shortest_to_any(
        graph,
        charger_nodes
    )

    station_rows = []
    incident_rows = []
    cache = {}
    virtual_node = graph.shape[0]

    for name, index in sorted(
        stations.items()
    ):
        a = float(
            to_charger[index]
        )

        b = float(
            from_charger[index]
        )

        station_rows.append({
            "station_name": name,
            "nearest_2026_candidate_source_id":
                charger_root(
                    index,
                    predecessors,
                    virtual_node,
                    root_map,
                    cache
                ) if math.isfinite(a) else "",
            "station_to_charger_km":
                round(a / 1000, 5)
                if math.isfinite(a) else "",
            "charger_to_station_km":
                round(b / 1000, 5)
                if math.isfinite(b) else "",
            "both_directions_routable":
                int(
                    math.isfinite(a)
                    and math.isfinite(b)
                ),
            "operational_availability_verified":
                "NO",
        })

    for iid, index in sorted(
        incident_indices.items()
    ):
        a = float(
            to_charger[index]
        )

        b = float(
            from_charger[index]
        )

        incident_rows.append({
            "incident_number": iid,
            "incident_date_2025":
                incidents[iid]["date"],
            "nearest_2026_candidate_source_id":
                charger_root(
                    index,
                    predecessors,
                    virtual_node,
                    root_map,
                    cache
                ) if math.isfinite(a) else "",
            "incident_to_charger_km":
                round(a / 1000, 5)
                if math.isfinite(a) else "",
            "charger_to_incident_km":
                round(b / 1000, 5)
                if math.isfinite(b) else "",
            "both_directions_routable":
                int(
                    math.isfinite(a)
                    and math.isfinite(b)
                ),
            "operational_availability_verified":
                "NO",
        })

    save_csv(
        OUT_STATIONS,
        station_rows,
        list(station_rows[0])
    )

    save_csv(
        OUT_INCIDENTS,
        incident_rows,
        list(incident_rows[0])
    )

    station_idxs = np.asarray(
        list(stations.values()),
        dtype=np.int64
    )

    incident_idxs = np.asarray(
        list(incident_indices.values()),
        dtype=np.int64
    )

    baseline = {
        "station_to_candidate_charger":
            describe_distances(
                to_charger[station_idxs]
            ),
        "incident_to_candidate_charger":
            describe_distances(
                to_charger[incident_idxs]
            ),
        "candidate_charger_to_station":
            describe_distances(
                from_charger[station_idxs]
            ),
        "candidate_charger_to_incident":
            describe_distances(
                from_charger[incident_idxs]
            ),
    }

    del to_charger
    del from_charger
    del predecessors

    stress_rows = []

    for fraction, repetitions in STRESS:
        for replicate in range(
            1, repetitions + 1
        ):
            seed = (
                20261108
                + int(fraction * 100) * 100
                + replicate
            )

            rng = np.random.default_rng(
                seed
            )

            remove_n = int(
                round(
                    len(chargers) * fraction
                )
            )

            remaining = np.ones(
                len(chargers),
                dtype=bool
            )

            if remove_n:
                removed = rng.choice(
                    len(chargers),
                    size=remove_n,
                    replace=False
                )

                remaining[removed] = False

            surviving_nodes = sorted({
                chargers[i]["node_index"]
                for i in range(len(chargers))
                if remaining[i]
            })

            if surviving_nodes:
                distances, _ = shortest_to_any(
                    reverse,
                    surviving_nodes
                )

                station_dist = distances[
                    station_idxs
                ]

                incident_dist = distances[
                    incident_idxs
                ]

            else:
                station_dist = np.full(
                    len(station_idxs),
                    np.inf
                )

                incident_dist = np.full(
                    len(incident_idxs),
                    np.inf
                )

            sm = describe_distances(
                station_dist
            )

            im = describe_distances(
                incident_dist
            )

            stress_rows.append({
                "scenario":
                    "COUNTERFACTUAL_RANDOM_CHARGER_LOSS",
                "candidate_removal_fraction":
                    fraction,
                "replicate": replicate,
                "seed": seed,
                "original_candidate_rows":
                    len(chargers),
                "removed_candidate_rows":
                    remove_n,
                "remaining_candidate_rows":
                    len(chargers) - remove_n,
                "remaining_unique_road_nodes":
                    len(surviving_nodes),
                "station_reachable_fraction":
                    sm["reachable_fraction"],
                "station_within_2km_fraction":
                    sm["within_2km_fraction"],
                "station_within_5km_fraction":
                    sm["within_5km_fraction"],
                "station_within_10km_fraction":
                    sm["within_10km_fraction"],
                "station_median_access_km":
                    sm["median_reachable_km"],
                "station_p90_access_km":
                    sm["p90_reachable_km"],
                "incident_reachable_fraction":
                    im["reachable_fraction"],
                "incident_within_2km_fraction":
                    im["within_2km_fraction"],
                "incident_within_5km_fraction":
                    im["within_5km_fraction"],
                "incident_within_10km_fraction":
                    im["within_10km_fraction"],
                "incident_median_access_km":
                    im["median_reachable_km"],
                "incident_p90_access_km":
                    im["p90_reachable_km"],
                "observed_outage_event": "NO",
                "2025_charger_snapshot": "NO",
                "road_edges_failed": 0,
            })

            print(
                "[LIVE] Random charger loss:",
                f"{fraction * 100:.0f}%",
                f"repeat {replicate}/{repetitions}",
                "remaining:",
                len(chargers) - remove_n,
                flush=True
            )

    save_csv(
        OUT_STRESS,
        stress_rows,
        list(stress_rows[0])
    )

    result = {
        "stage": "0.14A",
        "status":
            "CROSS_YEAR_CHARGER_ACCESS_STRESS_COMPUTED",
        "created_utc":
            datetime.now(
                timezone.utc
            ).isoformat(),
        "empirical_2025_station_incident_pairs":
            pair_count,
        "distinct_2025_incidents":
            len(incidents),
        "fire_stations": len(stations),
        "split_counts": split_counts,
        "charger_registry_snapshot_year": 2026,
        "charger_registry_complete_for_london":
            False,
        "charger_registry_source":
            "TfL rapid charging subset",
        "charger_qc": charger_stats,
        "access_flag_values": access_flags,
        "status_flag_values": status_flags,
        "snap_quality_values": snap_quality,
        "road_graph": graph_info,
        "baseline": baseline,
        "stress_runs": len(stress_rows),
        "stress_design": STRESS,
        "station_csv":
            str(OUT_STATIONS.relative_to(ROOT)),
        "station_csv_sha256":
            digest(OUT_STATIONS),
        "incident_csv":
            str(OUT_INCIDENTS.relative_to(ROOT)),
        "incident_csv_sha256":
            digest(OUT_INCIDENTS),
        "stress_csv":
            str(OUT_STRESS.relative_to(ROOT)),
        "stress_csv_sha256":
            digest(OUT_STRESS),
        "charger_input_sha256":
            digest(CHARGERS),
        "incident_input_sha256":
            digest(INCIDENTS),
        "real_routes_input_sha256":
            digest(ROUTES),
        "limitations": [
            "Overlay combines 2025 missions with a 2026 charging registry.",
            "Listed chargers are not verified available or operational.",
            "Charging registry is a subset, not all London chargers.",
            "Random charger losses are counterfactual, not historical outages.",
            "Road connections remain intact in this stage.",
            "Nearest charger access does not establish charging detour feasibility.",
            "Charger capacity, queues and power supply are unverified.",
            "Outward and return nearest-charger calculations may select different sites.",
            "No emergency EV mission completion is observed.",
        ],
        "raw_sources_modified": False,
        "existing_road_graphs_modified": False,
        "empirical_measurements_modified": False,
        "counterfactual_scenario_results_generated":
            True,
    }

    tmp = Path(
        str(AUDIT) + ".part"
    )

    tmp.write_text(
        json.dumps(
            result,
            indent=2,
            ensure_ascii=False
        ) + "\n",
        encoding="utf-8"
    )

    tmp.replace(AUDIT)


if __name__ == "__main__":
    main()
