"""Collects articles from the public RSS feeds of news websites."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

import feedparser
from bs4 import BeautifulSoup

from .common import canonical_url, html_to_text, http_get

# When the feed text is shorter than this, the article page is read for the full text.
MIN_FEED_TEXT = 400


def _published(entry) -> str | None:
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed:
        return None
    return datetime(*parsed[:6], tzinfo=timezone.utc).isoformat(timespec="seconds")


def _article_text_from_page(url: str, timeout: int, retries: int) -> str:
    """Reads the articleBody from the page's JSON-LD metadata, if present."""
    try:
        resp = http_get(url, timeout, retries)
    except Exception:
        return ""
    soup = BeautifulSoup(resp.text, "html.parser")
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if isinstance(item, dict) and item.get("articleBody"):
                return html_to_text(item["articleBody"])
    return ""


def collect(source: dict, timeout: int, retries: int) -> tuple[list[dict], list[str]]:
    """Returns (items, errors). Each item is a story dict ready for storage."""
    items: dict[str, dict] = {}
    errors: list[str] = []
    for feed_url in source.get("feeds", []):
        try:
            resp = http_get(feed_url, timeout, retries)
            resp.raise_for_status()
        except Exception as exc:  # one broken feed must not stop the others
            errors.append(f"{feed_url}: {exc}")
            continue
        parsed = feedparser.parse(resp.content)
        if parsed.bozo and not parsed.entries:
            errors.append(f"{feed_url}: could not parse feed ({parsed.bozo_exception})")
            continue
        for entry in parsed.entries:
            link = entry.get("link")
            title = (entry.get("title") or "").strip()
            if not link or not title:
                continue
            curl = canonical_url(link)
            if curl in items:
                continue
            raw = ""
            if entry.get("content"):
                raw = entry["content"][0].get("value", "")
            raw = raw or entry.get("summary", "")
            body = html_to_text(raw)
            # Remove the "read also" teaser that ABP appends to feed text.
            body = re.split(r"\s(?:हेही वाचा|हे ही वाचा|आणखी वाचा)\b", body)[0].strip()
            if len(body) < MIN_FEED_TEXT:
                page_text = _article_text_from_page(link, timeout, retries)
                if len(page_text) > len(body):
                    body = page_text
            tags = [t.get("term") for t in entry.get("tags", []) if t.get("term")]
            items[curl] = {
                "source_id": source["id"],
                "source_name": source["name"],
                "source_type": "news_website",
                "url": link,
                "canonical_url": curl,
                "headline": title,
                "body": body,
                "language": source.get("language"),
                "author": entry.get("author"),
                "section": ", ".join(tags),
                "published_at": _published(entry),
                "metric_source": "not available from news website feeds",
            }
    return list(items.values()), errors
