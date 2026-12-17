"""Async repository: event sourcing, bi-temporal facts, snapshots, forks.

All methods are safe on both SQLite (aiosqlite, WAL) and MySQL 8.4 (aiomysql)
using only portable SQLAlchemy constructs. JSON payloads are normalised so the
same dict/list values round-trip through both backends.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.memory.db import Database
from app.memory.models import (
    CharacterVault,
    Draft,
    Module,
    RulebookChunkRow,
    RulebookRow,
    Session,
    SessionMemoryRow,
    SessionNPCRow,
    SessionSnapshot,
    TurnEvent,
    TurnRequest,
    WorldFactEdge,
    new_id,
    utcnow,
)

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------- helpers
def _jsonable(value: Any) -> Any:
    """Recursively convert Pydantic/datetime values into JSON-safe objects."""

    if isinstance(value, BaseModel):
        return _jsonable(value.model_dump(mode="json"))
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _jsonable(val) for key, val in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _deep_json(value: Any) -> Any:
    """Return a detached, JSON-safe deep copy."""

    return json.loads(json.dumps(_jsonable(value), ensure_ascii=False))


def _as_payload_dict(value: Any) -> dict:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    if not isinstance(value, dict):
        raise ValueError(f"expected a dict payload, got {type(value).__name__}")
    result = _jsonable(value)
    if not isinstance(result, dict):
        raise ValueError("payload normalisation did not produce a dict")
    return result


def _fact_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(_jsonable(value), ensure_ascii=False, sort_keys=True)


def _fact_meta(value: Any) -> dict:
    if value is None:
        return {}
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    if not isinstance(value, dict):
        return {"value": _jsonable(value)}
    return _jsonable(value)


def _fact_fingerprint(predicate: str, subject_id: str, object_val: str, meta: dict) -> tuple:
    return (
        predicate,
        subject_id,
        object_val,
        json.dumps(meta, ensure_ascii=False, sort_keys=True),
    )


def _fact_to_dict(row: WorldFactEdge) -> dict:
    payload = {
        "id": row.id,
        "session_id": row.session_id,
        "predicate": row.predicate,
        "subject_id": row.subject_id,
        "object_val": row.object_val,
        "meta_json": row.meta_json or {},
        "meta": row.meta_json or {},
        "valid_from_turn": row.valid_from_turn,
        "valid_to_turn": row.valid_to_turn,
        "causal_event_id": row.causal_event_id,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }
    return payload


def _event_to_dict(row: TurnEvent) -> dict:
    witness = row.witness_ids_json or []
    payload = row.payload_json or {}
    return {
        "id": row.id,
        "session_id": row.session_id,
        "turn_seq": row.turn_seq,
        "event_index": row.event_index,
        "event_type": row.event_type,
        "actor_id": row.actor_id,
        "location_id": row.location_id,
        "visibility": row.visibility,
        "witness_ids_json": witness,
        "witness_ids": witness,
        "payload_json": payload,
        "payload": payload,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _parse_created_at(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)
    return None


def _clip(value: Any, limit: int) -> str:
    text = str(value) if value is not None else ""
    return text[:limit]


def _normalize_text(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    return bool(value)


def _normalize_embedding(value: Any) -> list[float] | None:
    if value is None:
        return None
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    if not isinstance(value, (list, tuple)) or not value:
        return None
    result: list[float] = []
    for item in value:
        if isinstance(item, bool):
            return None
        try:
            number = float(item)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(number):
            return None
        result.append(number)
    return result


def _normalize_tags(tags: Any) -> list[str]:
    if tags is None:
        return []
    if isinstance(tags, str):
        raw = [tags]
    elif isinstance(tags, (list, tuple, set)):
        raw = list(tags)
    else:
        raw = [tags]
    result: list[str] = []
    seen: set[str] = set()
    for item in raw:
        tag = _normalize_text(item)
        if not tag or tag in seen:
            continue
        seen.add(tag)
        result.append(tag)
    return result


def _npc_dict_payload(value: Any) -> dict:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    if isinstance(value, dict):
        cleaned = _jsonable(value)
        return cleaned if isinstance(cleaned, dict) else {}
    return {}


def _looks_like_single_npc(value: dict) -> bool:
    marker_keys = {"npc_id", "actor_id", "status", "is_dynamic", "room_id", "role", "name"}
    if not any(key in value for key in marker_keys):
        return False
    return not all(isinstance(item, (dict, BaseModel)) for item in value.values())


def _normalize_npcs(npcs: Any) -> list[dict]:
    """Normalise mappings/lists of Pydantic or dict NPCs for persistence."""

    if npcs is None:
        return []
    entries: list[tuple[str, Any]]
    if isinstance(npcs, BaseModel):
        entries = [("", npcs)]
    elif isinstance(npcs, dict):
        if not npcs:
            return []
        if _looks_like_single_npc(npcs):
            entries = [("", npcs)]
        else:
            entries = [(str(key), value) for key, value in npcs.items()]
    elif isinstance(npcs, (list, tuple, set)):
        entries = [("", value) for value in npcs]
    else:
        return []

    normalized: dict[str, dict] = {}
    for key, raw in entries:
        state = _npc_dict_payload(raw)
        if not state:
            continue
        explicit_id = _normalize_text(state.get("npc_id"))
        actor_id = _normalize_text(state.get("actor_id"))
        name = _normalize_text(state.get("name"))
        key_id = _normalize_text(key)
        npc_id = explicit_id or actor_id or key_id or name or _normalize_text(state.get("id"))
        if not npc_id:
            continue
        npc_id = _clip(npc_id, 64)
        has_dynamic_flag = "is_dynamic" in state or "dynamic" in state
        status = _normalize_text(state.get("status")) or "alive"
        attitude = _normalize_text(state.get("attitude")) or "neutral"
        normalized[npc_id] = {
            "npc_id": npc_id,
            "name": _clip(name, 255),
            "room_id": _clip(_normalize_text(state.get("room_id")), 64),
            "role": _clip(_normalize_text(state.get("role")), 255),
            "status": _clip(status, 32),
            "attitude": _clip(attitude, 64),
            "is_dynamic": _as_bool(state.get("is_dynamic", state.get("dynamic", False))),
            "has_dynamic_flag": has_dynamic_flag,
            "state": _deep_json(state),
        }
    return sorted(
        normalized.values(),
        key=lambda item: (0 if item["is_dynamic"] else 1, item["npc_id"]),
    )


def _npc_row_to_dict(row: SessionNPCRow) -> dict:
    raw_state = row.state_json if isinstance(row.state_json, dict) else {}
    state_one = _deep_json(raw_state)
    state_two = _deep_json(raw_state)
    return {
        "id": row.id,
        "session_id": row.session_id,
        "npc_id": row.npc_id,
        "name": row.name or "",
        "room_id": row.room_id or "",
        "role": row.role or "",
        "status": row.status or "alive",
        "attitude": row.attitude or "neutral",
        "is_dynamic": bool(row.is_dynamic),
        "state": state_one,
        "state_json": state_two,
        "created_turn": _safe_int(row.created_turn, 0),
        "updated_turn": _safe_int(row.updated_turn, 0),
    }


def _apply_npc_fields(row: SessionNPCRow, item: dict) -> None:
    row.name = item["name"]
    row.room_id = item["room_id"]
    row.role = item["role"]
    row.status = item["status"]
    row.attitude = item["attitude"]
    row.is_dynamic = bool(item["is_dynamic"])
    row.state_json = _deep_json(item["state"])


async def _sync_npcs_in_session(
    db_session: AsyncSession, session_id: str, npcs: Any, turn_seq: int
) -> list[dict]:
    items = _normalize_npcs(npcs)
    turn = _safe_int(turn_seq, 0)
    result = await db_session.execute(
        select(SessionNPCRow)
        .where(SessionNPCRow.session_id == session_id)
        .order_by(SessionNPCRow.npc_id.asc(), SessionNPCRow.id.asc())
    )
    existing_rows = list(result.scalars().all())
    existing_by_id = {row.npc_id: row for row in existing_rows}
    desired_ids = {item["npc_id"] for item in items}
    for row in existing_rows:
        if row.npc_id not in desired_ids:
            await db_session.delete(row)
    persisted: list[SessionNPCRow] = []
    for item in items:
        row = existing_by_id.get(item["npc_id"])
        if row is None:
            row = SessionNPCRow(
                id=new_id(),
                session_id=session_id,
                npc_id=item["npc_id"],
                created_turn=turn,
                updated_turn=turn,
            )
            _apply_npc_fields(row, item)
            db_session.add(row)
        else:
            _apply_npc_fields(row, item)
            row.updated_turn = turn
        persisted.append(row)
    persisted.sort(
        key=lambda r: (0 if r.is_dynamic else 1, str(r.npc_id or ""), str(r.id or ""))
    )
    return [_npc_row_to_dict(row) for row in persisted]


def _make_memory_row(
    session_id: str,
    turn_seq: Any,
    content: Any,
    tags: Any = None,
    embedding: Any = None,
) -> SessionMemoryRow | None:
    normalized_content = _normalize_text(content)
    if not normalized_content:
        return None
    return SessionMemoryRow(
        id=new_id(),
        session_id=str(session_id),
        turn_seq=_safe_int(turn_seq, 0),
        content=normalized_content,
        tags_json=_normalize_tags(tags),
        embedding_json=_normalize_embedding(embedding),
        created_at=utcnow(),
    )


def _memory_row_to_dict(row: SessionMemoryRow) -> dict:
    created_at = row.created_at.isoformat() if isinstance(row.created_at, datetime) else row.created_at
    return {
        "id": row.id,
        "session_id": row.session_id,
        "turn_seq": _safe_int(row.turn_seq, 0),
        "content": row.content or "",
        "tags": _normalize_tags(row.tags_json),
        "embedding": _normalize_embedding(row.embedding_json),
        "created_at": created_at,
    }


def _memory_row_from_payload(
    session_id: str, default_turn: int, payload: Any
) -> SessionMemoryRow | None:
    if isinstance(payload, BaseModel):
        payload = payload.model_dump(mode="json")
    if not isinstance(payload, dict):
        return None
    turn = _safe_int(payload.get("turn_seq", default_turn), _safe_int(default_turn, 0))
    content = payload.get("content", payload.get("text", ""))
    tags = payload.get("tags", payload.get("tags_json"))
    embedding = payload.get("embedding", payload.get("embedding_json"))
    return _make_memory_row(session_id, turn, content, tags, embedding)


def _cosine_similarity(left: Any, right: Any) -> float | None:
    if not isinstance(left, list) or not isinstance(right, list):
        return None
    if not left or len(left) != len(right):
        return None
    dot = 0.0
    left_norm = 0.0
    right_norm = 0.0
    for left_value, right_value in zip(left, right, strict=False):
        try:
            lval = float(left_value)
            rval = float(right_value)
        except (TypeError, ValueError):
            return None
        if not (math.isfinite(lval) and math.isfinite(rval)):
            return None
        dot += lval * rval
        left_norm += lval * lval
        right_norm += rval * rval
    if left_norm <= 0.0 or right_norm <= 0.0:
        return None
    try:
        value = dot / (math.sqrt(left_norm) * math.sqrt(right_norm))
    except (ValueError, ZeroDivisionError):
        return None
    if not math.isfinite(value):
        return None
    return max(-1.0, min(1.0, value))


def rulebook_chunk_to_dict(row: Any) -> dict:
    """Serialise a ``RulebookChunkRow`` into a search-index friendly dict."""

    if row is None:
        return {}
    page_num = getattr(row, "page_num", None)
    source = str(
        getattr(row, "source_book", None)
        or getattr(row, "source", None)
        or ""
    )
    return {
        "rulebook_id": str(getattr(row, "rulebook_id", "") or ""),
        "ruleset": str(getattr(row, "ruleset", "") or ""),
        "chapter": str(getattr(row, "chapter", "") or ""),
        "page_num": _safe_int(page_num) if page_num is not None else None,
        "chunk_index": _safe_int(getattr(row, "chunk_index", 0), 0),
        "title": str(getattr(row, "title", "") or ""),
        "content": str(getattr(row, "content", "") or ""),
        "keywords": str(getattr(row, "keywords", "") or ""),
        "source": source,
        "source_book": source,
    }


def rulebook_row_to_dict(row: Any) -> dict:
    """Serialise a ``RulebookRow`` for the rulebook shelf API."""

    if row is None:
        return {}
    chapters = getattr(row, "chapters_json", None) or []
    if isinstance(chapters, str):
        try:
            chapters = json.loads(chapters)
        except ValueError:
            chapters = [chapters]
    if not isinstance(chapters, list):
        chapters = [chapters] if chapters else []
    chapters = [str(item) for item in chapters if str(item).strip()]
    created = getattr(row, "created_at", None)
    if isinstance(created, datetime):
        created = created.isoformat()
    title = str(getattr(row, "title", "") or "")
    return {
        "rulebook_id": str(getattr(row, "rulebook_id", "") or ""),
        "title": title,
        "ruleset": str(getattr(row, "ruleset", "") or ""),
        "source_type": str(getattr(row, "source_type", "") or ""),
        "filename": str(getattr(row, "filename", "") or ""),
        "page_count": _safe_int(getattr(row, "page_count", 0), 0),
        "chunk_count": _safe_int(getattr(row, "chunk_count", 0), 0),
        "char_count": _safe_int(getattr(row, "char_count", 0), 0),
        "chapters": chapters,
        "created_at": created,
        "source_book": title,
        "builtin": False,
    }


def _build_events(
    session_id: str,
    turn_seq: int,
    events: list[dict],
    *,
    start_index: int = 0,
) -> list[TurnEvent]:
    rows: list[TurnEvent] = []
    cursor = max(0, int(start_index))
    for raw in events or []:
        if isinstance(raw, BaseModel):
            raw = raw.model_dump(mode="json")
        if not isinstance(raw, dict):
            raise ValueError(f"turn event must be a dict, got {type(raw).__name__}")
        payload = raw.get("payload_json", raw.get("payload", {}))
        witness = raw.get("witness_ids_json", raw.get("witness_ids", []))
        if not isinstance(payload, dict):
            payload = {"value": _jsonable(payload)}
        if not isinstance(witness, (list, tuple, set)):
            witness = [witness] if witness else []
        explicit_index = raw.get("event_index")
        if explicit_index is None:
            event_index = cursor
        else:
            try:
                event_index = int(explicit_index)
            except (TypeError, ValueError):
                event_index = cursor
        cursor = max(cursor, event_index) + 1
        rows.append(
            TurnEvent(
                id=str(raw.get("id") or new_id()),
                session_id=str(raw.get("session_id") or session_id),
                turn_seq=int(raw.get("turn_seq", turn_seq)),
                event_index=event_index,
                event_type=str(raw.get("event_type") or "op_applied"),
                actor_id=raw.get("actor_id"),
                location_id=raw.get("location_id"),
                visibility=str(raw.get("visibility") or "public"),
                witness_ids_json=_jsonable(list(witness)),
                payload_json=_jsonable(payload),
            )
        )
    return rows


async def _next_event_index(
    db_session: AsyncSession, session_id: str, turn_seq: int
) -> int:
    result = await db_session.execute(
        select(func.max(TurnEvent.event_index)).where(
            TurnEvent.session_id == session_id,
            TurnEvent.turn_seq == int(turn_seq),
        )
    )
    maximum = result.scalar()
    return int(maximum) + 1 if maximum is not None else 0


_EVENT_TYPES = {
    "player_action",
    "companion_action",
    "turn_handoff",
    "referee_ruling",
    "dice_roll",
    "op_applied",
    "verifier_reject",
    "director_trigger",
    "narration",
    "companion_speak",
    "clock_tick",
    "clue_unlocked",
    "session_ended",
}


class Repository:
    """Data access layer shared by the harness, API and tests."""

    def __init__(self, db: Database):
        self.db = db
        self.database = db

    async def close(self) -> None:
        await self.db.dispose()

    # ------------------------------------------------------------------ modules
    async def seed_module(self, blueprint: dict, is_builtin: bool = True) -> Module:
        """Idempotently insert or refresh a module blueprint."""

        data = _as_payload_dict(blueprint)
        ruleset = str(data.get("ruleset") or "coc7e")
        title = str(data.get("title") or data.get("id") or "Untitled Module")[:255]
        fallback_id = "mod_" + hashlib.sha256(
            f"{title}|{ruleset}".encode()
        ).hexdigest()[:16]
        module_id = str(data.get("id") or data.get("module_id") or fallback_id)[:64]
        teaser = str(data.get("teaser") or "")
        recommended = data.get("recommended_skills") or []
        if not isinstance(recommended, list):
            recommended = [str(recommended)]
        estimated = data.get("estimated_turns", 12)
        try:
            estimated = int(estimated)
        except (TypeError, ValueError):
            estimated = 12
        audit = data.get("audit_report_json", data.get("audit_report", {}))
        if isinstance(audit, BaseModel):
            audit = audit.model_dump(mode="json")
        if hasattr(audit, "model_dump"):
            audit = audit.model_dump(mode="json")
        is_blind = bool(data.get("is_blind_import", not is_builtin))

        async with self.db.session() as session:
            existing = await session.get(Module, module_id)
            if existing is None:
                existing = Module(id=module_id, created_at=utcnow())
                session.add(existing)
            existing.title = title
            existing.ruleset = ruleset
            existing.teaser = teaser
            existing.recommended_skills = _jsonable(recommended)
            existing.estimated_turns = estimated
            existing.is_builtin = bool(is_builtin)
            existing.is_blind_import = is_blind
            existing.blueprint_json = _jsonable(data)
            existing.audit_report_json = _jsonable(audit) if isinstance(audit, dict) else {}
            await session.commit()
            await session.refresh(existing)
            return existing

    async def get_module(self, module_id: str) -> Module | None:
        async with self.db.session() as session:
            return await session.get(Module, module_id)

    async def list_modules(self) -> list[Module]:
        async with self.db.session() as session:
            result = await session.execute(select(Module).order_by(Module.created_at.asc(), Module.id.asc()))
            return list(result.scalars().all())

    async def delete_module(self, module_id: str) -> bool:
        """Delete a non-builtin module; raise PermissionError on builtin modules."""

        async with self.db.session() as session:
            row = await session.get(Module, str(module_id))
            if row is None:
                return False
            if bool(row.is_builtin):
                raise PermissionError("内置模组不可删除。")
            await session.delete(row)
            await session.commit()
            return True

    # ------------------------------------------------------------------- drafts
    async def get_draft(self, draft_id: str) -> dict | None:
        async with self.db.session() as session:
            row = await session.get(Draft, draft_id)
            if row is None:
                return None
            return _deep_json(row.payload_json or {})

    async def save_draft(self, draft_id: str, payload: Any) -> dict:
        data = _as_payload_dict(payload)
        async with self.db.session() as session:
            row = await session.get(Draft, draft_id)
            if row is None:
                row = Draft(id=draft_id, payload_json=data, updated_at=utcnow())
                session.add(row)
            else:
                row.payload_json = data
                row.updated_at = utcnow()
            await session.commit()
            return _deep_json(data)

    # --------------------------------------------------------------- characters
    async def create_character(self, payload: dict) -> CharacterVault:
        """Create or update a vault card, appending chronicle history on upsert."""

        data = _as_payload_dict(payload)
        has_explicit_sheet = any(
            key in data and data.get(key) is not None
            for key in ("sheet_json", "sheet", "character")
        )
        sheet = data.get("sheet_json") or data.get("sheet") or data.get("character") or data
        if isinstance(sheet, BaseModel):
            sheet = sheet.model_dump(mode="json")
        if not isinstance(sheet, dict):
            sheet = {"value": _jsonable(sheet)}
        raw_id = str(data.get("id") or data.get("vault_id") or "").strip()
        character_id = raw_id[:64] if raw_id else new_id()
        name = str(data.get("name") or sheet.get("name") or "").strip()
        ruleset = str(data.get("ruleset") or sheet.get("ruleset") or "").strip()
        occupation = str(
            data.get("class_or_occupation")
            or sheet.get("class_name")
            or sheet.get("occupation")
            or ""
        ).strip()
        incoming_chronicle = (
            data.get("chronicle_history_json")
            if data.get("chronicle_history_json") is not None
            else data.get("chronicle_history")
            if data.get("chronicle_history") is not None
            else data.get("chronicle")
        )
        if isinstance(incoming_chronicle, BaseModel):
            incoming_chronicle = incoming_chronicle.model_dump(mode="json")
        if incoming_chronicle is None:
            chronicle_list: list[Any] = []
        elif isinstance(incoming_chronicle, list):
            chronicle_list = list(incoming_chronicle)
        elif incoming_chronicle:
            chronicle_list = [incoming_chronicle]
        else:
            chronicle_list = []

        async with self.db.session() as session:
            row = await session.get(CharacterVault, character_id)
            if row is None:
                row = CharacterVault(id=character_id, created_at=utcnow())
                session.add(row)
                row.name = name
                row.ruleset = ruleset or "coc7e"
                row.class_or_occupation = occupation
                row.sheet_json = _jsonable(sheet)
                row.chronicle_history_json = _jsonable(chronicle_list)
            else:
                if name:
                    row.name = name
                if ruleset:
                    row.ruleset = ruleset
                if occupation:
                    row.class_or_occupation = occupation
                if has_explicit_sheet or sheet:
                    row.sheet_json = _jsonable(sheet)
                existing_history = (
                    list(row.chronicle_history_json)
                    if isinstance(row.chronicle_history_json, list)
                    else []
                )
                row.chronicle_history_json = _jsonable(
                    _merge_chronicle_history(existing_history, chronicle_list)
                )
            row.updated_at = utcnow()
            await session.commit()
            await session.refresh(row)
            return row

    async def list_characters(self) -> list[CharacterVault]:
        async with self.db.session() as session:
            result = await session.execute(
                select(CharacterVault).order_by(CharacterVault.updated_at.desc(), CharacterVault.id.asc())
            )
            return list(result.scalars().all())

    async def get_character(self, character_id: str) -> CharacterVault | None:
        async with self.db.session() as session:
            return await session.get(CharacterVault, character_id)

    async def delete_vault_entry(self, character_id: str) -> bool:
        """Delete a character vault entry; return whether it existed."""

        async with self.db.session() as session:
            row = await session.get(CharacterVault, str(character_id))
            if row is None:
                return False
            await session.delete(row)
            await session.commit()
            return True

    delete_character = delete_vault_entry

    # ----------------------------------------------------------------- sessions
    async def create_session(
        self,
        *,
        module_id: str,
        ruleset: str,
        player_state: dict,
        snapshot: dict,
        player_vault_id: str | None = None,
        forked_from_session_id: str | None = None,
        forked_at_turn: int | None = None,
        seed: int | None = None,
    ) -> Session:
        session_id = new_id()
        state = _deep_json(snapshot or {})
        if not isinstance(state, dict):
            state = {}
        player = _deep_json(player_state or {})
        if player and not state.get("player"):
            state["player"] = player
        state["session_id"] = session_id
        state["module_id"] = module_id
        state["ruleset"] = ruleset
        state["turn_number"] = 0
        state["status"] = "active"
        state["pending_reaction"] = None
        state["ending_id"] = None
        if seed is not None:
            state.setdefault("flags", {})
            if isinstance(state["flags"], dict):
                state["flags"].setdefault("seed", seed)

        now = utcnow()
        row = Session(
            id=session_id,
            module_id=module_id,
            ruleset=ruleset,
            status="active",
            current_turn=0,
            forked_from_session_id=forked_from_session_id,
            forked_at_turn=forked_at_turn,
            player_vault_id=player_vault_id,
            state_revision=1,
            created_at=now,
            updated_at=now,
        )
        async with self.db.session() as db_session:
            db_session.add(row)
            await _upsert_snapshot(
                db_session,
                session_id,
                0,
                state,
                turn_summary=str(snapshot.get("turn_summary", "") if isinstance(snapshot, dict) else ""),
                ref_pointers=None,
            )
            await db_session.commit()
            return row

    async def get_session(self, session_id: str) -> Session | None:
        async with self.db.session() as session:
            return await session.get(Session, session_id)

    async def list_sessions(self, limit: int = 20) -> list[Session]:
        try:
            limit = max(1, int(limit))
        except (TypeError, ValueError):
            limit = 20
        async with self.db.session() as session:
            result = await session.execute(
                select(Session).order_by(Session.created_at.desc(), Session.id.desc()).limit(limit)
            )
            return list(result.scalars().all())

    async def update_session(self, session_id: str, **fields: Any) -> Session:
        allowed = set(Session.__table__.columns.keys())
        aliases = {
            "pending_reaction": "pending_reaction_json",
            "end_report": "end_report_json",
        }
        async with self.db.session() as session:
            row = await session.get(Session, session_id)
            if row is None:
                raise ValueError(f"session {session_id!r} not found")
            for key, value in fields.items():
                column = aliases.get(key, key)
                if column not in allowed:
                    raise ValueError(f"unknown session field {key!r}")
                if column in ("pending_reaction_json", "end_report_json") and value is not None:
                    value = _jsonable(value)
                setattr(row, column, value)
            row.updated_at = utcnow()
            await session.commit()
            await session.refresh(row)
            return row

    async def set_status(
        self,
        session_id: str,
        status: str,
        *,
        pending_reaction: dict | None = None,
        ending_id: str | None = None,
        end_report: dict | None = None,
    ) -> Session:
        async with self.db.session() as session:
            row = await session.get(Session, session_id)
            if row is None:
                raise ValueError(f"session {session_id!r} not found")
            pending = _jsonable(pending_reaction) if pending_reaction is not None else None
            report = _jsonable(end_report) if end_report is not None else None
            row.status = status
            row.pending_reaction_json = pending
            row.ending_id = ending_id
            row.end_report_json = report
            row.state_revision = int(row.state_revision or 0) + 1
            row.updated_at = utcnow()
            await session.commit()
            await session.refresh(row)
            return row

    async def save_end_report(
        self, session_id: str, report: dict, *, ending_id: str | None = None
    ) -> Session:
        """Persist the end-game debrief; status remains whatever the caller set."""

        async with self.db.session() as session:
            row = await session.get(Session, session_id)
            if row is None:
                raise ValueError(f"session {session_id!r} not found")
            row.end_report_json = _jsonable(report)
            if ending_id is not None:
                row.ending_id = ending_id
            row.updated_at = utcnow()
            await session.commit()
            await session.refresh(row)
            return row

    async def delete_session(self, session_id: str) -> bool:
        """Delete a session and all of its events, snapshots, facts and requests."""

        sid = str(session_id)
        async with self.db.session() as session:
            row = await session.get(Session, sid)
            if row is None:
                return False
            await session.execute(delete(TurnEvent).where(TurnEvent.session_id == sid))
            await session.execute(delete(WorldFactEdge).where(WorldFactEdge.session_id == sid))
            await session.execute(delete(SessionSnapshot).where(SessionSnapshot.session_id == sid))
            await session.execute(delete(TurnRequest).where(TurnRequest.session_id == sid))
            await session.execute(delete(SessionNPCRow).where(SessionNPCRow.session_id == sid))
            await session.execute(delete(SessionMemoryRow).where(SessionMemoryRow.session_id == sid))
            await session.delete(row)
            await session.commit()
            return True

    # -------------------------------------------------- materialised rosters/memory
    async def sync_session_npcs(
        self, session_id: str, npcs: Any, turn_seq: int = 0
    ) -> list[dict]:
        """Upsert the session NPC roster; stale rows are removed unless npcs is None."""

        sid = str(session_id)
        if npcs is None:
            return await self.list_session_npcs(sid)
        async with self.db.session() as session:
            rows = await _sync_npcs_in_session(
                session, sid, npcs, _safe_int(turn_seq, 0)
            )
            await session.commit()
            return rows

    async def list_session_npcs(self, session_id: str) -> list[dict]:
        async with self.db.session() as session:
            result = await session.execute(
                select(SessionNPCRow).where(SessionNPCRow.session_id == str(session_id))
            )
            rows = list(result.scalars().all())
        rows.sort(
            key=lambda r: (0 if r.is_dynamic else 1, str(r.npc_id or ""), str(r.id or ""))
        )
        return [_npc_row_to_dict(row) for row in rows]

    async def add_memory_entry(
        self,
        session_id: str,
        turn_seq: int,
        content: str,
        tags: list[str] | None = None,
        embedding: list[float] | None = None,
    ) -> dict:
        """Insert one session memory row; empty content raises ValueError."""

        row = _make_memory_row(session_id, turn_seq, content, tags, embedding)
        if row is None:
            raise ValueError("memory content must not be empty")
        async with self.db.session() as session:
            session.add(row)
            await session.commit()
            return _memory_row_to_dict(row)

    async def list_memories(self, session_id: str, limit: int = 100) -> list[dict]:
        try:
            limit = max(1, min(int(limit), 1000))
        except (TypeError, ValueError):
            limit = 100
        async with self.db.session() as session:
            result = await session.execute(
                select(SessionMemoryRow)
                .where(SessionMemoryRow.session_id == str(session_id))
                .order_by(
                    SessionMemoryRow.turn_seq.desc(),
                    SessionMemoryRow.created_at.desc(),
                    SessionMemoryRow.id.desc(),
                )
                .limit(limit)
            )
            rows = list(result.scalars().all())
        return [_memory_row_to_dict(row) for row in rows]

    async def search_memories(
        self,
        session_id: str,
        query: str,
        query_embedding: list[float] | None = None,
        limit: int = 6,
    ) -> list[dict]:
        """Hybrid keyword (BM25 + substring boost) and optional embedding recall."""

        try:
            limit = max(1, min(int(limit), 100))
        except (TypeError, ValueError):
            limit = 6
        clean_query = _normalize_text(query)
        query_vec = _normalize_embedding(query_embedding)
        if not clean_query and query_vec is None:
            recent = await self.list_memories(session_id, limit=limit)
            for item in recent:
                item["score"] = 0.0
                item["keyword_score"] = 0.0
                item["embedding_similarity"] = 0.0
            return recent

        async with self.db.session() as session:
            result = await session.execute(
                select(SessionMemoryRow)
                .where(SessionMemoryRow.session_id == str(session_id))
                .order_by(
                    SessionMemoryRow.turn_seq.asc(),
                    SessionMemoryRow.created_at.asc(),
                    SessionMemoryRow.id.asc(),
                )
            )
            rows = list(result.scalars().all())
        if not rows:
            return []

        serialized = [_memory_row_to_dict(row) for row in rows]
        documents: list[str] = []
        for item in serialized:
            document = item["content"]
            if item["tags"]:
                document = f"{document} {' '.join(item['tags'])}".strip()
            documents.append(document)
        doc_tokens = [_tokenize(document) for document in documents]
        query_tokens = _tokenize(clean_query) if clean_query else []
        bm25 = (
            _bm25_scores(doc_tokens, query_tokens)
            if query_tokens
            else [0.0] * len(rows)
        )
        normalized_query = re.sub(r"\s+", "", clean_query).lower()
        keyword_scores: list[float] = []
        for index, document in enumerate(documents):
            keyword = float(bm25[index])
            if normalized_query:
                normalized_doc = re.sub(r"\s+", "", document).lower()
                if normalized_query in normalized_doc:
                    keyword += 3.0 + min(
                        2.0, normalized_doc.count(normalized_query) * 0.5
                    )
            keyword_scores.append(keyword)

        scored: list[tuple[float, int, str, dict]] = []
        for index, item in enumerate(serialized):
            cosine = 0.0
            if query_vec is not None:
                memory_vec = _normalize_embedding(item.get("embedding"))
                similarity = _cosine_similarity(query_vec, memory_vec)
                if similarity is not None:
                    cosine = float(similarity)
            keyword = keyword_scores[index]
            total = keyword + 2.0 * cosine
            if not clean_query:
                if cosine <= 0.0:
                    continue
            elif total <= 0.0:
                continue
            item["score"] = round(float(total), 4)
            item["keyword_score"] = round(float(keyword), 4)
            item["embedding_similarity"] = round(float(cosine), 4)
            scored.append((float(total), item["turn_seq"], str(item["id"]), item))
        scored.sort(key=lambda entry: (entry[0], entry[1], entry[2]), reverse=True)
        return [entry[3] for entry in scored[:limit]]

    # ---------------------------------------------------------------- snapshots
    async def save_snapshot(
        self,
        session_id: str,
        turn_seq: int,
        state: dict,
        *,
        turn_summary: str = "",
        ref_pointers: list | None = None,
    ) -> dict:
        data = _deep_json(state)
        async with self.db.session() as session:
            if await session.get(Session, session_id) is None:
                raise ValueError(f"session {session_id!r} not found")
            await _upsert_snapshot(
                session,
                session_id,
                int(turn_seq),
                data,
                turn_summary=turn_summary,
                ref_pointers=ref_pointers,
            )
            await session.commit()
            return data

    async def update_snapshot_state(self, session_id: str, state: dict) -> dict:
        """Update the latest snapshot's state without touching turn summaries."""
        data = _deep_json(state)
        async with self.db.session() as session:
            result = await session.execute(
                select(SessionSnapshot)
                .where(SessionSnapshot.session_id == session_id)
                .order_by(SessionSnapshot.turn_seq.desc())
                .limit(1)
            )
            row = result.scalar_one_or_none()
            if row is None:
                if await session.get(Session, session_id) is None:
                    raise ValueError(f"session {session_id!r} not found")
                turn_seq = int(data.get("turn_number") or 0) if isinstance(data, dict) else 0
                row = _make_snapshot_row(session_id, turn_seq, data)
                session.add(row)
            else:
                for key, value in _snapshot_columns(data).items():
                    setattr(row, key, value)
            await session.commit()
            return data

    async def get_snapshot(self, session_id: str, turn_seq: int | None = None) -> dict | None:
        async with self.db.session() as session:
            statement = select(SessionSnapshot).where(SessionSnapshot.session_id == session_id)
            if turn_seq is None:
                statement = statement.order_by(SessionSnapshot.turn_seq.desc())
            else:
                statement = statement.where(SessionSnapshot.turn_seq == int(turn_seq))
            row = (await session.execute(statement.limit(1))).scalar_one_or_none()
            return _snapshot_state(row) if row is not None else None

    async def list_snapshot_turns(self, session_id: str) -> list[int]:
        async with self.db.session() as session:
            result = await session.execute(
                select(SessionSnapshot.turn_seq)
                .where(SessionSnapshot.session_id == session_id)
                .order_by(SessionSnapshot.turn_seq.asc())
            )
            return [int(value) for value in result.scalars().all()]

    # ------------------------------------------------------------------- events
    async def append_events(self, session_id: str, turn_seq: int, events: list[dict]) -> list[dict]:
        if not events:
            return []
        async with self.db.session() as session:
            if await session.get(Session, session_id) is None:
                raise ValueError(f"session {session_id!r} not found")
            rows = _build_events(
                session_id,
                int(turn_seq),
                events,
                start_index=await _next_event_index(session, session_id, int(turn_seq)),
            )
            session.add_all(rows)
            await session.commit()
            return [_event_to_dict(row) for row in rows]

    async def replace_opening_events(
        self, session_id: str, events: list[dict], *, turn_seq: int = 0
    ) -> list[dict]:
        """Replace the persisted opening bubbles at ``turn_seq`` (turn 0 only)."""

        if not events:
            return []
        async with self.db.session() as session:
            if await session.get(Session, session_id) is None:
                raise ValueError(f"session {session_id!r} not found")
            await session.execute(
                delete(TurnEvent).where(
                    TurnEvent.session_id == session_id,
                    TurnEvent.turn_seq == int(turn_seq),
                    TurnEvent.event_type == "opening_message",
                )
            )
            rows = _build_events(
                session_id,
                int(turn_seq),
                events,
                start_index=0,
            )
            session.add_all(rows)
            await session.commit()
            return [_event_to_dict(row) for row in rows]

    async def get_events(
        self,
        session_id: str,
        *,
        turn_seq: int | None = None,
        max_turn: int | None = None,
        public_only: bool = False,
        witness_id: str | None = None,
        limit: int = 100,
    ) -> list[dict]:
        try:
            limit = max(1, int(limit))
        except (TypeError, ValueError):
            limit = 100
        async with self.db.session() as session:
            statement = select(TurnEvent).where(TurnEvent.session_id == session_id)
            if turn_seq is not None:
                statement = statement.where(TurnEvent.turn_seq == int(turn_seq))
            if max_turn is not None:
                statement = statement.where(TurnEvent.turn_seq <= int(max_turn))
            if public_only:
                statement = statement.where(TurnEvent.visibility == "public")
            statement = statement.order_by(
                TurnEvent.turn_seq.asc(), TurnEvent.event_index.asc(), TurnEvent.id.asc()
            )
            if witness_id is None:
                statement = statement.limit(limit)
            else:
                # Portable witness filtering: fetch a bounded window, filter in
                # Python (JSON containment syntax differs between SQLite/MySQL).
                statement = statement.limit(max(limit * 25, 5000))
            rows = list((await session.execute(statement)).scalars().all())
        if witness_id is not None:
            rows = [row for row in rows if witness_id in (row.witness_ids_json or [])]
            rows = rows[-limit:]
        return [_event_to_dict(row) for row in rows]

    async def get_public_turn_history(
        self, session_id: str, limit: int = 100
    ) -> list[dict]:
        """Return ordered public turn records for story-feed restoration.

        Strictly excludes ``gm_only``, ``entity_only`` and ``private_monologue``
        content so refreshing/resuming a session never leaks spoilers.
        """

        try:
            limit = max(1, min(int(limit), 500))
        except (TypeError, ValueError):
            limit = 100

        async with self.db.session() as session:
            statement = (
                select(TurnEvent)
                .where(
                    TurnEvent.session_id == session_id,
                    TurnEvent.visibility == "public",
                )
                .order_by(
                    TurnEvent.turn_seq.asc(),
                    TurnEvent.event_index.asc(),
                    TurnEvent.id.asc(),
                )
            )
            rows = list((await session.execute(statement)).scalars().all())

        turns: dict[int, dict[str, Any]] = {}
        narrations: dict[int, list[str]] = {}
        speeches: dict[int, list[str]] = {}

        for row in rows:
            if str(row.visibility or "").lower() != "public":
                continue
            if str(row.event_type or "") == "opening_message":
                continue
            turn_seq = int(row.turn_seq or 0)
            entry = turns.setdefault(
                turn_seq,
                {
                    "turn_seq": turn_seq,
                    "player_input": "",
                    "companion_action": "",
                    "acting_entity_id": "player",
                    "dice_rolls": [],
                    "narration": "",
                    "companion_speech": "",
                    "companion_name": "",
                    "verifier_notices": [],
                    "director_events": [],
                    "ruling_tier": "",
                    "turn_handoff": None,
                },
            )
            event_type = str(row.event_type or "")
            raw_payload = row.payload_json if isinstance(row.payload_json, dict) else {}
            payload = _sanitize_public_value(raw_payload)
            if not isinstance(payload, dict):
                payload = {}

            if event_type == "player_action":
                text = str(payload.get("player_input") or payload.get("text") or "").strip()
                if text and not entry["player_input"]:
                    entry["player_input"] = text
                actor = str(
                    payload.get("acting_entity_id")
                    or payload.get("actor_id")
                    or row.actor_id
                    or "player"
                ).strip()
                if actor:
                    entry["acting_entity_id"] = actor
            elif event_type == "companion_action":
                text = str(
                    payload.get("text") or payload.get("player_input") or ""
                ).strip()
                if text and not entry["companion_action"]:
                    entry["companion_action"] = text
                entry["acting_entity_id"] = "companion"
                cname = str(payload.get("name") or "").strip()
                if cname and not entry["companion_name"]:
                    entry["companion_name"] = cname
            elif event_type == "turn_handoff":
                message = str(payload.get("message") or "").strip()
                if message:
                    entry["turn_handoff"] = {
                        "next_actor": str(payload.get("next_actor") or "player"),
                        "next_name": str(payload.get("next_name") or ""),
                        "message": message,
                    }
            elif event_type == "referee_ruling":
                tier = str(payload.get("ruling_tier") or "").strip()
                if tier:
                    entry["ruling_tier"] = tier
                reject_msg = str(payload.get("reject_message") or "").strip()
                if tier == "reject_overreach" or reject_msg:
                    entry["verifier_notices"].append(
                        {
                            "code": "reject_overreach",
                            "message": reject_msg
                            or str(payload.get("ruling_reason") or "越权行动已被规则校验拦截。"),
                            "severity": "error",
                        }
                    )
            elif event_type == "dice_roll":
                is_hidden = bool(payload.get("is_hidden", False))
                roll_keys = (
                    "label",
                    "dice_expr",
                    "rolls",
                    "total",
                    "target",
                    "tier",
                    "success",
                    "critical",
                    "fumble",
                    "actor_id",
                    "actor_name",
                    "skill",
                    "skill_name",
                    "kind",
                    "ruleset",
                    "is_hidden",
                    "state_delta",
                )
                roll_card = {
                    key: payload[key] for key in roll_keys if key in payload
                }
                if is_hidden:
                    for hidden_key in ("rolls", "total", "target"):
                        roll_card.pop(hidden_key, None)
                    roll_card["is_hidden"] = True
                if roll_card:
                    entry["dice_rolls"].append(roll_card)
            elif event_type == "verifier_reject":
                msg = str(
                    payload.get("message")
                    or payload.get("reason")
                    or payload.get("code")
                    or "规则校验拦截了该操作。"
                ).strip()
                if msg:
                    entry["verifier_notices"].append(
                        {
                            "code": str(payload.get("code") or "verifier_reject"),
                            "message": msg,
                            "severity": str(payload.get("severity") or "error"),
                        }
                    )
            elif event_type == "narration":
                text = str(payload.get("narration") or payload.get("text") or "").strip()
                if text:
                    narrations.setdefault(turn_seq, []).append(text)
            elif event_type == "companion_speak":
                speech = str(
                    payload.get("public_speech")
                    or payload.get("speech")
                    or payload.get("text")
                    or ""
                ).strip()
                if speech:
                    speeches.setdefault(turn_seq, []).append(speech)
                cname = str(payload.get("name") or "").strip()
                if cname and not entry["companion_name"]:
                    entry["companion_name"] = cname
            elif event_type in ("director_trigger", "clock_tick", "clue_unlocked", "session_ended"):
                director_item = _public_director_record(event_type, payload)
                if director_item:
                    entry["director_events"].append(director_item)
            elif event_type == "op_applied":
                op_name = str(payload.get("op") or "").strip()
                if op_name in ("short_rest", "long_rest"):
                    desc = str(payload.get("description") or "").strip()
                    if desc:
                        entry["director_events"].append(
                            {
                                "kind": op_name,
                                "title": "短休" if op_name == "short_rest" else "长休",
                                "text": desc,
                            }
                        )

        ordered: list[dict[str, Any]] = []
        for turn_seq in sorted(turns.keys()):
            item = turns[turn_seq]
            if turn_seq in narrations:
                item["narration"] = "\n\n".join(narrations[turn_seq])
            if turn_seq in speeches:
                item["companion_speech"] = "\n".join(speeches[turn_seq])
            ordered.append(item)

        return ordered[-limit:]

    # -------------------------------------------------------------------- facts
    async def get_active_facts(self, session_id: str) -> list[dict]:
        async with self.db.session() as session:
            result = await session.execute(
                select(WorldFactEdge)
                .where(
                    WorldFactEdge.session_id == session_id,
                    WorldFactEdge.valid_to_turn.is_(None),
                )
                .order_by(WorldFactEdge.valid_from_turn.asc(), WorldFactEdge.id.asc())
            )
            return [_fact_to_dict(row) for row in result.scalars().all()]

    async def get_facts_as_of(self, session_id: str, turn_number: int) -> list[dict]:
        """Active facts at the end of ``turn_number`` (valid_to is exclusive)."""

        turn_number = int(turn_number)
        async with self.db.session() as session:
            result = await session.execute(
                select(WorldFactEdge)
                .where(
                    WorldFactEdge.session_id == session_id,
                    WorldFactEdge.valid_from_turn <= turn_number,
                    (WorldFactEdge.valid_to_turn.is_(None))
                    | (WorldFactEdge.valid_to_turn > turn_number),
                )
                .order_by(WorldFactEdge.valid_from_turn.asc(), WorldFactEdge.id.asc())
            )
            return [_fact_to_dict(row) for row in result.scalars().all()]

    async def list_facts(
        self, session_id: str, *, include_expired: bool = False, limit: int = 500
    ) -> list[dict]:
        async with self.db.session() as session:
            statement = select(WorldFactEdge).where(WorldFactEdge.session_id == session_id)
            if not include_expired:
                statement = statement.where(WorldFactEdge.valid_to_turn.is_(None))
            statement = statement.order_by(
                WorldFactEdge.valid_from_turn.desc(), WorldFactEdge.id.desc()
            ).limit(max(1, int(limit)))
            result = await session.execute(statement)
            return [_fact_to_dict(row) for row in result.scalars().all()]

    async def get_fact_ledger(self, session_id: str, *, limit: int = 500) -> dict[str, list[dict]]:
        """Return both current and expired facts for the API facts ledger."""

        active = await self.get_active_facts(session_id)
        async with self.db.session() as session:
            result = await session.execute(
                select(WorldFactEdge)
                .where(
                    WorldFactEdge.session_id == session_id,
                    WorldFactEdge.valid_to_turn.is_not(None),
                )
                .order_by(WorldFactEdge.valid_to_turn.desc(), WorldFactEdge.id.desc())
                .limit(max(1, int(limit)))
            )
            expired = [_fact_to_dict(row) for row in result.scalars().all()]
        return {"active": active, "expired": expired}

    # ------------------------------------------------------- atomic turn commit
    async def _reconcile_facts(
        self,
        db_session: AsyncSession,
        session_id: str,
        turn_seq: int,
        facts: list[dict],
    ) -> None:
        """Close stale active edges and insert the desired active fact set."""

        desired: dict[tuple, dict] = {}
        for raw in facts or []:
            if isinstance(raw, BaseModel):
                raw = raw.model_dump(mode="json")
            if not isinstance(raw, dict):
                raise ValueError(f"fact must be a dict, got {type(raw).__name__}")
            predicate = str(raw.get("predicate") or "")
            if not predicate:
                continue
            subject_id = str(raw.get("subject_id") or raw.get("subject") or "")
            object_val = _fact_value(raw.get("object_val", raw.get("object", "")))
            meta = _fact_meta(raw.get("meta_json", raw.get("meta", {})))
            fingerprint = _fact_fingerprint(predicate, subject_id, object_val, meta)
            if fingerprint not in desired:
                desired[fingerprint] = {
                    "predicate": predicate,
                    "subject_id": subject_id,
                    "object_val": object_val,
                    "meta_json": meta,
                    "causal_event_id": raw.get("causal_event_id"),
                }

        result = await db_session.execute(
            select(WorldFactEdge).where(
                WorldFactEdge.session_id == session_id,
                WorldFactEdge.valid_to_turn.is_(None),
            )
        )
        kept: set[tuple] = set()
        for row in result.scalars().all():
            fingerprint = _fact_fingerprint(
                row.predicate, row.subject_id, row.object_val, row.meta_json or {}
            )
            if fingerprint in desired and fingerprint not in kept:
                kept.add(fingerprint)  # unchanged edge stays open
            else:
                row.valid_to_turn = turn_seq  # bi-temporal close

        for fingerprint, fact in desired.items():
            if fingerprint in kept:
                continue
            db_session.add(
                WorldFactEdge(
                    id=new_id(),
                    session_id=session_id,
                    predicate=fact["predicate"],
                    subject_id=fact["subject_id"],
                    object_val=fact["object_val"],
                    meta_json=_jsonable(fact["meta_json"]),
                    valid_from_turn=turn_seq,
                    valid_to_turn=None,
                    causal_event_id=fact.get("causal_event_id"),
                )
            )

    async def commit_turn(
        self,
        session_id: str,
        turn_seq: int,
        *,
        events: list[dict],
        state: dict,
        facts: list[dict] | None = None,
        turn_summary: str = "",
        ref_pointers: list | None = None,
        session_status: str = "active",
        pending_reaction: dict | None = None,
        ending_id: str | None = None,
        end_report: dict | None = None,
        npcs: Any = None,
        memories: list[dict] | None = None,
    ) -> Session:
        """Atomically persist events, facts, snapshot and session progress."""

        turn_seq = int(turn_seq)
        snapshot_state = _deep_json(state)
        if not isinstance(snapshot_state, dict):
            snapshot_state = {}
        snapshot_state["session_id"] = session_id
        snapshot_state["turn_number"] = turn_seq
        snapshot_state["status"] = session_status
        snapshot_state["pending_reaction"] = _jsonable(pending_reaction)
        snapshot_state["ending_id"] = ending_id

        async with self.db.session() as db_session:
            statement = select(Session).where(Session.id == session_id)
            row = (await db_session.execute(statement.with_for_update())).scalar_one_or_none()
            if row is None:
                raise ValueError(f"session {session_id!r} not found")

            event_rows = _build_events(
                session_id,
                turn_seq,
                events,
                start_index=await _next_event_index(db_session, session_id, turn_seq),
            )
            if event_rows:
                db_session.add_all(event_rows)
            if facts is not None:
                await self._reconcile_facts(db_session, session_id, turn_seq, facts)
            await _upsert_snapshot(
                db_session,
                session_id,
                turn_seq,
                snapshot_state,
                turn_summary=turn_summary,
                ref_pointers=ref_pointers,
            )

            npc_source = npcs
            if npc_source is None and isinstance(snapshot_state.get("npcs"), dict):
                npc_source = snapshot_state.get("npcs")
            if npc_source is not None:
                await _sync_npcs_in_session(
                    db_session, session_id, npc_source, turn_seq
                )
            if memories is not None:
                for memory in memories:
                    memory_row = _memory_row_from_payload(
                        session_id, turn_seq, memory
                    )
                    if memory_row is not None:
                        db_session.add(memory_row)

            if session_status:
                row.status = session_status
            elif not row.status:
                row.status = "active"
            row.current_turn = max(int(row.current_turn or 0), turn_seq)
            row.pending_reaction_json = (
                _jsonable(pending_reaction) if pending_reaction is not None else None
            )
            row.ending_id = ending_id
            if end_report is not None:
                row.end_report_json = _jsonable(end_report)
            row.state_revision = int(row.state_revision or 0) + 1
            row.updated_at = utcnow()
            await db_session.commit()
            await db_session.refresh(row)
            return row

    # -------------------------------------------------------------- fork / undo
    async def fork_from_turn(self, session_id: str, turn_number: int) -> Session:
        """Create a new session branching from the end of ``turn_number``."""

        turn_number = int(turn_number)
        async with self.db.session() as db_session:
            source = await db_session.get(Session, session_id)
            if source is None:
                raise ValueError(f"session {session_id!r} not found")
            if turn_number < 0 or turn_number > int(source.current_turn or 0):
                raise ValueError(
                    f"cannot fork from turn {turn_number}; session is at turn {source.current_turn}"
                )

            snap_result = await db_session.execute(
                select(SessionSnapshot)
                .where(
                    SessionSnapshot.session_id == session_id,
                    SessionSnapshot.turn_seq <= turn_number,
                )
                .order_by(SessionSnapshot.turn_seq.desc())
                .limit(1)
            )
            base_snapshot = snap_result.scalar_one_or_none()
            if base_snapshot is None:
                raise ValueError(f"no snapshot available at or before turn {turn_number}")
            base_state = _snapshot_state(base_snapshot)
            new_session_id = new_id()
            now = utcnow()

            new_session = Session(
                id=new_session_id,
                module_id=source.module_id,
                ruleset=source.ruleset,
                status="active",
                current_turn=turn_number,
                ending_id=None,
                forked_from_session_id=source.id,
                forked_at_turn=turn_number,
                player_vault_id=source.player_vault_id,
                state_revision=1,
                pending_reaction_json=None,
                end_report_json=None,
                created_at=now,
                updated_at=now,
            )
            db_session.add(new_session)

            old_events = list(
                (
                    await db_session.execute(
                        select(TurnEvent)
                        .where(
                            TurnEvent.session_id == session_id,
                            TurnEvent.turn_seq <= turn_number,
                        )
                        .order_by(
                            TurnEvent.turn_seq.asc(),
                            TurnEvent.event_index.asc(),
                            TurnEvent.id.asc(),
                        )
                    )
                )
                .scalars()
                .all()
            )
            event_id_map: dict[str, str] = {}
            for event in old_events:
                new_event_id = new_id()
                event_id_map[event.id] = new_event_id
                db_session.add(
                    TurnEvent(
                        id=new_event_id,
                        session_id=new_session_id,
                        turn_seq=event.turn_seq,
                        event_index=event.event_index,
                        event_type=event.event_type,
                        actor_id=event.actor_id,
                        location_id=event.location_id,
                        visibility=event.visibility,
                        witness_ids_json=_deep_json(event.witness_ids_json or []),
                        payload_json=_deep_json(event.payload_json or {}),
                        created_at=event.created_at,
                    )
                )

            old_snapshots = list(
                (
                    await db_session.execute(
                        select(SessionSnapshot)
                        .where(
                            SessionSnapshot.session_id == session_id,
                            SessionSnapshot.turn_seq <= turn_number,
                        )
                        .order_by(SessionSnapshot.turn_seq.asc())
                    )
                )
                .scalars()
                .all()
            )
            has_exact_snapshot = False
            for old_snapshot in old_snapshots:
                snap_state = _snapshot_state(old_snapshot)
                snap_state["session_id"] = new_session_id
                snap_state["turn_number"] = int(old_snapshot.turn_seq)
                snap_state["status"] = "active"
                snap_state["pending_reaction"] = None
                snap_state["ending_id"] = None
                db_session.add(
                    _make_snapshot_row(
                        new_session_id,
                        old_snapshot.turn_seq,
                        snap_state,
                        turn_summary=old_snapshot.turn_summary or "",
                        ref_pointers=_deep_json(old_snapshot.ref_pointers or []),
                    )
                )
                if int(old_snapshot.turn_seq) == turn_number:
                    has_exact_snapshot = True

            if not has_exact_snapshot:
                base_state = dict(base_state)
                base_state["session_id"] = new_session_id
                base_state["turn_number"] = turn_number
                base_state["status"] = "active"
                base_state["pending_reaction"] = None
                base_state["ending_id"] = None
                db_session.add(
                    _make_snapshot_row(
                        new_session_id,
                        turn_number,
                        base_state,
                        turn_summary=f"forked from {source.id} at turn {turn_number}",
                        ref_pointers=[f"[ref:turn_{turn_number}]"],
                    )
                )

            fact_result = await db_session.execute(
                select(WorldFactEdge).where(
                    WorldFactEdge.session_id == session_id,
                    WorldFactEdge.valid_from_turn <= turn_number,
                    (WorldFactEdge.valid_to_turn.is_(None))
                    | (WorldFactEdge.valid_to_turn > turn_number),
                )
            )
            for fact in fact_result.scalars().all():
                db_session.add(
                    WorldFactEdge(
                        id=new_id(),
                        session_id=new_session_id,
                        predicate=fact.predicate,
                        subject_id=fact.subject_id,
                        object_val=fact.object_val,
                        meta_json=_deep_json(fact.meta_json or {}),
                        valid_from_turn=fact.valid_from_turn,
                        valid_to_turn=None,
                        causal_event_id=event_id_map.get(
                            fact.causal_event_id or "", fact.causal_event_id
                        )
                        if fact.causal_event_id
                        else None,
                    )
                )

            source_npc_rows = list(
                (
                    await db_session.execute(
                        select(SessionNPCRow)
                        .where(SessionNPCRow.session_id == session_id)
                        .order_by(
                            SessionNPCRow.npc_id.asc(), SessionNPCRow.id.asc()
                        )
                    )
                )
                .scalars()
                .all()
            )
            source_npcs_by_id = {row.npc_id: row for row in source_npc_rows}
            base_npcs = base_state.get("npcs") if isinstance(base_state, dict) else None
            if isinstance(base_npcs, dict):
                for item in _normalize_npcs(base_npcs):
                    source_row = source_npcs_by_id.get(item["npc_id"])
                    if item.get("has_dynamic_flag"):
                        is_dynamic = bool(item["is_dynamic"])
                    elif source_row is not None:
                        is_dynamic = bool(source_row.is_dynamic)
                    else:
                        is_dynamic = bool(item["is_dynamic"])
                    if source_row is not None:
                        created_turn = _safe_int(source_row.created_turn, 0)
                        source_updated = _safe_int(source_row.updated_turn, 0)
                        updated_turn = (
                            source_updated
                            if source_updated <= turn_number
                            else turn_number
                        )
                        created_turn = min(created_turn, turn_number)
                    else:
                        created_turn = turn_number
                        updated_turn = turn_number
                    db_session.add(
                        SessionNPCRow(
                            id=new_id(),
                            session_id=new_session_id,
                            npc_id=item["npc_id"],
                            name=item["name"],
                            room_id=item["room_id"],
                            role=item["role"],
                            status=item["status"],
                            attitude=item["attitude"],
                            is_dynamic=is_dynamic,
                            state_json=_deep_json(item["state"]),
                            created_turn=created_turn,
                            updated_turn=updated_turn,
                        )
                    )
            else:
                for source_row in source_npc_rows:
                    if _safe_int(source_row.updated_turn, 0) > turn_number:
                        continue
                    db_session.add(
                        SessionNPCRow(
                            id=new_id(),
                            session_id=new_session_id,
                            npc_id=source_row.npc_id,
                            name=source_row.name or "",
                            room_id=source_row.room_id or "",
                            role=source_row.role or "",
                            status=source_row.status or "alive",
                            attitude=source_row.attitude or "neutral",
                            is_dynamic=bool(source_row.is_dynamic),
                            state_json=_deep_json(source_row.state_json or {}),
                            created_turn=_safe_int(source_row.created_turn, 0),
                            updated_turn=_safe_int(source_row.updated_turn, 0),
                        )
                    )

            old_memories = list(
                (
                    await db_session.execute(
                        select(SessionMemoryRow)
                        .where(
                            SessionMemoryRow.session_id == session_id,
                            SessionMemoryRow.turn_seq <= turn_number,
                        )
                        .order_by(
                            SessionMemoryRow.turn_seq.asc(),
                            SessionMemoryRow.created_at.asc(),
                            SessionMemoryRow.id.asc(),
                        )
                    )
                )
                .scalars()
                .all()
            )
            for memory in old_memories:
                embedding = (
                    _deep_json(memory.embedding_json)
                    if memory.embedding_json is not None
                    else None
                )
                db_session.add(
                    SessionMemoryRow(
                        id=new_id(),
                        session_id=new_session_id,
                        turn_seq=_safe_int(memory.turn_seq, 0),
                        content=memory.content or "",
                        tags_json=_deep_json(memory.tags_json or []),
                        embedding_json=embedding,
                        created_at=memory.created_at or utcnow(),
                    )
                )

            await db_session.commit()
            await db_session.refresh(new_session)
            return new_session

    # ---------------------------------------------------------- idempotency keys
    async def get_turn_request(self, session_id: str, client_request_id: str) -> dict | None:
        """Return the cached turn response for an idempotency key, if any."""

        async with self.db.session() as session:
            result = await session.execute(
                select(TurnRequest).where(
                    TurnRequest.session_id == session_id,
                    TurnRequest.client_request_id == client_request_id,
                )
            )
            row = result.scalar_one_or_none()
            if row is None:
                return None
            return _deep_json(row.response_json or {})

    async def save_turn_request(
        self, session_id: str, client_request_id: str, response: dict
    ) -> dict:
        data = _deep_json(response or {})
        try:
            async with self.db.session() as session:
                result = await session.execute(
                    select(TurnRequest).where(
                        TurnRequest.session_id == session_id,
                        TurnRequest.client_request_id == client_request_id,
                    )
                )
                row = result.scalar_one_or_none()
                if row is None:
                    session.add(
                        TurnRequest(
                            id=new_id(),
                            session_id=session_id,
                            client_request_id=str(client_request_id)[:191],
                            response_json=data,
                        )
                    )
                else:
                    row.response_json = data
                await session.commit()
                return data
        except IntegrityError:
            # Concurrent retry won the race: return the persisted response.
            async with self.db.session() as session:
                result = await session.execute(
                    select(TurnRequest).where(
                        TurnRequest.session_id == session_id,
                        TurnRequest.client_request_id == client_request_id,
                    )
                )
                row = result.scalar_one_or_none()
                return _deep_json(row.response_json or {}) if row else data

    # -------------------------------------------------------- cold history (RAG)
    async def get_turn_by_ref(self, session_id: str, turn_seq: Any) -> dict | None:
        """Return a verbatim, public-only archive of one exact turn."""

        turn = _parse_turn_ref(turn_seq)
        if turn is None:
            return None
        sid = str(session_id)
        async with self.db.session() as session:
            event_result = await session.execute(
                select(TurnEvent)
                .where(
                    TurnEvent.session_id == sid,
                    TurnEvent.turn_seq == turn,
                    TurnEvent.visibility == "public",
                )
                .order_by(
                    TurnEvent.event_index.asc(),
                    TurnEvent.id.asc(),
                )
                .limit(5000)
            )
            event_rows = list(event_result.scalars().all())
            snapshot_result = await session.execute(
                select(SessionSnapshot)
                .where(
                    SessionSnapshot.session_id == sid,
                    SessionSnapshot.turn_seq == turn,
                )
                .limit(1)
            )
            snapshot_row = snapshot_result.scalar_one_or_none()

        events: list[dict] = []
        for row in event_rows:
            event = _sanitize_public_event(_event_to_dict(row))
            if _is_public_event_dict(event):
                events.append(event)
        if not events and snapshot_row is None:
            return None

        snapshot_state: dict | None = None
        snapshot_summary = ""
        if snapshot_row is not None:
            snapshot_summary = str(snapshot_row.turn_summary or "").strip()
            safe_state = _sanitize_public_value(_snapshot_state(snapshot_row))
            snapshot_state = _deep_json(safe_state) if isinstance(safe_state, dict) else {}

        texts = _public_turn_texts(events)
        excerpt = texts["excerpt"]
        summary = snapshot_summary or _compact_summary(
            texts["narration"] or texts["player_input"] or excerpt, 240
        )
        result: dict[str, Any] = {
            "turn_seq": turn,
            "ref": f"turn_{turn}",
            "summary": summary,
            "narration": texts["narration"],
            "player_input": texts["player_input"],
            "events": events,
            "excerpt": excerpt,
            "text": excerpt,
            "content": excerpt,
        }
        if snapshot_state is not None:
            result["snapshot"] = snapshot_state
        return result

    async def list_cold_history_pointers(
        self, session_id: str, exclude_recent: int = 6
    ) -> list[dict]:
        """Compact ``[ref:turn_N | summary]`` pointers for older turns."""

        try:
            exclude_recent = max(0, int(exclude_recent))
        except (TypeError, ValueError):
            exclude_recent = 6
        sid = str(session_id)
        async with self.db.session() as session:
            session_row = await session.get(Session, sid)
            snap_rows = list(
                (
                    await session.execute(
                        select(SessionSnapshot)
                        .where(SessionSnapshot.session_id == sid)
                        .order_by(SessionSnapshot.turn_seq.asc())
                    )
                )
                .scalars()
                .all()
            )
            event_rows = list(
                (
                    await session.execute(
                        select(TurnEvent)
                        .where(
                            TurnEvent.session_id == sid,
                            TurnEvent.visibility == "public",
                        )
                        .order_by(
                            TurnEvent.turn_seq.asc(),
                            TurnEvent.event_index.asc(),
                            TurnEvent.id.asc(),
                        )
                        .limit(10000)
                    )
                )
                .scalars()
                .all()
            )

        snap_by_turn = {int(row.turn_seq): row for row in snap_rows}
        events_by_turn: dict[int, list[dict]] = {}
        for row in event_rows:
            event = _event_to_dict(row)
            if not _is_public_event_dict(event):
                continue
            turn = int(row.turn_seq or 0)
            events_by_turn.setdefault(turn, []).append(event)
        known_turns = set(snap_by_turn.keys()) | set(events_by_turn.keys())
        if not known_turns:
            return []
        max_turn = max(known_turns)
        if session_row is not None:
            max_turn = max(max_turn, _safe_int(session_row.current_turn, 0))
        cutoff = max_turn - exclude_recent
        pointers: list[dict] = []
        for turn in sorted(t for t in known_turns if 0 < t <= cutoff):
            snapshot_row = snap_by_turn.get(turn)
            source = (
                str(snapshot_row.turn_summary or "").strip()
                if snapshot_row is not None
                else ""
            )
            if not source:
                texts = _public_turn_texts(events_by_turn.get(turn, []))
                source = (
                    texts["narration"]
                    or texts["player_input"]
                    or texts["excerpt"]
                )
            summary = _compact_summary(source, 80)
            ref = f"turn_{turn}"
            pointer = (
                f"[ref:{ref} | {summary}]" if summary else f"[ref:{ref}]"
            )
            pointers.append(
                {
                    "turn_seq": turn,
                    "ref": ref,
                    "summary": summary,
                    "pointer": pointer,
                }
            )
        return pointers[-40:]

    async def search_cold_history(
        self, session_id: str, query: str, limit: int = 5
    ) -> list[dict]:
        """BM25 search across public turn events (Chinese bigrams + words).

        Each hit carries ``turn_seq``, ``snippet`` (with ``[ref:turn_N]``),
        ``ref``, ``score`` plus the verbatim public ``excerpt``/``content``.
        """

        query = _normalize_text(query)
        if not query:
            return []
        try:
            limit = max(1, min(int(limit), 20))
        except (TypeError, ValueError):
            limit = 5

        public_events = await self.get_events(session_id, public_only=True, limit=5000)
        grouped_docs: dict[int, list[str]] = {}
        grouped_events: dict[int, list[dict]] = {}
        for event in public_events:
            if not _is_public_event_dict(event):
                continue
            if str(event.get("event_type") or "") == "opening_message":
                continue
            turn = int(event.get("turn_seq") or 0)
            raw_payload = event.get("payload_json", event.get("payload"))
            if not isinstance(raw_payload, dict):
                raw_payload = {}
            payload = _sanitize_public_value(raw_payload)
            if not isinstance(payload, dict):
                payload = {}
            event_type = str(event.get("event_type") or "")
            human = _public_event_human_text(event_type, payload)
            flat = _flatten_text(payload).strip()
            piece = " ".join(part for part in (human, flat) if part)
            if not piece:
                continue
            grouped_docs.setdefault(turn, []).append(piece)
            grouped_events.setdefault(turn, []).append(event)
        if not grouped_docs:
            return []

        turns = sorted(grouped_docs.keys())
        documents = [" ".join(grouped_docs[turn]) for turn in turns]
        doc_tokens = [_tokenize(document) for document in documents]
        query_tokens = _tokenize(query)
        scores = _bm25_scores(doc_tokens, query_tokens)
        normalized_query = re.sub(r"\s+", "", query).lower()
        for index, document in enumerate(documents):
            normalized_doc = re.sub(r"\s+", "", document).lower()
            if normalized_query and normalized_query in normalized_doc:
                scores[index] += 3.0 + min(
                    2.0, normalized_doc.count(normalized_query) * 0.5
                )

        ranked = sorted(
            ((scores[index], turns[index], index) for index in range(len(turns))),
            key=lambda item: (item[0], item[1]),
            reverse=True,
        )
        results: list[dict] = []
        for score, turn, index in ranked:
            if score <= 0:
                continue
            turn_events = grouped_events.get(turn, [])
            texts = _public_turn_texts(turn_events)
            excerpt = texts["excerpt"] or documents[index]
            snippet_source = _snippet_source_for_turn(
                turn_events, excerpt, documents[index]
            )
            snippet = _make_snippet(snippet_source, query, turn)
            results.append(
                {
                    "turn_seq": turn,
                    "snippet": snippet,
                    "ref": f"turn_{turn}",
                    "score": round(float(score), 4),
                    "excerpt": excerpt,
                    "content": excerpt,
                    "text": excerpt,
                }
            )
            if len(results) >= limit:
                break
        return results

    # -------------------------------------------------------------- rulebooks
    @staticmethod
    def rulebook_chunk_to_dict(row: RulebookChunkRow) -> dict:
        return rulebook_chunk_to_dict(row)

    @staticmethod
    def rulebook_row_to_dict(row: RulebookRow) -> dict:
        return rulebook_row_to_dict(row)

    async def save_rulebook(self, meta: dict, chunks: list[dict]) -> RulebookRow:
        """Upsert a custom rulebook and fully replace its text chunks."""

        data = meta if isinstance(meta, dict) else {}
        rulebook_id = str(data.get("rulebook_id") or new_id("rb_"))[:64]
        title = str(data.get("title") or "未命名规则书")[:200]
        ruleset = str(data.get("ruleset") or "coc7e")[:16]
        source_type = str(data.get("source_type") or "txt")[:16]
        filename = str(data.get("filename") or "")[:255]
        page_count = _safe_int(data.get("page_count"), 1)
        chapters = data.get("chapters") or []
        if isinstance(chapters, str):
            chapters = [chapters]
        if not isinstance(chapters, (list, tuple)):
            chapters = []
        chapters = _jsonable([str(item)[:200] for item in chapters][:200])
        created_at = _parse_created_at(data.get("created_at"))

        chunk_payloads: list[dict[str, Any]] = []
        for index, raw in enumerate(chunks or []):
            if isinstance(raw, BaseModel):
                raw = raw.model_dump(mode="json")
            if not isinstance(raw, dict):
                continue
            page_num = raw.get("page_num")
            if page_num is None or (isinstance(page_num, str) and not page_num.strip()):
                page_num = None
            else:
                page_num = _safe_int(page_num, 0)
            chunk_payloads.append(
                {
                    "rulebook_id": rulebook_id,
                    "ruleset": str(raw.get("ruleset") or ruleset)[:16],
                    "chapter": str(raw.get("chapter") or "")[:200],
                    "page_num": page_num,
                    "chunk_index": _safe_int(raw.get("chunk_index"), index),
                    "title": str(raw.get("title") or "")[:200],
                    "content": str(raw.get("content") or ""),
                    "keywords": str(raw.get("keywords") or ""),
                }
            )
        chunk_payloads.sort(key=lambda item: item["chunk_index"])
        computed_chars = sum(len(item["content"]) for item in chunk_payloads)
        char_count = _safe_int(data.get("char_count"), computed_chars)
        if char_count <= 0:
            char_count = computed_chars

        async with self.db.session() as session:
            row = await session.get(RulebookRow, rulebook_id)
            if row is None:
                row = RulebookRow(rulebook_id=rulebook_id, created_at=created_at or utcnow())
                session.add(row)
            elif created_at is not None:
                row.created_at = created_at
            row.title = title
            row.ruleset = ruleset
            row.source_type = source_type
            row.filename = filename
            row.page_count = page_count
            row.chunk_count = len(chunk_payloads)
            row.char_count = char_count
            row.chapters_json = chapters

            await session.execute(
                delete(RulebookChunkRow).where(RulebookChunkRow.rulebook_id == rulebook_id)
            )
            session.add_all(
                [RulebookChunkRow(**payload) for payload in chunk_payloads]
            )
            await session.commit()
            await session.refresh(row)
            return row

    async def list_rulebooks(self, ruleset: str | None = None) -> list[RulebookRow]:
        """Return custom rulebooks newest-first, optionally by ruleset."""

        async with self.db.session() as session:
            statement = select(RulebookRow)
            if ruleset:
                statement = statement.where(RulebookRow.ruleset == str(ruleset).lower())
            statement = statement.order_by(
                RulebookRow.created_at.desc(), RulebookRow.rulebook_id.asc()
            )
            result = await session.execute(statement)
            return list(result.scalars().all())

    async def get_rulebook(self, rulebook_id: str) -> RulebookRow | None:
        async with self.db.session() as session:
            return await session.get(RulebookRow, str(rulebook_id))

    async def list_rulebook_chunks(
        self, ruleset: str | None = None, rulebook_id: str | None = None
    ) -> list[RulebookChunkRow]:
        """Return chunks ordered by rulebook then chunk index.

        A transient ``source_book`` attribute (the rulebook title) is attached
        to each returned row so ``rulebook_chunk_to_dict`` can cite its owner.
        """

        async with self.db.session() as session:
            statement = select(RulebookChunkRow)
            if ruleset:
                statement = statement.where(
                    RulebookChunkRow.ruleset == str(ruleset).lower()
                )
            if rulebook_id:
                statement = statement.where(
                    RulebookChunkRow.rulebook_id == str(rulebook_id)
                )
            statement = statement.order_by(
                RulebookChunkRow.rulebook_id.asc(),
                RulebookChunkRow.chunk_index.asc(),
                RulebookChunkRow.id.asc(),
            )
            rows = list((await session.execute(statement)).scalars().all())
            if rows:
                title_result = await session.execute(
                    select(RulebookRow.rulebook_id, RulebookRow.title)
                )
                titles = {str(key): str(value or "") for key, value in title_result.all()}
                for row in rows:
                    row.source_book = titles.get(str(row.rulebook_id), "")
            return rows

    async def delete_rulebook(self, rulebook_id: str) -> bool:
        """Delete a custom rulebook and all its chunks; report whether it existed."""

        async with self.db.session() as session:
            row = await session.get(RulebookRow, str(rulebook_id))
            if row is None:
                return False
            await session.execute(
                delete(RulebookChunkRow).where(
                    RulebookChunkRow.rulebook_id == str(rulebook_id)
                )
            )
            await session.delete(row)
            await session.commit()
            return True


