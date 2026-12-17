"""Built-in module content, static audits and blind-run module import.

Import tests hit the public ``POST /api/v1/modules/import`` multipart endpoint
and verify only sanitized fields are ever returned/listed. Compiler tests use
the public ``compile_module`` contract with no real LLM.
"""

from __future__ import annotations

import json

import pytest
from conftest import list_modules

from app.modules.builtin import BUILTIN_MODULES, get_builtin_module, get_builtin_modules
from app.modules.compiler import compile_module, extract_text, public_preview
from app.modules.schema import module_to_dict
from app.verifier.module_audit import audit_blueprint

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _builtin_modules() -> list:
    modules = get_builtin_modules()
    if isinstance(modules, dict):
        return list(modules.values())
    return list(modules)


def _as_dict(module) -> dict:
    return module_to_dict(module)


def _builtin_by_ruleset(ruleset: str) -> dict:
    for module in _builtin_modules():
        data = _as_dict(module)
        if str(data.get("ruleset")) == ruleset:
            return data
    raise AssertionError(f"no builtin module for {ruleset}")


def _builtin_by_id(target_id: str) -> dict:
    module = get_builtin_module(target_id)
    assert module is not None, f"builtin module {target_id!r} not found"
    return _as_dict(module)


def _companion_dict(module: dict) -> dict:
    companion = module.get("companion_template") or {}
    if hasattr(companion, "model_dump"):
        return companion.model_dump(mode="json")
    return dict(companion)


def _dict_list(value) -> list[dict]:
    result = []
    for entry in value or []:
        if hasattr(entry, "model_dump"):
            result.append(entry.model_dump(mode="json"))
        elif isinstance(entry, dict):
            result.append(entry)
    return result


def _walk_keys(value, found: set[str] | None = None) -> set[str]:
    if found is None:
        found = set()
    if isinstance(value, dict):
        for key, item in value.items():
            found.add(str(key))
            _walk_keys(item, found)
    elif isinstance(value, list):
        for item in value:
            _walk_keys(item, found)
    return found


# ---------------------------------------------------------------------------
# Built-in modules
# ---------------------------------------------------------------------------


def test_builtin_registry_exports_two_playable_modules():
    modules = _builtin_modules()
    assert len(modules) == 4
    assert isinstance(BUILTIN_MODULES, (dict, list, tuple))
    data = [_as_dict(module) for module in modules]
    rulesets = {str(module.get("ruleset")) for module in data}
    assert {"coc7e", "dnd5e"} <= rulesets
    ids = [str(module.get("id")) for module in data]
    assert len(ids) == len(set(ids))
    assert ids[:2] == ["coc_corbitt_house", "dnd_delian_tomb"]
    assert {
        "coc_corbitt_house",
        "dnd_delian_tomb",
        "coc_fogbell_library",
        "dnd_ashen_spire",
    } <= set(ids)
    titles = " ".join(str(module.get("title", "")) for module in data)
    assert "波士顿鬼屋：科比特旧宅" in titles
    assert "迪利安古墓：暗月骑士团" in titles
    assert "午夜雾钟图书馆" in titles
    assert "灰烬钟塔" in titles
    for module in data:
        found = get_builtin_module(str(module["id"]))
        assert found is not None
        assert _as_dict(found).get("ruleset") == module.get("ruleset")
        report = audit_blueprint(found)
        assert report.ok is True, report.errors
        assert report.errors == []
        assert report.warnings == []
        assert report.reachable_ok is True


