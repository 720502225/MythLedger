"""Exact REST + SSE API contract for MythLedger (SPEC_HARNESS §3)."""
from __future__ import annotations

import inspect
import json
import logging
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, Query, Request, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse

from app.api.schemas import (
    AskKPRequest,
    AskKPResponse,
    CompanionTurnRequest,
    CreateSessionResponse,
    SessionSettingsResponse,
    SessionView,
    SquadChatRequest,
    SquadChatResponse,
)
from app.harness.pipeline import PipelineError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1")

_SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}

_EVENT_ALIASES = {
    "stage": "stage_status",
    "dice": "dice_roll",
    "token": "narration_delta",
    "companion": "companion_speak",
    "actions": "action_cards",
    "done": "turn_complete",
}

_STATUS_BY_CODE = {
    "session_not_found": 404,
    "module_not_found": 404,
    "vault_not_found": 404,
    "debrief_locked": 403,
    "builtin_module": 403,
    "turn_in_progress": 409,
    "waiting_reaction": 409,
    "no_pending_reaction": 409,
    "not_enough_luck": 409,
    "session_ended": 409,
    "invalid_request": 422,
    "invalid_ruleset": 422,
    "rest_not_supported": 422,
    "not_enough_gold": 409,
    "different_rooms": 409,
    "companion_unavailable": 409,
    "not_companion_turn": 409,
    "not_player_turn": 409,
    "file_too_large": 413,
}

_MAX_MODULE_BYTES = 25 * 1024 * 1024


# ---------------------------------------------------------------------------
# App-state accessors
# ---------------------------------------------------------------------------
def _repo(request: Request) -> Any:
    repo = getattr(request.app.state, "repository", None)
    if repo is None:
        repo = getattr(request.app.state, "repo", None)
    if repo is None:
        raise PipelineError("Storage is not initialized.", code="storage_unavailable", status_code=503)
    return repo


def _pipeline(request: Request) -> Any:
    pipeline = getattr(request.app.state, "pipeline", None)
    if pipeline is None:
        raise PipelineError("Pipeline is not initialized.", code="pipeline_unavailable", status_code=503)
    return pipeline


def _settings(request: Request) -> Any:
    return getattr(request.app.state, "settings", None)


def _cache(request: Request) -> Any:
    return getattr(request.app.state, "cache", None)


