"""Dashboard calculations on already-loaded frames. Pure pandas: no database, no Streamlit."""

from __future__ import annotations

import pandas as pd

from headline_echo.ui.periods import Period, bucket_of, pct_change

MAX_MARKS_ONE_TAG = 5
MAX_MARKS_MANY_TAGS = 8


def tag_rows(daily: pd.DataFrame, period: Period, start, end, prev_start, prev_end, compare: bool = True) -> pd.DataFrame:
    """One row per tag: totals for the window, change vs the previous window, lift, a sparkline
    of views per bucket, and the window's peak-curiosity day (for the headline lookup)."""
    cur = daily[(daily["day"] >= start) & (daily["day"] <= end)]
    prev = daily[(daily["day"] >= prev_start) & (daily["day"] <= prev_end)]
    if cur.empty:
        return pd.DataFrame()
    totals = cur.groupby(["entity_id", "name", "category", "tag"], as_index=False).agg(
        articles=("articles", "sum"), views=("views", "sum"), baseline=("baseline", lambda s: s.sum(min_count=1)))
    before = prev.groupby("entity_id").agg(prev_articles=("articles", "sum"), prev_views=("views", "sum"))
    rows = totals.join(before, on="entity_id")
    nan = float("nan")
    rows["articles_change"] = [(pct_change(a, p) if compare else None) or (0.0 if compare and a == p else nan)
                               for a, p in zip(rows["articles"], rows["prev_articles"])]
    rows["views_change"] = [(pct_change(v, p) if compare else None) or (0.0 if compare and v == p else nan)
                            for v, p in zip(rows["views"], rows["prev_views"])]
    rows["articles_change"] = rows["articles_change"].astype(float)
    rows["views_change"] = rows["views_change"].astype(float)
    rows["lift"] = rows["views"] / rows["baseline"]

    c = cur.copy()
    c["bucket"] = bucket_of(c["day"], period.freq)
    spark = c.groupby(["entity_id", "bucket"])["views"].sum().groupby("entity_id").apply(list)
    rows["trend"] = rows["entity_id"].map(spark)
    peak = cur.dropna(subset=["lift"]).sort_values("lift").groupby("entity_id").tail(1).set_index("entity_id")["day"]
    rows["peak_day"] = rows["entity_id"].map(peak)
    return rows.sort_values("views", ascending=False).reset_index(drop=True)


def select_spikes(events: pd.DataFrame, start, end, max_marks: int) -> pd.DataFrame:
    """The largest coverage bursts whose peak falls inside the window, numbered in date order.

    `mark_day` is the burst's peak-curiosity day (falls back to its busiest coverage day for
    metrics built before that column existed)."""
    if events.empty:
        return events.assign(mark_day=pd.Series(dtype="datetime64[ns]"), n=pd.Series(dtype=int))
    e = events.copy()
    peak_view = pd.to_datetime(e["peak_view_day"]) if "peak_view_day" in e else pd.Series(pd.NaT, index=e.index)
    e["mark_day"] = peak_view.fillna(pd.to_datetime(e["peak_article_day"]))
    e = e[(e["mark_day"] >= start) & (e["mark_day"] <= end)]
    e = e.sort_values("peak_lift", ascending=False).head(max_marks).sort_values("mark_day")
    e["n"] = range(1, len(e) + 1)
    return e.reset_index(drop=True)


def place_marks(marks: pd.DataFrame, series: pd.DataFrame, freq: str) -> pd.DataFrame:
    """Attach each mark to its chart bucket and the views value drawn there (marker height)."""
    if marks.empty:
        return marks.assign(bucket=pd.Series(dtype="datetime64[ns]"), y=pd.Series(dtype=float))
    m = marks.copy()
    m["bucket"] = bucket_of(m["mark_day"], freq)
    return m.merge(series[["bucket", "views"]].rename(columns={"views": "y"}), on="bucket", how="left")
