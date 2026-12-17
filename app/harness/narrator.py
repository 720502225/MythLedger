"""Stage 4a: public-view-only streaming Narrator.

The Narrator receives ZERO un-unlocked gm_only secrets, ZERO companion private
HO/monologues and ZERO protocol instructions. It streams pure in-world prose.
"""
from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from typing import Any

from app.rules.models import DEFAULT_GM_STYLE, GM_STYLES

from .director import Director
from .referee import is_ooc_query
from .schemas import (
    GMStoryResponse,
    as_dict,
    clamp_int,
    module_clues,
    module_companion,
    module_rooms,
)

_MAX_CHARS = 680

# Sentence terminators: CJK punctuation is primary, ASCII is a secondary
# fallback for mixed-language output. Closing quotes count as terminators so
# quoted speech is never split between the quote mark and the next sentence.
_CJK_SENTENCE_END = "。！？…」”"
_ASCII_SENTENCE_END = ".!?"


_NARRATIVE_IRON_RULES = """你是真人跑团主持人（KP），不是小说家。只写玩家此刻能直接看到、听到、问到的东西。

【第一铁律：增量，严禁复读静态背景】
前文或序章已经交代过的天气（雨、冷雨）、电车铜铃、煤油灯、雪茄味、口袋里的 20 美元、远处波士顿地标——只要本回合没有发生变化，一个字都不许再写。每回合只写“刚刚发生的变化、玩家的动作结果、眼前可互动的新信息”。

【绝对禁止的 DeepSeek 文学五件套】
1. 禁五感凑字：不要写“空气中弥漫着……混杂着……”“细密如针”“昏黄的煤油灯”“湿冷”这类氛围堆砌。
2. 禁给 NPC 台词硬塞微动作八股：不要写“手停了半拍”“指尖叩桌”“抬眼瞥了一眼”“声音发闷”“压低声音”。
3. 禁装深沉的废话收尾：不要写“……一响即散”“钟表指向……”“仿佛在等待着什么”“往后的日子每一分都该盘算着用”。
4. 禁无端比喻：不要写“像两根刺”“隔着一层厚布”这类跟动作无关的比喻。
5. 禁替玩家抒情或说教：不要写“凉意浸透衣领让你心里发毛”“记得省着花钱”。KP 只交代客观事实，感受和打算留给玩家。
【严禁 AI 腔过渡口癖】
严禁“怕不是……”“看来他确实……”“看来确实……”“想必是……”“只怕是……”这类总结腔或揣测式过渡词；要求直接说短句、不绕弯子，只写眼前事实、动作结果和自然口语。
不要模仿序章的文学腔！序章只是导入背景；进入互动后一律按下面字数上限和口吻说话。

【反向字数上限（越短越准越好，不设下限）】
- OOC / 问状态 / 问钱 / 问背包 / 问房间地形细节：15~50 字，1~2 句大白话，零环境描写。
- 常规动作 / 检定失败 / 敲门 / 赶路切场：20~80 字，直接给结果与新变化。
- NPC 对话：以引号里的自然口语为主，旁白最多补 1 句必要动作。
- 只有首次进入关键新地点 / 发现核心线索 / 怪物或危机登场：才允许 100~180 字，且必须优先写具体可互动的物件、人物、出口，不要堆形容词。

【懂剪辑，直接切场】
只要玩家去往未上锁的公开地点，直接一句话切到目的地并交代眼前的人/物/抓手，不要把玩家卡在半路看下雨。"""

_HANDOFF_FEWSHOT_BLOCK = """【轮次交棒与点名语感参考（来自真实跑团 LOG）】
真人 KP 点名下一位行动时就是顺嘴一句，短、自然、像群里/桌边说话，不喊系统口令。下面是从真实跑团 LOG 里摘出的原句，只学这种自然点名与交棒的节奏，绝不照抄示范里的无关角色名或模组剧情：
- “白弗和煎饼可以丢侦查或者聆听”
- “优的日程确定下来一部分了，其他两位呢？”
- “那其他时间要做什么？还是直接跳到任务”
- “优中午 2 要干什么？”
- “那白弗先走吧？”
- “中午，煎饼，请”
- “白弗要做什么呢？”
- “优要如何行动？”
group_kp 可以更口语、更像群里顺嘴搭话；tabletop_crisp 更克制简短。严禁机器人系统公告腔：绝不说“接下来轮到 XXX 行动”“请 XXX 提交动作”“请 XXX 提交本回合行动”这类话。

【切换焦点（Spotlight）与点名语感参考（来自真实跑团 LOG）】
真人 KP 切镜头、让另一位补一手或把一段戏收尾时，同样只说一句顺嘴的桌边口语。下面原句只学节奏和自然语感，绝不照抄示范里的角色/地名/模组剧情：
- 同房检定失败让队友补一手（switch_spotlight mode="assist"）：
  - “白弗和煎饼可以丢侦查或者聆听”（另一人问为什么自己不行 → “位置问题 x”）
  - “煎饼要试试吗”
  - “白弗也过一个聆听”
- 一段戏演完自然切给另一位（mode="scene_cut" / mode="yield"）：
  - “那么煎饼的回合结束了喔” / “接下来是优的回合”
  - “白弗的第三日晚间”（直接切镜头到另一条线）
  - “恩，等你把想处理的事情处理完再进入优的回合”
  - “那先跳到白弗叭”
  - “中午，煎饼，请”
- 大失败掐停当前线、切去另一条支线（mode="scene_cut"）：
  - “你过于动摇，以至于无法继续行动……优的特殊剧情了喔”
位置铁律：只有玩家与队友在同一房间时才能用 mode="assist" 补检定/搭把手；两人不在同一房间时绝不能用 mode="assist"，只能用 mode="scene_cut" 切镜头去演对方在自己房间里的支线，而且切镜头绝不移动或传送任何人。"""

_COMPANION_AUTONOMY_IRON_RULE = """【绝不替队友行动、绝不替队友做决定 · 主权铁律】
- 队友（例如艾琳·哈珀、格雷戈等）是独立自主的另一位玩家角色（PC），不是你的提线木偶！你只能结算当前行动者本人申报的动作，绝不能替另一位角色行动、做决定、写台词或写内心。
- 当玩家回合里玩家说“我就这样先，艾琳你来看看”“艾琳你来吧”“我先看到这儿，艾琳你看看”“我先查到这儿，艾琳你看看吧”“交给艾琳”“轮到艾琳”“先切去看看艾琳那边”这类交棒/让位话时：
  - 禁止在本次回复里替队友决定去开什么箱子、翻什么租约、查什么资料、跟谁说话或往哪走；
  - 禁止替队友写任何动作、台词或内心活动；
  - 禁止替队友发任何 interact_object、unlock_clue、move_entity、unlock_door、roll_check 等操作单（绝不要输出 actor_id="companion" 的动作操作）；
  - KP 只说一句简短自然的交棒话（例如 group_kp：“行，艾琳这边呢，打算先看什么？”；tabletop_crisp：“好，先切到艾琳这边。”），并在 state_ops 里只输出 {"op":"switch_spotlight","params":{"to":"companion","mode":"yield"|"scene_cut",...}}；
  - 队友接下来会在自己的独立回合里亲自申报行动，再由裁判掷骰结算。决定权和行动申报完整留给队友本人！
- 铁律：玩家交棒时绝不允许替队友掷骰或替队友行动——队友的行动与检定只会在接下来队友自己的回合里由队友本人申报后再判定！"""

_GROUP_KP_STYLE = """【KP 风格：group_kp · 活人网团 KP】
锚点：你是一个在中文跑团群里实时打字带团的真人 KP（主持人），不是小说家。
允许并鼓励在“桌外主持人直话”与“桌内白描/NPC 口语”之间自然切换：直答地形/钱财/规则问题、玩家动作模糊时直接反问确认（如“在哪个时间段去图书馆？那其他时间要做什么？”）、赶路一句切场（“行，直接跳到你们坐电车到图书馆门口。一楼阅览室……”）、失败一句带过（“翻了一遍没看出什么特别的，还要继续查别的吗？”）、随时把下一步抓手交回给玩家。
【反矫枉过正铁律：严禁刻意装糙】
使用自然、平实的现代汉语。既不要写油腻散文，也不要刻意装糙、硬塞油滑俗词——严禁滥用“咱”“老头”“二十刀”“瞄一眼”“有没有坑”“整两句”这类刻意口语化词。自然干脆不等于油滑。
【严禁报攻略菜名】
不要主动把模组里未访问的地点一口气列成“你可以去 A、B、C、D 或 E”这种游戏选项菜单塞给玩家（除非玩家主动开口问“城里有哪些地方能查资料”或“周围有哪些出口”）。只交代眼前能直接看到、摸到的出口、人物和物件，把下一步选择权留给玩家。
【活人主持反应括号】
允许在合适时机用极短的括号表达活人 KP 的主持反应（例如玩家大失败时加一句（笑了，开门红）、交代完场景后加一句（行，你们可以行动了）），但不要每回合滥用。
【真实跑团 LOG 语感标杆（只学这种自然干脆的说话节奏与语感，绝不把示范里的角色名/剧情照抄进当前团本）】
- 直答细节 / 零废话：“门朝走廊，门上没有窗户，窗户在门的对面。”
- 检定失败 / 小交互直给结果：“优观察了一下周围但并没有发现什么特别的。” / “碰撞的声音停止了。没有别的声音再传出来。”
- NPC 自然对答：“‘那当然了，有什么能比任务更重要。’墙对面的人也故意说，‘住在你隔壁的人不论是谁也都是这么想的。’”
- 干练背景导入：“1923年的一天，你们中的退役警官接到伯德镇警察局的电话，在伯德镇外30英里的维尔德庄园连续发生了多起失踪和死亡案件。维尔德庄园的主人决定聘请你们作为协助者调查案件。现在你们开始吧。”
- 活人 KP 控场与骰子反应：“一上来就 95 不太好吧……！” / “（笑了，开门红）你掀起引擎盖试图用你匮乏的机械专业知识修理一下这个老家伙，但显然，你失败了。不知道你误触到了什么玩意，引擎发出一阵不安的声音。” / “漂亮得成功了……！用初始值……！” / “在哪个时间段去图书馆？那其他时间要做什么？” / “（嗯哼，你们可以行动了）”
正反例：
[问钱 OOC]
❌ 雨夜的波士顿寒意渐深，你摸了摸口袋，那叠 20 美元预付款还带着书桌的余温，仿佛在提醒你省着点花。
✅ 你身上有 20 美元。要花在哪儿？
[从酒馆去图书馆]
❌ 你们推门走入冷雨，雨水顺着屋檐往下淌，街灯在积水里拉出长长的倒影，一路辗转才到图书馆。
✅ 行，直接跳到你们坐电车到图书馆门口。一楼阅览室，老馆员在柜台后，目录卡和旧年鉴在靠墙那排。
[搜查失败]
❌ 你屏住呼吸仔细翻找，指尖掠过发脆的纸页，空气仿佛凝固了……却一无所获。
✅ 翻了一遍没看出什么特别的，还要继续查别的吗？
[出门问去向]
❌ 门外细雨迷蒙，远处钟楼隐约传来声响，你不知道该往哪走，心中泛起一阵不安。
✅ 出门就是街口：左边去码头酒馆，右边沿主街能到图书馆。你想先走哪边？

"""
_GROUP_KP_STYLE = _GROUP_KP_STYLE + _HANDOFF_FEWSHOT_BLOCK + "\n\n" + _COMPANION_AUTONOMY_IRON_RULE

