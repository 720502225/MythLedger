# MythLedger — Frontend Visual & UX Design Specification

> **STRICT RULE FOR IMPLEMENTERS**: Follow this visual design, layout, color palette, typography, and component contract **verbatim**. Do NOT substitute generic Bootstrap/white themes, do NOT add Node/npm/React/Vue build tools, and do NOT invent extra screens. Serve purely as static files from FastAPI (`web/index.html`, `web/styles.css`, `web/api.js`, `web/components.js`, `web/app.js`).

## 1. Visual Identity: "Obsidian Chronicle & Gilded Parchment"

An atmospheric midnight tabletop RPG studio aesthetic inspired by *Disco Elysium* editorial typography + *Linear* crisp spacing — dark obsidian canvas, warm gilded gold highlights, eldritch teal for companions/sanity, crimson wax seal for danger/HP/progress clock, and warm parchment prose text for effortless long reading.

### Exact CSS Design Tokens (`web/styles.css`)
```css
:root {
  /* Surfaces */
  --bg-canvas: #0d0f15;
  --bg-surface: #141722;
  --bg-elevated: #1b1f2e;
  --bg-hover: #23283b;
  --bg-input: #10131c;

  /* Hairlines & Borders */
  --border-subtle: rgba(232, 208, 163, 0.12);
  --border-strong: rgba(216, 169, 91, 0.34);
  --border-teal: rgba(72, 181, 163, 0.35);
  --border-crimson: rgba(201, 74, 90, 0.42);

  /* Typography */
  --text-primary: #ece6d8;     /* Warm parchment white for prose */
  --text-secondary: #a6adbf;   /* Muted slate for labels */
  --text-muted: #6f778c;

  /* Semantic Accents */
  --accent-gold: #d8a95b;      /* Titles, dice, clues, primary CTA */
  --accent-gold-dim: rgba(216, 169, 91, 0.15);
  --accent-teal: #48b5a3;      /* Companion, SAN, arcane, success */
  --accent-teal-dim: rgba(72, 181, 163, 0.14);
  --accent-crimson: #d45566;   /* HP danger, Crisis Clock, Verifier refusal, fumble */
  --accent-crimson-dim: rgba(212, 85, 102, 0.14);
  --accent-amber: #e29d4c;     /* Fail-Forward cost, warning, concentration */

  /* Font Stacks (zero external CDN dependency; falls back cleanly on Linux/Windows/macOS) */
  --font-serif: "Noto Serif SC", "Source Han Serif SC", "Songti SC", Georgia, serif;
  --font-sans: "Inter", "PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", system-ui, sans-serif;
  --font-mono: "JetBrains Mono", "Fira Code", ui-monospace, SFMono-Regular, monospace;

  /* Radii & Shadows */
  --radius-sm: 6px;
  --radius-md: 10px;
  --radius-lg: 14px;
  --shadow-card: 0 8px 28px rgba(0, 0, 0, 0.35);
  --shadow-glow-gold: 0 0 0 1px rgba(216, 169, 91, 0.28), 0 6px 20px rgba(216, 169, 91, 0.10);
}
```

## 2. Top Navigation Bar (Height: `54px`, Sticky)

Single clean horizontal bar across all views:
- **Left**: Emblem SVG (octagonal d20 wax-seal icon in `--accent-gold`) + **`MythLedger`** (serif bold) + active ruleset pill (`CoC 7e` or `D&D 5e`) + active module title.
- **Center**: Quick View Switcher pills (`开团大厅` | `跑团桌台` — disabled until session active).
- **Right**:
  1. **Model Status Pill** (clickable -> opens Model Config Modal):
     - Shows green dot `DeepSeek 已连接` when user has configured an API Key, OR warm amber dot `离线演示模式（点此填 Key）` when in mock mode!
  2. **`盲跑导入模组`** button (opens Blind Import Modal).
  3. **`结团复盘`** button (visible when session is active; ends session cleanly with confirmation).

## 3. View A: 开团大厅 (Lobby & 30-Second Start — `view-lobby`)

Centered max-width `1120px`, 2-column clean split (`5fr` Module Picker | `7fr` Interactive Character Builder & Vault):

