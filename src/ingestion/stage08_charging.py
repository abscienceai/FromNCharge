#!/usr/bin/env python3
"""FromNCharge Stage 0.8: real charging network snapshots."""

import csv
import hashlib
import io
import json
import math
import os
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path("/home/msoylu/alper/FromNCharge")
RAW = ROOT / "data/raw/charging"
OUT = ROOT / "results/tables/stage08_charging_audit.json"

AFDC = (
    "https://developer.nlr.gov/api/"
    "alt-fuel-stations/v1/nearest.json"
)

BNA = (
    "https://data.bundesnetzagentur.de/"
    "Bundesnetzagentur/DE/Fachthemen/"
    "ElektrizitaetundGas/E-Mobilitaet/"
    "Ladesaeulenregister_BNetzA_2026-09-01.csv"
)

LONDON = (
    "https://gis.london.gov.uk/arcgis/rest/"
    "services/apps/Air_Quality_map_service_01/"
    "MapServer/14/query"
)

MAX_SIZE = 110 * 1024 * 1024


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1048576), b""):
            h.update(block)
    return h.hexdigest()


def fetch_json(url, headers=None):
    request = Request(
        url,
        headers={
            "User-Agent": "FromNCharge-Research/0.8",
            "Accept": "application/json",
            **(headers or {}),
        },
    )

    with urlopen(request, timeout=90) as response:
        payload = response.read(60_000_001)

    if len(payload) > 60_000_000:
        raise ValueError("API response exceeded limit")

    result = json.loads(payload)

    if isinstance(result, dict) and "error" in result:
        raise ValueError(
            "Remote API returned an error object"
        )

    return result


def save_json_snapshot(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)

    if path.exists():
        return "preserved_existing"

    temporary = path.with_suffix(".json.part")

    try:
        temporary.write_text(
            json.dumps(
                payload,
                ensure_ascii=False,
                separators=(",", ":")
            ),
            encoding="utf-8"
        )
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)

    return "downloaded"


def download_file(url, path):
    path.parent.mkdir(parents=True, exist_ok=True)

    if path.exists():
        return "preserved_existing"

    temporary = path.with_suffix(
        path.suffix + ".part"
    )

    try:
        request = Request(
            url,
            headers={
                "User-Agent": "FromNCharge-Research/0.8"
            },
        )

        total = 0

        with urlopen(request, timeout=120) as response:
            content_type = response.headers.get(
                "Content-Type", ""
            ).lower()

            if "text/html" in content_type:
                raise ValueError(
                    "Received HTML instead of CSV"
                )

            with temporary.open("wb") as f:
                while True:
                    chunk = response.read(1048576)

                    if not chunk:
                        break

                    total += len(chunk)

                    if total > MAX_SIZE:
                        raise ValueError(
                            "Source exceeded size limit"
                        )

                    f.write(chunk)

        with temporary.open("rb") as f:
            beginning = f.read(512).lstrip().lower()

        if not total or beginning.startswith(
            (b"<html", b"<!doctype", b"{")
        ):
            raise ValueError(
                "Unexpected response instead of CSV"
            )

        temporary.replace(path)

        return "downloaded"

    finally:
        temporary.unlink(missing_ok=True)


def valid_coords(lat, lon):
    try:
        lat = float(lat)
        lon = float(lon)
        return (
            math.isfinite(lat)
            and math.isfinite(lon)
            and -90 <= lat <= 90
            and -180 <= lon <= 180
        )
    except (TypeError, ValueError):
        return False


