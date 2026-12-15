"""Smoke tests: every dashboard page renders without exceptions on the synthetic demo database."""

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from headline_echo import demo  # noqa: E402

PAGES = ["coverage_vs_curiosity", "tags_and_articles", "events_page", "method"]


@pytest.fixture(scope="module")
def demo_db(tmp_path_factory):
    path = tmp_path_factory.mktemp("ui") / "demo.duckdb"
    demo.build_demo_db(path, source="synthetic")
    return path


def _render(page_name: str) -> None:
    from headline_echo.ui import pages

    getattr(pages, page_name)()


@pytest.mark.parametrize("page", PAGES)
def test_page_renders(page, demo_db, monkeypatch):
    monkeypatch.setenv("HEADLINE_ECHO_DB", str(demo_db))
    at = AppTest.from_function(_render, args=(page,), default_timeout=30)
    at.run()
    assert not at.exception, at.exception


def test_page_explains_missing_database(tmp_path, monkeypatch):
    monkeypatch.setenv("HEADLINE_ECHO_DB", str(tmp_path / "nothing.duckdb"))
    at = AppTest.from_function(_render, args=("coverage_vs_curiosity",), default_timeout=30)
    at.run()
    assert not at.exception
    assert any("No database found" in e.value for e in at.error)
