"""Stage 3: deterministic Director (clocks, fail-forward, storylets, endings, cards).

The Director is pure/deterministic and never calls an LLM. It only exposes
public-visible room context in action cards: never locked clue titles/details.
"""
from __future__ import annotations

from typing import Any

from app.rules.models import infer_clock_visibility

from .schemas import (
    as_dict,
    clamp_int,
    module_clocks,
    module_clues,
    module_endings,
    resolve_room_spec,
)

_FAIL_FORWARD_SKILLS = {
    "侦查", "侦察", "perception", "investigation", "图书馆使用", "图书馆",
    "心理学", "insight", "聆听", "listen", "神秘学", "occult", "arcana",
    "调查", "搜索", "追踪", "survival",
}

_TRIVIAL_END_KEYS = {"require_flags", "require_unlocked_clues", "require_clock_full", "hp_zero", "san_zero"}

_NPC_QUESTION_OVERRIDES: dict[str, tuple[str, str]] = {
    "landlord_knott": ("追问前房客", "问诺特：前房客马卡里奥一家搬走前具体出过什么事？"),
    "blacksmith_lars": ("问拉尔斯经过", "问拉尔斯：哥布林是什么时候、从哪个方向把贝丝掳走的？"),
    "innkeeper_martha": ("向玛莎问补给", "问玛莎：你这里有哪些能带上路的补给，最近北边林子里有什么动静？"),
    "patron_walter": ("向沃尔特问路", "问沃尔特：北面密林和那座古老丘墓该怎么走，有什么要留意的？"),
}

_UNALIVE_TOKENS = (
    "干尸", "骸骨", "骷髅", "鼠群", "不死", "亡灵", "尸体", "死尸", "尸骸",
    "undead", "skeleton", "corpse", "swarm", "ghost", "zombie",
)


def _has_any(text: str, tokens: tuple[str, ...]) -> bool:
    return any(token in text for token in tokens)


def _clean_destination_name(raw: str) -> str:
    text = str(raw or "").strip()
    for prefix in ("前往", "返回", "退回", "走进", "走出", "推开", "沿", "循"):
        if text.startswith(prefix):
            text = text[len(prefix):].lstrip(" ·-—")
    for token in ("与", "和", "，", ",", "（", "("):
        if token in text:
            head = text.split(token, 1)[0].strip()
            if len(head) >= 2:
                text = head
                break
    return text or str(raw or "").strip()


