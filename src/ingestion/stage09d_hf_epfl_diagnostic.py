#!/usr/bin/env python3
"""FromNCharge: EPFL diagnostics and verified KIT HF download."""

import csv
import hashlib
import json
import re
import time

from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path("/home/msoylu/alper/FromNCharge")
TABLES = ROOT / "results/tables"
ENERGY = ROOT / "data/processed/energy"
KIT = ROOT / "data/raw/energy/kit"
REPORT = TABLES / "stage09d_hf_epfl_diagnostic.json"


def diagnose_epfl():
    sessions_file = (
        TABLES / "epfl_ccs_session_linkage.csv"
    )
    points_file = (
        ENERGY / "epfl_observed_ccs_power.csv"
    )

    reference = defaultdict(set)
    observed = defaultdict(set)
    refs_by_id = defaultdict(set)
    measurement_rows = Counter()
    sample_ids = defaultdict(list)

    with sessions_file.open(
        newline="", encoding="utf-8-sig"
    ) as f:
        for row in csv.DictReader(f):
            connector = (
                row["ccs"].strip()
                .upper().replace(" ", "")
            )
            sid = row["session"].strip()

            reference[connector].add(sid)
            refs_by_id[sid].add(connector)

            if len(sample_ids[connector]) < 5:
                sample_ids[connector].append(sid)

    with points_file.open(
        newline="", encoding="utf-8-sig"
    ) as f:
        for row in csv.DictReader(f):
            connector = (
                row["ccs"].strip()
                .upper().replace(" ", "")
            )
            sid = row["session"].strip()

            observed[connector].add(sid)
            measurement_rows[connector] += 1

    diagnostics = {}

    for connector in sorted(
        set(reference) | set(observed)
    ):
        registered = reference[connector]
        measured = observed[connector]

        unmatched = sorted(
            measured - registered,
            key=lambda x: (len(x), x)
        )

        no_observations = sorted(
            registered - measured,
            key=lambda x: (len(x), x)
        )

        cross_connector = [
            sid for sid in unmatched
            if sid in refs_by_id
            and connector not in refs_by_id[sid]
        ]

        diagnostics[connector] = {
            "registered_session_keys":
                len(registered),

            "observed_session_keys":
                len(measured),

            "exact_key_matches":
                len(registered & measured),

            "unmatched_observed_keys":
                len(unmatched),

            "registered_without_observed_key":
                len(no_observations),

            "measurement_rows":
                measurement_rows[connector],

            "id_found_on_other_connector":
                len(cross_connector),

            "registered_id_samples":
                sample_ids[connector],

            "unmatched_observed_samples":
                unmatched[:8],

            "missing_observation_samples":
                no_observations[:8],

            "cross_connector_samples":
                cross_connector[:8],
        }

    return {
        "status": "DIAGNOSED",
        "connectors": diagnostics,
        "automatic_id_remapping": False,
        "source_records_modified": False,
    }


def publisher_metadata():
    path = (
        KIT / "zenodo_record_17866847.json"
    )

    metadata = json.loads(
        path.read_text(encoding="utf-8")
    )

    matches = [
        item for item in metadata["files"]
        if item["key"] == "ev-charging_hf.parquet"
    ]

    if len(matches) != 1:
        raise ValueError(
            "KIT HF source not uniquely identified"
        )

    item = matches[0]

    size = int(item["size"])

    algorithm, expected = (
        item["checksum"].split(":", 1)
    )

    if (
        algorithm.lower() != "md5"
        or not re.fullmatch(
            r"[0-9a-fA-F]{32}", expected
        )
    ):
        raise ValueError(
            "Unexpected publisher checksum format"
        )

    url = item.get(
        "links", {}
    ).get("self")

    if not url or not url.startswith("https://"):
        raise ValueError(
            "Secure publisher download link missing"
        )

    return (
        url,
        size,
        expected.lower()
    )


def verify_complete(
    path, expected_size, expected_md5
):
    if (
        not path.exists()
        or path.stat().st_size != expected_size
    ):
        return None

    md5 = hashlib.md5()
    sha256 = hashlib.sha256()

    with path.open("rb") as handle:
        for block in iter(
            lambda: handle.read(
                8 * 1024 * 1024
            ),
            b""
        ):
            md5.update(block)
            sha256.update(block)

    if md5.hexdigest() != expected_md5:
        raise ValueError(
            "Publisher MD5 checksum mismatch"
        )

    return sha256.hexdigest()


