"""Reuse the pairing from vista-evs-research/models.py and audit the Atlas."""

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import polars as pl

o = Path(__file__).resolve().parent
root = o.parents[1]
sys.path.insert(0, str(o.parent / "archive-documentary"))
import reproduce_analysis as legacy  # noqa: E402

rt = root / "data/runtime/kworb-kaggle-20261215"
old = root / "research/article/analysis-final"
L = pd.read_parquet(old / "native-id-annotations.parquet").set_index("chart_track_id")
topics = list(L.columns[6:])
assert len(topics) == 26

pos = (
    pl.scan_parquet(rt / "rankings-analysis.parquet")
    .filter((pl.col("position_status") == "accepted_position") & (pl.col("country") != "GLOBAL"))
    .select(
        "country",
        "spotify_id",
        "text_sha256",
        "candidate_sha256",
        "candidate_automated_review",
        "candidate_duration_review",
    )
    .unique()
    .collect()
)
scores = pl.read_parquet(rt / "model-scores.parquet").filter(pl.col("model") == "Qwen3.5-4B-Q4_K_M")
allowed = pl.concat(
    [
        pos.select("spotify_id", "text_sha256", pl.lit("catalog_checkpoint").alias("scope")),
        pos.filter(
            pl.col("candidate_automated_review") == "passed",
            pl.col("candidate_duration_review") == "duration_compatible",
        ).select(
            "spotify_id",
            pl.col("candidate_sha256").alias("text_sha256"),
            pl.lit("lyric_candidate").alias("scope"),
        ),
    ]
).drop_nulls()
q = (
    scores.join(allowed, on=["spotify_id", "text_sha256", "scope"], how="semi")
    .select("spotify_id", "scope", "text_sha256", "scores_json")
    .unique()
    .to_pandas()
)
q = q[q.scope == q.groupby("spotify_id").scope.transform("min")]
q = q[~q.spotify_id.duplicated(keep=False)].set_index("spotify_id")
Q = pd.DataFrame(
    {
        i: {legacy.canonical(k): x for k, x in json.loads(s).items()}
        for i, s in q.scores_json.items()
    }
).T[topics]
Q = Q[Q.isin([0, 1, 2, 3]).all(axis=1)]
Q["lyrics_hash"] = q.text_sha256
idx = Q.index.intersection(L.index)
idx = idx[Q.loc[idx, "lyrics_hash"].eq(L.loc[idx, "lyrics_hash"]).values]
print(len(Q), len(idx))
assert len(idx) > 0


vista = o.parent / "vista-evs-research"
atlas = pd.read_csv(old.parent / "international-atlas.csv").set_index("market_code")
rank = pd.read_csv(o.parent / "ranking-global/mercados.csv").query("year==0").set_index("market")
geo = pd.read_parquet(
    root
    / "data/derived/research_quality/country-all-history-20261011-022524"
    / "unique-chart-track-market-year-source.parquet"
)
geo = geo[geo.origin_platform.eq("SPOTIFY") & geo.market_code.isin(atlas.index)]
geo = geo[["market_code", "chart_track_id"]].drop_duplicates()
a = L.loc[pd.Index(geo.chart_track_id.unique()).intersection(L.index), topics]
assert a.isin(range(4)).all().all()


def dual(x):
    return x.explicitness.ge(2) & x.objectification.ge(2)


def counts(x):
    return pd.Series(
        dict(
            n=len(x),
            e=x.explicitness.ge(2).sum(),
            obj=x.objectification.ge(2).sum(),
            dual=dual(x).sum(),
            mis=x.misogyny.ge(2).sum(),
            agency=x.sexual_agency.ge(2).sum(),
        )
    )


j = geo.join(a, on="chart_track_id", how="inner")
check = (
    j.assign(dual=dual(j), e=j.explicitness.ge(2), obj=j.objectification.ge(2))
    .groupby("market_code")
    .agg(rated=("dual", "size"), dual=("dual", "sum"), explicit=("e", "sum"), object=("obj", "sum"))
)
for k in check:
    assert check[k].eq(rank[k]).all()
for k, t in zip(
    ["rated", "explicit", "object"],
    ["classified_tracks", "explicitness_positive", "objectification_positive"],
    strict=True,
):
    assert check[k].eq(atlas[t]).all()
