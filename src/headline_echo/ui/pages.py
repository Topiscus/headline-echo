"""Dashboard pages. Each page reads finished metric tables only; no calculations of its own
beyond filtering and medians for display."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from headline_echo.config import ROOT
from headline_echo.ui import charts, data

NO_HEADLINES = "No headlines stored for this data (demo or counts-only snapshot)."

COLUMNS = {
    "name": st.column_config.TextColumn("topic"),
    "start_day": st.column_config.DateColumn("start"),
    "duration_days": st.column_config.NumberColumn("days", help="Length of the coverage burst"),
    "peak_lift": st.column_config.NumberColumn("peak lift", format="%.2f×", help="Highest views ÷ expected views"),
    "excess_views": st.column_config.NumberColumn("extra views", format="%.0f", help="Views above expected during the burst and 14 days after"),
    "amplification": st.column_config.NumberColumn("views per article", format="%.0f"),
    "decay_days": st.column_config.NumberColumn("decay days", help="Days from peak curiosity back to within 10% of normal"),
    "lead_days": st.column_config.NumberColumn("days early", help="Days curiosity was already ≥1.5× normal before coverage began"),
}


def _fmt(value, spec: str = ",.0f", suffix: str = "") -> str:
    return "–" if value is None or pd.isna(value) else f"{value:{spec}}{suffix}"


def _require_metrics() -> bool:
    if not data.db_path().exists():
        st.error(f"No database found at `{data.db_path()}`. Run `uv run headline-echo update`, "
                 "or `uv run headline-echo demo` to try demo data.")
        return False
    if not data.has_metrics():
        st.warning("Metric tables are missing. Run `uv run headline-echo metrics`.")
        return False
    return True


# ------------------------------------------------------------------ overview


def overview() -> None:
    st.title("Does the news make people curious?")
    st.caption("Guardian coverage compared with English Wikipedia pageviews. "
               f"Data: **{data.data_label()}**. Association, not proof of cause — see *Method & limits*.")
    if not _require_metrics():
        return
    ents, evs = data.entities(), data.events()
    cats = data.query("SELECT * FROM category_summary ORDER BY median_amplification DESC")
    aligned = data.query("SELECT * FROM event_aligned")
    meta = data.meta()

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Topics tracked", len(ents))
    c2.metric("Coverage bursts", len(evs))
    c3.metric("Median extra views per article", _fmt(evs["amplification"].median()))
    c4.metric("Curiosity before coverage", _fmt(evs["curiosity_led"].mean() * 100 if len(evs) else None, ".0f", "%"))
    if meta:
        st.caption(f"Data up to {pd.Timestamp(meta['last_day']).date()} · metrics built {pd.Timestamp(meta['built_at']):%Y-%m-%d %H:%M} UTC")

    st.subheader("What happens to curiosity when coverage spikes")
    chosen = st.multiselect("Categories", sorted(aligned["category"].dropna().unique()),
                            default=sorted(aligned["category"].dropna().unique()))
    if aligned.empty or not chosen:
        st.info("No coverage bursts detected yet.")
    else:
        st.altair_chart(charts.aligned_curve(aligned[aligned["category"].isin(chosen)]), width="stretch")
        st.caption("Day 0 is the day with the most articles in each burst. A value of 1.5 means 50% more "
                   "Wikipedia views than expected for that topic and weekday.")

    if not cats.empty and cats["n_events"].sum() > 0:
        st.subheader("Findings")
        valid = cats[cats["n_events"] >= 3]
        if not valid.empty:
            top_amp = valid.loc[valid["median_amplification"].idxmax()]
            top_lift = valid.loc[valid["median_peak_lift"].idxmax()]
            longest = valid.loc[valid["median_decay_days"].idxmax()]
            st.markdown(
                f"- **Most curiosity per article:** *{top_amp['category']}* — about "
                f"{_fmt(top_amp['median_amplification'])} extra views per article (median).\n"
                f"- **Biggest relative jump:** *{top_lift['category']}* — curiosity peaks at "
                f"{_fmt(top_lift['median_peak_lift'], '.2f')}× the expected level.\n"
                f"- **Longest-lasting interest:** *{longest['category']}* — "
                f"{_fmt(longest['median_decay_days'], '.0f')} days until curiosity returns to normal.\n"
                f"- **Curiosity first:** in {_fmt(evs['curiosity_led'].mean() * 100, '.0f')}% of bursts, "
                "views were already well above normal before coverage began."
            )
            st.caption("Categories with fewer than 3 bursts are left out of these statements.")
        st.dataframe(
            cats.rename(columns={"n_entities": "topics", "n_events": "bursts",
                                 "median_amplification": "views per article", "median_peak_lift": "peak lift",
                                 "median_decay_days": "decay days", "share_curiosity_led": "curiosity first"}),
            hide_index=True, width="stretch",
            column_config={"views per article": st.column_config.NumberColumn(format="%.0f"),
                           "peak lift": st.column_config.NumberColumn(format="%.2f×"),
                           "curiosity first": st.column_config.NumberColumn(format="percent")},
        )


# ------------------------------------------------------------------ entity explorer


def entity_explorer() -> None:
    st.title("Topic explorer")
    if not _require_metrics():
        return
    ents = data.entities()
    labels = {r.entity_id: f"{r.name} · {r.category}" for r in ents.itertuples()}
    entity_id = st.selectbox("Topic", list(labels), format_func=labels.get)
    row = ents.set_index("entity_id").loc[entity_id]

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Average daily views", _fmt(row["mean_views"]))
    c2.metric("Guardian articles", _fmt(row["total_articles"]))
    c3.metric("Coverage bursts", int(row["n_events"]))
    c4.metric("Median views per article", _fmt(row["median_amplification"]))

    daily = data.query("SELECT day, views, baseline, lift, articles FROM baseline_daily WHERE entity_id = ? ORDER BY day",
                       (entity_id,))
    evs = data.events()
    evs = evs[evs["entity_id"] == entity_id]
    views_chart, coverage_chart = charts.timeline(daily, evs)
    st.altair_chart(views_chart, width="stretch")
    st.altair_chart(coverage_chart, width="stretch")
    st.caption("Blue: Wikipedia views. Dashed: expected views (baseline). Orange: detected coverage bursts. "
               "Grey bars: Guardian articles per day. Drag the top chart to pan, scroll to zoom.")

    if evs.empty:
        st.info("No coverage bursts for this topic with the current thresholds.")
        return
    st.subheader("Coverage bursts")
    table = evs[["start_day", "duration_days", "articles", "peak_lift", "excess_views", "amplification",
                 "decay_days", "lead_days"]].sort_values("peak_lift", ascending=False)
    st.dataframe(table, hide_index=True, width="stretch",
                 column_config=COLUMNS)
    pick = st.selectbox("Show headlines for burst", table["start_day"].dt.date.tolist())
    ev = evs[evs["start_day"].dt.date == pick].iloc[0]
    _headlines(entity_id, ev["start_day"], ev["end_day"])


def _headlines(entity_id: str, start, end) -> None:
    heads = data.headlines(entity_id, start, end)
    if heads.empty:
        st.caption(NO_HEADLINES)
    else:
        for h in heads.itertuples():
            day = pd.Timestamp(h.day).date()
            st.markdown(f"- {day} — [{h.headline}]({h.url})" if h.url else f"- {day} — {h.headline}")


# ------------------------------------------------------------------ events


def events_page() -> None:
    st.title("Coverage bursts")
    if not _require_metrics():
        return
    evs = data.events()
    if evs.empty:
        st.info("No coverage bursts detected yet.")
        return
    c1, c2, c3 = st.columns([2, 1, 1])
    cats = c1.multiselect("Categories", sorted(evs["category"].dropna().unique()))
    min_articles = c2.number_input("Min. articles", min_value=1, value=1)
    complete = c3.toggle("Only complete windows", value=True,
                         help="Hide bursts too recent to have a full follow-up window.")
    view = evs[(evs["articles"] >= min_articles) & (evs["complete"] | (not complete))]
    if cats:
        view = view[view["category"].isin(cats)]
    st.caption(f"{len(view)} of {len(evs)} bursts")

    left, right = st.columns(2)
    with left:
        st.markdown("**Coverage size vs. extra curiosity**")
        st.altair_chart(charts.amplification_scatter(view), width="stretch")
    with right:
        st.markdown("**How long curiosity lasts**")
        st.altair_chart(charts.decay_boxes(view), width="stretch")

    lags = data.query("SELECT * FROM lag_correlation")
    if cats:
        lags = lags[lags["category"].isin(cats)]
    st.markdown("**Does curiosity follow coverage, or precede it?**")
    st.altair_chart(charts.lag_bars(lags), width="stretch")
    st.caption("Correlation between unusual coverage and unusual curiosity, computed on deviations from each "
               "topic's normal level. A peak at 0 or +1 means they move together or curiosity follows.")

    st.subheader("All bursts")
    table = view[["name", "category", "start_day", "duration_days", "articles", "peak_lift", "excess_views",
                  "amplification", "decay_days", "lead_days", "event_id"]].sort_values("peak_lift", ascending=False)
    st.dataframe(table.drop(columns="event_id"), hide_index=True, width="stretch",
                 column_config=COLUMNS)
    if not table.empty:
        options = {r.event_id: f"{r.name} · {r.start_day.date()} · {r.peak_lift:.2f}×" for r in table.itertuples()}
        event_id = st.selectbox("Inspect burst", list(options), format_func=options.get)
        ev = view.set_index("event_id").loc[event_id]
        st.altair_chart(charts.event_curve(data.query("SELECT rel_day, lift FROM event_aligned WHERE event_id = ?",
                                                      (event_id,))), width="stretch")
        _headlines(ev["entity_id"], ev["start_day"], ev["end_day"])


# ------------------------------------------------------------------ this week


def this_week() -> None:
    st.title("This week")
    if not _require_metrics():
        return
    meta = data.meta()
    last = pd.Timestamp(meta.get("last_day")) if meta else None
    if last is None or pd.isna(last):
        st.info("No data yet.")
        return
    week_start = last - pd.Timedelta(days=6)
    st.caption(f"Latest complete week: {week_start.date()} – {last.date()}, compared with each topic's expected level.")

    recent = data.query("""
        SELECT b.entity_id, coalesce(e.display_name, b.entity_id) AS name, e.category,
               sum(b.views) AS views, sum(b.baseline) AS expected, sum(b.articles) AS articles
        FROM baseline_daily b JOIN entities e USING (entity_id)
        WHERE b.day BETWEEN ? AND ? GROUP BY ALL
    """, (week_start.date(), last.date()))
    recent["lift"] = recent["views"] / recent["expected"]
    history = data.query("SELECT entity_id, avg(articles) * 7 AS usual_articles FROM baseline_daily GROUP BY entity_id")
    recent = recent.merge(history, on="entity_id")

    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**Most unusual curiosity**")
        st.dataframe(recent.sort_values("lift", ascending=False).head(10)[["name", "category", "lift", "articles"]],
                     hide_index=True, width="stretch",
                     column_config={"lift": st.column_config.NumberColumn("views vs. expected", format="%.2f×")})
    with c2:
        st.markdown("**Most coverage vs. usual**")
        recent["coverage_ratio"] = recent["articles"] / recent["usual_articles"].where(recent["usual_articles"] > 0)
        st.dataframe(recent.sort_values("articles", ascending=False).head(10)[["name", "category", "articles", "coverage_ratio"]],
                     hide_index=True, width="stretch",
                     column_config={"coverage_ratio": st.column_config.NumberColumn("vs. usual week", format="%.1f×")})

    evs = data.events()
    new = evs[evs["start_day"] >= last - pd.Timedelta(days=13)]
    st.subheader("New coverage bursts (last two weeks)")
    if new.empty:
        st.caption("None.")
    else:
        st.dataframe(new[["name", "category", "start_day", "articles", "peak_lift", "lead_days"]],
                     hide_index=True, width="stretch",
                     column_config=COLUMNS)
        st.caption("Recent bursts have incomplete follow-up windows; their decay figures will change.")

    st.subheader("Data quality")
    flags = data.query("SELECT level, check_name, entity_id, detail FROM quality_flags")
    if flags.empty:
        st.success("No issues found in the latest checks.")
    else:
        st.dataframe(flags, hide_index=True, width="stretch")
    runs = data.query("SELECT source, max(run_at) AS last_run, sum(row_count) AS rows FROM ingest_log "
                      "WHERE status = 'ok' GROUP BY source")
    st.caption("Last successful runs: " + ", ".join(f"{r.source} {pd.Timestamp(r.last_run):%Y-%m-%d %H:%M}"
                                                    for r in runs.itertuples()))


# ------------------------------------------------------------------ method


def method() -> None:
    st.title("Method & limits")
    doc = ROOT / "docs" / "method.md"
    if doc.exists():
        st.markdown(doc.read_text(encoding="utf-8"))
    else:
        st.info("docs/method.md not found.")
    if data.db_path().exists() and data.has_metrics():
        meta = data.query("SELECT params FROM metrics_meta")
        if not meta.empty:
            st.subheader("Settings used for the current metrics")
            st.json(meta.iloc[0, 0])