def acquire_kit_hf():
    url, expected_size, expected_md5 = (
        publisher_metadata()
    )

    target = (
        KIT / "ev-charging_hf.parquet"
    )

    partial = (
        KIT / "ev-charging_hf.parquet.part"
    )

    KIT.mkdir(
        parents=True, exist_ok=True
    )

    result = {
        "doi": "10.5281/zenodo.17866847",
        "expected_bytes": expected_size,
        "expected_md5": expected_md5,
        "destination": str(target),
        "new_server": True,
    }

    if target.exists():
        try:
            verified = verify_complete(
                target,
                expected_size,
                expected_md5
            )

            if verified is None:
                result["status"] = (
                    "FAILED_EXISTING_FILE_SIZE"
                )
                result["actual_bytes"] = (
                    target.stat().st_size
                )
            else:
                result["status"] = (
                    "EXISTING_VERIFIED"
                )
                result["sha256"] = verified
                result["downloaded_again"] = False

        except Exception as exc:
            result["status"] = (
                "FAILED_EXISTING_FILE_INTEGRITY"
            )
            result["error"] = str(exc)

        return result

    attempts = 0
    last_error = None
    resumed_requests = 0
    restarted_requests = 0

    while attempts < 7:
        attempts += 1

        existing = (
            partial.stat().st_size
            if partial.exists()
            else 0
        )

        if existing > expected_size:
            result["status"] = (
                "FAILED_PARTIAL_SIZE"
            )
            result["partial_bytes"] = existing
            return result

        if existing == expected_size:
            break

        headers = {
            "User-Agent":
                "FromNCharge-Research/0.9D",
            "Accept-Encoding": "identity",
        }

        if existing:
            headers["Range"] = (
                f"bytes={existing}-"
            )

        try:
            request = Request(
                url, headers=headers
            )

            with urlopen(
                request, timeout=150
            ) as response:

                status = response.status

                if existing and status == 206:
                    content_range = (
                        response.headers.get(
                            "Content-Range", ""
                        )
                    )

                    match = re.fullmatch(
                        r"bytes (\d+)-(\d+)/(\d+)",
                        content_range
                    )

                    if (
                        not match
                        or int(match.group(1))
                        != existing
                        or int(match.group(3))
                        != expected_size
                    ):
                        raise ValueError(
                            "Invalid resume Content-Range"
                        )

                    mode = "ab"
                    resumed_requests += 1

                elif status == 200:
                    mode = "wb"

                    if existing:
                        restarted_requests += 1

                elif (
                    not existing
                    and status == 206
                ):
                    content_range = (
                        response.headers.get(
                            "Content-Range", ""
                        )
                    )

                    if not content_range.startswith(
                        "bytes 0-"
                    ):
                        raise ValueError(
                            "Unexpected partial response"
                        )

                    mode = "wb"

                else:
                    raise ValueError(
                        f"Unexpected HTTP status {status}"
                    )

                with partial.open(mode) as f:
                    while True:
                        block = response.read(
                            8 * 1024 * 1024
                        )

                        if not block:
                            break

                        f.write(block)

                        if f.tell() > expected_size:
                            raise ValueError(
                                "Publisher size exceeded"
                            )

            last_error = None

        except (KeyboardInterrupt, SystemExit):
            raise

        except Exception as exc:
            last_error = (
                f"{type(exc).__name__}: {exc}"
            )
            time.sleep(
                min(attempts * 2, 12)
            )

    partial_size = (
        partial.stat().st_size
        if partial.exists()
        else 0
    )

    result["attempts"] = attempts
    result["resumed_requests"] = resumed_requests
    result["restarted_requests"] = restarted_requests

    if partial_size != expected_size:
        result.update({
            "status": "PARTIAL_RETRYABLE",
            "partial_bytes": partial_size,
            "last_error": last_error,
        })
        return result

    try:
        verified = verify_complete(
            partial,
            expected_size,
            expected_md5
        )

        if verified is None:
            raise ValueError(
                "Size changed during validation"
            )

        partial.replace(target)

        result.update({
            "status": "DOWNLOADED_VERIFIED",
            "actual_bytes": expected_size,
            "sha256": verified,
            "downloaded_again": True,
        })

    except Exception as exc:
        result.update({
            "status": "FAILED_CHECKSUM",
            "partial_bytes": partial_size,
            "last_error": str(exc),
        })

    return result


def main():
    report = {
        "project": "FromNCharge",
        "stage": "0.9D",
        "utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "synthetic_records_created": False,
    }

    try:
        report["epfl"] = diagnose_epfl()

    except Exception as exc:
        report["epfl"] = {
            "status": "FAILED",
            "error": (
                f"{type(exc).__name__}: {exc}"
            ),
        }

    try:
        report["kit_hf"] = acquire_kit_hf()

    except KeyboardInterrupt:
        partial = (
            KIT / "ev-charging_hf.parquet.part"
        )

        report["kit_hf"] = {
            "status": "INTERRUPTED_PARTIAL",
            "partial_bytes": (
                partial.stat().st_size
                if partial.exists()
                else 0
            ),
        }

    except Exception as exc:
        report["kit_hf"] = {
            "status": "FAILED",
            "error": (
                f"{type(exc).__name__}: {exc}"
            ),
        }

    TABLES.mkdir(
        parents=True, exist_ok=True
    )

    REPORT.write_text(
        json.dumps(
            report,
            indent=2,
            ensure_ascii=False
        ) + "\n",
        encoding="utf-8"
    )


if __name__ == "__main__":
    main()
