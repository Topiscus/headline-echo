"""Dashboard calculations: periods, bucketing, tag trends and spike markers."""

import numpy as np
import pandas as pd
import pytest

from headline_echo.ui import analysis
from headline_echo.ui.periods import (
    PERIODS,
    bucket_series,
    lag_sentence,
    pct_change,
    window,
)


def daily_frame(days=120, entities=("a", "b")):
    rows = []
    for e in entities:
        for i, day in enumerate(pd.date_range("2026-01-01", periods=days, freq="D")):
            rows.append({"entity_id": e, "name": e.upper(), "category": "test", "tag": f"t/{e}", "day": day,
                         "views": 100.0 + (50 if i == days - 3 else 0), "baseline": 100.0, "lift": 1.5 if i == days - 3 else 1.0,
                         "articles": 2 if i % 7 == 0 else 0})
    return pd.DataFrame(rows)


def test_windows_are_equal_length_and_adjacent():
    for p in PERIODS.values():
        start, end, p_start, p_end = window(p, "2026-12-14")
        assert (end - start).days + 1 == p.days == (p_end - p_start).days + 1
        assert (start - p_end).days == 1


def test_weekly_buckets_start_on_monday_and_sum():
    d = daily_frame(entities=("a",))
    p = PERIODS["half"]
    start, end, *_ = window(p, d["day"].max())
    s = bucket_series(d, p, start, end)
    assert (s["bucket"].dt.day_of_week == 0).all()
    assert s["views"].sum() == d[(d["day"] >= start) & (d["day"] <= end)]["views"].sum()


def test_daily_week_view_has_seven_points():
    d = daily_frame(entities=("a",))
    p = PERIODS["week"]
    start, end, *_ = window(p, d["day"].max())
    assert len(bucket_series(d, p, start, end)) == 7


def test_tag_rows_changes_trend_and_peak_day():
    d = daily_frame()
    p = PERIODS["week"]
    start, end, ps, pe = window(p, d["day"].max())
    rows = analysis.tag_rows(d, p, start, end, ps, pe).set_index("entity_id")
    assert len(rows.loc["a", "trend"]) == 7
    assert rows.loc["a", "peak_day"] == d["day"].max() - pd.Timedelta(days=2)
    assert rows.loc["a", "views"] == 750


def test_pct_change_handles_zero():
    assert pct_change(10, 0) is None and pct_change(15, 10) == pytest.approx(50)


def test_select_spikes_keeps_largest_in_window_numbered_by_date():
    ev = pd.DataFrame({
        "event_id": list("pqrs"), "entity_id": "a", "peak_lift": [3.0, 1.2, 2.0, 5.0],
        "peak_article_day": pd.to_datetime(["2026-03-01", "2026-03-05", "2026-03-10", "2025-01-01"]),
        "peak_view_day": pd.to_datetime(["2026-03-02", None, "2026-03-10", "2025-01-01"])})
    marks = analysis.select_spikes(ev, pd.Timestamp("2026-03-01"), pd.Timestamp("2026-03-31"), 2)
    assert list(marks["event_id"]) == ["p", "r"] and list(marks["n"]) == [1, 2]
    assert marks.loc[0, "mark_day"] == pd.Timestamp("2026-03-02")


def test_lag_sentence_reads_naturally():
    lags = pd.DataFrame({"lag": range(-3, 4), "corr": [0.02, 0.05, 0.1, 0.45, 0.3, 0.25, 0.05]})
    text = lag_sentence(lags)
    assert text.startswith("Strongest link on the same day (r = 0.45)")
    assert "2 more days" in text


def test_weekly_windows_end_on_a_complete_week():
    from headline_echo.ui.periods import has_full_history
    start, end, ps, pe = window(PERIODS["year"], "2026-12-14")  # a Monday
    assert end == pd.Timestamp("2026-12-13") and end.day_of_week == 6 and start.day_of_week == 0
    assert not has_full_history("2026-01-01", ps) and has_full_history("2024-01-01", ps)


def test_unexplained_spikes_need_high_lift_and_no_coverage_nearby():
    d = daily_frame(days=60, entities=("a",))
    d["articles"] = 0
    d.loc[d.index[40], "lift"] = 4.0                      # spike, no coverage -> flagged
    d.loc[d.index[50], "lift"] = 4.0                      # spike, article the day before -> not flagged
    d.loc[d.index[49], "articles"] = 3
    d.loc[d.index[30], "lift"] = 2.0                      # too small -> not flagged
    u = analysis.unexplained_spikes(d, d["day"].min(), d["day"].max())
    assert list(u["mark_day"]) == [d["day"].iloc[40]]


def test_consecutive_unexplained_days_merge_into_one_spike():
    d = daily_frame(days=60, entities=("a",))
    d["articles"] = 0
    for i, lift in ((40, 3.1), (44, 3.3), (45, 3.1)):
        d.loc[d.index[i], "lift"] = lift
    u = analysis.unexplained_spikes(d, d["day"].min(), d["day"].max())
    assert len(u) == 1 and u.loc[0, "days"] == 3 and u.loc[0, "mark_day"] == d["day"].iloc[44]