def test_coc_builtin_content_contract():
    module = _builtin_by_id("coc_fogbell_library")
    module_id_str = str(module.get("id"))
    assert module_id_str
    assert module.get("title") == "午夜雾钟图书馆"
    rooms = _dict_list(module.get("rooms"))
    clues = _dict_list(module.get("clues"))
    npcs = _dict_list(module.get("npcs"))
    clocks = _dict_list(module.get("clocks"))
    endings = _dict_list(module.get("endings"))

    assert len(rooms) == 5
    room_ids = {room.get("room_id") for room in rooms}
    assert {"lobby", "reading_room", "curator_office", "archive_stair", "underground_vault"} <= room_ids
    assert len(clues) >= 12
    assert len(npcs) >= 4
    assert len({clue.get("clue_id") for clue in clues}) == len(clues)

    companion = _companion_dict(module)
    assert companion.get("name") == "林澈"
    assert companion.get("hp") == 12
    assert companion.get("san") == 60
    skills = companion.get("skills") or {}
    assert skills.get("图书馆使用") == 75
    assert skills.get("力量") == 65
    assert companion.get("private_ho")

    assert module.get("gm_truth")
    assert len(clocks) >= 1
    fogbell = next((clock for clock in clocks if "雾钟" in str(clock.get("title"))), clocks[0])
    assert int(fogbell.get("max_ticks")) == 8
    kinds = {str(ending.get("kind")) for ending in endings}
    assert kinds == {"true_end", "normal_end", "bad_end"}
    assert module.get("core_clue_ids")
    assert len(module.get("core_clue_ids")) >= 3

    report = audit_blueprint(module)
    assert report.ok is True, report.errors
    assert report.errors == []
    assert report.reachable_ok is True
    assert report.rooms_count == 5
    assert report.clues_count == len(clues)


def test_dnd_builtin_content_contract():
    module = _builtin_by_id("dnd_ashen_spire")
    assert str(module.get("id"))
    assert module.get("title") == "灰烬钟塔的密约"
    rooms = _dict_list(module.get("rooms"))
    clues = _dict_list(module.get("clues"))
    npcs = _dict_list(module.get("npcs"))
    clocks = _dict_list(module.get("clocks"))
    endings = _dict_list(module.get("endings"))

    assert len(rooms) == 5
    room_ids = {room.get("room_id") for room in rooms}
    assert {"ash_market", "belfry_gate", "clockwork_hall", "spire_altar"} <= room_ids
    assert len(clues) >= 10

    aron = next((npc for npc in npcs if npc.get("name") == "阿伦" or npc.get("npc_id") == "aron"), None)
    assert aron is not None
    shop_items = _dict_list(aron.get("shop_items"))
    bolts = next((item for item in shop_items if item.get("item_id") == "crossbow_bolts_20"), None)
    assert bolts is not None
    assert int(bolts.get("price_gold")) == 1

    companion = _companion_dict(module)
    assert companion.get("name") == "巴尔林"
    assert int(companion.get("speed")) == 25
    assert int(companion.get("ac")) == 16
    assert companion.get("private_ho")
    assert (companion.get("attributes") or {}).get("STR") == 16

    assert module.get("gm_truth")
    assert len(clocks) >= 1
    assert int(clocks[0].get("max_ticks")) == 8
    kinds = {str(ending.get("kind")) for ending in endings}
    assert kinds == {"true_end", "normal_end", "bad_end"}

    report = audit_blueprint(module)
    assert report.ok is True, report.errors
    assert report.errors == []
    assert report.reachable_ok is True


