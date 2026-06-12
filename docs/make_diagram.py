"""Render docs/architecture.png. Run: python docs/make_diagram.py"""

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch
from pathlib import Path

PURPLE = "#6E56CF"
DARK = "#1f2330"
GRAY = "#d9d9e3"
LGRAY = "#f4f4f8"
GREEN = "#2EAD33"
RED = "#d6455d"

fig, ax = plt.subplots(figsize=(11.5, 8.6), dpi=150)
ax.set_xlim(0, 100)
ax.set_ylim(0, 100)
ax.axis("off")


def box(x, y, w, h, title, body="", fc="white", ec=GRAY, tc=DARK, title_color=None, fs=12):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.6,rounding_size=2",
                                linewidth=1.6, edgecolor=ec, facecolor=fc))
    if body:
        top = y + h - 2.4
        ax.text(x + w / 2, top, title, ha="center", va="top",
                fontsize=fs, fontweight="bold", color=title_color or tc)
        ax.text(x + w / 2, top - 3.9, body, ha="center", va="top", fontsize=8.8, color=tc)
    else:
        ax.text(x + w / 2, y + h / 2, title, ha="center", va="center",
                fontsize=fs, fontweight="bold", color=title_color or tc)


def arrow(x1, y1, x2, y2, color=PURPLE, label="", lx=2.0):
    ax.add_patch(FancyArrowPatch((x1, y1), (x2, y2), arrowstyle="-|>",
                                 mutation_scale=15, linewidth=1.6, color=color))
    if label:
        ax.text((x1 + x2) / 2 + lx, (y1 + y2) / 2, label, ha="left", va="center",
                fontsize=8.2, color=color, style="italic")


ax.text(2, 99, "multi-agent-analyst", ha="left", va="top", fontsize=10, color="#8a8a99")

box(27, 88, 46, 9, "Business question",
    '"How many May orders qualified for free shipping?"',
    fc=PURPLE, ec=PURPLE, title_color="white", tc="white")
arrow(50, 88, 50, 81)

box(27, 70, 46, 11, "Planner",
    "decomposes the question\npicks workers  ·  plan validated in code")

# fan out to the two workers
arrow(40, 70, 25, 60)
arrow(60, 70, 75, 60)

box(4, 42, 42, 18, "SQL worker",
    "writes SQL from the live schema\nread-only connection · safety gate\nself-corrects on errors",
    fs=11.5)
box(54, 42, 42, 18, "Doc worker",
    "BM25 over policy documents\npure Python, deterministic\nreturns cited passages",
    fs=11.5)

box(7, 33, 36, 6.5, "SQLite  ·  mode=ro", fc=LGRAY, fs=9.5)
arrow(25, 42, 25, 39.5)
box(57, 33, 36, 6.5, "policy .md files", fc=LGRAY, fs=9.5)
arrow(75, 42, 75, 39.5)

# converge on the verifier
arrow(25, 33, 25, 28)
arrow(75, 33, 75, 28)
arrow(25, 28, 42, 22.5)
arrow(75, 28, 58, 22.5)

box(27, 13, 46, 10, "Verifier",
    "is the evidence sufficient and consistent?\nnumbers from SQL · rules from policy")

# Crew-level self-correction: verifier objections re-drive the SQL worker.
fb = FancyArrowPatch((27, 20), (12, 41), arrowstyle="-|>", mutation_scale=15,
                     linewidth=1.8, color=RED, connectionstyle="arc3,rad=0.35",
                     linestyle=(0, (5, 3)))
ax.add_patch(fb)
ax.text(3.5, 26, "objections:\nredo once", ha="left", va="center",
        fontsize=8.6, color=RED, fontweight="bold")

arrow(42, 13, 30, 6.5, color=GREEN)
arrow(58, 13, 70, 6.5, color=RED)

box(7, 0.5, 40, 6, "Answer with citations\n[sql-1] · [shipping-policy]",
    fc="white", ec=GREEN, fs=9.5)
box(56, 0.5, 40, 6, "Honest refusal:\nsays what is missing",
    fc="white", ec=RED, fs=9.5)

out = Path(__file__).resolve().parent / "architecture.png"
plt.savefig(out, bbox_inches="tight", facecolor="white", dpi=150)
print("wrote", out)
