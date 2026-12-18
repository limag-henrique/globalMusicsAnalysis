"""Build reproducible rank coverage and market priorities without model inference."""

import ast
import json
from datetime import UTC, datetime
from pathlib import Path

import polars as pl

from chart_observatory.metadata.geography import SUBREGIONS

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "data/runtime/kworb-kaggle-20261215"
POPULATION = ROOT / "research/global_inventory/inputs_20261108/un_population_2024.json"
SLOT = ["provider", "country", "date", "rank"]
LINK = [*SLOT, "spotify_id"]
POPULOUS_MARKETS = 15


def qwen(column):
    return (
        pl.col(column).list.eval(pl.element().str.starts_with("Qwen")).list.any().fill_null(False)
    )


def publish(frame, name):
    target = RUNTIME / name
    temporary = target.with_suffix(".part")
    frame.write_csv(temporary)
    temporary.replace(target)


def main():
    for path in (*RUNTIME.glob("*.py"), *ROOT.glob("scripts/*ranked*local.py")):
        ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))

    original = pl.scan_parquet(RUNTIME / "rankings.parquet")
    analysis = pl.scan_parquet(RUNTIME / "rankings-analysis.parquet")
    delta = (
        pl.concat(
            [
                original.select(LINK).with_columns(pl.lit(1).alias("delta")),
                analysis.select(LINK).with_columns(pl.lit(-1).alias("delta")),
            ]
        )
        .group_by(LINK)
        .agg(pl.col("delta").sum())
        .filter(pl.col("delta") != 0)
    )
    mismatch_count = delta.select(pl.len()).collect().item()
    ranked = analysis.filter(pl.col("position_status") == "accepted_position")
    duplicates = (
        ranked.group_by(SLOT).len().filter(pl.col("len") != 1).select(pl.len()).collect().item()
    )
    accepted = ranked.select(pl.len()).collect().item()
    markets = ranked.select("country").unique().collect()["country"].to_list()
    population = {
        row["ISO2_code"]: float(row["TPopulation1July"])
        for row in json.loads(POPULATION.read_text(encoding="utf-8"))["rows"]
        if row["ISO2_code"] and row["TPopulation1July"]
    }
    populous = sorted(
        (code for code in markets if code in population),
        key=lambda code: (-population[code], code),
    )[:POPULOUS_MARKETS]
    market = pl.DataFrame(
        {
            "country": markets,
            "population_thousands_2024": [population.get(code) for code in markets],
            "populous_market": [code in populous for code in markets],
            "europe": ["Europe" in SUBREGIONS.get(code, "") for code in markets],
        }
    ).lazy()
    markets_ranked = ranked.join(market, on="country", how="left")
    confirmed = (pl.col("text_sha256").is_not_null() & qwen("catalog_models")) | (
        pl.col("candidate_automated_review").eq("passed").fill_null(False)
        & pl.col("candidate_duration_review").eq("duration_compatible").fill_null(False)
        & qwen("candidate_models")
    )
    coverage = (
        markets_ranked.group_by("provider", "country", "rank")
        .agg(
            pl.len().alias("accepted_positions"),
            pl.col("date").n_unique().alias("observed_dates"),
            pl.col("spotify_id").n_unique().alias("distinct_tracks"),
            confirmed.sum().alias("confirmed_positions"),
            pl.col("populous_market").first(),
            pl.col("europe").first(),
            pl.col("population_thousands_2024").first(),
        )
        .sort("provider", "country", "rank")
        .collect()
    )
    latest = pl.col("date") == pl.col("date").max().over("provider", "country")
    priorities = (
        markets_ranked.with_columns(
            latest.alias("market_latest"),
            confirmed.mean().over("provider", "country", "rank").alias("slot_coverage"),
        )
        .group_by("spotify_id")
        .agg(
            pl.col("rank").filter(pl.col("market_latest")).min().alias("current_peak"),
            pl.col("rank").min().alias("historical_peak"),
            pl.col("populous_market").any(),
            pl.col("europe").any(),
            pl.col("slot_coverage").min().alias("lowest_slot_coverage"),
            pl.col("population_thousands_2024").max(),
            pl.col("date").max().alias("last_seen"),
        )
        .sort(
            [
                "current_peak",
                "historical_peak",
                "populous_market",
                "europe",
                "lowest_slot_coverage",
                "population_thousands_2024",
                "last_seen",
                "spotify_id",
            ],
            descending=[False, False, True, True, False, True, True, False],
            nulls_last=True,
        )
        .select("spotify_id")
        .collect()
    )
    latest_checkpoints = (
        ranked.group_by("spotify_id").agg(confirmed.any().alias("confirmed")).collect()
    )
    report = {
        "checked_at_utc": datetime.now(UTC).isoformat(),
        "rank_track_differences": mismatch_count,
        "duplicate_accepted_slots": duplicates,
        "market_count": len(markets),
        "accepted_positions": accepted,
        "ranked_tracks": latest_checkpoints.height,
        "confirmed_tracks": latest_checkpoints["confirmed"].sum(),
        "priority_populous_markets": populous,
        "european_markets": sorted(
            code for code in markets if "Europe" in SUBREGIONS.get(code, "")
        ),
    }
    print(json.dumps(report), flush=True)
    report_path = RUNTIME / "ranked-hourly-audit.jsonl"
    with report_path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(report) + "\n")
    if mismatch_count or duplicates:
        raise SystemExit(1)
    publish(coverage, "rank-coverage-by-market.csv")
    publish(priorities, "ranked-market-priority.csv")


if __name__ == "__main__":
    main()
