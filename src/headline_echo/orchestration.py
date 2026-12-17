"""Dagster orchestration: the same pipeline as `headline-echo weekly`, as dependent assets.

    topics ─┬─► wikipedia_pageviews ─┐
            └─► guardian_articles ───┴─► daily_joined ─► metric_tables ─► quality_report

Each asset is a thin wrapper around the functions the CLI already uses, so the CLI and Dagster
run exactly the same code. Open the web view with `uv run headline-echo dagster`.

DuckDB allows one writer at a time, so every job runs its steps one after another
(in-process executor), and each step opens and closes its own connection.
Do not run the CLI and Dagster against the same database at the same time.
"""

from datetime import datetime

import dagster as dg

from headline_echo import discover, ingest, metrics, quality, storage, transform
from headline_echo.config import load_entities, load_settings

GROUP = "headline_echo"


class PipelineSettings(dg.ConfigurableResource):
    """Loads config/default.toml, config/local.toml and .env, like the CLI.

    `database` overrides the database path (used by the tests); empty = the configured one."""

    database: str = ""

    def load(self) -> dict:
        settings = load_settings()
        if self.database:
            settings["storage"]["database"] = self.database
        return settings


def _errors_since(con, source: str, started: datetime) -> int:
    return con.execute(
        "SELECT count(*) FROM ingest_log WHERE source = ? AND status = 'error' AND run_at >= ?",
        [source, started],
    ).fetchone()[0]


@dg.asset(group_name=GROUP, description="Topic list: adds Guardian topics that are taking off "
          "(rules in [discover], config/default.toml). A failure here never blocks the update.")
def topics(context: dg.AssetExecutionContext, pipeline: PipelineSettings) -> dg.MaterializeResult:
    settings = pipeline.load()
    added, note = 0, ""
    try:
        report = discover.run(settings)
        added = len(report.get("added", []))
    except Exception as exc:  # discovery must never block the regular update (same rule as the CLI)
        note = f"Discovery skipped: {exc}"
        context.log.warning(note)
    entities = load_entities(settings)
    with storage.connect(settings) as con:
        storage.init_schema(con)
        storage.sync_entities(con, entities)
    return dg.MaterializeResult(metadata={"topics": len(entities), "added_this_run": added,
                                          "note": note or "ok"})


def _ingest(context: dg.AssetExecutionContext, pipeline: PipelineSettings, source: str, table: str, day_column: str) -> dg.MaterializeResult:
    settings = pipeline.load()
    entities = load_entities(settings)
    with storage.connect(settings) as con:
        storage.init_schema(con)
        storage.sync_entities(con, entities)
        started = con.execute("SELECT now()::TIMESTAMP").fetchone()[0]
        ingest.run(con, settings, [source])
        rows, latest = con.execute(f"SELECT count(*), max({day_column}) FROM {table}").fetchone()
        errors = _errors_since(con, source, started)
    if errors:
        context.log.warning(f"{errors} topic(s) failed for {source}; see the quality report or `headline-echo status`.")
    return dg.MaterializeResult(metadata={"rows_total": rows, "latest_day": str(latest), "errors_this_run": errors})


@dg.asset(group_name=GROUP, deps=[topics], description="Daily English Wikipedia views per topic "
          "(Wikimedia Pageviews API), fetched incrementally from each topic's watermark.")
def wikipedia_pageviews(context: dg.AssetExecutionContext, pipeline: PipelineSettings) -> dg.MaterializeResult:
    return _ingest(context, pipeline, "wikipedia", "raw_pageviews", "day")


@dg.asset(group_name=GROUP, deps=[topics], description="Guardian article metadata per topic tag "
          "(Guardian Open Platform), fetched incrementally. Needs GUARDIAN_API_KEY in .env.")
def guardian_articles(context: dg.AssetExecutionContext, pipeline: PipelineSettings) -> dg.MaterializeResult:
    return _ingest(context, pipeline, "guardian", "raw_guardian", "CAST(published_at AS DATE)")


@dg.asset(group_name=GROUP, deps=[wikipedia_pageviews, guardian_articles],
          description="Cleaned, joined daily table: views and counted articles per topic and day.")
def daily_joined(pipeline: PipelineSettings) -> dg.MaterializeResult:
    settings = pipeline.load()
    with storage.connect(settings) as con:
        storage.init_schema(con)
        transform.run(con, settings)
        rows, topics_n = con.execute("SELECT count(*), count(DISTINCT entity_id) FROM daily_joined").fetchone()
    return dg.MaterializeResult(metadata={"rows": rows, "topics": topics_n})


@dg.asset(group_name=GROUP, deps=[daily_joined], description="Baselines, bursts of articles, "
          "per-burst metrics, lead/lag and summaries (see docs/method.md).")
def metric_tables(pipeline: PipelineSettings) -> dg.MaterializeResult:
    settings = pipeline.load()
    with storage.connect(settings) as con:
        sizes = metrics.build(con, settings)
    return dg.MaterializeResult(metadata={name: int(n) for name, n in sizes.items()})


@dg.asset(group_name=GROUP, deps=[metric_tables], description="Quality checks: missing days, volume "
          "shifts, spikes without coverage, unresolved ingest errors.")
def quality_report(context: dg.AssetExecutionContext, pipeline: PipelineSettings) -> dg.MaterializeResult:
    settings = pipeline.load()
    with storage.connect(settings) as con:
        flags = quality.run(con, settings)
    counts = flags["level"].value_counts().to_dict() if not flags.empty else {}
    if counts.get("error"):
        context.log.warning(f"{counts['error']} error flag(s); open the dashboard's Method & limits page.")
    lines = [f"- **{r.level}** {r.check_name} · {r.entity_id or 'all'}: {r.detail}" for r in flags.head(20).itertuples()]
    preview = "\n".join(lines) if lines else "No flags."
    return dg.MaterializeResult(metadata={
        "errors": int(counts.get("error", 0)), "warnings": int(counts.get("warn", 0)),
        "info": int(counts.get("info", 0)), "flags": dg.MetadataValue.md(preview)})


ALL = [topics, wikipedia_pageviews, guardian_articles, daily_joined, metric_tables, quality_report]

weekly_job = dg.define_asset_job(
    "weekly_update", selection=dg.AssetSelection.all(),
    description="Same as `headline-echo weekly`: discover topics, fetch both sources, rebuild metrics.",
    executor_def=dg.in_process_executor)

update_job = dg.define_asset_job(
    "update_without_discovery", selection=dg.AssetSelection.all() - dg.AssetSelection.assets(topics),
    description="Same as `headline-echo update`: fetch both sources and rebuild metrics, topic list unchanged.",
    executor_def=dg.in_process_executor)

metrics_job = dg.define_asset_job(
    "rebuild_metrics", selection=dg.AssetSelection.assets(daily_joined, metric_tables, quality_report),
    description="Same as `headline-echo metrics`: rebuild from stored data, no fetching.",
    executor_def=dg.in_process_executor)

weekly_schedule = dg.ScheduleDefinition(
    job=weekly_job, cron_schedule="0 8 * * 1", execution_timezone="Europe/Helsinki",
    default_status=dg.DefaultScheduleStatus.STOPPED,
    description="Mondays 08:00 Helsinki time. Off by default: switch it on in the web view. "
                "Runs only while `headline-echo dagster` is running.")

defs = dg.Definitions(
    assets=ALL,
    jobs=[weekly_job, update_job, metrics_job],
    schedules=[weekly_schedule],
    resources={"pipeline": PipelineSettings()},
    executor=dg.in_process_executor,
)
