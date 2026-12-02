from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import csv
import gzip
import hashlib
import json
import sys

ROOT = Path("/home/msoylu/alper/FromNCharge")
SOURCE = ROOT / "results/tables/stage19l_seattle_holdout_event_decisions.csv.gz"
OUT = ROOT / "results/audits/stage20c"

EXPECTED = {
    "total_cells": 1462272,
    "unique_incidents": 512,
    "false_safe_p10": 109,
    "false_safe_p50": 2,
    "false_safe_p90": 1,
    "charge_essential_nominal_feasible": 3212,
    "direct_nocharge_reserve_safe": 835567,
    "dc_stops_requiring_charge": 60354,
}

if not SOURCE.is_file():
    sys.exit("STOP: Event decision file not found: " + str(SOURCE))

def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1048576), b""):
            h.update(block)
    return h.hexdigest()

def boolean(value):
    value = str(value or "").strip().lower()

    if value in ("1", "true", "yes", "y", "1.0"):
        return True

    if value in ("0", "false", "no", "n", "0.0"):
        return False

    return None

def find_field(columns, choices):
    hits = [c for c in choices if c in columns]
    return hits[0] if len(hits) == 1 else None

def q_candidates(q):
    return [
        "false_safe_direct_or_p" + q,
        "false_safe_p" + q,
        "false_safe_" + q,
        "p" + q + "_false_safe",
    ]

print("=" * 72)
print("FROMNCHARGE STAGE 0.20C-1")
print("EVENT-LEVEL FALSE-SAFE IDENTITY AUDIT")
print("=" * 72)

source_hash_before = sha256(SOURCE)

counts = Counter()
incident_cells = Counter()
positive_events = defaultdict(Counter)
positive_conditions = defaultdict(Counter)
unknown_flags = Counter()
samples = []
all_ids = set()

with gzip.open(
    SOURCE, "rt", encoding="utf-8-sig", newline=""
) as f:
    reader = csv.DictReader(f)
    columns = reader.fieldnames or []

    if not columns:
        sys.exit("STOP: Empty CSV header")

    print("\n[1] SOURCE SCHEMA")
    for i, field in enumerate(columns, 1):
        print(f"{i:02d} {field}")

    idcol = find_field(columns, [
        "incident_number",
        "incident_id",
        "event_id",
    ])

    if not idcol:
        sys.exit("STOP: Cannot identify incident ID column")

    splitcol = find_field(columns, [
        "temporal_split",
        "split",
    ])

    mappings = {
        "false_safe_p10": find_field(columns, q_candidates("10")),
        "false_safe_p50": find_field(columns, q_candidates("50")),
        "false_safe_p90": find_field(columns, q_candidates("90")),
        "charge_essential_nominal_feasible": find_field(
            columns, ["charge_essential_nominal_feasible"]
        ),
        "direct_nocharge_reserve_safe": find_field(
            columns, ["direct_nocharge_reserve_safe"]
        ),
        "dc_stops_requiring_charge": find_field(
            columns, ["dc_stops_requiring_charge"]
        ),
    }

    condition_columns = [
        c for c in [
            "profile",
            "vehicle_profile",
            "vehicle_profile_scenario",
            "initial_soc_fraction",
            "scene_dwell_min",
            "scene_dwell_minutes_assumed",
            "road_mask_id",
            "site_mask_id",
        ]
        if c in columns
    ]

    print("\n[2] EXACT FIELD MAPPINGS")
    print("INCIDENT_ID:", idcol)
    print("TEMPORAL_SPLIT:", splitcol)
    print("CONDITION_COLUMNS:", condition_columns)

    for label, field in mappings.items():
        print(label.upper() + ":", field or "NOT_FOUND")

    for row in reader:
        if splitcol:
            split = str(row.get(splitcol, "")).strip().lower()
            if split not in ("holdout", "h1", "test"):
                counts["non_holdout_rows"] += 1
                continue

        incident = str(row.get(idcol, "")).strip()

        if not incident:
            counts["missing_incident_id"] += 1
            continue

        counts["holdout_cells"] += 1
        all_ids.add(incident)
        incident_cells[incident] += 1

        if len(samples) < 2:
            samples.append({
                k: str(v)[:100]
                for k, v in row.items()
                if k in (
                    [idcol]
                    + list(mappings.values())
                    + condition_columns
                )
            })

        for label, field in mappings.items():
            if not field:
                continue

            flag = boolean(row.get(field))

            if flag is None:
                unknown_flags[label] += 1
                continue

            if flag:
                counts[label] += 1
                positive_events[label][incident] += 1

                if label.startswith("false_safe_"):
                    condition = tuple(
                        (c, row.get(c, ""))
                        for c in condition_columns
                        if c not in ("road_mask_id", "site_mask_id")
                    )
                    positive_conditions[label][condition] += 1

print("\n[3] RAW EVENT RECONCILIATION")
print("HOLDOUT_CELLS:", counts["holdout_cells"])
print("UNIQUE_INCIDENTS:", len(all_ids))
print("NON_HOLDOUT_ROWS:", counts["non_holdout_rows"])
print("MISSING_INCIDENT_IDS:", counts["missing_incident_id"])

