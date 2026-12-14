"""Command-line entry point.

    uv run headline-echo init        create the database and schema
    uv run headline-echo update      ingest both sources, then rebuild views
    uv run headline-echo status      show watermarks and recent errors
    uv run headline-echo tags nato   look up Guardian tag IDs for the entity list
    uv run headline-echo reset guardian   delete a source's data so it backfills again
"""

from __future__ import annotations

import argparse

from headline_echo import ingest, storage, transform
from headline_echo.config import load_entities, load_settings
from headline_echo.sources import guardian


def cmd_init(con, settings) -> None:
    storage.init_schema(con)
    storage.sync_entities(con, load_entities(settings))
    transform.run(con, settings)
    print("Database initialised.")


def cmd_update(con, settings, sources) -> None:
    storage.init_schema(con)
    ingest.run(con, settings, sources)
    transform.run(con, settings)
    print("Update complete.")


def cmd_status(con, settings) -> None:
    storage.init_schema(con)
    done = con.execute("""
        SELECT source, entity_id, max(period_end) AS ingested_up_to, sum(row_count) AS total_rows
        FROM ingest_log WHERE status = 'ok'
        GROUP BY ALL ORDER BY source, entity_id
    """).df()
    print("No successful runs yet." if done.empty else done.to_string(index=False))
    errors = con.execute("""
        SELECT run_at, source, entity_id, message FROM ingest_log
        WHERE status = 'error' ORDER BY run_at DESC LIMIT 10
    """).df()
    if not errors.empty:
        print("\nRecent errors:\n" + errors.to_string(index=False))


def cmd_tags(settings, text: str) -> None:
    tags = guardian.search_tags(guardian.make_client(), settings["secrets"]["guardian_api_key"], text)
    if not tags:
        print("No tags found.")
    for t in tags:
        print(f"{t['id']:<45} {t['type'] or '':<12} {t['title']}  ({t['section'] or '-'})")


def cmd_reset(con, source: str) -> None:
    storage.init_schema(con)
    storage.reset_source(con, source)
    print(f"Deleted {source} data. Run `headline-echo update --source {source}` to backfill.")


def main() -> None:
    parser = argparse.ArgumentParser(prog="headline-echo")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init")
    update = sub.add_parser("update")
    update.add_argument("--source", choices=["wikipedia", "guardian"], action="append",
                        help="limit to one source (repeatable); default: both")
    sub.add_parser("status")
    tags = sub.add_parser("tags", help="search Guardian tag IDs")
    tags.add_argument("text", nargs="+")
    reset = sub.add_parser("reset", help="delete one source's data and watermarks")
    reset.add_argument("source", choices=["wikipedia", "guardian"])
    args = parser.parse_args()

    settings = load_settings()
    try:
        if args.command == "tags":  # needs no database
            cmd_tags(settings, " ".join(args.text))
            return
        with storage.connect(settings) as con:
            if args.command == "init":
                cmd_init(con, settings)
            elif args.command == "update":
                cmd_update(con, settings, args.source or ["wikipedia", "guardian"])
            elif args.command == "status":
                cmd_status(con, settings)
            elif args.command == "reset":
                cmd_reset(con, args.source)
    except RuntimeError as exc:  # configuration problems: short message, no traceback
        raise SystemExit(f"Error: {exc}") from None


if __name__ == "__main__":
    main()
