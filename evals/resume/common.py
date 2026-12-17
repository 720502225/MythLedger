"""Shared helpers for the resume eval suite.

* Real DeepSeek client (key only from ``LIVE_TEST_DEEPSEEK_KEY``; never logged
  or written to disk; ``trust_env=False`` so no proxy env interferes).
* Deterministic keyword scoring, percentile helpers and a small BM25 index.
"""
from __future__ import annotations

import json
import math
import os
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any

from app.memory.repository import _tokenize as app_tokenize

EVAL_DIR = Path(__file__).resolve().parent.parent
CACHE_DIR = EVAL_DIR / ".cache"
RESULTS_JSON = EVAL_DIR / "resume_eval_results.json"
REPORT_MD = EVAL_DIR / "RESUME_EVAL_REPORT.md"
KEY_ENV = "LIVE_TEST_DEEPSEEK_KEY"
DEEPSEEK_URL = "https://api.deepseek.com/v1/chat/completions"
DEEPSEEK_MODEL = "deepseek-chat"


def require_api_key() -> str:
    key = os.environ.get(KEY_ENV, "").strip()
    if not key:
        raise RuntimeError(f"environment variable {KEY_ENV} is required for live evals")
    return key


def accumulate_usage(bucket: dict[str, int], usage: Any) -> None:
    if not isinstance(usage, dict):
        return
    for key in (
        "prompt_tokens", "completion_tokens", "total_tokens",
        "prompt_cache_hit_tokens", "prompt_cache_miss_tokens",
    ):
        try:
            bucket[key] = int(bucket.get(key, 0)) + int(usage.get(key) or 0)
        except (TypeError, ValueError):
            continue


class DeepSeekClient:
    """Minimal real DeepSeek chat client that never writes or prints the key."""

    def __init__(self, model: str = DEEPSEEK_MODEL, *, max_retries: int = 3) -> None:
        import httpx

        self._key = require_api_key()
        self.model = model
        self.max_retries = max_retries
        self._client = httpx.Client(
            trust_env=False,
            timeout=httpx.Timeout(180.0, connect=30.0),
        )
        self.calls: list[dict[str, Any]] = []
        self.usage: dict[str, int] = {}

    def chat(
        self,
        system: str,
        user: str,
        *,
        task: str = "generic",
        max_tokens: int = 512,
        temperature: float = 0.2,
    ) -> dict[str, Any]:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        headers = {
            "Authorization": f"Bearer {self._key}",
            "Content-Type": "application/json",
        }
        last_error = ""
        started = time.perf_counter()
        for attempt in range(self.max_retries):
            try:
                resp = self._client.post(
                    DEEPSEEK_URL, headers=headers, json=payload
                )
            except Exception as exc:  # transport errors: retry with backoff
                last_error = f"transport:{type(exc).__name__}"
                time.sleep(1.5 * (attempt + 1))
                continue
            elapsed = (time.perf_counter() - started) * 1000.0
            if resp.status_code == 200:
                data = resp.json()
                content = str(
                    ((data.get("choices") or [{}])[0].get("message") or {}).get(
                        "content", ""
                    )
                    or ""
                )
                usage = data.get("usage") or {}
                accumulate_usage(self.usage, usage)
                record = {
                    "task": task,
                    "model": data.get("model") or self.model,
                    "latency_ms": round(elapsed, 2),
                    "usage": usage,
                    "prompt_chars": len(system) + len(user),
                    "system": system,
                    "user": user,
                    "content": content,
                }
                self.calls.append(record)
                return record
            if resp.status_code in {429, 500, 502, 503, 504}:
                last_error = f"http:{resp.status_code}"
                time.sleep(2.0 * (attempt + 1))
                continue
            raise RuntimeError(
                f"DeepSeek HTTP {resp.status_code}: {resp.text[:300]}"
            )
        raise RuntimeError(f"DeepSeek request failed after retries: {last_error}")

    def close(self) -> None:
        try:
            self._client.close()
        except Exception:
            pass


def extract_json(text: str) -> dict[str, Any]:
    raw = str(text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else {}
    except Exception:
        start, end = raw.find("{"), raw.rfind("}")
        if start >= 0 and end > start:
            try:
                value = json.loads(raw[start : end + 1])
                return value if isinstance(value, dict) else {}
            except Exception:
                return {}
        return {}


def score_answer(text: str, answer_groups: list[list[str]]) -> tuple[bool, list[str]]:
    """Return (all_groups_matched, missing_group_descriptions)."""
    normalized = re.sub(r"\s+", "", str(text or "")).casefold()
    missing: list[str] = []
    for group in answer_groups:
        if not any(
            re.sub(r"\s+", "", str(alt or "")).casefold() in normalized
            for alt in group
            if str(alt or "").strip()
        ):
            missing.append("|".join(str(alt) for alt in group))
    return (not missing, missing)


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(float(v) for v in values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * (pct / 100.0)
    lower = int(math.floor(rank))
    upper = int(math.ceil(rank))
    if lower == upper:
        return ordered[lower]
    weight = rank - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def decode_payload(event: dict[str, Any]) -> dict[str, Any]:
    payload = event.get("payload_json", event.get("payload"))
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except Exception:
            payload = {}
    return payload if isinstance(payload, dict) else {}


def bm25_tokenize(text: str) -> list[str]:
    return app_tokenize(str(text or ""))


class BM25Index:
    """Small exact BM25 (k1=1.5, b=0.75) with Chinese bigram tokenization."""

    def __init__(self, documents: list[str]) -> None:
        self.documents = [str(doc or "") for doc in documents]
        self.tokens = [bm25_tokenize(doc) for doc in self.documents]
        self.freqs = [Counter(tokens) for tokens in self.tokens]
        self.lengths = [len(tokens) or 1 for tokens in self.tokens]
        self.avgdl = (sum(self.lengths) / len(self.lengths)) if self.lengths else 1.0
        self.df: Counter[str] = Counter()
        for freq in self.freqs:
            self.df.update(freq.keys())
        self.n = len(self.documents)

    def scores(self, query: str) -> list[float]:
        query_tokens = list(dict.fromkeys(bm25_tokenize(query)))
        if not query_tokens or not self.n:
            return [0.0] * self.n
        k1, b = 1.5, 0.75
        result: list[float] = []
        for idx in range(self.n):
            freq = self.freqs[idx]
            length = self.lengths[idx]
            score = 0.0
            for token in query_tokens:
                tf = freq.get(token, 0)
                if not tf:
                    continue
                df = self.df.get(token, 0)
                idf = math.log(1.0 + (self.n - df + 0.5) / (df + 0.5))
                denom = tf + k1 * (1.0 - b + b * length / self.avgdl)
                score += idf * (tf * (k1 + 1.0)) / denom
            result.append(score)
        return result

    def search(self, query: str, top_k: int = 5) -> list[tuple[int, float]]:
        scored = self.scores(query)
        ranked = sorted(
            ((idx, float(score)) for idx, score in enumerate(scored) if score > 0.0),
            key=lambda pair: pair[1],
            reverse=True,
        )
        return ranked[:top_k]


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )


def append_notes(result: dict[str, Any], message: str) -> None:
    result.setdefault("notes", []).append(message)
