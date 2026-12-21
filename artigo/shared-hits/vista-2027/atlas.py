"""Rebuild the figures, inputs and LaTeX article."""

import os, json
from revision import decomposition
from article import build
from verify import validate
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap, Normalize
from matplotlib.patches import Rectangle


os.chdir(Path(__file__).parent)
blue, red = "#21468B", "#AE1C28"
cmap = LinearSegmentedColormap.from_list("ink", ["#f2f6fd", "#aac6e9", "#4777b7", blue, "#0d2047"])
plt.rcParams.update(
    {"pdf.fonttype": 42, "font.size": 10, "axes.spines.top": False, "axes.spines.right": False}
)
geo = (
    pd.read_csv("../../vista-evs-research/europe-geo.csv")
    .set_index("market")
    .sort_values(["region", "market"])
)
codes = geo.index
m = pd.read_csv("../tables/markets.csv").query("Europe")
pairs = pd.read_csv("../tables/pairs.csv").query("profile=='joint' and removal in [0,10]")
rows = []
for y, g in pairs.groupby("year"):
    z = g.pivot(index=["left", "right"], columns="removal", values="overlap").reset_index()
    assert len(z) == 276 and z.notna().all().all()
    z["same"] = z.left.map(geo.region) == z.right.map(geo.region)
    for name, t in [("all", z), ("within", z[z.same]), ("across", z[~z.same])]:
        rows.append([y, name, len(t), t[0].mean(), t[10].mean(), (t[0] > t[10]).sum()])
    if y == 2020:
        data = z
regional = pd.DataFrame(rows, columns="year group n before after lower".split())
regional.to_csv("regions.csv", index=False)
print(regional)


def matrix(col):
    a = data.pivot(index="left", columns="right", values=col).reindex(index=codes, columns=codes)
    return a.combine_first(a.T)


before, after = matrix(0), matrix(10)
assert (before > after).sum().sum() == 552
t = m.query("year==2020 and profile=='joint'").set_index("market")
atlas = (
    geo.join(t[["rated", "hits", "weight", "volume"]])
    .join(m.query("year==2020").pivot(index="market", columns="profile", values="rate"))
    .join(m.query("profile=='joint'").pivot(index="market", columns="year", values="rate"))
)
atlas["before"] = before.mean()
atlas["after"] = after.mean()
atlas.to_csv("atlas.csv")


def save(fig, name):
    for ext in ("pdf", "png"):
        fig.savefig(name + "." + ext, dpi=210, bbox_inches="tight", pad_inches=0.06)
    plt.close(fig)


def project(lon, lat):
    u, v, h = np.radians(lon) - np.radians(11), np.radians(lat), np.radians(53)
    k = np.sqrt(2 / (1 + np.sin(h) * np.sin(v) + np.cos(h) * np.cos(v) * np.cos(u))) * 6371
    return k * np.cos(v) * np.sin(u), k * (
        np.cos(h) * np.sin(v) - np.sin(h) * np.cos(v) * np.cos(u)
    )


fig, ax = plt.subplots(figsize=(7.25, 6.1))
ax.set(aspect="equal", xlim=(-2380, 2240), ylim=(-2030, 2020))
ax.axis("off")
for code, parts in json.loads(Path("outlines.json").read_text()).items():
    for part in parts:
        ax.fill(
            *project(*np.array(part).T),
            fc=cmap(atlas.at[code, "after"] / 0.35) if code in codes else "#e1e1df",
            ec="white",
            lw=0.5,
        )
centres = dict(
    AT=(14, 47.5),
    BE=(4.5, 50.7),
    CH=(8, 46.8),
    CZ=(15.4, 49.9),
    DE=(10.2, 51.2),
    DK=(9.4, 56.3),
    ES=(-3, 40.3),
    FI=(26, 63.5),
    FR=(2.5, 46.7),
    GB=(-2.6, 54.6),
    GR=(22.2, 39.4),
    HU=(19.5, 47.1),
    IE=(-8, 53.4),
    IS=(-18.8, 65),
    IT=(12.4, 42.8),
    LT=(23.9, 55.2),
    LV=(25, 57),
    NL=(5.5, 52.3),
    NO=(8.3, 61),
    PL=(19.3, 52.1),
    PT=(-8.1, 39.6),
    RO=(25, 45.8),
    SE=(15.4, 60),
    SK=(19.6, 48.8),
)
offset = {
    "BE": (-35, 9),
    "NL": (-9, 28),
    "DK": (-26, 10),
    "CH": (-20, -17),
    "AT": (-7, -24),
    "SK": (39, -3),
    "HU": (5, -26),
    "LT": (34, -8),
    "LV": (34, 7),
    "IT": (28, 0),
    "PT": (-24, 0),
    "CZ": (0, 0),
    "IE": (-23, -4),
    "NO": (-23, 5),
}
for code, coord in centres.items():
    xy = project(*coord)
    ax.annotate(
        code,
        xy,
        xytext=offset.get(code, (0, 0)),
        textcoords="offset points",
        ha="center",
        va="center",
        fontsize=9,
        weight="bold",
        bbox=dict(fc="white", edgecolor="none", pad=0.85),
        arrowprops=dict(arrowstyle="-", lw=0.7, color="#151515", shrinkB=0),
    )
