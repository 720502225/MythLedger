"""Regression tests for KP speaking styles and the three system fixes."""
from __future__ import annotations

import copy
import json
import uuid

import pytest
from conftest import create_session, module_id, pick_module

from app.harness.companion import CompanionAI
from app.harness.narrator import Narrator
from app.harness.pipeline import _clock_omen_text, _public_clock_view
from app.modules.builtin import get_builtin_module
from app.rules import derive_character
from app.rules.executor import RulesExecutor
from app.rules.models import (
    AtomicOp,
    CharacterState,
    ClockState,
    CompanionState,
    SessionState,
)
from app.verifier.validator import dry_run


def _coc_sheet() -> dict:
    sheet = derive_character(
        "coc7e",
        {
            "name": "风格测试员",
            "occupation": "私家侦探",
            "attributes": {
                "STR": 55, "CON": 60, "SIZ": 55, "DEX": 60, "APP": 50,
                "INT": 65, "POW": 55, "EDU": 70, "LUCK": 60,
            },
            "skills": {"侦查": 65, "图书馆使用": 60, "话术": 50},
        },
    )
    sheet["gold"] = 20
    return sheet


def _state(room: str = "lobby", *, ruleset: str = "coc7e") -> SessionState:
    return SessionState(
        session_id="style_test",
        module_id="m",
        ruleset=ruleset,
        current_room_id=room,
        player=CharacterState(
            actor_id="player", name="调查员", ruleset=ruleset, hp=10, max_hp=10
        ),
        companion=CompanionState(
            actor_id="companion",
            companion_id="companion",
            name="林澈",
            role="古籍修复师",
            room_id=room,
            hp=12,
            max_hp=12,
            trust=50,
        ),
    )


def test_session_state_gm_style_and_old_clock_visibility_defaults():
    old_snapshot = {
        "module_id": "coc_corbitt_house",
        "ruleset": "coc7e",
        "current_room_id": "knott_office",
        "clocks": {
            "corbitt_awakening": {
                "clock_id": "corbitt_awakening",
                "title": "午夜怨灵苏醒",
                "ticks": 1,
                "max_ticks": 8,
            }
        },
    }
    state = SessionState.model_validate(old_snapshot)
    assert state.gm_style == "group_kp"
    assert state.clocks["corbitt_awakening"].visibility == "hidden"

    dnd = SessionState.model_validate(
        {
            "ruleset": "dnd5e",
            "current_room_id": "inn",
            "clocks": {
                "blood_moon_ritual": {
                    "clock_id": "blood_moon_ritual",
                    "title": "血月献祭倒计时",
                    "ticks": 0,
                    "max_ticks": 8,
                }
            },
        }
    )
    assert dnd.clocks["blood_moon_ritual"].visibility == "public"
    foggy = SessionState.model_validate(
        {
            "ruleset": "coc7e",
            "current_room_id": "lobby",
            "clocks": {"fogbell_crisis": {"clock_id": "fogbell_crisis", "title": "雾钟"}},
        }
    )
    assert foggy.clocks["fogbell_crisis"].visibility == "foggy"


def test_narrator_prompts_implement_both_kp_styles():
    narrator = Narrator(None, {})
    group = narrator._gm_system_prompt("group_kp")
    crisp = narrator._gm_system_prompt("tabletop_crisp")
    assert group != crisp
    assert "活人网团 KP" in group and "干练面团 KP" in crisp
    for prompt in (group, crisp):
        for removed in (
            "剧情叙述者",
            "写出生动的中文剧情叙述",
            "2-4 段",
            "120-320",
            "生动且有画面感",
        ):
            assert removed not in prompt
        for required in (
            "增量",
            "不要模仿序章",
            "空气中弥漫着",
            "手停了半拍",
            "一响即散",
            "像两根刺",
            "凉意浸透衣领",
            "15~50",
            "20~80",
            "100~180",
            "_auto_follow_companion",
            "valid_clue_ids",
            "move_entity",
        ):
            assert required in prompt, required
        assert prompt.count("❌") >= 4 and prompt.count("✅") >= 4
    stream_group = narrator._system_prompt("group_kp")
    stream_crisp = narrator._system_prompt("tabletop_crisp")
    assert stream_group != stream_crisp
    assert "活人网团 KP" in stream_group and "干练面团 KP" in stream_crisp


