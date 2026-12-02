#!/usr/bin/env python3
"""FromNCharge 0.11C: regional historical hazard extraction."""

import csv
import hashlib
import io
import json
import re
import zipfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path("/home/msoylu/alper/FromNCharge")
TABLES = ROOT / "results/tables"
RAW = ROOT / "data/raw/hazards"
REPORT = TABLES / "stage11c_regional_hazards.json"

EA = RAW / "london/ea_historic_flood_warnings.zip"
NOAA = TABLES / "stage11b_noaa_2025_washington_zones.csv"

T = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
O = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"

SEA_ZONES = {
    "SEATTLE AND VICINITY",
    "CITY OF SEATTLE",
}


def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(
            lambda: f.read(1024 * 1024), b""
        ):
            h.update(block)
    return h.hexdigest()


def verify_source():
    a = json.loads(
        (
            TABLES / "stage11a_historical_hazard_sources.json"
        ).read_text(encoding="utf-8")
    )

    expected = a["sources"]["ea_london"]["sha256"]

    if sha256(EA) != expected:
        raise ValueError(
            "Environment Agency ZIP checksum mismatch"
        )

    b = json.loads(
        (
            TABLES / "stage11b_hazard_content_audit.json"
        ).read_text(encoding="utf-8")
    )

    expected_noaa = b["sources"][
        "noaa_expanded"
    ]["zone_csv_sha256"]

    if sha256(NOAA) != expected_noaa:
        raise ValueError(
            "NOAA extracted CSV checksum mismatch"
        )


def save_csv(path, rows, columns):
    temporary = Path(str(path) + ".part")

    try:
        with temporary.open(
            "w",
            encoding="utf-8",
            newline=""
        ) as f:
            writer = csv.DictWriter(
                f, fieldnames=columns,
                extrasaction="ignore"
            )
            writer.writeheader()
            writer.writerows(rows)

        temporary.replace(path)

    finally:
        temporary.unlink(missing_ok=True)


def get_cell_text(cell):
    date = cell.attrib.get(
        O + "date-value", ""
    )

    if date:
        return date.strip()

    value = cell.attrib.get(
        O + "value", ""
    )

    if value:
        return value.strip()

    return " ".join(
        "".join(cell.itertext()).split()
    ).strip()


def first_five_cells(row):
    values = []

    for cell in row:
        if cell.tag not in (
            T + "table-cell",
            T + "covered-table-cell"
        ):
            continue

        repeat = int(
            cell.attrib.get(
                T + "number-columns-repeated", "1"
            )
        )

        if repeat < 1:
            raise ValueError(
                "Invalid repeated column count"
            )

        value = get_cell_text(cell)

        for _ in range(
            min(repeat, 5 - len(values))
        ):
            values.append(value)

        if len(values) >= 5:
            break

    return (values + [""] * 5)[:5]


def audit_flood():
    with zipfile.ZipFile(EA) as archive:
        members = [
            name for name in archive.namelist()
            if name.lower().endswith(".ods")
        ]

        if len(members) != 1:
            raise ValueError(
                "Environment Agency ODS not unique"
            )

        ods_bytes = archive.read(members[0])

    rows_2025 = []
    area_counts = Counter()
    type_counts = Counter()
    month_counts = Counter()
    london_candidates = []
    thames_candidates = []
    repeated_warning = 0
    rejected_dates = 0
    total_rows = 0
    headers = None

    with zipfile.ZipFile(
        io.BytesIO(ods_bytes)
    ) as workbook:
        with workbook.open("content.xml") as content:
            parser = ET.iterparse(
                content, events=("start", "end")
            )

            root = None

            for event, element in parser:
                if root is None and event == "start":
                    root = element

                if (
                    event != "end"
                    or element.tag != T + "table-row"
                ):
                    continue

                total_rows += 1
                cells = first_five_cells(element)

                if cells[0] == "DATE":
                    headers = cells
                    element.clear()
                    continue

                repeat = int(
                    element.attrib.get(
                        T + "number-rows-repeated", "1"
                    )
                )

                if repeat != 1 and cells[0].startswith(
                    "2025-"
                ):
                    repeated_warning += 1

                raw_date = cells[0]

                if not raw_date.startswith("2025-"):
                    element.clear()
                    continue

                try:
                    date = datetime.fromisoformat(
                        raw_date.replace("Z", "+00:00")
                    )

                except ValueError:
                    rejected_dates += 1
                    element.clear()
                    continue

                if date.year != 2025:
                    element.clear()
                    continue

                area, code, name, kind = cells[1:]

                record = {
                    "date_time": raw_date,
                    "area": area,
                    "code": code,
                    "warning_area_name": name,
                    "warning_type": kind,
                }

                rows_2025.append(record)
                area_counts[area] += 1
                type_counts[kind] += 1
                month_counts[
                    date.strftime("%Y-%m")
                ] += 1

                combined = (
                    area + " " + name
                ).casefold()

                if "london" in combined:
                    london_candidates.append(record)

                if "thames" in combined:
                    thames_candidates.append(record)

                element.clear()

                if total_rows % 10000 == 0:
                    print(
                        "[LIVE] EA rows inspected:",
                        total_rows,
                        flush=True
                    )

                if (
                    root is not None
                    and total_rows % 1000 == 0
                ):
                    root.clear()

    if headers is None:
        raise ValueError(
            "EA warning header not found"
        )

    expected_headers = [
        "DATE",
        "AREA",
        "CODE",
        "WARNING / ALERT AREA NAME",
        "TYPE",
    ]

    if headers != expected_headers:
        raise ValueError(
            "Unexpected EA warning header: "
            + str(headers)
        )

    national = (
        TABLES / "ea_all_2025_warning_rows.csv"
    )

    london = (
        TABLES / "ea_2025_london_text_candidates.csv"
    )

    columns = [
        "date_time",
        "area",
        "code",
        "warning_area_name",
        "warning_type",
    ]

    save_csv(national, rows_2025, columns)
    save_csv(london, london_candidates, columns)

    unique_events = {
        (
            r["date_time"],
            r["code"],
            r["warning_type"]
        )
        for r in rows_2025
    }

    return {
        "status": "2025_WARNINGS_EXTRACTED",
        "source_xml_row_elements": total_rows,
        "2025_national_warning_rows":
            len(rows_2025),
        "2025_distinct_date_code_type_keys":
            len(unique_events),
        "distinct_warning_area_codes":
            len(set(
                r["code"] for r in rows_2025
            )),
        "london_text_candidate_rows":
            len(london_candidates),
        "london_text_candidate_codes":
            len(set(
                r["code"]
                for r in london_candidates
            )),
        "thames_text_candidate_rows":
            len(thames_candidates),
        "2025_months": dict(
            sorted(month_counts.items())
        ),
        "2025_warning_types":
            dict(type_counts),
        "top_operational_areas":
            area_counts.most_common(18),
        "london_candidate_area_examples":
            Counter(
                r["area"]
                for r in london_candidates
            ).most_common(12),
        "london_candidate_name_examples":
            list(dict.fromkeys(
                r["warning_area_name"]
                for r in london_candidates
            ))[:12],
        "unparsed_2025_dates": rejected_dates,
        "repeated_date_rows_needing_review":
            repeated_warning,
        "national_csv":
            str(national.relative_to(ROOT)),
        "national_sha256":
            sha256(national),
        "london_candidate_csv":
            str(london.relative_to(ROOT)),
        "london_candidate_sha256":
            sha256(london),
        "london_boundary_validated": False,
        "warning_to_actual_flood_validated": False,
        "note": (
            "Operational AREA labels do not define "
            "Greater London geography. Text matches "
            "are provisional candidates only."
        ),
    }


