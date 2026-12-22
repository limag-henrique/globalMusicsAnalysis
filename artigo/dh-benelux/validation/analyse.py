"""Exploratory reanalysis. All inputs are local. Only aggregates leave memory."""

import hashlib
import json
import sys
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd
import polars as pl

here = Path(__file__).resolve().parent
root = here.parents[2]
out = here.parent / "evidence"
out.mkdir(exist_ok=True)
v = root / "artigo/vista-evs-research"
sh = root / "artigo/shared-hits/tables"
src = root / "research/article/analysis-final/native-id-annotations.parquet"
atlas = (
    root
    / "data/derived/research_quality/country-all-history-20261011-022524"
    / "unique-chart-track-market-year-source.parquet"
)
mgd = root / "data/normalized/mgd_observations.parquet"
inputs = [
    v / "markets.csv",
    v / "recordings.parquet",
    v / "all-reviews.tsv",
    v / "prompt.txt",
    v / "contract.txt",
    src,
    mgd,
    atlas,
    root / "artigo/ranking-global/mercados.csv",
    sh / "agreement.csv",
    sh / "summary.json",
    sh / "groups.csv",
    sh / "model_provenance.csv",
    sh / "sources.csv",
]


def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def save(name, rows):
    pd.DataFrame(rows).to_csv(out / (name + ".csv"), index=False, float_format="%.9f")


def dump(name, obj):
    (out / (name + ".json")).write_text(
        json.dumps(obj, ensure_ascii=False, indent=2, default=int) + "\n", encoding="utf8"
    )


manifest = {p.relative_to(root).as_posix(): sha(p) for p in inputs}
old = json.loads((sh.parent / "manifest.json").read_text(encoding="utf8"))["sha256"]
for k, digest in manifest.items():
    if k.replace("/", "\\") in old:
        assert digest == old[k.replace("/", "\\")], k
dump(
    "inputs",
    dict(
        sha256=manifest,
        python=sys.version,
        pandas=pd.__version__,
        polars=pl.__version__,
        numpy=np.__version__,
    ),
)
summary = json.loads((sh / "summary.json").read_text())
m = pd.read_csv(v / "markets.csv").query("2019<=year<=2021")
assert not m.duplicated(["market", "year"]).any()


def panel(cut):
    counts = m.query("dates>=350 and rated>=300 and coverage>=@cut").groupby("market").size()
    return counts[counts == 3].index.tolist()


world = panel(0.5)
assert set(world) == set(summary["world"]) and len(world) == 55
m = m[m.market.isin(world)].copy()
assert np.allclose(m.coverage, m.rated / m.ids)
labels = pd.read_parquet(src).set_index("chart_track_id")
topics = labels.loc[:, "explicitness":].columns.tolist()
assert len(topics) == 26 and labels.index.is_unique and labels[topics].isin(range(4)).all().all()
d = pd.read_parquet(v / "recordings.parquet").query("market in @world and 2019<=year<=2021")
idx = ["market", "year", "id"]
assert not d.duplicated(idx).any() and d.streams.gt(0).all()
assert d[topics].notna().all(axis=1).eq(d.id.isin(labels.index)).all()
a = d[d.id.isin(labels.index)].copy()
assert np.array_equal(a[topics].values, labels.loc[a.id, topics].values)
u = a.drop_duplicates("id").set_index("id").copy()
u["streams"] = a.groupby("id").streams.sum()
u["reach"] = a.groupby("id").market.nunique()
u["key"] = labels.lyrics_hash.reindex(u.index)
assert u.key.notna().all()
print("Verified all label vectors", len(u), flush=True)
# Re-aggregate the daily data, independently of the reusable annual table.
c = pl.col
daily = (
    pl.scan_parquet(mgd)
    .filter(
        c("country_code").is_in(world),
        c("period_start").dt.year().is_between(2019, 2021),
        c("chart_name") == "Top 200",
        c("origin_platform") == "SPOTIFY",
        c("metric_type") == "STREAMS",
    )
    .select(
        c("country_code").alias("market"),
        c("period_start").alias("date"),
        c("native_id").str.split("/").list.last().alias("id"),
        "rank",
        c("metric_value").alias("streams"),
    )
    .unique()
    .with_columns(c("date").dt.year().alias("year"))
    .collect()
)
x = (
    daily.group_by(idx)
    .agg(c("streams").sum(), c("date").n_unique().alias("days"), c("rank").min().alias("best"))
    .to_pandas()
)


