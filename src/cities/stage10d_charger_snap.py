#!/usr/bin/env python3
"""FromNCharge: charger-to-road spatial audit."""

import csv
import hashlib
import json
import math
import re
import sqlite3
import statistics
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path("/home/msoylu/alper/FromNCharge")
CHARGE = ROOT / "data/raw/charging"
ROAD = ROOT / "data/processed/roads"
TABLES = ROOT / "results/tables"
REPORT = TABLES / "stage10d_charger_graph_audit.json"

EXPECTED_COUNTS = {
    "san_francisco": 3244,
    "seattle": 1814,
    "berlin": 4953,
    "london": 583,
}

SOURCES = {
    "san_francisco":
        CHARGE / "san_francisco/afdc_station_snapshot.json",
    "seattle":
        CHARGE / "seattle/afdc_station_snapshot.json",
    "berlin":
        CHARGE / "berlin/bna_charging_snapshot.csv",
    "london":
        CHARGE / "london/tfl_rapid_chargers.json",
}

GRAPHS = {
    "san_francisco":
        ROAD / "san_francisco/san_francisco_roads.sqlite3",
    "seattle":
        ROAD / "seattle/seattle_roads.sqlite3",
    "berlin":
        ROAD / "berlin/berlin_roads.sqlite3",
    "london":
        ROAD / "london/london_roads.sqlite3",
}


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(
            lambda: f.read(4 * 1024 * 1024), b""
        ):
            h.update(block)
    return h.hexdigest()


def normalize(value):
    value = unicodedata.normalize(
        "NFKD", str(value)
    ).casefold()
    return "".join(
        c for c in value
        if c.isalnum()
        and not unicodedata.combining(c)
    )


def number(value):
    try:
        if value is None or str(value).strip() == "":
            return None
        result = float(
            str(value).strip().replace(",", ".")
        )
        return result if math.isfinite(result) else None
    except (ValueError, TypeError):
        return None


def coordinate(lat, lon):
    a = number(lat)
    b = number(lon)

    if (
        a is None or b is None
        or not (-90 <= a <= 90)
        or not (-180 <= b <= 180)
    ):
        return None

    return a, b


def us_rows(city):
    payload = json.loads(
        SOURCES[city].read_text(encoding="utf-8")
    )

    for item in payload["fuel_stations"]:
        yield {
            "source_id": "AFDC:" + str(item["id"]),
            "coords": coordinate(
                item.get("latitude"),
                item.get("longitude")
            ),
            "source_type": "AFDC station",
            "access": str(
                item.get("access_code") or "unknown"
            ),
            "status": str(
                item.get("status_code") or "unknown"
            ),
            "dc_ports": number(
                item.get("ev_dc_fast_num")
            ),
            "ac_ports": number(
                item.get("ev_level2_evse_num")
            ),
            "power_kw": None,
            "commission_date":
                item.get("open_date") or "",
            "access_candidate": (
                item.get("access_code") == "public"
                and item.get("status_code") == "E"
            ),
        }


def berlin_rows():
    with SOURCES["berlin"].open(
        "r",
        encoding="utf-8-sig",
        errors="replace",
        newline=""
    ) as f:

        reader = csv.reader(f, delimiter=";")
        index = None

        for line_number, row in enumerate(reader, 1):
            if index is None:
                labels = [
                    normalize(value) for value in row
                ]

                if (
                    len(row) > 15
                    and {
                        "ort", "bundesland",
                        "breitengrad", "langengrad"
                    }.issubset(labels)
                ):
                    index = {
                        label: i
                        for i, label in enumerate(labels)
                        if label
                        and label not in labels[:i]
                    }
                continue

            def field(name):
                i = index.get(normalize(name))
                return (
                    row[i].strip()
                    if i is not None and i < len(row)
                    else ""
                )

            if (
                normalize(field("Ort")) != "berlin"
                and normalize(field("Bundesland")) != "berlin"
            ):
                continue

            yield {
                "source_id":
                    f"BNA:csv_row_{line_number}",
                "coords": coordinate(
                    field("Breitengrad"),
                    field("Längengrad")
                ),
                "source_type":
                    field("Art der Ladeeinrichtung")
                    or "BNA charging equipment",
                "access": "public_registry",
                "status": "not_live_verified",
                "dc_ports": None,
                "ac_ports": None,
                "power_kw": number(
                    field("Anschlussleistung")
                ),
                "commission_date":
                    field("Inbetriebnahmedatum"),
                "access_candidate": False,
            }

        if index is None:
            raise ValueError(
                "Real BNA CSV header not detected"
            )


def london_rows():
    payload = json.loads(
        SOURCES["london"].read_text(encoding="utf-8")
    )

    for feature in payload["features"]:
        attrs = feature.get("attributes") or {}
        geometry = feature.get("geometry") or {}

        yield {
            "source_id":
                "GLA:" + str(attrs.get("objectid")),
            "coords": coordinate(
                geometry.get("y"),
                geometry.get("x")
            ),
            "source_type": str(
                attrs.get("charge_point_type")
                or "rapid charging layer"
            ),
            "access": "not_identified_in_layer",
            "status": "not_live_verified",
            "dc_ports": None,
            "ac_ports": None,
            "power_kw": number(
                attrs.get("power_output_estimate")
            ),
            "commission_date": str(
                attrs.get("commission_date") or ""
            ),
            "access_candidate": False,
        }