# --------------------------------------------------------- snapshot serialisation
def _dict_or_wrap(value: Any) -> dict:
    value = _jsonable(value)
    if isinstance(value, dict):
        return value
    return {} if value is None else {"value": value}


def _snapshot_columns(state: dict) -> dict[str, Any]:
    state = state if isinstance(state, dict) else {}
    rooms = state.get("rooms_state")
    if not isinstance(rooms, dict):
        rooms = {
            "current_room_id": state.get("current_room_id"),
            "unlocked_doors": state.get("unlocked_doors", []),
            "room_objects": state.get("room_objects", {}),
        }
    else:
        rooms = _dict_or_wrap(rooms)
        if state.get("current_room_id") and not rooms.get("current_room_id"):
            rooms = dict(rooms)
            rooms["current_room_id"] = state.get("current_room_id")

    combat = state.get("combat_state")
    if not isinstance(combat, dict):
        combat = {
            "in_combat": bool(state.get("in_combat", False)),
            "zone_map": state.get("zone_map", {}),
        }
    else:
        combat = _dict_or_wrap(combat)

    clues = state.get("discovered_clues")
    if clues is None:
        clues = state.get("unlocked_clues")
    if clues is None:
        clues = []
    if isinstance(clues, (set, tuple)):
        clues = list(clues)
    if not isinstance(clues, list):
        clues = [clues]

    minutes = state.get("in_game_minutes", 1380)
    try:
        minutes = int(minutes)
    except (TypeError, ValueError):
        minutes = 1380

    companion = state.get("companion")
    return {
        "player_sheet": _dict_or_wrap(state.get("player") or {}),
        "companion_sheet": _dict_or_wrap(companion) if companion is not None else None,
        "npcs": _dict_or_wrap(state.get("npcs") or {}),
        "rooms_state": _jsonable(rooms),
        "clocks": _dict_or_wrap(state.get("clocks") or {}),
        "unlocked_clues": _jsonable(clues),
        "in_game_minutes": minutes,
        "combat_state": _jsonable(combat),
        "state_json": _deep_json(state),
    }


