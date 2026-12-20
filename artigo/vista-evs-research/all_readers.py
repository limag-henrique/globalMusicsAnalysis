"""Reconcile four JSON/CSV export pairs. Default run uses only anonymised scores."""

import argparse
import json
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd
from audit_readers import rho

ROOT = Path(__file__).resolve().parent
PREFIX = "avaliacoes-comparadas-com-ia-2026-12-"
FILES = [
    ("vertex 1", "vertex 2"),
    ("qwen 2", "qwen 1"),
    (PREFIX + "19T20-56-57-634Z", PREFIX + "19T20-56-58-601Z"),
    (PREFIX + "20T21-45-07-157Z", PREFIX + "20T21-45-08-292Z"),
]


def extract(folder):
    snapshots = []
    for f, g in FILES:
        data = json.loads((folder / (f + ".json")).read_text(encoding="utf-8-sig"))
        csv = pd.read_csv(folder / (g + ".csv"), sep=";")
        entries = data["evaluations"] + data.get("revisionEvaluations", [])
        assert len(csv) == 26 * len(entries)
        for e in entries:
            r = e["review"]
            subset = csv[csv["ID do parecer"] == r["id"]].set_index("Dimensão")
            assert len(subset) == 26 and subset.index.is_unique
            assert (subset.iloc[:, 2] == r["reviewer"]).all()
            for d in data["dimensions"]:
                assert subset.at[d["label"], "Escore humano"] == r["scores"][d["code"]]
                assert subset.at[d["label"], "Escore IA"] == e["comparison"]["ai"][d["code"]]
        snapshots.append(data)
    v = pd.read_parquet(
        ROOT.parents[1] / "research/article/analysis-final/native-id-annotations.parquet"
    ).set_index("chart_track_id")
    current = {e["review"]["id"]: e for e in snapshots[-1]["evaluations"]}
    for old in snapshots[1:3]:
        for e in old["evaluations"]:
            later = current[e["review"]["id"]]
            assert e["review"]["scores"] == later["review"]["scores"]
            assert e["comparison"]["ai"] == later["comparison"]["ai"]
    codes = [d["code"] for d in snapshots[0]["dimensions"]]
    aliases = {2: "R1", 3: "R2", 4: "R3", 5: "R4", 7: "R5", 8: "R6", 9: "R7"}
    rows = []
    for model, z in [("Vertex", snapshots[0]), ("Qwen", snapshots[-1])]:
        keys = [d["code"] for d in z["dimensions"]]
        assert [
            k.removesuffix(".intensity")
            .split(".")[-1]
            .replace("sexual_explicitness", "explicitness")
            for k in keys
        ] == codes
        active = {e["review"]["id"] for e in z["evaluations"]}
        by_pair = {
            (e["review"]["reviewer"], e["review"]["recordingId"]): e for e in z["evaluations"]
        }
        assert len(active) == len(by_pair)
        tracks = {}
        for r in z["history"]:
            if r["action"] != "save":
                continue
            assert r["status"] == "scored"
            e = by_pair[r["reviewer"], r["recordingId"]]
            is_current = r["id"] in active
            if is_current:
                assert e["review"]["id"] == r["id"] and e["review"]["scores"] == r["scores"]
            assert e["review"]["lyricsHash"] == r["lyricsHash"]
            if model == "Vertex":
                assert v.at[e["recording"]["id"], "lyrics_hash"] == r["lyricsHash"]
            else:
                assert e["comparison"]["provenance"]["text_sha256"] == r["lyricsHash"]
            track = tracks.setdefault(r["lyricsHash"], f"{model[0]}{len(tracks) + 1:02d}")
            for k, name in zip(keys, codes, strict=True):
                rows.append(
                    [
                        model,
                        track,
                        aliases[r["reviewer"]],
                        is_current,
                        r["aiExposed"],
                        r.get("identityVerdict") or "unrecorded",
                        name,
                        r["scores"][k],
                        e["comparison"]["ai"][k] if is_current else None,
                    ]
                )
    frame = pd.DataFrame(
        rows,
        columns=[
            "model",
            "item",
            "reader",
            "current",
            "exposed",
            "identity",
            "topic",
            "human",
            "ai",
        ],
    )
    frame.to_csv(ROOT / "all-reviews.tsv", sep="\t", index=False)


