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
    con.execute("INSERT INTO entities (entity_id, wiki_title) VALUES ('nato', 'NATO')")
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


def test_api_errors_never_contain_the_key():
    import httpx
    import pytest

    from headline_echo.sources.http import ApiError, get_json

    def handler(request):
        return httpx.Response(400, json={"response": {"status": "error", "message": "bad tag"}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(ApiError) as exc:
        get_json(client, "https://content.guardianapis.com/search", params={"tag": "x", "api-key": "SECRET123"})
    assert "SECRET123" not in str(exc.value) and "api-key=***" in str(exc.value) and "bad tag" in str(exc.value)


def test_long_rate_limit_stops_instead_of_hanging():
    import httpx
    import pytest

    from headline_echo.sources.http import RateLimited, get_json

    client = httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(429, headers={"Retry-After": "36000"})))
    with pytest.raises(RateLimited):
        get_json(client, "https://content.guardianapis.com/search", params={"api-key": "k"})


def test_empty_results_are_not_errors_and_unpublished_days_are_retried(monkeypatch):
    from datetime import UTC, datetime, timedelta

    from headline_echo import ingest
    from headline_echo.config import Entity

    con = duckdb.connect()
    storage.init_schema(con)
    yesterday = datetime.now(UTC).date() - timedelta(days=1)
    day_before = yesterday - timedelta(days=1)
    settings = {"ingest": {"default_start": str(day_before), "request_delay": 0},
                "secrets": {"guardian_api_key": "k", "wiki_user_agent": "test (t@example.com)"}}
    entity = Entity("x", "X", "", "tag/x")

    # Wikipedia has published only the day before yesterday; Guardian had no articles at all.
    monkeypatch.setattr(wikipedia, "fetch_daily", lambda *a, **k: [(day_before, 100)])
    monkeypatch.setattr(guardian, "fetch_articles", lambda *a, **k: [])
    ingest.ingest_wikipedia(con, settings, [entity])
    ingest.ingest_guardian(con, settings, [entity])

    assert con.execute("SELECT count(*) FROM ingest_log WHERE status = 'error'").fetchone()[0] == 0
    assert storage.watermark(con, "wikipedia", "x") == day_before   # yesterday will be asked for again
    assert storage.watermark(con, "guardian", "x") == yesterday     # no coverage is a final answer
