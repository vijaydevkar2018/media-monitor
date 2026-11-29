"""Collection step: fetch every enabled source, filter, de-duplicate and store."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from .collectors import instagram, rss, sitemap
from .collectors.common import content_hash
from .filters import DUPLICATE_THRESHOLD, RELATED_THRESHOLD, check_keywords, find_similar
from .store import Store, now_iso

COLLECTORS = {"rss": rss.collect, "sitemap": sitemap.collect, "instagram": instagram.collect}


def collect_all(cfg, store: Store, log=print) -> None:
    col = cfg.settings["collection"]
    kw = cfg.keywords
    max_age = timedelta(hours=col.get("max_age_hours", 72))
    cutoff = datetime.now(timezone.utc) - max_age

    for source in cfg.sources:
        if not source.get("enabled", True):
            continue
        collector = COLLECTORS.get(source["type"])
        if collector is None:
            log(f"[skip] {source['name']}: unknown source type '{source['type']}'")
            continue
        run_id = store.start_run(source)
        try:
            extra = {"is_known": store.has_url} if source["type"] == "sitemap" else {}
            items, errors = collector(source, col["request_timeout_seconds"], col["retries"],
                                      **extra)
        except instagram.NotConfigured as exc:
            store.finish_run(run_id, "not_configured", 0, 0, str(exc))
            log(f"[skip] {source['name']}: {exc}")
            continue
        except Exception as exc:
            store.finish_run(run_id, "failed", 0, 0, f"{type(exc).__name__}: {exc}")
            log(f"[fail] {source['name']}: {exc}")
            continue

        new = 0
        captured = now_iso()
        for item in items:
            if store.has_url(item["canonical_url"]):
                if item.get("likes") is not None or item.get("comments") is not None:
                    store.update_metrics(item["canonical_url"], item.get("likes"),
                                         item.get("comments"), item.get("views"),
                                         item.get("metric_measured_at"))
                continue
            too_old = bool(item.get("published_at")) and \
                datetime.fromisoformat(item["published_at"]) < cutoff
            if too_old and source["type"] != "sitemap":
                continue  # feeds are cheap to re-read; nothing to remember
            text = f"{item['headline']} {item.get('body') or ''}"
            kw_result = check_keywords(item["headline"], item.get("body") or "", kw)
            # Old sitemap articles are stored as filtered so their pages are not re-read.
            status = "pending" if kw_result.passed and not too_old else "filtered_out"
            item.update(
                captured_at=captured,
                content_hash=content_hash(text),
                keyword_matches=json.dumps(kw_result.matched, ensure_ascii=False),
                news_types=json.dumps(kw_result.news_types, ensure_ascii=False),
                ai_status=status,
            )
            story_id = store.insert_story(item)
            new += 1
            if status == "pending":
                since = (datetime.now(timezone.utc) - max_age).isoformat(timespec="seconds")
                leaders = store.recent_group_leaders(since, exclude_id=story_id)
                similar_id, score = find_similar(item["headline"], leaders)
                if score >= DUPLICATE_THRESHOLD:
                    store.mark_duplicate(story_id, similar_id)
                elif score >= RELATED_THRESHOLD:
                    store.join_group(story_id, similar_id)

        status = "ok" if not errors else ("partial" if items else "failed")
        store.finish_run(run_id, status, len(items), new, "; ".join(errors))
        log(f"[{status}] {source['name']}: {len(items)} items found, {new} new"
            + (f", {len(errors)} feed error(s)" if errors else ""))


def analyze_pending(cfg, store: Store, limit: int | None = None, log=print,
                    source_id: str | None = None) -> None:
    from .ai import Analyzer  # imported here so collection works without the SDK key

    limit = limit or cfg.settings["ai"]["max_stories_per_run"]
    pending = store.pending_stories(limit, source_id)
    if not pending:
        log("No stories waiting for analysis.")
        return
    analyzer = Analyzer(cfg, store)
    counts: dict[str, int] = {}
    for i, story in enumerate(pending, 1):
        status = analyzer.analyze(story)
        counts[status] = counts.get(status, 0) + 1
        log(f"  [{i}/{len(pending)}] {status:8} {story['headline'][:80]}")
    log("Analysis finished: " + ", ".join(f"{v} {k}" for k, v in counts.items()))
