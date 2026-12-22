"""Check the cited DOI metadata and the public call independently of submission."""

import datetime
import json
import re
import time
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

base = Path(__file__).resolve().parents[1]
cites = (base / "source/article-references.tex").read_text(encoding="utf8")
dois = re.findall(r"\\doi\{([^}]*)\}", cites)


def resolve(doi):
    datacite = doi.startswith(("10.5281", "10.48550"))
    domain = "https://api.datacite.org/dois/" if datacite else "https://api.crossref.org/works/"
    r = httpx.get(domain + doi, timeout=23, follow_redirects=True)
    r.raise_for_status()
    if datacite:
        z = r.json()["data"]["attributes"]
        return dict(
            doi=doi,
            url=domain + doi,
            title=z["titles"][0]["title"],
            authors=[x["name"] for x in z["creators"]],
            year=z["publicationYear"],
        )
    z = r.json()["message"]
    return dict(
        doi=doi,
        url=domain + doi,
        title=z["title"][0],
        authors=[x.get("family", x.get("name")) for x in z["author"]],
        year=z["published"]["date-parts"][0][0],
        pages=z.get("page"),
    )


records = []
for doi in dois:
    for attempt in range(3):
        try:
            records.append(resolve(doi))
            break
        except httpx.HTTPError:
            if attempt == 2:
                raise
            time.sleep(5 + attempt * 6)
    time.sleep(1.1)
for r in records:
    print(r["year"], r["title"][:65], r["authors"], r.get("pages"))
(base / "validation/doi-records.json").write_text(
    json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
)
url = "https://2027.dhbenelux.org/call-for-papers/"
page = httpx.get(url, timeout=20, follow_redirects=True)
page.raise_for_status()
plain = " ".join(BeautifulSoup(page.text, "html.parser").stripped_strings)
tokens = [
    "7 December 2026",
    "23:59 CET",
    "1000 and 1500",
    "15 minutes",
    "CRediT",
    "relevance, clarity, novelty, and contribution",
    "double-blind",
    "in person",
    "anonymized",
    "Sciencesconf",
    "journal",
    "stage of completion",
    "hypotheses",
    "bibliography",
    "English",
    "7-9 July 2027",
]
checks = {k: k.casefold() in plain.casefold() for k in tokens}
print(checks)
(base / "validation/public-call.json").write_text(
    json.dumps(
        dict(
            url=url,
            checked_utc=datetime.datetime.now(datetime.UTC).isoformat(),
            matches=checks,
        ),
        ensure_ascii=False,
        indent=2,
    )
    + "\n",
    encoding="utf8",
)