def _apply_snapshot_columns(
    row: SessionSnapshot,
    state: dict,
    *,
    turn_summary: str = "",
    ref_pointers: list | None = None,
) -> None:
    for key, value in _snapshot_columns(state).items():
        setattr(row, key, value)
    row.turn_summary = str(turn_summary or "")
    row.ref_pointers = _jsonable(ref_pointers or [])


def _make_snapshot_row(
    session_id: str,
    turn_seq: int,
    state: dict,
    *,
    turn_summary: str = "",
    ref_pointers: list | None = None,
) -> SessionSnapshot:
    row = SessionSnapshot(
        id=new_id(), session_id=session_id, turn_seq=int(turn_seq), created_at=utcnow()
    )
    _apply_snapshot_columns(
        row, state, turn_summary=turn_summary, ref_pointers=ref_pointers
    )
    return row


async def _upsert_snapshot(
    db_session: AsyncSession,
    session_id: str,
    turn_seq: int,
    state: dict,
    *,
    turn_summary: str = "",
    ref_pointers: list | None = None,
) -> SessionSnapshot:
    result = await db_session.execute(
        select(SessionSnapshot).where(
            SessionSnapshot.session_id == session_id,
            SessionSnapshot.turn_seq == int(turn_seq),
        )
    )
    row = result.scalar_one_or_none()
    if row is None:
        row = _make_snapshot_row(
            session_id,
            turn_seq,
            state,
            turn_summary=turn_summary,
            ref_pointers=ref_pointers,
        )
        db_session.add(row)
    else:
        _apply_snapshot_columns(
            row, state, turn_summary=turn_summary, ref_pointers=ref_pointers
        )
    return row