def acquire_us(city, latitude, longitude):
    path = (
        RAW / city / "afdc_station_snapshot.json"
    )

    result = {
        "source": "DOE / NLR AFDC",
        "scope": "25-mile-radius catchment",
        "snapshot_type": "current_at_download",
        "historical_2025_snapshot": False,
    }

    try:
        params = {
            "latitude": latitude,
            "longitude": longitude,
            "radius": 25,
            "fuel_type": "ELEC",
            "access": "all",
            "status": "all",
            "limit": "all",
        }

        if not path.exists():
            url = AFDC + "?" + urlencode(params)

            # API key stays in a request header.
            # Never print or write a private key.
            key = os.environ.get(
                "NLR_API_KEY", "DEMO_KEY"
            )

            payload = fetch_json(
                url, headers={"X-Api-Key": key}
            )

            result["snapshot_action"] = (
                save_json_snapshot(path, payload)
            )
        else:
            result["snapshot_action"] = (
                "preserved_existing"
            )

        data = json.loads(
            path.read_text(encoding="utf-8")
        )

        stations = data.get("fuel_stations")

        if not isinstance(stations, list):
            raise ValueError(
                "Unexpected AFDC response schema"
            )

        expected = int(
            data.get("total_results", -1)
        )

        ids = [
            str(s.get("id"))
            for s in stations
        ]

        access = Counter(
            str(s.get("access_code", "unknown"))
            for s in stations
        )

        status = Counter(
            str(s.get("status_code", "unknown"))
            for s in stations
        )

        coords = sum(
            valid_coords(
                s.get("latitude"),
                s.get("longitude")
            )
            for s in stations
        )

        dc = sum(
            int(s.get("ev_dc_fast_num") or 0)
            for s in stations
        )

        result.update({
            "status": (
                "VERIFIED"
                if (
                    expected == len(stations)
                    and len(set(ids)) == len(ids)
                    and expected > 0
                )
                else "INCOMPLETE_OR_DUPLICATE"
            ),
            "remote_reported_total": expected,
            "downloaded_stations": len(stations),
            "unique_ids": len(set(ids)),
            "valid_coordinate_rows": coords,
            "dc_fast_ports_reported": dc,
            "access_categories": dict(access),
            "station_status_categories": dict(status),
            "sha256": digest(path),
            "file": str(path.relative_to(ROOT)),
            "downloaded_snapshot_file_mtime_utc":
                datetime.fromtimestamp(
                    path.stat().st_mtime,
                    timezone.utc
                ).isoformat(),
        })

    except Exception as exc:
        result["status"] = "FAILED"
        result["error"] = (
            f"{type(exc).__name__}: "
            f"{str(exc).split('?')[0][:180]}"
        )

    return result


def acquire_berlin():
    path = RAW / "berlin/bna_charging_snapshot.csv"

    result = {
        "source": "Bundesnetzagentur",
        "source_url": BNA,
        "license": "CC BY 4.0",
        "snapshot_type": "2026_register_export",
        "historical_2025_snapshot": False,
    }

    try:
        result["snapshot_action"] = download_file(
            BNA, path
        )

        raw_head = path.read_bytes()[:25000]

        encoding = "utf-8-sig"
        try:
            sample = raw_head.decode(encoding)
        except UnicodeDecodeError:
            encoding = "cp1252"
            sample = raw_head.decode(encoding)

        try:
            dialect = csv.Sniffer().sniff(
                sample,
                delimiters=";,\t"
            )
            delimiter = dialect.delimiter
        except csv.Error:
            delimiter = ";"

        with path.open(
            "r",
            encoding=encoding,
            errors="replace",
            newline=""
        ) as f:
            reader = csv.reader(
                f, delimiter=delimiter
            )

            headers = next(reader, None)

            if not headers or len(headers) < 3:
                raise ValueError(
                    "Invalid charging CSV header"
                )

            normalized = [
                h.strip().casefold()
                for h in headers
            ]

            city_index = next(
                (
                    i for i, h in enumerate(normalized)
                    if h in ("ort", "stadt", "city")
                ),
                None
            )

            all_rows = 0
            berlin_rows = 0

            for row in reader:
                if not any(row):
                    continue

                all_rows += 1

                if (
                    city_index is not None
                    and city_index < len(row)
                    and row[city_index].strip().casefold()
                    == "berlin"
                ):
                    berlin_rows += 1

        result.update({
            "status": (
                "VERIFIED_SCHEMA"
                if all_rows > 0
                else "EMPTY_DATA"
            ),
            "encoding": encoding,
            "delimiter": repr(delimiter),
            "headers": headers,
            "national_record_rows": all_rows,
            "berlin_rows_by_city_field": (
                berlin_rows
                if city_index is not None
                else None
            ),
            "city_column_detected":
                city_index is not None,
            "size_bytes": path.stat().st_size,
            "sha256": digest(path),
            "file": str(path.relative_to(ROOT)),
        })

    except Exception as exc:
        result["status"] = "FAILED"
        result["error"] = (
            f"{type(exc).__name__}: {str(exc)[:180]}"
        )

    return result


