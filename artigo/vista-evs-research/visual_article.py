"""Create the European atlas and charts for the manuscript."""

import ast
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from conference import markets
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.patches import Rectangle

P = Path(__file__).resolve().parent
plt.rcParams.update(
    {
        "font.size": 9,
        "font.family": "DejaVu Sans",
        "pdf.fonttype": 42,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.spines.left": False,
        "axes.edgecolor": "#b6c5cc",
        "xtick.color": "#354857",
        "ytick.color": "#354857",
        "axes.labelcolor": "#23384d",
        "text.color": "#1c3449",
        "xtick.major.size": 0,
        "ytick.major.size": 0,
    }
)
blue, orange, teal, grey = "#245581", "#b4521c", "#12766d", "#51616e"
colors = [blue, orange, teal, grey]


def save(f, name):
    f.savefig(
        P / (name + ".pdf"), metadata={"CreationDate": None}, bbox_inches="tight", pad_inches=0.055
    )
    plt.close(f)


def read(name):
    return pd.read_table(P / (name + ".tsv"))


d = pd.read_parquet(P / "recordings.parquet")
d = d[d.market.isin(markets) & d.year.between(2019, 2021) & d.both.notna()].copy()
d["both"] = d.both.astype(bool)
d["aff"] = d.romantic_affection >= 2
d["loss"] = d.heartbreak >= 2
d["mass"] = d.streams * d.both
pairs = read("exclusion-2021")
geo = pd.read_csv(P / "europe-geo.csv").set_index("market")
order = geo.sort_values(["region", "name"]).index.tolist()
matrix = pd.DataFrame(np.nan, index=order, columns=order)
for row in pairs.itertuples():
    matrix.at[row.a, row.b] = matrix.at[row.b, row.a] = row.after
pairs["within"] = pairs.a.map(geo.region) == pairs.b.map(geo.region)
print(pairs.groupby("within").after.agg(["size", "median"]), pairs.nsmallest(3, "after"))
m = d.groupby(["market", "year"])
atlas = m[["aff", "loss", "both"]].mean() * 100
atlas["streams"] = m.mass.sum() / m.streams.sum() * 100
atlas = (
    atlas.xs(2021, level=1)
    .loc[order]
    .join(matrix.mean().rename("distance"))
    .join(atlas.both.unstack())
)
atlas.to_csv(P / "europe-atlas.tsv", sep="\t")
print(atlas.round(2).to_string())
print("change", (atlas[2021] - atlas[2019]).agg(["min", "max"]), (atlas[2021] > atlas[2019]).sum())


def genre_metadata():
    folder = P.parents[1] / "mgd"
    songs = pd.read_csv(
        folder / "songs/spotify_hit_songs_dataset_complete.csv",
        sep="\t",
        usecols=["song_id", "artist_id"],
        dtype=str,
    )
    artists = {}
    for code in markets:
        file = folder / f"artists/{code.lower()}/{code.lower()}-artists-2021.csv"
        if file.exists():
            for artist in pd.read_csv(file, sep="\t", dtype=str).itertuples():
                if isinstance(artist.genres, str):
                    artists.setdefault(artist.artist_id, set()).update(
                        ast.literal_eval(artist.genres)
                    )
    tracks = d[d.year == 2021].drop_duplicates("id").set_index("id")
    lookup = {}
    for row in songs[songs.song_id.isin(tracks.index)].itertuples():
        first = ast.literal_eval(row.artist_id)[0]
        lookup.setdefault(row.song_id, set()).update(artists.get(first, set()))
    genres = pd.DataFrame(
        [(i, "|".join(sorted(lookup.get(i, set())))) for i in tracks.index], columns=["id", "tags"]
    )
    genres.to_csv(P / "genre-tags.tsv", index=False, sep="\t")


if "--metadata" in sys.argv:
    genre_metadata()
g = read("genre-tags").fillna("").set_index("id")
g["both"] = d[d.year == 2021].drop_duplicates("id").set_index("id").both
print("coverage", g.tags.ne("").sum(), len(g))
tags = g.tags.str.split("|").explode()
z = (
    tags[tags != ""]
    .to_frame()
    .join(g.both)
    .groupby("tags")
    .both.agg(["size", "mean"])
    .nlargest(6, "size")
)
print(z)
z.to_csv(P / "genre-summary.tsv", sep="\t")


def bars(ax):
    ax.spines["bottom"].set_visible(False)
    ax.set_axisbelow(True)
    ax.grid(axis="x", color="#dde5eb", lw=0.6)


