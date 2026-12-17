"""Dashboard pages. They read finished metric tables and do only display-level arithmetic
(period sums, filters); the calculations live in metrics.py and ui/analysis.py."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from headline_echo.config import ROOT
from headline_echo.ui import analysis, charts, data
from headline_echo.ui.periods import (
    DEFAULT_PERIOD,
    PERIODS,
    bucket_series,
    has_full_history,
    pct_change,
    window,
    x_domain,
)

PAGES: dict = {}  # filled by app.py, so pages can link to each other


# ------------------------------------------------------------------ helpers


def _fmt(value, spec: str = ",.0f", suffix: str = "") -> str:
    return "–" if value is None or pd.isna(value) else f"{value:{spec}}{suffix}"


def _short(n) -> str:
    if n is None or pd.isna(n):
        return "–"
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.1f}k" if n >= 1e4 else f"{n:,.0f}"


CATEGORY_LABELS = {"all": "All tags", "science_health": "Science & health", "culture_sport": "Culture & sport"}


def _cat_label(c: str) -> str:
    return CATEGORY_LABELS.get(c, str(c).replace("_", " ").capitalize())


def _md_escape(text: str) -> str:
    return str(text).replace("[", "\\[").replace("]", "\\]").replace("*", "\\*").replace("_", "\\_")


def _require_metrics() -> bool:
    if not data.db_path().exists():
        st.error(f"No database found at `{data.db_path()}`. Run `uv run headline-echo update`, "
                 "or `uv run headline-echo demo` to try demo data.")
        return False
    if not data.has_metrics():
        st.warning("Metric tables are missing. Run `uv run headline-echo metrics`.")
        return False
    return True


def _period():
    """Time-range switch shared by all pages. Streamlit drops widget state on page changes,
    so the choice is mirrored in a plain session key and restored."""
    if st.session_state.get("period") not in PERIODS:
        st.session_state.period = st.session_state.get("_period", DEFAULT_PERIOD)
    st.segmented_control("Time range", list(PERIODS), format_func=lambda k: PERIODS[k].label, key="period",
                         label_visibility="collapsed")
    choice = st.session_state.period or st.session_state.get("_period", DEFAULT_PERIOD)
    st.session_state._period = choice
    return PERIODS[choice]


def _link(name: str, label: str, **kw) -> None:
    if name in PAGES:
        st.page_link(PAGES[name], label=label, **kw)


def _with_headlines(marks: pd.DataFrame) -> pd.DataFrame:
    """First counted article on each mark's peak-curiosity day (else its busiest coverage day)."""
    heads, urls = [], []
    for m in marks.itertuples():
        art = data.first_article(m.entity_id, m.mark_day) or data.first_article(m.entity_id, m.peak_article_day)
        heads.append(art.get("headline") or "(no headline stored)")
        urls.append(art.get("url"))
    out = marks.assign(headline=heads, url=urls)
    known = list(out["category"].unique()) if "category" in out else []
    out["color"] = [charts.category_color(c, known) for c in out.get("category", pd.Series(dtype=str))]
    return out


def _kpi(col, label: str, value: str, delta: str | None = None, help: str | None = None, delta_color: str = "normal"):
    col.metric(label, value, delta=delta, help=help, border=True, delta_color=delta_color)


# ------------------------------------------------------------------ shared v2 pieces

KIND_BADGE = {"unknown": ":gray-background[? No Guardian coverage]",
              "lasting": ":blue-background[Views stayed high]",
              "first": ":orange-background[Views rose first]"}


def _research_links(row, day=None) -> list[tuple[str, str]]:
    from urllib.parse import quote

    title = quote(str(row["wiki_title"] or row["name"]).replace(" ", "_"))
    links = []
    if day is not None:
        links.append(("Search the web for this date", data.search_url(f"{row['name']} {pd.Timestamp(day):%d %B %Y}")))
    links += [("Wikipedia article", f"https://en.wikipedia.org/wiki/{title}"),
              ("Edit history", f"https://en.wikipedia.org/w/index.php?title={title}&action=history")]
    tag = str(row["tag"])
    if tag and not tag.startswith("query:"):
        links.append(("Guardian topic page", f"https://www.theguardian.com/{tag}"))
    return links


