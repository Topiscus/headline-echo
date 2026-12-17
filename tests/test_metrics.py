"""Metric definitions checked on synthetic series where the correct answer is known."""

import duckdb
import numpy as np
import pandas as pd
import pytest

from headline_echo import metrics, quality, storage, transform

FLAT = 1000


def series(days=120, spike_day=60, articles=10, extra=(4000, 2000, 500, 50), pre=()):
    """Flat 1000 views/day (no weekday rhythm), one coverage burst with a known view response."""
    day = pd.date_range("2026-01-01", periods=days, freq="D")
    views = np.full(days, FLAT, dtype=float)
    for i, v in enumerate(extra):
        views[spike_day + i] += v
    for i, v in enumerate(pre):  # curiosity before coverage: values for days spike-len(pre) .. spike-1
        views[spike_day - len(pre) + i] += v
    arts = np.zeros(days)
    arts[spike_day] = articles
    return pd.DataFrame({"entity_id": "x", "day": day, "views": views, "articles": arts})


ENTITIES = pd.DataFrame({"entity_id": ["x"], "category": ["test"], "display_name": ["X"]})


def test_baseline_ignores_the_spike_itself():
    out = metrics.compute(series(), ENTITIES)["baseline_daily"].set_index("day")
    assert out.loc["2026-03-02", "baseline"] == pytest.approx(FLAT)  # spike day (day 60)
    assert out.loc["2026-03-02", "lift"] == pytest.approx(5.0)


def test_event_metrics_known_answers():
    ev = metrics.compute(series(), ENTITIES)["event_metrics"].iloc[0]
    assert ev["articles"] == 10
    assert ev["peak_lift"] == pytest.approx(5.0)
    # excess = 4000 + 2000 + 500 + 50 (other days in the window are exactly at baseline)
    assert ev["excess_views"] == pytest.approx(6550)
    assert ev["amplification"] == pytest.approx(655)
    # back within 10% of baseline on day +3 (1050 <= 1100)
    assert ev["decay_days"] == 3
    assert not ev["curiosity_led"]
    assert str(ev["peak_view_day"].date()) == "2026-03-02"


def test_curiosity_led_event_is_detected():
    ev = metrics.compute(series(pre=(800, 1500)), ENTITIES)["event_metrics"].iloc[0]
    assert ev["lead_days"] == 2 and ev["curiosity_led"]


def test_small_coverage_is_not_an_event():
    tables = metrics.compute(series(articles=2), ENTITIES)
    assert tables["event_metrics"].empty
    assert tables["entity_summary"].loc[0, "n_events"] == 0


def test_adjacent_burst_days_merge_into_one_event():
    df = series()
    df.loc[61, "articles"] = 6   # next day
    df.loc[63, "articles"] = 5   # one quiet day in between (merge_gap_days = 1)
    ev = metrics.compute(df, ENTITIES)["event_metrics"]
    assert len(ev) == 1 and ev.iloc[0]["articles"] == 21 and ev.iloc[0]["duration_days"] == 4


def test_missing_days_keep_windows_aligned():
    df = series().drop(index=[30, 31])  # two missing pageview days before the event
    ev = metrics.compute(df, ENTITIES)["event_metrics"].iloc[0]
    assert str(ev["start_day"].date()) == "2026-03-02"
    assert ev["excess_views"] == pytest.approx(6550)


def test_aligned_curve_peaks_on_coverage_day():
    al = metrics.compute(series(), ENTITIES)["event_aligned"].set_index("rel_day")
    assert al["lift"].idxmax() == 0


def test_lag_correlation_on_deviations_peaks_at_zero():
    rng = np.random.default_rng(0)
    df = series(days=200, extra=())
    arts = rng.poisson(0.5, 200).astype(float)
    bursts = rng.choice(np.arange(30, 190), 15, replace=False)
    arts[bursts] += 8
    df["articles"] = arts
    df["views"] = FLAT * rng.lognormal(0, 0.03, 200) + 300 * arts
    lags = metrics.compute(df, ENTITIES)["lag_correlation"].set_index("lag")["corr"]
    assert lags.idxmax() == 0


def test_build_writes_tables_and_quality_flags_unexplained_spike():
    con = duckdb.connect()
    storage.init_schema(con)
    con.execute("INSERT INTO entities (entity_id, wiki_title, category) VALUES ('x', 'X', 'test')")
    df = series()
    df.loc[90, "views"] = 8000  # spike with no coverage nearby
    con.register("df", df)
    con.execute("INSERT INTO raw_pageviews (entity_id, wiki_title, day, views) SELECT entity_id, 'X', day, views FROM df")
    con.execute("INSERT INTO raw_guardian (article_id, entity_id, web_title, published_at, content_type) "
                "SELECT 'a' || i, 'x', 'Story ' || i, TIMESTAMP '2026-03-02 09:00', 'article' FROM range(10) t(i)")
    transform.run(con, {})
    sizes = metrics.build(con, {})
    assert sizes["event_metrics"] == 1
    flags = quality.run(con, {})
    assert "unexplained_spike" in set(flags["check_name"])


def test_title_exclusion_drops_roundups_from_coverage():
    con = duckdb.connect()
    storage.init_schema(con)
    con.execute("INSERT INTO entities (entity_id, wiki_title) VALUES ('x', 'X')")
    con.execute("INSERT INTO raw_pageviews (entity_id, wiki_title, day, views) VALUES ('x', 'X', DATE '2026-01-02', 5)")
    con.execute("""INSERT INTO raw_guardian (article_id, entity_id, web_title, published_at, content_type) VALUES
        ('1', 'x', 'A real story', TIMESTAMP '2026-01-02 09:00', 'article'),
        ('2', 'x', 'Trump news at a glance: (things) happen', TIMESTAMP '2026-01-02 10:00', 'article'),
        ('3', 'x', 'Ukraine war briefing: what we know', TIMESTAMP '2026-01-02 11:00', 'article')""")
    transform.run(con, {"guardian": {"keep_types": ["article"], "exclude_title_patterns": ["at a glance", "briefing:"]}})
    assert con.execute("SELECT articles FROM daily_joined").fetchone()[0] == 1


def test_quality_ignores_errors_resolved_by_a_later_run():
    con = duckdb.connect()
    storage.init_schema(con)
    con.execute("""INSERT INTO ingest_log (source, entity_id, period_start, period_end, row_count, status, message, run_at) VALUES
        ('guardian', 'a', DATE '2026-12-14', DATE '2026-12-14', 0, 'error', 'old failure', now() - INTERVAL 2 HOUR),
        ('guardian', 'a', DATE '2026-12-14', DATE '2026-12-14', 0, 'ok', NULL, now() - INTERVAL 1 HOUR),
        ('guardian', 'b', DATE '2026-12-14', DATE '2026-12-14', 0, 'error', 'still failing', now())""")
    flags = quality.run(con, {})
    errors = flags[flags["check_name"] == "ingest_error"]
    assert list(errors["entity_id"]) == ["b"]
