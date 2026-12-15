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
    if "period" not in st.session_state or st.session_state.period not in PERIODS:
        st.session_state.period = DEFAULT_PERIOD
    st.segmented_control("Time range", list(PERIODS), format_func=lambda k: PERIODS[k].label, key="period",
                         label_visibility="collapsed")
    return PERIODS[st.session_state.period or DEFAULT_PERIOD]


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


def _spike_list(marks: pd.DataFrame, show_tag: bool) -> None:
    if marks.empty:
        st.caption("No coverage bursts peak in this period.")
        return
    lines = []
    for m in marks.itertuples():
        head = f"[{_md_escape(m.headline)}]({m.url})" if m.url else _md_escape(m.headline)
        tag = f" · {_md_escape(m.name)}" if show_tag else ""
        lines.append(f"**{m.n}** &nbsp; {pd.Timestamp(m.mark_day):%d %b %Y}{tag} — {head} &nbsp; "
                     f":blue[**{m.peak_lift:.2f}×**]")
    st.markdown("  \n".join(lines))


def _kpi(col, label: str, value: str, delta: str | None = None, help: str | None = None, delta_color: str = "normal"):
    col.metric(label, value, delta=delta, help=help, border=True, delta_color=delta_color)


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
        st.caption(f"THE GUARDIAN × ENGLISH WIKIPEDIA · {data.data_label().upper()}")
        st.title("Does coverage move curiosity?")
    with ctrl:
        period = _period()

    cats = sorted(daily["category"].unique())
    if st.session_state.get("cat") not in ["all", *cats]:
        st.session_state.cat = "all"
    st.pills("Category", ["all", *cats], format_func=_cat_label, key="cat", label_visibility="collapsed")
    cat = st.session_state.cat or "all"

    scope = daily if cat == "all" else daily[daily["category"] == cat]
    ev = events if cat == "all" else events[events["category"] == cat]
    start, end, p_start, p_end = window(period, last)
    compare = has_full_history(daily["day"].min(), p_start)
    domain = x_domain(period, start, end)
    totals = scope.groupby("day", as_index=False).agg(views=("views", "sum"), baseline=("baseline", lambda s: s.sum(min_count=1)),
                                                      articles=("articles", "sum"))
    series = bucket_series(totals, period, start, end)
    prev = bucket_series(totals, period, p_start, p_end)

    arts, views = series["articles"].sum(), series["views"].sum()
    lift = views / series["baseline"].sum() if series["baseline"].sum() else None
    prev_lift = prev["views"].sum() / prev["baseline"].sum() if not prev.empty and prev["baseline"].sum() else None
    in_window = ev[(ev["start_day"] >= start) & (ev["start_day"] <= end)]
    k1, k2, k3, k4 = st.columns(4)
    d_a = pct_change(arts, prev["articles"].sum()) if compare else None
    d_v = pct_change(views, prev["views"].sum()) if compare else None
    _kpi(k1, "Guardian articles", f"{arts:,.0f}", None if d_a is None else f"{d_a:+.0f}% vs previous {period.unit}")
    _kpi(k2, "Wikipedia views", _short(views), None if d_v is None else f"{d_v:+.0f}% vs previous {period.unit}")
    _kpi(k3, "Curiosity vs expected", _fmt(lift, ".2f", "×"),
         None if lift is None or prev_lift is None or not compare else f"{lift - prev_lift:+.2f} vs previous {period.unit}",
         help="Wikipedia views divided by each tag's expected views for those days (1.00 = normal).")
    _kpi(k4, "Coverage bursts", str(len(in_window)), f"{int(in_window['curiosity_led'].sum())} with curiosity rising first",
         delta_color="off")

    left, right = st.columns([3, 1.25], gap="medium")
    with left, st.container(border=True):
        st.subheader(f"Coverage and curiosity · {_cat_label(cat)}")
        st.caption(f":orange[■ Guardian articles] &nbsp; :blue[━ Wikipedia views] &nbsp; ┅ expected views &nbsp;·&nbsp; "
                   f"{'daily values' if period.freq == 'D' else 'weekly totals'}, {start:%d %b} – {end:%d %b %Y}. "
                   "Numbered markers: the largest coverage bursts, hover for the story.")
        max_marks = analysis.MAX_MARKS_MANY_TAGS
        marks = _with_headlines(analysis.select_spikes(ev, start, end, max_marks))
        marks = analysis.place_marks(marks, series, period.freq)
        st.altair_chart(charts.coverage_curiosity(series, marks, period.freq, domain), width="stretch", theme=None)
        st.markdown("**What happened at the spikes** · first Guardian article on each burst's peak-curiosity day")
        _spike_list(marks, show_tag=True)
    with right, st.container(border=True):
        st.subheader("Who moves first?")
        st.caption("Correlation between unusual coverage and unusual curiosity, shifted by days. "
                   "Computed over all collected data.")
        lags = data.lag_profile(category=None if cat == "all" else cat)
        if lags.empty:
            st.caption("Not enough data yet.")
        else:
            st.altair_chart(charts.lag_bars(lags), width="stretch", theme=None)
            st.info(lag_sentence(lags))

    with st.container(border=True):
        st.subheader(f"Trend by tag · {period.title}")
        st.caption((f"Change is against the previous {period.unit}." if compare else
                    f"No change column yet: data does not reach back a full previous {period.unit}.")
                   + " Select a row to open that tag's articles.")
        rows = analysis.tag_rows(scope, period, start, end, p_start, p_end, compare=compare)
        if rows.empty:
            st.info("No data in this period.")
            return
        heads = [data.first_article(r.entity_id, r.peak_day) if pd.notna(r.peak_day) else {} for r in rows.itertuples()]
        rows["headline"] = [h.get("headline") or "" for h in heads]
        rows["url"] = [h.get("url") for h in heads]
        q = st.text_input("Search topics, tags or headlines", placeholder="Search topics, tags or headlines — e.g. greenland, AI, heatwave",
                          label_visibility="collapsed", key="tag_search").strip().lower()
        if q:
            hay = (rows["name"] + " " + rows["tag"] + " " + rows["headline"].fillna("")).str.lower()
            shown = rows[hay.str.contains(q, regex=False)]
            st.caption(f"{len(shown)} of {len(rows)} tags match “{q}”")
        else:
            shown = rows
        if shown.empty:
            st.info("No tag matches. Topics are tracked only once they are in config/entities.csv — "
                    "add one there and run `headline-echo update`.")
            return
        table = shown[["name", "tag", "articles", "articles_change", "views", "views_change", "lift", "trend", "headline", "url"]]
        picked = st.dataframe(
            table, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row", key="tag_table",
            column_config={
                "name": st.column_config.TextColumn("Tag", width="medium"),
                "tag": st.column_config.TextColumn("Tag ID", width="small"),
                "articles": st.column_config.NumberColumn("Articles", format="%d"),
                "articles_change": st.column_config.NumberColumn("Δ articles", format="%+.0f%%"),
                "views": st.column_config.NumberColumn("Wiki views", format="compact"),
                "views_change": st.column_config.NumberColumn("Δ views", format="%+.0f%%"),
                "lift": st.column_config.NumberColumn("Lift", format="%.2f×", help="Views ÷ expected views"),
                "trend": st.column_config.LineChartColumn("Views trend", width="small"),
                "headline": st.column_config.TextColumn("Headline from the peak day", width="large"),
                "url": st.column_config.LinkColumn("Article", display_text="Open ↗", width="small"),
            })
        selected = picked.selection.rows if picked else []
        if selected:
            st.session_state.entity = shown.iloc[selected[0]]["entity_id"]
            if "tags" in PAGES:
                st.switch_page(PAGES["tags"])


