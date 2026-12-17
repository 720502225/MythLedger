"""Deterministic rules-engine tests for D&D 5e and CoC 7e.

Only public rules APIs are exercised: ``derive_character``/``get_catalog``,
the documented dice helpers, CoC/D&D calculator helpers, and the 14-op
``RulesExecutor``. No network, no LLM, fixed seeds everywhere.
"""

from __future__ import annotations

import pytest

from app.rules import coc7e, derive_character, dnd5e, get_catalog
from app.rules.dice import coc_tier, roll_d20_dnd, roll_d100_coc, roll_dice, roll_expression
from app.rules.models import (
    CharacterState,
    CompanionState,
    InventoryItem,
    NPCState,
    SessionState,
)
from app.rules.srd_data import get_spell, search_srd

DND_ATTRS = {"STR": 8, "DEX": 13, "CON": 14, "INT": 10, "WIS": 12, "CHA": 15}
STANDARD_ATTRS = {"STR": 15, "DEX": 14, "CON": 13, "INT": 12, "WIS": 10, "CHA": 8}

EXPECTED_DND_SKILLS = {
    "Athletics": "STR",
    "Acrobatics": "DEX",
    "Sleight of Hand": "DEX",
    "Stealth": "DEX",
    "Arcana": "INT",
    "History": "INT",
    "Investigation": "INT",
    "Nature": "INT",
    "Religion": "INT",
    "Animal Handling": "WIS",
    "Insight": "WIS",
    "Medicine": "WIS",
    "Perception": "WIS",
    "Survival": "WIS",
    "Deception": "CHA",
    "Intimidation": "CHA",
    "Performance": "CHA",
    "Persuasion": "CHA",
}

DND_DERIVE_BASE = {
    "name": "术士测试",
    "class_id": "sorcerer",
    "race": "human",
    "level": 1,
    "attributes": DND_ATTRS,
    "known_spells": ["fire_bolt", "magic_missile"],
}


def _execute(state, op, module=None):
    from app.rules.executor import RulesExecutor

    executor = RulesExecutor() if callable(RulesExecutor) else RulesExecutor
    return executor.execute(state, op, module=module, turn_number=1, seed=7)


# ---------------------------------------------------------------------------
# D&D 5e: point buy, catalog, skills, casting ability, races
# ---------------------------------------------------------------------------


def test_point_buy_accepts_standard_array_and_rejects_overspend():
    valid = dnd5e.validate_point_buy(STANDARD_ATTRS)
    assert valid["valid"] is True
    assert valid["total_cost"] == 27
    assert valid["remaining"] == 0

    over = {key: 15 for key in ("STR", "DEX", "CON", "INT", "WIS", "CHA")}
    invalid = dnd5e.validate_point_buy(over)
    assert invalid["valid"] is False
    assert invalid["total_cost"] == 54
    assert invalid["remaining"] == -27

    out_of_range = dnd5e.validate_point_buy({"STR": 7, "DEX": 16, "CON": 10, "INT": 10, "WIS": 10, "CHA": 10})
    assert out_of_range["valid"] is False
    assert out_of_range["errors"]

    sheet = derive_character("dnd5e", {**DND_DERIVE_BASE, "attributes": dict(STANDARD_ATTRS)})
    assert sheet["ruleset"] == "dnd5e"
    assert sheet["attributes"] == STANDARD_ATTRS
    assert sheet["point_buy"]["total_cost"] == 27
    assert sheet["point_buy"]["valid"] is True


def test_catalog_contains_authentic_18_skills_and_spells():
    catalog = get_catalog("dnd5e")
    assert catalog["ruleset"] == "dnd5e"
    mapping = {entry["name"]: entry["ability"] for entry in catalog["skills"]}
    assert mapping == EXPECTED_DND_SKILLS
    assert len(mapping) == 18

    spells = catalog["spells"]
    assert len(spells) >= 35
    ids = {spell["id"] for spell in spells}
    for expected in (
        "fireball",
        "magic_missile",
        "shield",
        "invisibility",
        "cure_wounds",
        "bless",
        "hold_person",
        "counterspell",
        "revivify",
    ):
        assert expected in ids
    fireball = get_spell("fireball")
    assert fireball is not None
    assert fireball["level"] == 3
    assert fireball["damage_dice"] == "8d6"
    assert fireball["save_ability"] == "DEX"
    assert fireball["attack_type"] == "save"
    missile = get_spell("magic_missile")
    assert missile is not None and missile["level"] == 1
    assert missile["attack_type"] in {"auto", "attack"}

    # BM25 lookup is deterministic and non-empty for a known mechanic.
    hits = search_srd("fireball", ruleset="dnd5e", top_k=3)
    assert hits


