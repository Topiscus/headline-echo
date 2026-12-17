"""`headline-echo check-entities`: catch entity-list problems before they reach the analysis.

Checks per entity:
- Wikipedia title exists and is canonical (the pageviews API does NOT follow redirects:
  a redirecting title returns the redirect page's tiny count, not the article's).
- Guardian tag/query volume over the last year: 0 means a wrong tag, very high means too broad.
- For entities without a tag: suggests topic (keyword) tags to choose from.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

from headline_echo.config import Entity, load_entities
from headline_echo.sources import guardian, wikipedia
from headline_echo.sources.http import ApiError

TOO_BROAD_PER_DAY = 5.0


def check(settings: dict, entities: list[Entity] | None = None) -> list[dict]:
    entities = entities or load_entities(settings)
    key = settings["secrets"]["guardian_api_key"]
    wiki = wikipedia.make_client(settings["secrets"]["wiki_user_agent"])
    resolved = wikipedia.resolve_titles(wiki, [e.wiki_title for e in entities])
    gclient = guardian.make_client()
    end = datetime.now(UTC).date()
    start = end - timedelta(days=365)

    rows = []
    for e in entities:
        problems, suggestions = [], []
        info = resolved.get(e.wiki_title, {"canonical": e.wiki_title, "missing": True})
        if info["missing"]:
            problems.append("Wikipedia page not found")
        elif info["canonical"] != e.wiki_title:
            problems.append(f"Wikipedia title redirects -> use {info['canonical']}")

        volume = None
        if e.guardian_tag and (" " in e.guardian_tag or "/" not in e.guardian_tag or '"' in e.guardian_tag):
            problems.append(f"guardian_tag '{e.guardian_tag}' is not a tag ID (should look like section/name)")
        else:
            try:
                volume = guardian.count_items(gclient, key, start, end, tag=e.guardian_tag, query=e.guardian_query)
            except ApiError as exc:  # one bad row must not stop the whole check
                problems.append(f"Guardian request failed: {exc}")
        if volume == 0:
            problems.append("Guardian: 0 items in the last year (wrong tag or query?)")
        elif volume is not None and volume / 365 > TOO_BROAD_PER_DAY and not e.guardian_tag:
            problems.append(f"Guardian: {volume / 365:.1f} items/day, likely too broad")
        if not e.guardian_tag:
            problems.append("no guardian_tag (falls back to full-text query)")
            try:
                for t in guardian.search_tags(gclient, key, e.label, limit=20):
                    if t["type"] == "keyword":
                        suggestions.append(f"{t['id']} ({t['title']})")
                    if len(suggestions) == 3:
                        break
            except ApiError as exc:
                problems.append(f"tag search failed: {exc}")
        rows.append({
            "entity_id": e.entity_id,
            "category": e.category,
            "matched_by": "tag" if e.guardian_tag else "query",
            "items_last_year": volume if volume is not None else -1,
            "problems": problems,
            "suggested_tags": suggestions,
        })
        time.sleep(settings["ingest"]["request_delay"])
    return rows


def print_report(rows: list[dict]) -> int:
    issues = 0
    for r in rows:
        status = "OK " if not r["problems"] else "FIX"
        print(f"[{status}] {r['entity_id']:<28} {r['category']:<14} {r['matched_by']:<6} {r['items_last_year'] if r['items_last_year'] >= 0 else '?':>6} items/yr")
        for p in r["problems"]:
            print(f"       - {p}")
            issues += 1
        for s in r["suggested_tags"]:
            print(f"       ? candidate tag: {s}")
    print(f"\n{len(rows)} entities checked, {issues} issue(s).")
    return issues
