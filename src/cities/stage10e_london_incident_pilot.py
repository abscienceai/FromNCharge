#!/usr/bin/env python3
"""FromNCharge 0.10E: London incident snapping and route pilot."""

import csv
import hashlib
import json
import math
import sqlite3
import statistics
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components, dijkstra

ROOT = Path("/home/msoylu/alper/FromNCharge")
TABLES = ROOT / "results/tables"
GRAPH = ROOT / "data/processed/roads/london/london_roads.sqlite3"
INCDB = ROOT / "data/processed/london/london_linked.sqlite3"
STATIONS = TABLES / "london_station_road_snap.csv"
SNAPS = TABLES / "london_2025_incident_road_snap.csv"
PILOT = TABLES / "london_2025_fire_route_pilot.csv"
OUT = TABLES / "stage10e_london_incident_pilot.json"
FLAGS = TABLES / "stage10e_charger_distance_flags.csv"


def norm(value):
    value = unicodedata.normalize(
        "NFKD", str(value or "")
    )
    return "".join(
        c for c in value.casefold()
        if c.isalnum()
        and not unicodedata.combining(c)
    )


def number(value):
    try:
        x = float(value)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def yes(value):
    return str(value).strip().casefold() in (
        "1", "true", "yes"
    )


def haversine(lat1, lon1, lat2, lon2):
    a = math.sin(math.radians(lat2-lat1)/2)**2
    a += (
        math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(math.radians(lon2-lon1)/2)**2
    )
    return 12742017.6 * math.asin(
        min(1.0, math.sqrt(a))
    )


def quoted(name):
    return '"' + name.replace('"', '""') + '"'


def find_column(columns, aliases):
    hits = [
        name for name in columns
        if norm(name) in aliases
    ]
    return hits[0] if len(hits) == 1 else None


def read_db(path):
    if not path.is_file():
        raise FileNotFoundError(path)
    db = sqlite3.connect(
        f"file:{path}?mode=ro", uri=True
    )
    db.execute("PRAGMA query_only=ON")
    return db


def charger_quality():
    results = {}
    flagged = []

    for city in (
        "london", "berlin",
        "seattle", "san_francisco"
    ):
        path = TABLES / (
            city + "_charging_road_snap.csv"
        )

        if not path.exists():
            results[city] = {"status": "MISSING"}
            continue

        counts = Counter()
        distances = []

        with path.open(
            newline="", encoding="utf-8"
        ) as handle:
            for row in csv.DictReader(handle):
                counts["rows"] += 1
                d = number(
                    row.get("straight_line_snap_m")
                )

                if d is None:
                    counts["missing_distance"] += 1
                    continue

                distances.append(d)
                counts["within_150m"] += int(d <= 150)
                counts["within_500m"] += int(d <= 500)
                counts["within_3000m"] += int(d <= 3000)

                if d > 500:
                    flagged.append({
                        "city": city,
                        "source_id": row["source_id"],
                        "snap_distance_m": round(d, 2),
                        "over_3000m": int(d > 3000),
                    })

        results[city] = {
            "status": "DISTANCES_RECLASSIFIED",
            **dict(counts),
            "max_distance_m": (
                round(max(distances), 2)
                if distances else None
            ),
        }

    with FLAGS.open(
        "w", newline="", encoding="utf-8"
    ) as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "city", "source_id",
                "snap_distance_m", "over_3000m"
            ]
        )
        writer.writeheader()
        writer.writerows(flagged)

    return results, len(flagged)