def audit_seattle():
    records = []
    exact = []
    broad = []
    zones = Counter()
    kinds = Counter()
    months = Counter()
    missing_date = 0

    with NOAA.open(
        "r",
        newline="",
        encoding="utf-8-sig"
    ) as f:
        reader = csv.DictReader(f)

        for row in reader:
            if (
                row.get("STATE", "").strip().upper()
                != "WASHINGTON"
                or row.get(
                    "CZ_TYPE", ""
                ).strip().upper() != "Z"
            ):
                raise ValueError(
                    "Unexpected NOAA zone extract row"
                )

            zone = (
                row.get("CZ_NAME") or ""
            ).strip().upper()

            records.append(row)
            zones[zone] += 1
            kinds[
                row.get("EVENT_TYPE", "")
            ] += 1

            when = (
                row.get("BEGIN_DATE_TIME") or ""
            ).strip()

            if when:
                try:
                    date = datetime.strptime(
                        when,
                        "%d-%b-%y %H:%M:%S"
                    )
                    months[
                        date.strftime("%Y-%m")
                    ] += 1
                except ValueError:
                    missing_date += 1
            else:
                missing_date += 1

            if zone in SEA_ZONES:
                exact.append(row)
            elif any(
                term in zone
                for term in (
                    "PUGET SOUND",
                    "KING COUNTY",
                    "SNOHOMISH AND KING",
                )
            ):
                broad.append(row)

    exact_file = (
        TABLES / "noaa_2025_seattle_named_zones.csv"
    )

    if not records:
        raise ValueError(
            "No Washington NOAA zones in extract"
        )

    fields = list(records[0].keys())
    save_csv(exact_file, exact, fields)

    return {
        "status": "SEATTLE_ZONE_LABELS_AUDITED",
        "washington_zone_records":
            len(records),
        "seattle_named_zone_records":
            len(exact),
        "regional_broad_zone_records":
            len(broad),
        "seattle_named_zone_names":
            dict(
                Counter(
                    r["CZ_NAME"]
                    for r in exact
                )
            ),
        "seattle_named_event_types":
            dict(
                Counter(
                    r["EVENT_TYPE"]
                    for r in exact
                )
            ),
        "seattle_named_event_ids":
            [
                r["EVENT_ID"]
                for r in exact[:15]
            ],
        "all_washington_zone_types":
            dict(kinds),
        "all_washington_zone_months":
            dict(sorted(months.items())),
        "date_parse_failures": missing_date,
        "exact_named_zone_csv":
            str(exact_file.relative_to(ROOT)),
        "exact_named_zone_sha256":
            sha256(exact_file),
        "seattle_city_polygon_validated": False,
        "observed_road_damage_validated": False,
        "note": (
            "NOAA named forecast zones have their "
            "own boundaries; do not treat them "
            "as Seattle city administrative limits."
        ),
    }


def main():
    verify_source()

    result = {
        "project": "FromNCharge",
        "stage": "0.11C",
        "generated_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "sources": {},
        "observed_power_outages_established": False,
        "observed_road_closures_established": False,
        "synthetic_records_created": False,
        "raw_sources_modified": False,
    }

    for name, task in [
        ("london_flood_warnings", audit_flood),
        ("seattle_noaa_zones", audit_seattle),
    ]:
        try:
            result["sources"][name] = task()
        except Exception as exc:
            result["sources"][name] = {
                "status": "FAILED",
                "error": (
                    f"{type(exc).__name__}: {exc}"
                )[:300]
            }

        print(
            "[LIVE]",
            name,
            result["sources"][name]["status"],
            flush=True
        )

    REPORT.write_text(
        json.dumps(
            result,
            indent=2,
            ensure_ascii=False
        ) + "\n",
        encoding="utf-8"
    )


if __name__ == "__main__":
    main()