async def _json_body(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception:
        return {}
    return body if isinstance(body, dict) else {}


def _attach_idempotency_header(body: dict[str, Any], request: Request) -> dict[str, Any]:
    """Accept the standard X-Idempotency-Key in addition to the JSON field."""

    key = (
        request.headers.get("x-idempotency-key")
        or request.headers.get("idempotency-key")
        or ""
    ).strip()
    if key and not body.get("client_request_id"):
        body["client_request_id"] = key
    return body


def _error(status: int, code: str, message: str, **extra: Any) -> JSONResponse:
    payload: dict[str, Any] = {"code": code, "message": message}
    payload.update(extra)
    return JSONResponse(status_code=status, content=payload)


def _status_for(code: str | None) -> int:
    if not code:
        return 500
    return _STATUS_BY_CODE.get(str(code), 422 if str(code).startswith("invalid") else 500)


def _iso(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _row_dict(row: Any, keys: tuple[str, ...]) -> dict[str, Any]:
    return {key: _iso(getattr(row, key, None)) for key in keys if hasattr(row, key)}


_SECRET_FIELD_RE = re.compile(
    r"^(?:api[_-]?key|llm[_-]?api[_-]?key|openai[_-]?api[_-]?key|secret[_-]?key|access[_-]?token|bearer[_-]?token)$",
    re.IGNORECASE,
)


def _strip_secret_fields(value: Any) -> Any:
    """Defence-in-depth: never persist key-like fields arriving in user payloads."""
    if isinstance(value, dict):
        return {
            str(key): _strip_secret_fields(item)
            for key, item in value.items()
            if not _SECRET_FIELD_RE.match(str(key))
        }
    if isinstance(value, list):
        return [_strip_secret_fields(item) for item in value]
    if isinstance(value, tuple):
        return [_strip_secret_fields(item) for item in value]
    return value


# Recursively stripped from every public memory / NPC / history view.  Keep
# this list broad: defence-in-depth even if a repository or pipeline sanitizer
# misses a newly introduced spoilery field name.
_PUBLIC_FORBIDDEN_KEYS = {
    "gm_only",
    "gm_truth",
    "gm_notes",
    "gm_notes_json",
    "gm_secret",
    "gm_private",
    "secret",
    "secrets",
    "secret_keywords",
    "dialogue_hooks",
    "private_ho",
    "ho",
    "ho_text",
    "ho_locked_text",
    "raw_text",
    "blueprint",
    "blueprint_json",
    "companion_monologues",
    "private_monologue",
    "private_monologues",
    "monologue",
    "monologues",
    "entity_only",
    "hidden_notes",
    "private_notes",
    "end_report_json",
    "ending_payload",
}

_PRIVATE_HISTORY_EVENT_TYPES = {
    "gm_only",
    "private_monologue",
    "private",
    "entity_only",
    "gm_note",
    "gm_truth",
    "internal",
    "system_private",
}


def _sanitize_public(value: Any) -> Any:
    """Recursively strip forbidden spoiler keys from a public API payload."""

    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for key, item in value.items():
            key_text = str(key)
            lowered = key_text.lower()
            if lowered in _PUBLIC_FORBIDDEN_KEYS or key_text.startswith("_"):
                continue
            sanitized[key_text] = _sanitize_public(item)
        return sanitized
    if isinstance(value, list):
        return [_sanitize_public(item) for item in value]
    if isinstance(value, tuple):
        return [_sanitize_public(item) for item in value]
    return value


def _as_plain_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        try:
            result = dump(mode="json")
            return result if isinstance(result, dict) else {}
        except Exception:
            return {}
    return {}


def _redact_history_text(
    text: Any,
    module_d: Any,
    state_d: Any,
) -> Any:
    """Defence-in-depth: mask still-locked secret tokens in public history."""

    if not isinstance(text, str) or not text or not module_d:
        return text
    try:
        from app.verifier import redact_epistemic_leak

        return redact_epistemic_leak(text, module_d, state_d or {})
    except Exception:
        return text


_HISTORY_METADATA_KEYS = {
    "id",
    "session_id",
    "turn_seq",
    "event_index",
    "event_type",
    "actor_id",
    "location_id",
    "visibility",
    "witness_ids",
    "witness_ids_json",
    "created_at",
    "ref",
}


def _redact_history_value(value: Any, module_d: Any, state_d: Any) -> Any:
    if isinstance(value, str):
        return _redact_history_text(value, module_d, state_d)
    if isinstance(value, dict):
        return {
            str(key): (
                item
                if str(key).lower() in _HISTORY_METADATA_KEYS
                else _redact_history_value(item, module_d, state_d)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_history_value(item, module_d, state_d) for item in value]
    return value


_NPC_PUBLIC_FIELDS = (
    "npc_id",
    "name",
    "role",
    "room_id",
    "status",
    "attitude",
    "is_dynamic",
    "description",
    "trust",
    "hp",
    "max_hp",
    "ac",
    "zone",
    "skills",
    "shop_items",
)


def _public_npc_view(raw: Any) -> dict[str, Any] | None:
    item = _as_plain_dict(raw)
    if not item:
        return None
    state = item.get("state_json")
    if not isinstance(state, dict):
        state = item.get("state")
    state_dict = _as_plain_dict(state)
    merged: dict[str, Any] = {}
    for key in _NPC_PUBLIC_FIELDS:
        if key in state_dict and state_dict.get(key) is not None:
            merged[key] = state_dict[key]
        elif key in item and item.get(key) is not None:
            merged[key] = item.get(key)
    for key in ("npc_id", "name", "role", "room_id", "status", "attitude"):
        value = item.get(key)
        if value not in (None, ""):
            merged[key] = value
    if "is_dynamic" in item:
        merged["is_dynamic"] = bool(item.get("is_dynamic"))
    npc_id = str(
        merged.get("npc_id")
        or state_dict.get("npc_id")
        or state_dict.get("actor_id")
        or item.get("id")
        or ""
    ).strip()
    if not npc_id:
        return None
    merged["npc_id"] = npc_id
    merged["name"] = str(merged.get("name") or npc_id)
    merged["role"] = str(merged.get("role") or "")
    merged["room_id"] = str(merged.get("room_id") or "")
    merged["status"] = str(merged.get("status") or "alive")
    merged["attitude"] = str(merged.get("attitude") or "neutral")
    merged["is_dynamic"] = bool(merged.get("is_dynamic", False))
    merged["description"] = str(merged.get("description") or "")
    shop_items = merged.get("shop_items")
    merged["shop_items"] = shop_items if isinstance(shop_items, list) else []
    clean = _sanitize_public(merged)
    public: dict[str, Any] = {
        key: clean[key] for key in _NPC_PUBLIC_FIELDS if key in clean
    }
    return public


def _normalize_npc_container(raw: Any) -> list[dict[str, Any]]:
    """Normalise a snapshot/list/dict of NPCs into public view dicts."""

    entries: list[dict[str, Any]] = []
    if isinstance(raw, dict):
        if not raw:
            return entries
        marker = {"npc_id", "actor_id", "name", "room_id", "status", "is_dynamic"}
        if any(key in raw for key in marker) and not all(
            isinstance(value, (dict, list)) for value in raw.values()
        ):
            entries = [raw]
        else:
            for key, value in raw.items():
                data = _as_plain_dict(value)
                if data and not data.get("npc_id") and not data.get("actor_id"):
                    data = {**data, "npc_id": str(key)}
                entries.append(data)
    elif isinstance(raw, (list, tuple)):
        entries = [_as_plain_dict(value) for value in raw]
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in entries:
        view = _public_npc_view(entry)
        if view is None:
            continue
        npc_id = view["npc_id"]
        if npc_id in seen:
            continue
        seen.add(npc_id)
        result.append(view)
    result.sort(key=lambda item: (0 if item.get("is_dynamic") else 1, item.get("npc_id") or ""))
    return result


def _public_memory_view(raw: Any) -> dict[str, Any] | None:
    item = _as_plain_dict(raw)
    if not item:
        return None
    memory: dict[str, Any] = {
        "id": item.get("id"),
        "turn_seq": int(item.get("turn_seq") or 0),
        "content": str(item.get("content") or ""),
        "tags": list(item.get("tags") or item.get("tags_json") or []),
        "created_at": _iso(item.get("created_at")),
    }
    if item.get("score") is not None:
        memory["score"] = item.get("score")
    return _sanitize_public(memory)


def _public_history_events(raw_events: Any) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for raw in raw_events or []:
        event = _as_plain_dict(raw)
        if not event:
            continue
        visibility = str(event.get("visibility") or "public").strip().lower()
        if visibility != "public":
            continue
        event_type = str(event.get("event_type") or "").strip().lower()
        if event_type in _PRIVATE_HISTORY_EVENT_TYPES:
            continue
        if any(token in event_type for token in ("private", "gm_only", "gm_truth")):
            continue
        events.append(_sanitize_public(event))
    return events


# ---------------------------------------------------------------------------
# Per-request LLM resolution (API keys are never logged or persisted)
# ---------------------------------------------------------------------------
def _llm_force_mock(mode: str, header_key: str, key: str | None, settings: Any) -> bool:
    """Decide real vs mock. An explicit browser real-mode + key overrides MOCK_LLM."""
    if mode == "mock":
        return True
    if mode in ("real", "live") and header_key:
        return False
    if header_key:
        return False
    return bool(
        (settings is not None and getattr(settings, "mock_llm", False)) or not key
    )


def _resolve_llm(request: Request, body: dict[str, Any] | None = None) -> Any:
    body = body or {}
    override_raw = body.get("llm_override")
    override = override_raw if isinstance(override_raw, dict) else {}
    settings = _settings(request)
    headers = request.headers
    mode = str(
        headers.get("x-llm-mode")
        or body.get("mode")
        or override.get("mode")
        or ""
    ).strip().lower()
    header_key = (
        headers.get("x-llm-api-key")
        or body.get("api_key")
        or override.get("api_key")
        or ""
    ).strip()
    key = header_key or getattr(settings, "llm_api_key", None)
    base_url = (
        headers.get("x-llm-base-url")
        or body.get("base_url")
        or override.get("base_url")
        or getattr(settings, "llm_base_url", None)
    )
    model = (
        headers.get("x-llm-model")
        or body.get("model")
        or override.get("model")
        or getattr(settings, "llm_model", None)
    )
    referee_model = (
        headers.get("x-llm-referee-model")
        or body.get("referee_model")
        or override.get("referee_model")
        or getattr(settings, "llm_referee_model", None)
    )
    force_mock = _llm_force_mock(mode, header_key, key, settings)
    try:
        from app.llm.client import build_llm_client

        return build_llm_client(
            api_key=key,
            base_url=base_url,
            model=model,
            referee_model=referee_model,
            force_mock=force_mock,
            # Routes already applied the final mock decision above; do not let
            # a global MOCK_LLM=True setting override an explicit real request.
            respect_settings_mock=False,
        )
    except Exception:
        from app.llm.mock_client import MockLLMClient

        return MockLLMClient(model=model, base_url=base_url, referee_model=referee_model)


# ---------------------------------------------------------------------------
# SSE / JSON bridge for pipeline generators
# ---------------------------------------------------------------------------
def _sse_frame(event: str, data: Any, event_id: str | None = None) -> str:
    payload = json.dumps({} if data is None else data, ensure_ascii=False, default=str)
    prefix = f"id: {event_id}\n" if event_id else ""
    return f"{prefix}event: {event}\ndata: {payload}\n\n"


def _frames_for(frame: dict[str, Any], event_id: str | None = None) -> list[str]:
    name = str(frame.get("event") or "message")
    data = frame.get("data")
    return [_sse_frame(name, data, event_id)]


async def _pipeline_http_response(
    generator: Any,
    request: Request,
    session_id: str | None = None,
    *,
    force_json: bool = False,
) -> Any:
    accept = str(request.headers.get("accept") or "").lower()
    wants_sse = "text/event-stream" in accept and not force_json

    if wants_sse:
        first = None
        try:
            first = await anext(generator)
        except StopAsyncIteration:
            first = None
        except PipelineError as exc:
            return JSONResponse(status_code=exc.status_code, content=exc.to_dict())
        except Exception as exc:
            return _error(500, "stream_failed", f"{type(exc).__name__}: {exc}"[:300])
        if isinstance(first, dict) and first.get("event") == "error":
            data = first.get("data") or {}
            try:
                await generator.aclose()
            except Exception:
                pass
            return JSONResponse(status_code=_status_for(data.get("code")), content=data)

        stream_epoch = int(time.time() * 1000)
        seq = 0

        def next_event_id() -> str:
            nonlocal seq
            seq += 1
            return f"{stream_epoch}-{seq}"

        async def emit(frame: dict[str, Any]) -> Any:
            event_id = next_event_id()
            for part in _frames_for(frame, event_id):
                yield part

        async def body() -> Any:
            try:
                if first is not None:
                    async for part in emit(first):
                        yield part
                async for frame in generator:
                    async for part in emit(frame):
                        yield part
            except Exception as exc:  # keep the stream well-formed
                logger.warning("SSE stream failed", exc_info=True)
                yield _sse_frame("error", {"code": "stream_failed", "message": str(exc)[:300]})
                yield _sse_frame("done", {"status": "error"})

        return StreamingResponse(
            body(), media_type="text/event-stream", headers=_SSE_HEADERS
        )

    frames: list[dict[str, Any]] = []
    try:
        async for frame in generator:
            frames.append(frame)
    except PipelineError as exc:
        return JSONResponse(status_code=exc.status_code, content=exc.to_dict())
    except Exception as exc:
        return _error(500, "turn_failed", f"{type(exc).__name__}: {exc}"[:300])
    error = next((frame for frame in frames if frame.get("event") == "error"), None)
    done = next((frame for frame in reversed(frames) if frame.get("event") == "done"), None)
    done_data = done.get("data") if isinstance(done, dict) else None
    if error is not None and (
        not isinstance(done_data, dict) or done_data.get("status") == "error"
    ):
        data = error.get("data") or {}
        return JSONResponse(status_code=_status_for(data.get("code")), content=data)
    if isinstance(done_data, dict):
        return JSONResponse(content=done_data)
    return JSONResponse(content={"events": [frame.get("event") for frame in frames]})


# ---------------------------------------------------------------------------
# Public sanitizers
# ---------------------------------------------------------------------------
def _public_module(row: Any) -> dict[str, Any]:
    blueprint = getattr(row, "blueprint_json", None) or {}
    audit = getattr(row, "audit_report_json", None) or {}
    module_id = str(getattr(row, "id", ""))
    companion_tpl = blueprint.get("companion_template")
    companion_name = ""
    companion_role = ""
    if isinstance(companion_tpl, dict):
        companion_name = str(companion_tpl.get("name") or "").strip()
        companion_role = str(companion_tpl.get("role") or "").strip()
    return {
        "id": module_id,
        "module_id": module_id,
        "title": str(getattr(row, "title", "")),
        "ruleset": str(getattr(row, "ruleset", "coc7e")),
        "teaser": str(getattr(row, "teaser", "") or blueprint.get("teaser", "")),
        "recommended_skills": list(getattr(row, "recommended_skills", None) or []),
        "estimated_turns": int(getattr(row, "estimated_turns", 12) or 12),
        "is_builtin": bool(getattr(row, "is_builtin", False)),
        "is_blind_import": bool(getattr(row, "is_blind_import", False)),
        "has_companion": bool(companion_tpl),
        "companion_name": companion_name,
        "companion_role": companion_role,
        "audit_summary": {
            "rooms_count": int(audit.get("rooms_count", 0) or 0),
            "clues_count": int(audit.get("clues_count", 0) or 0),
            "reachable_ok": bool(audit.get("reachable_ok", False)),
            "warnings": list(audit.get("warnings", []) or []),
        },
    }


def _vault_dict(row: Any) -> dict[str, Any]:
    return {
        "id": getattr(row, "id", None),
        "name": getattr(row, "name", ""),
        "ruleset": getattr(row, "ruleset", ""),
        "class_or_occupation": getattr(row, "class_or_occupation", ""),
        "sheet_json": getattr(row, "sheet_json", {}) or {},
        "sheet": getattr(row, "sheet_json", {}) or {},
        "chronicle_history_json": getattr(row, "chronicle_history_json", []) or [],
        "chronicle_history": getattr(row, "chronicle_history_json", []) or [],
        "created_at": _iso(getattr(row, "created_at", None)),
        "updated_at": _iso(getattr(row, "updated_at", None)),
    }


def _session_list_entry(row: Any, module_titles: dict[str, str]) -> dict[str, Any]:
    module_id = str(getattr(row, "module_id", ""))
    return {
        "session_id": getattr(row, "id", None),
        "id": getattr(row, "id", None),
        "module_id": module_id,
        "module_title": module_titles.get(module_id, module_id),
        "ruleset": getattr(row, "ruleset", ""),
        "status": getattr(row, "status", "active"),
        "current_turn": int(getattr(row, "current_turn", 0) or 0),
        "ending_id": getattr(row, "ending_id", None),
        "forked_from_session_id": getattr(row, "forked_from_session_id", None),
        "forked_at_turn": getattr(row, "forked_at_turn", None),
        "created_at": _iso(getattr(row, "created_at", None)),
        "updated_at": _iso(getattr(row, "updated_at", None)),
    }


# ===========================================================================
# Health-adjacent config + LLM connection test
# ===========================================================================
@router.post("/llm/test")
async def llm_test(request: Request):
    body = await _json_body(request)
    try:
        # Same resolution as every other route: a browser-supplied real key
        # overrides the server's MOCK_LLM default.
        client = _resolve_llm(request, body)
        result = await client.test_connection()
    except Exception as exc:
        return {
            "ok": False,
            "latency_ms": 0.0,
            "model_reply": "",
            "error": f"{type(exc).__name__}: {exc}"[:300],
        }
    payload = {
        "ok": bool(result.get("ok", False)),
        "latency_ms": result.get("latency_ms", 0.0),
        "model_reply": str(result.get("model_reply") or "")[:500],
    }
    if result.get("error"):
        payload["error"] = str(result.get("error"))[:300]
    return payload


# ===========================================================================
# Unified rules data helpers (full SRD/CoC + custom rulebooks)
# ===========================================================================
_BUILTIN_RULEBOOK_IDS = {"builtin_dnd5e_srd", "builtin_coc7e"}
_VALID_RULESETS = {"coc7e", "dnd5e"}


def _srd_data() -> Any:
    """Return ``app.rules.srd_data`` or ``None`` when unavailable mid-upgrade."""

    try:
        from app.rules import srd_data

        return srd_data
    except Exception:
        logger.warning("srd_data unavailable", exc_info=True)
        return None


def _safe_coverage() -> dict[str, Any]:
    srd = _srd_data()
    stats_fn = getattr(srd, "get_rulebook_coverage_stats", None)
    if callable(stats_fn):
        try:
            stats = stats_fn()
            if isinstance(stats, dict):
                return stats
        except Exception:
            logger.warning("Rulebook coverage stats failed", exc_info=True)
    return {"dnd5e": {}, "coc7e": {}, "total_entries": 0}


def _safe_list(name: str) -> list[Any]:
    """Call an optional ``srd_data.list_*`` accessor defensively."""

    srd = _srd_data()
    accessor = getattr(srd, name, None)
    if not callable(accessor):
        return []
    try:
        value = accessor()
    except Exception:
        logger.debug("srd_data.%s failed", name, exc_info=True)
        return []
    return list(value) if isinstance(value, (list, tuple)) else []


def _catalog_dict(ruleset: str) -> dict[str, Any]:
    srd = _srd_data()
    accessor = getattr(srd, "get_catalog", None)
    if not callable(accessor):
        return {}
    try:
        value = accessor(ruleset)
    except Exception:
        return {}
    return value if isinstance(value, dict) else {}


def _list_or_catalog(name: str, catalog: dict[str, Any], key: str) -> list[Any]:
    items = _safe_list(name)
    if items:
        return items
    value = catalog.get(key)
    return list(value) if isinstance(value, (list, tuple)) else []


def _plain_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        try:
            result = dump(mode="json")
            return result if isinstance(result, dict) else {}
        except Exception:
            return {}
    return {}


def _compact_text(value: Any, max_len: int = 240) -> str:
    if isinstance(value, (list, tuple)):
        raw = " ".join(str(item).strip() for item in value if str(item).strip())
    else:
        raw = str(value or "")
    cleaned = re.sub(r"\s+", " ", raw).strip()
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max(0, max_len - 1)].rstrip() + "…"


def _compact_components(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item).strip() for item in value if str(item).strip())
    return str(value or "").strip()


def _compact_spells(entries: list[Any]) -> list[dict[str, Any]]:
    """Return compact spell metadata with concise descriptions for UI inspection."""

    compact: list[dict[str, Any]] = []
    for entry in entries:
        data = _plain_dict(entry)
        if not data:
            continue
        classes = data.get("classes")
        zh_name = data.get("zh_name") or data.get("name_zh") or ""
        description = _compact_text(
            data.get("description") or data.get("desc") or "",
            max_len=240,
        )
        higher_level = _compact_text(
            data.get("higher_level") or data.get("at_higher_levels") or "",
            max_len=180,
        )
        compact.append(
            {
                "id": data.get("id")
                or data.get("spell_id")
                or data.get("index")
                or data.get("name")
                or "",
                "name": data.get("name") or "",
                "name_zh": zh_name,
                "zh_name": zh_name,
                "level": data.get("level"),
                "school": data.get("school"),
                "school_index": data.get("school_index"),
                "casting_time": data.get("casting_time") or "",
                "range": data.get("range") or "",
                "duration": str(data.get("duration") or ""),
                "components": _compact_components(data.get("components")),
                "description": description,
                "higher_level": higher_level,
                "concentration": bool(data.get("concentration", False)),
                "ritual": bool(data.get("ritual", False)),
                "classes": list(classes) if isinstance(classes, (list, tuple)) else [],
                "damage_dice": data.get("damage_dice"),
                "damage_type": data.get("damage_type"),
                "save_ability": data.get("save_ability"),
                "attack_type": data.get("attack_type"),
            }
        )
    return compact


def _normalize_dnd_races(
    races: list[Any], subraces: list[Any]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    norm_subraces: list[dict[str, Any]] = []
    subraces_by_parent: dict[str, list[dict[str, Any]]] = {}
    for raw_sub in subraces:
        sub = dict(_plain_dict(raw_sub))
        if not sub:
            continue
        bonuses = sub.get("ability_bonuses")
        sub["ability_bonuses"] = dict(bonuses) if isinstance(bonuses, dict) else {}
        parent = str(sub.get("parent_race") or "").strip().lower()
        sub["parent_race"] = parent
        norm_subraces.append(sub)
        if parent:
            subraces_by_parent.setdefault(parent, []).append(sub)

    norm_races: list[dict[str, Any]] = []
    for raw_race in races:
        race = dict(_plain_dict(raw_race))
        if not race:
            continue
        rid = str(race.get("id") or race.get("index") or race.get("name") or "").strip().lower()
        bonuses = race.get("ability_bonuses")
        race["ability_bonuses"] = dict(bonuses) if isinstance(bonuses, dict) else {}
        nested = race.get("subraces")
        if isinstance(nested, list) and nested:
            cleaned_nested: list[dict[str, Any]] = []
            for item in nested:
                item_d = dict(_plain_dict(item))
                if item_d:
                    ib = item_d.get("ability_bonuses")
                    item_d["ability_bonuses"] = dict(ib) if isinstance(ib, dict) else {}
                    cleaned_nested.append(item_d)
            race["subraces"] = cleaned_nested
        else:
            race["subraces"] = list(subraces_by_parent.get(rid, []))
        norm_races.append(race)
    return norm_races, norm_subraces


def _normalize_coc_occupations(occupations: list[Any]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for raw in occupations:
        entry = dict(_plain_dict(raw))
        if not entry:
            continue
        formula = str(
            entry.get("skill_points_formula")
            or entry.get("formula")
            or "EDU*4"
        ).strip()
        entry["formula"] = formula
        entry["skill_points_formula"] = formula
        skills = entry.get("occupation_skills")
        if isinstance(skills, dict):
            entry["occupation_skills"] = list(skills.keys())
        elif isinstance(skills, (list, tuple)):
            entry["occupation_skills"] = [str(s).strip() for s in skills if str(s).strip()]
        else:
            entry["occupation_skills"] = []
        if "credit_rating" not in entry or entry["credit_rating"] is None:
            entry["credit_rating"] = [10, 50]
        normalized.append(entry)
    return normalized


def _load_coc_json(filename: str) -> dict[str, Any]:
    try:
        path = Path(__file__).resolve().parents[1] / "rules" / "data" / filename
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _coc_compendium() -> dict[str, Any]:
    """Prefer the shared accessor, then fall back to bundled JSON files."""

    srd = _srd_data()
    accessor = getattr(srd, "get_coc_compendium", None)
    if callable(accessor):
        try:
            data = accessor()
            if isinstance(data, dict) and data:
                return data
        except Exception:
            logger.debug("get_coc_compendium failed", exc_info=True)
    data = _load_coc_json("coc7e_compendium.json")
    if data:
        return data
    return _load_coc_json("coc7e_rules.json")


def _coc_collection(
    compendium: dict[str, Any], accessor_name: str, *keys: str
) -> list[Any]:
    srd = _srd_data()
    accessor = getattr(srd, accessor_name, None)
    if callable(accessor):
        try:
            value = accessor()
            if isinstance(value, (list, tuple)):
                return list(value)
        except Exception:
            logger.debug("srd_data.%s failed", accessor_name, exc_info=True)
    containers: list[dict[str, Any]] = [compendium]
    for nested_key in ("compendium", "data", "coc7e"):
        nested = compendium.get(nested_key)
        if isinstance(nested, dict):
            containers.append(nested)
    for container in containers:
        for key in keys:
            value = container.get(key)
            if isinstance(value, (list, tuple)):
                return list(value)
    return []


def _table_list(value: Any) -> list[Any]:
    if isinstance(value, (list, tuple)):
        return list(value)
    if isinstance(value, dict):
        return [
            {"roll": str(key), "text": entry}
            for key, entry in sorted(value.items(), key=lambda item: str(item[0]))
        ]
    return []


def _coc_madness(
    compendium: dict[str, Any], accessor_name: str, *keys: str
) -> list[Any]:
    srd = _srd_data()
    accessor = getattr(srd, accessor_name, None)
    if callable(accessor):
        try:
            value = accessor()
            if isinstance(value, (list, tuple)):
                return list(value)
        except Exception:
            logger.debug("srd_data.%s failed", accessor_name, exc_info=True)
    containers: list[dict[str, Any]] = [compendium]
    for nested_key in ("madness", "tables", "data", "compendium"):
        nested = compendium.get(nested_key)
        if isinstance(nested, dict):
            containers.append(nested)
    for container in containers:
        for key in keys:
            value = container.get(key)
            if value:
                return _table_list(value)
    # Last resort: the always-bundled core catalog carries both 1d10 tables.
    fallback = _load_coc_json("coc7e_rules.json")
    for key in keys:
        value = fallback.get(key)
        if value:
            return _table_list(value)
    return []


async def _refresh_rulebook_index(repo: Any) -> None:
    """Rebuild the in-memory BM25 custom-chunk index from persisted chunks."""

    srd = _srd_data()
    if srd is None:
        return
    clear_fn = getattr(srd, "clear_custom_chunks", None)
    register_fn = getattr(srd, "register_custom_chunks", None)
    if not callable(clear_fn) or not callable(register_fn):
        return
    try:
        clear_fn()
        from app.memory.repository import rulebook_chunk_to_dict

        rows = await repo.list_rulebook_chunks()
        register_fn([rulebook_chunk_to_dict(row) for row in rows])
    except Exception:
        logger.warning("Rulebook search index refresh failed", exc_info=True)


# ===========================================================================
# Rulebook shelf: built-in coverage + imported custom rulebooks
# ===========================================================================
@router.get("/rulebooks")
async def list_rulebooks(request: Request):
    coverage = _safe_coverage()
    dnd_counts = coverage.get("dnd5e") if isinstance(coverage.get("dnd5e"), dict) else {}
    coc_counts = coverage.get("coc7e") if isinstance(coverage.get("coc7e"), dict) else {}
    entries: list[dict[str, Any]] = [
        {
            "rulebook_id": "builtin_dnd5e_srd",
            "title": "D&D 5e SRD 5.1 完整版",
            "ruleset": "dnd5e",
            "source_type": "builtin",
            "filename": "",
            "page_count": 0,
            "chunk_count": 0,
            "char_count": 0,
            "chapters": [],
            "created_at": None,
            "builtin": True,
            "counts": dnd_counts,
        },
        {
            "rulebook_id": "builtin_coc7e",
            "title": "CoC 7e 完整规则与查表",
            "ruleset": "coc7e",
            "source_type": "builtin",
            "filename": "",
            "page_count": 0,
            "chunk_count": 0,
            "char_count": 0,
            "chapters": [],
            "created_at": None,
            "builtin": True,
            "counts": coc_counts,
        },
    ]

    repo = None
    try:
        repo = _repo(request)
        rows = await repo.list_rulebooks()
    except PipelineError:
        rows = []
    except Exception:
        logger.warning("Rulebook listing failed", exc_info=True)
        rows = []
    for row in rows:
        converter = getattr(repo, "rulebook_row_to_dict", None)
        data = converter(row) if callable(converter) else {}
        if not isinstance(data, dict) or not data:
            data = {
                "rulebook_id": str(getattr(row, "rulebook_id", "") or ""),
                "title": str(getattr(row, "title", "") or ""),
                "ruleset": str(getattr(row, "ruleset", "") or ""),
                "source_type": str(getattr(row, "source_type", "") or ""),
                "filename": str(getattr(row, "filename", "") or ""),
                "page_count": int(getattr(row, "page_count", 0) or 0),
                "chunk_count": int(getattr(row, "chunk_count", 0) or 0),
                "char_count": int(getattr(row, "char_count", 0) or 0),
                "chapters": [],
                "created_at": _iso(getattr(row, "created_at", None)),
                "builtin": False,
            }
        data["builtin"] = False
        data["counts"] = {
            "chunk_count": int(data.get("chunk_count", 0) or 0),
            "char_count": int(data.get("char_count", 0) or 0),
            "page_count": int(data.get("page_count", 0) or 0),
        }
        entries.append(data)
    return {"rulebooks": entries, "coverage": coverage, "count": len(entries)}


@router.post("/rulebooks/import")
async def import_rulebook(
    request: Request,
    file: UploadFile = File(...),
    ruleset: str = Form("coc7e"),
    title: str = Form(""),
):
    try:
        from app.rules import rulebook_importer as importer
    except Exception as exc:
        logger.exception("Rulebook importer unavailable")
        return _error(500, "importer_unavailable", f"{type(exc).__name__}: {exc}"[:300])

    max_bytes = int(getattr(importer, "MAX_RULEBOOK_BYTES", 25 * 1024 * 1024))
    try:
        data = await file.read(max_bytes + 1)
    except Exception as exc:
        return _error(422, "upload_failed", f"读取上传文件失败：{str(exc)[:200]}")
    if len(data) > max_bytes:
        return _error(
            413, "file_too_large", "规则书文件超过 25MB 上限，请拆分后再导入。"
        )
    filename = str(getattr(file, "filename", "") or "rulebook.txt")
    try:
        meta, chunks = importer.parse_rulebook(
            filename, data, ruleset, title or None
        )
    except getattr(importer, "RulebookImportError", ValueError) as exc:
        code = str(getattr(exc, "code", "invalid_rulebook") or "invalid_rulebook")
        message = str(getattr(exc, "message", None) or exc or "规则书解析失败")
        status = 413 if code == "file_too_large" else 422
        return _error(status, code, message)
    except Exception as exc:
        logger.exception("Rulebook parse failed")
        return _error(
            422, "parse_failed", f"{type(exc).__name__}: {exc}"[:300]
        )

    try:
        repo = _repo(request)
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message)
    try:
        row = await repo.save_rulebook(meta, chunks)
    except Exception as exc:
        logger.exception("Rulebook save failed")
        return _error(
            500, "rulebook_save_failed", f"{type(exc).__name__}: {exc}"[:300]
        )
    await _refresh_rulebook_index(repo)

    sample_chapters: list[str] = []
    for chapter in list(meta.get("chapters") or []):
        text = str(chapter or "").strip()
        if text and text not in sample_chapters:
            sample_chapters.append(text)
        if len(sample_chapters) >= 5:
            break
    return {
        "rulebook_id": str(getattr(row, "rulebook_id", "") or meta.get("rulebook_id", "")),
        "title": str(getattr(row, "title", "") or meta.get("title", "")),
        "ruleset": str(getattr(row, "ruleset", "") or meta.get("ruleset", "")),
        "page_count": int(getattr(row, "page_count", 0) or meta.get("page_count", 0) or 0),
        "chunk_count": int(getattr(row, "chunk_count", 0) or len(chunks)),
        "char_count": int(getattr(row, "char_count", 0) or meta.get("char_count", 0) or 0),
        "sample_chapters": sample_chapters,
    }


@router.delete("/rulebooks/{rulebook_id}")
async def delete_rulebook(rulebook_id: str, request: Request):
    cleaned = str(rulebook_id or "").strip()
    if not cleaned:
        return _error(404, "rulebook_not_found", "规则书不存在。")
    if cleaned in _BUILTIN_RULEBOOK_IDS or cleaned.startswith("builtin"):
        return _error(403, "builtin_rulebook", "内置规则书不可删除")
    try:
        repo = _repo(request)
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message)
    try:
        existing = await repo.get_rulebook(cleaned)
    except Exception as exc:
        logger.exception("Rulebook lookup failed")
        return _error(
            500, "rulebook_lookup_failed", f"{type(exc).__name__}: {exc}"[:300]
        )
    if existing is None:
        return _error(404, "rulebook_not_found", "规则书不存在或已删除。")
    try:
        deleted = await repo.delete_rulebook(cleaned)
    except Exception as exc:
        logger.exception("Rulebook delete failed")
        return _error(
            500, "rulebook_delete_failed", f"{type(exc).__name__}: {exc}"[:300]
        )
    if not deleted:
        return _error(404, "rulebook_not_found", "规则书不存在或已删除。")
    await _refresh_rulebook_index(repo)
    return {"deleted": True, "rulebook_id": cleaned}


# ===========================================================================
# Unified full-rules catalog + search (built-in + imported custom chunks)
# ===========================================================================
@router.get("/rules/catalog")
async def unified_rules_catalog(ruleset: str = Query(...)):
    normalized = str(ruleset or "").strip().lower()
    if normalized not in _VALID_RULESETS:
        return _error(404, "unknown_ruleset", "ruleset must be coc7e or dnd5e")
    coverage = _safe_coverage()
    if normalized == "dnd5e":
        catalog = _catalog_dict("dnd5e")
        raw_races = _list_or_catalog("list_dnd_races", catalog, "races")
        raw_subraces = _list_or_catalog("list_dnd_subraces", catalog, "subraces")
        races, subraces = _normalize_dnd_races(raw_races, raw_subraces)
        point_buy_costs = catalog.get("point_buy_costs") or {
            "8": 0,
            "9": 1,
            "10": 2,
            "11": 3,
            "12": 4,
            "13": 5,
            "14": 7,
            "15": 9,
        }
        return {
            "ruleset": "dnd5e",
            "system": "Dungeons & Dragons 5th Edition (SRD 5.1)",
            "source": "D&D 5e SRD 5.1",
            "classes": _list_or_catalog("list_dnd_classes", catalog, "classes"),
            "races": races,
            "subraces": subraces,
            "point_buy_costs": point_buy_costs,
            "spells": _compact_spells(
                _list_or_catalog("list_dnd_spells", catalog, "spells")
            ),
            "conditions": _list_or_catalog(
                "list_dnd_conditions", catalog, "conditions"
            ),
            "skills": _list_or_catalog("list_dnd_skills", catalog, "skills"),
            "equipment": _list_or_catalog(
                "list_dnd_equipment", catalog, "equipment"
            ),
            "magic_items": _list_or_catalog(
                "list_dnd_magic_items", catalog, "magic_items"
            ),
            "rule_sections": _list_or_catalog(
                "list_dnd_rule_sections", catalog, "rule_sections"
            ),
            "coverage": coverage.get("dnd5e")
            if isinstance(coverage.get("dnd5e"), dict)
            else {},
        }

    compendium = _coc_compendium()
    return {
        "ruleset": "coc7e",
        "system": "Call of Cthulhu 7th Edition",
        "source": "CoC 7e 完整规则与查表",
        "occupations": _normalize_coc_occupations(
            _coc_collection(
                compendium, "list_coc_occupations", "occupations", "occupation"
            )
        ),
        "skills": _coc_collection(compendium, "list_coc_skills", "skills"),
        "weapons": _coc_collection(compendium, "list_coc_weapons", "weapons"),
        "armor": _coc_collection(
            compendium, "list_coc_armor", "armor", "armors", "armours"
        ),
        "items": _coc_collection(
            compendium, "list_coc_items", "items", "equipment"
        ),
        "monsters": _coc_collection(
            compendium, "list_coc_monsters", "monsters", "bestiary"
        ),
        "spells": _coc_collection(
            compendium, "list_coc_spells", "mythos_spells", "spells"
        ),
        "age_modifiers": _coc_collection(
            compendium, "list_coc_age_modifiers", "age_modifiers"
        ),
        "rule_sections": _coc_collection(
            compendium,
            "list_coc_rule_sections",
            "rule_sections",
            "rules",
            "sections",
        ),
        "realtime_madness_1d10": _coc_madness(
            compendium,
            "get_coc_realtime_madness",
            "realtime_madness_1d10",
            "realtime_1d10",
            "realtime_madness",
            "madness_realtime",
            "realtime",
        ),
        "summary_madness_1d10": _coc_madness(
            compendium,
            "get_coc_summary_madness",
            "summary_madness_1d10",
            "summary_1d10",
            "summary_madness",
            "madness_summary",
            "summary",
        ),
        "coverage": coverage.get("coc7e")
        if isinstance(coverage.get("coc7e"), dict)
        else {},
    }


@router.get("/rules/search")
async def unified_rules_search(
    ruleset: str = "",
    q: str = "",
    category: str = "all",
    limit: int = 20,
):
    query = str(q or "").strip()
    try:
        limit = max(1, min(int(limit or 20), 50))
    except (TypeError, ValueError):
        limit = 20
    category = str(category or "all").strip() or "all"

    normalized: str | None = None
    raw_ruleset = str(ruleset or "").strip().lower()
    if raw_ruleset:
        srd = _srd_data()
        normalizer = getattr(srd, "normalize_ruleset", None)
        if callable(normalizer):
            try:
                normalized = str(normalizer(raw_ruleset) or raw_ruleset).lower()
            except Exception:
                normalized = raw_ruleset
        else:
            normalized = raw_ruleset

    if not query:
        return {
            "query": "",
            "ruleset": normalized,
            "category": category,
            "count": 0,
            "results": [],
        }

    results: list[dict[str, Any]] = []
    srd = _srd_data()
    search_fn = getattr(srd, "search_rules", None)
    try:
        if callable(search_fn):
            found = search_fn(
                query, ruleset=normalized, category=category, limit=limit
            )
        else:
            legacy = getattr(srd, "search_srd", None)
            found = (
                legacy(query, ruleset=normalized, top_k=limit)
                if callable(legacy)
                else []
            )
    except Exception:
        logger.warning("Unified rules search failed", exc_info=True)
        found = []
    if isinstance(found, (list, tuple)):
        for item in found:
            if isinstance(item, dict):
                results.append(item)
            else:
                results.append({"title": "", "details": str(item)})
    return {
        "query": query,
        "ruleset": normalized,
        "category": category,
        "count": len(results[:limit]),
        "results": results[:limit],
    }
# ===========================================================================
# Rules catalog / deterministic derivation
# ===========================================================================
@router.get("/rules/{ruleset}/catalog")
async def rules_catalog(ruleset: str):
    normalized = str(ruleset or "").lower()
    if normalized not in {"coc7e", "dnd5e"}:
        return _error(404, "unknown_ruleset", "ruleset must be coc7e or dnd5e")
    try:
        from app.rules import get_catalog

        catalog = get_catalog(normalized)
        if not isinstance(catalog, dict):
            return {"ruleset": normalized}
        enriched = dict(catalog)
        if normalized == "coc7e":
            compendium = _coc_compendium()
            if not enriched.get("monsters"):
                enriched["monsters"] = _coc_collection(
                    compendium, "list_coc_monsters", "monsters", "bestiary"
                )
            if not enriched.get("spells"):
                enriched["spells"] = _coc_collection(
                    compendium, "list_coc_spells", "mythos_spells", "spells"
                )
            if not enriched.get("age_modifiers"):
                enriched["age_modifiers"] = _coc_collection(
                    compendium, "list_coc_age_modifiers", "age_modifiers"
                )
        elif normalized == "dnd5e" and isinstance(enriched.get("spells"), list):
            enriched["spells"] = [
                {
                    **spell,
                    "description": _compact_text(
                        spell.get("description") or spell.get("desc") or "", max_len=240
                    ),
                }
                if isinstance(spell, dict)
                else spell
                for spell in enriched["spells"]
            ]
        return enriched
    except Exception as exc:
        logger.exception("Catalog lookup failed")
        return _error(500, "catalog_failed", str(exc)[:300])


@router.post("/rules/{ruleset}/derive")
async def rules_derive(ruleset: str, request: Request):
    normalized = str(ruleset or "").lower()
    if normalized not in {"coc7e", "dnd5e"}:
        return _error(404, "unknown_ruleset", "ruleset must be coc7e or dnd5e")
    body = await _json_body(request)
    if not body:
        return _error(422, "invalid_character", "request body must be a character payload object")
    try:
        from app.rules import derive_character

        result = derive_character(normalized, body)
        if not isinstance(result, dict) or not result:
            return _error(422, "invalid_character", "character payload could not be derived")
        return result
    except Exception as exc:
        return _error(422, "invalid_character", str(exc)[:400])


# ===========================================================================
# Modules
# ===========================================================================
@router.get("/modules")
async def list_modules(request: Request):
    try:
        rows = await _repo(request).list_modules()
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message)
    return [_public_module(row) for row in rows]