def test_classic_coc_corbitt_house_content_contract():
    module = _builtin_by_id("coc_corbitt_house")
    assert module.get("ruleset") == "coc7e"
    assert module.get("title") == "波士顿鬼屋：科比特旧宅"
    assert module.get("start_room") == "knott_office"

    rooms = _dict_list(module.get("rooms"))
    clues = _dict_list(module.get("clues"))
    npcs = _dict_list(module.get("npcs"))
    clocks = _dict_list(module.get("clocks"))
    endings = _dict_list(module.get("endings"))

    assert len(rooms) == 13
    rooms_by_id = {room.get("room_id"): room for room in rooms}
    assert set(rooms_by_id) == {
        # 6 Boston investigation locations
        "knott_office",
        "boston_globe",
        "central_library",
        "hall_of_records",
        "roxbury_sanitarium",
        "chapel_of_contemplation",
        # 7 Corbitt House areas
        "corbitt_foyer_living",
        "corbitt_kitchen_storage",
        "corbitt_upstairs_hall",
        "corbitt_small_bedrooms",
        "corbitt_master_bedroom",
        "corbitt_cellar",
        "corbitt_secret_chamber",
    }
    assert len(clues) >= 24
    assert len({clue.get("clue_id") for clue in clues}) == len(clues)
    assert len(module.get("core_clue_ids") or []) >= 3

    # Chapel of Contemplation: 1D6 floorboard trap, two skeletons, burial records, Liber Ivonis.
    chapel_objs = {
        obj.get("object_id"): obj
        for obj in _dict_list(rooms_by_id["chapel_of_contemplation"].get("objects"))
    }
    assert {
        "rotting_floorboard_trap",
        "two_cultist_skeletons",
        "chapel_burial_records",
        "liber_ivonis_tome",
    } <= set(chapel_objs)
    assert "1D6" in str(chapel_objs["rotting_floorboard_trap"].get("interaction_text") or "")
    liber_item = chapel_objs["liber_ivonis_tome"].get("yields_item") or {}
    assert liber_item.get("item_id") == "liber_ivonis"
    assert "伊波恩之书" in str(liber_item.get("name") or "")

    # Iconic Corbitt House hazards: Haunted Iron Bed + Floating Magical Dagger (50%, 1D3+1D4, 1 MP).
    master_objs = {
        obj.get("object_id") for obj in _dict_list(rooms_by_id["corbitt_master_bedroom"].get("objects"))
    }
    assert {"haunted_iron_bed", "corbitt_private_journals", "bedroom_iron_key_cache"} <= master_objs
    cellar_objs = {
        obj.get("object_id"): obj for obj in _dict_list(rooms_by_id["corbitt_cellar"].get("objects"))
    }
    assert {"cellar_rat_swarm", "floating_magical_dagger", "hollow_plaster_brick_wall"} <= set(cellar_objs)
    dagger_text = str(cellar_objs["floating_magical_dagger"].get("interaction_text") or "")
    assert "50%" in dagger_text and "1D3+1D4" in dagger_text and "1 MP" in dagger_text

    # Historical dates & numbers verified across clues.
    clues_blob = json.dumps(clues, ensure_ascii=False)
    for canonical_marker in ("20", "1852", "1866", "1880", "1909", "1912", "1914", "1917", "54", "17", "40"):
        assert canonical_marker in clues_blob, f"missing canonical marker {canonical_marker!r}"

    # Both Vittorio & Gabriela Macario in Roxbury Sanitarium, plus Knott & exact Corbitt 7e stats.
    npcs_by_id = {npc.get("npc_id"): npc for npc in npcs}
    assert len(npcs) >= 10
    assert {"landlord_knott", "vittorio_macario", "gabriela_macario", "walter_corbitt"} <= set(npcs_by_id)
    assert npcs_by_id["vittorio_macario"].get("room_id") == "roxbury_sanitarium"
    assert npcs_by_id["gabriela_macario"].get("room_id") == "roxbury_sanitarium"

    corbitt = npcs_by_id["walter_corbitt"]
    assert corbitt.get("room_id") == "corbitt_secret_chamber"
    assert int(corbitt.get("hp") or 0) == 16
    assert int(corbitt.get("max_hp") or 0) == 16
    assert int(corbitt.get("armor") or 0) == 2
    assert corbitt.get("damage_dice") == "1D3+1D4"
    c_skills = corbitt.get("skills") or {}
    assert int(c_skills.get("STR") or 0) == 90
    assert int(c_skills.get("CON") or 0) == 115
    assert int(c_skills.get("SIZ") or 0) == 55
    assert int(c_skills.get("DEX") or 0) == 35
    assert int(c_skills.get("INT") or 0) == 80
    assert int(c_skills.get("POW") or 0) == 90
    assert int(c_skills.get("HP") or 0) == 16
    assert int(c_skills.get("MP") or 0) == 18
    assert int(c_skills.get("Build") or 0) == 1
    assert str(c_skills.get("DB")) == "+1D4"
    assert int(c_skills.get("MOV") or 0) == 8
    assert int(c_skills.get("Dodge") or 0) == 17
    assert int(c_skills.get("闪避") or 0) == 17
    assert int(c_skills.get("Fighting") or 0) == 50
    assert int(c_skills.get("格斗") or 0) == 50
    assert str(c_skills.get("Flesh_Ward")) == "2D6"
    assert str(c_skills.get("SAN_loss")) == "1/1D8"
    weapons_blob = json.dumps(corbitt.get("weapons") or [], ensure_ascii=False)
    for token in ("Dominate", "Flesh Ward", "Dimensional Shambler", "1D3+1D4"):
        assert token in weapons_blob, f"Corbitt weapons missing {token!r}"

    companion = _companion_dict(module)
    assert companion.get("name") == "艾琳·哈珀"
    skills = companion.get("skills") or {}
    assert skills.get("图书馆使用") == 75
    assert skills.get("侦查") == 65
    assert skills.get("摄影/技艺") == 70
    assert skills.get("心理学") == 65
    assert skills.get("手枪") == 45
    assert skills.get("闪避") == 40
    assert companion.get("private_ho")
    comp_items = {item.get("item_id") for item in _dict_list(companion.get("inventory"))}
    assert {"holy_water_vial", "chapel_clipping"} <= comp_items

    assert module.get("gm_truth")
    assert len(clocks) >= 1
    assert int(clocks[0].get("max_ticks")) == 8
    kinds = {str(ending.get("kind")) for ending in endings}
    assert kinds == {"true_end", "normal_end", "bad_end"}

    report = audit_blueprint(module)
    assert report.ok is True, report.errors
    assert report.errors == []
    assert report.warnings == []
    assert report.reachable_ok is True
    assert report.rooms_count == 13
    assert report.clues_count == len(clues)


