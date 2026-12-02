#!/usr/bin/env python3
"""FromNCharge Stage 0.7: verified real-data acquisition."""

import csv
import hashlib
import json
import re
import sqlite3
import time
import unicodedata
import zipfile

from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data/raw"
OUT = ROOT / "results/tables"
DB = ROOT / "data/processed/london/london_linked.sqlite3"

T = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
X = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
O = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"

SOURCES = [
    {
        "city": "san_francisco",
        "id": "nuek-vuh3",
        "base": "https://data.sf.gov/resource/nuek-vuh3",
        "date_field": "call_date",
        "id_field": "incident_number",
    },
    {
        "city": "seattle",
        "id": "kzjm-xkqj",
        "base": "https://cos-data.seattle.gov/resource/kzjm-xkqj",
        "date_field": "datetime",
        "id_field": "incident_number",
    },
]

MAX_MONTHLY_RECORDS = 150000
MAX_MONTHLY_BYTES = 150 * 1024 * 1024


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def checksum(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1048576), b""):
            h.update(block)
    return h.hexdigest()


def request_url(url, timeout=120):
    error = None

    for attempt in range(3):
        try:
            request = Request(
                url,
                headers={
                    "User-Agent": "FromNCharge-Research/0.7",
                    "Accept": "*/*",
                },
            )
            return urlopen(request, timeout=timeout)

        except HTTPError as exc:
            error = exc

            if exc.code not in (429, 500, 502, 503, 504):
                raise

            time.sleep(2 * (attempt + 1))

        except (URLError, TimeoutError) as exc:
            error = exc
            time.sleep(2 * (attempt + 1))

    raise RuntimeError(f"Network request failed: {error}")


def download(url, target, maximum_bytes):
    if target.exists():
        return "preserved_existing"

    target.parent.mkdir(parents=True, exist_ok=True)

    partial = target.with_suffix(target.suffix + ".part")
    partial.unlink(missing_ok=True)

    total = 0

    try:
        with request_url(url) as response:
            content_type = response.headers.get(
                "Content-Type", ""
            ).lower()

            if "text/html" in content_type:
                raise ValueError("Received HTML instead of dataset")

            with partial.open("wb") as f:
                while True:
                    block = response.read(1048576)

                    if not block:
                        break

                    total += len(block)

                    if total > maximum_bytes:
                        raise ValueError(
                            "Source exceeded download safety limit"
                        )

                    f.write(block)

        if total == 0:
            raise ValueError("Empty dataset response")

        with partial.open("rb") as f:
            beginning = f.read(200)

        if beginning.lstrip().startswith(
            (b"<html", b"<!DOCTYPE", b"{\"error\"")
        ):
            raise ValueError(
                "Unexpected error page instead of dataset"
            )

        partial.replace(target)
        return "downloaded"

    except Exception:
        partial.unlink(missing_ok=True)
        raise


def monthly_bounds(year, month):
    start = date(year, month, 1)

    if month == 12:
        end = date(year + 1, 1, 1)
    else:
        end = date(year, month + 1, 1)

    return start.isoformat(), end.isoformat()


def count_remote_rows(source, condition):
    url = source["base"] + ".json?" + urlencode({
        "$select": "count(*)",
        "$where": condition,
    })

    with request_url(url) as response:
        payload = json.load(response)

    if not isinstance(payload, list) or not payload:
        raise ValueError("Invalid remote count response")

    value = int(payload[0]["count"])

    if value < 0:
        raise ValueError("Negative remote count")

    return value


def inspect_csv(path, id_field):
    with path.open(
        "r",
        newline="",
        encoding="utf-8-sig",
    ) as f:
        reader = csv.DictReader(f)

        headers = reader.fieldnames or []

        if id_field not in headers:
            raise ValueError(
                f"Required identifier field missing: {id_field}. "
                f"Available headers: {headers[:12]}"
            )

        count = 0
        blank_ids = 0

        for row in reader:
            count += 1

            if not (row.get(id_field) or "").strip():
                blank_ids += 1

    return {
        "rows": count,
        "blank_identifiers": blank_ids,
        "columns": headers,
    }


