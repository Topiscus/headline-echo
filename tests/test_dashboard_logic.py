"""Dashboard calculations: periods, bucketing, tag trends and spike markers."""

import pandas as pd
import pytest

from headline_echo.ui import analysis
from headline_echo.ui.periods import PERIODS, bucket_series, lag_sentence, pct_change, window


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
