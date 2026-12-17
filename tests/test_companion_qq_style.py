"""Regression tests for companion QQ-group human feel, spoiler guard, and chat UI."""
from __future__ import annotations

import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

from app.harness.companion import CompanionAI
from app.rules import derive_character
from app.rules.models import CharacterState, CompanionState, SessionState
from app.verifier.datalog import derive_knows


def _coc_sheet() -> dict:
    sheet = derive_character(
        "coc7e",
        {
            "name": "群聊测试员",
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


def _state(name: str = "艾琳·哈珀") -> SessionState:
    return SessionState(
        session_id="qq_style_test",
        module_id="m",
        ruleset="coc7e",
        current_room_id="knott_office",
        player=CharacterState(
            actor_id="player", name="调查员", ruleset="coc7e", hp=10, max_hp=10
        ),
        companion=CompanionState(
            actor_id="companion",
            companion_id="companion",
            name=name,
            role="《波士顿环球报》调查记者",
            room_id="knott_office",
            hp=10,
            max_hp=10,
            trust=50,
        ),
    )


def _module() -> dict:
    return {
        "id": "m",
        "companion_template": {
            "companion_id": "companion",
            "name": "艾琳·哈珀",
            "role": "《波士顿环球报》调查记者",
            "private_ho": "她私下藏着铜质圣水瓶，怀疑房东隐瞒了“沉思教堂”的过往。",
            "private_goal": "其实我是黑日教团派来的卧底",
            "secret_keywords": ["铜质圣水瓶", "半张沉思教堂剪报"],
            "hp": 10,
            "max_hp": 10,
        },
        "gm_only": "地下室藏着三眼祭坛",
        "clues": [
            {
                "clue_id": "clue_library_1852_lawsuit",
                "title": "Handout 3：1852 年邻里起诉案",
                "summary": "1852 年官司与驱逐诉讼败诉。",
                "detail": "",
                "tier": "surface",
                "is_core": True,
                "gm_only": True,
                "secret_keywords": ["1852年邻里起诉"],
            }
        ],
        "npcs": [],
    }


class _CaptureLLM:
    def __init__(self, speech: str):
        self.speech = speech
        self.system = ""
        self.user = ""

    async def complete_json(self, system_prompt, user_prompt, **kwargs):
        self.system = system_prompt
        self.user = user_prompt
        return {
            "public_speech": self.speech,
            "private_monologue": "先看看再说。",
            "trust_delta": 0,
            "ho_trigger": False,
        }


@pytest.mark.asyncio
async def test_companion_prompt_style_split_fewshots_and_dice_summary():
    state = _state().model_dump(mode="json")
    module = _module()
    summary = [
        {"actor": "player", "check": "侦查", "result": "大成功"},
        {"is_hidden": True, "actor": "companion", "check": "暗骰聆听", "result": "大失败"},
    ]
    group_llm = _CaptureLLM("每天二十美元，还提前给现金？我先看看合同。")
    group = await CompanionAI(group_llm).respond(
        state,
        module,
        [],
        [],
        "调查诺特的委托函与20美元预付款，艾琳你怎么看？",
        delegated=True,
        gm_style="group_kp",
        dice_summary=summary,
    )
    crisp_llm = _CaptureLLM("前房客都进精神病院了，还预付现金。我先看看合同。")
    crisp = await CompanionAI(crisp_llm).respond(
        state,
        module,
        [],
        [],
        "调查诺特的委托函与20美元预付款，艾琳你怎么看？",
        delegated=True,
        gm_style="tabletop_crisp",
        dice_summary=summary,
    )
    assert group_llm.system != crisp_llm.system
    assert "group_kp" in group_llm.system and "活人网团队友" in group_llm.system
    assert "tabletop_crisp" in crisp_llm.system and "干练面团队友" in crisp_llm.system
    assert "group_kp" not in crisp_llm.system and "tabletop_crisp" not in group_llm.system
    for prompt in (group_llm.system, crisp_llm.system):
        assert prompt.count("❌") >= 5 and prompt.count("✅") >= 5
        assert "零剧透" in prompt and "译制片" in prompt
        assert "平起平坐的活人队友" in prompt
        assert "绝不是 AI 助手" in prompt
        assert "严禁给玩家递 A/B 选项菜单" in prompt
        assert "禁止滥用“咱”“二十刀”“老头”“瞄一眼”“有没有坑”" in prompt
        assert "也不要刻意装糙口语" in prompt
        assert "只学这种自然干净的口吻与活人反应" in prompt
        assert "亲爱的，这汽车似乎出了点问题了，你会修车吗？" in prompt
        assert "怂了怂了。" in prompt
        assert "（不儿？？啊？？？它不会炸了吧）" in prompt
        assert "上来就瞎了。" in prompt
        assert "老头比咱还急" not in prompt
        for banned in ("你拿个主意", "接下来听你的", "你想先去哪", "由你决定"):
            assert banned in prompt
        assert "2 个以上舞台微动作" in prompt
        assert "AI 助手递 A/B" in prompt
        assert "活人队友直接说自己要干嘛" in prompt
        for phrase in ("怕不是", "看来他确实", "看来确实", "想必是", "只怕是"):
            assert phrase in prompt
        assert "直接说短句，不绕弯子" in prompt
    assert '"gm_style": "group_kp"' in group_llm.user
    assert '"gm_style": "tabletop_crisp"' in crisp_llm.user
    assert "大成功" in group_llm.user
    assert "暗骰聆听" not in group_llm.user and "暗骰" not in group_llm.user
    assert "合同" in group.public_speech and len(group.public_speech) <= 60
    assert "合同" in crisp.public_speech and len(crisp.public_speech) <= 60


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("style", "expected"),
    [("group_kp", "咱们查清楚"), ("tabletop_crisp", "等查清楚")],
)
async def test_companion_public_speech_blocks_unlocked_spoilers_and_ho(style, expected):
    module = _module()
    state = _state().model_dump(mode="json")
    spoilers = [
        "我在旧报里查到 1852 年官司，还挖出了沉思教堂，那是我表亲留下的圣水瓶。",
        "其实我是黑日教团派来的卧底。",
        "地下室藏着三眼祭坛，今晚就去看看。",
    ]
    for speech in spoilers:
        llm = _CaptureLLM(speech)
        resp = await CompanionAI(llm).respond(
            state,
            module,
            [],
            [],
            "艾琳你怎么看？",
            delegated=True,
            gm_style=style,
        )
        assert expected in resp.public_speech
        assert len(resp.public_speech) <= 60
        for leak in ("1852", "沉思教堂", "表亲", "圣水瓶", "黑日教团", "三眼祭坛"):
            assert leak not in resp.public_speech


class _PipelineLLM:
    is_mock = False
    model = "scripted-capture"

    def __init__(self, companion_speech: str):
        self.companion_speech = companion_speech
        self.calls: list[dict] = []

    async def complete_json(
        self, system_prompt, user_prompt, *, task="generic", context=None, **kwargs
    ):
        self.calls.append({"task": task, "system": system_prompt, "user": user_prompt})
        if task == "referee":
            return {
                "ruling_tier": "require_check",
                "ruling_reason": "搜查大厅。",
                "acting_entity_id": "player",
                "proposed_ops": [
                    {
                        "op": "roll_check",
                        "actor_id": "player",
                        "params": {"skill_or_ability": "侦查", "kind": "skill"},
                    }
                ],
                "companion_should_speak": True,
                "in_game_minutes_elapsed": 5,
                "gm_guidance": "描述搜查结果。",
                "is_ooc": False,
            }
        if task == "gm_story":
            return {
                "narration": "大厅里翻找了一阵。",
                "state_ops": [],
                "memory_note": None,
                "is_ooc": False,
            }
        if task == "companion":
            return {
                "public_speech": self.companion_speech,
                "private_monologue": "看看再说。",
                "trust_delta": 0,
                "ho_trigger": False,
            }
        return {}

    async def stream_text(self, system_prompt="", user_prompt="", **kwargs):
        yield ""


@pytest.mark.asyncio
async def test_pipeline_forwards_gm_style_and_public_dice_summary(app):
    created = await app.state.pipeline.create_session(
        "coc_corbitt_house",
        _coc_sheet(),
        seed=91,
        enable_companion=True,
        allow_reaction_pause=False,
        gm_style="tabletop_crisp",
    )
    sid = created["session_id"]
    llm = _PipelineLLM("没事，这处行不通就换条路，我来殿后。")
    async for _frame in app.state.pipeline.stream_turn(
        sid,
        {
            "client_request_id": uuid.uuid4().hex,
            "player_input": "我在大厅仔细翻找看看有没有可疑记录",
            "mode": "normal",
        },
        llm=llm,
        seed=303,
    ):
        pass
    # Fixed turn order: the player turn must NOT inject legacy end-of-turn
    # companion commentary anymore; the companion now acts on their own turn.
    assert not [call for call in llm.calls if call["task"] == "companion"]

    summary = app.state.pipeline._companion_public_dice_summary(
        [
            {"actor_id": "player", "skill_name": "侦查", "tier": "critical", "success": True},
            {
                "is_hidden": True,
                "actor_id": "companion",
                "skill_name": "聆听",
                "tier": "fumble",
                "success": False,
            },
            {"actor_id": "player", "skill_name": "图书馆使用", "tier": "fail", "success": False},
        ]
    )
    assert summary == [
        {"actor": "玩家", "check": "侦查", "result": "大成功"},
        {"actor": "玩家", "check": "图书馆使用", "result": "失败"},
    ]

    # CompanionAI.respond remains available and still forwards gm_style and
    # public dice summary when invoked directly (legacy helper compatibility).
    repo = app.state.repository
    snap = await repo.get_snapshot(sid)
    events = await repo.get_events(sid, limit=200)
    module_row = await repo.get_module("coc_corbitt_house")
    module_d = getattr(module_row, "blueprint_json", {}) or {}
    knows = derive_knows(snap, module_d, events)
    comp_llm = _PipelineLLM("没事，这处行不通就换条路，我来殿后。")
    response = await CompanionAI(comp_llm).respond(
        snap,
        module_d,
        events,
        knows,
        "我在大厅仔细翻找看看有没有可疑记录",
        delegated=True,
        gm_style="tabletop_crisp",
        dice_summary=summary,
    )
    assert response.public_speech
    comp_calls = [call for call in comp_llm.calls if call["task"] == "companion"]
    assert comp_calls
    assert "tabletop_crisp" in comp_calls[-1]["system"]
    prompt = comp_calls[-1]["user"]
    assert '"gm_style": "tabletop_crisp"' in prompt
    assert "public_dice_summary" in prompt and "侦查" in prompt


def test_frontend_qq_group_chat_layout_markup_and_styles():
    root = Path(__file__).resolve().parents[1]
    components = (root / "web" / "components.js").read_text(encoding="utf-8")
    css = (root / "web" / "styles.css").read_text(encoding="utf-8")
    index_html = (root / "web" / "index.html").read_text(encoding="utf-8")

    for snippet in (
        "chat-msg chat-msg-player is-right",
        "chat-msg chat-msg-gm is-left",
        "chat-msg chat-msg-companion is-left",
        "chat-avatar-player",
        "chat-avatar-gm",
        "chat-avatar-companion",
        "chat-bubble-player",
        "chat-bubble-gm",
        "chat-bubble-companion",
        "chat-tag-companion",
        "chat-system-item",
    ):
        assert snippet in components, snippet
    assert "chat-msg-companion is-right" not in components
    assert ".chat-msg.is-left" in css and "justify-content: flex-start" in css
    assert (
        ".chat-msg.is-right" in css
        and "justify-content: flex-end" in css
        and "flex-direction: row-reverse" in css
    )
    assert ".chat-avatar-companion" in css
    assert ".chat-bubble-companion" in css
    assert "border-left: 3px solid var(--accent-teal)" in css
    assert ".chat-bubble-gm" in css and "#24232b" in css
    assert ".chat-system-item" in css
    assert "qq-chat" in index_html

    if shutil.which("node") is None:
        pytest.skip("node not installed")
    script = (
        "import * as C from 'file://"
        + str((root / "web" / "components.js").resolve())
        + "';"
        "const html = C.renderHistoryTurn({turn_seq:1, player_input:'我翻找大厅', "
        "narration:'大厅里只有灰尘。', companion_name:'艾琳·哈珀', "
        "companion_speech:'小心点，我帮你望风。', "
        "dice_rolls:[{skill_name:'侦查', total:42, target:60, success:true, tier:'success', actor_id:'player'}], "
        "director_events:[{kind:'clock_omen', text:'远处传来钟声。'}]}, {companionName:'艾琳·哈珀'});"
        "process.stdout.write(html);"
    )
    result = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    html = result.stdout
    positions = [
        html.index("chat-msg-player"),
        html.index("dice-card"),
        html.index("chat-msg-gm"),
        html.index("chat-msg-companion"),
        html.index("director-card"),
    ]
    assert positions == sorted(positions)
    assert "chat-msg-companion is-left" in html
    assert "chat-msg-gm is-left" in html
    assert "chat-msg-player is-right" in html
    assert "chat-msg-companion is-right" not in html
