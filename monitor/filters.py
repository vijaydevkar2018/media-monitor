"""Keyword filter, news-type tagging and duplicate-story detection."""
from __future__ import annotations

import re
from dataclasses import dataclass, field


def _found(terms: list[str], low: str) -> list[str]:
    return [t for t in terms if t.lower() in low]


@dataclass
class KeywordResult:
    passed: bool
    excluded: bool = False
    matched: list[str] = field(default_factory=list)
    news_types: list[str] = field(default_factory=list)


# News types are tagged from the headline and the opening of the story only,
# so that words in passing further down do not add labels.
LEDE_CHARS = 400


def check_keywords(headline: str, body: str, kw: dict) -> KeywordResult:
    """Applies the rules in config/keywords.yaml to one story."""
    low = f"{headline} {body}".lower()
    lede = f"{headline} {body[:LEDE_CHARS]}".lower()
    if _found(kw.get("exclude", []), low):
        return KeywordResult(passed=False, excluded=True)

    core = _found(kw.get("core", []), low)
    topics = _found(kw.get("topic_needs_context", []), low)
    context = _found(kw.get("government_context", []), low)
    passed = bool(core) or (bool(topics) and bool(context))
    if not kw.get("require_match", True):
        passed = True

    news_types = [
        name for name, spec in (kw.get("news_types") or {}).items()
        if _found(spec.get("terms", []), lede)
    ]
    matched = core + (topics if passed and not core else [])
    return KeywordResult(passed=passed, matched=matched, news_types=news_types)


def story_priority(headline: str, kw: dict) -> tuple[int, bool]:
    """Reading order from the "priority" section of keywords.yaml.

    Returns (points, likely_heroic). Higher points are read by the AI first."""
    low = headline.lower()
    groups = kw.get("priority") or {}
    hits = {name for name, g in groups.items() if _found(g.get("terms", []), low)}
    points = sum(int(groups[name].get("points", 0)) for name in hits)
    return points, "heroic" in hits and "controversy" not in hits


def _normalise(headline: str) -> str:
    # Drop English label prefixes such as "Rohit Pawar : " or "Maharashtra News LIVE:".
    h = re.sub(r"^[A-Za-z0-9 ,.&'-]{3,80}:\s*", "", headline.strip())
    h = re.sub(r"[^ऀ-ॿ\w ]", " ", h.lower())
    return re.sub(r"\s+", " ", h).strip()


def _trigrams(headline: str) -> set[str]:
    s = _normalise(headline)
    return {s[i:i + 3] for i in range(len(s) - 2)}


def headline_similarity(a: str, b: str) -> float:
    """Character-trigram overlap of two headlines, from 0 to 1.

    Character trigrams cope with Marathi word endings (बँक / बँकेच्या) better
    than whole-word comparison."""
    ta, tb = _trigrams(a), _trigrams(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / min(len(ta), len(tb))


# Tuned on ABP Majha / TV9 Marathi headlines (17 Nov 2026):
# the same report from two outlets scored 0.66-1.0, follow-ups on one event 0.5-0.7.
DUPLICATE_THRESHOLD = 0.80   # near-identical: skip the AI step
RELATED_THRESHOLD = 0.60     # same event, different angle: same story group


def find_similar(headline: str, candidates) -> tuple[int | None, float]:
    """Returns (id, score) of the most similar earlier story, or (None, 0)."""
    best_id, best_score = None, 0.0
    for row in candidates:
        score = headline_similarity(headline, row["headline"])
        if score > best_score:
            best_id, best_score = row["id"], score
    return best_id, best_score
