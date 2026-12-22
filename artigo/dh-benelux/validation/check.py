"""Independent SQL reconstruction from the precomputed panel and native scores. Run after export."""

import hashlib
import itertools
import json
import re
import sqlite3
import unicodedata
from pathlib import Path

import pandas as pd
import pymupdf as pdf

base = Path(__file__).resolve().parents[1]
root = base.parents[1]
v = base / "validation"
e = base / "evidence"
prev = root / "artigo/vista-evs-research"
cache = json.loads((e / "inputs.json").read_text(encoding="utf8"))["sha256"]


def sha(p):
    with p.open("rb") as h:
        return hashlib.file_digest(h, "sha256").hexdigest()


for k, expected in cache.items():
    assert sha(root / k) == expected, k
conn = sqlite3.connect(":memory:")


def load(name, frame):
    frame.to_sql(name, conn, index=False)


def run(sql):
    return conn.execute(sql).fetchall()


load(
    "chart",
    pd.read_parquet(prev / "recordings.parquet", columns=["market", "id", "year", "streams"]),
)
load("source", pd.read_csv(prev / "markets.csv")[["market", "year", "dates", "rated", "ids"]])
load(
    "label",
    pd.read_parquet(
        root / "research/article/analysis-final/native-id-annotations.parquet",
        columns=[
            "chart_track_id",
            "casual_sex",
            "explicitness",
            "romantic_affection",
            "infidelity",
            "objectification",
            "lyrics_hash",
        ],
    ),
)
conn.executescript("""
create temp table panel as select market from source where year in (2019,2020,2021) group by market
having count(distinct year)=3 and min(dates)>=350 and min(rated)>=300 and min(2*rated-ids)>=0;
create temp table frame as select * from chart join panel using(market)
where year in(2019,2020,2021);
create temp table rated as select market,year,id,streams,casual_sex c,explicitness x,
romantic_affection a,infidelity i,
objectification o,lyrics_hash h from frame join label on frame.id=label.chart_track_id;
create temp table ids as select id,c,x,a,i,o,h,sum(streams) w from rated group by id;
""")
assert run("select count(distinct market),count(*),count(distinct id),sum(streams) from frame") == [
    (55, 250021, 77171, 457777443918)
]
assert run("select count(*),count(distinct h),sum(w) from ids") == [(57113, 55719, 320997652169)]
assert run("select c>=2,x>=2,count(*),sum(w),sum(a>=2) from ids group by 1,2 order by 1,2") == [
    (0, 0, 50582, 251570374728, 18087),
    (0, 1, 1237, 13970307608, 454),
    (1, 0, 1443, 14133845617, 272),
    (1, 1, 3851, 41323124216, 245),
]
assert run("select sum(i>=2),sum(o>=2) from ids where c>=2") == [(726, 3011)]
assert run("select count(*) from ids where c>=2 and x<2 and w>163538009") == [(16,)]
assert run(
    "select count(*) from (select h from ids group by h having count(distinct(2*(c>=2)+(x>=2)))>1)"
) == [(11,)]


def rates(rule="2", where="1"):
    return run(f"""select sum(streams*(c>={rule})),sum(streams*(x>={rule})),sum(streams),
    sum(streams*((c>={rule})!=(x>={rule}))),sum(streams*((c>={rule}) or (x>={rule}))) 
    from rated where {where}""")[0]


def measures(values):
    a, b, d, z, u = values
    return [
        round(k, 2) for k in (100 * a / d, 100 * b / d, 100 * (a - b) / d, 100 * z / d, 100 * z / u)
    ]


