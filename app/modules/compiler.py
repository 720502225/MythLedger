"""Blind-run module compiler: .md/.txt/.pdf -> ModuleBlueprint + audit.

Security boundary: raw uploaded text is held only inside this function and is
sent only to the backend compiler LLM.  It is never logged, persisted, or
returned by the public preview helper.  Deterministic parsing is used for
Mock LLMs, missing LLMs and any LLM/parse failure, so import always yields a
playable, audited blueprint or raises a sanitized ``ValueError``.
"""
from __future__ import annotations

import hashlib
import inspect
import io
import re
from pathlib import Path
from typing import Any

from app.verifier.module_audit import AuditReport, audit_blueprint

from .schema import ModuleBlueprint

__all__ = [
    "compile_module",
    "extract_text",
    "public_preview",
    "sanitize_public_preview",
]

_MAX_ROOMS = 8
_MAX_CLUES = 12
_DEFAULT_ROOM_NAMES = {
    "coc7e": ["入口门厅", "主调查厅", "内室", "地下走廊", "隐秘圣所"],
    "dnd5e": ["入口大厅", "中央回廊", "侧殿", "钟楼阶梯", "内殿祭坛"],
}
_COMPILER_SYSTEM = """You are MythLedger's blind-run TRPG module compiler.
Convert the user's raw module text into ONE strict JSON object (no markdown
fences, no commentary) matching this shape:
{
  "title": str, "teaser": str (no spoilers), "gm_truth": str,
  "recommended_skills": [str], "estimated_turns": int,
  "start_room": str, "opening_narration": str,
  "opening_by_style": {"group_kp": [{"role": "kp", "text": str}],
                       "tabletop_crisp": [{"role": "kp", "text": str}]},
  "tone": str,
  "rooms": [{"room_id": str, "name": str, "description": str, "gm_notes": str,
             "exits": [{"to_room_id": str, "name": str, "locked": bool,
                        "lock_key_item_id": str|null, "lock_dc": int|null}],
             "objects": [{"object_id": str, "name": str, "description": str,
                          "locked": bool, "key_item_id": str|null,
                          "lock_dc": int|null, "reveals_clue_id": str|null,
                          "grants_gold": int, "tags": [str]}]}],
  "clues": [{"clue_id": str, "title": str, "summary": str, "detail": str,
             "tier": "surface"|"deep"|"truth", "is_core": bool,
             "room_id": str, "prerequisite_clue_ids": [str],
             "required_items": [str], "secret_keywords": [str],
             "gm_only": bool}],
  "npcs": [{"npc_id": str, "name": str, "role": str, "description": str,
            "room_id": str, "attitude": str, "trust": int, "secret": str,
            "secret_keywords": [str], "dialogue_hooks": [str],
            "shop_items": [{"item_id": str, "name": str, "price_gold": int,
                            "quantity": int, "consumable": bool}],
            "is_shopkeeper": bool}],
  "clocks": [{"clock_id": str, "title": str, "max_ticks": int,
              "start_ticks": int, "on_full": "bad_end"}],
  "endings": [{"ending_id": str, "kind": "true_end"|"normal_end"|"bad_end",
               "title": str, "summary": str, "require_flags": {},
               "require_unlocked_clues": [str],
               "require_clock_full": str|null, "hp_zero": bool,
               "san_zero": bool, "priority": int}],
  "fallback_storylets": [{"trigger": str, "text": str, "clue_id": str|null}],
  "core_clue_ids": [str],
  "starting_inventory": [{"item_id": str, "name": str, "quantity": int}],
  "start_minute": int
}
At least 3 rooms, at least 3 independent truth clues, every room reachable,
every clue obtainable, and all three ending kinds are mandatory.  Never copy
the raw text verbatim as gm_truth; write concise adjudication notes instead.
opening_by_style contains only KP narration bubbles (role must be "kp").  Do
not write hardcoded companion dialogue and never voice the companion's lines
in opening_narration or opening_by_style; the companion reacts dynamically
after the player acts.
Every room object supports an optional integer grants_gold (default 0):
when the object contains coins, cash, or gold the player receives by taking
it (e.g. treasure chest, employer advance cash, bounty pouch), extract the
exact non-negative amount; otherwise set grants_gold to 0.
"""


def _normalize_ruleset(ruleset: Any) -> str:
    value = str(ruleset or "").strip().lower()
    aliases = {
        "coc": "coc7e", "coc7": "coc7e", "coc7e": "coc7e",
        "dnd": "dnd5e", "d&d": "dnd5e", "5e": "dnd5e", "dnd5e": "dnd5e",
    }
    return aliases.get(value, "")


def _slugify(text: Any, prefix: str = "module") -> str:
    value = str(text or "").strip().lower()
    ascii_slug = re.sub(r"[^a-z0-9]+", "_", value).strip("_")[:48]
    digest = hashlib.sha1(value.encode("utf-8", "ignore")).hexdigest()[:8]
    if not ascii_slug:
        return f"{prefix}_{digest}"
    if ascii_slug == prefix and not re.search(r"[a-z]", value):
        return f"{prefix}_{digest}"
    return ascii_slug


def _unique_id(base: str, used: set[str], fallback: str) -> str:
    candidate = str(base or fallback).strip() or fallback
    if candidate not in used:
        used.add(candidate)
        return candidate
    index = 2
    while f"{candidate}_{index}" in used:
        index += 1
    result = f"{candidate}_{index}"
    used.add(result)
    return result


