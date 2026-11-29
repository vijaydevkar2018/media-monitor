"""Anthropic Claude provider. Needs ANTHROPIC_API_KEY in .env."""
from __future__ import annotations

import os

import anthropic

from .base import AuthError, ProviderResult


class ClaudeProvider:
    def __init__(self, settings: dict, system_prompt: str, schema, http_client=None):
        if not os.getenv("ANTHROPIC_API_KEY") and not os.getenv("ANTHROPIC_AUTH_TOKEN"):
            raise AuthError("ANTHROPIC_API_KEY is not set. Add it to .env.")
        self.model = settings.get("model", "claude-opus-5-5")
        self.effort = settings.get("effort", "medium")
        self.schema = schema
        self.system_prompt = system_prompt
        self.client = (anthropic.Anthropic(http_client=http_client) if http_client
                       else anthropic.Anthropic())
        self.use_fallback = True

    def _call(self, user_content: str):
        kwargs = dict(
            model=self.model,
            max_tokens=16000,
            output_config={"effort": self.effort},
            system=[{
                "type": "text",
                "text": self.system_prompt,
                # The prompt with examples is the same for every story, so it is cached.
                "cache_control": {"type": "ephemeral"},
            }],
            messages=[{"role": "user", "content": user_content}],
            output_format=self.schema,
        )
        if self.use_fallback:
            try:
                # Re-run on a fallback model if the main model declines.
                return self.client.beta.messages.parse(
                    betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs
                )
            except anthropic.BadRequestError as exc:
                if "fallback" not in str(exc).lower():
                    raise
                self.use_fallback = False  # not available on this account
        return self.client.messages.parse(**kwargs)

    def generate(self, user_content: str) -> ProviderResult:
        try:
            resp = self._call(user_content)
        except anthropic.AuthenticationError as exc:
            raise AuthError("Claude rejected the API key") from exc
        except anthropic.RateLimitError as exc:
            return ProviderResult(status="error", model=self.model, error=f"rate limited: {exc}")
        except anthropic.APIStatusError as exc:
            return ProviderResult(status="error", model=self.model,
                                  error=f"{exc.status_code}: {exc.message}")
        except anthropic.APIConnectionError as exc:
            return ProviderResult(status="error", model=self.model, error=f"connection: {exc}")

        usage = resp.usage
        result = ProviderResult(
            status="error", model=resp.model, stop_reason=resp.stop_reason,
            input_tokens=usage.input_tokens, output_tokens=usage.output_tokens,
            cached_tokens=getattr(usage, "cache_read_input_tokens", None),
        )
        if resp.stop_reason == "refusal":
            result.status, result.error = "refused", "the model declined this story"
            return result
        if resp.stop_reason == "max_tokens" or resp.parsed_output is None:
            result.error = f"incomplete response ({resp.stop_reason})"
            return result
        result.status, result.parsed = "done", resp.parsed_output
        return result