assert [measures(rates(t)) for t in (1, 2, 3)] == [
    [33.36, 31.54, 1.82, 10.39, 27.59],
    [17.28, 17.23, 0.05, 8.76, 40.48],
    [5.01, 3.36, 1.65, 3.41, 57.90],
]
assert [measures(rates(where=f"year={t}")) for t in (2019, 2020, 2021)] == [
    [18.73, 17.21, 1.52, 8.95, 39.87],
    [17.92, 18.53, -0.62, 8.25, 36.91],
    [15.51, 16.03, -0.52, 9.07, 44.64],
]
mc = run(
    "select market,sum(streams*(c>=2))*100.0/sum(streams),sum(streams*(x>=2))*100.0/sum(streams) "
    "from rated group by market"
)
distances = [(a[1] - b[1], a[2] - b[2]) for a, b in itertools.combinations(mc, 2)]
assert sum(x > y for k, x, y in mc) == 23
assert [
    (len(q), sum(x * y < 0 for x, y in q))
    for q in [distances, [(x, y) for x, y in distances if min(abs(x), abs(y)) >= 1]]
] == [(1485, 81), (1299, 11)]
cross = (
    "select id from rated where market in ('BE','NL') group by id having count(distinct market)=2"
)
assert len(run(cross)) == 1811
assert [
    measures(rates(where=f"market='{k}'" + part))[:2]
    for k in ("BE", "NL")
    for part in ("", f" and id in ({cross})", f" and id not in ({cross})")
] == [[8.35, 8.89], [8.47, 8.49], [7.87, 10.49], [9.36, 8.39], [8.02, 7.67], [13.22, 10.48]]
hh = pd.read_table(prev / "all-reviews.tsv").query("current and topic=='casual_sex'")
assert (len(hh), hh.item.nunique(), hh.reader.nunique()) == (118, 77, 7)
hh = hh.query("model=='Vertex' and identity=='confirmed' and exposed==False")
assert len(hh) == 13 and hh.item.nunique() == 13
models = pd.read_csv(prev / "matched-models.csv").set_index("topic")
assert models.loc["casual_sex", ["vertex_yes", "qwen_yes", "both_yes", "both_no"]].tolist() == [
    0,
    5,
    0,
    93,
]
assert models.loc["explicitness", ["vertex_yes", "qwen_yes", "both_yes", "both_no"]].tolist() == [
    3,
    9,
    3,
    89,
]
assert run(
    "select count(distinct market),sum(streams),c,x from rated where id='0cOa970mzTWAxKtltpkpLc'"
) == [(15, 258829726, 3, 0)]
assert run(
    "select count(distinct market),sum(streams),c,x from rated where id='6Im9k8u9iIzKMrmV7BWtlF'"
) == [(55, 408960766, 0, 3)]
assert measures(rates(where="id!='0cOa970mzTWAxKtltpkpLc'"))[2] == -0.03
assert measures(rates(where="id!='6Im9k8u9iIzKMrmV7BWtlF'"))[2] == 0.18
A, B, D, Z, U = rates()
T = 457777443918
assert (A - B, Z, U) == (163538009, 28104153225, 69427277441)
assert [round(100 * x / y, 2) for x, y in [(Z, T), (Z + T - D, T), (A - B, T - D), (D, T)]] == [
    6.14,
    36.02,
    0.12,
    70.12,
]
assert all(json.loads((v / "public-call.json").read_text(encoding="utf8"))["matches"].values())
plain = (base / "proposal.txt").read_text(encoding="utf8")
body, refs = plain.split("\nReferences\n")
wordcount = len(body.split())
assert 1000 <= wordcount <= 1500
assert 1000 <= len("\n".join(body.splitlines()[2:]).split()) <= 1500
opening = body.splitlines()[3]
assert opening.startswith("Can we find songs about casual sex")
assert (
    "15-minute oral presentation" in body and "chart analysis, atlas and pilot are complete" in body
)
assert (
    body.count("Person A") == 1
    and "Person A directed the research and revision, verified calculations against archived inputs"
    in body
)
assert refs.count("Person A") == 1 and "validation and writing – review & editing" in refs
assert all(
    t in body
    for t in [
        "expect only partial overlap",
        "Drucker 2011",
        "Next, we will sample lyrics in several languages",
        "Jaccard distance",
        "Membership disagreement (%)",
        "69.39%",
        "29.88%",
        "three of six Gemini assessments for unconfirmed recording matches, "
        "including one with prior exposure to the score",
        "one abstention and six unconfirmed matches",
        "49 of 56 assessments qualified",
        "total across both models to 52",
        "East or Southeast Asia",
        "Unframed spaces have no estimate",
        "Our October 2026 archive",
        "primary Gemini panel",
        "independently",
        "without seeing",
        "public and heritage",
        "takes responsibility for the analysis, figures and text",
        "31.82%",
        "All three fell outside the main sample",
        "Hong Kong accounts for all 679 panel IDs absent from the atlas",
        "41.04%",
        "17.28%",
        "17.23%",
        "28.10 billion",
        "40.48%",
        "1,811",
        "70.12%",
        "6.14%",
        "17%",
        "Miénteme",
        "34+35",
        "model or transcription errors",
        "AI assistant",
    ]
)