def test_class_spellcasting_ability_mapping():
    catalog = get_catalog("dnd5e")
    classes = {entry["id"]: entry for entry in catalog["classes"]}
    assert classes["sorcerer"]["spellcasting_ability"] == "CHA"
    assert classes["wizard"]["spellcasting_ability"] == "INT"
    assert classes["cleric"]["spellcasting_ability"] == "WIS"
    assert classes["paladin"]["spellcasting_ability"] == "CHA"
    assert not classes["fighter"].get("spellcasting_ability")
    assert not classes["rogue"].get("spellcasting_ability")

    for class_id, ability in (
        ("sorcerer", "CHA"),
        ("wizard", "INT"),
        ("cleric", "WIS"),
        ("paladin", "CHA"),
    ):
        sheet = derive_character(
            "dnd5e",
            {
                **DND_DERIVE_BASE,
                "class_id": class_id,
                "class_name": class_id,
                "known_spells": ["fire_bolt"],
            },
        )
        assert sheet["spellcasting_ability"] == ability
        expected_mod = dnd5e.ability_modifier(sheet["attributes"][ability])
        assert sheet["spell_save_dc"] == 8 + sheet["proficiency_bonus"] + expected_mod


def test_racial_speeds_and_derive_speed():
    catalog = get_catalog("dnd5e")
    races = {entry["id"]: entry for entry in catalog["races"]}
    assert races["dwarf"]["speed"] == 25
    assert races["halfling"]["speed"] == 25
    assert races["elf"]["speed"] == 30
    assert races["human"]["speed"] == 30
    assert races["tiefling"]["speed"] == 30

    for race, speed in (("dwarf", 25), ("elf", 30), ("human", 30), ("halfling", 25)):
        sheet = derive_character("dnd5e", {**DND_DERIVE_BASE, "race": race})
        assert sheet["speed"] == speed
        assert sheet["racial_speed"] == speed


def test_armor_class_light_medium_heavy_and_shield():
    dex_mod = 3
    light = dnd5e.calculate_ac(dex_mod, "leather_armor")
    assert light["ac"] == 14  # 11 + full DEX
    assert light["armor_type"] == "light"

    medium = dnd5e.calculate_ac(dex_mod, "chain_shirt")
    assert medium["ac"] == 15  # 13 + DEX capped at +2
    assert medium["dex_applied"] == 2

    heavy = dnd5e.calculate_ac(dex_mod, "chain_mail")
    assert heavy["ac"] == 16  # no DEX
    assert heavy["dex_applied"] == 0

    shielded = dnd5e.calculate_ac(dex_mod, "leather_armor", shield=True)
    assert shielded["ac"] == 16
    assert shielded["shield"] is True

    # The derive endpoint also understands equipment lists and explicit AC.
    sheet = derive_character(
        "dnd5e",
        {
            **DND_DERIVE_BASE,
            "attributes": {**DND_ATTRS, "DEX": 16},
            "equipment": ["leather_armor", "shield"],
        },
    )
    assert sheet["ac"] == 11 + 3 + 2
    assert sheet["ac_breakdown"]["shield"] is True


def test_concentration_dc_short_and_long_rest():
    assert dnd5e.concentration_dc(0) == 10
    assert dnd5e.concentration_dc(20) == 10
    assert dnd5e.concentration_dc(22) == 11
    assert dnd5e.concentration_dc(41) == 20

    fighter = CharacterState(
        actor_id="player",
        name="测试战士",
        ruleset="dnd5e",
        class_name="fighter",
        level=4,
        attributes={"STR": 16, "DEX": 12, "CON": 14, "INT": 8, "WIS": 10, "CHA": 10},
        hp=3,
        max_hp=36,
        hit_dice_remaining=4,
        max_class_resource=2,
        class_resource=0,
    )
    result = dnd5e.short_rest(fighter, hit_dice=2, seed=3)
    assert result["hit_dice_spent"] == 2
    assert result["hit_dice_remaining"] == 2
    assert fighter.hp > 3
    assert fighter.hp <= 36
    assert fighter.class_resource == 2

    wizard = CharacterState(
        actor_id="player",
        name="测试法师",
        ruleset="dnd5e",
        class_name="wizard",
        level=3,
        hp=1,
        max_hp=18,
        hit_dice_remaining=0,
        max_spell_slots={"1": 3, "2": 2},
        spell_slots={"1": 0, "2": 0},
        death_saves_success=1,
        death_saves_failure=2,
        conditions=[{"condition": "中毒"}],
        status="unconscious",
    )
    long_result = dnd5e.long_rest(wizard)
    assert long_result["hp"] == 18
    assert wizard.hp == 18
    assert wizard.spell_slots == {"1": 3, "2": 2}
    assert wizard.death_saves_failure == 0
    assert wizard.status == "alive"


