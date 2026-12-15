"""Altair chart builders for the dark dashboard. Pure functions: DataFrame in, chart out.

Colour rules (same on every chart): Guardian coverage = amber, Wikipedia views = blue,
expected views = grey dashed; categories have fixed colours that differ in lightness too.
"""

from __future__ import annotations

import altair as alt
import pandas as pd

COVERAGE = "#f2a541"
VIEWS = "#4da3ff"
EXPECTED = "#7d8796"
BAND = "#233041"
MUTED = "#5b6574"
INK = "#e6edf3"
GROUND = "#0d1117"
PAPER = "#161b22"

CATEGORY_COLORS = {
    "geopolitics": "#4da3ff",
    "technology": "#b48cff",
    "environment": "#4cc38a",
    "economy": "#f2a541",
    "science_health": "#ff7a90",
    "people": "#e9d36c",
    "culture_sport": "#5ed4d6",
}
EXTRA_COLORS = ["#ff9e57", "#8bd17c", "#c9a0ff", "#ffd479", "#79c0ff"]

AXIS = {"labelColor": "#9aa4b2", "titleColor": "#9aa4b2", "gridColor": "#262d38", "domainColor": "#2a313c",
        "tickColor": "#2a313c", "labelFontSize": 12, "titleFontSize": 12, "titleFontWeight": 400}


def category_color(category: str, known=None) -> str:
    if category in CATEGORY_COLORS:
        return CATEGORY_COLORS[category]
    others = sorted(set(known or []) - set(CATEGORY_COLORS))
    return EXTRA_COLORS[others.index(category) % len(EXTRA_COLORS)] if category in others else "#9aa4b2"


def category_scale(categories) -> alt.Scale:
    cats = sorted(set(categories))
    return alt.Scale(domain=cats, range=[category_color(c, cats) for c in cats])


def _style(chart):
    return (chart.configure(background="transparent")
            .configure_axis(**AXIS).configure_view(strokeWidth=0)
            .configure_legend(labelColor=INK, titleColor="#9aa4b2", orient="bottom", labelFontSize=12))


def _x(freq: str, domain=None) -> alt.X:
    fmt = "%a %d %b" if freq == "D" else "%d %b"
    scale = alt.Scale(domain=domain) if domain else alt.Undefined
    return alt.X("bucket:T", title=None, scale=scale, axis=alt.Axis(format=fmt, labelAngle=0, tickCount=7, grid=False))


def _bar_size(series: pd.DataFrame) -> int:
    n = max(len(series), 1)
    return 28 if n <= 8 else 14 if n <= 31 else 8


def _mark_layers(marks: pd.DataFrame, freq: str, domain=None) -> list:
    """Numbered spike markers: a ring above the point, the number inside, tooltip with the story."""
    if marks.empty or marks["y"].isna().all():
        return []
    tip = [alt.Tooltip("label:N", title="Spike"), alt.Tooltip("mark_day:T", title="Peak curiosity", format="%d %b %Y"),
           alt.Tooltip("name:N", title="Tag"), alt.Tooltip("headline:N", title="Headline"),
           alt.Tooltip("peak_lift:Q", title="Views vs expected", format=".2f"),
           alt.Tooltip("articles:Q", title="Articles in burst")]
    m = marks.dropna(subset=["y"]).assign(label=lambda d: d["n"].astype(str))
    base = alt.Chart(m).encode(x=_x(freq, domain), y=alt.Y("y:Q"), tooltip=tip)
    dot = base.mark_circle(size=70, color=VIEWS, opacity=1, stroke=PAPER, strokeWidth=2)
    ring = base.mark_point(shape="circle", size=560, filled=True, fill=GROUND, strokeWidth=2.5, yOffset=-26, opacity=1).encode(
        stroke=alt.Color("color:N", scale=None))
    num = base.mark_text(fontSize=13, fontWeight="bold", yOffset=-26).encode(
        text="label:N", color=alt.Color("color:N", scale=None))
    return [dot, ring, num]


def _tip(freq: str) -> list:
    return [alt.Tooltip("bucket:T", title="Week of" if freq == "W" else "Day", format="%d %b %Y"),
            alt.Tooltip("articles:Q", title="Guardian articles"), alt.Tooltip("views:Q", title="Wikipedia views", format=","),
            alt.Tooltip("baseline:Q", title="Expected views", format=",.0f"), alt.Tooltip("lift:Q", title="vs expected", format=".2f")]


def coverage_curiosity(series: pd.DataFrame, marks: pd.DataFrame, freq: str, domain=None):
    """Main chart: article bars (right axis), views line and expected views (left axis), spike markers."""
    x, tip = _x(freq, domain), _tip(freq)
    bars = alt.Chart(series).mark_bar(color=COVERAGE, opacity=0.85, size=_bar_size(series),
                                      cornerRadiusTopLeft=2, cornerRadiusTopRight=2).encode(
        x=x, y=alt.Y("articles:Q", title="Guardian articles", axis=alt.Axis(orient="right", grid=False),
                     scale=alt.Scale(domainMax=float(series["articles"].max() or 1) * 1.6)), tooltip=tip)
    top = float(max(series["views"].max(), series["baseline"].max()) or 1) * 1.25
    views_y = alt.Y("views:Q", title="Wikipedia views", axis=alt.Axis(format="~s"), scale=alt.Scale(zero=False, domainMax=top))
    expected = alt.Chart(series).mark_line(color=EXPECTED, strokeDash=[5, 4], strokeWidth=1.5).encode(x=x, y=alt.Y("baseline:Q"))
    views = alt.Chart(series).mark_line(color=VIEWS, strokeWidth=2.5, point=alt.OverlayMarkDef(color=VIEWS, size=22)).encode(
        x=x, y=views_y, tooltip=tip)
    right = alt.layer(views, expected, *_mark_layers(marks, freq, domain))
    return _style(alt.layer(bars, right).resolve_scale(y="independent").properties(height=360))


