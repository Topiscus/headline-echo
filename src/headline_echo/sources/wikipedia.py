"""Wikimedia Pageviews API (CC0). Daily views per article, human traffic only."""

from __future__ import annotations

from datetime import date, datetime
from urllib.parse import quote

import httpx

from headline_echo.sources.http import get_json

BASE = "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article"


def make_client(user_agent: str) -> httpx.Client:
    if not user_agent or "CHANGE_ME" in user_agent:
        raise RuntimeError("Set WIKI_USER_AGENT in .env (Wikimedia requires contact info).")
    return httpx.Client(headers={"User-Agent": user_agent})


def parse_items(payload: dict) -> list[tuple[date, int]]:
    """API timestamps look like '2026010100' (YYYYMMDDHH)."""
    return [
        (datetime.strptime(item["timestamp"][:8], "%Y%m%d").date(), int(item["views"]))
        for item in payload.get("items", [])
    ]


def fetch_daily(client: httpx.Client, settings: dict, title: str, start: date, end: date) -> list[tuple[date, int]]:
    w = settings["wikipedia"]
    url = (
        f"{BASE}/{w['project']}/{w['access']}/{w['agent']}/"
        f"{quote(title, safe='')}/daily/{start:%Y%m%d}00/{end:%Y%m%d}00"
    )
    return parse_items(get_json(client, url))


ACTION_API = "https://en.wikipedia.org/w/api.php"


def parse_title_resolution(payload: dict) -> dict[str, dict]:
    """Map each requested title to its canonical title, following normalisation and redirects."""
    query = payload.get("query", {})
    mapping: dict[str, dict] = {}
    steps: dict[str, str] = {}
    for kind in ("normalized", "redirects"):
        for item in query.get(kind, []):
            steps[item["from"]] = item["to"]
    pages = {p.get("title"): p for p in query.get("pages", {}).values()}

    def resolve(title: str) -> str:
        seen = set()
        while title in steps and title not in seen:
            seen.add(title)
            title = steps[title]
        return title

    for requested in {*steps.keys(), *pages.keys()}:
        final = resolve(requested)
        page = pages.get(final, {})
        mapping[requested] = {"canonical": final, "missing": "missing" in page or "invalid" in page,
                              "disambiguation": "disambiguation" in page.get("pageprops", {})}
    return mapping


def resolve_titles(client: httpx.Client, titles: list[str]) -> dict[str, dict]:
    """Resolve up to 50 titles per request. Keys are the titles as written (underscores allowed)."""
    result: dict[str, dict] = {}
    for i in range(0, len(titles), 50):
        batch = titles[i : i + 50]
        payload = get_json(
            client,
            ACTION_API,
            params={"action": "query", "titles": "|".join(batch), "redirects": 1, "format": "json",
                    "prop": "pageprops", "ppprop": "disambiguation"},
        )
        mapping = parse_title_resolution(payload)
        for title in batch:
            spaced = title.replace("_", " ")
            info = mapping.get(title) or mapping.get(spaced) or {"canonical": spaced, "missing": True}
            result[title] = {"canonical": info["canonical"].replace(" ", "_"), "missing": info["missing"],
                             "disambiguation": info.get("disambiguation", False)}
    return result
