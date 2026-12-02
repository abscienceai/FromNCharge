#!/usr/bin/env python3
"""FromNCharge Stage 0.5: London relational data build."""

import csv
import hashlib
import json
import math
import re
import sqlite3
import zipfile

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path("/home/msoylu/alper/FromNCharge")
RAW = ROOT / "data/raw/london"

DEST = (
    ROOT / "data/processed/london/"
    "london_linked.sqlite3"
)

REPORT = (
    ROOT / "results/tables/"
    "london_relational_audit.json"
)

SOURCE_REPORT = (
    ROOT / "results/tables/"
    "london_source_audit.json"
)

NS = (
    "{http://schemas.openxmlformats.org/"
    "spreadsheetml/2006/main}"
)

COLUMNS = {
    1: "IncidentNumber",
    2: "DateOfCall",
    3: "CalYear",
    6: "IncidentGroup",
    7: "StopCodeDescription",
    8: "SpecialServiceType",
    17: "IncGeo_BoroughName",
    26: "Latitude",
    27: "Longitude",
}


def sha256(path):
    digest = hashlib.sha256()

    with path.open("rb") as handle:
        for chunk in iter(
            lambda: handle.read(1024 * 1024),
            b""
        ):
            digest.update(chunk)

    return digest.hexdigest()


def check_sources(paths):
    manifest = json.loads(
        SOURCE_REPORT.read_text(encoding="utf-8")
    )

    lookup = {
        x["source_id"]: x
        for x in manifest["sources"]
    }

    source_names = [
        ("lfb_mobilisations_2025_plus", paths[0]),
        ("lfb_incidents_2024_plus", paths[1])
    ]

    result = {}

    for source_id, path in source_names:
        if not path.is_file():
            raise RuntimeError(
                f"Missing source: {path}"
            )

        actual = sha256(path)
        expected = lookup[source_id]["sha256"]

        if actual != expected:
            raise RuntimeError(
                f"SHA256 mismatch: {path.name}"
            )

        result[source_id] = actual

    return result


def column_index(reference):
    match = re.match(
        r"^([A-Z]+)\d+$",
        reference
    )

    if not match:
        return None

    index = 0

    for char in match.group(1):
        index = index * 26 + ord(char) - 64

    return index


def worksheet_rows(archive, sheet):
    with archive.open(sheet) as handle:
        iterator = ET.iterparse(
            handle,
            events=("start", "end")
        )

        _, root = next(iterator)
        row_number = 0

        for event, element in iterator:
            if (
                event != "end"
                or element.tag != NS + "row"
            ):
                continue

            row_number += 1
            cells = {}

            for cell in element.iter(NS + "c"):
                index = column_index(
                    cell.attrib.get("r", "")
                )

                if index not in COLUMNS:
                    continue

                kind = cell.attrib.get("t", "")

                if kind == "inlineStr":
                    inline = cell.find(NS + "is")

                    value = (
                        "".join(
                            x.text or ""
                            for x in inline.iter(NS + "t")
                        )
                        if inline is not None
                        else ""
                    )
                else:
                    node = cell.find(NS + "v")
                    value = (
                        node.text
                        if node is not None
                        else ""
                    )

                cells[index] = (kind, value)

            yield row_number, cells

            element.clear()

            if row_number % 750 == 0:
                root.clear()


def shared_strings(archive, sheet):
    needed = set()

    for _, row in worksheet_rows(
        archive, sheet
    ):
        for kind, value in row.values():
            if kind == "s" and value:
                needed.add(int(value))

    if not needed:
        return {}

    member = "xl/sharedStrings.xml"

    if member not in archive.namelist():
        raise RuntimeError(
            "Shared strings missing"
        )

    found = {}

    with archive.open(member) as handle:
        iterator = ET.iterparse(
            handle,
            events=("start", "end")
        )

        _, root = next(iterator)
        index = 0

        for event, element in iterator:
            if (
                event != "end"
                or element.tag != NS + "si"
            ):
                continue

            if index in needed:
                found[index] = "".join(
                    part.text or ""
                    for part in element.iter(
                        NS + "t"
                    )
                )

            index += 1
            element.clear()

            if index % 2000 == 0:
                root.clear()

    if len(found) != len(needed):
        raise RuntimeError(
            "Unresolved shared strings"
        )

    return found


