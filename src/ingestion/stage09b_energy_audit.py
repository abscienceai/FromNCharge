#!/usr/bin/env python3

import hashlib
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET

ROOT = Path("/home/msoylu/alper/FromNCharge")
EPFL = ROOT / "data/raw/energy/epfl_dc"
KIT = ROOT / "data/raw/energy/kit"
OUT = ROOT / "results/tables/stage09b_energy_audit.json"

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
ZENODO = "https://zenodo.org/api/records/17866847"

SMALL_FILES = {
    "charging.csv",
    "charging.parquet",
    "temperature.csv",
    "temperature.parquet",
}


def checksum(path, algorithm="sha256"):
    h = hashlib.new(algorithm)
    with path.open("rb") as handle:
        for block in iter(
            lambda: handle.read(1024 * 1024), b""
        ):
            h.update(block)
    return h.hexdigest()


def sheet_rows(archive, member):
    with archive.open(member) as handle:
        context = ET.iterparse(
            handle, events=("start", "end")
        )
        _, root = next(context)

        for event, element in context:
            if event != "end" or element.tag != NS + "row":
                continue

            values = []

            for cell in element.iter(NS + "c"):
                kind = cell.attrib.get("t", "")
                node = cell.find(NS + "v")

                if kind == "inlineStr":
                    inline = cell.find(NS + "is")
                    raw = (
                        "".join(
                            item.text or ""
                            for item in inline.iter(NS + "t")
                        )
                        if inline is not None else ""
                    )
                else:
                    raw = (
                        node.text if node is not None else ""
                    )

                if raw is not None and str(raw).strip():
                    values.append({
                        "column": cell.attrib.get("r", ""),
                        "type": kind,
                        "raw": str(raw),
                    })

            yield values

            element.clear()
            root.clear()


def resolve_strings(archive, samples):
    wanted = {
        int(cell["raw"])
        for row in samples
        for cell in row
        if (
            cell["type"] == "s"
            and cell["raw"].isdigit()
        )
    }

    result = {}

    if not wanted:
        return result

    member = "xl/sharedStrings.xml"

    if member not in archive.namelist():
        raise ValueError("Shared strings missing")

    with archive.open(member) as handle:
        context = ET.iterparse(
            handle, events=("start", "end")
        )
        _, root = next(context)
        index = 0

        for event, element in context:
            if event != "end" or element.tag != NS + "si":
                continue

            if index in wanted:
                result[index] = "".join(
                    node.text or ""
                    for node in element.iter(NS + "t")
                )

            index += 1
            element.clear()
            root.clear()

    if len(result) != len(wanted):
        raise ValueError("Unresolved shared strings")

    return result


def audit_workbook(path):
    result = {
        "file": path.name,
        "status": "FAILED",
    }

    if not path.exists():
        result["error"] = "File not found"
        return result

    try:
        result["sha256"] = checksum(path)
        result["size_bytes"] = path.stat().st_size

        with zipfile.ZipFile(path) as archive:
            workbook = ET.fromstring(
                archive.read("xl/workbook.xml")
            )

            names = [
                node.attrib.get("name", "")
                for node in workbook.iter(NS + "sheet")
            ]

            members = [
                name for name in archive.namelist()
                if name.startswith("xl/worksheets/sheet")
                and name.endswith(".xml")
            ]

            members.sort(
                key=lambda name: int(
                    name.split("sheet")[-1].split(".")[0]
                )
            )

            sheets = []

            for position, member in enumerate(members):
                xml_rows = 0
                nonempty_rows = 0
                rows_2plus = 0
                rows_5plus = 0
                samples = []

                for cells in sheet_rows(archive, member):
                    xml_rows += 1

                    if cells:
                        nonempty_rows += 1

                        if len(samples) < 3:
                            samples.append(cells[:25])

                    if len(cells) >= 2:
                        rows_2plus += 1

                    if len(cells) >= 5:
                        rows_5plus += 1

                lookup = resolve_strings(
                    archive, samples
                )

                preview = []

                for row in samples:
                    values = []

                    for cell in row:
                        raw = cell["raw"]

                        if cell["type"] == "s":
                            raw = lookup.get(
                                int(raw), "<UNRESOLVED>"
                            )

                        values.append({
                            "column": cell["column"],
                            "value": str(raw)[:100],
                        })

                    preview.append(values)

                sheets.append({
                    "name": (
                        names[position]
                        if position < len(names)
                        else member
                    ),
                    "xml_row_elements": xml_rows,
                    "nonempty_rows_including_header":
                        nonempty_rows,
                    "rows_with_2plus_values": rows_2plus,
                    "rows_with_5plus_values": rows_5plus,
                    "first_nonempty_rows": preview,
                })

            result["sheets"] = sheets
            result["status"] = "STRUCTURE_AUDITED"

    except Exception as exc:
        result["error"] = (
            type(exc).__name__ + ": " + str(exc)[:300]
        )

    return result


