#!/usr/bin/env python3
"""FromNCharge: Berlin register repair and EPFL measurements."""

import csv
import hashlib
import json
import re
import unicodedata
import zipfile

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET

ROOT = Path("/home/msoylu/alper/FromNCharge")
RAW = ROOT / "data/raw"
OUT = ROOT / "results/tables/stage08b_09a_audit.json"

BNA = RAW / "charging/berlin/bna_charging_snapshot.csv"

EPFL_BASE = (
    "https://raw.githubusercontent.com/"
    "DESL-EPFL/Level-3-EV-charging-dataset/"
    "main/"
)

EPFL_FILES = [
    "Measurement_data.xlsx",
    "Session_data.xlsx",
]

XML_NS = (
    "{http://schemas.openxmlformats.org/"
    "spreadsheetml/2006/main}"
)


def sha256(path):
    h = hashlib.sha256()

    with path.open("rb") as f:
        for block in iter(
            lambda: f.read(1024 * 1024), b""
        ):
            h.update(block)

    return h.hexdigest()


def normalize(value):
    value = unicodedata.normalize(
        "NFKD", str(value)
    )
    value = "".join(
        c for c in value
        if not unicodedata.combining(c)
    )
    return re.sub(
        r"[^a-z0-9]+", "",
        value.casefold()
    )


def numeric(value):
    try:
        v = str(value).strip()
        v = v.replace(",", ".")
        return float(v)
    except (TypeError, ValueError):
        return None


def read_berlin():
    report = {
        "status": "FAILED",
        "original_file_preserved": True,
    }

    if not BNA.is_file():
        report["error"] = "Official CSV missing"
        return report

    report["sha256"] = sha256(BNA)

    try:
        with BNA.open("rb") as f:
            sample = f.read(30000)

        try:
            sample.decode("utf-8-sig")
            encoding = "utf-8-sig"
        except UnicodeDecodeError:
            encoding = "cp1252"

        # Bundesnetzagentur CSV uses semicolons.
        with BNA.open(
            "r",
            encoding=encoding,
            errors="replace",
            newline=""
        ) as f:
            reader = csv.reader(
                f, delimiter=";"
            )

            header = None
            header_line = None
            index = {}
            preview = []
            berlin = 0
            national = 0
            coords = 0
            invalid_coords = 0
            power_rows = 0
            total_reported_points = 0
            charging_types = Counter()
            commissioning_years = Counter()

            for line_no, row in enumerate(
                reader, start=1
            ):
                if header is None:
                    if line_no <= 12:
                        preview.append(row[:12])

                    labels = [
                        normalize(x) for x in row
                    ]

                    required = {
                        "betreiber",
                        "ort",
                        "bundesland",
                        "breitengrad",
                        "langengrad",
                    }

                    if (
                        len(row) >= 12
                        and required.issubset(
                            set(labels)
                        )
                    ):
                        header = row
                        header_line = line_no
                        index = {
                            label: i
                            for i, label in enumerate(labels)
                            if label and label not in (
                                labels[:i]
                            )
                        }

                    continue

                if not any(
                    str(value).strip()
                    for value in row
                ):
                    continue

                def field(name):
                    pos = index.get(
                        normalize(name)
                    )
                    if pos is None or pos >= len(row):
                        return ""
                    return str(row[pos]).strip()

                city = field("Ort")
                state = field("Bundesland")

                if not city and not state:
                    continue

                national += 1

                if (
                    normalize(city) != "berlin"
                    and normalize(state) != "berlin"
                ):
                    continue

                berlin += 1

                lat = numeric(
                    field("Breitengrad")
                )
                lon = numeric(
                    field("Längengrad")
                )

                if (
                    lat is not None
                    and lon is not None
                    and 48 <= lat <= 55
                    and 5 <= lon <= 16
                ):
                    coords += 1
                else:
                    invalid_coords += 1

                points = numeric(
                    field("Anzahl Ladepunkte")
                )

                if (
                    points is not None
                    and points > 0
                    and points.is_integer()
                ):
                    power_rows += 1
                    total_reported_points += int(
                        points
                    )

                kind = (
                    field("Art der Ladeeinrichtung")
                    or "<EMPTY>"
                )
                charging_types[kind] += 1

                date_text = field(
                    "Inbetriebnahmedatum"
                )

                year = None

                match = re.search(
                    r"(?:19|20)\d{2}",
                    date_text
                )

                if match:
                    year = match.group(0)

                commissioning_years[
                    year or "<UNKNOWN>"
                ] += 1

        if header is None:
            report.update({
                "error": "Real table header not detected",
                "first_rows_preview": preview,
                "encoding": encoding,
            })
            return report

        report.update({
            "status": (
                "VERIFIED_BERLIN_ROWS"
                if berlin > 0
                else "NO_BERLIN_ROWS"
            ),
            "encoding": encoding,
            "delimiter": "semicolon",
            "header_line": header_line,
            "column_count": len(header),
            "headers": header,
            "national_data_rows": national,
            "berlin_station_rows": berlin,
            "berlin_valid_coordinate_rows": coords,
            "berlin_invalid_coordinate_rows":
                invalid_coords,
            "rows_with_positive_point_count":
                power_rows,
            "sum_reported_charging_points":
                total_reported_points,
            "charging_type_rows": dict(
                charging_types
            ),
            "commissioning_year_rows": dict(
                sorted(commissioning_years.items())
            ),
            "warning": (
                "A 2026 register with commissioning "
                "dates is not a verified 2025 "
                "operational snapshot."
            )
        })

    except Exception as exc:
        report["error"] = (
            type(exc).__name__ + ": "
            + str(exc)[:300]
        )

    return report


