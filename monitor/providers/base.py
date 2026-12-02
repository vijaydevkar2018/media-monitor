"""Common interface for the AI providers (Gemini, Claude)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


class AuthError(Exception):
    """The API key is missing or rejected, or there is no credit or quota left.
    Stops the whole run."""


@dataclass
class ProviderResult:
    # done | refused | error
    status: str
    parsed: Any = None
    model: str = ""
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_tokens: int | None = None
    stop_reason: str | None = None
    error: str | None = None
    # Web pages Google Search used (web_search mode): list of {"title", "url"}.
    sources: list | None = None


def inline_refs(schema: dict) -> dict:
    """Replaces "$ref" pointers with the referenced definitions, so the JSON schema
    is self-contained (some providers do not resolve "$defs")."""
    defs = schema.get("$defs", {})

    def resolve(node):
        if isinstance(node, dict):
            if "$ref" in node:
                name = node["$ref"].split("/")[-1]
                return resolve(defs[name])
            return {k: resolve(v) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [resolve(v) for v in node]
        return node

    return resolve(schema)
