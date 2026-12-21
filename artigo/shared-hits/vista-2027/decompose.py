"""Build aggregate inputs locally. No titles, texts or identifiers in the export."""

from pathlib import Path
from itertools import combinations
import pandas as pd
import numpy as np

here = Path(__file__).resolve().parent
markets = pd.read_csv(here.parent.parent / "vista-evs-research/europe-geo.csv").market.tolist()
leaders = pd.read_csv(here.parent / "tables/leaders.csv")
d = pd.read_parquet(
    here.parent.parent / "vista-evs-research/recordings.parquet",
    columns=["market", "id", "year", "explicitness", "objectification", "streams"],
    filters=[("year", ">=", 2019), ("year", "<=", 2021), ("market", "in", markets)],
).dropna()
assert len(d) == 98927 and d.id.nunique() == 38579
rows = []
for year, g in d.groupby("year"):
    x = g.pivot(index="id", columns="market", values="streams").fillna(0)
    mask = g.set_index("id")[["explicitness", "objectification"]].min(axis=1).ge(2)
    assert mask.groupby(level=0).nunique().max() == 1
    flags = mask.groupby(level=0).first().reindex(x.index)
    top = x.loc[flags].sum(axis=1).sort_values(ascending=False, kind="stable").index[:10]
    assert set(top) == set(leaders.loc[leaders.year == year, "id"])
    full = x / x.sum()
    category = x.loc[flags] / x.loc[flags].sum()
    for a, b in combinations(x.columns, 2):
        u = np.minimum(full[a], full[b])
        v = np.minimum(category[a], category[b])
        rows.append(
            [year, a, b, u.sum(), u[flags].sum(), u.loc[top].sum(), v.sum(), v.loc[top].sum()]
        )
p = pd.DataFrame(
    rows, columns="year left right rated joint_full leaders_full joint leaders_joint".split()
)
p.to_csv(here / "components.csv", index=False)
print(
    p.groupby("year")
    .mean(numeric_only=True)
    .apply(
        lambda s: [
            s.rated,
            s.joint_full / s.rated,
            s.leaders_full / s.rated,
            s.leaders_joint / s.joint,
        ],
        axis=1,
        result_type="expand",
    )
)
