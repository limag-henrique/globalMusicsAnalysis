"""Support the proposal revision with aggregate checks on the local source records."""

import json
from collections import Counter
from fractions import Fraction
from pathlib import Path

import pandas as pd

base = Path(__file__).resolve().parents[1]
root = base.parents[1]
evidence = base / "evidence"
paper = root / "research/article/analysis-final"
legacy = base.parent / "vista-evs-research"
downloads = Path("D:/Downloads")
recordings = pd.read_parquet(
    legacy / "recordings.parquet",
    columns=["id", "market", "year", "casual_sex", "explicitness", "streams"],
)
markets = json.loads((evidence / "results.json").read_text(encoding="utf8"))["panel_markets"]
rated = recordings[
    recordings.market.isin(markets)
    & recordings.year.between(2019, 2021)
    & recordings.explicitness.notna()
]
panel = rated.groupby("id").agg(
    casual_sex=("casual_sex", "first"),
    explicitness=("explicitness", "first"),
    streams=("streams", "sum"),
)
assert len(panel) == 57113
assert panel.streams.sum() == 320997652169
thresholds = []
for cut in (1, 2, 3):
    casual = panel.casual_sex >= cut
    explicit = panel.explicitness >= cut
    exclusive, union = casual ^ explicit, casual | explicit
    total = int(panel.streams.sum())
    casual_streams = int(panel[casual].streams.sum())
    explicit_streams = int(panel[explicit].streams.sum())
    stream_union = int(panel[union].streams.sum())
    stream_exclusive = int(panel[exclusive].streams.sum())
    thresholds.append(
        dict(
            threshold=cut,
            casual_pct=100 * casual_streams / total,
            explicit_pct=100 * explicit_streams / total,
            gap_points=100 * (casual_streams - explicit_streams) / total,
            switched_streams=stream_exclusive,
            union_streams=stream_union,
            weighted_distance_pct=100 * stream_exclusive / stream_union,
            switched_ids=int(exclusive.sum()),
            union_ids=int(union.sum()),
            equal_id_distance_pct=100 * exclusive.sum() / union.sum(),
        )
    )
assert (thresholds[1]["switched_ids"], thresholds[1]["union_ids"]) == (2680, 6531)

atlas_path = (
    root
    / "data/derived/research_quality/country-all-history-20261011-022524"
    / "unique-chart-track-market-year-source.parquet"
)
atlas = pd.read_parquet(
    atlas_path, columns=["origin_platform", "market_code", "chart_family", "chart_track_id"]
).query("origin_platform=='SPOTIFY' and chart_family in ['TOP_200','VIRAL_50']")
atlas_summary = pd.read_csv(evidence / "atlas.csv")
atlas_markets = atlas_summary.code
large_disagreement = sorted(
    atlas_summary.loc[atlas_summary.switched_union_pct >= 50, "code"].tolist()
)
assert large_disagreement == ["ID", "JP", "PH", "SG", "TW"]
assert set(markets) - set(atlas_markets) == {"HK"}
atlas_ids = set(atlas.loc[atlas.market_code.isin(atlas_markets), "chart_track_id"])
shared = len(set(panel.index) & atlas_ids)
panel_only = set(panel.index) - atlas_ids
assert len(panel_only) == 679 and set(rated.loc[rated.id.isin(panel_only), "market"]) == {"HK"}
assert panel_only <= set(
    atlas.query("market_code=='HK' and chart_family=='TOP_200'").chart_track_id
)

labels = pd.read_parquet(
    paper / "native-id-annotations.parquet",
    columns=["chart_track_id", "lyrics_hash", "casual_sex", "explicitness"],
).set_index("chart_track_id")
model_manifest = json.loads((paper / "manifest.json").read_text(encoding="utf8"))
atlas_rated = set(labels.index) & atlas_ids
assert (len(atlas_rated), len(atlas_rated - set(panel.index))) == (153501, 97067)
pairs = pd.read_csv(evidence / "pairs.csv")
assert len(pairs) == 1485
assert (pairs.C_difference * pairs.E_difference).ne(0).all(), "ties require separate reporting"
assert int(pairs.reversed_order.sum()) == 81
assert int((pairs.reversed_order & (pairs.min_abs_pp >= 1)).sum()) == 11

market_shares = pd.read_csv(evidence / "markets.csv").set_index("market")
for market in ("US", "BR"):
    assert market_shares.at[market, "streams"] > market_shares.loc[["BE", "NL"], "streams"].sum()
    assert market_shares.at[market, "C_pct"] > thresholds[1]["casual_pct"]
    assert market_shares.at[market, "E_pct"] > thresholds[1]["explicit_pct"]
unrated_stream_share = (
    100 * (market_shares.all_streams.sum() - panel.streams.sum()) / market_shares.all_streams.sum()
)
assert round(unrated_stream_share, 2) == 29.88

vertex = json.loads((downloads / "vertex 1.json").read_text("utf-8-sig"))["evaluations"]
qwen_path = downloads / "avaliacoes-comparadas-com-ia-2026-12-22T01-02-21-720Z.json"
qwen = json.loads(qwen_path.read_text("utf-8-sig"))["evaluations"]
counts = Counter(e["review"]["reviewer"] for e in vertex + qwen)
eligible = {reader for reader, count in counts.items() if count >= 30}
assert sorted(counts[reader] for reader in eligible) == [30, 32]