print(
    "atlas",
    geo.chart_track_id.nunique(),
    L.loc[a.index, "lyrics_hash"].nunique(),
    counts(a).to_dict(),
)
print("coverage", (rank.rated / rank.total).agg(["min", "max"]))
print(
    rank.nsmallest(5, "rank_dual_pct")[["dual", "rated", "total"]],
    rank.loc["BR", ["dual", "rated", "total"]],
)
print(
    "threshold",
    [(i, int(a[["explicitness", "objectification"]].min(axis=1).ge(i).sum())) for i in (1, 2, 3)],
)
print("cases", counts(a[dual(a)]).to_dict(), counts(a[a.misogyny.ge(2)]).to_dict())
print(
    "qwen",
    counts(Q).to_dict(),
    Q[topics].nunique(axis=1).eq(1).sum(),
    Q.loc[idx, topics].nunique(axis=1).eq(1).sum(),
)
print(
    pl.scan_parquet(rt / "rankings-analysis.parquet")
    .filter((pl.col("position_status") == "accepted_position") & (pl.col("country") != "GLOBAL"))
    .group_by("provider")
    .agg(pl.col("date").min(), pl.col("date").max().alias("last"), pl.col("country").n_unique())
    .collect()
)
eu = pd.read_parquet(vista / "recordings.parquet").dropna(
    subset=["explicitness", "objectification"]
)
panel = pd.read_table(vista / "europe-atlas.tsv").market
eu = eu[eu.market.isin(panel) & eu.year.between(2019, 2021)].copy()
assert len(eu) == 98927 and eu.id.nunique() == 38579
eu["dual"] = dual(eu)
eu["positive_streams"] = eu.streams * eu.dual
m = eu.groupby(["market", "year"]).agg(
    n=("id", "size"),
    positive=("dual", "sum"),
    streams=("streams", "sum"),
    positive_streams=("positive_streams", "sum"),
)
m["share"] = m.positive / m.n
m["weighted"] = m.positive_streams / m.streams
m.to_csv(o / "europa.csv")
print("European amplification", (m.weighted > m.share).groupby(level=1).sum())
sub = (
    pl.scan_parquet(rt / "rankings-analysis.parquet")
    .filter(
        (pl.col("position_status") == "accepted_position")
        & (pl.col("country") != "GLOBAL")
        & (pl.col("provider") == "KWORB_SPOTIFY_WEB")
        & (pl.col("date").dt.year() == 2026)
    )
    .select("country", "date", "rank", "spotify_id")
    .collect()
    .to_pandas()
)
print(
    "recent",
    sub["rank"].agg(["min", "max"]),
    sub.country.nunique(),
    sub.date.min(),
    sub.date.max(),
    len(sub),
    sub.spotify_id.nunique(),
    sub.spotify_id.isin(Q.index).sum(),
    sub[sub.spotify_id.isin(Q.index)].spotify_id.nunique(),
)
out = rank[["rated", "total", "dual", "dual_pct", "rank_dual_pct", "rank_index"]].copy()
out["coverage"] = out.rated / out.total
for t in [1, 2, 3]:
    out[f"pct{t}"] = (
        100 * j[["explicitness", "objectification"]].min(axis=1).ge(t).groupby(j.market_code).mean()
    )
    out[f"rank{t}"] = out[f"pct{t}"].rank(ascending=False, method="min")
    print(t, out.nlargest(3, f"pct{t}").index.tolist(), out.loc["BR", f"rank{t}"])
out["misogyny_pct"] = atlas.misogyny_pct
out.to_csv(o / "mercados.csv")
print(
    "text",
    a.groupby(L.loc[a.index, "lyrics_hash"])[["objectification", "explicitness"]]
    .nunique()
    .gt(1)
    .any(axis=1)
    .sum(),
    L.loc[idx, "lyrics_hash"].nunique(),
)
for y, g in eu.groupby("year"):
    print(
        y,
        counts(g.drop_duplicates("id")).to_dict(),
        dual(g).mean(),
        g.loc[dual(g), "streams"].sum() / g.streams.sum(),
    )