def annual(z):
    return z.set_index(idx)[["streams", "days", "best"]].sort_index()


pd.testing.assert_frame_equal(annual(d), annual(x), check_dtype=False)
days = daily.group_by("market", "year").agg(c("date").n_unique().alias("dates")).to_pandas()
assert m.merge(days, on=["market", "year"], suffixes=("", "_raw")).eval("dates==dates_raw").all()
nrows = daily.height
del daily
p = pd.read_csv(sh / "sources.csv").query(
    "provider=='MGD' and chart_family=='TOP_200' and market in @world and 2019<=year<=2021"
)
for z, t, name in [(d, "streams", "ids"), (a, "rated_streams", "rated")]:
    total = z.groupby(idx[:2]).streams.sum()
    # This older atlas-indexed CSV omits Hong Kong and serialises to ten significant digits.
    # Exact validation above covers all rows including HK against the primary daily parquet.
    old_totals = p.set_index(idx[:2])[t]
    assert set(total.index) - set(old_totals.index) == {("HK", y) for y in range(2019, 2022)}
    assert (
        total.reindex(old_totals.index).map(lambda x: float(format(x, ".10g"))).eq(old_totals).all()
    )
    assert z.groupby(idx[:2]).size().eq(m.set_index(idx[:2])[name]).all()
print("Daily rows matched", nrows, flush=True)


def measure(z, cut=2):
    C = z.casual_sex.ge(cut)
    E = z.explicitness.ge(cut)
    w = z.streams
    T = int(w.sum())

    def wt(flag):
        return int(w[flag].sum())

    b, cs, es, ne = [wt(mask) for mask in [C & E, C & ~E, ~C & E, ~C & ~E]]
    assert b + cs + es + ne == T
    return dict(
        IDs=len(z),
        streams=T,
        both=b,
        C_only=cs,
        E_only=es,
        neither=ne,
        C_pct=100 * (cs + b) / T,
        E_pct=100 * (es + b) / T,
        gap_pp=100 * (cs - es) / T,
        switched_pct=100 * (cs + es) / T,
        switched_within_union=100 * (cs + es) / (b + cs + es),
        C_ids=int(C.sum()),
        E_ids=int(E.sum()),
        both_ids=int((C & E).sum()),
        switched_ids=int((C ^ E).sum()),
    )


def pooled(z):
    y = z.drop_duplicates("id").set_index("id").copy()
    y["streams"] = z.groupby("id").streams.sum()
    return y


T = int(d.streams.sum())
S = int(u.streams.sum())
stats = measure(u)
C = u.casual_sex.ge(2)
E = u.explicitness.ge(2)
groups = []
for group, flag in [
    ("both", C & E),
    ("C only", C & ~E),
    ("E only", E & ~C),
    ("neither", ~C & ~E),
    ("C", C),
    ("E", E),
    ("union", C | E),
    ("all", C | ~C),
]:
    z = u[flag]
    groups.append(
        dict(
            group=group,
            ids=len(z),
            streams=z.streams.sum(),
            id_pct=100 * len(z) / len(u),
            stream_pct=100 * z.streams.sum() / S,
            **{t: int(z[t].ge(2).sum()) for t in topics},
        )
    )
save("groups", groups)
prior = pd.read_csv(sh / "groups.csv").query("scope=='MGD55'").sum(numeric_only=True)
assert prior.n == len(u) and all(prior[t] == groups[-1][t] for t in set(prior.index) & set(topics))


