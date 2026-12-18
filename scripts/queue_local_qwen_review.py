"""Build a read-only triage queue, without exposing lyrics or applying corrections."""

import csv
import json
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import median

from classify_imported_lyrics_local import CATALOG, OUTPUT, TOPICS, has_valid_checkpoint, read_only
from report_local_lyric_classification import CSV_PATH, atomic_write

DEST = OUTPUT / "multi-qwen-audit"
ABSENCE = re.compile(
    r"^\s*(?:sem evidência(?: textual)?(?:[.!?]|$)|não há evidência(?: textual)?(?:[.!?]|$)"
    r"|no (?:textual )?evidence(?:[.!?]|$)|no supporting (?:lyric )?evidence(?:[.!?]|$)"
    r"|sin evidencia(?: textual)?(?:[.!?]|$)|no hay evidencia(?: textual)?(?:[.!?]|$))",
    re.IGNORECASE,
)
DENIED_TOPIC = {
    "antisocial.weapons.intensity": (
        r"armas?(?:\s+(?:literais|explícitas?))?|weapons?|armas? de fuego"
    ),
    "material_status.money_reference": r"dinheiro|money|dinero",
    "relationships.reciprocity": r"reciprocidade(?:\s+(?:clara|demonstrada))?|reciprocity",
}
RARITY_PERCENT = 2
FIELDS = ("song_id", "text_sha256", "profile_id", "request_id", "topic", "score", "reason_codes")
HUMAN_V1 = Path(__file__).resolve().parents[1] / "research/article/human-evaluation-v1"


def historical_dimension(topic):
    if topic.endswith(".intensity"):
        return topic.split(".")[-2]
    return {"sexuality.sexual_explicitness": "explicitness"}.get(topic, topic.split(".")[-1])


def load_human_v1():
    scores = defaultdict(list)
    summary_path = HUMAN_V1 / "summary.json"
    scores_path = HUMAN_V1 / "scores.csv"
    if not summary_path.is_file() or not scores_path.is_file():
        return scores, set()
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    with scores_path.open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            if (
                row["ai_exposed"] == "False" and row["identity_verdict"] == "confirmed"
                and row["rubric_version"] == "lyrics-classification-v1" and row["human_score"]
            ):
                key = (f"SPOTIFY:{row['recording_id']}", row["lyrics_sha256"], row["dimension"])
                scores[key].append(int(row["human_score"]))
    return scores, set(summary["confirmed_unexposed_historical_gaps_ge_2"])


def explicitly_denied(topic, justification):
    if ABSENCE.match(justification):
        return True
    target = DENIED_TOPIC.get(topic)
    if not target:
        return False
    return bool(
        re.search(
            rf"(?:^|[.,;]\s*)(?:não (?:há\s+)?|no\s+|sem\s+)(?:{target})\s*[.!?]?$",
            justification,
            re.IGNORECASE,
        )
    )


