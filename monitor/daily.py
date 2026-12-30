"""The scheduled job: collect news, write scripts until there are enough, pick exactly
the configured number and deliver them to the Google Sheet and an Excel file.

It runs several times a day (daily: run_times in settings.yaml, India time), started
by GitHub Actions (.github/workflows/daily.yml). Each run time is a "slot": a slot is
delivered once, and a script is never delivered twice."""
from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from openpyxl import Workbook

from .ai import PROMPT_VERSION
from .export import IST, _ist, _write_sheet
from .filters import story_priority
from .gsheet import SCRIPT_HEADERS, SheetError, SheetWriter
from .pipeline import collect_all
from .providers.base import AuthError
from .store import Store

# Types already picked count against a candidate, so the day's scripts spread
# across the six types instead of all being the same type.
VARIETY_PENALTY = 0.15
# Scripts outside the word limits are used only when nothing better is left.
LENGTH_PENALTY = 0.5


def current_slot(times: list[str], now: datetime | None = None) -> tuple[str, str]:
    """The run this moment belongs to: the latest run time that has passed today
    (India time), or the last run time of yesterday before the first one.
    A late start (GitHub can be 5 to 30 minutes late) still counts as its run time."""
    now = (now or datetime.now(timezone.utc)).astimezone(IST)
    slots = sorted(times)
    passed = [t for t in slots if t <= now.strftime("%H:%M")]
    if passed:
        return now.date().isoformat(), passed[-1]
    return (now.date() - timedelta(days=1)).isoformat(), slots[-1]


@dataclass
class Candidate:
    row: dict

    @property
    def group(self):
        return self.row["story_group_id"] or self.row["story_id"]

    @property
    def score(self) -> float:
        penalty = LENGTH_PENALTY if self.row["status"] == "length_warning" else 0.0
        return float(self.row["confidence"] or 0) - penalty


def candidate_scripts(store: Store, cutoff_iso: str, one_per_story: bool) -> list[Candidate]:
    """Scripts not yet delivered, from fresh, relevant, analysed stories."""
    sent_groups = "" if not one_per_story else """
        AND COALESCE(s.story_group_id, s.id) NOT IN (
            SELECT COALESCE(s2.story_group_id, s2.id) FROM scripts sc2
            JOIN stories s2 ON s2.id = sc2.story_id WHERE sc2.sent_date IS NOT NULL)"""
    rows = store.query(
        f"""SELECT sc.id AS script_id, sc.story_id, sc.category_key, sc.thumbnail_title,
                   sc.text, sc.visual_notes, sc.word_count, sc.est_duration_sec, sc.status,
                   s.headline, s.source_name, s.url, s.published_at, s.story_group_id,
                   a.stance, a.summary, a.needs_fact_check, a.risk_flags,
                   c.confidence, c.rationale, c.evidence_quote
            FROM scripts sc
            JOIN stories s ON s.id = sc.story_id
            JOIN analyses a ON a.story_id = s.id
            LEFT JOIN story_categories c
                   ON c.story_id = sc.story_id AND c.category_key = sc.category_key
            WHERE sc.status != 'superseded' AND sc.sent_date IS NULL
              AND s.ai_status = 'done' AND a.relevant = 1
              AND a.script_skipped_reason IS NULL AND a.prompt_version = ?
              AND COALESCE(s.published_at, s.captured_at) >= ? {sent_groups}
            ORDER BY s.published_at DESC""",
        (PROMPT_VERSION, cutoff_iso),
    )
    return [Candidate(dict(r)) for r in rows]


def select_scripts(cands: list[Candidate], need: int, one_per_story: bool,
                   min_per_type: dict | None = None,
                   max_per_type: dict | None = None) -> list[Candidate]:
    """Fills the min_per_type places first, then the rest by confidence and variety.
    max_per_type is never exceeded, even if fewer than `need` scripts are picked."""
    minimum, maximum = min_per_type or {}, max_per_type or {}
    picked: list[Candidate] = []
    used_groups: set = set()
    type_count: Counter = Counter()
    pool = list(cands)
    while len(picked) < need:
        pool = [c for c in pool if type_count[c.row["category_key"]]
                < maximum.get(c.row["category_key"], need)]
        if not pool:
            break
        eligible = [c for c in pool if c.group not in used_groups] if one_per_story else pool
        wanted = [c for c in eligible if type_count[c.row["category_key"]]
                  < minimum.get(c.row["category_key"], 0)]
        # Not enough different stories: allow a second type of one.
        eligible = wanted or eligible or pool
        best = max(eligible, key=lambda c: (
            c.score - VARIETY_PENALTY * type_count[c.row["category_key"]],
            c.row["published_at"] or "",
        ))
        picked.append(best)
        used_groups.add(best.group)
        type_count[best.row["category_key"]] += 1
        pool.remove(best)
    return picked