def load_graph(db):
    n = db.execute(
        "SELECT COUNT(*) FROM road_nodes"
    ).fetchone()[0]

    m = db.execute(
        "SELECT COUNT(*) FROM road_edges"
    ).fetchone()[0]

    if (n, m) != (1035917, 1977740):
        raise RuntimeError(
            "London graph size differs from Stage 0.10B"
        )

    print(
        "[LIVE] Loading London graph and SCC labels",
        flush=True
    )

    idx = {
        int(row[0]): i
        for i, row in enumerate(
            db.execute(
                "SELECT osm_id FROM road_nodes "
                "ORDER BY osm_id"
            )
        )
    }

    src = np.empty(m, dtype=np.int32)
    dst = np.empty(m, dtype=np.int32)
    lengths = np.empty(m, dtype=np.float64)

    pos = 0
    cur = db.execute(
        "SELECT from_node,to_node,length_m "
        "FROM road_edges"
    )

    while True:
        batch = cur.fetchmany(100000)
        if not batch:
            break

        for u, v, w in batch:
            if int(u) not in idx or int(v) not in idx:
                raise RuntimeError("Dangling road edge")

            src[pos] = idx[int(u)]
            dst[pos] = idx[int(v)]
            lengths[pos] = float(w)
            pos += 1

    if (
        pos != m
        or not np.all(np.isfinite(lengths))
        or not np.all(lengths > 0)
    ):
        raise RuntimeError(
            "Invalid edge counts or lengths"
        )

    # Parallel edges must use the minimum length.
    order = np.lexsort((dst, src))
    src = src[order]
    dst = dst[order]
    lengths = lengths[order]

    first = np.empty(m, dtype=bool)
    first[0] = True
    first[1:] = (
        (src[1:] != src[:-1])
        | (dst[1:] != dst[:-1])
    )

    starts = np.flatnonzero(first)
    weights = np.minimum.reduceat(
        lengths, starts
    )

    graph = csr_matrix(
        (
            weights,
            (src[starts], dst[starts])
        ),
        shape=(n, n)
    )

    unique_edges = graph.nnz

    del (
        src, dst, lengths,
        order, first, starts, weights
    )

    component_count, labels = connected_components(
        graph,
        directed=True,
        connection="strong"
    )

    sizes = np.bincount(
        labels, minlength=component_count
    )

    largest = int(sizes.argmax())

    info = {
        "road_nodes": n,
        "original_directed_edges": m,
        "unique_directed_node_pairs":
            int(unique_edges),
        "largest_strong_component_nodes":
            int(sizes[largest]),
        "largest_strong_component_fraction":
            round(int(sizes[largest]) / n, 6),
    }

    return graph, idx, labels, largest, info


def nearest_node(db, lat, lon, cache):
    key = (lat, lon)

    if key in cache:
        return cache[key]

    best = None

    for radius in (100, 250, 500, 1000, 3000):
        dlat = radius / 110700.0
        dlon = radius / (
            111320.0
            * max(
                0.1,
                math.cos(math.radians(lat))
            )
        )

        cursor = db.execute(
            """
            SELECT n.osm_id,n.lat,n.lon
            FROM node_rtree r
            JOIN road_nodes n
            ON r.osm_id=n.osm_id
            WHERE r.min_lon BETWEEN ? AND ?
              AND r.min_lat BETWEEN ? AND ?
            """,
            (
                lon-dlon, lon+dlon,
                lat-dlat, lat+dlat
            )
        )

        for osm_id, nlat, nlon in cursor:
            d = haversine(
                lat, lon, nlat, nlon
            )

            if best is None or d < best[1]:
                best = (int(osm_id), d)

        if best is not None and best[1] <= radius:
            break

    cache[key] = best
    return best


def strict_data(db):
    view = db.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type='view' "
        "AND name='strict_spatial_calibration'"
    ).fetchone()

    if view is None:
        return None, [], {
            "status": "STRICT_VIEW_MISSING"
        }

    cols = [
        item[1]
        for item in db.execute(
            'PRAGMA table_info("strict_spatial_calibration")'
        )
    ]

    id_col = find_column(
        cols,
        {"incidentnumber", "incidentid"}
    )

    if not id_col:
        return None, cols, {
            "status": "ID_COLUMN_NOT_RECOGNIZED"
        }

    ids = {
        str(row[0])
        for row in db.execute(
            "SELECT DISTINCT "
            + quoted(id_col)
            + " FROM strict_spatial_calibration"
        )
        if row[0] is not None
    }

    return ids, cols, {
        "status": "STRICT_IDS_LOADED",
        "incident_id_column": id_col,
        "distinct_incident_ids": len(ids),
    }