def run():
    with read_only(CATALOG) as catalog:
        current_text = {
            song: json.loads(raw).get("text_sha256")
            for song, raw in catalog.execute("SELECT id,result FROM songs WHERE result IS NOT NULL")
        }
    with read_only(OUTPUT / "assessments.sqlite") as checkpoint:
        profiles = {}
        for profile, raw in checkpoint.execute("SELECT id,definition FROM profile"):
            definition = json.loads(raw)
            if (
                definition["model_id"].startswith("Qwen")
                and definition["configuration"]["generation"].get("wire_format")
                == "named-topics-v1"
            ):
                profiles[profile] = definition["model_id"]
        saved = {}
        for profile, song, digest, outcome, attempts, raw in checkpoint.execute(
            """SELECT profile_id,song_id,text_sha256,outcome,attempts,response
            FROM assessment ORDER BY rowid"""
        ):
            if profile in profiles and digest and current_text.get(song) == digest and raw:
                saved[song] = (profile, digest, outcome, attempts, raw)
    accepted = {}
    invalid = 0
    highs = Counter()
    for song, (profile, digest, outcome, attempts, raw) in saved.items():
        if not has_valid_checkpoint((outcome, attempts, raw)):
            invalid += 1
            continue
        if outcome != "classified":
            continue
        response = json.loads(raw)
        accepted[song] = (profile, digest, response)
        highs.update(k for k, v in response["topics"].items() if v["score"] == 3)

    snapshot = Counter()
    with CSV_PATH.open(encoding="utf-8-sig", newline="") as file:
        for row in csv.DictReader(file):
            if row["outcome"] != "classified":
                continue
            found = accepted.get(row["song_id"])
            if not found:
                snapshot["not_in_current_checkpoint"] += 1
                continue
            profile, digest, response = found
            if (row["profile_id"], row["text_sha256"], row["request_id"]) != (
                profile,
                digest,
                response["request_id"],
            ):
                snapshot["different_checkpoint_version"] += 1
            elif any(row[topic] != str(response["topics"][topic]["score"]) for topic in TOPICS):
                snapshot["score_mismatch_same_request"] += 1
            else:
                snapshot["matching"] += 1

    denominator = len(accepted)
    rare = {topic for topic, count in highs.items() if count * 100 <= RARITY_PERCENT * denominator}
    records = []
    reasons = Counter()
    human_scores, historical_priority = load_human_v1()
    for song, (profile, digest, response) in accepted.items():
        for topic, value in response["topics"].items():
            score = value["score"]
            reason = []
            if score > 0 and explicitly_denied(topic, value["justification"]):
                reason.append("positive_score_explicit_absence_phrase")
            if score == 3 and topic in rare:
                reason.append("rare_score_3_in_current_checkpoint")
            dimension = historical_dimension(topic)
            references = human_scores.get((song, digest, dimension))
            if references and abs(score - median(references)) >= 2:
                reason.append("human_v1_same_lyric_score_gap")
            if reason and dimension in historical_priority:
                reason.append("human_v1_historical_dimension_priority")
            if reason:
                reasons.update(reason)
                records.append(
                    (song, digest, profile, response["request_id"], topic, score, "|".join(reason))
                )
    records.sort(key=lambda row: (
        "absence_phrase" not in row[-1], "same_lyric_score_gap" not in row[-1],
        "historical_dimension_priority" not in row[-1], -row[5], row[0], row[4],
    ))
    DEST.mkdir(parents=True, exist_ok=True)

    def write_rows(file):
        writer = csv.writer(file)
        writer.writerow(FIELDS)
        writer.writerows(records)

    atomic_write(DEST / "fila-revisao.csv", write_rows, encoding="utf-8-sig")
    summary = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "classified_current_text_rows": denominator,
        "invalid_checkpoint_rows_excluded": invalid,
        "profiles": profiles,
        "csv_snapshot_crosscheck": dict(snapshot),
        "flagged_fields": len(records),
        "flagged_songs": len({row[0] for row in records}),
        "reason_counts": dict(reasons),
        "rare_score_3_max_percent": RARITY_PERCENT,
        "rare_score_3_topic_counts": {topic: highs[topic] for topic in sorted(rare)},
        "limits": [
            "Literal, punctuated absence phrases are triage signals, not semantic determinations.",
            "A score of 3 is rare for a topic when it occurs in at most 2% of classified rows.",
            "The CSV may be older than the live checkpoint; comparisons require the same request.",
            "Known current lyrics are matched by hash. No lyrics or justifications are exported.",
            "Human v1 flags prioritize audit; historical model gaps are not Qwen error rates.",
            "A manual audit must review flagged fields before any score or weight changes.",
        ],
    }
    atomic_write(
        DEST / "fila-revisao-resumo.json",
        lambda file: json.dump(summary, file, ensure_ascii=False, indent=2),
    )
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    run()
