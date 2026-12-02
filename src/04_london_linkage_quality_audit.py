#!/usr/bin/env python3
"""Audit LFB incident/mobilisation linkage without changing raw data."""

import csv
import hashlib
import json
import math
import re
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path("/home/msoylu/alper/FromNCharge")
RAW = ROOT / "data/raw/london"
OUTPUT = ROOT / "results/tables/london_linkage_quality_audit.json"

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
TARGET_COLS = {1, 2, 3, 6, 7, 26, 27}
EXPECTED = {
    1: "IncidentNumber",
    2: "DateOfCall",
    3: "CalYear",
    6: "IncidentGroup",
    7: "StopCodeDescription",
    26: "Latitude",
    27: "Longitude",
}

TIMES = (
    "TurnoutTimeSeconds",
    "TravelTimeSeconds",
    "AttendanceTimeSeconds",
)


def column_number(reference):
    match = re.match(r"^([A-Z]+)\d+$", reference)
    if not match:
        return None
    value = 0
    for char in match.group(1):
        value = value * 26 + ord(char) - ord("A") + 1
    return value


def worksheet_rows(archive, sheet):
    with archive.open(sheet) as source:
        context = ET.iterparse(
            source, events=("start", "end")
        )
        _, root = next(context)

        count = 0
        for event, element in context:
            if event != "end" or element.tag != NS + "row":
                continue

            count += 1
            cells = {}

            for cell in element.iter(NS + "c"):
                col = column_number(
                    cell.attrib.get("r", "")
                )
                if col not in TARGET_COLS:
                    continue

                kind = cell.attrib.get("t", "")

                if kind == "inlineStr":
                    inline = cell.find(NS + "is")
                    value = (
                        "".join(
                            part.text or ""
                            for part in inline.iter(NS + "t")
                        )
                        if inline is not None else ""
                    )
                else:
                    node = cell.find(NS + "v")
                    value = (
                        node.text if node is not None else ""
                    )

                cells[col] = (kind, value)

            yield count, cells

            element.clear()
            if count % 500 == 0:
                root.clear()


def read_shared_strings(archive, sheet):
    needed = set()
    row_count = 0

    for row_count, cells in worksheet_rows(
        archive, sheet
    ):
        for kind, value in cells.values():
            if kind == "s" and value not in ("", None):
                needed.add(int(value))

    if not needed:
        return {}, row_count

    member = "xl/sharedStrings.xml"
    if member not in archive.namelist():
        raise ValueError("Shared strings file missing")

    lookup = {}

    with archive.open(member) as source:
        context = ET.iterparse(
            source, events=("start", "end")
        )
        _, root = next(context)
        index = 0

        for event, element in context:
            if event != "end" or element.tag != NS + "si":
                continue

            if index in needed:
                lookup[index] = "".join(
                    part.text or ""
                    for part in element.iter(NS + "t")
                )

            index += 1
            element.clear()

            if index % 2000 == 0:
                root.clear()

            if len(lookup) == len(needed):
                break

    if len(lookup) != len(needed):
        raise ValueError(
            "Some shared string values could not be resolved"
        )

    return lookup, row_count


def cell_value(cell, lookup):
    if not cell:
        return ""

    kind, value = cell
    if value is None:
        return ""

    if kind == "s" and str(value).strip():
        return lookup[int(value)]

    return str(value)


def inspect_mobilisations(path):
    incidents = Counter()
    known_ids = {}
    duplicate_types = Counter()
    duplicates_examples = []
    nonnumeric = {
        name: Counter() for name in TIMES
    }
    duration_checks = Counter()
    years = Counter()
    total = 0

    with path.open(
        "r", encoding="utf-8-sig", newline=""
    ) as handle:
        reader = csv.DictReader(handle)

        if not reader.fieldnames:
            raise ValueError("CSV header missing")

        required = [
            "IncidentNumber",
            "ResourceMobilisationId",
            "CalYear",
            *TIMES,
        ]
        for field in required:
            if field not in reader.fieldnames:
                raise ValueError(
                    f"Missing CSV column: {field}"
                )

        for row in reader:
            total += 1
            incident = row["IncidentNumber"].strip()
            rid = row["ResourceMobilisationId"].strip()

            incidents[incident] += 1
            years[row["CalYear"].strip()] += 1

            signature = hashlib.blake2b(
                "\x1f".join(
                    row.get(field, "") or ""
                    for field in reader.fieldnames
                ).encode("utf-8"),
                digest_size=16
            ).hexdigest()

            if rid in known_ids:
                old_incident, old_signature = known_ids[rid]

                if signature == old_signature:
                    category = "exact_duplicate"
                elif incident == old_incident:
                    category = "different_row_same_incident"
                else:
                    category = "different_incident_same_id"

                duplicate_types[category] += 1

                if len(duplicates_examples) < 8:
                    duplicates_examples.append({
                        "id": rid,
                        "type": category,
                        "previous_incident": old_incident,
                        "current_incident": incident,
                    })
            else:
                known_ids[rid] = (
                    incident, signature
                )

            durations = []

            for field in TIMES:
                raw = (row.get(field) or "").strip()
                try:
                    value = float(raw)
                    if not math.isfinite(value):
                        raise ValueError("Non-finite")
                    durations.append(value)
                except ValueError:
                    nonnumeric[field][
                        raw if raw else "<EMPTY>"
                    ] += 1
                    durations.append(None)

            if all(v is not None for v in durations):
                duration_checks["valid_triples"] += 1

                difference = abs(
                    durations[2]
                    - durations[0]
                    - durations[1]
                )

                if difference <= 1:
                    duration_checks["within_1_second"] += 1
                elif difference <= 60:
                    duration_checks["difference_1_to_60_s"] += 1
                else:
                    duration_checks["difference_over_60_s"] += 1

    result = {
        "rows": total,
        "unique_incident_ids": len(incidents),
        "unique_mobilisation_ids": len(known_ids),
        "duplicate_id_categories": dict(duplicate_types),
        "duplicate_id_examples": duplicates_examples,
        "year_counts": dict(sorted(years.items())),
        "nonnumeric_duration_tokens": {
            field: counts.most_common(8)
            for field, counts in nonnumeric.items()
        },
        "duration_consistency": dict(duration_checks),
    }

    return result, incidents