def acquire_city(source):
    city = source["city"]
    directory = RAW / city / "calls_2025"
    directory.mkdir(parents=True, exist_ok=True)

    months = []

    for month in range(1, 13):
        first, last = monthly_bounds(2025, month)
        key = f"2025-{month:02d}"

        condition = (
            f"{source['date_field']} >= '{first}T00:00:00'"
            f" AND "
            f"{source['date_field']} < '{last}T00:00:00'"
        )

        target = directory / f"{city}_{key}.csv"

        entry = {
            "month": key,
            "source_id": source["id"],
            "source_url": source["base"],
            "filter": condition,
            "checked_utc": utc_now(),
        }

        try:
            expected = count_remote_rows(
                source, condition
            )

            entry["remote_expected_rows"] = expected

            if expected > MAX_MONTHLY_RECORDS:
                raise ValueError(
                    "Monthly count exceeds limit; "
                    "requires smaller date partitions"
                )

            url = source["base"] + ".csv?" + urlencode({
                "$where": condition,
                "$limit": str(MAX_MONTHLY_RECORDS),
            })

            entry["download_status"] = download(
                url, target, MAX_MONTHLY_BYTES
            )

            inspection = inspect_csv(
                target, source["id_field"]
            )

            entry["local_rows"] = inspection["rows"]
            entry["blank_ids"] = inspection[
                "blank_identifiers"
            ]
            entry["columns"] = inspection["columns"]
            entry["sha256"] = checksum(target)
            entry["file_size_bytes"] = target.stat().st_size
            entry["local_file"] = str(
                target.relative_to(ROOT)
            )

            entry["status"] = (
                "verified_count"
                if inspection["rows"] == expected
                else "COUNT_MISMATCH"
            )

        except Exception as exc:
            entry["status"] = "FAILED"
            entry["error"] = str(exc)

        months.append(entry)

    complete = [
        m for m in months
        if m["status"] == "verified_count"
    ]

    return {
        "city": city,
        "source_id": source["id"],
        "year": 2025,
        "verified_months": len(complete),
        "total_verified_rows": sum(
            m["local_rows"] for m in complete
        ),
        "months": months,
        "all_12_months_verified": len(complete) == 12,
    }


def acquire_berlin_daily():
    url = (
        "https://raw.githubusercontent.com/"
        "Berliner-Feuerwehr/BF-Open-Data/main/"
        "Datasets/Daily_Data/"
        "BFw_mission_data_daily.csv"
    )

    target = RAW / "berlin/BFw_mission_data_daily.csv"

    result = {
        "source_url": url,
        "checked_utc": utc_now(),
    }

    try:
        result["download_status"] = download(
            url, target, 30 * 1024 * 1024
        )

        with target.open(
            "r",
            encoding="utf-8-sig",
            newline=""
        ) as f:
            reader = csv.reader(f)
            headers = next(reader, None)

            if not headers:
                raise ValueError("Berlin CSV header missing")

            count = sum(1 for _ in reader)

        result.update({
            "status": "downloaded_schema_checked",
            "rows": count,
            "columns": headers,
            "sha256": checksum(target),
            "local_file": str(target.relative_to(ROOT)),
        })

    except Exception as exc:
        result["status"] = "FAILED"
        result["error"] = str(exc)

    return result


def normalize(name):
    text = unicodedata.normalize("NFKD", str(name))
    text = "".join(
        ch for ch in text
        if not unicodedata.combining(ch)
    )
    text = text.casefold().strip()
    text = re.sub(r"\bfire station\b", "", text)
    return re.sub(r"[^a-z0-9]", "", text)


def ods_rows(path):
    with zipfile.ZipFile(path) as archive:
        root = ET.fromstring(
            archive.read("content.xml")
        )

    for table in root.iter(T + "table"):
        sheet_name = table.attrib.get(
            T + "name", ""
        )

        if sheet_name != "Datasheet":
            continue

        for row in table.iter(T + "table-row"):
            values = []

            for cell in row:
                if cell.tag not in (
                    T + "table-cell",
                    T + "covered-table-cell"
                ):
                    continue

                fragments = [
                    "".join(p.itertext())
                    for p in cell.iter(X + "p")
                ]

                value = " ".join(fragments).strip()

                if not value:
                    value = str(
                        cell.attrib.get(O + "value", "")
                    )

                repeat = int(
                    cell.attrib.get(
                        T + "number-columns-repeated", "1"
                    )
                )

                remaining = max(0, 12 - len(values))

                values.extend(
                    [value] * min(repeat, remaining)
                )

                if len(values) >= 12:
                    break

            if any(v.strip() for v in values):
                yield values


