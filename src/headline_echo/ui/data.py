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


# ---------------------------------------------------------------- dashboard v2 helpers


def _article_filter() -> tuple[str, tuple]:
    """The same article filter as the metrics (content types + roundup exclusions)."""
    from headline_echo.transform import exclude_regex

    g = load_settings().get("guardian", {})
    keep = list(g.get("keep_types", ["article"]))
    regex = exclude_regex(g.get("exclude_title_patterns", []))
    return ("(content_type IS NULL OR list_contains(?, content_type)) "
            "AND NOT regexp_matches(lower(coalesce(web_title, '')), ?)", (keep, regex))


def daily_all() -> pd.DataFrame:
    """Every tag's daily views, expected views and articles, with name, category and tag ID."""
    df = query("""
        SELECT b.entity_id, coalesce(e.display_name, b.entity_id) AS name, e.wiki_title,
               coalesce(e.category, 'uncategorised') AS category,
               coalesce(nullif(e.guardian_tag, ''), 'query: ' || coalesce(e.guardian_query, '')) AS tag,
               b.day, b.views, b.baseline, b.lift, b.articles
        FROM baseline_daily b JOIN entities e USING (entity_id)
    """)
    df["day"] = pd.to_datetime(df["day"])
    return df


def last_day() -> pd.Timestamp | None:
    df = query("SELECT max(day) AS d FROM baseline_daily WHERE views IS NOT NULL")
    value = df.iloc[0, 0] if not df.empty else None
    return None if value is None or pd.isna(value) else pd.Timestamp(value)


def first_article(entity_id: str, day) -> dict:
    """Headline and URL of the first counted Guardian article for a tag on a given day."""
    where, params = _article_filter()
    df = query(f"""
        SELECT web_title AS headline, web_url AS url, section_id AS section
        FROM raw_guardian
        WHERE entity_id = ? AND CAST(published_at AS DATE) = ? AND web_title IS NOT NULL AND {where}
        ORDER BY published_at LIMIT 1
    """, (entity_id, pd.Timestamp(day).date(), *params))
    return df.iloc[0].to_dict() if not df.empty else {}


def articles_between(entity_id: str, start, end) -> pd.DataFrame:
    where, params = _article_filter()
    df = query(f"""
        SELECT CAST(published_at AS DATE) AS day, web_title AS headline, section_id AS section, web_url AS url
        FROM raw_guardian
        WHERE entity_id = ? AND CAST(published_at AS DATE) BETWEEN ? AND ? AND {where}
        ORDER BY published_at DESC
    """, (entity_id, pd.Timestamp(start).date(), pd.Timestamp(end).date(), *params))
    df["day"] = pd.to_datetime(df["day"])
    return df


def lag_profile(category: str | None = None, entity_id: str | None = None) -> pd.DataFrame:
    df = query("SELECT entity_id, category, lag, corr FROM lag_correlation")
    if entity_id:
        df = df[df["entity_id"] == entity_id]
    elif category:
        df = df[df["category"] == category]
    return df.groupby("lag", as_index=False)["corr"].median()


def entity_summary() -> pd.DataFrame:
    return query("SELECT entity_id, median_decay_days, n_events FROM entity_summary")


def search_url(query_text: str) -> str:
    from urllib.parse import quote_plus

    template = load_settings().get("ui", {}).get("search_url", "https://duckduckgo.com/?q={query}")
    return template.replace("{query}", quote_plus(query_text))


def shared_articles() -> pd.DataFrame:
    """How many stored Guardian articles each pair of topics shares (the same article under both tags)."""
    return query("""
        SELECT least(a.entity_id, b.entity_id) AS a, greatest(a.entity_id, b.entity_id) AS b, count(*) AS shared
        FROM raw_guardian a JOIN raw_guardian b ON a.article_id = b.article_id AND a.entity_id < b.entity_id
        GROUP BY ALL
    """)


def nearest_articles(entity_id: str, first_day, last_day) -> list[dict]:
    """The closest counted Guardian article before first_day and after last_day for a topic."""
    where, params = _article_filter()
    out = []
    for op, order, day in (("<", "DESC", first_day), (">", "ASC", last_day)):
        df = query(f"""
            SELECT CAST(published_at AS DATE) AS day, web_title AS headline, web_url AS url
            FROM raw_guardian
            WHERE entity_id = ? AND CAST(published_at AS DATE) {op} ? AND web_title IS NOT NULL AND {where}
            ORDER BY published_at {order} LIMIT 1
        """, (entity_id, pd.Timestamp(day).date(), *params))
        if not df.empty:
            r = df.iloc[0].to_dict()
            gap = abs((pd.Timestamp(r["day"]) - pd.Timestamp(day)).days)
            r["when"] = f"{gap} day{'s' if gap != 1 else ''} {'before' if op == '<' else 'after'} · {pd.Timestamp(r['day']):%d %b %Y}"
            out.append(r)
    return out
