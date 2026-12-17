"""Dungeons & Dragons 5e calculators and CharacterState derivation."""

from __future__ import annotations

import copy
import math
from typing import Any

from . import dice
from .models import CharacterState, ConditionState, InventoryItem
from .srd_data import (
    class_resource_spec,
    get_catalog,
    get_class,
    get_item,
    get_race,
    get_skill,
    list_dnd_classes,
    list_dnd_conditions,
    list_dnd_races,
    list_dnd_subraces,
    spell_slots_for_class,
)

ABILITY_KEYS = ("STR", "DEX", "CON", "INT", "WIS", "CHA")

ABILITY_ALIASES = {
    "str": "STR", "strength": "STR", "力量": "STR",
    "dex": "DEX", "dexterity": "DEX", "敏捷": "DEX",
    "con": "CON", "constitution": "CON", "体质": "CON",
    "int": "INT", "intelligence": "INT", "智力": "INT",
    "wis": "WIS", "wisdom": "WIS", "感知": "WIS",
    "cha": "CHA", "charisma": "CHA", "魅力": "CHA",
}

_CLASS_SYNONYMS = {
    "barbarian": "barbarian", "野蛮人": "barbarian", "狂战士": "barbarian",
    "bard": "bard", "吟游诗人": "bard", "诗人": "bard",
    "cleric": "cleric", "牧师": "cleric", "祭司": "cleric",
    "druid": "druid", "德鲁伊": "druid",
    "fighter": "fighter", "战士": "fighter", "斗士": "fighter",
    "monk": "monk", "武僧": "monk", "僧侣": "monk",
    "paladin": "paladin", "圣武士": "paladin", "圣骑士": "paladin",
    "ranger": "ranger", "游侠": "ranger",
    "rogue": "rogue", "游荡者": "rogue", "盗贼": "rogue", "刺客": "rogue",
    "sorcerer": "sorcerer", "术士": "sorcerer", "术法": "sorcerer",
    "warlock": "warlock", "邪术师": "warlock", "魔契师": "warlock",
    "wizard": "wizard", "法师": "wizard", "巫师": "wizard",
}

_RACE_SYNONYMS = {
    "human": "human", "人类": "human",
    "elf": "elf", "精灵": "elf",
    "dwarf": "dwarf", "矮人": "dwarf",
    "halfling": "halfling", "半身人": "halfling",
    "tiefling": "tiefling", "提夫林": "tiefling", "魔裔": "tiefling",
    "dragonborn": "dragonborn", "龙裔": "dragonborn", "龙人": "dragonborn",
    "gnome": "gnome", "侏儒": "gnome",
    "half-elf": "half-elf", "半精灵": "half-elf",
    "half-orc": "half-orc", "半兽人": "half-orc",
    "hill-dwarf": "hill-dwarf", "丘陵矮人": "hill-dwarf",
    "high-elf": "high-elf", "高等精灵": "high-elf",
    "lightfoot-halfling": "lightfoot-halfling", "轻足半身人": "lightfoot-halfling",
    "rock-gnome": "rock-gnome", "岩石侏儒": "rock-gnome",
}

_OFFICIAL_CLASS_IDS = frozenset({
    "barbarian", "bard", "cleric", "druid", "fighter", "monk",
    "paladin", "ranger", "rogue", "sorcerer", "warlock", "wizard",
})
_OFFICIAL_CLASSES_CACHE: list[dict[str, Any]] | None = None
_OFFICIAL_RACES_CACHE: list[dict[str, Any]] | None = None


def _official_classes() -> list[dict[str, Any]]:
    global _OFFICIAL_CLASSES_CACHE
    if _OFFICIAL_CLASSES_CACHE is None:
        _OFFICIAL_CLASSES_CACHE = list_dnd_classes()
    return _OFFICIAL_CLASSES_CACHE


def _official_races() -> list[dict[str, Any]]:
    global _OFFICIAL_RACES_CACHE
    if _OFFICIAL_RACES_CACHE is None:
        _OFFICIAL_RACES_CACHE = [*list_dnd_races(), *list_dnd_subraces()]
    return _OFFICIAL_RACES_CACHE

_CATALOG = get_catalog("dnd5e")
_SKILLS = list(_CATALOG.get("skills", []) or [])
STANDARD_ARRAY: tuple[int, ...] = tuple(_CATALOG.get("standard_array") or (15, 14, 13, 12, 10, 8))
POINT_BUY_COSTS: dict[int, int] = {int(k): int(v) for k, v in (_CATALOG.get("point_buy_costs") or {}).items()}
if not POINT_BUY_COSTS:  # pragma: no cover - fallback
    POINT_BUY_COSTS = {8: 0, 9: 1, 10: 2, 11: 3, 12: 4, 13: 5, 14: 7, 15: 9}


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
        return value.model_dump(mode="json")
    return {}


def normalize_ability(name: Any) -> str | None:
    return ABILITY_ALIASES.get(str(name or "").strip().lower())


def ability_modifier(score: Any) -> int:
    return math.floor((_int(score, 10) - 10) / 2)


def proficiency_bonus(level: Any) -> int:
    return 2 + (max(1, min(20, _int(level, 1))) - 1) // 4


def point_buy_cost(score: Any) -> int:
    return POINT_BUY_COSTS.get(_int(score, 8), 99)


def validate_point_buy(attributes: dict[str, Any] | None, budget: int = 27) -> dict[str, Any]:
    """Validate the authentic 27-point-buy spread (scores 8-15 before racials)."""

    raw = _as_dict(attributes)
    scores: dict[str, int] = {}
    errors: list[str] = []
    for key in ABILITY_KEYS:
        if key not in raw and key.lower() not in raw and _ABILITY_CN_TO_KEY.get(key) not in raw:
            continue
        value = raw.get(key, raw.get(key.lower(), raw.get(_ABILITY_CN_TO_KEY.get(key, ""))))
        score = _int(value, 8)
        scores[key] = score
        if score < 8 or score > 15:
            errors.append(f"{key} 点数 {score} 超出 8-15 范围")
    total = sum(point_buy_cost(score) for score in scores.values())
    remaining = int(budget) - total
    return {
        "valid": not errors and total <= int(budget),
        "total_cost": total,
        "remaining": remaining,
        "budget": int(budget),
        "scores": scores,
        "errors": errors,
    }


