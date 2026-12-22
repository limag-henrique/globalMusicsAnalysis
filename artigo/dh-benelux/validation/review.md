# Submission review

**What counts as global musical promiscuity?** was checked as an English oral presentation against the [official call](https://2027.dhbenelux.org/call-for-papers/), the pasted text, the [founding statement](https://dhbenelux.org/about/founding-statement/) and the public [submission portal](https://dhbenelux2027.sciencesconf.org/). The [record of the public call](public-call.json) lists the terms checked online. The evaluation below separates manuscript requirements from decisions only an organiser or author can make.

## Screening and procedure

| Requirement | Result | Evidence or implication |
|---|---|---|
| Scope and theme | Addressed | A humanities question about sexual reputation travels from a lyric to a machine label and a public chart. The three axes meet in the choice of what visitors can challenge. |
| Disciplinary contribution | Addressed | The opening distinguishes utterance, scenario, timing and commitment. The statistical test asks what changes when those distinctions are operationalised. |
| Publics | Addressed | Page 2 uses a nearby border to test a comparison. Page 3 examines the atlas. Page 4 invites objections to specific readings. The proposed audience exercise is prospective. |
| Machines and material costs | Addressed | The proposal names the archived model and discloses generative assistance. It reports no new lyric inference and makes no estimate of environmental savings. |
| Language, category and duration | Pass | English. The first page identifies a 15-minute oral presentation. Programme chairs retain authority over format. |
| Stage of completion | Pass | Chart and atlas analyses complete. Independent multilingual validation remains open. |
| Research questions and hypothesis | Pass | Page 1 asks whether similar totals recover the same recordings and market comparisons. The exploratory hypothesis predicts movement in both directions. |
| Methods and results | Pass | Pages 1–2 report year, provider, admission criteria, coverage, thresholds, selection changes and the Belgian–Dutch comparison. Page 3 tests the findings on a wider archive and reports missingness and threshold effects. Page 4 examines disagreements. |
| Word limit | Pass | 1,331 words including titles, headings, captions, format and disclosure. Removing both title lines leaves 1,317. The count rises to 1,466 including all extracted figure text and codes. All fit 1,000–1,500 excluding references and CRediT. The plain text with the two excluded sections has 1,560 words. |
| Required bibliography and engagement | Pass | Eleven linked entries in the proposal cover theory, prior computational studies, the chart source and both songs. Each is used in the text. The article adds Dutch annotation research. [Source notes](scholarship.md) and [registry responses](doi-records.json) document the checks. |
| Optional graphics | Addressed | Three embedded vector figures explain stream composition, the Belgian–Dutch reversal and all 68 atlas markets. The proposal remains intelligible with only its captions in the text copy. The article adds three tables. The separate atlas lists all market codes and actual counts. |
| Double-blind review | Pass for delivered copies | No author name, affiliation, identifying self-reference, project URL, reader name, usernames, local file links, attachments or comments in the proposal. The project link is replaced with a bracketed description. The only live links are third-party references. |
| Contributor taxonomy | Pass | The last paragraph uses Person A and the three roles confirmed by the author. AI assistance is disclosed separately. No unconfirmed human role is assigned. |
| Other tracks | Inapplicable | Lightning talk, poster, demonstration, panel and workshop have separate lengths and programme rules. No speaker list, affiliation, workshop schedule or equipment request belongs in this anonymous oral proposal. |
| Portal and account | External | Sciencesconf requires an account. No login, form upload, update or submission occurred. The public page cannot confirm account-specific field limits. The call specifies no mandatory file template. |
| Initial deadline and revision window | Unverified exception | The published initial deadline is 7 December 2026 at 23:59 CET. The advertised extra week applies to edits of timely submissions. The author separately reports 22 December at 16:00 CET. The latter is the working deadline, with no public confirmation. |
| Acceptance and attendance | Conditional | Notification is scheduled for March 2027 and a draft programme for 14 May. At least one accepted author must register and present in person at Université libre de Bruxelles. Workshops are on 6 July and the conference runs 7–9 July 2027. No online presentation is offered for this track. |
| Publication | Conditional | The conference plans to publish accepted proposals. The journal invitation follows a separate call. The companion article has no claim of acceptance or journal compliance. |

## Review criteria and objections

**Relevance.** The question of where DH happens becomes concrete when a label changes the Belgian–Dutch comparison. The argument depends on both interpretation and computation.

**Clarity.** A subtraction and an addition use the same two exclusive groups. The first measures the net difference and the second measures how much material moves in or out. Denominators in the article distinguish all chart streams, rated streams and the selected union.

**Novelty.** Earlier work already used models to measure sexual themes. The narrower contribution is the combination of a weighted comparison of the two selections, a within-repertoire border comparison and a close reading that disputes the classifier’s apparent certainty. There is no claim of historical priority.

**Contribution.** A curator can report both the change in a headline and the material replaced by a definition. The result is reusable in other digital collections whose categories overlap. The strongest counterexample is the public use of “friends” in the opening song. It could conceal an ongoing relationship. The paper keeps that reading available.

**Limits.** The analysis does not establish how many partners a narrator has, what listeners believe, or the prevalence of any practice. Two labels from one model cannot validate each other. The review sample is purposive, the two models share no casual-sex positives in the matched sample and exact historical prompts remain uncertain. The atlas overlaps the main series. These are reasons to limit the conclusion to recorded classifications and chart circulation. No claim is made about an unbiased estimate of the world or linguistic equivalence.

## Verification completed

- The [reanalysis](analyse.py) matched all 250,021 market–year–ID rows to daily chart data and all rated vectors to the native table. The [SQL check](check.py) recomputed the central findings through a separate implementation over the reused files.
- The [recorded checks](checks.json) include 14 panel and archive checksums plus the original international atlas verified, reference links, PDF metadata, word counts and exact output hashes. The PDF and plain text matched after separating figure labels and normalising layout, punctuation, accents and hyperlink presentation. A font substitution affecting text extraction was corrected before the final run.
- The final render review covered all four proposal pages, nine article pages and three atlas pages, including the three figures, notes, page breaks, headings, references and CRediT. Tectonic reported local font configuration and absolute font paths. It produced the three PDFs with embedded fonts and no missing glyph or overfull-box warning. A second computation preserved the aggregate tables, figure files and submission text byte for byte.
- The [atlas reconstruction](atlas.py) rechecked all 26 theme counts and rates for every market, then calculated intersections from the same track identifiers. The 68 codes in the drawn map and each number in the 68 printed table rows were checked against [the calculated atlas](../evidence/atlas.csv). All rendered text and graphics were checked against the three permitted colours (#000000, #FDDA24 and #EF3340). The map uses three inks on unprinted paper and distinct hatch patterns so the bands remain legible without colour. The patterns represent disagreement between selection criteria. They do not assign moral labels to markets.
- This is an internal verification of the writing and calculations. Independent peer review, cross-language semantic validation and an external submission receipt remain separate matters.

The final reader update reconciles the two 22 December files against the prior snapshot. The printed cells of Table 3 were matched to the distinct-text matrix in the [review results](../evidence/reviews.json). The three PDFs now open with the title and subtitle, without conference branding or running heads. Colour is confined to data figures.

The 30-assessment eligibility rule limits Table 3 to two qualifying readers. Their 49 confirmed Qwen cases yield 34 agreements. The earlier archive checks include ineligible readers for provenance only.