def normalize(x):
    return re.sub(r"[^a-z0-9%]", "", unicodedata.normalize("NFKD", x).lower())


denied = re.compile(
    r"promiscuidademusical|marco\b|\b[a-z]:[\\/]|file://|github\.com|@\w+\.\w+|orcid"
    r"|private-key|vertex_1|qwen.*\.json"
    r"|insert name|TBD|TODO|university of(?! Chicago Press)|affiliation|DRAFT ONLY",
    re.I,
)
assert not denied.search(plain)
records = json.loads((v / "doi-records.json").read_text(encoding="utf8"))
titles = {z["doi"]: normalize(z["title"]) for z in records}
review = json.loads((e / "reviews.json").read_text(encoding="utf8"))
for fname, digest in review["sources"].items():
    assert sha(Path("D:/Downloads") / fname) == digest
matrix = review["samples"][0]["distinct_text_matrix"]
assert sum(map(sum, matrix)) == 49 and sum(matrix[j][j] for j in range(4)) == 34
assert matrix[3] == [8, 2, 0, 7]
assert "34 of 49" in body
assert "Persons B and C" in refs
peer = json.loads((e / "proposal-review.json").read_text(encoding="utf8"))
assert peer["direct_gemini"]["agrees_at_two"] == 3
flow = peer["assessment_flow"].values()
assert sum(round_["total"] for round_ in flow) == 62
assert sum(round_["scored_without_confirmed_match"] for round_ in flow) == 9
assert sum(round_["abstentions"] for round_ in flow) == 1
assert sum(round_["eligible"] for round_ in flow) == 52
assert peer["markets_with_disagreement_at_least_half"] == ["ID", "JP", "PH", "SG", "TW"]
assert peer["direct_gemini"]["in_primary_panel"] == 0
assert peer["qwen"]["exclusive_opportunities"] == 7
assert peer["qwen"]["archived_gemini_matching_id_and_text"] == 0
assert peer["atlas_overlap"]["panel_only"] == 679
assert peer["atlas_overlap"]["panel_only_market"] == "HK"
for row in peer["thresholds"]:
    columns = [
        str(row["threshold"]),
        f"{row['casual_pct']:.2f}%",
        f"{row['explicit_pct']:.2f}%",
        f"{row['gap_points']:.2f}",
        f"{row['weighted_distance_pct']:.2f}%",
    ]
    assert "  ".join(columns) in body
