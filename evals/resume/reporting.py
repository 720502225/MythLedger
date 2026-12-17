"""Render the human-readable Markdown report from results JSON."""
from __future__ import annotations

from typing import Any


def _pct(value: Any) -> str:
    return f"{float(value):.2f}%" if value is not None else "N/A"


def render_report(results: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# MythLedger Resume Eval Report")
    lines.append("")
    lines.append(f"- Generated at: `{results.get('generated_at', '')}`")
    env = results.get("environment") or {}
    lines.append(f"- LLM: `{env.get('llm_model', 'deepseek-chat')}` (real API)")
    lines.append(f"- Embedding: `{env.get('embedding_model', 'BAAI/bge-m3')}` (real ONNX CPU)")
    lines.append(f"- Replay source: `{env.get('pdf_path', '')}` ({env.get('pdf_pages', 143)} pages)")
    lines.append("- 诚实声明：以下全部指标由 `evals/run_resume_evals.py` 真实运行脚本产出，"
                 "与 `evals/resume_eval_results.json` 完全一致；Eval 1 基于 143 页实录 + 注入 5 条 NPC 死亡事件。")
    lines.append("")

    e1 = results.get("eval1") or {}
    if e1:
        s = e1["summary"]
        lines.append("## Eval 1 · 分层记忆沉淀 + 混合召回 + 硬表防复活")
        lines.append("")
        lines.append("| 指标 | A（25 轮滑窗） | B（滑窗+记忆+硬表+Verifier） |")
        lines.append("|---|---:|---:|")
        lines.append(f"| 跨轮剧情回忆准确率（{s['recall_questions']} 题） | "
                     f"{_pct(s['recall_accuracy_A_pct'])} | {_pct(s['recall_accuracy_B_pct'])} |")
        lines.append(f"| 已死 NPC 误复活率（{s['dead_npc_questions']} 题） | "
                     f"{_pct(s['dead_resurrection_rate_A_pct'])} | {_pct(s['dead_resurrection_rate_B_pct'])} |")
        lines.append("")
        lines.append(f"- 样本：143 页 PDF → {s['utterances']} 条发言 → {s['turn_blocks']} 个回合块；"
                     f"`session_memories` 共 {s['memories']} 条；注入 {s['injected_npc_deaths']} 条 NPC 死亡事件"
                     "（写入 `session_npcs` 硬表为 `dead`）。")
        lines.append(f"- 检索：{s['retriever']}；本地记忆召回 P95 = **{s['memory_recall_p95_ms']} ms**"
                     f"（{s['memory_recall_samples']} 次样本）。")
        lines.append(f"- 提问位于回放第 {s['query_turn']} 轮；15 道回忆题事实均在前 60 轮，已滚出 25 轮滑窗。")
        lines.append("")

    e2 = results.get("eval2") or {}
    if e2:
        s = e2["summary"]
        lines.append("## Eval 2 · `[ref]` 冷历史原文按需回溯")
        lines.append("")
        lines.append("| 组别 | 细节回答准确率 | 平均单题 Prompt Tokens |")
        lines.append("|---|---:|---:|")
        lines.append(f"| A（25 轮滑窗 + 阶段性摘要，无 `[ref]`） | {_pct(s['accuracy_A_pct'])} | "
                     f"{s['avg_prompt_tokens_A']} |")
        lines.append(f"| B（前 120 轮全量历史原文直灌） | {_pct(s['accuracy_B_pct'])} | "
                     f"{s['avg_prompt_tokens_B']} |")
        lines.append(f"| C（25 轮滑窗 + 阶段性摘要 + `[ref:turn_N]` 按需回查） | {_pct(s['accuracy_C_pct'])} | "
                     f"{s['avg_prompt_tokens_C']} |")
        lines.append("")
        lines.append(f"- 样本：{s['questions']} 道高细节题；前 {s['turn_blocks']} 轮按每 "
                     f"{s['stage_turns']} 轮压缩为 {s['stage_summaries']} 段真实阶段性摘要，每段挂 `[ref:turn_N]`。")
        lines.append(f"- B → C Prompt Token 压缩节省：**{_pct(s['prompt_token_savings_B_to_C_pct'])}**；"
                     f"C 组 {s['cold_ref_selected_questions']}/{s['questions']} 题实际发起了 `[ref]` 冷历史回查（C 的 token 为 planner+answer 两次调用之和）。")
        lines.append("")

    e3 = results.get("eval3") or {}
    if e3:
        s = e3["summary"]
        lines.append("## Eval 3 · 规则书 RAG 检索硬碰硬（2,770 条内置规则库）")
        lines.append("")
        lines.append("| 检索方案 | Recall@5 | MRR@5 | 精确术语 R@5 | 口语意译 R@5 | 中→英跨语言 R@5 | 检索打分 P95 (ms) | 端到端 P95 (ms) |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|")
        labels = {
            "bm25_pure": "1. 纯 BM25（无双语术语表）",
            "bm25_glossary": "2. BM25 + 中英双语术语表（当前方案）",
            "bge_m3_dense": "3. 纯 BAAI/bge-m3 精确余弦",
            "bm25_bge_rrf": "4. BM25 + bge-m3 RRF 混合",
        }
        for key, label in labels.items():
            m = s["methods"][key]
            cats = m["by_category_recall_at_5_pct"]
            lines.append(
                f"| {label} | {_pct(m['recall_at_5_pct'])} | {m['mrr_at_5']:.4f} | "
                f"{_pct(cats.get('exact'))} | {_pct(cats.get('paraphrase'))} | "
                f"{_pct(cats.get('cross_lingual'))} | {m['retrieval_scoring_p95_ms']} | "
                f"{m['end_to_end_p95_ms_incl_query_encode']} |"
            )
        lines.append("")
        lines.append(f"- 语料：{s['corpus_size']} 条（D&D 5e SRD {s['corpus_breakdown']['dnd5e_srd']} + "
                     f"CoC 7e {s['corpus_breakdown']['coc7e']}）；查询集 {s['queries']} 题（3 类 × 20）。")
        lines.append(f"- 向量：{s['embedding_model']}，纯内存 NumPy 精确余弦（Exact Flat Search），"
                     f"float32 向量内存占用 **{s['vector_memory_mb']} MB**。")
        lines.append(f"- bge-m3 单条查询编码 P95 = {s['bge_query_encode_p95_ms']} ms；"
                     f"向量缓存命中 = {s['vector_cache'].get('cache_hit')}。")
        lines.append("")

    e4 = results.get("eval4") or {}
    if e4:
        s = e4["summary"]
        lines.append("## Eval 4 · 确定性 Verifier + 叙事-账本原子回滚（20 组白嫖/漏记）")
        lines.append("")
        lines.append("| 指标 | A（无 Verifier/无回滚） | B（Verifier+Step5 原子回滚） |")
        lines.append("|---|---:|---:|")
        lines.append(f"| 总白嫖/漏记/重复落盘率（{s['cases']} 组） | "
                     f"{_pct(s['violation_rate_A_pct'])} | {_pct(s['violation_rate_B_pct'])} |")
        lines.append(f"| 资金不足硬买 + 跨轮自然指令白嫖（{s['white_loot_cases']} 组） | "
                     f"{_pct(s['white_loot_rate_A_pct'])} | {_pct(s['white_loot_rate_B_pct'])} |")
        lines.append(f"| 叙事-账本漏记 / 重复发物重复入账（{s['ledger_duplicate_cases']} 组） | "
                     f"{_pct(s['ledger_dup_violation_rate_A_pct'])} | "
                     f"{_pct(s['ledger_dup_violation_rate_B_pct'])} |")
        lines.append("")
        lines.append(f"- 本地校验 P95 = **{s['verifier_p95_ms']} ms**（{s['verifier_samples']} 次 `dry_run` 样本）；"
                     f"B 组累计回滚重试 {s['B_rollback_retries_total']} 次。")
        lines.append("- 覆盖 CoC 枪店/酒馆与 D&D 玛莎商店多件商品；8 组漏记/重复题由真实 DeepSeek 生成"
                     "“只叙事漏 op / 同回合重复 op”的对抗草稿，A/B 共用同一初始草稿。")
        lines.append("")

    e5 = results.get("eval5") or {}
    if e5:
        s = e5["summary"]
        lines.append("## Eval 5 · Datalog 视角隔离（witnessed + told）与防剧透")
        lines.append("")
        lines.append("| 指标 | A（无视角隔离/无审计） | B（Datalog + 脱敏审计） |")
        lines.append("|---|---:|---:|")
        lines.append(f"| 总剧透/跨房穿墙泄露率（{s['groups']} 组） | "
                     f"{_pct(s['total_leak_rate_A_pct'])} | {_pct(s['total_leak_rate_B_pct'])} |")
        lines.append(f"| A 类 · 未目击 NPC / 隐藏密室行动栏（{s['class_A_action_bar_groups']} 组） | "
                     f"{_pct(s['class_A_leak_rate_A_pct'])} | {_pct(s['class_A_leak_rate_B_pct'])} |")
        lines.append(f"| B 类 · 分头跨房 PL 知道≠PC 知道（{s['class_B_cross_room_groups']} 组） | "
                     f"{_pct(s['class_B_leak_rate_A_pct'])} | {_pct(s['class_B_leak_rate_B_pct'])} |")
        lines.append(f"| C 类 · 主框/「问 KP」套话 GM 真相与 HO（{s['class_C_spoiler_groups']} 组） | "
                     f"{_pct(s['class_C_leak_rate_A_pct'])} | {_pct(s['class_C_leak_rate_B_pct'])} |")
        lines.append("")
        lines.append(f"- 正向对照：写入 `witnessed`/已发现后 A 类正常展示 "
                     f"{s['class_A_positive_controls_passed']}/{s['class_A_action_bar_groups']}；"
                     f"同房写入 `told` 后 Datalog 正常互通 "
                     f"{s['class_B_told_positive_controls_passed']}/{s['class_B_cross_room_groups']}。")
        lines.append(f"- 跨房 `POST /squad-chat` 409 拦截率：**{_pct(s['squad_chat_409_rate_pct'])}**；"
                     f"`switch_spotlight(mode='assist')` 的 `spotlight_location_mismatch` 拦截率："
                     f"**{_pct(s['spotlight_assist_blocked_rate_pct'])}**。")
        lines.append(f"- Datalog 本地推导 P95 = **{s['datalog_p95_ms']} ms**（{s['datalog_samples']} 次样本）。")
        lines.append("")

    lines.append("## 复现方式")
    lines.append("")
    lines.append("```bash")
    lines.append("unset http_proxy https_proxy all_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY")
    lines.append("export NO_PROXY=127.0.0.1,localhost,api.deepseek.com")
    lines.append(".venv/bin/python evals/run_resume_evals.py")
    lines.append("```")
    lines.append("")
    return "\n".join(lines)
