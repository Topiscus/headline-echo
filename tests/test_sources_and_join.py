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
    article, liveblog = guardian.parse_results(load("guardian.json"))
    assert article["published_at"] == datetime(2026, 1, 2, 9, 30)
    assert article["content_type"] == "article"
    assert liveblog["content_type"] == "liveblog"
    assert "body" not in article  # metadata only


def test_daily_join_excludes_liveblogs_and_upserts_idempotently():
    con = duckdb.connect()
    storage.init_schema(con)
    pv = [("nato", "NATO", d, v) for d, v in wikipedia.parse_items(load("pageviews.json"))]
    for _ in range(2):  # inserting twice must not duplicate
        con.executemany("INSERT OR REPLACE INTO raw_pageviews (entity_id, wiki_title, day, views) VALUES (?, ?, ?, ?)", pv)
    for a in guardian.parse_results(load("guardian.json")):
        con.execute(
            "INSERT INTO raw_guardian (article_id, entity_id, web_title, published_at, section_id, web_url, content_type) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            [a["article_id"], "nato", a["web_title"], a["published_at"], a["section_id"], a["web_url"], a["content_type"]],
        )
    transform.run(con, {"guardian": {"keep_types": ["article"]}})
    result = con.execute("SELECT day, views, articles FROM daily_joined ORDER BY day").fetchall()
    assert result == [(date(2026, 1, 1), 15234, 0), (date(2026, 1, 2), 16011, 1)]  # live blog not counted


def test_migration_adds_columns_to_old_database():
    con = duckdb.connect()
    con.execute("CREATE TABLE entities (entity_id VARCHAR PRIMARY KEY, wiki_title VARCHAR, guardian_query VARCHAR, wikidata_id VARCHAR)")
    storage.init_schema(con)
    cols = {r[0] for r in con.execute("DESCRIBE entities").fetchall()}
    assert "guardian_tag" in cols