assert f"{peer['thresholds'][1]['equal_id_distance_pct']:.2f}%" in body
report = {"confirmed_reviews": 49, "reviewed_texts": 49, "matching_categories": 34}
for name, n, refcount in [("proposal", 4, 13), ("article", 9, 12), ("atlas", 3, 2)]:
    path = base / (name + ".pdf")
    doc = pdf.open(path)
    assert (
        len(doc) == n
        and not doc.metadata["author"]
        and not doc.embfile_count()
        and not doc.get_xml_metadata()
    )
    assert not denied.search(str(doc.metadata))
    palette = {"000000", "FDDA24", "EF3340"}
    drawn = {
        "".join(f"{round(value * 255):02X}" for value in mark[key])
        for page in doc
        for mark in page.get_drawings()
        for key in ("color", "fill")
        if mark[key]
    }
    printed = {
        f"{span['color']:06X}"
        for page in doc
        for block in page.get_text("dict")["blocks"]
        for line in block.get("lines", [])
        for span in line["spans"]
    }
    assert drawn == palette and printed.issubset(palette)
    alltext = ""
    urls = set()
    for page in doc:
        text = page.get_text()
        alltext += text
        assert (
            not denied.search(text)
            and "\ufffd" not in text
            and "ϐ" not in text
            and len(text.split()) > 260
        )
        assert all(
            w[0] > 54 and w[2] < 542 and w[1] > 30 and w[3] < 822 for w in page.get_text("words")
        )
        assert not list(page.annots())
        urls.update(link["uri"] for link in page.get_links() if "uri" in link)
    assert len(urls) == refcount and all(
        s.startswith(
            (
                "https://doi.org/",
                "https://www.youtube.com/watch?v=",
                "https://www.kaggle.com/datasets/",
                "https://anonymous.4open.science/r/DH-Benelux-182F/",
                "https://dhq-static.digitalhumanities.org/pdf/000091.pdf",
            )
        )
        for s in urls
    )
    assert all(doc.extract_font(font[0])[3] for p in doc for font in p.get_fonts())
    assert "DH Benelux 2027" not in alltext and "Music and digital humanities" not in alltext
    if name == "article":
        page = doc[7].get_text()
        for category, row in zip(
            ["Neither", "Explicit only", "Casual only", "Both"], matrix, strict=True
        ):
            assert "\n".join([category] + list(map(str, row + [sum(row)]))) in page
    plots = {}
    map_file = "proposal-map" if name == "proposal" else "atlas-map"
    for plot in [map_file] if name == "atlas" else ["volumes", "markets", map_file]:
        with pdf.open(base / "source" / (plot + ".pdf")) as fig:
            plots[plot] = fig[0].get_text().strip()
            assert plots[plot] in alltext
    assert "International Music Promiscuity Atlas" in alltext
    assert "40.08%" in alltext
    if name == "atlas":
        from collections import Counter

        atlas_data = pd.read_csv(e / "atlas.csv")
        assert len(atlas_data) == 68
        printed = Counter(plots["atlas-map"].splitlines()[:68])
        assert printed == Counter(atlas_data.code)
        table = "\n".join(page.get_text() for page in list(doc)[1:])
        for r in atlas_data.itertuples():
            numbers = [f"{r.rated:,}", f"{r.coverage_pct:.1f}"] + [
                f"{z:,}" for z in [r.C, r.E, r.both, r.switched, r.selected]
            ]
            numbers.append(f"{r.switched_union_pct:.2f}")
            assert "\n".join([r.code, r.name] + numbers) in table, r.code
        audit = json.loads((e / "atlas-audit.json").read_text(encoding="utf8"))
        assert sha(root / audit["source"]) == audit["sha256"] and audit["tested_cells"] == 1768
        atlas_log = base / "atlas.log"
        if atlas_log.exists():
            assert not re.search(
                r"Overfull|Missing character", atlas_log.read_text(encoding="utf8")
            )
        report[name] = dict(
            pages=n,
            reference_links=len(urls),
            sha256=sha(path),
            map_codes=len(printed),
            lookup_rows_verified=len(atlas_data),
            theme_counts_checked=audit["tested_cells"],
        )
        continue
    assert alltext.count("CRediT") == 1
    main, reftext = alltext.split("References\n")
    assert reftext.count("Person A") == 1
    assert main.count("Person A") == int(name == "proposal")
    for link in urls:
        if "doi.org" in link:
            doi = link[16:]
            assert titles[doi] in normalize(reftext), doi
    if name == "proposal":
        assert set(re.findall(r"https://[^\s)]+", refs)) == urls
        actual = "".join("\n".join(p.get_text().splitlines()[:-1]) for p in doc)
        with_labels = len(actual.split("References\n")[0].split())
        assert 1000 <= with_labels <= 1500
        for plot in plots.values():
            actual = actual.replace(plot, "")
        assert normalize(actual.split("References\n")[0]) == normalize(body)
        assert normalize(actual.split("References\n")[1]) == normalize(
            re.sub(
                r"https://doi.org/",
                "doi",
                re.sub(r"\(https://(?!doi\.org/)[^\s)]+\)", "", refs),
            )
        )
    else:
        for s in [
            "28,104,153,225",
            "163,538,009",
            "11,727,909",
            "57,113",
            "77,171",
            "1,811",
            "6,165",
            "3,494",
            "2,633",
            "2,644",
            "14.13",
            "13.97",
            "55,719",
            "40.48%",
            "17.28%",
            "17.23%",
        ]:
            assert s in main, s
    log = base / (name + ".log")
    if log.exists():
        assert not re.search(
            r"Overfull|Missing character|undefined references",
            log.read_text(encoding="utf8", errors="replace"),
        )
    report[name] = dict(pages=n, reference_links=len(urls), sha256=sha(path))
report.update(
    colours_verified=sorted(palette),
    proposal_words=wordcount,
    proposal_including_graphic_labels=with_labels,
    proposal_without_titles=len("\n".join(body.splitlines()[2:]).split()),
    proposal_all_words_including_references_and_credit=len(plain.split()),
    text_sha256=sha(base / "proposal.txt"),
    input_checksums=len(cache),
    sql_reconstruction="passed",
    pdf_text_matches_plain="passed",
    pdf_metadata_and_links="passed",
)
(v / "checks.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
print(json.dumps(report, indent=2))
