"""Rebuild the conference tables from the archived Parquet, without network access."""

from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
markets = [
    "AT",
    "BE",
    "CH",
    "CZ",
    "DE",
    "DK",
    "ES",
    "FI",
    "FR",
    "GB",
    "GR",
    "HU",
    "IE",
    "IS",
    "IT",
    "LT",
    "LV",
    "NL",
    "NO",
    "PL",
    "PT",
    "RO",
    "SE",
    "SK",
]
left, right = np.triu_indices(24, 1)
groups = np.array(list(combinations(range(24), 6)))
focus = [markets.index(m) for m in ["NL", "RO", "SE", "DE", "IT", "ES"]]
results, rankings, leaders = [], [], []


def shares(x):
    assert (x.sum(axis=0) > 0).all()
    return x / x.sum(axis=0)


def overlap(x):
    # Each sorted share is the minimum once for every larger market.
    return (np.sort(shares(x), axis=1).sum(axis=0) * np.arange(23, -1, -1)).sum() / 276


def components(p):
    mass = p.mean(axis=1)
    order = np.argsort(-mass, kind="stable")
    contribution = np.sort(p, axis=1) @ np.arange(23, -1, -1) / 276
    return mass, order, contribution


def matched_metrics(x):
    _, order, contribution = components(shares(x))
    total = contribution.sum()
    return total, contribution[order[:10]].sum() / total


def decompose(x, ids, year, label, out):
    p = shares(x)
    mass, order, contribution = components(p)
    top = order[:10]
    for i in top:
        leaders.append((year, label, ids[i], mass[i], contribution[i]))
    pairs = np.array([np.minimum(p[:, i], p[:, j]).sum() for i, j in zip(left, right, strict=True)])
    assert np.isclose(pairs.mean(), contribution.sum())
    for key, val in dict(
        mean=pairs.mean(),
        mass=mass[top].sum(),
        part=contribution[top].sum(),
        tail=contribution[order[10:]].sum(),
        fraction=contribution[top].sum() / pairs.mean(),
    ).items():
        out[label + key] = 100 * val
    for k in (5, 10, 0.1, 0.2, 0.3):
        n = k if k >= 1 else np.searchsorted(mass[order].cumsum(), k) + 1
        out[label + str(k)] = 100 * overlap(x[order[n:]])
    return pairs


def exclusion(present, both, cut, rng, out):
    n = present.sum(axis=0)
    h = present[both].sum(axis=0)
    common = (present.T @ present)[left, right]
    hits = (present[both].T @ present[both])[left, right]
    sides, draws = [], []
    for i in (left, right):
        size = n[i] - common
        sides.append((h[i] - hits) / size)
        if cut == 2:
            draws.append(rng.hypergeometric(h[i], n[i] - h[i], size, size=(2000, 276)) / size)
    before = abs(h[left] / n[left] - h[right] / n[right])
    after = abs(sides[0] - sides[1])
    if cut != 2:
        out[f"before{cut}"] = 100 * np.median(before)
        out[f"after{cut}"] = 100 * np.median(after)
        return
    out.update(
        shared_ids=hits.mean(),
        union_ids=(h[left] + h[right] - hits).mean(),
        jaccard=100 * np.mean(hits / (h[left] + h[right] - hits)),
        before=100 * np.median(before),
        after=100 * np.median(after),
        wider=(after > before).sum(),
        random=100 * np.median(abs(draws[0] - draws[1]), axis=1).mean(),
    )
    ix = np.flatnonzero((left == markets.index("NL")) & (right == markets.index("RO")))[0]
    out.update(
        nl_ro_gap=100 * after[ix],
        at_most_nl_ro=(after <= after[ix]).sum(),
        within_one=(after <= 0.01).sum(),
    )
    if out["year"] == 2021:
        pairs = pd.DataFrame(
            dict(
                a=np.array(markets)[left],
                b=np.array(markets)[right],
                before=100 * before,
                after=100 * after,
            )
        )
        pairs.to_csv(ROOT / "exclusion-2021.tsv", sep="\t", index=False)
        plot_exclusion(before * 100, after * 100, ix)


def plot_exclusion(before, after, ix):
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(5.2, 3.55), layout="constrained")
    limit = np.ceil(max(before.max(), after.max()))
    ax.plot([0, limit], [0, limit], "--", color="#555555", lw=1)
    ax.scatter(before, after, s=13, color="#085651", alpha=0.65, lw=0)
    ax.scatter(before[ix], after[ix], color="#ab4126", marker="D", s=42, zorder=4)
    ax.annotate(
        "Netherlands–Romania",
        (before[ix], after[ix]),
        xytext=(0.43, 0.10),
        textcoords="axes fraction",
        color="#913719",
        arrowprops=dict(arrowstyle="->", color="#913719"),
        fontsize=10,
    )
    ax.set(
        xlabel="Before exclusion (percentage points)",
        ylabel="After exclusion (percentage points)",
        xlim=(-0.4, limit),
        ylim=(-0.45, limit),
    )
    ax.spines[["top", "right"]].set_visible(False)
    ax.set_axisbelow(True)
    ax.grid(color="#e9ecec", linewidth=0.6)
    fig.savefig(ROOT / "exclusion.pdf", metadata={"CreationDate": None})
    plt.close(fig)