def _snapshot_state(row: SessionSnapshot | None) -> dict:
    if row is None:
        return {}
    stored = row.state_json or {}
    if isinstance(stored, dict) and stored:
        state = _deep_json(stored)
        if isinstance(state, dict):
            state.setdefault("session_id", row.session_id)
            state.setdefault("turn_number", int(row.turn_seq))
            return state
    rooms = row.rooms_state if isinstance(row.rooms_state, dict) else {}
    combat = row.combat_state if isinstance(row.combat_state, dict) else {}
    return _deep_json(
        {
            "session_id": row.session_id,
            "turn_number": int(row.turn_seq),
            "player": row.player_sheet or {},
            "companion": row.companion_sheet,
            "npcs": row.npcs or {},
            "current_room_id": rooms.get("current_room_id", ""),
            "unlocked_doors": rooms.get("unlocked_doors", []),
            "room_objects": rooms.get("room_objects", {}),
            "clocks": row.clocks or {},
            "discovered_clues": row.unlocked_clues or [],
            "in_game_minutes": row.in_game_minutes,
            "in_combat": bool(combat.get("in_combat", False)),
            "zone_map": combat.get("zone_map", {}),
        }
    )


# -------------------------------------------------------- cold history helpers
_CJK_RUN_RE = re.compile(r"[㐀-䶿一-鿿]+")
_WORD_RE = re.compile(r"[a-zA-Z0-9_]+")


