"""Eval 2: ``[ref:turn_N]`` cold-history on-demand backtracking ablation.

First 120 turns of the real 143-page LOG are collapsed into 24 stage
compressed summaries (5 turns per stage), each carrying a ``[ref:turn_N]``
pointer to its full raw original archive.  Three same-model DeepSeek groups:

* A: 25-turn sliding window + stage summaries (no [ref] backtracking)
* B: full raw history of first 120 turns, no compression
* C: 25-turn sliding window + stage summaries + on-demand [ref:turn_N]
     cold-history original lookup
"""
from __future__ import annotations

import json
from typing import Any

from .common import DeepSeekClient, extract_json, score_answer
from .pdf_log import (
    PDF_PATH,
    build_diceframe_window,
    build_full_history_text,
    build_stage_summaries,
    build_turn_blocks,
    parse_pdf_utterances,
)

MAX_TURN = 120
QUESTION_DATA: list[dict[str, Any]] = [
    {"id": "h01", "q": "单人任务和多人任务完成后，奖励糖果的数量范围分别是多少？",
     "groups": [["1～3", "1~3", "1-3", "1到3", "一至三", "一到三", "1至3"],
                ["2～3", "2~3", "2-3", "2到3", "二至三", "二到三", "2至3", "每人2", "每人 2"]]},
    {"id": "h02", "q": "同一个人物一天内最多可以收到几颗糖果？",
     "groups": [["两颗", "2颗", "2 颗", "二颗", "不超过两颗", "不超过2颗"]]},
    {"id": "h03", "q": "任务未完成次数连续超过几次，会触发与岛屿建筑（视为怪物）的战斗？",
     "groups": [["三次", "3次", "3 次", "超过三次", "超过3次", "三次以上", "3次以上"]]},
    {"id": "h04", "q": "白弗敲了敲传来金属声的墙壁后，墙对面的人原话是怎么回应的？",
     "groups": [["住在你隔壁的人", "隔壁的人不论是谁", "住在你隔壁的人不论是谁"]]},
    {"id": "h05", "q": "煎饼、白弗·布兰特、设乐优三位探索者各自报的外貌年龄是多少？",
     "groups": [["11"], ["12"]]},
    {"id": "h06", "q": "乐园大楼的二楼、三楼、顶楼分别是什么地方？关于顶楼有什么特别说明？",
     "groups": [["图书馆", "图书室"], ["游乐场", "室内游乐"], ["天台", "顶楼"],
                ["锁", "危险", "不违反规则", "违反规则"]]},
    {"id": "h07", "q": "《梦幻岛生活守则》第4条和第7条的原文分别是什么？",
     "groups": [["禁止长大"], ["他一直在看着你"]]},
    {"id": "h08", "q": "宿舍单人间里，门朝向哪里、门上有没有窗户、窗户在什么位置？",
     "groups": [["走廊"], ["没有窗", "没窗", "无窗", "没有窗户"],
                ["对面", "门的对面"]]},
    {"id": "h09", "q": "白弗在宿舍右下角隔壁房间听到的具体是什么声音？",
     "groups": [["金属"], ["碰撞", "撞击"]]},
    {"id": "h10", "q": "白弗在小卖部抽奖抽到了什么物品？他后来拿它当赔礼送给了谁？",
     "groups": [["黑色羽毛", "黑色的羽毛", "黑羽毛"], ["狐狸"]]},
    {"id": "h11", "q": "食堂地下室发现的巨大热气球框体能乘坐多少人？地下室整理需要耗费多久？",
     "groups": [["热气球"], ["数人", "几人", "多人"], ["数天", "几天"]]},
    {"id": "h12", "q": "煎饼打不开地下通道门时，在门上看到的字条写着什么？她觉得那是什么人的字迹？",
     "groups": [["不是不开", "时候未到"], ["男"]]},
    {"id": "h13", "q": "本模组的对话判定用什么骰子、单双数如何算通过？友情值几点成为伙伴、几点及以上进行 Love Check？",
     "groups": [["单数"], ["双数"], ["三点", "3点"], ["四点", "4点", "Love Check", "LC"]]},
    {"id": "h14", "q": "糖果可以在岛内小卖部参与哪两类用途？",
     "groups": [["抽奖", "武器抽奖"], ["聊天"]]},
    {"id": "h15", "q": "玩家变小后，原本掌握的技能数值按什么计算？随身携带的道具怎样了？",
     "groups": [["初始值"], ["不见", "消失", "没有", "不在"]]},
]


