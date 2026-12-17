"""Regression tests for fixed turn order, persistent squad chat and companion turns."""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest
from conftest import (
    create_session,
    stream_post,
    stream_turn,
)


def _turn_body(text: str, actor: str = "player") -> dict:
    return {
        "client_request_id": uuid.uuid4().hex,
        "player_input": text,
        "mode": "delegate_companion" if actor == "companion" else "normal",
        "preferred_actor_id": actor,
    }


async def _turn_json(client, session_id: str, text: str) -> dict:
    response = await client.post(
        f"/api/v1/sessions/{session_id}/turns",
        json=_turn_body(text),
        headers={"Accept": "application/json"},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _companion_turn_json(
    client,
    session_id: str,
    *,
    force_act: bool = False,
    handoff_from_player: bool = False,
) -> dict:
    response = await client.post(
        f"/api/v1/sessions/{session_id}/companion-turn",
        json={
            "force_act": force_act,
            "handoff_from_player": handoff_from_player,
            "stream": False,
        },
        headers={"Accept": "application/json"},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _view(client, session_id: str) -> dict:
    response = await client.get(f"/api/v1/sessions/{session_id}")
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
async def test_solo_mode_never_hands_turn_to_companion(client):
    created = await create_session(
        client,
        "coc7e",
        companion_enabled=False,
        enable_companion=False,
    )
    sid = created["session_id"]
    assert created.get("companion_enabled") is False
    view = await _view(client, sid)
    assert view["companion_enabled"] is False
    assert view["companion"] is None
    assert view["active_turn_actor"] == "player"
    assert view["turn_phase"] == "awaiting_player"

    status, events, raw = await stream_turn(client, sid, _turn_body("我环顾四周观察办公室。"))
    assert status == 200, raw
    names = [event.get("event") for event in events]
    assert "done" in names
    assert "turn_handoff" not in names
    done = next(event["data"] for event in reversed(events) if event["event"] == "done")
    assert done.get("turn_handoff") is None
    assert done["session"]["active_turn_actor"] == "player"
    assert done["session"]["turn_phase"] == "awaiting_player"
    assert done["session"]["companion_enabled"] is False


@pytest.mark.asyncio
async def test_companion_mode_player_turn_hands_off_without_legacy_interjection(client):
    created = await create_session(client, "coc7e", allow_reaction_pause=False)
    sid = created["session_id"]
    view = await _view(client, sid)
    assert view["companion_enabled"] is True
    assert view["active_turn_actor"] == "player"
    assert view["turn_phase"] == "awaiting_player"
    assert view["same_room"] is True
    assert view["player_room_name"]
    assert view["companion_room_name"]
    assert view["squad_chat"] == []

    companion_name = view["companion"]["name"]
    status, events, raw = await stream_turn(
        client, sid, _turn_body("我查看桌上的委托合同，艾琳你来接手看看。")
    )
    assert status == 200, raw
    names = [event.get("event") for event in events]
    assert "turn_handoff" in names
    assert "companion" not in names
    handoff = next(event["data"] for event in events if event["event"] == "turn_handoff")
    assert handoff["next_actor"] == "companion"
    assert handoff["next_name"] == companion_name
    assert companion_name in handoff["message"]
    assert "接下来轮到" not in handoff["message"]
    assert "请" not in handoff["message"]
    assert "提交动作" not in handoff["message"]
    assert not handoff["message"].endswith("行动。")
    done = next(event["data"] for event in reversed(events) if event["event"] == "done")
    assert done["session"]["active_turn_actor"] == "companion"
    assert done["session"]["turn_phase"] == "companion_turn"
    assert done.get("companion") is None


@pytest.mark.asyncio
async def test_squad_chat_persists_without_advancing_turn_or_world_state(app, client):
    created = await create_session(client, "coc7e", allow_reaction_pause=False)
    sid = created["session_id"]
    repo = app.state.repository
    before_view = await _view(client, sid)
    before_snap = await repo.get_snapshot(sid)
    before_events = await repo.get_events(sid, limit=500)

    first = await client.post(
        f"/api/v1/sessions/{sid}/squad-chat",
        json={"message": "你先看看桌上的委托合同，怎么样？"},
    )
    assert first.status_code == 200, first.text
    first_data = first.json()
    assert first_data["reply"]
    assert len(first_data["squad_chat"]) == 2
    assert first_data["squad_chat"][0]["sender"] == "player"
    assert first_data["squad_chat"][1]["sender"] == "companion"
    assert first_data["squad_chat"][1]["text"] == first_data["reply"]
    assert first_data["same_room"] is True
    assert first_data["mutated"] is False
    assert first_data["turn_phase"] == before_view["turn_phase"]

    second = await client.post(
        f"/api/v1/sessions/{sid}/squad-chat",
        json={"message": "好，那就按你说的办。"},
    )
    assert second.status_code == 200, second.text
    second_data = second.json()
    assert len(second_data["squad_chat"]) == 4

    after_view = await _view(client, sid)
    assert len(after_view["squad_chat"]) == 4
    assert after_view["current_turn"] == before_view["current_turn"] == 0
    assert after_view["in_game_minutes"] == before_view["in_game_minutes"]
    assert after_view["clocks"] == before_view["clocks"]
    assert after_view["player"]["gold"] == before_view["player"]["gold"]
    assert after_view["player"]["hp"] == before_view["player"]["hp"]
    assert after_view["player"]["inventory"] == before_view["player"]["inventory"]
    assert after_view["companion"]["hp"] == before_view["companion"]["hp"]
    assert after_view["active_turn_actor"] == before_view["active_turn_actor"]
    assert after_view["turn_phase"] == before_view["turn_phase"]

    after_snap = await repo.get_snapshot(sid)
    assert after_snap["player"] == before_snap["player"]
    assert after_snap["current_room_id"] == before_snap["current_room_id"]
    assert after_snap["in_game_minutes"] == before_snap["in_game_minutes"]
    assert len(after_snap["squad_chat"]) == 4
    after_events = await repo.get_events(sid, limit=500)
    assert len(after_events) == len(before_events)


@pytest.mark.asyncio
async def test_squad_chat_blocked_across_rooms_returns_409_different_rooms(app, client):
    created = await create_session(client, "coc7e", allow_reaction_pause=False)
    sid = created["session_id"]
    repo = app.state.repository
    snap = await repo.get_snapshot(sid)
    snap["companion"]["room_id"] = "boston_globe"
    await repo.update_snapshot_state(sid, snap)
    cache = getattr(app.state, "cache", None)
    if cache is not None:
        try:
            await cache.delete_view(sid)
        except Exception:
            pass

    view = await _view(client, sid)
    assert view["same_room"] is False
    assert view["companion_room_name"]
    assert view["squad_chat"] == []

    response = await client.post(
        f"/api/v1/sessions/{sid}/squad-chat",
        json={"message": "你那边看到什么了？"},
    )
    assert response.status_code == 409, response.text
    payload = response.json()
    assert payload["code"] == "different_rooms"
    assert view["player_room_name"] in payload["message"]
    assert view["companion_room_name"] in payload["message"]

    after = await _view(client, sid)
    assert after["squad_chat"] == []
    assert after["current_turn"] == 0


@pytest.mark.asyncio
async def test_companion_turn_consult_then_force_act_avoids_loop(client):
    created = await create_session(client, "coc7e", allow_reaction_pause=False)
    sid = created["session_id"]
    await _turn_json(client, sid, "我查看桌上的委托合同，艾琳你来接手。")
    after_player = await _view(client, sid)
    assert after_player["active_turn_actor"] == "companion"
    assert after_player["turn_phase"] == "companion_turn"

    consult = await _companion_turn_json(client, sid, force_act=False)
    assert consult["decision"] == "consult"
    assert consult["turn_phase"] == "companion_consulting"
    assert consult["active_turn_actor"] == "companion"
    assert consult["has_more_spotlight"] is False
    assert consult["max_spotlight_steps"] == 3
    assert consult["message"]
    assert len(consult["squad_chat"]) == 1
    assert consult["squad_chat"][0]["sender"] == "companion"
    assert consult["squad_chat"][0]["text"] == consult["message"]

    after_consult = await _view(client, sid)
    assert after_consult["current_turn"] == after_player["current_turn"]
    assert after_consult["in_game_minutes"] == after_player["in_game_minutes"]
    assert after_consult["turn_phase"] == "companion_consulting"
    assert after_consult["active_turn_actor"] == "companion"
    assert len(after_consult["squad_chat"]) == 1

    acted = await _companion_turn_json(client, sid, force_act=True)
    assert acted["decision"] == "act"
    assert acted["has_more_spotlight"] is True
    assert acted["companion_spotlight_actions"] == 1
    assert acted["max_spotlight_steps"] == 3
    assert acted["in_combat"] is False
    assert acted["session"]["active_turn_actor"] == "companion"
    assert acted["session"]["turn_phase"] == "companion_turn"

    finished = await _companion_turn_json(client, sid, force_act=True)
    assert finished["decision"] == "act"
    assert finished["has_more_spotlight"] is False
    assert finished["companion_spotlight_actions"] == 0
    assert finished["turn_handoff"]["next_actor"] == "player"
    assert finished["session"]["active_turn_actor"] == "player"
    assert finished["session"]["turn_phase"] == "awaiting_player"
    assert finished["session"]["current_turn"] == after_player["current_turn"] + 2
    final_view = await _view(client, sid)
    history = final_view.get("history") or []
    assert any(turn.get("turn_handoff") for turn in history)
    assert any(turn.get("companion_action") for turn in history)


@pytest.mark.asyncio
async def test_companion_turn_after_consult_acts_without_force_act(app, client):
    created = await create_session(client, "coc7e", allow_reaction_pause=False)
    sid = created["session_id"]
    await _turn_json(client, sid, "我查看桌上的委托合同，艾琳你来接手。")
    consult = await _companion_turn_json(client, sid, force_act=False)
    assert consult["decision"] == "consult"

    acted = await _companion_turn_json(client, sid, force_act=False)
    assert acted["decision"] == "act"
    assert acted["has_more_spotlight"] is True
    assert acted["session"]["active_turn_actor"] == "companion"
    assert acted["session"]["turn_phase"] == "companion_turn"

    finished = await _companion_turn_json(client, sid, force_act=False)
    assert finished["has_more_spotlight"] is False
    assert finished["session"]["active_turn_actor"] == "player"
    assert finished["session"]["turn_phase"] == "awaiting_player"

    repo = app.state.repository
    events = await repo.get_events(sid, limit=500)
    types_by_turn: dict[int, set[str]] = {}
    for event in events:
        types_by_turn.setdefault(int(event.get("turn_seq") or 0), set()).add(
            str(event.get("event_type") or "")
        )
    latest_turn = max(types_by_turn)
    assert "companion_action" in types_by_turn[latest_turn]
    assert "narration" in types_by_turn[latest_turn]
    assert "turn_handoff" in types_by_turn[latest_turn]


class _CompanionFlowLLM:
    is_mock = False
    model = "fake-companion-flow"

    def __init__(self):
        self.calls: list[dict] = []
        self.decision = {
            "decision": "act",
            "message": "我走过去检查书桌上的委托合同和旧宅平面图。",
            "reason": "按小队沟通里的分工查看。",
        }

    async def complete_json(
        self, system_prompt, user_prompt, *, task="generic", context=None, **kwargs
    ):
        self.calls.append({"task": task, "system": system_prompt, "user": user_prompt})
        if task == "referee":
            if "ACTING ENTITY: companion" in user_prompt or "companion" in user_prompt and "PLAYER TURN" not in system_prompt:
                return {
                    "ruling_tier": "require_check",
                    "ruling_reason": "队友查阅旧宅资料需要图书馆使用检定。",
                    "acting_entity_id": "companion",
                    "proposed_ops": [
                        {
                            "op": "roll_check",
                            "actor_id": "companion",
                            "params": {
                                "skill_or_ability": "图书馆使用",
                                "kind": "skill",
                                "dc_or_difficulty": None,
                            },
                        }
                    ],
                    "companion_should_speak": False,
                    "in_game_minutes_elapsed": 5,
                    "gm_guidance": "按队友的检定结果结算。",
                    "is_ooc": False,
                }
            return {
                "ruling_tier": "auto_succeed",
                "ruling_reason": "玩家查看办公室。",
                "acting_entity_id": "player",
                "proposed_ops": [],
                "companion_should_speak": False,
                "in_game_minutes_elapsed": 2,
                "gm_guidance": "描述办公室桌面。",
                "is_ooc": False,
            }
        if task == "gm_story":
            if "companion" in system_prompt and "acting_entity_id='companion'" in system_prompt:
                return {
                    "narration": "艾琳翻开租约，发现地下室尺寸被铅笔涂改过。",
                    "state_ops": [
                        {
                            "op": "set_flag",
                            "actor_id": "companion",
                            "params": {"key": "eileen_checked_lease", "value": True},
                        }
                    ],
                    "memory_note": "艾琳检查了租约。",
                    "is_ooc": False,
                }
            return {
                "narration": "诺特办公室的桌面上摊着委托合同与旧宅平面图。",
                "state_ops": [],
                "memory_note": "玩家查看办公室桌面。",
                "is_ooc": False,
            }
        if task in {"companion_decision", "companion"}:
            return copy.deepcopy(self.decision)
        if task == "companion_squad":
            return {"reply": "行，我这就去看看。"}
        return {}

    async def stream_text(self, system_prompt="", user_prompt="", **kwargs):
        yield ""


def _coc_sheet() -> dict:
    from app.rules import derive_character

    sheet = derive_character(
        "coc7e",
        {
            "name": "轮次测试员",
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
            "skills": {"侦查": 45, "图书馆使用": 20},
        },
    )
    sheet["gold"] = 20
    return sheet


@pytest.mark.asyncio
async def test_companion_act_runs_full_pipeline_as_companion_actor(app):
    pipeline = app.state.pipeline
    repo = app.state.repository
    created = await pipeline.create_session(
        "coc_corbitt_house",
        _coc_sheet(),
        seed=404,
        enable_companion=True,
        allow_reaction_pause=False,
    )
    sid = created["session_id"]
    assert created["session"]["active_turn_actor"] == "player"

    llm = _CompanionFlowLLM()
    async for _frame in pipeline.stream_turn(
        sid,
        _turn_body("我仔细看看办公室的桌面，艾琳你来接着查。"),
        llm=llm,
        seed=11,
    ):
        pass
    snap_after_player = await repo.get_snapshot(sid)
    assert snap_after_player["active_turn_actor"] == "companion"
    assert snap_after_player["turn_phase"] == "companion_turn"
    assert not [c for c in llm.calls if c["task"] == "companion"]

    squad = await pipeline.send_squad_chat(
        sid,
        "你去看书桌上的委托合同和旧宅平面图，去吧。",
        llm=llm,
    )
    assert squad["reply"]
    assert len(squad["squad_chat"]) == 2
    assert squad["same_room"] is True
    squad_calls = [call for call in llm.calls if call["task"] == "companion_squad"]
    assert squad_calls
    assert "诺特办公室" in squad_calls[-1]["user"]
    assert "你去看书桌上的委托合同和旧宅平面图" in squad_calls[-1]["user"]

    llm.decision = {
        "decision": "act",
        "message": "我走过去检查书桌上的委托合同和旧宅平面图。",
        "reason": "按小队沟通里的分工查看。",
    }
    frames: list[dict] = []
    async for frame in pipeline.run_companion_turn(
        sid,
        {"force_act": False},
        llm=llm,
        seed=22,
    ):
        frames.append(frame)
    done = next(
        frame["data"] for frame in reversed(frames) if frame.get("event") == "done"
    )
    assert done["decision"] == "act"
    assert done["companion_action"]["text"] == llm.decision["message"]
    assert done["turn_handoff"]["next_actor"] == "player"
    assert done["session"]["active_turn_actor"] == "player"
    assert done["session"]["turn_phase"] == "awaiting_player"

    decision_calls = [
        call
        for call in llm.calls
        if call["task"] in {"companion_decision", "companion"}
        and "现在轮到你在跑团中独立行动" in call["user"]
    ]
    assert decision_calls
    prompt = decision_calls[-1]["user"]
    assert "史蒂芬·诺特办公室" in prompt
    assert "你去看书桌上的委托合同和旧宅平面图" in prompt
    assert "行，我这就去看看" in prompt

    dice_frames = [frame["data"] for frame in frames if frame.get("event") == "dice"]
    assert dice_frames
    public_rolls = [
        roll
        for frame in dice_frames
        for roll in (frame.get("dice_rolls") or [])
    ]
    assert public_rolls
    assert all(str(roll.get("actor_id")) == "companion" for roll in public_rolls)
    assert any(int(roll.get("target") or 0) == 75 for roll in public_rolls)

    snap_after = await repo.get_snapshot(sid)
    assert snap_after["flags"].get("eileen_checked_lease") is True
    assert snap_after["active_turn_actor"] == "player"
    assert snap_after["turn_phase"] == "awaiting_player"
    assert snap_after["companion_consult_count"] == 0
    assert snap_after["current_room_id"] == snap_after_player["current_room_id"]
    assert snap_after["companion"]["room_id"] == snap_after_player["companion"]["room_id"]

    events = await repo.get_events(sid, limit=500)
    latest = max(int(event.get("turn_seq") or 0) for event in events)
    latest_events = [event for event in events if int(event.get("turn_seq") or 0) == latest]
    latest_types = {str(event.get("event_type")) for event in latest_events}
    assert {"companion_action", "dice_roll", "narration", "turn_handoff"} <= latest_types


@pytest.mark.asyncio
async def test_companion_auto_move_does_not_drag_player(app):
    pipeline = app.state.pipeline
    repo = app.state.repository
    created = await pipeline.create_session(
        "coc_corbitt_house",
        _coc_sheet(),
        seed=405,
        enable_companion=True,
        allow_reaction_pause=False,
    )
    sid = created["session_id"]
    llm = _CompanionFlowLLM()
    async for _frame in pipeline.stream_turn(
        sid, _turn_body("我看看桌上的东西，艾琳你来接手。"), llm=llm, seed=31
    ):
        pass
    assert (await repo.get_snapshot(sid))["active_turn_actor"] == "companion"

    llm.decision = {
        "decision": "act",
        "message": "我先出门去中央图书馆查旧报。",
        "reason": "分头查资料。",
    }
    original_gm = _CompanionFlowLLM.complete_json

    async def _gm_with_move(self, system_prompt, user_prompt, *, task="generic", context=None, **kwargs):
        if task == "gm_story" and "acting_entity_id='companion'" in system_prompt:
            return {
                "narration": "艾琳独自前往中央图书馆翻查旧报。",
                "state_ops": [
                    {
                        "op": "move_entity",
                        "actor_id": "companion",
                        "params": {
                            "entity_id": "companion",
                            "to_room_id": "central_library",
                        },
                    }
                ],
                "memory_note": "艾琳去了中央图书馆。",
                "is_ooc": False,
            }
        return await original_gm(self, system_prompt, user_prompt, task=task, context=context, **kwargs)

    llm.complete_json = _gm_with_move.__get__(llm, _CompanionFlowLLM)
    frames = []
    async for frame in pipeline.run_companion_turn(
        sid, {"force_act": True}, llm=llm, seed=32
    ):
        frames.append(frame)
    done = next(frame["data"] for frame in reversed(frames) if frame.get("event") == "done")
    assert not done.get("error"), done
    snap = await repo.get_snapshot(sid)
    assert snap["current_room_id"] == "knott_office"
    assert snap["companion"]["room_id"] == "central_library"
    view = await pipeline.build_session_view(sid, use_cache=False)
    assert view["same_room"] is False


@pytest.mark.asyncio
async def test_split_declaration_does_not_drag_companion(app):
    pipeline = app.state.pipeline
    repo = app.state.repository
    created = await pipeline.create_session(
        "coc_corbitt_house",
        _coc_sheet(),
        seed=406,
        enable_companion=True,
        allow_reaction_pause=False,
    )
    sid = created["session_id"]
    snap_before = await repo.get_snapshot(sid)
    snap_before["player_spotlight_actions"] = 1
    await repo.update_snapshot_state(sid, snap_before)
    llm = _CompanionFlowLLM()
    original_gm = _CompanionFlowLLM.complete_json

    async def _gm_with_player_move(self, system_prompt, user_prompt, *, task="generic", context=None, **kwargs):
        if task == "gm_story" and "acting_entity_id='companion'" not in system_prompt:
            return {
                "narration": "你独自前往波士顿中央图书馆。",
                "state_ops": [
                    {
                        "op": "move_entity",
                        "actor_id": "player",
                        "params": {
                            "entity_id": "player",
                            "to_room_id": "central_library",
                        },
                    }
                ],
                "memory_note": "玩家独自前往中央图书馆。",
                "is_ooc": False,
            }
        return await original_gm(self, system_prompt, user_prompt, task=task, context=context, **kwargs)

    llm.complete_json = _gm_with_player_move.__get__(llm, _CompanionFlowLLM)
    async for _frame in pipeline.stream_turn(
        sid,
        _turn_body("你留在这，我先去波士顿中央图书馆查旧报。"),
        llm=llm,
        seed=41,
    ):
        pass
    snap = await repo.get_snapshot(sid)
    assert snap["current_room_id"] == "central_library"
    assert snap["companion"]["room_id"] == "knott_office"
    view = await pipeline.build_session_view(sid, use_cache=False)
    assert view["same_room"] is False
    assert view["active_turn_actor"] == "companion"
    assert view["turn_phase"] == "companion_turn"


def test_old_save_without_new_fields_deserializes_safely():
    from app.rules.models import CharacterState, CompanionState, SessionState

    old_companion_state = {
        "session_id": "old_save",
        "module_id": "m",
        "ruleset": "coc7e",
        "status": "active",
        "turn_number": 3,
        "current_room_id": "lobby",
        "player": CharacterState(actor_id="player", name="老调查员", hp=10, max_hp=10).model_dump(
            mode="json"
        ),
        "companion": CompanionState(
            actor_id="companion",
            name="林澈",
            room_id="lobby",
            hp=12,
            max_hp=12,
        ).model_dump(mode="json"),
        "flags": {"enable_companion": True},
        "gm_style": "group_kp",
    }
    state = SessionState.model_validate(old_companion_state)
    assert state.companion_enabled is True
    assert state.active_turn_actor == "player"
    assert state.turn_phase == "awaiting_player"
    assert state.companion_consult_count == 0
    assert state.squad_chat == []
    assert state.spotlight_actor == "player"
    assert state.player_spotlight_actions == 0
    assert state.companion_spotlight_actions == 0

    old_solo_state = dict(old_companion_state)
    old_solo_state["companion"] = None
    old_solo_state["flags"] = {"enable_companion": False}
    solo = SessionState.model_validate(old_solo_state)
    assert solo.companion_enabled is False
    assert solo.active_turn_actor == "player"
    assert solo.turn_phase == "awaiting_player"
    assert solo.squad_chat == []
    assert solo.spotlight_actor == "player"
    assert solo.player_spotlight_actions == 0
    assert solo.companion_spotlight_actions == 0

    minimal = SessionState.model_validate({})
    assert minimal.companion_enabled is True
    assert minimal.active_turn_actor == "player"
    assert minimal.turn_phase == "awaiting_player"
    assert minimal.companion_consult_count == 0
    assert minimal.squad_chat == []
    assert minimal.spotlight_actor == "player"
    assert minimal.player_spotlight_actions == 0
    assert minimal.companion_spotlight_actions == 0


_REAL_PDF_HANDOFF_QUOTES = (
    "白弗和煎饼可以丢侦查或者聆听",
    "优的日程确定下来一部分了，其他两位呢？",
    "那其他时间要做什么？还是直接跳到任务",
    "优中午 2 要干什么？",
    "那白弗先走吧？",
    "中午，煎饼，请",
    "白弗要做什么呢？",
    "优要如何行动？",
)


def _handoff_state(style: str = "group_kp"):
    from app.rules.models import CharacterState, CompanionState, SessionState

    state = SessionState(
        session_id="handoff_test",
        module_id="m",
        ruleset="coc7e",
        current_room_id="lobby",
        player=CharacterState(
            actor_id="player", name="调查员", ruleset="coc7e", hp=10, max_hp=10
        ),
        companion=CompanionState(
            actor_id="companion",
            companion_id="companion",
            name="艾琳·哈珀",
            room_id="lobby",
            hp=12,
            max_hp=12,
            status="alive",
        ),
        companion_enabled=True,
        gm_style=style,
        flags={"enable_companion": True},
    )
    return state


def test_narrator_prompts_include_real_log_handoff_fewshots():
    from app.harness.narrator import Narrator

    narrator = Narrator(None, {})
    for style in ("group_kp", "tabletop_crisp"):
        prompt = narrator._gm_system_prompt(style)
        assert "【轮次交棒与点名语感参考（来自真实跑团 LOG）】" in prompt
        for quote in _REAL_PDF_HANDOFF_QUOTES:
            assert quote in prompt, quote
        assert "绝不照抄示范里的无关角色名或模组剧情" in prompt
        assert "严禁机器人系统公告腔" in prompt
        assert "接下来轮到 XXX 行动" in prompt
        assert "请 XXX 提交动作" in prompt
        assert "handoff_line" in prompt
        assert "next_turn_actor" in prompt and "next_turn_name" in prompt
        assert "8~28" in prompt
        assert "艾琳这边呢，打算干嘛？" in prompt
        assert "艾琳，你这边打算怎么做？" in prompt
        stream_prompt = narrator._system_prompt(style)
        assert "【轮次交棒与点名语感参考（来自真实跑团 LOG）】" in stream_prompt


def test_narrator_gm_context_and_parser_carry_next_turn_and_handoff_line():
    from app.harness.narrator import Narrator

    narrator = Narrator(None, {})
    payload = narrator._gm_context_payload(
        {
            "turn_number": 2,
            "next_turn_actor": "companion",
            "next_turn_name": "艾琳·哈珀",
        },
        {"acting_entity_id": "player"},
        [],
        [],
        is_ooc=False,
    )
    assert payload["next_turn_actor"] == "companion"
    assert payload["next_turn_name"] == "艾琳·哈珀"
    assert payload["state"]["next_turn_actor"] == "companion"
    parsed = narrator._parse_story_payload(
        {
            "narration": "门开着。",
            "handoff_line": "艾琳这边呢，打算干嘛？",
            "state_ops": [],
        }
    )
    assert parsed is not None
    assert parsed["handoff_line"] == "艾琳这边呢，打算干嘛？"


def test_turn_handoff_fallbacks_rotate_natural_lines_by_style():
    from app.harness.pipeline import TurnPipeline

    pipeline = TurnPipeline(None, None)
    robot_markers = ("接下来轮到", "轮到你行动", "提交动作", "请提交")

    group_first = pipeline._apply_turn_handoff(
        _handoff_state("group_kp"), acting="player", turn_seq=1
    )
    group_second = pipeline._apply_turn_handoff(
        _handoff_state("group_kp"), acting="player", turn_seq=2
    )
    assert group_first and group_second
    assert group_first["message"] == "你这边先告一段落，艾琳·哈珀呢，打算做什么？"
    assert group_second["message"] == "你这边完了，艾琳·哈珀要做什么？"
    assert group_first["message"] != group_second["message"]
    for handoff in (group_first, group_second):
        assert "艾琳·哈珀" in handoff["message"]
        assert handoff["message"] != "接下来轮到 艾琳·哈珀 行动。"
        assert not any(marker in handoff["message"] for marker in robot_markers)

    crisp_first = pipeline._apply_turn_handoff(
        _handoff_state("tabletop_crisp"), acting="player", turn_seq=1
    )
    crisp_second = pipeline._apply_turn_handoff(
        _handoff_state("tabletop_crisp"), acting="player", turn_seq=2
    )
    assert crisp_first and crisp_second
    assert crisp_first["message"] == "艾琳·哈珀，你这边打算怎么做？"
    assert crisp_second["message"] == "艾琳·哈珀，接下来怎么行动？"
    assert crisp_first["message"] != crisp_second["message"]
    assert not any(marker in crisp_first["message"] for marker in robot_markers)

    back_group = pipeline._apply_turn_handoff(
        _handoff_state("group_kp"), acting="companion", turn_seq=1
    )
    assert back_group and back_group["next_actor"] == "player"
    assert back_group["message"] == "艾琳·哈珀这边完了，到你了，准备干嘛？"
    assert "轮到你行动了" not in back_group["message"]

    back_crisp = pipeline._apply_turn_handoff(
        _handoff_state("tabletop_crisp"), acting="companion", turn_seq=1
    )
    assert back_crisp and back_crisp["message"] == "艾琳·哈珀处理完了，你这边呢？"
    assert "轮到你行动了" not in back_crisp["message"]


def test_turn_handoff_prefers_sanitized_gm_handoff_line():
    from app.harness.pipeline import TurnPipeline

    pipeline = TurnPipeline(None, None)
    state = _handoff_state("group_kp")
    preferred = pipeline._apply_turn_handoff(
        state,
        acting="player",
        handoff_line="艾琳这边呢，打算干嘛？",
        module_d={},
        turn_seq=1,
    )
    assert preferred and preferred["message"] == "艾琳这边呢，打算干嘛？"

    robot = pipeline._apply_turn_handoff(
        _handoff_state("group_kp"),
        acting="player",
        handoff_line="接下来轮到艾琳行动。",
        turn_seq=1,
    )
    assert robot and "接下来轮到" not in robot["message"]
    assert robot["message"] == "你这边先告一段落，艾琳·哈珀呢，打算做什么？"

    protocol = pipeline._apply_turn_handoff(
        _handoff_state("tabletop_crisp"),
        acting="player",
        handoff_line='{"handoff_line": "艾琳，你这边打算怎么做？"}',
        turn_seq=1,
    )
    assert protocol and "{" not in protocol["message"]
    assert protocol["message"] == "艾琳·哈珀，你这边打算怎么做？"

    too_long = pipeline._apply_turn_handoff(
        _handoff_state("tabletop_crisp"),
        acting="player",
        handoff_line="艾琳这边你已经看完了桌上的合同和旧信件，接下来请慢慢考虑一下要怎么办才好呢？",
        turn_seq=1,
    )
    assert too_long and too_long["message"] == "艾琳·哈珀，你这边打算怎么做？"


@pytest.mark.asyncio
async def test_pipeline_sends_next_turn_context_and_uses_gm_handoff_line(app):
    pipeline = app.state.pipeline
    repo = app.state.repository
    created = await pipeline.create_session(
        "coc_corbitt_house",
        _coc_sheet(),
        seed=409,
        enable_companion=True,
        allow_reaction_pause=False,
    )
    sid = created["session_id"]
    llm = _CompanionFlowLLM()
    original = llm.complete_json
    seen_prompts: list[str] = []

    async def _gm_with_handoff(
        system_prompt, user_prompt, *, task="generic", context=None, **kwargs
    ):
        if task == "gm_story":
            seen_prompts.append(user_prompt)
            return {
                "narration": "办公室里只剩翻动纸张的声音。",
                "state_ops": [],
                "handoff_line": "艾琳这边呢，打算干嘛？",
                "memory_note": None,
                "is_ooc": False,
            }
        return await original(
            system_prompt, user_prompt, task=task, context=context, **kwargs
        )

    llm.complete_json = _gm_with_handoff
    frames: list[dict] = []
    async for frame in pipeline.stream_turn(
        sid, _turn_body("我翻翻桌上的文件，艾琳你来看看。"), llm=llm, seed=12
    ):
        frames.append(frame)
    assert seen_prompts
    assert '"next_turn_actor": "companion"' in seen_prompts[-1]
    assert '"next_turn_name": "' in seen_prompts[-1]
    handoff_frames = [
        frame["data"] for frame in frames if frame.get("event") == "turn_handoff"
    ]
    assert handoff_frames
    assert handoff_frames[-1]["message"] == "艾琳这边呢，打算干嘛？"
    done = next(
        frame["data"] for frame in reversed(frames) if frame.get("event") == "done"
    )
    assert done["turn_handoff"]["message"] == "艾琳这边呢，打算干嘛？"
    snap = await repo.get_snapshot(sid)
    assert snap["active_turn_actor"] == "companion"


@pytest.mark.asyncio
async def test_pipeline_rejects_robot_gm_handoff_line_with_natural_fallback(app):
    pipeline = app.state.pipeline
    created = await pipeline.create_session(
        "coc_corbitt_house",
        _coc_sheet(),
        seed=410,
        enable_companion=True,
        allow_reaction_pause=False,
    )
    sid = created["session_id"]
    llm = _CompanionFlowLLM()
    original = llm.complete_json

    async def _gm_with_robot_handoff(
        system_prompt, user_prompt, *, task="generic", context=None, **kwargs
    ):
        if task == "gm_story":
            return {
                "narration": "办公室里只剩翻动纸张的声音。",
                "state_ops": [],
                "handoff_line": "接下来轮到艾琳·哈珀行动。",
                "memory_note": None,
                "is_ooc": False,
            }
        return await original(
            system_prompt, user_prompt, task=task, context=context, **kwargs
        )

    llm.complete_json = _gm_with_robot_handoff
    frames: list[dict] = []
    async for frame in pipeline.stream_turn(
        sid, _turn_body("我翻翻桌上的文件，艾琳你来看看。"), llm=llm, seed=13
    ):
        frames.append(frame)
    done = next(
        frame["data"] for frame in reversed(frames) if frame.get("event") == "done"
    )
    message = done["turn_handoff"]["message"]
    assert "接下来轮到" not in message
    assert "艾琳·哈珀" in message
    assert message == "你这边先告一段落，艾琳·哈珀呢，打算做什么？"


def test_frontend_wires_squad_chat_turn_indicator_and_companion_turn():
    root = Path(__file__).resolve().parents[1]
    index_html = (root / "web" / "index.html").read_text(encoding="utf-8")
    app_js = (root / "web" / "app.js").read_text(encoding="utf-8")
    components = (root / "web" / "components.js").read_text(encoding="utf-8")
    api_js = (root / "web" / "api.js").read_text(encoding="utf-8")
    css = (root / "web" / "styles.css").read_text(encoding="utf-8")

    for snippet in (
        'id="builder-play-mode"',
        'data-play-mode="companion"',
        'data-play-mode="solo"',
        "带 AI 队友（轮流行动）",
        "纯单人模式",
        'id="turn-banner"',
        'id="squad-panel"',
        'id="squad-chat-form"',
        'id="squad-chat-input"',
        'id="squad-consult-banner"',
        'id="btn-companion-force-act"',
    ):
        assert snippet in index_html, snippet
    assert 'id="btn-companion-turn"' not in index_html
    # The manual "交给队友 / 交给艾琳" dock button was intentionally removed:
    # players hand off via natural dialogue; only the squad consult button stays.
    assert 'id="btn-handoff-companion"' not in index_html
    assert "btn-handoff-companion" not in index_html
    assert "data-handoff-companion" not in index_html
    assert "交给队友" not in index_html
    assert "交给艾琳" not in index_html

    for snippet in (
        "squad-chat",
        "companion-turn",
        "sendSquadChat",
        "streamCompanionTurn",
        "sendCompanionTurnJSON",
    ):
        assert snippet in api_js, snippet

    for snippet in (
        "renderSquadChat",
        "renderTurnHandoff",
        "renderNarration(message, { speaker: \"KP\" })",
        "你这边呢，接下来怎么行动？",
        "renderCompanionAction",
        "renderTurnBanner",
        "turnBannerState",
        "squad-msg",
    ):
        assert snippet in components, snippet
    assert "⇄" not in components
    assert "chat-system-item turn-handoff" not in components
    assert 'aria-label="KP 交棒"' not in components

    for snippet in (
        "companion_enabled",
        "squad-chat",
        "force_act",
        "forceAct",
        "handoff_from_player",
        "has_more_spotlight",
        "companionSpotlightTimer",
        "clearCompanionSpotlightTimer",
        "window.setTimeout",
        "900",
        "turn_handoff",
        "companion_consult",
        "companion_action",
        "turn_phase",
        "same_room",
        "runCompanionTurn",
        "sendSquadChat",
        "maybeAutoCompanionTurn",
    ):
        assert snippet in app_js, snippet
    assert "btn-handoff-companion" not in app_js
    assert "companionShortName" not in app_js
    assert "交给队友" not in index_html
    assert "交给艾琳" not in index_html

    for snippet in (
        ".squad-panel",
        ".squad-msg",
        ".squad-consult-banner",
        ".squad-consult-banner.hidden",
        ".squad-lock-note",
        ".turn-banner",
        ".turn-banner.is-combat",
        ".turn-banner.hidden",
    ):
        assert snippet in css, snippet
    assert ".btn-handoff-companion" not in css
    assert ".turn-handoff-item" not in css


# ---------------------------------------------------------------------------
# Dual-protagonist spotlight: free player continuity, natural handoff beats,
# interrupt, handoff_from_player, multi-beat companion performance.
# ---------------------------------------------------------------------------


async def _pipeline_turn(pipeline, sid: str, text: str, llm, seed: int = 51):
    frames: list[dict] = []
    async for frame in pipeline.stream_turn(sid, _turn_body(text), llm=llm, seed=seed):
        frames.append(frame)
    done = next(
        frame["data"] for frame in reversed(frames) if frame.get("event") == "done"
    )
    return frames, done


@pytest.mark.asyncio
async def test_noncombat_player_actions_do_not_force_handoff_until_natural_beat(app):
    pipeline = app.state.pipeline
    repo = app.state.repository
    created = await pipeline.create_session(
        "coc_corbitt_house",
        _coc_sheet(),
        seed=411,
        enable_companion=True,
        allow_reaction_pause=False,
    )
    sid = created["session_id"]
    llm = _CompanionFlowLLM()

    frames1, done1 = await _pipeline_turn(pipeline, sid, "我翻翻桌上的文件。", llm)
    assert not any(frame.get("event") == "turn_handoff" for frame in frames1)
    assert done1.get("turn_handoff") is None
    assert done1["session"]["active_turn_actor"] == "player"
    assert done1["session"]["turn_phase"] == "awaiting_player"
    assert done1["session"]["spotlight_actor"] == "player"
    assert done1["session"]["player_spotlight_actions"] == 1
    assert done1["session"]["companion_spotlight_actions"] == 0

    frames2, done2 = await _pipeline_turn(pipeline, sid, "我再看一眼窗边。", llm)
    assert not any(frame.get("event") == "turn_handoff" for frame in frames2)
    assert done2.get("turn_handoff") is None
    assert done2["session"]["active_turn_actor"] == "player"
    assert done2["session"]["player_spotlight_actions"] == 2

    gm_prompts = [
        call["user"] for call in llm.calls if call["task"] == "gm_story"
    ]
    assert gm_prompts
    assert '"next_turn_actor": "companion"' not in gm_prompts[-1]

    frames3, done3 = await _pipeline_turn(pipeline, sid, "我再去看看书架。", llm)
    handoff_events = [
        frame["data"] for frame in frames3 if frame.get("event") == "turn_handoff"
    ]
    assert handoff_events
    assert handoff_events[-1]["next_actor"] == "companion"
    assert done3["session"]["active_turn_actor"] == "companion"
    assert done3["session"]["turn_phase"] == "companion_turn"
    assert done3["session"]["spotlight_actor"] == "companion"
    assert done3["session"]["player_spotlight_actions"] == 0
    assert done3["session"]["companion_spotlight_actions"] == 0
    gm_prompts = [
        call["user"] for call in llm.calls if call["task"] == "gm_story"
    ]
    assert '"next_turn_actor": "companion"' in gm_prompts[-1]
    snap = await repo.get_snapshot(sid)
    assert snap["active_turn_actor"] == "companion"
    assert snap["turn_phase"] == "companion_turn"


def test_natural_handoff_predicates_cover_all_beats():
    from app.harness.pipeline import TurnPipeline
    from app.rules.models import DiceRollResult, OpExecutionResult

    pipeline = TurnPipeline(None, None)

    normal = _handoff_state()
    assert (
        pipeline._should_handoff_to_companion(
            normal, acting="player", player_input="我检查桌面。", results=[], old_room="lobby"
        )
        is False
    )
    assert normal.player_spotlight_actions == 1

    yield_state = _handoff_state()
    assert pipeline._should_handoff_to_companion(
        yield_state, acting="player", player_input="交给艾琳", results=[], old_room="lobby"
    )
    assert pipeline._should_handoff_to_companion(
        _handoff_state(),
        acting="player",
        player_input="艾琳，你来看看书架。",
        results=[],
        old_room="lobby",
    )

    failed = [
        OpExecutionResult(
            op="roll_check",
            success=False,
            roll=DiceRollResult(
                actor_id="player", success=False, tier="fail", skill="侦查"
            ),
        )
    ]
    assert pipeline._should_handoff_to_companion(
        _handoff_state(),
        acting="player",
        player_input="我翻开抽屉。",
        results=failed,
        old_room="lobby",
    )
    fumbled = [
        OpExecutionResult(
            op="roll_check",
            success=False,
            roll=DiceRollResult(
                actor_id="player", success=False, tier="fumble", fumble=True, skill="侦查"
            ),
        )
    ]
    assert pipeline._should_handoff_to_companion(
        _handoff_state(),
        acting="player",
        player_input="我冒险伸手。",
        results=fumbled,
        old_room="lobby",
    )

    san_state = _handoff_state()
    san_state.player.san = 46
    assert pipeline._should_handoff_to_companion(
        san_state,
        acting="player",
        player_input="我直视眼前的景象。",
        results=[],
        old_room="lobby",
        pre_san=50,
    )

    room_state = _handoff_state()
    room_state.player_spotlight_actions = 1
    room_state.current_room_id = "knott_office"
    assert pipeline._should_handoff_to_companion(
        room_state, acting="player", player_input="我推门进去。", results=[], old_room="lobby"
    )

    first_move = _handoff_state()
    first_move.current_room_id = "knott_office"
    assert (
        pipeline._should_handoff_to_companion(
            first_move, acting="player", player_input="我推门进去。", results=[], old_room="lobby"
        )
        is False
    )
    assert first_move.player_spotlight_actions == 1

    combat_state = _handoff_state()
    combat_state.in_combat = True
    assert pipeline._should_handoff_to_companion(
        combat_state, acting="player", player_input="我攻击。", results=[], old_room="lobby"
    )

    ooc_state = _handoff_state()
    assert (
        pipeline._should_handoff_to_companion(
            ooc_state,
            acting="player",
            player_input="场外问一下规则。",
            is_ooc=True,
        )
        is False
    )
    assert ooc_state.player_spotlight_actions == 0

    down_state = _handoff_state()
    down_state.companion.status = "unconscious"
    assert (
        pipeline._should_handoff_to_companion(
            down_state, acting="player", player_input="交给艾琳。", results=[]
        )
        is False
    )


@pytest.mark.asyncio
async def test_player_interrupts_companion_spotlight_and_consulting_via_api(app, client):
    created = await create_session(client, "coc7e", allow_reaction_pause=False)
    sid = created["session_id"]
    initial = await _view(client, sid)
    assert initial["active_turn_actor"] == "player"
    assert initial["turn_phase"] == "awaiting_player"

    # Manual handoff from awaiting_player starts the companion spotlight.
    first = await _companion_turn_json(
        client, sid, force_act=True, handoff_from_player=True
    )
    assert first["decision"] == "act"
    assert first["has_more_spotlight"] is True
    assert first["companion_spotlight_actions"] == 1
    assert first["max_spotlight_steps"] == 3
    assert first["in_combat"] is False
    assert first["session"]["active_turn_actor"] == "companion"
    assert first["session"]["spotlight_actor"] == "companion"
    assert first["session"]["turn_phase"] == "companion_turn"

    # Player sends a normal action mid-spotlight: seamlessly retakes focus.
    response = await client.post(
        f"/api/v1/sessions/{sid}/turns",
        json=_turn_body("我环顾四周，整理呼吸。"),
        headers={"Accept": "application/json"},
    )
    assert response.status_code == 200, response.text
    interrupted = response.json()
    assert interrupted["session"]["active_turn_actor"] == "player"
    assert interrupted["session"]["turn_phase"] == "awaiting_player"
    assert interrupted["session"]["spotlight_actor"] == "player"
    assert interrupted["session"]["companion_spotlight_actions"] == 0

    # Companion consults in the squad box; player interrupts again mid-consult.
    consult = await _companion_turn_json(
        client, sid, force_act=False, handoff_from_player=True
    )
    assert consult["decision"] == "consult"
    assert consult["session"]["turn_phase"] == "companion_consulting"
    assert consult["session"]["active_turn_actor"] == "companion"

    response2 = await client.post(
        f"/api/v1/sessions/{sid}/turns",
        json=_turn_body("我环顾四周，整理呼吸。"),
        headers={"Accept": "application/json"},
    )
    assert response2.status_code == 200, response2.text
    interrupted2 = response2.json()
    assert interrupted2["session"]["active_turn_actor"] == "player"
    assert interrupted2["session"]["turn_phase"] == "awaiting_player"
    assert interrupted2["session"]["spotlight_actor"] == "player"
    snap = await app.state.repository.get_snapshot(sid)
    assert snap["companion_consult_count"] == 0
    assert snap["spotlight_actor"] == "player"


class _ContinueSpotlightLLM(_CompanionFlowLLM):
    def __init__(self):
        super().__init__()
        self.decision = {
            "decision": "act",
            "message": "我继续把屋里的线索仔细查一遍。",
            "continue_after": True,
            "reason": "连演下一动。",
        }


@pytest.mark.asyncio
async def test_companion_spotlight_multi_action_capped_at_three_and_combat_single(app):
    pipeline = app.state.pipeline
    repo = app.state.repository
    created = await pipeline.create_session(
        "coc_corbitt_house",
        _coc_sheet(),
        seed=412,
        enable_companion=True,
        allow_reaction_pause=False,
    )
    sid = created["session_id"]
    llm = _ContinueSpotlightLLM()
    await _pipeline_turn(pipeline, sid, "艾琳，你先来查查桌上的东西。", llm, seed=61)

    async def _run_companion(seed: int) -> dict:
        frames: list[dict] = []
        async for frame in pipeline.run_companion_turn(
            sid, {"force_act": True}, llm=llm, seed=seed
        ):
            frames.append(frame)
        done = next(
            frame["data"] for frame in reversed(frames) if frame.get("event") == "done"
        )
        done["_frames"] = frames
        return done

    first = await _run_companion(71)
    assert first["decision"] == "act"
    assert first["has_more_spotlight"] is True
    assert first["companion_spotlight_actions"] == 1
    assert first["max_spotlight_steps"] == 3
    assert first.get("turn_handoff") is None
    assert not any(frame.get("event") == "turn_handoff" for frame in first["_frames"])
    assert first["session"]["active_turn_actor"] == "companion"
    assert first["session"]["turn_phase"] == "companion_turn"

    second = await _run_companion(72)
    assert second["has_more_spotlight"] is True
    assert second["companion_spotlight_actions"] == 2
    assert second.get("turn_handoff") is None
    assert second["session"]["active_turn_actor"] == "companion"

    third = await _run_companion(73)
    assert third["has_more_spotlight"] is False
    assert third["companion_spotlight_actions"] == 0
    assert third["turn_handoff"]["next_actor"] == "player"
    assert any(frame.get("event") == "turn_handoff" for frame in third["_frames"])
    assert third["session"]["active_turn_actor"] == "player"
    assert third["session"]["turn_phase"] == "awaiting_player"

    # Combat turn: even with continue_after=true, companion must hand back after 1 beat.
    snap = await repo.get_snapshot(sid)
    snap["active_turn_actor"] = "companion"
    snap["spotlight_actor"] = "companion"
    snap["turn_phase"] = "combat_turn"
    snap["companion_spotlight_actions"] = 0
    snap["in_combat"] = True
    room = snap["current_room_id"]
    snap["companion"]["room_id"] = room
    npcs = dict(snap.get("npcs") or {})
    npcs["test_brute"] = {
        "npc_id": "test_brute",
        "actor_id": "test_brute",
        "name": "暴徒",
        "room_id": room,
        "status": "alive",
        "attitude": "hostile",
        "hp": 20,
        "max_hp": 20,
        "skills": {"格斗": 5},
        "damage_dice": "1d1",
    }
    snap["npcs"] = npcs
    await repo.update_snapshot_state(sid, snap)

    combat = await _run_companion(74)
    assert combat["decision"] == "act"
    assert combat["in_combat"] is True
    assert combat["has_more_spotlight"] is False
    assert combat["companion_spotlight_actions"] == 0
    assert combat["turn_handoff"]["next_actor"] == "player"
    assert combat["session"]["active_turn_actor"] == "player"
    assert combat["session"]["turn_phase"] == "awaiting_player"

    decision_calls = [
        call for call in llm.calls if call["task"] == "companion_decision"
    ]
    assert decision_calls
    assert '"in_combat": true' in decision_calls[-1]["user"]


class _DecisionLLM:
    is_mock = False
    model = "decision-unit"

    def __init__(self, response: dict):
        self.response = dict(response)
        self.system = ""
        self.user = ""

    async def complete_json(
        self, system_prompt, user_prompt, *, task="generic", context=None, **kwargs
    ):
        del task, context, kwargs
        self.system = system_prompt
        self.user = user_prompt
        return copy.deepcopy(self.response)


@pytest.mark.asyncio
async def test_companion_decide_turn_enforces_spotlight_limits_and_golden_boundary():
    from app.harness.companion import CompanionAI

    state = _handoff_state().model_dump(mode="json")
    llm = _DecisionLLM(
        {"decision": "act", "message": "我检查一下门锁。", "continue_after": True, "reason": "继续"}
    )
    decision = await CompanionAI(llm).decide_turn(
        state,
        {},
        {},
        [],
        same_room=True,
        can_consult=False,
        spotlight_step=1,
        max_spotlight_steps=3,
        in_combat=False,
    )
    assert decision["decision"] == "act"
    assert decision["continue_after"] is True
    assert "平起平坐的另一位主角" in llm.system
    assert "黄金边界" in llm.system
    assert "绝不替玩家拍最终大板" in llm.system
    assert "continue_after" in llm.system and "continue_after" in llm.user
    assert '"in_combat": false' in llm.user

    combat_llm = _DecisionLLM(
        {"decision": "act", "message": "我朝暴徒挥拳。", "continue_after": True, "reason": "继续"}
    )
    combat_decision = await CompanionAI(combat_llm).decide_turn(
        state,
        {},
        {},
        [],
        same_room=True,
        can_consult=False,
        spotlight_step=1,
        max_spotlight_steps=3,
        in_combat=True,
    )
    assert combat_decision["decision"] == "act"
    assert combat_decision["continue_after"] is False

    max_step_llm = _DecisionLLM(
        {"decision": "act", "message": "我再翻一页。", "continue_after": True, "reason": "继续"}
    )
    max_step_decision = await CompanionAI(max_step_llm).decide_turn(
        state,
        {},
        {},
        [],
        same_room=True,
        can_consult=False,
        spotlight_step=3,
        max_spotlight_steps=3,
        in_combat=False,
    )
    assert max_step_decision["continue_after"] is False

    consult_llm = _DecisionLLM(
        {"decision": "consult", "message": "你说怎么查？", "continue_after": True, "reason": "问"}
    )
    consult_decision = await CompanionAI(consult_llm).decide_turn(
        state,
        {},
        {},
        [],
        same_room=True,
        can_consult=False,
        spotlight_step=1,
        max_spotlight_steps=3,
    )
    assert consult_decision["decision"] == "act"
    assert consult_decision["continue_after"] is False

    yield_llm = _DecisionLLM(
        {"decision": "yield", "message": "我这边先停。", "continue_after": True, "reason": "交还"}
    )
    yield_step1 = await CompanionAI(yield_llm).decide_turn(
        state,
        {},
        {},
        [],
        same_room=True,
        can_consult=False,
        spotlight_step=1,
        max_spotlight_steps=3,
    )
    assert yield_step1["decision"] == "act"
    yield_step2 = await CompanionAI(yield_llm).decide_turn(
        state,
        {},
        {},
        [],
        same_room=True,
        can_consult=False,
        spotlight_step=2,
        max_spotlight_steps=3,
    )
    assert yield_step2["decision"] == "yield"
    assert yield_step2["continue_after"] is False


def test_frontend_render_turn_handoff_is_plain_kp_bubble_and_banner_hidden_noncombat():
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    root = Path(__file__).resolve().parents[1]
    script = (
        "import * as C from 'file://"
        + str((root / "web" / "components.js").resolve())
        + "';"
        "const html = C.renderTurnHandoff({next_actor:'companion', next_name:'艾琳', "
        "message:'艾琳这边看完了，你接下来打算怎么做？'}, {companionName:'艾琳'});"
        "const hidden = C.turnBannerState({inCombat:false, activeTurnActor:'companion', "
        "turnPhase:'companion_turn', companionName:'艾琳'});"
        "const nonCombat = C.renderTurnBanner({inCombat:false, activeTurnActor:'companion', "
        "turnPhase:'companion_turn', companionName:'艾琳'});"
        "const combat = C.renderTurnBanner({inCombat:true, activeTurnActor:'companion', "
        "turnPhase:'combat_turn', companionName:'艾琳'});"
        "process.stdout.write(JSON.stringify({html, hidden, nonCombat, combat}));"
    )
    result = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    html = payload["html"]
    assert "chat-msg chat-msg-gm is-left" in html
    assert "艾琳这边看完了，你接下来打算怎么做？" in html
    assert "⇄" not in html
    assert "chat-system-item" not in html
    assert "turn-handoff-item" not in html
    assert "KP" in html
    assert payload["hidden"]["hidden"] is True
    assert payload["nonCombat"] == ""
    assert "⚔ 战斗先攻轮" in payload["combat"]
    assert "艾琳" in payload["combat"]

    app_js = (root / "web" / "app.js").read_text(encoding="utf-8")
    assert "awaitingCompanion" not in app_js
    assert "combatWaitingCompanion" in app_js
    assert "clearCompanionSpotlightTimer();" in app_js
    assert "window.clearTimeout(state.play.companionSpotlightTimer)" in app_js
    assert "state.play.companionHasMore = false;" in app_js
    assert "900" in app_js


# ---------------------------------------------------------------------------
# switch_spotlight atomic op + room/position hard rules + fallback room rules
# ---------------------------------------------------------------------------


def test_switch_spotlight_op_switches_all_modes_without_moving_anyone():
    from app.rules.executor import execute_op

    for mode in ("yield", "assist", "scene_cut"):
        state = _handoff_state()
        state.companion.room_id = "lobby"
        result = execute_op(
            state,
            {
                "op": "switch_spotlight",
                "actor_id": "gm",
                "target_id": None,
                "params": {
                    "to": "companion",
                    "mode": mode,
                    "reason": f"GM 切镜头 {mode}",
                },
            },
        )
        assert result.success is True, result.description
        assert state.spotlight_actor == "companion"
        assert state.active_turn_actor == "companion"
        assert state.turn_phase == "companion_turn"
        assert state.current_room_id == "lobby"
        assert state.companion.room_id == "lobby"
        assert state.flags.get("spotlight_mode") == mode
        switched = result.state_delta.get("spotlight_switched")
        assert switched == {
            "to": "companion",
            "mode": mode,
            "reason": f"GM 切镜头 {mode}",
        }

    back = _handoff_state()
    back.active_turn_actor = "companion"
    back.spotlight_actor = "companion"
    back.turn_phase = "companion_turn"
    back.current_room_id = "knott_office"
    back.companion.room_id = "central_library"
    result = execute_op(
        back,
        {
            "op": "switch_spotlight",
            "actor_id": "gm",
            "params": {"to": "player", "mode": "yield", "reason": "队友演完"},
        },
    )
    assert result.success is True
    assert back.spotlight_actor == "player"
    assert back.active_turn_actor == "player"
    assert back.turn_phase == "awaiting_player"
    assert back.current_room_id == "knott_office"
    assert back.companion.room_id == "central_library"
    assert result.state_delta.get("spotlight_switched", {}).get("to") == "player"

    combat = _handoff_state()
    combat.in_combat = True
    result = execute_op(
        combat,
        {
            "op": "switch_spotlight",
            "actor_id": "gm",
            "params": {"to": "companion", "mode": "yield", "reason": "战斗先攻"},
        },
    )
    assert result.success is True
    assert combat.turn_phase == "combat_turn"


def test_switch_spotlight_validator_blocks_cross_room_assist_but_allows_scene_cut():
    from app.rules.executor import execute_op
    from app.verifier.validator import dry_run

    cross = _handoff_state()
    cross.companion.room_id = "central_library"
    assist_op = {
        "op": "switch_spotlight",
        "actor_id": "gm",
        "target_id": None,
        "params": {"to": "companion", "mode": "assist", "reason": "隔空补检定"},
    }
    report = dry_run(cross, [assist_op], {}, ruleset="coc7e")
    assert report.ok is False
    errors = [
        err if isinstance(err, dict) else err.model_dump(mode="json")
        for err in report.errors
    ]
    codes = [err.get("code") for err in errors]
    assert "spotlight_location_mismatch" in codes
    mismatch = next(err for err in errors if err.get("code") == "spotlight_location_mismatch")
    assert "位置问题" in mismatch["message"]
    assert "mode='scene_cut'" in mismatch["message"]

    scene_op = {
        "op": "switch_spotlight",
        "actor_id": "gm",
        "target_id": None,
        "params": {"to": "companion", "mode": "scene_cut", "reason": "切去报社支线"},
    }
    ok_report = dry_run(cross, [scene_op], {}, ruleset="coc7e")
    assert ok_report.ok is True, ok_report.errors
    result = execute_op(cross, scene_op)
    assert result.success is True
    assert cross.spotlight_actor == "companion"
    assert cross.active_turn_actor == "companion"
    assert cross.turn_phase == "companion_turn"
    assert cross.current_room_id == "lobby"
    assert cross.companion.room_id == "central_library"
    assert result.state_delta["spotlight_switched"] == {
        "to": "companion",
        "mode": "scene_cut",
        "reason": "切去报社支线",
    }

    disabled = _handoff_state()
    disabled.companion_enabled = False
    report = dry_run(disabled, [scene_op], {}, ruleset="coc7e")
    assert report.ok is False
    disabled_codes = [
        err.get("code") if isinstance(err, dict) else getattr(err, "code", None)
        for err in report.errors
    ]
    assert "spotlight_target_unavailable" in disabled_codes

    dead = _handoff_state()
    dead.companion.status = "unconscious"
    report = dry_run(dead, [scene_op], {}, ruleset="coc7e")
    assert report.ok is False
    dead_codes = [
        err.get("code") if isinstance(err, dict) else getattr(err, "code", None)
        for err in report.errors
    ]
    assert "spotlight_target_unavailable" in dead_codes


def test_fallback_handoff_distinguishes_same_room_and_split_failure_modes():
    from app.harness.pipeline import TurnPipeline
    from app.rules.models import DiceRollResult, OpExecutionResult

    pipeline = TurnPipeline(None, None)
    failed = [
        OpExecutionResult(
            op="roll_check",
            success=False,
            roll=DiceRollResult(
                actor_id="player", success=False, tier="fail", skill="侦查"
            ),
        )
    ]
    fumbled = [
        OpExecutionResult(
            op="roll_check",
            success=False,
            roll=DiceRollResult(
                actor_id="player", success=False, tier="fumble", fumble=True, skill="侦查"
            ),
        )
    ]

    cross = _handoff_state()
    cross.companion.room_id = "central_library"
    should, mode = pipeline._player_handoff_decision(
        cross,
        acting="player",
        player_input="我翻开抽屉。",
        results=failed,
        old_room="lobby",
    )
    assert should is False
    assert mode == ""
    assert cross.player_spotlight_actions == 1

    cross_fumble = _handoff_state()
    cross_fumble.companion.room_id = "central_library"
    should, mode = pipeline._player_handoff_decision(
        cross_fumble,
        acting="player",
        player_input="我冒险伸手。",
        results=fumbled,
        old_room="lobby",
    )
    assert should is True
    assert mode == "scene_cut"
    assert cross_fumble.current_room_id == "lobby"
    assert cross_fumble.companion.room_id == "central_library"

    cross_san = _handoff_state()
    cross_san.companion.room_id = "central_library"
    cross_san.player.san = 45
    should, mode = pipeline._player_handoff_decision(
        cross_san,
        acting="player",
        player_input="我直视眼前的景象。",
        results=[],
        old_room="lobby",
        pre_san=50,
    )
    assert (should, mode) == (True, "scene_cut")

    same = _handoff_state()
    should, mode = pipeline._player_handoff_decision(
        same,
        acting="player",
        player_input="我翻开抽屉。",
        results=failed,
        old_room="lobby",
    )
    assert (should, mode) == (True, "assist")


class _GmSwitchLLM(_CompanionFlowLLM):
    def __init__(self, switch_op: dict):
        super().__init__()
        self.switch_op = copy.deepcopy(switch_op)

    async def complete_json(
        self, system_prompt, user_prompt, *, task="generic", context=None, **kwargs
    ):
        data = await super().complete_json(
            system_prompt, user_prompt, task=task, context=context, **kwargs
        )
        if task == "gm_story" and "acting_entity_id='companion'" not in system_prompt:
            data = copy.deepcopy(data)
            data["state_ops"] = [copy.deepcopy(self.switch_op)]
        return data


@pytest.mark.asyncio
async def test_gm_switch_spotlight_tool_cuts_spotlight_and_passes_mode_to_companion(app):
    pipeline = app.state.pipeline
    repo = app.state.repository
    for idx, mode in enumerate(("yield", "assist", "scene_cut")):
        created = await pipeline.create_session(
            "coc_corbitt_house",
            _coc_sheet(),
            seed=421 + idx,
            enable_companion=True,
            allow_reaction_pause=False,
        )
        sid = created["session_id"]
        snap = await repo.get_snapshot(sid)
        if mode == "scene_cut":
            snap["companion"]["room_id"] = "boston_globe"
            await repo.update_snapshot_state(sid, snap)
            cache = getattr(app.state, "cache", None)
            if cache is not None:
                try:
                    await cache.delete_view(sid)
                except Exception:
                    pass
            snap = await repo.get_snapshot(sid)
        before_player_room = snap["current_room_id"]
        before_comp_room = snap["companion"]["room_id"]
        reason = f"GM switch {mode}"
        op = {
            "op": "switch_spotlight",
            "actor_id": "gm",
            "target_id": None,
            "params": {"to": "companion", "mode": mode, "reason": reason},
        }
        llm = _GmSwitchLLM(op)
        frames, done = await _pipeline_turn(
            pipeline, sid, "我翻翻桌上的文件。", llm, seed=51 + idx
        )
        handoff_events = [
            frame["data"] for frame in frames if frame.get("event") == "turn_handoff"
        ]
        assert handoff_events, mode
        assert handoff_events[-1]["next_actor"] == "companion"
        assert done["session"]["active_turn_actor"] == "companion"
        assert done["session"]["turn_phase"] == "companion_turn"
        assert done["session"]["spotlight_actor"] == "companion"
        assert done["state_delta"]["spotlight_switched"] == {
            "to": "companion",
            "mode": mode,
            "reason": reason,
        }
        snap = await repo.get_snapshot(sid)
        assert snap["current_room_id"] == before_player_room
        assert snap["companion"]["room_id"] == before_comp_room
        assert snap["flags"].get("spotlight_mode") == mode

        frames2: list[dict] = []
        async for frame in pipeline.run_companion_turn(
            sid, {"force_act": True}, llm=llm, seed=61 + idx
        ):
            frames2.append(frame)
        decision_calls = [
            call
            for call in llm.calls
            if call["task"] in {"companion_decision", "companion"}
            and "现在轮到你在跑团中独立行动" in call["user"]
        ]
        assert decision_calls, mode
        assert f'"spotlight_mode": "{mode}"' in decision_calls[-1]["user"]


@pytest.mark.asyncio
async def test_pipeline_rejects_gm_cross_room_assist_switch_spotlight(app):
    pipeline = app.state.pipeline
    repo = app.state.repository
    created = await pipeline.create_session(
        "coc_corbitt_house",
        _coc_sheet(),
        seed=423,
        enable_companion=True,
        allow_reaction_pause=False,
    )
    sid = created["session_id"]
    snap = await repo.get_snapshot(sid)
    snap["companion"]["room_id"] = "boston_globe"
    await repo.update_snapshot_state(sid, snap)
    cache = getattr(app.state, "cache", None)
    if cache is not None:
        try:
            await cache.delete_view(sid)
        except Exception:
            pass
    llm = _GmSwitchLLM(
        {
            "op": "switch_spotlight",
            "actor_id": "gm",
            "target_id": None,
            "params": {
                "to": "companion",
                "mode": "assist",
                "reason": "跨房间补检定",
            },
        }
    )
    frames, done = await _pipeline_turn(
        pipeline, sid, "我翻开桌上的文件。", llm, seed=65
    )
    assert done["session"]["active_turn_actor"] == "player"
    assert done["session"]["turn_phase"] == "awaiting_player"
    assert done["session"]["spotlight_actor"] == "player"
    assert not any(frame.get("event") == "turn_handoff" for frame in frames)
    assert "spotlight_switched" not in (done.get("state_delta") or {})
    errors = (done.get("verifier") or {}).get("rollback_errors") or []
    codes = [
        err.get("code") if isinstance(err, dict) else getattr(err, "code", None)
        for err in errors
    ]
    assert "spotlight_location_mismatch" in codes
    snap_after = await repo.get_snapshot(sid)
    assert snap_after["current_room_id"] == snap["current_room_id"]
    assert snap_after["companion"]["room_id"] == "boston_globe"


class _CompanionGmSwitchToPlayerLLM(_ContinueSpotlightLLM):
    async def complete_json(
        self, system_prompt, user_prompt, *, task="generic", context=None, **kwargs
    ):
        data = await super().complete_json(
            system_prompt, user_prompt, task=task, context=context, **kwargs
        )
        if task == "gm_story" and "acting_entity_id='companion'" in system_prompt:
            data = copy.deepcopy(data)
            data["state_ops"] = [
                {
                    "op": "switch_spotlight",
                    "actor_id": "gm",
                    "target_id": None,
                    "params": {
                        "to": "player",
                        "mode": "yield",
                        "reason": "队友演完这一拍交还玩家",
                    },
                }
            ]
        return data


@pytest.mark.asyncio
async def test_companion_turn_gm_switch_spotlight_to_player_ends_multi_act(app):
    pipeline = app.state.pipeline
    repo = app.state.repository
    created = await pipeline.create_session(
        "coc_corbitt_house",
        _coc_sheet(),
        seed=424,
        enable_companion=True,
        allow_reaction_pause=False,
    )
    sid = created["session_id"]
    await _pipeline_turn(
        pipeline,
        sid,
        "艾琳，你先看看桌上的文件。",
        _CompanionFlowLLM(),
        seed=66,
    )
    snap_before = await repo.get_snapshot(sid)
    assert snap_before["active_turn_actor"] == "companion"
    before_player_room = snap_before["current_room_id"]
    before_comp_room = snap_before["companion"]["room_id"]

    llm = _CompanionGmSwitchToPlayerLLM()
    frames: list[dict] = []
    async for frame in pipeline.run_companion_turn(
        sid, {"force_act": True}, llm=llm, seed=67
    ):
        frames.append(frame)
    done = next(
        frame["data"] for frame in reversed(frames) if frame.get("event") == "done"
    )
    assert done.get("decision") == "act"
    assert done["has_more_spotlight"] is False
    assert done["turn_handoff"]["next_actor"] == "player"
    assert done["session"]["active_turn_actor"] == "player"
    assert done["session"]["turn_phase"] == "awaiting_player"
    assert done["session"]["spotlight_actor"] == "player"
    assert done["state_delta"]["spotlight_switched"] == {
        "to": "player",
        "mode": "yield",
        "reason": "队友演完这一拍交还玩家",
    }
    snap_after = await repo.get_snapshot(sid)
    assert snap_after["active_turn_actor"] == "player"
    assert snap_after["turn_phase"] == "awaiting_player"
    assert snap_after["current_room_id"] == before_player_room
    assert snap_after["companion"]["room_id"] == before_comp_room


def test_narrator_includes_switch_spotlight_docs_and_wonderland_fewshots():
    from app.harness.narrator import Narrator

    narrator = Narrator(None, {})
    required = (
        "switch_spotlight",
        "【原子操作 AtomicOps（20 种，只能用这些 op）】",
        "【切换焦点（Spotlight）与点名语感参考（来自真实跑团 LOG）】",
        "只学节奏和自然语感",
        "位置问题",
        "白弗和煎饼可以丢侦查或者聆听",
        "煎饼要试试吗",
        "白弗也过一个聆听",
        "那么煎饼的回合结束了喔",
        "接下来是优的回合",
        "白弗的第三日晚间",
        "恩，等你把想处理的事情处理完再进入优的回合",
        "那先跳到白弗叭",
        "中午，煎饼，请",
        "你过于动摇，以至于无法继续行动……优的特殊剧情了喔",
        "spotlight_location_mismatch",
        'mode="assist"',
        'mode="scene_cut"',
        "我先查到这儿，艾琳你看看吧",
        '"op":"switch_spotlight"',
        '"mode":"yield"',
        '"mode":"scene_cut"',
    )
    for style in ("group_kp", "tabletop_crisp"):
        prompt = narrator._gm_system_prompt(style)
        for phrase in required:
            assert phrase in prompt, (style, phrase)
        stream_prompt = narrator._system_prompt(style)
        assert "煎饼要试试吗" in stream_prompt
        assert "优的特殊剧情了喔" in stream_prompt
        assert "位置问题" in stream_prompt


# ---------------------------------------------------------------------------
# Pure spotlight handoff sovereignty regression:
# player yields -> no pre-rolled companion check / no KP acting for companion;
# companion declares their own action in POST /companion-turn before dice/KP.
# ---------------------------------------------------------------------------


def test_pure_spotlight_handoff_recognizer_and_prompt_iron_rules():
    from app.harness.narrator import Narrator
    from app.harness.referee import Referee, is_pure_spotlight_handoff

    pure_cases = (
        "我就这样先，艾琳你来看看",
        "艾琳你来吧",
        "我先看到这儿，艾琳你看看",
        "交给艾琳",
        "先切去看看艾琳那边",
        "先切去艾琳那边",
        "先看艾琳这边",
        "我这边完了，交给艾琳",
        "轮到艾琳",
        "我先查到这儿，艾琳你看看吧",
    )
    for text in pure_cases:
        assert is_pure_spotlight_handoff(text, "艾琳·哈珀") is True, text

    mixed_cases = (
        "我把合同收进包里，顺便叫艾琳看看租约",
        "我翻合同，顺便叫艾琳帮我放风",
        "我查看桌上的委托合同，艾琳你来接手看看。",
        "我仔细看看办公室的桌面，艾琳你来接着查。",
        "让林澈去查阅图书馆使用索引。",
        "让艾琳去撬锁",
        "叫艾琳看看租约",
    )
    for text in mixed_cases:
        assert is_pure_spotlight_handoff(text, "艾琳·哈珀") is False, text
    assert is_pure_spotlight_handoff("让林澈去查阅图书馆使用索引。", "林澈") is False

    narrator = Narrator(None, {})
    for style in ("group_kp", "tabletop_crisp"):
        prompt = narrator._gm_system_prompt(style)
        for phrase in (
            "绝不替队友行动",
            "绝不替队友做决定",
            "禁止替队友发任何 interact_object、unlock_clue、move_entity、unlock_door、roll_check 等操作单",
            "我就这样先，艾琳你来看看",
            "行，艾琳这边呢，打算先看什么？",
            "switch_spotlight",
        ):
            assert phrase in prompt, (style, phrase)
        assert "没去动那份租约" not in prompt
        assert "艾琳没去" not in prompt
        assert "艾琳正翻开" not in prompt

    referee_prompt = Referee(None)._system_prompt(
        "coc7e", ["侦查", "图书馆使用"], None, acting="player"
    )
    for phrase in (
        "SPOTLIGHT HANDOFF IRON RULE",
        "严禁替队友开检定/掷骰",
        "队友的行动与检定只会在接下来队友自己的回合里由队友本人申报后再判定",
        "proposed_ops=[]",
        "roll_check",
    ):
        assert phrase in referee_prompt, phrase


@pytest.mark.asyncio
async def test_referee_pure_handoff_short_circuits_without_llm_or_companion_roll():
    from app.harness.referee import Referee

    class _ExplodingLLM:
        is_mock = False
        model = "exploding-handoff"

        async def complete_json(self, *args, **kwargs):
            raise AssertionError("Referee must not call the LLM for a pure spotlight handoff")

        async def stream_text(self, *args, **kwargs):
            raise AssertionError("Referee must not stream for a pure spotlight handoff")
            yield ""

    state = _handoff_state()
    plan = await Referee(_ExplodingLLM()).propose(
        state.model_dump(mode="json"),
        {"id": "m", "ruleset": "coc7e"},
        "我就这样先，艾琳你来看看",
    )
    assert plan.ruling_tier == "auto_succeed"
    assert plan.acting_entity_id == "player"
    assert plan.proposed_ops == []
    assert plan.in_game_minutes_elapsed == 0
    assert plan.is_ooc is False


@pytest.mark.asyncio
async def test_pure_handoff_player_turn_zero_dice_zero_overreach_then_companion_action_first(app):
    pipeline = app.state.pipeline
    repo = app.state.repository
    created = await pipeline.create_session(
        "coc_corbitt_house",
        _coc_sheet(),
        seed=431,
        enable_companion=True,
        allow_reaction_pause=False,
    )
    sid = created["session_id"]
    view_before = await pipeline.build_session_view(sid, use_cache=False)
    llm = _CompanionFlowLLM()

    frames, done = await _pipeline_turn(
        pipeline, sid, "我就这样先，艾琳你来看看", llm, seed=81
    )
    # Zero LLM calls on the player's pure handoff turn.
    assert llm.calls == [], [call.get("task") for call in llm.calls]
    assert done["ruling_tier"] == "auto_succeed"
    assert done["dice_rolls"] == []
    assert done["gm_ops"] == []
    names = [frame.get("event") for frame in frames]
    assert "dice" not in names
    assert "companion_action" not in names
    assert "token" not in names
    # Exactly one short KP handoff bubble (never a narration + handoff duplicate).
    handoff_frames = [frame["data"] for frame in frames if frame.get("event") == "turn_handoff"]
    assert len(handoff_frames) == 1
    handoff = handoff_frames[0]
    assert handoff["next_actor"] == "companion"
    assert handoff["next_name"] == "艾琳·哈珀"
    assert "艾琳" in handoff["message"]
    assert len(handoff["message"]) <= 32
    assert "接下来轮到" not in handoff["message"]
    assert done.get("narration") in ("", None)
    assert done["turn_handoff"]["message"] == handoff["message"]
    assert done["state_delta"]["spotlight_switched"]["to"] == "companion"
    assert done["state_delta"]["spotlight_switched"]["mode"] == "yield"
    view_after = await pipeline.build_session_view(sid, use_cache=False)
    assert view_after["active_turn_actor"] == "companion"
    assert view_after["spotlight_actor"] == "companion"
    assert view_after["turn_phase"] == "companion_turn"
    assert view_after["current_room"]["room_id"] == view_before["current_room"]["room_id"]
    assert view_after["player"] == view_before["player"]
    snap = await repo.get_snapshot(sid)
    assert snap["flags"].get("spotlight_mode") == "yield"
    assert snap["flags"].get("_turn_rolls") in ([], None)
    events = await repo.get_events(sid, limit=200)
    turn1_events = [ev for ev in events if int(ev.get("turn_seq") or 0) == 1]
    turn1_types = [str(ev.get("event_type")) for ev in turn1_events]
    assert "dice_roll" not in turn1_types
    assert "companion_action" not in turn1_types
    assert "narration" not in turn1_types
    assert "op_applied" not in turn1_types
    assert turn1_types.count("turn_handoff") == 1

    # Step B: companion's own turn — companion_action must render before dice/KP.
    frames2: list[dict] = []
    async for frame in pipeline.run_companion_turn(
        sid, {"force_act": True}, llm=llm, seed=82
    ):
        frames2.append(frame)
    done2 = next(
        frame["data"] for frame in reversed(frames2) if frame.get("event") == "done"
    )
    assert done2.get("decision") == "act"
    assert done2["companion_action"]["text"] == llm.decision["message"]
    assert done2["companion_action"]["actor_id"] == "companion"
    names2 = [frame.get("event") for frame in frames2]
    companion_action_idx = names2.index("companion_action")
    dice_idx = names2.index("dice")
    token_indices = [idx for idx, name in enumerate(names2) if name == "token"]
    assert token_indices, names2
    assert companion_action_idx < dice_idx < min(token_indices), names2
    dice_data = frames2[dice_idx]["data"]
    assert dice_data["dice_rolls"]
    assert all(
        str(roll.get("actor_id")) == "companion" for roll in dice_data["dice_rolls"]
    )
    # Companion finishes this single beat and hands the spotlight back to player.
    assert done2["turn_handoff"]["next_actor"] == "player"
    assert done2["session"]["turn_phase"] == "awaiting_player"

    history = await repo.get_public_turn_history(sid, limit=20)
    assert len(history) == 2
    turn1, turn2 = history
    assert turn1["player_input"] == "我就这样先，艾琳你来看看"
    assert turn1["dice_rolls"] == []
    assert turn1["companion_action"] == ""
    assert turn1["narration"] == ""
    assert turn1["turn_handoff"]["next_actor"] == "companion"
    assert turn1["turn_handoff"]["message"] == handoff["message"]
    assert turn2["companion_action"] == llm.decision["message"]
    assert turn2["player_input"] == ""
    assert turn2["dice_rolls"]
    assert turn2["narration"]
    assert turn2["turn_handoff"]["next_actor"] == "player"
    events2 = await repo.get_events(sid, limit=300)
    turn2_types = [
        str(ev.get("event_type"))
        for ev in events2
        if int(ev.get("turn_seq") or 0) == 2
    ]
    assert turn2_types.index("companion_action") < turn2_types.index("dice_roll")
    assert turn2_types.index("dice_roll") < turn2_types.index("narration")


@pytest.mark.asyncio
async def test_pure_handoff_via_api_and_post_companion_turn_orders_action_before_checks(app, client):
    created = await create_session(
        client,
        "coc7e",
        allow_reaction_pause=False,
    )
    sid = created["session_id"]
    before = (await _view(client, sid))
    status, events, raw = await stream_turn(
        client, sid, _turn_body("我就这样先，艾琳你来看看")
    )
    assert status == 200, raw
    names = [event.get("event") for event in events]
    assert "dice" not in names
    assert "token" not in names
    assert "companion_action" not in names
    handoffs = [event["data"] for event in events if event.get("event") == "turn_handoff"]
    assert len(handoffs) == 1
    assert handoffs[0]["next_actor"] == "companion"
    done = next(event["data"] for event in reversed(events) if event.get("event") == "done")
    assert done["ruling_tier"] == "auto_succeed"
    assert done["dice_rolls"] == []
    assert done["gm_ops"] == []
    assert done["session"]["turn_phase"] == "companion_turn"
    snap = await app.state.repository.get_snapshot(sid)
    assert snap["flags"].get("spotlight_mode") == "yield"
    assert snap["active_turn_actor"] == "companion"

    # Brief the companion in squad chat and immediately trigger POST /companion-turn.
    chat = await client.post(
        f"/api/v1/sessions/{sid}/squad-chat",
        json={"message": "你检查一下书桌和桌面，看看有什么。"},
    )
    assert chat.status_code == 200, chat.text
    status2, events2, raw2 = await stream_post(
        client,
        f"/api/v1/sessions/{sid}/companion-turn",
        {
            "force_act": True,
            "handoff_from_player": False,
            "stream": True,
            "client_request_id": uuid.uuid4().hex,
        },
    )
    assert status2 == 200, raw2
    names2 = [event.get("event") for event in events2]
    assert "companion_action" in names2, names2
    assert "dice" in names2, names2
    token_indices = [idx for idx, name in enumerate(names2) if name == "token"]
    assert token_indices, names2
    action_idx = names2.index("companion_action")
    dice_idx = names2.index("dice")
    assert action_idx < dice_idx < min(token_indices), names2
    dice_event = events2[dice_idx]["data"]
    assert dice_event["dice_rolls"]
    assert all(
        str(roll.get("actor_id")) == "companion"
        for roll in dice_event["dice_rolls"]
    )
    done2 = next(
        event["data"] for event in reversed(events2) if event.get("event") == "done"
    )
    assert done2["companion_action"]["actor_id"] == "companion"
    assert done2["companion_action"]["text"]
    after = await _view(client, sid)
    assert after["current_room"]["room_id"] == before["current_room"]["room_id"]
    history = after.get("history") or []
    assert len(history) >= 2
    turn1, turn2 = history[-2], history[-1]
    assert turn1["player_input"] == "我就这样先，艾琳你来看看"
    assert turn1["dice_rolls"] == []
    assert turn1["turn_handoff"]["message"] == handoffs[0]["message"]
    assert turn2["companion_action"] == done2["companion_action"]["text"]
    assert turn2["dice_rolls"]
    assert turn2["narration"]


@pytest.mark.asyncio
async def test_composite_player_action_and_companion_handoff_keeps_player_action_and_no_override(app):
    pipeline = app.state.pipeline
    repo = app.state.repository
    created = await pipeline.create_session(
        "coc_corbitt_house",
        _coc_sheet(),
        seed=432,
        enable_companion=True,
        allow_reaction_pause=False,
    )
    sid = created["session_id"]

    class _CompositeOverreachLLM(_CompanionFlowLLM):
        async def complete_json(
            self, system_prompt, user_prompt, *, task="generic", context=None, **kwargs
        ):
            self.calls.append({"task": task, "system": system_prompt, "user": user_prompt})
            if task == "referee":
                # Simulate an LLM trying to pre-roll for the companion.
                return {
                    "ruling_tier": "require_check",
                    "ruling_reason": "模拟越权替队友检定。",
                    "acting_entity_id": "companion",
                    "proposed_ops": [
                        {
                            "op": "roll_check",
                            "actor_id": "companion",
                            "params": {
                                "skill_or_ability": "图书馆使用",
                                "kind": "skill",
                                "dc_or_difficulty": None,
                            },
                        }
                    ],
                    "companion_should_speak": False,
                    "in_game_minutes_elapsed": 5,
                    "gm_guidance": "按队友检定结算。",
                    "is_ooc": False,
                }
            if task == "gm_story":
                return {
                    "narration": "你把桌上的合同收进包里。",
                    "state_ops": [
                        {
                            "op": "set_flag",
                            "actor_id": "player",
                            "params": {"key": "contract_packed", "value": True},
                        },
                        {
                            "op": "interact_object",
                            "actor_id": "companion",
                            "params": {"object_id": "knott_commission_contract"},
                        },
                    ],
                    "memory_note": "玩家把合同收进包里。",
                    "is_ooc": False,
                }
            return await super().complete_json(
                system_prompt, user_prompt, task=task, context=context, **kwargs
            )

    llm = _CompositeOverreachLLM()
    frames, done = await _pipeline_turn(
        pipeline,
        sid,
        "我把合同收进包里，顺便叫艾琳看看租约",
        llm,
        seed=83,
    )
    # Composite input is NOT a pure handoff: the player's own action runs first.
    assert done["ruling_tier"] == "auto_succeed"
    assert done["dice_rolls"] == []
    assert done.get("narration") and "收进包里" in done["narration"]
    assert done["gm_ops"]
    assert all(str(op.get("actor_id")) == "player" for op in done["gm_ops"])
    assert all(str(op.get("op")) != "interact_object" for op in done["gm_ops"])
    snap = await repo.get_snapshot(sid)
    assert snap["flags"].get("contract_packed") is True
    names = [frame.get("event") for frame in frames]
    assert "dice" not in names
    assert "companion_action" not in names
    handoffs = [frame["data"] for frame in frames if frame.get("event") == "turn_handoff"]
    assert len(handoffs) == 1
    assert handoffs[0]["next_actor"] == "companion"
    assert done["session"]["active_turn_actor"] == "companion"
    assert done["session"]["turn_phase"] == "companion_turn"