def acquire_london():
    path = RAW / "london/tfl_rapid_chargers.json"

    result = {
        "source": "Transport for London / GLA",
        "source_url": LONDON,
        "license": "Open Government Licence v2",
        "scope": "Rapid chargers only",
        "complete_london_charger_inventory": False,
        "historical_2025_snapshot": False,
    }

    try:
        if not path.exists():
            count_url = LONDON + "?" + urlencode({
                "where": "1=1",
                "returnCountOnly": "true",
                "f": "json",
            })

            count_data = fetch_json(count_url)
            expected = int(count_data["count"])

            if expected <= 0 or expected > 100000:
                raise ValueError(
                    "Unexpected ArcGIS layer record count"
                )

            features = []

            for offset in range(0, expected, 1000):
                params = {
                    "where": "1=1",
                    "outFields": "*",
                    "returnGeometry": "true",
                    "outSR": "4326",
                    "orderByFields": "objectid ASC",
                    "resultOffset": offset,
                    "resultRecordCount": 1000,
                    "f": "json",
                }

                batch = fetch_json(
                    LONDON + "?" + urlencode(params)
                )

                rows = batch.get("features")

                if not isinstance(rows, list):
                    raise ValueError(
                        "Invalid ArcGIS features response"
                    )

                if not rows:
                    raise ValueError(
                        "ArcGIS pagination stopped early"
                    )

                features.extend(rows)

                time.sleep(0.15)

            payload = {
                "source_url": LONDON,
                "download_utc": now(),
                "expected_count": expected,
                "features": features,
            }

            result["snapshot_action"] = (
                save_json_snapshot(path, payload)
            )
        else:
            result["snapshot_action"] = (
                "preserved_existing"
            )

        payload = json.loads(
            path.read_text(encoding="utf-8")
        )

        features = payload["features"]
        expected = int(payload["expected_count"])

        ids = [
            str(
                feature.get(
                    "attributes", {}
                ).get("objectid")
            )
            for feature in features
        ]

        valid = sum(
            valid_coords(
                feature.get(
                    "geometry", {}
                ).get("y"),
                feature.get(
                    "geometry", {}
                ).get("x")
            )
            for feature in features
        )

        result.update({
            "status": (
                "VERIFIED"
                if (
                    len(features) == expected
                    and len(set(ids)) == expected
                )
                else "COUNT_OR_ID_MISMATCH"
            ),
            "remote_expected_count": expected,
            "records": len(features),
            "unique_objectids": len(set(ids)),
            "valid_coordinate_rows": valid,
            "sha256": digest(path),
            "file": str(path.relative_to(ROOT)),
        })

    except Exception as exc:
        result["status"] = "FAILED"
        result["error"] = (
            f"{type(exc).__name__}: {str(exc)[:180]}"
        )

    return result


def main():
    results = {
        "project": "FromNCharge",
        "stage": "0.8",
        "execution_utc": now(),
        "synthetic_records_created": False,
        "sources": {
            "san_francisco": acquire_us(
                "san_francisco", 37.7749, -122.4194
            ),
            "seattle": acquire_us(
                "seattle", 47.6062, -122.3321
            ),
            "berlin": acquire_berlin(),
            "london": acquire_london(),
        },
    }

    OUT.parent.mkdir(parents=True, exist_ok=True)

    OUT.write_text(
        json.dumps(
            results,
            indent=2,
            ensure_ascii=False
        ) + "\n",
        encoding="utf-8"
    )

    print("STAGE08_REPORT_WRITTEN")


if __name__ == "__main__":
    main()
