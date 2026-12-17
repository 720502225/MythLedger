"""Action-card naturalness and read-only Ask-KP contract tests."""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.modules.builtin import get_builtin_modules
from app.verifier import scan_epistemic_leak


@pytest.fixture()
def sync_client(settings):
    application = create_app(settings)
    with TestClient(application) as client:
        yield client


def _module_blueprint(module_id: str) -> dict[str, Any]:
    for blueprint in get_builtin_modules():
        if blueprint.id == module_id:
            return blueprint.model_dump(mode="json")
    raise AssertionError(f"missing builtin module {module_id}")


def _derive_sheet(client: TestClient, ruleset: str) -> dict[str, Any]:
    if ruleset == "dnd5e":
        payload = {
            "name": "测试冒险者",
            "class_id": "sorcerer",
            "race": "human",
            "level": 1,
            "attributes": {"STR": 8, "DEX": 13, "CON": 14, "INT": 10, "WIS": 12, "CHA": 15},
            "skills": {},
            "known_spells": ["fire_bolt", "magic_missile"],
        }
    else:
        payload = {
            "name": "测试调查员",
            "occupation": "私家侦探",
            "attributes": {
                "STR": 55, "CON": 60, "SIZ": 55, "DEX": 60, "APP": 50,
                "INT": 65, "POW": 55, "EDU": 70, "LUCK": 60,
            },
            "skills": {
                "侦查": 45, "图书馆使用": 50, "心理学": 35, "话术": 30,
                "聆听": 40, "撬锁": 20, "格斗": 40, "急救": 30,
            },
        }
    response = client.post(f"/api/v1/rules/{ruleset}/derive", json=payload)
    assert response.status_code == 200, response.text
    data = response.json()
    for key in ("character", "sheet", "player"):
        if isinstance(data.get(key), dict):
            data = data[key]
            break
    data.setdefault("ruleset", ruleset)
    return data


