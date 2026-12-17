"""Comprehensive rulebook/compendium tests for the upgraded MythLedger.

Covers the complete D&D 5e SRD 5.1 dataset, the CoC 7e compendium, bilingual
BM25 search, the new class/race/condition mechanics, the CoC damage/combat/
madness helpers, the rulebook REST surface (catalog/search/shelf/import/
delete), custom-rulebook retrieval through the turn pipeline, and the static
frontend wiring.

Everything is deterministic and offline: no network, no real LLM, unique
tokens per run, and every imported custom rulebook is removed in a
``finally`` block so the process-global custom index never leaks.
"""

from __future__ import annotations

import io
import json
import re
import uuid
from pathlib import Path
from typing import Any

import pytest
from conftest import unwrap_list

from app.rules import coc7e, derive_character, dnd5e, srd_data
from app.rules.dice import coc_success, coc_tier
from app.rules.models import CharacterState, NPCState, SessionState

WEB_DIR = Path(__file__).resolve().parents[1] / "web"

REQUIRED_SPELL_FIELDS = (
    "id",
    "name",
    "zh_name",
    "level",
    "school",
    "casting_time",
    "range",
    "concentration",
    "ritual",
    "classes",
    "damage_dice",
    "save_ability",
    "desc",
    "higher_level",
)

DND_CLASS_ABILITIES = {
    "barbarian": None,
    "bard": "CHA",
    "cleric": "WIS",
    "druid": "WIS",
    "fighter": None,
    "monk": None,
    "paladin": "CHA",
    "ranger": "WIS",
    "rogue": None,
    "sorcerer": "CHA",
    "warlock": "CHA",
    "wizard": "INT",
}

DND_RACE_SPEEDS = {
    "dragonborn": 30,
    "dwarf": 25,
    "elf": 30,
    "gnome": 25,
    "half_elf": 30,
    "half_orc": 30,
    "halfling": 25,
    "human": 30,
    "tiefling": 30,
}

DND_ATTRS = {"STR": 10, "DEX": 13, "CON": 14, "INT": 15, "WIS": 12, "CHA": 14}

# ---------------------------------------------------------------------------
# Small reflection helpers: public records are plain dicts, but a few helpers
# return dict-like or Pydantic objects; these keep assertions readable.
# ---------------------------------------------------------------------------


def _uid(tag: str) -> str:
    return f"MBTEST_{tag}_{uuid.uuid4().hex[:8].upper()}"


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if hasattr(value, "model_dump"):
        try:
            value = value.model_dump(mode="json")
        except Exception:
            pass
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(value)


def _blob(values: Any) -> str:
    return "\n".join(_text(item) for item in values).lower() if isinstance(values, (list, tuple)) else _text(values).lower()


def _field(obj: Any, *names: str, default: Any = None) -> Any:
    if obj is None:
        return default
    for name in names:
        if isinstance(obj, dict):
            if name in obj and obj[name] is not None:
                return obj[name]
        else:
            value = getattr(obj, name, None)
            if value is not None:
                return value
    return default


def _value_of(result: Any, *names: str, default: Any = None) -> Any:
    return _field(result, *names, default=default)


def _normalize_id(value: Any) -> str:
    text = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    if text.startswith("class_"):
        text = text[len("class_") :]
    return text


def _class_id(record: Any) -> str:
    return _normalize_id(_field(record, "id", "index", "class_id", "race_id", "name"))


def _names(entries: Any) -> set[str]:
    names: set[str] = set()
    if isinstance(entries, str):
        entries = [entries]
    for entry in entries or []:
        if isinstance(entry, dict):
            entry = entry.get("id") or entry.get("index") or entry.get("name") or ""
        names.add(_normalize_id(entry))
    return {name for name in names if name}


def _ability_code(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, dict):
        value = value.get("name") or value.get("index") or value.get("ability") or ""
    text = str(value).strip()
    if not text:
        return None
    upper = text.upper()
    for code in ("STR", "DEX", "CON", "INT", "WIS", "CHA"):
        if code in upper:
            return code
    for name, code in {
        "力量": "STR",
        "敏捷": "DEX",
        "体质": "CON",
        "智力": "INT",
        "感知": "WIS",
        "睿智": "WIS",
        "魅力": "CHA",
    }.items():
        if name in text:
            return code
    return None


def _class_casting_ability(record: Any) -> str | None:
    for key in ("spellcasting_ability", "casting_ability", "spellcasting"):
        value = _field(record, key)
        if isinstance(value, dict):
            nested = value.get("spellcasting_ability") or value.get("ability")
            if nested:
                return _ability_code(nested)
            name = value.get("name")
            if name and key != "spellcasting":
                return _ability_code(name)
            if name and key == "spellcasting" and "ability" in str(value).lower():
                return _ability_code(name)
        elif value:
            return _ability_code(value)
    return None


def _list_field(data: Any, *keys: str) -> list[Any]:
    """Find a list under any of *keys* in a possibly nested API payload."""

    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in keys:
            value = data.get(key)
            if isinstance(value, list):
                return value
        for container in ("data", "catalog", "compendium", "result", "payload"):
            nested = data.get(container)
            if isinstance(nested, (dict, list)):
                found = _list_field(nested, *keys)
                if found:
                    return found
        for nested in data.values():
            if isinstance(nested, dict):
                found = _list_field(nested, *keys)
                if found:
                    return found
    return []


def _coverage_entry(stats: Any, ruleset: str) -> dict[str, Any]:
    """Locate the per-ruleset counts dict inside coverage-stats output."""

    def walk(node: Any, depth: int) -> dict[str, Any]:
        if depth > 8:
            return {}
        if isinstance(node, dict):
            for key in (ruleset, f"{ruleset}_srd", f"builtin_{ruleset}", f"builtin_{ruleset}_srd"):
                value = node.get(key)
                if isinstance(value, dict) and any(
                    field in value for field in ("total_entries", "total", "count", "entries")
                ):
                    return value
            node_ruleset = str(node.get("ruleset") or node.get("id") or "").lower()
            if node_ruleset == ruleset and any(
                field in node for field in ("total_entries", "total", "count", "entries")
            ):
                return node
            for value in node.values():
                found = walk(value, depth + 1)
                if found:
                    return found
        elif isinstance(node, list):
            for item in node:
                found = walk(item, depth + 1)
                if found:
                    return found
        return {}

    return walk(stats, 0)


