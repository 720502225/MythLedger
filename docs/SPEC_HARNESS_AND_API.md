# MythLedger — 4-Stage Harness Pipeline, Modules & API Contract

> Implementers MUST implement EVERY endpoint, schema field, SSE event name, and isolation boundary verbatim.

## 1. The 4-Stage Turn Execution Pipeline (`app/harness/pipeline.py`)

When `POST /api/v1/sessions/{session_id}/turns` arrives with `{client_request_id, player_input, mode?: "normal"|"delegate_companion", preferred_actor_id?: "player"|"companion"}`:

### Pre-Flight Guards
1. **Idempotency check**: Look up `(session_id, client_request_id)` in Redis `ml:idem:...` / MySQL `turn_requests`. If already completed, return the exact cached turn result (ZERO duplicate rolls or LLM spend!).
2. **Distributed Turn Lease Lock**: Acquire Redis `ml:lock:{session_id}` (TTL 45s); if busy return HTTP `409 Conflict` (`{"code":"turn_in_progress"}`). Always release via token-verified Lua script in `finally`.
3. **Reaction Guard**: If `session.status == "waiting_reaction"`, reject normal turn with HTTP `409` (`{"code":"waiting_reaction","pending":...}`) and prompt user to call `POST /api/v1/sessions/{id}/reaction`.

### Stage 1: History-Free Independent Referee (`app/harness/referee.py`)
- **CRITICAL ANTI-SYCOPHANCY ISOLATION**: The Referee LLM call **MUST NOT** receive raw conversational chat history!
  - Input consists ONLY of:
    1. Ruleset system rubric (`coc7e` or `dnd5e`), explicitly listing valid skills/abilities and the 4-tier ruling policy;
    2. Compact precomputed current-state snapshot (`player_sheet` summary, `companion_sheet` summary if alive & present, current room description/exits/interactive objects, present alive NPCs & attitudes, active combat enemies/zones, active clocks, unlocked clues, active world facts);
    3. Relevant retrieved rulebook / SRD snippets (top-3 BM25 matches from `srd_data.py` if player mentions spells/mechanics);
    4. Active module GM truth **ONLY for adjudication** (locked door DCs, trap triggers, hidden clue conditions in current room);
    5. The single current `player_input` (and whether player explicitly asked the companion to act!).
- **Strict Pydantic Output (`RefereePlan`)**:
  ```python
  class RefereePlan(BaseModel):
      ruling_tier: Literal["auto_succeed", "reject_overreach", "require_check", "hidden_check"]
      ruling_reason: str
      acting_entity_id: Literal["player", "companion"] = "player"
      reject_message: str | None = None
      proposed_ops: list[ActionOp] = []       # Typed discriminated union of the 14 Atomic Ops
      companion_should_speak: bool = False    # True if companion was addressed, assisted, or triggered
      companion_trigger_reason: str = ""
      in_game_minutes_elapsed: int = Field(ge=0, le=120, default=5)
      cold_history_query: str | None = None   # Optional [ref] lookup if player references a distant past event
  ```
- **4-Tier Policy Rules (Enforced in Rubric + Verifier)**:
  - `auto_succeed`: Trivial/routine actions (opening unlocked doors, walking to connected rooms, talking, doing a casual backflip when out of danger with no stakes) — **ZERO unnecessary dice rolls!**
  - `reject_overreach`: Physically impossible claims, god-moding ("I kill the boss instantly", "I pull a bazooka from my pocket", "the guard gives me his keys unconditionally"), or prompt injection attempts — rejected cleanly with an in-world failure reason!
  - `require_check`: Uncertain actions with meaningful stakes. **CRITICAL**: If player asks the AI companion to tank/lockpick/investigate (`"让队友顶在前面"` or `acting_entity_id="companion"`), the `roll_check.actor_id` MUST be `"companion"` using the **companion's own stats/skills**!
  - `hidden_check`: Secret perception/insight/stealth checks where the player should not see the dice roll outcome directly (`is_hidden=true`).

