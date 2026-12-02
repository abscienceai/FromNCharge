#!/usr/bin/env python3

import csv
import hashlib
import json
import zipfile

from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]

RAW = ROOT / "data/raw/london"
REPORTS = ROOT / "results/tables"

RAW.mkdir(parents=True, exist_ok=True)
REPORTS.mkdir(parents=True, exist_ok=True)

SOURCES = [
    {
        "id": "lfb_mobilisations_2025_plus",
        "filename": "LFB_mobilisations_2025_plus.csv",
        "kind": "csv",
        "url": (
            "https://data.london.gov.uk/download/"
            "24r65/"
            "7d5b4e2f-3ddb-48b9-8a4d-bf86bdf6a4ef/"
            "LFB%20Mobilisation%20data%20from%202025.csv"
        ),
    },
    {
        "id": "lfb_incidents_2024_plus",
        "filename": "LFB_incidents_2024_plus.xlsx",
        "kind": "xlsx",
        "url": (
            "https://data.london.gov.uk/download/"
            "em8xy/58m/"
            "LFB%20Incident%20data%20from%202024%20onwards.xlsx"
        ),
    },
]

MAX_BYTES = 350 * 1024 * 1024


def sha256_file(path):
    digest = hashlib.sha256()

    with path.open("rb") as handle:
        while True:
            block = handle.read(1024 * 1024)

            if not block:
                break

            digest.update(block)

    return digest.hexdigest()


def download_source(source, destination):
    if destination.exists():
        print("Preserved local snapshot:", destination.name)
        return "existing_snapshot"

    temporary = destination.with_suffix(
        destination.suffix + ".part"
    )

    request = Request(
        source["url"],
        headers={
            "User-Agent": "Mozilla/5.0 FromNCharge-Research"
        },
    )

    total = 0

    try:
        with urlopen(request, timeout=120) as response:
            content_type = response.headers.get(
                "Content-Type", ""
            ).lower()

            if "text/html" in content_type:
                raise ValueError(
                    "Unexpected HTML response instead of dataset"
                )

            with temporary.open("wb") as handle:
                while True:
                    block = response.read(1024 * 1024)

                    if not block:
                        break

                    total += len(block)

                    if total > MAX_BYTES:
                        raise ValueError(
                            "Dataset exceeded configured size limit"
                        )

                    handle.write(block)

        if total == 0:
            raise ValueError("Empty downloaded dataset")

        with temporary.open("rb") as handle:
            magic = handle.read(4)

        if source["kind"] == "xlsx":
            if magic[:2] != b"PK":
                raise ValueError("Invalid XLSX signature")
        else:
            if magic.startswith(b"<"):
                raise ValueError("Unexpected markup in CSV")

        temporary.replace(destination)

        print(
            "Downloaded:",
            destination.name,
            f"({total / 1048576:.2f} MiB)"
        )

        return "downloaded"

    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def inspect_csv(path):
    with path.open(
        "r",
        encoding="utf-8-sig",
        errors="replace",
        newline=""
    ) as handle:
        reader = csv.reader(handle)

        headers = next(reader, None)

        if not headers:
            raise ValueError("CSV header missing")

        count = sum(1 for _ in reader)

    return {
        "format": "csv",
        "record_count": count,
        "column_count": len(headers),
        "columns": headers,
    }


def inspect_xlsx(path):
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())

        if "xl/workbook.xml" not in names:
            raise ValueError("Invalid XLSX workbook")

        workbook = ET.fromstring(
            archive.read("xl/workbook.xml")
        )

        namespace = {
            "s": (
                "http://schemas.openxmlformats.org/"
                "spreadsheetml/2006/main"
            )
        }

        sheets = [
            element.attrib.get("name", "")
            for element in workbook.findall(
                ".//s:sheet", namespace
            )
        ]

        if not sheets:
            raise ValueError("No worksheets found")

    return {
        "format": "xlsx",
        "worksheets": sheets,
        "note": (
            "Worksheet names verified. "
            "Record counts and schema not yet audited."
        ),
    }


def main():
    print("===== LONDON OFFICIAL DATA AUDIT =====")

    report = {
        "project": "FromNCharge",
        "city": "London",
        "audit_timestamp_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "sources": [],
        "synthetic_data_generated": False,
    }

    for source in SOURCES:
        destination = RAW / source["filename"]

        entry = {
            "source_id": source["id"],
            "source_url": source["url"],
            "local_file": str(
                destination.relative_to(ROOT)
            ),
        }

        print()
        print("Checking:", source["id"])

        try:
            entry["snapshot_status"] = download_source(
                source, destination
            )

            entry["size_bytes"] = destination.stat().st_size
            entry["sha256"] = sha256_file(destination)

            if source["kind"] == "csv":
                entry["inspection"] = inspect_csv(
                    destination
                )
            else:
                entry["inspection"] = inspect_xlsx(
                    destination
                )

            entry["audit_status"] = "success"

            print("SHA256:", entry["sha256"])

            inspection = entry["inspection"]

            if source["kind"] == "csv":
                print(
                    "Actual CSV records:",
                    inspection["record_count"]
                )
                print(
                    "Actual columns:",
                    inspection["column_count"]
                )
                print(
                    "Column names:",
                    inspection["columns"]
                )
            else:
                print(
                    "Excel worksheets:",
                    inspection["worksheets"]
                )

        except Exception as exc:
            entry["audit_status"] = "failed"
            entry["error"] = str(exc)
            print("ERROR:", exc)

        report["sources"].append(entry)

    output = REPORTS / "london_source_audit.json"

    output.write_text(
        json.dumps(
            report,
            indent=2,
            ensure_ascii=False
        ) + "\n",
        encoding="utf-8"
    )

    success = sum(
        item["audit_status"] == "success"
        for item in report["sources"]
    )

    print()
    print("===== FINAL SUMMARY =====")
    print("Successful dataset audits:", success, "/ 2")
    print("Report:", output.relative_to(ROOT))
    print("===== STAGE 0.2 FINISHED =====")

    if success != len(SOURCES):
        raise SystemExit(
            "One or more source audits need attention."
        )


if __name__ == "__main__":
    main()
