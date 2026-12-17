"""Pre-commit dry-run validation and the epistemic leak guard.

``dry_run`` replays a Referee proposal against a deep copy of the current
``SessionState`` (using ``app.rules.executor.RulesExecutor`` when available)
and enforces the five verifier rules from SPEC_ARCHITECTURE §7.3 plus the v2
open-world / proven-contradiction-only legality model:

1. skill / ability validity and ability alignment;
2. actor liveness and same-room presence (no dead speakers / teleport hits),
   including dead-NPC anti-resurrection and dynamic GM-registered NPCs;
3. movement: existing module rooms require a direct unlocked connection,
   dynamic/external open-world locations are allowed unless an explicit locked
   exit or a fully-trapped room proves the move illegal (Datalog ``can_move``);
4. atomic resource economy (gold, possession, spell slots, XP grounding,
   purchase tracking, anti-freeload shop guard, anti key-spoofing);
5. secret-token scanning for locked clues, NPC secrets and companion HOs.

The module never raises for malformed operations; it returns a structured
``VerifierReport`` whose ``as_prompt()`` can be fed back to the Referee for a
single repair attempt.
"""
from __future__ import annotations

import copy
import importlib
import json
import math
import re
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.rules.public_locations import (
    is_public_cross_move_allowed,
    public_module_room_ids,
)

from .datalog import can_move as datalog_can_move

__all__ = [
    "VerifierReport",
    "dry_run",
    "check_narration_gold_consistency",
    "scan_epistemic_leak",
    "scan_secret_leak",
    "redact_epistemic_leak",
    "collect_secret_keywords",
    "validate_skill_ability",
]

_RULES_DATA_DIR = Path(__file__).resolve().parents[1] / "rules" / "data"
_DND_ABILITIES = ("STR", "DEX", "CON", "INT", "WIS", "CHA")

_DND_ABILITY_ALIASES: dict[str, str] = {
    "str": "STR",
    "strength": "STR",
    "力量": "STR",
    "dex": "DEX",
    "dexterity": "DEX",
    "敏捷": "DEX",
    "con": "CON",
    "constitution": "CON",
    "体质": "CON",
    "耐力": "CON",
    "int": "INT",
    "intelligence": "INT",
    "智力": "INT",
    "wis": "WIS",
    "wisdom": "WIS",
    "感知": "WIS",
    "智慧": "WIS",
    "cha": "CHA",
    "charisma": "CHA",
    "魅力": "CHA",
}

_COC_ABILITY_ALIASES: dict[str, str] = {
    "str": "STR",
    "strength": "STR",
    "力量": "STR",
    "con": "CON",
    "constitution": "CON",
    "体质": "CON",
    "siz": "SIZ",
    "size": "SIZ",
    "体型": "SIZ",
    "dex": "DEX",
    "dexterity": "DEX",
    "敏捷": "DEX",
    "app": "APP",
    "appearance": "APP",
    "外貌": "APP",
    "int": "INT",
    "intelligence": "INT",
    "智力": "INT",
    "灵感": "INT",
    "pow": "POW",
    "power": "POW",
    "意志": "POW",
    "edu": "EDU",
    "education": "EDU",
    "教育": "EDU",
    "luck": "LUCK",
    "幸运": "LUCK",
    "san": "SAN",
    "sanity": "SAN",
    "理智": "SAN",
    "理智值": "SAN",
    "mp": "MP",
    "魔法": "MP",
}

# Fallback catalogs used only when app/rules/data is not available yet.
_DND_SKILL_FALLBACK: dict[str, str] = {
    "acrobatics": "DEX",
    "animal handling": "WIS",
    "arcana": "INT",
    "athletics": "STR",
    "deception": "CHA",
    "history": "INT",
    "insight": "WIS",
    "intimidation": "CHA",
    "investigation": "INT",
    "medicine": "WIS",
    "nature": "INT",
    "perception": "WIS",
    "performance": "CHA",
    "persuasion": "CHA",
    "religion": "INT",
    "sleight of hand": "DEX",
    "stealth": "DEX",
    "survival": "WIS",
}

_DND_SKILL_ZH: dict[str, str] = {
    "体操": "Acrobatics",
    "杂技": "Acrobatics",
    "驯兽": "Animal Handling",
    "驯养动物": "Animal Handling",
    "奥秘": "Arcana",
    "运动": "Athletics",
    "欺瞒": "Deception",
    "诈骗": "Deception",
    "历史": "History",
    "洞悉": "Insight",
    "威吓": "Intimidation",
    "恐吓": "Intimidation",
    "调查": "Investigation",
    "医药": "Medicine",
    "医学": "Medicine",
    "自然": "Nature",
    "察觉": "Perception",
    "感知": "Perception",
    "表演": "Performance",
    "说服": "Persuasion",
    "游说": "Persuasion",
    "宗教": "Religion",
    "巧手": "Sleight of Hand",
    "扒窃": "Sleight of Hand",
    "扒手": "Sleight of Hand",
    "偷窃": "Sleight of Hand",
    "行窃": "Sleight of Hand",
    "隐匿": "Stealth",
    "潜行": "Stealth",
    "求生": "Survival",
    "生存": "Survival",
}

_COC_SKILL_FALLBACK: tuple[str, ...] = (
    "Accounting", "Anthropology", "Appraise", "Archaeology", "Art/Craft",
    "Charm", "Climb", "Credit Rating", "Cthulhu Mythos", "Disguise", "Dodge",
    "Drive Auto", "Electrical Repair", "Fast Talk", "Fighting", "Firearms",
    "First Aid", "History", "Hypnosis", "Intimidate", "Jump",
    "Language (Other)", "Language (Own)", "Law", "Library Use", "Listen",
    "Locksmith", "Mechanical Repair", "Medicine", "Natural World", "Navigate",
    "Occult", "Operate Heavy Machinery", "Persuade", "Pilot", "Psychoanalysis",
    "Psychology", "Read Lips", "Ride", "Science", "Sleight of Hand",
    "Spot Hidden", "Stealth", "Survival", "Swim", "Throw", "Track",
)
_COC_SKILL_ZH: dict[str, str] = {
    "会计": "Accounting", "人类学": "Anthropology", "估价": "Appraise",
    "考古学": "Archaeology", "艺术": "Art/Craft", "技艺": "Art/Craft",
    "魅惑": "Charm", "攀爬": "Climb", "信用评级": "Credit Rating",
    "克苏鲁神话": "Cthulhu Mythos", "乔装": "Disguise", "闪避": "Dodge",
    "汽车驾驶": "Drive Auto", "电气维修": "Electrical Repair",
    "快速交谈": "Fast Talk", "格斗": "Fighting", "射击": "Firearms",
    "急救": "First Aid", "历史": "History", "催眠": "Hypnosis",
    "恐吓": "Intimidate", "跳跃": "Jump", "外语": "Language (Other)",
    "母语": "Language (Own)", "法律": "Law", "图书馆使用": "Library Use",
    "聆听": "Listen", "倾听": "Listen", "撬锁": "Locksmith",
    "机械维修": "Mechanical Repair", "医学": "Medicine",
    "博物学": "Natural World", "导航": "Navigate", "神秘学": "Occult",
    "操作重型机械": "Operate Heavy Machinery", "说服": "Persuade",
    "驾驶": "Pilot", "精神分析": "Psychoanalysis", "心理学": "Psychology",
    "读唇": "Read Lips", "骑术": "Ride", "科学": "Science",
    "妙手": "Sleight of Hand", "巧手": "Sleight of Hand",
    "扒窃": "Sleight of Hand", "扒手": "Sleight of Hand",
    "偷窃": "Sleight of Hand", "行窃": "Sleight of Hand",
    "pickpocket": "Sleight of Hand", "pickpocketing": "Sleight of Hand",
    "thievery": "Sleight of Hand", "shoplifting": "Sleight of Hand",
    "侦查": "Spot Hidden", "侦察": "Spot Hidden",
    "潜行": "Stealth", "生存": "Survival", "游泳": "Swim",
    "投掷": "Throw", "追踪": "Track",
}
_WEAPON_FALLBACK: tuple[str, ...] = (
    "longsword", "shortsword", "dagger", "greatsword", "handaxe", "mace",
    "quarterstaff", "spear", "shortbow", "longbow", "light crossbow",
    "heavy crossbow", "crossbow", "sling", "javelin", "unarmed strike",
    "fire bolt", "ray of frost", "eldritch blast", "sacred flame",
    "长剑", "短剑", "匕首", "巨剑", "手斧", "钉头锤", "长棍", "矛",
    "短弓", "长弓", "轻弩", "重弩", "弩", "投石索", "标枪", "徒手",
    "火焰箭", "冷冻射线", "邪术冲击", "圣火",
)


