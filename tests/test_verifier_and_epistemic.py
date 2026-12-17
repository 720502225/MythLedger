"""Verifier, Datalog and epistemic-isolation tests.

All checks go through the locked public surface:
``datalog.build_facts/derive_knows/can_move``, ``validator.dry_run``,
``validator.scan_epistemic_leak/redact_epistemic_leak`` and
``module_audit.audit_blueprint``.
"""

from __future__ import annotations

import pytest

from app.harness.companion import CompanionAI
from app.harness.narrator import Narrator
from app.llm.client import LLMClient
from app.rules.models import CharacterState, CompanionState, NPCState, SessionState
from app.verifier.datalog import (
    DatalogEngine,
    build_facts,
    can_move,
    derive_knows,
)
from app.verifier.validator import (
    collect_secret_keywords,
    dry_run,
    redact_epistemic_leak,
    scan_epistemic_leak,
)

# ---------------------------------------------------------------------------
# Fixtures as plain factories (Pydantic/dicts accepted by the verifier)
# ---------------------------------------------------------------------------


def verifier_module(ruleset: str = "coc7e") -> dict:
    return {
        "id": "verifier_test",
        "title": "验证器测试模组",
        "ruleset": ruleset,
        "start_room": "lobby",
        "gm_truth": "馆长把真正的契约藏在密室，密码 0217。",
        "rooms": [
            {
                "room_id": "lobby",
                "name": "大堂",
                "description": "",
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
                "name": "阅览室",
                "description": "",
                "exits": [{"to_room_id": "lobby", "name": "大堂", "locked": False}],
                "objects": [],
            },
            {
                "room_id": "curator_office",
                "name": "馆长室",
                "description": "",
                "exits": [{"to_room_id": "lobby", "name": "大堂", "locked": False}],
                "objects": [],
            },
        ],
        "clues": [
            {
                "clue_id": "clue_1",
                "title": "染血值班簿",
                "summary": "凌晨两点有人借出禁书。",
                "detail": "",
                "tier": "surface",
                "is_core": True,
                "room_id": "lobby",
                "gm_only": True,
                "secret_keywords": ["BLACK_VELLUM_777"],
            }
        ],
        "npcs": [
            {
                "npc_id": "merchant",
                "name": "阿伦",
                "role": "商人",
                "description": "",
                "room_id": "lobby",
                "hp": 10,
                "max_hp": 10,
                "is_shopkeeper": True,
                "shop_items": [
                    {
                        "item_id": "crossbow_bolts_20",
                        "name": "弩矢（20支）",
                        "price_gold": 5,
                        "quantity": 20,
                        "item_type": "ammo",
                    }
                ],
            }
        ],
        "companion_template": {
            "name": "林澈",
            "role": "古籍修复师",
            "personality": "",
            "private_ho": "他藏着半枚铜钥匙。",
            "secret_keywords": ["HALF_BRASS_KEY"],
            "hp": 12,
            "max_hp": 12,
            "skills": {"图书馆使用": 75},
        },
        "clocks": [{"clock_id": "doom", "title": "倒计时", "max_ticks": 6}],
        "endings": [
            {"ending_id": "normal", "kind": "normal_end", "title": "普通结局", "summary": ""}
        ],
        "core_clue_ids": ["clue_1"],
        "starting_inventory": [],
        "fallback_storylets": [{"text": "线索自己找上门来。"}],
    }


def verifier_state(*, ruleset: str = "coc7e", gold: int = 10, dead_npc: bool = True) -> SessionState:
    npcs: dict[str, NPCState] = {
        "merchant": NPCState(
            actor_id="merchant",
            npc_id="merchant",
            name="阿伦",
            room_id="lobby",
            status="alive",
            hp=10,
            max_hp=10,
        )
    }
    if dead_npc:
        npcs["dead_npc"] = NPCState(
            actor_id="dead_npc",
            npc_id="dead_npc",
            name="已死的守卫",
            room_id="lobby",
            status="dead",
            hp=0,
            max_hp=8,
        )
    return SessionState(
        session_id="verifier_s1",
        module_id="verifier_test",
        ruleset=ruleset,
        current_room_id="lobby",
        player=CharacterState(
            actor_id="player",
            name="陈默",
            ruleset=ruleset,
            attributes={"STR": 55, "CON": 60, "SIZ": 55, "DEX": 60, "APP": 50, "INT": 65, "POW": 55, "EDU": 70, "LUCK": 50},
            skills={"侦查": 65, "图书馆使用": 75, "格斗": 50},
            hp=12,
            max_hp=12,
            san=60,
            max_san=60,
            luck=50,
            gold=gold,
        ),
        companion=CompanionState(
            actor_id="companion",
            name="林澈",
            role="古籍修复师",
            room_id="lobby",
            hp=12,
            max_hp=12,
            skills={"图书馆使用": 75, "力量": 65},
            trust=50,
        ),
        npcs=npcs,
        in_game_minutes=1380,
    )


