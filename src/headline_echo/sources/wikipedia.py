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