def haversine(lat1, lon1, lat2, lon2):
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)

    a = (
        math.sin(dp / 2) ** 2
        + math.cos(p1) * math.cos(p2)
        * math.sin(dl / 2) ** 2
    )
    return 12742017.6 * math.asin(
        min(1.0, math.sqrt(a))
    )


def nearest_node(db, lat, lon):
    best = None

    for radius_m in (100, 250, 500, 1000, 3000):
        dlat = radius_m / 110700.0
        dlon = radius_m / (
            111320.0 * max(
                0.1,
                abs(math.cos(math.radians(lat)))
            )
        )

        cursor = db.execute(
            """
            SELECT n.osm_id, n.lat, n.lon
            FROM node_rtree AS r
            JOIN road_nodes AS n
            ON n.osm_id = r.osm_id
            WHERE r.min_lon BETWEEN ? AND ?
              AND r.min_lat BETWEEN ? AND ?
            """,
            (
                lon - dlon, lon + dlon,
                lat - dlat, lat + dlat
            )
        )

        for osm_id, nlat, nlon in cursor:
            distance = haversine(
                lat, lon, nlat, nlon
            )

            if (
                best is None
                or distance < best[1]
            ):
                best = (
                    int(osm_id),
                    distance
                )

        if (
            best is not None
            and best[1] <= radius_m
        ):
            break

    return best


def verify_source(city):
    audit = json.loads(
        (
            TABLES / "stage08_charging_audit.json"
        ).read_text(encoding="utf-8")
    )

    expected = (
        audit["sources"][city].get("sha256")
    )
    actual = digest(SOURCES[city])

    if not expected or actual != expected:
        raise ValueError(
            "Charging source SHA256 mismatch"
        )

    return actual


def snap_city(city):
    source_checksum = verify_source(city)
    graph = GRAPHS[city]

    if not graph.is_file():
        raise FileNotFoundError(graph)

    generators = {
        "san_francisco": lambda: us_rows(city),
        "seattle": lambda: us_rows(city),
        "berlin": berlin_rows,
        "london": london_rows,
    }

    output = TABLES / (
        city + "_charging_road_snap.csv"
    )
    temporary = output.with_suffix(".csv.part")

    db = sqlite3.connect(
        f"file:{graph}?mode=ro",
        uri=True
    )
    db.execute("PRAGMA query_only=ON")

    columns = [
        "source_id", "source_type",
        "latitude", "longitude",
        "access_code", "source_status",
        "analysis_access_candidate",
        "ac_ports", "dc_ports",
        "power_kw", "commission_date",
        "nearest_osm_node_id",
        "straight_line_snap_m",
        "snap_quality",
    ]

    counts = Counter()
    distances = []
    seen = set()
    examples = []

    try:
        tables = {
            row[0] for row in db.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table'"
            )
        }

        if not {
            "road_nodes", "road_edges", "node_rtree"
        }.issubset(tables):
            raise RuntimeError(
                "Unexpected road graph schema"
            )

        with temporary.open(
            "w", newline="", encoding="utf-8"
        ) as handle:
            writer = csv.DictWriter(
                handle, fieldnames=columns
            )
            writer.writeheader()

            for item in generators[city]():
                counts["source_rows"] += 1

                identifier = item["source_id"]

                if identifier in seen:
                    counts["duplicate_ids"] += 1

                seen.add(identifier)
                coords = item["coords"]
                node = None

                if coords is None:
                    counts["invalid_coordinates"] += 1
                    quality = "INVALID_COORDINATES"

                else:
                    counts["valid_coordinates"] += 1
                    node = nearest_node(
                        db, *coords
                    )

                    if node is None:
                        quality = "NO_NODE_WITHIN_3KM"
                        counts["not_snapped"] += 1
                    else:
                        distance = node[1]
                        distances.append(distance)

                        if distance <= 150:
                            quality = "LE_150M"
                        elif distance <= 500:
                            quality = "LE_500M"
                        else:
                            quality = "GT_500M"

                        counts["snapped"] += 1
                        counts[quality] += 1

                        if (
                            distance > 500
                            and len(examples) < 8
                        ):
                            examples.append({
                                "id": identifier,
                                "distance_m":
                                    round(distance, 1)
                            })

                if item["access_candidate"]:
                    counts["us_public_available"] += 1

                writer.writerow({
                    "source_id": identifier,
                    "source_type": item["source_type"],
                    "latitude":
                        coords[0] if coords else "",
                    "longitude":
                        coords[1] if coords else "",
                    "access_code": item["access"],
                    "source_status": item["status"],
                    "analysis_access_candidate":
                        int(item["access_candidate"]),
                    "ac_ports":
                        item["ac_ports"]
                        if item["ac_ports"] is not None
                        else "",
                    "dc_ports":
                        item["dc_ports"]
                        if item["dc_ports"] is not None
                        else "",
                    "power_kw":
                        item["power_kw"]
                        if item["power_kw"] is not None
                        else "",
                    "commission_date":
                        item["commission_date"],
                    "nearest_osm_node_id":
                        node[0] if node else "",
                    "straight_line_snap_m":
                        round(node[1], 2)
                        if node else "",
                    "snap_quality": quality,
                })

                if counts["source_rows"] % 2000 == 0:
                    print(
                        f"[LIVE] {city}: "
                        f"{counts['source_rows']:,} records",
                        flush=True
                    )

        if counts["source_rows"] != EXPECTED_COUNTS[city]:
            raise ValueError(
                "Record count mismatch: "
                f"{counts['source_rows']} != "
                f"{EXPECTED_COUNTS[city]}"
            )

        temporary.replace(output)

    finally:
        temporary.unlink(missing_ok=True)
        db.close()

    return {
        "status": "SNAP_AUDITED",
        "source_sha256": source_checksum,
        "source_rows": counts["source_rows"],
        "duplicate_source_ids":
            counts["duplicate_ids"],
        "valid_coordinates":
            counts["valid_coordinates"],
        "invalid_coordinates":
            counts["invalid_coordinates"],
        "snapped_within_3km": counts["snapped"],
        "not_snapped": counts["not_snapped"],
        "within_150m": counts["LE_150M"],
        "within_500m":
            counts["LE_150M"] + counts["LE_500M"],
        "over_500m": counts["GT_500M"],
        "median_m": (
            round(statistics.median(distances), 2)
            if distances else None
        ),
        "max_m": (
            round(max(distances), 2)
            if distances else None
        ),
        "public_available_us_station_candidates": (
            counts["us_public_available"]
            if city in ("san_francisco", "seattle")
            else None
        ),
        "over_500m_examples": examples,
        "csv_file": str(
            output.relative_to(ROOT)
        ),
        "csv_sha256": digest(output),
        "routing_access_validated": False,
        "live_availability_validated": False,
    }


