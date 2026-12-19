import pandas as pd
from pathlib import Path
import ast, subprocess, json, pycountry

o = Path(__file__).resolve().parent
root = o.parents[1]
m = pd.read_csv(o / "markets.csv").drop(
    columns=["day_rate", "drop1", "drop10", "gap"], errors="ignore"
)
valid = m.query("year<=2021 and rated>=300 and coverage>=.5").groupby("market").size()
panel = set(valid[valid == 5].index)
assert len(panel) == 52
for name in ("geography", "markets", "winter"):
    f = pd.read_csv(o / (name + ".csv"))
    f["panel"] = f.market.isin(panel)
    f.to_csv(o / (name + ".csv"), index=False)
g = pd.read_csv(o / "geography.csv")
allcodes = pd.DataFrame(
    [(k.alpha_2, k.name) for k in pycountry.countries], columns=["market", "territory"]
)
allcodes.merge(g.drop(columns="name"), how="left", on="market").fillna("Unavailable").to_csv(
    o / "world.csv", index=False
)
t = pd.read_parquet(o / "recordings.parquet")
m = pd.read_csv(o / "markets.csv").drop(
    columns=["day_rate", "drop1", "drop10", "gap"], errors="ignore"
)
keys = ["market", "year"]
r = t.dropna(subset=["both"]).copy()
r["both"] = r.both.astype(int)
r = r.sort_values(["streams", "id"], ascending=[False, True])
r["count"] = r.groupby(keys).both.cumsum()
r["hit_streams"] = r.both * r.streams
r["hit_days"] = r.both * r.days
for k in (1, 10):
    a = r[~((r.both == 1) & (r["count"] <= k))].groupby(keys)[["streams", "hit_streams"]].sum()
    m = m.merge((a.hit_streams / a.streams).rename("drop" + str(k)), on=keys, how="left")
a = r.groupby(keys)[["days", "hit_days"]].sum()
m = m.merge((a.hit_days / a.days).rename("day_rate"), on=keys, how="left")
m["gap"] = m.volume - m.rate
f = m.query("panel and year<=2021")
regions = {
    "North": f[f.region == "Northern Europe"],
    "Other": f[f.region != "Northern Europe"],
    "Other Europe": f[(f.continent == "Europe") & (f.region != "Northern Europe")],
    "Nordic": f[f.nordic],
    **dict(tuple(f.groupby("continent"))),
}
cols = [
    "rate",
    "day_rate",
    "volume",
    "gap",
    "coverage",
    "drop1",
    "drop10",
    "lower",
    "upper",
    "cut1",
    "cut3",
]
summ = []
for label, b in regions.items():
    z = b.groupby("year")[cols].mean()
    z["group"] = label
    z["markets"] = b.market.nunique()
    summ.append(z)
    d = b.pivot(index="market", columns="year", values=cols)
    print(
        label,
        len(d),
        *[
            round(100 * x, 3)
            for x in (z.rate.iloc[0], z.rate.iloc[-1], z.volume.iloc[0], z.volume.iloc[-1])
        ],
        [(d[k][2021] > d[k][2017]).sum() for k in ["rate", "volume", "gap", "drop10"]],
    )
pd.concat(summ).to_csv(o / "regions.csv")
m.to_csv(o / "markets.csv", index=False)
for y in [2017, 2021]:
    b = regions["North"].query("year==@y")
    print(y, b[cols].mean().round(5).to_dict(), b.hits.sum() / b.rated.sum())
print(f.ids.sum(), f.rated.sum(), f.hits.sum())
leaders = pd.read_csv(o / "leaders.csv")
u = leaders.query('year==2021 and topic=="both" and rule=="days"')
print(u.groupby(["id", "track_title"]).size().nlargest(3))
for title in ["Heat Waves", "LA CANCIÓN"]:
    b = u[u.track_title == title]
    print(
        title,
        b.market.tolist(),
        b[["days", "artist", "romantic_affection", "heartbreak"]].head(1).values,
    )