bar = fig.colorbar(
    plt.cm.ScalarMappable(norm=Normalize(0, 35), cmap=cmap),
    ax=ax,
    orientation="horizontal",
    fraction=0.04,
    pad=0.02,
    aspect=42,
)
bar.set_label("Mean overlap with the other 23 markets after removal (%)")
bar.outline.set_visible(False)
save(fig, "evidence-map")
fig = plt.figure(figsize=(8, 7.55))
ax = fig.add_axes([0.07, 0.15, 0.77, 0.77 * 8 / 7.55])
grid = np.where(np.triu(np.ones((24, 24)), 1), before, after)
ax.imshow(grid, cmap=cmap, vmin=0, vmax=0.85)
ax.set_xticks(range(24), codes, fontsize=9.35)
ax.set_yticks(range(24), codes, fontsize=9.35)
ax.tick_params(top=True, labeltop=True, bottom=False, labelbottom=False, length=0)
ax.set_title(
    "Upper triangle   /   full category",
    loc="right",
    color=blue,
    pad=10,
    weight="bold",
    fontsize=11,
)
ax.set_xlabel(
    "Lower triangle   /   ten leaders removed", loc="left", color=blue, weight="bold", fontsize=11
)
side = fig.add_axes([0.858, 0.15, 0.14, 0.77 * 8 / 7.55])
side.barh(range(24), atlas.volume * 100, color="#666e79", height=0.66)
side.set(xlim=(0, 100), ylim=(23.5, -0.5), yticks=[], xticks=[0, 50, 100])
side.set_title("Rated streams\\n(%)".replace("\\n", "\n"), fontsize=9)
side.tick_params(labelsize=8)
for i in range(24):
    ax.text(i, i, "–", ha="center", va="center", color="#777777", fontsize=8)
for b in np.flatnonzero(geo.region.values[1:] != geo.region.values[:-1]) + 0.5:
    ax.axvline(b, color="white", lw=1.5)
    ax.axhline(b, color="white", lw=1.5)
for a, b in [("AT", "DE"), ("NL", "RO")]:
    i, j = codes.get_loc(a), codes.get_loc(b)
    for x, y in [(i, j), (j, i)]:
        ax.add_patch(Rectangle((x - 0.5, y - 0.5), 1, 1, fc="none", ec=red, lw=1.7))
bar = fig.colorbar(
    ax.images[0],
    cax=fig.add_axes([0.07, 0.069, 0.77, 0.018]),
    orientation="horizontal",
    ticks=[0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.85],
    format=lambda v, _: f"{v:.0%}",
)
bar.outline.set_visible(False)
bar.ax.tick_params(labelsize=8.5)
save(fig, "pair-heatmap")
fig, ax = plt.subplots(figsize=(9, 7.8))
ax.set(xlim=(-2.8, 9.55), ylim=(24.1, -2.35))
ax.axis("off")
cols = ["casual_sex", "misogyny", "sexual_agency", 2019, 2020, 2021, "weight", "after"]
pos = [0, 1, 2, 3.25, 4.25, 5.25, 6.5, 7.65]
for l, r, name in [
    (0, 3, "Profile · 2020"),
    (3.25, 6.25, "Joint share of IDs"),
    (6.5, 8.65, "Streams · 2020"),
]:
    ax.text((l + r) / 2, -1.65, name, ha="center", weight="bold", fontsize=11)
    ax.plot([l, r], [-1.4] * 2, color="black", lw=0.6)
for x, label in zip(
    pos, ["Casual", "Misog.", "Agency", "2019", "2020", "2021", "Joint", "Overlap"]
):
    ax.text(x + 0.5, -0.48, label, ha="center", fontsize=9.7)
ax.text(-2.74, -0.48, "Market", weight="bold")
for i, (code, row) in enumerate(atlas.iterrows()):
    ax.text(-2.74, i + 0.5, code, va="center", weight="bold", fontsize=9)
    ax.text(-2.13, i + 0.5, row["name"], va="center", fontsize=9.6)
    for x, k in zip(pos, cols):
        v = row[k]
        ax.add_patch(Rectangle((x, i), 0.98, 0.96, fc=cmap(v / 0.35)))
        ax.text(
            x + 0.5,
            i + 0.5,
            f"{100 * v:.1f}",
            ha="center",
            va="center",
            color="white" if v > 0.17 else "black",
            fontsize=10,
        )
    if i and row.region != atlas.iloc[i - 1].region:
        ax.axhline(i, color="black", lw=0.6)
bar = fig.colorbar(
    plt.cm.ScalarMappable(norm=Normalize(0, 35), cmap=cmap),
    cax=fig.add_axes([0.305, 0.069, 0.55, 0.017]),
    orientation="horizontal",
    ticks=np.arange(0, 36, 5),
    format=lambda v, _: f"{v:.0f}%",
)
bar.outline.set_visible(False)
bar.ax.tick_params(labelsize=9.7)
save(fig, "market-atlas")
assert np.allclose(
    atlas.loc[["ES", "HU"], ["joint", "weight", "after"]].values.astype(float) * 100,
    [[8.35, 13.61, 0.70], [8, 9.58, 34.09]],
    atol=0.005,
)
assert round(before.max().max() * 100, 1) == 83.5
assert np.allclose(
    regional.loc[[4, 5], ["before", "after"]].values, [[0.561, 0.321], [0.441, 0.201]], atol=0.0005
)
summary = decomposition(pairs)
validate(regional, summary)


build(summary, regional)
