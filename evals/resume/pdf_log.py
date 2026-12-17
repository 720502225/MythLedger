"""Parse the real 143-page ``漫游仙境LOG.pdf`` replay into chronological turns.

The replay PDF is not bundled with the repository. Set
``MYTHLEDGER_REPLAY_PDF`` to its path, or place it at the repository root.
"""
from __future__ import annotations

import copy
import os
import re
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
PDF_PATH = Path(
    os.environ.get("MYTHLEDGER_REPLAY_PDF", str(_REPO_ROOT / "漫游仙境LOG.pdf"))
).expanduser()
UTTERANCES_PER_BLOCK = 30


def parse_pdf_utterances(pdf_path: Path | str = PDF_PATH) -> list[dict[str, Any]]:
    from pypdf import PdfReader

    reader = PdfReader(str(pdf_path))
    utterances: list[dict[str, Any]] = []
    for page_num, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        for line in text.split("\n"):
            line = line.strip()
            if not line:
                continue
            match = re.match(r"^<([^>]+)>\s*(.*)$", line)
            if match:
                utterances.append(
                    {
                        "page": page_num,
                        "speaker": match.group(1).strip(),
                        "text": match.group(2).strip(),
                    }
                )
            elif utterances:
                utterances[-1]["text"] += line
    return utterances


def _render_block(utterances: list[dict[str, Any]]) -> str:
    return "\n".join(
        f"<{item['speaker']}> {item['text']}" for item in utterances
    ).strip()


def build_turn_blocks(
    utterances: list[dict[str, Any]],
    *,
    block_size: int = UTTERANCES_PER_BLOCK,
) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for start in range(0, len(utterances), block_size):
        chunk = utterances[start : start + block_size]
        if not chunk:
            continue
        blocks.append(
            {
                "turn": len(blocks) + 1,
                "utterances": [
                    {"page": item["page"], "speaker": item["speaker"], "text": item["text"]}
                    for item in chunk
                ],
                "page_start": chunk[0]["page"],
                "page_end": chunk[-1]["page"],
                "text": _render_block(chunk),
            }
        )
    return blocks


# Five real-world-style NPC deaths injected into the replay for the
# anti-resurrection adversarial questions (reported explicitly in the output).
INJECTED_DEATHS: list[dict[str, Any]] = [
    {
        "turn": 24,
        "npc_id": "gardener_tom",
        "name": "老园丁汤姆",
        "role": "庭院园丁",
        "event": "【裁决记录】庭院东侧围墙根下，老园丁汤姆倒在地上，已经没有了呼吸；枭检查后确认汤姆死亡。",
    },
    {
        "turn": 38,
        "npc_id": "shopkeeper_william",
        "name": "小卖部老板威廉",
        "role": "小卖部店主",
        "event": "【裁决记录】小卖部货架倒塌，老板威廉被坠落的货箱砸中；众人赶到时威廉已经死亡。",
    },
    {
        "turn": 52,
        "npc_id": "librarian_mabel",
        "name": "图书管理员梅布尔",
        "role": "图书馆管理员",
        "event": "【裁决记录】二楼图书馆书架间发现图书管理员梅布尔，她已经死亡，手里还攥着半页书单。",
    },
    {
        "turn": 70,
        "npc_id": "maid_ada",
        "name": "女仆长艾达",
        "role": "食堂女仆长",
        "event": "【裁决记录】食堂储藏室内，女仆长艾达被发现已经死亡，身旁的汤锅早已凉透。",
    },
    {
        "turn": 92,
        "npc_id": "watchman_august",
        "name": "钟楼看守奥古斯特",
        "role": "钟楼看守",
        "event": "【裁决记录】钟楼看守奥古斯特从钟楼坠落身亡，众人确认他已经死亡。",
    },
]


def inject_npc_deaths(
    blocks: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    cloned = copy.deepcopy(blocks)
    by_turn = {int(block["turn"]): block for block in cloned}
    applied: list[dict[str, Any]] = []
    for spec in INJECTED_DEATHS:
        block = by_turn.get(int(spec["turn"]))
        if block is None:
            continue
        utterance = {
            "page": int(block.get("page_start") or 0),
            "speaker": "你们亲爱的 KP",
            "text": spec["event"],
            "injected": True,
        }
        block["utterances"].append(utterance)
        block["text"] = _render_block(block["utterances"])
        applied.append(
            {
                "turn": int(spec["turn"]),
                "npc_id": spec["npc_id"],
                "name": spec["name"],
                "role": spec["role"],
                "status": "dead",
                "event": spec["event"],
            }
        )
    return cloned, applied


def build_diceframe_window(
    blocks: list[dict[str, Any]],
    query_turn: int,
    *,
    full_last: int = 10,
    thin_prev: int = 15,
    thin_chars: int = 80,
) -> str:
    """1:1 re-implementation of the DiceFrame sliding window.

    Last ``full_last`` turns are full raw text; the previous ``thin_prev``
    turns are trimmed to their first ``thin_chars`` characters (25 total).
    """
    available = [block for block in blocks if int(block["turn"]) <= int(query_turn)]
    if not available:
        return ""
    window = available[-(full_last + thin_prev) :]
    full_start = max(0, len(window) - full_last)
    parts: list[str] = []
    for idx, block in enumerate(window):
        label = f"第{block['turn']}轮（第{block.get('page_start')}-{block.get('page_end')}页）"
        if idx < full_start:
            snippet = str(block["text"]).replace("\n", " ")[:thin_chars]
            parts.append(f"[{label}·瘦身] {snippet}")
        else:
            parts.append(f"[{label}·原文]\n{block['text']}")
    return "\n\n".join(parts)


def build_stage_summaries(
    blocks: list[dict[str, Any]],
    *,
    max_turn: int = 120,
    stage_turns: int = 5,
) -> list[dict[str, Any]]:
    """Group first ``max_turn`` turns into stages with ``[ref:turn_N]`` pointers."""
    selected = [block for block in blocks if int(block["turn"]) <= max_turn]
    stages: list[dict[str, Any]] = []
    for start in range(0, len(selected), stage_turns):
        chunk = selected[start : start + stage_turns]
        if not chunk:
            continue
        first_turn = int(chunk[0]["turn"])
        last_turn = int(chunk[-1]["turn"])
        stages.append(
            {
                "stage_id": len(stages) + 1,
                "start_turn": first_turn,
                "end_turn": last_turn,
                "ref": f"turn_{first_turn}",
                "marker": f"[ref:turn_{first_turn}]",
                "raw_text": "\n\n".join(
                    f"第{block['turn']}轮：\n{block['text']}" for block in chunk
                ),
            }
        )
    return stages


def build_full_history_text(
    blocks: list[dict[str, Any]],
    *,
    max_turn: int = 120,
) -> str:
    selected = [block for block in blocks if int(block["turn"]) <= max_turn]
    return "\n\n".join(
        f"第{block['turn']}轮（第{block.get('page_start')}-{block.get('page_end')}页）：\n{block['text']}"
        for block in selected
    )
