from pathlib import Path
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter

P = Path(__file__).parent
F = P / "figures"
F.mkdir(exist_ok=True)


def read(t):
    return pd.read_csv(P / "tables" / (t + ".csv"))


blue, red, green = "#144E78", "#B44812", "#00796E"
plt.rcParams.update(
    {
        "font.size": 11,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.spines.left": False,
        "axes.spines.bottom": False,
        "xtick.major.size": 0,
        "ytick.major.size": 0,
        "text.color": "#183347",
        "axes.labelcolor": "#183347",
        "pdf.fonttype": 42,
    }
)


def start(height):
    global ax
    fig, ax = plt.subplots(figsize=(7.2, height), layout="constrained")
    ax.set_axisbelow(True)
    ax.grid(axis="x", color="#dbe2e5")
    ax.xaxis.set_major_formatter(PercentFormatter(1, 0))


def finish(name, limit):
    ax.set_xlim(0, limit)
    ax.invert_yaxis()
    ax.legend(
        loc="lower left",
        bbox_to_anchor=(0, 1),
        frameon=False,
        ncol=3,
        borderaxespad=0,
        handletextpad=0.35,
        columnspacing=1.1,
    )
    for ext in ["pdf", "png"]:
        plt.savefig(F / (name + "." + ext), dpi=190)
    plt.close()


g = read("groups").query("scope=='Europe'")
start(3.1)
y = np.arange(4)
for i, (t, l, col) in enumerate(
    zip(
        ["casual_sex", "misogyny", "sexual_agency"],
        ["Casual sex", "Misogyny", "Sexual agency"],
        [blue, red, green],
    )
):
    ax.barh(y + (i - 1) * 0.24, g[t] / g.n, height=0.2, label=l, color=col)
ax.set_yticks(y, ["Neither", "Explicitness only", "Objectification only", "Both"])
finish("profiles", 1)


def dots(y, l, r, names, labels, limit, name, height):
    start(height)
    ax.hlines(y, l, r, color="#abbcc6", lw=2)
    ax.scatter(l, y, color=blue, label=labels[0], s=48)
    ax.scatter(r, y, color=red, marker="D", label=labels[1], s=31)
    ax.set_yticks(y, names)
    finish(name, limit)


m = (
    read("markets")
    .query("Europe and year==2020 and profile=='joint'")
    .sort_values("rate", ascending=False)
)
dots(
    np.arange(len(m)),
    m.rate,
    m.weight,
    m.market,
    ["Rated IDs", "Rated streams"],
    0.3,
    "markets",
    5.7,
)
c = read("circulation")
b = c.query("profile=='joint' and removal==0")
a = c.query("profile=='joint' and removal==10")
dots(
    np.arange(3),
    b.overlap,
    a.overlap,
    b.year,
    ["Full category", "After removing ten leaders"],
    0.51,
    "leaders",
    2.1,
)
z = c.query("year==2020").set_index(["profile", "removal"])
order = ["any_joint", "joint", "central", "strict", "substitution"]
dots(
    np.arange(5),
    *[z.xs(i, level=1).loc[order].overlap for i in (0, 10)],
    ["Cutoff 1", "Cutoff 2", "Cutoff 3", "Higher coverage", "Paired substitution"],
    ["Full category", "After removing ten leaders"],
    0.51,
    "sensitivity",
    2.65,
)
