# Reproducibility and computational contract

## Scope of this release

This is a **broad source-and-selected-evidence release**, rather than the old 15-script minimal release. It includes the available original `src/` Python research stages (unless explicitly excluded and recorded), `tools/`, source configuration, available figure PDFs, selected *aggregate/scenario-level* result tables, and the recorded audit JSONs from substantive modelling stages. Large/raw/case-level inputs are omitted. The package builder is intentionally read-only with respect to original research files.

## What can be checked immediately

```bash
python3 tools/verify_release.py
python3 -m compileall -q src tools
```

This verifies stage/package integrity and Python parsing only. It does not claim experimental re-execution. Python package versions in `environment/research_server_packages.json` are captured from the source machine when available; the pinned `requirements.txt` is an indicative subset of installed scientific dependencies, not a container image or formally solved lockfile.

## Requirements for computational replication

1. Obtain the exact LFB, Seattle, SF, Berlin, AFDC, TfL, BNetzA, OSM, EPFL and KIT provider versions under their terms. Preserve checksums and access/collection dates.
2. Restore the research input tree under `data/raw/` and the derived preprocessing artifacts under `data/processed/`. Repository-relative replacements do not create the missing datasets or SQLite schemas.
3. Run `src/ingestion/` preparation and graph-related `src/cities/` stages, then measured-energy source checks in `src/validation/` before model scenarios.
4. Reconstruct and verify London 2025 identities/routes and training/holdout split, Seattle 512/512 fixed pilot, SF selected H-profile events and 119 scenarios, and Berlin charging-registry/road-node matching.
5. Run only the model stages relevant to each manuscript endpoint. Check stage-specific model contracts, random seeds, capacity constraints, power clipping, source session linkage, SOC and reserve assumptions against the corresponding audits.
6. Re-evaluate aggregated outputs and compare them to the checked result tables. Include manuscript-vs-output denominator checks and preserve source/export SHA256 provenance for debugging.

## Core lineage by outcome

| Outcome | Source family | Validation family |
|---|---|---|
| London | `src/cities/stage10*`, `src/simulation/stage14*`, `stage15*`, `stage16*` | `src/validation/stage16*`, `stage20*` |
| Seattle | `src/simulation/stage18*` | `src/validation/stage18*`, `stage19*` |
| San Francisco | `src/simulation/stage17*` | `src/validation/stage17*`, `stage21*` |
| Berlin | `src/simulation/stage18x*`, `stage18y*` | `src/validation/stage18w*`, `stage18z*`, `stage18aa*`, `stage21*` |
| Charging source identity and windows | `src/ingestion/stage09*`, `src/simulation/stage13*` | `src/validation/stage09*`, `stage18q*`, `stage19a*`–`stage19h*` |

## Source fidelity

`provenance/file_manifest.json` records **both** the exact source-file SHA256 and the exported-file SHA256 for each copied file. Original scripts are not edited. Some research-server absolute-root string literals have been changed to `.` in exported copies to avoid disclosing local paths; this can affect script expectations, embedded hash locks and working-directory semantics. Always run from the repository root, and inspect the original vs exported hashes before making numerical reproducibility claims. **No source-stage script is described as fully portable unless independently executed and verified.**

## Local source-path anonymization

The public release builder anonymizes absolute user-home references that do
not belong to the known research root. See `docs/LOCAL_PATH_REDACTIONS.md`
for affected files. The placeholder is **not** a runnable local path and must
be configured using appropriate source data before any experiment is rerun.
Original-to-exported SHA256 differences are recorded in the manifest.

## Missing data and limitations

Excluding provider datasets and intermediate road graphs necessarily prevents one-command independent reproduction from an empty clone. Third-party licensing, historical snapshot availability, large compute/memory requirements and code-level stage ordering can restrict replication. Even a successful replay would validate the implementation under its modelling assumptions, not actual electric emergency-fleet operations.