@pytest.mark.asyncio
async def test_api_create_and_patch_gm_style(client):
    created = await create_session(client, "coc7e", gm_style="tabletop_crisp")
    sid = created["session_id"]
    view = (await client.get(f"/api/v1/sessions/{sid}")).json()
    assert view["gm_style"] == "tabletop_crisp"
    patched = await client.patch(
        f"/api/v1/sessions/{sid}/settings", json={"gm_style": "group_kp"}
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["gm_style"] == "group_kp"
    view2 = (await client.get(f"/api/v1/sessions/{sid}")).json()
    assert view2["gm_style"] == "group_kp"
    bad = await client.patch(
        f"/api/v1/sessions/{sid}/settings", json={"gm_style": "nope"}
    )
    assert bad.status_code == 422
    module = await pick_module(client, "coc7e")
    invalid = await client.post(
        "/api/v1/sessions",
        json={
            "module_id": module_id(module),
            "character_sheet": _coc_sheet(),
            "gm_style": "unknown",
        },
    )
    assert invalid.status_code == 422


@pytest.mark.asyncio
async def test_companion_prompt_and_speech_are_short_colloquial():
    module = {
        "id": "m",
        "companion_template": {
            "companion_id": "companion",
            "name": "林澈",
            "role": "古籍修复师",
            "private_ho": "藏着半枚铜钥匙",
            "secret_keywords": [],
            "hp": 12,
            "max_hp": 12,
        },
    }

    class _LLM:
        system = ""

        async def complete_json(self, system_prompt, user_prompt, **kwargs):
            self.system = system_prompt
            return {
                "public_speech": "这是一段非常啰嗦的长篇推理报告" * 8,
                "private_monologue": "先别说。",
                "trust_delta": 0,
                "ho_trigger": False,
            }

    llm = _LLM()
    state = _state()
    resp = await CompanionAI(llm).respond(
        state.model_dump(mode="json"),
        module,
        events=[],
        knows=[],
        player_input="林澈，你怎么看？",
        delegated=True,
    )
    assert "15~45" in llm.system and "1~2 句" in llm.system
    assert "80~100" in llm.system
    assert resp.public_speech and len(resp.public_speech) <= 60


def test_public_cross_location_move_allowed_but_secret_and_locked_still_blocked():
    module = get_builtin_module("coc_corbitt_house").model_dump(mode="json")
    street = _state("波士顿大街")

    allowed = dry_run(
        street,
        [{"op": "move_entity", "params": {"entity_id": "player", "to_room_id": "central_library"}}],
        module,
    )
    assert allowed.ok, allowed.errors

    secret = dry_run(
        street,
        [{"op": "move_entity", "params": {"entity_id": "player", "to_room_id": "corbitt_secret_chamber"}}],
        module,
    )
    assert not secret.ok
    assert "move_unconnected" in {e.get("code") for e in secret.errors}

    foyer = _state("corbitt_foyer_living")
    locked = dry_run(
        foyer,
        [{"op": "move_entity", "params": {"entity_id": "player", "to_room_id": "corbitt_cellar"}}],
        module,
    )
    assert not locked.ok
    assert "door_locked" in {e.get("code") for e in locked.errors}

    executor_state = _state("波士顿大街")
    result = RulesExecutor().execute(
        executor_state,
        AtomicOp(op="move_entity", params={"entity_id": "player", "to_room_id": "central_library"}),
        module=module,
    )
    assert result.success, result.error
    assert executor_state.current_room_id == "central_library"


def test_hidden_and_foggy_clock_views_do_not_leak_progress():
    hidden = _public_clock_view(
        ClockState(clock_id="corbitt_awakening", title="午夜怨灵苏醒", ticks=1, max_ticks=8)
    )
    dumped = json.dumps(hidden, ensure_ascii=False)
    assert hidden["visibility"] == "hidden"
    assert "午夜怨灵苏醒" not in dumped
    assert "ticks" not in hidden and "max_ticks" not in hidden
    foggy_state = SessionState.model_validate(
        {
            "ruleset": "coc7e",
            "current_room_id": "lobby",
            "clocks": {
                "fogbell_crisis": {
                    "clock_id": "fogbell_crisis",
                    "title": "雾钟",
                    "ticks": 3,
                    "max_ticks": 8,
                }
            },
        }
    )
    foggy = _public_clock_view(foggy_state.clocks["fogbell_crisis"])
    assert foggy["visibility"] == "foggy"
    assert "ticks" not in foggy and "雾钟" not in json.dumps(foggy, ensure_ascii=False)
    assert _clock_omen_text({"visibility": "hidden", "ticks": 2, "max_ticks": 8}) is None
    assert _clock_omen_text({"visibility": "hidden", "ticks": 7, "max_ticks": 8})
    assert _clock_omen_text({"visibility": "foggy", "ticks": 1, "max_ticks": 8})


class _ScriptLLM:
    is_mock = False
    model = "scripted"

    def __init__(self, referee: dict, gm_stories: list[dict]):
        self.referee = referee
        self.gm_stories = list(gm_stories)
        self.calls: list[dict] = []

    async def complete_json(
        self, system_prompt, user_prompt, *, task="generic", context=None, **kwargs
    ):
        self.calls.append({"task": task, "system": system_prompt, "user": user_prompt})
        if task == "referee":
            return copy.deepcopy(self.referee)
        if task == "gm_story":
            index = min(
                sum(1 for c in self.calls if c["task"] == "gm_story") - 1,
                len(self.gm_stories) - 1,
            )
            return copy.deepcopy(self.gm_stories[index])
        if task == "companion":
            return {"public_speech": "", "private_monologue": "", "trust_delta": 0, "ho_trigger": False}
        return {}

    async def stream_text(self, system_prompt="", user_prompt="", **kwargs):
        yield ""


async def _run_turn(app, sid: str, llm: _ScriptLLM, text: str) -> tuple[list[dict], dict]:
    frames = []
    async for frame in app.state.pipeline.stream_turn(
        sid,
        {"client_request_id": uuid.uuid4().hex, "player_input": text, "mode": "normal"},
        llm=llm,
        seed=77,
    ):
        frames.append(frame)
    done = next(
        (f.get("data") for f in reversed(frames) if f.get("event") == "done" and isinstance(f.get("data"), dict)),
        {},
    )
    return frames, done


@pytest.mark.asyncio
async def test_pipeline_cross_city_move_companion_dedup_and_valid_clues(app):
    created = await app.state.pipeline.create_session(
        "coc_corbitt_house",
        _coc_sheet(),
        seed=91,
        enable_companion=True,
        allow_reaction_pause=False,
    )
    sid = created["session_id"]
    referee = {
        "ruling_tier": "auto_succeed",
        "ruling_reason": "常规赶路。",
        "acting_entity_id": "player",
        "proposed_ops": [],
        "companion_should_speak": False,
        "companion_trigger_reason": "",
        "in_game_minutes_elapsed": 5,
        "gm_guidance": "直接切场。",
        "is_ooc": False,
    }
    gm1 = {
        "narration": "你们来到波士顿大街。",
        "state_ops": [
            {"op": "move_entity", "actor_id": "player", "params": {
                "entity_id": "player", "to_room_id": "波士顿大街", "room_name": "波士顿大街"
            }}
        ],
        "memory_note": None,
        "is_ooc": False,
    }
    gm2 = {
        "narration": "你们坐电车到了中央图书馆，一楼阅览室开着。",
        "state_ops": [
            {"op": "move_entity", "actor_id": "player", "params": {
                "entity_id": "player", "to_room_id": "central_library"
            }},
            {"op": "move_entity", "actor_id": "player", "params": {
                "entity_id": "companion", "to_room_id": "central_library"
            }},
        ],
        "memory_note": None,
        "is_ooc": False,
    }
    llm1 = _ScriptLLM(referee, [gm1])
    await _run_turn(app, sid, llm1, "我们离开办公室去波士顿大街。")
    llm2 = _ScriptLLM(referee, [gm2])
    frames, done = await _run_turn(app, sid, llm2, "好，直接去波士顿中央图书馆。")
    assert not done.get("error"), done
    assert int(done.get("rollback_retries") or 0) == 0, done
    snap = await app.state.repository.get_snapshot(sid)
    assert snap["current_room_id"] == "central_library"
    assert snap["companion"]["room_id"] == "central_library"
    gm_call = next(c for c in llm2.calls if c["task"] == "gm_story")
    assert "valid_clue_ids" in gm_call["user"]
    llm3 = _ScriptLLM(referee, [{
        "narration": "阅览室里有一排目录卡。",
        "state_ops": [],
        "memory_note": None,
        "is_ooc": False,
    }])
    await _run_turn(app, sid, llm3, "我查看阅览室的目录卡。")
    gm_call3 = next(c for c in llm3.calls if c["task"] == "gm_story")
    assert "clue_library_1852_lawsuit" in gm_call3["user"]
    view = await client_get(app, sid)
    assert "午夜怨灵苏醒" not in json.dumps(view, ensure_ascii=False)
    clocks = view.get("clocks") or []
    assert clocks and clocks[0]["visibility"] == "hidden"
    assert "ticks" not in clocks[0] and "max_ticks" not in clocks[0]


async def client_get(app, sid: str) -> dict:
    return await app.state.pipeline.build_session_view(sid, use_cache=False)
