#!/usr/bin/env python3
"""FromNCharge: fixed-date Geofabrik OSM acquisition."""

import hashlib
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path("/home/msoylu/alper/FromNCharge")
RAW = ROOT / "data/raw/roads"
REPORT = ROOT / "results/tables/stage10a_osm_audit.json"

SOURCES = {
    "san_francisco": {
        "region": "Northern California",
        "filename": "norcal-260101.osm.pbf",
        "url": "https://download.geofabrik.de/north-america/us/california/norcal-260101.osm.pbf",
        "expected_bytes": 630703883,
    },
    "seattle": {
        "region": "Washington State",
        "filename": "washington-260101.osm.pbf",
        "url": "https://download.geofabrik.de/north-america/us/washington-260101.osm.pbf",
        "expected_bytes": 346020161,
    },
    "berlin": {
        "region": "Berlin",
        "filename": "berlin-260101.osm.pbf",
        "url": "https://download.geofabrik.de/europe/germany/berlin-260101.osm.pbf",
        "expected_bytes": 95916520,
    },
    "london": {
        "region": "Greater London",
        "filename": "greater-london-260101.osm.pbf",
        "url": "https://download.geofabrik.de/europe/united-kingdom/england/greater-london-260101.osm.pbf",
        "expected_bytes": 120588408,
    },
}


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def http_request(url, headers=None):
    return Request(
        url,
        headers={
            "User-Agent": "FromNCharge-Research/0.10A",
            "Accept-Encoding": "identity",
            **(headers or {}),
        },
    )


def progress(city, label, completed, total, start):
    elapsed = max(time.monotonic() - start, 0.01)

    percent = 100 * completed / total
    mib = completed / (1024 * 1024)
    total_mib = total / (1024 * 1024)
    speed = mib / elapsed

    text = (
        f"{city}: {label} "
        f"{percent:6.2f}% | "
        f"{mib:,.1f}/{total_mib:,.1f} MiB | "
        f"{speed:.2f} MiB/s"
    )

    sys.stdout.write("\r" + text.ljust(125))
    sys.stdout.flush()


def finish_progress():
    sys.stdout.write("\r" + " " * 125 + "\r")
    sys.stdout.flush()


def source_md5(url):
    with urlopen(
        http_request(url + ".md5"),
        timeout=60,
    ) as response:
        payload = response.read(4096).decode(
            "utf-8", errors="replace"
        )

    match = re.search(
        r"\b[0-9a-fA-F]{32}\b",
        payload,
    )

    if not match:
        raise ValueError(
            "Publisher MD5 checksum could not be parsed"
        )

    return match.group(0).lower()


def verify_file(path, expected_size, expected_md5, city):
    if path.stat().st_size != expected_size:
        raise ValueError("File size mismatch")

    md5 = hashlib.md5()
    sha256 = hashlib.sha256()

    done = 0
    start = time.monotonic()
    last_update = 0

    with path.open("rb") as handle:
        while True:
            block = handle.read(8 * 1024 * 1024)

            if not block:
                break

            md5.update(block)
            sha256.update(block)
            done += len(block)

            now = time.monotonic()

            if now - last_update >= 1:
                progress(
                    city, "VERIFYING",
                    done, expected_size, start
                )
                last_update = now

    finish_progress()

    if md5.hexdigest() != expected_md5:
        raise ValueError(
            "Official publisher MD5 verification FAILED"
        )

    return {
        "md5": md5.hexdigest(),
        "sha256": sha256.hexdigest(),
    }


