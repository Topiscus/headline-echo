"""`headline-echo discover`: find Guardian topics that are taking off and start tracking them.

A tag is added when it passes every rule in `[discover]` (config/default.toml):
  1. at least `min_articles_per_week` counted articles in the last 7 days
     (normal articles only, roundup titles excluded - the same filter as the metrics);
  2. at least `surge_ratio` x its weekly average over the previous `lookback_weeks`
     (so ever-present tags don't qualify; surge_ratio = 0 turns this off);
  3. a topic tag (not a series, contributor or section tag) that is not tracked or ignored;
  4. a matching English Wikipedia article exists and is not a disambiguation page.
At most `max_new_per_run` tags are added per run, the busiest first.

Added rows go to config/entities.csv with `added_by = discover <date>`; the next `update`
backfills their history. Remove one with `headline-echo untrack <entity_id>`, which also puts
its tag on the ignore list so it is not re-added.
"""

from __future__ import annotations

import csv
import re
import shutil
import time
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from headline_echo.config import ROOT, load_entities
from headline_echo.sources import guardian, wikipedia
from headline_echo.transform import exclude_regex

IGNORE_FILE = "config/discover_ignore.txt"
DEFAULTS = {"min_articles_per_week": 5, "surge_ratio": 3.0, "lookback_weeks": 4, "max_new_per_run": 5,
            "ignore_tags": [], "categories": {}}
SURGE_CHECK_LIMIT = 25  # at most this many candidates get the (one-request) history check


def params(settings: dict) -> dict:
    return {**DEFAULTS, **settings.get("discover", {})}


def ignored_tags(settings: dict, root: Path = ROOT) -> set[str]:
    tags = set(params(settings)["ignore_tags"])
    path = root / IGNORE_FILE
    if path.exists():
        tags |= {line.strip() for line in path.read_text(encoding="utf-8").splitlines()
                 if line.strip() and not line.startswith("#")}
    return tags


def is_section_tag(tag_id: str) -> bool:
    """'world/world', 'uk/uk': whole-section tags, never a topic."""
    parts = tag_id.split("/")
    return len(parts) == 2 and parts[0] == parts[1]


def count_tags(items: list[dict], settings: dict) -> tuple[Counter, dict]:
    """Counted articles per topic tag, using the metrics' content-type and roundup filters."""
    g = settings.get("guardian", {})
    keep = set(g.get("keep_types", ["article"]))
    roundup = re.compile(exclude_regex(g.get("exclude_title_patterns", [])))
    counts, info = Counter(), {}
    for item in items:
        if item.get("content_type") not in keep or roundup.search((item.get("web_title") or "").lower()):
            continue
        for t in item["tags"]:
            if t.get("type") == "keyword":
                counts[t["id"]] += 1
                info.setdefault(t["id"], t)
    return counts, info