@router.post("/modules/import")
async def import_module(
    request: Request,
    file: UploadFile = File(...),
    ruleset: str = Form("coc7e"),
    title: str | None = Form(None),
):
    filename = str(file.filename or "module.md")
    lowered = filename.lower()
    if not any(lowered.endswith(ext) for ext in (".md", ".txt", ".pdf")):
        return _error(422, "unsupported_file", "仅支持 .md / .txt / .pdf 模组文件")
    normalized_ruleset = str(ruleset or "").lower()
    if normalized_ruleset not in {"coc7e", "dnd5e"}:
        return _error(422, "invalid_ruleset", "ruleset 必须是 coc7e 或 dnd5e")
    try:
        data = await file.read(_MAX_MODULE_BYTES + 1)
    except Exception as exc:
        return _error(422, "upload_failed", str(exc)[:300])
    if len(data) > _MAX_MODULE_BYTES:
        return _error(
            413, "file_too_large", "模组文件超过 25MB 上限，请精简后再导入。"
        )
    if not data:
        return _error(422, "empty_file", "上传文件为空")
    llm = _resolve_llm(request)
    try:
        from app.modules.compiler import compile_module, public_preview
        from app.modules.schema import module_to_dict

        blueprint, audit = await compile_module(
            data, filename, normalized_ruleset, title or None, llm=llm
        )
        blueprint_dict = module_to_dict(blueprint)
        blueprint_dict["is_blind_import"] = True
        audit_dict = (
            audit.model_dump(mode="json")
            if hasattr(audit, "model_dump")
            else (dict(audit) if isinstance(audit, dict) else {})
        )
        blueprint_dict["audit_report_json"] = audit_dict
        saved = await _repo(request).seed_module(blueprint_dict, is_builtin=False)
        preview = public_preview(blueprint, audit)
        preview["is_blind_import"] = True
        if not preview.get("id"):
            preview["id"] = getattr(saved, "id", blueprint_dict.get("id"))
        return preview
    except ValueError as exc:
        return _error(422, "compile_failed", str(exc)[:600])
    except Exception as exc:
        logger.exception("Blind module import failed")
        return _error(500, "import_failed", f"{type(exc).__name__}: {exc}"[:400])


