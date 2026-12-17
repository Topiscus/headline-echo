"""Dashboard calculations on already-loaded frames. Pure pandas: no database, no Streamlit."""

from __future__ import annotations

import numpy as np
import pandas as pd

from headline_echo.ui.periods import Period, bucket_of, pct_change

MAX_MARKS_ONE_TAG = 5
MAX_MARKS_MANY_TAGS = 8


def tag_rows(daily: pd.DataFrame, period: Period, start, end, prev_start, prev_end, compare: bool = True) -> pd.DataFrame:
    """One row per tag: totals for the window, change vs the previous window, lift, a sparkline
    of views per bucket, and the window's peak-curiosity day (for the headline lookup)."""
    cur = daily[(daily["day"] >= start) & (daily["day"] <= end)]
    prev = daily[(daily["day"] >= prev_start) & (daily["day"] <= prev_end)]
    if cur.empty:
        return pd.DataFrame()
    totals = cur.groupby(["entity_id", "name", "category", "tag"], as_index=False).agg(
        articles=("articles", "sum"), views=("views", "sum"), baseline=("baseline", lambda s: s.sum(min_count=1)))
    before = prev.groupby("entity_id").agg(prev_articles=("articles", "sum"), prev_views=("views", "sum"))
    rows = totals.join(before, on="entity_id")
    nan = float("nan")
    rows["articles_change"] = [(pct_change(a, p) if compare else None) or (0.0 if compare and a == p else nan)
                               for a, p in zip(rows["articles"], rows["prev_articles"])]
    rows["views_change"] = [(pct_change(v, p) if compare else None) or (0.0 if compare and v == p else nan)
                            for v, p in zip(rows["views"], rows["prev_views"])]
    rows["articles_change"] = rows["articles_change"].astype(float)
    rows["views_change"] = rows["views_change"].astype(float)
    rows["lift"] = rows["views"] / rows["baseline"]

    c = cur.copy()
    c["bucket"] = bucket_of(c["day"], period.freq)
    spark = c.groupby(["entity_id", "bucket"])["views"].sum().groupby("entity_id").apply(list)
    rows["trend"] = rows["entity_id"].map(spark)
    peak = cur.dropna(subset=["lift"]).sort_values("lift").groupby("entity_id").tail(1).set_index("entity_id")["day"]
    rows["peak_day"] = rows["entity_id"].map(peak)
    return rows.sort_values("views", ascending=False).reset_index(drop=True)


def select_spikes(events: pd.DataFrame, start, end, max_marks: int) -> pd.DataFrame:
    """The largest coverage bursts whose peak falls inside the window, numbered in date order.

    `mark_day` is the burst's peak-curiosity day (falls back to its busiest coverage day for
    metrics built before that column existed)."""
    if events.empty:
        return events.assign(mark_day=pd.Series(dtype="datetime64[ns]"), n=pd.Series(dtype=int))
    e = events.copy()
    peak_view = pd.to_datetime(e["peak_view_day"]) if "peak_view_day" in e else pd.Series(pd.NaT, index=e.index)
    e["mark_day"] = peak_view.fillna(pd.to_datetime(e["peak_article_day"]))
    e = e[(e["mark_day"] >= start) & (e["mark_day"] <= end)]
    e = e.sort_values("peak_lift", ascending=False).head(max_marks).sort_values("mark_day")
    e["n"] = range(1, len(e) + 1)
    return e.reset_index(drop=True)


def place_marks(marks: pd.DataFrame, series: pd.DataFrame, freq: str) -> pd.DataFrame:
    """Attach each mark to its chart bucket and the views value drawn there (marker height)."""
    if marks.empty:
        return marks.assign(bucket=pd.Series(dtype="datetime64[ns]"), y=pd.Series(dtype=float))
    m = marks.copy()
    m["bucket"] = bucket_of(m["mark_day"], freq)
    return m.merge(series[["bucket", "views"]].rename(columns={"views": "y"}), on="bucket", how="left")


# ---------------------------------------------------------------- v2: unexplained spikes and research leads

UNEXPLAINED_LIFT = 3.0     # views this many times expected ...
QUIET_DAYS = 2             # ... with no counted article within this many days either side
LASTING_AFTERLIFE = 1.2    # still this far above normal 8-14 days after a burst
MAX_UNKNOWN_MARKS = 3
MAX_CARDS_PER_KIND = 3


