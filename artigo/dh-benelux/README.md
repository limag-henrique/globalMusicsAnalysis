# What counts as global musical promiscuity?

**For the conference**, use the [anonymous proposal](proposal.pdf) with three figures or the [plain text](proposal.txt) with their captions. The text includes the title and subtitle on the first two lines, followed by the format, stage, argument, disclosure, references and anonymous CRediT statement. Keep the references with the submission. If the platform has a separate title field, move the first two lines there.

**For the research record**, the [nine-page article](article.pdf) expands the close readings, Figure 1 on the 28.10 billion streams, Figure 2 on Belgium and the Netherlands, Figure 3 on the 68-market atlas, sensitivity analyses and the reader study. It is a companion manuscript. The [conference call](https://2027.dhbenelux.org/call-for-papers/) reserves journal submissions for a separate post-conference call.

The [International Music Promiscuity Atlas](atlas.pdf) is a printable companion for the talk. Its patterned map and alphabetical tables show which songs enter or leave the selection across 68 Spotify markets. In Luxembourg, two lists of 582 and 579 track IDs share 435. Replacing one list with the other changes 291 decisions. The downloadable [market figures](evidence/atlas.csv) and [26-theme table](evidence/atlas-themes.csv) use the historical atlas coverage.

## Submission details

| Field | Value |
|---|---|
| Title | What counts as global musical promiscuity? |
| Subtitle | Two ways to reach 17% on Spotify’s charts |
| Format | Oral presentation, 15 minutes, English, in person |
| Suggested keywords | Popular music, sexual scripts, Spotify, digital humanities, construct validity, language models |
| Length | 1,331 words including both title lines, headings, format, captions and disclosure. Including all labels in the three figures yields 1,466. Both counts exclude references and CRediT. |
| Contributor statement | Person A contributed conceptualization, investigation and data curation. |
| Status | Prepared locally. No account created, data uploaded or attendance pledged. |

The author reported a private extension to **16:00 CET on 22 December 2026**, taking “tomorrow” from the 21 December local request date. That is 12:00 in Brasília. The [public call](https://2027.dhbenelux.org/call-for-papers/) still gives 7 December at 23:59 CET and describes an extra week for edits to timely proposals. The public [Sciencesconf page](https://dhbenelux2027.sciencesconf.org/) does not verify an individual deadline or submission status. Only the conference system or organisers can confirm the extension.

## Local supporting material

- [Review against the call](validation/review.md) links requirements, checks and outstanding conditions. Keep these notes, the scripts and the evidence directory out of the anonymous submission.
- [Research provenance](validation/provenance.md) distinguishes the archive inventory from the material used to calculate the results.
- [Reanalysis](validation/analyse.py), [independent SQL check](validation/check.py), [result tables](evidence/) and [verification results](validation/checks.json) support the numerical claims.
- [Proposal source](source/proposal.tex), [article source](source/article.tex), [layout](source/layout.tex) and bibliography files are editable LaTeX. The chart PDFs in the source directory are vector graphics.

## A 15-minute presentation

| Elapsed time | What to show |
|---|---|
| 0–2 minutes | Present the two openings in paraphrase. Invite a silent choice about which song implies a temporary encounter. |
| 2–4 | Reveal the mirror scores. Ask what an accusation, a promise and a direct description would each count as. |
| 4–7 | Establish the 55-market denominator. Use Figure 1 to subtract, then add, the two exclusive groups. |
| 7–10 | Compare the Belgian and Dutch charts, first in full and then only on shared IDs, using Figure 2. |
| 10–12 | Turn to the patterned atlas in Figure 3. Compare Luxembourg with Singapore and ask what the number of entries hides. |
| 12–13 | Change the threshold. Explain the 30-assessment rule and the 34 agreements in 49 confirmed Qwen cases. |
| 13–15 | Return to the disputed friendship. Ask what a public catalogue should let a listener challenge. No audience data collection is planned. |

## Reproduction on this workstation

Run from the repository root in PowerShell. The existing project environment supplies the analysis packages. The installed Codex runtime supplies ReportLab. The workstation supplies Cambria and Calibri. Tectonic may fetch uncached typesetting resources. No new lyrics or model requests are involved.

```powershell
$dir = 'artigo/dh-benelux'
$py = '.venv/Scripts/python.exe'
$dep = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent (Get-Command tectonic).Source))
& $py -B "$dir/validation/analyse.py"
& $py -B "$dir/validation/atlas.py"
& $py -B "$dir/validation/reviews.py"
& "$dep/python/python.exe" -B "$dir/validation/map_figure.py"
& $py -B "$dir/validation/export.py"
Push-Location "$dir/source"
try {
    tectonic --keep-logs --outdir .. proposal.tex
    tectonic --keep-logs --outdir .. article.tex
    tectonic --keep-logs --outdir .. atlas.tex
} finally {
    Pop-Location
}
& $py -B "$dir/validation/check.py"
```

The optional [source check](validation/sources.py) contacts Crossref, DataCite and the conference site. The [inventory](validation/inventory.py) scans the live repository and reads older catalogue records. Neither is needed to reproduce the numerical tables. Rebuilding changes PDF creation timestamps. The verification script records new checksums on success. The earlier model prompts cannot be replayed exactly from the stored ratings.

## Reader update of 22 December 2026

[Table 3 in the article](article.pdf#page=8) and pages 3–4 of the proposal use the [new comparison](evidence/reviews.json). The [review script](validation/reviews.py) requires the two supplied 22 December exports and the 20 December JSON plus vertex 1.json in the local Downloads directory. Their names and hashes are in the comparison record. Raw files remain outside the anonymous materials.
