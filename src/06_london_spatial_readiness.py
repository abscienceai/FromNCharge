#!/usr/bin/env python3

import csv
import hashlib
import json
import re
import sqlite3
import unicodedata
import zipfile

from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET

ROOT = Path("/home/msoylu/alper/FromNCharge")
DB = ROOT / "data/processed/london/london_linked.sqlite3"
RAW = ROOT / "data/raw/london"
OUT = ROOT / "results/tables/london_spatial_readiness.json"

STATION_URL = (
    "https://assets.publishing.service.gov.uk/"
    "media/6a5e777813cf36b2315a5ee8/Stations.ods"
)

ODS_FILE = RAW / "england_fire_stations_2025_official.ods"

TN = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
TX = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
ON = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"


def normalize(value):
    value = unicodedata.normalize("NFKD", str(value))
    value = "".join(
        c for c in value if not unicodedata.combining(c)
    )
    value = value.casefold().strip()
    value = re.sub(r"\bfire station$", "", value).strip()
    return re.sub(r"[^a-z0-9]+", "", value)


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def fetch_official_stations():
    if ODS_FILE.exists():
        status = "preserved_local_snapshot"
    else:
        request = Request(
            STATION_URL,
            headers={"User-Agent": "FromNCharge-Research/0.6"}
        )
        temporary = ODS_FILE.with_suffix(".ods.part")
        total = 0

        try:
            with urlopen(request, timeout=45) as response:
                with temporary.open("wb") as f:
                    while True:
                        block = response.read(1024 * 1024)
                        if not block:
                            break
                        total += len(block)
                        if total > 15_000_000:
                            raise ValueError("Unexpected source size")
                        f.write(block)

            with zipfile.ZipFile(temporary) as archive:
                if "content.xml" not in archive.namelist():
                    raise ValueError("Invalid ODS content")

            temporary.replace(ODS_FILE)
            status = "downloaded"

        except Exception:
            temporary.unlink(missing_ok=True)
            raise

    with zipfile.ZipFile(ODS_FILE) as archive:
        if "content.xml" not in archive.namelist():
            raise ValueError("ODS content.xml missing")

    return {
        "status": status,
        "source_url": STATION_URL,
        "sha256": sha256(ODS_FILE),
        "size_bytes": ODS_FILE.stat().st_size,
        "source_snapshot_date": "2025-12-31",
    }


def read_ods():
    with zipfile.ZipFile(ODS_FILE) as archive:
        root = ET.fromstring(archive.read("content.xml"))

    sheets = []
    station_rows = []
    header_found = False

    for table in root.iter(TN + "table"):
        name = table.attrib.get(TN + "name", "unnamed")
        rows = []

        for row in table.iter(TN + "table-row"):
            values = []

            for cell in row:
                if cell.tag not in (
                    TN + "table-cell",
                    TN + "covered-table-cell"
                ):
                    continue

                pieces = [
                    "".join(p.itertext())
                    for p in cell.iter(TX + "p")
                ]

                value = " ".join(pieces).strip()

                if not value:
                    value = cell.attrib.get(
                        ON + "value", ""
                    )

                repeat = int(
                    cell.attrib.get(
                        TN + "number-columns-repeated", "1"
                    )
                )

                values.extend(
                    [value] * min(repeat, max(0, 60-len(values)))
                )

                if len(values) >= 60:
                    break

            if any(v for v in values):
                rows.append(values)

        sheets.append({
            "sheet_name": name,
            "nonempty_rows": len(rows),
            "first_three_rows": [
                r[:14] for r in rows[:3]
            ],
        })

        for index, row in enumerate(rows):
            headers = [normalize(v) for v in row]

            if (
                "stationname" in headers
                and "frsname" in headers
            ):
                header_found = True

                positions = {
                    label: headers.index(label)
                    for label in (
                        "stationname",
                        "frsname"
                    )
                }

                for label in (
                    "stationlatitude",
                    "stationlongitude",
                    "stationpostcode"
                ):
                    if label in headers:
                        positions[label] = headers.index(label)

                for data in rows[index+1:]:
                    def get(label):
                        col = positions.get(label)
                        if col is None or col >= len(data):
                            return ""
                        return str(data[col]).strip()

                    station_name = get("stationname")
                    frs = get("frsname")

                    if not station_name:
                        continue

                    if "london" not in frs.casefold():
                        continue

                    station_rows.append({
                        "station_name": station_name,
                        "frs": frs,
                        "lat": get("stationlatitude"),
                        "lon": get("stationlongitude"),
                        "postcode": get("stationpostcode"),
                    })

                break

        if header_found:
            break

    return {
        "sheets": sheets,
        "header_found": header_found,
        "london_station_rows": station_rows,
    }