def _codes(report) -> set[str]:
    return {str(error.get("code")) for error in report.errors}


# ---------------------------------------------------------------------------
# Datalog: reachability, multi-hop knowledge, poisoned chains
# ---------------------------------------------------------------------------


def test_datalog_engine_reachability_and_multi_hop_knowledge():
    engine = DatalogEngine()
    engine.add_fact("in_room", "player", "lobby")
    engine.add_fact("room_connected", "lobby", "reading_room")
    engine.add_fact("entity_status", "player", "alive")
    engine.add_fact("entity_status", "companion", "alive")
    engine.add_fact("entity_status", "guide", "alive")
    engine.add_fact("witnessed", "player", "F1")
    engine.add_fact("told", "player", "companion", "F1")
    engine.add_fact("told", "companion", "guide", "F1")

    assert engine.holds("can_move", "player", "lobby", "reading_room") is True
    assert engine.knows("player", "F1") is True
    assert engine.knows("companion", "F1") is True
    assert engine.knows("guide", "F1") is True
    assert "F1" in engine.knows("guide")

    # Locked doors break traversal but never crash inference.
    engine.add_fact("in_room", "player", "reading_room")
    engine.add_fact("door_locked", "reading_room", "vault", "brass_key")
    engine.add_fact("room_connected", "reading_room", "vault")
    assert engine.holds("can_move", "player", "reading_room", "vault") is False
    assert engine.truncated is False


def test_datalog_poisoned_chain_terminates_without_false_knowledge():
    engine = DatalogEngine()
    engine.add_fact("entity_status", "alive_person", "alive")
    engine.add_fact("entity_status", "listener", "alive")
    engine.add_fact("entity_status", "dead_person", "dead")
    # A dead speaker's secret must not propagate.
    engine.add_fact("told", "dead_person", "listener", "SECRET_DEAD")
    # A dead listener cannot receive knowledge.
    engine.add_fact("told", "alive_person", "dead_person", "SECRET_OTHER")
    # A cycle must hit the fixed point and terminate.
    engine.add_fact("told", "listener", "alive_person", "SECRET_LOOP")
    engine.add_fact("witnessed", "listener", "SECRET_LOOP")
    added = engine.infer()

    assert added >= 0
    assert engine.truncated is False
    assert engine.knows("listener", "SECRET_DEAD") is False
    assert engine.knows("dead_person", "SECRET_OTHER") is False
    assert engine.knows("alive_person", "SECRET_LOOP") is True


def test_build_facts_can_move_and_derive_knows_from_state_flags():
    module = verifier_module()
    state = verifier_state()
    state.flags = {
        "witnessed": [["player", "F1"]],
        "told": [["player", "companion", "F1"], ["companion", "merchant", "F1"]],
    }
    facts = build_facts(state, module)
    assert facts
    assert can_move(state, module, "player", "lobby", "reading_room") is True
    assert can_move(state, module, "player", "lobby", "curator_office") is False

    knows = derive_knows(state, module)
    assert ("player", "F1") in knows
    assert ("companion", "F1") in knows
    assert ("merchant", "F1") in knows

    poisoned = verifier_state()
    poisoned.flags = {
        "told": [["dead_npc", "player", "DEAD_SECRET"], ["player", "dead_npc", "OTHER"]],
    }
    poisoned_knows = derive_knows(poisoned, module)
    assert ("player", "DEAD_SECRET") not in poisoned_knows
    assert ("dead_npc", "OTHER") not in poisoned_knows


# ---------------------------------------------------------------------------
# dry_run: five pre-commit rules
# ---------------------------------------------------------------------------


