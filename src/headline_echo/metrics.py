"""Derived metrics: turns daily counts into findings. Rebuilt from `daily_joined` on every run.

Tables written (all replaced on each build):
    baseline_daily      per entity/day: views, articles, expected views (baseline), lift
    coverage_events     coverage bursts: consecutive high-coverage days merged into events
    event_metrics       per event: peak lift, excess views, amplification, decay, lead, afterlife
    event_aligned       per event: lift on each day relative to the peak coverage day
    lag_correlation     per entity: correlation of coverage deviations with curiosity deviations by lag
    entity_summary      per entity medians of the event metrics
    category_summary    per category medians of the event metrics
    metrics_meta        when and with which settings the tables were built

Definitions are documented in docs/method.md.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import numpy as np
import pandas as pd

DEFAULTS = {
    "baseline_window": 28,
    "baseline_min_days": 14,
    "burst_min_articles": 4,
    "burst_quantile": 0.9,
    "merge_gap_days": 1,
    "pre_days": 7,
    "post_days": 14,
    "decay_tolerance": 1.1,
    "max_lag": 7,
}
CURIOSITY_LED_LIFT = 1.5  # views this far above baseline before coverage starts


def params(settings: dict | None) -> dict:
    return {**DEFAULTS, **((settings or {}).get("metrics", {}))}


# ---------------------------------------------------------------- baseline


def fill_calendar(daily: pd.DataFrame) -> pd.DataFrame:
    """One row per entity per calendar day. Missing pageview days become NaN (never 0),
    so window arithmetic stays aligned with dates; missing coverage days are 0 articles."""
    daily = daily.copy()
    daily["day"] = pd.to_datetime(daily["day"])
    if daily.empty:
        return daily
    parts = []
    for entity_id, g in daily.groupby("entity_id", sort=False):
        idx = pd.date_range(g["day"].min(), g["day"].max(), freq="D", name="day")
        g = g.set_index("day").reindex(idx)
        g["entity_id"] = entity_id
        g["articles"] = g["articles"].fillna(0)
        parts.append(g.reset_index())
    return pd.concat(parts, ignore_index=True)[["entity_id", "day", "views", "articles"]]


def compute_baseline(df: pd.DataFrame, p: dict) -> pd.DataFrame:
    """Expected views per day: rolling median of the previous N days, corrected for weekday rhythm.

    The current day is excluded (shift) so a spike cannot raise its own baseline. The median
    makes the baseline robust to short spikes inside the window.
    """
    out = []
    for _, g in df.sort_values("day").groupby("entity_id", sort=False):
        g = g.copy()
        rolling = g["views"].rolling(p["baseline_window"], min_periods=p["baseline_min_days"]).median().shift(1)
        weekday = g["day"].dt.day_of_week
        ratio = (g["views"] / rolling).replace([np.inf, -np.inf], np.nan)
        factors = ratio.groupby(weekday).median()
        factor = weekday.map(factors).fillna(1.0)
        g["baseline"] = rolling * factor
        g["lift"] = g["views"] / g["baseline"]
        out.append(g)
    result = pd.concat(out, ignore_index=True) if out else df.assign(baseline=np.nan, lift=np.nan)
    result["lift"] = result["lift"].replace([np.inf, -np.inf], np.nan)
    return result


# ---------------------------------------------------------------- events


def detect_events(g: pd.DataFrame, p: dict) -> list[tuple[int, int]]:
    """Return (start_index, end_index) pairs of coverage bursts for one entity (positional indices)."""
    articles = g["articles"].to_numpy()
    if len(articles) == 0:
        return []
    threshold = np.quantile(articles, p["burst_quantile"])
    burst = (articles >= p["burst_min_articles"]) & (articles >= threshold)
    events: list[list[int]] = []
    for i in np.flatnonzero(burst):
        if events and i - events[-1][1] - 1 <= p["merge_gap_days"]:
            events[-1][1] = i
        else:
            events.append([i, i])
    return [(s, e) for s, e in events]


def event_rows(g: pd.DataFrame, p: dict) -> tuple[list[dict], list[dict]]:
    """Metrics and aligned curves for all events of one entity. `g` is sorted, contiguous days."""
    g = g.reset_index(drop=True)
    n = len(g)
    views, base, lift, arts = (g[c].to_numpy(dtype=float) for c in ("views", "baseline", "lift", "articles"))
    metrics, aligned = [], []
    for s, e in detect_events(g, p):
        if np.isnan(base[s]):
            continue  # no trustworthy baseline yet (start of the data)
        peak_art = s + int(np.argmax(arts[s : e + 1]))
        win_lo, win_hi = max(s - 1, 0), min(e + p["post_days"], n - 1)
        excess = float(np.nansum(views[win_lo : win_hi + 1] - base[win_lo : win_hi + 1]))
        total_articles = float(arts[s : e + 1].sum())

        peak_lo, peak_hi = max(s - 1, 0), min(e + 3, n - 1)
        peak_view = peak_lo + int(np.nanargmax(lift[peak_lo : peak_hi + 1]))
        decay = np.nan
        for d in range(peak_view, win_hi + 1):
            if views[d] <= base[d] * p["decay_tolerance"]:
                decay = float(d - peak_view)
                break

        lead_days = 0
        for d in range(s - 1, max(s - 1 - p["pre_days"], -1), -1):
            if lift[d] >= CURIOSITY_LED_LIFT:
                lead_days += 1
            else:
                break

        after_lo, after_hi = e + 8, e + p["post_days"]
        afterlife = float(np.nanmedian(lift[after_lo : after_hi + 1])) if after_hi < n else np.nan

        event_id = f"{g.loc[s, 'entity_id']}:{g.loc[s, 'day'].date()}"
        metrics.append({
            "event_id": event_id,
            "entity_id": g.loc[s, "entity_id"],
            "start_day": g.loc[s, "day"],
            "end_day": g.loc[e, "day"],
            "peak_article_day": g.loc[peak_art, "day"],
            "peak_view_day": g.loc[peak_view, "day"],
            "duration_days": e - s + 1,
            "articles": total_articles,
            "peak_lift": float(lift[peak_view]),
            "excess_views": excess,
            "amplification": excess / total_articles if total_articles else np.nan,
            "decay_days": decay,
            "decay_censored": bool(np.isnan(decay)),
            "lead_days": lead_days,
            "curiosity_led": lead_days > 0,
            "afterlife_lift": afterlife,
            "complete": e + p["post_days"] < n,
        })
        for rel in range(-p["pre_days"], p["post_days"] + 1):
            d = peak_art + rel
            if 0 <= d < n and not np.isnan(lift[d]):
                aligned.append({"event_id": event_id, "entity_id": g.loc[s, "entity_id"], "rel_day": rel, "lift": float(lift[d])})
    return metrics, aligned


# ---------------------------------------------------------------- lead / lag


def lag_correlations(g: pd.DataFrame, p: dict) -> list[dict]:
    """Spearman correlation between coverage deviation on day t and curiosity deviation on day t+lag.

    Deviations (not raw counts) remove shared trends and weekly rhythm, which otherwise make
    every lag look correlated.
    """
    g = g.reset_index(drop=True)
    art_base = g["articles"].rolling(p["baseline_window"], min_periods=p["baseline_min_days"]).median().shift(1)
    x = g["articles"] - art_base
    y = np.log(g["lift"])
    rows = []
    for lag in range(-p["max_lag"], p["max_lag"] + 1):
        pair = pd.DataFrame({"x": x, "y": y.shift(-lag)}).dropna()
        corr = pair["x"].rank().corr(pair["y"].rank()) if len(pair) > 10 and pair["x"].nunique() > 1 else np.nan
        rows.append({"entity_id": g.loc[0, "entity_id"], "lag": lag, "corr": corr, "n": len(pair)})
    return rows


# ---------------------------------------------------------------- summaries


def summarise(entities: pd.DataFrame, base: pd.DataFrame, events: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    daily = base.groupby("entity_id").agg(
        days=("day", "count"), mean_views=("views", "mean"), total_articles=("articles", "sum")
    )
    ev = events.groupby("entity_id").agg(
        n_events=("event_id", "count"),
        median_amplification=("amplification", "median"),
        median_peak_lift=("peak_lift", "median"),
        median_decay_days=("decay_days", "median"),
        share_curiosity_led=("curiosity_led", "mean"),
    ) if not events.empty else pd.DataFrame()
    entity = entities.set_index("entity_id").join(daily, how="inner").join(ev).reset_index()
    entity["n_events"] = entity.get("n_events", pd.Series(0, index=entity.index)).fillna(0).astype(int)

    ev_cat = events.merge(entities[["entity_id", "category"]], on="entity_id")
    if ev_cat.empty:
        category = pd.DataFrame(columns=["category", "n_entities", "n_events"])
    else:
        category = ev_cat.groupby("category").agg(
            n_events=("event_id", "count"),
            median_amplification=("amplification", "median"),
            median_peak_lift=("peak_lift", "median"),
            median_decay_days=("decay_days", "median"),
            share_curiosity_led=("curiosity_led", "mean"),
        ).reset_index()
    counts = entity.groupby("category")["entity_id"].count().rename("n_entities").reset_index()
    category = counts.merge(category, on="category", how="left")
    category["n_events"] = category["n_events"].fillna(0).astype(int)
    return entity, category


# ---------------------------------------------------------------- build


def compute(daily: pd.DataFrame, entities: pd.DataFrame, settings: dict | None = None) -> dict[str, pd.DataFrame]:
    """Pure function: inputs -> all metric tables. Used by build() and by the tests."""
    p = params(settings)
    daily = fill_calendar(daily)
    base = compute_baseline(daily, p)

    metric_rows, aligned_rows, lag_rows = [], [], []
    for _, g in base.sort_values("day").groupby("entity_id", sort=False):
        m, a = event_rows(g, p)
        metric_rows += m
        aligned_rows += a
        lag_rows += lag_correlations(g, p)

    event_cols = ["event_id", "entity_id", "start_day", "end_day", "peak_article_day", "peak_view_day", "duration_days", "articles",
                  "peak_lift", "excess_views", "amplification", "decay_days", "decay_censored", "lead_days",
                  "curiosity_led", "afterlife_lift", "complete"]
    events = pd.DataFrame(metric_rows, columns=event_cols)
    aligned = pd.DataFrame(aligned_rows, columns=["event_id", "entity_id", "rel_day", "lift"])
    lags = pd.DataFrame(lag_rows, columns=["entity_id", "lag", "corr", "n"])
    entity_summary, category_summary = summarise(entities, base, events)

    cat = entities[["entity_id", "category"]]
    return {
        "baseline_daily": base,
        "coverage_events": events[["event_id", "entity_id", "start_day", "end_day", "duration_days", "articles"]],
        "event_metrics": events.merge(cat, on="entity_id", how="left"),
        "event_aligned": aligned.merge(cat, on="entity_id", how="left"),
        "lag_correlation": lags.merge(cat, on="entity_id", how="left"),
        "entity_summary": entity_summary,
        "category_summary": category_summary,
    }


def build(con, settings: dict | None = None) -> dict[str, int]:
    daily = con.execute("SELECT * FROM daily_joined").df()
    entities = con.execute("SELECT entity_id, category, display_name FROM entities").df()
    entities["category"] = entities["category"].fillna("uncategorised")
    tables = compute(daily, entities, settings)
    for name, frame in tables.items():
        con.register("_frame", frame)
        con.execute(f"CREATE OR REPLACE TABLE {name} AS SELECT * FROM _frame")
        con.unregister("_frame")
    con.execute("CREATE OR REPLACE TABLE metrics_meta (built_at TIMESTAMP, last_day DATE, params VARCHAR)")
    last_day = daily["day"].max() if not daily.empty else None
    con.execute("INSERT INTO metrics_meta VALUES (?, ?, ?)",
                [datetime.now(UTC).replace(tzinfo=None), last_day, json.dumps(params(settings))])
    return {name: len(frame) for name, frame in tables.items()}
