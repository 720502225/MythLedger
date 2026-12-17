"""Narration <-> gold ledger consistency guard and grants_gold plumbing tests."""
from __future__ import annotations

import copy
from typing import Any

import pytest

from app.harness.narrator import Narrator
from app.harness.pipeline import TurnPipeline
from app.harness.schemas import RefereePlan
from app.modules.builtin import get_builtin_module
from app.modules.compiler import _COMPILER_SYSTEM, _sanitize_llm_blueprint
from app.rules.models import CharacterState, SessionState
from app.verifier.validator import check_narration_gold_consistency


@pytest.mark.parametrize(
    "narration",
    [
        "你收下了他递来的 50 金币赏金。",
        "你付了 3 美元买了一杯麦酒。",
        "你把 $20 收进兜里，转身离开。",
        "你花了 10元 买了一张车票。",
        "你接过对方递来的 20 美元现钞。",
    ],
)
def test_real_gold_transfer_narration_is_flagged(narration: str) -> None:
    error = check_narration_gold_consistency(narration, applied_gold_delta=0)
    assert error is not None, narration
    assert error["code"] == "narration_gold_mismatch"
    assert error["matched_action"]
    assert error["matched_amount"]
    assert "modify_stat" in error["message"]


@pytest.mark.parametrize(
    "narration",
    [
        "合同写明每日报酬20美元。",
        "麦酒3美元一杯，黑面包5块一份。",
        "你身上不够25美元，买不起左轮。",
        "你身上有20美元。",
        "事成后给你100金币。",
        "老板标价：手电筒 4 美元。",
        "查清后愿按每晚 2 美元结算报酬。",
        "窗外雨声不断，屋里没有别的动静。",
    ],
)
def test_quotes_rejections_and_promises_do_not_trigger(narration: str) -> None:
    assert check_narration_gold_consistency(narration, applied_gold_delta=0) is None


def test_skip_conditions_bypass_consistency_check() -> None:
    text = "你收下了他递来的 50 金币赏金。"
    assert check_narration_gold_consistency(
        text, applied_gold_delta=0, is_ooc=True
    ) is None
    assert check_narration_gold_consistency(
        text, applied_gold_delta=0, ruling_tier="reject_overreach"
    ) is None
    assert check_narration_gold_consistency(text, applied_gold_delta=50) is None
    assert check_narration_gold_consistency(text, applied_gold_delta=-5) is None