@router.delete("/modules/{module_id}")
async def delete_module(module_id: str, request: Request):
    cleaned = str(module_id or "").strip()
    if not cleaned:
        return _error(404, "module_not_found", "模组不存在。")
    try:
        repo = _repo(request)
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message)
    existing = await repo.get_module(cleaned)
    if existing is None:
        return _error(404, "module_not_found", "模组不存在或已删除。")
    if bool(getattr(existing, "is_builtin", False)):
        return _error(403, "builtin_module", "内置模组不可删除。")
    try:
        deleted = await repo.delete_module(cleaned)
    except PermissionError as exc:
        return _error(403, "builtin_module", str(exc) or "内置模组不可删除。")
    except Exception as exc:
        logger.exception("Module delete failed")
        return _error(500, "module_delete_failed", f"{type(exc).__name__}: {exc}"[:300])
    if not deleted:
        return _error(404, "module_not_found", "模组不存在或已删除。")
    return {"deleted": True, "module_id": cleaned}


# ===========================================================================
# Drafts (auto-save)
# ===========================================================================
@router.get("/drafts/{draft_id}")
async def get_draft(draft_id: str, request: Request):
    payload = None
    try:
        payload = await _repo(request).get_draft(draft_id)
    except Exception:
        logger.debug("Draft read failed", exc_info=True)
    if payload is None:
        return {"draft_id": draft_id, "payload": {}, "updated_at": None}
    return {"draft_id": draft_id, "payload": payload, "updated_at": None}