def unexplained_spikes(daily: pd.DataFrame, start, end, min_lift: float = UNEXPLAINED_LIFT) -> pd.DataFrame:
    """Days in [start, end] where curiosity jumped with no Guardian coverage nearby.
    Consecutive flagged days of one tag (within 7 days) are merged into one spike, peak day kept."""
    rows = []
    for entity_id, g in daily.sort_values("day").groupby("entity_id"):
        g = g.set_index("day")
        nearby = g["articles"].rolling(2 * QUIET_DAYS + 1, center=True, min_periods=1).sum()
        hits = g[(g["lift"] >= min_lift) & (nearby == 0)]
        hits = hits[(hits.index >= start) & (hits.index <= end)]
        if hits.empty:
            continue
        group = (hits.index.to_series().diff().dt.days.fillna(99) > 7).cumsum()
        for _, h in hits.groupby(group.values):
            peak_day = h["lift"].idxmax()
            rows.append({"entity_id": entity_id, "name": h["name"].iloc[0], "category": h["category"].iloc[0],
                         "mark_day": peak_day, "first_day": h.index.min(), "last_day": h.index.max(),
                         "days": len(h), "peak_lift": float(h["lift"].max())})
    cols = ["entity_id", "name", "category", "mark_day", "first_day", "last_day", "days", "peak_lift"]
    return pd.DataFrame(rows, columns=cols).sort_values("peak_lift", ascending=False).reset_index(drop=True)


def combine_marks(bursts: pd.DataFrame, unknown: pd.DataFrame, max_unknown: int = MAX_UNKNOWN_MARKS) -> pd.DataFrame:
    """Numbered burst marks plus '?' marks for the strongest unexplained spikes, in date order."""
    b = bursts.assign(kind="burst", label=bursts["n"].astype(str)) if not bursts.empty else pd.DataFrame()
    u = unknown.head(max_unknown).assign(kind="unknown", label="?", articles=0,
                                         headline="No Guardian coverage found nearby — search the web for this date",
                                         url=None) if not unknown.empty else pd.DataFrame()
    out = pd.concat([b, u], ignore_index=True)
    return out.sort_values("mark_day").reset_index(drop=True) if not out.empty else out


def closer_look(events: pd.DataFrame, unknown: pd.DataFrame, start, end, per_kind: int = MAX_CARDS_PER_KIND) -> list[dict]:
    """Research leads, strongest first within each kind: no coverage found, lasting interest, curiosity first."""
    cards: list[dict] = []
    for u in unknown.drop_duplicates("entity_id").head(per_kind).itertuples():
        span = (f"{u.first_day:%d %b}" if u.first_day == u.last_day else f"{u.first_day:%d %b} – {u.last_day:%d %b}") + f" {u.last_day:%Y}"
        cards.append({"kind": "unknown", "entity_id": u.entity_id, "when": span, "day": u.mark_day,
                      "metric": f"Views up to {u.peak_lift:.1f}× normal" + (f" on {u.days} days" if u.days > 1 else "")
                                + " · no Guardian article within two days",
                      "question": "Views jumped while the Guardian published nothing on this topic. "
                                  "What happened, and where did people hear about it: TV, social media, other outlets?"})
    ev = events[(events["start_day"] >= start) & (events["start_day"] <= end)]
    complete = ev["complete"] if "complete" in ev else True
    lasting = ev[(ev["afterlife_lift"] >= LASTING_AFTERLIFE) & complete].sort_values("afterlife_lift", ascending=False)
    for e in lasting.drop_duplicates("entity_id").head(per_kind).itertuples():
        cards.append({"kind": "lasting", "entity_id": e.entity_id, "when": f"After {e.start_day:%d %b %Y}", "day": e.start_day,
                      "metric": f"Still {e.afterlife_lift:.1f}× normal 8–14 days after the coverage",
                      "question": "Views stayed high after the Guardian stopped publishing. What else kept the topic in view?"})
    first = ev[ev["lead_days"] >= 1].sort_values(["lead_days", "peak_lift"], ascending=False)
    for e in first.drop_duplicates("entity_id").head(per_kind).itertuples():
        cards.append({"kind": "first", "entity_id": e.entity_id, "when": f"{e.start_day:%d %b %Y}", "day": e.start_day,
                      "metric": f"Views at least 1.5× normal for {int(e.lead_days)} day{'s' if e.lead_days > 1 else ''} before the first article",
                      "question": "People were looking this up before the Guardian covered it. Where did the interest start?"})
    return cards


# ---------------------------------------------------------------- v3: patterns over all data