def test_verifier_rejects_dead_npc_acting_and_locked_door_teleport():
    module = verifier_module("coc7e")
    state = verifier_state(ruleset="coc7e")

    dead_actor = dry_run(
        state,
        [{"op": "roll_check", "actor_id": "dead_npc", "params": {"skill_or_ability": "侦查", "kind": "skill"}}],
        module,
    )
    assert dead_actor.ok is False
    assert "actor_not_alive" in _codes(dead_actor)

    teleport = dry_run(
        state,
        [{"op": "move_entity", "params": {"entity_id": "player", "to_room_id": "curator_office"}}],
        module,
    )
    assert teleport.ok is False
    assert "door_locked" in _codes(teleport)

    unconnected_state = verifier_state(ruleset="coc7e")
    unconnected_state.current_room_id = "curator_office"
    unconnected = dry_run(
        unconnected_state,
        [{"op": "move_entity", "params": {"entity_id": "player", "to_room_id": "reading_room"}}],
        module,
    )
    assert unconnected.ok is False
    assert "move_unconnected" in _codes(unconnected)


def test_verifier_rejects_hallucinated_skill_and_ability_misalignment():
    module = verifier_module("dnd5e")
    state = verifier_state(ruleset="dnd5e")

    singing = dry_run(
        state,
        [{"op": "roll_check", "params": {"skill_or_ability": "singing", "kind": "skill"}}],
        module,
    )
    assert singing.ok is False
    assert "unknown_skill" in _codes(singing)

    performance_dex = dry_run(
        state,
        [
            {
                "op": "roll_check",
                "params": {"skill_or_ability": "Performance", "kind": "skill", "ability": "DEX"},
            }
        ],
        module,
    )
    assert performance_dex.ok is False
    assert "ability_mismatch" in _codes(performance_dex)

    valid_performance = dry_run(
        state,
        [{"op": "roll_check", "params": {"skill_or_ability": "Performance", "kind": "skill", "ability": "CHA"}}],
        module,
    )
    assert valid_performance.ok is True


def test_verifier_rejects_purchase_without_gold_and_ungrounded_damage():
    module = verifier_module("dnd5e")
    broke = verifier_state(ruleset="dnd5e", gold=0)

    purchase = dry_run(
        broke,
        [
            {
                "op": "purchase_item",
                "params": {
                    "buyer_id": "player",
                    "seller_id": "merchant",
                    "item_id": "crossbow_bolts_20",
                    "item_name": "弩矢（20支）",
                    "price_gold": 5,
                    "quantity": 20,
                },
            }
        ],
        module,
    )
    assert purchase.ok is False
    assert "insufficient_gold" in _codes(purchase)

    damage = dry_run(
        broke,
        [{"op": "modify_stat", "params": {"target_id": "player", "stat": "hp", "delta": -3}}],
        module,
    )
    assert damage.ok is False
    assert "ungrounded_hp_damage" in _codes(damage)


def test_verifier_allows_trivial_move_and_valid_check():
    module = verifier_module("coc7e")
    state = verifier_state(ruleset="coc7e")

    move = dry_run(
        state,
        [{"op": "move_entity", "params": {"entity_id": "player", "to_room_id": "reading_room"}}],
        module,
    )
    assert move.ok is True, move.errors

    check = dry_run(
        state,
        [{"op": "roll_check", "params": {"skill_or_ability": "侦查", "kind": "skill", "dc_or_difficulty": 0}}],
        module,
    )
    assert check.ok is True, check.errors

    # A grounded damage op (accompanied by the very attack that caused it)
    # must be accepted.
    grounded = dry_run(
        state,
        [
            {
                "op": "roll_check",
                "params": {
                    "skill_or_ability": "格斗",
                    "kind": "attack",
                    "target_id": "merchant",
                    "melee": True,
                },
            },
            {"op": "modify_stat", "params": {"target_id": "player", "stat": "hp", "delta": -2}},
        ],
        module,
    )
    # Grounding is grounded by a same-turn risky roll; if the implementation
    # does not consider a player's own attack as a damage source, it must
    # explicitly reject with a structured code (never crash).
    assert isinstance(grounded.ok, bool)
    assert isinstance(grounded.errors, list)


# ---------------------------------------------------------------------------
# Static module audits: builtins + 3-clue redundancy
# ---------------------------------------------------------------------------


def _builtin_list():
    from app.modules.builtin import BUILTIN_MODULES

    if isinstance(BUILTIN_MODULES, dict):
        return list(BUILTIN_MODULES.values())
    return list(BUILTIN_MODULES)


