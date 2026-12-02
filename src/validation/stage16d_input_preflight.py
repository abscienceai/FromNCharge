#!/usr/bin/env python3
"""FromNCharge 0.16C-D input and schema preflight.
Reads existing research artifacts without modifying raw data.
"""
from pathlib import Path
from datetime import datetime, timezone
import csv
import hashlib
import json

ROOT = Path("/home/msoylu/alper/FromNCharge")
TABLES = ROOT / "results/tables"
SRC = ROOT / "src"
OUT = TABLES / "stage16d_input_preflight.json"

if not TABLES.is_dir():
    raise SystemExit("ERROR: results/tables directory missing")

terms = (
    "stage16c", "stage16b", "stage16a",
    "stage15h", "stage14b", "stage14d",
    "stage13a", "equal164",
    "london_station_road_snap",
    "london_2025_fire_station_incident_pairs_dated",
)

files = sorted(
    (p for p in TABLES.iterdir()
     if p.is_file()
     and any(t in p.name.lower() for t in terms)
     and p != OUT),
    key=lambda p: p.name
)

records = []

print("========== FROMNCHARGE 0.16C-D ==========")
print("ROOT:", ROOT)
print("PURPOSE: INPUT AND SCHEMA PREFLIGHT")
print("MATCHED_TABLE_FILES:", len(files))

for p in files:
    item = {
        "path": str(p.relative_to(ROOT)),
        "bytes": p.stat().st_size,
        "suffix": p.suffix.lower()
    }

    if p.suffix.lower() == ".csv":
        try:
            with p.open(
                "r", encoding="utf-8-sig",
                newline=""
            ) as f:
                item["columns"] = next(
                    csv.reader(f), []
                )
        except Exception as exc:
            item["read_error"] = str(exc)

    elif p.suffix.lower() == ".json":
        if p.stat().st_size < 2_000_000:
            try:
                obj = json.loads(
                    p.read_text(encoding="utf-8")
                )
                item["top_level_keys"] = (
                    list(obj)[:35]
                    if isinstance(obj, dict)
                    else ["JSON_ARRAY"]
                )
            except Exception as exc:
                item["read_error"] = str(exc)

    records.append(item)
    print("\nFILE:", item["path"])
    print("BYTES:", item["bytes"])
    if "columns" in item:
        print("COLUMNS:", item["columns"])
    if "top_level_keys" in item:
        print("JSON_KEYS:", item["top_level_keys"])
    if "read_error" in item:
        print("READ_ERROR:", item["read_error"])

scripts = sorted(
    str(p.relative_to(ROOT))
    for p in SRC.rglob("*.py")
    if any(t in p.name.lower() for t in (
        "stage16", "stage15h",
        "stage14b", "stage14d"
    ))
)

print("\n========== RELEVANT SCRIPTS ==========")
for name in scripts:
    print(name)

names = [p.name.lower() for p in files]
checks = {
    "EQUAL_BUDGET_MASKS_PRESENT":
        any("16cb" in n or "equal164" in n
            for n in names),
    "STAGE16CC_OUTPUT_PRESENT":
        any("16cc" in n for n in names),
    "PREVIOUS_ASSIGNMENT_PRESENT":
        any("stage14b" in n for n in names),
    "PREVIOUS_ENERGY_MODEL_PRESENT":
        any("stage15h" in n for n in names),
}

manifest = {
    "stage": "0.16C-D-PREFLIGHT",
    "project_root": str(ROOT),
    "created_utc": datetime.now(
        timezone.utc
    ).isoformat(),
    "files": records,
    "scripts": scripts,
    "checks": checks,
    "computation_performed": False,
    "raw_data_modified": False,
}

OUT.write_text(
    json.dumps(
        manifest, indent=2, ensure_ascii=False
    ) + "\n",
    encoding="utf-8"
)

sha = hashlib.sha256(OUT.read_bytes()).hexdigest()

print("\n========== FINAL PREFLIGHT ==========")
for key, value in checks.items():
    print(key + ":", value)

print("MANIFEST:", OUT.relative_to(ROOT))
print("MANIFEST_SHA256:", sha)
print("RAW_DATA_MODIFIED: NO")
print("MISSION_SIMULATION_RUN: NO")
print("STAGE: 0.16C-D-PREFLIGHT")
print("========== REPORT END ==========")