def geography(by):
    rows = []
    for k, z in d.groupby(by):
        q = pooled(z[z.id.isin(labels.index)])
        tmp = measure(q)
        rows.append(
            {
                by: k,
                "total_ids": z.id.nunique(),
                "all_streams": z.streams.sum(),
                "stream_coverage": 100 * q.streams.sum() / z.streams.sum(),
                **tmp,
            }
        )
    return pd.DataFrame(rows)


markets = geography("market").merge(
    m[["market", "name", "continent"]].drop_duplicates(), validate="1:1"
)
years = geography("year")
save("markets", markets)
save("years", years)
pairs = []
for left, right in combinations(markets.itertuples(), 2):
    dc = left.C_pct - right.C_pct
    de = left.E_pct - right.E_pct
    pairs.append(
        dict(
            first=left.market,
            second=right.market,
            C_difference=dc,
            E_difference=de,
            reversed_order=dc * de < 0,
            min_abs_pp=min(abs(dc), abs(de)),
        )
    )
assert len(pairs) == 1485 and sum(p["reversed_order"] for p in pairs) == 81
save("pairs", pairs)
bn = a[a.market.isin(["BE", "NL"])]
common = bn.groupby("id").market.nunique().eq(2)
assert common.sum() == 1811
rows = []
for k, z in bn.groupby("market"):
    q = pooled(z)
    for label, t in [
        ("full", q),
        ("shared", q[common.reindex(q.index)]),
        ("one of these two markets", q[~common.reindex(q.index)]),
    ]:
        rows.append(
            dict(
                market=k,
                subset=label,
                share_of_rated=100 * t.streams.sum() / q.streams.sum(),
                **measure(t),
            )
        )
save("belgium-netherlands", rows)
save(
    "eligibility",
    m[["market", "year", "dates", "ids", "rated", "coverage"]].sort_values(["market", "year"]),
)
bounds = {}
for k, vv in [
    ("C", stats["both"] + stats["C_only"]),
    ("E", stats["both"] + stats["E_only"]),
    ("switch", stats["C_only"] + stats["E_only"]),
]:
    bounds[k] = [100 * vv / T, 100 * (vv + T - S) / T]
restrict = panel(0.7)
sensitivity = [dict(test=f"cutoff {t}", **measure(u, t)) for t in (1, 2, 3)]
sensitivity += [
    dict(
        test=f"{len(restrict)} markets above coverage floor 0.70",
        **measure(pooled(a[a.market.isin(restrict)])),
    ),
    dict(
        test="ten most streamed rated IDs removed", **measure(u.drop(u.streams.nlargest(10).index))
    ),
    dict(
        test="ten most streamed discordant IDs removed",
        **measure(u.drop(u[C ^ E].streams.nlargest(10).index)),
    ),
]
save("sensitivity", sensitivity)
# Text hashes are a duplication diagnostic, never a substitute for a work identifier.
cells = C.astype(int) * 2 + E.astype(int)
conflict = cells.groupby(u.key).nunique().gt(1)
id_switch = C ^ E
has = id_switch.groupby(u.key)
ids = ["0cOa970mzTWAxKtltpkpLc", "6Im9k8u9iIzKMrmV7BWtlF"]
cases = u.loc[
    ids,
    [
        "track_title",
        "artist",
        "reach",
        "streams",
        "casual_sex",
        "explicitness",
        "sexual_agency",
        "infidelity",
        "romantic_affection",
    ],
].reset_index()
save("cases", cases)
single = (
    (stats["C_only"] - stats["E_only"] - (C.astype(int) - E.astype(int)) * u.streams)
    / (S - u.streams)
    * 100
)
leave = (
    (stats["C_only"] - stats["E_only"] - markets.C_only + markets.E_only)
    / (S - markets.streams)
    * 100
)
save("influence", markets[["market"]].assign(gap_without_market_pp=leave))
rank = pd.read_csv(root / "artigo/ranking-global/mercados.csv").query("year==0").set_index("market")
g = pd.read_parquet(
    atlas, columns=["origin_platform", "market_code", "chart_track_id", "chart_family"]
).query("origin_platform=='SPOTIFY' and market_code in @rank.index")
assert set(g.chart_family) == {"TOP_200", "VIRAL_50"}
assert len(rank) == 68 and g.chart_track_id.nunique() == 222102
assert (
    g[g.chart_track_id.isin(labels.index)]
    .groupby("market_code")
    .chart_track_id.nunique()
    .eq(rank.rated)
    .all()
)
at = labels.loc[labels.index.intersection(g.chart_track_id)]
assert len(at) == summary["Atlas"]["n"]


