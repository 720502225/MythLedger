# MythLedger — AI Solo TRPG Harness Architecture Specification

> Target repo: `mythledger/`
> Status: LOCKED DESIGN SPEC — Implementers MUST follow every schema, contract, and guardrail verbatim without inventing unrequested frameworks or features.

## 1. Locked Tech Stack & Non-Goals

- **Language & Runtime**: Python `3.12+` (managed via `uv` venv inside `.venv/`).
- **Web Framework**: `fastapi` + `uvicorn[standard]` + `sse-starlette` (or native FastAPI `StreamingResponse` SSE).
- **Validation**: `pydantic>=2.8` + `pydantic-settings`.
- **LLM Client**: Official `openai>=1.50` async SDK (`AsyncOpenAI`) ONLY. **FORBIDDEN**: LangChain, LangGraph, CrewAI, AutoGen, LlamaIndex, PydanticAI.
- **Persistence**:
  - Primary production DB: **MySQL 8.4** (`sqlalchemy[asyncio]>=2.0`, `aiomysql`, `cryptography`).
  - Zero-RAM local/dev & test DB: **SQLite WAL** (`aiosqlite`), sharing the **EXACT SAME SQLAlchemy 2.0 async ORM models & repository layer** (`STORAGE_BACKEND=mysql|sqlite`, default `sqlite` for zero-container overnight play, `mysql` tested live against Docker `mysql:8.4`).
  - Cache & Turn Lock: **Redis 7** (`redis[hiredis]>=5.0` async) on `127.0.0.1:6379` with clean in-memory fallback ONLY if `REDIS_URL=memory://` (for isolated unit tests).
- **Document Parsing (Blind Module Import)**: `pypdf` for PDF text extraction + native UTF-8 for `.md`/`.txt`.
- **Frontend**: Zero-build static ES modules (`web/index.html`, `web/styles.css`, `web/api.js`, `web/components.js`, `web/app.js`) served directly by FastAPI. **FORBIDDEN**: Node/npm/React/Vue/Gradio/Streamlit.
- **Docker Compose (`docker-compose.yml`)**:
  - Only `mysql` (`mysql:8.4`) and optional `redis` (`redis:7-alpine`).
  - MANDATORY guardrails: `restart: "no"`, `mem_limit: 512m`, `memswap_limit: 512m` for MySQL (with `--innodb-buffer-pool-size=128M --max-connections=50`), `mem_limit: 128m`, `memswap_limit: 128m` for Redis.
- **Security**: NEVER store, log, or commit any API key (`sk-...`). LLM API keys come ONLY from per-request header `X-LLM-API-Key` or runtime env `LLM_API_KEY`.

## 2. Exact Repository Directory Layout (~30 Files Total)

