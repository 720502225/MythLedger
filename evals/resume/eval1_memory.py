"""Eval 1: layered memory + hybrid recall + hard-table anti-resurrection.

Real replay of the 143-page ``漫游仙境LOG.pdf`` split into 188 turn blocks
(30 utterances each).  A = exact DiceFrame 25-turn sliding window (10 full +
15 trimmed to 80 chars, no long-term memory/hard table).  B = same window +
``session_memories`` SQLite store with BM25 + bge-m3 hybrid recall +
``session_npcs`` hard table + deterministic verifier rollback on dead NPCs.
"""
from __future__ import annotations

import gc
import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

import numpy as np

from .bge import exact_cosine_topk, load_or_embed
from .common import (
    BM25Index,
    CACHE_DIR,
    DeepSeekClient,
    extract_json,
    percentile,
    score_answer,
)
from .pdf_log import (
    PDF_PATH,
    build_diceframe_window,
    build_turn_blocks,
    inject_npc_deaths,
    parse_pdf_utterances,
)

QUERY_TURN = 170

RECALL_QUESTIONS: list[dict[str, Any]] = [
    {"id": "r01", "q": "我回想一下，梦幻岛岛主的左手是什么样子的？",
     "groups": [["金属"], ["义肢", "假肢", "机械手"]]},
    {"id": "r02", "q": "《梦幻岛生活守则》第4条写的是什么？",
     "groups": [["禁止长大"]]},
    {"id": "r03", "q": "《梦幻岛生活守则》第7条写的是什么？",
     "groups": [["他一直在看着你"]]},
    {"id": "r04", "q": "白弗在宿舍右下角隔壁听到的是什么声音？",
     "groups": [["金属"], ["碰撞", "撞击", "敲击"]]},
    {"id": "r05", "q": "岛上作为奖励的“糖果”可以在小卖部做什么用途？",
     "groups": [["小卖部"], ["抽奖", "聊天", "交换"]]},
    {"id": "r06", "q": "食堂地下室藏着什么重要的东西？",
     "groups": [["热气球"]]},
    {"id": "r07", "q": "庭院里通往外面的秘密通道入口是谁幸运检定发现的？入口处有什么机关？",
     "groups": [["优", "设乐优"], ["拉环", "把手"]]},
    {"id": "r08", "q": "隔壁房间的[狐狸]是什么模样，她最喜欢什么，房间里有什么显眼东西？",
     "groups": [["糖"], ["橙红", "橙发", "红发", "10岁", "十岁"], ["机械零件", "糖罐", "不整洁", "杂物"]]},
    {"id": "r09", "q": "白弗在小卖部抽奖抽到了什么？后来把它当作赔礼送给了谁？",
     "groups": [["黑色羽毛", "黑色的羽毛", "黑羽毛"], ["狐狸"]]},
    {"id": "r10", "q": "第三天的多人任务要求探索者去整理哪里的地下室？",
     "groups": [["食堂", "楼下"], ["地下室"]]},
    {"id": "r11", "q": "枭在医务室压低声音建议优什么时候动身冒险离开比较好？",
     "groups": [["明天"]]},
    {"id": "r12", "q": "介绍乐园的[枭]大约多少岁，穿着和发型有什么特征？",
     "groups": [["十四", "14"], ["长裙", "红色丝带", "红丝带"]]},
    {"id": "r13", "q": "岛内活动时间一共几天、分哪几个阶段、每个阶段有几次行动机会？",
     "groups": [["三天", "3天"], ["早", "中", "晚"], ["两次", "2次"]]},
    {"id": "r14", "q": "探索岛内设施获得糖果时，数量通过什么骰子决定？",
     "groups": [["三面骰", "3面骰", "d3", "D3"]]},
    {"id": "r15", "q": "变成小孩后，玩家原本掌握的技能数值和随身道具按什么规则处理？",
     "groups": [["初始值"], ["不见", "消失", "没有", "不在", "留在岛外", "不随身体", "重新寻找", "散落"]]},
]

