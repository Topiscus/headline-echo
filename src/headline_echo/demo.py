"""Demo data so the dashboard runs without API keys.

Two sources, in order of preference for `headline-echo demo`:
1. A counts-only snapshot of YOUR real data (`headline-echo export-snapshot`), stored in
   demo_data/snapshot/. It holds daily article COUNTS and pageviews only: no headlines,
   URLs or other Guardian content, so it can be committed to a public repository.
2. A synthetic dataset with clearly fictional topics, generated deterministically.
   It exists to show how the dashboard works, not to show findings.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from headline_echo import metrics, quality, storage, transform
from headline_echo.config import ROOT

SNAPSHOT_DIR = ROOT / "demo_data" / "snapshot"
DEMO_DB = ROOT / "data" / "demo.duckdb"

# category: (base views, background articles/day, excess views per article, decay days, share curiosity-led)
SYNTHETIC_CATEGORIES = {
    "geopolitics": (8000, 0.8, 1400, 2.0, 0.10),
    "technology": (15000, 1.2, 700, 3.0, 0.15),
    "environment": (3000, 1.0, 120, 1.5, 0.05),
    "economy": (5000, 0.7, 350, 2.0, 0.10),
    "science_health": (4000, 0.4, 1100, 4.0, 0.30),
    "people": (30000, 1.6, 2200, 2.0, 0.20),
    "culture_sport": (12000, 0.5, 2800, 5.0, 0.45),
}


def synthetic_frames(days: int = 365, entities_per_category: int = 3, seed: int = 7):
    rng = np.random.default_rng(seed)
    end = datetime.now(UTC).date() - timedelta(days=1)
    calendar = pd.date_range(end=end, periods=days, freq="D")
    weekday = calendar.day_of_week.to_numpy()

    entities, pageviews, articles = [], [], []
    # Stories shared by the topics of one category (covered together), and one link the public
    # makes without shared coverage (technology 1 + economy 1), so the topic map has structure.
    shared_days = {c: sorted(rng.choice(np.arange(30, days - 20), 7, replace=False)) for c in SYNTHETIC_CATEGORIES}
    public_link_days = sorted(rng.choice(np.arange(30, days - 20), 6, replace=False))
    # Attention fatigue / growth: per-article response changes linearly over the year
    drift = {"geopolitics": (1.5, 0.5), "people": (1.3, 0.8), "technology": (0.6, 1.5)}
    for category, (base, bg_rate, amp, decay, led_share) in SYNTHETIC_CATEGORIES.items():
        trend_amp = np.linspace(*drift.get(category, (1.0, 1.0)), days)
        for k in range(1, entities_per_category + 1):
            entity_id = f"demo_{category}_{k}"
            label = f"{category.replace('_', ' ').title()} topic {k} (synthetic)"
            entities.append({"entity_id": entity_id, "wiki_title": entity_id, "guardian_tag": "", "guardian_query": "",
                             "category": category, "display_name": label})
            scale = base * rng.uniform(0.5, 1.6)
            weekly = np.where(weekday >= 5, 0.85 if category in {"technology", "economy"} else 1.05, 1.0)
            trend = 1 + 0.15 * np.sin(np.linspace(0, 2 * np.pi, days) + rng.uniform(0, 6))
            views = scale * weekly * trend * rng.lognormal(0, 0.08, days)
            daily_articles = rng.poisson(bg_rate, days).astype(float)

            for _ in range(rng.poisson(8)):
                start = int(rng.integers(30, days - 5))
                length = int(rng.integers(1, 4))
                burst = rng.integers(4, 18, length).astype(float)
                daily_articles[start : start + length] += burst[: max(0, min(length, days - start))]
                total = burst.sum() * amp * trend_amp[start] * rng.lognormal(0, 0.4)
                t = np.arange(days - start)
                views[start:] += total * (1 - np.exp(-1 / decay)) * np.exp(-t / decay)
                if rng.random() < led_share:  # curiosity rises before the coverage starts
                    pre = min(start, 3)
                    views[start - pre : start] += total * 0.15 * np.linspace(0.3, 1, pre)

            shared_articles = {}
            for start in shared_days[category]:
                if rng.random() < 0.85:
                    n = int(rng.integers(4, 10))
                    shared_articles[start] = n
                    total = n * amp * trend_amp[start] * rng.lognormal(0, 0.3)
                    t = np.arange(days - start)
                    views[start:] += total * (1 - np.exp(-1 / decay)) * np.exp(-t / decay)
            if (category, k) in {("technology", 1), ("economy", 1)}:
                for start in public_link_days:
                    views[start : start + 2] *= rng.uniform(1.8, 2.6)

            if category == "technology" and k == 1:  # one unexplained spike for the quality check
                views[days // 2] *= 6
                daily_articles[days // 2 - 3 : days // 2 + 4] = 0

            for start, n in shared_articles.items():
                for i in range(n):
                    articles.append({"article_id": f"synthetic/shared/{category}/{calendar[start].date()}/{i}", "entity_id": entity_id,
                                     "web_title": f"Synthetic story covering several {category.replace('_', ' ')} topics #{i + 1}",
                                     "published_at": calendar[start] + pd.Timedelta(hours=8), "content_type": "article"})
            for d, (v, a) in enumerate(zip(views, daily_articles)):
                pageviews.append({"entity_id": entity_id, "wiki_title": entity_id, "day": calendar[d].date(), "views": int(v)})
                for i in range(int(a)):
                    title = f"Synthetic article about {label} #{i + 1}"
                    if i == 0 and rng.random() < 0.02:
                        title = "News at a glance (synthetic roundup)"
                    articles.append({"article_id": f"synthetic/{entity_id}/{calendar[d].date()}/{i}", "entity_id": entity_id,
                                     "web_title": title, "published_at": calendar[d] + pd.Timedelta(hours=9),
                                     "content_type": "article"})
    return pd.DataFrame(entities), pd.DataFrame(pageviews), pd.DataFrame(articles)


def snapshot_frames(directory: Path | None = None):
    directory = directory or SNAPSHOT_DIR
    entities = duckdb.sql(f"SELECT * FROM read_parquet('{(directory / 'entities.parquet').as_posix()}')").df()
    daily = duckdb.sql(f"SELECT * FROM read_parquet('{(directory / 'daily.parquet').as_posix()}')").df()
    pageviews = daily[["entity_id", "day", "views"]].merge(entities[["entity_id", "wiki_title"]], on="entity_id")
    rows = []
    for r in daily[daily["articles"] > 0].itertuples():
        for i in range(int(r.articles)):  # placeholder rows: counts only, no content
            rows.append({"article_id": f"snapshot/{r.entity_id}/{r.day}/{i}", "entity_id": r.entity_id, "web_title": None,
                         "published_at": pd.Timestamp(r.day) + pd.Timedelta(hours=12), "content_type": "article"})
    return entities, pageviews, pd.DataFrame(rows, columns=["article_id", "entity_id", "web_title", "published_at", "content_type"])


def build_demo_db(path: Path = DEMO_DB, source: str = "auto", settings: dict | None = None) -> str:
    """Create (or replace) the demo database. Returns which source was used."""
    if source == "auto":
        source = "snapshot" if (SNAPSHOT_DIR / "daily.parquet").exists() else "synthetic"
    entities, pageviews, articles = snapshot_frames() if source == "snapshot" else synthetic_frames()

    path.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", ".wal"):
        Path(str(path) + suffix).unlink(missing_ok=True)
    with duckdb.connect(str(path)) as con:
        storage.init_schema(con)
        for col in ("guardian_tag", "guardian_query", "display_name", "category", "wiki_title"):
            if col not in entities:
                entities[col] = None
        con.register("e", entities)
        con.execute("INSERT INTO entities (entity_id, wiki_title, guardian_query, guardian_tag, category, display_name) "
                    "SELECT entity_id, wiki_title, guardian_query, guardian_tag, category, display_name FROM e")
        con.register("p", pageviews)
        con.execute("INSERT INTO raw_pageviews (entity_id, wiki_title, day, views) SELECT entity_id, wiki_title, day, views FROM p")
        if not articles.empty:
            con.register("a", articles)
            con.execute("INSERT INTO raw_guardian (article_id, entity_id, web_title, published_at, content_type, matched_by) "
                        f"SELECT article_id, entity_id, web_title, published_at, content_type, '{source}' FROM a")
        con.execute("INSERT INTO ingest_log (source, entity_id, period_start, period_end, row_count, status, message) "
                    "SELECT 'demo', entity_id, min(day), max(day), count(*), 'ok', ? FROM raw_pageviews GROUP BY entity_id",
                    [f"demo data: {source}"])
        transform.run(con, settings)
        metrics.build(con, settings)
        quality.run(con, settings)
    return source


def export_snapshot(con, directory: Path | None = None) -> tuple[int, int]:
    """Write counts-only parquet files from the real database (no Guardian content)."""
    directory = directory or SNAPSHOT_DIR
    directory.mkdir(parents=True, exist_ok=True)
    queries = {
        "entities": "SELECT entity_id, wiki_title, category, display_name FROM entities ORDER BY entity_id",
        "daily": "SELECT entity_id, day, views, articles FROM daily_joined ORDER BY entity_id, day",
    }
    counts = []
    for name, query in queries.items():
        target = (directory / f"{name}.parquet").as_posix().replace("'", "''")
        con.execute(f"COPY ({query}) TO '{target}' (FORMAT parquet, COMPRESSION zstd)")
        counts.append(con.execute(f"SELECT count(*) FROM ({query})").fetchone()[0])
    return counts[0], counts[1]
