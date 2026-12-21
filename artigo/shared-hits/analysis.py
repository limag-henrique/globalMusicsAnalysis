"""Reanalysis. Pairing adapted from musical-pornography/prepare.py."""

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


from scipy.stats import spearmanr
from itertools import combinations

out = o / "tables"
out.mkdir(exist_ok=True)
v = o.parent / "vista-evs-research"


def save(name, x):
    x.to_csv(out / (name + ".csv"), index=False, float_format="%.10g")


dims = (
    "explicitness objectification casual_sex infidelity misogyny sexual_agency reciprocity".split()
)


def flags(x):
    b = x[dims].ge(2)
    low = x[dims[:2]].min(axis=1)
    return b.assign(joint=low >= 2, any_joint=low >= 1, central=low >= 3)


def audit(x):
    f = flags(x)
    k = x.lyrics_hash
    by = f.groupby(k)
    return dict(
        n=len(x),
        texts=k.nunique(),
        conflicts=int(by.joint.nunique().gt(1).sum()),
        varying=int(x[topics].groupby(k).nunique().gt(1).any(axis=1).sum()),
        minimum=int(by.joint.min().sum()),
        maximum=int(by.joint.max().sum()),
        text_joint=int(flags(x.sort_index().drop_duplicates("lyrics_hash")).joint.sum()),
        uniform=int(x[topics].nunique(axis=1).eq(1).sum()),
        **f.sum().astype(int).to_dict(),
    )


def groups(x, label):
    f = flags(x)
    g = f.groupby(f.explicitness.astype(int) + 2 * f.objectification).sum()
    return g.assign(
        n=g.explicitness * 0 + f.groupby(f.explicitness.astype(int) + 2 * f.objectification).size(),
        scope=label,
        cell=g.index,
    )


assert L.index.is_unique and L[topics].isin(range(4)).all().all() and L.lyrics_hash.notna().all()
atlasfile = (
    root
    / "data/derived/research_quality/country-all-history-20261011-022524/unique-chart-track-market-year-source.parquet"
)
rank = pd.read_csv(o.parent / "ranking-global/mercados.csv").query("year==0").set_index("market")
geo = (
    pd.read_parquet(atlasfile)
    .query("origin_platform=='SPOTIFY' and market_code in @rank.index")
    .rename(columns={"market_code": "market", "chart_track_id": "id"})
)


def coverage(x, keys):
    a = x.drop_duplicates(keys + ["id"]).copy()
    a["rated"] = a.id.isin(L.index)
    z = a.groupby(keys).rated.agg(["size", "sum"]).reset_index()
    z["coverage"] = z["sum"] / z["size"]
    return z


src = coverage(geo, ["provider", "chart_family", "market", "year"])
vol = []
for db, provider in [("mgd", "MGD"), ("kaggle_spotify", "KAGGLE_DHRUVILDAVE")]:
    c = pl.col
    obs = pl.scan_parquet(root / f"data/normalized/{db}_observations.parquet")
    if db != "mgd":
        names = pd.read_csv(v / "geography.csv")
        mapping = dict(zip(names.name.str.upper(), names.market))
        mapping.update(
            dict(
                zip(
                    "BOLIVIA|SOUTH KOREA|URUGUAY|TURKEY|TAIWAN|ANDORRA|VIETNAM|RUSSIA|CZECH REPUBLIC".split(
                        "|"
                    ),
                    "BO KR UY TR TW AD VN RU CZ".split(),
                )
            )
        )
        obs = obs.filter(c("chart_name") == "top200").with_columns(
            c("country_code").replace(mapping)
        )
    obs = obs.filter(c("country_code") != "GLOBAL")
    daily = obs.select(
        c("country_code").alias("market"),
        c("period_start").alias("date"),
        c("native_id").str.split("/").list.last().alias("id"),
        "rank",
        "metric_value",
    ).unique()
    totals = (
        daily.with_columns(year=c("date").dt.year())
        .group_by("market", "year")
        .agg(
            pl.len().alias("positions"),
            c("date").n_unique().alias("days"),
            c("metric_value").sum().alias("streams"),
            c("metric_value").filter(c("id").is_in(L.index.tolist())).sum().alias("rated_streams"),
        )
        .collect()
        .to_pandas()
    )
    vol.append(totals.assign(provider=provider, chart_family="TOP_200"))