def make_atlas():
    f, ax = plt.subplots(figsize=(7.1, 6.25))
    ax.set(xlim=(-2.8, 7.0), ylim=(24, -1.9))
    ax.axis("off")
    for j, label in enumerate(["Affection", "Loss", "Both", "Streams", "Gap"]):
        ax.text(j + 0.5, -0.73, label, ha="center", weight="bold", fontsize=8.5)
    ax.text(-2.22, -0.73, "Market", weight="bold")
    ax.text(6, -0.73, "Both, 2019–21", weight="bold", ha="center", fontsize=8.5)
    for i, (code, row) in enumerate(atlas.iterrows()):
        y = i + 0.5
        ax.text(-2.24, y, code, color=grey, va="center", fontsize=7.5)
        ax.text(
            -1.78,
            y,
            geo.at[code, "name"],
            va="center",
            fontsize=8.4,
            weight="bold" if code in ("NL", "RO") else "normal",
        )
        for j, v in enumerate(row.iloc[:5]):
            col = [blue, blue, teal, teal, orange][j]
            ax.add_patch(
                Rectangle(
                    (j, i + 0.04),
                    0.97,
                    0.92,
                    color=col,
                    alpha=min(0.85, v / (10 if j == 4 else 48)),
                    lw=0,
                )
            )
            ax.text(
                j + 0.48,
                y,
                f"{v:.1f}",
                va="center",
                ha="center",
                color="white" if v / (10 if j == 4 else 48) > 0.6 else "#132c3e",
                fontsize=8.4,
            )
        vals = row.iloc[-3:].to_numpy()
        ax.plot(
            [5.33, 5.92, 6.51],
            y - (vals - vals[0]) * 0.16,
            marker="o",
            ms=3.2,
            lw=1.3,
            color=teal if vals[-1] >= vals[0] else orange,
        )
        if i in [0, 5, 14, 18]:
            ax.hlines(i, -2.25, 6.8, color="#96aeba", lw=0.7)
    for i, j, t in [(0, 5, "EAST"), (5, 14, "NORTH"), (14, 18, "SOUTH"), (18, 24, "WEST")]:
        ax.text(
            -2.59,
            (i + j) / 2,
            t,
            rotation=90,
            va="center",
            ha="center",
            color=blue,
            weight="bold",
            fontsize=8,
        )
    save(f, "atlas24")


def heat():
    f, ax = plt.subplots(figsize=(6.65, 5.05))
    cm = LinearSegmentedColormap.from_list(
        "gap", ["#134c64", "#51a7a1", "#daede5", "#f9f2e1", "#e6ab73", "#ab4615"]
    )
    im = ax.imshow(matrix, vmin=0, vmax=14, cmap=cm, aspect="auto")
    ax.set_xticks(range(24), order, fontsize=7.7)
    ax.xaxis.tick_top()
    ax.set_yticks(range(24), order, fontsize=7.7)
    for k in [4.5, 13.5, 17.5]:
        ax.axhline(k, color="white", lw=1.5)
        ax.axvline(k, color="white", lw=1.5)
    for i in range(24):
        for j in range(24):
            if matrix.iloc[i, j] <= 1:
                ax.plot(j, i, "o", ms=2.6, color="white")
            if {order[i], order[j]} == {"NL", "RO"}:
                ax.add_patch(
                    Rectangle((j - 0.46, i - 0.46), 0.92, 0.92, fill=False, lw=1.6, ec="#ffd360")
                )
    cb = f.colorbar(im, ax=ax, fraction=0.044, pad=0.03)
    cb.set_label("Difference after exclusion (percentage points)")
    cb.outline.set_visible(False)
    save(f, "distances24")


def evolution():
    a = read("conference-results")
    f, (ax, bx) = plt.subplots(
        1, 2, figsize=(7.3, 2.8), gridspec_kw={"width_ratios": [1, 1.12]}, layout="constrained"
    )
    for ax1 in (ax, bx):
        ax1.set_xticks([0, 1, 2], [2019, 2020, 2021])
        ax1.grid(axis="y", color="#dce4ea", lw=0.6)
        ax1.set_axisbelow(True)
    ax.set_title("A   Tracks per pair", loc="left", weight="bold", fontsize=10)
    bx.set_title("B   Mean overlap (%)", loc="left", weight="bold", fontsize=10)
    ax.set_ylim(0, 335)
    ax.set_xlim(-0.45, 2.45)
    for k, c, legend in [("union_ids", "#cee0ec", "Combined"), ("shared_ids", blue, "Shared")]:
        ax.bar(range(3), a[k], width=0.61, color=c, label=legend)
        for i, v in enumerate(a[k]):
            ax.text(
                i,
                v + (-39 if k == "shared_ids" else 6),
                f"{v:.1f}",
                ha="center",
                fontsize=8.5,
                color="white" if k == "shared_ids" else blue,
            )
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.11), ncol=2, frameon=False, fontsize=8)
    bx.set_ylim(19, 46)
    bx.set_xlim(-0.18, 2.2)
    for k, c, legend, shape, off in [
        ("Tmean", blue, "Both · streams", "o", 1.2),
        ("jaccard", teal, "Both · IDs", "s", -2.9),
        ("Rmean", orange, "Other · streams", "^", 1),
    ]:
        bx.plot(range(3), a[k], color=c, lw=1.8, marker=shape, label=legend)
        for i, v in enumerate(a[k]):
            bx.text(
                i,
                v
                + (
                    -2.8 if k == "Rmean" and i == 0 else (1.3 if k == "jaccard" and i == 0 else off)
                ),
                f"{v:.1f}",
                color=c,
                ha="center",
                fontsize=8,
            )
    bx.legend(
        loc="upper center",
        bbox_to_anchor=(0.5, -0.11),
        frameon=False,
        ncol=3,
        fontsize=7.3,
        handlelength=1,
        columnspacing=0.8,
    )
    save(f, "circulation")


