"""Compare independent local assessments without overwriting either model."""

import csv
import json
from pathlib import Path

import polars as pl


def report(root: Path):
    models = ("Qwen3.5-2B-Q4_K_M", "Qwen3.5-4B-Q4_K_M")
    scores = pl.read_parquet(root / "model-scores.parquet").filter(
        (pl.col("scope") == "lyric_candidate") & pl.col("model").is_in(models)
    )
    keys = ["spotify_id", "text_sha256"]
    current = pl.read_csv(root / "candidate-source-review.csv", infer_schema=False).filter(
        pl.col("automated_overall") == "passed"
    )
    scores = scores.join(current, on=keys, how="semi")
    # Never pick arbitrarily between conflicting records from one model.
    scores = scores.select(*keys, "model", "scores_json").unique()
    pairs = scores.filter(pl.len().over(*keys, "model") == 1)
    left, right = (pairs.filter(pl.col("model") == name) for name in models)
    joined = left.join(right, on=keys).sort(keys)
    output = root / "qwen-crosscheck.csv"
    temp = output.with_suffix(".part")
    flagged = 0
    with temp.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([*keys, "topic", *models, "absolute_difference"])
        for row in joined.iter_rows(named=True):
            a, b = (json.loads(row[name]) for name in ("scores_json", "scores_json_right"))
            gaps = []
            for topic in sorted(a.keys() | b.keys()):
                x, y = a.get(topic), b.get(topic)
                gap = abs(x - y) if all(type(v) in (float, int) for v in (x, y)) else None
                if gap is None or gap >= 2:
                    gaps.append((topic, x, y, gap))
            flagged += bool(gaps)
            for gap_row in gaps:
                writer.writerow([row["spotify_id"], row["text_sha256"], *gap_row])
    temp.replace(output)
    print(f"Qwen paired: {joined.height}, missing scores or differences >= 2: {flagged}")


if __name__ == "__main__":
    report(Path(__file__).resolve().parents[1] / "data/runtime/kworb-kaggle-20261215")