def download_file(url, target):
    if target.exists():
        return "existing_snapshot"

    target.parent.mkdir(
        parents=True, exist_ok=True
    )

    temporary = target.with_suffix(
        ".xlsx.part"
    )

    request = Request(
        url,
        headers={
            "User-Agent": "FromNCharge-Research/0.9"
        }
    )

    try:
        total = 0

        with urlopen(
            request, timeout=120
        ) as response:
            with temporary.open("wb") as f:
                while True:
                    chunk = response.read(
                        1024 * 1024
                    )

                    if not chunk:
                        break

                    total += len(chunk)

                    if total > 80 * 1024 * 1024:
                        raise ValueError(
                            "File size limit exceeded"
                        )

                    f.write(chunk)

        if not zipfile.is_zipfile(
            temporary
        ):
            raise ValueError(
                "Downloaded file is not XLSX"
            )

        temporary.replace(target)

        return "downloaded"

    finally:
        temporary.unlink(missing_ok=True)


def inspect_excel(path):
    sheets = []

    with zipfile.ZipFile(path) as z:
        if "xl/workbook.xml" not in z.namelist():
            raise ValueError(
                "Invalid Excel workbook structure"
            )

        names = sorted(
            name for name in z.namelist()
            if re.fullmatch(
                r"xl/worksheets/sheet\d+\.xml",
                name
            )
        )

        if not names:
            raise ValueError(
                "No worksheets in Excel file"
            )

        for name in names:
            row_count = 0
            first_row_cells = 0

            with z.open(name) as f:
                iterator = ET.iterparse(
                    f, events=("end",)
                )

                for _, element in iterator:
                    if element.tag == XML_NS + "row":
                        row_count += 1

                        if row_count == 1:
                            first_row_cells = len(
                                element.findall(
                                    XML_NS + "c"
                                )
                            )

                    element.clear()

            sheets.append({
                "sheet_file": name,
                "xml_rows": row_count,
                "estimated_data_rows": max(
                    row_count - 1, 0
                ),
                "first_row_cell_count":
                    first_row_cells,
            })

    return sheets


def acquire_epfl():
    output = {}

    for filename in EPFL_FILES:
        target = (
            RAW / "energy/epfl_dc"
            / filename
        )

        item = {
            "source": (
                "EPFL DESL Level-3 EV "
                "charging dataset"
            ),
            "url": EPFL_BASE + filename,
            "original_file_preserved": True,
            "status": "FAILED",
        }

        try:
            item["download_action"] = (
                download_file(
                    item["url"], target
                )
            )

            item["sheets"] = inspect_excel(
                target
            )

            item["sha256"] = sha256(target)
            item["size_bytes"] = (
                target.stat().st_size
            )
            item["file"] = str(
                target.relative_to(ROOT)
            )
            item["status"] = "VERIFIED_XLSX"

        except Exception as exc:
            item["error"] = (
                type(exc).__name__ + ": "
                + str(exc)[:300]
            )

        output[filename] = item

    return output


def main():
    report = {
        "project": "FromNCharge",
        "stages": ["0.8B", "0.9A"],
        "execution_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "berlin": read_berlin(),
        "epfl": acquire_epfl(),
        "synthetic_data_generated": False,
        "original_data_modified": False,
    }

    OUT.write_text(
        json.dumps(
            report,
            indent=2,
            ensure_ascii=False
        ) + "\n",
        encoding="utf-8"
    )


if __name__ == "__main__":
    main()