_ABILITY_CN_TO_KEY = {"STR": "力量", "DEX": "敏捷", "CON": "体质", "INT": "智力", "WIS": "感知", "CHA": "魅力"}


def is_standard_array(values: Any, *, include_racials: bool = False) -> bool:
    try:
        scores = sorted(_int(v) for v in values)  # type: ignore[union-attr]
    except TypeError:
        return False
    return scores == sorted(STANDARD_ARRAY)


def resolve_class(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return dict(value)
    if not value:
        return None
    text = str(value).strip()
    direct = get_class(text)
    if direct:
        return direct
    synonym = _CLASS_SYNONYMS.get(text.lower())
    if synonym:
        found = get_class(synonym)
        if found:
            return found
    lowered = text.lower()
    for entry in _CATALOG.get("classes", []) or []:
        fields = [str(entry.get("id", "")).lower(), str(entry.get("name", "")).lower(), str(entry.get("name_zh", ""))]
        if any(field and (field == lowered or field in lowered or lowered in field) for field in fields):
            return dict(entry)
    for entry in _official_classes():
        fields = [
            str(entry.get("id", "")).lower(),
            str(entry.get("name", "")).lower(),
            str(entry.get("name_zh", "")),
            str(entry.get("zh_name", "")),
        ]
        if any(field and (field == lowered or field in lowered or lowered in field) for field in fields):
            return copy.deepcopy(entry)
    for token, class_id in _CLASS_SYNONYMS.items():
        if token in lowered:
            found = get_class(class_id)
            if found:
                return found
    return None


def resolve_race(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return dict(value)
    if not value:
        return None
    text = str(value).strip()
    direct = get_race(text)
    if direct:
        return direct
    synonym = _RACE_SYNONYMS.get(text.lower())
    if synonym:
        found = get_race(synonym)
        if found:
            return found
    lowered = text.lower()
    for entry in _CATALOG.get("races", []) or []:
        fields = [str(entry.get("id", "")).lower(), str(entry.get("name", "")).lower(), str(entry.get("name_zh", ""))]
        if any(field and (field == lowered or field in lowered or lowered in field) for field in fields):
            return dict(entry)
    for entry in _official_races():
        fields = [
            str(entry.get("id", "")).lower(),
            str(entry.get("name", "")).lower(),
            str(entry.get("name_zh", "")),
            str(entry.get("zh_name", "")),
        ]
        if any(field and (field == lowered or field in lowered or lowered in field) for field in fields):
            return copy.deepcopy(entry)
    for token, race_id in _RACE_SYNONYMS.items():
        if token in lowered:
            found = get_race(race_id)
            if found:
                return found
    return None


def resolve_skill_name(skill: Any) -> str | None:
    entry = get_skill(str(skill), "dnd5e")
    return entry.get("name") if entry else None


def skill_ability_map() -> dict[str, str]:
    return {entry["name"]: entry["ability"] for entry in _SKILLS}


def calculate_ac(dex_modifier: Any, armor: Any = None, shield: bool = False) -> dict[str, Any]:
    """Authentic 5e AC: unarmored/light/medium(max DEX+2)/heavy/no DEX/+2 shield."""

    dex_mod = _int(dex_modifier, 0)
    armor_rec = armor
    if isinstance(armor, str):
        armor_rec = get_item(armor, "dnd5e")
    if isinstance(armor_rec, dict):
        armor_type = str(armor_rec.get("armor_type") or armor_rec.get("type") or "").lower()
        base = _int(armor_rec.get("base_ac"), 10)
        if armor_type == "shield":
            shield = True
            armor_type = ""
        if armor_type in {"light", "medium", "heavy"}:
            if armor_type == "light":
                total = base + dex_mod
            elif armor_type == "medium":
                total = base + min(dex_mod, 2)
            else:
                total = base
            total += 2 if shield else 0
            return {
                "ac": total,
                "armor_type": armor_type,
                "base": base,
                "dex_applied": dex_mod if armor_type == "light" else (min(dex_mod, 2) if armor_type == "medium" else 0),
                "shield": bool(shield),
            }
    total = 10 + dex_mod + (2 if shield else 0)
    return {"ac": total, "armor_type": "unarmored", "base": 10, "dex_applied": dex_mod, "shield": bool(shield)}


def armor_class(dex_score_or_mod: Any, armor: Any = None, shield: bool = False) -> int:
    """Convenience: score >= 20 is treated as an ability score, with mod applied."""

    value = _int(dex_score_or_mod, 10)
    dex_mod = ability_modifier(value) if value >= 6 else value
    return int(calculate_ac(dex_mod, armor, shield)["ac"])


def spell_slots_for(class_value: Any, level: Any) -> dict[str, int]:
    """Spell slots for any of the 12 SRD classes (or a legacy class record)."""

    class_rec = class_value if isinstance(class_value, dict) else resolve_class(class_value)
    if not class_rec:
        return {}
    lvl = max(1, min(20, _int(level, 1)))
    class_id = str(class_rec.get("id") or class_rec.get("class_id") or "").strip().lower()
    if class_id in _OFFICIAL_CLASS_IDS:
        return spell_slots_for_class(class_id, lvl)
    slots = class_rec.get("spell_slots") or {}
    key = str(lvl)
    if key not in slots:
        available = sorted((_int(k) for k in slots), reverse=True)
        key = str(min(available, key=lambda n: abs(n - lvl))) if available else ""
    raw = slots.get(key) or {}
    return {str(k): max(0, _int(v)) for k, v in raw.items()}


max_spell_slots_for = spell_slots_for


# ---------------------------------------------------------------------------
# Condition mechanics (all 15 official SRD conditions)
# ---------------------------------------------------------------------------

_FLAG_KEYS = (
    "attack_disadvantage",
    "ability_check_disadvantage",
    "attacks_against_advantage",
    "advantage_on_attacks",
    "attacks_against_disadvantage",
    "dex_save_disadvantage",
    "action_locked",
    "speed_zero",
    "auto_fail_str_dex_saves",
    "incapacitated",
    "crit_within_5ft",
    "damage_resistance_all",
)

_CONDITION_FLAGS: dict[str, dict[str, bool]] = {
    "blinded": {"attack_disadvantage": True, "attacks_against_advantage": True},
    "charmed": {},
    "deafened": {},
    "frightened": {"attack_disadvantage": True, "ability_check_disadvantage": True},
    "grappled": {"speed_zero": True},
    "incapacitated": {"action_locked": True, "incapacitated": True},
    "invisible": {"advantage_on_attacks": True, "attacks_against_disadvantage": True},
    "paralyzed": {
        "attack_disadvantage": False,
        "attacks_against_advantage": True,
        "action_locked": True,
        "speed_zero": True,
        "auto_fail_str_dex_saves": True,
        "incapacitated": True,
        "crit_within_5ft": True,
    },
    "petrified": {
        "attacks_against_advantage": True,
        "action_locked": True,
        "speed_zero": True,
        "auto_fail_str_dex_saves": True,
        "incapacitated": True,
        "damage_resistance_all": True,
    },
    "poisoned": {"attack_disadvantage": True, "ability_check_disadvantage": True},
    "prone": {"attack_disadvantage": True, "attacks_against_advantage": True},
    "restrained": {
        "attack_disadvantage": True,
        "attacks_against_advantage": True,
        "dex_save_disadvantage": True,
        "speed_zero": True,
    },
    "stunned": {
        "attacks_against_advantage": True,
        "action_locked": True,
        "speed_zero": True,
        "auto_fail_str_dex_saves": True,
        "incapacitated": True,
    },
    "unconscious": {
        "attacks_against_advantage": True,
        "action_locked": True,
        "speed_zero": True,
        "auto_fail_str_dex_saves": True,
        "incapacitated": True,
        "crit_within_5ft": True,
    },
    "exhaustion": {},
}


def _build_condition_effects() -> dict[str, dict[str, Any]]:
    records = {str(record.get("id")): record for record in list_dnd_conditions()}
    effects: dict[str, dict[str, Any]] = {}
    for index, flags in _CONDITION_FLAGS.items():
        record = records.get(index, {})
        merged = {key: bool(flags.get(key, False)) for key in _FLAG_KEYS}
        merged.update({
            "id": index,
            "name": record.get("name") or index.title(),
            "name_zh": record.get("name_zh") or index,
            "description_zh": record.get("summary_zh") or "",
            "summary": record.get("summary_zh") or record.get("description") or "",
            "mechanics": record.get("mechanics") or record.get("description") or "",
            **flags,
        })
        effects[index] = merged
    return effects


CONDITION_EFFECTS: dict[str, dict[str, Any]] = _build_condition_effects()

_CONDITION_ALIASES: dict[str, str] = {
    "目盲": "blinded", "失明": "blinded",
    "魅惑": "charmed", "被魅惑": "charmed",
    "耳聋": "deafened", "失聪": "deafened",
    "恐惧": "frightened", "害怕": "frightened", "惊恐": "frightened",
    "受擒": "grappled", "被擒": "grappled", "擒抱": "grappled",
    "失能": "incapacitated", "无法行动": "incapacitated",
    "隐形": "invisible", "隐身": "invisible",
    "麻痹": "paralyzed", "瘫痪": "paralyzed",
    "石化": "petrified", "石化状态": "petrified",
    "中毒": "poisoned", "中毒状态": "poisoned",
    "倒地": "prone", "俯卧": "prone",
    "束缚": "restrained", "被束缚": "restrained",
    "震慑": "stunned", "眩晕": "stunned",
    "昏迷": "unconscious", "失去意识": "unconscious",
    "力竭": "exhaustion", "疲惫": "exhaustion",
}

_CONDITION_NAME_MAP: dict[str, str] = {}
for _condition_index, _condition_effect in CONDITION_EFFECTS.items():
    _CONDITION_NAME_MAP[_condition_index] = _condition_index
    _CONDITION_NAME_MAP[str(_condition_effect["name"]).lower()] = _condition_index
    _CONDITION_NAME_MAP[str(_condition_effect["name_zh"])] = _condition_index
_CONDITION_NAME_MAP.update(_CONDITION_ALIASES)


def normalize_condition(name: Any) -> str | None:
    """Resolve an English or Chinese condition name to its canonical index."""

    if isinstance(name, dict):
        name = name.get("condition") or name.get("name") or name.get("id")
    elif not isinstance(name, str):
        name = (
            getattr(name, "condition", None)
            or getattr(name, "name", None)
            or name
        )
    text = str(name or "").strip()
    if not text:
        return None
    if text in _CONDITION_NAME_MAP:
        return _CONDITION_NAME_MAP[text]
    key = text.lower().replace("-", "_").replace(" ", "_")
    if key in CONDITION_EFFECTS:
        return key
    return _CONDITION_NAME_MAP.get(text.lower())


def _iter_condition_names(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (str, dict)):
        return [value]
    try:
        return list(value)
    except TypeError:
        return [value]


def condition_modifiers(condition_or_conditions: Any) -> dict[str, Any]:
    """Aggregate mechanical modifiers for one or more conditions."""

    canonical: list[str] = []
    for raw in _iter_condition_names(condition_or_conditions):
        name = normalize_condition(raw)
        if name and name not in canonical:
            canonical.append(name)
    aggregated = {key: False for key in _FLAG_KEYS}
    names: list[str] = []
    names_zh: list[str] = []
    descriptions: list[str] = []
    summaries: list[str] = []
    for index in canonical:
        effect = CONDITION_EFFECTS[index]
        names.append(str(effect.get("name") or index))
        names_zh.append(str(effect.get("name_zh") or index))
        descriptions.append(str(effect.get("description_zh") or ""))
        summaries.append(str(effect.get("summary") or ""))
        for key in _FLAG_KEYS:
            aggregated[key] = aggregated[key] or bool(effect.get(key))
    return {
        **aggregated,
        "conditions": names,
        "name_zh": "、".join(names_zh),
        "description_zh": " ".join(part for part in descriptions if part),
        "summary": "；".join(part for part in summaries if part) or "无状态影响",
    }


def apply_condition_to_roll(advantage: Any, conditions: Any) -> str:
    """Combine a caller-supplied advantage state with condition modifiers."""

    base = str(advantage or "normal").strip().lower()
    if base in {"adv", "advantage", "优势"}:
        base_advantage = True
        base_disadvantage = False
    elif base in {"dis", "disadvantage", "劣势"}:
        base_advantage = False
        base_disadvantage = True
    else:
        base_advantage = False
        base_disadvantage = False
    modifiers = condition_modifiers(conditions)
    has_advantage = base_advantage or bool(modifiers["advantage_on_attacks"])
    has_disadvantage = base_disadvantage or bool(modifiers["attack_disadvantage"])
    if has_advantage and has_disadvantage:
        return "normal"
    if has_advantage:
        return "advantage"
    if has_disadvantage:
        return "disadvantage"
    return "normal"


def spell_save_dc(level: Any, casting_modifier: Any) -> int:
    return 8 + proficiency_bonus(level) + _int(casting_modifier)


def spell_attack_bonus(level: Any, casting_modifier: Any) -> int:
    return proficiency_bonus(level) + _int(casting_modifier)


def concentration_dc(damage: Any) -> int:
    return max(10, _int(damage) // 2)


concentration_check_dc = concentration_dc


def derive_saving_throws(attributes: dict[str, Any], class_rec: dict[str, Any] | None, level: Any) -> dict[str, int]:
    prof = proficiency_bonus(level)
    saves = {key: ability_modifier(attributes.get(key, 10)) for key in ABILITY_KEYS}
    for ability in ((class_rec or {}).get("saving_throws") or []):
        key = normalize_ability(ability)
        if key:
            saves[key] += prof
    return saves


def derive_skills(
    attributes: dict[str, Any],
    level: Any,
    proficiencies: list[str] | set[str] | None = None,
    expertise: list[str] | set[str] | None = None,
    explicit_values: dict[str, int] | None = None,
) -> dict[str, int]:
    prof = proficiency_bonus(level)
    prof_names = {resolve_skill_name(s) for s in (proficiencies or [])}
    expert_names = {resolve_skill_name(s) for s in (expertise or [])}
    result: dict[str, int] = {}
    for entry in _SKILLS:
        name = entry["name"]
        modifier = ability_modifier(attributes.get(entry["ability"], 10))
        if name in prof_names:
            modifier += prof
        if name in expert_names:
            modifier += prof
        result[name] = modifier
    for raw_name, value in (explicit_values or {}).items():
        canonical = resolve_skill_name(raw_name)
        if canonical:
            result[canonical] = _int(value, result.get(canonical, 0))
    return result


def _normalize_equipment(raw: Any) -> list[dict[str, Any]]:
    if not raw:
        return []
    items: list[Any]
    if isinstance(raw, dict):
        if "item_id" in raw or "id" in raw:
            items = [raw]
        else:
            items = [{"item_id": key, "quantity": value} for key, value in raw.items()]
    elif isinstance(raw, (list, tuple, set)):
        items = list(raw)
    else:
        items = [raw]
    result: list[dict[str, Any]] = []
    for raw_item in items:
        if isinstance(raw_item, InventoryItem):
            result.append(raw_item.model_dump(mode="json"))
            continue
        if isinstance(raw_item, str):
            catalog_item = get_item(raw_item, "dnd5e") or {}
            result.append({
                "item_id": catalog_item.get("id", raw_item),
                "name": catalog_item.get("name_zh") or catalog_item.get("name", raw_item),
                "description": catalog_item.get("description", ""),
                "quantity": 1,
                "item_type": catalog_item.get("category", catalog_item.get("item_type", "misc")),
                "effects": catalog_item.get("effects", {}) or {},
                "consumable": bool(catalog_item.get("consumable", False)),
                "equipped": catalog_item.get("category") in {"armor", "shield"},
                "charges": catalog_item.get("charges"),
            })
            continue
        if isinstance(raw_item, dict):
            item = dict(raw_item)
            item_id = item.get("item_id") or item.get("id") or ""
            catalog_item = get_item(item_id, "dnd5e") if item_id else None
            item.setdefault("item_id", item_id)
            item.setdefault("name", item.get("name") or (catalog_item or {}).get("name_zh") or item_id)
            item.setdefault("description", (catalog_item or {}).get("description", "") or item.get("description", ""))
            item.setdefault("quantity", max(1, _int(item.get("quantity"), 1)))
            item.setdefault("item_type", item.get("item_type") or item.get("category") or (catalog_item or {}).get("category") or "misc")
            item.setdefault("effects", item.get("effects") or (catalog_item or {}).get("effects") or {})
            item.setdefault("consumable", bool(item.get("consumable", (catalog_item or {}).get("consumable", False))))
            item.setdefault("charges", item.get("charges", (catalog_item or {}).get("charges")))
            if "equipped" not in item:
                item["equipped"] = item.get("item_type") in {"armor", "shield"}
            result.append(item)
    return result


def _detect_armor(equipment: list[dict[str, Any]], payload: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
    armor = None
    shield = bool(payload.get("shield", False))
    explicit_armor = payload.get("armor") or payload.get("armor_id")
    if explicit_armor:
        armor = get_item(explicit_armor, "dnd5e") if isinstance(explicit_armor, str) else explicit_armor
    if armor is None:
        for item in equipment:
            item_id = str(item.get("item_id") or "")
            if item.get("item_type") == "shield" or item_id == "shield":
                shield = True
        for item in equipment:
            item_id = str(item.get("item_id") or "")
            catalog_item = get_item(item_id, "dnd5e") if item_id else None
            if catalog_item and catalog_item.get("armor_type") in {"light", "medium", "heavy"}:
                armor = catalog_item
                break
    if isinstance(armor, dict) and armor.get("armor_type") == "shield":
        shield = True
        armor = None
    return armor, shield


def _normalize_known_spells(raw: Any) -> list[str] | None:
    if raw is None:
        return None
    if isinstance(raw, (str, dict)):
        raw = [raw]
    result: list[str] = []
    for entry in raw:
        if isinstance(entry, dict):
            entry = entry.get("id") or entry.get("spell_id") or entry.get("name") or entry.get("name_zh")
        from .srd_data import get_spell
        spell = get_spell(str(entry)) if entry else None
        result.append(spell.get("id") if spell else str(entry))
    return result


def derive_dnd5e(payload: dict[str, Any]) -> dict[str, Any]:
    """Build a full CharacterState-shaped D&D 5e sheet from a partial payload."""

    data = _as_dict(payload)
    class_rec = resolve_class(data.get("class_id") or data.get("class_name") or data.get("class") or data.get("character_class"))
    race_rec = resolve_race(data.get("race_id") or data.get("race"))
    level = max(1, min(20, _int(data.get("level"), 1)))
    warnings: list[str] = []
    if class_rec is None and (data.get("class_id") or data.get("class_name") or data.get("class")):
        warnings.append("未识别的职业，按通用 d8 职业计算")
    if race_rec is None and data.get("race"):
        warnings.append("未识别的种族，速度按 30 尺计算")

    raw_attrs = _as_dict(data.get("attributes"))
    attributes: dict[str, int] = {}
    for key in ABILITY_KEYS:
        value = raw_attrs.get(key, data.get(key, 10))
        attributes[key] = max(1, min(30, _int(value, 10)))

    skill_payload = data.get("skills")
    base_for_point_buy = _as_dict(data.get("base_attributes")) or attributes
    point_buy = validate_point_buy(base_for_point_buy)
    derived_sheet_input = bool(
        isinstance(skill_payload, dict)
        and any(str(key).startswith("save:") for key in skill_payload)
    )
    if not point_buy["valid"] and not derived_sheet_input:
        warnings.append(
            f"属性不符合 27 点购点（已用 {point_buy['total_cost']} 点，剩余 {point_buy['remaining']}）"
        )

    prof_bonus = proficiency_bonus(level)
    proficiencies: list[str] = []
    explicit_skills: dict[str, int] = {}
    if isinstance(skill_payload, (list, tuple, set)):
        proficiencies = [str(s) for s in skill_payload]
    elif isinstance(skill_payload, dict):
        canonical_names = {entry["name"] for entry in _SKILLS}
        looks_like_full_sheet = (
            sum(1 for key in skill_payload if str(key) in canonical_names) >= 10
            or any(str(key).startswith("save:") for key in skill_payload)
        )
        treat_as_modifiers = bool(data.get("skills_are_modifiers", looks_like_full_sheet))
        for raw_name, value in skill_payload.items():
            if isinstance(value, bool):
                if value:
                    proficiencies.append(str(raw_name))
            elif isinstance(value, (int, float)):
                if treat_as_modifiers or _int(value) not in (0, 1):
                    explicit_skills[str(raw_name)] = _int(value)
                elif value:
                    proficiencies.append(str(raw_name))
            elif value:
                proficiencies.append(str(raw_name))
    for extra_key in ("skill_proficiencies", "proficiencies"):
        raw_extra = data.get(extra_key) or []
        if isinstance(raw_extra, str):
            raw_extra = [raw_extra]
        if isinstance(raw_extra, dict):
            raw_extra = [k for k, v in raw_extra.items() if v]
        proficiencies.extend(str(s) for s in raw_extra)
    expertise = data.get("expertise") or []
    if isinstance(expertise, str):
        expertise = [expertise]
    if isinstance(expertise, dict):
        expertise = [k for k, v in expertise.items() if v]
    skills = derive_skills(attributes, level, proficiencies, expertise, explicit_skills)
    saving_throws = derive_saving_throws(attributes, class_rec, level)
    for key, value in saving_throws.items():
        skills[f"save:{key}"] = value

    hit_die = _int((class_rec or {}).get("hit_die"), 8)
    con_mod = ability_modifier(attributes["CON"])
    computed_max_hp = max(1, hit_die + con_mod + (level - 1) * (hit_die // 2 + 1 + con_mod))
    max_hp = max(1, _int(data.get("max_hp"), computed_max_hp))
    hp = max(0, min(max_hp, _int(data.get("hp"), max_hp)))
    temp_hp = max(0, _int(data.get("temp_hp"), 0))

    equipment_raw = data.get("equipment")
    if equipment_raw is None:
        equipment_raw = data.get("inventory") or data.get("items")
    if equipment_raw is None:
        equipment_raw = (class_rec or {}).get("starting_equipment") or []
    equipment = _normalize_equipment(equipment_raw)
    armor, shield = _detect_armor(equipment, data)
    ac_breakdown = calculate_ac(ability_modifier(attributes["DEX"]), armor, shield)
    ac = _int(data.get("ac"), ac_breakdown["ac"]) if data.get("ac") is not None else ac_breakdown["ac"]

    max_slots = spell_slots_for(class_rec or data.get("class_id"), level)
    raw_max_slots = data.get("max_spell_slots")
    if isinstance(raw_max_slots, dict) and raw_max_slots:
        max_slots = {str(k): max(0, _int(v)) for k, v in raw_max_slots.items()}
    raw_slots = data.get("spell_slots")
    slots = ({str(k): max(0, _int(v)) for k, v in raw_slots.items()}
             if isinstance(raw_slots, dict) else dict(max_slots))

    casting_ability = (class_rec or {}).get("spellcasting_ability")
    casting_mod = ability_modifier(attributes[casting_ability]) if casting_ability in attributes else 0
    spell_dc = spell_save_dc(level, casting_mod) if casting_ability else None
    spell_attack = spell_attack_bonus(level, casting_mod) if casting_ability else None

    spells = _normalize_known_spells(data.get("known_spells") if "known_spells" in data else data.get("spells"))
    if spells is None:
        spells = list((class_rec or {}).get("default_spells") or [])

    class_id = str((class_rec or {}).get("id") or data.get("class_id") or "").strip().lower()
    spec = class_resource_spec(class_id, level) if class_id else {}
    resource = (class_rec or {}).get("class_resource") or {}
    resource_map = resource.get("max_by_level") or {}
    max_resource = _int(spec.get("max"), _int(resource_map.get(str(level), 0), 0))
    if data.get("max_class_resource") is not None:
        max_resource = max(0, _int(data.get("max_class_resource")))
    elif data.get("class_resource_max") is not None:
        max_resource = max(0, _int(data.get("class_resource_max")))
    raw_resource_current = data.get("class_resource")
    if raw_resource_current is None:
        raw_resource_current = data.get("class_resource_current")
    resource_current = max(0, min(max_resource, _int(raw_resource_current, max_resource)))
    resource_name = str(
        data.get("class_resource_name")
        or spec.get("name")
        or resource.get("name")
        or ""
    ).strip() or None

    speed = _int((race_rec or {}).get("speed"), 30)
    if data.get("speed") is not None:
        speed = _int(data.get("speed"), speed)
    gold = _int(data.get("gold"), _int((class_rec or {}).get("starting_gold"), 15))

    sheet = CharacterState(
        actor_id=str(data.get("actor_id") or "player"),
        name=str(data.get("name") or data.get("character_name") or "无名冒险者"),
        ruleset="dnd5e",
        occupation=None,
        class_name=str((class_rec or {}).get("name") or data.get("class_name") or data.get("class_id") or "")
        or None,
        race=str((race_rec or {}).get("name_zh") or (race_rec or {}).get("name") or data.get("race") or "")
        or None,
        level=level,
        attributes=attributes,
        skills=skills,
        hp=hp,
        max_hp=max_hp,
        temp_hp=temp_hp,
        ac=ac,
        speed=speed,
        initiative=ability_modifier(attributes["DEX"]),
        gold=max(0, gold),
        inventory=[InventoryItem.model_validate(item) for item in equipment],
        conditions=[ConditionState.model_validate(c) if isinstance(c, dict) else c
                    for c in (data.get("conditions") or []) if isinstance(c, (dict, ConditionState))],
        status=str(data.get("status") or "alive"),
        zone=str(data.get("zone") or "mid"),
        spell_slots=slots,
        max_spell_slots=max_slots,
        concentration=data.get("concentration"),
        known_spells=[str(s) for s in spells],
        class_resource=resource_current,
        max_class_resource=max_resource,
        class_resource_name=resource_name,
        class_resource_current=resource_current,
        class_resource_max=max_resource,
        xp=max(0, _int(data.get("xp"), 0)),
        death_saves_success=max(0, _int(data.get("death_saves_success"), 0)),
        death_saves_failure=max(0, _int(data.get("death_saves_failure"), 0)),
        hit_dice_remaining=max(0, _int(data.get("hit_dice_remaining"), level)),
        notes=str(data.get("notes") or ""),
    )
    result = sheet.model_dump(mode="json")
    result.update({
        "class_id": (class_rec or {}).get("id"),
        "class_name_zh": (class_rec or {}).get("name_zh"),
        "class_resource_recovery": spec.get("recovery") or resource.get("recovery"),
        "class_resource_spec": spec or None,
        "race_id": (race_rec or {}).get("id"),
        "hit_die": hit_die,
        "proficiency_bonus": prof_bonus,
        "saving_throws": saving_throws,
        "saves": saving_throws,
        "spellcasting_ability": casting_ability,
        "caster_type": (class_rec or {}).get("caster_type"),
        "pact_magic": bool(
            (class_rec or {}).get("pact_magic")
            or (class_rec or {}).get("caster_type") == "pact"
        ),
        "spell_save_dc": spell_dc,
        "spell_attack_bonus": spell_attack,
        "ac_breakdown": ac_breakdown,
        "racial_speed": (race_rec or {}).get("speed", 30),
        "racial_ability_bonuses": (race_rec or {}).get("ability_bonuses") or {},
        "point_buy": point_buy,
        "uses_standard_array": is_standard_array(base_for_point_buy.values()),
        "skill_proficiencies": [resolve_skill_name(s) or s for s in proficiencies],
        "expertise": [resolve_skill_name(s) or s for s in expertise],
        "warnings": warnings,
    })
    return result


# ---------------------------------------------------------------------------
# Checks, rests, death saves, concentration and zone combat
# ---------------------------------------------------------------------------


def _actor_data(actor: CharacterState | dict[str, Any] | None) -> dict[str, Any]:
    return _as_dict(actor)


def _actor_get(actor: CharacterState | dict[str, Any], field: str, default: Any = None) -> Any:
    if isinstance(actor, CharacterState):
        return getattr(actor, field, default)
    return _as_dict(actor).get(field, default)


def _actor_set(actor: CharacterState | dict[str, Any], field: str, value: Any) -> None:
    if isinstance(actor, CharacterState):
        setattr(actor, field, value)
    else:
        actor[field] = value


def actor_skill_modifier(actor: CharacterState | dict[str, Any], skill: Any) -> int:
    data = _actor_data(actor)
    skills = _as_dict(data.get("skills"))
    raw = str(skill or "").strip()
    ability = normalize_ability(raw)
    if ability:
        return ability_modifier((_as_dict(data.get("attributes"))).get(ability, 10))
    canonical = resolve_skill_name(raw) or raw
    for key, value in skills.items():
        if str(key).lower() == canonical.lower() or str(key).lower() == raw.lower():
            return _int(value)
    entry = get_skill(raw, "dnd5e")
    if entry:
        return ability_modifier((_as_dict(data.get("attributes"))).get(entry["ability"], 10))
    return 0


def roll_skill_check(
    actor: CharacterState | dict[str, Any],
    skill: Any,
    *,
    dc: int | None = None,
    advantage: str = "normal",
    seed: int | None = None,
) -> dict[str, Any]:
    modifier = actor_skill_modifier(actor, skill)
    result = dice.roll_d20_dnd(modifier=modifier, advantage=advantage, dc=dc, seed=seed)
    data = _actor_data(actor)
    result["actor_id"] = str(data.get("actor_id") or "player")
    entry = get_skill(skill, "dnd5e")
    result["skill"] = entry.get("name") if entry else str(skill)
    result["kind"] = "skill"
    result["details"]["modifier"] = modifier
    return result


def roll_saving_throw(
    actor: CharacterState | dict[str, Any],
    ability: Any,
    *,
    dc: int | None = None,
    advantage: str = "normal",
    seed: int | None = None,
) -> dict[str, Any]:
    key = normalize_ability(ability) or str(ability).upper()
    data = _actor_data(actor)
    skills = _as_dict(data.get("skills"))
    modifier = _int(skills.get(f"save:{key}"), ability_modifier((_as_dict(data.get("attributes"))).get(key, 10)))
    result = dice.roll_d20_dnd(modifier=modifier, advantage=advantage, dc=dc, seed=seed)
    result["actor_id"] = str(data.get("actor_id") or "player")
    result["skill"] = f"save:{key}"
    result["kind"] = "save"
    result["details"]["modifier"] = modifier
    return result


def roll_attack(
    actor: CharacterState | dict[str, Any],
    target_ac: Any,
    *,
    ability: Any = None,
    weapon: Any = None,
    advantage: str = "normal",
    seed: int | None = None,
) -> dict[str, Any]:
    data = _actor_data(actor)
    attributes = _as_dict(data.get("attributes"))
    weapon_rec = get_item(weapon, "dnd5e") if isinstance(weapon, str) else (weapon if isinstance(weapon, dict) else None)
    key = normalize_ability(ability) or normalize_ability((weapon_rec or {}).get("attack_ability")) or "STR"
    modifier = proficiency_bonus(data.get("level", 1)) + ability_modifier(attributes.get(key, 10))
    result = dice.roll_d20_dnd(modifier=modifier, advantage=advantage, dc=_int(target_ac), seed=seed)
    result["actor_id"] = str(data.get("actor_id") or "player")
    result["kind"] = "attack"
    result["skill"] = (weapon_rec or {}).get("name") or (str(weapon) if weapon else key)
    result["details"].update({"modifier": modifier, "ability": key, "target_ac": _int(target_ac)})
    return result


def _infer_hit_die(actor: CharacterState | dict[str, Any]) -> int:
    class_rec = resolve_class(_actor_get(actor, "class_name")) or resolve_class(_actor_get(actor, "class_id"))
    return _int((class_rec or {}).get("hit_die"), 8)


def short_rest(actor: CharacterState | dict[str, Any], hit_dice: Any = 1, *, seed: int | None = None) -> dict[str, Any]:
    """Spend hit dice to heal; refresh short-rest class resources and Pact Magic."""

    level = max(1, _int(_actor_get(actor, "level"), 1))
    remaining = max(0, _int(_actor_get(actor, "hit_dice_remaining"), level))
    spend = max(0, min(_int(hit_dice, 1), remaining))
    hit_die = _infer_hit_die(actor)
    con_mod = ability_modifier((_as_dict(_actor_get(actor, "attributes"))).get("CON", 10))
    rolls: list[int] = []
    healed = 0
    for index in range(spend):
        die_seed = (seed + index) if isinstance(seed, int) else None
        roll = dice.roll_dice(1, hit_die, seed=die_seed)
        amount = max(1, int(roll["total"]) + con_mod)
        rolls.append(int(roll["total"]))
        healed += amount
    max_hp = max(1, _int(_actor_get(actor, "max_hp"), 1))
    hp = max(0, _int(_actor_get(actor, "hp"), 0))
    new_hp = min(max_hp, hp + healed)
    _actor_set(actor, "hp", new_hp)
    _actor_set(actor, "hit_dice_remaining", remaining - spend)

    class_rec = (
        resolve_class(_actor_get(actor, "class_name"))
        or resolve_class(_actor_get(actor, "class_id"))
        or {}
    )
    class_id = str(class_rec.get("id") or "").strip().lower()
    spec = class_resource_spec(class_id, level) if class_id else {}
    recovery = str(spec.get("recovery") or (class_rec.get("class_resource") or {}).get("recovery") or "").lower()
    max_resource = max(0, _int(_actor_get(actor, "max_class_resource"), _int(spec.get("max"), 0)))
    current_resource = max(0, _int(_actor_get(actor, "class_resource"), 0))
    should_refresh_resource = bool(
        max_resource > 0
        and (recovery == "short_rest" or (not class_id and not recovery))
    )
    new_resource = max_resource if should_refresh_resource else current_resource
    if should_refresh_resource:
        _actor_set(actor, "class_resource", new_resource)
        _actor_set(actor, "class_resource_current", new_resource)
    is_pact_magic = bool(
        class_id == "warlock"
        or class_rec.get("caster_type") == "pact"
        or class_rec.get("pact_magic")
    )
    refreshed_slots: dict[str, int] = {}
    if is_pact_magic:
        max_slots = {
            str(key): max(0, _int(value))
            for key, value in _as_dict(_actor_get(actor, "max_spell_slots")).items()
        }
        if not max_slots:
            max_slots = spell_slots_for(class_id or "warlock", level)
            _actor_set(actor, "max_spell_slots", dict(max_slots))
        _actor_set(actor, "spell_slots", dict(max_slots))
        refreshed_slots = dict(max_slots)
    return {
        "hit_dice_spent": spend,
        "hit_die": hit_die,
        "rolls": rolls,
        "healed": new_hp - hp,
        "hp_before": hp,
        "hp_after": new_hp,
        "hit_dice_remaining": remaining - spend,
        "class_resource": new_resource,
        "class_resource_refreshed": should_refresh_resource,
        "pact_magic_refreshed": is_pact_magic,
        "spell_slots": refreshed_slots,
    }


def long_rest(actor: CharacterState | dict[str, Any]) -> dict[str, Any]:
    """Long rest: full HP/slots/resources, regain half hit dice (capped at level), clear death saves.

    Never resurrects a dead character.
    """

    status = str(_actor_get(actor, "status") or "alive").strip().lower()
    if status == "dead":
        return {
            "ok": False,
            "reason": "角色已死亡，长休无法复活",
            "hp": max(0, _int(_actor_get(actor, "hp"), 0)),
            "hit_dice_remaining": max(0, _int(_actor_get(actor, "hit_dice_remaining"), 0)),
            "spell_slots": dict(_as_dict(_actor_get(actor, "spell_slots"))),
            "class_resource": max(0, _int(_actor_get(actor, "class_resource"), 0)),
            "death_saves_reset": False,
            "status": "dead",
        }

    level = max(1, _int(_actor_get(actor, "level"), 1))
    max_hp = max(1, _int(_actor_get(actor, "max_hp"), 1))
    max_slots = {str(k): _int(v) for k, v in (_as_dict(_actor_get(actor, "max_spell_slots"))).items()}
    max_resource = max(0, _int(_actor_get(actor, "max_class_resource"), 0))
    _actor_set(actor, "hp", max_hp)
    _actor_set(actor, "temp_hp", 0)
    _actor_set(actor, "spell_slots", dict(max_slots))
    _actor_set(actor, "class_resource", max_resource)
    _actor_set(actor, "class_resource_current", max_resource)
    current_hd = max(0, _int(_actor_get(actor, "hit_dice_remaining"), 0))
    regained = max(1, level // 2)
    new_hit_dice = min(level, current_hd + regained)
    _actor_set(actor, "hit_dice_remaining", new_hit_dice)
    _actor_set(actor, "death_saves_success", 0)
    _actor_set(actor, "death_saves_failure", 0)
    _actor_set(actor, "death_saves", {"success": 0, "failure": 0})
    _actor_set(actor, "conditions", [])
    _actor_set(actor, "concentration", None)
    if status == "unconscious":
        _actor_set(actor, "status", "alive")
    return {
        "ok": True,
        "hp": max_hp,
        "hit_dice_regained": new_hit_dice - current_hd,
        "hit_dice_remaining": new_hit_dice,
        "spell_slots": dict(max_slots),
        "class_resource": max_resource,
        "death_saves_reset": True,
        "status": str(_actor_get(actor, "status") or "alive"),
    }


def death_save_outcome(roll: Any) -> dict[str, Any]:
    value = _int(roll, 0)
    successes = 1 if value >= 10 else 0
    failures = 0
    if value == 1:
        failures = 2
    elif value < 10:
        failures = 1
    return {
        "roll": value,
        "success": value >= 10,
        "successes": successes,
        "failures": failures,
        "critical_success": value == 20,
        "critical_failure": value == 1,
    }


def roll_death_save(actor: CharacterState | dict[str, Any], *, seed: int | None = None) -> dict[str, Any]:
    roll = dice.roll_d20_dnd(seed=seed)
    outcome = death_save_outcome(roll["kept"])
    successes = max(0, _int(_actor_get(actor, "death_saves_success"), 0))
    failures = max(0, _int(_actor_get(actor, "death_saves_failure"), 0))
    if outcome["roll"] == 20:
        _actor_set(actor, "hp", max(1, _int(_actor_get(actor, "hp"), 0)))
        _actor_set(actor, "status", "alive")
        successes = 0
        failures = 0
    else:
        successes += outcome["successes"]
        failures += outcome["failures"]
    successes = min(3, successes)
    failures = min(3, failures)
    dead = failures >= 3
    stable = successes >= 3 and not dead
    if dead:
        _actor_set(actor, "status", "dead")
    elif stable or outcome["roll"] == 20:
        _actor_set(actor, "status", "unconscious" if outcome["roll"] != 20 else "alive")
    _actor_set(actor, "death_saves_success", successes)
    _actor_set(actor, "death_saves_failure", failures)
    _actor_set(actor, "death_saves", {"success": successes, "failure": failures})
    return {
        "roll": outcome["roll"],
        "success": outcome["success"],
        "death_saves_success": successes,
        "death_saves_failure": failures,
        "death_saves": {"success": successes, "failure": failures},
        "dead": dead,
        "stable": stable,
        "hp": _actor_get(actor, "hp"),
        "status": _actor_get(actor, "status"),
    }


_ZONE_INDEX = {"melee": 0, "贴身": 0, "近战": 0, "mid": 1, "中距": 1, "medium": 1, "far": 2, "远距": 2, "ranged": 2}


def normalize_zone(zone: Any) -> str:
    text = str(zone or "mid").strip().lower()
    if _ZONE_INDEX.get(text) == 0:
        return "melee"
    if _ZONE_INDEX.get(text) == 2:
        return "far"
    return "mid"


def zone_distance(zone_a: Any, zone_b: Any) -> int:
    return abs(_ZONE_INDEX.get(str(zone_a or "").strip().lower(), 1) - _ZONE_INDEX.get(str(zone_b or "").strip().lower(), 1))


def can_reach(attacker_zone: Any, target_zone: Any, attack_type: str = "melee") -> bool:
    kind = str(attack_type or "melee").strip().lower()
    distance = zone_distance(attacker_zone, target_zone)
    if kind in {"melee", "近战", "贴身"}:
        return distance == 0
    if kind in {"thrown", "投掷"}:
        return distance <= 1
    return True


def concentration_check(
    actor: CharacterState | dict[str, Any], damage: Any, *, seed: int | None = None
) -> dict[str, Any]:
    dc = concentration_dc(damage)
    result = roll_saving_throw(actor, "CON", dc=dc, seed=seed)
    result["kind"] = "concentration"
    result["details"]["concentration_dc"] = dc
    return {"dc": dc, "success": bool(result["success"]), "roll": result}


def actor_spellcasting(actor: CharacterState | dict[str, Any]) -> dict[str, Any]:
    data = _actor_data(actor)
    class_rec = resolve_class(data.get("class_name")) or resolve_class(data.get("class_id"))
    ability = (class_rec or {}).get("spellcasting_ability")
    level = max(1, _int(data.get("level"), 1))
    if not ability:
        return {"ability": None, "modifier": 0, "spell_save_dc": None, "spell_attack_bonus": None,
                "proficiency_bonus": proficiency_bonus(level), "class": (class_rec or {}).get("id")}
    attributes = _as_dict(data.get("attributes"))
    modifier = ability_modifier(attributes.get(ability, 10))
    return {
        "ability": ability,
        "modifier": modifier,
        "spell_save_dc": spell_save_dc(level, modifier),
        "spell_attack_bonus": spell_attack_bonus(level, modifier),
        "proficiency_bonus": proficiency_bonus(level),
        "class": (class_rec or {}).get("id"),
    }


__all__ = [
    "ABILITY_ALIASES",
    "ABILITY_KEYS",
    "CONDITION_EFFECTS",
    "POINT_BUY_COSTS",
    "STANDARD_ARRAY",
    "ability_modifier",
    "actor_skill_modifier",
    "actor_spellcasting",
    "apply_condition_to_roll",
    "armor_class",
    "calculate_ac",
    "can_reach",
    "concentration_check",
    "concentration_check_dc",
    "concentration_dc",
    "condition_modifiers",
    "death_save_outcome",
    "derive_dnd5e",
    "derive_saving_throws",
    "derive_skills",
    "is_standard_array",
    "long_rest",
    "max_spell_slots_for",
    "normalize_ability",
    "normalize_condition",
    "normalize_zone",
    "point_buy_cost",
    "proficiency_bonus",
    "resolve_class",
    "resolve_race",
    "resolve_skill_name",
    "roll_attack",
    "roll_death_save",
    "roll_saving_throw",
    "roll_skill_check",
    "short_rest",
    "skill_ability_map",
    "spell_attack_bonus",
    "spell_save_dc",
    "spell_slots_for",
    "spell_slots_for_class",
    "validate_point_buy",
    "zone_distance",
]
