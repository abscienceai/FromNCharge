#!/usr/bin/env python3
"""Apply minimal, idempotent repairs to Stage 0.13B."""

import ast
import hashlib
import json
from pathlib import Path

ROOT = Path("/home/msoylu/alper/FromNCharge")

SOURCE = (
    ROOT / "src/simulation/"
    "stage13b_measured_charge_windows.py"
)

BACKUP = (
    ROOT / "results/logs/"
    "stage13b_source_before_fix.py"
)

AUDIT = (
    ROOT / "results/tables/"
    "stage13b_fix_source_audit.json"
)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def main():
    if not SOURCE.is_file():
        raise FileNotFoundError(SOURCE)

    before_bytes = SOURCE.read_bytes()
    before = before_bytes.decode("utf-8")

    original_hash = digest(before_bytes)

    # Validate that the original Python code parses.
    ast.parse(before)

    text = before
    changes = []

    replacements = [
        (
            "EPFL recognizes P (W) normalized as pw",
            "and 'p' in names",
            "and ('pw' in names or 'p' in names)",
        ),
        (
            "EPFL selects actual power column",
            "names.index('p'),",
            "(names.index('pw') if 'pw' in names "
            "else names.index('p')),",
        ),
        (
            "KIT converts TIMESTAMP to Unix seconds",
            "timestamp_ns // 1000000000",
            "CAST(FLOOR(epoch(timestamp_ns)) AS BIGINT)",
        ),
    ]

    for label, old, new in replacements:
        occurrences = text.count(old)

        if occurrences == 1:
            text = text.replace(old, new, 1)

            changes.append({
                "repair": label,
                "status": "APPLIED",
            })

        elif occurrences == 0 and new in text:
            changes.append({
                "repair": label,
                "status": "ALREADY_APPLIED",
            })

        else:
            raise RuntimeError(
                "Cannot safely patch: "
                + label
                + " (matches="
                + str(occurrences)
                + ")"
            )

    # Make sure the new code remains syntactically valid.
    ast.parse(text)

    if not BACKUP.exists():
        BACKUP.write_bytes(before_bytes)

    if text != before:
        temporary = Path(str(SOURCE) + ".part")

        try:
            temporary.write_text(
                text,
                encoding="utf-8"
            )
            temporary.replace(SOURCE)
        finally:
            temporary.unlink(missing_ok=True)

    after_bytes = SOURCE.read_bytes()

    result = {
        "stage": "0.13B-FIX",
        "status": "PATCH_VERIFIED",
        "source_file": str(
            SOURCE.relative_to(ROOT)
        ),
        "backup_file": str(
            BACKUP.relative_to(ROOT)
        ),
        "sha256_before": original_hash,
        "sha256_after": digest(after_bytes),
        "repairs": changes,
        "source_python_syntax_valid": True,
        "raw_measurement_files_modified": False,
        "road_graphs_modified": False,
    }

    AUDIT.write_text(
        json.dumps(
            result, indent=2,
            ensure_ascii=False
        ) + "\n",
        encoding="utf-8"
    )

    print(
        "PATCH_STATUS: PATCH_VERIFIED",
        flush=True
    )

    for item in changes:
        print(
            "REPAIR:",
            item["repair"],
            item["status"],
            flush=True
        )


if __name__ == "__main__":
    main()
