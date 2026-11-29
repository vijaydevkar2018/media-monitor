"""Excel export: one row per story with the six script columns."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .store import Store

IST = timezone(timedelta(hours=5, minutes=30))
HEADER_FILL = PatternFill("solid", fgColor="1F3864")
GROUP_FILLS = {
    "Traceability": "D9E1F2",
    "Evidence": "E2EFDA",
    "Scripts": "FFF2CC",
    "Review": "FCE4D6",
}
STANCE_FILLS = {"pro": "C6EFCE", "anti": "FFC7CE", "neutral": "EDEDED"}
DEVANAGARI_FONT = "Nirmala UI"


def _ist(iso: str | None) -> str:
    if not iso:
        return ""
    return datetime.fromisoformat(iso).astimezone(IST).strftime("%Y-%m-%d %H:%M")


def _write_sheet(ws, columns, rows, wrap_cols=(), link_cols=()):
    """columns: list of (group, title, width)."""
    for idx, (group, title, width) in enumerate(columns, 1):
        cell = ws.cell(row=1, column=idx, value=group)
        cell.fill = PatternFill("solid", fgColor=GROUP_FILLS.get(group, "EDEDED"))
        cell.font = Font(bold=True, size=9)
        h = ws.cell(row=2, column=idx, value=title)
        h.fill = HEADER_FILL
        h.font = Font(bold=True, color="FFFFFF")
        h.alignment = Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[get_column_letter(idx)].width = width
    for r, row in enumerate(rows, 3):
        for c, value in enumerate(row, 1):
            cell = ws.cell(row=r, column=c, value=value)
            cell.alignment = Alignment(wrap_text=c in wrap_cols, vertical="top")
            cell.font = Font(name=DEVANAGARI_FONT, size=10)
            if c in link_cols and value:
                cell.hyperlink = value
                cell.font = Font(name=DEVANAGARI_FONT, size=10, color="0563C1", underline="single")
    ws.freeze_panes = "C3"
    ws.auto_filter.ref = f"A2:{get_column_letter(len(columns))}{max(2, len(rows) + 2)}"
    ws.row_dimensions[2].height = 32


def _script_cell(script) -> str:
    """Formats a script the way the client's script documents are laid out."""
    parts = []
    if script["thumbnail_title"]:
        parts.append(f"थंबनील - {script['thumbnail_title']}")
    parts.append("VO\n" + script["text"])
    if script["visual_notes"]:
        parts.append(f"(व्हिज्युअल: {script['visual_notes']})")
    note = f"[{script['word_count']} words, about {script['est_duration_sec']} sec"
    note += ", length outside target]" if script["status"] == "length_warning" else "]"
    parts.append(note)
    return "\n\n".join(parts)