def eligible_entries(entries):
    return [e for e in entries if e["review"]["reviewer"] in eligible]


def confirmed_unexposed(entry):
    review = entry["review"]
    return (
        review["status"] == "scored"
        and review["identityVerdict"] == "confirmed"
        and review["aiExposed"] is False
    )


def assessment_flow(entries):
    reviews = [e["review"] for e in eligible_entries(entries)]
    scored = [review for review in reviews if review["status"] == "scored"]
    unconfirmed = [review for review in scored if review["identityVerdict"] != "confirmed"]
    return dict(
        total=len(reviews),
        abstentions=len(reviews) - len(scored),
        scored_without_confirmed_match=len(unconfirmed),
        unconfirmed_with_reported_exposure=sum(bool(review["aiExposed"]) for review in unconfirmed),
        eligible=sum(confirmed_unexposed(e) for e in eligible_entries(entries)),
    )


flow = {"Gemini": assessment_flow(vertex), "Qwen": assessment_flow(qwen)}
assert tuple(flow["Gemini"].values()) == (6, 0, 3, 1, 3)
assert tuple(flow["Qwen"].values()) == (56, 1, 6, 0, 49)


def text_matches_archive(entry, native_id):
    return (
        native_id in labels.index
        and labels.at[native_id, "lyrics_hash"] == entry["review"]["lyricsHash"]
        and entry["review"]["lyricsHash"] == entry["recording"]["lyricsHash"]
    )


direct = []
for entry in eligible_entries(vertex):
    if not confirmed_unexposed(entry):
        continue
    native_id = entry["recording"]["id"]
    if not text_matches_archive(entry, native_id):
        continue
    row = labels.loc[native_id]
    themes = ["casual_sex", "explicitness"]
    archived = [int(row[theme]) for theme in themes]
    assert archived == [entry["comparison"]["ai"][theme] for theme in themes]
    human = [entry["review"]["scores"][theme] for theme in themes]
    direct.append(
        dict(
            agrees_at_two=[v >= 2 for v in archived] == [v >= 2 for v in human],
            exact_ordinal=archived == human,
            positive_under_either=any(v >= 2 for v in archived + human),
            in_primary_panel=native_id in panel.index,
            in_atlas=native_id in atlas_rated,
        )
    )
direct_counts = {key: sum(x[key] for x in direct) for key in direct[0]}
assert len(direct) == 3 and direct_counts["agrees_at_two"] == 3
assert direct_counts["in_primary_panel"] == 0

qwen_selected = [e for e in eligible_entries(qwen) if confirmed_unexposed(e)]
native_ids = [
    e["comparison"]["provenance"]["native_recording_id"].removeprefix("SPOTIFY:")
    for e in qwen_selected
]
assert len(native_ids) == len(set(native_ids)) == 49
qwen_id_matches = sum(native_id in labels.index for native_id in native_ids)
qwen_exact_matches = sum(
    text_matches_archive(e, native_id)
    for e, native_id in zip(qwen_selected, native_ids, strict=True)
)
assert (qwen_id_matches, qwen_exact_matches) == (13, 0)
reviews = json.loads((evidence / "reviews.json").read_text(encoding="utf8"))
matrix = reviews["samples"][0]["distinct_text_matrix"]
exact = sum(matrix[i][i] for i in range(4))
any_selected = 49 - matrix[0][0]
exclusive_opportunities = sum(
    matrix[i][j] for i in range(4) for j in range(4) if i in (1, 2) or j in (1, 2)
)
assert (exact, any_selected, matrix[1][1] + matrix[2][2]) == (34, 22, 0)
conditional_agreement = Fraction(exact - matrix[0][0], any_selected)

report = dict(
    snapshot=dict(created_utc=model_manifest["created_utc"], **model_manifest["model"]),
    assessment_flow=flow,
    markets_with_disagreement_at_least_half=large_disagreement,
    unrated_stream_share=unrated_stream_share,
    thresholds=thresholds,
    atlas_overlap=dict(
        shared=shared, panel_only=len(panel_only), panel_only_market="HK", atlas_only=97067
    ),
    geography=dict(pairs=1485, reversed=81, reversed_with_one_point_margins=11),
    direct_gemini=dict(
        eligible=len(eligible_entries(vertex)), exact_confirmed=len(direct), **direct_counts
    ),
    qwen=dict(
        exact=exact,
        confirmed=49,
        jointly_negative=matrix[0][0],
        any_selected=any_selected,
        exact_given_any_selected=exact - matrix[0][0],
        pct_given_any_selected=100 * float(conditional_agreement),
        exclusive_opportunities=exclusive_opportunities,
        archived_gemini_matching_ids=qwen_id_matches,
        archived_gemini_matching_id_and_text=qwen_exact_matches,
    ),
)
(evidence / "proposal-review.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
print(json.dumps({k: report[k] for k in ("atlas_overlap", "direct_gemini", "qwen")}, indent=2))