```text
mythledger/
├── pyproject.toml
├── docker-compose.yml
├── README.md
├── docs/
│   ├── SPEC_ARCHITECTURE.md
│   ├── SPEC_HARNESS_AND_API.md
│   └── SPEC_FRONTEND.md
├── app/
│   ├── __init__.py
│   ├── config.py              # Settings (STORAGE_BACKEND, DATABASE_URL, REDIS_URL, LLM_BASE_URL, LLM_MODEL, MOCK_LLM)
│   ├── main.py                # FastAPI app factory, lifespan, static mount, /healthz
│   ├── llm/
│   │   ├── client.py          # AsyncOpenAI wrapper (proxy-aware, cache usage tracking, structured JSON + SSE stream)
│   │   └── mock_client.py     # Deterministic offline MockLLM for zero-cost demo play & tests
│   ├── rules/
│   │   ├── models.py          # CharacterSheet, RulesetKind (coc7e | dnd5e), DiceResult, ActionOp (14 atomic ops)
│   │   ├── dice.py            # Cryptographic/seeded deterministic roller: d4..d100, CoC bonus/penalty, D&D adv/disadv
│   │   ├── coc7e.py           # CoC 7e derived stats (HP, SAN, MP, Luck, DB/Build, skill thresholds, Push/Luck spend)
│   │   ├── dnd5e.py           # D&D 5e derived stats (6 abilities, mods, prof, 18 skills, 6 saves, AC, speed, class casting attr, slots, concentration, death saves, short/long rest)
│   │   ├── executor.py        # Pure deterministic execution of all 14 Atomic Ops + SRD spell/item execution
│   │   ├── srd_data.py        # Loads & indexes data/srd_dnd5e.json and data/coc7e_rules.json (RAG BM25 lookup)
│   │   └── data/
│   │       ├── srd_dnd5e.json # Authentic structured D&D 5e SRD data: 6 classes (incl. Sorcerer/CHA, Wizard/INT, Cleric/WIS, Fighter, Rogue, Paladin), 5 races (incl. Dwarf 25ft, Halfling 25ft, Human/Elf 30ft), 15+ weapons/armors, 35+ spells (Fireball, Shield, Invisibility, Cure Wounds, Bless, Hold Person, etc.)
│   │       └── coc7e_rules.json # CoC 7e skills catalog, sanity loss table, madness rules, weapons/items
│   ├── verifier/
│   │   ├── predicates.py      # Canonical world facts & predicate schemas
│   │   ├── datalog.py         # Lightweight pure-Python forward-chaining Datalog engine (guaranteed termination <5ms)
│   │   ├── validator.py       # Hard numeric bounds + Dry-Run simulator + Datalog conflict checker + secret leak scanner
│   │   └── module_audit.py    # Static reachability & 3-clue / unlock-chain verifier for imported & built-in modules
│   ├── memory/
│   │   ├── db.py              # SQLAlchemy 2.0 async engine/sessionmaker (MySQL 8.4 + SQLite WAL parity)
│   │   ├── models.py          # All ORM tables (Event Sourcing + Bi-Temporal Facts + Modules + Vault + Drafts)
│   │   ├── repository.py      # Atomic turn commit, event replay, fork-from-turn, cold history [ref] BM25 search
│   │   └── cache.py           # Redis turn lease lock, idempotency cache, precomputed ~2K-token view cache
│   ├── modules/
│   │   ├── schema.py          # Strict ModuleBlueprint schema (truth, rooms, locks, clues, clocks, NPCs, companion HO, endings)
│   │   ├── builtin.py         # 2 handcrafted playable modules (CoC 7e + D&D 5e)
│   │   └── compiler.py        # Blind-run module compiler (.md/.txt/.pdf -> ModuleBlueprint + static audit, raw text hidden)
│   ├── harness/
│   │   ├── schemas.py         # RefereePlan, TurnOutcome, CompanionResponse, ActionCard, EndGameReport
│   │   ├── referee.py         # Stage 1: History-free Independent Referee (anti-sycophancy, 4-tier ruling, SRD RAG)
│   │   ├── director.py        # Stage 3: Progress clocks, 3-clue tracking, Fail-Forward directive, interactive objects
│   │   ├── narrator.py        # Stage 4a: Public-view-only pure SSE Narrator (zero protocol tags, strict conciseness)
│   │   ├── companion.py       # Stage 4b: Independent Stateful AI Companion (eyewitness-only context, own sheet, secret HO)
│   │   └── pipeline.py        # Orchestrates Stages 1->2->3->4, pause/resume (Luck/Reaction), fork, end-game report
│   └── api/
│       ├── routes.py          # REST + SSE endpoints
│       └── schemas.py         # Request/Response DTOs
├── web/                       # Zero-build frontend (see SPEC_FRONTEND.md)
│   ├── index.html
│   ├── styles.css
│   ├── api.js
│   ├── components.js
│   └── app.js
├── tests/                     # Comprehensive pytest unit + integration + live MySQL/Redis tests
└── evals/                     # Automated AI-Player benchmark suite (4 adversarial personas vs Single-Prompt baseline)
```

## 3. Database Schema (MySQL 8.4 & SQLite WAL Parity)

All tables use `String(64)` UUID/slug PKs, `JSON` columns (standard SQLAlchemy `JSON`), and UTC timestamps.

1. **`modules`** — Built-in or blind-compiled playable modules:
   - `id`, `title`, `ruleset` (`coc7e` | `dnd5e`), `teaser` (public safe blurb), `recommended_skills` (JSON list), `estimated_turns`, `is_builtin`, `is_blind_import`, `blueprint_json` (FULL structured `ModuleBlueprint` including `gm_truth`, `rooms`, `clues`, `clocks`, `npcs`, `companion_template`, `endings` — **NEVER returned to client API before game ended!**), `audit_report_json` (static reachability audit), `created_at`.
2. **`character_vault`** — Persistent investigator / adventurer cards across modules (fixes DiceFrame `#542`):
   - `id`, `name`, `ruleset`, `class_or_occupation`, `sheet_json` (full `CharacterSheet`), `chronicle_history_json` (past modules, scars, phobias, keepsakes), `created_at`, `updated_at`.