src = src.merge(pd.concat(vol), how="left", validate="1:1")
src["volume"] = src.rated_streams / src.streams
save("sources", src)
ga = geo.drop_duplicates(["market", "id"])[["market", "id"]]
A = L.loc[L.index.intersection(ga.id)]
j = ga.join(flags(A), on="id", how="inner", validate="m:1")
ag = j.groupby("market")
w = ag.sum(numeric_only=True).assign(rated=ag.size(), total=ga.groupby("market").size())
for t in flags(A):
    w[t + "_rank"] = (w[t] / w.rated).rank(method="min", ascending=False)
w["text_rate"] = (
    j.assign(key=j.id.map(A.lyrics_hash))
    .sort_values("id")
    .drop_duplicates(["market", "key"])
    .groupby("market")
    .joint.mean()
)
w["lower"] = w.joint / w.total
w["upper"] = w.lower + 1 - w.rated / w.total
for a, b in zip(
    ["rated", "total", "joint", "joint_rank"], ["rated", "total", "dual", "rank_dual_pct"]
):
    assert w[a].eq(rank[b]).all()
save("atlas", w.reset_index())
m = pd.read_csv(v / "markets.csv").query("2019<=year<=2021")


def panel(c):
    a = m.query("dates>=350 and rated>=300 and coverage>=@c")
    return a.groupby("market").size().loc[lambda s: s == 3].index


world = panel(0.5)
eu = world.intersection(m.query("continent=='Europe'").market)
assert set(eu) == set(pd.read_table(v / "europe-atlas.tsv").market)
strict = eu.intersection(panel(0.7))
d = pd.read_parquet(v / "recordings.parquet", filters=[("year", ">=", 2019), ("year", "<=", 2021)])
assert not d.duplicated(["market", "year", "id"]).any() and d.streams.gt(0).all()
assert d.explicitness.notna().eq(d.id.isin(L.index)).all()
D = d.dropna(subset=["explicitness"]).copy()
assert np.array_equal(D[topics].values, L.loc[D.id, topics].values)
D["key"] = D.id.map(L.lyrics_hash)
f = flags(L)
a = d[d.market.isin(eu)]
E = D[D.market.isin(eu)]
U = L.loc[L.index.intersection(E.id)]
assert (len(a), a.id.nunique(), len(E), len(U)) == (133155, 50359, 98927, 38579)
save(
    "groups",
    pd.concat(
        [
            groups(U, "Europe"),
            groups(A, "Atlas"),
            groups(L.loc[L.index.intersection(D[D.market.isin(world)].id)], "MGD55"),
        ]
    ),
)
summary = dict(
    Europe=audit(U),
    Atlas=audit(A),
    atlas_ids=ga.id.nunique(),
    ids=a.id.nunique(),
    rows=len(a),
    rated=len(E),
    streams=int(a.streams.sum()),
    rated_streams=int(E.streams.sum()),
    world=list(world),
    strict=list(strict),
    matched=len(idx),
    matched_europe=len(idx.intersection(U.index)),
    matched_atlas=len(idx.intersection(A.index)),
    qwen=audit(Q),
    paired=audit(Q.loc[idx]),
)
print("European panel", summary["Europe"])
assert summary["paired"]["texts"] == len(idx) == 98
(out / "summary.json").write_text(json.dumps(summary, indent=2))


def ratio(a, b):
    return a / b if b else np.nan