def tag_views(series: pd.DataFrame, bursts: pd.DataFrame, marks: pd.DataFrame, freq: str, domain=None):
    """Drill-down chart: views against the expected range (±10%), bursts shaded, spike markers."""
    x, tip = _x(freq, domain), _tip(freq)
    s = series.assign(lo=series["baseline"] * 0.9, hi=series["baseline"] * 1.1)
    top = float(max(s["views"].max(), s["hi"].max()) or 1) * 1.25
    y = alt.Y("views:Q", title="Wikipedia views", axis=alt.Axis(format="~s"), scale=alt.Scale(zero=False, domainMax=top))
    layers = []
    if not bursts.empty:
        layers.append(alt.Chart(bursts).mark_rect(color=COVERAGE, opacity=0.14, clip=True).encode(
            x=alt.X("start:T", scale=alt.Scale(domain=domain) if domain else alt.Undefined), x2="end:T",
            tooltip=[alt.Tooltip("label:N", title="Coverage burst")]))
    layers += [
        alt.Chart(s).mark_area(color=BAND, opacity=0.95).encode(x=x, y=alt.Y("lo:Q"), y2="hi:Q"),
        alt.Chart(s).mark_line(color=VIEWS, strokeWidth=2.5, point=alt.OverlayMarkDef(color=VIEWS, size=22)).encode(x=x, y=y, tooltip=tip),
        *_mark_layers(marks, freq, domain),
    ]
    return _style(alt.layer(*layers).properties(height=300))


def tag_articles(series: pd.DataFrame, freq: str, domain=None):
    return _style(alt.Chart(series).mark_bar(color=COVERAGE, size=_bar_size(series),
                                             cornerRadiusTopLeft=2, cornerRadiusTopRight=2).encode(
        x=_x(freq, domain), y=alt.Y("articles:Q", title="Articles", axis=alt.Axis(tickCount=3)),
        tooltip=_tip(freq)).properties(height=120))


def lag_bars(lags: pd.DataFrame):
    data = lags.copy()
    data["side"] = data["lag"].map(lambda v: "after coverage" if v >= 0 else "before coverage")
    return _style(alt.Chart(data).mark_bar(cornerRadiusTopLeft=2, cornerRadiusTopRight=2).encode(
        x=alt.X("lag:O", title="Days (positive = curiosity after coverage)", axis=alt.Axis(labelAngle=0)),
        y=alt.Y("corr:Q", title="Correlation"),
        color=alt.Color("side:N", title=None, scale=alt.Scale(domain=["after coverage", "before coverage"], range=[VIEWS, MUTED])),
        tooltip=[alt.Tooltip("lag:O", title="Lag (days)"), alt.Tooltip("corr:Q", format=".3f", title="Correlation")],
    ).properties(height=230))


# ---------------------------------------------------------------- coverage bursts page


def amplification_scatter(events: pd.DataFrame):
    return _style(alt.Chart(events).mark_circle(size=70, opacity=0.85).encode(
        x=alt.X("articles:Q", title="Articles in the burst", scale=alt.Scale(type="log")),
        y=alt.Y("excess_views:Q", title="Extra views (above expected)", axis=alt.Axis(format="~s")),
        color=alt.Color("category:N", title="Category", scale=category_scale(events["category"])),
        tooltip=[alt.Tooltip("name:N", title="Tag"), alt.Tooltip("start_day:T", title="Start"),
                 alt.Tooltip("articles:Q"), alt.Tooltip("excess_views:Q", format=",.0f", title="Extra views"),
                 alt.Tooltip("amplification:Q", format=",.0f", title="Views per article"),
                 alt.Tooltip("peak_lift:Q", format=".2f", title="Peak lift")],
    ).properties(height=340))


def decay_boxes(events: pd.DataFrame):
    data = events.dropna(subset=["decay_days"])
    return _style(alt.Chart(data).mark_boxplot(extent="min-max", size=26, median={"color": INK}).encode(
        x=alt.X("category:N", title=None, sort="-y", axis=alt.Axis(labelAngle=-30)),
        y=alt.Y("decay_days:Q", title="Days back to normal"),
        color=alt.Color("category:N", legend=None, scale=category_scale(data["category"])),
    ).properties(height=340))


def event_curve(aligned: pd.DataFrame):
    line = alt.Chart(aligned).mark_line(point=True, color=VIEWS).encode(
        x=alt.X("rel_day:Q", title="Days from peak coverage"),
        y=alt.Y("lift:Q", title="Views ÷ expected", scale=alt.Scale(zero=False)),
        tooltip=[alt.Tooltip("rel_day:Q", title="Day"), alt.Tooltip("lift:Q", format=".2f")])
    one = alt.Chart(pd.DataFrame({"y": [1.0]})).mark_rule(color=EXPECTED, strokeDash=[4, 4]).encode(y="y:Q")
    return _style((line + one).properties(height=240))