def snap_incidents(
    roads, incidents, idx, labels,
    largest, strict_ids
):
    required = {
        "incident_number", "lat", "lon",
        "cal_year", "incident_group",
        "outside_london_bbox"
    }

    actual = {
        item[1]
        for item in incidents.execute(
            'PRAGMA table_info("incidents")'
        )
    }

    if not required.issubset(actual):
        raise ValueError(
            "Missing columns: "
            + str(sorted(required - actual))
        )

    counts = Counter()
    groups = Counter()
    cache = {}
    mapping = {}

    columns = [
        "incident_number", "cal_year",
        "incident_group", "latitude", "longitude",
        "strict_eligible", "nearest_node_id",
        "straight_line_snap_m", "within_150m",
        "within_500m", "within_3000m",
        "in_largest_scc",
    ]

    temporary = SNAPS.with_suffix(".csv.part")

    try:
        with temporary.open(
            "w", newline="", encoding="utf-8"
        ) as handle:
            writer = csv.DictWriter(
                handle, fieldnames=columns
            )
            writer.writeheader()

            query = """
                SELECT incident_number,lat,lon,
                       cal_year,incident_group,
                       outside_london_bbox
                FROM incidents
                WHERE CAST(cal_year AS INTEGER)=2025
                ORDER BY incident_number
            """

            for (
                incident_id, raw_lat, raw_lon,
                year, group, outside
            ) in incidents.execute(query):

                counts["total_2025_incidents"] += 1

                lat = number(raw_lat)
                lon = number(raw_lon)

                if (
                    lat is None or lon is None
                    or not (-90 <= lat <= 90)
                    or not (-180 <= lon <= 180)
                ):
                    counts[
                        "missing_or_invalid_coordinates"
                    ] += 1
                    continue

                if yes(outside):
                    counts["outside_source_bbox"] += 1
                    continue

                if not (
                    50.5 <= lat <= 52.5
                    and -1.5 <= lon <= 1.5
                ):
                    counts[
                        "outside_broad_safety_bbox"
                    ] += 1
                    continue

                iid = str(incident_id)

                if iid in mapping:
                    raise RuntimeError(
                        "Duplicate incident ID"
                    )

                nearest = nearest_node(
                    roads, lat, lon, cache
                )

                strict = (
                    strict_ids is not None
                    and iid in strict_ids
                )

                node_id, d = (
                    nearest if nearest
                    else (None, None)
                )

                in_scc = (
                    bool(
                        node_id in idx
                        and labels[idx[node_id]]
                        == largest
                    )
                    if node_id is not None
                    else False
                )

                writer.writerow({
                    "incident_number": iid,
                    "cal_year": year,
                    "incident_group": group,
                    "latitude": lat,
                    "longitude": lon,
                    "strict_eligible": int(strict),
                    "nearest_node_id": (
                        node_id
                        if node_id is not None else ""
                    ),
                    "straight_line_snap_m": (
                        round(d, 3)
                        if d is not None else ""
                    ),
                    "within_150m": int(
                        d is not None and d <= 150
                    ),
                    "within_500m": int(
                        d is not None and d <= 500
                    ),
                    "within_3000m": int(
                        d is not None and d <= 3000
                    ),
                    "in_largest_scc": int(in_scc),
                })

                mapping[iid] = {
                    "index": (
                        idx[node_id]
                        if node_id in idx else None
                    ),
                    "distance_m": d,
                    "lat": lat,
                    "lon": lon,
                    "group": str(group),
                    "scc": in_scc,
                    "strict": strict,
                }

                counts["geocoded_in_scope"] += 1
                counts["within_150m"] += int(
                    d is not None and d <= 150
                )
                counts["within_500m"] += int(
                    d is not None and d <= 500
                )
                counts["within_3000m"] += int(
                    d is not None and d <= 3000
                )
                counts["in_largest_scc"] += int(in_scc)
                counts["strict_eligible"] += int(strict)
                groups[str(group)] += 1

                if (
                    counts["geocoded_in_scope"]
                    % 10000 == 0
                ):
                    print(
                        "[LIVE] London incidents snapped:",
                        counts["geocoded_in_scope"],
                        flush=True
                    )

        temporary.replace(SNAPS)

    finally:
        temporary.unlink(missing_ok=True)

    return mapping, {
        "status": "SNAPPED_2025_INCIDENTS",
        "counts": dict(counts),
        "incident_groups": dict(groups),
        "unique_coordinates_cached": len(cache),
        "csv": str(SNAPS.relative_to(ROOT)),
    }


