"""Recreate the country tables from non-identifying market aggregates."""

from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
BLOCKS = ["sexual", "relationships", "asymmetry", "material"]


def calculate(b):
    b = b.copy()
    assert b.market.is_unique and b.country.is_unique and not b.isna().any().any()
    assert (b.same_text <= b.both).all() and (b.both + b.extra_q == b.q_n).all()
    b["rated_union"] = b.v_n + b.extra_q
    assert (b.rated_union <= b.tracks).all()
    for model in ["v", "q"]:
        n = b[model + "_n"]
        assert (n > 0).all()
        b[model + "_coverage_pct"] = 100 * n / b.tracks
        assert (b[[model + "_" + k for k in BLOCKS]].sum(axis=1) == b[model + "_units"]).all()
        b[model + "_index"] = 100 * b[model + "_units"] / (80 * n)
        b[model + "_casual_pct"] = 100 * b[model + "_casual"] / n
        for k in BLOCKS:
            b[model + "_" + k + "_pct"] = 100 * b[model + "_" + k] / (20 * n)
    # Sensitivity only. Preserve the original combined and combined_rank fields.
    b["combined"] = (b.v_index + b.q_index) / 2
    b["casual_pct"] = (b.v_casual_pct + b.q_casual_pct) / 2
    for k in BLOCKS:
        b[k + "_pct"] = (b["v_" + k + "_pct"] + b["q_" + k + "_pct"]) / 2
    assert np.allclose(b.combined, b[[k + "_pct" for k in BLOCKS]].mean(axis=1))
    # One vote per ID: retain Vertex for text conflicts. On a hash match
    # replace its score with (V+Q)/2 by adding half of (Q-V).
    b["one_id"] = 100 * (b.v_units + b.extra_units + b.matched_delta / 2) / (80 * b.rated_union)
    for key in [*BLOCKS, "casual"]:
        pooled = b["v_" + key] + b["extra_" + key] + b["delta_" + key] / 2
        scale = 1 if key == "casual" else 20
        b["one_id_" + key + "_pct"] = 100 * pooled / (scale * b.rated_union)
    assert np.allclose(b.one_id, b[["one_id_" + k + "_pct" for k in BLOCKS]].mean(axis=1))
    assert b.one_id_casual_pct.between(0, 100).all()
    for k in ["combined", "one_id", "v_index", "q_index"]:
        assert b[k].between(0, 100).all()
        b[k + "_rank"] = b[k].rank(method="min", ascending=False).astype(int)
    return b.sort_values(["one_id_rank", "market"])


def generate_index():
    data = pd.read_csv(HERE / "index-inputs.csv")
    assert set(data["sample"]) == {"europe", "global"}
    for sample, n in [("europe", 24), ("global", 68)]:
        b = calculate(data[data["sample"] == sample])
        assert len(b) == n
        if sample == "europe":
            assert set(b.market) == set(pd.read_csv(HERE / "atlas.csv").market)
            assert b.iloc[0].market == "RO"
            spain = b.set_index("market").loc["ES"]
            assert (spain.one_id_rank, spain.combined_rank, spain.v_n, spain.q_n) == (
                11,
                1,
                2702,
                310,
            )
        else:
            assert b.iloc[0].market == "DO" and b.iloc[0].combined_rank == 1
            assert b.q_n.min() == 197 and b.q_n.max() == 567
        first = [
            "one_id_rank",
            "market",
            "country",
            "one_id",
            "one_id_casual_pct",
            "rated_union",
            "combined_rank",
            "combined",
            "v_index",
            "q_index",
            "tracks",
            "v_n",
            "q_n",
            "same_text",
        ]
        b[first + [k for k in b if k not in first]].to_csv(
            HERE / f"index-{sample}.csv", index=False, float_format="%.10f"
        )
        rows = []
        for r in b.itertuples():
            rows.append(
                " & ".join(
                    [
                        str(r.one_id_rank),
                        r.country,
                        f"{r.v_n:,}",
                        f"{r.q_n:,}",
                        f"{r.v_index:.2f}",
                        f"{r.q_index:.2f}",
                        rf"\textbf{{{r.one_id:.2f}}}",
                        f"{r.one_id_casual_pct:.1f}" + r"\%",
                        f"{r.combined:.2f}",
                        str(r.combined_rank),
                    ]
                )
                + r" \\"
            )
        for i in range(0, n, 34):
            (HERE / f"index-{sample}-{i // 34 + 1}.tex").write_text(
                "\n".join(rows[i : i + 34]) + "\n", encoding="utf8"
            )
        print(sample, len(rows), b.iloc[0].country, round(b.iloc[0].one_id, 2))


if __name__ == "__main__":
    generate_index()
