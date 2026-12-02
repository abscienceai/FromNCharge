from pathlib import Path
from datetime import datetime, timezone
import hashlib
import importlib
import json
import math
import sys
import numpy as np

ROOT = Path("/home/msoylu/alper/FromNCharge")
SRC = ROOT / "src/simulation"
OUT = ROOT / "results/audits/stage21y"
OUT.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(SRC))
model = importlib.import_module(
    "stage14e_joint_mission_capacity"
)

ETA = float(model.ETA)
BATTERY = 100.0
TRACTION = 1.0
RESERVE_FRACTION = 0.15
CHARGE_KWH = 20.0

if not (0.05 < ETA <= 1.0):
    raise RuntimeError("Unexpected charging efficiency")

profile = {
    "battery_kwh": BATTERY,
    "traction_kwh_per_km": TRACTION,
    "arrival_reserve_fraction": RESERVE_FRACTION
}

# Synthetic threshold=1 tests only the energy-floor logic.
# It is not a realistic emergency-mission energy model.

cases = [
    ("CLEAR_FEASIBLE", .20, 0, 0, 1, 1),
    ("CHARGER_BELOW_RESERVE", .20, 6, 0, 1, 0),
    ("RETURN_BELOW_RESERVE", .20, 0,
     20 + ETA * CHARGE_KWH - 14, 1, 0),
    ("NEGATIVE_AT_CHARGER", .20, 21, 0, 0, 0),
    ("BOTH_LEGS_SAFE", .20, 1, 1, 1, 1),
    ("SOC15_OUTBOUND_DEPLETION", .15, 1, 0, 1, 0),
    ("SOC15_NO_TRAVEL", .15, 0, 0, 1, 1),
    ("RETURN_EXACTLY_RESERVE", .20, 0,
     20 + ETA * CHARGE_KWH - 15, 1, 1),
    ("RETURN_NEGATIVE", .20, 0,
     20 + ETA * CHARGE_KWH + 1, 0, 0),
    ("CHARGER_EXACTLY_RESERVE", .20, 5, 0, 1, 1),
]

results = []
failures = []

print("========== FROMNCHARGE STAGE 21Y-1 ==========")
print("CHARGING_EFFICIENCY:", ETA)
print("BATTERY_KWH:", BATTERY)
print("ARRIVAL_RESERVE_FRACTION:", RESERVE_FRACTION)

for label, soc, out_km, return_km, expected_p, expected_r in cases:

    cohort = {
        "thresholds": [np.array([1.0], dtype=float)],
        "baseline": np.array([0], dtype=np.int32)
    }

    outbound = np.array([[out_km * 1000.0]])
    returning = np.array([[return_km * 1000.0]])
    charging = np.array([CHARGE_KWH])

    physical = model.gains_by_site(
        cohort, profile, soc, charging,
        outbound, returning, "physical_nonnegative"
    )

    reserved = model.gains_by_site(
        cohort, profile, soc, charging,
        outbound, returning, "reserve_at_every_leg"
    )

    p = int(physical[0, 0])
    r = int(reserved[0, 0])

    at_charger = BATTERY * soc - TRACTION * out_km

    after_return = (
        min(BATTERY, at_charger + ETA * CHARGE_KWH)
        - TRACTION * return_km
    )

    passed = (
        p == expected_p
        and r == expected_r
        and r <= p
    )

    record = {
        "case": label,
        "soc": soc,
        "at_charger_kwh": round(at_charger, 8),
        "after_return_kwh": round(after_return, 8),
        "physical_gain": p,
        "reserve_gain": r,
        "expected_physical": expected_p,
        "expected_reserve": expected_r,
        "passed": passed
    }

    results.append(record)

    if not passed:
        failures.append(label)

    print("BOUNDARY_TEST:", json.dumps(record))

print("========== SOC MONOTONICITY ==========")

reports = sorted(
    (ROOT / "results/audits/stage21x").glob(
        "stage21x_soc_reserve_sensitivity_*.json"
    ),
    key=lambda x: x.stat().st_mtime
)

if not reports:
    raise RuntimeError("Stage21X report not found")

source_report = reports[-1]
data = json.loads(source_report.read_text())

