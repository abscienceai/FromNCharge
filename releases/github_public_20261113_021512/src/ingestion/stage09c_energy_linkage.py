#!/usr/bin/env python3
"""FromNCharge: EPFL observed profiles and KIT LF verification."""

import csv
import hashlib
import json
import math
import os
import re
import time
import zipfile

from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]

EPFL = ROOT / "data/raw/energy/epfl_dc"
KIT = ROOT / "data/raw/energy/kit"
PROC = ROOT / "data/processed/energy"
TABLES = ROOT / "results/tables"

NS = (
    "{http://schemas.openxmlformats.org/"
    "spreadsheetml/2006/main}"
)

EXPECTED_EPFL = {
    "Measurement_data.xlsx":
        "a0a489e2897ec79235ed914376ab7751ab21c68418543234a60042eaee73a89c",
    "Session_data.xlsx":
        "b886943bf86520f24f5a53870886c4c43709d265cbebdd65e1345321e22cc192",
}


def hash_file(path, method="sha256"):
    h = hashlib.new(method)

    with path.open("rb") as f:
        for part in iter(
            lambda: f.read(1024 * 1024),
            b""
        ):
            h.update(part)

    return h.hexdigest()


def shared_strings(archive):
    if "xl/sharedStrings.xml" not in archive.namelist():
        return []

    result = []

    with archive.open("xl/sharedStrings.xml") as f:
        for _, element in ET.iterparse(
            f, events=("end",)
        ):
            if element.tag == NS + "si":
                result.append(
                    "".join(
                        x.text or ""
                        for x in element.iter(NS + "t")
                    )
                )
                element.clear()

    return result


def cell_index(ref):
    label = re.match(r"[A-Z]+", ref or "")

    if not label:
        return None

    n = 0

    for char in label.group(0):
        n = 26 * n + ord(char) - 64

    return n


def rows(archive, sheet, shared):
    member = f"xl/worksheets/sheet{sheet}.xml"

    with archive.open(member) as f:
        context = ET.iterparse(
            f, events=("start", "end")
        )

        root = None
        count = 0

        for event, element in context:
            if root is None and event == "start":
                root = element

            if (
                event != "end"
                or element.tag != NS + "row"
            ):
                continue

            count += 1
            values = {}

            for cell in element.iter(NS + "c"):
                position = cell_index(
                    cell.attrib.get("r")
                )

                if position is None:
                    continue

                if cell.attrib.get("t") == "inlineStr":
                    inline = cell.find(NS + "is")

                    raw = (
                        ""
                        if inline is None
                        else "".join(
                            x.text or ""
                            for x in inline.iter(NS + "t")
                        )
                    )

                else:
                    value = cell.find(NS + "v")

                    raw = (
                        ""
                        if value is None or value.text is None
                        else value.text
                    )

                    if cell.attrib.get("t") == "s" and raw:
                        raw = shared[int(raw)]

                values[position] = str(raw).strip()

            yield values

            element.clear()

            if count % 1000 == 0 and root is not None:
                root.clear()


def finite(raw):
    try:
        number = float(raw)
        return (
            number
            if math.isfinite(number)
            else None
        )

    except (ValueError, TypeError):
        return None


def session_id(raw):
    raw = str(raw).strip()

    if raw.upper() in ("", "NULL", "NONE"):
        return ""

    number = finite(raw)

    if number is not None and number.is_integer():
        return str(int(number))

    return raw


