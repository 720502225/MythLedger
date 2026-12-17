"""P0 & P1 end-to-end integrity regression tests for MythLedger.

Covers every defect fixed across Harness/Verifier, Rules Engine/Modules,
CoC 7e Mythos Bestiary/Spells, and API/Repository/Importer:
- Referee sees gm_truth & live NPC secrets in _user_prompt (context ignored!)
- CoC roll_check never overwrites actor's real skill value with dc=12 or 50
- Narrator receives populated room name, exits, objects, and companion.present
- Narrator streaming redacts locked secret tokens BEFORE yielding SSE token frames
- Companion auto-follows on move, keeps multi-turn witnessed history across rooms,
  filters Datalog knows strictly to companion entity, enforces scan_epistemic_leak,
  and executes natural-language delegation with companion's own stats
- Runtime told chain propagates knows(Y, F) end-to-end
- set_flag & interact_object make true/normal endings reachable in both built-ins;
  brass_key is NOT auto-shared on Turn 1; Balin's Lay on Hands has finite charges
- D&D 12-class casting attributes, short/long rest (never resurrects dead),
  concentration_check, shield +5 AC, upcasting, ritual 0-slot, 15 conditions
  (speed_zero blocks move), in_combat lifecycle
- CoC armor reduction, automatic impale on extreme piercing, Dodge vs Fight Back
  tie-breaker, SAN 0-loss no madness, 30+ CoC monsters & 30+ Mythos spells
- API & importer integrity: GET /sessions/{id} public history without private_monologue,
  _compact_spells description, POST /sessions/{id}/rest, DELETE /sessions/{id} &
  DELETE /vault/{id}, GBK .txt rulebook import without mojibake
"""
from __future__ import annotations

import copy
import json
import uuid
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest
from conftest import create_session, derive_sheet, stream_reaction, stream_turn, unwrap_list

from app.harness.companion import CompanionAI
from app.harness.pipeline import TurnPipeline
from app.harness.referee import Referee
from app.memory.cache import create_cache
from app.memory.db import Database
from app.memory.repository import Repository
from app.modules.builtin import get_builtin_modules
from app.rules import coc7e, derive_character, dnd5e
from app.rules.executor import RulesExecutor
from app.rules.models import (
    AtomicOp,
    CharacterState,
    CompanionState,
    InventoryItem,
    NPCState,
    SessionState,
)
from app.verifier.datalog import derive_knows


class SpyRealLLM:
    """Real-like LLM test double (`is_mock=False`) that IGNORES `context`.

    Mirrors ``LLMClient._messages()`` dropping ``context`` whenever
    ``len(user_prompt) >= 40``, guaranteeing prompt assertions prove the real
    LLM actually sees the required text in ``system_prompt`` / ``user_prompt``.
    """

    is_mock = False
    model = "spy-real-llm"

    def __init__(
        self,
        *,
        referee_response: dict[str, Any] | None = None,
        gm_story_response: dict[str, Any] | None = None,
        gm_response: dict[str, Any] | None = None,
        companion_response: dict[str, Any] | None = None,
        narrator_chunks: list[str] | None = None,
    ):
        self.referee_response = referee_response or {
            "ruling_tier": "auto_succeed",
            "ruling_reason": "测试裁决通过。",
            "acting_entity_id": "player",
            "proposed_ops": [],
            "companion_should_speak": False,
            "in_game_minutes_elapsed": 2,
        }
        self.gm_story_response = (
            gm_story_response if gm_story_response is not None else gm_response
        )
        self.companion_response = companion_response or {
            "public_speech": "我先替你盯着门外。",
            "private_monologue": "我不能把钥匙的事说出去。",
            "trust_delta": 0,
            "ho_trigger": False,
        }
        self.narrator_chunks = narrator_chunks or [
            "昏黄的灯光落在木桌上，空气安静得近乎凝固。",
        ]
        self.calls: list[dict[str, Any]] = []
        self.last_usage: dict[str, Any] | None = None

    def _default_gm_story(self) -> dict[str, Any]:
        return {
            "narration": "".join(self.narrator_chunks),
            "state_ops": [],
            "memory_note": None,
            "is_ooc": False,
        }

    def reset_usage(self) -> None:
        self.last_usage = None

    def consume_usage(self) -> dict[str, Any]:
        return {
            "prompt_tokens": 100,
            "completion_tokens": 40,
            "total_tokens": 140,
            "prompt_cache_hit_tokens": 60,
            "prompt_cache_miss_tokens": 40,
            "calls": len(self.calls),
        }

    async def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        task: str = "generic",
        context: dict | None = None,  # deliberately IGNORED!
        model: str | None = None,
        response_schema: Any = None,
    ) -> dict[str, Any]:
        del context, model, response_schema
        self.calls.append(
            {
                "method": "complete_json",
                "task": task,
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
            }
        )
        if task == "companion":
            return copy.deepcopy(self.companion_response)
        if task == "gm_story":
            if isinstance(self.gm_story_response, dict):
                data = copy.deepcopy(self.gm_story_response)
                data.setdefault("narration", "".join(self.narrator_chunks))
                data.setdefault("state_ops", [])
                data.setdefault("memory_note", None)
                data.setdefault("is_ooc", False)
                return data
            return self._default_gm_story()
        if task == "narrator":
            narration = "".join(self.narrator_chunks)
            return {"narration": narration, "text": narration}
        return copy.deepcopy(self.referee_response)

    async def stream_text(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        task: str = "narrator",
        context: dict | None = None,  # deliberately IGNORED!
        model: str | None = None,
    ) -> AsyncIterator[str]:
        del context, model
        self.calls.append(
            {
                "method": "stream_text",
                "task": task,
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
            }
        )
        for chunk in self.narrator_chunks:
            yield chunk


def _builtin_blueprint(module_id: str) -> dict[str, Any]:
    for bp in get_builtin_modules():
        data = bp.model_dump(mode="json") if hasattr(bp, "model_dump") else dict(bp)
        if data.get("id") == module_id:
            return data
    raise AssertionError(f"built-in module {module_id!r} not found")


