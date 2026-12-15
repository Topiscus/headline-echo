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


# ---------------------------------------------------------------- v2: unexplained spikes and research leads

UNEXPLAINED_LIFT = 3.0     # views this many times expected ...
QUIET_DAYS = 2             # ... with no counted article within this many days either side
LASTING_AFTERLIFE = 1.2    # still this far above normal 8-14 days after a burst
MAX_UNKNOWN_MARKS = 3
MAX_CARDS_PER_KIND = 3


def unexplained_spikes(daily: pd.DataFrame, start, end, min_lift: float = UNEXPLAINED_LIFT) -> pd.DataFrame:
    """Days in [start, end] where curiosity jumped with no Guardian coverage nearby.
    Consecutive flagged days of one tag (within 7 days) are merged into one spike, peak day kept."""
    rows = []
    for entity_id, g in daily.sort_values("day").groupby("entity_id"):
        g = g.set_index("day")
        nearby = g["articles"].rolling(2 * QUIET_DAYS + 1, center=True, min_periods=1).sum()
        hits = g[(g["lift"] >= min_lift) & (nearby == 0)]
        hits = hits[(hits.index >= start) & (hits.index <= end)]
        if hits.empty:
            continue
        group = (hits.index.to_series().diff().dt.days.fillna(99) > 7).cumsum()
        for _, h in hits.groupby(group.values):
            peak_day = h["lift"].idxmax()
            rows.append({"entity_id": entity_id, "name": h["name"].iloc[0], "category": h["category"].iloc[0],
                         "mark_day": peak_day, "first_day": h.index.min(), "last_day": h.index.max(),
                         "days": len(h), "peak_lift": float(h["lift"].max())})
    cols = ["entity_id", "name", "category", "mark_day", "first_day", "last_day", "days", "peak_lift"]
    return pd.DataFrame(rows, columns=cols).sort_values("peak_lift", ascending=False).reset_index(drop=True)


def combine_marks(bursts: pd.DataFrame, unknown: pd.DataFrame, max_unknown: int = MAX_UNKNOWN_MARKS) -> pd.DataFrame:
    """Numbered burst marks plus '?' marks for the strongest unexplained spikes, in date order."""
    b = bursts.assign(kind="burst", label=bursts["n"].astype(str)) if not bursts.empty else pd.DataFrame()
    u = unknown.head(max_unknown).assign(kind="unknown", label="?", articles=0,
                                         headline="No Guardian coverage found nearby — search the web for this date",
                                         url=None) if not unknown.empty else pd.DataFrame()
    out = pd.concat([b, u], ignore_index=True)
    return out.sort_values("mark_day").reset_index(drop=True) if not out.empty else out


def closer_look(events: pd.DataFrame, unknown: pd.DataFrame, start, end, per_kind: int = MAX_CARDS_PER_KIND) -> list[dict]:
    """Research leads, strongest first within each kind: no coverage found, lasting interest, curiosity first."""
    cards: list[dict] = []
    for u in unknown.drop_duplicates("entity_id").head(per_kind).itertuples():
        span = (f"{u.first_day:%d %b}" if u.first_day == u.last_day else f"{u.first_day:%d %b} – {u.last_day:%d %b}") + f" {u.last_day:%Y}"
        cards.append({"kind": "unknown", "entity_id": u.entity_id, "when": span, "day": u.mark_day,
                      "metric": f"Views up to {u.peak_lift:.1f}× normal" + (f" on {u.days} days" if u.days > 1 else "")
                                + " · no Guardian article within two days",
                      "question": "Curiosity jumped while the Guardian published nothing on this topic. "
                                  "What happened, and where did people hear about it?"})
    ev = events[(events["start_day"] >= start) & (events["start_day"] <= end)]
    complete = ev["complete"] if "complete" in ev else True
    lasting = ev[(ev["afterlife_lift"] >= LASTING_AFTERLIFE) & complete].sort_values("afterlife_lift", ascending=False)
    for e in lasting.drop_duplicates("entity_id").head(per_kind).itertuples():
        cards.append({"kind": "lasting", "entity_id": e.entity_id, "when": f"After {e.start_day:%d %b %Y}", "day": e.start_day,
                      "metric": f"Still {e.afterlife_lift:.1f}× normal 8–14 days after the coverage",
                      "question": "Interest outlasted the news cycle. What kept people reading after the headlines stopped?"})
    first = ev[ev["lead_days"] >= 1].sort_values(["lead_days", "peak_lift"], ascending=False)
    for e in first.drop_duplicates("entity_id").head(per_kind).itertuples():
        cards.append({"kind": "first", "entity_id": e.entity_id, "when": f"{e.start_day:%d %b %Y}", "day": e.start_day,
                      "metric": f"Views at least 1.5× normal for {int(e.lead_days)} day{'s' if e.lead_days > 1 else ''} before the first article",
                      "question": "People were looking this up before the Guardian covered it. Where did the interest start?"})
    return cards