rows = []
for (market, y), g in d.groupby(["market", "year"]):
    h = g[g.id.isin(L.index)].sort_values("id").set_index("id")
    r = f.loc[h.index]
    text = r.loc[~L.loc[h.index, "lyrics_hash"].duplicated()]
    n, s = len(h), h.streams.sum()
    for t in r:
        k = r[t].sum()
        p = h.streams[r[t]].sum()
        rows.append(
            [
                market,
                y,
                market in world,
                market in eu,
                market in strict,
                t,
                len(g),
                n,
                g.streams.sum(),
                s,
                len(text),
                text[t].sum(),
                k,
                p,
                ratio(k, n),
                ratio(p, s),
                n / len(g),
                s / g.streams.sum(),
                k / len(g),
                1 - (n - k) / len(g),
                p / g.streams.sum(),
                1 - (s - p) / g.streams.sum(),
            ]
        )
markets = pd.DataFrame(
    rows,
    columns="market year balanced Europe strict profile total rated streams rated_streams texts text_hits hits hit_streams rate weight coverage volume lower upper slow shigh".split(),
)
assert markets.loc[:, "rate":].stack().between(0, 1).all()
check = markets.query("profile=='joint'").merge(vol[0], on=["market", "year"], validate="1:1")
assert len(check) == len(m)
for field in ("streams", "rated_streams"):
    assert check[field + "_x"].eq(check[field + "_y"]).all()
for t in ["rate", "weight", "coverage", "text_rate"]:
    markets["text_rate"] = markets.text_hits / markets.texts
    markets[t + "_rank55"] = (
        markets[t]
        .where(markets.balanced)
        .groupby([markets.year, markets.profile])
        .rank(method="min", ascending=False)
    )
save("markets", markets)


metrics = []
for sample, ids in [
    ("all", idx),
    (
        "variable",
        idx[(Q.loc[idx, topics].nunique(axis=1) > 1) & (L.loc[idx, topics].nunique(axis=1) > 1)],
    ),
]:
    for t in dims + ["joint"]:
        u, b = [
            (flags(x.loc[ids]).joint if t == "joint" else x.loc[ids, t]).astype(int).to_numpy()
            for x in (L, Q)
        ]
        cut = 1 if t == "joint" else 2
        mat = np.zeros((2 * cut, 2 * cut), int)
        np.add.at(mat, (u, b), 1)
        a1, c1, c2, a2 = np.bincount(2 * (u >= cut) + (b >= cut), minlength=4)
        dist = np.abs(np.subtract.outer(np.arange(len(mat)), np.arange(len(mat))))
        kappa = 1 - ratio(
            (mat * dist).sum() * len(u), (np.outer(mat.sum(1), mat.sum(0)) * dist).sum()
        )
        metrics.append(
            [
                sample,
                t,
                len(u),
                a2,
                c2,
                c1,
                a1,
                ratio(2 * a2, 2 * a2 + c1 + c2),
                ratio(2 * a1, 2 * a1 + c1 + c2),
                np.mean(u == b),
                (u - b).mean(),
                (u - b).std(ddof=1),
                abs(u - b).mean(),
                spearmanr(u, b).statistic,
                kappa,
                json.dumps(mat.tolist()),
            ]
        )
save(
    "agreement",
    pd.DataFrame(
        metrics,
        columns="sample topic n yes Gemini_only Qwen_only no positive negative exact bias sd mae rho linear_kappa matrix".split(),
    ),
)
sub = f.copy()
sub.loc[idx] = flags(Q.loc[idx])
rng = np.random.default_rng(20261220)
pairs = []
results = []
examples = []
bench = []