def get_value(row, position, lookup):
    kind, raw = row.get(
        position, ("", "")
    )

    if raw is None:
        return ""

    if kind == "s":
        return lookup[int(raw)].strip()

    return str(raw).strip()


def number(value):
    if not value:
        return None

    if value.upper() == "NULL":
        return None

    try:
        result = float(value)

        if math.isfinite(result):
            return result

    except ValueError:
        pass

    return None


def create_tables(db):
    db.executescript("""
    PRAGMA synchronous=NORMAL;

    CREATE TABLE incidents (
        incident_number TEXT PRIMARY KEY,
        date_of_call_raw TEXT,
        cal_year TEXT,
        incident_group TEXT,
        stop_code TEXT,
        special_service_type TEXT,
        borough TEXT,
        lat REAL,
        lon REAL,
        has_valid_coordinates INTEGER NOT NULL,
        outside_london_bbox INTEGER NOT NULL
    );

    CREATE TABLE mobilisations (
        source_csv_row INTEGER PRIMARY KEY,
        mobilisation_id TEXT NOT NULL,
        incident_number TEXT NOT NULL,
        cal_year TEXT,
        resource_code TEXT,
        station_name TEXT,
        date_time_mobilised TEXT,
        date_time_arrived TEXT,
        turnout_s REAL,
        travel_s REAL,
        attendance_s REAL,
        row_signature TEXT NOT NULL,
        exact_repeated_row INTEGER NOT NULL
    );

    CREATE TABLE conflicting_mobilisation_ids (
        mobilisation_id TEXT PRIMARY KEY
    );
    """)


def import_incidents(db, path):
    with zipfile.ZipFile(path) as archive:
        sheets = [
            name
            for name in archive.namelist()
            if re.fullmatch(
                r"xl/worksheets/sheet\d+\.xml",
                name
            )
        ]

        if len(sheets) != 1:
            raise RuntimeError(
                "Expected exactly one worksheet"
            )

        sheet = sheets[0]
        lookup = shared_strings(
            archive, sheet
        )

        count = 0

        for row_number, row in worksheet_rows(
            archive, sheet
        ):
            if row_number == 1:
                for position, expected in COLUMNS.items():
                    actual = get_value(
                        row, position, lookup
                    )

                    if actual != expected:
                        raise RuntimeError(
                            f"Unexpected header "
                            f"{position}: {actual}"
                        )

                continue

            incident_id = get_value(
                row, 1, lookup
            )

            if not incident_id:
                raise RuntimeError(
                    f"Missing incident ID "
                    f"at Excel row {row_number}"
                )

            lat = number(
                get_value(row, 26, lookup)
            )

            lon = number(
                get_value(row, 27, lookup)
            )

            valid = int(
                lat is not None
                and lon is not None
                and -90 <= lat <= 90
                and -180 <= lon <= 180
            )

            if not valid:
                lat = None
                lon = None

            # Geographic sanity flag only.
            # Records are not removed.
            outside = int(
                bool(valid)
                and not (
                    51.2 <= lat <= 51.75
                    and -0.65 <= lon <= 0.45
                )
            )

            try:
                db.execute(
                    "INSERT INTO incidents "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        incident_id,
                        get_value(row, 2, lookup),
                        get_value(row, 3, lookup),
                        get_value(row, 6, lookup),
                        get_value(row, 7, lookup),
                        get_value(row, 8, lookup),
                        get_value(row, 17, lookup),
                        lat,
                        lon,
                        valid,
                        outside,
                    )
                )

            except sqlite3.IntegrityError as exc:
                raise RuntimeError(
                    "Duplicate incident ID: "
                    + incident_id
                ) from exc

            count += 1

    return count


