"""Thin, native ``AsyncOpenAI`` wrapper (no LangChain or other frameworks).

Security: the API key lives only in this instance's private attribute and in
the SDK client. It is never logged, serialised, persisted, or included in any
returned payload. All error text is redacted before logging.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import time
from collections.abc import AsyncIterator
from typing import Any

from openai import AsyncOpenAI
from pydantic import BaseModel

from app.config import get_settings

logger = logging.getLogger(__name__)

# Pattern assembled from fragments so this source file never contains a
# contiguous credential-shaped literal.
_SECRET_PATTERN = re.compile("s" "k" r"[-_][A-Za-z0-9_\-]{8,}")
_FENCE_PATTERN = re.compile(r"```(?:json)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)


class LLMClientError(RuntimeError):
    """Safe, key-free error raised for unrecoverable streaming failures."""


def _redact(text: Any) -> str:
    return _SECRET_PATTERN.sub("[redacted]", str(text))


def _json_safe(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _extract_json_object(text: str) -> dict | None:
    """Best-effort extraction of one JSON object from model output."""

    text = (text or "").strip()
    if not text:
        return None
    candidates: list[str] = [text]
    candidates.extend(match.group(1).strip() for match in _FENCE_PATTERN.finditer(text))
    start = text.find("{")
    if start >= 0:
        candidates.append(text[start : text.rfind("}") + 1])
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(text)):
            char = text[index]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    candidates.append(text[start : index + 1])
                    break
    for candidate in candidates:
        if not candidate:
            continue
        try:
            parsed = json.loads(candidate)
        except (TypeError, ValueError):
            continue
        if isinstance(parsed, dict):
            return parsed
        if isinstance(parsed, list):
            return {"items": parsed}
    return None


def _schema_hint(response_schema: Any) -> str:
    if response_schema is None:
        return ""
    try:
        if isinstance(response_schema, type) and issubclass(response_schema, BaseModel):
            schema = response_schema.model_json_schema()
        elif isinstance(response_schema, dict):
            schema = response_schema
        else:
            return ""
        return "Return JSON matching this schema: " + json.dumps(
            schema, ensure_ascii=False
        )[:6000]
    except Exception:  # pragma: no cover - schema is advisory only
        return ""


def _env_trim(name: str) -> str | None:
    value = os.environ.get(name)
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


async def embed_text(
    text: str,
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
) -> list[float] | None:
    """Best-effort OpenAI-compatible embedding call.

    Returns ``None`` immediately (with no logging) when no embedding model or
    API key is configured. All failures are swallowed and logged at debug level
    without ever exposing credentials.
    """

    try:
        clean_text = str(text or "").strip()
        if not clean_text:
            return None
        settings = None
        try:
            settings = get_settings()
        except Exception:  # pragma: no cover - optional config lookup
            settings = None
        embedding_model = (
            (model or "").strip()
            or _env_trim("EMBEDDING_MODEL")
            or _env_trim("OPENAI_EMBEDDING_MODEL")
            or str(getattr(settings, "embedding_model", "") or "").strip()
        )
        if not embedding_model:
            return None
        resolved_key = (
            (api_key or "").strip()
            or _env_trim("LLM_API_KEY")
            or _env_trim("OPENAI_API_KEY")
            or str(getattr(settings, "llm_api_key", "") or "").strip()
        )
        if not resolved_key:
            return None
        resolved_base = (
            (base_url or "").strip()
            or _env_trim("LLM_BASE_URL")
            or _env_trim("OPENAI_BASE_URL")
            or str(getattr(settings, "llm_base_url", "") or "").strip()
        ).rstrip("/") or None
        client: Any = None
        try:
            client = AsyncOpenAI(
                api_key=resolved_key,
                base_url=resolved_base,
                timeout=15.0,
            )
            response = await client.embeddings.create(
                model=embedding_model, input=clean_text
            )
            data = getattr(response, "data", None) or []
            if not data:
                return None
            raw_embedding = getattr(data[0], "embedding", None)
            if isinstance(raw_embedding, tuple):
                raw_embedding = list(raw_embedding)
            if not isinstance(raw_embedding, list) or not raw_embedding:
                return None
            values: list[float] = []
            for item in raw_embedding:
                if isinstance(item, bool):
                    return None
                number = float(item)
                if not math.isfinite(number):
                    return None
                values.append(number)
            return values
        except Exception as exc:  # noqa: BLE001 - optional helper never raises
            detail = _redact(f"{type(exc).__name__}: {exc}")
            if resolved_key:
                detail = detail.replace(resolved_key, "[redacted]")
            logger.debug("Embedding request failed: %s", detail[:300])
            return None
        finally:
            if client is not None:
                try:
                    await client.close()
                except Exception as exc:  # pragma: no cover - best effort close
                    logger.debug(
                        "Error closing embedding client: %s", type(exc).__name__
                    )
    except Exception:  # noqa: BLE001 - optional helper never raises
        return None


class LLMClient:
    """OpenAI-compatible chat client backed exclusively by ``AsyncOpenAI``."""

    is_mock = False

    def __init__(
        self,
        api_key: str | None,
        base_url: str | None = None,
        model: str | None = None,
        referee_model: str | None = None,
        timeout: float = 60.0,
    ):
        settings = get_settings()
        self._api_key = (api_key or "").strip() or None
        self.base_url = (base_url or settings.llm_base_url).strip().rstrip("/")
        self.model = model or settings.llm_model
        self.referee_model = (
            referee_model if referee_model is not None else settings.llm_referee_model
        )
        self.timeout = float(timeout)
        self._client: AsyncOpenAI | None = None
        self.last_usage: dict | None = None
        self.usage_history: list[dict[str, Any]] = []

    @property
    def configured(self) -> bool:
        return bool(self._api_key)

    def __repr__(self) -> str:
        return (
            f"<LLMClient model={self.model!r} base_url={self.base_url!r} "
            f"configured={self.configured}>"
        )

    def _get_client(self) -> AsyncOpenAI:
        if not self.configured:
            raise LLMClientError("LLM API key is not configured")
        if self._client is None:
            self._client = AsyncOpenAI(
                api_key=self._api_key,
                base_url=self.base_url,
                timeout=self.timeout,
                max_retries=0,
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            try:
                await self._client.close()
            except Exception:  # pragma: no cover - best effort
                logger.debug("Error closing AsyncOpenAI client", exc_info=True)
            self._client = None

    async def embed_text(self, text: str) -> list[float] | None:
        """Return an embedding vector, or None when embeddings are unconfigured."""

        if not self._api_key:
            return None
        return await embed_text(
            text, api_key=self._api_key, base_url=self.base_url
        )

    # ------------------------------------------------------------------ helpers
    def _model_for(self, task: str, override: str | None = None) -> str:
        if override:
            return override
        if task == "referee" and self.referee_model:
            return self.referee_model
        return self.model

    @staticmethod
    def _temperature_for(task: str) -> float:
        if task in ("referee", "compiler"):
            return 0.2
        return 0.35

    def _messages(
        self,
        system_prompt: str,
        user_prompt: str,
        context: dict | None,
        *,
        json_mode: bool,
        response_schema: Any = None,
    ) -> list[dict]:
        system = system_prompt or ""
        hint = _schema_hint(response_schema)
        if hint:
            system = f"{system}\n\n{hint}".strip()
        if json_mode:
            system = (
                f"{system}\n\nRespond with a single valid JSON object and no other text."
            ).strip()
        user = user_prompt or ""
        if context is not None:
            try:
                context_text = json.dumps(_json_safe(context), ensure_ascii=False)
            except Exception:  # pragma: no cover
                context_text = str(context)
            # Only attach context when the caller sent no real prompt. Prompts
            # that already embed their own context (referee/narrator/companion)
            # must not receive a second, potentially unredacted copy.
            if not user or len(user) < 40:
                user = f"{user}\n\n[STRUCTURED CONTEXT]\n{context_text}".strip()
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": user})
        return messages

    @staticmethod
    def _usage_dict(response: Any) -> dict | None:
        usage = getattr(response, "usage", None)
        if usage is None:
            return None
        raw: dict | None = None
        if hasattr(usage, "model_dump"):
            try:
                raw = usage.model_dump()
            except Exception:  # pragma: no cover
                raw = None
        elif isinstance(usage, dict):
            raw = dict(usage)
        if not isinstance(raw, dict):
            return None
        prompt_tokens = int(raw.get("prompt_tokens") or 0)
        completion_tokens = int(raw.get("completion_tokens") or 0)
        total_tokens = int(raw.get("total_tokens") or (prompt_tokens + completion_tokens))
        details = raw.get("prompt_tokens_details")
        cached = raw.get("prompt_cache_hit_tokens")
        if cached is None and isinstance(details, dict):
            cached = details.get("cached_tokens")
        cache_hit = int(cached or 0)
        cache_miss_raw = raw.get("prompt_cache_miss_tokens")
        cache_miss = (
            int(cache_miss_raw)
            if cache_miss_raw is not None
            else max(0, prompt_tokens - cache_hit)
        )
        normalized = dict(raw)
        normalized.update(
            {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": total_tokens,
                "prompt_cache_hit_tokens": cache_hit,
                "prompt_cache_miss_tokens": cache_miss,
            }
        )
        return normalized

    def _record_usage(self, usage: dict | None, *, task: str = "") -> None:
        if not isinstance(usage, dict):
            return
        self.last_usage = usage
        entry = {
            "task": task,
            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "completion_tokens": int(usage.get("completion_tokens") or 0),
            "total_tokens": int(usage.get("total_tokens") or 0),
            "prompt_cache_hit_tokens": int(usage.get("prompt_cache_hit_tokens") or 0),
            "prompt_cache_miss_tokens": int(usage.get("prompt_cache_miss_tokens") or 0),
        }
        self.usage_history.append(entry)
        if len(self.usage_history) > 100:
            self.usage_history = self.usage_history[-100:]

    def reset_usage(self) -> None:
        """Clear accumulated usage records (typically at turn start)."""
        self.usage_history.clear()

    def consume_usage(self) -> dict[str, Any]:
        """Sum and clear usage records accumulated since the last reset."""
        items = list(self.usage_history)
        self.usage_history.clear()
        prompt_tokens = sum(int(i.get("prompt_tokens") or 0) for i in items)
        completion_tokens = sum(int(i.get("completion_tokens") or 0) for i in items)
        total_tokens = sum(int(i.get("total_tokens") or 0) for i in items)
        cache_hit = sum(int(i.get("prompt_cache_hit_tokens") or 0) for i in items)
        cache_miss = sum(int(i.get("prompt_cache_miss_tokens") or 0) for i in items)
        return {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "prompt_cache_hit_tokens": cache_hit,
            "prompt_cache_miss_tokens": cache_miss,
            "calls": len(items),
        }

    # ------------------------------------------------------------------- public
    async def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        task: str = "generic",
        context: dict | None = None,
        model: str | None = None,
        response_schema: Any = None,
    ) -> dict:
        try:
            client = self._get_client()
        except LLMClientError as exc:
            return {"ok": False, "error": "not_configured", "detail": str(exc), "task": task}

        messages = self._messages(
            system_prompt,
            user_prompt,
            context,
            json_mode=True,
            response_schema=response_schema,
        )
        selected_model = self._model_for(task, model)
        content = ""
        try:
            response = await client.chat.completions.create(
                model=selected_model,
                messages=messages,
                temperature=self._temperature_for(task),
                max_tokens=4096,
                response_format={"type": "json_object"},
            )
            content = (response.choices[0].message.content or "") if response.choices else ""
            self._record_usage(self._usage_dict(response), task=task)
            parsed = _extract_json_object(content)
            if parsed is not None:
                return parsed
        except Exception as exc:  # noqa: BLE001 - structured error, never crash
            detail = _redact(f"{type(exc).__name__}: {exc}")
            logger.warning("LLM complete_json failed (task=%s): %s", task, detail[:400])
            return {
                "ok": False,
                "error": "llm_request_failed",
                "detail": detail[:400],
                "task": task,
            }

        # Exactly one repair attempt for malformed JSON.
        try:
            repair_messages = list(messages)
            repair_messages.append(
                {"role": "assistant", "content": content[:2000] or "(empty)"}
            )
            repair_messages.append(
                {
                    "role": "user",
                    "content": (
                        "Your previous reply was not valid JSON. Reply with ONLY one "
                        "complete JSON object. No prose, no markdown fences, no comments."
                    ),
                }
            )
            repair = await client.chat.completions.create(
                model=selected_model,
                messages=repair_messages,
                temperature=0.0,
                max_tokens=4096,
                response_format={"type": "json_object"},
            )
            self._record_usage(self._usage_dict(repair), task=f"{task}:repair")
            repaired_content = (
                (repair.choices[0].message.content or "") if repair.choices else ""
            )
            parsed = _extract_json_object(repaired_content)
            if parsed is not None:
                return parsed
            return {
                "ok": False,
                "error": "invalid_json",
                "detail": _redact(repaired_content)[:400],
                "task": task,
            }
        except Exception as exc:  # noqa: BLE001
            detail = _redact(f"{type(exc).__name__}: {exc}")
            logger.warning("LLM JSON repair failed (task=%s): %s", task, detail[:400])
            return {
                "ok": False,
                "error": "invalid_json",
                "detail": detail[:400],
                "task": task,
            }

    async def stream_text(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        task: str = "narrator",
        context: dict | None = None,
        model: str | None = None,
    ) -> AsyncIterator[str]:
        client = self._get_client()
        messages = self._messages(system_prompt, user_prompt, context, json_mode=False)
        selected_model = self._model_for(task, model)
        try:
            try:
                stream = await client.chat.completions.create(
                    model=selected_model,
                    messages=messages,
                    temperature=0.8 if task == "narrator" else 0.6,
                    max_tokens=900,
                    stream=True,
                    stream_options={"include_usage": True},
                )
            except Exception:
                stream = await client.chat.completions.create(
                    model=selected_model,
                    messages=messages,
                    temperature=0.8 if task == "narrator" else 0.6,
                    max_tokens=900,
                    stream=True,
                )
            async for chunk in stream:
                chunk_usage = self._usage_dict(chunk)
                if chunk_usage:
                    self._record_usage(chunk_usage, task=task)
                choices = getattr(chunk, "choices", None) or []
                if not choices:
                    continue
                delta = getattr(choices[0].delta, "content", None)
                if delta:
                    yield str(delta)
        except Exception as exc:  # noqa: BLE001
            detail = _redact(f"{type(exc).__name__}: {exc}")
            logger.warning("LLM stream failed (task=%s): %s", task, detail[:400])
            raise LLMClientError(f"LLM stream failed: {detail[:300]}") from None

    async def test_connection(self) -> dict:
        """Ping the endpoint with a tiny deterministic completion."""

        started = time.perf_counter()
        try:
            client = self._get_client()
        except LLMClientError as exc:
            return {
                "ok": False,
                "latency_ms": 0.0,
                "model_reply": "",
                "error": str(exc),
            }
        try:
            response = await client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": "Reply with exactly: OK"}],
                temperature=0.0,
                max_tokens=8,
                timeout=20.0,
            )
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            reply = (response.choices[0].message.content or "") if response.choices else ""
            return {
                "ok": True,
                "latency_ms": latency_ms,
                "model_reply": reply.strip()[:200],
            }
        except Exception as exc:  # noqa: BLE001
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            return {
                "ok": False,
                "latency_ms": latency_ms,
                "model_reply": "",
                "error": _redact(f"{type(exc).__name__}: {exc}")[:400],
            }


def build_llm_client(
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    referee_model: str | None = None,
    force_mock: bool = False,
    respect_settings_mock: bool = True,
):
    """Factory: resolve per-request/env settings and choose real vs mock.

    Pass ``respect_settings_mock=False`` when the caller already folded the
    global mock setting into ``force_mock`` (API routes do this).
    """

    settings = get_settings()
    resolved_key = api_key or settings.llm_api_key
    resolved_base = base_url or settings.llm_base_url
    resolved_model = model or settings.llm_model
    resolved_referee = (
        referee_model if referee_model is not None else settings.llm_referee_model
    )
    if force_mock or (respect_settings_mock and settings.mock_llm) or not resolved_key:
        from app.llm.mock_client import MockLLMClient

        return MockLLMClient(
            api_key=resolved_key,
            base_url=resolved_base,
            model=resolved_model,
            referee_model=resolved_referee,
        )
    return LLMClient(
        api_key=resolved_key,
        base_url=resolved_base,
        model=resolved_model,
        referee_model=resolved_referee,
    )


__all__ = ["LLMClient", "LLMClientError", "build_llm_client", "embed_text"]
