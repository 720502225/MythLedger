# MythLedger

MythLedger 是一个面向单人跑团（solo TRPG）的 AI 主持人系统，支持《克苏鲁的呼唤》7 版（CoC 7e）与《龙与地下城》5 版（D&D 5e）。它由无历史上下文的 Referee、确定性规则执行器、Datalog 风格视角校验器、进度时钟 Director、旁观者隔离的 AI 同伴与纯 SSE Narrator 组成；前端为原生 ES 模块静态页面，由 FastAPI 直接托管，无需构建。

## 功能概览

- **两个内置模组**
  - **CoC 7e —《午夜雾钟图书馆》**：1926 年雾夜图书馆调查，包含 5 个区域、线索链、4 名 NPC、8 段危机时钟，以及拥有独立隐藏目标的同伴林澈。
  - **D&D 5e —《灰烬钟塔的密约》**：5 区域战术悬疑模组，包含灰烬集市商店、区域战斗、SRD 施法、8 段封印时钟，以及拥有自身目标的矮人圣武士同伴巴尔林。
- **离线 Mock 模式**：默认即可试玩，不调用任何外部模型；也可在页面右上角配置 OpenAI 兼容接口（默认 DeepSeek）。
- **盲导入**：支持 `.md`、`.txt`、`.pdf` 模组导入，编译与静态审计在服务端完成，仅返回脱敏元数据。
- **密钥安全**：页面填写的 API Key 只保存在浏览器 `localStorage`，通过 `X-LLM-API-Key` 请求头传输；服务端仅在请求期使用，不写入数据库、日志或仓库。

## 核心架构

1. **Referee（无历史上下文）**：只接收压缩后的当前状态/模组摘要与本次行动，不接收原始聊天记录，返回分级裁定与类型化 AtomicOps。
2. **Verifier + 确定性执行器**：在深拷贝上试运行提案，校验技能匹配、存活状态、连通性、经济与伤害依据，最多允许一次 Referee 修复，最终由服务端掷骰执行；CoC 7e 的幸运消耗与孤注一掷会以 `waiting_reaction` 暂停等待玩家决定。
3. **事件溯源提交 + Director**：同一事务内写入不可变 `turn_events`、双时态 `world_fact_edges` 与回合快照；推进进度时钟、必要时注入 Fail-Forward，并检查结局。
4. **Narrator + 同伴隔离**：只流式输出公开视角叙事；同伴只看到自己的 Datalog 知识与亲眼目击事件，其内心独白以 `entity_only` 存储，仅在结局复盘时揭示。
5. **存储与检索**：默认 SQLite WAL（`data/mythledger.db`），可选 MySQL 8.4，两者共享同一 SQLAlchemy 异步 ORM 与仓库层；Redis 可选，未配置或不可用时回退进程内缓存。评测中另含分层记忆混合召回与规则书 RAG。

## 快速启动（离线、零成本）

环境要求：Python 3.12+，推荐使用 `uv`。

```bash
uv venv --python 3.12
uv pip install -e ".[dev]"
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

打开 <http://127.0.0.1:8000>，默认 Mock 模式即可使用两个内置模组。若使用真实模型，在右上角模型入口填写 OpenAI 兼容的 Base URL、模型名与 API Key；默认预设为 `https://api.deepseek.com/v1` / `deepseek-chat`。

## 配置

配置从环境变量或项目根目录 `.env` 读取（`.env` 已被 `.gitignore` 忽略）：

| 变量 | 默认值 | 作用 |
|---|---|---|
| `STORAGE_BACKEND` | `sqlite` | `sqlite` 或 `mysql` |
| `DATABASE_URL` | 自动推导 | 显式 SQLAlchemy 异步连接串（可选） |
| `SQLITE_PATH` | `./data/mythledger.db` | SQLite WAL 数据库路径；`data/` 不入库 |
| `REDIS_URL` | 空 | Redis 地址；空、`memory://` 或不可用时回退进程内缓存 |
| `LLM_API_KEY` | 空 | 运行时兜底 Key；单次请求头优先 |
| `LLM_BASE_URL` | `https://api.deepseek.com/v1` | OpenAI 兼容接口地址 |
| `LLM_MODEL` | `deepseek-chat` | 主模型 |
| `LLM_REFEREE_MODEL` | 空 | 可选独立 Referee 模型 |
| `MOCK_LLM` | `false` | 设为 `true` 强制离线 Mock 模式 |

