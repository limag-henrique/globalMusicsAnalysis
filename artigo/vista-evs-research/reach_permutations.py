"""Reach-stratified randomisation, audit coverage and blinded follow-up sample."""

import numpy as np
import pandas as pd
from conference import ROOT, left, markets, right


def simulate(data, year, audited):
    rng = np.random.default_rng(10000 + year)
    ids = data.drop_duplicates("id").set_index("id").sort_index()
    x = (
        data.pivot(index="id", columns="market", values="days")
        .reindex(index=ids.index, columns=markets)
        .notna()
        .to_numpy(dtype=float)
    )
    reach = x.sum(1).astype(int)
    y = ids.both.to_numpy(dtype=bool)
    n = x.sum(0)
    common = (x.T @ x)[left, right]

    def distances(sample):
        h = sample.sum(0)
        c = (sample.T @ sample)[left, right]
        before = abs(h[left] / n[left] - h[right] / n[right])
        after = abs((h[left] - c) / (n[left] - common) - (h[right] - c) / (n[right] - common))
        return 100 * before, 100 * after

    before, after = distances(x[y])
    pools = [
        (np.flatnonzero(reach == k), int(count))
        for k, count in enumerate(np.bincount(reach[y]))
        if count
    ]
    draws = np.empty((10000, 2))
    for i in range(len(draws)):
        # Sampling the positive IDs uniformly is equivalent to shuffling binary labels.
        selected = np.concatenate([rng.choice(pool, m, replace=False) for pool, m in pools])
        if i == 0:
            assert np.array_equal(np.bincount(reach[selected]), np.bincount(reach[y]))
        a, b = distances(x[selected])
        draws[i] = np.median(a), np.median(b)
    change = draws[:, 1] - draws[:, 0]
    observed = np.median(after) - np.median(before)
    use = ids.index.isin(audited)
    exposed = np.any(x[use][:, left] != x[use][:, right], axis=0)
    if year == 2021:
        assert sorted(reach[use]) == [23] + [24] * 7
        assert exposed.sum() == 23
        assert ids.index[use & (reach == 23)].item() == "5CZ40GBx1sQ9agT82CLQCT"
        check = pd.read_table(ROOT / "exclusion-2021.tsv")
        assert np.allclose(before, check.before) and np.allclose(after, check.after)
        sample_for_review(ids, x)
    return dict(
        year=year,
        within_before=(before <= 1).sum(),
        within_after=(after <= 1).sum(),
        stayed=((before <= 1) & (after <= 1)).sum(),
        entered=((before > 1) & (after <= 1)).sum(),
        exposed=exposed.sum(),
        observed=observed,
        sim_before=np.median(draws[:, 0]),
        sim_after=np.median(draws[:, 1]),
        lower=np.quantile(change, 0.025),
        median=np.median(change),
        upper=np.quantile(change, 0.975),
        ge=(change >= observed).sum(),
    )


def sample_for_review(ids, x):
    rng = np.random.default_rng(20211220)
    nl, ro = (x[:, markets.index(code)].astype(bool) for code in ("NL", "RO"))
    blocks = []
    for market, exclusive in (("NL", nl & ~ro), ("RO", ro & ~nl)):
        for positive in (True, False):
            pool = ids.index[exclusive & (ids.both == positive)]
            selected = rng.choice(pool, 40, replace=False)
            blocks.append(
                pd.DataFrame(
                    dict(
                        id=selected,
                        market=market,
                        positive=positive,
                        population=len(pool),
                        weight=len(pool) / 40,
                    )
                )
            )
    sample = pd.concat(blocks, ignore_index=True)
    assert sample.id.is_unique
    sample.to_csv(ROOT / "exclusive-key.tsv", sep="\t", index=False)
    for r in (1, 2):
        form = ids.loc[rng.permutation(sample.id), ["track_title", "artist"]].copy()
        for col in [
            "verified_version",
            "text_hash",
            "affection",
            "heartbreak",
            "uncertain",
            "notes",
        ]:
            form[col] = ""
        form.to_csv(ROOT / f"exclusive-reader-{r}.tsv", sep="\t", encoding="utf-8-sig")


if __name__ == "__main__":
    df = pd.read_parquet(ROOT / "recordings.parquet")
    panel = df[df.year.between(2019, 2021) & df.market.isin(markets) & df.both.notna()]
    audited = pd.read_table(ROOT / "audit-scores.tsv").dropna(subset=["Vertex"]).id.unique()
    table = pd.DataFrame(
        [simulate(data, int(year), audited) for year, data in panel.groupby("year")]
    )
    print(table.round(5).to_string(index=False))
    table.to_csv(ROOT / "reach-permutations.tsv", sep="\t", index=False)