def find_rows(obj):
    if isinstance(obj, dict):
        required = {
            "site_loss", "initial_soc", "reserve_policy",
            "standard_holdout_total"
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
monotonic_results = []

for loss in (0.5, 0.9):
    for policy in (
        "physical_nonnegative",
        "reserve_at_every_leg"
    ):
        selected = sorted(
            (
                r for r in rows
                if math.isclose(float(r["site_loss"]), loss)
                and r["reserve_policy"] == policy
            ),
            key=lambda r: float(r["initial_soc"])
        )

        if len(selected) != 3:
            failures.append(f"MISSING_SOC_GRID_{loss}_{policy}")
            continue

        values = [
            int(r["standard_holdout_total"])
            for r in selected
        ]
        passed = values == sorted(values)

        if not passed:
            failures.append(f"SOC_NONMONOTONIC_{loss}_{policy}")

        record = {
            "site_loss": loss,
            "policy": policy,
            "holdout_values": values,
            "passed": passed
        }
        monotonic_results.append(record)

        print("MONOTONIC_TEST:", json.dumps(record))

print("========== MODEL SOURCE CONTEXT ==========")

source_specs = [
    ("stage14e_joint_mission_capacity.py",
     "build_thresholds",
     ("reserve", "baseline", "threshold")),
    ("stage15e_joint_dispatch_charge.py",
     "disrupted_thresholds",
     ("reserve", "baseline", "threshold")),
    ("stage21x_soc_reserve.py",
     None,
     ("gains_by_site(", "reserve_policy",
      "minimax", "baseline"))
]

import ast

source_hashes = {}

for filename, func_name, search_terms in source_specs:
    if filename.startswith("stage21x"):
        path = ROOT / "results/audits/stage21x" / filename
    else:
        path = SRC / filename

    if not path.is_file():
        print("SOURCE_MISSING:", filename)
        continue

    content = path.read_text(
        encoding="utf-8", errors="replace"
    )
    lines = content.splitlines()

    source_hashes[str(path.relative_to(ROOT))] = (
        hashlib.sha256(path.read_bytes()).hexdigest()
    )

    print("SOURCE:", path.relative_to(ROOT))
    print("SHA256:", source_hashes[str(path.relative_to(ROOT))])

    if func_name:
        tree = ast.parse(content)
        functions = [
            node for node in ast.walk(tree)
            if isinstance(
                node, (ast.FunctionDef, ast.AsyncFunctionDef)
            ) and node.name == func_name
        ]

        if not functions:
            print("FUNCTION_NOT_FOUND:", func_name)
            continue

        fn = functions[0]
        start = fn.lineno - 1
        end = fn.end_lineno
    else:
        start = 0
        end = len(lines)

    hits = [
        i for i in range(start, end)
        if any(t in lines[i] for t in search_terms)
    ]

    selected_lines = set()

    for i in hits[:14]:
        selected_lines.update(
            range(
                max(start, i - 3),
                min(end, i + 5)
            )
        )

    for i in sorted(selected_lines):
        print(f"{i+1:04d}: {lines[i]}")

status = "PASS" if not failures else "FAIL"

report = {
    "stage": "21Y-1",
    "status": status,
    "synthetic_energy_tests": results,
    "soc_monotonicity": monotonic_results,
    "source_hashes": source_hashes,
    "source_report": str(source_report.relative_to(ROOT)),
    "failures": failures,
    "limitations": [
        "Synthetic thresholds do not validate mission semantics",
        "Aggregate equality does not imply assignment equality",
        "No independent vehicle-telemetry validation"
    ]
}

stamp = datetime.now(timezone.utc).strftime(
    "%Y%m%dT%H%M%S%fZ"
)
output = OUT / f"stage21y_physics_boundaries_{stamp}.json"

with output.open("x", encoding="utf-8") as f:
    json.dump(report, f, indent=2)

print("========== STAGE 21Y-1 FINAL ==========")
print("STATUS:", status)
print("BOUNDARY_TESTS:", len(results))
print("PASSED:", sum(r["passed"] for r in results))
print("FAILURES:", failures)
print("REPORT:", output.relative_to(ROOT))
print("ORIGINAL_SIMULATION_RESULTS_MODIFIED: NO")
print("STAGE21Y1_DONE")

if failures:
    raise SystemExit(1)
