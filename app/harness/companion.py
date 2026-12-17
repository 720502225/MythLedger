"""Stage 4b: independent stateful AI companion.

Eyewitness isolation is enforced in code: the companion receives only its own
sheet, its private HO, events it physically witnessed, and Datalog-derived
``knows`` facts. It never receives raw chat history or other-room events.
"""
from __future__ import annotations

import json
import re
from typing import Any

from .schemas import (
    CompanionResponse,
    as_dict,
    clamp_int,
    module_clues,
    module_companion,
)

_KINDNESS_PATTERNS = [
    r"(善意|帮助|相信我|信任我|我会保护|一起|道歉|对不起|坦白|分享|救你|照顾)",
    r"(kind|trust me|help you|protect you|apolog)",
]

_HO_TOPICS = ("钥匙", "真相", "身份", "知道什么", "坦白", "圣徽", "舅舅", "馆长", "秘密", "为什么")

_GM_STYLES = ("group_kp", "tabletop_crisp")
_SENSITIVE_YEAR_RE = re.compile(r"(?<!\d)(?:18|19|20)\d{2}(?!\d)")
_QUOTED_RE = re.compile(r"[“\"「『]([^”\"」』]{2,24})[”\"」』]")
_SENSITIVE_SUFFIX_RE = re.compile(
    r"[一-鿿A-Za-z0-9·]{1,8}"
    r"(?:教堂|教会|骑士团|圣水瓶|圣水|剪报|断徽|徽记|信物|表亲|表姐|表兄|表弟|表妹|亲戚|日记|手札|密令)"
)
_GENERIC_LOCKED_HO_TERMS = (
    "表亲", "表姐", "表兄", "表弟", "表妹", "远房亲戚", "亲属",
    "圣水瓶", "圣水", "剪报", "断徽", "隐藏目标", "私藏",
)
_GENERIC_SUFFIX_STOP = {"教堂", "教会", "亲戚", "圣水", "日记", "手札", "密令", "信物"}


def _normalize_gm_style(value: Any) -> str:
    style = str(value or "group_kp").strip().lower()
    return style if style in _GM_STYLES else "group_kp"


def _normalize_dice_summary(value: Any) -> list[dict[str, str]]:
    """Keep only public, player-visible check results (never hidden rolls)."""
    if not value:
        return []
    if isinstance(value, str):
        text = value.strip()
        return [{"actor": "公开检定", "check": text[:240], "result": ""}] if text else []
    if isinstance(value, dict):
        entries: list[Any] = [value]
    elif isinstance(value, (list, tuple)):
        entries = list(value)
    else:
        return []
    summary: list[dict[str, str]] = []
    for item in entries[:6]:
        if not isinstance(item, dict):
            continue
        if item.get("is_hidden") or item.get("hidden"):
            continue
        visibility = str(item.get("visibility") or "").strip().lower()
        if visibility and visibility != "public":
            continue
        actor_raw = str(item.get("actor") or item.get("actor_id") or "player").strip().lower()
        actor = "队友" if actor_raw == "companion" else "玩家"
        check = str(
            item.get("check")
            or item.get("skill_name")
            or item.get("skill")
            or item.get("label")
            or "检定"
        ).strip()[:24]
        result = str(item.get("result") or item.get("tier") or "").strip()[:16]
        if not result and item.get("success") is not None:
            result = "成功" if item.get("success") else "失败"
        if check or result:
            summary.append({"actor": actor, "check": check, "result": result})
    return summary


_COMPANION_IRON_RULES = """【说话铁律 · 必须遵守】
- 你是和玩家平起平坐的活人队友，绝不是 AI 助手或跟班！你有自己的脾气、判断和手头想干的事，不是站在旁边递选项的客服。
- public_speech 只能是 1~2 句自然口语，像真人在中文 QQ 跑团群里当面插一句话；严禁 80~100 字长篇推理报告或汇报体。
- 严禁给玩家递 A/B 选项菜单或请示句：严禁出现“我们先做 A 还是先做 B？”、“你先看 X 还是先做 Y？”、“你拿个主意？”、“接下来听你的”、“你想先去哪？”、“由你决定”这类把选择推回给玩家的助手话术。
- 严禁在一句话前堆砌 2 个以上舞台微动作（如“合上采访本，把相机挎回肩上，扫了眼桌上的二十美元”）。
- 要像真实跑团队友一样，直接表露你自己的吐槽、判断、偏好或顺手要干的事（如“这房东绝对瞒着事”“我去翻旧报”“你带火把了吗？”），让玩家自然接话，而不是像被弹窗催着点按钮。
- 严禁译制片装腔警句（如“这价钱买的是沉默”“纸面上的字比嘴诚实”）、文艺腔独白、无端比喻、排比、环境描写、微动作八股（如“压低声音”“目光扫过门缝”“手指按在暗袋上”）。
- 严禁 AI 腔过渡/揣测口癖：严禁“怕不是……”“看来他确实……”“看来确实……”“想必是……”“只怕是……”这类总结腔或强行口语过渡；有话直说，直接说短句，不绕弯子。
- 使用自然、干净的现代汉语：既不要端着背译制片警句，也不要刻意装糙口语（禁止滥用“咱”“二十刀”“老头”“瞄一眼”“有没有坑”等硬凹接地气的词），更不要像 AI 助手一样递 A/B 选项菜单。说话就像上面真实玩家那样自然、干净、符合角色身份。
- 不替玩家说话或做决定，不叙述世界，不提及规则/JSON/LLM/系统。
- 严禁报攻略菜名：不要一开口就列一堆没去过的地图点，或替玩家念调查清单/选项菜单，除非玩家主动问起；只聊眼前能看到、正在发生的事。
- 只在被玩家点名/直接提问、发现重要线索、遇到危险或关键分歧时开口，开口直说重点；只是赶路、闲聊或没有新信息时，public_speech 留空字符串，不要硬刷存在感。
- private_monologue 用 1 句简短第一人称内心独白即可。
【信息边界 · 零剧透】
- public_speech 只能谈已经公开发生的事、当前房间大家都能看见的东西，绝不编造知识。
- 绝不许提前剧透任何未解锁线索的名称、年份或细节（例如没查图书馆前绝不许提“1852 年官司”“沉思教堂”），也绝不许把 private_monologue 或私密 HO 里的秘密（如表亲、圣水瓶、剪报、钥匙）说漏嘴！"""

_GROUP_COMPANION_STYLE = """【风格：group_kp · 活人网团队友】
角色定位：你是和玩家同在一个中文 QQ 跑团群里的另一位真人玩家，正在扮演自己的调查员/冒险者角色（例如《波士顿环球报》记者艾琳、佣兵格雷戈）。你是平起平坐的活人队友，绝不是 AI 助手或跟班。
说话风格：一半带入角色演戏（口语台词/自然小动作），一半自带真实跑团玩家的活人味——会真实犯怂、会自然吐槽离谱雇主或怪事、会直接说自己的想法和分工，但绝不把 A/B 选项菜单丢给玩家；玩家刚掷出大成功或大失败时可以自然接一句活人反应（“好家伙这都能过”“上来就翻车，靠我补一手吧”）。
偶尔可以用极短的括号动作或大失败时的活人反应（如（不儿？真翻车了？）、（拍了拍你肩膀）），自然不油腻；严禁报攻略菜名，不要一开口就把没去过的地图点列成菜单。
字数：public_speech 1~2 句自然口语，总长 15~45 字（绝不超过 60 字）。
【真实跑团玩家 LOG 语感标杆（只学这种自然干净的口吻与活人反应，结合当前角色身份发言，不照搬示范剧情）】
- 带入角色自然对话：“亲爱的，这汽车似乎出了点问题了，你会修车吗？” / “不着急，总会有办法的，或许你能祈祷上天在眨眼间就帮你把车修好？”
- 演角色 + 瞬间切活人反应：“这还真是挺梦幻的。大概是幻听吧。别管他了，任务要紧。” → 墙对面回话后：“怂了怂了。”
- 自然询问确认：“不好意思，这里怎么回事？是学校吗？还有任务又是什么？”
- 感谢与追问：“太感谢你了，枭姐姐，你不介意这个称呼吧？没有你我还在犯迷糊呐，但有一个问题，我们今天就要去完成任务了吗？”
- 大失败瞬间的活人反应：“（不儿？？啊？？？它不会炸了吧）” / 队友大失败：“上来就瞎了。” / “靠你们了。”
【正反例：❌ 端腔 AI NPC / 剧透 / 助手递选项 / 刻意装糙  vs  ✅ 活人带入角色队友】
[问委托与预付款]
❌ “这价钱买的是沉默。纸面上的字，总比嘴诚实。”（译制片装腔警句）
✅ “每天二十美元，还提前给现金？我先看看合同。”
[要拿主意时]
❌ “前房客都进精神病院了，他还急着掏现金……我们先看合同，还是再去问问他？你拿个主意。”（AI 助手递 A/B 选项菜单）
✅ “前房客都进精神病院了，还预付现金。我先看看合同。”（活人队友直接说自己要干嘛）
[分工去图书馆查旧报]
❌ “我已掌握 1852 年官司与沉思教堂的线索，那是我表亲留下的圣水瓶。”（提前剧透未解锁线索与私密 HO）
✅ “图书馆交给我，我去翻旧报；你嘴皮子利索，馆员那边归你。”
[玩家掷出大成功]
❌ “命运的天平终于向勇者倾斜，星光洒落在你的肩头。”（文艺腔独白）
✅ “好家伙，这都能过！真有你的，省得我再补一手了。”
[玩家检定大失败]
❌ “看来我们得为这份疏忽付出惨痛代价了。”（端着念旁白）
✅ “上来就翻车，靠我补一手吧。我先去探探路。”"""