# ------------------------------------------------------------------ tag drill-down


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
        info = names.loc[entity_id]
        color = charts.category_color(info["category"], list(names["category"].unique()))
        tag_part = f" &nbsp;·&nbsp; `{info['tag']}`" if str(info["tag"]).strip() and info["tag"] != "query: " else ""
        st.markdown(f"<span style='color:{color}'>●</span> {_cat_label(info['category'])}{tag_part}", unsafe_allow_html=True)
        st.title(info["name"])
    with ctrl:
        period = _period()

    d = daily[daily["entity_id"] == entity_id]
    ev = events[events["entity_id"] == entity_id]
    start, end, p_start, p_end = window(period, last)
    compare = has_full_history(d["day"].min(), p_start)
    domain = x_domain(period, start, end)
    series = bucket_series(d, period, start, end)
    prev = bucket_series(d, period, p_start, p_end)
    in_window = ev[(ev["start_day"] >= start) & (ev["start_day"] <= end)]

    arts, views = series["articles"].sum(), series["views"].sum()
    lift = views / series["baseline"].sum() if series["baseline"].sum() else None
    k1, k2, k3, k4 = st.columns(4)
    d_a = pct_change(arts, prev["articles"].sum()) if compare else None
    d_v = pct_change(views, prev["views"].sum()) if compare else None
    _kpi(k1, "Guardian articles", f"{arts:,.0f}", None if d_a is None else f"{d_a:+.0f}% vs previous {period.unit}")
    _kpi(k2, "Wikipedia views", _short(views), None if d_v is None else f"{d_v:+.0f}% vs previous {period.unit}")
    _kpi(k3, "Curiosity vs expected", _fmt(lift, ".2f", "×"), help="Views ÷ expected views for the period.")
    _kpi(k4, "Coverage bursts", str(len(in_window)),
         None if in_window.empty else f"median {in_window['amplification'].median():,.0f} extra views per article",
         delta_color="off")

    with st.container(border=True):
        st.subheader(f"Wikipedia views against coverage · {period.title}")
        st.caption(":blue[━ views] &nbsp; ▒ expected range (±10%) &nbsp; :orange[▮ coverage bursts and articles]. "
                   "Numbered markers: the largest bursts, hover for the story.")
        bursts = in_window.assign(
            start=lambda e: analysis.bucket_of(e["start_day"], period.freq),
            end=lambda e: analysis.bucket_of(e["end_day"], period.freq) + pd.Timedelta(days=1 if period.freq == "D" else 7),
            label=lambda e: e["start_day"].dt.strftime("%d %b") + " → " + e["end_day"].dt.strftime("%d %b")
                            + " · " + e["articles"].astype(int).astype(str) + " articles")
        marks = _with_headlines(analysis.select_spikes(ev, start, end, analysis.MAX_MARKS_ONE_TAG))
        marks = analysis.place_marks(marks, series, period.freq)
        st.altair_chart(charts.tag_views(series, bursts, marks, period.freq, domain), width="stretch", theme=None)
        st.altair_chart(charts.tag_articles(series, period.freq, domain), width="stretch", theme=None)
        st.markdown("**What happened at the spikes**")
        _spike_list(marks, show_tag=False)

    with st.container(border=True):
        st.subheader("Articles behind the numbers")
        st.caption(f"Every counted Guardian article for this tag, {start:%d %b} – {end:%d %b %Y}, "
                   f"with that day's Wikipedia views for {info['name']}.")
        arts_df = data.articles_between(entity_id, start, end)
        if arts_df.empty:
            st.info("No Guardian articles for this tag in this period.")
            return
        day_vals = d.set_index("day")[["views", "lift"]]
        arts_df = arts_df.join(day_vals, on="day")

        def burst_label(day):
            hit = ev[(ev["start_day"] <= day) & (ev["end_day"] >= day)]
            if hit.empty:
                return ""
            e = hit.iloc[0]
            return f"{e['start_day']:%d %b} → {e['end_day']:%d %b} · {int(e['articles'])} articles"

        arts_df["burst"] = arts_df["day"].map(burst_label)
        arts_df["section"] = arts_df["section"].fillna("")
        st.dataframe(arts_df[["day", "headline", "section", "views", "lift", "burst", "url"]], hide_index=True, width="stretch",
                     column_config={
                         "day": st.column_config.DateColumn("Date", format="D MMM YYYY"),
                         "headline": st.column_config.TextColumn("Headline", width="large"),
                         "section": st.column_config.TextColumn("Section"),
                         "views": st.column_config.NumberColumn("Views that day", format="localized"),
                         "lift": st.column_config.NumberColumn("vs expected", format="%.2f×"),
                         "burst": st.column_config.TextColumn("Coverage burst"),
                         "url": st.column_config.LinkColumn("Article", display_text="Open ↗"),
                     })


