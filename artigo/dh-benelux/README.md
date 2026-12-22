# What Counts as Musical Promiscuity?

**For the conference**, use the [anonymous proposal](proposal.pdf) with three figures or the [plain text](proposal.txt) with their captions. The text includes the title and subtitle on the first two lines, followed directly by the research question. Page 4 gives the stage of the research and describes the 15-minute oral presentation before the disclosure, references and anonymous CRediT statement. Keep the references with the submission. If the platform has a separate title field, move the first two lines there.

**For the research record**, the [nine-page article](article.pdf) expands the close readings, Figure 1 on the 28.10 billion streams, Figure 2 on Belgium and the Netherlands, Figure 3 on the 68-market atlas, sensitivity analyses and the reader study. It is a companion manuscript. The [conference call](https://2027.dhbenelux.org/call-for-papers/) reserves journal submissions for a separate post-conference call.

The [International Music Promiscuity Atlas](atlas.pdf) is a printable companion for the talk. Its patterned map and alphabetical tables show which songs enter or leave the selection across 68 Spotify markets. In Luxembourg, two lists of 582 and 579 track IDs share 435. Replacing one list with the other changes 291 decisions. The downloadable [market figures](evidence/atlas.csv) and [26-theme table](evidence/atlas-themes.csv) use the historical atlas coverage.

The [anonymous supplement](anonymous-supplement.zip) contains the archived prompt and schema, de-identified panel rows, market tables and a Python calculation script. Extract it and run python calculate.py to reproduce the threshold and leave-one-out results.

## Submission details

| Field | Value |
|---|---|
| Title | What Counts as Musical Promiscuity? |
| Subtitle | The Same 17%, Different Songs |
| Format | Oral presentation, 15 minutes, English, in person |
| Suggested keywords | Popular music, sexual scripts, Spotify, digital humanities, construct validity, language models |
| Length | 1,316 words including both title lines, headings, captions, format, completion statement and disclosure. Including all labels in the three figures yields 1,453. Both counts exclude references and CRediT. |
| Contributor statement | Person A contributed conceptualization, methodology, investigation, data curation, validation and writing – review & editing. Persons B and C assessed lyrics (investigation). |
| Status | Prepared locally. No account created, data uploaded or attendance pledged. |

The author reported a private extension to **16:00 CET on 22 December 2026**, taking “tomorrow” from the 21 December local request date. That is 12:00 in Brasília. The [public call](https://2027.dhbenelux.org/call-for-papers/) still gives 7 December at 23:59 CET and describes an extra week for edits to timely proposals. The public [Sciencesconf page](https://dhbenelux2027.sciencesconf.org/) does not verify an individual deadline or submission status. Only the conference system or organisers can confirm the extension.

## Local supporting material

- [Response to the scientific peer review](validation/peer-review-response.md) records the changes and links the recalculations. It applies to the proposal.

- [Review against the call](validation/review.md) links requirements, checks and outstanding conditions. Keep these notes, the scripts and the evidence directory out of the anonymous submission.
- [Research provenance](validation/provenance.md) distinguishes the archive inventory from the material used to calculate the results.
- [Reanalysis](validation/analyse.py), [independent SQL check](validation/check.py), [result tables](evidence/) and [verification results](validation/checks.json) support the numerical claims.
- [Proposal source](source/proposal.tex), [article source](source/article.tex), [layout](source/layout.tex) and bibliography files are editable LaTeX. The chart PDFs in the source directory are vector graphics.

## A 15-minute presentation

| Slide | Minutes | What to show and ask |
|---|---|---|
| 1. Two songs | 0–2 | Place “Miénteme” beside “34+35”. Paraphrase the exchange about friendship and the promise of a lifetime. Ask which encounter sounds temporary. Invite a silent choice without collecting responses. |
| 2. Two questions | 2–3 | Ask which lyric describes sex more directly. Reveal one score column at a time. Explain how the pair was chosen. |
| 3. Reading at scale | 3–5 | Follow one Spotify ID from chart entry to archived lyric and ratings. Show the cutoff at 2 and the 29.88% of streams without ratings. |
| 4. The same 17%, different songs | 5–8 | Reveal the totals before the stripes in Figure 1. Subtract the ends for the gap, then add them for the 28.10 billion streams. Remove “Miénteme” briefly to reverse the lead. Show how the near tie depends on the cutoff. |
| 5. Belgium and the Netherlands | 8–10 | Show the left panel of Figure 2. Invite a prediction before revealing the shared tracks. Explain how rarely markets reverse order. |
| 6. A librarian in Luxembourg | 10–12 | Ask how much work it takes to shorten a list by three entries. Reveal 147 removals and 144 additions. Zoom out to the atlas where each ID counts once per market. |
| 7. Returning to readers | 12–14 | Show 34 agreements in 49 cases. Set aside the 27 joint negatives to reveal seven agreements in 22. Explain why the three Gemini cases outside the panel cannot validate the estimates. |
| 8. Finding a song in the catalogue | 14–15 | Bring back the opening pair. Let “Miénteme” disappear when the search changes. Ask catalogue designers to show which works enter or leave alongside every revised total. |

## Reproduction on this workstation

Run from the repository root in PowerShell. The existing project environment supplies the analysis packages. The installed Codex runtime supplies ReportLab. The workstation supplies Cambria and Calibri. Tectonic may fetch uncached typesetting resources. No new lyrics or model requests are involved.

```powershell
$dir = 'artigo/dh-benelux'
$py = '.venv/Scripts/python.exe'
$dep = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent (Get-Command tectonic).Source))
& $py -B "$dir/validation/analyse.py"
& $py -B "$dir/validation/atlas.py"
& $py -B "$dir/validation/reviews.py"
& $py -B "$dir/validation/proposal_review.py"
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