FATIGUE_MIN_BURSTS = 2        # coverage bursts needed in each 3-month window
MAP_MIN_R = 0.3                # weakest link drawn: share of spike days in common
MAP_ASPECT = 1.7              # map width ÷ height on a typical screen
MAP_LINKS_PER_TOPIC = 3        # at most this many strongest links kept per topic
SPIKE_LIFT = 1.5               # a "spike day": views at least this far above expected
MIN_SHARED_SPIKE_DAYS = 3      # pairs need at least this many spike days in common


def extra_views_per_article(events: pd.DataFrame) -> float:
    """Median extra Wikipedia views per Guardian article across coverage bursts. NaN without bursts."""
    vals = events["amplification"].dropna() if not events.empty else pd.Series(dtype=float)
    return float(vals.median()) if len(vals) else float("nan")


def fatigue(events: pd.DataFrame, last_day, min_bursts: int = FATIGUE_MIN_BURSTS) -> pd.DataFrame:
    """Per topic: median extra views per article of its coverage bursts in the last 3 complete months
    vs the 3 months before. Falling = recent bursts came with fewer extra views (possible attention fatigue)."""
    last = pd.Timestamp(last_day)
    month_end = last if (last + pd.Timedelta(days=1)).day == 1 else last.replace(day=1) - pd.Timedelta(days=1)
    now_start = (month_end + pd.Timedelta(days=1)) - pd.DateOffset(months=3)
    then_start = now_start - pd.DateOffset(months=3)
    rows = []
    if not events.empty:
        for (entity_id, name, category), g in events.groupby(["entity_id", "name", "category"]):
            then = g[(g["start_day"] >= then_start) & (g["start_day"] < now_start)]
            now = g[(g["start_day"] >= now_start) & (g["start_day"] <= month_end)]
            if len(then) < min_bursts or len(now) < min_bursts:
                continue
            # Clipped at 0: a burst that drew no extra readers counts as zero response, not a negative one.
            a, b = max(then["amplification"].median(), 0.0), max(now["amplification"].median(), 0.0)
            change = (b - a) / a * 100 if a and a > 0 else float("nan")
            rows.append({"entity_id": entity_id, "name": name, "category": category, "then": a, "now": b, "change": change,
                         "bursts": len(then) + len(now)})
    out = pd.DataFrame(rows, columns=["entity_id", "name", "category", "then", "now", "change", "bursts"])
    out.attrs["windows"] = (then_start, now_start - pd.Timedelta(days=1), now_start, month_end)
    return out.dropna(subset=["change"]).sort_values("change").reset_index(drop=True)


def topic_correlations(daily: pd.DataFrame, spike_lift: float = SPIKE_LIFT, min_days: int = MIN_SHARED_SPIKE_DAYS) -> pd.DataFrame:
    """How often two topics spike together, beyond chance.

    For the topic with fewer spike days: the share of its spike days that fall within a day of the
    other topic's spikes, after removing what independent topics would share by coincidence
    (column r, 0..1; column days = spike days actually in common)."""
    wide = daily.pivot_table(index="day", columns="entity_id", values="lift")
    if wide.empty:
        return pd.DataFrame(columns=["a", "b", "r", "days"])
    wide = wide.reindex(pd.date_range(wide.index.min(), wide.index.max(), freq="D"))
    spikes = (wide >= spike_lift).fillna(False)
    near = spikes | spikes.shift(1, fill_value=False) | spikes.shift(-1, fill_value=False)
    s, n = spikes.to_numpy(dtype=float), near.to_numpy(dtype=float)
    together = s.T @ n                        # [i, j]: spike days of i within a day of a spike of j
    counts, near_share = s.sum(axis=0), n.mean(axis=0)
    ids = list(wide.columns)
    rows = []
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            small, other = (i, j) if counts[i] <= counts[j] else (j, i)
            if counts[small] == 0:
                continue
            shared = together[small, other]
            expected = counts[small] * near_share[other]          # coincidences if independent
            if shared < min_days or counts[small] - expected <= 0:
                continue
            score = (shared - expected) / (counts[small] - expected)
            if score > 0:
                rows.append({"a": ids[i], "b": ids[j], "r": float(min(score, 1.0)), "days": int(shared)})
    return pd.DataFrame(rows, columns=["a", "b", "r", "days"]).sort_values("r", ascending=False).reset_index(drop=True)


