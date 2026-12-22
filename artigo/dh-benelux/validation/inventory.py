"""Read only archive indexes and file metadata. Do not traverse junctions or open secrets."""

import datetime
import json
import os
import re
from collections import Counter, defaultdict
from pathlib import Path

out = Path(__file__).resolve().parent
root = out.parents[2]
docs = root / "artigo/archive-documentary"


def records(name):
    with (docs / name).open(encoding="utf-8") as stream:
        for line in stream:
            yield json.loads(line)


catalogue = Counter()
flags = Counter()
for record in records("document-catalogue.jsonl"):
    catalogue[record["inspection"]] += 1
    description = " ".join(
        [str(record.get(k, "")) for k in ("title", "headings", "fields", "role", "path")]
    )
    for label, pattern in {
        "charts": "chart|parada|ranking",
        "lyrics": "letra|lyric|musica|sexual|promisc",
        "classification": "classif|qwen|gemini|model|annotat",
        "methods": "audit|valid|limita|bias|method|protoc",
        "rights": "right|direit|license|licença",
    }.items():
        if re.search(pattern, description, re.I):
            flags[label] += 1
arch = Counter()
previous = {}
for r in records("physical-file-inventory.jsonl"):
    arch[r["relevance"]] += 1
    if r["path"].split("/")[0] not in (".git",):
        previous[r["path"]] = (r["bytes"], r["mtime_ns"])
counts = defaultdict(Counter)
errors = Counter()


def note(ex):
    errors[type(ex).__name__] += 1
    if ex.filename:
        print(type(ex).__name__, Path(ex.filename).relative_to(root).as_posix())


stamp = datetime.datetime.now(datetime.UTC).isoformat()


def walk(path):
    try:
        with os.scandir(path) as entries:
            for e in entries:
                try:
                    if e.is_symlink() or e.is_junction():
                        errors["linksSkipped"] += 1
                    elif e.is_dir(follow_symlinks=False):
                        if Path(e.path) != out.parent:
                            walk(e.path)
                    elif e.is_file(follow_symlinks=False):
                        stat = e.stat(follow_symlinks=False)
                        key = Path(e.path).relative_to(root).as_posix()
                        folder = key.split("/")[0] if "/" in key else "(root)"
                        a = counts[folder]
                        a["files"] += 1
                        a["bytes"] += stat.st_size
                        was = previous.pop(key, None)
                        if was is None:
                            a["new"] += 1
                        elif was != (stat.st_size, stat.st_mtime_ns):
                            a["metadata_changed"] += 1
                except OSError as ex:
                    note(ex)
    except OSError as ex:
        note(ex)


walk(root)
summary = dict(
    start_utc=stamp,
    scope="All local regular files including ignored files, excluding this deliverable and links. "
    "Live metadata inventory. The count includes dependencies and version control. "
    "Prior index comparison by path, size and mtime except .git.",
    files=sum(v["files"] for v in counts.values()),
    by_directory=dict(sorted(counts.items())),
    exceptions=errors,
    old_index_by_category=arch,
    prior_catalogue_by_inspection=catalogue,
    prior_catalogue_searches_nonexclusive=flags,
    unmatched_old_index_records=len(previous),
)
(out / "inventory.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
print(summary["files"], errors, catalogue)
