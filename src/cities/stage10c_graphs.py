#!/usr/bin/env python3
"""FromNCharge 0.10C: preliminary motor-road graphs and component audit."""

import argparse
import csv
import gc
import hashlib
import json
import math
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path("/home/msoylu/alper/FromNCharge")
AUDIT = ROOT / "results/tables/stage10a_osm_audit.json"
REPORT = ROOT / "results/tables/stage10c_four_city_graph_audit.json"

CITIES = {
    "san_francisco": {
        "center": (37.7749, -122.4194),
        "source": "norcal-260101.osm.pbf",
    },
    "seattle": {
        "center": (47.6062, -122.3321),
        "source": "washington-260101.osm.pbf",
    },
    "berlin": {
        "center": None,
        "source": "berlin-260101.osm.pbf",
    },
}

ROADS = set("""
motorway motorway_link trunk trunk_link
primary primary_link secondary secondary_link
tertiary tertiary_link unclassified residential
living_street service road
""".split())

BLOCKED = set(
    "no private agricultural forestry delivery".split()
)


def source_sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(
            lambda: f.read(8 * 1024 * 1024), b""
        ):
            h.update(block)
    return h.hexdigest()


def distance(lon1, lat1, lon2, lat2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (
        math.sin((p2-p1)/2)**2
        + math.cos(p1)*math.cos(p2)
        * math.sin(math.radians(lon2-lon1)/2)**2
    )
    return 12742017.6 * math.asin(
        min(1.0, math.sqrt(a))
    )


def limits(center):
    if center is None:
        return None
    lat, lon = center
    km = 30 * 1.609344
    dy = km / 111.195
    dx = km / (
        111.195 * math.cos(math.radians(lat))
    )
    return (
        lon-dx, lat-dy,
        lon+dx, lat+dy
    )


def make_db(db):
    db.executescript("""
    PRAGMA journal_mode=OFF;
    PRAGMA synchronous=OFF;
    PRAGMA cache_size=-80000;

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


def build(city):
    import osmium
    from time import monotonic

    entry = CITIES[city]
    pbf = (
        ROOT / "data/raw/roads"
        / city / entry["source"]
    )

    source = json.loads(
        AUDIT.read_text(encoding="utf-8")
    )["cities"][city]

    if source["status"] not in (
        "DOWNLOADED_VERIFIED",
        "EXISTING_VERIFIED"
    ):
        raise RuntimeError(
            "PBF acquisition not verified"
        )

    if source_sha(pbf) != source["sha256"]:
        raise RuntimeError(
            "PBF SHA256 verification failed"
        )

    folder = (
        ROOT / "data/processed/roads" / city
    )
    folder.mkdir(parents=True, exist_ok=True)

    target = folder / (city + "_roads.sqlite3")
    temp = folder / (city + "_roads.sqlite3.build")
    index_file = folder / (city + "_node_locations.idx")

    bounds = limits(entry["center"])

    if target.exists():
        db = sqlite3.connect(
            f"file:{target}?mode=ro", uri=True
        )
        try:
            check = db.execute(
                "PRAGMA quick_check"
            ).fetchone()[0]
            nodes = db.execute(
                "SELECT COUNT(*) FROM road_nodes"
            ).fetchone()[0]
            edges = db.execute(
                "SELECT COUNT(*) FROM road_edges"
            ).fetchone()[0]
        finally:
            db.close()

        if check != "ok" or not nodes or not edges:
            raise RuntimeError(
                "Existing graph invalid; not overwriting"
            )

        return {
            "status": "EXISTING_VERIFIED_STRUCTURE",
            "road_nodes": nodes,
            "directed_edges": edges,
            "scope_bbox_wgs84": bounds,
            "sqlite_file": str(
                target.relative_to(ROOT)
            ),
            "sqlite_size_bytes": target.stat().st_size,
        }

    temp.unlink(missing_ok=True)
    index_file.unlink(missing_ok=True)

    db = sqlite3.connect(temp)
    started = monotonic()

    def inside(lon, lat):
        return (
            bounds is None
            or (
                bounds[0] <= lon <= bounds[2]
                and bounds[1] <= lat <= bounds[3]
            )
        )

    class Handler(osmium.SimpleHandler):
        def __init__(self):
            super().__init__()
            self.nodes = []
            self.edges = []
            self.ways = 0
            self.eligible = 0
            self.selected = 0
            self.excluded = 0
            self.segments = 0
            self.edge_count = 0
            self.length = 0.0
            self.invalid = 0
            self.zero = 0
            self.classes = Counter()
            self.directions = Counter()

        def flush(self):
            if self.nodes:
                db.executemany(
                    "INSERT OR IGNORE INTO road_nodes "
                    "(osm_id,lon,lat) VALUES (?,?,?)",
                    self.nodes
                )
                self.nodes.clear()

            if self.edges:
                db.executemany(
                    """
                    INSERT INTO road_edges(
                        osm_way_id,segment_index,
                        from_node,to_node,length_m,
                        highway,oneway_tag,maxspeed_tag,
                        bridge_tag,tunnel_tag
                    ) VALUES (?,?,?,?,?,?,?,?,?,?)
                    """,
                    self.edges
                )
                self.edges.clear()
                db.commit()

        def way(self, way):
            self.ways += 1

            if self.ways % 500000 == 0:
                print(
                    f"[{city}] Scanned {self.ways:,} ways; "
                    f"selected {self.selected:,}; "
                    f"edges {self.edge_count:,}; "
                    f"elapsed {int(monotonic()-started)}s",
                    flush=True
                )

            highway = way.tags.get("highway", "")

            if (
                highway not in ROADS
                or way.tags.get("area", "") == "yes"
            ):
                return

            if any(
                way.tags.get(tag, "") in BLOCKED
                for tag in (
                    "access", "vehicle",
                    "motor_vehicle", "motorcar"
                )
            ):
                self.excluded += 1
                return

            self.eligible += 1

            oneway = way.tags.get("oneway", "")

            if oneway == "-1":
                direction = "reverse"
            elif oneway.lower() in ("yes", "1", "true"):
                direction = "forward"
            elif oneway.lower() in ("no", "0", "false"):
                direction = "both"
            elif (
                highway in ("motorway", "motorway_link")
                or way.tags.get("junction", "")
                in ("roundabout", "circular")
            ):
                direction = "forward"
            else:
                direction = "both"

            maxspeed = way.tags.get("maxspeed", "")
            bridge = way.tags.get("bridge", "")
            tunnel = way.tags.get("tunnel", "")

            prev = None
            selected_here = False

            for idx, ref in enumerate(way.nodes):
                if not ref.location.valid():
                    self.invalid += 1
                    prev = None
                    continue

                curr = (
                    int(ref.ref),
                    float(ref.location.lon),
                    float(ref.location.lat)
                )

                if prev is not None and (
                    inside(prev[1], prev[2])
                    or inside(curr[1], curr[2])
                ):
                    n1, lon1, lat1 = prev
                    n2, lon2, lat2 = curr

                    length = distance(
                        lon1, lat1, lon2, lat2
                    )

                    if length <= 0:
                        self.zero += 1
                    else:
                        self.segments += 1
                        self.length += length
                        selected_here = True
                        self.nodes.extend((prev, curr))

                        common = (
                            length, highway, oneway,
                            maxspeed, bridge, tunnel
                        )

                        if direction in (
                            "forward", "both"
                        ):
                            self.edges.append((
                                int(way.id), idx,
                                n1, n2, *common
                            ))
                            self.edge_count += 1

                        if direction in (
                            "reverse", "both"
                        ):
                            self.edges.append((
                                int(way.id), idx,
                                n2, n1, *common
                            ))
                            self.edge_count += 1

                prev = curr

                if (
                    len(self.edges) >= 15000
                    or len(self.nodes) >= 45000
                ):
                    self.flush()

            if selected_here:
                self.selected += 1
                self.classes[highway] += 1
                self.directions[direction] += 1

        def finish(self):
            self.flush()

    try:
        make_db(db)
        handler = Handler()

        print(
            f"[{city}] Building preliminary graph...",
            flush=True
        )

        handler.apply_file(
            str(pbf),
            locations=True,
            idx=(
                "sparse_file_array,"
                + str(index_file)
            )
        )
        handler.finish()

        print(
            f"[{city}] Building spatial indexes...",
            flush=True
        )

        db.executescript("""
        CREATE INDEX idx_road_from
        ON road_edges(from_node);

        CREATE INDEX idx_road_to
        ON road_edges(to_node);

        CREATE INDEX idx_road_way
        ON road_edges(osm_way_id);

        CREATE VIRTUAL TABLE node_rtree USING rtree(
            osm_id, min_lon, max_lon,
            min_lat, max_lat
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

        if (
            nodes <= 0
            or edges != handler.edge_count
        ):
            raise RuntimeError(
                "Graph row-count validation failed"
            )

        if db.execute(
            "PRAGMA quick_check"
        ).fetchone()[0] != "ok":
            raise RuntimeError(
                "SQLite integrity check failed"
            )

        result = {
            "status": "BUILT",
            "road_nodes": nodes,
            "directed_edges": edges,
            "physical_segments": handler.segments,
            "physical_length_km": round(
                handler.length / 1000, 3
            ),
            "ways_scanned": handler.ways,
            "eligible_ways": handler.eligible,
            "selected_ways": handler.selected,
            "access_excluded_ways": handler.excluded,
            "invalid_location_refs": handler.invalid,
            "zero_length_segments": handler.zero,
            "direction_counts": dict(
                handler.directions
            ),
            "class_counts": dict(handler.classes),
            "source_sha256": source["sha256"],
            "scope_bbox_wgs84": bounds,
            "sqlite_file": str(
                target.relative_to(ROOT)
            ),
        }

        db.close()
        del handler
        gc.collect()

        temp.replace(target)

        result["sqlite_size_bytes"] = (
            target.stat().st_size
        )

        return result

    except Exception:
        db.close()
        temp.unlink(missing_ok=True)
        raise

    finally:
        index_file.unlink(missing_ok=True)


def quality(city):
    import numpy as np
    from scipy.sparse import csr_matrix
    from scipy.sparse.csgraph import connected_components

    if city == "london":
        path = (
            ROOT / "data/processed/roads/london/"
            "london_roads.sqlite3"
        )
    else:
        path = (
            ROOT / "data/processed/roads"
            / city / (city + "_roads.sqlite3")
        )

    if not path.exists():
        return {"status": "MISSING_GRAPH"}

    db = sqlite3.connect(
        f"file:{path}?mode=ro", uri=True
    )

    try:
        n = db.execute(
            "SELECT COUNT(*) FROM road_nodes"
        ).fetchone()[0]

        m = db.execute(
            "SELECT COUNT(*) FROM road_edges"
        ).fetchone()[0]

        if n > 2_147_483_000 or m > 2_147_483_000:
            return {"status": "TOO_LARGE_FOR_INT32"}

        # Conservative protection against insufficient RAM.
        try:
            with open(
                "/proc/meminfo",
                encoding="utf-8"
            ) as f:
                available_kb = next(
                    int(line.split()[1])
                    for line in f
                    if line.startswith("MemAvailable:")
                )

            if available_kb * 1024 < 1.5 * (
                220*n + 48*m
            ):
                return {
                    "status": "SKIPPED_MEMORY_SAFETY",
                    "nodes": n,
                    "edges": m,
                }
        except (OSError, StopIteration, ValueError):
            pass

        print(
            f"[{city}] Component audit: "
            f"{n:,} nodes, {m:,} edges",
            flush=True
        )

        mapping = {
            int(osm_id): i
            for i, (osm_id,) in enumerate(
                db.execute(
                    "SELECT osm_id FROM road_nodes "
                    "ORDER BY osm_id"
                )
            )
        }

        if len(mapping) != n:
            raise RuntimeError("Node mapping mismatch")

        rows = np.empty(m, dtype=np.int32)
        cols = np.empty(m, dtype=np.int32)

        count = 0
        dangling = 0

        cursor = db.execute(
            "SELECT from_node,to_node FROM road_edges"
        )

        while True:
            batch = cursor.fetchmany(100000)

            if not batch:
                break

            for u, v in batch:
                a = mapping.get(u)
                b = mapping.get(v)

                if a is None or b is None:
                    dangling += 1
                    continue

                rows[count] = a
                cols[count] = b
                count += 1

        del mapping

        if dangling or count != m:
            return {
                "status": "DANGLING_ENDPOINTS",
                "dangling": dangling,
                "mapped": count
            }

        graph = csr_matrix(
            (
                np.ones(m, dtype=np.uint8),
                (rows, cols)
            ),
            shape=(n, n),
            dtype=np.uint8
        )

        del rows, cols

        weak_n, weak_labels = connected_components(
            graph, directed=True, connection="weak"
        )

        weak_counts = np.bincount(
            weak_labels, minlength=weak_n
        )

        weak_max = int(weak_counts.max())
        weak_largest = int(weak_counts.argmax())

        strong_n, strong_labels = connected_components(
            graph, directed=True, connection="strong"
        )

        strong_counts = np.bincount(
            strong_labels, minlength=strong_n
        )

        strong_max = int(strong_counts.max())
        strong_largest = int(
            strong_counts.argmax()
        )

        result = {
            "status": "COMPONENTS_AUDITED",
            "total_nodes": n,
            "total_directed_edges": m,
            "weak_component_count": int(weak_n),
            "largest_weak_nodes": weak_max,
            "largest_weak_fraction": round(
                weak_max/n, 6
            ),
            "strong_component_count": int(strong_n),
            "largest_strong_nodes": strong_max,
            "largest_strong_fraction": round(
                strong_max/n, 6
            ),
        }

        if city == "london":
            station_file = (
                ROOT /
                "results/tables/london_station_road_snap.csv"
            )

            if station_file.exists():
                station_ids = []

                with station_file.open(
                    newline="", encoding="utf-8-sig"
                ) as f:
                    for row in csv.DictReader(f):
                        try:
                            station_ids.append(
                                int(row["nearest_osm_node_id"])
                            )
                        except (
                            KeyError, TypeError, ValueError
                        ):
                            pass

                targets = set(station_ids)

                # Identical ordered node index.
                lookup = {
                    int(osm_id): i
                    for i, (osm_id,) in enumerate(
                        db.execute(
                            "SELECT osm_id FROM road_nodes "
                            "ORDER BY osm_id"
                        )
                    )
                    if int(osm_id) in targets
                }

                indices = [
                    lookup[k]
                    for k in station_ids
                    if k in lookup
                ]

                result["stations_found_in_graph"] = (
                    len(indices)
                )

                result["stations_in_largest_weak"] = sum(
                    bool(weak_labels[i] == weak_largest)
                    for i in indices
                )

                result["stations_in_largest_strong"] = sum(
                    bool(strong_labels[i] == strong_largest)
                    for i in indices
                )

        return result

    finally:
        db.close()


def save_part(city, mode, result):
    folder = (
        ROOT / "results/tables/stage10c_parts"
    )
    folder.mkdir(parents=True, exist_ok=True)

    path = folder / f"{city}_{mode}.json"

    path.write_text(
        json.dumps(
            result, indent=2,
            ensure_ascii=False
        ) + "\n",
        encoding="utf-8"
    )


def aggregate():
    folder = (
        ROOT / "results/tables/stage10c_parts"
    )

    result = {
        "stage": "0.10C",
        "generated_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "graphs": {},
        "components": {},
        "synthetic_data_generated": False,
        "official_city_boundaries_applied": False,
        "turn_restrictions_modelled": False,
        "historical_travel_time_calibrated": False,
    }

    for city in (
        "london", "berlin",
        "seattle", "san_francisco"
    ):
        for mode, section in (
            ("build", "graphs"),
            ("quality", "components")
        ):
            path = folder / f"{city}_{mode}.json"

            if path.exists():
                value = json.loads(
                    path.read_text(encoding="utf-8")
                )
            else:
                value = {"status": "NOT_RUN"}

            result[section][city] = value

    REPORT.write_text(
        json.dumps(
            result, indent=2,
            ensure_ascii=False
        ) + "\n",
        encoding="utf-8"
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "task",
        choices=("build", "quality", "aggregate")
    )
    parser.add_argument("city", nargs="?")
    args = parser.parse_args()

    if args.task == "aggregate":
        aggregate()
        return

    allowed = (
        tuple(CITIES)
        if args.task == "build"
        else (*CITIES, "london")
    )

    if args.city not in allowed:
        parser.error("Unknown city")

    try:
        result = (
            build(args.city)
            if args.task == "build"
            else quality(args.city)
        )
    except Exception as exc:
        result = {
            "status": "FAILED",
            "error": (
                f"{type(exc).__name__}: {str(exc)[:350]}"
            )
        }

    save_part(args.city, args.task, result)

    print(
        f"[{args.city}] {args.task}: "
        f"{result['status']}",
        flush=True
    )


if __name__ == "__main__":
    main()
