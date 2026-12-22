"""Draw a schematic market map and a printable alphabetical lookup."""

import csv
from pathlib import Path

import figures as drawing
from figures import box, gold, ink, line, red, sheet, txt

base = Path(__file__).resolve().parents[1]
src = base / "source"
with (base / "evidence/atlas.csv").open(encoding="utf8") as f:
    stats = {r["code"]: r for r in csv.DictReader(f)}
loc = {}
for y, row in enumerate((src / "grid.txt").read_text(encoding="utf8").splitlines()):
    tokens = row.split()
    for x, code in zip(tokens[0::2], tokens[1::2], strict=True):
        assert code not in loc
        loc[code] = (int(x), y)
assert len(stats) == len(set(loc.values())) == 68 and loc.keys() == stats.keys()
fills = [None, gold, red, ink]


def mark(x, y, kind, w=21, h=19):
    col = fills[kind]
    if col:
        box(x, y, w, h, col)
    if kind == 0:
        drawing.c.setStrokeColorRGB(0, 0, 0)
        drawing.c.setLineWidth(0.5)
        drawing.c.rect(x + 0.25, y + 0.25, w - 0.5, h - 0.5, stroke=1, fill=0)
    else:
        for j in range(1, int(w - 2), 4):
            if kind == 1:
                line(x + j, y + 1, x + j + 2.2, y + 4, ink, 0.85)
            if kind == 2:
                line(x + j, y + 4, x + j + 2.2, y + 1, ink, 0.95)
            if kind == 3:
                line(x + j, y + 3.7, x + j + 2.3, y + 1, gold, 0.65)
                line(x + j, y + 1, x + j + 2.3, y + 3.7, gold, 0.65)


def draw_map(name, positions):
    assert len(set(positions.values())) == 68
    sheet(name, 273)
    for code, (ix, iy) in positions.items():
        p = float(stats[code]["switched_union_pct"])
        kind = sum(p >= v for v in [40, 45, 50])
        x = 1 + 22.8 * ix
        y = 250 - 20.6 * iy
        mark(x, y, kind)
        txt(x + 10.5, y + 6.1, code, ink if kind < 3 else gold, 10.8, True, "center")
    for i, (xx, title) in enumerate(
        zip(
            [0, 106, 226, 345],
            ["Below 40%", "40 to <45%", "45 to <50%", "50% or more"],
            strict=True,
        )
    ):
        mark(xx + 1, 8, i, 19, 13)
        txt(xx + 25, 11, title, ink, 10.5)
    line(1, 34, 455, 34, ink, 0.35)
    drawing.c.save()


draw_map("atlas-map", loc)
# Align NL with BE in the proposal while keeping the companion atlas unchanged.
proposal_grid = loc.copy()
for market in ("IE", "GB", "NL"):
    column, row = loc[market]
    proposal_grid[market] = (column - 1, row)
draw_map("proposal-map", proposal_grid)


def fmt(num):
    return f"{int(num):,}"


for n in range(2):
    rows = []
    for code, r in list(stats.items())[34 * n : 34 * (n + 1)]:
        row = (
            [code, r["name"], fmt(r["rated"]), f"{float(r['coverage_pct']):.1f}"]
            + [fmt(r[k]) for k in ["C", "E", "both", "switched", "selected"]]
            + [f"{float(r['switched_union_pct']):.2f}"]
        )
        if code in ["BE", "NL", "LU"]:
            row = [r"\textbf{" + k + "}" for k in row]
        rows.append(" & ".join(row) + r"\\")
    (src / f"lookup-{n + 1}.tex").write_text(
        "\n".join(rows) + "\n" + r"\bottomrule" + "\n", encoding="utf8"
    )
