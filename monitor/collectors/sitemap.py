"""Collects articles listed in a news website's XML sitemap.

Used for sites whose RSS feeds are thin or stale (Lokmat). The sitemap gives the
latest article URLs. Each new article page is read once for its headline, full text
and publish time, taken from the page's NewsArticle metadata (JSON-LD)."""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from .common import canonical_url, html_to_text, http_get

LOC_RE = re.compile(r"<loc>\s*(?:<!\[CDATA\[)?\s*([^<\]\s]+)\s*(?:\]\]>)?\s*</loc>")
ARTICLE_TYPES = {"NewsArticle", "Article", "ReportageNewsArticle"}


LISTING_RE = re.compile(r"/page/\d+/?$")


def _is_article(url: str) -> bool:
    """Section and listing pages ("ahilyanagar/", "agriculture/page/2/") are also in
    the sitemap. Articles have at least two path parts and are not paginated lists."""
    path = urlsplit(url).path.strip("/")
    return path.count("/") >= 1 and not LISTING_RE.search("/" + path)


def _section(url: str) -> str:
    parts = urlsplit(url).path.strip("/").split("/")
    return parts[0] if parts else ""


def _iso(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(
            timezone.utc).isoformat(timespec="seconds")
    except ValueError:
        return None


def _read_article(url: str, timeout: int, retries: int) -> dict | None:
    resp = http_get(url, timeout, retries)
    if resp.status_code != 200:
        return None
    if canonical_url(resp.url) != canonical_url(url):
        return None  # removed article redirected to a section page
    soup = BeautifulSoup(resp.text, "html.parser")
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        for item in data if isinstance(data, list) else [data]:
            if not isinstance(item, dict):
                continue
            types = item.get("@type")
            types = set(types) if isinstance(types, list) else {types}
            if types & ARTICLE_TYPES and item.get("headline"):
                author = item.get("author")
                if isinstance(author, list):
                    author = author[0] if author else None
                if isinstance(author, dict):
                    author = author.get("name")
                return {
                    "headline": html_to_text(item["headline"]),
                    "body": html_to_text(item.get("articleBody") or item.get("description") or ""),
                    "published_at": _iso(item.get("datePublished")),
                    "author": author,
                }
    # Fallback for pages without article metadata: page title plus paragraph text.
    og_title = soup.find("meta", property="og:title")
    container = soup.find("article") or soup
    paragraphs = [p.get_text(" ", strip=True) for p in container.find_all("p")]
    body = " ".join(p for p in paragraphs if len(p) > 40)
    if og_title and og_title.get("content") and len(body) > 200:
        published = soup.find("meta", property="article:published_time")
        return {
            "headline": html_to_text(og_title["content"]),
            "body": body,
            "published_at": _iso(published.get("content") if published else None),
            "author": None,
        }
    return None


def collect(source: dict, timeout: int, retries: int, is_known=None
            ) -> tuple[list[dict], list[str]]:
    resp = http_get(source["sitemap"], timeout, retries)
    resp.raise_for_status()
    urls = LOC_RE.findall(resp.text)
    skip = {s.lower() for s in source.get("skip_sections", [])}
    max_articles = int(source.get("max_articles_per_run", 60))
    delay = float(source.get("delay_seconds", 1.0))

    items, errors, fetched = [], [], 0
    for url in urls:
        if not _is_article(url) or _section(url).lower() in skip:
            continue
        curl = canonical_url(url)
        if is_known and is_known(curl):
            continue
        if fetched >= max_articles:
            break
        fetched += 1
        try:
            article = _read_article(url, timeout, retries)
        except Exception as exc:  # one bad page must not stop the run
            errors.append(f"{url}: {exc}")
            continue
        finally:
            time.sleep(delay)  # be polite to the publisher's server
        if not article:
            errors.append(f"{url}: no article found (removed, redirected or no metadata)")
            continue
        items.append({
            "source_id": source["id"],
            "source_name": source["name"],
            "source_type": "news_website",
            "url": url,
            "canonical_url": curl,
            "language": source.get("language"),
            "section": _section(url),
            "metric_source": "not available from news websites",
            **article,
        })
    return items, errors
