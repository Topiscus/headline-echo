"""Guardian Content API (free developer key, non-commercial). Metadata only, no body text."""

from __future__ import annotations

import time
from datetime import date, datetime

import httpx

from headline_echo.sources.http import get_json

BASE = "https://content.guardianapis.com"


def make_client() -> httpx.Client:
    return httpx.Client()


def parse_results(payload: dict) -> list[dict]:
    results = payload.get("response", {}).get("results", [])
    return [
        {
            "article_id": r["id"],
            "web_title": r.get("webTitle"),
            "published_at": datetime.fromisoformat(r["webPublicationDate"].replace("Z", "+00:00")).replace(tzinfo=None),
            "section_id": r.get("sectionId"),
            "web_url": r.get("webUrl"),
            "content_type": r.get("type"),  # e.g. "article", "liveblog"
        }
        for r in results
    ]


def fetch_articles(
    client: httpx.Client, settings: dict, api_key: str, start: date, end: date, *, tag: str = "", query: str = ""
) -> list[dict]:
    """Fetch by editor-assigned tag if given (precise), otherwise by full-text query (broad)."""
    if not api_key:
        raise RuntimeError("Set GUARDIAN_API_KEY in .env.")
    if not tag and not query:
        raise RuntimeError("Entity needs a guardian_tag or a guardian_query.")
    params = {
        "from-date": start.isoformat(),
        "to-date": end.isoformat(),
        "order-by": "oldest",
        "page-size": settings["guardian"]["page_size"],
        "api-key": api_key,
    }
    if tag:
        params["tag"] = tag
    else:
        params["q"] = query
    articles, page = [], 1
    while True:
        payload = get_json(client, f"{BASE}/search", params={**params, "page": page})
        articles.extend(parse_results(payload))
        pages = payload.get("response", {}).get("pages", 0)
        if page >= pages:
            return articles
        page += 1
        time.sleep(settings["ingest"]["request_delay"])


def search_tags(client: httpx.Client, api_key: str, text: str, limit: int = 20) -> list[dict]:
    """Look up tag IDs to put in the guardian_tag column."""
    if not api_key:
        raise RuntimeError("Set GUARDIAN_API_KEY in .env.")
    payload = get_json(client, f"{BASE}/tags", params={"q": text, "page-size": limit, "api-key": api_key})
    return [
        {"id": t["id"], "type": t.get("type"), "title": t.get("webTitle"), "section": t.get("sectionName")}
        for t in payload.get("response", {}).get("results", [])
    ]


def count_items(client: httpx.Client, api_key: str, start: date, end: date, *, tag: str = "", query: str = "") -> int:
    """Total number of items matching a tag or query in a date range (one cheap request)."""
    if not api_key:
        raise RuntimeError("Set GUARDIAN_API_KEY in .env.")
    params = {"from-date": start.isoformat(), "to-date": end.isoformat(), "page-size": 1, "api-key": api_key}
    if tag:
        params["tag"] = tag
    else:
        params["q"] = query
    return int(get_json(client, f"{BASE}/search", params=params).get("response", {}).get("total", 0))


def parse_tagged(payload: dict) -> list[dict]:
    """Search results requested with show-tags=keyword -> article id, date and its topic tags."""
    out = []
    for r in payload.get("response", {}).get("results", []):
        out.append({
            "article_id": r["id"],
            "web_title": r.get("webTitle"),
            "published_at": r.get("webPublicationDate"),
            "section_id": r.get("sectionId"),
            "content_type": r.get("type"),
            "tags": [{"id": t["id"], "type": t.get("type"), "title": t.get("webTitle"), "section": t.get("sectionId")}
                     for t in r.get("tags", [])],
        })
    return out


def fetch_recent_tagged(client: httpx.Client, settings: dict, api_key: str, start: date, end: date) -> list[dict]:
    """Everything the Guardian published in a date range, with topic tags (about 10 requests a week)."""
    if not api_key:
        raise RuntimeError("Set GUARDIAN_API_KEY in .env.")
    params = {"from-date": start.isoformat(), "to-date": end.isoformat(), "page-size": 200,
              "show-tags": "keyword", "api-key": api_key}
    items, page = [], 1
    while True:
        payload = get_json(client, f"{BASE}/search", params={**params, "page": page})
        items.extend(parse_tagged(payload))
        if page >= payload.get("response", {}).get("pages", 0):
            return items
        page += 1
        time.sleep(settings["ingest"]["request_delay"])
