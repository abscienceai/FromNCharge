#!/usr/bin/env python3
from pathlib import Path
import json
import math

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path("/home/msoylu/alper/FromNCharge")
SUMMARY = ROOT / "results/audits/stage21y/stage21z_factorial_crosssolver_v2/summary.json"
OUT = ROOT / "figures/supp_factorial_gain_cost_matrix.pdf"

if not SUMMARY.is_file():
    raise SystemExit(f"MISSING_SUMMARY: {SUMMARY}")

data = json.loads(SUMMARY.read_text())

gaps = [0, 1, 2, 5, 10]
cost_factors = [1, 2]
col_labels = ["Base cost cap", "2× cost cap"]

unavoidable = np.zeros((len(gaps), len(cost_factors)), dtype=int)
avoidable = np.zeros((len(gaps), len(cost_factors)), dtype=int)

for i, gap in enumerate(gaps):
    for j, cf in enumerate(cost_factors):
        key = f"gap{gap}_cost{cf}"
        row = data["counts"].get(key, {})
        unavoidable[i, j] = int(row.get("UNAVOIDABLE", 0))
        avoidable[i, j] = int(row.get("AVOIDABLE", 0))

total_cases = int(data.get("cases", 206))
direct_solver_tests = int(data.get("direct_solver_tests", 8240))

fig, ax = plt.subplots(figsize=(7.2, 5.6))

im = ax.imshow(unavoidable, aspect="auto")

ax.set_xticks(np.arange(len(cost_factors)))
ax.set_xticklabels(col_labels, fontsize=10)
ax.set_yticks(np.arange(len(gaps)))
ax.set_yticklabels([str(g) for g in gaps], fontsize=10)

ax.set_xlabel("Cost-cap setting", fontsize=11)
ax.set_ylabel("Allowed training-gain loss (pairs)", fontsize=11)
ax.set_title(
    "Independent cross-solver certificates across gain and cost tolerances\n"
    f"({total_cases} mixed configurations; {direct_solver_tests} direct solver tests)",
    fontsize=12,
    pad=12
)

maxv = unavoidable.max() if unavoidable.size else 1

for i in range(len(gaps)):
    for j in range(len(cost_factors)):
        u = unavoidable[i, j]
        a = avoidable[i, j]
        txt_color = "white" if u > 0.55 * maxv else "black"
        ax.text(
            j, i,
            f"U={u}\nA={a}",
            ha="center", va="center",
            fontsize=10, color=txt_color
        )

cbar = fig.colorbar(im, ax=ax, shrink=0.9)
cbar.set_label("Unavoidable mixed configurations", fontsize=10)

note = (
    "Cell annotations report counts of unavoidable (U) and avoidable (A) mixed configurations.\n"
    "Unavoidability decreases as gain tolerance is relaxed; doubling the tested cost cap does not change counts."
)
fig.text(0.02, 0.02, note, fontsize=9)

fig.tight_layout(rect=[0, 0.06, 1, 1])
OUT.parent.mkdir(parents=True, exist_ok=True)
fig.savefig(OUT, format="pdf", bbox_inches="tight")
print(f"PDF_READY: {OUT}")
