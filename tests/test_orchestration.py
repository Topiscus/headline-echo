"""Dagster orchestration: the asset graph, the jobs, and a full offline run on synthetic data."""

import duckdb
import pytest

dg = pytest.importorskip("dagster")

from headline_echo import demo, orchestration  # noqa: E402
from headline_echo.config import Entity  # noqa: E402


def _deps(key: str) -> set[str]:
    graph = orchestration.defs.resolve_asset_graph()
    return {k.to_user_string() for k in graph.get(dg.AssetKey(key)).parent_keys}


def test_definitions_load_and_graph_matches_the_pipeline():
    dg.Definitions.validate_loadable(orchestration.defs)
    assert _deps("topics") == set()
    assert _deps("wikipedia_pageviews") == {"topics"}
    assert _deps("guardian_articles") == {"topics"}
    assert _deps("daily_joined") == {"wikipedia_pageviews", "guardian_articles"}
    assert _deps("metric_tables") == {"daily_joined"}
    assert _deps("quality_report") == {"metric_tables"}


def test_jobs_and_schedule():
    jobs = {j.name for j in orchestration.defs.jobs}
    assert {"weekly_update", "update_without_discovery", "rebuild_metrics"} <= jobs
    schedule = orchestration.weekly_schedule
    assert schedule.cron_schedule == "0 8 * * 1" and schedule.execution_timezone == "Europe/Helsinki"
    assert schedule.default_status == dg.DefaultScheduleStatus.STOPPED


@pytest.fixture
def offline(monkeypatch):
    """Replace the network steps with synthetic data; everything else runs for real."""
    entities_df, pageviews, articles = demo.synthetic_frames(days=120, entities_per_category=1)
    entities = [Entity(r.entity_id, r.wiki_title, getattr(r, "guardian_query", "") or "", getattr(r, "guardian_tag", "") or "",
                       category=r.category, display_name=r.display_name) for r in entities_df.itertuples()]

    def fake_wikipedia(con, settings, ents):
        con.register("p", pageviews)
        con.execute("INSERT OR REPLACE INTO raw_pageviews (entity_id, wiki_title, day, views) "
                    "SELECT entity_id, wiki_title, day, views FROM p")

    def fake_guardian(con, settings, ents):
        con.register("a", articles)
        con.execute("INSERT OR REPLACE INTO raw_guardian (article_id, entity_id, web_title, published_at, content_type, matched_by) "
                    "SELECT article_id, entity_id, web_title, published_at, content_type, 'test' FROM a")

    def failing_discovery(settings, **kwargs):
        raise RuntimeError("no API key in tests")

    monkeypatch.setattr(orchestration, "load_entities", lambda settings: entities)
    monkeypatch.setattr(orchestration.ingest, "load_entities", lambda settings: entities)
    monkeypatch.setattr(orchestration.ingest, "ingest_wikipedia", fake_wikipedia)
    monkeypatch.setattr(orchestration.ingest, "ingest_guardian", fake_guardian)
    monkeypatch.setattr(orchestration.discover, "run", failing_discovery)
    return entities


def test_weekly_pipeline_runs_end_to_end_and_discovery_failure_does_not_block(offline, tmp_path):
    db = tmp_path / "pipeline.duckdb"
    result = dg.materialize(orchestration.ALL, resources={"pipeline": orchestration.PipelineSettings(database=str(db))})
    assert result.success
    done = {e.asset_key.to_user_string() for e in result.get_asset_materialization_events()}
    assert done == {a.key.to_user_string() for a in orchestration.ALL}
    topics_meta = result.asset_materializations_for_node("topics")[0].metadata
    assert "Discovery skipped" in topics_meta["note"].value
    with duckdb.connect(str(db), read_only=True) as con:
        assert con.execute("SELECT count(*) FROM daily_joined").fetchone()[0] > 0
        assert con.execute("SELECT count(*) FROM event_metrics").fetchone()[0] > 0
        assert con.execute("SELECT count(*) FROM quality_flags").fetchone()[0] >= 0


def test_rebuild_metrics_job_needs_no_fetching(offline, tmp_path):
    db = tmp_path / "pipeline.duckdb"
    resources = {"pipeline": orchestration.PipelineSettings(database=str(db))}
    assert dg.materialize(orchestration.ALL, resources=resources).success
    rebuild = [orchestration.daily_joined, orchestration.metric_tables, orchestration.quality_report]
    result = dg.materialize(rebuild, resources=resources)
    assert result.success
    assert {e.asset_key.to_user_string() for e in result.get_asset_materialization_events()} == {
        "daily_joined", "metric_tables", "quality_report"}
