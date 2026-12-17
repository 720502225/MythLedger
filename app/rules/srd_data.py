"""SRD data access, indexing and BM25 retrieval for MythLedger.

The legacy hand-curated catalogs in ``srd_dnd5e.json`` / ``coc7e_rules.json``
remain the public ``get_catalog`` surface.  On top of that, the complete
official D&D 5e SRD 5.1 dataset (25 JSON files, 2,317 entries) and the CoC 7e
compendium are loaded lazily, normalized into convenient records and indexed
for bilingual BM25 search.  Public accessors always return deep copies so
callers can never corrupt the in-process caches.
"""

from __future__ import annotations

import copy
import json
import math
import re
from collections import Counter
from collections.abc import Iterable
from functools import cache, lru_cache
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent / "data"
SRD_DIR = DATA_DIR / "srd_5e"
GLOSSARY_FILE = DATA_DIR / "srd_zh_glossary.json"
COC_COMPENDIUM_FILE = DATA_DIR / "coc7e_compendium.json"
COC_BESTIARY_FILE = DATA_DIR / "coc7e_mythos_bestiary.json"

_RULESET_ALIASES = {
    "coc7e": "coc7e", "coc": "coc7e", "coc7": "coc7e", "coc 7e": "coc7e",
    "call of cthulhu": "coc7e", "call_of_cthulhu": "coc7e", "克苏鲁": "coc7e",
    "克苏鲁的呼唤": "coc7e",
    "dnd5e": "dnd5e", "dnd": "dnd5e", "5e": "dnd5e", "d&d 5e": "dnd5e",
    "d&d5e": "dnd5e", "dnd 5e": "dnd5e", "dungeons and dragons": "dnd5e",
    "龙与地下城": "dnd5e",
}

_ABILITY_ALIASES = {
    "str": "STR", "strength": "STR", "力量": "STR",
    "dex": "DEX", "dexterity": "DEX", "敏捷": "DEX",
    "con": "CON", "constitution": "CON", "体质": "CON",
    "int": "INT", "intelligence": "INT", "智力": "INT",
    "wis": "WIS", "wisdom": "WIS", "感知": "WIS", "睿智": "WIS",
    "cha": "CHA", "charisma": "CHA", "魅力": "CHA",
}

_ABILITY_INDEX_TO_KEY = {
    "str": "STR", "dex": "DEX", "con": "CON",
    "int": "INT", "wis": "WIS", "cha": "CHA",
}

_DND_SKILL_ALIASES = {
    "侦查": "Perception", "察觉": "Perception", "调查": "Investigation",
    "洞悉": "Insight", "察言观色": "Insight", "医药": "Medicine", "宗教": "Religion",
    "驯兽": "Animal Handling", "驯兽术": "Animal Handling", "驯养动物": "Animal Handling",
    "杂技": "Acrobatics", "体操": "Acrobatics", "运动": "Athletics",
    "奥秘": "Arcana", "历史": "History", "自然": "Nature", "自然学": "Nature",
    "欺瞒": "Deception", "威吓": "Intimidation", "表演": "Performance",
    "说服": "Persuasion", "游说": "Persuasion", "巧手": "Sleight of Hand",
    "手上功夫": "Sleight of Hand", "隐匿": "Stealth", "潜行": "Stealth",
    "生存": "Survival", "求生": "Survival", "估价": "Investigation",
}

# Search category aliases (English canonical + Chinese frontend labels).
_CATEGORY_ALIASES = {
    "all": "all", "全部": "all",
    "spell": "spell", "spells": "spell", "法术": "spell",
    "monster": "monster", "monsters": "monster", "怪物": "monster",
    "class": "class", "classes": "class", "职业": "class",
    "race": "race", "races": "race", "subrace": "race", "subraces": "race", "种族": "race",
    "class_race": "class_race", "class-race": "class_race", "职业与种族": "class_race",
    "职业种族": "class_race",
    "equipment": "equipment", "equipments": "equipment", "装备": "equipment",
    "装备武器": "equipment", "armor": "equipment", "armour": "equipment", "护甲": "equipment",
    "magic_item": "magic_item", "magic-item": "magic_item", "magic items": "magic_item",
    "魔法物品": "magic_item",
    "condition": "condition", "conditions": "condition", "状态": "condition",
    "状态与疯狂": "condition",
    "rule": "rule", "rules": "rule", "规则": "rule", "规则条文": "rule",
    "custom": "custom", "自定义": "custom", "导入规则书": "custom",
    "skill": "skill", "skills": "skill", "技能": "skill",
    "occupation": "occupation", "occupations": "occupation", "职业表": "occupation",
    "weapon": "weapon", "weapons": "weapon", "武器": "weapon",
}

_CATEGORY_MATCH = {
    "all": None,
    "spell": {"spell"},
    "monster": {"monster"},
    "class": {"class"},
    "race": {"race"},
    "class_race": {"class", "race"},
    "equipment": {"equipment", "weapon", "armor", "magic_item"},
    "magic_item": {"magic_item"},
    "condition": {"condition", "madness"},
    "rule": {"rule"},
    "custom": {"custom"},
    "skill": {"skill"},
    "occupation": {"occupation"},
    "weapon": {"weapon"},
}


def normalize_ruleset(ruleset: str | None) -> str:
    if not ruleset:
        return "coc7e"
    key = str(ruleset).strip().lower().replace("-", " ")
    key = re.sub(r"\s+", " ", key)
    if key in _RULESET_ALIASES:
        return _RULESET_ALIASES[key]
    compact = key.replace(" ", "")
    if compact in _RULESET_ALIASES:
        return _RULESET_ALIASES[compact]
    raise ValueError(f"unsupported ruleset: {ruleset!r}")


def normalize_category(category: str | None) -> str:
    """Normalize an English/Chinese search category to its canonical form."""

    if not category:
        return "all"
    key = str(category).strip().lower().replace("-", "_")
    key = re.sub(r"\s+", " ", key)
    return _CATEGORY_ALIASES.get(key, _CATEGORY_ALIASES.get(str(category).strip(), "all"))


def _read_json(filename: str, fallback_ruleset: str) -> dict[str, Any]:
    path = DATA_DIR / filename
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            data.setdefault("ruleset", fallback_ruleset)
            return data
    except (OSError, json.JSONDecodeError) as exc:  # pragma: no cover
        print(f"[mythledger.rules] failed loading {filename}: {exc}")
    return {"ruleset": fallback_ruleset}


_CATALOGS: dict[str, dict[str, Any]] = {
    "coc7e": _read_json("coc7e_rules.json", "coc7e"),
    "dnd5e": _read_json("srd_dnd5e.json", "dnd5e"),
}


def get_catalog(ruleset: str) -> dict[str, Any]:
    """Return a deep copy of the authentic catalog for ``ruleset``."""

    key = normalize_ruleset(ruleset)
    return copy.deepcopy(_CATALOGS[key])


def _norm_name(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip()).lower()


def _catalog_skills(ruleset: str) -> list[dict[str, Any]]:
    return list(_CATALOGS[normalize_ruleset(ruleset)].get("skills", []) or [])


# ---------------------------------------------------------------------------
# Official SRD 5.1 dataset (read-only, lazily loaded)
# ---------------------------------------------------------------------------

_SRD_FILES = {
    "ability_scores": "5e-SRD-Ability-Scores.json",
    "alignments": "5e-SRD-Alignments.json",
    "backgrounds": "5e-SRD-Backgrounds.json",
    "classes": "5e-SRD-Classes.json",
    "conditions": "5e-SRD-Conditions.json",
    "damage_types": "5e-SRD-Damage-Types.json",
    "equipment_categories": "5e-SRD-Equipment-Categories.json",
    "equipment": "5e-SRD-Equipment.json",
    "feats": "5e-SRD-Feats.json",
    "features": "5e-SRD-Features.json",
    "languages": "5e-SRD-Languages.json",
    "levels": "5e-SRD-Levels.json",
    "magic_items": "5e-SRD-Magic-Items.json",
    "magic_schools": "5e-SRD-Magic-Schools.json",
    "monsters": "5e-SRD-Monsters.json",
    "proficiencies": "5e-SRD-Proficiencies.json",
    "races": "5e-SRD-Races.json",
    "rule_sections": "5e-SRD-Rule-Sections.json",
    "rules": "5e-SRD-Rules.json",
    "skills": "5e-SRD-Skills.json",
    "spells": "5e-SRD-Spells.json",
    "subclasses": "5e-SRD-Subclasses.json",
    "subraces": "5e-SRD-Subraces.json",
    "traits": "5e-SRD-Traits.json",
    "weapon_properties": "5e-SRD-Weapon-Properties.json",
}


@cache
def _srd_raw(key: str) -> tuple[dict[str, Any], ...]:
    """Load one official SRD file once; safe empty tuple if unavailable."""

    filename = _SRD_FILES.get(key)
    if not filename:
        return ()
    path = SRD_DIR / filename
    try:
        with path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:  # pragma: no cover - fallback
        print(f"[mythledger.rules] failed loading srd_5e/{filename}: {exc}")
        return ()
    if isinstance(payload, list):
        return tuple(item for item in payload if isinstance(item, dict))
    if isinstance(payload, dict):
        for value in payload.values():
            if isinstance(value, list):
                return tuple(item for item in value if isinstance(item, dict))
    return ()


@lru_cache(maxsize=1)
def _srd_total_entries() -> int:
    return sum(len(_srd_raw(key)) for key in _SRD_FILES)


@lru_cache(maxsize=1)
def _glossary_raw() -> dict[str, Any]:
    try:
        with GLOSSARY_FILE.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
        return payload if isinstance(payload, dict) else {}
    except (OSError, json.JSONDecodeError) as exc:  # pragma: no cover - fallback
        print(f"[mythledger.rules] failed loading srd_zh_glossary.json: {exc}")
        return {}


def _glossary_group(group: str) -> dict[str, Any]:
    value = _glossary_raw().get(group)
    return value if isinstance(value, dict) else {}


def _glossary_zh(group: str, index: str) -> str | None:
    entry = _glossary_group(group).get(index)
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict):
        return entry.get("zh") or entry.get("zh_title")
    return None


def _glossary_aliases() -> dict[str, str]:
    value = _glossary_raw().get("aliases")
    return value if isinstance(value, dict) else {}


@cache
def _srd_by_index(key: str) -> dict[str, dict[str, Any]]:
    return {
        str(entry.get("index")): entry
        for entry in _srd_raw(key)
        if entry.get("index")
    }


def _lookup_variants(value: Any) -> list[str]:
    text = str(value or "").strip().lower()
    if not text:
        return []
    variants = [text]
    hyphenated = re.sub(r"[\s_]+", "-", text)
    spaced = re.sub(r"[\s\-]+", " ", text)
    variants.extend((hyphenated, spaced))
    base = re.sub(r"[（(].*?[）)]\s*$", "", text).strip()
    variants.append(base)
    seen: set[str] = set()
    return [item for item in variants if item and not (item in seen or seen.add(item))]


@cache
def _srd_lookup(group: str) -> dict[str, dict[str, Any]]:
    """Build a resilient lookup for one file: index, English and Chinese names."""

    by_index = _srd_by_index(group)
    lookup: dict[str, dict[str, Any]] = {}
    for index, entry in by_index.items():
        for variant in _lookup_variants(index):
            lookup.setdefault(variant, entry)
    for entry in by_index.values():
        for field in ("name", "full_name", "title"):
            for variant in _lookup_variants(entry.get(field)):
                lookup.setdefault(variant, entry)
    for index, entry in by_index.items():
        zh = _glossary_zh(group, index)
        for variant in _lookup_variants(zh):
            lookup.setdefault(variant, entry)
    for alias, target in _glossary_aliases().items():
        entry = by_index.get(str(target))
        if entry is not None:
            for variant in _lookup_variants(alias):
                lookup.setdefault(variant, entry)
    return lookup


def _find_srd(group: str, query: Any) -> dict[str, Any] | None:
    if query is None or isinstance(query, bool):
        return None
    text = str(query).strip()
    if not text:
        return None
    direct = _srd_by_index(group).get(text.lower())
    if direct is not None:
        return direct
    lookup = _srd_lookup(group)
    for variant in _lookup_variants(text):
        found = lookup.get(variant)
        if found is not None:
            return found
    return None


def _zh_index(group: str) -> dict[str, str]:
    """Chinese glossary name -> official index (first entry wins)."""

    mapping: dict[str, str] = {}
    for index in _srd_by_index(group):
        zh = _glossary_zh(group, index)
        if zh:
            mapping.setdefault(zh, index)
            base = re.sub(r"[（(].*?[）)]\s*$", "", zh).strip()
            if base:
                mapping.setdefault(base, index)
    for alias, target in _glossary_aliases().items():
        if str(target) in _srd_by_index(group):
            mapping.setdefault(alias, str(target))
    return mapping


def _join_text(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return "\n".join(str(item) for item in value if item is not None)
    return str(value or "")


def _as_int(value: Any, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        if isinstance(value, dict):
            value = value.get("cr", value.get("challenge_rating", default))
        if value is None or value == "":
            return default
        if isinstance(value, str) and "/" in value:
            numerator, denominator = value.split("/", 1)
            return float(numerator) / float(denominator)
        return float(value)
    except (TypeError, ValueError):
        return default


def _normalize_dice(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or ""))


def _pick_table_value(table: dict[str, Any], level: int) -> str:
    if not table:
        return ""
    key = str(level)
    if key in table:
        return str(table[key])
    numeric = sorted(table, key=lambda item: _as_int(str(item).split("+")[0], 0))
    return str(table[numeric[0]]) if numeric else ""


_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}


def _infer_max_targets(spell: dict[str, Any], desc: str) -> int | None:
    if spell.get("area_of_effect"):
        return None
    index = str(spell.get("index") or "")
    if index == "magic-missile":
        return 3
    if index == "scorching-ray":
        return 3
    if index == "eldritch-blast":
        return 1
    match = re.search(r"up to (one|two|three|four|five|six|seven|eight|nine|ten|\d+) "
                      r"(?:creatures|targets|humanoids|allies)", desc, re.IGNORECASE)
    if match:
        token = match.group(1).lower()
        return _NUMBER_WORDS.get(token, _as_int(token, 0)) or None
    return 1 if spell.get("attack_type") or spell.get("dc") else None


def _infer_target_type(spell: dict[str, Any]) -> str:
    if spell.get("area_of_effect"):
        return "area"
    range_text = str(spell.get("range") or "").lower()
    if range_text.startswith("self"):
        return "self"
    if range_text.startswith("touch"):
        return "touch"
    if spell.get("attack_type") or spell.get("dc"):
        return "single"
    return "utility"


# ---------------------------------------------------------------------------
# Legacy catalog lookup helpers (public API preserved)
# ---------------------------------------------------------------------------


def get_skill(skill: str, ruleset: str | None = None) -> dict[str, Any] | None:
    """Resolve a skill by English/Chinese name; returns its catalog record."""

    key = normalize_ruleset(ruleset) if ruleset else None
    targets = [key] if key else ["coc7e", "dnd5e"]
    needle = _norm_name(skill)
    for rules in targets:
        for entry in _catalog_skills(rules):
            names = {_norm_name(entry.get("name")), _norm_name(entry.get("name_en")), _norm_name(entry.get("name_zh"))}
            if needle in names:
                result = copy.deepcopy(entry)
                result["ruleset"] = rules
                result["canonical"] = entry.get("name") or entry.get("name_en")
                return result
    if key == "dnd5e" and skill in _DND_SKILL_ALIASES:
        return get_skill(_DND_SKILL_ALIASES[skill], "dnd5e")
    if key == "dnd5e":
        official = _find_srd("skills", skill)
        if official is not None:
            result = _enrich_skill(official)
            result["ruleset"] = "dnd5e"
            result["canonical"] = result.get("name")
            return result
    return None