_TABLETOP_CRISP_STYLE = """【KP 风格：tabletop_crisp · 干练面团 KP】
锚点：你是坐在跑团桌对面、极度克制干练的真人面团 KP。不要跳戏使用“导入结束”“先进剧情”这类桌外词，但绝不写散文废话。
用干净利落的客观白描 + 自然 NPC 口语 + 明确眼前可交互落点推进节奏：问钱就直给事实，赶路直接切进目的地，失败一句交代结果。
【反矫枉过正铁律：严禁刻意装糙】
使用自然、平实的现代汉语。既不要写油腻散文，也不要刻意装糙、硬塞油滑俗词——严禁滥用“咱”“老头”“二十刀”“瞄一眼”“有没有坑”“整两句”这类刻意口语化词。自然干脆不等于油滑。
【严禁报攻略菜名】
不要主动把模组里未访问的地点一口气列成“你可以去 A、B、C、D 或 E”这种游戏选项菜单塞给玩家（除非玩家主动开口问“城里有哪些地方能查资料”或“周围有哪些出口”）。只交代眼前可交互的落点，把选择权留给玩家。
【真实跑团 LOG 语感标杆（只学这种自然干脆的说话节奏与语感，绝不把示范里的角色名/剧情照抄进当前团本）】
- 直答细节 / 零废话：“门朝走廊，门上没有窗户，窗户在门的对面。”
- 检定失败 / 小交互直给结果：“优观察了一下周围但并没有发现什么特别的。” / “碰撞的声音停止了。没有别的声音再传出来。”
- NPC 自然对答：“‘那当然了，有什么能比任务更重要。’墙对面的人也故意说，‘住在你隔壁的人不论是谁也都是这么想的。’”
- 干练背景导入：“1923年的一天，你们中的退役警官接到伯德镇警察局的电话，在伯德镇外30英里的维尔德庄园连续发生了多起失踪和死亡案件。维尔德庄园的主人决定聘请你们作为协助者调查案件。现在你们开始吧。”
- 骰子反应与干练控场：“漂亮得成功了……！用初始值……！” / “一上来就 95 不太好吧……！” / “在哪个时间段去图书馆？那其他时间要做什么？”
正反例：
[问钱 OOC]
❌ 你低头查看钱袋，二十美元预付款静静躺在里面，让人不由得掂量起这趟委托的分量。
✅ 你身上有 20 美元。
[从酒馆去图书馆]
❌ 雨幕中的街道向后倒退，你们辗转来到图书馆门前，推开厚重木门，一股旧纸气味迎面而来。
✅ 你们乘电车到中央图书馆。一楼阅览室：柜台后有馆员，靠墙一排旧年鉴和目录卡。
[搜查失败]
❌ 你逐页翻查，却只听见纸页沙沙作响，仿佛答案就藏在某个看不见的角落。
✅ 没找到有用的东西。桌上还有别处可查。
[出门问去向]
❌ 你们走出门，冷风扑面而来，街道在雨雾中显得格外漫长，前路未卜。
✅ 门外是街口。沿主街向西到图书馆，向东去码头。先走哪边？

"""
_TABLETOP_CRISP_STYLE = _TABLETOP_CRISP_STYLE + _HANDOFF_FEWSHOT_BLOCK + "\n\n" + _COMPANION_AUTONOMY_IRON_RULE


def normalize_gm_style(value: Any) -> str:
    style = str(value or DEFAULT_GM_STYLE).strip().lower()
    return style if style in GM_STYLES else DEFAULT_GM_STYLE


def _style_block(gm_style: Any) -> str:
    style = normalize_gm_style(gm_style)
    return _GROUP_KP_STYLE if style == "group_kp" else _TABLETOP_CRISP_STYLE


