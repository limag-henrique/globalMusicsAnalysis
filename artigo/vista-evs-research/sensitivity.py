from pathlib import Path
import itertools
import numpy as np
import pandas as pd

o = Path(__file__).resolve().parent
data = pd.read_csv(o / "pairwise.csv").query("europe")
t = pd.read_parquet(o / "recordings.parquet")
countries = sorted(set(data.a) | set(data.b))
ix = {x: i for i, x in enumerate(countries)}
cases = "NL RO SE DE IT ES".split()
sets = np.array(list(itertools.combinations(range(24), 6)))
assert sets.shape == (134596, 6)
years = {}
for y, b in data.groupby("year"):
    df = t[(t.year == y) & t.market.isin(countries) & t.both.notna()].copy()
    assert df.groupby("id").both.nunique().max() == 1
    print(y, len(df), df.id.nunique(), df.both.sum())
    diffs = []
    fractions = []
    for label, key in [(True, "theme_overlap"), (False, "rest_overlap")]:
        a = (
            df[df.both == label]
            .pivot(index="id", columns="market", values="streams")
            .fillna(0)[countries]
        )
        x = (a / a.sum()).to_numpy()
        ord = np.argsort(-x.mean(axis=1))
        if label:
            print(df.set_index("id").loc[a.index[ord[:5]], "track_title"].unique()[:6])
        mass = np.cumsum(x[ord].mean(axis=1))
        print("mass", mass[[4, 9]])
        fractions.append([np.searchsorted(mass, v) + 1 for v in [0.10, 0.20, 0.30]])
        for cut in [0, 1, 5, 10, 25] + fractions[-1]:
            z = x[ord[cut:]]
            z = z / z.sum(axis=0)
            v = np.array([np.minimum(z[:, ix[i]], z[:, ix[j]]).sum() for i, j in zip(b.a, b.b)])
            if cut == 0:
                assert np.allclose(v, b[key])
            diffs.append(v.mean())
    print("counts", fractions)
    print("deletions", np.round(np.array(diffs).reshape(2, -1) * 100, 3))
    mat = np.zeros((24, 24))
    mat[b.a.map(ix), b.b.map(ix)] = b.theme_overlap - b.rest_overlap
    mat += mat.T.copy()
    distribution = (
        sum(mat[sets[:, i], sets[:, j]] for i, j in itertools.combinations(range(6), 2)) / 15
    )
    years[y] = distribution
    delta = b.theme_overlap - b.rest_overlap
    obs = delta[b.focus].mean()
    loo = [delta[(b.a != k) & (b.b != k)].mean() for k in countries]
    assert np.isclose(distribution.mean(), delta.mean())
    print(
        "mean, focal, rank, positive, quantiles, LOO",
        delta.mean(),
        obs,
        (distribution <= obs + 1e-12).sum(),
        (distribution > 0).sum(),
        np.quantile(distribution, [0.05, 0.5, 0.95]),
        min(loo),
        max(loo),
    )
pd.DataFrame(years).to_csv(o / "subsets.csv.gz", index=False)
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

matplotlib.rcParams.update({"pdf.fonttype": 42, "font.size": 9, "font.family": "DejaVu Sans"})
fig, ax = plt.subplots(figsize=(7.4, 2.15))
vals = 100 * years[2021]
counts, edges = np.histogram(vals, bins=np.arange(-2, 26.1, 0.5))
assert counts.sum() == len(vals)
ax.bar(edges[:-1] + 0.25, counts / len(vals) * 100, width=0.47, color="#91bbc1")
ax.axvline(100 * obs, color="#ad4120", lw=1.8)
ax.axvline(vals.mean(), color="#0c525c", ls="--", lw=1.6)
ax.text(2.16, 4.64, "Selected six\n+1.82 points", color="#983b19", va="top")
ax.text(10.65, 5.38, "All pairs  +10.18 points", color="#0c525c", va="top")
ax.set_ylim(0, 5.7)
ax.set_xlim(-2, 25)
ax.set_xticks(range(0, 25, 4))
ax.set_yticks([0, 2, 4], ["0%", "2%", "4%"])
ax.set_xlabel("Difference in mean overlap (percentage points)")
ax.set_ylabel("Share of groups")
ax.spines[["top", "left", "right"]].set_visible(False)
ax.tick_params(length=0, pad=5)
fig.savefig(o / "selection.pdf", bbox_inches="tight", pad_inches=0.08)