def validate_skill_ability(
    ruleset: str,
    skill: str,
    ability: str | None = None,
) -> dict[str, Any]:
    """Validate a skill / ability pairing and return canonical mapping.

    D&D 5e skills are strictly bound to their official ability.  CoC 7e skills
    are mostly fixed-base; only Dodge (DEX) and Language (Own) (EDU) carry an
    explicit base attribute, and those are validated strictly too.
    """

    try:
        rules = normalize_ruleset(ruleset)
    except ValueError as exc:
        return {"valid": False, "error": str(exc), "canonical": None, "ability": None}
    wanted_ability = None
    if ability:
        wanted_ability = _ABILITY_ALIASES.get(str(ability).strip().lower(), str(ability).strip().upper())

    # Ability checks (e.g. a raw STR check) are valid "skills".
    if _norm_name(skill) in _ABILITY_ALIASES or str(skill).strip().upper() in {"STR", "DEX", "CON", "INT", "WIS", "CHA"}:
        canon_ability = _ABILITY_ALIASES.get(str(skill).strip().lower(), str(skill).strip().upper())
        if wanted_ability and wanted_ability != canon_ability:
            return {"valid": False, "canonical": canon_ability, "ability": canon_ability,
                    "expected_ability": canon_ability, "error": "ability mismatch"}
        return {"valid": True, "skill": canon_ability, "canonical": canon_ability,
                "ability": canon_ability, "expected_ability": canon_ability,
                "name_zh": canon_ability, "error": None, "type": "ability_check"}

    entry = get_skill(skill, rules)
    if entry is None:
        return {"valid": False, "skill": skill, "canonical": None, "ability": None,
                "expected_ability": None, "error": f"unknown {rules} skill: {skill}"}

    if rules == "dnd5e":
        expected = str(entry.get("ability", "")).upper()
        valid = wanted_ability in (None, "", expected)
        return {
            "valid": bool(valid),
            "skill": entry.get("name"),
            "canonical": entry.get("name"),
            "name_zh": entry.get("name_zh"),
            "ability": wanted_ability or expected,
            "expected_ability": expected,
            "ability_match": wanted_ability in (None, "", expected),
            "type": "skill",
            "error": None if valid else f"{entry.get('name')} must use {expected}, not {wanted_ability}",
        }

    expected = entry.get("base_attribute")
    if wanted_ability and expected and wanted_ability != expected:
        return {
            "valid": False, "skill": entry.get("name"), "canonical": entry.get("name"),
            "name_zh": entry.get("name"), "ability": wanted_ability,
            "expected_ability": expected, "ability_match": False,
            "type": "skill", "error": f"{entry.get('name')} is based on {expected}, not {wanted_ability}",
        }
    return {
        "valid": True, "skill": entry.get("name"), "canonical": entry.get("name"),
        "name_en": entry.get("name_en"), "name_zh": entry.get("name"),
        "ability": wanted_ability or expected, "expected_ability": expected,
        "ability_match": True, "type": "skill", "base": entry.get("base", 0),
        "error": None,
    }


def _resolve_entry(entries: Iterable[dict[str, Any]], needle: str) -> dict[str, Any] | None:
    target = _norm_name(needle)
    if not target:
        return None
    for entry in entries or []:
        for field in ("id", "name", "name_en", "name_zh", "spell_id"):
            if _norm_name(entry.get(field)) == target:
                return copy.deepcopy(entry)
    # Friendly Chinese aliases for legacy spell names.
    aliases = {
        "火球术": "fireball", "火球": "fireball", "护盾术": "shield",
        "治疗伤口": "cure_wounds", "疗伤术": "cure_wounds",
        "魔法飞弹": "magic_missile", "反制法术": "counterspell",
        "祝福术": "bless", "加速术": "haste", "闪电束": "lightning_bolt",
        "迷踪步": "misty_step", "火焰箭": "fire_bolt", "魔能爆": "eldritch_blast",
    }
    if target in aliases:
        target = aliases[target]
        for entry in entries or []:
            if _norm_name(entry.get("id")) == target:
                return copy.deepcopy(entry)
    return None


def _legacy_spell(query: Any) -> dict[str, Any] | None:
    return _resolve_entry(_CATALOGS["dnd5e"].get("spells", []), str(query or ""))


# ---------------------------------------------------------------------------
# Spell accessors
# ---------------------------------------------------------------------------


def _enrich_official_spell(spell: dict[str, Any]) -> dict[str, Any]:
    index = str(spell.get("index") or "")
    level = _as_int(spell.get("level"), 0)
    desc = _join_text(spell.get("desc"))
    damage_entry = (spell.get("damage") or [{}])[0] if spell.get("damage") else {}
    damage_table = (
        damage_entry.get("damage_at_slot_level")
        or damage_entry.get("damage_at_character_level")
        or {}
    )
    damage_dice = _normalize_dice(_pick_table_value(damage_table, level))
    if index == "magic-missile":
        # SRD lists the total for all three darts; the executor rolls per dart.
        damage_dice = "1d4+1"
    damage_type_entry = damage_entry.get("damage_type") or {}
    heal_table = spell.get("heal_at_slot_level") or {}
    healing_dice = _normalize_dice(_pick_table_value(heal_table, level))
    add_spellcasting_mod = "MOD" in healing_dice.upper()
    healing_dice = re.sub(r"\+?MOD", "", healing_dice, flags=re.IGNORECASE).strip("+")
    dc_entry = spell.get("dc") or {}
    save_ability = _ABILITY_INDEX_TO_KEY.get(
        str((dc_entry.get("dc_type") or {}).get("index") or "").lower()
    )
    attack_field = str(spell.get("attack_type") or "").lower()
    if attack_field in {"ranged", "melee"}:
        attack_type = "attack"
    elif save_ability:
        attack_type = "save"
    elif healing_dice:
        attack_type = "heal"
    elif damage_dice:
        attack_type = "auto"
    else:
        attack_type = "utility"
    school_entry = spell.get("school") or {}
    half_on_save = str(dc_entry.get("dc_success") or "").lower() == "half"
    if not half_on_save:
        half_on_save = bool(re.search(r"half as much|half damage|takes half", desc, re.IGNORECASE))
    components = spell.get("components") or []
    if isinstance(components, (list, tuple)):
        components = ", ".join(str(item) for item in components)
    zh_name = _glossary_zh("spells", index) or spell.get("name") or index
    record = {
        "id": index,
        "index": index,
        "name": spell.get("name") or index,
        "name_zh": zh_name,
        "zh_name": zh_name,
        "level": level,
        "school": school_entry.get("name"),
        "school_index": school_entry.get("index"),
        "casting_time": spell.get("casting_time"),
        "range": spell.get("range"),
        "concentration": bool(spell.get("concentration")),
        "ritual": bool(spell.get("ritual")),
        "classes": [str(c.get("index")) for c in (spell.get("classes") or []) if c.get("index")],
        "subclasses": [str(c.get("index")) for c in (spell.get("subclasses") or []) if c.get("index")],
        "damage_dice": damage_dice,
        "damage_at_slot_level": copy.deepcopy(damage_entry.get("damage_at_slot_level") or {}),
        "damage_type": damage_type_entry.get("name"),
        "damage_type_index": damage_type_entry.get("index"),
        "save_ability": save_ability,
        "attack_type": attack_type,
        "desc": desc,
        "description": desc,
        "higher_level": _join_text(spell.get("higher_level")),
        "duration": spell.get("duration"),
        "components": components,
        "material": spell.get("material") or "",
        "target_type": _infer_target_type(spell),
        "max_targets": _infer_max_targets(spell, desc),
        "healing_dice": healing_dice,
        "heal_at_slot_level": copy.deepcopy(heal_table),
        "add_spellcasting_mod": add_spellcasting_mod,
        "half_on_save": half_on_save,
        "area_of_effect": copy.deepcopy(spell.get("area_of_effect")),
        "source_book": "D&D 5e SRD 5.1",
    }
    if index in {"magic-missile", "scorching-ray", "eldritch-blast"}:
        record["darts" if index == "magic-missile" else "rays"] = record["max_targets"]
    return record


def _enrich_legacy_spell(legacy: dict[str, Any]) -> dict[str, Any]:
    record = copy.deepcopy(legacy)
    # Merge the official SRD record into legacy entries so callers always get
    # complete bilingual/upcast metadata (e.g. Fireball's higher_level text)
    # without losing the legacy combat fields relied on by the executor.
    official = _find_srd("spells", record.get("id") or record.get("name"))
    official_index = str((official or {}).get("index") or "")
    if official is not None:
        record["official_index"] = official_index
        if not record.get("name_zh"):
            record["name_zh"] = _glossary_zh("spells", official_index) or record.get("name")
    description = record.get("description") or record.get("desc") or _join_text((official or {}).get("desc"))
    record.setdefault("name_zh", record.get("name"))
    record["zh_name"] = (
        record.get("name_zh")
        or _glossary_zh("spells", official_index)
        or record.get("name")
    )
    if official_index:
        record["zh_name"] = _glossary_zh("spells", official_index) or record["zh_name"]
    record["desc"] = str(description)
    record["description"] = str(description)
    record["level"] = _as_int(record.get("level"), 0)
    record["school_index"] = re.sub(r"\s+", "-", str(record.get("school") or "").lower())
    record["concentration"] = bool(record.get("concentration") or (official or {}).get("concentration", False))
    record["ritual"] = bool(record.get("ritual") or (official or {}).get("ritual", False))
    record["classes"] = [str(item).lower() for item in (record.get("classes") or [])]
    record["higher_level"] = str(
        record.get("higher_level") or _join_text((official or {}).get("higher_level"))
    )
    if official:
        damage_entry_off = (official.get("damage") or [{}])[0] if official.get("damage") else {}
        if not record.get("damage_at_slot_level") and damage_entry_off.get("damage_at_slot_level"):
            record["damage_at_slot_level"] = copy.deepcopy(damage_entry_off["damage_at_slot_level"])
        if not record.get("heal_at_slot_level") and official.get("heal_at_slot_level"):
            record["heal_at_slot_level"] = copy.deepcopy(official["heal_at_slot_level"])
    record["duration"] = record.get("duration") or (official or {}).get("duration") or ""
    record["components"] = record.get("components") or (official or {}).get("components") or ""
    record["material"] = record.get("material") or (official or {}).get("material") or ""
    if not record.get("damage_type") and official:
        damage_entry = (official.get("damage") or [{}])[0] if official.get("damage") else {}
        record["damage_type"] = (damage_entry.get("damage_type") or {}).get("name") or ""
    record["target_type"] = record.get("target_type") or _infer_target_type(record)
    record.setdefault("max_targets", 1 if record.get("target_type") in {"single", "touch"} else None)
    record.setdefault("healing_dice", record.get("heal") if isinstance(record.get("heal"), str) else "")
    record["half_on_save"] = bool(record.get("half_on_save", False))
    record.setdefault("source_book", "D&D 5e SRD 5.1")
    return record


def list_dnd_spells() -> list[dict[str, Any]]:
    """All 319 official SRD spells, enriched and bilingual."""

    return [_enrich_official_spell(spell) for spell in _srd_raw("spells")]


def get_dnd_spell(spell_id_or_name: str) -> dict[str, Any] | None:
    """Resolve an official spell by index, English name, underscore variant or Chinese name."""

    if spell_id_or_name is None:
        return None
    legacy = _legacy_spell(spell_id_or_name)
    if legacy is not None:
        return _enrich_legacy_spell(legacy)
    official = _find_srd("spells", spell_id_or_name)
    if official is not None:
        return _enrich_official_spell(official)
    return None


def get_spell(spell_id: str) -> dict[str, Any] | None:
    """Look up a D&D 5e spell; legacy records win, then all 319 SRD spells."""

    legacy = _legacy_spell(spell_id)
    if legacy is not None:
        return legacy
    official = _find_srd("spells", spell_id)
    if official is not None:
        return _enrich_official_spell(official)
    return None


# ---------------------------------------------------------------------------
# Monster accessors
# ---------------------------------------------------------------------------


def _monster_skills_and_saves(monster: dict[str, Any]) -> tuple[dict[str, int], dict[str, int], list[dict[str, Any]]]:
    saves: dict[str, int] = {}
    skills: dict[str, int] = {}
    raw: list[dict[str, Any]] = []
    for entry in monster.get("proficiencies") or []:
        proficiency = entry.get("proficiency") or {}
        index = str(proficiency.get("index") or "")
        value = _as_int(entry.get("value"), 0)
        raw.append({"index": index, "name": proficiency.get("name"), "value": value})
        if index.startswith("saving-throw-"):
            key = index.replace("saving-throw-", "").upper()
            saves[key] = value
        elif index.startswith("skill-"):
            name = str(proficiency.get("name") or "").replace("Skill: ", "").strip()
            if name:
                skills[name] = value
    return skills, saves, raw


def _enrich_monster(monster: dict[str, Any]) -> dict[str, Any]:
    index = str(monster.get("index") or "")
    armor_class = monster.get("armor_class") or 10
    if isinstance(armor_class, list):
        ac_values = [_as_int(entry.get("value"), 0) for entry in armor_class if isinstance(entry, dict)]
        ac = max(ac_values) if ac_values else 10
    elif isinstance(armor_class, dict):
        ac = _as_int(armor_class.get("value"), 10)
    else:
        ac = _as_int(armor_class, 10)
    skills, saves, proficiency_raw = _monster_skills_and_saves(monster)
    abilities = {
        "STR": _as_int(monster.get("strength"), 10),
        "DEX": _as_int(monster.get("dexterity"), 10),
        "CON": _as_int(monster.get("constitution"), 10),
        "INT": _as_int(monster.get("intelligence"), 10),
        "WIS": _as_int(monster.get("wisdom"), 10),
        "CHA": _as_int(monster.get("charisma"), 10),
    }
    challenge_rating = _as_float(monster.get("challenge_rating"), 0.0)
    zh_name = _glossary_zh("monsters", index) or monster.get("name") or index
    hp = _as_int(monster.get("hit_points"), 0)
    return {
        "id": index,
        "index": index,
        "name": monster.get("name") or index,
        "name_zh": zh_name,
        "zh_name": zh_name,
        "size": monster.get("size"),
        "type": monster.get("type"),
        "alignment": monster.get("alignment"),
        "challenge_rating": challenge_rating,
        "cr": challenge_rating,
        "xp": _as_int(monster.get("xp"), 0),
        "ac": ac,
        "armor_class": copy.deepcopy(armor_class),
        "hp": hp,
        "hit_points": hp,
        "hit_dice": monster.get("hit_dice"),
        "hit_points_roll": monster.get("hit_points_roll"),
        "speed": copy.deepcopy(monster.get("speed") or {}),
        "abilities": abilities,
        "strength": abilities["STR"],
        "dexterity": abilities["DEX"],
        "constitution": abilities["CON"],
        "intelligence": abilities["INT"],
        "wisdom": abilities["WIS"],
        "charisma": abilities["CHA"],
        "saving_throws": saves,
        "skills": skills,
        "proficiencies": proficiency_raw,
        "damage_vulnerabilities": copy.deepcopy(monster.get("damage_vulnerabilities") or []),
        "damage_resistances": copy.deepcopy(monster.get("damage_resistances") or []),
        "damage_immunities": copy.deepcopy(monster.get("damage_immunities") or []),
        "condition_immunities": copy.deepcopy(monster.get("condition_immunities") or []),
        "senses": copy.deepcopy(monster.get("senses") or {}),
        "languages": monster.get("languages") or "",
        "special_abilities": copy.deepcopy(monster.get("special_abilities") or []),
        "actions": copy.deepcopy(monster.get("actions") or []),
        "reactions": copy.deepcopy(monster.get("reactions") or []),
        "legendary_actions": copy.deepcopy(monster.get("legendary_actions") or []),
        "proficiency_bonus": _as_int(monster.get("proficiency_bonus"), 2),
        "source_book": "D&D 5e SRD 5.1",
    }


