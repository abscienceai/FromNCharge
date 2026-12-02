#!/usr/bin/env python3
"""EPFL temporal linkage diagnostic and KIT Parquet metadata audit."""

import csv
import hashlib
import json
import math
import statistics

from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path("/home/msoylu/alper/FromNCharge")
TABLES = ROOT / "results/tables"
PROCESSED = ROOT / "data/processed/energy"
KIT = ROOT / "data/raw/energy/kit"
EPFL = ROOT / "data/raw/energy/epfl_dc"

OUTPUT = TABLES / "stage09e_temporal_alignment.json"
CANDIDATES = TABLES / "epfl_temporal_candidates.csv"

TOLERANCE_MINUTES = 5
TOL = TOLERANCE_MINUTES / 1440.0


def number(raw):
    try:
        value = float(raw)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError):
        return None


def sha256(path):
    digest = hashlib.sha256()

    with path.open("rb") as handle:
        for block in iter(
            lambda: handle.read(1024 * 1024),
            b""
        ):
            digest.update(block)

    return digest.hexdigest()


def read_sessions():
    sessions = defaultdict(list)
    seen = set()
    duplicates = Counter()

    source = TABLES / "epfl_ccs_session_linkage.csv"

    with source.open(
        newline="", encoding="utf-8-sig"
    ) as handle:
        reader = csv.DictReader(handle)

        for row in reader:
            port = row["ccs"].strip()
            sid = row["session"].strip()

            arrival = number(
                row["arrival_excel_serial"]
            )
            departure = number(
                row["departure_excel_serial"]
            )

            if (
                arrival is None
                or departure is None
                or departure < arrival
            ):
                raise ValueError(
                    f"Invalid time window: {port}/{sid}"
                )

            key = (port, sid)

            if key in seen:
                duplicates[port] += 1
                continue

            seen.add(key)

            sessions[port].append({
                "id": sid,
                "start": arrival,
                "end": departure,
                "energy_wh": number(
                    row["reported_energy_wh"]
                ),
            })

    for port in sessions:
        sessions[port].sort(
            key=lambda x: (x["start"], x["id"])
        )

    return sessions, dict(duplicates)


def read_measurements():
    observations = defaultdict(
        lambda: {
            "times": [],
            "positive": 0,
            "negative": 0,
        }
    )

    total_rows = 0
    invalid_timestamps = 0

    path = PROCESSED / "epfl_observed_ccs_power.csv"

    with path.open(
        newline="", encoding="utf-8-sig"
    ) as handle:
        reader = csv.DictReader(handle)

        for row in reader:
            total_rows += 1

            port = row["ccs"].strip()
            sid = row["session"].strip()

            timestamp = number(
                row["excel_datetime_serial"]
            )
            power = number(row["ac_power_w"])

            if timestamp is None:
                invalid_timestamps += 1
                continue

            item = observations[(port, sid)]
            item["times"].append(timestamp)

            if power is not None:
                if power > 0:
                    item["positive"] += 1
                elif power < 0:
                    item["negative"] += 1

    return observations, total_rows, invalid_timestamps