_TEXT_NOISE_KEYS = {
    "summary",
    "description",
    "description_zh",
    "desc",
    "notes",
    "note",
    "name_zh",
}


def _flag_tokens(value: Any) -> set[str]:
    text = str(value or "").strip().lower()
    return {text, *re.findall(r"[a-z_]+", text)} if text else set()


def _modifier_flags(value: Any) -> set[str]:
    """Flatten condition-modifier output into lowercase semantic tokens.

    Only truthy modifiers contribute a token; a dict such as
    ``{"attack_disadvantage": False, ...}`` must stay neutral.
    """

    flags: set[str] = set()
    if value is None:
        return flags
    if hasattr(value, "model_dump"):
        try:
            value = value.model_dump(mode="json")
        except Exception:
            return flags
    if isinstance(value, str):
        flags |= _flag_tokens(value)
        if "劣势" in value:
            flags.add("disadvantage")
        if "优势" in value:
            flags.add("advantage")
        if "无法行动" in value or "不能执行动作" in value:
            flags.add("action_locked")
        return flags
    if isinstance(value, dict):
        for key, item in value.items():
            key_text = str(key).strip().lower()
            if isinstance(item, bool):
                if item:
                    flags |= _flag_tokens(key_text)
                continue
            if item is None:
                continue
            if isinstance(item, (int, float)) and not item:
                continue
            if isinstance(item, str):
                if key_text in _TEXT_NOISE_KEYS or not item.strip():
                    continue
                flags |= _flag_tokens(key_text)
                flags |= _modifier_flags(item)
                continue
            item_flags = _modifier_flags(item)
            if item_flags:
                flags |= _flag_tokens(key_text)
                flags |= item_flags
        return flags
    if isinstance(value, (list, tuple, set)):
        for item in value:
            flags |= _modifier_flags(item)
        return flags
    flags |= _flag_tokens(value)
    return flags


def _has_disadvantage(flags: set[str]) -> bool:
    return any("disadvantage" in flag or "劣势" in flag for flag in flags)


def _has_advantage(flags: set[str]) -> bool:
    return any(
        ("advantage" in flag and "disadvantage" not in flag) or "优势" in flag
        for flag in flags
    )


def _has_action_lock(flags: set[str]) -> bool:
    return any(
        token in flag
        for flag in flags
        for token in ("lock", "cannot_act", "can_t_act", "no_action", "no_actions", "无法行动")
    )


def _slot_summary(slots: Any) -> tuple[int, dict[int, int]]:
    """Return (total slots, {slot_level: count}) for several slot shapes."""

    counts: dict[int, int] = {}
    if not isinstance(slots, dict):
        return 0, counts
    for key, value in slots.items():
        match = re.search(r"\d+", str(key))
        if match is None:
            continue
        level = int(match.group())
        if not 1 <= level <= 9:
            continue
        count = 0
        if isinstance(value, bool):
            count = int(value)
        elif isinstance(value, (int, float)):
            count = int(value)
        elif isinstance(value, dict):
            for count_key in ("count", "slots", "max", "value", "remaining"):
                candidate = value.get(count_key)
                if isinstance(candidate, (int, float)) and not isinstance(candidate, bool):
                    count = int(candidate)
                    break
        counts[level] = counts.get(level, 0) + max(0, count)
    return sum(counts.values()), {level: count for level, count in counts.items() if count > 0}


class _FixedRng:
    """Deterministic stand-in for ``random.Random`` used by madness tests."""

    def __init__(self, value: int):
        self.value = int(value)
        self.calls = 0

    def randint(self, low: int, high: int) -> int:
        self.calls += 1
        return max(low, min(high, self.value))

    def randrange(self, low: int, high: int) -> int:
        self.calls += 1
        return max(low, min(high - 1, self.value))

    def choice(self, sequence: Any) -> Any:
        self.calls += 1
        items = list(sequence)
        if self.value in items:
            return self.value
        return items[self.value % len(items)]

    def __call__(self, *args: Any, **kwargs: Any) -> int:
        self.calls += 1
        return self.value


def _make_pdf(lines: list[str]) -> bytes:
    """Build a minimal but spec-correct PDF with extractable Helvetica text."""

    def escape(text: str) -> str:
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    parts = [b"BT", b"/F1 12 Tf", b"72 720 Td"]
    for index, line in enumerate(lines):
        if index:
            parts.append(b"0 -16 Td")
        parts.append(f"({escape(line)}) Tj".encode("latin-1", "replace"))
    parts.append(b"ET")
    stream = b"\n".join(parts)

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = [0]
    for number, body in enumerate(objects, 1):
        offsets.append(len(output))
        output += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_offset = len(output)
    output += f"xref\n0 {len(objects) + 1}\n".encode()
    output += b"0000000000 65535 f \n"
    for offset in offsets[1:]:
        output += f"{offset:010d} 00000 n \n".encode()
    output += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_offset}\n%%EOF\n"
    ).encode()
    return bytes(output)


def _make_coc_roll(total: int, target: int) -> dict[str, Any]:
    tier = coc_tier(total, target)
    return {
        "total": total,
        "kept": total,
        "roll": total,
        "target": target,
        "skill": target,
        "tier": tier,
        "success": coc_success(tier),
        "critical": tier == "critical",
        "fumble": tier == "fumble",
    }


def _effective_damage(result: Any, hp_before: int, character: Any) -> int:
    value = _value_of(result, "effective_damage", "damage_taken", "applied_damage", "net_damage")
    if value is not None:
        return int(value)
    return int(hp_before) - _hp_after(result, character)


def _hp_after(result: Any, character: Any) -> int:
    value = _value_of(result, "hp_after", "remaining_hp", "new_hp", "current_hp")
    if value is not None:
        return int(value)
    return int(getattr(character, "hp", 0))


def _flag(result: Any, *names: str) -> bool:
    sentinel = object()
    value = _value_of(result, *names, default=sentinel)
    assert value is not sentinel, f"none of {names} present in result: {result}"
    return bool(value)