def import_mobilisations(db, path):
    seen = set()
    total = 0
    exact_repeats = 0

    with path.open(
        "r",
        encoding="utf-8-sig",
        newline=""
    ) as handle:

        reader = csv.DictReader(handle)

        required = {
            "ResourceMobilisationId",
            "IncidentNumber",
            "CalYear",
            "Resource_Code",
            "DeployedFromStation_Name",
            "DateAndTimeMobilised",
            "DateAndTimeArrived",
            "TurnoutTimeSeconds",
            "TravelTimeSeconds",
            "AttendanceTimeSeconds",
        }

        if not required.issubset(
            set(reader.fieldnames or [])
        ):
            raise RuntimeError(
                "Unexpected mobilisation CSV schema"
            )

        for source_row, row in enumerate(
            reader, start=2
        ):
            signature = hashlib.blake2b(
                "\x1f".join(
                    row.get(field, "") or ""
                    for field in reader.fieldnames
                ).encode("utf-8"),
                digest_size=16
            ).hexdigest()

            repeated = int(
                signature in seen
            )

            seen.add(signature)

            db.execute(
                "INSERT INTO mobilisations "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    source_row,
                    row["ResourceMobilisationId"].strip(),
                    row["IncidentNumber"].strip(),
                    row["CalYear"].strip(),
                    row["Resource_Code"].strip(),
                    row["DeployedFromStation_Name"].strip(),
                    row["DateAndTimeMobilised"].strip(),
                    row["DateAndTimeArrived"].strip(),
                    number(
                        row["TurnoutTimeSeconds"].strip()
                    ),
                    number(
                        row["TravelTimeSeconds"].strip()
                    ),
                    number(
                        row["AttendanceTimeSeconds"].strip()
                    ),
                    signature,
                    repeated
                )
            )

            total += 1
            exact_repeats += repeated

    return total, exact_repeats


def count(db, sql):
    return db.execute(sql).fetchone()[0]


def create_analysis_view(db):
    db.executescript("""
    CREATE INDEX idx_m_inc
    ON mobilisations(incident_number);

    CREATE INDEX idx_m_mid
    ON mobilisations(mobilisation_id);

    INSERT INTO conflicting_mobilisation_ids
    SELECT mobilisation_id
    FROM mobilisations
    GROUP BY mobilisation_id
    HAVING COUNT(DISTINCT row_signature) > 1;

    CREATE VIEW strict_spatial_calibration AS
    SELECT
        m.source_csv_row,
        m.incident_number,
        m.mobilisation_id,
        m.cal_year,
        m.station_name,
        m.resource_code,
        m.turnout_s,
        m.travel_s,
        m.attendance_s,
        i.incident_group,
        i.special_service_type,
        i.borough,
        i.lat,
        i.lon

    FROM mobilisations m

    JOIN incidents i
        ON i.incident_number = m.incident_number

    LEFT JOIN conflicting_mobilisation_ids c
        ON c.mobilisation_id = m.mobilisation_id

    WHERE m.exact_repeated_row = 0
      AND c.mobilisation_id IS NULL
      AND m.cal_year = i.cal_year
      AND i.has_valid_coordinates = 1
      AND m.turnout_s IS NOT NULL
      AND m.travel_s IS NOT NULL
      AND m.attendance_s IS NOT NULL
      AND m.turnout_s >= 0
      AND m.travel_s >= 0
      AND m.attendance_s >= 0
      AND ABS(
          m.attendance_s
          - m.turnout_s
          - m.travel_s
      ) <= 1;
    """)


