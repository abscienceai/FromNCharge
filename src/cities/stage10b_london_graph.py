#!/usr/bin/env python3
"""Build a preliminary directed London road network from verified OSM."""

import csv
import hashlib
import json
import math
import sqlite3
import statistics
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import osmium
from pyproj import Transformer

ROOT = Path("/home/msoylu/alper/FromNCharge")
PBF = ROOT / "data/raw/roads/london/greater-london-260101.osm.pbf"
SOURCE_AUDIT = ROOT / "results/tables/stage10a_osm_audit.json"
CROSSWALK = ROOT / "results/tables/london_station_crosswalk.csv"

DEST = ROOT / "data/processed/roads/london/london_roads.sqlite3"
STATIONS = ROOT / "results/tables/london_station_road_snap.csv"
REPORT = ROOT / "results/tables/stage10b_london_graph.json"

ALLOWED_ROADS = {
    "motorway", "motorway_link",
    "trunk", "trunk_link",
    "primary", "primary_link",
    "secondary", "secondary_link",
    "tertiary", "tertiary_link",
    "unclassified", "residential",
    "living_street", "service", "road"
}

BLOCKED_ACCESS = {
    "no", "private", "agricultural",
    "forestry", "delivery"
}


def hash_file(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1048576), b""):
            h.update(block)
    return h.hexdigest()


def haversine(lon1, lat1, lon2, lat2):
    radius = 6371008.8
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)

    a = (
        math.sin(dp / 2) ** 2
        + math.cos(p1) * math.cos(p2)
        * math.sin(dl / 2) ** 2
    )
    return 2 * radius * math.asin(
        min(1.0, math.sqrt(a))
    )


def verify_source():
    source = json.loads(
        SOURCE_AUDIT.read_text(encoding="utf-8")
    )["cities"]["london"]

    expected = source["sha256"]
    actual = hash_file(PBF)

    if actual != expected:
        raise RuntimeError("London PBF SHA256 mismatch")

    return actual


def create_database(db):
    db.executescript("""
    PRAGMA journal_mode=OFF;
    PRAGMA synchronous=OFF;
    PRAGMA cache_size=-128000;

    CREATE TABLE road_nodes(
        osm_id INTEGER PRIMARY KEY,
        lon REAL NOT NULL,
        lat REAL NOT NULL
    );

    CREATE TABLE road_edges(
        edge_id INTEGER PRIMARY KEY,
        osm_way_id INTEGER NOT NULL,
        segment_index INTEGER NOT NULL,
        from_node INTEGER NOT NULL,
        to_node INTEGER NOT NULL,
        length_m REAL NOT NULL,
        highway TEXT NOT NULL,
        oneway_tag TEXT,
        maxspeed_tag TEXT,
        bridge_tag TEXT,
        tunnel_tag TEXT
    );
    """)


