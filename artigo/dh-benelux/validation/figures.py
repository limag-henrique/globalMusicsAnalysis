"""Create vector graphics from the checked, aggregate tables. Run with ReportLab."""

import csv
import json
import os
from pathlib import Path

from reportlab.lib.colors import HexColor
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

home = Path(__file__).resolve().parents[1]
fig = home / "source"
data = home / "evidence"
for name, filename in [("Regular", "calibri.ttf"), ("Bold", "calibrib.ttf")]:
    pdfmetrics.registerFont(
        TTFont(name, str(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / filename))
    )
ink = "#000000"
grey = ink
gold = "#FDDA24"
red = "#EF3340"


def sheet(name, h):
    global c
    c = Canvas(
        str(fig / (name + ".pdf")), pagesize=(458, h), invariant=1, initialFontName="Regular"
    )
    c.setAuthor("")
    c.setTitle("Chart streams")


def txt(x, y, s, col=ink, f=10.6, b=True, align="left"):
    c.setFont("Bold" if b else "Regular", f)
    c.setFillColor(HexColor(col))
    {"left": c.drawString, "right": c.drawRightString, "center": c.drawCentredString}[align](
        x, y, s
    )


def line(x, y, a, b, col, width=1):
    c.setStrokeColor(HexColor(col))
    c.setLineWidth(width)
    c.line(x, y, a, b)


def box(x, y, w, h, col):
    c.setFillColor(HexColor(col))
    c.rect(x, y, w, h, stroke=0, fill=1)


s = json.loads((data / "results.json").read_text())["panel"]
sheet("volumes", 117)
txt(2, 102, "Selection rule", grey)
txt(110, 102, "Selected streams in billions", grey)
txt(455, 102, "Share", grey, align="right")
unit = 5.2
for y, label, key, colour, share in [
    (67, "Casual sex", "C_only", gold, "C_pct"),
    (34, "Explicitness", "E_only", red, "E_pct"),
]:
    txt(2, y + 8, label, ink, 11.5)
    end = 110
    for k, col in [("both", ink), (key, colour)]:
        n = s[k] / 1e9
        if k == "both":
            c.setStrokeColor(HexColor(ink))
            c.setLineWidth(0.75)
            c.rect(end, y, n * unit, 24, stroke=1, fill=0)
        else:
            box(end, y, n * unit, 24, col)
            for j in range(3, int(n * unit) - 4, 5):
                shift = 3 if k == "C_only" else -3
                line(end + j, y + 1, end + j + shift, y + 4, ink, 0.65)
        txt(
            end + n * unit / 2,
            y + 8,
            f"{n:.2f}",
            ink,
            11.2,
            align="center",
        )
        end += n * unit
    txt(455, y + 8, f"{s[share]:.2f}%", ink, 11.5, align="right")
txt(110 + s["both"] / 1e9 * unit / 2, 14, "Selected by both", grey, 10.4, False, "center")
txt(361, 14, "One rule only", grey, 10.4, False, "center")
c.save()
with (data / "belgium-netherlands.csv").open(encoding="utf8") as f:
    rows = {(r["market"], r["subset"]): r for r in csv.DictReader(f)}
sheet("markets", 176)
for off, sub, title in [
    (0, "full", "All rated IDs in each market"),
    (235, "shared", "Only the 1,811 shared IDs"),
]:
    txt(off + 111, 161, title, ink, 12, True, "center")
    for k, colour in [("BE", ink), ("NL", red)]:
        r = rows[k, sub]
        left, right = [float(r[j]) for j in ["C_pct", "E_pct"]]
        y1, y2 = [27 + 57 * (v - 7.5) for v in (left, right)]
        line(off + 48, y1, off + 174, y2, colour, 2.4)
        if k == "BE":
            line(off + 48, y1, off + 174, y2, gold, 1.25)
        c.setFillColor(HexColor(colour))
        for x, y in [(off + 48, y1), (off + 174, y2)]:
            if k == "BE":
                c.setStrokeColor(HexColor(ink))
                c.setFillColor(HexColor(gold))
                c.setLineWidth(1.15)
                c.circle(x, y, 3.5, stroke=1, fill=1)
            else:
                box(x - 3, y - 3, 6, 6, colour)
        txt(off + 41, y1 - 3.5, f"{k} {left:.2f}%", ink, 10.3, True, "right")
        txt(off + 181, y2 - 3.5, f"{right:.2f}% {k}", ink, 10.3)
    txt(off + 48, 7, "Casual sex", grey, 10.5, True, "center")
    txt(off + 174, 7, "Explicitness", grey, 10.5, True, "center")
line(229, 4, 229, 170, ink, 0.4)
c.save()
