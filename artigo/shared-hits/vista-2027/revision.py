"""Text and calculations for the revised VISTA paper."""

import pandas as pd
import numpy as np


def decomposition(pairs):
    p = pd.read_csv("components.csv")
    index = ["year", "left", "right"]
    baseline = pairs[pairs.removal == 0].set_index(index).sort_index()
    p = p.set_index(index).sort_index()
    assert p.index.is_unique and p.index.equals(baseline.index)
    assert np.allclose(p.joint, baseline.overlap) and np.allclose(
        p.leaders_joint, baseline.top_component
    )
    assert (p.leaders_full <= p.joint_full).all() and (p.joint_full <= p.rated).all()
    assert p.stack().between(0, 1).all()
    avg = p.groupby(level=0).mean()
    summary = pd.DataFrame(
        dict(
            mean_rated_overlap=avg.rated,
            joint_share_of_rated=avg.joint_full / avg.rated,
            leaders_share_of_rated=avg.leaders_full / avg.rated,
            leaders_share_of_joint=avg.leaders_joint / avg.joint,
        )
    )
    assert np.array_equal(
        (summary * 100).round(2).values,
        [[30.62, 5.52, 2.90, 53.75], [32.18, 12.88, 9.81, 77.04], [30.90, 3.24, 1.82, 56.88]],
    )
    summary["rest_share_of_rated"] = summary.joint_share_of_rated - summary.leaders_share_of_rated
    changes = summary[["joint_share_of_rated", "leaders_share_of_rated", "rest_share_of_rated"]].diff().iloc[1:]
    assert np.allclose(changes.joint_share_of_rated, changes.leaders_share_of_rated + changes.rest_share_of_rated)
    changes["leaders_fraction_of_change"] = changes.leaders_share_of_rated / changes.joint_share_of_rated
    assert list((100 * changes.leaders_fraction_of_change).round(1)) == [93.8, 82.8]
    changes.to_csv("change.csv")
    summary.to_csv("decomposition.csv")
    return summary
