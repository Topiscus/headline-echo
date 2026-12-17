"""Altair chart builders for the dark dashboard. Pure functions: DataFrame in, chart out.

Colour rules (same on every chart): Guardian coverage = amber, Wikipedia views = blue,
expected views = grey dashed; categories have fixed colours that differ in lightness too.
"""

from __future__ import annotations

import altair as alt
import numpy as np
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
        "tickColor": "#2a313c", "labelFontSize": 13, "titleFontSize": 13, "titleFontWeight": 400}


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
            .configure_legend(labelColor=INK, titleColor="#9aa4b2", orient="bottom", labelFontSize=13, titleFontSize=13, symbolSize=120))


def _x(freq: str, domain=None) -> alt.X:
    fmt = "%a %d %b" if freq == "D" else "%d %b"
    scale = alt.Scale(domain=domain) if domain else alt.Undefined
    return alt.X("bucket:T", title=None, scale=scale, axis=alt.Axis(format=fmt, labelAngle=0, tickCount=7, grid=False))


def _bar_size(series: pd.DataFrame) -> int:
    n = max(len(series), 1)
    return 28 if n <= 8 else 14 if n <= 31 else 8


UNKNOWN = "#c9d1d9"


def _mark_layers(marks: pd.DataFrame, freq: str, domain=None) -> list:
    """Spike markers above the views line: solid numbered rings for coverage bursts,
    dashed '?' rings for curiosity spikes with no coverage found. Hover shows the story."""
    if marks.empty or "y" not in marks or marks["y"].isna().all():
        return []
    m = marks.dropna(subset=["y"]).copy()
    if "kind" not in m:
        m["kind"] = "burst"
    if "label" not in m:
        m["label"] = m["n"].astype(str)
    m["what"] = m["kind"].map({"burst": "Burst of Guardian articles", "unknown": "Views spike, no Guardian article within 2 days"})
    tip = [alt.Tooltip("what:N", title=" "), alt.Tooltip("mark_day:T", title="Peak curiosity", format="%d %b %Y"),
           alt.Tooltip("name:N", title="Tag"), alt.Tooltip("headline:N", title="Story"),
           alt.Tooltip("peak_lift:Q", title="Views vs expected", format=".2f")]
    layers = [alt.Chart(m).mark_circle(size=70, color=VIEWS, opacity=1, stroke=PAPER, strokeWidth=2).encode(
        x=_x(freq, domain), y=alt.Y("y:Q"), tooltip=tip)]
    for kind, dash in (("burst", []), ("unknown", [3, 2])):
        part = m[m["kind"] == kind]
        if part.empty:
            continue
        base = alt.Chart(part).encode(x=_x(freq, domain), y=alt.Y("y:Q"), tooltip=tip)
        layers.append(base.mark_point(shape="circle", size=560, filled=True, fill=GROUND, strokeWidth=2.5,
                                      strokeDash=dash, yOffset=-26, opacity=1).encode(stroke=alt.Color("color:N", scale=None)))
        layers.append(base.mark_text(fontSize=13, fontWeight="bold", yOffset=-26).encode(
            text="label:N", color=alt.Color("color:N", scale=None)))
    return layers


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
            tooltip=[alt.Tooltip("label:N", title="Burst of Guardian articles")]))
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


# ---------------------------------------------------------------- v3 visuals


def category_lanes(lanes: pd.DataFrame, freq: str, domain=None):
    """One thin curiosity line per category (views ÷ expected) on the main chart's time axis.
    Drawn as a single chart (one row per category) so it fills the page width.
    Clicking a lane selects that category (point selection named 'lane')."""
    cats = sorted(lanes["category"].unique())
    labels = {c: lanes.loc[lanes["category"] == c, "label"].iloc[0] for c in cats}
    order = list(reversed(cats))  # first category at the top
    d = lanes.copy()
    dev = np.log(d["lift"].clip(lower=0.05))
    span = float(dev.abs().max() or 1.0)
    d["row"] = d["category"].map({c: i for i, c in enumerate(order)})
    d["y"] = d["row"] + 0.5 + (dev / span * 0.42).clip(-0.45, 0.45)   # each lane's wiggle stays in its row
    expr = " : ".join(f"datum.value == {i + 0.5} ? '{labels[c].replace(chr(39), '')}'" for i, c in enumerate(order)) + " : ''"
    y = alt.Y("y:Q", title=None, scale=alt.Scale(domain=[0, len(order)], nice=False, zero=False),
              axis=alt.Axis(values=[i + 0.5 for i in range(len(order))], labelExpr=expr, grid=False, ticks=False,
                            domain=False, labelColor="#c9d1d9", labelFontSize=13, labelPadding=10))
    pick = alt.selection_point(fields=["category"], name="lane", on="click")
    base = alt.Chart(d).encode(x=_x(freq, domain))
    guide = alt.Chart(pd.DataFrame({"y": [i + 0.5 for i in range(len(order))]})).mark_rule(
        color="#2a313c", strokeDash=[2, 3]).encode(y=y)
    line = base.mark_line(strokeWidth=2).encode(
        y=y, detail="category:N",
        color=alt.Color("category:N", scale=category_scale(cats), legend=None),
        tooltip=[alt.Tooltip("label:N", title="Category"), alt.Tooltip("bucket:T", format="%d %b %Y", title="Date"),
                 alt.Tooltip("lift:Q", format=".2f", title="Views ÷ expected")])
    hit = base.mark_line(strokeWidth=16, opacity=0).encode(y=y, detail="category:N").add_params(pick)
    return _style(alt.layer(guide, line, hit).properties(height=44 * len(order)))


