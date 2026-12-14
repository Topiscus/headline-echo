"""Read-only data access for the dashboard.

Each query opens and closes its own read-only connection, so the dashboard never holds the
database lock: `headline-echo update` can run while the dashboard is open. Results are cached
for five minutes; use the "Reload data" button after an update.
"""

from __future__ import annotations

import os
from pathlib import Path

import duckdb
import pandas as pd
import streamlit as st

from headline_echo.config import ROOT, load_settings


def db_path() -> Path:
    env = os.environ.get("HEADLINE_ECHO_DB")
    return Path(env) if env else ROOT / load_settings()["storage"]["database"]


def data_label() -> str:
    return os.environ.get("HEADLINE_ECHO_LABEL", "Your data")


@st.cache_data(ttl=300, show_spinner=False)
def _query(path: str, sql: str, params: tuple) -> pd.DataFrame:
    with duckdb.connect(path, read_only=True) as con:
        return con.execute(sql, list(params)).df()


def query(sql: str, params: tuple = ()) -> pd.DataFrame:
    """Cached per database file, so switching between real and demo data never mixes results."""
    return _query(str(db_path()), sql, params)


def has_metrics() -> bool:
    tables = query("SELECT table_name FROM information_schema.tables")
    return "event_metrics" in set(tables["table_name"])


def entities() -> pd.DataFrame:
    return query("""
        SELECT s.entity_id, coalesce(s.display_name, s.entity_id) AS name, s.category, s.n_events,
               s.mean_views, s.total_articles, s.median_amplification, s.median_peak_lift, s.median_decay_days,
               s.share_curiosity_led
        FROM entity_summary s ORDER BY s.category, name
    """)


def events() -> pd.DataFrame:
    df = query("""
        SELECT m.*, coalesce(e.display_name, m.entity_id) AS name
        FROM event_metrics m JOIN entities e USING (entity_id)
        ORDER BY m.start_day DESC
    """)
    for col in ("start_day", "end_day", "peak_article_day"):
        df[col] = pd.to_datetime(df[col])
    return df


def headlines(entity_id: str, start, end, limit: int = 8) -> pd.DataFrame:
    return query("""
        SELECT CAST(published_at AS DATE) AS day, web_title AS headline, web_url AS url
        FROM raw_guardian
        WHERE entity_id = ? AND CAST(published_at AS DATE) BETWEEN ? AND ?
          AND web_title IS NOT NULL AND coalesce(content_type, 'article') = 'article'
        ORDER BY published_at LIMIT ?
    """, (entity_id, pd.Timestamp(start).date(), pd.Timestamp(end).date(), limit))


def meta() -> dict:
    df = query("SELECT built_at, last_day FROM metrics_meta")
    return df.iloc[0].to_dict() if not df.empty else {}


def clear() -> None:
    _query.clear()
