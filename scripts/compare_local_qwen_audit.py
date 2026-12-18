"""Compare local GGUF models against hand-scored exploratory lyric cases."""

import argparse
import hashlib
import json
import os
import secrets
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path

import classify_imported_lyrics_local as worker

# Selected notes from auditoria-qualitativa.md, fixed before model comparison.
REFERENCES = {
    "IPF:2018:2e942766-f4d5-e911-9457-005056ac4fe3": {
        "relationships.romantic_affection": 0,
        "relationships.reciprocity": 0,
        "gender_representation.sexual_agency": 0,
        "territorial_identity": 0,
    },
    "SPOTIFY:017i4wLBIsXKvPoxpfoUvu": {
        "sexuality.sexual_desire": 0,
        "sexuality.sexual_innuendo": 0,
        "antisocial.violence.intensity": 3,
        "antisocial.weapons.intensity": 2,
    },
    "IPF:2019:6ef267f5-b2a9-ea11-945f-005056ac4fe3": {
        "antisocial.weapons.intensity": 0,
        "antisocial.drugs_alcohol.intensity": 1,
        "territorial_identity": 1,
    },
    "IPF:2020:2e169e34-5d23-ec11-9fbe-005056ac4505": {
        "relationships.romantic_affection": 2,
        "relationships.heartbreak": 0,
        "relationships.reciprocity": 0,
        "antisocial.violence.intensity": 0,
    },
    "IPF:2023:f1f5e44e-a56f-ef11-8228-0050569d4dc1": {"relationships.heartbreak": 3},
    "IPF:2021:c80d4765-2eec-ec11-9fce-005056ac4505": {
        "relationships.heartbreak": 3,
        "relationships.reciprocity": 0,
        "relationships.infidelity": 0,
        "antisocial.violence.intensity": 0,
    },
    "SPOTIFY:03YtYSkpHqqY3EBmHJkTjP": {
        "relationships.heartbreak": 3,
        "relationships.romantic_affection": 2,
        "relationships.reciprocity": 0,
        "antisocial.violence.intensity": 0,
    },
    "IPF:2020:92169e34-5d23-ec11-9fbe-005056ac4505": {
        "relationships.romantic_affection": 3,
        "relationships.reciprocity": 3,
    },
}
OUTPUT = worker.OUTPUT / "multi-qwen-audit"


def atomic_json(path, value):
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def sample(extra_ids=(), *, extras_only=False):
    items = {}
    references = dict.fromkeys(extra_ids, {})
    if not extras_only:
        references.update(REFERENCES)
    with ExitStack() as stack:
        catalog = stack.enter_context(worker.read_only(worker.CATALOG))
        sources = {}
        for song_id, expected in references.items():
            raw = catalog.execute("SELECT result FROM songs WHERE id=?", (song_id,)).fetchone()
            if not raw or not raw[0]:
                raise ValueError(f"Missing case {song_id}")
            result = json.loads(raw[0])
            body = worker.resolve_text(result, sources, stack)
            digest = hashlib.sha256(body.encode()).hexdigest() if body else ""
            if not digest or digest != result.get("text_sha256"):
                raise ValueError(f"Missing or changed source for {song_id}")
            items[song_id] = (digest, body, expected)
    return items


def compact(outcome, result):
    if outcome != "classified" or not result:
        return {"status": outcome, "scores": {}, "evidence_segments": {}}
    topics = result["topics"]
    return {
        "status": outcome,
        "scores": {topic: item["score"] for topic, item in topics.items()},
        "evidence_segments": {
            topic: item["evidence_segments"] for topic, item in topics.items() if item["score"]
        },
    }


def metrics(items, results):
    pairs = []
    incomplete = []
    negatives = 0
    positives = 0
    for song_id, (_, _, expected) in items.items():
        row = results.get(song_id, {})
        scores = row.get("scores", {})
        if (
            row.get("status") != "classified"
            or set(scores) != set(worker.TOPICS)
            or any(type(score) is not int or not 0 <= score <= 3 for score in scores.values())
        ):
            incomplete.append(song_id)
            continue
        pairs.extend((reference, scores[topic]) for topic, reference in expected.items())
        negatives += sum(reference < 2 for reference in expected.values())
        positives += sum(reference >= 2 for reference in expected.values())
    return {
        "complete_tracks": len(items) - len(incomplete),
        "total_tracks": len(items),
        "incomplete_tracks": incomplete,
        "scored_reference_pairs": len(pairs),
        "total_reference_pairs": sum(len(item[2]) for item in items.values()),
        "exact_matches": sum(reference == score for reference, score in pairs),
        "mae": sum(abs(reference - score) for reference, score in pairs) / len(pairs)
        if pairs
        else None,
        "false_positives_at_2": sum(reference < 2 <= score for reference, score in pairs),
        "reference_negatives_scored": negatives,
        "false_negatives_at_2": sum(score < 2 <= reference for reference, score in pairs),
        "reference_positives_scored": positives,
    }


