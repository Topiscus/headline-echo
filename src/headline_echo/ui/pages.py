"""Dashboard pages. They read finished metric tables and do only display-level arithmetic
(period sums, filters); the calculations live in metrics.py and ui/analysis.py."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from headline_echo.config import ROOT
from headline_echo.ui import analysis, charts, data
from headline_echo.ui.periods import (DEFAULT_PERIOD, PERIODS, bucket_series, has_full_history, lag_sentence, pct_change,
                                      window, x_domain)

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

KIND_BADGE = {"unknown": ":gray-background[? No coverage found]",
              "lasting": ":blue-background[Lasting interest]",
              "first": ":orange-background[Curiosity came first]"}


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
        st.caption("No coverage bursts or unexplained spikes in this period.")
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


def coverage_vs_curiosity() -> None:
    if not _require_metrics():
        return
    daily, last, events = data.daily_all(), data.last_day(), data.events()
    if daily.empty or last is None:
        st.info("No data yet. Run `uv run headline-echo update`.")
        return

    head, ctrl = st.columns([3, 2], vertical_alignment="bottom")
    with head:
        st.title("Does coverage move curiosity?")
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

    arts, views = series["articles"].sum(), series["views"].sum()
    lift = views / series["baseline"].sum() if series["baseline"].sum() else None
    prev_lift = prev["views"].sum() / prev["baseline"].sum() if not prev.empty and prev["baseline"].sum() else None
    d_a = pct_change(arts, prev["articles"].sum()) if compare else None
    d_v = pct_change(views, prev["views"].sum()) if compare else None
    k1, k2, k3, k4 = st.columns(4)
    _kpi(k1, "Guardian articles", f"{arts:,.0f}", None if d_a is None else f"{d_a:+.0f}% vs previous {period.unit}")
    _kpi(k2, "Wikipedia views", _short(views), None if d_v is None else f"{d_v:+.0f}% vs previous {period.unit}")
    _kpi(k3, "Curiosity vs expected", _fmt(lift, ".2f", "×"),
         None if lift is None or prev_lift is None or not compare else f"{lift - prev_lift:+.2f} vs previous {period.unit}",
         help="Wikipedia views divided by each tag's expected views for those days (1.00 = normal).")
    _kpi(k4, "Unexplained spikes", str(len(unknown)),
         help=f"Curiosity spikes with no coverage found: views ≥{analysis.UNEXPLAINED_LIFT:.0f}× expected and "
              "no Guardian article within two days. Shown as ? on the chart.")

    leads = analysis.closer_look(ev, unknown, start, end)
    tab_chart, tab_tags, tab_look = st.tabs(["Coverage & curiosity", "Trend by tag", f"Worth a closer look ({len(leads)})"])

    with tab_chart, st.container(border=True):
        st.caption(f":orange[■ Guardian articles] &nbsp; :blue[━ Wikipedia views] &nbsp; ┅ expected &nbsp; "
                   f"**①** coverage burst &nbsp; **?** curiosity spike, no coverage found &nbsp;·&nbsp; "
                   f"{'daily' if period.freq == 'D' else 'weekly'}, {start:%d %b} – {end:%d %b %Y}. Hover a marker for its story.")
        marks = _marks(ev, unknown, series, period, start, end, analysis.MAX_MARKS_MANY_TAGS)
        st.altair_chart(charts.coverage_curiosity(series, marks, period.freq, domain), width="stretch", theme=None)
        lags = data.lag_profile(category=None if cat == "all" else cat)
        st.info(lag_sentence(lags) if not lags.empty else "Not enough data yet to compare timing.")
        if not lags.empty:
            with st.expander("Show timing chart"):
                st.caption("Correlation between unusual coverage and unusual curiosity, shifted by days (all collected data).")
                st.altair_chart(charts.lag_bars(lags), width="stretch", theme=None)
        _spike_list(marks, show_tag=True)

    with tab_tags, st.container(border=True):
        q = st.text_input("Search topics or tags", placeholder="Search topics or tags — e.g. greenland, AI, heatwave",
                          label_visibility="collapsed", key="tag_search").strip().lower()
        rows = analysis.tag_rows(scope, period, start, end, p_start, p_end, compare=compare)
        if rows.empty:
            st.info("No data in this period.")
        else:
            summary = data.entity_summary().set_index("entity_id")
            rows["lasts"] = rows["entity_id"].map(summary["median_decay_days"])
            shown = rows[(rows["name"] + " " + rows["tag"]).str.lower().str.contains(q, regex=False)] if q else rows
            st.caption((f"{len(shown)} of {len(rows)} tags match. " if q else f"{len(rows)} tags. ")
                       + (f"Change is against the previous {period.unit}. " if compare else "")
                       + "Select a row to open the tag.")
            if shown.empty:
                st.info("No tracked tag matches. New topics are added by `headline-echo discover`, or by hand in config/entities.csv.")
            else:
                picked = st.dataframe(
                    shown[["name", "articles", "articles_change", "views", "views_change", "lift", "lasts", "trend"]],
                    hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row", key="tag_table",
                    column_config={
                        "name": st.column_config.TextColumn("Tag", width="medium"),
                        "articles": st.column_config.NumberColumn("Articles", format="%d"),
                        "articles_change": st.column_config.NumberColumn("Δ", format="%+.0f%%"),
                        "views": st.column_config.NumberColumn("Wiki views", format="compact"),
                        "views_change": st.column_config.NumberColumn("Δ ", format="%+.0f%%"),
                        "lift": st.column_config.NumberColumn("Lift", format="%.2f×", help="Views ÷ expected views"),
                        "lasts": st.column_config.NumberColumn("Interest lasts", format="%.0f days",
                                                               help="Median days until curiosity is back to normal after a coverage burst"),
                        "trend": st.column_config.LineChartColumn("Trend", width="small"),
                    })
                if picked and picked.selection.rows:
                    st.session_state.entity = shown.iloc[picked.selection.rows[0]]["entity_id"]
                    if "tags" in PAGES:
                        st.switch_page(PAGES["tags"])

    with tab_look:
        st.caption("Topics where curiosity behaved unusually: it appeared without coverage, outlasted it, or came before it. "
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
         help="Median days until curiosity is back to within 10% of normal after a coverage burst (all data).")
    _kpi(k4, "Unexplained spikes", str(len(unknown)),
         help="Curiosity spikes with no Guardian article within two days. Shown as ? on the chart.")

    tab_over, tab_arts, tab_research = st.tabs(["Overview", "Articles", "Research"])
    with tab_over, st.container(border=True):
        st.caption(":blue[━ views] &nbsp; ▒ expected range (±10%) &nbsp; :orange[▮ coverage bursts and articles] &nbsp; "
                   "**?** curiosity spike, no coverage found. Hover a marker for its story.")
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
            "day": unknown["mark_day"], "headline": "No Guardian article · curiosity spike", "section": "",
            "url": [data.search_url(f"{row['name']} {day:%d %B %Y}") for day in unknown["mark_day"]],
            "note": "Search the web for this date"}).join(day_vals, on="day") if not unknown.empty else pd.DataFrame()
        table = pd.concat([arts_df, spikes], ignore_index=True)
        if table.empty:
            st.info("No Guardian articles or unexplained spikes for this tag in this period.")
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
                     "Search the web for this date": "for the strongest spike with no coverage found"}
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