def _object_action_spec(obj: dict[str, Any]) -> dict[str, Any]:
    """Classify a visible room object into a concrete, player-like action."""

    name = str(obj.get("name") or obj.get("object_id") or "").strip()
    oid = str(obj.get("object_id") or "").strip()
    desc = str(obj.get("description") or "")
    primary = f"{name} {oid}".lower()
    blob = f"{primary} {desc}".lower()

    if bool(obj.get("locked")):
        if _has_any(primary, ("石像后", "雕像后")) or _has_any(primary, ("暗门", "石门")):
            return {
                "kind": "lock",
                "label": "检查石像后的石门",
                "action_text": "绕到石像后面看看那道石门轮廓，试着找找能嵌合或开启的地方",
                "skill_key": "lock",
            }
        if _has_any(primary, ("储藏", "门", "锁", "door")):
            return {
                "kind": "lock",
                "label": "试开锁着的门",
                "action_text": "先贴近那扇锁着的门听听里面有没有动静，再翻出钥匙串或开锁工具试着把锁打开",
                "skill_key": "lock",
            }
        return {
            "kind": "lock",
            "label": "试着打开锁着的物件",
            "action_text": "蹲下来看看锁扣和缝隙，先听听里面有没有响动，再用工具试着撬开",
            "skill_key": "lock",
        }

    if _has_any(primary, ("合同", "委托", "支票", "契约", "协议", "commission", "contract")):
        if _has_any(blob, ("现钞", "现金", "预付", "钥匙")):
            return {
                "kind": "object",
                "label": "翻合同收现钞",
                "action_text": "拿过委托合同仔细翻一遍，顺便把桌上的现钞和钥匙收起来",
                "skill_key": "doc",
            }
        return {
            "kind": "object",
            "label": "细看合同条款",
            "action_text": "拿过这份合同仔细翻一遍，看看条款和落款有没有问题",
            "skill_key": "doc",
        }

    if _has_any(primary, ("平面图", "地图", "草图", "简图", "蓝图", "plan", "map")):
        if _has_any(primary, ("草图", "简图")):
            return {
                "kind": "object",
                "label": "看草图问详情",
                "action_text": "凑近看看这张草图，对照上面的房间标记和修改痕迹",
                "skill_key": "doc",
            }
        return {
            "kind": "object",
            "label": "看平面图问细节",
            "action_text": "凑近细看这份平面图，留意楼层结构和有没有标注地下室",
            "skill_key": "doc",
        }

    if _has_any(primary, ("足迹", "脚印", "爪印", "拖痕", "拖拽痕", "痕迹", "发带", "丝带", "tracks")):
        if _has_any(primary, ("发带", "丝带", "ribbon")):
            return {
                "kind": "object",
                "label": "看荆棘上的发带",
                "action_text": "凑近看看缠在荆棘上的那截发带，确认是谁留下的、指向哪个方向",
                "skill_key": "perception",
            }
        return {
            "kind": "object",
            "label": "蹲下辨认足迹",
            "action_text": "蹲下细看地上的足迹和拖痕，辨清人数、方向和大概过去多久",
            "skill_key": "perception",
        }

    if _has_any(primary, ("装备箱", "工具箱", "急救", "补给", "行囊", "提灯", "supply", "kit")):
        return {
            "kind": "object",
            "label": "清点装备箱",
            "action_text": "打开应急装备箱清点一下，把防风提灯和急救包带上",
            "skill_key": None,
        }

    if _has_any(primary, ("鼠群", "老鼠", "黑鼠", "rat")):
        return {
            "kind": "object",
            "label": "举灯逼退鼠群",
            "action_text": "把提灯举高照向煤堆，慢慢把躁动的鼠群逼开",
            "skill_key": None,
        }
    if _has_any(primary, ("匕首", "飞刀", "dagger")):
        return {
            "kind": "object",
            "label": "闪身躲开飞刀",
            "action_text": "先侧身避开悬在半空的匕首，看准时机抓住刀柄把它夺下来",
            "skill_key": None,
        }
    if _has_any(primary, ("陷阱", "压板", "scythe", "trap")):
        return {
            "kind": "object",
            "label": "停下看地上石板",
            "action_text": "先停在原地别往前走，仔细看地上哪几块石板不太对劲",
            "skill_key": "perception",
        }
    if _has_any(primary, ("白骨", "骸骨", "尸")):
        return {
            "kind": "object",
            "label": "远远看清瓦砾下",
            "action_text": "先站在安全的地方看清瓦砾下压着的是什么，别急着靠近",
            "skill_key": "perception",
        }
    if _has_any(primary, ("墙纸", "墙壁", "砖墙", "灰泥", "壁纸", "wallpaper")):
        if _has_any(primary, ("砖墙", "灰泥", "brick")):
            return {
                "kind": "object",
                "label": "敲墙听空响",
                "action_text": "伸手轻敲那面偏新的灰泥砖墙，听声音是不是发空，再摸一摸砖缝",
                "skill_key": "perception",
            }
        return {
            "kind": "object",
            "label": "看看渗液的墙纸",
            "action_text": "走到墙边先别碰那些鼓泡的墙纸，凑近看看渗出来的是什么",
            "skill_key": "perception",
        }
    if _has_any(primary, ("留声机", "gramophone")):
        return {
            "kind": "object",
            "label": "凑近看看留声机",
            "action_text": "走到留声机旁先别摇手柄，听听唱盘里有没有声音",
            "skill_key": "listen",
        }
    if _has_any(primary, ("天花板", "ceiling")):
        return {
            "kind": "object",
            "label": "抬头看天花板",
            "action_text": "抬头仔细看看渗水的天花板和滴下来的东西，留意楼上哪边在响",
            "skill_key": "perception",
        }
    if _has_any(primary, ("浴缸", "浴室", "tub")):
        return {
            "kind": "object",
            "label": "看看浴室浴缸",
            "action_text": "走进浴室看看那缸浑浊的水，贴近排水管听听有没有声音",
            "skill_key": "listen",
        }
    if _has_any(primary, ("石阶", "台阶", "烟气")):
        return {
            "kind": "object",
            "label": "贴着石阶听动静",
            "action_text": "蹲在石阶口先听清下面有多少人在说话，再决定怎么下去",
            "skill_key": "listen",
        }
    if _has_any(primary, ("铁笼", "牢笼", "cage")):
        return {
            "kind": "object",
            "label": "先安抚铁笼里的人",
            "action_text": "看向祭坛旁铁笼里的少女，隔着栏杆告诉她别出声，你们会救她出去",
            "skill_key": None,
        }
    if _has_any(primary, ("火盆", "brazier")):
        return {
            "kind": "object",
            "label": "观察中央火盆",
            "action_text": "先借石柱掩护看清火盆周围的情况，别急着暴露自己",
            "skill_key": "perception",
        }
    if _has_any(primary, ("壁画", "mural")):
        return {
            "kind": "object",
            "label": "看墙上的壁画",
            "action_text": "贴着墙边看一圈壁画和下面的铭文，看看讲了什么",
            "skill_key": "doc",
        }
    if _has_any(primary, ("油桶", "火油", "oil")):
        return {
            "kind": "object",
            "label": "留意柱脚油桶",
            "action_text": "看清石柱脚下那几只渗油的木桶，想想能不能用火引开敌人",
            "skill_key": "perception",
        }
    if _has_any(primary, ("石柱", "pillar")):
        return {
            "kind": "object",
            "label": "借石柱当掩体",
            "action_text": "先挪到石柱后面挡住视线，再观察厅里的敌人",
            "skill_key": None,
        }
    if _has_any(primary, ("石像", "雕像", "谜题", "statue", "puzzle")):
        return {
            "kind": "object",
            "label": "看石像基座铭文",
            "action_text": "走近石像基座，仔细读上面的谜题和铭文，先别乱动机关",
            "skill_key": "doc",
        }
    if _has_any(primary, ("纹章", "crest")):
        return {
            "kind": "object",
            "label": "看门楣上的纹章",
            "action_text": "抬头仔细看看门楣上的纹章浮雕，再留意同伴的反应",
            "skill_key": "doc",
        }
    if _has_any(primary, ("铭文", "inscription")):
        return {
            "kind": "object",
            "label": "读墙上的旧铭文",
            "action_text": "凑近墙龛辨认那段旧铭文，看看上面写了什么提示",
            "skill_key": "doc",
        }
    if _has_any(primary, ("祭坛", "altar")):
        return {
            "kind": "object",
            "label": "看清祭坛和周围",
            "action_text": "先站稳看清祭坛和四周的情况，留意那具干尸的动静再决定怎么动手",
            "skill_key": "perception",
        }
    if _has_any(primary, ("石棺台", "burial slab")):
        return {
            "kind": "object",
            "label": "查看石棺台",
            "action_text": "蹲下看看石棺台上的痕迹，判断这里之前发生过什么",
            "skill_key": "perception",
        }
    if _has_any(primary, ("石棺", "sarcophagus")):
        if _has_any(primary, ("团长", "commander")):
            return {
                "kind": "object",
                "label": "看团长石棺",
                "action_text": "先别急着碰棺盖，绕着团长石棺看看上面的铭文和摆放的东西",
                "skill_key": "perception",
            }
        return {
            "kind": "object",
            "label": "看两侧石棺",
            "action_text": "放轻脚步看看两侧那几具石棺，别乱碰棺盖",
            "skill_key": "perception",
        }
    if _has_any(primary, ("蜡笔", "图画", "drawing")):
        return {
            "kind": "object",
            "label": "翻看墙上的蜡笔画",
            "action_text": "蹲下把墙上那几张画看一遍，留意画里反复出现什么东西",
            "skill_key": "perception",
        }
    if _has_any(primary, ("暗格", "床头桌", "床头")):
        return {
            "kind": "object",
            "label": "摸床头暗格",
            "action_text": "蹲下摸摸床头桌底板和缝隙，看看有没有藏着钥匙或纸片",
            "skill_key": "perception",
        }
    if _has_any(primary, ("值班簿", "登记簿", "簿", "信笺", "邀请函", "便笺")):
        return {
            "kind": "object",
            "label": "翻开簿册看看",
            "action_text": "把这本簿册摊开翻一遍，看看最后几页记了什么、有没有被人动过",
            "skill_key": "doc",
        }
    if _has_any(primary, ("挂钟", "时钟", "钟表", "clock")):
        return {
            "kind": "object",
            "label": "看看那只挂钟",
            "action_text": "凑近看看那只挂钟，留意指针停在几点、钟壳有没有被动过",
            "skill_key": "perception",
        }
    if _has_any(primary, ("井", "well")):
        return {
            "kind": "object",
            "label": "看看井水和井沿",
            "action_text": "蹲到井边看看井水和井沿上的痕迹，留意有没有什么不对劲",
            "skill_key": "perception",
        }
    if _has_any(primary, ("货摊", "摊位", "柜台", "吧台", "stall")):
        return {
            "kind": "object",
            "label": "看看摊上的货",
            "action_text": "走到摊前看看摆出来的货和价目，顺便留意摊主的神情",
            "skill_key": None,
        }
    if _has_any(primary, ("通道", "碎石", "小径", "裂缝")):
        return {
            "kind": "object",
            "label": "看看前面的通道",
            "action_text": "先停在通道口看看前面的路通向哪里、有没有人走过的痕迹",
            "skill_key": "perception",
        }
    if _has_any(primary, ("日记", "账本", "档案", "卷宗", "剪报", "报纸", "特稿", "手稿", "租约", "书信", "信件", "记录", "文件", "旧志", "编年史", "卷轴", "旧书", "抄本", "book", "diary", "ledger", "file", "chronicle", "scroll")):
        if _has_any(blob, ("宅", "旧宅", "租约", "剪报", "特稿")):
            label, text = "翻开档案看看", "把这叠档案摊开翻一遍，看看里面有没有提到这栋宅子的旧事"
        elif _has_any(primary, ("旧志", "编年史", "chronicle")):
            label, text = "翻旧志查传说", "把这本旧志摊开翻一翻，看看里面怎么记载这附近过去的事"
        elif _has_any(primary, ("日记", "diary")):
            label, text = "翻主卧旧日记", "拿起散落的皮革日记翻开看看，留意后半本的字迹有没有变化"
        else:
            label, text = "翻开纸页看看", "把这叠纸页摊开翻一遍，看看里面有没有提到和眼前这事有关的旧事"
        return {"kind": "object", "label": label, "action_text": text, "skill_key": "doc"}
    if _has_any(primary, ("木片", "石板", "涂鸦", "slate")):
        return {
            "kind": "object",
            "label": "辨认上面的记号",
            "action_text": "捡起旁边那几块碎片仔细辨认上面的记号，看看有没有提示",
            "skill_key": "perception",
        }
    if _has_any(primary, ("告示", "星历", "notice")):
        return {
            "kind": "object",
            "label": "看告示核时间",
            "action_text": "凑到告示板前看清上面的字，确认今晚的时辰和附近发生了什么",
            "skill_key": "perception",
        }
    if _has_any(primary, ("书桌", "抽屉", "desk")):
        return {
            "kind": "object",
            "label": "翻书桌抽屉",
            "action_text": "拉开抽屉翻一遍，看看里头有没有留下的信件或钥匙",
            "skill_key": "perception",
        }
    if _has_any(primary, ("之书", "书》", "典籍", "tome")):
        return {
            "kind": "object",
            "label": "翻开旧书看看",
            "action_text": "小心翻开那本旧书看看里面写了什么，留意读之前有没有奇怪的感觉",
            "skill_key": "doc",
        }
    if _has_any(primary, ("圣匣", "匣", "盒", "chest")):
        return {
            "kind": "object",
            "label": "打开木匣看看",
            "action_text": "打开那只木匣翻一翻，看看里面装的是什么",
            "skill_key": "perception",
        }
    if _has_any(primary, ("衣柜", "柜子", "橱柜", "柜", "wardrobe", "cabinet")):
        return {
            "kind": "object",
            "label": "翻柜子找东西",
            "action_text": "打开柜门翻一翻，看看夹层和角落里有没有留下什么东西",
            "skill_key": "perception",
        }
    if _has_any(primary, ("床", "bed")):
        return {
            "kind": "object",
            "label": "先别靠近铁床",
            "action_text": "先站在门口观察那张大床和窗边的刮痕，别贸然凑到窗前",
            "skill_key": "perception",
        }
    if _has_any(primary, ("炉灶", "炉", "stove")):
        return {
            "kind": "object",
            "label": "看看熄火的炉灶",
            "action_text": "蹲到冷炉灶边拨开炉灰看看，留意灶膛和刀架里缺了什么",
            "skill_key": "perception",
        }
    if _has_any(primary, ("箱", "box")):
        return {
            "kind": "object",
            "label": "打开箱子翻一翻",
            "action_text": "打开箱子翻一翻，看看里面装着什么、有没有能带走的东西",
            "skill_key": "perception",
        }
    if _has_any(primary, ("书", "典籍", "tome")):
        return {
            "kind": "object",
            "label": "翻开旧书看看",
            "action_text": "小心翻开那本旧书看看里面写了什么，留意读之前有没有奇怪的感觉",
            "skill_key": "doc",
        }
    return {
        "kind": "object",
        "label": "走近看看眼前的东西",
        "action_text": "走近看看眼前这个东西，先观察清楚再决定要不要动手碰它",
        "skill_key": "perception",
    }


