"""Generate data-driven TeX inputs and vector graphics, compile and check reading order."""

import re
import subprocess
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import pymupdf as pdf
from country_index import generate_index

TITLE = [
    "Common ground without consensus?",
    "Sexual scripts, shared hits and regional divides",
    "in 24 European music markets",
]


def composition(s):
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 2.16), layout="constrained", sharey=True)
    for ax, k, title, color in zip(
        axes,
        ["mean_rated_overlap", "joint_share_of_rated"],
        ["Overlap of all rated tracks", "Category share of that overlap"],
        ["#21468B", "#AE1C28"],
        strict=True,
    ):
        vals = s[k].values * 100
        ax.bar([0, 1, 2], vals, width=0.56, color=color)
        ax.set_xticks([0, 1, 2], s.index)
        ax.set_yticks([0, 10, 20, 30], ["0%", "10%", "20%", "30%"])
        ax.set_ylim(0, 39)
        ax.set_title(title, fontsize=10.4, weight="bold")
        ax.tick_params(length=0, labelsize=9.3)
        ax.grid(axis="y", color="#dee3e8", lw=0.6)
        ax.set_axisbelow(True)
        for spine in ax.spines.values():
            spine.set_visible(False)
        for i, v in enumerate(vals):
            ax.text(i, v + 1, f"{v:.1f}%", ha="center", fontsize=9.8)
    for ext in ["pdf", "png"]:
        fig.savefig("composition." + ext, dpi=210, bbox_inches="tight", pad_inches=0.04)
    plt.close(fig)


BLUE, RED = "#21468B", "#AE1C28"


def save(fig, name):
    for extension in ["png", "pdf"]:
        fig.savefig(f"{name}.{extension}", dpi=200, bbox_inches="tight", pad_inches=0.045)
    plt.close(fig)


def tex(t):
    return str(t).replace("&", r"\&").replace("%", r"\%")


def write_rows(name, rows):
    Path(name + ".tex").write_text(
        "\n".join(" & ".join(map(tex, r)) + r" \\" for r in rows) + "\n", encoding="utf8"
    )


def chart(n, h, labels, limit):
    fig, ax = plt.subplots(figsize=(7.2, h), layout="constrained")
    ax.set(yticks=np.arange(n), yticklabels=labels, xlim=(0, limit), ylim=(n - 0.5, -0.5))
    ax.set_axisbelow(True)
    ax.grid(axis="x", color="#d6d9e1", lw=0.65)
    ax.tick_params(length=0, labelsize=9.7)
    ax.xaxis.set_major_formatter(lambda x, _: f"{x:.0%}")
    for sp in ax.spines.values():
        sp.set_visible(False)
    return fig, ax


def finish(fig, ax, name):
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, 0.98), frameon=False, ncol=2, fontsize=9.6)
    save(fig, name)