3. **`drafts`** — Auto-saved character/session setup drafts (fixes `@有猫伴兔` losing 2 hours of work!):
   - `id` (e.g. client draft key), `payload_json`, `updated_at`.
4. **`sessions`** — Active/ended play sessions (supports branching/forking via `forked_from_session_id` + `forked_at_turn`):
   - `id`, `module_id`, `ruleset`, `status` (`active` | `waiting_reaction` | `ended`), `current_turn` (int), `ending_id` (nullable), `forked_from_session_id`, `forked_at_turn`, `player_vault_id`, `state_revision` (monotonic int), `pending_reaction_json` (nullable: pending CoC Luck spend / Push roll or D&D reaction), `end_report_json` (nullable), `created_at`, `updated_at`.
5. **`turn_events`** — Immutable Event Sourcing log (replaces 48 brittle save migrations!):
   - `id`, `session_id`, `turn_seq` (int, indexed `(session_id, turn_seq)`), `event_index` (int), `event_type` (`player_action` | `referee_ruling` | `dice_roll` | `op_applied` | `verifier_reject` | `director_trigger` | `narration` | `companion_speak` | `clock_tick` | `clue_unlocked` | `session_ended`), `actor_id`, `location_id`, `visibility` (`public` | `gm_only` | `entity_only`), `witness_ids_json` (JSON list of entity IDs who physically witnessed this event), `payload_json`, `created_at`.
6. **`world_fact_edges`** — Bi-temporal structured fact ledger (`valid_to_turn IS NULL` means currently active):
   - `id`, `session_id`, `predicate` (`in_room` | `has_item` | `entity_status` | `door_locked` | `room_connected` | `knows_fact` | `clue_unlocked` | `npc_trust` | `active_buff` | `commitment`), `subject_id`, `object_val`, `meta_json`, `valid_from_turn` (int), `valid_to_turn` (nullable int), `causal_event_id`, indexed on `(session_id, valid_to_turn, predicate)`.
7. **`session_snapshots`** — Periodic & per-turn materialized state view (`player_sheet`, `companion_sheet`, `npcs`, `rooms_state`, `clocks`, `unlocked_clues`, `in_game_minutes`, `combat_state`, `turn_summary`, `ref_pointers`), indexed on `(session_id, turn_seq)`.
   - Enables instant O(1) loading, O(1) `Fork from Turn N`, and keeps LLM context bounded to ~1.8K–2.5K tokens even at turn 50+!
8. **`turn_requests`** — Idempotency table keyed by `(session_id, client_request_id)` preventing double-rolls / double-charges on rapid clicks.

## 4. Redis Key Contracts (`app/memory/cache.py`)