class RoadBuilder(osmium.SimpleHandler):
    def __init__(self, db):
        super().__init__()
        self.db = db
        self.nodes = []
        self.edges = []

        self.ways_scanned = 0
        self.accepted_ways = 0
        self.access_excluded = 0
        self.invalid_location_segments = 0
        self.zero_length_segments = 0
        self.physical_segments = 0
        self.physical_length_m = 0.0
        self.directed_edges = 0
        self.highways = Counter()
        self.direction_types = Counter()

    def flush(self):
        if self.nodes:
            self.db.executemany(
                "INSERT OR IGNORE INTO road_nodes "
                "(osm_id,lon,lat) VALUES (?,?,?)",
                self.nodes
            )
            self.nodes.clear()

        if self.edges:
            self.db.executemany(
                """
                INSERT INTO road_edges
                (osm_way_id,segment_index,from_node,to_node,
                 length_m,highway,oneway_tag,maxspeed_tag,
                 bridge_tag,tunnel_tag)
                VALUES (?,?,?,?,?,?,?,?,?,?)
                """,
                self.edges
            )
            self.edges.clear()

            self.db.commit()

    def way(self, way):
        self.ways_scanned += 1

        highway = way.tags.get("highway", "")

        if highway not in ALLOWED_ROADS:
            return

        access = way.tags.get("access", "")
        vehicle = way.tags.get("vehicle", "")
        motor = way.tags.get("motor_vehicle", "")
        motorcar = way.tags.get("motorcar", "")

        if any(
            value in BLOCKED_ACCESS
            for value in (access, vehicle, motor, motorcar)
        ):
            self.access_excluded += 1
            return

        if way.tags.get("area", "") == "yes":
            return

        self.accepted_ways += 1
        self.highways[highway] += 1

        oneway = way.tags.get("oneway", "")
        junction = way.tags.get("junction", "")

        if oneway == "-1":
            direction = "reverse"
        elif oneway.lower() in ("yes", "1", "true"):
            direction = "forward"
        elif oneway.lower() in ("no", "0", "false"):
            direction = "both"
        elif (
            highway in ("motorway", "motorway_link")
            or junction in ("roundabout", "circular")
        ):
            direction = "forward"
        else:
            direction = "both"

        self.direction_types[direction] += 1

        maxspeed = way.tags.get("maxspeed", "")
        bridge = way.tags.get("bridge", "")
        tunnel = way.tags.get("tunnel", "")

        previous = None

        for segment, ref in enumerate(way.nodes):
            if not ref.location.valid():
                self.invalid_location_segments += 1
                previous = None
                continue

            current = (
                int(ref.ref),
                float(ref.location.lon),
                float(ref.location.lat)
            )

            self.nodes.append(current)

            if previous is not None:
                n1, lon1, lat1 = previous
                n2, lon2, lat2 = current

                length = haversine(
                    lon1, lat1, lon2, lat2
                )

                if length <= 0:
                    self.zero_length_segments += 1
                else:
                    self.physical_segments += 1
                    self.physical_length_m += length

                    if direction in ("forward", "both"):
                        self.edges.append((
                            int(way.id),
                            segment,
                            n1, n2, length,
                            highway, oneway,
                            maxspeed, bridge, tunnel
                        ))
                        self.directed_edges += 1

                    if direction in ("reverse", "both"):
                        self.edges.append((
                            int(way.id),
                            segment,
                            n2, n1, length,
                            highway, oneway,
                            maxspeed, bridge, tunnel
                        ))
                        self.directed_edges += 1

            previous = current

            if len(self.edges) >= 12000:
                self.flush()

        if len(self.nodes) >= 24000:
            self.flush()

    def finish(self):
        self.flush()


def build_database():
    temporary = DEST.with_suffix(".sqlite3.build")

    if temporary.exists():
        temporary.unlink()

    db = sqlite3.connect(temporary)

    try:
        create_database(db)

        handler = RoadBuilder(db)
        handler.apply_file(
            str(PBF),
            locations=True,
            idx="flex_mem"
        )
        handler.finish()

        db.executescript("""
        CREATE INDEX idx_road_from
        ON road_edges(from_node);

        CREATE INDEX idx_road_to
        ON road_edges(to_node);

        CREATE INDEX idx_road_way
        ON road_edges(osm_way_id);

        CREATE VIRTUAL TABLE node_rtree USING rtree(
            osm_id, min_lon, max_lon, min_lat, max_lat
        );

        INSERT INTO node_rtree
        SELECT osm_id,lon,lon,lat,lat
        FROM road_nodes;
        """)

        db.commit()

        nodes = db.execute(
            "SELECT COUNT(*) FROM road_nodes"
        ).fetchone()[0]

        edges = db.execute(
            "SELECT COUNT(*) FROM road_edges"
        ).fetchone()[0]

        if nodes <= 0 or edges <= 0:
            raise RuntimeError("Empty road graph")

        if edges != handler.directed_edges:
            raise RuntimeError("Directed edge count mismatch")

        integrity = db.execute(
            "PRAGMA quick_check"
        ).fetchone()[0]

        if integrity != "ok":
            raise RuntimeError(
                f"SQLite integrity check: {integrity}"
            )

        db.close()
        temporary.replace(DEST)

        return {
            "status": "BUILT",
            "ways_scanned": handler.ways_scanned,
            "accepted_road_ways": handler.accepted_ways,
            "access_excluded_ways": handler.access_excluded,
            "road_nodes": nodes,
            "directed_edges": edges,
            "physical_segments":
                handler.physical_segments,
            "physical_segment_length_km": round(
                handler.physical_length_m / 1000, 2
            ),
            "invalid_location_references":
                handler.invalid_location_segments,
            "zero_length_segments":
                handler.zero_length_segments,
            "highway_way_counts":
                dict(handler.highways),
            "way_direction_counts":
                dict(handler.direction_types),
            "sqlite_file": str(
                DEST.relative_to(ROOT)
            ),
            "sqlite_size_bytes":
                DEST.stat().st_size
        }

    except Exception:
        db.close()
        temporary.unlink(missing_ok=True)
        raise


