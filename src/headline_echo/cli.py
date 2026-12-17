"""Command-line entry point.

Pipeline
    uv run headline-echo init              create the database and schema
    uv run headline-echo update            ingest both sources, rebuild metrics, print quality report
    uv run headline-echo metrics           rebuild metrics + quality report without fetching
    uv run headline-echo status            show watermarks and recent errors

Weekly routine
    uv run headline-echo weekly            discover new topics, then update everything

Entities
    uv run headline-echo discover          add Guardian topics that are taking off (rules: [discover] in config)
    uv run headline-echo discover --dry-run   show what would be added, change nothing
    uv run headline-echo untrack <id>      stop tracking a topic and never re-add it
    uv run headline-echo check-entities    validate titles and tags, suggest missing tags
    uv run headline-echo tags nato         look up Guardian tag IDs
    uv run headline-echo reset guardian    delete a source's data so it backfills again

Orchestration (optional: uv sync --extra orchestrate)
    uv run headline-echo dagster           open the Dagster web view: pipeline graph, runs, weekly schedule

Dashboard
    uv run headline-echo ui                open the dashboard on your real data
    uv run headline-echo demo              open the dashboard on demo data (no keys needed)
    uv run headline-echo export-snapshot   save counts-only demo data from your real data
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from headline_echo import demo, discover, entities_check, ingest, metrics, quality, storage, transform
from headline_echo.config import ROOT, load_entities, load_settings
from headline_echo.sources import guardian

UI_APP = Path(__file__).parent / "ui" / "app.py"


def rebuild(con, settings) -> None:
    storage.sync_entities(con, load_entities(settings))
    transform.run(con, settings)
    sizes = metrics.build(con, settings)
    print(f"Metrics rebuilt: {sizes['event_metrics']} events across {sizes['entity_summary']} entities.")
    quality.print_report(quality.run(con, settings))


def cmd_init(con, settings) -> None:
    storage.init_schema(con)
    storage.sync_entities(con, load_entities(settings))
    transform.run(con, settings)
    print("Database initialised.")


def cmd_update(con, settings, sources) -> None:
    storage.init_schema(con)
    ingest.run(con, settings, sources)
    rebuild(con, settings)
    print("Update complete.")


def cmd_status(con, settings) -> None:
    storage.init_schema(con)
    done = con.execute("""
        SELECT source, entity_id, max(period_end) AS ingested_up_to, CAST(sum(row_count) AS BIGINT) AS total_rows
        FROM ingest_log WHERE status = 'ok'
        GROUP BY ALL ORDER BY source, entity_id
    """).df()
    print("No successful runs yet." if done.empty else done.to_string(index=False))
    errors = con.execute("""
        SELECT run_at, source, entity_id, message FROM ingest_log l
        WHERE status = 'error'
          AND run_at > coalesce((SELECT max(run_at) FROM ingest_log o
                                 WHERE o.status = 'ok' AND o.source = l.source AND o.entity_id = l.entity_id),
                                TIMESTAMP '1970-01-01')
        ORDER BY run_at DESC LIMIT 10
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


def launch_ui(db_path: Path, label: str) -> None:
    if not db_path.exists():
        raise RuntimeError(f"No database at {db_path}. Run `headline-echo update` (or `headline-echo demo`).")
    env = {**os.environ, "HEADLINE_ECHO_DB": str(db_path), "HEADLINE_ECHO_LABEL": label}
    print(f"Opening dashboard on {db_path.name} (Ctrl+C to stop)...")
    try:
        subprocess.run([sys.executable, "-m", "streamlit", "run", str(UI_APP)], env=env, check=False)
    except KeyboardInterrupt:
        pass