def epfl_audit():

    for name, expected in EXPECTED_EPFL.items():
        path = EPFL / name

        if (
            not path.is_file()
            or hash_file(path) != expected
        ):
            raise ValueError(
                f"EPFL source checksum mismatch: {name}"
            )

    sessions = {}
    duplicate_session_keys = 0

    with zipfile.ZipFile(
        EPFL / "Session_data.xlsx"
    ) as archive:

        strings = shared_strings(archive)

        for line, cells in enumerate(
            rows(archive, 1, strings)
        ):
            if line == 0:
                actual = [
                    cells.get(i, "")
                    for i in (1, 2, 3)
                ]

                if actual != [
                    "Session", "CCS", "Arrival"
                ]:
                    raise ValueError(
                        "Unexpected EPFL session header"
                    )
                continue

            key = (
                cells.get(2, ""),
                session_id(cells.get(1, ""))
            )

            if not key[0] or not key[1]:
                raise ValueError(
                    f"Missing session identity at row {line+1}"
                )

            if key in sessions:
                duplicate_session_keys += 1
            else:
                sessions[key] = cells

    PROC.mkdir(parents=True, exist_ok=True)
    TABLES.mkdir(parents=True, exist_ok=True)

    points_path = (
        PROC / "epfl_observed_ccs_power.csv"
    )
    partial = (
        PROC / "epfl_observed_ccs_power.csv.part"
    )

    stats = defaultdict(
        lambda: {
            "points": 0,
            "positive": 0,
            "sum_w": 0.0,
            "peak_w": None,
        }
    )

    per_connector = {}
    seen_time_keys = set()

    try:
        with partial.open(
            "w",
            newline="",
            encoding="utf-8"
        ) as output:

            writer = csv.writer(output)

            writer.writerow([
                "ccs",
                "session",
                "excel_datetime_serial",
                "ac_power_w",
                "setpoint_w",
                "request_w",
                "cumulative_energy_wh",
                "soc_percent",
            ])

            with zipfile.ZipFile(
                EPFL / "Measurement_data.xlsx"
            ) as archive:

                strings = shared_strings(archive)

                for sheet, connector in (
                    (1, "CCS1"),
                    (2, "CCS2")
                ):

                    item = defaultdict(int)

                    for number, cells in enumerate(
                        rows(archive, sheet, strings)
                    ):

                        if number == 0:
                            header = [
                                cells.get(i, "")
                                for i in (1, 2, 3, 4)
                            ]

                            if header != [
                                "Date and time",
                                "CCS",
                                "Session",
                                "P (W)"
                            ]:
                                raise ValueError(
                                    f"Unexpected header in {connector}"
                                )
                            continue

                        item["time_grid_rows"] += 1

                        ccs = cells.get(2, "")
                        sid = session_id(
                            cells.get(3, "")
                        )

                        timestamp = finite(
                            cells.get(1, "")
                        )
                        power = finite(
                            cells.get(4, "")
                        )

                        if sid:
                            item["rows_with_session_id"] += 1

                        if power is not None:
                            item["rows_with_finite_power"] += 1

                        if (
                            not sid
                            or power is None
                            or timestamp is None
                        ):
                            continue

                        if ccs != connector:
                            item["port_label_mismatch"] += 1
                            continue

                        item["usable_observed_points"] += 1

                        if power > 0:
                            item["positive_power_points"] += 1

                        if power < 0:
                            item["negative_power_points"] += 1

                        key = (ccs, sid)

                        if key not in sessions:
                            item[
                                "unmatched_measurement_points"
                            ] += 1

                        unique_time_key = (
                            ccs, sid, timestamp
                        )

                        if unique_time_key in seen_time_keys:
                            item[
                                "duplicate_session_time_points"
                            ] += 1
                        else:
                            seen_time_keys.add(unique_time_key)

                        stat = stats[key]

                        stat["points"] += 1
                        stat["positive"] += int(
                            power > 0
                        )
                        stat["sum_w"] += power

                        if stat["peak_w"] is None:
                            stat["peak_w"] = power
                        else:
                            stat["peak_w"] = max(
                                stat["peak_w"], power
                            )

                        writer.writerow([
                            ccs,
                            sid,
                            cells.get(1, ""),
                            cells.get(4, ""),
                            cells.get(5, ""),
                            cells.get(6, ""),
                            cells.get(10, ""),
                            cells.get(11, ""),
                        ])

                    per_connector[connector] = dict(item)

        partial.replace(points_path)

    finally:
        partial.unlink(missing_ok=True)

    session_summary = (
        TABLES / "epfl_ccs_session_linkage.csv"
    )

    with session_summary.open(
        "w", newline="", encoding="utf-8"
    ) as f:

        writer = csv.writer(f)

        writer.writerow([
            "ccs",
            "session",
            "arrival_excel_serial",
            "departure_excel_serial",
            "reported_energy_wh",
            "reported_pmax_w",
            "observed_power_points",
            "observed_positive_points",
            "observed_peak_ac_w",
            "observed_mean_ac_w",
        ])

        for key, cells in sessions.items():
            stat = stats.get(key, {})
            n = stat.get("points", 0)

            writer.writerow([
                key[0],
                key[1],
                cells.get(3, ""),
                cells.get(4, ""),
                cells.get(6, ""),
                cells.get(7, ""),
                n,
                stat.get("positive", 0),
                stat.get("peak_w", ""),
                (
                    round(stat["sum_w"] / n, 4)
                    if n else ""
                ),
            ])

    return {
        "status": "AUDITED",
        "registered_sessions": len(sessions),
        "duplicate_session_keys":
            duplicate_session_keys,
        "observed_distinct_session_keys":
            len(stats),
        "registered_keys_with_observations":
            len(set(sessions).intersection(stats)),
        "observed_keys_without_session_record":
            len(set(stats) - set(sessions)),
        "published_one_minute_measurements": 64277,
        "connector_metrics": per_connector,
        "points_file": str(
            points_path.relative_to(ROOT)
        ),
        "points_sha256": hash_file(points_path),
        "session_summary_file": str(
            session_summary.relative_to(ROOT)
        ),
        "numerical_power_unit":
            "W, measured charger-side AC power",
        "integration_performed": False,
    }