@router.put("/drafts/{draft_id}")
async def put_draft(draft_id: str, request: Request):
    body = await _json_body(request)
    if isinstance(body, dict) and set(body.keys()) == {"payload"} and isinstance(body["payload"], dict):
        payload = body["payload"]
    else:
        payload = body if isinstance(body, dict) else {}
    payload = _strip_secret_fields(payload)
    try:
        saved = await _repo(request).save_draft(draft_id, payload)
    except Exception as exc:
        return _error(500, "draft_save_failed", str(exc)[:300])
    return {
        "draft_id": draft_id,
        "payload": saved if isinstance(saved, dict) else payload,
        "updated_at": datetime.now(UTC).isoformat(),
    }


# ===========================================================================
# Character vault
# ===========================================================================
@router.get("/vault")
async def list_vault(request: Request):
    try:
        rows = await _repo(request).list_characters()
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message)
    return [_vault_dict(row) for row in rows]


@router.post("/vault")
async def save_vault(request: Request):
    body = await _json_body(request)
    if not body:
        return _error(422, "invalid_vault", "request body must not be empty")
    cleaned = _strip_secret_fields(body)
    if isinstance(cleaned, dict) and not cleaned.get("id") and cleaned.get("vault_id"):
        cleaned["id"] = cleaned["vault_id"]
    try:
        row = await _repo(request).create_character(cleaned)
    except Exception as exc:
        return _error(422, "vault_save_failed", str(exc)[:400])
    return _vault_dict(row)