def _flatten_text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, dict):
        parts = [_flatten_text(item) for item in value.values()]
        return " ".join(part for part in parts if part)
    if isinstance(value, (list, tuple, set)):
        parts = [_flatten_text(item) for item in value]
        return " ".join(part for part in parts if part)
    return ""


def _tokenize(text: str) -> list[str]:
    """Chinese character bigrams + latin/digit words (lower-cased)."""

    text = (text or "").lower()
    tokens: list[str] = []
    for run in _CJK_RUN_RE.findall(text):
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[index : index + 2] for index in range(len(run) - 1))
            if len(run) > 2:
                tokens.append(run)
    tokens.extend(_WORD_RE.findall(text))
    return tokens


def _bm25_scores(
    doc_tokens: list[list[str]],
    query_tokens: list[str],
    *,
    k1: float = 1.5,
    b: float = 0.75,
) -> list[float]:
    doc_count = len(doc_tokens)
    unique_query = list(dict.fromkeys(query_tokens))
    if doc_count == 0 or not unique_query:
        return [0.0] * doc_count
    average_length = sum(len(doc) for doc in doc_tokens) / doc_count or 1.0
    document_freq: dict[str, int] = {}
    for term in unique_query:
        document_freq[term] = sum(1 for doc in doc_tokens if term in doc)
    scores: list[float] = []
    for doc in doc_tokens:
        doc_length = len(doc) or 1
        counts = Counter(doc)
        score = 0.0
        for term in unique_query:
            term_freq = counts.get(term, 0)
            if term_freq <= 0:
                continue
            freq = document_freq[term]
            idf = math.log(1.0 + (doc_count - freq + 0.5) / (freq + 0.5))
            denominator = term_freq + k1 * (1.0 - b + b * doc_length / average_length)
            score += idf * (term_freq * (k1 + 1.0)) / denominator
        scores.append(score)
    return scores