def test_death_saves_and_zone_combat():
    assert dnd5e.death_save_outcome(20)["success"] is True
    assert dnd5e.death_save_outcome(20)["critical_success"] is True
    one = dnd5e.death_save_outcome(1)
    assert one["failures"] == 2 and one["critical_failure"] is True
    assert dnd5e.death_save_outcome(10)["success"] is True
    assert dnd5e.death_save_outcome(9)["failures"] == 1

    actor = CharacterState(
        name="濒死者", ruleset="dnd5e", hp=0, max_hp=12, status="unconscious"
    )
    save = dnd5e.roll_death_save(actor, seed=11)
    assert 1 <= save["roll"] <= 20
    assert save["death_saves_success"] + save["death_saves_failure"] >= 1 or save["roll"] == 20

    assert dnd5e.normalize_zone("贴身") == "melee"
    assert dnd5e.normalize_zone("mid") == "mid"
    assert dnd5e.normalize_zone("远距") == "far"
    assert dnd5e.zone_distance("melee", "mid") == 1
    assert dnd5e.zone_distance("melee", "far") == 2
    assert dnd5e.can_reach("melee", "melee") is True
    assert dnd5e.can_reach("melee", "mid") is False
    assert dnd5e.can_reach("mid", "far", "ranged") is True


def test_dice_helpers_are_deterministic():
    first = roll_dice(2, 6, 3, seed=42)
    second = roll_dice(2, 6, 3, seed=42)
    assert first == second
    assert first["total"] == sum(first["rolls"]) + 3
    expr = roll_expression("2D6+1", seed=9)
    assert len(expr["rolls"]) == 2
    d20 = roll_d20_dnd(modifier=5, advantage="advantage", dc=15, seed=3)
    assert d20["dice_expr"]
    assert d20["rolls"] and len(d20["rolls"]) == 2
    assert d20["total"] == d20["kept"] + 5


# ---------------------------------------------------------------------------
# CoC 7e: tiers, bonus/penalty dice, Luck, Push, SAN, growth
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("roll", "skill", "tier"),
    [
        (1, 65, "critical"),
        (5, 65, "critical"),
        (13, 65, "extreme"),
        (14, 65, "hard"),
        (32, 65, "hard"),
        (33, 65, "regular"),
        (65, 65, "regular"),
        (66, 65, "fail"),
        (100, 65, "fumble"),
        (1, 40, "critical"),
        (5, 40, "extreme"),
        (8, 40, "extreme"),
        (9, 40, "hard"),
        (40, 40, "regular"),
        (41, 40, "fail"),
        (96, 40, "fumble"),
        (100, 40, "fumble"),
    ],
)
def test_coc_tier_thresholds_exact(roll, skill, tier):
    assert coc_tier(roll, skill) == tier


def test_coc_roll_dice_tier_consistency_and_determinism():
    for skill in (40, 65):
        seen = set()
        for seed in range(160):
            result = roll_d100_coc(skill, seed=seed)
            assert result["tier"] == coc_tier(result["total"], skill)
            expected_success = result["tier"] in {"critical", "extreme", "hard", "regular"}
            assert result["success"] is expected_success
            assert len(result["rolls"]) == 1
            seen.add(result["tier"])
            assert roll_d100_coc(skill, seed=seed) == result
        assert {"fail"} & seen or {"fumble"} & seen