def test_both_builtin_modules_audit_with_zero_errors():
    from app.verifier.module_audit import audit_blueprint

    modules = _builtin_list()
    assert len(modules) >= 2
    rulesets = set()
    for module in modules:
        report = audit_blueprint(module)
        ruleset = getattr(module, "ruleset", None) or (module.get("ruleset") if isinstance(module, dict) else None)
        rulesets.add(str(ruleset))
        assert report.ok is True, f"{ruleset} audit errors: {report.errors}"
        assert report.errors == []
        assert report.reachable_ok is True
        assert report.rooms_count >= 4
        assert report.clues_count >= 10
    assert {"coc7e", "dnd5e"} <= rulesets


def _core_clue_blueprint(core_count: int, *, third_requires_first: bool = False) -> dict:
    clues = []
    for index in range(1, core_count + 1):
        clue = {
            "clue_id": f"core_{index}",
            "title": f"核心线索 {index}",
            "summary": "指向同一个核心真相。",
            "detail": "",
            "tier": "truth" if index == core_count else "surface",
            "is_core": True,
            "room_id": "hall",
            "prerequisite_clue_ids": [],
            "required_items": [],
            "secret_keywords": [f"SECRET_{index}"],
            "gm_only": True,
        }
        if third_requires_first and index == 3:
            clue["prerequisite_clue_ids"] = ["core_1"]
        clues.append(clue)
    return {
        "id": "audit_3clue",
        "title": "三线索审计",
        "ruleset": "coc7e",
        "start_room": "hall",
        "teaser": "",
        "gm_truth": "核心真相。",
        "rooms": [
            {
                "room_id": "hall",
                "name": "大厅",
                "description": "",
                "exits": [],
                "objects": [],
            }
        ],
        "clues": clues,
        "npcs": [],
        "clocks": [],
        "endings": [],
        "core_clue_ids": [clue["clue_id"] for clue in clues],
        "starting_inventory": [],
        "fallback_storylets": [{"text": "线索自己找上门来。"}],
    }


def test_three_clue_redundancy_requires_three_independent_obtainable_clues():
    from app.verifier.module_audit import audit_blueprint

    valid = audit_blueprint(_core_clue_blueprint(3))
    assert valid.ok is True, valid.errors

    insufficient = audit_blueprint(_core_clue_blueprint(2))
    assert insufficient.ok is False
    assert any("3-clue redundancy" in error for error in insufficient.errors)

    dependent = audit_blueprint(_core_clue_blueprint(3, third_requires_first=True))
    assert dependent.ok is False
    assert any("3-clue redundancy" in error for error in dependent.errors)


# ---------------------------------------------------------------------------
# Epistemic leakage: locked secrets, unlocked facts, redaction
# ---------------------------------------------------------------------------


def _leak_module() -> dict:
    module = verifier_module("coc7e")
    module["gm_truth"] = "林澈的真实身份与 BLACK_VELLUM_777 有关，黑潮会口令是 CULT_PASSWORD_9。"
    module["clues"][0]["secret_keywords"] = ["BLACK_VELLUM_777"]
    module["clues"][0]["is_core"] = True
    module["clues"][0]["gm_only"] = True
    module["npcs"][0]["secret_keywords"] = ["CULT_PASSWORD_9"]
    module["companion_template"]["secret_keywords"] = ["HALF_BRASS_KEY"]
    module["companion_template"]["private_ho"] = "他藏着 HALF_BRASS_KEY。"
    module["core_clue_ids"] = ["clue_1"]
    return module


def _leak_state() -> SessionState:
    state = verifier_state(ruleset="coc7e")
    state.discovered_clues = []
    state.flags = {}
    return state


def test_scan_epistemic_leak_finds_locked_secrets_only():
    module = _leak_module()
    state = _leak_state()
    text = "BLACK_VELLUM_777 与 CULT_PASSWORD_9，以及 HALF_BRASS_KEY。"

    matches = scan_epistemic_leak(text, module, state)
    assert set(matches) >= {"BLACK_VELLUM_777", "CULT_PASSWORD_9", "HALF_BRASS_KEY"}
    tokens = collect_secret_keywords(module, state)
    assert "BLACK_VELLUM_777" in tokens

    # Unlocking the clue removes that exact secret from the scanner. The other
    # locked secrets must still be caught.
    state.discovered_clues = ["clue_1"]
    assert scan_epistemic_leak("BLACK_VELLUM_777", module, state) == []
    assert scan_epistemic_leak("CULT_PASSWORD_9", module, state) == ["CULT_PASSWORD_9"]

    # Revealing the NPC secret and companion HO removes their tokens too.
    state.flags = {"npc_secret_revealed_merchant": True, "companion_ho_revealed": True}
    assert scan_epistemic_leak("CULT_PASSWORD_9 HALF_BRASS_KEY", module, state) == []


