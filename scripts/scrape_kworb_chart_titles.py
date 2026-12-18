"""Collect the latest dated daily or weekly Spotify charts linked by Kworb."""

import argparse
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup, SoupStrainer
from scrape_youtube_chart_titles import OUTPUT, save_capture


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--countries", default="AD,BG,GR,LT,LV,MA,SK")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--frequency", choices=("daily", "weekly"), default="daily")
    args = parser.parse_args()
    frequency = args.frequency
    weekly = frequency == "weekly"
    provider = "KWORB_SPOTIFY_WEEKLY_WEB" if weekly else "KWORB_SPOTIFY_WEB"
    wanted = None if args.countries == "all" else set(args.countries.split(","))
    args.output.mkdir(parents=True, exist_ok=True)
    with httpx.Client(
        trust_env=False, timeout=20, follow_redirects=True, limits=httpx.Limits(max_connections=2)
    ) as client:
        index = client.get("https://kworb.net/spotify/")
        index.raise_for_status()
        links = BeautifulSoup(index.text, "html.parser", parse_only=SoupStrainer("a"))
        urls = {}
        for a in links.select("a[href]"):
            url = urljoin(str(index.url), a["href"])
            match = re.fullmatch(
                rf"https://kworb\.net/spotify/country/([a-z]{{2}}|global)_{frequency}\.html", url
            )
            if match and (wanted is None or match[1].upper() in wanted):
                urls[match[1].upper()] = url

        def collect(pair):
            country, url = pair
            response = client.get(url)
            if response.status_code == 404:
                return {"country": country, "status": "NO_CURRENT_CHART", "url": url}
            response.raise_for_status()
            period = re.search(
                rf"Spotify {frequency.title()} Chart[^\n]*?(\d{{4}}/\d{{2}}/\d{{2}})",
                response.text,
            )
            if not period:
                raise ValueError(f"missing source date for {country}")
            end = datetime.strptime(period[1], "%Y/%m/%d").date()
            start = end - timedelta(days=6) if weekly else end
            table = BeautifulSoup(
                response.text, "html.parser",
                parse_only=SoupStrainer("table", id=f"spotify{frequency}"),
            )
            rows = []
            missing = []
            for tr in table.select("tr"):
                cells = tr.find_all("td", recursive=False)
                if not cells:
                    continue
                rank = int(cells[0].get_text(strip=True))
                track = tr.select_one('a[href*="/track/"]')
                title = track.get_text(" ", strip=True) if track else ""
                if not title:
                    missing.append(rank)
                    continue
                artists = [a.get_text(" ", strip=True) for a in tr.select('a[href*="/artist/"]')]
                native = str(track.get("href")).rsplit("/", 1)[-1].removesuffix(".html")
                rows.append(
                    {
                        "rank": rank,
                        "title": title,
                        "artist": ", ".join(artists),
                        "native_id": native,
                    }
                )
            _, count = save_capture(
                {
                    "provider": provider,
                    "country_code": country,
                    "source_url": url,
                    "period_start": start.isoformat(),
                    "period_end": end.isoformat(),
                    "rows": rows,
                    "missing_title_positions": missing,
                },
                args.output,
                historical_window=False,
            )
            return {"country": country, "date": end.isoformat(), "titles": count}

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(collect, sorted(urls.items())))
    print(
        json.dumps(
            {
                "snapshots": results,
                "unavailable": sorted(wanted - urls.keys()) if wanted is not None else [],
                "coverage_type": "DATED_CURRENT_SNAPSHOT_NOT_ANNUAL",
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