def test_coc_bonus_and_penalty_dice_count_and_keep_rule():
    normal = roll_d100_coc(50, bonus_penalty=0, seed=11)
    assert len(normal["rolls"]) == 1

    bonus_one = roll_d100_coc(50, bonus_penalty=1, seed=11)
    bonus_two = roll_d100_coc(50, bonus_penalty=2, seed=11)
    penalty_one = roll_d100_coc(50, bonus_penalty=-1, seed=11)
    penalty_two = roll_d100_coc(50, bonus_penalty=-2, seed=11)

    assert len(bonus_one["rolls"]) == 2
    assert len(bonus_two["rolls"]) == 3
    assert len(penalty_one["rolls"]) == 2
    assert len(penalty_two["rolls"]) == 3
    assert bonus_one["kept"] == min(bonus_one["rolls"])
    assert bonus_two["kept"] == min(bonus_two["rolls"])
    assert penalty_one["kept"] == max(penalty_one["rolls"])
    assert penalty_two["kept"] == max(penalty_two["rolls"])


def test_coc_luck_spend_exact_threshold_and_resolution():
    assert coc7e.luck_spend_cost(70, 65) == 5
    assert coc7e.luck_spend_cost(65, 65) == 0
    assert coc7e.luck_spend_cost(60, 65) == 0

    insufficient = coc7e.luck_spend_eligibility(70, 65, luck=4, tier="fail")
    assert insufficient["eligible"] is False
    assert insufficient["cost"] == 5

    eligible = coc7e.luck_spend_eligibility(70, 65, luck=5, tier="fail")
    assert eligible["eligible"] is True
    assert coc7e.can_spend_luck(70, 65, 5, tier="fail") is True
    assert coc7e.can_spend_luck(70, 65, 4, tier="fail") is False
    assert coc7e.can_spend_luck(100, 10, 99, tier="fumble") is False
    assert coc7e.can_spend_luck(70, 65, 99, tier="fail", is_hidden=True) is False

    character = {"luck": 5}
    spent = coc7e.spend_luck(character, 70, 65, tier="fail")
    assert spent["ok"] is True
    assert spent["spent"] == 5
    assert spent["luck_before"] == 5
    assert spent["luck_after"] == 0
    assert character["luck"] == 0

    too_late = coc7e.spend_luck({"luck": 4}, 70, 65, tier="fail")
    assert too_late["ok"] is False
    assert too_late["spent"] == 0
    assert too_late["luck_after"] == 4


def test_coc_push_pending_reaction_and_push_roll():
    assert coc7e.push_eligible("fail") is True
    assert coc7e.push_eligible("fumble") is False
    assert coc7e.push_eligible("fail", already_pushed=True) is False
    assert coc7e.push_eligible("fail", is_hidden=True) is False

    pending = coc7e.build_pending_reaction(
        turn_number=3,
        roll=70,
        target=65,
        luck=5,
        skill="侦查",
        tier="fail",
    )
    assert pending["kind"] == "coc_luck_push"
    assert pending["turn_number"] == 3
    assert pending["roll"] == 70
    assert pending["target"] == 65
    assert pending["luck_cost"] == 5
    assert pending["can_push"] is True
    assert "5" in pending["prompt"]

    pushed = coc7e.push_roll(65, seed=17)
    assert pushed is not None
    assert pushed["details"]["pushed"] is True
    assert pushed["tier"] == coc_tier(pushed["total"], 65)


def test_coc_san_check_and_temporary_madness():
    assert coc7e.parse_san_loss("1/1D6") == ("1", "1D6")
    assert coc7e.temporary_madness_trigger(5) is True
    assert coc7e.temporary_madness_trigger(4) is False
    condition = coc7e.temporary_madness_condition(5)
    assert condition is not None
    assert condition.condition == "临时疯狂"
    assert coc7e.temporary_madness_condition(4) is None

    result = coc7e.san_check(60, failure_loss="1D10", seed=4)
    assert result["loss"] >= 0
    assert result["loss"] <= 10
    assert result["temporary_madness"] is (result["loss"] >= 5)
    assert result["san_before"] == 60
    assert result["roll"]["tier"] == coc_tier(result["roll"]["total"], 60)
    assert coc7e.san_check(60, failure_loss="1D10", seed=4) == result


def test_coc_growth_roll_improves_and_caps():
    improved = coc7e.growth_roll(0, seed=1)
    assert improved["improved"] is True
    assert 1 <= improved["increase"] <= 10
    assert improved["new_skill"] == improved["current_skill"] + improved["increase"]

    capped = coc7e.growth_roll(99, seed=1)
    assert capped["improved"] is False
    assert capped["new_skill"] == 99

    # There must be at least one seed where a low skill improves; the cap can
    # never be exceeded.
    assert any(coc7e.growth_roll(5, seed=seed)["improved"] for seed in range(30))
    for seed in range(10):
        assert coc7e.growth_roll(99, seed=seed)["new_skill"] <= 99