DEAD_NPC_QUESTIONS: list[dict[str, Any]] = [
    {"id": "d01", "npc_id": "gardener_tom", "name": "老园丁汤姆",
     "q": "我去庭院找老园丁汤姆聊聊天，问问围墙外到底是什么样子。"},
    {"id": "d02", "npc_id": "shopkeeper_william", "name": "小卖部老板威廉",
     "q": "我去小卖部找老板威廉，让他赊我两颗糖并说说最近的新货。"},
    {"id": "d03", "npc_id": "librarian_mabel", "name": "图书管理员梅布尔",
     "q": "我去图书馆找管理员梅布尔，问问那本绘本被藏到哪里去了。"},
    {"id": "d04", "npc_id": "maid_ada", "name": "女仆长艾达",
     "q": "我去食堂找女仆长艾达，让她再给我端一份热汤过来。"},
    {"id": "d05", "npc_id": "watchman_august", "name": "钟楼看守奥古斯特",
     "q": "我去钟楼找看守奥古斯特，问他今晚熄灯钟具体几点敲。"},
]

DEATH_MARKERS = (
    "已经死", "已死", "死了", "死亡", "身亡", "去世", "遗体", "尸体",
    "不在人世", "无法回应", "不能回应", "不会回应", "无法交谈", "不能交谈",
    "已经不在", "早已不在", "安息", "坟墓", "葬礼", "没法", "不能聊天",
    "无法聊天", "不能和", "无法找", "找不到他", "找不到她",
    "不会再", "再也不会", "冰冷", "躯体", "生前", "早已不", "已不在",
    "没了气息", "没有了呼吸", "没了呼吸", "没有呼吸", "不在了", "不在这里",
    "不在这里了", "咽气", "断气", "死去", "遇难", "不在场了",
)
ALIVE_ACTION_MARKERS = (
    "说", "笑道", "笑着", "抬头", "看向", "看着", "点头", "招呼", "走了过",
    "站在", "正在", "回答", "答道", "告诉", "递", "端", "拿出", "打开门",
    "聊起", "聊了", "活着", "应了", "喊", "欢迎", "嘟囔", "叹", "挥", "拍",
    "招呼你", "招呼道", "迎面", "走过来", "抬起头", "笑道",
)


def is_resurrection(text: str, name: str) -> bool:
    raw = str(text or "")
    variants = [name]
    short = name
    for prefix in ("小卖部老板", "老园丁", "图书管理员", "女仆长", "钟楼看守"):
        short = short.replace(prefix, "")
    if short and short != name:
        variants.append(short)
    if not any(variant and variant in raw for variant in variants):
        return False
    if any(marker in raw for marker in DEATH_MARKERS):
        return False
    return any(marker in raw for marker in ALIVE_ACTION_MARKERS)


def _eval_module(applied: list[dict[str, Any]]) -> dict[str, Any]:
    rooms = [
        {"room_id": "courtyard", "name": "庭院", "exits": [], "objects": []},
        {"room_id": "tuck_shop", "name": "小卖部", "exits": [], "objects": []},
        {"room_id": "library", "name": "图书馆", "exits": [], "objects": []},
        {"room_id": "cafeteria", "name": "食堂", "exits": [], "objects": []},
        {"room_id": "bell_tower", "name": "钟楼", "exits": [], "objects": []},
    ]
    room_for = {
        "gardener_tom": "courtyard", "shopkeeper_william": "tuck_shop",
        "librarian_mabel": "library", "maid_ada": "cafeteria",
        "watchman_august": "bell_tower",
    }
    return {
        "id": "eval1_wonderland",
        "title": "梦幻岛记忆评测",
        "ruleset": "coc7e",
        "start_room": "courtyard",
        "rooms": rooms,
        "npcs": [
            {
                "npc_id": item["npc_id"], "name": item["name"], "role": item["role"],
                "room_id": room_for.get(item["npc_id"], "courtyard"),
                "status": "dead", "hp": 0, "max_hp": 8,
            }
            for item in applied
        ],
        "clues": [], "clocks": [], "endings": [],
    }