class _ScriptedGMLLM:
    is_mock = False
    model = "scripted-gm"
    configured = True

    def __init__(self, responses: list[dict[str, Any]]):
        self.responses = [copy.deepcopy(item) for item in responses]
        self.calls: list[dict[str, Any]] = []

    async def complete_json(
        self,
        system_prompt: str = "",
        user_prompt: str = "",
        *,
        task: str = "generic",
        context: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        self.calls.append(
            {
                "task": task,
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
                "context": context,
            }
        )
        index = min(len(self.calls) - 1, len(self.responses) - 1)
        return copy.deepcopy(self.responses[index]) if self.responses else {}

    async def stream_text(self, *args: Any, **kwargs: Any):
        yield "雨声敲打着窗棂。"


def _gm_story(narration: str, ops: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "narration": narration,
        "state_ops": copy.deepcopy(ops or []),
        "memory_note": None,
        "is_ooc": False,
    }


def _gold_op(delta: int) -> dict[str, Any]:
    return {
        "op": "modify_stat",
        "actor_id": "player",
        "target_id": "player",
        "params": {"stat": "gold", "delta": delta, "target_id": "player"},
    }


_TEST_MODULE: dict[str, Any] = {
    "module_id": "narration_ledger_test",
    "title": "账本一致性测试",
    "ruleset": "coc7e",
    "start_room": "test_room",
    "rooms": [
        {
            "room_id": "test_room",
            "name": "测试房间",
            "description": "一间安静的屋子。",
            "exits": [],
            "objects": [],
        }
    ],
    "npcs": [],
    "clues": [],
    "clocks": [],
    "endings": [],
}


def _make_state(gold: int) -> SessionState:
    return SessionState(
        session_id="ledger_session",
        module_id="narration_ledger_test",
        ruleset="coc7e",
        turn_number=1,
        current_room_id="test_room",
        player=CharacterState(
            actor_id="player",
            name="测试调查员",
            ruleset="coc7e",
            hp=10,
            max_hp=10,
            san=60,
            max_san=99,
            mp=10,
            max_mp=10,
            luck=50,
            gold=gold,
            attributes={"STR": 50},
            skills={},
        ),
    )


async def _run_transaction(
    responses: list[dict[str, Any]], *, gold: int = 20
) -> tuple[dict[str, Any], _ScriptedGMLLM]:
    llm = _ScriptedGMLLM(responses)
    module_d = copy.deepcopy(_TEST_MODULE)
    state = _make_state(gold)
    pipeline = TurnPipeline(repository=None, cache=None, settings=None)
    plan = RefereePlan(
        ruling_tier="auto_succeed",
        ruling_reason="常规行动，由 GM 叙事结算。",
        acting_entity_id="player",
        in_game_minutes_elapsed=1,
    )
    result = await pipeline._run_gm_story_transaction(
        state=state,
        module_d=module_d,
        plan=plan,
        turn_context={},
        roll_dicts=[],
        player_input="我按照计划行动。",
        acting="player",
        turn_seq=1,
        seed=7,
        llm=llm,
        narrator=Narrator(llm, module_d),
    )
    return result, llm


@pytest.mark.asyncio
async def test_step5_rolls_back_missing_income_op_and_commits_retry() -> None:
    narration = "你收下了他递来的 50 金币赏金。"
    txn, llm = await _run_transaction(
        [_gm_story(narration, []), _gm_story(narration, [_gold_op(50)])],
        gold=20,
    )
    assert txn["accepted"] is True
    assert int(txn["rollback_retries"]) == 1
    assert int(txn["state"].player.gold) == 70
    assert len(llm.calls) >= 2
    retry_prompt = llm.calls[1]["user_prompt"]
    assert "narration_gold_mismatch" in retry_prompt
    assert "modify_stat" in retry_prompt
    assert "50 金币" in retry_prompt
    assert txn["rollback_errors"][0]["code"] == "narration_gold_mismatch"


@pytest.mark.asyncio
async def test_step5_rolls_back_missing_expense_op_and_commits_retry() -> None:
    narration = "你付了 3 美元买了一杯麦酒。"
    txn, llm = await _run_transaction(
        [_gm_story(narration, []), _gm_story(narration, [_gold_op(-3)])],
        gold=20,
    )
    assert txn["accepted"] is True
    assert int(txn["rollback_retries"]) == 1
    assert int(txn["state"].player.gold) == 17
    assert len(llm.calls) >= 2
    assert "narration_gold_mismatch" in llm.calls[1]["user_prompt"]


@pytest.mark.asyncio
async def test_step5_allows_contract_quote_without_ops() -> None:
    txn, llm = await _run_transaction(
        [_gm_story("合同写明每日报酬20美元，事成后给你100金币。", [])],
        gold=5,
    )
    assert txn["accepted"] is True
    assert int(txn["rollback_retries"]) == 0
    assert int(txn["state"].player.gold) == 5
    assert len(llm.calls) == 1


def test_compiler_preserves_object_grants_gold() -> None:
    assert "grants_gold" in _COMPILER_SYSTEM
    payload = {
        "title": "金币宝库",
        "rooms": [
            {
                "room_id": "vault",
                "name": "宝库",
                "description": "潮湿的石室。",
                "exits": [],
                "objects": [
                    {"object_id": "chest", "name": "铁皮宝箱", "grants_gold": 75},
                    {"object_id": "note", "name": "旧纸条"},
                    {"object_id": "bad", "name": "坏数据箱", "grants_gold": "abc"},
                    {"object_id": "negative", "name": "欠条", "grants_gold": -5},
                ],
            }
        ],
        "clues": [],
    }
    sanitized = _sanitize_llm_blueprint(payload, "coc7e", "金币宝库", "原文")
    assert sanitized is not None
    objects = {
        obj["object_id"]: obj
        for room in sanitized["rooms"]
        for obj in room.get("objects", [])
    }
    assert objects["chest"]["grants_gold"] == 75
    assert objects["note"]["grants_gold"] == 0
    assert objects["bad"]["grants_gold"] == 0
    assert objects["negative"]["grants_gold"] == 0


def test_corbitt_house_keys_name_is_clean() -> None:
    blueprint = get_builtin_module("coc_corbitt_house")
    assert blueprint is not None
    module_d = blueprint.model_dump(mode="json")
    contract = next(
        obj
        for room in module_d["rooms"]
        for obj in room["objects"]
        if obj["object_id"] == "knott_commission_contract"
    )
    key = contract["yields_item"]
    assert key["item_id"] == "corbitt_house_keys"
    assert key["name"] == "科比特旧宅钥匙串"
    assert "预付" not in key["name"]
    assert "$20" not in key["name"]
    assert key["description"] == "史蒂芬·诺特交付的谢夫街 20 号老宅正门与储藏室钥匙串。"
    assert contract["grants_gold"] == 20