def audit_database():
    if not DB.exists():
        raise FileNotFoundError(DB)

    db = sqlite3.connect(
        f"file:{DB}?mode=ro",
        uri=True
    )

    try:
        integrity = db.execute(
            "PRAGMA quick_check"
        ).fetchone()[0]

        if integrity != "ok":
            raise RuntimeError(
                f"SQLite integrity check: {integrity}"
            )

        def scalar(query):
            return db.execute(query).fetchone()[0]

        metrics = {}

        metrics["all_incidents"] = scalar(
            "SELECT COUNT(*) FROM incidents"
        )

        metrics["all_mobilisations"] = scalar(
            "SELECT COUNT(*) FROM mobilisations"
        )

        metrics["strict_rows"] = scalar(
            "SELECT COUNT(*) FROM strict_spatial_calibration"
        )

        metrics["strict_unique_incidents"] = scalar(
            "SELECT COUNT(DISTINCT incident_number) "
            "FROM strict_spatial_calibration"
        )

        metrics["strict_outside_bbox_rows"] = scalar("""
            SELECT COUNT(*)
            FROM strict_spatial_calibration s
            JOIN incidents i
              ON s.incident_number = i.incident_number
            WHERE i.outside_london_bbox = 1
        """)

        metrics["strict_inside_bbox_rows"] = (
            metrics["strict_rows"]
            - metrics["strict_outside_bbox_rows"]
        )

        metrics["strict_distinct_station_names"] = scalar(
            "SELECT COUNT(DISTINCT station_name) "
            "FROM strict_spatial_calibration"
        )

        metrics["all_distinct_station_names"] = scalar(
            "SELECT COUNT(DISTINCT station_name) "
            "FROM mobilisations"
        )

        group_rows = db.execute("""
            SELECT
                COALESCE(incident_group, '<NULL>'),
                COUNT(*),
                SUM(has_valid_coordinates),
                SUM(
                    CASE
                    WHEN has_valid_coordinates = 1
                     AND outside_london_bbox = 0
                    THEN 1 ELSE 0 END
                )
            FROM incidents
            GROUP BY incident_group
            ORDER BY COUNT(*) DESC
        """).fetchall()

        metrics["incidents_by_group"] = [
            {
                "group": name,
                "total": total,
                "geocoded": geocoded,
                "inside_bbox": inside,
                "geocoded_pct": round(
                    geocoded * 100 / total, 2
                ) if total else None,
            }
            for name, total, geocoded, inside
            in group_rows
        ]

        strict_groups = db.execute("""
            SELECT
                COALESCE(incident_group, '<NULL>'),
                COUNT(*),
                COUNT(DISTINCT incident_number)
            FROM strict_spatial_calibration
            GROUP BY incident_group
            ORDER BY COUNT(*) DESC
        """).fetchall()

        metrics["strict_by_group"] = [
            {
                "group": name,
                "rows": rows,
                "unique_incidents": incidents,
            }
            for name, rows, incidents in strict_groups
        ]

        station_counts = db.execute("""
            SELECT station_name, COUNT(*)
            FROM mobilisations
            GROUP BY station_name
            ORDER BY COUNT(*) DESC
        """).fetchall()

        metrics["top_10_deployed_stations"] = [
            {"name": name, "rows": count}
            for name, count in station_counts[:10]
        ]

        coordinate_clusters = db.execute("""
            SELECT lat, lon, COUNT(*) AS n
            FROM incidents
            WHERE has_valid_coordinates = 1
            GROUP BY lat, lon
            ORDER BY n DESC
            LIMIT 5
        """).fetchall()

        metrics["top_coordinate_repeat_counts"] = [
            count for _, _, count in coordinate_clusters
        ]

        metrics["unique_coordinate_pairs"] = scalar("""
            SELECT COUNT(*)
            FROM (
                SELECT lat, lon
                FROM incidents
                WHERE has_valid_coordinates = 1
                GROUP BY lat, lon
            )
        """)

    finally:
        db.close()

    return metrics, station_counts