def _madness_roll(result: Any) -> int:
    """Extract the 1D10 madness entry number from a resolve result."""

    entry = _value_of(result, "entry", "madness_entry", "bout_entry")
    if isinstance(entry, dict) and entry.get("roll") is not None:
        return int(entry["roll"])
    if isinstance(entry, (int, float)) and not isinstance(entry, bool):
        return int(entry)
    value = _value_of(result, "roll", "madness_roll", "d10")
    assert value is not None, result
    if isinstance(value, dict):
        value = value.get("roll", value.get("total"))
    return int(value)


def _derive_dnd(
    class_id: str = "sorcerer",
    race: str = "human",
    level: int = 1,
    known_spells: list[str] | None = None,
) -> dict[str, Any]:
    return derive_character(
        "dnd5e",
        {
            "name": "规则书测试冒险者",
            "class_id": class_id,
            "race": race,
            "level": level,
            "attributes": dict(DND_ATTRS),
            "known_spells": list(known_spells or ["fire_bolt"]),
        },
    )


# ---------------------------------------------------------------------------
# D&D 5e: complete official SRD 5.1 dataset
# ---------------------------------------------------------------------------


def test_dnd_complete_rulebook_counts_and_coverage():
    assert len(srd_data.list_dnd_spells()) == 319
    assert len(srd_data.list_dnd_monsters()) == 334
    assert len(srd_data.list_dnd_classes()) == 12
    assert len(srd_data.list_dnd_races()) == 9
    assert len(srd_data.list_dnd_subraces()) == 4
    assert len(srd_data.list_dnd_equipment()) == 237
    assert len(srd_data.list_dnd_magic_items()) == 362
    assert len(srd_data.list_dnd_conditions()) == 15
    assert len(srd_data.list_dnd_rule_sections()) == 33

    stats = srd_data.get_rulebook_coverage_stats()
    assert isinstance(stats, dict) and stats
    dnd = _coverage_entry(stats, "dnd5e")
    assert dnd, f"coverage stats contain no dnd5e entry: {stats}"
    assert int(_field(dnd, "total_entries", "total", "entries")) == 2317


def test_dnd_spell_records_expose_full_bilingual_fields():
    spells = srd_data.list_dnd_spells()
    ids: set[str] = set()
    for spell in spells:
        missing = [field for field in REQUIRED_SPELL_FIELDS if field not in spell]
        assert not missing, f"{spell.get('name')!r} missing fields {missing}"
        spell_id = str(spell.get("id") or "")
        assert spell_id and spell_id not in ids, f"duplicate/empty spell id {spell_id!r}"
        ids.add(spell_id)
        assert str(spell.get("name") or "").strip()
        assert str(spell.get("zh_name") or "").strip()
        assert 0 <= int(spell.get("level") or 0) <= 9
        assert str(spell.get("desc") or "").strip(), f"{spell_id} has no description"
    assert len(ids) == 319

    fireball = srd_data.get_dnd_spell("fireball")
    assert fireball is not None
    assert str(fireball["name"]).lower() == "fireball"
    assert fireball["zh_name"] == "火球术"
    assert int(fireball["level"]) == 3
    assert "evocation" in _blob(fireball["school"]) or "塑能" in _blob(fireball["school"])
    assert {"wizard", "sorcerer"} <= _names(fireball["classes"])
    assert fireball["damage_dice"] == "8d6"
    assert _ability_code(fireball["save_ability"]) == "DEX"
    assert fireball["concentration"] is False
    assert fireball["ritual"] is False


def test_dnd_spell_lookup_matches_index_english_and_chinese():
    by_index = srd_data.get_dnd_spell("fireball")
    by_english = srd_data.get_dnd_spell("Fireball")
    by_chinese = srd_data.get_dnd_spell("火球术")
    assert by_index is not None and by_english is not None and by_chinese is not None
    ids = {_field(spell, "id", "index") for spell in (by_index, by_english, by_chinese)}
    assert len(ids) == 1, ids
    assert _normalize_id(next(iter(ids))) == "fireball"

    acid = srd_data.get_dnd_spell("acid-arrow")
    assert acid is not None
    assert int(acid["level"]) == 2
    assert _normalize_id(_field(acid, "id", "index")) == "acid_arrow"
    assert srd_data.get_dnd_spell("definitely-not-a-real-spell") is None


def test_search_rules_bilingual_dnd_hits():
    cases = (
        ("Fireball", ("fireball", "火球")),
        ("火球术", ("fireball", "火球")),
        ("Goblin", ("goblin", "哥布林")),
        ("哥布林", ("goblin", "哥布林")),
        ("Paralyzed", ("paralyzed", "麻痹")),
        ("麻痹", ("paralyzed", "麻痹")),
    )
    for query, expected in cases:
        results = srd_data.search_rules(query, ruleset="dnd5e", category="all", limit=10)
        assert results, f"no dnd5e results for {query!r}"
        text = _blob(results)
        assert any(token in text for token in expected), f"{query!r} -> {text[:500]!r}"


def test_search_rules_returns_rich_cited_result_dicts():
    results = srd_data.search_rules("fireball", ruleset="dnd5e", category="all", limit=5)
    assert results
    required = (
        "id",
        "title",
        "zh_title",
        "ruleset",
        "category",
        "source_book",
        "page_num",
        "summary",
        "details",
        "score",
    )
    for item in results:
        assert isinstance(item, dict), item
        missing = [field for field in required if field not in item]
        assert not missing, f"result missing {missing}: {item}"
        assert str(item["ruleset"]).lower() == "dnd5e"
        assert str(item["title"] or item["zh_title"] or "").strip()
        assert str(item["category"] or "").strip()
        assert str(item["source_book"] or "").strip()
        assert isinstance(item["score"], (int, float)) and not isinstance(item["score"], bool)


def test_search_rules_finds_coc_chinese_rule_terms():
    for term in ("寡不敌众", "重伤", "自动连射"):
        results = srd_data.search_rules(term, ruleset="coc7e", category="all", limit=10)
        assert results, f"no CoC rule hits for {term!r}"
        text = _blob(results)
        assert term in text, f"{term!r} missing from CoC hits: {text[:600]!r}"


# ---------------------------------------------------------------------------
# D&D 5e: classes, races, pact magic and conditions
# ---------------------------------------------------------------------------