def _fresh_pending(store: Store, cutoff_iso: str, limit: int, cfg):
    """The next stories to read: highest priority first, newest first within a priority."""
    rows = store.query(
        "SELECT * FROM stories WHERE ai_status IN ('pending', 'error') "
        "AND COALESCE(published_at, captured_at) >= ? "
        "ORDER BY published_at DESC",
        (cutoff_iso,),
    )
    bonus = {s["id"]: int(s.get("priority_points", 0)) for s in cfg.sources}
    rows.sort(key=lambda r: story_priority(r["headline"], cfg.keywords)[0]
              + bonus.get(r["source_id"], 0), reverse=True)
    return rows[:limit]


def _rows(picked: list[Candidate], run_label: str, cat_label: dict) -> list[list]:
    rows = []
    for i, c in enumerate(picked, 1):
        r = c.row
        evidence = f"{r['rationale'] or ''} | \"{r['evidence_quote'] or ''}\"".strip(" |")
        rows.append([
            run_label, i, cat_label.get(r["category_key"], r["category_key"]),
            r["thumbnail_title"] or "", r["text"], r["visual_notes"] or "",
            r["word_count"], r["est_duration_sec"], (r["stance"] or "").capitalize(),
            r["headline"], r["source_name"], r["url"], _ist(r["published_at"]),
            r["summary"] or "", evidence, "Yes" if r["needs_fact_check"] else "No",
            ", ".join(json.loads(r["risk_flags"] or "[]")), r["story_id"], r["script_id"],
            "To review", "", "",
        ])
    return rows


def _save_excel(rows: list[list], out_dir: Path, name: str) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "Daily Scripts"
    widths = {"Voice-over script": 70, "Headline": 45, "Summary": 45, "Evidence": 45,
              "Thumbnail title": 28, "Visual notes": 30, "Source URL": 30}
    columns = [("Scripts", h, widths.get(h, 12)) for h in SCRIPT_HEADERS]
    wrap = {i + 1 for i, h in enumerate(SCRIPT_HEADERS) if h in widths}
    _write_sheet(ws, columns, rows, wrap_cols=wrap,
                 link_cols={SCRIPT_HEADERS.index("Source URL") + 1})
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"scripts_{name}.xlsx"
    if path.exists():  # a forced repeat run keeps the first file
        path = out_dir / f"scripts_{name}_rerun_{datetime.now().strftime('%H%M%S')}.xlsx"
    wb.save(path)
    return path


