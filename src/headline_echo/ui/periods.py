"""Time windows and bucketing for the dashboard. Pure pandas, no Streamlit: unit-tested directly.

Week and Month show daily values; 6 months and Year show weekly totals (weeks start on Monday).
Every window ends on the latest day with data and has an equally long previous window for
"change vs previous period".
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass(frozen=True)
class Period:
    key: str
    label: str       # button text
    title: str       # "Last 7 days"
    unit: str        # "week", used in "vs previous week"
    days: int
    freq: str        # "D" daily buckets, "W" weekly buckets


PERIODS: dict[str, Period] = {
    "week": Period("week", "Week", "Last 7 days", "week", 7, "D"),
    "month": Period("month", "Month", "Last 30 days", "month", 30, "D"),
    "half": Period("half", "6 months", "Last 6 months", "6 months", 182, "W"),
    "year": Period("year", "Year", "Last 12 months", "year", 364, "W"),
}
DEFAULT_PERIOD = "week"


def window(period: Period, last_day) -> tuple[pd.Timestamp, pd.Timestamp, pd.Timestamp, pd.Timestamp]:
    """(start, end, previous_start, previous_end), all inclusive days.

    Weekly periods end on the last COMPLETE week (a Sunday), so no bucket is a partial week."""
    end = pd.Timestamp(last_day).normalize()
    if period.freq == "W" and end.day_of_week != 6:
        end = end - pd.Timedelta(days=end.day_of_week + 1)
    start = end - pd.Timedelta(days=period.days - 1)
    prev_end = start - pd.Timedelta(days=1)
    prev_start = prev_end - pd.Timedelta(days=period.days - 1)
    return start, end, prev_start, prev_end


def x_domain(period: Period, start, end) -> list:
    """Shared x range for stacked charts, padded by half a bucket so bars and lines line up."""
    half = pd.Timedelta(hours=12) if period.freq == "D" else pd.Timedelta(days=3, hours=12)
    last_bucket = pd.Timestamp(end) if period.freq == "D" else pd.Timestamp(end) - pd.Timedelta(days=6)
    return [(pd.Timestamp(start) - half).isoformat(), (last_bucket + half).isoformat()]


def has_full_history(first_day, previous_start) -> bool:
    """A 'vs previous period' change is only meaningful if the previous window is fully covered."""
    return first_day is not None and pd.Timestamp(first_day) <= pd.Timestamp(previous_start)


def bucket_of(days: pd.Series, freq: str) -> pd.Series:
    days = pd.to_datetime(days)
    if freq == "W":
        return days - pd.to_timedelta(days.dt.day_of_week, unit="D")  # Monday of that week
    return days


def bucket_series(daily: pd.DataFrame, period: Period, start, end) -> pd.DataFrame:
    """Sum views, expected views and articles per bucket inside [start, end].

    `daily` has columns day, views, baseline, articles (any number of entities: they are summed).
    """
    d = daily[(daily["day"] >= start) & (daily["day"] <= end)].copy()
    if d.empty:
        return pd.DataFrame(columns=["bucket", "views", "baseline", "articles", "lift"])
    d["bucket"] = bucket_of(d["day"], period.freq)
    out = d.groupby("bucket", as_index=False).agg(
        views=("views", "sum"), baseline=("baseline", lambda s: s.sum(min_count=1)), articles=("articles", "sum"))
    out["lift"] = out["views"] / out["baseline"]
    return out


def pct_change(current: float, previous: float) -> float | None:
    if previous is None or pd.isna(previous) or previous == 0:
        return None
    return (current - previous) / previous * 100


def lag_sentence(lags: pd.DataFrame) -> str:
    """Plain-language summary of a median lag-correlation profile (columns lag, corr)."""
    lags = lags.dropna(subset=["corr"])
    if lags.empty:
        return "Not enough data yet to compare timing."
    best = lags.loc[lags["corr"].idxmax()]
    lag, corr = int(best["lag"]), float(best["corr"])
    if corr < 0.1:
        return f"No clear link between unusual coverage and unusual curiosity (strongest r = {corr:.2f})."
    if lag == 0:
        when = "on the same day"
    elif lag > 0:
        when = f"{lag} day{'s' if lag > 1 else ''} after coverage"
    else:
        when = f"{-lag} day{'s' if lag < -1 else ''} before coverage"
    after = lags[(lags["lag"] > max(lag, 0)) & (lags["corr"] >= corr * 0.5)]
    tail = f" Curiosity stays raised for about {len(after)} more day{'s' if len(after) != 1 else ''}." if lag >= 0 and len(after) else ""
    return f"Strongest link {when} (r = {corr:.2f}).{tail}"