def test_dnd_all_twelve_classes_have_exact_casting_abilities():
    classes = srd_data.list_dnd_classes()
    assert len(classes) == 12
    by_id = {_class_id(record): record for record in classes}
    assert set(by_id) == set(DND_CLASS_ABILITIES), sorted(by_id)
    for class_id, expected in DND_CLASS_ABILITIES.items():
        actual = _class_casting_ability(by_id[class_id])
        assert actual == expected, f"{class_id}: expected {expected!r}, got {actual!r}"

    # The same mapping must be observable through class resolution/derivation.
    for class_id, expected in DND_CLASS_ABILITIES.items():
        resolved = dnd5e.resolve_class(class_id)
        assert resolved is not None, class_id
        assert _class_casting_ability(resolved) == expected


def test_dnd_warlock_pact_magic_and_full_slot_table():
    warlock = {_class_id(record): record for record in srd_data.list_dnd_classes()}["warlock"]
    marker = _text(warlock).lower()
    pact_flag = _field(warlock, "pact_magic", "pact", "short_rest_recovery", default=False)
    assert pact_flag or any(
        token in marker for token in ("pact", "契约", "短休", "short rest")
    ), warlock

    # Raw SRD warlock slot progression: count and spell level per character level.
    expected_counts = [1, 2, 2, 2, 2, 2, 2, 2, 2, 2, 3, 3, 3, 3, 3, 3, 4, 4, 4, 4]
    expected_levels = [1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5]
    for level in range(1, 21):
        total, levels = _slot_summary(dnd5e.spell_slots_for("warlock", level))
        assert total == expected_counts[level - 1], f"warlock level {level}: {total} slots"
        assert max(levels) == expected_levels[level - 1], f"warlock level {level}: {levels}"

    # Pact magic returns on a SHORT rest; ordinary wizards do not regain slots.
    warlock_slots = dnd5e.spell_slots_for("warlock", 5)
    total, levels = _slot_summary(warlock_slots)
    assert total == 2 and max(levels) == 3
    warlock_actor = CharacterState(
        actor_id="player",
        name="邪术师",
        ruleset="dnd5e",
        class_name="warlock",
        level=5,
        hp=20,
        max_hp=20,
        hit_dice_remaining=5,
        max_spell_slots={str(k): int(v) for k, v in warlock_slots.items()},
        spell_slots={str(k): 0 for k in warlock_slots},
    )
    result = dnd5e.short_rest(warlock_actor, hit_dice=0, seed=3)
    assert isinstance(result, dict)
    assert _slot_summary(warlock_actor.spell_slots)[0] == 2

    wizard_slots = dnd5e.spell_slots_for("wizard", 5)
    wizard_actor = CharacterState(
        actor_id="player",
        name="法师",
        ruleset="dnd5e",
        class_name="wizard",
        level=5,
        hp=20,
        max_hp=20,
        hit_dice_remaining=5,
        max_spell_slots={str(k): int(v) for k, v in wizard_slots.items()},
        spell_slots={str(k): 0 for k in wizard_slots},
    )
    dnd5e.short_rest(wizard_actor, hit_dice=0, seed=3)
    assert _slot_summary(wizard_actor.spell_slots)[0] == 0


def test_dnd_new_classes_and_subraces_are_playable():
    classes = {_class_id(record): record for record in srd_data.list_dnd_classes()}
    expectations = {
        "druid": (8, "WIS"),
        "monk": (8, None),
        "barbarian": (12, None),
    }
    for class_id, (hit_die, ability) in expectations.items():
        assert class_id in classes
        record = classes[class_id]
        assert int(_field(record, "hit_die", default=0)) == hit_die
        assert _class_casting_ability(record) == ability
        sheet = _derive_dnd(class_id=class_id)
        assert _normalize_id(sheet.get("class_id")) == class_id
        assert int(sheet.get("hit_die") or 0) == hit_die
        if ability:
            assert sheet.get("spellcasting_ability") == ability
        else:
            assert not sheet.get("spellcasting_ability")

    assert len(srd_data.list_dnd_subraces()) == 4
    subrace_ids = {_class_id(record) for record in srd_data.list_dnd_subraces()}
    assert len(subrace_ids) == 4
    assert srd_data.list_dnd_races()


def test_dnd_racial_speeds_are_exact():
    races = {_class_id(record): record for record in srd_data.list_dnd_races()}
    assert set(races) == set(DND_RACE_SPEEDS), sorted(races)
    for race_id, expected in DND_RACE_SPEEDS.items():
        assert int(_field(races[race_id], "speed", default=0)) == expected, race_id
    for race_id in ("halfling", "gnome"):
        assert int(_derive_dnd(race=race_id)["speed"]) == 25


def test_dnd_condition_modifiers_attack_action_and_invisible():
    def flags(*conditions: str) -> set[str]:
        return _modifier_flags(dnd5e.condition_modifiers(list(conditions)))

    for condition in ("poisoned", "frightened", "blinded", "prone", "restrained"):
        assert _has_disadvantage(flags(condition)), (condition, flags(condition))
    for condition in ("paralyzed", "stunned", "unconscious", "incapacitated"):
        assert _has_action_lock(flags(condition)), (condition, flags(condition))
    assert _has_advantage(flags("invisible")), flags("invisible")
    assert not _has_disadvantage(flags())