def select_links(pairs: pd.DataFrame, min_r: float = MAP_MIN_R, per_topic: int = MAP_LINKS_PER_TOPIC) -> pd.DataFrame:
    """Each topic keeps its strongest links above min_r (at most per_topic); the union is drawn."""
    strong = pairs[pairs["r"] >= min_r]
    keep = set()
    for topic in pd.unique(strong[["a", "b"]].values.ravel()):
        mine = strong[(strong["a"] == topic) | (strong["b"] == topic)].head(per_topic)
        keep.update(mine.index)
    return strong.loc[sorted(keep)].sort_values("r", ascending=False).reset_index(drop=True)


def _fr_layout(n: int, edges: list, rng, iterations: int) -> np.ndarray:
    pos = rng.uniform(-1, 1, size=(n, 2))
    if n == 1:
        return np.zeros((1, 2))
    k = np.sqrt(6.0 / n)          # ideal distance: a little more room than classic FR for labels
    temp = 0.2
    for _ in range(iterations):
        delta = pos[:, None, :] - pos[None, :, :]
        dist = np.linalg.norm(delta, axis=2) + 1e-9
        disp = (delta / dist[..., None] * (k * k / dist)[..., None]).sum(axis=1)
        for i, j, r in edges:
            d = pos[i] - pos[j]
            dl = np.linalg.norm(d) + 1e-9
            force = d / dl * (dl * dl / k) * (0.5 + r)
            disp[i] -= force
            disp[j] += force
        length = np.linalg.norm(disp, axis=1) + 1e-9
        pos += disp / length[:, None] * np.minimum(length, temp)[:, None]
        temp = max(temp * 0.985, 0.005)
    return pos


def force_layout(nodes: list[str], links: pd.DataFrame, seed: int = 7, iterations: int = 400) -> dict[str, tuple[float, float]]:
    """Deterministic Fruchterman-Reingold layout: linked topics attract (stronger links pull harder),
    all topics repel. Each group of connected topics gets its own column of the map, sized by its
    number of topics, so separate groups never pile up in one corner. Positions are in 0..1."""
    if not nodes:
        return {}
    rng = np.random.default_rng(seed)
    index = {t: i for i, t in enumerate(nodes)}
    edges = [(index[a], index[b], r) for a, b, r in links[["a", "b", "r"]].itertuples(index=False) if a in index and b in index]
    parent = list(range(len(nodes)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i, j, _ in edges:
        parent[root(i)] = root(j)
    groups: dict[int, list[int]] = {}
    for i in range(len(nodes)):
        groups.setdefault(root(i), []).append(i)
    ordered = sorted(groups.values(), key=lambda g: (-len(g), min(g)))
    total = sum(len(g) + 1 for g in ordered)
    out: dict[str, tuple[float, float]] = {}
    left = 0.0
    for g in ordered:
        width = (len(g) + 1) / total
        local = {old: new for new, old in enumerate(g)}
        sub = [(local[i], local[j], r) for i, j, r in edges if i in local and j in local]
        pos = _fr_layout(len(g), sub, rng, iterations)
        # One scale for both axes keeps each group's shape. The map is about MAP_ASPECT times wider than
        # tall, so a step of 1 in y covers MAP_ASPECT times the screen distance of a step of 1 in x.
        lo, hi = pos.min(axis=0), pos.max(axis=0)
        rx, ry = hi - lo
        limits = [0.76 * width / rx if rx > 0 else np.inf, 0.88 / (ry * MAP_ASPECT) if ry > 0 else np.inf]
        s = min(limits) if np.isfinite(min(limits)) else 0.0
        # A round group on a wide map may stretch sideways (at most 2×) to use the free width.
        sx = min(limits[0], 2 * s) if s > 0 and np.isfinite(limits[0]) else s
        mid = (lo + hi) / 2
        for old, new in local.items():
            x = left + width / 2 + (pos[new, 0] - mid[0]) * sx
            yy = 0.5 + (pos[new, 1] - mid[1]) * s * MAP_ASPECT
            out[nodes[old]] = (float(x), float(yy))
        left += width
    return out


def covered_but_quiet(rows: pd.DataFrame, period_days: int) -> dict | None:
    """Among well-covered topics in the period (about 5+ articles a week), the one curiosity moved least."""
    if rows.empty:
        return None
    covered = rows[rows["articles"] >= max(5, period_days * 0.7)].dropna(subset=["lift"])
    if covered.empty:
        return None
    r = covered.sort_values("lift").iloc[0]
    return {"entity_id": r["entity_id"], "name": r["name"], "articles": int(r["articles"]), "lift": float(r["lift"])}
