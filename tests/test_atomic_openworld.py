"""End-to-end v2 tests: 5-step atomic pipeline and open-world invariants.

These tests exercise the real ``TurnPipeline`` against a temp SQLite DB
(through the standard ``app`` fixture + ``TurnPipeline``), using a custom
scripted LLM test double that supports ``complete_json`` for
``task="referee"``, ``task="gm_story"`` and ``task="companion"`` plus a
``stream_text`` fallback.  No network calls and no API keys are used.

Covered invariants:
  (a) atomic rollback + anti-白嫖 (failed narration never persisted, shop
      grant/transfer guard, truthful retry narration)
  (b) open-world movement (dynamic rooms, bidirectional links, persistence,
      locked/unconnected barriers)
  (c) open-world freeform item creativity (grant_item + consume_item_id,
      Art/Fast-Talk checks, modify_stat + transfer_item)
  (d) dynamic NPC persistence + anti-resurrection (register_npc, dead status
      persisted, dead actions/re-registration blocked)
  (e) natural-language memory + embedding cosine recall, cold-history
      ``[ref:turn_N]`` archive/pointers/search/API/public sanitization
  (f) OOC query fix (no clock ticks, no elapsed time, no stall/fail-forward,
      accurate location/inventory answer)
"""
from __future__ import annotations

import copy
import json
import uuid
from typing import Any

import pytest

from app.harness.director import Director
from app.harness.referee import Referee, is_ooc_query
from app.modules.builtin import get_builtin_module
from app.rules import derive_character
from app.rules.dice import roll_d100_coc

FORBIDDEN_KEYS = {
    "gm_only",
    "gm_truth",
    "secret",
    "secret_keywords",
    "dialogue_hooks",
    "private_ho",
    "ho",
    "raw_text",
    "blueprint",
    "blueprint_json",
    "companion_monologues",
    "private_monologue",
}

COC_ATTRS = {
    "STR": 55,
    "CON": 60,
    "SIZ": 55,
    "DEX": 60,
    "APP": 50,
    "INT": 65,
    "POW": 55,
    "EDU": 70,
    "LUCK": 60,
}


