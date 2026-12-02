#!/usr/bin/env python3
import csv
import hashlib
import json
import os
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(os.environ.get(
    "FROMNCHARGE_ROOT",
    "/home/msoylu/alper/FromNCharge"
)).resolve()

T = ROOT / "results/tables"

A16 = T / "stage16a_anchor_mask_audit.json"
A16B = T / "stage16b_topology_mechanism_audit.json"
A16CA = T / "stage16c_london_edge_budget_source_preflight_audit.json"

DIAG = T / "stage16b_road_network_diagnostics.csv"
ORIG = T / "stage15a_full_london_targeted_arcs.csv"

ROAD = ROOT / (
    "data/processed/roads/london/"
    "london_roads.sqlite3"
)

OUT = T / "stage16cb_london_equal164_closure_masks.csv"
SUM = T / "stage16cb_london_equal164_closure_summary.csv"
AUD = T / "stage16cb_london_equal164_closure_audit.json"

VARS = (
    "original101",
    "corridor_q25",
    "corridor_q50",
    "corridor_q75",
    "corridor_q50_repeat"
)

EXPECTED = {
    "original101": 168,
    "corridor_q25": 175,
    "corridor_q50": 167,
    "corridor_q75": 173,
    "corridor_q50_repeat": 164
}

BUDGET = 164


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(
            lambda: f.read(1048576), b""
        ):
            h.update(block)
    return h.hexdigest()


def read(path):
    with path.open(
        newline="",
        encoding="utf-8-sig"
    ) as f:
        yield from csv.DictReader(f)


def save(path, fields, records):
    temp = path.with_name(path.name + ".part")
    try:
        with temp.open(
            "w",
            newline="",
            encoding="utf-8"
        ) as f:
            w = csv.DictWriter(
                f, fieldnames=fields
            )
            w.writeheader()
            w.writerows(records)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def findpaths(x):
    if isinstance(x, dict):
        for v in x.values():
            yield from findpaths(v)
    elif isinstance(x, list):
        for v in x:
            yield from findpaths(v)
    elif isinstance(x, str) and x.lower().endswith(".csv"):
        p = Path(x)
        if not p.is_absolute():
            p = ROOT / p
        p = p.resolve()
        if p.is_relative_to(ROOT) and p.is_file():
            yield p


def variant_label(value):
    label = re.sub(
        r"[^a-z0-9]+",
        "_",
        str(value).strip().lower()
    ).strip("_")

    aliases = {
        "original101": "original101",
        "original_101": "original101",
        "corridor_q25": "corridor_q25",
        "corridor_25": "corridor_q25",
        "corridor_q50": "corridor_q50",
        "corridor_50": "corridor_q50",
        "corridor_q75": "corridor_q75",
        "corridor_75": "corridor_q75",
        "corridor_q50_repeat": "corridor_q50_repeat",
        "corridor_50_repeat": "corridor_q50_repeat",
        "corridor_q50_rep2": "corridor_q50_repeat"
    }
    return aliases.get(label)