print("eu", counts(eu.drop_duplicates("id")).to_dict())
rows = []


def compare(label, x, y):
    for t in ["explicitness", "objectification", "misogyny", "dual"]:
        u, w = (dual(z).astype(int) if t == "dual" else z[t].astype(float) for z in (x, y))
        d = u - w
        assert d.notna().all()
        p1, p2 = (u > 0, w > 0) if t == "dual" else (u >= 2, w >= 2)
        both = (p1 & p2).sum()
        rows.append(
            dict(
                pair=label,
                topic=t,
                n=len(d),
                mean1=u.mean(),
                mean2=w.mean(),
                sd1=u.std(),
                sd2=w.std(),
                delta=d.mean(),
                sd_delta=d.std(),
                mae=d.abs().mean(),
                exact=(d == 0).sum(),
                yes1=p1.sum(),
                yes2=p2.sum(),
                both=both,
                positive=2 * both / (p1.sum() + p2.sum()) if (p1 | p2).any() else np.nan,
            )
        )


compare("V-Q", L.loc[idx], Q.loc[idx])
clean = idx[Q.loc[idx, topics].nunique(axis=1) > 1]
compare("V-Q nonuniform", L.loc[clean], Q.loc[clean])
for t in ["explicitness", "objectification", "explicit_objectification"]:
    r = next(x for x in rows if x["topic"] == t.replace("explicit_objectification", "dual"))
    assert list(pd.read_csv(vista / "matched-models.csv", index_col=0).loc[t].iloc[:3]) == [
        r["yes1"],
        r["yes2"],
        r["both"],
    ]
df = pd.read_table(vista / "all-reviews.tsv").query("current")
assert len(df) == 3068
for model, g in df.groupby("model"):
    for subset, h in [("all", g), ("strict", g[(~g.exposed) & (g.identity == "confirmed")])]:
        z = h.pivot(index=["reader", "item"], columns="topic", values=["human", "ai"])
        compare(model + "-H " + subset, z.ai, z.human)
        b = z.human.reset_index()
        pairs = b.merge(b, on="item", suffixes=("", "_r")).query("reader<reader_r")
        if len(pairs):
            print(
                model,
                subset,
                "overlap",
                pairs.item.nunique(),
                len(pairs),
                pairs.groupby(["reader", "reader_r"]).size().to_dict(),
            )
            compare(
                "H-H " + model + " " + subset,
                pairs[topics],
                pairs[[t + "_r" for t in topics]].set_axis(topics, axis=1),
            )
res = pd.DataFrame(rows)
res.to_csv(o / "comparacoes.csv", index=False, float_format="%.6f")
print(res.query("topic!='misogyny'").round(3).to_string(index=False))

weekly = (
    pl.scan_parquet(rt / "rankings-analysis.parquet")
    .filter(
        (pl.col("position_status") == "accepted_position")
        & (pl.col("country") != "GLOBAL")
        & (pl.col("provider") == "KWORB_SPOTIFY_WEEKLY_WEB")
    )
    .select("country", "date", "rank", "spotify_id")
    .collect()
    .to_pandas()
)
weekly["year"] = weekly.date.dt.year
weekly["matched"] = weekly.spotify_id.isin(Q.index)
print(
    weekly.groupby("year").agg(
        markets=("country", "nunique"),
        weeks=("date", "nunique"),
        positions=("rank", "size"),
        ids=("spotify_id", "nunique"),
        matched=("matched", "mean"),
    )
)
for year, g in eu.groupby("year"):
    leaders = g.groupby("id").positive_streams.sum().nlargest(10)
    rest = g[~g.id.isin(leaders.index)]
    grouped = rest.groupby("market")
    print(
        year,
        leaders.sum() / g.positive_streams.sum(),
        (grouped.positive_streams.sum() / grouped.streams.sum() > grouped.dual.mean()).sum(),
    )
print("cross", pd.crosstab([a.explicitness >= 2, a.objectification >= 2], a.misogyny >= 2))
print("conflict dual", dual(a).groupby(L.loc[a.index, "lyrics_hash"]).nunique().gt(1).sum())
print("shared labels", df.groupby(["item", "topic"]).ai.nunique().gt(1).sum())