def run_daily(cfg, store: Store, out_dir: Path, force: bool = False, log=print,
              http_client=None, sheet_client=None, slot: str | None = None,
              now: datetime | None = None) -> str:
    """Runs one scheduled delivery. Returns the final status: ok, short, failed or skipped."""
    d = cfg.settings["daily"]
    need = int(d.get("scripts_per_run", 10))
    one_per_story = bool(d.get("one_script_per_story", True))
    min_per_type = d.get("min_per_type") or {}
    max_per_type = d.get("max_per_type") or {}

    def pick(cands):
        return select_scripts(cands, need, one_per_story, min_per_type, max_per_type)

    run_date, auto_slot = current_slot(d.get("run_times", ["09:00", "14:00", "18:00"]), now)
    slot = slot or auto_slot
    run_label = f"{run_date} {slot}"

    done = store.query(
        "SELECT 1 FROM daily_runs WHERE run_date = ? AND slot = ? "
        "AND status IN ('ok', 'short') AND scripts_sent > 0",
        (run_date, slot),
    )
    if done and not force:
        log(f"The {slot} scripts of {run_date} were already delivered. "
            "Use --force to run again.")
        return "skipped"

    keep = cfg.settings.get("storage", {})
    store.prune(float(keep.get("article_text_days", 7)),
                float(keep.get("unused_story_days", 60)))

    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    run_id = store.conn.execute(
        "INSERT INTO daily_runs (run_date, slot, started_at, status) "
        "VALUES (?, ?, ?, 'running')",
        (run_date, slot, started),
    ).lastrowid
    store.conn.commit()
    notes: list[str] = []
    status, new_stories, analysed, picked, sheet_status, excel_path = "failed", 0, 0, [], "", ""

    try:
        # 1. Collect today's news.
        before = store.query("SELECT COUNT(*) FROM stories")[0][0]
        collect_all(cfg, store, log=log)
        new_stories = store.query("SELECT COUNT(*) FROM stories")[0][0] - before

        # 2. Write scripts, batch by batch, until there are enough fresh candidates.
        cutoff = (datetime.now(timezone.utc)
                  - timedelta(hours=float(d.get("max_story_age_hours", 36)))
                  ).isoformat(timespec="seconds")
        max_stories = int(d.get("max_stories_per_run", 60))
        batch_size = int(d.get("batch_size", 12))
        analyzer = None
        while analysed < max_stories:
            ready = pick(candidate_scripts(store, cutoff, one_per_story))
            distinct = len({c.group for c in ready}) if one_per_story else len(ready)
            batch = _fresh_pending(store, cutoff, min(batch_size, max_stories - analysed), cfg)
            if not batch:
                break
            if distinct >= need:
                heroic = sum(c.row["category_key"] == "heroic" for c in ready)
                if heroic >= min_per_type.get("heroic", 0):
                    break
                # Read on for heroic scripts only while likely heroic stories are waiting.
                batch = [s for s in batch if story_priority(s["headline"], cfg.keywords)[1]]
                if not batch:
                    break
            if analyzer is None:
                from .ai import Analyzer
                analyzer = Analyzer(cfg, store, http_client=http_client)
            for story in batch:
                result = analyzer.analyze(story)
                analysed += 1
                log(f"  [{analysed}] {result:8} {story['headline'][:70]}")

        # 3. Pick exactly `need` scripts.
        cands = candidate_scripts(store, cutoff, one_per_story)
        picked = pick(cands)
        if len(picked) < need:
            notes.append(f"only {len(picked)} fresh scripts available (stories analysed: "
                         f"{analysed}, cap {max_stories})")
        for key, low in min_per_type.items():
            got = sum(c.row["category_key"] == key for c in picked)
            if got < low:
                notes.append(f"{got} of {low} {key} scripts: not enough such news")
        cat_label = {c["key"]: c["column"].replace(" Script", "") for c in cfg.categories}
        rows = _rows(picked, run_label, cat_label)

        # 4. Deliver: Excel backup always, Google Sheet when configured.
        excel_path = str(_save_excel(rows, out_dir, f"{run_date}_{slot.replace(':', '')}"))
        sheet_ok = False
        if cfg.settings.get("google_sheet", {}).get("enabled", False):
            try:
                writer = SheetWriter(cfg.settings["google_sheet"], client=sheet_client)
                writer.add_scripts(rows)
                sheet_ok, sheet_status = True, f"written to {writer.url}"
            except (SheetError, Exception) as exc:  # Excel backup still exists
                sheet_status = f"Google Sheet failed: {exc}"
                notes.append(sheet_status)
        else:
            sheet_status = "Google Sheet disabled"
        if sheet_ok or not cfg.settings.get("google_sheet", {}).get("enabled", False):
            for pos, c in enumerate(picked, 1):
                store.conn.execute(
                    "UPDATE scripts SET sent_date = ?, sent_position = ? WHERE id = ?",
                    (run_label, pos, c.row["script_id"]),
                )
            store.conn.commit()
            # 0 scripts counts as failed, so the next start for this run time tries again.
            status = "ok" if len(picked) == need else "short" if picked else "failed"
        else:
            status = "failed"  # not marked as sent, so the next run delivers them
    except AuthError as exc:  # bad key, no credit or no quota: stop at once
        notes.append(str(exc))
    except Exception as exc:
        notes.append(f"{type(exc).__name__}: {exc}")
        raise
    finally:
        finished = datetime.now(timezone.utc).isoformat(timespec="seconds")
        store.conn.execute(
            "UPDATE daily_runs SET finished_at = ?, status = ?, new_stories = ?, "
            "stories_analysed = ?, scripts_sent = ?, sheet_status = ?, excel_path = ?, "
            "notes = ? WHERE id = ?",
            (finished, status, new_stories, analysed, len(picked), sheet_status,
             excel_path, "; ".join(notes), run_id),
        )
        store.conn.commit()
        if cfg.settings.get("google_sheet", {}).get("enabled", False):
            try:
                SheetWriter(cfg.settings["google_sheet"], client=sheet_client).add_log([
                    run_label, _ist(started), _ist(finished), status, new_stories,
                    analysed, len(picked) if status != "failed" else 0, "; ".join(notes),
                ])
            except Exception:
                pass  # the log in the database and the console output remain

    log(f"Run {run_label}: {status}. {len(picked)} scripts. {sheet_status}")
    if excel_path:
        log(f"Excel copy: {excel_path}")
    for n in notes:
        log(f"Note: {n}")
    return status
