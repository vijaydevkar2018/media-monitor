"""Collects posts from public Instagram Business/Creator accounts.

Uses the official Meta Graph API "Business Discovery" feature. This does not scrape
Instagram. It needs, in .env:
  META_ACCESS_TOKEN  a token for your own Instagram Business/Creator account
  META_IG_USER_ID    the Instagram user ID of that account

Limits of this API:
  * Only Business or Creator accounts can be read. Personal accounts cannot.
  * Likes and comment counts are returned. View counts of other accounts are not.
  * The text available is the caption. Spoken words in a reel are not included.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

from .common import canonical_url, http_get

GRAPH_VERSION = os.getenv("META_GRAPH_VERSION", "v21.0")
MEDIA_FIELDS = (
    "id,caption,like_count,comments_count,permalink,timestamp,media_type,media_product_type"
)


class NotConfigured(Exception):
    pass


def collect(source: dict, timeout: int, retries: int, limit: int = 25
            ) -> tuple[list[dict], list[str]]:
    token = os.getenv("META_ACCESS_TOKEN")
    ig_user_id = os.getenv("META_IG_USER_ID")
    if not token or not ig_user_id:
        raise NotConfigured(
            "Instagram is not set up. Add META_ACCESS_TOKEN and META_IG_USER_ID to .env."
        )
    username = source["username"]
    fields = f"business_discovery.username({username}){{media.limit({limit}){{{MEDIA_FIELDS}}}}}"
    url = f"https://graph.facebook.com/{GRAPH_VERSION}/{ig_user_id}"
    resp = http_get(url, timeout, retries, params={"fields": fields, "access_token": token})
    data = resp.json()
    if "error" in data:
        msg = data["error"].get("message", "unknown error")
        return [], [f"Meta API error for {username}: {msg}"]

    measured_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    items = []
    media = data.get("business_discovery", {}).get("media", {}).get("data", [])
    for m in media:
        caption = (m.get("caption") or "").strip()
        if not caption or not m.get("permalink"):
            continue
        first_line = caption.splitlines()[0].strip()
        headline = first_line[:150] + ("..." if len(first_line) > 150 else "")
        published = None
        if m.get("timestamp"):
            published = datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z").astimezone(
                timezone.utc).isoformat(timespec="seconds")
        items.append({
            "source_id": source["id"],
            "source_name": source["name"],
            "source_type": "instagram",
            "url": m["permalink"],
            "canonical_url": canonical_url(m["permalink"]),
            "headline": headline,
            "body": caption,
            "language": source.get("language"),
            "author": username,
            "section": m.get("media_product_type") or m.get("media_type"),
            "published_at": published,
            "likes": m.get("like_count"),
            "comments": m.get("comments_count"),
            "views": None,
            "metric_source": "Meta Graph API (views not available)",
            "metric_measured_at": measured_at,
        })
    return items, []