def audit_london_incidents():
    source = (
        ROOT / "data/processed/london/"
        "london_linked.sqlite3"
    )

    if not source.exists():
        return {
            "status": "MISSING_SQLITE"
        }

    db = sqlite3.connect(
        f"file:{source}?mode=ro",
        uri=True
    )

    try:
        entries = [
            (row[0], row[1])
            for row in db.execute(
                "SELECT name,type FROM sqlite_master "
                "WHERE type IN ('table','view') "
                "AND name NOT LIKE 'sqlite_%'"
            )
        ]

        table = next(
            (
                name for name, kind in entries
                if kind == "table"
                and name.lower() == "incidents"
            ),
            None
        )

        if table is None:
            return {
                "status": "INCIDENT_TABLE_NOT_FOUND",
                "tables_and_views": entries,
            }

        quoted = '"' + table.replace('"', '""') + '"'

        columns = [
            row[1]
            for row in db.execute(
                f"PRAGMA table_info({quoted})"
            )
        ]

        def identify(possible):
            choices = [
                col for col in columns
                if normalize(col) in possible
            ]
            return (
                choices[0]
                if len(choices) == 1
                else None
            )

        return {
            "status": "SCHEMA_INSPECTED",
            "table": table,
            "total_rows": db.execute(
                f"SELECT COUNT(*) FROM {quoted}"
            ).fetchone()[0],
            "latitude_column": identify({
                "latitude", "lat",
                "latitudewgs84", "incidentlatitude"
            }),
            "longitude_column": identify({
                "longitude", "lon", "lng",
                "longitudewgs84", "incidentlongitude"
            }),
            "incident_id_column": identify({
                "incidentnumber", "incidentid"
            }),
            "date_or_year_column": identify({
                "dateofcall", "incidentdate",
                "date", "year",
                "calyear", "calendaryear"
            }),
            "all_columns": columns,
            "incident_snapping_started": False,
        }

    finally:
        db.close()


def main():
    TABLES.mkdir(parents=True, exist_ok=True)

    report = {
        "project": "FromNCharge",
        "stage": "0.10D",
        "generated_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "charger_snap": {},
        "london_incident_schema": None,
        "synthetic_records_created": False,
        "raw_files_modified": False,
        "existing_road_graphs_modified": False,
        "official_city_boundaries_applied": False,
        "real_time_charger_occupancy_known": False,
    }

    for city in (
        "london", "berlin",
        "seattle", "san_francisco"
    ):
        try:
            result = snap_city(city)
        except Exception as exc:
            result = {
                "status": "FAILED",
                "error": (
                    f"{type(exc).__name__}: {exc}"
                )[:300]
            }

        report["charger_snap"][city] = result

        print(
            "[LIVE]", city, result["status"],
            flush=True
        )

        REPORT.write_text(
            json.dumps(
                report, indent=2,
                ensure_ascii=False
            ) + "\n",
            encoding="utf-8"
        )

    try:
        report["london_incident_schema"] = (
            audit_london_incidents()
        )
    except Exception as exc:
        report["london_incident_schema"] = {
            "status": "FAILED",
            "error": (
                f"{type(exc).__name__}: {exc}"
            )[:300]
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