### Left Column — Module Library & Recent Sessions
1. **模组卡片列表** (fetched from `GET /api/v1/modules`):
   - Each card displays ONLY public-safe fields: Ruleset badge (`CoC 7e` teal / `D&D 5e` gold), Title (serif 18px), 2-line atmospheric teaser, recommended skills chips, estimated turns, and a `盲跑已编译` badge for imported modules.
   - Selected card highlights with `--shadow-glow-gold`.
   - Bottom button: **`+ 拖入 PDF / MD / TXT 盲跑模组`** (opens Blind Import Modal).
2. **最近存档列表** (`GET /api/v1/sessions`):
   - Compact clickable list showing module title, turn number, status badge (`进行中` / `已结团` / `分叉自 #N`), and 1-click **`继续跑团`** button.

### Right Column — Interactive Character Builder (Auto-Draft-Saved!)
- Header shows subtle live sync indicator: `草稿已自动保存` (debounced 400ms to `PUT /api/v1/drafts/default`, restored automatically on page load so switching Model Config NEVER clears progress!).
- Top quick actions: **`一键预设开局`** (fills ready-to-play investigator/adventurer in 1 click!), **`从角色档案馆继承`** (dropdown from `GET /api/v1/vault`), and ruleset auto-syncs to the selected module!
- **When `CoC 7e` module is selected**:
  - Name + Occupation input (`私家侦探` / `记者` / `医生` / `古董商`)
  - Compact 3×3 attribute grid (`STR/CON/SIZ/DEX/APP/INT/POW/EDU/LUCK`) with `随机车卡` button
  - Real-time derived bar (`HP` / `SAN` / `MP` / `伤害加值`) fetched from `POST /api/v1/rules/coc7e/derive`
  - Top 8 core skills sliders (`侦查` / `图书馆使用` / `心理学` / `话术` / `聆听` / `撬锁` / `格斗` / `急救`) with remaining skill points counter.
- **When `D&D 5e` module is selected**:
  - Name + Class select (`术士 Sorcerer` / `法师 Wizard` / `牧师 Cleric` / `战士 Fighter` / `游荡者 Rogue` / `圣武士 Paladin`) + Race select (`人类 30尺` / `精灵 30尺` / `矮人 25尺` / `半身人 25尺` / `提夫林 30尺`)
  - **ALL 6 ability steppers** (`STR / DEX / CON / INT / WIS / CHA`) with live **27-Point-Buy remaining counter** + `标准数组` button, explicitly highlighting the class's primary casting ability with a gold star badge (e.g. `术士主属性：魅力 CHA ★` — directly proving we fixed the Bilibili Sorcerer complaint!)
  - Live derived bar (`HP` / `AC` / `速度` / `先攻` / `法术豁免 DC` / `1环法术位`) + selectable known spells checklist from `srd_dnd5e.json`!
- **Companion Toggle**: Checkbox (checked by default) `启用独立秘密身份 AI 队友（林澈 / 巴尔林）`.
- **Primary Gold CTA**: **`开始跑团（30秒开桌）`** (`POST /api/v1/sessions` -> switches directly to View B!).

## 4. View B: 跑团桌台 (3-Pane Play Workspace — `view-play`)

Full viewport height below topbar (`height: calc(100vh - 54px)`), CSS Grid `272px 1fr 316px` on desktop (`>= 1100px`), smoothly collapsing to a clean single-column view with bottom tab switcher (`角色` | `剧情` | `线索`) on mobile (`< 1100px`).

### 4.1 Left Pane (`272px`, Independently Scrollable)
1. **主角人物卡（Player Sheet Card）**:
   - Name + Occupation/Class & Race + Status pill (`存活` / `濒死` / `疯狂`).
   - Animated stat bars:
     - **HP bar** (crimson fill, monospace `12 / 12`);
     - **CoC**: **SAN bar** (teal fill, `60 / 60`) + **Luck pill** (`55`) + **MP pill** (`12`);
     - **D&D**: **AC shield badge** (`AC 15`) + **Speed** (`25尺`/`30尺`) + **Gold** (`25 GP`) + **Spell Slot Gems** (lit gold diamonds for remaining slots, hollow for spent!).
   - **Active Conditions / Buffs strip** (amber pills, e.g. `专注：隐形术 (剩余4轮)`).
   - Collapsible **核心技能速查** grid (`侦查 65` / `魅力威吓 +5` etc.).
