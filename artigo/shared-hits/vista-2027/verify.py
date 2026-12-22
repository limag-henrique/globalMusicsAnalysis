"""Cross-check published values against aggregate exports, without private inputs."""

from pathlib import Path

import numpy as np
import pandas as pd


def validate(regional, summary):
    r = regional.query("year==2020").set_index("group")
    within, across = r.loc["within"], r.loc["across"]
    assert [within.n, across.n] == [67, 209]
    stats = [
        within.before / across.before,
        within.after / across.after,
        within.after / within.before,
        across.after / across.before,
    ]
    assert np.allclose(stats, [1.27, 1.60, 0.57, 0.46], atol=0.005)
    credits = pd.read_csv("credits.csv").set_index("artist")
    leaders = pd.read_csv("../tables/leaders.csv").query("year==2020")
    names = leaders.artist.str.split(",").str[0]
    assert leaders.id.nunique() == 10 and len(leaders) == 10 and names.eq("Pop Smoke").sum() == 3
    assert credits.loc[names].association.value_counts().to_dict() == {"US": 9, "ES": 1}
    assert names[credits.loc[names].association.to_numpy() == "ES"].item() == "ROSALÍA"
    reads = pd.read_csv("readings.csv").set_index("sample")
    assert reads.loc["all"].tolist() == [78, 47, 30, 20, 25, 18, 7, 51]
    assert reads.loc["confirmed_no_exposure"].tolist() == [13, 13, 0, 2, 3, 2, 1, 10]
    per = pd.read_csv("periods.csv")
    assert np.allclose(
        per.query("year==2020").category_fraction, [0.157, 0.141, 0.164, 0.090], atol=0.0005
    )
    cov = pd.read_csv("coverage-check.csv").set_index("year")
    assert np.allclose(cov.rated_overlap, summary.mean_rated_overlap)
    assert (cov.unrated_overlap > cov.rated_overlap).all()
    assert np.allclose(
        cov.loc[2020, ["rated_overlap", "unrated_overlap", "all_overlap"]],
        [0.322, 0.378, 0.338],
        atol=0.0005,
    )
    b = pd.read_csv("matched.csv").set_index("year")
    assert np.allclose(b.observed, summary.leaders_share_of_joint)
    assert (b.low < b.observed).all() and (b.observed < b.high).all()
    assert np.allclose(
        b.loc[2020, ["low", "median", "high"]], [0.5049, 0.6953, 0.8174], atol=0.00005
    )
    audit = pd.read_csv("index-audit.csv").set_index("scope")
    assert audit.loc["audit"].tolist() == [98, 98, 1, 93, 0, 4]
    assert audit.loc["global"].tolist() == [94, 94, 1, 89, 0, 4]
    assert audit.loc["europe"].tolist() == [19, 19, 1, 15, 0, 3]
    body = Path("abstract.txt").read_text(encoding="utf8").strip()
    assert len(body.split()) <= 300 and "12 of 13" in body
    delta = summary.loc[2020] - summary.loc[2019]
    fraction = delta.leaders_share_of_rated / delta.joint_share_of_rated
    assert f"{fraction:.1%}" in body
    assert np.allclose(summary.joint_share_of_rated, summary.rest_share_of_rated + summary.leaders_share_of_rated)
    extra = pd.read_csv("other-themes.csv").set_index("theme")
    assert extra.observed.round(3).to_dict() == {"misogyny": .835, "sexual_agency": .722, "reciprocity": .588}
    assert (extra.observed > extra.high).sum() == 1 and extra.loc["misogyny","observed"] > extra.loc["misogyny","high"]
    assert all(
        str(x) in body
        for x in [
            "2,289 tracks for both sexual explicitness and objectification",
            f"{stats[2]:.1%} of their original overlap within the category",
            f"{stats[3]:.1%} for pairs across subregions",
            "central 95% of 5,000 simulations",
            "77.0%",
            "9.8%",
            "57.3%",
            "45.6%",
            "93.8%",
            "15.7%",
            "Nine listed a US artist first.",
            "social cohesion",
            "12.9%",
            "5.5%",
            "3.2%",
        ]
    )
    assert reads.loc["no_exposure", "readings"] == 48
    a = reads.loc["confirmed_no_exposure"]
    assert a.both_positive + a.both_negative == 12 and a.readings == 13 and a.exposed == 0
    x = pd.read_csv("monthly.csv").query("year==2020").set_index("from_month")
    assert (
        len(x) == 12
        and x.category_fraction.idxmax() == 7
        and round(100 * x.category_fraction.max(), 1) == 17.6
    )
    w = pd.read_csv("window.csv").set_index("year")
    assert w.loc[2022, "max"] == 72 and w.loc[2019:2021, "min"].min() >= 350
    g = pd.read_csv("profiles-check.csv").set_index(["market", "scope"])
    assert g.loc[("ES", "joint")].tolist() == [93, 47, 10] and g.loc[("RO", "joint")].tolist() == [
        221,
        12,
        156,
    ]
    for country in ["ES", "RO"]:
        for key in ["misogyny", "sexual_agency"]:
            row = g.loc[(country, "rated")]
            assert np.isclose(
                row[key] / row.n, pd.read_csv("atlas.csv").set_index("market").at[country, key]
            )
    assert (cov.rated_overlap < cov.all_overlap).all()
    print("Aggregate checks passed.", len(body.split()), "abstract words")