# ------------------------------------------------------------------ coverage bursts


COLUMNS = {
    "name": st.column_config.TextColumn("Tag"),
    "start_day": st.column_config.DateColumn("Start"),
    "duration_days": st.column_config.NumberColumn("Days", help="Length of the coverage burst"),
    "peak_lift": st.column_config.NumberColumn("Peak lift", format="%.2f×", help="Highest views ÷ expected views"),
    "excess_views": st.column_config.NumberColumn("Extra views", format="%.0f", help="Views above expected during the burst and 14 days after"),
    "amplification": st.column_config.NumberColumn("Views per article", format="%.0f"),
    "decay_days": st.column_config.NumberColumn("Decay days", help="Days from peak curiosity back to within 10% of normal"),
    "lead_days": st.column_config.NumberColumn("Days early", help="Days curiosity was already ≥1.5× normal before coverage began"),
}


def events_page() -> None:
    st.title("Coverage bursts")
    if not _require_metrics():
        return
    evs = data.events()
    if evs.empty:
        st.info("No coverage bursts detected yet.")
        return
    c1, c2, c3 = st.columns([2, 1, 1], vertical_alignment="bottom")
    cats = c1.multiselect("Categories", sorted(evs["category"].dropna().unique()), format_func=_cat_label)
    min_articles = c2.number_input("Min. articles", min_value=1, value=1)
    complete = c3.toggle("Only complete windows", value=True, help="Hide bursts too recent to have a full follow-up window.")
    view = evs[(evs["articles"] >= min_articles) & (evs["complete"] | (not complete))]
    if cats:
        view = view[view["category"].isin(cats)]
    st.caption(f"{len(view)} of {len(evs)} bursts")

    left, right = st.columns(2)
    with left, st.container(border=True):
        st.markdown("**Coverage size vs. extra curiosity**")
        st.altair_chart(charts.amplification_scatter(view), width="stretch", theme=None)
    with right, st.container(border=True):
        st.markdown("**How long curiosity lasts**")
        st.altair_chart(charts.decay_boxes(view), width="stretch", theme=None)

    st.subheader("All bursts")
    table = view[["name", "category", "start_day", "duration_days", "articles", "peak_lift", "excess_views",
                  "amplification", "decay_days", "lead_days", "event_id"]].sort_values("peak_lift", ascending=False)
    st.dataframe(table.drop(columns="event_id"), hide_index=True, width="stretch", column_config=COLUMNS)
    if not table.empty:
        options = {r.event_id: f"{r.name} · {r.start_day.date()} · {r.peak_lift:.2f}×" for r in table.itertuples()}
        event_id = st.selectbox("Inspect burst", list(options), format_func=options.get)
        ev = view.set_index("event_id").loc[event_id]
        with st.container(border=True):
            st.altair_chart(charts.event_curve(data.query("SELECT rel_day, lift FROM event_aligned WHERE event_id = ?",
                                                          (event_id,))), width="stretch", theme=None)
            heads = data.headlines(ev["entity_id"], ev["start_day"], ev["end_day"])
            if heads.empty:
                st.caption("No headlines stored for this data (demo or counts-only snapshot).")
            for h in heads.itertuples():
                day = pd.Timestamp(h.day).date()
                st.markdown(f"- {day} — [{_md_escape(h.headline)}]({h.url})" if h.url else f"- {day} — {_md_escape(h.headline)}")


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