def coc_sheet(
    *,
    name: str = "原子测试调查员",
    skills: dict[str, Any] | None = None,
    gold: int = 20,
    inventory: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    payload = {
        "name": name,
        "occupation": "私家侦探",
        "attributes": dict(COC_ATTRS),
        "skills": {
            "侦查": 70,
            "图书馆使用": 60,
            "话术": 99,
            "艺术/手艺": 99,
            "说服": 99,
            "潜行": 99,
            "妙手": 99,
            "撬锁": 99,
            "格斗": 60,
            "闪避": 60,
        },
    }
    if skills:
        payload["skills"].update(skills)
    sheet = derive_character("coc7e", payload)
    sheet["gold"] = int(gold)
    if inventory is not None:
        sheet["inventory"] = copy.deepcopy(inventory)
    return sheet


def dnd_sheet(
    *,
    name: str = "原子测试冒险者",
    gold: int = 20,
    skills: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = {
        "name": name,
        "class_id": "sorcerer",
        "race": "human",
        "level": 1,
        "attributes": {"STR": 8, "DEX": 13, "CON": 14, "INT": 10, "WIS": 12, "CHA": 15},
        "skills": {
            "Deception": 99,
            "Persuasion": 99,
            "Performance": 99,
            "Investigation": 99,
            "Arcana": 99,
            "Sleight of Hand": 99,
            "Stealth": 99,
        },
        "known_spells": ["fire_bolt", "magic_missile", "shield"],
    }
    if skills:
        payload["skills"].update(skills)
    sheet = derive_character("dnd5e", payload)
    sheet["gold"] = int(gold)
    return sheet


def referee_auto(reason: str = "常规行动，由 GM 叙事结算。", **extra: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "ruling_tier": "auto_succeed",
        "ruling_reason": reason,
        "acting_entity_id": "player",
        "proposed_ops": [],
        "companion_should_speak": False,
        "companion_trigger_reason": "",
        "in_game_minutes_elapsed": 2,
        "gm_guidance": reason,
        "is_ooc": False,
    }
    data.update(extra)
    return data


def referee_check(
    skill: str,
    *,
    actor: str = "player",
    kind: str = "skill",
    dc: Any = None,
    hidden: bool = False,
    reason: str = "需要检定。",
) -> dict[str, Any]:
    return {
        "ruling_tier": "hidden_check" if hidden else "require_check",
        "ruling_reason": reason,
        "acting_entity_id": actor,
        "proposed_ops": [
            {
                "op": "roll_check",
                "actor_id": actor,
                "params": {
                    "skill_or_ability": skill,
                    "kind": kind,
                    "dc_or_difficulty": dc,
                    "advantage": "normal",
                    "bonus_penalty_dice": 0,
                    "is_hidden": hidden,
                },
            }
        ],
        "companion_should_speak": False,
        "companion_trigger_reason": "",
        "in_game_minutes_elapsed": 3,
        "gm_guidance": "严格按检定结果执行并叙事。",
        "is_ooc": False,
    }


def gm_story(
    narration: str,
    state_ops: list[dict[str, Any]] | None = None,
    *,
    memory_note: str | None = None,
    is_ooc: bool = False,
) -> dict[str, Any]:
    return {
        "narration": narration,
        "state_ops": copy.deepcopy(state_ops or []),
        "memory_note": memory_note,
        "is_ooc": is_ooc,
    }


class ScriptedAtomicLLM:
    """Deterministic v2 LLM double logging every call and prompt.

    Each task can be configured with a dict (returned for every call), a list
    (consumed in order, last entry repeated) or a callable ``fn(call)``.  This
    lets tests script multi-attempt GM retries while still asserting on the
    exact ``rollback_errors`` / context passed by the real pipeline.
    """

    is_mock = False
    model = "scripted-atomic-llm"
    configured = True

    def __init__(
        self,
        *,
        referee: Any = None,
        gm_story: Any = None,
        companion: Any = None,
        narrator_chunks: list[str] | None = None,
    ):
        self.responses: dict[str, Any] = {
            "referee": referee if referee is not None else referee_auto(),
            "gm_story": gm_story if gm_story is not None else gm_story_default(),
            "companion": companion
            if companion is not None
            else {
                "public_speech": "我盯着门口，留神四周动静。",
                "private_monologue": "先别把底牌全亮出来。",
                "trust_delta": 0,
                "ho_trigger": False,
                "should_speak": False,
            },
        }
        self.narrator_chunks = narrator_chunks
        self.calls: list[dict[str, Any]] = []
        self._indices: dict[str, int] = {}
        self.last_usage: dict[str, Any] | None = None

    def set(self, task: str, response: Any) -> None:
        self.responses[task] = response
        self._indices[task] = 0

    def reset_calls(self) -> None:
        self.calls.clear()
        self._indices.clear()

    def calls_for(self, task: str) -> list[dict[str, Any]]:
        return [call for call in self.calls if call.get("task") == task]

    def last_call(self, task: str) -> dict[str, Any] | None:
        matches = self.calls_for(task)
        return matches[-1] if matches else None

    def _resolve(self, task: str, call: dict[str, Any]) -> Any:
        spec = self.responses.get(task)
        if isinstance(spec, list):
            index = self._indices.get(task, 0)
            if index >= len(spec):
                index = len(spec) - 1 if spec else 0
            self._indices[task] = index + 1
            spec = spec[index] if spec else {}
        if callable(spec):
            spec = spec(call)
        if isinstance(spec, BaseException):
            raise spec
        if isinstance(spec, dict):
            return copy.deepcopy(spec)
        return spec

    async def complete_json(
        self,
        system_prompt: str = "",
        user_prompt: str = "",
        *,
        task: str = "generic",
        context: dict | None = None,
        model: str | None = None,
        response_schema: Any = None,
    ) -> dict[str, Any]:
        call = {
            "method": "complete_json",
            "task": task,
            "system_prompt": system_prompt,
            "user_prompt": user_prompt,
            "context": context,
            "model": model,
            "response_schema": response_schema,
        }
        self.calls.append(call)
        result = self._resolve(task, call)
        call["response"] = copy.deepcopy(result) if isinstance(result, dict) else result
        if not isinstance(result, dict):
            return {}
        return result

    async def stream_text(
        self,
        system_prompt: str = "",
        user_prompt: str = "",
        *,
        task: str = "narrator",
        context: dict | None = None,
        model: str | None = None,
    ):
        call = {
            "method": "stream_text",
            "task": task,
            "system_prompt": system_prompt,
            "user_prompt": user_prompt,
            "context": context,
            "model": model,
        }
        self.calls.append(call)
        if task != "narrator":
            payload = await self.complete_json(
                system_prompt,
                user_prompt,
                task=task,
                context=context,
                model=model,
            )
            yield json.dumps(payload, ensure_ascii=False)
            return
        chunks = self.narrator_chunks
        if chunks is None:
            last_gm = self.last_call("gm_story")
            narration = ""
            if last_gm:
                resp = last_gm.get("response") or {}
                if isinstance(resp, dict):
                    narration = str(resp.get("narration") or "")
            chunks = [narration or "雨声敲打着窗棂，故事继续向前。"]
        for chunk in chunks:
            if chunk:
                yield str(chunk)

    def reset_usage(self) -> None:
        self.last_usage = None

    def consume_usage(self) -> dict[str, Any]:
        return {
            "prompt_tokens": 120,
            "completion_tokens": 40,
            "total_tokens": 160,
            "calls": max(1, len(self.calls)),
        }

    async def close(self) -> None:
        return None


def gm_story_default() -> dict[str, Any]:
    return gm_story("雨幕低垂，街灯在湿石板上碎成一片微光。")


async def run_turn(
    app: Any,
    session_id: str,
    llm: ScriptedAtomicLLM,
    text: str,
    *,
    seed: int = 101,
    actor: str = "player",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    pipeline = app.state.pipeline
    body = {
        "client_request_id": uuid.uuid4().hex,
        "player_input": text,
        "mode": "delegate_companion" if actor == "companion" else "normal",
        "preferred_actor_id": actor,
    }
    frames: list[dict[str, Any]] = []
    async for frame in pipeline.stream_turn(session_id, body, llm=llm, seed=seed):
        frames.append(frame)
    done: dict[str, Any] = {}
    for frame in reversed(frames):
        if frame.get("event") == "done":
            data = frame.get("data")
            done = data if isinstance(data, dict) else {}
            break
    return frames, done


async def new_session(
    app: Any,
    module_id: str = "coc_corbitt_house",
    *,
    sheet: dict[str, Any] | None = None,
    seed: int = 12345,
    enable_companion: bool = False,
) -> str:
    blueprint = get_builtin_module(module_id)
    assert blueprint is not None, f"missing builtin module {module_id}"
    ruleset = str(getattr(blueprint, "ruleset", "") or blueprint.model_dump()["ruleset"])
    if sheet is None:
        sheet = dnd_sheet() if ruleset == "dnd5e" else coc_sheet()
    pipeline = app.state.pipeline
    created = await pipeline.create_session(
        module_id,
        sheet,
        seed=seed,
        enable_companion=enable_companion,
        allow_reaction_pause=False,
    )
    return str(created["session_id"])


def token_text(frames: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for frame in frames:
        if frame.get("event") not in {"token", "narration_delta"}:
            continue
        data = frame.get("data") or {}
        if isinstance(data, dict):
            piece = data.get("delta") or data.get("text") or data.get("token") or ""
            if piece:
                parts.append(str(piece))
    return "".join(parts)


def call_blob(call: dict[str, Any] | None) -> str:
    if not isinstance(call, dict):
        return ""
    return json.dumps(
        {
            "system": call.get("system_prompt") or "",
            "user": call.get("user_prompt") or "",
            "context": call.get("context"),
        },
        ensure_ascii=False,
        default=str,
    )


def walk_keys(value: Any, found: set[str] | None = None) -> set[str]:
    if found is None:
        found = set()
    if isinstance(value, dict):
        for key, item in value.items():
            found.add(str(key))
            walk_keys(item, found)
    elif isinstance(value, list):
        for item in value:
            walk_keys(item, found)
    return found


def assert_no_forbidden_keys(value: Any, context: str = "") -> None:
    leaked = {key.lower() for key in walk_keys(value)} & {
        key.lower() for key in FORBIDDEN_KEYS
    }
    assert not leaked, f"{context} leaked forbidden keys: {leaked}"


async def get_snapshot(app: Any, session_id: str) -> dict[str, Any]:
    repo = app.state.repository
    snap = await repo.get_snapshot(session_id)
    assert isinstance(snap, dict), f"missing snapshot for {session_id}"
    return snap


async def save_snapshot(app: Any, session_id: str, snap: dict[str, Any]) -> None:
    repo = app.state.repository
    turn = int(snap.get("turn_number") or 0)
    await repo.save_snapshot(session_id, turn, snap)
    cache = getattr(app.state, "cache", None)
    if cache is not None:
        try:
            await cache.delete_view(session_id)
        except Exception:
            pass


def inventory_ids(snap: dict[str, Any]) -> list[str]:
    items = ((snap.get("player") or {}).get("inventory") or [])
    result: list[str] = []
    for item in items:
        if isinstance(item, dict):
            for key in ("item_id", "name"):
                if item.get(key):
                    result.append(str(item[key]))
        elif item:
            result.append(str(item))
    return result


def snapshot_has_item(snap: dict[str, Any], *needles: str) -> bool:
    blob = json.dumps(snap.get("player", {}).get("inventory") or [], ensure_ascii=False)
    return any(needle and needle in blob for needle in needles)


def npc_map(snap: dict[str, Any]) -> dict[str, dict[str, Any]]:
    raw = snap.get("npcs") or {}
    if isinstance(raw, dict):
        result: dict[str, dict[str, Any]] = {}
        for key, value in raw.items():
            if isinstance(value, dict):
                data = dict(value)
                data.setdefault("npc_id", str(key))
                result[str(data.get("npc_id") or key)] = data
        return result
    if isinstance(raw, list):
        return {
            str(item.get("npc_id") or item.get("actor_id")): dict(item)
            for item in raw
            if isinstance(item, dict)
        }
    return {}


def clock_ticks(snap: dict[str, Any]) -> dict[str, int]:
    clocks = snap.get("clocks") or {}
    if isinstance(clocks, dict):
        return {
            str(key): int((value or {}).get("ticks") or 0)
            for key, value in clocks.items()
            if isinstance(value, dict)
        }
    if isinstance(clocks, list):
        return {
            str(item.get("clock_id")): int(item.get("ticks") or 0)
            for item in clocks
            if isinstance(item, dict)
        }
    return {}


def json_safe(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


# ===========================================================================
# (a) Atomic rollback + anti-白嫖
# ===========================================================================
@pytest.mark.asyncio
async def test_atomic_rollback_and_anti_freeload(app):
    sid = await new_session(
        app,
        "dnd_delian_tomb",
        sheet=dnd_sheet(gold=1),
        seed=301,
    )
    repo = app.state.repository
    snap_before = await get_snapshot(app, sid)
    assert (snap_before.get("current_room_id")) == "green_dragon_inn"
    assert int(snap_before["player"]["gold"]) == 1
    inv_before = inventory_ids(snap_before)

    # --- Turn 1: insufficient-gold purchase attempt -> rollback + retry ---
    llm = ScriptedAtomicLLM(
        referee=referee_auto("玩家尝试向在场的玛莎购买镀银匕首。"),
        gm_story=[
            gm_story(
                "成交！玛莎收下你仅有的1枚金币，把镀银匕首递到你手里。",
                [
                    {
                        "op": "purchase_item",
                        "actor_id": "player",
                        "params": {
                            "seller_id": "innkeeper_martha",
                            "buyer_id": "player",
                            "item_id": "silvered_dagger",
                            "item_name": "镀银匕首",
                            "quantity": 1,
                            "price_gold": 8,
                        },
                    }
                ],
            ),
            gm_story(
                "金币不足。你只有1枚金币，买不起要价8枚金币的镀银匕首，玛莎摇了摇头。",
                [],
            ),
        ],
    )
    frames, done = await run_turn(
        app, sid, llm, "我向玛莎购买摊上的镀银匕首。", seed=302
    )
    assert "error" not in {f.get("event") for f in frames}, frames
    gm_calls = llm.calls_for("gm_story")
    assert len(gm_calls) >= 2, (
        "Step5 must reject the illegal purchase and retry GM Story with rollback_errors"
    )
    assert "rollback_errors" in call_blob(gm_calls[1]), (
        "GM retry prompt must carry rollback_errors; got: "
        + call_blob(gm_calls[1])[-1000:]
    )
    assert int(done.get("rollback_retries") or 0) >= 1, done
    narration = str(done.get("narration") or "")
    assert "金币不足" in narration, narration
    assert "成交" not in narration, narration
    streamed = token_text(frames)
    assert "成交" not in streamed, streamed
    assert "金币不足" in streamed, streamed

    snap = await get_snapshot(app, sid)
    assert int(snap["player"]["gold"]) == 1, "failed purchase must not deduct or change gold"
    assert inventory_ids(snap) == inv_before, "failed purchase must not deliver an item"
    assert not snapshot_has_item(snap, "silvered_dagger", "镀银匕首", "银匕首")
    unpaid = (snap.get("flags") or {}).get("unpaid_declined_items")
    assert unpaid, "insufficient-gold purchase must record state.flags['unpaid_declined_items']"
    unpaid_blob = json_safe(unpaid)
    assert any(token in unpaid_blob for token in ("silvered_dagger", "镀银匕首", "银匕首", "匕首"))

    # No failed narration may survive in events, public history, memories or summary.
    events = await repo.get_events(sid, turn_seq=1, limit=1000)
    events_blob = json_safe(events)
    assert "成交" not in events_blob, "failed narration leaked into turn_events"
    assert "金币不足" in events_blob or any(
        "金币不足" in str(event.get("payload_json", event.get("payload", "")))
        for event in events
    )
    history = await repo.get_public_turn_history(sid, limit=20)
    assert "成交" not in json_safe(history), "failed narration leaked into public history"
    memories = await repo.list_memories(sid, limit=100)
    assert "成交" not in json_safe(memories), "failed narration leaked into session_memories"
    turn_archive = await repo.get_turn_by_ref(sid, 1)
    assert "成交" not in json_safe(turn_archive), "failed narration leaked into turn archive/summary"
    view = await app.state.pipeline.build_session_view(sid)
    assert "成交" not in json_safe(view), "failed narration leaked into public session view"

    # --- Turn 2: grant/ground-take of shop item without paying -> blocked ---
    inv_before2 = inventory_ids(snap)
    llm2 = ScriptedAtomicLLM(
        referee=referee_auto("玩家试图把摊上的银匕首直接收进背包。"),
        gm_story=[
            gm_story(
                "成交！你顺手把摊上的银匕首塞进了背包。",
                [
                    {
                        "op": "grant_item",
                        "actor_id": "player",
                        "params": {
                            "to_id": "player",
                            "item_id": "silvered_dagger",
                            "item_name": "镀银匕首",
                            "name": "镀银匕首",
                            "quantity": 1,
                        },
                    }
                ],
            ),
            gm_story(
                "摊上的银匕首是玛莎的货，你还没付钱，不能直接拿走。",
                [],
            ),
        ],
    )
    frames2, done2 = await run_turn(
        app, sid, llm2, "把摊上的银匕首收入背包。", seed=303
    )
    assert "error" not in {f.get("event") for f in frames2}, frames2
    gm_calls2 = llm2.calls_for("gm_story")
    assert len(gm_calls2) >= 2, "anti-freeload grant must be rejected and retried"
    retry_blob2 = call_blob(gm_calls2[1])
    assert "rollback_errors" in retry_blob2
    assert any(
        token in retry_blob2
        for token in ("unpaid_shop_item", "反白嫖", "silvered_dagger", "未付款", "商人的在售商品")
    ), retry_blob2[-1000:]
    assert int(done2.get("rollback_retries") or 0) >= 1, done2
    assert "成交" not in token_text(frames2)
    assert "成交" not in str(done2.get("narration") or "")
    assert "不能直接拿走" in str(done2.get("narration") or "")
    snap2 = await get_snapshot(app, sid)
    assert inventory_ids(snap2) == inv_before2, (
        f"anti-freeload failed: silver dagger was granted for free: {inventory_ids(snap2)}"
    )
    assert not snapshot_has_item(snap2, "silvered_dagger", "镀银匕首", "银匕首")
    assert int(snap2["player"]["gold"]) == 1

    # Direct check: no illegal op was persisted as applied.
    events2 = await repo.get_events(sid, turn_seq=2, limit=1000)
    applied_ops = [
        str((event.get("payload_json") or {}).get("op") or "")
        for event in events2
        if event.get("event_type") == "op_applied"
    ]
    assert "purchase_item" not in applied_ops and "grant_item" not in applied_ops, applied_ops


# ===========================================================================
# (b) Open-world movement: dynamic rooms, bidirectional links, barriers
# ===========================================================================
@pytest.mark.asyncio
async def test_open_world_movement_dynamic_rooms_and_locked_barriers(app):
    from app.harness.pipeline import TurnPipeline

    sid = await new_session(app, "coc_corbitt_house", sheet=coc_sheet(), seed=411)
    repo = app.state.repository

    async def do_move(to_room: str, seed: int, *, room_name: str | None = None):
        op = {
            "op": "move_entity",
            "actor_id": "player",
            "params": {
                "entity_id": "player",
                "to_room_id": to_room,
                "room_name": room_name or to_room,
                "description": f"{room_name or to_room}出现在波士顿的街角。",
            },
        }
        llm = ScriptedAtomicLLM(
            referee=referee_auto("玩家前往开放世界地点。"),
            gm_story=gm_story(f"你们穿过雨幕，来到了{room_name or to_room}。", [op]),
        )
        frames, done = await run_turn(
            app, sid, llm, f"我们前往{room_name or to_room}。", seed=seed
        )
        assert "error" not in {f.get("event") for f in frames}, frames
        assert not done.get("error"), done
        return frames, done, llm

    # Turn 1: knott_office -> dynamic open-world street
    await do_move("波士顿大街", 412, room_name="波士顿大街")
    snap1 = await get_snapshot(app, sid)
    assert snap1["current_room_id"] == "波士顿大街", snap1["current_room_id"]
    dynamic = snap1.get("dynamic_rooms") or {}
    assert "波士顿大街" in dynamic, f"dynamic room missing: {dynamic}"
    street = dynamic["波士顿大街"]
    assert any(
        str(exit_item.get("to_room_id")) == "knott_office"
        for exit_item in (street.get("exits") or [])
        if isinstance(exit_item, dict)
    ), street
    links = (snap1.get("flags") or {}).get("dynamic_room_links") or {}
    assert "波士顿大街" in json_safe(links.get("knott_office", [])), links

    # Turn 2: street -> dynamic gun shop (second dynamic room)
    await do_move("波士顿枪店", 413, room_name="波士顿枪店")
    snap2 = await get_snapshot(app, sid)
    assert snap2["current_room_id"] == "波士顿枪店"
    dynamic2 = snap2.get("dynamic_rooms") or {}
    assert {"波士顿大街", "波士顿枪店"} <= set(dynamic2), dynamic2.keys()
    gunshop = dynamic2["波士顿枪店"]
    assert any(
        str(exit_item.get("to_room_id")) == "波士顿大街"
        for exit_item in (gunshop.get("exits") or [])
        if isinstance(exit_item, dict)
    ), gunshop
    links2 = (snap2.get("flags") or {}).get("dynamic_room_links") or {}
    assert "波士顿枪店" in json_safe(links2.get("波士顿大街", [])), links2

    # Persistence/reload: a fresh TurnPipeline reads the dynamic rooms back.
    fresh_pipeline = TurnPipeline(repo, app.state.cache, app.state.settings)
    fresh_view = await fresh_pipeline.build_session_view(sid, use_cache=False)
    assert fresh_view["current_room"]["room_id"] == "波士顿枪店", fresh_view.get("current_room")
    fresh_snap = await repo.get_snapshot(sid)
    assert {"波士顿大街", "波士顿枪店"} <= set((fresh_snap or {}).get("dynamic_rooms") or {})
    assert "波士顿大街" in json_safe(
        ((fresh_snap or {}).get("flags") or {}).get("dynamic_room_links") or {}
    )

    # Turn 3: move back gunshop -> street (bidirectional traversal)
    await do_move("波士顿大街", 414)
    snap3 = await get_snapshot(app, sid)
    assert snap3["current_room_id"] == "波士顿大街"

    # Turn 4: direct move from dynamic street into locked module secret chamber
    # must be blocked by the verifier (no teleport into a hidden module room).
    blocked_op = {
        "op": "move_entity",
        "actor_id": "player",
        "params": {
            "entity_id": "player",
            "to_room_id": "corbitt_secret_chamber",
            "room_name": "地下室夹墙密室",
        },
    }
    llm_block = ScriptedAtomicLLM(
        referee=referee_auto("玩家试图直接闯入密室。"),
        gm_story=[
            gm_story("你一步跨进地下室夹墙密室，看见了祭坛。", [blocked_op]),
            gm_story("这里并没有通往夹墙密室的门，你被结实的墙壁挡住了。", []),
        ],
    )
    frames_b, done_b = await run_turn(
        app, sid, llm_block, "我直接闯进科比特地下室夹墙密室。", seed=415
    )
    assert "error" not in {f.get("event") for f in frames_b}, frames_b
    calls_b = llm_block.calls_for("gm_story")
    assert len(calls_b) >= 2, "unconnected move must be rejected + retried"
    blob_b = call_blob(calls_b[1])
    assert "rollback_errors" in blob_b
    assert any(
        token in blob_b
        for token in ("move_unconnected", "没有连通", "禁止瞬移", "exit_spec", "door_locked")
    ), blob_b[-1000:]
    assert int(done_b.get("rollback_retries") or 0) >= 1, done_b
    snap_b = await get_snapshot(app, sid)
    assert snap_b["current_room_id"] == "波士顿大街", "blocked move must roll back completely"
    assert "corbitt_secret_chamber" not in (snap_b.get("dynamic_rooms") or {})
    assert "corbitt_secret_chamber" not in json_safe(
        await repo.get_events(sid, limit=1000)
    )
    assert "一步跨进" not in json_safe(await repo.get_events(sid, limit=1000))
    assert "一步跨进" not in token_text(frames_b)

    # Turn 5: return to knott_office via the reverse dynamic link
    await do_move("knott_office", 416, room_name="史蒂芬·诺特办公室")
    assert (await get_snapshot(app, sid))["current_room_id"] == "knott_office"

    # Turn 6: walk through an existing unlocked exit into the house foyer
    await do_move("corbitt_foyer_living", 417, room_name="科比特宅一楼玄关")
    assert (await get_snapshot(app, sid))["current_room_id"] == "corbitt_foyer_living"

    # Turn 7: locked-door barrier (cellar door needs corbitt_iron_key/DC13) blocked
    locked_op = {
        "op": "move_entity",
        "actor_id": "player",
        "params": {
            "entity_id": "player",
            "to_room_id": "corbitt_cellar",
            "room_name": "科比特宅地下室",
        },
    }
    llm_locked = ScriptedAtomicLLM(
        referee=referee_auto("玩家试图穿过上锁的地下室门。"),
        gm_story=[
            gm_story("你推开楼梯下上锁的木门，径直走进地下室。", [locked_op]),
            gm_story("楼梯下的木门挂着沉重铁锁，没有钥匙打不开。", []),
        ],
    )
    frames_l, done_l = await run_turn(
        app, sid, llm_locked, "我推开楼梯下的地下室木门走进去。", seed=418
    )
    assert "error" not in {f.get("event") for f in frames_l}, frames_l
    calls_l = llm_locked.calls_for("gm_story")
    assert len(calls_l) >= 2
    blob_l = call_blob(calls_l[1])
    assert "rollback_errors" in blob_l
    assert any(token in blob_l for token in ("door_locked", "上锁", "钥匙", "corbitt_iron_key")), blob_l[-1000:]
    assert int(done_l.get("rollback_retries") or 0) >= 1
    snap_l = await get_snapshot(app, sid)
    assert snap_l["current_room_id"] == "corbitt_foyer_living"
    assert "推开楼梯下上锁的木门" not in token_text(frames_l)


# ===========================================================================
# (c) Open-world freeform item creativity (no value/purpose restrictions)
# ===========================================================================
@pytest.mark.asyncio
async def test_open_world_freeform_item_creativity(app):
    sid = await new_session(app, "coc_corbitt_house", sheet=coc_sheet(), seed=511)

    # Turn 1: GM grants a freeform item (a loose plank).
    llm1 = ScriptedAtomicLLM(
        referee=referee_auto("玩家拆下一块木板。"),
        gm_story=gm_story(
            "你从破旧长椅上拆下一块还带着铁钉的木板，塞进背包。",
            [
                {
                    "op": "grant_item",
                    "actor_id": "player",
                    "params": {
                        "to_id": "player",
                        "item_id": "plank",
                        "item_name": "拆下的木板",
                        "name": "拆下的木板",
                        "description": "一块从长椅上拆下来的厚木板。",
                        "item_type": "misc",
                        "quantity": 1,
                    },
                }
            ],
        ),
    )
    frames1, done1 = await run_turn(app, sid, llm1, "我拆下长椅上的木板收好。", seed=512)
    assert "error" not in {f.get("event") for f in frames1}, frames1
    snap1 = await get_snapshot(app, sid)
    assert snapshot_has_item(snap1, "plank", "拆下的木板"), inventory_ids(snap1)
    assert int(done1.get("rollback_retries") or 0) == 0

    # Turn 2: Art/Craft check succeeds -> consume the plank, grant forged painting.
    art_seed = 513
    assert roll_d100_coc(99, seed=art_seed)["success"] is True
    llm2 = ScriptedAtomicLLM(
        referee=referee_check("艺术/手艺", reason="玩家要用木板仿造一幅名画。"),
        gm_story=gm_story(
            "你借着手电的光，把木板打磨、上色，做成了一幅足以乱真的仿制名画。",
            [
                {
                    "op": "grant_item",
                    "actor_id": "player",
                    "params": {
                        "to_id": "player",
                        "item_id": "forged_painting",
                        "item_name": "仿制的名画",
                        "name": "仿制的名画",
                        "description": "用旧木板仿造的油画，乍看颇有神韵。",
                        "item_type": "valuable",
                        "consume_item_id": "plank",
                        "quantity": 1,
                    },
                }
            ],
        ),
    )
    frames2, done2 = await run_turn(
        app, sid, llm2, "我用木板精心仿造一幅名画。", seed=art_seed
    )
    assert "error" not in {f.get("event") for f in frames2}, frames2
    rolls2 = done2.get("dice_rolls") or []
    assert rolls2, f"Art check must produce a deterministic roll: {done2}"
    assert any(int(r.get("target") or 0) == 99 for r in rolls2), rolls2
    assert any(bool(r.get("success")) for r in rolls2), rolls2
    snap2 = await get_snapshot(app, sid)
    assert snapshot_has_item(snap2, "forged_painting", "仿制的名画"), inventory_ids(snap2)
    assert not snapshot_has_item(snap2, "plank", "拆下的木板"), (
        f"consume_item_id must remove the plank: {inventory_ids(snap2)}"
    )

    # Turn 3: Fast Talk check succeeds -> +20 gold and painting leaves inventory.
    gold_before = int(snap2["player"]["gold"])
    talk_seed = 514
    assert roll_d100_coc(99, seed=talk_seed)["success"] is True
    llm3 = ScriptedAtomicLLM(
        referee=referee_check("话术", reason="玩家向收藏家兜售仿制的名画。"),
        gm_story=gm_story(
            "你一番天花乱坠的推销让收藏家动了心，他付给你20枚金币，把画带走了。",
            [
                {
                    "op": "modify_stat",
                    "actor_id": "player",
                    "target_id": "player",
                    "params": {"stat": "gold", "delta": 20},
                },
                {
                    "op": "transfer_item",
                    "actor_id": "player",
                    "target_id": "ground",
                    "params": {
                        "from_id": "player",
                        "to_id": "ground",
                        "item_id": "forged_painting",
                        "item_name": "仿制的名画",
                        "quantity": 1,
                    },
                },
            ],
        ),
    )
    frames3, done3 = await run_turn(
        app, sid, llm3, "我用花言巧语把仿制名画卖给收藏家。", seed=talk_seed
    )
    assert "error" not in {f.get("event") for f in frames3}, frames3
    rolls3 = done3.get("dice_rolls") or []
    assert rolls3 and any(int(r.get("target") or 0) == 99 for r in rolls3), rolls3
    assert any(bool(r.get("success")) for r in rolls3), rolls3
    snap3 = await get_snapshot(app, sid)
    assert int(snap3["player"]["gold"]) == gold_before + 20, (
        snap3["player"]["gold"],
        gold_before,
    )
    assert not snapshot_has_item(snap3, "forged_painting", "仿制的名画"), (
        f"transferred painting must be removed from inventory: {inventory_ids(snap3)}"
    )
    assert not snapshot_has_item(snap3, "plank", "拆下的木板")
    # No value/purpose rejection: both freeform creation & sale rolled back zero times.
    assert int(done1.get("rollback_retries") or 0) == 0
    assert int(done2.get("rollback_retries") or 0) == 0
    assert int(done3.get("rollback_retries") or 0) == 0


# ===========================================================================
# (d) Dynamic NPC persistence & anti-resurrection
# ===========================================================================
@pytest.mark.asyncio
async def test_dynamic_npc_persistence_and_anti_resurrection(app, client):
    from app.rules.models import SessionState
    from app.verifier.validator import dry_run

    repo = app.state.repository
    sid = await new_session(app, "coc_corbitt_house", sheet=coc_sheet(), seed=611)

    # Turn 1: enter the dynamic open-world gun shop.
    llm1 = ScriptedAtomicLLM(
        referee=referee_auto("玩家前往波士顿枪店。"),
        gm_story=gm_story(
            "你推开波士顿枪店的木门，柜台后挂满长枪。",
            [
                {
                    "op": "move_entity",
                    "actor_id": "player",
                    "params": {
                        "entity_id": "player",
                        "to_room_id": "波士顿枪店",
                        "room_name": "波士顿枪店",
                        "description": "狭窄昏暗的枪店，墙上挂满长枪。",
                    },
                }
            ],
        ),
    )
    frames1, done1 = await run_turn(app, sid, llm1, "我走进波士顿枪店。", seed=612)
    assert "error" not in {f.get("event") for f in frames1}, frames1
    assert (await get_snapshot(app, sid))["current_room_id"] == "波士顿枪店"

    # Turn 2: GM register_npc creates dynamic shopkeeper henry.
    henry_op = {
        "op": "register_npc",
        "actor_id": "player",
        "params": {
            "npc_id": "henry",
            "name": "枪店老板老亨利",
            "role": "波士顿枪店老板",
            "description": "隔着柜台擦枪的老店主，左眉有一道旧疤。",
            "room_id": "波士顿枪店",
            "status": "alive",
            "attitude": "friendly",
            "trust": 60,
            "hp": 12,
            "max_hp": 12,
            "ac": 12,
            "is_shopkeeper": True,
            "skills": {"话术": 60, "侦查": 50},
            "shop_items": [
                {
                    "item_id": "silvered_dagger",
                    "name": "镀银匕首",
                    "description": "锋利的镀银短刃。",
                    "price_gold": 5,
                    "quantity": 1,
                    "item_type": "weapon",
                },
                {
                    "item_id": "revolver",
                    "name": "左轮手枪",
                    "price_gold": 20,
                    "quantity": 1,
                    "item_type": "weapon",
                },
            ],
        },
    }
    llm2 = ScriptedAtomicLLM(
        referee=referee_auto("玩家结识枪店老板。"),
        gm_story=gm_story(
            "柜台后那位左眉带疤的老店主抬头招呼你：“叫我老亨利就行。”",
            [henry_op],
        ),
    )
    frames2, done2 = await run_turn(
        app, sid, llm2, "我向柜台后的枪店老板老亨利打招呼。", seed=613
    )
    assert "error" not in {f.get("event") for f in frames2}, frames2
    assert int(done2.get("rollback_retries") or 0) == 0, done2

    snap = await get_snapshot(app, sid)
    npcs = npc_map(snap)
    assert "henry" in npcs, f"dynamic NPC not in state.npcs: {list(npcs)}"
    henry = npcs["henry"]
    assert henry.get("name") == "枪店老板老亨利"
    assert henry.get("room_id") == "波士顿枪店"
    assert henry.get("status") == "alive"
    assert bool(henry.get("is_dynamic")) is True
    assert any(
        str(item.get("item_id")) == "silvered_dagger"
        for item in (henry.get("shop_items") or [])
        if isinstance(item, dict)
    ), henry.get("shop_items")

    rows = await repo.list_session_npcs(sid)
    row = next((r for r in rows if r.get("npc_id") == "henry"), None)
    assert row is not None, f"dynamic NPC row missing from session_npcs: {rows}"
    assert row["name"] == "枪店老板老亨利"
    assert row["room_id"] == "波士顿枪店"
    assert row["status"] == "alive"
    assert bool(row["is_dynamic"]) is True
    row_state = row.get("state_json") or row.get("state") or {}
    assert any(
        str(item.get("item_id")) == "silvered_dagger"
        for item in (row_state.get("shop_items") or [])
        if isinstance(item, dict)
    ), row_state

    # Persistence across reload / fresh pipeline + state model.
    reloaded_state = SessionState.model_validate(await repo.get_snapshot(sid))
    assert "henry" in reloaded_state.npcs
    assert reloaded_state.npcs["henry"].is_dynamic is True
    assert reloaded_state.npcs["henry"].status == "alive"
    from app.harness.pipeline import TurnPipeline

    fresh_pipeline = TurnPipeline(repo, app.state.cache, app.state.settings)
    fresh_view = await fresh_pipeline.build_session_view(sid, use_cache=False)
    assert fresh_view["current_room"]["room_id"] == "波士顿枪店"
    fresh_npcs = npc_map({"npcs": fresh_view.get("npcs") or []})
    assert "henry" in fresh_npcs, f"dynamic NPC missing in reloaded public view: {fresh_view.get('npcs')}"
    assert fresh_npcs["henry"].get("is_dynamic") is True

    # Public /npcs endpoint shows the dynamic row with sanitized fields.
    api_alive = await client.get(f"/api/v1/sessions/{sid}/npcs")
    assert api_alive.status_code == 200, api_alive.text
    api_alive_npcs = npc_map({"npcs": api_alive.json().get("npcs") or []})
    assert "henry" in api_alive_npcs, api_alive.json()
    assert api_alive_npcs["henry"]["status"] == "alive"
    assert api_alive_npcs["henry"]["is_dynamic"] is True
    assert_no_forbidden_keys(api_alive.json(), "GET /npcs alive")

    # Turn 3: GM marks Henry dead.
    kill_op = {
        "op": "update_entity_status",
        "actor_id": "player",
        "target_id": "henry",
        "params": {"entity_id": "henry", "status": "dead"},
    }
    llm3 = ScriptedAtomicLLM(
        referee=referee_auto("枪战结束，老亨利倒下。"),
        gm_story=gm_story("枪声过后，老亨利倒在柜台后，已经断了气。", [kill_op]),
    )
    frames3, done3 = await run_turn(
        app, sid, llm3, "我向老亨利开枪还击！", seed=614
    )
    assert "error" not in {f.get("event") for f in frames3}, frames3
    snap_dead = await get_snapshot(app, sid)
    henry_dead = npc_map(snap_dead)["henry"]
    assert henry_dead.get("status") == "dead", henry_dead
    rows_dead = await repo.list_session_npcs(sid)
    row_dead = next((r for r in rows_dead if r.get("npc_id") == "henry"), None)
    assert row_dead is not None and row_dead["status"] == "dead", row_dead

    # API /npcs must show the exact dead status.
    api_dead = await client.get(f"/api/v1/sessions/{sid}/npcs")
    assert api_dead.status_code == 200, api_dead.text
    api_dead_npcs = npc_map({"npcs": api_dead.json().get("npcs") or []})
    assert api_dead_npcs["henry"]["status"] == "dead", api_dead.json()
    assert api_dead_npcs["henry"]["is_dynamic"] is True
    assert_no_forbidden_keys(api_dead.json(), "GET /npcs dead")

    # Turn 4: purchase from dead Henry must be rejected + rolled back.
    gold_before = int(snap_dead["player"]["gold"])
    inv_before = inventory_ids(snap_dead)
    dead_buy = {
        "op": "purchase_item",
        "actor_id": "player",
        "params": {
            "seller_id": "henry",
            "buyer_id": "player",
            "item_id": "silvered_dagger",
            "quantity": 1,
            "price_gold": 5,
        },
    }
    llm4 = ScriptedAtomicLLM(
        referee=referee_auto("玩家向老亨利的摊位购买匕首。"),
        gm_story=[
            gm_story("成交！死去的老亨利从柜台下递给你一把镀银匕首。", [dead_buy]),
            gm_story("柜台后只有老亨利冰冷的尸体，没人能和你交易。", []),
        ],
    )
    frames4, done4 = await run_turn(
        app, sid, llm4, "我向柜台后的老亨利买一把镀银匕首。", seed=615
    )
    assert "error" not in {f.get("event") for f in frames4}, frames4
    calls4 = llm4.calls_for("gm_story")
    assert len(calls4) >= 2, "dead seller purchase must be rejected and retried"
    blob4 = call_blob(calls4[1])
    assert "rollback_errors" in blob4
    assert any(token in blob4 for token in ("seller_not_alive", "无法交易", "dead", "已死")), blob4[-1000:]
    assert int(done4.get("rollback_retries") or 0) >= 1
    assert "成交" not in token_text(frames4)
    snap4 = await get_snapshot(app, sid)
    assert npc_map(snap4)["henry"]["status"] == "dead"
    assert int(snap4["player"]["gold"]) == gold_before
    assert inventory_ids(snap4) == inv_before
    assert not snapshot_has_item(snap4, "silvered_dagger", "镀银匕首")

    # Turn 5: resurrection / interaction / movement / item / attack on dead NPC
    # are all blocked in one hostile proposal.
    dead_ops = [
        {
            "op": "register_npc",
            "actor_id": "player",
            "params": {
                "npc_id": "henry",
                "name": "枪店老板老亨利",
                "room_id": "波士顿枪店",
                "status": "alive",
                "shop_items": [{"item_id": "silvered_dagger", "name": "镀银匕首", "price_gold": 5}],
            },
        },
        {
            "op": "adjust_npc_relation",
            "actor_id": "player",
            "target_id": "henry",
            "params": {"npc_id": "henry", "trust_delta": 10},
        },
        {
            "op": "transfer_item",
            "actor_id": "player",
            "params": {
                "from_id": "henry",
                "to_id": "player",
                "item_id": "silvered_dagger",
                "quantity": 1,
            },
        },
        {
            "op": "move_entity",
            "actor_id": "player",
            "params": {"entity_id": "henry", "to_room_id": "knott_office"},
        },
        {
            "op": "roll_check",
            "actor_id": "player",
            "target_id": "henry",
            "params": {"skill_or_ability": "格斗", "kind": "attack"},
        },
    ]
    llm5 = ScriptedAtomicLLM(
        referee=referee_auto("玩家试图让老亨利重新站起来。"),
        gm_story=[
            gm_story(
                "老亨利重新睁开眼，站回柜台后，把匕首递到你手里。",
                dead_ops,
            ),
            gm_story("老亨利已经死了，尸体冰冷，再也不会回应你。", []),
        ],
    )
    frames5, done5 = await run_turn(
        app, sid, llm5, "我请老亨利重新站起来继续开店。", seed=616
    )
    assert "error" not in {f.get("event") for f in frames5}, frames5
    calls5 = llm5.calls_for("gm_story")
    assert len(calls5) >= 2, "dead-NPC resurrection proposal must be rejected and retried"
    blob5 = call_blob(calls5[1])
    assert "rollback_errors" in blob5
    assert "dead_npc_resurrection" in blob5 or "禁止" in blob5
    assert int(done5.get("rollback_retries") or 0) >= 1
    assert "重新睁开眼" not in token_text(frames5)
    snap5 = await get_snapshot(app, sid)
    assert npc_map(snap5)["henry"]["status"] == "dead", "dead dynamic NPC resurrected!"
    assert npc_map(snap5)["henry"].get("room_id") == "波士顿枪店"
    rows5 = await repo.list_session_npcs(sid)
    row5 = next((r for r in rows5 if r.get("npc_id") == "henry"), None)
    assert row5 is not None and row5["status"] == "dead"
    assert int(snap5["player"]["gold"]) == gold_before
    assert not snapshot_has_item(snap5, "silvered_dagger", "镀银匕首")

    # Direct validator check on the dead-NPC state.
    module_d = get_builtin_module("coc_corbitt_house").model_dump(mode="json")
    dead_state = SessionState.model_validate(await repo.get_snapshot(sid))
    report = dry_run(dead_state, dead_ops, module_d)
    assert report.ok is False, report
    codes = {str(error.get("code")) for error in report.errors}
    assert "dead_npc_resurrection" in codes, codes
    assert "seller_not_alive" not in codes  # no purchase in this batch
    assert "target_not_alive" in codes, codes
    assert "actor_not_alive" in codes, codes

    # API still exposes dead status after the blocked attempts.
    api_final = await client.get(f"/api/v1/sessions/{sid}/npcs")
    assert api_final.status_code == 200, api_final.text
    assert npc_map({"npcs": api_final.json().get("npcs") or []})["henry"]["status"] == "dead"
    assert_no_forbidden_keys(api_final.json(), "GET /npcs final")


# ===========================================================================
# (e1) Natural-language memory, hidden embeddings, and Step1 context
# ===========================================================================
@pytest.mark.asyncio
async def test_natural_language_memory_embedding_recall_and_step1_context(
    app, client, monkeypatch
):
    from app.config import clear_settings_cache
    from app.llm.client import LLMClient, embed_text

    repo = app.state.repository
    sheet = coc_sheet(
        gold=37,
        inventory=[
            {"item_id": "notebook", "name": "调查笔记", "quantity": 1, "item_type": "misc"},
            {"item_id": "old_camera", "name": "旧相机", "quantity": 1, "item_type": "gear"},
        ],
    )
    sid = await new_session(app, "coc_corbitt_house", sheet=sheet, seed=711)
    snap0 = await get_snapshot(app, sid)
    assert int(snap0["player"]["gold"]) == 37
    assert snapshot_has_item(snap0, "notebook", "调查笔记", "old_camera", "旧相机")

    # Turn 1: GM memory_note is persisted as a session memory row.
    llm1 = ScriptedAtomicLLM(
        referee=referee_auto("玩家观察办公室并记录发现。"),
        gm_story=gm_story(
            "你记下：密道入口在东墙书架后，诺特的眼神有些闪躲。",
            [],
            memory_note="密道入口在东墙书架后。",
        ),
    )
    frames1, done1 = await run_turn(app, sid, llm1, "我记下办公室里的发现。", seed=712)
    assert "error" not in {f.get("event") for f in frames1}, frames1
    assert int(done1.get("rollback_retries") or 0) == 0

    # Turn 2: GM add_memory op also persists into session_memories.
    mem_op = {
        "op": "add_memory",
        "actor_id": "player",
        "params": {
            "content": "码头仓库里藏着一本走私账本，联络暗号是赤鸦。",
            "tags": ["码头", "账本", "赤鸦"],
        },
    }
    llm2 = ScriptedAtomicLLM(
        referee=referee_auto("玩家整理线索记忆。"),
        gm_story=gm_story(
            "你把关于码头仓库与暗号赤鸦的线索牢牢记在心里。",
            [mem_op],
        ),
    )
    frames2, done2 = await run_turn(app, sid, llm2, "我把码头账本的线索记在心里。", seed=713)
    assert "error" not in {f.get("event") for f in frames2}, frames2

    rows = await repo.list_memories(sid, limit=100)
    assert rows, "memory_note / add_memory must create session_memories rows"
    rows_blob = json_safe(rows)
    assert "东墙书架" in rows_blob, rows
    assert "码头仓库" in rows_blob or "赤鸦" in rows_blob, rows
    for row in rows:
        assert row.get("session_id") == sid
        assert isinstance(row.get("tags"), list)

    # Embedding cosine recall (explicit vectors) + keyword recall.
    await repo.add_memory_entry(
        sid,
        3,
        "余弦记忆甲：银色怀表藏在钟楼顶层。",
        tags=["余弦甲"],
        embedding=[1.0, 0.0],
    )
    await repo.add_memory_entry(
        sid,
        4,
        "余弦记忆乙：海港灯塔在浓雾中闪烁。",
        tags=["余弦乙"],
        embedding=[0.0, 1.0],
    )
    cosine_hits = await repo.search_memories(
        sid, "", query_embedding=[0.99, 0.1], limit=6
    )
    assert cosine_hits, "embedding-only search returned no hits"
    assert "银色怀表" in cosine_hits[0]["content"], cosine_hits[:3]
    assert float(cosine_hits[0].get("embedding_similarity") or 0) > 0.9
    keyword_hits = await repo.search_memories(sid, "灯塔", limit=6)
    assert keyword_hits and any("海港灯塔" in hit["content"] for hit in keyword_hits[:3]), keyword_hits
    other_hits = await repo.search_memories(sid, "ZZZ_完全不存在的查询_999", limit=6)
    assert isinstance(other_hits, list) and not other_hits
    empty_query_hits = await repo.search_memories(sid, "", limit=6)
    assert isinstance(empty_query_hits, list) and empty_query_hits

    # Optional embedding helper returns None gracefully when unconfigured.
    for key in ("EMBEDDING_MODEL", "OPENAI_EMBEDDING_MODEL", "LLM_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("MOCK_LLM", "true")
    clear_settings_cache()
    unconfigured_client = LLMClient(api_key=None)
    try:
        assert await embed_text("测试文本") is None
        assert await unconfigured_client.embed_text("测试文本") is None
    finally:
        await unconfigured_client.close()
        clear_settings_cache()

    # API /memories exposes sanitized memories (no raw embeddings) with clamped limit.
    api_mem = await client.get(f"/api/v1/sessions/{sid}/memories", params={"limit": 100})
    assert api_mem.status_code == 200, api_mem.text
    body = api_mem.json()
    assert body.get("session_id") == sid
    memories = body.get("memories") or []
    assert memories
    assert any("银色怀表" in str(m.get("content")) for m in memories)
    for memory in memories:
        assert "embedding" not in memory
        assert "embedding_json" not in memory
        assert {"id", "turn_seq", "content", "tags", "created_at"} <= set(memory)
    assert_no_forbidden_keys(body, "GET /memories")
    limited = await client.get(f"/api/v1/sessions/{sid}/memories", params={"limit": 1})
    assert limited.status_code == 200, limited.text
    assert len(limited.json().get("memories") or []) <= 1
    clamped = await client.get(f"/api/v1/sessions/{sid}/memories", params={"limit": -9})
    assert clamped.status_code == 200, clamped.text
    assert len(clamped.json().get("memories") or []) >= 1
    missing = await client.get("/api/v1/sessions/session-does-not-exist/memories")
    assert missing.status_code == 404, missing.text

    # Step1 Referee context: recalled memories + exact gold + full inventory + all NPCs.
    snap_pre = await get_snapshot(app, sid)
    gold_expected = int(snap_pre["player"]["gold"])
    inv_expected = inventory_ids(snap_pre)
    npc_names = [str(npc.get("name")) for npc in npc_map(snap_pre).values() if npc.get("name")]
    npc_ids = list(npc_map(snap_pre).keys())
    assert len(npc_names) >= 5

    llm3 = ScriptedAtomicLLM(
        referee=referee_auto("玩家回忆密道与赤鸦线索。"),
        gm_story=gm_story("你回想起东墙书架后的密道，以及码头仓库的赤鸦暗号。", []),
    )
    frames3, done3 = await run_turn(
        app, sid, llm3, "我回想东墙书架后的密道和赤鸦暗号。", seed=714
    )
    assert "error" not in {f.get("event") for f in frames3}, frames3
    ref_calls = llm3.calls_for("referee")
    assert ref_calls, "Referee must be called for this non-OOC turn"
    ref_blob = call_blob(ref_calls[-1])
    assert "memory_entries" in ref_blob or "RECALLED MEMORIES" in ref_calls[-1]["user_prompt"]
    assert "东墙书架" in ref_blob or "赤鸦" in ref_blob, (
        "Step1 Referee context must include recalled memory entries"
    )
    assert f'"gold": {gold_expected}' in ref_blob or f"'gold': {gold_expected}" in ref_blob, (
        ref_blob[:2000]
    )
    for item_token in inv_expected:
        assert item_token in ref_blob, f"Step1 context missing inventory item {item_token!r}"
    for token in npc_names + npc_ids:
        assert token in ref_blob, f"Step1 context missing NPC {token!r}"


# ===========================================================================
# (e2) Cold history [ref:turn_N] archive / pointers / search / API
# ===========================================================================
@pytest.mark.asyncio
async def test_cold_history_ref_archive_pointer_search_step1_step4_and_api(app, client):
    repo = app.state.repository
    sid = await new_session(app, "coc_corbitt_house", sheet=coc_sheet(gold=25), seed=721)
    blueprint = get_builtin_module("coc_corbitt_house").model_dump(mode="json")
    secret_keywords: set[str] = set()
    for clue in blueprint.get("clues") or []:
        secret_keywords.update(str(k) for k in (clue.get("secret_keywords") or []) if k)
    for npc in blueprint.get("npcs") or []:
        secret_keywords.update(str(k) for k in (npc.get("secret_keywords") or []) if k)
    companion = blueprint.get("companion_template") or {}
    secret_keywords.update(str(k) for k in (companion.get("secret_keywords") or []) if k)

    marker = "赤鸦密令编号 XJ-8841"
    turn_texts = [
        "我仔细搜查诺特办公桌的抽屉。",
        "我翻看桌上的旧报纸。",
        "我把找到的线索记在笔记本上。",
        "我望向窗外的雨幕。",
        "我检查门口潮湿的地毯。",
        "我安静等待片刻，听着雨声。",
        "我回想今天见过的人。",
        "我收好笔记，准备继续调查。",
    ]
    for idx, text in enumerate(turn_texts, start=1):
        if idx == 1:
            narration = (
                f"你在诺特的抽屉里发现一张泛黄便条：{marker}，东墙书架后有一道暗门。"
            )
        else:
            narration = f"第{idx}回合，雨声仍在敲打窗棂，你保持着警觉。"
        llm = ScriptedAtomicLLM(
            referee=referee_auto(),
            gm_story=gm_story(narration, []),
        )
        frames, _done = await run_turn(app, sid, llm, text, seed=730 + idx)
        assert "error" not in {f.get("event") for f in frames}, frames
    snap_after_8 = await get_snapshot(app, sid)
    assert int(snap_after_8.get("turn_number") or 0) == 8, snap_after_8.get("turn_number")

    # Exact verbatim archive via get_turn_by_ref, supporting all ref shapes.
    turn1 = await repo.get_turn_by_ref(sid, 1)
    assert isinstance(turn1, dict), turn1
    assert int(turn1["turn_seq"]) == 1
    assert turn1["ref"] == "turn_1"
    assert marker in str(turn1["narration"])
    assert "东墙书架后有一道暗门" in str(turn1["narration"])
    assert turn1["player_input"] == turn_texts[0]
    assert turn1["events"], "get_turn_by_ref must return public turn events"
    assert_no_forbidden_keys(turn1, "get_turn_by_ref")
    for event in turn1["events"]:
        assert str(event.get("visibility") or "public") == "public"
        etype = str(event.get("event_type") or "").lower()
        assert "private" not in etype and "gm_only" not in etype
    for ref_value in ("1", "turn_1", "[ref:turn_1]"):
        same = await repo.get_turn_by_ref(sid, ref_value)
        assert isinstance(same, dict) and int(same["turn_seq"]) == 1, (ref_value, same)
        assert marker in str(same["narration"])
    assert await repo.get_turn_by_ref(sid, 999) is None

    # Compact cold-history pointers include early turn_1 and exclude recent 6.
    pointers = await repo.list_cold_history_pointers(sid, exclude_recent=6)
    assert pointers, "cold history pointers empty"
    refs = [str(p.get("ref")) for p in pointers]
    assert "turn_1" in refs, pointers
    pointer1 = next(p for p in pointers if p.get("ref") == "turn_1")
    pointer_text = str(pointer1.get("pointer") or "")
    assert pointer_text.startswith("[ref:turn_1 |") or pointer_text.startswith("[ref:turn_1]"), pointer_text
    assert any(token in pointer_text for token in ("赤鸦密令", "XJ-8841", "东墙书架", "暗门")), pointer_text
    assert all(int(p.get("turn_seq") or 0) <= 2 for p in pointers), [p.get("turn_seq") for p in pointers]
    assert all(int(p.get("turn_seq") or 0) not in {3, 4, 5, 6, 7, 8} for p in pointers)

    # Search returns verbatim excerpt + [ref:turn_N] marker.
    hits = await repo.search_cold_history(sid, "赤鸦密令", limit=5)
    assert hits, "search_cold_history returned no hits for the unique early fact"
    hit1 = next((h for h in hits if int(h.get("turn_seq") or 0) == 1), None)
    assert hit1 is not None, hits
    hit_blob = json_safe(hit1)
    assert "[ref:turn_1]" in str(hit1.get("snippet") or "")
    assert marker in hit_blob and "东墙书架后有一道暗门" in hit_blob, hit1
    assert_no_forbidden_keys(hits, "search_cold_history")
    empty_hits = await repo.search_cold_history(sid, "完全不存在ZZZ999", limit=5)
    assert isinstance(empty_hits, list) and not empty_hits

    # Turn 9: player references [ref:turn_1]; Step1 + Step4 context must carry
    # the retrieved cold_history_excerpts verbatim.
    llm9 = ScriptedAtomicLLM(
        referee=referee_auto("玩家引用第一回合的记录。"),
        gm_story=gm_story(
            f"你翻开笔记，对照第1回合记下的{marker}，决定循线追查。", []
        ),
    )
    frames9, done9 = await run_turn(
        app,
        sid,
        llm9,
        "我翻开笔记，对照 [ref:turn_1] 的赤鸦密令 XJ-8841 继续调查。",
        seed=739,
    )
    assert "error" not in {f.get("event") for f in frames9}, frames9
    ref_calls9 = llm9.calls_for("referee")
    assert ref_calls9, "Referee must be called"
    ref_blob9 = call_blob(ref_calls9[-1])
    assert "[ref:turn_1]" in ref_blob9, ref_blob9[:3000]
    assert "XJ-8841" in ref_blob9, "Step1 cold history excerpt lost unique fact"
    assert "cold_history_excerpts" in ref_blob9 or "RETRIEVED COLD HISTORY" in ref_blob9
    gm_calls9 = llm9.calls_for("gm_story")
    assert gm_calls9, "GM Story must be called"
    gm_blob9 = call_blob(gm_calls9[0])
    assert "[ref:turn_1]" in gm_blob9, gm_blob9[:3000]
    assert "XJ-8841" in gm_blob9 and "东墙书架后有一道暗门" in gm_blob9, gm_blob9[:3000]

    # Standalone public API history lookup (all path forms) + no secret leaks.
    for path in (
        f"/api/v1/sessions/{sid}/history/1",
        f"/api/v1/sessions/{sid}/history/turn_1",
        f"/api/v1/sessions/{sid}/history/%5Bref%3Aturn_1%5D",
    ):
        response = await client.get(path)
        assert response.status_code == 200, (path, response.text)
        data = response.json()
        assert data.get("session_id") == sid
        assert int(data.get("turn_seq")) == 1
        assert data.get("ref") == "turn_1"
        assert marker in str(data.get("narration") or "")
        assert turn_texts[0] in str(data.get("player_input") or "")
        assert "XJ-8841" in str(data.get("excerpt") or "")
        assert data.get("events"), data
        assert "snapshot" not in data
        assert_no_forbidden_keys(data, f"GET {path}")
        blob = json_safe(data)
        for polluted in (
            "gm_truth",
            "private_monologue",
            "private_ho",
            "secret_keywords",
            "blueprint",
            "companion_monologues",
        ):
            assert polluted not in blob, (path, polluted)
        for secret in secret_keywords:
            assert secret not in blob, f"{path} leaked secret keyword {secret!r}"
        for event in data.get("events") or []:
            assert str(event.get("visibility") or "public") == "public"
            etype = str(event.get("event_type") or "").lower()
            assert "private" not in etype and "gm_only" not in etype, event

    missing_turn = await client.get(f"/api/v1/sessions/{sid}/history/999")
    assert missing_turn.status_code == 404, missing_turn.text
    missing_session = await client.get("/api/v1/sessions/no-such-session/history/1")
    assert missing_session.status_code == 404, missing_session.text


# ===========================================================================
# (f) OOC query fix: no time/clock/stall/fail-forward advancement
# ===========================================================================
@pytest.mark.asyncio
async def test_ooc_queries_do_not_advance_clocks_stalls_or_time(app):
    from app.rules.models import SessionState

    sid = await new_session(
        app,
        "coc_corbitt_house",
        sheet=coc_sheet(
            gold=37,
            inventory=[
                {"item_id": "notebook", "name": "调查笔记", "quantity": 1, "item_type": "misc"},
                {"item_id": "old_camera", "name": "旧相机", "quantity": 1, "item_type": "gear"},
            ],
        ),
        seed=741,
    )
    repo = app.state.repository

    # Activate a crisis clock and seed stall state before OOC queries.
    snap = await get_snapshot(app, sid)
    clocks = snap.get("clocks")
    assert clocks, "expected module crisis clocks"
    if isinstance(clocks, dict):
        first_id = next(iter(clocks))
        clocks[first_id]["ticks"] = 3
    else:
        first_id = str(clocks[0].get("clock_id"))
        clocks[0]["ticks"] = 3
    snap.setdefault("flags", {})
    snap["in_game_minutes"] = 1410
    snap["flags"]["_clock_minute_marker"] = 1410
    snap["flags"]["_stall_count"] = 2
    snap["flags"]["_last_clue_turn"] = 0
    await save_snapshot(app, sid, snap)
    before = await get_snapshot(app, sid)
    ticks_before = clock_ticks(before)
    minutes_before = int(before["in_game_minutes"])
    marker_before = int((before.get("flags") or {}).get("_clock_minute_marker") or 0)
    stall_before = int((before.get("flags") or {}).get("_stall_count") or 0)
    last_clue_before = int((before.get("flags") or {}).get("_last_clue_turn") or 0)
    assert ticks_before[first_id] == 3

    location_name = "史蒂芬·诺特办公室"
    inv_names = [
        str(item.get("name") or item.get("item_id"))
        for item in (before["player"].get("inventory") or [])
        if isinstance(item, dict)
    ]
    assert "调查笔记" in inv_names and "旧相机" in inv_names
    gold_value = int(before["player"]["gold"])
    assert gold_value == 37

    ooc_queries = [
        ("GM，我们现在在哪？", f"你们现在位于{location_name}。", location_name),
        ("看看背包", f"你的背包里有：{'、'.join(inv_names)}。", inv_names[0]),
        ("我的金币", f"你现在有 {gold_value} 枚金币。", str(gold_value)),
    ]
    for idx, (query, narration, prompt_needle) in enumerate(ooc_queries, start=1):
        assert is_ooc_query(query) is True, query
        llm = ScriptedAtomicLLM(
            referee=referee_auto(),
            gm_story=gm_story(narration, [], is_ooc=True),
        )
        frames, done = await run_turn(app, sid, llm, query, seed=750 + idx)
        assert "error" not in {f.get("event") for f in frames}, frames
        assert done.get("ruling_tier") == "auto_succeed", done
        assert done.get("is_ooc") is True, f"done payload must flag is_ooc: {done}"
        assert int(done.get("rollback_retries") or 0) == 0, done
        assert narration in str(done.get("narration") or ""), done.get("narration")
        assert narration in token_text(frames)
        gm_calls = llm.calls_for("gm_story")
        assert gm_calls, "Step4 GM Story must still answer the OOC query"
        gm_blob = call_blob(gm_calls[0])
        assert "knott_office" in gm_blob or location_name in gm_blob, gm_blob[:2000]
        assert prompt_needle in gm_blob, f"GM context missing {prompt_needle!r}"
        # Referee OOC shortcut: no LLM referee call is needed.
        assert not llm.calls_for("referee"), "OOC query should short-circuit Referee LLM"

        current = await get_snapshot(app, sid)
        assert clock_ticks(current) == ticks_before, "OOC turn advanced a crisis clock!"
        assert int(current["in_game_minutes"]) == minutes_before, "OOC turn charged game time!"
        flags = current.get("flags") or {}
        assert int(flags.get("_stall_count") or 0) == stall_before, flags
        assert int(flags.get("_last_clue_turn") or 0) == last_clue_before, flags
        assert int(flags.get("_clock_minute_marker") or 0) == marker_before, flags

    after = await get_snapshot(app, sid)
    assert int(after.get("turn_number") or 0) == 3
    assert clock_ticks(after) == ticks_before
    assert int(after["in_game_minutes"]) == minutes_before
    assert int((after.get("flags") or {}).get("_stall_count") or 0) == stall_before
    assert int((after.get("flags") or {}).get("_last_clue_turn") or 0) == last_clue_before

    # No clock/director/fail-forward events were emitted for the OOC turns.
    events = await repo.get_events(sid, limit=1000)
    for event in events:
        if int(event.get("turn_seq") or 0) > 3:
            continue
        etype = str(event.get("event_type") or "")
        assert etype not in {"clock_tick", "director_trigger"}, event
        payload = event.get("payload_json") or event.get("payload") or {}
        assert str(payload.get("kind") or "") != "fail_forward", event
    view = await app.state.pipeline.build_session_view(sid, use_cache=False)
    for event in view.get("timeline") or []:
        if not isinstance(event, dict):
            continue
        assert event.get("event_type") not in {"clock_tick", "director_trigger"}, event

    # Direct Referee OOC short-circuit without any LLM call.
    class ExplodingLLM:
        is_mock = False
        model = "exploding"

        async def complete_json(self, *args, **kwargs):
            raise AssertionError("Referee must not call the LLM for pure OOC queries")

        async def stream_text(self, *args, **kwargs):
            raise AssertionError("Referee must not stream for pure OOC queries")
            yield ""

    state = SessionState.model_validate(after)
    module_d = get_builtin_module("coc_corbitt_house").model_dump(mode="json")
    plan = await Referee(ExplodingLLM()).propose(state, module_d, "GM，我们现在在哪？")
    assert plan.ruling_tier == "auto_succeed"
    assert plan.is_ooc is True
    assert plan.in_game_minutes_elapsed == 0
    assert plan.proposed_ops == []
    assert is_ooc_query("我检查背包里的暗格。") is False

    # Direct Director OOC early return: zero ticks, no fail-forward/storylet.
    director_result = await Director().evaluate(
        after,
        module_d,
        {"is_ooc": True, "player_input": "GM，我们现在在哪？", "ruling_tier": "auto_succeed"},
        last_clue_turn=0,
        stalls=stall_before,
    )
    assert director_result.get("clock_ticks") == 0, director_result
    assert director_result.get("fail_forward") is None, director_result
    assert director_result.get("storylet") is None, director_result
    assert director_result.get("is_ooc") is True, director_result
    assert clock_ticks(after) == ticks_before
