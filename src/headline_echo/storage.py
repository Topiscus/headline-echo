"""DuckDB connection and schema. Raw tables keep source data as received (metadata only)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import duckdb

from headline_echo.config import ROOT, Entity

SCHEMA = """
CREATE TABLE IF NOT EXISTS entities (
    entity_id       VARCHAR PRIMARY KEY,
    wiki_title      VARCHAR NOT NULL,
    guardian_query  VARCHAR,
    wikidata_id     VARCHAR
);

CREATE TABLE IF NOT EXISTS raw_pageviews (
    entity_id   VARCHAR NOT NULL,
    wiki_title  VARCHAR NOT NULL,
    day         DATE    NOT NULL,
    views       BIGINT  NOT NULL,
    fetched_at  TIMESTAMP DEFAULT current_timestamp,
    PRIMARY KEY (entity_id, day)
);

-- Metadata only: no article body text is stored (Guardian terms).
CREATE TABLE IF NOT EXISTS raw_guardian (
    article_id    VARCHAR NOT NULL,
    entity_id     VARCHAR NOT NULL,
    web_title     VARCHAR,
    published_at  TIMESTAMP,
    section_id    VARCHAR,
    web_url       VARCHAR,
    fetched_at    TIMESTAMP DEFAULT current_timestamp,
    PRIMARY KEY (article_id, entity_id)
);

CREATE TABLE IF NOT EXISTS ingest_log (
    source        VARCHAR NOT NULL,
    entity_id     VARCHAR NOT NULL,
    period_start  DATE    NOT NULL,
    period_end    DATE    NOT NULL,
    row_count     INTEGER NOT NULL,
    status        VARCHAR NOT NULL,
    message       VARCHAR,
    run_at        TIMESTAMP DEFAULT current_timestamp
);
"""


# Columns added after the first version; applied to existing databases on every start.
MIGRATIONS = """
ALTER TABLE entities ADD COLUMN IF NOT EXISTS guardian_tag VARCHAR;
ALTER TABLE entities ALTER COLUMN guardian_query DROP NOT NULL;
ALTER TABLE raw_guardian ADD COLUMN IF NOT EXISTS content_type VARCHAR;
ALTER TABLE raw_guardian ADD COLUMN IF NOT EXISTS matched_by VARCHAR;
ALTER TABLE entities ADD COLUMN IF NOT EXISTS category VARCHAR;
ALTER TABLE entities ADD COLUMN IF NOT EXISTS display_name VARCHAR;
"""


def connect(settings: dict, root: Path = ROOT) -> duckdb.DuckDBPyConnection:
    db_path = root / settings["storage"]["database"]
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return duckdb.connect(str(db_path))


def init_schema(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(SCHEMA)
    con.execute(MIGRATIONS)


def sync_entities(con: duckdb.DuckDBPyConnection, entities: list[Entity]) -> None:
    # Full refresh: entities removed from the CSV disappear from analysis (their raw data is kept).
    con.execute("DELETE FROM entities")
    con.executemany(
        "INSERT INTO entities (entity_id, wiki_title, guardian_query, wikidata_id, guardian_tag, category, display_name) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (e.entity_id, e.wiki_title, e.guardian_query or None, e.wikidata_id or None, e.guardian_tag or None,
             e.category, e.label)
            for e in entities
        ],
    )


def watermark(con: duckdb.DuckDBPyConnection, source: str, entity_id: str) -> date | None:
    """Last successfully ingested day for a source/entity pair."""
    row = con.execute(
        "SELECT max(period_end) FROM ingest_log WHERE source = ? AND entity_id = ? AND status = 'ok'",
        [source, entity_id],
    ).fetchone()
    return row[0] if row else None


def reset_source(con: duckdb.DuckDBPyConnection, source: str) -> None:
    """Delete a source's raw data and watermarks so the next update backfills from scratch."""
    if source == "guardian":
        con.execute("DELETE FROM raw_guardian")
    elif source == "wikipedia":
        con.execute("DELETE FROM raw_pageviews")
    else:
        raise ValueError(f"unknown source: {source}")
    con.execute("DELETE FROM ingest_log WHERE source = ?", [source])


def log_run(con, source, entity_id, start, end, rows, status, message=None) -> None:
    con.execute(
        "INSERT INTO ingest_log (source, entity_id, period_start, period_end, row_count, status, message) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        [source, entity_id, start, end, rows, status, message],
    )