def stats(x, y):
    x, y = np.asarray(x), np.asarray(y)
    both = int((x * y).sum())
    expected = x.mean() * y.mean() + (1 - x.mean()) * (1 - y.mean())
    return dict(
        n=len(x),
        first=int(x.sum()),
        second=int(y.sum()),
        both=both,
        agree=int((x == y).sum()),
        kappa=(np.mean(x == y) - expected) / (1 - expected) if expected != 1 else np.nan,
        positive=2 * both / (x.sum() + y.sum()) if x.sum() + y.sum() else np.nan,
    )


def report():
    df = pd.read_table(ROOT / "all-reviews.tsv")
    active = df[df.current]
    assert len(df) == 165 * 26 and len(active) == 118 * 26
    assert active[["human", "ai"]].isin(range(4)).all().all()
    keys = ["model", "item", "reader", "exposed", "identity"]
    scores = active.pivot(index=keys, columns="topic", values=["human", "ai"])
    assert not scores.isna().any().any()
    info = scores.index.to_frame(index=False)
    strict = (info.identity == "confirmed") & ~info.exposed
    out = []
    for m in ["Vertex", "Qwen"]:
        for group in [
            "all",
            "strict",
            "nonuniform",
            *sorted(info[info.model == m].reader.unique()),
        ]:
            mask = info.model == m
            if group == "strict":
                mask &= strict
            elif group == "nonuniform":
                mask &= scores.ai.nunique(axis=1).to_numpy() > 1
            elif group != "all":
                mask &= info.reader == group
            section = scores[mask.to_numpy()]
            result = dict(
                model=m,
                group=group,
                items=info[mask].item.nunique(),
                exposed=info[mask].exposed.sum(),
                strict=strict[mask].sum(),
                rho=rho(section.human.to_numpy().ravel(), section.ai.to_numpy().ravel()),
                exact=(section.human.to_numpy() == section.ai.to_numpy()).sum(),
            )
            for tag, a, b in [
                ("love", "romantic_affection", "heartbreak"),
                ("explicit", "explicitness", "objectification"),
            ]:
                flags = section.loc[:, (slice(None), [a, b])] >= 2
                label = flags.human.all(axis=1)
                ai = flags.ai.all(axis=1)
                out.append(dict(**result, rule=tag, **stats(label.astype(int), ai.astype(int))))
    results = pd.DataFrame(out)
    print(results.round(3).to_string(index=False))
    results.to_csv(ROOT / "all-review-results.tsv", sep="\t", index=False, float_format="%.8f")
    # One row per current reader-item decision, including the scores behind both rules.
    decisions = info.copy()
    for source in ["human", "ai"]:
        for topic in ["romantic_affection", "heartbreak", "explicitness", "objectification"]:
            decisions[source + "_" + topic] = scores[source][topic].to_numpy(dtype=int)
    decisions["exact_of_26"] = (scores.human == scores.ai).sum(axis=1).to_numpy()
    assert len(decisions) == 118 and decisions.item.nunique() == 77
    decisions.to_csv(ROOT / "review-register.tsv", sep="\t", index=False)
    pairs = []
    for (model, item), sub in scores.human.groupby(level=["model", "item"]):
        for i, j in combinations(range(len(sub)), 2):
            pairs.append([model, item, sub.iloc[i], sub.iloc[j]])
    for model in ["Vertex", "Qwen"]:
        for a, b in [("romantic_affection", "heartbreak"), ("explicitness", "objectification")]:
            rows = [
                (int((x[[a, b]] >= 2).all()), int((y[[a, b]] >= 2).all()))
                for m, _, x, y in pairs
                if m == model
            ]
            print(model, a, stats(*zip(*rows, strict=True)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--exports", type=Path)
    args = parser.parse_args()
    if args.exports:
        extract(args.exports)
    report()
