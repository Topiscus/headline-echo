"""Layered configuration: config/default.toml -> config/local.toml -> environment (.env)."""

from __future__ import annotations

import csv
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]


def _merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load_settings(root: Path = ROOT) -> dict:
    load_dotenv(root / ".env")
    with open(root / "config" / "default.toml", "rb") as f:
        settings = tomllib.load(f)
    local = root / "config" / "local.toml"
    if local.exists():
        with open(local, "rb") as f:
            settings = _merge(settings, tomllib.load(f))
    settings["secrets"] = {
        "guardian_api_key": os.getenv("GUARDIAN_API_KEY", ""),
        "wiki_user_agent": os.getenv("WIKI_USER_AGENT", ""),
    }
    return settings


@dataclass(frozen=True)
class Entity:
    entity_id: str
    wiki_title: str
    guardian_query: str
    guardian_tag: str = ""      # preferred: editor-assigned topic tag, e.g. from `headline-echo tags`
    wikidata_id: str = ""
    category: str = "uncategorised"
    display_name: str = ""

    @property
    def label(self) -> str:
        return self.display_name or self.wiki_title.replace("_", " ")


def load_entities(settings: dict, root: Path = ROOT) -> list[Entity]:
    """Private curated list if present, otherwise the public sample."""
    path = root / settings["entities"]["path"]
    if not path.exists():
        path = root / settings["entities"]["sample_path"]
    with open(path, newline="", encoding="utf-8") as f:
        return [
            Entity(
                entity_id=row["entity_id"].strip(),
                wiki_title=row["wiki_title"].strip(),
                guardian_query=(row.get("guardian_query") or "").strip(),
                guardian_tag=(row.get("guardian_tag") or "").strip(),
                wikidata_id=(row.get("wikidata_id") or "").strip(),
                category=(row.get("category") or "").strip() or "uncategorised",
                display_name=(row.get("display_name") or "").strip(),
            )
            for row in csv.DictReader(f)
            if row.get("entity_id")
        ]