def slugify(text: str, taken: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "topic"
    slug, n = base, 2
    while slug in taken:
        slug, n = f"{base}_{n}", n + 1
    return slug


def choose(counts: Counter, info: dict, history: dict, wiki: dict, p: dict, skip: set[str]) -> tuple[list, list]:
    """Pure decision step (no network): returns (accepted, rejected-with-reason), busiest first."""
    accepted, rejected = [], []
    for tag_id, n in counts.most_common():
        if n < p["min_articles_per_week"]:
            break
        if tag_id in skip or is_section_tag(tag_id):
            continue
        title = info[tag_id].get("title") or tag_id
        if p["surge_ratio"]:
            if tag_id not in history:
                rejected.append((tag_id, title, n, "not checked this run (outside the busiest candidates)"))
                continue
            weekly_before = history[tag_id]
            if n < p["surge_ratio"] * weekly_before:
                rejected.append((tag_id, title, n, f"steady topic: {n}/week vs usual {weekly_before:.1f}/week"))
                continue
        w = wiki.get(title)
        if not w or w.get("missing"):
            rejected.append((tag_id, title, n, "no matching Wikipedia article"))
            continue
        if w.get("disambiguation"):
            rejected.append((tag_id, title, n, f"Wikipedia title '{title}' is a disambiguation page"))
            continue
        if len(accepted) >= p["max_new_per_run"]:
            rejected.append((tag_id, title, n, f"over this run's cap of {p['max_new_per_run']}"))
            continue
        accepted.append({"tag": tag_id, "title": title, "articles": n, "section": info[tag_id].get("section"),
                         "wiki_title": w["canonical"]})
    return accepted, rejected


def entities_file(settings: dict, root: Path = ROOT) -> Path:
    """The editable topic list. Created from the public sample on first use."""
    path = root / settings["entities"]["path"]
    if not path.exists():
        shutil.copyfile(root / settings["entities"]["sample_path"], path)
    return path


def append_entities(path: Path, rows: list[dict]) -> None:
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fields, existing = list(reader.fieldnames or []), list(reader)
    for col in ("category", "display_name", "added_by"):
        if col not in fields:
            fields.append(col)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(existing + rows)


def run(settings: dict, dry_run: bool = False, root: Path = ROOT, today: date | None = None) -> dict:
    p = params(settings)
    key = settings["secrets"]["guardian_api_key"]
    end = (today or datetime.now(UTC).date()) - timedelta(days=1)
    start = end - timedelta(days=6)
    entities = load_entities(settings, root)
    tracked = {e.guardian_tag for e in entities if e.guardian_tag}
    skip = tracked | ignored_tags(settings, root)

    gclient = guardian.make_client()
    items = guardian.fetch_recent_tagged(gclient, settings, key, start, end)
    counts, info = count_tags(items, settings)

    candidates = [t for t, n in counts.most_common() if n >= p["min_articles_per_week"]
                  and t not in skip and not is_section_tag(t)][:SURGE_CHECK_LIMIT]
    history = {}
    if p["surge_ratio"]:
        hist_end = start - timedelta(days=1)
        hist_start = hist_end - timedelta(days=7 * p["lookback_weeks"] - 1)
        for tag_id in candidates:
            history[tag_id] = guardian.count_items(gclient, key, hist_start, hist_end, tag=tag_id) / p["lookback_weeks"]
            time.sleep(settings["ingest"]["request_delay"])
    wiki = {}
    if candidates:
        wclient = wikipedia.make_client(settings["secrets"]["wiki_user_agent"])
        titles = [info[t].get("title") or t for t in candidates]
        resolved = wikipedia.resolve_titles(wclient, titles)
        wiki = {t: resolved.get(t, {"missing": True}) for t in titles}

    accepted, rejected = choose(counts, info, history, wiki, p, skip)
    taken = {e.entity_id for e in entities}
    stamp = f"discover {datetime.now(UTC).date()}"
    rows = []
    for a in accepted:
        entity_id = slugify(a["title"], taken)
        taken.add(entity_id)
        rows.append({"entity_id": entity_id, "wiki_title": a["wiki_title"], "display_name": a["title"],
                     "category": p["categories"].get(a["section"], "uncategorised"), "guardian_tag": a["tag"],
                     "guardian_query": f'"{a["title"]}"', "wikidata_id": "", "added_by": stamp})
    if rows and not dry_run:
        append_entities(entities_file(settings, root), rows)
    return {"window": (start, end), "articles_scanned": len(items), "added": rows, "rejected": rejected,
            "dry_run": dry_run}


def print_report(report: dict) -> None:
    start, end = report["window"]
    print(f"Scanned {report['articles_scanned']} Guardian items from {start} to {end}.")
    verb = "Would add" if report["dry_run"] else "Added"
    if report["added"]:
        print(f"{verb} {len(report['added'])} topic(s):")
        for r in report["added"]:
            print(f"  + {r['entity_id']:<28} {r['category']:<15} {r['guardian_tag']}  ->  Wikipedia: {r['wiki_title']}")
        if not report["dry_run"]:
            print("Their history is fetched by the next `headline-echo update` (or `weekly`).")
            print("Wrong pick? `headline-echo untrack <entity_id>` removes it and stops it coming back.")
    else:
        print("No new topics passed the rules this week.")
    if report["rejected"]:
        print("Close but not added:")
        for tag_id, title, n, reason in report["rejected"][:10]:
            print(f"  - {title} ({tag_id}, {n} articles): {reason}")


def untrack(settings: dict, entity_id: str, root: Path = ROOT) -> str:
    """Remove a topic from config/entities.csv and ignore its tag in future discovery runs.
    Its stored data is kept; it simply disappears from the analysis at the next rebuild."""
    path = root / settings["entities"]["path"]
    if not path.exists():
        raise RuntimeError(f"{settings['entities']['path']} does not exist; edit the sample file by hand instead.")
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fields, rows = reader.fieldnames, list(reader)
    keep = [r for r in rows if r["entity_id"] != entity_id]
    if len(keep) == len(rows):
        raise RuntimeError(f"No topic '{entity_id}' in {settings['entities']['path']}.")
    tag = next(r for r in rows if r["entity_id"] == entity_id).get("guardian_tag", "")
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(keep)
    if tag:
        ignore = root / IGNORE_FILE
        existing = ignore.read_text(encoding="utf-8") if ignore.exists() else "# Tags discovery must never add\n"
        if tag not in existing.split():
            ignore.write_text(existing.rstrip("\n") + f"\n{tag}\n", encoding="utf-8")
    return tag