def test_classic_dnd_delian_tomb_content_contract():
    module = _builtin_by_id("dnd_delian_tomb")
    assert module.get("ruleset") == "dnd5e"
    assert module.get("title") == "迪利安古墓：暗月骑士团"
    assert module.get("start_room") == "green_dragon_inn"

    rooms = _dict_list(module.get("rooms"))
    clues = _dict_list(module.get("clues"))
    npcs = _dict_list(module.get("npcs"))
    clocks = _dict_list(module.get("clocks"))
    endings = _dict_list(module.get("endings"))

    assert len(rooms) == 7
    rooms_by_id = {room.get("room_id"): room for room in rooms}
    assert set(rooms_by_id) == {
        "green_dragon_inn",
        "villane_woods_patrol",
        "tomb_exterior",
        "offering_room",
        "trapped_corridor",
        "statue_hall",
        "burial_chamber",
    }
    assert len(clues) >= 18
    assert len({clue.get("clue_id") for clue in clues}) == len(clues)
    assert len(module.get("core_clue_ids") or []) >= 3

    npcs_by_id = {npc.get("npc_id"): npc for npc in npcs}

    # Blacksmith Lars + Innkeeper Martha's exact 5-item supply shop.
    lars = npcs_by_id.get("blacksmith_lars")
    assert lars is not None and lars.get("room_id") == "green_dragon_inn"
    martha = npcs_by_id.get("innkeeper_martha")
    assert martha is not None and martha.get("room_id") == "green_dragon_inn"
    shop_items = {item.get("item_id"): item for item in _dict_list(martha.get("shop_items"))}
    assert {
        "healing_potion",
        "crossbow_bolts_20",
        "silvered_dagger",
        "alchemists_fire",
        "torch_bundle",
    } <= set(shop_items)
    assert int(shop_items["healing_potion"].get("price_gold")) == 5
    assert int(shop_items["crossbow_bolts_20"].get("price_gold")) == 1
    assert int(shop_items["silvered_dagger"].get("price_gold")) == 8
    assert int(shop_items["alchemists_fire"].get("price_gold")) == 4
    assert int(shop_items["torch_bundle"].get("price_gold")) == 1

    # Exact canonical goblin counts & 5e SRD Goblin stats: 3 patrol + 2 guard + 4 offering.
    expected_goblins = [
        ("goblin_patrol_1", "villane_woods_patrol"),
        ("goblin_patrol_2", "villane_woods_patrol"),
        ("goblin_patrol_3", "villane_woods_patrol"),
        ("goblin_guard_1", "tomb_exterior"),
        ("goblin_guard_2", "tomb_exterior"),
        ("goblin_offering_1", "offering_room"),
        ("goblin_offering_2", "offering_room"),
        ("goblin_offering_3", "offering_room"),
        ("goblin_offering_4", "offering_room"),
    ]
    for goblin_id, expected_room in expected_goblins:
        goblin = npcs_by_id.get(goblin_id)
        assert goblin is not None, f"missing {goblin_id}"
        assert goblin.get("room_id") == expected_room
        assert int(goblin.get("ac") or 0) == 15
        assert int(goblin.get("hp") or 0) == 7
        assert int(goblin.get("attack_bonus") or 0) == 4
        assert goblin.get("damage_dice") == "1d6+2"

    # Canonical Scythe Trap DCs (DC 12 Perception, DC 10 Thieves' Tools, DC 15 DEX save, 1d6 slashing).
    corridor_objs = {
        obj.get("object_id"): obj
        for obj in _dict_list(rooms_by_id["trapped_corridor"].get("objects"))
    }
    assert "scythe_trap" in corridor_objs
    trap_text = str(corridor_objs["scythe_trap"].get("interaction_text") or "")
    for token in ("DC 12", "DC 10", "DC 15", "1d6"):
        assert token in trap_text, f"scythe_trap missing {token!r}"

    # Boss Room (statue_hall): Bugbear HP 27 AC 16 + Goblin Shaman + Bess + Riddle & Oath.
    bugbear = npcs_by_id.get("bugbear_boss")
    assert bugbear is not None and bugbear.get("room_id") == "statue_hall"
    assert int(bugbear.get("ac") or 0) == 16
    assert int(bugbear.get("hp") or 0) == 27
    assert int(bugbear.get("attack_bonus") or 0) == 4
    assert bugbear.get("damage_dice") == "2d8+2"

    shaman = npcs_by_id.get("goblin_shaman")
    assert shaman is not None and shaman.get("room_id") == "statue_hall"
    assert int(shaman.get("ac") or 0) == 13
    assert int(shaman.get("hp") or 0) == 14
    shaman_blob = json.dumps(shaman, ensure_ascii=False)
    for spell in ("Sacred Flame", "Bless", "Cure Wounds", "Guiding Bolt"):
        assert spell in shaman_blob, f"goblin_shaman missing spell {spell!r}"

    bess = npcs_by_id.get("blacksmith_bess")
    assert bess is not None and bess.get("room_id") == "statue_hall"
    statue_objs = {
        obj.get("object_id"): obj for obj in _dict_list(rooms_by_id["statue_hall"].get("objects"))
    }
    assert {"commander_statue", "door_crypt", "bess_iron_cage"} <= set(statue_objs)
    statue_text = str(statue_objs["commander_statue"].get("interaction_text") or "")
    assert "若要信守此物，必先将它予我" in statue_text
    assert "我起誓恪守秩序、讨伐混沌、谨守迪利安骑士团之秘" in statue_text

    # Burial Chamber: 6 SRD Skeletons (HP 13, AC 13, bludgeoning vulnerability) + Commander's treasure.
    for idx in range(1, 7):
        skel_id = f"delian_skeleton_{idx}"
        skel = npcs_by_id.get(skel_id)
        assert skel is not None, f"missing {skel_id}"
        assert skel.get("room_id") == "burial_chamber"
        assert int(skel.get("ac") or 0) == 13
        assert int(skel.get("hp") or 0) == 13
        assert int(skel.get("attack_bonus") or 0) == 4
        assert skel.get("damage_dice") == "1d6+2"
        assert "bludgeoning" in (skel.get("vulnerabilities") or [])
        assert skel.get("attitude") != "hostile"

    crypt_objs = {
        obj.get("object_id"): obj for obj in _dict_list(rooms_by_id["burial_chamber"].get("objects"))
    }
    assert {"commander_sarcophagus", "knight_healing_potions", "delian_ancient_scrolls"} <= set(crypt_objs)
    sword = crypt_objs["commander_sarcophagus"].get("yields_item") or {}
    assert sword.get("item_id") == "goblin_slayer_longsword"
    potions = crypt_objs["knight_healing_potions"].get("yields_item") or {}
    assert int(potions.get("quantity") or 0) == 2

    companion = _companion_dict(module)
    assert companion.get("name") == "格雷戈"
    assert int(companion.get("hp")) == 28
    assert int(companion.get("ac")) == 15
    assert int(companion.get("speed")) == 30
    assert (companion.get("attributes") or {}).get("DEX") == 16
    assert companion.get("private_ho")
    comp_items = {item.get("item_id") for item in _dict_list(companion.get("inventory"))}
    assert "broken_oath_crest" in comp_items

    assert module.get("gm_truth")
    assert len(clocks) >= 1
    assert int(clocks[0].get("max_ticks")) == 8
    kinds = {str(ending.get("kind")) for ending in endings}
    assert kinds == {"true_end", "normal_end", "bad_end"}

    report = audit_blueprint(module)
    assert report.ok is True, report.errors
    assert report.errors == []
    assert report.warnings == []
    assert report.reachable_ok is True
    assert report.rooms_count == 7
    assert report.clues_count == len(clues)