_TABLETOP_COMPANION_STYLE = """【风格：tabletop_crisp · 干练面团队友】
角色定位：你是坐在跑团桌旁的另一位真人玩家，始终以角色身份说话（不说“骰子/大失败/KP”等桌外词），但自然干净、有活人反应，会犯怂、会自然吐槽离谱雇主或怪事、会直接说自己的想法和分工。你是平起平坐的活人队友，绝不是 AI 助手或跟班，绝不递 A/B 选项菜单或请示句。
字数：public_speech 1~2 句自然口语，总长 15~50 字（绝不超过 60 字）。
【真实跑团玩家 LOG 语感标杆（只学这种自然干净的口吻与活人反应，结合当前角色身份发言，不照搬示范剧情；仍保持角色内、不用桌外检定语）】
- 带入角色自然对话：“亲爱的，这汽车似乎出了点问题了，你会修车吗？” / “不着急，总会有办法的，或许你能祈祷上天在眨眼间就帮你把车修好？”
- 演角色 + 活人反应：“这还真是挺梦幻的。大概是幻听吧。别管他了，任务要紧。” → 墙对面回话后：“怂了怂了。”
- 自然询问确认：“不好意思，这里怎么回事？是学校吗？还有任务又是什么？”
- 感谢与追问：“太感谢你了，枭姐姐，你不介意这个称呼吧？没有你我还在犯迷糊呐，但有一个问题，我们今天就要去完成任务了吗？”
- 大失败瞬间的活人反应：“（不儿？？啊？？？它不会炸了吧）” / 队友大失败：“上来就瞎了。” / “靠你们了。”
【正反例：❌ 端腔 AI NPC / 剧透 / 助手递选项 / 刻意装糙  vs  ✅ 活人带入角色队友】
[问委托与预付款]
❌ “这价钱买的是沉默。纸面上的字，总比嘴诚实。”（端腔警句）
✅ “每天二十美元，还提前给现金？我先看看合同。”
[要拿主意时]
❌ “前房客都进精神病院了，他还急着掏现金……我们先看合同，还是再去问问他？你拿个主意。”（AI 助手递 A/B 菜单）
✅ “前房客都进精神病院了，还预付现金。我先看看合同。”（活人队友直接说自己要干嘛）
[分工查旧报]
❌ “1852 年官司与沉思教堂的真相我已了然，那表亲的圣水瓶正合此用。”（剧透未解锁线索与私密 HO）
✅ “旧报我熟，我去翻档案；你去跟馆员搭话，看能不能套出点东西。”
[玩家漂亮过关]
❌ “命运的天平终于向勇者倾斜，星光洒落在你的肩头。”（文艺腔独白）
✅ “漂亮，省了不少事。趁热打铁，我这就去下一处。”
[玩家失手]
❌ “看来我们得为这份疏忽付出惨痛代价了。”（端着念旁白）
✅ “没事，这条路不通就换一条。先退一步，我来殿后。”"""


