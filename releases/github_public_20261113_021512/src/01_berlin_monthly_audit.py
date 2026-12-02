#!/usr/bin/env python3

import csv
import hashlib
import io
import json
import statistics
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]

URL = (
    "https://raw.githubusercontent.com/"
    "Berliner-Feuerwehr/BF-Open-Data/main/"
    "Datasets/Daily_Data/BFw_mission_data_monthly.csv"
)

RAW_DIR = ROOT / "data/raw/berlin"
OUT_DIR = ROOT / "results/tables"

RAW_DIR.mkdir(parents=True, exist_ok=True)
OUT_DIR.mkdir(parents=True, exist_ok=True)

RAW_FILE = RAW_DIR / "BFw_mission_data_monthly.csv"

REQUIRED = [
    "mission_created_month",
    "mission_count_all",
    "mission_count_ems",
    "mission_count_fire",
    "mission_count_technical_rescue",
]

print("===== FromNCharge / BERLIN DATA AUDIT =====")

# Preserve the first downloaded raw snapshot.
if RAW_FILE.exists():
    payload = RAW_FILE.read_bytes()
    print("Using preserved local source snapshot.")
else:
    print("Downloading official Berlin Fire Brigade data...")
    request = Request(
        URL,
        headers={"User-Agent": "FromNCharge-Research/0.1"},
    )

    try:
        with urlopen(request, timeout=90) as response:
            payload = response.read(10_000_001)
    except Exception as exc:
        raise SystemExit(
            f"Official source download failed: {exc}"
        )

    if len(payload) > 10_000_000:
        raise SystemExit("Unexpected source file size.")

    temporary = RAW_FILE.with_suffix(".csv.part")
    temporary.write_bytes(payload)
    temporary.replace(RAW_FILE)

sha256 = hashlib.sha256(payload).hexdigest()

try:
    decoded = payload.decode("utf-8-sig")
except UnicodeDecodeError as exc:
    raise SystemExit(f"CSV decoding failed: {exc}")

reader = csv.DictReader(io.StringIO(decoded))

if not reader.fieldnames:
    raise SystemExit("CSV header was not found.")

missing = set(REQUIRED) - set(reader.fieldnames)

if missing:
    raise SystemExit(
        f"Missing expected source columns: {sorted(missing)}"
    )

records = []

for line_number, row in enumerate(reader, start=2):
    month = row["mission_created_month"].strip()

    try:
        parsed = datetime.strptime(month, "%Y-%m")
        values = {
            field: int(row[field])
            for field in REQUIRED[1:]
        }
    except (ValueError, TypeError) as exc:
        raise SystemExit(
            f"Invalid record at CSV line {line_number}: {exc}"
        )

    if any(value < 0 for value in values.values()):
        raise SystemExit(
            f"Negative mission count at CSV line {line_number}"
        )

    records.append({
        "month": month,
        "date": parsed,
        **values,
    })

if not records:
    raise SystemExit("Source contains no observations.")

for previous, current in zip(records, records[1:]):
    if current["date"] <= previous["date"]:
        raise SystemExit(
            "Duplicate or non-monotonic monthly periods."
        )

# Anomaly flags, not proof that reporting is incomplete.
flagged_months = []

for i, record in enumerate(records):
    record["possible_incomplete_period"] = False

    if i >= 3:
        previous_counts = [
            r["mission_count_all"]
            for r in records[i-3:i]
        ]

        baseline = statistics.median(previous_counts)

        if (
            baseline > 0
            and record["mission_count_all"] < baseline * 0.5
        ):
            record["possible_incomplete_period"] = True
            flagged_months.append(record["month"])

OUTPUT = OUT_DIR / "berlin_monthly_audit.csv"

with OUTPUT.open("w", newline="", encoding="utf-8") as f:
    writer = csv.writer(f)

    writer.writerow([
        "month",
        "all_missions",
        "ems",
        "fire",
        "technical_rescue",
        "possible_incomplete_period",
    ])

    for r in records:
        writer.writerow([
            r["month"],
            r["mission_count_all"],
            r["mission_count_ems"],
            r["mission_count_fire"],
            r["mission_count_technical_rescue"],
            int(r["possible_incomplete_period"]),
        ])

report = {
    "project": "FromNCharge",
    "dataset": "Berlin Fire Brigade Monthly Mission Data",
    "source_url": URL,
    "snapshot_utc": datetime.now(
        timezone.utc
    ).isoformat(),
    "raw_file": str(RAW_FILE.relative_to(ROOT)),
    "sha256": sha256,
    "record_count": len(records),
    "first_month": records[0]["month"],
    "last_month": records[-1]["month"],
    "possible_incomplete_months": flagged_months,
    "flag_rule": (
        "Monthly total below 50 percent of "
        "the preceding three-month median."
    ),
    "data_type": "observed_monthly_aggregates",
    "artificial_records_generated": False,
}

REPORT_FILE = OUT_DIR / "berlin_source_audit.json"

REPORT_FILE.write_text(
    json.dumps(report, indent=2, ensure_ascii=False),
    encoding="utf-8",
)

print()
print("===== DATA QUALITY RESULTS =====")
print("Records:", len(records))
print("First month:", records[0]["month"])
print("Last month:", records[-1]["month"])
print("SHA256:", sha256)
print("Potential incomplete periods:", flagged_months)
print()
print("Saved:", OUTPUT.relative_to(ROOT))
print("Saved:", REPORT_FILE.relative_to(ROOT))
print("Raw source retained:", RAW_FILE.relative_to(ROOT))
print("===== AUDIT FINISHED =====")