def catalogue(z):
    C = z.casual_sex.ge(2)
    E = z.explicitness.ge(2)
    return dict(
        ids=len(z),
        C=C.sum(),
        E=E.sum(),
        both=(C & E).sum(),
        switch=(C ^ E).sum(),
        union=(C | E).sum(),
        switch_in_union=100 * (C ^ E).sum() / (C | E).sum(),
        gap_pp=100 * (C.sum() - E.sum()) / len(z),
    )


save(
    "catalogues",
    [
        dict(scope=label, **catalogue(z))
        for label, z in [
            ("55 markets", u),
            ("68 markets", at),
            ("additional atlas IDs", at[~at.index.isin(u.index)]),
        ]
    ],
)
h = pd.read_table(v / "all-reviews.tsv").query(
    "current and model=='Vertex' and identity=='confirmed' and exposed==False "
    "and topic in ['casual_sex','explicitness']"
)
assert len(h) == 26 and h.item.nunique() == 13 and not h.duplicated(["item", "topic"]).any()
codes = [
    (g.casual_sex.ge(2) * 2 + g.explicitness.ge(2)).astype(int)
    for g in [h.pivot(index="item", columns="topic", values=k) for k in ["ai", "human"]]
]
ct = pd.crosstab(codes[0], codes[1]).reindex(index=range(4), columns=range(4), fill_value=0)
ct.index.name = "archive"
save("readers", ct.reset_index())
assert ct.loc[2, 1] == 1
check = pd.read_csv(sh / "agreement.csv").query(
    "sample=='all' and topic in ['casual_sex','explicitness']"
)[["topic", "n", "yes", "Gemini_only", "Qwen_only", "no"]]
assert (check.n == 98).all() and check.set_index("topic").loc["casual_sex"].tolist() == [
    98,
    0,
    0,
    5,
    93,
]
save("models", check)
results = dict(
    panel=stats,
    chart_rows=nrows,
    market_year_ids=len(d),
    rated_rows=len(a),
    all_ids=d.id.nunique(),
    all_streams=T,
    pct_ids=100 * len(u) / d.id.nunique(),
    pct_volume=100 * S / T,
    conditional_bounds_pct=bounds,
    missing_tipping_pp=100 * (stats["C_only"] - stats["E_only"]) / (T - S),
    text_hashes=len(conflict),
    conflicting_hashes=conflict.sum(),
    switch_hash_bounds=[has.all().sum(), has.any().sum()],
    atlas_shared=len(at.index.intersection(u.index)),
    positive_markets=(markets.gap_pp > 0).sum(),
    equal_market=markets[["C_pct", "E_pct", "gap_pp", "switched_pct"]].mean().to_dict(),
    single_id_range=[single.min(), single.max()],
    single_id_reversals=(single < 0).sum(),
    single_market_range=[leave.min(), leave.max()],
    single_market_reversals=(leave < 0).sum(),
    continental_counts=markets.groupby("continent").size().to_dict(),
    strict_markets=restrict,
    example_removed_gap_pp=single.loc[ids].tolist(),
    panel_markets=world,
)
dump("results", results)
print("Checked", stats)