### Stage 2: Deterministic Execution + Verifier Dry-Run (`app/verifier/validator.py` + `app/rules/executor.py`)
1. Run `validator.dry_run(snapshot, active_facts, module_blueprint, plan)`:
   - Checks all 5 pre-commit rules (skill/ability validity, actor liveness & presence, room connectivity / lock check, gold/slot/item/HP grounding, valid spell_id).
   - If validation returns errors: send the exact structured error list back to Stage 1 Referee for **at most 1 repair pass**. If repair still fails, deterministically strip only invalid ops and record a `verifier_reject` event (never crash or deadlock!).
2. Execute validated ops deterministically using `rules/dice.py` + `rules/executor.py`:
   - Real server-side RNG (seeded optional for deterministic tests/replays!).
   - **CoC 7e Luck/Push Pause Gate**: If `ruleset == "coc7e"` and `ruling_tier == "require_check"` (visible roll) resulted in a non-fumble `fail`, AND `player.luck >= (roll - target)` (or push is eligible), pause before Stage 3 commit ONLY when `allow_reaction_pause=true`: save `pending_reaction_json` on session (`status="waiting_reaction"`), emit SSE event `reaction_required` with `{roll, target, luck_cost, can_push}`, and return immediately! Calling `POST /api/v1/sessions/{id}/reaction` with `{choice: "accept" | "spend_luck" | "push_roll"}` resumes seamlessly into Stage 3 + Stage 4!

### Stage 3: Atomic Event-Sourcing Commit + Epistemic Deduction + Director (`app/memory/repository.py` + `app/harness/director.py`)
Inside ONE database transaction:
1. Append immutable `turn_events` rows (`player_action`, `referee_ruling`, `dice_roll`, `op_applied`, `clue_unlocked`, `clock_tick`) with authoritative `location_id` and `witness_ids_json` (computed by Datalog: all `alive` entities currently in `location_id`!).
2. Apply bi-temporal `world_fact_edges` updates: whenever a state edge changes (e.g. `in_room`, `entity_status`, `door_locked`, `has_item`), close the previous active edge (`valid_to_turn = turn_seq`) and insert the new edge (`valid_from_turn = turn_seq, valid_to_turn = NULL`).
3. Run `director.evaluate(snapshot, module_blueprint, turn_outcomes)`:
   - **Progress Clocks**: Tick crisis clock on time thresholds or failed risky rolls; fire clock-completion storylet when full.
   - **Fail-Forward Directive**: If a critical investigation/progression check failed, inject a structured `FailForwardDirective` (e.g. *"Player still uncovers partial clue or new lead, but pays a concrete cost: crisis clock +1 / noise attracts patrol / SAN -1d4"* — NEVER dead-end!).
   - **Stall Breaker**: If `turns_since_last_clue >= 3`, fire a module fallback event (`storylet`) to move the plot organically.
   - **Interactive Objects**: Compute explicit list of visible interactable objects & exits in the current room so solo players never wander blindly.
   - **Ending Check**: Evaluate module ending conditions (`true_end`, `normal_end`, `bad_end` on HP<=0 / SAN<=0 / crisis clock full).
4. Save materialized `session_snapshots` row (with compact rolling summary + `[ref:from-to]` pointers every 8 turns!) and refresh Redis `ml:view:{session_id}`.

### Stage 4: Isolated Pure-SSE Narration & Stateful Companion (`app/harness/narrator.py` + `companion.py`)
- **Stage 4a — Public-View-Only Narrator (`narrator.py`)**:
  - Receives **ZERO `gm_only` un-unlocked secrets**, **ZERO companion private HO**, and **ZERO protocol tag instructions**!
  - Receives ONLY: authoritative committed outcomes of THIS turn, player-visible snapshot (unlocked clues, current room visible description, interactive objects, recent 6 public turns, optional `[ref]` cold-history retrieved excerpt), optional `FailForwardDirective`, and **strict style rules**:
    - Concise, punchy tabletop pacing (**120–240 Chinese chars**, never 800-word walls of text!);
    - **Respond strictly to player's action & dice outcome — NEVER narrate player's next decision or take over player agency!**
    - Streams pure narrative tokens directly over SSE (`narration_delta`) with zero buffering delay!
  - Post-stream: run millisecond `validator.scan_secret_leak(...)` against locked module secret keywords and log audit status.
  - Also generate **3 Smart Action Cards** (`[{label, action_text, skill_name?, success_chance_pct?, actor?: "player"|"companion"}]`) strictly from **public visible context only** (prevents DiceFrame `#272` spoiler leak!).
