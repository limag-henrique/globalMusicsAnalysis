"""Check paired reader exports and publish only aggregate counts."""

import json
from collections import Counter
from hashlib import sha256
from pathlib import Path

import numpy as np
import pandas as pd

home = Path(__file__).resolve().parents[1]
downloads = Path("D:/Downloads")
prefix = "avaliacoes-comparadas-com-ia-2026-12-"
csv = downloads / (prefix + "22T01-02-20-781Z.csv")
js = downloads / (prefix + "22T01-02-21-720Z.json")
prior = downloads / (prefix + "20T21-45-07-157Z.json")
z = json.loads(js.read_text("utf-8-sig"))
old = json.loads(prior.read_text("utf-8-sig"))
df = pd.read_csv(csv, sep=";", dtype=str, keep_default_na=False)
df.columns = range(29)
active = {x["review"]["id"]: x for x in z["evaluations"]}
before = {x["review"]["id"]: x for x in old["evaluations"]}
entries = z["evaluations"] + z["revisionEvaluations"]
assert len(entries) == df[17].nunique() == 74 and len(df) == 1924
assert len(active) == 67 and len(before) == 40 and len(before.keys() & active.keys()) == 39
assert before.keys() <= set(df[17])
assert len({(e["review"]["reviewer"], e["review"]["recordingId"]) for e in active.values()}) == 67
for e in entries:
    r = e["review"]
    key = r["id"]
    part = df[df[17] == key].set_index(4)
    ai = e["comparison"]["ai"]
    prov = e["comparison"]["provenance"]
    assert prov["text_sha256"] == r["lyricsHash"] == e["recording"]["lyricsHash"]
    assert part.index.is_unique and len(part) == 26
    for col, value in [
        (2, str(r["reviewer"])),
        (12, "Não"),
        (19, r["lyricsHash"]),
        (24, "Atual" if key in active else "Anterior"),
        (26, prov["native_recording_id"]),
        (21, "Qwen3.5-4B-Q4_K_M"),
        (
            28,
            {"confirmed": "Corresponde", "uncertain": "Corresponde parcialmente", None: ""}[
                r["identityVerdict"]
            ],
        ),
    ]:
        assert part[col].eq(value).all(), col
    assert not r["aiExposed"]
    if key in before:
        assert (
            before[key]["review"]["scores"] == r["scores"] and before[key]["comparison"]["ai"] == ai
        )
    for d in z["dimensions"]:
        human = str(r["scores"][d["code"]]) if r["status"] == "scored" else ""
        assert part.at[d["label"], 5] == human
        assert part.at[d["label"], 6] == str(ai[d["code"]])
vertex = downloads / "vertex 1.json"
legacy = json.loads(vertex.read_text("utf-8-sig"))["evaluations"]

records = [e["review"] for e in legacy + list(active.values())]
counts = Counter(r["reviewer"] for r in records)
eligible = {k for k, v in counts.items() if v >= 30}
assert eligible == {3, 4} and counts[3] == 32 and counts[4] == 30
group = [r for r in records if r["reviewer"] in eligible]
assert len({r["lyricsHash"] for r in group}) == 62
assert sum(r["status"] == "scored" for r in group) == 61
strict = Counter(r["reviewer"] for r in records if r["status"] == "scored")
assert {k for k, v in strict.items() if v >= 30} == {3}
h = pd.read_table(home.parent / "vista-evs-research/all-reviews.tsv")
h = h.query(
    "current and model=='Vertex' and reader in ['R2','R3'] and "
    "topic in ['casual_sex','explicitness']"
)
assert h.item.nunique() == 6
v = h.query("identity=='confirmed' and not exposed")
assert v.item.nunique() == 3 and v.human.ge(2).eq(v.ai.ge(2)).all()
current = df[(df[24] == "Atual") & df[2].isin(["3", "4"]) & (df[5] != "")]
a = current.drop_duplicates(17)
assert len(a) == 55 and a[19].nunique() == 55
native = pd.read_parquet(
    home.parents[1] / "research/article/analysis-final/native-id-annotations.parquet"
)
confirmed = a[a[28] == "Corresponde"]
assert len(confirmed) == 49 and confirmed[19].nunique() == 49
assert not confirmed[19].isin(native.lyrics_hash).any()
assert confirmed.groupby(19).size().value_counts().to_dict() == {1: 49}
results = []


def audit(name, subset):
    n = subset[17].nunique()
    meta = subset.drop_duplicates(17).set_index(17)
    p = subset.pivot(index=17, columns=4, values=[5, 6]).astype(int).ge(2)

    def code(j):
        return 2 * p[j]["Sexo casual"] + p[j]["Explicitude sexual"]

    human = code(5)
    model = code(6)
    ct = pd.crosstab(model, human).reindex(index=range(4), columns=range(4), fill_value=0)
    agree = human.eq(model)
    by_text = agree.groupby(meta[19]).mean()
    results.append(
        dict(
            sample=name,
            reviews=n,
            texts=len(by_text),
            agree=int(agree.sum()),
            agreement_pct=100 * agree.mean(),
            equal_text_pct=100 * by_text.mean(),
            both_to_neither=int(ct.loc[3, 0]),
            qwen_both=int(ct.loc[3].sum()),
            matrix=ct.values.tolist(),
        )
    )
    if name == "confirmed":
        assert ct.values.tolist() == [[27, 0, 0, 0], [2, 0, 0, 2], [1, 0, 0, 0], [8, 2, 0, 7]]
        assert np.trace(ct) == 34
        results[-1]["distinct_text_matrix"] = ct.values.tolist()


audit("confirmed", current[current[28] == "Corresponde"])
audit("all scored", current)
audit("30 scored threshold", current[(current[28] == "Corresponde") & (current[2] == "3")])
assert results[1]["agree"] == 36 and results[2]["agree"] == 19
out = dict(
    sources={p.name: sha256(p.read_bytes()).hexdigest() for p in [js, csv, prior, vertex]},
    csv_rows=len(df),
    eligibility_current_across_rounds=[32, 30],
    vertex_current=6,
    vertex_confirmed_unexposed=3,
    vertex_agree=3,
    current=56,
    scored=55,
    abstentions=1,
    archive_previous_versions=7,
    archive_previous_current=40,
    archive_retained=39,
    readers=int(a[2].nunique()),
    same_lyrics_in_native_archive=0,
    matrix_key="Qwen rows, reader columns. neither, explicitness only, casual sex only, both.",
    samples=results,
)
(home / "evidence/reviews.json").write_text(json.dumps(out, indent=2) + "\n", encoding="utf8")
print(results)
