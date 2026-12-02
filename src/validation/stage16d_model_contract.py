#!/usr/bin/env python3
"""Stage 0.16C-D: inspect actual source-model contracts.
No simulation, no raw-data mutation.
"""
from pathlib import Path
from datetime import datetime, timezone
from zipfile import ZipFile, is_zipfile, ZIP_DEFLATED
import ast
import csv
import hashlib
import json

ROOT = Path("/home/msoylu/alper/FromNCharge")
TABLES = ROOT / "results/tables"
SRC = ROOT / "src"
OUT = TABLES / "stage16d_model_contract.zip"
REPORT = TABLES / "stage16d_model_contract.json"

def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1048576), b""):
            h.update(block)
    return h.hexdigest()

audit_names = [
    "stage16cc_london_equal164_mission_route_audit.json",
    "stage16cb_london_equal164_closure_audit.json",
    "stage16a_anchor_mask_audit.json",
    "stage16b_topology_mechanism_audit.json",
    "stage15h_station_cluster_audit.json",
    "stage14b_london_capacity_audit.json",
    "stage14d_joint_road_site_audit.json",
    "stage13a_london_mission_energy_envelope.json",
]

audits = {}
for name in audit_names:
    p = TABLES / name
    if p.exists():
        audits[name] = json.loads(p.read_text())

print("========== STAGE 0.16C-D MODEL CONTRACT ==========")

for name, obj in audits.items():
    print("\nAUDIT:", name)
    for key, value in obj.items():
        if any(term in key.lower() for term in (
            "checkpoint", "mask", "scenario",
            "pairs", "graph", "station",
            "assignment", "source", "energy",
            "profile", "sha256", "status"
        )):
            if isinstance(value, (str, int, float, bool)):
                print(" ", key, "=", value)

patterns = (
    "stage13a*.py",
    "stage14b*.py",
    "stage14c*.py",
    "stage14d*.py",
    "stage15d*.py",
    "stage15e*.py",
    "stage15g*.py",
    "stage15h*.py",
    "stage15i*.py",
    "stage16a*.py",
    "stage16b*.py",
    "stage16c*.py",
)

scripts = sorted({
    p for pattern in patterns for p in SRC.rglob(pattern)
    if p.is_file()
})

source_contracts = []
print("\n========== SOURCE FUNCTION MAP ==========")

for p in scripts:
    rel = str(p.relative_to(ROOT))
    source = p.read_text(encoding="utf-8")
    try:
        tree = ast.parse(source)
        funcs = [
            {
                "name": n.name,
                "line": n.lineno,
                "end_line": n.end_lineno,
            }
            for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        error = None
    except Exception as exc:
        funcs = []
        error = str(exc)

    source_contracts.append({
        "path": rel,
        "bytes": p.stat().st_size,
        "sha256": sha256(p),
        "functions": funcs,
        "parse_error": error,
    })
    print("\nSCRIPT:", rel)
    print("FUNCTIONS:",
          ", ".join(f["name"] for f in funcs[:35]))
    if error:
        print("PARSE_ERROR:", error)

csv_names = [
    "stage16cb_london_equal164_closure_summary.csv",
    "stage16cb_london_equal164_closure_masks.csv",
    "stage16cc_london_equal164_mission_route_sensitivity.csv",
    "stage16cc_london_holdout_identity_manifest.csv",
    "stage14b_station_assignments.csv",
    "stage14b_station_site_bidirectional_matrix.csv",
    "stage13a_london_fire_roundtrip_geometry.csv",
    "stage15h_station_level_coupled_outcomes.csv",
]

csv_contracts = {}
print("\n========== TABLE SCHEMA AND FIRST ROW ==========")
for name in csv_names:
    p = TABLES / name
    if not p.exists():
        print("MISSING:", name)
        continue
    with p.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        columns = reader.fieldnames or []
        first = next(reader, None)
    csv_contracts[name] = {
        "columns": columns,
        "first_row": first,
        "bytes": p.stat().st_size,
    }
    print("\nTABLE:", name)
    print("COLUMNS:", columns)
    print("FIRST_ROW:", first)

checkpoint_info = {}
cc = audits.get(
    "stage16cc_london_equal164_mission_route_audit.json", {}
)
checkpoint_str = cc.get("checkpoint_dir")

if checkpoint_str:
    cp = Path(checkpoint_str)
    if not cp.is_absolute():
        cp = ROOT / cp

    checkpoint_info["directory"] = str(cp)
    checkpoint_info["exists"] = cp.is_dir()
    print("\n========== ROUTE CHECKPOINTS ==========")
    print("CHECKPOINT_DIR:", cp)
    print("EXISTS:", cp.is_dir())

    if cp.is_dir():
        entries = sorted(p for p in cp.iterdir() if p.is_file())
        checkpoint_info["file_count"] = len(entries)
        checkpoint_info["examples"] = []

        for p in entries[:8]:
            item = {
                "name": p.name,
                "bytes": p.stat().st_size,
            }
            if p.suffix.lower() == ".npz" and is_zipfile(p):
                with ZipFile(p) as z:
                    item["array_files"] = z.namelist()[:30]
            elif p.suffix.lower() == ".json" and p.stat().st_size < 500000:
                try:
                    data = json.loads(p.read_text())
                    item["json_keys"] = (
                        list(data)[:30] if isinstance(data, dict) else []
                    )
                except Exception:
                    pass
            checkpoint_info["examples"].append(item)
            print("CHECKPOINT:", json.dumps(item))

payload = {
    "stage": "0.16C-D-MODEL-CONTRACT",
    "created_utc": datetime.now(timezone.utc).isoformat(),
    "root": str(ROOT),
    "audits": audits,
    "sources": source_contracts,
    "tables": csv_contracts,
    "checkpoints": checkpoint_info,
    "mission_simulation_performed": False,
    "raw_data_modified": False,
    "previous_results_modified": False,
    "manuscript_modified": False,
}

REPORT.write_text(
    json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8",
)

with ZipFile(OUT, "w", compression=ZIP_DEFLATED) as z:
    z.write(REPORT, REPORT.relative_to(ROOT))
    for p in scripts:
        z.write(p, p.relative_to(ROOT))
    for name in audit_names:
        p = TABLES / name
        if p.is_file():
            z.write(p, p.relative_to(ROOT))

print("\n========== FINAL CONTRACT ==========")
print("SOURCE_SCRIPTS:", len(scripts))
print("AUDIT_FILES:", len(audits))
print("CSV_SCHEMAS:", len(csv_contracts))
print("CHECKPOINT_DIRECTORY_FOUND:",
      checkpoint_info.get("exists", False))
print("CONTRACT_ZIP:", OUT)
print("CONTRACT_ZIP_BYTES:", OUT.stat().st_size)
print("CONTRACT_ZIP_SHA256:", sha256(OUT))
print("RAW_DATA_MODIFIED: NO")
print("PREVIOUS_RESULTS_MODIFIED: NO")
print("MANUSCRIPT_MODIFIED: NO")
print("MISSION_SIMULATION_PERFORMED: NO")
print("STAGE: 0.16C-D-MODEL-CONTRACT")
print("========== REPORT END ==========")