def _marks(ev: pd.DataFrame, unknown: pd.DataFrame, series: pd.DataFrame, period, start, end, max_bursts: int) -> pd.DataFrame:
    bursts = _with_headlines(analysis.select_spikes(ev, start, end, max_bursts))
    unknown = unknown.assign(color=charts.UNKNOWN) if not unknown.empty else unknown
    marks = analysis.combine_marks(bursts, unknown)
    return analysis.place_marks(marks, series, period.freq) if not marks.empty else marks


def _spike_list(marks: pd.DataFrame, show_tag: bool) -> None:
    if marks.empty:
        st.caption("No bursts of Guardian articles or spikes without coverage in this period.")
        return
    lines = []
    for m in marks.itertuples():
        tag = f" · {_md_escape(m.name)}" if show_tag else ""
        day = pd.Timestamp(m.mark_day)
        if m.kind == "unknown":
            search = data.search_url(f"{m.name} {day:%d %B %Y}")
            story = f":gray[No Guardian coverage found] · [search the web for this date ↗]({search})"
        else:
            story = f"[{_md_escape(m.headline)}]({m.url})" if m.url else _md_escape(m.headline)
        lines.append(f"**{m.label}** &nbsp; {day:%d %b %Y}{tag} — {story} &nbsp; :blue[**{m.peak_lift:.2f}×**]")
    st.markdown("  \n".join(lines))


def _open_tag_button(entity_id: str, key: str) -> None:
    if st.button("Open tag →", key=key):
        st.session_state.entity = entity_id
        if "tags" in PAGES:
            st.switch_page(PAGES["tags"])


# ------------------------------------------------------------------ main page


def _select_category_from_lanes() -> None:
    """Callback for clicks on the category lines: switch the page's category filter."""
    try:
        picked = st.session_state["lanes_chart"]["selection"]["lane"]
    except (KeyError, TypeError):
        return
    if picked:
        st.session_state.cat = picked[0]["category"]


def _focus_topic_from_map() -> None:
    try:
        picked = st.session_state["topic_map"]["selection"]["topic"]
    except (KeyError, TypeError):
        return
    st.session_state.focus = picked[0]["entity_id"] if picked else None


def _brief(col, label: str, color: str, title: str, detail: str) -> None:
    with col, st.container(border=True):
        st.markdown(f"<div style='height:3px;background:{color};border-radius:2px;margin:-4px 0 8px'></div>"
                    f"<div style='font-size:13px;font-weight:600;letter-spacing:.04em;text-transform:uppercase;color:{color}'>{label}</div>"
                    f"<div style='font-size:17px;font-weight:600;margin:4px 0'>{title}</div>"
                    f"<div style='font-size:15px;color:#b3bcc8;line-height:1.5'>{detail}</div>", unsafe_allow_html=True)


def _spike_table(marks: pd.DataFrame, daily: pd.DataFrame, events: pd.DataFrame, show_tag: bool) -> None:
    if marks.empty:
        st.caption("No bursts of Guardian articles or spikes without coverage in this period.")
        return
    views = daily.set_index(["entity_id", "day"])["views"]
    decay = events.set_index("event_id")["decay_days"] if "event_id" in events else pd.Series(dtype=float)
    rows = []
    for m in marks.itertuples():
        day = pd.Timestamp(m.mark_day)
        unknown = m.kind == "unknown"
        lasted = None if unknown or pd.isna(getattr(m, "event_id", None)) else decay.get(m.event_id)
        rows.append({
            "n": m.label, "day": day, "story": "No Guardian coverage found nearby" if unknown else m.headline,
            "tag": m.name, "peak": views.get((m.entity_id, day)), "lasted": lasted, "lift": m.peak_lift,
            "link": data.search_url(f"{m.name} {day:%d %B %Y}") if unknown else m.url})
    table = pd.DataFrame(rows)
    cols = ["n", "day", "story", "tag", "peak", "lasted", "lift", "link"] if show_tag else ["n", "day", "story", "peak", "lasted", "lift", "link"]
    st.dataframe(table[cols], hide_index=True, width="stretch", column_config={
        "n": st.column_config.TextColumn(" ", width=40, help="Marker on the chart: number = burst of Guardian articles, ? = views spike with no Guardian article within two days"),
        "day": st.column_config.DateColumn("Peak day", format="D MMM YYYY"),
        "story": st.column_config.TextColumn("Story", width="large", help="First Guardian article on the peak-curiosity day"),
        "tag": st.column_config.TextColumn("Topic"),
        "peak": st.column_config.NumberColumn("Peak views", format="localized", help="Wikipedia views on the peak day"),
        "lasted": st.column_config.NumberColumn("Lasted", format="%d days", help="Days until curiosity was back to normal"),
        "lift": st.column_config.NumberColumn("Lift", format="%.2f×"),
        "link": st.column_config.LinkColumn("Link", display_text="Open ↗", help="The article, or a web search for spikes with no coverage"),
    })