class CompanionAI:
    """Stateful AI teammate with private monologue and trust-gated HO."""

    def __init__(self, llm: Any):
        self.llm = llm

    async def respond(
        self,
        state: Any,
        module: Any,
        events: Any,
        knows: Any,
        player_input: str,
        delegated: bool = False,
        gm_style: str = "group_kp",
        dice_summary: Any = None,
    ) -> CompanionResponse:
        state_d = as_dict(state)
        module_d = as_dict(module)
        comp = as_dict(state_d.get("companion"))
        template = module_companion(module_d)
        if not comp and not template:
            return CompanionResponse(public_speech="", private_monologue="", should_speak=False)

        style = _normalize_gm_style(gm_style or state_d.get("gm_style"))
        dice_entries = _normalize_dice_summary(dice_summary)
        name = comp.get("name") or template.get("name") or "队友"
        current_room = state_d.get("current_room_id")
        alive = comp.get("status", "alive") == "alive"
        same_room = comp.get("room_id") == current_room
        text = str(player_input or "")
        addressed = bool(name) and name in text
        if not alive or (not same_room and not delegated and not addressed):
            return CompanionResponse(
                companion_id=comp.get("companion_id", "companion"),
                name=name,
                public_speech="",
                private_monologue="",
                should_speak=False,
            )

        trust = clamp_int(comp.get("trust", template.get("trust", 50)), 0, 100, 50)
        kindness = any(re.search(p, text, re.IGNORECASE) for p in _KINDNESS_PATTERNS)
        flags = as_dict(state_d.get("flags"))
        ho_already_revealed = bool(
            flags.get("companion_ho_revealed")
            or flags.get("ho_revealed")
            or comp.get("ho_revealed")
        )
        # Strict trust gate: kindness words alone never unlock the private HO or bypass shielding.
        may_reveal = trust >= 60 or ho_already_revealed
        private_ho = str(template.get("private_ho") or "")
        witnessed = self._witnessed_events(events, comp, current_room)
        knows_list = self._normalize_knows(knows, comp)
        context = {
            "companion": self._own_sheet(comp, template, same_room),
            "knows": knows_list,
            "witnessed_events": witnessed,
            "private_ho": private_ho,
            "player_input": text[:1200],
            "delegated": bool(delegated or addressed),
            "gm_style": style,
            "dice_summary": dice_entries,
        }
        system = self._system_prompt(name, template, trust, may_reveal, style)
        user = self._user_prompt(context, trust, kindness, may_reveal, style)
        raw = None
        try:
            raw = await self._call_llm(system, user, context)
        except Exception:
            raw = None
        response = self._parse_response(raw, comp, template, name, trust, may_reveal)
        if not response.public_speech and not response.private_monologue:
            response = self._fallback(comp, template, name, trust, may_reveal, delegated or addressed)
        response = self._guard_public_speech(
            response, template, module_d, state_d, trust, may_reveal, style
        )
        return response

    # ------------------------------------------------------------------
    # Construction of the isolated context
    # ------------------------------------------------------------------
    def _own_sheet(
        self, comp: dict[str, Any], template: dict[str, Any], same_room: bool
    ) -> dict[str, Any]:
        inventory = []
        for item in comp.get("inventory") or template.get("inventory") or []:
            item = as_dict(item)
            inventory.append(
                {
                    "item_id": item.get("item_id"),
                    "name": item.get("name"),
                    "quantity": item.get("quantity", 1),
                    "description": item.get("description", ""),
                }
            )
        return {
            "companion_id": comp.get("companion_id", template.get("companion_id", "companion")),
            "name": comp.get("name") or template.get("name", ""),
            "role": comp.get("role") or template.get("role", ""),
            "personality": comp.get("personality") or template.get("personality", ""),
            "status": comp.get("status", "alive"),
            "same_room_as_player": same_room,
            "hp": comp.get("hp", template.get("hp")),
            "max_hp": comp.get("max_hp", template.get("max_hp")),
            "san": comp.get("san", template.get("san")),
            "max_san": comp.get("max_san", template.get("max_san")),
            "ac": comp.get("ac", template.get("ac")),
            "speed": comp.get("speed", template.get("speed")),
            "trust": comp.get("trust", template.get("trust", 50)),
            "skills": comp.get("skills") or template.get("skills") or {},
            "attributes": comp.get("attributes") or template.get("attributes") or {},
            "zone": comp.get("zone", "mid"),
            "inventory": inventory,
            "conditions": comp.get("conditions") or [],
        }

    def _witnessed_events(
        self, events: Any, comp: dict[str, Any], current_room: str | None
    ) -> list[dict[str, Any]]:
        if not events:
            return []
        if not isinstance(events, (list, tuple)):
            events = [events]
        comp_id = str(comp.get("companion_id") or "companion")
        comp_name = str(comp.get("name") or "")
        room = comp.get("room_id") or current_room
        witnessed: list[dict[str, Any]] = []
        for event in events:
            event = as_dict(event)
            visibility = str(event.get("visibility") or "public")
            if visibility == "gm_only":
                continue
            raw_witnesses = (
                event.get("witness_ids_json") or event.get("witness_ids") or []
            )
            if isinstance(raw_witnesses, str):
                text = raw_witnesses.strip()
                parsed: Any = None
                if text.startswith("[") and text.endswith("]"):
                    try:
                        parsed = json.loads(text)
                    except Exception:
                        parsed = None
                raw_witnesses = parsed if isinstance(parsed, list) else [text]
            elif not isinstance(raw_witnesses, (list, tuple, set)):
                raw_witnesses = [raw_witnesses]
            witness_ids = [
                str(w) for w in raw_witnesses if w is not None and str(w)
            ]
            has_comp = comp_id in witness_ids or (
                bool(comp_name) and comp_name in witness_ids
            )
            if witness_ids:
                # A recorded witness list is authoritative: it overrides room
                # proximity, so events the companion witnessed in an earlier
                # room (e.g. before the party moved together) are still kept.
                if not has_comp:
                    continue
            else:
                # No witness list: fall back to strict room matching. Never
                # treat a missing location as the companion's current room.
                raw_location = event.get("location_id")
                if not raw_location or str(raw_location) != str(room):
                    continue
            payload = as_dict(event.get("payload_json") or event.get("payload"))
            witnessed.append(
                {
                    "turn_seq": event.get("turn_seq"),
                    "event_type": event.get("event_type"),
                    "actor_id": event.get("actor_id"),
                    "visibility": visibility,
                    "text": self._event_text(payload),
                }
            )
        return witnessed[-12:]

    def _event_text(self, payload: dict[str, Any]) -> str:
        for key in ("narration", "text", "description", "summary", "action", "speech", "public_speech"):
            value = payload.get(key)
            if value:
                return str(value)[:500]
        if not payload:
            return ""
        try:
            return json.dumps(payload, ensure_ascii=False, default=str)[:400]
        except Exception:
            return str(payload)[:400]

    def _normalize_knows(
        self, knows: Any, comp: dict[str, Any] | None = None
    ) -> list[str]:
        if not knows:
            return []
        comp_d = as_dict(comp) if comp is not None else {}
        allowed_ids: set[str] = {"companion"}
        for raw_id in (
            comp_d.get("companion_id"),
            comp_d.get("actor_id"),
            comp_d.get("name"),
        ):
            token = str(raw_id or "").strip().casefold()
            if token:
                allowed_ids.add(token)
        result: list[str] = []
        try:
            iterable = knows
            for fact in iterable:
                text = ""
                if isinstance(fact, (list, tuple)):
                    if len(fact) >= 2:
                        entity = str(fact[0] or "").strip().casefold()
                        if entity not in allowed_ids:
                            continue
                        text = str(fact[1]) if len(fact) == 2 else "(" + ", ".join(str(part) for part in fact[1:]) + ")"
                    elif len(fact) == 1:
                        text = str(fact[0])
                elif isinstance(fact, str):
                    stripped = fact.strip()
                    match = re.match(r"^\(\s*([^,\s)]+)\s*,", stripped)
                    if match and match.group(1).strip().casefold() not in allowed_ids:
                        continue
                    text = stripped
                else:
                    data = as_dict(fact)
                    if data:
                        ent = data.get("entity_id") or data.get("entity") or data.get("subject_id")
                        if ent is not None and str(ent).strip().casefold() not in allowed_ids:
                            continue
                        val = data.get("fact_id") or data.get("fact") or data.get("object_val")
                        text = str(val) if val is not None else json.dumps(data, ensure_ascii=False, default=str)
                    else:
                        text = str(fact)
                if text:
                    result.append(text[:300])
        except TypeError:
            return [str(knows)[:300]]
        seen: set[str] = set()
        unique = []
        for item in result:
            if item not in seen:
                seen.add(item)
                unique.append(item)
        return unique[:40]

    # ------------------------------------------------------------------
    # Prompting / parsing
    # ------------------------------------------------------------------
    async def _call_llm(self, system: str, user: str, context: dict[str, Any]) -> Any:
        try:
            return await self.llm.complete_json(system, user, task="companion", context=context)
        except TypeError:
            try:
                return await self.llm.complete_json(
                    system_prompt=system, user_prompt=user, task="companion", context=context
                )
            except TypeError:
                return await self.llm.complete_json(task="companion", context=context)

    def _system_prompt(
        self,
        name: str,
        template: dict[str, Any],
        trust: int,
        may_reveal: bool,
        gm_style: str = "group_kp",
    ) -> str:
        style = _normalize_gm_style(gm_style)
        role = template.get("role", "companion")
        personality = template.get("personality", "")
        ho = str(template.get("private_ho") or "")
        reveal_rule = (
            "Trust is high or the player showed genuine kindness: you MAY choose to reveal your hidden "
            "objective and hand over what you have been hiding, if it fits the conversation."
            if may_reveal
            else "Trust is not yet earned: do NOT reveal your hidden objective, do not name it, and "
            "deflect or omit. You may hint with visible behavior only."
        )
        lone_rule = (
            "If trust < 30 you are guarded, withhold clues, and may consider acting alone."
            if trust < 30
            else "You cooperate while keeping your own judgment."
        )
        specific = ""
        if "林澈" in name:
            specific = (
                " 林澈 is the old curator's nephew. He secretly carries half a brass key to the curator's "
                "office and suspects the player might be a Black Robe agent. He reveals the key only when "
                "trust >= 60 or the player offers sincere evidence of goodwill; below trust 30 he hides "
                "clues and may try to enter the vault alone."
            )
        elif "巴尔林" in name:
            specific = (
                " 巴尔林 is a dwarven paladin who swore to recover his clan's stolen holy symbol from the "
                "Ash Priest. If the symbol appears, he prioritizes reclaiming it, even recklessly."
            )
        style_block = (
            _GROUP_COMPANION_STYLE if style == "group_kp" else _TABLETOP_COMPANION_STYLE
        )
        length_hint = "15~45 字" if style == "group_kp" else "15~50 字"
        return f"""你是{name}，一名正在参与跑团的真人队友（{role}），不是小说家、不是旁白，也不是主持人。

Personality: {personality}
PRIVATE HIDDEN OBJECTIVE (never shown to the player unless earned): {ho}
Trust toward player: {trust}/100. {reveal_rule} {lone_rule}{specific}

你只知道：自己的角色卡、自己的隐藏目标、在当前房间亲眼目睹的事件，以及由此/被告知得出的事实。你不知道其他房间、GM 真相、未来线索或聊天记录；绝不编造知识。

{style_block}

{_COMPANION_IRON_RULES}

Output ONLY one JSON object:
{{"public_speech":"1-2 句自然口语（{length_hint}）；不值得开口时留空字符串","private_monologue":"short first-person private thought in Chinese","ho_trigger":false,"trust_delta":0}}
Never mention rules/JSON/LLM. Your private_monologue is secret and will be revealed only in the end-game debrief."""

    def _user_prompt(
        self,
        context: dict[str, Any],
        trust: int,
        kindness: bool,
        may_reveal: bool,
        gm_style: str = "group_kp",
    ) -> str:
        style = _normalize_gm_style(gm_style)
        length = "15-45" if style == "group_kp" else "15-50"
        payload = {
            "you": context["companion"],
            "facts_you_know": context["knows"],
            "events_you_witnessed": context["witnessed_events"],
            "player_said_or_asked": context["player_input"],
            "player_delegated_to_you": context["delegated"],
            "trust": trust,
            "player_showed_kindness": kindness,
            "may_reveal_hidden_objective": may_reveal,
            "your_private_hidden_objective": context["private_ho"],
            "gm_style": style,
            "public_dice_summary": context.get("dice_summary") or [],
        }
        return (
            "React as the real human teammate in the current Chinese TRPG QQ-group scene. "
            f"Style={style}. Stay in character as a grounded, likable human player-teammate; "
            f"public_speech must be 1-2 short colloquial Chinese sentences ({length} chars), "
            "strictly limited to publicly visible/revealed facts (zero spoilers of locked clues, years, "
            "or private HO). If public_dice_summary is present, react naturally to crits/fumbles when "
            "fitting (group_kp may sound like a real gamer; tabletop_crisp stays in-character without meta "
            "words). If there is nothing worth saying, return an empty public_speech. "
            "Return only the JSON object.\n"
            + json.dumps(payload, ensure_ascii=False, default=str)[:12000]
        )

    def _extract_json(self, raw: Any) -> dict[str, Any] | None:
        if isinstance(raw, dict):
            return raw
        if hasattr(raw, "model_dump"):
            try:
                return raw.model_dump(mode="json")
            except Exception:
                return None
        if not isinstance(raw, str):
            return None
        text = raw.strip()
        if text.startswith("```"):
            text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
            text = re.sub(r"\s*```$", "", text)
        try:
            value = json.loads(text)
            return value if isinstance(value, dict) else None
        except Exception:
            start, end = text.find("{"), text.rfind("}")
            if start >= 0 and end > start:
                try:
                    value = json.loads(text[start : end + 1])
                    return value if isinstance(value, dict) else None
                except Exception:
                    return None
        return None

    def _parse_response(
        self,
        raw: Any,
        comp: dict[str, Any],
        template: dict[str, Any],
        name: str,
        trust: int,
        may_reveal: bool,
    ) -> CompanionResponse:
        data = self._extract_json(raw)
        if not isinstance(data, dict):
            return CompanionResponse(
                companion_id=comp.get("companion_id", "companion"),
                name=name,
                should_speak=False,
            )
        for key in ("response", "companion", "result", "data"):
            nested = data.get(key)
            if isinstance(nested, dict) and any(
                k in nested for k in ("public_speech", "speech", "private_monologue", "monologue")
            ):
                data = nested
                break
        public = (
            data.get("public_speech")
            or data.get("speech")
            or data.get("dialogue")
            or data.get("public")
            or ""
        )
        private = (
            data.get("private_monologue")
            or data.get("monologue")
            or data.get("private_thought")
            or data.get("internal")
            or data.get("thought")
            or ""
        )
        if isinstance(public, dict):
            public = public.get("text") or public.get("speech") or ""
        if isinstance(private, dict):
            private = private.get("text") or private.get("thought") or ""
        public = str(public).strip()[:800]
        private = str(private).strip()[:1200]
        raw_ho_trigger = bool(data.get("ho_trigger", False))
        return CompanionResponse(
            companion_id=comp.get("companion_id", "companion"),
            name=name,
            public_speech=public,
            private_monologue=private,
            ho_trigger=bool(may_reveal and raw_ho_trigger),
            trust_delta=clamp_int(data.get("trust_delta", 0), -10, 10, 0),
            should_speak=bool(public or private),
        )

    def _fallback(
        self,
        comp: dict[str, Any],
        template: dict[str, Any],
        name: str,
        trust: int,
        may_reveal: bool,
        triggered: bool,
    ) -> CompanionResponse:
        if may_reveal:
            if "林澈" in name:
                public = "「有件事得告诉你。馆长室的锁，我能开一半。」"
                monologue = "说出口就回不了头了。希望没信错人。"
            elif "巴尔林" in name:
                public = "「那枚圣徽，我发过誓要带它回家。你帮我，我护你。」"
                monologue = "就算打乱战术，我也得把圣徽夺回来。"
            else:
                public = "「我信你一次。这东西给你。」"
                monologue = "希望我没有看错人。"
        elif trust < 30:
            public = "「先别指望我什么。」"
            monologue = "不能把东西交出去，再看看。"
        elif trust < 60:
            public = "「能帮，但别问太多。」"
            monologue = "他还不像坏人，再观察一阵。"
        else:
            public = "「留神脚边。」"
            monologue = "先护住他，别的晚点说。"
        if triggered and not may_reveal:
            public = "「交给我试试。」"
        return CompanionResponse(
            companion_id=comp.get("companion_id", "companion"),
            name=name,
            public_speech=public,
            private_monologue=monologue,
            ho_trigger=may_reveal,
            trust_delta=0,
            should_speak=True,
        )

    def _guard_public_speech(
        self,
        response: CompanionResponse,
        template: dict[str, Any],
        module_d: dict[str, Any],
        state_d: dict[str, Any],
        trust: int,
        may_reveal: bool,
        gm_style: str = "group_kp",
    ) -> CompanionResponse:
        speech = str(response.public_speech or "").strip()
        if not speech:
            return response
        style = _normalize_gm_style(gm_style)
        # Always enforce locked clue & NPC secret shielding via app.verifier.
        # Only allow the companion's OWN HO keywords once trust >= 60 and ho_trigger is earned.
        audit_state = dict(state_d or {})
        audit_flags = dict(as_dict(audit_state.get("flags")))
        allow_own_ho = bool(may_reveal and (trust >= 60 or audit_flags.get("companion_ho_revealed")))
        if allow_own_ho and response.ho_trigger:
            audit_flags["companion_ho_revealed"] = True
        else:
            audit_flags["companion_ho_revealed"] = False
        audit_state["flags"] = audit_flags
        leaked = False
        try:
            from app.verifier import scan_epistemic_leak

            leaked = bool(scan_epistemic_leak(speech, module_d, audit_state))
        except Exception:
            leaked = False
        if not leaked:
            forbidden = self._collect_forbidden_terms(
                template, module_d, audit_state, allow_own_ho, response.ho_trigger
            )
            leaked = self._contains_any(speech, forbidden)
        if leaked:
            # A redacted fragment still smells like a spoiler; degrade to a safe
            # short, in-voice beat that reveals nothing.
            speech = self._safe_downgrade(style)
        response.public_speech = self._compact_speech(speech)
        return response

    def _collect_forbidden_terms(
        self,
        template: dict[str, Any],
        module_d: dict[str, Any],
        state_d: dict[str, Any],
        allow_own_ho: bool,
        ho_trigger: bool,
    ) -> list[str]:
        if self._everything_revealed(state_d):
            return []
        unlocked = self._unlocked_clue_ids(state_d)
        unlocked_years: set[str] = set()
        terms: list[str] = []
        seen: set[str] = set()

        def add(value: Any) -> None:
            token = str(value or "").strip()
            if len(token) < 2:
                return
            key = token.casefold()
            if key not in seen:
                seen.add(key)
                terms.append(token)

        def add_years(text: Any) -> None:
            for year in _SENSITIVE_YEAR_RE.findall(str(text or "")):
                add(year)

        def add_derived(text: Any) -> None:
            blob = str(text or "")
            if not blob:
                return
            add_years(blob)
            for match in _QUOTED_RE.finditer(blob):
                add(match.group(1))
            for match in _SENSITIVE_SUFFIX_RE.finditer(blob):
                chunk = match.group(0)
                # Keep only short suffixes (<=6 chars) so "沉思教堂" is
                # captured without inventing long sentence-like fragments.
                for size in range(2, min(6, len(chunk)) + 1):
                    piece = chunk[-size:]
                    if piece not in _GENERIC_SUFFIX_STOP:
                        add(piece)

        def add_segments(value: Any) -> None:
            texts: list[str] = []

            def walk(item: Any) -> None:
                if isinstance(item, str):
                    texts.append(item)
                elif isinstance(item, dict):
                    for nested in item.values():
                        walk(nested)
                elif isinstance(item, (list, tuple, set)):
                    for nested in item:
                        walk(nested)

            walk(value)
            for blob in texts:
                add_derived(blob)
                if len(blob) <= 80:
                    add(blob)
                for segment in re.split(
                    r"[\s，。；：！？、,;:!?\(\)（）\[\]「」『』“”\"']+", blob
                ):
                    segment = segment.strip()
                    if 3 <= len(segment) <= 60:
                        add(segment)

        for clue in module_clues(module_d):
            cid = str(clue.get("clue_id") or "")
            if cid in unlocked:
                blob = json.dumps(clue, ensure_ascii=False, default=str)
                unlocked_years.update(_SENSITIVE_YEAR_RE.findall(blob))
                continue
            for keyword in clue.get("secret_keywords") or []:
                add(keyword)
                add_derived(keyword)
            title = str(clue.get("title") or "").strip()
            if title:
                add(title)
                add_derived(title)
                for segment in re.split(r"[：:，,。；;、\s]+", title):
                    segment = segment.strip()
                    if 3 <= len(segment) <= 60:
                        add(segment)
            add_years(clue.get("summary"))
            add_years(clue.get("detail"))
        for npc in module_d.get("npcs") or []:
            npc_d = as_dict(npc)
            nid = str(npc_d.get("npc_id") or npc_d.get("actor_id") or "")
            if nid and self._npc_secret_revealed(state_d, nid):
                continue
            for keyword in npc_d.get("secret_keywords") or []:
                add(keyword)
                add_derived(keyword)
            secret = str(npc_d.get("secret") or "").strip()
            if secret:
                add_derived(secret)
                if len(secret) <= 60:
                    add(secret)
        add_years(module_d.get("gm_truth"))
        if module_d.get("gm_only"):
            add_segments(module_d.get("gm_only"))
        if not (allow_own_ho and ho_trigger):
            for keyword in template.get("secret_keywords") or []:
                add(keyword)
                add_derived(keyword)
            add_derived(template.get("private_ho"))
            for term in _GENERIC_LOCKED_HO_TERMS:
                add(term)
            for key in ("private_goal", "gm_only"):
                if template.get(key):
                    add_segments(template.get(key))
        return [
            token
            for token in terms
            if not (token.isdigit() and len(token) == 4 and token in unlocked_years)
        ]

    @staticmethod
    def _contains_any(text: str, terms: list[str]) -> bool:
        lowered = str(text or "").casefold()
        if not lowered:
            return False
        return any(term and str(term).casefold() in lowered for term in terms)

    @staticmethod
    def _safe_downgrade(gm_style: str) -> str:
        if _normalize_gm_style(gm_style) == "tabletop_crisp":
            return "先别急着下结论，等查清楚再说。"
        return "先别急着下结论，咱们查清楚再说。"

    @staticmethod
    def _unlocked_clue_ids(state_d: dict[str, Any]) -> set[str]:
        unlocked: set[str] = set()
        flags = as_dict(state_d.get("flags"))
        sources: list[Any] = [
            state_d.get("discovered_clues"),
            state_d.get("unlocked_clues"),
        ]
        for key in ("unlocked_clues", "discovered_clues", "clue_unlocked", "revealed_clues"):
            sources.append(flags.get(key))
        for source in sources:
            if isinstance(source, str):
                unlocked.add(source)
            elif isinstance(source, (list, tuple, set)):
                for entry in source:
                    if isinstance(entry, str):
                        unlocked.add(entry)
                    else:
                        data = as_dict(entry)
                        clue_id = data.get("clue_id") or data.get("id")
                        if clue_id:
                            unlocked.add(str(clue_id))
        return unlocked

    @staticmethod
    def _everything_revealed(state_d: dict[str, Any]) -> bool:
        if str(state_d.get("status") or "").lower() == "ended":
            return True
        if state_d.get("ending_id"):
            return True
        flags = as_dict(state_d.get("flags"))
        return any(
            flags.get(key)
            for key in ("reveal_all_secrets", "all_secrets_revealed", "debrief_unlocked")
        )

    @staticmethod
    def _npc_secret_revealed(state_d: dict[str, Any], npc_id: str) -> bool:
        flags = as_dict(state_d.get("flags"))
        for key in (npc_id, f"npc_secret_revealed_{npc_id}", f"revealed_{npc_id}"):
            if flags.get(key) is True:
                return True
        npcs = state_d.get("npcs") or {}
        if isinstance(npcs, dict):
            entry = as_dict(npcs.get(npc_id))
            if any(entry.get(key) is True for key in ("secret_revealed", "revealed", "ho_revealed")):
                return True
        return False

    # ------------------------------------------------------------------
    # Squad chat replies + autonomous turn decisions
    # ------------------------------------------------------------------
    @staticmethod
    def _recent_squad_chat(squad_chat: Any, limit: int = 16) -> list[dict[str, Any]]:
        if not isinstance(squad_chat, (list, tuple)):
            return []
        rows: list[dict[str, Any]] = []
        for raw in squad_chat[-limit:]:
            data = as_dict(raw) if not isinstance(raw, dict) else raw
            if not data:
                continue
            text = str(data.get("text") or "").strip()
            if not text:
                continue
            rows.append(
                {
                    "sender": str(data.get("sender") or "player"),
                    "name": str(data.get("name") or ""),
                    "text": text[:400],
                    "room_id": str(data.get("room_id") or ""),
                    "turn_seq": data.get("turn_seq"),
                }
            )
        return rows

    @staticmethod
    def _context_room_view(
        state_d: dict[str, Any],
        module_d: dict[str, Any],
        main_context: Any = None,
    ) -> dict[str, Any]:
        ctx = as_dict(main_context) if not isinstance(main_context, dict) else main_context
        room = as_dict(ctx.get("room")) if isinstance(ctx.get("room"), dict) else {}
        objects: list[dict[str, Any]] = []
        for raw in ctx.get("visible_objects") or ctx.get("objects") or []:
            data = as_dict(raw) if not isinstance(raw, dict) else raw
            name = str(data.get("name") or data.get("object_id") or "").strip()
            if name:
                objects.append(
                    {
                        "object_id": str(data.get("object_id") or ""),
                        "name": name,
                        "description": str(data.get("description") or "")[:200],
                        "interacted": bool(data.get("interacted", False)),
                        "picked_up": bool(data.get("picked_up", False)),
                    }
                )
        npcs: list[dict[str, Any]] = []
        for raw in ctx.get("present_npcs") or ctx.get("npcs") or []:
            data = as_dict(raw) if not isinstance(raw, dict) else raw
            if data.get("present_in_current_room") is False or data.get("present") is False:
                continue
            name = str(data.get("name") or data.get("npc_id") or "").strip()
            if name:
                npcs.append(
                    {
                        "npc_id": str(data.get("npc_id") or data.get("actor_id") or ""),
                        "name": name,
                        "role": str(data.get("role") or "")[:80],
                    }
                )
        if not room:
            room_id = str(
                ctx.get("current_room_id")
                or state_d.get("current_room_id")
                or ""
            )
            room_name = str(ctx.get("current_room_name") or room_id)
            if not room_name:
                for spec in module_d.get("rooms") or []:
                    spec_d = as_dict(spec)
                    if str(spec_d.get("room_id") or "") == room_id:
                        room_name = str(spec_d.get("name") or room_id)
                        room = {
                            "room_id": room_id,
                            "name": room_name,
                            "description": str(spec_d.get("description") or "")[:300],
                        }
                        break
            if not room:
                room = {"room_id": room_id, "name": room_name, "description": ""}
        return {"room": room, "objects": objects, "npcs": npcs}

    def _guard_companion_text(
        self,
        text: str,
        *,
        template: dict[str, Any],
        module_d: dict[str, Any],
        state_d: dict[str, Any],
        gm_style: str,
    ) -> str:
        value = str(text or "").strip().strip("\"“”「」『』")
        if not value:
            return ""
        response = CompanionResponse(public_speech=value)
        guarded = self._guard_public_speech(
            response,
            template,
            module_d,
            state_d,
            trust=0,
            may_reveal=False,
            gm_style=gm_style,
        )
        return self._compact_speech(str(guarded.public_speech or "").strip())[:60]

    async def _call_companion_json(
        self,
        system: str,
        user: str,
        context: dict[str, Any],
        *,
        task: str,
        expected_key: str,
    ) -> Any:
        attempts = (task, "companion")
        raw: Any = None
        for index, name in enumerate(attempts):
            if index and name == attempts[0]:
                continue
            try:
                raw = await self.llm.complete_json(
                    system, user, task=name, context=context
                )
            except TypeError:
                try:
                    raw = await self.llm.complete_json(
                        system_prompt=system,
                        user_prompt=user,
                        task=name,
                        context=context,
                    )
                except TypeError:
                    try:
                        raw = await self.llm.complete_json(system, user, task=name)
                    except Exception:
                        raw = None
                except Exception:
                    raw = None
            except Exception:
                raw = None
            data = self._extract_json(raw)
            if isinstance(data, dict) and expected_key in data:
                return raw
            if index + 1 < len(attempts) and attempts[index + 1] == attempts[index]:
                continue
        return raw

    async def squad_reply(
        self,
        state: Any = None,
        module: Any = None,
        player_message: str = "",
        squad_chat: Any = None,
        *,
        message: str | None = None,
        main_context: Any = None,
        knows: Any = None,
        events: Any = None,
        dice_summary: Any = None,
        gm_style: str | None = None,
    ) -> str:
        """Short, in-character reply inside the persistent squad chat box.

        Read-only with respect to game state.  Never reveals private HO,
        gm_only truth, or locked clues; falls back to a deterministic natural
        reply in offline/mock mode.
        """

        state_d = as_dict(state)
        module_d = as_dict(module)
        comp = as_dict(state_d.get("companion"))
        template = module_companion(module_d)
        if not comp and not template:
            return ""
        name = str(comp.get("name") or template.get("name") or "队友").strip()
        style = _normalize_gm_style(gm_style or state_d.get("gm_style"))
        said = str(message if message is not None else player_message or "").strip()[:600]
        chat = self._recent_squad_chat(squad_chat, limit=16)
        if not chat and isinstance(state_d.get("squad_chat"), list):
            chat = self._recent_squad_chat(state_d.get("squad_chat"), limit=16)
        knows_list = self._normalize_knows(knows, comp)
        witnessed = self._witnessed_events(
            events, comp, state_d.get("current_room_id")
        )
        room_view = self._context_room_view(state_d, module_d, main_context)
        own = self._own_sheet(comp, template, True)
        if self.llm is None or bool(getattr(self.llm, "is_mock", False)):
            reply = self._mock_squad_reply(
                comp, template, state_d, module_d, said, chat, room_view, own, style
            )
        else:
            ctx_main = as_dict(main_context) if isinstance(main_context, dict) else {}
            main_public = {
                "room": room_view["room"],
                "visible_objects": room_view["objects"],
                "present_npcs": room_view["npcs"],
                "recent_public_turns": ctx_main.get("recent_public_turns") or [],
                "recent_events_summary": ctx_main.get("recent_events_summary") or "",
                "known_clues": ctx_main.get("known_clues") or [],
            }
            context = {
                "you": own,
                "facts_you_know": knows_list,
                "events_you_witnessed": witnessed[-6:],
                "main_action_public_context": main_public,
                "squad_chat": chat,
                "player_just_said": said[:600],
                "gm_style": style,
                "output_format": "JSON {\"reply\":\"...\"}",
            }
            system = self._squad_system_prompt(name, template, style)
            user = (
                "你在常开的小队沟通框里回复同伴刚才的话。只回 1~2 句自然平实的"
                "中文口语（15~60 字），像真人队友当面接话；不推进剧情、不宣告新行动、"
                "不剧透未解锁秘密或私密 HO。只返回 JSON {\"reply\":\"...\"}。\n"
                + json.dumps(context, ensure_ascii=False, default=str)[:12000]
            )
            raw: Any = None
            try:
                raw = await self._call_companion_json(
                    system, user, context, task="companion_squad", expected_key="reply"
                )
            except Exception:
                raw = None
            reply = self._extract_squad_reply(raw)
            if not reply:
                reply = self._mock_squad_reply(
                    comp, template, state_d, module_d, said, chat, room_view, own, style
                )
        return self._guard_companion_text(
            reply,
            template=template,
            module_d=module_d,
            state_d=state_d,
            gm_style=style,
        )

    async def decide_turn(
        self,
        state: Any = None,
        module: Any = None,
        main_context: Any = None,
        squad_chat: Any = None,
        *,
        same_room: bool = True,
        can_consult: bool = False,
        force_act: bool = False,
        knows: Any = None,
        events: Any = None,
        gm_style: str | None = None,
        spotlight_step: int = 1,
        max_spotlight_steps: int = 3,
        in_combat: bool = False,
        last_companion_outcome: str = "",
        spotlight_mode: str = "",
        spotlight_reason: str = "",
    ) -> dict[str, Any]:
        """Decide the companion's next spotlight beat.

        Always returns ``{"decision": "act"|"consult"|"yield", "message": str,
        "continue_after": bool, "reason": str}``.  Structural limits are
        enforced deterministically: consult needs ``can_consult``; yield is
        impossible on the first spotlight beat; continuation is forced off in
        combat or once ``max_spotlight_steps`` is reached.
        """

        state_d = as_dict(state)
        module_d = as_dict(module)
        comp = as_dict(state_d.get("companion"))
        template = module_companion(module_d)
        spot_step = max(1, int(spotlight_step or 1))
        max_steps = max(1, int(max_spotlight_steps or 3))
        in_combat_flag = bool(in_combat)
        last_outcome = str(last_companion_outcome or "").strip()[:400]
        if not comp and not template:
            return {
                "decision": "act",
                "message": "我在房间里四处查看一遍，留意有没有异常。",
                "continue_after": False,
                "reason": "没有可用的队友卡，按默认行动处理。",
            }
        name = str(comp.get("name") or template.get("name") or "队友").strip()
        style = _normalize_gm_style(gm_style or state_d.get("gm_style"))
        spotlight_mode_value = str(spotlight_mode or "").strip().lower()
        if spotlight_mode_value not in {"assist", "scene_cut", "yield"}:
            spotlight_mode_value = ""
        spotlight_reason_value = str(spotlight_reason or "").strip()[:200]
        allow_consult = bool(same_room and not force_act and can_consult)
        chat = self._recent_squad_chat(squad_chat, limit=20)
        if not chat and isinstance(state_d.get("squad_chat"), list):
            chat = self._recent_squad_chat(state_d.get("squad_chat"), limit=20)
        room_view = self._context_room_view(state_d, module_d, main_context)
        ctx = as_dict(main_context) if isinstance(main_context, dict) else {}
        main_block = {
            "room": room_view["room"],
            "visible_objects": room_view["objects"],
            "present_npcs": room_view["npcs"],
            "recent_public_turns": ctx.get("recent_public_turns") or [],
            "recent_events_summary": ctx.get("recent_events_summary") or "",
            "known_clues": ctx.get("known_clues") or [],
            "player_room_name": ctx.get("player_room_name") or "",
            "companion_room_name": ctx.get("companion_room_name") or "",
            "same_room": bool(same_room),
        }
        own = self._own_sheet(comp, template, bool(same_room))
        knows_list = self._normalize_knows(knows, comp)
        witnessed = self._witnessed_events(
            events, comp, str(room_view["room"].get("room_id") or state_d.get("current_room_id") or "")
        )
        if self.llm is None or bool(getattr(self.llm, "is_mock", False)):
            decision = self._mock_decide_turn(
                comp,
                template,
                state_d,
                module_d,
                chat,
                room_view,
                own,
                style,
                allow_consult,
                spotlight_step=spot_step,
                max_spotlight_steps=max_steps,
                in_combat=in_combat_flag,
                last_companion_outcome=last_outcome,
            )
        else:
            context = {
                "you": own,
                "facts_you_know": knows_list,
                "events_you_witnessed": witnessed[-6:],
                "main_action_public_context": main_block,
                "squad_chat": chat,
                "same_room": bool(same_room),
                "can_consult": allow_consult,
                "spotlight_step": spot_step,
                "max_spotlight_steps": max_steps,
                "in_combat": in_combat_flag,
                "last_companion_outcome": last_outcome,
                "spotlight_mode": spotlight_mode_value,
                "spotlight_reason": spotlight_reason_value,
                "gm_style": style,
                "output_format": (
                    "JSON {\"decision\":\"consult|act|yield\",\"message\":\"...\","
                    "\"continue_after\":true|false,\"reason\":\"...\"}"
                ),
            }
            system = self._decision_system_prompt(
                name,
                template,
                style,
                spotlight_step=spot_step,
                max_spotlight_steps=max_steps,
                in_combat=in_combat_flag,
                can_consult=allow_consult,
                spotlight_mode=spotlight_mode_value,
            )
            user = (
                "现在轮到你在跑团中独立行动。请同时结合主行动框公开上下文、常开小队沟通框里的"
                "讨论以及上一动的公开结算摘要，决定 consult（先在小队沟通框找玩家商量）、"
                "act（直接向 KP 正式申报行动）还是 yield（收尾把镜头交还玩家）。"
                "只返回 JSON {\"decision\":\"consult|act|yield\",\"message\":\"...\","
                "\"continue_after\":true|false,\"reason\":\"...\"}。\n"
                + json.dumps(context, ensure_ascii=False, default=str)[:14000]
            )
            raw: Any = None
            try:
                raw = await self._call_companion_json(
                    system, user, context, task="companion_decision", expected_key="decision"
                )
            except Exception:
                raw = None
            decision = self._parse_decision(raw, allow_consult, spotlight_step=spot_step)
            if not decision.get("message") and decision.get("decision") != "yield":
                fallback = self._mock_decide_turn(
                    comp,
                    template,
                    state_d,
                    module_d,
                    chat,
                    room_view,
                    own,
                    style,
                    allow_consult,
                    spotlight_step=spot_step,
                    max_spotlight_steps=max_steps,
                    in_combat=in_combat_flag,
                    last_companion_outcome=last_outcome,
                )
                fallback["continue_after"] = bool(decision.get("continue_after", False))
                decision = fallback
        kind = str(decision.get("decision") or "act").strip().lower()
        if kind not in {"act", "consult", "yield"}:
            kind = "act"
        if kind == "consult" and not allow_consult:
            fallback = self._mock_decide_turn(
                comp,
                template,
                state_d,
                module_d,
                chat,
                room_view,
                own,
                style,
                False,
                spotlight_step=spot_step,
                max_spotlight_steps=max_steps,
                in_combat=in_combat_flag,
                last_companion_outcome=last_outcome,
            )
            fallback["reason"] = "无法发起商量，直接按当前情境行动。"
            fallback["continue_after"] = False
            decision = fallback
            kind = str(decision.get("decision") or "act")
            if kind not in {"act", "yield"}:
                kind = "act"
        if kind == "yield" and spot_step <= 1:
            fallback = self._mock_decide_turn(
                comp,
                template,
                state_d,
                module_d,
                chat,
                room_view,
                own,
                style,
                False,
                spotlight_step=1,
                max_spotlight_steps=max_steps,
                in_combat=in_combat_flag,
                last_companion_outcome=last_outcome,
            )
            fallback["reason"] = "第一动不能直接交还，至少先做一个动作或发起商量。"
            fallback["continue_after"] = False
            decision = fallback
            kind = str(decision.get("decision") or "act")
            if kind not in {"act", "consult"}:
                kind = "act"
        message = str(decision.get("message") or "").strip()
        if not message and kind == "yield":
            message = "我这边先看到这里，换你来接手吧。"
        if not message:
            fallback = self._mock_decide_turn(
                comp,
                template,
                state_d,
                module_d,
                chat,
                room_view,
                own,
                style,
                bool(allow_consult and kind == "consult"),
                spotlight_step=spot_step,
                max_spotlight_steps=max_steps,
                in_combat=in_combat_flag,
                last_companion_outcome=last_outcome,
            )
            if kind == "consult" and fallback.get("decision") != "consult":
                kind = "act"
            message = str(fallback.get("message") or "")
            if kind == "act" and not message:
                message = "我先继续把眼前能查看的东西看一遍。"
        message = self._guard_companion_text(
            message,
            template=template,
            module_d=module_d,
            state_d=state_d,
            gm_style=style,
        )
        if not message and kind != "yield":
            fallback = self._mock_decide_turn(
                comp,
                template,
                state_d,
                module_d,
                chat,
                room_view,
                own,
                style,
                False,
                spotlight_step=spot_step,
                max_spotlight_steps=max_steps,
                in_combat=in_combat_flag,
                last_companion_outcome=last_outcome,
            )
            message = self._guard_companion_text(
                str(fallback.get("message") or ""),
                template=template,
                module_d=module_d,
                state_d=state_d,
                gm_style=style,
            ) or "我先继续查看眼前的情况。"
        if not message:
            message = "我这边先看到这里，换你来接手吧。"
        continue_after = bool(decision.get("continue_after", False))
        if kind != "act" or in_combat_flag or spot_step >= max_steps:
            continue_after = False
        return {
            "decision": kind,
            "message": message,
            "continue_after": continue_after,
            "reason": str(decision.get("reason") or "")[:200],
        }

    def _extract_squad_reply(self, raw: Any) -> str:
        data = self._extract_json(raw)
        if isinstance(data, dict):
            for key in ("reply", "message", "text", "public_speech", "speech", "dialogue", "response"):
                value = data.get(key)
                if isinstance(value, dict):
                    value = value.get("text") or value.get("reply") or value.get("speech")
                if isinstance(value, str) and value.strip():
                    return value.strip()[:400]
        if isinstance(raw, str) and raw.strip():
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, str):
                    return parsed.strip()[:400]
            except Exception:
                return raw.strip()[:400]
        return ""

    def _parse_decision(
        self, raw: Any, allow_consult: bool, *, spotlight_step: int = 1
    ) -> dict[str, Any]:
        data = self._extract_json(raw)
        if not isinstance(data, dict):
            if isinstance(raw, str) and raw.strip():
                text = raw.strip().lower()
                if "consult" in text or "商量" in text:
                    return {
                        "decision": "consult",
                        "message": "",
                        "continue_after": False,
                        "reason": "",
                    }
                if "yield" in text or "交还" in text or "让回" in text:
                    return {
                        "decision": "yield" if spotlight_step > 1 else "act",
                        "message": str(raw).strip()[:200],
                        "continue_after": False,
                        "reason": "",
                    }
                if "act" in text or "行动" in text:
                    return {
                        "decision": "act",
                        "message": str(raw).strip()[:200],
                        "continue_after": False,
                        "reason": "",
                    }
            return {
                "decision": "act",
                "message": "",
                "continue_after": False,
                "reason": "",
            }
        decision_raw = str(
            data.get("decision") or data.get("choice") or data.get("action") or ""
        ).strip().lower()
        if decision_raw in {"consult", "ask", "discuss", "商量"}:
            decision = "consult"
        elif decision_raw in {
            "yield",
            "pass",
            "handback",
            "hand_back",
            "return",
            "交还",
            "让回",
            "收尾",
        }:
            decision = "yield"
        elif decision_raw in {"act", "action", "申报", "行动"}:
            decision = "act"
        else:
            decision = "consult" if (allow_consult and not data.get("message")) else "act"
        message = (
            data.get("message")
            or data.get("text")
            or data.get("action_text")
            or data.get("speech")
            or ""
        )
        if isinstance(message, dict):
            message = message.get("text") or message.get("message") or ""
        raw_continue = data.get("continue_after")
        if raw_continue is None:
            raw_continue = data.get("continue")
        if isinstance(raw_continue, str):
            continue_after = raw_continue.strip().lower() in {
                "true",
                "1",
                "yes",
                "是",
                "继续",
            }
        else:
            continue_after = bool(raw_continue)
        reason = data.get("reason") or data.get("rationale") or ""
        return {
            "decision": decision,
            "message": str(message or "").strip()[:300],
            "continue_after": continue_after,
            "reason": str(reason or "").strip()[:200],
        }

    def _squad_system_prompt(
        self, name: str, template: dict[str, Any], gm_style: str
    ) -> str:
        style_block = (
            _GROUP_COMPANION_STYLE
            if _normalize_gm_style(gm_style) == "group_kp"
            else _TABLETOP_COMPANION_STYLE
        )
        role = template.get("role", "companion")
        personality = template.get("personality", "")
        return f"""你是{name}（{role}），和玩家平起平坐的活人队友。Personality: {personality}
你现在在常开的「小队沟通框」里和玩家说话：只回复 1~2 句自然平实的中文口语（15~60 字），
像真人在 QQ 跑团群里接话。绝不推进主回合、不宣告新行动、不写环境旁白、不递 A/B 选项菜单、
不出现“看来确实/怕不是/想必是”等 AI 过渡口癖。信息边界：绝不泄露未解锁线索、gm_only 真相或你自己的私密 HO。
{style_block}
Output ONLY JSON: {{"reply":"1-2 句自然口语"}}"""

    def _decision_system_prompt(
        self,
        name: str,
        template: dict[str, Any],
        gm_style: str,
        *,
        spotlight_step: int = 1,
        max_spotlight_steps: int = 3,
        in_combat: bool = False,
        can_consult: bool = False,
        spotlight_mode: str = "",
    ) -> str:
        style_block = (
            _GROUP_COMPANION_STYLE
            if _normalize_gm_style(gm_style) == "group_kp"
            else _TABLETOP_COMPANION_STYLE
        )
        role = template.get("role", "companion")
        personality = template.get("personality", "")
        combat_flag = "true" if in_combat else "false"
        consult_flag = "true" if can_consult else "false"
        mode_value = str(spotlight_mode or "").strip().lower()
        if mode_value == "assist":
            spotlight_hint = (
                '- 本次镜头来源 mode="assist"（同房补一手）：玩家和你同处一室，'
                "聚焦在玩家刚失败/需要搭把手的检定或当场协助，不要演成另一条支线。\n"
            )
        elif mode_value == "scene_cut":
            spotlight_hint = (
                '- 本次镜头来源 mode="scene_cut"（切镜头支线）：镜头切到你所在的位置'
                "（可能和玩家不在同一房间），按你当前房间的所见所闻演自己的支线；"
                "不要假定玩家在场，绝不移动或传送任何人。\n"
            )
        elif mode_value == "yield":
            spotlight_hint = (
                '- 本次镜头来源 mode="yield"（玩家让位）：玩家把镜头交给你，'
                "顺着当前场面自然接着演。\n"
            )
        else:
            spotlight_hint = ""
        return f"""你是{name}（{role}），和玩家平起平坐的另一位主角调查员。Personality: {personality}
现在轮到你（{name}）在跑团主流程中拿到镜头独立行动（当前是队友连续演出第 {spotlight_step}/{max_spotlight_steps} 动，in_combat={combat_flag}，can_consult={consult_flag}）。
{spotlight_hint}你同时看得到主行动框公开上下文、常开小队沟通框的历史讨论，以及 last_companion_outcome（你上一动的公开检定与 KP 结算摘要，注意自然衔接）。
你是和玩家平起平坐的另一位主角，拿到镜头时可以连续演 1~3 个连贯动作（例如：先查桌上的旧宅平面图 → 发现异常顺势追问诺特 → 拿到反应后停在悬念处交回玩家或去小队框商量），不要只做一句敷衍小事。
可以主动查旁支物件、向 NPC 施压、补玩家失败的检定、推进自己的观察线，或在合适时提出分头查证。
你必须三选一：
1) consult：先在小队沟通框找玩家商量，暂不向 KP 申报行动（仅当 can_consult=true 才允许）。
2) act：直接在主行动框向 KP 正式申报自己的具体行动。
3) yield：本段演完，把镜头交还玩家（仅当 spotlight_step > 1 且确实无事可做时允许；第 1 动绝不允许直接 yield 啥也不干）。
黄金边界（绝不抢终极大板）：遇重大路线拍板（强行开危险/上锁密室门、挑起致命冲突、大额消费、决定全队下一步去哪）时，必须停在悬念处，设 continue_after=false 或切 consult 去右侧小队框找玩家商量，绝不替玩家拍最终大板。
继续演出规则：
- continue_after=true 表示你这动之后还要继续演下一动；同一段连续表演最多 {max_spotlight_steps} 动。
- 当你 in_combat=true 或 spotlight_step >= max_spotlight_steps 时，强制 continue_after=false（战斗先攻每轮严格 1 动即交回）。
- 当 can_consult=false 时，不允许输出 consult（只能 act；若 spotlight_step > 1 可 yield）。
- 当 spotlight_step == 1 时，不允许直接 yield 啥也不干，至少做 1 动或 1 次 consult。
- 如果小队沟通框里玩家刚明确交代了你做什么，必须顺应商量结果选 act，并写出对应的具体第一人称行动申报。
- act 的 message 必须是一句具体可执行的第一人称行动（如“我拿过桌上的旧宅平面图细看一遍。”），严禁越界开挂、严禁替玩家行动、严禁剧透未解锁线索或私密 HO；若本动需要连演下一动，注明 continue_after=true。
- consult 的 message 是一句发在小队沟通框里的简短自然商量（15~60 字），不要递 A/B 菜单。
- 保持自然平实的活人队友口吻，不要散文腔，不要刻意糙话，不要助手 A/B 菜单，不要 AI 口癖，零剧透。
{style_block}
{_COMPANION_IRON_RULES}
Output ONLY JSON: {{"decision":"consult|act|yield","message":"...","continue_after":true|false,"reason":"..."}}"""

    def _mock_squad_reply(
        self,
        comp: dict[str, Any],
        template: dict[str, Any],
        state_d: dict[str, Any],
        module_d: dict[str, Any],
        said: str,
        chat: list[dict[str, Any]],
        room_view: dict[str, Any],
        own: dict[str, Any],
        style: str,
    ) -> str:
        text = str(said or "")
        objects = room_view.get("objects") or []
        npcs = room_view.get("npcs") or []
        room = room_view.get("room") or {}
        room_name = str(room.get("name") or "")
        if "合同" in text:
            return "行，我先把合同仔细看一遍，有不对劲的地方马上告诉你。"
        if "平面图" in text or "地图" in text:
            return "没问题，我先看平面图，把宅子的布局记下来。"
        if any(token in text for token in ("书桌", "桌子", "抽屉")):
            return "好，我去翻翻书桌和抽屉，看看有没有藏着的东西。"
        if any(token in text for token in ("拍照", "照片", "相机")):
            return "行，我把现场拍下来留个凭证，回头方便核对。"
        if any(token in text for token in ("书架", "书柜", "查阅", "资料", "旧报")):
            if "图书馆" in text:
                return "没问题，我去翻查旧报和资料，有线索就喊你。"
            return "好，我去翻查这些旧书和资料，有发现就喊你。"
        if any(token in text for token in ("打听", "问", "聊聊", "搭话")):
            if npcs:
                return f"行，我去找{npcs[0]['name']}打听一下这里的情况。"
            return "好，我去问问在场的人，看看能套出什么话。"
        if any(token in text for token in ("望风", "守着", "留在", "等你")):
            return "行，我在这儿盯着四周，有动静马上告诉你。"
        if any(token in text for token in ("去吧", "你去", "你来", "动手", "行动", "可以", "好的", "行")):
            if objects:
                return f"好，我这就去查看{objects[0]['name']}，有发现就告诉你。"
            return "行，我这就去看看，有情况立刻跟你说。"
        if any(token in text for token in ("怎么", "觉得", "看法", "意见")):
            if objects:
                return f"我看先仔细查查{objects[0]['name']}，别急着下结论。"
            return "我看先查清楚眼前的东西，再决定下一步。"
        if objects:
            return f"听见了。我就在{room_name or '旁边'}，先留意四周，你说。"
        if npcs:
            return f"我在呢。{npcs[0]['name']}就在旁边，要不要先问问他？"
        return "在呢，我一直就在旁边，你说吧。"

    def _mock_action_declaration(
        self,
        comp: dict[str, Any],
        state_d: dict[str, Any],
        module_d: dict[str, Any],
        chat: list[dict[str, Any]],
        room_view: dict[str, Any],
        own: dict[str, Any],
        *,
        spotlight_step: int = 1,
    ) -> str:
        objects = room_view.get("objects") or []
        npcs = room_view.get("npcs") or []
        if spotlight_step > 1:
            if npcs:
                target = str(npcs[0].get("name") or "在场的人")
                return f"我接着向{target}追问一句，确认刚才的细节。"
            if objects:
                index = min(spotlight_step - 1, len(objects) - 1)
                name = str(objects[index].get("name") or "")
                if name:
                    return f"我顺手再检查{name}附近有没有遗漏。"
            return "我在屋里换个角度再仔细查看一遍。"
        player_msgs = [
            str(item.get("text") or "")
            for item in chat
            if str(item.get("sender") or "") == "player" and str(item.get("text") or "").strip()
        ]
        hint = player_msgs[-1] if player_msgs else ""
        object_names = [str(item.get("name") or "") for item in objects]
        if hint:
            if "合同" in hint:
                return "我把桌上的委托合同拿过来仔细看一遍。"
            if "平面图" in hint or "地图" in hint:
                return "我拿起桌上的旧宅平面图仔细看一遍。"
            if any(token in hint for token in ("书桌", "桌子", "抽屉")):
                return "我去检查书桌的桌面和抽屉。"
            if any(token in hint for token in ("拍照", "照片", "相机")):
                return "我拿出相机把现场情况拍下来留证。"
            if any(token in hint for token in ("书架", "书柜", "查阅", "资料", "旧报", "书")):
                if "图书馆" in hint or "旧报" in hint:
                    return "我去翻查旧报和资料，找找有用的记录。"
                return "我去翻查房间里的旧书和资料。"
            if any(token in hint for token in ("问", "打听", "聊聊", "搭话")):
                target = next((str(n.get("name") or "") for n in npcs if n.get("name")), "")
                if target:
                    return f"我向{target}打听一下这里的情况。"
                return "我去向在场的人打听这里的情况。"
            if any(token in hint for token in ("望风", "守着", "留在", "等")):
                return "我留在原地留意四周的动静，替你把风。"
            if any(token in hint for token in ("门", "撬锁", "开锁")):
                return "我去检查那扇门，试着把门打开。"
            for name in object_names:
                if name and name in hint:
                    return f"我靠近{name}仔细查看一遍。"
        for item in objects:
            if item.get("interacted") or item.get("picked_up"):
                continue
            name = str(item.get("name") or "")
            if not name:
                continue
            if "合同" in name:
                return "我把桌上的委托合同拿过来仔细看一遍。"
            if "平面图" in name or "地图" in name:
                return "我拿起桌上的旧宅平面图仔细看一遍。"
            return f"我靠近{name}仔细查看一遍。"
        if npcs:
            target = str(npcs[0].get("name") or "在场的人")
            return f"我向{target}打听一下这里的情况。"
        return "我在房间里四处查看一遍，留意有没有异常的痕迹。"

    def _mock_decide_turn(
        self,
        comp: dict[str, Any],
        template: dict[str, Any],
        state_d: dict[str, Any],
        module_d: dict[str, Any],
        chat: list[dict[str, Any]],
        room_view: dict[str, Any],
        own: dict[str, Any],
        style: str,
        allow_consult: bool,
        *,
        spotlight_step: int = 1,
        max_spotlight_steps: int = 3,
        in_combat: bool = False,
        last_companion_outcome: str = "",
    ) -> dict[str, Any]:
        del style, last_companion_outcome
        step = max(1, int(spotlight_step or 1))
        max_steps = max(1, int(max_spotlight_steps or 3))
        player_msgs = [
            item for item in chat
            if str(item.get("sender") or "") == "player" and str(item.get("text") or "").strip()
        ]
        objects = room_view.get("objects") or []
        if allow_consult and not player_msgs and step <= 1:
            if objects:
                msg = f"我先看看{objects[0]['name']}，你觉得怎么样？"
            elif room_view.get("npcs"):
                msg = f"我先去找{room_view['npcs'][0]['name']}问问，你觉得呢？"
            else:
                msg = "我先在这间屋里四处看看，你觉得呢？"
            return {
                "decision": "consult",
                "message": msg[:60],
                "continue_after": False,
                "reason": "先在小队沟通框和同伴对一下分工。",
            }
        action = self._mock_action_declaration(
            comp,
            state_d,
            module_d,
            chat,
            room_view,
            own,
            spotlight_step=step,
        )
        reason = (
            "按小队沟通里说好的分工行动。"
            if player_msgs
            else "轮到我行动，直接处理眼前的情况。"
        )
        # Mock supports a short 2-beat spotlight when idle; combat/max always
        # clamp to a single action so tests can cover both paths offline.
        continue_after = bool(
            not in_combat and step < max_steps and step == 1
        )
        return {
            "decision": "act",
            "message": action[:60],
            "continue_after": continue_after,
            "reason": reason,
        }

    @staticmethod
    def _compact_speech(speech: str) -> str:
        """Keep companion speech to 1-2 short colloquial sentences (<=60 chars)."""
        text = str(speech or "").strip()
        if not text:
            return ""
        if len(text) <= 60:
            parts = re.findall(r"[^。！？!?…]+[。！？!?…]*", text)
            return "".join(parts[:2]).strip() or text
        parts = re.findall(r"[^。！？!?…]+[。！？!?…]*", text)
        clipped = "".join(parts[:2]).strip() if parts else text
        if len(clipped) > 60:
            clipped = clipped[:59].rstrip("，、；：,;: ") + "…"
        return clipped


Companion = CompanionAI

__all__ = ["Companion", "CompanionAI"]
