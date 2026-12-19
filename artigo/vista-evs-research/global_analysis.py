from pathlib import Path
import json, ast, subprocess
import polars as p
import pycountry

out = Path(__file__).resolve().parent
root = out.parents[1]
art = root / "research/article"
data = root / "data/normalized"
c = p.col
panel = json.loads((art / "chart-exposure/manifest.json").read_text())["markets"]
groups = {
    "Northern Europe": "DK EE FI GB IE IS LT LV NO SE",
    "Eastern Europe": "BG CZ HU PL RO RU SK UA",
    "Southern Europe": "ES GR IT PT",
    "Western Europe": "AT BE CH DE FR LU NL",
    "Northern America": "CA US",
    "Central America": "CR GT HN MX NI PA SV",
    "South America": "AR BO BR CL CO EC PE PY",
    "Caribbean": "DO",
    "Eastern Asia": "HK JP KR TW",
    "South-eastern Asia": "ID MY PH SG TH VN",
    "Western Asia": "AE IL SA TR",
    "Southern Asia": "IN",
    "Northern Africa": "EG MA",
    "Southern Africa": "ZA",
    "Australia and New Zealand": "AU NZ",
}
geo = []
for sub, codes in groups.items():
    continent = next(
        (x for x in ["Europe", "Asia", "Africa"] if x in sub),
        "Oceania" if "Australia" in sub else "Americas",
    )
    for code in codes.split():
        geo.append(
            (
                code,
                pycountry.countries.get(alpha_2=code).name,
                continent,
                sub,
                code in panel,
                code in "DK FI IS NO SE".split(),
            )
        )
G = p.DataFrame(
    geo, schema=["market", "name", "continent", "region", "panel", "nordic"], orient="row"
).sort("market")
G.write_csv(out / "geography.csv")
L = p.read_parquet(art / "analysis-final/native-id-annotations.parquet")
metrics = L.columns[7:]
assert len(metrics) == 26 and all(
    L[m].is_between(0, 3).all() and not L[m].null_count() for m in metrics
)
D = (
    p.scan_parquet(data / "mgd_observations.parquet")
    .filter(c("country_code") != "GLOBAL")
    .select(
        c("country_code").alias("market"),
        c("period_start").alias("date"),
        c("native_id").alias("id"),
        "rank",
        "metric_value",
    )
    .collect()
)
assert set(D["market"]) == set(G["market"]) and G["market"].n_unique() == G.height
raw = D.height
D = D.unique().with_columns(year=c("date").dt.year())
assert D.unique(["market", "date", "id"]).height == D.height
print(raw, D.height, D["id"].n_unique(), flush=True)
keys = ["market", "year"]


def aggregate(d):
    return (
        d.group_by(*keys, "id")
        .agg(
            p.len().alias("days"),
            c("metric_value").sum().alias("streams"),
            c("rank").min().alias("best"),
        )
        .join(
            L.select("chart_track_id", "lyrics_hash", *metrics),
            left_on="id",
            right_on="chart_track_id",
            how="left",
            validate="m:1",
        )
        .with_columns(((c("romantic_affection") >= 2) & (c("heartbreak") >= 2)).alias("both"))
    )


T = aggregate(D)
print(
    T.height,
    T["both"].count(),
    T.drop_nulls("both")["id"].n_unique(),
    T.drop_nulls("both")["lyrics_hash"].n_unique(),
    flush=True,
)


def stats(t):
    return (
        t.group_by(keys)
        .agg(
            p.len().alias("ids"),
            c("both").count().alias("rated"),
            c("both").sum().alias("hits"),
            c("both").mean().alias("rate"),
            (c("streams") * c("both"))
            .sum()
            .truediv(c("streams").filter(c("both").is_not_null()).sum())
            .alias("volume"),
            *[(c(m) >= 2).mean().alias(m) for m in metrics],
            *[
                ((c("romantic_affection") >= i) & (c("heartbreak") >= i))
                .mean()
                .alias("cut" + str(i))
                for i in [1, 3]
            ],
        )
        .with_columns(
            coverage=c("rated") / c("ids"),
            lower=c("hits") / c("ids"),
            upper=(c("hits") + c("ids") - c("rated")) / c("ids"),
            deficit80=(80 - c("rated").cast(p.Int64)).clip(0),
        )
        .join(G, on="market")
        .sort(keys)
    )


M = stats(T).join(D.group_by(keys).agg(c("date").n_unique().alias("dates")), on=keys)
M.write_csv(out / "markets.csv")
stats(
    aggregate(
        D.filter(c("date").dt.strftime("%m%d") <= "0313", c("date").dt.strftime("%m%d") != "0229")
    )
).write_csv(out / "winter.csv")
S = (
    p.scan_parquet(data / "mgd_observations.parquet")
    .filter(c("country_code") != "GLOBAL")
    .select(c("native_id").alias("id"), "track_title", "artist")
    .unique()
    .collect()
    .sort(["id", "track_title", "artist"])
    .unique("id", keep="first")
)
T = T.join(S, on="id").sort(
    ["market", "year", "days", "id"], descending=[False, False, True, False]
)
T.drop("lyrics_hash").write_parquet(out / "recordings.parquet")
leaders = []
for m in ["both"] + metrics:
    f = T.filter(c(m) if m == "both" else c(m) >= 2)
    for rule, fr in [
        ("days", f),
        (
            "score",
            f.sort(m, descending=True, maintain_order=True)
            if m != "both"
            else f.sort(["romantic_affection", "heartbreak"], descending=True, maintain_order=True),
        ),
    ]:
        leaders.append(
            fr.unique(keys, keep="first", maintain_order=True).select(
                *keys,
                p.lit(m).alias("topic"),
                p.lit(rule).alias("rule"),
                "id",
                "track_title",
                "artist",
                "days",
                "best",
                "romantic_affection",
                "heartbreak",
                c(m).cast(p.Int32).alias("score"),
            )
        )
p.concat(leaders).write_csv(out / "leaders.csv")
Y = p.read_parquet(data / "youtube_video_most_popular.parquet")
Y.group_by("country_code", "period_start").agg(p.len().alias("entries")).sort(
    "country_code"
).write_csv(out / "youtube-2026.csv")