def alternatives():
    source_audit = json.loads(
        A16.read_text(encoding="utf-8")
    )

    paths = set(findpaths(source_audit))

    for p in T.iterdir():
        if (
            p.suffix.lower() == ".csv"
            and any(
                token in p.stem.lower()
                for token in (
                    "stage16a",
                    "alternative_anchor",
                    "anchor_variant"
                )
            )
        ):
            paths.add(p.resolve())

    groups = defaultdict(dict)
    evidence = {}
    catalog = []

    for path in sorted(paths):
        if path in (ORIG, OUT, SUM):
            continue

        try:
            with path.open(
                newline="",
                encoding="utf-8-sig"
            ) as f:
                reader = csv.DictReader(f)
                cols = reader.fieldnames or []

                source = next((
                    c for c in (
                        "source_graph_node_index",
                        "source_graph_index",
                        "from_graph_node_index",
                        "from_graph_node"
                    ) if c in cols
                ), None)

                target = next((
                    c for c in (
                        "target_graph_node_index",
                        "target_graph_index",
                        "to_graph_node_index",
                        "to_graph_node"
                    ) if c in cols
                ), None)

                variant_col = next((
                    c for c in (
                        "road_variant",
                        "variant",
                        "variant_name",
                        "road_case",
                        "closure_variant",
                        "scenario"
                    ) if c in cols
                ), None)

                if not source or not target:
                    catalog.append({
                        "path": str(path.relative_to(ROOT)),
                        "columns": cols[:25]
                    })
                    continue

                filename_variant = next((
                    v for v in VARS[1:]
                    if v in path.stem.lower()
                ), None)

                counts = Counter()

                for row in reader:
                    variant = (
                        variant_label(row[variant_col])
                        if variant_col
                        else filename_variant
                    )

                    if variant not in VARS[1:]:
                        continue

                    edge = (
                        int(row[source]),
                        int(row[target])
                    )

                    pair = (
                        min(edge),
                        max(edge)
                    )

                    old = groups[variant].get(pair)

                    if (
                        old is not None
                        and old["source"] != edge
                    ):
                        raise RuntimeError(
                            "Inconsistent endpoint orientation: "
                            + variant + " " + str(pair)
                        )

                    groups[variant][pair] = {
                        "source": edge,
                        "station": row.get(
                            "station_name", ""
                        )
                    }

                    counts[variant] += 1

                if counts:
                    evidence[
                        str(path.relative_to(ROOT))
                    ] = dict(counts)

        except (UnicodeError, csv.Error, ValueError) as exc:
            catalog.append({
                "path": str(path.relative_to(ROOT)),
                "error": repr(exc)[:250]
            })

    return groups, evidence, catalog


