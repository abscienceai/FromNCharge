#!/usr/bin/env python3
"""FromNCharge Stage 0.9F: EPFL crosswalk and KIT metadata."""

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
KIT = ROOT / "data/raw/energy/kit"

CANDIDATES = TABLES / "epfl_temporal_candidates.csv"
SESSIONS = TABLES / "epfl_ccs_session_linkage.csv"
CROSSWALK = TABLES / "epfl_verified_session_crosswalk.csv"
REPORT = TABLES / "stage09f_verified_energy.json"


def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1048576), b""):
            h.update(block)
    return h.hexdigest()


def load_csv(path):
    with path.open(
        newline="", encoding="utf-8-sig"
    ) as f:
        return list(csv.DictReader(f))


def audit_epfl():
    candidates = load_csv(CANDIDATES)
    sessions = load_csv(SESSIONS)

    official = set()
    observed = set()
    resolved = []
    failures = []
    offsets = defaultdict(Counter)
    deltas = defaultdict(list)

    for row in sessions:
        key = (row["ccs"], row["session"])
        if key in official:
            raise ValueError(
                f"Duplicate official session: {key}"
            )
        official.add(key)

    matched_official = set()

    for row in candidates:
        ccs = row["connector"]
        sid = row["observed_id"]
        target = row["candidate_id"]

        source_key = (ccs, sid)
        target_key = (ccs, target)

        if source_key in observed:
            raise ValueError(
                f"Duplicate observed session: {source_key}"
            )
        observed.add(source_key)

        start_delta = float(row["arrival_delta_min"]) \
            if row["arrival_delta_min"] else math.inf
        end_delta = float(row["departure_delta_min"]) \
            if row["departure_delta_min"] else math.inf

        overlap = float(
            row["candidate_overlap_fraction"] or 0
        )

        accepted = (
            row["category"] == "single_time_window_candidate"
            and int(row["candidate_count"]) == 1
            and target_key in official
            and target_key not in matched_official
            and abs(start_delta) <= 5
            and abs(end_delta) <= 5
            and overlap >= 0.99999
        )

        if not accepted:
            failures.append({
                "connector": ccs,
                "observed_id": sid,
                "candidate_id": target,
                "reason": row["category"],
            })
            continue

        matched_official.add(target_key)

        if sid.isdigit() and target.isdigit():
            offsets[ccs][int(target) - int(sid)] += 1

        deltas[ccs].extend([
            abs(start_delta),
            abs(end_delta),
        ])

        resolved.append({
            "connector": ccs,
            "observed_session_id": sid,
            "official_session_id": target,
            "start_delta_min": start_delta,
            "end_delta_min": end_delta,
            "temporal_overlap_fraction": overlap,
            "linkage_method":
                "unique_reciprocal_time_window_5min",
        })

    complete = (
        len(candidates) == 1878
        and len(sessions) == 1878
        and len(resolved) == 1878
        and not failures
        and matched_official == official
    )

    if complete:
        with CROSSWALK.open(
            "w", newline="", encoding="utf-8"
        ) as f:
            writer = csv.DictWriter(
                f, fieldnames=list(resolved[0].keys())
            )
            writer.writeheader()
            writer.writerows(resolved)

    summary = {}

    for ccs in sorted(offsets):
        counts = offsets[ccs]
        summary[ccs] = {
            "offset_distribution":
                dict(sorted(counts.items())),
            "number_of_verified_links":
                sum(counts.values()),
            "maximum_absolute_time_delta_min":
                max(deltas[ccs]),
            "median_absolute_time_delta_min":
                statistics.median(deltas[ccs]),
        }

    return {
        "status": (
            "FULLY_RECONCILED"
            if complete else "UNRESOLVED"
        ),
        "official_sessions": len(official),
        "observed_sessions": len(observed),
        "unique_verified_links": len(resolved),
        "unresolved_links": len(failures),
        "unresolved_examples": failures[:10],
        "connectors": summary,
        "source_crosswalk_sha256": sha256(CANDIDATES),
        "verified_crosswalk": (
            str(CROSSWALK.relative_to(ROOT))
            if complete else None
        ),
        "verified_crosswalk_sha256": (
            sha256(CROSSWALK) if complete else None
        ),
        "raw_source_modified": False,
    }


def audit_parquet():
    try:
        import duckdb
    except ImportError:
        return {
            "status": "DUCKDB_NOT_INSTALLED"
        }

    con = duckdb.connect(":memory:")
    con.execute("SET threads=2")
    con.execute("SET memory_limit='1GB'")

    result = {
        "status": "METADATA_AUDITED",
        "duckdb_version": duckdb.__version__,
        "files": {},
    }

    try:
        for name in [
            "ev-charging_lf.parquet",
            "ev-charging_hf.parquet",
        ]:
            path = KIT / name

            if not path.is_file():
                result["files"][name] = {
                    "status": "MISSING"
                }
                continue

            quoted = str(path).replace("'", "''")

            try:
                schema = con.execute(
                    "DESCRIBE SELECT * FROM "
                    f"read_parquet('{quoted}')"
                ).fetchall()

                count = con.execute(
                    "SELECT COUNT(*) FROM "
                    f"read_parquet('{quoted}')"
                ).fetchone()[0]

                result["files"][name] = {
                    "status": "VERIFIED_METADATA",
                    "size_bytes": path.stat().st_size,
                    "reported_parquet_rows": count,
                    "columns": [
                        {
                            "name": col[0],
                            "type": col[1],
                        }
                        for col in schema
                    ],
                }

            except Exception as exc:
                result["files"][name] = {
                    "status": "QUERY_FAILED",
                    "error": str(exc)[:300],
                }

    finally:
        con.close()

    return result


def main():
    result = {
        "project": "FromNCharge",
        "stage": "0.9F",
        "timestamp_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "epfl": {},
        "kit": {},
        "synthetic_data_generated": False,
    }

    try:
        result["epfl"] = audit_epfl()
    except Exception as exc:
        result["epfl"] = {
            "status": "FAILED",
            "error": str(exc),
        }

    try:
        result["kit"] = audit_parquet()
    except Exception as exc:
        result["kit"] = {
            "status": "FAILED",
            "error": str(exc),
        }

    REPORT.write_text(
        json.dumps(
            result, indent=2, ensure_ascii=False
        ) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