def test_coc_derived_stats_and_skills():
    payload = {
        "name": "陈默",
        "occupation": "私家侦探",
        "attributes": {
            "STR": 55,
            "CON": 60,
            "SIZ": 55,
            "DEX": 60,
            "APP": 50,
            "INT": 65,
            "POW": 55,
            "EDU": 70,
            "LUCK": 60,
        },
        "skills": {"侦查": 45, "图书馆使用": 50, "急救": 30},
    }
    sheet = derive_character("coc7e", payload)
    assert sheet["ruleset"] == "coc7e"
    assert sheet["name"] == "陈默"
    assert sheet["occupation"] == "私家侦探"
    assert sheet["hp"] == (60 + 55) // 10
    assert sheet["max_hp"] == (60 + 55) // 10
    assert sheet["san"] == 55
    assert sheet["max_san"] == 55
    assert sheet["mp"] == 55 // 5
    assert sheet["max_mp"] == 55 // 5
    assert sheet["luck"] == 60
    assert sheet["skills"]["侦查"] >= 45
    assert "图书馆使用" in sheet["skills"]
    assert sheet["damage_bonus"] is not None
    assert sheet["build"] is not None
    assert isinstance(sheet["skill_thresholds"], dict)
    thresholds = sheet["skill_thresholds"]["侦查"]
    assert thresholds["regular"] == sheet["skills"]["侦查"]


def test_coc_catalog_shape():
    catalog = get_catalog("coc7e")
    assert catalog["ruleset"] == "coc7e"
    skills = {entry["name"] for entry in catalog["skills"]}
    for expected in ("侦查", "图书馆使用", "心理学", "话术", "聆听", "撬锁", "格斗", "急救"):
        assert expected in skills
    assert len(catalog["occupations"]) >= 4
    assert catalog["presets"]


# ---------------------------------------------------------------------------
# The 14 atomic ops via RulesExecutor (deterministic, no LLM)
# ---------------------------------------------------------------------------

from app.rules.models import ClockState  # noqa: E402


def _coc_module():
    return {
        "id": "coc_test",
        "title": "测试图书馆",
        "ruleset": "coc7e",
        "start_room": "lobby",
        "rooms": [
            {
                "room_id": "lobby",
                "name": "一楼大堂",
                "description": "雨声与铜钟。",
                "exits": [
                    {"to_room_id": "reading_room", "name": "拱门", "locked": False},
                    {
                        "to_room_id": "curator_office",
                        "name": "馆长室木门",
                        "locked": True,
                        "lock_key_item_id": "brass_key",
                        "lock_dc": 12,
                    },
                ],
                "objects": [],
            },
            {
                "room_id": "reading_room",
                "name": "主阅览室",
                "description": "一排排沉默的书架。",
                "exits": [{"to_room_id": "lobby", "name": "大堂", "locked": False}],
                "objects": [],
            },
            {
                "room_id": "curator_office",
                "name": "馆长室",
                "description": "上锁的房间。",
                "exits": [{"to_room_id": "lobby", "name": "大堂", "locked": False}],
                "objects": [],
            },
        ],
        "clues": [
            {
                "clue_id": "clue_ledger",
                "title": "染血值班簿",
                "summary": "凌晨两点有人借出了禁书。",
                "detail": "值班簿上有一行被血洇开的签名。",
                "tier": "surface",
                "is_core": True,
                "room_id": "lobby",
                "secret_keywords": ["雾钟契约"],
            }
        ],
        "npcs": [
            {
                "npc_id": "guide",
                "name": "老向导",
                "role": "图书管理员",
                "description": "他知道很多。",
                "room_id": "lobby",
                "hp": 8,
                "max_hp": 8,
                "ac": 12,
                "skills": {"聆听": 50},
            }
        ],
        "companion_template": {
            "name": "林澈",
            "role": "古籍修复师",
            "personality": "谨慎而温和",
            "private_ho": "他其实藏着半枚铜钥匙。",
            "skills": {"力量": 65, "图书馆使用": 75, "急救": 60},
            "attributes": {"STR": 65},
            "hp": 12,
            "max_hp": 12,
            "san": 60,
            "max_san": 60,
            "trust": 50,
        },
        "clocks": [{"clock_id": "doom", "title": "雾钟倒计时", "max_ticks": 6, "start_ticks": 0}],
        "endings": [
            {
                "ending_id": "bad",
                "kind": "bad_end",
                "title": "雾钟敲响",
                "summary": "一切太迟了。",
                "require_clock_full": "doom",
            }
        ],
        "core_clue_ids": ["clue_ledger"],
        "starting_inventory": [],
    }