def circulate(label, z, remove=0):
    keep = np.ones(len(X), bool)
    leaders = np.flatnonzero(z)
    leaders = leaders[np.argsort(-tot[leaders], kind="stable")]
    mass = tot[leaders].sum()
    if remove:
        count = 10 if remove == 10 else np.searchsorted(tot[leaders].cumsum(), mass * remove) + 1
        keep[leaders[:count]] = False
    markets = strict if label == "strict" else eu
    mask = X.columns.isin(markets)
    Y = X.values[:, mask]
    active = keep & (Y.sum(1) > 0)
    rated = (Y > 0) & active[:, None]
    cat = Y * (active & z)[:, None]
    shares = cat / np.where(cat.sum(0) > 0, cat.sum(0), np.nan)
    top = np.zeros(len(X), bool)
    top[leaders[:10]] = True
    present = cat > 0
    N = rated.sum(0)
    K = present.sum(0)
    weights = cat.sum(0) / Y[active].sum(0)
    record = []
    names = X.columns[mask]
    for i, j in combinations(range(len(names)), 2):
        common = rated[:, i] & rated[:, j]
        n = common.sum()
        hit = (present[:, i] & present[:, j]).sum()
        union = K[i] + K[j] - hit
        ov = np.minimum(shares[:, i], shares[:, j])
        vals = [
            n,
            hit,
            union,
            ratio(hit, union),
            ov.sum(),
            ov[top].sum(),
            K[i] / N[i],
            K[j] / N[j],
            ratio(K[i] - hit, N[i] - n),
            ratio(K[j] - hit, N[j] - n),
        ]
        pairs.append([year, label, remove, names[i], names[j], *vals])
        record.append(vals)
    R = np.array(record)
    results.append(
        [
            year,
            label,
            remove,
            len(record),
            np.isfinite(R[:, 4]).sum(),
            (~keep).sum(),
            1 - tot[keep & z].sum() / mass,
            active.sum(),
            (z & active).sum(),
            (weights > K / N).sum(),
            np.mean(K / N),
            weights.mean(),
            *np.nanmean(R[:, 1:6], axis=0),
            np.nanmean(abs(R[:, 6] - R[:, 7])),
            np.nanmean(abs(R[:, 8] - R[:, 9])),
        ]
    )


for year, g in E.groupby("year"):
    X = g.pivot(index="id", columns="market", values="streams").fillna(0).sort_index()
    tot = X.sum(axis=1).values
    reach = (X > 0).sum(axis=1).values
    joint = f.loc[X.index, "joint"].values
    for t in f:
        circulate(t, f.loc[X.index, t].values)
    for t, z in [
        ("strict", joint),
        ("substitution", sub.loc[X.index, "joint"].values),
        ("any_joint", f.loc[X.index, "any_joint"].values),
        ("central", f.loc[X.index, "central"].values),
        ("joint", joint),
    ]:
        if t in ["strict", "substitution"]:
            circulate(t, z)
        for remove in [10, 0.1, 0.2, 0.3] if t == "joint" else [10]:
            circulate(t, z, remove)
    for control, k in [("size", np.ones(len(X))), ("reach", reach)]:
        sim = np.zeros((5000, joint.sum()), int)
        start = 0
        for b in np.unique(k[joint]):
            pool = np.flatnonzero(k == b)
            n = (joint & (k == b)).sum()
            sim[:, start : start + n] = [
                rng.choice(pool, n, replace=False) for _ in range(len(sim))
            ]
            start += n
        assert start == joint.sum()
        plays = tot[sim]
        null = np.partition(plays, -10)[:, -10:].sum(1) / plays.sum(1)
        component = []
        for block in np.array_split(sim, 100):
            block = np.sort(block, axis=1)
            cat = X.values[block]
            norm = cat / cat.sum(1, keepdims=True)
            # Sorted market shares contribute once per larger partner.
            contrib = np.sort(norm, axis=2) @ np.arange(23, -1, -1) / 276
            topidx = np.argsort(-tot[block], kind="stable")[:, :10]
            component.extend(np.take_along_axis(contrib, topidx, axis=1).sum(1))
        bench.append(
            [
                year,
                control,
                np.sort(tot[joint])[-10:].sum() / tot[joint].sum(),
                *np.quantile(null, [0.025, 0.5, 0.975]),
                *np.quantile(component, [0.025, 0.5, 0.975]),
            ]
        )
    info = (
        g.drop_duplicates("id")
        .set_index("id")
        .loc[X.index, ["track_title", "artist", *dims]]
        .assign(
            streams=tot,
            reach=reach,
            year=year,
            share=tot / tot.sum(),
            joint=joint,
            matched=X.index.isin(idx),
            q_joint=flags(Q.loc[idx]).joint.reindex(X.index),
        )
    )
    examples.append(info.sort_values("streams", ascending=False, kind="stable"))