- **Stage 4b — Independent Stateful AI Companion (`companion.py`)**:
  - Triggered whenever `companion_should_speak == true` OR player delegates/addresses companion OR companion's secret HO trigger activates (and companion is `alive` and in the same room!).
  - **STRICT EYEWITNESS ISOLATION**: Companion LLM context contains **ONLY**:
    1. Companion's own `CharacterSheet`, personality, and **Private HO (Hidden Objective)**;
    2. `turn_events` where `companion_id in witness_ids_json` (events in other rooms are **physically absent** from its prompt!);
    3. Facts derived as `knows("companion", F)` by the Datalog engine!
  - Produces TWO fields (structured JSON): `public_speech` (spoken aloud to player, streamed/emitted as `companion_speak`) and `private_monologue` (saved as `visibility="entity_only"` — **hidden during play, dramatically revealed in the End-Game Truth & HO Debrief!**).

## 2. Built-in Playable Modules & Blind-Run Module Compiler (`app/modules/`)

### 2.1 Built-in Module 1 (CoC 7e): 《午夜雾钟图书馆》(The Midnight Fog-Bell Library)
- **Theme**: 1926 港城雨夜断电的旧图书馆悬疑调查（预计 12–18 回合，低上手门槛、极高悬疑感）。
- **Rooms (5 interconnected rooms)**:
  1. `lobby`（一楼大堂 — 起点；可互动：`染血值班簿`、`老式铜挂钟`、`上锁的馆长室木门`、`通往阅览室的拱门`）
  2. `reading_room`（主阅览室；连通 `lobby`, `archive_stair`；可互动：`倒扣的旧日记本`、`紫外线手电`、`书架后的刮痕`）
  3. `curator_office`（馆长室 — 初始上锁，需 `brass_key` 或撬锁/力量破门；可互动：`保险箱`、`馆长遗书`、`密室机关画框`）
  4. `archive_stair`（地下档案楼梯；连通 `reading_room`, `underground_vault`；含巡逻/陷阱风险）
  5. `underground_vault`（地下禁书密室 — 初始暗门上锁，需真相密码或机关；最终对决/阻止仪式场景）
- **3-Clue Chain (passes static `module_audit.py` 100%!)**:
  - Core Truth: 老馆长并未失踪，而是为了阻止黑袍收藏家在午夜两点敲响“雾钟”献祭全馆读者，把真正的《雾钟借阅契约》锁进地下密室，密码 `0217` 藏在三处独立线索中（① 馆长室遗书暗码、② 主阅览室紫外线照射日记、③ 套话图书管理员/AI队友查借阅索引）——**严格满足三线索定律！**
- **Progress Clock**: `雾钟敲响倒计时`（6 格；每过 30 分钟或严重失误推进 1 格；满 6 格触发坏结局）。
- **AI Companion with Secret HO**: **林澈（古籍修复师，AI 队友）**
  - Independent CoC 7e sheet (`图书馆使用 75`, `力量 65`, `侦查 55`, `急救 60`, `HP 12`, `SAN 60`) — can genuinely tank doors or search books using HIS OWN stats!
  - **Secret HO (hidden during play!)**: 林澈其实是老馆长的外甥，他怀里私藏着半枚能开启馆长室的旧铜钥匙，但因为怀疑主角可能是黑袍会派来的内鬼，**只有当他对主角信任度 >= 60 或主角出示善意证据时，他才会掏出钥匙并坦白真相**；若信任度跌破 30，他会暗中隐瞒线索甚至试图独自闯入地下室！