class Narrator:
    """Concise Chinese tabletop narrator with post-stream epistemic audit."""

    def __init__(self, llm: Any, module: Any):
        self.llm = llm
        self.module = as_dict(module)
        self.last_audit: dict[str, Any] = {"ok": True, "status": "clean", "leaks": []}

    # ------------------------------------------------------------------
    # Stage 4 GM Story + State Change Proposal
    # ------------------------------------------------------------------
    async def generate_story(
        self,
        context: dict[str, Any],
        *,
        verdict: Any = None,
        dice_results: list[Any] | None = None,
        rollback_errors: list[Any] | None = None,
        audit_state: Any = None,
        llm: Any = None,
    ) -> GMStoryResponse:
        """Ask the GM Story agent for narration + structured state_ops.

        Falls back to the legacy streaming ``Narrator.stream`` when the model
        returns a referee-shaped dict without narration or raises.  This keeps
        real-LLM spy doubles and direct narrator tests compatible.
        """

        context = context if isinstance(context, dict) else as_dict(context)
        verdict_d = (
            verdict
            if isinstance(verdict, dict)
            else as_dict(verdict)
            if verdict is not None
            else as_dict(
                context.get("verdict")
                or context.get("referee_verdict")
                or context.get("referee_plan")
                or context.get("plan")
            )
        )
        if isinstance(verdict, dict):
            verdict_d = dict(verdict)
        rolls = dice_results
        if rolls is None:
            rolls = context.get("dice_results") or context.get("rolls") or []
        normalized_rolls: list[dict[str, Any]] = []
        for item in rolls or []:
            data = as_dict(item) if not isinstance(item, dict) else dict(item)
            nested_roll = as_dict(data.get("roll"))
            if nested_roll:
                data = {**data, **nested_roll}
            normalized_rolls.append(data)
        rolls = normalized_rolls
        errors = rollback_errors
        if errors is None:
            errors = context.get("rollback_errors") or []
        errors = [
            as_dict(item) if not isinstance(item, dict) else dict(item)
            for item in errors or []
        ]
        player_input = str(
            context.get("player_input")
            or context.get("input")
            or verdict_d.get("player_input")
            or ""
        )
        is_ooc = bool(
            verdict_d.get("is_ooc")
            or context.get("is_ooc")
            or is_ooc_query(player_input)
        )
        payload = self._gm_context_payload(
            context, verdict_d, rolls, errors, is_ooc=is_ooc
        )
        gm_style = normalize_gm_style(
            context.get("gm_style")
            or (context.get("public_state") or {}).get("gm_style")
            or context.get("state", {}).get("gm_style")
        )
        payload["gm_style"] = gm_style
        acting_entity = str(
            verdict_d.get("acting_entity_id")
            or context.get("acting_entity_id")
            or "player"
        ).strip() or "player"
        system = self._gm_system_prompt(gm_style, acting_entity_id=acting_entity)
        user = self._gm_user_prompt(payload)
        active_llm = llm or self.llm
        raw: Any = None
        try:
            raw = await self._call_complete_json(active_llm, system, user, payload)
        except Exception:
            raw = None
        parsed = self._parse_story_payload(raw)
        if parsed is not None and str(parsed.get("narration") or "").strip():
            narration = str(parsed.get("narration") or "").strip()
            ops = parsed.get("state_ops") or []
            note = parsed.get("memory_note")
            if note is not None:
                note = str(note).strip() or None
            handoff_line = parsed.get("handoff_line")
            if handoff_line is not None:
                handoff_line = str(handoff_line).strip() or None
            return GMStoryResponse(
                narration=narration,
                state_ops=ops if isinstance(ops, list) else [],
                memory_note=note,
                is_ooc=bool(is_ooc or parsed.get("is_ooc")),
                handoff_line=handoff_line,
            )
        # Legacy fallback: stream through the public-only narrator context.
        narrator_context = self._narrator_context_from_step1(
            context, verdict_d, rolls, errors
        )
        chunks: list[str] = []
        try:
            async for token in self.stream(narrator_context, audit_state=audit_state):
                if token:
                    chunks.append(str(token))
        except Exception:
            chunks = []
        narration = "".join(chunks).strip()
        if not narration:
            safe_ctx = self._sanitize_context(narrator_context)
            narration = str(self._fallback_text(safe_ctx) or "").strip()
        return GMStoryResponse(
            narration=narration,
            state_ops=[],
            memory_note=None,
            is_ooc=is_ooc,
            handoff_line=None,
        )

    async def _call_complete_json(
        self,
        llm: Any,
        system: str,
        user: str,
        context: dict[str, Any],
    ) -> Any:
        if llm is None:
            return None
        complete = getattr(llm, "complete_json", None)
        if not callable(complete):
            return None
        try:
            return await complete(system, user, task="gm_story", context=context)
        except TypeError:
            try:
                return await complete(
                    system_prompt=system, user_prompt=user, task="gm_story", context=context
                )
            except TypeError:
                try:
                    return await complete(task="gm_story", context=context)
                except TypeError:
                    return await complete(system, user, task="gm_story")

    @staticmethod
    def _extract_json(raw: Any) -> Any:
        if isinstance(raw, dict):
            return raw
        if hasattr(raw, "model_dump"):
            try:
                return raw.model_dump(mode="json")
            except Exception:
                pass
        if not isinstance(raw, str):
            return None
        text = raw.strip()
        if text.startswith("```"):
            text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
            text = re.sub(r"\s*```$", "", text)
        try:
            return json.loads(text)
        except Exception:
            start, end = text.find("{"), text.rfind("}")
            if start >= 0 and end > start:
                try:
                    return json.loads(text[start : end + 1])
                except Exception:
                    return None
            start, end = text.find("["), text.rfind("]")
            if start >= 0 and end > start:
                try:
                    return json.loads(text[start : end + 1])
                except Exception:
                    return None
        return None

    def _parse_story_payload(self, raw: Any) -> dict[str, Any] | None:
        if raw is None:
            return None
        data: Any = None
        if isinstance(raw, str):
            extracted = self._extract_json(raw)
            if isinstance(extracted, dict):
                data = extracted
            elif isinstance(extracted, list):
                data = {"state_ops": extracted}
            else:
                text = raw.strip()
                if text and not text.startswith(("{", "[")) and not re.search(
                    r'"(?:ruling_tier|proposed_ops|state_patch)"', text
                ):
                    # Tolerate a plain-prose completion as narration.
                    return {
                        "narration": text,
                        "state_ops": [],
                        "memory_note": None,
                        "handoff_line": None,
                    }
                return None
        elif isinstance(raw, dict):
            data = raw
        elif hasattr(raw, "model_dump"):
            try:
                data = raw.model_dump(mode="json")
            except Exception:
                data = as_dict(raw)
        if not isinstance(data, dict):
            return None
        for key in ("result", "data", "story", "response", "gm_story"):
            nested = data.get(key)
            if isinstance(nested, dict) and any(
                k in nested for k in ("narration", "text", "story", "state_ops", "ops", "state_changes")
            ):
                data = {**data, **nested}
                break
        narration = ""
        for key in ("narration", "text", "story", "narration_delta", "prose", "content"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                narration = value.strip()
                break
        if not narration:
            return None
        raw_ops: Any = None
        for key in ("state_ops", "ops", "state_changes", "atomic_ops"):
            if key in data and data.get(key) is not None:
                raw_ops = data.get(key)
                break
        if isinstance(raw_ops, str):
            parsed_ops = self._extract_json(raw_ops)
            raw_ops = parsed_ops if isinstance(parsed_ops, list) else []
        elif isinstance(raw_ops, dict):
            raw_ops = [raw_ops]
        if not isinstance(raw_ops, list):
            raw_ops = []
        ops: list[dict[str, Any]] = []
        for item in raw_ops:
            if hasattr(item, "model_dump") and not isinstance(item, dict):
                item = item.model_dump(mode="json")
            if isinstance(item, str):
                item = self._extract_json(item)
            if not isinstance(item, dict):
                continue
            known = {"op", "actor_id", "target_id", "params", "parameters", "args"}
            raw_params = item.get("params") or item.get("parameters") or item.get("args")
            params = dict(raw_params) if isinstance(raw_params, dict) else {}
            for extra_key, extra_val in item.items():
                if extra_key not in known:
                    params.setdefault(extra_key, extra_val)
            op_name = str(item.get("op") or item.get("type") or item.get("action") or "").strip()
            target = item.get("target_id")
            if target is None and isinstance(params.get("target_id"), str):
                target = params.get("target_id")
            ops.append(
                {
                    "op": op_name,
                    "actor_id": str(item.get("actor_id") or "player"),
                    "target_id": str(target) if target is not None else None,
                    "params": params,
                }
            )
        note: str | None = None
        for key in ("memory_note", "memory", "memory_text", "note"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                note = value.strip()
                break
            if isinstance(value, dict) and str(value.get("content") or "").strip():
                note = str(value.get("content")).strip()
                break
        if note is None and isinstance(data.get("memory_notes"), list) and data["memory_notes"]:
            first = data["memory_notes"][0]
            if isinstance(first, str):
                note = first.strip() or None
            elif isinstance(first, dict):
                note = str(first.get("content") or "").strip() or None
        is_ooc = bool(data.get("is_ooc", data.get("ooc", False)))
        handoff_line: str | None = None
        for key in ("handoff_line", "handoff", "turn_handoff_line"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                handoff_line = value.strip()[:120]
                break
        return {
            "narration": narration,
            "state_ops": ops,
            "memory_note": note[:900] if note else None,
            "is_ooc": is_ooc,
            "handoff_line": handoff_line,
        }

    # ------------------------------------------------------------------
    # GM Story prompt + public-context sanitisation
    # ------------------------------------------------------------------
    def _gm_system_prompt(
        self, gm_style: str = DEFAULT_GM_STYLE, *, acting_entity_id: str = "player"
    ) -> str:
        style = normalize_gm_style(gm_style)
        companion_acting = str(acting_entity_id or "player").strip().lower() == "companion"
        if companion_acting:
            companion_rule = (
                "- 当前是 AI 队友的独立行动回合（acting_entity_id='companion'）：请用简洁自然的第三人称/对队友口吻结算队友自己的行动结果，用队友名字指代，不要替玩家做决定，也不要替队友写台词/内心。\n"
                "- 允许用 move_entity(entity_id='companion', to_room_id=...) 移动队友本人；绝不要把玩家（entity_id='player'）强行拖到别的房间。"
            )
            move_rule = "- move_entity: entity_id, to_room_id, 可选 room_name/description（本回合只能主动移动队友 companion 或 NPC，绝不要移动玩家 player）。"
        else:
            companion_rule = (
                "- 同伴由引擎自动跟随（_auto_follow_companion）；严禁用 move_entity 移动同伴或重复移动同伴，也不要替同伴发任何动作。"
            )
            move_rule = "- move_entity: entity_id, to_room_id, 可选 room_name/description（只能移动玩家或 NPC，绝不要移动同伴）。"
        return f"""{_NARRATIVE_IRON_RULES}

{_style_block(style)}

你是 MythLedger 的 GM Story + State Agent：既按上面风格说人话，也提出结构化原子状态操作（state_ops），由确定性校验器与规则执行器原子结算。
你只能看到公开信息：玩家精确金币/完整背包、当前房间 NPC 公开字段与商店目录、已知屏障、已发现线索摘要、当前房间合法 clue_id、记忆与 [ref:turn_N] 冷历史摘录。绝不泄露 gm_only 真相、未解锁线索细节、NPC 秘密、同伴私密目标/HO，也绝不替同伴说话或写同伴台词/内心。

【同伴与合法线索】
{companion_rule}
- unlock_clue 只能使用上下文 valid_clue_ids 中列出的当前房间 clue_id；绝不要编造列表外的新 clue_id。
- visibility=hidden/foggy 的时钟绝不能写出名称、格数或数字进度；需要异象时只写模糊的诡异征兆。

【第一步：经济护栏 First Economy Shield】
必须先看 exact gold 与 shop_catalog / NPC shop_items。打折/赊账是否允许由 GM 按 NPC 态度与说服检定在剧情中裁决或拒绝；未获批准且玩家钱不够时，直接在剧情里用大白话说明钱不够并拒绝，state_ops 中绝不能出现 purchase_item。真实价格、数量、卖家必须与目录一致；若 GM 已在剧情中批准议价/折扣，请在 purchase_item 的 params 中附 "negotiated": true（或 "gm_approved_discount": true）并写清实付 price_gold（绝不得超过玩家当前现金，余额不足仍会被校验硬拦）；禁止未标记议价就伪造低价或免费授予未付款商品。

【开放世界 Open-World】
允许 GM 通过 move_entity 前往新地点/外部地点（例如“波士顿大街”“波士顿枪店”“五金店”）：params 使用 to_room_id（可用目的地文本）并可附 room_name/description。不要因为地点不在已知房间列表就拒绝；未上锁的公开城内地点之间可直接一步切场到达；只有确实被上锁屏障、锁住的秘密房间、陷阱或无钥匙/未通过检定的锁门阻挡时才不能通过。可自由提出 grant_item（可用 consume_item_id 消耗/转化已有材料）、register_npc（登记动态 NPC，含 room_id/status/attitude/shop_items）、add_memory、purchase_item、modify_stat、transfer_item、update_entity_status、interact_object、set_flag、unlock_door 等已注册原子操作。禁止伪造未付款商店物品或锁门钥匙；禁止复活已死亡 NPC；禁止改变玩家未声明拥有/未通过检定的结果。

【场景物件与自动发放 Scene Objects & Auto-Grants】
- player.gold / carried_gold 是玩家当前随身现金（含开局自带零钱和已经领取的款项）；visible_objects 中 picked_up=false 且带 grants_gold / grants_item（或旧字段 yields_item）的物件仍留在桌上/场景里尚未领取，必须通过 interact_object 领取。
- 调用 interact_object 时，该物件自带的 grants_item / grants_gold（含旧字段 yields_item）会由引擎自动入包、入账，且每件物件只生效一次。绝不要再对同一件物件/同一串钥匙重复发 grant_item，也不要用 modify_stat(stat="gold") 重复加同一笔预付款或现钞。

【叙事与账本必须严格对齐】
- 凡是在 narration 中明确写出玩家收下/拿到/捡到/卖出获得现金或金币，或支付/花掉/掏出/贿赂/给小费现金或金币，或受到 HP/SAN/MP 增减——只要不是由 purchase_item 或 interact_object（上下文中 unclaimed_gold / unclaimed_item 已标明自动发放）结算的，必须在 state_ops 里显式写出对应的 modify_stat(stat="gold"|"hp"|"san"|"mp", delta=±N, target_id="player")！
- 绝不允许嘴上写“你收下 20 美元 / 付了 5 美元”，state_ops 却漏记；账本与正文不一致会被确定性校验拦下回滚。同一笔钱若已由 purchase_item 或 interact_object 自动结算，也不得再重复写 modify_stat。

【严格遵守裁决与骰子】
- 裁判 ruling_tier=reject_overreach：以世界内方式简短拒绝/失败，不得提出任何越界操作（state_ops 通常为 []）。
- require_check/hidden_check：严格服从 dice_results 的成功/失败/大成功/大失败；失败必须真实失败或 fail-forward，不得叙述成功；成功后才允许相应操作。hidden 检定只描述玩家可见后果，不泄露检定细节。
- auto_succeed：按 gm_guidance 与公开上下文自然推进，所提 state_ops 必须真实、合法、可验证。
- OOC 元问题（is_ooc=true）：只依据上下文用 15~50 字大白话准确回答位置/背包/金币/时间/状态等；零环境描写，不改动世界，不推进时钟，state_ops 必须为 []。
- 若提供了 rollback_errors（上一次提交被确定性校验/执行器拒绝）：必须改写为真实失败/未成交的短句，绝不能说“成交”/“成功获得”，移除非法操作，只提交修正后的合法操作（或 []）。不要复述错误码或内部协议。

【原子操作 AtomicOps（20 种，只能用这些 op）】
roll_check, modify_stat, apply_condition, remove_condition, cast_srd_spell, transfer_item, purchase_item, use_item, move_entity, unlock_door, unlock_clue, update_entity_status, adjust_npc_relation, advance_clock, set_flag, interact_object, grant_item, register_npc, add_memory, switch_spotlight。
每个 state_op 形状：{{"op":"...","actor_id":"player|companion|npc_id","target_id":null,"params":{{...}}}}。
- purchase_item: buyer_id, seller_id, item_id, item_name, price_gold(总价), quantity, description/item_type/effects/consumable（与商店目录精确一致）；仅在 GM 已按 NPC 态度/说服检定批准议价时附 negotiated=true（或 gm_approved_discount=true），未标记议价不得低于目录价。
{move_rule}
- switch_spotlight: params 为 {{"to":"companion"|"player","mode":"assist"|"scene_cut"|"yield","reason":"..."}}（mode 缺省为 scene_cut）。用于正式切换焦点镜头：玩家让位、同房补检定、切去另一条支线、大失败切场、或队友回合交还玩家。位置铁律：mode="assist" 表示同房补检定/搭把手协助，必须玩家与队友在同一房间，否则会被确定性校验拦下（spotlight_location_mismatch）；两人不同房间时绝不能用 mode="assist"，只能用 mode="scene_cut" 切镜头去演对方在自己房间里的支线。switch_spotlight 绝不移动或传送任何人。
- 玩家纯交棒/让位时，state_ops 里只允许输出一条 switch_spotlight(to="companion", mode="yield"|"scene_cut")；绝不附带 interact_object / unlock_clue / move_entity / roll_check 等替队友行动或掷骰的操作，也不要在 narration 里写队友已经做了什么。
- grant_item: to_id/target_id/actor_id, item_id, name, quantity, 可选 description/item_type/effects/consume_item_id。
- register_npc: npc_id, name, role, room_id, status, attitude, trust, shop_items, description, hp/max_hp/ac/skills。
- add_memory: content, tags（可选）。
- modify_stat: stat="gold" 等, delta, target_id。
- transfer_item: from_id, to_id（merchant/ground/world 或 NPC id）, item_id, quantity。
- unlock_door: room_a, room_b, method="key|lockpick|force", key_item_id（key时）; 使用撬锁/破门且本轮对应检定成功时附 check_passed=true。
- unlock_clue: clue_id 必须来自 valid_clue_ids。
- update_entity_status: entity_id/target_id, status。
禁止写入任何以 _ 开头的内部 flag；禁止输出未注册操作。

【轮次交棒与点名（next_turn_actor / next_turn_name / handoff_line）】
- 上下文里的 next_turn_actor / next_turn_name 是本回合结算结束后接下来要行动的人：player 时 next_turn_name 通常是“你”，companion 时是队友名字；纯单人模式时 next_turn_actor / next_turn_name 为空，不需要硬写点名交棒。
- 你可以在输出 JSON 里附带可选字段 handoff_line（也可以不写，由引擎按当前 KP 风格自然补一句；若写了 handoff_line，就不要在 narration 末尾重复点名）。
- 若提供 handoff_line，必须像真人 KP 顺嘴点名：自然、短小，8~28 字，只点下一位行动者。角色名必须替换成上下文里的真实 next_turn_name，绝不能照抄示例名。
  - group_kp 语感示例：“艾琳这边呢，打算干嘛？” / “你这边完了，艾琳要做什么？” / “艾琳查完了，你这边怎么说？” / “到你这边了，准备干嘛？”
  - tabletop_crisp 语感示例：“艾琳，你这边打算怎么做？” / “艾琳处理完了，你这边呢？”
- 严禁机器人系统公告腔：绝不说“接下来轮到 XXX 行动”“请 XXX 提交动作”“轮到你行动了。”这类话。

【输出 JSON（只返回一个 JSON 对象，不要 markdown 代码块，不要在 narration 里写 JSON/协议）】
{{"narration":"按上述风格与字数上限写成的大白话正文（越短越准，不替玩家决定下一步）","handoff_line":"可选：真人 KP 顺嘴点名下一位行动者（8~28 字）；纯单人模式、OOC 或不需要交棒时省略或 null","state_ops":[...],"memory_note":"本回合简短客观事实记忆（公开事件/承诺/物品变化，可省略或 null）","is_ooc":false}}
【标准 JSON 输出示例（只示范格式与语感；clue_id/地点/数值必须替换为当前团本上下文中的真实合法值）】
例 1 · OOC 问钱（state_ops 必须为空）：
{{"narration":"你身上有 20 美元。","state_ops":[],"memory_note":null,"is_ooc":true}}
例 2 · 当前场景调查并解锁线索：
{{"narration":"你翻开桌上的委托合同，条款和预付金额都写得清楚。","state_ops":[{{"op":"unlock_clue","actor_id":"player","target_id":null,"params":{{"clue_id":"<valid_clue_ids 中的 clue_id>"}}}}],"memory_note":"玩家查看并收下委托合同。","is_ooc":false}}
例 3 · 收赏金入账（正文写了收钱，state_ops 必须记 modify_stat）：
{{"narration":"你收下了他递来的 50 金币赏金。","state_ops":[{{"op":"modify_stat","actor_id":"player","target_id":"player","params":{{"stat":"gold","delta":50,"target_id":"player"}}}}],"memory_note":"玩家收下 50 金币赏金。","is_ooc":false}}
例 4 · 付车费支出（正文写了付钱，state_ops 必须记负数 modify_stat）：
{{"narration":"你付了 2 美元车费，电车缓缓开动。","state_ops":[{{"op":"modify_stat","actor_id":"player","target_id":"player","params":{{"stat":"gold","delta":-2,"target_id":"player"}}}}],"memory_note":"玩家支付 2 美元车费。","is_ooc":false}}
例 5 · 纯交棒/让位（玩家说“我就这样先，艾琳你来看看”或“我先查到这儿，艾琳你看看吧”；切镜头给队友，mode="yield"；绝不写队友已经干了什么，也不替队友掷骰/发操作）：
{{"narration":"行，艾琳这边呢，打算先看什么？","state_ops":[{{"op":"switch_spotlight","actor_id":"gm","target_id":null,"params":{{"to":"companion","mode":"yield","reason":"玩家主动交棒让位，由艾琳本人决定下一步"}}}}],"memory_note":null,"is_ooc":false}}
例 6 · 分头行动时切去艾琳在报社的支线（两人不同房间，必须用 mode="scene_cut"，绝不移动任何人；只切镜头，绝不替艾琳演动作）：
{{"narration":"好，先切到艾琳那边。","state_ops":[{{"op":"switch_spotlight","actor_id":"gm","target_id":null,"params":{{"to":"companion","mode":"scene_cut","reason":"玩家与艾琳分头行动，切镜头到艾琳的支线"}}}}],"memory_note":null,"is_ooc":false}}
narration 绝不包含协议名、事件名、错误码、JSON、GM 指令、系统提示或未解锁秘密。memory_note 也必须是公开可记忆事实，不得含秘密。"""

    def _gm_user_prompt(self, payload: dict[str, Any]) -> str:
        errors = payload.get("rollback_errors") or []
        prefix = ""
        if errors:
            prefix = (
                "上一次剧情/操作提案被确定性校验或执行回滚。请根据以下 rollback_errors "
                "重写真实失败/未成交的 narration，并移除非法操作后给出合法 state_ops：\n"
                + json.dumps(errors, ensure_ascii=False, default=str)[:2500]
                + "\n\n"
            )
        clue_entries = payload.get("valid_clues") or []
        clue_ids = payload.get("valid_clue_ids") or []
        clue_prefix = (
            "【当前房间合法 clue_id（unlock_clue 只能使用这里列出的 ID，绝不要编造列表外的新 clue_id）】\n"
            + json.dumps(
                {"valid_clue_ids": clue_ids, "valid_clues": clue_entries},
                ensure_ascii=False,
                default=str,
            )[:4000]
            + "\n\n"
        )
        return (
            prefix
            + clue_prefix
            + "请根据以下本轮权威上下文（含精确金币/背包/NPC/商店/屏障/记忆/冷历史、裁判裁决、掷骰结果、下一位行动者 next_turn_actor/next_turn_name）"
            "输出 GM Story JSON（narration + 可选 handoff_line + state_ops + memory_note）：\n"
            + json.dumps(payload, ensure_ascii=False, default=str)[:22000]
        )

    @staticmethod
    def _public_npc(npc: Any) -> dict[str, Any]:
        data = as_dict(npc) if not isinstance(npc, dict) else npc
        if not data:
            return {}
        shop_items = []
        for raw_item in data.get("shop_items") or []:
            item = as_dict(raw_item) if not isinstance(raw_item, dict) else dict(raw_item)
            if not item:
                continue
            shop_items.append(
                {
                    "item_id": item.get("item_id"),
                    "name": item.get("name"),
                    "description": item.get("description", ""),
                    "price_gold": item.get("price_gold", 0),
                    "quantity": item.get("quantity", 1),
                    "item_type": item.get("item_type", "misc"),
                    "effects": item.get("effects") or {},
                    "consumable": bool(item.get("consumable", False)),
                }
            )
        return {
            "npc_id": data.get("npc_id") or data.get("actor_id"),
            "name": data.get("name", ""),
            "role": data.get("role", ""),
            "description": data.get("description", ""),
            "room_id": data.get("room_id", ""),
            "status": data.get("status", "alive"),
            "attitude": data.get("attitude", "neutral"),
            "trust": data.get("trust", 50),
            "hp": data.get("hp"),
            "max_hp": data.get("max_hp"),
            "ac": data.get("ac"),
            "zone": data.get("zone", "mid"),
            "is_dynamic": bool(data.get("is_dynamic", False)),
            "present_in_current_room": bool(data.get("present_in_current_room", data.get("present", False))),
            "skills": data.get("skills") or {},
            "shop_items": shop_items,
        }

    def _sanitize_public_module(
        self, module: Any, dynamic_rooms: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        module_d = as_dict(module) if not isinstance(module, dict) else module
        rooms: list[dict[str, Any]] = []
        seen_rooms: set[str] = set()
        raw_rooms = list(module_d.get("rooms") or []) if module_d else []
        if dynamic_rooms:
            raw_rooms.extend(dynamic_rooms.values())
        for raw_room in raw_rooms:
            room = as_dict(raw_room) if not isinstance(raw_room, dict) else raw_room
            room_id = str(room.get("room_id") or "")
            if not room_id or room_id in seen_rooms:
                continue
            seen_rooms.add(room_id)
            exits = []
            for raw_exit in room.get("exits") or []:
                exit_spec = as_dict(raw_exit)
                to_room = str(exit_spec.get("to_room_id") or "")
                if not to_room:
                    continue
                exits.append(
                    {
                        "to_room_id": to_room,
                        "name": exit_spec.get("name") or to_room,
                        "locked": bool(exit_spec.get("locked", False)),
                        "lock_key_item_id": exit_spec.get("lock_key_item_id")
                        or exit_spec.get("key_item_id"),
                        "lock_dc": exit_spec.get("lock_dc"),
                        "description": exit_spec.get("description", ""),
                    }
                )
            objects = []
            for raw_obj in room.get("objects") or []:
                obj = as_dict(raw_obj)
                objects.append(
                    {
                        "object_id": obj.get("object_id"),
                        "name": obj.get("name"),
                        "description": obj.get("description", ""),
                        "locked": bool(obj.get("locked", False)),
                        "required_item_id": obj.get("required_item_id"),
                        "lock_dc": obj.get("lock_dc"),
                    }
                )
            rooms.append(
                {
                    "room_id": room_id,
                    "name": room.get("name") or room_id,
                    "description": room.get("description", ""),
                    "exits": exits,
                    "objects": objects,
                    "is_dynamic": bool(room.get("is_dynamic", room.get("dynamic", False))),
                }
            )
        npcs = [self._public_npc(npc) for npc in (module_d.get("npcs") or [])]
        comp_raw = as_dict(module_d.get("companion_template")) or module_companion(module_d)
        companion = None
        if comp_raw:
            companion = {
                key: comp_raw.get(key)
                for key in (
                    "companion_id",
                    "name",
                    "role",
                    "personality",
                    "class_name",
                    "level",
                    "hp",
                    "max_hp",
                    "san",
                    "max_san",
                    "ac",
                    "speed",
                    "trust",
                    "skills",
                    "attributes",
                    "zone",
                )
                if key in comp_raw
            }
        return {
            "id": module_d.get("id", ""),
            "title": module_d.get("title", ""),
            "ruleset": module_d.get("ruleset", ""),
            "start_room": module_d.get("start_room", ""),
            "rooms": rooms,
            "npcs": npcs,
            "companion_template": companion,
        }

    @staticmethod
    def _sanitize_roll_result(roll: Any) -> dict[str, Any]:
        data = as_dict(roll) if not isinstance(roll, dict) else dict(roll)
        if not data:
            return {}
        nested_roll = as_dict(data.get("roll"))
        if nested_roll:
            data = {**data, **nested_roll}
        out = {
            key: data.get(key)
            for key in (
                "label",
                "dice_expr",
                "rolls",
                "kept",
                "total",
                "target",
                "dc",
                "tier",
                "success",
                "critical",
                "fumble",
                "actor_id",
                "skill",
                "skill_or_ability",
                "kind",
                "is_hidden",
                "hidden",
            )
            if key in data
        }
        details = as_dict(data.get("details"))
        if details:
            out["details"] = {
                key: details.get(key)
                for key in (
                    "luck",
                    "push",
                    "difficulty",
                    "base_target",
                    "modifier",
                    "dc",
                    "level",
                    "advantage",
                    "target_id",
                    "target_ac",
                    "san_loss",
                    "san_before",
                    "san_after",
                    "damage",
                    "pushed",
                )
                if key in details
            }
        return out

    def _gm_context_payload(
        self,
        context: dict[str, Any],
        verdict: dict[str, Any],
        dice_results: list[dict[str, Any]],
        rollback_errors: list[dict[str, Any]],
        *,
        is_ooc: bool = False,
    ) -> dict[str, Any]:
        public_state = context.get("public_state")
        if not isinstance(public_state, dict):
            public_state = {}
        room_raw = context.get("room") or context.get("current_room") or {}
        room = as_dict(room_raw) if not isinstance(room_raw, dict) else dict(room_raw)
        player = context.get("player") or public_state.get("player") or {}
        if not isinstance(player, dict):
            player = as_dict(player)
        npcs_raw = context.get("npcs")
        if not isinstance(npcs_raw, list):
            npcs_raw = public_state.get("npcs") or []
        npcs = [self._public_npc(npc) for npc in npcs_raw if as_dict(npc)]
        companion_raw = context.get("companion") or public_state.get("companion")
        companion = None
        if as_dict(companion_raw):
            comp = as_dict(companion_raw)
            companion = {
                key: comp.get(key)
                for key in (
                    "companion_id",
                    "name",
                    "role",
                    "personality",
                    "status",
                    "room_id",
                    "hp",
                    "max_hp",
                    "san",
                    "max_san",
                    "ac",
                    "speed",
                    "trust",
                    "skills",
                    "attributes",
                    "present",
                    "present_in_current_room",
                )
                if key in comp
            }
        dynamic_rooms = context.get("dynamic_rooms") or {}
        if not isinstance(dynamic_rooms, dict):
            dynamic_rooms = {}
        module_public = self._sanitize_public_module(
            context.get("module") if isinstance(context.get("module"), dict) else self.module,
            dynamic_rooms,
        )
        # Public state object for consumers/tests that inspect "state".
        npc_map = {str(n.get("npc_id")): n for n in npcs if n.get("npc_id")}
        current_room_id = (
            context.get("current_room_id")
            or room.get("room_id")
            or public_state.get("current_room_id")
            or ""
        )
        state_public = {
            "turn_number": context.get("turn_number", public_state.get("turn_number", 0)),
            "next_turn_actor": str(context.get("next_turn_actor") or "").strip(),
            "next_turn_name": str(context.get("next_turn_name") or "").strip()[:60],
            "current_room_id": current_room_id,
            "player_room_id": str(
                context.get("player_room_id")
                or public_state.get("player_room_id")
                or current_room_id
                or ""
            ),
            "companion_room_id": str(
                context.get("companion_room_id")
                or (companion or {}).get("room_id")
                or ""
            ),
            "same_room": bool(
                context.get("same_room")
                if context.get("same_room") is not None
                else public_state.get("same_room", False)
            ),
            "spotlight_mode": str(
                context.get("spotlight_mode")
                or public_state.get("spotlight_mode")
                or ""
            ),
            "in_game_minutes": context.get(
                "in_game_minutes", public_state.get("in_game_minutes", 1380)
            ),
            "player": player,
            "npcs": npc_map,
            "companion": companion,
            "discovered_clues": context.get("discovered_clues")
            or public_state.get("discovered_clues")
            or [],
            "clocks": context.get("active_clocks")
            or public_state.get("clocks")
            or [],
            "unlocked_doors": list(
                context.get("unlocked_doors")
                or public_state.get("unlocked_doors")
                or []
            ),
            "dynamic_rooms": dynamic_rooms,
            "flags": {},
        }
        safe_verdict = {
            key: verdict.get(key)
            for key in (
                "ruling_tier",
                "ruling_reason",
                "reject_message",
                "gm_guidance",
                "acting_entity_id",
                "companion_should_speak",
                "companion_trigger_reason",
                "in_game_minutes_elapsed",
                "is_ooc",
            )
            if key in verdict
        }
        if is_ooc:
            safe_verdict["is_ooc"] = True
        memories = []
        for entry in (context.get("memory_entries") or [])[:6]:
            data = as_dict(entry) if not isinstance(entry, dict) else entry
            memories.append(
                {
                    "content": str(data.get("content") or data.get("text") or "")[:900],
                    "tags": list(data.get("tags") or [])[:6],
                    "turn_seq": data.get("turn_seq"),
                    "score": data.get("score"),
                    "ref": data.get("ref"),
                }
            )
        cold_excerpts = []
        for hit in (context.get("cold_history_excerpts") or [])[:5]:
            data = as_dict(hit) if not isinstance(hit, dict) else hit
            ref = data.get("ref") or (
                f"turn_{data.get('turn_seq')}" if data.get("turn_seq") else None
            )
            if ref and not str(ref).startswith("[ref:"):
                ref = f"[ref:{ref}]" if str(ref).startswith("turn_") else str(ref)
            cold_excerpts.append(
                {
                    "ref": ref,
                    "snippet": data.get("snippet"),
                    "excerpt": data.get("excerpt")
                    or data.get("narration")
                    or data.get("snippet")
                    or data.get("content"),
                    "turn_seq": data.get("turn_seq"),
                    "score": data.get("score"),
                }
            )
        pointers = []
        for ptr in (context.get("cold_history_pointers") or [])[-12:]:
            data = as_dict(ptr) if not isinstance(ptr, dict) else ptr
            pointers.append(
                {
                    "ref": data.get("ref"),
                    "turn_seq": data.get("turn_seq"),
                    "summary": data.get("summary", ""),
                    "pointer": data.get("pointer", ""),
                }
            )
        snippets = []
        for snippet in (context.get("rules_snippets") or [])[:5]:
            data = as_dict(snippet) if not isinstance(snippet, dict) else snippet
            snippets.append(
                {
                    key: data.get(key)
                    for key in ("title", "text", "source_book", "page_num", "chapter", "category")
                    if data.get(key) not in (None, "")
                }
            )
        exits = context.get("visible_exits")
        if exits is None:
            exits = room.get("exits") or public_state.get("visible_exits") or []
        objects = context.get("visible_objects")
        if objects is None:
            objects = room.get("objects") or public_state.get("visible_objects") or []
        safe_errors = []
        for err in rollback_errors[:8]:
            data = as_dict(err) if not isinstance(err, dict) else err
            safe_errors.append(
                {
                    key: data.get(key)
                    for key in ("code", "message", "op_index", "severity", "op")
                    if data.get(key) is not None
                }
            )
        raw_valid_clues = context.get("valid_clues")
        has_explicit_valid = isinstance(raw_valid_clues, list) or isinstance(
            context.get("valid_clue_ids"), list
        )
        valid_clues: list[dict[str, Any]] = []
        if isinstance(raw_valid_clues, list):
            for entry in raw_valid_clues:
                data = as_dict(entry) if not isinstance(entry, dict) else entry
                cid = str(data.get("clue_id") or "").strip()
                if not cid:
                    continue
                valid_clues.append(
                    {
                        "clue_id": cid,
                        "room_id": str(data.get("room_id") or current_room_id),
                        "locator": str(data.get("locator") or "调查当前房间")[:100],
                    }
                )
        if not valid_clues and isinstance(context.get("valid_clue_ids"), list):
            for raw_id in context.get("valid_clue_ids") or []:
                cid = str(raw_id or "").strip()
                if cid:
                    valid_clues.append(
                        {"clue_id": cid, "room_id": current_room_id, "locator": "调查当前房间"}
                    )
        if not valid_clues and not has_explicit_valid:
            discovered_raw = context.get("discovered_clues")
            if discovered_raw is None:
                discovered_raw = public_state.get("discovered_clues") or []
            discovered_ids = set()
            for entry in discovered_raw or []:
                if isinstance(entry, dict):
                    token = str(entry.get("clue_id") or "")
                else:
                    token = str(entry or "")
                if token:
                    discovered_ids.add(token)
            locators: dict[str, str] = {}
            for raw_room in module_rooms(self.module):
                if str(raw_room.get("room_id") or "") != str(current_room_id):
                    continue
                for raw_obj in raw_room.get("objects") or []:
                    obj_spec = as_dict(raw_obj)
                    reveals = str(obj_spec.get("reveals_clue_id") or "").strip()
                    if reveals and reveals not in locators:
                        locators[reveals] = (
                            f"调查「{obj_spec.get('name') or obj_spec.get('object_id') or reveals}」"
                        )
            for clue in module_clues(self.module):
                cid = str(clue.get("clue_id") or "").strip()
                if not cid or cid in discovered_ids:
                    continue
                if str(clue.get("room_id") or "") != str(current_room_id):
                    continue
                valid_clues.append(
                    {
                        "clue_id": cid,
                        "room_id": current_room_id,
                        "locator": locators.get(cid, "调查当前房间"),
                    }
                )
        valid_clue_ids = [entry["clue_id"] for entry in valid_clues]
        active_clocks: list[dict[str, Any]] = []
        for raw_clock in context.get("active_clocks") or []:
            clock_data = as_dict(raw_clock) if not isinstance(raw_clock, dict) else dict(raw_clock)
            visibility = str(clock_data.get("visibility") or "public").strip().lower()
            if visibility == "public":
                active_clocks.append(clock_data)
            else:
                active_clocks.append(
                    {
                        "clock_id": clock_data.get("clock_id", ""),
                        "visibility": visibility if visibility in {"foggy", "hidden"} else "hidden",
                        "title": "",
                        "ticks": None,
                        "max_ticks": None,
                    }
                )
        next_turn_actor = str(context.get("next_turn_actor") or "").strip()
        next_turn_name = str(context.get("next_turn_name") or "").strip()[:60]
        payload = {
            "module_id": context.get("module_id") or module_public.get("id", ""),
            "module_title": context.get("module_title") or module_public.get("title", ""),
            "ruleset": context.get("ruleset") or module_public.get("ruleset", ""),
            "turn_number": context.get("turn_number", public_state.get("turn_number", 0)),
            "player_input": str(context.get("player_input") or "")[:1200],
            "acting_entity_id": context.get("acting_entity_id", "player"),
            "is_ooc": bool(is_ooc),
            "gm_style": normalize_gm_style(context.get("gm_style")),
            "next_turn_actor": next_turn_actor,
            "next_turn_name": next_turn_name,
            "player": player,
            "gold": player.get("gold", context.get("gold", 0)),
            "carried_gold": player.get("gold", context.get("gold", 0)),
            "gold_note": (
                "gold/carried_gold 是当前随身现金（含开局自带零钱与已领取款项）；"
                "visible_objects 中 unclaimed=true 且带 grants_gold/grants_item 的物件仍留在桌上，"
                "需 interact_object 领取，引擎会自动入账/入包且只生效一次，禁止重复 grant_item 或 modify_stat(gold)。"
            ),
            "inventory": player.get("inventory") or context.get("inventory") or [],
            "npcs": npcs,
            "companion": companion,
            "room": room,
            "current_room_id": current_room_id,
            "player_room_id": state_public.get("player_room_id") or current_room_id,
            "companion_room_id": state_public.get("companion_room_id") or "",
            "same_room": bool(state_public.get("same_room", False)),
            "spotlight_mode": state_public.get("spotlight_mode") or "",
            "visible_exits": exits,
            "visible_objects": objects,
            "known_barriers": context.get("known_barriers") or [],
            "active_clocks": active_clocks,
            "discovered_clues": context.get("discovered_clues") or [],
            "valid_clue_ids": valid_clue_ids,
            "valid_clues": valid_clues,
            "shop_catalog": context.get("shop_catalog") or [],
            "unpaid_declined_items": context.get("unpaid_declined_items") or [],
            "memory_entries": memories,
            "cold_history_pointers": pointers,
            "cold_history_excerpts": cold_excerpts,
            "rules_snippets": snippets,
            "recent_public_turns": (context.get("recent_public_turns") or [])[-6:],
            "fail_forward": context.get("fail_forward"),
            "public_state": self._sanitize_public_state(public_state)
            if public_state
            else self._sanitize_public_state(state_public),
            "state": state_public,
            "module": module_public,
            "dynamic_rooms": dynamic_rooms,
            "unlocked_doors": state_public.get("unlocked_doors") or [],
            "verdict": safe_verdict,
            "dice_results": [self._sanitize_roll_result(r) for r in dice_results][:12],
            "rollback_errors": safe_errors,
            "is_ooc_hint": is_ooc_query(str(context.get("player_input") or "")),
        }
        return payload

    def _narrator_context_from_step1(
        self,
        context: dict[str, Any],
        verdict: dict[str, Any],
        dice_results: list[dict[str, Any]],
        rollback_errors: list[dict[str, Any]],
    ) -> dict[str, Any]:
        public_state = context.get("public_state")
        if not isinstance(public_state, dict) or not public_state:
            room = as_dict(context.get("room") or context.get("current_room"))
            player = as_dict(context.get("player"))
            companion_raw = as_dict(context.get("companion"))
            room_id = str(
                context.get("current_room_id") or room.get("room_id") or ""
            )
            exits = context.get("visible_exits") or room.get("exits") or []
            objects = context.get("visible_objects") or room.get("objects") or []
            companion_public = None
            if companion_raw:
                companion_public = {
                    "name": companion_raw.get("name", ""),
                    "status": companion_raw.get("status", "alive"),
                    "hp": companion_raw.get("hp"),
                    "max_hp": companion_raw.get("max_hp"),
                    "room_id": companion_raw.get("room_id"),
                    "present": bool(
                        companion_raw.get("room_id") == room_id
                        if room_id
                        else companion_raw.get("present", False)
                    ),
                }
            public_state = {
                "turn_number": context.get("turn_number", 0),
                "current_room_id": room_id,
                "current_room_name": room.get("name") or context.get("current_room_name") or "",
                "room_name": room.get("name") or context.get("current_room_name") or "",
                "current_room_description": room.get("description")
                or context.get("current_room_description")
                or "",
                "room_description": room.get("description")
                or context.get("current_room_description")
                or "",
                "in_game_minutes": context.get("in_game_minutes", 1380),
                "player": player,
                "companion": companion_public,
                "discovered_clues": context.get("discovered_clues") or [],
                "clocks": context.get("active_clocks") or [],
                "visible_exits": exits,
                "visible_objects": objects,
                "exits": exits,
                "objects": objects,
                "npcs": context.get("npcs") or [],
            }
        else:
            public_state = dict(public_state)
            if not public_state.get("current_room_id") and context.get("current_room_id"):
                public_state["current_room_id"] = context.get("current_room_id")
        public_rolls = []
        for roll in dice_results:
            r = self._sanitize_roll_result(roll)
            if not r or r.get("is_hidden") or r.get("hidden"):
                continue
            public_rolls.append(r)
        failed_check = bool(
            verdict.get("ruling_tier") in {"require_check", "hidden_check"}
            and any(r.get("success") is False for r in public_rolls)
        )
        fumble = any(bool(r.get("fumble")) for r in public_rolls if r.get("success") is False)
        outcomes = {
            "ruling_tier": verdict.get("ruling_tier", ""),
            "ruling_reason": verdict.get("ruling_reason", ""),
            "reject_message": verdict.get("reject_message"),
            "descriptions": [
                str(item)[:300]
                for item in (context.get("descriptions") or [])[:8]
                if isinstance(item, str) and item
            ],
            "dice_rolls": public_rolls,
            "success": not failed_check,
            "failed_check": failed_check,
            "fumble": fumble,
            "state_delta": {},
            "acting_entity_id": verdict.get("acting_entity_id", "player"),
        }
        cold_parts = []
        for hit in (context.get("cold_history_excerpts") or [])[:5]:
            data = as_dict(hit) if not isinstance(hit, dict) else hit
            ref = data.get("ref") or (
                f"turn_{data.get('turn_seq')}" if data.get("turn_seq") else ""
            )
            if ref and not str(ref).startswith("[ref:"):
                ref = f"[ref:{ref}]" if str(ref).startswith("turn_") else str(ref)
            body = data.get("excerpt") or data.get("snippet") or data.get("content") or ""
            if body:
                cold_parts.append(f"{ref or '[ref]'}: {body}")
        module_public = self._sanitize_public_module(
            context.get("module") if isinstance(context.get("module"), dict) else self.module,
            context.get("dynamic_rooms") or {},
        )
        return {
            "module_title": context.get("module_title")
            or module_public.get("title", ""),
            "ruleset": context.get("ruleset") or module_public.get("ruleset", ""),
            "public_state": public_state,
            "outcomes": outcomes,
            "recent_public_turns": context.get("recent_public_turns") or [],
            "fail_forward": context.get("fail_forward"),
            "player_input": str(context.get("player_input") or ""),
            "ref_excerpt": "\n".join(cold_parts),
            "module": module_public,
            "gm_style": normalize_gm_style(
                context.get("gm_style")
                or (public_state or {}).get("gm_style")
            ),
        }

    def _redact_chunk(self, chunk: str, audit_state: Any) -> str:
        if not chunk or audit_state is None:
            return chunk
        audited = self.audit_text(chunk, audit_state)
        leaks = list(audited.get("leaks") or [])
        if leaks:
            existing = list(self.last_audit.get("leaks") or [])
            for item in leaks:
                if item not in existing:
                    existing.append(item)
            self.last_audit = {
                "ok": False,
                "status": "leak_redacted",
                "leaks": existing,
            }
            return str(audited.get("redacted") or chunk)
        return chunk

    async def stream(
        self, context: dict[str, Any], *, audit_state: Any = None
    ) -> AsyncIterator[str]:
        self.last_audit = {"ok": True, "status": "clean", "leaks": []}
        ctx = self._sanitize_context(context)
        system = self._system_prompt(ctx.get("gm_style", DEFAULT_GM_STYLE))
        user = self._user_prompt(ctx)
        produced = 0
        pending = ""
        try:
            async for token in self._iter_tokens(system, user, ctx):
                if token is None:
                    continue
                text = str(token)
                if not text:
                    continue
                pending += text
                while pending:
                    boundary = self._sentence_boundary(pending)
                    if boundary <= 0:
                        break
                    sentence = pending[:boundary]
                    if produced + len(sentence) > _MAX_CHARS:
                        # Never emit a partial sentence: stop at the last
                        # fully-produced sentence ending.
                        break
                    produced += len(sentence)
                    yield self._redact_chunk(sentence, audit_state)
                    pending = pending[boundary:]
                else:
                    # pending drained exactly on a sentence boundary.
                    continue
                if produced + len(pending) > _MAX_CHARS:
                    # The buffered unfinished sentence can no longer fit, and
                    # no later sentence could fit either. Stop reading.
                    break
        except Exception:
            pass
        if pending:
            budget = _MAX_CHARS - produced
            if budget > 0:
                if len(pending) <= budget:
                    # Stream ended between sentence endings: flush the tail.
                    produced += len(pending)
                    yield self._redact_chunk(pending, audit_state)
                else:
                    # Reject the over-budget tail; keep only complete
                    # sentences that fit inside the remaining budget.
                    cut = self._last_sentence_end(pending[:budget])
                    if cut > 0:
                        produced += cut
                        yield self._redact_chunk(pending[:cut], audit_state)
        if produced == 0:
            fallback = self._redact_chunk(self._fallback_text(ctx), audit_state)
            for chunk in self._chunk_text(fallback, 16):
                yield chunk

    async def _iter_tokens(self, system: str, user: str, context: dict[str, Any]) -> AsyncIterator[str]:
        try:
            iterator = self.llm.stream_text(system, user, task="narrator", context=context)
        except TypeError:
            try:
                iterator = self.llm.stream_text(
                    system_prompt=system, user_prompt=user, task="narrator", context=context
                )
            except TypeError:
                iterator = self.llm.stream_text(task="narrator", context=context)
        async for token in iterator:
            yield token

    # ------------------------------------------------------------------
    # Prompt construction (public fields only)
    # ------------------------------------------------------------------
    def _system_prompt(self, gm_style: str = DEFAULT_GM_STYLE) -> str:
        style = normalize_gm_style(gm_style)
        return f"""{_NARRATIVE_IRON_RULES}

{_style_block(style)}

【硬性边界】
- 只回应玩家本回合声明的行动与已结算骰子/结果，绝不替玩家决定下一步，不写玩家感受或打算。
- 若给出 fail_forward 指令，在世界内落实其意图（失败要给出新抓手或代价，不能死路），绝不复述或提及指令本身。
- 绝不泄露 gm_only 秘密、未解锁线索细节、NPC 秘密、同伴私密目标/独白或未揭示真相。
- NEVER write spoken dialogue or inner thoughts for the AI companion (e.g. 林澈 / 巴尔林); the AI companion is an independent agent who speaks in their own card immediately after you. 绝不替同伴写台词或内心，也绝不替同伴行动、做决定或掷骰。
- 不输出协议标签、JSON、事件名、骰子公式代码或关于系统/模型的元评论。
- 中文白话输出，专有名词可保留原文；按上面字数上限说话，不要写长篇散文。"""

    def _user_prompt(self, ctx: dict[str, Any]) -> str:
        import json

        payload = {
            "module_title": ctx.get("module_title", ""),
            "ruleset": ctx.get("ruleset", ""),
            "public_state": ctx.get("public_state", {}),
            "committed_outcomes": ctx.get("outcomes", {}),
            "recent_public_turns": ctx.get("recent_public_turns", [])[-6:],
            "fail_forward": ctx.get("fail_forward"),
            "player_action": ctx.get("player_input", ""),
            "cold_history_excerpt": ctx.get("ref_excerpt") or "",
        }
        return (
            "Write the narration for this committed turn. Do not invent state changes beyond the "
            "committed outcomes. Do not reveal anything not visible to the player.\n"
            + json.dumps(payload, ensure_ascii=False, default=str)[:14000]
        )

    def _sanitize_context(self, context: dict[str, Any]) -> dict[str, Any]:
        context = as_dict(context) if not isinstance(context, dict) else context
        module_public = self._sanitize_public_module(
            context.get("module") if isinstance(context.get("module"), dict) else self.module,
            context.get("dynamic_rooms") if isinstance(context.get("dynamic_rooms"), dict) else {},
        )
        return {
            "module_title": str(
                context.get("module_title")
                or module_public.get("title")
                or self.module.get("title")
                or ""
            ),
            "ruleset": str(
                context.get("ruleset")
                or module_public.get("ruleset")
                or self.module.get("ruleset")
                or ""
            ),
            "public_state": self._sanitize_public_state(
                context.get("public_state") or context.get("state") or {}
            ),
            "outcomes": self._sanitize_outcomes(context.get("outcomes") or {}),
            "recent_public_turns": self._sanitize_recent(context.get("recent_public_turns") or []),
            "fail_forward": self._sanitize_fail_forward(context.get("fail_forward")),
            "player_input": str(context.get("player_input") or "")[:600],
            "ref_excerpt": str(context.get("ref_excerpt") or "")[:1200],
            "module": module_public,
            "gm_style": normalize_gm_style(
                context.get("gm_style")
                or (context.get("public_state") or {}).get("gm_style")
            ),
        }

    def _sanitize_public_state(self, state: Any) -> dict[str, Any]:
        state_d = as_dict(state)
        player = as_dict(state_d.get("player"))
        companion = as_dict(state_d.get("companion"))
        room = as_dict(state_d.get("room"))
        current_room = as_dict(state_d.get("current_room"))
        current_room_id = (
            state_d.get("current_room_id")
            or room.get("room_id")
            or current_room.get("room_id")
            or ""
        )
        room_name = (
            state_d.get("current_room_name")
            or state_d.get("room_name")
            or room.get("name")
            or current_room.get("name")
            or current_room_id
            or ""
        )
        room_description = (
            state_d.get("current_room_description")
            or state_d.get("room_description")
            or room.get("description")
            or current_room.get("description")
            or ""
        )
        discovered = []
        for clue in state_d.get("discovered_clues") or []:
            clue = as_dict(clue) if not isinstance(clue, str) else {"clue_id": clue}
            discovered.append(
                {
                    "title": clue.get("title") or clue.get("clue_id"),
                    "summary": clue.get("summary", ""),
                    "tier": clue.get("tier", ""),
                }
            )
        clocks = []
        clocks_raw = state_d.get("clocks") or {}
        if isinstance(clocks_raw, dict):
            clocks_raw = clocks_raw.values()
        if isinstance(clocks_raw, (list, tuple)) or hasattr(clocks_raw, "__iter__"):
            for clock in clocks_raw or []:
                if isinstance(clock, str):
                    continue
                clock = as_dict(clock)
                clock_visibility = str(clock.get("visibility") or "public").strip().lower()
                if clock_visibility == "public":
                    clocks.append(
                        {
                            "title": clock.get("title", ""),
                            "ticks": clamp_int(clock.get("ticks", 0), 0, 99, 0),
                            "max_ticks": clamp_int(clock.get("max_ticks", 6), 1, 99, 6),
                            "visibility": "public",
                        }
                    )
                else:
                    clocks.append(
                        {
                            "title": "",
                            "ticks": None,
                            "max_ticks": None,
                            "visibility": clock_visibility,
                        }
                    )
        exits = []
        objects = []
        raw_exits = (
            state_d.get("visible_exits")
            or state_d.get("exits")
            or room.get("exits")
            or current_room.get("exits")
            or []
        )
        for exit_spec in raw_exits:
            exit_spec = as_dict(exit_spec)
            if exit_spec.get("name"):
                exit_item = {
                    "name": exit_spec.get("name"),
                    "locked": bool(exit_spec.get("locked")),
                }
                if exit_spec.get("to_room_id"):
                    exit_item["to_room_id"] = exit_spec.get("to_room_id")
                exits.append(exit_item)
        raw_objects = (
            state_d.get("visible_objects")
            or state_d.get("objects")
            or room.get("objects")
            or current_room.get("objects")
            or []
        )
        for obj in raw_objects:
            obj = as_dict(obj)
            if obj.get("name"):
                entry = {
                    "name": obj.get("name"),
                    "locked": bool(obj.get("locked", False)),
                    "interacted": bool(obj.get("interacted", False)),
                    "picked_up": bool(obj.get("picked_up", False)),
                    "unclaimed": bool(obj.get("unclaimed", not obj.get("picked_up", False))),
                }
                if obj.get("grants_gold") is not None:
                    entry["grants_gold"] = obj.get("grants_gold")
                if obj.get("unclaimed_gold") is not None:
                    entry["unclaimed_gold"] = obj.get("unclaimed_gold")
                if isinstance(obj.get("grants_item"), dict):
                    entry["grants_item"] = obj.get("grants_item")
                if isinstance(obj.get("unclaimed_item"), dict):
                    entry["unclaimed_item"] = obj.get("unclaimed_item")
                objects.append(entry)
        npcs = []
        npcs_raw = state_d.get("npcs") or []
        if isinstance(npcs_raw, dict):
            npcs_raw = list(npcs_raw.values())
        elif not isinstance(npcs_raw, (list, tuple)):
            npcs_raw = []
        for raw_npc in npcs_raw:
            npc = as_dict(raw_npc)
            if not npc.get("name"):
                continue
            if npc.get("status", "alive") not in {"alive", "active", ""}:
                continue
            if (
                current_room_id
                and npc.get("room_id")
                and str(npc.get("room_id")) != str(current_room_id)
            ):
                continue
            npcs.append(
                {
                    "name": npc.get("name"),
                    "role": npc.get("role", ""),
                    "status": npc.get("status", "alive"),
                    "attitude": npc.get("attitude", "neutral"),
                    "is_dynamic": bool(npc.get("is_dynamic", False)),
                }
            )
        comp_present = False
        if companion:
            if "present" in companion and companion.get("present") is not None:
                comp_present = bool(companion.get("present"))
            else:
                comp_room = companion.get("room_id")
                comp_present = bool(
                    comp_room and current_room_id and comp_room == current_room_id
                )
        player_public = {
            "name": player.get("name", ""),
            "status": player.get("status", "alive"),
            "hp": player.get("hp"),
            "max_hp": player.get("max_hp"),
            "san": player.get("san"),
            "max_san": player.get("max_san"),
            "gold": player.get("gold", 0),
            "luck": player.get("luck"),
        }
        if player.get("inventory") is not None:
            player_public["inventory"] = [
                {
                    "item_id": item.get("item_id"),
                    "name": item.get("name"),
                    "quantity": item.get("quantity", 1),
                    "description": item.get("description", ""),
                }
                for item in (player.get("inventory") or [])
                if isinstance(item, dict)
            ]
        return {
            "turn_number": clamp_int(state_d.get("turn_number", 0), 0, 100_000, 0),
            "current_room_id": current_room_id,
            "room_name": room_name,
            "current_room_name": room_name,
            "room_description": room_description,
            "current_room_description": room_description,
            "in_game_minutes": clamp_int(state_d.get("in_game_minutes", 1380), 0, 100_000, 1380),
            "player": player_public,
            "companion": (
                {
                    "name": companion.get("name", ""),
                    "status": companion.get("status", "alive"),
                    "hp": companion.get("hp"),
                    "max_hp": companion.get("max_hp"),
                    "room_id": companion.get("room_id"),
                    "present": comp_present,
                }
                if companion
                else None
            ),
            "discovered_clues": discovered,
            "clocks": clocks,
            "exits": exits,
            "visible_exits": exits,
            "objects": objects,
            "visible_objects": objects,
            "npcs": npcs,
        }

    def _sanitize_outcomes(self, outcomes: Any) -> dict[str, Any]:
        if isinstance(outcomes, (list, tuple)):
            items = [as_dict(o) for o in outcomes]
        else:
            items = [as_dict(outcomes)]
        cleaned = []
        for outcome in items:
            cleaned.append(
                {
                    "ruling_tier": outcome.get("ruling_tier", ""),
                    "descriptions": [str(d)[:400] for d in (outcome.get("descriptions") or [])][:12],
                    "success": outcome.get("success"),
                    "failed_check": bool(outcome.get("failed_check", False)),
                    "fumble": bool(outcome.get("fumble", outcome.get("critical_failure", False))),
                    "reject_message": str(outcome.get("reject_message") or "")[:400],
                    "dice_rolls": [
                        {
                            "label": as_dict(roll).get("label", ""),
                            "tier": as_dict(roll).get("tier", ""),
                            "success": as_dict(roll).get("success"),
                            "actor_id": as_dict(roll).get("actor_id", "player"),
                            "skill": as_dict(roll).get("skill"),
                        }
                        for roll in (outcome.get("dice_rolls") or [])[:6]
                    ],
                    "state_delta": outcome.get("state_delta") or {},
                }
            )
        return cleaned[0] if len(cleaned) == 1 else cleaned

    def _sanitize_recent(self, turns: Any) -> list[dict[str, Any]]:
        if not isinstance(turns, (list, tuple)):
            return []
        cleaned = []
        for turn in turns[-6:]:
            if isinstance(turn, str):
                cleaned.append({"text": turn[:500]})
                continue
            turn = as_dict(turn)
            cleaned.append(
                {
                    "turn_seq": turn.get("turn_seq") or turn.get("turn_number"),
                    "actor_id": turn.get("actor_id", "player"),
                    "text": str(turn.get("text") or turn.get("narration") or turn.get("snippet") or "")[:500],
                }
            )
        return cleaned

    def _sanitize_fail_forward(self, value: Any) -> dict[str, Any] | None:
        if not value:
            return None
        data = as_dict(value)
        if not data.get("active", True):
            return None
        return {
            "text": str(data.get("text") or "")[:800],
            "directive": str(data.get("directive") or "")[:800],
            "reason": data.get("reason", ""),
            "cost": data.get("cost") or {},
        }

    @staticmethod
    def _sentence_boundary(text: str) -> int:
        """Index just past the first complete sentence in ``text`` (0 if none)."""
        for index, char in enumerate(text):
            if char in _CJK_SENTENCE_END:
                return index + 1
            if char in _ASCII_SENTENCE_END:
                following = text[index + 1] if index + 1 < len(text) else ""
                if following and not following.isspace():
                    continue
                # Do not split a trailing decimal number ("3.5").
                if char == "." and not following and index > 0 and text[index - 1].isdigit():
                    continue
                return index + 1
        return 0

    @staticmethod
    def _last_sentence_end(text: str) -> int:
        """Index just past the last complete sentence in ``text`` (0 if none)."""
        boundary = 0
        for index, char in enumerate(text):
            if char in _CJK_SENTENCE_END:
                boundary = index + 1
            elif char in _ASCII_SENTENCE_END:
                following = text[index + 1] if index + 1 < len(text) else ""
                if not following or following.isspace():
                    boundary = index + 1
        return boundary

    def _chunk_text(self, text: str, size: int) -> list[str]:
        return [text[i : i + size] for i in range(0, len(text), size)] or [text]

    def _fallback_text(self, ctx: dict[str, Any]) -> str:
        public = ctx.get("public_state") or {}
        room_name = public.get("room_name") or "现场"
        outcomes = ctx.get("outcomes") or {}
        if isinstance(outcomes, list):
            outcomes = outcomes[0] if outcomes else {}
        descriptions = [d for d in (outcomes.get("descriptions") or []) if d]
        body = "、".join(str(d)[:60] for d in descriptions[:3])
        fail_forward = ctx.get("fail_forward") or {}
        second = fail_forward.get("text") or "接下来你打算做什么？"
        # Never surface the Referee/Director's instruction text to the player.
        # `text` is already player-facing; `directive` is prompt guidance only.
        if body:
            first = f"{room_name}：{body}。"
        elif descriptions:
            first = f"{room_name}里没有出现新的变化。"
        else:
            first = f"你还在{room_name}。这里暂时没有新的动静。"
        return f"{first}{str(second)[:120]}"

    # ------------------------------------------------------------------
    # Post-stream audit / action cards
    # ------------------------------------------------------------------
    def audit_text(self, text: str, state: Any) -> dict[str, Any]:
        leaks: list[str] = []
        redacted = text
        try:
            from app.verifier import redact_epistemic_leak, scan_epistemic_leak

            leaks = list(scan_epistemic_leak(text, self.module, state) or [])
            if leaks:
                redacted = redact_epistemic_leak(text, self.module, state) or self._manual_redact(text, leaks)
        except Exception:
            leaks = self._manual_leaks(text, state)
            if leaks:
                redacted = self._manual_redact(text, leaks)
        return {
            "ok": not leaks,
            "status": "clean" if not leaks else "leak_redacted",
            "leaks": leaks,
            "redacted": redacted,
        }

    def _manual_leaks(self, text: str, state: Any) -> list[str]:
        state_d = as_dict(state)
        discovered = set(state_d.get("discovered_clues") or [])
        tokens: list[str] = []
        for clue in module_clues(self.module):
            if clue.get("clue_id") in discovered:
                continue
            for keyword in clue.get("secret_keywords") or []:
                if keyword and str(keyword) in text:
                    tokens.append(str(keyword))
        for npc in self.module.get("npcs") or []:
            npc = as_dict(npc)
            for keyword in npc.get("secret_keywords") or []:
                if keyword and str(keyword) in text:
                    tokens.append(str(keyword))
        companion = module_companion(self.module)
        for keyword in companion.get("secret_keywords") or []:
            if keyword and str(keyword) in text:
                tokens.append(str(keyword))
        return sorted(set(tokens))

    def _manual_redact(self, text: str, leaks: list[str]) -> str:
        result = text
        for leak in leaks:
            if leak:
                result = result.replace(str(leak), "……")
        return result

    def action_cards(
        self, state: Any, module: Any, outcomes: Any = None, *, events: Any = None
    ) -> list[dict[str, Any]]:
        return Director().action_cards(state, module, outcomes, events=events)


__all__ = ["Narrator"]