def test_executor_casts_official_only_srd_spell_for_valid_class():
    from app.rules.executor import RulesExecutor

    executor = RulesExecutor() if callable(RulesExecutor) else RulesExecutor
    state = SessionState(
        session_id="dnd_rules",
        module_id="dnd_rules",
        ruleset="dnd5e",
        current_room_id="dock",
        player=CharacterState(
            actor_id="player",
            name="酸液法师",
            ruleset="dnd5e",
            class_name="wizard",
            level=3,
            zone="near",
            attributes={"STR": 8, "DEX": 13, "CON": 14, "INT": 16, "WIS": 12, "CHA": 10},
            hp=18,
            max_hp=18,
            ac=12,
            spell_slots={"2": 1},
            max_spell_slots={"2": 2},
            known_spells=["acid-arrow"],
        ),
        npcs={
            "goblin": NPCState(
                actor_id="goblin",
                npc_id="goblin",
                name="哥布林",
                zone="near",
                hp=20,
                max_hp=20,
                ac=12,
            )
        },
    )
    cast = executor.execute(
        state,
        {
            "op": "cast_srd_spell",
            "actor_id": "player",
            "params": {
                "caster_id": "player",
                "spell_id": "acid-arrow",
                "slot_level": 2,
                "target_ids": ["goblin"],
            },
        },
        module={},
        turn_number=1,
        seed=11,
    )
    assert cast.success is True, cast.error
    assert _normalize_id(_field(cast.state_delta, "spell_id")) == "acid_arrow"
    assert int(cast.state_delta.get("slot_level") or 0) == 2
    assert int(state.player.spell_slots.get("2") or 0) == 0

    fighter = SessionState(
        session_id="dnd_fighter",
        module_id="dnd_fighter",
        ruleset="dnd5e",
        current_room_id="dock",
        player=CharacterState(
            actor_id="player",
            name="战士",
            ruleset="dnd5e",
            class_name="fighter",
            level=3,
            zone="near",
            attributes={"STR": 16, "DEX": 12, "CON": 14, "INT": 10, "WIS": 10, "CHA": 10},
            hp=24,
            max_hp=24,
            spell_slots={"2": 1},
            max_spell_slots={"2": 1},
        ),
        npcs={"goblin": NPCState(actor_id="goblin", npc_id="goblin", zone="near")},
    )
    blocked = executor.execute(
        fighter,
        {
            "op": "cast_srd_spell",
            "actor_id": "player",
            "params": {"spell_id": "acid-arrow", "slot_level": 2, "target_ids": ["goblin"]},
        },
        module={},
        turn_number=1,
        seed=11,
    )
    assert blocked.success is False

    applied = executor.execute(
        state,
        {"op": "apply_condition", "params": {"target_id": "player", "condition": "poisoned"}},
        module={},
    )
    assert applied.success is True, applied.error
    assert any(
        str(getattr(condition, "condition", "")) == "poisoned"
        for condition in state.player.conditions
    )


# ---------------------------------------------------------------------------
# CoC 7e: compendium, damage, opposed combat, firearms and madness
# ---------------------------------------------------------------------------


def test_coc_compendium_counts_and_public_accessors():
    compendium = coc7e.get_compendium()
    skills = coc7e.list_coc_skills()
    occupations = coc7e.list_coc_occupations()
    weapons = coc7e.list_coc_weapons()
    armor = srd_data.list_coc_armor()
    assert isinstance(compendium, (dict, list)) and compendium

    assert len(occupations) >= 60, len(occupations)
    assert len(skills) >= 55, len(skills)
    assert len(weapons) >= 40, len(weapons)
    assert len(armor) >= 5, len(armor)

    if isinstance(compendium, dict):
        for key, accessor_count in (
            ("skills", len(skills)),
            ("occupations", len(occupations)),
            ("weapons", len(weapons)),
        ):
            entries = _list_field(compendium, key)
            assert entries, f"compendium missing {key}"
            assert len(entries) == accessor_count

    skill_names = {str(_field(entry, "name", "name_en") or "") for entry in skills}
    assert "侦查" in skill_names or any(_field(entry, "name_en") == "Spot Hidden" for entry in skills)
    occupation_names = {
        str(_field(entry, "name", "name_en", "occupation_id") or "") for entry in occupations
    }
    assert any("私家侦探" in name or "Private Investigator" in name for name in occupation_names)
    weapon_names = {str(_field(entry, "name", "name_en", "id") or "") for entry in weapons}
    assert any("匕首" in name or "Dagger" in name for name in weapon_names)
    armor_names = {str(_field(entry, "name", "name_en", "id") or "") for entry in armor}
    assert any("防弹背心" in name or "Vest" in name for name in armor_names), armor_names


def test_coc_full_armor_madness_and_mythos_reference_are_searchable():
    compendium = coc7e.get_compendium()
    realtime = compendium.get("realtime_madness_1d10") or []
    summary = compendium.get("summary_madness_1d10") or []
    phobias = compendium.get("phobias") or []
    manias = compendium.get("manias") or []
    assert len(realtime) == 10, realtime
    assert len(summary) == 10, summary
    assert len(phobias) >= 30, len(phobias)
    assert len(manias) >= 30, len(manias)

    for query, expected_category in (
        ("防弹背心", "armor"),
        ("幽闭恐惧", "madness"),
        ("纵火癖", "madness"),
        ("死灵之书", "rule"),
    ):
        results = srd_data.search_rules(query, ruleset="coc7e", category="all", limit=10)
        assert results, f"no CoC hits for {query!r}"
        assert any(str(item.get("category")) == expected_category for item in results), query
        assert query in _blob(results), query

    coverage = srd_data.get_rulebook_coverage_stats()["coc7e"]
    assert int(coverage.get("rule_sections", 0)) == 15, coverage
    assert int(coverage.get("armor", 0)) >= 5, coverage
    assert int(coverage.get("phobias", 0)) >= 30, coverage
    assert int(coverage.get("manias", 0)) >= 30, coverage
    assert int(coverage.get("total_entries", 0)) >= 300, coverage


def _fresh_coc_character(hp: int, max_hp: int) -> CharacterState:
    return CharacterState(
        actor_id="investigator",
        name="调查员",
        ruleset="coc7e",
        attributes={"STR": 55, "CON": 60, "SIZ": 55, "DEX": 60, "POW": 55, "INT": 65, "EDU": 70},
        hp=hp,
        max_hp=max_hp,
        san=55,
        max_san=55,
    )


def test_coc_damage_armor_and_major_wound():
    character = _fresh_coc_character(12, 12)
    result = coc7e.apply_coc_damage(character, 5, armor=2)
    assert _effective_damage(result, 12, character) == 3
    assert _hp_after(result, character) == 9
    assert _flag(result, "major_wound", "major_wound_triggered", "is_major_wound") is False
    assert _flag(result, "dying", "is_dying") is False
    assert _flag(result, "instant_death", "instant_death_triggered") is False

    # Effective damage exactly half of max HP triggers a major wound.
    major_character = _fresh_coc_character(12, 12)
    major = coc7e.apply_coc_damage(major_character, 6, armor=0)
    assert _effective_damage(major, 12, major_character) == 6
    assert _hp_after(major, major_character) == 6
    assert _flag(major, "major_wound", "major_wound_triggered", "is_major_wound") is True

    # Armor can push the hit below the major-wound threshold.
    armored_character = _fresh_coc_character(12, 12)
    armored = coc7e.apply_coc_damage(armored_character, 8, armor=3)
    assert _effective_damage(armored, 12, armored_character) == 5
    assert _flag(armored, "major_wound", "major_wound_triggered", "is_major_wound") is False