def test_builtin_audit_reports_are_json_serializable():
    for module in _builtin_modules():
        report = audit_blueprint(module)
        dumped = report.model_dump(mode="json")
        json.dumps(dumped)
        assert dumped["ok"] is True
        assert dumped["errors"] == []
        assert dumped["warnings"] == []


# ---------------------------------------------------------------------------
# Blind-run import (public API, multipart, sanitized only)
# ---------------------------------------------------------------------------

IMPORT_SECRET_TOKEN = "BLACK_VELLUM_913"
IMPORT_CONTENT = f"""# 雾港旧宅
这是一份用于自动测试的盲跑模组。调查员在雨夜进入旧宅，寻找失踪的钟表匠。

## 场景一：门厅
门厅里有染血的挂钟、上锁的书房门，以及通往走廊的拱门。

## 场景二：书房
书架后藏着密室机关。日记提到真正的契约锁在钟楼。

## 场景三：地窖
地窖里有一枚黄铜钥匙，可以打开钟楼铁门。守卫在黑暗中巡逻。

## 场景四：钟楼
钟楼的齿轮正在倒转。这里可以找到第二份借阅记录。

## 场景五：祭坛
祭坛下方藏着最终真相：{IMPORT_SECRET_TOKEN} 被封印在钟芯里。

## 线索
1. 挂钟停在凌晨两点。
2. 日记的紫外线暗码指向钟楼。
3. 图书管理员的证词与借阅索引互相印证。

## 结局
真结局：销毁契约，救出钟表匠。
普通结局：逃离旧宅，但契约遗失。
坏结局：仪式完成，雾钟吞没整座城市。
"""