def coverage_vs_curiosity() -> None:
    if not _require_metrics():
        return
    daily, last, events = data.daily_all(), data.last_day(), data.events()
    if daily.empty or last is None:
        st.info("No data yet. Run `uv run headline-echo update`.")
        return

    head, ctrl = st.columns([3, 2], vertical_alignment="bottom")
    with head:
        st.title("When do news and curiosity move together?")
        st.caption("Guardian articles and English Wikipedia views per topic. Both usually follow the same events, "
                   "so moving together does not mean one causes the other.")
    with ctrl:
        period = _period()
    cats = sorted(daily["category"].unique())
    if st.session_state.get("cat") not in ["all", *cats]:
        st.session_state.cat = st.session_state.get("_cat", "all") if st.session_state.get("_cat", "all") in ["all", *cats] else "all"
    st.pills("Category", ["all", *cats], format_func=_cat_label, key="cat", label_visibility="collapsed")
    cat = st.session_state.cat or "all"
    st.session_state._cat = cat

    scope = daily if cat == "all" else daily[daily["category"] == cat]
    ev = events if cat == "all" else events[events["category"] == cat]
    start, end, p_start, p_end = window(period, last)
    compare = has_full_history(daily["day"].min(), p_start)
    domain = x_domain(period, start, end)
    totals = scope.groupby("day", as_index=False).agg(views=("views", "sum"), baseline=("baseline", lambda s: s.sum(min_count=1)),
                                                      articles=("articles", "sum"))
    series, prev = bucket_series(totals, period, start, end), bucket_series(totals, period, p_start, p_end)
    unknown = analysis.unexplained_spikes(scope, start, end)
    entities = scope.drop_duplicates("entity_id").set_index("entity_id")

    lift = series["views"].sum() / series["baseline"].sum() if series["baseline"].sum() else None
    prev_lift = prev["views"].sum() / prev["baseline"].sum() if not prev.empty and prev["baseline"].sum() else None
    ev_in = lambda a, b: ev[(ev["start_day"] >= a) & (ev["start_day"] <= b)]
    vpa, prev_vpa = analysis.extra_views_per_article(ev_in(start, end)), analysis.extra_views_per_article(ev_in(p_start, p_end))
    # Absolute change: the median can be near zero or negative, where a percentage misleads.
    d_vpa = vpa - prev_vpa if compare and pd.notna(vpa) and pd.notna(prev_vpa) else None
    k1, k2, k3 = st.columns(3)
    _kpi(k1, "Views vs expected", _fmt(lift, ".2f", "×"),
         None if lift is None or prev_lift is None or not compare else f"{lift - prev_lift:+.2f} vs previous {period.unit}",
         help="Wikipedia views divided by each topic's expected views for those days (1.00 = normal).")
    _kpi(k2, "Extra views per Guardian article", _fmt(vpa), None if d_vpa is None else f"{d_vpa:+,.0f} vs previous {period.unit}",
         help="Median extra Wikipedia views per Guardian article across the bursts of articles in this period. "
              "A ratio for comparing periods, not the effect of an article: the same events usually drive both. "
              "Empty when the period has no bursts.")
    _kpi(k3, "Spikes without Guardian coverage", str(len(unknown)),
         help=f"Days with views ≥{analysis.UNEXPLAINED_LIFT:.0f}× expected and no Guardian article within two days. "
              "Shown as ? on the chart.")

    leads = analysis.closer_look(ev, unknown, start, end)
    tab_chart, tab_patterns, tab_look = st.tabs(["News & curiosity", "Patterns", f"Worth a closer look ({len(leads)})"])

    # ---------------- coverage & curiosity
    with tab_chart:
        marks = _marks(ev, unknown, series, period, start, end, analysis.MAX_MARKS_MANY_TAGS)
        rows = analysis.tag_rows(scope, period, start, end, p_start, p_end, compare=False)
        b1, b2, b3 = st.columns(3)
        bursts_only = marks[marks["kind"] == "burst"] if not marks.empty else marks
        if not bursts_only.empty:
            top = bursts_only.sort_values("peak_lift", ascending=False).iloc[0]
            peak_views = daily.set_index(["entity_id", "day"])["views"].get((top["entity_id"], pd.Timestamp(top["mark_day"])))
            decay = events.set_index("event_id")["decay_days"].get(top.get("event_id"))
            lasted = "" if decay is None or pd.isna(decay) else f" Views stayed up {int(decay)} day{'s' if decay != 1 else ''}."
            _brief(b1, "Biggest rise in views", charts.VIEWS, f"{top['name']} · {pd.Timestamp(top['mark_day']):%d %b %Y}",
                   f"Views {top['peak_lift']:.2f}× normal" + (f", peaking at {peak_views:,.0f}." if peak_views else ".") + lasted)
        else:
            _brief(b1, "Biggest rise in views", charts.VIEWS, "No bursts of Guardian articles", "Nothing stood out in this period.")
        quiet = analysis.covered_but_quiet(rows, period.days)
        if quiet:
            _brief(b2, "Many articles, few extra views", charts.COVERAGE, quiet["name"],
                   f"{quiet['articles']} articles in this period, yet views stayed at {quiet['lift']:.2f}× normal.")
        else:
            _brief(b2, "Many articles, few extra views", charts.COVERAGE, "—", "No topic had enough coverage to compare.")
        if not unknown.empty:
            u = unknown.iloc[0]
            _brief(b3, "Views rose, no Guardian articles", charts.UNKNOWN, f"{u['name']} · {pd.Timestamp(u['mark_day']):%d %b %Y}",
                   f"Views {u['peak_lift']:.1f}× normal with no Guardian article within two days. See *Worth a closer look*.")
        else:
            _brief(b3, "Views rose, no Guardian articles", charts.UNKNOWN, "None this period", "Every spike in views had Guardian articles nearby.")

        with st.container(border=True):
            st.caption(f":orange[■ Guardian articles] &nbsp; :blue[━ Wikipedia views] &nbsp; ┅ expected &nbsp; "
                       f"**①** burst of Guardian articles &nbsp; **?** views spike, no Guardian article within 2 days &nbsp;·&nbsp; "
                       f"{'daily' if period.freq == 'D' else 'weekly'}, {start:%d %b} – {end:%d %b %Y}. Hover a marker for its story.")
            st.altair_chart(charts.coverage_curiosity(series, marks, period.freq, domain), width="stretch", theme=None)
            if cat == "all":
                st.markdown("**Curiosity by category** &nbsp; :gray[views ÷ expected on the same time axis · click a line to filter]")
                lanes = []
                for c, g in scope.groupby("category"):
                    b = bucket_series(g.groupby("day", as_index=False).agg(views=("views", "sum"),
                                      baseline=("baseline", lambda s: s.sum(min_count=1)), articles=("articles", "sum")), period, start, end)
                    lanes.append(b.assign(category=c, label=_cat_label(c)))
                lanes = pd.concat(lanes, ignore_index=True)
                st.altair_chart(charts.category_lanes(lanes, period.freq, domain), width="stretch", theme=None,
                                on_select=_select_category_from_lanes, selection_mode="lane", key="lanes_chart")
            _spike_table(marks, daily, events, show_tag=True)

    # ---------------- patterns
    with tab_patterns:
        st.caption(f"Patterns over all collected data ({daily['day'].min():%b %Y} – {last:%b %Y}), independent of the time range above. "
                   "The category filter applies.")
        with st.container(border=True):
            st.subheader("Fewer extra views per burst")
            st.caption("Possible attention fatigue, though smaller events or other outlets can do the same.")
            fat = analysis.fatigue(ev, last)
            if fat.empty:
                st.info(f"Needs at least {analysis.FATIGUE_MIN_BURSTS} coverage bursts per topic in each of two 3-month windows. "
                        "Comes with more data or broader topics.")
            else:
                t0, t1, n0, n1 = fat.attrs["windows"]
                fat.attrs = {}  # keep only plain data for the chart
                then_label, now_label = f"{t0:%b}–{t1:%b}", f"{n0:%b}–{n1:%b %Y}"
                st.caption(f"Median extra Wikipedia views per Guardian article in each topic's coverage bursts, {then_label} vs {now_label}. "
                           "A line sloping down: recent bursts came with fewer extra views than earlier ones.")
                left, right = st.columns([3, 2], gap="medium")
                down, up = fat[fat["change"] < 0].head(5), fat[fat["change"] > 0].sort_values("change", ascending=False).head(5)
                shown = set(down["entity_id"].head(3)) | set(up["entity_id"].head(3))
                with left:
                    st.altair_chart(charts.fatigue_slope(fat.assign(highlight=fat["entity_id"].isin(shown)), then_label, now_label),
                                    width="stretch", theme=None)
                    st.caption("Coloured: the three biggest changes each way. Grey: the other topics. "
                               "A burst that drew no extra readers counts as 0.")
                with right:
                    st.markdown("**Fewer extra views per article**")
                    st.markdown("  \n".join(f"{r.name} &nbsp; :red[**{r.change:+.0f}%**]" for r in down.itertuples()) or ":gray[None]")
                    st.markdown("**More extra views per article**")
                    st.markdown("  \n".join(f"{r.name} &nbsp; :blue[**{r.change:+.0f}%**]" for r in up.itertuples()) or ":gray[None]")
        with st.container(border=True):
            head_l, head_r = st.columns([4, 1], vertical_alignment="bottom")
            with head_l:
                st.subheader("Topics that move together")
                st.caption("Topics close together spike on the same days. Click a topic to see its links.")
            with head_r:
                mode = st.segmented_control("Show as", ["Map", "List"], default="Map", key="map_mode", label_visibility="collapsed") or "Map"
            pairs = analysis.topic_correlations(daily)
            links = analysis.select_links(pairs)
            if cat != "all":
                ids = set(scope["entity_id"])
                links = links[links["a"].isin(ids) | links["b"].isin(ids)]
            if links.empty:
                st.info(f"No topics share enough spike days yet (needs at least {analysis.MIN_SHARED_SPIKE_DAYS} in common).")
            else:
                shared = data.shared_articles().set_index(["a", "b"])["shared"]
                links = links.assign(shared=[int(shared.get((min(a, b), max(a, b)), 0)) for a, b in zip(links["a"], links["b"])])
                links["covered"] = links["shared"] > 0
                names = daily.drop_duplicates("entity_id").set_index("entity_id")
                links["pair"] = names.loc[links["a"], "name"].values + " + " + names.loc[links["b"], "name"].values
                if mode == "List":
                    table = links.assign(note=lambda d: d["shared"].map(lambda n: f"Covered together · {n} shared articles" if n
                                                                       else "Public link only · no shared articles"))
                    st.dataframe(table[["pair", "r", "days", "note"]], hide_index=True, width="stretch", column_config={
                        "pair": st.column_config.TextColumn("Topics", width="large"),
                        "r": st.column_config.ProgressColumn("Spike days shared (beyond chance)", format="percent", min_value=0, max_value=1),
                        "days": st.column_config.NumberColumn("Days", help="Spike days in common (within a day)"),
                        "note": st.column_config.TextColumn("Guardian coverage")})
                else:
                    on_map = sorted(set(links["a"]) | set(links["b"]))
                    pos = analysis.force_layout(on_map, links)
                    focus = st.session_state.get("focus") if st.session_state.get("focus") in on_map else None
                    near = {focus} | set(links.loc[links["a"] == focus, "b"]) | set(links.loc[links["b"] == focus, "a"]) if focus else set(on_map)
                    totals_v = daily.groupby("entity_id")["views"].sum()
                    degree = pd.concat([links["a"], links["b"]]).value_counts()
                    nodes = pd.DataFrame({"entity_id": on_map, "name": names.loc[on_map, "name"].values,
                                          "category": names.loc[on_map, "category"].values,
                                          "x": [pos[t][0] for t in on_map], "y": [pos[t][1] for t in on_map],
                                          "views": totals_v.reindex(on_map).values, "links": degree.reindex(on_map).fillna(0).astype(int).values})
                    nodes["alpha"] = [1.0 if t in near and (cat == "all" or c == cat) else 0.25 for t, c in zip(nodes["entity_id"], nodes["category"])]
                    links = links.assign(x=[pos[a][0] for a in links["a"]], y=[pos[a][1] for a in links["a"]],
                                         x2=[pos[b][0] for b in links["b"]], y2=[pos[b][1] for b in links["b"]],
                                         alpha=[1.0 if not focus or focus in (a, b) else 0.1 for a, b in zip(links["a"], links["b"])])
                    left, right = st.columns([4, 1], gap="medium")
                    with left:
                        st.altair_chart(charts.topic_map(nodes, links, focus), width="stretch", theme=None,
                                        on_select=_focus_topic_from_map, selection_mode="topic", key="topic_map")
                    with right:
                        if focus:
                            st.markdown(f"#### {names.loc[focus, 'name']}")
                            st.caption("Moves together with")
                            mine = links[(links["a"] == focus) | (links["b"] == focus)].sort_values("r", ascending=False)
                            for r in mine.itertuples():
                                other = names.loc[r.b if r.a == focus else r.a, "name"]
                                note = f":gray[Covered together · {r.shared} shared articles]" if r.shared else ":orange[Public link only · no shared articles]"
                                st.markdown(f"**{other}** &nbsp; `{r.r:.0%}` of spike days · {r.days} days  \n{note}")
                            _open_tag_button(focus, key="map_open")
                        else:
                            st.caption("Click a topic on the map to list what it moves with, and whether the Guardian covers them together.")
                        st.markdown("<div style='font-size:15px;color:#b3bcc8;line-height:1.8;margin-top:12px'>"
                                    "<span style='display:inline-block;width:28px;border-top:3px solid #8b96a5;vertical-align:middle'></span> covered together<br>"
                                    "<span style='display:inline-block;width:28px;border-top:3px dashed #f2a541;vertical-align:middle'></span> public link only<br>"
                                    "size: Wikipedia views · thicker line: stronger link</div>", unsafe_allow_html=True)
            st.caption(f"A spike day: views at least {analysis.SPIKE_LIFT}× expected. A link: the share of the smaller topic's spike days "
                       f"that fall within a day of the other's, beyond what chance would give, over all data (at least "
                       f"{analysis.MIN_SHARED_SPIKE_DAYS} days in common, {analysis.MAP_MIN_R:.0%} or more). Each topic keeps its "
                       f"{analysis.MAP_LINKS_PER_TOPIC} strongest links. Spiking together does not mean one causes the other.")

    # ---------------- worth a closer look
    with tab_look:
        st.caption("Topics where views behaved unusually: they rose without Guardian coverage, stayed high after it, or rose before it. "
                   "Starting points for your own reading, not a ranking of what matters.")
        if not leads:
            st.info("Nothing unusual in this period.")
        cols = st.columns(2)
        for i, c in enumerate(leads):
            row = entities.loc[c["entity_id"]]
            with cols[i % 2], st.container(border=True):
                st.markdown(f"{KIND_BADGE[c['kind']]} &nbsp; :gray[{c['when']}]")
                color = charts.category_color(row["category"], cats)
                st.markdown(f"<h4 style='margin:0'><span style='color:{color}'>●</span> {row['name']}</h4>", unsafe_allow_html=True)
                st.markdown(f":blue[{c['metric']}]")
                st.markdown(c["question"])
                if c["kind"] == "unknown":
                    u = unknown[unknown["entity_id"] == c["entity_id"]].iloc[0]
                    arts, label = data.nearest_articles(c["entity_id"], u["first_day"], u["last_day"]), "Nearest Guardian coverage (none within two days)"
                else:
                    e = ev[(ev["entity_id"] == c["entity_id"]) & (ev["start_day"] == c["day"])].iloc[0]
                    found = data.articles_between(c["entity_id"], e["start_day"], e["end_day"]).sort_values("day")
                    found = found.head(1) if c["kind"] == "first" else found.head(2)
                    views = daily.set_index(["entity_id", "day"])["views"]
                    arts = [{"headline": a.headline, "url": a.url,
                             "when": f"{a.day:%d %b %Y}" + (f" · {views.get((c['entity_id'], a.day)):,.0f} views that day"
                                                            if pd.notna(views.get((c['entity_id'], a.day))) else "")} for a in found.itertuples()]
                    label = "The first Guardian articles, after views had already risen" if c["kind"] == "first" else "The articles views stayed high after"
                with st.container(border=True):
                    st.caption(label)
                    if not arts:
                        st.caption("No stored articles.")
                    has_head = lambda a: isinstance(a.get("headline"), str) and a["headline"].strip() != ""
                    missing = [a for a in arts if not has_head(a)]   # counts-only snapshots store no headlines
                    if missing:
                        st.markdown((f"{len(missing)} articles · headlines" if len(missing) > 1 else "1 article · headline") + " not stored in this data  \n"
                                    f":gray[{missing[0]['when']}]")
                    for a in (a for a in arts if has_head(a)):
                        head = f"[{_md_escape(a['headline'])}]({a['url']})" if a.get("url") else _md_escape(a["headline"])
                        st.markdown(f"{head}  \n:gray[{a['when']}]")
                day = c["day"] if c["kind"] == "unknown" else None
                st.markdown(" &nbsp;·&nbsp; ".join(f"[{label} ↗]({url})" for label, url in _research_links(row, day)))
                _open_tag_button(c["entity_id"], key=f"look_{i}")
        st.caption("Attention is not importance. A spike can also be automated traffic or a one-off event; check the date before drawing conclusions.")