def test_coc_damage_dying_instant_death_and_impale():
    dying_character = _fresh_coc_character(5, 12)
    dying = coc7e.apply_coc_damage(dying_character, 5, armor=0)
    assert _hp_after(dying, dying_character) == 0
    assert _flag(dying, "dying", "is_dying") is True
    assert _flag(dying, "instant_death", "instant_death_triggered", "dead") is False

    dead_character = _fresh_coc_character(12, 12)
    instant = coc7e.apply_coc_damage(dead_character, 12, armor=0)
    assert _hp_after(instant, dead_character) == 0
    assert _flag(instant, "instant_death", "instant_death_triggered", "dead") is True
    assert _flag(instant, "dying", "is_dying") is False

    impale_character = _fresh_coc_character(30, 30)
    impaled = coc7e.apply_coc_damage(impale_character, 4, armor=0, impale=True)
    assert _effective_damage(impaled, 30, impale_character) == 8

    # When the weapon's maximum damage is supplied, the impale adds that value
    # instead of blindly doubling the raw roll (4 + 3, not 4 * 2).
    maxed_character = _fresh_coc_character(30, 30)
    maxed = coc7e.apply_coc_damage(
        maxed_character, 4, armor=0, impale=True, weapon_max_damage=3
    )
    assert _effective_damage(maxed, 30, maxed_character) == 7


def test_coc_opposed_combat_fight_back_dodge_and_outnumbering():
    attacker_wins = _make_coc_roll(15, 60)
    defender_fails = _make_coc_roll(85, 50)

    fight_back = coc7e.resolve_coc_opposed_combat(
        attacker_wins, defender_fails, defense_mode="fight_back"
    )
    assert str(_field(fight_back, "winner")).lower() == "attacker"
    assert _flag(fight_back, "damage_eligible", "attacker_damage_eligible") is True

    attacker_fails = _make_coc_roll(70, 50)
    defender_wins = _make_coc_roll(20, 50)
    counter = coc7e.resolve_coc_opposed_combat(
        attacker_fails, defender_wins, defense_mode="fight_back"
    )
    assert str(_field(counter, "winner")).lower() == "defender"

    dodge = coc7e.resolve_coc_opposed_combat(
        attacker_fails, defender_wins, defense_mode="dodge"
    )
    assert str(_field(dodge, "winner")).lower() == "defender"
    assert _flag(dodge, "damage_eligible", "attacker_damage_eligible") is False

    outnumbered = coc7e.resolve_coc_opposed_combat(
        attacker_wins, defender_fails, defense_mode="fight_back", outnumbering_bonus=True
    )
    assert str(_field(outnumbered, "winner")).lower() == "attacker"
    assert _flag(outnumbered, "damage_eligible", "attacker_damage_eligible") is True


def test_coc_firearm_malfunction_threshold():
    def malfunctioned(roll: int, malfunction: int = 100) -> bool:
        result = coc7e.check_firearm_malfunction(roll, malfunction=malfunction)
        return _flag(result, "malfunctioned", "is_malfunction", "malfunction", "jammed")

    assert malfunctioned(95, 95) is True
    assert malfunctioned(96, 95) is True
    assert malfunctioned(94, 95) is False
    assert malfunctioned(100) is True
    assert malfunctioned(99) is False
    assert malfunctioned(0, 1) is False


def test_coc_madness_realtime_and_summary_entries():
    realtime = coc7e.resolve_coc_madness(
        6,
        current_san=50,
        daily_san_loss=6,
        day_start_san=50,
        mode="realtime",
        rng=_FixedRng(7),
    )
    assert _flag(realtime, "temporary_madness", "is_temporary_madness") is True
    assert _madness_roll(realtime) == 7

    summary = coc7e.resolve_coc_madness(
        6,
        current_san=50,
        daily_san_loss=6,
        day_start_san=50,
        mode="summary",
        rng=_FixedRng(3),
    )
    assert _flag(summary, "temporary_madness", "is_temporary_madness") is True
    assert _madness_roll(summary) == 3

    # 5+ sanity loss in one go is the temporary-madness threshold.
    edge = coc7e.resolve_coc_madness(
        5,
        current_san=50,
        daily_san_loss=5,
        day_start_san=50,
        mode="realtime",
        rng=_FixedRng(1),
    )
    assert _flag(edge, "temporary_madness", "is_temporary_madness") is True

    below = coc7e.resolve_coc_madness(
        4,
        current_san=50,
        daily_san_loss=4,
        day_start_san=50,
        mode="realtime",
        rng=_FixedRng(9),
    )
    assert _flag(below, "temporary_madness", "is_temporary_madness") is False

    # Identical RNG values are fully deterministic.
    again = coc7e.resolve_coc_madness(
        6,
        current_san=50,
        daily_san_loss=6,
        day_start_san=50,
        mode="summary",
        rng=_FixedRng(3),
    )
    assert _madness_roll(again) == _madness_roll(summary)


def test_coc_madness_indefinite_insanity_and_mythos_max_san():
    indefinite = coc7e.resolve_coc_madness(
        10,
        current_san=40,
        daily_san_loss=10,
        day_start_san=50,
        mode="summary",
        rng=_FixedRng(2),
    )
    assert _flag(indefinite, "indefinite_insanity", "is_indefinite_insanity", "indefinite") is True

    below = coc7e.resolve_coc_madness(
        9,
        current_san=41,
        daily_san_loss=9,
        day_start_san=50,
        mode="summary",
        rng=_FixedRng(2),
    )
    assert _flag(below, "indefinite_insanity", "is_indefinite_insanity", "indefinite") is False

    mythos = coc7e.resolve_coc_madness(
        0,
        current_san=50,
        daily_san_loss=0,
        day_start_san=50,
        mode="summary",
        rng=_FixedRng(1),
        mythos_skill=20,
    )
    assert int(_value_of(mythos, "max_san", "new_max_san", "max_sanity")) == 79

    mundane = coc7e.resolve_coc_madness(
        0,
        current_san=50,
        daily_san_loss=0,
        day_start_san=50,
        mode="summary",
        rng=_FixedRng(1),
        mythos_skill=0,
    )
    assert int(_value_of(mundane, "max_san", "new_max_san", "max_sanity")) == 99