class Director:
    """Deterministic plot pacing and private-context-safe action card generator."""

    async def evaluate(
        self,
        state: Any,
        module: Any,
        outcomes: Any,
        *,
        last_clue_turn: int | None = None,
        stalls: int = 0,
        events: Any = None,
    ) -> dict[str, Any]:
        state_d = as_dict(state)
        module_d = as_dict(module)
        outcome = self._one_outcome(outcomes)
        turn_number = clamp_int(state_d.get("turn_number", 0), 0, 10_000, 0)
        flags = dict(state_d.get("flags") or {})

        clocks = self._build_clocks(state_d, module_d)
        clock_ticks = 0
        minutes = clamp_int(state_d.get("in_game_minutes", 1380), 0, 100_000, 1380)
        marker = flags.get("_clock_minute_marker")
        if not isinstance(marker, int):
            marker = clamp_int(module_d.get("start_minute", 1380), 0, 100_000, 1380)
        from .referee import is_ooc_query

        is_ooc = bool(
            outcome.get("is_ooc")
            or (state_d.get("flags") or {}).get("_is_ooc_turn")
            or is_ooc_query(
                str(
                    outcome.get("player_input")
                    or outcome.get("text")
                    or outcome.get("input")
                    or ""
                )
            )
        )
        if is_ooc:
            # OOC meta questions must never evolve world clocks, stall
            # counters, fail-forward storylets, or endings.
            return {
                "turn_number": turn_number,
                "clocks": clocks,
                "clock_ticks": 0,
                "clock_full": [],
                "minute_marker": marker,
                "fail_forward": None,
                "storylet": None,
                "interactive": self.interactive_objects(state_d, module_d, events=events),
                "action_cards": self.action_cards(state_d, module_d, events=events),
                "ending": None,
                "turns_since_last_clue": clamp_int(
                    flags.get("_stall_count"), 0, 10_000, stalls
                ),
                "stalls": clamp_int(flags.get("_stall_count"), 0, 10_000, stalls),
                "is_ooc": True,
            }
        time_ticks = max(0, (minutes - marker) // 30) if minutes > marker else 0
        if time_ticks:
            marker = marker + time_ticks * 30
            clock_ticks += self._apply_ticks(clocks, time_ticks, reason="time")

        failed = bool(outcome.get("failed_check"))
        fumble = bool(outcome.get("fumble") or outcome.get("critical_failure"))
        ruling_tier = str(outcome.get("ruling_tier") or "")
        if failed and ruling_tier in {"require_check", "hidden_check"}:
            tick_amount = 2 if (fumble or bool(outcome.get("escalated"))) else 1
            clock_ticks += self._apply_ticks(clocks, tick_amount, reason="failed_roll")

        completed = [c for c in clocks if c.get("max_ticks") and c["ticks"] >= c["max_ticks"]]
        storylet = None
        if completed:
            storylet = self._clock_storylet(completed[0], module_d, turn_number)

        turns_since_last_clue = None
        if last_clue_turn is not None:
            turns_since_last_clue = max(0, turn_number - last_clue_turn)
        if turns_since_last_clue is None:
            turns_since_last_clue = max(0, stalls)

        fail_forward = self._fail_forward(
            outcome, state_d, module_d, turns_since_last_clue, stalls, clock_ticks
        )
        if fail_forward and isinstance(fail_forward.get("cost"), dict):
            ff_ticks = clamp_int(fail_forward["cost"].get("clock_ticks", 0), 0, 6, 0)
            if ff_ticks > 0 and clock_ticks == 0:
                clock_ticks += self._apply_ticks(clocks, ff_ticks, reason="fail_forward")
                completed = [c for c in clocks if c.get("max_ticks") and c["ticks"] >= c["max_ticks"]]
                if completed and not storylet:
                    storylet = self._clock_storylet(completed[0], module_d, turn_number)

        stalled = turns_since_last_clue >= 3
        if not storylet:
            contextual_storylet = self._stall_storylet(
                state_d,
                module_d,
                turn_number,
                failed_check=failed,
                skill=str(outcome.get("skill") or ""),
                clock_ticks=clock_ticks,
                stalled=stalled,
            )
            if contextual_storylet:
                storylet = contextual_storylet
                if stalled and not fail_forward:
                    fail_forward = {
                        "active": True,
                        "reason": "stall_breaker",
                        "text": contextual_storylet.get("text")
                        or "线索主动浮出水面，但推进伴随着新的压力。",
                        "directive": contextual_storylet.get("directive")
                        or "让线索自然浮现，同时施加一个具体代价。",
                        "cost": {},
                    }

        ending = self._evaluate_ending(state_d, module_d, clocks)
        return {
            "turn_number": turn_number,
            "clocks": clocks,
            "clock_ticks": clock_ticks,
            "clock_full": [c.get("clock_id") for c in completed],
            "minute_marker": marker,
            "fail_forward": fail_forward,
            "storylet": storylet,
            "interactive": self.interactive_objects(state_d, module_d, events=events),
            "action_cards": self.action_cards(state_d, module_d, events=events),
            "ending": ending,
            "turns_since_last_clue": turns_since_last_clue,
            "stalls": stalls,
            "is_ooc": False,
        }

    # ------------------------------------------------------------------
    # Clocks / storylets
    # ------------------------------------------------------------------
    def _one_outcome(self, outcomes: Any) -> dict[str, Any]:
        if isinstance(outcomes, (list, tuple)):
            return as_dict(outcomes[-1]) if outcomes else {}
        return as_dict(outcomes)

    def _build_clocks(self, state_d: dict[str, Any], module_d: dict[str, Any]) -> list[dict[str, Any]]:
        state_clocks = state_d.get("clocks") or {}
        clocks: list[dict[str, Any]] = []
        if isinstance(state_clocks, dict):
            for clock in state_clocks.values():
                clocks.append(as_dict(clock))
        elif isinstance(state_clocks, list):
            clocks = [as_dict(c) for c in state_clocks]
        if not clocks:
            for spec in module_clocks(module_d):
                clocks.append(
                    {
                        "clock_id": spec.get("clock_id"),
                        "title": spec.get("title", ""),
                        "ticks": clamp_int(spec.get("start_ticks", 0), 0, 99, 0),
                        "max_ticks": clamp_int(spec.get("max_ticks", 6), 1, 99, 6),
                        "description": spec.get("description", ""),
                        "visible": bool(spec.get("visible", True)),
                        "visibility": infer_clock_visibility(
                            spec.get("clock_id"),
                            spec.get("title", ""),
                            ruleset=module_d.get("ruleset", ""),
                            explicit=spec.get("visibility"),
                            visible=spec.get("visible", True),
                        ),
                        "on_full": spec.get("on_full", "bad_end"),
                    }
                )
        specs = {str(spec.get("clock_id")): spec for spec in module_clocks(module_d)}
        for clock in clocks:
            clock_id = str(clock.get("clock_id") or "")
            spec = specs.get(clock_id) or {}
            if spec:
                clock.setdefault("on_full", spec.get("on_full", "bad_end"))
                if "tick_on_failure" in spec:
                    clock.setdefault("tick_on_failure", spec.get("tick_on_failure"))
            visibility = str(clock.get("visibility") or "").strip().lower()
            if visibility not in {"public", "foggy", "hidden"}:
                clock["visibility"] = infer_clock_visibility(
                    clock.get("clock_id"),
                    clock.get("title") or spec.get("title", ""),
                    ruleset=module_d.get("ruleset", ""),
                    explicit=spec.get("visibility"),
                    visible=clock.get("visible", True),
                )
            clock["max_ticks"] = clamp_int(clock.get("max_ticks", 6), 1, 99, 6)
            clock["ticks"] = clamp_int(clock.get("ticks", 0), 0, clock["max_ticks"], 0)
        return clocks

    def _apply_ticks(self, clocks: list[dict[str, Any]], amount: int, *, reason: str) -> int:
        if amount <= 0:
            return 0
        applied = 0
        for clock in clocks:
            if clock.get("tick_on_failure") is False and reason == "failed_roll":
                continue
            if clock.get("visible") is False and reason == "time":
                continue
            before = clock["ticks"]
            room = clock["max_ticks"] - before
            if room <= 0:
                continue
            added = min(room, amount)
            clock["ticks"] = before + added
            clock["last_tick_reason"] = reason
            applied = max(applied, added)
        return applied

    def _clock_storylet(
        self, clock: dict[str, Any], module_d: dict[str, Any], turn_number: int
    ) -> dict[str, Any]:
        title = clock.get("title") or clock.get("clock_id") or "危机"
        return {
            "storylet_id": f"clock_full_{clock.get('clock_id')}",
            "kind": "clock_full",
            "clock_id": clock.get("clock_id"),
            "title": f"危机爆发：{title}",
            "text": clock.get("description")
            or f"{title}已经走到尽头，局势不可逆转地升级。",
            "directive": f"描写{title}满格带来的不可逆升级，但不要直接杀死玩家；把压力转化为下一步行动的明确威胁。",
            "on_full": clock.get("on_full", "bad_end"),
            "turn_number": turn_number,
        }

    def _stall_storylet(
        self,
        state_d: dict[str, Any],
        module_d: dict[str, Any],
        turn_number: int,
        *,
        failed_check: bool = False,
        skill: str = "",
        clock_ticks: int = 0,
        stalled: bool = True,
    ) -> dict[str, Any] | None:
        discovered = self._clue_ids_from_state(state_d)
        fired = {
            str(item)
            for item in ((state_d.get("flags") or {}).get("_fired_storylets") or [])
            if item
        }
        current_room = str(state_d.get("current_room_id") or "")
        carried = self._player_item_ids(state_d)
        clue_map = {
            str(as_dict(clue).get("clue_id")): as_dict(clue)
            for clue in module_clues(module_d)
        }

        def clue_available(clue_id: str) -> bool:
            cid = str(clue_id)
            if cid in discovered:
                return False
            clue = clue_map.get(cid)
            if not clue:
                return False
            # A fail-forward scene must be physically credible. Never hand the
            # player a secret from another room or a clue whose unlock chain has
            # not been satisfied by their own discoveries.
            if str(clue.get("room_id") or "") != current_room:
                return False
            prereqs = {str(x) for x in (clue.get("prerequisite_clue_ids") or []) if x}
            if not prereqs.issubset(discovered):
                return False
            required = {str(x) for x in (clue.get("required_items") or []) if x}
            return required.issubset(carried)

        def trigger_matches(trigger: str) -> bool:
            trigger = str(trigger or "").strip().casefold()
            if not trigger:
                return stalled
            if trigger.startswith("turns_since_clue") or trigger.startswith("stall"):
                return stalled
            if trigger.startswith("enter:"):
                return trigger.split(":", 1)[1].strip() == current_room.casefold()
            if trigger == "failed_investigation":
                return failed_check and any(
                    token in str(skill).casefold()
                    for token in (
                        "侦查", "調查", "调查", "图书馆", "心理学", "聆听",
                        "搜索", "investigation", "perception", "insight", "search",
                    )
                )
            if trigger == "npc_trust_low":
                for npc in (state_d.get("npcs") or {}).values():
                    npc = as_dict(npc)
                    if npc.get("room_id") == current_room and self._num(npc.get("trust"), 50) < 30:
                        return True
                companion = as_dict(state_d.get("companion"))
                return bool(companion) and self._num(companion.get("trust"), 50) < 30
            if trigger == "boss_wounded":
                for npc in (state_d.get("npcs") or {}).values():
                    npc = as_dict(npc)
                    if (
                        npc.get("room_id") == current_room
                        and str(npc.get("attitude") or "") == "hostile"
                        and self._num(npc.get("hp"), 0) < self._num(npc.get("max_hp"), 0)
                    ):
                        return True
                return False
            if trigger == "clock_tick":
                return int(clock_ticks or 0) > 0
            return False

        for entry in module_d.get("fallback_storylets") or []:
            if not isinstance(entry, dict):
                continue
            sid = str(entry.get("id") or entry.get("storylet_id") or "")
            if sid and sid in fired:
                continue
            reveal = (
                entry.get("reveal_clue_id")
                or entry.get("clue_id")
                or entry.get("reveals_clue_id")
            )
            if reveal and not clue_available(str(reveal)):
                continue
            if not trigger_matches(str(entry.get("trigger") or "")):
                continue
            result = dict(entry)
            result.setdefault("storylet_id", sid or f"fallback_{turn_number}")
            result.setdefault("kind", "stall_breaker" if stalled else "contextual_storylet")
            result["turn_number"] = turn_number
            if reveal:
                result["reveal_clue_id"] = str(reveal)
            result.setdefault(
                "directive",
                "以环境事件/目击者动作把一条新线索送到玩家眼前，保持悬疑但绝不原地打转。",
            )
            return result

        if not stalled:
            return None

        # No contextual storylet fits: only surface a clue the player could
        # physically reach right now. Otherwise keep the pressure narrative-only.
        candidates = [
            clue
            for clue in module_clues(module_d)
            if str(clue.get("clue_id")) not in discovered
            and clue_available(str(clue.get("clue_id") or ""))
        ]
        if not candidates:
            return None
        candidates.sort(
            key=lambda c: (
                0 if c.get("tier") == "surface" else 1,
                0 if c.get("is_core") else 1,
                str(c.get("clue_id") or ""),
            )
        )
        clue = candidates[0]
        return {
            "storylet_id": f"stall_clue_{clue.get('clue_id')}",
            "kind": "stall_breaker",
            "title": "意外的发现",
            "text": "一阵响动、一张滑落的纸页或一句失言，让新的线索主动浮出水面。",
            "directive": "用环境细节自然地把这条线索递到玩家面前，不要直接说出隐藏真相。",
            "clue_id": clue.get("clue_id"),
            "reveal_clue_id": clue.get("clue_id"),
            "turn_number": turn_number,
        }

    @staticmethod
    def _clue_ids_from_state(state_d: dict[str, Any]) -> set[str]:
        found: set[str] = set()
        for entry in state_d.get("discovered_clues") or []:
            if isinstance(entry, dict):
                clue_id = entry.get("clue_id") or entry.get("id")
            else:
                clue_id = entry
            if clue_id:
                found.add(str(clue_id))
        return found

    @staticmethod
    def _player_item_ids(state_d: dict[str, Any]) -> set[str]:
        player = as_dict(state_d.get("player"))
        found: set[str] = set()
        for item in player.get("inventory") or []:
            item = as_dict(item)
            for key in ("item_id", "name"):
                if item.get(key):
                    found.add(str(item[key]))
        return found

    def _fail_forward(
        self,
        outcome: dict[str, Any],
        state_d: dict[str, Any],
        module_d: dict[str, Any],
        turns_since_last_clue: int,
        stalls: int,
        clock_ticks: int,
    ) -> dict[str, Any] | None:
        failed = bool(outcome.get("failed_check"))
        fumble = bool(outcome.get("fumble") or outcome.get("critical_failure"))
        skill = str(outcome.get("skill") or "")
        if not isinstance(skill, str):
            skill = str((outcome.get("dice_rolls") or [{}])[-1].get("skill") or "")
        progression_failure = failed and (
            fumble or any(key.casefold() in skill.casefold() for key in _FAIL_FORWARD_SKILLS)
        )
        stalled = stalls >= 2 or turns_since_last_clue >= 3
        if not progression_failure and not stalled:
            return None
        clock_note = clock_ticks if clock_ticks else 1
        if fumble:
            text = (
                "某个动作彻底失了准头，回声在暗处荡开。代价已经落下，"
                "但混乱中也露出一道不该被忽略的缝隙。"
            )
            directive = (
                "失败不是死路：让角色仍然得到一条残缺线索或新方向，但付出明确代价——"
                f"危机时钟再推进 {clock_note} 格，动静引来注意，或精神受到冲击。"
            )
        else:
            text = (
                "你没有立刻得到想要的答案。某处被忽略的细节却悄悄显出轮廓，"
                "与此同时，时间的重量又向这里压近了一寸。"
            )
            directive = (
                "检定失败也要把故事向前推：给出部分线索、替代路径或新的目击者，"
                "并施加具体代价（时间流逝、危机时钟推进、被巡逻者注意）。绝不写‘无路可走’。"
            )
        return {
            "active": True,
            "reason": "critical_progression_failure" if progression_failure else "stall_breaker",
            "skill": skill,
            "text": text,
            "directive": directive,
            "cost": {"clock_ticks": 0 if clock_ticks else 1, "noise": True},
            "never_dead_end": True,
        }

    # ------------------------------------------------------------------
    # Ending evaluation
    # ------------------------------------------------------------------
    def _evaluate_ending(
        self, state_d: dict[str, Any], module_d: dict[str, Any], clocks: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        player = as_dict(state_d.get("player"))
        hp = self._num(player.get("hp"), 1)
        san_raw = player.get("san")
        san = self._num(san_raw, 1) if san_raw is not None else None
        flags = state_d.get("flags") or {}
        discovered = set(state_d.get("discovered_clues") or [])
        clock_map = {c.get("clock_id"): c for c in clocks}
        endings = module_endings(module_d)
        matched: list[dict[str, Any]] = []

        for spec in endings:
            used = False
            require_flags = spec.get("require_flags") or {}
            if isinstance(require_flags, dict) and require_flags:
                used = True
                if not all(flags.get(k) == v for k, v in require_flags.items()):
                    continue
            require_clues = spec.get("require_unlocked_clues") or []
            if require_clues:
                used = True
                if not set(require_clues).issubset(discovered):
                    continue
            require_clock = spec.get("require_clock_full")
            if require_clock:
                used = True
                clock = clock_map.get(require_clock)
                if not clock or clock["ticks"] < clock["max_ticks"]:
                    continue
            if spec.get("hp_zero"):
                used = True
                if hp > 0:
                    continue
            if spec.get("san_zero"):
                used = True
                if san is None or san > 0:
                    continue
            if used:
                matched.append(spec)

        if matched:
            matched.sort(
                key=lambda s: (
                    -clamp_int(s.get("priority", 0), -999, 999, 0),
                    -self._kind_rank(s.get("kind")),
                )
            )
            return self._ending_payload(matched[0], auto_triggered=False)

        # Death/sanity/clock forced bad end even if the module omitted a spec.
        forced_reason = ""
        if hp <= 0:
            forced_reason = "hp_zero"
        elif san is not None and san <= 0:
            forced_reason = "san_zero"
        else:
            full = [c for c in clocks if c["ticks"] >= c["max_ticks"]]
            if full:
                forced_reason = "clock_full"
                on_full = full[0].get("on_full")
                for spec in endings:
                    if spec.get("ending_id") == on_full:
                        return self._ending_payload(spec, auto_triggered=True, forced_reason=forced_reason)
        if forced_reason:
            bad = [s for s in endings if s.get("kind") == "bad_end"]
            bad.sort(key=lambda s: -clamp_int(s.get("priority", 0), -999, 999, 0))
            if bad:
                return self._ending_payload(bad[0], auto_triggered=True, forced_reason=forced_reason)
            return {
                "ending_id": "bad_end",
                "kind": "bad_end",
                "title": "坏结局",
                "summary": "故事在黑暗中落下帷幕，角色没能撑过最后一刻。",
                "priority": 0,
                "auto_triggered": True,
                "forced_reason": forced_reason,
            }
        return None

    def _ending_payload(
        self, spec: dict[str, Any], *, auto_triggered: bool, forced_reason: str = ""
    ) -> dict[str, Any]:
        return {
            "ending_id": spec.get("ending_id"),
            "kind": spec.get("kind", "normal_end"),
            "title": spec.get("title", ""),
            "summary": spec.get("summary", ""),
            "priority": clamp_int(spec.get("priority", 0), -999, 999, 0),
            "auto_triggered": auto_triggered,
            "forced_reason": forced_reason,
        }

    def _kind_rank(self, kind: Any) -> int:
        return {"bad_end": 1, "normal_end": 2, "true_end": 3}.get(str(kind), 0)

    def _num(self, value: Any, default: int) -> int:
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default

    # ------------------------------------------------------------------
    # Public interactive context + action cards
    # ------------------------------------------------------------------
    def _visible_npc_ids(
        self, state_d: dict[str, Any], module_d: dict[str, Any], events: Any = None
    ) -> set[str]:
        """Datalog-derived NPC ids visible to the player in its room.

        An NPC whose ``room_id`` was silently set to the player's room without
        a formal reveal/witnessed performance fact is NOT visible.
        """
        raw_events = events
        if raw_events is None:
            raw_events = state_d.get("events") or []
        try:
            from app.verifier.datalog import derive_visible_npcs

            return set(derive_visible_npcs(state_d, module_d, raw_events, "player"))
        except Exception:
            return set()

    def interactive_objects(
        self, state: Any, module: Any, *, events: Any = None
    ) -> dict[str, Any]:
        state_d = as_dict(state)
        module_d = as_dict(module)
        current = state_d.get("current_room_id")
        room_spec = resolve_room_spec(module_d, state_d, current)
        room_objects = state_d.get("room_objects") or {}
        live_objects: dict[str, dict[str, Any]] = {}
        if isinstance(room_objects, dict):
            container = room_objects.get(current) or {}
            if isinstance(container, dict):
                for key, obj in container.items():
                    obj = as_dict(obj)
                    live_objects[str(obj.get("object_id") or key)] = obj
            elif isinstance(container, list):
                for obj in container:
                    obj = as_dict(obj)
                    live_objects[str(obj.get("object_id"))] = obj
        objects: list[dict[str, Any]] = []
        for spec in room_spec.get("objects") or []:
            spec = as_dict(spec)
            obj_id = str(spec.get("object_id"))
            live = live_objects.get(obj_id) or {}
            if live.get("discovered") is False or live.get("hidden") is True:
                continue
            if spec.get("hidden") is True and live.get("discovered") is not True:
                continue
            objects.append(
                {
                    "object_id": obj_id,
                    "name": spec.get("name") or live.get("name") or obj_id,
                    "description": spec.get("description", ""),
                    "locked": bool(live.get("locked", spec.get("locked", False))),
                    "interacted": bool(live.get("interacted", False)),
                }
            )
        unlocked_pairs: set[frozenset[str]] = set()
        raw_unlocked = list(state_d.get("unlocked_doors") or [])
        raw_unlocked.extend((state_d.get("flags") or {}).get("unlocked_doors") or [])
        for entry in raw_unlocked:
            pair = entry.get("pair", "") if isinstance(entry, dict) else str(entry)
            if "|" in pair:
                a, b = pair.split("|", 1)
                unlocked_pairs.add(frozenset({a, b}))
        exits = []
        for spec in room_spec.get("exits") or []:
            spec = as_dict(spec)
            to_room = str(spec.get("to_room_id") or "")
            is_unlocked = frozenset({str(current or ""), to_room}) in unlocked_pairs
            exits.append(
                {
                    "room_id": spec.get("to_room_id"),
                    "to_room_id": spec.get("to_room_id"),
                    "name": spec.get("name") or spec.get("to_room_id"),
                    "locked": bool(spec.get("locked", False)) and not is_unlocked,
                }
            )
        visible_ids = self._visible_npc_ids(state_d, module_d, events)
        raw_npcs = state_d.get("npcs") or {}
        if isinstance(raw_npcs, dict):
            npc_items = list(raw_npcs.items())
        else:
            npc_items = [(None, item) for item in (raw_npcs or [])]
        npcs = []
        for key, raw_npc in npc_items:
            npc = as_dict(raw_npc)
            if not npc:
                continue
            npc_id = str(npc.get("npc_id") or npc.get("actor_id") or key or "")
            identifiers = {
                token
                for token in (
                    npc_id,
                    str(npc.get("actor_id") or ""),
                    str(key or ""),
                )
                if token
            }
            if not identifiers & visible_ids:
                continue
            if npc.get("room_id") == current and npc.get("status", "alive") == "alive":
                npcs.append(
                    {
                        "npc_id": npc.get("npc_id") or npc_id,
                        "name": npc.get("name"),
                        "role": npc.get("role", ""),
                        "attitude": npc.get("attitude", "neutral"),
                    }
                )
        return {"objects": objects, "exits": exits, "npcs": npcs}

    def action_cards(
        self, state: Any, module: Any, outcomes: Any = None, *, events: Any = None
    ) -> list[dict[str, Any]]:
        state_d = as_dict(state)
        module_d = as_dict(module)
        companion = as_dict(state_d.get("companion"))
        current = state_d.get("current_room_id")
        context = self.interactive_objects(state_d, module_d, events=events)
        room_spec = resolve_room_spec(module_d, state_d, current)
        room_name = str(room_spec.get("name") or current or "这里")
        buckets: dict[str, list[dict[str, Any]]] = {
            "object": [],
            "object_extra": [],
            "npc": [],
            "companion": [],
            "exit": [],
            "environment": [],
        }
        seen_text: set[str] = set()
        seen_label: set[str] = set()

        def add_card(group: str, card: dict[str, Any]) -> None:
            label = str(card.get("label") or "").strip()[:24]
            action_text = str(card.get("action_text") or "").strip()
            if not label or not action_text:
                return
            if action_text in seen_text or label in seen_label:
                return
            seen_text.add(action_text)
            seen_label.add(label)
            buckets[group].append(
                {
                    "label": label,
                    "action_text": action_text,
                    "prompt": action_text,
                    "actor": card.get("actor", "player"),
                }
            )

        prioritized_objects = sorted(
            context["objects"], key=lambda o: (bool(o.get("interacted", False)),)
        )
        for index, obj in enumerate(prioritized_objects[:4]):
            spec = _object_action_spec(obj)
            add_card(
                "object" if index == 0 else "object_extra",
                {
                    "label": spec["label"],
                    "action_text": spec["action_text"],
                    "actor": "player",
                },
            )

        for npc in context["npcs"]:
            npc_id = str(npc.get("npc_id") or "")
            npc_name = str(npc.get("name") or npc_id)
            role = str(npc.get("role") or "")
            blob = f"{npc_name} {role}".lower()
            if _has_any(blob, _UNALIVE_TOKENS):
                continue
            if str(npc.get("attitude") or "neutral").lower() == "hostile":
                add_card(
                    "npc",
                    {
                        "label": f"盯住{npc_name.split('·')[0]}"[:24],
                        "action_text": f"压低身子盯住{npc_name}，先看清它想干什么再决定动手还是绕开",
                        "actor": "player",
                    },
                )
                continue
            override = _NPC_QUESTION_OVERRIDES.get(npc_id)
            if override is None:
                for key, value in _NPC_QUESTION_OVERRIDES.items():
                    if key in blob:
                        override = value
                        break
            if override is None and _has_any(blob, ("诺特",)):
                override = _NPC_QUESTION_OVERRIDES["landlord_knott"]
            elif override is None and _has_any(blob, ("拉尔斯",)):
                override = _NPC_QUESTION_OVERRIDES["blacksmith_lars"]
            elif override is None and _has_any(blob, ("玛莎",)):
                override = _NPC_QUESTION_OVERRIDES["innkeeper_martha"]
            elif override is None and _has_any(blob, ("沃尔特", "老猎户")):
                override = _NPC_QUESTION_OVERRIDES["patron_walter"]
            if override is not None:
                label, action_text = override
            elif _has_any(blob, ("房东", "委托人", "经纪", "雇主")):
                label = f"向{npc_name}问委托"
                action_text = f"问{npc_name}：这桩委托里还有哪些没交代清楚的细节？"
            elif _has_any(blob, ("馆员", "管理员", "书吏", "档案", "图书")):
                label = f"向{npc_name}打听旧档"
                action_text = f"向{npc_name}打听：这里有没有和这桩事相关的旧记录或档案？"
            elif _has_any(blob, ("医生", "医师", "护工", "精神")):
                label = f"问{npc_name}病人情况"
                action_text = f"向{npc_name}打听：之前送来的病人当时是什么情况？"
            elif _has_any(blob, ("商人", "老板娘", "店主", "补给", "酒馆")):
                label = f"向{npc_name}问补给"
                action_text = f"问{npc_name}：你这里有什么能用的补给，最近听过什么风声？"
            else:
                label = f"向{npc_name}打听"
                action_text = f"走过去和{npc_name}搭话，打听这里最近出过什么怪事"
            add_card(
                "npc",
                {
                    "label": label,
                    "action_text": action_text,
                    "actor": "player",
                },
            )

        companion_present = bool(
            companion
            and str(companion.get("status", "alive")).lower() in {"alive", "active", ""}
            and companion.get("room_id") == current
        )
        if companion_present:
            comp_name = str(companion.get("name") or "队友")
            has_contract = any(
                _has_any(
                    f"{obj.get('name', '')} {obj.get('description', '')}".lower(),
                    ("合同", "委托", "支票"),
                )
                for obj in context["objects"]
            )
            if "艾琳" in comp_name:
                label = "问艾琳怎么看"
                action_text = (
                    "问艾琳刚才看合同有没有留意到什么不对劲的地方"
                    if has_contract
                    else "问艾琳对眼前这情况怎么看，有没有留意到什么不对劲的地方"
                )
            elif "格雷戈" in comp_name:
                label = "问格雷戈怎么看"
                has_lars = any("拉尔斯" in str(n.get("name") or "") for n in context["npcs"])
                action_text = (
                    "问格雷戈怎么看拉尔斯刚才说的经过，有没有发现不对劲的地方"
                    if has_lars
                    else "问格雷戈对眼前这情况怎么看，有没有看出什么门道"
                )
            else:
                label = f"问{comp_name}意见"
                action_text = f"问{comp_name}怎么看眼前的情况，有没有注意到什么细节"
            add_card(
                "companion",
                {
                    "label": label,
                    "action_text": action_text,
                    "actor": "companion",
                },
            )

        room_names = {
            str(r.get("room_id") or ""): str(r.get("name") or r.get("room_id") or "")
            for r in (module_d.get("rooms") or [])
            if isinstance(r, dict)
        }
        for exit_spec in context["exits"]:
            if exit_spec.get("locked"):
                continue
            to_room = str(exit_spec.get("to_room_id") or "")
            dest_name = room_names.get(to_room) or _clean_destination_name(
                str(exit_spec.get("name") or to_room)
            )
            short_dest = _clean_destination_name(dest_name)
            add_card(
                "exit",
                {
                    "label": f"去{short_dest}"[:24],
                    "action_text": f"起身离开这里，直接去{dest_name}看看情况",
                    "actor": "player",
                },
            )
            break

        add_card(
            "environment",
            {
                "label": "停下听听动静",
                "action_text": f"先停下动作，听听{room_name}里有什么声响，判断有没有人靠近",
                "actor": "player",
            },
        )
        add_card(
            "environment",
            {
                "label": "扫一眼房间角落",
                "action_text": f"站在原地扫一眼{room_name}的四角和门口，留意有没有刚才没注意到的变化",
                "actor": "player",
            },
        )
        add_card(
            "environment",
            {
                "label": "摸摸随身装备",
                "action_text": "把随身的工具和武器摸一遍，确认都带在身上再动身",
                "actor": "player",
            },
        )

        selected: list[dict[str, Any]] = []
        chosen_texts: set[str] = set()

        def take(card: dict[str, Any]) -> None:
            if len(selected) >= 3:
                return
            text = str(card.get("action_text") or "")
            if text in chosen_texts:
                return
            chosen_texts.add(text)
            selected.append(card)

        for group in ("object", "npc", "companion", "exit", "environment"):
            if buckets[group]:
                take(buckets[group][0])
        leftovers: list[dict[str, Any]] = []
        for group in ("object_extra", "object", "npc", "companion", "exit", "environment"):
            leftovers.extend(buckets[group][1:] if group in {"object", "npc", "companion", "exit", "environment"} else buckets[group])
        for extra in leftovers:
            if len(selected) >= 3:
                break
            take(extra)

        try:
            from app.verifier import redact_epistemic_leak

            state_json = state.model_dump(mode="json") if hasattr(state, "model_dump") else state_d
            for card in selected:
                for key in ("label", "action_text", "prompt"):
                    if card.get(key):
                        card[key] = redact_epistemic_leak(str(card[key]), module_d, state_json)
        except Exception:
            pass
        return selected[:3]

    def _pick(self, *candidates: str, ruleset: str = "coc7e") -> str:
        if not candidates:
            return ""
        if str(ruleset).lower().startswith("dnd") and len(candidates) >= 2:
            return candidates[1]
        return candidates[0]

    def _best_skill(self, skills: Any, ruleset: str) -> tuple[str | None, int | None]:
        if not isinstance(skills, dict) or not skills:
            return None, None
        best_name, best_value, best_score = None, None, -1
        for name, value in skills.items():
            try:
                number = int(float(value))
            except (TypeError, ValueError):
                continue
            score = number if ruleset == "coc7e" else self._chance(number, ruleset)
            if score > best_score:
                best_name, best_value, best_score = str(name), number, score
        return best_name, best_value

    def _chance(self, value: int | float | None, ruleset: str) -> int:
        if value is None:
            return 50
        try:
            number = int(float(value))
        except (TypeError, ValueError):
            return 50
        if ruleset == "coc7e":
            return clamp_int(number, 5, 99, 50)
        if number > 20:
            return clamp_int(number, 5, 95, 50)
        modifier = (number - 10) // 2 if number >= 11 else number
        return clamp_int(50 + modifier * 5, 5, 95, 50)


__all__ = ["Director"]