def list_dnd_monsters() -> list[dict[str, Any]]:
    """All 334 official SRD monsters, enriched for combat and browsing."""

    return [_enrich_monster(monster) for monster in _srd_raw("monsters")]


def get_dnd_monster(query: str) -> dict[str, Any] | None:
    """Resolve a monster by index, English name or Chinese glossary name."""

    official = _find_srd("monsters", query)
    return _enrich_monster(official) if official is not None else None


# ---------------------------------------------------------------------------
# Class accessors and authentic spell-slot progressions
# ---------------------------------------------------------------------------
#
# The official 5e-SRD-Levels.json does not contain spell-slot tables.  The
# tables below are the authentic SRD 5.1 progression for full casters (bard,
# cleric, druid, sorcerer, wizard), half casters (paladin, ranger) and the
# warlock's Pact Magic.  They are encoded algorithmically so every class
# exposes a complete level 1-20 table.

_CLASS_CASTING: dict[str, tuple[str | None, str | None]] = {
    "barbarian": (None, None),
    "bard": ("CHA", "full"),
    "cleric": ("WIS", "full"),
    "druid": ("WIS", "full"),
    "fighter": (None, None),
    "monk": (None, None),
    "paladin": ("CHA", "half"),
    "ranger": ("WIS", "half"),
    "rogue": (None, None),
    "sorcerer": ("CHA", "full"),
    "warlock": ("CHA", "pact"),
    "wizard": ("INT", "full"),
}

_FULL_CASTER_ROWS: tuple[tuple[int, ...], ...] = (
    (2,), (3,), (4, 2), (4, 3), (4, 3, 2), (4, 3, 3), (4, 3, 3, 1),
    (4, 3, 3, 2), (4, 3, 3, 3, 1), (4, 3, 3, 3, 2), (4, 3, 3, 3, 2, 1),
    (4, 3, 3, 3, 2, 1), (4, 3, 3, 3, 2, 1, 1), (4, 3, 3, 3, 2, 1, 1),
    (4, 3, 3, 3, 2, 1, 1, 1), (4, 3, 3, 3, 2, 1, 1, 1),
    (4, 3, 3, 3, 2, 1, 1, 1, 1), (4, 3, 3, 3, 3, 1, 1, 1, 1),
    (4, 3, 3, 3, 3, 2, 1, 1, 1), (4, 3, 3, 3, 3, 2, 2, 1, 1),
)

_HALF_CASTER_ROWS: tuple[tuple[int, ...], ...] = (
    (), (2,), (3,), (3,), (4, 2), (4, 2), (4, 3), (4, 3), (4, 3, 2),
    (4, 3, 2), (4, 3, 3), (4, 3, 3), (4, 3, 3, 1), (4, 3, 3, 1),
    (4, 3, 3, 2), (4, 3, 3, 2), (4, 3, 3, 3, 1), (4, 3, 3, 3, 1),
    (4, 3, 3, 3, 2), (4, 3, 3, 3, 2),
)

_PACT_MAGIC_ROWS: tuple[tuple[int, int], ...] = (
    (1, 1), (2, 1), (2, 2), (2, 2), (2, 3), (2, 3), (2, 4), (2, 4),
    (2, 5), (2, 5), (3, 5), (3, 5), (3, 5), (3, 5), (3, 5), (3, 5),
    (4, 5), (4, 5), (4, 5), (4, 5),
)


def _row_to_slots(row: tuple[int, ...]) -> dict[str, int]:
    return {str(slot_level): count for slot_level, count in enumerate(row, start=1) if count}


def _class_canonical_id(class_id: Any) -> str | None:
    text = str(class_id or "").strip().lower().replace("_", "-")
    if text in _CLASS_CASTING:
        return text
    entry = _find_srd("classes", class_id)
    if entry is not None:
        return str(entry.get("index"))
    return None


def spell_slots_for_class(class_id: str, level: int = 1) -> dict[str, int]:
    """SRD 5.1 slot table for one canonical class at levels 1-20.

    Warlock returns a slot-level-keyed Pact Magic dict, e.g. level 5 -> {"3": 2}.
    """

    canonical = _class_canonical_id(class_id)
    if not canonical:
        return {}
    lvl = max(1, min(20, _as_int(level, 1)))
    _, caster_type = _CLASS_CASTING[canonical]
    if caster_type == "full":
        return _row_to_slots(_FULL_CASTER_ROWS[lvl - 1])
    if caster_type == "half":
        return _row_to_slots(_HALF_CASTER_ROWS[lvl - 1])
    if caster_type == "pact":
        slots, slot_level = _PACT_MAGIC_ROWS[lvl - 1]
        return {str(slot_level): slots}
    return {}


def _full_slot_table(class_id: str) -> dict[str, dict[str, int]]:
    return {str(level): spell_slots_for_class(class_id, level) for level in range(1, 21)}


def _pact_magic_table() -> dict[str, Any]:
    by_level = {
        str(level): {"slots": slots, "slot_level": slot_level}
        for level, (slots, slot_level) in enumerate(_PACT_MAGIC_ROWS, start=1)
    }
    return {
        "recovery": "short_rest",
        "slots": {key: value["slots"] for key, value in by_level.items()},
        "slot_level": {key: value["slot_level"] for key, value in by_level.items()},
        "by_level": by_level,
    }


@lru_cache(maxsize=1)
def _features_by_class() -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for feature in _srd_raw("features"):
        class_index = str((feature.get("class") or {}).get("index") or "")
        grouped.setdefault(class_index, []).append(feature)
    for entries in grouped.values():
        entries.sort(key=lambda item: (_as_int(item.get("level"), 0), str(item.get("name") or "")))
    return grouped


@lru_cache(maxsize=1)
def _subclasses_by_class() -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for subclass in _srd_raw("subclasses"):
        class_index = str((subclass.get("class") or {}).get("index") or "")
        grouped.setdefault(class_index, []).append(subclass)
    return grouped


def _class_skill_choices(raw: dict[str, Any]) -> dict[str, Any]:
    names: list[str] = []
    count = 0
    for choice in raw.get("proficiency_choices") or []:
        options = ((choice.get("from") or {}).get("options") or [])
        skill_names = []
        for option in options:
            item = option.get("item") or {}
            if str(item.get("index") or "").startswith("skill-"):
                skill_names.append(str(item.get("name") or "").replace("Skill: ", "").strip())
        if skill_names:
            count += _as_int(choice.get("choose"), 0)
            for name in skill_names:
                if name and name not in names:
                    names.append(name)
    return {"count": count, "from": names}