def analyse(year, data):
    rng = np.random.default_rng(year)
    rated = data.both.notna()
    out = dict(year=year, coverage=100 * data.streams[rated].sum() / data.streams.sum())
    for key, rows in (("rated", data[rated]), ("missing", data[~rated])):
        by_id = rows.groupby("id")
        out[key + "Reach"] = by_id.size().mean()
        out[key + "Days"] = rows.days.mean()
        out[key + "Streams"] = rows.streams.mean()
    df = data[rated]
    frame = df.pivot(index="id", columns="market", values="streams").fillna(0)[markets]
    x = frame.to_numpy(dtype=float)
    scores = df.drop_duplicates("id").set_index("id").loc[frame.index]
    topics = scores.loc[:, "explicitness":"territorial_identity"]
    assert topics.shape[1] == 26 and topics.notna().all().all()
    present = (x > 0).astype(int)
    for cut in (1, 2, 3):
        a, b = scores.romantic_affection >= cut, scores.heartbreak >= cut
        flag = a & b
        exclusion(present, flag.to_numpy(), cut, rng, out)
        out[f"cut{cut}"] = 100 * (overlap(x[flag]) - overlap(x[~flag]))
        if cut == 2:
            both = flag.to_numpy()
            assert (both == scores.both).all()
            out.update(
                affection=100 * overlap(x[a & ~b]),
                loss=100 * overlap(x[b & ~a]),
                neither=100 * overlap(x[~a & ~b]),
                count=both.sum(),
                total=len(x),
            )
    diff = (
        decompose(x[both], frame.index[both], year, "T", out)
        - decompose(x[~both], frame.index[~both], year, "R", out)
    ) * 100
    matrix = np.zeros((24, 24))
    matrix[left, right] = diff
    matrix += matrix.T
    selected = matrix[np.ix_(focus, focus)].sum() / 30
    all_six = sum(matrix[groups[:, i], groups[:, j]] for i, j in combinations(range(6), 2)) / 15
    omit = np.array([diff[(left != i) & (right != i)].mean() for i in range(24)])
    out.update(
        positive=(diff > 0).sum(),
        low=omit.min(),
        high=omit.max(),
        six=selected,
        below=(all_six <= selected + 1e-12).sum(),
    )
    rest = x[~both]
    draws = [overlap(rest[rng.choice(len(rest), both.sum(), replace=False)]) for _ in range(1000)]
    out["p025"], out["median"], out["p975"] = 100 * np.quantile(draws, [0.025, 0.5, 0.975])
    reach = (x > 0).sum(axis=1)
    strata = [
        (np.flatnonzero(reach[~both] == k), int(n))
        for k, n in enumerate(np.bincount(reach[both]))
        if n
    ]
    matched = [
        matched_metrics(
            rest[np.concatenate([rng.choice(pool, n, replace=False) for pool, n in strata])]
        )
        for _ in range(1000)
    ]
    for prefix, values in zip(("reach", "top10_"), np.asarray(matched).T, strict=True):
        out[prefix + "025"], out[prefix + "Median"], out[prefix + "975"] = 100 * np.quantile(
            values, [0.025, 0.5, 0.975]
        )
    for i, j in combinations(topics, 2):
        mask = (topics[i] >= 2) & (topics[j] >= 2)
        if mask.sum() >= 1000:
            rankings.append((year, i, j, mask.sum(), 100 * (overlap(x[mask]) - overlap(x[~mask]))))
    results.append(out)


if __name__ == "__main__":
    archive = pd.read_parquet(ROOT / "recordings.parquet")
    panel = archive[archive.market.isin(markets) & archive.year.between(2019, 2021)]
    rated = panel[panel.both.notna()]
    assert (
        len(panel),
        panel.id.nunique(),
        len(rated),
        rated.id.nunique(),
        rated[rated.both.astype(bool)].id.nunique(),
    ) == (133155, 50359, 98927, 38579, 4077)
    assert rated.groupby("id").both.nunique().max() == 1
    for year, data in panel.groupby("year"):
        analyse(int(year), data)
    tables = pd.DataFrame(results).set_index("year")
    ranks = pd.DataFrame(rankings, columns=["year", "first", "second", "n", "gap"])
    ranks["rank"] = ranks.groupby("year").gap.rank(ascending=False, method="min")
    print(
        tables.T.round(4).to_string(),
        ranks.groupby("year").size(),
        ranks.query("first=='romantic_affection' and second=='heartbreak'"),
    )
    tables.to_csv(ROOT / "conference-results.tsv", sep="\t")
    ranks.to_csv(ROOT / "conference-topics.tsv", sep="\t", index=False)
    pd.DataFrame(leaders, columns=["year", "group", "id", "share", "contribution"]).to_csv(
        ROOT / "conference-hits.tsv", sep="\t", index=False
    )
