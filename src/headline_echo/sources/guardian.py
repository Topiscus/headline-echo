"""Guardian Content API (free developer key, non-commercial). Metadata only, no body text."""

from __future__ import annotations

import time
from datetime import date, datetime

import httpx

from headline_echo.sources.http import get_json

BASE = "https://content.guardianapis.com/search"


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
        }
        for r in results
    ]


def fetch_articles(client: httpx.Client, settings: dict, api_key: str, query: str, start: date, end: date) -> list[dict]:
    if not api_key:
        raise RuntimeError("Set GUARDIAN_API_KEY in .env.")
    params = {
        "q": query,
        "from-date": start.isoformat(),
        "to-date": end.isoformat(),
        "order-by": "oldest",
        "page-size": settings["guardian"]["page_size"],
        "api-key": api_key,
    }
    articles, page = [], 1
    while True:
        payload = get_json(client, BASE, params={**params, "page": page})
        articles.extend(parse_results(payload))
        pages = payload.get("response", {}).get("pages", 0)
        if page >= pages:
            return articles
        page += 1
        time.sleep(settings["ingest"]["request_delay"])