save(
    "pairs",
    pd.DataFrame(
        pairs,
        columns="year profile removal left right common shared union jaccard overlap top_component p_left p_right exclusive_left exclusive_right".split(),
    ),
)
res = pd.DataFrame(
    results,
    columns="year profile removal pairs defined removed fraction n hits amplified rate weight shared union jaccard overlap top_component gap exclusive_gap".split(),
)
save("circulation", res)
null = pd.DataFrame(
    bench,
    columns="year control observed low median high component_low component_median component_high".split(),
)
save("benchmark", null)
x = (
    pd.concat(examples)
    .reset_index()
    .sort_values(["streams", "id", "year"], ascending=[False, True, True])
)
save("leaders", x[x.joint].groupby("year").head(10))
chosen = []
for rule, n in [
    ("joint", 4),
    ("matched and joint!=q_joint", 1),
    ("matched and joint==q_joint", 1),
    ("explicitness>=2 and objectification<2 and sexual_agency>=2", 1),
    ("objectification>=2 and explicitness<2", 1),
    ("casual_sex>=2 and explicitness<2 and objectification<2", 1),
    ("joint and reach<=3", 1),
]:
    chosen += (
        x[~x.id.isin(chosen)].query(rule, engine="python").id.drop_duplicates().head(n).tolist()
    )
save("songs", x[x.id.isin(chosen)].drop_duplicates("id"))
print(res.query("profile=='joint'").round(4).to_string(index=False))


reviews = pd.read_table(v / "all-reviews.tsv").query("current").drop_duplicates(["reader", "item"])
save(
    "historical",
    reviews.groupby(["model", "identity", "exposed"]).size().reset_index(name="reviews"),
)
print("Current reviews and items", len(reviews), reviews["item"].nunique())
assert len(reviews) == 118
# Preserve only aggregate provenance for the matched model runs.
profiles = scores.to_pandas().merge(
    q.loc[idx].rename_axis("spotify_id").reset_index(),
    on=["spotify_id", "scope", "text_sha256", "scores_json"],
)
save(
    "model_provenance",
    profiles.groupby(["model", "profile_or_model_hash", "scope"])
    .spotify_id.nunique()
    .reset_index(name="ids"),
)
save(
    "sensitivity",
    pd.DataFrame(
        [
            dict(year=y, profile=t, n=len(both), before=both[0].mean(), after=both[10].mean())
            for (y, t), g in pd.read_csv(out / "pairs.csv")
            .query("removal in [0,10]")
            .groupby(["year", "profile"])
            if g.removal.nunique() == 2
            for both in [
                g.pivot(index=["left", "right"], columns="removal", values="overlap").dropna()
            ]
        ]
    ),
)


influence = []
for year, frame in E.groupby("year"):
    year_leaders = x[(x.year == year) & x.joint].head(10).id
    for market, items in frame.groupby("market"):
        for removal in (False, True):
            h = items.loc[~items.id.isin(year_leaders)] if removal else items
            z = f.loc[h.id, "joint"].to_numpy()
            influence.append(
                dict(
                    year=year,
                    market=market,
                    removed=removal,
                    n=len(h),
                    positive=z.sum(),
                    streams=h.streams.sum(),
                    rate=z.mean(),
                    weight=h.streams[z].sum() / h.streams.sum(),
                )
            )
influence = pd.DataFrame(influence)
for measure in ["rate", "weight"]:
    influence[measure + "_rank"] = influence.groupby(["year", "removed"])[measure].rank(
        method="min", ascending=False
    )
save("influence", influence)
assert influence.query("removed").groupby("year").apply(
    lambda g: (g.weight > g.rate).sum(), include_groups=False
).tolist() == [3, 4, 4]
