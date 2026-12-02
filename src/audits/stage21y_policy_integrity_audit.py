from pathlib import Path
from datetime import datetime, timezone
import hashlib
import json
import math
import ast

ROOT = Path("/home/msoylu/alper/FromNCharge")
AUDIT_DIR = ROOT / "results/audits/stage21y"

reports = sorted(
    (ROOT / "results/audits/stage21x").glob(
        "stage21x_soc_reserve_sensitivity_*.json"
    ),
    key=lambda p: p.stat().st_mtime
)
if not reports:
    raise SystemExit("ERROR: Stage21X report not found")

source = reports[-1]
data = json.loads(source.read_text(encoding="utf-8"))

def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def find_rows(obj):
    if isinstance(obj, dict):
        required = {
            "site_loss", "initial_soc", "reserve_policy",
            "standard_holdout_total", "minimax_holdout_total"
        }
        if required.issubset(obj):
            yield obj
        else:
            for value in obj.values():
                yield from find_rows(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from find_rows(value)

rows = list(find_rows(data))
issues = []
warnings = []
comparisons = []

if len(rows) != 12:
    issues.append(f"Expected 12 result rows, found {len(rows)}")

indexed = {}
for r in rows:
    key = (
        float(r["site_loss"]),
        int(r.get("site_replicate", 1)),
        float(r["initial_soc"]),
        int(r.get("ports", 1))
    )
    indexed.setdefault(key, {})[r["reserve_policy"]] = r

    for name in (
        "standard_holdout_total",
        "minimax_holdout_total",
        "frozen_holdout_total"
    ):
        v = r.get(name)
        if not isinstance(v, (int, float)) or not 0 <= v <= 3096:
            issues.append(f"Invalid {name}: {key}")

    gap = r.get("minimax_actual_training_gain_gap")
    allowed = r.get("minimax_allowed_training_gain_gap")
    if gap is not None and allowed is not None:
        if gap < -1e-8 or gap > allowed + 1e-8:
            issues.append(f"Training gain budget violation: {key}")

    if r.get("minimax_within_matched_cost_budget") is False:
        issues.append(f"Matched cost budget violation: {key}")

print("========== STAGE 21Y-0 POLICY AUDIT ==========")
print("SOURCE:", source.relative_to(ROOT))
print("SOURCE_SHA256:", sha256(source))
print("RESULT_ROWS:", len(rows))
print("PAIRED_CONFIGURATIONS:", len(indexed))

for key in sorted(indexed):
    group = indexed[key]
    physical = group.get("physical_nonnegative")
    reserve = group.get("reserve_at_every_leg")

    if physical is None or reserve is None:
        issues.append(f"Missing policy pair: {key}")
        continue

    p = physical["standard_holdout_total"]
    q = reserve["standard_holdout_total"]
    delta = q - p

    record = {
        "site_loss": key[0],
        "site_replicate": key[1],
        "initial_soc": key[2],
        "ports": key[3],
        "physical_holdout": p,
        "reserve_holdout": q,
        "reserve_minus_physical": delta,
        "physical_minimax_holdout":
            physical["minimax_holdout_total"],
        "reserve_minimax_holdout":
            reserve["minimax_holdout_total"]
    }
    comparisons.append(record)

    print("POLICY_PAIR:", json.dumps(record, sort_keys=True))

    if q > p:
        warnings.append(
            f"Reserve policy exceeds physical policy: {key}"
        )

    if key[2] == 0.15 and q == 0:
        warnings.append(
            f"Zero completion at SOC=0.15: {key}"
        )

    if key[2] > 0.15 and q == p:
        warnings.append(
            f"Identical policy totals above SOC=0.15: {key}"
        )

    if (
        reserve["minimax_holdout_total"]
        > physical["minimax_holdout_total"]
    ):
        warnings.append(
            f"Minimax reserve dominance requires review: {key}"
        )

print("========== CRITICAL CASE ==========")

for r in rows:
    if (
        math.isclose(float(r["site_loss"]), 0.9)
        and math.isclose(float(r["initial_soc"]), 0.15)
        and r["reserve_policy"] == "physical_nonnegative"
    ):
        print("STANDARD_HOLDOUT:", r["standard_holdout_total"])
        print("MINIMAX_HOLDOUT:", r["minimax_holdout_total"])
        print(
            "STANDARD_TRAINING_WORST_STATION_LOSS:",
            r["standard_training_worst_station_loss"]
        )
        print(
            "MINIMAX_TRAINING_WORST_STATION_LOSS:",
            r["minimax_training_worst_station_loss"]
        )
        print(
            "STANDARD_HOLDOUT_WORST_STATION_LOSS:",
            r["standard_holdout_worst_station_loss"]
        )
        print(
            "MINIMAX_HOLDOUT_WORST_STATION_LOSS:",
            r["minimax_holdout_worst_station_loss"]
        )

print("========== PHYSICS SOURCE INSPECTION ==========")

source_paths = [
    ROOT / "src/simulation/stage15e_joint_dispatch_charge.py",
    ROOT / "src/simulation/stage16d_equal164_charging.py",
    ROOT / "results/audits/stage21x/stage21x_soc_reserve.py"
]

terms = (
    "reserve_at_every_leg",
    "physical_nonnegative",
    "disrupted_thresholds",
    "build_thresholds",
    "strict_assignment"
)

fingerprints = {}
for path in source_paths:
    if not path.is_file():
        print("SOURCE_NOT_FOUND:", path.relative_to(ROOT))
        continue

    rel = str(path.relative_to(ROOT))
    fingerprints[rel] = sha256(path)
    print("SOURCE_FILE:", rel)
    print("SOURCE_SHA256:", fingerprints[rel])

    lines = path.read_text(
        encoding="utf-8", errors="replace"
    ).splitlines()

    hits = [
        i for i, line in enumerate(lines)
        if any(term in line for term in terms)
    ]

    print("MATCHING_SOURCE_LINES:", len(hits))

    for i in hits[:5]:
        a = max(0, i - 4)
        b = min(len(lines), i + 6)
        print(f"SOURCE_CONTEXT: {rel}:{i+1}")
        for j in range(a, b):
            print(f"{j+1:04d}: {lines[j]}")

status = "PASS_STATIC_CHECKS" if not issues else "REVIEW_REQUIRED"

report = {
    "stage": "21Y-0",
    "status": status,
    "source_report": str(source.relative_to(ROOT)),
    "source_sha256": sha256(source),
    "source_fingerprints": fingerprints,
    "result_rows": len(rows),
    "paired_configurations": len(indexed),
    "comparisons": comparisons,
    "issues": issues,
    "warnings": warnings,
    "note": (
        "Static checks only. Passing does not prove correct "
        "physical implementation or scientific validity."
    )
}

stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
output = AUDIT_DIR / f"stage21y_policy_integrity_{stamp}.json"
with output.open("x", encoding="utf-8") as f:
    json.dump(report, f, indent=2, ensure_ascii=False)

print("========== FINAL STAGE 21Y-0 ==========")
print("STATUS:", status)
print("ISSUES:", len(issues))
for item in issues:
    print("ISSUE:", item)
print("WARNINGS:", len(warnings))
for item in warnings:
    print("WARNING:", item)
print("REPORT:", output.relative_to(ROOT))
print("STAGE21Y0_DONE")