@router.delete("/vault/{character_id}")
async def delete_vault(character_id: str, request: Request):
    cleaned = str(character_id or "").strip()
    if not cleaned:
        return _error(404, "vault_not_found", "角色档案不存在。")
    try:
        repo = _repo(request)
        deleted = await repo.delete_vault_entry(cleaned)
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message)
    except Exception as exc:
        logger.exception("Vault delete failed")
        return _error(500, "vault_delete_failed", f"{type(exc).__name__}: {exc}"[:300])
    if not deleted:
        return _error(404, "vault_not_found", "角色档案不存在或已删除。")
    return {"deleted": True, "id": cleaned}


# ===========================================================================
# Sessions
# ===========================================================================
@router.get("/sessions")
async def list_sessions(request: Request, limit: int = 20):
    repo = _repo(request)
    try:
        rows = await repo.list_sessions(limit=max(1, min(int(limit or 20), 100)))
        modules = await repo.list_modules()
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message)
    titles = {str(getattr(module, "id", "")): str(getattr(module, "title", "")) for module in modules}
    return [_session_list_entry(row, titles) for row in rows]


@router.post("/sessions", response_model=CreateSessionResponse)
async def create_session(request: Request):
    body = await _json_body(request)
    module_id = str(body.get("module_id") or "").strip()
    character_sheet = (
        body.get("character_sheet")
        or body.get("sheet")
        or body.get("character")
    )
    if not module_id:
        return _error(422, "invalid_request", "module_id is required")
    if not isinstance(character_sheet, dict) or not character_sheet:
        return _error(422, "invalid_request", "character_sheet is required")
    seed = body.get("seed")
    if seed is not None:
        try:
            seed = int(seed)
        except (TypeError, ValueError):
            seed = None
    gm_style = body.get("gm_style", "group_kp")
    gm_style = str(gm_style or "group_kp").strip().lower()
    if gm_style not in {"group_kp", "tabletop_crisp"}:
        return _error(
            422,
            "invalid_gm_style",
            "gm_style 必须是 group_kp 或 tabletop_crisp。",
        )
    companion_enabled = bool(
        body.get("companion_enabled", body.get("enable_companion", True))
    )
    try:
        result = await _pipeline(request).create_session(
            module_id,
            character_sheet,
            vault_id=body.get("vault_id"),
            seed=seed,
            enable_companion=companion_enabled,
            companion_enabled=companion_enabled,
            allow_reaction_pause=bool(body.get("allow_reaction_pause", True)),
            gm_style=gm_style,
            llm=_resolve_llm(request),
        )
        return result
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message, **(exc.extra or {}))
    except Exception as exc:
        logger.exception("Session creation failed")
        return _error(500, "session_create_failed", f"{type(exc).__name__}: {exc}"[:400])