def test_combine_marks_numbers_bursts_and_question_marks_unknown():
    bursts = pd.DataFrame({"n": [1], "mark_day": [pd.Timestamp("2026-03-02")], "name": ["A"], "peak_lift": [2.0],
                           "headline": ["H"], "url": ["u"], "color": ["#fff"], "articles": [5]})
    unknown = pd.DataFrame({"mark_day": [pd.Timestamp("2026-02-01")], "name": ["B"], "peak_lift": [3.5], "color": ["#ccc"]})
    m = analysis.combine_marks(bursts, unknown)
    assert list(m["label"]) == ["?", "1"] and list(m["kind"]) == ["unknown", "burst"]


def test_closer_look_finds_each_kind():
    ev = pd.DataFrame({"entity_id": ["a", "b"], "start_day": pd.to_datetime(["2026-03-01", "2026-03-05"]),
                       "afterlife_lift": [1.5, 1.0], "decay_days": [9, 2], "lead_days": [0, 2], "peak_lift": [2.0, 1.8]})
    unknown = pd.DataFrame({"entity_id": ["c"], "mark_day": [pd.Timestamp("2026-03-10")], "first_day": [pd.Timestamp("2026-03-10")],
                            "last_day": [pd.Timestamp("2026-03-10")], "days": [1], "peak_lift": [4.1]})
    cards = analysis.closer_look(ev, unknown, pd.Timestamp("2026-03-01"), pd.Timestamp("2026-03-31"))
    assert [(c["kind"], c["entity_id"]) for c in cards] == [("unknown", "c"), ("lasting", "a"), ("first", "b")]
    assert "1.5× normal 8–14 days" in cards[1]["metric"] and "4.1×" in cards[0]["metric"]


def test_fatigue_compares_burst_response_in_complete_three_month_windows():
    days = ["2026-06-10", "2026-07-15", "2026-08-20", "2026-09-10", "2026-10-15", "2026-11-20", "2026-12-05"]
    amp = [800, 1000, 1200, 400, 500, 600, 50]        # December is incomplete and ignored
    ev = pd.DataFrame({"entity_id": "a", "name": "A", "category": "c", "start_day": pd.to_datetime(days), "amplification": amp})
    fat = analysis.fatigue(ev, pd.Timestamp("2026-12-14"))
    t0, t1, n0, n1 = fat.attrs["windows"]
    assert (n0, n1) == (pd.Timestamp("2026-09-01"), pd.Timestamp("2026-11-30"))
    assert fat.loc[0, "then"] == 1000 and fat.loc[0, "now"] == 500 and fat.loc[0, "change"] == pytest.approx(-50)


def test_fatigue_needs_bursts_in_both_windows():
    ev = pd.DataFrame({"entity_id": "a", "name": "A", "category": "c",
                       "start_day": pd.to_datetime(["2026-10-01", "2026-11-01"]), "amplification": [100, 200]})
    assert analysis.fatigue(ev, pd.Timestamp("2026-12-14")).empty


def test_topics_spiking_together_are_linked_and_unrelated_ones_are_not():
    days = pd.date_range("2026-01-01", periods=200, freq="D")
    together = [20, 50, 90, 130, 170]
    frames = []
    for e, spike_days in (("a", together), ("b", [d + 1 for d in together]), ("c", [10, 70, 110, 150, 190])):
        lift = np.ones(200)
        lift[spike_days] = 2.0
        frames.append(pd.DataFrame({"entity_id": e, "day": days, "lift": lift}))
    pairs = analysis.topic_correlations(pd.concat(frames))
    links = analysis.select_links(pairs)
    assert list(zip(links["a"], links["b"])) == [("a", "b")] and links.loc[0, "days"] == 5 and links.loc[0, "r"] == 1.0


def test_links_are_capped_per_topic():
    pairs = pd.DataFrame({"a": ["x"] * 5, "b": list("pqrst"), "r": [0.9, 0.8, 0.7, 0.6, 0.5]})
    links = analysis.select_links(pairs, min_r=0.3, per_topic=3)
    assert set(links["b"]) >= {"p", "q", "r"}
    assert len(links[(links["a"] == "x")]) <= 5  # x keeps 3; p..t may keep their own single link


def test_force_layout_is_deterministic_and_pulls_linked_topics_together():
    chain = pd.DataFrame({"a": ["a", "b", "c"], "b": ["b", "c", "d"], "r": [0.9, 0.9, 0.9]})
    p1 = analysis.force_layout(list("abcd"), chain)
    assert p1 == analysis.force_layout(list("abcd"), chain)
    dist = lambda u, v: np.hypot(p1[u][0] - p1[v][0], p1[u][1] - p1[v][1])
    assert dist("a", "b") < dist("a", "d")
    assert all(0 <= x <= 1 and 0 <= y <= 1 for x, y in p1.values())


def test_force_layout_gives_separate_groups_their_own_columns():
    pairs = pd.DataFrame({"a": ["a", "c"], "b": ["b", "d"], "r": [0.8, 0.8]})
    p = analysis.force_layout(list("abcde"), pairs)
    left, right = sorted([{"a", "b"}, {"c", "d"}], key=lambda g: min(p[t][0] for t in g))
    assert max(p[t][0] for t in left) < min(p[t][0] for t in right)
    assert all(0 <= x <= 1 and 0 <= y <= 1 for x, y in p.values())


def test_covered_but_quiet_picks_lowest_lift_among_well_covered():
    rows = pd.DataFrame({"entity_id": list("abc"), "name": list("ABC"), "articles": [40, 50, 2], "lift": [1.4, 1.01, 0.5]})
    assert analysis.covered_but_quiet(rows, 30)["entity_id"] == "b"