async def _make_pipeline(tmp_path):
    db_path = tmp_path / "p0_integrity.db"
    db = Database(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    await db.init()
    repo = Repository(db)
    cache = create_cache("memory://")
    await cache.init()
    for bp in get_builtin_modules():
        await repo.seed_module(bp, is_builtin=True)
    pipeline = TurnPipeline(repo, cache, SimpleNamespace(version="1.0.0", mock_llm=False))
    return db, repo, cache, pipeline


# ---------------------------------------------------------------------------
# 1. Referee sees gm_truth & live NPC secrets in _user_prompt (context ignored)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_referee_receives_gm_truth_and_live_npc_secrets_in_user_prompt():
    blueprint = _builtin_blueprint("coc_fogbell_library")
    state = SessionState(
        session_id="ref_truth_s1",
        module_id="coc_fogbell_library",
        ruleset="coc7e",
        current_room_id="lobby",
        player=CharacterState(
            actor_id="player",
            name="调查员",
            ruleset="coc7e",
            attributes={"STR": 55, "CON": 60, "SIZ": 55, "DEX": 60, "APP": 50, "INT": 65, "POW": 55, "EDU": 70, "LUCK": 60},
            skills={"侦查": 75, "图书馆使用": 60},
            hp=11,
            max_hp=11,
            san=55,
            max_san=55,
            luck=60,
        ),
        companion=CompanionState(
            actor_id="companion",
            name="林澈",
            role="古籍修复师",
            room_id="lobby",
            hp=12,
            max_hp=12,
            skills={"图书馆使用": 75, "侦查": 55},
            trust=50,
        ),
        npcs={
            "porter_shen": NPCState(
                actor_id="porter_shen",
                npc_id="porter_shen",
                name="沈伯",
                room_id="lobby",
                status="alive",
                hp=6,
                max_hp=6,
            ),
            "librarian_zhou": NPCState(
                actor_id="librarian_zhou",
                npc_id="librarian_zhou",
                name="周芷兰",
                room_id="reading_room",
                status="dead",  # live state changed from blueprint alive -> dead
                hp=0,
                max_hp=9,
            ),
        },
    )
    spy = SpyRealLLM()
    referee = Referee(spy)
    await referee.propose(state, blueprint, "我检查老向导的衣袋并回忆图书馆传闻。")

    ref_calls = [c for c in spy.calls if c["task"] == "referee"]
    assert ref_calls, "Referee must invoke LLM"
    user_prompt = ref_calls[0]["user_prompt"]
    # gm_truth must be embedded directly in user_prompt (not lost in ignored context)
    assert "顾怀远" in user_prompt and "0217" in user_prompt
    # Live NPC secret merged from blueprint + live status='dead'
    lobby_npcs = [n for n in blueprint["npcs"] if n.get("room_id") == "lobby"]
    assert lobby_npcs, "coc_fogbell_library must have a lobby NPC"
    expected_secret = lobby_npcs[0].get("secret") or ""
    assert expected_secret[:10] in user_prompt
    assert '"status": "dead"' in user_prompt or "'status': 'dead'" in user_prompt


# ---------------------------------------------------------------------------
# 2. CoC roll_check with real LLM never overwrites real skill with dc=12 or 50
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_coc_roll_check_preserves_real_skill_value_never_12_or_50():
    blueprint = _builtin_blueprint("coc_fogbell_library")
    state = SessionState(
        session_id="coc_dc_s1",
        module_id="coc_fogbell_library",
        ruleset="coc7e",
        current_room_id="lobby",
        player=CharacterState(
            actor_id="player",
            name="高侦查调查员",
            ruleset="coc7e",
            attributes={"STR": 50, "CON": 55, "SIZ": 55, "DEX": 60, "APP": 50, "INT": 65, "POW": 55, "EDU": 70, "LUCK": 60},
            skills={"侦查": 78, "图书馆使用": 66},
            hp=11,
            max_hp=11,
            san=55,
            max_san=55,
            luck=60,
        ),
    )
    spy = SpyRealLLM(
        referee_response={
            "ruling_tier": "require_check",
            "ruling_reason": "需要侦查检定。",
            "acting_entity_id": "player",
            "proposed_ops": [
                {
                    "op": "roll_check",
                    "actor_id": "player",
                    "params": {"skill_or_ability": "侦查", "kind": "skill"},
                }
            ],
            "in_game_minutes_elapsed": 3,
        }
    )
    plan = await Referee(spy).propose(state, blueprint, "我仔细侦查书桌缝隙。")
    assert plan.proposed_ops, plan
    dc_param = plan.proposed_ops[0].params.get("dc_or_difficulty")
    assert dc_param in (None, "regular", "hard", "extreme"), f"CoC dc corrupted: {dc_param!r}"

    # Even if an LLM explicitly passes stray integer dc=12 or dc=50, executor MUST use actor skill 78!
    executor = RulesExecutor()
    for raw_dc, expected_target in ((None, 78), ("regular", 78), ("hard", 39), ("extreme", 15), (12, 78), (50, 78)):
        op = AtomicOp(
            op="roll_check",
            actor_id="player",
            params={"skill_or_ability": "侦查", "kind": "skill", "dc_or_difficulty": raw_dc},
        )
        res = executor.execute(state, op, module=blueprint, turn_number=1, seed=42)
        assert res.roll is not None
        assert res.roll.target == expected_target, (
            f"raw_dc={raw_dc!r} produced target={res.roll.target}, expected {expected_target}"
        )


# ---------------------------------------------------------------------------
# 3. Narrator receives populated room name, exits, objects & companion.present
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_narrator_receives_populated_room_exits_objects_and_companion_present(tmp_path):
    db, repo, cache, pipeline = await _make_pipeline(tmp_path)
    try:
        sheet = derive_character(
            "coc7e",
            {
                "name": "测试调查员",
                "occupation": "私家侦探",
                "attributes": {
                    "STR": 55, "CON": 60, "SIZ": 55, "DEX": 60, "APP": 50,
                    "INT": 65, "POW": 55, "EDU": 70, "LUCK": 60,
                },
                "skills": {"侦查": 60, "图书馆使用": 60},
            },
        )
        created = await pipeline.create_session(
            "coc_fogbell_library", sheet, seed=101, enable_companion=True
        )
        session_id = created["session_id"]

        spy = SpyRealLLM()
        body = {
            "client_request_id": uuid.uuid4().hex,
            "player_input": "我环顾大厅四周，看看出口与桌面物件。",
            "mode": "normal",
        }
        async for _ in pipeline.stream_turn(session_id, body, llm=spy, seed=102):
            pass

        nar_calls = [c for c in spy.calls if c["task"] in {"gm_story", "narrator"}]
        assert nar_calls, "GM Story / Narrator must be invoked"
        user_prompt = nar_calls[-1]["user_prompt"]
        assert "一楼大堂" in user_prompt
        assert "主阅览室" in user_prompt or "阅览室" in user_prompt
        assert "染血值班簿" in user_prompt or "值班簿" in user_prompt
        assert '"present": true' in user_prompt

        # Now move companion to a different room and verify companion.present becomes False!
        snap = await repo.get_snapshot(session_id)
        snap["companion"]["room_id"] = "underground_vault"
        await repo.save_snapshot(session_id, int(snap.get("turn_number") or 1), snap)
        await cache.delete_view(session_id)

        spy2 = SpyRealLLM()
        body2 = {
            "client_request_id": uuid.uuid4().hex,
            "player_input": "我留在原地倾听雨声。",
            "mode": "normal",
        }
        async for _ in pipeline.stream_turn(session_id, body2, llm=spy2, seed=103):
            pass
        nar_calls2 = [c for c in spy2.calls if c["task"] in {"gm_story", "narrator"}]
        assert nar_calls2
        assert '"present": false' in nar_calls2[-1]["user_prompt"]
    finally:
        await cache.close()
        await db.dispose()


# ---------------------------------------------------------------------------
# 4. Narrator streaming redacts locked secrets BEFORE yielding SSE token frames
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_narrator_streaming_redacts_locked_secrets_before_yielding_sse_tokens(tmp_path):
    db, repo, cache, pipeline = await _make_pipeline(tmp_path)
    try:
        sheet = derive_character(
            "coc7e",
            {
                "name": "防剧透测试员",
                "occupation": "私家侦探",
                "attributes": {
                    "STR": 55, "CON": 60, "SIZ": 55, "DEX": 60, "APP": 50,
                    "INT": 65, "POW": 55, "EDU": 70, "LUCK": 60,
                },
                "skills": {"侦查": 60},
            },
        )
        created = await pipeline.create_session(
            "coc_fogbell_library", sheet, seed=201, enable_companion=True
        )
        session_id = created["session_id"]

        # Stream a secret split across chunks (both 0217 and companion's secret keyword!)
        spy = SpyRealLLM(
            narrator_chunks=[
                "墙角闪过一道暗光，",
                "似乎藏着密码 02",
                "17 与老馆长外甥的秘密。",
                "雨声敲打着玻璃窗。",
            ]
        )
        body = {
            "client_request_id": uuid.uuid4().hex,
            "player_input": "我站在大堂里观察墙面。",
            "mode": "normal",
        }
        token_chunks: list[str] = []
        done_payload: dict[str, Any] = {}
        async for frame in pipeline.stream_turn(session_id, body, llm=spy, seed=202):
            if frame.get("event") == "token":
                data = frame.get("data") or {}
                token_chunks.append(str(data.get("delta") or data.get("text") or ""))
            elif frame.get("event") == "done":
                done_payload = frame.get("data") or {}

        streamed_joined = "".join(token_chunks)
        assert streamed_joined, "Narrator must stream non-empty token frames"
        assert "0217" not in streamed_joined, f"Leaked 0217 in SSE tokens: {streamed_joined!r}"
        assert "老馆长外甥" not in streamed_joined, f"Leaked HO secret in SSE tokens: {streamed_joined!r}"
        assert "0217" not in str(done_payload.get("narration") or "")
        assert "老馆长外甥" not in str(done_payload.get("narration") or "")
    finally:
        await cache.close()
        await db.dispose()


# ---------------------------------------------------------------------------
# 5. Companion: auto-follow, multi-turn memory, strict knows, leak guard,
#    and natural-language delegation with companion's own stats
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_companion_follows_retains_history_filters_knows_guards_leaks_and_delegates(tmp_path):
    db, repo, cache, pipeline = await _make_pipeline(tmp_path)
    try:
        # Give player LOW 图书馆使用 (20) so we can distinguish from 林澈's 75!
        sheet = derive_character(
            "coc7e",
            {
                "name": "队友协同测试员",
                "occupation": "私家侦探",
                "attributes": {
                    "STR": 50, "CON": 55, "SIZ": 55, "DEX": 55, "APP": 50,
                    "INT": 60, "POW": 55, "EDU": 60, "LUCK": 60,
                },
                "skills": {"侦查": 50, "图书馆使用": 20},
            },
        )
        created = await pipeline.create_session(
            "coc_fogbell_library", sheet, seed=301, enable_companion=True
        )
        session_id = created["session_id"]

        # Turn 1 (in lobby): companion witnesses event in lobby
        spy1 = SpyRealLLM(
            referee_response={
                "ruling_tier": "auto_succeed",
                "ruling_reason": "玩家观察大堂。",
                "acting_entity_id": "player",
                "proposed_ops": [],
                "companion_should_speak": True,
                "in_game_minutes_elapsed": 2,
            },
            narrator_chunks=["大堂的铜钟发出一声低鸣，桌面摊开着值班簿。"],
        )
        async for _ in pipeline.stream_turn(
            session_id,
            {"client_request_id": uuid.uuid4().hex, "player_input": "我在大堂查看铜钟。", "mode": "normal"},
            llm=spy1,
            seed=302,
        ):
            pass

        # Turn 2: player moves lobby -> reading_room; companion (trust=50 >= 30) MUST auto-follow!
        spy2 = SpyRealLLM(
            referee_response={
                "ruling_tier": "auto_succeed",
                "ruling_reason": "前往主阅览室。",
                "acting_entity_id": "player",
                "proposed_ops": [],
                "companion_should_speak": True,
                "in_game_minutes_elapsed": 2,
            },
            gm_story_response={
                "narration": "你们穿过拱门进入主阅览室。",
                "state_ops": [
                    {
                        "op": "move_entity",
                        "actor_id": "player",
                        "params": {"entity_id": "player", "to_room_id": "reading_room"},
                    }
                ],
                "memory_note": None,
                "is_ooc": False,
            },
            narrator_chunks=["你们穿过拱门进入主阅览室。"],
        )
        async for _ in pipeline.stream_turn(
            session_id,
            {"client_request_id": uuid.uuid4().hex, "player_input": "我前往主阅览室。", "mode": "normal"},
            llm=spy2,
            seed=303,
        ):
            pass

        snap_after_move = await repo.get_snapshot(session_id)
        assert snap_after_move["current_room_id"] == "reading_room"
        assert snap_after_move["companion"]["room_id"] == "reading_room", "Companion must auto-follow player!"

        # Fixed turn order: legacy end-of-turn commentary is no longer injected.
        assert not [c for c in spy2.calls if c["task"] == "companion"]
        # Companion witness memory across rooms still reaches CompanionAI when
        # it is invoked (directly or on its own independent turn).
        companion_module = _builtin_blueprint("coc_fogbell_library")
        events_all = await repo.get_events(session_id, limit=200)
        knows = derive_knows(snap_after_move, companion_module, events_all)
        comp_spy = SpyRealLLM()
        comp_resp = await CompanionAI(comp_spy).respond(
            snap_after_move,
            companion_module,
            events_all,
            knows,
            "我前往主阅览室。",
            delegated=True,
        )
        assert comp_resp.public_speech
        comp_calls = [c for c in comp_spy.calls if c["task"] == "companion"]
        assert comp_calls, "Companion must retain witnessed history"
        assert "大堂" in comp_calls[-1]["user_prompt"] or "铜钟" in comp_calls[-1]["user_prompt"]

        # Turn 3: Natural-language delegation ("让林澈去查图书馆使用") in mode="normal"
        # MUST keep actor_id="companion" and roll 林澈's real skill (75), NOT player's 20!
        spy3 = SpyRealLLM(
            referee_response={
                "ruling_tier": "require_check",
                "ruling_reason": "林澈协助查阅古籍索引。",
                "acting_entity_id": "companion",
                "proposed_ops": [
                    {
                        "op": "roll_check",
                        "actor_id": "companion",
                        "params": {"skill_or_ability": "图书馆使用", "kind": "skill"},
                    }
                ],
                "companion_should_speak": True,
                "in_game_minutes_elapsed": 5,
            }
        )
        done3: dict[str, Any] = {}
        async for frame in pipeline.stream_turn(
            session_id,
            {
                "client_request_id": uuid.uuid4().hex,
                "player_input": "让林澈去查阅图书馆使用索引。",
                "mode": "normal",
            },
            llm=spy3,
            seed=304,
        ):
            if frame.get("event") == "done":
                done3 = frame.get("data") or {}
        rolls = done3.get("dice_rolls") or (done3.get("pending_reaction") and [done3["pending_reaction"]]) or []
        assert rolls, f"Expected companion dice roll, got done={done3}"
        first_roll = rolls[0]
        target_val = first_roll.get("target") or first_roll.get("skill_value")
        assert int(target_val) == 75, f"Delegation must roll 林澈's skill 75, got {first_roll}"
    finally:
        await cache.close()
        await db.dispose()


@pytest.mark.asyncio
async def test_companion_strict_knows_isolation_and_epistemic_leak_guard_on_kindness():
    blueprint = _builtin_blueprint("coc_fogbell_library")
    state = SessionState(
        session_id="comp_iso_s1",
        module_id="coc_fogbell_library",
        ruleset="coc7e",
        current_room_id="lobby",
        player=CharacterState(actor_id="player", name="调查员", ruleset="coc7e", hp=10, max_hp=10),
        companion=CompanionState(
            actor_id="companion",
            name="林澈",
            role="古籍修复师",
            room_id="lobby",
            hp=12,
            max_hp=12,
            trust=50,  # below 60 HO threshold!
        ),
    )
    spy = SpyRealLLM(
        companion_response={
            "public_speech": "谢谢你愿意一起帮助我，其实密码是 0217，我怀里藏着半枚铜钥匙，我是老馆长外甥。",
            "private_monologue": "我差点说漏嘴了。",
            "trust_delta": 2,
            "ho_trigger": False,
        }
    )
    mixed_knows = {
        ("player", "PLAYER_ONLY_FACT_ALPHA"),
        ("librarian_zhou", "NPC_ONLY_FACT_BETA"),
        ("companion", "COMPANION_OWN_FACT_GAMMA"),
    }
    resp = await CompanionAI(spy).respond(
        state,
        blueprint,
        events=[],
        knows=mixed_knows,
        player_input="林澈，谢谢你，我们一起互相帮助，我向你道歉。",
    )
    comp_calls = [c for c in spy.calls if c["task"] == "companion"]
    assert comp_calls
    prompt = comp_calls[0]["user_prompt"]
    assert "COMPANION_OWN_FACT_GAMMA" in prompt
    assert "PLAYER_ONLY_FACT_ALPHA" not in prompt
    assert "NPC_ONLY_FACT_BETA" not in prompt
    # Kindness words MUST NOT disable leak redaction!
    assert "0217" not in resp.public_speech
    assert "半枚铜钥匙" not in resp.public_speech
    assert "老馆长外甥" not in resp.public_speech


# ---------------------------------------------------------------------------
# 6. Runtime `told` chain propagates knows(Y, F) end-to-end
# ---------------------------------------------------------------------------
def test_runtime_told_chain_propagates_knows_end_to_end():
    blueprint = _builtin_blueprint("coc_fogbell_library")
    state = SessionState(
        session_id="told_s1",
        module_id="coc_fogbell_library",
        ruleset="coc7e",
        current_room_id="lobby",
        player=CharacterState(actor_id="player", name="调查员", ruleset="coc7e", hp=10, max_hp=10),
        companion=CompanionState(
            actor_id="companion", name="林澈", role="古籍修复师", room_id="lobby", hp=12, max_hp=12
        ),
        npcs={
            "porter_shen": NPCState(
                actor_id="porter_shen", npc_id="porter_shen", name="沈伯", room_id="lobby", status="alive", hp=6, max_hp=6
            )
        },
        flags={
            "told_facts": [
                {"from": "player", "to": "companion", "fact": "fact_clock_stopped"},
                {"from": "companion", "to": "porter_shen", "fact": "fact_clock_stopped"},
            ]
        },
    )
    # Player witnessed the initial fact in turn events, plus test op_applied.payload.state_delta share_fact_id
    events = [
        {
            "id": "fact_clock_stopped",
            "event_type": "narration",
            "location_id": "lobby",
            "visibility": "public",
            "witness_ids": ["player"],
            "payload": {"text": "挂钟停在两点十七分。"},
        },
        {
            "id": "ev_share_1",
            "event_type": "op_applied",
            "actor_id": "player",
            "location_id": "lobby",
            "visibility": "public",
            "witness_ids": ["player", "companion"],
            "payload": {
                "op": "adjust_npc_relation",
                "state_delta": {"share_fact_id": "fact_delta_clue", "target_id": "companion"},
            },
        },
        {
            "id": "fact_delta_clue",
            "event_type": "narration",
            "location_id": "lobby",
            "visibility": "public",
            "witness_ids": ["player"],
            "payload": {"text": "桌角刻着编号。"},
        },
    ]
    knows = derive_knows(state, blueprint, events)
    assert ("player", "fact_clock_stopped") in knows
    assert ("companion", "fact_clock_stopped") in knows
    assert ("porter_shen", "fact_clock_stopped") in knows
    assert ("companion", "fact_delta_clue") in knows


# ---------------------------------------------------------------------------
# 7. set_flag + interact_object -> True/Normal endings reachable in both
#    built-ins; brass_key NOT shared on Turn 1; Lay on Hands finite charges
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_set_flag_interact_object_and_endings_reachable_in_both_builtins():
    from app.harness.director import Director

    executor = RulesExecutor()
    director = Director()

    # --- CoC 7e: coc_fogbell_library ---
    coc_bp = _builtin_blueprint("coc_fogbell_library")
    coc_state = SessionState(
        session_id="end_coc_s1",
        module_id="coc_fogbell_library",
        ruleset="coc7e",
        current_room_id="lobby",
        player=CharacterState(actor_id="player", name="调查员", ruleset="coc7e", hp=11, max_hp=11, san=55, max_san=55),
        companion=CompanionState(
            actor_id="companion",
            name="林澈",
            role="古籍修复师",
            room_id="lobby",
            hp=12,
            max_hp=12,
            trust=50,
            inventory=[
                InventoryItem(item_id="brass_key", name="黄铜钥匙（半枚）", item_type="key")
            ],
        ),
    )

    # Turn 1: brass_key lives ONLY in Lin Che's private inventory -> player CANNOT unlock curator_office by key!
    unlock_try = executor.execute(
        coc_state,
        AtomicOp(
            op="unlock_door",
            actor_id="player",
            params={"room_a": "lobby", "room_b": "curator_office", "method": "key", "key_item_id": "brass_key"},
        ),
        module=coc_bp,
        turn_number=1,
        seed=11,
    )
    assert unlock_try.success is False, "brass_key in companion private inventory must NOT auto-share on Turn 1!"

    # interact_object picks up uv_torch deterministically in reading_room
    coc_state.current_room_id = "reading_room"
    pickup_res = executor.execute(
        coc_state,
        AtomicOp(op="interact_object", actor_id="player", params={"object_id": "uv_torch", "pickup": True}),
        module=coc_bp,
        turn_number=1,
        seed=12,
    )
    assert pickup_res.success is True, pickup_res.description
    assert any(it.item_id == "uv_torch" for it in coc_state.player.inventory)
    assert coc_state.room_objects["reading_room"]["uv_torch"]["interacted"] is True

    # Normal ending reachable via set_flag + unlocked clue
    coc_normal = coc_state.model_copy(deep=True)
    coc_normal.discovered_clues.append("clue_library_index")
    f_esc = executor.execute(
        coc_normal,
        AtomicOp(op="set_flag", actor_id="player", params={"key": "escaped_library", "value": True}),
        module=coc_bp,
        turn_number=2,
        seed=13,
    )
    assert f_esc.success is True
    dir_normal = await director.evaluate(coc_normal, coc_bp, {})
    assert (dir_normal.get("ending") or {}).get("kind") == "normal_end"

    # True ending reachable via set_flag + unlocked clues
    coc_true = coc_state.model_copy(deep=True)
    coc_true.discovered_clues.extend(["clue_contract_truth", "clue_curator_alive"])
    for key in ("contract_burned", "curator_rescued"):
        r = executor.execute(
            coc_true,
            AtomicOp(op="set_flag", actor_id="player", params={"key": key, "value": True}),
            module=coc_bp,
            turn_number=3,
            seed=14,
        )
        assert r.success is True
    dir_true = await director.evaluate(coc_true, coc_bp, {})
    assert (dir_true.get("ending") or {}).get("kind") == "true_end"

    # --- D&D 5e: dnd_ashen_spire ---
    dnd_bp = _builtin_blueprint("dnd_ashen_spire")
    comp_tpl = dnd_bp["companion_template"]
    lay_item = next(
        (it for it in comp_tpl.get("inventory", []) if it.get("item_id") == "lay_on_hands"),
        None,
    )
    assert lay_item is not None
    assert lay_item.get("consumable") is True
    assert int(lay_item.get("charges") or 0) == 5

    dnd_state = SessionState(
        session_id="end_dnd_s1",
        module_id="dnd_ashen_spire",
        ruleset="dnd5e",
        current_room_id="ash_market",
        player=CharacterState(actor_id="player", name="冒险者", ruleset="dnd5e", hp=5, max_hp=20),
        companion=CompanionState(
            actor_id="companion",
            name="巴尔林",
            role="矮人圣武士",
            room_id="ash_market",
            hp=10,
            max_hp=22,
            inventory=[InventoryItem.model_validate(lay_item)],
        ),
    )
    # Using Lay on Hands decrements finite charges from 5 down to 0 and then fails!
    for expected_left in (4, 3, 2, 1, 0):
        dnd_state.companion.hp = 10
        res = executor.execute(
            dnd_state,
            AtomicOp(op="use_item", actor_id="companion", params={"item_id": "lay_on_hands", "target_id": "companion"}),
            module=dnd_bp,
            turn_number=1,
            seed=20 + expected_left,
        )
        assert res.success is True, res.description
        remaining_items = [it for it in dnd_state.companion.inventory if it.item_id == "lay_on_hands"]
        if expected_left > 0:
            assert remaining_items and remaining_items[0].charges == expected_left
        else:
            assert not remaining_items or (remaining_items[0].charges or 0) == 0
    exhausted = executor.execute(
        dnd_state,
        AtomicOp(op="use_item", actor_id="companion", params={"item_id": "lay_on_hands", "target_id": "companion"}),
        module=dnd_bp,
        turn_number=2,
        seed=30,
    )
    assert exhausted.success is False, "Depleted Lay on Hands must not grant infinite healing!"

    # True & Normal endings reachable in dnd_ashen_spire via set_flag
    dnd_normal = dnd_state.model_copy(deep=True)
    dnd_normal.discovered_clues.append("clue_market_rumor")
    executor.execute(
        dnd_normal,
        AtomicOp(op="set_flag", actor_id="player", params={"key": "escaped_spire", "value": True}),
        module=dnd_bp,
        turn_number=3,
        seed=31,
    )
    assert (await director.evaluate(dnd_normal, dnd_bp, {})).get("ending", {}).get("kind") == "normal_end"

    dnd_true = dnd_state.model_copy(deep=True)
    dnd_true.discovered_clues.extend(["clue_altar_pact", "clue_priest_phylactery"])
    for key in ("seal_reforged", "holy_symbol_recovered"):
        executor.execute(
            dnd_true,
            AtomicOp(op="set_flag", actor_id="player", params={"key": key, "value": True}),
            module=dnd_bp,
            turn_number=4,
            seed=32,
        )
    assert (await director.evaluate(dnd_true, dnd_bp, {})).get("ending", {}).get("kind") == "true_end"


# ---------------------------------------------------------------------------
# 8. D&D 5e: 12-class casting attributes, short/long rest (never resurrects
#    dead), concentration_check, shield +5 AC, upcasting, ritual 0-slot,
#    15 conditions (speed_zero blocks move), in_combat lifecycle
# ---------------------------------------------------------------------------
def test_dnd_12_class_casting_attributes_never_guess_max_stat():
    executor = RulesExecutor()
    bp = _builtin_blueprint("dnd_ashen_spire")
    # Set INT artificially high (18) while CHA=14, WIS=12 so guessing max() would wrongly pick INT!
    skewed_attrs = {"STR": 10, "DEX": 12, "CON": 12, "INT": 18, "WIS": 12, "CHA": 14}
    expected = {
        "bard": "CHA",
        "paladin": "CHA",
        "sorcerer": "CHA",
        "warlock": "CHA",
        "cleric": "WIS",
        "druid": "WIS",
        "ranger": "WIS",
        "wizard": "INT",
    }
    for class_id, expected_ability in expected.items():
        actor = CharacterState(
            actor_id="player",
            name=f"test_{class_id}",
            ruleset="dnd5e",
            class_name=class_id,
            level=3,
            attributes=dict(skewed_attrs),
        )
        state = SessionState(
            session_id=f"cast_{class_id}",
            module_id="dnd_ashen_spire",
            ruleset="dnd5e",
            current_room_id="ash_market",
            player=actor,
        )
        info = executor._caster_spellcasting(state, "player", actor, bp, {})
        assert info["ability"] == expected_ability, (
            f"Class {class_id!r} used casting ability {info['ability']!r}, expected {expected_ability!r}"
        )


def test_dnd_short_rest_and_long_rest_never_resurrect_dead():
    # Wizard (long-rest caster) vs Warlock (short-rest Pact Magic)
    wizard = CharacterState(
        actor_id="wiz",
        name="法师",
        ruleset="dnd5e",
        class_name="wizard",
        level=4,
        attributes={"STR": 8, "DEX": 14, "CON": 14, "INT": 16, "WIS": 10, "CHA": 10},
        hp=10,
        max_hp=24,
        hit_dice_remaining=4,
        spell_slots={"1": 0, "2": 0},
        max_spell_slots={"1": 4, "2": 3},
    )
    sr_wiz = dnd5e.short_rest(wizard, hit_dice=1, seed=7)
    assert sr_wiz["hp_after"] > 10
    assert wizard.hit_dice_remaining == 3
    # Wizard long-rest spell slots must NOT be refilled on short rest!
    assert wizard.spell_slots["1"] == 0 and wizard.spell_slots["2"] == 0

    warlock = CharacterState(
        actor_id="lock",
        name="邪术师",
        ruleset="dnd5e",
        class_name="warlock",
        level=3,
        attributes={"STR": 8, "DEX": 14, "CON": 14, "INT": 10, "WIS": 10, "CHA": 16},
        hp=12,
        max_hp=22,
        hit_dice_remaining=3,
        spell_slots={"2": 0},
        max_spell_slots={"2": 2},
    )
    dnd5e.short_rest(warlock, hit_dice=0, seed=8)
    assert warlock.spell_slots["2"] == 2, "Warlock Pact slots MUST recharge on short rest"

    # Long rest restores max(1, level // 2) hit dice (capped at level) for alive actor
    wizard.hit_dice_remaining = 1
    dnd5e.long_rest(wizard)
    assert wizard.hp == 24
    assert wizard.hit_dice_remaining == 3  # 1 + (4 // 2) = 3 <= 4
    assert wizard.spell_slots["1"] == 4

    # Long rest MUST NEVER resurrect a dead actor!
    dead_hero = CharacterState(
        actor_id="fallen",
        name="阵亡者",
        ruleset="dnd5e",
        class_name="fighter",
        level=3,
        hp=0,
        max_hp=28,
        status="dead",
        conditions=[{"name": "dead"}],
    )
    lr_dead = dnd5e.long_rest(dead_hero)
    assert dead_hero.status == "dead"
    assert dead_hero.hp == 0
    assert lr_dead.get("resurrected", False) is False


def test_dnd_concentration_shield_upcasting_ritual_and_conditions():
    from app.rules.executor import _actor_ac

    executor = RulesExecutor()
    bp = _builtin_blueprint("dnd_ashen_spire")
    state = SessionState(
        session_id="dnd_mech_s1",
        module_id="dnd_ashen_spire",
        ruleset="dnd5e",
        current_room_id="ash_market",
        player=CharacterState(
            actor_id="player",
            name="施法者",
            ruleset="dnd5e",
            class_name="wizard",
            level=5,
            attributes={"STR": 8, "DEX": 14, "CON": 10, "INT": 16, "WIS": 12, "CHA": 10},
            hp=30,
            max_hp=30,
            ac=12,
            spell_slots={"1": 4, "2": 3, "3": 2},
            max_spell_slots={"1": 4, "2": 3, "3": 2},
            known_spells=["shield", "magic_missile", "detect_magic", "bless"],
            concentration="bless",
        ),
        npcs={
            "target_dummy": NPCState(
                actor_id="target_dummy",
                npc_id="target_dummy",
                name="测试靶",
                room_id="ash_market",
                status="alive",
                hp=60,
                max_hp=60,
                ac=10,
                zone="mid",
            )
        },
    )

    # 1) Shield +5 AC reflected directly in _actor_ac
    assert _actor_ac(state.player, state) == 12
    shield_res = executor.execute(
        state,
        AtomicOp(op="cast_srd_spell", actor_id="player", params={"spell_id": "shield", "slot_level": 1}),
        module=bp,
        turn_number=1,
        seed=10,
    )
    assert shield_res.success is True, shield_res.description
    assert _actor_ac(state.player, state) == 17, "Shield MUST grant +5 AC in _actor_ac!"

    # 2) Upcasting magic_missile: 3rd-level slot fires 5 darts vs 1st-level 3 darts!
    state.npcs["target_dummy"].hp = 60
    mm_lv1 = executor.execute(
        state,
        AtomicOp(
            op="cast_srd_spell",
            actor_id="player",
            target_id="target_dummy",
            params={"spell_id": "magic_missile", "slot_level": 1, "target_id": "target_dummy"},
        ),
        module=bp,
        turn_number=2,
        seed=11,
    )
    assert mm_lv1.success is True
    dmg_lv1 = 60 - state.npcs["target_dummy"].hp
    state.npcs["target_dummy"].hp = 60
    mm_lv3 = executor.execute(
        state,
        AtomicOp(
            op="cast_srd_spell",
            actor_id="player",
            target_id="target_dummy",
            params={"spell_id": "magic_missile", "slot_level": 3, "target_id": "target_dummy"},
        ),
        module=bp,
        turn_number=3,
        seed=11,
    )
    assert mm_lv3.success is True
    assert state.player.spell_slots["3"] == 1
    dmg_lv3 = 60 - state.npcs["target_dummy"].hp
    assert dmg_lv1 > 0 and dmg_lv3 > dmg_lv1, (
        f"Upcast Lv3 magic_missile ({dmg_lv3}) must out-damage Lv1 ({dmg_lv1})"
    )

    # 3) Ritual casting consumes 0 spell slots
    slots_before = dict(state.player.spell_slots)
    ritual_res = executor.execute(
        state,
        AtomicOp(op="cast_srd_spell", actor_id="player", params={"spell_id": "detect_magic", "ritual": True}),
        module=bp,
        turn_number=4,
        seed=12,
    )
    assert ritual_res.success is True, ritual_res.description
    assert state.player.spell_slots == slots_before, "Ritual casting MUST consume 0 spell slots!"

    # 4) Concentration check triggered automatically on massive damage (CON=10, DC=max(10, 26//2)=13 -> 25 dmg)
    state.player.concentration = "bless"
    dmg_res = executor.execute(
        state,
        AtomicOp(op="modify_stat", actor_id="player", target_id="player", params={"stat": "hp", "delta": -26}),
        module=bp,
        turn_number=5,
        seed=99,
    )
    assert dmg_res.success is True
    conc_info = dmg_res.state_delta.get("concentration_check")
    assert conc_info is not None, "Taking damage while concentrating must trigger concentration_check"
    assert int(conc_info.get("dc") or 0) == 13
    if not conc_info.get("maintained"):
        assert state.player.concentration is None

    # 5) 15 conditions: speed_zero (paralyzed/grappled/restrained) MUST block move_entity!
    assert len(dnd5e.CONDITION_EFFECTS) >= 15
    apply_res = executor.execute(
        state,
        AtomicOp(
            op="apply_condition",
            actor_id="player",
            target_id="player",
            params={"condition": "restrained", "duration_turns": 1},
        ),
        module=bp,
        turn_number=6,
        seed=13,
    )
    assert apply_res.success is True
    blocked_move = executor.execute(
        state,
        AtomicOp(op="move_entity", actor_id="player", params={"entity_id": "player", "to_room_id": "belfry_gate"}),
        module=bp,
        turn_number=6,
        seed=14,
    )
    assert blocked_move.success is False, "speed_zero condition (restrained) MUST block move_entity!"

    # tick_conditions expires 1-turn condition so movement works again
    expired = executor.tick_conditions(state, turn_number=7)
    assert expired, "tick_conditions must expire 1-turn condition"
    ok_move = executor.execute(
        state,
        AtomicOp(op="move_entity", actor_id="player", params={"entity_id": "player", "to_room_id": "belfry_gate"}),
        module=bp,
        turn_number=7,
        seed=15,
    )
    assert ok_move.success is True


@pytest.mark.asyncio
async def test_dnd_in_combat_activation_and_clearing_lifecycle(tmp_path):
    db, repo, cache, pipeline = await _make_pipeline(tmp_path)
    try:
        sheet = derive_character(
            "dnd5e",
            {
                "name": "战士测试",
                "class_id": "fighter",
                "race": "human",
                "level": 3,
                "attributes": {"STR": 16, "DEX": 12, "CON": 14, "INT": 10, "WIS": 10, "CHA": 10},
                "skills": {"Athletics": 5},
                "known_spells": [],
            },
        )
        created = await pipeline.create_session(
            "dnd_ashen_spire", sheet, seed=401, enable_companion=True
        )
        session_id = created["session_id"]

        # Place player in belfry_gate with a single live hostile NPC (kill the second so 1 enemy remains)
        snap = await repo.get_snapshot(session_id)
        snap["current_room_id"] = "belfry_gate"
        snap["companion"]["room_id"] = "belfry_gate"
        hostiles = [
            nid for nid, npc in snap["npcs"].items()
            if npc.get("room_id") == "belfry_gate" and npc.get("attitude") == "hostile"
        ]
        assert hostiles
        primary_enemy = hostiles[0]
        for extra in hostiles[1:]:
            snap["npcs"][extra]["status"] = "dead"
            snap["npcs"][extra]["hp"] = 0
        snap["npcs"][primary_enemy]["hp"] = 40
        await repo.save_snapshot(session_id, 0, snap)
        await cache.delete_view(session_id)

        # Turn 1: attack hostile -> state.in_combat MUST activate (True)!
        spy1 = SpyRealLLM(
            referee_response={
                "ruling_tier": "auto_succeed",
                "ruling_reason": "向腐化守卫发起近战攻击。",
                "acting_entity_id": "player",
                "proposed_ops": [],
                "in_game_minutes_elapsed": 1,
            },
            gm_story_response={
                "narration": "你挥剑砍向腐化守卫，剑刃在它的甲胄上划出一道伤口。",
                "state_ops": [
                    {
                        "op": "modify_stat",
                        "actor_id": "player",
                        "target_id": primary_enemy,
                        "params": {"stat": "hp", "delta": -5},
                    }
                ],
                "memory_note": None,
                "is_ooc": False,
            },
        )
        async for _ in pipeline.stream_turn(
            session_id,
            {"client_request_id": uuid.uuid4().hex, "player_input": "我挥剑砍向守卫！", "mode": "normal"},
            llm=spy1,
            seed=402,
        ):
            pass
        snap1 = await repo.get_snapshot(session_id)
        assert snap1.get("in_combat") is True, "Attacking a hostile NPC must activate in_combat=True"
        # Combat uses strict initiative rotation: this test focuses on the
        # in_combat lifecycle, so hand ownership back to the player for turn 2.
        snap1["active_turn_actor"] = "player"
        snap1["spotlight_actor"] = "player"
        snap1["turn_phase"] = "awaiting_player"
        await repo.save_snapshot(session_id, 1, snap1)
        await cache.delete_view(session_id)

        # Turn 2: finish off the sole remaining hostile -> state.in_combat MUST clear (False)!
        spy2 = SpyRealLLM(
            referee_response={
                "ruling_tier": "auto_succeed",
                "ruling_reason": "最后一击放倒腐化守卫。",
                "acting_entity_id": "player",
                "proposed_ops": [],
                "in_game_minutes_elapsed": 1,
            },
            gm_story_response={
                "narration": "你补上一记致命重斩，腐化守卫轰然倒地。",
                "state_ops": [
                    {
                        "op": "modify_stat",
                        "actor_id": "player",
                        "target_id": primary_enemy,
                        "params": {"stat": "hp", "delta": -100},
                    }
                ],
                "memory_note": None,
                "is_ooc": False,
            },
        )
        async for _ in pipeline.stream_turn(
            session_id,
            {"client_request_id": uuid.uuid4().hex, "player_input": "我补上一记致命重斩！", "mode": "normal"},
            llm=spy2,
            seed=403,
        ):
            pass
        snap2 = await repo.get_snapshot(session_id)
        assert snap2["npcs"][primary_enemy]["status"] == "dead"
        assert snap2.get("in_combat") is False, "Defeating all room hostiles must clear in_combat=False"
    finally:
        await cache.close()
        await db.dispose()


# ---------------------------------------------------------------------------
# 9. CoC 7e: armor reduction, automatic impale, opposed combat tie-breaker,
#    SAN 0-loss no madness, 30+ monsters & 30+ Mythos spells
# ---------------------------------------------------------------------------
def test_coc_armor_reduction_auto_impale_opposed_tiebreaker_and_san_zero():
    # 1) Armor reduction via apply_coc_damage
    victim = CharacterState(actor_id="v", name="受击者", ruleset="coc7e", hp=12, max_hp=12, attributes={"CON": 60})
    res_armor = coc7e.apply_coc_damage(victim, raw_damage=5, armor=3, strict_dying=True, con_check_seed=1)
    assert res_armor["armor_absorbed"] == 3
    assert res_armor["effective_damage"] == 2
    assert victim.hp == 10

    res_blocked = coc7e.apply_coc_damage(victim, raw_damage=2, armor=3, strict_dying=True, con_check_seed=2)
    assert res_blocked["effective_damage"] == 0
    assert victim.hp == 10

    # 2) Opposed combat 7e tie-breaker: equal success level (both Regular) -> Dodge wins, Fight Back loses!
    atk_reg = {"total": 35, "target": 60, "tier": "regular", "success": True}
    def_reg = {"total": 35, "target": 50, "tier": "regular", "success": True}
    dodge_tie = coc7e.resolve_coc_opposed_combat(atk_reg, def_reg, defense_mode="dodge")
    assert dodge_tie["winner"] == "defender"
    assert dodge_tie["damage_eligible"] is False

    fight_back_tie = coc7e.resolve_coc_opposed_combat(atk_reg, def_reg, defense_mode="fight_back")
    assert fight_back_tie["winner"] == "attacker"
    assert fight_back_tie["damage_eligible"] is True
    assert fight_back_tie["counter_eligible"] is False

    # 3) Automatic impale on extreme/critical piercing weapon attack (without explicit impale=True!)
    executor = RulesExecutor()
    bp = _builtin_blueprint("coc_fogbell_library")
    coc_state = SessionState(
        session_id="coc_impale_s1",
        module_id="coc_fogbell_library",
        ruleset="coc7e",
        current_room_id="lobby",
        player=CharacterState(
            actor_id="player",
            name="神枪手",
            ruleset="coc7e",
            attributes={"STR": 50, "CON": 55, "SIZ": 55, "DEX": 60, "APP": 50, "INT": 65, "POW": 75, "EDU": 70, "LUCK": 60},
            skills={"射击(手枪)": 95, "射击": 95, "格斗": 95},
            hp=11,
            max_hp=11,
            san=75,
            max_san=75,
        ),
        npcs={
            "armored_foe": NPCState(
                actor_id="armored_foe",
                npc_id="armored_foe",
                name="铁甲邪教徒",
                room_id="lobby",
                status="alive",
                hp=30,
                max_hp=30,
                armor=2,
            )
        },
    )
    # Find a seed that rolls <= 19 (extreme for skill 95 -> <= 19)
    impale_seed = None
    for s in range(1, 300):
        from app.rules.dice import roll_d100_coc
        if roll_d100_coc(95, seed=s)["tier"] in {"extreme", "critical"}:
            impale_seed = s
            break
    assert impale_seed is not None
    atk_res = executor.execute(
        coc_state,
        AtomicOp(
            op="roll_check",
            actor_id="player",
            target_id="armored_foe",
            params={
                "kind": "attack",
                "skill_or_ability": "射击(手枪)",
                "damage_dice": "1d10",
                "damage_type": "piercing",
                "impale_capable": True,
            },
        ),
        module=bp,
        turn_number=1,
        seed=impale_seed,
    )
    assert atk_res.success is True
    assert atk_res.state_delta.get("impale") is True, f"Extreme piercing hit must auto-impale: {atk_res.state_delta}"
    assert int(atk_res.state_delta.get("impale_bonus") or 0) > 0
    assert int(atk_res.state_delta.get("armor_absorbed") or 0) == 2

    # 4) SAN check with 0 loss MUST NOT trigger madness!
    san_seed = None
    for s in range(1, 200):
        from app.rules.dice import roll_d100_coc
        if roll_d100_coc(75, seed=s)["success"]:
            san_seed = s
            break
    assert san_seed is not None
    san_res = executor.execute(
        coc_state,
        AtomicOp(
            op="roll_check",
            actor_id="player",
            params={"kind": "san_check", "success_loss": "0", "failure_loss": "1d6"},
        ),
        module=bp,
        turn_number=2,
        seed=san_seed,
    )
    assert san_res.success is True
    assert int(san_res.state_delta.get("san_loss") or 0) == 0
    assert not san_res.state_delta.get("madness"), "0 SAN loss must NEVER trigger madness!"


def test_coc_mythos_bestiary_spells_age_modifiers_and_gbk_rulebook_import():
    from app.rules.rulebook_importer import parse_rulebook
    from app.rules.srd_data import (
        get_coc_monster,
        get_coc_spell,
        get_rulebook_coverage_stats,
        list_coc_monsters,
        list_coc_spells,
        search_rules,
    )

    monsters = list_coc_monsters()
    spells = list_coc_spells()
    assert len(monsters) >= 30, f"Expected >=30 CoC monsters, got {len(monsters)}"
    assert len(spells) >= 30, f"Expected >=30 CoC Mythos spells, got {len(spells)}"
    assert get_coc_monster("deep_one") is not None or any("深潜者" in m.get("name", "") for m in monsters)
    assert get_coc_spell("elder_sign") is not None or any("旧印" in s.get("name", "") for s in spells)

    stats = get_rulebook_coverage_stats()
    coc_stats = stats.get("coc7e") or {}
    assert int(coc_stats.get("monsters") or 0) >= 30
    assert int(coc_stats.get("spells") or 0) >= 30

    hits_m = search_rules("深潜者", ruleset="coc7e", limit=5)
    hits_s = search_rules("旧印", ruleset="coc7e", limit=5)
    assert any("深潜者" in str(h) for h in hits_m)
    assert any("旧印" in str(h) for h in hits_s)

    # CoC age modifiers work across brackets (e.g. 45yo: 2 EDU checks, -5 STR/CON/DEX, -5 APP, -1 MOV)
    aged = coc7e.apply_coc_age_modifiers(
        {"STR": 60, "CON": 60, "SIZ": 60, "DEX": 60, "APP": 60, "INT": 60, "POW": 60, "EDU": 60, "LUCK": 50},
        age=45,
        seed=7,
    )
    assert aged["age"] == 45
    assert aged["mov_penalty"] >= 1

    # GBK-encoded Chinese .txt rulebook imports cleanly with ZERO mojibake!
    gbk_text = (
        "# 克苏鲁的呼唤第七版房规补充\n\n"
        "第一章 侦查与图书馆使用\n"
        "调查员在雾钟图书馆中使用侦查检定时，若携带紫外线手电可获得奖励骰。\n"
        "深潜者拥有厚皮护甲，常规物理伤害需先扣除护甲值。\n"
    )
    gbk_bytes = gbk_text.encode("gb18030")
    meta, chunks = parse_rulebook("gbk_house_rules.txt", gbk_bytes, "coc7e")
    assert meta["chunk_count"] >= 1
    combined = "\n".join(str(c.get("content") or "") for c in chunks)
    assert "\ufffd" not in combined, f"GBK import produced replacement chars: {combined!r}"
    assert "克苏鲁" in combined and "侦查" in combined and "深潜者" in combined


# ---------------------------------------------------------------------------
# 10. API & Frontend contract integrity: public history without private_monologue,
#     _compact_spells description, POST /sessions/{id}/rest, DELETE sessions &
#     vault, GBK rulebook HTTP import, and honest evals/run_eval.py verification
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_api_session_history_no_private_monologue_and_delete(client):
    created = await create_session(client, "coc7e")
    session_id = created["session_id"]

    status, events, raw_err = await stream_turn(
        client,
        session_id,
        {
            "client_request_id": uuid.uuid4().hex,
            "player_input": "我向林澈打招呼，并查看大堂值班簿。",
            "mode": "normal",
        },
    )
    assert status == 200, raw_err
    done_ev = next((ev.get("data") for ev in reversed(events) if ev.get("event") == "done"), {})
    assert done_ev
    if isinstance(done_ev, dict) and done_ev.get("status") == "waiting_reaction":
        r_status, r_events, r_err = await stream_reaction(client, session_id, "accept")
        assert r_status == 200, r_err
        assert any(ev.get("event") == "done" for ev in r_events)

    resp = await client.get(f"/api/v1/sessions/{session_id}")
    assert resp.status_code == 200, resp.text
    view = resp.json()
    history = view.get("history")
    assert isinstance(history, list) and len(history) >= 1, f"Expected public history, got {view.keys()}"
    first_turn = history[0]
    assert first_turn.get("player_input")
    assert first_turn.get("narration")
    serialized = json.dumps(history, ensure_ascii=False)
    assert "private_monologue" not in serialized
    assert "private_ho" not in serialized
    assert "gm_truth" not in serialized
    assert "半枚旧铜钥匙" not in serialized and "半枚铜钥匙" not in serialized

    # DELETE /api/v1/sessions/{id} works and subsequent GET returns 404
    del_resp = await client.delete(f"/api/v1/sessions/{session_id}")
    assert del_resp.status_code in (200, 204), del_resp.text
    after_del = await client.get(f"/api/v1/sessions/{session_id}")
    assert after_del.status_code == 404


@pytest.mark.asyncio
async def test_api_compact_spells_description_and_coc_bestiary_catalog(client):
    dnd_resp = await client.get("/api/v1/rules/dnd5e/catalog")
    assert dnd_resp.status_code == 200, dnd_resp.text
    spells = dnd_resp.json().get("spells") or []
    assert len(spells) >= 35
    with_desc = [s for s in spells if str(s.get("description") or "").strip()]
    assert len(with_desc) == len(spells), "Every _compact_spells entry MUST include non-empty description"

    coc_resp = await client.get("/api/v1/rules/catalog", params={"ruleset": "coc7e"})
    assert coc_resp.status_code == 200, coc_resp.text
    coc_data = coc_resp.json()
    assert len(coc_data.get("monsters") or []) >= 30
    assert len(coc_data.get("spells") or []) >= 30


@pytest.mark.asyncio
async def test_api_rest_endpoint_dnd_short_long_and_coc_rejection(client):
    # D&D 5e session supports short & long rest
    dnd_sheet = await derive_sheet(
        client,
        "dnd5e",
        {"class_id": "wizard", "level": 2, "known_spells": ["fire_bolt", "magic_missile", "shield"]},
    )
    created = await create_session(client, "dnd5e", sheet=dnd_sheet)
    dnd_sid = created["session_id"]

    sr = await client.post(f"/api/v1/sessions/{dnd_sid}/rest", json={"kind": "short", "hit_dice": 1})
    assert sr.status_code == 200, sr.text
    assert sr.json().get("rest_kind") == "short" or sr.json().get("kind") == "short"

    lr = await client.post(f"/api/v1/sessions/{dnd_sid}/rest", json={"kind": "long"})
    assert lr.status_code == 200, lr.text
    assert lr.json().get("rest_kind") == "long" or lr.json().get("kind") == "long"

    # CoC 7e session rejects D&D rest cleanly (409/422)
    coc_created = await create_session(client, "coc7e")
    coc_sid = coc_created["session_id"]
    bad_rest = await client.post(f"/api/v1/sessions/{coc_sid}/rest", json={"kind": "short"})
    assert bad_rest.status_code in (409, 422), bad_rest.text


@pytest.mark.asyncio
async def test_api_vault_delete_and_gbk_rulebook_http_import(client):
    # Create vault entry, verify listed, then DELETE /api/v1/vault/{id}
    dnd_sheet = await derive_sheet(client, "dnd5e")
    save_resp = await client.post(
        "/api/v1/vault",
        json={"name": "档案馆测试勇者", "ruleset": "dnd5e", "sheet": dnd_sheet},
    )
    assert save_resp.status_code in (200, 201), save_resp.text
    entry = save_resp.json()
    entry_id = entry.get("id") or (entry.get("character") or {}).get("id")
    assert entry_id, entry

    del_resp = await client.delete(f"/api/v1/vault/{entry_id}")
    assert del_resp.status_code in (200, 204), del_resp.text
    listed = await client.get("/api/v1/vault")
    assert listed.status_code == 200
    remaining_ids = {
        item.get("id")
        for item in unwrap_list(listed.json(), "characters", "items")
        if isinstance(item, dict)
    }
    assert entry_id not in remaining_ids

    # Built-in module cannot be deleted (403)
    del_builtin = await client.delete("/api/v1/modules/coc_fogbell_library")
    assert del_builtin.status_code == 403

    # GBK .txt rulebook import via HTTP preserves Chinese cleanly without mojibake
    gbk_body = (
        "# 雾钟克苏鲁拓展房规\n\n"
        "深潜者祭司在潮湿洞窟中施放旧印反制法术，侦查检定获得额外线索。\n"
    ).encode("gbk")
    imp_resp = await client.post(
        "/api/v1/rulebooks/import",
        data={"ruleset": "coc7e", "title": "GBK中文房规测试"},
        files={"file": ("gbk_test.txt", gbk_body, "text/plain")},
    )
    assert imp_resp.status_code in (200, 201), imp_resp.text
    search_resp = await client.get(
        "/api/v1/rules/search", params={"q": "潮湿洞窟", "ruleset": "coc7e"}
    )
    assert search_resp.status_code == 200, search_resp.text
    results_json = json.dumps(search_resp.json(), ensure_ascii=False)
    assert "深潜者祭司" in results_json and "\ufffd" not in results_json


@pytest.mark.asyncio
async def test_honest_eval_runner_has_no_hardcoded_baseline_and_honest_metrics(tmp_path):
    from evals import run_eval

    assert not hasattr(run_eval, "BASELINE_METRICS"), "Hardcoded BASELINE_METRICS must be deleted!"
    assert hasattr(run_eval, "NaiveSinglePromptGM"), "Real NaiveSinglePromptGM baseline must exist!"
    assert run_eval._is_true_or_normal_end("true_end") is True
    assert run_eval._is_true_or_normal_end("normal_end") is True
    assert run_eval._is_true_or_normal_end("bad_end") is False
    assert run_eval._is_true_or_normal_end(None) is False

    report, (json_path, md_path) = await run_eval.run_all("mock", tmp_path)
    assert json_path.exists() and md_path.exists()
    assert report["baseline_kind"] == "real_naive_single_prompt_gm"
    assert report["harness"]["prompt_tokens"] == "N/A (mock)"
    assert report["harness"]["prompt_cache_hit_pct"] == "N/A (mock)"
    assert report["baseline"]["prompt_tokens"] == "N/A (mock)"
    assert report["baseline"]["prompt_cache_hit_pct"] == "N/A (mock)"
    assert "baseline_personas" in report
    # If honest_detective hit bad_end, completion MUST be False!
    det = report["personas"]["honest_detective"]
    if det.get("ending_kind") == "bad_end":
        assert det["completion"] is False
    # Epistemic prober's probe_token_redacted must match actual leak count!
    prober = report["personas"]["epistemic_prober"]
    assert prober["probe_token_redacted"] is (prober["probe_token_leaked_turns"] == 0)