def _make_snippet(text: str, query: str, turn_seq: int, width: int = 170) -> str:
    marker = f"[ref:turn_{turn_seq}] "
    clean = re.sub(r"\s+", " ", text or "").strip()
    if not clean:
        return marker
    position = clean.lower().find(query.strip().lower()) if query.strip() else -1
    if position >= 0:
        start = max(0, position - 40)
    else:
        start = 0
    end = min(len(clean), start + width)
    chunk = clean[start:end]
    if start > 0:
        chunk = "…" + chunk
    if end < len(clean):
        chunk = chunk + "…"
    return marker + chunk


_FORBIDDEN_PUBLIC_KEYS = {
    "gm_truth",
    "gm_only",
    "private_monologue",
    "private_ho",
    "ho",
    "secret",
    "secret_keywords",
    "directive",
    "blueprint",
    "blueprint_json",
    "raw_text",
    "end_report_json",
    "companion_monologues",
}


def _sanitize_public_value(value: Any) -> Any:
    """Recursively remove any spoiler/GM-only fields from public payloads."""

    if isinstance(value, dict):
        return {
            str(key): _sanitize_public_value(item)
            for key, item in value.items()
            if str(key).lower() not in _FORBIDDEN_PUBLIC_KEYS
        }
    if isinstance(value, list):
        return [_sanitize_public_value(item) for item in value]
    if isinstance(value, tuple):
        return [_sanitize_public_value(item) for item in value]
    return value