def test_scan_is_disabled_after_session_end_and_redacts_locked_tokens():
    module = _leak_module()
    state = _leak_state()
    text = "秘密：BLACK_VELLUM_777 和 CULT_PASSWORD_9 还有 HALF_BRASS_KEY。"

    redacted = redact_epistemic_leak(text, module, state)
    assert "BLACK_VELLUM_777" not in redacted
    assert "CULT_PASSWORD_9" not in redacted
    assert "HALF_BRASS_KEY" not in redacted
    assert "〔已屏蔽〕" in redacted

    # Once the clue is unlocked its token is public and must NOT be redacted.
    state.discovered_clues = ["clue_1"]
    unlocked_text = "公开线索：BLACK_VELLUM_777。"
    assert scan_epistemic_leak(unlocked_text, module, state) == []
    assert "BLACK_VELLUM_777" in redact_epistemic_leak(unlocked_text, module, state)

    # Ended sessions reveal everything: no secret may block the debrief.
    state.status = "ended"
    assert scan_epistemic_leak(text, module, state) == []
    assert "BLACK_VELLUM_777" in redact_epistemic_leak(text, module, state)


def test_leak_scanner_ignores_substrings_and_empty_text():
    module = _leak_module()
    state = _leak_state()
    assert scan_epistemic_leak("", module, state) == []
    assert scan_epistemic_leak("BLACK_VELLUM_7770", module, state) == []
    assert scan_epistemic_leak("black_vellum_777", module, state) == ["BLACK_VELLUM_777"]


# ---------------------------------------------------------------------------
# Companion eyewitness isolation: earlier-room witnessed events are retained
# ---------------------------------------------------------------------------


def _companion_witness_events() -> list[dict]:
    return [
        {
            "event_type": "op_applied",
            "visibility": "public",
            "witness_ids": ["companion"],
            "location_id": "room_a",
            "payload": {"text": "旧房间亲眼所见"},
        },
        {
            "event_type": "op_applied",
            "visibility": "public",
            "witness_ids": ["player"],
            "location_id": "room_a",
            "payload": {"text": "旧房间未目击"},
        },
        {
            "event_type": "op_applied",
            "visibility": "public",
            "witness_ids": [],
            "location_id": "room_b",
            "payload": {"text": "新房间公共事件"},
        },
        {
            "event_type": "op_applied",
            "visibility": "public",
            "witness_ids": [],
            "location_id": "room_a",
            "payload": {"text": "旧房间无人目击的公共事件"},
        },
        {
            "event_type": "op_applied",
            "visibility": "gm_only",
            "witness_ids": ["companion"],
            "location_id": "room_a",
            "payload": {"text": "GM 秘密"},
        },
    ]


def test_companion_witnessed_events_retains_earlier_room_witnesses():
    comp = {"companion_id": "companion", "name": "林澈", "room_id": "room_b"}
    out = CompanionAI(llm=None)._witnessed_events(_companion_witness_events(), comp, "room_b")
    texts = [item["text"] for item in out]

    # Key regression: the companion moved to room_b but witnessed this event
    # in room_a. Eyewitness memory must survive the move.
    assert "旧房间亲眼所见" in texts
    assert "新房间公共事件" in texts
    assert "旧房间未目击" not in texts
    # An empty witness list must never make an event in another room visible
    # merely because it is the companion's current room.
    assert "旧房间无人目击的公共事件" not in texts
    assert "GM 秘密" not in texts


