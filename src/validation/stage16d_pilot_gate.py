#!/usr/bin/env python3
"""FromNCharge 0.16C-D pilot readiness validation.

Read-only checks for the audited equal-164-arc mission
routes, charging assignment model and energy model.
"""
import ast
import csv
import hashlib
import importlib
import json
import sys
from pathlib import Path

ROOT = Path("/home/msoylu/alper/FromNCharge")
T = ROOT / "results/tables"
SIM = ROOT / "src/simulation"
CITIES = ROOT / "src/cities"

sys.path.insert(0, str(SIM))
sys.path.insert(0, str(CITIES))

def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()

def read_json(name):
    path = T / name
    if not path.is_file():
        raise FileNotFoundError(str(path))
    return json.loads(path.read_text(encoding="utf-8"))

def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)

def verify_file(meta, file_key, sha_key):
    path = ROOT / meta[file_key]
    if not path.is_file():
        raise FileNotFoundError(str(path))
    observed = digest(path)
    expected = meta[sha_key]
    if observed != expected:
        raise RuntimeError(
            f"SHA256 mismatch: {path}\n"
            f"Expected: {expected}\nObserved: {observed}"
        )
    return path

def main():
    print("========== FROMNCHARGE 0.16C-D ==========")
    print("MODE: PILOT READINESS GATE")
    print("ROOT:", ROOT, flush=True)

    a13 = read_json(
        "stage13a_london_mission_energy_envelope.json"
    )
    a15 = read_json(
        "stage15a_full_london_joint_audit.json"
    )
    b14 = read_json(
        "stage14b_london_capacity_audit.json"
    )
    cb = read_json(
        "stage16cb_london_equal164_closure_audit.json"
    )
    cc = read_json(
        "stage16cc_london_equal164_mission_route_audit.json"
    )

    expected_status = {
        "13A": (
            a13, "COUNTERFACTUAL_ENERGY_ENVELOPE_COMPUTED"
        ),
        "15A": (
            a15,
            "FULL_101_STATION_JOINT_COUNTERFACTUAL_STRESS_COMPLETED"
        ),
        "14B": (
            b14, "SIMULTANEOUS_SITE_CAPACITY_STRESS_COMPLETED"
        ),
        "16CB": (
            cb,
            "LONDON_EQUAL_164_DIRECTED_ARC_CLOSURE_MASKS_VERIFIED"
        ),
        "16CC": (
            cc,
            "LONDON_EQUAL164_HOLDOUT_DIRECTED_ROUTES_AUDITED"
        ),
    }

    for stage, (meta, expected) in expected_status.items():
        actual = meta.get("status")
        if actual != expected:
            raise RuntimeError(
                f"{stage} status mismatch: {actual}"
            )
        print(f"AUDIT_{stage}: PASSED")

    assert cc["mask_count"] == 33
    assert cb["scenario_masks"] == 33
    assert cc["arcs_removed_per_mask"] == 164
    assert cc["holdout_pairs"] == 3096
    assert cc["station_count"] == 101
    assert digest(
        T / "stage16cb_london_equal164_closure_audit.json"
    ) == cc["mask_audit_sha256"]

    road = (
        ROOT
        / "data/processed/roads/london/london_roads.sqlite3"
    )
    if not road.is_file():
        raise FileNotFoundError(str(road))
    assert digest(road) == cc["road_sqlite_sha256"]
    assert digest(road) == cb["road_sqlite_sha256"]

    print("ROAD_DATABASE_SHA256: PASSED")

    route_file = verify_file(
        a13, "roundtrip_csv", "roundtrip_csv_sha256"
    )
    matrix_file = verify_file(
        b14, "station_site_matrix_file",
        "station_site_matrix_sha256"
    )
    masks_file = verify_file(
        cb, "mask_csv", "mask_csv_sha256"
    )
    mask_summary_file = verify_file(
        cb, "summary_csv", "summary_sha256"
    )
    route_summary_file = verify_file(
        cc, "summary_csv", "summary_sha256"
    )

    print("UPSTREAM_FILE_SHA256: PASSED")

    helper = SIM / "stage14e_joint_mission_capacity.py"
    if not helper.is_file():
        raise FileNotFoundError(str(helper))

    expected_helper = a15.get(
        "source_stage14e_program_sha256"
    )
    if not expected_helper:
        raise RuntimeError(
            "Stage15A helper fingerprint missing"
        )
    if digest(helper) != expected_helper:
        raise RuntimeError(
            "Stage14E helper has changed"
        )

    print("ASSIGNMENT_HELPER_SHA256: PASSED")

    requirements = {
        "stage10e_london_incident_pilot": (
            "read_db", "load_graph", "load_stations"
        ),
        "stage15a_full_london_joint": (
            "verify_load",
        ),
        "stage14e_joint_mission_capacity": (
            "build_thresholds",
            "gains_by_site",
            "slot_matrix",
            "remove_arcs",
            "reroute",
            "site_masks",
        ),
        "stage15e_joint_dispatch_charge": (
            "mission_tables",
            "disrupted_thresholds",
        ),
        "stage15g_strict_assignment_audit": (
            "strict_assignment",
        ),
    }

    for module_name, functions in requirements.items():
        candidates = [
            SIM / (module_name + ".py"),
            CITIES / (module_name + ".py"),
        ]
        module_file = next(
            (p for p in candidates if p.is_file()),
            None
        )
        if module_file is None:
            raise RuntimeError(
                "Source module not found: " + module_name
            )

        source_text = module_file.read_text(
            encoding="utf-8-sig"
        )
        tree = ast.parse(
            source_text,
            filename=str(module_file)
        )
        declared = {
            node.name
            for node in tree.body
            if isinstance(
                node,
                (ast.FunctionDef, ast.AsyncFunctionDef)
            )
        }
        absent = [
            name for name in functions
            if name not in declared
        ]
        if absent:
            raise RuntimeError(
                f"{module_name} missing functions: {absent}"
            )
        print(
            "MODULE:",
            module_name,
            "FUNCTIONS_VERIFIED:",
            len(functions),
            "METHOD: STATIC_AST",
            flush=True,
        )

    masks = list(csv_rows(mask_summary_file))
    summaries = list(csv_rows(route_summary_file))

    if len(masks) != 33 or len(summaries) != 33:
        raise RuntimeError("Incomplete mask summaries")

    identifiers = [m["mask_id"] for m in masks]
    if len(set(identifiers)) != 33:
        raise RuntimeError("Duplicate mask identifiers")

    summary_lookup = {
        r["mask_id"]: r for r in summaries
    }
    if set(summary_lookup) != set(identifiers):
        raise RuntimeError("16CB/16CC identity mismatch")

    mask_counts = {}
    directed_counts = {}
    for r in csv_rows(masks_file):
        mid = r["mask_id"]
        mask_counts[mid] = mask_counts.get(mid, 0) + 1
        directed_counts[mid] = directed_counts.get(
            mid, 0
        ) + int(r["directed_arc_count_at_pair"])

    if set(directed_counts) != set(identifiers):
        raise RuntimeError("Mask records incomplete")
    if any(n != 164 for n in directed_counts.values()):
        raise RuntimeError("Unequal directed-arc budget")

    print("MASKS_VERIFIED:", len(identifiers))
    print("DIRECTED_ARCS_PER_MASK: 164")

    pilot_id = identifiers[0]
    checkpoint_dir = ROOT / cc["checkpoint_dir"]
    pilot_csv = checkpoint_dir / (pilot_id + ".csv")
    pilot_meta = checkpoint_dir / (pilot_id + ".json")

    if not pilot_csv.is_file() or not pilot_meta.is_file():
        raise FileNotFoundError(
            "Pilot route checkpoint missing"
        )

    meta = json.loads(
        pilot_meta.read_text(encoding="utf-8")
    )
    expected_sha = summary_lookup[pilot_id][
        "checkpoint_sha256"
    ]

    if (
        digest(pilot_csv) != expected_sha
        or meta.get("csv_sha256") != expected_sha
        or meta.get("mask_id") != pilot_id
        or int(meta.get("row_count", -1)) != 3096
    ):
        raise RuntimeError(
            "Pilot checkpoint fingerprint mismatch"
        )

    rows = list(csv_rows(pilot_csv))
    if len(rows) != 3096:
        raise RuntimeError(
            "Pilot checkpoint row count mismatch"
        )

    seen = set()
    unreachable = 0
    detoured = 0
    for r in rows:
        key = (
            r["station_name"],
            r["incident_number"]
        )
        if key in seen:
            raise RuntimeError(
                "Duplicate holdout mission"
            )
        seen.add(key)
        flag = r["newly_unreachable"]
        if flag == "YES":
            unreachable += 1
        elif flag == "NO":
            if float(r["roundtrip_extra_m"]) > 10:
                detoured += 1
        else:
            raise RuntimeError(
                "Invalid reachability flag"
            )

    reference = summary_lookup[pilot_id]
    if unreachable != int(
        reference["newly_unreachable"]
    ):
        raise RuntimeError(
            "Pilot unreachable count mismatch"
        )
    if detoured != int(
        reference["detoured_gt10m"]
    ):
        raise RuntimeError(
            "Pilot detour count mismatch"
        )

    print("PILOT_CHECKPOINT_SHA256: PASSED")
    print("PILOT_UNREACHABLE:", unreachable)
    print("PILOT_DETOURED_GT10M:", detoured)

    station_site_rows = sum(
        1 for _ in csv_rows(matrix_file)
    )
    mission_rows = sum(
        1 for _ in csv_rows(route_file)
    )

    if mission_rows != 16480:
        raise RuntimeError(
            "Historical mission cohort mismatch"
        )
    if station_site_rows != 101 * 357:
        raise RuntimeError(
            "Station/site matrix dimensions mismatch"
        )

    print("HISTORICAL_MISSIONS:", mission_rows)
    print("STATION_SITE_MATRIX_ROWS:", station_site_rows)

    report = {
        "stage": "0.16C-D-PILOT-GATE",
        "status": "INPUTS_AND_MODEL_CONTRACT_VALIDATED",
        "pilot_mask": pilot_id,
        "masks": 33,
        "directed_arcs_per_mask": 164,
        "holdout_pairs": 3096,
        "mission_rows": mission_rows,
        "station_site_rows": station_site_rows,
        "pilot_unreachable": unreachable,
        "pilot_detoured_gt10m": detoured,
        "model_source_sha256": digest(helper),
        "route_checkpoint_sha256": digest(pilot_csv),
        "source_data_modified": False,
        "previous_results_modified": False,
        "manuscript_modified": False,
        "new_mission_simulation_performed": False,
    }

    output = T / "stage16d_pilot_gate_audit.json"
    output.write_text(
        json.dumps(
            report, indent=2, ensure_ascii=False
        ) + "\n",
        encoding="utf-8",
    )

    print()
    print("========== FINAL 0.16C-D PILOT GATE ==========")
    print("STATUS:", report["status"])
    print("PILOT_MASK:", pilot_id)
    print("MASK_COUNT:", report["masks"])
    print("HOLDOUT_PAIRS:", report["holdout_pairs"])
    print("MODEL_SOURCE_SHA256:", digest(helper))
    print("AUDIT_SHA256:", digest(output))
    print("RAW_DATA_MODIFIED: NO")
    print("PREVIOUS_RESULTS_MODIFIED: NO")
    print("MANUSCRIPT_MODIFIED: NO")
    print("NEW_MISSION_SIMULATION_PERFORMED: NO")
    print("========== REPORT END ==========", flush=True)

if __name__ == "__main__":
    main()