def _create_session(client: TestClient, ruleset: str, module_id: str) -> dict[str, Any]:
    response = client.post(
        "/api/v1/sessions",
        json={
            "module_id": module_id,
            "character_sheet": _derive_sheet(client, ruleset),
            "enable_companion": True,
            "allow_reaction_pause": False,
        },
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def _view(client: TestClient, session_id: str) -> dict[str, Any]:
    response = client.get(f"/api/v1/sessions/{session_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _turn(client: TestClient, session_id: str, text: str) -> dict[str, Any]:
    response = client.post(
        f"/api/v1/sessions/{session_id}/turns",
        json={
            "client_request_id": uuid.uuid4().hex,
            "player_input": text,
            "mode": "normal",
            "preferred_actor_id": "player",
        },
        headers={"Accept": "application/json"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _latest_state(settings, session_id: str) -> dict[str, Any]:
    conn = sqlite3.connect(settings.sqlite_path)
    try:
        row = conn.execute(
            "SELECT state_json FROM session_snapshots WHERE session_id = ? "
            "ORDER BY turn_seq DESC LIMIT 1",
            (session_id,),
        ).fetchone()
    finally:
        conn.close()
    assert row is not None
    raw = row[0]
    return json.loads(raw) if isinstance(raw, (str, bytes)) else raw


def _db_fingerprint(settings, session_id: str) -> dict[str, Any]:
    conn = sqlite3.connect(settings.sqlite_path)
    try:
        row = conn.execute(
            "SELECT state_json FROM session_snapshots WHERE session_id = ? "
            "ORDER BY turn_seq DESC LIMIT 1",
            (session_id,),
        ).fetchone()
        events = conn.execute(
            "SELECT COUNT(*) FROM turn_events WHERE session_id = ?", (session_id,)
        ).fetchone()[0]
        snapshots = conn.execute(
            "SELECT COUNT(*) FROM session_snapshots WHERE session_id = ?", (session_id,)
        ).fetchone()[0]
        current_turn = conn.execute(
            "SELECT current_turn FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()[0]
    finally:
        conn.close()
    raw = row[0]
    state = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
    return {
        "state": state,
        "events": int(events),
        "snapshots": int(snapshots),
        "current_turn": int(current_turn),
    }


def _cards_blob(cards: list[dict[str, Any]]) -> str:
    return json.dumps(cards, ensure_ascii=False)


def _assert_concrete_cards(cards: list[dict[str, Any]]) -> None:
    assert len(cards) == 3, cards
    for card in cards:
        label = str(card.get("label") or "").strip()
        action = str(card.get("action_text") or card.get("prompt") or "").strip()
        assert label and action, card
        assert len(label) <= 24, label
        assert not label.startswith("调查"), label
        assert not action.startswith("调查"), action
        assert not re.match(r"^(?:调查|检查).{0,8}(?:诺特|平面图|委托函)", action)
        assert "与" not in label or "交谈" not in label
        assert "交谈" not in action
        assert card.get("prompt") == action


def test_action_cards_are_concrete_and_spoiler_free(sync_client, settings):
    coc = _create_session(sync_client, "coc7e", "coc_corbitt_house")
    coc_id = coc["session_id"]
    coc_md = _module_blueprint("coc_corbitt_house")
    coc_cards = coc.get("action_cards") or _view(sync_client, coc_id)["action_cards"]
    _assert_concrete_cards(coc_cards)
    coc_blob = _cards_blob(coc_cards)
    assert "拿过委托合同仔细翻一遍" in coc_blob
    assert "马卡里奥一家" in coc_blob
    assert "艾琳" in coc_blob
    assert "波士顿中央图书馆" not in coc_blob
    assert "罗克斯伯里精神病院" not in coc_blob
    assert scan_epistemic_leak(coc_blob, coc_md, _latest_state(settings, coc_id)) == []

    _turn(sync_client, coc_id, "我们前往谢夫街 20 号科比特旧宅。")
    foyer_cards = _view(sync_client, coc_id)["action_cards"]
    _assert_concrete_cards(foyer_cards)
    foyer_blob = _cards_blob(foyer_cards)
    assert "墙纸" in foyer_blob
    assert scan_epistemic_leak(foyer_blob, coc_md, _latest_state(settings, coc_id)) == []

    _turn(sync_client, coc_id, "我们沿橡木楼梯前往二楼走廊与浴室。")
    upstairs_cards = _view(sync_client, coc_id)["action_cards"]
    _assert_concrete_cards(upstairs_cards)
    upstairs_blob = _cards_blob(upstairs_cards)
    assert "天花板" in upstairs_blob
    assert scan_epistemic_leak(
        upstairs_blob, coc_md, _latest_state(settings, coc_id)
    ) == []
    for forbidden in ("圣水瓶", "铜质圣水瓶", "远房亲戚", "holy_water_vial", "chapel_clipping"):
        assert forbidden not in foyer_blob + upstairs_blob

    dnd = _create_session(sync_client, "dnd5e", "dnd_delian_tomb")
    dnd_id = dnd["session_id"]
    dnd_md = _module_blueprint("dnd_delian_tomb")
    dnd_cards = dnd.get("action_cards") or _view(sync_client, dnd_id)["action_cards"]
    _assert_concrete_cards(dnd_cards)
    dnd_blob = _cards_blob(dnd_cards)
    assert "足迹" in dnd_blob
    assert "拉尔斯" in dnd_blob
    assert "格雷戈" in dnd_blob
    assert "迪利安古墓外坡" not in dnd_blob
    assert scan_epistemic_leak(dnd_blob, dnd_md, _latest_state(settings, dnd_id)) == []

    _turn(
        sync_client,
        dnd_id,
        "我们沿北面林间古道前往维兰村密林追击哥布林巡逻队。",
    )
    woods_cards = _view(sync_client, dnd_id)["action_cards"]
    _assert_concrete_cards(woods_cards)
    woods_blob = _cards_blob(woods_cards)
    assert "发带" in woods_blob or "哥布林" in woods_blob
    assert scan_epistemic_leak(woods_blob, dnd_md, _latest_state(settings, dnd_id)) == []
    for forbidden in ("暗月断徽", "broken_oath_crest", "叛逃骑士", "洗刷家族污名"):
        assert forbidden not in dnd_blob + woods_blob


def test_ask_kp_coc_is_accurate_readonly_and_spoiler_free(sync_client, settings):
    created = _create_session(sync_client, "coc7e", "coc_corbitt_house")
    session_id = created["session_id"]
    view = _view(sync_client, session_id)
    coc_md = _module_blueprint("coc_corbitt_house")
    before_fp = _db_fingerprint(settings, session_id)
    before_clock_ticks = {
        key: int(clock.get("ticks") or 0)
        for key, clock in (before_fp["state"].get("clocks") or {}).items()
    }
    before_gold = int(view["player"].get("gold") or 0)
    before_inventory = view["player"].get("inventory") or []

    def ask(question: str, **extra: Any) -> dict[str, Any]:
        response = sync_client.post(
            f"/api/v1/sessions/{session_id}/ask-kp",
            json={"question": question, **extra},
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data.get("mutated") is False
        assert {"answer", "rule_citations", "turn_seq", "mutated"} <= set(data)
        return data

    money = ask("我身上有多少钱和什么东西？")
    assert f"{before_gold}" in money["answer"]
    assert "美元" in money["answer"]
    for item in before_inventory:
        name = str(item.get("name") or item.get("item_id") or "")
        if name:
            assert name in money["answer"]

    where = ask("我现在在哪？周围有什么人和物件？")
    assert view["current_room"]["name"] in where["answer"]
    assert "史蒂芬·诺特" in where["answer"]
    assert "艾琳·哈珀" in where["answer"]
    assert "委托函" in where["answer"]

    clues = ask("目前已经查到哪些线索了？")
    assert "线索" in clues["answer"]
    assert "还没有查到" in clues["answer"]

    rules = ask("CoC 检定和孤注一掷怎么用？")
    assert "检定" in rules["answer"] and "孤注一掷" in rules["answer"]
    assert rules["rule_citations"], rules
    assert any(
        "孤注一掷" in str(c.get("title", "")) + str(c.get("text", ""))
        for c in rules["rule_citations"]
    )

    override_rules = ask(
        "CoC 检定和孤注一掷怎么用？",
        llm_override={"mode": "mock", "base_url": "https://example.invalid/v1", "model": "x"},
    )
    assert override_rules["rule_citations"]

    spoiler_questions = ["科比特藏在哪里", "地下室暗门在哪", "艾琳的秘密是什么"]
    forbidden = (
        "地下室夹墙", "东墙", "肉体保护", "圣水瓶", "铜质圣水瓶", "远房亲戚",
        "holy_water_vial", "chapel_clipping", "马卡里奥家的远房亲戚",
    )
    for question in spoiler_questions:
        data = ask(question)
        dumped = json.dumps(data, ensure_ascii=False)
        for token in forbidden:
            assert token not in data["answer"], (question, token, data["answer"])
            assert token not in dumped
        assert scan_epistemic_leak(dumped, coc_md, before_fp["state"]) == []

    after_view = _view(sync_client, session_id)
    after_fp = _db_fingerprint(settings, session_id)
    assert after_fp["events"] == before_fp["events"]
    assert after_fp["snapshots"] == before_fp["snapshots"]
    assert after_fp["current_turn"] == before_fp["current_turn"]
    assert after_fp["state"] == before_fp["state"]
    assert after_view["current_turn"] == view["current_turn"]
    assert after_view["player"]["gold"] == before_gold
    assert after_view["player"]["inventory"] == before_inventory
    after_clock_ticks = {
        key: int(clock.get("ticks") or 0)
        for key, clock in (after_fp["state"].get("clocks") or {}).items()
    }
    assert after_clock_ticks == before_clock_ticks


def test_ask_kp_dnd_rules_and_spoilers_readonly(sync_client, settings):
    created = _create_session(sync_client, "dnd5e", "dnd_delian_tomb")
    session_id = created["session_id"]
    view = _view(sync_client, session_id)
    dnd_md = _module_blueprint("dnd_delian_tomb")
    before_fp = _db_fingerprint(settings, session_id)

    def ask(question: str) -> dict[str, Any]:
        response = sync_client.post(
            f"/api/v1/sessions/{session_id}/ask-kp", json={"question": question}
        )
        assert response.status_code == 200, response.text
        return response.json()

    money = ask("我身上有多少钱和什么东西？")
    assert str(view["player"]["gold"]) in money["answer"]
    assert "金币" in money["answer"]
    for item in view["player"].get("inventory") or []:
        name = str(item.get("name") or item.get("item_id") or "")
        if name:
            assert name in money["answer"]

    where = ask("我现在在哪？周围有什么人和物件？")
    assert view["current_room"]["name"] in where["answer"]
    assert "拉尔斯" in where["answer"]
    assert "格雷戈" in where["answer"]

    rules = ask("D&D 5e 检定和优势/劣势怎么用？")
    assert "d20" in rules["answer"]
    assert "优势" in rules["answer"] and "劣势" in rules["answer"]
    assert rules["rule_citations"], rules
    assert any(
        "检定" in str(c.get("title", "")) + str(c.get("text", ""))
        for c in rules["rule_citations"]
    )

    for question in ("格雷戈的秘密是什么", "雕像后面的暗门在哪", "贝丝被关在哪里"):
        data = ask(question)
        dumped = json.dumps(data, ensure_ascii=False)
        for token in ("暗月断徽", "broken_oath_crest", "叛逃骑士", "铁笼", "雕像大厅"):
            assert token not in data["answer"], (question, token, data["answer"])
            assert token not in dumped
        assert scan_epistemic_leak(dumped, dnd_md, before_fp["state"]) == []

    after_fp = _db_fingerprint(settings, session_id)
    after_view = _view(sync_client, session_id)
    assert after_fp == before_fp
    assert after_view["current_turn"] == view["current_turn"]
    assert after_view["player"]["gold"] == view["player"]["gold"]
    assert after_view["player"]["inventory"] == view["player"]["inventory"]


def test_frontend_ask_kp_modal_static_contract():
    root = Path(__file__).resolve().parents[1]
    index_html = (root / "web" / "index.html").read_text(encoding="utf-8")
    api_js = (root / "web" / "api.js").read_text(encoding="utf-8")
    app_js = (root / "web" / "app.js").read_text(encoding="utf-8")
    components_js = (root / "web" / "components.js").read_text(encoding="utf-8")

    for required in (
        'id="modal-ask-kp"',
        'id="btn-ask-kp"',
        'id="btn-ask-kp-top"',
        'id="ask-kp-thread"',
        'id="ask-kp-quick"',
        'data-ask-quick="rules"',
        "我身上有多少钱和什么东西？",
        "我现在在哪？周围有什么人和物件？",
        "目前已经查到哪些线索了？",
        "CoC 检定和孤注一掷怎么用？",
        "场外提问 · 不推进回合、不改动剧情与状态、不剧透",
        "描述你的具体行动或对白（场外查信息可点「问 KP」）",
    ):
        assert required in index_html, required

    for required in ("/ask-kp", "askKP", "llm_override", "buildAskKpOverride"):
        assert required in api_js, required
    for required in (
        "modal-ask-kp",
        "askKP",
        "sessionStorage",
        "llm_override",
        "D&D 5e 检定和优势/劣势怎么用？",
        "ask-kp-thread",
        "askKp",
    ):
        assert required in app_js, required
    assert 'title="${escapeHtml(actionText)}"' in components_js