def launch_dagster() -> None:
    """Start the Dagster web view on the pipeline in headline_echo.orchestration.

    DAGSTER_HOME points at .dagster/ in the project (gitignored), so run history and the
    schedule's on/off state survive restarts."""
    try:
        import dagster  # noqa: F401
    except ImportError:
        raise RuntimeError("Dagster is not installed. Run `uv sync --extra orchestrate` first.") from None
    home = ROOT / ".dagster"
    home.mkdir(exist_ok=True)
    instance_config = home / "dagster.yaml"
    if not instance_config.exists():  # no usage statistics sent to Dagster, matching .streamlit/config.toml
        instance_config.write_text("telemetry:\n  enabled: false\n", encoding="utf-8")
    env = {**os.environ, "DAGSTER_HOME": str(home)}
    print("Opening Dagster at http://localhost:3000 (Ctrl+C to stop)...")
    try:
        subprocess.run([sys.executable, "-m", "dagster", "dev", "-m", "headline_echo.orchestration"],
                       env=env, cwd=ROOT, check=False)
    except KeyboardInterrupt:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(prog="headline-echo")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init")
    update = sub.add_parser("update")
    update.add_argument("--source", choices=["wikipedia", "guardian"], action="append",
                        help="limit to one source (repeatable); default: both")
    sub.add_parser("metrics", help="rebuild metrics and quality report from stored data")
    sub.add_parser("status")
    sub.add_parser("check-entities", help="validate Wikipedia titles and Guardian tags")
    disc = sub.add_parser("discover", help="add Guardian topics that are taking off")
    disc.add_argument("--dry-run", action="store_true", help="show what would be added, change nothing")
    untrack = sub.add_parser("untrack", help="stop tracking a topic and keep discovery from re-adding it")
    untrack.add_argument("entity_id")
    weekly = sub.add_parser("weekly", help="discover new topics, then update everything")
    weekly.add_argument("--no-discover", action="store_true", help="only update existing topics")
    tags = sub.add_parser("tags", help="search Guardian tag IDs")
    tags.add_argument("text", nargs="+")
    reset = sub.add_parser("reset", help="delete one source's data and watermarks")
    reset.add_argument("source", choices=["wikipedia", "guardian"])
    sub.add_parser("ui", help="open the dashboard on your real data")
    sub.add_parser("dagster", help="open the Dagster web view (needs: uv sync --extra orchestrate)")
    demo_p = sub.add_parser("demo", help="open the dashboard on demo data")
    demo_p.add_argument("--synthetic", action="store_true", help="use synthetic data even if a snapshot exists")
    demo_p.add_argument("--no-ui", action="store_true", help="only build the demo database")
    sub.add_parser("export-snapshot", help="write counts-only demo data to demo_data/snapshot/")
    args = parser.parse_args()

    settings = load_settings()
    try:
        if args.command == "tags":  # commands that need no database
            cmd_tags(settings, " ".join(args.text))
            return
        if args.command == "discover":
            discover.print_report(discover.run(settings, dry_run=args.dry_run))
            return
        if args.command == "untrack":
            tag = discover.untrack(settings, args.entity_id)
            print(f"Stopped tracking {args.entity_id}." + (f" Tag {tag} added to {discover.IGNORE_FILE}." if tag else ""))
            print("Run `headline-echo metrics` to remove it from the dashboard. Its stored data is kept.")
            return
        if args.command == "check-entities":
            issues = entities_check.print_report(entities_check.check(settings))
            raise SystemExit(1 if issues else 0)
        if args.command == "demo":
            source = demo.build_demo_db(source="synthetic" if args.synthetic else "auto", settings=settings)
            print(f"Demo database built from {source} data.")
            if not args.no_ui:
                launch_ui(demo.DEMO_DB, f"Demo ({source} data)")
            return
        if args.command == "dagster":
            launch_dagster()
            return
        if args.command == "ui":
            launch_ui(ROOT / settings["storage"]["database"], "Your data")
            return

        with storage.connect(settings) as con:
            if args.command == "init":
                cmd_init(con, settings)
            elif args.command == "update":
                cmd_update(con, settings, args.source or ["wikipedia", "guardian"])
            elif args.command == "weekly":
                if not args.no_discover:
                    print("== Discovering new topics ==")
                    try:
                        discover.print_report(discover.run(settings))
                    except Exception as exc:  # discovery must never block the regular update
                        print(f"Discovery skipped: {exc}")
                print("\n== Updating all topics ==")
                cmd_update(con, settings, ["wikipedia", "guardian"])
            elif args.command == "metrics":
                storage.init_schema(con)
                rebuild(con, settings)
            elif args.command == "status":
                cmd_status(con, settings)
            elif args.command == "reset":
                cmd_reset(con, args.source)
            elif args.command == "export-snapshot":
                n_entities, n_rows = demo.export_snapshot(con)
                print(f"Wrote {n_entities} entities and {n_rows} daily rows to {demo.SNAPSHOT_DIR.relative_to(ROOT)}/")
                print("Counts only: no headlines or URLs. Safe to commit for the public demo.")
    except RuntimeError as exc:  # configuration problems: short message, no traceback
        raise SystemExit(f"Error: {exc}") from None


if __name__ == "__main__":
    main()
