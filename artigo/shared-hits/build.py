import re, json, hashlib, sys, subprocess
from pathlib import Path
import pandas as pd
import numpy as np
import pymupdf
import scipy, matplotlib, polars, pyarrow

P = Path(__file__).resolve().parent
assert Path.cwd() == P


def read(name):
    return pd.read_csv("tables/" + name + ".csv")


def write(name, s):
    Path(name).write_text(s, encoding="utf8")


abstract = Path("abstract.txt").read_text(encoding="utf8").strip()
assert len(abstract.split()) <= 300
write("abstract-body.tex", abstract.replace("%", r"\%"))
refs = []
for line in Path("fontes.md").read_text(encoding="utf8").splitlines():
    if "doi.org/" not in line or "Krippendorff" in line:
        continue
    who, title, doi = re.search(r"^(.*?)\[(.*?)\]\(https://doi.org/([^)]+)\)", line).groups()
    refs.append(
        who.split("**")[-1].strip().replace(" e ", " and ") + " " + title + r". \doi{" + doi + "}"
    )
refs.append(
    r"Seufitelli, D. B., Oliveira, G. P., Silva, M. O. and Moro, M. M. (2023). MGD+. An enhanced music genre dataset with success-based networks. Zenodo. \doi{10.5281/zenodo.8086643}"
)
write("references.tex", "\n\n".join(sorted(refs)))
s = read("songs")
assert s.id.is_unique and len(s) == 10 and s.q_joint.notna().equals(s.matched)


def clean(t):
    return t.replace("&", r"\&")


write(
    "examples.tex",
    "\n".join(
        [
            rf"\textbf{{{clean(r.track_title)}}} & {r.year} & {r.reach} & {r.share * 100:.3f}\% & "
            + " ".join(
                str(getattr(r, k))
                for k in "explicitness objectification casual_sex misogyny sexual_agency".split()
            )
            + r" \\"
            + "\n"
            + rf"{clean(r.artist)} & \multicolumn{{4}}{{l}}{{\texttt{{{r.id}}}}}\\[4pt]"
            for r in s.itertuples()
        ]
    ),
)
for doc in ("paper", "supplement"):
    assert Path(doc + ".tex").exists()
    subprocess.run(["tectonic", doc + ".tex"], check=True)
    pdf = pymupdf.open(doc + ".pdf")
    print(doc, len(pdf), [len(page.get_text()) for page in pdf])
print("words", len(abstract.split()))

summary = json.loads(Path("tables/summary.json").read_text())
g = read("groups").query("scope=='Europe'")
e = summary["Europe"]
assert g.n.sum() == e["n"] == 38579 and summary["ids"] == 50359
assert e["any_joint"] >= e["joint"] >= e["central"]
assert e["joint"] == 2289 and e["misogyny"] - g.misogyny.iloc[3] == 815
assert g.misogyny.tolist() == [355, 58, 402, 1189] and g.sexual_agency.tolist() == [
    911,
    548,
    35,
    242,
]
assert read("groups").query("scope=='MGD55'").n.sum() == 57113
a = read("agreement").query("topic=='joint' and sample=='all'").iloc[0]
assert a.yes == 1 and a.no == 93 and a.n == 98
m = read("markets")
assert not m.duplicated(["market", "year", "profile"]).any()
assert (m.hits <= m.rated).all() and (m.rated <= m.total).all()
h = m.query("profile=='joint' and year==2020")
assert (h.balanced & (h.weight > h.rate)).sum() == 43
c = read("circulation").query("profile=='joint'").set_index(["year", "removal"])
b = c.xs(0, level=1)
r = c.xs(10, level=1)
assert b.amplified.tolist() == [9, 20, 4] and r.amplified.tolist() == [3, 4, 4]
assert (b.overlap > r.overlap).all() and (b.pairs == 276).all()
assert np.allclose(
    r.fraction * 100, pd.read_csv("../musical-pornography/concentration.csv").observed
)
p = read("pairs")
assert not p.duplicated(["year", "profile", "removal", "left", "right"]).any()
assert p[["jaccard", "overlap", "exclusive_left", "exclusive_right"]].stack().between(0, 1).all()
assert np.isclose(
    p.query("year==2020 and profile=='joint' and removal==0").overlap.mean(), b.loc[2020].overlap
)
z = read("benchmark").query("year==2020 and control=='reach'").iloc[0]
assert z.low < z.observed < z.high
for val in [
    "24",
    "2019",
    "2021",
    "2020",
    "38,579",
    "50,359",
    "2,289",
    "276",
    f"{summary['rated_streams'] / summary['streams']:.2%}",
    *[f"{g[k][i] / g.n[i]:.1%}" for k in ("misogyny", "sexual_agency") for i in (2, 1)],
    f"{z.observed:.2%}",
    f"{b.loc[2020].top_component * 100:.2f}",
    f"{b.loc[2020].overlap:.2%}",
    f"{r.loc[2020].overlap:.2%}",
]:
    assert val in abstract, val