def concentration():
    a = read("conference-results").iloc[-1]
    f, ax = plt.subplots(figsize=(6.7, 1.5))
    for i, k in enumerate(["Tfraction", "Rfraction", "top10_Median"]):
        v = a[k]
        ax.barh(i, v, color=blue, height=0.63)
        ax.barh(i, 100 - v, left=v, color="#d5e6eb", height=0.63)
        ax.text(v / 2, i, f"{v:.1f}%", color="white", ha="center", va="center", weight="bold")
        ax.text((v + 100) / 2, i, f"{100 - v:.1f}%", ha="center", va="center")
    ax.set_yticks(range(3), ["Love and loss", "Other tracks", "Matched median"])
    ax.set_xticks([])
    ax.set_xlim(0, 100)
    ax.invert_yaxis()
    ax.spines["bottom"].set_visible(False)
    save(f, "leaders-share")


def exclusive():
    f, ax = plt.subplots(figsize=(5, 3.45))
    for i, (code, vs) in enumerate(
        [("Netherlands", [183 / 1551, 113 / 1071]), ("Romania", [151 / 1268, 81 / 788])]
    ):
        loc = np.arange(2) + i * 0.36
        ax.bar(loc, np.array(vs) * 100, width=0.33, color=[blue, orange][i], label=code)
        for j, v in zip(loc, vs, strict=True):
            ax.text(j, v * 100 + 0.38, f"{v * 100:.2f}%", ha="center", fontsize=10)
    ax.set_xticks([0.18, 1.18], ["Original", "Exclusive"], fontsize=11)
    ax.set_yticks([0, 4, 8, 12, 16], ["0%", "4%", "8%", "12%", "16%"])
    ax.set_ylim(0, 16)
    ax.legend(ncol=2, frameon=False, fontsize=10, loc="upper center")
    ax.grid(axis="y", color="#d8e3ea")
    ax.set_axisbelow(True)
    save(f, "exclusive-bars")


def genre():
    f, ax = plt.subplots(figsize=(5, 2.6))
    bars(ax)
    y = np.arange(len(z))
    ax.barh(y, z["mean"] * 100, color=teal, height=0.6)
    ax.set_yticks(y, z.index, fontsize=10)
    ax.set_xlim(0, 26)
    for i, v in enumerate(z["mean"]):
        ax.text(100 * v + 0.4, i, f"{100 * v:.1f}%", va="center")
    ax.invert_yaxis()
    save(f, "genres")


def sensitivity():
    scen = (
        read("audit-scenarios")
        .query("year==2021 and n_ids==8")
        .set_index("scenario")
        .loc[["Vertex", "R1", "R2", "both_readers", "Qwen"]]
    )
    f, axes = plt.subplots(1, 2, figsize=(7.2, 2.65), sharey=True, layout="constrained")
    for i, (ax, k, title, ref) in enumerate(
        zip(
            axes,
            ["intersection", "gap"],
            ["A   Shared tracks per pair", "B   Stream overlap gap (points)"],
            [67.188405797, 0],
            strict=True,
        )
    ):
        bars(ax)
        ax.set_title(title, fontsize=10, loc="left", weight="bold", pad=12)
        ax.set_yticks(range(5), ["Vertex", "Reader 1", "Reader 2", "Both required", "Qwen"])
        ax.axvline(ref, color=grey, ls="--", lw=1)
        for j, v in enumerate(scen[k]):
            c = [blue, teal, teal, teal, orange][j]
            ax.plot(v, j, "o", color=c, ms=6)
            ax.annotate(
                f"{v:.2f}",
                (v, j),
                xytext=(7, 0),
                textcoords="offset points",
                va="center",
                fontsize=8.5,
                color=c,
            )
        ax.set_ylim(4.55, -0.55)
        ax.set_xlim(*[(61, 71.5), (-3, 14)][i])
    save(f, "robust")


make_atlas()
heat()
evolution()
concentration()
exclusive()
genre()
sensitivity()