@router.get("/sessions/{session_id}", response_model=SessionView)
async def get_session(session_id: str, request: Request):
    try:
        view = await _pipeline(request).build_session_view(session_id)
        payload = dict(view) if isinstance(view, dict) else {}
        repo = _repo(request)
        try:
            payload["history"] = await repo.get_public_turn_history(session_id, limit=100)
        except Exception:
            logger.debug("Public turn history lookup failed", exc_info=True)
            payload.setdefault("history", [])
        if "player_vault_id" not in payload or not payload.get("opening_narration"):
            try:
                session_row = await repo.get_session(session_id)
                if session_row is not None:
                    payload.setdefault("player_vault_id", getattr(session_row, "player_vault_id", None))
                    if not payload.get("opening_narration"):
                        module_row = await repo.get_module(getattr(session_row, "module_id", ""))
                        blueprint = getattr(module_row, "blueprint_json", None) or {}
                        opening = str(blueprint.get("opening_narration") or "").strip()
                        if opening:
                            payload["opening_narration"] = opening
            except Exception:
                logger.debug("Session metadata enrichment failed", exc_info=True)
        return payload
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message)
    except Exception as exc:
        logger.exception("Session view failed")
        return _error(500, "session_view_failed", f"{type(exc).__name__}: {exc}"[:300])


@router.patch(
    "/sessions/{session_id}/settings", response_model=SessionSettingsResponse
)
async def patch_session_settings(session_id: str, request: Request):
    body = await _json_body(request)
    gm_style = str(body.get("gm_style") or "").strip().lower()
    if gm_style not in {"group_kp", "tabletop_crisp"}:
        return _error(
            422,
            "invalid_gm_style",
            "gm_style 必须是 group_kp 或 tabletop_crisp。",
        )
    try:
        view = await _pipeline(request).update_session_settings(
            session_id, gm_style=gm_style
        )
        return view
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message, **(exc.extra or {}))
    except Exception as exc:
        logger.exception("Session settings update failed")
        return _error(500, "session_settings_failed", f"{type(exc).__name__}: {exc}"[:300])


@router.delete("/sessions/{session_id}")
async def delete_session(session_id: str, request: Request):
    cleaned = str(session_id or "").strip()
    if not cleaned:
        return _error(404, "session_not_found", "存档不存在。")
    try:
        repo = _repo(request)
        deleted = await repo.delete_session(cleaned)
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message)
    except Exception as exc:
        logger.exception("Session delete failed")
        return _error(500, "session_delete_failed", f"{type(exc).__name__}: {exc}"[:300])
    if not deleted:
        return _error(404, "session_not_found", "存档不存在或已删除。")
    cache = _cache(request)
    if cache is not None:
        try:
            await cache.delete_view(cleaned)
        except Exception:
            logger.debug("Session view cache delete failed", exc_info=True)
    return {"deleted": True, "session_id": cleaned}


@router.post("/sessions/{session_id}/rest")
async def rest_session(session_id: str, request: Request):
    body = await _json_body(request)
    kind = str(body.get("kind") or "short").strip().lower()
    if kind not in {"short", "long"}:
        return _error(422, "invalid_request", "kind 必须是 short 或 long。")
    hit_dice = body.get("hit_dice")
    if hit_dice is not None:
        try:
            hit_dice = max(0, int(hit_dice))
        except (TypeError, ValueError):
            return _error(422, "invalid_request", "hit_dice 必须是整数。")
    seed = body.get("seed")
    if seed is not None:
        try:
            seed = int(seed)
        except (TypeError, ValueError):
            seed = None
    try:
        repo = _repo(request)
        session_row = await repo.get_session(session_id)
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message)
    if session_row is None:
        return _error(404, "session_not_found", f"session {session_id!r} not found")
    if str(getattr(session_row, "status", "")) == "ended":
        return _error(409, "session_ended", "本局已经结团，无法再进行休整。")
    if str(getattr(session_row, "status", "")) == "waiting_reaction":
        return _error(409, "waiting_reaction", "请先完成当前挂起的检定抉择。")
    if str(getattr(session_row, "ruleset", "")).lower() != "dnd5e":
        return _error(422, "rest_not_supported", "短休与长休仅适用于 D&D 5e 规则集。")

    pipeline = _pipeline(request)
    rest_fn = getattr(pipeline, "rest_session", None)
    if not callable(rest_fn):
        return _error(501, "rest_unavailable", "休整流程尚未启用。")
    try:
        sig = inspect.signature(rest_fn)
        kwargs: dict[str, Any] = {}
        if hit_dice is not None and ("hit_dice" in sig.parameters or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())):
            kwargs["hit_dice"] = hit_dice
        if seed is not None and ("seed" in sig.parameters or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())):
            kwargs["seed"] = seed
        result = await rest_fn(session_id, kind, **kwargs)
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message, **(exc.extra or {}))
    except Exception as exc:
        logger.exception("Rest session failed")
        return _error(500, "rest_failed", f"{type(exc).__name__}: {exc}"[:400])

    if isinstance(result, dict):
        payload = dict(result)
        if isinstance(payload.get("session"), dict):
            session_view = dict(payload["session"])
            try:
                session_view["history"] = await repo.get_public_turn_history(session_id, limit=100)
            except Exception:
                session_view.setdefault("history", [])
            payload["session"] = session_view
        return payload
    return {"status": "ok", "kind": kind}


@router.post("/sessions/{session_id}/turns")
async def post_turn(session_id: str, request: Request):
    body = _attach_idempotency_header(await _json_body(request), request)
    seed = body.get("seed")
    if seed is not None:
        try:
            seed = int(seed)
        except (TypeError, ValueError):
            seed = None
    try:
        generator = _pipeline(request).stream_turn(
            session_id, body, llm=_resolve_llm(request), seed=seed
        )
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message, **(exc.extra or {}))
    return await _pipeline_http_response(generator, request, session_id=session_id)


@router.post("/sessions/{session_id}/squad-chat", response_model=SquadChatResponse)
async def post_squad_chat(session_id: str, request: Request):
    raw_body = await _json_body(request)
    try:
        payload = SquadChatRequest.model_validate(raw_body)
    except Exception:
        return _error(422, "invalid_request", "message is required")
    message = str(payload.message or "").strip()
    if not message:
        return _error(422, "invalid_request", "message is required")
    try:
        llm = _resolve_llm(request, raw_body)
        result = await _pipeline(request).send_squad_chat(
            session_id,
            message,
            llm=llm,
            llm_override=payload.llm_override,
        )
        return result
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message, **(exc.extra or {}))
    except Exception as exc:
        logger.exception("Squad chat failed")
        return _error(500, "squad_chat_failed", f"{type(exc).__name__}: {exc}"[:300])


@router.post("/sessions/{session_id}/companion-turn")
async def post_companion_turn(session_id: str, request: Request):
    raw_body = await _json_body(request)
    try:
        payload = CompanionTurnRequest.model_validate(raw_body)
    except Exception:
        return _error(422, "invalid_request", "invalid companion-turn request")
    body = dict(raw_body)
    body["force_act"] = payload.force_act
    body["handoff_from_player"] = payload.handoff_from_player
    body["stream"] = payload.stream
    if payload.client_request_id:
        body["client_request_id"] = payload.client_request_id
    seed = payload.seed
    try:
        generator = _pipeline(request).stream_companion_turn(
            session_id,
            body,
            llm=_resolve_llm(request, raw_body),
            seed=seed,
        )
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message, **(exc.extra or {}))
    return await _pipeline_http_response(
        generator,
        request,
        session_id=session_id,
        force_json=not payload.stream,
    )


@router.post("/sessions/{session_id}/reaction")
async def post_reaction(session_id: str, request: Request):
    body = _attach_idempotency_header(await _json_body(request), request)
    seed = body.get("seed")
    if seed is not None:
        try:
            seed = int(seed)
        except (TypeError, ValueError):
            seed = None
    try:
        generator = _pipeline(request).stream_reaction(
            session_id, body, llm=_resolve_llm(request), seed=seed
        )
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message, **(exc.extra or {}))
    return await _pipeline_http_response(generator, request, session_id=session_id)


@router.post("/sessions/{session_id}/ask-kp", response_model=AskKPResponse)
async def ask_kp(session_id: str, request: Request):
    """Read-only out-of-character question to the KP (no turn/state mutation)."""

    raw_body = await _json_body(request)
    try:
        payload = AskKPRequest.model_validate(raw_body)
    except Exception:
        return _error(422, "invalid_request", "question is required")
    question = str(payload.question or "").strip()
    if not question:
        return _error(422, "invalid_request", "question is required")
    try:
        llm = _resolve_llm(request, raw_body)
        return await _pipeline(request).ask_kp(
            session_id,
            question,
            llm=llm,
            llm_override=payload.llm_override,
        )
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message, **(exc.extra or {}))
    except Exception as exc:
        logger.exception("Ask-KP failed")
        return _error(500, "ask_kp_failed", f"{type(exc).__name__}: {exc}"[:300])


