"""Local checks with existing chart data and restricted, historical review exports."""

import json, sys
from pathlib import Path
from itertools import combinations
import pandas as pd
import numpy as np
import polars as pl

here = Path(__file__).resolve().parent
root = here.parents[2]
vista = here.parents[1] / "vista-evs-research"
panel = pd.read_csv(vista / "europe-geo.csv").market.tolist()
ratings = pd.read_parquet(
    root / "research/article/analysis-final/native-id-annotations.parquet"
).set_index("chart_track_id")
records = pd.read_parquet(
    vista / "recordings.parquet",
    columns=["year", "id", "market", "streams"],
    filters=[("market", "in", panel), ("year", ">=", 2019), ("year", "<=", 2021)],
)
assert len(records) == 133155
rated = records.id.isin(ratings.index)
records["rated"] = rated
if len(sys.argv) > 1:
    audits = []
    source = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8-sig"))["evaluations"]
    assert len(source) == 78
    for r in source:
        e = r["review"]
        ai = r["comparison"]["ai"]
        v = r["comparison"]["provenance"]
        sel = ratings.loc[r["recording"]["id"]]
        assert sel.lyrics_hash == e["lyricsHash"] == r["recording"]["lyricsHash"]
        assert (v["model_id"], v["taxonomy_version"], v["prompt_version"]) == (
            "gemini-3.8-flash",
            "lyrics-classification-v1",
            "lyrics-classification-prompt-v2",
        )
        assert len(ai) == 26 and all(sel[k] == s for k, s in ai.items())

        def flag(x):
            return min(x["explicitness"], x["objectification"]) >= 2

        audits.append(
            [
                e["lyricsHash"],
                e["aiExposed"],
                e.get("identityVerdict") == "confirmed",
                flag(e["scores"]),
                flag(ai),
            ]
        )
    reviews = pd.DataFrame(audits, columns="hash exposed confirmed human gemini".split())
    results = []
    for name, g in [
        ("all", reviews),
        ("no_exposure", reviews.query("not exposed")),
        ("confirmed_no_exposure", reviews.query("confirmed and not exposed")),
    ]:
        results.append(
            [
                name,
                len(g),
                g["hash"].nunique(),
                g.exposed.sum(),
                g.human.sum(),
                g.gemini.sum(),
                (g.human & g.gemini).sum(),
                (g.gemini & ~g.human).sum(),
                (~g.gemini & ~g.human).sum(),
            ]
        )
    summary = pd.DataFrame(
        results,
        columns="sample readings texts exposed reader_positive model_positive both_positive model_only both_negative".split(),
    )
    print(summary.to_string(index=False), flush=True)
    summary.to_csv(here / "readings.csv", index=False)


def overlap(x):
    assert (x.sum() > 0).all()
    s = x.div(x.sum()).values
    return np.sum(np.sort(s, axis=1) * np.arange(s.shape[1] - 1, -1, -1), axis=1) / (
        s.shape[1] * (s.shape[1] - 1) / 2
    )


joint = ratings.index[ratings[["explicitness", "objectification"]].min(axis=1) >= 2]
out = []
for y, g in records.groupby("year"):
    x = g.pivot(index="id", columns="market", values="streams").fillna(0)
    assert x.shape[1] == 24
    only = x.loc[x.index.isin(ratings.index)]
    missing = x.loc[~x.index.isin(ratings.index)]

    def localshare(t):
        return t.loc[t.gt(0).sum(axis=1) == 1].values.sum() / t.values.sum()

    out.append(
        [
            y,
            overlap(x).sum(),
            overlap(only).sum(),
            overlap(missing).sum(),
            localshare(only),
            localshare(missing),
        ]
    )