claims = [
    [
        "Panel",
        "coverage",
        "2019–21 daily MGD+",
        "distinct IDs, rated streams / total",
        "24 markets, 38,579 / 50,359 IDs, 70.65% streams",
        "summary.json, markets.csv",
        "Chart days only",
    ],
    [
        "Joint",
        "count",
        "European rated IDs",
        "min(E,O)>=2",
        "2,289",
        "Table 1, groups.csv",
        "No scene linkage",
    ],
    [
        "Single labels",
        "conditional rates",
        "O only vs E only",
        "402/880 vs 58/1320 and 35/880 vs 548/1320",
        "M 45.7% vs 4.4%, A 4.0% vs 41.5%",
        "Fig 1, groups.csv",
        "Common classifier",
    ],
    [
        "Leaders",
        "stream concentration",
        "2020 joint",
        "top ten / category",
        "39.45%, reach reference 25.3–45.9%",
        "benchmark.csv",
        "Random catalogue reference",
    ],
    [
        "Overlap",
        "mean of sums of minima",
        "276 pairs, 2020 joint",
        "normalise within profile, isolate leaders",
        "47.00%, leaders 36.21 pp",
        "Fig 3, pairs.csv",
        "Dependent pairs",
    ],
    [
        "Removal",
        "renormalised overlap",
        "276 pairs yearly",
        "remove pooled ten per year, recompute",
        "2019 29.01 to 18.87%, 2020 47.00 to 23.02%, 2021 23.82 to 14.44%",
        "Fig 3, circulation.csv",
        "Descriptive, cutoff 2",
    ],
    [
        "Breadth",
        "mean shared IDs",
        "2019–21 joint",
        "intersection averaged over pairs",
        "31.4, 49.6, 27.7",
        "circulation.csv",
        "ID may be an edition",
    ],
    [
        "Sensitivity",
        "overlap",
        "2020 matched pairs cutoff 3",
        "same 253 pairs",
        "5.62 to 6.39%",
        "Fig 4, sensitivity.csv",
        "Empty categories excluded",
    ],
]
pd.DataFrame(
    claims, columns="claim estimand universe calculation result evidence limitation".split()
).to_csv("tables/claims.csv", index=False)
files = [
    *P.glob("*.py"),
    *P.glob("*.tex"),
    P / "abstract.txt",
    P / "plano.md",
    P / "fontes.md",
    *[
        P.parent / "vista-evs-research" / n
        for n in ["markets.csv", "geography.csv", "recordings.parquet", "all-reviews.tsv"]
    ],
    P.parent / "ranking-global/mercados.csv",
    P.parent / "musical-pornography/concentration.csv",
    P.parent / "archive-documentary/reproduce_analysis.py",
    P.parents[1] / "research/article/analysis-final/native-id-annotations.parquet",
    P.parents[1] / "research/article/analysis-final/manifest.json",
    P.parents[1]
    / "data/derived/research_quality/country-all-history-20261011-022524/unique-chart-track-market-year-source.parquet",
    *[
        P.parents[1] / "data/runtime/kworb-kaggle-20261215" / n
        for n in ["rankings-analysis.parquet", "model-scores.parquet"]
    ],
    *[
        P.parents[1] / f"data/normalized/{n}_observations.parquet"
        for n in ["mgd", "kaggle_spotify"]
    ],
]


def checksum(path):
    with path.open("rb") as h:
        return hashlib.file_digest(h, "sha256").hexdigest()


write(
    "manifest.json",
    json.dumps(
        dict(
            words=len(abstract.split()),
            seed=20261220,
            draws=5000,
            python=sys.version,
            packages={
                k.__name__: k.__version__
                for k in [np, pd, polars, pyarrow, matplotlib, scipy, pymupdf]
            },
            sha256={str(path.relative_to(P.parents[1])): checksum(path) for path in files},
        ),
        indent=2,
    ),
)
print("Checks passed")