2. **AI 队友卡（Companion Card, `--border-teal` accent）**:
   - Companion monogram avatar + Name + Role (`林澈 · 古籍修复师` or `巴尔林 · 矮人圣武士`) + Live presence badge (`在场` / `不在当前房间`).
   - HP bar + Top 3 real skills (`力量 65 · 图书馆 75 · 急救 60` — proves companion has REAL stats!).
   - **信任度条** (`信任 50 / 100`).
   - Locked mystery pill: `🔒 隐藏身份 HO：结团揭晓` (switches to unlocked gold card after ending!).
   - Quick action button: **`让队友行动 / 顶在前面`** (toggles actor switch pill in bottom dock to `companion` and focuses input!).
3. **随身背包（Usable Inventory Card）**:
   - Lists every held item with name, quantity, 1-line effect description, and a clickable **`使用`** button (prefills `"使用<物品名>"` or fires item action) + **`放下/交给队友`** micro-action (fixes `@散木233`!).

### 4.2 Center Stage (`1fr`, Flex Column — Scene Strip + Scrollable Chronicle + Sticky Action Dock)
1. **顶部场景条（Scene Strip, compact ~68px）**:
   - Row 1: Current Room Name (serif 16px, gold) + In-Game Clock badge (`🕒 23:20`) + Combat Mode crimson pill (only when in combat, showing enemies & distance zones `贴身 / 中距 / 远距`).
   - Row 2: **可前往出口 chips** (`🚪 主阅览室` — click sends `"前往主阅览室"`) + **当前可互动项 chips** (`🔍 染血值班簿` `🔒 馆长室木门` — click fills `"调查染血值班簿"` into input box so solo players never feel lost!).
2. **核心剧情流（Chronicle Feed, `max-width: 780px`, centered, smooth auto-scroll）**:
   - Clean, generous vertical rhythm (`gap: 14px`), rendering distinct semantic block cards:
     - **Player Declaration**: Right-aligned subtle elevated pill (`#1f2436`) with actor tag (`你` or `你委托队友·林澈`).
     - **Stage Progress Indicator** (live during SSE turn): Crisp 4-step micro-stepper (`① 裁判判定` → `② 规则掷骰校验` → `③ 状态落盘` → `④ 剧情演绎`) lighting up in real time as SSE `stage_status` arrives!
     - **Dice & Rule Check Card**: Centered dark-gold bordered metallic card (`font-mono`):
       - Shows Actor badge (`[主角]` or `[队友·林澈]`), Check Type (`CoC 侦查检定` or `D&D 敏捷豁免 DC 14` or `D&D 攻击命中 vs AC 15`), Exact Dice Formula & Roll (`1D100 = 38 ≤ 65`), Tier Badge (`极难成功` / `普通成功` / `失败` / `大失败` / `自动通过无需掷骰`), plus compact **State Delta chips** (`HP -3`, `获得线索：染血借书卡`, `金币 -10 / 获得：20支弩矢`).
       - **Inline CoC Reaction Bar** (shown ONLY when SSE `reaction_required` fires!): Warm gold banner `"检定差 4 点失败！是否花费 4 点幸运值强行成功，或孤注一掷再赌一次？"` with 3 crisp buttons: **`花费幸运成功`** | **`孤注一掷（高风险重掷）`** | **`接受失败（触发代价推进）`** -> calls `POST /api/v1/sessions/{id}/reaction`!
     - **Verifier / Overreach Notice**: Subtle crimson/amber left-bordered strip when an overreach or impossible move was intercepted (`🛡 规则校验拦截：馆长室木门目前处于上锁状态，无法直接进入；请先寻找钥匙或尝试撬锁`).
     - **Narrator Prose Card**: Clean borderless warm-parchment editorial block (`font-serif`, `15.5px`, `line-height: 1.85`, streaming live via SSE `narration_delta`).
     - **AI Companion Dialogue Card**: Left-bordered teal surface (`--accent-teal-dim`), speaker name badge (`林澈`), natural in-character dialogue.
     - **Fail-Forward / Director Event Card**: Subtle amber accent strip when a clock ticks or fallback storylet escalates tension.