def fatigue_slope(df: pd.DataFrame, then_label: str, now_label: str):
    """Slope chart: extra views per article, three months before vs the last three months."""
    if "highlight" not in df:
        df = df.assign(highlight=True)
    long = pd.concat([df.assign(when=then_label, value=df["then"]), df.assign(when=now_label, value=df["now"])])
    order = [then_label, now_label]
    x = alt.X("when:N", title=None, sort=order, axis=alt.Axis(labelAngle=0, labelFontSize=12), scale=alt.Scale(padding=0.15))
    color = alt.Color("category:N", scale=category_scale(df["category"]), legend=None)
    tip = [alt.Tooltip("name:N", title="Topic"), alt.Tooltip("then:Q", format=",.0f", title=then_label),
           alt.Tooltip("now:Q", format=",.0f", title=now_label), alt.Tooltip("change:Q", format="+.0f", title="Change %"),
           alt.Tooltip("bursts:Q", title="Bursts compared")]
    # Only the topics named in the lists beside the chart are coloured and labelled; the rest stay grey.
    hl = long[long["highlight"]]
    muted = alt.Chart(long[~long["highlight"]]).mark_line(strokeWidth=1.2, color="#3a4350", point=alt.OverlayMarkDef(size=16, color="#3a4350")).encode(
        x=x, y=alt.Y("value:Q", title="Extra views per Guardian article", axis=alt.Axis(format="~s")), detail="name:N", tooltip=tip)
    lines = alt.Chart(hl).mark_line(strokeWidth=2.5, point=alt.OverlayMarkDef(size=40)).encode(
        x=x, y="value:Q", color=color, detail="name:N", tooltip=tip)
    ends = hl[hl["when"] == now_label].sort_values("value").copy()
    gap = (long["value"].max() - long["value"].min() or 1) * 0.045   # about one text line at 340 px
    placed = []
    for v in ends["value"]:                       # push labels up until they no longer overlap
        placed.append(max(v, placed[-1] + gap) if placed else v)
    ends["label_y"] = placed
    labels = alt.Chart(ends).mark_text(align="left", dx=10, fontSize=13).encode(
        x=x, y="label_y:Q", text="name:N", color=color)
    lines = alt.layer(muted, lines)
    return _style(alt.layer(lines, labels).properties(height=340))


def topic_map(nodes: pd.DataFrame, links: pd.DataFrame, focus: str | None):
    """Topics placed by how their curiosity moves together. Solid grey: covered together by the Guardian;
    dashed amber: a public link only. Clicking a topic selects it (point selection named 'topic')."""
    axis = alt.Axis(labels=False, ticks=False, grid=False, domain=False, title=None)
    sx, sy = alt.Scale(domain=[-0.08, 1.08]), alt.Scale(domain=[-0.1, 1.08])
    layers = []
    for covered, color, dash in ((True, "#8b96a5", []), (False, COVERAGE, [5, 4])):
        part = links[links["covered"] == covered]
        if part.empty:
            continue
        layers.append(alt.Chart(part).mark_rule(strokeDash=dash, color=color).encode(
            x=alt.X("x:Q", scale=sx, axis=axis), y=alt.Y("y:Q", scale=sy, axis=axis), x2="x2:Q", y2="y2:Q",
            strokeWidth=alt.StrokeWidth("r:Q", scale=alt.Scale(domain=[0.3, 1.0], range=[1.2, 6]), legend=None),
            opacity=alt.Opacity("alpha:Q", scale=None),
            tooltip=[alt.Tooltip("pair:N", title="Pair"), alt.Tooltip("r:Q", format=".0%", title="Spike days shared"),
                     alt.Tooltip("days:Q", title="Days in common"), alt.Tooltip("shared:Q", title="Shared Guardian articles")]))
    pick = alt.selection_point(fields=["entity_id"], name="topic", on="click")
    cats = sorted(nodes["category"].unique())
    base = alt.Chart(nodes).encode(x=alt.X("x:Q", scale=sx, axis=axis), y=alt.Y("y:Q", scale=sy, axis=axis))
    layers.append(base.mark_circle(stroke=GROUND, strokeWidth=2).encode(
        size=alt.Size("views:Q", scale=alt.Scale(range=[180, 2000]), legend=None),
        color=alt.Color("category:N", scale=category_scale(cats), legend=alt.Legend(title="Category", orient="bottom", labelExpr="upper(substring(datum.label, 0, 1)) + replace(substring(datum.label, 1), '_', ' & ')")),
        opacity=alt.Opacity("alpha:Q", scale=None),
        tooltip=[alt.Tooltip("name:N", title="Topic"), alt.Tooltip("category:N"), alt.Tooltip("views:Q", format=",", title="Wikipedia views"),
                 alt.Tooltip("links:Q", title="Links on map")]).add_params(pick))
    for bold in (False, True):  # the focused topic's label is drawn bold
        part = nodes[(nodes["entity_id"] == focus) == bold]
        if not part.empty:
            weight = "bold" if bold else "normal"
            enc = dict(x=alt.X("x:Q", scale=sx, axis=axis), y=alt.Y("y:Q", scale=sy, axis=axis), text="name:N",
                       opacity=alt.Opacity("alpha:Q", scale=None))
            # A halo in the background colour keeps labels readable where they cross lines or other topics.
            layers.append(alt.Chart(part).mark_text(dy=-18, fontSize=14, fontWeight=weight, color=GROUND, stroke=GROUND,
                                                    strokeWidth=4, strokeJoin="round").encode(**enc))
            layers.append(alt.Chart(part).mark_text(dy=-18, fontSize=14, color=INK, fontWeight=weight).encode(**enc))
    return _style(alt.layer(*layers).properties(height=640))
