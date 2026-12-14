"""Offline tests: parse saved API responses and check the join. No keys or network needed."""

import json
from datetime import date, datetime
from pathlib import Path

import duckdb

from headline_echo import storage, transform
from headline_echo.sources import guardian, wikipedia

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_parse_pageviews():
    rows = wikipedia.parse_items(load("pageviews.json"))
    assert rows == [(date(2026, 1, 1), 15234), (date(2026, 1, 2), 16011)]


def test_parse_guardian_metadata_only():
    [article] = guardian.parse_results(load("guardian.json"))
    assert article["published_at"] == datetime(2026, 1, 2, 9, 30)
    assert "body" not in article  # metadata only


def test_daily_join_and_idempotent_upsert():
    con = duckdb.connect()
    storage.init_schema(con)
    pv = [("nato", "NATO", d, v) for d, v in wikipedia.parse_items(load("pageviews.json"))]
    for _ in range(2):  # inserting twice must not duplicate
        con.executemany("INSERT OR REPLACE INTO raw_pageviews (entity_id, wiki_title, day, views) VALUES (?, ?, ?, ?)", pv)
    a = guardian.parse_results(load("guardian.json"))[0]
    con.execute(
        "INSERT INTO raw_guardian (article_id, entity_id, web_title, published_at, section_id, web_url) VALUES (?, ?, ?, ?, ?, ?)",
        [a["article_id"], "nato", a["web_title"], a["published_at"], a["section_id"], a["web_url"]],
    )
    transform.run(con)
    result = con.execute("SELECT day, views, articles FROM daily_joined ORDER BY day").fetchall()
    assert result == [(date(2026, 1, 1), 15234, 0), (date(2026, 1, 2), 16011, 1)]