3. **底部行动台（Sticky Action Dock）**:
   - **Row 1 — 3 Smart Action Cards** (`grid-template-columns: repeat(3, 1fr)`, stack on mobile):
     - Each card shows concise action title + **skill probability / modifier pill** (e.g. `侦查 65%` in teal, `魅力威吓 +5` in gold, `队友·力量 65%` in teal). Single click immediately executes that turn!
   - **Row 2 — Free Input Bar**:
     - Left toggle pill: **`主角行动`** / **`队友行动`** (switches `acting_entity_id` cleanly!).
     - Auto-growing `<textarea>` placeholder: `"自由输入你的行动（想撬锁、套话、买装备、战斗里跃上高台都行）… Enter 发送"`
     - Gold **`发送`** button (shows spinner + locks input while SSE turn runs; generates unique `client_request_id` UUID per submission!).

### 4.3 Right Inspector (`316px`, 3 Clean Tabs)
1. **Tab 1: `线索与时钟` (Default)**
   - **SVG Segmented Crisis Progress Clock**: Crisp 96×96 SVG pie ring split into `max_ticks` slices (e.g. 6 slices); filled slices glow `--accent-crimson`, unfilled are subtle `--bg-elevated`, centered label `2 / 6` + clock title (`雾钟敲响倒计时`).
   - **自动点亮的侦探线索墙（Clue Board）**:
     - Unlocked clues appear as gilded index cards (`表层` / `深层` / `真相` badge, title, concise fact summary, `[ref:N-N]` turn link).
     - Locked clues show mysterious dashed dark cards (`🔒 未知线索 #4 — 尚未发掘`) so player feels genuine investigation progress without spoilers!
   - **世界事实账本（Facts Ledger）**:
     - Compact list of active facts (`馆长室木门：已解锁`, `守卫状态：警戒`), plus a checkbox `显示已失效历史事实` (shows struck-through expired facts with `Valid T1→T4` proving bi-temporal tracking!).
2. **Tab 2: `时间轴与悔棋`**
   - Search box (`[ref]` 冷历史检索 -> calls `GET /api/v1/sessions/{id}/history/search?q=...` and highlights matching past turns!).
   - Turn list (`#1`, `#2`, `#3`...) showing brief action summary + rolled outcome + **`从此回合分叉重玩`** button (`POST /api/v1/sessions/{id}/fork`, loads the brand-new forked session immediately!).
3. **Tab 3: `结团揭秘`**
   - While `status != "ended"`: Atmospheric locked veil with wax-seal SVG: `"防剧透锁定中 — 幕后完整真相、AI 队友隐藏身份（HO）与内心独白将在结团后解锁"` + secondary button `提前结束并结算本局`.
   - Once `status == "ended"`: Renders the full **End-Game Debrief Panel**:
     1. Ending Banner (`真结局` gold / `普通结局` teal / `坏结局` crimson);
     2. **幕后真相底稿** (full `gm_truth`);
     3. **AI 队友隐藏身份（HO）与逐回合内心独白回放** (the emotional climax!);
     4. **角色成长结算 & 伤疤/遗物** (with 1-click **`保存到角色档案馆`** confirmation);
     5. **战报导出按钮**: `复制结案长文 (Markdown)` | `导出回声工坊剧本 (RplGenScript)`.

## 5. Two Clean Modals (Overlay)

1. **Model Configuration Modal (`modal-llm`)**:
   - Mode radio: **`离线演示模式（Mock，免费免 Key，立刻可玩）`** vs **`接入真实大模型（OpenAI 兼容，推荐 DeepSeek）`**.
   - 1-click DeepSeek preset button (`Base URL = https://api.deepseek.com/v1`, `Model = deepseek-chat`) + optional fast Referee model field (blank = reuse main model so beginners NEVER hit the "forgot check model" error!).
   - API Key password input (stored ONLY in browser `localStorage`, sent ONLY via `X-LLM-API-Key` header, NEVER stored in backend DB!).
   - **`测试连接`** (`POST /api/v1/llm/test`) + **`保存并关闭`** (NEVER resets lobby/character drafts!).
2. **Blind-Run Module Import Modal (`modal-import`)**:
   - Drag-and-drop / file picker for `.md`, `.txt`, `.pdf` + Ruleset selector (`CoC 7e` / `D&D 5e`) + Optional custom title.
   - Explicit anti-spoiler reassurance copy: `"原文仅在后台黑盒解析为结构化场景与线索，前端绝不展示一字真相，编译完成即可直接盲跑。"`
   - After `POST /api/v1/modules/import` returns, displays ONLY sanitized preview (`房间数 / 线索数 / 可达性校验结果`) + **`立刻用此模组开团`** button!