def audit_alignment(sessions, observations):
    candidate_rows = []
    results = {}

    for port in sorted(sessions):
        official = sessions[port]

        observed = [
            (key, item)
            for key, item in observations.items()
            if key[0] == port
        ]

        observed.sort(
            key=lambda x: min(x[1]["times"])
        )

        reference_ids = {
            item["id"] for item in official
        }

        # Test chronological alignment as a diagnostic only.
        order_differences = []

        for (_, item), reference in zip(
            observed, official
        ):
            first = min(item["times"])

            order_differences.append(
                (first - reference["start"]) * 1440
            )

        matched_reference_counts = Counter()
        rows = []

        for (connector, sid), item in observed:
            times = item["times"]

            first = min(times)
            last = max(times)

            candidates = [
                reference
                for reference in official
                if (
                    first >= reference["start"] - TOL
                    and last <= reference["end"] + TOL
                )
            ]

            candidates.sort(
                key=lambda x: (
                    abs(first - x["start"])
                    + abs(last - x["end"]),
                    x["id"],
                )
            )

            selected = (
                candidates[0]
                if len(candidates) == 1
                else None
            )

            if selected:
                matched_reference_counts[
                    selected["id"]
                ] += 1

            if len(candidates) == 1:
                category = "single_time_window_candidate"
            elif len(candidates) > 1:
                category = "ambiguous_time_windows"
            else:
                category = "no_containing_time_window"

            row = {
                "connector": connector,
                "observed_id": sid,
                "observed_points": len(times),
                "first_excel_serial": first,
                "last_excel_serial": last,
                "candidate_count": len(candidates),
                "candidate_id": (
                    selected["id"] if selected else ""
                ),
                "category": category,
                "arrival_delta_min": (
                    round(
                        (first - selected["start"]) * 1440,
                        3
                    )
                    if selected else None
                ),
                "departure_delta_min": (
                    round(
                        (last - selected["end"]) * 1440,
                        3
                    )
                    if selected else None
                ),
                "candidate_overlap_fraction": (
                    round(
                        sum(
                            selected["start"] - TOL
                            <= t <=
                            selected["end"] + TOL
                            for t in times
                        ) / len(times),
                        5
                    )
                    if selected else None
                ),
            }

            rows.append(row)
            candidate_rows.append(row)

        unique = [
            r for r in rows
            if r["category"]
            == "single_time_window_candidate"
        ]

        reciprocal = [
            r for r in unique
            if matched_reference_counts[
                r["candidate_id"]
            ] == 1
        ]

        absolute_order_differences = sorted(
            abs(value)
            for value in order_differences
        )

        p90 = (
            absolute_order_differences[
                min(
                    len(absolute_order_differences) - 1,
                    int(0.9 * len(
                        absolute_order_differences
                    ))
                )
            ]
            if absolute_order_differences
            else None
        )

        results[port] = {
            "registered_sessions": len(official),
            "observed_session_keys": len(observed),
            "direct_id_matches": sum(
                key[1] in reference_ids
                for key, _ in observed
            ),
            "unique_temporal_candidates": len(unique),
            "reciprocal_unique_candidates": len(
                reciprocal
            ),
            "ambiguous_temporal_candidates": sum(
                r["category"]
                == "ambiguous_time_windows"
                for r in rows
            ),
            "without_temporal_candidate": sum(
                r["category"]
                == "no_containing_time_window"
                for r in rows
            ),
            "sessions_with_multiple_observed_candidates":
                sum(
                    n > 1
                    for n in matched_reference_counts.values()
                ),
            "chronological_start_delta_median_min": (
                round(
                    statistics.median(
                        order_differences
                    ), 3
                )
                if order_differences
                else None
            ),
            "chronological_abs_delta_p90_min": (
                round(p90, 3)
                if p90 is not None
                else None
            ),
            "candidate_examples": unique[:8],
            "noncandidate_examples": [
                r for r in rows
                if r["category"]
                != "single_time_window_candidate"
            ][:8],
        }

    return results, candidate_rows


def parquet_metadata():
    try:
        import pyarrow.parquet as pq
    except ImportError:
        return {
            "status": "PYARROW_NOT_INSTALLED",
            "note": "Full files were not read.",
        }

    files = {}

    for name in (
        "ev-charging_lf.parquet",
        "ev-charging_hf.parquet",
    ):
        path = KIT / name

        item = {
            "exists": path.is_file()
        }

        if path.is_file():
            item["size_bytes"] = path.stat().st_size

            try:
                metadata = pq.ParquetFile(path)

                item.update({
                    "status": "METADATA_READ",
                    "rows": metadata.metadata.num_rows,
                    "row_groups":
                        metadata.metadata.num_row_groups,
                    "columns":
                        metadata.schema_arrow.names,
                })

            except Exception as exc:
                item.update({
                    "status": "METADATA_ERROR",
                    "error": (
                        f"{type(exc).__name__}: {exc}"
                    )[:300],
                })

        files[name] = item

    return {
        "status": "METADATA_CHECKED",
        "files": files,
    }


def main():
    sessions, duplicates = read_sessions()

    observations, total_rows, invalid = (
        read_measurements()
    )

    alignment, candidates = audit_alignment(
        sessions, observations
    )

    fields = [
        "connector",
        "observed_id",
        "observed_points",
        "first_excel_serial",
        "last_excel_serial",
        "candidate_count",
        "candidate_id",
        "category",
        "arrival_delta_min",
        "departure_delta_min",
        "candidate_overlap_fraction",
    ]

    with CANDIDATES.open(
        "w", newline="", encoding="utf-8"
    ) as handle:
        writer = csv.DictWriter(
            handle, fieldnames=fields
        )
        writer.writeheader()
        writer.writerows(candidates)

    report = {
        "project": "FromNCharge",
        "stage": "0.9E",
        "generated_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "method": (
            "Compare observed measurement timestamps "
            "with official same-connector session windows."
        ),
        "tolerance_minutes": TOLERANCE_MINUTES,
        "registered_key_duplicates": duplicates,
        "measurement_rows": total_rows,
        "invalid_timestamp_rows": invalid,
        "epfl_measurement_source_sha256": sha256(
            EPFL / "Measurement_data.xlsx"
        ),
        "epfl_session_source_sha256": sha256(
            EPFL / "Session_data.xlsx"
        ),
        "connector_results": alignment,
        "parquet": parquet_metadata(),
        "candidate_file": str(
            CANDIDATES.relative_to(ROOT)
        ),
        "automatic_id_remapping": False,
        "session_join_exported": False,
        "synthetic_data_generated": False,
    }

    OUTPUT.write_text(
        json.dumps(
            report, indent=2,
            ensure_ascii=False
        ) + "\n",
        encoding="utf-8"
    )

    print("STAGE09E_REPORT_SAVED")


if __name__ == "__main__":
    main()