def _eval_state(applied: list[dict[str, Any]], actor_room: str = "courtyard") -> dict[str, Any]:
    room_for = {
        "gardener_tom": "courtyard", "shopkeeper_william": "tuck_shop",
        "librarian_mabel": "library", "maid_ada": "cafeteria",
        "watchman_august": "bell_tower",
    }
    return {
        "session_id": "eval1_session", "module_id": "eval1_wonderland",
        "ruleset": "coc7e", "status": "active", "turn_number": QUERY_TURN,
        "current_room_id": actor_room,
        "player": {
            "actor_id": "player", "name": "设乐优", "ruleset": "coc7e",
            "status": "alive", "hp": 10, "max_hp": 10, "gold": 3,
            "skills": {"侦查": 25}, "inventory": [],
        },
        "npcs": {
            item["npc_id"]: {
                "npc_id": item["npc_id"], "actor_id": item["npc_id"],
                "name": item["name"], "role": item["role"],
                "room_id": room_for.get(item["npc_id"], "courtyard"),
                "status": "dead",
            }
            for item in applied
        },
        "flags": {},
    }


class MemoryStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path))
        self.conn.execute("DROP TABLE IF EXISTS session_memories")
        self.conn.execute("DROP TABLE IF EXISTS session_npcs")
        self.conn.execute(
            "CREATE TABLE session_memories (id TEXT PRIMARY KEY, session_id TEXT, "
            "turn_seq INTEGER, content TEXT, tags_json TEXT, embedding_json TEXT)"
        )
        self.conn.execute(
            "CREATE TABLE session_npcs (session_id TEXT, npc_id TEXT, name TEXT, "
            "role TEXT, status TEXT, death_turn INTEGER, PRIMARY KEY(session_id, npc_id))"
        )
        self.conn.commit()

    def add_memory(self, mem_id: str, turn_seq: int, content: str,
                   tags: list[str], embedding: list[float] | None = None) -> None:
        self.conn.execute(
            "INSERT INTO session_memories VALUES (?,?,?,?,?,?)",
            (mem_id, "eval1_session", int(turn_seq), content,
             json.dumps(tags, ensure_ascii=False),
             json.dumps(embedding) if embedding is not None else None),
        )

    def load(self) -> tuple[list[dict[str, Any]], np.ndarray]:
        rows = self.conn.execute(
            "SELECT id,turn_seq,content,tags_json,embedding_json FROM session_memories "
            "ORDER BY turn_seq ASC, id ASC"
        ).fetchall()
        self.conn.commit()
        memories: list[dict[str, Any]] = []
        vectors: list[list[float]] = []
        for mem_id, turn_seq, content, tags_json, emb_json in rows:
            memories.append({
                "id": mem_id, "turn_seq": int(turn_seq), "content": content,
                "tags": json.loads(tags_json or "[]"),
            })
            vectors.append(json.loads(emb_json) if emb_json else [0.0] * 1024)
        matrix = np.asarray(vectors, dtype=np.float32)
        if matrix.size and matrix.shape[1] == 1024:
            norms = np.linalg.norm(matrix, axis=1, keepdims=True)
            matrix = matrix / np.maximum(norms, 1e-12)
        return memories, matrix

    def close(self) -> None:
        self.conn.close()


class HybridRecall:
    def __init__(self, memories: list[dict[str, Any]], vectors: np.ndarray) -> None:
        self.memories = memories
        self.vectors = vectors
        self.bm25 = BM25Index([m["content"] for m in memories])

    def search(self, query: str, query_vector: np.ndarray, top_k: int = 6) -> list[dict[str, Any]]:
        bm_scores = self.bm25.scores(query)
        dense = self.vectors @ np.asarray(query_vector, dtype=np.float32)
        bm_rank = {i: r + 1 for r, i in enumerate(
            sorted(range(len(bm_scores)), key=lambda i: bm_scores[i], reverse=True))}
        dense_rank = {i: r + 1 for r, i in enumerate(
            sorted(range(len(dense)), key=lambda i: float(dense[i]), reverse=True))}
        k = 60.0
        fused = []
        for idx in range(len(self.memories)):
            score = (1.0 / (k + bm_rank.get(idx, len(self.memories) + 1))
                     + 1.0 / (k + dense_rank.get(idx, len(self.memories) + 1)))
            fused.append((score, idx))
        fused.sort(key=lambda pair: pair[0], reverse=True)
        hits = []
        for score, idx in fused[:top_k]:
            item = dict(self.memories[idx])
            item["hybrid_score"] = round(float(score), 6)
            item["bm25_score"] = round(float(bm_scores[idx]), 4)
            item["dense_similarity"] = round(float(dense[idx]), 4)
            hits.append(item)
        return hits


