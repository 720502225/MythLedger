"""Call of Cthulhu 7e derived stats, skills, Luck/Push and growth helpers."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

from . import dice
from .models import CharacterState, ConditionState, InventoryItem
from .srd_data import get_catalog, get_occupation, get_skill

_COMPENDIUM_PATH = Path(__file__).resolve().parent / "data" / "coc7e_compendium.json"
_COMPENDIUM_CACHE: dict[str, Any] | None = None

ATTRIBUTE_KEYS = ("STR", "CON", "SIZ", "DEX", "APP", "INT", "POW", "EDU", "LUCK")

_ATTRIBUTE_ALIASES = {
    "STR": "STR", "STRENGTH": "STR", "力量": "STR",
    "CON": "CON", "CONSTITUTION": "CON", "体质": "CON",
    "SIZ": "SIZ", "SIZE": "SIZ", "体型": "SIZ",
    "DEX": "DEX", "DEXTERITY": "DEX", "敏捷": "DEX",
    "APP": "APP", "APPEARANCE": "APP", "外貌": "APP",
    "INT": "INT", "INTELLIGENCE": "INT", "智力": "INT",
    "POW": "POW", "POWER": "POW", "意志": "POW",
    "EDU": "EDU", "EDUCATION": "EDU", "教育": "EDU",
    "LUCK": "LUCK", "幸运": "LUCK",
}

_DB_TABLE = [
    (2, 64, "-2", -2), (65, 84, "-1", -1), (85, 124, "0", 0),
    (125, 164, "+1D4", 1), (165, 204, "+1D6", 2), (205, 284, "+2D6", 3),
    (285, 364, "+3D6", 4), (365, 444, "+4D6", 5), (445, 524, "+5D6", 6),
    (525, 604, "+6D6", 7),
]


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


# ---------------------------------------------------------------------------
# Compendium accessors (cached, always returned as deep copies)
# ---------------------------------------------------------------------------


def _load_compendium() -> dict[str, Any]:
    global _COMPENDIUM_CACHE
    if _COMPENDIUM_CACHE is not None:
        return _COMPENDIUM_CACHE
    data: dict[str, Any]
    try:
        with _COMPENDIUM_PATH.open("r", encoding="utf-8") as handle:
            loaded = json.load(handle)
        if not isinstance(loaded, dict):
            raise ValueError("compendium must be a JSON object")
        data = loaded
    except (OSError, json.JSONDecodeError, ValueError):
        data = get_catalog("coc7e")
    _COMPENDIUM_CACHE = data
    return data


def get_compendium() -> dict[str, Any]:
    """Return the full CoC 7e mechanics compendium (deep copy)."""

    return copy.deepcopy(_load_compendium())


def list_coc_skills() -> list[dict[str, Any]]:
    return get_compendium().get("skills", []) or []


def list_coc_occupations() -> list[dict[str, Any]]:
    return get_compendium().get("occupations", []) or []


def list_coc_weapons() -> list[dict[str, Any]]:
    return get_compendium().get("weapons", []) or []


def list_coc_rule_sections() -> list[dict[str, Any]]:
    return get_compendium().get("rule_sections", []) or []


def list_coc_items() -> list[dict[str, Any]]:
    return get_compendium().get("items", []) or []


def normalize_attribute(name: Any) -> str | None:
    return _ATTRIBUTE_ALIASES.get(str(name or "").strip().upper()) or _ATTRIBUTE_ALIASES.get(str(name or "").strip())


def resolve_skill(skill: Any) -> dict[str, Any] | None:
    """Resolve a CoC skill record by Chinese or English name."""

    if isinstance(skill, dict):
        return dict(skill)
    return get_skill(str(skill), "coc7e")


def skill_base(skill: Any, attributes: dict[str, Any] | None = None) -> int:
    """Effective base value (Dodge = DEX//2, Language (Own) = EDU)."""

    entry = resolve_skill(skill)
    if not entry:
        return 0
    attrs = attributes or {}
    base = _int(entry.get("base"), 0)
    base_attr = normalize_attribute(entry.get("base_attribute"))
    if base_attr:
        divisor = _int(entry.get("base_divisor"), 1) or 1
        return _int(attrs.get(base_attr), 50) // divisor
    return base


def skill_thresholds(skill_value: int) -> dict[str, int]:
    value = max(0, _int(skill_value))
    return {"extreme": value // 5, "hard": value // 2, "regular": value}


def get_skill_value(
    skills: dict[str, Any] | CharacterState | None,
    skill: Any,
    attributes: dict[str, Any] | None = None,
) -> int:
    """Read a skill value from a sheet, tolerating Chinese/English keys."""

    if isinstance(skills, CharacterState):
        attributes = attributes or skills.attributes
        mapping = skills.skills
    else:
        mapping = skills or {}
    entry = resolve_skill(skill)
    canonical_cn = entry.get("name") if entry else None
    canonical_en = entry.get("name_en") if entry else None
    raw = str(skill)
    candidates = {raw.lower(), raw}
    if canonical_cn:
        candidates.add(canonical_cn)
    if canonical_en:
        candidates.update({canonical_en.lower(), canonical_en})
    for key, value in mapping.items():
        if str(key).lower() in candidates or str(key) in candidates:
            return _int(value, 0)
    return skill_base(entry or skill, attributes)


def damage_bonus_build(strength: Any, size: Any) -> dict[str, Any]:
    total = _int(strength) + _int(size)
    for low, high, bonus, build in _DB_TABLE:
        if low <= total <= high:
            return {"total": total, "damage_bonus": bonus, "build": build}
    if total > 604:
        extra = (total - 525) // 80
        return {"total": total, "damage_bonus": f"+{6 + extra}D6", "build": 7 + extra}
    return {"total": total, "damage_bonus": "-2", "build": -2}


def movement(dex: Any, strength: Any, size: Any) -> int:
    dex, strength, size = _int(dex, 50), _int(strength, 50), _int(size, 50)
    if dex < size and strength < size:
        return 7
    if strength > size and dex > size:
        return 9
    return 8


def derived_hp(con: Any, siz: Any) -> int:
    return max(1, (_int(con) + _int(siz)) // 10)


def derived_san(pow_value: Any) -> int:
    return max(0, _int(pow_value))


def derived_mp(pow_value: Any) -> int:
    return max(0, _int(pow_value) // 5)


def derive_stats(payload: dict[str, Any]) -> dict[str, Any]:
    """Pure CoC derived statistics without building the full sheet."""

    data = _as_dict(payload)
    raw_attrs = _as_dict(data.get("attributes"))
    attrs = {
        key: max(1, min(99, _int(raw_attrs.get(key, data.get(key)), 50)))
        for key in ATTRIBUTE_KEYS[:-1]
    }
    attrs["LUCK"] = max(0, min(99, _int(raw_attrs.get("LUCK", data.get("luck", 50)), 50)))
    db = damage_bonus_build(attrs["STR"], attrs["SIZ"])
    return {
        "attributes": attrs,
        "hp": derived_hp(attrs["CON"], attrs["SIZ"]),
        "san": derived_san(attrs["POW"]),
        "mp": derived_mp(attrs["POW"]),
        "luck": attrs["LUCK"],
        "mov": movement(attrs["DEX"], attrs["STR"], attrs["SIZ"]),
        "damage_bonus": db["damage_bonus"],
        "build": db["build"],
        "db_total": db["total"],
    }


def _deduct_across_attributes(attrs: dict[str, int], keys: tuple[str, ...], amount: int) -> dict[str, int]:
    """Spread an age physical penalty across the chosen characteristics (floor 5)."""

    deducted = {key: 0 for key in keys}
    remaining = max(0, int(amount))
    while remaining > 0:
        progressed = False
        for key in keys:
            if remaining <= 0:
                break
            current = _int(attrs.get(key), 50)
            if current > 5:
                attrs[key] = current - 1
                deducted[key] += 1
                remaining -= 1
                progressed = True
        if not progressed:
            break
    return deducted


def apply_coc_age_modifiers(
    attributes: dict[str, Any],
    age: Any,
    *,
    mov: int | None = None,
    seed: int | None = None,
) -> dict[str, Any]:
    """Apply official CoC 7e investigator age modifiers (ages 15-89)."""

    attrs = {
        key: max(1, min(99, _int(attributes.get(key), 50)))
        for key in ATTRIBUTE_KEYS[:-1]
    }
    attrs["LUCK"] = max(0, min(99, _int(attributes.get("LUCK"), 50)))
    age_val = max(15, min(89, _int(age, 25)))
    rng = dice.make_rng(seed)

    bracket = "20-39"
    edu_checks_count = 0
    physical_penalty = 0
    physical_keys: tuple[str, ...] = ("STR", "CON", "DEX")
    app_penalty = 0
    mov_penalty = 0
    edu_penalty = 0
    reroll_luck = False

    if age_val <= 19:
        bracket = "15-19"
        physical_penalty = 5
        physical_keys = ("STR", "SIZ")
        edu_penalty = 5
        reroll_luck = True
    elif age_val <= 39:
        bracket = "20-39"
        edu_checks_count = 1
    elif age_val <= 49:
        bracket = "40-49"
        edu_checks_count = 2
        physical_penalty = 5
        app_penalty = 5
        mov_penalty = 1
    elif age_val <= 59:
        bracket = "50-59"
        edu_checks_count = 3
        physical_penalty = 10
        app_penalty = 10
        mov_penalty = 2
    elif age_val <= 69:
        bracket = "60-69"
        edu_checks_count = 4
        physical_penalty = 20
        app_penalty = 15
        mov_penalty = 3
    elif age_val <= 79:
        bracket = "70-79"
        edu_checks_count = 4
        physical_penalty = 40
        app_penalty = 20
        mov_penalty = 4
    else:
        bracket = "80-89"
        edu_checks_count = 4
        physical_penalty = 80
        app_penalty = 25
        mov_penalty = 5

    notes: list[str] = []
    physical_deducted: dict[str, int] = {}
    if physical_penalty > 0:
        physical_deducted = _deduct_across_attributes(attrs, physical_keys, physical_penalty)
        notes.append(f"年龄段 {bracket}：身体属性共减 {sum(physical_deducted.values())} 点（{physical_deducted}）")
    if edu_penalty > 0:
        before_edu = attrs["EDU"]
        attrs["EDU"] = max(5, before_edu - edu_penalty)
        notes.append(f"青年期 EDU -{before_edu - attrs['EDU']}")
    if app_penalty > 0:
        before_app = attrs["APP"]
        attrs["APP"] = max(5, before_app - app_penalty)
        notes.append(f"外貌 APP -{before_app - attrs['APP']}")

    edu_checks: list[dict[str, Any]] = []
    edu_gain = 0
    for _ in range(edu_checks_count):
        roll_100 = rng.randint(1, 100)
        improved = roll_100 > attrs["EDU"] and attrs["EDU"] < 99
        gain = rng.randint(1, 10) if improved else 0
        before = attrs["EDU"]
        attrs["EDU"] = min(99, before + gain)
        actual_gain = attrs["EDU"] - before
        edu_gain += actual_gain
        edu_checks.append({
            "roll": roll_100,
            "edu_before": before,
            "improved": bool(improved),
            "gain": actual_gain,
            "edu_after": attrs["EDU"],
        })
    if edu_checks:
        notes.append(f"教育增强检定 {edu_checks_count} 次，共提升 EDU +{edu_gain}")

    luck_reroll: dict[str, Any] | None = None
    if reroll_luck:
        second_roll = (rng.randint(1, 6) + rng.randint(1, 6) + rng.randint(1, 6)) * 5
        before_luck = attrs["LUCK"]
        attrs["LUCK"] = max(before_luck, second_roll)
        luck_reroll = {"initial": before_luck, "second": second_roll, "kept": attrs["LUCK"]}
        notes.append(f"15-19 岁幸运重掷取高：{before_luck} vs {second_roll} -> {attrs['LUCK']}")

    base_mov = mov if mov is not None else movement(attrs["DEX"], attrs["STR"], attrs["SIZ"])
    final_mov = max(1, int(base_mov) - mov_penalty)
    if mov_penalty > 0:
        notes.append(f"移动速度 MOV -{mov_penalty}（{base_mov} -> {final_mov}）")

    return {
        "age": age_val,
        "bracket": bracket,
        "attributes": attrs,
        "mov": final_mov,
        "mov_penalty": mov_penalty,
        "app_penalty": app_penalty,
        "edu_penalty": edu_penalty,
        "edu_checks": edu_checks,
        "edu_gain": edu_gain,
        "physical_deduction": physical_deducted,
        "luck_reroll": luck_reroll,
        "notes": notes,
    }


def _normalize_inventory(raw_items: Any) -> list[dict[str, Any]]:
    if not raw_items:
        return []
    if isinstance(raw_items, (str, dict)):
        raw_items = [raw_items]
    result: list[dict[str, Any]] = []
    for raw in raw_items:
        if isinstance(raw, InventoryItem):
            result.append(raw.model_dump(mode="json"))
            continue
        if isinstance(raw, str):
            catalog_item = None
            try:  # local import avoids a cycle at module import time
                from .srd_data import get_item
                catalog_item = get_item(raw, "coc7e")
            except Exception:  # pragma: no cover - defensive
                catalog_item = None
            if catalog_item:
                result.append({
                    "item_id": catalog_item.get("id", raw),
                    "name": catalog_item.get("name", raw),
                    "description": catalog_item.get("description", ""),
                    "quantity": 1,
                    "item_type": catalog_item.get("item_type", catalog_item.get("category", "misc")),
                    "effects": catalog_item.get("effects", {}) or {},
                    "consumable": bool(catalog_item.get("consumable", False)),
                    "charges": catalog_item.get("charges"),
                })
            else:
                result.append({"item_id": raw, "name": raw, "quantity": 1})
            continue
        if isinstance(raw, dict):
            item = dict(raw)
            item_id = item.get("item_id") or item.get("id") or ""
            item.setdefault("item_id", item_id)
            item.setdefault("name", item.get("name") or item_id)
            item.setdefault("quantity", _int(item.get("quantity"), 1) or 1)
            item.setdefault("item_type", item.get("item_type") or item.get("category") or "misc")
            item.setdefault("effects", item.get("effects") or {})
            item.setdefault("consumable", bool(item.get("consumable", False)))
            result.append(item)
    return result


def _match_occupation(payload: dict[str, Any]) -> dict[str, Any] | None:
    raw = payload.get("occupation") or payload.get("class_or_occupation") or payload.get("occupation_id")
    if isinstance(raw, dict):
        return dict(raw)
    if not raw:
        return None
    found = get_occupation(str(raw))
    if found:
        return found
    for entry in get_catalog("coc7e").get("occupations", []) or []:
        for field in ("name", "name_en", "occupation_id"):
            if str(entry.get(field, "")).lower() == str(raw).strip().lower():
                return dict(entry)
    return None


def derive_coc7e(payload: dict[str, Any]) -> dict[str, Any]:
    """Build a full CharacterState-shaped CoC 7e sheet from a partial payload."""

    data = _as_dict(payload)
    catalog = get_catalog("coc7e")
    occupation = _match_occupation(data)
    suggested = _as_dict((occupation or {}).get("suggested_attributes"))
    raw_attrs = _as_dict(data.get("attributes"))

    attributes: dict[str, int] = {}
    for key in ATTRIBUTE_KEYS[:-1]:
        value = raw_attrs.get(key, data.get(key, suggested.get(key, 50)))
        attributes[key] = max(1, min(99, _int(value, 50)))
    luck_value = raw_attrs.get("LUCK", data.get("luck", suggested.get("LUCK", 50)))
    attributes["LUCK"] = max(0, min(99, _int(luck_value, 50)))
    raw_age = data.get("age")
    age_value: int | None = None
    age_modifiers: dict[str, Any] | None = None
    if raw_age not in (None, ""):
        age_value = max(15, min(89, _int(raw_age, 25)))
        if bool(data.get("apply_age_modifiers", True)):
            age_modifiers = apply_coc_age_modifiers(
                attributes,
                age_value,
                seed=data.get("age_seed"),
            )
            attributes = dict(age_modifiers["attributes"])
    stats = derive_stats({"attributes": attributes})
    if age_modifiers is not None:
        stats["mov"] = age_modifiers["mov"]

    base_skills: dict[str, int] = {}
    for entry in catalog.get("skills", []) or []:
        base_skills[entry["name"]] = skill_base(entry, attributes)

    explicit = data.get("skills")
    explicit_map: dict[str, int] = {}
    if isinstance(explicit, dict):
        for raw_name, raw_value in explicit.items():
            entry = resolve_skill(raw_name)
            canonical = entry.get("name") if entry else str(raw_name)
            try:
                value = _int(raw_value, base_skills.get(canonical, 0))
            except (TypeError, ValueError):
                value = base_skills.get(canonical, 0)
            explicit_map[canonical] = max(base_skills.get(canonical, 0), min(99, int(value)))
    elif isinstance(explicit, (list, tuple)):
        for raw_name in explicit:
            entry = resolve_skill(raw_name)
            if entry:
                explicit_map[entry["name"]] = base_skills.get(entry["name"], 0)

    final_skills = dict(base_skills)
    # Explicit sheet skills are authoritative; only auto-apply the occupation
    # template allocation when the payload did not provide any skills (or the
    # caller explicitly asks for it).
    apply_occupation = bool(data.get("apply_occupation_skills", not bool(explicit_map)))
    if occupation and apply_occupation:
        for raw_name, points in (occupation.get("occupation_skills") or {}).items():
            entry = resolve_skill(raw_name)
            if not entry:
                continue
            canonical = entry["name"]
            final_skills[canonical] = min(99, base_skills.get(canonical, 0) + max(0, _int(points)))
    final_skills.update(explicit_map)

    if occupation:
        credit = final_skills.get("信用评级", 0)
        credit_range = occupation.get("credit_rating") or [0, 0]
        minimum_credit = _int(credit_range[0], 0) if len(credit_range) > 0 else 0
        if credit < minimum_credit and explicit_map.get("信用评级") is None:
            final_skills["信用评级"] = minimum_credit

    max_hp = max(1, _int(data.get("max_hp"), stats["hp"]))
    hp = max(0, min(max_hp, _int(data.get("hp"), max_hp)))
    max_san = max(0, _int(data.get("max_san"), stats["san"]))
    san = max(0, min(max_san, _int(data.get("san"), max_san)))
    max_mp = max(0, _int(data.get("max_mp"), stats["mp"]))
    mp = max(0, min(max_mp, _int(data.get("mp"), max_mp)))
    luck = max(0, min(99, _int(data.get("luck", stats["luck"]), stats["luck"])))

    budget = None
    basis = (occupation or {}).get("skill_points_basis") or {}
    if basis:
        basis_attrs = basis.get("attributes") or []
        multiplier = _int(basis.get("multiplier"), 1)
        budget = sum(attributes.get(normalize_attribute(a) or "", 0) for a in basis_attrs) * multiplier
    spent = sum(max(0, value - base_skills.get(name, 0)) for name, value in final_skills.items())
    warnings: list[str] = []
    if budget and spent > budget * 1.5:
        warnings.append(f"技能点分配 {spent} 明显超出职业预算 {budget}")
    total_attrs = sum(attributes.get(k, 0) for k in ATTRIBUTE_KEYS if k != "LUCK")
    if total_attrs < 400 or total_attrs > 720:
        warnings.append("属性总和不在常见调查员范围（约 400-720）")

    skill_thresholds_map = {name: skill_thresholds(value) for name, value in final_skills.items()}
    db = damage_bonus_build(attributes["STR"], attributes["SIZ"])
    mov = age_modifiers["mov"] if age_modifiers is not None else movement(attributes["DEX"], attributes["STR"], attributes["SIZ"])
    occupation_name = (occupation or {}).get("name") or data.get("occupation") or data.get("class_or_occupation")

    sheet = CharacterState(
        actor_id=str(data.get("actor_id") or "player"),
        name=str(data.get("name") or data.get("character_name") or "无名调查员"),
        ruleset="coc7e",
        occupation=str(occupation_name) if occupation_name else None,
        class_name=None,
        race=str(data.get("race")) if data.get("race") else None,
        age=age_value,
        level=1,
        attributes=attributes,
        skills=final_skills,
        hp=hp,
        max_hp=max_hp,
        san=san,
        max_san=max_san,
        mp=mp,
        max_mp=max_mp,
        luck=luck,
        gold=max(0, _int(data.get("gold"), 20)),
        temp_hp=max(0, _int(data.get("temp_hp"), 0)),
        ac=max(0, _int(data.get("ac"), 0)) or None,
        armor=max(0, _int(data.get("armor"), 0)),
        speed=_int(data.get("speed"), mov),
        initiative=_int(data.get("initiative"), attributes["DEX"] // 2),
        inventory=_normalize_inventory(data.get("inventory") or data.get("equipment") or data.get("items")),
        conditions=[ConditionState.model_validate(c) if isinstance(c, dict) else c
                    for c in (data.get("conditions") or []) if isinstance(c, (dict, ConditionState))],
        status=str(data.get("status") or "alive"),
        zone=str(data.get("zone") or "mid"),
        concentration=data.get("concentration"),
        known_spells=[str(s) for s in (data.get("known_spells") or data.get("spells") or [])],
        notes=str(data.get("notes") or (occupation or {}).get("description") or ""),
    )
    result = sheet.model_dump(mode="json")
    result.update({
        "damage_bonus": db["damage_bonus"],
        "build": db["build"],
        "mov": mov,
        "age_modifiers": age_modifiers,
        "skill_thresholds": skill_thresholds_map,
        "derived": {
            "hp_formula": "(CON+SIZ)//10", "san_formula": "POW", "mp_formula": "POW//5",
            "mov": mov, "damage_bonus": db["damage_bonus"], "build": db["build"],
        },
        "db_total": db["total"],
        "occupation_template": occupation,
        "skill_points_budget": budget,
        "skill_points_spent": spent,
        "warnings": warnings,
    })
    return result


def resolve_skill_target(skill: Any, actor: CharacterState | dict[str, Any] | None) -> dict[str, Any] | None:
    """Resolve a CoC check target from an actor sheet (skill or characteristic).

    CoC 7e characteristics live on the 1-100 percentile scale, so a raw STR
    check uses the STR value directly.  An explicit sheet entry (for example a
    companion's ``skills["力量"] = 65``) takes precedence over the raw
    characteristic lookup.
    """

    data = _as_dict(actor)
    attributes = _as_dict(data.get("attributes"))
    skills = _as_dict(data.get("skills"))
    raw = str(skill or "").strip()
    if raw.lower() in {"san", "sanity", "理智", "san值"}:
        return {"skill": "SAN", "target": max(0, _int(data.get("san"), 0)), "type": "san"}
    entry = resolve_skill(raw)
    if entry:
        value = get_skill_value(skills, entry, attributes)
        return {"skill": entry["name"], "target": value, "type": "skill", "name_en": entry.get("name_en")}
    for key, value in skills.items():
        if str(key).strip().lower() == raw.lower():
            return {"skill": str(key), "target": _int(value), "type": "skill"}
    attr = normalize_attribute(raw)
    if attr:
        if attr == "LUCK":
            return {"skill": "幸运", "target": max(0, _int(data.get("luck"), _int(attributes.get("LUCK"), 50))), "type": "luck"}
        return {"skill": attr, "target": max(0, _int(attributes.get(attr), 50)), "type": "attribute"}
    return None


# ---------------------------------------------------------------------------
# Luck spend / Push roll (reaction gate helpers)
# ---------------------------------------------------------------------------


def luck_spend_cost(roll: Any, target: Any) -> int:
    """Exact Luck points required to convert a failure into a success."""

    return max(0, _int(roll) - _int(target))


def luck_spend_eligibility(
    roll: Any,
    target: Any,
    luck: Any,
    *,
    tier: str | None = None,
    is_hidden: bool = False,
) -> dict[str, Any]:
    roll, target, luck = _int(roll), _int(target), _int(luck)
    effective_tier = tier or dice.coc_tier(roll, target)
    cost = luck_spend_cost(roll, target)
    eligible = (
        effective_tier == "fail"
        and not is_hidden
        and cost > 0
        and luck >= cost
    )
    reason = ""
    if is_hidden:
        reason = "隐藏检定不可花费幸运"
    elif effective_tier == "fumble":
        reason = "大失败不可花费幸运"
    elif effective_tier != "fail":
        reason = "只有普通失败可以花费幸运"
    elif cost <= 0:
        reason = "该检定无需幸运补足"
    elif luck < cost:
        reason = f"幸运不足（需要 {cost}，当前 {luck}）"
    return {
        "eligible": eligible,
        "cost": cost,
        "tier": effective_tier,
        "luck": luck,
        "roll": roll,
        "target": target,
        "reason": reason,
    }


def can_spend_luck(
    roll: Any,
    target: Any,
    luck: Any,
    *,
    tier: str | None = None,
    is_hidden: bool = False,
) -> bool:
    return bool(luck_spend_eligibility(roll, target, luck, tier=tier, is_hidden=is_hidden)["eligible"])


def spend_luck(
    character: CharacterState | dict[str, Any],
    roll: Any,
    target: Any,
    *,
    tier: str | None = None,
    is_hidden: bool = False,
) -> dict[str, Any]:
    """Spend exactly ``roll - target`` Luck; only ordinary visible failures."""

    is_model = isinstance(character, CharacterState)
    current_luck = (_int(getattr(character, "luck", 0), 0) if is_model
                    else _int(_as_dict(character).get("luck"), 0))
    check = luck_spend_eligibility(roll, target, current_luck, tier=tier, is_hidden=is_hidden)
    if not check["eligible"]:
        return {"ok": False, "spent": 0, "luck_before": current_luck,
                "luck_after": current_luck, "reason": check["reason"], "check": check}
    new_luck = current_luck - check["cost"]
    if is_model:
        character.luck = new_luck
    else:
        character["luck"] = new_luck
    return {
        "ok": True,
        "spent": check["cost"],
        "luck_before": current_luck,
        "luck_after": new_luck,
        "converted": True,
        "success": True,
        "original_tier": check["tier"],
        "tier": "luck_spent",
        "roll": check["roll"],
        "target": check["target"],
        "reason": "",
    }


def build_pending_reaction(
    turn_number: int,
    roll: Any,
    target: Any,
    luck: Any,
    *,
    skill: str | None = None,
    tier: str | None = None,
    is_hidden: bool = False,
    can_push: bool | None = None,
    stash: dict[str, Any] | None = None,
) -> dict[str, Any]:
    check = luck_spend_eligibility(roll, target, luck, tier=tier, is_hidden=is_hidden)
    if can_push is None:
        can_push = push_eligible(check["tier"], is_hidden=is_hidden)
    cost = check["cost"]
    prompt = (
        f"检定差 {cost} 点失败！是否花费 {cost} 点幸运值强行成功，或孤注一掷再赌一次？"
        if check["eligible"] and can_push
        else (f"检定差 {cost} 点失败，是否花费 {cost} 点幸运值强行成功？" if check["eligible"]
              else "检定失败。是否孤注一掷再赌一次？" if can_push else "检定失败。")
    )
    payload = dict(stash or {})
    payload.setdefault("tier", check["tier"])
    payload.setdefault("is_hidden", is_hidden)
    return {
        "kind": "coc_luck_push",
        "turn_number": _int(turn_number, 0),
        "skill": skill,
        "roll": _int(roll),
        "target": _int(target),
        "luck_cost": cost,
        "can_push": bool(can_push),
        "prompt": prompt,
        "stash": payload,
    }


def push_eligible(tier: str | None, *, already_pushed: bool = False, is_hidden: bool = False) -> bool:
    """A failed visible roll may be pushed once; fumbles cannot be pushed."""

    return bool(tier == "fail" and not already_pushed and not is_hidden)


def push_roll(
    skill: Any,
    actor: CharacterState | dict[str, Any] | None = None,
    *,
    bonus_penalty: int = 0,
    seed: int | None = None,
    actor_id: str = "player",
) -> dict[str, Any] | None:
    if actor is not None:
        resolved = resolve_skill_target(skill, actor)
        if resolved is None:
            return None
        target = resolved["target"]
        canonical = resolved["skill"]
    else:
        target = _int(skill)
        canonical = str(skill)
    result = dice.roll_d100_coc(target, bonus_penalty=bonus_penalty, seed=seed)
    result["skill"] = canonical
    result["actor_id"] = actor_id
    result["label"] = (result.get("label") + " " if result.get("label") else "") + "孤注一掷"
    result.setdefault("details", {})["pushed"] = True
    return result


# ---------------------------------------------------------------------------
# Sanity checks, temporary madness
# ---------------------------------------------------------------------------


def parse_san_loss(expr: Any) -> tuple[str, str]:
    """Parse ``"1/1D6"`` into (success_loss, failure_loss)."""

    text = str(expr if expr is not None else "0").strip().replace(" ", "")
    if "/" in text:
        parts = text.split("/", 1)
        return (parts[0] or "0"), (parts[1] or "0")
    return "0", (text or "0")


def roll_san_loss(expr: Any, seed: int | None = None) -> dict[str, Any]:
    """Roll a SAN loss expression.  A ``a/b`` expression uses the failure part."""

    _, failure = parse_san_loss(expr)
    expression = failure or "0"
    try:
        result = dice.roll_expression(expression, seed=seed)
    except ValueError:
        result = dice.roll_expression("0", seed=seed)
    return {"expression": expression, "total": _int(result["total"]), "rolls": list(result["rolls"]),
            "details": result.get("details", {})}


def temporary_madness_trigger(total_loss: Any) -> bool:
    return _int(total_loss) >= 5


def temporary_madness_condition(total_loss: Any) -> ConditionState | None:
    if not temporary_madness_trigger(total_loss):
        return None
    return ConditionState(condition="临时疯狂", duration_turns=10,
                          requires_concentration=False, source_actor_id=None)


def _max_expression_value(expr: Any) -> int:
    """Compute the maximum possible roll of a dice expression (for CoC SAN fumbles)."""

    text = str(expr or "0").strip().replace(" ", "")
    if not text:
        return 0
    if re.fullmatch(r"[+-]?\d+", text):
        return max(0, int(text))
    total = 0
    pos = 0
    for match in re.finditer(r"([+-]?)(?:(\d*)[dD](\d+)|(\d+))", text):
        if match.start() != pos:
            return max(0, _int(dice.roll_expression(text, seed=0)["total"]))
        pos = match.end()
        sign = -1 if match.group(1) == "-" else 1
        if match.group(3) is not None:
            count = int(match.group(2) or "1")
            sides = int(match.group(3))
            total += sign * (count * sides if sign > 0 else count)
        else:
            total += sign * int(match.group(4))
    return max(0, total)


def san_check(
    current_san: Any,
    *,
    success_loss: Any = "0",
    failure_loss: Any = "1D4",
    bonus_penalty: int = 0,
    seed: int | None = None,
) -> dict[str, Any]:
    """Roll a SAN check and the appropriate loss; fumble takes max failure loss."""

    san = max(0, _int(current_san))
    roll = dice.roll_d100_coc(san, bonus_penalty=bonus_penalty, seed=seed)
    fumble_max = roll["tier"] == "fumble"
    if fumble_max:
        _, fail_expr = parse_san_loss(failure_loss)
        max_loss = _max_expression_value(fail_expr)
        loss = {"expression": fail_expr or "0", "total": max_loss, "rolls": [max_loss] if max_loss else []}
    else:
        loss_expr = success_loss if roll["success"] else failure_loss
        loss_seed = (seed + 1) if isinstance(seed, int) else None
        loss = roll_san_loss(loss_expr, seed=loss_seed)
    return {
        "roll": roll,
        "success": bool(roll["success"]),
        "fumble_max_loss": bool(fumble_max),
        "loss_expression": loss["expression"],
        "loss": loss["total"],
        "loss_rolls": loss["rolls"],
        "temporary_madness": temporary_madness_trigger(loss["total"]),
        "threshold": 5,
        "san_before": san,
    }


# ---------------------------------------------------------------------------
# Damage, opposed combat, firearm malfunction and madness helpers
# ---------------------------------------------------------------------------

_GRADE_ORDER = ("fumble", "fail", "regular", "hard", "extreme", "critical")
_GRADE_RANK = {grade: index for index, grade in enumerate(_GRADE_ORDER)}
_TIER_ALIASES = {
    "critical": "critical", "大成功": "critical",
    "extreme": "extreme", "极难": "extreme", "极难成功": "extreme",
    "hard": "hard", "困难": "hard", "困难成功": "hard",
    "regular": "regular", "普通": "regular", "普通成功": "regular", "成功": "regular",
    "fail": "fail", "failure": "fail", "失败": "fail",
    "fumble": "fumble", "大失败": "fumble",
}


def _character_get(character: Any, field: str, default: Any = None) -> Any:
    if isinstance(character, dict):
        return character.get(field, default)
    return getattr(character, field, default)


def _character_set(character: Any, field: str, value: Any) -> None:
    if isinstance(character, dict):
        character[field] = value
    elif hasattr(character, field):
        setattr(character, field, value)


def _character_condition_names(character: Any) -> list[str]:
    raw = _character_get(character, "conditions", []) or []
    names: list[str] = []
    for entry in raw:
        if isinstance(entry, str):
            names.append(entry)
        elif isinstance(entry, dict):
            names.append(str(entry.get("condition") or ""))
        else:
            names.append(str(getattr(entry, "condition", "") or ""))
    return [name for name in names if name]


def _character_add_condition(character: Any, condition: str) -> bool:
    if condition in _character_condition_names(character):
        return False
    if isinstance(character, dict):
        conditions = character.get("conditions")
        if not isinstance(conditions, list):
            conditions = []
            character["conditions"] = conditions
        conditions.append({
            "condition": condition,
            "duration_turns": None,
            "requires_concentration": False,
            "source_actor_id": None,
        })
        return True
    conditions_attr = getattr(character, "conditions", None)
    if isinstance(conditions_attr, list):
        conditions_attr.append(ConditionState(condition=condition))
        return True
    return False


def apply_coc_damage(
    character: CharacterState | dict[str, Any],
    raw_damage: Any,
    armor: Any = 0,
    impale: bool = False,
    *,
    weapon_max_damage: Any = None,
    strict_dying: bool = False,
    con_check_seed: int | None = None,
) -> dict[str, Any]:
    """Apply CoC damage with armor, impale, major wound, CON check and dying rules.

    ``impale`` adds either the supplied weapon maximum damage or a second
    copy of the raw damage (the classic doubled impale).  ``armor`` absorbs
    damage before it is applied to hit points.  When ``strict_dying=True``
    (authentic CoC 7e), reaching 0 HP without a major wound causes
    unconsciousness rather than dying.
    """

    raw = max(0, _int(raw_damage))
    max_damage = _int(weapon_max_damage) if weapon_max_damage is not None else None
    impale_bonus = 0
    if impale:
        impale_bonus = max(0, max_damage) if max_damage is not None else raw
    effective_raw = raw + impale_bonus
    armor_value = max(0, _int(armor))
    armor_absorbed = min(armor_value, effective_raw)
    effective_damage = max(0, effective_raw - armor_absorbed)

    hp_before = max(0, _int(_character_get(character, "hp", 0)))
    max_hp = max(0, _int(_character_get(character, "max_hp", 0)))
    if max_hp <= 0:
        max_hp = max(1, hp_before)
    hp_after = max(0, hp_before - effective_damage)

    had_major_wound = "重伤" in _character_condition_names(character)
    major_wound = effective_damage >= max_hp // 2 and effective_damage > 0
    has_major_wound = major_wound or had_major_wound
    instant_death = effective_damage >= max_hp
    if strict_dying:
        dying = hp_after == 0 and has_major_wound and not instant_death
    else:
        dying = hp_after == 0 and not instant_death
    unconscious = hp_after == 0

    con_check: dict[str, Any] | None = None
    if major_wound and hp_after > 0 and not instant_death:
        attrs = _as_dict(_character_get(character, "attributes", {}))
        con_val = max(1, _int(attrs.get("CON"), 50))
        con_check = dice.roll_d100_coc(con_val, seed=con_check_seed)
        if not con_check["success"]:
            unconscious = True

    status_before = str(_character_get(character, "status", "alive") or "alive")
    status = status_before
    if instant_death:
        status = "dead"
    elif dying:
        status = "dying"
    elif unconscious:
        status = "unconscious"

    _character_set(character, "hp", hp_after)
    _character_set(character, "status", status)
    new_conditions: list[str] = []
    if major_wound and _character_add_condition(character, "重伤"):
        new_conditions.append("重伤")

    return {
        "raw_damage": raw,
        "impale": bool(impale),
        "armor": armor_value,
        "armor_absorbed": armor_absorbed,
        "effective_damage": effective_damage,
        "hp_before": hp_before,
        "hp_after": hp_after,
        "max_hp": max_hp,
        "major_wound": bool(major_wound),
        "has_major_wound": bool(has_major_wound),
        "dying": bool(dying),
        "instant_death": bool(instant_death),
        "unconscious": bool(unconscious),
        "con_check": con_check,
        "strict_dying": bool(strict_dying),
        "status": status,
        "conditions": new_conditions,
        "impale_bonus": impale_bonus,
    }


def _normalize_opposed_tier(value: Any) -> str:
    text = str(value or "").strip()
    return _TIER_ALIASES.get(text, _TIER_ALIASES.get(text.lower(), "regular"))


def _opposed_input(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        data = dict(raw)
    else:
        data = {"total": raw}
    total_raw = data.get("total")
    if total_raw is None:
        total_raw = data.get("kept")
    if total_raw is None:
        total_raw = data.get("roll")
    if isinstance(total_raw, dict):
        total_raw = total_raw.get("total")
    total = _int(total_raw, 0)
    target_raw = data.get("target", data.get("target_value", data.get("skill_value")))
    if target_raw is None and isinstance(data.get("skill"), (int, float)):
        target_raw = data.get("skill")
    target = _int(target_raw) if target_raw is not None else None
    bonus_values: list[int] = []
    for key in ("bonus_rolls", "bonus_roll", "bonus_die", "bonus_roll_value"):
        value = data.get(key)
        if isinstance(value, (list, tuple, set)):
            bonus_values.extend(_int(item) for item in value if _int(item) > 0)
        elif value is not None:
            bonus_values.append(_int(value))
    return {
        "total": total,
        "target": target,
        "tier": data.get("tier"),
        "success": data.get("success"),
        "bonus_values": [value for value in bonus_values if 1 <= value <= 100],
    }


def _opposed_tier(parsed: dict[str, Any]) -> str:
    target = parsed.get("target")
    if target is not None and target > 0:
        return dice.coc_tier(parsed["total"], target)
    if parsed.get("tier"):
        return _normalize_opposed_tier(parsed["tier"])
    if parsed.get("success") is not None:
        return "regular" if parsed["success"] else "fail"
    total = parsed["total"]
    if total == 1:
        return "critical"
    if total == 100:
        return "fumble"
    if 1 <= total <= 100:
        return "regular"
    return "fail"


def _improve_grade(grade: str) -> str:
    index = min(len(_GRADE_ORDER) - 1, _GRADE_RANK.get(grade, 1) + 1)
    return _GRADE_ORDER[index]


def resolve_coc_opposed_combat(
    attacker_roll: Any,
    defender_roll: Any,
    defense_mode: str = "fight_back",
    outnumbering_bonus: bool = False,
    *,
    seed: int | None = None,
) -> dict[str, Any]:
    """Resolve a CoC 7e melee opposed roll against Fight Back or Dodge.

    Authentic CoC 7e rules:
    - Higher success level wins (critical > extreme > hard > regular > fail > fumble).
    - On equal success levels (both succeeded): **Dodge wins ties** (defender avoids),
      while **Fight Back loses ties** (attacker hits).
    - If neither side succeeds (both fail/fumble), no hit lands.
    - ``outnumbering_bonus`` grants the attacker a bonus die (lowest of supplied
      extra d100 rolls, or a rolled bonus tens die when target is known).
    """

    mode_text = str(defense_mode or "fight_back").strip().lower()
    if mode_text in {"fight_back", "fight back", "fightback", "counter", "反击", "格斗反击"}:
        mode = "fight_back"
    elif mode_text in {"dodge", "闪避", "躲避"}:
        mode = "dodge"
    else:
        raise ValueError("defense_mode must be 'fight_back' or 'dodge'")

    attacker = _opposed_input(attacker_roll)
    defender = _opposed_input(defender_roll)
    attacker_tier = _opposed_tier(attacker)
    defender_tier = _opposed_tier(defender)
    attacker_total = attacker["total"]
    defender_total = defender["total"]

    outnumbering_applied = False
    if outnumbering_bonus:
        outnumbering_applied = True
        if attacker["bonus_values"]:
            best = min([attacker_total] + attacker["bonus_values"])
            attacker_total = best
            if attacker["target"] is not None and attacker["target"] > 0:
                attacker_tier = dice.coc_tier(best, attacker["target"])
        elif attacker["target"] is not None and attacker["target"] > 0 and 1 <= attacker_total <= 100:
            rng = dice.make_rng(seed)
            units = attacker_total % 10
            extra_tens = rng.randint(0, 9)
            bonus_roll = 100 if (extra_tens == 0 and units == 0) else (extra_tens * 10 + units)
            best = min(attacker_total, bonus_roll)
            attacker_total = best
            attacker_tier = dice.coc_tier(best, attacker["target"])
        else:
            attacker_tier = _improve_grade(attacker_tier)

    attacker_rank = _GRADE_RANK.get(attacker_tier, 1)
    defender_rank = _GRADE_RANK.get(defender_tier, 1)
    attacker_succeeded = attacker_rank >= 2
    defender_succeeded = defender_rank >= 2

    if not attacker_succeeded and not defender_succeeded:
        winner = "defender"
    elif attacker_rank > defender_rank:
        winner = "attacker"
    elif defender_rank > attacker_rank:
        winner = "defender"
    else:
        # Equal success level (both succeeded): CoC 7e Dodge wins ties; Fight Back loses ties.
        winner = "defender" if mode == "dodge" else "attacker"

    damage_eligible = winner == "attacker" and attacker_succeeded
    counter_eligible = winner == "defender" and mode == "fight_back" and defender_succeeded
    winner_label = {"attacker": "攻击方得手", "defender": "防守方化解"}[winner]
    note = (
        f"攻击方 {attacker_tier}（{attacker_total}）对防守方 {defender_tier}"
        f"（{defender_total}），{winner_label}。"
    )
    if mode == "dodge":
        note += "防守方选择闪避（同级成功时闪避方胜出）。"
    else:
        note += "防守方选择反击（同级成功时攻击方胜出；防守方更高等级成功可反击）。"
    if outnumbering_bonus:
        note += "寡不敌众：攻击方获得一枚奖励骰。"
    return {
        "winner": winner,
        "defense_mode": mode,
        "attacker_tier": attacker_tier,
        "defender_tier": defender_tier,
        "attacker_total": attacker_total,
        "defender_total": defender_total,
        "damage_eligible": bool(damage_eligible),
        "counter_eligible": bool(counter_eligible),
        "outnumbering_bonus": bool(outnumbering_bonus),
        "outnumbering_applied": outnumbering_applied,
        "note": note,
    }


def check_firearm_malfunction(roll_value: Any, malfunction: Any = 100) -> dict[str, Any]:
    """Check a CoC firearm attack roll against the weapon's malfunction value."""

    roll = _int(roll_value)
    if malfunction is None:
        malfunction_value = None
        malfunctioned = False
    else:
        malfunction_value = _int(malfunction)
        malfunctioned = malfunction_value > 0 and roll >= malfunction_value
    if malfunction_value is None:
        note = "该武器没有故障值，不会卡壳。"
    elif not malfunctioned:
        note = f"攻击骰 {roll} 未达到故障值 {malfunction_value}，武器正常。"
    else:
        note = f"攻击骰 {roll} 达到故障值 {malfunction_value}，武器卡壳，需要排除故障。"
    return {
        "roll": roll,
        "malfunction": malfunction_value,
        "malfunctioned": bool(malfunctioned),
        "jammed": bool(malfunctioned),
        "note": note,
    }


def _roll_madness_d10(rng: Any = None) -> int:
    if rng is None:
        return dice.make_rng(None).randint(1, 10)
    if hasattr(rng, "randint"):
        try:
            return max(1, min(10, _int(rng.randint(1, 10), 1)))
        except (TypeError, ValueError):
            pass
    if callable(rng):
        for args in ((), (1, 10)):
            try:
                return max(1, min(10, _int(rng(*args), 1)))
            except TypeError:
                continue
            except Exception:  # pragma: no cover - defensive
                break
    return dice.make_rng(None).randint(1, 10)


def resolve_coc_madness(
    san_loss: Any,
    current_san: Any,
    daily_san_loss: Any,
    day_start_san: Any,
    mode: str = "realtime",
    rng: Any = None,
    *,
    mythos_skill: Any = 0,
) -> dict[str, Any]:
    """Resolve a CoC madness bout and the indefinite-insanity threshold."""

    mode_text = str(mode or "realtime").strip().lower()
    if mode_text in {"realtime", "real_time", "即时", "实时", "即时疯狂"}:
        mode_text = "realtime"
    elif mode_text in {"summary", "总结", "摘要", "事后总结"}:
        mode_text = "summary"
    else:
        raise ValueError("mode must be 'realtime' or 'summary'")

    loss = max(0, _int(san_loss))
    current = max(0, _int(current_san))
    daily = max(0, _int(daily_san_loss))
    day_start = max(0, _int(day_start_san))
    temporary_madness = loss >= 5
    indefinite_threshold = max(1, day_start // 5)
    indefinite_insanity = daily >= indefinite_threshold and daily > 0
    madness_triggered = temporary_madness or indefinite_insanity

    roll: int | None = None
    entry: dict[str, Any] | None = None
    entry_title = ""
    if madness_triggered:
        roll = _roll_madness_d10(rng)
        table_key = "realtime_madness_1d10" if mode_text == "realtime" else "summary_madness_1d10"
        table = get_compendium().get(table_key) or []
        for candidate in table:
            if _int(candidate.get("roll")) == roll:
                entry = dict(candidate)
                break
        if entry is None:
            entry = {"roll": roll, "title": "疯狂发作", "text": "调查员陷入一阵难以解释的疯狂状态。"}
        entry_title = str(entry.get("title") or "疯狂发作")

    max_san = min(99, 99 - max(0, _int(mythos_skill)))
    san_after = max(0, current - loss)
    bits = [f"本轮理智损失 {loss}，剩余理智 {san_after}"]
    if temporary_madness:
        bits.append("触发临时疯狂（1D10 轮）")
    if indefinite_insanity:
        bits.append(f"当日累计损失 {daily} 达到阈值 {indefinite_threshold}，进入不定期疯狂")
    if madness_triggered:
        note = "；".join(bits) + f"。发作表现：{entry_title}。"
    else:
        note = "；".join(bits) + "，未触发疯狂。"
    return {
        "mode": mode_text,
        "roll": roll,
        "entry": entry,
        "entry_title": entry_title,
        "madness_triggered": bool(madness_triggered),
        "temporary_madness": bool(temporary_madness),
        "indefinite_insanity": bool(indefinite_insanity),
        "indefinite_threshold": indefinite_threshold,
        "daily_san_loss": daily,
        "day_start_san": day_start,
        "san_loss": loss,
        "current_san": current,
        "max_san": max_san,
        "san_after": san_after,
        "note": note,
    }


# ---------------------------------------------------------------------------
# End-of-module growth
# ---------------------------------------------------------------------------


def growth_roll(current_skill: Any, seed: int | None = None) -> dict[str, Any]:
    """1D100 > current skill -> +1D10 (cap 99)."""

    skill = max(0, min(99, _int(current_skill)))
    check = dice.roll_expression("1D100", seed=seed)
    improved = int(check["total"]) > skill and skill < 99
    increase = 0
    roll = None
    if improved:
        roll = dice.roll_expression("1D10", seed=(seed + 1) if isinstance(seed, int) else None)
        increase = _int(roll["total"])
    new_value = min(99, skill + increase)
    return {
        "roll": _int(check["total"]),
        "dice": check,
        "current_skill": skill,
        "improved": improved,
        "increase": increase,
        "increase_roll": roll,
        "new_skill": new_value,
        "cap": 99,
    }


def roll_skill_check(
    actor: CharacterState | dict[str, Any],
    skill: Any,
    *,
    bonus_penalty: int = 0,
    is_hidden: bool = False,
    seed: int | None = None,
    actor_id: str | None = None,
    label: str = "",
) -> dict[str, Any] | None:
    """Convenience deterministic CoC skill check against an actor sheet."""

    resolved = resolve_skill_target(skill, actor)
    if resolved is None:
        return None
    result = dice.roll_d100_coc(resolved["target"], bonus_penalty=bonus_penalty, seed=seed)
    data = _as_dict(actor)
    result["skill"] = resolved["skill"]
    result["actor_id"] = actor_id or str(data.get("actor_id") or "player")
    result["kind"] = "skill"
    result["is_hidden"] = bool(is_hidden)
    result["label"] = label
    result.setdefault("details", {})["luck"] = luck_spend_eligibility(
        result["total"], resolved["target"], data.get("luck"), tier=result["tier"], is_hidden=is_hidden,
    )
    result["details"]["push"] = push_eligible(result["tier"], is_hidden=is_hidden)
    return result


__all__ = [
    "ATTRIBUTE_KEYS",
    "apply_coc_age_modifiers",
    "apply_coc_damage",
    "build_pending_reaction",
    "can_spend_luck",
    "check_firearm_malfunction",
    "damage_bonus_build",
    "derive_coc7e",
    "derive_stats",
    "derived_hp",
    "derived_mp",
    "derived_san",
    "get_compendium",
    "get_skill_value",
    "growth_roll",
    "list_coc_items",
    "list_coc_occupations",
    "list_coc_rule_sections",
    "list_coc_skills",
    "list_coc_weapons",
    "luck_spend_cost",
    "luck_spend_eligibility",
    "movement",
    "normalize_attribute",
    "parse_san_loss",
    "push_eligible",
    "push_roll",
    "resolve_coc_madness",
    "resolve_coc_opposed_combat",
    "resolve_skill",
    "resolve_skill_target",
    "roll_san_loss",
    "roll_skill_check",
    "san_check",
    "skill_base",
    "skill_thresholds",
    "spend_luck",
    "temporary_madness_condition",
    "temporary_madness_trigger",
]