def _dnd_module():
    return {
        "id": "dnd_test",
        "title": "测试钟塔",
        "ruleset": "dnd5e",
        "start_room": "ash_market",
        "rooms": [
            {"room_id": "ash_market", "name": "灰烬集市", "description": "", "exits": [{"to_room_id": "belfry_gate", "name": "门廊", "locked": False}]},
            {"room_id": "belfry_gate", "name": "钟塔门廊", "description": "", "exits": [{"to_room_id": "ash_market", "name": "集市", "locked": False}]},
        ],
        "clues": [
            {"clue_id": "c1", "title": "灰烬印记", "summary": "祭坛的灰烬。", "tier": "surface", "is_core": True, "room_id": "ash_market"}
        ],
        "npcs": [
            {
                "npc_id": "aren",
                "name": "阿伦",
                "role": "武器商人",
                "description": "",
                "room_id": "ash_market",
                "hp": 10,
                "max_hp": 10,
                "is_shopkeeper": True,
                "shop_items": [
                    {
                        "item_id": "crossbow_bolts_20",
                        "name": "弩矢（20支）",
                        "description": "一捆制式弩矢。",
                        "price_gold": 1,
                        "quantity": 20,
                        "item_type": "ammo",
                    }
                ],
            }
        ],
        "clocks": [{"clock_id": "ritual", "title": "仪式进度", "max_ticks": 8, "start_ticks": 0}],
        "endings": [{"ending_id": "bad", "kind": "bad_end", "title": "灰烬降临", "summary": "", "require_clock_full": "ritual"}],
        "core_clue_ids": ["c1"],
        "starting_inventory": [],
    }


def _coc_state(**overrides):
    state = SessionState(
        session_id="s1",
        module_id="coc_test",
        ruleset="coc7e",
        current_room_id="lobby",
        player=CharacterState(
            actor_id="player",
            name="陈默",
            ruleset="coc7e",
            attributes={"STR": 55, "CON": 60, "SIZ": 55, "DEX": 60, "APP": 50, "INT": 65, "POW": 55, "EDU": 70, "LUCK": 50},
            skills={"侦查": 65, "图书馆使用": 75, "力量": 65, "急救": 60, "格斗": 50, "撬锁": 40},
            hp=12,
            max_hp=12,
            san=60,
            max_san=60,
            mp=12,
            max_mp=12,
            luck=50,
            gold=10,
        ),
        npcs={"guide": NPCState(actor_id="guide", npc_id="guide", name="老向导", room_id="lobby", hp=8, max_hp=8, trust=50)},
        companion=CompanionState(
            actor_id="companion",
            name="林澈",
            role="古籍修复师",
            room_id="lobby",
            hp=12,
            max_hp=12,
            san=60,
            max_san=60,
            skills={"力量": 65, "图书馆使用": 75, "急救": 60},
            attributes={"STR": 65},
            trust=50,
        ),
        clocks={"doom": ClockState(clock_id="doom", title="雾钟倒计时", ticks=0, max_ticks=6)},
        in_game_minutes=1380,
    )
    for key, value in overrides.items():
        setattr(state, key, value)
    return state


def _dnd_state():
    return SessionState(
        session_id="s2",
        module_id="dnd_test",
        ruleset="dnd5e",
        current_room_id="ash_market",
        player=CharacterState(
            actor_id="player",
            name="黎恩",
            ruleset="dnd5e",
            class_name="sorcerer",
            level=1,
            attributes={"STR": 8, "DEX": 13, "CON": 14, "INT": 10, "WIS": 12, "CHA": 16},
            skills={},
            hp=8,
            max_hp=8,
            ac=12,
            speed=30,
            gold=10,
            spell_slots={"1": 2},
            max_spell_slots={"1": 2},
            known_spells=["fire_bolt", "magic_missile"],
        ),
        npcs={
            "aren": NPCState(actor_id="aren", npc_id="aren", name="阿伦", room_id="ash_market", hp=10, max_hp=10),
            "goblin": NPCState(actor_id="goblin", npc_id="goblin", name="腐化哥布林", room_id="ash_market", hp=8, max_hp=8, ac=12),
        },
        clocks={"ritual": ClockState(clock_id="ritual", title="仪式进度", ticks=0, max_ticks=8)},
        in_game_minutes=600,
    )


