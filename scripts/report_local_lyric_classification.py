"""Export the current Qwen lyric scores and select reproducible audit samples."""

import argparse
import csv
import hashlib
import json
from collections import Counter
from contextlib import ExitStack
from datetime import UTC, datetime

from classify_imported_lyrics_local import CATALOG, OUTPUT, TOPICS, read_only, resolve_text

CSV_PATH = OUTPUT / "classificacao-qwen.csv"
REPORT_PATH = OUTPUT / "resumo-qwen.json"


def atomic_write(path, writer, *, encoding="utf-8"):
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding=encoding, newline="") as stream:
        writer(stream)
    temporary.replace(path)


def spreadsheet_text(value):
    text = str(value or "")
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text


def reports(sample, offset, reveal):
    with ExitStack() as stack:
        results = stack.enter_context(read_only(OUTPUT / "assessments.sqlite"))
        catalog = stack.enter_context(read_only(CATALOG))
        local_profiles = {
            key: json.loads(definition)
            for key, definition in results.execute("SELECT id,definition FROM profile")
            if json.loads(definition)["model_id"].startswith("Qwen")
        }
        profiles = {
            key
            for key, definition in local_profiles.items()
            if definition["configuration"]["generation"].get("wire_format") == "named-topics-v1"
        }
        profile_scope = "named-topics-v1" if profiles else "preliminary-indexed"
        profiles = profiles or local_profiles.keys()
        saved = {}
        for profile, song, digest, status, raw in results.execute(
            "SELECT profile_id,song_id,text_sha256,outcome,response FROM assessment ORDER BY rowid"
        ):
            if profile not in profiles:
                continue
            key = song, digest
            if raw or key not in saved or saved[key][2] is None:
                saved[key] = profile, status, json.loads(raw) if raw else None

        counts = Counter()
        score_counts = {topic: Counter() for topic in TOPICS}
        available_samples = []
        records = []
        for song, payload, raw in catalog.execute(
            "SELECT id,payload,result FROM songs WHERE result IS NOT NULL ORDER BY id"
        ):
            metadata = json.loads(payload)
            source = json.loads(raw)
            digest = source.get("text_sha256") or ""
            profile, status, result = saved.get(
                (song, digest), ("", "pending" if digest else "missing_text", None)
            )
            topics = result["topics"] if result else {}
            if status == "classified" and (
                set(topics) != set(TOPICS)
                or not all(
                    type(item["score"]) is int
                    and 0 <= item["score"] <= 3
                    and item["justification"].strip()
                    and (item["score"] == 0 or item["evidence_segments"])
                    for item in topics.values()
                )
            ):
                raise ValueError(f"Invalid persisted assessment for {song}")
            counts[status] += 1
            for topic, item in topics.items():
                score_counts[topic][item["score"]] += 1
            if status == "classified":
                available_samples.append((song, source, result))
            records.append(
                [
                    spreadsheet_text(song),
                    spreadsheet_text(metadata.get("title")),
                    spreadsheet_text(metadata.get("artist")),
                    digest,
                    source.get("status"),
                    status,
                    profile,
                    result["request_id"] if result else "",
                    *(topics[topic]["score"] if topic in topics else None for topic in TOPICS),
                ]
            )

        if sample:
            available_samples.sort(key=lambda row: hashlib.sha256(row[0].encode()).digest())
            databases = {}
            for song, source, result in available_samples[offset : offset + sample]:
                if reveal:
                    positive = {
                        topic: item for topic, item in result["topics"].items() if item["score"]
                    }
                    print(json.dumps({"song": song, "positive": positive}, ensure_ascii=False))
                else:
                    body = resolve_text(source, databases, stack)
                    if (
                        not body
                        or hashlib.sha256(body.encode()).hexdigest() != source["text_sha256"]
                    ):
                        raise ValueError(f"Audit source changed for {song}")
                    print(json.dumps({"song": song, "lyrics": body}, ensure_ascii=False))
            return

    def write_csv(stream):
        writer = csv.writer(stream)
        writer.writerow(
            [
                "song_id",
                "title",
                "artist",
                "text_sha256",
                "catalog_status",
                "outcome",
                "profile_id",
                "request_id",
                *TOPICS,
            ]
        )
        writer.writerows(records)

    atomic_write(CSV_PATH, write_csv, encoding="utf-8-sig")
    now = datetime.now(UTC)
    summary = {
        "timestamp_utc": now.isoformat(),
        "catalog_rows": len(records),
        "outcomes": dict(counts),
        "score_counts_by_topic": score_counts,
        "topics": len(TOPICS),
        "profile_scope": profile_scope,
    }
    if REPORT_PATH.exists():
        previous = json.loads(REPORT_PATH.read_text(encoding="utf-8"))
        elapsed_hours = (
            now - datetime.fromisoformat(previous["timestamp_utc"])
        ).total_seconds() / 3600
        if elapsed_hours > 0 and previous.get("profile_scope") == profile_scope:
            summary["classified_per_hour_since_last_report"] = round(
                (counts["classified"] - previous["outcomes"].get("classified", 0)) / elapsed_hours,
                1,
            )
    atomic_write(
        REPORT_PATH, lambda stream: json.dump(summary, stream, ensure_ascii=False, indent=2)
    )
    print(
        json.dumps({key: value for key, value in summary.items() if key != "score_counts_by_topic"})
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", type=int, default=0)
    parser.add_argument("--sample-offset", type=int, default=0)
    parser.add_argument("--reveal", action="store_true")
    args = parser.parse_args()
    if args.sample < 0 or args.sample_offset < 0:
        parser.error("sample counts must be nonnegative")
    reports(args.sample, args.sample_offset, args.reveal)
