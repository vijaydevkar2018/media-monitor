"""SQLite storage for stories, AI results, scripts and run logs."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS stories (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id       TEXT NOT NULL,
    source_name     TEXT NOT NULL,
    source_type     TEXT NOT NULL,
    url             TEXT NOT NULL,
    canonical_url   TEXT NOT NULL UNIQUE,
    headline        TEXT NOT NULL,
    body            TEXT,
    language        TEXT,
    author          TEXT,
    section         TEXT,
    published_at    TEXT,
    captured_at     TEXT NOT NULL,
    content_hash    TEXT,
    story_group_id  INTEGER,
    keyword_matches TEXT,
    news_types      TEXT,
    likes           INTEGER,
    comments        INTEGER,
    views           INTEGER,
    metric_source   TEXT,
    metric_measured_at TEXT,
    ai_status       TEXT NOT NULL DEFAULT 'pending',
    ai_error        TEXT
);
CREATE INDEX IF NOT EXISTS idx_stories_status ON stories(ai_status);
CREATE INDEX IF NOT EXISTS idx_stories_published ON stories(published_at);

CREATE TABLE IF NOT EXISTS analyses (
    story_id          INTEGER PRIMARY KEY REFERENCES stories(id),
    relevant          INTEGER NOT NULL,
    summary           TEXT,
    stance            TEXT,
    stance_target     TEXT,
    stance_confidence REAL,
    stance_rationale  TEXT,
    needs_fact_check  INTEGER,
    risk_flags        TEXT,
    model             TEXT,
    prompt_version    TEXT,
    created_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS story_categories (
    story_id       INTEGER NOT NULL REFERENCES stories(id),
    category_key   TEXT NOT NULL,
    confidence     REAL,
    rationale      TEXT,
    evidence_quote TEXT,
    PRIMARY KEY (story_id, category_key)
);

CREATE TABLE IF NOT EXISTS scripts (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    story_id         INTEGER NOT NULL REFERENCES stories(id),
    category_key     TEXT NOT NULL,
    language         TEXT,
    text             TEXT NOT NULL,
    thumbnail_title  TEXT,
    visual_notes     TEXT,
    word_count       INTEGER,
    est_duration_sec INTEGER,
    version          INTEGER NOT NULL DEFAULT 1,
    status           TEXT NOT NULL DEFAULT 'draft',
    created_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS collection_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id   TEXT NOT NULL,
    source_name TEXT NOT NULL,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    status      TEXT,
    items_found INTEGER DEFAULT 0,
    items_new   INTEGER DEFAULT 0,
    detail      TEXT
);

CREATE TABLE IF NOT EXISTS daily_runs (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    run_date         TEXT NOT NULL,
    -- scheduled run time, for example 09:00 (several runs a day)
    slot             TEXT,
    started_at       TEXT NOT NULL,
    finished_at      TEXT,
    -- running | ok | short | failed
    status           TEXT,
    new_stories      INTEGER,
    stories_analysed INTEGER,
    scripts_sent     INTEGER,
    sheet_status     TEXT,
    excel_path       TEXT,
    notes            TEXT
);

CREATE TABLE IF NOT EXISTS ai_calls (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    story_id          INTEGER,
    model             TEXT,
    prompt_version    TEXT,
    input_tokens      INTEGER,
    output_tokens     INTEGER,
    cache_read_tokens INTEGER,
    stop_reason       TEXT,
    error             TEXT,
    created_at        TEXT NOT NULL
);
"""
# stories.ai_status values:
#   pending       waiting for the AI step
#   filtered_out  no keyword match, not sent to the AI
#   duplicate     same story already collected from another source
#   done          classified and scripted
#   error         AI call failed; retried on the next run
#   refused       the model declined the request


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path):
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        """Adds columns introduced after the first version to an existing database."""
        added = {
            "stories": [("news_types", "TEXT")],
            "scripts": [("thumbnail_title", "TEXT"), ("visual_notes", "TEXT"),
                        # Date the script was delivered by the daily job, and its number.
                        ("sent_date", "TEXT"), ("sent_position", "INTEGER")],
            "analyses": [("mahayuti_response", "INTEGER"), ("script_skipped_reason", "TEXT")],
            "daily_runs": [("slot", "TEXT")],
        }
        for table, cols in added.items():
            existing = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            for name, typ in cols:
                if name not in existing:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {typ}")
        self.conn.commit()

    def prune(self, text_days: float, unused_days: float) -> None:
        """Keeps the file small: GitHub rejects files over 100 MB.

        Clears article text after text_days, and removes stories the AI never read
        after unused_days. Analysed stories and their scripts are always kept."""
        def cutoff(days: float) -> str:
            return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")

        self.conn.execute("UPDATE stories SET body = NULL WHERE body IS NOT NULL "
                          "AND captured_at < ?", (cutoff(text_days),))
        self.conn.execute(
            "DELETE FROM stories WHERE captured_at < ? "
            "AND id NOT IN (SELECT story_id FROM analyses) "
            "AND id NOT IN (SELECT story_id FROM scripts)", (cutoff(unused_days),))
        self.conn.commit()
        free = self.conn.execute("PRAGMA freelist_count").fetchone()[0]
        total = self.conn.execute("PRAGMA page_count").fetchone()[0]
        if free > total * 0.2:
            self.conn.execute("VACUUM")

    # ---- stories -------------------------------------------------------
    def has_url(self, canonical_url: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM stories WHERE canonical_url = ?", (canonical_url,)
        ).fetchone()
        return row is not None

    def insert_story(self, s: dict) -> int:
        cols = [
            "source_id", "source_name", "source_type", "url", "canonical_url",
            "headline", "body", "language", "author", "section", "published_at",
            "captured_at", "content_hash", "keyword_matches", "news_types", "likes", "comments",
            "views", "metric_source", "metric_measured_at", "ai_status",
        ]
        values = [s.get(c) for c in cols]
        placeholders = ", ".join("?" * len(cols))
        cur = self.conn.execute(
            f"INSERT INTO stories ({', '.join(cols)}) VALUES ({placeholders})", values
        )
        story_id = cur.lastrowid
        self.conn.execute(
            "UPDATE stories SET story_group_id = ? WHERE id = ?", (story_id, story_id)
        )
        self.conn.commit()
        return story_id

    def update_metrics(self, canonical_url: str, likes, comments, views, measured_at) -> None:
        self.conn.execute(
            "UPDATE stories SET likes = ?, comments = ?, views = ?, metric_measured_at = ? "
            "WHERE canonical_url = ?",
            (likes, comments, views, measured_at, canonical_url),
        )
        self.conn.commit()

    def mark_duplicate(self, story_id: int, group_id: int) -> None:
        self.conn.execute(
            "UPDATE stories SET story_group_id = ?, "
            "ai_status = CASE WHEN ai_status = 'pending' THEN 'duplicate' ELSE ai_status END "
            "WHERE id = ?",
            (group_id, story_id),
        )
        self.conn.commit()

    def join_group(self, story_id: int, group_id: int) -> None:
        self.conn.execute(
            "UPDATE stories SET story_group_id = ? WHERE id = ?", (group_id, story_id)
        )
        self.conn.commit()

    def recent_group_leaders(self, since_iso: str, exclude_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT id, headline FROM stories "
            "WHERE captured_at >= ? AND id = story_group_id AND id != ? "
            "AND ai_status != 'filtered_out'",
            (since_iso, exclude_id),
        ).fetchall()

    def pending_stories(self, limit: int, source_id: str | None = None) -> list[sqlite3.Row]:
        source_sql = "AND source_id = ? " if source_id else ""
        params = (source_id, limit) if source_id else (limit,)
        return self.conn.execute(
            "SELECT * FROM stories WHERE ai_status IN ('pending', 'error') "
            "AND body IS NOT NULL "  # NULL: the text was cleared by prune()
            f"{source_sql}ORDER BY published_at DESC LIMIT ?",
            params,
        ).fetchall()

    def set_ai_status(self, story_id: int, status: str, error: str | None = None) -> None:
        self.conn.execute(
            "UPDATE stories SET ai_status = ?, ai_error = ? WHERE id = ?",
            (status, error, story_id),
        )
        self.conn.commit()

    # ---- AI results ----------------------------------------------------
    def save_analysis(self, story_id: int, analysis: dict, categories: list[dict],
                      scripts: list[dict]) -> None:
        c = self.conn
        c.execute("DELETE FROM story_categories WHERE story_id = ?", (story_id,))
        # Earlier scripts of a re-analysed story are kept for history but no longer exported.
        c.execute("UPDATE scripts SET status = 'superseded' WHERE story_id = ?", (story_id,))
        c.execute(
            "INSERT OR REPLACE INTO analyses (story_id, relevant, summary, stance, "
            "stance_target, stance_confidence, stance_rationale, needs_fact_check, "
            "risk_flags, model, prompt_version, created_at, mahayuti_response, "
            "script_skipped_reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                story_id, int(analysis["relevant"]), analysis["summary"],
                analysis["stance"], analysis["stance_target"],
                analysis["stance_confidence"], analysis["stance_rationale"],
                int(analysis["needs_fact_check"]),
                json.dumps(analysis["risk_flags"], ensure_ascii=False),
                analysis["model"], analysis["prompt_version"], now_iso(),
                int(analysis["mahayuti_response"]), analysis["script_skipped_reason"],
            ),
        )
        for cat in categories:
            c.execute(
                "INSERT INTO story_categories (story_id, category_key, confidence, "
                "rationale, evidence_quote) VALUES (?,?,?,?,?)",
                (story_id, cat["category_key"], cat["confidence"], cat["rationale"],
                 cat["evidence_quote"]),
            )
        for sc in scripts:
            prev = c.execute(
                "SELECT MAX(version) FROM scripts WHERE story_id = ? AND category_key = ?",
                (story_id, sc["category_key"]),
            ).fetchone()[0]
            c.execute(
                "INSERT INTO scripts (story_id, category_key, language, text, thumbnail_title, "
                "visual_notes, word_count, est_duration_sec, version, status, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (story_id, sc["category_key"], sc["language"], sc["text"],
                 sc.get("thumbnail_title"), sc.get("visual_notes"), sc["word_count"],
                 sc["est_duration_sec"], (prev or 0) + 1, sc["status"], now_iso()),
            )
        c.execute(
            "UPDATE stories SET ai_status = 'done', ai_error = NULL WHERE id = ?",
            (story_id,),
        )
        c.commit()

    def log_ai_call(self, **kw) -> None:
        kw.setdefault("created_at", now_iso())
        cols = list(kw)
        placeholders = ", ".join("?" * len(cols))
        self.conn.execute(
            f"INSERT INTO ai_calls ({', '.join(cols)}) VALUES ({placeholders})",
            [kw[c] for c in cols],
        )
        self.conn.commit()

    # ---- collection runs -----------------------------------------------
    def start_run(self, source: dict) -> int:
        cur = self.conn.execute(
            "INSERT INTO collection_runs (source_id, source_name, started_at, status) "
            "VALUES (?, ?, ?, 'running')",
            (source["id"], source["name"], now_iso()),
        )
        self.conn.commit()
        return cur.lastrowid

    def finish_run(self, run_id: int, status: str, found: int, new: int,
                   detail: str = "") -> None:
        self.conn.execute(
            "UPDATE collection_runs SET finished_at = ?, status = ?, items_found = ?, "
            "items_new = ?, detail = ? WHERE id = ?",
            (now_iso(), status, found, new, detail, run_id),
        )
        self.conn.commit()

    def query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, params).fetchall()
