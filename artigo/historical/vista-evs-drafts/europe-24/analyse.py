import polars as p, itertools, numpy as np, pandas as pd
from datetime import date

markets = "AT BE CH CZ DE DK EE ES FI FR GB GR HU IE IS IT LT LV NL NO PL PT SE SK".split()
d = (
    p.scan_parquet("data/normalized/mgd_observations.parquet")
    .filter(
        p.col("country_code").is_in(markets)
        & p.col("period_start").is_between(date(2017, 1, 1), date(2021, 12, 31))
    )
    .select("country_code", "period_start", "native_id", "rank", "metric_value")
    .unique()
    .collect()
)
assert not d.null_count().sum_horizontal().item()
assert d.unique(["country_code", "period_start", "native_id"]).height == d.height
assert d.unique(["country_code", "period_start", "rank"]).height == d.height
assert d["rank"].min() == 1
cal = d.group_by("period_start", "country_code").len()
print(
    cal.with_columns(y=p.col("period_start").dt.year())
    .group_by("y")
    .agg(p.col("period_start").n_unique(), p.len())
    .sort("y")
)
print(cal["len"].min(), cal["len"].max(), d.height)
common = (
    cal.filter(p.col("len") >= 20)
    .group_by("period_start")
    .len()
    .filter(p.col("len") == 24)["period_start"]
)
print(len(common), common.dt.year().value_counts())
L = (
    p.read_parquet("research/article/chart-exposure/classified-track-market-year.parquet")
    .select("chart_track_id", "romantic_affection", "heartbreak")
    .unique()
)
res = []
ms = []
for sample, D in [
    ("observed", d),
    ("top20", d.filter((p.col("rank") <= 20) & p.col("period_start").is_in(common.implode()))),
]:
    if sample == "top20":
        assert D.height == len(common) * 24 * 20
    t = (
        D.with_columns(year=p.col("period_start").dt.year())
        .group_by("country_code", "year", "native_id")
        .agg(p.col("metric_value").sum())
        .join(L, left_on="native_id", right_on="chart_track_id", how="left", validate="m:1")
        .to_pandas()
    )
    print(sample, t.native_id.nunique(), len(t))
    for y, g in t.groupby("year"):
        dist = {}
        themes = {}
        for c, a in g.groupby("country_code"):
            w = a.set_index("native_id").metric_value
            dist[c] = w / w.sum()
            b = a.dropna()
            joint = b[(b.romantic_affection >= 2) & (b.heartbreak >= 2)]
            themes[c] = joint.set_index("native_id").metric_value / b.metric_value.sum()
            ms.append(
                [
                    sample,
                    y,
                    c,
                    len(a),
                    b.metric_value.sum() / w.sum(),
                    joint.metric_value.sum() / b.metric_value.sum(),
                    joint.metric_value.sum() / w.sum(),
                ]
            )
        for l, r in itertools.combinations(markets, 2):
            x, z = dist[l], dist[r]
            i = x.index.intersection(z.index)
            assert len(x) >= 100 and len(z) >= 100
            shared = sum(themes[k].reindex(i, fill_value=0).sum() for k in (l, r)) / 2
            exclusive = (themes[l].sum() + themes[r].sum()) / 2 - shared
            res.append(
                [
                    sample,
                    y,
                    l,
                    r,
                    np.minimum(x[i], z[i]).sum(),
                    len(i) / len(x.index.union(z.index)),
                    len(set(x.nlargest(100).index) & set(z.nlargest(100).index)),
                    shared,
                    exclusive,
                ]
            )
R = pd.DataFrame(res, columns="sample year a b overlap jaccard top100 shared exclusive".split())
M = pd.DataFrame(
    ms, columns="sample year market ids coverage joint_classified joint_all_lower".split()
)
for f, n in [(R, "pairs"), (M, "markets")]:
    f.to_csv("artigo/historical/vista-evs-drafts/europe-24/" + n + ".csv", index=False)
    print(f.groupby(["sample", "year"]).mean(numeric_only=True))
    for s, g in f.groupby("sample"):
        h = g.set_index(list(g.columns[2 : 4 if n == "pairs" else 3])).select_dtypes("number")
        diff = h[h.year == 2021] - h[h.year == 2017]
        print(s, (diff > 0).sum())
for (sample, y), a in R.groupby(["sample", "year"]):
    b = M[(M["sample"] == sample) & (M.year == y)].set_index("market")
    assert len(a) == 276 and len(b) == 24
    assert np.isclose((a.shared + a.exclusive).mean(), b.joint_classified.mean())
    gap = abs(b.loc[a.a, "joint_classified"].values - b.loc[a.b, "joint_classified"].values)
    print(sample, y, "mean absolute gap", gap.mean())

