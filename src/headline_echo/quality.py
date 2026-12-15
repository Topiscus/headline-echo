"""Data quality checks, run at the end of every `update`. Flags problems; never deletes data.

Results are stored in the `quality_flags` table and printed as a short report.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd

DEFAULTS = {"unexplained_spike_lift": 3.0, "volume_shift_ratio": 3.0}


def run(con, settings: dict | None = None) -> pd.DataFrame:
    q = {**DEFAULTS, **((settings or {}).get("quality", {}))}
    flags: list[dict] = []

    def flag(level: str, check: str, entity_id: str | None, detail: str) -> None:
        flags.append({"level": level, "check_name": check, "entity_id": entity_id, "detail": detail})

    # 1. Entities without any pageview data
    for (entity_id,) in con.execute("""
        SELECT entity_id FROM entities
        WHERE entity_id NOT IN (SELECT DISTINCT entity_id FROM raw_pageviews)
    """).fetchall():
        flag("warn", "no_pageviews", entity_id, "no Wikipedia data yet (run update, or check the title)")

    # 2. Gaps in pageview days
    for entity_id, missing in con.execute("""
        SELECT entity_id, datediff('day', min(day), max(day)) + 1 - count(*) AS missing
        FROM raw_pageviews WHERE entity_id IN (SELECT entity_id FROM entities)
        GROUP BY entity_id HAVING missing > 0
    """).fetchall():
        flag("warn", "missing_days", entity_id, f"{missing} day(s) missing in pageviews")

    # 3. Stale data
    last = con.execute("SELECT max(day) FROM raw_pageviews").fetchone()[0]
    if last is not None and (datetime.now(UTC).date() - last).days > 3:
        flag("info", "stale", None, f"latest pageview day is {last}; run update")

    tables = {r[0] for r in con.execute("SELECT table_name FROM information_schema.tables").fetchall()}
    if "baseline_daily" in tables:
        base = con.execute("SELECT entity_id, day, views, articles, lift FROM baseline_daily ORDER BY entity_id, day").df()
        base["day"] = pd.to_datetime(base["day"])
        for entity_id, g in base.groupby("entity_id"):
            g = g.set_index("day")
            # 4. Curiosity spikes with no coverage within two days: news elsewhere, or bot traffic
            nearby = g["articles"].rolling(5, center=True, min_periods=1).sum()
            spikes = g[(g["lift"] >= q["unexplained_spike_lift"]) & (nearby == 0)]
            for day, r in spikes.iterrows():
                flag("info", "unexplained_spike", entity_id,
                     f"{day.date()}: {r['lift']:.1f}x baseline with no Guardian coverage nearby")
            # 5. Sudden change in coverage volume: possible re-tagging by the Guardian
            if len(g) >= 120:
                recent = g["articles"].iloc[-28:].mean()
                earlier = g["articles"].iloc[-118:-28].mean()
                if g["articles"].iloc[-118:-28].sum() >= 10 and earlier > 0:
                    ratio = recent / earlier
                    if ratio >= q["volume_shift_ratio"] or ratio <= 1 / q["volume_shift_ratio"]:
                        flag("warn", "volume_shift", entity_id,
                             f"coverage rate {ratio:.1f}x the previous 90 days (re-tagged? big story?)")

    # 6. Unresolved fetch errors: failed and not fetched successfully since (same rule as `status`)
    for source, entity_id, message in con.execute("""
        SELECT source, entity_id, arg_max(message, run_at) FROM ingest_log l
        WHERE status = 'error'
          AND run_at > coalesce((SELECT max(run_at) FROM ingest_log o
                                 WHERE o.status = 'ok' AND o.source = l.source AND o.entity_id = l.entity_id),
                                TIMESTAMP '1970-01-01')
        GROUP BY source, entity_id
    """).fetchall():
        flag("error", "ingest_error", entity_id, f"{source}: {message}")

    frame = pd.DataFrame(flags, columns=["level", "check_name", "entity_id", "detail"])
    con.register("_flags", frame)
    con.execute("CREATE OR REPLACE TABLE quality_flags AS SELECT now() AS checked_at, * FROM _flags")
    con.unregister("_flags")
    return frame


def print_report(frame: pd.DataFrame, max_per_check: int = 5) -> None:
    if frame.empty:
        print("Quality: no issues found.")
        return
    print("Quality report:")
    for (level, check), g in frame.groupby(["level", "check_name"], sort=False):
        print(f"  [{level}] {check}: {len(g)}")
        for _, r in g.head(max_per_check).iterrows():
            who = f"{r['entity_id']}: " if isinstance(r["entity_id"], str) else ""
            print(f"      {who}{r['detail']}")
        if len(g) > max_per_check:
            print(f"      ... {len(g) - max_per_check} more (see quality_flags table)")
