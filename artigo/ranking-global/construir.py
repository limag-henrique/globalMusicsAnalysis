"""Build the standalone atlas from the historical chart and annotation archives."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import polars as pl

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
VISTA = OUT.parent / "vista-evs-research"
GROUPS = [
    "explicitness sexual_desire sexual_innuendo explicit_sexual_act explicit_sexual_anatomy",
    "infidelity transactional_sex casual_sex jealousy_possession",
    "objectification misogyny status_symbolization commodification",
    "money_reference materialism conspicuous_consumption wealth_as_status",
]


def build():
    path = ROOT / "research/article/analysis-final"
    reference = pd.read_csv(path / "country-metrics.csv").set_index("market_code")
    src = ROOT / "data/derived/research_quality/country-all-history-20261011-022524"
    geo = pd.read_parquet(src / "unique-chart-track-market-year-source.parquet")
    geo = geo[(geo.origin_platform == "SPOTIFY") & geo.market_code.isin(reference.index)]
    geo = geo[["market_code", "chart_track_id", "year"]].drop_duplicates()
    geo.columns = ["market", "id", "year"]
    v = pd.read_parquet(path / "native-id-annotations.parquet").set_index("chart_track_id")
    assert v.index.is_unique
    labels = v[["explicitness", "objectification"]].copy()
    labels["dual"] = (labels.min(axis=1) >= 2).astype(int)
    labels["explicit"] = (labels.explicitness >= 2).astype(int)
    labels["object"] = (labels.objectification >= 2).astype(int)
    for i, group in enumerate(GROUPS):
        labels[f"b{i}"] = (v[group.split()] >= 2).mean(axis=1) * 100
    labels["index"] = labels[["b0", "b1", "b2", "b3"]].mean(axis=1)
    markets = []
    for year, mem in [(0, geo.drop_duplicates(["market", "id"])), *geo.groupby("year")]:
        joined = mem.join(labels, on="id", how="inner")
        agg = joined.groupby("market")
        frame = agg[["dual", "explicit", "object"]].sum()
        frame["rated"] = agg.size()
        frame["total"] = mem.groupby("market").size()
        for k in ("dual", "explicit", "object"):
            frame[k + "_pct"] = frame[k] / frame.rated * 100
        frame[["index", "b0", "b1", "b2", "b3"]] = agg[["index", "b0", "b1", "b2", "b3"]].mean()
        frame["year"] = int(year)
        for k in ["dual_pct", "explicit_pct", "object_pct", "index"]:
            frame["rank_" + k] = frame[k].rank(ascending=False, method="min").astype(int)
        if not year:
            assert frame.rated.eq(reference.classified_tracks.reindex(frame.index)).all()
            assert np.allclose(frame.explicit_pct, reference.explicitness_pct.reindex(frame.index))
            print(len(frame), joined.id.nunique(), len(joined), joined.dual.sum())
            print(frame.nlargest(4, "dual_pct").to_string(), frame.loc["BR"].to_string())
        markets.append(frame.reset_index())
    markets = pd.concat(markets, ignore_index=True)
    selected = geo[geo.id.isin(labels.index[labels.dual == 1])]
    details = []
    for db in ("mgd", "kaggle_spotify"):
        names = (
            pl.scan_parquet(ROOT / f"data/normalized/{db}_observations.parquet")
            .select(
                pl.col("native_id").str.split("/").list.last().alias("id"), "track_title", "artist"
            )
            .filter(pl.col("id").is_in(selected.id.unique().tolist()))
            .unique("id", keep="first")
            .collect()
        )
        details.append(names.to_pandas())
    metadata = pd.concat(details).drop_duplicates("id").set_index("id")
    tracks = (
        selected.groupby("id")
        .market.nunique()
        .rename("reach")
        .to_frame()
        .join(metadata)
        .join(labels[["explicitness", "objectification"]])
    )
    tracks["presence"] = selected.groupby("id").apply(
        lambda f: " ".join(str(y) + ":" + ",".join(sorted(m)) for y, m in f.groupby("year").market),
        include_groups=False,
    )
    tracks = tracks.sort_values(["reach", "track_title"], ascending=[False, True]).reset_index()
    print(
        "tracks", len(tracks), tracks.track_title.isna().sum(), tracks.head(3).track_title.to_list()
    )
    assert tracks.track_title.notna().all()
    markets.to_csv(OUT / "mercados.csv", index=False, encoding="utf-8-sig")
    tracks.to_csv(OUT / "faixas.csv", index=False, encoding="utf-8-sig")


def render():
    template = (OUT / "atlas.template.html").read_text(encoding="utf-8")
    for key in ("mercados", "faixas"):
        df = pd.read_csv(OUT / f"{key}.csv", keep_default_na=False)
        if key == "faixas":
            df["presence"] = df.presence.map(
                lambda s: {p[:4]: p[5:].split(",") for p in s.replace(", ", ",").split()}
            )
        payload = json.dumps(df.to_dict("records"), ensure_ascii=False).replace("<", "\\u003c")
        template = template.replace("__" + key.upper() + "__", payload)
    (OUT / "ranking.html").write_text(template, encoding="utf-8")


if __name__ == "__main__":
    build()
    if (OUT / "atlas.template.html").exists():
        render()