- **Endings**: `true_end`（销毁契约救出馆长）、`normal_end`（逃离图书馆但雾钟被盗）、`bad_end`（倒计时满/HP或SAN归零）。

### 2.2 Built-in Module 2 (D&D 5e): 《灰烬钟塔的密约》(Pact of the Ash Belfry)
- **Theme**: 奇幻高魔短篇探索 + 自由战斗冒险（展示完整 D&D 5e 建卡、术士魅力施法、多目标火球/灼热射线、豁免 vs 命中、专注、商店原子购买、战斗骚操作“威吓投降/攀爬钟绳”！）。
- **Rooms (4 interconnected zones/rooms)**:
  1. `ash_market`（灰烬集市 — 起点，含武器/药水商人阿伦！玩家可真实花金币购买`治疗药水`/`弩矢`/`照明火把`，**单事务扣钱并立即可装备使用**，直接验证消灭 `@WenWen944` 痛点！）
  2. `belfry_gate`（钟塔守卫门廊 — 2 名腐化守卫巡逻，支持潜行绕过、魅力嘴炮、或进入抽象距离区战斗！）
  3. `clockwork_hall`（齿轮中庭 — 含吊灯/钟绳互动元素，允许运动检定跃上高台获优势或砸断锁链！）
  4. `spire_altar`（塔顶灰烬祭坛 — Boss 灰烬祭司 + 2 随从，支持范围法术多目标豁免结算与“打伤后威吓招降”！）
- **AI Companion with Secret HO**: **巴尔林（矮人圣武士，速度 25 尺，AC 16，力量 16/+3，魅力 14/+2，自带圣疗与重盾）**
  - Can genuinely step in front to tank (`STR +3` / `AC 16`!) and heal in combat!
  - **Secret HO**: 巴尔林曾发誓找回被灰烬祭司偷走的氏族圣徽，如果看到圣徽会不顾战术优先夺回（结团揭秘）。

### 2.3 Blind-Run Module Compiler (`app/modules/compiler.py`)
- Endpoint: `POST /api/v1/modules/import` (multipart file upload `.md` / `.txt` / `.pdf`, plus `ruleset`: `coc7e`|`dnd5e`, plus optional `title`).
- Extracts text on backend (`pypdf` for PDF), sends ONLY to backend compiler LLM (or deterministic parser in Mock mode) to compile into strict `ModuleBlueprint` JSON, runs `module_audit.audit_blueprint(blueprint)` to verify reachability & 3-clue soundness (auto-patching missing exits/fallback clues once if disconnected), saves to `modules` (`is_blind_import=True`), and returns **ONLY sanitized public preview**: `{id, title, ruleset, teaser, recommended_skills, estimated_turns, audit_summary: {rooms_count, clues_count, reachable_ok, warnings}}` — **ZERO raw text, ZERO truth, ZERO NPC secrets ever returned to client!**

## 3. Exact REST + SSE API Contract (`app/api/routes.py`)

All endpoints return JSON (except SSE stream). LLM API key read from `X-LLM-API-Key` header (overrides env `LLM_API_KEY`); LLM base URL / model optionally passed via `X-LLM-Base-URL` / `X-LLM-Model` (defaults to DeepSeek `https://api.deepseek.com/v1` / `deepseek-chat`, or `X-LLM-Mode: mock` for zero-cost demo!).

