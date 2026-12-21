"""Rebuild aggregate index inputs from the local archives. No lyric text is exported."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import polars as pl

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
VISTA = HERE.parents[1] / "vista-evs-research"
HIST = ROOT / "research/article/analysis-final"
RUNTIME = ROOT / "data/runtime/kworb-kaggle-20261215"
# Same four blocks as artigo/ranking-global/construir.py.
BLOCKS = {
    "sexual": (
        "explicitness sexual_desire sexual_innuendo explicit_sexual_act explicit_sexual_anatomy"
    ),
    "relationships": "infidelity transactional_sex casual_sex jealousy_possession",
    "asymmetry": "objectification misogyny status_symbolization commodification",
    "material": "money_reference materialism conspicuous_consumption wealth_as_status",
}


def canonical(key):
    if key == "sexuality.sexual_explicitness":
        return "explicitness"
    return key.split(".")[1] if key.startswith("antisocial.") else key.split(".")[-1]


def read_qwen(topics):
    # Follow the admissibility and version rules in shared-hits/analysis.py.
    c = pl.col
    pos = pl.scan_parquet(RUNTIME / "rankings-analysis.parquet").filter(
        c("position_status") == "accepted_position", c("country") != "GLOBAL"
    )
    allowed = (
        pl.concat(
            [
                pos.select(
                    "spotify_id", "text_sha256", pl.lit("catalog_checkpoint").alias("scope")
                ),
                pos.filter(
                    c("candidate_automated_review") == "passed",
                    c("candidate_duration_review") == "duration_compatible",
                ).select(
                    "spotify_id",
                    c("candidate_sha256").alias("text_sha256"),
                    pl.lit("lyric_candidate").alias("scope"),
                ),
            ]
        )
        .drop_nulls()
        .unique()
    )
    scores = (
        pl.scan_parquet(RUNTIME / "model-scores.parquet")
        .filter(c("model") == "Qwen3.5-4B-Q4_K_M")
        .join(allowed, on=["spotify_id", "text_sha256", "scope"], how="semi")
        .select("spotify_id", "scope", "text_sha256", "scores_json")
        .unique()
        .collect()
        .to_pandas()
    )
    scores = scores[scores.scope == scores.groupby("spotify_id").scope.transform("min")]
    scores = scores[~scores.spotify_id.duplicated(keep=False)].set_index("spotify_id")
    data = pd.DataFrame(
        [{canonical(k): v for k, v in json.loads(s).items()} for s in scores.scores_json],
        index=scores.index,
    )[topics]
    data = data[data.isin([0, 1, 2, 3]).all(axis=1)].copy()
    data["lyrics_hash"] = scores.text_sha256
    assert len(data) == 18343
    return data


def units(data):
    # Each block has 20 possible units. No rounding before ranking.
    scores = pd.DataFrame(index=data.index)
    for label, fields in BLOCKS.items():
        parts = data[fields.split()]
        assert parts.isin([0, 1, 2, 3]).all().all()
        scores[label] = parts.ge(2).sum(axis=1) * (20 // len(parts.columns))
    scores["units"] = scores.sum(axis=1)
    scores["casual"] = data.casual_sex.ge(2).astype(int)
    return scores


def main():
    v = pd.read_parquet(HIST / "native-id-annotations.parquet").set_index("chart_track_id")
    q = read_qwen(list(v.columns[6:]))
    assert v.index.is_unique and q.index.is_unique
    ids = q.index.intersection(v.index)
    matched = ids[q.loc[ids, "lyrics_hash"].eq(v.loc[ids, "lyrics_hash"]).values]
    assert len(matched) == 98
    vertex, qwen = units(v), units(q)
    ref = (
        pd.read_csv(HERE.parents[1] / "ranking-global/mercados.csv")
        .query("year==0")
        .set_index("market")
    )
    src = ROOT / "data/derived/research_quality/country-all-history-20261011-022524"
    history = pd.read_parquet(
        src / "unique-chart-track-market-year-source.parquet",
        columns=["market_code", "chart_track_id", "origin_platform"],
    )
    world = history.query("origin_platform=='SPOTIFY' and market_code in @ref.index")[
        ["market_code", "chart_track_id"]
    ].drop_duplicates()
    world.columns = ["market", "id"]
    markets = pd.read_csv(VISTA / "europe-geo.csv").market
    europe = pd.read_parquet(VISTA / "recordings.parquet", columns=["year", "market", "id"])
    europe = europe[europe.year.between(2019, 2021) & europe.market.isin(markets)][
        ["market", "id"]
    ].drop_duplicates()
    # The unrestricted text audit precedes either chart filter. Distinguish
    # identical text from the separate question of model agreement.
    domains = {
        "audit": matched,
        "global": matched.intersection(world.id),
        "europe": matched.intersection(europe.id),
    }
    assert domains["europe"].difference(domains["global"]).empty
    audit = []
    for scope, keys in domains.items():
        fields = ["explicitness", "objectification"]
        left = v.loc[keys, fields].ge(2).all(axis=1)
        right = q.loc[keys, fields].ge(2).all(axis=1)
        audit.append(
            dict(
                scope=scope,
                matched_ids=len(keys),
                distinct_texts=v.loc[keys, "lyrics_hash"].nunique(),
                agree_yes=(left & right).sum(),
                agree_no=(~left & ~right).sum(),
                vertex_only=(left & ~right).sum(),
                qwen_only=(~left & right).sum(),
            )
        )
    audit = pd.DataFrame(audit)
    print(audit.to_string(index=False))
    audit.to_csv(HERE / "index-audit.csv", index=False)
    names = pd.read_csv(VISTA / "geography.csv").set_index("market").name.to_dict()
    names.update(
        AD="Andorra",
        UY="Uruguay",
        BO="Bolivia",
        RU="Russia",
        KR="South Korea",
        VN="Vietnam",
        TW="Taiwan",
    )
    rows = []
    for label, panel in [("global", world), ("europe", europe)]:
        unique = pd.Index(panel.id.unique())
        totals = [
            len(unique),
            len(unique.intersection(v.index)),
            len(unique.intersection(q.index)),
            len(unique.intersection(ids)),
            len(unique.intersection(matched)),
        ]
        print(label, "IDs / V / Q / both IDs / same text:", totals)
        assert totals == (
            [222102, 153501, 2244, 1630, 94] if label == "global" else [50359, 38579, 1044, 747, 19]
        )
        for market, group in panel.groupby("market"):
            tracks = pd.Index(group.id)
            vm = vertex.loc[tracks.intersection(vertex.index)]
            qm = qwen.loc[tracks.intersection(qwen.index)]
            pair = tracks.intersection(matched)
            extra = qm.index.difference(vm.index)
            row = dict(
                sample=label,
                market=market,
                country=names[market],
                tracks=len(tracks),
                both=len(tracks.intersection(ids)),
                same_text=len(pair),
                extra_q=len(extra),
                extra_units=qm.loc[extra, "units"].sum(),
                matched_delta=qm.loc[pair, "units"].sum() - vm.loc[pair, "units"].sum(),
            )
            for key in [*BLOCKS, "casual"]:
                row["extra_" + key] = qm.loc[extra, key].sum()
                row["delta_" + key] = qm.loc[pair, key].sum() - vm.loc[pair, key].sum()
            # Independent track-level check of the aggregate calculation.
            union = pd.concat([vm, qm.loc[extra]]).astype(float)
            union.loc[pair] = (vm.loc[pair] + qm.loc[pair]) / 2
            assert union.index.is_unique
            assert np.isclose(
                union.units.sum(), vm.units.sum() + row["extra_units"] + row["matched_delta"] / 2
            )
            for model, data in [("v", vm), ("q", qm)]:
                row[model + "_n"] = len(data)
                row.update({model + "_" + key: value for key, value in data.sum().items()})
            if label == "global":
                assert (
                    len(vm) == ref.loc[market, "rated"] and len(tracks) == ref.loc[market, "total"]
                )
                assert np.isclose(vm.units.mean() * 1.25, ref.loc[market, "index"])
            rows.append(row)
    pd.DataFrame(rows).to_csv(HERE / "index-inputs.csv", index=False)


if __name__ == "__main__":
    main()
