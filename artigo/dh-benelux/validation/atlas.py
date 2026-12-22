"""Reconstruct all 26 existing marginals and the new within-market intersections."""

import json
from hashlib import file_digest
from pathlib import Path

import numpy as np
import pandas as pd

home = Path(__file__).resolve().parents[1]
root = home.parents[1]
out = home / "evidence"
article = root / "research/article"
source = article / "international-atlas.csv"
table = pd.read_csv(source).set_index("market_code")
stored = pd.read_csv(root / "artigo/shared-hits/tables/atlas.csv").set_index("market")
labels = pd.read_parquet(article / "analysis-final/native-id-annotations.parquet").set_index(
    "chart_track_id"
)
path = (
    root
    / "data/derived/research_quality/country-all-history-20261011-022524"
    / "unique-chart-track-market-year-source.parquet"
)
observed = pd.read_parquet(
    path, columns=["market_code", "chart_track_id", "origin_platform", "chart_family", "year"]
)
observed = observed.query("market_code in @table.index and origin_platform=='SPOTIFY'")
assert sorted(observed.year.unique().tolist()) == list(range(2017, 2023))
assert observed.loc[observed.chart_family.eq("VIRAL_50"), "year"].max() == 2021
geo = observed[["market_code", "chart_track_id"]].drop_duplicates()
assert len(table) == 68 and geo.chart_track_id.nunique() == 222102
assert geo.groupby("market_code").size().eq(table.chart_tracks).all()
topics = labels.loc[:, "explicitness":].columns.tolist()
assert len(topics) == 26
x = geo.join(labels[topics].ge(2), on="chart_track_id", how="inner", validate="many_to_one")
ids = x.drop_duplicates("chart_track_id")
assert len(ids) == 153501
assert x.groupby("market_code").size().eq(table.classified_tracks).all()
for topic in topics:
    a = x.groupby("market_code")[topic].sum()
    assert a.eq(table[topic + "_positive"]).all(), topic
    assert np.allclose(
        a.reindex(table.index) * 100 / table.classified_tracks, table[topic + "_pct"]
    ), topic
assert stored.explicitness.eq(table.explicitness_positive).all()
assert stored.casual_sex.eq(table.casual_sex_positive).all()
assert stored.rated.eq(table.classified_tracks).all()


def get_metrics(z):
    k = z.casual_sex
    e = z.explicitness
    n = len(z)
    return dict(
        C=int(k.sum()),
        E=int(e.sum()),
        both=int((k & e).sum()),
        C_only=int((k & ~e).sum()),
        E_only=int((~k & e).sum()),
        neither=int((~k & ~e).sum()),
        selected=int((k | e).sum()),
        switched=int((k ^ e).sum()),
        rated=n,
        C_pct=100 * k.mean(),
        E_pct=100 * e.mean(),
        gap_pp=100 * (k.sum() - e.sum()) / n,
        switched_union_pct=100 * (k ^ e).sum() / (k | e).sum(),
    )


data = []
for code, part in x.groupby("market_code"):
    a = table.loc[code]
    row = get_metrics(part)
    data.append(
        dict(
            code=code,
            name=a.market_name,
            chart_ids=a.chart_tracks,
            coverage_pct=100 * a.classified_tracks / a.chart_tracks,
            **row,
        )
    )
b = pd.DataFrame(data).set_index("code").sort_values("name")
assert (b.C + b.E - b.both == b.selected).all() and (b.selected - b.both == b.switched).all()
assert b.loc["LU", ["C", "E", "switched", "selected"]].tolist() == [582, 579, 291, 726]
assert b.loc["SG", ["C", "E", "switched", "selected"]].tolist() == [377, 376, 255, 504]
assert set(b.index[b.switched_union_pct >= 50]) == {"SG", "JP", "TW", "PH", "ID"}
assert b.switched_union_pct.idxmin() == "RO" and b.switched_union_pct.idxmax() == "TW"
assert b.loc["BE"].switched == 493 and b.loc["NL"].switched == 556
b.to_csv(out / "atlas.csv", float_format="%.9f")
table.loc[
    b.index,
    ["market_name", "chart_tracks", "classified_tracks"]
    + [k + s for k in topics for s in ["_positive", "_pct"]],
].to_csv(out / "atlas-themes.csv", float_format="%.9f")
with source.open("rb") as f:
    source_hash = file_digest(f, "sha256").hexdigest()
global_counts = get_metrics(ids)
assert (global_counts["selected"], global_counts["switched"]) == (14329, 6165)
obj = dict(
    global_distinct=global_counts,
    markets=len(b),
    tested_cells=len(b) * len(topics),
    source=source.relative_to(root).as_posix(),
    sha256=source_hash,
    lower=b.switched_union_pct.min(),
    upper=b.switched_union_pct.max(),
    themes=topics,
)
(out / "atlas-audit.json").write_text(
    json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
)
print(len(b), len(topics), global_counts)