def match_london_stations():
    path = (
        RAW / "london/"
        "england_fire_stations_2025_official.ods"
    )

    result = {
        "source_file": str(path.relative_to(ROOT)),
        "coordinate_system": "OSGB36 / British National Grid",
        "coordinates_converted_to_wgs84": False,
    }

    if not path.is_file():
        result["status"] = "FAILED"
        result["error"] = "Official ODS not found"
        return result

    try:
        rows = ods_rows(path)
        headers = next(rows)

        positions = {
            str(value).strip().upper(): index
            for index, value in enumerate(headers)
        }

        required = [
            "FRS_FULLNAME",
            "STATION_NAME",
            "STATION_EASTING",
            "STATION_NORTHING",
        ]

        missing = [
            name for name in required
            if name not in positions
        ]

        if missing:
            raise ValueError(
                f"Missing expected ODS columns: {missing}"
            )

        def value(row, name):
            position = positions[name]

            if position >= len(row):
                return ""

            return str(row[position]).strip()

        official = defaultdict(list)

        for row in rows:
            frs = value(row, "FRS_FULLNAME")

            if "london" not in frs.casefold():
                continue

            name = value(row, "STATION_NAME")

            if not name:
                continue

            easting = value(row, "STATION_EASTING")
            northing = value(row, "STATION_NORTHING")

            try:
                e = float(easting)
                n = float(northing)

                if not (
                    0 < e < 700000
                    and 0 < n < 1300000
                ):
                    raise ValueError(
                        "Out-of-range grid reference"
                    )

                valid_grid = True

            except ValueError:
                valid_grid = False

            official[normalize(name)].append({
                "name": name,
                "easting": easting,
                "northing": northing,
                "valid_grid": valid_grid,
            })

        if not DB.is_file():
            raise FileNotFoundError(DB)

        db = sqlite3.connect(
            f"file:{DB}?mode=ro",
            uri=True,
        )

        try:
            deployed = db.execute("""
                SELECT station_name, COUNT(*)
                FROM mobilisations
                GROUP BY station_name
                ORDER BY COUNT(*) DESC
            """).fetchall()
        finally:
            db.close()

        output_rows = []
        matches = 0
        valid_grid_matches = 0
        matched_sevk_rows = 0
        unmatched = []

        for station, row_count in deployed:
            candidates = official.get(
                normalize(station), []
            )

            if len(candidates) == 1:
                candidate = candidates[0]
                status = "unique_name_match"
                matches += 1
                matched_sevk_rows += row_count

                if candidate["valid_grid"]:
                    valid_grid_matches += 1

            elif len(candidates) > 1:
                candidate = {}
                status = "ambiguous_name"

            else:
                candidate = {}
                status = "unmatched"

                unmatched.append({
                    "name": station,
                    "rows": row_count,
                })

            output_rows.append({
                "deployed_station": station,
                "mobilisation_rows": row_count,
                "official_station": candidate.get(
                    "name", ""
                ),
                "easting": candidate.get(
                    "easting", ""
                ),
                "northing": candidate.get(
                    "northing", ""
                ),
                "valid_grid": candidate.get(
                    "valid_grid", False
                ),
                "status": status,
            })

        csv_file = (
            OUT / "london_station_crosswalk.csv"
        )

        with csv_file.open(
            "w", newline="", encoding="utf-8"
        ) as f:
            writer = csv.DictWriter(
                f,
                fieldnames=list(output_rows[0].keys())
            )
            writer.writeheader()
            writer.writerows(output_rows)

        result.update({
            "status": "parsed",
            "official_london_station_names":
                sum(len(v) for v in official.values()),
            "deployed_station_names": len(deployed),
            "uniquely_matched_station_names": matches,
            "matched_with_valid_grid":
                valid_grid_matches,
            "matched_mobilisation_rows":
                matched_sevk_rows,
            "unmatched_top_10": unmatched[:10],
            "crosswalk_file": str(
                csv_file.relative_to(ROOT)
            ),
            "ods_sha256": checksum(path),
        })

    except Exception as exc:
        result["status"] = "FAILED"
        result["error"] = str(exc)

    return result


def main():
    report = {
        "project": "FromNCharge",
        "stage": "0.7",
        "generated_utc": utc_now(),
        "study_year": 2025,
        "san_francisco": acquire_city(SOURCES[0]),
        "seattle": acquire_city(SOURCES[1]),
        "berlin_daily": acquire_berlin_daily(),
        "london_stations": match_london_stations(),
        "synthetic_records_generated": False,
        "original_london_database_modified": False,
    }

    output = OUT / "stage07_acquisition_report.json"

    output.write_text(
        json.dumps(
            report,
            indent=2,
            ensure_ascii=False
        ) + "\n",
        encoding="utf-8"
    )

    print("STAGE07_REPORT_SAVED")


if __name__ == "__main__":
    main()