def audit_deployment_types():
    path = RAW / "LFB_mobilisations_2025_plus.csv"
    counts = Counter()
    total = 0

    with path.open(
        "r", encoding="utf-8-sig", newline=""
    ) as f:
        reader = csv.DictReader(f)

        if "DeployedFromLocation" not in (
            reader.fieldnames or []
        ):
            raise ValueError(
                "DeployedFromLocation column missing"
            )

        for row in reader:
            total += 1
            value = (
                row["DeployedFromLocation"] or ""
            ).strip()
            counts[value or "<BLANK>"] += 1

    return {
        "rows": total,
        "deployment_types": counts.most_common(),
    }


def station_matching(official_rows, station_counts):
    lookup = defaultdict(list)

    for item in official_rows:
        key = normalize(item["station_name"])
        lookup[key].append(item)

    matched_names = 0
    matched_rows = 0
    ambiguous_names = []
    unmatched_names = []

    for name, row_count in station_counts:
        candidates = lookup.get(normalize(name), [])

        if len(candidates) == 1:
            matched_names += 1
            matched_rows += row_count
        elif len(candidates) > 1:
            ambiguous_names.append(name)
        else:
            unmatched_names.append({
                "name": name,
                "rows": row_count,
            })

    return {
        "official_london_station_rows": len(official_rows),
        "matched_unique_deployed_station_names":
            matched_names,
        "matched_mobilisation_rows": matched_rows,
        "ambiguous_station_names": ambiguous_names,
        "top_15_unmatched_station_names": sorted(
            unmatched_names,
            key=lambda x: x["rows"],
            reverse=True
        )[:15],
        "match_method": "normalized_name_exact",
        "coordinates_assigned_to_incidents": False,
    }


def main():
    metrics, station_counts = audit_database()
    deployments = audit_deployment_types()

    official = {
        "status": "not_attempted"
    }
    matching = None
    ods_preview = None

    try:
        official = fetch_official_stations()
        parsed = read_ods()

        ods_preview = parsed["sheets"]

        official["schema_detected"] = parsed[
            "header_found"
        ]

        matching = station_matching(
            parsed["london_station_rows"],
            station_counts
        )

    except Exception as exc:
        official["status"] = "unavailable_or_invalid"
        official["error"] = str(exc)

    report = {
        "project": "FromNCharge",
        "stage": "0.6",
        "generated_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "metrics": metrics,
        "deployment": deployments,
        "official_stations": official,
        "station_matching": matching,
        "ods_preview": ods_preview,
        "synthetic_records_generated": False,
        "source_incidents_modified": False,
        "spatial_routing_performed": False,
    }

    OUT.write_text(
        json.dumps(
            report,
            indent=2,
            ensure_ascii=False
        ) + "\n",
        encoding="utf-8"
    )

    print("STAGE_06_AUDIT_COMPLETED")


if __name__ == "__main__":
    main()