if incident_cells:
    sizes = list(incident_cells.values())
    print("MIN_CELLS_PER_INCIDENT:", min(sizes))
    print("MAX_CELLS_PER_INCIDENT:", max(sizes))

print("SAMPLE_RECORDS:")
for row in samples:
    print(json.dumps(row, ensure_ascii=False))

print("\n[4] GATE COUNTS: CELLS AND UNIQUE INCIDENTS")

checks = {}

for label, expected in EXPECTED.items():
    if label in ("total_cells", "unique_incidents"):
        continue

    field = mappings[label]

    if not field:
        print(label.upper() + ": NOT_AVAILABLE_IN_SCHEMA")
        checks[label] = "NOT_AVAILABLE"
        continue

    actual = counts[label]
    distinct = len(positive_events[label])

    status = (
        "PASS" if actual == expected
        and unknown_flags[label] == 0
        else "REVIEW_REQUIRED"
    )

    checks[label] = status

    print(
        label.upper(),
        "CELLS=", actual,
        "EXPECTED=", expected,
        "UNIQUE_INCIDENTS=", distinct,
        "UNKNOWN_FLAGS=", unknown_flags[label],
        "STATUS=", status
    )

print("\n[5] FALSE-SAFE INCIDENT DISTRIBUTION")

for q in ("10", "50", "90"):
    label = "false_safe_p" + q

    if not mappings[label]:
        print("P" + q + ": EVENT FLAG NOT AVAILABLE")
        continue

    records = positive_events[label]

    print(
        "P" + q,
        "TOTAL_CELLS=", counts[label],
        "DISTINCT_INCIDENTS=", len(records)
    )

    for incident, n in records.most_common(20):
        print("  INCIDENT:", incident, "CELLS:", n)

    if len(records) > 20:
        print("  ADDITIONAL_INCIDENTS:", len(records) - 20)

    print("  TOP_PROFILE_SOC_DWELL_COMBINATIONS:")

    for condition, n in positive_conditions[label].most_common(10):
        print("  ", n, dict(condition))

print("\n[6] OVERALL VALIDATION")

base_pass = (
    counts["holdout_cells"] == EXPECTED["total_cells"]
    and len(all_ids) == EXPECTED["unique_incidents"]
    and counts["missing_incident_id"] == 0
)

q_pass = all(
    checks["false_safe_p" + q] == "PASS"
    for q in ("10", "50", "90")
)

if base_pass and q_pass:
    status = "FALSE_SAFE_EVENT_RECONCILIATION_PASS"
else:
    status = "REVIEW_REQUIRED"

print("STATUS:", status)
print(
    "NOTE: Unique incidents affected by a scenario "
    "are not observed emergency-vehicle failures."
)

OUT.mkdir(parents=True, exist_ok=True)

stamp = datetime.now(timezone.utc).strftime(
    "%Y%m%dT%H%M%S%fZ"
)

output_json = OUT / (
    "stage20c1_event_identity_" + stamp + ".json"
)

output_csv = OUT / (
    "stage20c1_false_safe_by_incident_" + stamp + ".csv"
)

report = {
    "stage": "0.20C-1",
    "validation": status,
    "source": str(SOURCE.relative_to(ROOT)),
    "source_sha256": source_hash_before,
    "source_columns": columns,
    "field_mappings": mappings,
    "condition_columns": condition_columns,
    "holdout_cells": counts["holdout_cells"],
    "unique_holdout_incidents": len(all_ids),
    "incident_cell_count_distribution": {
        "minimum": min(incident_cells.values()) if incident_cells else None,
        "maximum": max(incident_cells.values()) if incident_cells else None,
    },
    "gate_results": {
        name: {
            "cells": counts[name],
            "unique_incidents": len(positive_events[name]),
            "unknown_flags": unknown_flags[name],
            "validation": checks[name]
        }
        for name in mappings
    },
    "false_safe_by_incident": {
        q: dict(positive_events["false_safe_p" + q])
        for q in ("10", "50", "90")
    },
    "limitations": [
        "Scenario cells are not statistically independent missions.",
        "The grid is researcher-defined.",
        "Unique incident counts do not establish population risk.",
        "Only existing event decisions are audited in this stage.",
    ],
}

with output_json.open(
    "x", encoding="utf-8"
) as f:
    json.dump(
        report, f, indent=2, ensure_ascii=False
    )

with output_csv.open(
    "x", encoding="utf-8", newline=""
) as f:
    writer = csv.writer(f)
    writer.writerow([
        "incident_number",
        "p10_false_safe_cells",
        "p50_false_safe_cells",
        "p90_false_safe_cells"
    ])

    affected = set()

    for q in ("10", "50", "90"):
        affected |= set(positive_events["false_safe_p" + q])

    for incident in sorted(affected):
        writer.writerow([
            incident,
            positive_events["false_safe_p10"][incident],
            positive_events["false_safe_p50"][incident],
            positive_events["false_safe_p90"][incident]
        ])

print("\n[7] OUTPUT FILES")
print("AUDIT_JSON:", output_json.relative_to(ROOT))
print("INCIDENT_TABLE:", output_csv.relative_to(ROOT))
print(
    "SOURCE_UNCHANGED:",
    sha256(SOURCE) == source_hash_before
)
print("MANUSCRIPT_AND_GITHUB_UNCHANGED")
print("STAGE20C1_DONE")
