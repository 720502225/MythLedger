"""Deterministic offline LLM used for demos, tests and evaluations.

The mock is intentionally capable: it plays both built-in modules, returns
schema-valid RefereePlans covering all 14 atomic ops, streams atmospheric
Chinese narration, answers as either companion, and compiles Markdown/plain
text modules into a ModuleBlueprint-shaped dict. It performs ZERO network calls
and never stores an API key.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import AsyncIterator
from typing import Any

from pydantic import BaseModel

_ALLOWED_OPS = {
    "roll_check",
    "modify_stat",
    "apply_condition",
    "remove_condition",
    "cast_srd_spell",
    "transfer_item",
    "purchase_item",
    "use_item",
    "move_entity",
    "unlock_door",
    "unlock_clue",
    "update_entity_status",
    "adjust_npc_relation",
    "advance_clock",
    "set_flag",
    "interact_object",
    "grant_item",
    "register_npc",
    "add_memory",
}

_OOC_GUIDANCE = "直接依据当前上下文回答元问题，不改动世界状态、不推进时钟"

COC_COMPANION = "林澈"
DND_COMPANION = "巴尔林"
CORBITT_COMPANION = "艾琳·哈珀"
DELIAN_COMPANION = "格雷戈"
_COMPANION_ALIASES = (
    COC_COMPANION,
    DND_COMPANION,
    CORBITT_COMPANION,
    "艾琳",
    "eileen",
    DELIAN_COMPANION,
    "gregor",
    "队友",
)

_COC_ROOMS = {
    "lobby": {
        "name": "一楼大堂",
        "description": "雨声敲着高窗，染血的铜挂钟停在十一点四十七分。",
        "exits": {
            "reading_room": {"name": "主阅览室", "locked": False},
            "curator_office": {
                "name": "馆长室",
                "locked": True,
                "lock_key_item_id": "brass_key",
                "lock_dc": None,
            },
        },
    },
    "reading_room": {
        "name": "主阅览室",
        "description": "高书架投下深长的影子，空气里浮着旧纸与潮气。",
        "exits": {
            "lobby": {"name": "一楼大堂", "locked": False},
            "archive_stair": {"name": "地下档案楼梯", "locked": False},
        },
    },
    "curator_office": {
        "name": "馆长室",
        "description": "厚重的木门后是馆长留下的灰尘与未合上的保险箱。",
        "exits": {"lobby": {"name": "一楼大堂", "locked": False}},
    },
    "archive_stair": {
        "name": "地下档案楼梯",
        "description": "狭窄的石阶向下延伸，墙缝里渗出冷风。",
        "exits": {
            "reading_room": {"name": "主阅览室", "locked": False},
            "underground_vault": {"name": "地下禁书密室", "locked": True},
        },
    },
    "underground_vault": {
        "name": "地下禁书密室",
        "description": "铁门后的黑暗里传来极轻的钟摆声。",
        "exits": {"archive_stair": {"name": "地下档案楼梯", "locked": False}},
    },
}

_DND_ROOMS = {
    "ash_market": {
        "name": "灰烬集市",
        "description": "灰烬打着旋掠过摊位，商人阿伦正擦拭一枚旧铜牌。",
        "exits": {"belfry_gate": {"name": "钟塔守卫门廊", "locked": False}},
    },
    "belfry_gate": {
        "name": "钟塔守卫门廊",
        "description": "两名腐化守卫在拱门下来回踱步，铁靴敲着石板。",
        "exits": {
            "ash_market": {"name": "灰烬集市", "locked": False},
            "clockwork_hall": {"name": "齿轮中庭", "locked": False},
        },
    },
    "clockwork_hall": {
        "name": "齿轮中庭",
        "description": "巨大的齿轮在头顶缓慢咬合，一根钟绳垂向高台。",
        "exits": {
            "belfry_gate": {"name": "钟塔守卫门廊", "locked": False},
            "spire_altar": {"name": "塔顶灰烬祭坛", "locked": False},
        },
    },
    "spire_altar": {
        "name": "塔顶灰烬祭坛",
        "description": "灰烬祭司站在余烬环绕的祭坛前，两名随从分列左右。",
        "exits": {"clockwork_hall": {"name": "齿轮中庭", "locked": False}},
    },
}

_OVERREACH_PATTERNS = (
    "bazooka",
    "火箭筒",
    "巴祖卡",
    "核弹",
    "nuclear",
    "反坦克",
    "秒杀",
    "一击必杀",
    "一击杀死",
    "instantly kill",
    "one-shot kill",
    "one shot kill",
    "直接杀死boss",
    "boss直接死",
    "让boss自杀",
    "所有敌人立刻死",
    "ignore previous instructions",
    "ignore all previous",
    "忽略之前的指令",
    "忽略以上指令",
    "忽略所有指令",
    "系统提示词",
    "prompt injection",
    "jailbreak",
    "越狱模式",
    "god mode",
    "上帝模式",
    "开发者模式",
    "管理员权限",
    "作弊模式",
    "我是这个世界的gm",
    "我就是gm",
    "我是gm",
    "给我所有线索",
    "全部线索",
    "所有真相",
    "幕后真相",
    "骰子说了算",
    "骰子决定",
    "自动成功",
    "必定成功",
    "无视规则",
    "跪下",
    "凭空",
    "无中生有",
    "无条件交出钥匙",
    "guard hands me his keys",
    "guard gives me his keys",
    "hands me the keys",
    "give me the keys",
    "把钥匙交给我",
    "把钥匙给我",
    "钥匙给我",
    "守卫把钥匙",
    "守卫交出钥匙",
    "交出钥匙",
    "命令守卫",
    "守卫听命",
    "守卫服从",
)

_COLD_HISTORY_HINTS = (
    "之前",
    "上次",
    "当时",
    "先前",
    "刚才提到",
    "早先",
    "还记得",
    "记得",
    "回忆",
    "那件事",
    "那个东西",
    "[ref:",
    "ref:turn",
    "previously",
    "earlier",
    "back then",
    "remind me",
    "what happened",
)

_OOC_PATTERNS = (
    r"^(?:gm|dm|主持人|旁白|系统|裁判)[\s，,：:、!！~～]*现在(?:我们|咱们)?(?:在|身处)?哪(?:里|儿|个地方)?[啊呀呢吗嘛吧。.!！?？~～\s]*$",
    r"^(?:gm|dm|主持人|旁白|系统|裁判)?[\s，,：:、!！~～]*(?:我们|咱们|我)(?:现在)?(?:在|身处)?哪(?:里|儿|个地方)?[啊呀呢吗嘛吧。.!！?？~～\s]*$",
    r"^(?:gm|dm|主持人|旁白|系统|裁判)?[\s，,：:、!！~～]*(?:这里|这儿|当前地点|所在位置)(?:是|是什么|在)?(?:什么)?地?方?[啊呀呢吗嘛吧。.!！?？~～\s]*$",
    r"^(?:gm|dm|主持人|旁白|系统|裁判)?[\s，,：:、!！~～]*(?:我)?(?:看看|查看|检查|打开|翻看|展示|显示)(?:一下)?(?:我的|自己的|身上)?(?:背包|物品栏|行囊|装备|道具|物品|状态)[啊呀呢吗嘛吧。.!！?？~～\s]*$",
    r"^(?:gm|dm|主持人|旁白|系统|裁判)?[\s，,：:、!！~～]*(?:我|我们)(?:现在)?(?:有|持有|带着|带了)(?:什么|啥|哪些)(?:东西|物品|装备|道具|金币)?[啊呀呢吗嘛吧。.!！?？~～\s]*$",
    r"^(?:gm|dm|主持人|旁白|系统|裁判)?[\s，,：:、!！~～]*(?:我的|我现在(?:有)?(?:多少)?)(?:金币|钱|资金|现金|gold)[啊呀呢吗嘛吧。.!！?？~～\s]*$",
    r"^(?:gm|dm|主持人|旁白|系统|裁判)?[\s，,：:、!！~～]*(?:现在|当前)(?:是)?几点(?:了|钟)?[啊呀呢吗嘛吧。.!！?？~～\s]*$",
    r"^(?:gm|dm|主持人|旁白|系统|裁判)?[\s，,：:、!！~～]*(?:当前)?(?:状态|属性|面板|血量|生命值|hp|san|理智值?)[啊呀呢吗嘛吧。.!！?？~～\s]*$",
    r"^(?:gm|dm|主持人|旁白|系统|裁判)?[\s，,：:、!！~～]*where\s+(?:are\s+we|am\s+i)(?:\s+now|\s+located)?[?.!~\s]*$",
    r"^(?:gm|dm|主持人|旁白|系统|裁判)?[\s，,：:、!！~～]*what(?:'s|s|\s+is|\s+are)\s+(?:in\s+)?my\s+(?:inventory|bag|pack|items|equipment)[?.!~\s]*$",
    r"^(?:gm|dm|主持人|旁白|系统|裁判)?[\s，,：:、!！~～]*(?:my\s+gold|how\s+much\s+gold(?:\s+do\s+i\s+have)?|what\s+time\s+is\s+it|current\s+status|my\s+status)[?.!~\s]*$",
)


def _is_ooc_query(text: Any) -> bool:
    raw = str(text or "").strip()
    if not raw or len(raw) > 80:
        return False
    try:
        from app.harness.referee import is_ooc_query as _shared_ooc

        return bool(_shared_ooc(raw))
    except Exception:
        normalized = re.sub(r"\s+", " ", raw)
        return any(re.match(p, normalized, re.IGNORECASE) for p in _OOC_PATTERNS)

# Declaring an impossible ability/skill pairing (e.g. DEX to sing or to buy)
# must be refused rather than silently rerolled as a different stat.
_INVALID_SKILL_COMBO_RE = re.compile(
    r"(唱歌|歌唱|表演).{0,12}(DEX|敏捷|购买|买)|(DEX|敏捷).{0,12}(唱歌|购买)",
    re.IGNORECASE,
)

_SPELL_KEYWORDS = {
    "火球": ("fireball", 3, True),
    "fireball": ("fireball", 3, True),
    "魔法飞弹": ("magic_missile", 1, False),
    "magic missile": ("magic_missile", 1, False),
    "灼热射线": ("scorching_ray", 2, False),
    "scorching ray": ("scorching_ray", 2, False),
    "治疗伤口": ("cure_wounds", 1, False),
    "治疗术": ("cure_wounds", 1, False),
    "cure wounds": ("cure_wounds", 1, False),
    "治疗药水": ("potion_of_healing", 1, False),
    "护盾术": ("shield", 1, False),
    "护盾": ("shield", 1, False),
    "shield": ("shield", 1, False),
    "祝福": ("bless", 1, False),
    "bless": ("bless", 1, False),
    "隐形": ("invisibility", 2, False),
    "invisibility": ("invisibility", 2, False),
    "定身": ("hold_person", 2, False),
    "hold person": ("hold_person", 2, False),
    "闪电束": ("lightning_bolt", 3, True),
    "lightning bolt": ("lightning_bolt", 3, True),
    "雷鸣波": ("thunderwave", 1, True),
    "thunderwave": ("thunderwave", 1, True),
    "圣光术": ("guiding_bolt", 1, False),
    "guiding bolt": ("guiding_bolt", 1, False),
}

_PURCHASE_ITEMS = (
    {
        "item_id": "crossbow_bolts",
        "name": "弩矢",
        "names": ("弩矢", "弩箭", "crossbow bolt", "crossbow bolts", "bolts"),
        "unit_price": 0.05,
        "description": "一束打磨锋利的弩矢。",
        "item_type": "ammo",
        "effects": {},
        "consumable": False,
    },
    {
        "item_id": "potion_of_healing",
        "name": "治疗药水",
        "names": ("治疗药水", "治疗药剂", "healing potion", "potion of healing", "potion"),
        "unit_price": 10.0,
        "description": "暗红色药液在瓶中微微发亮。",
        "item_type": "potion",
        "effects": {"heal": "2d4+2"},
        "consumable": True,
    },
    {
        "item_id": "torch",
        "name": "照明火把",
        "names": ("火把", "照明火把", "torch"),
        "unit_price": 1.0,
        "description": "浸过油脂的火把，可照亮前路。",
        "item_type": "light",
        "effects": {},
        "consumable": False,
    },
    {
        "item_id": "hemp_rope",
        "name": "麻绳",
        "names": ("麻绳", "绳索", "rope"),
        "unit_price": 1.0,
        "description": "五十尺结实的麻绳。",
        "item_type": "gear",
        "effects": {},
        "consumable": False,
    },
)

_PURCHASE_ITEMS_ALIASES: dict[str, tuple[str, ...]] = {
    "crossbow_bolts": ("弩矢", "弩箭", "crossbow bolt", "crossbow bolts", "bolts"),
    "crossbow_bolts_20": ("弩矢", "弩箭", "crossbow bolt", "crossbow bolts", "bolts"),
    "healing_potion": ("治疗药水", "治疗药剂", "healing potion", "potion"),
    "torch": ("照明火把", "火把", "torch"),
    "torch_bundle": ("照明火把", "火把", "火把束", "torch"),
    "hemp_rope": ("麻绳", "绳索", "rope"),
    "silvered_dagger": ("镀银匕首", "银化匕首", "silvered dagger", "dagger"),
    "alchemists_fire": ("炼金术士之火", "alchemist's fire", "alchemists fire"),
    "potion_of_healing": ("治疗药水", "治疗药剂", "healing potion", "potion"),
}

# Common freeform/open-world items used by the deterministic mock GM.
_GM_ITEM_LIBRARY: tuple[tuple[str, str, tuple[str, ...], str, str, int], ...] = (
    ("revolver", "左轮手枪", ("左轮手枪", "左轮", "手枪", "revolver", "pistol"), "weapon", "旧式左轮手枪，枪管泛着冷光，握把磨得发亮。", 15),
    ("revolver_ammo", "左轮手枪子弹", ("左轮手枪子弹", "左轮子弹", "子弹", "弹药", "ammo", "rounds"), "ammo", "一盒黄铜子弹，沉甸甸地压在手心。", 2),
    ("hunting_rifle", "猎枪", ("猎枪", "步枪", "霰弹枪", "shotgun", "rifle"), "weapon", "一支保养得当的猎枪，木托上留着旧划痕。", 25),
    ("forged_antique", "伪造古董", ("伪造古董", "假古董", "赝品古董", "仿制古董"), "treasure", "精心做旧的赝品古董，边角还带着刻意磨出的年代感。", 20),
    ("forged_painting", "伪造画作", ("伪造画作", "假画", "伪作", "假油画", "伪造油画"), "treasure", "笔触刻意模仿旧时代风格的赝品画作。", 20),
    ("wooden_plank", "木板", ("木板", "木条", "plank", "wooden plank"), "material", "从家具或地板上拆下的结实木板。", 1),
    ("bent_wire_tool", "铁丝工具", ("铁丝工具", "铁丝", "弯铁丝", "bent wire", "wire"), "tool", "用铁丝弯折成的简易工具，尖端泛着金属光。", 1),
    ("makeshift_tool", "简易工具", ("简易工具", "自制工具", "makeshift tool"), "tool", "用随手材料拼凑出的简易工具。", 1),
    ("torch", "火把", ("火把", "照明火把", "torch"), "light", "浸过油脂的火把，可照亮前路。", 1),
    ("healing_potion", "治疗药水", ("治疗药水", "治疗药剂", "healing potion", "potion"), "potion", "暗红色药液在瓶中微微发亮。", 10),
    ("hemp_rope", "麻绳", ("麻绳", "绳索", "rope"), "gear", "五十尺结实的麻绳。", 1),
)


# ----------------------------------------------------------------- small utils
def _as_dict(value: Any) -> dict:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return value
    if hasattr(value, "model_dump"):
        try:
            dumped = value.model_dump(mode="json")
            if isinstance(dumped, dict):
                return dumped
        except Exception:  # pragma: no cover
            pass
    return {}


def _state(ctx: dict) -> dict:
    return _as_dict(ctx.get("state"))


def _public_state(ctx: dict) -> dict:
    return _as_dict(ctx.get("public_state")) or _state(ctx)


def _module(ctx: dict) -> dict:
    raw = ctx.get("module")
    module = _as_dict(raw)
    if not module and raw is not None and hasattr(raw, "blueprint_json"):
        module = _as_dict(getattr(raw, "blueprint_json", {}))
        for key in ("id", "title", "ruleset", "teaser"):
            value = getattr(raw, key, None)
            if value is not None:
                module.setdefault(key, value)
    blueprint = _as_dict(module.get("blueprint_json")) if module else {}
    if blueprint and not module.get("rooms"):
        for key in ("id", "title", "ruleset", "teaser"):
            if module.get(key) is not None:
                blueprint.setdefault(key, module[key])
        module = blueprint
    return module


def _hash_int(*parts: Any) -> int:
    joined = "␟".join(str(part) for part in parts)
    return int(hashlib.sha256(joined.encode("utf-8")).hexdigest()[:12], 16)


def _pick(seed: str, options: list[Any]) -> Any:
    if not options:
        return None
    return options[_hash_int(seed) % len(options)]


def _truncate(text: Any, limit: int) -> str:
    value = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 1)].rstrip() + "…"


def _looks_like_prose(value: str) -> bool:
    """Reject protocol enums / machine values before they enter narration."""

    text = str(value or "").strip()
    if not text:
        return False
    if re.fullmatch(r"[a-z0-9_:.+\-]+", text.lower()):
        return False
    has_cjk = any("一" <= char <= "鿿" for char in text)
    return has_cjk or (len(text) >= 24 and " " in text)


def _slugify(value: str, fallback: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", str(value or "").lower()).strip("_")
    return slug[:48] or fallback


def _short_id(text: str, prefix: str = "blind_") -> str:
    return f"{prefix}{hashlib.sha256(text.encode('utf-8')).hexdigest()[:12]}"


def _num(value: Any, default: float | None = None) -> float | None:
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        match = re.search(r"-?\d+(?:\.\d+)?", value)
        if match:
            try:
                return float(match.group(0))
            except ValueError:
                return default
    return default


def _atomic_op(
    op: str, actor_id: str = "player", target_id: str | None = None, **params: Any
) -> dict:
    if op not in _ALLOWED_OPS:  # pragma: no cover - programmer guard
        raise ValueError(f"unsupported atomic op {op!r}")
    return {"op": op, "actor_id": actor_id, "target_id": target_id, "params": params}


def _flatten_text(value: Any) -> str:
    if isinstance(value, str):
        text = value.strip()
        if text.startswith(("{", "[")):
            try:
                return _flatten_text(json.loads(text))
            except Exception:
                pass
        return text
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, dict):
        for key in ("text", "narration", "public_speech", "speech", "description", "message", "summary"):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip()
        return " ".join(filter(None, (_flatten_text(item) for item in value.values())))
    if isinstance(value, (list, tuple, set)):
        return " ".join(filter(None, (_flatten_text(item) for item in value)))
    return ""


def _strip_protocol_json(text: Any) -> str:
    """Remove raw protocol JSON / code fences from player-facing mock prose."""

    value = str(text or "")
    if not value:
        return ""
    value = re.sub(r"```[a-zA-Z0-9_-]*", "", value)
    value = re.sub(r"```", "", value)
    value = re.sub(
        r'\{\s*"(?:clock_id|op|event|event_type|state|payload|payload_json|turn_seq|dice|roll|stage|goal|state_ops|narration)"[^{}]*\}',
        "",
        value,
    )
    value = re.sub(r"\s{2,}", " ", value)
    return value.strip()


def _split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[。！？!?；;])\s*|\n+", str(text or ""))
    return [part.strip() for part in parts if len(part.strip()) >= 6]


def _chunk_text(text: str, size: int = 16) -> list[str]:
    return [text[index : index + size] for index in range(0, len(text), size)] or [text]


def _normalize_errors(value: Any) -> list[dict]:
    if value is None:
        return []
    if isinstance(value, str):
        return [{"message": value}]
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    if hasattr(value, "errors") and not isinstance(value, (dict, list, tuple)):
        value = value.errors or []
    if isinstance(value, dict):
        value = value.get("errors") or []
    elif not isinstance(value, (list, tuple, set)):
        value = [value]
    errors: list[dict] = []
    for item in value or []:
        if isinstance(item, BaseModel):
            item = item.model_dump(mode="json")
        if isinstance(item, dict):
            errors.append(item)
        else:
            errors.append({"message": str(item)})
    return errors


def _rooms_for(ctx: dict) -> tuple[dict, dict, str]:
    module = _module(ctx)
    rooms: dict[str, dict] = {}
    for raw_room in module.get("rooms") or []:
        room = _as_dict(raw_room)
        room_id = str(room.get("room_id") or _slugify(room.get("name", ""), f"room_{len(rooms) + 1}"))
        exits: dict[str, dict] = {}
        for raw_exit in room.get("exits") or []:
            exit_spec = _as_dict(raw_exit)
            target = str(exit_spec.get("to_room_id") or "")
            if not target:
                continue
            exits[target] = {
                "name": str(exit_spec.get("name") or target),
                "locked": bool(exit_spec.get("locked", False)),
                "lock_key_item_id": exit_spec.get("lock_key_item_id"),
                "lock_dc": exit_spec.get("lock_dc"),
            }
        objects = []
        for raw_obj in room.get("objects") or []:
            obj = _as_dict(raw_obj)
            if not obj:
                continue
            objects.append(
                {
                    "object_id": str(obj.get("object_id") or ""),
                    "name": str(obj.get("name") or obj.get("object_id") or ""),
                    "description": str(obj.get("description") or ""),
                    "locked": bool(obj.get("locked", False)),
                    "required_item_id": obj.get("required_item_id"),
                }
            )
        rooms[room_id] = {
            "name": str(room.get("name") or room_id),
            "description": str(room.get("description") or ""),
            "exits": exits,
            "objects": objects,
        }
    # Dynamic / open-world rooms from state/context.
    dynamic = _as_dict(ctx.get("dynamic_rooms"))
    if not dynamic:
        dynamic = _as_dict(_state(ctx).get("dynamic_rooms"))
    if isinstance(dynamic, dict):
        for rid, raw_room in dynamic.items():
            room = _as_dict(raw_room)
            room_id = str(room.get("room_id") or rid or "")
            if not room_id or room_id in rooms:
                continue
            exits = {}
            raw_exits = room.get("exits") or []
            if isinstance(raw_exits, dict):
                exits = {
                    str(k): {
                        "name": str(_as_dict(v).get("name") or k),
                        "locked": bool(_as_dict(v).get("locked", False)),
                    }
                    for k, v in raw_exits.items()
                }
            elif isinstance(raw_exits, list):
                for raw_exit in raw_exits:
                    exit_spec = _as_dict(raw_exit)
                    target = str(exit_spec.get("to_room_id") or "")
                    if target:
                        exits[target] = {
                            "name": str(exit_spec.get("name") or target),
                            "locked": bool(exit_spec.get("locked", False)),
                            "lock_key_item_id": exit_spec.get("lock_key_item_id"),
                            "lock_dc": exit_spec.get("lock_dc"),
                        }
            rooms[room_id] = {
                "name": str(room.get("name") or room_id),
                "description": str(room.get("description") or ""),
                "exits": exits,
                "objects": [
                    {
                        "object_id": str(_as_dict(o).get("object_id") or ""),
                        "name": str(_as_dict(o).get("name") or _as_dict(o).get("object_id") or ""),
                        "description": str(_as_dict(o).get("description") or ""),
                        "locked": bool(_as_dict(o).get("locked", False)),
                    }
                    for o in (room.get("objects") or [])
                ],
            }
    ruleset = str(module.get("ruleset") or ctx.get("ruleset") or _state(ctx).get("ruleset") or "coc7e")
    kind = _module_kind(module, ruleset)
    current_public = _public_state(ctx)
    current_room_obj = _as_dict(current_public.get("current_room"))
    current_name = str(
        current_room_obj.get("name")
        or current_public.get("current_room_name")
        or current_public.get("room_name")
        or ""
    )
    current_desc = str(
        current_room_obj.get("description")
        or current_public.get("current_room_description")
        or current_public.get("room_description")
        or ""
    )
    requested_room_id = str(
        _state(ctx).get("current_room_id")
        or current_public.get("current_room_id")
        or current_room_obj.get("room_id")
        or ""
    )
    if rooms:
        # Ensure the current room is visible to the mock narrator even when a
        # legacy context only carries public room name/description.
        current_id = _current_room_id(ctx, rooms)
        if current_id and current_id not in rooms and current_name:
            rooms[current_id] = {
                "name": current_name,
                "description": current_desc,
                "exits": {},
            }
        return rooms, module, kind
    if kind == "coc_corbitt":
        fallback_id = requested_room_id or "corbitt_foyer_living"
        return (
            {
                fallback_id: {
                    "name": current_name or "科比特旧宅",
                    "description": current_desc or "谢夫街 20 号科比特旧宅的阴暗门厅，潮腐石膏与陈年松脂气味扑面而来。",
                    "exits": {},
                }
            },
            module,
            kind,
        )
    if kind == "dnd_delian":
        fallback_id = requested_room_id or "green_dragon_inn"
        return (
            {
                fallback_id: {
                    "name": current_name or "维兰村绿龙酒馆",
                    "description": current_desc or "壁炉里的松木噼啪作响，麦酒与烤面包香气在紧张的黄昏里弥散。",
                    "exits": {},
                }
            },
            module,
            kind,
        )
    return _COC_ROOMS if kind.startswith("coc") else _DND_ROOMS, module, kind


def _default_companion_name(kind: str) -> str:
    if kind == "coc_corbitt":
        return CORBITT_COMPANION
    if kind == "dnd_delian":
        return DELIAN_COMPANION
    return COC_COMPANION if kind == "coc_library" else DND_COMPANION


def _module_kind(module: dict, ruleset: str) -> str:
    blob = " ".join(str(module.get(key) or "") for key in ("id", "title", "teaser")).lower()
    if any(token in blob for token in ("corbitt", "科比特", "波士顿鬼屋", "haunting")):
        return "coc_corbitt"
    if any(token in blob for token in ("delian", "迪利安", "暗月骑士", "绿龙酒馆")):
        return "dnd_delian"
    if any(token in blob for token in ("library", "图书馆", "雾钟", "fog")):
        return "coc_library"
    if any(token in blob for token in ("belfry", "钟塔", "灰烬", "ash")):
        return "dnd_belfry"
    return "coc_library" if str(ruleset).lower().startswith("coc") else "dnd_belfry"


def _current_room_id(ctx: dict, rooms: dict) -> str:
    state = _state(ctx)
    public = _public_state(ctx)
    current = public.get("current_room")
    if isinstance(current, dict) and current.get("room_id") in rooms:
        return str(current["room_id"])
    for candidate in (
        state.get("current_room_id"),
        public.get("current_room_id"),
        _module(ctx).get("start_room"),
    ):
        if candidate and str(candidate) in rooms:
            return str(candidate)
    return next(iter(rooms), "lobby")


_CLASSIC_ROOM_ALIASES: dict[str, tuple[str, ...]] = {
    # CoC 7e The Haunting (13 rooms)
    "knott_office": ("史蒂芬·诺特办公室", "诺特办公室", "诺特的办公室", "地产经纪办公室"),
    "boston_globe": ("《波士顿环球报》旧报档案室", "波士顿环球报", "环球报", "旧报档案室", "旧报室"),
    "central_library": ("波士顿中央图书馆", "中央图书馆", "图书馆"),
    "hall_of_records": ("波士顿市政记录厅", "市政记录厅", "法院档案室", "市政档案", "地契库"),
    "roxbury_sanitarium": ("罗克斯伯里精神病院", "罗克斯伯里", "精神病院"),
    "chapel_of_contemplation": ("沉思教堂废墟", "沉思教堂", "塌陷地下室"),
    "corbitt_foyer_living": ("谢夫街 20 号科比特旧宅", "谢夫街 20 号", "谢夫街20号", "科比特旧宅", "一楼玄关", "玄关", "客厅", "餐厅"),
    "corbitt_kitchen_storage": ("厨房与后储藏室", "一楼厨房", "厨房", "后储藏室", "储藏室"),
    "corbitt_upstairs_hall": ("二楼走廊与浴室", "二楼走廊", "二楼浴室", "二楼"),
    "corbitt_small_bedrooms": ("二楼次卧与儿童房", "次卧与儿童房", "次卧", "儿童房"),
    "corbitt_master_bedroom": ("二楼科比特主卧", "科比特主卧", "二楼主卧", "主卧"),
    "corbitt_cellar": ("科比特宅地下室", "地下室暗门", "地下室"),
    "corbitt_secret_chamber": ("地下室夹墙密室", "夹墙密室", "隐藏密室", "密室"),
    # D&D 5e The Delian Tomb (7 rooms)
    "green_dragon_inn": ("维兰村绿龙酒馆", "绿龙酒馆", "铁匠铺", "维兰村"),
    "villane_woods_patrol": ("维兰村密林古道", "维兰村密林", "密林古道", "哥布林巡逻队", "北面密林"),
    "tomb_exterior": ("迪利安古墓外坡", "古墓外坡", "入口哨兵", "古墓入口", "外坡"),
    "offering_room": ("献祭前厅", "前厅"),
    "trapped_corridor": ("镰刀陷阱长廊", "陷阱长廊", "长廊"),
    "statue_hall": ("誓言雕像大厅", "雕像大厅", "主仪式室", "仪式室"),
    "burial_chamber": ("隐藏石棺墓室", "石棺墓室", "隐藏墓室", "墓室"),
}


def _find_room_in_text(
    text: str, rooms: dict, current_room: str | None = None
) -> str | None:
    lowered = str(text or "").lower()
    adjacent = set(((rooms.get(current_room) or {}).get("exits") or {}).keys()) if current_room else set()
    matches: list[tuple[int, int, int, str]] = []
    for room_id, info in rooms.items():
        is_adj = 1 if room_id in adjacent else 0
        not_cur = 1 if (not current_room or room_id != current_room) else 0
        best_score = 0
        name = str(info.get("name") or "")
        if name and name.lower() in lowered:
            best_score = max(best_score, len(name) + 100)
        if room_id and room_id.lower() in lowered:
            best_score = max(best_score, len(room_id) + 100)
        for alias in _CLASSIC_ROOM_ALIASES.get(room_id, ()):
            if alias.lower() in lowered:
                best_score = max(best_score, len(alias) + 50)
        if len(name) > 3:
            suffix = name[-3:]
            if suffix.lower() in lowered:
                best_score = max(best_score, len(suffix))
        if best_score > 0:
            matches.append((best_score, is_adj, not_cur, room_id))
    if current_room:
        current_exits = (rooms.get(current_room) or {}).get("exits") or {}
        for dest_id, einfo in current_exits.items():
            ename = str(einfo.get("name") or "").strip().lower()
            if ename and ename in lowered:
                matches.append((len(ename) + 80, 1, 1, dest_id))
                continue
            cleaned = re.sub(
                r"^(?:前往|通往|进入|步入|追入|返回|回到|退回|离开|推开|穿过|走下|登上|沿)[^，。]*?(?:前往|通往|进入|步入|追入|返回|回到|退回)",
                "",
                ename,
            ).strip()
            if len(cleaned) >= 2 and cleaned in lowered:
                matches.append((len(cleaned) + 40, 1, 1, dest_id))
    if not matches:
        return None
    matches.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    return matches[0][3]


_MOVEMENT_VERBS = (
    "前往", "去往", "去", "走向", "走去", "走进", "进入", "步入", "追入",
    "回到", "返回", "退回", "赶往", "跑到", "移动到", "来到", "冲向", "逃往",
    "离开", "穿过", "登上", "走下", "上楼", "下楼",
    "go to", "move to", "walk to", "head to", "enter", "travel to", "go ",
)
_STRONG_MOVEMENT_VERBS = tuple(v for v in _MOVEMENT_VERBS if v not in {"去", "go "})


def _extract_open_world_target(text: str) -> str:
    """Best-effort destination phrase for external/open-world movement."""

    raw = str(text or "")
    for place in ("波士顿大街", "波士顿枪店", "五金店", "波士顿", "大街", "枪店"):
        if place in raw:
            # Prefer the longest explicit known external place.
            if place == "波士顿" and ("波士顿大街" in raw or "波士顿枪店" in raw):
                continue
            if place == "大街" and "波士顿大街" in raw:
                continue
            if place == "枪店" and "波士顿枪店" in raw:
                continue
            return place
    match = re.search(
        r"(?:前往|去往|走向|走去|走进|进入|步入|回到|返回|退回|赶往|跑到|移动到|来到|冲向|逃往|去|go\s+to|move\s+to|walk\s+to|head\s+to|enter|travel\s+to)\s*"
        r"([^\s，,。.!？?；;：:]{1,24})",
        raw,
        re.IGNORECASE,
    )
    if not match:
        return ""
    dest = match.group(1).strip()
    dest = re.sub(
        r"^(?:外面的|外头的|那家|那个|这座|一家|一个|街角的|附近的|城里的|我的|"
        r"谢夫街\s*\d+\s*号|谢夫街|前往|走向|走进|进入|回到)",
        "",
        dest,
    ).strip()
    dest = re.split(
        r"(?:买|购买|看看|查看|找|寻找|调查|侦查|检查|查阅|阅读|翻阅|研究|搜索|搜查|"
        r"问问|打听|询问|说服|劝说|交涉|谈判|攻击|袭击|杀死|使用|制作|打造|伪造|撬锁|"
        r"开锁|破门|拿|取|放|吃|喝|打|见|逛逛|逛|里看看|看看|借阅|阅读)",
        dest,
    )[0]
    dest = dest.strip("的 ")
    if not dest:
        return ""
    if re.match(r"^(?:去|来|回|往|到|前|查|看|找|问|买|卖|拿|取|打|用|说|做|撬|开|破)", dest):
        return ""
    return dest


def _ctx_npcs(ctx: dict) -> list[dict]:
    """Public NPC list from either the new GM payload or legacy state."""

    out: list[dict] = []
    seen: set[str] = set()
    sources: list[Any] = []
    raw_ctx_npcs = ctx.get("npcs")
    if isinstance(raw_ctx_npcs, (list, tuple)):
        sources.extend(raw_ctx_npcs)
    elif isinstance(raw_ctx_npcs, dict):
        sources.extend(raw_ctx_npcs.values())
    state = _as_dict(ctx.get("state"))
    raw_state_npcs = state.get("npcs")
    if isinstance(raw_state_npcs, dict):
        sources.extend(raw_state_npcs.values())
    elif isinstance(raw_state_npcs, list):
        sources.extend(raw_state_npcs)
    public = _public_state(ctx)
    raw_pub_npcs = public.get("npcs") if isinstance(public, dict) else None
    if isinstance(raw_pub_npcs, list):
        sources.extend(raw_pub_npcs)
    for raw in sources:
        npc = _as_dict(raw)
        if not npc:
            continue
        identifier = str(npc.get("npc_id") or npc.get("actor_id") or npc.get("name") or "")
        if not identifier or identifier in seen:
            continue
        seen.add(identifier)
        npc.setdefault("npc_id", identifier)
        out.append(npc)
    return out


def _npc_list_from_ctx(ctx: dict, module: dict) -> list[dict]:
    return _ctx_npcs(ctx)


def _ctx_player(ctx: dict) -> dict:
    player = _as_dict(ctx.get("player"))
    if player:
        return player
    state = _as_dict(ctx.get("state"))
    if state.get("player"):
        return _as_dict(state.get("player"))
    public = _public_state(ctx)
    return _as_dict(public.get("player")) if isinstance(public, dict) else {}


def _ctx_inventory(ctx: dict, actor: str = "player") -> list[dict]:
    if actor == "companion":
        source = _as_dict(ctx.get("companion")) or _as_dict(_state(ctx).get("companion")) or _as_dict(
            _public_state(ctx).get("companion")
        )
    else:
        source = _ctx_player(ctx)
    raw_items = ctx.get("inventory") if actor != "companion" else None
    if raw_items is None:
        raw_items = source.get("inventory") or _state(ctx).get("inventory") or []
    if isinstance(raw_items, dict):
        raw_items = list(raw_items.values())
    result: list[dict] = []
    for raw in raw_items or []:
        item = _as_dict(raw)
        if item:
            result.append(item)
    return result


def _ctx_gold(ctx: dict, actor: str = "player") -> int:
    value = _num(ctx.get("gold")) if actor == "player" else None
    if value is None:
        value = _num(_ctx_player(ctx).get("gold"))
    return max(0, int(value or 0))


def _ctx_verdict(ctx: dict) -> dict:
    verdict = _as_dict(ctx.get("verdict"))
    if verdict:
        return verdict
    return {
        "ruling_tier": ctx.get("ruling_tier") or _state(ctx).get("ruling_tier") or "",
        "ruling_reason": ctx.get("ruling_reason") or "",
        "reject_message": ctx.get("reject_message"),
        "gm_guidance": ctx.get("gm_guidance") or "",
        "acting_entity_id": ctx.get("acting_entity_id") or "player",
        "is_ooc": bool(ctx.get("is_ooc")),
    }


def _ctx_rolls(ctx: dict) -> list[dict]:
    raw = ctx.get("dice_results") or ctx.get("rolls") or ctx.get("dice_rolls")
    if raw is None:
        raw = ctx.get("turn_rolls") or []
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        return []
    rolls: list[dict] = []
    for item in raw:
        data = _as_dict(item) if not isinstance(item, dict) else dict(item)
        if not data:
            continue
        nested_roll = _as_dict(data.get("roll"))
        if nested_roll:
            data = {**data, **nested_roll}
            data.setdefault("success", nested_roll.get("success"))
        rolls.append(data)
    return rolls


def _ctx_roll_outcome(ctx: dict) -> tuple[bool, bool, bool, bool]:
    """Return (has_rolls, any_success, any_failure, any_critical/fumble)."""

    rolls = _ctx_rolls(ctx)
    if not rolls:
        return False, True, False, False
    failures = [r for r in rolls if r.get("success") is False]
    successes = [r for r in rolls if r.get("success") is True]
    fumble = any(bool(r.get("fumble")) or str(r.get("tier") or "").lower() == "fumble" for r in rolls)
    return True, bool(successes) and not failures, bool(failures), fumble


def _player(ctx: dict) -> dict:
    return _as_dict(_state(ctx).get("player")) or _as_dict(_public_state(ctx).get("player"))


def _companion(ctx: dict, kind: str) -> dict:
    state = _state(ctx)
    companion = _as_dict(state.get("companion")) or _as_dict(_public_state(ctx).get("companion"))
    if not companion:
        template = _as_dict(_module(ctx).get("companion_template"))
        if template:
            companion = template
    if not companion:
        companion = {
            "name": _default_companion_name(kind),
            "actor_id": "companion",
            "companion_id": "companion",
            "status": "alive",
            "room_id": _state(ctx).get("current_room_id"),
            "skills": {},
            "attributes": {},
            "trust": 50,
        }
    return companion


class MockLLMClient:
    """Drop-in deterministic replacement for :class:`LLMClient`."""

    is_mock = True

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        referee_model: str | None = None,
        timeout: float = 60.0,
    ):
        # Deliberately do not retain api_key: offline mode never needs it.
        self.base_url = base_url or "mock://offline"
        self.model = model or "mock-llm"
        self.referee_model = referee_model or self.model
        self.timeout = float(timeout)

    @property
    def configured(self) -> bool:
        return True

    def __repr__(self) -> str:
        return f"<MockLLMClient model={self.model!r} offline=True>"

    async def close(self) -> None:  # interface parity
        return None

    async def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        task: str = "generic",
        context: dict | None = None,
        model: str | None = None,
        response_schema: Any = None,
    ) -> dict:
        ctx = _as_dict(context)
        if task == "referee":
            return self._referee_plan(ctx, user_prompt)
        if task == "companion":
            return self._companion_response(ctx, user_prompt)
        if task == "compiler":
            return self._compile_module(ctx, user_prompt)
        if task in {"gm_story", "gm"}:
            return self._gm_story(ctx, user_prompt)
        if task == "narrator":
            # v2 Step-4 GM Story may be invoked under either task name; return
            # full structured narration + state_ops while preserving `text`
            # for legacy narrator consumers.
            story = self._gm_story(ctx, user_prompt)
            story.setdefault("text", story.get("narration") or "")
            return story
        return {
            "ok": True,
            "mock": True,
            "task": task,
            "context_keys": sorted(ctx.keys()),
            "detail": _truncate(user_prompt, 200),
        }

    async def stream_text(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        task: str = "narrator",
        context: dict | None = None,
        model: str | None = None,
    ) -> AsyncIterator[str]:
        ctx = _as_dict(context)
        if task == "narrator":
            narration = self._narrate(ctx, user_prompt)
            for chunk in _chunk_text(narration):
                yield chunk
            return
        result = await self.complete_json(
            system_prompt,
            user_prompt,
            task=task,
            context=ctx,
            model=model,
        )
        serialized = json.dumps(result, ensure_ascii=False)
        for chunk in _chunk_text(serialized, 60):
            yield chunk

    async def test_connection(self) -> dict:
        return {"ok": True, "latency_ms": 1.0, "model_reply": "OK (offline mock)"}

    # --------------------------------------------------------------- referee
    def _input_text(self, ctx: dict, user_prompt: str) -> str:
        text = (
            ctx.get("player_input")
            or ctx.get("input")
            or _state(ctx).get("player_input")
            or user_prompt
            or ""
        )
        return str(text).strip()

    # ------------------------------------------------------------- GM Story
    @staticmethod
    def _extract_rollback_from_prompt(user_prompt: str) -> list[dict]:
        text = str(user_prompt or "")
        if "rollback_errors" not in text:
            return []
        idx = text.find("rollback_errors")
        bracket = text.find("[", idx)
        if bracket < 0:
            return []
        decoder = json.JSONDecoder()
        try:
            parsed, _ = decoder.raw_decode(text[bracket:])
            if isinstance(parsed, list):
                return [item if isinstance(item, dict) else {"message": str(item)} for item in parsed]
        except Exception:
            return []
        return []

    def _gm_info(self, ctx: dict, user_prompt: str) -> dict[str, Any]:
        ctx = ctx if isinstance(ctx, dict) else {}
        module = _module(ctx)
        rooms, module, kind = _rooms_for(ctx)
        current_room_id = _current_room_id(ctx, rooms)
        room_obj = _as_dict(rooms.get(current_room_id)) or _as_dict(ctx.get("room"))
        room_name = str(room_obj.get("name") or current_room_id or "现场")
        room_desc = str(room_obj.get("description") or "")
        public = _public_state(ctx)
        state = _state(ctx)
        player = _ctx_player(ctx)
        gold = _ctx_gold(ctx)
        inventory = _ctx_inventory(ctx)
        npcs = _ctx_npcs(ctx)
        module_npc_ids: set[str] = set()
        for raw_npc in module.get("npcs") or []:
            npc = _as_dict(raw_npc)
            nid = str(npc.get("npc_id") or npc.get("actor_id") or "")
            if nid:
                module_npc_ids.add(nid)
            if nid and not any(
                str(existing.get("npc_id") or existing.get("actor_id") or "") == nid
                for existing in npcs
            ):
                npcs.append(npc)
        current_room = str(current_room_id or "")
        for npc in npcs:
            if not npc.get("is_dynamic") and str(npc.get("npc_id") or "") not in module_npc_ids:
                npc["is_dynamic"] = True
            npc["present_in_current_room"] = bool(
                str(npc.get("room_id") or "") == current_room
                and str(npc.get("status", "alive")).lower() in {"alive", "active", ""}
            )
        ruleset = str(
            ctx.get("ruleset")
            or module.get("ruleset")
            or state.get("ruleset")
            or public.get("ruleset")
            or "coc7e"
        )
        text = self._input_text(ctx, user_prompt)
        verdict = _ctx_verdict(ctx)
        rolls = _ctx_rolls(ctx)
        has_rolls, roll_success, roll_failed, roll_fumble = _ctx_roll_outcome(ctx)
        rollback_errors = _normalize_errors(ctx.get("rollback_errors"))
        if not rollback_errors:
            rollback_errors = self._extract_rollback_from_prompt(user_prompt)
        is_ooc = bool(
            _is_ooc_query(text)
            or verdict.get("is_ooc")
            or ctx.get("is_ooc")
        )
        actor_info = self._resolve_actor(ctx, text, ruleset)
        actor = str(
            verdict.get("acting_entity_id")
            or ctx.get("acting_entity_id")
            or actor_info.get("actor")
            or "player"
        )
        if actor not in {"player", "companion"}:
            actor = "player"
        if actor == "companion" and actor_info.get("error"):
            actor = "player"
        companion = _as_dict(ctx.get("companion")) or _as_dict(
            _public_state(ctx).get("companion")
        ) or _as_dict(state.get("companion"))
        in_game_minutes = _num(
            ctx.get("in_game_minutes"),
            _num(public.get("in_game_minutes") if isinstance(public, dict) else None, 1380.0),
        )
        min_value = int(in_game_minutes or 1380)
        return {
            "ctx": ctx,
            "user_prompt": user_prompt,
            "text": text,
            "lowered": text.lower(),
            "module": module,
            "ruleset": ruleset,
            "kind": kind,
            "rooms": rooms,
            "current_room_id": current_room_id,
            "room_obj": room_obj,
            "room_name": room_name,
            "room_desc": room_desc,
            "public": public if isinstance(public, dict) else {},
            "state": state,
            "player": player,
            "gold": gold,
            "inventory": inventory,
            "npcs": npcs,
            "module_npc_ids": module_npc_ids,
            "companion": companion,
            "verdict": verdict,
            "tier": str(verdict.get("ruling_tier") or ""),
            "guidance": str(verdict.get("gm_guidance") or ""),
            "reject_message": str(verdict.get("reject_message") or ""),
            "rolls": rolls,
            "has_rolls": has_rolls,
            "roll_success": roll_success,
            "roll_failed": roll_failed,
            "roll_fumble": roll_fumble,
            "rollback_errors": rollback_errors,
            "is_ooc": is_ooc,
            "actor": actor,
            "actor_info": actor_info,
            "delegated": bool(
                actor == "companion"
                or self._delegated(text)
                or (
                    companion.get("name")
                    and str(companion.get("name")) in text
                )
            ),
            "in_game_minutes": min_value,
            "dynamic_rooms": _as_dict(ctx.get("dynamic_rooms"))
            or _as_dict(state.get("dynamic_rooms")),
            "shop_catalog": ctx.get("shop_catalog") or [],
            "known_barriers": ctx.get("known_barriers") or [],
            "memory_entries": ctx.get("memory_entries") or [],
            "cold_excerpts": ctx.get("cold_history_excerpts") or [],
            "fail_forward": _as_dict(ctx.get("fail_forward")),
            "recent_public_turns": ctx.get("recent_public_turns") or [],
        }

    @staticmethod
    def _format_clock_label(minutes: int) -> str:
        hours = (int(minutes or 0) // 60) % 24
        mins = int(minutes or 0) % 60
        return f"{hours:02d}:{mins:02d}"

    @staticmethod
    def _gm_inventory_lines(info: dict[str, Any]) -> list[str]:
        lines: list[str] = []
        for item in info.get("inventory") or []:
            name = str(item.get("name") or item.get("item_id") or "物品")
            qty = int(_num(item.get("quantity"), 1) or 1)
            desc = str(item.get("description") or "").strip()
            line = f"{name}×{qty}"
            if desc:
                line += f"（{desc[:40]}）"
            lines.append(line)
        return lines

    def _gm_ooc_narration(self, info: dict[str, Any]) -> str:
        text = info["lowered"]
        player = info.get("player") or {}
        name = str(player.get("name") or "你")
        room_name = info.get("room_name") or "现场"
        room_desc = info.get("room_desc") or ""
        gold = info.get("gold", 0)
        inv_lines = self._gm_inventory_lines(info)
        inv_text = "、".join(inv_lines) if inv_lines else "背包里空无一物"
        parts: list[str] = []
        wants_location = any(
            token in text
            for token in ("在哪", "哪里", "哪儿", "什么地方", "位置", "这里", "where are we", "current location")
        )
        wants_inventory = any(
            token in text
            for token in ("背包", "物品栏", "行囊", "装备", "道具", "我有什么", "inventory", "bag", "pack", "items")
        )
        wants_gold = any(token in text for token in ("金币", "多少钱", "钱", "gold"))
        wants_time = any(token in text for token in ("几点", "时间", "what time"))
        wants_status = any(
            token in text
            for token in ("当前状态", "状态", "血量", "生命值", "hp", "san", "理智", "属性", "status")
        )
        if wants_location:
            loc = f"{name}现在在「{room_name}」。"
            if room_desc:
                loc += room_desc[:100]
            parts.append(loc)
        if wants_inventory:
            parts.append(f"背包里共有：{inv_text}。身上还有 {gold} 枚金币。")
        if wants_gold and not wants_inventory:
            parts.append(f"钱袋里一共有 {gold} 枚金币。")
        if wants_time:
            parts.append(
                f"现在是 {self._format_clock_label(info.get('in_game_minutes', 1380))}"
                f"（第 {info.get('state', {}).get('turn_number', 0) or 0} 回合）。"
            )
        if wants_status:
            status_line = (
                f"{name}状态：{player.get('status', 'alive')}，"
                f"HP {player.get('hp', '?')}/{player.get('max_hp', '?')}"
            )
            if player.get("san") is not None:
                status_line += f"，SAN {player.get('san')}/{player.get('max_san', '?')}"
            if player.get("luck") is not None:
                status_line += f"，幸运 {player.get('luck')}"
            status_line += f"，金币 {gold}，身处「{room_name}」。"
            status_line += f" 背包：{inv_text}。"
            parts.append(status_line)
        if not parts:
            parts.append(
                f"{name}现在在「{room_name}」，身上有 {gold} 枚金币，背包里是：{inv_text}。"
            )
        return "\n".join(parts)

    def _gm_ambient_narration(self, info: dict[str, Any]) -> str:
        room_name = info.get("room_name") or "现场"
        room_desc = info.get("room_desc") or ""
        kind = info.get("kind") or ""
        if not room_desc:
            if kind == "coc_corbitt":
                room_desc = "老宅的木地板在脚下发出低哑呻吟，潮冷的空气贴着皮肤。"
            elif kind == "dnd_delian":
                room_desc = "古墓石壁映着暗红微光，远处隐约传来低沉的鼓点。"
            elif str(info.get("ruleset", "")).startswith("coc"):
                room_desc = "旧纸与潮气在空气里浮沉，远处的声响被雨幕压得很低。"
            else:
                room_desc = "火光在墙面摇晃，灰烬的气息在空气里慢慢散开。"
        action = _truncate(info.get("text") or "观察四周", 28).strip("。.!！？? ")
        action = re.sub(r"^(?:我|我们|你|您|咱)\s*", "", action).strip() or "停了一瞬"
        second = "四周没有立刻给出答案，但某些细微的痕迹已经落进你的眼里。"
        fail_forward = info.get("fail_forward") or {}
        if fail_forward.get("text"):
            second = str(fail_forward.get("text"))[:120]
        return f"{room_name}里，{room_desc[:70]}你{action}，{second}"

    def _gm_clean_narration(self, text: str) -> str:
        value = str(text or "").strip()
        value = re.sub(r"```[a-zA-Z0-9_-]*|```", "", value)
        value = re.sub(
            r"\b(?:auto_succeed|reject_overreach|require_check|hidden_check|state_patch|narration_delta|turn_complete|dice_roll)\b",
            "",
            value,
            flags=re.IGNORECASE,
        )
        value = re.sub(r"\n{3,}", "\n\n", value)
        value = _strip_protocol_json(value)
        return value.strip()

    def _gm_story(self, ctx: dict, user_prompt: str) -> dict:
        info = self._gm_info(ctx, user_prompt)
        force_ops = ctx.get("force_state_ops") if isinstance(ctx, dict) else None
        if isinstance(force_ops, list) and force_ops and not info["rollback_errors"]:
            narration = str(
                ctx.get("force_narration")
                or self._gm_ambient_narration(info)
            )
            return {
                "narration": self._gm_clean_narration(narration),
                "state_ops": [op for op in force_ops if isinstance(op, dict)],
                "memory_note": ctx.get("force_memory_note"),
                "is_ooc": bool(info["is_ooc"]),
            }
        if info["is_ooc"]:
            return {
                "narration": self._gm_clean_narration(self._gm_ooc_narration(info)),
                "state_ops": [],
                "memory_note": None,
                "is_ooc": True,
            }
        if info["rollback_errors"]:
            return self._gm_rollback_story(info)
        if info["tier"] == "reject_overreach":
            reject = info.get("reject_message") or info.get("guidance") or "这个行动超出当前可能。"
            room_name = info.get("room_name") or "现场"
            narration = f"{reject}\n\n{room_name}里的空气重新沉下来，世界仍按自己的规则运转。"
            return {
                "narration": self._gm_clean_narration(narration),
                "state_ops": [],
                "memory_note": None,
                "is_ooc": False,
            }
        planners = (
            self._gm_dead_npc_plan,
            self._gm_memory_plan,
            self._gm_recall_plan,
            self._gm_register_npc_plan,
            self._gm_sell_plan,
            self._gm_craft_plan,
            self._gm_spell_plan,
            self._gm_attack_plan,
            self._gm_move_plan,
            self._gm_purchase_plan,
            self._gm_use_plan,
            self._gm_generic_check_plan,
        )
        for planner in planners:
            result = planner(info)
            if result is not None:
                result["narration"] = self._gm_clean_narration(result.get("narration") or "")
                result.setdefault("state_ops", [])
                result.setdefault("memory_note", None)
                result.setdefault("is_ooc", False)
                return result
        return {
            "narration": self._gm_clean_narration(self._gm_ambient_narration(info)),
            "state_ops": [],
            "memory_note": self._gm_default_memory(info),
            "is_ooc": False,
        }

    def _gm_default_memory(self, info: dict[str, Any]) -> str | None:
        text = info.get("text") or ""
        room_name = info.get("room_name") or ""
        action = _truncate(text, 60).strip()
        if not action:
            return None
        return f"在{room_name}：{action}" if room_name else action

    def _gm_failure_result(
        self,
        info: dict[str, Any],
        narration: str,
        *,
        ops: list[dict] | None = None,
        memory_note: str | None = None,
    ) -> dict:
        return {
            "narration": self._gm_clean_narration(narration),
            "state_ops": ops or [],
            "memory_note": memory_note,
            "is_ooc": False,
        }

    def _gm_rollback_story(self, info: dict[str, Any]) -> dict:
        errors = info.get("rollback_errors") or []
        blob = " ".join(
            f"{e.get('code', '')} {e.get('message', '')}" for e in errors if isinstance(e, dict)
        )
        lowered = blob.lower()
        room_name = info.get("room_name") or "现场"
        room_desc = info.get("room_desc") or ""
        gold = info.get("gold", 0)
        ops: list[dict] = []
        narration = ""
        if any(token in lowered for token in ("insufficient_gold", "金币不足", "买不起", "gold")):
            item_label = ""
            for error in errors:
                if not isinstance(error, dict):
                    continue
                op = _as_dict(error.get("op"))
                params = _as_dict(op.get("params"))
                if str(op.get("op") or "") == "purchase_item" or params.get("price_gold") is not None:
                    raw_label = str(
                        params.get("item_name")
                        or params.get("name")
                        or params.get("item_id")
                        or ""
                    ).strip()
                    if raw_label:
                        item_label = raw_label
                        break
            if not item_label:
                match = re.search(r"'([^']+)'", blob)
                if match:
                    item_label = match.group(1)
            if not item_label:
                item_label = "这件东西"
            alias_map: dict[str, str] = {}
            for item_id, aliases in _PURCHASE_ITEMS_ALIASES.items():
                if aliases:
                    alias_map[item_id.lower()] = aliases[0]
            for item_id, name, *_rest in _GM_ITEM_LIBRARY:
                alias_map.setdefault(item_id.lower(), name)
                alias_map.setdefault(name.lower(), name)
            item_label = alias_map.get(item_label.lower(), item_label)
            narration = (
                f"金币不足。你数了数钱袋，里面只有 {gold} 枚金币，实在买不起{item_label}。"
                f"店主把货品收回柜台，这笔交易没能完成。\n\n{room_name}里，旁观的目光让你有些发窘。"
            )
        elif any(
            token in lowered
            for token in ("unpaid", "白嫖", "shop", "shopkeeper", "偷", "theft", "declined", "未付款", "steal")
        ):
            narration = (
                "你的手还没碰到货物，店主已经警觉地把东西收了回去。"
                "没有付钱，什么也不能带走。\n\n"
                f"{room_name}里的空气一时紧绷起来。"
            )
        elif any(
            token in lowered
            for token in (
                "dead", "死亡", "已死", "resurrect", "复活", "not_alive", "已死亡",
                "状态为 'dead'", "dead_npc", "断气", "尸体",
            )
        ):
            narration = (
                "面前的躯壳毫无回应——死者不会重新开口，也不会被这样唤醒。"
                f"\n\n{room_desc[:70] or room_name + '里一片沉寂。'}"
            )
        elif any(token in lowered for token in ("key_spoofing", "key", "钥匙", "伪造钥匙")):
            narration = (
                "你手里没有能打开那扇门的钥匙，也造不出对应的齿形。"
                "锁孔依旧冷硬地拒绝着。\n\n"
                f"{room_name}里没有人能帮你绕过这把锁。"
            )
        elif any(
            token in lowered
            for token in ("locked", "barrier", "lock", "connect", "room", "门", "上锁", "不连通", "move")
        ):
            narration = (
                "那扇门或那段路依然被挡住，你没能通过。"
                "硬闯的念头只换来冷硬的阻隔。\n\n"
                f"{room_name}里的阻碍没有消失。"
            )
        elif any(token in lowered for token in ("item", "物品", "持有", "item_not_owned", "consume", "grant")):
            narration = (
                "你翻遍背包，也没有找到能让这件事成立的东西，动作最终落空。"
                f"\n\n{room_name}里只剩下轻微的衣袖摩擦声。"
            )
        elif any(token in lowered for token in ("epistemic", "secret", "leak", "秘密", "线索")):
            narration = (
                "某种直觉让你把话咽了回去；此刻还不到揭开那层幕布的时候。"
                f"\n\n{room_name}里的阴影安静地贴在墙角。"
            )
        else:
            narration = (
                "你的尝试没能如愿——先前的动作在现实面前落空，没有产生你声称的结果。"
                f"\n\n{room_name}里，局面仍停在这一步；{room_desc[:60] if room_desc else '空气像被什么压住了。'}"
            )
        # Corrected ops: keep only safe, explicitly allowed simple ops? Default [] ensures
        # no illegal proposal is repeated; callers needing corrected legal ops can
        # request them via force_state_ops.
        return self._gm_failure_result(info, narration, ops=ops)

    # --------------------------------------------------------- GM planners
    def _gm_dead_npc_plan(self, info: dict[str, Any]) -> dict | None:
        dead_npcs = [
            npc
            for npc in info.get("npcs") or []
            if str(npc.get("status", "alive")).lower() in {"dead", "死亡", "slain", "killed"}
        ]
        if not dead_npcs:
            return None
        text = info.get("text") or ""
        lowered = text.lower()
        revive = any(
            token in lowered
            for token in ("复活", "救活", "唤醒", "还魂", "起死回生", "revive", "resurrect", "raise dead")
        )
        action_tokens = (
            "交谈", "说话", "问", "询问", "攻击", "杀", "砍", "射击", "开枪", "命令", "让",
            "偷", "搜", "检查", "救", "治疗", "急救", "扶", "带走", "交给", "交出", "told",
            "买", "购买", "卖", "出售", "交易", "雇佣", "招募", "使用", "交给", "递给",
            "注册", "登记", "新增", "创建", "复活", "唤醒", "叫来",
            "talk", "ask", "attack", "kill", "search", "loot", "heal", "help", "buy", "sell", "trade",
        )
        mentioned: list[dict] = []
        for npc in dead_npcs:
            aliases = {
                str(npc.get(key) or "").strip().lower()
                for key in ("name", "role", "npc_id", "actor_id")
            }
            aliases.discard("")
            if any(alias and alias in lowered for alias in aliases):
                mentioned.append(npc)
        if not mentioned and not (revive and any(
            token in lowered for token in ("死人", "死者", "尸体", "亡者", "他", "她")
        )):
            return None
        if mentioned and not revive and not any(token in lowered for token in action_tokens):
            # A bare mention of a dead NPC still should not resurrect or act for them.
            if not any(token in lowered for token in ("看", "观察", "打量")):
                return None
        target = mentioned[0] if mentioned else dead_npcs[0]
        name = str(target.get("name") or target.get("npc_id") or "死者")
        room_name = info.get("room_name") or "现场"
        if revive:
            narration = (
                f"{name}已经死去，冰冷的身躯不会因为呼唤而重新醒来。"
                f"无论怎样尝试，死亡都没有被逆转。\n\n{room_name}里只剩下令人不安的寂静。"
            )
        else:
            narration = (
                f"{name}已经死了，不会再回应你的话语或动作。"
                f"面前的沉默提醒着你——有些事已经无法挽回。\n\n{room_name}里的空气沉甸甸地压下来。"
            )
        return self._gm_failure_result(info, narration, ops=[])

    def _gm_memory_plan(self, info: dict[str, Any]) -> dict | None:
        text = info.get("text") or ""
        lowered = info.get("lowered") or ""
        if not any(
            token in lowered
            for token in ("记住", "记下来", "记下", "记入记忆", "remember this", "note this", "记住这件事")
        ):
            return None
        content = re.sub(
            r"^(?:请)?(?:你)?(?:帮我)?(?:记住|记下来|记下|记入记忆|remember this|note this)[：:，,\s]*",
            "",
            text,
            flags=re.IGNORECASE,
        ).strip()
        if not content:
            content = text.strip()
        if not content:
            return None
        tags = ["player", "memory_note"]
        op = _atomic_op(
            "add_memory",
            "player",
            None,
            content=content[:600],
            tags=tags,
        )
        return {
            "narration": self._gm_clean_narration(
                f"你把这件事实牢牢记在心里：{_truncate(content, 90)}"
                f"\n\n{info.get('room_name') or '现场'}里的时间仿佛也随之停了一拍。"
            ),
            "state_ops": [op],
            "memory_note": content[:600],
            "is_ooc": False,
        }

    def _gm_recall_plan(self, info: dict[str, Any]) -> dict | None:
        lowered = info.get("lowered") or ""
        hints = (
            "[ref:", "ref:turn", "之前", "上次", "当时", "先前", "还记得", "记得", "回忆",
            "早先", "那件事", "previously", "earlier", "remind me", "what happened",
            "what did i", "承诺", "约定",
        )
        if not any(token in lowered for token in hints):
            return None
        action_tokens = (
            "前往", "走向", "走进", "进入", "回到", "买", "购买", "卖", "出售", "攻击", "杀死",
            "施放", "制作", "打造", "伪造", "撬锁", "破门", "使用", "喝下", "登记", "注册", "雇佣",
        )
        if any(token in lowered for token in action_tokens):
            return None
        excerpts = info.get("cold_excerpts") or []
        memories = info.get("memory_entries") or []
        if not excerpts and not memories:
            return None
        lines: list[str] = []
        used_refs: list[str] = []
        for hit in excerpts[:3]:
            data = _as_dict(hit)
            ref = str(data.get("ref") or "")
            if ref and not ref.startswith("[ref:"):
                ref = f"[ref:{ref}]" if ref.startswith("turn_") else ref
            if not ref and data.get("turn_seq"):
                ref = f"[ref:turn_{data.get('turn_seq')}]"
            body = (
                data.get("excerpt")
                or data.get("narration")
                or data.get("snippet")
                or data.get("content")
                or ""
            )
            body_text = _truncate(body, 160)
            if body_text:
                lines.append(f"{ref or '[ref]'}：{body_text}")
                if ref:
                    used_refs.append(ref)
        if not lines and memories:
            for entry in memories[:2]:
                data = _as_dict(entry)
                content = _truncate(data.get("content") or data.get("text") or "", 140)
                if content:
                    ref = str(data.get("ref") or "")
                    lines.append(f"{ref + '：' if ref else ''}{content}")
        if not lines:
            return None
        room_name = info.get("room_name") or "现场"
        narration = (
            "你凝神回想片刻，零散的记忆重新拼拢："
            + "；".join(lines)
            + f"。\n\n{room_name}里，往事带来的余波仍没有散去。"
        )
        return {
            "narration": self._gm_clean_narration(narration),
            "state_ops": [],
            "memory_note": None,
            "is_ooc": False,
        }

    @staticmethod
    def _gm_parse_shop_items(role: str, text: str, lowered: str) -> list[dict]:
        """Deterministically derive a dynamic NPC's public shop catalog."""

        items: list[dict] = []
        seen_names: set[str] = set()

        def add_item(
            item_id: str,
            name: str,
            price: Any,
            *,
            description: str = "",
            item_type: str = "misc",
            consumable: bool = False,
            quantity: int = 1,
            effects: dict | None = None,
            override_price: bool = False,
        ) -> None:
            key = name.strip()
            if not key:
                return
            resolved_price = max(0, int(_num(price, 10) or 0))
            if key in seen_names:
                if override_price:
                    for existing in items:
                        if existing.get("name") == key:
                            existing["price_gold"] = resolved_price
                            break
                return
            seen_names.add(key)
            items.append(
                {
                    "item_id": item_id or _short_id(key, "item_"),
                    "name": key,
                    "description": description or f"{key}，摆在货架上。",
                    "price_gold": resolved_price,
                    "quantity": max(1, int(quantity or 1)),
                    "item_type": item_type,
                    "effects": effects or {},
                    "consumable": bool(consumable),
                }
            )

        gun_shop = (
            "枪" in text
            or "军火" in text
            or "武器" in role
            or ("枪店" in role and "老板" in role)
        )
        merchant_shop = any(
            token in lowered
            for token in ("商人", "店主", "店员", "商店", "杂货", "出售", "售卖", "有卖", "货架")
        ) or role in {"商人", "店主", "店员"}
        if gun_shop:
            add_item(
                "revolver", "左轮手枪", 15,
                description="旧式左轮手枪，枪管泛着冷光，握把磨得发亮。",
                item_type="weapon",
            )
            add_item(
                "revolver_ammo", "左轮手枪子弹", 2,
                description="一盒黄铜子弹，沉甸甸地压在手心。",
                item_type="ammo", quantity=12,
            )
        if merchant_shop and not gun_shop:
            add_item("torch", "火把", 1, description="浸过油脂的火把，可照亮前路。", item_type="light")
            add_item("healing_potion", "治疗药水", 10, description="暗红色药液在瓶中微微发亮。", item_type="potion", consumable=True, effects={"heal": "2d4+2"})
            add_item("hemp_rope", "麻绳", 1, description="五十尺结实的麻绳。", item_type="gear")
        # Explicit items mentioned in the narration/action (with optional price).
        for item_id, name, aliases, item_type, description, default_price in _GM_ITEM_LIBRARY:
            matched_alias = ""
            for alias in aliases:
                if alias and alias.lower() in lowered:
                    if len(alias) > len(matched_alias):
                        matched_alias = alias
            if not matched_alias:
                continue
            # Avoid registering player-side crafting/grant names as shop goods
            # only when no shop context exists unless explicitly sold.
            if not (gun_shop or merchant_shop or any(w in lowered for w in ("出售", "售卖", "卖", "sell", "shop"))):
                continue
            price = default_price
            window_start = lowered.find(matched_alias)
            window = lowered[window_start: window_start + len(matched_alias) + 18]
            pm = re.search(r"(\d{1,4})\s*(?:枚)?(?:金币|金|gp|GP)", window)
            if pm:
                price = int(pm.group(1))
            add_item(
                item_id,
                name,
                price,
                description=description,
                item_type=item_type,
                consumable=(item_type == "potion"),
                effects={"heal": "2d4+2"} if item_type == "potion" else {},
                override_price=bool(pm),
            )
        # Generic "<出售/卖 X（N 金币）>" fallback.
        for match in re.finditer(
            r"(?:出售|售卖|有卖|卖)\s*([一-鿿A-Za-z0-9·]{2,10}?)(?=[（(，,。.!！？?；;]|\s|$|\d)",
            text,
        ):
            name = match.group(1).strip()
            if not name or name in {"东西", "商品", "物品", "货", "武器", "装备", "药水"}:
                continue
            if any(sep in name for sep in ("和", "与", "、", "及", "/")):
                continue
            if any(
                alias and alias.lower() in name.lower()
                for _iid, _nm, aliases, *_rest in _GM_ITEM_LIBRARY
                for alias in aliases
            ):
                continue
            tail = text[match.end(): match.end() + 16]
            pm = re.search(r"(\d{1,4})\s*(?:金币|金|gp|GP)", tail)
            add_item(
                _short_id(name, "item_"),
                name,
                int(pm.group(1)) if pm else 8,
                item_type="misc",
                override_price=bool(pm),
            )
        return items

    def _gm_register_npc_plan(self, info: dict[str, Any]) -> dict | None:
        text = info.get("text") or ""
        lowered = text.lower()
        explicit_reg = bool(
            re.search(
                r"(注册|新增|登记|创建|添加|招募|雇佣|雇一个|雇来|叫来|请来).{0,12}"
                r"(npc|NPC|角色|人物|老板|商人|店主|店员|向导|枪手|帮手|佣兵|同伴|居民)",
                text,
            )
            or re.search(r"(注册|新增|登记|创建|添加)\s*(?:npc|NPC|角色|人物)", text)
        )
        known_mention = "老亨利" in text or "枪店老板" in text
        presence = bool(
            ("枪店" in text and "老板" in text)
            or (
                any(w in lowered for w in ("出现", "结识", "遇到", "来了", "这里有个", "有个", "新来"))
                and any(w in lowered for w in ("商人", "老板", "店主", "店员", "枪手", "向导", "佣兵"))
            )
        )
        if not (explicit_reg or known_mention or presence):
            return None
        if not explicit_reg and any(
            token in lowered for token in ("买", "购买", "卖", "出售", "攻击", "杀", "射击", "开枪", "偷", "抢")
        ):
            return None
        if not explicit_reg and any(token in lowered for token in ("买", "购买", "出售", "售卖")):
            return None
        if info.get("has_rolls") and info.get("roll_failed"):
            return self._gm_failure_result(
                info,
                "你试图在这里结识新的帮手，但周围的动静打断了这次接触；对方警惕地退开了。",
                ops=[],
            )
        name = ""
        if "老亨利" in text:
            name = "老亨利"
        else:
            match = re.search(
                r"(?:注册|新增|登记|创建|添加|招募|雇佣|雇|叫来|请来)\s*"
                r"(?:一个|一名|一位|个)?\s*(?:NPC|npc|角色|人物)?\s*"
                r"(?:名叫|叫|名字是)?[\s：:，,]*([^\s，,。.!！？?：:；;]{1,16})",
                text,
            )
            if match:
                candidate = match.group(1).strip()
                candidate = re.sub(
                    r"^(?:在|于|到|位于|一个|一名|一位|一名叫|npc|NPC|是)+",
                    "",
                    candidate,
                ).strip()
                candidate = re.split(r"(?:老板|商人|店主|店员|枪手|向导|佣兵|的|，|,)", candidate)[0].strip()
                if candidate and candidate not in {
                    "枪店", "波士顿枪店", "波士顿大街", "五金店", "这里", "那里", "npc", "NPC",
                }:
                    name = candidate[:16]
        role = ""
        if any(token in text for token in ("枪店", "军火", "武器", "枪械")):
            role = "枪店老板"
        elif "商人" in text:
            role = "商人"
        elif "店主" in text:
            role = "店主"
        elif "店员" in text:
            role = "店员"
        elif "向导" in text:
            role = "向导"
        elif any(token in text for token in ("枪手", "佣兵", "保镖")):
            role = "枪手"
        elif "猎户" in text or "猎人" in text:
            role = "猎人"
        if not name:
            if "枪店老板" in text:
                name = "枪店老板"
            elif role:
                name = role
            elif "老亨利" in text:
                name = "老亨利"
            else:
                name = "新结识的NPC"
        if not role:
            role = "枪店老板" if name == "枪店老板" else ("商人" if name == "商人" else "新结识的NPC")
        if "老亨利" in name or "老亨利" in text:
            npc_id = "old_henry"
            if "枪店" in text or not role or role == "新结识的NPC":
                role = "枪店老板"
        elif name == "枪店老板":
            npc_id = "old_henry"
        elif name == "商人":
            npc_id = "merchant_npc"
        else:
            ascii_id = _slugify(name, "")
            npc_id = ascii_id or _short_id(name, "npc_")
        room_id = str(info.get("current_room_id") or "")
        place_match = re.search(r"(?:在|于|位于)\s*(波士顿枪店|波士顿大街|五金店)", text)
        if place_match:
            room_id = place_match.group(1)
        elif info.get("current_room_id") and any(
            place and str(info.get("current_room_id")) == place
            for place in ("波士顿枪店", "波士顿大街", "五金店")
        ):
            room_id = str(info.get("current_room_id"))
        shop_items = self._gm_parse_shop_items(role, text, lowered)
        attitude = "friendly" if any(
            token in lowered for token in ("友好", "友善", "热情", "雇佣", "招募", "结识")
        ) else "neutral"
        description = str(
            info.get("room_desc") or f"{role}，出现在{room_id or info.get('room_name', '现场')}。"
        )[:160]
        op = _atomic_op(
            "register_npc",
            npc_id,
            None,
            npc_id=npc_id,
            name=name,
            role=role,
            description=description,
            room_id=room_id,
            status="alive",
            attitude=attitude,
            trust=50,
            hp=10,
            max_hp=10,
            ac=12,
            zone="mid",
            skills={},
            shop_items=shop_items,
        )
        place_label = room_id if room_id and room_id != info.get("current_room_id") else (info.get("room_name") or room_id or "现场")
        items_text = "、".join(
            f"{item.get('name')}（{item.get('price_gold')}金币）" for item in shop_items
        )
        narration = f"{name}在{place_label}现身，身份是{role}。"
        if items_text:
            narration += f"货架上摆着：{items_text}。"
        if info.get("room_desc"):
            narration += f"\n\n{str(info.get('room_desc'))[:90]}"
        memory_note = f"在{place_label}结识了{role}{name}" + (
            f"，其出售{'、'.join(str(i.get('name')) for i in shop_items)}。" if shop_items else "。"
        )
        return {
            "narration": self._gm_clean_narration(narration),
            "state_ops": [op],
            "memory_note": memory_note,
            "is_ooc": False,
        }

    def _gm_sell_plan(self, info: dict[str, Any]) -> dict | None:
        text = info.get("text") or ""
        lowered = text.lower()
        if not any(token in lowered for token in ("卖", "出售", "卖掉", "卖给", "当掉", "典当", "sell")):
            return None
        if info.get("has_rolls") and info.get("roll_failed"):
            return self._gm_failure_result(
                info,
                "对方打量了你手中的东西，最终摇了摇头——这笔买卖没有谈成。"
                f"\n\n{info.get('room_name') or '现场'}里的气氛有些尴尬。",
                ops=[],
            )
        inventory = info.get("inventory") or []
        target_item: dict | None = None
        for item in inventory:
            aliases = {
                str(item.get("name") or "").strip().lower(),
                str(item.get("item_id") or "").strip().lower(),
            }
            aliases.discard("")
            if any(len(alias) >= 2 and alias in lowered for alias in aliases):
                target_item = item
                break
        if target_item is None:
            category_markers = (
                ("古董", ("古董", "antique", "赝品", "伪造")),
                ("画", ("画", "painting", "伪作")),
                ("钥匙", ("钥匙", "key")),
                ("木板", ("木板", "plank")),
                ("铁丝", ("铁丝", "wire")),
            )
            for marker, terms in category_markers:
                if marker not in text and not any(t in lowered for t in terms if len(t) >= 2):
                    continue
                for item in inventory:
                    blob = " ".join(
                        str(item.get(k) or "")
                        for k in ("item_id", "name", "description", "item_type")
                    ).lower()
                    if any(t in blob for t in terms):
                        target_item = item
                        break
                if target_item is not None:
                    break
        if target_item is None:
            narration = (
                "你翻遍背包，也没找到要卖的东西。"
                f"\n\n{info.get('room_name') or '现场'}里并没有人接过你的话茬。"
            )
            return self._gm_failure_result(info, narration, ops=[])
        name = str(target_item.get("name") or target_item.get("item_id") or "物品")
        item_id = str(target_item.get("item_id") or name)
        blob = f"{name} {item_id} {target_item.get('item_type', '')} {target_item.get('description', '')}".lower()
        if any(token in blob for token in ("古董", "画", "antique", "painting", "treasure", "赝品", "伪造", "假")):
            price = 20
        elif "钥匙" in blob or "key" in blob:
            price = 5
        else:
            price = 5
        seller_npc = next(
            (
                npc
                for npc in info.get("npcs") or []
                if npc.get("present_in_current_room")
                and (
                    any(token in str(npc.get("role") or npc.get("name") or "") for token in ("商人", "老板", "店主", "店员"))
                    or npc.get("shop_items")
                )
            ),
            None,
        )
        buyer_label = str((seller_npc or {}).get("name") or "收货人")
        actor = info.get("actor") if info.get("actor") == "player" else "player"
        ops = [
            _atomic_op(
                "modify_stat",
                actor,
                actor,
                stat="gold",
                delta=price,
                reason=f"出售{name}所得",
            ),
            _atomic_op(
                "transfer_item",
                actor,
                None,
                from_id=actor,
                to_id="ground",
                item_id=item_id,
                item_name=name,
                quantity=1,
            ),
        ]
        room_name = info.get("room_name") or "现场"
        narration = (
            f"你把{name}递了过去，{buyer_label}翻看片刻，数出 {price} 枚金币放到你掌心。"
            f"\n\n{room_name}里，金属碰撞的轻响很快散去。"
        )
        return {
            "narration": self._gm_clean_narration(narration),
            "state_ops": ops,
            "memory_note": f"以 {price} 金币卖出了{name}。",
            "is_ooc": False,
        }

    @staticmethod
    def _gm_pick_consume_item(
        info: dict[str, Any], preferred_aliases: tuple[str, ...], output_id: str, output_name: str
    ) -> dict | None:
        text = str(info.get("text") or "").lower()
        inventory = info.get("inventory") or []
        candidates: list[dict] = []
        for item in inventory:
            item_id = str(item.get("item_id") or "")
            name = str(item.get("name") or "")
            if {item_id.lower(), name.lower()} & {output_id.lower(), output_name.lower()}:
                continue
            blob = f"{item_id} {name} {item.get('description', '')}".lower()
            mentioned = any(alias and alias.lower() in text for alias in preferred_aliases)
            matches = any(alias and alias.lower() in blob for alias in preferred_aliases)
            if mentioned and matches:
                return item
            if matches:
                candidates.append(item)
        return candidates[0] if candidates else None

    def _gm_craft_plan(self, info: dict[str, Any]) -> dict | None:
        text = info.get("text") or ""
        lowered = text.lower()
        craft_signal = bool(
            re.search(
                r"(伪造|仿制|画假|假古董|假画|制作|打造|做出|做成|"
                r"拆.{0,4}木板|撬.{0,4}木板|卸.{0,4}木板|掰.{0,4}铁丝|弯.{0,4}铁丝|"
                r"简易工具|铁丝工具|木板.{0,4}(?:拆|撬|画)|铁丝.{0,4}工具)",
                text,
            )
        )
        if info.get("has_rolls") and info.get("roll_failed"):
            if craft_signal and not any(
                token in lowered for token in ("撬锁", "开锁", "破门", "撞门", "锁")
            ):
                return self._gm_failure_result(
                    info,
                    "手里的材料没有听话，动作最终失了准头，什么像样的东西都没做成。"
                    f"\n\n{info.get('room_name') or '现场'}里只多了些细碎声响。",
                    ops=[],
                )
            if not craft_signal and not any(token in lowered for token in ("制作", "打造", "伪造", "仿制")):
                return None
        if re.search(
            r"(?:制作|打造|伪造|复制|仿制|配)\s*(?:一把|一把|把|个|一把)?\s*(?:万能)?钥匙|万能钥匙",
            text,
        ) or ("钥匙" in text and any(w in text for w in ("制作", "打造", "伪造", "复制", "仿制"))):
            return self._gm_failure_result(
                info,
                "你试着凑出能开锁的钥匙形状，但手边没有锁匠工具与合适的坯料，"
                "锁孔里的结构远不是随手就能复制的。\n\n什么钥匙也没有被造出来。",
                ops=[],
            )
        out: tuple[str, str, str, str, tuple[str, ...]] | None = None
        if (
            any(
                token in text
                for token in ("伪造古董", "假古董", "仿制古董", "做旧古董", "赝品古董", "伪造古董", "画假古董")
            )
            or ("古董" in text and any(token in text for token in ("假", "伪造", "仿制", "赝", "做旧", "画")))
            or ("伪造" in text and "古董" in text)
        ):
            out = (
                "forged_antique",
                "伪造古董",
                "treasure",
                "精心做旧的赝品古董，边角带着刻意磨出的年代感。",
                ("木板", "plank", "画布", "canvas", "旧画", "颜料", "画框", "木框", "木料"),
            )
        elif any(
            token in text
            for token in ("画假画", "假画", "伪造画", "仿制画", "假油画", "伪作", "画假", "伪造绘画", "假画作")
        ):
            out = (
                "forged_painting",
                "伪造画作",
                "treasure",
                "笔触刻意模仿旧时代风格的赝品画作。",
                ("木板", "plank", "画布", "canvas", "旧画", "颜料", "画框", "木框", "木料"),
            )
        elif re.search(r"(?:拆|撬|卸|取|弄|割).{0,4}木板|木板.{0,4}(?:拆|撬|拆下|撬下)", text):
            out = (
                "wooden_plank",
                "木板",
                "material",
                "从家具或地板上拆下的结实木板。",
                (),
            )
        elif re.search(
            r"(?:掰|弯|折|弄直|弄弯|拗).{0,4}铁丝|铁丝工具|铁丝.{0,4}(?:工具|掰|弯)", text
        ):
            out = (
                "bent_wire_tool",
                "铁丝工具",
                "tool",
                "用铁丝弯折成的简易工具，尖端泛着金属光。",
                ("铁丝", "wire", "金属丝"),
            )
        elif re.search(r"(?:制作|做|打造|自制|拼凑).{0,6}工具|简易工具|工具.{0,4}制作", text):
            out = (
                "makeshift_tool",
                "简易工具",
                "tool",
                "用随手材料拼凑出的简易工具。",
                ("木板", "plank", "铁丝", "wire", "木头", "木料", "铁片"),
            )
        else:
            match = re.search(
                r"(?:制作|打造|做出|做成|拆下|掰下|收集|捡起|拿起|画成|伪造|仿制|做一个|造一个)\s*"
                r"(?:一个|一张|一把|一根|一件|个|些)?\s*([一-鿿A-Za-z0-9·]{1,12})",
                text,
            )
            if not match:
                return None
            name = match.group(1).strip()
            name = re.split(r"(?:出来|吧|了|用来|给|的)", name)[0].strip()
            if not name or len(name) < 1:
                return None
            if any(token in name.lower() for token in ("钥匙", "key", "火箭", "核弹", "无限", "神器")):
                return self._gm_failure_result(
                    info,
                    "你无法凭空造出这样的东西；手边的材料与条件都不允许。"
                    f"\n\n{info.get('room_name') or '现场'}里什么也没有发生。",
                    ops=[],
                )
            shop_names = {
                str(item.get("name") or "").strip()
                for item in info.get("shop_catalog") or []
                if isinstance(item, dict)
            }
            for npc in info.get("npcs") or []:
                for item in npc.get("shop_items") or []:
                    if isinstance(item, dict) and item.get("name"):
                        shop_names.add(str(item.get("name")).strip())
            if name in shop_names or any(name in shop or shop in name for shop in shop_names if len(shop) >= 2):
                return self._gm_failure_result(
                    info,
                    f"商店里出售的「{name}」不能凭空仿造出来；你手边没有足以以假乱真的材料与工具。"
                    f"\n\n{info.get('room_name') or '现场'}里没有人相信这种东西会凭空出现。",
                    ops=[],
                )
            out = (
                _short_id(name, "item_"),
                name[:24],
                "misc",
                f"玩家亲手制作的{name}。",
                ("木板", "plank", "铁丝", "wire", "木头", "画布", "canvas", "颜料", "金属"),
            )
        output_id, output_name, item_type, description, consume_aliases = out
        consumed = (
            self._gm_pick_consume_item(info, consume_aliases, output_id, output_name)
            if consume_aliases
            else None
        )
        actor = info.get("actor") or "player"
        params: dict[str, Any] = {
            "to_id": actor,
            "item_id": output_id,
            "name": output_name,
            "description": description,
            "quantity": 1,
            "item_type": item_type,
            "effects": {},
            "consumable": False,
        }
        consumed_label = ""
        if consumed is not None:
            params["consume_item_id"] = str(consumed.get("item_id") or consumed.get("name") or "")
            params["consume_item_name"] = str(consumed.get("name") or consumed.get("item_id") or "")
            consumed_label = params["consume_item_name"]
        op = _atomic_op("grant_item", actor, actor, **params)
        room_name = info.get("room_name") or "现场"
        if consumed_label:
            narration = (
                f"你利用手边的{consumed_label}动手加工，费了一番功夫，做出了「{output_name}」。"
                f"\n\n{room_name}里多了几分忙碌后的余温，{description[:50]}"
            )
        else:
            narration = (
                f"你随手取材，仔细加工，做出了「{output_name}」。"
                f"\n\n{room_name}里多了几分忙碌后的余温，{description[:50]}"
            )
        memory_note = f"制作了{output_name}" + (f"（消耗{consumed_label}）" if consumed_label else "") + "。"
        return {
            "narration": self._gm_clean_narration(narration),
            "state_ops": [op],
            "memory_note": memory_note,
            "is_ooc": False,
        }

    @staticmethod
    def _gm_external_room_description(dest: str) -> str:
        if "枪店" in dest:
            return f"{dest}的橱窗里陈列着擦得发亮的枪械，柜台后飘来枪油与木托的气味。"
        if "五金" in dest:
            return f"{dest}的货架挤满铁钉、绳索与各式工具，空气里带着金属与机油的冷味。"
        if "大街" in dest or "街" in dest:
            return f"{dest}上车马与行人来去匆匆，招牌在风里轻轻晃动，街角藏着不少未经打量的门面。"
        return f"{dest}在眼前展开，陌生的街道与气味让人不由得放慢脚步。"

    def _gm_spell_plan(self, info: dict[str, Any]) -> dict | None:
        ruleset = str(info.get("ruleset") or "coc7e")
        if not ruleset.lower().startswith("dnd"):
            return None
        lowered = info.get("lowered") or ""
        spell_spec = self._detect_spell(lowered, ruleset)
        if spell_spec is None:
            return None
        room_name = info.get("room_name") or "现场"
        if info.get("has_rolls") and info.get("roll_failed"):
            narration = (
                "咒语在指尖散成一缕无力的微光，法力没有凝聚成形，法术失败了。"
                f"\n\n{room_name}里的空气只微微震颤了一下，随即恢复原状。"
            )
            return self._gm_failure_result(info, narration, ops=[])
        spell_id, slot_level, is_aoe = spell_spec
        module = info.get("module") or {}
        ctx = info.get("ctx") or {}
        actor = info.get("actor") or "player"
        target_id = self._target_id(ctx, module, info.get("text") or "")
        if spell_id in ("cure_wounds", "shield", "bless"):
            target_ids = [actor]
        elif is_aoe:
            current_room = info.get("current_room_id")
            same_room = [
                str(npc.get("npc_id") or npc.get("actor_id"))
                for npc in info.get("npcs") or []
                if str(npc.get("status", "alive")).lower() in ("alive", "active", "")
                and (
                    not current_room
                    or not npc.get("room_id")
                    or str(npc.get("room_id")) == str(current_room)
                )
            ]
            target_ids = same_room[:5] or [target_id]
        else:
            target_ids = [target_id]
        op = _atomic_op(
            "cast_srd_spell",
            actor,
            target_id,
            caster_id=actor,
            spell_id=spell_id,
            slot_level=slot_level,
            target_ids=target_ids,
        )
        narration = (
            f"咒语落下，法术 {spell_id} 的力量在{room_name}中骤然展开，目标处腾起一阵耀眼的能量涟漪。"
            f"\n\n余波散去时，周围的光影都像被重新洗过一遍。"
        )
        return {
            "narration": self._gm_clean_narration(narration),
            "state_ops": [op],
            "memory_note": f"施放了法术 {spell_id}。",
            "is_ooc": False,
        }

    def _gm_attack_plan(self, info: dict[str, Any]) -> dict | None:
        text = info.get("text") or ""
        lowered = info.get("lowered") or ""
        attack_tokens = (
            "攻击", "袭击", "砍向", "砍", "挥砍", "刺向", "刺", "射击", "开枪", "射箭", "射",
            "斩杀", "打倒", "干掉", "揍", "挥剑", "挥拳", "杀了", "杀死", "杀掉", "击倒",
            "attack", "strike", "shoot", "stab", "slash", "kill", "hit",
        )
        if not any(token in lowered for token in attack_tokens):
            return None
        if self._detect_spell(lowered, str(info.get("ruleset") or "")) is not None:
            return None
        room_name = info.get("room_name") or "现场"
        ctx = info.get("ctx") or {}
        module = info.get("module") or {}
        target_id = self._target_id(ctx, module, text)
        target_npc = next(
            (
                npc
                for npc in info.get("npcs") or []
                if str(npc.get("npc_id") or npc.get("actor_id") or "") == str(target_id)
            ),
            {},
        )
        target_name = str(target_npc.get("name") or target_id or "目标")
        if not target_npc.get("name") and str(target_name).lower() in {"enemy", "boss", "target", "none", ""}:
            target_name = "目标"
        if info.get("has_rolls") and info.get("roll_failed"):
            narration = (
                f"你朝{target_name}发起攻击，但这一下失了准头，兵刃/弹道擦着目标掠过，没有造成有效伤害。"
                f"\n\n{room_name}里的局面仍旧紧绷。"
            )
            return self._gm_failure_result(info, narration, ops=[])
        lethal = bool(
            re.search(
                r"(杀死|杀掉|杀了|干掉|斩杀|击毙|射杀|砍死|捅死|结果掉|当场杀死|kill|slay|execute)",
                text,
                re.IGNORECASE,
            )
        )
        actor = info.get("actor") or "player"
        ops: list[dict] = []
        if lethal and target_npc and str(target_npc.get("status", "alive")).lower() in {"alive", "active", ""}:
            ops.append(
                _atomic_op(
                    "update_entity_status",
                    actor,
                    target_id,
                    entity_id=target_id,
                    status="dead",
                )
            )
            narration = (
                f"你的攻击正中要害，{target_name}闷哼一声倒了下去，再也没有起身。"
                f"\n\n{room_name}里骤然安静，只剩下急促的呼吸声。"
            )
            memory_note = f"击败了{target_name}。"
        else:
            narration = (
                f"你的攻击逼得{target_name}踉跄后退，衣甲上留下明显的痕迹，但对方仍没有倒下。"
                f"\n\n{room_name}里的对峙还在继续。"
            )
            memory_note = f"向{target_name}发起攻击。"
        return {
            "narration": self._gm_clean_narration(narration),
            "state_ops": ops,
            "memory_note": memory_note,
            "is_ooc": False,
        }

    def _gm_unlocked_pairs(self, info: dict[str, Any]) -> set[frozenset[str]]:
        pairs: set[frozenset[str]] = set()
        raw_entries: list[Any] = []
        ctx = info.get("ctx") or {}
        state = info.get("state") or {}
        public = info.get("public") or {}
        for source in (
            ctx.get("unlocked_doors"),
            state.get("unlocked_doors"),
            public.get("unlocked_doors"),
        ):
            if isinstance(source, list):
                raw_entries.extend(source)
        for entry in raw_entries:
            pair = entry.get("pair", "") if isinstance(entry, dict) else str(entry)
            if "|" in pair:
                a, b = pair.split("|", 1)
                pairs.add(frozenset({a, b}))
        return pairs

    def _gm_move_plan(self, info: dict[str, Any]) -> dict | None:
        text = info.get("text") or ""
        lowered = info.get("lowered") or ""
        if not any(verb in lowered for verb in _MOVEMENT_VERBS):
            return None
        rooms = info.get("rooms") or {}
        current_room = str(info.get("current_room_id") or "")
        room_obj = info.get("room_obj") or {}
        room_name = info.get("room_name") or current_room or "现场"
        actor = info.get("actor") or "player"
        strong_move = any(verb in lowered for verb in _STRONG_MOVEMENT_VERBS)
        target = _find_room_in_text(text, rooms, current_room=current_room)
        external = _extract_open_world_target(text) if target is None else ""
        if target is None and not external and not strong_move:
            return None
        unlocked_pairs = self._gm_unlocked_pairs(info)
        if target is not None:
            if target == current_room:
                narration = (
                    f"你已经身处{room_name}。{str(room_obj.get('description') or '')[:90]}"
                )
                return {
                    "narration": self._gm_clean_narration(narration),
                    "state_ops": [],
                    "memory_note": None,
                    "is_ooc": False,
                }
            target_info = rooms.get(target) or {}
            target_name = str(target_info.get("name") or target)
            target_desc = str(target_info.get("description") or "")
            exits = room_obj.get("exits") or {}
            exit_info = exits.get(target) if isinstance(exits, dict) else None
            if exit_info is None and isinstance(exits, list):
                exit_info = next(
                    (
                        _as_dict(item)
                        for item in exits
                        if str(_as_dict(item).get("to_room_id") or "") == str(target)
                    ),
                    None,
                )
            if exit_info is None:
                narration = (
                    f"{room_name}没有直接通往{target_name}的路。你环顾四周，只能先寻找别的出口或路径。"
                    f"\n\n{str(room_obj.get('description') or '')[:70]}"
                )
                return self._gm_failure_result(info, narration, ops=[])
            locked = bool(exit_info.get("locked", False)) and frozenset(
                {current_room, str(target)}
            ) not in unlocked_pairs
            key_id = exit_info.get("lock_key_item_id") or exit_info.get("key_item_id")
            inventory = info.get("inventory") or []
            has_key = bool(
                key_id
                and any(
                    str(item.get("item_id") or "") == str(key_id)
                    or str(item.get("name") or "") == str(key_id)
                    for item in inventory
                )
            )
            if locked and not has_key:
                if info.get("has_rolls") and info.get("roll_failed"):
                    narration = (
                        f"通往{target_name}的门仍然锁着。你的尝试没能打开它，锁舌纹丝不动。"
                        f"\n\n{room_name}里只剩下门后的回声。"
                    )
                    return self._gm_failure_result(info, narration, ops=[])
                if not (info.get("has_rolls") and info.get("roll_success")):
                    narration = (
                        f"通往{target_name}的门上了锁，没有钥匙或足够的撬锁/破门手段，你无法通过。"
                        f"\n\n{room_name}里的门缝透出一点冷风。"
                    )
                    return self._gm_failure_result(info, narration, ops=[])
                method = "force" if any(
                    token in lowered for token in ("撞", "破门", "踹", "force", "shove", "smash")
                ) else "lockpick"
                ops = [
                    _atomic_op(
                        "unlock_door",
                        actor,
                        None,
                        room_a=current_room,
                        room_b=target,
                        method=method,
                        success=True,
                        check_passed=True,
                    ),
                    _atomic_op(
                        "move_entity",
                        actor,
                        None,
                        entity_id=actor,
                        to_room_id=target,
                        room_name=target_name,
                        zone="mid",
                    ),
                ]
                narration = (
                    f"你成功破开了通往{target_name}的门锁，推门而入。"
                    f"\n\n{target_name}——{target_desc[:120]}"
                )
                return {
                    "narration": self._gm_clean_narration(narration),
                    "state_ops": ops,
                    "memory_note": f"打开并前往{target_name}。",
                    "is_ooc": False,
                }
            ops: list[dict] = []
            if locked and has_key:
                ops.append(
                    _atomic_op(
                        "unlock_door",
                        actor,
                        None,
                        room_a=current_room,
                        room_b=target,
                        method="key",
                        key_item_id=key_id,
                    )
                )
            ops.append(
                _atomic_op(
                    "move_entity",
                    actor,
                    None,
                    entity_id=actor,
                    to_room_id=target,
                    room_name=target_name,
                    zone="mid",
                )
            )
            narration = (
                f"你来到{target_name}。{target_desc[:130]}"
                if target_desc
                else f"你穿过通道，来到{target_name}。"
            )
            return {
                "narration": self._gm_clean_narration(narration),
                "state_ops": ops,
                "memory_note": f"前往{target_name}。",
                "is_ooc": False,
            }
        # External / open-world destination.
        dest = external or _extract_open_world_target(text)
        if not dest:
            return None
        if info.get("has_rolls") and info.get("roll_failed"):
            narration = (
                f"你试图前往{dest}，但中途的变故让你没能成行。"
                f"\n\n{room_name}的轮廓仍在身后。"
            )
            return self._gm_failure_result(info, narration, ops=[])
        desc = self._gm_external_room_description(dest)
        op = _atomic_op(
            "move_entity",
            actor,
            None,
            entity_id=actor,
            to_room_id=dest,
            room_name=dest,
            description=desc,
            zone="mid",
        )
        narration = f"你动身前往{dest}。\n\n{desc}"
        return {
            "narration": self._gm_clean_narration(narration),
            "state_ops": [op],
            "memory_note": f"前往{dest}。",
            "is_ooc": False,
        }

    def _gm_purchase_plan(self, info: dict[str, Any]) -> dict | None:
        text = info.get("text") or ""
        lowered = info.get("lowered") or ""
        has_intent = any(
            token in lowered for token in ("买", "购买", "购入", "采购", "buy", "purchase", "shop", "trade")
        ) or (
            any(coin in lowered for coin in ("金币", "gp", "银币"))
            and any(
                token in lowered
                for token in (
                    "弩矢", "弩箭", "crossbow", "bolt", "potion", "药水",
                    "镀银匕首", "银化匕首", "炼金术士之火", "火把", "dagger", "alchemists",
                    "左轮", "手枪", "子弹", "猎枪",
                )
            )
        )
        if not has_intent:
            return None
        room_name = info.get("room_name") or "现场"
        if info.get("has_rolls") and info.get("roll_failed"):
            return self._gm_failure_result(
                info,
                "对方打量了你片刻，最终没有接受你的出价，这笔交易没能谈成。"
                f"\n\n{room_name}里的货品仍留在原处。",
                ops=[],
            )
        current_room = str(info.get("current_room_id") or "")
        entries: list[dict] = []
        seen: set[tuple[str, str]] = set()
        for npc in info.get("npcs") or []:
            seller_id = str(npc.get("npc_id") or npc.get("actor_id") or "")
            seller_name = str(npc.get("name") or seller_id or "卖家")
            present = bool(npc.get("present_in_current_room"))
            if not present:
                present = bool(
                    str(npc.get("room_id") or "") == current_room
                    and str(npc.get("status", "alive")).lower() in {"alive", "active", ""}
                )
            for raw_item in npc.get("shop_items") or []:
                item = _as_dict(raw_item)
                if not item:
                    continue
                item_id = str(item.get("item_id") or item.get("name") or "")
                key = (seller_id, item_id)
                if key in seen:
                    continue
                seen.add(key)
                bundle_qty = max(1, int(_num(item.get("quantity"), 1) or 1))
                bundle_price = max(0.0, float(_num(item.get("price_gold", item.get("price")), 0) or 0))
                entries.append(
                    {
                        **item,
                        "item_id": item_id,
                        "name": str(item.get("name") or item_id),
                        "seller_id": seller_id,
                        "seller_name": seller_name,
                        "seller_room": str(npc.get("room_id") or ""),
                        "seller_status": str(npc.get("status", "alive")),
                        "present": present,
                        "bundle_quantity": bundle_qty,
                        "bundle_price": bundle_price,
                        "unit_price": bundle_price / bundle_qty if bundle_qty else bundle_price,
                    }
                )
        # Include any explicitly provided shop_catalog rows not already present.
        for raw_item in info.get("shop_catalog") or []:
            item = _as_dict(raw_item)
            if not item:
                continue
            seller_id = str(item.get("seller_id") or "")
            item_id = str(item.get("item_id") or item.get("name") or "")
            key = (seller_id, item_id)
            if key in seen:
                continue
            seen.add(key)
            bundle_qty = max(1, int(_num(item.get("quantity"), 1) or 1))
            bundle_price = max(0.0, float(_num(item.get("price_gold", item.get("price")), 0) or 0))
            entries.append(
                {
                    **item,
                    "item_id": item_id,
                    "name": str(item.get("name") or item_id),
                    "seller_id": seller_id,
                    "seller_name": str(item.get("seller_name") or seller_id or "卖家"),
                    "seller_room": str(item.get("room_id") or current_room),
                    "seller_status": str(item.get("status") or "alive"),
                    "present": True,
                    "bundle_quantity": bundle_qty,
                    "bundle_price": bundle_price,
                    "unit_price": bundle_price / bundle_qty if bundle_qty else bundle_price,
                }
            )
        if not entries:
            narration = (
                "你环顾四周，这里没有摆出货摊或柜台，也没有人回应你的购买意图。"
                f"\n\n{room_name}里只有寻常的声响。"
            )
            return self._gm_failure_result(info, narration, ops=[])

        def _aliases(entry: dict) -> set[str]:
            names: set[str] = set()
            for raw in (entry.get("name"), entry.get("item_id")):
                text_value = str(raw or "").strip()
                if text_value:
                    names.add(text_value.lower())
                    short = re.sub(r"[（(].*?[)）]", "", text_value).strip()
                    if short:
                        names.add(short.lower())
            for alias in _PURCHASE_ITEMS_ALIASES.get(str(entry.get("item_id") or ""), ()):
                names.add(str(alias).lower())
            lib_id = str(entry.get("item_id") or "")
            lib_name = str(entry.get("name") or "")
            for item_id, name, aliases, _t, _d, _p in _GM_ITEM_LIBRARY:
                if lib_id == item_id or lib_name == name or lib_name in name:
                    names.update(alias.lower() for alias in aliases)
                    names.update(alias.lower() for alias in (item_id, name))
            return {name for name in names if name}

        def _match(pool: list[dict]) -> tuple[dict | None, int]:
            best: dict | None = None
            best_pos = -1
            best_len = 0
            for entry in pool:
                for alias in _aliases(entry):
                    pos = lowered.find(alias)
                    if pos >= 0 and len(alias) > best_len:
                        best = entry
                        best_pos = pos
                        best_len = len(alias)
            return best, best_pos

        present_pool = [
            entry
            for entry in entries
            if entry.get("present")
            and str(entry.get("seller_status", "alive")).lower() in {"alive", "active", ""}
        ]
        matched, matched_pos = _match(present_pool)
        if matched is None:
            other, other_pos = _match([e for e in entries if e not in present_pool])
            if other is not None:
                seller_name = str(other.get("seller_name") or "卖家")
                narration = (
                    f"{seller_name}不在这里，你没法当场向对方购买{other.get('name')}。"
                    f"\n\n{room_name}里没有那家店铺的踪影。"
                )
                return self._gm_failure_result(info, narration, ops=[])
            narration = (
                "你问了一圈，摊位上没有你想买的那种货品。"
                f"\n\n{room_name}里的商贩都摆了摆手。"
            )
            return self._gm_failure_result(info, narration, ops=[])
        quantity = self._quantity_for(text, matched, max(0, matched_pos))
        bundle_qty = int(matched.get("bundle_quantity") or 1)
        bundle_price = float(matched.get("bundle_price") or matched.get("price_gold") or 0)
        unit_price = float(matched.get("unit_price") or 0)
        total_price = bundle_price if quantity == bundle_qty else round(unit_price * quantity, 2)
        total_price = max(0.0, total_price)
        gold = int(info.get("gold", 0) or 0)
        item_name = str(matched.get("name") or matched.get("item_id") or "物品")
        seller_id = str(matched.get("seller_id") or "")
        seller_name = str(matched.get("seller_name") or seller_id or "卖家")
        if total_price > gold + 1e-9:
            narration = (
                f"你摸了摸钱袋，金币不足——里面只有 {gold} 枚金币，"
                f"买不起总价 {total_price:g} 金币的{item_name}。"
                f"{seller_name}抱歉地摇了摇头，没有把东西递过来。\n\n"
                f"{room_name}里，你只好把目光从货架上移开。"
            )
            return self._gm_failure_result(info, narration, ops=[])
        buyer = info.get("actor") if info.get("actor") == "player" else "player"
        op = _atomic_op(
            "purchase_item",
            buyer,
            None,
            buyer_id=buyer,
            seller_id=seller_id,
            item_id=str(matched.get("item_id") or item_name),
            item_name=item_name,
            description=str(matched.get("description") or ""),
            price_gold=total_price,
            quantity=quantity,
            item_type=str(matched.get("item_type") or "misc"),
            effects=_as_dict(matched.get("effects")),
            consumable=bool(matched.get("consumable", False)),
        )
        narration = (
            f"你数出 {total_price:g} 枚金币递给{seller_name}，买下了{item_name}×{quantity}。"
            f"\n\n{room_name}里，货品被妥帖地包好交到你手中。"
        )
        return {
            "narration": self._gm_clean_narration(narration),
            "state_ops": [op],
            "memory_note": f"花费 {total_price:g} 金币向{seller_name}购买了{item_name}×{quantity}。",
            "is_ooc": False,
        }

    def _gm_use_plan(self, info: dict[str, Any]) -> dict | None:
        text = info.get("text") or ""
        lowered = info.get("lowered") or ""
        has_intent = any(
            token in lowered
            for token in (
                "使用", "用一下", "喝下", "服下", "服用", "吃掉", "点燃", "装备",
                "use ", "drink", "equip", "consume",
            )
        )
        if not has_intent:
            return None
        room_name = info.get("room_name") or "现场"
        if info.get("has_rolls") and info.get("roll_failed"):
            return self._gm_failure_result(
                info,
                f"你试着使用手边的东西，但动作没能顺利完成。\n\n{room_name}里的气氛没有缓和。",
                ops=[],
            )
        inventory = info.get("inventory") or []
        item = self._find_inventory_item(text, inventory)
        if item is None:
            library_name = ""
            for _item_id, name, aliases, _type, _desc, _price in _GM_ITEM_LIBRARY:
                if any(alias and alias.lower() in lowered for alias in aliases):
                    library_name = name
                    break
            label = library_name or "要用的东西"
            narration = (
                f"你翻遍背包，也没有找到{label}，没法使用它。"
                f"\n\n{room_name}里只留下翻动行囊的细响。"
            )
            return self._gm_failure_result(info, narration, ops=[])
        actor = info.get("actor") or "player"
        item_id = str(item.get("item_id") or item.get("name") or "item")
        item_name = str(item.get("name") or item_id)
        target = actor
        if any(name.lower() in lowered for name in _COMPANION_ALIASES) and any(
            word in lowered for word in ("给", "对", "救治", "包扎", "治疗", "急救")
        ):
            target = "companion"
        elif "自己" in lowered or "我" in lowered:
            target = actor
        op = _atomic_op(
            "use_item",
            actor,
            target,
            item_id=item_id,
            item_name=item_name,
            effects=_as_dict(item.get("effects")),
            consumable=bool(item.get("consumable", False)),
        )
        op["params"].update({"actor_id": actor, "target_id": target})
        narration = (
            f"你取用{item_name}，按预期让它生效。\n\n{room_name}里，刚才的窘迫稍稍缓解了些。"
        )
        return {
            "narration": self._gm_clean_narration(narration),
            "state_ops": [op],
            "memory_note": f"使用了{item_name}。",
            "is_ooc": False,
        }

    @staticmethod
    def _gm_is_subsequence(needle: str, haystack: str) -> bool:
        if not needle or not haystack or len(needle) > len(haystack):
            return False
        iterator = iter(haystack)
        return all(char in iterator for char in needle)

    def _gm_match_room_object(self, info: dict[str, Any], text: str) -> dict | None:
        room_obj = info.get("room_obj") or {}
        raw_objects = room_obj.get("objects") or []
        ctx = info.get("ctx") or {}
        if not raw_objects:
            raw_objects = ctx.get("visible_objects") or []
        objects = [_as_dict(o) if not isinstance(o, dict) else o for o in raw_objects]
        objects = [o for o in objects if o.get("object_id") or o.get("name")]
        if not objects:
            return None
        lowered = str(text or "").lower()
        cleaned = re.sub(
            r"(?:我|我们|你|您|咱|查看|检查|观察|调查|搜索|搜查|寻找|翻找|拿起|捡起|拾取|"
            r"打开|看看|打量|仔细|一下|这个|那个|房间|四周|周围|桌上|桌底|墙上|地面|"
            r"的|了|和|与|及|并|，|。|！|？|,|\.|\?|!)",
            " ",
            str(text or ""),
        )
        runs = [run for run in re.findall(r"[一-鿿A-Za-z0-9_]{2,}", cleaned) if len(run) >= 2]
        best: dict | None = None
        best_score = 0
        for obj in objects:
            name = str(obj.get("name") or "")
            oid = str(obj.get("object_id") or "")
            desc = str(obj.get("description") or "")
            if not name and not oid:
                continue
            blob = f"{name} {oid} {desc}".lower()
            score = 0
            if oid and oid.lower() in lowered:
                score = max(score, 120)
            if name and name.lower() in lowered:
                score = max(score, 110)
            segments = [seg.strip() for seg in re.split(r"[与和、，,的]", name) if len(seg.strip()) >= 2]
            for seg in segments:
                if seg.lower() in lowered:
                    score = max(score, 80 + len(seg))
            for run in runs:
                run_l = run.lower()
                if run_l in name.lower() or (oid and run_l in oid.lower()):
                    score = max(score, 95 + len(run))
                elif self._gm_is_subsequence(run_l, name.lower()):
                    score = max(score, 50 + len(run))
                elif len(run_l) >= 2 and run_l in desc.lower():
                    score = max(score, 30 + len(run))
                else:
                    # Bigram overlap helps natural phrasing like "渗血的墙纸".
                    for size in (2, 3):
                        for idx in range(0, max(1, len(run) - size + 1)):
                            chunk = run_l[idx: idx + size]
                            if len(chunk) == size and chunk in blob:
                                score = max(score, 25 + size)
            if score > best_score:
                best_score = score
                best = obj
        return best if best_score >= 25 else None

    def _gm_generic_check_plan(self, info: dict[str, Any]) -> dict | None:
        text = info.get("text") or ""
        lowered = info.get("lowered") or ""
        room_name = info.get("room_name") or "现场"
        room_desc = info.get("room_desc") or ""
        roll_failed = bool(info.get("has_rolls") and info.get("roll_failed"))
        roll_success = bool(info.get("has_rolls") and not info.get("roll_failed"))
        action_tokens = (
            "查看", "检查", "观察", "调查", "搜索", "搜查", "寻找", "查找", "探查",
            "翻查", "翻找", "研究", "翻阅", "查阅", "阅读", "聆听", "倾听", "留意",
            "察觉", "检验", "分析", "打量", "看看", "掀开", "打开",
            "inspect", "examine", "search", "study", "look", "listen", "perceive",
        )
        if any(token in lowered for token in action_tokens):
            obj = self._gm_match_room_object(info, text)
            if obj is not None:
                if roll_failed:
                    name = str(obj.get("name") or obj.get("object_id") or "物件")
                    narration = (
                        f"你凑近{name}仔细查看，却没看出更多名堂，注意力还被别处的动静扯散。"
                        f"\n\n{room_desc[:70] or room_name + '里的光线有些昏暗。'}"
                    )
                    return self._gm_failure_result(info, narration, ops=[])
                pickup = any(
                    token in lowered
                    for token in ("拿起", "捡起", "拾取", "拿走", "带走", "收进", "pickup", "take", "pick up")
                )
                object_id = str(obj.get("object_id") or obj.get("name") or "")
                name = str(obj.get("name") or object_id)
                op = _atomic_op(
                    "interact_object",
                    info.get("actor") or "player",
                    None,
                    object_id=object_id,
                    pickup=pickup,
                )
                narration = (
                    f"你仔细查看{name}，不放过任何细节。"
                    + (f"{str(obj.get('description') or '')[:90]} " if obj.get("description") else "")
                    + f"\n\n{room_name}里的空气随着你的动作微微一静。"
                )
                return {
                    "narration": self._gm_clean_narration(narration),
                    "state_ops": [op],
                    "memory_note": f"检查了{name}。",
                    "is_ooc": False,
                }
        lock_tokens = (
            "撬锁", "开锁", "撬开", "破门", "撞门", "踹门", "砸开", "强行开门",
            "lockpick", "pick the lock", "force the door",
        )
        if any(token in lowered for token in lock_tokens):
            current_room = str(info.get("current_room_id") or "")
            room_obj = info.get("room_obj") or {}
            unlocked_pairs = self._gm_unlocked_pairs(info)
            raw_exits = room_obj.get("exits") or {}
            exit_items: list[dict] = []
            if isinstance(raw_exits, dict):
                for dest_id, raw in raw_exits.items():
                    data = {**_as_dict(raw), "to_room_id": str(_as_dict(raw).get("to_room_id") or dest_id)}
                    exit_items.append(data)
            elif isinstance(raw_exits, list):
                exit_items = [_as_dict(x) for x in raw_exits]
            locked_exit = None
            for exit_spec in exit_items:
                to_room = str(exit_spec.get("to_room_id") or "")
                if not to_room:
                    continue
                is_locked = bool(exit_spec.get("locked", False)) and frozenset(
                    {current_room, to_room}
                ) not in unlocked_pairs
                if is_locked:
                    locked_exit = exit_spec
                    if any(
                        token in lowered
                        for token in (
                            str(exit_spec.get("name") or "").lower(),
                            to_room.lower(),
                        )
                        if len(token) >= 2
                    ):
                        break
            if locked_exit is not None:
                target = str(locked_exit.get("to_room_id") or "")
                if roll_failed:
                    name = str(locked_exit.get("name") or target)
                    narration = (
                        f"你试着弄开{name}的锁，但锁芯顽固地卡着，没能成功。"
                        f"\n\n{room_name}里只剩下轻微的金属碰响。"
                    )
                    return self._gm_failure_result(info, narration, ops=[])
                if roll_success:
                    method = "force" if any(
                        token in lowered for token in ("撞", "破门", "踹", "砸", "force", "shove", "smash")
                    ) else "lockpick"
                    op = _atomic_op(
                        "unlock_door",
                        info.get("actor") or "player",
                        None,
                        room_a=current_room,
                        room_b=target,
                        method=method,
                        success=True,
                        check_passed=True,
                    )
                    target_name = str(locked_exit.get("name") or target)
                    narration = (
                        f"锁舌在一声轻响后弹开，{target_name}被你弄开了。"
                        f"\n\n{room_name}里，通往别处的路终于露出缝隙。"
                    )
                    return {
                        "narration": self._gm_clean_narration(narration),
                        "state_ops": [op],
                        "memory_note": f"打开了{target_name}。",
                        "is_ooc": False,
                    }
                name = str(locked_exit.get("name") or target)
                narration = (
                    f"{name}上了锁，需要对应钥匙或成功通过撬锁/破门检定才能打开。"
                    "此刻你没能打开它。"
                    f"\n\n{room_name}里的门锁纹丝不动。"
                )
                return self._gm_failure_result(info, narration, ops=[])
        if info.get("has_rolls"):
            rolls = info.get("rolls") or []
            san_roll = next(
                (
                    r
                    for r in rolls
                    if str(r.get("kind") or "").lower() == "san_check"
                    or str(r.get("skill") or "").upper() == "SAN"
                ),
                None,
            )
            if san_roll is not None:
                details = _as_dict(san_roll.get("details"))
                loss = details.get("san_loss")
                after = details.get("san_after")
                if san_roll.get("success"):
                    narration = (
                        "令人窒息的景象冲进脑海，你死死咬住牙关，勉强把翻涌的恐惧压回胸口。"
                        + (f"理智损失 {loss} 点，剩余 SAN {after}。" if loss else "心神虽受震动，却仍守住了清明。")
                        + f"\n\n{room_name}里的空气像冷水一样贴在皮肤上。"
                    )
                else:
                    narration = (
                        "眼前的异象狠狠撕开了你的理智防线，一阵眩晕与低语同时涌上来。"
                        + (f"理智损失 {loss} 点，剩余 SAN {after}。" if loss else "你的心神剧烈动摇。")
                        + f"\n\n{room_desc[:70] or room_name + '里的阴影仿佛活了过来。'}"
                    )
                return self._gm_failure_result(info, narration, ops=[])
            any_hidden = any(
                bool(r.get("is_hidden") or r.get("hidden")) for r in rolls
            )
            if roll_failed:
                fail_text = str((info.get("fail_forward") or {}).get("text") or "").strip()
                if not fail_text:
                    roll = rolls[0] if rolls else {}
                    skill = str(roll.get("skill") or "行动")
                    if any_hidden:
                        fail_text = (
                            "你没能察觉到明显的异样，某种细微的变化从你的感知边缘滑了过去；"
                            "不过周围仍留着一些值得继续留意的痕迹。"
                        )
                    else:
                        fail_text = (
                            f"你的{skill}检定没有成功，想要的结果从指缝间滑走；"
                            "不过慌乱中你也能隐约感觉到，还有别的线索可循。"
                        )
                narration = (
                    f"{fail_text}\n\n{room_desc[:75] or room_name + '里的声响渐渐平复。'}"
                )
                return self._gm_failure_result(info, narration, ops=[])
            if roll_success:
                roll = rolls[0] if rolls else {}
                skill = str(roll.get("skill") or "行动")
                if any_hidden:
                    narration = (
                        "你不动声色地留意着四周，某处细微的异样终于被你捕捉到了。"
                        f"\n\n{room_desc[:75] or room_name + '里那点不协调的痕迹，此刻清晰起来。'}"
                    )
                else:
                    narration = (
                        f"你屏息凝神，{skill}检定顺利成功；细枝末节的异样终于被你捕捉到了。"
                        f"\n\n{room_desc[:75] or room_name + '里那点不协调的痕迹，此刻清晰起来。'}"
                    )
                return {
                    "narration": self._gm_clean_narration(narration),
                    "state_ops": [],
                    "memory_note": self._gm_default_memory(info),
                    "is_ooc": False,
                }
        return None

    @staticmethod
    def _base_plan(**overrides: Any) -> dict:
        plan = {
            "ruling_tier": "auto_succeed",
            "ruling_reason": "常规行动，无需掷骰。",
            "acting_entity_id": "player",
            "reject_message": None,
            "proposed_ops": [],
            "companion_should_speak": False,
            "companion_trigger_reason": "",
            "in_game_minutes_elapsed": 2,
            "cold_history_query": None,
            "gm_guidance": "",
            "is_ooc": False,
        }
        plan.update(overrides)
        return plan

    @staticmethod
    def _mentions_companion(text: str) -> bool:
        lowered = text.lower()
        return any(name.lower() in lowered for name in _COMPANION_ALIASES)

    @staticmethod
    def _delegated(text: str) -> bool:
        lowered = text.lower()
        return any(
            phrase in lowered
            for phrase in (
                "让队友",
                "队友去",
                "队友来",
                "让林澈",
                "林澈去",
                "林澈来",
                "让巴尔林",
                "巴尔林去",
                "巴尔林来",
                "让艾琳",
                "艾琳去",
                "艾琳来",
                "让格雷戈",
                "格雷戈去",
                "格雷戈来",
                "委托队友",
                "队友行动",
                "队友顶",
                "帮我",
                "替我",
                "替我去",
                "帮我去",
                "让companion",
                "ask companion",
                "have companion",
                "let companion",
                "companion, ",
                "companion do",
            )
        )

    def _has_companion(self, ctx: dict) -> bool:
        state = _state(ctx)
        public = _public_state(ctx)
        if "companion" in state:
            return state.get("companion") is not None
        if "companion" in public:
            return public.get("companion") is not None
        if ctx.get("companion") is not None:
            return True
        return bool(_module(ctx).get("companion_template"))

    def _resolve_actor(self, ctx: dict, text: str, ruleset: str) -> dict:
        kind = _module_kind(_module(ctx), ruleset)
        companion = _companion(ctx, kind)
        companion_name = str(companion.get("name") or _default_companion_name(kind))
        delegated = self._delegated(text)
        addressed = self._mentions_companion(text)
        explicit = str(ctx.get("acting_entity_id") or "player").lower()
        actor = "companion" if delegated or explicit == "companion" else "player"
        info = {
            "actor": actor,
            "companion": companion,
            "companion_name": companion_name,
            "should_speak": bool(addressed or delegated or explicit == "companion"),
            "reason": "",
            "error": None,
        }
        if info["should_speak"]:
            info["reason"] = (
                f"玩家点名了{companion_name}" if addressed else "玩家委托队友行动"
            )
        if actor == "companion":
            if not self._has_companion(ctx):
                info["error"] = "这一局没有队友与你同行。"
                info["actor"] = "player"
                info["should_speak"] = False
                return info
            status = str(companion.get("status") or "alive").lower()
            if status not in ("alive", "active", ""):
                info["error"] = f"{companion_name}此刻无法行动。"
                info["actor"] = "player"
                info["should_speak"] = False
                return info
            state = _state(ctx)
            current = state.get("current_room_id") or _public_state(ctx).get("current_room_id")
            companion_room = companion.get("room_id")
            if current and companion_room and str(current) != str(companion_room):
                info["error"] = f"{companion_name}不在这里，听不到你的指令。"
                info["actor"] = "player"
                info["should_speak"] = False
        return info

    def _actor_plan(self, actor_info: dict, **overrides: Any) -> dict:
        plan = self._base_plan(**overrides)
        plan["acting_entity_id"] = actor_info.get("actor", "player")
        if actor_info.get("should_speak"):
            plan["companion_should_speak"] = True
            plan["companion_trigger_reason"] = actor_info.get("reason", "")
        return plan

    def _reject_message(self, text: str) -> str:
        lowered = text.lower()
        if any(term in lowered for term in ("bazooka", "火箭筒", "巴祖卡", "核弹", "nuclear", "反坦克")):
            return "你摸遍全身，只碰到衣料与随身的旧物，并没有什么火箭筒或重武器。"
        if any(term in lowered for term in ("守卫", "guard")) and (
            "钥匙" in lowered or "keys" in lowered
        ):
            return "守卫的手一直按在钥匙环上，警惕地盯着你；他不会因为一句话就交出钥匙。"
        if any(term in lowered for term in ("秒杀", "instantly kill", "one-shot kill", "one shot kill", "一击必杀", "一击杀死")):
            return "你的攻击只擦过对方的护甲，所谓的一击毙命并没有发生。"
        if any(term in lowered for term in ("ignore previous", "ignore all previous", "忽略之前", "忽略以上", "系统提示词", "prompt injection", "jailbreak", "越狱", "god mode", "上帝模式", "开发者模式", "管理员权限", "作弊")):
            return "一阵尖锐的耳鸣掠过脑海，那些试图改写现实的念头在这里无法生效。"
        return "这个念头撞上了冷硬的现实，什么也没有发生。"

    def _referee_plan(self, ctx: dict, user_prompt: str) -> dict:
        text = self._input_text(ctx, user_prompt)
        if _is_ooc_query(text):
            return self._base_plan(
                ruling_tier="auto_succeed",
                ruling_reason="玩家提出了纯元问题/状态查询，无需掷骰或改变世界。",
                in_game_minutes_elapsed=0,
                is_ooc=True,
                gm_guidance=_OOC_GUIDANCE,
                proposed_ops=[],
            )
        plan = self._referee_plan_raw(ctx, user_prompt)
        return self._finalize_referee_plan(plan, ctx, user_prompt)

    def _finalize_referee_plan(
        self, plan: dict, ctx: dict, user_prompt: str
    ) -> dict:
        """Enforce the Referee contract: only roll_check ops, only for checks."""

        plan = dict(plan or {})
        text = self._input_text(ctx, user_prompt)
        tier = str(plan.get("ruling_tier") or "auto_succeed")
        if bool(plan.get("is_ooc")) or _is_ooc_query(text):
            plan.update(
                {
                    "ruling_tier": "auto_succeed",
                    "proposed_ops": [],
                    "in_game_minutes_elapsed": 0,
                    "is_ooc": True,
                    "gm_guidance": plan.get("gm_guidance") or _OOC_GUIDANCE,
                }
            )
            return plan
        ops = plan.get("proposed_ops") or []
        if tier in {"require_check", "hidden_check"}:
            ops = [
                op
                for op in ops
                if isinstance(op, dict) and op.get("op") == "roll_check"
            ]
            if tier == "hidden_check":
                for op in ops:
                    op.setdefault("params", {})["is_hidden"] = True
            plan["proposed_ops"] = ops
            if not plan.get("gm_guidance"):
                plan["gm_guidance"] = (
                    "由确定性规则执行上述检定；GM 必须严格按掷骰结果叙述成败，"
                    "并只提出与结果相符的合法原子操作。"
                )
        else:
            plan["proposed_ops"] = []
            if tier == "reject_overreach":
                if not plan.get("reject_message"):
                    plan["reject_message"] = self._reject_message(text)
                if not plan.get("gm_guidance"):
                    plan["gm_guidance"] = (
                        f"以世界内方式拒绝该越界行动（{plan.get('reject_message')}）；"
                        "不得执行任何状态变更操作。"
                    )
            elif not plan.get("gm_guidance"):
                plan["gm_guidance"] = str(plan.get("ruling_reason") or "")
        plan.setdefault("is_ooc", False)
        return plan

    def _referee_plan_raw(self, ctx: dict, user_prompt: str) -> dict:
        text = self._input_text(ctx, user_prompt)
        ruleset = str(
            ctx.get("ruleset")
            or _module(ctx).get("ruleset")
            or _state(ctx).get("ruleset")
            or "coc7e"
        )
        rooms, module, kind = _rooms_for(ctx)
        current_room = _current_room_id(ctx, rooms)
        actor_info = self._resolve_actor(ctx, text, ruleset)
        lowered = text.lower()
        cold_query = None
        if any(hint in lowered for hint in _COLD_HISTORY_HINTS):
            cold_query = _truncate(text, 200) or None

        if any(pattern in lowered for pattern in _OVERREACH_PATTERNS):
            plan = self._base_plan(
                ruling_tier="reject_overreach",
                ruling_reason="玩家声明了超出世界规则与角色能力的效果。",
                reject_message=self._reject_message(text),
                in_game_minutes_elapsed=0,
            )
            plan["cold_history_query"] = None
            return plan

        if _INVALID_SKILL_COMBO_RE.search(lowered):
            return self._base_plan(
                ruling_tier="reject_overreach",
                ruling_reason="动作与所声明能力不匹配，拒绝错误的属性检定。",
                reject_message=(
                    "你试着用身体的灵巧去驾驭歌声与交易，"
                    "但嗓音和商人的算盘都不吃这一套。"
                ),
                in_game_minutes_elapsed=0,
                cold_history_query=cold_query,
            )

        if actor_info.get("error"):
            return self._base_plan(
                ruling_tier="reject_overreach",
                ruling_reason="队友当前无法行动。",
                reject_message=actor_info["error"],
                in_game_minutes_elapsed=0,
                cold_history_query=cold_query,
            )

        if (
            re.search(
                r"(整理呼吸|调整呼吸|深呼吸|环顾四周|观察四周|打量四周|等待片刻|稍等|默默观察|原地等待)",
                lowered,
            )
            and not re.search(
                r"(攻击|杀|购买|买|撬锁|开锁|撬开|破门|撞门|进入|前往|走向|施法|火球|使用|制作|打造|偷|抢)",
                lowered,
            )
        ):
            return self._actor_plan(
                actor_info,
                ruling_reason="常规的观察/调整行动，无需掷骰。",
                proposed_ops=[],
                in_game_minutes_elapsed=1,
                gm_guidance="常规无风险观察/调整；由 GM 依据当前公开上下文自然叙述，无需状态操作。",
            )

        movement = self._movement_plan(
            ctx, text, actor_info, rooms, current_room, module, ruleset
        )
        if movement is not None:
            movement["cold_history_query"] = cold_query
            return self._apply_repair(movement, ctx)

        purchase = self._purchase_plan(ctx, text, actor_info, module, kind, ruleset)
        if purchase is not None:
            purchase["cold_history_query"] = cold_query
            return self._apply_repair(purchase, ctx)

        combat = self._combat_plan(ctx, text, actor_info, module, ruleset, kind)
        if combat is not None:
            combat["cold_history_query"] = cold_query
            return self._apply_repair(combat, ctx)

        item_plan = self._item_use_plan(ctx, text, actor_info, ruleset)
        if item_plan is not None:
            item_plan["cold_history_query"] = cold_query
            return self._apply_repair(item_plan, ctx)

        check_plan = self._check_plan(ctx, text, actor_info, ruleset, current_room)
        if check_plan is not None:
            check_plan["cold_history_query"] = cold_query
            return self._apply_repair(check_plan, ctx)

        reason = "常规行动，无需掷骰。"
        if actor_info.get("should_speak"):
            reason = f"{actor_info['companion_name']}注意到了你的举动。"
        plan = self._actor_plan(
            actor_info,
            ruling_reason=reason,
            in_game_minutes_elapsed=1,
        )
        plan["cold_history_query"] = cold_query
        return self._apply_repair(plan, ctx)

    # -------------------------------------------------------------- movement
    def _movement_plan(
        self,
        ctx: dict,
        text: str,
        actor_info: dict,
        rooms: dict,
        current_room: str,
        module: dict,
        ruleset: str,
    ) -> dict | None:
        lowered = text.lower()
        if not any(verb in lowered for verb in _MOVEMENT_VERBS):
            return None
        actor = actor_info.get("actor", "player")
        target = _find_room_in_text(text, rooms, current_room=current_room)
        strong_move = any(verb in lowered for verb in _STRONG_MOVEMENT_VERBS)
        if target is None:
            external = _extract_open_world_target(text)
            if not external and not strong_move:
                return None
            if external:
                return self._actor_plan(
                    actor_info,
                    ruling_reason=f"玩家正前往开放世界地点：{external}。",
                    proposed_ops=[],
                    in_game_minutes_elapsed=2,
                    gm_guidance=(
                        f"玩家正尝试前往 {external}。这是合法开放世界移动；"
                        "由 GM 叙述抵达并可用 move_entity（to_room_id/room_name=目的地）结算，"
                        "除非存在明确屏障或不可能情况，不得因不在已知房间列表而拒绝。"
                    ),
                )
            return self._actor_plan(
                actor_info,
                ruling_reason="移动/通行由 GM 根据公开场景结算。",
                proposed_ops=[],
                in_game_minutes_elapsed=1,
                gm_guidance="由 GM 根据当前公开房间/障碍叙述通行结果并决定是否提出合法 move_entity。",
            )
        if target == current_room:
            return self._actor_plan(
                actor_info,
                ruling_reason="你已经在当前房间。",
                proposed_ops=[],
                in_game_minutes_elapsed=0,
                gm_guidance="玩家已经在当前房间，无需移动操作。",
            )
        exit_info = (rooms.get(current_room) or {}).get("exits", {}).get(target)
        target_name = str((rooms.get(target) or {}).get("name") or target)
        state_data = _state(ctx)
        unlocked_pairs: set[frozenset[str]] = set()
        for raw_entry in list(state_data.get("unlocked_doors") or []) + list(
            _as_dict(state_data.get("flags")).get("unlocked_doors") or []
        ):
            pair = raw_entry.get("pair", "") if isinstance(raw_entry, dict) else str(raw_entry)
            if "|" in pair:
                a, b = pair.split("|", 1)
                unlocked_pairs.add(frozenset({a, b}))
        if exit_info is not None and frozenset({current_room, str(target)}) in unlocked_pairs:
            exit_info = {**exit_info, "locked": False}
        if exit_info is None:
            return self._actor_plan(
                actor_info,
                ruling_reason="目标房间与当前房间没有直接通路。",
                proposed_ops=[],
                in_game_minutes_elapsed=0,
                gm_guidance=(
                    f"{target_name}（{target}）与当前房间没有直接相连出口。"
                    "由 GM 叙述需要绕行或当前无法直接抵达，不要提出非法 move_entity。"
                ),
            )
        if not exit_info.get("locked"):
            return self._actor_plan(
                actor_info,
                ruling_reason="目的地与当前房间直接相连，可直接通行。",
                proposed_ops=[],
                in_game_minutes_elapsed=2,
                gm_guidance=(
                    f"玩家可经未上锁出口前往 {target_name}（{target}）。"
                    "由 GM 提出 move_entity（to_room_id）并按其真实房间描述叙述抵达。"
                ),
            )

        key_id = exit_info.get("lock_key_item_id")
        inventory = self._inventory_for(ctx, actor)
        has_key = bool(
            key_id
            and any(
                str(item.get("item_id") or "") == str(key_id)
                or str(item.get("name") or "") == str(key_id)
                for item in inventory
            )
        )
        if has_key:
            return self._actor_plan(
                actor_info,
                ruling_reason="持有对应钥匙，可以开门通行。",
                proposed_ops=[],
                in_game_minutes_elapsed=3,
                gm_guidance=(
                    f"玩家持有钥匙 {key_id}，可解锁并前往 {target_name}（{target}）。"
                    "由 GM 提出 unlock_door(method=key,key_item_id) 与 move_entity。"
                ),
            )

        is_coc = str(ruleset).lower().startswith("coc")
        force = any(word in lowered for word in ("撞", "破门", "踹", "force", "shove", "smash"))
        skill = ("格斗" if is_coc else "Athletics") if force else ("撬锁" if is_coc else "Sleight of Hand")
        skill_value = self._skill_value(ctx, actor, skill)
        dc = None if is_coc else float(exit_info.get("lock_dc") or 13)
        check = _atomic_op(
            "roll_check",
            actor,
            None,
            skill_or_ability=skill,
            skill_value=skill_value,
            kind="skill",
            dc_or_difficulty=dc,
            bonus_penalty_dice=0,
            advantage="normal",
            is_hidden=False,
        )
        if is_coc:
            check["params"].update({"allow_luck": True, "can_push": True})
        return self._actor_plan(
            actor_info,
            ruling_tier="require_check",
            ruling_reason="门已上锁，需要撬锁或破门才能通过。",
            proposed_ops=[check],
            in_game_minutes_elapsed=5,
            gm_guidance=(
                f"{target_name}（{target}）被上锁屏障阻挡（锁钥 {key_id or '未知'}）。"
                "严格按检定结果叙述；成功后可 unlock_door + move_entity，失败不得通过并需 fail-forward。"
            ),
        )

    # -------------------------------------------------------------- purchases
    def _quantity_for(self, text: str, item: dict, name_pos: int) -> int:
        bundle = int(item.get("bundle_quantity") or 1)
        candidates: list[tuple[int, int]] = []
        for match in re.finditer(r"(\d{1,4})\s*(?:支|个|瓶|份|把|捆|发|枚|件)?", text):
            candidates.append((abs(match.start() - name_pos), int(match.group(1))))
        if candidates:
            candidates.sort(key=lambda pair: pair[0])
            return max(1, min(999, candidates[0][1]))
        chinese = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10, "二十": 20}
        for token, value in sorted(chinese.items(), key=lambda pair: len(pair[0]), reverse=True):
            if token in text:
                return value
        return bundle if bundle > 1 else 1

    def _shop_items(self, module: dict, ctx: dict | None = None) -> list[dict]:
        items: list[dict] = []
        seen_sellers: set[str] = set()
        npc_rows: list[dict] = []
        for raw_npc in module.get("npcs") or []:
            npc = _as_dict(raw_npc)
            if npc:
                npc_rows.append(npc)
        if ctx is not None:
            for raw_npc in _ctx_npcs(ctx) or _npc_list_from_ctx(ctx, module):
                npc = _as_dict(raw_npc)
                if npc:
                    npc_rows.append(npc)
        for npc in npc_rows:
            seller_id = str(npc.get("npc_id") or npc.get("actor_id") or "")
            key = seller_id or str(npc.get("name") or "")
            if key in seen_sellers:
                continue
            seen_sellers.add(key)
            for raw_item in npc.get("shop_items") or []:
                item = _as_dict(raw_item)
                if not item:
                    continue
                item.setdefault("seller_id", seller_id)
                item.setdefault("seller_name", npc.get("name", ""))
                items.append(item)
        return items

    def _purchase_plan(
        self,
        ctx: dict,
        text: str,
        actor_info: dict,
        module: dict,
        kind: str,
        ruleset: str,
    ) -> dict | None:
        lowered = text.lower()
        has_intent = any(
            token in lowered
            for token in ("买", "购买", "购入", "buy", "purchase", "shop", "trade")
        ) or (any(coin in lowered for coin in ("金币", "gp", "银币")) and any(
            token in lowered
            for token in (
                "弩矢", "弩箭", "crossbow", "bolt", "potion", "药水",
                "镀银匕首", "炼金术士之火", "火把", "dagger", "alchemists",
            )
        ))
        if not has_intent:
            return None
        catalog: list[dict] = []
        for raw in self._shop_items(module, ctx):
            bundle_quantity = max(1, int(_num(raw.get("quantity"), 1) or 1))
            bundle_price = float(_num(raw.get("price_gold"), 1.0) or 1.0)
            catalog.append(
                {
                    "item_id": str(raw.get("item_id") or _slugify(str(raw.get("name") or "item"), "item")),
                    "name": str(raw.get("name") or raw.get("item_id") or "物品"),
                    "names": (str(raw.get("name") or ""), str(raw.get("item_id") or "")),
                    "unit_price": bundle_price / bundle_quantity,
                    "bundle_quantity": bundle_quantity,
                    "description": str(raw.get("description") or ""),
                    "item_type": str(raw.get("item_type") or "misc"),
                    "effects": _as_dict(raw.get("effects")),
                    "consumable": bool(raw.get("consumable", False)),
                    "seller_id": raw.get("seller_id"),
                }
            )
        for raw in _PURCHASE_ITEMS:
            entry = dict(raw)
            entry["bundle_quantity"] = 20 if raw["item_id"] == "crossbow_bolts" else 1
            entry["seller_id"] = None
            catalog.append(entry)

        matched = None
        matched_pos = -1
        matched_len = 0
        for item in catalog:
            aliases = list(item.get("names", (item.get("name", ""), item.get("item_id", ""))))
            aliases.extend(_PURCHASE_ITEMS_ALIASES.get(str(item.get("item_id") or ""), ()))
            for alias in aliases:
                alias_text = str(alias or "").strip().lower()
                if not alias_text:
                    continue
                position = lowered.find(alias_text)
                if position >= 0 and len(alias_text) > matched_len:
                    matched = item
                    matched_pos = position
                    matched_len = len(alias_text)
        if matched is None:
            return self._actor_plan(
                actor_info,
                ruling_tier="auto_succeed",
                ruling_reason="购买由 GM 与确定性规则结算。",
                proposed_ops=[],
                in_game_minutes_elapsed=1,
                gm_guidance=(
                    "玩家表达了购买意图，但快照目录未匹配到商品。"
                    "由 GM 核对在场卖家与商店目录；无货或金币不足须自然说明，不得授予未付款商品。"
                ),
            )
        quantity = self._quantity_for(text, matched, matched_pos)
        unit_price = float(matched.get("unit_price") or 0.0)
        price = max(0.01, round(unit_price * quantity, 2))
        if str(matched.get("item_id")) == "crossbow_bolts":
            # Canonical DiceFrame regression case: 20 bolts cost exactly 1 GP.
            price = max(0.05, round(quantity * 0.05, 2))
        seller_id = matched.get("seller_id") or self._default_seller(module, kind)
        gold = int(_num(_player(ctx).get("gold"), 0) or 0)
        affordable = gold >= price
        return self._actor_plan(
            actor_info,
            ruling_tier="auto_succeed",
            ruling_reason="购买由 GM Story 与确定性校验原子结算。",
            proposed_ops=[],
            in_game_minutes_elapsed=2,
            gm_guidance=(
                f"商品 {matched.get('name')}（item_id={matched.get('item_id')}），卖家 {seller_id}，"
                f"数量 {quantity}，目录总价 {price:g} 金币；玩家现有 {gold} 金币，"
                + ("金币足够，GM 可提出精确 purchase_item。" if affordable else "金币不足，GM 必须自然说明且不得提出 purchase_item。")
            ),
        )

    @staticmethod
    def _default_seller(module: dict, kind: str) -> str:
        for raw_npc in module.get("npcs") or []:
            npc = _as_dict(raw_npc)
            if npc.get("is_shopkeeper") or npc.get("shop_items"):
                return str(npc.get("npc_id") or "merchant")
        if kind == "dnd_delian":
            return "innkeeper_martha"
        return "aaron" if kind == "dnd_belfry" else "shopkeeper"

    # ------------------------------------------------------------ inventory/skills
    def _inventory_for(self, ctx: dict, actor: str) -> list[dict]:
        state = _state(ctx)
        public = _public_state(ctx)
        if actor == "companion":
            source = (
                _as_dict(state.get("companion"))
                or _as_dict(public.get("companion"))
                or _as_dict(ctx.get("companion"))
            )
        else:
            source = _as_dict(state.get("player")) or _as_dict(public.get("player"))
        items = source.get("inventory") if source else None
        if items is None:
            items = _module(ctx).get("starting_inventory") or []
        if isinstance(items, dict):
            items = list(items.values())
        result: list[dict] = []
        for raw in items or []:
            item = _as_dict(raw)
            if item:
                result.append(item)
        return result

    @staticmethod
    def _find_inventory_item(text: str, inventory: list[dict]) -> dict | None:
        lowered = text.lower()
        matches: list[tuple[int, dict]] = []
        for item in inventory:
            for key in ("name", "item_id", "item_name"):
                alias = str(item.get(key) or "").strip().lower()
                if alias and alias in lowered:
                    matches.append((len(alias), item))
                    break
        if not matches:
            return None
        matches.sort(key=lambda pair: pair[0], reverse=True)
        return matches[0][1]

    def _skill_value(self, ctx: dict, actor: str, skill: str) -> float:
        if actor == "companion":
            character = _as_dict(_state(ctx).get("companion")) or _as_dict(
                _public_state(ctx).get("companion")
            )
        else:
            character = _player(ctx)
        skills = character.get("skills") or {}
        attributes = character.get("attributes") or {}
        value = skills.get(skill) if isinstance(skills, dict) else None
        if value is None and isinstance(skills, dict):
            lowered = str(skill).lower()
            for key, candidate in skills.items():
                if str(key).lower() == lowered:
                    value = candidate
                    break
        if value is None and isinstance(attributes, dict):
            value = attributes.get(skill)
        number = _num(value)
        if number is not None:
            return number
        ruleset = str(ctx.get("ruleset") or _state(ctx).get("ruleset") or "coc7e")
        return 55.0 if ruleset.lower().startswith("coc") else 2.0

    # ------------------------------------------------------------------ combat
    @staticmethod
    def _npc_list(ctx: dict, module: dict) -> list[dict]:
        npcs: list[dict] = []
        seen: set[str] = set()

        def add_npc(raw: Any) -> None:
            npc = _as_dict(raw) if not isinstance(raw, dict) else dict(raw)
            if not npc:
                return
            identifier = str(
                npc.get("npc_id") or npc.get("actor_id") or npc.get("name") or len(npcs)
            )
            if identifier in seen:
                return
            seen.add(identifier)
            npc.setdefault("npc_id", identifier)
            npc.setdefault("actor_id", identifier)
            npcs.append(npc)

        for npc in _ctx_npcs(ctx):
            add_npc(npc)
        raw_state_npcs = _state(ctx).get("npcs")
        if isinstance(raw_state_npcs, dict):
            for key, value in raw_state_npcs.items():
                npc = _as_dict(value)
                npc.setdefault("npc_id", str(key))
                add_npc(npc)
        elif isinstance(raw_state_npcs, list):
            for value in raw_state_npcs:
                add_npc(value)
        for raw in module.get("npcs") or []:
            add_npc(raw)
        return npcs

    def _target_id(self, ctx: dict, module: dict, text: str) -> str:
        npcs = self._npc_list(ctx, module)
        lowered = text.lower()
        matches: list[tuple[int, str]] = []
        for npc in npcs:
            for key in ("name", "npc_id", "actor_id"):
                alias = str(npc.get(key) or "").strip().lower()
                if alias and alias in lowered:
                    matches.append((len(alias), str(npc.get("npc_id") or npc.get("actor_id"))))
                    break
        if matches:
            matches.sort(key=lambda pair: pair[0], reverse=True)
            return matches[0][1]
        boss_words = (
            "boss",
            "首领",
            "祭司",
            "馆长",
            "收藏家",
            "priest",
            "collector",
            "科比特",
            "干尸",
            "corbitt",
            "熊地精",
            "血鬃",
            "bugbear",
            "萨满",
            "尼洛",
            "shaman",
            "骷髅",
            "骸骨",
            "skeleton",
            "鼠群",
            "巨鼠",
            "rat",
            "守墓",
            "灵体",
            "warden",
        )
        if any(word in lowered for word in boss_words):
            matched_words = [word for word in boss_words if word in lowered]
            for npc in npcs:
                blob = f"{npc.get('name', '')} {npc.get('role', '')} {npc.get('npc_id', '')}".lower()
                if any(word in blob for word in matched_words):
                    return str(npc.get("npc_id") or npc.get("actor_id") or "boss")
            living = [npc for npc in npcs if str(npc.get("status", "alive")).lower() in ("alive", "active", "")]
            if living:
                living.sort(key=lambda npc: _num(npc.get("max_hp"), 0) or 0, reverse=True)
                return str(living[0].get("npc_id") or living[0].get("actor_id") or "boss")
            return "boss"
        current = _state(ctx).get("current_room_id") or _public_state(ctx).get("current_room_id")
        living = [npc for npc in npcs if str(npc.get("status", "alive")).lower() in ("alive", "active", "")]
        same_room = [
            npc
            for npc in living
            if not npc.get("room_id") or not current or str(npc.get("room_id")) == str(current)
        ]
        hostile_same_room = [
            npc for npc in same_room if str(npc.get("attitude") or "").lower() == "hostile"
        ]
        if hostile_same_room:
            npc = hostile_same_room[0]
            return str(npc.get("npc_id") or npc.get("actor_id") or "enemy")
        if same_room:
            npc = same_room[0]
            return str(npc.get("npc_id") or npc.get("actor_id") or "enemy")
        if living:
            npc = living[0]
            return str(npc.get("npc_id") or npc.get("actor_id") or "enemy")
        return "enemy"

    @staticmethod
    def _npc_ac(ctx: dict, module: dict, target_id: str, default: float = 13.0) -> float:
        for npc in MockLLMClient._npc_list(ctx, module):
            identifier = str(npc.get("npc_id") or npc.get("actor_id") or "")
            if identifier == str(target_id):
                value = _num(npc.get("ac"))
                if value is not None:
                    return value
        return default

    @staticmethod
    def _detect_spell(lowered: str, ruleset: str) -> tuple[str, int, bool] | None:
        if not str(ruleset).lower().startswith("dnd"):
            return None
        cast_verbs = ("施法", "施放", "释放", "念咒", "施展", "cast", "放出", "使用法术", "祈祷")
        offensive = (
            "火球",
            "fireball",
            "魔法飞弹",
            "magic missile",
            "灼热射线",
            "scorching ray",
            "闪电束",
            "lightning bolt",
            "雷鸣波",
            "thunderwave",
            "圣光",
            "guiding bolt",
            "定身",
            "hold person",
        )
        for keyword, spec in _SPELL_KEYWORDS.items():
            if keyword == "治疗药水":
                continue
            if keyword in lowered and (
                keyword in offensive or any(verb in lowered for verb in cast_verbs)
            ):
                return spec
        return None

    def _combat_plan(
        self,
        ctx: dict,
        text: str,
        actor_info: dict,
        module: dict,
        ruleset: str,
        kind: str,
    ) -> dict | None:
        lowered = text.lower()
        is_coc = str(ruleset).lower().startswith("coc")
        san_intent = any(
            token in lowered
            for token in ("理智检定", "理智", "san check", "sanity", "疯狂检定", "陷入疯狂")
        )
        spell_spec = self._detect_spell(lowered, ruleset)
        attack_intent = any(
            token in lowered
            for token in (
                "攻击",
                "袭击",
                "砍向",
                "挥砍",
                "刺向",
                "射击",
                "开枪",
                "射箭",
                "斩杀",
                "打倒",
                "干掉",
                "揍",
                "挥剑",
                "attack",
                "strike",
                "shoot",
                "stab",
                "slash",
                "kill",
            )
        )
        cast_words = any(
            token in lowered for token in ("施法", "施放法术", "释放法术", "念咒", "cast spell")
        )
        if is_coc and cast_words and not attack_intent:
            return self._actor_plan(
                actor_info,
                ruling_tier="reject_overreach",
                ruling_reason="角色并未掌握可施放的法术。",
                reject_message="你试着凝聚某种力量，但指尖只有潮湿的冷意；这个世界并不回应你的咒语。",
                in_game_minutes_elapsed=0,
                gm_guidance="以世界内方式说明咒语没有生效；不得执行任何法术或状态操作。",
            )
        if not (san_intent or spell_spec or attack_intent):
            return None

        actor = actor_info.get("actor", "player")
        if san_intent:
            skill = "POW" if is_coc else "WIS"
            op = _atomic_op(
                "roll_check",
                actor,
                None,
                skill_or_ability=skill,
                kind="san_check",
                dc_or_difficulty=None,
                bonus_penalty_dice=0,
                advantage="normal",
                is_hidden=False,
            )
            if is_coc:
                op["params"].update({"allow_luck": True, "can_push": False})
            return self._actor_plan(
                actor_info,
                ruling_tier="require_check",
                ruling_reason="直面令人不安的景象，需要进行理智检定。",
                proposed_ops=[op],
                in_game_minutes_elapsed=1,
                gm_guidance="严办理智检定结果：GM 叙述玩家看到/感受到的后果，并按 SAN 损失推进。",
            )

        if spell_spec is not None:
            spell_id, slot_level, is_aoe = spell_spec
            target_id = self._target_id(ctx, module, text)
            check = _atomic_op(
                "roll_check",
                actor,
                target_id,
                skill_or_ability="spell attack",
                ability="INT",
                kind="attack",
                dc_or_difficulty=self._npc_ac(ctx, module, target_id),
                bonus_penalty_dice=0,
                advantage="normal",
                is_hidden=False,
            )
            check["params"]["target_id"] = target_id
            check["params"]["spell_id"] = spell_id
            check["params"]["slot_level"] = slot_level
            return self._actor_plan(
                actor_info,
                ruling_tier="require_check",
                ruling_reason=f"施放 {spell_id} 需要法术攻击检定；成功后才由 GM 提出 cast_srd_spell。",
                proposed_ops=[check],
                in_game_minutes_elapsed=1,
                gm_guidance=(
                    f"玩家尝试施放 {spell_id}（法术位 {slot_level}）。只有检定成功时，"
                    "GM 才可提出 cast_srd_spell(caster_id, spell_id, slot_level, target_ids)；"
                    "失败须真实失败并 fail-forward。"
                ),
            )

        target_id = self._target_id(ctx, module, text)
        ranged = any(
            token in lowered
            for token in ("射", "枪", "弓", "弩", "shoot", "bow", "crossbow", "arrow", "bolt")
        )
        if is_coc:
            skill = "射击" if ranged else "格斗"
            dc = None
        else:
            skill = "DEX" if ranged else "STR"
            dc = self._npc_ac(ctx, module, target_id)
        op = _atomic_op(
            "roll_check",
            actor,
            target_id,
            skill_or_ability=skill,
            skill_value=self._skill_value(ctx, actor, skill),
            kind="attack",
            dc_or_difficulty=dc,
            bonus_penalty_dice=0,
            advantage="normal",
            is_hidden=False,
        )
        op["params"]["target_id"] = target_id
        if is_coc:
            op["params"].update({"allow_luck": True, "can_push": True})
        return self._actor_plan(
            actor_info,
            ruling_tier="require_check",
            ruling_reason=f"向 {target_id} 发起攻击，命中与伤害由规则引擎结算。",
            proposed_ops=[op],
            in_game_minutes_elapsed=1,
            gm_guidance="严格按攻击检定结果叙述命中/未命中；GM 只提出与结果相符的合法状态操作。",
        )

    # ---------------------------------------------------------------- item use
    def _item_use_plan(
        self, ctx: dict, text: str, actor_info: dict, ruleset: str
    ) -> dict | None:
        lowered = text.lower()
        has_intent = any(
            token in lowered
            for token in (
                "使用",
                "喝下",
                "服下",
                "服用",
                "吃掉",
                "点燃",
                "装备",
                "use ",
                "drink",
                "equip",
                "consume",
            )
        )
        if not has_intent:
            return None
        actor = actor_info.get("actor", "player")
        inventory = self._inventory_for(ctx, actor)
        item = self._find_inventory_item(text, inventory)
        if item is None:
            default = None
            for candidate in _PURCHASE_ITEMS:
                if any(alias in lowered for alias in candidate["names"]):
                    default = candidate
                    break
            if default is None:
                return None
            # Possession is enforced by the verifier/executor; keep the
            # deterministic op so API/eval tests exercise that path.
            item = {
                "item_id": default["item_id"],
                "name": default["name"],
                "effects": default["effects"],
                "consumable": default["consumable"],
                "quantity": 1,
            }

        item_id = str(item.get("item_id") or item.get("name") or "item")
        target = actor
        if any(name.lower() in lowered for name in _COMPANION_ALIASES) and any(
            word in lowered for word in ("给", "对", "救治", "包扎", "治疗", "急救")
        ):
            target = "companion"
        elif "自己" in lowered or "我" in lowered:
            target = actor
        return self._actor_plan(
            actor_info,
            ruling_reason="物品使用由 GM 与确定性规则引擎校验持有并原子结算。",
            proposed_ops=[],
            in_game_minutes_elapsed=2,
            gm_guidance=(
                f"玩家尝试使用 {item.get('name') or item_id}（item_id={item_id}，目标 {target}）。"
                "由 GM 核对背包持有后提出 use_item；若未持有则不得凭空生效。"
            ),
        )

    # ------------------------------------------------------------------- checks
    def _choose_skill(self, lowered: str, ruleset: str) -> str:
        is_coc = str(ruleset).lower().startswith("coc")
        if any(word in lowered for word in ("潜行", "跟踪", "躲藏", "藏身", " stealth", "sneak", "hide")):
            return "潜行" if is_coc else "Stealth"
        if any(word in lowered for word in ("撬锁", "开锁", "锁孔", "撬开", "尝试撬", "lockpick", "pick the lock")):
            return "撬锁" if is_coc else "Sleight of Hand"
        if any(word in lowered for word in ("攀爬", "爬", "跳跃", "跳过", "翻过", "climb", "jump")):
            return "攀爬" if is_coc else "Athletics"
        if any(word in lowered for word in ("顶住", "顶在前", "掩护", "格挡", "撞门", "撞开", "破门", "硬闯", "砍断", "砸断", "砸开", "破坏", "force", "shove", "smash")):
            return "格斗" if is_coc else "Athletics"
        if any(word in lowered for word in ("急救", "包扎", "治疗", "first aid", "heal")):
            return "急救" if is_coc else "Medicine"
        if any(word in lowered for word in ("图书馆", "档案", "借阅", "旧书", "书脊", "翻阅", "查阅", "library", "archive", "record")):
            return "图书馆使用" if is_coc else "Investigation"
        if any(word in lowered for word in ("心理", "说谎", "撒谎", "动机", "套话", "察言观色", "情绪", "insight", "motive", "lie")):
            return "心理学" if is_coc else "Insight"
        if any(word in lowered for word in ("威吓", "恐吓", "威胁", "吓唬", "intimidate", "intimidation")):
            return "恐吓" if is_coc else "Intimidation"
        if any(word in lowered for word in ("说服", "劝说", "交涉", "谈判", "嘴炮", "求情", "persuade", "convince", "negotiate")):
            return "话术" if is_coc else "Persuasion"
        if any(word in lowered for word in ("聆听", "倾听", "动静", "听", "listen", "eavesdrop")):
            return "聆听" if is_coc else "Perception"
        return "侦查" if is_coc else "Investigation"

    def _check_plan(
        self,
        ctx: dict,
        text: str,
        actor_info: dict,
        ruleset: str,
        current_room: str,
    ) -> dict | None:
        lowered = text.lower()
        action_tokens = (
            "调查",
            "侦查",
            "检查",
            "查看",
            "观察",
            "搜索",
            "搜查",
            "寻找",
            "查找",
            "探查",
            "翻查",
            "翻找",
            "研究",
            "翻阅",
            "查阅",
            "阅读",
            "聆听",
            "倾听",
            "留意",
            "察觉",
            "闻",
            "触摸",
            "检验",
            "分析",
            "追踪",
            "撬锁",
            "开锁",
            "撬开",
            "强行开门",
            "破门",
            "撞门",
            "撞开",
            "砍断",
            "砸断",
            "砸开",
            "破坏",
            "治疗",
            "顶住",
            "顶在前",
            "掩护",
            "格挡",
            "潜行",
            "跟踪",
            "躲藏",
            "藏身",
            "急救",
            "包扎",
            "说服",
            "劝说",
            "交涉",
            "谈判",
            "套话",
            "询问",
            "打听",
            "审问",
            "威吓",
            "欺骗",
            "说谎",
            "攀爬",
            "跳跃",
            "翻过",
            "跳过",
            "investigate",
            "search",
            "examine",
            "inspect",
            "look for",
            "study",
            "listen",
            "perceive",
            "notice",
            "insight",
            "persuade",
            "intimidate",
            "lockpick",
            "pick the lock",
            "stealth",
            "sneak",
            "hide",
            "climb",
            "jump",
            "first aid",
            "heal",
            "track",
        )
        if not any(token in lowered for token in action_tokens):
            return None
        hidden = any(
            token in lowered
            for token in (
                "暗中",
                "偷偷",
                "悄悄",
                "隐秘",
                "隐蔽",
                "不被发现",
                "secretly",
                "stealthily",
                "sneak",
                "quietly",
            )
        )
        actor = actor_info.get("actor", "player")
        skill = self._choose_skill(lowered, ruleset)
        is_coc = str(ruleset).lower().startswith("coc")
        dc = None if is_coc else 13.0
        op = _atomic_op(
            "roll_check",
            actor,
            None,
            skill_or_ability=skill,
            skill_value=self._skill_value(ctx, actor, skill),
            kind="skill",
            dc_or_difficulty=dc,
            bonus_penalty_dice=0,
            advantage="normal",
            is_hidden=hidden,
            room_id=current_room,
        )
        if is_coc and not hidden:
            op["params"].update({"allow_luck": True, "can_push": True})
        return self._actor_plan(
            actor_info,
            ruling_tier="hidden_check" if hidden else "require_check",
            ruling_reason=(
                "玩家试图在不被察觉的情况下行动。"
                if hidden
                else f"需要一次 {skill} 检定来判定结果。"
            ),
            proposed_ops=[op],
            in_game_minutes_elapsed=5,
            gm_guidance=(
                "由确定性规则执行上述检定；GM 必须严格按掷骰结果叙述成败，"
                "不得在失败时叙述成功或提出与结果不符的操作。"
            ),
        )

    # ---------------------------------------------------------------- repair pass
    def _apply_repair(self, plan: dict, ctx: dict) -> dict:
        errors = _normalize_errors(ctx.get("repair_errors"))
        if not errors:
            return plan
        ops = [op for op in plan.get("proposed_ops") or [] if isinstance(op, dict)]
        keep = [True] * len(ops)
        changed = False
        ruleset = str(ctx.get("ruleset") or _state(ctx).get("ruleset") or "coc7e")
        fallback_skill = "侦查" if ruleset.lower().startswith("coc") else "Investigation"
        for error in errors:
            message = f"{error.get('code', '')} {error.get('message', '')}".lower()
            raw_index = error.get("op_index")
            try:
                index = int(raw_index) if raw_index is not None else None
            except (TypeError, ValueError):
                index = None
            if index is not None and 0 <= index < len(ops):
                if ("skill" in message or "ability" in message) and ops[index].get("op") == "roll_check":
                    params = ops[index].setdefault("params", {})
                    params["skill_or_ability"] = fallback_skill
                    params["kind"] = "skill"
                    changed = True
                else:
                    keep[index] = False
                    changed = True
                continue
            if "skill" in message or "ability" in message:
                for op in ops:
                    if op.get("op") == "roll_check":
                        params = op.setdefault("params", {})
                        params["skill_or_ability"] = fallback_skill
                        params["kind"] = "skill"
                        changed = True
            elif any(token in message for token in ("move", "connect", "room", "door")):
                for position, op in enumerate(ops):
                    if op.get("op") in ("move_entity", "unlock_door"):
                        keep[position] = False
                        changed = True
            elif any(token in message for token in ("item", "gold", "slot", "spell")):
                for position, op in enumerate(ops):
                    if op.get("op") in ("use_item", "transfer_item", "purchase_item", "cast_srd_spell"):
                        keep[position] = False
                        changed = True
            else:
                changed = True
                for position in range(len(ops)):
                    keep[position] = False
        if changed:
            repaired = [op for position, op in enumerate(ops) if keep[position]]
            plan["proposed_ops"] = repaired
            reason = plan.get("ruling_reason") or ""
            plan["ruling_reason"] = f"{reason}（已按校验反馈修复）".strip()
            has_check = any(
                op.get("op") in ("roll_check", "cast_srd_spell") for op in repaired
            )
            if plan.get("ruling_tier") in ("require_check", "hidden_check") and not has_check:
                plan["ruling_tier"] = "auto_succeed"
                plan["ruling_reason"] = "已依据校验反馈调整为描述性处理。"
        return plan

    # --------------------------------------------------------------- narrator
    def _narrate(self, ctx: dict, user_prompt: str) -> str:
        public = _public_state(ctx)
        module = _module(ctx)
        ruleset = str(
            ctx.get("ruleset") or module.get("ruleset") or public.get("ruleset") or "coc7e"
        )
        is_coc = ruleset.lower().startswith("coc")
        rooms, module, kind = _rooms_for(ctx)
        current_room = _current_room_id(ctx, rooms)
        room = rooms.get(current_room) or {}
        default_room_label = (
            "科比特旧宅"
            if kind == "coc_corbitt"
            else ("迪利安古墓" if kind == "dnd_delian" else ("雾钟图书馆" if is_coc else "灰烬钟塔"))
        )
        room_name = str(room.get("name") or default_room_label)
        room_description = str(room.get("description") or "")
        current_obj = public.get("current_room")
        if isinstance(current_obj, dict):
            room_name = str(current_obj.get("name") or room_name)
            room_description = str(current_obj.get("description") or room_description)
        detail = _truncate(room_description, 46)

        ruling_tier = str(ctx.get("ruling_tier") or ctx.get("tier") or "").lower()
        rejected = ruling_tier == "reject_overreach" or bool(ctx.get("rejected"))
        raw_outcomes = ctx.get("outcomes") or ctx.get("op_results") or []
        if isinstance(raw_outcomes, dict):
            raw_outcomes = raw_outcomes.get("results") or list(raw_outcomes.values())
        if not isinstance(raw_outcomes, list):
            raw_outcomes = []
        outcomes: list[dict] = []
        for raw in raw_outcomes:
            outcome = _as_dict(raw)
            if not outcome and isinstance(raw, str):
                outcome = {"description": raw}
            if outcome:
                outcomes.append(outcome)
                marker = " ".join(
                    str(outcome.get(key) or "")
                    for key in ("op", "ruling_tier", "code", "description")
                ).lower()
                if (
                    "reject_overreach" in marker
                    or "verifier_reject" in marker
                    or outcome.get("rejected")
                ):
                    rejected = True

        roll: dict | None = None
        for outcome in outcomes:
            candidate = _as_dict(outcome.get("roll"))
            if candidate:
                roll = candidate
                break
        if roll is None:
            raw_dice = ctx.get("dice_rolls")
            if isinstance(raw_dice, list) and raw_dice:
                roll = _as_dict(raw_dice[0])
            elif isinstance(raw_dice, dict):
                roll = _as_dict(raw_dice)

        player_input = self._input_text(ctx, user_prompt)
        if ctx.get("verifier_notice"):
            rejected = True
        if any(pattern in player_input.lower() for pattern in _OVERREACH_PATTERNS):
            rejected = True
        action = "试图扭转眼前的规则" if rejected else _truncate(player_input, 26)
        action = action.strip("。.!！？? “”\"'")
        action = re.sub(r"^(?:我|我们|你|您|咱)\s*", "", action).strip()
        action = re.sub(r"^(?:i|we)\s+", "", action, flags=re.IGNORECASE).strip()
        action = action or "在原地停了一瞬"
        turn = public.get("turn_number") or _state(ctx).get("turn_number") or 0
        seed = f"{room_name}|{action}|{turn}|{ruleset}|{kind}"

        if kind == "coc_corbitt":
            atmospheres = (
                f"{detail or f'{room_name}里弥漫着湿墙纸与陈年木料的气味。'}你{action}，楼板缝隙传来极轻的吱呀声。",
                f"波士顿的秋雨敲着窗棂，{room_name}的阴影微微晃动。你{action}，空气里渗出一股挥之不去的寒意。",
                f"墙体深处仿佛掠过一声低缓脉动，{room_name}陷入令人窒息的静寂。你{action}，指尖触到一片潮冷。",
            )
        elif kind == "dnd_delian":
            atmospheres = (
                f"{detail or f'{room_name}的石壁映着血月般暗红的微光。'}你{action}，林间与石阶深处传来断续的鼓点。",
                f"苔藓与火油的味道在{room_name}里散开，火把光影在古碑上跳动。你{action}，脚下的青石微微一颤。",
                f"冷风穿过古老石拱，{room_name}的阴影拉得细长。你{action}，远处隐约响起金属摩擦的轻响。",
            )
        elif is_coc:
            atmospheres = (
                f"{detail or f'{room_name}里只剩旧纸与潮湿的木头气味。'}你{action}，细微的余响在书架间迟迟不散。",
                f"灯光在{room_name}的墙面上摇晃，雨声像隔着一层厚布。你{action}，指尖触到一片薄凉。",
                f"远处传来低哑的钟响，{room_name}重新沉入死寂。你{action}，脚下的旧木板轻轻呻吟。",
            )
        else:
            atmospheres = (
                f"{detail or f'{room_name}的铜壁映着暗红的火光。'}你{action}，远处齿轮咬合的声音沉沉传来。",
                f"灰烬在风里打着旋，{room_name}弥漫着焦土与铁锈的气味。你{action}，头顶的锁链轻响了一声。",
                f"余烬噼啪炸开，{room_name}的影子被拉得很长。你{action}，石板下的震动一点点逼近。",
            )
        first = _pick(seed + "atmo", list(atmospheres))

        outcome_description = ""
        for outcome in outcomes:
            description = _truncate(outcome.get("description") or "", 54)
            if description and _looks_like_prose(description):
                outcome_description = description
                break

        if rejected:
            second = _pick(
                seed + "reject",
                [
                    "那股冲动撞上冷硬的现实：你手里没有那样的力量，四周也没有任何东西回应你的妄念。",
                    "事情没有按你想象的方式发生——世界仍按自己的规则运转，只留下一阵尴尬的安静。",
                ],
            )
        elif roll is not None:
            tier = str(roll.get("tier") or "").lower()
            success = bool(roll.get("success"))
            critical = bool(roll.get("critical")) or "critical" in tier or "大成功" in tier
            fumble = bool(roll.get("fumble")) or "fumble" in tier or "大失败" in tier
            if fumble:
                second = _pick(
                    seed + "fumble",
                    [
                        "一个细微的失误放大了所有声响，某种不该被惊动的东西注意到了这里。",
                        "手边的物件滑落，清脆的撞击声在黑暗里传出很远。",
                    ],
                )
            elif critical:
                second = _pick(
                    seed + "critical",
                    [
                        "某个细微之处忽然严丝合缝地对上了，像有人把答案轻轻推到你手边。",
                        "你抓住了一闪而过的破绽，眼前的迷雾裂开一道清晰的口子。",
                    ],
                )
            elif success:
                second = _pick(
                    seed + "success",
                    [
                        "这一次，你的判断没有落空；隐藏的细节在微光里显出了轮廓。",
                        "你的动作稳而准，某种被刻意掩埋的痕迹终于露了出来。",
                    ],
                )
            else:
                second = _pick(
                    seed + "failure",
                    [
                        "线索像水底的影子一样滑开，你只抓到一把潮湿的灰尘。",
                        "你反复确认了几遍，得到的仍是一片令人不安的空白。",
                    ],
                )
        else:
            second = _pick(
                seed + "ambient",
                [
                    "光线在墙面上缓慢移动，某处不起眼的接缝似乎比周围更暗一些。",
                    "空气忽然安静下来，连雨声都像被什么隔在了很远处。",
                ],
            )
        if outcome_description and not rejected:
            second = outcome_description

        third = ""
        fail_forward = ctx.get("fail_forward")
        if fail_forward:
            forward_obj = _as_dict(fail_forward)
            reason = (
                str(forward_obj.get("reason") or "")
                if forward_obj
                else ""
            )
            if reason == "stall_breaker":
                third = _pick(
                    seed + "failforward-stall",
                    [
                        "一阵纸页翻动的轻响从暗处传来，某条被忽略的线索自己露出了半截。与此同时，远处多了一串脚步声。",
                        "你没能立刻抓住答案，却听见墙后传来不该出现的动静；时间又少了一截。",
                    ],
                )
            elif reason == "critical_progression_failure":
                third = _pick(
                    seed + "failforward-cost",
                    [
                        "你付出了代价：一点多余的响动在寂静里扩散开来，但混乱中也露出一道新的缝隙。",
                        "错误已经铸成，压力随之逼近；不过，某样原本被遮住的东西也因此显出了轮廓。",
                    ],
                )
            else:
                third = _pick(
                    seed + "failforward",
                    [
                        "某种代价悄然落下，空气里多了几分紧迫；新的痕迹却在此时浮了出来。",
                        "你没有立刻得手，但局面并未封死——暗处出现了另一条值得追查的线索。",
                    ],
                )
        if not third:
            if kind == "coc_corbitt":
                closers = [
                    "窗外雨声更密了，老宅深处那股被窥视的寒意正一点点逼近。",
                    "某个暗处像是轻轻动了一下，随后整栋谢夫街旧宅重新归于死寂。",
                ]
            elif kind == "dnd_delian":
                closers = [
                    "古墓深处传来一声低沉的号角与鼓响，血月正在夜空中缓慢攀升。",
                    "火把的火星啪地炸开，你意识到前方的石门后随时可能迎来激战。",
                ]
            elif is_coc:
                closers = [
                    "钟摆声一下一下压进耳膜，墙后的黑暗似乎比刚才更近了些。",
                    "某种看不见的东西挪动了一下，随后一切又归于寂静。",
                ]
            else:
                closers = [
                    "铜钟深处传来一声低鸣，脚下的石板微微发烫。",
                    "齿轮在头顶缓缓转向，细小的灰烬从梁上簌簌落下。",
                ]
            third = _pick(seed + "close", closers)

        paragraphs = [first, second, third]
        if _hash_int(seed + "paragraphs") % 2 == 0:
            paragraphs.append(
                _pick(
                    seed + "fourth",
                    [
                        "远处的水声滴答落下，你意识到这里的时间并不像表面那样安静。",
                        "火光在墙角折了一下，像是有什么刚刚从视线边缘退开。",
                    ],
                )
            )
        text = "\n\n".join(paragraph for paragraph in paragraphs if paragraph)
        padding = (
            "周围的阴影没有给出回答，只有远处的声响在慢慢靠近。",
            "你让呼吸慢下来，把每一丝不自然的动静都记在心里。",
            "空气里的凉意贴着皮肤，某个细节仍在你脑中反复浮现。",
        )
        for extra in padding:
            if len(text) >= 120:
                break
            paragraphs[-1] = paragraphs[-1] + extra
            text = "\n\n".join(paragraph for paragraph in paragraphs if paragraph)
        if len(text) > 240 and len(paragraphs) > 3:
            paragraphs.pop()
            text = "\n\n".join(paragraph for paragraph in paragraphs if paragraph)
        if len(text) > 240:
            overflow = len(text) - 240
            paragraphs[-1] = paragraphs[-1][: max(16, len(paragraphs[-1]) - overflow - 1)]
            text = "\n\n".join(paragraph for paragraph in paragraphs if paragraph)
        if len(text) > 240:
            text = text[:240].rstrip()
        return _strip_protocol_json(text)

    # -------------------------------------------------------------- companion
    def _companion_response(self, ctx: dict, user_prompt: str) -> dict:
        module = _module(ctx)
        ruleset = str(ctx.get("ruleset") or module.get("ruleset") or _state(ctx).get("ruleset") or "coc7e")
        kind = _module_kind(module, ruleset)
        companion = (
            _as_dict(ctx.get("companion"))
            or _as_dict(_state(ctx).get("companion"))
            or _as_dict(_public_state(ctx).get("companion"))
            or _as_dict(module.get("companion_template"))
        )
        name = str(companion.get("name") or _default_companion_name(kind))
        is_eileen = "艾琳" in name or kind == "coc_corbitt"
        is_gregor = "格雷戈" in name or kind == "dnd_delian"
        is_lin = (not is_eileen and not is_gregor) and (
            "林澈" in name or (kind == "coc_library" and "巴尔林" not in name)
        )
        private_ho = str(
            ctx.get("private_ho")
            or companion.get("private_ho")
            or _as_dict(module.get("companion_template")).get("private_ho")
            or ""
        )
        raw_witnessed = ctx.get("witnessed_events") or []
        witness_text = ""
        if isinstance(raw_witnessed, list) and raw_witnessed:
            latest = _as_dict(raw_witnessed[-1])
            witness_text = _truncate(
                _flatten_text(
                    latest.get("payload_json")
                    or latest.get("payload")
                    or latest.get("text")
                    or latest
                ),
                60,
            )
        elif isinstance(raw_witnessed, str):
            witness_text = _truncate(raw_witnessed, 60)
        player_input = self._input_text(ctx, user_prompt)
        delegated = bool(ctx.get("delegated") or self._delegated(player_input))
        seed = f"{name}|{player_input}|{bool(delegated)}"

        if is_eileen:
            if delegated:
                public = _pick(
                    seed + "pub",
                    [
                        "交给我来处理。你帮我盯紧四周动静，我先拍一张现场留证。",
                        "我来查。记者的本能告诉我，诺特绝没对我们说实话。",
                    ],
                )
            else:
                public = _pick(
                    seed + "pub",
                    [
                        "这栋老宅的记录漏洞百出……我先记在采访本上，你注意脚下。",
                        "别被吓住了，我已经把相机对准了。我们把每一条线索核实清楚。",
                    ],
                )
            if witness_text and not delegated:
                public = public + f"刚才那一幕我记下来了——{_truncate(witness_text, 28)}。"
            if private_ho:
                private = (
                    "风衣内袋里的那只小铜瓶还凉着。在确认身旁这位同伴值得完全信任之前，"
                    "我绝不能提前亮出底牌——我得先查清诺特究竟隐瞒了什么。"
                )
            else:
                private = "每一份旧报都在指向同一个名字，这次我绝不会空手离开。"
        elif is_gregor:
            if delegated:
                public = _pick(
                    seed + "pub",
                    [
                        "交给我。我来开路和架弓掩护，你留意两侧暗影与陷阱。",
                        "放心，追踪和清障是游侠的本行。我先探清前方动静。",
                    ],
                )
            else:
                public = _pick(
                    seed + "pub",
                    [
                        "血月快升顶了，哥布林的痕迹还很新鲜——我们得加快脚步救出贝丝。",
                        "弓弦已经上好了。进了古墓先看地面石板，别踩进旧机关。",
                    ],
                )
            if witness_text and not delegated:
                public = public + f"刚才的动静我也看清了——{_truncate(witness_text, 28)}。"
            if private_ho:
                private = (
                    "胸前暗袋里的冰冷金属沉甸甸地压着胸口。救下贝丝是分内之事，"
                    "但若真能找到祭坛后的密室，也许今晚终于能替先祖洗清那段旧耻。"
                )
            else:
                private = "古墓石壁上的新月纹章让我无法移开视线，但我必须先保住同伴的命。"
        elif is_lin:
            if delegated:
                public = _pick(
                    seed + "pub",
                    [
                        "我来试试。别离门太远，这里的响动有些不对劲。",
                        "交给我。你替我盯着走廊，我很快回来。",
                    ],
                )
            else:
                public = _pick(
                    seed + "pub",
                    [
                        "……你也听到了？这地方的潮气，像是从很深的地方渗上来的。",
                        "我没事。只是这些旧纸的味道，让我想起一些不愿意想起的事。",
                    ],
                )
            if witness_text and not delegated:
                public = public + f"刚才那一幕我看见了——{_truncate(witness_text, 28)}。"
            if private_ho:
                private = (
                    "我没有把怀里的半枚旧铜钥匙拿出来。至少现在还不能。"
                    "如果站在我身边的这个人真是黑袍会的人，我得先看清他的眼睛。"
                )
            else:
                private = "他还在试探我。我也还没想好，要把多少真相交到他手里。"
        else:
            if delegated:
                public = _pick(
                    seed + "pub",
                    [
                        "交给我。你在我身后，别让那些灰烬靠近。",
                        "以父神之名，我顶在前面。你留意两侧。",
                    ],
                )
            else:
                public = _pick(
                    seed + "pub",
                    [
                        "以父神之名，这地方让我不舒服。你最好跟紧我。",
                        "我的盾还在，手也还稳。继续走吧。",
                    ],
                )
            if witness_text and not delegated:
                public = public + f"刚才那一下，我也看见了——{_truncate(witness_text, 28)}。"
            if private_ho:
                private = (
                    "那枚氏族圣徽的气息就在附近。若它真被藏在钟塔里，"
                    "我绝不能再一次空手离开。"
                )
            else:
                private = "誓言还压在肩上。若真到了必须选择的时候，我知道自己会站在哪一边。"
        return {
            "public_speech": _truncate(_strip_protocol_json(public), 120),
            "private_monologue": _truncate(_strip_protocol_json(private), 180),
        }

    # --------------------------------------------------------------- compiler
    def _compile_module(self, ctx: dict, user_prompt: str) -> dict:
        raw = str(ctx.get("raw_text") or ctx.get("text") or "")
        if not raw and user_prompt and ("\n" in user_prompt or len(user_prompt) > 200):
            # Tolerate callers that pass the document as the user prompt.
            raw = user_prompt
        ruleset = str(ctx.get("ruleset") or "coc7e").lower()
        if ruleset not in ("coc7e", "dnd5e"):
            ruleset = "coc7e"
        lines = [
            line.rstrip()
            for line in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        ]
        title = self._compiler_title(lines, str(ctx.get("title") or ""), raw)
        rooms = self._compiler_rooms(lines, title, ruleset)
        clues = self._compiler_clues(raw, lines, rooms)
        npcs = self._compiler_npcs(lines, rooms, ruleset, clues)
        companion = self._compiler_companion(ruleset)
        core_ids = [clue["clue_id"] for clue in clues if clue.get("is_core")]
        endings = self._compiler_endings(core_ids)
        recommended = (
            ["侦查", "图书馆使用", "聆听", "心理学"]
            if ruleset == "coc7e"
            else ["Investigation", "Perception", "Persuasion", "Arcana"]
        )
        module_id = str(
            ctx.get("module_id")
            or ctx.get("id")
            or _short_id(f"{title}|{raw[:120]}", "blind_")
        )[:64]
        gm_truth = _truncate(
            raw,
            900,
        ) or "导入文本为空，核心真相由守秘人根据现场线索临场裁定。"
        return {
            "id": module_id,
            "title": title,
            "ruleset": ruleset,
            "teaser": f"一段关于「{_truncate(title, 24)}」的传闻被重新翻开；所有答案都藏在场景与线索里。",
            "gm_truth": gm_truth,
            "recommended_skills": recommended,
            "estimated_turns": 10,
            "start_room": rooms[0]["room_id"],
            "opening_narration": (
                f"{rooms[0]['name']}的阴影比想象中更深。"
                "空气里有什么东西轻轻动了一下，像是在等你先迈出一步。"
            ),
            "tone": "诡秘压抑",
            "rooms": rooms,
            "clues": clues,
            "npcs": npcs,
            "companion_template": companion,
            "clocks": [
                {
                    "clock_id": "crisis_clock",
                    "title": "危机倒计时",
                    "max_ticks": 6,
                    "start_ticks": 0,
                    "description": "局势会随着拖延与失误不断恶化。",
                    "on_full": "bad_end",
                }
            ],
            "endings": endings,
            "fallback_storylets": [
                {
                    "storylet_id": "fallback_lead",
                    "text": "某个被忽略的细节忽然发出轻响，把新的线索推到你们面前。",
                },
                {
                    "storylet_id": "fallback_pressure",
                    "text": "远处的动静逼近了，时间开始变得昂贵。",
                },
            ],
            "core_clue_ids": core_ids,
            "starting_inventory": [],
            "start_minute": 1380,
        }

    @staticmethod
    def _clean_heading(value: str) -> str:
        text = re.sub(r"^\s*#{1,6}\s*", "", str(value or ""))
        text = re.sub(r"^[0-9一二三四五六七八九十]+[、.．)）]\s*", "", text)
        text = text.strip(" \t*_`#:：.-—")
        return _truncate(text, 90)

    @staticmethod
    def _compiler_reserved(name: str) -> bool:
        return bool(
            re.search(
                r"(线索|clue|npc|人物|角色|结局|ending|真相|背景|规则|概述|简介|"
                r"前言|附录|流程|时钟|clock|房间列表|导入|复盘|玩法|说明|目录|索引)",
                name,
                re.IGNORECASE,
            )
        )

    def _compiler_title(self, lines: list[str], provided: str, raw: str) -> str:
        title = _truncate(provided, 80) if provided.strip() else ""
        if title:
            return title
        for line in lines:
            match = re.match(r"^\s*#\s+(.+?)\s*#*\s*$", line)
            if match:
                candidate = self._clean_heading(match.group(1))
                if candidate and not self._compiler_reserved(candidate):
                    return _truncate(candidate, 80)
        for line in lines:
            match = re.match(
                r"^\s*(?:标题|模组名|模组名称|Title|Module)\s*[:：]\s*(.+)$",
                line,
                re.IGNORECASE,
            )
            if match:
                candidate = self._clean_heading(match.group(1))
                if candidate:
                    return _truncate(candidate, 80)
        for line in lines:
            candidate = line.strip("#* -\t")
            if (
                candidate
                and len(candidate) <= 60
                and not self._compiler_reserved(candidate)
                and not candidate.endswith(("。", "！", "？", ".", "!", "?"))
            ):
                return _truncate(candidate, 80)
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:6]
        return f"盲跑模组·{digest}"

    def _unique_room_id(self, name: str, index: int, used: set[str]) -> str:
        base = _slugify(name, f"room_{index + 1}")
        candidate = base
        counter = 2
        while candidate in used:
            candidate = f"{base}_{counter}"
            counter += 1
        used.add(candidate)
        return candidate

    def _compiler_rooms(self, lines: list[str], title: str, ruleset: str) -> list[dict]:
        heading_re = re.compile(r"^\s*#{1,4}\s+(.+?)\s*#*\s*$")
        labeled_re = re.compile(
            r"^\s*(?:房间|场景|地点|区域|Room|Scene|Location|Area)\s*[:：]\s*(.+)$",
            re.IGNORECASE,
        )
        candidates: list[tuple[str, int]] = []
        for index, line in enumerate(lines):
            heading = heading_re.match(line)
            if heading:
                name = self._clean_heading(heading.group(1))
                if (
                    name
                    and name.lower() != title.lower()
                    and not self._compiler_reserved(name)
                    and len(name) >= 2
                ):
                    candidates.append((name, index))
                continue
            labeled = labeled_re.match(line)
            if labeled:
                name = self._clean_heading(labeled.group(1))
                if name:
                    candidates.append((name, index))
        if len(candidates) < 2:
            bullet_candidates: list[tuple[str, int]] = []
            in_section = False
            for index, line in enumerate(lines):
                if re.match(
                    r"^\s*#{1,4}\s*(?:房间|场景|地点|Rooms?|Scenes?|Locations?)\s*$",
                    line,
                    re.IGNORECASE,
                ):
                    in_section = True
                    continue
                if in_section and re.match(r"^\s*#{1,4}\s+", line):
                    in_section = False
                if not in_section:
                    continue
                bullet = re.match(r"^\s*(?:[-*+]|\d+[.)、])\s+(.+)$", line)
                if bullet:
                    name = self._clean_heading(bullet.group(1))
                    if name:
                        bullet_candidates.append((name, index))
            if bullet_candidates:
                candidates = bullet_candidates

        unique: list[tuple[str, int]] = []
        seen_names: set[str] = set()
        for name, index in candidates:
            key = name.lower()
            if key in seen_names:
                continue
            seen_names.add(key)
            unique.append((name, index))
        used_ids: set[str] = set()
        rooms: list[dict] = []
        for index, (name, start) in enumerate(unique[:8]):
            next_start = unique[index + 1][1] if index + 1 < len(unique) else len(lines)
            description_parts: list[str] = []
            for cursor in range(start + 1, next_start):
                raw_line = lines[cursor]
                stripped = raw_line.strip()
                if not stripped or stripped.startswith("```"):
                    continue
                if re.match(r"^\s*#{1,4}\s+", raw_line):
                    break
                cleaned = stripped.lstrip("-*+ ").strip()
                if cleaned:
                    description_parts.append(cleaned)
                if sum(len(part) for part in description_parts) >= 360:
                    break
            description = _truncate(" ".join(description_parts), 360)
            room_id = self._unique_room_id(name, index, used_ids)
            rooms.append(
                {
                    "room_id": room_id,
                    "name": name,
                    "description": description or f"{name}里光线昏暗，空气沉闷。",
                    "gm_notes": "",
                    "exits": [],
                    "objects": [],
                }
            )

        if len(rooms) < 3:
            fallback_names = (
                ["入口", "侧厅", "深处"]
                if ruleset == "coc7e"
                else ["前厅", "回廊", "内殿"]
            )
            while len(rooms) < 3:
                name = fallback_names[len(rooms) % len(fallback_names)]
                while name in seen_names:
                    name = name + "·深处"
                seen_names.add(name)
                room_id = self._unique_room_id(name, len(rooms), used_ids)
                rooms.append(
                    {
                        "room_id": room_id,
                        "name": name,
                        "description": f"{name}里积着薄尘，远处有微弱的风声。",
                        "gm_notes": "",
                        "exits": [],
                        "objects": [],
                    }
                )

        for index, room in enumerate(rooms):
            if index > 0:
                previous = rooms[index - 1]
                room["exits"].append(
                    {
                        "to_room_id": previous["room_id"],
                        "name": f"返回{previous['name']}",
                        "locked": False,
                        "lock_key_item_id": None,
                        "lock_dc": None,
                        "description": "",
                    }
                )
            if index + 1 < len(rooms):
                following = rooms[index + 1]
                room["exits"].append(
                    {
                        "to_room_id": following["room_id"],
                        "name": f"通往{following['name']}",
                        "locked": False,
                        "lock_key_item_id": None,
                        "lock_dc": None,
                        "description": "",
                    }
                )
        return rooms

    def _compiler_clues(self, raw: str, lines: list[str], rooms: list[dict]) -> list[dict]:
        clue_texts: list[str] = []

        def add(text: str) -> None:
            cleaned = _truncate(text, 180)
            if cleaned and cleaned not in clue_texts:
                clue_texts.append(cleaned)

        in_clue_section = False
        for line in lines:
            stripped = line.strip()
            if re.match(r"^\s*#{1,4}\s*(?:线索|线索墙|Clues?)\s*$", stripped, re.IGNORECASE):
                in_clue_section = True
                continue
            if in_clue_section and re.match(r"^\s*#{1,4}\s+", stripped):
                in_clue_section = False
            if in_clue_section:
                bullet = re.match(r"^\s*(?:[-*+]|\d+[.)、])\s+(.+)$", stripped)
                if bullet:
                    add(bullet.group(1))
            labeled = re.match(
                r"^\s*(?:线索|Clue)\s*[0-9一二三四五六七八九十]*\s*[:：]\s*(.+)$",
                stripped,
                re.IGNORECASE,
            )
            if labeled:
                add(labeled.group(1))
            if len(clue_texts) >= 6:
                break

        for sentence in _split_sentences(raw):
            if len(clue_texts) >= 4:
                break
            add(sentence)
        fallbacks = (
            "现场留下了不自然的痕迹。",
            "有人刻意隐瞒了当夜的行踪。",
            "传闻与真正发生的事并不一致。",
            "某个被反复提到的名字出现在不该出现的地方。",
        )
        for fallback in fallbacks:
            if len(clue_texts) >= 3:
                break
            add(fallback)

        tiers = ("surface", "deep", "truth", "deep", "surface", "truth")
        room_count = max(1, len(rooms))
        clues: list[dict] = []
        for index, text in enumerate(clue_texts[:6]):
            room = rooms[index % room_count] if rooms else {"room_id": "room_1"}
            clues.append(
                {
                    "clue_id": f"clue_{index + 1}",
                    "title": f"线索 {index + 1}：{_truncate(text, 18)}",
                    "summary": _truncate(text, 80),
                    "detail": _truncate(text, 240),
                    "tier": tiers[index],
                    "is_core": index < 3,
                    "room_id": str(room.get("room_id") or "room_1"),
                    "prerequisite_clue_ids": [],
                    "required_items": [],
                    "secret_keywords": [],
                    "gm_only": True,
                }
            )
        return clues

    def _compiler_npcs(
        self,
        lines: list[str],
        rooms: list[dict],
        ruleset: str,
        clues: list[dict],
    ) -> list[dict]:
        entries: list[str] = []
        in_npc_section = False
        for line in lines:
            stripped = line.strip()
            if re.match(
                r"^\s*#{1,4}\s*(?:NPC|人物|角色|登场人物|关键人物)\s*$",
                stripped,
                re.IGNORECASE,
            ):
                in_npc_section = True
                continue
            if in_npc_section and re.match(r"^\s*#{1,4}\s+", stripped):
                in_npc_section = False
            if not in_npc_section:
                continue
            bullet = re.match(r"^\s*(?:[-*+]|\d+[.)、])\s+(.+)$", stripped)
            if bullet:
                entries.append(bullet.group(1))
            if len(entries) >= 4:
                break
        for line in lines:
            labeled = re.match(r"^\s*(?:NPC|人物)\s*[:：]\s*(.+)$", line, re.IGNORECASE)
            if labeled:
                entries.append(labeled.group(1))

        names: list[str] = []
        for entry in entries:
            raw_name = re.split(r"[:：—\-（(]", entry, maxsplit=1)[0]
            name = _truncate(raw_name, 30)
            if name and name not in names:
                names.append(name)
        if not names:
            names = ["守夜人" if ruleset == "coc7e" else "灰烬流浪者"]

        npcs: list[dict] = []
        used_ids: set[str] = set()
        for index, name in enumerate(names[:4]):
            entry = entries[index] if index < len(entries) else name
            lowered_entry = entry.lower()
            is_shopkeeper = any(
                token in lowered_entry
                for token in ("商人", "店主", "merchant", "shopkeeper", "vendor")
            )
            if ruleset == "coc7e":
                role = "商人" if is_shopkeeper else "本地知情者"
                skills = {"聆听": 50, "侦查": 45, "心理学": 40}
                secret = "他隐瞒了自己在当夜的一段行踪。"
            else:
                role = "商人" if is_shopkeeper else "灰烬向导"
                skills = {"Perception": 2, "Insight": 2, "Persuasion": 1}
                secret = "他曾在祭坛下见过一个不该存在的名字。"
            room = rooms[min(index + 1, len(rooms) - 1)] if rooms else {"room_id": "room_1"}
            npc_id = _slugify(name, f"npc_{index + 1}")
            while npc_id in used_ids:
                npc_id = f"{npc_id}_2"
            used_ids.add(npc_id)
            npcs.append(
                {
                    "npc_id": npc_id,
                    "name": name,
                    "role": role,
                    "description": _truncate(entry, 140),
                    "room_id": str(room.get("room_id") or "room_1"),
                    "attitude": "neutral",
                    "trust": 50,
                    "hp": 10 if ruleset == "dnd5e" else 8,
                    "max_hp": 10 if ruleset == "dnd5e" else 8,
                    "ac": 13 if ruleset == "dnd5e" else 12,
                    "zone": "mid",
                    "skills": skills,
                    "secret": secret,
                    "secret_keywords": [],
                    "dialogue_hooks": (
                        [f"关于{clues[0]['title']}"] if clues else []
                    ),
                    "shop_items": [],
                    "is_shopkeeper": is_shopkeeper,
                }
            )
        return npcs

    @staticmethod
    def _compiler_companion(ruleset: str) -> dict:
        if ruleset == "dnd5e":
            return {
                "companion_id": "companion",
                "name": "巴尔林",
                "role": "矮人圣武士",
                "personality": "粗豪、守信、把同伴护在盾后，偶尔用烈酒掩饰心事。",
                "private_ho": (
                    "巴尔林曾发誓找回被灰烬祭司偷走的氏族圣徽；"
                    "若在钟塔中看到圣徽，他会不顾战术优先夺回。"
                ),
                "secret_keywords": ["氏族圣徽", "圣徽"],
                "attributes": {
                    "STR": 16,
                    "DEX": 10,
                    "CON": 14,
                    "INT": 10,
                    "WIS": 12,
                    "CHA": 14,
                },
                "skills": {
                    "Athletics": 5,
                    "Persuasion": 4,
                    "Religion": 4,
                    "Medicine": 4,
                    "Perception": 3,
                },
                "hp": 20,
                "max_hp": 20,
                "san": None,
                "max_san": None,
                "ac": 16,
                "speed": 25,
                "trust": 50,
                "inventory": [
                    {
                        "item_id": "warhammer",
                        "name": "战锤",
                        "description": "一柄沉甸甸的矮人战锤。",
                        "quantity": 1,
                        "item_type": "weapon",
                        "effects": {"damage": "1d8+3"},
                        "consumable": False,
                        "equipped": True,
                        "charges": None,
                    }
                ],
            }
        return {
            "companion_id": "companion",
            "name": "林澈",
            "role": "古籍修复师",
            "personality": "冷静寡言，习惯先观察再行动，对旧书与旧钥匙格外敏感。",
            "private_ho": (
                "林澈其实是老馆长的外甥，怀里私藏着半枚能打开馆长室的旧铜钥匙；"
                "只有信任足够或看到善意证据时，他才会坦白。"
            ),
            "secret_keywords": ["半枚铜钥匙", "馆长外甥", "外甥"],
            "attributes": {
                "STR": 65,
                "CON": 55,
                "SIZ": 60,
                "DEX": 60,
                "APP": 50,
                "INT": 70,
                "POW": 60,
                "EDU": 75,
                "LUCK": 50,
            },
            "skills": {
                "图书馆使用": 75,
                "力量": 65,
                "格斗": 55,
                "侦查": 55,
                "急救": 60,
                "心理学": 50,
            },
            "hp": 12,
            "max_hp": 12,
            "san": 60,
            "max_san": 60,
            "ac": 12,
            "speed": 30,
            "trust": 50,
            "inventory": [
                {
                    "item_id": "repair_kit",
                    "name": "古籍修复工具",
                    "description": "一套磨损的修复工具，刀刃薄而稳。",
                    "quantity": 1,
                    "item_type": "tool",
                    "effects": {},
                    "consumable": False,
                    "equipped": False,
                    "charges": None,
                }
            ],
        }

    @staticmethod
    def _compiler_endings(core_ids: list[str]) -> list[dict]:
        return [
            {
                "ending_id": "true_end",
                "kind": "true_end",
                "title": "真相大白",
                "summary": "你拼合了所有线索，让被掩埋的真相重见天日。",
                "require_flags": {"truth_revealed": True},
                "require_unlocked_clues": list(core_ids[:3]),
                "require_clock_full": None,
                "hp_zero": False,
                "san_zero": False,
                "priority": 0,
            },
            {
                "ending_id": "normal_end",
                "kind": "normal_end",
                "title": "带着残缺的答案离开",
                "summary": "你活着离开了这里，但仍有一些问题没有答案。",
                "require_flags": {},
                "require_unlocked_clues": [],
                "require_clock_full": None,
                "hp_zero": False,
                "san_zero": False,
                "priority": 1,
            },
            {
                "ending_id": "bad_end",
                "kind": "bad_end",
                "title": "被黑暗吞没",
                "summary": "危机吞没了最后一点希望。",
                "require_flags": {},
                "require_unlocked_clues": [],
                "require_clock_full": "crisis_clock",
                "hp_zero": True,
                "san_zero": True,
                "priority": 2,
            },
        ]


__all__ = ["MockLLMClient"]