def snap_stations():
    transformer = Transformer.from_crs(
        "EPSG:27700",
        "EPSG:4326",
        always_xy=True
    )

    db = sqlite3.connect(
        f"file:{DEST}?mode=ro",
        uri=True
    )

    results = []
    distances = []

    try:
        with CROSSWALK.open(
            newline="", encoding="utf-8-sig"
        ) as handle:
            reader = csv.DictReader(handle)

            for row in reader:
                if (
                    row["status"] != "unique_name_match"
                    or row["valid_grid"].lower() != "true"
                ):
                    continue

                easting = float(row["easting"])
                northing = float(row["northing"])

                lon, lat = transformer.transform(
                    easting, northing
                )

                if not (
                    math.isfinite(lon)
                    and math.isfinite(lat)
                    and 50.5 <= lat <= 52.5
                    and -1.5 <= lon <= 1.5
                ):
                    raise ValueError(
                        "Invalid transformed station coordinates"
                    )

                candidates = []

                for radius in (
                    0.001, 0.003, 0.01, 0.03, 0.1
                ):
                    candidates = db.execute(
                        """
                        SELECT n.osm_id,n.lon,n.lat
                        FROM node_rtree r
                        JOIN road_nodes n
                        ON n.osm_id = r.osm_id
                        WHERE r.max_lon >= ?
                          AND r.min_lon <= ?
                          AND r.max_lat >= ?
                          AND r.min_lat <= ?
                        """,
                        (
                            lon-radius, lon+radius,
                            lat-radius, lat+radius
                        )
                    ).fetchall()

                    if candidates:
                        break

                if candidates:
                    best = min(
                        candidates,
                        key=lambda c: haversine(
                            lon, lat, c[1], c[2]
                        )
                    )

                    node_id = best[0]
                    distance = haversine(
                        lon, lat,
                        best[1], best[2]
                    )
                    distances.append(distance)
                else:
                    node_id = ""
                    distance = None

                results.append({
                    "station_name":
                        row["deployed_station"],
                    "official_station":
                        row["official_station"],
                    "latitude_wgs84": lat,
                    "longitude_wgs84": lon,
                    "nearest_osm_node_id": node_id,
                    "nearest_node_distance_m": (
                        round(distance, 2)
                        if distance is not None else ""
                    ),
                    "within_200m": (
                        distance <= 200
                        if distance is not None else False
                    ),
                    "source_crs": "EPSG:27700",
                    "target_crs": "EPSG:4326",
                })

    finally:
        db.close()

    fields = [
        "station_name",
        "official_station",
        "latitude_wgs84",
        "longitude_wgs84",
        "nearest_osm_node_id",
        "nearest_node_distance_m",
        "within_200m",
        "source_crs",
        "target_crs",
    ]

    with STATIONS.open(
        "w", newline="", encoding="utf-8"
    ) as handle:
        writer = csv.DictWriter(
            handle, fieldnames=fields
        )
        writer.writeheader()
        writer.writerows(results)

    sorted_distances = sorted(distances)

    return {
        "official_stations_with_valid_grid":
            len(results),
        "stations_with_candidate_road_node":
            len(distances),
        "stations_within_200m":
            sum(
                row["within_200m"]
                for row in results
            ),
        "median_nearest_node_m": (
            round(statistics.median(distances), 2)
            if distances else None
        ),
        "max_nearest_node_m": (
            round(max(distances), 2)
            if distances else None
        ),
        "station_csv": str(
            STATIONS.relative_to(ROOT)
        ),
        "coordinate_transform":
            "EPSG:27700 -> EPSG:4326",
        "snap_type":
            "nearest_graph_node_not_road_segment"
    }


def main():
    DEST.parent.mkdir(
        parents=True, exist_ok=True
    )
    REPORT.parent.mkdir(
        parents=True, exist_ok=True
    )

    source_checksum = verify_source()

    graph = build_database()
    stations = snap_stations()

    report = {
        "project": "FromNCharge",
        "stage": "0.10B",
        "generated_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "city": "London",
        "osm_source_sha256": source_checksum,
        "graph": graph,
        "station_matching": stations,
        "routing_turn_restrictions_applied": False,
        "emergency_access_exemptions_applied": False,
        "vehicle_dimensions_checked": False,
        "travel_time_calibration_performed": False,
        "synthetic_records_generated": False,
    }

    REPORT.write_text(
        json.dumps(
            report, indent=2,
            ensure_ascii=False
        ) + "\n",
        encoding="utf-8"
    )


if __name__ == "__main__":
    main()