result = pd.DataFrame(
    out,
    columns="year all_overlap rated_overlap unrated_overlap rated_one_market_share unrated_one_market_share".split(),
)
print(result.to_string(index=False), flush=True)
result.to_csv(here / "coverage-check.csv", index=False)
c = pl.col
raw = (
    pl.scan_parquet(root / "data/normalized/mgd_observations.parquet")
    .filter(c("country_code").is_in(panel), c("period_start").dt.year().is_between(2019, 2021))
    .select("country_code", "native_id", "period_start", "rank", "metric_value")
    .unique()
    .with_columns(year=c("period_start").dt.year(), month=c("period_start").dt.month())
    .group_by("year", "month", "country_code", "native_id")
    .agg(c("metric_value").sum())
    .collect()
    .to_pandas()
    .rename(columns={"country_code": "market", "native_id": "id", "metric_value": "streams"})
)
keys = ["year", "market", "id"]
assert (
    raw.groupby(keys)
    .streams.sum()
    .sort_index()
    .equals(records.set_index(keys).streams.sort_index().astype("int64"))
)
raw = raw[raw.id.isin(ratings.index)]
season = []
for y, g in raw.groupby("year"):
    for start, end in [(1, 2), (3, 5), (6, 8), (9, 12)] + [(i, i) for i in range(1, 13)]:
        x = g[g.month.between(start, end)].pivot_table(
            index="id", columns="market", values="streams", aggfunc="sum", fill_value=0
        )
        assert x.shape[1] == 24
        keep = x.index.isin(joint)
        common = overlap(x)
        cat = x.loc[keep]
        top = cat.sum(axis=1).sort_values(ascending=False, kind="stable").index[:10]
        mass = overlap(cat)
        season.append(
            [
                y,
                start,
                end,
                common.sum(),
                common[keep].sum() / common.sum(),
                mass.sum(),
                mass[cat.index.isin(top)].sum() / mass.sum(),
            ]
        )
summary = pd.DataFrame(
    season,
    columns="year from_month to_month rated_overlap category_fraction category_overlap leaders_fraction".split(),
)
summary[summary.from_month == summary.to_month].to_csv(here / "monthly.csv", index=False)
summary = summary[summary.from_month != summary.to_month]
summary.to_csv(here / "periods.csv", index=False)
# Distinguish whole-chart profiles from conditional rates within the joint category.
dims = ["sexual_agency", "misogyny"]
esro = records[records.year.eq(2020) & records.market.isin(["ES", "RO"]) & records.rated].join(
    ratings[dims], on="id", validate="m:1"
)
profile = []
for country, h in esro.groupby("market"):
    for scope, sub in [("rated", h), ("joint", h[h.id.isin(joint)])]:
        profile.append([country, scope, len(sub), *sub[dims].ge(2).sum().tolist()])
pd.DataFrame(profile, columns=["market", "scope", "n", *dims]).to_csv(
    here / "profiles-check.csv", index=False
)
m = pd.read_csv(vista / "markets.csv")
m[m.market.isin(panel)].groupby("year").dates.agg(["size", "min", "max"]).to_csv(
    here / "window.csv"
)
if len(sys.argv) > 1:
    dates = [r["comparison"]["provenance"].get("classified_at") for r in source]
    dated = [x[:10] for x in dates if x]
    manifest = json.loads((root / "research/article/analysis-final/manifest.json").read_text())
    (here / "dates.json").write_text(
        json.dumps(
            dict(
                snapshot=manifest["database_snapshot_utc"],
                reviews=len(source),
                dated_reviews=len(dated),
                first=min(dated),
                last=max(dated),
                model=manifest["model"],
            ),
            indent=2,
        )
    )

# Sensitivity comparisons use a newly ranked catalogue for each rule.
year = records[records.year.eq(2020) & records.rated]
x = year.pivot(index="id", columns="market", values="streams").fillna(0)
level = ratings.loc[x.index, ["explicitness", "objectification"]].min(axis=1)
coverage = x.sum() / records[records.year.eq(2020)].groupby("market").streams.sum()
summary = []
for threshold, rule in [
    (1, "Incidental"),
    (2, "Substantial"),
    (3, "Central"),
    (2, "Coverage"),
    (2, "Equal markets"),
]:
    h = x.loc[level >= threshold]
    if rule == "Coverage":
        h = h.loc[:, coverage >= 0.7]
    order = (h / h.sum()).mean(axis=1) if rule == "Equal markets" else h.sum(axis=1)
    top = order.sort_values(ascending=False, kind="stable").index[:10]
    residual = h.drop(index=top)
    good = residual.columns[residual.sum() > 0]
    summary.append(
        [
            rule,
            len(good) * (len(good) - 1) // 2,
            overlap(h[good]).sum(),
            overlap(residual[good]).sum(),
        ]
    )
pd.DataFrame(summary, columns=["rule", "pairs", "before", "after"]).to_csv(
    here / "sensitivity.csv", index=False
)
