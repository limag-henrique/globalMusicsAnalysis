"""Reproduce the December two-reader audit. Raw personal exports stay outside Git."""

import argparse
import json
from itertools import combinations, product
from pathlib import Path

import numpy as np
import pandas as pd
from conference import ROOT, left, markets, matched_metrics, overlap, right
from scipy.stats import rankdata

SOURCES = ["Vertex", "Qwen", "R1", "R2"]
FOCAL = ["romantic_affection", "heartbreak"]
BASE = "avaliacoes-comparadas-com-ia-2026-12-"


def read_export(folder, stamp, csv_stamp):
    doc = json.loads((folder / (BASE + stamp + "Z.json")).read_text(encoding="utf-8-sig"))
    csv = pd.read_csv(folder / (BASE + csv_stamp + "Z.csv"), sep=";", encoding="utf-8-sig")
    dimensions = {d["code"]: d["label"] for d in doc["dimensions"]}
    rows = doc["evaluations"] + doc.get("revisionEvaluations", [])
    assert len(csv) == 26 * len(rows) and len(dimensions) == 26
    for entry in rows:
        r = entry["review"]
        sub = csv[csv["ID do parecer"] == r["id"]].set_index("Dimensão")
        assert len(sub) == 26 and sub.index.is_unique
        for code, name in dimensions.items():
            assert sub.at[name, "Escore humano"] == r["scores"][code]
            assert sub.at[name, "Escore IA"] == entry["comparison"]["ai"][code]
    return {entry["review"]["id"]: entry for entry in doc["evaluations"]}, list(dimensions)


def extract(folder, panel):
    old, codes = read_export(folder, "19T20-56-57-634", "19T20-56-58-601")
    now, current = read_export(folder, "20T21-45-07-157", "20T21-45-08-292")
    assert current == codes and len(old) == 20 and len(now) == 40 and old.keys() <= now.keys()
    for key in old:
        assert old[key]["review"]["scores"] == now[key]["review"]["scores"]
    vertex = pd.read_parquet(
        ROOT.parents[1] / "research/article/analysis-final/native-id-annotations.parquet"
    ).set_index("chart_track_id")
    names = [code.removesuffix(".intensity").split(".")[-1] for code in codes]
    names[names.index("sexual_explicitness")] = "explicitness"
    assert set(names) == set(panel.loc[:, "explicitness":"territorial_identity"].columns)
    records = {}
    for key, e in now.items():
        if key in old:
            continue
        r = e["review"]
        prov = e["comparison"]["provenance"]
        track = prov["native_recording_id"].removeprefix("SPOTIFY:")
        assert r["status"] == "scored" and r["aiExposed"] is False
        assert r["lyricsHash"] == prov["text_sha256"] == e["recording"]["lyricsHash"]
        assert (
            prov["model_id"] == "Qwen3.5-4B-Q4_K_M"
            and prov["prompt_version"] == "research-26-topics-v1"
        )
        reader = {2: "R1", 3: "R2"}[r["reviewer"]]
        q = [e["comparison"]["ai"][c] for c in codes]
        item = records.setdefault(track, dict(Qwen=q, checksum=r["lyricsHash"], confirmed=True))
        assert reader not in item and item["checksum"] == r["lyricsHash"] and item["Qwen"] == q
        item[reader] = [r["scores"][c] for c in codes]
        item["confirmed"] &= r["identityVerdict"] == "confirmed"
        if track in vertex.index:
            assert vertex.at[track, "lyrics_hash"] != item["checksum"]
            item["Vertex"] = vertex.loc[track, names].astype(int).tolist()
            assert (panel.loc[panel.id == track, names].to_numpy() == item["Vertex"]).all()
    assert len(records) == 10
    rows = []
    for track, item in records.items():
        for i, name in enumerate(names):
            rows.append(
                dict(
                    id=track,
                    confirmed=item["confirmed"],
                    topic=name,
                    **{k: item[k][i] if k in item else None for k in SOURCES},
                )
            )
    pd.DataFrame(rows).to_csv(ROOT / "audit-scores.tsv", sep="\t", index=False)


def rho(x, y):
    if np.ptp(x) == 0 or np.ptp(y) == 0:
        return np.nan
    return np.corrcoef(rankdata(x), rankdata(y))[0, 1]


def compare(frame, subset, raters):
    results = []
    for a, b in combinations(raters, 2):
        for label, topics in [
            ("all", frame.topic.unique()),
            ("focal", FOCAL),
            ("affection", FOCAL[:1]),
            ("heartbreak", FOCAL[1:]),
            ("joint", FOCAL),
        ]:
            s = frame[frame.topic.isin(topics)].set_index("id")[[a, b]]
            if label == "joint":
                s = (s >= 2).groupby(level=0).all().astype(int)
            x, y = s.to_numpy().T
            loo = np.array([rho(x[s.index != i], y[s.index != i]) for i in s.index.unique()])
            valid = loo[np.isfinite(loo)]
            weights = 1 if label == "joint" else 3
            observed = np.mean(abs(x - y)) / weights
            expected = np.mean(abs(x[:, None] - y)) / weights
            results.append(
                dict(
                    subset=subset,
                    source=a,
                    other=b,
                    scale=label,
                    n=len(x),
                    rho=rho(x, y),
                    agree=(x == y).sum(),
                    shared_zero=((x == 0) & (y == 0)).sum(),
                    mae=np.mean(abs(x - y)),
                    kappa=1 - observed / expected if expected else np.nan,
                    loo_min=min(valid, default=np.nan),
                    loo_max=max(valid, default=np.nan),
                    defined_loo=len(valid),
                )
            )
    return results