单次请求头：`X-LLM-API-Key`、`X-LLM-Base-URL`、`X-LLM-Model`、`X-LLM-Referee-Model`、`X-LLM-Mode: mock`。

## 可选 MySQL 与 Redis

```bash
docker compose up -d mysql redis
export STORAGE_BACKEND=mysql
export DATABASE_URL='mysql+aiomysql://mythledger:mythledger@127.0.0.1:3306/mythledger?charset=utf8mb4'
export REDIS_URL='redis://127.0.0.1:6379/0'
```

`docker-compose.yml` 中的账号口令仅为本地开发默认值，并非生产凭据。多后端一致性测试：

```bash
MYSQL_TEST_URL='mysql+aiomysql://mythledger:mythledger@127.0.0.1:3306/mythledger?charset=utf8mb4' \
  .venv/bin/pytest tests/test_mysql_parity.py -v
```

## 测试

```bash
.venv/bin/pytest -v
```

## 5 套评测复现入口

评测脚本为 `evals/run_resume_evals.py`，仓库中保留了最近一次真实运行的结果与报告：
`evals/resume_eval_results.json`、`evals/RESUME_EVAL_REPORT.md`（均已脱敏，不含 API Key）。

前置条件：

- **Eval 1 / 2 / 4 / 5** 需要真实 LLM：只从环境变量 `LIVE_TEST_DEEPSEEK_KEY` 读取 Key（不打印、不落盘），默认调用 `deepseek-chat` 的 OpenAI 兼容接口。
- **Eval 1 / 2** 需要本地 143 页实录 PDF `漫游仙境LOG.pdf`（未随仓库分发），可通过 `MYTHLEDGER_REPLAY_PDF` 指定路径；未设置时默认读取仓库根目录下的 `漫游仙境LOG.pdf`。
- **Eval 3** 不需要 LLM Key，但需要 `numpy`、`onnxruntime`、`tokenizers`，以及本地 `BAAI/bge-m3` ONNX int8 模型文件 `evals/.cache/bge_m3/model_int8.onnx` 与 `tokenizer.json`（模型与向量缓存位于 `evals/.cache/`，已被 `.gitignore` 忽略）。

复现命令：

```bash
unset http_proxy https_proxy all_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY
export NO_PROXY=127.0.0.1,localhost,api.deepseek.com
export LIVE_TEST_DEEPSEEK_KEY="<your-deepseek-key>"                 # Eval 1/2/4/5 需要
export MYTHLEDGER_REPLAY_PDF="/path/to/漫游仙境LOG.pdf"             # Eval 1/2 需要

.venv/bin/python evals/run_resume_evals.py                # 运行全部 5 套
.venv/bin/python evals/run_resume_evals.py --evals 1      # 仅运行指定评测（1–5）
```

| 入口 | 评测内容 | 依赖 |
|---|---|---|
| `--evals 1` | 分层记忆沉淀 + 混合召回（BM25 + bge-m3 RRF）+ 硬表防死亡 NPC 复活 | 实录 PDF + LLM Key |
| `--evals 2` | `[ref:turn_N]` 冷历史原文按需回溯，对比滑窗/全量/按需回查的准确率与 Prompt Token | 实录 PDF + LLM Key |
| `--evals 3` | 2,770 条内置规则库 RAG 对比：纯 BM25、双语术语表、纯 bge-m3、BM25+bge-m3 RRF | 本地 bge-m3 ONNX 缓存 |
| `--evals 4` | 确定性 Verifier + 叙事-账本原子回滚对抗测试（20 组白嫖/漏记/重复落盘） | LLM Key |
| `--evals 5` | Datalog 视角隔离（`witnessed`/`told`）与防剧透审计 | LLM Key |

运行结果会写入 `evals/resume_eval_results.json` 与 `evals/RESUME_EVAL_REPORT.md`。另有不依赖外部 API 的常规对比评测入口：

```bash
.venv/bin/python -m evals.run_eval --mode mock
```

其报告写入 `evals/results/`（该目录不入库）；`--mode live` 需要配置 `LLM_API_KEY` 与 OpenAI 兼容接口。

## 仓库卫生

- `data/`（含本地 SQLite 数据库）、`.venv/`、各类缓存、`evals/.cache/`、模型与向量文件、`.env` 均在 `.gitignore` 中，不进入版本库。
- 请勿提交任何真实 API Key 或凭据；架构与接口契约见 `docs/SPEC_ARCHITECTURE.md`、`docs/SPEC_HARNESS_AND_API.md`、`docs/SPEC_FRONTEND.md`。
