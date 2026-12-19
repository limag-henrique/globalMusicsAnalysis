"""Reproduce the first paper's four-block index, plus matched-edition checks."""

import sys, json
from pathlib import Path
import numpy as np
import pandas as pd
import polars as pl

o = Path(__file__).resolve().parent
root = o.parents[1]
sys.path.insert(0, str(o.parent / "archive-documentary"))
import reproduce_analysis as legacy

rt = root / "data/runtime/kworb-kaggle-20261215"
old = root / "research/article/analysis-final"
L = pd.read_parquet(old / "native-id-annotations.parquet").set_index("chart_track_id")
topics = list(L.columns[6:])
assert len(topics) == 26
v = pd.read_csv(old / "country-metrics.csv").set_index("market_code")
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


def binary(a):
    b = (a[topics] >= 2).astype(int)
    b["both"] = b.romantic_affection * b.heartbreak
    b["explicit_objectification"] = b.explicitness * b.objectification
    return b


def compare(a, b):
    out = pd.DataFrame(
        {
            "vertex_yes": a.sum(),
            "qwen_yes": b.sum(),
            "both_yes": (a * b).sum(),
            "both_no": ((1 - a) * (1 - b)).sum(),
            "vertex_only": (a * (1 - b)).sum(),
            "qwen_only": ((1 - a) * b).sum(),
        }
    )
    out["agree_pct"] = 100 * (out.both_yes + out.both_no) / len(a)
    return out


match = compare(binary(L.loc[idx]), binary(Q.loc[idx]))
match.to_csv(o / "matched-models.csv", index_label="topic")
print(
    match.loc[
        [
            "both",
            "romantic_affection",
            "heartbreak",
            "explicitness",
            "objectification",
            "explicit_objectification",
        ]
    ].to_string()
)
uniform = Q[topics].nunique(axis=1) == 1
print("uniform", uniform.sum(), uniform.loc[idx].sum())
print(
    "nonuniform",
    compare(binary(L.loc[idx[~uniform.loc[idx]]]), binary(Q.loc[idx[~uniform.loc[idx]]]))
    .loc["both"]
    .to_list(),
)
geo = pd.read_parquet(
    root
    / "data/derived/research_quality/country-all-history-20261011-022524/unique-chart-track-market-year-source.parquet"
)
vm = geo[(geo.origin_platform == "SPOTIFY") & geo.market_code.isin(v.index)][
    ["market_code", "chart_track_id"]
].drop_duplicates()
qm = pos.select("country", "spotify_id").unique().to_pandas()
rows = []
for key, mem, labels in [("V", vm, L), ("Q", qm, Q)]:
    mem.columns = ["market", "id"]
    j = mem.merge(binary(labels), left_on="id", right_index=True)
    means = j.drop(columns="id").groupby("market").mean() * 100
    means["index"] = means.apply(legacy.composite, axis=1)
    means["rank"] = means["index"].rank(method="min", ascending=False)
    means["n"] = j.groupby("market").size()
    means["all"] = mem.groupby("market").size()
    if key == "V":
        assert means.n.eq(v.classified_tracks.reindex(means.index)).all()
        assert np.allclose(means.explicitness, v.explicitness_pct.reindex(means.index))
    print(
        key,
        len(means),
        j.id.nunique(),
        means.loc[
            "NL RO SE DE IT ES".split(), ["index", "rank", "both", "explicitness", "n"]
        ].round(2),
    )
    print(means.nlargest(3, "index")[["index", "rank", "n"]])
    print(
        "min",
        means.n.min(),
        "explicit",
        means.loc["NL RO SE DE IT ES".split(), "explicitness"].mean(),
    )
    rows.append(means.add_prefix(key + "_"))
full = pd.concat(rows, axis=1).sort_values(["V_rank", "Q_rank"])
full.insert(0, "name", [legacy.name(c) for c in full.index])
full.to_csv(o / "model-markets.csv")
print(len(full), full.index[full.V_rank.isna()].tolist())
human = []
for model, files in [
    ("Vertex", ("vertex 1.json", "vertex 2.csv")),
    ("Qwen", ("qwen 2.json", "qwen 1.csv")),
]:
    _, flat, _ = legacy.load_reviews(*files)
    h = pd.DataFrame(flat)
    a = h.pivot(index="review", columns="topic", values="h")
    b = h.pivot(index="review", columns="topic", values="a")
    assert a.notna().all().all() and b.notna().all().all()
    r = compare(binary(a), binary(b)).rename(
        columns={
            "vertex_yes": "human_yes",
            "qwen_yes": "model_yes",
            "vertex_only": "missed",
            "qwen_only": "extra",
        }
    )
    r["model"] = model
    r["n"] = len(a)
    human.append(r)
    print(model, r.loc[["both", "explicitness", "explicit_objectification"]].to_string())
pd.concat(human).to_csv(o / "human-models.csv", index_label="topic")