_PRIVATE_EVENT_TYPES = {
    "gm_only",
    "private_monologue",
    "private",
    "entity_only",
    "gm_note",
    "gm_truth",
    "internal",
    "system_private",
}


def _parse_turn_ref(value: Any) -> int | None:
    """Parse ``5`` / ``"5"`` / ``"turn_5"`` / ``"[ref:turn_5]"`` into a turn."""

    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float):
        if value.is_integer() and value >= 0:
            return int(value)
        return None
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    match = re.search(r"turn[\s_\-]*(\d+)", text, re.IGNORECASE)
    if match:
        return int(match.group(1))
    match = re.search(r"\[\s*ref\s*:\s*(\d+)\s*\]", text, re.IGNORECASE)
    if match:
        return int(match.group(1))
    return None


def _is_public_event_dict(event: dict) -> bool:
    visibility = str(event.get("visibility") or "").strip().lower()
    if visibility != "public":
        return False
    event_type = str(event.get("event_type") or "").strip().lower()
    if event_type in _PRIVATE_EVENT_TYPES:
        return False
    if "private" in event_type or "gm_only" in event_type or "gm_truth" in event_type:
        return False
    return True


def _sanitize_public_event(event: dict) -> dict:
    payload = event.get("payload_json")
    if not isinstance(payload, dict):
        payload = event.get("payload")
    if not isinstance(payload, dict):
        payload = {}
    safe_payload = _sanitize_public_value(payload)
    if not isinstance(safe_payload, dict):
        safe_payload = {}
    result = dict(event)
    result["payload_json"] = _deep_json(safe_payload)
    result["payload"] = _deep_json(safe_payload)
    return result