def load_stations(idx, labels, largest):
    stations = {}

    with STATIONS.open(
        newline="", encoding="utf-8"
    ) as handle:
        for row in csv.DictReader(handle):
            key = norm(row["station_name"])
            raw = row[
                "nearest_osm_node_id"
            ].strip()

            if not key or not raw:
                continue

            node_id = int(raw)

            if node_id not in idx:
                raise RuntimeError(
                    "Station node missing"
                )

            if key in stations:
                raise RuntimeError(
                    "Duplicate normalized station name"
                )

            node_index = idx[node_id]

            stations[key] = {
                "name": row["station_name"],
                "index": node_index,
                "scc": bool(
                    labels[node_index] == largest
                ),
                "lat": number(
                    row.get("latitude_wgs84")
                ),
                "lon": number(
                    row.get("longitude_wgs84")
                ),
            }

    return stations


def route_pilot(
    incident_db, graph,
    mapping, stations, view_columns
):
    id_col = find_column(
        view_columns,
        {"incidentnumber", "incidentid"}
    )

    station_col = find_column(
        view_columns,
        {
            "deployedstation",
            "deployedstationname",
            "deployedfromstation",
            "deployedfromstationname",
            "stationname", "station",
        }
    )

    # Require an explicit seconds field.
    travel_col = find_column(
        view_columns,
        {
            "travelseconds", "traveltimeseconds",
            "traveltimesecs", "travelsec",
            "travels", "traveltimes",
            "traveltimesec",
        }
    )

    report = {
        "status": "NOT_RUN",
        "view_columns": view_columns,
        "recognized_columns": {
            "incident_id": id_col,
            "station": station_col,
            "travel_seconds": travel_col,
        },
    }

    if not all((id_col, station_col, travel_col)):
        report["status"] = (
            "SKIPPED_UNRECOGNIZED_VIEW_SCHEMA"
        )
        return report

    counts = Counter()
    candidates = defaultdict(list)

    query = (
        "SELECT "
        + ",".join(
            quoted(x)
            for x in (
                id_col, station_col, travel_col
            )
        )
        + " FROM strict_spatial_calibration"
    )

    for incident_id, station_name, travel in (
        incident_db.execute(query)
    ):
        counts["strict_rows_examined"] += 1

        incident = mapping.get(
            str(incident_id)
        )

        if (
            incident is None
            or incident["group"] != "Fire"
            or not incident["strict"]
        ):
            continue

        counts[
            "2025_fire_strict_dispatch_rows"
        ] += 1

        key = norm(station_name)
        station = stations.get(key)

        if station is None:
            counts["unmatched_station"] += 1
            continue

        if not (
            station["scc"] and incident["scc"]
        ):
            counts["outside_strong_component"] += 1
            continue

        if (
            incident["distance_m"] is None
            or incident["distance_m"] > 150
        ):
            counts[
                "incident_snap_over_150m"
            ] += 1
            continue

        seconds = number(travel)

        if (
            seconds is None
            or not (0 < seconds <= 7200)
        ):
            counts[
                "invalid_travel_seconds"
            ] += 1
            continue

        candidates[
            (key, str(incident_id))
        ].append((
            seconds, incident, station
        ))

    by_station = defaultdict(list)

    for (station_key, iid), entries in (
        candidates.items()
    ):
        if len(entries) != 1:
            counts[
                "duplicate_station_incident_pairs_skipped"
            ] += 1
            continue

        seconds, incident, station = entries[0]

        priority = hashlib.sha256(
            (
                "FromNCharge0.10E|"
                + station_key + "|" + iid
            ).encode()
        ).hexdigest()

        by_station[station_key].append((
            priority, iid, seconds,
            incident, station
        ))

    station_order = sorted(
        by_station,
        key=lambda k: (
            -len(by_station[k]), k
        )
    )[:12]

    results = []

    for position, name in enumerate(
        station_order, 1
    ):
        entries = sorted(
            by_station[name],
            key=lambda item: item[0]
        )[:20]

        station = entries[0][4]

        print(
            f"[LIVE] Directed routing "
            f"{position}/{len(station_order)}",
            flush=True
        )

        road_distances = dijkstra(
            graph,
            indices=station["index"],
            directed=True,
            return_predecessors=False
        )

        for (
            _, iid, seconds,
            incident, current_station
        ) in entries:

            distance_m = float(
                road_distances[
                    incident["index"]
                ]
            )

            if not math.isfinite(distance_m):
                counts["unreachable_pilot"] += 1
                continue

            lat = current_station["lat"]
            lon = current_station["lon"]

            direct = (
                haversine(
                    lat, lon,
                    incident["lat"],
                    incident["lon"]
                )
                if lat is not None and lon is not None
                else None
            )

            results.append({
                "incident_number": iid,
                "station_name":
                    current_station["name"],
                "observed_travel_seconds":
                    round(seconds, 3),
                "directed_route_distance_m":
                    round(distance_m, 3),
                "station_to_incident_straight_m":
                    round(direct, 3)
                    if direct is not None else "",
                "implied_effective_speed_kmh":
                    round(
                        distance_m / seconds * 3.6,
                        3
                    ),
                "incident_snap_distance_m":
                    round(
                        incident["distance_m"], 3
                    ),
                "note":
                    "descriptive_only_no_speed_prediction",
            })

    columns = [
        "incident_number",
        "station_name",
        "observed_travel_seconds",
        "directed_route_distance_m",
        "station_to_incident_straight_m",
        "implied_effective_speed_kmh",
        "incident_snap_distance_m",
        "note",
    ]

    temp = PILOT.with_suffix(".csv.part")

    with temp.open(
        "w", newline="", encoding="utf-8"
    ) as handle:
        writer = csv.DictWriter(
            handle, fieldnames=columns
        )
        writer.writeheader()
        writer.writerows(results)

    temp.replace(PILOT)

    speeds = [
        row["implied_effective_speed_kmh"]
        for row in results
    ]

    report.update({
        "status": (
            "DISTANCE_PILOT_COMPLETED"
            if results else "NO_VALID_PILOT_ROUTES"
        ),
        "pilot_stations": len(station_order),
        "pilot_rows": len(results),
        "selection_method":
            "Top 12 eligible stations; "
            "up to 20 unique station-incident "
            "pairs per station; deterministic hash",
        "representative_population_sample": False,
        "median_observed_travel_seconds": (
            statistics.median([
                row["observed_travel_seconds"]
                for row in results
            ])
            if results else None
        ),
        "median_directed_route_m": (
            statistics.median([
                row["directed_route_distance_m"]
                for row in results
            ])
            if results else None
        ),
        "median_implied_speed_kmh": (
            statistics.median(speeds)
            if speeds else None
        ),
        "screening_counts": dict(counts),
        "pilot_csv": str(
            PILOT.relative_to(ROOT)
        ),
        "travel_time_model_calibrated": False,
    })

    return report