IMPORT_ALLOWED_KEYS = {
    "id",
    "module_id",
    "title",
    "ruleset",
    "teaser",
    "recommended_skills",
    "estimated_turns",
    "audit_summary",
    "is_blind_import",
}
DANGEROUS_KEYS = {
    "gm_truth",
    "truth",
    "raw_text",
    "raw",
    "blueprint",
    "blueprint_json",
    "private_ho",
    "secret_keywords",
    "secret",
    "npcs",
    "clues",
    "rooms",
    "endings",
    "audit_report_json",
}


async def _upload(client, filename: str, content: str, ruleset: str, title: str):
    mime = "text/markdown" if filename.endswith(".md") else "text/plain"
    response = await client.post(
        "/api/v1/modules/import",
        data={"ruleset": ruleset, "title": title},
        files={"file": (filename, content.encode("utf-8"), mime)},
    )
    assert response.status_code in (200, 201), response.text
    return response


@pytest.mark.parametrize(
    ("filename", "ruleset"),
    [("blind_story.md", "coc7e"), ("blind_story.txt", "dnd5e")],
)
@pytest.mark.asyncio
async def test_blind_import_returns_only_sanitized_preview(client, filename, ruleset):
    title = f"盲跑测试-{filename}"
    response = await _upload(client, filename, IMPORT_CONTENT, ruleset, title)
    payload = response.json()

    assert set(payload) <= IMPORT_ALLOWED_KEYS
    for required in ("id", "title", "ruleset", "teaser", "recommended_skills", "estimated_turns", "audit_summary"):
        assert required in payload
    assert payload["ruleset"] == ruleset
    assert payload["title"] == title
    assert isinstance(payload["recommended_skills"], list)
    audit = payload["audit_summary"]
    assert isinstance(audit, dict)
    for key in ("rooms_count", "clues_count", "reachable_ok", "warnings"):
        assert key in audit
    assert int(audit["rooms_count"]) >= 1
    assert int(audit["clues_count"]) >= 1
    assert isinstance(audit["reachable_ok"], bool)
    assert isinstance(audit["warnings"], list)

    dumped = json.dumps(payload, ensure_ascii=False)
    assert IMPORT_SECRET_TOKEN not in dumped
    assert not (_walk_keys(payload) & DANGEROUS_KEYS)

    # The imported module is listed publicly, with no truth/blueprint fields.
    modules = await list_modules(client)
    imported = next(
        (module for module in modules if str(module.get("id") or module.get("module_id")) == str(payload["id"])),
        None,
    )
    assert imported is not None
    assert imported.get("title") == title
    assert str(imported.get("ruleset")) == ruleset
    assert IMPORT_SECRET_TOKEN not in json.dumps(imported, ensure_ascii=False)
    assert not (_walk_keys(imported) & DANGEROUS_KEYS)