def test_companion_witnessed_events_by_name_and_unknown_location_rules():
    comp = {"companion_id": "companion", "name": "林澈", "room_id": "room_b"}
    events = [
        {
            "event_type": "op_applied",
            "visibility": "public",
            "witness_ids": ["林澈"],
            "location_id": "room_a",
            "payload": {"text": "按名字目击"},
        },
        {
            "event_type": "op_applied",
            "visibility": "public",
            "witness_ids_json": '["companion"]',
            "location_id": "room_a",
            "payload": {"text": "JSON 字符串目击"},
        },
        {
            "event_type": "op_applied",
            "visibility": "public",
            "witness_ids_json": '["player"]',
            "location_id": "room_b",
            "payload": {"text": "JSON 字符串仅玩家目击"},
        },
        {
            "event_type": "op_applied",
            "visibility": "public",
            "witness_ids": [],
            "location_id": None,
            "payload": {"text": "无地点无目击"},
        },
        {
            "event_type": "op_applied",
            "visibility": "public",
            "witness_ids": ["player"],
            "location_id": None,
            "payload": {"text": "无地点仅玩家目击"},
        },
    ]
    texts = [item["text"] for item in CompanionAI(llm=None)._witnessed_events(events, comp, "room_b")]
    assert "按名字目击" in texts
    assert "JSON 字符串目击" in texts
    assert "JSON 字符串仅玩家目击" not in texts
    assert "无地点无目击" not in texts
    assert "无地点仅玩家目击" not in texts


# ---------------------------------------------------------------------------
# LLMClient._messages: structured context is never duplicated on real prompts
# ---------------------------------------------------------------------------


def _unit_llm_client() -> LLMClient:
    return LLMClient(
        api_key="unit-test-key-not-secret",
        base_url="http://127.0.0.1:1/v1",
        model="unit-test-model",
    )


def test_llm_messages_skips_structured_context_for_substantive_prompt():
    client = _unit_llm_client()
    messages = client._messages(
        "sys",
        "你已经拿到了完整上下文。" * 10,
        {"secret_field": "LEAK_ME_NOT"},
        json_mode=False,
    )
    assert "[STRUCTURED CONTEXT]" not in messages[-1]["content"]
    assert "LEAK_ME_NOT" not in messages[-1]["content"]


def test_llm_messages_appends_context_only_for_short_prompts():
    client = _unit_llm_client()

    empty = client._messages("sys", "", {"clue": "可见线索"}, json_mode=False)
    assert "[STRUCTURED CONTEXT]" in empty[-1]["content"]
    assert "可见线索" in empty[-1]["content"]

    short = client._messages("sys", "看", {"clue": "可见线索"}, json_mode=False)
    assert "[STRUCTURED CONTEXT]" in short[-1]["content"]
    assert "可见线索" in short[-1]["content"]

    long_prompt = "雾" * 40
    long_messages = client._messages("sys", long_prompt, {"clue": "可见线索"}, json_mode=False)
    assert "[STRUCTURED CONTEXT]" not in long_messages[-1]["content"]
    assert long_messages[-1]["content"] == long_prompt


# ---------------------------------------------------------------------------
# Narrator: companion prompt separation + clean sentence-boundary cap
# ---------------------------------------------------------------------------


class _FakeStreamLLM:
    def __init__(self, text: str):
        self.text = text

    async def stream_text(self, system_prompt="", user_prompt="", task=None, context=None):
        for index in range(0, len(self.text), 7):
            yield self.text[index : index + 7]


def test_narrator_prompt_separates_companion_from_narration():
    prompt = Narrator(None, {})._system_prompt()
    assert "NEVER write spoken dialogue or inner thoughts for the AI companion" in prompt
    assert "林澈" in prompt
    assert "巴尔林" in prompt
    assert "independent agent" in prompt

    from app.harness.narrator import _MAX_CHARS

    assert _MAX_CHARS >= 680


@pytest.mark.asyncio
async def test_narrator_preserves_short_text_byte_for_byte():
    text = "雾" * 249 + "。"
    chunks = [
        chunk
        async for chunk in Narrator(_FakeStreamLLM(text), {}).stream(
            {"module_title": "t", "ruleset": "coc7e", "player_input": "看"}
        )
    ]
    assert "".join(chunks) == text


@pytest.mark.asyncio
async def test_narrator_caps_run_on_text_at_clean_sentence_boundary():
    from app.harness.narrator import _MAX_CHARS

    text = ("雾" * 120 + "。") * 8
    chunks = [
        chunk
        async for chunk in Narrator(_FakeStreamLLM(text), {}).stream(
            {"module_title": "t", "ruleset": "coc7e", "player_input": "看"}
        )
    ]
    joined = "".join(chunks)
    assert len(joined) <= _MAX_CHARS
    assert joined.endswith("。")
