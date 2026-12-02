#!/usr/bin/env python3

import csv
import json
import re
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path("/home/msoylu/alper/FromNCharge")
RAW = ROOT / "data/raw/london"
REPORT = ROOT / "results/tables/london_detailed_audit.json"
NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def inspect_mobilisations(path):
    row_count = 0
    incidents = Counter()
    years = Counter()
    boroughs = Counter()
    blank = Counter()
    negative = Counter()
    nonnumeric = Counter()
    seen_mobilisation_ids = set()
    duplicate_mobilisation_ids = 0

    duration_fields = [
        "TurnoutTimeSeconds",
        "TravelTimeSeconds",
        "AttendanceTimeSeconds",
    ]

    tracked = [
        "IncidentNumber",
        "ResourceMobilisationId",
        "DateAndTimeMobilised",
        "DateAndTimeArrived",
        "DeployedFromStation_Name",
        "BoroughName",
        *duration_fields,
    ]

    with path.open(
        "r", encoding="utf-8-sig", newline=""
    ) as handle:
        reader = csv.DictReader(handle)

        if not reader.fieldnames:
            raise ValueError("CSV header missing")

        required = tracked + ["CalYear"]

        missing_columns = [
            c for c in required
            if c not in reader.fieldnames
        ]

        if missing_columns:
            raise ValueError(
                f"Missing columns: {missing_columns}"
            )

        columns = reader.fieldnames

        for row in reader:
            row_count += 1

            incident = (
                row.get("IncidentNumber") or ""
            ).strip()

            if incident:
                incidents[incident] += 1

            year = (
                row.get("CalYear") or ""
            ).strip()

            years[year or "[blank]"] += 1

            borough = (
                row.get("BoroughName") or ""
            ).strip()

            boroughs[borough or "[blank]"] += 1

            mobil_id = (
                row.get("ResourceMobilisationId") or ""
            ).strip()

            if mobil_id:
                if mobil_id in seen_mobilisation_ids:
                    duplicate_mobilisation_ids += 1
                else:
                    seen_mobilisation_ids.add(mobil_id)

            for field in tracked:
                value = (
                    row.get(field) or ""
                ).strip()

                if not value:
                    blank[field] += 1

                if field in duration_fields and value:
                    try:
                        if float(value) < 0:
                            negative[field] += 1
                    except ValueError:
                        nonnumeric[field] += 1

    return {
        "mobilisation_rows": row_count,
        "unique_nonempty_incident_ids": len(incidents),
        "incident_ids_with_multiple_mobilisation_rows":
            sum(n > 1 for n in incidents.values()),
        "duplicate_nonempty_mobilisation_ids":
            duplicate_mobilisation_ids,
        "year_row_counts": dict(sorted(years.items())),
        "top_5_boroughs_by_mobilisation_rows":
            boroughs.most_common(5),
        "missing_values": {
            field: blank[field] for field in tracked
        },
        "negative_duration_values": {
            field: negative[field]
            for field in duration_fields
        },
        "nonnumeric_duration_values": {
            field: nonnumeric[field]
            for field in duration_fields
        },
        "columns": columns,
    }


def inspect_xlsx(path):
    with zipfile.ZipFile(path) as archive:
        candidates = sorted(
            name
            for name in archive.namelist()
            if re.fullmatch(
                r"xl/worksheets/sheet\d+\.xml",
                name
            )
        )

        if not candidates:
            raise ValueError(
                "No worksheet XML found in XLSX"
            )

        sheet = (
            "xl/worksheets/sheet1.xml"
            if "xl/worksheets/sheet1.xml" in candidates
            else candidates[0]
        )

        samples = []
        row_count = 0

        with archive.open(sheet) as handle:
            iterator = ET.iterparse(
                handle, events=("start", "end")
            )
            _, root = next(iterator)

            for event, element in iterator:
                if (
                    event != "end"
                    or element.tag != f"{{{NS}}}row"
                ):
                    continue

                row_count += 1

                if len(samples) < 2:
                    cells = []

                    for cell in element.findall(
                        f"{{{NS}}}c"
                    ):
                        kind = cell.attrib.get("t", "")
                        value_element = cell.find(
                            f"{{{NS}}}v"
                        )

                        raw = (
                            value_element.text
                            if value_element is not None
                            else None
                        )

                        if kind == "inlineStr":
                            inline = cell.find(
                                f"{{{NS}}}is"
                            )
                            raw = (
                                "".join(inline.itertext())
                                if inline is not None
                                else None
                            )

                        cells.append({
                            "cell": cell.attrib.get("r", ""),
                            "kind": kind,
                            "raw": raw,
                        })

                    samples.append(cells)

                element.clear()

                if row_count % 1000 == 0:
                    root.clear()

        shared_ids = {
            int(cell["raw"])
            for row in samples
            for cell in row
            if (
                cell["kind"] == "s"
                and cell["raw"] is not None
            )
        }

        resolved = {}

        if shared_ids:
            shared_file = "xl/sharedStrings.xml"

            if shared_file not in archive.namelist():
                raise ValueError(
                    "Referenced shared strings missing"
                )

            with archive.open(shared_file) as handle:
                iterator = ET.iterparse(
                    handle, events=("start", "end")
                )
                _, root = next(iterator)
                index = 0

                for event, element in iterator:
                    if (
                        event != "end"
                        or element.tag != f"{{{NS}}}si"
                    ):
                        continue

                    if index in shared_ids:
                        resolved[index] = "".join(
                            item.text or ""
                            for item in element.iter(
                                f"{{{NS}}}t"
                            )
                        )

                    index += 1
                    element.clear()

                    if index % 1000 == 0:
                        root.clear()

                    if len(resolved) == len(shared_ids):
                        break

        for row in samples:
            for cell in row:
                if (
                    cell["kind"] == "s"
                    and cell["raw"] is not None
                ):
                    cell["value"] = resolved.get(
                        int(cell["raw"]),
                        f"[unresolved:{cell['raw']}]"
                    )
                else:
                    cell["value"] = cell["raw"]

        headers = (
            [cell["value"] for cell in samples[0]]
            if samples else []
        )

        return {
            "sheet_file": sheet,
            "xml_row_elements": row_count,
            "estimated_data_rows_if_first_row_is_header":
                max(0, row_count - 1),
            "header_values": headers,
            "first_data_row_values": (
                [c["value"] for c in samples[1]]
                if len(samples) > 1 else []
            ),
            "contains_incident_number_header": any(
                str(value).lower().replace("_", "")
                == "incidentnumber"
                for value in headers
            ),
        }


def main():
    mobilisation_file = (
        RAW / "LFB_mobilisations_2025_plus.csv"
    )
    incident_file = (
        RAW / "LFB_incidents_2024_plus.xlsx"
    )

    for path in [mobilisation_file, incident_file]:
        if not path.is_file():
            raise SystemExit(
                f"Required dataset missing: {path}"
            )

    print("Auditing original London datasets...")

    report = {
        "project": "FromNCharge",
        "stage": "0.3",
        "city": "London",
        "mobilisations": inspect_mobilisations(
            mobilisation_file
        ),
        "incidents_xlsx": inspect_xlsx(
            incident_file
        ),
        "synthetic_data_generated": False,
        "incident_to_mobilisation_join_performed": False,
    }

    REPORT.write_text(
        json.dumps(
            report, indent=2, ensure_ascii=False
        ) + "\n",
        encoding="utf-8",
    )

    print("Detailed source audit completed.")
    print("Report saved:", REPORT)


if __name__ == "__main__":
    main()