def generate(summary):
    composition(summary)
    g = pd.read_csv("../tables/groups.csv").query("scope=='Europe'").sort_values("cell")
    labels = ["Neither", "Explicitness only", "Objectification only", "Both"]
    assert g.n.sum() == 38579
    write_rows(
        "cells",
        [
            [label, *[f"{v:,}" for v in r]]
            for label, r in zip(
                labels,
                g[["n", "casual_sex", "misogyny", "sexual_agency", "reciprocity"]].values,
                strict=True,
            )
        ],
    )
    fig, ax = chart(4, 2.27, labels, 0.6)
    for k, offset, col, label in [
        ("misogyny", -0.16, BLUE, "Misogyny"),
        ("sexual_agency", 0.16, RED, "Sexual agency"),
    ]:
        vals = g[k] / g.n
        bars = ax.barh(np.arange(4) + offset, vals, 0.26, color=col, label=label)
        ax.bar_label(bars, labels=[f"{v:.1%}" for v in vals], padding=3, fontsize=8.9)
    finish(fig, ax, "profiles")
    c = (
        pd.read_csv("../tables/circulation.csv")
        .query("profile=='joint'")
        .set_index(["year", "removal"])
    )
    base = c.xs(0, level=1)
    after = c.xs(10, level=1)
    bench = pd.read_csv("matched.csv").set_index("year")
    assert np.allclose(base.overlap, base.top_component / bench.observed)
    write_rows(
        "annual",
        [
            [
                y,
                int(r.hits),
                f"{after.loc[y].fraction:.1%}",
                f"{r.overlap:.1%}",
                f"{100 * r.top_component:.1f}",
                f"{bench.loc[y].observed:.1%}",
            ]
            for y, r in base.iterrows()
        ],
    )
    fig, ax = chart(3, 1.91, base.index, 0.55)
    ax.hlines(np.arange(3), after.overlap, base.overlap, lw=1.8, color="#9faabd")
    for t, marker, col, label in [
        (base, "o", BLUE, "Full category"),
        (after, "D", RED, "Ten leaders removed"),
    ]:
        ax.scatter(t.overlap, np.arange(3), marker=marker, color=col, label=label, s=30, zorder=4)
        for i, v in enumerate(t.overlap):
            ax.annotate(
                f"{v:.1%}",
                (v, i),
                xytext=(0, 6),
                textcoords="offset points",
                ha="center",
                fontsize=9,
            )
    finish(fig, ax, "removal")
    fig, ax = chart(3, 1.96, bench.index, 1)
    ax.errorbar(
        bench["median"],
        range(3),
        xerr=[bench["median"] - bench.low, bench.high - bench["median"]],
        fmt="o",
        color=BLUE,
        capsize=5,
        ms=5,
        label="Matched median and central 95%",
    )
    ax.scatter(
        bench.observed,
        range(3),
        marker="D",
        facecolor="white",
        edgecolor=RED,
        lw=1.5,
        zorder=4,
        label="Observed share",
    )
    for i, v in enumerate(bench.observed):
        ax.text(0.88, i, f"{v:.1%}", va="center", fontsize=9.4)
    finish(fig, ax, "reference")
    hits = (
        pd.read_csv("../tables/leaders.csv")
        .query("year==2020")
        .sort_values(["streams", "id"], ascending=[False, True])
    )
    write_rows(
        "hits",
        [
            [i + 1, r.track_title.split(" (feat.")[0], r.artist, f"{r.streams / 1e6:.1f}", r.reach]
            for i, r in enumerate(hits.itertuples())
        ],
    )
    rules = [
        "At least incidental",
        "At least substantial",
        "Central on both",
        "At least 70% stream coverage",
        "Equal market weights",
    ]
    sen = pd.read_csv("sensitivity.csv")
    assert sen.pairs.tolist() == [276, 276, 253, 55, 276]
    write_rows(
        "rules",
        [
            [label, r.pairs, f"{r.before:.1%}", f"{r.after:.1%}"]
            for label, r in zip(rules, sen.itertuples(), strict=True)
        ],
    )
    write_rows(
        "wider",
        [
            [k, *[f"{v:.1%}" for v in summary.iloc[:, i]]]
            for i, k in enumerate(
                [
                    "Mean overlap, all rated tracks",
                    "Category share of that overlap",
                    "Ten leaders’ share of that overlap",
                ]
            )
        ],
    )
    body = Path("abstract.txt").read_text(encoding="utf8").strip()
    Path("summary.tex").write_text(tex(body) + "\n", encoding="utf8")
    refs = [
        r"\hangindent=1.25em\hangafter=1\noindent\href{https://doi.org/"
        + doi
        + "}{"
        + tex(text)
        + r"}\par"
        for text, doi in (
            s.split("|") for s in Path("bibliography.txt").read_text(encoding="utf8").splitlines()
        )
    ]
    Path("references.tex").write_text("\n".join(refs) + "\n", encoding="utf8")


def build(summary, regional):
    generate(summary)
    generate_index()
    subprocess.run(["tectonic", "Shared_hits_VISTA_2027_atlas.tex"], check=True)
    with pdf.open("Shared_hits_VISTA_2027_atlas.pdf") as doc:
        print("PDF page lengths", [len(pg.get_text()) for pg in doc])
        preview = Path("../../../tmp/vista-latex")
        preview.mkdir(exist_ok=True, parents=True)
        for page in doc:
            page.get_pixmap().save(preview / f"{page.number + 1}.png")
        assert len(doc) == 12
        text = " ".join(doc[1].get_text().split())
        terms = [
            "2.1",
            "Interpreting sexual portrayals",
            "Sexual explicitness describes",
            "2.2",
            "Which charts and tracks",
            "MGD+",
            "2.3",
            "How much",
            "Bray",
            "2.4",
            "How closely",
            "human readings",
        ]
        positions = [text.index(t) for t in terms]
        assert positions == sorted(positions)

        def clean(s):
            return re.sub(
                r"\s+",
                "",
                s.replace("ﬁ", "fi")
                .replace("ﬂ", "fl")
                .replace("ﬀ", "ff")
                .replace("ﬃ", "ffi")
                .replace("ﬄ", "ffl")
                .replace("–", "-")
                .replace("’", "'")
                .replace("-\n", ""),
            )

        assert clean(Path("abstract.txt").read_text(encoding="utf8")) in clean(doc[0].get_text())
        assert len({link.get("uri") for link in doc[8].get_links() if link.get("uri")}) == 16
        for sample, start, stop in [("europe", 9, 10), ("global", 10, 12)]:
            rows = pd.read_csv(f"index-{sample}.csv")
            appendix = " ".join(" ".join(doc[i].get_text().split()) for i in range(start, stop))
            for row in rows.itertuples():
                line = (
                    f"{row.one_id_rank} {row.country} {row.v_n:,} {row.q_n:,} "
                    f"{row.v_index:.2f} {row.q_index:.2f} {row.one_id:.2f} "
                    f"{row.one_id_casual_pct:.1f}% {row.combined:.2f} {row.combined_rank}"
                )
                assert line in appendix, line
        print("Verified abstract, reading order, bibliography links and 92 appendix rows.")
