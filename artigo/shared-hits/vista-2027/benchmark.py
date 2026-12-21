"""Randomise labels conditional on reach. Requires local ID-level archive."""

from pathlib import Path
import pandas as pd
import numpy as np

here = Path(__file__).resolve().parent
v = here.parents[1] / "vista-evs-research"
markets = pd.read_csv(v / "europe-geo.csv").market.tolist()
d = pd.read_parquet(
    v / "recordings.parquet",
    columns=["market", "id", "year", "streams", "explicitness", "objectification"],
    filters=[("market", "in", markets), ("year", ">=", 2019), ("year", "<=", 2021)],
).dropna()
out = []
for year, g in d.groupby("year"):
    x = g.pivot(index="id", columns="market", values="streams").fillna(0)
    z = (
        g.set_index("id")[["explicitness", "objectification"]]
        .min(axis=1)
        .groupby(level=0)
        .first()
        .reindex(x.index)
        .values
        >= 2
    )
    play = x.values
    reach = (play > 0).sum(1)
    totals = play.sum(1)
    rng = np.random.default_rng(year)
    strata = [(np.flatnonzero(reach == k), sum(z & (reach == k))) for k in np.unique(reach[z])]

    def shares(idx):
        cat = play[idx]
        p = cat / cat.sum(axis=1, keepdims=True)
        component = np.sort(p, axis=2) @ np.arange(23, -1, -1)
        leaders = np.argsort(-totals[idx], axis=1, kind="stable")[:, :10]
        return np.take_along_axis(component, leaders, axis=1).sum(1) / component.sum(1)

    obs = shares(np.flatnonzero(z)[None, :])[0]
    sims = np.concatenate(
        [
            shares(
                np.sort(
                    np.stack(
                        [
                            np.concatenate(
                                [rng.choice(pool, n, replace=False) for pool, n in strata]
                            )
                            for _ in range(50)
                        ]
                    ),
                    axis=1,
                )
            )
            for _ in range(100)
        ]
    )
    out.append([year, obs, *np.quantile(sims, [0.025, 0.5, 0.975])])
t = pd.DataFrame(out, columns=["year", "observed", "low", "median", "high"])
print(t)
assert ((t.low < t.observed) & (t.observed < t.high)).all()
t.to_csv(here / "matched.csv", index=False)