def checkpoint(items):
    results = {}
    with worker.read_only(worker.OUTPUT / "assessments.sqlite") as db:
        for song_id, (digest, _, _) in items.items():
            record = db.execute(
                """SELECT a.outcome,a.response,a.profile_id FROM assessment a
                   JOIN profile p ON a.profile_id=p.id
                   WHERE a.song_id=? AND a.text_sha256=? AND a.response IS NOT NULL
                     AND json_extract(p.definition,'$.model_id') LIKE 'Qwen3.5-4B-%'
                     AND json_extract(p.definition,'$.configuration.generation.wire_format')
                         ='named-topics-v1'
                   ORDER BY (a.outcome='classified') DESC,a.rowid DESC LIMIT 1""",
                (song_id, digest),
            ).fetchone()
            if record:
                outcome, raw, profile_id = record
                results[song_id] = {**compact(outcome, json.loads(raw)), "profile_id": profile_id}
    return results


def compare_model(model, device, items, directory, manifest, baseline, *, parallel=1):
    executable = next(worker.BASE.glob("llama-b13267-vulkan/**/llama-server.exe"))
    version = subprocess.check_output(
        [str(executable), "--version"], stderr=subprocess.STDOUT, text=True, errors="replace"
    ).strip()
    with model.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    profiles = [
        worker.build_profile(
            model_id=model.stem,
            resolved_model_version=digest,
            generation_configuration={
                "provider": "llama.cpp",
                "device": device,
                "version": version,
                "wire_format": "named-topics-v1",
                "context": worker.CONTEXT,
                "system_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
                "max_tokens": tokens,
                "temperature": 0,
                "seed": 42,
            },
        )
        for prompt, tokens in (
            (worker.SYSTEM, worker.MAX_TOKENS),
            (worker.RECOVERY_SYSTEM, worker.RECOVERY_MAX_TOKENS),
        )
    ]
    results = {}
    document = {
        **manifest,
        "model": model.stem,
        "model_sha256": digest,
        "device": device,
        "profiles": profiles,
        "results": results,
    }
    target = directory / f"{model.stem}-{digest[:12]}-{secrets.token_hex(3)}.json"
    log = directory / f"{target.stem}.log"
    atomic_json(target, {**document, "metrics": metrics(items, results)})
    try:
        with worker.local_server(
            executable, model, version, log, device=device, parallel=parallel
        ) as api:
            def evaluate(item):
                song_id, (_, body, _) = item
                started = time.monotonic()
                try:
                    repaired, outcome, value = worker.infer(
                        api,
                        song_id=song_id,
                        body=body,
                        profile=profiles[0],
                        repair=profiles[1],
                        use_recovery=False,
                    )
                    row = {**compact(outcome, value), "repaired": repaired}
                    if value is not None and "input_coverage" in value:
                        row["input_coverage"] = value["input_coverage"]
                except (ValueError, OSError, KeyError, IndexError) as error:
                    row = {"status": "inference_error", "error_type": type(error).__name__}
                prior = baseline.get(song_id, {}).get("scores", {})
                scores = row.get("scores", {})
                differences = {
                    name: {"checkpoint": prior[name], "candidate": score}
                    for name, score in scores.items()
                    if name in prior and prior[name] != score
                }
                return song_id, {
                    **row,
                    "checkpoint_differences": differences,
                    "seconds": round(time.monotonic() - started, 2),
                    "completed_at_utc": datetime.now(UTC).isoformat(),
                }
            with ThreadPoolExecutor(max_workers=parallel) as pool:
                pending = [pool.submit(evaluate, item) for item in items.items()]
                for future in as_completed(pending):
                    song_id, row = future.result()
                    results[song_id] = row
                    atomic_json(target, {**document, "metrics": metrics(items, results)})
                    print(model.stem, song_id, row["status"], flush=True)
    except (RuntimeError, OSError) as error:
        atomic_json(
            target,
            {
                **document,
                "metrics": metrics(items, results),
                "server_error_type": type(error).__name__,
            },
        )
        print(f"Model unavailable: {model.stem} ({type(error).__name__})", flush=True)
        return False
    return any(row["status"] != "inference_error" for row in results.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, action="append", default=[])
    parser.add_argument("--extra-id", action="append", default=[])
    parser.add_argument("--extras-only", action="store_true")
    parser.add_argument("--device", default="none", help="llama.cpp device; none runs on CPU")
    args = parser.parse_args()
    if args.extras_only and not args.extra_id:
        parser.error("--extras-only requires at least one --extra-id")
    items = sample(args.extra_id, extras_only=args.extras_only)
    cases = {
        song_id: {"text_sha256": digest, "reference": reference}
        for song_id, (digest, _, reference) in items.items()
    }
    sha = hashlib.sha256(json.dumps(cases, sort_keys=True).encode()).hexdigest()
    directory = OUTPUT / sha[:16]
    directory.mkdir(parents=True, exist_ok=True)
    manifest = {"cohort_sha256": sha, "cases": cases}
    atomic_json(directory / "cohort.json", manifest)
    baseline = checkpoint(items)
    atomic_json(
        directory / "checkpoint-4b.json",
        {
            **manifest,
            "model": "Qwen 4B checkpoint",
            "results": baseline,
            "metrics": metrics(items, baseline),
        },
    )
    successful = True
    for model in args.model:
        if not compare_model(model.resolve(), args.device, items, directory, manifest, baseline):
            successful = False
    print(directory)
    if not successful:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