@pytest.mark.asyncio
async def test_deterministic_compiler_and_sanitized_preview(client):
    data = IMPORT_CONTENT.encode("utf-8")
    blueprint_a, audit_a = await compile_module(data, "deterministic.md", "coc7e", "确定性盲跑")
    blueprint_b, audit_b = await compile_module(data, "deterministic.md", "coc7e", "确定性盲跑")

    dump_a = blueprint_a.model_dump(mode="json")
    dump_b = blueprint_b.model_dump(mode="json")
    for key in ("title", "ruleset", "gm_truth", "teaser", "start_room", "core_clue_ids", "estimated_turns"):
        assert dump_a.get(key) == dump_b.get(key)
    assert [room.get("room_id") for room in dump_a["rooms"]] == [room.get("room_id") for room in dump_b["rooms"]]
    assert [clue.get("clue_id") for clue in dump_a["clues"]] == [clue.get("clue_id") for clue in dump_b["clues"]]
    assert [npc.get("npc_id") for npc in dump_a["npcs"]] == [npc.get("npc_id") for npc in dump_b["npcs"]]
    assert audit_a.model_dump(mode="json") == audit_b.model_dump(mode="json")
    assert audit_a.ok is True, audit_a.errors

    preview = public_preview(blueprint_a, audit_a)
    assert set(preview) <= IMPORT_ALLOWED_KEYS
    assert "gm_truth" not in preview
    assert IMPORT_SECRET_TOKEN not in json.dumps(preview, ensure_ascii=False)


@pytest.mark.asyncio
async def test_compiler_rejects_empty_and_bad_file_types():
    with pytest.raises(ValueError):
        await compile_module(b"", "empty.md", "coc7e", None)
    with pytest.raises(ValueError):
        await compile_module(b"some content", "story.exe", "coc7e", None)
    with pytest.raises(ValueError):
        await compile_module(b"some content", "story.md", "invalid_ruleset", None)


def test_pdf_extraction_is_optional_and_errors_cleanly():
    pytest.importorskip("pypdf")
    io_module = __import__("io")
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buffer = io_module.BytesIO()
    writer.write(buffer)
    # A blank/scanned PDF has no extractable text and must fail with a clear,
    # user-facing ValueError rather than a raw parser traceback.
    with pytest.raises(ValueError):
        extract_text(buffer.getvalue(), "blank.pdf")
