"""Pure deterministic execution of the 20 atomic ops.

``RulesExecutor.execute`` mutates a ``SessionState`` (or a plain dict snapshot)
in place and never raises for ordinary invalid operations: failures are
reported as ``success=False`` with a human-readable ``error``.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from typing import Any

from . import coc7e, dice
from .dnd5e import (
    ability_modifier,
    actor_skill_modifier,
    can_reach,
    concentration_check,
    concentration_dc,
    condition_modifiers,
    long_rest,
    normalize_ability,
    normalize_condition,
    normalize_zone,
    proficiency_bonus,
    resolve_class,
    resolve_skill_name,
    roll_death_save,
    short_rest,
)
from .models import (
    AtomicOp,
    ConditionState,
    DiceRollResult,
    InventoryItem,
    NPCState,
    OpExecutionResult,
    SessionState,
)
from .public_locations import public_module_room_ids
from .srd_data import (
    get_catalog,
    get_coc_spell,
    get_dnd_spell,
    get_item,
    get_spell,
    normalize_ruleset,
)

_INT_RE = re.compile(r"^[+-]?\d+$")
_DAMAGE_TERM_RE = re.compile(r"([+-]?)\s*(?:(\d*)[dD](\d+)|(\d+)|DB)", re.IGNORECASE)


def _damage_terms(text: str) -> list[tuple[str, int, int, int]]:
    """Parse ``1D6+DB+2`` style expressions into rollable terms."""

    terms: list[tuple[str, int, int, int]] = []
    for match in _DAMAGE_TERM_RE.finditer(str(text or "")):
        sign = -1 if match.group(1) == "-" else 1
        if match.group(3):
            terms.append(("dice", sign, int(match.group(2) or 1), int(match.group(3))))
        elif match.group(4):
            terms.append(("flat", sign, int(match.group(4)), 0))
        elif "db" in match.group(0).strip().lower():
            terms.append(("db", sign, 0, 0))
    return terms


def _int(value: Any, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    if hasattr(value, "model_dump"):
        try:
            return value.model_dump(mode="json")
        except TypeError:  # pragma: no cover - older pydantic signature
            return value.model_dump()
    return {}


def _jsonable(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    return str(value)


def _to_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "y", "on", "是", "真", "有"}:
        return True
    if text in {"0", "false", "no", "n", "off", "否", "假", "无", ""}:
        return False
    return bool(value)


def _slugify_identifier(value: Any, *, prefix: str = "entity") -> str:
    text = str(value or "").strip().lower()
    slug = re.sub(r"[^0-9a-z一-鿿]+", "_", text).strip("_")
    if slug:
        return slug
    digest = hashlib.sha1(str(value or "").encode("utf-8")).hexdigest()[:8]
    return f"{prefix}_{digest}"


def _normalize_string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple, set)):
        result: list[str] = []
        for entry in value:
            if entry is None:
                continue
            text = str(entry).strip()
            if text and text not in result:
                result.append(text)
        return result
    text = str(value).strip()
    return [text] if text else []


def _normalize_tags(value: Any) -> list[str]:
    if value is None:
        return []
    raw_entries: list[Any]
    if isinstance(value, str):
        raw_entries = [part for part in re.split(r"[,，、]", value)]
    elif isinstance(value, (list, tuple, set)):
        raw_entries = list(value)
    else:
        raw_entries = [value]
    tags: list[str] = []
    for entry in raw_entries:
        if entry is None:
            continue
        text = str(entry).strip()
        if text and text not in tags:
            tags.append(text)
    return tags


def _normalize_dict_list(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if isinstance(value, (dict, str)) or hasattr(value, "model_dump"):
        entries: list[Any] = [value]
    elif isinstance(value, (list, tuple, set)):
        entries = list(value)
    else:
        entries = [value]
    result: list[dict[str, Any]] = []
    for entry in entries:
        if entry is None:
            continue
        if hasattr(entry, "model_dump"):
            try:
                entry = entry.model_dump(mode="json")
            except TypeError:  # pragma: no cover - older pydantic signature
                entry = entry.model_dump()
        if isinstance(entry, dict):
            result.append(_jsonable(entry))
        elif isinstance(entry, str):
            text = entry.strip()
            if text:
                result.append({"item_id": text, "name": text})
        else:
            text = str(entry)
            result.append({"item_id": text, "name": text})
    return result


def _normalize_skills(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return _jsonable(value)
    if isinstance(value, (list, tuple, set)):
        return {str(entry): 0 for entry in value if entry is not None and str(entry).strip()}
    if isinstance(value, str) and value.strip():
        return {value.strip(): 0}
    return {}


def _coerce_state(state: Any) -> tuple[SessionState, bool, dict[str, Any] | None]:
    if isinstance(state, SessionState):
        return state, False, None
    if isinstance(state, dict):
        return SessionState.model_validate(state), True, state
    if hasattr(state, "model_dump"):
        return SessionState.model_validate(state.model_dump(mode="json")), False, None
    raise TypeError("state must be a SessionState or dict snapshot")


def _sync_dict_state(target: dict[str, Any], model: SessionState) -> None:
    target.clear()
    target.update(model.model_dump(mode="json"))


def _op_name(raw: Any) -> str:
    if isinstance(raw, dict):
        return str(raw.get("op") or "")
    return str(getattr(raw, "op", "") or "")


def _normalize_op(raw: Any) -> tuple[AtomicOp, dict[str, Any]]:
    if isinstance(raw, AtomicOp):
        return raw, dict(raw.params)
    if hasattr(raw, "model_dump"):
        raw = raw.model_dump(mode="json")
    if not isinstance(raw, dict):
        raise ValueError("operation must be an AtomicOp or dict")
    raw_params = raw.get("params") or {}
    if hasattr(raw_params, "model_dump"):
        raw_params = raw_params.model_dump(mode="json")
    if not isinstance(raw_params, dict):
        raise ValueError("params must be a dict")
    extras = {k: v for k, v in raw.items() if k not in {"op", "actor_id", "target_id", "params"}}
    params = {**extras, **raw_params}
    op = AtomicOp.model_validate({
        "op": raw.get("op"),
        "actor_id": raw.get("actor_id") or "player",
        "target_id": raw.get("target_id"),
        "params": params,
    })
    return op, params


def _param(params: dict[str, Any], *names: str, default: Any = None) -> Any:
    for name in names:
        if name in params and params[name] is not None:
            return params[name]
    return default


def _module_dict(module: Any) -> dict[str, Any]:
    if module is None:
        return {}
    if isinstance(module, dict):
        return module
    return _as_dict(module)


def _module_rooms(module: dict[str, Any]) -> dict[str, dict[str, Any]]:
    rooms: dict[str, dict[str, Any]] = {}
    for room in module.get("rooms", []) or []:
        room = room if isinstance(room, dict) else _as_dict(room)
        if not isinstance(room, dict):
            continue
        room_id = str(room.get("room_id") or room.get("id") or "")
        if room_id:
            rooms[room_id] = room
    return rooms


def _module_clues(module: dict[str, Any]) -> dict[str, dict[str, Any]]:
    clues: dict[str, dict[str, Any]] = {}
    for clue in module.get("clues", []) or []:
        clue = clue if isinstance(clue, dict) else _as_dict(clue)
        if isinstance(clue, dict):
            clue_id = str(clue.get("clue_id") or clue.get("id") or "")
            if clue_id:
                clues[clue_id] = clue
    return clues


def _module_npcs(module: dict[str, Any]) -> list[dict[str, Any]]:
    result = []
    for entry in (module.get("npcs", []) or []):
        entry = entry if isinstance(entry, dict) else _as_dict(entry)
        if isinstance(entry, dict):
            result.append(entry)
    return result


def _module_companion(module: dict[str, Any]) -> dict[str, Any]:
    value = module.get("companion_template") or {}
    return value if isinstance(value, dict) else _as_dict(value)


def _entity_key(kind: str, actor: Any, state: SessionState) -> str:
    if kind == "player":
        return str(getattr(actor, "actor_id", "") or "player")
    if kind == "companion":
        return str(getattr(actor, "companion_id", "") or getattr(actor, "actor_id", "") or "companion")
    return str(getattr(actor, "npc_id", "") or getattr(actor, "actor_id", "") or getattr(actor, "name", "") or "npc")


def _get_entity(state: SessionState, entity_id: Any, default_player: bool = False) -> tuple[str, Any] | None:
    text = str(entity_id).strip() if entity_id is not None else ""
    if not text:
        return ("player", state.player) if default_player else None
    lowered = text.lower()
    player = state.player
    if lowered in {"player", "pc", "主角", "你", "调查员", "自己"} or text in {player.actor_id, player.name}:
        return ("player", player)
    companion = state.companion
    if companion is not None:
        aliases = {"companion", "ally", "队友", "同伴", "伙伴"}
        if (lowered in aliases or text in {companion.actor_id, companion.companion_id, companion.name}):
            return ("companion", companion)
    for key, npc in state.npcs.items():
        if text == key or text in {npc.actor_id, npc.npc_id, npc.name} or lowered == str(npc.name).lower():
            return ("npc", npc)
    return None


def _iter_entities(state: SessionState) -> Iterable[tuple[str, Any]]:
    yield "player", state.player
    if state.companion is not None:
        yield "companion", state.companion
    for _key, npc in state.npcs.items():
        yield "npc", npc


def _npc_spec(module: dict[str, Any], npc: Any) -> dict[str, Any]:
    ids = {str(getattr(npc, "npc_id", "") or ""), str(getattr(npc, "actor_id", "") or ""), str(getattr(npc, "name", "") or "")}
    for spec in _module_npcs(module):
        spec_ids = {str(spec.get("npc_id", "")), str(spec.get("actor_id", "")), str(spec.get("name", ""))}
        if ids & spec_ids:
            return spec
    return {}


def _inventory(state: SessionState, kind: str, actor: Any) -> list[Any]:
    if kind in {"player", "companion"}:
        return list(getattr(actor, "inventory", []) or [])
    npc_id = _entity_key(kind, actor, state)
    store = state.flags.setdefault("npc_inventories", {})
    if not isinstance(store, dict):
        store = {}
        state.flags["npc_inventories"] = store
    items = store.setdefault(npc_id, [])
    return items


def _write_inventory(state: SessionState, kind: str, actor: Any, items: list[Any]) -> None:
    if kind in {"player", "companion"}:
        actor.inventory = [item if isinstance(item, InventoryItem) else InventoryItem.model_validate(item) for item in items]
    else:
        npc_id = _entity_key(kind, actor, state)
        state.flags.setdefault("npc_inventories", {})[npc_id] = [
            item.model_dump(mode="json") if isinstance(item, InventoryItem) else dict(item) for item in items
        ]


def _item_id(item: Any) -> str:
    return str(getattr(item, "item_id", None) or (item.get("item_id") if isinstance(item, dict) else "") or (item.get("id") if isinstance(item, dict) else "") or "")


def _item_name(item: Any) -> str:
    return str(getattr(item, "name", None) or (item.get("name") if isinstance(item, dict) else "") or "")


def _item_get(item: Any, field: str, default: Any = None) -> Any:
    if isinstance(item, dict):
        return item.get(field, default)
    return getattr(item, field, default)


def _item_set(item: Any, field: str, value: Any) -> None:
    if isinstance(item, dict):
        item[field] = value
    else:
        setattr(item, field, value)


def _find_item(items: list[Any], item_id: Any = None, item_name: Any = None) -> Any | None:
    wanted_id = str(item_id or "").strip().lower()
    wanted_name = str(item_name or "").strip().lower()
    for item in items:
        if wanted_id and _item_id(item).lower() == wanted_id:
            return item
    for item in items:
        name = _item_name(item).lower()
        if wanted_name and (name == wanted_name or wanted_name in name or name in wanted_name):
            return item
    return None


def _inventory_has(items: list[Any], item_id: Any = None, item_name: Any = None) -> bool:
    return _find_item(items, item_id, item_name) is not None


def _conditions_list(state: SessionState, kind: str, actor: Any) -> list[Any]:
    if kind in {"player", "companion"}:
        return actor.conditions
    npc_id = _entity_key(kind, actor, state)
    store = state.flags.setdefault("npc_conditions", {})
    if not isinstance(store, dict):
        store = {}
        state.flags["npc_conditions"] = store
    return store.setdefault(npc_id, [])


def _condition_name(condition: Any) -> str:
    if isinstance(condition, dict):
        return str(condition.get("condition") or "")
    return str(getattr(condition, "condition", "") or "")


def _condition_get(condition: Any, field: str, default: Any = None) -> Any:
    if isinstance(condition, dict):
        return condition.get(field, default)
    return getattr(condition, field, default)


def _iter_condition_targets(state: SessionState) -> Iterable[tuple[str, Any, str, list[Any]]]:
    for kind, actor in _iter_entities(state):
        yield kind, actor, _entity_key(kind, actor, state), _conditions_list(state, kind, actor)


def _make_condition(condition: str, duration: Any, concentration: bool, source: Any) -> dict[str, Any]:
    return {
        "condition": condition,
        "duration_turns": int(duration) if duration is not None else None,
        "requires_concentration": bool(concentration),
        "source_actor_id": str(source) if source else None,
    }


def _add_condition(
    state: SessionState,
    kind: str,
    actor: Any,
    condition: str,
    *,
    duration: Any = None,
    concentration: bool = False,
    source: Any = None,
) -> dict[str, Any]:
    if not condition:
        return {}
    conditions = _conditions_list(state, kind, actor)
    kept = [c for c in conditions if _condition_name(c).lower() != condition.lower()]
    entry = _make_condition(condition, duration, concentration, source)
    kept.append(entry)
    if kind in {"player", "companion"}:
        actor.conditions = [ConditionState.model_validate(c) if isinstance(c, dict) else c for c in kept]
    else:
        conditions[:] = kept
    return entry


def _remove_condition_named(state: SessionState, kind: str, actor: Any, condition: str) -> list[Any]:
    conditions = _conditions_list(state, kind, actor)
    removed = [c for c in conditions if _condition_name(c).lower() == condition.lower()]
    kept = [c for c in conditions if _condition_name(c).lower() != condition.lower()]
    if kind in {"player", "companion"}:
        actor.conditions = [ConditionState.model_validate(c) if isinstance(c, dict) else c for c in kept]
    else:
        conditions[:] = kept
    return removed


def _clear_source_concentration(state: SessionState, source_id: str) -> list[dict[str, Any]]:
    dropped: list[dict[str, Any]] = []
    for kind, actor, actor_id, conditions in _iter_condition_targets(state):
        keep = []
        for condition in conditions:
            is_concentration = bool(_condition_get(condition, "requires_concentration", False))
            owner = str(_condition_get(condition, "source_actor_id", "") or "")
            if is_concentration and owner and owner == str(source_id):
                dropped.append({"target_id": actor_id, "condition": _condition_name(condition)})
            else:
                keep.append(condition)
        if len(keep) != len(conditions):
            if kind in {"player", "companion"}:
                actor.conditions = [ConditionState.model_validate(c) if isinstance(c, dict) else c for c in keep]
            else:
                conditions[:] = keep
        if kind in {"player", "companion"} and str(getattr(actor, "actor_id", "") or "") == str(source_id):
            actor.concentration = None
    for kind, actor in _iter_entities(state):
        if _entity_key(kind, actor, state) == str(source_id) and kind in {"player", "companion"}:
            actor.concentration = None
    return dropped


def _ruleset(state: SessionState) -> str:
    for value in (state.ruleset, getattr(state.player, "ruleset", "")):
        try:
            return normalize_ruleset(value)
        except (ValueError, AttributeError):
            continue
    return "coc7e"


def _actor_level(state: SessionState, kind: str, actor: Any) -> int:
    if kind == "player":
        return max(1, _int(getattr(actor, "level", 1), 1))
    value = state.flags.get(f"{kind}_level") or state.flags.get(f"{_entity_key(kind, actor, state)}_level")
    return max(1, _int(value, 1))


def _actor_attributes(actor: Any) -> dict[str, Any]:
    return _as_dict(getattr(actor, "attributes", {}) or {})


def _actor_skill_map(actor: Any) -> dict[str, Any]:
    return _as_dict(getattr(actor, "skills", {}) or {})


def _actor_max_hp(actor: Any) -> int:
    return max(0, _int(getattr(actor, "max_hp", 0), 0))


def _actor_temp_hp(state: SessionState, kind: str, actor: Any) -> int:
    value = getattr(actor, "temp_hp", None)
    if value is not None:
        return max(0, _int(value))
    store = state.flags.get("actor_temp_hp")
    if isinstance(store, dict):
        return max(0, _int(store.get(_entity_key(kind, actor, state))))
    return 0


def _set_actor_temp_hp(state: SessionState, kind: str, actor: Any, value: int) -> None:
    value = max(0, int(value))
    if hasattr(actor, "temp_hp"):
        actor.temp_hp = value
    else:
        state.flags.setdefault("actor_temp_hp", {})[_entity_key(kind, actor, state)] = value


def _actor_hp(actor: Any) -> int:
    return max(0, _int(getattr(actor, "hp", 0), 0))


def _actor_ac(
    actor: Any,
    state: SessionState | None = None,
    kind: str | None = None,
    turn_number: int | None = None,
) -> int:
    base_ac = _int(getattr(actor, "ac", 10), 10)
    if state is None:
        return base_ac
    bonuses = state.flags.get("temp_ac_bonus") if isinstance(state.flags, dict) else None
    if not isinstance(bonuses, dict):
        return base_ac
    candidate_keys: list[str] = []
    if kind is not None:
        candidate_keys.append(_entity_key(kind, actor, state))
    for attr_name in ("actor_id", "npc_id", "companion_id", "name"):
        val = getattr(actor, attr_name, None)
        if val:
            candidate_keys.append(str(val))
    seen_keys: set[str] = set()
    extra = 0
    for key in candidate_keys:
        if key in seen_keys or key not in bonuses:
            continue
        seen_keys.add(key)
        entry = bonuses.get(key)
        if isinstance(entry, dict):
            expires = entry.get("expires_turn")
            if expires is None or turn_number is None or _int(expires, 0) >= turn_number:
                extra += _int(entry.get("value"), 0)
        elif isinstance(entry, (int, float)):
            extra += int(entry)
    return base_ac + extra


def _actor_san(state: SessionState, kind: str, actor: Any) -> int | None:
    value = getattr(actor, "san", None)
    if value is not None:
        return max(0, _int(value))
    store = state.flags.get("npc_san")
    if isinstance(store, dict):
        npc_id = _entity_key(kind, actor, state)
        if npc_id in store:
            return max(0, _int(store[npc_id]))
    return None


def _set_actor_san(state: SessionState, kind: str, actor: Any, value: int) -> None:
    if hasattr(actor, "san"):
        actor.san = max(0, int(value))
    else:
        npc_id = _entity_key(kind, actor, state)
        state.flags.setdefault("npc_san", {})[npc_id] = max(0, int(value))


def _actor_luck(actor: Any) -> int:
    value = getattr(actor, "luck", None)
    if value is not None:
        return max(0, _int(value))
    attrs = _actor_attributes(actor)
    return max(0, _int(attrs.get("LUCK"), 0))


def _collection_has(collection: Any, damage_type: str) -> bool:
    dtype = str(damage_type or "").strip().lower()
    if not dtype or not collection:
        return False
    if isinstance(collection, dict):
        for key, value in collection.items():
            key_text = str(key).strip().lower()
            if value and (key_text == dtype or key_text in dtype or dtype in key_text):
                return True
        return False
    if isinstance(collection, str):
        collection = [part.strip() for part in re.split(r"[,;/|]", collection) if part.strip()]
    if isinstance(collection, (list, tuple, set)):
        for entry in collection:
            text = str(entry).strip().lower()
            if text and (text == dtype or text in dtype or dtype in text):
                return True
    return False


def _damage_multiplier(
    state: SessionState,
    kind: str,
    actor: Any,
    damage_type: Any,
    module: dict[str, Any],
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    dtype = str(damage_type or "").strip().lower()
    if not dtype:
        return {"multiplier": 1.0, "kind": "normal"}
    actor_id = _entity_key(kind, actor, state)
    params = params or {}
    resistances: list[Any] = []
    immunities: list[Any] = []
    vulnerabilities: list[Any] = []
    for source in (params, state.flags):
        for key, bucket in (
            ("resistances", resistances), ("damage_resistances", resistances),
            ("immunities", immunities), ("damage_immunities", immunities),
            ("vulnerabilities", vulnerabilities), ("damage_vulnerabilities", vulnerabilities),
        ):
            value = source.get(key)
            if isinstance(value, dict):
                for entity_key in (actor_id, getattr(actor, "actor_id", ""), getattr(actor, "npc_id", ""), getattr(actor, "name", "")):
                    if entity_key and entity_key in value:
                        bucket.append(value[entity_key])
            elif value:
                bucket.append(value)
    if kind == "npc":
        spec = _npc_spec(module, actor)
        for key, bucket in (
            ("resistances", resistances), ("damage_resistances", resistances),
            ("immunities", immunities), ("damage_immunities", immunities),
            ("vulnerabilities", vulnerabilities), ("damage_vulnerabilities", vulnerabilities),
        ):
            if spec.get(key):
                bucket.append(spec[key])
    for attr_key, bucket in (
        ("resistances", resistances),
        ("immunities", immunities),
        ("vulnerabilities", vulnerabilities),
    ):
        attr_val = getattr(actor, attr_key, None)
        if attr_val:
            bucket.append(attr_val)
    # Condition-driven resistances (Petrified -> all damage; Rage -> BPS physical).
    cond_names = [_condition_name(c) for c in _conditions_list(state, kind, actor)]
    cond_lower = {name.strip().lower() for name in cond_names if name}
    if cond_names:
        mods = condition_modifiers(cond_names)
        if mods.get("damage_resistance_all"):
            resistances.append([dtype])
    if cond_lower & {"狂暴", "rage", "raging"}:
        if dtype in {"bludgeoning", "piercing", "slashing", "钝击", "穿刺", "挥砍"}:
            resistances.append([dtype])
    silvered = bool(params.get("silvered") or params.get("is_silvered"))
    magical = bool(params.get("magical") or params.get("is_magical"))
    weapon_hint = str(params.get("weapon") or params.get("weapon_id") or params.get("item_id") or "").lower()
    if "silver" in weapon_hint or "银" in weapon_hint:
        silvered = True
    def _effective_resist(entry: Any) -> bool:
        if not entry:
            return False
        entries = entry if isinstance(entry, (list, tuple, set)) else [entry]
        for item in entries:
            text = str(item or "").strip().lower()
            if not text:
                continue
            if silvered and any(tok in text for tok in ("non_silver", "nonsilver", "非银")):
                continue
            if magical and any(tok in text for tok in ("non_magic", "nonmagic", "非魔法")):
                continue
            if _collection_has([text], dtype):
                return True
            if any(tok in text for tok in ("non_silver", "nonsilver", "非银", "non_magic", "nonmagic", "非魔法")):
                if dtype in {"bludgeoning", "piercing", "slashing", "钝击", "穿刺", "挥砍"}:
                    return True
        return False

    immune = any(_collection_has(entry, dtype) for entry in immunities)
    resistant = any(_effective_resist(entry) for entry in resistances)
    vulnerable = any(_collection_has(entry, dtype) for entry in vulnerabilities)
    if immune:
        return {"multiplier": 0.0, "kind": "immune"}
    if resistant and vulnerable:
        return {"multiplier": 1.0, "kind": "normal"}
    if resistant:
        return {"multiplier": 0.5, "kind": "resistant"}
    if vulnerable:
        return {"multiplier": 2.0, "kind": "vulnerable"}
    return {"multiplier": 1.0, "kind": "normal"}


def _apply_hp_damage(
    state: SessionState,
    kind: str,
    actor: Any,
    raw_damage: int,
    damage_type: Any,
    module: dict[str, Any],
    params: dict[str, Any] | None = None,
    *,
    seed: int | None = None,
) -> dict[str, Any]:
    params = params or {}
    raw = max(0, int(raw_damage))
    resistance = _damage_multiplier(state, kind, actor, damage_type, module, params)
    damage = int(raw * resistance["multiplier"])
    temp_before = _actor_temp_hp(state, kind, actor)
    temp_after = temp_before
    if temp_before and damage and params.get("use_temp_hp", True):
        absorbed = min(temp_before, damage)
        temp_after = temp_before - absorbed
        damage -= absorbed
        _set_actor_temp_hp(state, kind, actor, temp_after)
    before = _actor_hp(actor)
    max_hp = _actor_max_hp(actor) or max(before, 1)
    after = max(0, min(max_hp, before - damage))
    if hasattr(actor, "hp"):
        actor.hp = after
    elif isinstance(actor, dict):
        actor["hp"] = after
    dealt = max(0, before - after)
    status_after = str(getattr(actor, "status", "alive") if not isinstance(actor, dict) else actor.get("status", "alive") or "alive")
    if after == 0 and dealt > 0 and status_after != "dead":
        if kind == "npc":
            status_after = "dead"
        elif _ruleset(state) == "dnd5e":
            status_after = "dead" if damage >= before + max_hp else "unconscious"
        if hasattr(actor, "status"):
            actor.status = status_after
        elif isinstance(actor, dict):
            actor["status"] = status_after
    result: dict[str, Any] = {
        "damage": dealt,
        "raw_damage": raw,
        "damage_type": str(damage_type or ""),
        "resistance": resistance["kind"],
        "multiplier": resistance["multiplier"],
        "hp_before": before,
        "hp_after": after,
        "status": status_after,
        "temp_hp_before": temp_before,
        "temp_hp_after": temp_after,
    }
    # Automatic D&D 5e Concentration check when a concentrating actor takes damage.
    if _ruleset(state) == "dnd5e" and dealt > 0 and not params.get("skip_concentration_check"):
        actor_id = _entity_key(kind, actor, state)
        active_conc = getattr(actor, "concentration", None)
        if not active_conc and kind == "npc":
            npc_conc = state.flags.get("npc_concentration")
            if isinstance(npc_conc, dict):
                active_conc = npc_conc.get(actor_id)
        if active_conc:
            conc_result = concentration_check(actor, dealt, seed=_seed_offset(seed, 77))
            broken = not bool(conc_result.get("success"))
            dropped: list[dict[str, Any]] = []
            if broken:
                dropped = _clear_source_concentration(state, actor_id)
                if kind == "npc" and isinstance(state.flags.get("npc_concentration"), dict):
                    state.flags["npc_concentration"].pop(actor_id, None)
            result["concentration_check"] = {
                "spell": active_conc,
                "dc": conc_result["dc"],
                "success": not broken,
                "roll_total": conc_result["roll"]["total"],
                "broken": broken,
                "dropped": dropped,
            }
    return result


def _apply_hp_heal(state: SessionState, kind: str, actor: Any, amount: int) -> dict[str, Any]:
    before = _actor_hp(actor)
    max_hp = _actor_max_hp(actor)
    if max_hp <= 0:
        max_hp = before + max(0, int(amount))
    after = min(max_hp, before + max(0, int(amount)))
    if hasattr(actor, "hp"):
        actor.hp = after
    elif isinstance(actor, dict):
        actor["hp"] = after
    if max_hp > _actor_max_hp(actor) and hasattr(actor, "max_hp") and actor.max_hp <= 0:
        actor.max_hp = max_hp
    return {"healing": max(0, after - before), "hp_before": before, "hp_after": after}


def _fail(op: str, error: str, *, public: bool = True) -> OpExecutionResult:
    return OpExecutionResult(op=op, success=False, error=error, description=error, public=public)


def _roll_model(roll: dict[str, Any]) -> DiceRollResult:
    return DiceRollResult.model_validate(roll)


_TIER_ZH = {
    "critical": "大成功", "extreme": "极难成功", "hard": "困难成功",
    "regular": "普通成功", "fail": "失败", "fumble": "大失败",
    "success": "成功", "failure": "失败", "luck_spent": "幸运改判成功",
}

_ABILITY_CN = {"STR": "力量", "DEX": "敏捷", "CON": "体质", "INT": "智力", "WIS": "感知", "CHA": "魅力"}


def _seed_offset(seed: int | None, offset: int = 0) -> int | None:
    return seed + offset if isinstance(seed, int) else None


# ---------------------------------------------------------------------------
# D&D 5e condition-modifier bridge (tolerant across parallel worker APIs)
# ---------------------------------------------------------------------------

_CONDITION_LOCK_KEYS = {
    "action_locked", "incapacitated", "cannot_act", "cannot_act_or_move",
    "no_actions", "stunned", "paralyzed", "petrified", "unconscious",
    "失能", "昏迷", "麻痹", "石化", "震慑", "无法行动",
}
_CONDITION_DISADVANTAGE_KEYS = {
    "disadvantage", "attack_disadvantage", "disadvantage_attacks",
    "disadvantage_on_attacks", "skill_disadvantage", "disadvantage_skills",
    "poisoned", "restrained", "blinded", "frightened", "prone",
    "中毒", "束缚", "目盲", "恐惧", "倒地", "被擒",
}
_CONDITION_ADVANTAGE_KEYS = {
    "advantage", "attack_advantage", "advantage_attacks",
    "advantage_on_attacks", "skill_advantage", "invisible",
    "隐身", "隐形", "无踪",
}
_CONDITION_STRING_KEYS = {
    "attack", "attacks", "skill", "skills", "ability_check",
    "ability_checks", "check", "checks", "rolls",
}


def _condition_flags_from_mapping(value: Any) -> dict[str, bool]:
    flags = {"action_locked": False, "disadvantage": False, "advantage": False}
    if not isinstance(value, dict):
        return flags
    for key, item in value.items():
        key_text = str(key).strip().lower()
        truthy = item is True or (
            isinstance(item, (int, float)) and not isinstance(item, bool) and item > 0
        )
        if truthy:
            if key_text in _CONDITION_LOCK_KEYS:
                flags["action_locked"] = True
            if key_text in _CONDITION_DISADVANTAGE_KEYS:
                flags["disadvantage"] = True
            if key_text in _CONDITION_ADVANTAGE_KEYS:
                flags["advantage"] = True
        if key_text in _CONDITION_STRING_KEYS and isinstance(item, str):
            lowered = item.strip().lower()
            if "disadvantage" in lowered or "劣势" in lowered:
                flags["disadvantage"] = True
            elif "advantage" in lowered or "优势" in lowered:
                flags["advantage"] = True
        if isinstance(item, dict):
            nested = _condition_flags_from_mapping(item)
            for flag_key, flag_value in nested.items():
                flags[flag_key] = flags[flag_key] or flag_value
    return flags


def _normalize_condition_name(condition: Any) -> str:
    text = str(condition or "").strip()
    if not text:
        return ""
    if normalize_condition is not None:
        try:
            normalized = normalize_condition(text)
            if normalized:
                return str(normalized)
        except Exception:  # pragma: no cover - defensive
            return text
    return text


def _dnd_condition_flags(conditions: list[str]) -> dict[str, bool]:
    raw_names = [str(name).strip() for name in conditions if str(name or "").strip()]
    normalized = [_normalize_condition_name(name) for name in raw_names]
    names = list(dict.fromkeys(normalized + raw_names))
    mods = condition_modifiers(names) if names else {}
    flags = {
        "action_locked": bool(mods.get("action_locked") or mods.get("incapacitated")),
        "disadvantage": bool(mods.get("attack_disadvantage")),
        "advantage": bool(mods.get("advantage_on_attacks")),
        "ability_check_disadvantage": bool(mods.get("ability_check_disadvantage")),
        "attacks_against_advantage": bool(mods.get("attacks_against_advantage")),
        "attacks_against_disadvantage": bool(mods.get("attacks_against_disadvantage")),
        "dex_save_disadvantage": bool(mods.get("dex_save_disadvantage")),
        "speed_zero": bool(mods.get("speed_zero")),
        "auto_fail_str_dex_saves": bool(mods.get("auto_fail_str_dex_saves")),
        "crit_within_5ft": bool(mods.get("crit_within_5ft")),
        "damage_resistance_all": bool(mods.get("damage_resistance_all")),
    }
    lowered_names = {name.lower() for name in names}
    if lowered_names & _CONDITION_LOCK_KEYS:
        flags["action_locked"] = True
    if lowered_names & _CONDITION_DISADVANTAGE_KEYS:
        flags["disadvantage"] = True
    if lowered_names & _CONDITION_ADVANTAGE_KEYS:
        flags["advantage"] = True
    return flags


# ---------------------------------------------------------------------------
# Official D&D spell fallback / legacy-shape merge
# ---------------------------------------------------------------------------

_SPELL_FIELD_ALIASES = {
    "id": ("id", "spell_id"),
    "name": ("name", "name_en"),
    "name_zh": ("name_zh", "name_cn", "name"),
    "level": ("level", "spell_level"),
    "school": ("school",),
    "casting_time": ("casting_time", "cast_time"),
    "range": ("range",),
    "components": ("components",),
    "duration": ("duration",),
    "description": ("description", "desc"),
    "classes": ("classes", "class_ids", "class_list"),
    "attack_type": ("attack_type", "attack"),
    "save_ability": ("save_ability", "saving_throw"),
    "damage_dice": ("damage_dice", "damage"),
    "damage_type": ("damage_type",),
    "half_on_save": ("half_on_save", "half_damage_on_save"),
    "concentration": ("concentration", "requires_concentration"),
    "duration_turns": ("duration_turns",),
    "target_type": ("target_type", "targets"),
    "healing_dice": ("healing_dice", "heal_dice", "healing"),
    "max_targets": ("max_targets", "target_count"),
}


def _coerce_spell_dice(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (list, tuple)) and value:
        return str(value[0]).strip()
    if isinstance(value, dict):
        for key in ("base", "1", "level_1"):
            if key in value:
                return _coerce_spell_dice(value[key])
        for entry in value.values():
            text = _coerce_spell_dice(entry)
            if text:
                return text
    return ""


def _normalize_spell_classes(value: Any) -> list[str]:
    if isinstance(value, dict):
        value = list(value.keys())
    if isinstance(value, str):
        value = re.split(r"[,/;]", value)
    result: list[str] = []
    for entry in value or []:
        token = str(entry).strip()
        if not token:
            continue
        resolved = resolve_class(token)
        normalized = str((resolved or {}).get("id") or token).strip().lower()
        if normalized and normalized not in result:
            result.append(normalized)
    return result


def _normalize_spell_attack_type(record: dict[str, Any]) -> str:
    raw = str(record.get("attack_type") or record.get("attack") or "").strip().lower()
    if raw in {"attack", "spell_attack", "ranged_spell_attack", "melee_spell_attack",
               "ranged", "melee"}:
        return "attack"
    if "save" in raw or raw in {"saving_throw", "half"}:
        return "save"
    if "auto" in raw or raw in {"automatic", "aoe_auto"}:
        return "auto"
    if "heal" in raw:
        return "heal"
    if "reviv" in raw:
        return "revive"
    if raw in {"utility", "buff", "control", "debuff", "summon", "teleport"}:
        return "utility"
    if record.get("healing_dice"):
        return "heal"
    if record.get("damage_dice") and record.get("save_ability"):
        return "save"
    if record.get("damage_dice"):
        return "attack"
    return "utility"


def _official_spell_record(*references: Any) -> dict[str, Any]:
    if get_dnd_spell is None:
        return {}
    for reference in references:
        if reference is None or str(reference).strip() == "":
            continue
        try:
            record = get_dnd_spell(str(reference))
        except Exception:  # pragma: no cover - defensive
            record = None
        if isinstance(record, dict) and record:
            return record
    return {}


def _enrich_spell_record(spell_ref: Any, base: Any) -> dict[str, Any]:
    record = dict(base) if isinstance(base, dict) else {}
    official = _official_spell_record(
        record.get("id"), spell_ref, record.get("name"), record.get("name_zh"),
    )
    if not record and not official:
        return {}
    for field, aliases in _SPELL_FIELD_ALIASES.items():
        if record.get(field) not in (None, "", [], {}):
            continue
        for alias in aliases:
            value = official.get(alias)
            if value not in (None, "", [], {}):
                record[field] = value
                break
    for key, value in official.items():
        if key not in record and value not in (None, "", [], {}):
            record[key] = value

    record["id"] = str(record.get("id") or spell_ref or "").strip()
    record["name"] = str(record.get("name") or record.get("id") or "").strip()
    record["name_zh"] = str(record.get("name_zh") or record.get("name") or record["id"]).strip()
    record["level"] = max(0, _int(record.get("level"), 0))
    record["classes"] = _normalize_spell_classes(record.get("classes"))
    record["damage_dice"] = _coerce_spell_dice(record.get("damage_dice"))
    record["healing_dice"] = _coerce_spell_dice(record.get("healing_dice"))
    record["half_on_save"] = bool(record.get("half_on_save", False))
    record["concentration"] = bool(record.get("concentration", False))
    save_ability = record.get("save_ability")
    if save_ability:
        record["save_ability"] = normalize_ability(save_ability) or str(save_ability).strip().upper()
    record["attack_type"] = _normalize_spell_attack_type(record)
    record["max_targets"] = max(0, _int(record.get("max_targets"), 0))
    record.setdefault("school", "")
    record.setdefault("casting_time", "")
    record.setdefault("range", "")
    record.setdefault("components", "")
    record.setdefault("duration", "")
    record.setdefault("description", "")
    record.setdefault("target_type", "")
    record.setdefault("damage_type", "")
    return record


def _compact_item_ref(value: Any) -> str:
    return re.sub(r"[^0-9a-z一-鿿]+", "", str(value or "").lower())


def _is_key_item_ref(item_id: Any, name: Any) -> bool:
    blob = f"{item_id or ''} {name or ''}".lower()
    return "钥匙" in blob or "key" in blob


def _same_granted_item(
    granted: dict[str, Any],
    item_id: Any,
    name: Any,
) -> bool:
    """Detect a duplicate grant for the item already handed out by interact_object."""

    g_id = granted.get("item_id")
    g_name = granted.get("name")
    a_id, b_id = _compact_item_ref(g_id), _compact_item_ref(item_id)
    if a_id and b_id:
        if a_id == b_id:
            return True
        if a_id.rstrip("s") == b_id.rstrip("s"):
            return True
        short, long = sorted((a_id, b_id), key=len)
        if len(short) >= 6 and long.startswith(short) and len(long) - len(short) <= 2:
            return True
    a_name, b_name = _compact_item_ref(g_name), _compact_item_ref(name)
    if a_name and b_name:
        if a_name == b_name:
            return True
        short, long = sorted((a_name, b_name), key=len)
        if len(short) >= 4 and short in long:
            return True
    return _is_key_item_ref(g_id, g_name) and _is_key_item_ref(item_id, name)


def _grant_recipient_ref(params: dict[str, Any], op: AtomicOp, *, interact: bool = False) -> str:
    if interact:
        ref = _param(params, "actor_id", default=op.actor_id or "player")
    else:
        ref = _param(params, "to_id", "target_id", "entity_id", default=None)
        if ref is None or not str(ref).strip():
            ref = op.target_id or op.actor_id or "player"
    return str(ref or "player").strip().lower()


class RulesExecutor:
    """Deterministic executor for the 20 atomic ops."""

    def execute(
        self,
        state: SessionState | dict[str, Any],
        op: AtomicOp | dict[str, Any],
        *,
        module: Any = None,
        turn_number: int = 1,
        seed: int | None = None,
    ) -> OpExecutionResult:
        model, was_dict, original = _coerce_state(state)
        try:
            action, params = _normalize_op(op)
        except Exception as exc:
            return _fail(_op_name(op), f"无效操作：{exc}")
        module_data = _module_dict(module)
        try:
            result = self._dispatch(model, action, params, module_data, turn_number, seed)
        except Exception as exc:  # ordinary bad ops must never crash the harness
            result = _fail(action.op, f"执行失败：{exc}")
        if was_dict and original is not None:
            _sync_dict_state(original, model)
        return result

    def execute_all(
        self,
        state: SessionState | dict[str, Any],
        ops: list[AtomicOp | dict[str, Any]],
        *,
        module: Any = None,
        turn_number: int = 1,
        seed: int | None = None,
    ) -> list[OpExecutionResult]:
        results: list[OpExecutionResult] = []
        delivered_grants: list[dict[str, Any]] = []
        granted_gold: list[tuple[str, int]] = []
        for index, op in enumerate(ops or []):
            try:
                atomic_op, params = _normalize_op(op)
            except Exception:
                atomic_op, params = None, {}
            if atomic_op is not None and atomic_op.op == "grant_item" and delivered_grants:
                recipient = _grant_recipient_ref(params, atomic_op)
                raw_id = _param(params, "item_id", "id")
                raw_name = _param(params, "name", "item_name")
                item_id = None if raw_id is None or not str(raw_id).strip() else str(raw_id)
                name = None if raw_name is None or not str(raw_name).strip() else str(raw_name)
                match = next(
                    (
                        grant
                        for grant in delivered_grants
                        if grant["recipient"] == recipient
                        and _same_granted_item(grant, item_id, name)
                    ),
                    None,
                )
                if match is not None:
                    results.append(
                        OpExecutionResult(
                            op="grant_item",
                            success=True,
                            description=(
                                f"物品 {match.get('name') or match.get('item_id')} "
                                "已由同回合场景交互自动发放，跳过重复入包"
                            ),
                            state_delta=_jsonable(
                                {
                                    "skipped_duplicate": True,
                                    "item_id": item_id or match.get("item_id"),
                                    "name": name or match.get("name"),
                                    "source": "interact_object",
                                }
                            ),
                            public=True,
                        )
                    )
                    continue
            if atomic_op is not None and atomic_op.op == "modify_stat" and granted_gold:
                stat = str(_param(params, "stat", default="") or "").strip().lower()
                delta = _int(_param(params, "delta", default=0), 0)
                if stat == "gold" and delta > 0:
                    target_raw = (
                        _param(params, "target_id", default=None)
                        or atomic_op.target_id
                        or atomic_op.actor_id
                        or "player"
                    )
                    target = str(target_raw).strip().lower()
                    if any(
                        recipient == target and amount == delta
                        for recipient, amount in granted_gold
                    ):
                        results.append(
                            OpExecutionResult(
                                op="modify_stat",
                                success=True,
                                description=(
                                    f"金币 +{delta} 已由同回合场景交互自动入账，跳过重复加钱"
                                ),
                                state_delta=_jsonable(
                                    {
                                        "skipped_duplicate": True,
                                        "stat": "gold",
                                        "delta": delta,
                                        "source": "interact_object",
                                    }
                                ),
                                public=True,
                            )
                        )
                        continue
            result = self.execute(
                state, op, module=module, turn_number=turn_number,
                seed=_seed_offset(seed, index),
            )
            results.append(result)
            if atomic_op is not None and atomic_op.op == "interact_object" and result.success:
                delta_data = _as_dict(result.state_delta)
                delivered = delta_data.get("item_delivered")
                if isinstance(delivered, dict) and (
                    delivered.get("item_id") or delivered.get("name")
                ):
                    delivered_grants.append(
                        {
                            "recipient": _grant_recipient_ref(params, atomic_op, interact=True),
                            "item_id": delivered.get("item_id"),
                            "name": delivered.get("name"),
                        }
                    )
                gold_granted = max(0, _int(delta_data.get("gold_granted"), 0))
                if gold_granted > 0:
                    granted_gold.append(
                        (
                            _grant_recipient_ref(params, atomic_op, interact=True),
                            gold_granted,
                        )
                    )
        return results

    def _dispatch(
        self,
        state: SessionState,
        op: AtomicOp,
        params: dict[str, Any],
        module: dict[str, Any],
        turn_number: int,
        seed: int | None,
    ) -> OpExecutionResult:
        handler = getattr(self, f"_op_{op.op}", None)
        if handler is None:
            return _fail(op.op, f"未知操作：{op.op}")
        return handler(state, op, params, module, turn_number, seed)

    # ------------------------------------------------------------------
    # 1. roll_check
    # ------------------------------------------------------------------

    def _save_modifier(self, state: SessionState, kind: str, actor: Any, ability: str) -> int:
        key = normalize_ability(ability) or str(ability).upper()
        skills = _actor_skill_map(actor)
        candidates = (
            f"save:{key}", key, f"{key}_save", f"{key.lower()}_save",
            f"{key}豁免", _ABILITY_CN.get(key, ""),
        )
        for candidate in candidates:
            if candidate and candidate in skills:
                return _int(skills.get(candidate))
        attributes = _actor_attributes(actor)
        modifier = ability_modifier(attributes.get(key, 10))
        class_rec = resolve_class(getattr(actor, "class_name", None) or getattr(actor, "role", None))
        level = _actor_level(state, kind, actor)
        if class_rec and key in (class_rec.get("saving_throws") or []):
            modifier += proficiency_bonus(level)
        elif kind == "player":
            class_rec = resolve_class(getattr(state.player, "class_name", None))
            level = max(1, _int(getattr(state.player, "level", 1), 1))
            if class_rec and key in (class_rec.get("saving_throws") or []):
                modifier += proficiency_bonus(level)
        return modifier

    def _op_roll_check(
        self,
        state: SessionState,
        op: AtomicOp,
        params: dict[str, Any],
        module: dict[str, Any],
        turn_number: int,
        seed: int | None,
    ) -> OpExecutionResult:
        actor_ref = _param(params, "actor_id", default=op.actor_id) or "player"
        found = _get_entity(state, actor_ref, default_player=True)
        if found is None:
            return _fail("roll_check", f"找不到行动者：{actor_ref}")
        kind, actor = found
        actor_id = _entity_key(kind, actor, state)
        rules = _ruleset(state)
        check_kind = str(_param(params, "kind", "check_kind", default="skill")).strip().lower()
        if check_kind in {"san", "sanity", "san_check", "理智", "理智检定"}:
            check_kind = "san_check"
        is_hidden = bool(_param(params, "is_hidden", default=False))
        skill_input = _param(params, "skill_or_ability", "skill", "ability", "skill_name")
        dc = _param(params, "dc_or_difficulty", "dc", "target_dc", "difficulty")
        bonus = _int(_param(params, "bonus_penalty_dice", "bonus_penalty", "bonus", default=0))
        advantage = str(_param(params, "advantage", default="normal"))
        target_ref = op.target_id or _param(params, "target_id")
        target_found = _get_entity(state, target_ref) if target_ref else None

        if rules == "coc7e":
            if check_kind == "san_check" or str(skill_input or "").strip().lower() in {"san", "sanity", "理智", "san值"}:
                san = _actor_san(state, kind, actor)
                if san is None:
                    san = _int(_param(params, "current_san", "san", default=50), 50)
                roll = dice.roll_d100_coc(max(0, san), bonus_penalty=bonus, seed=seed)
                roll.update({"actor_id": actor_id, "skill": "SAN", "kind": "san_check",
                             "is_hidden": is_hidden, "label": "理智检定"})
                success_loss = _param(params, "success_loss", "loss_success", "san_loss_success")
                failure_loss = _param(params, "failure_loss", "loss_failure", "san_loss_failure")
                raw_loss = _param(params, "san_loss", "loss", "loss_expr")
                source_ref = _param(params, "san_source", "source_id", "source")
                if source_ref and success_loss is None and failure_loss is None:
                    for source in (get_catalog("coc7e").get("sanity_loss") or {}).get("sources", []):
                        if str(source_ref) in {str(source.get("id")), str(source.get("name")), str(source.get("name_zh"))}:
                            success_loss = source.get("success_loss", "0")
                            failure_loss = source.get("failure_loss", "0")
                            break
                if raw_loss is not None and success_loss is None and failure_loss is None:
                    success_loss, failure_loss = coc7e.parse_san_loss(raw_loss)
                fumble_max = roll["tier"] == "fumble"
                selected_loss = failure_loss if fumble_max else (success_loss if roll["success"] else failure_loss)
                loss_total = 0
                loss_rolls: list[int] = []
                if selected_loss not in (None, "", "0", 0):
                    if fumble_max:
                        _, fail_expr = coc7e.parse_san_loss(selected_loss)
                        loss_total = coc7e._max_expression_value(fail_expr)
                        loss_rolls = [loss_total] if loss_total else []
                    else:
                        loss_result = coc7e.roll_san_loss(selected_loss, seed=_seed_offset(seed, 1))
                        loss_total = _int(loss_result["total"])
                        loss_rolls = list(loss_result["rolls"])
                san_after = max(0, san - loss_total)
                _set_actor_san(state, kind, actor, san_after)
                day_index = max(0, _int(state.in_game_minutes, 1380) // 1440)
                state.flags["coc_san_day"] = day_index
                day_key = f"{actor_id}:{day_index}"
                daily_store = state.flags.get("coc_daily_san_loss")
                if not isinstance(daily_store, dict):
                    daily_store = {}
                    state.flags["coc_daily_san_loss"] = daily_store
                daily_total = max(0, _int(daily_store.get(day_key), 0)) + loss_total
                daily_store[day_key] = daily_total
                start_store = state.flags.get("coc_day_start_san")
                if not isinstance(start_store, dict):
                    start_store = {}
                    state.flags["coc_day_start_san"] = start_store
                if day_key not in start_store:
                    start_store[day_key] = san
                day_start_san = max(0, _int(start_store.get(day_key), san))
                mythos_skill = _param(params, "mythos_skill", "cthulhu_mythos")
                if mythos_skill is None:
                    mythos_skill = coc7e.get_skill_value(_actor_skill_map(actor), "克苏鲁神话")
                bout_mode = str(_param(params, "madness_mode", "bout_mode", default="realtime") or "realtime").strip().lower()
                if bout_mode not in {"realtime", "summary"}:
                    bout_mode = "realtime"
                if loss_total > 0:
                    madness_rng = dice.make_rng(_seed_offset(seed, 13)) if seed is not None else None
                    madness_info = coc7e.resolve_coc_madness(
                        loss_total, san, daily_total, day_start_san, bout_mode, madness_rng,
                        mythos_skill=mythos_skill,
                    )
                else:
                    madness_info = {
                        "roll": None, "entry": None, "entry_title": "",
                        "madness_triggered": False,
                        "temporary_madness": False, "indefinite_insanity": False,
                        "indefinite_threshold": max(1, day_start_san // 5),
                        "max_san": min(99, 99 - max(0, _int(mythos_skill))),
                    }
                madness = bool(madness_info["temporary_madness"])
                indefinite = bool(madness_info["indefinite_insanity"])
                if madness:
                    _add_condition(state, kind, actor, "临时疯狂", duration=10, concentration=False, source=None)
                if indefinite:
                    _add_condition(state, kind, actor, "不定期疯狂", duration=None, concentration=False, source=None)
                roll.setdefault("details", {}).update({
                    "san_loss": loss_total,
                    "san_before": san,
                    "san_after": san_after,
                    "temporary_madness": madness,
                    "loss_expression": selected_loss or "0",
                    "madness_mode": bout_mode,
                    "madness_roll": madness_info["roll"],
                    "madness_title": madness_info["entry_title"],
                    "madness_entry": madness_info["entry"],
                    "indefinite_insanity": indefinite,
                    "indefinite_threshold": madness_info["indefinite_threshold"],
                    "daily_san_loss": daily_total,
                    "day_start_san": day_start_san,
                    "max_san": madness_info["max_san"],
                })
                summary = _TIER_ZH.get(str(roll["tier"]), str(roll["tier"]))
                description = f"理智检定：{roll['total']} vs {san}（{summary}）"
                if loss_total:
                    description += f"，理智 -{loss_total}"
                if madness:
                    description += f"，陷入临时疯狂（{madness_info['entry_title']}）"
                if indefinite:
                    description += f"，进入不定期疯狂（当日累计 {daily_total}）"
                return OpExecutionResult(
                    op="roll_check", success=True, description=description,
                    state_delta={
                        "actor_id": actor_id, "san_before": san, "san_after": san_after,
                        "san_loss": loss_total, "loss_rolls": loss_rolls,
                        "temporary_madness": madness, "tier": roll["tier"],
                        "madness_mode": bout_mode, "madness_roll": madness_info["roll"],
                        "madness_title": madness_info["entry_title"],
                        "madness_entry": madness_info["entry"],
                        "indefinite_insanity": indefinite,
                        "indefinite_threshold": madness_info["indefinite_threshold"],
                        "daily_san_loss": daily_total, "day_start_san": day_start_san,
                        "max_san": madness_info["max_san"],
                    },
                    public=not is_hidden, roll=_roll_model(roll),
                )

            weapon_ref = _param(params, "weapon_id", "weapon", "item_id", "weapon_name")
            if check_kind in {"attack", "攻击"} and (weapon_ref or target_ref):
                return self._coc_weapon_attack(
                    state, params, kind, actor, actor_id, skill_input, dc, bonus,
                    is_hidden, target_ref, target_found, module, seed,
                )

            resolved = coc7e.resolve_skill_target(skill_input, _as_dict(actor)) if skill_input else None
            base_target = _int(resolved.get("target")) if resolved else None
            target = base_target
            difficulty_level = "regular"
            override_target = bool(_param(params, "override_target", default=False))
            if isinstance(dc, str):
                marker = dc.strip().lower()
                if marker in {"hard", "困难"} and target is not None:
                    target = target // 2
                    difficulty_level = "hard"
                elif marker in {"extreme", "极难"} and target is not None:
                    target = target // 5
                    difficulty_level = "extreme"
                elif marker in {"regular", "普通", "normal", ""}:
                    difficulty_level = "regular"
                elif _INT_RE.match(marker) and (target is None or override_target):
                    target = int(marker)
            elif isinstance(dc, (int, float)) and (target is None or override_target):
                if int(dc) > 0:
                    target = int(dc)
            if target is None:
                return _fail("roll_check", f"未知技能或属性：{skill_input}")
            roll = dice.roll_d100_coc(max(0, target), bonus_penalty=bonus, seed=seed)
            canonical = str((resolved or {}).get("skill") or skill_input or "")
            luck = _actor_luck(actor)
            luck_info = coc7e.luck_spend_eligibility(roll["total"], target, luck, tier=roll["tier"], is_hidden=is_hidden)
            push_ok = coc7e.push_eligible(roll["tier"], is_hidden=is_hidden)
            roll.update({
                "actor_id": actor_id, "skill": canonical, "kind": check_kind,
                "is_hidden": is_hidden, "label": str(_param(params, "label", default="") or ""),
            })
            roll.setdefault("details", {})["luck"] = luck_info
            roll["details"]["push"] = push_ok
            roll["details"]["difficulty"] = difficulty_level
            if base_target is not None:
                roll["details"]["base_target"] = base_target
            if target_found:
                roll["details"]["target_id"] = _entity_key(target_found[0], target_found[1], state)
            summary = _TIER_ZH.get(str(roll["tier"]), str(roll["tier"]))
            description = f"{canonical}检定：{roll['total']} vs {target}（{summary}）"
            return OpExecutionResult(
                op="roll_check", success=True, description=description,
                state_delta={
                    "actor_id": actor_id, "skill": canonical, "target": target,
                    "total": roll["total"], "tier": roll["tier"], "roll_success": roll["success"],
                    "luck_cost": luck_info["cost"], "can_spend_luck": luck_info["eligible"],
                    "can_push": push_ok,
                },
                public=not is_hidden, roll=_roll_model(roll),
            )

        # D&D 5e
        if check_kind in {"death_save", "死亡豁免"}:
            outcome = roll_death_save(actor, seed=seed)
            d20_val = _int(outcome["roll"], 10)
            tier = "critical" if d20_val == 20 else ("fumble" if d20_val == 1 else ("success" if outcome["success"] else "failure"))
            roll = {
                "actor_id": actor_id, "ruleset": "dnd5e", "kind": "death_save",
                "skill": "death_save", "dice_expr": "1d20", "rolls": [d20_val],
                "kept": d20_val, "total": d20_val, "target": 10, "dc": 10,
                "success": bool(outcome["success"]), "tier": tier,
                "is_hidden": is_hidden, "label": "死亡豁免",
                "details": dict(outcome),
            }
            desc = (
                f"死亡豁免：d20 = {d20_val}（{'成功' if outcome['success'] else '失败'}，"
                f"成功 {outcome['death_saves_success']}/3，失败 {outcome['death_saves_failure']}/3）"
            )
            return OpExecutionResult(
                op="roll_check", success=True, description=desc,
                state_delta={"actor_id": actor_id, **outcome},
                public=not is_hidden, roll=_roll_model(roll),
            )

        condition_names = [_condition_name(c) for c in _conditions_list(state, kind, actor)]
        condition_flags = _dnd_condition_flags(condition_names)
        is_save_check = check_kind in {"save", "saving_throw", "豁免", "concentration", "专注"}
        if condition_flags["action_locked"] and not is_save_check:
            return _fail(
                "roll_check",
                f"{actor_id} 处于失能状态，无法进行攻击或技能检定",
                public=not is_hidden,
            )
        target_flags = (
            _dnd_condition_flags([_condition_name(c) for c in _conditions_list(state, target_found[0], target_found[1])])
            if target_found else {}
        )
        requested_text = str(_param(params, "advantage") or "normal").strip().lower()
        has_adv = requested_text in {"adv", "advantage", "优势"}
        has_dis = requested_text in {"dis", "disadvantage", "劣势"}
        level = _actor_level(state, kind, actor)
        attributes = _actor_attributes(actor)
        skill_name = resolve_skill_name(skill_input) or str(skill_input or "")
        extra_delta: dict[str, Any] = {}
        if check_kind in {"attack", "攻击"}:
            has_adv = has_adv or condition_flags["advantage"] or bool(target_flags.get("attacks_against_advantage"))
            has_dis = has_dis or condition_flags["disadvantage"] or bool(target_flags.get("attacks_against_disadvantage"))
            advantage = "normal" if (has_adv and has_dis) else ("advantage" if has_adv else ("disadvantage" if has_dis else "normal"))
            weapon = _param(params, "weapon", "weapon_id", "item_id")
            weapon_rec = get_item(weapon, "dnd5e") if isinstance(weapon, str) else None
            attack_type = str(
                _param(params, "attack_type")
                or (weapon_rec or {}).get("attack_type")
                or ("ranged" if any(t in str(weapon or "").lower() for t in ("bow", "crossbow", "sling", "dart", "弓", "弩")) else "melee")
            ).strip().lower()
            if target_found is not None and bool(_param(params, "enforce_reach", default=True)):
                attacker_zone = getattr(actor, "zone", None) or state.zone_map.get(actor_id)
                target_id_check = _entity_key(target_found[0], target_found[1], state)
                target_zone = getattr(target_found[1], "zone", None) or state.zone_map.get(target_id_check)
                if attacker_zone and target_zone and not can_reach(attacker_zone, target_zone, attack_type):
                    return _fail(
                        "roll_check",
                        f"{actor_id}（{attacker_zone}）的{attack_type}攻击够不到 {target_id_check}（{target_zone}）",
                        public=not is_hidden,
                    )
            ability = normalize_ability(_param(params, "ability")) or normalize_ability(
                (weapon_rec or {}).get("attack_ability")
            ) or "STR"
            explicit_attack = getattr(actor, "attack_bonus", None)
            if explicit_attack is None:
                for candidate in ("attack_bonus", "attack", "攻击", "命中"):
                    if candidate in _actor_skill_map(actor):
                        explicit_attack = _int(_actor_skill_map(actor).get(candidate))
                        break
            modifier = (int(explicit_attack) if explicit_attack is not None
                        else proficiency_bonus(level) + ability_modifier(attributes.get(ability, 10)))
            target_ac = (
                _actor_ac(target_found[1], state, target_found[0], turn_number)
                if target_found else _int(dc, 0)
            )
            if not target_ac:
                return _fail("roll_check", "攻击检定需要目标 AC 或 dc_or_difficulty")
            roll = dice.roll_d20_dnd(modifier=modifier, advantage=advantage, dc=target_ac, seed=seed)
            success = (roll["total"] >= target_ac or roll["kept"] == 20) and roll["kept"] != 1
            is_crit = bool(roll["kept"] == 20 or (success and attack_type == "melee" and target_flags.get("crit_within_5ft")))
            roll["success"] = bool(success)
            roll["tier"] = "critical" if is_crit else ("fumble" if roll["kept"] == 1 else ("success" if success else "failure"))
            target = target_ac
            check_label = f"{skill_name or ability}攻击"
            # Apply weapon & class-feature damage on hit when damage spec exists.
            dmg_spec = _param(params, "damage", "damage_dice") or (weapon_rec or {}).get("damage_dice") or getattr(actor, "damage_dice", None)
            if target_found is not None and success and dmg_spec:
                dmg_type = str(_param(params, "damage_type") or (weapon_rec or {}).get("damage_type") or getattr(actor, "damage_type", None) or "slashing")
                base_roll = dice.roll_expression(str(dmg_spec), seed=_seed_offset(seed, 31))
                dmg_total = _int(base_roll.get("total"))
                if is_crit:
                    crit_roll = dice.roll_expression(str(dmg_spec), seed=_seed_offset(seed, 32))
                    dmg_total += _int(crit_roll.get("total"))
                if _param(params, "add_ability_mod", default=True) and explicit_attack is None:
                    dmg_total += ability_modifier(attributes.get(ability, 10))
                cond_lower = {c.strip().lower() for c in condition_names}
                if cond_lower & {"狂暴", "rage", "raging"} and attack_type == "melee" and ability == "STR":
                    rage_bonus = 4 if level >= 16 else (3 if level >= 9 else 2)
                    dmg_total += rage_bonus
                    extra_delta["rage_bonus"] = rage_bonus
                if _param(params, "sneak_attack", default=False):
                    sa_dice = max(1, (level + 1) // 2) * (2 if is_crit else 1)
                    sa_roll = dice.roll_expression(f"{sa_dice}d6", seed=_seed_offset(seed, 33))
                    dmg_total += _int(sa_roll.get("total"))
                    extra_delta["sneak_attack_damage"] = _int(sa_roll.get("total"))
                smite_slot = _int(_param(params, "divine_smite_slot", "smite_slot", default=0), 0)
                if smite_slot >= 1:
                    caster_slots = self._caster_slots(state, kind, actor)
                    if caster_slots.get(str(smite_slot), 0) > 0:
                        caster_slots[str(smite_slot)] -= 1
                        self._write_caster_slots(state, kind, actor, caster_slots)
                        smite_dice = min(5, 1 + smite_slot) + (1 if _param(params, "vs_undead_or_fiend", default=False) else 0)
                        if is_crit:
                            smite_dice *= 2
                        smite_roll = dice.roll_expression(f"{smite_dice}d8", seed=_seed_offset(seed, 34))
                        dmg_total += _int(smite_roll.get("total"))
                        extra_delta["divine_smite_damage"] = _int(smite_roll.get("total"))
                        extra_delta["divine_smite_slot"] = smite_slot
                applied_dmg = _apply_hp_damage(
                    state, target_found[0], target_found[1], max(0, dmg_total),
                    dmg_type, module, params, seed=seed,
                )
                extra_delta.update(applied_dmg)
        elif check_kind in {"save", "saving_throw", "豁免", "concentration", "专注"}:
            ability = normalize_ability(skill_input or _param(params, "ability")) or str(skill_input or "CON").upper()
            modifier = self._save_modifier(state, kind, actor, ability)
            if check_kind in {"concentration", "专注"}:
                target = _int(_param(params, "dc", default=concentration_dc(_param(params, "damage", default=0))))
            else:
                target = _int(dc, 0)
            if not target:
                return _fail("roll_check", "豁免检定需要 DC")
            if ability in {"STR", "DEX"} and condition_flags["auto_fail_str_dex_saves"]:
                roll = {
                    "ruleset": "dnd5e", "dice_expr": "1d20", "rolls": [1], "kept": 1,
                    "total": 1 + modifier, "target": target, "dc": target,
                    "success": False, "tier": "failure", "details": {"auto_failed": True},
                }
                extra_delta["auto_failed"] = True
            else:
                if ability == "DEX" and condition_flags["dex_save_disadvantage"]:
                    has_dis = True
                advantage = "normal" if (has_adv and has_dis) else ("advantage" if has_adv else ("disadvantage" if has_dis else "normal"))
                roll = dice.roll_d20_dnd(modifier=modifier, advantage=advantage, dc=target, seed=seed)
                success = bool(roll["total"] >= target)
                roll["success"] = success
                roll["tier"] = "critical" if roll["kept"] == 20 else ("fumble" if roll["kept"] == 1 else ("success" if success else "failure"))
            check_label = f"{ability}豁免"
            skill_name = f"save:{ability}"
        else:
            if condition_flags["ability_check_disadvantage"]:
                has_dis = True
            advantage = "normal" if (has_adv and has_dis) else ("advantage" if has_adv else ("disadvantage" if has_dis else "normal"))
            modifier = actor_skill_modifier(actor, skill_input)
            target = _int(dc, 0) if dc is not None else None
            roll = dice.roll_d20_dnd(modifier=modifier, advantage=advantage, dc=target, seed=seed)
            success = bool(target is not None and roll["total"] >= target)
            roll["success"] = success
            if target is not None:
                roll["tier"] = "critical" if roll["kept"] == 20 else ("fumble" if roll["kept"] == 1 else ("success" if success else "failure"))
            check_label = f"{skill_name or '技能'}检定"
        roll.update({"actor_id": actor_id, "skill": skill_name or None, "kind": check_kind,
                     "is_hidden": is_hidden, "label": str(_param(params, "label", default="") or "")})
        roll.setdefault("details", {}).update({
            "modifier": modifier, "dc": target, "level": level,
            "advantage": advantage,
            "target_ac": target if check_kind in {"attack", "攻击"} else None,
            "target_id": _entity_key(target_found[0], target_found[1], state) if target_found else None,
        })
        summary = _TIER_ZH.get(str(roll["tier"]), str(roll["tier"]))
        description = f"{check_label}：d20 {roll['kept']}{modifier:+d} = {roll['total']} vs {target}（{summary}）"
        if extra_delta.get("damage"):
            description += f"，造成 {extra_delta['damage']} 点伤害"
        return OpExecutionResult(
            op="roll_check", success=True, description=description,
            state_delta=_jsonable({
                "actor_id": actor_id, "skill": skill_name, "target": target,
                "total": roll["total"], "tier": roll["tier"], "roll_success": roll["success"],
                "advantage": advantage,
                **extra_delta,
            }),
            public=not is_hidden, roll=_roll_model(roll),
        )

    # ------------------------------------------------------------------
    # CoC weapon attack resolution (used by roll_check kind="attack")
    # ------------------------------------------------------------------

    def _select_coc_damage_chunk(self, spec: Any, params: dict[str, Any]) -> str:
        text = str(spec or "").strip()
        if "/" not in text:
            return text
        parts = [part.strip() for part in text.split("/") if part.strip()]
        if not parts:
            return text
        band = str(_param(params, "range_band", "distance_band", "range", default="") or "").lower()
        index = 0
        if any(token in band for token in ("medium", "中距", "中")):
            index = 1
        elif any(token in band for token in ("far", "远距", "远")):
            index = 2
        return parts[min(index, len(parts) - 1)]

    def _coc_db_expr(self, attributes: dict[str, Any]) -> str:
        result = coc7e.damage_bonus_build(attributes.get("STR", 50), attributes.get("SIZ", 50))
        return str(result.get("damage_bonus") or "0")

    def _roll_coc_damage(
        self,
        spec: Any,
        attributes: dict[str, Any],
        params: dict[str, Any],
        seed: int | None,
        *,
        maximize: bool = False,
    ) -> int:
        if isinstance(spec, (int, float)) and not isinstance(spec, bool):
            return max(0, int(spec))
        text = self._select_coc_damage_chunk(spec, params)
        db_text = self._coc_db_expr(attributes)
        total = 0
        for index, (kind, sign, count, sides) in enumerate(_damage_terms(text)):
            if kind == "dice":
                if maximize:
                    total += sign * count * sides
                else:
                    rolled = dice.roll_expression(f"{count}d{sides}", seed=_seed_offset(seed, index))
                    total += sign * _int(rolled["total"])
            elif kind == "flat":
                total += sign * count
            elif kind == "db":
                for sub_index, (sub_kind, sub_sign, sub_count, sub_sides) in enumerate(_damage_terms(db_text)):
                    if sub_kind == "dice":
                        if maximize:
                            total += sign * sub_sign * sub_count * sub_sides
                        else:
                            rolled = dice.roll_expression(
                                f"{sub_count}d{sub_sides}",
                                seed=_seed_offset(seed, 20 + index * 5 + sub_index),
                            )
                            total += sign * sub_sign * _int(rolled["total"])
                    elif sub_kind == "flat":
                        total += sign * sub_sign * sub_count
        return max(0, total)

    def _coc_damage_complications(
        self,
        state: SessionState,
        kind: str,
        actor: Any,
        applied: dict[str, Any],
    ) -> dict[str, Any]:
        max_hp = _actor_max_hp(actor) or _int(applied.get("hp_before"), 0) or 1
        raw = _int(applied.get("raw_damage"), 0)
        multiplier = float(applied.get("multiplier") or 1)
        temp_absorbed = max(
            0,
            _int(applied.get("temp_hp_before"), 0) - _int(applied.get("temp_hp_after"), 0),
        )
        effective_damage = max(0, int(raw * multiplier) - temp_absorbed)
        hp_after = _int(applied.get("hp_after"), 0)
        major_wound = effective_damage >= max_hp // 2 and effective_damage > 0
        instant_death = effective_damage >= max_hp
        dying = hp_after == 0 and not instant_death
        new_conditions: list[str] = []
        if major_wound:
            _add_condition(state, kind, actor, "重伤", duration=None, concentration=False, source=None)
            new_conditions.append("重伤")
        if instant_death:
            actor.status = "dead"
            status = "dead"
        elif dying:
            actor.status = "dying"
            status = "dying"
        else:
            status = str(getattr(actor, "status", "alive") or "alive")
        return {
            "effective_damage": effective_damage,
            "major_wound": bool(major_wound),
            "dying": bool(dying),
            "instant_death": bool(instant_death),
            "unconscious": bool(hp_after == 0),
            "status": status,
            "conditions": new_conditions,
        }

    def _coc_weapon_attack(
        self,
        state: SessionState,
        params: dict[str, Any],
        kind: str,
        actor: Any,
        actor_id: str,
        skill_input: Any,
        dc: Any,
        bonus: int,
        is_hidden: bool,
        target_ref: Any,
        target_found: tuple[str, Any] | None,
        module: dict[str, Any],
        seed: int | None,
    ) -> OpExecutionResult:
        weapon_ref = _param(params, "weapon_id", "weapon", "item_id", "weapon_name")
        weapon = self._lookup_item(state, weapon_ref) if weapon_ref else {}
        if not isinstance(weapon, dict):
            weapon = {}
        weapon_id = str(weapon.get("id") or weapon_ref or "")
        weapon_skill = weapon.get("skill") or "格斗"
        skill_name = str(
            _param(params, "skill_or_ability", "skill", "ability", "skill_name", default=weapon_skill)
            or weapon_skill
        )
        resolved = coc7e.resolve_skill_target(skill_name, _as_dict(actor))
        target = _int(resolved.get("target")) if resolved else None
        sheet_skills = _actor_skill_map(actor)
        candidates = [skill_name]
        if "(" in skill_name:
            candidates.append(skill_name.split("(", 1)[0].strip())
        for candidate in candidates:
            for key, value in sheet_skills.items():
                if str(key).strip().lower() == candidate.strip().lower():
                    target = max(target or 0, _int(value))
        override_target = bool(_param(params, "override_target", default=False))
        if isinstance(dc, str):
            marker = dc.strip().lower()
            if marker in {"hard", "困难"} and target is not None:
                target = target // 2
            elif marker in {"extreme", "极难"} and target is not None:
                target = target // 5
            elif _INT_RE.match(marker) and (target is None or override_target):
                target = int(marker)
        elif isinstance(dc, (int, float)) and int(dc) > 0 and (target is None or override_target):
            target = int(dc)
        if target is None:
            return _fail("roll_check", f"未知攻击技能：{skill_name}")
        if target_ref and target_found is None:
            return _fail("roll_check", f"找不到攻击目标：{target_ref}")

        roll = dice.roll_d100_coc(max(0, target), bonus_penalty=bonus, seed=seed)
        canonical = str((resolved or {}).get("skill") or skill_name)
        roll.update({
            "actor_id": actor_id, "skill": canonical, "kind": "attack",
            "is_hidden": is_hidden, "label": str(_param(params, "label", default="") or ""),
        })
        malfunction_info = None
        malfunction_value = weapon.get("malfunction")
        if malfunction_value not in (None, ""):
            malfunction_info = coc7e.check_firearm_malfunction(roll["total"], malfunction_value)

        opposed_info: dict[str, Any] | None = None
        hit = bool(roll["success"])
        if malfunction_info is not None and malfunction_info["malfunctioned"]:
            hit = False

        if target_found is not None and (
            _param(params, "defense_mode", "defender_roll", "defender_skill", "opposed") is not None
            or bool(_param(params, "outnumbering_bonus", default=False))
        ):
            target_kind_opp, target_actor_opp = target_found
            defense_mode = str(
                _param(params, "defense_mode")
                or ("dodge" if str(_param(params, "defender_skill") or "") in {"闪避", "dodge", "Dodge"} else "fight_back")
            )
            defender_roll = _param(params, "defender_roll")
            if defender_roll is None:
                def_skill_name = _param(params, "defender_skill") or ("闪避" if defense_mode == "dodge" else "格斗")
                def_resolved = coc7e.resolve_skill_target(def_skill_name, _as_dict(target_actor_opp))
                def_target = _int((def_resolved or {}).get("target"), 25)
                defender_roll = dice.roll_d100_coc(max(1, def_target), seed=_seed_offset(seed, 5))
            opposed_info = coc7e.resolve_coc_opposed_combat(
                roll,
                defender_roll,
                defense_mode=defense_mode,
                outnumbering_bonus=bool(_param(params, "outnumbering_bonus", default=False)),
                seed=_seed_offset(seed, 6),
            )
            hit = bool(opposed_info["damage_eligible"]) and not (
                malfunction_info is not None and malfunction_info["malfunctioned"]
            )

        state_delta: dict[str, Any] = {
            "actor_id": actor_id, "skill": canonical, "target": target,
            "total": roll["total"], "tier": roll["tier"], "roll_success": roll["success"],
            "weapon_id": weapon_id, "hit": bool(hit),
        }
        if opposed_info is not None:
            state_delta["opposed"] = opposed_info
        complications: dict[str, Any] = {}
        damage_total = 0
        target_id = None
        if target_found is not None:
            target_kind, target_actor = target_found
            target_id = _entity_key(target_kind, target_actor, state)
            state_delta["target_id"] = target_id
            if hit:
                damage_spec = _param(params, "damage", "damage_expression")
                if damage_spec is None:
                    damage_spec = weapon.get("damage") or getattr(actor, "damage_dice", None) or "1D6"
                attributes = _actor_attributes(actor)
                raw_damage = self._roll_coc_damage(damage_spec, attributes, params, seed)
                explicit_impale = _param(params, "impale")
                if explicit_impale is not None:
                    impale = bool(explicit_impale)
                else:
                    weapon_blob = " ".join([
                        weapon_id, str(weapon.get("name") or ""), str(weapon.get("skill") or ""),
                        str(weapon.get("damage_type") or ""), str(params.get("damage_type") or ""),
                        canonical,
                    ]).lower()
                    is_impaling_weapon = (
                        bool(weapon.get("impale"))
                        or malfunction_value not in (None, "")
                        or any(tok in weapon_blob for tok in (
                            "pierc", "ballist", "firearm", "handgun", "rifle", "shotgun", "pistol",
                            "revolver", "dagger", "knife", "spear", "arrow", "bow", "sword",
                            "穿刺", "弹道", "射击", "手枪", "步枪", "霰弹", "匕首", "短刀", "长矛", "弓",
                        ))
                    )
                    impale = bool(is_impaling_weapon and roll["tier"] in {"extreme", "critical"})
                weapon_max = (
                    self._roll_coc_damage(damage_spec, attributes, params, seed, maximize=True)
                    if impale else None
                )
                target_armor = _int(
                    _param(params, "armor"),
                    _int(getattr(target_actor, "armor", 0), 0),
                )
                coc_applied = coc7e.apply_coc_damage(
                    target_actor,
                    raw_damage,
                    armor=target_armor,
                    impale=impale,
                    weapon_max_damage=weapon_max,
                    strict_dying=True,
                    con_check_seed=_seed_offset(seed, 9),
                )
                if coc_applied.get("major_wound") and target_kind == "npc":
                    _add_condition(state, target_kind, target_actor, "重伤", duration=None, concentration=False, source=None)
                damage_total = _int(coc_applied.get("effective_damage"))
                complications = {
                    "armor": coc_applied["armor"],
                    "armor_absorbed": coc_applied["armor_absorbed"],
                    "effective_damage": coc_applied["effective_damage"],
                    "impale": bool(impale),
                    "impale_bonus": coc_applied["impale_bonus"],
                    "major_wound": bool(coc_applied["major_wound"]),
                    "dying": bool(coc_applied["dying"]),
                    "instant_death": bool(coc_applied["instant_death"]),
                    "unconscious": bool(coc_applied["unconscious"]),
                    "con_check": coc_applied.get("con_check"),
                    "status": coc_applied["status"],
                    "conditions": list(coc_applied.get("conditions") or []),
                }
                state_delta.update({
                    "damage": damage_total,
                    "raw_damage": raw_damage,
                    "hp_before": coc_applied["hp_before"],
                    "hp_after": coc_applied["hp_after"],
                    **complications,
                })
        if target_id is None:
            state_delta.update({
                "major_wound": False, "dying": False, "instant_death": False,
                "unconscious": False, "status": str(getattr(actor, "status", "alive") or "alive"),
                "conditions": [],
            })
        if malfunction_info is not None:
            state_delta["malfunctioned"] = bool(malfunction_info["malfunctioned"])
            state_delta["malfunction"] = malfunction_info["malfunction"]
            roll.setdefault("details", {})["malfunctioned"] = bool(malfunction_info["malfunctioned"])
            roll["details"]["malfunction"] = malfunction_info["malfunction"]
            roll["details"]["malfunction_note"] = malfunction_info["note"]
        roll.setdefault("details", {}).update({
            "weapon_id": weapon_id,
            "damage": damage_total,
            **({"opposed": opposed_info} if opposed_info is not None else {}),
            **complications,
        })
        summary = _TIER_ZH.get(str(roll["tier"]), str(roll["tier"]))
        description = f"{canonical}攻击检定：{roll['total']} vs {target}（{summary}）"
        if target_found is not None:
            if hit:
                description += f"，命中造成 {damage_total} 点伤害"
                if complications.get("impale"):
                    description += "（贯穿！）"
                if complications.get("armor_absorbed"):
                    description += f"（护甲减免 {complications['armor_absorbed']}）"
                if complications.get("major_wound"):
                    description += "，造成重伤"
                if complications.get("instant_death"):
                    description += "，当场死亡"
                elif complications.get("dying"):
                    description += "，陷入濒死"
                elif complications.get("unconscious"):
                    description += "，陷入昏迷"
            else:
                description += "，未命中"
        if malfunction_info is not None and malfunction_info["malfunctioned"]:
            description += "，武器故障！"
        return OpExecutionResult(
            op="roll_check", success=True, description=description,
            state_delta=_jsonable(state_delta), public=not is_hidden,
            roll=_roll_model(roll),
        )

    # ------------------------------------------------------------------
    # 2. modify_stat
    # ------------------------------------------------------------------

    _STAT_ALIASES = {
        "hp": "hp", "health": "hp", "生命": "hp", "生命值": "hp", "伤害": "hp",
        "temp_hp": "temp_hp", "temphp": "temp_hp", "临时生命": "temp_hp",
        "san": "san", "sanity": "san", "理智": "san", "san值": "san",
        "mp": "mp", "magic": "mp", "魔法": "mp", "魔力": "mp",
        "luck": "luck", "幸运": "luck",
        "gold": "gold", "金币": "gold", "钱": "gold",
        "class_resource": "class_resource", "职业资源": "class_resource", "资源": "class_resource",
    }

    def _op_modify_stat(
        self,
        state: SessionState,
        op: AtomicOp,
        params: dict[str, Any],
        module: dict[str, Any],
        turn_number: int,
        seed: int | None,
    ) -> OpExecutionResult:
        target_ref = op.target_id or _param(params, "target_id", "entity_id", default="player")
        found = _get_entity(state, target_ref, default_player=True)
        if found is None:
            return _fail("modify_stat", f"找不到目标：{target_ref}")
        kind, actor = found
        target_id = _entity_key(kind, actor, state)
        raw_stat = str(_param(params, "stat", "stat_name", default="")).strip()
        lowered = raw_stat.lower()
        damage_type = _param(params, "damage_type", "type")
        delta = _int(_param(params, "delta", "amount", "value", default=0))
        reason = str(_param(params, "reason", "description", default="") or "")
        slot_match = re.match(r"^(?:spell_slot|spell_slots|slot|法术位)[:_\s]*([1-9])$", lowered)
        stat = self._STAT_ALIASES.get(lowered)
        slot_key = None
        if slot_match:
            stat = "spell_slot"
            slot_key = slot_match.group(1)
        elif lowered in {"spell_slot", "法术位"}:
            stat = "spell_slot"
            slot_key = str(_int(_param(params, "slot_level", "slot", default=1), 1))
        if stat is None:
            return _fail("modify_stat", f"不支持的属性：{raw_stat or '(empty)'}")
        state_delta: dict[str, Any] = {"target_id": target_id, "stat": raw_stat, "requested_delta": delta}
        if reason:
            state_delta["reason"] = reason

        if stat == "hp":
            if delta < 0:
                change = _apply_hp_damage(state, kind, actor, -delta, damage_type, module, params, seed=seed)
                state_delta.update(change)
            elif delta > 0:
                state_delta.update(_apply_hp_heal(state, kind, actor, delta))
            else:
                state_delta.update({"hp_before": _actor_hp(actor), "hp_after": _actor_hp(actor), "damage": 0})
        elif stat == "temp_hp":
            before = _actor_temp_hp(state, kind, actor)
            after = max(0, min(999, before + delta))
            _set_actor_temp_hp(state, kind, actor, after)
            state_delta.update({"before": before, "after": after, "delta": after - before})
        elif stat == "san":
            before = _actor_san(state, kind, actor)
            if before is None:
                return _fail("modify_stat", "目标没有理智属性")
            max_san = getattr(actor, "max_san", None)
            after = max(0, before + delta)
            if max_san is not None:
                after = min(max(0, _int(max_san)), after)
            _set_actor_san(state, kind, actor, after)
            state_delta.update({"before": before, "after": after, "delta": after - before})
        elif stat == "mp":
            before = getattr(actor, "mp", None)
            if before is None:
                return _fail("modify_stat", "目标没有魔法值属性")
            before = max(0, _int(before))
            max_mp = getattr(actor, "max_mp", None)
            after = max(0, before + delta)
            if max_mp is not None:
                after = min(max(0, _int(max_mp)), after)
            actor.mp = after
            state_delta.update({"before": before, "after": after, "delta": after - before})
        elif stat == "luck":
            before = _actor_luck(actor)
            after = max(0, min(99, before + delta))
            if hasattr(actor, "luck"):
                actor.luck = after
            else:
                attrs = getattr(actor, "attributes", None)
                if isinstance(attrs, dict):
                    attrs["LUCK"] = after
                else:
                    state.flags.setdefault("actor_luck", {})[target_id] = after
            state_delta.update({"before": before, "after": after, "delta": after - before})
        elif stat == "gold":
            if kind != "player":
                return _fail("modify_stat", "只有主角持有金币属性")
            before = max(0, _int(getattr(actor, "gold", 0)))
            after = max(0, before + delta)
            actor.gold = after
            state_delta.update({"gold_before": before, "gold_after": after, "gold_delta": after - before})
        elif stat == "spell_slot":
            slots = _as_dict(getattr(actor, "spell_slots", {}) or {})
            before = max(0, _int(slots.get(str(slot_key), 0)))
            after = max(0, before + delta)
            max_slots = _as_dict(getattr(actor, "max_spell_slots", {}) or {})
            if str(slot_key) in max_slots:
                after = min(max(0, _int(max_slots[str(slot_key)])), after)
            slots[str(slot_key)] = after
            if hasattr(actor, "spell_slots"):
                actor.spell_slots = slots
            state_delta.update({"slot_level": slot_key, "before": before, "after": after,
                                "delta": after - before})
        elif stat == "class_resource":
            if not hasattr(actor, "class_resource"):
                return _fail("modify_stat", "目标没有职业资源属性")
            before = max(0, _int(actor.class_resource))
            after = max(0, before + delta)
            max_resource = max(0, _int(getattr(actor, "max_class_resource", 0)))
            if max_resource:
                after = min(max_resource, after)
            actor.class_resource = after
            if hasattr(actor, "class_resource_current"):
                actor.class_resource_current = after
            state_delta.update({"before": before, "after": after, "delta": after - before})
        state_delta = _jsonable(state_delta)
        stat_label = raw_stat or stat
        description = f"{target_id} 的 {stat_label} {'+' if delta >= 0 else ''}{delta}"
        if reason:
            description += f"（{reason}）"
        return OpExecutionResult(op="modify_stat", success=True, description=description,
                                 state_delta=state_delta, public=True)

    # ------------------------------------------------------------------
    # 3 & 4. conditions
    # ------------------------------------------------------------------

    def _op_apply_condition(
        self,
        state: SessionState,
        op: AtomicOp,
        params: dict[str, Any],
        module: dict[str, Any],
        turn_number: int,
        seed: int | None,
    ) -> OpExecutionResult:
        target_ref = op.target_id or _param(params, "target_id", "entity_id", default=op.actor_id or "player")
        found = _get_entity(state, target_ref, default_player=True)
        if found is None:
            return _fail("apply_condition", f"找不到目标：{target_ref}")
        kind, actor = found
        target_id = _entity_key(kind, actor, state)
        condition = str(_param(params, "condition", "condition_name", "status", default="")).strip()
        if not condition:
            return _fail("apply_condition", "缺少 condition")
        duration = _param(params, "duration_turns", "duration")
        concentration = bool(_param(params, "requires_concentration", default=False))
        source = str(_param(params, "source_actor_id", "source", default=op.actor_id or "player") or "player")
        dropped: list[dict[str, Any]] = []
        if concentration:
            dropped = _clear_source_concentration(state, source)
            source_found = _get_entity(state, source)
            if source_found and source_found[0] in {"player", "companion"}:
                source_found[1].concentration = condition
        _add_condition(state, kind, actor, condition, duration=duration,
                       concentration=concentration, source=source if concentration else _param(params, "source_actor_id", "source"))
        state_delta = {
            "target_id": target_id, "condition": condition,
            "duration_turns": int(duration) if duration is not None else None,
            "requires_concentration": concentration, "source_actor_id": source,
            "dropped": dropped,
        }
        if concentration:
            state_delta["concentration"] = condition
        return OpExecutionResult(op="apply_condition", success=True,
                                 description=f"{target_id} 获得状态：{condition}",
                                 state_delta=state_delta, public=True)

    def _op_remove_condition(
        self,
        state: SessionState,
        op: AtomicOp,
        params: dict[str, Any],
        module: dict[str, Any],
        turn_number: int,
        seed: int | None,
    ) -> OpExecutionResult:
        target_ref = op.target_id or _param(params, "target_id", "entity_id", default=op.actor_id or "player")
        found = _get_entity(state, target_ref, default_player=True)
        if found is None:
            return _fail("remove_condition", f"找不到目标：{target_ref}")
        kind, actor = found
        target_id = _entity_key(kind, actor, state)
        condition = str(_param(params, "condition", "condition_name", "status", default="")).strip()
        if not condition:
            return _fail("remove_condition", "缺少 condition")
        removed = _remove_condition_named(state, kind, actor, condition)
        if not removed:
            return _fail("remove_condition", f"{target_id} 没有状态：{condition}")
        for entry in removed:
            source = _condition_get(entry, "source_actor_id")
            source_found = _get_entity(state, source) if source else None
            if source_found and source_found[0] in {"player", "companion"}:
                if str(getattr(source_found[1], "concentration", "") or "") == condition:
                    source_found[1].concentration = None
        return OpExecutionResult(op="remove_condition", success=True,
                                 description=f"{target_id} 移除状态：{condition}",
                                 state_delta={"target_id": target_id, "condition": condition,
                                              "removed": len(removed)}, public=True)

    # ------------------------------------------------------------------
    # 5. cast_srd_spell
    # ------------------------------------------------------------------

    def _caster_class_id(self, state: SessionState, kind: str, actor: Any, module: dict[str, Any]) -> str | None:
        class_rec = resolve_class(getattr(actor, "class_name", None))
        if class_rec:
            return str(class_rec.get("id"))
        if kind == "companion":
            companion_id = _entity_key(kind, actor, state)
            for candidate in (
                state.flags.get("companion_class"),
                state.flags.get(f"{companion_id}_class"),
                _module_companion(module).get("class_id"),
                _module_companion(module).get("class"),
                getattr(actor, "role", None),
                getattr(actor, "name", None),
            ):
                found = resolve_class(candidate)
                if found:
                    return str(found.get("id"))
        if kind == "npc":
            spec = _npc_spec(module, actor)
            for candidate in (spec.get("class_id"), spec.get("class"), spec.get("role"), getattr(actor, "role", None)):
                found = resolve_class(candidate)
                if found:
                    return str(found.get("id"))
        return None

    def _caster_spellcasting(
        self, state: SessionState, kind: str, actor: Any, module: dict[str, Any], params: dict[str, Any]
    ) -> dict[str, Any]:
        class_id = self._caster_class_id(state, kind, actor, module)
        class_rec = resolve_class(class_id) if class_id else None
        ability = normalize_ability(_param(params, "casting_ability", "spellcasting_ability"))
        if not ability and class_rec:
            ability = normalize_ability(class_rec.get("spellcasting_ability"))
        attributes = _actor_attributes(actor)
        if not ability:
            scores = {key: _int(attributes.get(key, 10), 10) for key in ("INT", "WIS", "CHA")}
            ability = max(scores, key=lambda key: scores[key])
        if ability in attributes:
            modifier = ability_modifier(attributes.get(ability, 10))
        else:
            modifier = _int(_param(params, "casting_modifier", "spell_modifier", default=0), 0)
        level = _actor_level(state, kind, actor)
        prof = proficiency_bonus(level)
        return {
            "ability": ability,
            "modifier": modifier,
            "level": level,
            "proficiency_bonus": prof,
            "spell_save_dc": 8 + prof + modifier,
            "spell_attack_bonus": prof + modifier,
            "class_id": class_id,
        }

    def _caster_slots(self, state: SessionState, kind: str, actor: Any) -> dict[str, int]:
        if kind in {"player", "companion"}:
            return {str(k): max(0, _int(v)) for k, v in (_as_dict(getattr(actor, "spell_slots", {}) or {})).items()}
        npc_id = _entity_key(kind, actor, state)
        store = state.flags.get("npc_spell_slots") or {}
        if not isinstance(store, dict):
            store = {}
        return {str(k): max(0, _int(v)) for k, v in (_as_dict(store.get(npc_id, {}))).items()}

    def _write_caster_slots(self, state: SessionState, kind: str, actor: Any, slots: dict[str, int]) -> None:
        if kind in {"player", "companion"}:
            actor.spell_slots = {str(k): max(0, _int(v)) for k, v in slots.items()}
        else:
            npc_id = _entity_key(kind, actor, state)
            state.flags.setdefault("npc_spell_slots", {})[npc_id] = {
                str(k): max(0, _int(v)) for k, v in slots.items()
            }

    def _set_source_concentration(self, state: SessionState, kind: str, actor: Any, source_id: str, name: str) -> None:
        if kind in {"player", "companion"}:
            actor.concentration = name
        else:
            state.flags.setdefault("npc_concentration", {})[source_id] = name

    def _dispel_target(self, state: SessionState, kind: str, actor: Any) -> list[dict[str, Any]]:
        target_id = _entity_key(kind, actor, state)
        removed: list[dict[str, Any]] = []
        for other_kind, other, other_id, conditions in list(_iter_condition_targets(state)):
            keep = []
            for condition in conditions:
                requires = bool(_condition_get(condition, "requires_concentration", False))
                owner = str(_condition_get(condition, "source_actor_id", "") or "")
                if requires and (other_id == target_id or owner == target_id):
                    removed.append({"target_id": other_id, "condition": _condition_name(condition)})
                else:
                    keep.append(condition)
            if len(keep) != len(conditions):
                if other_kind in {"player", "companion"}:
                    other.conditions = [ConditionState.model_validate(c) if isinstance(c, dict) else c for c in keep]
                else:
                    conditions[:] = keep
        if kind in {"player", "companion"}:
            actor.concentration = None
        else:
            state.flags.setdefault("npc_concentration", {}).pop(target_id, None)
        return removed

    def _cast_coc_mythos_spell(
        self,
        state: SessionState,
        kind: str,
        caster: Any,
        caster_id: str,
        spell_ref: Any,
        params: dict[str, Any],
        is_hidden: bool,
        seed: int | None,
    ) -> OpExecutionResult:
        spell = get_coc_spell(str(spell_ref or "")) if spell_ref else None
        if not spell:
            return _fail("cast_srd_spell", f"未知克苏鲁神话法术：{spell_ref}", public=not is_hidden)
        raw_mp_cost = _param(params, "mp_cost", default=spell.get("mp_cost"))
        if isinstance(raw_mp_cost, (int, float)) and not isinstance(raw_mp_cost, bool):
            mp_cost = max(0, int(raw_mp_cost))
        else:
            mp_text = str(raw_mp_cost or "0").strip()
            dice_match = re.search(r"(\d*[dD]\d+(?:[+-]\d+)?)", mp_text)
            if _INT_RE.match(mp_text):
                mp_cost = max(0, int(mp_text))
            elif dice_match:
                mp_cost = max(0, _int(dice.roll_expression(dice_match.group(1), seed=_seed_offset(seed, 3)).get("total"), 0))
            else:
                num_match = re.search(r"(\d+)", mp_text)
                mp_cost = max(0, int(num_match.group(1))) if num_match else 0
        mp_before = max(0, _int(getattr(caster, "mp", 0), 0))
        if mp_before < mp_cost:
            return _fail(
                "cast_srd_spell",
                f"魔法值不足：施放 {spell.get('name_zh') or spell.get('name')} 需要 {mp_cost} MP，当前 {mp_before}",
                public=not is_hidden,
            )
        if hasattr(caster, "mp"):
            caster.mp = mp_before - mp_cost
        mp_after = max(0, _int(getattr(caster, "mp", mp_before - mp_cost), 0))

        san_cost_expr = _param(params, "san_cost", default=spell.get("san_cost") or "0")
        san_before = _actor_san(state, kind, caster)
        san_loss = 0
        san_rolls: list[int] = []
        san_after = san_before
        madness_info: dict[str, Any] = {}
        if san_cost_expr not in (None, "", "0", 0):
            san_text = str(san_cost_expr).strip()
            if "可变" in san_text and ("一半" in san_text or "half" in san_text.lower()):
                san_loss = max(1, (mp_cost + 1) // 2) if mp_cost > 0 else 0
                san_rolls = [san_loss] if san_loss else []
            else:
                dice_or_num = re.search(r"(\d*[dD]\d+(?:[+-]\d+)?|\d+)", san_text)
                expr_to_roll = dice_or_num.group(1) if dice_or_num else san_text
                loss_res = coc7e.roll_san_loss(expr_to_roll, seed=seed)
                san_loss = max(0, _int(loss_res.get("total"), 0))
                san_rolls = list(loss_res.get("rolls") or [])
        if san_before is not None:
            san_after = max(0, san_before - san_loss)
            _set_actor_san(state, kind, caster, san_after)
            if san_loss > 0:
                day_index = max(0, _int(state.in_game_minutes, 1380) // 1440)
                day_key = f"{caster_id}:{day_index}"
                daily_store = state.flags.setdefault("coc_daily_san_loss", {})
                daily_total = max(0, _int(daily_store.get(day_key), 0)) + san_loss
                daily_store[day_key] = daily_total
                start_store = state.flags.setdefault("coc_day_start_san", {})
                if day_key not in start_store:
                    start_store[day_key] = san_before
                day_start_san = max(0, _int(start_store.get(day_key), san_before))
                madness_rng = dice.make_rng(_seed_offset(seed, 13)) if seed is not None else None
                madness_info = coc7e.resolve_coc_madness(
                    san_loss, san_before, daily_total, day_start_san, "realtime", madness_rng,
                    mythos_skill=coc7e.get_skill_value(_actor_skill_map(caster), "克苏鲁神话"),
                )
                if madness_info.get("temporary_madness"):
                    _add_condition(state, kind, caster, "临时疯狂", duration=10)
                if madness_info.get("indefinite_insanity"):
                    _add_condition(state, kind, caster, "不定期疯狂", duration=None)

        pow_cost = max(0, _int(_param(params, "pow_cost", default=spell.get("pow_cost")), 0))
        pow_before = None
        pow_after = None
        if pow_cost > 0 and isinstance(getattr(caster, "attributes", None), dict):
            pow_before = max(0, _int(caster.attributes.get("POW"), 50))
            pow_after = max(0, pow_before - pow_cost)
            caster.attributes["POW"] = pow_after
            if hasattr(caster, "max_mp") and caster.max_mp is not None:
                caster.max_mp = min(caster.max_mp, max(0, pow_after // 5))
                if hasattr(caster, "mp") and caster.mp is not None:
                    caster.mp = min(caster.mp, caster.max_mp)

        spell_name = str(spell.get("name_zh") or spell.get("name") or spell_ref)
        desc = f"{caster_id} 施放神话法术 {spell_name}（消耗 MP {mp_cost}"
        if san_loss:
            desc += f"，SAN -{san_loss}"
        if pow_cost:
            desc += f"，永久 POW -{pow_cost}"
        desc += "）"
        return OpExecutionResult(
            op="cast_srd_spell", success=True, description=desc,
            state_delta=_jsonable({
                "ruleset": "coc7e",
                "spell_id": spell.get("id") or str(spell_ref),
                "spell_name": spell_name,
                "caster_id": caster_id,
                "mp_cost": mp_cost, "mp_before": mp_before, "mp_after": mp_after,
                "san_cost": str(san_cost_expr), "san_loss": san_loss, "san_rolls": san_rolls,
                "san_before": san_before, "san_after": san_after,
                "pow_cost": pow_cost, "pow_before": pow_before, "pow_after": pow_after,
                "temporary_madness": bool(madness_info.get("temporary_madness", False)),
                "indefinite_insanity": bool(madness_info.get("indefinite_insanity", False)),
                "effect": spell.get("effect") or spell.get("summary_zh") or "",
            }),
            public=not is_hidden,
        )

    def _op_cast_srd_spell(
        self,
        state: SessionState,
        op: AtomicOp,
        params: dict[str, Any],
        module: dict[str, Any],
        turn_number: int,
        seed: int | None,
    ) -> OpExecutionResult:
        is_hidden = bool(_param(params, "is_hidden", default=False))
        caster_ref = _param(params, "caster_id", "actor_id", default=op.actor_id or "player") or "player"
        found = _get_entity(state, caster_ref, default_player=True)
        if found is None:
            return _fail("cast_srd_spell", f"找不到施法者：{caster_ref}", public=not is_hidden)
        kind, caster = found
        caster_id = _entity_key(kind, caster, state)
        spell_ref = _param(params, "spell_id", "spell", "spell_name", "name")
        if _ruleset(state) == "coc7e":
            return self._cast_coc_mythos_spell(state, kind, caster, caster_id, spell_ref, params, is_hidden, seed)
        base_spell = get_spell(str(spell_ref)) if spell_ref else None
        spell = _enrich_spell_record(spell_ref, base_spell)
        if not spell:
            return _fail("cast_srd_spell", f"未知法术：{spell_ref}", public=not is_hidden)
        spell_id = str(spell.get("id") or spell_ref)
        spell_level = max(0, _int(spell.get("level"), 0))
        is_ritual = bool(_param(params, "ritual", "as_ritual", default=False))
        if is_ritual and not bool(spell.get("ritual")):
            return _fail("cast_srd_spell", f"{spell.get('name_zh') or spell.get('name')} 不能作为仪式施放", public=not is_hidden)
        slot_level = _int(_param(params, "slot_level", default=spell_level), spell_level)
        if spell_level == 0 or is_ritual:
            slot_level = spell_level if is_ritual else 0
        if spell_level > 0 and not is_ritual and slot_level < spell_level:
            return _fail("cast_srd_spell", f"{spell_level} 环法术至少需要 {spell_level} 环法术位",
                         public=not is_hidden)
        slots = self._caster_slots(state, kind, caster)
        if spell_level > 0 and not is_ritual and slots.get(str(slot_level), 0) <= 0:
            return _fail("cast_srd_spell", f"{slot_level} 环法术位不足", public=not is_hidden)
        class_id = self._caster_class_id(state, kind, caster, module)
        allowed_classes = _normalize_spell_classes(spell.get("classes"))
        normalized_class_id = str(class_id or "").strip().lower()
        if normalized_class_id and allowed_classes and normalized_class_id not in allowed_classes:
            class_rec = resolve_class(class_id)
            class_name = (class_rec or {}).get("name_zh") or (class_rec or {}).get("name") or class_id
            return _fail("cast_srd_spell", f"{class_name} 不能施放 {spell.get('name')}",
                         public=not is_hidden)
        cast_info = self._caster_spellcasting(state, kind, caster, module, params)

        raw_targets = _param(params, "target_ids", "targets", "target_id", default=op.target_id)
        if op.target_id and not raw_targets:
            raw_targets = op.target_id
        if isinstance(raw_targets, (str, int)):
            raw_targets = [raw_targets]
        if isinstance(raw_targets, dict):
            raw_targets = [raw_targets.get("target_id") or raw_targets.get("id")]
        if not raw_targets:
            target_type = str(spell.get("target_type") or "").lower()
            spell_range = str(spell.get("range") or "").lower()
            if target_type in {"self", "touch", "utility"} or spell_range.startswith("self"):
                raw_targets = [caster_id]
            else:
                return _fail("cast_srd_spell", f"{spell.get('name')} 需要目标", public=not is_hidden)
        targets: list[tuple[str, Any, str]] = []
        seen: set[str] = set()
        for reference in raw_targets:
            target_found = _get_entity(state, reference, default_player=reference in (None, ""))
            if target_found is None:
                return _fail("cast_srd_spell", f"找不到目标：{reference}", public=not is_hidden)
            target_kind, target_actor = target_found
            target_id = _entity_key(target_kind, target_actor, state)
            if target_id in seen:
                continue
            seen.add(target_id)
            targets.append((target_kind, target_actor, target_id))
        spell_range_lower = str(spell.get("range") or "").strip().lower()
        if spell_range_lower.startswith("touch") and bool(_param(params, "enforce_reach", default=True)):
            caster_zone = getattr(caster, "zone", None) or state.zone_map.get(caster_id)
            for _tk, t_actor, t_id in targets:
                if t_id == caster_id:
                    continue
                t_zone = getattr(t_actor, "zone", None) or state.zone_map.get(t_id)
                if caster_zone and t_zone and not can_reach(caster_zone, t_zone, "melee"):
                    return _fail(
                        "cast_srd_spell",
                        f"接触法术 {spell.get('name_zh') or spell.get('name')} 够不到 {t_id}（施法者 {caster_zone}，目标 {t_zone}）",
                        public=not is_hidden,
                    )
        max_targets = _int(spell.get("max_targets"), 0)
        notes: list[str] = []
        if max_targets and len(targets) > max_targets:
            notes.append(f"目标数超过上限 {max_targets}，仅影响前 {max_targets} 个")
            targets = targets[:max_targets]

        if spell_level > 0 and not is_ritual:
            slots[str(slot_level)] = max(0, slots.get(str(slot_level), 0) - 1)
            self._write_caster_slots(state, kind, caster, slots)

        concentration_name = str(spell.get("name_zh") or spell.get("name") or spell_id)
        concentration_dropped: list[dict[str, Any]] = []
        if spell.get("concentration"):
            concentration_dropped = _clear_source_concentration(state, caster_id)
            self._set_source_concentration(state, kind, caster, caster_id, concentration_name)

        effects = self._spell_effects(
            state, kind, caster, caster_id, spell, targets, cast_info, module,
            turn_number, seed, params, slot_level=slot_level,
        )
        state_delta: dict[str, Any] = {
            "spell_id": spell_id,
            "spell_name": concentration_name,
            "spell_level": spell_level,
            "slot_level": slot_level,
            "ritual": is_ritual,
            "ritual_minutes": 10 if is_ritual else 0,
            "slot_remaining": slots.get(str(slot_level)) if (spell_level > 0 and not is_ritual) else None,
            "caster_id": caster_id,
            "targets": effects.get("targets", []),
            "conditions": effects.get("conditions", []),
            "concentration": concentration_name if spell.get("concentration") else None,
            "concentration_dropped": concentration_dropped,
            "notes": notes + effects.get("notes", []),
        }
        for extra_key, extra_value in effects.items():
            if extra_key not in {"targets", "conditions", "notes", "roll", "description_extra"}:
                state_delta[extra_key] = extra_value
        state_delta = _jsonable(state_delta)
        roll = effects.get("roll")
        description = f"{caster_id} 施放 {concentration_name}"
        if is_ritual:
            description += "（仪式施法，不消耗法术位，耗时 +10 分钟）"
        elif spell_level > 0:
            description += f"（{slot_level} 环法术位）"
        if effects.get("description_extra"):
            description += "：" + str(effects["description_extra"])
        return OpExecutionResult(
            op="cast_srd_spell", success=True, description=description,
            state_delta=state_delta, public=not is_hidden,
            roll=_roll_model(roll) if roll else None,
        )

    def _upcast_spell_dice(
        self,
        spell: dict[str, Any],
        base_expr: str,
        spell_level: int,
        slot_level: int,
        *,
        kind: str = "damage",
    ) -> str:
        if not base_expr:
            return ""
        extra_levels = max(0, int(slot_level) - int(spell_level))
        if extra_levels <= 0 or spell_level <= 0:
            return base_expr
        map_keys = (
            ("heal_at_slot_level", "healing_at_slot_level")
            if kind == "heal"
            else ("damage_at_slot_level",)
        )
        for map_key in map_keys:
            table = spell.get(map_key)
            if isinstance(table, dict):
                direct = table.get(str(slot_level))
                if direct:
                    return str(direct).strip()
        higher_text = str(spell.get("higher_level") or spell.get("description") or "").lower()
        match = re.match(r"^\s*(\d+)[dD](\d+)(.*)$", base_expr.strip())
        if not match:
            return base_expr
        base_count = int(match.group(1))
        sides = int(match.group(2))
        suffix = match.group(3) or ""
        step_match = re.search(r"(?:increase|additional|extra)\D{0,25}(\d+)[dD](\d+)", higher_text)
        if step_match and int(step_match.group(2)) == sides:
            per_level = max(1, int(step_match.group(1)))
            return f"{base_count + extra_levels * per_level}d{sides}{suffix}"
        if any(tok in higher_text for tok in ("higher", "slot level above", "高环", "每高一环")):
            return f"{base_count + extra_levels}d{sides}{suffix}"
        return f"{base_count + extra_levels}d{sides}{suffix}"

    def _spell_effects(
        self,
        state: SessionState,
        caster_kind: str,
        caster: Any,
        caster_id: str,
        spell: dict[str, Any],
        targets: list[tuple[str, Any, str]],
        cast_info: dict[str, Any],
        module: dict[str, Any],
        turn_number: int,
        seed: int | None,
        params: dict[str, Any],
        *,
        slot_level: int | None = None,
    ) -> dict[str, Any]:
        attack_type = str(spell.get("attack_type") or "utility").lower()
        spell_level = max(0, _int(spell.get("level"), 0))
        effective_slot = _int(slot_level, spell_level) if slot_level is not None else spell_level
        extra_levels = max(0, effective_slot - spell_level) if spell_level > 0 else 0
        damage_type = spell.get("damage_type")
        base_damage_expr = str(spell.get("damage_dice") or "")
        damage_expr = self._upcast_spell_dice(spell, base_damage_expr, spell_level, effective_slot, kind="damage") if attack_type != "auto" else base_damage_expr
        save_ability = normalize_ability(spell.get("save_ability"))
        condition_name = str(spell.get("condition_on_fail") or "")
        condition_duration = _int(spell.get("condition_duration_turns") or spell.get("duration_turns") or 10, 10)
        requires_concentration = bool(spell.get("concentration"))
        spell_name = str(spell.get("name_zh") or spell.get("name") or spell.get("id"))
        entries: list[dict[str, Any]] = []
        added_conditions: list[dict[str, Any]] = []
        notes: list[str] = []
        primary_roll: dict[str, Any] | None = None
        heal_modifier = cast_info["modifier"] if spell.get("add_spellcasting_mod") else 0
        if extra_levels > 0 and damage_expr != base_damage_expr:
            notes.append(f"升环施法（{effective_slot} 环）：伤害骰提升为 {damage_expr}")

        def add_condition(target_kind: str, target_actor: Any, target_id: str) -> None:
            if not condition_name:
                return
            _add_condition(
                state, target_kind, target_actor, condition_name,
                duration=condition_duration, concentration=requires_concentration,
                source=caster_id,
            )
            added_conditions.append({
                "target_id": target_id, "condition": condition_name,
                "duration_turns": condition_duration,
                "requires_concentration": requires_concentration,
            })

        def mark_entry(target_kind: str, target_actor: Any, target_id: str) -> dict[str, Any]:
            entry = {"target_id": target_id, "kind": target_kind}
            entries.append(entry)
            return entry

        if attack_type == "save":
            damage_total = 0
            damage_dice_result = None
            if damage_expr:
                damage_dice_result = dice.roll_expression(damage_expr, seed=seed)
                damage_total = _int(damage_dice_result.get("total"))
            spell_dc = cast_info["spell_save_dc"]
            for index, (target_kind, target_actor, target_id) in enumerate(targets):
                entry = mark_entry(target_kind, target_actor, target_id)
                save_mod = self._save_modifier(state, target_kind, target_actor, save_ability or "DEX")
                t_flags = _dnd_condition_flags([_condition_name(c) for c in _conditions_list(state, target_kind, target_actor)])
                if (save_ability or "DEX") in {"STR", "DEX"} and t_flags.get("auto_fail_str_dex_saves"):
                    save_roll = {
                        "ruleset": "dnd5e", "dice_expr": "1d20", "rolls": [1], "kept": 1,
                        "total": 1 + save_mod, "target": spell_dc, "dc": spell_dc,
                        "success": False, "tier": "failure", "details": {"auto_failed": True},
                    }
                else:
                    save_adv = "disadvantage" if ((save_ability or "DEX") == "DEX" and t_flags.get("dex_save_disadvantage")) else "normal"
                    save_roll = dice.roll_d20_dnd(
                        modifier=save_mod, advantage=save_adv, dc=spell_dc, seed=_seed_offset(seed, 10 + index),
                    )
                if primary_roll is None:
                    primary_roll = save_roll
                saved = bool(save_roll["success"])
                damage = damage_total
                if saved:
                    damage = damage_total // 2 if spell.get("half_on_save") else 0
                applied = _apply_hp_damage(
                    state, target_kind, target_actor, damage, damage_type, module, params,
                    seed=_seed_offset(seed, 100 + index),
                )
                entry.update({
                    "save_ability": save_ability, "save_modifier": save_mod,
                    "save_total": save_roll["total"], "save_dc": spell_dc, "save_success": saved,
                    **applied,
                })
                if not saved:
                    add_condition(target_kind, target_actor, target_id)
                    if condition_name:
                        entry["condition"] = condition_name
            if damage_dice_result:
                notes.append(f"{spell_name} 伤害掷骰 {damage_expr} = {damage_total}")
            return {
                "targets": entries, "conditions": added_conditions, "notes": notes,
                "roll": primary_roll, "damage_dice": damage_expr, "damage_total": damage_total,
                "description_extra": f"{len(entries)} 个目标进行 {save_ability} 豁免",
            }

        if attack_type == "attack":
            target_ac_override = _param(params, "target_ac")
            base_rays = _int(spell.get("rays") or spell.get("beams") or 0)
            ray_count = (base_rays + extra_levels) if base_rays > 1 else base_rays
            allocations: dict[str, int] = {}
            if ray_count > 1 and targets:
                allocations = {target_id: 0 for _, _, target_id in targets}
                for index in range(ray_count):
                    allocations[targets[index % len(targets)][2]] += 1
            else:
                allocations = {target_id: 1 for _, _, target_id in targets}
            total_hits = 0
            total_attacks = 0
            total_damage = 0
            roll_index = 0
            for target_kind, target_actor, target_id in targets:
                entry = mark_entry(target_kind, target_actor, target_id)
                target_ac = _int(target_ac_override, _actor_ac(target_actor, state, target_kind, turn_number))
                hits = 0
                damage_done = 0
                for _ in range(allocations.get(target_id, 1)):
                    attack_roll = dice.roll_d20_dnd(
                        modifier=cast_info["spell_attack_bonus"], dc=target_ac,
                        seed=_seed_offset(seed, 20 + roll_index),
                    )
                    roll_index += 1
                    total_attacks += 1
                    if primary_roll is None:
                        primary_roll = attack_roll
                    hit = bool(attack_roll["kept"] == 20 or (attack_roll["total"] >= target_ac and attack_roll["kept"] != 1))
                    if not hit:
                        continue
                    hits += 1
                    total_hits += 1
                    if damage_expr:
                        damage_result = dice.roll_expression(damage_expr, seed=_seed_offset(seed, 60 + roll_index))
                        dealt = _int(damage_result.get("total"))
                        if attack_roll["kept"] == 20:
                            critical_result = dice.roll_expression(damage_expr, seed=_seed_offset(seed, 90 + roll_index))
                            dealt += _int(critical_result.get("total"))
                        dealt += heal_modifier
                        applied = _apply_hp_damage(
                            state, target_kind, target_actor, dealt, damage_type, module, params,
                            seed=_seed_offset(seed, 120 + roll_index),
                        )
                        damage_done += _int(applied.get("damage"))
                        total_damage += _int(applied.get("damage"))
                        entry.update(applied)
                    if condition_name:
                        add_condition(target_kind, target_actor, target_id)
                        entry["condition"] = condition_name
                entry.update({"hits": hits, "target_ac": target_ac, "damage": damage_done})
            return {
                "targets": entries, "conditions": added_conditions, "notes": notes,
                "roll": primary_roll, "damage_dice": damage_expr, "damage_total": total_damage,
                "attack_total": total_attacks, "hits": total_hits,
                "description_extra": f"{total_hits}/{total_attacks} 次命中，造成 {total_damage} 伤害",
            }

        if attack_type == "auto":
            base_darts = max(1, _int(spell.get("darts") or spell.get("rays") or 1))
            dart_count = base_darts + extra_levels
            allocations = {target_id: 0 for _, _, target_id in targets}
            for index in range(dart_count):
                if not targets:
                    break
                allocations[targets[index % len(targets)][2]] += 1
            for target_kind, target_actor, target_id in targets:
                entry = mark_entry(target_kind, target_actor, target_id)
                damage_done = 0
                for dart_index in range(allocations.get(target_id, 0)):
                    if not damage_expr:
                        continue
                    damage_result = dice.roll_expression(damage_expr, seed=_seed_offset(seed, 30 + dart_index))
                    if primary_roll is None:
                        primary_roll = damage_result
                    damage_done += _int(damage_result.get("total"))
                applied = _apply_hp_damage(
                    state, target_kind, target_actor, damage_done, damage_type, module, params,
                    seed=_seed_offset(seed, 140),
                )
                entry.update(applied)
                entry["darts"] = allocations.get(target_id, 0)
            return {
                "targets": entries, "conditions": added_conditions, "notes": notes,
                "roll": primary_roll, "damage_total": sum(_int(e.get("damage")) for e in entries),
                "darts": dart_count,
                "description_extra": f"{dart_count} 枚飞弹自动命中",
            }

        if attack_type == "heal":
            base_healing_expr = str(spell.get("healing_dice") or params.get("healing_dice") or "")
            healing_expr = self._upcast_spell_dice(spell, base_healing_expr, spell_level, effective_slot, kind="heal")
            total_healed = 0
            for index, (target_kind, target_actor, target_id) in enumerate(targets):
                entry = mark_entry(target_kind, target_actor, target_id)
                healing = 0
                if healing_expr:
                    healing_result = dice.roll_expression(healing_expr, seed=_seed_offset(seed, 40 + index))
                    if primary_roll is None:
                        primary_roll = healing_result
                    healing = _int(healing_result.get("total")) + heal_modifier
                applied = _apply_hp_heal(state, target_kind, target_actor, healing)
                total_healed += _int(applied.get("healing"))
                entry.update(applied)
                entry["healing"] = _int(applied.get("healing"))
                add_condition(target_kind, target_actor, target_id)
            return {
                "targets": entries, "conditions": added_conditions, "notes": notes,
                "roll": primary_roll, "healing_total": total_healed,
                "description_extra": f"治疗 {total_healed} 点生命",
            }

        if attack_type == "revive":
            revived = 0
            for target_kind, target_actor, target_id in targets:
                entry = mark_entry(target_kind, target_actor, target_id)
                status_before = str(getattr(target_actor, "status", "alive") or "alive")
                if status_before == "dead":
                    target_actor.status = "alive"
                    target_actor.hp = max(1, _int(_param(params, "revive_hp", default=1), 1))
                    revived += 1
                    entry.update({"status_before": "dead", "status_after": "alive", "hp_after": target_actor.hp})
                else:
                    entry["note"] = "目标未死亡，法术无额外效果"
            return {
                "targets": entries, "conditions": added_conditions, "notes": notes,
                "roll": None, "revived": revived, "description_extra": f"复活 {revived} 个目标",
            }

        # buff / utility / control spells
        effect_total = 0
        if spell.get("effect_dice"):
            effect_result = dice.roll_expression(str(spell.get("effect_dice")), seed=_seed_offset(seed, 50))
            effect_total = _int(effect_result.get("total"))
            primary_roll = primary_roll or effect_result
            notes.append(f"{spell.get('effect_dice')} = {effect_total}")

        if condition_name == "睡眠" and effect_total:
            pool = effect_total
            ordered = sorted(targets, key=lambda item: _actor_hp(item[1]))
            slept = 0
            for target_kind, target_actor, target_id in ordered:
                hp = _actor_hp(target_actor)
                if hp <= 0 or hp > pool:
                    continue
                pool -= hp
                slept += 1
                mark_entry(target_kind, target_actor, target_id)
                add_condition(target_kind, target_actor, target_id)
            notes.append(f"睡眠法术影响 {slept} 个目标")
        else:
            removed_conditions = [str(name) for name in (spell.get("remove_conditions") or [])]
            for target_kind, target_actor, target_id in targets:
                entry = mark_entry(target_kind, target_actor, target_id)
                target_id_text = target_id
                if spell.get("dispels_magic"):
                    removed = self._dispel_target(state, target_kind, target_actor)
                    entry["dispelled"] = removed
                    notes.append(f"解除 {target_id_text} 身上的 {len(removed)} 个专注法术")
                if removed_conditions:
                    removed_names: list[str] = []
                    for name in removed_conditions:
                        if _remove_condition_named(state, target_kind, target_actor, name):
                            removed_names.append(name)
                    entry["removed_conditions"] = removed_names
                formula = str(spell.get("ac_formula") or "")
                if formula:
                    dex_mod = ability_modifier(_actor_attributes(target_actor).get("DEX", 10))
                    match = re.search(r"(\d+)\s*\+\s*DEX", formula, re.IGNORECASE)
                    if match:
                        new_ac = int(match.group(1)) + dex_mod
                        before_ac = _actor_ac(target_actor)
                        if hasattr(target_actor, "ac"):
                            target_actor.ac = new_ac
                        entry.update({"ac_before": before_ac, "ac_after": new_ac})
                ac_bonus = _int(spell.get("ac_bonus"), 0)
                if ac_bonus:
                    bonuses = state.flags.setdefault("temp_ac_bonus", {})
                    if isinstance(bonuses, dict):
                        bonuses[target_id_text] = {
                            "value": ac_bonus, "expires_turn": turn_number + 1, "source": caster_id,
                        }
                    entry["ac_bonus"] = ac_bonus
                add_condition(target_kind, target_actor, target_id)
            if spell.get("concentration") and not added_conditions and targets:
                target_kind, target_actor, target_id = targets[0]
                _add_condition(
                    state, target_kind, target_actor, spell_name,
                    duration=_int(spell.get("duration_turns") or 10, 10),
                    concentration=True, source=caster_id,
                )
                added_conditions.append({
                    "target_id": target_id, "condition": spell_name,
                    "duration_turns": _int(spell.get("duration_turns") or 10, 10),
                    "requires_concentration": True,
                })
        effect_bits = []
        if added_conditions:
            effect_bits.append("附加状态 " + "、".join(sorted({c["condition"] for c in added_conditions})))
        if spell.get("dispels_magic"):
            effect_bits.append("解除魔法效果")
        if spell.get("teleport_feet"):
            effect_bits.append(f"传送 {spell.get('teleport_feet')} 尺")
        return {
            "targets": entries, "conditions": added_conditions, "notes": notes,
            "roll": primary_roll, "effect_total": effect_total,
            "description_extra": "；".join(effect_bits),
        }

    # ------------------------------------------------------------------
    # 6. transfer_item / 7. purchase_item / 8. use_item
    # ------------------------------------------------------------------

    def _lookup_item(self, state: SessionState, item_id: Any) -> dict[str, Any]:
        found = None
        try:
            found = get_item(str(item_id), _ruleset(state))
        except (ValueError, TypeError):
            found = None
        return found or get_item(str(item_id)) or {}

    def _build_item_data(
        self,
        state: SessionState,
        item_id: Any,
        *,
        item_name: Any = None,
        description: Any = None,
        quantity: Any = 1,
        item_type: Any = None,
        effects: Any = None,
        consumable: Any = None,
        charges: Any = None,
        equipped: bool = False,
    ) -> dict[str, Any]:
        item_id_text = str(item_id or "")
        catalog_item = self._lookup_item(state, item_id_text)
        resolved_id = str(catalog_item.get("id") or item_id_text)
        resolved_name = item_name or catalog_item.get("name_zh") or catalog_item.get("name") or resolved_id
        resolved_desc = description if description is not None else catalog_item.get("description", "")
        resolved_type = item_type or catalog_item.get("category") or catalog_item.get("item_type") or "misc"
        resolved_effects = effects if isinstance(effects, dict) else (effects or catalog_item.get("effects") or {})
        resolved_consumable = bool(consumable) if consumable is not None else bool(catalog_item.get("consumable", False))
        resolved_charges = charges if charges is not None else catalog_item.get("charges")
        return {
            "item_id": resolved_id,
            "name": str(resolved_name),
            "description": str(resolved_desc or ""),
            "quantity": max(1, _int(quantity, 1)),
            "item_type": str(resolved_type),
            "effects": dict(resolved_effects or {}),
            "consumable": resolved_consumable,
            "equipped": bool(equipped),
            "charges": _int(resolved_charges) if resolved_charges is not None else None,
        }

    def _deliver_item(self, state: SessionState, kind: str, actor: Any, data: dict[str, Any]) -> dict[str, Any]:
        items = _inventory(state, kind, actor)
        existing = _find_item(items, data.get("item_id"), data.get("name"))
        if existing is not None:
            new_quantity = max(0, _int(_item_get(existing, "quantity"), 1)) + max(1, _int(data.get("quantity"), 1))
            _item_set(existing, "quantity", new_quantity)
            for field in ("description", "effects", "consumable"):
                if data.get(field) not in (None, "", {}):
                    _item_set(existing, field, data.get(field))
            result = {
                "item_id": _item_id(existing) or data.get("item_id"),
                "name": _item_name(existing) or data.get("name"),
                "quantity": new_quantity,
            }
        else:
            if kind in {"player", "companion"}:
                items.append(InventoryItem.model_validate(data))
            else:
                items.append(dict(data))
            result = {
                "item_id": data.get("item_id"), "name": data.get("name"),
                "quantity": max(1, _int(data.get("quantity"), 1)),
            }
        _write_inventory(state, kind, actor, items)
        return result

    def _op_transfer_item(
        self,
        state: SessionState,
        op: AtomicOp,
        params: dict[str, Any],
        module: dict[str, Any],
        turn_number: int,
        seed: int | None,
    ) -> OpExecutionResult:
        from_ref = _param(params, "from_id", "from_actor_id", "from", default=op.actor_id or "player")
        to_ref = _param(params, "to_id", "to_actor_id", "to", default=op.target_id)
        item_ref = _param(params, "item_id", "item", "item_name", "name")
        if not to_ref:
            return _fail("transfer_item", "缺少接收者 to_id")
        if not item_ref:
            return _fail("transfer_item", "缺少物品 item_id/item_name")
        from_text = str(from_ref or "").strip().lower()
        if from_text in {"room", "ground", "地面", "房间", state.current_room_id.lower()}:
            dest_found = _get_entity(state, to_ref)
            if dest_found is None:
                return _fail("transfer_item", f"找不到接收者：{to_ref}")
            room_id = state.current_room_id or "room"
            room_items_map = state.flags.get("room_items")
            room_items = room_items_map.get(room_id, []) if isinstance(room_items_map, dict) else []
            found_room_item = _find_item(room_items, item_ref, item_ref)
            if found_room_item is None:
                return _fail("transfer_item", f"房间 {room_id} 中没有可拾取的物品：{item_ref}")
            available = max(1, _int(_item_get(found_room_item, "quantity"), 1))
            quantity = max(1, min(_int(_param(params, "quantity", default=1), 1), available))
            picked_data = dict(found_room_item) if isinstance(found_room_item, dict) else _as_dict(found_room_item)
            picked_data["quantity"] = quantity
            remaining = available - quantity
            if remaining <= 0:
                room_items[:] = [entry for entry in room_items if entry is not found_room_item]
            else:
                _item_set(found_room_item, "quantity", remaining)
            dest_kind, dest_actor = dest_found
            dest_id = _entity_key(dest_kind, dest_actor, state)
            self._deliver_item(state, dest_kind, dest_actor, picked_data)
            return OpExecutionResult(
                op="transfer_item", success=True,
                description=f"{dest_id} 从房间拾取了 {picked_data.get('name') or item_ref}×{quantity}",
                state_delta={
                    "from_id": room_id, "to_id": dest_id,
                    "item_id": picked_data.get("item_id") or str(item_ref),
                    "item_name": picked_data.get("name") or str(item_ref),
                    "quantity": quantity, "from_remaining": max(0, remaining),
                },
                public=True,
            )
        source_found = _get_entity(state, from_ref, default_player=True)
        if source_found is None:
            return _fail("transfer_item", f"找不到物品持有者：{from_ref}")
        source_kind, source = source_found
        source_id = _entity_key(source_kind, source, state)
        source_items = _inventory(state, source_kind, source)
        item = _find_item(source_items, item_ref, item_ref)
        if item is None:
            return _fail("transfer_item", f"{source_id} 没有物品：{item_ref}")
        available = max(1, _int(_item_get(item, "quantity"), 1))
        quantity = max(1, min(_int(_param(params, "quantity", default=1), 1), available))
        item_data = {
            "item_id": _item_id(item) or str(item_ref),
            "name": _param(params, "item_name", default=_item_name(item) or str(item_ref)),
            "description": _param(params, "description", default=_item_get(item, "description", "")),
            "quantity": quantity,
            "item_type": _item_get(item, "item_type", "misc"),
            "effects": _item_get(item, "effects", {}) or {},
            "consumable": bool(_item_get(item, "consumable", False)),
            "equipped": False,
            "charges": _item_get(item, "charges"),
        }
        destination_text = str(to_ref).strip()
        special = destination_text.lower() in {"hidden", "stash", "隐藏", "藏起来", "ground", "room", "地面", "房间"}
        destination_found = None
        if not special:
            destination_found = _get_entity(state, to_ref)
            if destination_found is None:
                return _fail("transfer_item", f"找不到接收者：{to_ref}")

        remaining = available - quantity
        if remaining <= 0:
            source_items = [entry for entry in source_items if entry is not item]
        else:
            _item_set(item, "quantity", remaining)
        _write_inventory(state, source_kind, source, source_items)

        if special:
            if destination_text.lower() in {"hidden", "stash", "隐藏", "藏起来"}:
                state.flags.setdefault("hidden_items", []).append(dict(item_data))
                destination_id = "hidden"
            else:
                room_id = state.current_room_id or "room"
                rooms = state.flags.setdefault("room_items", {})
                if not isinstance(rooms, dict):
                    rooms = {}
                    state.flags["room_items"] = rooms
                rooms.setdefault(room_id, []).append(dict(item_data))
                destination_id = room_id
        else:
            destination_kind, destination = destination_found
            destination_id = _entity_key(destination_kind, destination, state)
            delivered = self._deliver_item(state, destination_kind, destination, item_data)
            destination_id = delivered.get("item_id") and destination_id or destination_id
        return OpExecutionResult(
            op="transfer_item", success=True,
            description=f"{source_id} 将 {item_data['name']}×{quantity} 交给 {destination_text}",
            state_delta={
                "from_id": source_id, "to_id": destination_id,
                "item_id": item_data["item_id"], "item_name": item_data["name"],
                "quantity": quantity, "from_remaining": max(0, remaining),
            },
            public=True,
        )

    def _op_purchase_item(
        self,
        state: SessionState,
        op: AtomicOp,
        params: dict[str, Any],
        module: dict[str, Any],
        turn_number: int,
        seed: int | None,
    ) -> OpExecutionResult:
        buyer_ref = _param(params, "buyer_id", "actor_id", default=op.actor_id or "player")
        seller_ref = _param(params, "seller_id", "seller", default=op.target_id)
        found = _get_entity(state, buyer_ref, default_player=True)
        if found is None:
            return _fail("purchase_item", f"找不到买家：{buyer_ref}")
        buyer_kind, buyer = found
        if buyer_kind != "player":
            return _fail("purchase_item", "只有主角持有可用于购买的金币")
        item_ref = _param(params, "item_id", "item", "item_name", "name")
        if not item_ref:
            return _fail("purchase_item", "缺少物品 item_id/item_name")
        quantity = max(1, _int(_param(params, "quantity", default=1), 1))
        catalog_item = self._lookup_item(state, item_ref)
        price = _param(params, "price_gold", "price")
        if price is None:
            price = catalog_item.get("price_gold", 0)
        unit_price = bool(_param(params, "unit_price", default=False))
        price_gold = max(0, _int(price, 0))
        total_price = price_gold * quantity if unit_price else price_gold
        seller_found = _get_entity(state, seller_ref) if seller_ref else None
        if seller_ref and seller_found is None:
            return _fail("purchase_item", f"找不到卖家：{seller_ref}")
        gold_before = max(0, _int(getattr(buyer, "gold", 0)))
        if gold_before < total_price:
            return _fail(
                "purchase_item",
                f"金币不足：需要 {total_price}，当前 {gold_before}",
            )
        buyer.gold = gold_before - total_price
        item_data = self._build_item_data(
            state, item_ref,
            item_name=_param(params, "item_name", default=catalog_item.get("name_zh") or catalog_item.get("name")),
            description=_param(params, "description"),
            quantity=quantity,
            item_type=_param(params, "item_type"),
            effects=_param(params, "effects"),
            consumable=_param(params, "consumable"),
            charges=_param(params, "charges"),
            equipped=bool(_param(params, "equipped", default=False)),
        )
        delivered = self._deliver_item(state, "player", buyer, item_data)
        seller_id = _entity_key(seller_found[0], seller_found[1], state) if seller_found else str(seller_ref or "")
        return OpExecutionResult(
            op="purchase_item", success=True,
            description=f"{buyer.name or '主角'} 花费 {total_price} 金币购买 {item_data['name']}×{quantity}",
            state_delta={
                "buyer_id": _entity_key(buyer_kind, buyer, state),
                "seller_id": seller_id,
                "gold_before": gold_before, "gold_after": buyer.gold,
                "gold_delta": -total_price,
                "item_id": delivered.get("item_id"), "item_name": delivered.get("name"),
                "quantity": quantity, "total_quantity": delivered.get("quantity"),
            },
            public=True,
        )

    def _pick_effect(self, effects: dict[str, Any], *keys: str) -> Any:
        for key in keys:
            if key in effects and effects[key] not in (None, "", False):
                return effects[key]
        return None

    def _effect_amount(self, value: Any, seed: int | None = None) -> tuple[int, dict[str, Any] | None]:
        if isinstance(value, (int, float)):
            return int(value), None
        text = str(value or "").strip()
        if not text:
            return 0, None
        if re.search(r"[dD]\d", text):
            try:
                result = dice.roll_expression(text, seed=seed)
                return _int(result.get("total")), result
            except ValueError:
                return 0, None
        return _int(text), None

    def _op_use_item(
        self,
        state: SessionState,
        op: AtomicOp,
        params: dict[str, Any],
        module: dict[str, Any],
        turn_number: int,
        seed: int | None,
    ) -> OpExecutionResult:
        actor_ref = _param(params, "actor_id", default=op.actor_id or "player")
        found = _get_entity(state, actor_ref, default_player=True)
        if found is None:
            return _fail("use_item", f"找不到使用者：{actor_ref}")
        kind, actor = found
        actor_id = _entity_key(kind, actor, state)
        item_ref = _param(params, "item_id", "item", "item_name", "name")
        if not item_ref:
            return _fail("use_item", "缺少物品 item_id/item_name")
        items = _inventory(state, kind, actor)
        item = _find_item(items, item_ref, item_ref)
        if item is None:
            return _fail("use_item", f"{actor_id} 没有物品：{item_ref}")
        target_ref = _param(params, "target_id", default=op.target_id)
        if target_ref:
            target_found = _get_entity(state, target_ref)
            if target_found is None:
                return _fail("use_item", f"找不到使用目标：{target_ref}")
        else:
            target_found = (kind, actor)
        target_kind, target = target_found
        target_id = _entity_key(target_kind, target, state)
        catalog_item = self._lookup_item(state, _item_id(item) or str(item_ref))
        item_effects = dict(_item_get(item, "effects", {}) or {})
        if not item_effects:
            item_effects = dict(catalog_item.get("effects") or {})
        consumable = bool(_item_get(item, "consumable", False)) or bool(catalog_item.get("consumable", False))
        charges = _item_get(item, "charges", None)
        if charges is not None and _int(charges, 0) <= 0:
            return _fail("use_item", f"{_item_name(item)} 已无充能")
        rolls: list[dict[str, Any]] = []
        applied: list[str] = []
        state_delta: dict[str, Any] = {"actor_id": actor_id, "target_id": target_id,
                                       "item_id": _item_id(item), "item_name": _item_name(item)}
        heal_value = self._pick_effect(
            item_effects, "heal", "heal_hp", "healing", "healing_dice", "healing_pool", "hp"
        )
        if heal_value is not None:
            amount, roll = self._effect_amount(heal_value, seed)
            if amount < 0:
                state_delta.update(_apply_hp_damage(state, target_kind, target, -amount,
                                                    item_effects.get("damage_type"), module, params))
            else:
                state_delta.update(_apply_hp_heal(state, target_kind, target, amount))
            if roll:
                rolls.append(roll)
            applied.append("heal")
        damage_value = self._pick_effect(item_effects, "damage", "damage_hp", "damage_dice")
        if damage_value is not None:
            amount, roll = self._effect_amount(damage_value, _seed_offset(seed, 1))
            state_delta.update(_apply_hp_damage(state, target_kind, target, abs(amount),
                                                item_effects.get("damage_type", "fire"), module, params))
            if roll:
                rolls.append(roll)
            applied.append("damage")
        san_value = self._pick_effect(item_effects, "san")
        if san_value is None:
            san_loss = self._pick_effect(item_effects, "san_loss")
            if san_loss is not None:
                san_value = -abs(_int(self._effect_amount(san_loss, _seed_offset(seed, 2))[0]))
        if san_value is not None:
            amount, roll = self._effect_amount(san_value, _seed_offset(seed, 2))
            san_before = _actor_san(state, target_kind, target)
            if san_before is not None:
                max_san = getattr(target, "max_san", None)
                san_after = max(0, san_before + amount)
                if max_san is not None:
                    san_after = min(max(0, _int(max_san)), san_after)
                _set_actor_san(state, target_kind, target, san_after)
                state_delta.update({"san_before": san_before, "san_after": san_after, "san_delta": san_after - san_before})
            if roll:
                rolls.append(roll)
            applied.append("san")
        mp_value = self._pick_effect(item_effects, "mp")
        if mp_value is not None and hasattr(target, "mp"):
            amount, _ = self._effect_amount(mp_value, _seed_offset(seed, 3))
            before_mp = max(0, _int(getattr(target, "mp", 0)))
            max_mp = getattr(target, "max_mp", None)
            after_mp = max(0, before_mp + amount)
            if max_mp is not None:
                after_mp = min(max(0, _int(max_mp)), after_mp)
            target.mp = after_mp
            state_delta.update({"mp_before": before_mp, "mp_after": after_mp, "mp_delta": after_mp - before_mp})
            applied.append("mp")
        condition = item_effects.get("condition")
        if condition:
            duration = item_effects.get("condition_duration_turns", item_effects.get("duration_turns"))
            _add_condition(state, target_kind, target, str(condition), duration=duration)
            applied.append(f"condition:{condition}")
        remove_names = item_effects.get("remove_conditions") or item_effects.get("remove_condition")
        if isinstance(remove_names, str):
            remove_names = [remove_names]
        for name in remove_names or []:
            if _remove_condition_named(state, target_kind, target, str(name)):
                applied.append(f"remove:{name}")
        if "gold" in item_effects and target_kind == "player":
            amount, _ = self._effect_amount(item_effects.get("gold"), _seed_offset(seed, 4))
            target.gold = max(0, _int(getattr(target, "gold", 0)) + amount)
            applied.append("gold")

        quantity_remaining = _int(_item_get(item, "quantity"), 1)
        consumed = False
        charges_remaining = _int(charges) if charges is not None else None
        if charges_remaining is not None:
            consumed = True
            charges_remaining = max(0, charges_remaining - 1)
            _item_set(item, "charges", charges_remaining)
            if charges_remaining <= 0 and consumable:
                quantity_remaining = max(0, quantity_remaining - 1)
                if quantity_remaining <= 0:
                    items = [entry for entry in items if entry is not item]
                else:
                    _item_set(item, "quantity", quantity_remaining)
        elif consumable:
            consumed = True
            quantity_remaining = max(0, quantity_remaining - 1)
            if quantity_remaining <= 0:
                items = [entry for entry in items if entry is not item]
            else:
                _item_set(item, "quantity", quantity_remaining)
        _write_inventory(state, kind, actor, items)
        state_delta.update({
            "consumed": consumed, "quantity_remaining": quantity_remaining,
            "charges_remaining": charges_remaining, "effects_applied": applied,
        })
        if rolls:
            state_delta["effect_rolls"] = [{"dice_expr": r.get("dice_expr"), "total": r.get("total")} for r in rolls]
        description = f"{actor_id} 使用了 {_item_name(item) or item_ref}"
        if applied:
            description += "：" + ", ".join(applied)
        return OpExecutionResult(
            op="use_item", success=True, description=description,
            state_delta=_jsonable(state_delta), public=True,
            roll=_roll_model(rolls[0]) if rolls else None,
        )

    # ------------------------------------------------------------------
    # 9. move_entity / 10. unlock_door / 11. unlock_clue
    # ------------------------------------------------------------------

    _ZONE_ALLOWED = {"melee", "mid", "far", "贴身", "中距", "远距", "近战", "medium", "ranged"}

    def _op_move_entity(
        self,
        state: SessionState,
        op: AtomicOp,
        params: dict[str, Any],
        module: dict[str, Any],
        turn_number: int,
        seed: int | None,
    ) -> OpExecutionResult:
        entity_ref = _param(params, "entity_id", "actor_id", default=op.actor_id or "player")
        to_room = str(_param(params, "to_room_id", "room_id", "destination", "to", default=op.target_id) or "").strip()
        if not to_room:
            return _fail("move_entity", "缺少目标房间 to_room_id")
        found = _get_entity(state, entity_ref, default_player=True)
        if found is None:
            return _fail("move_entity", f"找不到实体：{entity_ref}")
        kind, actor = found
        entity_id = _entity_key(kind, actor, state)
        if _ruleset(state) == "dnd5e":
            move_conds = [_condition_name(c) for c in _conditions_list(state, kind, actor)]
            if _dnd_condition_flags(move_conds).get("speed_zero"):
                return _fail("move_entity", f"{entity_id} 处于定身/失能状态（移动速度为 0），无法移动")
        zone_raw = _param(params, "zone")
        zone = None
        if zone_raw is not None:
            if str(zone_raw).strip().lower() not in self._ZONE_ALLOWED:
                return _fail("move_entity", f"非法战斗区域：{zone_raw}")
            zone = normalize_zone(zone_raw)
        current_room = (
            state.current_room_id if kind == "player"
            else (str(getattr(actor, "room_id", "") or "") or state.current_room_id)
        )
        rooms = _module_rooms(module)
        dynamic_rooms = state.dynamic_rooms
        if not isinstance(dynamic_rooms, dict):
            dynamic_rooms = {}
            state.dynamic_rooms = dynamic_rooms
        current_module_spec = rooms.get(current_room) if current_room else None
        current_dynamic_spec = dynamic_rooms.get(current_room) if current_room else None
        dest_module_spec = rooms.get(to_room)
        dest_dynamic_spec = dynamic_rooms.get(to_room)

        # Explicit locked exits / links pointing at the destination always block.
        for source_spec in (current_module_spec, current_dynamic_spec):
            if not isinstance(source_spec, dict) or current_room == to_room:
                continue
            exit_rec = _find_exit(source_spec, to_room)
            if exit_rec is not None and bool(exit_rec.get("locked")):
                if not _door_unlocked(state, current_room, to_room):
                    return _fail("move_entity", f"{current_room} 通往 {to_room} 的门上锁了")
        if current_room and current_room != to_room and _dynamic_link_locked(state, current_room, to_room):
            return _fail("move_entity", f"{current_room} 通往 {to_room} 的门上锁了")

        created_dynamic = False
        public_rooms = public_module_room_ids(rooms) if rooms else set()
        current_is_open_public = (
            current_room not in rooms or current_room in public_rooms
        )
        dest_is_open_public = to_room in public_rooms
        if dest_module_spec is not None:
            # Destination is an authored module room: preserve strict module rules,
            # but allow one-step travel between open public venues or from an
            # open-world/dynamic external room into a public venue.
            if current_module_spec is not None:
                if current_room and current_room != to_room:
                    exit_rec = _find_exit(current_module_spec, to_room)
                    if exit_rec is None:
                        if current_is_open_public and dest_is_open_public:
                            if _module_room_trapped(state, current_module_spec, current_room):
                                return _fail("move_entity", f"{current_room} 处于封闭状态，无法前往 {to_room}")
                        else:
                            return _fail("move_entity", f"{current_room} 与 {to_room} 不连通")
            elif current_dynamic_spec is not None:
                if current_room and current_room != to_room:
                    if not _room_connection_known(
                        state, current_room, to_room,
                        source_spec=current_dynamic_spec, dest_spec=dest_module_spec,
                    ) and not (current_is_open_public and dest_is_open_public):
                        return _fail("move_entity", f"{current_room} 与 {to_room} 不连通")
            elif current_room and current_room != to_room:
                if not (current_is_open_public and dest_is_open_public):
                    return _fail("move_entity", f"当前房间不存在：{current_room}")
        else:
            # Destination is a dynamic / open-world room.
            if current_module_spec is not None:
                if dest_dynamic_spec is not None and current_room and current_room != to_room:
                    linked = _room_connection_known(
                        state, current_room, to_room,
                        source_spec=current_module_spec, dest_spec=dest_dynamic_spec,
                    )
                    if not linked and _module_room_trapped(state, current_module_spec, current_room):
                        return _fail("move_entity", f"{current_room} 处于封闭状态，无法前往 {to_room}")
            elif current_dynamic_spec is not None:
                if dest_dynamic_spec is not None and current_room != to_room:
                    if not _room_connection_known(
                        state, current_room, to_room,
                        source_spec=current_dynamic_spec, dest_spec=dest_dynamic_spec,
                    ):
                        return _fail("move_entity", f"{current_room} 与 {to_room} 不连通")
            elif current_room and current_room != to_room:
                if rooms:
                    return _fail("move_entity", f"当前房间不存在：{current_room}")
                # Module-less open world: permissive movement.

        if dest_module_spec is None and dest_dynamic_spec is None and to_room != current_room:
            room_name = str(
                _param(params, "room_name", "to_room_name", default="") or ""
            ).strip() or to_room
            room_description = _param(params, "description", "room_description")
            if room_description in (None, ""):
                room_description = f"{room_name}（新探索地点）"
            else:
                room_description = str(room_description)
            backlink_exits: list[dict[str, Any]] = []
            connected_rooms: list[str] = []
            if current_room:
                backlink_exits.append({
                    "to_room_id": current_room,
                    "name": current_room,
                    "locked": False,
                })
                connected_rooms.append(current_room)
            dynamic_rooms[to_room] = {
                "room_id": to_room,
                "name": room_name,
                "description": room_description,
                "exits": backlink_exits,
                "connected_rooms": connected_rooms,
                "dynamic": True,
                "is_dynamic": True,
                "registered_turn": turn_number,
            }
            created_dynamic = True
            if current_room:
                links = state.flags.get("dynamic_room_links")
                if not isinstance(links, dict):
                    links = {}
                    state.flags["dynamic_room_links"] = links
                source_links = links.get(current_room)
                if isinstance(source_links, dict):
                    converted: list[Any] = []
                    for key, value in source_links.items():
                        if isinstance(value, dict):
                            item = dict(value)
                            item.setdefault("to_room_id", key)
                            converted.append(item)
                        else:
                            converted.append({"to_room_id": key})
                    source_links = converted
                elif isinstance(source_links, (tuple, set)):
                    source_links = list(source_links)
                elif not isinstance(source_links, list):
                    source_links = []
                links[current_room] = source_links
                if not any(_link_target(entry) == to_room for entry in source_links):
                    source_links.append({
                        "to_room_id": to_room,
                        "name": room_name,
                        "locked": False,
                    })

        if kind == "player":
            state.current_room_id = to_room
        else:
            actor.room_id = to_room
        if zone is not None:
            actor.zone = zone
        state.zone_map[entity_id] = str(getattr(actor, "zone", zone or "mid") or "mid")
        state_delta: dict[str, Any] = {
            "entity_id": entity_id,
            "from_room": current_room,
            "to_room": to_room,
            "zone": str(getattr(actor, "zone", zone or "mid") or "mid"),
        }
        if created_dynamic:
            state_delta["dynamic_room_created"] = True
        return OpExecutionResult(
            op="move_entity", success=True,
            description=f"{entity_id} 从 {current_room or '未知'} 移动到 {to_room}" + (f"（{zone}）" if zone else ""),
            state_delta=state_delta,
            public=True,
        )

    def _party_item(
        self,
        state: SessionState,
        item_ref: Any,
        *,
        actor_id: str | None = None,
    ) -> tuple[str, Any, Any] | None:
        # Never auto-pull private companion inventory when the player acts;
        # only check the acting character's own inventory.
        actor_ref = str(actor_id or "player").strip()
        found = _get_entity(state, actor_ref, default_player=True)
        if found is None:
            return None
        kind, actor = found
        item = _find_item(_inventory(state, kind, actor), item_ref, item_ref)
        if item is not None:
            return kind, actor, item
        return None

    def _op_unlock_door(
        self,
        state: SessionState,
        op: AtomicOp,
        params: dict[str, Any],
        module: dict[str, Any],
        turn_number: int,
        seed: int | None,
    ) -> OpExecutionResult:
        room_a = str(_param(params, "room_a", "door_a", "from_room_id", default="") or "").strip()
        room_b = str(_param(params, "room_b", "door_b", "to_room_id", default="") or "").strip()
        door_id = str(_param(params, "door_id", default="") or "")
        if (not room_a or not room_b) and door_id:
            parts = [part.strip() for part in re.split(r"[|:]|->", door_id) if part.strip()]
            if len(parts) >= 2:
                room_a, room_b = parts[0], parts[1]
        if not room_a or not room_b or room_a == room_b:
            return _fail("unlock_door", "需要两个不同的房间 room_a / room_b")
        method_raw = str(_param(params, "method", default="key")).strip().lower()
        method_map = {"key": "key", "钥匙": "key", "lockpick": "lockpick", "撬锁": "lockpick",
                      "picks": "lockpick", "force": "force", "暴力": "force", "破门": "force", "力量": "force"}
        method = method_map.get(method_raw)
        if method is None:
            return _fail("unlock_door", f"非法开锁方式：{method_raw}")
        if _door_unlocked(state, room_a, room_b):
            return OpExecutionResult(
                op="unlock_door", success=True, description=f"{room_a} 与 {room_b} 之间的门已经打开",
                state_delta={"room_a": room_a, "room_b": room_b, "already_unlocked": True}, public=True,
            )
        rooms = _module_rooms(module)
        exit_rec = None
        if rooms:
            if room_a in rooms:
                exit_rec = _find_exit(rooms[room_a], room_b)
            if exit_rec is None and room_b in rooms:
                exit_rec = _find_exit(rooms[room_b], room_a)
            if exit_rec is None:
                return _fail("unlock_door", f"门不存在或不连通：{room_a} / {room_b}")
            if not bool(exit_rec.get("locked")):
                _mark_door_unlocked(state, room_a, room_b)
                return OpExecutionResult(
                    op="unlock_door", success=True, description=f"{room_a} 与 {room_b} 之间的门本就未上锁",
                    state_delta={"room_a": room_a, "room_b": room_b, "already_unlocked": True}, public=True,
                )
        if method == "key":
            key_item = _param(params, "key_item_id", "key_item", "key")
            if not key_item:
                return _fail("unlock_door", "使用钥匙开锁需要 key_item_id")
            expected_key = (exit_rec or {}).get("lock_key_item_id")
            if expected_key and str(expected_key).lower() != str(key_item).lower():
                return _fail("unlock_door", f"这把钥匙打不开这扇门（需要 {expected_key}）")
            unlock_actor = _param(params, "actor_id", default=op.actor_id or "player")
            if self._party_item(state, key_item, actor_id=str(unlock_actor or "player")) is None:
                return _fail("unlock_door", f"{unlock_actor or 'player'} 没有钥匙：{key_item}")
        else:
            explicit_success = _param(params, "success", "roll_success")
            if explicit_success is False:
                return _fail("unlock_door", "撬锁/破门失败")
        _mark_door_unlocked(state, room_a, room_b)
        return OpExecutionResult(
            op="unlock_door", success=True,
            description=f"以 {method} 方式打开了 {room_a} 与 {room_b} 之间的门",
            state_delta={
                "room_a": room_a, "room_b": room_b, "method": method,
                "key_item_id": _param(params, "key_item_id", "key_item", "key"),
            },
            public=True,
        )

    def _op_unlock_clue(
        self,
        state: SessionState,
        op: AtomicOp,
        params: dict[str, Any],
        module: dict[str, Any],
        turn_number: int,
        seed: int | None,
    ) -> OpExecutionResult:
        clue_id = str(_param(params, "clue_id", "clue", default=op.target_id) or "").strip()
        if not clue_id:
            return _fail("unlock_clue", "缺少 clue_id")
        clues = _module_clues(module)
        clue_spec = clues.get(clue_id, {})
        if clues and not clue_spec:
            return _fail("unlock_clue", f"模组中不存在线索：{clue_id}")
        existing: set[str] = set()
        for entry in state.discovered_clues or []:
            if isinstance(entry, str):
                existing.add(entry)
            elif isinstance(entry, dict):
                existing.add(str(entry.get("clue_id") or entry.get("id") or ""))
        if clue_id in existing:
            return OpExecutionResult(
                op="unlock_clue", success=True, description=f"线索 {clue_id} 已解锁",
                state_delta={"clue_id": clue_id, "already_unlocked": True}, public=True,
            )
        state.discovered_clues.append(clue_id)
        state.flags.setdefault("clue_unlocked", {})[clue_id] = turn_number
        discovered_by = str(_param(params, "discovered_by", "actor_id", default=op.actor_id or "player"))
        method = str(_param(params, "method", default="investigation") or "investigation")
        return OpExecutionResult(
            op="unlock_clue", success=True,
            description=f"解锁线索：{clue_spec.get('title', clue_id)}",
            state_delta={
                "clue_id": clue_id, "title": clue_spec.get("title", clue_id),
                "tier": clue_spec.get("tier", ""), "is_core": clue_spec.get("is_core", False),
                "discovered_by": discovered_by, "method": method,
            },
            public=True,
        )

    # ------------------------------------------------------------------
    # 12. update_entity_status / 13. adjust_npc_relation / 14. advance_clock
    # ------------------------------------------------------------------

    _STATUS_ALIASES = {"alive": "alive", "存活": "alive", "unconscious": "unconscious", "昏迷": "unconscious",
                       "dead": "dead", "死亡": "dead", "fled": "fled", "逃跑": "fled",
                       "incapacitated": "incapacitated", "失能": "incapacitated"}

    def _op_update_entity_status(
        self,
        state: SessionState,
        op: AtomicOp,
        params: dict[str, Any],
        module: dict[str, Any],
        turn_number: int,
        seed: int | None,
    ) -> OpExecutionResult:
        entity_ref = _param(params, "entity_id", "target_id", default=op.target_id or op.actor_id or "player")
        found = _get_entity(state, entity_ref, default_player=True)
        if found is None:
            return _fail("update_entity_status", f"找不到实体：{entity_ref}")
        kind, actor = found
        entity_id = _entity_key(kind, actor, state)
        status_raw = str(_param(params, "status", "new_status", default="")).strip().lower()
        status = self._STATUS_ALIASES.get(status_raw)
        if status is None:
            return _fail("update_entity_status", f"非法状态：{status_raw}")
        before = str(getattr(actor, "status", "alive") or "alive")
        actor.status = status
        hp_after = getattr(actor, "hp", None)
        if status == "dead" and hasattr(actor, "hp"):
            actor.hp = 0
            hp_after = 0
        return OpExecutionResult(
            op="update_entity_status", success=True,
            description=f"{entity_id} 状态：{before} → {status}",
            state_delta={"entity_id": entity_id, "status_before": before, "status": status, "hp": hp_after},
            public=True,
        )

    _ATTITUDES = {"friendly": "friendly", "友好": "friendly", "neutral": "neutral", "中立": "neutral",
                  "suspicious": "suspicious", "怀疑": "suspicious", "hostile": "hostile", "敌对": "hostile"}

    def _op_adjust_npc_relation(
        self,
        state: SessionState,
        op: AtomicOp,
        params: dict[str, Any],
        module: dict[str, Any],
        turn_number: int,
        seed: int | None,
    ) -> OpExecutionResult:
        npc_ref = _param(params, "npc_id", "actor_id", default=op.target_id or op.actor_id)
        found = _get_entity(state, npc_ref)
        if found is None or found[0] != "npc":
            return _fail("adjust_npc_relation", f"找不到 NPC：{npc_ref}")
        _, npc = found
        npc_id = _entity_key("npc", npc, state)
        trust_before = max(0, _int(getattr(npc, "trust", 50), 50))
        trust_delta = _int(_param(params, "trust_delta", "delta", default=0))
        trust_after = max(0, min(100, trust_before + trust_delta))
        npc.trust = trust_after
        attitude_raw = _param(params, "attitude")
        attitude_before = str(getattr(npc, "attitude", "neutral") or "neutral")
        attitude_after = attitude_before
        if attitude_raw:
            attitude_after = self._ATTITUDES.get(str(attitude_raw).strip().lower())
            if attitude_after is None:
                return _fail("adjust_npc_relation", f"非法态度：{attitude_raw}")
            npc.attitude = attitude_after
        share_fact_id = _param(params, "share_fact_id", "fact_id")
        told: dict[str, Any] | None = None
        if share_fact_id:
            speaker = str(_param(params, "actor_id", default=op.actor_id or "player"))
            told = {
                "speaker": speaker, "listener": npc_id,
                "from": speaker, "to": npc_id,
                "fact": str(share_fact_id), "turn": turn_number,
            }
            state.flags.setdefault("told_facts", []).append(told)
            known = state.flags.setdefault("npc_known_facts", {})
            if isinstance(known, dict):
                known.setdefault(npc_id, [])
                if share_fact_id not in known[npc_id]:
                    known[npc_id].append(str(share_fact_id))
        return OpExecutionResult(
            op="adjust_npc_relation", success=True,
            description=f"{npc_id} 信任 {trust_before} → {trust_after}，态度 {attitude_after}",
            state_delta={
                "npc_id": npc_id, "trust_before": trust_before, "trust_after": trust_after,
                "trust_delta": trust_after - trust_before,
                "attitude_before": attitude_before, "attitude": attitude_after,
                "share_fact_id": share_fact_id, "told": told,
            },
            public=True,
        )

    def _op_advance_clock(
        self,
        state: SessionState,
        op: AtomicOp,
        params: dict[str, Any],
        module: dict[str, Any],
        turn_number: int,
        seed: int | None,
    ) -> OpExecutionResult:
        minutes = _int(_param(params, "minutes", "minutes_elapsed", default=0))
        if minutes < 0:
            return _fail("advance_clock", "minutes 不能为负数")
        clock_id = _param(params, "clock_id", "clock")
        clock = None
        if clock_id is not None and str(clock_id).strip():
            clock_id_text = str(clock_id).strip()
            clock = state.clocks.get(clock_id_text)
            if clock is None:
                for entry in state.clocks.values():
                    if entry.clock_id == clock_id_text:
                        clock = entry
                        break
            if clock is None:
                return _fail("advance_clock", f"找不到时钟：{clock_id_text}")
        before_minutes = max(0, _int(state.in_game_minutes, 1380))
        state.in_game_minutes = before_minutes + minutes
        state_delta: dict[str, Any] = {
            "minutes_advanced": minutes, "in_game_minutes": state.in_game_minutes,
            "minutes_before": before_minutes,
        }
        clock_visibility = "public"
        if clock is not None:
            tick_delta = _int(_param(params, "clock_ticks", "ticks", default=1), 1)
            before_ticks = max(0, _int(clock.ticks))
            after_ticks = max(0, min(max(0, _int(clock.max_ticks, 6)), before_ticks + tick_delta))
            clock.ticks = after_ticks
            full = after_ticks >= max(1, _int(clock.max_ticks, 6))
            if full:
                state.flags.setdefault("clock_full", {})[clock.clock_id or str(clock_id)] = True
            clock_visibility = str(getattr(clock, "visibility", "") or "public").lower()
            if clock_visibility == "public":
                state_delta.update({
                    "clock_id": clock.clock_id or str(clock_id), "clock_title": clock.title,
                    "ticks_before": before_ticks, "ticks_after": after_ticks,
                    "max_ticks": _int(clock.max_ticks, 6), "clock_full": full,
                })
            else:
                # Hidden/foggy clocks keep advancing internally without leaking
                # their name or numeric progress through public deltas.
                state_delta["clock_visibility"] = clock_visibility
        description = f"时间推进 {minutes} 分钟"
        if clock is not None:
            if clock_visibility == "public":
                description += f"，时钟 {clock.title} 推进"
            elif clock_visibility == "foggy":
                description += "，四周的气氛隐隐有些异样"
        return OpExecutionResult(
            op="advance_clock", success=True,
            description=description,
            state_delta=state_delta, public=True,
        )

    # ------------------------------------------------------------------
    # 15. set_flag / 16. interact_object
    # ------------------------------------------------------------------

    def _op_set_flag(
        self,
        state: SessionState,
        op: AtomicOp,
        params: dict[str, Any],
        module: dict[str, Any],
        turn_number: int,
        seed: int | None,
    ) -> OpExecutionResult:
        key = str(_param(params, "key", "flag", "flag_key", "name", default=op.target_id) or "").strip()
        if not key:
            return _fail("set_flag", "缺少标记键名 key")
        value = params["value"] if "value" in params else True
        previous = state.flags.get(key)
        state.flags[key] = _jsonable(value)
        public = bool(_param(params, "public", default=True))
        return OpExecutionResult(
            op="set_flag",
            success=True,
            description=f"世界标记 {key} 设为 {value}",
            state_delta={"key": key, "value": _jsonable(value), "previous": _jsonable(previous)},
            public=public,
        )

    def _op_interact_object(
        self,
        state: SessionState,
        op: AtomicOp,
        params: dict[str, Any],
        module: dict[str, Any],
        turn_number: int,
        seed: int | None,
    ) -> OpExecutionResult:
        actor_ref = _param(params, "actor_id", default=op.actor_id or "player")
        found = _get_entity(state, actor_ref, default_player=True)
        if found is None:
            return _fail("interact_object", f"找不到行动者：{actor_ref}")
        kind, actor = found
        actor_id = _entity_key(kind, actor, state)
        object_id = str(_param(params, "object_id", "object", "id", default=op.target_id) or "").strip()
        if not object_id:
            return _fail("interact_object", "缺少物件 object_id")
        room_id = str(_param(params, "room_id", default=state.current_room_id) or state.current_room_id or "").strip()
        action = str(_param(params, "action", default="interact") or "interact").strip().lower()
        pickup = bool(_param(params, "pickup", default=action in {"pickup", "take", "拾取", "拿取"}))
        unlock = bool(_param(params, "unlock", default=action in {"unlock", "open", "解锁", "打开"}))

        rooms = _module_rooms(module)
        obj_spec: dict[str, Any] | None = None
        if rooms and room_id in rooms:
            for candidate in rooms[room_id].get("objects", []) or []:
                cand = candidate if isinstance(candidate, dict) else _as_dict(candidate)
                if str(cand.get("object_id") or cand.get("id") or "") == object_id or str(cand.get("name") or "") == object_id:
                    obj_spec = cand
                    object_id = str(cand.get("object_id") or cand.get("id") or object_id)
                    break
        room_bucket = state.room_objects.setdefault(room_id, {})
        obj_state = room_bucket.get(object_id)
        if not isinstance(obj_state, dict):
            if rooms and room_id in rooms and obj_spec is None:
                return _fail("interact_object", f"房间 {room_id} 中找不到物件：{object_id}")
            obj_state = {}
            room_bucket[object_id] = obj_state

        if obj_spec is not None:
            obj_state.setdefault("name", obj_spec.get("name") or object_id)
            obj_state.setdefault("description", obj_spec.get("description") or "")
            obj_state.setdefault("locked", bool(obj_spec.get("locked", False)))
            if obj_spec.get("tags"):
                obj_state.setdefault("tags", list(obj_spec.get("tags") or []))
            grants_item = obj_spec.get("grants_item") or obj_spec.get("yields_item")
            if isinstance(grants_item, dict) and (
                grants_item.get("item_id") or grants_item.get("name")
            ):
                obj_state.setdefault("yields_item", dict(grants_item))
                obj_state.setdefault("grants_item", dict(grants_item))
            if obj_spec.get("grants_gold") is not None:
                obj_state.setdefault(
                    "grants_gold", max(0, _int(obj_spec.get("grants_gold"), 0))
                )

        if unlock:
            obj_state["locked"] = False
        obj_state["interacted"] = True
        obj_state["last_turn"] = turn_number
        obj_state["last_actor"] = actor_id

        tags = [str(t).lower() for t in (obj_state.get("tags") or [])]
        grants_item = (
            obj_state.get("grants_item")
            or obj_state.get("yields_item")
            or (obj_spec.get("grants_item") if obj_spec else None)
            or (obj_spec.get("yields_item") if obj_spec else None)
        )
        if not isinstance(grants_item, dict) or not (
            grants_item.get("item_id") or grants_item.get("name")
        ):
            grants_item = None
        grants_gold = max(
            0,
            _int(
                obj_state.get("grants_gold")
                if obj_state.get("grants_gold") is not None
                else (obj_spec.get("grants_gold") if obj_spec else 0),
                0,
            ),
        )
        delivered: dict[str, Any] | None = None
        gold_granted = 0
        has_grant = grants_item is not None or grants_gold > 0
        should_pickup = pickup or (
            has_grant and action not in {"inspect", "examine", "查看"}
        )
        already_claimed = bool(obj_state.get("picked_up"))
        if should_pickup:
            if obj_state.get("locked"):
                return _fail("interact_object", f"物件 {obj_state.get('name') or object_id} 已上锁，无法拾取")
            if not already_claimed:
                if grants_item is not None:
                    item_data = self._build_item_data(
                        state,
                        grants_item.get("item_id") or object_id,
                        item_name=grants_item.get("name"),
                        description=grants_item.get("description"),
                        quantity=grants_item.get("quantity", 1),
                        item_type=grants_item.get("item_type"),
                        effects=grants_item.get("effects"),
                        consumable=grants_item.get("consumable"),
                        charges=grants_item.get("charges"),
                    )
                    delivered = self._deliver_item(state, kind, actor, item_data)
                    obj_state["picked_up"] = True
                if grants_gold > 0 and (kind == "player" or hasattr(actor, "gold")):
                    gold_before = max(0, _int(getattr(actor, "gold", 0), 0))
                    new_gold = gold_before + grants_gold
                    actor.gold = new_gold
                    gold_granted = grants_gold
                    obj_state["gold_claimed"] = grants_gold
                    obj_state["picked_up"] = True
                if delivered is None and gold_granted == 0 and grants_item is None and (pickup or "takeable" in tags):
                    item_data = self._build_item_data(
                        state,
                        object_id,
                        item_name=obj_state.get("name") or object_id,
                        description=obj_state.get("description") or "",
                        quantity=1,
                    )
                    delivered = self._deliver_item(state, kind, actor, item_data)
                    obj_state["picked_up"] = True

        obj_name = str(obj_state.get("name") or object_id)
        desc = f"{actor_id} 交互了 {obj_name}"
        if delivered:
            desc += f"，获得物品 {delivered.get('name') or delivered.get('item_id')}"
        currency = "美元" if _ruleset(state) == "coc7e" else "金币"
        if gold_granted:
            desc += f"，获得 {gold_granted} {currency}"
        if should_pickup and already_claimed:
            desc += "（已领取过，不重复发放）"
        elif unlock:
            desc += "（已解锁）"
        return OpExecutionResult(
            op="interact_object",
            success=True,
            description=desc,
            state_delta=_jsonable({
                "actor_id": actor_id,
                "room_id": room_id,
                "object_id": object_id,
                "object_name": obj_name,
                "interacted": True,
                "locked": bool(obj_state.get("locked", False)),
                "picked_up": bool(obj_state.get("picked_up", False)),
                "item_delivered": delivered,
                "gold_granted": gold_granted,
                "gold_after": max(0, _int(getattr(actor, "gold", 0), 0))
                if hasattr(actor, "gold")
                else None,
            }),
            public=True,
        )

    # ------------------------------------------------------------------
    # 17. grant_item
    # ------------------------------------------------------------------

    def _op_grant_item(
        self,
        state: SessionState,
        op: AtomicOp,
        params: dict[str, Any],
        module: dict[str, Any],
        turn_number: int,
        seed: int | None,
    ) -> OpExecutionResult:
        to_ref = _param(params, "to_id", "target_id", "entity_id")
        if to_ref is None or not str(to_ref).strip():
            to_ref = op.target_id or op.actor_id or "player"
        found = _get_entity(state, to_ref, default_player=True)
        if found is None:
            return _fail("grant_item", f"找不到接收者：{to_ref}")
        kind, actor = found
        recipient_id = _entity_key(kind, actor, state)

        raw_id = _param(params, "item_id", "id")
        if raw_id is not None and not str(raw_id).strip():
            raw_id = None
        raw_name = _param(params, "name", "item_name")
        if raw_name is not None and not str(raw_name).strip():
            raw_name = None
        if raw_id is None and raw_name is None:
            return _fail("grant_item", "缺少物品名称 name 或 item_id")
        item_id_text = (
            str(raw_id).strip() if raw_id is not None
            else _slugify_identifier(raw_name, prefix="item")
        )
        catalog: dict[str, Any] = {}
        try:
            catalog = self._lookup_item(state, item_id_text) or {}
        except Exception:
            catalog = {}
        if not catalog and raw_name is not None:
            try:
                catalog = self._lookup_item(state, raw_name) or {}
            except Exception:
                catalog = {}

        if raw_name is not None:
            resolved_name = str(raw_name)
        else:
            resolved_name = str(catalog.get("name_zh") or catalog.get("name") or item_id_text)
        raw_desc = _param(params, "description", "desc")
        if raw_desc is not None:
            resolved_desc = str(raw_desc)
        else:
            resolved_desc = str(catalog.get("description") or "")
        raw_type = _param(params, "item_type", "type")
        type_explicit = raw_type is not None and bool(str(raw_type).strip())
        if type_explicit:
            resolved_type = str(raw_type).strip()
        else:
            resolved_type = str(catalog.get("category") or catalog.get("item_type") or "misc")
        raw_effects = _param(params, "effects")
        if raw_effects is None:
            effects_val = _jsonable(catalog.get("effects") or {})
        elif isinstance(raw_effects, dict):
            effects_val = _jsonable(raw_effects)
        else:
            effects_val = {"raw": _jsonable(raw_effects)}
        if not isinstance(effects_val, dict):
            effects_val = {}
        raw_consumable = _param(params, "consumable")
        if raw_consumable is None:
            consumable_val = _to_bool(catalog.get("consumable", False))
        else:
            consumable_val = _to_bool(raw_consumable)
        raw_charges = _param(params, "charges")
        charges_explicit = raw_charges is not None and raw_charges != ""
        if not charges_explicit:
            catalog_charges = catalog.get("charges")
            charges_val = _int(catalog_charges) if catalog_charges is not None else None
        else:
            charges_val = _int(raw_charges)
        raw_equipped = _param(params, "equipped")
        equipped_explicit = raw_equipped is not None
        equipped_val = _to_bool(raw_equipped, default=False) if equipped_explicit else False
        quantity = max(1, _int(_param(params, "quantity", default=1), 1))

        consume_id = _param(params, "consume_item_id", "replace_item_id")
        consume_name = _param(params, "consume_item_name", "replace_item_name")
        if consume_id is not None and not str(consume_id).strip():
            consume_id = None
        if consume_name is not None and not str(consume_name).strip():
            consume_name = None
        consumed: dict[str, Any] | None = None
        if consume_id is not None or consume_name is not None:
            consume_label = str(consume_id or consume_name or "")
            owner_ref = _param(params, "actor_id", default=op.actor_id or "player")
            owner_found = _get_entity(state, owner_ref, default_player=True)

            def _try_consume(candidate: tuple[str, Any] | None) -> tuple[dict[str, Any] | None, str | None]:
                if candidate is None:
                    return None, None
                c_kind, c_actor = candidate
                c_items = _inventory(state, c_kind, c_actor)
                c_item = _find_item(c_items, consume_id, consume_name)
                if c_item is None:
                    return None, "missing"
                available = _int(_item_get(c_item, "quantity", 1), 1)
                if available < 1:
                    return None, "insufficient"
                remaining = available - 1
                if remaining <= 0:
                    c_items = [entry for entry in c_items if entry is not c_item]
                else:
                    _item_set(c_item, "quantity", remaining)
                _write_inventory(state, c_kind, c_actor, c_items)
                return {
                    "item_id": _item_id(c_item) or consume_label,
                    "name": _item_name(c_item) or consume_label,
                    "from_id": _entity_key(c_kind, c_actor, state),
                    "remaining": max(0, remaining),
                }, None

            reason: str | None = None
            seen: set[tuple[str, str]] = set()
            for candidate in (owner_found, (kind, actor)):
                if candidate is None:
                    continue
                ident = (candidate[0], _entity_key(candidate[0], candidate[1], state))
                if ident in seen:
                    continue
                seen.add(ident)
                consumed, attempt_reason = _try_consume(candidate)
                if consumed is not None:
                    break
                if attempt_reason == "insufficient":
                    reason = "insufficient"
            if consumed is None:
                if reason == "insufficient":
                    return _fail("grant_item", f"物品数量不足，无法消耗：{consume_label}")
                return _fail("grant_item", f"无法消耗物品，持有者没有：{consume_label}")

        item_data = {
            "item_id": item_id_text,
            "name": resolved_name,
            "description": resolved_desc,
            "quantity": quantity,
            "item_type": resolved_type,
            "effects": effects_val,
            "consumable": consumable_val,
            "equipped": equipped_val,
            "charges": charges_val,
        }
        current_items = _inventory(state, kind, actor)
        existing = _find_item(current_items, item_data["item_id"], item_data["name"])
        if existing is not None:
            if type_explicit:
                _item_set(existing, "item_type", item_data["item_type"])
            if equipped_explicit:
                _item_set(existing, "equipped", item_data["equipped"])
            if charges_explicit and item_data.get("charges") is not None:
                _item_set(existing, "charges", item_data["charges"])
        delivered = self._deliver_item(state, kind, actor, item_data)
        final_id = str(delivered.get("item_id") or item_id_text)
        final_name = str(delivered.get("name") or resolved_name)
        total_quantity = max(1, _int(delivered.get("quantity"), quantity))
        final_items = _inventory(state, kind, actor)
        final_item = _find_item(final_items, final_id, final_name)
        if isinstance(final_item, InventoryItem):
            item_snapshot = final_item.model_dump(mode="json")
        elif isinstance(final_item, dict):
            item_snapshot = _jsonable(dict(final_item))
        else:
            item_snapshot = dict(item_data)
            item_snapshot["quantity"] = total_quantity
        state_delta: dict[str, Any] = {
            "item_id": final_id,
            "name": final_name,
            "quantity": quantity,
            "item": item_snapshot,
        }
        if consumed is not None:
            state_delta["consumed_item_id"] = consumed["item_id"]
        description = f"{recipient_id} 获得物品 {final_name}×{quantity}"
        if consumed is not None:
            description += f"（消耗了 {consumed['name']}）"
        return OpExecutionResult(
            op="grant_item",
            success=True,
            description=description,
            state_delta=_jsonable(state_delta),
            public=True,
        )

    # ------------------------------------------------------------------
    # 18. register_npc
    # ------------------------------------------------------------------

    def _op_register_npc(
        self,
        state: SessionState,
        op: AtomicOp,
        params: dict[str, Any],
        module: dict[str, Any],
        turn_number: int,
        seed: int | None,
    ) -> OpExecutionResult:
        raw_npc_id = _param(params, "npc_id", "id")
        if raw_npc_id is not None and not str(raw_npc_id).strip():
            raw_npc_id = None
        raw_name = _param(params, "name")
        if raw_name is not None and not str(raw_name).strip():
            raw_name = None
        npc_id = str(raw_npc_id).strip() if raw_npc_id is not None else ""
        name = str(raw_name).strip() if raw_name is not None else ""
        if not npc_id and not name:
            return _fail("register_npc", "缺少 npc_id 或 name")
        if not npc_id:
            npc_id = _slugify_identifier(name, prefix="npc")
        if not name:
            name = npc_id

        lookup_ids = {npc_id.lower(), name.lower()}
        existing_key: str | None = None
        existing: NPCState | None = None
        if npc_id in state.npcs:
            existing_key = npc_id
            existing = state.npcs[npc_id]
        else:
            for key, candidate in state.npcs.items():
                candidate_ids = {
                    str(key).strip().lower(),
                    str(candidate.npc_id or "").strip().lower(),
                    str(candidate.actor_id or "").strip().lower(),
                    str(candidate.name or "").strip().lower(),
                }
                candidate_ids.discard("")
                if lookup_ids & candidate_ids:
                    existing_key, existing = key, candidate
                    break
        if existing is not None and str(existing.status or "").strip().lower() in {"dead", "死亡"}:
            return _fail("register_npc", "已死亡的 NPC 不能被重新登记/复活")

        default_room = str(state.current_room_id or "")
        room_raw = _param(params, "room_id", "room")
        if room_raw is None:
            actor_ref = _param(params, "actor_id", default=op.actor_id or "player")
            actor_found = _get_entity(state, actor_ref, default_player=True)
            if actor_found is not None and actor_found[0] != "player":
                default_room = str(getattr(actor_found[1], "room_id", "") or default_room)

        was_existing = existing is not None
        if was_existing:
            npc = existing
            if not npc.npc_id:
                npc.npc_id = npc_id
            if not npc.name and name:
                npc.name = name
        else:
            npc = NPCState(
                npc_id=npc_id,
                name=name or npc_id,
                room_id=default_room,
                is_dynamic=True,
            )

        _MISS = object()
        if raw_name is not None:
            npc.name = name
        if npc_id and not npc.npc_id:
            npc.npc_id = npc_id
        if room_raw is not None:
            npc.room_id = str(room_raw).strip()
        elif not npc.room_id:
            npc.room_id = default_room
        role = _param(params, "role", default=_MISS)
        if role is not _MISS:
            npc.role = "" if role is None else str(role)
        description = _param(params, "description", "desc", default=_MISS)
        if description is not _MISS:
            npc.description = "" if description is None else str(description)
        status_raw = _param(params, "status", default=_MISS)
        if status_raw is not _MISS:
            status_text = str(status_raw or "").strip().lower()
            if status_text:
                npc.status = self._STATUS_ALIASES.get(status_text, status_text)
        attitude_raw = _param(params, "attitude", default=_MISS)
        if attitude_raw is not _MISS:
            attitude_text = str(attitude_raw or "").strip().lower()
            if attitude_text:
                npc.attitude = self._ATTITUDES.get(attitude_text, attitude_text)
        trust_raw = _param(params, "trust", default=_MISS)
        if trust_raw is not _MISS:
            npc.trust = max(0, min(100, _int(trust_raw, 50)))
        hp_raw = _param(params, "hp", "hit_points", default=_MISS)
        if hp_raw is not _MISS:
            npc.hp = max(0, _int(hp_raw, npc.hp))
        max_hp_raw = _param(params, "max_hp", "max_hit_points", default=_MISS)
        if max_hp_raw is not _MISS:
            npc.max_hp = max(0, _int(max_hp_raw, npc.max_hp))
        ac_raw = _param(params, "ac", "armor_class", default=_MISS)
        if ac_raw is not _MISS:
            npc.ac = _int(ac_raw, npc.ac)
        zone_raw = _param(params, "zone", default=_MISS)
        if zone_raw is not _MISS and str(zone_raw).strip():
            npc.zone = str(zone_raw).strip()
        skills_raw = _param(params, "skills", default=_MISS)
        if skills_raw is not _MISS:
            npc.skills = _normalize_skills(skills_raw)
        shop_raw = _param(params, "shop_items", default=_MISS)
        if shop_raw is not _MISS:
            npc.shop_items = _normalize_dict_list(shop_raw)
        weapons_raw = _param(params, "weapons", default=_MISS)
        if weapons_raw is not _MISS:
            npc.weapons = _normalize_dict_list(weapons_raw)
        attack_raw = _param(params, "attack_bonus", "to_hit", default=_MISS)
        if attack_raw is not _MISS:
            npc.attack_bonus = _int(attack_raw, 0) if attack_raw not in (None, "") else None
        damage_dice_raw = _param(params, "damage_dice", default=_MISS)
        if damage_dice_raw is not _MISS:
            npc.damage_dice = "" if damage_dice_raw is None else str(damage_dice_raw)
        damage_type_raw = _param(params, "damage_type", default=_MISS)
        if damage_type_raw is not _MISS:
            npc.damage_type = "" if damage_type_raw is None else str(damage_type_raw)
        armor_raw = _param(params, "armor", "natural_armor", default=_MISS)
        if armor_raw is not _MISS:
            npc.armor = _int(armor_raw, 0)
        for field_name in ("resistances", "vulnerabilities", "immunities"):
            raw_list = _param(params, field_name, default=_MISS)
            if raw_list is not _MISS:
                setattr(npc, field_name, _normalize_string_list(raw_list))

        npc_key = existing_key if was_existing and existing_key else npc_id
        state.npcs[npc_key] = npc

        if "inventory" in params and params.get("inventory") is not None:
            inv_raw = params.get("inventory")
            if isinstance(inv_raw, (str, dict)) or hasattr(inv_raw, "model_dump"):
                inv_entries = [inv_raw]
            elif isinstance(inv_raw, (list, tuple, set)):
                inv_entries = list(inv_raw)
            else:
                inv_entries = []
            normalized_inv: list[dict[str, Any]] = []
            for entry in inv_entries:
                if hasattr(entry, "model_dump"):
                    try:
                        entry = entry.model_dump(mode="json")
                    except TypeError:  # pragma: no cover - older pydantic signature
                        entry = entry.model_dump()
                if isinstance(entry, dict):
                    item = _jsonable(entry)
                    item.setdefault("item_id", item.get("id") or item.get("name") or "")
                    item.setdefault("name", item.get("name") or item.get("item_id") or "")
                    item.setdefault("quantity", 1)
                    normalized_inv.append(item)
                elif isinstance(entry, str) and entry.strip():
                    text = entry.strip()
                    normalized_inv.append({"item_id": text, "name": text, "quantity": 1})
            inv_store = state.flags.get("npc_inventories")
            if not isinstance(inv_store, dict):
                inv_store = {}
                state.flags["npc_inventories"] = inv_store
            inv_key = _entity_key("npc", npc, state) or npc_key
            inv_store[inv_key] = normalized_inv

        npc_dump = npc.model_dump(mode="json")
        state_delta = _jsonable({
            "npc_id": str(npc.npc_id or npc_key),
            "npc": npc_dump,
            "is_dynamic": bool(npc.is_dynamic),
            "room_id": npc.room_id,
            "name": npc.name,
            "status": npc.status,
            "shop_items": npc.shop_items,
        })
        verb = "更新" if was_existing else "登记"
        return OpExecutionResult(
            op="register_npc",
            success=True,
            description=f"{verb} NPC：{npc.name}（{npc.npc_id or npc_key}，位于 {npc.room_id or '未知'}）",
            state_delta=state_delta,
            public=True,
        )

    # ------------------------------------------------------------------
    # 19. add_memory
    # ------------------------------------------------------------------

    def _op_add_memory(
        self,
        state: SessionState,
        op: AtomicOp,
        params: dict[str, Any],
        module: dict[str, Any],
        turn_number: int,
        seed: int | None,
    ) -> OpExecutionResult:
        raw_content = _param(params, "content", "note", "text")
        content = str(raw_content).strip() if raw_content is not None else ""
        if not content:
            return _fail("add_memory", "缺少记忆内容 content/note/text")
        tags = _normalize_tags(_param(params, "tags", "tag"))
        seq = turn_number or state.turn_number
        notes = state.flags.get("memory_notes")
        if not isinstance(notes, list):
            notes = []
            state.flags["memory_notes"] = notes
        entry: dict[str, Any] | None = None
        for existing in notes:
            if not isinstance(existing, dict):
                continue
            existing_tags = _normalize_tags(existing.get("tags"))
            if str(existing.get("content") or "") == content and existing_tags == tags:
                entry = existing
                break
        if entry is None:
            entry = {"turn_seq": seq, "content": content, "tags": list(tags)}
            notes.append(entry)
            if len(notes) > 200:
                del notes[:-200]
        entry_seq = entry.get("turn_seq", seq)
        excerpt = content if len(content) <= 60 else content[:60] + "…"
        return OpExecutionResult(
            op="add_memory",
            success=True,
            description=f"已记录记忆：{excerpt}",
            state_delta=_jsonable({
                "memory_note": content,
                "memory_notes": [entry],
                "tags": list(tags),
                "turn_seq": entry_seq,
            }),
            public=True,
        )

    # ------------------------------------------------------------------
    # 20. switch_spotlight
    # ------------------------------------------------------------------

    def _op_switch_spotlight(
        self,
        state: SessionState,
        op: AtomicOp,
        params: dict[str, Any],
        module: dict[str, Any],
        turn_number: int,
        seed: int | None,
    ) -> OpExecutionResult:
        to = str(_param(params, "to", "target", default="") or "").strip().lower()
        if to not in {"companion", "player"}:
            return _fail(
                "switch_spotlight",
                "switch_spotlight 需要 params.to 为 'companion' 或 'player'。",
            )
        raw_mode = _param(params, "mode", default=None)
        mode = str(raw_mode or "scene_cut").strip().lower()
        if mode not in {"assist", "scene_cut", "yield"}:
            return _fail(
                "switch_spotlight",
                "switch_spotlight 的 mode 只能是 'assist' | 'scene_cut' | 'yield'。",
            )
        reason = str(_param(params, "reason", default="") or "").strip()[:300]
        if to == "companion":
            companion = state.companion
            if (
                not bool(getattr(state, "companion_enabled", True))
                or companion is None
                or str(companion.status or "alive") != "alive"
            ):
                return _fail(
                    "switch_spotlight",
                    "队友未启用、不存在或已死亡/昏迷，无法切换焦点给队友。",
                )
            same_room = str(state.current_room_id or "") == str(
                companion.room_id or ""
            )
            if mode == "assist" and not same_room:
                return _fail(
                    "switch_spotlight",
                    "位置问题：玩家与队友不在同一房间，无法跨房间补检定或协助；"
                    "若要切换镜头演队友在另一房间的支线，请改用 mode='scene_cut'。",
                )
        state.spotlight_actor = to
        state.active_turn_actor = to
        if to == "companion":
            state.turn_phase = (
                "combat_turn" if bool(getattr(state, "in_combat", False)) else "companion_turn"
            )
        else:
            state.turn_phase = "awaiting_player"
        state.player_spotlight_actions = 0
        state.companion_spotlight_actions = 0
        state.companion_consult_count = 0
        flags = dict(state.flags or {})
        flags["spotlight_mode"] = mode if to == "companion" else ""
        flags["spotlight_reason"] = reason if to == "companion" else ""
        state.flags = flags
        switched = {"to": to, "mode": mode, "reason": reason}
        target_label = "队友" if to == "companion" else "玩家"
        return OpExecutionResult(
            op="switch_spotlight",
            success=True,
            description=f"镜头切换给{target_label}（{mode}）",
            state_delta=_jsonable({"spotlight_switched": switched}),
            public=True,
        )

    def tick_conditions(self, state: SessionState, *, turn_number: int | None = None) -> list[dict[str, Any]]:
        """Decrement condition durations by 1 turn and remove expired conditions/AC bonuses."""

        return tick_conditions(state, turn_number=turn_number)

    def short_rest(self, state: SessionState, *, actor_id: str = "player", hit_dice: int = 1, seed: int | None = None) -> dict[str, Any]:
        found = _get_entity(state, actor_id, default_player=True)
        if found is None:
            return {"ok": False, "error": f"找不到角色：{actor_id}"}
        return short_rest(found[1], hit_dice=hit_dice, seed=seed)

    def long_rest(self, state: SessionState, *, actor_id: str = "player") -> dict[str, Any]:
        found = _get_entity(state, actor_id, default_player=True)
        if found is None:
            return {"ok": False, "error": f"找不到角色：{actor_id}"}
        return long_rest(found[1])


# ---------------------------------------------------------------------------
# Module-level helpers & convenience functions
# ---------------------------------------------------------------------------


def _find_exit(room: dict[str, Any], to_room: str) -> dict[str, Any] | None:
    for exit_rec in room.get("exits", []) or []:
        exit_rec = exit_rec if isinstance(exit_rec, dict) else _as_dict(exit_rec)
        if not isinstance(exit_rec, dict):
            continue
        destination = str(exit_rec.get("to_room_id") or exit_rec.get("to") or exit_rec.get("room_id") or "")
        if destination == to_room:
            return exit_rec
    return None


def _door_pair_matches(entry: Any, room_a: str, room_b: str) -> bool:
    if isinstance(entry, str):
        parts = {part.strip() for part in re.split(r"[|:]|->", entry) if part.strip()}
        return room_a in parts and room_b in parts
    if isinstance(entry, dict):
        values = {str(value) for value in entry.values() if isinstance(value, str)}
        pair = {str(entry.get("room_a", "")), str(entry.get("room_b", "")),
                str(entry.get("from", "")), str(entry.get("to", ""))} - {""}
        return (room_a in values and room_b in values) or (room_a in pair and room_b in pair)
    if isinstance(entry, (list, tuple, set)):
        values = {str(value) for value in entry}
        return room_a in values and room_b in values
    return False


def _door_unlocked(state: SessionState, room_a: str, room_b: str) -> bool:
    for entry in state.unlocked_doors or []:
        if _door_pair_matches(entry, room_a, room_b):
            return True
    extra = state.flags.get("unlocked_doors") if isinstance(state.flags, dict) else None
    if isinstance(extra, (list, tuple, set)):
        for entry in extra:
            if _door_pair_matches(entry, room_a, room_b):
                return True
    return False


def _mark_door_unlocked(state: SessionState, room_a: str, room_b: str) -> None:
    if not _door_unlocked(state, room_a, room_b):
        state.unlocked_doors.append(f"{room_a}|{room_b}")


def _link_target(entry: Any) -> str:
    if isinstance(entry, str):
        return entry.strip()
    if isinstance(entry, dict):
        for key in ("to_room_id", "to", "room_id", "target", "destination"):
            value = entry.get(key)
            if value is not None and str(value).strip():
                return str(value).strip()
        return ""
    if hasattr(entry, "model_dump"):
        return _link_target(_as_dict(entry))
    return str(entry or "").strip()


def _room_link_entries(state: SessionState, room_id: str) -> list[Any]:
    if not room_id:
        return []
    flags = state.flags if isinstance(state.flags, dict) else {}
    links = flags.get("dynamic_room_links")
    if not isinstance(links, dict):
        return []
    entries = links.get(room_id)
    if isinstance(entries, dict):
        expanded: list[Any] = []
        for key, value in entries.items():
            if isinstance(value, dict):
                item = dict(value)
                item.setdefault("to_room_id", key)
                expanded.append(item)
            elif isinstance(value, str):
                expanded.append({"to_room_id": value})
            else:
                expanded.append({"to_room_id": key})
        return expanded
    if isinstance(entries, (list, tuple, set)):
        return list(entries)
    if isinstance(entries, str):
        return [{"to_room_id": entries}]
    return []


def _spec_connected_targets(spec: Any) -> set[str]:
    if not isinstance(spec, dict):
        return set()
    targets: set[str] = set()
    for raw_exit in spec.get("exits", []) or []:
        exit_rec = raw_exit if isinstance(raw_exit, dict) else _as_dict(raw_exit)
        if isinstance(exit_rec, dict):
            target = str(exit_rec.get("to_room_id") or exit_rec.get("to") or exit_rec.get("room_id") or "").strip()
            if target:
                targets.add(target)
    connected = spec.get("connected_rooms")
    if connected is None:
        connected = spec.get("connections")
    if isinstance(connected, dict):
        for key, value in connected.items():
            if str(key).strip():
                targets.add(str(key).strip())
            if isinstance(value, str) and value.strip():
                targets.add(value.strip())
    elif isinstance(connected, str):
        if connected.strip():
            targets.add(connected.strip())
    elif isinstance(connected, (list, tuple, set)):
        for entry in connected:
            if isinstance(entry, dict):
                for key in ("room_id", "to_room_id", "to", "id", "target"):
                    value = entry.get(key)
                    if value is not None and str(value).strip():
                        targets.add(str(value).strip())
            else:
                target = _link_target(entry)
                if target:
                    targets.add(target)
    return targets


def _room_connection_known(
    state: SessionState,
    from_room: str,
    to_room: str,
    *,
    source_spec: Any = None,
    dest_spec: Any = None,
) -> bool:
    if from_room == to_room:
        return True
    if isinstance(source_spec, dict):
        if _find_exit(source_spec, to_room) is not None or to_room in _spec_connected_targets(source_spec):
            return True
    if isinstance(dest_spec, dict):
        if _find_exit(dest_spec, from_room) is not None or from_room in _spec_connected_targets(dest_spec):
            return True
    for entry in _room_link_entries(state, from_room):
        if _link_target(entry) == to_room:
            return True
    for entry in _room_link_entries(state, to_room):
        if _link_target(entry) == from_room:
            return True
    return False


def _dynamic_link_locked(state: SessionState, from_room: str, to_room: str) -> bool:
    for entry in _room_link_entries(state, from_room):
        if not isinstance(entry, dict):
            continue
        if _link_target(entry) == to_room and bool(entry.get("locked")):
            if not _door_unlocked(state, from_room, to_room):
                return True
    return False


def _module_room_trapped(state: SessionState, room_spec: Any, room_id: str) -> bool:
    flags = state.flags if isinstance(state.flags, dict) else {}
    trapped_rooms = flags.get("trapped_rooms")
    if isinstance(trapped_rooms, (list, tuple, set)):
        if room_id in {str(entry) for entry in trapped_rooms}:
            return True
    elif isinstance(trapped_rooms, dict) and bool(trapped_rooms.get(room_id)):
        return True
    if not isinstance(room_spec, dict):
        return False
    exit_recs: list[dict[str, Any]] = []
    for raw_exit in room_spec.get("exits", []) or []:
        exit_rec = raw_exit if isinstance(raw_exit, dict) else _as_dict(raw_exit)
        if isinstance(exit_rec, dict):
            exit_recs.append(exit_rec)
    if not exit_recs:
        return False
    for exit_rec in exit_recs:
        dest = str(exit_rec.get("to_room_id") or exit_rec.get("to") or exit_rec.get("room_id") or "")
        if not bool(exit_rec.get("locked")) or _door_unlocked(state, room_id, dest):
            return False
    return True


def tick_conditions(state: SessionState, *, turn_number: int | None = None) -> list[dict[str, Any]]:
    """Decrement finite ``duration_turns`` by 1 and prune expired conditions and temp AC bonuses."""

    expired: list[dict[str, Any]] = []
    for kind, actor, actor_id, conditions in list(_iter_condition_targets(state)):
        kept = []
        changed = False
        for entry in conditions:
            dur = _condition_get(entry, "duration_turns", None)
            if dur is None:
                kept.append(entry)
                continue
            remaining = _int(dur, 0) - 1
            changed = True
            if remaining <= 0:
                cond_name = _condition_name(entry)
                expired.append({"target_id": actor_id, "condition": cond_name})
                source = _condition_get(entry, "source_actor_id")
                source_found = _get_entity(state, source) if source else None
                if source_found and source_found[0] in {"player", "companion"}:
                    if str(getattr(source_found[1], "concentration", "") or "") == cond_name:
                        source_found[1].concentration = None
            else:
                if isinstance(entry, dict):
                    updated = dict(entry)
                    updated["duration_turns"] = remaining
                    kept.append(updated)
                else:
                    entry.duration_turns = remaining
                    kept.append(entry)
        if changed:
            if kind in {"player", "companion"}:
                actor.conditions = [ConditionState.model_validate(c) if isinstance(c, dict) else c for c in kept]
            else:
                conditions[:] = kept
    if turn_number is not None and isinstance(state.flags, dict):
        bonuses = state.flags.get("temp_ac_bonus")
        if isinstance(bonuses, dict):
            stale_keys = [
                key for key, val in bonuses.items()
                if isinstance(val, dict) and val.get("expires_turn") is not None and _int(val.get("expires_turn"), 0) < turn_number
            ]
            for key in stale_keys:
                bonuses.pop(key, None)
    return expired


_SHARED_EXECUTOR = RulesExecutor()


def execute_op(
    state: SessionState | dict[str, Any],
    op: AtomicOp | dict[str, Any],
    *,
    module: Any = None,
    turn_number: int = 1,
    seed: int | None = None,
) -> OpExecutionResult:
    return _SHARED_EXECUTOR.execute(state, op, module=module, turn_number=turn_number, seed=seed)


def execute_ops(
    state: SessionState | dict[str, Any],
    ops: list[AtomicOp | dict[str, Any]],
    *,
    module: Any = None,
    turn_number: int = 1,
    seed: int | None = None,
) -> list[OpExecutionResult]:
    return _SHARED_EXECUTOR.execute_all(state, ops, module=module, turn_number=turn_number, seed=seed)


# Canonical convenience aliases used by the harness (``execute_all`` is also a
# method on RulesExecutor; the module-level form keeps the fallback path simple).
execute_all = execute_ops
execute = execute_op

__all__ = [
    "RulesExecutor",
    "execute",
    "execute_all",
    "execute_op",
    "execute_ops",
    "tick_conditions",
]





