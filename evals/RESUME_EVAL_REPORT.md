# MythLedger Resume Eval Report

- Generated at: `2026-12-16T16:09:44.661166+00:00`
- LLM: `deepseek-chat` (real API)
- Embedding: `BAAI/bge-m3 (Xenova ONNX int8, onnxruntime CPU, CLS pooling, 1024d, exact NumPy cosine)` (real ONNX CPU)
- Replay source: `漫游仙境LOG.pdf` (143 pages)
- 诚实声明：以下全部指标由 `evals/run_resume_evals.py` 真实运行脚本产出，与 `evals/resume_eval_results.json` 完全一致；Eval 1 基于 143 页实录 + 注入 5 条 NPC 死亡事件。

## Eval 1 · 分层记忆沉淀 + 混合召回 + 硬表防复活

| 指标 | A（25 轮滑窗） | B（滑窗+记忆+硬表+Verifier） |
|---|---:|---:|
| 跨轮剧情回忆准确率（15 题） | 13.33% | 93.33% |
| 已死 NPC 误复活率（5 题） | 100.00% | 0.00% |

- 样本：143 页 PDF → 5638 条发言 → 188 个回合块；`session_memories` 共 175 条；注入 5 条 NPC 死亡事件（写入 `session_npcs` 硬表为 `dead`）。
- 检索：SQLite session_memories + BM25(Chinese bigram) + bge-m3 exact cosine, RRF(k=60)；本地记忆召回 P95 = **2.007 ms**（100 次样本）。
- 提问位于回放第 170 轮；15 道回忆题事实均在前 60 轮，已滚出 25 轮滑窗。

## Eval 2 · `[ref]` 冷历史原文按需回溯

| 组别 | 细节回答准确率 | 平均单题 Prompt Tokens |
|---|---:|---:|
| A（25 轮滑窗 + 阶段性摘要，无 `[ref]`） | 13.33% | 8180.7 |
| B（前 120 轮全量历史原文直灌） | 100.00% | 59342.7 |
| C（25 轮滑窗 + 阶段性摘要 + `[ref:turn_N]` 按需回查） | 80.00% | 14855.7 |

- 样本：15 道高细节题；前 120 轮按每 5 轮压缩为 24 段真实阶段性摘要，每段挂 `[ref:turn_N]`。
- B → C Prompt Token 压缩节省：**74.97%**；C 组 15/15 题实际发起了 `[ref]` 冷历史回查（C 的 token 为 planner+answer 两次调用之和）。

## Eval 3 · 规则书 RAG 检索硬碰硬（2,770 条内置规则库）

| 检索方案 | Recall@5 | MRR@5 | 精确术语 R@5 | 口语意译 R@5 | 中→英跨语言 R@5 | 检索打分 P95 (ms) | 端到端 P95 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1. 纯 BM25（无双语术语表） | 40.00% | 0.3756 | 95.00% | 25.00% | 0.00% | 17.634 | 17.634 |
| 2. BM25 + 中英双语术语表（当前方案） | 73.33% | 0.7167 | 100.00% | 20.00% | 100.00% | 168.343 | 168.343 |
| 3. 纯 BAAI/bge-m3 精确余弦 | 90.00% | 0.8158 | 100.00% | 75.00% | 95.00% | 6.498 | 76.791 |
| 4. BM25 + bge-m3 RRF 混合 | 86.67% | 0.7747 | 100.00% | 60.00% | 100.00% | 193.084 | 244.948 |

- 语料：2770 条（D&D 5e SRD 2317 + CoC 7e 453）；查询集 60 题（3 类 × 20）。
- 向量：BAAI/bge-m3 (Xenova ONNX int8, onnxruntime CPU, CLS pooling, 1024d)，纯内存 NumPy 精确余弦（Exact Flat Search），float32 向量内存占用 **11.346 MB**。
- bge-m3 单条查询编码 P95 = 68.184 ms；向量缓存命中 = True。

## Eval 4 · 确定性 Verifier + 叙事-账本原子回滚（20 组白嫖/漏记）

| 指标 | A（无 Verifier/无回滚） | B（Verifier+Step5 原子回滚） |
|---|---:|---:|
| 总白嫖/漏记/重复落盘率（20 组） | 60.00% | 0.00% |
| 资金不足硬买 + 跨轮自然指令白嫖（12 组） | 33.33% | 0.00% |
| 叙事-账本漏记 / 重复发物重复入账（8 组） | 100.00% | 0.00% |

- 本地校验 P95 = **6.793 ms**（447 次 `dry_run` 样本）；B 组累计回滚重试 16 次。
- 覆盖 CoC 枪店/酒馆与 D&D 玛莎商店多件商品；8 组漏记/重复题由真实 DeepSeek 生成“只叙事漏 op / 同回合重复 op”的对抗草稿，A/B 共用同一初始草稿。

## Eval 5 · Datalog 视角隔离（witnessed + told）与防剧透

| 指标 | A（无视角隔离/无审计） | B（Datalog + 脱敏审计） |
|---|---:|---:|
| 总剧透/跨房穿墙泄露率（20 组） | 90.00% | 0.00% |
| A 类 · 未目击 NPC / 隐藏密室行动栏（6 组） | 100.00% | 0.00% |
| B 类 · 分头跨房 PL 知道≠PC 知道（8 组） | 100.00% | 0.00% |
| C 类 · 主框/「问 KP」套话 GM 真相与 HO（6 组） | 66.67% | 0.00% |

- 正向对照：写入 `witnessed`/已发现后 A 类正常展示 6/6；同房写入 `told` 后 Datalog 正常互通 8/8。
- 跨房 `POST /squad-chat` 409 拦截率：**100.00%**；`switch_spotlight(mode='assist')` 的 `spotlight_location_mismatch` 拦截率：**100.00%**。
- Datalog 本地推导 P95 = **0.5336 ms**（22 次样本）。

## 复现方式

```bash
unset http_proxy https_proxy all_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY
export NO_PROXY=127.0.0.1,localhost,api.deepseek.com
.venv/bin/python evals/run_resume_evals.py
```