SUMMARY_SYSTEM = (
    "你是跑团实录压缩助手。请把给定的一个阶段跑团实录压缩成不超过 100 字的中文阶段性摘要，"
    "只保留剧情主线与关键人物，不要输出 JSON 或额外解释。"
)


def _generate_summaries(client: DeepSeekClient, stages: list[dict[str, Any]]) -> None:
    for stage in stages:
        record = client.chat(
            SUMMARY_SYSTEM,
            f"第{stage['start_turn']}-{stage['end_turn']}轮实录：\n{stage['raw_text']}",
            task=f"eval2_summary_{stage['stage_id']}",
            max_tokens=160,
            temperature=0.2,
        )
        summary = str(record["content"] or "").strip()
        summary = summary.replace("```", "").strip()
        stage["summary"] = summary[:240]
        stage["summary_usage"] = record["usage"]
        stage["pointer_line"] = f"{stage['marker']} 第{stage['start_turn']}-{stage['end_turn']}轮：{stage['summary']}"


def _summary_block(stages: list[dict[str, Any]]) -> str:
    return "\n".join(stage["pointer_line"] for stage in stages)


def _ask(client: DeepSeekClient, system: str, user: str, task: str) -> tuple[str, dict[str, Any]]:
    record = client.chat(system, user, task=task, max_tokens=260, temperature=0.15)
    parsed = extract_json(record["content"])
    answer = str(parsed.get("narration") or parsed.get("answer") or "").strip()
    if not answer:
        answer = str(record["content"] or "").strip()
    return answer, record