def scenario(panel, labels):
    x = panel.pivot(index="id", columns="market", values="streams").fillna(0)[markets]
    base = panel.drop_duplicates("id").set_index("id").loc[x.index, "both"].astype(bool)
    year = int(panel.year.iloc[0])
    eligible = labels.index.intersection(base.index)
    assert base.loc[eligible].all()
    present = (x.to_numpy() > 0).astype(int)
    n = present.sum(0)
    shared = (present.T @ present)[left, right]
    pair = (left == markets.index("NL")) & (right == markets.index("RO"))
    results = []
    # Enumerate the four contested labels in stable Spotify ID order.
    labels = labels.copy()
    if len(labels) == 8:
        disputed = sorted(labels.index[labels.R1 != labels.R2])
        assert len(disputed) == 4
        for bits in product([0, 1], repeat=len(disputed)):
            col = "resolution_" + "".join(map(str, bits))
            labels[col] = labels.both_readers
            labels.loc[disputed, col] = np.array(bits, dtype=bool)
        labels["heat_only"] = labels.Vertex
        labels.loc["02MWAaffLxlfxAUY7c5dvx", "heat_only"] = False
    for key in labels:
        flags = base.copy()
        flags.loc[eligible] = labels.loc[eligible, key]
        g = x.to_numpy()[flags]
        ov, top = matched_metrics(g)
        rest = overlap(x.to_numpy()[~flags])
        p = present[flags]
        h = p.sum(0)
        common = (p.T @ p)[left, right]
        before = abs(h[left] / n[left] - h[right] / n[right])
        after = abs(
            (h[left] - common) / (n[left] - shared) - (h[right] - common) / (n[right] - shared)
        )
        results.append(
            dict(
                scenario=key,
                n_ids=len(labels),
                year=year,
                available=len(eligible),
                retained=int(labels.loc[eligible, key].sum()),
                intersection=common.mean(),
                union=(h[left] + h[right] - common).mean(),
                overlap=ov * 100,
                other=rest * 100,
                gap=(ov - rest) * 100,
                top10=top * 100,
                before=np.median(before) * 100,
                after=np.median(after) * 100,
                nl_ro=after[pair].item() * 100,
                jaccard=100 * np.mean(common / (h[left] + h[right] - common)),
            )
        )
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--exports", type=Path)
    args = parser.parse_args()
    d = pd.read_parquet(ROOT / "recordings.parquet")
    panel = d[(d.year == 2021) & d.market.isin(markets) & d.both.notna()]
    annual = d[d.year.between(2019, 2021) & d.market.isin(markets) & d.both.notna()]
    if args.exports:
        extract(args.exports, panel)
    scores = pd.read_table(ROOT / "audit-scores.tsv")
    assert scores.shape[0] == 260 and not scores.duplicated(["id", "topic"]).any()
    assert scores[SOURCES[1:]].isin(range(4)).all().all()
    hits = pd.read_table(ROOT / "conference-hits.tsv").query("year==2021 and group=='T'")
    matched = scores[scores.Vertex.notna()]
    assert len(matched) == 208 and set(matched.id) == set(scores.id) & set(hits.id)
    correlations = compare(scores, 10, SOURCES[1:])
    sensitivities = []
    for frame, count in [(matched, 8), (matched[matched.confirmed], 7)]:
        correlations += compare(frame, count, SOURCES)
        labels = (
            (frame[frame.topic.isin(FOCAL)].set_index("id")[SOURCES] >= 2).groupby(level=0).all()
        )
        assert len(labels) == count
        labels["both_readers"] = labels.R1 & labels.R2
        labels["either_reader"] = labels.R1 | labels.R2
        for year in [2021, 2019, 2020]:
            sensitivities += scenario(annual[annual.year == year], labels)
        print(count, labels.sum().to_dict(), hits[hits.id.isin(labels.index)].contribution.sum())
    results = pd.DataFrame(correlations)
    for table, name in [(results, "agreement"), (pd.DataFrame(sensitivities), "scenarios")]:
        table.to_csv(ROOT / f"audit-{name}.tsv", sep="\t", index=False, float_format="%.9f")
    print(
        results.query("scale in ['all','focal','joint'] and subset!=7")
        .round(3)
        .to_string(index=False)
    )
    scenarios = pd.DataFrame(sensitivities)
    resolutions = scenarios[scenarios.scenario.str.startswith("resolution_")]
    assert len(resolutions) == 48
    print(resolutions.iloc[:, 2:].agg(["min", "max"]).round(5))
    reference = pd.read_table(ROOT / "conference-results.tsv").set_index("year").loc[2021]
    for col, ref in {
        "gap": "cut2",
        "top10": "Tfraction",
        "before": "before",
        "after": "after",
        "nl_ro": "nl_ro_gap",
    }.items():
        assert np.isclose(scenarios.iloc[0][col], reference[ref])


if __name__ == "__main__":
    main()
