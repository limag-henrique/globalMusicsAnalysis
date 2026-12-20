from pathlib import Path
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt

base = Path(__file__).resolve().parent
out = base / "gender"
out.mkdir(exist_ok=True)
names = pd.read_csv(base / "europe-geo.csv").set_index("market").name
d = pd.read_parquet(base / "recordings.parquet")
d = d[d.market.isin(names.index) & d.year.between(2019, 2021)]
print(d.shape, d.id.nunique())
d = d.dropna(subset=["explicitness", "objectification", "misogyny"]).copy()
assert len(d) == 98927 and d.id.nunique() == 38579
d["e"] = d.explicitness >= 2
d["o"] = d.objectification >= 2
d["m"] = d.misogyny >= 2
d["both"] = d.e & d.o
d["volume"] = d.streams * d.both
u = d.drop_duplicates("id")
print(u[["e", "o", "both", "m"]].sum())
print(u.groupby(["e", "o"]).m.agg(["sum", "size", "mean"]))
print("agency", sum(u.both & (u.sexual_agency >= 2)))
print(
    "limits", [(u[["explicitness", "objectification"]].min(axis=1) >= t).sum() for t in (1, 2, 3)]
)
m = (
    d.drop_duplicates(["market", "id"])
    .groupby("market")
    .agg(
        n=("id", "size"),
        joint=("both", "sum"),
        share=("both", "mean"),
        e=("e", "mean"),
        o=("o", "mean"),
        mis=("m", "mean"),
    )
    .sort_values("share", ascending=False)
)
print(m.round(4))
for y, g in d.groupby("year"):
    top = g.groupby("id").volume.sum().nlargest(10)
    print(y, top.sum() / g.volume.sum(), g.both.mean(), g.volume.sum() / g.streams.sum())
    if y == 2020:
        print(
            g[g.id.isin(top.index)]
            .groupby(["track_title", "artist"])
            .volume.sum()
            .sort_values(ascending=False)
            .to_string()[:650]
        )
raw = pd.read_parquet(base / "recordings.parquet", columns=["market", "id", "year"])
raw = raw[raw.market.isin(names.index) & raw.year.between(2019, 2021)]
m["coverage"] = m.n / raw.groupby("market").id.nunique()
m.to_csv(out / "europe.csv")
red = "#AE1C28"
blue = "#21468B"
plt.rcParams.update(
    {"font.family": "DejaVu Sans", "font.size": 9, "pdf.fonttype": 42, "text.color": blue}
)


def canvas(h, xmax, ymax):
    fig = plt.figure(figsize=(6.8, h))
    ax = fig.add_axes([0, 0, 1, 1], xlim=(0, xmax), ylim=(-0.55, ymax))
    ax.axis("off")
    return ax


def label(x, y, s, right=False, c=blue, b=False, size=9):
    ax.text(
        x,
        y,
        s,
        ha="right" if right else "left",
        va="center",
        color=c,
        weight="bold" if b else "normal",
        fontsize=size,
    )


def save(f):
    plt.savefig(out / (f + ".pdf"), facecolor="white")
    plt.close()


ax = canvas(1.55, 100, 3.9)
for i, (title, n, k) in enumerate(
    [
        ("Both themes", 2289, 1189),
        ("Objectification only", 880, 402),
        ("Explicitness only", 1320, 58),
        ("Neither theme", 34090, 355),
    ]
):
    y = 3 - i
    c = red if i in (0, 1) else blue
    label(0, y, title, b=True, c=c)
    ax.barh(y, 100 * k / n, left=26, height=0.48, color=c)
    label(85, y, f"{100 * k / n:.1f}%", True, c, True, 10)
    label(100, y, f"{k:,} / {n:,}", True, size=8)
save("contrast")
ax = canvas(5.8, 100, 24.8)
for x, s in [
    (0, "Market"),
    (32, "Rated IDs"),
    (44, "Coverage"),
    (55, "Both"),
    (88, "Share"),
    (99, "Misogyny"),
]:
    label(x, 24.1, s, x > 0, b=True, size=8)
for y, (code, r) in enumerate(m.iloc[::-1].iterrows()):
    label(0, y, names[code], b=True, size=8.5)
    for x, val in [
        (32, f"{r.n:,.0f}"),
        (44, f"{r.coverage:.1%}"),
        (55, f"{r.joint:.0f}"),
        (88, f"{r.share:.2%}"),
        (99, f"{r.mis:.2%}"),
    ]:
        label(x, y, val, True, red if x == 88 else blue, x == 88, 8.5)
    ax.barh(y, r.share * 150, left=57, height=0.5, color=red)
save("markets")
s = pd.read_csv(base.parent / "auditoria-atlas/europa.csv")
ax = canvas(2.75, 100, 3)
for x, t in [(0, "Year"), (25, "All rated tracks"), (68, "After removing ten hits")]:
    label(x, 2.8, t, b=True)
for y, (yr, g) in enumerate(s.groupby("year")):
    g = g.set_index("market")
    h = d[d.year == yr]
    top = h.groupby("id").volume.sum().nlargest(10)
    rest = h[~h.id.isin(top.index)].groupby("market")
    after = rest.volume.sum() / rest.streams.sum() > rest.both.mean()
    label(0, 2 - y, str(yr), b=True, size=12)
    for x, v, c in [(16, g.weighted > g.share, red), (60, after, blue)]:
        for j, code in enumerate(sorted(names.index)):
            ax.scatter(
                x + j % 12 * 2.48,
                2 - y + 0.115 - (j // 12) * 0.23,
                s=65,
                marker="s",
                edgecolors=c,
                facecolors=c if v[code] else "white",
                linewidths=0.65,
            )
        label(x + 31, 2 - y, f"{v.sum()}/24", c=c, b=True, size=10)
    print(
        yr,
        "market counts",
        v.sum(),
        "top range",
        h[h.id.isin(top.index)].groupby("id").market.nunique().min(),
    )
save("hits")
ax = canvas(1.4, 100, 1.7)
for y, (t, k, c) in enumerate(
    [("Positive agreement", 1 / 3, red), ("Overall agreement", 94 / 98, blue)]
):
    label(0, y, t, b=True, c=c)
    ax.barh(y, 60 * k, left=26, color=c, height=0.5)
    label(99, y, f"{k:.1%}", True, c, True, 12)
save("agreement")
world = (
    pd.read_csv(base.parent / "ranking-global/mercados.csv")
    .query("year==0")
    .set_index("market")
    .sort_values("rank_dual_pct")
)
atlas = pd.read_csv(base.parents[1] / "research/article/international-atlas.csv").set_index(
    "market_code"
)
assert len(world) == 68 and world.rated.eq(atlas.classified_tracks).all()
with (out / "world.tex").open("w", encoding="utf8") as f:
    for code, r in world.iterrows():
        title = atlas.loc[code, "market_name"]
        if code in names.index:
            title = r"\textcolor{blue}{\textbf{" + title + "}}"
        row = [
            str(int(r.rank_dual_pct)),
            title,
            f"{r.rated:,.0f}",
            f"{100 * r.rated / r.total:.1f}",
            f"{r.explicit_pct:.2f}",
            f"{r.object_pct:.2f}",
            r"\textcolor{red}{\textbf{" + f"{r.dual_pct:.2f}" + "}}",
            f"{atlas.loc[code, 'misogyny_pct']:.2f}",
        ]
        print(" & ".join(row) + r"\\", file=f)
print(m.coverage.agg(["min", "max"]), len(u), u.both.mean())