def calculate_metrics(
    db, incident_rows, mobilisation_rows, repeats
):
    metrics = {
        "incident_rows": incident_rows,
        "mobilisation_rows": mobilisation_rows,
        "exact_repeated_rows": repeats,
    }

    queries = {
        "unique_mobilisation_ids": """
            SELECT COUNT(DISTINCT mobilisation_id)
            FROM mobilisations
        """,

        "conflicting_mobilisation_ids": """
            SELECT COUNT(*)
            FROM conflicting_mobilisation_ids
        """,

        "rows_with_conflicting_ids": """
            SELECT COUNT(*)
            FROM mobilisations m
            JOIN conflicting_mobilisation_ids c
            USING(mobilisation_id)
        """,

        "geocoded_incidents": """
            SELECT COUNT(*)
            FROM incidents
            WHERE has_valid_coordinates=1
        """,

        "geocoded_outside_broad_bbox": """
            SELECT COUNT(*)
            FROM incidents
            WHERE outside_london_bbox=1
        """,

        "matched_mobilisation_rows": """
            SELECT COUNT(*)
            FROM mobilisations m
            JOIN incidents i
            USING(incident_number)
        """,

        "matched_unique_incidents": """
            SELECT COUNT(DISTINCT m.incident_number)
            FROM mobilisations m
            JOIN incidents i
            USING(incident_number)
        """,

        "matched_geocoded_unique_incidents": """
            SELECT COUNT(DISTINCT m.incident_number)
            FROM mobilisations m
            JOIN incidents i
            USING(incident_number)
            WHERE i.has_valid_coordinates=1
        """,

        "year_mismatched_linked_rows": """
            SELECT COUNT(*)
            FROM mobilisations m
            JOIN incidents i
            USING(incident_number)
            WHERE m.cal_year != i.cal_year
        """,

        "strict_spatial_calibration_rows": """
            SELECT COUNT(*)
            FROM strict_spatial_calibration
        """,

        "strict_spatial_calibration_unique_incidents": """
            SELECT COUNT(DISTINCT incident_number)
            FROM strict_spatial_calibration
        """
    }

    for name, query in queries.items():
        metrics[name] = count(db, query)

    metrics["strict_rows_by_year"] = dict(
        db.execute("""
            SELECT cal_year, COUNT(*)
            FROM strict_spatial_calibration
            GROUP BY cal_year
        """).fetchall()
    )

    metrics["strict_rows_by_incident_group"] = dict(
        db.execute("""
            SELECT incident_group, COUNT(*)
            FROM strict_spatial_calibration
            GROUP BY incident_group
        """).fetchall()
    )

    return metrics


def main():
    DEST.parent.mkdir(
        parents=True, exist_ok=True
    )
    REPORT.parent.mkdir(
        parents=True, exist_ok=True
    )

    paths = [
        RAW / "LFB_mobilisations_2025_plus.csv",
        RAW / "LFB_incidents_2024_plus.xlsx",
    ]

    checksums = check_sources(paths)

    temporary = DEST.with_suffix(
        ".sqlite3.tmp"
    )

    if temporary.exists():
        temporary.unlink()

    try:
        db = sqlite3.connect(temporary)

        try:
            create_tables(db)

            db.execute("BEGIN")

            incident_rows = import_incidents(
                db, paths[1]
            )

            mobilisation_rows, repeats = (
                import_mobilisations(db, paths[0])
            )

            db.commit()

            create_analysis_view(db)

            metrics = calculate_metrics(
                db,
                incident_rows,
                mobilisation_rows,
                repeats
            )

            db.commit()

            integrity = db.execute(
                "PRAGMA quick_check"
            ).fetchone()[0]

            if integrity != "ok":
                raise RuntimeError(
                    f"SQLite integrity: {integrity}"
                )

        finally:
            db.close()

        temporary.replace(DEST)

    except Exception:
        temporary.unlink(missing_ok=True)
        raise

    result = {
        "project": "FromNCharge",
        "stage": "0.5",
        "generated_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "source_sha256": checksums,
        "sqlite_file": str(
            DEST.relative_to(ROOT)
        ),
        "source_records_modified": False,
        "synthetic_data_generated": False,
        "interpretation": (
            "Strict subset supports spatial "
            "response-time calibration, not "
            "observed mission completion."
        ),
        "metrics": metrics,
    }

    REPORT.write_text(
        json.dumps(
            result,
            indent=2,
            ensure_ascii=False
        ) + "\n",
        encoding="utf-8"
    )

    print("LONDON_RELATIONAL_AUDIT_OK")


if __name__ == "__main__":
    main()