def _dedupe_ids(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        item = str(value or "")
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _as_text(value: Any, limit: int = 2000) -> str:
    text = str(value or "").strip()
    return text[:limit]


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        try:
            return dump(mode="python")
        except TypeError:  # pragma: no cover
            return dump()
    return {}


def _string_list(value: Any, limit: int = 20) -> list[str]:
    result: list[str] = []
    for item in _as_list(value)[:limit]:
        text = _as_text(item, 200)
        if text and text not in result:
            result.append(text)
    return result


def _opening_styles(value: Any) -> dict[str, list[dict[str, str]]]:
    data = _as_dict(value)
    result: dict[str, list[dict[str, str]]] = {}
    for style in ("group_kp", "tabletop_crisp"):
        cleaned: list[dict[str, str]] = []
        for item in _as_list(data.get(style))[:8]:
            raw = _as_dict(item) if not isinstance(item, str) else {"role": "kp", "text": item}
            role = str(raw.get("role") or "kp").strip().lower()
            # Opening bubbles are KP-only; drop any scripted companion lines.
            if role == "companion":
                continue
            text = _as_text(raw.get("text"), 600)
            if not text:
                continue
            entry = {"role": "kp", "text": text}
            speaker = _as_text(raw.get("speaker") or raw.get("name"), 80)
            if speaker:
                entry["speaker"] = speaker
            cleaned.append(entry)
        if cleaned:
            result[style] = cleaned
    return result


def _decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("文本文件不是有效的 UTF-8 编码。")


def extract_text(data: bytes, filename: str) -> str:
    """Extract UTF-8 text from .md/.txt or text from .pdf, with clear errors."""
    if data is None or (isinstance(data, (bytes, bytearray)) and len(data) == 0):
        raise ValueError("上传文件为空。")
    if isinstance(data, str):
        raw = data.encode("utf-8")
    elif isinstance(data, (bytes, bytearray)):
        raw = bytes(data)
    else:
        raise ValueError("不支持的文件内容类型；请上传二进制文件内容。")
    suffix = Path(str(filename or "")).suffix.lower()
    if suffix in {".md", ".markdown", ".txt"}:
        text = _decode_text(raw)
        if "\x00" in text:
            raise ValueError("文本文件包含二进制内容，无法作为模组解析。")
    elif suffix == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:  # pragma: no cover - dependency present in app
            raise ValueError("PDF 解析需要 pypdf，但当前环境未安装。") from exc
        try:
            reader = PdfReader(io.BytesIO(raw))
            if getattr(reader, "is_encrypted", False):
                try:
                    reader.decrypt("")
                except Exception as exc:
                    raise ValueError("PDF 已加密，无法提取文本。") from exc
            pages = [
                page.extract_text() or ""
                for page in reader.pages
            ]
            text = "\n".join(pages)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("PDF 文本提取失败：文件可能损坏或格式不受支持。") from exc
        if "\x00" in text:
            text = text.replace("\x00", " ")
    else:
        raise ValueError(
            f"不支持的文件类型 '{suffix or '未知'}'；仅支持 .md / .txt / .pdf。"
        )
    text = text.strip()
    if not text:
        raise ValueError("文件中没有可提取的文本（扫描版 PDF 需要先 OCR）。")
    return text


def _prepare_compiler_text(raw_text: str, max_chars: int = 12000) -> str:
    """Keep long modules within a single LLM prompt without losing chapter/clue structure."""

    text = str(raw_text or "").strip()
    if len(text) <= max_chars:
        return text
    head_budget = 4500
    tail_budget = 2500
    mid_budget = max_chars - head_budget - tail_budget
    head = text[:head_budget]
    tail = text[-tail_budget:]
    middle = text[head_budget:-tail_budget]

    # Extract chapter headings and clue/NPC/ending-bearing sentences from the middle.
    important_lines: list[str] = []
    markers = (
        "#", "章", "节", "房间", "场景", "线索", "真相", "结局", "仪式", "钥匙", "密码",
        "npc", "boss", "room", "scene", "clue", "truth", "ending", "chapter", "secret",
    )
    used = 0
    for line in middle.splitlines():
        cleaned = line.strip()
        if not cleaned:
            continue
        low = cleaned.lower()
        if any(marker in low for marker in markers) or len(cleaned) <= 45:
            snippet = cleaned[:260]
            if used + len(snippet) + 1 > mid_budget:
                break
            important_lines.append(snippet)
            used += len(snippet) + 1
    middle_summary = "\n".join(important_lines) if important_lines else middle[:mid_budget]
    return (
        f"[LONG MODULE DIGEST: original {len(text)} chars -> condensed to fit compiler context]\n\n"
        f"--- OPENING ---\n{head}\n\n"
        f"--- MIDDLE OUTLINE & KEY CLUES ---\n{middle_summary}\n\n"
        f"--- FINALE & ENDINGS ---\n{tail}"
    )


def _compiler_prompts(raw_text: str, ruleset: str, title: str | None) -> tuple[str, str]:
    condensed = _prepare_compiler_text(raw_text)
    user_prompt = (
        f"RULESET: {ruleset}\n"
        f"TITLE_HINT: {title or '(infer from text)'}\n\n"
        "RAW MODULE TEXT:\n"
        f"{condensed}"
    )
    return _COMPILER_SYSTEM, user_prompt


# ---------------------------------------------------------------------------
# Deterministic parser (Mock LLM / LLM failure / invalid output)
# ---------------------------------------------------------------------------
def _infer_title(raw_text: str, filename: str, title: str | None) -> str:
    if title and str(title).strip():
        return _as_text(title, 120)
    for line in raw_text.splitlines():
        match = re.match(r"^\s{0,3}#{1,3}\s+(.+?)\s*$", line)
        if match:
            candidate = re.sub(r"^[《「『]|[》」』]$", "", match.group(1).strip())
            if candidate:
                return _as_text(candidate, 120)
    stem = Path(str(filename or "blind_module")).stem
    stem = re.sub(r"[_\-]+", " ", stem).strip()
    return _as_text(stem, 120) or "未命名盲跑模组"


def _extract_room_names(raw_text: str, ruleset: str) -> list[str]:
    candidates: list[tuple[int, str]] = []
    heading = re.compile(
        r"^\s{0,3}(?:(#{1,4})\s+|(?:房间|场景|地点|区域|Room|Scene|Location)\s*[:：]\s*)(.+?)\s*$",
        re.IGNORECASE,
    )
    skip_words = (
        "真相", "秘密", "简介", "背景", "结局", "线索", "前言", "摘要",
        "gm", "truth", "summary", "ending", "clue", "secret",
    )
    for line in raw_text.splitlines():
        match = heading.match(line)
        if not match:
            continue
        level = len(match.group(1) or "")
        name = re.sub(r"[*_`#>]+", "", match.group(2)).strip(" ：:-")
        if not name or len(name) > 40:
            continue
        if any(word in name.lower() for word in skip_words):
            continue
        candidates.append((level, name))
    # A lone top-level heading followed by deeper headings is normally the
    # document title, not a room.  All-H1 documents are treated as rooms.
    if (
        len(candidates) >= 4
        and candidates[0][0] == 1
        and any(level > 1 for level, _name in candidates[1:])
    ):
        candidates = candidates[1:]
    names: list[str] = []
    for _level, name in candidates:
        if name not in names:
            names.append(name)
    defaults = _DEFAULT_ROOM_NAMES.get(ruleset, _DEFAULT_ROOM_NAMES["dnd5e"])
    for name in defaults:
        if len(names) >= 3:
            break
        if name not in names:
            names.append(name)
    return names[:5]


def _sentences(raw_text: str) -> list[str]:
    pieces = re.split(r"(?<=[。！？!?；;])\s*|\n+", raw_text)
    result: list[str] = []
    for piece in pieces:
        text = re.sub(r"^\s{0,3}(?:#{1,6}\s*|[-*+]\s+|\d+[.)、]\s*)", "", piece).strip()
        if 6 <= len(text) <= 240 and text not in result:
            result.append(text)
    return result


def _extract_clue_sentences(raw_text: str) -> list[str]:
    markers = (
        "线索", "密码", "钥匙", "秘密", "真相", "契约", "仪式", "暗门",
        "日记", "遗书", "账簿", "祭坛", "圣徽", "封印", "钟声",
        "clue", "secret", "passcode", "key", "ritual", "pact", "seal",
    )
    found = [
        sentence
        for sentence in _sentences(raw_text)
        if any(marker in sentence.lower() for marker in markers)
    ]
    return found[:8]


def _secret_tokens(sentence: str, title: str, index: int) -> list[str]:
    tokens: list[str] = []
    for match in re.findall(r"[“\"『「]([^”\"』」]{2,16})[”\"』」]", sentence):
        if match.strip():
            tokens.append(match.strip())
    for match in re.findall(r"(?<![0-9])\d{3,6}(?![0-9])", sentence):
        if match not in tokens:
            tokens.append(match)
    if not tokens:
        digest = hashlib.sha1(f"{title}:{index}".encode()).hexdigest()[:4]
        tokens.append(f"秘{digest}")
    return tokens[:4]


def _generated_clue(index: int, title: str) -> str:
    templates = (
        f"在{title}的旧记录里，你发现一处被反复涂改的关键条目。",
        f"一名知情者提到，{title}深处封存着不为人知的第二份证词。",
        "墙上的划痕与钟声的间隔吻合，似乎对应一个只有内部人才懂的暗号。",
        "那份被撕去一半的名单上，留下了通往最终真相的第三个独立证据。",
        "散落的灰烬中藏着一段关于约定与代价的旁注。",
    )
    return templates[index % len(templates)]


def _deterministic_blueprint(
    raw_text: str, filename: str, ruleset: str, title: str | None
) -> ModuleBlueprint:
    module_title = _infer_title(raw_text, filename, title)
    ruleset = _normalize_ruleset(ruleset) or "dnd5e"
    room_names = _extract_room_names(raw_text, ruleset)
    if len(room_names) < 3:
        room_names = (room_names + _DEFAULT_ROOM_NAMES[ruleset])[:5]
    room_names = room_names[:5]
    room_ids = [f"room_{index + 1}" for index in range(len(room_names))]

    ambience = (
        "潮湿的旧木地板在脚下呻吟，煤油灯的光圈之外是一片沉默。"
        if ruleset == "coc7e"
        else "冷风穿过石砌拱门，远处金属齿轮发出不均匀的咬合声。"
    )
    rooms: list[dict[str, Any]] = []
    for index, (room_id, name) in enumerate(zip(room_ids, room_names, strict=False)):
        exits: list[dict[str, Any]] = []
        if index > 0:
            exits.append(
                {
                    "to_room_id": room_ids[index - 1],
                    "name": f"返回{room_names[index - 1]}",
                    "locked": index == len(room_ids) - 1,
                    "lock_key_item_id": "brass_key" if index == len(room_ids) - 1 else None,
                    "lock_dc": 12 if index == len(room_ids) - 1 else None,
                    "description": "",
                }
            )
        if index < len(room_ids) - 1:
            locked = index == len(room_ids) - 2
            exits.append(
                {
                    "to_room_id": room_ids[index + 1],
                    "name": f"前往{room_names[index + 1]}",
                    "locked": locked,
                    "lock_key_item_id": "brass_key" if locked else None,
                    "lock_dc": 12 if locked else None,
                    "description": "",
                }
            )
        rooms.append(
            {
                "room_id": room_id,
                "name": name,
                "description": f"{name}：{ambience}",
                "gm_notes": (
                    "静态编译器生成的调查场景。调查失败时应给出部分线索并"
                    "推进危机时钟，而非卡住剧情。"
                ),
                "exits": exits,
                "objects": [
                    {
                        "object_id": f"object_{index + 1}",
                        "name": f"{name}的可疑物件",
                        "description": "落满灰尘、似乎被人匆忙动过。",
                        "reveals_clue_id": None,
                        "grants_gold": 0,
                        "tags": ["interactive", "compiled"],
                        "interaction_text": "你拂去灰尘，发现了一处不自然的刮痕。",
                    }
                ],
            }
        )

    clue_sentences = _extract_clue_sentences(raw_text)
    clue_count = max(5, min(_MAX_CLUES, len(clue_sentences) + 2))
    clue_ids = [f"clue_{index + 1}" for index in range(clue_count)]
    clues: list[dict[str, Any]] = []
    for index, clue_id in enumerate(clue_ids):
        sentence = (
            clue_sentences[index]
            if index < len(clue_sentences)
            else _generated_clue(index, module_title)
        )
        tier = "truth" if index < 3 else ("deep" if index < 5 else "surface")
        title_text = sentence[:22].rstrip("，。；;,. ") + ("…" if len(sentence) > 22 else "")
        room_id = room_ids[index % len(room_ids)]
        clues.append(
            {
                "clue_id": clue_id,
                "title": title_text or f"线索 {index + 1}",
                "summary": sentence[:220],
                "detail": sentence[:500],
                "tier": tier,
                "is_core": index < 3,
                "room_id": room_id,
                "prerequisite_clue_ids": [],
                "required_items": [],
                "secret_keywords": _secret_tokens(sentence, module_title, index),
                "gm_only": True,
            }
        )
        room_index = room_ids.index(room_id)
        if rooms[room_index]["objects"][0]["reveals_clue_id"] is None:
            rooms[room_index]["objects"][0]["reveals_clue_id"] = clue_id

    truth_ids = clue_ids[:3]
    npcs: list[dict[str, Any]] = []
    if ruleset == "dnd5e":
        npcs.append(
            {
                "npc_id": "compiled_shopkeeper",
                "name": "守摊人",
                "role": "商人",
                "description": "裹着旧斗篷的摊主，货架上摆着几件应急用品。",
                "room_id": room_ids[0],
                "attitude": "neutral",
                "trust": 50,
                "secret": "他知道最近有人大量采购照明与封蜡，但不愿惹麻烦。",
                "secret_keywords": ["封蜡订单"],
                "dialogue_hooks": ["打听最近的异常采购", "购买火把"],
                "shop_items": [
                    {
                        "item_id": "torch",
                        "name": "火把",
                        "description": "燃烧一小时，照亮黑暗区域。",
                        "price_gold": 1,
                        "quantity": 1,
                        "item_type": "gear",
                        "consumable": False,
                    },
                    {
                        "item_id": "healing_potion",
                        "name": "治疗药水",
                        "description": "恢复 2d4+2 HP。",
                        "price_gold": 5,
                        "quantity": 1,
                        "item_type": "potion",
                        "effects": {"healing_dice": "2d4+2"},
                        "consumable": True,
                    },
                ],
                "is_shopkeeper": True,
            }
        )
    else:
        npcs.append(
            {
                "npc_id": "compiled_archivist",
                "name": "夜班档案员",
                "role": "知情者",
                "description": "她攥着借阅登记本，似乎知道得比说出口的更多。",
                "room_id": room_ids[min(1, len(room_ids) - 1)],
                "attitude": "suspicious",
                "trust": 45,
                "secret": "她看见有人把一份旧契约带进了最深处。",
                "secret_keywords": ["旧契约去向"],
                "dialogue_hooks": ["试探她昨夜的行踪", "请她核对借阅登记"],
                "is_shopkeeper": False,
            }
        )

    clock_id = "crisis_clock"
    endings = [
        {
            "ending_id": "true_end",
            "kind": "true_end",
            "title": "真相重见天日",
            "summary": "你拼合三处独立证据，阻止了隐藏的献祭并救出被困者。",
            "require_flags": {"truth_revealed": True},
            "require_unlocked_clues": truth_ids[:2],
            "require_clock_full": None,
            "hp_zero": False,
            "san_zero": False,
            "priority": 100,
        },
        {
            "ending_id": "normal_end",
            "kind": "normal_end",
            "title": "带伤离场",
            "summary": "你活着离开了现场，但秘密只被揭开了一角。",
            "require_flags": {"escaped": True},
            "require_unlocked_clues": truth_ids[:1],
            "require_clock_full": None,
            "hp_zero": False,
            "san_zero": False,
            "priority": 50,
        },
        {
            "ending_id": "bad_end",
            "kind": "bad_end",
            "title": "无可挽回",
            "summary": "倒计时归零，黑暗吞没了最后的证词。",
            "require_flags": {},
            "require_unlocked_clues": [],
            "require_clock_full": clock_id,
            "hp_zero": True,
            "san_zero": ruleset == "coc7e",
            "priority": 10,
        },
    ]

    fallback_storylets = [
        {
            "id": "fallback_evidence",
            "trigger": "turns_since_clue>=3",
            "text": "一阵穿堂风掀开角落的纸页，露出此前遗漏的一行记录。",
            "clue_id": truth_ids[0],
        },
        {
            "id": "fallback_witness",
            "trigger": "failed_investigation",
            "text": "有人在你背后低声提醒：别只看眼前，钟声的间隔才是关键。",
            "clue_id": truth_ids[1],
        },
        {
            "id": "fallback_pressure",
            "trigger": "clock_tick",
            "text": "远处传来沉重的金属回声，压迫感骤然逼近。",
            "clue_id": None,
        },
    ]

    module_id = (
        _slugify(module_title, "blind")[:52]
        + "_"
        + hashlib.sha1(raw_text.encode("utf-8", "ignore")).hexdigest()[:8]
    )
    opening = (
        f"雨水敲打着{room_names[0]}的窗棂。你带着一封没有署名的委托抵达此处，"
        "空气里有旧纸、潮气与某种说不清的紧迫感。调查已经开始，而某些人并不希望真相被发现。"
    )
    opening_group = [
        {
            "role": "kp",
            "text": f"雨水敲打着{room_names[0]}的窗棂。你带着一封没有署名的委托抵达此处。",
        },
        {
            "role": "kp",
            "text": "空气里有旧纸、潮气与某种说不清的紧迫感，四周安静得不太自然。",
        },
        {"role": "kp", "text": "（导入结束，你们可以行动了。）"},
    ]
    opening_crisp = [
        {
            "role": "kp",
            "text": f"雨水敲打着{room_names[0]}的窗棂。你带着一封没有署名的委托抵达此处，空气里有旧纸与潮气。",
        },
        {
            "role": "kp",
            "text": "四周安静得不太自然，某些人似乎并不希望真相被发现。",
        },
        {"role": "kp", "text": "调查已经开始，你可以行动了。"},
    ]
    teaser = (
        f"一份来源不明的未署名手稿，将你引向《{module_title}》。"
        f"此盲跑模组包含 {len(room_names)} 个场景与暗藏的秘密，"
        "每一个选择都可能让倒计时走得更快。"
    )

    return ModuleBlueprint.model_validate(
        {
            "id": module_id[:64],
            "title": module_title,
            "ruleset": ruleset,
            "teaser": teaser,
            "gm_truth": (
                f"核心真相围绕 {truth_ids[0]}、{truth_ids[1]} 与 {truth_ids[2]} "
                "三处相互独立的证据展开。GM 应让玩家通过调查、交涉或失败前进"
                "逐步拼合它们；关键秘密必须由玩家亲手揭开。"
            ),
            "recommended_skills": (
                ["侦查", "图书馆使用", "心理学", "聆听", "急救", "说服"]
                if ruleset == "coc7e"
                else ["察觉", "调查", "游说", "奥秘", "宗教", "隐匿"]
            ),
            "estimated_turns": 10,
            "start_room": room_ids[0],
            "opening_narration": opening,
            "opening_by_style": {
                "group_kp": opening_group,
                "tabletop_crisp": opening_crisp,
            },
            "tone": "阴郁悬疑" if ruleset == "coc7e" else "高魔探险",
            "rooms": rooms,
            "clues": clues,
            "npcs": npcs,
            "companion_template": None,
            "clocks": [
                {
                    "clock_id": clock_id,
                    "title": "崩坏倒计时",
                    "max_ticks": 6,
                    "start_ticks": 0,
                    "description": "每 30 分钟或一次严重失误推进 1 格。",
                    "on_full": "bad_end",
                }
            ],
            "endings": endings,
            "fallback_storylets": fallback_storylets,
            "core_clue_ids": truth_ids,
            "starting_inventory": [
                {
                    "item_id": "brass_key",
                    "name": "黄铜钥匙",
                    "description": "来源不明的旧钥匙，能打开最深处的那道门。",
                    "quantity": 1,
                    "item_type": "key",
                },
                {
                    "item_id": "notebook",
                    "name": "调查笔记",
                    "description": "记录线索与推论。",
                    "quantity": 1,
                    "item_type": "gear",
                },
            ],
            "start_minute": 1380,
        }
    )


# ---------------------------------------------------------------------------
# LLM output normalisation (strict schema is applied afterwards)
# ---------------------------------------------------------------------------
def _unwrap_payload(payload: Any) -> dict[str, Any]:
    if isinstance(payload, str):
        import json

        try:
            payload = json.loads(payload)
        except (TypeError, ValueError):
            return {}
    if not isinstance(payload, dict):
        return {}
    for key in ("blueprint", "module", "data", "result", "output"):
        nested = payload.get(key)
        if isinstance(nested, dict):
            return nested
    return payload


def _fallback_ending(
    kind: str, clue_ids: list[str], clock_id: str | None, ruleset: str
) -> dict[str, Any]:
    labels = {
        "true_end": ("真相大白", "拼合全部证据，揭开并终结隐藏的阴谋。"),
        "normal_end": ("活着离开", "你逃出生天，但只带走了部分真相。"),
        "bad_end": ("无可挽回", "倒计时归零，黑暗吞没了所有证词。"),
    }
    title, summary = labels[kind]
    return {
        "ending_id": kind,
        "kind": kind,
        "title": title,
        "summary": summary,
        "require_flags": {"truth_revealed": True} if kind == "true_end" else ({"escaped": True} if kind == "normal_end" else {}),
        "require_unlocked_clues": clue_ids[:2] if kind == "true_end" else (clue_ids[:1] if kind == "normal_end" else []),
        "require_clock_full": clock_id if kind == "bad_end" and clock_id else None,
        "hp_zero": kind == "bad_end",
        "san_zero": kind == "bad_end" and ruleset == "coc7e",
        "priority": {"true_end": 100, "normal_end": 50, "bad_end": 10}[kind],
    }


def _sanitize_llm_blueprint(
    payload: Any,
    ruleset: str,
    title: str | None,
    raw_text: str,
) -> dict[str, Any] | None:
    data = _unwrap_payload(payload)
    if not data:
        return None
    if not _as_list(data.get("rooms")) and not _as_list(data.get("clues")):
        return None
    ruleset = _normalize_ruleset(ruleset) or "dnd5e"
    module_title = _as_text(data.get("title") or title, 120) or _infer_title(
        raw_text, "blind_module", title
    )

    # -- rooms -----------------------------------------------------------
    room_rows = [_as_dict(row) for row in _as_list(data.get("rooms")) if _as_dict(row)]
    defaults = _DEFAULT_ROOM_NAMES[ruleset]
    while len(room_rows) < 3:
        room_rows.append(
            {
                "name": defaults[len(room_rows) % len(defaults)],
                "description": "阴影笼罩、等待调查的场景。",
            }
        )
    room_rows = room_rows[:_MAX_ROOMS]
    used_room_ids: set[str] = set()
    room_ids: list[str] = []
    for index, row in enumerate(room_rows):
        room_id = _unique_id(
            str(row.get("room_id") or _slugify(row.get("name"), f"room_{index + 1}")),
            used_room_ids,
            f"room_{index + 1}",
        )
        row["room_id"] = room_id
        row["name"] = _as_text(row.get("name"), 80) or f"场景 {index + 1}"
        row["description"] = _as_text(row.get("description"), 800)
        row["gm_notes"] = _as_text(row.get("gm_notes"), 1200)
        room_ids.append(room_id)

    # -- clues -----------------------------------------------------------
    clue_rows = [_as_dict(row) for row in _as_list(data.get("clues")) if _as_dict(row)]
    while len(clue_rows) < 5:
        index = len(clue_rows)
        sentence = _generated_clue(index, module_title)
        clue_rows.append(
            {
                "title": sentence[:20] + "…",
                "summary": sentence,
                "detail": sentence,
                "tier": "truth" if index < 3 else "surface",
                "is_core": index < 3,
                "room_id": room_ids[index % len(room_ids)],
                "secret_keywords": _secret_tokens(sentence, module_title, index),
            }
        )
    clue_rows = clue_rows[:_MAX_CLUES]
    used_clue_ids: set[str] = set()
    clue_ids: list[str] = []
    for index, row in enumerate(clue_rows):
        clue_id = _unique_id(
            str(row.get("clue_id") or _slugify(row.get("title"), f"clue_{index + 1}")),
            used_clue_ids,
            f"clue_{index + 1}",
        )
        row["clue_id"] = clue_id
        row["title"] = _as_text(row.get("title"), 120) or f"线索 {index + 1}"
        row["summary"] = _as_text(row.get("summary"), 400)
        row["detail"] = _as_text(row.get("detail"), 1200)
        tier = str(row.get("tier") or "surface").lower()
        row["tier"] = tier if tier in {"surface", "deep", "truth"} else "surface"
        row["is_core"] = bool(row.get("is_core", row["tier"] == "truth"))
        if str(row.get("room_id") or "") not in room_ids:
            row["room_id"] = room_ids[index % len(room_ids)]
        row["secret_keywords"] = _string_list(row.get("secret_keywords"), 8)
        row["prerequisite_clue_ids"] = [
            str(item) for item in _as_list(row.get("prerequisite_clue_ids")) if str(item)
        ]
        row["required_items"] = _string_list(row.get("required_items"), 8)
        row["gm_only"] = bool(row.get("gm_only", True))
        clue_ids.append(clue_id)
    clue_id_set = set(clue_ids)
    for row in clue_rows:
        row["prerequisite_clue_ids"] = [
            item for item in row["prerequisite_clue_ids"] if item in clue_id_set
        ]

    # -- core clue coverage ---------------------------------------------
    core_ids = [
        str(item) for item in _as_list(data.get("core_clue_ids")) if str(item) in clue_id_set
    ]
    if len(core_ids) < 3:
        chosen = [
            str(row["clue_id"])
            for row in clue_rows
            if row.get("is_core") or row.get("tier") == "truth"
        ]
        core_ids = _dedupe_ids(core_ids + chosen + clue_ids)[:3]
        core_set = set(core_ids)
        for row in clue_rows:
            if row["clue_id"] in core_set:
                row["is_core"] = True
                row["tier"] = "truth"

    # -- objects / exits -------------------------------------------------
    for index, row in enumerate(room_rows):
        exits: list[dict[str, Any]] = []
        for raw_exit in _as_list(row.get("exits")):
            exit_spec = _as_dict(raw_exit)
            target = str(exit_spec.get("to_room_id") or "")
            if target not in set(room_ids):
                continue
            exits.append(
                {
                    "to_room_id": target,
                    "name": _as_text(exit_spec.get("name"), 80) or f"前往{target}",
                    "locked": bool(exit_spec.get("locked", False)),
                    "lock_key_item_id": _as_text(exit_spec.get("lock_key_item_id"), 80) or None,
                    "lock_dc": exit_spec.get("lock_dc"),
                    "description": _as_text(exit_spec.get("description"), 200),
                }
            )
        objects: list[dict[str, Any]] = []
        for obj_index, raw_obj in enumerate(_as_list(row.get("objects"))[:6]):
            obj = _as_dict(raw_obj)
            reveals = obj.get("reveals_clue_id")
            try:
                grants_gold = max(0, int(obj.get("grants_gold") or 0))
            except (TypeError, ValueError):
                grants_gold = 0
            objects.append(
                {
                    "object_id": str(
                        obj.get("object_id") or f"object_{index + 1}_{obj_index + 1}"
                    ),
                    "name": _as_text(obj.get("name"), 120) or "可互动物件",
                    "description": _as_text(obj.get("description"), 500),
                    "locked": bool(obj.get("locked", False)),
                    "key_item_id": _as_text(obj.get("key_item_id"), 80) or None,
                    "lock_dc": obj.get("lock_dc"),
                    "reveals_clue_id": str(reveals) if reveals in clue_id_set else None,
                    "required_item_id": _as_text(obj.get("required_item_id"), 80) or None,
                    "one_shot": bool(obj.get("one_shot", True)),
                    "grants_gold": grants_gold,
                    "tags": _string_list(obj.get("tags"), 8),
                    "interaction_text": _as_text(obj.get("interaction_text"), 400) or None,
                }
            )
        row["exits"] = exits
        row["objects"] = objects

    start_room = str(data.get("start_room") or "")
    if start_room not in set(room_ids):
        start_room = room_ids[0]

    # -- npcs ------------------------------------------------------------
    used_npc_ids: set[str] = set()
    npcs: list[dict[str, Any]] = []
    for index, raw_npc in enumerate(_as_list(data.get("npcs"))[:8]):
        npc = _as_dict(raw_npc)
        npc_id = _unique_id(
            str(npc.get("npc_id") or _slugify(npc.get("name"), f"npc_{index + 1}")),
            used_npc_ids,
            f"npc_{index + 1}",
        )
        room_id = str(npc.get("room_id") or "")
        if room_id not in set(room_ids):
            room_id = start_room
        shop_items: list[dict[str, Any]] = []
        for shop_index, raw_item in enumerate(_as_list(npc.get("shop_items"))[:10]):
            item = _as_dict(raw_item)
            shop_items.append(
                {
                    "item_id": str(item.get("item_id") or f"item_{index}_{shop_index}"),
                    "name": _as_text(item.get("name"), 120) or "商品",
                    "description": _as_text(item.get("description"), 400),
                    "price_gold": int(item.get("price_gold") or 0),
                    "quantity": int(item.get("quantity") or 1),
                    "item_type": _as_text(item.get("item_type"), 40) or "misc",
                    "effects": _as_dict(item.get("effects")),
                    "consumable": bool(item.get("consumable", False)),
                }
            )
        npcs.append(
            {
                "npc_id": npc_id,
                "name": _as_text(npc.get("name"), 120) or npc_id,
                "role": _as_text(npc.get("role"), 120),
                "description": _as_text(npc.get("description"), 800),
                "room_id": room_id,
                "attitude": _as_text(npc.get("attitude"), 40) or "neutral",
                "trust": max(-100, min(100, int(npc.get("trust") or 50))),
                "hp": max(1, int(npc.get("hp") or 8)),
                "max_hp": max(1, int(npc.get("max_hp") or npc.get("hp") or 8)),
                "ac": int(npc.get("ac") or 12),
                "zone": _as_text(npc.get("zone"), 20) or "mid",
                "skills": _as_dict(npc.get("skills")),
                "secret": _as_text(npc.get("secret"), 1200),
                "secret_keywords": _string_list(npc.get("secret_keywords"), 8),
                "dialogue_hooks": _string_list(npc.get("dialogue_hooks"), 8),
                "shop_items": shop_items,
                "is_shopkeeper": bool(npc.get("is_shopkeeper", bool(shop_items))),
            }
        )

    # -- clocks / endings ------------------------------------------------
    clocks: list[dict[str, Any]] = []
    used_clock_ids: set[str] = set()
    for index, raw_clock in enumerate(_as_list(data.get("clocks"))[:4]):
        clock = _as_dict(raw_clock)
        clock_id = _unique_id(
            str(clock.get("clock_id") or f"clock_{index + 1}"),
            used_clock_ids,
            f"clock_{index + 1}",
        )
        try:
            max_ticks = max(1, int(clock.get("max_ticks") or 6))
            start_ticks = max(0, min(max_ticks, int(clock.get("start_ticks") or 0)))
        except (TypeError, ValueError):
            max_ticks, start_ticks = 6, 0
        clocks.append(
            {
                "clock_id": clock_id,
                "title": _as_text(clock.get("title"), 120) or "危机倒计时",
                "max_ticks": max_ticks,
                "start_ticks": start_ticks,
                "description": _as_text(clock.get("description"), 500),
                "on_full": _as_text(clock.get("on_full"), 40) or "bad_end",
            }
        )
    if not clocks:
        clocks.append(
            {
                "clock_id": "crisis_clock",
                "title": "崩坏倒计时",
                "max_ticks": 6,
                "start_ticks": 0,
                "description": "每 30 分钟或严重失误推进一格。",
                "on_full": "bad_end",
            }
        )
        used_clock_ids.add("crisis_clock")

    clock_ids = {clock["clock_id"] for clock in clocks}
    used_ending_ids: set[str] = set()
    endings: list[dict[str, Any]] = []
    for index, raw_ending in enumerate(_as_list(data.get("endings"))[:6]):
        ending = _as_dict(raw_ending)
        kind = str(ending.get("kind") or "normal_end")
        if kind not in {"true_end", "normal_end", "bad_end"}:
            kind = "normal_end"
        ending_id = _unique_id(
            str(ending.get("ending_id") or kind),
            used_ending_ids,
            f"ending_{index + 1}",
        )
        clock_ref = ending.get("require_clock_full")
        endings.append(
            {
                "ending_id": ending_id,
                "kind": kind,
                "title": _as_text(ending.get("title"), 120) or kind,
                "summary": _as_text(ending.get("summary"), 800),
                "require_flags": _as_dict(ending.get("require_flags")),
                "require_unlocked_clues": [
                    str(item)
                    for item in _as_list(ending.get("require_unlocked_clues"))
                    if str(item) in clue_id_set
                ],
                "require_clock_full": str(clock_ref) if clock_ref in clock_ids else None,
                "hp_zero": bool(ending.get("hp_zero", False)),
                "san_zero": bool(ending.get("san_zero", False)),
                "priority": int(ending.get("priority") or 0),
            }
        )
    have_kinds = {ending["kind"] for ending in endings}
    for kind in ("true_end", "normal_end", "bad_end"):
        if kind not in have_kinds:
            endings.append(
                _fallback_ending(kind, core_ids or clue_ids, clocks[0]["clock_id"], ruleset)
            )

    fallback_storylets = [
        _as_dict(storylet)
        for storylet in _as_list(data.get("fallback_storylets"))[:8]
        if _as_dict(storylet)
    ]
    if not fallback_storylets:
        fallback_storylets = [
            {
                "id": "compiled_fallback",
                "trigger": "stall_3_turns",
                "text": "一阵风翻动纸页，露出此前遗漏的记录。",
                "clue_id": core_ids[0] if core_ids else (clue_ids[0] if clue_ids else None),
            }
        ]

    teaser = _as_text(data.get("teaser"), 400) or (
        f"《{module_title}》——一份来历不明的记录，"
        f"等待你在 {len(room_ids)} 个场景中揭开它的秘密。"
    )
    module_id = str(data.get("id") or "").strip()
    if not module_id:
        module_id = (
            _slugify(module_title, "blind")[:52]
            + "_"
            + hashlib.sha1(raw_text.encode("utf-8", "ignore")).hexdigest()[:8]
        )

    def _int_value(value: Any, default: int) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    companion_template: dict[str, Any] | None = None
    companion_raw = _as_dict(data.get("companion_template"))
    if companion_raw and str(companion_raw.get("name") or "").strip():
        hp = max(1, _int_value(companion_raw.get("hp"), 10))
        max_hp = max(1, _int_value(companion_raw.get("max_hp"), hp))
        san_raw = companion_raw.get("san")
        max_san_raw = companion_raw.get("max_san")
        companion_template = {
            "companion_id": str(companion_raw.get("companion_id") or "companion"),
            "name": _as_text(companion_raw.get("name"), 100),
            "role": _as_text(companion_raw.get("role"), 120),
            "personality": _as_text(companion_raw.get("personality"), 800),
            "private_ho": _as_text(companion_raw.get("private_ho"), 1600),
            "secret_keywords": _string_list(companion_raw.get("secret_keywords"), 10),
            "attributes": _as_dict(companion_raw.get("attributes")),
            "skills": _as_dict(companion_raw.get("skills")),
            "hp": min(hp, max_hp),
            "max_hp": max_hp,
            "san": _int_value(san_raw, 0) if san_raw is not None else None,
            "max_san": _int_value(max_san_raw, 0) if max_san_raw is not None else None,
            "ac": _int_value(companion_raw.get("ac"), 12),
            "speed": _int_value(companion_raw.get("speed"), 30),
            "trust": max(-100, min(100, _int_value(companion_raw.get("trust"), 50))),
            "inventory": [
                _as_dict(item)
                for item in _as_list(companion_raw.get("inventory"))[:12]
                if _as_dict(item)
            ],
        }

    return {
        "id": module_id[:64],
        "title": module_title,
        "ruleset": ruleset,
        "teaser": teaser,
        "gm_truth": _as_text(data.get("gm_truth"), 2000)
        or "由盲跑编译器整理的核心真相。GM 应通过三处独立线索逐步揭示。",
        "recommended_skills": _string_list(data.get("recommended_skills"), 10)
        or (
            ["侦查", "图书馆使用", "心理学", "聆听", "急救"]
            if ruleset == "coc7e"
            else ["察觉", "调查", "游说", "奥秘", "宗教"]
        ),
        "estimated_turns": max(4, min(60, int(data.get("estimated_turns") or 12))),
        "start_room": start_room,
        "opening_narration": _as_text(data.get("opening_narration"), 1200)
        or f"你抵达《{module_title}》的入口，空气中有某种不安的预兆。调查开始了。",
        "opening_by_style": _opening_styles(data.get("opening_by_style")),
        "tone": _as_text(data.get("tone"), 120),
        "rooms": room_rows,
        "clues": clue_rows,
        "npcs": npcs,
        "companion_template": companion_template,
        "clocks": clocks,
        "endings": endings,
        "fallback_storylets": fallback_storylets,
        "core_clue_ids": core_ids[:3],
        "starting_inventory": [
            _as_dict(item)
            for item in _as_list(data.get("starting_inventory"))[:12]
            if _as_dict(item)
        ],
        "start_minute": max(0, min(1439, int(data.get("start_minute") or 1380))),
    }


# ---------------------------------------------------------------------------
# One-shot auto-patching (compiler only; the auditor never mutates)
# ---------------------------------------------------------------------------
def _fallback_clue_refs(storylets: list[dict[str, Any]]) -> set[str]:
    found: set[str] = set()

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, nested in value.items():
                if key in {
                    "clue_id", "reveals_clue_id", "reveal_clue_id",
                    "unlock_clue_id", "fallback_clue_id",
                } and isinstance(nested, str):
                    found.add(nested)
                elif isinstance(nested, (dict, list)):
                    walk(nested)
        elif isinstance(value, list):
            for nested in value:
                walk(nested)

    walk(storylets)
    return found


def _autopatch_blueprint(
    blueprint: ModuleBlueprint, audit: AuditReport
) -> dict[str, Any]:
    data = blueprint.model_dump(mode="python")
    rooms = data.get("rooms") or []
    room_ids = [str(room.get("room_id")) for room in rooms]
    start_room = str(data.get("start_room") or (room_ids[0] if room_ids else "room_1"))
    if start_room not in room_ids and room_ids:
        start_room = room_ids[0]
        data["start_room"] = start_room

    # Repair dangling records defensively.
    for room in rooms:
        room["exits"] = [
            exit_spec
            for exit_spec in _as_list(room.get("exits"))
            if str(_as_dict(exit_spec).get("to_room_id")) in room_ids
        ]
    for npc in data.get("npcs") or []:
        if str(npc.get("room_id")) not in room_ids and room_ids:
            npc["room_id"] = start_room

    # Guarantee reachability by adding direct unlocked exits from the start.
    if not audit.reachable_ok:
        start_room_data = next(
            (room for room in rooms if str(room.get("room_id")) == start_room),
            rooms[0] if rooms else {},
        )
        existing = {
            str(_as_dict(exit_spec).get("to_room_id"))
            for exit_spec in _as_list(start_room_data.get("exits"))
        }
        for room in rooms:
            room_id = str(room.get("room_id"))
            if room_id == start_room:
                continue
            if room_id not in existing:
                start_room_data.setdefault("exits", []).append(
                    {
                        "to_room_id": room_id,
                        "name": f"通往{room.get('name') or room_id}",
                        "locked": False,
                        "lock_key_item_id": None,
                        "lock_dc": None,
                        "description": "编译器补全的可达通道。",
                    }
                )
            reverse_targets = {
                str(_as_dict(exit_spec).get("to_room_id"))
                for exit_spec in _as_list(room.get("exits"))
            }
            if start_room not in reverse_targets:
                room.setdefault("exits", []).append(
                    {
                        "to_room_id": start_room,
                        "name": "返回入口",
                        "locked": False,
                        "lock_key_item_id": None,
                        "lock_dc": None,
                        "description": "编译器补全的可达通道。",
                    }
                )

    # Guarantee at least three clues.
    clues = data.get("clues") or []
    used_clue_ids = {str(clue.get("clue_id")) for clue in clues}
    while len(clues) < 3:
        index = len(clues) + 1
        clue_id = _unique_id(f"autopatch_clue_{index}", used_clue_ids, "autopatch_clue")
        sentence = _generated_clue(index, str(data.get("title") or "模组"))
        clues.append(
            {
                "clue_id": clue_id,
                "title": f"补全线索 {index}",
                "summary": sentence,
                "detail": sentence,
                "tier": "truth",
                "is_core": True,
                "room_id": start_room,
                "prerequisite_clue_ids": [],
                "required_items": [],
                "secret_keywords": _secret_tokens(
                    sentence, str(data.get("title") or "模组"), index
                ),
                "gm_only": True,
            }
        )
    data["clues"] = clues
    clue_ids = [str(clue.get("clue_id")) for clue in clues]
    clue_set = set(clue_ids)

    # Every unobtainable clue gets a fallback reveal (stall breaker safety net).
    storylets = data.get("fallback_storylets") or []
    referenced = _fallback_clue_refs([_as_dict(item) for item in storylets])
    for clue_id in clue_ids:
        if clue_id in referenced:
            continue
        storylets.append(
            {
                "id": f"autopatch_reveal_{clue_id}",
                "trigger": "stall_3_turns",
                "text": "一阵穿堂风翻动纸页，露出此前遗漏的记录。",
                "clue_id": clue_id,
            }
        )
        referenced.add(clue_id)
    if not storylets:
        storylets.append(
            {
                "id": "autopatch_pressure",
                "trigger": "clock_tick",
                "text": "远处传来逼近的脚步声。",
                "clue_id": None,
            }
        )
    data["fallback_storylets"] = storylets

    # Core truth: at least three truth clues, independent from each other.
    core_ids = [
        str(item) for item in _as_list(data.get("core_clue_ids")) if str(item) in clue_set
    ]
    if len(core_ids) < 3:
        chosen = [
            str(clue.get("clue_id"))
            for clue in clues
            if bool(clue.get("is_core")) or str(clue.get("tier") or "") == "truth"
        ]
        core_ids = _dedupe_ids(core_ids + chosen + clue_ids)[:3]
    core_set = set(core_ids)
    for clue in clues:
        if str(clue.get("clue_id")) in core_set:
            clue["is_core"] = True
            clue["tier"] = "truth"
        prerequisites = [
            str(item)
            for item in _as_list(clue.get("prerequisite_clue_ids"))
            if str(item) in clue_set
        ]
        clue["prerequisite_clue_ids"] = [
            item for item in prerequisites if item not in core_set
        ]
    data["core_clue_ids"] = core_ids

    # Clocks / endings.
    clocks = data.get("clocks") or []
    if not clocks:
        clocks = [
            {
                "clock_id": "crisis_clock",
                "title": "崩坏倒计时",
                "max_ticks": 6,
                "start_ticks": 0,
                "description": "编译器补全的危机时钟。",
                "on_full": "bad_end",
            }
        ]
    data["clocks"] = clocks
    clock_ids = {str(clock.get("clock_id")) for clock in clocks}
    endings = data.get("endings") or []
    used_ending_ids = {str(ending.get("ending_id")) for ending in endings}
    for ending in endings:
        ending["require_unlocked_clues"] = [
            str(item)
            for item in _as_list(ending.get("require_unlocked_clues"))
            if str(item) in clue_set
        ]
        if ending.get("require_clock_full") not in clock_ids:
            ending["require_clock_full"] = None
        if ending.get("kind") == "bad_end" and not (
            ending.get("hp_zero")
            or ending.get("san_zero")
            or ending.get("require_clock_full")
        ):
            ending["hp_zero"] = True
    have_kinds = {str(ending.get("kind")) for ending in endings}
    for kind in ("true_end", "normal_end", "bad_end"):
        if kind in have_kinds:
            continue
        fallback = _fallback_ending(
            kind, core_ids, next(iter(clock_ids), None), str(data.get("ruleset") or "dnd5e")
        )
        fallback["ending_id"] = _unique_id(
            str(fallback["ending_id"]), used_ending_ids, f"ending_{kind}"
        )
        endings.append(fallback)
    data["endings"] = endings

    if not data.get("fallback_storylets"):
        data["fallback_storylets"] = [
            {
                "id": "autopatch_pressure",
                "trigger": "clock_tick",
                "text": "远处传来逼近的脚步声。",
                "clue_id": core_ids[0] if core_ids else None,
            }
        ]
    return data


def _compile_failure(audit: AuditReport) -> ValueError:
    summary = "; ".join(audit.errors[:6]) or "unknown audit failure"
    return ValueError(
        "模组编译失败：静态可达性/线索/结局校验在自动修复后仍未通过（"
        + summary
        + "）。请补充更完整的房间、线索与结局结构后重试。"
    )


async def compile_module(
    data: bytes,
    filename: str,
    ruleset: str,
    title: str | None = None,
    llm: Any = None,
) -> tuple[ModuleBlueprint, AuditReport]:
    """Compile raw module bytes into an audited ModuleBlueprint."""
    normalized_ruleset = _normalize_ruleset(ruleset)
    if not normalized_ruleset:
        raise ValueError("ruleset 必须是 'coc7e' 或 'dnd5e'。")
    raw_text = extract_text(data, filename)

    blueprint: ModuleBlueprint | None = None
    llm_source = False
    if llm is not None and not bool(getattr(llm, "is_mock", False)):
        try:
            system_prompt, user_prompt = _compiler_prompts(
                raw_text, normalized_ruleset, title
            )
            result = llm.complete_json(
                system_prompt,
                user_prompt,
                task="compiler",
                context={
                    "raw_text": raw_text,
                    "ruleset": normalized_ruleset,
                    "title": title,
                },
            )
            if inspect.isawaitable(result):
                result = await result
            candidate = _sanitize_llm_blueprint(
                result, normalized_ruleset, title, raw_text
            )
            if candidate:
                blueprint = ModuleBlueprint.model_validate(candidate)
                llm_source = True
        except Exception:
            blueprint = None
            llm_source = False

    if blueprint is None:
        blueprint = _deterministic_blueprint(
            raw_text, filename, normalized_ruleset, title
        )

    audit = audit_blueprint(blueprint)
    if audit.ok:
        return blueprint, audit

    # Single automatic repair pass using the static audit feedback.
    try:
        patched = _autopatch_blueprint(blueprint, audit)
        patched_blueprint = ModuleBlueprint.model_validate(patched)
        patched_audit = audit_blueprint(patched_blueprint)
    except Exception:
        patched_blueprint = None
        patched_audit = None
    if patched_blueprint is not None and patched_audit is not None and patched_audit.ok:
        return patched_blueprint, patched_audit

    # If an LLM produced an irreparable structure, deterministic parsing is the
    # documented fallback.  It is itself auto-patched once above.
    if llm_source:
        fallback = _deterministic_blueprint(
            raw_text, filename, normalized_ruleset, title
        )
        fallback_audit = audit_blueprint(fallback)
        if fallback_audit.ok:
            return fallback, fallback_audit
        try:
            repaired = ModuleBlueprint.model_validate(
                _autopatch_blueprint(fallback, fallback_audit)
            )
            repaired_audit = audit_blueprint(repaired)
            if repaired_audit.ok:
                return repaired, repaired_audit
            fallback_audit = repaired_audit
        except Exception:
            pass
        raise _compile_failure(fallback_audit)

    raise _compile_failure(patched_audit or audit)


def public_preview(module: Any, audit: AuditReport | None = None) -> dict[str, Any]:
    """Sanitized import response: no raw text, truth, clues or NPC secrets."""
    data = module if isinstance(module, dict) else _as_dict(module)
    preview: dict[str, Any] = {
        "id": data.get("id"),
        "title": data.get("title"),
        "ruleset": data.get("ruleset"),
        "teaser": data.get("teaser", ""),
        "recommended_skills": _string_list(data.get("recommended_skills"), 12),
        "estimated_turns": data.get("estimated_turns", 12),
    }
    if audit is not None:
        preview["audit_summary"] = {
            "rooms_count": audit.rooms_count,
            "clues_count": audit.clues_count,
            "reachable_ok": audit.reachable_ok,
            "warnings": list(audit.warnings),
        }
    return preview


sanitize_public_preview = public_preview