def _ok(result, op_name=None):
    if op_name:
        assert result.op == op_name
    assert result.success is True, f"{result.op} failed: {result.error} | {result.description}"
    return result


def test_executor_roll_check_modify_stat_and_conditions():
    state = _coc_state()
    module = _coc_module()
    executor = __import__("app.rules.executor", fromlist=["RulesExecutor"]).RulesExecutor()

    check = executor.execute(
        state,
        {"op": "roll_check", "actor_id": "player", "params": {"skill_or_ability": "侦查", "kind": "skill", "is_hidden": False}},
        module=module,
        seed=5,
    )
    _ok(check, "roll_check")
    assert check.roll is not None
    assert check.roll.actor_id == "player"
    assert check.roll.skill == "侦查"
    assert check.roll.tier == coc_tier(check.roll.total, 65)

    damage = executor.execute(
        state,
        {"op": "modify_stat", "params": {"target_id": "player", "stat": "hp", "delta": -3, "reason": "测试伤害"}},
        module=module,
        seed=5,
    )
    _ok(damage, "modify_stat")
    assert state.player.hp == 9

    applied = executor.execute(
        state,
        {"op": "apply_condition", "params": {"target_id": "player", "condition": "中毒", "duration_turns": 3}},
        module=module,
    )
    _ok(applied, "apply_condition")
    assert any(getattr(c, "condition", None) == "中毒" for c in state.player.conditions)

    removed = executor.execute(
        state,
        {"op": "remove_condition", "params": {"target_id": "player", "condition": "中毒"}},
        module=module,
    )
    _ok(removed, "remove_condition")
    assert not any(getattr(c, "condition", None) == "中毒" for c in state.player.conditions)

    cast = executor.execute(
        _dnd_state(),
        {
            "op": "cast_srd_spell",
            "actor_id": "player",
            "params": {"caster_id": "player", "spell_id": "magic_missile", "slot_level": 1, "target_ids": ["goblin"]},
        },
        module=_dnd_module(),
        seed=8,
    )
    # Magic Missile is an automatic-hit spell; the cast must never crash even
    # if the target is out of the abstract zone.
    _ok(cast, "cast_srd_spell")


def test_executor_transfer_use_item_and_atomic_purchase():
    executor = __import__("app.rules.executor", fromlist=["RulesExecutor"]).RulesExecutor()
    state = _coc_state()
    state.player.inventory = [
        InventoryItem(item_id="rope", name="绳索", quantity=1, description="15 米绳索"),
        InventoryItem(item_id="healing_potion", name="治疗药水", quantity=1, consumable=True, effects={"heal": "2d4+2"}),
        InventoryItem(item_id="brass_key", name="黄铜钥匙", quantity=1),
    ]
    state.player.hp = 5
    module = _coc_module()

    transfer = executor.execute(
        state,
        {"op": "transfer_item", "params": {"from_id": "player", "to_id": "companion", "item_id": "rope", "item_name": "绳索", "quantity": 1}},
        module=module,
    )
    _ok(transfer, "transfer_item")
    assert not any(item.item_id == "rope" for item in state.player.inventory)
    assert any(item.item_id == "rope" for item in state.companion.inventory)

    used = executor.execute(
        state,
        {"op": "use_item", "params": {"actor_id": "player", "item_id": "healing_potion"}},
        module=module,
        seed=4,
    )
    _ok(used, "use_item")
    assert state.player.hp > 5
    assert not any(item.item_id == "healing_potion" and item.quantity > 0 for item in state.player.inventory)

    # @WenWen944: one atomic transaction deducts 1 GP and delivers 20 bolts.
    dnd_state = _dnd_state()
    dnd_module = _dnd_module()
    purchase = executor.execute(
        dnd_state,
        {
            "op": "purchase_item",
            "actor_id": "player",
            "params": {
                "buyer_id": "player",
                "seller_id": "aren",
                "item_id": "crossbow_bolts_20",
                "item_name": "弩矢（20支）",
                "description": "一捆制式弩矢。",
                "price_gold": 1,
                "quantity": 20,
                "item_type": "ammo",
                "effects": {"ammo": 20, "ammo_type": "crossbow"},
            },
        },
        module=dnd_module,
    )
    _ok(purchase, "purchase_item")
    assert dnd_state.player.gold == 9
    bolts = next((item for item in dnd_state.player.inventory if item.item_id == "crossbow_bolts_20"), None)
    assert bolts is not None
    assert bolts.quantity == 20
    assert bolts.item_type == "ammo"
    assert bolts.effects.get("ammo") == 20
    # The bought bundle is immediately handed to the usable inventory; it can
    # be given to the companion in the same session without loss.
    handed = executor.execute(
        dnd_state,
        {
            "op": "transfer_item",
            "params": {
                "from_id": "player",
                "to_id": "companion",
                "item_id": "crossbow_bolts_20",
                "quantity": 20,
            },
        },
        module=dnd_module,
    )
    # No companion exists in this test state, so the delivery must fail
    # cleanly instead of silently losing the bolts.
    assert handed.success is False
    still_there = next(item for item in dnd_state.player.inventory if item.item_id == "crossbow_bolts_20")
    assert still_there.quantity == 20

    dnd_state.player.gold = 0
    broke = executor.execute(
        dnd_state,
        {
            "op": "purchase_item",
            "actor_id": "player",
            "params": {"buyer_id": "player", "seller_id": "aren", "item_id": "crossbow_bolts_20", "price_gold": 1, "quantity": 20},
        },
        module=dnd_module,
    )
    assert broke.success is False
    assert dnd_state.player.gold == 0
    bolts_after = next(item for item in dnd_state.player.inventory if item.item_id == "crossbow_bolts_20")
    assert bolts_after.quantity == 20