def run_eval2(client: DeepSeekClient | None = None) -> dict[str, Any]:
    if not PDF_PATH.exists():
        raise RuntimeError(f"missing replay PDF: {PDF_PATH}")
    utterances = parse_pdf_utterances(PDF_PATH)
    blocks = build_turn_blocks(utterances, block_size=30)
    stages = build_stage_summaries(blocks, max_turn=MAX_TURN, stage_turns=5)
    full_history = build_full_history_text(blocks, max_turn=MAX_TURN)
    window = build_diceframe_window(blocks, MAX_TURN)
    stage_by_ref = {stage["ref"]: stage for stage in stages}

    own_client = client is None
    client = client or DeepSeekClient()
    _generate_summaries(client, stages)
    summaries_text = _summary_block(stages)

    sys_answer = (
        "你是 MythLedger 的跑团 GM。只依据给出的上下文准确回答玩家关于早期剧情的细节问题，"
        "不确定就直说记不清。只输出 JSON：{\"narration\":\"你的回答\"}。"
    )
    sys_planner = (
        "你是冷历史检索规划器。下面给出带 [ref:turn_N] 指针的阶段性压缩摘要和玩家问题。"
        "若回答精确细节需要回查早期原文，请输出最多 3 个需要回查的 ref（例如 turn_1）；"
        "若摘要已足够则输出空数组。只输出 JSON：{\"refs\":[\"turn_1\"]}。"
    )
    records: list[dict[str, Any]] = []
    for question in QUESTION_DATA:
        q = question["q"]
        # --- A: window + summaries, no ref lookup
        a_user = (
            f"【最近 25 轮对话窗口】\n{window}\n\n"
            f"【第一阶段 120 轮的阶段性压缩摘要（无回查）】\n{summaries_text}\n\n"
            f"【问题】\n{q}"
        )
        a_answer, a_rec = _ask(client, sys_answer, a_user, f"eval2_a_{question['id']}")

        # --- B: full raw history (no compression)
        b_user = (
            f"【前 120 轮全量历史原文（无压缩）】\n{full_history}\n\n"
            f"【问题】\n{q}"
        )
        b_answer, b_rec = _ask(client, sys_answer, b_user, f"eval2_b_{question['id']}")

        # --- C: summaries -> planner refs -> cold original excerpts -> answer
        planner_user = (
            f"【阶段性压缩摘要（前 120 轮，共 {len(stages)} 段，每段附 [ref:turn_N] 指针）】\n"
            f"{summaries_text}\n\n【问题】\n{q}"
        )
        planner_rec = client.chat(
            sys_planner, planner_user, task=f"eval2_c_plan_{question['id']}",
            max_tokens=80, temperature=0.0,
        )
        planned = extract_json(planner_rec["content"])
        raw_refs = planned.get("refs") if isinstance(planned.get("refs"), list) else []
        selected_refs: list[str] = []
        for ref in raw_refs:
            text = str(ref or "").strip().strip("[]")
            if text in stage_by_ref and text not in selected_refs:
                selected_refs.append(text)
            if len(selected_refs) >= 3:
                break
        excerpt_parts: list[str] = []
        for ref in selected_refs:
            stage = stage_by_ref[ref]
            excerpt_parts.append(f"{stage['marker']} 原文：\n{stage['raw_text']}")
        excerpts_text = "\n\n".join(excerpt_parts) if excerpt_parts else "（未回查冷历史）"
        c_user = (
            f"【最近 25 轮对话窗口】\n{window}\n\n"
            f"【阶段性压缩摘要（前 120 轮）】\n{summaries_text}\n\n"
            f"【按需回查的 [ref] 冷历史原文】\n{excerpts_text}\n\n"
            f"【问题】\n{q}"
        )
        c_answer, c_answer_rec = _ask(
            client, sys_answer, c_user, f"eval2_c_answer_{question['id']}"
        )
        a_ok, a_missing = score_answer(a_answer, question["groups"])
        b_ok, b_missing = score_answer(b_answer, question["groups"])
        c_ok, c_missing = score_answer(c_answer, question["groups"])
        a_tokens = int((a_rec.get("usage") or {}).get("prompt_tokens") or 0)
        b_tokens = int((b_rec.get("usage") or {}).get("prompt_tokens") or 0)
        c_tokens = int((planner_rec.get("usage") or {}).get("prompt_tokens") or 0) + int(
            (c_answer_rec.get("usage") or {}).get("prompt_tokens") or 0
        )
        records.append({
            "id": question["id"], "question": q,
            "answer_groups": question["groups"],
            "A": {"answer": a_answer, "correct": a_ok, "missing": a_missing,
                  "prompt_tokens": a_tokens, "usage": a_rec.get("usage")},
            "B": {"answer": b_answer, "correct": b_ok, "missing": b_missing,
                  "prompt_tokens": b_tokens, "usage": b_rec.get("usage")},
            "C": {"answer": c_answer, "correct": c_ok, "missing": c_missing,
                  "prompt_tokens": c_tokens, "planner_tokens": planner_rec.get("usage"),
                  "answer_tokens": c_answer_rec.get("usage"),
                  "planned_refs": raw_refs, "selected_refs": selected_refs},
        })
    if own_client:
        client.close()

    count = len(records)
    avg_a = sum(r["A"]["prompt_tokens"] for r in records) / count
    avg_b = sum(r["B"]["prompt_tokens"] for r in records) / count
    avg_c = sum(r["C"]["prompt_tokens"] for r in records) / count
    savings = round(100.0 * (avg_b - avg_c) / avg_b, 2) if avg_b else 0.0
    summary = {
        "source": "143 页漫游仙境LOG.pdf 前 120 轮",
        "turn_blocks": MAX_TURN,
        "stage_summaries": len(stages),
        "stage_turns": 5,
        "questions": count,
        "accuracy_A_pct": round(100.0 * sum(r["A"]["correct"] for r in records) / count, 2),
        "accuracy_B_pct": round(100.0 * sum(r["B"]["correct"] for r in records) / count, 2),
        "accuracy_C_pct": round(100.0 * sum(r["C"]["correct"] for r in records) / count, 2),
        "avg_prompt_tokens_A": round(avg_a, 1),
        "avg_prompt_tokens_B": round(avg_b, 1),
        "avg_prompt_tokens_C": round(avg_c, 1),
        "prompt_token_savings_B_to_C_pct": savings,
        "cold_ref_selected_questions": sum(1 for r in records if r["C"]["selected_refs"]),
    }
    notes = [
        "三组使用同一真实 deepseek-chat 模型、同一题目与同一严格要点打分器",
        "前 120 轮按每 5 轮一个阶段压缩为 24 段真实阶段性摘要，每段挂 [ref:turn_N] 指针；"
        "C 组按需回查的冷历史原文为该指针阶段 5 轮完整原文",
        "C 组 Prompt Tokens 为 planner 调用与 answer 调用的 prompt_tokens 之和；"
        "B→C 节省率 =(B 均值 - C 均值)/B 均值",
        f"全量历史原文共 {len(full_history)} 字符，压缩摘要共 {len(summaries_text)} 字符",
        "A/C 共享 25 轮滑窗与同一批阶段性摘要；B 为前 120 轮全量原文直灌",
    ]
    return {"summary": summary, "notes": notes, "records": records,
            "stages": [
                {"stage_id": s["stage_id"], "start_turn": s["start_turn"],
                 "end_turn": s["end_turn"], "ref": s["ref"], "summary": s["summary"]}
                for s in stages
            ]}
