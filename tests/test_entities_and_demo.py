"""Entity checks (offline parts) and the demo database."""

import json
from pathlib import Path

import duckdb

from headline_echo import demo
from headline_echo.config import Entity
from headline_echo.sources import wikipedia

FIXTURES = Path(__file__).parent / "fixtures"


def test_title_resolution_follows_normalisation_and_redirects():
    payload = json.loads((FIXTURES / "wiki_titles.json").read_text(encoding="utf-8"))
    mapping = wikipedia.parse_title_resolution(payload)
    assert mapping["AI"]["canonical"] == "Artificial intelligence"
    assert mapping["climate_change"]["canonical"] == "Climate change"
    assert mapping["Nonexistent page xyz"]["missing"]
    assert not mapping["NATO"]["missing"]
    assert mapping["Mercury"]["disambiguation"] and not mapping["NATO"]["disambiguation"]


def test_entity_label_falls_back_to_title():
    assert Entity("x", "Climate_change", "", "").label == "Climate change"
    assert Entity("x", "NATO", "", "", display_name="Nato").label == "Nato"


def test_demo_database_builds_with_all_tables(tmp_path):
    path = tmp_path / "demo.duckdb"
    assert demo.build_demo_db(path, source="synthetic") == "synthetic"
    con = duckdb.connect(str(path), read_only=True)
    for table in ("event_metrics", "event_aligned", "lag_correlation", "entity_summary", "category_summary", "quality_flags"):
        assert con.execute(f"SELECT count(*) FROM {table}").fetchone()[0] > 0, table
    assert con.execute("SELECT count(DISTINCT category) FROM entities").fetchone()[0] == len(demo.SYNTHETIC_CATEGORIES)


def test_snapshot_round_trip_has_no_content(tmp_path, monkeypatch):
    src = tmp_path / "src.duckdb"
    demo.build_demo_db(src, source="synthetic")
    snap = tmp_path / "snapshot"
    with duckdb.connect(str(src)) as con:
        n_entities, n_rows = demo.export_snapshot(con, snap)
    assert n_entities == 21 and n_rows > 0
    monkeypatch.setattr(demo, "SNAPSHOT_DIR", snap)
    entities, pageviews, articles = demo.snapshot_frames(snap)
    assert articles["web_title"].isna().all()  # counts only, no headlines
    out = tmp_path / "from_snapshot.duckdb"
    assert demo.build_demo_db(out, source="snapshot") == "snapshot"
