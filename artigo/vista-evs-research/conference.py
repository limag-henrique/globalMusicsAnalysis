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


def decompose(x, ids, year, label, out):
    p = shares(x)
    mass = p.mean(axis=1)
    order = np.argsort(-mass, kind="stable")
    contribution = np.sort(p, axis=1) @ np.arange(23, -1, -1) / 276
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


def exclusion(present, both, rng, out):
    n = present.sum(axis=0)
    h = present[both].sum(axis=0)
    common = (present.T @ present)[left, right]
    hits = (present[both].T @ present[both])[left, right]
    sides, draws = [], []
    for i in (left, right):
        size = n[i] - common
        sides.append((h[i] - hits) / size)
        draws.append(rng.hypergeometric(h[i], n[i] - h[i], size, size=(2000, 276)) / size)
    before = abs(h[left] / n[left] - h[right] / n[right])
    after = abs(sides[0] - sides[1])
    out.update(
        jaccard=100 * np.mean(hits / (h[left] + h[right] - hits)),
        before=100 * np.median(before),
        after=100 * np.median(after),
        wider=(after > before).sum(),
        random=100 * np.median(abs(draws[0] - draws[1]), axis=1).mean(),
    )
    ix = np.flatnonzero((left == markets.index("NL")) & (right == markets.index("RO")))[0]
    print("NL RO", [(n[j], h[j]) for j in (left[ix], right[ix])], common[ix], hits[ix])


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
    for cut in (1, 2, 3):
        a, b = scores.romantic_affection >= cut, scores.heartbreak >= cut
        flag = a & b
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
    exclusion((x > 0).astype(int), both, rng, out)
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
        overlap(rest[np.concatenate([rng.choice(pool, n, replace=False) for pool, n in strata])])
        for _ in range(1000)
    ]
    out["reach025"], out["reachMedian"], out["reach975"] = 100 * np.quantile(
        matched, [0.025, 0.5, 0.975]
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
