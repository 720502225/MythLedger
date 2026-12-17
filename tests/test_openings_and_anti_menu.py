"""Regression tests for split chat-style openings and anti-walkthrough prose."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import create_session, pick_module
from sqlalchemy import delete

from app.harness.companion import CompanionAI
from app.harness.narrator import Narrator
from app.memory.models import TurnEvent
from app.modules.builtin import BUILTIN_MODULES, get_builtin_module

_MENU_PHRASES = (
    "报社旧报室",
    "中央图书馆",
    "市政记录厅",
    "你可以去",
    "查个水落石出",
)
_FAKE_OPENER_PHRASES = (
    "人齐了，开团",
    "先把背景交代一下",
    "拿个主意",
    "先看合同",
    "先看补给",
    "接下来听你的",
    "由你决定",
    "想接着问",
    "想先看",
)
_ASSISTANT_MENU_FRAGMENTS = ("还是直接", "还是先", "还是咱", "还是问")
_ROUGH_SLANG_PHRASES = (
    "二十刀",
    "老头比咱",
    "瞄一眼",
    "里头有没有坑",
    "有没有坑",
    "摸摸脚印",
    "整两句",
)
_AI_TRANSITION_PHRASES = (
    "怕不是",
    "看来他确实",
    "看来确实",
    "想必是",
    "只怕是",
)
_DND_LATER_ROOMS = (
    "密林古道",
    "献祭前厅",
    "镰刀陷阱长廊",
    "誓言雕像大厅",
    "石棺墓室",
)


def _module_dump(module_id: str) -> dict:
    module = get_builtin_module(module_id)
    assert module is not None
    return module.model_dump(mode="json")


def _all_opening_texts(blob: dict) -> str:
    parts = [str(blob.get("opening_narration") or "")]
    for messages in (blob.get("opening_by_style") or {}).values():
        for message in messages or []:
            parts.append(str((message or {}).get("text") or ""))
    return "\n".join(parts)


_SCRIPTED_COMPANION_LINES = (
    "每天二十美元，还提前给现金？我先看看合同。",
    "前房客都进精神病院了，还预付现金。我先看看合同。",
    "哥布林挑血月动手，估计是冲着活祭去的。我去门口看看脚印，你带火把了吗？",
    "血月前救不回来就晚了。我去门口看脚印往哪边走，你带火把了吗？",
    "你也是为馆长来的？",
    "自愿？那就去看看是谁在替他们签字。",
    "我先去塔门口",
)


def test_all_builtin_modules_have_split_openings_without_menu_lists():
    for module in BUILTIN_MODULES:
        blob = module.model_dump(mode="json")
        styles = blob.get("opening_by_style") or {}
        assert set(styles) >= {"group_kp", "tabletop_crisp"}, module.id
        for style in ("group_kp", "tabletop_crisp"):
            messages = styles[style]
            assert len(messages) >= 3, (module.id, style)
            assert all(item.get("role") == "kp" for item in messages), (module.id, style)
            assert not any(item.get("role") == "companion" for item in messages)
            kp_messages = [item for item in messages if item.get("role") == "kp"]
            if style == "group_kp":
                assert kp_messages[-1].get("text") == "（导入结束，你们可以行动了。）", module.id
        text = _all_opening_texts(blob)
        for phrase in _MENU_PHRASES:
            assert phrase not in text, f"{module.id} still has menu phrase {phrase!r}"
        for phrase in _FAKE_OPENER_PHRASES:
            assert phrase not in text, f"{module.id} still has fake opener phrase {phrase!r}"
        for phrase in _ROUGH_SLANG_PHRASES:
            assert phrase not in text, f"{module.id} still has forced rough slang {phrase!r}"
        for phrase in _AI_TRANSITION_PHRASES:
            assert phrase not in text, f"{module.id} still has AI transition phrase {phrase!r}"
        for phrase in _SCRIPTED_COMPANION_LINES:
            assert phrase not in text, f"{module.id} still has scripted companion line {phrase!r}"

    coc = _module_dump("coc_corbitt_house")
    coc_text = _all_opening_texts(coc)
    for required in (
        "史蒂芬·诺特",
        "谢夫街 20 号",
        "科比特旧宅",
        "马卡里奥",
        "罗克斯伯里精神病院",
        "20 美元",
        "委托合同",
        "黄铜钥匙",
    ):
        assert required in coc_text, required
    assert "艾琳·哈珀" in str(coc.get("opening_narration") or "")
    for later in ("中央图书馆", "市政记录厅", "旧报室"):
        assert later not in coc_text

    dnd = _module_dump("dnd_delian_tomb")
    dnd_text = _all_opening_texts(dnd)
    for required in ("绿龙酒馆", "拉尔斯", "贝丝", "哥布林", "格雷戈"):
        assert required in dnd_text, required
    for later_room in _DND_LATER_ROOMS:
        assert later_room not in dnd_text, later_room


def test_prompts_forbid_walkthrough_menus_and_allow_group_reactions():
    narrator = Narrator(None, {})
    group = narrator._gm_system_prompt("group_kp")
    crisp = narrator._gm_system_prompt("tabletop_crisp")
    for prompt in (group, crisp):
        assert "严禁报攻略菜名" in prompt
        assert "你可以去 A、B、C、D 或 E" in prompt
        assert "严禁刻意装糙" in prompt
        assert "严禁滥用“咱”“老头”“二十刀”“瞄一眼”“有没有坑”“整两句”" in prompt
        for phrase in _AI_TRANSITION_PHRASES:
            assert phrase in prompt
        assert "直接说短句、不绕弯子" in prompt
        # Real TRPG log lines are used as voice anchors (not copied plot).
        assert "只学这种自然干脆的说话节奏与语感" in prompt
        assert "门朝走廊，门上没有窗户，窗户在门的对面。" in prompt
        assert "优观察了一下周围但并没有发现什么特别的。" in prompt
        assert "碰撞的声音停止了。没有别的声音再传出来。" in prompt
        assert "维尔德庄园连续发生了多起失踪和死亡案件" in prompt
        assert "一上来就 95 不太好吧" in prompt
        assert "漂亮得成功了……！用初始值……！" in prompt
        # Structured JSON format examples stay intact.
        assert '"state_ops":[]' in prompt
        assert '"op":"unlock_clue"' in prompt
    assert "（笑了，开门红）" in group
    assert "（行，你们可以行动了）" in group

    comp = CompanionAI(None)
    template = {"name": "艾琳·哈珀", "role": "记者", "private_ho": "秘密"}
    comp_group = comp._system_prompt("艾琳·哈珀", template, 50, False, "group_kp")
    comp_crisp = comp._system_prompt("艾琳·哈珀", template, 50, False, "tabletop_crisp")
    for prompt in (comp_group, comp_crisp):
        assert "严禁报攻略菜名" in prompt
        assert "平起平坐的活人队友" in prompt
        assert "绝不是 AI 助手" in prompt
        assert "严禁给玩家递 A/B 选项菜单" in prompt
        assert "禁止滥用“咱”“二十刀”“老头”“瞄一眼”“有没有坑”" in prompt
        assert "也不要刻意装糙口语" in prompt
        assert "AI 助手一样递 A/B 选项菜单" in prompt
        for phrase in _AI_TRANSITION_PHRASES:
            assert phrase in prompt
        assert "直接说短句，不绕弯子" in prompt
        # Real player log lines as tone anchors.
        assert "只学这种自然干净的口吻与活人反应" in prompt
        assert "亲爱的，这汽车似乎出了点问题了，你会修车吗？" in prompt
        assert "怂了怂了。" in prompt
        assert "不好意思，这里怎么回事？是学校吗？还有任务又是什么？" in prompt
        assert "（不儿？？啊？？？它不会炸了吧）" in prompt
        assert "上来就瞎了。" in prompt
        assert "老头比咱还急" not in prompt
        assert "你拿个主意" in prompt
        assert "接下来听你的" in prompt
        assert "由你决定" in prompt
        assert "2 个以上舞台微动作" in prompt
        assert "AI 助手递 A/B" in prompt
        assert "活人队友直接说自己要干嘛" in prompt
    assert "（不儿？真翻车了？）" in comp_group
    assert "（拍了拍你肩膀）" in comp_group


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("module_name", "ruleset", "companion_name"),
    [
        ("coc_corbitt_house", "coc7e", "艾琳·哈珀"),
        ("dnd_delian_tomb", "dnd5e", "格雷戈"),
    ],
)
@pytest.mark.parametrize("style", ["group_kp", "tabletop_crisp"])
async def test_create_session_persists_split_opening_by_style(
    client, module_name, ruleset, companion_name, style
):
    module = await pick_module(client, ruleset)
    created = await create_session(
        client, ruleset, module=module, gm_style=style
    )
    sid = created["session_id"]
    messages = created.get("opening_messages") or []
    kp = [item for item in messages if item.get("role") == "kp"]
    companions = [item for item in messages if item.get("role") == "companion"]
    assert len(kp) >= 3, messages
    assert len(companions) == 0, messages
    assert all(item.get("role") == "kp" for item in messages)
    blob = json.dumps(messages, ensure_ascii=False)
    for phrase in _MENU_PHRASES:
        assert phrase not in blob
    for phrase in _SCRIPTED_COMPANION_LINES:
        assert phrase not in blob, companion_name

    view = (await client.get(f"/api/v1/sessions/{sid}")).json()
    view_messages = view.get("opening_messages") or []
    assert len(view_messages) >= 3, view
    assert all(item.get("role") == "kp" for item in view_messages)
    assert [m["role"] for m in view_messages] == [m["role"] for m in messages]
    assert [m["text"] for m in view_messages] == [m["text"] for m in messages]
    assert view.get("opening_narration")
    assert "报社旧报室" not in str(view.get("opening_narration"))
    for phrase in _SCRIPTED_COMPANION_LINES:
        assert phrase not in str(view.get("opening_narration"))
    # Opening bubbles must not pollute turn-based public history.
    history = view.get("history") or []
    assert all(int(turn.get("turn_seq") or 0) >= 1 for turn in history)


@pytest.mark.asyncio
async def test_turn_zero_style_switch_refreshes_opening_but_later_turns_do_not(app, client):
    module = await pick_module(client, "coc7e")
    created = await create_session(client, "coc7e", module=module, gm_style="group_kp")
    sid = created["session_id"]
    group_first = created["opening_messages"][0]["text"]
    assert group_first.startswith("十月的波士顿")
    assert "人齐了，开团" not in group_first
    assert all("人齐了，开团" not in item["text"] for item in created["opening_messages"])

    patched = await client.patch(
        f"/api/v1/sessions/{sid}/settings", json={"gm_style": "tabletop_crisp"}
    )
    assert patched.status_code == 200, patched.text
    view = patched.json()
    assert view["gm_style"] == "tabletop_crisp"
    assert view["opening_messages"][0]["text"].startswith("十月的波士顿")
    assert view["opening_messages"][0]["text"] != group_first
    assert all("人齐了，开团" not in item["text"] for item in view["opening_messages"])

    # Simulate having entered turn 1: switching style must not rewrite history.
    await app.state.repo.update_session(sid, current_turn=1)
    patched2 = await client.patch(
        f"/api/v1/sessions/{sid}/settings", json={"gm_style": "group_kp"}
    )
    assert patched2.status_code == 200, patched2.text
    view2 = patched2.json()
    assert view2["gm_style"] == "group_kp"
    assert view2["opening_messages"][0]["text"].startswith("十月的波士顿")
    assert all("人齐了，开团" not in item["text"] for item in view2["opening_messages"])
    assert [item["text"] for item in view2["opening_messages"]] == [
        item["text"] for item in view["opening_messages"]
    ]


@pytest.mark.asyncio
async def test_old_save_without_opening_events_falls_back_gracefully(app, client):
    module = await pick_module(client, "coc7e")
    created = await create_session(client, "coc7e", module=module)
    sid = created["session_id"]
    async with app.state.db.session() as session:
        await session.execute(
            delete(TurnEvent).where(
                TurnEvent.session_id == sid,
                TurnEvent.event_type == "opening_message",
            )
        )
        await session.commit()
    await app.state.cache.delete_view(sid)

    view = (await client.get(f"/api/v1/sessions/{sid}")).json()
    assert len(view.get("opening_messages") or []) >= 3
    assert all(item.get("role") == "kp" for item in view["opening_messages"])
    assert view.get("opening_narration")
    assert "报社旧报室" not in view["opening_narration"]
    for phrase in _SCRIPTED_COMPANION_LINES:
        assert phrase not in str(view.get("opening_narration"))
        assert phrase not in json.dumps(view.get("opening_messages"), ensure_ascii=False)
    assert view.get("current_room", {}).get("room_id")


@pytest.mark.asyncio
async def test_turn_zero_old_save_resolves_style_without_mutating_history(app, client):
    module = await pick_module(client, "coc7e")
    created = await create_session(client, "coc7e", module=module, gm_style="tabletop_crisp")
    sid = created["session_id"]
    async with app.state.db.session() as session:
        await session.execute(
            delete(TurnEvent).where(
                TurnEvent.session_id == sid,
                TurnEvent.event_type == "opening_message",
            )
        )
        await session.commit()
    await app.state.repo.update_session(sid, current_turn=1)
    await app.state.cache.delete_view(sid)

    view = (await client.get(f"/api/v1/sessions/{sid}")).json()
    assert view.get("opening_messages") == []
    assert view.get("opening_narration")


@pytest.mark.asyncio
async def test_http_session_responses_include_kp_only_opening_messages(client):
    module = await pick_module(client, "coc7e")
    created = await create_session(client, "coc7e", module=module, gm_style="group_kp")
    sid = created["session_id"]
    assert len(created.get("opening_messages") or []) >= 3
    assert all(item.get("role") == "kp" for item in created["opening_messages"])

    fetched = (await client.get(f"/api/v1/sessions/{sid}")).json()
    assert len(fetched.get("opening_messages") or []) >= 3
    assert all(item.get("role") == "kp" for item in fetched["opening_messages"])
    for phrase in _SCRIPTED_COMPANION_LINES:
        assert phrase not in str(fetched.get("opening_narration"))
        assert phrase not in json.dumps(fetched.get("opening_messages"), ensure_ascii=False)

    patched_resp = await client.patch(
        f"/api/v1/sessions/{sid}/settings", json={"gm_style": "tabletop_crisp"}
    )
    assert patched_resp.status_code == 200, patched_resp.text
    patched = patched_resp.json()
    assert patched.get("gm_style") == "tabletop_crisp"
    assert len(patched.get("opening_messages") or []) >= 3
    assert all(item.get("role") == "kp" for item in patched["opening_messages"])
    for phrase in _SCRIPTED_COMPANION_LINES:
        assert phrase not in str(patched.get("opening_narration"))
        assert phrase not in json.dumps(patched.get("opening_messages"), ensure_ascii=False)


def test_frontend_wires_split_opening_bubbles():
    root = Path(__file__).resolve().parents[1]
    app_js = (root / "web" / "app.js").read_text(encoding="utf-8")
    assert "function appendOpeningMessages" in app_js
    assert "opening_messages" in app_js
    assert "C.renderCompanionDialogue" in app_js
    assert "开场已同步" in app_js