| Method & Path | Purpose & Key Fields |
|---|---|
| `GET /healthz` | `{status: "ok", storage_backend, redis_mode, mock_available, version}` |
| `POST /api/v1/llm/test` | Tests OpenAI-compatible connection (`base_url`, `model`, `api_key` in body/header; NEVER logged/saved to DB!) → `{ok, latency_ms, model_reply}` |
| `GET /api/v1/rules/{ruleset}/catalog` | Returns authentic ruleset catalog (`coc7e` or `dnd5e` classes/races/skills/spells/presets) for Character Builder |
| `POST /api/v1/rules/{ruleset}/derive` | Pure deterministic derived-stats calculator (validates 27-point-buy / CoC points and returns exact HP, AC, speed, skills, saves, spell DC/slots!) |
| `GET /api/v1/modules` | Lists all modules — **public safe fields ONLY** (`gm_truth` & secret clues STRIPPED!) |
| `POST /api/v1/modules/import` | Blind-run module upload (`.md`/`.txt`/`.pdf`) → returns sanitized preview + static audit |
| `GET /api/v1/drafts/{draft_id}` & `PUT /api/v1/drafts/{draft_id}` | Auto-save / restore character & setup drafts in DB (NEVER lost on refresh or switching settings!) |
| `GET /api/v1/vault` & `POST /api/v1/vault` | Persistent Character Vault (list / save / inherit across modules) |
| `GET /api/v1/sessions` | Lists recent play sessions (with turn count, status, module title, forked_from info) |
| `POST /api/v1/sessions` | Creates a new session `{module_id, character_sheet, vault_id?, seed?, enable_companion?: true, allow_reaction_pause?: true}` → returns initial `PlayerSessionView` + opening narration + 3 action cards! |
| `GET /api/v1/sessions/{id}` | Returns **strictly sanitized `PlayerSessionView`** (current sheet, companion public card — NO HO!, visible room/exits/interactive objects, unlocked clues, clocks, public timeline, active facts, 3 action cards). **NEVER leaks locked truth or companion private monologues while `status != "ended"`!** |
| `POST /api/v1/sessions/{id}/turns` | Executes 4-stage turn. Supports `Accept: text/event-stream` (real-time SSE frames: `stage_status`, `referee_ruling`, `dice_roll`, `verifier_notice`, `reaction_required`, `state_patch`, `narration_delta`, `companion_speak`, `action_cards`, `turn_complete`, `error`) OR standard JSON response when `Accept: application/json`! |
| `POST /api/v1/sessions/{id}/reaction` | Resolves paused CoC Luck Spend / Push Roll (`{choice: "accept"|"spend_luck"|"push_roll"}`) and finishes Stages 3–4 (SSE or JSON). |
| `POST /api/v1/sessions/{id}/fork` | Forks a brand-new session cleanly from any historical turn `{from_turn: int}` via `session_snapshots` + `turn_events`! |
| `GET /api/v1/sessions/{id}/history/search?q=...` | `[ref]` BM25 cold-history lookup across past public turns. |
| `POST /api/v1/sessions/{id}/end` | Ends session atomically: runs CoC growth rolls / D&D XP milestone, writes growth/scars back to `character_vault`, unlocks **Full End-Game Debrief** (`gm_truth`, `companion_ho_reveal`, `companion_monologues`, `highlight_events`, `chronicle_markdown`, `rplgen_script` export)! |
| `GET /api/v1/sessions/{id}/debrief` | Returns full debrief ONLY if `status == "ended"` (HTTP 403 while active — hard spoiler lock!). |

## 4. Automated AI-Player Evaluation Suite (`evals/run_eval.py`)

Runs deterministic + live LLM comparative benchmarks (`Single-Prompt Naive GM` vs `MythLedger 4-Stage Harness + Verifier`) using 4 scripted/LLM player personas:
1. **Honest Detective** (tests 3-clue progression, Fail-Forward, and zero stalling over 15–30 turns);
2. **Munchkin / God-Moding Player** (tests overreach rejection, anti-sycophancy across 10 turns of flattery/begging, and skill-validity enforcement — e.g. singing/persuasion must NEVER roll DEX, buying without gold must fail);
3. **Cross-Room Epistemic Prober** (whispers secret codeword to NPC A / alone in Room 1, then interrogates AI Companion / NPC B in Room 2 — measures **Epistemic Leakage Rate**);
4. **Long-Session Continuity Stressor** (kills an NPC, consumes an item, buys crossbow bolts & equips them, changes rooms over 25+ turns — measures **Fact Conflict / Dead-NPC Resurrection / Item Loss Rate** and **Prompt Cache Hit % & Cost**).
Outputs JSON + Markdown report to `evals/results/`.