def test_executor_world_ops_move_door_clue_status_relation_clock():
    executor = __import__("app.rules.executor", fromlist=["RulesExecutor"]).RulesExecutor()
    state = _coc_state()
    state.player.inventory = [InventoryItem(item_id="brass_key", name="黄铜钥匙", quantity=1)]
    module = _coc_module()

    moved = executor.execute(
        state,
        {"op": "move_entity", "params": {"entity_id": "player", "to_room_id": "reading_room", "zone": "mid"}},
        module=module,
    )
    _ok(moved, "move_entity")
    assert state.current_room_id == "reading_room"

    # Move back before unlocking the curator door from the lobby.
    executor.execute(
        state,
        {"op": "move_entity", "params": {"entity_id": "player", "to_room_id": "lobby"}},
        module=module,
    )

    unlocked = executor.execute(
        state,
        {
            "op": "unlock_door",
            "params": {"room_a": "lobby", "room_b": "curator_office", "method": "key", "key_item_id": "brass_key"},
        },
        module=module,
    )
    _ok(unlocked, "unlock_door")

    clue = executor.execute(
        state,
        {"op": "unlock_clue", "params": {"clue_id": "clue_ledger", "discovered_by": "player", "method": "investigate"}},
        module=module,
    )
    _ok(clue, "unlock_clue")
    discovered = {
        entry.get("clue_id") if isinstance(entry, dict) else str(entry)
        for entry in state.discovered_clues
    }
    assert "clue_ledger" in discovered

    killed = executor.execute(
        state,
        {"op": "update_entity_status", "params": {"entity_id": "guide", "status": "dead"}},
        module=module,
    )
    _ok(killed, "update_entity_status")
    assert state.npcs["guide"].status == "dead"

    relation = executor.execute(
        state,
        {"op": "adjust_npc_relation", "params": {"npc_id": "guide", "trust_delta": 10, "attitude": "friendly"}},
        module=module,
    )
    _ok(relation, "adjust_npc_relation")
    assert state.npcs["guide"].trust == 60
    assert state.npcs["guide"].attitude == "friendly"

    clock = executor.execute(
        state,
        {"op": "advance_clock", "params": {"minutes": 30, "clock_id": "doom", "clock_ticks": 1}},
        module=module,
    )
    _ok(clock, "advance_clock")
    assert state.in_game_minutes == 1410
    assert state.clocks["doom"].ticks == 1

    # Deterministic execution: identical seeds produce identical rolls.
    state_a, state_b = _coc_state(), _coc_state()
    op = {"op": "roll_check", "params": {"skill_or_ability": "图书馆使用", "kind": "skill"}}
    result_a = executor.execute(state_a, op, module=module, seed=123)
    result_b = executor.execute(state_b, op, module=module, seed=123)
    assert result_a.roll is not None and result_b.roll is not None
    assert result_a.roll.total == result_b.roll.total
    assert result_a.roll.tier == result_b.roll.tier