# ===========================================================================
# Fork / cold history / end / debrief
# ===========================================================================
@router.post("/sessions/{session_id}/fork")
async def fork_session(session_id: str, request: Request):
    body = await _json_body(request)
    try:
        from_turn = int(body.get("from_turn") or body.get("turn_number") or 0)
    except (TypeError, ValueError):
        return _error(422, "invalid_request", "from_turn must be an integer")
    try:
        return await _pipeline(request).fork_session(session_id, from_turn)
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message)
    except Exception as exc:
        logger.exception("Fork failed")
        return _error(400, "fork_failed", str(exc)[:300])


@router.get("/sessions/{session_id}/history/search")
async def history_search(
    session_id: str,
    request: Request,
    q: str = "",
    limit: int = 5,
):
    try:
        clamped = max(1, min(int(limit or 5), 20))
    except (TypeError, ValueError):
        clamped = 5
    try:
        return await _pipeline(request).search_history(session_id, q, limit=clamped)
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message)
    except Exception as exc:
        logger.exception("History search failed")
        return _error(500, "history_search_failed", str(exc)[:300])


@router.get("/sessions/{session_id}/history/{turn_ref}")
async def history_turn(session_id: str, turn_ref: str, request: Request):
    """Standalone ``[ref:turn_N]`` cold-history lookup with public-only content."""

    try:
        repo = _repo(request)
        session_row = await repo.get_session(session_id)
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message)
    if session_row is None:
        return _error(404, "session_not_found", f"session {session_id!r} not found")
    lookup = getattr(repo, "get_turn_by_ref", None)
    if not callable(lookup):
        return _error(501, "history_unavailable", "exact turn history is not available")
    try:
        turn = await lookup(session_id, turn_ref)
    except Exception as exc:
        logger.exception("Exact history lookup failed")
        return _error(500, "history_lookup_failed", f"{type(exc).__name__}: {exc}"[:300])
    if not isinstance(turn, dict):
        return _error(404, "turn_not_found", f"turn {turn_ref!r} not found")
    turn_seq = turn.get("turn_seq")
    try:
        turn_seq = int(turn_seq) if turn_seq is not None else None
    except (TypeError, ValueError):
        turn_seq = None
    if turn_seq is None:
        match = re.search(r"(\d+)", str(turn_ref or ""))
        turn_seq = int(match.group(1)) if match else None
    if turn_seq is None:
        return _error(404, "turn_not_found", f"turn {turn_ref!r} not found")
    ref = str(turn.get("ref") or f"turn_{turn_seq}").strip()
    if not ref.lower().startswith("turn_"):
        ref = f"turn_{ref}"
    public_events = _public_history_events(turn.get("events"))
    payload = {
        "session_id": session_id,
        "turn_seq": turn_seq,
        "ref": ref,
        "summary": str(turn.get("summary") or ""),
        "narration": str(turn.get("narration") or ""),
        "player_input": str(turn.get("player_input") or ""),
        "events": public_events,
        "excerpt": str(turn.get("excerpt") or ""),
    }
    # Defence-in-depth epistemic redaction using the module blueprint and the
    # turn snapshot's unlocked-clue state (never returns the snapshot itself).
    module_d: dict[str, Any] = {}
    state_for_redact: dict[str, Any] = {}
    try:
        module_row = await repo.get_module(str(getattr(session_row, "module_id", "")))
        blueprint = getattr(module_row, "blueprint_json", None)
        if isinstance(blueprint, dict):
            module_d = blueprint
        raw_snapshot = await repo.get_snapshot(session_id, turn_seq)
        if isinstance(raw_snapshot, dict):
            state_for_redact = raw_snapshot
        elif isinstance(turn.get("snapshot"), dict):
            state_for_redact = turn["snapshot"]
    except Exception:
        logger.debug("History redaction context lookup failed", exc_info=True)
    if module_d:
        payload["summary"] = _redact_history_text(
            payload["summary"], module_d, state_for_redact
        )
        payload["narration"] = _redact_history_text(
            payload["narration"], module_d, state_for_redact
        )
        payload["player_input"] = _redact_history_text(
            payload["player_input"], module_d, state_for_redact
        )
        payload["excerpt"] = _redact_history_text(
            payload["excerpt"], module_d, state_for_redact
        )
        payload["events"] = _redact_history_value(
            public_events, module_d, state_for_redact
        )
    return _sanitize_public(payload)


@router.get("/sessions/{session_id}/memories")
async def list_session_memories(
    session_id: str,
    request: Request,
    limit: int = 50,
):
    """Public view of tagged session memories (raw embeddings never exposed)."""

    try:
        clamped = max(1, min(int(limit or 50), 100))
    except (TypeError, ValueError):
        clamped = 50
    try:
        repo = _repo(request)
        session_row = await repo.get_session(session_id)
        if session_row is None:
            return _error(404, "session_not_found", f"session {session_id!r} not found")
        list_fn = getattr(repo, "list_memories", None)
        rows = await list_fn(session_id, limit=clamped) if callable(list_fn) else []
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message)
    except Exception as exc:
        logger.exception("Session memories lookup failed")
        return _error(500, "memories_failed", f"{type(exc).__name__}: {exc}"[:300])
    memories = []
    for row in rows or []:
        view = _public_memory_view(row)
        if view is not None:
            memories.append(view)
    return {"session_id": session_id, "memories": memories}


@router.get("/sessions/{session_id}/npcs")
async def list_session_npcs(session_id: str, request: Request):
    """Sanitized public NPC roster, persisted rows first then snapshot/view fallback."""

    try:
        repo = _repo(request)
        session_row = await repo.get_session(session_id)
        if session_row is None:
            return _error(404, "session_not_found", f"session {session_id!r} not found")
        rows: list[Any] = []
        list_fn = getattr(repo, "list_session_npcs", None)
        if callable(list_fn):
            rows = await list_fn(session_id) or []
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message)
    except Exception as exc:
        logger.exception("Session NPC roster lookup failed")
        return _error(500, "npcs_failed", f"{type(exc).__name__}: {exc}"[:300])

    npcs: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        view = _public_npc_view(row)
        if view is None or view["npc_id"] in seen:
            continue
        seen.add(view["npc_id"])
        npcs.append(view)
    snapshot = None
    try:
        snapshot = await repo.get_snapshot(session_id)
    except Exception:
        snapshot = None
    snapshot_npcs = (
        _normalize_npc_container(snapshot.get("npcs"))
        if isinstance(snapshot, dict)
        else []
    )
    if npcs:
        by_id = {item["npc_id"]: item for item in npcs}
        dead_statuses = {"dead", "死亡", "slain", "killed"}
        for snap_view in snapshot_npcs:
            nid = snap_view["npc_id"]
            existing = by_id.get(nid)
            if existing is None:
                continue
            for key, value in snap_view.items():
                if key in {"status", "is_dynamic"}:
                    continue
                if value not in (None, "", []):
                    existing[key] = value
            existing["is_dynamic"] = bool(
                existing.get("is_dynamic") or snap_view.get("is_dynamic")
            )
            statuses = {
                str(existing.get("status") or "").strip().lower(),
                str(snap_view.get("status") or "").strip().lower(),
            }
            existing["status"] = (
                "dead"
                if statuses & dead_statuses
                else str(existing.get("status") or snap_view.get("status") or "alive")
            )
            cleaned = _public_npc_view(existing)
            if cleaned is not None:
                by_id[nid] = cleaned
                npcs = [
                    cleaned if item.get("npc_id") == nid else item for item in npcs
                ]
    else:
        for snap_view in snapshot_npcs:
            if snap_view["npc_id"] in seen:
                continue
            seen.add(snap_view["npc_id"])
            npcs.append(snap_view)
    if not npcs:
        try:
            view = await _pipeline(request).build_session_view(session_id)
        except Exception:
            view = {}
        if isinstance(view, dict):
            for item in _normalize_npc_container(view.get("npcs")):
                if item["npc_id"] in seen:
                    continue
                seen.add(item["npc_id"])
                npcs.append(item)
    npcs.sort(key=lambda item: (0 if item.get("is_dynamic") else 1, item.get("npc_id") or ""))
    return {"session_id": session_id, "npcs": npcs}


@router.post("/sessions/{session_id}/end")
async def end_session(session_id: str, request: Request):
    body = await _json_body(request)
    try:
        return await _pipeline(request).end_session(
            session_id,
            save_vault=bool(body.get("save_vault", False)),
            llm=_resolve_llm(request),
            body=body,
        )
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message)
    except Exception as exc:
        logger.exception("End session failed")
        return _error(500, "end_session_failed", f"{type(exc).__name__}: {exc}"[:400])


@router.get("/sessions/{session_id}/debrief")
async def get_debrief(session_id: str, request: Request):
    try:
        return await _pipeline(request).get_debrief(session_id)
    except PipelineError as exc:
        return _error(exc.status_code, exc.code, exc.message)
    except Exception as exc:
        logger.exception("Debrief failed")
        return _error(500, "debrief_failed", str(exc)[:300])


__all__ = ["router"]