# ---------------------------------------------------------------------------
# Public rulebook API
# ---------------------------------------------------------------------------


async def _api_search(
    client: Any, query: str, *, ruleset: str = "coc7e", limit: int = 50
) -> list[dict[str, Any]]:
    response = await client.get(
        "/api/v1/rules/search",
        params={"ruleset": ruleset, "q": query, "category": "all", "limit": limit},
    )
    assert response.status_code == 200, response.text
    return unwrap_list(response.json(), "results")


async def _api_shelf(client: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    response = await client.get("/api/v1/rulebooks")
    assert response.status_code == 200, response.text
    data = response.json()
    return data, unwrap_list(data, "rulebooks")


def _cites_title(result: Any, title: str) -> bool:
    return title in str(_field(result, "source_book", "source") or "")


async def _import_rulebook(
    client: Any,
    *,
    filename: str,
    content: bytes,
    mime: str,
    ruleset: str,
    title: str,
) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/rulebooks/import",
        files={"file": (filename, content, mime)},
        data={"ruleset": ruleset, "title": title},
    )
    assert response.status_code in (200, 201), response.text
    payload = response.json()
    assert str(payload.get("title") or "") == title, payload
    assert str(payload.get("ruleset") or "").lower() == ruleset, payload
    for key in ("rulebook_id", "page_count", "chunk_count", "sample_chapters"):
        assert key in payload, f"import response missing {key}: {payload}"
    assert str(payload.get("rulebook_id") or "").strip()
    assert int(payload.get("page_count") or 0) >= 1
    assert int(payload.get("chunk_count") or 0) >= 1
    assert isinstance(payload.get("sample_chapters"), list)
    return payload


async def _delete_quietly(client: Any, rulebook_id: str) -> None:
    try:
        await client.delete(f"/api/v1/rulebooks/{rulebook_id}")
    except Exception:
        pass


@pytest.mark.asyncio
async def test_api_catalog_endpoint_returns_complete_builders(client):
    dnd_response = await client.get("/api/v1/rules/catalog", params={"ruleset": "dnd5e"})
    assert dnd_response.status_code == 200, dnd_response.text
    dnd = dnd_response.json()
    assert len(_list_field(dnd, "classes")) == 12
    assert len(_list_field(dnd, "races")) == 9
    assert len(_list_field(dnd, "spells")) == 319

    coc_response = await client.get("/api/v1/rules/catalog", params={"ruleset": "coc7e"})
    assert coc_response.status_code == 200, coc_response.text
    coc = coc_response.json()
    assert len(_list_field(coc, "occupations")) >= 60
    assert len(_list_field(coc, "skills")) >= 60
    assert len(_list_field(coc, "weapons")) >= 40
    assert len(_list_field(coc, "armor")) >= 5
    assert len(_list_field(coc, "rule_sections")) == 15
    assert len(_list_field(coc, "realtime_madness_1d10")) == 10
    assert len(_list_field(coc, "summary_madness_1d10")) == 10


@pytest.mark.asyncio
async def test_api_rulebooks_shelf_has_builtins_and_delete_rules(client):
    data, books = await _api_shelf(client)
    assert isinstance(books, list) and books
    assert int(_field(data, "count", default=-1)) == len(books)
    coverage = _field(data, "coverage")
    assert coverage not in (None, {}), data
    dnd_coverage = _coverage_entry(coverage, "dnd5e")
    assert int(_field(dnd_coverage, "total_entries", "total", "entries", default=0)) == 2317

    by_id = {str(_field(book, "rulebook_id", "id") or ""): book for book in books}
    for rulebook_id, ruleset in (
        ("builtin_dnd5e_srd", "dnd5e"),
        ("builtin_coc7e", "coc7e"),
    ):
        assert rulebook_id in by_id, sorted(by_id)
        book = by_id[rulebook_id]
        assert bool(_field(book, "builtin", "is_builtin", default=False)) is True
        assert str(_field(book, "ruleset", default="") or "").lower() == ruleset

    builtin_delete = await client.delete("/api/v1/rulebooks/builtin_dnd5e_srd")
    assert builtin_delete.status_code == 403, builtin_delete.text
    missing_delete = await client.delete("/api/v1/rulebooks/does-not-exist")
    assert missing_delete.status_code == 404, missing_delete.text


@pytest.mark.asyncio
async def test_custom_markdown_rulebook_end_to_end(client, app):
    token = _uid("MD")
    title = f"守秘人码头手记 {token}"
    content = (
        f"# 第七码头 {token}\n\n"
        "## Chapter 1: The Drowned Dock\n\n"
        f"{token} 守秘人裁定：在第七码头进行侦查检定时可获得奖励骰。\n\n"
        "### 寡不敌众\n\n当调查员被包围时，守秘人应给予包围方一个奖励骰。"
        "重伤之后必须先处理伤口。\n"
    )
    rulebook_id: str | None = None
    try:
        payload = await _import_rulebook(
            client,
            filename=f"{token}.md",
            content=content.encode("utf-8"),
            mime="text/markdown",
            ruleset="coc7e",
            title=title,
        )
        rulebook_id = str(payload["rulebook_id"])

        _, books = await _api_shelf(client)
        imported = [
            book for book in books if str(_field(book, "rulebook_id", "id") or "") == rulebook_id
        ]
        assert imported, books
        assert str(imported[0].get("title")) == title
        assert str(imported[0].get("ruleset")) == "coc7e"

        results = await _api_search(client, token, limit=50)
        matches = [result for result in results if _cites_title(result, title)]
        assert matches, f"custom chunk not searchable: {results}"
        assert any(token in _text(result) for result in matches)

        snippets = app.state.pipeline._rules_snippets(token, "coc7e")
        assert snippets, "pipeline returned no snippets for a custom chunk"
        assert len(snippets) <= 5
        custom_snippets = [snippet for snippet in snippets if token in _text(snippet)]
        assert custom_snippets, snippets
        assert any(
            str(_field(snippet, "source_book", "source") or "") == title
            for snippet in custom_snippets
        ), custom_snippets
        assert all("page_num" in snippet for snippet in custom_snippets), custom_snippets

        from app.harness.referee import Referee

        normalized = Referee(None)._normalize_snippets(
            [
                {
                    "title": "第七码头",
                    "text": f"{token} 守秘人裁定",
                    "source_book": title,
                    "page_num": 1,
                }
            ]
        )
        joined = _text(normalized)
        assert "[来源:" in joined, normalized
        assert title in joined, normalized

        deleted = await client.delete(f"/api/v1/rulebooks/{rulebook_id}")
        assert deleted.status_code == 200, deleted.text
        rulebook_id = None

        after = await _api_search(client, token, limit=50)
        assert not any(_cites_title(result, title) for result in after), after
        _, remaining = await _api_shelf(client)
        assert not any(
            str(_field(book, "rulebook_id", "id") or "") == str(payload["rulebook_id"])
            for book in remaining
        )
    finally:
        if rulebook_id:
            await _delete_quietly(client, rulebook_id)


