"""Discovery rules, entity file handling and untrack - offline, with the APIs replaced by fakes."""

import csv
import shutil
from datetime import date
from pathlib import Path

import pytest

from headline_echo import discover
from headline_echo.config import ROOT, load_settings
from headline_echo.sources import guardian, wikipedia


def item(tags, title="A story", ctype="article"):
    return {"article_id": title, "web_title": title, "published_at": "2026-12-10T09:00:00Z", "section_id": "world",
            "content_type": ctype, "tags": [{"id": t, "type": "keyword", "title": t.split("/")[1].title(), "section": t.split("/")[0]}
                                            for t in tags]}


@pytest.fixture
def project(tmp_path):
    (tmp_path / "config").mkdir()
    shutil.copy(ROOT / "config" / "entities.sample.csv", tmp_path / "config" / "entities.sample.csv")
    settings = load_settings()
    settings["secrets"] = {"guardian_api_key": "k", "wiki_user_agent": "test (t@example.com)"}
    settings["ingest"]["request_delay"] = 0
    return tmp_path, settings


def fake_apis(monkeypatch, items, history_per_4_weeks, wiki):
    monkeypatch.setattr(guardian, "fetch_recent_tagged", lambda *a, **k: items)
    monkeypatch.setattr(guardian, "count_items", lambda c, key, s, e, tag="", query="": history_per_4_weeks.get(tag, 0))
    monkeypatch.setattr(wikipedia, "make_client", lambda ua: None)
    monkeypatch.setattr(wikipedia, "resolve_titles", lambda c, titles: {t: wiki.get(t, {"missing": True}) for t in titles})


def test_rules_add_only_surging_topics_with_a_wikipedia_article(project, monkeypatch):
    root, settings = project
    items = ([item(["world/sudan"])] * 9                      # new and surging -> added
             + [item(["politics/labour"])] * 12               # steady (12/week usual) -> rejected
             + [item(["world/mercury"])] * 6                  # disambiguation -> rejected
             + [item(["world/nowhere"])] * 6                  # no Wikipedia article -> rejected
             + [item(["world/tiny"])] * 3                     # under 5 a week -> ignored
             + [item(["world/sudan"], title="Sudan at a glance")] * 5   # roundups don't count
             + [item(["world/world"])] * 30)                  # section tag -> never
    fake_apis(monkeypatch, items, {"politics/labour": 48, "world/sudan": 2, "world/mercury": 0, "world/nowhere": 0},
              {"Sudan": {"canonical": "Sudan", "missing": False}, "Labour": {"canonical": "Labour", "missing": False},
               "Mercury": {"canonical": "Mercury", "missing": False, "disambiguation": True}})
    report = discover.run(settings, root=root, today=date(2026, 12, 15))
    assert [r["guardian_tag"] for r in report["added"]] == ["world/sudan"]
    added = report["added"][0]
    assert added["category"] == "geopolitics" and added["added_by"].startswith("discover ")
    reasons = {tag: reason for tag, _, _, reason in report["rejected"]}
    assert "steady" in reasons["politics/labour"] and "disambiguation" in reasons["world/mercury"]
    assert "no matching Wikipedia" in reasons["world/nowhere"]
    rows = list(csv.DictReader(open(root / "config" / "entities.csv", encoding="utf-8")))
    assert rows[-1]["entity_id"] == "sudan" and rows[0]["entity_id"] == "artificial_intelligence"


def test_dry_run_changes_nothing_and_cap_is_respected(project, monkeypatch):
    root, settings = project
    settings["discover"]["max_new_per_run"] = 2
    tags = [f"world/topic{i}" for i in range(4)]
    items = [item([t]) for t in tags for _ in range(6)]
    fake_apis(monkeypatch, items, {}, {t.split("/")[1].title(): {"canonical": t, "missing": False} for t in tags})
    report = discover.run(settings, dry_run=True, root=root, today=date(2026, 12, 15))
    assert len(report["added"]) == 2
    assert any("cap" in r[3] for r in report["rejected"])
    assert not (root / "config" / "entities.csv").exists()


def test_untrack_removes_row_and_blocks_rediscovery(project, monkeypatch):
    root, settings = project
    items = [item(["world/sudan"])] * 9
    fake_apis(monkeypatch, items, {}, {"Sudan": {"canonical": "Sudan", "missing": False}})
    discover.run(settings, root=root, today=date(2026, 12, 15))
    assert discover.untrack(settings, "sudan", root=root) == "world/sudan"
    assert "world/sudan" in (root / discover.IGNORE_FILE).read_text()
    again = discover.run(settings, root=root, today=date(2026, 12, 22))
    assert again["added"] == []
    assert all(r["entity_id"] != "sudan" for r in csv.DictReader(open(root / "config" / "entities.csv", encoding="utf-8")))


def test_existing_quoted_queries_survive_rewrite(project, monkeypatch):
    root, settings = project
    fake_apis(monkeypatch, [item(["world/sudan"])] * 9, {}, {"Sudan": {"canonical": "Sudan", "missing": False}})
    discover.run(settings, root=root, today=date(2026, 12, 15))
    original = list(csv.DictReader(open(root / "config" / "entities.sample.csv", encoding="utf-8")))
    rewritten = list(csv.DictReader(open(root / "config" / "entities.csv", encoding="utf-8")))
    assert [r["guardian_query"] for r in rewritten[: len(original)]] == [r["guardian_query"] for r in original]


def test_tagged_results_parse(tmp_path):
    payload = {"response": {"pages": 1, "results": [{"id": "a", "webTitle": "T", "type": "article", "sectionId": "world",
               "webPublicationDate": "2026-12-10T09:00:00Z",
               "tags": [{"id": "world/sudan", "type": "keyword", "webTitle": "Sudan", "sectionId": "world"}]}]}}
    [parsed] = guardian.parse_tagged(payload)
    assert parsed["tags"][0] == {"id": "world/sudan", "type": "keyword", "title": "Sudan", "section": "world"}
