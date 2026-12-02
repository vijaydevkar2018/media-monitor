"""Media monitor command line.

    python run.py              collect, analyse and export (the full pipeline)
    python run.py collect      fetch new stories only
    python run.py analyze      classify and write scripts for waiting stories
    python run.py export       write the Excel workbook
    python run.py status       show counts per status
    python run.py daily        scheduled job: deliver 10 scripts to the Google Sheet
                               (--slot 14:00 picks the run time, default: the latest)
    python run.py sheet-test   check the Google Sheet connection
    python run.py topic "..."  10 scripts on a trending topic, saved to the Google Sheet
"""
from __future__ import annotations

import argparse
import sys

from monitor.config import DB_PATH, OUTPUT_DIR, load_config
from monitor.export import export_excel
from monitor.pipeline import analyze_pending, collect_all
from monitor.providers.base import AuthError
from monitor.store import Store


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Marathi text in the Windows console
    parser = argparse.ArgumentParser(description="Media monitoring pipeline")
    parser.add_argument("command", nargs="?", default="all",
                        choices=["all", "collect", "analyze", "export", "status",
                                 "daily", "sheet-test", "topic"])
    parser.add_argument("topic", nargs="?", help="topic: the trending topic")
    parser.add_argument("--force", action="store_true",
                        help="daily: run again even if today's scripts were delivered")
    parser.add_argument("--slot", help="daily: run time to deliver, for example 09:00")
    parser.add_argument("--limit", type=int, help="max stories to analyse this run")
    parser.add_argument("--source", help="analyse only stories from this source id, "
                        "for example lokmat, abp_majha or tv9_marathi")
    parser.add_argument("--days", type=int, default=7, help="export stories from the last N days")
    parser.add_argument("--all-stories", action="store_true",
                        help="export also stories that were not analysed or not relevant")
    args = parser.parse_args()

    cfg = load_config()
    store = Store(DB_PATH)

    if args.command == "daily":
        from monitor.daily import run_daily
        status = run_daily(cfg, store, OUTPUT_DIR, force=args.force, slot=args.slot)
        return 0 if status in ("ok", "short", "skipped") else 1

    if args.command == "topic":
        from monitor.gsheet import SheetWriter
        from monitor.topic import generate_topic_scripts, topic_rows
        if not args.topic:
            print('Give the topic, for example: run.py topic "Delimitation bill"')
            return 1
        try:
            run = generate_topic_scripts(cfg, store, args.topic)
        except AuthError as exc:
            print(exc)
            return 1
        for s in run.scripts:
            print(f"\n#{s['position']} {s['type']} ({s['word_count']} words) - {s['angle']}")
            print(f"Thumbnail: {s['thumbnail_title']}\n{s['text']}\nSources: {s['sources']}")
        for n in run.notes:
            print(f"Note: {n}")
        if run.scripts and cfg.settings.get("google_sheet", {}).get("enabled"):
            try:
                SheetWriter(cfg.settings["google_sheet"]).add_topic_scripts(topic_rows(run))
                print("Saved to the 'Topic Scripts' tab.")
            except Exception as exc:
                print(f"Not saved to the Google Sheet: {exc}")
        return 0 if run.scripts else 1

    if args.command == "sheet-test":
        from monitor.gsheet import SCRIPT_HEADERS, SheetWriter
        sheet_cfg = cfg.settings["google_sheet"]
        try:
            writer = SheetWriter(sheet_cfg)
            # Creates the tab with its header row if it does not exist yet.
            writer._tab(sheet_cfg.get("scripts_tab", "Daily Scripts"), SCRIPT_HEADERS)
        except Exception as exc:
            print(f"Not connected: {exc}")
            return 1
        print(f"Connected to '{writer.book.title}': {writer.url}")
        return 0

    if args.command in ("all", "collect"):
        print("== Collecting")
        collect_all(cfg, store)

    if args.command in ("all", "analyze"):
        provider = cfg.settings["ai"].get("provider", "gemini")
        print(f"== Analysing (AI provider: {provider})")
        try:
            analyze_pending(cfg, store, args.limit, source_id=args.source)
        except AuthError as exc:
            print(f"{exc} Classification and script writing were skipped.")
            if args.command == "analyze":
                return 1

    if args.command in ("all", "export"):
        path = export_excel(cfg, store, OUTPUT_DIR, days=args.days,
                            include_unanalysed=args.all_stories)
        print(f"== Exported {path}")

    if args.command == "status":
        for row in store.query(
            "SELECT source_name, ai_status, COUNT(*) n FROM stories "
            "GROUP BY source_name, ai_status ORDER BY source_name, ai_status"
        ):
            print(f"{row['source_name']:35} {row['ai_status']:13} {row['n']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