@pytest.mark.asyncio
async def test_custom_txt_rulebook_end_to_end(client, app):
    token = _uid("TXT")
    title = f"Custom SRD Notes {token}"
    content = (
        "Chapter 1: The Salt Vault\n\n"
        f"{token} spell check: investigators who prepare a ward gain a bonus die "
        "when they defend the vault.\n"
        f"The keeper ruling for {token} also covers short rest recovery."
    )
    rulebook_id: str | None = None
    try:
        payload = await _import_rulebook(
            client,
            filename=f"{token}.txt",
            content=content.encode("utf-8"),
            mime="text/plain",
            ruleset="dnd5e",
            title=title,
        )
        rulebook_id = str(payload["rulebook_id"])

        results = await _api_search(client, token, ruleset="dnd5e", limit=50)
        matches = [result for result in results if _cites_title(result, title)]
        assert matches, f"txt custom chunk not searchable: {results}"
        assert any(token in _text(result) for result in matches)

        snippets = app.state.pipeline._rules_snippets(token, "dnd5e")
        assert snippets
        custom_snippets = [snippet for snippet in snippets if token in _text(snippet)]
        assert custom_snippets, snippets
        assert any(
            str(_field(snippet, "source_book", "source") or "") == title
            for snippet in custom_snippets
        ), custom_snippets

        deleted = await client.delete(f"/api/v1/rulebooks/{rulebook_id}")
        assert deleted.status_code == 200, deleted.text
        rulebook_id = None
        after = await _api_search(client, token, ruleset="dnd5e", limit=50)
        assert not any(_cites_title(result, title) for result in after), after
    finally:
        if rulebook_id:
            await _delete_quietly(client, rulebook_id)


@pytest.mark.asyncio
async def test_custom_pdf_rulebook_import_reports_real_page_numbers(client):
    from pypdf import PdfReader

    token = _uid("PDF")
    title = f"PDF Keeper Notes {token}"
    pdf_bytes = _make_pdf(
        [
            "Chapter 1: The Drowned Dock",
            token,
            "Keeper ruling: investigators gain a bonus die at the dock.",
            "Investigator checks made in the fog are hard, and firearms may malfunction.",
            "The keeper should describe the tide, the bells, and the salt-stained ropes.",
            "Outnumbered investigators may spend luck before the opposed roll is resolved.",
            "Chapter 2: Midnight Rites",
            "The bell tolls and the tide rises while the congregation chants in unison.",
        ]
    )
    reader = PdfReader(io.BytesIO(pdf_bytes))
    assert len(reader.pages) == 1
    extracted = reader.pages[0].extract_text() or ""
    assert token in extracted
    assert "Chapter 1" in extracted

    rulebook_id: str | None = None
    try:
        payload = await _import_rulebook(
            client,
            filename=f"{token}.pdf",
            content=pdf_bytes,
            mime="application/pdf",
            ruleset="coc7e",
            title=title,
        )
        rulebook_id = str(payload["rulebook_id"])
        assert int(payload["page_count"]) >= 1
        chapters = [str(chapter) for chapter in payload.get("sample_chapters") or []]
        assert any("Chapter 1" in chapter for chapter in chapters), payload

        results = await _api_search(client, token, limit=50)
        matches = [result for result in results if _cites_title(result, title)]
        assert matches, f"pdf custom chunk not searchable: {results}"
        assert any(
            int(_field(result, "page_num", default=0) or 0) == 1 for result in matches
        ), matches
        assert any(token in _text(result) for result in matches)

        deleted = await client.delete(f"/api/v1/rulebooks/{rulebook_id}")
        assert deleted.status_code == 200, deleted.text
        rulebook_id = None
        after = await _api_search(client, token, limit=50)
        assert not any(_cites_title(result, title) for result in after), after
    finally:
        if rulebook_id:
            await _delete_quietly(client, rulebook_id)


# ---------------------------------------------------------------------------
# Static frontend contract (no browser, no JS execution)
# ---------------------------------------------------------------------------


def test_frontend_rulebook_and_builder_static_contract():
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    script = (WEB_DIR / "api.js").read_text(encoding="utf-8")

    required_ids = (
        "modal-rulebook",
        "rulebook-dropzone",
        "rulebook-import-file",
        "rulebook-import-ruleset",
        "rulebook-import-title",
        "btn-rulebook-import",
        "btn-rulebook-library",
        "dnd-spell-search",
        "dnd-spell-level-filter",
        "dnd-spell-availability",
        "coc-occupation-search",
    )
    for element_id in required_ids:
        assert re.search(rf'id\s*=\s*["\']{re.escape(element_id)}["\']', html), element_id
    assert html.count("data-rulebook-tab") >= 3
    assert "modal-rulebook" in html and "rulebook-import" in html

    for name in (
        "listRulebooks",
        "importRulebook",
        "deleteRulebook",
        "getRulesCatalog",
        "searchRules",
    ):
        assert name in script, name
    for endpoint in ("/rulebooks/import", "/rules/catalog", "/rules/search"):
        assert endpoint in script, endpoint
    assert "export default api" in script