# ------------------------------------------------------------------ tag page


def tags_and_articles() -> None:
    if not _require_metrics():
        return
    daily, last, events = data.daily_all(), data.last_day(), data.events()
    if daily.empty or last is None:
        st.info("No data yet. Run `uv run headline-echo update`.")
        return
    _link("main", "← All tags")
    names = daily.drop_duplicates("entity_id").sort_values("name").set_index("entity_id")
    ids = list(names.index)
    if st.session_state.get("entity") not in ids:
        st.session_state.entity = ids[0]

    head, ctrl = st.columns([3, 2], vertical_alignment="bottom")
    with head:
        entity_id = st.selectbox("Tag", ids, format_func=lambda i: f"{names.loc[i, 'name']}  ·  {_cat_label(names.loc[i, 'category'])}",
                                 key="entity", label_visibility="collapsed")
        row = names.loc[entity_id]
        color = charts.category_color(row["category"], list(names["category"].unique()))
        tag_part = f" &nbsp;·&nbsp; `{row['tag']}`" if str(row["tag"]).strip() and row["tag"] != "query: " else ""
        st.markdown(f"<span style='color:{color}'>●</span> {_cat_label(row['category'])}{tag_part}", unsafe_allow_html=True)
        st.title(row["name"])
    with ctrl:
        period = _period()

    d = daily[daily["entity_id"] == entity_id]
    ev = events[events["entity_id"] == entity_id]
    start, end, p_start, p_end = window(period, last)
    compare = has_full_history(d["day"].min(), p_start)
    domain = x_domain(period, start, end)
    series, prev = bucket_series(d, period, start, end), bucket_series(d, period, p_start, p_end)
    unknown = analysis.unexplained_spikes(d, start, end)
    summary = data.entity_summary().set_index("entity_id")
    lasts = summary["median_decay_days"].get(entity_id)

    arts, views = series["articles"].sum(), series["views"].sum()
    d_a = pct_change(arts, prev["articles"].sum()) if compare else None
    d_v = pct_change(views, prev["views"].sum()) if compare else None
    k1, k2, k3, k4 = st.columns(4)
    _kpi(k1, "Guardian articles", f"{arts:,.0f}", None if d_a is None else f"{d_a:+.0f}% vs previous {period.unit}")
    _kpi(k2, "Wikipedia views", _short(views), None if d_v is None else f"{d_v:+.0f}% vs previous {period.unit}")
    lasts_text = "–" if lasts is None or pd.isna(lasts) else f"{lasts:.0f} day{'' if round(lasts) == 1 else 's'}"
    _kpi(k3, "Interest lasts", lasts_text,
         help="Median days until views are back to within 10% of normal after a burst of Guardian articles (all data).")
    _kpi(k4, "Spikes without Guardian coverage", str(len(unknown)),
         help="Days with views well above expected and no Guardian article within two days. Shown as ? on the chart.")

    tab_over, tab_arts, tab_research = st.tabs(["Overview", "Articles", "Research"])
    with tab_over, st.container(border=True):
        st.caption(":blue[━ views] &nbsp; ▒ expected range (±10%) &nbsp; :orange[▮ coverage bursts and articles] &nbsp; "
                   "**?** views spike, no Guardian article within 2 days. Hover a marker for its story.")
        bursts = ev[(ev["start_day"] >= start) & (ev["start_day"] <= end)].assign(
            start=lambda e: analysis.bucket_of(e["start_day"], period.freq),
            end=lambda e: analysis.bucket_of(e["end_day"], period.freq) + pd.Timedelta(days=1 if period.freq == "D" else 7),
            label=lambda e: e["start_day"].dt.strftime("%d %b") + " → " + e["end_day"].dt.strftime("%d %b")
                            + " · " + e["articles"].astype(int).astype(str) + " articles")
        marks = _marks(ev, unknown, series, period, start, end, analysis.MAX_MARKS_ONE_TAG)
        st.altair_chart(charts.tag_views(series, bursts, marks, period.freq, domain), width="stretch", theme=None)
        st.altair_chart(charts.tag_articles(series, period.freq, domain), width="stretch", theme=None)
        _spike_list(marks, show_tag=False)

    with tab_arts, st.container(border=True):
        arts_df = data.articles_between(entity_id, start, end)
        day_vals = d.set_index("day")[["views", "lift"]]
        if not arts_df.empty:
            arts_df = arts_df.join(day_vals, on="day")

            def burst_label(day):
                hit = ev[(ev["start_day"] <= day) & (ev["end_day"] >= day)]
                return "" if hit.empty else (f"Burst {hit.iloc[0]['start_day']:%d %b} → {hit.iloc[0]['end_day']:%d %b} · "
                                             f"{int(hit.iloc[0]['articles'])} articles")
            arts_df["note"] = arts_df["day"].map(burst_label)
        spikes = pd.DataFrame({
            "day": unknown["mark_day"], "headline": "No Guardian article · views spike", "section": "",
            "url": [data.search_url(f"{row['name']} {day:%d %B %Y}") for day in unknown["mark_day"]],
            "note": "Search the web for this date"}).join(day_vals, on="day") if not unknown.empty else pd.DataFrame()
        table = pd.concat([arts_df, spikes], ignore_index=True)
        if table.empty:
            st.info("No Guardian articles or spikes without coverage for this tag in this period.")
        else:
            table = table.sort_values("day", ascending=False)
            table["section"] = table["section"].fillna("")
            st.caption(f"Every counted Guardian article for this tag, {start:%d %b} – {end:%d %b %Y}, plus days when curiosity "
                       "spiked with no article (their link opens a web search for that date).")
            st.dataframe(table[["day", "headline", "views", "lift", "note", "url"]], hide_index=True, width="stretch",
                         column_config={
                             "day": st.column_config.DateColumn("Date", format="D MMM YYYY"),
                             "headline": st.column_config.TextColumn("Headline", width="large"),
                             "views": st.column_config.NumberColumn("Views that day", format="localized"),
                             "lift": st.column_config.NumberColumn("vs expected", format="%.2f×"),
                             "note": st.column_config.TextColumn("Note"),
                             "url": st.column_config.LinkColumn("Link", display_text="Open ↗"),
                         })

    with tab_research:
        left, right = st.columns([3, 2], gap="medium")
        with left, st.container(border=True):
            st.subheader("Questions from the data")
            leads = analysis.closer_look(ev, unknown, start, end)
            if not leads:
                st.caption("Nothing unusual for this tag in this period. Try a longer time range.")
            for c in leads:
                st.markdown(f"{KIND_BADGE[c['kind']]} &nbsp; :gray[{c['when']}]  \n:blue[{c['metric']}]  \n{c['question']}")
            st.caption("Questions are generated from the measured numbers. A spike can also be automated traffic; check before concluding.")
        with right, st.container(border=True):
            st.subheader("Research this topic")
            notes = {"Wikipedia article": "what readers were looking at",
                     "Edit history": "how the article changed around the spikes",
                     "Guardian topic page": "all Guardian coverage under this tag",
                     "Search the web for this date": "for the strongest spike with no Guardian coverage"}
            day = unknown.iloc[0]["mark_day"] if not unknown.empty else None
            for label, url in _research_links(row, day):
                st.markdown(f"[{label} ↗]({url})  \n:gray[{notes[label]}]")


# ------------------------------------------------------------------ method & data quality


def method() -> None:
    st.title("Method & limits")
    doc = ROOT / "docs" / "method.md"
    st.markdown(doc.read_text(encoding="utf-8") if doc.exists() else "docs/method.md not found.")
    if not (data.db_path().exists() and data.has_metrics()):
        return
    st.subheader("Data quality")
    flags = data.query("SELECT level, check_name, entity_id, detail FROM quality_flags")
    if flags.empty:
        st.success("No issues found in the latest checks.")
    else:
        st.dataframe(flags, hide_index=True, width="stretch")
    runs = data.query("SELECT source, max(run_at) AS last_run FROM ingest_log WHERE status = 'ok' GROUP BY source")
    if not runs.empty:
        st.caption("Last successful runs: " + ", ".join(f"{r.source} {pd.Timestamp(r.last_run):%Y-%m-%d %H:%M}"
                                                        for r in runs.itertuples()))
    meta = data.query("SELECT params FROM metrics_meta")
    if not meta.empty:
        with st.expander("Settings used for the current metrics"):
            st.json(meta.iloc[0, 0])