def _class_starting_equipment(raw: dict[str, Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for entry in raw.get("starting_equipment") or []:
        equipment = entry.get("equipment") or {}
        result.append({
            "item_id": equipment.get("index"),
            "name": equipment.get("name"),
            "quantity": _as_int(entry.get("quantity"), 1),
        })
    return result


_CLASS_DESCRIPTIONS_ZH = {
    "barbarian": "以狂暴之力冲锋陷阵的原始战士，拥有最高的生命骰与伤害承受能力。",
    "bard": "以魅力施法的全能支援者，擅长技能、鼓舞与各类法术。",
    "cleric": "以感知引导神力的神圣施法者，可治疗、防护并驱散不死。",
    "druid": "以感知驾驭自然之力的施法者，可变形为野兽并召唤元素。",
    "fighter": "精通武器与护甲的战术战士，依靠动作如潮与额外攻击压制敌人。",
    "monk": "以敏捷与感知驱动的徒手武斗家，拥有气与惊人的机动性。",
    "paladin": "以魅力施法的神圣战士，以至圣斩、光环与圣疗守护同伴。",
    "ranger": "以感知施法的荒野猎手，擅长追踪、远程攻击与自然魔法。",
    "rogue": "以敏捷与诡计取胜的专家，依靠偷袭、熟练与灵巧脱身。",
    "sorcerer": "以魅力驱动先天魔力的施法者，可用术法点扭曲法术。",
    "warlock": "以魅力与异界宗主缔结契约的施法者，法术位少但短休即恢复。",
    "wizard": "以智力研习奥术的施法者，法术书涵盖最广的法师法术列表。",
}


_CLASS_RESOURCE_SPECS: dict[str, dict[str, Any]] = {
    "barbarian": {
        "name": "狂暴",
        "recovery": "long_rest",
        "max_by_level": {
            **{str(lv): 2 for lv in range(1, 3)},
            **{str(lv): 3 for lv in range(3, 6)},
            **{str(lv): 4 for lv in range(6, 12)},
            **{str(lv): 5 for lv in range(12, 17)},
            **{str(lv): 6 for lv in range(17, 20)},
            "20": 99,
        },
    },
    "bard": {
        "name": "诗人激励",
        "recovery": "short_rest",
        "max_by_level": {str(lv): 3 if lv < 4 else (4 if lv < 8 else 5) for lv in range(1, 21)},
    },
    "cleric": {
        "name": "引导神力",
        "recovery": "short_rest",
        "max_by_level": {
            **{str(lv): 1 for lv in range(1, 6)},
            **{str(lv): 2 for lv in range(6, 18)},
            **{str(lv): 3 for lv in range(18, 21)},
        },
    },
    "druid": {
        "name": "荒野形态",
        "recovery": "short_rest",
        "max_by_level": {"1": 0, **{str(lv): 2 for lv in range(2, 20)}, "20": 99},
    },
    "fighter": {
        "name": "回气/动作如潮",
        "recovery": "short_rest",
        "max_by_level": {"1": 1, **{str(lv): 2 for lv in range(2, 17)}, **{str(lv): 3 for lv in range(17, 21)}},
    },
    "monk": {
        "name": "气点",
        "recovery": "short_rest",
        "max_by_level": {"1": 0, **{str(lv): lv for lv in range(2, 21)}},
    },
    "paladin": {
        "name": "圣疗池",
        "recovery": "long_rest",
        "max_by_level": {str(lv): lv * 5 for lv in range(1, 21)},
    },
    "ranger": {
        "name": "荒野专注",
        "recovery": "long_rest",
        "max_by_level": {str(lv): max(1, (lv + 3) // 4) for lv in range(1, 21)},
    },
    "rogue": {
        "name": "",
        "recovery": "none",
        "max_by_level": {str(lv): 0 for lv in range(1, 21)},
    },
    "sorcerer": {
        "name": "术法点",
        "recovery": "long_rest",
        "max_by_level": {"1": 0, **{str(lv): lv for lv in range(2, 21)}},
    },
    "warlock": {
        "name": "魔契法术位",
        "recovery": "short_rest",
        "max_by_level": {str(lv): _PACT_MAGIC_ROWS[lv - 1][0] for lv in range(1, 21)},
    },
    "wizard": {
        "name": "奥术恢复",
        "recovery": "long_rest",
        "max_by_level": {str(lv): 1 for lv in range(1, 21)},
    },
}


def class_resource_spec(class_id: Any, level: int = 1) -> dict[str, Any]:
    """Return canonical Lv 1-20 class resource name, recovery cadence, and max."""

    canonical = _class_canonical_id(class_id)
    if not canonical or canonical not in _CLASS_RESOURCE_SPECS:
        return {"name": "", "recovery": "long_rest", "max": 0, "max_by_level": {}}
    spec = _CLASS_RESOURCE_SPECS[canonical]
    lvl = max(1, min(20, _as_int(level, 1)))
    recovery = spec["recovery"]
    if canonical == "bard" and lvl < 5:
        recovery = "long_rest"
    max_val = _as_int(spec["max_by_level"].get(str(lvl), 0), 0)
    return {
        "name": spec["name"],
        "recovery": recovery,
        "max": max_val,
        "max_by_level": dict(spec["max_by_level"]),
    }


def list_dnd_classes() -> list[dict[str, Any]]:
    """All 12 official SRD classes with derived slot tables and features."""

    result: list[dict[str, Any]] = []
    for raw in _srd_raw("classes"):
        index = str(raw.get("index") or "")
        ability, caster_type = _CLASS_CASTING.get(index, (None, None))
        saving_throws = [str(entry.get("name") or "").upper() for entry in raw.get("saving_throws") or []]
        features = [
            {"name": feature.get("name"), "level": _as_int(feature.get("level"), 0), "index": feature.get("index")}
            for feature in _features_by_class().get(index, [])
        ]
        subclasses = [
            {
                "index": subclass.get("index"),
                "name": subclass.get("name"),
                "flavor": subclass.get("subclass_flavor"),
                "desc": _join_text(subclass.get("desc")),
            }
            for subclass in _subclasses_by_class().get(index, [])
        ]
        name_zh = _glossary_zh("classes", index) or raw.get("name")
        resource_spec = _CLASS_RESOURCE_SPECS.get(index) or {"name": "", "recovery": "long_rest", "max_by_level": {}}
        record = {
            "id": index,
            "index": index,
            "name": raw.get("name"),
            "name_zh": name_zh,
            "zh_name": name_zh,
            "hit_die": _as_int(raw.get("hit_die"), 8),
            "saving_throws": saving_throws,
            "spellcasting_ability": ability,
            "caster_type": caster_type,
            "spell_slots": _full_slot_table(index),
            "class_resource": copy.deepcopy(resource_spec),
            "subclasses": subclasses,
            "features": features,
            "skill_choices": _class_skill_choices(raw),
            "starting_equipment": _class_starting_equipment(raw),
            "proficiencies": [str(entry.get("name") or "") for entry in raw.get("proficiencies") or []],
            "description": _CLASS_DESCRIPTIONS_ZH.get(index, f"{raw.get('name')} ({name_zh})，生命骰 d{raw.get('hit_die')}。"),
            "source_book": "D&D 5e SRD 5.1",
        }
        if index == "warlock":
            record["pact_magic"] = _pact_magic_table()
        result.append(record)
    return result


# ---------------------------------------------------------------------------
# Race and subrace accessors
# ---------------------------------------------------------------------------


def _trait_records(refs: Any) -> list[dict[str, Any]]:
    traits_by_index = _srd_by_index("traits")
    result: list[dict[str, Any]] = []
    for ref in refs or []:
        index = str(ref.get("index") or "") if isinstance(ref, dict) else str(ref)
        trait = traits_by_index.get(index) or (ref if isinstance(ref, dict) else {})
        result.append({
            "index": index,
            "name": trait.get("name") or (ref.get("name") if isinstance(ref, dict) else index),
            "desc": _join_text(trait.get("desc")),
        })
    return result


def _ability_bonus_dict(raw_bonuses: Any) -> dict[str, int]:
    bonuses: dict[str, int] = {}
    for entry in raw_bonuses or []:
        ability = entry.get("ability_score") or {}
        key = _ABILITY_INDEX_TO_KEY.get(str(ability.get("index") or "").lower())
        if key:
            bonuses[key] = bonuses.get(key, 0) + _as_int(entry.get("bonus"), 0)
    return bonuses


def _language_names(raw_languages: Any) -> list[str]:
    names: list[str] = []
    for entry in raw_languages or []:
        if isinstance(entry, dict) and entry.get("name"):
            names.append(str(entry["name"]))
        elif isinstance(entry, str):
            names.append(entry)
    return names


def _race_speed(race_index: str, default: int = 30) -> int:
    race = _srd_by_index("races").get(race_index) or {}
    return _as_int(race.get("speed"), default)


def _enrich_subrace(raw: dict[str, Any]) -> dict[str, Any]:
    index = str(raw.get("index") or "")
    parent = raw.get("race") or {}
    parent_index = str(parent.get("index") or "")
    parent_zh = _glossary_zh("races", parent_index) or parent.get("name")
    name_zh = _glossary_zh("subraces", index) or raw.get("name")
    ability_bonuses = _ability_bonus_dict(raw.get("ability_bonuses"))
    return {
        "id": index,
        "index": index,
        "name": raw.get("name"),
        "name_zh": name_zh,
        "zh_name": name_zh,
        "parent_race": parent_index,
        "parent_race_name": parent.get("name"),
        "parent_race_name_zh": parent_zh,
        "ability_bonuses": ability_bonuses,
        "ability_bonuses_raw": copy.deepcopy(raw.get("ability_bonuses") or []),
        "traits": _trait_records(raw.get("racial_traits")),
        "speed": _race_speed(parent_index, 30),
        "size": (_srd_by_index("races").get(parent_index) or {}).get("size"),
        "description": _join_text(raw.get("desc")),
        "source_book": "D&D 5e SRD 5.1",
    }


def list_dnd_subraces() -> list[dict[str, Any]]:
    """Exactly the four official SRD subraces."""

    return [_enrich_subrace(raw) for raw in _srd_raw("subraces")]


def _enrich_race(raw: dict[str, Any]) -> dict[str, Any]:
    index = str(raw.get("index") or "")
    name_zh = _glossary_zh("races", index) or raw.get("name")
    subrace_index = _srd_by_index("subraces")
    subraces = [
        _enrich_subrace(subrace_index[str(ref.get("index"))])
        for ref in raw.get("subraces") or []
        if isinstance(ref, dict) and str(ref.get("index")) in subrace_index
    ]
    description_parts = [
        raw.get("alignment"), raw.get("age"), raw.get("size_description"), raw.get("language_desc"),
    ]
    return {
        "id": index,
        "index": index,
        "name": raw.get("name"),
        "name_zh": name_zh,
        "zh_name": name_zh,
        "speed": _as_int(raw.get("speed"), 30),
        "size": raw.get("size"),
        "ability_bonuses": _ability_bonus_dict(raw.get("ability_bonuses")),
        "ability_bonuses_raw": copy.deepcopy(raw.get("ability_bonuses") or []),
        "traits": _trait_records(raw.get("traits")),
        "subraces": subraces,
        "languages": _language_names(raw.get("languages")),
        "language_desc": raw.get("language_desc") or "",
        "description": "\n".join(str(part) for part in description_parts if part),
        "source_book": "D&D 5e SRD 5.1",
    }


def list_dnd_races() -> list[dict[str, Any]]:
    """The nine main SRD races (subraces nested inside each record)."""

    return [_enrich_race(raw) for raw in _srd_raw("races")]


# ---------------------------------------------------------------------------
# Equipment and magic items
# ---------------------------------------------------------------------------

_COST_TO_GOLD = {"cp": 0.01, "sp": 0.1, "ep": 0.5, "gp": 1.0, "pp": 10.0}


def _cost_gold(cost: Any) -> float:
    if not isinstance(cost, dict):
        return 0.0
    return round(_as_float(cost.get("quantity"), 0) * _COST_TO_GOLD.get(str(cost.get("unit") or "gp"), 1.0), 4)


def _enrich_equipment(item: dict[str, Any]) -> dict[str, Any]:
    category = item.get("equipment_category") or {}
    damage = item.get("damage") or {}
    damage_type = damage.get("damage_type") or {}
    armor_category = str(item.get("armor_category") or "").lower()
    armor_class = item.get("armor_class") or {}
    record: dict[str, Any] = {
        "id": item.get("index"),
        "index": item.get("index"),
        "name": item.get("name"),
        "name_zh": item.get("name"),
        "zh_name": item.get("name"),
        "category": category.get("name"),
        "category_index": category.get("index"),
        "item_type": category.get("index"),
        "cost": copy.deepcopy(item.get("cost")),
        "price_gold": _cost_gold(item.get("cost")),
        "weight": item.get("weight"),
        "weapon_category": item.get("weapon_category"),
        "weapon_range": item.get("weapon_range"),
        "category_range": item.get("category_range"),
        "damage": copy.deepcopy(item.get("damage")),
        "damage_dice": (damage.get("damage_dice") or ""),
        "damage_type": damage_type.get("name"),
        "damage_type_index": damage_type.get("index"),
        "range": copy.deepcopy(item.get("range")),
        "properties": [str(prop.get("name") or "") for prop in item.get("properties") or []],
        "property_indexes": [str(prop.get("index") or "") for prop in item.get("properties") or []],
        "armor_category": item.get("armor_category"),
        "armor_class": copy.deepcopy(item.get("armor_class")),
        "str_minimum": item.get("str_minimum"),
        "stealth_disadvantage": bool(item.get("stealth_disadvantage", False)),
        "gear_category": copy.deepcopy(item.get("gear_category")),
        "vehicle_category": copy.deepcopy(item.get("vehicle_category")),
        "tool_category": copy.deepcopy(item.get("tool_category")),
        "desc": _join_text(item.get("desc")),
        "description": _join_text(item.get("desc")),
        "source_book": "D&D 5e SRD 5.1",
    }
    if armor_category in {"light", "medium", "heavy"}:
        record["armor_type"] = armor_category
        record["base_ac"] = _as_int(armor_class.get("base"), 10)
        record["dex_bonus"] = bool(armor_class.get("dex_bonus", False))
        record["dex_cap"] = armor_class.get("max_bonus")
        record["strength_req"] = item.get("str_minimum")
    elif str(item.get("index") or "") == "shield" or "shield" in str(item.get("name") or "").lower():
        record["armor_type"] = "shield"
        record["base_ac"] = 2
        record["dex_bonus"] = False
        record["dex_cap"] = 0
        record["strength_req"] = None
    return record


def list_dnd_equipment() -> list[dict[str, Any]]:
    """All 237 official SRD equipment entries."""

    return [_enrich_equipment(item) for item in _srd_raw("equipment")]


def _enrich_magic_item(item: dict[str, Any]) -> dict[str, Any]:
    rarity = item.get("rarity") or {}
    category = item.get("equipment_category") or {}
    index = str(item.get("index") or "")
    return {
        "id": index,
        "index": index,
        "name": item.get("name"),
        "name_zh": item.get("name"),
        "zh_name": item.get("name"),
        "rarity": rarity.get("name"),
        "category": category.get("name"),
        "category_index": category.get("index"),
        "item_type": category.get("index"),
        "variants": copy.deepcopy(item.get("variants") or []),
        "variant": bool(item.get("variant", False)),
        "desc": _join_text(item.get("desc")),
        "description": _join_text(item.get("desc")),
        "source_book": "D&D 5e SRD 5.1",
    }


def list_dnd_magic_items() -> list[dict[str, Any]]:
    """All 362 official SRD magic items."""

    return [_enrich_magic_item(item) for item in _srd_raw("magic_items")]


# ---------------------------------------------------------------------------
# Conditions, rule sections, skills, damage types and schools
# ---------------------------------------------------------------------------


def _enrich_condition(raw: dict[str, Any]) -> dict[str, Any]:
    index = str(raw.get("index") or "")
    glossary = _glossary_group("conditions").get(index) or {}
    description = _join_text(raw.get("desc"))
    return {
        "id": index,
        "index": index,
        "name": raw.get("name"),
        "name_zh": glossary.get("zh") or raw.get("name"),
        "zh_name": glossary.get("zh") or raw.get("name"),
        "description": description,
        "desc": description,
        "summary_zh": glossary.get("summary") or description,
        "mechanics": glossary.get("mechanics") or description,
        "source_book": "D&D 5e SRD 5.1",
    }


def list_dnd_conditions() -> list[dict[str, Any]]:
    """All 15 official SRD conditions with plain-Chinese mechanics."""

    return [_enrich_condition(raw) for raw in _srd_raw("conditions")]


@lru_cache(maxsize=1)
def _rule_category_map() -> dict[str, tuple[str, str]]:
    mapping: dict[str, tuple[str, str]] = {}
    for rule in _srd_raw("rules"):
        for subsection in rule.get("subsections") or []:
            index = str(subsection.get("index") or "")
            if index:
                mapping[index] = (str(rule.get("name") or ""), str(rule.get("index") or ""))
    return mapping


def _plain_summary(text: str, limit: int = 180) -> str:
    cleaned = re.sub(r"[#*_>`\-]+", " ", str(text or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:limit]


def _enrich_rule_section(raw: dict[str, Any]) -> dict[str, Any]:
    index = str(raw.get("index") or "")
    glossary = _glossary_group("rule_sections").get(index) or {}
    category, category_index = _rule_category_map().get(index, ("Rules", "rules"))
    desc = str(raw.get("desc") or "")
    return {
        "id": index,
        "index": index,
        "name": raw.get("name"),
        "zh_title": glossary.get("zh") or raw.get("name"),
        "name_zh": glossary.get("zh") or raw.get("name"),
        "desc": desc,
        "description": desc,
        "summary": glossary.get("summary") or _plain_summary(desc),
        "category": category,
        "category_index": category_index,
        "source_book": "D&D 5e SRD 5.1",
    }


def list_dnd_rule_sections() -> list[dict[str, Any]]:
    """All 33 official SRD rule sections, categorized by the SRD chapters."""

    return [_enrich_rule_section(raw) for raw in _srd_raw("rule_sections")]


def _enrich_skill(raw: dict[str, Any]) -> dict[str, Any]:
    index = str(raw.get("index") or "")
    ability = raw.get("ability_score") or {}
    ability_key = _ABILITY_INDEX_TO_KEY.get(str(ability.get("index") or "").lower())
    return {
        "id": index,
        "index": index,
        "name": raw.get("name"),
        "name_zh": _glossary_zh("skills", index) or raw.get("name"),
        "ability": ability_key or str(ability.get("name") or "").upper(),
        "ability_index": str(ability.get("index") or "").lower(),
        "desc": _join_text(raw.get("desc")),
        "description": _join_text(raw.get("desc")),
        "source_book": "D&D 5e SRD 5.1",
    }


def list_dnd_skills() -> list[dict[str, Any]]:
    return [_enrich_skill(raw) for raw in _srd_raw("skills")]


def list_dnd_damage_types() -> list[dict[str, Any]]:
    result = []
    for raw in _srd_raw("damage_types"):
        index = str(raw.get("index") or "")
        result.append({
            "id": index,
            "name": raw.get("name"),
            "name_zh": _glossary_zh("damage_types", index) or raw.get("name"),
            "desc": _join_text(raw.get("desc")),
            "description": _join_text(raw.get("desc")),
            "source_book": "D&D 5e SRD 5.1",
        })
    return result


def list_dnd_magic_schools() -> list[dict[str, Any]]:
    result = []
    for raw in _srd_raw("magic_schools"):
        index = str(raw.get("index") or "")
        result.append({
            "id": index,
            "name": raw.get("name"),
            "name_zh": _glossary_zh("magic_schools", index) or raw.get("name"),
            "desc": _join_text(raw.get("desc")),
            "description": _join_text(raw.get("desc")),
            "source_book": "D&D 5e SRD 5.1",
        })
    return result


# ---------------------------------------------------------------------------
# Legacy item/class/race lookups with official fallbacks
# ---------------------------------------------------------------------------


def get_item(item_id: str, ruleset: str | None = None) -> dict[str, Any] | None:
    """Look up a weapon / armor / equipment item across one or both rulesets."""

    targets = [normalize_ruleset(ruleset)] if ruleset else ["coc7e", "dnd5e"]
    for rules in targets:
        catalog = _CATALOGS[rules]
        groups = [
            ("weapon", catalog.get("weapons", [])),
            ("armor", catalog.get("armor", [])),
            ("equipment", catalog.get("equipment", [])),
            ("item", catalog.get("items", [])),
        ]
        for category, entries in groups:
            found = _resolve_entry(entries or [], item_id)
            if found:
                found.setdefault("category", category)
                found["ruleset"] = rules
                return found
        if rules == "dnd5e":
            official = _find_srd("equipment", item_id)
            if official is not None:
                enriched = _enrich_equipment(official)
                if enriched.get("armor_type") == "shield":
                    enriched["category"] = "shield"
                elif enriched.get("category_index") == "weapon":
                    enriched["category"] = "weapon"
                elif enriched.get("category_index") == "armor":
                    enriched["category"] = "armor"
                else:
                    enriched["category"] = "equipment"
                enriched["ruleset"] = "dnd5e"
                return enriched
            magic_item = _find_srd("magic_items", item_id)
            if magic_item is not None:
                enriched = _enrich_magic_item(magic_item)
                enriched["category"] = "magic_item"
                enriched["ruleset"] = "dnd5e"
                return enriched
    return None


def get_class(class_id: str) -> dict[str, Any] | None:
    legacy = _resolve_entry(_CATALOGS["dnd5e"].get("classes", []), class_id)
    if legacy is not None:
        return legacy
    official = _find_srd("classes", class_id)
    if official is None:
        return None
    target = str(official.get("index"))
    for entry in list_dnd_classes():
        if entry.get("id") == target:
            return entry
    return None


def get_race(race_id: str) -> dict[str, Any] | None:
    legacy = _resolve_entry(_CATALOGS["dnd5e"].get("races", []), race_id)
    if legacy is not None:
        return legacy
    official = _find_srd("races", race_id)
    if official is not None:
        target = str(official.get("index"))
        for entry in list_dnd_races():
            if entry.get("id") == target:
                return entry
    subrace = _find_srd("subraces", race_id)
    if subrace is not None:
        target = str(subrace.get("index"))
        for entry in list_dnd_subraces():
            if entry.get("id") == target:
                return entry
    return None


def get_occupation(name: str) -> dict[str, Any] | None:
    return _resolve_entry(_CATALOGS["coc7e"].get("occupations", []), name)


# ---------------------------------------------------------------------------
# CoC 7e compendium (tolerant loader; Worker 2 may provide the full file)
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _coc_compendium_raw() -> dict[str, Any]:
    try:
        with COC_COMPENDIUM_FILE.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
        return payload if isinstance(payload, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


_COC_BESTIARY_CACHE: tuple[tuple[bool, int, int], dict[str, Any]] | None = None


def _coc_bestiary_signature() -> tuple[bool, int, int]:
    try:
        stat = COC_BESTIARY_FILE.stat()
        return (True, stat.st_mtime_ns, stat.st_size)
    except OSError:
        return (False, 0, 0)


def _coc_bestiary_raw() -> dict[str, Any]:
    """Load coc7e_mythos_bestiary.json dynamically; re-reads if file appears/updates."""

    global _COC_BESTIARY_CACHE
    sig = _coc_bestiary_signature()
    if _COC_BESTIARY_CACHE is not None and _COC_BESTIARY_CACHE[0] == sig:
        return _COC_BESTIARY_CACHE[1]
    data: dict[str, Any] = {}
    if sig[0]:
        try:
            with COC_BESTIARY_FILE.open("r", encoding="utf-8") as handle:
                payload = json.load(handle)
            if isinstance(payload, dict):
                data = payload
        except (OSError, json.JSONDecodeError):
            data = {}
    _COC_BESTIARY_CACHE = (sig, data)
    return data


def _looks_like_entry(value: dict[str, Any]) -> bool:
    has_body = any(key in value for key in ("content", "desc", "description", "summary", "text", "chapters"))
    has_name = any(key in value for key in ("name", "title", "id", "name_zh"))
    return bool(has_body and has_name)


def _as_entries(value: Any, chapter: str | None = None) -> list[dict[str, Any]]:
    """Normalize list/dict compendium payloads into a flat entry list."""

    entries: list[dict[str, Any]] = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                entry = copy.deepcopy(item)
                entry.setdefault("chapter", chapter or entry.get("chapter") or "")
                entries.append(entry)
            elif isinstance(item, str):
                entries.append({"title": item, "name": item, "content": item,
                                "chapter": chapter or ""})
        return entries
    if isinstance(value, dict):
        if _looks_like_entry(value):
            entry = copy.deepcopy(value)
            entry.setdefault("chapter", chapter or entry.get("chapter") or "")
            return [entry]
        for key, item in value.items():
            if isinstance(item, dict):
                if isinstance(item.get("chapters"), list):
                    header = item.get("header") or item.get("title") or item.get("name") or key
                    for sub in item["chapters"]:
                        if isinstance(sub, dict):
                            entry = copy.deepcopy(sub)
                            entry.setdefault("id", sub.get("id") or f"{key}-{len(entries)}")
                            entry.setdefault("name", entry.get("title") or header)
                            entry.setdefault("header", header)
                            entry.setdefault("chapter", chapter or header)
                            entries.append(entry)
                    continue
                entry = copy.deepcopy(item)
                entry.setdefault("id", key)
                entry.setdefault("name", entry.get("title") or key)
                entry.setdefault("title", entry.get("name") or key)
                entry.setdefault("chapter", chapter or item.get("chapter") or key)
                entries.append(entry)
            elif isinstance(item, list):
                entries.extend(_as_entries(item, chapter or key))
            elif isinstance(item, str):
                entries.append({"id": key, "name": key, "title": key,
                                "content": item, "chapter": chapter or ""})
        return entries
    if isinstance(value, str):
        return [{"title": value, "name": value, "content": value, "chapter": chapter or ""}]
    return entries


def _compendium_group(*keys: str) -> Any:
    compendium = _coc_compendium_raw()
    for key in keys:
        value = compendium.get(key)
        if value:
            return value
    return None


def _catalog_coc_entries(key: str) -> list[dict[str, Any]]:
    return [copy.deepcopy(item) for item in (_CATALOGS["coc7e"].get(key) or []) if isinstance(item, dict)]


def _normalize_coc_skill(entry: dict[str, Any]) -> dict[str, Any]:
    item = copy.deepcopy(entry)
    name = item.get("name") or item.get("name_zh") or item.get("title") or ""
    name_en = item.get("name_en") or item.get("english_name") or item.get("name_english") or ""
    item.setdefault("id", item.get("index") or name_en or name)
    item["name"] = name
    item["name_zh"] = name
    item["name_en"] = name_en
    item["base"] = _as_int(item.get("base", item.get("base_value", item.get("value"))), 0)
    item.setdefault("description", item.get("desc") or "")
    item["ruleset"] = "coc7e"
    return item


def _normalize_coc_occupation(entry: dict[str, Any]) -> dict[str, Any]:
    item = copy.deepcopy(entry)
    name = item.get("name") or item.get("name_zh") or item.get("title") or ""
    item.setdefault("id", item.get("occupation_id") or item.get("index") or item.get("name_en") or name)
    item.setdefault("occupation_id", item.get("id"))
    item["name"] = name
    item["name_zh"] = name
    item["name_en"] = item.get("name_en") or item.get("english_name") or ""
    item.setdefault("description", item.get("desc") or "")
    item["ruleset"] = "coc7e"
    return item


def _normalize_coc_weapon(entry: dict[str, Any]) -> dict[str, Any]:
    item = copy.deepcopy(entry)
    name = item.get("name") or item.get("name_zh") or item.get("title") or ""
    item.setdefault("id", item.get("weapon_id") or item.get("index") or item.get("name_en") or name)
    item["name"] = name
    item["name_zh"] = name
    item["name_en"] = item.get("name_en") or item.get("english_name") or ""
    item.setdefault("damage", item.get("damage_dice") or "")
    item.setdefault("skill", item.get("skill") or item.get("attack_skill") or "格斗")
    item["ruleset"] = "coc7e"
    return item


def _normalize_coc_item(entry: dict[str, Any]) -> dict[str, Any]:
    item = copy.deepcopy(entry)
    name = item.get("name") or item.get("name_zh") or item.get("title") or ""
    item.setdefault("id", item.get("item_id") or item.get("index") or item.get("name_en") or name)
    item.setdefault("item_id", item.get("id"))
    item["name"] = name
    item["name_zh"] = name
    item["name_en"] = item.get("name_en") or item.get("english_name") or ""
    item.setdefault("description", item.get("desc") or "")
    item["ruleset"] = "coc7e"
    return item


def _normalize_coc_armor(entry: dict[str, Any]) -> dict[str, Any]:
    item = copy.deepcopy(entry)
    name = item.get("name") or item.get("name_zh") or item.get("title") or ""
    item.setdefault("id", item.get("armor_id") or item.get("index") or item.get("name_en") or name)
    item["name"] = name
    item["name_zh"] = name
    item["name_en"] = item.get("name_en") or item.get("english_name") or ""
    item["category"] = "armor"
    item["item_type"] = "armor"
    item.setdefault("protection", item.get("armor_value") or item.get("ac") or 0)
    item.setdefault("description", item.get("notes") or item.get("desc") or "")
    item["ruleset"] = "coc7e"
    return item


def list_coc_skills() -> list[dict[str, Any]]:
    source = _compendium_group("skills")
    entries = _as_entries(source) if source else _catalog_coc_entries("skills")
    return [_normalize_coc_skill(entry) for entry in entries]


def list_coc_occupations() -> list[dict[str, Any]]:
    source = _compendium_group("occupations")
    entries = _as_entries(source) if source else _catalog_coc_entries("occupations")
    return [_normalize_coc_occupation(entry) for entry in entries]


def list_coc_weapons() -> list[dict[str, Any]]:
    source = _compendium_group("weapons")
    entries = _as_entries(source) if source else _catalog_coc_entries("weapons")
    return [_normalize_coc_weapon(entry) for entry in entries]


def list_coc_items() -> list[dict[str, Any]]:
    source = _compendium_group("items", "equipment", "gear")
    entries = _as_entries(source) if source else _catalog_coc_entries("items")
    return [_normalize_coc_item(entry) for entry in entries]


def list_coc_armor() -> list[dict[str, Any]]:
    """CoC 7e body armor entries (protection value, era, price)."""

    source = _compendium_group("armor", "armors", "armours")
    entries = _as_entries(source) if source else []
    return [_normalize_coc_armor(entry) for entry in entries]


def _normalize_coc_monster(entry: dict[str, Any]) -> dict[str, Any]:
    item = copy.deepcopy(entry)
    name = str(item.get("name") or item.get("name_zh") or item.get("title") or "").strip()
    name_en = str(item.get("en_name") or item.get("name_en") or item.get("english_name") or "").strip()
    item_id = str(item.get("id") or item.get("index") or name_en or name).strip()
    item["id"] = item_id
    item["index"] = item_id
    item["name"] = name or name_en or item_id
    item["name_zh"] = name or name_en or item_id
    item["zh_name"] = item["name_zh"]
    item["name_en"] = name_en
    item["en_name"] = name_en
    item["armor"] = _as_int(item.get("armor"), 0)
    item["hp"] = _as_int(item.get("hp"), 10)
    item["mp"] = _as_int(item.get("mp"), 10)
    item["dodge"] = _as_int(item.get("dodge"), 30)
    item.setdefault("san_loss", "0/1D6")
    item.setdefault("attacks", [])
    item.setdefault("special_rules", [])
    item.setdefault("description", "")
    item["ruleset"] = "coc7e"
    item.setdefault("source_book", "CoC 7e 守秘人规则书与神话图鉴")
    return item


def _normalize_coc_spell(entry: dict[str, Any]) -> dict[str, Any]:
    item = copy.deepcopy(entry)
    name = str(item.get("name") or item.get("name_zh") or item.get("title") or "").strip()
    name_en = str(item.get("en_name") or item.get("name_en") or item.get("english_name") or "").strip()
    item_id = str(item.get("id") or item.get("index") or name_en or name).strip()
    item["id"] = item_id
    item["index"] = item_id
    item["name"] = name or name_en or item_id
    item["name_zh"] = name or name_en or item_id
    item["zh_name"] = item["name_zh"]
    item["name_en"] = name_en
    item["en_name"] = name_en
    item.setdefault("mp_cost", "1")
    item.setdefault("san_cost", "1D4")
    item["pow_cost"] = _as_int(item.get("pow_cost"), 0)
    effect = str(item.get("effect") or item.get("description") or item.get("desc") or "").strip()
    item["effect"] = effect
    item["description"] = effect
    item["ruleset"] = "coc7e"
    item.setdefault("source_book", "CoC 7e 神话法术典籍")
    return item


def list_coc_monsters() -> list[dict[str, Any]]:
    """All CoC 7e Mythos & mundane creatures from coc7e_mythos_bestiary.json."""

    raw = _coc_bestiary_raw().get("monsters") or []
    return [_normalize_coc_monster(entry) for entry in raw if isinstance(entry, dict)]


def get_coc_monster(query: str) -> dict[str, Any] | None:
    """Resolve a CoC 7e creature by id, Chinese name, or English name."""

    needle = _norm_name(query)
    if not needle:
        return None
    for entry in list_coc_monsters():
        for field in ("id", "name", "name_zh", "name_en", "en_name"):
            if _norm_name(entry.get(field)) == needle:
                return entry
    compact = _compact_text(needle)
    for entry in list_coc_monsters():
        for field in ("id", "name", "name_zh", "name_en", "en_name"):
            if compact and compact == _compact_text(entry.get(field)):
                return entry
    return None


def list_coc_spells() -> list[dict[str, Any]]:
    """All CoC 7e Mythos spells from coc7e_mythos_bestiary.json."""

    raw = _coc_bestiary_raw().get("mythos_spells") or _coc_bestiary_raw().get("spells") or []
    return [_normalize_coc_spell(entry) for entry in raw if isinstance(entry, dict)]


def get_coc_spell(query: str) -> dict[str, Any] | None:
    """Resolve a CoC 7e Mythos spell by id, Chinese name, or English name."""

    needle = _norm_name(query)
    if not needle:
        return None
    for entry in list_coc_spells():
        for field in ("id", "name", "name_zh", "name_en", "en_name"):
            if _norm_name(entry.get(field)) == needle:
                return entry
    compact = _compact_text(needle)
    for entry in list_coc_spells():
        for field in ("id", "name", "name_zh", "name_en", "en_name"):
            if compact and compact == _compact_text(entry.get(field)):
                return entry
    return None


def list_coc_age_modifiers() -> list[dict[str, Any]]:
    """All 7 CoC 7e age modifier brackets from coc7e_mythos_bestiary.json."""

    raw = _coc_bestiary_raw().get("age_modifiers") or []
    return [copy.deepcopy(entry) for entry in raw if isinstance(entry, dict)]


# Authentic CoC 7e rule concepts kept as a fallback so Chinese rule search
# (寡不敌众 / 重伤 / 自动连射) works even before the full compendium lands.
_COC_FALLBACK_RULES = [
    {
        "id": "major-wound", "title": "重伤", "name": "重伤", "name_en": "Major Wound",
        "chapter": "战斗", "header": "伤害与治疗",
        "summary": "单次伤害达到最大生命值一半或以上时造成重伤。",
        "content": "单次攻击造成的伤害若达到角色最大生命值的一半或以上，即为重伤。受害者需进行一次体质（CON）检定，失败则昏迷；若伤害达到或超过最大生命值，角色陷入濒死状态，需要急救或医学检定稳定伤势。",
    },
    {
        "id": "automatic-fire", "title": "自动连射", "name": "自动连射", "name_en": "Automatic Fire",
        "chapter": "战斗", "header": "射击规则",
        "summary": "自动武器可短点射或全自动扫射，消耗弹药并进行多次攻击检定。",
        "content": "自动武器可进行短点射或全自动连射。连射消耗相应弹药，按武器射速进行多次攻击或一次扫射检定；扫射时守秘人可给予惩罚骰，命中后按每次命中分别结算伤害。",
    },
    {
        "id": "outnumbered", "title": "寡不敌众", "name": "寡不敌众", "name_en": "Outnumbered",
        "chapter": "战斗", "header": "近战修正",
        "summary": "近战中被多名敌人围攻时，守秘人可给予攻击方奖励骰或额外攻击机会。",
        "content": "当一名角色在近战中同时面对多名敌人时，即处于寡不敌众的劣势。守秘人可据此给予围攻方奖励骰、额外攻击机会或提高攻击难度，具体由战斗情境裁定。",
    },
]


def _normalize_coc_rule(entry: dict[str, Any]) -> dict[str, Any]:
    item = copy.deepcopy(entry)
    title = item.get("title") or item.get("name") or item.get("id") or ""
    content = (
        item.get("content") or item.get("desc") or item.get("description")
        or item.get("text") or item.get("body") or ""
    )
    if not content and isinstance(item.get("chapters"), list):
        content = "\n".join(
            str(chapter.get("content") or chapter.get("desc") or "")
            for chapter in item["chapters"] if isinstance(chapter, dict)
        )
    item["id"] = item.get("id") or item.get("index") or title
    item["title"] = title
    item["name"] = item.get("name") or title
    item["name_en"] = item.get("name_en") or item.get("english_name") or ""
    item["chapter"] = item.get("chapter") or item.get("category") or ""
    item["header"] = item.get("header") or item.get("section") or ""
    item["content"] = str(content)
    item["summary"] = item.get("summary") or _plain_summary(str(content))
    item["ruleset"] = "coc7e"
    return item


def _catalog_rule_sections() -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = []
    labels = {
        "luck": ("幸运", "Luck"),
        "pushed_rolls": ("推动检定", "Pushed Rolls"),
        "growth": ("成长检定", "Skill Growth"),
        "thresholds": ("成功等级", "Success Levels"),
        "movement": ("移动", "Movement"),
        "sanity_loss": ("理智损失", "Sanity Loss"),
        "damage_bonus_build": ("伤害加值与体格", "Damage Bonus and Build"),
    }
    catalog = _CATALOGS["coc7e"]
    for key, (zh, en) in labels.items():
        value = catalog.get(key)
        if not value:
            continue
        content = json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)
        sections.append({
            "id": f"coc-{key}", "title": zh, "name": zh, "name_en": en,
            "chapter": "核心规则", "header": en, "content": content,
            "summary": _plain_summary(content), "ruleset": "coc7e",
        })
    return sections


def list_coc_rule_sections() -> list[dict[str, Any]]:
    source = _compendium_group("rule_sections", "rules", "chapters")
    has_compendium = bool(source)
    entries = _as_entries(source) if has_compendium else _catalog_rule_sections()
    normalized = [_normalize_coc_rule(entry) for entry in entries]
    # The three compact fallback concepts exist only to keep Chinese rule
    # search useful before the full compendium is installed.  Once the
    # compendium is present its 15 authored chapters already cover these
    # concepts, so do not pad the published chapter list with duplicates.
    if not has_compendium:
        seen: set[str] = set()
        for entry in normalized:
            seen.add(str(entry.get("id") or "").lower())
            seen.add(str(entry.get("title") or "").lower())
        for fallback in _COC_FALLBACK_RULES:
            if str(fallback["id"]).lower() in seen or str(fallback["title"]).lower() in seen:
                continue
            normalized.append(_normalize_coc_rule(fallback))
    return normalized


def get_coc_compendium() -> dict[str, Any]:
    """Return the full CoC 7e compendium, falling back to the core catalog."""

    raw = _coc_compendium_raw()
    if raw:
        result = copy.deepcopy(raw)
        result.setdefault("ruleset", "coc7e")
        result.setdefault("label", "CoC 7e 完整规则与查表")
        return result
    catalog = _CATALOGS["coc7e"]
    return {
        "ruleset": "coc7e",
        "label": "CoC 7e 完整规则与查表",
        "skills": list_coc_skills(),
        "occupations": list_coc_occupations(),
        "weapons": list_coc_weapons(),
        "items": list_coc_items(),
        "rule_sections": list_coc_rule_sections(),
        "madness": copy.deepcopy(catalog.get("madness") or {}),
        "sanity_loss": copy.deepcopy(catalog.get("sanity_loss") or {}),
        "presets": copy.deepcopy(catalog.get("presets") or []),
    }


# ---------------------------------------------------------------------------
# Live rulebook coverage statistics
# ---------------------------------------------------------------------------


def _coc_madness_lists() -> tuple[list[Any], list[Any]]:
    raw = _coc_compendium_raw()
    madness = raw.get("madness") if isinstance(raw.get("madness"), dict) else {}
    if not madness:
        madness = _CATALOGS["coc7e"].get("madness") or {}
    phobias = raw.get("phobias") or madness.get("phobias") or []
    manias = raw.get("manias") or madness.get("manias") or []
    return list(phobias), list(manias)


def get_rulebook_coverage_stats() -> dict[str, Any]:
    """Real live counts for the rules library, computed from loaded data."""

    dnd_counts = {
        "spells": len(_srd_raw("spells")),
        "monsters": len(_srd_raw("monsters")),
        "classes": len(_srd_raw("classes")),
        "subraces": len(_srd_raw("subraces")),
        "races": len(_srd_raw("races")),
        "equipment": len(_srd_raw("equipment")),
        "magic_items": len(_srd_raw("magic_items")),
        "conditions": len(_srd_raw("conditions")),
        "rule_sections": len(_srd_raw("rule_sections")),
        "skills": len(_srd_raw("skills")),
        "damage_types": len(_srd_raw("damage_types")),
        "magic_schools": len(_srd_raw("magic_schools")),
        "features": len(_srd_raw("features")),
        "levels": len(_srd_raw("levels")),
    }
    dnd_counts["total_entries"] = _srd_total_entries()
    dnd_counts["label"] = "D&D 5e SRD 5.1 完整版"

    coc_skills = list_coc_skills()
    coc_occupations = list_coc_occupations()
    coc_weapons = list_coc_weapons()
    coc_armor = list_coc_armor()
    coc_items = list_coc_items()
    coc_rules = list_coc_rule_sections()
    coc_monsters = list_coc_monsters()
    coc_spells = list_coc_spells()
    phobias, manias = _coc_madness_lists()
    coc_total = (
        len(coc_skills) + len(coc_occupations) + len(coc_weapons)
        + len(coc_armor) + len(coc_items) + len(coc_rules)
        + len(coc_monsters) + len(coc_spells)
        + len(phobias) + len(manias)
    )
    coc_counts = {
        "label": "CoC 7e 完整规则与查表",
        "skills": len(coc_skills),
        "occupations": len(coc_occupations),
        "weapons": len(coc_weapons),
        "armor": len(coc_armor),
        "items": len(coc_items),
        "rule_sections": len(coc_rules),
        "monsters": len(coc_monsters),
        "spells": len(coc_spells),
        "phobias": len(phobias),
        "manias": len(manias),
        "core_entries": coc_total,
        "total_entries": len(_coc_search_documents()),
    }
    return {
        "dnd5e": dnd_counts,
        "coc7e": coc_counts,
        "total_entries": dnd_counts["total_entries"] + coc_counts["total_entries"],
    }


# ---------------------------------------------------------------------------
# Search document construction
# ---------------------------------------------------------------------------


def _make_doc(
    *,
    doc_id: str,
    title: str,
    zh_title: str,
    ruleset: str,
    category: str,
    source_book: str,
    summary: str,
    details: dict[str, Any],
    text: str,
    page_num: int | None = None,
    extra_titles: Iterable[str] = (),
) -> dict[str, Any]:
    combined = f"{title}\n{zh_title}\n{text}"
    terms: list[str] = []
    for candidate in (title, zh_title, doc_id, *extra_titles):
        if candidate:
            terms.append(str(candidate).lower())
    return {
        "id": str(doc_id),
        "title": str(title),
        "zh_title": str(zh_title or title),
        "ruleset": ruleset,
        "category": category,
        "source_book": source_book,
        "page_num": page_num,
        "summary": str(summary or "")[:240],
        "details": details,
        "text": combined,
        "_title_terms": terms,
        "_text_lower": combined.lower(),
    }


def _monster_search_text(monster: dict[str, Any]) -> str:
    abilities = " ".join(
        str(item.get("name") or "") + " " + str(item.get("desc") or "")
        for group in ("special_abilities", "actions", "reactions", "legendary_actions")
        for item in monster.get(group) or []
    )
    return (
        f"{monster.get('name')} {monster.get('name_zh')} {monster.get('size')} "
        f"{monster.get('type')} {monster.get('alignment')} CR {monster.get('cr')} "
        f"AC {monster.get('ac')} HP {monster.get('hp')} {abilities} "
        f"{monster.get('languages')} {monster.get('senses')}"
    )


@lru_cache(maxsize=1)
def _dnd_search_documents() -> tuple[dict[str, Any], ...]:
    docs: list[dict[str, Any]] = []

    for spell in _srd_raw("spells"):
        record = _enrich_official_spell(spell)
        text = (
            f"{record['name']} {record['zh_name']} level {record['level']} "
            f"{record['school']} {' '.join(record['classes'])} {record['desc']} "
            f"{record['higher_level']} {record['damage_dice']} {record['damage_type']} "
            f"{record['save_ability']} {record['casting_time']} {record['range']}"
        )
        docs.append(_make_doc(
            doc_id=record["id"], title=record["name"], zh_title=record["zh_name"],
            ruleset="dnd5e", category="spell", source_book="D&D 5e SRD 5.1",
            summary=record["desc"][:200], details=record, text=text,
        ))

    for monster in _srd_raw("monsters"):
        record = _enrich_monster(monster)
        docs.append(_make_doc(
            doc_id=record["id"], title=record["name"], zh_title=record["zh_name"],
            ruleset="dnd5e", category="monster", source_book="D&D 5e SRD 5.1",
            summary=f"CR {record['cr']}，{record['size']} {record['type']}，AC {record['ac']}，HP {record['hp']}",
            details=record, text=_monster_search_text(record),
        ))

    for record in list_dnd_classes():
        feature_text = " ".join(str(item.get("name") or "") for item in record["features"])
        subclass_text = " ".join(str(item.get("name") or "") for item in record["subclasses"])
        docs.append(_make_doc(
            doc_id=record["id"], title=record["name"], zh_title=record["name_zh"],
            ruleset="dnd5e", category="class", source_book="D&D 5e SRD 5.1",
            summary=record["description"], details=record,
            text=f"{record['name']} {record['name_zh']} d{record['hit_die']} "
                 f"{' '.join(record['saving_throws'])} {record['description']} "
                 f"{feature_text} {subclass_text} {record['spellcasting_ability']}",
        ))

    for record in list_dnd_races():
        trait_text = " ".join(str(item.get("name") or "") + " " + str(item.get("desc") or "")
                              for item in record["traits"])
        docs.append(_make_doc(
            doc_id=record["id"], title=record["name"], zh_title=record["name_zh"],
            ruleset="dnd5e", category="race", source_book="D&D 5e SRD 5.1",
            summary=record["description"][:200], details=record,
            text=f"{record['name']} {record['name_zh']} speed {record['speed']} "
                 f"{record['size']} {' '.join(record['languages'])} {record['description']} {trait_text}",
        ))
    for record in list_dnd_subraces():
        trait_text = " ".join(str(item.get("name") or "") + " " + str(item.get("desc") or "")
                              for item in record["traits"])
        docs.append(_make_doc(
            doc_id=record["id"], title=record["name"], zh_title=record["name_zh"],
            ruleset="dnd5e", category="race", source_book="D&D 5e SRD 5.1",
            summary=record["description"][:200], details=record,
            text=f"{record['name']} {record['name_zh']} {record['parent_race_name']} "
                 f"speed {record['speed']} {record['description']} {trait_text}",
        ))

    for record in list_dnd_equipment():
        category = record.get("category_index") or "equipment"
        if category not in {"weapon", "armor"}:
            category = "equipment"
        docs.append(_make_doc(
            doc_id=record["id"], title=record["name"], zh_title=record["name_zh"],
            ruleset="dnd5e", category=category, source_book="D&D 5e SRD 5.1",
            summary=f"{record.get('category') or ''} {record.get('damage_dice') or ''} {record.get('description') or ''}".strip()[:200],
            details=record,
            text=f"{record['name']} {record.get('category')} {record.get('damage_dice')} "
                 f"{record.get('damage_type')} {' '.join(record.get('properties') or [])} "
                 f"{record.get('description')} {record.get('price_gold')}",
        ))

    for record in list_dnd_magic_items():
        docs.append(_make_doc(
            doc_id=record["id"], title=record["name"], zh_title=record["name_zh"],
            ruleset="dnd5e", category="magic_item", source_book="D&D 5e SRD 5.1",
            summary=(record.get("description") or "")[:200], details=record,
            text=f"{record['name']} {record.get('rarity')} {record.get('category')} {record.get('description')}",
        ))

    for record in list_dnd_conditions():
        docs.append(_make_doc(
            doc_id=record["id"], title=record["name"], zh_title=record["name_zh"],
            ruleset="dnd5e", category="condition", source_book="D&D 5e SRD 5.1",
            summary=record["summary_zh"], details=record,
            text=f"{record['name']} {record['name_zh']} {record['description']} "
                 f"{record['summary_zh']} {record['mechanics']}",
        ))

    for record in list_dnd_rule_sections():
        docs.append(_make_doc(
            doc_id=record["id"], title=record["name"], zh_title=record["zh_title"],
            ruleset="dnd5e", category="rule", source_book="D&D 5e SRD 5.1",
            summary=record["summary"], details=record,
            text=f"{record['name']} {record['zh_title']} {record['category']} "
                 f"{record['desc']} {record['summary']}",
        ))

    for raw in _srd_raw("rules"):
        index = str(raw.get("index") or "")
        subsection_names = " ".join(str(sub.get("name") or "") for sub in raw.get("subsections") or [])
        docs.append(_make_doc(
            doc_id=index, title=raw.get("name") or index, zh_title=raw.get("name") or index,
            ruleset="dnd5e", category="rule", source_book="D&D 5e SRD 5.1",
            summary=_plain_summary(raw.get("desc") or ""), details=copy.deepcopy(raw),
            text=f"{raw.get('name')} {raw.get('desc')} {subsection_names}",
        ))

    for record in list_dnd_skills():
        docs.append(_make_doc(
            doc_id=record["id"], title=record["name"], zh_title=record["name_zh"],
            ruleset="dnd5e", category="skill", source_book="D&D 5e SRD 5.1",
            summary=f"{record['name']}（{record['name_zh']}）— {record['ability']}", details=record,
            text=f"{record['name']} {record['name_zh']} {record['ability']} {record['description']}",
        ))

    for record in list_dnd_damage_types():
        docs.append(_make_doc(
            doc_id=f"damage-{record['id']}", title=record["name"], zh_title=record["name_zh"],
            ruleset="dnd5e", category="rule", source_book="D&D 5e SRD 5.1",
            summary=_plain_summary(record["description"]), details=record,
            text=f"{record['name']} {record['name_zh']} {record['description']}",
        ))
    for record in list_dnd_magic_schools():
        docs.append(_make_doc(
            doc_id=f"school-{record['id']}", title=record["name"], zh_title=record["name_zh"],
            ruleset="dnd5e", category="rule", source_book="D&D 5e SRD 5.1",
            summary=_plain_summary(record["description"]), details=record,
            text=f"{record['name']} {record['name_zh']} {record['description']}",
        ))

    for raw in _srd_raw("ability_scores"):
        docs.append(_make_doc(
            doc_id=f"ability-{raw.get('index')}", title=raw.get("full_name") or raw.get("name"),
            zh_title=_glossary_group("abilities").get(str(raw.get("index")), raw.get("name")),
            ruleset="dnd5e", category="rule", source_book="D&D 5e SRD 5.1",
            summary=_plain_summary(_join_text(raw.get("desc"))), details=copy.deepcopy(raw),
            text=f"{raw.get('name')} {raw.get('full_name')} {_join_text(raw.get('desc'))}",
        ))
    for raw in _srd_raw("alignments"):
        docs.append(_make_doc(
            doc_id=f"alignment-{raw.get('index')}", title=raw.get("name"),
            zh_title=raw.get("name"), ruleset="dnd5e", category="rule",
            source_book="D&D 5e SRD 5.1", summary=_plain_summary(raw.get("desc")),
            details=copy.deepcopy(raw), text=f"{raw.get('name')} {raw.get('desc')}",
        ))
    for raw in _srd_raw("backgrounds"):
        docs.append(_make_doc(
            doc_id=f"background-{raw.get('index')}", title=raw.get("name"), zh_title=raw.get("name"),
            ruleset="dnd5e", category="rule", source_book="D&D 5e SRD 5.1",
            summary=_plain_summary(raw.get("feature", {}).get("desc") if isinstance(raw.get("feature"), dict) else ""),
            details=copy.deepcopy(raw),
            text=f"{raw.get('name')} {raw.get('feature')} {raw.get('starting_proficiencies')}",
        ))
    for raw in _srd_raw("equipment_categories"):
        docs.append(_make_doc(
            doc_id=f"equipment-category-{raw.get('index')}", title=raw.get("name"),
            zh_title=raw.get("name"), ruleset="dnd5e", category="equipment",
            source_book="D&D 5e SRD 5.1", summary="装备分类", details=copy.deepcopy(raw),
            text=f"{raw.get('name')} equipment category",
        ))
    for raw in _srd_raw("feats"):
        docs.append(_make_doc(
            doc_id=f"feat-{raw.get('index')}", title=raw.get("name"), zh_title=raw.get("name"),
            ruleset="dnd5e", category="rule", source_book="D&D 5e SRD 5.1",
            summary=_plain_summary(_join_text(raw.get("desc"))), details=copy.deepcopy(raw),
            text=f"{raw.get('name')} {_join_text(raw.get('desc'))}",
        ))
    for raw in _srd_raw("languages"):
        docs.append(_make_doc(
            doc_id=f"language-{raw.get('index')}", title=raw.get("name"), zh_title=raw.get("name"),
            ruleset="dnd5e", category="rule", source_book="D&D 5e SRD 5.1",
            summary=f"{raw.get('name')} ({raw.get('type')})", details=copy.deepcopy(raw),
            text=f"{raw.get('name')} {raw.get('type')} {' '.join(str(x) for x in raw.get('typical_speakers') or [])}",
        ))
    for raw in _srd_raw("levels"):
        class_name = str((raw.get("class") or {}).get("name") or "")
        features = " ".join(str(item.get("name") or "") for item in raw.get("features") or [])
        docs.append(_make_doc(
            doc_id=f"level-{raw.get('index')}", title=f"{class_name} 等级 {raw.get('level')}",
            zh_title=f"{class_name} {raw.get('level')} 级", ruleset="dnd5e", category="class",
            source_book="D&D 5e SRD 5.1", summary=f"{class_name} level {raw.get('level')}：{features}",
            details=copy.deepcopy(raw),
            text=f"{class_name} level {raw.get('level')} {features} {raw.get('class_specific')}",
        ))
    for raw in _srd_raw("features"):
        class_name = str((raw.get("class") or {}).get("name") or "")
        docs.append(_make_doc(
            doc_id=f"feature-{raw.get('index')}", title=raw.get("name"),
            zh_title=raw.get("name"), ruleset="dnd5e", category="class",
            source_book="D&D 5e SRD 5.1",
            summary=f"{class_name} {raw.get('level')} 级特性：" + _plain_summary(_join_text(raw.get("desc")), 120),
            details=copy.deepcopy(raw),
            text=f"{raw.get('name')} {class_name} level {raw.get('level')} {_join_text(raw.get('desc'))}",
        ))
    for raw in _srd_raw("proficiencies"):
        docs.append(_make_doc(
            doc_id=f"proficiency-{raw.get('index')}", title=raw.get("name"), zh_title=raw.get("name"),
            ruleset="dnd5e", category="rule", source_book="D&D 5e SRD 5.1",
            summary=f"{raw.get('type')} proficiency", details=copy.deepcopy(raw),
            text=f"{raw.get('name')} {raw.get('type')} {' '.join(str(x.get('name')) for x in raw.get('classes') or [])}",
        ))
    for raw in _srd_raw("subclasses"):
        class_name = str((raw.get("class") or {}).get("name") or "")
        docs.append(_make_doc(
            doc_id=f"subclass-{raw.get('index')}", title=raw.get("name"), zh_title=raw.get("name"),
            ruleset="dnd5e", category="class", source_book="D&D 5e SRD 5.1",
            summary=_plain_summary(_join_text(raw.get("desc"))), details=copy.deepcopy(raw),
            text=f"{raw.get('name')} {raw.get('subclass_flavor')} {class_name} {_join_text(raw.get('desc'))}",
        ))
    for raw in _srd_raw("traits"):
        docs.append(_make_doc(
            doc_id=f"trait-{raw.get('index')}", title=raw.get("name"), zh_title=raw.get("name"),
            ruleset="dnd5e", category="race", source_book="D&D 5e SRD 5.1",
            summary=_plain_summary(_join_text(raw.get("desc"))), details=copy.deepcopy(raw),
            text=f"{raw.get('name')} {_join_text(raw.get('desc'))}",
        ))
    for raw in _srd_raw("weapon_properties"):
        docs.append(_make_doc(
            doc_id=f"weapon-property-{raw.get('index')}", title=raw.get("name"), zh_title=raw.get("name"),
            ruleset="dnd5e", category="equipment", source_book="D&D 5e SRD 5.1",
            summary=_plain_summary(_join_text(raw.get("desc"))), details=copy.deepcopy(raw),
            text=f"{raw.get('name')} {_join_text(raw.get('desc'))}",
        ))
    return tuple(docs)


_COC_DOCS_CACHE: tuple[tuple[bool, int, int], tuple[dict[str, Any], ...]] | None = None


def _coc_search_documents() -> tuple[dict[str, Any], ...]:
    global _COC_DOCS_CACHE
    sig = _coc_bestiary_signature()
    if _COC_DOCS_CACHE is not None and _COC_DOCS_CACHE[0] == sig:
        return _COC_DOCS_CACHE[1]
    docs: list[dict[str, Any]] = []
    for record in list_coc_skills():
        docs.append(_make_doc(
            doc_id=f"coc-skill-{record.get('id')}", title=str(record.get("name") or ""),
            zh_title=str(record.get("name_zh") or record.get("name") or ""),
            ruleset="coc7e", category="skill", source_book="CoC 7e 完整规则与查表",
            summary=f"基础值 {record.get('base')}%", details=record,
            text=f"{record.get('name')} {record.get('name_en')} base {record.get('base')} skill",
            extra_titles=[str(record.get("name_en") or "")],
        ))
    for record in list_coc_occupations():
        skills = record.get("occupation_skills") or {}
        skill_text = " ".join(str(key) for key in skills) if isinstance(skills, dict) else " ".join(str(x) for x in skills or [])
        docs.append(_make_doc(
            doc_id=f"coc-occupation-{record.get('id')}", title=str(record.get("name") or ""),
            zh_title=str(record.get("name_zh") or record.get("name") or ""),
            ruleset="coc7e", category="occupation", source_book="CoC 7e 完整规则与查表",
            summary=str(record.get("description") or "")[:200], details=record,
            text=f"{record.get('name')} {record.get('name_en')} {record.get('description')} {skill_text}",
            extra_titles=[str(record.get("name_en") or "")],
        ))
    for record in list_coc_weapons():
        docs.append(_make_doc(
            doc_id=f"coc-weapon-{record.get('id')}", title=str(record.get("name") or ""),
            zh_title=str(record.get("name_zh") or record.get("name") or ""),
            ruleset="coc7e", category="weapon", source_book="CoC 7e 完整规则与查表",
            summary=f"伤害 {record.get('damage')}，技能 {record.get('skill')}，射程 {record.get('range')}",
            details=record,
            text=f"{record.get('name')} {record.get('name_en')} damage {record.get('damage')} "
                 f"{record.get('damage_type')} {record.get('skill')} {record.get('range')} "
                 f"malfunction {record.get('malfunction')}",
            extra_titles=[str(record.get("name_en") or "")],
        ))
    for record in list_coc_armor():
        docs.append(_make_doc(
            doc_id=f"coc-armor-{record.get('id')}", title=str(record.get("name") or ""),
            zh_title=str(record.get("name_zh") or record.get("name") or ""),
            ruleset="coc7e", category="armor", source_book="CoC 7e 完整规则与查表",
            summary=f"护甲值 {record.get('protection')}，{record.get('era') or ''}",
            details=record,
            text=f"{record.get('name')} {record.get('name_en')} armor protection "
                 f"{record.get('protection')} {record.get('era')} {record.get('price')} "
                 f"{record.get('description')}",
            extra_titles=[str(record.get("name_en") or "")],
        ))
    for record in list_coc_items():
        docs.append(_make_doc(
            doc_id=f"coc-item-{record.get('id')}", title=str(record.get("name") or ""),
            zh_title=str(record.get("name_zh") or record.get("name") or ""),
            ruleset="coc7e", category="equipment", source_book="CoC 7e 完整规则与查表",
            summary=str(record.get("description") or "")[:200], details=record,
            text=f"{record.get('name')} {record.get('name_en')} {record.get('description')} {record.get('item_type')}",
            extra_titles=[str(record.get("name_en") or "")],
        ))
    for record in list_coc_rule_sections():
        title = str(record.get("title") or record.get("name") or "")
        docs.append(_make_doc(
            doc_id=f"coc-rule-{record.get('id')}", title=title,
            zh_title=str(record.get("name_zh") or record.get("name") or title),
            ruleset="coc7e", category="rule", source_book="CoC 7e 完整规则与查表",
            summary=str(record.get("summary") or record.get("content") or "")[:200],
            details=record,
            text=f"{title} {record.get('name_en')} {record.get('chapter')} "
                 f"{record.get('header')} {record.get('content')} {record.get('summary')}",
            extra_titles=[str(record.get("name_en") or "")],
        ))
    compendium = get_coc_compendium()
    madness = _CATALOGS["coc7e"].get("madness") or {}

    # Complete 1D10 real-time / summary bouts from the compendium.
    for table_key, label in (
        ("realtime_madness_1d10", "即时疯狂"),
        ("summary_madness_1d10", "总结疯狂"),
    ):
        for entry in compendium.get(table_key) or []:
            if isinstance(entry, dict):
                roll = _as_int(entry.get("roll"), 0)
                title = str(entry.get("title") or entry.get("name") or f"发作 {roll}")
                title_en = str(entry.get("title_en") or entry.get("name_en") or "")
                content = str(entry.get("text") or entry.get("description") or "")
                details = dict(entry)
                details.update({"kind": table_key, "roll": roll, "name": title,
                                "name_en": title_en, "content": content})
                summary = f"{label} 1D10={roll}：{content}"
                doc_title = f"{title}（{label} {roll}）"
            else:
                title = str(entry)
                roll = 0
                title_en = ""
                content = title
                details = {"kind": table_key, "name": title, "content": content}
                summary = f"{label}：{title}"
                doc_title = f"{title}（{label}）"
            docs.append(_make_doc(
                doc_id=f"coc-madness-{table_key}-{roll or title}", title=doc_title,
                zh_title=title, ruleset="coc7e", category="madness",
                source_book="CoC 7e 完整规则与查表", summary=summary,
                details=details,
                text=f"{label} {table_key} 1D10 {roll} {title} {title_en} {content}",
                extra_titles=[title, title_en],
            ))

    # Every phobia / mania from the compendium (34 + 34), not a subset.
    phobias, manias = _coc_madness_lists()
    for field, label, entries in (
        ("phobias", "恐惧症", phobias),
        ("manias", "躁狂症", manias),
    ):
        for item in entries:
            if isinstance(item, dict):
                name = str(item.get("name") or item.get("name_zh") or item.get("title") or "")
                name_en = str(item.get("name_en") or item.get("english_name") or "")
                description = str(
                    item.get("description") or item.get("desc") or item.get("text") or ""
                )
                details = dict(item)
                details.update({"kind": field, "name": name, "name_en": name_en,
                                "description": description, "content": description})
            else:
                name = str(item)
                name_en = ""
                description = name
                details = {"kind": field, "name": name, "content": description}
            if not name:
                continue
            docs.append(_make_doc(
                doc_id=f"coc-madness-{field}-{name}", title=name, zh_title=name,
                ruleset="coc7e", category="madness", source_book="CoC 7e 完整规则与查表",
                summary=f"{label}：{description}", details=details,
                text=f"{label} {field} madness {name} {name_en} {description}",
                extra_titles=[name_en],
            ))

    for item in madness.get("bout_examples") or []:
        text = str(item)
        docs.append(_make_doc(
            doc_id=f"coc-madness-bout-{text}", title=text, zh_title=text,
            ruleset="coc7e", category="madness", source_book="CoC 7e 完整规则与查表",
            summary=f"疯狂发作：{text}", details={"kind": "bout_examples", "name": text, "content": text},
            text=f"疯狂发作 bout_examples madness {text}",
        ))
    for field, label in (
        ("temporary_threshold", "临时疯狂阈值"),
        ("indefinite_threshold", "不定期疯狂阈值"),
        ("temporary_duration", "临时疯狂持续时间"),
    ):
        if madness.get(field) is not None:
            text = str(madness.get(field))
            docs.append(_make_doc(
                doc_id=f"coc-madness-{field}", title=label, zh_title=label,
                ruleset="coc7e", category="madness", source_book="CoC 7e 完整规则与查表",
                summary=f"{label}：{text}", details={"kind": field, "name": label, "content": text},
                text=f"{label} {field} {text}",
            ))

    # Mythos tome reading rules and sample tomes are reference entries too.
    tomes = compendium.get("mythos_tomes_rules") or {}
    tome_labels = {
        "initial_read": "初次阅读",
        "full_read": "完整通读",
        "mythos_gain": "神话技能增长",
        "san_loss": "理智损失",
        "max_san_rule": "最大理智上限",
    }
    for key, label in tome_labels.items():
        content = str(tomes.get(key) or "")
        if not content:
            continue
        docs.append(_make_doc(
            doc_id=f"coc-mythos-{key}", title=f"神话典籍规则：{label}",
            zh_title=f"神话典籍规则：{label}", ruleset="coc7e", category="rule",
            source_book="CoC 7e 完整规则与查表", summary=content[:200],
            details={"kind": key, "content": content, "rules": copy.deepcopy(tomes)},
            text=f"神话典籍规则 mythos tomes {label} {key} {content}",
        ))
    for tome in tomes.get("sample_tomes") or []:
        if not isinstance(tome, dict):
            continue
        name = str(tome.get("name") or tome.get("name_en") or "")
        if not name:
            continue
        docs.append(_make_doc(
            doc_id=f"coc-tome-{tome.get('id') or name}", title=name,
            zh_title=name, ruleset="coc7e", category="rule",
            source_book="CoC 7e 完整规则与查表",
            summary=f"神话典籍：神话 +{tome.get('mythos_gain')}，理智 {tome.get('san_loss')}",
            details=dict(tome),
            text=f"神话典籍 mythos tome {name} {tome.get('name_en')} "
                 f"{tome.get('mythos_gain')} {tome.get('san_loss')} "
                 f"{tome.get('initial_read')} {tome.get('full_read')}",
            extra_titles=[str(tome.get("name_en") or "")],
        ))

    for source in (_CATALOGS["coc7e"].get("sanity_loss") or {}).get("sources", []) or []:
        name_zh = str(source.get("name_zh") or source.get("name") or "")
        docs.append(_make_doc(
            doc_id=f"coc-sanity-{source.get('id')}", title=name_zh,
            zh_title=name_zh, ruleset="coc7e", category="condition",
            source_book="CoC 7e 完整规则与查表",
            summary=f"理智损失 {source.get('success_loss')} / {source.get('failure_loss')}",
            details=copy.deepcopy(source),
            text=f"{source.get('name')} {name_zh} sanity loss "
                 f"{source.get('success_loss')} {source.get('failure_loss')}",
            extra_titles=[str(source.get("name") or "")],
        ))

    for monster in list_coc_monsters():
        name_zh = str(monster.get("name_zh") or monster.get("name") or "")
        name_en = str(monster.get("en_name") or monster.get("name_en") or "")
        attacks_text = " ".join(
            f"{a.get('name', '')} {a.get('damage', '')} {a.get('effect', '')}"
            for a in (monster.get("attacks") or []) if isinstance(a, dict)
        )
        special_text = " ".join(str(x) for x in (monster.get("special_rules") or []))
        summary = (
            f"HP {monster.get('hp')} · 护甲 {monster.get('armor')}"
            + (f"（{monster.get('armor_note')}）" if monster.get("armor_note") else "")
            + f" · 理智损失 {monster.get('san_loss')}"
        )
        docs.append(_make_doc(
            doc_id=f"coc-monster-{monster.get('id')}",
            title=name_en or name_zh,
            zh_title=name_zh,
            ruleset="coc7e",
            category="monster",
            source_book=str(monster.get("source_book") or "CoC 7e 守秘人规则书与神话图鉴"),
            summary=summary,
            details=monster,
            text=(
                f"{name_zh} {name_en} {monster.get('category')} monster 怪物 神话生物 "
                f"HP {monster.get('hp')} armor {monster.get('armor')} {monster.get('armor_note')} "
                f"SAN {monster.get('san_loss')} {attacks_text} {special_text} {monster.get('description')}"
            ),
            extra_titles=[name_zh, name_en, str(monster.get("id") or "")],
        ))

    for spell in list_coc_spells():
        name_zh = str(spell.get("name_zh") or spell.get("name") or "")
        name_en = str(spell.get("en_name") or spell.get("name_en") or "")
        summary = (
            f"MP 消耗 {spell.get('mp_cost')} · SAN 消耗 {spell.get('san_cost')}"
            + (f" · POW -{spell.get('pow_cost')}" if spell.get("pow_cost") else "")
            + f" · {str(spell.get('effect') or '')[:120]}"
        )
        docs.append(_make_doc(
            doc_id=f"coc-spell-{spell.get('id')}",
            title=name_en or name_zh,
            zh_title=name_zh,
            ruleset="coc7e",
            category="spell",
            source_book=str(spell.get("source_book") or "CoC 7e 神话法术典籍"),
            summary=summary,
            details=spell,
            text=(
                f"{name_zh} {name_en} {spell.get('category')} mythos spell 神话法术 咒语 "
                f"MP {spell.get('mp_cost')} SAN {spell.get('san_cost')} POW {spell.get('pow_cost')} "
                f"{spell.get('casting_time')} {spell.get('range')} {spell.get('duration')} "
                f"{spell.get('effect')}"
            ),
            extra_titles=[name_zh, name_en, str(spell.get("id") or "")],
        ))

    for bracket in list_coc_age_modifiers():
        age_range = str(bracket.get("range") or "")
        summary = str(bracket.get("summary") or "")
        docs.append(_make_doc(
            doc_id=f"coc-age-{age_range}",
            title=f"年龄修正：{age_range} 岁",
            zh_title=f"年龄修正：{age_range} 岁",
            ruleset="coc7e",
            category="rule",
            source_book="CoC 7e 完整规则与查表",
            summary=summary,
            details=bracket,
            text=f"年龄修正 age modifier {age_range} {summary}",
            extra_titles=[age_range, "年龄修正"],
        ))

    result = tuple(docs)
    _COC_DOCS_CACHE = (sig, result)
    return result


# ---------------------------------------------------------------------------
# BM25 retrieval
# ---------------------------------------------------------------------------


def _tokenize(text: str) -> list[str]:
    lowered = str(text or "").lower()
    tokens = re.findall(r"[a-z0-9_']+", lowered)
    for run in re.findall(r"[㐀-鿿]+", lowered):
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[i:i + 2] for i in range(len(run) - 1))
            if len(run) <= 12:
                tokens.append(run)
    return tokens


def _compact_text(value: Any) -> str:
    return re.sub(r"[\s_\-]+", "", str(value or "").lower())


class _BM25:
    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self.docs = docs
        self.tokens = [_tokenize(doc.get("text") or "") for doc in docs]
        self.freqs = [Counter(tokens) for tokens in self.tokens]
        self.lengths = [len(tokens) for tokens in self.tokens]
        self.avgdl = (sum(self.lengths) / len(self.lengths)) if self.lengths else 0.0
        self.df: Counter[str] = Counter()
        for freqs in self.freqs:
            self.df.update(freqs.keys())
        self.n = len(docs)

    def _title_bonus(self, doc: dict[str, Any], query: str) -> float:
        query_compact = _compact_text(query)
        if not query_compact:
            return 0.0
        bonus = 0.0
        exact = False
        for title in doc.get("_title_terms") or []:
            compact = _compact_text(title)
            if not compact:
                continue
            if compact == query_compact:
                exact = True
                bonus = max(bonus, 60.0)
            elif query_compact in compact or compact in query_compact:
                bonus = max(bonus, 25.0)
        if exact and doc.get("category") in {
            "spell", "monster", "class", "race", "condition", "skill",
            "occupation", "weapon", "custom",
        }:
            bonus += 8.0
        compact_text = str(doc.get("_text_lower") or "").replace(" ", "").replace("-", "").replace("_", "")
        if query_compact in compact_text:
            bonus += 4.0
        return bonus

    def search(self, query: str, top_k: int | None = None) -> list[dict[str, Any]]:
        query_tokens = _tokenize(query)
        query_text = str(query or "").strip()
        if not query_text or not self.docs:
            return []
        k1, b = 1.5, 0.75
        scored: list[tuple[float, dict[str, Any]]] = []
        for idx, doc in enumerate(self.docs):
            freqs = self.freqs[idx]
            length = self.lengths[idx] or 1
            score = 0.0
            for token in query_tokens:
                tf = freqs.get(token, 0)
                if not tf:
                    continue
                df = self.df.get(token, 0)
                idf = math.log(1 + (self.n - df + 0.5) / (df + 0.5))
                denom = tf + k1 * (1 - b + b * length / (self.avgdl or 1))
                score += idf * (tf * (k1 + 1)) / denom
            score += self._title_bonus(doc, query_text)
            if score > 0:
                scored.append((score, doc))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        limit = len(scored) if top_k is None else max(1, min(int(top_k), 200))
        results: list[dict[str, Any]] = []
        for score, doc in scored[:limit]:
            out = {
                "id": doc["id"],
                "title": doc["title"],
                "zh_title": doc["zh_title"],
                "ruleset": doc["ruleset"],
                "category": doc["category"],
                "source_book": doc["source_book"],
                "page_num": doc["page_num"],
                "summary": doc["summary"],
                "details": copy.deepcopy(doc["details"]),
                "score": round(score, 6),
                "type": doc["category"],
                "name": doc["title"],
            }
            details = out["details"] if isinstance(out["details"], dict) else {}
            out["content"] = (
                details.get("content") or details.get("desc")
                or details.get("description") or out["summary"]
            )
            results.append(out)
        return results


_INDICES: dict[str, _BM25] = {}
_COC_INDEX_SIG: tuple[int, int] | None = None


def _index(ruleset: str) -> _BM25:
    global _COC_INDEX_SIG
    if ruleset == "coc7e":
        sig = _coc_bestiary_signature()
        if ruleset not in _INDICES or _COC_INDEX_SIG != sig:
            _INDICES[ruleset] = _BM25(list(_coc_search_documents()))
            _COC_INDEX_SIG = sig
        return _INDICES[ruleset]
    if ruleset not in _INDICES:
        _INDICES[ruleset] = _BM25(list(_dnd_search_documents()))
    return _INDICES[ruleset]


# ---------------------------------------------------------------------------
# Custom imported rulebook chunks
# ---------------------------------------------------------------------------

_CUSTOM_CHUNKS: dict[tuple[str, str], dict[str, Any]] = {}
_CUSTOM_BM25_CACHE: dict[str | None, _BM25] = {}


def _invalidate_custom_cache() -> None:
    _CUSTOM_BM25_CACHE.clear()


def _chunk_key(chunk: dict[str, Any], fallback_index: int = 0) -> tuple[str, str]:
    rulebook_id = str(
        chunk.get("rulebook_id") or chunk.get("rulebook") or chunk.get("book_id") or "custom"
    ).strip() or "custom"
    raw_index = chunk.get("chunk_index", fallback_index)
    return rulebook_id, str(raw_index)


def _chunk_ruleset(chunk: dict[str, Any]) -> str:
    text = str(chunk.get("ruleset") or "").strip().lower().replace("-", " ")
    if text in {"dnd5e", "dnd", "5e", "d&d 5e", "d&d5e", "dnd 5e"}:
        return "dnd5e"
    if text in {"coc7e", "coc", "coc7", "coc 7e", "call of cthulhu"}:
        return "coc7e"
    return "custom"


def register_custom_chunks(chunks: list[dict[str, Any]]) -> int:
    """Register imported rulebook chunks; available to searches immediately."""

    registered = 0
    for position, chunk in enumerate(chunks or []):
        if not isinstance(chunk, dict):
            continue
        key = _chunk_key(chunk, position)
        stored = copy.deepcopy(chunk)
        stored.setdefault("rulebook_id", key[0])
        stored.setdefault("chunk_index", key[1])
        _CUSTOM_CHUNKS[key] = stored
        registered += 1
    if registered:
        _invalidate_custom_cache()
    return registered


def remove_custom_rulebook(rulebook_id: str) -> int:
    target = str(rulebook_id)
    keys = [key for key in _CUSTOM_CHUNKS if key[0] == target]
    for key in keys:
        _CUSTOM_CHUNKS.pop(key, None)
    if keys:
        _invalidate_custom_cache()
    return len(keys)


def clear_custom_chunks() -> None:
    _CUSTOM_CHUNKS.clear()
    _invalidate_custom_cache()


def _custom_documents(custom_chunks: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    merged: dict[tuple[str, str], dict[str, Any]] = dict(_CUSTOM_CHUNKS)
    for position, chunk in enumerate(custom_chunks or []):
        if isinstance(chunk, dict):
            merged[_chunk_key(chunk, position)] = chunk
    docs: list[dict[str, Any]] = []
    for (rulebook_id, chunk_index), chunk in merged.items():
        title = str(chunk.get("title") or chunk.get("header") or f"片段 {chunk_index}")
        source_book = str(
            chunk.get("source_book") or chunk.get("rulebook_title")
            or chunk.get("book_title") or chunk.get("source") or title
        )
        content = str(chunk.get("content") or chunk.get("text") or "")
        keywords = chunk.get("keywords") or []
        if isinstance(keywords, (list, tuple, set)):
            keyword_text = " ".join(str(item) for item in keywords)
        else:
            keyword_text = str(keywords)
        chapter = str(chunk.get("chapter") or "")
        header = str(chunk.get("header") or "")
        page_num = chunk.get("page_num")
        try:
            page_value = int(page_num) if page_num not in (None, "") else None
        except (TypeError, ValueError):
            page_value = None
        details = {
            "content": content,
            "chapter": chapter,
            "header": header,
            "keywords": copy.deepcopy(chunk.get("keywords") or []),
            "rulebook_id": rulebook_id,
            "chunk_index": chunk_index,
            "title": title,
            "source_book": source_book,
            "page_num": page_value,
        }
        docs.append(_make_doc(
            doc_id=f"custom-{rulebook_id}-{chunk_index}", title=title, zh_title=title,
            ruleset=_chunk_ruleset(chunk), category="custom", source_book=source_book,
            summary=_plain_summary(content, 200), details=details,
            text=f"{title} {chapter} {header} {keyword_text} {content}",
            page_num=page_value,
        ))
    return docs


def search_rules(
    query: str,
    ruleset: str | None = None,
    category: str = "all",
    limit: int = 10,
    custom_chunks: list[dict[str, Any]] | None = None,
    min_score: float = 0.0,
) -> list[dict[str, Any]]:
    """Bilingual BM25 search across SRD 5.1, CoC 7e and imported rulebooks."""

    query_text = str(query or "").strip()
    if not query_text:
        return []
    selected_ruleset = normalize_ruleset(ruleset) if ruleset else None
    canonical_category = normalize_category(category)
    match_set = _CATEGORY_MATCH.get(canonical_category)
    limit_value = max(1, min(int(limit or 10), 100))

    results: list[dict[str, Any]] = []
    if canonical_category != "custom":
        for rules in ("dnd5e", "coc7e"):
            if selected_ruleset and selected_ruleset != rules:
                continue
            for result in _index(rules).search(query_text, top_k=None):
                if match_set is None or result["category"] in match_set:
                    results.append(result)

    if canonical_category in {"all", "custom"}:
        if custom_chunks is None:
            if _CUSTOM_CHUNKS:
                cached = _CUSTOM_BM25_CACHE.get(selected_ruleset)
                if cached is None:
                    custom_docs = _custom_documents(None)
                    if selected_ruleset:
                        custom_docs = [doc for doc in custom_docs if doc["ruleset"] == selected_ruleset]
                    cached = _BM25(custom_docs)
                    _CUSTOM_BM25_CACHE[selected_ruleset] = cached
                if cached.docs:
                    results.extend(cached.search(query_text, top_k=None))
        else:
            custom_docs = _custom_documents(custom_chunks)
            if selected_ruleset:
                custom_docs = [doc for doc in custom_docs if doc["ruleset"] == selected_ruleset]
            if custom_docs:
                results.extend(_BM25(custom_docs).search(query_text, top_k=None))

    if min_score and min_score > 0:
        results = [item for item in results if float(item.get("score", 0.0) or 0.0) >= min_score]
    results.sort(key=lambda item: item.get("score", 0), reverse=True)
    # Strip private scoring helpers from the public payload while keeping the
    # readable ``text`` field used by the Referee citation formatter.
    return [
        {key: value for key, value in item.items() if not str(key).startswith("_")}
        for item in results[:limit_value]
    ]


def search_srd(query: str, ruleset: str | None = None, top_k: int = 3) -> list[dict[str, Any]]:
    """Backward-compatible SRD retrieval; delegates to the richer search."""

    if not query or not str(query).strip():
        return []
    return search_rules(query, ruleset=ruleset, category="all", limit=top_k)


__all__ = [
    "COC_BESTIARY_FILE",
    "COC_COMPENDIUM_FILE",
    "DATA_DIR",
    "GLOSSARY_FILE",
    "SRD_DIR",
    "class_resource_spec",
    "clear_custom_chunks",
    "get_catalog",
    "get_class",
    "get_coc_compendium",
    "get_coc_monster",
    "get_coc_spell",
    "get_dnd_monster",
    "get_dnd_spell",
    "get_item",
    "get_occupation",
    "get_race",
    "get_rulebook_coverage_stats",
    "get_skill",
    "get_spell",
    "list_coc_age_modifiers",
    "list_coc_armor",
    "list_coc_items",
    "list_coc_monsters",
    "list_coc_occupations",
    "list_coc_rule_sections",
    "list_coc_skills",
    "list_coc_spells",
    "list_coc_weapons",
    "list_dnd_classes",
    "list_dnd_conditions",
    "list_dnd_damage_types",
    "list_dnd_equipment",
    "list_dnd_magic_items",
    "list_dnd_magic_schools",
    "list_dnd_monsters",
    "list_dnd_races",
    "list_dnd_rule_sections",
    "list_dnd_skills",
    "list_dnd_spells",
    "list_dnd_subraces",
    "normalize_category",
    "normalize_ruleset",
    "register_custom_chunks",
    "remove_custom_rulebook",
    "search_rules",
    "search_srd",
    "spell_slots_for_class",
    "validate_skill_ability",
]







