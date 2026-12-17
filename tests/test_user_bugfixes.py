"""Regression tests for the four user-reported playtest/screenshot bugs."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from app.harness.director import Director
from app.harness.pipeline import TurnPipeline
from app.modules.builtin import get_builtin_module
from app.rules.executor import RulesExecutor
from app.rules.models import AtomicOp, CharacterState, CompanionState, SessionState
from app.verifier.validator import dry_run

ROOT = Path(__file__).resolve().parents[1]
SKILL_WORDS = (
    "图书馆使用", "话术", "侦查", "心理学", "说服", "潜行", "察言观色",
    "聆听", "撬锁", "技能",
)


def _coc_state(gold: int = 20) -> SessionState:
    return SessionState(
        session_id="test_session",
        module_id="coc_corbitt_house",
        ruleset="coc7e",
        current_room_id="knott_office",
        player=CharacterState(
            actor_id="player",
            name="调查员",
            ruleset="coc7e",
            hp=10,
            max_hp=10,
            san=50,
            max_san=50,
            gold=gold,
            skills={"侦查": 45, "图书馆使用": 50, "话术": 30},
        ),
        companion=CompanionState(
            actor_id="companion",
            companion_id="companion",
            name="艾琳·哈珀",
            room_id="knott_office",
            hp=10,
            max_hp=10,
        ),
    )


def _coc_module() -> dict:
    return get_builtin_module("coc_corbitt_house").model_dump(mode="json")


def test_grants_gold_is_one_shot_and_batch_dedupes_key_grant():
    md = _coc_module()
    contract = next(
        obj
        for room in md["rooms"]
        for obj in room["objects"]
        if obj["object_id"] == "knott_commission_contract"
    )
    assert contract["grants_gold"] == 20
    assert contract["yields_item"]["item_id"] == "corbitt_house_keys"

    executor = RulesExecutor()
    state = _coc_state(gold=20)
    ops = [
        AtomicOp(
            op="interact_object",
            actor_id="player",
            params={"object_id": "knott_commission_contract", "pickup": True},
        ),
        AtomicOp(
            op="grant_item",
            actor_id="player",
            params={
                "to_id": "player",
                "item_id": "corbitt_house_key",
                "name": "谢夫街20号黄铜钥匙串",
            },
        ),
        AtomicOp(
            op="modify_stat",
            actor_id="player",
            params={"stat": "gold", "delta": 20, "target_id": "player"},
        ),
    ]
    report = dry_run(state, ops, md, ruleset="coc7e")
    assert report.ok, report.errors

    results = executor.execute_all(state, ops, module=md, turn_number=1, seed=7)
    assert all(result.success for result in results), results
    assert state.player.gold == 40
    assert len(state.player.inventory) == 1
    assert state.player.inventory[0].item_id == "corbitt_house_keys"
    assert state.player.inventory[0].quantity == 1
    assert results[1].state_delta.get("skipped_duplicate") is True
    assert results[2].state_delta.get("skipped_duplicate") is True

    first = executor.execute(
        state,
        AtomicOp(
            op="interact_object",
            actor_id="player",
            params={"object_id": "knott_commission_contract", "pickup": True},
        ),
        module=md,
        turn_number=2,
    )
    second = executor.execute(
        state,
        AtomicOp(
            op="interact_object",
            actor_id="player",
            params={"object_id": "knott_commission_contract", "pickup": True},
        ),
        module=md,
        turn_number=3,
    )
    assert first.success and second.success
    assert state.player.gold == 40
    assert len(state.player.inventory) == 1
    assert state.player.inventory[0].quantity == 1


def test_director_action_cards_are_plain_action_sentences_without_skills():
    md = _coc_module()
    state = _coc_state()
    cards = Director().action_cards(state.model_dump(mode="json"), md)
    assert len(cards) == 3
    for card in cards:
        assert "skill_name" not in card
        assert "success_chance_pct" not in card
        blob = " ".join(
            str(card.get(key) or "") for key in ("label", "action_text", "prompt")
        )
        for word in SKILL_WORDS:
            assert word not in blob, (word, card)
    assert any("拿过委托合同仔细翻一遍" in card["action_text"] for card in cards)


def test_ask_kp_context_separates_carried_cash_from_unclaimed_table_gold():
    md = _coc_module()
    state = _coc_state(gold=20)
    pipeline = TurnPipeline(repository=None, cache=None, settings=None)
    ctx = pipeline._ask_kp_public_context(state, md, [])
    assert ctx["player"]["gold"] == 20
    assert ctx["player"]["carried_gold"] == 20
    assert ctx["carried_gold"] == 20
    contract = next(
        obj for obj in ctx["current_room"]["objects"] if "委托函" in obj["name"]
    )
    assert contract["unclaimed"] is True
    assert contract["unclaimed_gold"] == 20
    assert contract["unclaimed_item"]["item_id"] == "corbitt_house_keys"

    answer0 = pipeline._ask_kp_deterministic_answer("我身上有多少钱？", ctx, "coc7e", [])
    assert "20" in answer0 and "随身" in answer0 and "尚未领取" in answer0

    RulesExecutor().execute(
        state,
        AtomicOp(
            op="interact_object",
            actor_id="player",
            params={"object_id": "knott_commission_contract", "pickup": True},
        ),
        module=md,
        turn_number=1,
    )
    ctx_after = pipeline._ask_kp_public_context(state, md, [])
    assert ctx_after["player"]["gold"] == 40
    assert all(not obj.get("unclaimed_gold") for obj in ctx_after["current_room"]["objects"])
    answer1 = pipeline._ask_kp_deterministic_answer(
        "我身上有多少钱？", ctx_after, "coc7e", []
    )
    assert "40" in answer1 and "尚未领取" not in answer1


def test_frontend_bubble_alignment_stage_slot_and_plain_action_cards():
    css = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")
    index_html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")

    assert index_html.count('id="stage-slot"') == 1
    assert (
        index_html.index('id="chronicle-inner"')
        < index_html.index('id="stage-slot"')
        < index_html.index('id="action-dock"')
    )
    assert "renderStageIntoSlot" in app_js
    assert 'byId("stage-slot")' in app_js
    assert 'inner.insertAdjacentHTML("beforeend", C.renderStageStepper' not in app_js
    assert 'inner.querySelector(".stage-stepper:last-of-type")' not in app_js
    assert "state.play.stageEl.outerHTML = C.renderStageStepper" not in app_js

    assert ".chat-msg.is-right.chronicle-player" in css
    player_rule = css.split(".chat-msg.is-right.chronicle-player", 1)[1].split("}", 1)[0]
    for decl in (
        "width: 100%",
        "max-width: 100%",
        "align-self: stretch",
        "justify-content: flex-end",
    ):
        assert decl in player_rule, decl
    assert "max-width: min(calc(100% - 44px), 560px)" in css
    chronicle_player = css.split(".chronicle-player {", 1)[1].split("}", 1)[0]
    assert "width: 100%" in chronicle_player
    assert "max-width: 100%" in chronicle_player
    assert "align-self: stretch" in chronicle_player

    if shutil.which("node") is None:
        pytest.skip("node not installed")
    script = (
        "import * as C from 'file://"
        + str((ROOT / "web" / "components.js").resolve())
        + "';"
        "const cards = C.renderActionCards([{"
        "label:'翻合同收现钞',"
        "action_text:'拿过委托合同仔细翻一遍，顺便把桌上的现钞和钥匙收起来',"
        "skill_name:'图书馆使用',success_chance_pct:60,actor:'player'"
        "},{label:'追问前房客',action_text:'问诺特：前房客马卡里奥一家搬走前具体出过什么事？',"
        "skill_name:'话术',success_chance_pct:40,actor:'player'}]);"
        "const history = C.renderHistoryTurn({turn_seq:1,player_input:'我翻找大厅',"
        "narration:'大厅里只有灰尘。'});"
        "process.stdout.write(JSON.stringify({cards, history}));"
    )
    result = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    import json

    out = json.loads(result.stdout)
    cards_html = out["cards"]
    assert "拿过委托合同仔细翻一遍" in cards_html
    assert "问诺特：前房客马卡里奥一家搬走前具体出过什么事？" in cards_html
    for forbidden in ("图书馆使用", "话术", "60%", "40%", "check-badge", "prob-pill", "action-card-title"):
        assert forbidden not in cards_html, forbidden
    assert "stage-stepper" not in out["history"]