def acquire(city, source):
    directory = RAW / city
    directory.mkdir(parents=True, exist_ok=True)

    target = directory / source["filename"]
    partial = directory / (
        source["filename"] + ".part"
    )

    expected_size = source["expected_bytes"]

    result = {
        "region": source["region"],
        "source_url": source["url"],
        "source_snapshot": "2026-01-01",
        "expected_bytes": expected_size,
        "file": str(target.relative_to(ROOT)),
        "license": "OpenStreetMap ODbL",
        "status": "FAILED",
    }

    expected_md5 = source_md5(source["url"])
    result["publisher_md5"] = expected_md5

    if target.exists():
        hashes = verify_file(
            target, expected_size,
            expected_md5, city
        )
        result.update({
            "status": "EXISTING_VERIFIED",
            "size_bytes": target.stat().st_size,
            **hashes,
        })
        return result

    if (
        partial.exists()
        and partial.stat().st_size > expected_size
    ):
        raise ValueError(
            "Existing partial file exceeds expected size"
        )

    attempts = 0
    last_error = None
    restarted = 0
    resumed = 0

    while attempts < 5:
        attempts += 1

        existing = (
            partial.stat().st_size
            if partial.exists()
            else 0
        )

        if existing == expected_size:
            break

        headers = {}

        if existing:
            headers["Range"] = f"bytes={existing}-"

        try:
            request = http_request(
                source["url"], headers
            )

            with urlopen(
                request, timeout=150
            ) as response:
                status = response.status

                if status == 206:
                    header = response.headers.get(
                        "Content-Range", ""
                    )
                    match = re.fullmatch(
                        r"bytes (\d+)-(\d+)/(\d+)",
                        header
                    )

                    if (
                        match is None
                        or int(match.group(1)) != existing
                        or int(match.group(3)) != expected_size
                    ):
                        raise ValueError(
                            "Invalid HTTP Content-Range"
                        )

                    mode = "ab" if existing else "wb"

                    if existing:
                        resumed += 1

                elif status == 200:
                    mode = "wb"

                    if existing:
                        restarted += 1
                else:
                    raise ValueError(
                        f"Unexpected HTTP status: {status}"
                    )

                started = time.monotonic()
                last_update = 0

                with partial.open(mode) as handle:
                    while True:
                        block = response.read(
                            1024 * 1024
                        )

                        if not block:
                            break

                        handle.write(block)
                        completed = handle.tell()

                        if completed > expected_size:
                            raise ValueError(
                                "Downloaded bytes exceed source size"
                            )

                        now = time.monotonic()

                        if now - last_update >= 2:
                            progress(
                                city,
                                "DOWNLOADING",
                                completed,
                                expected_size,
                                started,
                            )
                            last_update = now

                finish_progress()

            if partial.stat().st_size == expected_size:
                last_error = None
                break

            last_error = (
                "Connection ended before expected file size"
            )

        except Exception as exc:
            finish_progress()
            last_error = (
                type(exc).__name__ + ": " + str(exc)
            )

        if attempts < 5:
            time.sleep(min(2 * attempts, 10))

    result.update({
        "attempts": attempts,
        "resumed_requests": resumed,
        "restarted_requests": restarted,
    })

    actual = (
        partial.stat().st_size
        if partial.exists()
        else 0
    )

    if actual != expected_size:
        result.update({
            "status": "PARTIAL_RETRYABLE",
            "partial_bytes": actual,
            "last_error": last_error,
        })
        return result

    try:
        hashes = verify_file(
            partial,
            expected_size,
            expected_md5,
            city,
        )

        partial.replace(target)

        result.update({
            "status": "DOWNLOADED_VERIFIED",
            "size_bytes": expected_size,
            **hashes,
        })

    except Exception as exc:
        result.update({
            "status": "CHECKSUM_FAILED",
            "partial_bytes": actual,
            "last_error": str(exc),
        })

    return result


def save_report(report):
    REPORT.parent.mkdir(
        parents=True, exist_ok=True
    )

    temporary = REPORT.with_suffix(".json.part")

    temporary.write_text(
        json.dumps(
            report,
            indent=2,
            ensure_ascii=False
        ) + "\n",
        encoding="utf-8",
    )

    temporary.replace(REPORT)


def main():
    report = {
        "project": "FromNCharge",
        "stage": "0.10A",
        "generated_utc": utc_now(),
        "source": "Geofabrik OpenStreetMap extracts",
        "data_reference": "2025-year-end road network approximation",
        "city_boundaries_clipped": False,
        "routing_graph_built": False,
        "historical_road_closures_verified": False,
        "synthetic_records_generated": False,
        "cities": {},
    }

    for city, source in SOURCES.items():
        try:
            item = acquire(city, source)

        except Exception as exc:
            item = {
                "status": "FAILED",
                "region": source["region"],
                "source_url": source["url"],
                "error": (
                    type(exc).__name__ + ": " + str(exc)
                )[:350],
            }

        report["cities"][city] = item
        save_report(report)

    report["completed_utc"] = utc_now()
    report["verified_cities"] = sum(
        item["status"] in (
            "DOWNLOADED_VERIFIED",
            "EXISTING_VERIFIED",
        )
        for item in report["cities"].values()
    )

    save_report(report)


if __name__ == "__main__":
    main()