def main():
    required = (
        A16, A16B, A16CA,
        DIAG, ORIG, ROAD
    )

    for path in required:
        assert path.is_file(), str(path)

    preflight = json.loads(
        A16CA.read_text(encoding="utf-8")
    )

    assert preflight["status"] == (
        "LONDON_EDGE_BUDGET_SOURCE_PREFLIGHT_VERIFIED"
    )

    diagnosis = {
        row["road_variant"]:
            int(row["directed_graph_edges_removed"])
        for row in read(DIAG)
    }

    assert diagnosis["intact"] == 0
    assert all(
        diagnosis.get(v) == EXPECTED[v]
        for v in VARS
    )

    original = list(read(ORIG))
    assert len(original) == 101

    groups, evidence, catalog = alternatives()
    groups["original101"] = {}

    for row in original:
        edge = (
            int(row["source_graph_node_index"]),
            int(row["target_graph_node_index"])
        )

        pair = (min(edge), max(edge))
        assert pair not in groups["original101"]

        groups["original101"][pair] = {
            "source": edge,
            "station": row["station_name"]
        }

    variant_counts = {
        v: len(groups.get(v, {}))
        for v in VARS
    }

    print(
        "[LIVE] Discovered variant counts:",
        variant_counts,
        flush=True
    )

    if any(n != 101 for n in variant_counts.values()):
        print(
            "STATUS: LONDON_ALTERNATIVE_CLOSURES_NOT_IDENTIFIED"
        )
        print("DISCOVERED_FILES:", evidence)
        print("OTHER_HEADERS:", catalog[:15])

        raise RuntimeError(
            "Five complete 101-anchor variants "
            "not yet identified; no masks written"
        )

    # Independently reconstruct directed edge counts.
    # Road graph indices are checked against the
    # published Stage16B closure counts.
    connection = sqlite3.connect(
        "file:" + str(ROAD) + "?mode=ro",
        uri=True
    )

    try:
        node_ids = np.fromiter(
            (
                row[0]
                for row in connection.execute(
                    "SELECT osm_id "
                    "FROM road_nodes ORDER BY osm_id"
                )
            ),
            dtype=np.int64
        )

        assert len(node_ids) > 100000

        all_pairs = {
            pair
            for variant in groups.values()
            for pair in variant
        }

        assert all(
            0 <= a < b < len(node_ids)
            for a, b in all_pairs
        )

        osm_pairs = {
            (
                int(node_ids[a]),
                int(node_ids[b])
            ): (a, b)
            for a, b in all_pairs
        }

        direction_flags = {
            pair: 0
            for pair in all_pairs
        }

        cursor = connection.execute(
            "SELECT from_node, to_node "
            "FROM road_edges"
        )

        scanned = 0

        for batch in iter(
            lambda: cursor.fetchmany(100000),
            []
        ):
            for aa, bb in batch:
                aa, bb = int(aa), int(bb)
                raw_pair = (
                    min(aa, bb),
                    max(aa, bb)
                )

                index_pair = osm_pairs.get(raw_pair)

                if index_pair is None:
                    continue

                direction_flags[index_pair] |= (
                    1 if aa < bb else 2
                )

            scanned += len(batch)

            if scanned % 1000000 == 0:
                print(
                    "[LIVE] Road edges scanned:",
                    scanned,
                    flush=True
                )

    finally:
        connection.close()

    def weight(pair):
        flags = direction_flags[pair]
        return int(bool(flags & 1)) + int(bool(flags & 2))

    actual_counts = {
        variant: sum(
            weight(pair)
            for pair in edges
        )
        for variant, edges in groups.items()
    }

    print(
        "ORIGINAL_DIRECTED_ARC_COUNTS:",
        actual_counts,
        flush=True
    )

    if actual_counts != EXPECTED:
        print(
            "STATUS: GRAPH_OR_VARIANT_REPRODUCTION_MISMATCH"
        )
        print("EXPECTED:", EXPECTED)
        print("RECONSTRUCTED:", actual_counts)

        raise RuntimeError(
            "Directed road edge counts differ "
            "from Stage16B; no masks written"
        )

    for variant, edges in groups.items():
        assert len(edges) == 101
        assert all(
            weight(pair) in (1, 2)
            for pair in edges
        )

    print(
        "[LIVE] All five historical closure "
        "counts independently verified",
        flush=True
    )

    output_rows = []
    summary_rows = []

    for variant in VARS:
        original_budget = actual_counts[variant]

        repetitions = (
            1 if original_budget == BUDGET
            else 8
        )

        for rep in range(repetitions):
            seed = (
                20261109
                + 1000 * VARS.index(variant)
                + rep
            )

            weights = {
                pair: weight(pair)
                for pair in groups[variant]
            }

            one_direction = [
                pair for pair in sorted(weights)
                if weights[pair] == 1
            ]

            two_directions = [
                pair for pair in sorted(weights)
                if weights[pair] == 2
            ]

            rng = np.random.default_rng(seed)
            rng.shuffle(one_direction)
            rng.shuffle(two_directions)

            deficit = original_budget - BUDGET

            # Find an exact edge budget while
            # dropping the fewest whole links.
            choices = []

            for one_count in range(
                min(
                    len(one_direction),
                    deficit
                ) + 1
            ):
                if (deficit - one_count) % 2:
                    continue

                two_count = (
                    deficit - one_count
                ) // 2

                if two_count <= len(two_directions):
                    choices.append((
                        one_count + two_count,
                        one_count,
                        two_count
                    ))

            if not choices:
                raise RuntimeError(
                    "No exact whole-link solution: "
                    + variant
                )

            _, c1, c2 = min(choices)

            dropped = set(
                one_direction[:c1]
                + two_directions[:c2]
            )

            kept = sorted(
                set(groups[variant]) - dropped
            )

            assert sum(
                weights[pair]
                for pair in kept
            ) == BUDGET

            mask = (
                f"{variant}__equal{BUDGET}"
                f"__rep{rep:02d}"
            )

            fingerprint = hashlib.sha256(
                "\n".join(
                    f"{a}:{b}"
                    for a, b in kept
                ).encode()
            ).hexdigest()

            for a, b in kept:
                entry = groups[variant][(a, b)]

                output_rows.append({
                    "mask_id": mask,
                    "road_variant": variant,
                    "replicate": rep,
                    "source_graph_node_index":
                        entry["source"][0],
                    "target_graph_node_index":
                        entry["source"][1],
                    "station_name":
                        entry["station"],
                    "directed_arc_count_at_pair":
                        weights[(a, b)],
                    "observed_closure": "NO"
                })

            summary_rows.append({
                "mask_id": mask,
                "road_variant": variant,
                "replicate": rep,
                "seed": seed,
                "original_target_pairs": 101,
                "original_directed_arcs":
                    original_budget,
                "kept_target_pairs":
                    len(kept),
                "dropped_target_pairs":
                    len(dropped),
                "equal_directed_arc_budget":
                    BUDGET,
                "one_way_kept": sum(
                    weights[x] == 1
                    for x in kept
                ),
                "two_way_kept": sum(
                    weights[x] == 2
                    for x in kept
                ),
                "kept_endpoint_pairs_sha256":
                    fingerprint,
                "routing_recomputed": "NO"
            })

            print(
                "[LIVE] Matched mask:",
                mask,
                "| retained anchors:",
                len(kept),
                "| directed arcs:",
                BUDGET,
                flush=True
            )

    assert len(summary_rows) == 33

    assert len(output_rows) == sum(
        row["kept_target_pairs"]
        for row in summary_rows
    )

    mask_fields = [
        "mask_id",
        "road_variant",
        "replicate",
        "source_graph_node_index",
        "target_graph_node_index",
        "station_name",
        "directed_arc_count_at_pair",
        "observed_closure"
    ]

    summary_fields = [
        "mask_id",
        "road_variant",
        "replicate",
        "seed",
        "original_target_pairs",
        "original_directed_arcs",
        "kept_target_pairs",
        "dropped_target_pairs",
        "equal_directed_arc_budget",
        "one_way_kept",
        "two_way_kept",
        "kept_endpoint_pairs_sha256",
        "routing_recomputed"
    ]

    save(OUT, mask_fields, output_rows)
    save(SUM, summary_fields, summary_rows)

    report = {
        "stage": "0.16C-B",
        "status":
            "LONDON_EQUAL_164_DIRECTED_ARC_CLOSURE_MASKS_VERIFIED",
        "project_root": str(ROOT),
        "generated_utc":
            datetime.now(timezone.utc).isoformat(),
        "upstream_sha256": {
            path.name: sha(path)
            for path in (
                A16, A16B, A16CA,
                DIAG, ORIG
            )
        },
        "road_sqlite_bytes":
            ROAD.stat().st_size,
        "road_sqlite_sha256":
            sha(ROAD),
        "reconstructed_stage16b_directed_arcs":
            actual_counts,
        "graph_node_index_order":
            "Sorted road_nodes.osm_id; "
            "Stage16B edge counts independently reproduced",
        "candidate_artifacts": evidence,
        "equal_directed_arc_budget": BUDGET,
        "scenario_masks": len(summary_rows),
        "mask_csv":
            str(OUT.relative_to(ROOT)),
        "mask_csv_sha256":
            sha(OUT),
        "summary_csv":
            str(SUM.relative_to(ROOT)),
        "summary_sha256":
            sha(SUM),
        "road_routes_recomputed": False,
        "real_outages_observed": False,
        "original_data_modified": False,
        "earlier_stage_outputs_modified": False,
        "prism_modified": False
    }

    temp = AUD.with_name(
        AUD.name + ".part"
    )

    try:
        temp.write_text(
            json.dumps(
                report,
                ensure_ascii=False,
                indent=2
            ) + "\n",
            encoding="utf-8"
        )
        temp.replace(AUD)
    finally:
        temp.unlink(missing_ok=True)

    print()
    print("========== FROMNCHARGE 0.16C-B ==========")
    print("STATUS:", report["status"])
    print(
        "ORIGINAL_DIRECTED_ARC_COUNTS:",
        actual_counts
    )
    print("EXACT_MATCHED_BUDGET:", BUDGET)
    print("MASK_COUNT:", len(summary_rows))
    print("CLOSURE_ROWS:", len(output_rows))
    print(
        "DROPPED_ANCHORS_BY_VARIANT:",
        {
            variant: sorted(set(
                row["dropped_target_pairs"]
                for row in summary_rows
                if row["road_variant"] == variant
            ))
            for variant in VARS
        }
    )
    print("MASK_SHA256:", sha(OUT))
    print("SUMMARY_SHA256:", sha(SUM))
    print("AUDIT_SHA256:", sha(AUD))
    print("DIRECTED_ROUTING_RECOMPUTED: NO")
    print("PRISM_MODIFIED: NO")
    print("SEMANTIC_VALIDATION: PASSED")


if __name__ == "__main__":
    main()