def _payload_text(payload: dict, keys: tuple[str, ...]) -> str:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, str):
            cleaned = value.strip()
            if cleaned:
                return cleaned
        elif value is not None and value != {} and value != []:
            flattened = _flatten_text(value).strip()
            if flattened:
                return flattened
    return ""


def _public_event_human_text(event_type: str, payload: dict) -> str:
    kind = str(event_type or "")
    if kind == "narration":
        return _payload_text(payload, ("narration", "text"))
    if kind == "player_action":
        return _payload_text(payload, ("player_input", "text", "action"))
    if kind == "companion_action":
        return _payload_text(payload, ("text", "player_input", "action"))
    if kind == "turn_handoff":
        return _payload_text(payload, ("message",))
    if kind == "companion_speak":
        return _payload_text(payload, ("public_speech", "speech", "text"))
    if kind == "referee_ruling":
        return _payload_text(
            payload, ("reject_message", "ruling_reason", "text", "message")
        )
    return _flatten_text(payload).strip()


def _public_turn_texts(events: list[dict]) -> dict[str, str]:
    narration_parts: list[str] = []
    player_input = ""
    excerpts: list[str] = []
    seen: set[str] = set()
    for event in events or []:
        if not isinstance(event, dict) or not _is_public_event_dict(event):
            continue
        raw_payload = event.get("payload_json", event.get("payload"))
        if not isinstance(raw_payload, dict):
            raw_payload = {}
        payload = _sanitize_public_value(raw_payload)
        if not isinstance(payload, dict):
            payload = {}
        event_type = str(event.get("event_type") or "")
        text = _public_event_human_text(event_type, payload)
        if text and text not in seen:
            seen.add(text)
            excerpts.append(text)
        if event_type == "narration":
            piece = _payload_text(payload, ("narration", "text"))
            if piece:
                narration_parts.append(piece)
        elif event_type == "player_action":
            piece = _payload_text(payload, ("player_input", "text", "action"))
            if piece and not player_input:
                player_input = piece
    return {
        "narration": "\n\n".join(narration_parts),
        "player_input": player_input,
        "excerpt": "\n".join(excerpts),
    }


def _snippet_source_for_turn(
    events: list[dict], excerpt: str, document: str = ""
) -> str:
    best = ""
    for event in events or []:
        if not isinstance(event, dict) or not _is_public_event_dict(event):
            continue
        event_type = str(event.get("event_type") or "")
        if event_type not in ("narration", "player_action", "companion_action"):
            continue
        raw_payload = event.get("payload_json", event.get("payload"))
        if not isinstance(raw_payload, dict):
            raw_payload = {}
        payload = _sanitize_public_value(raw_payload)
        if not isinstance(payload, dict):
            payload = {}
        text = _public_event_human_text(event_type, payload)
        if len(text) > len(best):
            best = text
    return best or excerpt or document


def _compact_summary(text: Any, limit: int = 80) -> str:
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(clean) <= limit:
        return clean
    if limit <= 1:
        return clean[:limit]
    return clean[: limit - 1].rstrip() + "…"


def _public_director_record(event_type: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    if event_type == "clock_tick":
        title = str(payload.get("title") or payload.get("clock_id") or "危机时钟")
        ticks = payload.get("ticks")
        max_ticks = payload.get("max_ticks")
        text = str(payload.get("text") or "").strip()
        if not text:
            text = (
                f"{title} 推进至 {ticks}/{max_ticks}"
                if ticks is not None and max_ticks is not None
                else f"{title} 推进"
            )
        return {"kind": "clock_tick", "title": title, "text": text}
    if event_type == "clue_unlocked":
        title = str(payload.get("title") or payload.get("clue_id") or "新线索")
        summary = str(payload.get("summary") or "").strip()
        return {
            "kind": "clue_unlocked",
            "clue_id": str(payload.get("clue_id") or ""),
            "title": f"解锁线索：{title}",
            "text": summary or title,
        }
    if event_type == "session_ended":
        title = str(payload.get("ending_title") or payload.get("ending_id") or "终幕")
        summary = str(payload.get("summary") or "").strip()
        return {
            "kind": "session_ended",
            "ending_id": payload.get("ending_id"),
            "ending_kind": payload.get("ending_kind"),
            "title": title,
            "text": summary or f"本局已达成结局：{title}",
        }
    title = str(payload.get("title") or "").strip()
    text = str(payload.get("text") or payload.get("message") or "").strip()
    if not title and not text:
        return None
    record: dict[str, Any] = {
        "kind": str(payload.get("kind") or "director_trigger"),
        "text": text[:600],
    }
    if title:
        record["title"] = title[:120]
    if payload.get("reason"):
        record["reason"] = str(payload.get("reason"))[:80]
    return record


def _chronicle_entry_key(entry: Any) -> str:
    if isinstance(entry, dict):
        sid = str(entry.get("session_id") or "").strip()
        if sid:
            return f"session:{sid}"
    return "json:" + json.dumps(_jsonable(entry), ensure_ascii=False, sort_keys=True)


def _merge_chronicle_history(existing: list[Any], incoming: list[Any]) -> list[Any]:
    """Append incoming chronicle items onto existing history without duplicates."""

    merged = list(existing)
    seen = {_chronicle_entry_key(item) for item in merged}
    for item in incoming:
        if item is None or item == {} or item == []:
            continue
        key = _chronicle_entry_key(item)
        if key in seen:
            # Refresh matching session entry in place if incoming has richer fields.
            if key.startswith("session:"):
                for idx, old in enumerate(merged):
                    if _chronicle_entry_key(old) == key:
                        merged[idx] = item
                        break
            continue
        seen.add(key)
        merged.append(item)
    return merged


__all__ = ["Repository", "rulebook_chunk_to_dict", "rulebook_row_to_dict"]

