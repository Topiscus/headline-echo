"""Incremental ingestion with per-entity watermarks.

Each run fetches from (last successful day + 1) up to yesterday (UTC), so a gap
of one week or three weeks is handled the same way. Upserts make reruns safe.
"""

from __future__ import annotations

import time
from datetime import UTC, date, datetime, timedelta

from headline_echo import storage
from headline_echo.config import Entity, load_entities
from headline_echo.sources import guardian, wikipedia
from headline_echo.sources.http import RateLimited


def _window(con, source: str, entity: Entity, settings: dict) -> tuple[date, date] | None:
    last = storage.watermark(con, source, entity.entity_id)
    start = last + timedelta(days=1) if last else date.fromisoformat(settings["ingest"]["default_start"])
    end = datetime.now(UTC).date() - timedelta(days=1)  # today is incomplete
    return (start, end) if start <= end else None


def _redact(message: str, settings: dict) -> str:
    key = settings["secrets"]["guardian_api_key"]
    return message.replace(key, "***") if key else message


def ingest_wikipedia(con, settings: dict, entities: list[Entity]) -> None:
    client = wikipedia.make_client(settings["secrets"]["wiki_user_agent"])
    for e in entities:
        window = _window(con, "wikipedia", e, settings)
        if window is None:
            print(f"  wikipedia  {e.entity_id:<28} up to date")
            continue
        start, end = window
        try:
            rows = wikipedia.fetch_daily(client, settings, e.wiki_title, start, end)
            if not rows:
                # Wikimedia publishes a day's counts with some delay. Do NOT mark the window as done,
                # or that day would be skipped forever; the next run asks again.
                print(f"  wikipedia  {e.entity_id:<28} no new days published yet")
                continue
            con.executemany(
                "INSERT OR REPLACE INTO raw_pageviews (entity_id, wiki_title, day, views) VALUES (?, ?, ?, ?)",
                [(e.entity_id, e.wiki_title, day, views) for day, views in rows],
            )
            # Watermark = last day actually received, so unpublished trailing days are fetched next time.
            last_received = max(day for day, _ in rows)
            storage.log_run(con, "wikipedia", e.entity_id, start, last_received, len(rows), "ok")
            print(f"  wikipedia  {e.entity_id:<28} {start} → {last_received}  {len(rows)} days")
        except RateLimited as exc:
            storage.log_run(con, "wikipedia", e.entity_id, start, end, 0, "error", str(exc))
            print(f"  wikipedia  {e.entity_id:<28} STOPPED: {exc}. Progress is saved; run update again later.")
            return
        except Exception as exc:  # log and continue with the next entity
            storage.log_run(con, "wikipedia", e.entity_id, start, end, 0, "error", _redact(str(exc), settings))
            print(f"  wikipedia  {e.entity_id:<28} ERROR {_redact(str(exc), settings)}")
        time.sleep(settings["ingest"]["request_delay"])


def ingest_guardian(con, settings: dict, entities: list[Entity]) -> None:
    client = guardian.make_client()
    key = settings["secrets"]["guardian_api_key"]
    for e in entities:
        window = _window(con, "guardian", e, settings)
        if window is None:
            print(f"  guardian   {e.entity_id:<28} up to date")
            continue
        start, end = window
        try:
            matched_by = "tag" if e.guardian_tag else "query"
            articles = guardian.fetch_articles(
                client, settings, key, start, end, tag=e.guardian_tag, query=e.guardian_query
            )
            if articles:  # a day with no coverage is a valid result, not an error
                con.executemany(
                    "INSERT OR REPLACE INTO raw_guardian (article_id, entity_id, web_title, published_at, "
                    "section_id, web_url, content_type, matched_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        (a["article_id"], e.entity_id, a["web_title"], a["published_at"], a["section_id"],
                         a["web_url"], a["content_type"], matched_by)
                        for a in articles
                    ],
                )
            storage.log_run(con, "guardian", e.entity_id, start, end, len(articles), "ok")
            print(f"  guardian   {e.entity_id:<28} {start} → {end}  {len(articles)} items (by {matched_by})")
        except RateLimited as exc:
            storage.log_run(con, "guardian", e.entity_id, start, end, 0, "error", _redact(str(exc), settings))
            print(f"  guardian   {e.entity_id:<28} STOPPED: {exc}")
            print("  Progress so far is saved. Run `headline-echo update --source guardian` later to continue.")
            return
        except Exception as exc:
            storage.log_run(con, "guardian", e.entity_id, start, end, 0, "error", _redact(str(exc), settings))
            print(f"  guardian   {e.entity_id:<28} ERROR {_redact(str(exc), settings)}")
        time.sleep(settings["ingest"]["request_delay"])


def run(con, settings: dict, sources: list[str]) -> None:
    entities = load_entities(settings)
    storage.sync_entities(con, entities)
    if "wikipedia" in sources:
        ingest_wikipedia(con, settings, entities)
    if "guardian" in sources:
        ingest_guardian(con, settings, entities)
