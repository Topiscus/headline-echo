"""Altair chart builders. Pure functions: DataFrame in, chart out."""

from __future__ import annotations

import altair as alt
import pandas as pd

VIEWS = "#2a6fdb"
BASELINE = "#8a8f98"
COVERAGE = "#9aa0a6"
EVENT = "#f2a541"


def _rule_y(value: float) -> alt.Chart:
    return alt.Chart(pd.DataFrame({"y": [value]})).mark_rule(color="#444", strokeWidth=0.8).encode(y="y:Q")


def aligned_curve(aligned: pd.DataFrame) -> alt.Chart:
    """Median lift by day relative to peak coverage, one line per category. The main chart."""
    data = (aligned.groupby(["category", "rel_day"])
            .agg(lift=("lift", "median"), events=("event_id", "nunique")).reset_index())
    lines = alt.Chart(data).mark_line(point=alt.OverlayMarkDef(size=25)).encode(
        x=alt.X("rel_day:Q", title="Days from peak coverage", scale=alt.Scale(nice=False)),
        y=alt.Y("lift:Q", title="Median curiosity (views ÷ expected)", scale=alt.Scale(zero=False)),
        color=alt.Color("category:N", title="Category"),
        tooltip=[alt.Tooltip("category:N"), alt.Tooltip("rel_day:Q", title="day"),
                 alt.Tooltip("lift:Q", format=".2f", title="median lift"), alt.Tooltip("events:Q")],
    )
    zero = alt.Chart(pd.DataFrame({"x": [0]})).mark_rule(strokeDash=[3, 3], color="#444").encode(x="x:Q")
    return (lines + _rule_y(1.0) + zero).properties(height=360)


def timeline(daily: pd.DataFrame, events: pd.DataFrame) -> tuple[alt.LayerChart, alt.Chart]:
    """Views vs. expected range with event shading, and daily coverage underneath (two charts)."""
    daily = daily.copy()
    daily["day"] = pd.to_datetime(daily["day"])
    x = alt.X("day:T", title=None)
    tip = [alt.Tooltip("day:T"), alt.Tooltip("views:Q", format=","), alt.Tooltip("baseline:Q", format=",.0f"),
           alt.Tooltip("lift:Q", format=".2f"), alt.Tooltip("articles:Q")]

    shading = alt.Chart(events.assign(end=events["end_day"] + pd.Timedelta(days=1))).mark_rect(
        color=EVENT, opacity=0.25).encode(x="start_day:T", x2="end:T")
    base_line = alt.Chart(daily).mark_line(color=BASELINE, strokeDash=[4, 3], strokeWidth=1).encode(x=x, y="baseline:Q")
    views = alt.Chart(daily).mark_line(color=VIEWS, strokeWidth=1.2).encode(
        x=x, y=alt.Y("views:Q", title="Wikipedia views"), tooltip=tip)
    top = (shading + base_line + views).properties(height=260).interactive(bind_y=False)
    bars = alt.Chart(daily).mark_bar(color=COVERAGE).encode(
        x=x, y=alt.Y("articles:Q", title="Guardian articles"), tooltip=tip).properties(height=110)
    return top, bars


def amplification_scatter(events: pd.DataFrame) -> alt.Chart:
    return alt.Chart(events).mark_circle(size=60, opacity=0.75).encode(
        x=alt.X("articles:Q", title="Articles in the event", scale=alt.Scale(type="log")),
        y=alt.Y("excess_views:Q", title="Extra views (above expected)"),
        color=alt.Color("category:N", title="Category"),
        tooltip=[alt.Tooltip("name:N", title="entity"), alt.Tooltip("start_day:T", title="start"),
                 alt.Tooltip("articles:Q"), alt.Tooltip("excess_views:Q", format=",.0f"),
                 alt.Tooltip("amplification:Q", format=",.0f", title="views per article"),
                 alt.Tooltip("peak_lift:Q", format=".2f")],
    ).properties(height=340)


def decay_boxes(events: pd.DataFrame) -> alt.Chart:
    data = events.dropna(subset=["decay_days"])
    return alt.Chart(data).mark_boxplot(extent="min-max", size=28).encode(
        x=alt.X("category:N", title=None, sort="-y"),
        y=alt.Y("decay_days:Q", title="Days back to normal"),
        color=alt.Color("category:N", legend=None),
    ).properties(height=300)


def lag_bars(lags: pd.DataFrame) -> alt.Chart:
    data = lags.groupby("lag")["corr"].median().reset_index()
    data["direction"] = data["lag"].map(lambda v: "curiosity after coverage" if v >= 0 else "curiosity before coverage")
    return alt.Chart(data).mark_bar().encode(
        x=alt.X("lag:O", title="Lag in days (positive = curiosity measured after coverage)"),
        y=alt.Y("corr:Q", title="Median correlation"),
        color=alt.Color("direction:N", title=None, scale=alt.Scale(range=[VIEWS, COVERAGE]),
                        legend=alt.Legend(orient="bottom")),
        tooltip=[alt.Tooltip("lag:O"), alt.Tooltip("corr:Q", format=".3f")],
    ).properties(height=260)


def event_curve(aligned: pd.DataFrame) -> alt.Chart:
    line = alt.Chart(aligned).mark_line(point=True, color=VIEWS).encode(
        x=alt.X("rel_day:Q", title="Days from peak coverage"),
        y=alt.Y("lift:Q", title="Views ÷ expected", scale=alt.Scale(zero=False)),
        tooltip=[alt.Tooltip("rel_day:Q", title="day"), alt.Tooltip("lift:Q", format=".2f")],
    )
    return (line + _rule_y(1.0)).properties(height=220)