def export_excel(cfg, store: Store, out_dir: Path, days: int = 7,
                 include_unanalysed: bool = False) -> Path:
    cats = cfg.categories
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    status_filter = "" if include_unanalysed else "AND s.ai_status = 'done' AND a.relevant = 1"
    base_sql = """SELECT s.*, a.summary, a.stance, a.stance_target, a.stance_confidence,
                   a.stance_rationale, a.needs_fact_check, a.risk_flags, a.model,
                   a.script_skipped_reason
            FROM stories s LEFT JOIN analyses a ON a.story_id = s.id
            WHERE s.captured_at >= ? AND s.ai_status != 'filtered_out' {extra}
            ORDER BY s.published_at DESC"""
    stories = store.query(
        base_sql.format(extra=f"{status_filter} AND a.script_skipped_reason IS NULL"),
        (since,),
    )
    skipped = store.query(
        base_sql.format(extra="AND a.script_skipped_reason IS NOT NULL"), (since,)
    )
    latest_scripts = {}
    for row in store.query(
        """SELECT sc.* FROM scripts sc
           JOIN (SELECT story_id, category_key, MAX(version) v FROM scripts
                 WHERE status != 'superseded' GROUP BY story_id, category_key) m
             ON m.story_id = sc.story_id AND m.category_key = sc.category_key
            AND m.v = sc.version"""
    ):
        latest_scripts[(row["story_id"], row["category_key"])] = row
    story_cats: dict[int, list] = {}
    for row in store.query("SELECT * FROM story_categories ORDER BY confidence DESC"):
        story_cats.setdefault(row["story_id"], []).append(row)
    cat_label = {c["key"]: c["column"].replace(" Script", "") for c in cats}

    wb = Workbook()

    # ---- Sheet 1: Stories (one row per story) ---------------------------
    ws = wb.active
    ws.title = "Stories"
    columns = [
        ("Traceability", "Story ID", 9),
        ("Traceability", "Headline", 45),
        ("Traceability", "Source", 16),
        ("Traceability", "Source type", 13),
        ("Traceability", "Source URL", 30),
        ("Traceability", "Published (IST)", 16),
        ("Traceability", "Captured (IST)", 16),
        ("Traceability", "Language", 9),
        ("Traceability", "Keyword match", 22),
        ("Traceability", "News type", 20),
        ("Traceability", "Story group ID", 10),
        ("Evidence", "Summary", 45),
        ("Evidence", "Likes", 8),
        ("Evidence", "Comments", 9),
        ("Evidence", "Views", 8),
        ("Evidence", "Metric source", 18),
        ("Evidence", "Stance (Pro/Anti)", 11),
        ("Evidence", "Stance about", 18),
        ("Evidence", "Stance confidence", 10),
        ("Evidence", "Stance rationale", 35),
        ("Evidence", "Matched types", 28),
        ("Evidence", "Type confidence", 22),
        ("Evidence", "Type rationale and evidence", 50),
        ("Evidence", "Needs fact check", 10),
        ("Evidence", "Risk flags", 20),
    ]
    first_script_col = len(columns) + 1
    for c in cats:
        columns.append(("Scripts", c["column"], 60))
    columns += [
        ("Review", "Review status", 14),
        ("Review", "Selected type", 16),
        ("Review", "Reviewer", 14),
        ("Review", "Approval date", 14),
        ("Review", "Reviewer notes", 30),
    ]
    rows = []
    for s in stories:
        sc_list = story_cats.get(s["id"], [])
        evidence = "\n".join(
            f"{cat_label.get(x['category_key'], x['category_key'])}: {x['rationale']} "
            f"| \"{x['evidence_quote']}\"" for x in sc_list
        )
        row = [
            s["id"], s["headline"], s["source_name"], s["source_type"], s["url"],
            _ist(s["published_at"]), _ist(s["captured_at"]), s["language"],
            ", ".join(json.loads(s["keyword_matches"] or "[]")),
            ", ".join(json.loads(s["news_types"] or "[]")), s["story_group_id"],
            s["summary"] or "", s["likes"], s["comments"],
            s["views"] if s["views"] is not None else "n/a",
            s["metric_source"],
            (s["stance"] or "").capitalize(), s["stance_target"] or "",
            round(s["stance_confidence"], 2) if s["stance_confidence"] is not None else "",
            s["stance_rationale"] or "",
            ", ".join(cat_label.get(x["category_key"], x["category_key"]) for x in sc_list),
            ", ".join(f"{x['confidence']:.2f}" for x in sc_list),
            evidence,
            "Yes" if s["needs_fact_check"] else ("No" if s["needs_fact_check"] is not None else ""),
            ", ".join(json.loads(s["risk_flags"] or "[]")),
        ]
        for c in cats:
            script = latest_scripts.get((s["id"], c["key"]))
            if script:
                row.append(_script_cell(script))
            else:
                row.append("")
        status = {"done": "To review", "duplicate": "Duplicate", "pending": "Not analysed",
                  "error": "AI error", "refused": "AI declined"}.get(s["ai_status"], s["ai_status"])
        row += [status, "", "", "", ""]
        rows.append(row)

    titles = [title for _, title, _ in columns]
    col_of = {title: i + 1 for i, title in enumerate(titles)}
    wrap = {col_of[t] for t in ("Headline", "Summary", "Stance rationale", "Matched types",
                                "Type rationale and evidence", "Risk flags")}
    wrap |= set(range(first_script_col, first_script_col + len(cats)))
    _write_sheet(ws, columns, rows, wrap_cols=wrap, link_cols={col_of["Source URL"]})
    stance_col = col_of["Stance (Pro/Anti)"]
    for r in range(3, len(rows) + 3):
        cell = ws.cell(row=r, column=stance_col)
        fill = STANCE_FILLS.get(str(cell.value).lower())
        if fill:
            cell.fill = PatternFill("solid", fgColor=fill)

    # ---- Sheet 2: Scripts (one row per story and type) ------------------
    ws2 = wb.create_sheet("Scripts")
    cols2 = [
        ("Traceability", "Story ID", 9), ("Traceability", "Headline", 45),
        ("Traceability", "Source", 16), ("Traceability", "Source URL", 30),
        ("Traceability", "Published (IST)", 16), ("Evidence", "Stance", 10),
        ("Scripts", "Type", 22), ("Scripts", "Version", 8), ("Scripts", "Thumbnail title", 28),
        ("Scripts", "Voice-over script", 80), ("Scripts", "Visual notes", 35),
        ("Scripts", "Words", 8), ("Scripts", "Est. seconds", 10), ("Scripts", "Length check", 14),
        ("Evidence", "Type confidence", 10), ("Review", "Review status", 14),
    ]
    rows2 = []
    for s in stories:
        conf = {x["category_key"]: x["confidence"] for x in story_cats.get(s["id"], [])}
        for c in cats:
            script = latest_scripts.get((s["id"], c["key"]))
            if not script:
                continue
            rows2.append([
                s["id"], s["headline"], s["source_name"], s["url"], _ist(s["published_at"]),
                (s["stance"] or "").capitalize(), cat_label[c["key"]], script["version"],
                script["thumbnail_title"] or "", script["text"], script["visual_notes"] or "",
                script["word_count"], script["est_duration_sec"],
                "OK" if script["status"] == "draft" else "Outside target",
                round(conf.get(c["key"], 0), 2), "To review",
            ])
    _write_sheet(ws2, cols2, rows2, wrap_cols={2, 9, 10, 11}, link_cols={4})

    # ---- Sheet 3: Skipped stories (critical, no Mahayuti response) ------
    ws_skip = wb.create_sheet("Skipped stories")
    cols_skip = [
        ("Traceability", "Story ID", 9), ("Traceability", "Headline", 50),
        ("Traceability", "Source", 16), ("Traceability", "Source URL", 30),
        ("Traceability", "Published (IST)", 16), ("Evidence", "Summary", 50),
        ("Evidence", "Stance", 10), ("Evidence", "Stance about", 18),
        ("Evidence", "Stance rationale", 40), ("Review", "Why no script", 34),
    ]
    rows_skip = [[
        s["id"], s["headline"], s["source_name"], s["url"], _ist(s["published_at"]),
        s["summary"] or "", (s["stance"] or "").capitalize(), s["stance_target"] or "",
        s["stance_rationale"] or "", s["script_skipped_reason"],
    ] for s in skipped]
    _write_sheet(ws_skip, cols_skip, rows_skip, wrap_cols={2, 6, 9, 10}, link_cols={4})

    # ---- Sheet 4: Collection log ----------------------------------------
    ws3 = wb.create_sheet("Collection log")
    runs = store.query(
        "SELECT * FROM collection_runs WHERE started_at >= ? ORDER BY id DESC", (since,)
    )
    cols3 = [("Traceability", "Run", 6), ("Traceability", "Source", 28),
             ("Traceability", "Started (IST)", 16), ("Traceability", "Status", 14),
             ("Traceability", "Items found", 11), ("Traceability", "New items", 10),
             ("Traceability", "Details", 70)]
    rows3 = [[r["id"], r["source_name"], _ist(r["started_at"]), r["status"],
              r["items_found"], r["items_new"], r["detail"] or ""] for r in runs]
    _write_sheet(ws3, cols3, rows3, wrap_cols={7})

    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(IST).strftime("%Y-%m-%d_%H%M")
    path = out_dir / f"media_monitor_{stamp}.xlsx"
    wb.save(path)
    return path