def kit_lf():

    metadata_path = (
        KIT / "zenodo_record_17866847.json"
    )

    metadata = json.loads(
        metadata_path.read_text(encoding="utf-8")
    )

    matches = [
        item
        for item in metadata.get("files", [])
        if item.get("key", "").endswith(
            "ev-charging_lf.parquet"
        )
    ]

    if len(matches) != 1:
        raise ValueError(
            "KIT LF file not uniquely identified "
            "in Zenodo metadata"
        )

    record = matches[0]

    algorithm, expected_digest = (
        record["checksum"].split(":", 1)
    )

    expected_size = int(record["size"])
    target = KIT / "ev-charging_lf.parquet"

    found = []

    if target.is_file():
        found.append(target)

    old_root = Path(
        "__REDACTED_LOCAL_HOME__/alper/From_Nominal"
    )

    if old_root.is_dir():

        for base, dirs, files in os.walk(old_root):

            depth = len(
                Path(base).relative_to(old_root).parts
            )

            if depth >= 9:
                dirs[:] = []
            else:
                dirs[:] = [
                    d for d in dirs
                    if d not in (
                        ".git",
                        ".venv",
                        "node_modules",
                        "__pycache__"
                    )
                ]

            if "ev-charging_lf.parquet" in files:
                found.append(
                    Path(base) / "ev-charging_lf.parquet"
                )

    for candidate in found:

        if (
            candidate.stat().st_size == expected_size
            and hash_file(candidate, algorithm)
            == expected_digest
        ):
            return {
                "status": "EXISTING_VERIFIED",
                "reference_path": str(candidate),
                "size_bytes": expected_size,
                "verified_checksum": record["checksum"],
                "downloaded_again": False,
            }

    url = record.get(
        "links", {}
    ).get("self")

    if not url:
        raise ValueError(
            "KIT metadata has no LF download URL"
        )

    KIT.mkdir(parents=True, exist_ok=True)

    part = KIT / "ev-charging_lf.parquet.part"
    last_error = None

    for attempt in range(3):

        try:
            existing = (
                part.stat().st_size
                if part.exists()
                else 0
            )

            if existing > expected_size:
                part.unlink()
                existing = 0

            headers = {
                "User-Agent":
                    "FromNCharge-Research/0.9C"
            }

            if existing:
                headers["Range"] = (
                    f"bytes={existing}-"
                )

            request = Request(
                url, headers=headers
            )

            with urlopen(
                request, timeout=120
            ) as response:

                status = getattr(
                    response,
                    "status",
                    response.getcode()
                )

                if status not in (200, 206):
                    raise RuntimeError(
                        f"Unexpected HTTP status {status}"
                    )

                if status == 206 and not existing:
                    raise RuntimeError(
                        "Unexpected partial response"
                    )

                mode = (
                    "ab"
                    if existing and status == 206
                    else "wb"
                )

                with part.open(mode) as f:

                    while True:
                        block = response.read(
                            1024 * 1024
                        )

                        if not block:
                            break

                        f.write(block)

                        if f.tell() > expected_size:
                            raise RuntimeError(
                                "Download exceeds expected size"
                            )

            if part.stat().st_size != expected_size:
                raise RuntimeError(
                    "KIT downloaded file size mismatch"
                )

            if (
                hash_file(part, algorithm)
                != expected_digest
            ):
                raise RuntimeError(
                    "KIT downloaded checksum mismatch"
                )

            part.replace(target)

            return {
                "status": "DOWNLOADED_VERIFIED",
                "reference_path": str(target),
                "size_bytes": expected_size,
                "verified_checksum": record["checksum"],
                "downloaded_again": True,
            }

        except Exception as exc:
            last_error = str(exc)
            time.sleep(1 + attempt)

    return {
        "status": "DOWNLOAD_INCOMPLETE",
        "error": last_error,
        "partial_bytes": (
            part.stat().st_size
            if part.exists()
            else 0
        ),
        "expected_size_bytes": expected_size,
        "raw_source_not_replaced": True,
    }


def main():

    TABLES.mkdir(
        parents=True, exist_ok=True
    )

    report = {
        "stage": "0.9C",
        "generated_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "synthetic_data_generated": False,
    }

    try:
        report["epfl"] = epfl_audit()

    except Exception as exc:
        report["epfl"] = {
            "status": "FAILED",
            "error": (
                f"{type(exc).__name__}: {exc}"
            ),
        }

    try:
        report["kit_lf"] = kit_lf()

    except Exception as exc:
        report["kit_lf"] = {
            "status": "FAILED",
            "error": (
                f"{type(exc).__name__}: {exc}"
            ),
        }

    output = (
        TABLES / "stage09c_energy_linkage.json"
    )

    output.write_text(
        json.dumps(
            report,
            indent=2,
            ensure_ascii=False
        ) + "\n",
        encoding="utf-8",
    )

    print("Stage 0.9C audit persisted.")


if __name__ == "__main__":
    main()
