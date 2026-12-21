"""Text and calculations for the revised VISTA paper."""

from pathlib import Path
import pandas as pd
import numpy as np
import pymupdf as pdf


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
    summary.to_csv("decomposition.csv")
    return summary


def erase(page, y0, y1):
    page.add_redact_annot(pdf.Rect(60, y0, 534, y1))
    page.apply_redactions()


def typeset(pg, top, body, size=10.91, inset=0, gap=5, face="tiro"):
    r = pdf.Rect(70.866 + inset, top, 524.414 - inset, 790)
    free = pg.insert_textbox(r, body, fontname=face, fontsize=size, lineheight=1.24, align=3)
    assert free >= 0, (free, body)
    return 790 - free + gap


def edit(doc):
    pg = doc[0]
    erase(pg, 159, 789)
    abstract = Path("abstract.txt").read_text(encoding="utf-8-sig").strip()
    assert len(abstract.split()) <= 300
    y = 163
    for block in abstract.split("\n\n"):
        y = typeset(pg, y, block, 9.96, 14.17, 4)
    y = typeset(
        pg,
        y + 3,
        "Keywords: cultural circulation, belonging, popular music, gender representation, Europe",
        9.96,
        14.17,
        14,
        "tiit",
    )
    y = typeset(pg, y, "1     What can a shared hit connect?", 12, 0, 7, "tibo")
    for block in [
        "In 2020, Roddy Ricch's The Box and Regard's Ride It reached all 24 markets in our panel. The archived classifier rated both songs as substantial portrayals of casual sex. Only The Box also met the thresholds for explicitness and objectification. Which songs count as shared cultural references depends in part on which aspects of intimacy we examine.",
        "Simon and Gagnon (1986) distinguish cultural scenarios from the ways people negotiate intimate encounters. A song can describe a scenario without prescribing it. Research on international music flows asks which songs cross borders (Verboord and Brandellero, 2018). Studies of gender and lyrics ask how those songs portray people (Weitzer and Kubrin, 2009, Betti et al., 2023). We bring these questions together by tracing the circulation of particular portrayals.",
        "The distinction matters for belonging. Recognising a song can give strangers something to discuss even if they disagree about whose choices it acknowledges. Listening tasks can test recognition (Spivack et al., 2019), and perceived similarity in values can foster social attraction (Boer et al., 2011). Charts reveal which recordings could provide common ground for such encounters.",
        "We ask how much ten hits contribute to shared listening within one lyrical category and across all rated tracks. We then ask whether their prominence is unusual for songs with comparable reach. In 2020, those hits accounted for over three quarters of overlap within the category and nearly a tenth across all rated tracks. Removing them left a regional gap of about twelve percentage points. What did markets still share beyond the hits?",
    ]:
        y = typeset(pg, y, block)
    print("Abstract words", len(abstract.split()), "page 1 ends", y)
    assert y < 790
    pg = doc[5]
    erase(pg, 84, 430)
    y = 88
    for block in [
        "In 2020, a pair of European markets shared about fifty tracks rated for both sexual explicitness and objectification. Just ten hits supplied 77.04% of mean overlap within that category. Measured against all rated tracks, those same hits accounted for 9.81% of mean overlap. Their prominence was substantial even on this wider scale, although the peak year does not establish a lasting trend.",
        "Removing the ten leaders reduced overlap in every pair. Yet markets in the same subregion still shared about twelve percentage points more than markets in different subregions. A common set of hits coexisted with regional patterns in the remaining repertoire. Similar thematic prevalence could also conceal very different listening patterns, as Spain and Hungary illustrate.",
        "The matched catalogues suggest that comparable concentration can arise among other songs with similar reach. Classification also matters. Gemini and Qwen agreed on 94 of 98 identical texts, but 93 agreements were negative. Positive agreement was 33.3%, and only 19 matched texts belonged to the European panel. These results illustrate the limits of overall agreement (Artstein and Poesio, 2008).",
        "Social cohesion involves relationships, identification and concern for the common good (Schiefer and van der Noll, 2017). European charts reveal a shared set of sexual portrayals alongside regional differences in circulation. Whether listeners recognise the songs, interpret them alike or feel represented by them remains a question for research on reception.",
    ]:
        y = typeset(pg, y, block, gap=4)
    y = typeset(pg, y + 3, "Data and reproducibility", 11.5, 0, 5, "tibo")
    y = typeset(
        pg,
        y,
        "The accompanying files reproduce the atlas and the decomposition from aggregate data for each pair. The underlying analysis uses archived ratings. The simulations in Figure 4 and the model audit are retained from the earlier manuscript.",
        10.5,
    )
    print("discussion ends", y)
    assert y < 432


def table(pg, y, summary):
    y = typeset(
        pg,
        y,
        "Table 5. Overlap across all rated tracks and the shares attributable to the joint category and its ten leaders. The leaders are part of the category. Their shares do not add to the category shares.",
        9.9,
        gap=4,
    )

    def line(h, width):
        pg.draw_line((70.866, h), (524.414, h), width=width)

    line(y, 0.8)
    for x, label in zip([74, 201, 348, 413, 478], ["Measure", "Tracks", "2019", "2020", "2021"]):
        pg.insert_text((x, y + 11), label, fontsize=10.1, fontname="tibo")
    y += 15
    line(y, 0.4)
    for i, label in enumerate(["All rated tracks", "Joint category", "Ten leaders"]):
        pg.insert_text(
            (74, y + 12 + i * 14),
            "Mean overlap" if i == 0 else "Share of mean overlap",
            fontsize=10.1,
            fontname="tiro",
        )
        pg.insert_text((201, y + 12 + i * 14), label, fontsize=10.1, fontname="tiro")
    for x, (year, r) in zip([348, 413, 478], summary.iterrows()):
        for i, v in enumerate(r.iloc[:3]):
            pg.insert_text((x, y + 12 + i * 14), f"{v:.2%}", fontsize=10.1, fontname="tiro")
    line(y + 45, 0.8)
    return y + 55