def inspect_incidents(path, mobilisation_incidents):
    with zipfile.ZipFile(path) as archive:
        sheets = sorted(
            name for name in archive.namelist()
            if re.fullmatch(
                r"xl/worksheets/sheet\d+\.xml",
                name
            )
        )

        if len(sheets) != 1:
            raise ValueError(
                f"Expected one worksheet, found {len(sheets)}"
            )

        sheet = sheets[0]
        lookup, xml_rows = read_shared_strings(
            archive, sheet
        )

        unique_ids = set()
        matched_ids = set()
        year_counts = Counter()
        groups = Counter()
        stop_codes = Counter()
        coordinates = Counter()

        blank_ids = 0
        duplicate_ids = 0
        rows = 0

        for row_number, cells in worksheet_rows(
            archive, sheet
        ):
            values = {
                col: cell_value(
                    cells.get(col), lookup
                ).strip()
                for col in TARGET_COLS
            }

            if row_number == 1:
                for col, expected in EXPECTED.items():
                    if values.get(col) != expected:
                        raise ValueError(
                            f"Unexpected column {col}: "
                            f"{values.get(col)!r}, "
                            f"expected {expected!r}"
                        )
                continue

            rows += 1
            incident = values[1]

            if not incident:
                blank_ids += 1
                continue

            if incident in unique_ids:
                duplicate_ids += 1
            else:
                unique_ids.add(incident)
                if incident in mobilisation_incidents:
                    matched_ids.add(incident)

            year_counts[
                values[3] or "<EMPTY>"
            ] += 1

            groups[
                values[6] or "<EMPTY>"
            ] += 1

            stop_codes[
                values[7] or "<EMPTY>"
            ] += 1

            lat, lon = values[26], values[27]

            if (
                not lat or not lon
                or lat.upper() == "NULL"
                or lon.upper() == "NULL"
            ):
                coordinates["missing"] += 1
            else:
                try:
                    a, b = float(lat), float(lon)
                    if (
                        math.isfinite(a)
                        and math.isfinite(b)
                        and -90 <= a <= 90
                        and -180 <= b <= 180
                    ):
                        coordinates["valid_numeric"] += 1
                    else:
                        coordinates["invalid"] += 1
                except ValueError:
                    coordinates["invalid"] += 1

    matched_rows = sum(
        mobilisation_incidents[incident]
        for incident in matched_ids
    )

    total_mobilisation_rows = sum(
        mobilisation_incidents.values()
    )

    total_mobilisation_incidents = len(
        mobilisation_incidents
    )

    result = {
        "xlsx_xml_rows": xml_rows,
        "incident_rows": rows,
        "unique_incident_ids": len(unique_ids),
        "duplicate_incident_id_rows": duplicate_ids,
        "blank_incident_ids": blank_ids,
        "year_counts": dict(sorted(year_counts.items())),
        "incident_groups": groups.most_common(),
        "top_stop_codes": stop_codes.most_common(10),
        "coordinates": dict(coordinates),
    }

    linkage = {
        "matched_unique_incidents": len(matched_ids),
        "unmatched_mobilisation_incidents":
            total_mobilisation_incidents - len(matched_ids),
        "unmatched_excel_incidents":
            len(unique_ids) - len(matched_ids),
        "matched_mobilisation_rows": matched_rows,
        "unmatched_mobilisation_rows":
            total_mobilisation_rows - matched_rows,
        "matched_mobilisation_incident_pct":
            round(
                100 * len(matched_ids)
                / total_mobilisation_incidents, 3
            ) if total_mobilisation_incidents else None,
        "matched_mobilisation_row_pct":
            round(
                100 * matched_rows
                / total_mobilisation_rows, 3
            ) if total_mobilisation_rows else None,
    }

    return result, linkage


def main():
    mobilisation = (
        RAW / "LFB_mobilisations_2025_plus.csv"
    )
    incidents = (
        RAW / "LFB_incidents_2024_plus.xlsx"
    )

    for path in (mobilisation, incidents):
        if not path.is_file():
            raise SystemExit(
                f"Required source missing: {path}"
            )

    mobility_result, incident_counts = (
        inspect_mobilisations(mobilisation)
    )

    incident_result, linkage = inspect_incidents(
        incidents, incident_counts
    )

    report = {
        "project": "FromNCharge",
        "stage": "0.4",
        "mobilisations": mobility_result,
        "incidents": incident_result,
        "linkage": linkage,
        "synthetic_data_generated": False,
        "source_records_modified": False,
        "record_level_join_exported": False,
    }

    OUTPUT.write_text(
        json.dumps(
            report, indent=2, ensure_ascii=False
        ) + "\n",
        encoding="utf-8"
    )

    print("Audit completed:", OUTPUT)


if __name__ == "__main__":
    main()