def _to_dict(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        try:
            return dump(mode="python")
        except TypeError:  # pragma: no cover
            return dump()
    if hasattr(value, "__dict__"):
        return dict(vars(value))
    return {}


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def _norm_key(text: Any) -> str:
    value = str(text or "").strip().lower()
    value = re.sub(r"[\s_\-·]+", "", value)
    return value


@lru_cache(maxsize=8)
def _load_catalog(ruleset: str) -> dict[str, Any]:
    for module_name in ("app.rules.srd_data", "app.rules"):
        try:
            module = importlib.import_module(module_name)
        except Exception:
            continue
        getter = getattr(module, "get_catalog", None)
        if callable(getter):
            try:
                data = getter(ruleset)
            except Exception:
                data = None
            if isinstance(data, dict) and data:
                return data
    filename = "srd_dnd5e.json" if ruleset == "dnd5e" else "coc7e_rules.json"
    try:
        with (_RULES_DATA_DIR / filename).open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


@lru_cache(maxsize=4)
def _dnd_skill_map() -> dict[str, tuple[str, str]]:
    mapping: dict[str, tuple[str, str]] = {}
    for name, ability in _DND_SKILL_FALLBACK.items():
        canonical = name.title()
        mapping[_norm_key(name)] = (canonical, ability)
    for zh, name in _DND_SKILL_ZH.items():
        ability = _DND_SKILL_FALLBACK.get(name.lower(), "")
        if ability:
            mapping[_norm_key(zh)] = (name, ability)
    catalog = _load_catalog("dnd5e")
    for entry in _as_list(catalog.get("skills")):
        data = _to_dict(entry)
        name = str(data.get("name") or "")
        ability = str(data.get("ability") or "")
        if not name or not ability:
            continue
        canonical_ability = _canonical_ability("dnd5e", ability) or ability.upper()
        mapping[_norm_key(name)] = (name, canonical_ability)
        if data.get("name_zh"):
            mapping[_norm_key(data["name_zh"])] = (name, canonical_ability)
    return mapping


@lru_cache(maxsize=4)
def _coc_skill_map() -> dict[str, str]:
    mapping: dict[str, str] = {_norm_key(name): name for name in _COC_SKILL_FALLBACK}
    for zh, name in _COC_SKILL_ZH.items():
        mapping[_norm_key(zh)] = name
    catalog = _load_catalog("coc7e")
    for entry in _as_list(catalog.get("skills")):
        data = _to_dict(entry)
        name = str(data.get("name") or "")
        if not name:
            continue
        mapping[_norm_key(name)] = name
        for key in ("name_en", "name_zh"):
            if data.get(key):
                mapping[_norm_key(data[key])] = name
    return mapping


@lru_cache(maxsize=2)
def _coc_skill_attributes() -> dict[str, str]:
    """SRD-derived attribute binding for the few CoC skills that have one."""
    mapping: dict[str, str] = {
        _norm_key("Dodge"): "DEX",
        _norm_key("闪避"): "DEX",
        _norm_key("Language (Own)"): "EDU",
        _norm_key("母语"): "EDU",
    }
    catalog = _load_catalog("coc7e")
    for entry in _as_list(catalog.get("skills")):
        data = _to_dict(entry)
        ability = _canonical_ability("coc7e", data.get("base_attribute"))
        if not ability:
            continue
        for key in ("name", "name_en", "name_zh"):
            if data.get(key):
                mapping[_norm_key(data[key])] = ability
    return mapping


def _canonical_ability(ruleset: str, text: Any) -> str | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    raw = re.sub(r"(?i)\b(saving throw|save|check|attack)\b", " ", raw)
    raw = re.sub(r"(豁免检定|豁免|检定|攻击骰|攻击|命中)", " ", raw)
    aliases = _DND_ABILITY_ALIASES if ruleset == "dnd5e" else _COC_ABILITY_ALIASES
    return aliases.get(_norm_key(raw))


def _ability_from_text(ruleset: str, raw: str) -> str | None:
    if not raw:
        return None
    candidates: list[str] = []
    candidates.extend(re.findall(r"[\(（]([^\)）]+)[\)）]", raw))
    match = re.search(r"\bas\s+([A-Za-z]+)", raw, re.IGNORECASE)
    if match:
        candidates.append(match.group(1))
    match = re.search(r"(?:使用|用|基于)([一-鿿]{1,4})", raw)
    if match:
        candidates.append(match.group(1))
    match = re.match(
        r"^\s*([A-Za-z一-鿿]+?)\s*"
        r"(?:save|check|saving throw|attack|豁免|检定|攻击)",
        raw,
        re.IGNORECASE,
    )
    if match:
        candidates.append(match.group(1))
    for candidate in candidates:
        ability = _canonical_ability(ruleset, candidate)
        if ability:
            return ability
    return None


def _clean_check_name(raw: str) -> str:
    text = re.sub(r"[\(（][^\)）]*[\)）]", " ", raw)
    text = re.split(r"\bas\b", text, flags=re.IGNORECASE)[0]
    text = re.sub(
        r"(?i)\b(saving throw|save|check|attack)\b", " ", text
    )
    text = re.sub(r"(豁免检定|豁免|检定|攻击骰|攻击|命中)", " ", text)
    return text.strip(" -_/：:·")


def _infer_check_kind(raw: str, params: dict[str, Any]) -> str:
    declared = str(params.get("kind") or params.get("check_kind") or "").strip().lower()
    if declared:
        aliases = {
            "san": "san_check",
            "sanity": "san_check",
            "san_check": "san_check",
            "理智": "san_check",
            "理智检定": "san_check",
            "skill": "skill",
            "ability": "skill",
            "check": "skill",
            "save": "save",
            "saving_throw": "save",
            "savingthrow": "save",
            "豁免": "save",
            "attack": "attack",
            "攻击": "attack",
        }
        return aliases.get(_norm_key(declared), declared)
    lowered = raw.lower()
    if "san" in lowered or "理智" in raw:
        return "san_check"
    if "save" in lowered or "豁免" in raw or "saving throw" in lowered:
        return "save"
    if "attack" in lowered or "攻击" in raw or "命中" in raw:
        return "attack"
    if params.get("weapon") or params.get("weapon_id"):
        return "attack"
    return "skill"


@lru_cache(maxsize=4)
def _weapon_names() -> set[str]:
    names = {_norm_key(name) for name in _WEAPON_FALLBACK}
    catalog = _load_catalog("dnd5e")
    for entry in _as_list(catalog.get("weapons")):
        data = _to_dict(entry)
        for key in ("name", "id", "name_zh"):
            if data.get(key):
                names.add(_norm_key(data[key]))
    return names


@lru_cache(maxsize=4)
def _spell_index(ruleset: str) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    catalog = _load_catalog(ruleset)
    for entry in _as_list(catalog.get("spells")):
        data = _to_dict(entry)
        for key in ("id", "name", "name_zh"):
            if data.get(key):
                index.setdefault(_norm_key(data[key]), data)
    return index


@lru_cache(maxsize=4)
def _class_index(ruleset: str) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    catalog = _load_catalog(ruleset)
    for entry in _as_list(catalog.get("classes")):
        data = _to_dict(entry)
        for key in ("id", "name", "name_zh"):
            if data.get(key):
                index.setdefault(_norm_key(data[key]), data)
    return index


def _get_spell(ruleset: str, spell_id: str) -> dict[str, Any] | None:
    try:
        module = importlib.import_module("app.rules.srd_data")
        getter = getattr(module, "get_spell", None)
        if callable(getter):
            found = getter(spell_id)
            if found:
                return _to_dict(found)
    except Exception:
        pass
    return _spell_index(ruleset).get(_norm_key(spell_id))


def _seller_items(module_data: dict[str, Any], seller_id: Any) -> list[dict[str, Any]]:
    wanted = _norm_key(seller_id)
    for npc in _as_list(module_data.get("npcs")):
        data = _to_dict(npc)
        aliases = {_norm_key(data.get("npc_id")), _norm_key(data.get("name"))}
        if wanted and wanted not in aliases:
            continue
        return [_to_dict(item) for item in _as_list(data.get("shop_items"))]
    return []


class VerifierReport(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ok: bool = True
    errors: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    def add_error(self, code: str, message: str, op_index: int | None = None) -> None:
        self.errors.append({"code": code, "message": message, "op_index": op_index})
        self.ok = False

    def add_warning(self, message: str) -> None:
        if message not in self.warnings:
            self.warnings.append(message)

    def as_prompt(self) -> str:
        if self.ok and not self.warnings:
            return "Verifier dry-run passed: all proposed operations are legal."
        lines = [
            f"Verifier dry-run found {len(self.errors)} blocking error(s). "
            "Fix every error before resubmitting; do not repeat rejected ops."
        ]
        for error in self.errors:
            index = error.get("op_index", "?")
            lines.append(
                f"- [op #{index}] {error.get('code', 'invalid')}: "
                f"{error.get('message', '')}"
            )
        if self.warnings:
            lines.append("Warnings (non-blocking):")
            lines.extend(f"- {warning}" for warning in self.warnings)
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Rule 1: skill / ability existence + ability alignment
# ---------------------------------------------------------------------------
def _analyze_skill_check(
    ruleset: str,
    raw: Any,
    kind: str = "skill",
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve a ``skill_or_ability`` string against the SRD catalog."""
    params = params or {}
    ruleset = "coc7e" if ruleset == "coc7e" else "dnd5e"
    text = str(raw or "").strip()
    if not text:
        text = str(
            params.get("skill")
            or params.get("skill_name")
            or params.get("weapon")
            or params.get("weapon_id")
            or ""
        ).strip()
    kind = str(kind or "skill").lower()
    if kind not in {"skill", "attack", "save", "san_check"}:
        kind = "skill"

    declared_ability_raw = (
        params.get("ability")
        or params.get("ability_or_skill")
        or params.get("attribute")
        or params.get("casting_ability")
        or ""
    )
    declared_ability: str | None = None
    if str(declared_ability_raw).strip():
        declared_ability = _canonical_ability(ruleset, declared_ability_raw)
        if declared_ability is None:
            return {
                "ok": False,
                "code": "invalid_ability",
                "message": (
                    f"未知属性 '{declared_ability_raw}'。合法属性为 "
                    + ("STR/DEX/CON/INT/WIS/CHA。" if ruleset == "dnd5e" else "STR/CON/SIZ/DEX/APP/INT/POW/EDU/LUCK。")
                ),
                "canonical": None,
                "ability": None,
            }
    text_ability = _ability_from_text(ruleset, text)
    base = _clean_check_name(text)

    if kind == "san_check":
        if ruleset == "dnd5e":
            return {
                "ok": False,
                "code": "invalid_check_kind",
                "message": "D&D 5e 没有 SAN 检定；请使用能力检定、豁免或攻击。",
                "canonical": None,
                "ability": None,
            }
        return {"ok": True, "canonical": "SAN", "ability": "SAN", "code": "", "message": ""}

    if ruleset == "dnd5e":
        if kind == "save":
            if _norm_key(base) in {"death", "deathsave", "死亡", "死亡豁免"}:
                return {
                    "ok": True,
                    "canonical": "DEATH_SAVE",
                    "ability": None,
                    "code": "",
                    "message": "",
                }
            ability = _canonical_ability("dnd5e", base) or declared_ability or text_ability
            skill_entry = _dnd_skill_map().get(_norm_key(base))
            if skill_entry and declared_ability and declared_ability != skill_entry[1]:
                return _mismatch(skill_entry[0], skill_entry[1], declared_ability)
            if not ability:
                return {
                    "ok": False,
                    "code": "unknown_save",
                    "message": (
                        f"'{text}' 不是有效的 D&D 豁免。请使用六项豁免之一："
                        "STR/DEX/CON/INT/WIS/CHA（力量/敏捷/体质/智力/感知/魅力豁免）。"
                    ),
                    "canonical": base or text,
                    "ability": None,
                }
            if declared_ability and declared_ability != ability:
                return _mismatch(ability, ability, declared_ability)
            return {"ok": True, "canonical": ability, "ability": ability, "code": "", "message": ""}

        if kind == "attack":
            raw_key = _norm_key(text)
            generic_attack = {
                "attack", "spellattack", "weapon", "melee", "ranged",
                "unarmedstrike", "攻击", "法术攻击", "近战", "远程", "徒手",
            }
            weapon_ref = str(
                params.get("weapon") or params.get("weapon_id") or ""
            ).strip()
            if raw_key in generic_attack or (
                not base and raw_key in generic_attack
            ):
                ability = declared_ability or text_ability
                return {
                    "ok": True,
                    "canonical": ability or raw_key or "attack",
                    "ability": ability,
                    "code": "",
                    "message": "",
                }
            if weapon_ref and _norm_key(weapon_ref) in _weapon_names():
                ability = declared_ability or text_ability
                return {
                    "ok": True,
                    "canonical": weapon_ref,
                    "ability": ability if ability in _DND_ABILITIES else None,
                    "code": "",
                    "message": "",
                }
            skill_entry = _dnd_skill_map().get(_norm_key(base))
            if skill_entry:
                if declared_ability:
                    return _mismatch(skill_entry[0], skill_entry[1], declared_ability)
                return {
                    "ok": False,
                    "code": "invalid_attack",
                    "message": (
                        f"'{skill_entry[0]}' 是技能，不能直接作为攻击检定。"
                        "攻击请使用武器名（如 longsword）、STR/DEX 或法术攻击。"
                    ),
                    "canonical": skill_entry[0],
                    "ability": skill_entry[1],
                }
            ability = declared_ability or _canonical_ability("dnd5e", base) or text_ability
            if ability in _DND_ABILITIES:
                return {"ok": True, "canonical": ability, "ability": ability, "code": "", "message": ""}
            if _norm_key(base) in _weapon_names() or _norm_key(base) in {
                "attack", "spellattack", "weapon", "melee", "ranged", "unarmedstrike",
            }:
                return {"ok": True, "canonical": base or "attack", "ability": None, "code": "", "message": ""}
            return {
                "ok": False,
                "code": "unknown_attack",
                "message": (
                    f"'{text}' 不是有效攻击。请使用 SRD 武器（longsword/dagger/shortbow…）、"
                    "STR/DEX 或 spell_attack。"
                ),
                "canonical": None,
                "ability": None,
            }

        # Regular skill / ability check.
        skill = _dnd_skill_map().get(_norm_key(base))
        if skill:
            canonical, expected = skill
            if declared_ability and declared_ability != expected:
                return _mismatch(canonical, expected, declared_ability)
            if text_ability and text_ability != expected:
                return _mismatch(canonical, expected, text_ability)
            return {"ok": True, "canonical": canonical, "ability": expected, "code": "", "message": ""}
        # Catch the reversed encoding {"skill_or_ability": "DEX", "skill": "Performance"}.
        explicit_skill = str(params.get("skill") or params.get("skill_name") or "").strip()
        if explicit_skill:
            explicit_entry = _dnd_skill_map().get(
                _norm_key(_clean_check_name(explicit_skill))
            )
            if explicit_entry:
                provided = (
                    declared_ability
                    or _canonical_ability("dnd5e", base)
                    or text_ability
                )
                if provided and provided != explicit_entry[1]:
                    return _mismatch(explicit_entry[0], explicit_entry[1], provided)
        ability = _canonical_ability("dnd5e", base) or declared_ability or text_ability
        if ability in _DND_ABILITIES:
            if declared_ability and declared_ability != ability:
                return _mismatch(ability, ability, declared_ability)
            return {"ok": True, "canonical": ability, "ability": ability, "code": "", "message": ""}
        return {
            "ok": False,
            "code": "unknown_skill",
            "message": (
                f"'{text}' 不在 D&D 5e 技能目录中。请使用 18 项 SRD 技能之一"
                "（Athletics/Stealth/Perception/Investigation/Persuasion… 或中文：运动/隐匿/察觉/调查/游说）"
                "或六项属性之一（STR/DEX/CON/INT/WIS/CHA）。"
            ),
            "canonical": None,
            "ability": None,
        }

    # -- CoC 7e -----------------------------------------------------------
    if kind == "save":
        return {
            "ok": False,
            "code": "invalid_check_kind",
            "message": "CoC 7e 不使用权值豁免；请改用技能检定或 SAN 检定（kind='san_check'）。",
            "canonical": None,
            "ability": None,
        }
    if _norm_key(base) in {"san", "sanity", "理智", "理智值"}:
        return {"ok": True, "canonical": "SAN", "ability": "SAN", "code": "", "message": ""}
    skill = _coc_skill_map().get(_norm_key(base))
    attribute = _canonical_ability("coc7e", base)
    if not skill and not attribute:
        if kind == "attack" and _norm_key(base) in _weapon_names():
            return {"ok": True, "canonical": base, "ability": None, "code": "", "message": ""}
        return {
            "ok": False,
            "code": "unknown_skill",
            "message": (
                f"'{text}' 不在 CoC 7e 技能目录中。请使用调查员技能（侦查/图书馆使用/"
                "心理学/话术/聆听/撬锁/格斗/射击/急救…）或属性（STR/DEX/POW/EDU…）。"
            ),
            "canonical": None,
            "ability": None,
        }
    if declared_ability and declared_ability not in _COC_ABILITY_ALIASES.values():
        return {
            "ok": False,
            "code": "invalid_ability",
            "message": f"未知 CoC 属性 '{declared_ability_raw}'。",
            "canonical": None,
            "ability": None,
        }
    if attribute and declared_ability and declared_ability != attribute:
        return _mismatch(attribute, attribute, declared_ability)
    expected_attribute = (
        _coc_skill_attributes().get(_norm_key(base))
        or _coc_skill_attributes().get(_norm_key(skill or ""))
    )
    if expected_attribute and declared_ability and declared_ability != expected_attribute:
        return _mismatch(str(skill or base), expected_attribute, declared_ability)
    return {
        "ok": True,
        "canonical": skill or attribute or base,
        "ability": attribute or expected_attribute,
        "code": "",
        "message": "",
    }


def _mismatch(skill: str, expected: str, provided: str) -> dict[str, Any]:
    return {
        "ok": False,
        "code": "ability_mismatch",
        "message": (
            f"技能 '{skill}' 由 {expected} 驱动，不能使用 {provided}。"
            f"请按 {expected} 检定，或选择确实由 {provided} 驱动的技能"
            f"（如 Stealth/Acrobatics/巧手）。"
        ),
        "canonical": skill,
        "ability": expected,
    }


def validate_skill_ability(ruleset: str, skill: str, ability: str | None = None) -> bool:
    """Small public helper mirroring the SRD validator used by the engine."""
    params = {"ability": ability} if ability else {}
    kind = _infer_check_kind(str(skill), params)
    return bool(_analyze_skill_check(ruleset, skill, kind, params)["ok"])


# ---------------------------------------------------------------------------
# Dry-run world snapshot
# ---------------------------------------------------------------------------
_ALLOWED_STATS = {
    "hp", "temp_hp", "san", "mp", "luck", "gold",
    "spell_slot_1", "spell_slot_2", "spell_slot_3", "spell_slot_4",
    "spell_slot_5", "spell_slot_6", "spell_slot_7", "spell_slot_8",
    "spell_slot_9", "class_resource",
}
_VALID_STATUSES = {"alive", "unconscious", "dead", "fled", "incapacitated"}
_TRAP_WORDS = (
    "trap", "hazard", "attack", "spell", "fall", "collapse", "poison",
    "陷阱", "机关", "毒", "袭击", "攻击", "法术", "坠落", "坍塌", "爆炸",
)
_SOCIAL_SKILLS = {
    "persuasion", "persuade", "intimidation", "intimidate", "deception",
    "insight", "performance", "psychology", "charm", "fasttalk", "taunt",
    "话术", "说服", "游说", "威吓", "恐吓", "欺瞒", "洞悉", "心理学",
    "魅惑", "快速交谈", "表演", "取悦",
}


def _parse_inventory(records: Any) -> list[dict[str, Any]]:
    parsed: list[dict[str, Any]] = []
    for raw in _as_list(records):
        data = _to_dict(raw) if not isinstance(raw, str) else {"item_id": raw}
        item_id = str(data.get("item_id") or data.get("id") or data.get("name") or "").strip()
        if not item_id:
            continue
        try:
            quantity = int(data.get("quantity", 1))
        except (TypeError, ValueError):
            quantity = 1
        parsed.append(
            {
                "item_id": item_id,
                "name": str(data.get("name") or item_id),
                "quantity": max(0, quantity),
                "consumable": bool(data.get("consumable", False)),
                "effects": _to_dict(data.get("effects")),
            }
        )
    return parsed


def _parse_slots(raw: Any) -> dict[int, int]:
    slots: dict[int, int] = {}
    data = _to_dict(raw)
    for key, value in data.items():
        match = re.search(r"(\d+)", str(key))
        if not match:
            continue
        try:
            slots[int(match.group(1))] = int(value)
        except (TypeError, ValueError):
            continue
    return slots


def _class_aliases(ruleset: str, values: Any) -> set[str]:
    aliases: set[str] = set()
    index = _class_index(ruleset)
    for value in _as_list(values):
        if not value:
            continue
        key = _norm_key(value)
        aliases.add(key)
        data = index.get(key)
        if data:
            for field in ("id", "name", "name_zh"):
                if data.get(field):
                    aliases.add(_norm_key(data[field]))
    return aliases


def _known_spells(raw: Any) -> set[str]:
    found: set[str] = set()
    for entry in _as_list(raw):
        if isinstance(entry, str):
            found.add(_norm_key(entry))
        else:
            data = _to_dict(entry)
            for key in ("spell_id", "id", "name", "name_zh"):
                if data.get(key):
                    found.add(_norm_key(data[key]))
    return found


# ---------------------------------------------------------------------------
# Same-turn roll-check / theft-authorization parsing
# ---------------------------------------------------------------------------
_THEFT_SKILL_TOKENS: set[str] = {
    _norm_key(token)
    for token in (
        "潜行", "隐匿", "妙手", "巧手", "扒窃", "扒手", "偷窃", "行窃",
        "stealth", "sleight of hand", "sleight_of_hand", "pickpocket",
        "thievery", "theft", "steal", "shoplift",
    )
}
_ROLL_FAIL_TOKENS = (
    "fail", "failure", "fumble", "miss", "failed", "失败", "大失败", "未成功", "未通过",
)
_ROLL_SUCCESS_TOKENS = (
    "success", "succeeded", "critical", "regular", "normal", "hard", "extreme",
    "成功", "大成功", "常规", "困难", "极难", "通过",
)


def _boolish(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {
            "true", "yes", "1", "success", "succeeded", "ok", "pass", "passed",
            "成功", "通过",
        }:
            return True
        if text in {
            "false", "no", "0", "failure", "failed", "fail", "miss", "fumble",
            "失败", "未通过",
        }:
            return False
    return None


def _tier_outcome(value: Any, *, lenient: bool = False) -> bool | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    if any(token in text for token in _ROLL_FAIL_TOKENS):
        return False
    if any(token in text for token in _ROLL_SUCCESS_TOKENS):
        return True
    return True if lenient else None


def _collect_roll_outcomes(source: Any, *, depth: int = 0) -> list[tuple[bool, bool]]:
    """Extract ``(success, explicit_failure)`` signals from a roll-like source."""
    if source is None or depth > 4:
        return []
    if isinstance(source, str):
        bool_val = _boolish(source)
        if bool_val is not None:
            return [(bool_val, not bool_val)]
        tier_val = _tier_outcome(source, lenient=False)
        return [(tier_val, tier_val is False)] if tier_val is not None else []
    if isinstance(source, bool):
        return [(source, not source)]
    data = _to_dict(source)
    if not data:
        return []
    outcomes: list[tuple[bool, bool]] = []
    if data.get("fumble") is True:
        outcomes.append((False, True))
    for key in ("failed", "failed_check", "is_failure", "is_failed"):
        if key in data and _boolish(data.get(key)) is True:
            outcomes.append((False, True))
    success_val: bool | None = None
    for key in ("success", "succeeded", "passed", "roll_success"):
        if key in data and data.get(key) is not None:
            parsed = _boolish(data.get(key))
            if parsed is not None:
                success_val = parsed
                break
    if success_val is not None:
        outcomes.append((success_val, success_val is False))
    if data.get("tier") is not None:
        tier_val = _tier_outcome(data.get("tier"), lenient=True)
        if tier_val is not None:
            outcomes.append((tier_val, tier_val is False))
    if data.get("critical") is True or data.get("critical_success") is True:
        outcomes.append((True, False))
    for key in ("result", "outcome", "grade", "degree", "level", "roll", "roll_result"):
        if key in data and data.get(key) is not None:
            value = data.get(key)
            if isinstance(value, (dict, list, tuple)):
                outcomes.extend(_collect_roll_outcomes(value, depth=depth + 1))
            elif key == "level" and not isinstance(value, bool):
                continue
            else:
                bool_val = _boolish(value)
                if bool_val is not None:
                    outcomes.append((bool_val, not bool_val))
                else:
                    tier_val = _tier_outcome(value, lenient=False)
                    if tier_val is not None:
                        outcomes.append((tier_val, tier_val is False))
    return outcomes


def _combine_roll_outcome(*sources: Any) -> bool | None:
    """Combine roll signals; any explicit failure overrides positive signals."""
    outcomes: list[tuple[bool, bool]] = []
    for source in sources:
        outcomes.extend(_collect_roll_outcomes(source))
    if not outcomes:
        return None
    if any(outcome is False for outcome, _ in outcomes):
        return False
    if any(outcome is True for outcome, _ in outcomes):
        return True
    return None


def _executor_roll_outcome(result: Any) -> bool | None:
    """Extract roll result success from an OpExecutionResult-like dict."""
    data = _to_dict(result)
    if not data:
        return None
    sources: list[Any] = []
    roll = _to_dict(data.get("roll"))
    if roll:
        sources.append(roll)
    delta = _to_dict(data.get("state_delta"))
    if delta:
        delta_view = {
            key: delta.get(key)
            for key in ("success", "roll_success", "tier", "result", "outcome")
            if key in delta and delta.get(key) is not None
        }
        if delta_view:
            sources.append(delta_view)
    outcome = _combine_roll_outcome(*sources)
    if outcome is not None:
        return outcome
    if data.get("success") is False:
        return False
    failed_check = data.get("failed_check")
    if failed_check is True:
        return False
    return None


def _first_text(source: Any, keys: tuple[str, ...]) -> str:
    data = _to_dict(source)
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _roll_skill_text(entry: Any) -> str:
    if isinstance(entry, str):
        return entry.strip()
    data = _to_dict(entry)
    for container in (
        data,
        _to_dict(data.get("roll")),
        _to_dict(data.get("params")),
        _to_dict(data.get("state_delta")),
    ):
        text = _first_text(
            container,
            (
                "skill_or_ability", "skill", "skill_name", "check_name",
                "ability_or_skill", "check", "weapon", "weapon_id",
            ),
        )
        if text:
            return text
    return ""


def _roll_kind(entry: Any, default: str = "skill") -> str:
    data = _to_dict(entry)
    for container in (
        data,
        _to_dict(data.get("roll")),
        _to_dict(data.get("params")),
        _to_dict(data.get("state_delta")),
    ):
        text = _first_text(container, ("kind", "check_kind", "op_kind"))
        if text:
            return text
    roll = _to_dict(data.get("roll"))
    return str(roll.get("kind") or default)


def _roll_actor(entry: Any, default: str = "player") -> str:
    data = _to_dict(entry)
    for container in (
        data,
        _to_dict(data.get("roll")),
        _to_dict(data.get("params")),
        _to_dict(data.get("state_delta")),
    ):
        text = _first_text(container, ("actor_id", "entity_id", "speaker_id"))
        if text:
            return text
    return default


def _roll_tier(entry: Any) -> str:
    data = _to_dict(entry)
    for container in (
        data,
        _to_dict(data.get("roll")),
        _to_dict(data.get("params")),
        _to_dict(data.get("state_delta")),
    ):
        for key in ("tier", "outcome", "result"):
            value = container.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _roll_is_hidden(entry: Any) -> bool:
    data = _to_dict(entry)
    for container in (data, _to_dict(data.get("roll")), _to_dict(data.get("params"))):
        if "is_hidden" in container:
            return bool(container.get("is_hidden"))
        if "hidden" in container:
            return bool(container.get("hidden"))
    return False


def _is_theft_skill(raw_skill: Any, kind: Any = "") -> bool:
    for candidate in (raw_skill, kind):
        text = str(candidate or "").strip()
        if not text:
            continue
        for variant in (text, _clean_check_name(text)):
            key = _norm_key(variant)
            if not key:
                continue
            if key in _THEFT_SKILL_TOKENS:
                return True
            for token in _THEFT_SKILL_TOKENS:
                if any(ord(char) > 127 for char in token):
                    if len(token) >= 2 and token in key:
                        return True
                elif len(token) >= 4 and token in key:
                    return True
    return False


def _extract_turn_roll_entries(raw: Any) -> list[Any]:
    if raw is None:
        return []
    if isinstance(raw, dict):
        for key in ("rolls", "results", "checks", "roll_results", "entries"):
            if key in raw and isinstance(raw.get(key), (list, tuple)):
                return _extract_turn_roll_entries(raw.get(key))
        if any(
            key in raw
            for key in (
                "skill", "skill_or_ability", "skill_name", "success", "tier",
                "roll", "result", "outcome", "failed", "failed_check",
            )
        ):
            return [raw]
        return [value for value in raw.values() if isinstance(value, dict)]
    if isinstance(raw, (list, tuple, set)):
        entries: list[Any] = []
        for item in raw:
            if isinstance(item, (dict, str)):
                entries.append(item)
        return entries
    if isinstance(raw, str):
        return [raw]
    return []


def _normalize_room_exit(raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        return {"to_room_id": raw.strip(), "locked": False}
    if isinstance(raw, (list, tuple)):
        target = raw[0] if raw else ""
        spec: dict[str, Any] = {"to_room_id": str(target or "").strip()}
        if len(raw) > 1:
            spec["locked"] = bool(raw[1])
        return spec
    data = dict(_to_dict(raw))
    target = (
        data.get("to_room_id")
        or data.get("target_room_id")
        or data.get("room_id")
        or data.get("to")
        or data.get("target")
        or ""
    )
    data["to_room_id"] = str(target or "").strip()
    if "locked" in data:
        data["locked"] = bool(data.get("locked"))
    else:
        data["locked"] = bool(data.get("is_locked") or data.get("door_locked") or False)
    if not data.get("lock_key_item_id"):
        key = data.get("key_item_id") or data.get("key") or data.get("lock_key")
        if key:
            data["lock_key_item_id"] = str(key)
    return data


def _iter_exit_specs(raw: Any) -> Iterable[dict[str, Any]]:
    if raw is None:
        return
    if isinstance(raw, dict):
        if "exits" in raw and not any(
            key in raw for key in ("to_room_id", "target_room_id", "room_id", "to", "target")
        ):
            yield from _iter_exit_specs(raw.get("exits"))
            return
        if any(
            key in raw
            for key in (
                "to_room_id", "target_room_id", "room_id", "to", "target",
                "locked", "is_locked", "door_locked", "lock_key_item_id",
                "key_item_id", "key",
            )
        ):
            yield _normalize_room_exit(raw)
            return
        for target, value in raw.items():
            if isinstance(value, dict):
                spec = dict(value)
                spec.setdefault("to_room_id", target)
                yield _normalize_room_exit(spec)
            elif isinstance(value, bool):
                yield {"to_room_id": str(target), "locked": value}
            else:
                yield {"to_room_id": str(value if value is not None else target)}
        return
    if isinstance(raw, str):
        if raw.strip():
            yield {"to_room_id": raw.strip(), "locked": False}
        return
    if isinstance(raw, (int, float)):
        yield {"to_room_id": str(raw), "locked": False}
        return
    if isinstance(raw, (list, tuple)):
        if len(raw) == 2 and isinstance(raw[0], (str, int)) and isinstance(raw[1], bool):
            yield {"to_room_id": str(raw[0]), "locked": bool(raw[1])}
            return
        for item in raw:
            yield from _iter_exit_specs(item)


def _lock_key_marker(spec: dict[str, Any]) -> str:
    key = spec.get("lock_key_item_id") or spec.get("key_item_id") or spec.get("key")
    if key is not None and str(key) != "":
        return str(key)
    dc = spec.get("lock_dc")
    if dc is not None and str(dc) != "":
        return str(dc)
    return "locked"


def _item_token_match(left: Any, right: Any) -> bool:
    a, b = _norm_key(left), _norm_key(right)
    if not a or not b:
        return False
    if a == b:
        return True
    if _loose_item_match(a, b):
        return True
    short, long = sorted((a, b), key=len)
    is_cjk = any(ord(char) > 127 for char in short)
    if len(short) >= (2 if is_cjk else 4) and short in long:
        return True
    return False


def _entity_token_match(left: Any, right: Any) -> bool:
    a, b = _norm_key(left), _norm_key(right)
    if not a or not b:
        return False
    if a == b:
        return True
    short, long = sorted((a, b), key=len)
    return bool(len(short) >= 2 and short in long)


def _item_tokens_from_mapping(data: dict[str, Any]) -> list[str]:
    tokens: list[str] = []
    for key in ("item_id", "item_name", "name", "item", "id", "display_name"):
        value = data.get(key)
        if isinstance(value, dict):
            tokens.extend(_item_tokens_from_mapping(_to_dict(value)))
        elif value is not None and str(value).strip():
            tokens.append(str(value).strip())
    for extra in _as_list(data.get("item_aliases")):
        if extra is not None and str(extra).strip():
            tokens.append(str(extra).strip())
    deduped: list[str] = []
    seen: set[str] = set()
    for token in tokens:
        key = _norm_key(token)
        if key and key not in seen:
            seen.add(key)
            deduped.append(token)
    return deduped


def _unlocked_state_tokens(state_data: dict[str, Any]) -> set[str]:
    flags = _to_dict(state_data.get("flags"))
    tokens: list[Any] = []
    for key in ("unlocked_doors", "doors_unlocked", "opened_doors"):
        tokens.extend(_as_list(state_data.get(key)))
        tokens.extend(_as_list(flags.get(key)))
    normalized: set[str] = set()
    for token in tokens:
        if isinstance(token, dict):
            data = _to_dict(token)
            room_a = data.get("room_a") or data.get("a") or data.get("from_room_id")
            room_b = data.get("room_b") or data.get("b") or data.get("to_room_id")
            if room_a and room_b:
                normalized.add(f"{room_a}|{room_b}")
                normalized.add(f"{room_b}|{room_a}")
            for key in ("key_item_id", "door_id", "token"):
                if data.get(key):
                    normalized.add(str(data[key]))
        elif token is not None:
            normalized.add(str(token))
    return normalized


class _DryRunContext:
    """Mutable, self-contained simulation state for one proposal."""

    def __init__(
        self,
        state_data: dict[str, Any],
        module_data: dict[str, Any],
        ruleset: str,
        report: VerifierReport,
    ) -> None:
        self.state = state_data
        self.module = module_data
        self.ruleset = "coc7e" if ruleset == "coc7e" else "dnd5e"
        self.report = report
        self.rooms: dict[str, dict[str, Any]] = {}
        self.module_room_ids: set[str] = set()
        self.dynamic_rooms: dict[str, dict[str, Any]] = {}
        self._link_exits: dict[str, list[dict[str, Any]]] = {}
        self._dynamic_room_aliases: dict[str, str] = {}
        self.clues: dict[str, dict[str, Any]] = {}
        self.module_npcs: dict[str, dict[str, Any]] = {}
        self._public_rooms_cache: set[str] | None = None
        for room in _as_list(module_data.get("rooms")):
            data = _to_dict(room)
            room_id = str(data.get("room_id") or data.get("id") or "")
            if room_id:
                self.rooms[room_id] = data
                self.module_room_ids.add(room_id)
        self._load_dynamic_rooms(state_data)
        self._load_dynamic_room_links(state_data)
        for clue in _as_list(module_data.get("clues")):
            data = _to_dict(clue)
            clue_id = str(data.get("clue_id") or "")
            if clue_id:
                self.clues[clue_id] = data
        for npc in _as_list(module_data.get("npcs")):
            data = _to_dict(npc)
            for key in ("npc_id", "actor_id", "name"):
                if data.get(key):
                    self.module_npcs.setdefault(_norm_key(data[key]), data)
        self.npcs: dict[str, dict[str, Any]] = {}
        self.aliases: dict[str, str] = {}
        self.entities: dict[str, dict[str, Any]] = {}
        self.inventories: dict[str, list[dict[str, Any]]] = {}
        self.gold: dict[str, int] = {}
        self.slots: dict[str, dict[int, int]] = {}
        self.known_spells: dict[str, set[str]] = {}
        self.class_names: dict[str, set[str]] = {}
        self.extra_unlocked: set[str] = set()
        self.unlocked_clues: set[str] = _unlocked_clue_ids(state_data)
        self.batch_has_check: bool = False
        self.purchased_items: list[dict[str, Any]] = []
        self.roll_check_successes: list[dict[str, Any]] = []
        self.roll_check_failures: list[dict[str, Any]] = []
        self.theft_authorized: bool = False
        self.room_objects: dict[str, dict[str, dict[str, Any]]] = {}
        self._load_room_objects()
        self.pending_damage: list[tuple[int, str, str]] = []
        self._load_entities()
        self._load_turn_roll_flags()

    # -- dynamic open-world rooms / links ---------------------------------
    def _load_dynamic_rooms(self, state_data: dict[str, Any]) -> None:
        raw = state_data.get("dynamic_rooms")
        if raw is None:
            raw = _to_dict(state_data.get("flags")).get("dynamic_rooms")
        entries: list[tuple[str, dict[str, Any]]] = []
        if isinstance(raw, dict):
            single_room = "room_id" in raw or (
                any(key in raw for key in ("exits", "connected_rooms", "connections"))
                and not any(isinstance(value, dict) for value in raw.values())
            )
            if single_room:
                room_id = str(raw.get("room_id") or raw.get("id") or "").strip()
                if room_id:
                    entries.append((room_id, dict(raw)))
            else:
                for key, value in raw.items():
                    if isinstance(value, dict):
                        data = dict(value)
                    elif isinstance(value, str):
                        data = {"name": value}
                    else:
                        data = _to_dict(value)
                    entries.append((str(key), data))
        elif isinstance(raw, (list, tuple)):
            for item in raw:
                data = dict(item) if isinstance(item, dict) else _to_dict(item)
                room_id = str(data.get("room_id") or data.get("id") or "").strip()
                if room_id:
                    entries.append((room_id, data))
        elif isinstance(raw, str) and raw.strip():
            entries.append((raw.strip(), {"name": raw.strip()}))

        for key, data in entries:
            room_key = str(key or "").strip()
            room_id = str(data.get("room_id") or data.get("id") or room_key or "").strip()
            if not room_id:
                continue
            room = dict(data)
            room["room_id"] = room_id
            room["name"] = str(room.get("name") or room.get("title") or room_id)
            room["description"] = str(room.get("description") or "")
            room.setdefault("is_dynamic", True)
            room.setdefault("dynamic", True)
            normalized_exits = list(_iter_exit_specs(room.get("exits")))
            room["exits"] = normalized_exits
            if room_id in self.module_room_ids:
                # Do not overwrite the static module room, but honor any
                # dynamic topology/locks attached to an existing room id.
                dynamic_specs = list(normalized_exits)
                for field in ("connected_rooms", "connections"):
                    if room.get(field) is not None:
                        dynamic_specs.extend(_iter_exit_specs(room.get(field)))
                for spec in dynamic_specs:
                    self._add_link_edge(
                        room_id,
                        str(spec.get("to_room_id") or ""),
                        spec,
                    )
                continue
            existing = self.dynamic_rooms.get(room_id)
            if existing is not None:
                for field, value in room.items():
                    existing.setdefault(field, value)
                room = existing
            else:
                self.dynamic_rooms[room_id] = room
                self.rooms.setdefault(room_id, room)
            if room_key and room_key != room_id:
                self._dynamic_room_aliases[_norm_key(room_key)] = room_id
            self._dynamic_room_aliases[_norm_key(room_id)] = room_id
            if room.get("name"):
                self._dynamic_room_aliases[_norm_key(room["name"])] = room_id
            for alias in _as_list(room.get("aliases")):
                if alias:
                    self._dynamic_room_aliases[_norm_key(alias)] = room_id
            dynamic_specs = list(normalized_exits)
            for field in ("connected_rooms", "connections"):
                if room.get(field) is not None:
                    dynamic_specs.extend(_iter_exit_specs(room.get(field)))
            for spec in dynamic_specs:
                self._add_link_edge(
                    room_id,
                    str(spec.get("to_room_id") or ""),
                    spec,
                )

    def _add_link_edge(
        self, room_a: str, room_b: str, spec: dict[str, Any] | None = None
    ) -> None:
        source = str(room_a or "").strip()
        target = str(room_b or "").strip()
        if not source or not target or source == target:
            return
        base = dict(spec or {})
        base["to_room_id"] = target
        normalized = _normalize_room_exit(base)
        normalized["to_room_id"] = target
        outgoing = self._link_exits.setdefault(source, [])
        if not any(str(item.get("to_room_id") or "") == target for item in outgoing):
            outgoing.append(normalized)
        reverse = dict(normalized)
        reverse["to_room_id"] = source
        reverse["name"] = self._room_display(source) or reverse.get("name") or source
        incoming = self._link_exits.setdefault(target, [])
        if not any(str(item.get("to_room_id") or "") == source for item in incoming):
            incoming.append(reverse)

    def _load_dynamic_room_links(self, state_data: dict[str, Any]) -> None:
        flags = _to_dict(state_data.get("flags"))
        raw = flags.get("dynamic_room_links")
        if raw is None:
            raw = state_data.get("dynamic_room_links")
        if isinstance(raw, dict):
            for source_key, raw_links in raw.items():
                source = str(source_key or "").strip()
                if not source:
                    continue
                if isinstance(raw_links, dict) and any(
                    key in raw_links
                    for key in (
                        "to_room_id", "target_room_id", "room_id", "to", "target",
                        "locked", "is_locked", "lock_key_item_id", "key_item_id",
                        "key", "name",
                    )
                ):
                    for spec in _iter_exit_specs(raw_links):
                        self._add_link_edge(source, str(spec.get("to_room_id") or ""), spec)
                else:
                    for spec in _iter_exit_specs(raw_links):
                        self._add_link_edge(source, str(spec.get("to_room_id") or ""), spec)
        elif isinstance(raw, (list, tuple)):
            for entry in raw:
                if isinstance(entry, dict):
                    data = dict(entry)
                    source = (
                        data.get("from_room_id")
                        or data.get("room_id")
                        or data.get("room_a")
                        or data.get("static_room")
                        or data.get("from")
                    )
                    target = data.get("to_room_id") or data.get("target_room_id")
                    if source and target:
                        data["to_room_id"] = target
                        self._add_link_edge(str(source), str(target), data)
                else:
                    for spec in _iter_exit_specs(entry):
                        source = (
                            spec.get("from_room_id")
                            or spec.get("room_id")
                            or spec.get("room_a")
                            or spec.get("from")
                        )
                        target = spec.get("to_room_id") or spec.get("target_room_id")
                        if source and target:
                            self._add_link_edge(
                                str(source), str(target), {**spec, "to_room_id": target}
                            )

    def _room_display(self, room_id: Any) -> str:
        text = str(room_id or "").strip()
        room = self.rooms.get(text) or self.dynamic_rooms.get(text) or {}
        return str(room.get("name") or room.get("title") or text)

    def ensure_dynamic_room(
        self,
        room_id: str,
        from_room: str | None,
        name: str | None = None,
        description: str | None = None,
    ) -> str:
        """Ensure an open-world destination exists in the simulated world."""
        rid = str(room_id or "").strip()
        if not rid:
            return ""
        source = str(from_room or "").strip()
        room = self.rooms.get(rid)
        if rid in self.module_room_ids and isinstance(room, dict):
            # Never overwrite static module rooms; only link when needed.
            pass
        elif isinstance(room, dict):
            if name and not str(room.get("name") or "").strip():
                room["name"] = str(name)
            if description and not str(room.get("description") or "").strip():
                room["description"] = str(description)
            if rid not in self.module_room_ids:
                room.setdefault("room_id", rid)
                room.setdefault("is_dynamic", True)
                room.setdefault("dynamic", True)
                room.setdefault("exits", [])
                self.dynamic_rooms.setdefault(rid, room)
                self._dynamic_room_aliases[_norm_key(rid)] = rid
                if room.get("name"):
                    self._dynamic_room_aliases.setdefault(_norm_key(room["name"]), rid)
        else:
            room = {
                "room_id": rid,
                "name": str(name or rid),
                "description": str(description or ""),
                "exits": [],
                "connected_rooms": [],
                "is_dynamic": True,
                "dynamic": True,
            }
            self.rooms[rid] = room
            self.dynamic_rooms[rid] = room
            self._dynamic_room_aliases[_norm_key(rid)] = rid
            if room.get("name"):
                self._dynamic_room_aliases[_norm_key(room["name"])] = rid
        if source and source != rid:
            if rid in self.dynamic_rooms:
                exits = self.dynamic_rooms[rid].setdefault("exits", [])
                if isinstance(exits, list) and not any(
                    str(_to_dict(item).get("to_room_id") or (item if isinstance(item, str) else ""))
                    == source
                    for item in exits
                ):
                    exits.append(
                        {
                            "to_room_id": source,
                            "name": self._room_display(source),
                            "locked": False,
                        }
                    )
            self._add_link_edge(
                source,
                rid,
                {"to_room_id": rid, "name": str(name or rid), "locked": False},
            )
        return rid

    def canonical_room_id(self, value: Any) -> str:
        """Map room id/name/alias to a canonical id; unknown text is kept."""
        text = str(value or "").strip()
        if not text:
            return ""
        if text in self.rooms or text in self.module_room_ids:
            return text
        key = _norm_key(text)
        if not key:
            return text
        for room_id, room in self.rooms.items():
            if _norm_key(room_id) == key:
                return room_id
            if _norm_key(room.get("name")) == key:
                return room_id
            if any(_norm_key(alias) == key for alias in _as_list(room.get("aliases"))):
                return room_id
        if key in self._dynamic_room_aliases:
            return self._dynamic_room_aliases[key]
        return text

    def _iter_room_exits(self, room_id: str) -> list[dict[str, Any]]:
        rid = str(room_id or "").strip()
        specs: list[dict[str, Any]] = []
        room = self.rooms.get(rid) or self.dynamic_rooms.get(rid) or {}
        if isinstance(room, dict):
            for raw in _as_list(room.get("exits")):
                specs.extend(_iter_exit_specs(raw))
            for field in ("connected_rooms", "connections"):
                if room.get(field) is not None:
                    specs.extend(_iter_exit_specs(room.get(field)))
        for item in self._link_exits.get(rid, []):
            specs.append(dict(item))
        return [spec for spec in specs if str(spec.get("to_room_id") or "").strip()]

    def _load_room_objects(self) -> None:
        live_all = _to_dict(self.state.get("room_objects"))
        for room_id, room_spec in self.rooms.items():
            bucket: dict[str, dict[str, Any]] = {}
            live_room = live_all.get(room_id) or {}
            live_map: dict[str, dict[str, Any]] = {}
            if isinstance(live_room, dict):
                for key, val in live_room.items():
                    data = _to_dict(val)
                    oid = str(data.get("object_id") or key)
                    if oid:
                        live_map[oid] = data
            elif isinstance(live_room, list):
                for val in live_room:
                    data = _to_dict(val)
                    oid = str(data.get("object_id") or "")
                    if oid:
                        live_map[oid] = data
            for raw_obj in _as_list(room_spec.get("objects")):
                spec = _to_dict(raw_obj)
                oid = str(spec.get("object_id") or "")
                if not oid:
                    continue
                merged = dict(spec)
                if oid in live_map:
                    merged.update({k: v for k, v in live_map[oid].items() if v is not None})
                bucket[oid] = merged
            for oid, data in live_map.items():
                if oid not in bucket:
                    bucket[oid] = dict(data)
            self.room_objects[room_id] = bucket

    # -- entity loading ---------------------------------------------------
    def _register(self, primary: str, entity: dict[str, Any], aliases: list[str]) -> None:
        if not primary:
            return
        self.entities[primary] = entity
        for alias in aliases + [primary, entity.get("name", "")]:
            text = str(alias or "").strip()
            if not text:
                continue
            self.aliases[text] = primary
            self.aliases[text.lower()] = primary

    def _load_entities(self) -> None:
        player = _to_dict(self.state.get("player"))
        if player:
            primary = str(player.get("actor_id") or "player")
            room = str(
                self.state.get("current_room_id")
                or player.get("room_id")
                or player.get("room")
                or ""
            )
            self._register(
                primary,
                {
                    "kind": "player",
                    "name": str(player.get("name") or primary),
                    "room": room,
                    "status": str(player.get("status") or "alive"),
                    "max_hp": int(player.get("max_hp") or 0),
                    "max_san": int(player.get("max_san") or 0),
                },
                ["player"],
            )
            self.inventories[primary] = _parse_inventory(player.get("inventory"))
            try:
                self.gold[primary] = int(player.get("gold") or 0)
            except (TypeError, ValueError):
                self.gold[primary] = 0
            self.slots[primary] = _parse_slots(player.get("spell_slots"))
            self.known_spells[primary] = _known_spells(player.get("known_spells"))
            self.class_names[primary] = _class_aliases(
                self.ruleset,
                [
                    player.get("class_name"), player.get("class_id"),
                    player.get("occupation"), player.get("class"),
                ],
            )

        companion = _to_dict(self.state.get("companion"))
        if companion:
            primary = str(
                companion.get("actor_id") or companion.get("companion_id") or "companion"
            )
            room = str(
                companion.get("room_id")
                or companion.get("room")
                or self.state.get("current_room_id")
                or ""
            )
            self._register(
                primary,
                {
                    "kind": "companion",
                    "name": str(companion.get("name") or primary),
                    "room": room,
                    "status": str(companion.get("status") or "alive"),
                    "max_hp": int(companion.get("max_hp") or 0),
                    "max_san": int(companion.get("max_san") or 0),
                },
                ["companion", str(companion.get("companion_id") or "")],
            )
            self.inventories[primary] = _parse_inventory(companion.get("inventory"))
            try:
                self.gold[primary] = int(companion.get("gold") or 0)
            except (TypeError, ValueError):
                self.gold[primary] = 0
            self.slots[primary] = _parse_slots(companion.get("spell_slots"))
            self.known_spells[primary] = _known_spells(companion.get("known_spells"))
            self.class_names[primary] = _class_aliases(
                self.ruleset,
                [companion.get("class_name"), companion.get("class_id")],
            )

        flags = _to_dict(self.state.get("flags"))
        npc_inv_store = _to_dict(flags.get("npc_inventories"))
        if not npc_inv_store:
            npc_inv_store = _to_dict(self.state.get("npc_inventories"))
        npcs = self.state.get("npcs") or {}
        rows = (
            [(str(key), value) for key, value in npcs.items()]
            if isinstance(npcs, dict)
            else [(None, value) for value in _as_list(npcs)]
        )
        for key, raw in rows:
            data = _to_dict(raw)
            primary = str(data.get("npc_id") or data.get("actor_id") or key or "")
            if not primary:
                continue
            room = str(
                data.get("room_id")
                or data.get("room")
                or data.get("location_id")
                or data.get("location")
                or ""
            )
            raw_aliases = [
                str(item)
                for item in _as_list(data.get("aliases")) + _as_list(data.get("alias"))
                if item
            ]
            self._register(
                primary,
                {
                    "kind": "npc",
                    "name": str(data.get("name") or primary),
                    "room": room,
                    "status": str(data.get("status") or "alive"),
                    "max_hp": int(data.get("max_hp") or 0),
                    "max_san": 0,
                    "is_dynamic": bool(data.get("is_dynamic", False)),
                    "shop_items": [_to_dict(item) for item in _as_list(data.get("shop_items"))],
                },
                [
                    str(data.get("actor_id") or ""),
                    key or "",
                    str(data.get("name") or ""),
                    *raw_aliases,
                ],
            )
            raw_inventory = data.get("inventory")
            if not _as_list(raw_inventory) and npc_inv_store:
                for candidate in (
                    primary,
                    str(data.get("npc_id") or ""),
                    str(data.get("actor_id") or ""),
                    key or "",
                    str(data.get("name") or ""),
                    *raw_aliases,
                ):
                    if candidate and candidate in npc_inv_store:
                        raw_inventory = npc_inv_store[candidate]
                        break
            npc_data = dict(data)
            npc_data.setdefault("npc_id", primary)
            npc_data.setdefault("actor_id", primary)
            npc_data.setdefault("name", str(data.get("name") or primary))
            npc_data["room_id"] = room
            npc_data["status"] = str(data.get("status") or "alive")
            npc_data["is_dynamic"] = bool(data.get("is_dynamic", False))
            if raw_aliases:
                npc_data["aliases"] = raw_aliases
            self.npcs[primary] = npc_data
            self.inventories[primary] = _parse_inventory(raw_inventory)
            try:
                self.gold[primary] = int(data.get("gold") or 0)
            except (TypeError, ValueError):
                self.gold[primary] = 0

    # -- lookups ----------------------------------------------------------
    def primary(self, entity_id: Any) -> str:
        text = str(entity_id or "").strip()
        return self.aliases.get(text) or self.aliases.get(text.lower()) or text

    def known(self, entity_id: Any) -> bool:
        primary = self.primary(entity_id)
        return primary in self.entities

    def entity(self, entity_id: Any) -> dict[str, Any]:
        return self.entities.get(self.primary(entity_id), {})

    def name(self, entity_id: Any) -> str:
        return str(self.entity(entity_id).get("name") or self.primary(entity_id))

    def status(self, entity_id: Any) -> str | None:
        entity = self.entity(entity_id)
        return str(entity.get("status")) if entity else None

    def is_alive(self, entity_id: Any) -> bool | None:
        status = self.status(entity_id)
        if status is None:
            return None
        return status == "alive"

    def room(self, entity_id: Any) -> str | None:
        entity = self.entity(entity_id)
        return str(entity.get("room")) if entity else None

    def same_room(self, entity_a: Any, entity_b: Any) -> bool | None:
        room_a, room_b = self.room(entity_a), self.room(entity_b)
        if room_a is None or room_b is None:
            return None
        return self.canonical_room_id(room_a) == self.canonical_room_id(room_b)

    def set_status(self, entity_id: Any, status: str) -> None:
        primary = self.primary(entity_id)
        if primary in self.entities:
            self.entities[primary]["status"] = status

    def set_room(self, entity_id: Any, room_id: str) -> None:
        primary = self.primary(entity_id)
        if primary in self.entities:
            self.entities[primary]["room"] = room_id

    # -- inventory / economy ---------------------------------------------
    def _item(self, entity_id: Any, item_id: Any) -> dict[str, Any] | None:
        primary = self.primary(entity_id)
        wanted = str(item_id or "")
        if not wanted.strip():
            return None
        wanted_key = _norm_key(wanted)
        records = self.inventories.get(primary, [])
        for record in records:
            if _norm_key(record.get("item_id")) == wanted_key or _norm_key(record.get("name")) == wanted_key:
                return record
        for record in records:
            if _item_token_match(wanted, record.get("item_id")) or _item_token_match(
                wanted, record.get("name")
            ):
                return record
        return None

    def item_quantity(self, entity_id: Any, item_id: Any) -> int:
        record = self._item(entity_id, item_id)
        return int(record.get("quantity") or 0) if record else 0

    def has_item(self, entity_id: Any, item_id: Any, quantity: int = 1) -> bool:
        return self.item_quantity(entity_id, item_id) >= quantity

    def consume_item(self, entity_id: Any, item_id: Any, quantity: int = 1) -> bool:
        record = self._item(entity_id, item_id)
        if not record or int(record.get("quantity") or 0) < quantity:
            return False
        record["quantity"] = int(record["quantity"]) - quantity
        if record["quantity"] <= 0:
            self.inventories[self.primary(entity_id)].remove(record)
        return True

    def add_item(self, entity_id: Any, item: dict[str, Any], quantity: int = 1) -> None:
        primary = self.primary(entity_id)
        existing = self._item(primary, item.get("item_id") or item.get("name"))
        if existing:
            existing["quantity"] = int(existing.get("quantity") or 0) + quantity
            return
        self.inventories.setdefault(primary, []).append(
            {
                "item_id": str(item.get("item_id") or item.get("name") or "item"),
                "name": str(item.get("name") or item.get("item_id") or "item"),
                "quantity": quantity,
                "consumable": bool(item.get("consumable", False)),
                "effects": _to_dict(item.get("effects")),
            }
        )

    def gold_of(self, entity_id: Any) -> int:
        return int(self.gold.get(self.primary(entity_id), 0))

    def add_gold(self, entity_id: Any, delta: int) -> int:
        primary = self.primary(entity_id)
        self.gold[primary] = int(self.gold.get(primary, 0)) + delta
        return self.gold[primary]

    def slot_count(self, entity_id: Any, level: int) -> int:
        return int(self.slots.get(self.primary(entity_id), {}).get(level, 0))

    def consume_slot(self, entity_id: Any, level: int) -> bool:
        primary = self.primary(entity_id)
        current = int(self.slots.get(primary, {}).get(level, 0))
        if current <= 0:
            return False
        self.slots.setdefault(primary, {})[level] = current - 1
        return True

    def _raw_npc_by_id(self, candidates: Iterable[Any]) -> dict[str, Any] | None:
        candidate_list = [str(item).strip() for item in candidates if str(item or "").strip()]
        for candidate in candidate_list:
            primary = self.primary(candidate)
            found = self.npcs.get(primary) or self.npcs.get(candidate)
            if isinstance(found, dict):
                return found
        wanted = {_norm_key(item) for item in candidate_list if _norm_key(item)}
        if not wanted:
            return None
        for data in self.npcs.values():
            if not isinstance(data, dict):
                continue
            values = [
                data.get("npc_id"),
                data.get("actor_id"),
                data.get("name"),
                *_as_list(data.get("aliases")),
            ]
            if any(_norm_key(value) in wanted for value in values if value):
                return data
        return None

    def module_npc(self, entity_id: Any) -> dict[str, Any] | None:
        primary = self.primary(entity_id)
        entity = self.entity(entity_id)
        raw = self.npcs.get(primary) if isinstance(self.npcs.get(primary), dict) else {}
        names: set[str] = set()
        for value in (
            primary,
            entity_id,
            entity.get("name"),
            raw.get("npc_id"),
            raw.get("actor_id"),
            raw.get("name"),
            *_as_list(raw.get("aliases")),
        ):
            text = str(value or "").strip()
            if text:
                names.add(text)
        module_hit: dict[str, Any] | None = None
        for name in names:
            hit = self.module_npcs.get(_norm_key(name))
            if hit:
                module_hit = hit
                break
        if module_hit is None:
            for name in names:
                found = _seller_items(self.module, name)
                if found:
                    module_hit = {
                        "npc_id": primary,
                        "name": name,
                        "shop_items": found,
                        "is_shopkeeper": True,
                    }
                    break
        raw_hit = self._raw_npc_by_id(names)
        if raw_hit is None and raw:
            raw_hit = raw
        if module_hit is None and raw_hit is None:
            entity_items = [_to_dict(item) for item in _as_list(entity.get("shop_items")) if item]
            if entity_items:
                return {
                    "npc_id": primary,
                    "name": entity.get("name") or primary,
                    "shop_items": entity_items,
                    "is_shopkeeper": True,
                    "is_dynamic": bool(entity.get("is_dynamic", False)),
                }
            return None
        merged = dict(module_hit or {})
        if raw_hit:
            raw_items = [_to_dict(item) for item in _as_list(raw_hit.get("shop_items")) if item]
            for key, value in raw_hit.items():
                if key == "shop_items":
                    if raw_items:
                        merged["shop_items"] = raw_items
                    else:
                        merged.setdefault("shop_items", [])
                elif value is not None and str(value) != "":
                    merged[key] = value
        if not merged.get("name"):
            merged["name"] = entity.get("name") or primary
        if not merged.get("npc_id"):
            merged["npc_id"] = primary
        merged["shop_items"] = [
            _to_dict(item) for item in _as_list(merged.get("shop_items")) if item
        ]
        merged["is_shopkeeper"] = bool(
            merged.get("is_shopkeeper") or merged.get("shop_items")
        )
        if (raw_hit and raw_hit.get("is_dynamic")) or entity.get("is_dynamic"):
            merged["is_dynamic"] = True
        return merged

    def npc_shop_items(self, entity_id: Any) -> list[dict[str, Any]]:
        data = self.module_npc(entity_id) or {}
        items = [_to_dict(item) for item in _as_list(data.get("shop_items")) if item]
        if not items:
            entity = self.entity(entity_id)
            items = [_to_dict(item) for item in _as_list(entity.get("shop_items")) if item]
        return items

    def _seller_aliases(self, seller: Any) -> list[str]:
        tokens: list[str] = []
        seen: set[str] = set()

        def add(value: Any) -> None:
            if value is None:
                return
            text = str(value).strip()
            if text and text not in seen:
                seen.add(text)
                tokens.append(text)

        add(seller)
        if self.known(seller):
            primary = self.primary(seller)
            add(primary)
            add(self.entity(seller).get("name"))
            raw = self.npcs.get(primary) if isinstance(self.npcs.get(primary), dict) else {}
            for key in ("npc_id", "actor_id", "name"):
                add(raw.get(key))
            for alias in _as_list(raw.get("aliases")):
                add(alias)
            module_data = self.module_npc(seller) or {}
            for key in ("npc_id", "actor_id", "name"):
                add(module_data.get(key))
        return tokens

    # -- same-turn roll / theft authorization ----------------------------
    def _record_roll_entry(
        self,
        *,
        skill: str,
        kind: str,
        actor_id: str,
        tier: str,
        is_hidden: bool,
        outcome: bool | None,
        source: str,
    ) -> None:
        if outcome is None:
            return
        entry = {
            "skill": str(skill or ""),
            "skill_or_ability": str(skill or ""),
            "kind": str(kind or "skill"),
            "actor_id": str(actor_id or "player"),
            "tier": str(tier or ""),
            "is_hidden": bool(is_hidden),
            "success": bool(outcome),
            "source": str(source or ""),
        }
        if outcome:
            self.roll_check_successes.append(entry)
            if _is_theft_skill(entry["skill"], entry["kind"]):
                self.theft_authorized = True
        else:
            self.roll_check_failures.append(entry)

    def _load_turn_roll_flags(self) -> None:
        flags = _to_dict(self.state.get("flags"))
        for key in ("_turn_rolls", "turn_roll_results", "_turn_checks"):
            raw = flags.get(key)
            if raw is None:
                raw = self.state.get(key)
            for entry in _extract_turn_roll_entries(raw):
                if isinstance(entry, str):
                    outcome = _combine_roll_outcome(entry)
                    skill = entry
                    kind = "skill"
                    actor_id = "player"
                    tier = ""
                    is_hidden = False
                else:
                    entry_data = _to_dict(entry)
                    if str(entry_data.get("op") or "") == "roll_check":
                        outcome = _executor_roll_outcome(entry_data)
                    else:
                        outcome = _combine_roll_outcome(entry_data)
                    skill = _roll_skill_text(entry)
                    kind = _roll_kind(entry)
                    actor_id = _roll_actor(entry)
                    tier = _roll_tier(entry)
                    is_hidden = _roll_is_hidden(entry)
                self._record_roll_entry(
                    skill=skill,
                    kind=kind,
                    actor_id=actor_id,
                    tier=tier,
                    is_hidden=is_hidden,
                    outcome=outcome,
                    source=key,
                )

    def ingest_roll_checks(
        self,
        normalized: list[tuple[str, str, str | None, dict[str, Any]]],
        executor_results: dict[int, dict[str, Any]] | None = None,
    ) -> None:
        results = executor_results or {}
        for index, (name, actor, _target, params) in enumerate(normalized or []):
            if name != "roll_check":
                continue
            params_data = _to_dict(params)
            exec_result = _to_dict(results.get(index, {}))
            exec_roll = _to_dict(exec_result.get("roll"))
            raw_skill = (
                _roll_skill_text(params_data)
                or _roll_skill_text(exec_roll)
                or _first_text(_to_dict(exec_result.get("state_delta")), ("skill",))
            )
            kind = (
                _roll_kind(params_data, default="")
                or _roll_kind(exec_roll, default="")
                or _infer_check_kind(raw_skill, params_data)
            )
            actor_id = str(
                params_data.get("actor_id")
                or actor
                or _roll_actor(exec_roll)
                or "player"
            )
            tier = _roll_tier(params_data) or _roll_tier(exec_roll)
            is_hidden = _roll_is_hidden(params_data) or _roll_is_hidden(exec_roll)
            params_outcome = _combine_roll_outcome(params_data)
            if params_outcome is not None:
                outcome: bool | None = params_outcome
            else:
                outcome = _executor_roll_outcome(exec_result)
                if outcome is None and exec_roll:
                    outcome = _combine_roll_outcome(exec_roll)
            self._record_roll_entry(
                skill=raw_skill,
                kind=kind,
                actor_id=actor_id,
                tier=tier,
                is_hidden=is_hidden,
                outcome=outcome,
                source=f"batch:{index}",
            )

    # -- anti-freeload protection / purchase tracking -------------------
    def item_protections(
        self, item_tokens: list[str], actor: Any, recipient: Any
    ) -> list[dict[str, Any]]:
        protections: list[dict[str, Any]] = []
        reference_room: str | None = None
        if recipient and self.known(recipient):
            reference_room = self.room(recipient)
        if reference_room is None and actor and self.known(actor):
            reference_room = self.room(actor)
        if reference_room is None:
            reference_room = str(self.state.get("current_room_id") or "")
        ref_key = self.canonical_room_id(reference_room) if reference_room else ""

        def shop_items_match(shop_items: list[dict[str, Any]]) -> list[list[Any]]:
            matches: list[list[Any]] = []
            for shop_item in shop_items:
                aliases = [
                    shop_item.get("item_id"),
                    shop_item.get("id"),
                    shop_item.get("name"),
                    shop_item.get("item_name"),
                    shop_item.get("name_zh"),
                ]
                aliases = [alias for alias in aliases if alias]
                if any(
                    _item_token_match(ref, alias)
                    for ref in item_tokens
                    for alias in aliases
                ):
                    matches.append(aliases)
            return matches

        for primary, entity in self.entities.items():
            if entity.get("kind") != "npc":
                continue
            if self.is_alive(primary) is not True:
                continue
            npc_room = str(entity.get("room") or "")
            npc_key = self.canonical_room_id(npc_room) if npc_room else ""
            if ref_key and npc_key and npc_key != ref_key:
                continue
            if ref_key and not npc_key:
                continue
            shop_items = self.npc_shop_items(primary)
            if not shop_items:
                continue
            for aliases in shop_items_match(shop_items):
                protections.append(
                    {
                        "seller_tokens": self._seller_aliases(primary),
                        "item_aliases": aliases,
                        "source": f"shopkeeper:{self.name(primary)}",
                    }
                )
        # Module-blueprint NPCs also exist in the world even if the session
        # snapshot did not materialise them in state.npcs.
        for raw_module_npc in _as_list(self.module.get("npcs")):
            module_npc = _to_dict(raw_module_npc)
            identifiers = [
                module_npc.get("npc_id"),
                module_npc.get("actor_id"),
                module_npc.get("name"),
            ]
            if any(value and self.known(value) for value in identifiers):
                continue
            if str(module_npc.get("status") or "alive").strip().lower() == "dead":
                continue
            npc_room = str(
                module_npc.get("room_id")
                or module_npc.get("room")
                or module_npc.get("location_id")
                or ""
            )
            npc_key = self.canonical_room_id(npc_room) if npc_room else ""
            if ref_key and npc_key and npc_key != ref_key:
                continue
            if ref_key and not npc_key:
                continue
            shop_items = [
                _to_dict(item)
                for item in _as_list(module_npc.get("shop_items"))
                if item
            ]
            if not shop_items:
                continue
            seller_tokens: list[str] = []
            for value in identifiers:
                text = str(value or "").strip()
                if text and all(_norm_key(text) != _norm_key(existing) for existing in seller_tokens):
                    seller_tokens.append(text)
            for aliases in shop_items_match(shop_items):
                protections.append(
                    {
                        "seller_tokens": seller_tokens,
                        "item_aliases": aliases,
                        "source": f"shopkeeper:{module_npc.get('name') or module_npc.get('npc_id')}",
                    }
                )
        flags = _to_dict(self.state.get("flags"))
        unpaid_raw = flags.get("unpaid_declined_items")
        if unpaid_raw is None:
            unpaid_raw = self.state.get("unpaid_declined_items")
        for entry in _as_list(unpaid_raw):
            aliases: list[str] = []
            seller = ""
            if isinstance(entry, str):
                aliases = [entry]
            else:
                data = _to_dict(entry)
                for key in ("item_id", "id", "name", "item_name", "item"):
                    value = data.get(key)
                    if isinstance(value, dict):
                        aliases.extend(_item_tokens_from_mapping(_to_dict(value)))
                    elif value is not None and str(value).strip():
                        aliases.append(str(value).strip())
                seller = str(
                    data.get("seller_id")
                    or data.get("seller")
                    or data.get("npc_id")
                    or ""
                ).strip()
            if not aliases:
                continue
            if any(
                _item_token_match(ref, alias)
                for ref in item_tokens
                for alias in aliases
            ):
                seller_tokens = self._seller_aliases(seller) if seller else []
                protections.append(
                    {
                        "seller_tokens": seller_tokens,
                        "item_aliases": aliases,
                        "source": "unpaid_declined_items",
                    }
                )
        return protections

    def record_purchase(
        self,
        *,
        item_record: dict[str, Any],
        item_ref: str,
        seller: str,
        buyer: str,
        quantity: int,
        price: float,
    ) -> None:
        item_aliases = _item_tokens_from_mapping(item_record)
        for candidate in (
            item_ref,
            item_record.get("item_id"),
            item_record.get("id"),
            item_record.get("name"),
            item_record.get("name_zh"),
        ):
            if candidate is not None and str(candidate).strip():
                text = str(candidate).strip()
                if all(_norm_key(text) != _norm_key(existing) for existing in item_aliases):
                    item_aliases.append(text)
        self.purchased_items.append(
            {
                "item_id": str(item_record.get("item_id") or item_ref),
                "name": str(item_record.get("name") or item_ref),
                "item_aliases": item_aliases,
                "seller_id": str(seller or ""),
                "seller_name": self.name(seller) if self.known(seller) else str(seller or ""),
                "seller_aliases": self._seller_aliases(seller),
                "buyer_id": str(buyer or ""),
                "quantity": int(quantity),
                "price_gold": float(price),
            }
        )

    def purchase_covers(self, item_tokens: list[str], seller_tokens: list[str]) -> bool:
        for record in self.purchased_items:
            rec_items = list(record.get("item_aliases") or [])
            for key in ("item_id", "name"):
                if record.get(key):
                    rec_items.append(record[key])
            if not any(
                _item_token_match(ref, alias)
                for ref in item_tokens
                for alias in rec_items
                if alias
            ):
                continue
            if seller_tokens:
                rec_sellers = list(record.get("seller_aliases") or [])
                for key in ("seller_id", "seller_name"):
                    if record.get(key):
                        rec_sellers.append(record[key])
                if not any(
                    _entity_token_match(wanted, alias)
                    for wanted in seller_tokens
                    for alias in rec_sellers
                    if alias
                ):
                    continue
            return True
        return False

    def unpaid_guard(
        self,
        index: int,
        item_tokens: list[str],
        recipient: Any,
        actor: Any,
    ) -> bool:
        """Block granting/ground-taking protected shop items without pay/theft."""
        protections = self.item_protections(item_tokens, actor, recipient)
        if not protections:
            return False
        if self.theft_authorized:
            return False
        if any(
            self.purchase_covers(item_tokens, list(prot.get("seller_tokens") or []))
            for prot in protections
        ):
            return False
        sources = sorted(
            {str(prot.get("source") or "") for prot in protections if prot.get("source")}
        )
        source_text = f"（来源：{', '.join(sources)}）" if sources else ""
        self.report.add_error(
            "unpaid_shop_item",
            "anti_freeload_guard 反白嫖保护：该物品属于在场存活商人的在售商品或未付款商品"
            f"{source_text}。必须先在同一提案中用 purchase_item 支付金币购买，"
            "或同一回合成功通过偷窃检定（潜行/隐匿/妙手/巧手/扒窃/Stealth/Sleight of Hand），"
            "否则不能免费获得。",
            index,
        )
        return True

    # -- movement ---------------------------------------------------------
    def exits_between(self, room_a: str, room_b: str) -> list[dict[str, Any]]:
        a = self.canonical_room_id(room_a)
        b = self.canonical_room_id(room_b)
        found: list[dict[str, Any]] = []
        for source, target in ((a, b), (b, a)):
            for spec in self._iter_room_exits(source):
                raw_target = str(spec.get("to_room_id") or "").strip()
                if raw_target == target or (
                    raw_target and self.canonical_room_id(raw_target) == target
                ):
                    found.append(spec)
        return found

    def exit_between(self, room_a: str, room_b: str) -> dict[str, Any] | None:
        specs = self.exits_between(room_a, room_b)
        if not specs:
            return None
        for spec in specs:
            if bool(spec.get("locked")):
                return spec
        return specs[0]

    def is_exit_open(
        self,
        entity_id: Any,
        actor: Any,
        room_a: str,
        room_b: str,
        exit_spec: dict[str, Any],
    ) -> bool:
        spec = _normalize_room_exit(exit_spec or {})
        if not bool(spec.get("locked")):
            return True
        if (
            f"{room_a}|{room_b}" in self.extra_unlocked
            or f"{room_b}|{room_a}" in self.extra_unlocked
        ):
            return True
        tokens = _unlocked_state_tokens(self.state) | set(self.extra_unlocked)
        pair = {room_a, room_b}
        for raw in tokens:
            cleaned = str(raw).strip()
            variants = {
                cleaned,
                cleaned.replace("->", "|")
                .replace("::", "|")
                .replace(":", "|")
                .replace("/", "|")
                .replace(">", "|"),
            }
            for variant in variants:
                parts = [part for part in variant.split("|") if part]
                if len(parts) >= 2 and {parts[0], parts[-1]} == pair:
                    return True
            key_item = spec.get("lock_key_item_id") or spec.get("key_item_id") or spec.get("key")
            if key_item and cleaned == str(key_item):
                return True
            if cleaned == str(spec.get("to_room_id") or ""):
                return True
        key = str(
            spec.get("lock_key_item_id")
            or spec.get("key_item_id")
            or spec.get("key")
            or ""
        ).strip()
        if key and (
            self.has_item(entity_id, key)
            or (actor and self.has_item(actor, key))
        ):
            return True
        try:
            if self.can_move(entity_id, room_a, room_b):
                return True
        except Exception:
            pass
        return False

    def room_is_trapped(self, room_id: str, entity_id: Any, actor: Any) -> bool:
        rid = self.canonical_room_id(room_id)
        if rid not in self.module_room_ids:
            return False
        outgoing: list[tuple[str, dict[str, Any]]] = []
        for spec in self._iter_room_exits(rid):
            target = str(spec.get("to_room_id") or "").strip()
            if target and target != rid:
                outgoing.append((target, spec))
        if not outgoing:
            # No declared exits: absence is not a proven lock contradiction.
            return False
        for target, spec in outgoing:
            pair_spec = self.exit_between(rid, target) or spec
            if not bool(pair_spec.get("locked")):
                return False
            if self.is_exit_open(entity_id, actor, rid, target, pair_spec):
                return False
        return True

    def add_unlocked(self, room_a: str, room_b: str) -> None:
        self.extra_unlocked.add(f"{room_a}|{room_b}")
        self.extra_unlocked.add(f"{room_b}|{room_a}")

    def _temp_state(self) -> dict[str, Any]:
        player_primary = next(
            (key for key, ent in self.entities.items() if ent.get("kind") == "player"),
            "player",
        )
        companion_primary = next(
            (key for key, ent in self.entities.items() if ent.get("kind") == "companion"),
            None,
        )
        player_entity = self.entities.get(player_primary, {})
        temp: dict[str, Any] = {
            "current_room_id": player_entity.get("room"),
            "player": {
                "actor_id": player_primary,
                "name": player_entity.get("name"),
                "status": player_entity.get("status"),
                "room_id": player_entity.get("room"),
                "inventory": self.inventories.get(player_primary, []),
            },
            "companion": None,
            "npcs": {},
            "dynamic_rooms": {
                room_id: dict(room_data)
                for room_id, room_data in self.dynamic_rooms.items()
            },
        }
        if companion_primary:
            companion_entity = self.entities.get(companion_primary, {})
            temp["companion"] = {
                "actor_id": companion_primary,
                "companion_id": companion_primary,
                "name": companion_entity.get("name"),
                "status": companion_entity.get("status"),
                "room_id": companion_entity.get("room"),
                "inventory": self.inventories.get(companion_primary, []),
            }
        for primary, entity in self.entities.items():
            if entity.get("kind") != "npc":
                continue
            raw_npc = self.npcs.get(primary) if isinstance(self.npcs.get(primary), dict) else {}
            temp["npcs"][primary] = {
                "npc_id": primary,
                "actor_id": primary,
                "name": entity.get("name"),
                "status": entity.get("status"),
                "room_id": entity.get("room"),
                "inventory": self.inventories.get(primary, []),
                "is_dynamic": bool(entity.get("is_dynamic", raw_npc.get("is_dynamic", False))),
                "shop_items": _as_list(entity.get("shop_items") or raw_npc.get("shop_items")),
                "aliases": _as_list(raw_npc.get("aliases")),
            }
        flags = dict(_to_dict(self.state.get("flags")))
        for key in ("facts", "world_facts", "active_facts"):
            flags.pop(key, None)
        existing = list(_as_list(self.state.get("unlocked_doors")))
        existing.extend(_as_list(flags.get("unlocked_doors")))
        flags["unlocked_doors"] = existing + sorted(self.extra_unlocked)
        if self._link_exits:
            flags["dynamic_room_links"] = {
                room_id: [dict(spec) for spec in specs]
                for room_id, specs in self._link_exits.items()
                if specs
            }
        temp["flags"] = flags
        return temp

    def can_move(self, entity_id: Any, from_room: str, to_room: str) -> bool:
        from_key = self.canonical_room_id(from_room)
        to_key = self.canonical_room_id(to_room)
        if from_key == to_key:
            return True
        primary = self.primary(entity_id)
        return bool(
            datalog_can_move(
                self._temp_state(), self.module, primary, from_key, to_key
            )
        )


# ---------------------------------------------------------------------------
# Optional deterministic executor probe
# ---------------------------------------------------------------------------
def _normalize_op(raw: Any) -> tuple[str, str, str | None, dict[str, Any]]:
    data = raw if isinstance(raw, dict) else _to_dict(raw)
    params = dict(_to_dict(data.get("params")))
    for key, value in data.items():
        if key != "params":
            params.setdefault(key, value)
    name = str(params.get("op") or data.get("op") or "").strip()
    actor = str(params.get("actor_id") or "player")
    target = params.get("target_id")
    return name, actor, (str(target) if target is not None else None), params


def _probe_executor(
    state_copy: Any,
    normalized: list[tuple[str, str, str | None, dict[str, Any]]],
    module_data: dict[str, Any] | None = None,
) -> dict[int, dict[str, Any]]:
    """Run RulesExecutor on a throw-away copy; never let it crash the verifier."""
    try:
        from app.rules.executor import RulesExecutor
    except Exception:
        return {}
    results: dict[int, dict[str, Any]] = {}
    try:
        runner = RulesExecutor()
    except Exception:
        runner = RulesExecutor  # type: ignore[assignment]
    for index, (name, actor, target, params) in enumerate(normalized):
        if not name:
            continue
        atomic_payload = {
            "op": name,
            "actor_id": params.get("actor_id") or actor or "player",
            "target_id": params.get("target_id") or target,
            "params": {
                key: value
                for key, value in params.items()
                if key not in {"op", "actor_id", "target_id"}
            },
        }
        op_obj: Any = atomic_payload
        try:
            from app.rules.models import AtomicOp

            op_obj = AtomicOp.model_validate(atomic_payload)
        except Exception:
            pass
        for call in ("kwargs", "module", "bare"):
            try:
                if call == "kwargs":
                    result = runner.execute(
                        state_copy,
                        op_obj,
                        module=module_data,
                        turn_number=index + 1,
                        seed=0,
                    )
                elif call == "module":
                    result = runner.execute(
                        state_copy, op_obj, module=module_data, seed=0
                    )
                else:
                    result = runner.execute(state_copy, op_obj)
            except TypeError:
                continue
            except Exception:
                result = None
            if result is not None:
                results[index] = _to_dict(result)
            break
    return results


def _roll_was_failed(result: dict[str, Any]) -> bool:
    data = _to_dict(result)
    roll = _to_dict(data.get("roll"))
    candidate = roll or data
    if not candidate:
        return False
    if candidate.get("fumble") is True:
        return True
    if "success" in candidate and candidate.get("success") is False:
        return True
    tier = str(candidate.get("tier") or "").lower()
    if any(token in tier for token in ("fail", "fumble", "失败", "大失败")):
        return True
    try:
        kept = candidate.get("kept", candidate.get("total"))
        target = candidate.get("target")
        if kept is not None and target is not None and int(kept) > int(target):
            return True
    except (TypeError, ValueError):
        pass
    return bool(data.get("failed_check") is True)


def _detect_grounding(
    normalized: list[tuple[str, str, str | None, dict[str, Any]]],
    results: dict[int, dict[str, Any]],
    state_data: dict[str, Any],
) -> bool:
    """True when the proposal contains a legitimate source of HP damage."""
    flags = _to_dict(state_data.get("flags"))
    for key in ("damage_grounded", "pending_trap", "active_trap", "in_hazard"):
        if flags.get(key):
            return True
    for index, (name, _actor, _target, params) in enumerate(normalized):
        if name == "cast_srd_spell":
            return True
        if name == "roll_check":
            kind = _infer_check_kind(
                str(params.get("skill_or_ability") or params.get("skill") or ""), params
            )
            if kind == "attack":
                return True
            if _roll_was_failed(results.get(index, {})):
                return True
            if params.get("success") is False or params.get("failed") is True:
                return True
            tier = str(params.get("tier") or params.get("result") or "").lower()
            if any(token in tier for token in ("fail", "fumble", "失败", "大失败")):
                return True
        reason = " ".join(
            str(params.get(key) or "")
            for key in ("reason", "cause", "source", "grounded_by", "description")
        ).lower()
        if any(word in reason for word in _TRAP_WORDS):
            return True
        if params.get("grounded") is True or params.get("hp_damage_grounded") is True:
            return True
    return False


# ---------------------------------------------------------------------------
# Shared per-op helpers
# ---------------------------------------------------------------------------
def _room_name(ctx: _DryRunContext, room_id: str | None) -> str:
    data = ctx.rooms.get(str(room_id or ""), {})
    return str(data.get("name") or room_id or "未知地点")


def _target_ids(target: str | None, params: dict[str, Any]) -> list[str]:
    found: list[str] = []
    for value in (
        target,
        params.get("target_ids"),
        params.get("targets"),
        params.get("target"),
    ):
        for item in _as_list(value):
            if item is None:
                continue
            text = str(item).strip()
            if not text:
                continue
            if text.lower() in {
                "self", "none", "", "all", "aoe", "area", "everyone", "自身",
                "自己", "全体", "范围",
            }:
                if text.lower() in {"self", "自身", "自己"}:
                    found.append("__self__")
                continue
            if text not in found:
                found.append(text)
    return found


def _check_actor_alive(
    ctx: _DryRunContext, actor: str, index: int, action: str
) -> bool:
    alive = ctx.is_alive(actor)
    if alive is False:
        ctx.report.add_error(
            "actor_not_alive",
            f"{ctx.name(actor)} 当前状态为 '{ctx.status(actor)}'，无法{action}。"
            "只有 alive 实体可以行动或说话；请改用存活角色或先处理其状态。",
            index,
        )
        return False
    return True


def _check_target_presence(
    ctx: _DryRunContext,
    index: int,
    actor: str,
    target: str,
    *,
    require_alive: bool = True,
    require_same_room: bool = True,
    label: str = "该目标",
) -> bool:
    if target == "__self__":
        return True
    if not ctx.known(target):
        return True
    primary = ctx.primary(target)
    if require_alive and primary != ctx.primary(actor) and ctx.is_alive(target) is False:
        ctx.report.add_error(
            "target_not_alive",
            f"{label} {ctx.name(target)} 当前状态为 '{ctx.status(target)}'，"
            "无法成为该行动的有效目标。",
            index,
        )
        return False
    if require_same_room and ctx.same_room(actor, target) is False:
        ctx.report.add_error(
            "target_not_present",
            f"{ctx.name(actor)} 在 {_room_name(ctx, ctx.room(actor))}，"
            f"而{label} {ctx.name(target)} 在 {_room_name(ctx, ctx.room(target))}；"
            "不能跨房间攻击或互动（禁止隔空命中）。",
            index,
        )
        return False
    return True


def _check_roll_check(
    ctx: _DryRunContext,
    index: int,
    actor: str,
    target: str | None,
    params: dict[str, Any],
) -> None:
    if not _check_actor_alive(ctx, actor, index, "进行该检定"):
        return
    raw = str(
        params.get("skill_or_ability")
        or params.get("skill")
        or params.get("skill_name")
        or params.get("weapon")
        or params.get("weapon_id")
        or ""
    )
    kind = _infer_check_kind(raw, params)
    analysis = _analyze_skill_check(ctx.ruleset, raw, kind, params)
    if not analysis["ok"]:
        ctx.report.add_error(analysis["code"], analysis["message"], index)
        return

    bonus = params.get("bonus_penalty_dice")
    if bonus is not None:
        try:
            bonus_value = int(bonus)
        except (TypeError, ValueError):
            bonus_value = 999
        if abs(bonus_value) > 2:
            ctx.report.add_error(
                "invalid_bonus_penalty",
                f"bonus_penalty_dice={bonus} 超出范围；CoC 奖励/惩罚骰只允许 -2..+2。",
                index,
            )
    advantage = params.get("advantage")
    if advantage is not None and str(advantage).lower() not in {
        "normal", "advantage", "disadvantage", "优势", "劣势", "正常",
    }:
        ctx.report.add_error(
            "invalid_advantage",
            f"advantage='{advantage}' 无效；请使用 normal/advantage/disadvantage。",
            index,
        )
    dc = params.get("dc_or_difficulty", params.get("dc"))
    if dc is not None:
        dc_str = str(dc).strip().lower()
        if dc_str not in {"regular", "hard", "extreme", "常规", "困难", "极难", ""}:
            try:
                if float(dc) < 0:
                    raise ValueError
            except (TypeError, ValueError):
                ctx.report.add_error(
                    "invalid_dc",
                    f"dc_or_difficulty='{dc}' 必须是非负数值或 CoC 难度（regular/hard/extreme）。",
                    index,
                )

    requires_melee = kind == "attack" or bool(params.get("melee")) or str(
        params.get("zone") or ""
    ).lower() in {"melee", "贴身", "近战"}
    canonical_key = _norm_key(analysis.get("canonical"))
    is_social = canonical_key in _SOCIAL_SKILLS or any(
        hint in _norm_key(raw) for hint in _SOCIAL_SKILLS if len(hint) > 1
    )
    for enemy in _target_ids(target, params):
        _check_target_presence(
            ctx,
            index,
            actor,
            enemy,
            require_alive=(
                requires_melee
                or kind == "save"
                or is_social
                or bool(params.get("require_alive"))
            ),
            require_same_room=requires_melee or kind == "save" or is_social,
            label="攻击/检定目标",
        )


def _check_modify_stat(
    ctx: _DryRunContext,
    index: int,
    actor: str,
    target: str | None,
    params: dict[str, Any],
) -> None:
    target_id = str(params.get("target_id") or target or actor)
    stat = str(params.get("stat") or "")
    try:
        delta = int(params.get("delta"))
    except (TypeError, ValueError):
        ctx.report.add_error(
            "invalid_delta", "modify_stat 需要整数 delta。", index
        )
        return
    if stat not in _ALLOWED_STATS:
        ctx.report.add_error(
            "unknown_stat",
            f"未知状态字段 '{stat}'。允许：hp/temp_hp/san/mp/luck/gold/"
            "spell_slot_1..9/class_resource。",
            index,
        )
        return
    if not ctx.known(target_id) and target_id.lower() not in {"player", "companion"}:
        ctx.report.add_error(
            "unknown_target",
            f"modify_stat 目标 '{target_id}' 不存在于当前世界状态。",
            index,
        )
        return
    primary = ctx.primary(target_id)
    if stat == "gold":
        new_gold = ctx.add_gold(primary, delta)
        if new_gold < 0:
            ctx.report.add_error(
                "negative_gold",
                f"金币变动 {delta} 会使 {ctx.name(primary)} 的金币变为 {new_gold}，"
                "禁止负金币。",
                index,
            )
    elif stat == "hp" and delta < 0 and ctx.entity(primary).get("kind") == "player":
        ctx.pending_damage.append((index, ctx.name(primary), f"HP -{abs(delta)}"))


def _check_cast(
    ctx: _DryRunContext,
    index: int,
    actor: str,
    target: str | None,
    params: dict[str, Any],
) -> None:
    if not _check_actor_alive(ctx, actor, index, "施法"):
        return
    spell_ref = str(
        params.get("spell_id")
        or params.get("spell")
        or params.get("spell_name")
        or ""
    ).strip()
    if not spell_ref:
        ctx.report.add_error(
            "missing_spell", "cast_srd_spell 需要 spell_id。", index
        )
        return
    spell = _get_spell(ctx.ruleset, spell_ref)
    errors_before = len(ctx.report.errors)
    primary = ctx.primary(actor)
    known = ctx.known_spells.get(primary, set())
    spell_keys = {_norm_key(spell_ref)}
    if spell:
        for key in ("id", "name", "name_zh"):
            if spell.get(key):
                spell_keys.add(_norm_key(spell[key]))

    if ctx.ruleset == "dnd5e":
        if not spell:
            ctx.report.add_error(
                "unknown_spell",
                f"法术 '{spell_ref}' 不在 SRD 法术目录中。请使用真实 spell_id"
                "（如 fireball / magic_missile / cure_wounds）。",
                index,
            )
            return
        try:
            spell_level = int(spell.get("level") or 0)
        except (TypeError, ValueError):
            spell_level = 0
        try:
            slot_level = int(
                params.get("slot_level")
                if params.get("slot_level") is not None
                else max(spell_level, 1 if spell_level > 0 else 0)
            )
        except (TypeError, ValueError):
            slot_level = -1
        is_ritual = bool(params.get("ritual")) and bool(spell.get("ritual"))
        if spell_level > 0 and not is_ritual:
            if slot_level < spell_level:
                ctx.report.add_error(
                    "slot_too_low",
                    f"{spell.get('name') or spell_ref} 是 {spell_level} 环法术，"
                    f"slot_level={slot_level} 不足。",
                    index,
                )
            elif ctx.slot_count(primary, slot_level) <= 0:
                ctx.report.add_error(
                    "insufficient_spell_slot",
                    f"{ctx.name(primary)} 没有剩余 {slot_level} 环法术位。",
                    index,
                )
        spell_classes = {
            _norm_key(value)
            for value in _as_list(spell.get("classes"))
            if value
        }
        class_names = ctx.class_names.get(primary, set())
        if known:
            if not (spell_keys & known):
                ctx.report.add_error(
                    "spell_not_known",
                    f"{ctx.name(primary)} 的已知法术列表中没有 '{spell_ref}'。",
                    index,
                )
        elif spell_classes and class_names and not (spell_classes & class_names):
            ctx.report.add_error(
                "class_cannot_cast",
                f"{ctx.name(primary)} 的职业无法施放 '{spell_ref}'"
                f"（可用职业：{', '.join(sorted(str(c) for c in _as_list(spell.get('classes'))))}）。",
                index,
            )
        class_data: dict[str, Any] = {}
        for class_name in class_names:
            class_data = _class_index("dnd5e").get(class_name, {})
            if class_data:
                break
        class_ability = None
        for key in ("spellcasting_ability", "spellcasting_attr", "casting_ability"):
            if class_data.get(key):
                class_ability = _canonical_ability("dnd5e", class_data[key])
                break
        declared_ability = params.get("ability") or params.get("casting_ability")
        if declared_ability and class_ability:
            declared = _canonical_ability("dnd5e", declared_ability)
            if declared and declared != class_ability:
                ctx.report.add_error(
                    "ability_mismatch",
                    f"该职业的施法属性为 {class_ability}，不能使用 {declared} 施法。",
                    index,
                )
    else:
        if not spell and not (spell_keys & known):
            ctx.report.add_error(
                "unknown_spell",
                f"CoC 法术 '{spell_ref}' 未知，且不在已知法术列表中。",
                index,
            )
            return

    for enemy in _target_ids(target, params):
        _check_target_presence(
            ctx,
            index,
            actor,
            enemy,
            require_alive=True,
            require_same_room=True,
            label="法术目标",
        )

    if (
        ctx.ruleset == "dnd5e"
        and spell
        and int(spell.get("level") or 0) > 0
        and not (bool(params.get("ritual")) and bool(spell.get("ritual")))
        and len(ctx.report.errors) == errors_before
    ):
        ctx.consume_slot(primary, slot_level)


def _loose_item_match(wanted: str, candidate: str) -> bool:
    if not wanted or not candidate:
        return False
    if wanted == candidate:
        return True
    short, long = sorted((wanted, candidate), key=len)
    return bool(
        long.startswith(short)
        and long[len(short):].isdigit()
    )


def _shop_price(
    ctx: _DryRunContext, seller: str | None, item_id: str
) -> tuple[float | None, dict[str, Any] | None]:
    seller_id = str(seller or "")
    items = ctx.npc_shop_items(seller_id)
    if not items:
        items = [_to_dict(item) for item in _as_list(_seller_items(ctx.module, seller_id))]
    wanted = _norm_key(item_id)

    def unit_price(item: dict[str, Any]) -> float:
        try:
            bundle_quantity = max(1, int(item.get("quantity") or 1))
        except (TypeError, ValueError):
            bundle_quantity = 1
        try:
            bundle_price = max(0.0, float(item.get("price_gold") or 0))
        except (TypeError, ValueError):
            bundle_price = 0.0
        return bundle_price / bundle_quantity

    for item in items:
        aliases = {
            _norm_key(item.get("item_id")),
            _norm_key(item.get("id")),
            _norm_key(item.get("name")),
            _norm_key(item.get("item_name")),
            _norm_key(item.get("name_zh")),
        }
        if wanted in aliases:
            return unit_price(item), item
    for item in items:
        aliases = [
            alias
            for alias in (
                item.get("item_id"),
                item.get("id"),
                item.get("name"),
                item.get("item_name"),
                item.get("name_zh"),
            )
            if alias
        ]
        if any(_item_token_match(item_id, alias) for alias in aliases):
            return unit_price(item), item
    return None, None


def _check_purchase(
    ctx: _DryRunContext,
    index: int,
    actor: str,
    target: str | None,
    params: dict[str, Any],
) -> None:
    buyer = str(params.get("buyer_id") or actor)
    seller = str(params.get("seller_id") or target or "")
    if not seller:
        ctx.report.add_error(
            "missing_seller",
            "purchase_item 必须指定 seller_id：交易需要一个在场的卖家。",
            index,
        )
        return
    if not _check_actor_alive(ctx, buyer, index, "购买物品"):
        return
    seller_known = ctx.known(seller)
    module_npc = ctx.module_npc(seller)
    if seller_known:
        if ctx.is_alive(seller) is False:
            ctx.report.add_error(
                "seller_not_alive",
                f"卖家 {ctx.name(seller)} 已无法交易（状态：{ctx.status(seller)}）。",
                index,
            )
            return
        if ctx.same_room(buyer, seller) is False:
            ctx.report.add_error(
                "seller_not_present",
                f"买家 {ctx.name(buyer)} 与卖家 {ctx.name(seller)} 不在同一房间，"
                "无法完成交易。",
                index,
            )
            return
    elif not module_npc:
        ctx.report.add_error(
            "unknown_seller",
            f"卖家 '{seller}' 不存在；交易必须由在场 NPC 完成。",
            index,
        )
        return

    item_ref = str(
        params.get("item_id") or params.get("item_name") or params.get("item") or ""
    )
    if not item_ref:
        ctx.report.add_error(
            "missing_item", "purchase_item 需要 item_id。", index
        )
        return
    try:
        quantity = int(params.get("quantity") or 1)
    except (TypeError, ValueError):
        quantity = 0
    if quantity <= 0:
        ctx.report.add_error(
            "invalid_quantity", "购买数量必须大于 0。", index
        )
        return
    catalog_unit, shop_item = _shop_price(ctx, seller, item_ref)
    if (
        catalog_unit is None
        and module_npc
        and (bool(module_npc.get("is_shopkeeper")) or bool(module_npc.get("shop_items")))
    ):
        ctx.report.add_error(
            "item_not_sold",
            f"{ctx.name(seller)} 的货架上没有 '{item_ref}'。",
            index,
        )
        return
    catalog_total = catalog_unit * quantity if catalog_unit is not None else None
    price_raw = params.get("price_gold", params.get("price"))
    op_total: float | None = None
    if price_raw is not None:
        try:
            op_unit = float(price_raw)
        except (TypeError, ValueError):
            op_unit = -1.0
        if not math.isfinite(op_unit) or op_unit < 0:
            ctx.report.add_error(
                "invalid_price", "价格不能为负数。", index
            )
            return
        op_total = op_unit * quantity if bool(params.get("unit_price", False)) else op_unit
    negotiated = bool(params.get("negotiated")) or bool(
        params.get("gm_approved_discount")
    )
    if op_total is None and catalog_total is None:
        price = 0.0
    elif op_total is None:
        price = float(catalog_total or 0)
    elif catalog_total is None:
        price = op_total
    elif negotiated and op_total >= 0:
        # GM explicitly approved an in-story bargain/discount (NPC attitude,
        # persuasion check, haggling). Trust the GM-adjudicated price; the
        # balance check below still refuses any purchase the buyer cannot pay.
        price = op_total
    else:
        # Refuse both free-item tampering and prices above what the buyer can
        # pay under either the proposal or the shop catalog.
        price = max(op_total, float(catalog_total))
    if not math.isfinite(price) or price < 0:
        ctx.report.add_error(
            "invalid_price", "价格不能为负数。", index
        )
        return
    if ctx.gold_of(buyer) < price:
        ctx.report.add_error(
            "insufficient_gold",
            f"{ctx.name(buyer)} 只有 {ctx.gold_of(buyer)} 金币，"
            f"买不起总价 {price:g} 金币的 '{item_ref}'。",
            index,
        )
        return
    ctx.add_gold(buyer, -int(price))
    item_record = shop_item or {
        "item_id": item_ref,
        "name": params.get("item_name") or item_ref,
        "consumable": bool(params.get("consumable", False)),
        "effects": _to_dict(params.get("effects")),
    }
    ctx.add_item(buyer, item_record, quantity)
    ctx.record_purchase(
        item_record=item_record,
        item_ref=item_ref,
        seller=seller,
        buyer=buyer,
        quantity=quantity,
        price=price,
    )


def _collect_locked_door_key_aliases(ctx: _DryRunContext) -> list[str]:
    """Collect locked-door key ids/names for anti-key-spoofing."""
    key_ids: list[str] = []

    def add_token(bucket: list[str], value: Any) -> None:
        if value is None:
            return
        text = str(value).strip()
        if not text:
            return
        if all(_norm_key(text) != _norm_key(existing) for existing in bucket):
            bucket.append(text)

    scanned_rooms: set[str] = set()
    for room_id in list(ctx.rooms.keys()) + list(ctx.module_room_ids) + list(ctx.dynamic_rooms.keys()):
        if room_id in scanned_rooms:
            continue
        scanned_rooms.add(room_id)
        for spec in ctx._iter_room_exits(room_id):
            if not bool(spec.get("locked")):
                continue
            for field in (
                "lock_key_item_id", "key_item_id", "key",
                "lock_key_name", "key_name",
            ):
                if spec.get(field):
                    add_token(key_ids, spec.get(field))
    for room in _as_list(ctx.module.get("rooms")):
        room_data = _to_dict(room)
        for raw in _as_list(room_data.get("exits")):
            spec = _normalize_room_exit(raw)
            if not bool(spec.get("locked")):
                continue
            for field in (
                "lock_key_item_id", "key_item_id", "key",
                "lock_key_name", "key_name",
            ):
                if spec.get(field):
                    add_token(key_ids, spec.get(field))

    aliases = list(key_ids)

    def expand_item(item_id: Any, name: Any) -> None:
        if not key_ids:
            return
        id_text = str(item_id or "").strip()
        name_text = str(name or "").strip()
        if not id_text and not name_text:
            return
        matched = any(
            _item_token_match(item_id or name, key)
            or _item_token_match(name or item_id, key)
            or _item_token_match(key, item_id or name)
            or _item_token_match(key, name or item_id)
            for key in key_ids
        )
        if matched:
            if id_text:
                add_token(aliases, id_text)
            if name_text:
                add_token(aliases, name_text)

    def scan_objects(objects: Any) -> None:
        for raw_obj in _as_list(objects):
            data = _to_dict(raw_obj)
            oid = data.get("object_id")
            for grant_field in ("yields_item", "grants_item"):
                yields = data.get(grant_field)
                if isinstance(yields, dict):
                    expand_item(
                        yields.get("item_id") or yields.get("id"),
                        yields.get("name") or yields.get("item_name"),
                    )
                elif isinstance(yields, str):
                    expand_item(yields, None)
            for item_field in ("item", "reward_item"):
                value = data.get(item_field)
                if isinstance(value, dict):
                    expand_item(value.get("item_id") or value.get("id"), value.get("name"))
            if oid and any(
                _item_token_match(oid, key) or _item_token_match(key, oid)
                for key in key_ids
            ):
                add_token(aliases, oid)
                if data.get("name"):
                    add_token(aliases, data.get("name"))

    for room in _as_list(ctx.module.get("rooms")):
        scan_objects(_to_dict(room).get("objects"))
    for bucket in ctx.room_objects.values():
        scan_objects(list(bucket.values()))
    for collection in (ctx.module.get("items"), ctx.module.get("starting_inventory")):
        for entry in _as_list(collection):
            data = _to_dict(entry) if not isinstance(entry, str) else {"item_id": entry}
            expand_item(data.get("item_id") or data.get("id"), data.get("name"))
    for npc in _as_list(ctx.module.get("npcs")):
        npc_data = _to_dict(npc)
        for shop_item in _as_list(npc_data.get("shop_items")):
            item = _to_dict(shop_item)
            expand_item(item.get("item_id") or item.get("id"), item.get("name"))
    return aliases


def _check_grant_item(
    ctx: _DryRunContext,
    index: int,
    actor: str,
    target: str | None,
    params: dict[str, Any],
) -> None:
    raw_item = params.get("item")
    item_dict = _to_dict(raw_item) if isinstance(raw_item, dict) else {}
    item_id_raw = str(
        params.get("item_id")
        or item_dict.get("item_id")
        or item_dict.get("id")
        or ""
    ).strip()
    item_name_raw = str(
        params.get("item_name")
        or params.get("name")
        or item_dict.get("item_name")
        or item_dict.get("name")
        or ""
    ).strip()
    item_ref = (
        item_id_raw
        or item_name_raw
        or (raw_item.strip() if isinstance(raw_item, str) else "")
    )
    if not item_ref:
        ctx.report.add_error(
            "missing_item", "grant_item 需要非空的 item_id/name/item_name。", index
        )
        return
    try:
        quantity = int(params.get("quantity") or 1)
    except (TypeError, ValueError):
        quantity = 0
    if quantity <= 0:
        ctx.report.add_error(
            "invalid_quantity", "发放数量必须大于 0。", index
        )
        return
    to_raw = str(
        params.get("to_id")
        or params.get("recipient_id")
        or params.get("target_id")
        or target
        or actor
        or "player"
    ).strip()
    if not to_raw:
        to_raw = actor or "player"
    if ctx.known(to_raw) and ctx.is_alive(to_raw) is False:
        ctx.report.add_error(
            "target_not_alive",
            f"{ctx.name(to_raw)} 状态为 '{ctx.status(to_raw)}'，无法接收物品。",
            index,
        )
        return
    recipient = ctx.primary(to_raw) if ctx.known(to_raw) else to_raw
    consume_ref = str(
        params.get("consume_item_id")
        or params.get("replace_item_id")
        or params.get("consume_item_name")
        or params.get("replace_item_name")
        or ""
    ).strip()
    if not consume_ref:
        for key in ("consume_item", "replace_item"):
            value = params.get(key)
            if isinstance(value, dict):
                data = _to_dict(value)
                consume_ref = str(
                    data.get("item_id") or data.get("id") or data.get("name") or ""
                ).strip()
            elif value is not None and str(value).strip():
                consume_ref = str(value).strip()
            if consume_ref:
                break
    if consume_ref and not ctx.has_item(actor, consume_ref):
        ctx.report.add_error(
            "item_not_owned",
            f"{ctx.name(actor)} 背包里没有用于替换/消耗的 '{consume_ref}'，"
            "不能凭空转化物品。",
            index,
        )
        return

    item_id_final = item_id_raw or item_name_raw or item_ref
    name_final = item_name_raw or item_id_raw or item_ref
    item_tokens = _item_tokens_from_mapping(params)
    if item_dict:
        for token in _item_tokens_from_mapping(item_dict):
            if all(_norm_key(token) != _norm_key(existing) for existing in item_tokens):
                item_tokens.append(token)
    for token in (item_ref, item_id_final, name_final):
        if token and all(_norm_key(token) != _norm_key(existing) for existing in item_tokens):
            item_tokens.append(token)

    key_aliases = _collect_locked_door_key_aliases(ctx)
    matched_keys = [
        alias
        for alias in key_aliases
        if any(_item_token_match(token, alias) for token in item_tokens)
    ]
    if matched_keys:
        held_tokens = set(item_tokens) | set(matched_keys)
        if not any(ctx.has_item(actor, token) for token in held_tokens):
            ctx.report.add_error(
                "key_spoofing",
                "禁止通过 grant_item 伪造尚未获得的模组/动态上锁门钥匙"
                f"（匹配：{', '.join(sorted(set(matched_keys))[:3])}）。"
                "必须先在场景、事件或交易中合法取得该钥匙。",
                index,
            )
            return

    if ctx.unpaid_guard(index, item_tokens, recipient, actor):
        return

    consumable = (
        bool(params.get("consumable"))
        if "consumable" in params
        else bool(item_dict.get("consumable", False))
    )
    effects = _to_dict(params.get("effects")) if params.get("effects") is not None else _to_dict(item_dict.get("effects"))
    if consume_ref:
        ctx.consume_item(actor, consume_ref, 1)
    ctx.add_item(
        recipient,
        {
            "item_id": item_id_final,
            "name": name_final,
            "consumable": consumable,
            "effects": effects,
        },
        quantity,
    )


def _check_register_npc(
    ctx: _DryRunContext,
    index: int,
    actor: str,
    target: str | None,
    params: dict[str, Any],
) -> None:
    # ``_normalize_op`` folds the top-level acting ``actor_id`` (usually
    # "player") and ``target_id`` into ``params``.  Never confuse those with
    # the identity of the NPC being registered.
    player_aliases = {
        "player", "pc", "主角", "调查员", "companion", "ally",
        "队友", "同伴", "伙伴",
    }
    acting_primary_ids = {ctx.primary("player")}
    if ctx.known("companion"):
        acting_primary_ids.add(ctx.primary("companion"))

    def _is_acting_ref(ref: Any) -> bool:
        text = str(ref or "").strip()
        if not text:
            return False
        if text.lower() in player_aliases:
            return True
        primary_ref = ctx.primary(text) if ctx.known(text) else text
        if primary_ref in acting_primary_ids:
            return True
        if ctx.known(text) and str(ctx.entity(primary_ref).get("kind") or "") in {
            "player",
            "companion",
        }:
            return True
        return False

    explicit_npc_id = str(
        params.get("npc_id") or params.get("npc_key") or params.get("id") or ""
    ).strip()
    name = str(params.get("name") or params.get("npc_name") or "").strip()
    if not explicit_npc_id:
        actor_candidate = str(params.get("actor_id") or actor or "").strip()
        if actor_candidate and not _is_acting_ref(actor_candidate):
            explicit_npc_id = actor_candidate
        elif name:
            explicit_npc_id = name
    npc_id = explicit_npc_id
    if not npc_id and not name:
        ctx.report.add_error(
            "missing_npc", "register_npc 需要 npc_id 或 name。", index
        )
        return
    if not npc_id:
        npc_id = name
    explicit_room = str(
        params.get("room_id")
        or params.get("room")
        or params.get("location_id")
        or params.get("location")
        or ""
    ).strip()
    actor_room = ctx.room(actor) if ctx.known(actor) else None
    default_room = str(
        actor_room
        or ctx.room("player")
        or ctx.state.get("current_room_id")
        or ctx.module.get("start_room")
        or ""
    ).strip()
    candidate_refs: list[str] = []
    extra_candidates: list[Any] = [target]
    raw_actor_ref = params.get("actor_id")
    if raw_actor_ref is not None and not _is_acting_ref(raw_actor_ref):
        extra_candidates.append(raw_actor_ref)
    for value in (npc_id, name, *extra_candidates):
        text = str(value or "").strip()
        if not text:
            continue
        if value is not npc_id and value is not name and _is_acting_ref(value):
            continue
        if text not in candidate_refs:
            candidate_refs.append(text)

    existing_primary: str | None = None
    for ref in candidate_refs:
        if ctx.known(ref):
            existing_primary = ctx.primary(ref)
            break
    raw_dead_hit: dict[str, Any] | None = None
    for ref in candidate_refs:
        raw_candidate = ctx._raw_npc_by_id([ref])
        if raw_candidate and str(raw_candidate.get("status") or "").strip().lower() == "dead":
            raw_dead_hit = raw_candidate
            break
    if raw_dead_hit is None:
        for ref in candidate_refs:
            for key in (ctx.primary(ref), ref):
                raw_candidate = ctx.npcs.get(key)
                if (
                    isinstance(raw_candidate, dict)
                    and str(raw_candidate.get("status") or "").strip().lower() == "dead"
                ):
                    raw_dead_hit = raw_candidate
                    break
            if raw_dead_hit is not None:
                break

    if existing_primary is not None:
        existing_entity = ctx.entity(existing_primary)
        existing_kind = str(existing_entity.get("kind") or "")
        if existing_kind in {"player", "companion"}:
            ctx.report.add_error(
                "id_conflict",
                f"register_npc 的 id/name 与现有 {existing_kind} "
                f"'{existing_primary}' 冲突，不能覆盖玩家/同伴实体。",
                index,
            )
            return
        existing_raw = (
            ctx.npcs.get(existing_primary)
            if isinstance(ctx.npcs.get(existing_primary), dict)
            else {}
        )
        existing_status = str(
            existing_entity.get("status") or existing_raw.get("status") or ""
        ).strip().lower()
        raw_status = str(existing_raw.get("status") or "").strip().lower()
        if (
            existing_status == "dead"
            or raw_status == "dead"
            or raw_dead_hit is not None
        ):
            ctx.report.add_error(
                "dead_npc_resurrection",
                f"{ctx.name(existing_primary)} 已死亡，禁止通过 register_npc "
                "重新注册或复活死者。",
                index,
            )
            return
        if existing_kind not in {"npc", ""}:
            ctx.report.add_error(
                "id_conflict",
                f"register_npc 的 id/name 与现有实体 '{existing_primary}' 冲突。",
                index,
            )
            return
        primary = existing_primary
    else:
        if raw_dead_hit is not None:
            ctx.report.add_error(
                "dead_npc_resurrection",
                f"NPC '{raw_dead_hit.get('npc_id') or raw_dead_hit.get('actor_id') or npc_id}' "
                "已死亡，禁止重新注册或复活死者。",
                index,
            )
            return
        primary = npc_id

    existing_entity_data = ctx.entity(primary) if ctx.known(primary) else {}
    existing_raw = (
        ctx.npcs.get(primary) if isinstance(ctx.npcs.get(primary), dict) else {}
    )
    if not name:
        name = str(
            existing_entity_data.get("name")
            or existing_raw.get("name")
            or primary
        ).strip()
    if explicit_room:
        room_id = explicit_room
    elif existing_entity_data or existing_raw:
        room_id = str(
            existing_entity_data.get("room")
            or existing_raw.get("room_id")
            or existing_raw.get("room")
            or default_room
        ).strip()
    else:
        room_id = default_room

    explicit_status = params.get("status")
    if explicit_status is not None and str(explicit_status).strip():
        status = str(explicit_status).strip().lower()
    else:
        status = str(
            ctx.entity(primary).get("status")
            or (
                ctx.npcs.get(primary, {}).get("status")
                if isinstance(ctx.npcs.get(primary), dict)
                else ""
            )
            or "alive"
        ).strip().lower()
    if status not in _VALID_STATUSES:
        ctx.report.add_error(
            "invalid_status",
            f"状态 '{status}' 无效；允许：alive/unconscious/dead/fled/incapacitated。",
            index,
        )
        return

    alias_candidates: list[str] = []
    for value in (
        npc_id,
        name,
        target,
        *(_as_list(params.get("aliases"))),
        *(_as_list(existing_raw.get("aliases"))),
    ):
        text = str(value or "").strip()
        if value is not npc_id and value is not name and _is_acting_ref(value):
            continue
        if text and not _is_acting_ref(text) and text not in alias_candidates:
            alias_candidates.append(text)
    existing_actor_id = str(existing_raw.get("actor_id") or "").strip()
    actor_id_value = str(
        params.get("npc_actor_id")
        or (
            existing_actor_id
            if existing_actor_id and not _is_acting_ref(existing_actor_id)
            else ""
        )
        or npc_id
    )
    if "shop_items" in params:
        shop_items_raw = params.get("shop_items")
    else:
        shop_items_raw = existing_raw.get("shop_items") or existing_entity_data.get("shop_items")
    shop_items = [_to_dict(item) for item in _as_list(shop_items_raw) if item]
    try:
        max_hp = int(
            params.get("max_hp")
            if params.get("max_hp") is not None
            else (existing_entity_data.get("max_hp") or existing_raw.get("max_hp") or 0)
        )
    except (TypeError, ValueError):
        max_hp = 0
    entity = dict(existing_entity_data)
    entity.update(
        {
            "kind": "npc",
            "name": name or str(existing_entity_data.get("name") or primary),
            "room": room_id,
            "status": status,
            "max_hp": max_hp,
            "max_san": 0,
            "is_dynamic": True,
            "shop_items": shop_items,
        }
    )
    raw_npc = dict(existing_raw)
    raw_npc.update(
        {
            "npc_id": primary,
            "actor_id": actor_id_value,
            "name": entity["name"],
            "role": str(params.get("role") or existing_raw.get("role") or ""),
            "description": str(
                params.get("description") or existing_raw.get("description") or ""
            ),
            "room_id": room_id,
            "status": status,
            "is_dynamic": True,
            "shop_items": shop_items,
        }
    )
    if params.get("is_shopkeeper") is not None:
        raw_npc["is_shopkeeper"] = bool(params.get("is_shopkeeper"))
    elif shop_items:
        raw_npc.setdefault("is_shopkeeper", True)
    if alias_candidates:
        raw_npc["aliases"] = alias_candidates
    ctx.npcs[primary] = raw_npc
    ctx._register(primary, entity, alias_candidates)
    if "inventory" in params:
        ctx.inventories[primary] = _parse_inventory(params.get("inventory"))
    elif primary not in ctx.inventories:
        flags = _to_dict(ctx.state.get("flags"))
        store = _to_dict(flags.get("npc_inventories"))
        inventory_raw: Any = []
        for candidate in (primary, npc_id, name, actor_id_value):
            if candidate and candidate in store:
                inventory_raw = store[candidate]
                break
        ctx.inventories[primary] = _parse_inventory(inventory_raw)
    if "gold" in params:
        try:
            ctx.gold[primary] = int(params.get("gold") or 0)
        except (TypeError, ValueError):
            ctx.gold[primary] = 0
    else:
        ctx.gold.setdefault(primary, int(existing_entity_data.get("gold") or 0))


def _check_add_memory(
    ctx: _DryRunContext,
    index: int,
    actor: str,
    target: str | None,
    params: dict[str, Any],
) -> None:
    content: Any = None
    for key in ("content", "note", "text", "memory"):
        value = params.get(key)
        if isinstance(value, dict):
            value_data = _to_dict(value)
            value = (
                value_data.get("content")
                or value_data.get("text")
                or value_data.get("note")
            )
        if value is not None and str(value).strip():
            content = value
            break
    if content is None or not str(content).strip():
        ctx.report.add_error(
            "missing_content",
            "add_memory 需要非空的 content/note/text。",
            index,
        )
        return
    raw_tags = params.get("tags")
    parts: list[Any]
    if isinstance(raw_tags, str):
        parts = re.split(r"[,，;；\s]+", raw_tags)
    elif isinstance(raw_tags, dict):
        parts = [key for key, value in raw_tags.items() if value]
    else:
        parts = _as_list(raw_tags)
    _normalized_tags: list[str] = []
    for part in parts:
        text = str(part or "").strip().lstrip("#")
        if text and text not in _normalized_tags:
            _normalized_tags.append(text)


def _check_use_item(
    ctx: _DryRunContext,
    index: int,
    actor: str,
    target: str | None,
    params: dict[str, Any],
) -> None:
    if not _check_actor_alive(ctx, actor, index, "使用物品"):
        return
    item_ref = str(
        params.get("item_id") or params.get("item_name") or params.get("item") or ""
    )
    if not item_ref:
        ctx.report.add_error(
            "missing_item", "use_item 需要 item_id。", index
        )
        return
    try:
        quantity = int(params.get("quantity") or 1)
    except (TypeError, ValueError):
        quantity = 0
    if quantity <= 0:
        ctx.report.add_error(
            "invalid_quantity", "使用数量必须大于 0。", index
        )
        return
    record = ctx._item(actor, item_ref)
    if record is None:
        ctx.report.add_error(
            "item_not_owned",
            f"{ctx.name(actor)} 的背包里没有 '{item_ref}'。",
            index,
        )
        return
    if int(record.get("quantity") or 0) < quantity:
        ctx.report.add_error(
            "insufficient_item_quantity",
            f"'{item_ref}' 数量不足（持有 {record.get('quantity')}，需要 {quantity}）。",
            index,
        )
        return
    for target_id in _target_ids(target, params):
        _check_target_presence(
            ctx,
            index,
            actor,
            target_id,
            require_alive=True,
            require_same_room=True,
            label="物品目标",
        )
    if len(ctx.report.errors) and ctx.report.errors[-1].get("op_index") == index:
        return
    should_consume = bool(record.get("consumable")) or bool(params.get("consume"))
    if should_consume:
        ctx.consume_item(actor, item_ref, quantity)


def _check_transfer(
    ctx: _DryRunContext,
    index: int,
    actor: str,
    target: str | None,
    params: dict[str, Any],
) -> None:
    from_id = str(params.get("from_id") or actor)
    to_id = str(params.get("to_id") or target or "")
    item_ref = str(
        params.get("item_id")
        or params.get("item_name")
        or params.get("name")
        or params.get("item")
        or ""
    )
    if not item_ref or not to_id:
        ctx.report.add_error(
            "missing_fields",
            "transfer_item 需要 item_id 与 to_id（可附带 from_id）。",
            index,
        )
        return
    try:
        quantity = int(params.get("quantity") or 1)
    except (TypeError, ValueError):
        quantity = 0
    if quantity <= 0:
        ctx.report.add_error(
            "invalid_quantity", "转移数量必须大于 0。", index
        )
        return
    object_ids = {
        _norm_key(_to_dict(obj).get("object_id"))
        for room in ctx.rooms.values()
        for obj in _as_list(room.get("objects"))
    }
    world_tokens = {
        "world", "room", "ground", "location", "floor", "loot", "scene", "area",
        "环境", "地面", "地上", "地板", "场景",
    }
    from_known = ctx.known(from_id)
    record: dict[str, Any] | None = None
    if from_known:
        if not _check_actor_alive(ctx, from_id, index, "转移物品"):
            return
        if (
            ctx.known(actor)
            and ctx.primary(actor) != ctx.primary(from_id)
            and ctx.same_room(actor, from_id) is False
        ):
            ctx.report.add_error(
                "target_not_present",
                f"{ctx.name(actor)} 与物品来源 {ctx.name(from_id)} 不在同一房间，"
                "不能远程转移物品。",
                index,
            )
            return
        record = ctx._item(from_id, item_ref)
        if record is None or int(record.get("quantity") or 0) < quantity:
            ctx.report.add_error(
                "item_not_owned",
                f"{ctx.name(from_id)} 没有足够的 '{item_ref}' 可转移"
                f"（需要 {quantity}）。",
                index,
            )
            return
    else:
        source_key = _norm_key(from_id)
        room_keys = {_norm_key(room) for room in ctx.rooms}
        room_keys.update(
            _norm_key(room.get("name"))
            for room in ctx.rooms.values()
            if isinstance(room, dict) and room.get("name")
        )
        if (
            source_key not in world_tokens
            and source_key not in room_keys
            and source_key not in object_ids
        ):
            ctx.report.add_error(
                "unknown_item_source",
                f"物品来源 '{from_id}' 既不是已知角色、房间、场景物件，也不是世界地面。",
                index,
            )
            return
    if ctx.known(to_id):
        if ctx.is_alive(to_id) is False and to_id != from_id:
            ctx.report.add_error(
                "target_not_alive",
                f"{ctx.name(to_id)} 状态为 '{ctx.status(to_id)}'，无法接收物品。",
                index,
            )
            return
        from_room_mismatch = from_known and ctx.same_room(from_id, to_id) is False
        recipient_remote = (
            not from_known
            and ctx.known(actor)
            and ctx.primary(actor) != ctx.primary(to_id)
            and ctx.same_room(actor, to_id) is False
        )
        if from_room_mismatch or recipient_remote:
            origin_label = (
                f"{ctx.name(from_id)} 与 {ctx.name(to_id)}"
                if from_known
                else f"{ctx.name(actor)} 与 {ctx.name(to_id)}"
            )
            ctx.report.add_error(
                "target_not_present",
                f"{origin_label} 不在同一房间，不能隔空转移物品。",
                index,
            )
            return
    if not from_known:
        item_tokens = _item_tokens_from_mapping(params)
        if item_ref and all(_norm_key(item_ref) != _norm_key(tok) for tok in item_tokens):
            item_tokens.insert(0, item_ref)
        if ctx.unpaid_guard(index, item_tokens, to_id, actor):
            return
    if from_known:
        ctx.consume_item(from_id, item_ref, quantity)
    ctx.add_item(
        to_id,
        record
        or {
            "item_id": item_ref,
            "name": params.get("item_name") or params.get("name") or item_ref,
            "consumable": bool(params.get("consumable", False)),
        },
        quantity,
    )


def _public_rooms(ctx: _DryRunContext) -> set[str]:
    if ctx._public_rooms_cache is None:
        module_rooms = {
            rid: ctx.rooms[rid]
            for rid in ctx.module_room_ids
            if isinstance(ctx.rooms.get(rid), dict)
        }
        ctx._public_rooms_cache = public_module_room_ids(module_rooms)
    return ctx._public_rooms_cache


def _check_move(
    ctx: _DryRunContext,
    index: int,
    actor: str,
    target: str | None,
    params: dict[str, Any],
) -> None:
    entity_id = str(params.get("entity_id") or actor)
    raw_to = str(
        params.get("to_room_id")
        or params.get("room_id")
        or params.get("to")
        or params.get("to_room_name")
        or params.get("room_name")
        or ""
    ).strip()
    if not raw_to and target:
        candidate_target = str(target).strip()
        if candidate_target and candidate_target != entity_id:
            raw_to = candidate_target
    if not entity_id:
        ctx.report.add_error(
            "missing_entity", "move_entity 需要 entity_id。", index
        )
        return
    if not raw_to:
        ctx.report.add_error(
            "missing_destination", "move_entity 需要 to_room_id。", index
        )
        return
    to_room = ctx.canonical_room_id(raw_to)
    if not to_room:
        ctx.report.add_error(
            "missing_destination", "move_entity 需要 to_room_id。", index
        )
        return
    if not ctx.known(entity_id):
        ctx.report.add_error(
            "unknown_entity", f"移动实体 '{entity_id}' 不存在。", index
        )
        return
    if ctx.is_alive(entity_id) is False:
        ctx.report.add_error(
            "actor_not_alive",
            f"{ctx.name(entity_id)} 状态为 '{ctx.status(entity_id)}'，无法移动。",
            index,
        )
        return
    if (
        ctx.known(actor)
        and ctx.primary(actor) != ctx.primary(entity_id)
        and ctx.same_room(actor, entity_id) is False
    ):
        ctx.report.add_error(
            "remote_move",
            f"{ctx.name(actor)} 无法远程移动另一房间中的 {ctx.name(entity_id)}。",
            index,
        )
        return
    from_room = ctx.room(entity_id)
    if not from_room:
        entity_kind = ctx.entity(entity_id).get("kind")
        if entity_kind == "player" or ctx.primary(entity_id) in {"player", ctx.primary("player")}:
            from_room = str(
                ctx.state.get("current_room_id")
                or ctx.module.get("start_room")
                or ""
            )
    if not from_room:
        ctx.report.add_error(
            "unknown_position", f"{ctx.name(entity_id)} 当前没有有效位置。", index
        )
        return
    from_room = ctx.canonical_room_id(from_room)
    if from_room == to_room:
        return

    dest_is_module = to_room in ctx.module_room_ids
    dest_is_dynamic = (
        not dest_is_module
        and (to_room in ctx.dynamic_rooms or to_room in ctx.rooms)
    )
    dest_is_external_new = not dest_is_module and not dest_is_dynamic
    current_is_module = from_room in ctx.module_room_ids
    current_trapped = (
        ctx.room_is_trapped(from_room, entity_id, actor)
        if current_is_module
        else False
    )

    # (a) An explicit exit between the two rooms: locked unless opened by
    # unlock_door state or a held key; otherwise it is a valid connection.
    exit_spec = ctx.exit_between(from_room, to_room)
    if exit_spec is not None:
        if bool(exit_spec.get("locked")) and not ctx.is_exit_open(
            entity_id, actor, from_room, to_room, exit_spec
        ):
            key_hint = (
                exit_spec.get("lock_key_item_id")
                or exit_spec.get("key_item_id")
                or exit_spec.get("key")
            )
            dc_hint = exit_spec.get("lock_dc")
            detail = []
            if key_hint:
                detail.append(f"钥匙 {key_hint}")
            if dc_hint is not None:
                detail.append(f"撬锁/破门 DC {dc_hint}")
            suffix = f"（需要 {' 或 '.join(detail)}）" if detail else ""
            ctx.report.add_error(
                "door_locked",
                f"{_room_name(ctx, from_room)} 通往 {_room_name(ctx, to_room)} "
                f"的门当前上锁{suffix}；请先 unlock_door 或取得钥匙，不能直接穿过。",
                index,
            )
            return
        ctx.set_room(entity_id, to_room)
        return

    # (b) Existing module rooms (including hidden/secret ones) generally
    # require a direct connection.  However, moving between open public venues
    # (or from an open-world street/dynamic room into a public venue) is a
    # single scene cut; locked interiors and secret rooms remain blocked.
    if dest_is_module:
        public_rooms = _public_rooms(ctx)
        if not current_trapped and is_public_cross_move_allowed(
            from_room, to_room, ctx.module_room_ids, public_rooms
        ):
            ctx.set_room(entity_id, to_room)
            return
        ctx.report.add_error(
            "move_unconnected",
            f"{_room_name(ctx, from_room)} 与 {_room_name(ctx, to_room)} "
            "之间没有连通出口，禁止瞬移进入模组房间。",
            index,
        )
        return

    # (c) A module room whose every exit is locked/blocked traps its occupant.
    if current_trapped:
        ctx.report.add_error(
            "actor_trapped",
            f"{ctx.name(entity_id)} 被困在上锁房间 {_room_name(ctx, from_room)}，"
            "所有出口均上锁/受阻且没有可用动态通道，无法离开。",
            index,
        )
        return

    # (d) Explicit unlocked connection was handled above.  Dynamic rooms and
    # brand-new external locations are allowed in the open world (with any
    # locked dynamic exit already rejected in (a)).
    if dest_is_dynamic:
        existing = ctx.dynamic_rooms.get(to_room) or ctx.rooms.get(to_room) or {}
        ctx.ensure_dynamic_room(
            to_room,
            from_room,
            name=str(
                existing.get("name")
                or params.get("room_name")
                or params.get("to_room_name")
                or to_room
            ),
            description=existing.get("description")
            or params.get("description")
            or params.get("room_description"),
        )
        ctx.set_room(entity_id, to_room)
        return
    if dest_is_external_new:
        room_name = str(
            params.get("room_name")
            or params.get("to_room_name")
            or to_room
        )
        description = params.get("description") or params.get("room_description")
        ctx.ensure_dynamic_room(
            to_room,
            from_room,
            name=room_name,
            description=str(description) if description is not None else None,
        )
        ctx.set_room(entity_id, to_room)
        return


def _check_unlock_door(
    ctx: _DryRunContext,
    index: int,
    actor: str,
    target: str | None,
    params: dict[str, Any],
) -> None:
    room_a = str(params.get("room_a") or params.get("from_room_id") or "")
    room_b = str(params.get("room_b") or params.get("to_room_id") or "")
    if (not room_a or not room_b) and params.get("door_id"):
        parts = re.split(r"\s*(?:->|::|\||:)\s*", str(params["door_id"]))
        if len(parts) >= 2:
            room_a, room_b = parts[0], parts[1]
    if not room_a or not room_b:
        ctx.report.add_error(
            "missing_rooms",
            "unlock_door 需要 room_a 与 room_b（或 door_id='a->b'）。",
            index,
        )
        return
    room_a = ctx.canonical_room_id(room_a)
    room_b = ctx.canonical_room_id(room_b)
    if room_a not in ctx.rooms or room_b not in ctx.rooms:
        ctx.report.add_error(
            "unknown_room", f"房间 '{room_a}' 或 '{room_b}' 不存在。", index
        )
        return
    exit_spec = ctx.exit_between(room_a, room_b)
    if exit_spec is None:
        ctx.report.add_error(
            "not_connected",
            f"{_room_name(ctx, room_a)} 与 {_room_name(ctx, room_b)} 之间没有门。",
            index,
        )
        return
    actor_room = ctx.room(actor)
    if actor_room:
        actor_room = ctx.canonical_room_id(actor_room)
    if ctx.known(actor) and actor_room not in {room_a, room_b}:
        ctx.report.add_error(
            "actor_not_present",
            f"{ctx.name(actor)} 在 {_room_name(ctx, actor_room)}，"
            "不在门的两侧，无法开锁。",
            index,
        )
        return
    method = str(params.get("method") or "key").lower()
    if method not in {"key", "lockpick", "force", "撬锁", "钥匙", "破门", "力量"}:
        ctx.report.add_error(
            "invalid_method",
            f"开锁方式 '{method}' 无效；请使用 key/lockpick/force。",
            index,
        )
        return
    if method in {"key", "钥匙"}:
        key = str(
            params.get("key_item_id")
            or exit_spec.get("lock_key_item_id")
            or exit_spec.get("key_item_id")
            or exit_spec.get("key")
            or ""
        )
        if not key:
            ctx.report.add_error(
                "missing_key",
                "该门没有登记钥匙；请改用 lockpick 或 force。",
                index,
            )
            return
        if ctx.known(actor) and not ctx.has_item(actor, key):
            ctx.report.add_error(
                "key_not_held",
                f"{ctx.name(actor)} 没有钥匙 '{key}'，无法用钥匙开锁。",
                index,
            )
            return
    else:
        check_grounded = bool(
            ctx.batch_has_check
            or params.get("check_passed") is True
            or params.get("roll_passed") is True
            or params.get("already_checked") is True
        )
        if not check_grounded:
            ctx.report.add_error(
                "unlock_requires_check",
                f"以 '{method}' 开锁必须先进行撬锁/力量检定（roll_check）或使用对应钥匙。",
                index,
            )
            return
    ctx.add_unlocked(room_a, room_b)


def _check_unlock_clue(
    ctx: _DryRunContext, index: int, actor: str, params: dict[str, Any]
) -> None:
    clue_id = str(params.get("clue_id") or "")
    if not clue_id:
        ctx.report.add_error(
            "missing_clue", "unlock_clue 需要 clue_id。", index
        )
        return
    clue = ctx.clues.get(clue_id)
    if clue is None:
        ctx.report.add_error(
            "unknown_clue",
            f"线索 '{clue_id}' 不在模组线索表中，不能解锁不存在的线索。",
            index,
        )
        return
    clue_room = str(clue.get("room_id") or "").strip()
    actor_room = ctx.room(actor)
    if clue_room and ctx.known(actor) and actor_room and actor_room != clue_room:
        ctx.report.add_error(
            "clue_wrong_room",
            f"线索 '{clue_id}' 位于 {_room_name(ctx, clue_room)}，而 {ctx.name(actor)} "
            f"当前在 {_room_name(ctx, actor_room)}，无法隔空解锁线索。",
            index,
        )
        return
    prereqs = [str(p) for p in _as_list(clue.get("prerequisite_clue_ids")) if p]
    missing_prereqs = [p for p in prereqs if p not in ctx.unlocked_clues]
    if missing_prereqs:
        ctx.report.add_error(
            "missing_prerequisite_clue",
            f"解锁线索 '{clue_id}' 需要先发现前置线索：{', '.join(missing_prereqs)}。",
            index,
        )
        return
    required_items = [str(i) for i in _as_list(clue.get("required_items")) if i]
    if required_items and ctx.known(actor):
        missing_items = [item for item in required_items if not ctx.has_item(actor, item)]
        if missing_items:
            ctx.report.add_error(
                "missing_required_item",
                f"解锁线索 '{clue_id}' 需要持有道具：{', '.join(missing_items)}。",
                index,
            )
            return
    ctx.unlocked_clues.add(clue_id)


def _check_set_flag(
    ctx: _DryRunContext, index: int, params: dict[str, Any]
) -> None:
    key = str(params.get("key") or params.get("flag") or params.get("name") or "").strip()
    if not key:
        ctx.report.add_error(
            "missing_flag_key", "set_flag 需要非空 key 字段。", index
        )
        return
    if key.startswith("_"):
        ctx.report.add_error(
            "forbidden_internal_flag",
            f"禁止直接修改内部系统标志 '{key}'。",
            index,
        )
        return


def _check_switch_spotlight(
    ctx: _DryRunContext, index: int, params: dict[str, Any]
) -> None:
    to = str(params.get("to") or "").strip().lower()
    if to not in {"companion", "player"}:
        ctx.report.add_error(
            "invalid_spotlight_target",
            "switch_spotlight 的 params.to 必须为 'companion' 或 'player'。",
            index,
        )
        return
    raw_mode = params.get("mode")
    mode = str(raw_mode or "scene_cut").strip().lower()
    if mode not in {"assist", "scene_cut", "yield"}:
        ctx.report.add_error(
            "invalid_spotlight_mode",
            "switch_spotlight 的 params.mode 只能是 'assist' | 'scene_cut' | 'yield'。",
            index,
        )
        return
    if to != "companion":
        return
    enabled = ctx.state.get("companion_enabled")
    if enabled is None:
        flags = _to_dict(ctx.state.get("flags"))
        enabled = flags.get("enable_companion", True)
    if not bool(enabled):
        ctx.report.add_error(
            "spotlight_target_unavailable",
            "队友未启用，无法把焦点切换给队友。",
            index,
        )
        return
    if not ctx.known("companion"):
        ctx.report.add_error(
            "spotlight_target_unavailable",
            "当前不存在可用的队友，无法切换焦点给队友。",
            index,
        )
        return
    if ctx.is_alive("companion") is not True:
        ctx.report.add_error(
            "spotlight_target_unavailable",
            f"队友 {ctx.name('companion')} 当前状态为 "
            f"'{ctx.status('companion')}'，无法切换焦点。",
            index,
        )
        return
    if mode == "assist":
        player_room = ctx.room("player") or str(
            ctx.state.get("current_room_id") or ""
        )
        companion_room = ctx.room("companion") or ""
        if ctx.canonical_room_id(player_room) != ctx.canonical_room_id(
            companion_room
        ):
            ctx.report.add_error(
                "spotlight_location_mismatch",
                "位置问题：玩家与队友不在同一房间，无法跨房间补检定或协助；"
                "若要切换镜头演队友在另一房间的支线，请改用 mode='scene_cut'。",
                index,
            )


def _check_interact_object(
    ctx: _DryRunContext,
    index: int,
    actor: str,
    target: str | None,
    params: dict[str, Any],
) -> None:
    if not _check_actor_alive(ctx, actor, index, "与场景物件互动"):
        return
    object_id = str(
        params.get("object_id") or params.get("target_id") or target or ""
    ).strip()
    if not object_id:
        ctx.report.add_error(
            "missing_object", "interact_object 需要 object_id。", index
        )
        return
    actor_room = ctx.room(actor) or str(ctx.state.get("current_room_id") or "")
    room_objs = ctx.room_objects.get(actor_room) or {}
    wanted = _norm_key(object_id)
    found_obj: dict[str, Any] | None = None
    for oid, obj in room_objs.items():
        if _norm_key(oid) == wanted or _norm_key(obj.get("name")) == wanted:
            found_obj = obj
            break
    if found_obj is None:
        other_room = None
        for r_id, objs in ctx.room_objects.items():
            if r_id == actor_room:
                continue
            for oid, obj in objs.items():
                if _norm_key(oid) == wanted or _norm_key(obj.get("name")) == wanted:
                    other_room = r_id
                    break
            if other_room:
                break
        if other_room:
            ctx.report.add_error(
                "object_not_present",
                f"场景物件 '{object_id}' 位于 {_room_name(ctx, other_room)}，"
                f"不在 {ctx.name(actor)} 所在的 {_room_name(ctx, actor_room)}。",
                index,
            )
        else:
            ctx.report.add_error(
                "unknown_object",
                f"当前房间不存在场景物件 '{object_id}'。",
                index,
            )
        return
    is_locked = bool(found_obj.get("locked", False))
    meta = _to_dict(found_obj.get("metadata"))
    req_item = str(
        found_obj.get("required_item_id")
        or found_obj.get("key_item_id")
        or meta.get("key_item_id")
        or ""
    ).strip()
    if is_locked and req_item and ctx.known(actor):
        if not ctx.has_item(actor, req_item) and not ctx.batch_has_check:
            ctx.report.add_error(
                "object_locked",
                f"物件 '{found_obj.get('name') or object_id}' 已上锁，"
                f"需要道具 '{req_item}' 或对应检定。",
                index,
            )
            return
    found_obj["interacted"] = True
    if is_locked:
        found_obj["locked"] = False
    grants_item = found_obj.get("grants_item") or found_obj.get("yields_item")
    if not isinstance(grants_item, dict) or not (
        grants_item.get("item_id") or grants_item.get("name")
    ):
        grants_item = None
    try:
        grants_gold = max(0, int(found_obj.get("grants_gold") or 0))
    except (TypeError, ValueError):
        grants_gold = 0
    action = str(params.get("action") or "interact").strip().lower()
    should_pickup = bool(params.get("pickup")) or (
        (grants_item is not None or grants_gold > 0)
        and action not in {"inspect", "examine", "查看"}
    )
    if should_pickup and not bool(found_obj.get("picked_up")):
        if grants_item is not None:
            item_id = str(grants_item.get("item_id") or grants_item.get("name") or object_id)
            try:
                qty = max(1, int(grants_item.get("quantity") or 1))
            except (TypeError, ValueError):
                qty = 1
            ctx.add_item(
                actor,
                {
                    "item_id": item_id,
                    "name": str(grants_item.get("name") or item_id),
                    "consumable": bool(grants_item.get("consumable", False)),
                    "effects": _to_dict(grants_item.get("effects")),
                },
                qty,
            )
            found_obj["picked_up"] = True
        if grants_gold > 0:
            ctx.add_gold(actor, grants_gold)
            found_obj["gold_claimed"] = grants_gold
            found_obj["picked_up"] = True
        if (
            grants_item is None
            and grants_gold == 0
            and (
                bool(params.get("pickup"))
                or found_obj.get("yields_item_id")
                or found_obj.get("item_id")
            )
        ):
            item_id = str(
                params.get("item_id")
                or found_obj.get("yields_item_id")
                or found_obj.get("item_id")
                or found_obj.get("object_id")
                or object_id
            )
            ctx.add_item(
                actor,
                {
                    "item_id": item_id,
                    "name": str(found_obj.get("name") or item_id),
                    "consumable": bool(found_obj.get("consumable", False)),
                },
                1,
            )
            found_obj["picked_up"] = True


def _check_update_status(
    ctx: _DryRunContext,
    index: int,
    target: str | None,
    params: dict[str, Any],
) -> None:
    entity_id = str(params.get("entity_id") or target or "")
    status = str(params.get("status") or "").strip().lower()
    if not ctx.known(entity_id):
        ctx.report.add_error(
            "unknown_target", f"状态目标 '{entity_id}' 不存在。", index
        )
        return
    current_status = str(ctx.status(entity_id) or "").strip().lower()
    raw_npc = ctx.npcs.get(ctx.primary(entity_id))
    if isinstance(raw_npc, dict) and str(raw_npc.get("status") or "").strip().lower() == "dead":
        current_status = "dead"
    if status in {"alive", "active"} and current_status == "dead":
        ctx.report.add_error(
            "dead_npc_resurrection",
            f"{ctx.name(entity_id)} 已死亡，禁止通过 update_entity_status "
            "将其复活为 alive/active。",
            index,
        )
        return
    if status not in _VALID_STATUSES:
        ctx.report.add_error(
            "invalid_status",
            f"状态 '{status}' 无效；允许：alive/unconscious/dead/fled/incapacitated。",
            index,
        )
        return
    ctx.set_status(entity_id, status)
    raw = ctx.npcs.get(ctx.primary(entity_id))
    if isinstance(raw, dict):
        raw["status"] = status


def _check_npc_relation(
    ctx: _DryRunContext,
    index: int,
    actor: str,
    target: str | None,
    params: dict[str, Any],
) -> None:
    npc_id = str(params.get("npc_id") or target or "")
    if not npc_id:
        ctx.report.add_error(
            "missing_npc", "adjust_npc_relation 需要 npc_id。", index
        )
        return
    if not ctx.known(npc_id):
        ctx.report.add_error(
            "unknown_npc", f"NPC '{npc_id}' 不存在于当前场景。", index
        )
        return
    if ctx.entity(npc_id).get("kind") != "npc":
        ctx.report.add_error(
            "not_an_npc", f"'{npc_id}' 不是 NPC，无法调整好感/信任。", index
        )
        return
    if ctx.is_alive(npc_id) is False:
        ctx.report.add_error(
            "target_not_alive",
            f"{ctx.name(npc_id)} 状态为 '{ctx.status(npc_id)}'，"
            "死者无法交谈或回应社交行动。",
            index,
        )
        return
    if ctx.same_room(actor, npc_id) is False:
        ctx.report.add_error(
            "target_not_present",
            f"{ctx.name(actor)} 不在 {ctx.name(npc_id)} 所在的房间，无法交涉。",
            index,
        )
        return
    try:
        delta = int(params.get("trust_delta") or 0)
        if abs(delta) > 100:
            raise ValueError
    except (TypeError, ValueError):
        ctx.report.add_error(
            "invalid_trust_delta",
            "trust_delta 必须是 -100..100 的整数。",
            index,
        )
    attitude = params.get("attitude")
    if attitude is not None and str(attitude).lower() not in {
        "friendly", "neutral", "suspicious", "hostile",
        "友好", "中立", "怀疑", "敌对",
    }:
        ctx.report.add_error(
            "invalid_attitude",
            f"态度 '{attitude}' 无效；请使用 friendly/neutral/suspicious/hostile。",
            index,
        )


def _check_advance_clock(
    ctx: _DryRunContext, index: int, params: dict[str, Any]
) -> None:
    minutes = params.get("minutes")
    if minutes is not None:
        try:
            if int(minutes) < 0:
                raise ValueError
        except (TypeError, ValueError):
            ctx.report.add_error(
                "invalid_minutes", "advance_clock.minutes 必须是非负整数。", index
            )
    clock_id = params.get("clock_id")
    if clock_id:
        known_clocks = {
            str(_to_dict(clock).get("clock_id") or "")
            for clock in _as_list(ctx.module.get("clocks"))
        }
        if str(clock_id) not in known_clocks:
            ctx.report.add_error(
                "unknown_clock",
                f"危机时钟 '{clock_id}' 不存在。",
                index,
            )
    ticks = params.get("clock_ticks")
    if ticks is not None:
        try:
            int(ticks)
        except (TypeError, ValueError):
            ctx.report.add_error(
                "invalid_clock_ticks", "clock_ticks 必须是整数。", index
            )


def _check_condition_op(
    ctx: _DryRunContext,
    index: int,
    op_name: str,
    target: str | None,
    params: dict[str, Any],
) -> None:
    condition = str(params.get("condition") or "")
    if not condition:
        ctx.report.add_error(
            "missing_condition", f"{op_name} 需要 condition。", index
        )
        return
    target_id = str(params.get("target_id") or target or "")
    if target_id and not ctx.known(target_id) and target_id.lower() not in {
        "player", "companion",
    }:
        ctx.report.add_error(
            "unknown_target", f"状态目标 '{target_id}' 不存在。", index
        )


# ---------------------------------------------------------------------------
# Operation dispatch
# ---------------------------------------------------------------------------
_KNOWN_OPS = {
    "roll_check", "modify_stat", "apply_condition", "remove_condition",
    "cast_srd_spell", "transfer_item", "purchase_item", "use_item",
    "move_entity", "unlock_door", "unlock_clue", "update_entity_status",
    "adjust_npc_relation", "advance_clock", "set_flag", "interact_object",
    "grant_item", "register_npc", "add_memory", "switch_spotlight",
}


def _validate_one(
    ctx: _DryRunContext,
    index: int,
    name: str,
    actor: str,
    target: str | None,
    params: dict[str, Any],
) -> None:
    if not name:
        ctx.report.add_error(
            "missing_operation", "提案中存在缺少 op 字段的操作。", index
        )
        return
    if name not in _KNOWN_OPS:
        ctx.report.add_error(
            "unknown_operation",
            f"未知原子操作 '{name}'。只能使用已注册的 AtomicOps 之一。",
            index,
        )
        return
    if not _check_actor_alive(ctx, actor, index, "执行该操作"):
        return
    if name == "roll_check":
        _check_roll_check(ctx, index, actor, target, params)
    elif name == "modify_stat":
        _check_modify_stat(ctx, index, actor, target, params)
    elif name in {"apply_condition", "remove_condition"}:
        _check_condition_op(ctx, index, name, target, params)
    elif name == "cast_srd_spell":
        _check_cast(ctx, index, actor, target, params)
    elif name == "transfer_item":
        _check_transfer(ctx, index, actor, target, params)
    elif name == "purchase_item":
        _check_purchase(ctx, index, actor, target, params)
    elif name == "use_item":
        _check_use_item(ctx, index, actor, target, params)
    elif name == "move_entity":
        _check_move(ctx, index, actor, target, params)
    elif name == "unlock_door":
        _check_unlock_door(ctx, index, actor, target, params)
    elif name == "unlock_clue":
        _check_unlock_clue(ctx, index, actor, params)
    elif name == "update_entity_status":
        _check_update_status(ctx, index, target, params)
    elif name == "adjust_npc_relation":
        _check_npc_relation(ctx, index, actor, target, params)
    elif name == "advance_clock":
        _check_advance_clock(ctx, index, params)
    elif name == "set_flag":
        _check_set_flag(ctx, index, params)
    elif name == "interact_object":
        _check_interact_object(ctx, index, actor, target, params)
    elif name == "grant_item":
        _check_grant_item(ctx, index, actor, target, params)
    elif name == "register_npc":
        _check_register_npc(ctx, index, actor, target, params)
    elif name == "add_memory":
        _check_add_memory(ctx, index, actor, target, params)
    elif name == "switch_spotlight":
        _check_switch_spotlight(ctx, index, params)


def _finalise_damage(ctx: _DryRunContext, grounded: bool) -> None:
    if grounded:
        return
    for index, target_name, description in ctx.pending_damage:
        ctx.report.add_error(
            "ungrounded_hp_damage",
            f"对 {target_name} 的 {description} 缺乏依据：玩家受伤必须由同一提案中的"
            "失败检定、攻击、法术或陷阱/危险环境造成。请补上检定/攻击，或把伤害改为"
            "非致命后果（如失去线索、时钟推进）。",
            index,
        )


def dry_run(
    state: Any,
    ops: Any,
    module: Any,
    *,
    ruleset: str | None = None,
) -> VerifierReport:
    """Simulate a Referee proposal before commit and return actionable errors.

    Never raises for malformed input; the returned report is safe to send
    straight back into the Referee repair prompt.
    """
    report = VerifierReport()
    try:
        module_data = _to_dict(module)
    except Exception:
        module_data = {}
    try:
        state_data = _to_dict(state)
    except Exception:
        state_data = {}
    resolved_ruleset = str(
        ruleset or module_data.get("ruleset") or state_data.get("ruleset") or "dnd5e"
    ).lower()
    if resolved_ruleset not in {"coc7e", "dnd5e"}:
        resolved_ruleset = "dnd5e"

    raw_ops = ops
    proposal_texts: list[str] = []
    if isinstance(raw_ops, dict) and "proposed_ops" in raw_ops:
        for text_key in ("reject_message", "ruling_reason"):
            val = raw_ops.get(text_key)
            if isinstance(val, str) and val.strip():
                proposal_texts.append(val)
        raw_ops = raw_ops.get("proposed_ops")
    elif hasattr(raw_ops, "proposed_ops") and not isinstance(raw_ops, (list, tuple)):
        for text_key in ("reject_message", "ruling_reason"):
            val = getattr(raw_ops, text_key, None)
            if isinstance(val, str) and val.strip():
                proposal_texts.append(val)
        raw_ops = raw_ops.proposed_ops
    op_list = _as_list(raw_ops)

    normalized: list[tuple[str, str, str | None, dict[str, Any]]] = []
    for raw in op_list:
        try:
            normalized.append(_normalize_op(raw))
        except Exception:
            normalized.append(("", "player", None, {}))
            report.add_error(
                "malformed_op",
                "操作结构无法解析；每个操作必须是包含 op 与 params 的对象。",
                len(normalized) - 1,
            )

    try:
        state_copy: Any = copy.deepcopy(state) if state is not None else state_data
    except Exception:
        state_copy = state_data
    try:
        executor_results = _probe_executor(state_copy, normalized, module_data)
    except Exception:
        executor_results = {}
    grounded = _detect_grounding(normalized, executor_results, state_data)

    try:
        ctx = _DryRunContext(state_data, module_data, resolved_ruleset, report)
    except Exception as exc:
        report.add_error(
            "invalid_state",
            f"无法建立干跑上下文：{exc}。请检查角色/房间状态是否完整。",
            None,
        )
        report.ok = False
        return report

    ctx.batch_has_check = any(name == "roll_check" for name, _a, _t, _p in normalized)
    try:
        ctx.ingest_roll_checks(normalized, executor_results)
    except Exception:
        pass

    for index, (name, actor, target, params) in enumerate(normalized):
        try:
            _validate_one(ctx, index, name, actor, target, params)
        except Exception as exc:  # pragma: no cover - defensive
            report.add_error(
                "verifier_internal",
                f"校验第 {index} 个操作时发生异常（已安全跳过）：{exc}",
                index,
            )

    _finalise_damage(ctx, grounded)

    # Rule 5: scan proposal text fields against still-locked secrets.
    if module_data:
        effective_state = dict(state_data)
        effective_state["discovered_clues"] = sorted(ctx.unlocked_clues)
        for text in proposal_texts:
            leaks = scan_epistemic_leak(text, module_data, effective_state)
            if leaks:
                report.add_error(
                    "epistemic_leak",
                    f"裁判公开文案触及未解锁秘密关键词（{', '.join(leaks[:3])}），请改写为无剧透表述。",
                    None,
                )
        for index, (_name, _actor, _target, params) in enumerate(normalized):
            for text_key in ("description", "reason", "message", "narrative", "text"):
                val = params.get(text_key)
                if isinstance(val, str) and val.strip():
                    leaks = scan_epistemic_leak(val, module_data, effective_state)
                    if leaks:
                        report.add_error(
                            "epistemic_leak",
                            f"操作参数 {text_key} 泄露了未解锁秘密（{', '.join(leaks[:3])}）。",
                            index,
                        )

    report.errors.sort(
        key=lambda error: (
            error.get("op_index") is None,
            error.get("op_index") if isinstance(error.get("op_index"), int) else -1,
        )
    )
    report.ok = not report.errors
    return report


# ---------------------------------------------------------------------------
# Rule 5: epistemic leak scanning / redaction
# ---------------------------------------------------------------------------
def _unlocked_clue_ids(state_data: dict[str, Any]) -> set[str]:
    unlocked: set[str] = set()
    flags = _to_dict(state_data.get("flags"))
    sources = [state_data.get("discovered_clues"), state_data.get("unlocked_clues")]
    for key in (
        "unlocked_clues", "discovered_clues", "clue_unlocked", "revealed_clues",
    ):
        sources.append(flags.get(key))
    for source in sources:
        for entry in _as_list(source):
            if isinstance(entry, str):
                unlocked.add(entry)
            else:
                data = _to_dict(entry)
                clue_id = data.get("clue_id") or data.get("id")
                if clue_id:
                    unlocked.add(str(clue_id))
    return unlocked


def _everything_revealed(state_data: dict[str, Any]) -> bool:
    if str(state_data.get("status") or "").lower() == "ended":
        return True
    if state_data.get("ending_id"):
        return True
    flags = _to_dict(state_data.get("flags"))
    return any(
        flags.get(key)
        for key in ("reveal_all_secrets", "all_secrets_revealed", "debrief_unlocked")
    )


def _flag_contains(flags: dict[str, Any], keys: tuple[str, ...], wanted: str) -> bool:
    for key in keys:
        value = flags.get(key)
        if value is True:
            return True
        if isinstance(value, dict) and value.get(wanted):
            return True
        if isinstance(value, (list, tuple, set)) and wanted in {str(v) for v in value}:
            return True
        if value and str(value) == wanted:
            return True
    return False


def _npc_secret_revealed(state_data: dict[str, Any], npc_id: str) -> bool:
    flags = _to_dict(state_data.get("flags"))
    for npc_key in (npc_id, f"npc_secret_revealed_{npc_id}", f"revealed_{npc_id}"):
        if flags.get(npc_key) is True:
            return True
    if _flag_contains(
        flags,
        ("npc_secrets_revealed", "revealed_npcs", "npc_revelations", "revealed_npc_secrets"),
        npc_id,
    ):
        return True
    npcs = state_data.get("npcs") or {}
    if isinstance(npcs, dict):
        entry = _to_dict(npcs.get(npc_id))
        if any(entry.get(key) is True for key in ("secret_revealed", "revealed", "ho_revealed")):
            return True
    return False


def _companion_ho_revealed(state_data: dict[str, Any]) -> bool:
    flags = _to_dict(state_data.get("flags"))
    if any(
        flags.get(key)
        for key in ("companion_ho_revealed", "ho_revealed", "companion_secret_revealed")
    ):
        return True
    companion = _to_dict(state_data.get("companion"))
    return any(
        companion.get(key) is True
        for key in ("ho_revealed", "secret_revealed", "ho_shared")
    )


def collect_secret_keywords(module: Any, state: Any) -> list[str]:
    """Collect still-hidden exact tokens (unlocked clues are never included)."""
    module_data = _to_dict(module)
    state_data = _to_dict(state)
    if _everything_revealed(state_data):
        return []
    unlocked = _unlocked_clue_ids(state_data)
    core_ids = {str(item) for item in _as_list(module_data.get("core_clue_ids"))}
    keywords: list[str] = []

    def add(values: Any) -> None:
        for value in _as_list(values):
            token = str(value or "").strip()
            if len(token) < 2:
                continue
            if token.casefold() not in {item.casefold() for item in keywords}:
                keywords.append(token)

    for clue_raw in _as_list(module_data.get("clues")):
        clue = _to_dict(clue_raw)
        clue_id = str(clue.get("clue_id") or "")
        if clue_id in unlocked:
            continue
        is_core = (
            bool(clue.get("is_core"))
            or clue_id in core_ids
            or str(clue.get("tier") or "") == "truth"
        )
        gm_only = clue.get("gm_only", True)
        if is_core or gm_only:
            add(clue.get("secret_keywords"))

    for npc_raw in _as_list(module_data.get("npcs")):
        npc = _to_dict(npc_raw)
        npc_id = str(npc.get("npc_id") or npc.get("actor_id") or "")
        if npc_id and _npc_secret_revealed(state_data, npc_id):
            continue
        add(npc.get("secret_keywords"))

    companion = _to_dict(module_data.get("companion_template"))
    if companion and not _companion_ho_revealed(state_data):
        add(companion.get("secret_keywords"))

    return keywords


# ---------------------------------------------------------------------------
# Zero-cost narration <-> gold ledger consistency check (Step 5 guard)
# ---------------------------------------------------------------------------
_NARRATION_SENTENCE_SPLIT_RE = re.compile(r"[。！？!?；;\n…]+")

_NARRATION_GOLD_AMOUNT_RE = re.compile(
    r"(?:"
    r"[$＄]\s*\d[\d,]*(?:\.\d+)?"
    r"|\d[\d,]*(?:\.\d+)?\s*(?:美元|美金|金币|金元|银币|铜币|便士|英镑|块钱|块|元|枚金币|枚银币|枚铜币|dollars?|USD|GP)"
    r"|(?:USD|usd|GP|gp)\s*\d[\d,]*(?:\.\d+)?"
    r"|[一二两三四五六七八九十百千]+(?:枚|个)?\s*(?:美元|美金|金币|银币|铜币|块钱|块|元)"
    r")",
    re.IGNORECASE,
)

_NARRATION_MONEY_ACTION_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern)
    for pattern in (
        # Completed income actions
        r"收下了",
        r"收进兜",
        r"揣进",
        r"收入囊中",
        r"塞进兜",
        r"拿到手",
        r"递给你.*?收下",
        r"接过.*?(?:美元|金币|现钞|赏金|酬劳)",
        r"捡起.*?(?:美元|金币|硬币)",
        r"卖了.*?(?:美元|金币)",
        r"赚了.*?(?:美元|金币)",
        # Completed expense actions
        r"付了",
        r"支付了",
        r"掏出.*?递给",
        r"递过去.*?(?:美元|金币)",
        r"花掉",
        r"花了",
        r"买了.*?花",
        r"扣掉",
        r"塞给他.*?(?:美元|金币)",
        r"买单.*?(?:美元|金币)",
    )
)

# Rejections, failed purchases, price quotes, contract terms and future
# promises must never look like a completed payment on their own.
_NARRATION_GOLD_HARD_EXCLUDES: tuple[str, ...] = (
    "买不起",
    "钱不够",
    "不够买",
    "没买",
    "未成交",
    "没付",
    "拒绝",
    "赊",
    "退回",
    "还剩",
    "兜里有",
    "身上有",
    "每日",
    "每天",
    "每晚",
    "标价",
    "售价",
    "要价",
    "起价",
    "事成后",
    "完工后",
    "查清后",
    "答应给",
    "愿按",
    "开价",
    "合同写",
    "条款",
    "如果",
    "只要",
)
# "一杯"/"一碗" are menu price units only when no real completion verb is
# present; "你付了 3 美元买了一杯麦酒" is still a completed expense.
_NARRATION_GOLD_SOFT_PRICE_UNITS: tuple[str, ...] = ("一杯", "一碗")
_NARRATION_GOLD_STRONG_COMPLETION = (
    "付了",
    "支付了",
    "收下了",
    "收进兜",
    "揣进",
    "收入囊中",
    "塞进兜",
    "拿到手",
    "花掉",
    "花了",
    "扣掉",
    "买单",
    "赚了",
    "卖了",
    "递过去",
    "塞给他",
)


def check_narration_gold_consistency(
    narration: str,
    *,
    applied_gold_delta: int,
    is_ooc: bool = False,
    ruling_tier: str = "auto_succeed",
) -> dict[str, Any] | None:
    """Flag narration that claims a completed cash transfer with no ledger move.

    Pure deterministic, zero-cost check. Returns a rollback-error dict when a
    sentence states a completed player income/expense with a concrete amount
    while the turn's real ``player.gold`` net delta is 0; otherwise ``None``.
    """
    if is_ooc or ruling_tier == "reject_overreach":
        return None
    try:
        if int(applied_gold_delta or 0) != 0:
            return None
    except (TypeError, ValueError):
        if applied_gold_delta:
            return None
    text = str(narration or "").strip()
    if not text:
        return None
    for raw_sentence in _NARRATION_SENTENCE_SPLIT_RE.split(text):
        sentence = raw_sentence.strip()
        if not sentence:
            continue
        if any(token in sentence for token in _NARRATION_GOLD_HARD_EXCLUDES):
            continue
        amount_match = _NARRATION_GOLD_AMOUNT_RE.search(sentence)
        if amount_match is None:
            continue
        action_match: str | None = None
        for pattern in _NARRATION_MONEY_ACTION_PATTERNS:
            matched = pattern.search(sentence)
            if matched is not None:
                action_match = matched.group(0)
                break
        if action_match is None:
            continue
        if any(unit in sentence for unit in _NARRATION_GOLD_SOFT_PRICE_UNITS) and not any(
            verb in sentence for verb in _NARRATION_GOLD_STRONG_COMPLETION
        ):
            continue
        snippet = sentence[:120]
        amount = amount_match.group(0)
        return {
            "code": "narration_gold_mismatch",
            "message": (
                f"旁白声称已完成金钱收付（“{snippet}”，命中“{action_match}”与金额“{amount}”），"
                "但本回合玩家金币账本净变动为 0，叙事与账本不一致。请在 state_ops 中补写"
                " modify_stat(stat=\"gold\", delta=±N, target_id=\"player\")"
                "（或对应的 purchase_item / interact_object），或修改正文使其与真实账本一致。"
            ),
            "op_index": None,
            "matched_text": snippet,
            "matched_action": action_match,
            "matched_amount": amount,
        }
    return None


def _token_pattern(token: str) -> str:
    escaped = re.escape(token)
    prefix = r"(?<![A-Za-z0-9_])" if token[:1].isascii() and token[:1].isalnum() else ""
    suffix = r"(?![A-Za-z0-9_])" if token[-1:].isascii() and token[-1:].isalnum() else ""
    return prefix + escaped + suffix


def scan_epistemic_leak(text: str, module: Any, state: Any) -> list[str]:
    """Return secret keywords present in ``text`` (case-insensitive, exact tokens)."""
    if not text:
        return []
    tokens = collect_secret_keywords(module, state)
    matched: list[str] = []
    for token in tokens:
        try:
            if re.search(_token_pattern(token), text, flags=re.IGNORECASE):
                matched.append(token)
        except re.error:  # pragma: no cover - escaped tokens are valid
            continue
    return matched


def redact_epistemic_leak(text: str, module: Any, state: Any) -> str:
    """Mask every hidden secret keyword occurrence with a neutral placeholder."""
    if not text:
        return text
    redacted = text
    for token in collect_secret_keywords(module, state):
        try:
            redacted = re.sub(
                _token_pattern(token),
                "〔已屏蔽〕",
                redacted,
                flags=re.IGNORECASE,
            )
        except re.error:  # pragma: no cover
            continue
    return redacted


# Canonical alias required by the cross-worker contract.
scan_secret_leak = scan_epistemic_leak