def download_small(url, destination, expected):
    if destination.exists():
        action = "existing_snapshot"
    else:
        temporary = destination.with_suffix(
            destination.suffix + ".part"
        )
        temporary.unlink(missing_ok=True)

        try:
            req = Request(
                url,
                headers={
                    "User-Agent": "FromNCharge-Research/0.9B"
                }
            )

            total = 0

            with urlopen(req, timeout=120) as response:
                with temporary.open("wb") as handle:
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break

                        total += len(chunk)

                        if total > 10_000_000:
                            raise ValueError(
                                "File exceeds 10 MB limit"
                            )

                        handle.write(chunk)

            algorithm, value = expected.split(":", 1)

            if checksum(temporary, algorithm) != value:
                raise ValueError("Download checksum mismatch")

            temporary.replace(destination)
            action = "downloaded"

        finally:
            temporary.unlink(missing_ok=True)

    algorithm, value = expected.split(":", 1)

    if checksum(destination, algorithm) != value:
        raise ValueError("Stored file checksum mismatch")

    return action


def audit_kit():
    result = {
        "source": ZENODO,
        "status": "FAILED",
        "record_id": 17866847,
    }

    KIT.mkdir(parents=True, exist_ok=True)

    metadata_path = KIT / "zenodo_record_17866847.json"

    try:
        if metadata_path.exists():
            payload = json.loads(
                metadata_path.read_text(encoding="utf-8")
            )
            result["metadata_action"] = "existing_snapshot"
        else:
            request = Request(
                ZENODO,
                headers={
                    "User-Agent": "FromNCharge-Research/0.9B"
                }
            )

            with urlopen(request, timeout=90) as response:
                payload = json.load(response)

            metadata_path.write_text(
                json.dumps(
                    payload, indent=2,
                    ensure_ascii=False
                ) + "\n",
                encoding="utf-8"
            )
            result["metadata_action"] = "downloaded"

        result["metadata_sha256"] = checksum(
            metadata_path
        )

        result["doi"] = payload.get(
            "doi", "not_reported"
        )

        files = []

        for entry in payload.get("files", []):
            name = entry.get("key", "")

            item = {
                "name": name,
                "size_bytes": entry.get("size"),
                "checksum": entry.get("checksum"),
                "download_status": "not_requested",
            }

            if name in SMALL_FILES:
                target = KIT / name
                link = entry.get("links", {}).get("self")

                try:
                    if not link:
                        raise ValueError("No download link")

                    item["download_status"] = (
                        download_small(
                            link,
                            target,
                            entry["checksum"]
                        )
                    )
                    item["verified"] = True

                except Exception as exc:
                    item["download_status"] = "FAILED"
                    item["error"] = (
                        type(exc).__name__
                        + ": " + str(exc)[:160]
                    )

            files.append(item)

        result["files"] = files
        result["status"] = "METADATA_AUDITED"

    except Exception as exc:
        result["error"] = (
            type(exc).__name__ + ": " + str(exc)[:300]
        )

    return result


def main():
    report = {
        "project": "FromNCharge",
        "stage": "0.9B",
        "generated_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "epfl": {
            name: audit_workbook(EPFL / name)
            for name in (
                "Measurement_data.xlsx",
                "Session_data.xlsx",
            )
        },
        "kit": audit_kit(),
        "synthetic_records_generated": False,
        "existing_source_files_modified": False,
    }

    OUT.write_text(
        json.dumps(
            report, indent=2, ensure_ascii=False
        ) + "\n",
        encoding="utf-8"
    )


if __name__ == "__main__":
    main()