print(
    m.query("region=='Northern Europe' and year in [2017,2021]")
    .pivot(index="market", columns="year", values=["rate", "volume"])
    .round(5)
)
# Joint decisions on the same archived text version
h = pd.read_csv(root / "research/article/human-evaluation-v1/scores.csv")
h = h[
    (~h.ai_exposed)
    & (h.identity_verdict == "confirmed")
    & h.dimension.isin(["romantic_affection", "heartbreak"])
]
h = (
    h.groupby(["recording_id", "lyrics_sha256", "reviewer_code"])[
        ["human_score", "historical_ai_score"]
    ]
    .min()
    .reset_index()
)
l = pd.read_parquet(root / "research/article/analysis-final/native-id-annotations.parquet")
h = h.merge(
    l, left_on=["recording_id", "lyrics_sha256"], right_on=["chart_track_id", "lyrics_hash"]
)
h = h[h.recording_id.isin(t.id)]
print(
    "reviews",
    len(h),
    h.recording_id.nunique(),
    pd.crosstab(h.human_score >= 2, h.historical_ai_score >= 2),
)
print("match", sum(h[["romantic_affection", "heartbreak"]].min(axis=1) == h.historical_ai_score))
h[["recording_id", "reviewer_code", "human_score", "historical_ai_score"]].to_csv(
    o / "review.csv", index=False
)
z = pd.read_json(
    root
    / "data/derived/annual_revision/population-total-150k-2018-2026-20261116-v10-archives/country_years.jsonl",
    lines=True,
)
z[z.year == 2026].drop(columns=["missing_position_numbers"]).to_csv(
    o / "annual-2026.csv", index=False
)


def gitfile(n):
    return subprocess.check_output(
        ["git", "show", "4d9d3682:src/chart_observatory/lyrics/" + n + ".py"], cwd=root
    ).decode()


def const(s, name):
    return ast.literal_eval(
        next(
            x.value
            for x in ast.parse(s).body
            if isinstance(x, ast.Assign) and x.targets[0].id == name
        )
    )


pr = const(gitfile("gemini_pipeline"), "_CLASSIFICATION_INSTRUCTIONS")
(o / "prompt.txt").write_text(
    pr + "\nLyric language: {language}\n<lyrics>\n{lyrics}\n</lyrics>\n", encoding="utf8"
)
(o / "contract.txt").write_text(gitfile("classification"), encoding="utf8")
topics = const(
    (root / "src/chart_observatory/lyrics/review_protocol.py").read_text(encoding="utf8"), "TOPICS"
)
rows = []
for k, (label, desc) in topics.items():
    code = k.replace(".intensity", "").split(".")[-1].replace("sexual_explicitness", "explicitness")
    rows.append([code, label, desc])
assert set(x[0] for x in rows) == set(l.columns[7:])
pd.DataFrame(rows, columns=["code", "tema", "nota_de_revisao"]).to_csv(
    o / "rubrica.csv", index=False
)

# Count distinct markets for each recording in the fixed five-year comparison.
p = r[r.market.isin(panel) & (r.year <= 2021)].copy()
p["reach"] = p.groupby(["year", "id"]).market.transform("size")
p["wide"] = p.hit_streams.where(p.reach >= 10, 0)
p["single"] = p.hit_streams.where(p.reach == 1, 0)

north = set(g[g.region == "Northern Europe"].market)
outside = set(zip(p.loc[~p.market.isin(north), "year"], p.loc[~p.market.isin(north), "id"]))
p["abroad"] = p.hit_streams.where([i in outside for i in zip(p.year, p.id)], 0)
q = p.groupby(keys)[["wide", "single", "abroad", "streams"]].sum()
q = q[["wide", "single", "abroad"]].div(q.streams, axis=0).reset_index()
q = q[q.market.isin(north)]
q.to_csv(o / "reach.csv", index=False)
print(q.groupby("year").mean(numeric_only=True))
print(
    "clean",
    regions["North"][~regions["North"].market.isin(["EE", "LV", "LT"])]
    .groupby("year")[["rate", "volume"]]
    .mean(),
)
# Retain ties in the thematic case selection.
b = r[r.both == 1]
b = b[b.days == b.groupby(keys).days.transform("max")]
b[keys + ["track_title", "artist", "id", "days", "romantic_affection", "heartbreak"]].sort_values(
    keys + ["id"]
).to_csv(o / "cases.csv", index=False)
print(b[b.year == 2021].groupby("id").market.size().nlargest(3))
print("days", p.groupby("year").id.nunique())
# Completeness and ranking per theme
metrics = ["both"] + list(l.columns[7:])
long = []
for code in metrics:
    a = (
        r.assign(positive=r.both if code == "both" else (r[code] >= 2).astype(int))
        .groupby(keys)
        .positive.sum()
        .reset_index()
    )
    a = a.merge(m[keys + ["rated", "ids", "coverage", "region", "continent", "panel"]], on=keys)
    a["topic"] = code
    a["share"] = a.positive / a.rated
    a["rank"] = a.groupby("year").share.rank(method="min", ascending=False)
    long.append(a)
pd.concat(long).to_csv(o / "topics.csv", index=False)
print(m.query("year==2021").groupby("continent")[["ids", "rated"]].sum())