- `ml:lock:{session_id}` — Distributed turn lease lock (`SET NX PX 45000`, token-checked Lua unlock) so concurrent clicks can never double-roll or wedge a session (unlike DiceFrame's single-process `_process_lock`).
- `ml:view:{session_id}` — Cached materialized view JSON (`TTL 1800s`, invalidated/updated on commit).
- `ml:idem:{session_id}:{client_request_id}` — Cached turn response (`TTL 3600s`) for idempotent retries.
- `ml:stream:{session_id}` — Redis Stream (`MAXLEN ~ 500`) carrying SSE turn frames with monotonic IDs for clean reconnect replay.

## 5. The 14 Orthogonal Atomic State Primitives (`app/rules/models.py` & `executor.py`)

Every state mutation in BOTH CoC 7e and D&D 5e — including standard SRD spells, item usage, purchases, combat stunts, and environmental traps — compiles down to a typed list of these **14 Atomic Ops**:

1. `roll_check`: `{actor_id, skill_or_ability, kind: "skill"|"attack"|"save"|"san_check", dc_or_difficulty, bonus_penalty_dice (-2..+2), advantage: "normal"|"advantage"|"disadvantage", is_hidden: bool, target_id?}` — executed deterministically by `dice.py`!
2. `modify_stat`: `{target_id, stat: "hp"|"temp_hp"|"san"|"mp"|"luck"|"gold"|"spell_slot_1".."spell_slot_5"|"class_resource", delta: int, damage_type?, reason}` — enforces damage resistance/immunity/vulnerability & exact min/max bounds!
3. `apply_condition`: `{target_id, condition, duration_turns?, requires_concentration: bool, source_actor_id?}` — if `requires_concentration=true`, **automatically drops any previous concentration condition** held by `source_actor_id`!
4. `remove_condition`: `{target_id, condition}`
5. `cast_srd_spell`: `{caster_id, spell_id, slot_level, target_ids: list[str]}` — looks up `srd_dnd5e.json`, verifies slot availability & class casting ability (`CHA` for Sorcerer/Paladin, `INT` for Wizard, `WIS` for Cleric), deterministically executes multi-target attacks or saves (properly distinguishing `attack` vs `save`!), rolls exact damage dice, applies half-on-save & resistance, deducts slot, and manages concentration!
6. `transfer_item`: `{from_id, to_id, item_id, item_name, description?, effects?, quantity}` — handles pickups, drops, giving to NPC/companion, or hiding items (fixes `@散木233` items stuck in bag!).
7. `purchase_item`: `{buyer_id, seller_id, item_id, item_name, description, price_gold, quantity}` — **single atomic transaction**: checks `gold >= price_gold`, deducts gold AND delivers usable item to inventory together (100% eliminates DiceFrame's `@WenWen944` "paid but cannot equip/deliver" bug!).
8. `use_item`: `{actor_id, item_id, target_id?}` — verifies possession, consumes charge/quantity if consumable, applies structured item effects.
9. `move_entity`: `{entity_id, to_room_id, zone?: "melee"|"mid"|"far"}` — verified against room connectivity & door locks!
10. `unlock_door`: `{room_a, room_b, method: "key"|"lockpick"|"force", key_item_id?}`
11. `unlock_clue`: `{clue_id, discovered_by, method}` — marks clue unlocked in player's visible clue board and removes fog-of-war!
12. `update_entity_status`: `{entity_id, status: "alive"|"unconscious"|"dead"|"fled"|"incapacitated"}`
13. `adjust_npc_relation`: `{npc_id, trust_delta: int, attitude?: "friendly"|"neutral"|"suspicious"|"hostile", share_fact_id?}` — records trust shift AND explicitly propagates epistemic fact knowledge (`told(actor, npc, fact)`) when shared!
14. `advance_clock`: `{minutes: int, clock_id?, clock_ticks?: int}` — advances in-game time and ticks crisis progress clocks!

## 6. Rules Engine Requirements (`app/rules/`)

### 6.1 D&D 5e Core Calculator (`dnd5e.py` + `data/srd_dnd5e.json`)
- Supports **ALL 6 abilities** (`STR`, `DEX`, `CON`, `INT`, `WIS`, `CHA`) with authentic 27-point-buy validator AND standard array (`15,14,13,12,10,8`).
- Authentic derived stats: ability modifiers `floor((score-10)/2)`, proficiency bonus (`+2` at lvl 1–4, `+3` at 5–8), **all 18 official skills** mapped to their exact ability (e.g. `Performance`/`Persuasion`/`Intimidation` -> `CHA`, `Arcana`/`Investigation` -> `INT`, `Stealth`/`Acrobatics` -> `DEX`, `Athletics` -> `STR`, `Perception`/`Insight` -> `WIS`), **all 6 saving throws**, Armor Class (`unarmored`, `light`, `medium` max DEX +2, `heavy` no DEX, `+2` shield), **authentic racial speed** (`Dwarf 25ft`, `Halfling 25ft`, `Human/Elf/Tiefling 30ft`), **authentic class spellcasting ability** (`Sorcerer -> CHA`, `Wizard -> INT`, `Cleric -> WIS`, `Paladin -> CHA`), spell save DC (`8 + prof + mod`), spell attack bonus (`prof + mod`), spell slots, concentration slot, short/long rest recovery, death saves (3 pass / 3 fail), and **abstract Zone combat** (`melee`/`mid`/`far`) allowing both standard actions/spells AND freeform combat stunts ("intimidate wounded enemy", "athletics jump onto high ledge")!
- `srd_dnd5e.json` includes **6 classes**, **5 races**, **15+ weapons & armors**, and **35+ authentic SRD spells** (Cantrips + Level 1–3: `Fire Bolt`, `Ray of Frost`, `Guidance`, `Sacred Flame`, `Mage Hand`, `Magic Missile`, `Shield`, `Cure Wounds`, `Bless`, `Burning Hands`, `Sleep`, `Healing Word`, `Thunderwave`, `Charm Person`, `Detect Magic`, `Mage Armor`, `Hex`, `Guiding Bolt`, `Misty Step`, `Hold Person`, `Invisibility`, `Scorching Ray`, `Web`, `Spiritual Weapon`, `Shatter`, `Lesser Restoration`, `Fireball`, `Counterspell`, `Lightning Bolt`, `Haste`, `Hypnotic Pattern`, `Revivify`, `Spirit Guardians`, `Fly`, `Dispel Magic`).

### 6.2 CoC 7e Core Calculator (`coc7e.py` + `data/coc7e_rules.json`)
- Authentic attributes (`STR`, `CON`, `SIZ`, `DEX`, `APP`, `INT`, `POW`, `EDU`, `LUCK`), derived `HP = (CON+SIZ)//10`, `SAN = POW`, `MP = POW//5`, Damage Bonus & Build.
- Authentic `1D100` tiers: `critical` (1, or 1–5 if skill>=50), `extreme` (<= skill//5), `hard` (<= skill//2), `regular` (<= skill), `fail` (> skill), `fumble` (100, or 96–100 if skill<50).
- Authentic **Bonus/Penalty dice** (`-2..+2` tens dice), **Luck Spend** (spend exact difference on regular non-fumble failure to turn it into success, pausing turn cleanly via `waiting_reaction`!), **Push Roll (孤注一掷)** (retry once with escalated stakes), **Sanity check** + temporary madness trigger (`san_loss >= 5` in one roll), and **End-of-Module Growth Roll** (`1D100 > current_skill` -> `+1D10`!).

## 7. Lightweight Datalog-Style Verifier (`app/verifier/`)

Pure Python (~200 lines in `datalog.py` + `validator.py`), **guaranteed finite fixed-point termination in <5ms, ZERO LLM calls**:

### 7.1 Base Facts (loaded from active `world_fact_edges` where `valid_to_turn IS NULL`)
- `in_room(entity, room)`
- `room_connected(room_a, room_b)` (symmetric)
- `door_locked(room_a, room_b, key_or_dc)`
- `entity_status(entity, status)` (`alive` | `dead` | `unconscious` | `fled`)
- `has_item(entity, item_id)`
- `witnessed(entity, event_or_fact)`
- `told(speaker, listener, fact)`
- `clue_unlocked(clue_id)`

### 7.2 Forward-Chaining Deduction Rules (Fixed-Point Iteration)
1. **Can Traverse**: `can_move(E, A, B) :- in_room(E, A), room_connected(A, B), not door_locked(A, B, _).`
2. **Same-Room Witnessing**: When event `V` happens in room `R` with `visibility != gm_only`: `witnessed(E, V) :- in_room(E, R), entity_status(E, alive).`
3. **Multi-Hop Knowledge Propagation**:
   - `knows(E, F) :- witnessed(E, F).`
   - `knows(Y, F) :- knows(X, F), told(X, Y, F), entity_status(X, alive), entity_status(Y, alive).`
4. **Module Static Reachability (`module_audit.py`)**: Starting from `start_room`, iteratively unlock keys, doors, rooms, and clues (checking `prereq_clues` and `required_items`) to fixed point; flags **unreachable rooms**, **unobtainable clues**, **unsolvable endings**, and checks **3-clue redundancy** for core truth clues!

### 7.3 Pre-Commit Dry-Run Validation Rules (`validator.py`)
Every Referee proposal is simulated against a deep copy of current state + Datalog rules BEFORE DB commit. Rejects with structured, actionable error messages (returned to Referee for at most **1 automatic repair attempt**):
1. **Skill/Ability Validity**: Every `roll_check.skill_or_ability` MUST exist in the active ruleset catalog (forbids hallucinated skills & checks ability alignment — e.g. singing/persuasion cannot force DEX!).
2. **Actor Liveness & Presence**: Any actor performing an action or being targeted in melee MUST be `alive` and in the same room (no dead NPCs talking, no teleport-hitting across rooms!).
3. **Movement Connectivity**: `move_entity` MUST satisfy `can_move(actor, current_room, to_room)` (blocks teleporting through locked doors or unconnected rooms!).
4. **Resource & Atomic Economy**: `purchase_item` checks `gold >= price` (atomic deduct+deliver); `use_item` / `transfer_item` checks possession; `cast_srd_spell` checks slot >= 1 and valid spell_id; `modify_stat` rejects ungrounded player HP damage unless backed by a failed roll, trap, spell, or combat attack in the same turn!
5. **Epistemic Guard (Post-Narration Fast Scan)**: Before finalizing Narrator or Companion text, scans for exact secret tokens/codewords belonging to un-unlocked `gm_only` secrets or unwitnessed companion facts; flags & redacts/regenerates if leaked.