def main():
    TABLES.mkdir(
        parents=True, exist_ok=True
    )

    report = {
        "project": "FromNCharge",
        "stage": "0.10E",
        "generated_utc":
            datetime.now(timezone.utc).isoformat(),
        "road_snapshot": (
            "2026-01-01 approximation with "
            "2025 incidents"
        ),
        "raw_sources_modified": False,
        "road_graphs_modified": False,
        "synthetic_records_created": False,
        "turn_restrictions_applied": False,
        "historical_travel_time_calibrated": False,
    }

    charge, flagged = charger_quality()
    report["charger_distance_qc"] = charge
    report["charger_flagged_over_500m"] = flagged

    roads = read_db(GRAPH)
    incidents = read_db(INCDB)

    try:
        (
            graph, idx, labels,
            largest, graph_info
        ) = load_graph(roads)

        report["london_graph"] = graph_info

        (
            strict_ids, view_columns,
            strict_report
        ) = strict_data(incidents)

        report["strict_view"] = strict_report

        mapping, snap_info = snap_incidents(
            roads, incidents,
            idx, labels,
            largest, strict_ids
        )

        report["incidents"] = snap_info

        stations = load_stations(
            idx, labels, largest
        )

        report["station_count"] = len(stations)

        try:
            report["observed_travel_pilot"] = (
                route_pilot(
                    incidents,
                    graph, mapping,
                    stations, view_columns
                )
            )
        except Exception as exc:
            report["observed_travel_pilot"] = {
                "status": "FAILED",
                "error":
                    f"{type(exc).__name__}: {exc}"
            }

    finally:
        incidents.close()
        roads.close()

    temp = OUT.with_suffix(".json.part")

    temp.write_text(
        json.dumps(
            report,
            indent=2,
            ensure_ascii=False
        ) + "\n",
        encoding="utf-8"
    )

    temp.replace(OUT)


if __name__ == "__main__":
    main()
