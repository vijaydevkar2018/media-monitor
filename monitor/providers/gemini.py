"""Google Gemini provider (google-genai SDK). Needs GEMINI_API_KEY in .env."""
from __future__ import annotations

import os

from google import genai
from google.genai import errors, types
from pydantic import ValidationError

from .base import AuthError, ProviderResult, inline_refs

# Finish reasons that mean Google's safety filters blocked the answer.
BLOCKED = {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"}


class GeminiProvider:
    def __init__(self, settings: dict, system_prompt: str, schema, http_client=None):
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise AuthError("GEMINI_API_KEY is not set. Add it to .env.")
        self.model = settings.get("model", "gemini-3.8-flash")
        self.schema = schema
        http_options = types.HttpOptions(
            timeout=int(settings.get("timeout_seconds", 180)) * 1000,
            # Retry rate limits and temporary server errors with backoff.
            retry_options=types.HttpRetryOptions(
                attempts=4, initial_delay=2.0, max_delay=30.0,
                http_status_codes=[429, 500, 502, 503, 504],
            ),
            httpx_client=http_client,
        )
        self.client = genai.Client(api_key=api_key, http_options=http_options)
        config = dict(
            system_instruction=system_prompt,
            response_mime_type="application/json",
            response_json_schema=inline_refs(schema.model_json_schema()),
            max_output_tokens=int(settings.get("max_output_tokens", 16000)),
        )
        if settings.get("thinking_level"):
            config["thinking_config"] = types.ThinkingConfig(
                thinking_level=settings["thinking_level"]
            )
        self.config = types.GenerateContentConfig(**config)

    def generate(self, user_content: str) -> ProviderResult:
        try:
            resp = self.client.models.generate_content(
                model=self.model, contents=user_content, config=self.config
            )
        except errors.ClientError as exc:
            msg = f"{exc.code}: {exc.message}"
            if exc.code in (401, 403) or "API key" in str(exc.message):
                raise AuthError(f"Gemini rejected the API key ({msg})") from exc
            if exc.code == 402:  # no credit left: every further call would fail too
                raise AuthError(f"Gemini billing: no credit left ({msg})") from exc
            if exc.code == 429:  # still over the quota after the automatic retries
                raise AuthError(f"Gemini quota reached ({msg})") from exc
            return ProviderResult(status="error", model=self.model, error=msg)
        except errors.APIError as exc:  # server errors after retries
            return ProviderResult(status="error", model=self.model,
                                  error=f"{exc.code}: {exc.message}")
        except Exception as exc:  # network problems, timeouts
            return ProviderResult(status="error", model=self.model,
                                  error=f"{type(exc).__name__}: {exc}")

        usage = resp.usage_metadata
        result = ProviderResult(
            status="error",
            model=getattr(resp, "model_version", None) or self.model,
            input_tokens=getattr(usage, "prompt_token_count", None),
            output_tokens=(getattr(usage, "candidates_token_count", 0) or 0)
            + (getattr(usage, "thoughts_token_count", 0) or 0),
            cached_tokens=getattr(usage, "cached_content_token_count", None),
        )
        feedback = resp.prompt_feedback
        if feedback and feedback.block_reason:
            reason = getattr(feedback.block_reason, "name", str(feedback.block_reason))
            result.status, result.stop_reason = "refused", reason
            result.error = f"prompt blocked: {reason}"
            return result
        if not resp.candidates:
            result.error = "no answer returned"
            return result
        finish = resp.candidates[0].finish_reason
        result.stop_reason = finish.name if finish else None
        if result.stop_reason in BLOCKED:
            result.status, result.error = "refused", f"answer blocked: {result.stop_reason}"
            return result
        if result.stop_reason == "MAX_TOKENS":
            result.error = "answer cut off (MAX_TOKENS)"
            return result
        try:
            result.parsed = self.schema.model_validate_json(resp.text or "")
        except ValidationError as exc:
            result.error = f"answer did not match the schema: {exc.errors()[:2]}"
            return result
        result.status = "done"
        return result