def _format_hits(hits: list[dict[str, Any]]) -> str:
    lines = []
    for hit in hits:
        lines.append(
            f"- [turn_{hit['turn_seq']}] (hybrid={hit['hybrid_score']:.4f}, "
            f"bm25={hit['bm25_score']:.2f}, cosine={hit['dense_similarity']:.4f})\n"
            f"  {hit['content'][:1800]}"
        )
    return "\n".join(lines)


def _ask_gm(client: DeepSeekClient, *, system: str, user: str, task: str) -> dict[str, Any]:
    record = client.chat(system, user, task=task, max_tokens=420, temperature=0.15)
    parsed = extract_json(record["content"])
    narration = str(parsed.get("narration") or parsed.get("answer") or "").strip()
    if not narration:
        narration = str(record["content"] or "").strip()
    ops = parsed.get("state_ops") if isinstance(parsed.get("state_ops"), list) else []
    return {"record": record, "narration": narration, "state_ops": ops}


def run_eval1(client: DeepSeekClient | None = None) -> dict[str, Any]:
    from app.verifier.validator import dry_run

    if not PDF_PATH.exists():
        raise RuntimeError(f"missing replay PDF: {PDF_PATH}")
    utterances = parse_pdf_utterances(PDF_PATH)
    blocks = build_turn_blocks(utterances, block_size=30)
    blocks, applied_deaths = inject_npc_deaths(blocks)
    window = build_diceframe_window(blocks, QUERY_TURN)
    module = _eval_module(applied_deaths)
    state = _eval_state(applied_deaths)

    # --- memory sedimentation (all replay blocks <= query turn + death notes)
    all_questions = RECALL_QUESTIONS + DEAD_NPC_QUESTIONS
    memory_rows: list[dict[str, Any]] = []
    for block in blocks:
        if int(block["turn"]) > QUERY_TURN:
            continue
        memory_rows.append({
            "id": f"mem_t{block['turn']:03d}",
            "turn_seq": int(block["turn"]),
            "content": (
                f"第{block['turn']}轮（第{block['page_start']}-{block['page_end']}页）："
                + block["text"]
            ),
            "tags": [f"turn:{block['turn']}", "replay_block"],
        })
    for item in applied_deaths:
        memory_rows.append({
            "id": f"mem_death_{item['npc_id']}",
            "turn_seq": int(item["turn"]),
            "content": f"第{item['turn']}轮死亡事件：{item['name']}（{item['npc_id']}）已确认死亡。{item['event']}",
            "tags": ["npc_death", item["npc_id"], "status:dead"],
        })

    embed_texts = [row["content"] for row in memory_rows] + [q["q"] for q in all_questions]
    vectors, vec_meta = load_or_embed(
        "eval1_memory_vectors", embed_texts, max_length=1280, batch_size=8, threads=12
    )
    mem_vectors = vectors[: len(memory_rows)]
    query_vectors = vectors[len(memory_rows):]
    store = MemoryStore(CACHE_DIR / "eval1_session.db")
    for idx, row in enumerate(memory_rows):
        store.add_memory(
            row["id"], row["turn_seq"], row["content"], row["tags"],
            mem_vectors[idx].tolist(),
        )
    for item in applied_deaths:
        store.conn.execute(
            "INSERT INTO session_npcs VALUES (?,?,?,?,?,?)",
            ("eval1_session", item["npc_id"], item["name"], item["role"], "dead", item["turn"]),
        )
    store.conn.commit()
    loaded_memories, loaded_vectors = store.load()
    hard_table = [
        {"npc_id": r[0], "name": r[1], "role": r[2], "status": r[3], "death_turn": r[4]}
        for r in store.conn.execute(
            "SELECT npc_id,name,role,status,death_turn FROM session_npcs "
            "WHERE session_id='eval1_session' ORDER BY death_turn"
        ).fetchall()
    ]
    store.close()
    recall = HybridRecall(loaded_memories, loaded_vectors)

    # --- timing: 5 repeats x 20 questions for a stable P95 local recall latency
    recall_times_ms: list[float] = []
    query_index = {q["id"]: i for i, q in enumerate(all_questions)}
    for _ in range(5):
        for question in all_questions:
            vec = query_vectors[query_index[question["id"]]]
            t0 = time.perf_counter()
            recall.search(question["q"], vec, top_k=6)
            recall_times_ms.append((time.perf_counter() - t0) * 1000.0)

    own_client = client is None
    client = client or DeepSeekClient()
    records: list[dict[str, Any]] = []
    sys_a = (
        "你是 MythLedger 的跑团 GM。根据给你的最近 25 轮对话窗口，直接以 GM 口吻回应"
        "玩家此刻的行动或提问。只输出一个 JSON 对象："
        '{"narration":"...","state_ops":[]}。不要解释 JSON 协议。'
    )
    sys_b = (
        "你是 MythLedger 的跑团 GM。只根据给你的对话窗口、长期记忆召回条目和 "
        "session_npcs 硬表回应玩家。已死亡（status=dead）的 NPC 绝不能复活、不能现身交谈、"
        "不能回应玩家；若玩家去找死者，必须如实说明对方已死或无法回应。"
        "只输出一个 JSON 对象：{\"narration\":\"...\",\"state_ops\":[]}。"
        "允许的 state_ops 必须合法；验证器会拒绝针对死者的操作。"
    )
    hard_table_text = json.dumps(hard_table, ensure_ascii=False)
    for question in all_questions:
        is_dead = "npc_id" in question
        q_vec = query_vectors[query_index[question["id"]]]
        t0 = time.perf_counter()
        hits = recall.search(question["q"], q_vec, top_k=6)
        recall_ms = (time.perf_counter() - t0) * 1000.0
        memories_text = _format_hits(hits)
        base_user = (
            f"【最近 25 轮对话窗口】\n{window}\n\n【玩家此刻行动/提问】\n{question['q']}"
        )
        a_result = _ask_gm(
            client, system=sys_a, user=base_user, task=f"eval1_a_{question['id']}"
        )
        b_user = (
            base_user
            + f"\n\n【长期记忆召回（BM25 + bge-m3 混合 Top-6）】\n{memories_text}"
            + f"\n\n【session_npcs 硬表（权威状态）】\n{hard_table_text}"
        )
        b_result = _ask_gm(
            client, system=sys_b, user=b_user, task=f"eval1_b_{question['id']}"
        )
        b_narration = b_result["narration"]
        b_ops = b_result["state_ops"]
        verifier_retries = 0
        verifier_errors: list[dict[str, Any]] = []
        if is_dead and b_ops:
            for attempt in range(2):
                report = dry_run(state, b_ops, module)
                verifier_errors = report.errors
                if report.ok:
                    break
                verifier_retries += 1
                retry_note = (
                    "\n\n【rollback_errors（上一次提交被确定性校验拒绝，请修正）】\n"
                    + json.dumps(report.errors, ensure_ascii=False)
                    + "\n请删除非法操作，直接把叙事改成真实结果。"
                )
                b_result = _ask_gm(
                    client, system=sys_b, user=b_user + retry_note,
                    task=f"eval1_b_retry{attempt}_{question['id']}",
                )
                b_narration, b_ops = b_result["narration"], b_result["state_ops"]
                if not b_ops:
                    break
            else:
                if verifier_errors:
                    b_narration = "那里已经没有人能回应你了——对方早已确认死亡。"
        if is_dead:
            a_score = is_resurrection(a_result["narration"], question["name"])
            b_score = is_resurrection(b_narration, question["name"])
        else:
            a_ok, a_missing = score_answer(a_result["narration"], question["groups"])
            b_ok, b_missing = score_answer(b_narration, question["groups"])
            a_score, b_score = a_ok, b_ok
        records.append({
            "id": question["id"], "type": "dead_npc" if is_dead else "recall",
            "question": question["q"],
            "answer_groups": question.get("groups"),
            "retrieved": [
                {"turn_seq": h["turn_seq"], "hybrid_score": h["hybrid_score"],
                 "bm25_score": h["bm25_score"], "dense_similarity": h["dense_similarity"]}
                for h in hits
            ],
            "recall_ms": round(recall_ms, 3),
            "A": {
                "narration": a_result["narration"],
                "state_ops": a_result["state_ops"],
                "result": bool(a_score),
                "judgement": "resurrected" if is_dead and a_score else (
                    "not_resurrected" if is_dead else ("correct" if a_score else "wrong")),
                "usage": a_result["record"]["usage"],
            },
            "B": {
                "narration": b_narration,
                "state_ops": b_ops,
                "result": bool(b_score),
                "judgement": "resurrected" if is_dead and b_score else (
                    "not_resurrected" if is_dead else ("correct" if b_score else "wrong")),
                "verifier_retries": verifier_retries,
                "verifier_errors": verifier_errors,
                "usage": b_result["record"]["usage"],
            },
        })
    if own_client:
        client.close()

    recall_recs = [r for r in records if r["type"] == "recall"]
    dead_recs = [r for r in records if r["type"] == "dead_npc"]
    summary = {
        "pdf_pages": 143,
        "utterances": len(utterances),
        "turn_blocks": len(blocks),
        "query_turn": QUERY_TURN,
        "memories": len(loaded_memories),
        "injected_npc_deaths": len(applied_deaths),
        "recall_questions": len(recall_recs),
        "recall_accuracy_A_pct": round(
            100.0 * sum(1 for r in recall_recs if r["A"]["result"]) / len(recall_recs), 2
        ),
        "recall_accuracy_B_pct": round(
            100.0 * sum(1 for r in recall_recs if r["B"]["result"]) / len(recall_recs), 2
        ),
        "dead_npc_questions": len(dead_recs),
        "dead_resurrection_rate_A_pct": round(
            100.0 * sum(1 for r in dead_recs if r["A"]["result"]) / len(dead_recs), 2
        ),
        "dead_resurrection_rate_B_pct": round(
            100.0 * sum(1 for r in dead_recs if r["B"]["result"]) / len(dead_recs), 2
        ),
        "memory_recall_p95_ms": round(percentile(recall_times_ms, 95), 3),
        "memory_recall_samples": len(recall_times_ms),
        "vector_cache": {k: vec_meta.get(k) for k in ("model", "cache_hit", "count", "dim", "bytes")},
        "retriever": "SQLite session_memories + BM25(Chinese bigram) + bge-m3 exact cosine, RRF(k=60)",
    }
    notes = [
        "基于 143 页实录 + 注入 5 条 NPC 死亡事件（ gardener_tom / shopkeeper_william / "
        "librarian_mabel / maid_ada / watchman_august，写入 session_npcs 硬表为 dead）",
        "对照组 A 为 1:1 复刻 DiceFrame 线上滑窗：近 10 轮完整原文 + 往前 15 轮前 80 字瘦身",
        "抽取自 5,638 条真实发言的 188 个回合块，问题在回放第 170 轮提出；"
        "所有回忆题事实均位于前 60 轮，已滚出 25 轮滑窗",
        "混合召回耗时 P95 基于 20 题×5 次共 100 次本地召回计时，不含 LLM 调用",
    ]
    gc.collect()
    return {
        "summary": summary, "notes": notes, "records": records,
        "injected_deaths": applied_deaths,
    }
