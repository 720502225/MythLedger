"""Resolve chat-style opening messages for a module and KP style.

Legacy ``opening_narration`` stays supported for old blueprints and callers.
Built-in modules carry ``opening_by_style`` with split KP narration bubbles.
Opening bubbles are KP-only: the companion never gets scripted Turn 0 lines
and instead reacts dynamically once the player acts.
"""
from __future__ import annotations

from typing import Any

GM_OPENING_STYLES = ("group_kp", "tabletop_crisp")


def normalize_opening_style(value: Any) -> str:
    style = str(value or "group_kp").strip().lower()
    return style if style in GM_OPENING_STYLES else "group_kp"


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        try:
            result = dump(mode="json")
        except TypeError:
            result = dump()
        if isinstance(result, dict):
            return result
    return {}


def _builtin_blueprint(module_id: Any) -> dict[str, Any]:
    mid = str(module_id or "").strip()
    if not mid:
        return {}
    try:
        from .builtin import get_builtin_module

        module = get_builtin_module(mid)
    except Exception:
        return {}
    return _as_dict(module) if module is not None else {}


def _styles_from(data: dict[str, Any]) -> dict[str, Any]:
    raw = data.get("opening_by_style") if isinstance(data, dict) else None
    return raw if isinstance(raw, dict) else {}


def resolve_opening_messages(
    module_d: Any,
    *,
    module_id: Any = "",
    gm_style: Any = "group_kp",
    companion_name: Any = "",
    include_companion: bool = True,
) -> list[dict[str, str]]:
    """Return ordered ``{role, text, ...}`` opening bubbles for ``gm_style``."""

    data = _as_dict(module_d)
    mid = str(module_id or data.get("id") or "").strip()
    style = normalize_opening_style(gm_style)
    builtin = _builtin_blueprint(mid)
    styles = _styles_from(builtin) or _styles_from(data)
    raw_messages = styles.get(style) if isinstance(styles, dict) else None
    if not isinstance(raw_messages, list):
        raw_messages = []
    messages: list[dict[str, str]] = []
    for item in raw_messages:
        msg = _as_dict(item) if not isinstance(item, str) else {"role": "kp", "text": item}
        role = str(msg.get("role") or "kp").strip().lower()
        # Opening bubbles are KP-only; companions speak dynamically in Turn 1+.
        if role == "companion":
            continue
        text = str(msg.get("text") or "").strip()
        if not text:
            continue
        entry: dict[str, str] = {"role": "kp", "text": text}
        speaker = str(msg.get("speaker") or msg.get("name") or "").strip()
        if speaker:
            entry["speaker"] = speaker
            entry["name"] = speaker
        messages.append(entry)
    if messages:
        return messages
    narration = resolve_opening_narration(data, module_id=mid)
    return [{"role": "kp", "text": narration}] if narration else []


def resolve_opening_narration(module_d: Any, *, module_id: Any = "") -> str:
    """Return the clean legacy single-string opening narration."""

    data = _as_dict(module_d)
    mid = str(module_id or data.get("id") or "").strip()
    builtin_text = str(
        _builtin_blueprint(mid).get("opening_narration") or ""
    ).strip()
    if builtin_text:
        return builtin_text
    return str(data.get("opening_narration") or "").strip()


__all__ = [
    "GM_OPENING_STYLES",
    "normalize_opening_style",
    "resolve_opening_messages",
    "resolve_opening_narration",
]
