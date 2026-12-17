/**
 * MythLedger reusable render components.
 * Every dynamic value passes through escapeHtml before entering innerHTML.
 */
import { modelStatus } from "./api.js";

/* ------------------------------------------------------------------ */
/* Small safe helpers                                                  */
/* ------------------------------------------------------------------ */

export function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;")
    .replace(/`/g, "&#96;");
}

export const esc = escapeHtml;

export function asArray(value) {
  if (Array.isArray(value)) return value;
  if (value && typeof value === "object") return Object.values(value);
  return [];
}

export function asNumber(value, fallback = 0) {
  const n = Number(value);
  return Number.isFinite(n) ? n : fallback;
}

export function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

export function formatClock(minutes) {
  const m = Number(minutes);
  if (!Number.isFinite(m)) return "--:--";
  const total = ((Math.floor(m) % 1440) + 1440) % 1440;
  return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
}

export function rulesetLabel(ruleset) {
  return ruleset === "dnd5e" ? "D&D 5e" : "CoC 7e";
}

export function rulesetClass(ruleset) {
  return ruleset === "dnd5e" ? "dnd5e" : "coc7e";
}

export function plural(n, singular, pluralForm) {
  return Number(n) === 1 ? singular : pluralForm;
}

export function firstChar(name) {
  const s = String(name || "?").trim();
  return s ? Array.from(s)[0] : "?";
}

export function formatSigned(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return String(value ?? "");
  return n >= 0 ? `+${n}` : `${n}`;
}

export function skillEntries(skills) {
  if (!skills || typeof skills !== "object") return [];
  return Object.entries(skills).map(([name, raw]) => {
    if (raw && typeof raw === "object") {
      return {
        name,
        value: asNumber(raw.value ?? raw.score ?? raw.total ?? raw.modifier, 0),
        ability: raw.ability || "",
        label: raw.label || raw.name || name,
      };
    }
    return { name, value: asNumber(raw, 0), ability: "", label: name };
  });
}

export function topSkills(skills, count = 3) {
  return skillEntries(skills)
    .sort((a, b) => b.value - a.value)
    .slice(0, count);
}

export function skillByName(skills, names = []) {
  const entries = skillEntries(skills);
  const wanted = names.map((n) => String(n).toLowerCase());
  const matched = entries.filter((entry) =>
    wanted.some((n) => entry.name.toLowerCase().includes(n) || entry.label.toLowerCase().includes(n))
  );
  return (matched.length ? matched : entries.sort((a, b) => b.value - a.value)).slice(0, 3);
}

/* ------------------------------------------------------------------ */
/* Rules quick-reference data (plain Chinese, used by cards & sheet)   */
/* ------------------------------------------------------------------ */

export const DND_SKILL_ZH = Object.freeze({
  Acrobatics: { zh: "体操", ability: "DEX" },
  "Animal Handling": { zh: "驯兽", ability: "WIS" },
  Arcana: { zh: "奥秘", ability: "INT" },
  Athletics: { zh: "运动", ability: "STR" },
  Deception: { zh: "欺瞒", ability: "CHA" },
  History: { zh: "历史", ability: "INT" },
  Insight: { zh: "洞悉", ability: "WIS" },
  Intimidation: { zh: "威吓", ability: "CHA" },
  Investigation: { zh: "调查", ability: "INT" },
  Medicine: { zh: "医药", ability: "WIS" },
  Nature: { zh: "自然", ability: "INT" },
  Perception: { zh: "察觉", ability: "WIS" },
  Performance: { zh: "表演", ability: "CHA" },
  Persuasion: { zh: "说服", ability: "CHA" },
  Religion: { zh: "宗教", ability: "INT" },
  "Sleight of Hand": { zh: "巧手", ability: "DEX" },
  Stealth: { zh: "隐匿", ability: "DEX" },
  Survival: { zh: "生存", ability: "WIS" },
});

export const DND_ABILITY_ZH = Object.freeze({
  STR: "力量",
  DEX: "敏捷",
  CON: "体质",
  INT: "智力",
  WIS: "感知",
  CHA: "魅力",
});

export const COC_SKILL_BASE_FALLBACK = Object.freeze({
  侦查: 25,
  图书馆使用: 20,
  心理学: 10,
  话术: 5,
  说服: 10,
  魅惑: 15,
  聆听: 20,
  撬锁: 1,
  潜行: 20,
  急救: 30,
  格斗: 25,
  医学: 1,
  估价: 5,
  历史: 5,
  神秘学: 5,
  力量: 25,
});

const COC_SKILL_GUIDE = {
  侦查: "观察现场、翻找暗格，留意别人忽略的指纹、划痕和可疑细节。",
  图书馆使用: "在书籍、报纸、档案和索引里检索资料，把埋在纸堆里的记载翻出来。",
  心理学: "观察语气、表情和小动作，判断对方是否隐瞒、害怕或在说谎。",
  话术: "用交谈、套话和谈判让对方配合，把不肯说的信息慢慢引出来。",
  说服: "摆事实、讲道理，用诚意打动对方，让他接受你的请求。",
  魅惑: "靠个人魅力与亲和力赢得好感，让别人愿意靠近你、听你说话。",
  聆听: "安静下来听门后、墙后与远处的动静，捕捉脚步和低语。",
  撬锁: "用工具对付门锁与箱子，在尽量不弄出大动静的前提下打开它们。",
  潜行: "压低呼吸、借阴影移动，避免被守卫或怪物发现。",
  急救: "止血、包扎、稳定伤势，把濒死的同伴从边缘拉回来。",
  闪避: "在危险临身时闪身躲开，是保命用的基础反应。",
  格斗: "徒手或持近战武器搏斗；就算打不过，也能让你多撑一会儿。",
  射击: "使用枪械或远程武器命中目标，保持距离处理威胁。",
  医学: "诊断伤势与疾病，处理急救解决不了的深层问题。",
  估价: "判断古物或赃物的来历与合理价格，避免被人狠宰一刀。",
  历史: "回忆年代、人物与旧事，把眼前的碎片放回更大的历史里。",
  神秘学: "辨认邪教符号、仪式痕迹与超自然传说。",
  力量: "凭蛮力推、拉、抬、砸，用身体解决问题。",
};

const DND_SKILL_GUIDE = {
  Acrobatics: "保持平衡、翻滚落地、挣脱束缚，做出灵巧的身体动作。",
  "Animal Handling": "安抚、驾驭动物，让坐骑或野兽愿意听你指挥。",
  Arcana: "辨认法术、魔法物品、异怪与位面相关的知识。",
  Athletics: "攀爬、游泳、跳跃，以及靠力气推拉重物。",
  Deception: "说谎、伪装和误导，把别人带进错误的判断。",
  History: "回忆王国、战争、家族与古代事件。",
  Insight: "读懂对方的情绪与动机，判断他是否在说谎。",
  Intimidation: "用气势、威胁和压迫感逼对方退让。",
  Investigation: "搜证、推理，从细节里拼出事情的真相。",
  Medicine: "稳定濒死同伴、诊断疾病与处理伤口。",
  Nature: "辨认动植物、地形和天气留下的痕迹。",
  Perception: "留意声音、气味、埋伏与藏起来的东西。",
  Performance: "唱歌、演奏、演讲或演戏，用表现打动观众。",
  Persuasion: "用道理、诚意和谈判让对方接受你的提议。",
  Religion: "了解神祇、教义、仪式与不死生物。",
  "Sleight of Hand": "扒窃、藏东西、拆陷阱，完成精细的手上功夫。",
  Stealth: "藏身、潜行，不发出声响地移动。",
  Survival: "追踪、觅食、辨向，在荒野里活下来。",
};

export function rulesetKey(value) {
  const raw = String(value || "").toLowerCase();
  if (raw.includes("dnd") || raw.includes("d&d") || raw === "5e") return "dnd5e";
  return "coc7e";
}

export function dndSkillInfo(name, skillCatalog) {
  const raw = String(name || "").trim();
  if (!raw) return null;
  const wanted = raw.toLowerCase();
  for (const entry of asArray(skillCatalog)) {
    if (!entry || typeof entry !== "object") continue;
    const en = String(entry.name || "");
    const zh = String(entry.name_zh || entry.name_zh_cn || "");
    if (en.toLowerCase() === wanted || zh === raw) {
      return {
        name: en || raw,
        zh: zh || en || raw,
        ability: String(entry.ability || "").toUpperCase(),
      };
    }
  }
  const found = Object.entries(DND_SKILL_ZH).find(
    ([en, info]) => en.toLowerCase() === wanted || info.zh === raw
  );
  if (found) return { name: found[0], zh: found[1].zh, ability: found[1].ability };
  return null;
}

export function cocCatalogSkill(name, skillCatalog) {
  const raw = String(name || "").trim();
  if (!raw) return null;
  for (const entry of asArray(skillCatalog)) {
    if (!entry || typeof entry !== "object") continue;
    const zh = String(entry.name_zh || entry.name || "");
    const en = String(entry.name || "");
    if (zh === raw || en === raw || en.toLowerCase() === raw.toLowerCase()) {
      return { name: zh || en || raw, base: asNumber(entry.base ?? entry.base_value, NaN) };
    }
  }
  return null;
}

export function cocSkillValue(sheet, name, skillCatalog) {
  if (!sheet || typeof sheet !== "object") return null;
  const raw = String(name || "").trim();
  const entries = skillEntries(sheet.skills);
  const found = entries.find((entry) => entry.name === raw || entry.label === raw);
  if (found) return found.value;
  const catalogEntry = cocCatalogSkill(raw, skillCatalog);
  if (catalogEntry && Number.isFinite(catalogEntry.base)) return catalogEntry.base;
  const base = COC_SKILL_BASE_FALLBACK[raw];
  return Number.isFinite(base) ? base : null;
}

export function cocCheckTiers(value) {
  const normal = Math.floor(asNumber(value, 0));
  return { normal, hard: Math.floor(normal / 2), extreme: Math.floor(normal / 5) };
}

export function sheetAbilityRaw(sheet, code) {
  if (!sheet || typeof sheet !== "object") return null;
  const attrs = sheet.attributes || sheet.abilities || sheet.ability_scores || {};
  const key = String(code || "").toUpperCase();
  const zh = DND_ABILITY_ZH[key];
  const raw = attrs[key] ?? attrs[key.toLowerCase()] ?? (zh ? attrs[zh] : undefined);
  if (raw === null || raw === undefined || raw === "") return null;
  const n = Number(raw);
  return Number.isFinite(n) ? n : null;
}

export function sheetAbilityModifier(sheet, code) {
  const raw = sheetAbilityRaw(sheet, code);
  if (raw === null) return null;
  return raw >= 6 ? Math.floor((raw - 10) / 2) : raw;
}

export function plainSkillDescription(name, ruleset, skillCatalog) {
  if (rulesetKey(ruleset) === "dnd5e") {
    const info = dndSkillInfo(name, skillCatalog);
    return (info && DND_SKILL_GUIDE[info.name]) || "用这项技能应对相应的冒险挑战。";
  }
  const catalogEntry = cocCatalogSkill(name, skillCatalog);
  const key = String(name || (catalogEntry && catalogEntry.name) || "");
  return COC_SKILL_GUIDE[key] || "这项技能用于应对相应的调查或行动挑战。";
}

export function spellEntryById(spellCatalog, id) {
  const wanted = String(id || "");
  if (!wanted) return null;
  const wantedKey = wanted.toLowerCase().replace(/[\s_]+/g, "-");
  return (
    asArray(spellCatalog).find((spell) => {
      if (!spell || typeof spell !== "object") return false;
      const candidate = String(spell.id ?? spell.spell_id ?? spell.name ?? "");
      return (
        candidate === wanted ||
        candidate.toLowerCase().replace(/[\s_]+/g, "-") === wantedKey
      );
    }) || null
  );
}

export function spellLevelLabel(level) {
  const n = asNumber(level, 0);
  return n === 0 ? "戏法" : `${n}环`;
}

export function statusInfo(status) {
  const raw = String(status || "alive").toLowerCase();
  if (["dead", "deceased", "killed"].includes(raw)) return { label: "已死亡", cls: "is-dead" };
  if (["unconscious", "dying", "down", "incapacitated"].includes(raw)) return { label: "濒死", cls: "is-dying" };
  if (["mad", "insane", "madness"].includes(raw)) return { label: "疯狂", cls: "is-mad" };
  if (["fled", "escaped"].includes(raw)) return { label: "已逃离", cls: "is-dead" };
  return { label: "存活", cls: "" };
}

/* ------------------------------------------------------------------ */
/* Topbar model pill                                                   */
/* ------------------------------------------------------------------ */

export function modelPillState(config) {
  const status = modelStatus(config);
  return {
    ...status,
    dotClass: status.connected ? "is-green" : "is-amber",
  };
}

export function syncModelPill(config) {
  if (typeof document === "undefined") return null;
  const pill = document.getElementById("model-status-pill");
  const dot = document.getElementById("model-status-dot");
  const text = document.getElementById("model-status-text");
  const info = modelPillState(config);
  if (dot) dot.className = `status-dot ${info.dotClass}`;
  if (text) text.textContent = info.label;
  if (pill) {
    pill.title = info.detail || info.label;
    pill.dataset.mode = info.mode;
  }
  return info;
}

/* ------------------------------------------------------------------ */
/* Lobby: module cards & session rows                                  */
/* ------------------------------------------------------------------ */

export function renderModuleCard(module, { selected = false } = {}) {
  const ruleset = module.ruleset === "dnd5e" ? "dnd5e" : "coc7e";
  const moduleId = module.id ?? module.module_id ?? "";
  const title = escapeHtml(module.title || "未命名模组");
  const teaser = escapeHtml(module.teaser || module.description || "一段等待被揭开的秘密。");
  const skills = asArray(module.recommended_skills)
    .slice(0, 4)
    .map((skill) => `<span class="skill-chip">${escapeHtml(skill)}</span>`)
    .join("");
  const turns = module.estimated_turns ?? module.estimatedTurns ?? "12–18";
  const isBlind = Boolean(module.is_blind_import || module.isBlindImport || module.blind_import);
  return `<button type="button" class="module-card${selected ? " is-selected" : ""}" data-module-id="${escapeHtml(moduleId)}" aria-pressed="${selected ? "true" : "false"}">
    <span class="module-card-top">
      <span class="module-badges">
        <span class="badge-ruleset ${ruleset}">${rulesetLabel(ruleset)}</span>
        ${isBlind ? '<span class="badge-blind">盲跑已编译</span>' : ""}
      </span>
      <span class="module-turn-est">约 ${escapeHtml(turns)} 回合</span>
    </span>
    <span class="module-title">${title}</span>
    <span class="module-teaser">${teaser}</span>
    <span class="module-card-foot">
      <span class="module-skills">${skills}</span>
      <span class="module-select-hint">${selected ? "已选中" : "选择此案"}</span>
    </span>
  </button>`;
}

export function renderModuleList(modules, selectedId) {
  const list = asArray(modules);
  if (!list.length) return '<div class="empty-hint">档案室里暂时没有模组。试试盲跑导入一份原文。</div>';
  return list
    .map((module) => {
      const id = module.id ?? module.module_id ?? "";
      return renderModuleCard(module, { selected: String(id) === String(selectedId) });
    })
    .join("");
}

const SESSION_STATUS_LABELS = {
  active: "进行中",
  waiting_reaction: "等待抉择",
  ended: "已结团",
};

export function renderSessionRow(session) {
  const sessionId = session.session_id ?? session.id ?? "";
  const title = escapeHtml(session.module_title || session.title || session.module?.title || "未命名存档");
  const status = String(session.status || "active");
  const statusLabel = SESSION_STATUS_LABELS[status] || status;
  const turn = session.current_turn ?? session.turn_number ?? session.turn_count ?? 0;
  const moduleId = session.module_id ?? "";
  const forkedFrom = session.forked_from_session_id || session.forked_from;
  const forkTurn = session.forked_at_turn ?? session.forked_turn;
  const forkedTag = forkedFrom ? `<span class="session-fork-tag">分叉自 #${escapeHtml(forkTurn ?? "?")}</span>` : "";
  return `<li class="session-row" data-session-id="${escapeHtml(sessionId)}">
    <button type="button" class="session-row-main" data-session-open="${escapeHtml(sessionId)}" data-module-id="${escapeHtml(moduleId)}" aria-label="继续存档 ${title}">
      <span class="session-row-title">${title}</span>
      <span class="session-row-meta">
        <span class="session-status ${escapeHtml(status)}">${escapeHtml(statusLabel)}</span>
        <span>第 ${escapeHtml(turn)} 回合</span>
        ${forkedTag}
      </span>
    </button>
    <div class="session-row-actions">
      <button type="button" class="btn btn-ghost btn-xs btn-resume" data-session-open="${escapeHtml(sessionId)}" data-module-id="${escapeHtml(moduleId)}">继续跑团</button>
      <button type="button" class="btn btn-ghost btn-xs btn-session-delete" data-session-delete="${escapeHtml(sessionId)}" data-session-title="${title}" aria-label="删除存档 ${title}" title="删除此存档">删除</button>
    </div>
  </li>`;
}

export function renderSessionList(sessions) {
  const list = asArray(sessions);
  if (!list.length) return '<li class="empty-hint">暂无存档。开一桌新的吧。</li>';
  return list.map(renderSessionRow).join("");
}

/* ------------------------------------------------------------------ */
/* Stat bars & derived summaries                                       */
/* ------------------------------------------------------------------ */

export function percentage(value, max) {
  const v = asNumber(value, 0);
  const m = asNumber(max, 0);
  if (m <= 0) return 0;
  return clamp(Math.round((v / m) * 1000) / 10, 0, 100);
}

export function renderStatBar({ label, value, max, kind = "hp", icon = "", low = false, compact = false }) {
  const pct = percentage(value, max);
  const isLow = low || pct <= 25;
  return `<div class="stat-bar ${escapeHtml(kind)}${isLow ? " is-low" : ""}${compact ? " is-compact" : ""}" style="--bar-fill:${pct}%">
    <div class="stat-bar-head">
      <span class="stat-label">${icon ? `<span class="stat-icon">${escapeHtml(icon)}</span>` : ""}${escapeHtml(label)}</span>
      <span class="stat-value">${escapeHtml(value)} / ${escapeHtml(max)}</span>
    </div>
    <div class="stat-track"><div class="stat-fill"></div></div>
  </div>`;
}

export function updateStatBar(el, value, max) {
  if (!el) return;
  const pct = percentage(value, max);
  const valueEl = el.querySelector(".stat-value");
  if (valueEl) valueEl.textContent = `${value} / ${max}`;
  el.style.setProperty("--bar-fill", `${pct}%`);
  el.classList.toggle("is-low", pct <= 25);
}

function emptyDerived(text = "派生数值将在填写属性后实时计算。") {
  return `<span class="derived-placeholder">${escapeHtml(text)}</span>`;
}

function pick(...values) {
  for (const value of values) {
    if (value !== undefined && value !== null && value !== "") return value;
  }
  return undefined;
}

/** Normalize derive endpoint responses (CharacterState-shaped or nested). */
export function unwrapDerived(raw) {
  if (!raw || typeof raw !== "object") return {};
  const nested = raw.character || raw.sheet || raw.derived || raw.stats || raw.result || raw.data;
  if (nested && typeof nested === "object" && !Array.isArray(nested)) {
    return { ...raw, ...nested };
  }
  return raw;
}

function spellSlotSummary(source) {
  const slots = source && typeof source === "object" ? source : {};
  const entries = Object.entries(slots)
    .map(([level, count]) => [Number(level), asNumber(count, 0)])
    .filter(([level, count]) => Number.isFinite(level) && count > 0)
    .sort((a, b) => a[0] - b[0]);
  if (!entries.length) return "";
  return entries.map(([level, count]) => `${level}环×${count}`).join(" · ");
}

/* ------------------------------------------------------------------ */
/* Character builders (CoC 3x3 attributes / D&D steppers)              */
/* ------------------------------------------------------------------ */

export const COC_ATTRIBUTE_LABELS = [
  ["STR", "力量"],
  ["CON", "体质"],
  ["SIZ", "体型"],
  ["DEX", "敏捷"],
  ["APP", "外貌"],
  ["INT", "智力"],
  ["POW", "意志"],
  ["EDU", "教育"],
  ["LUCK", "幸运"],
];

export const COC_CORE_SKILL_ORDER = ["侦查", "图书馆使用", "心理学", "话术", "聆听", "撬锁", "格斗", "急救"];

export function renderCocAttributeGrid(attributes = {}, meta = COC_ATTRIBUTE_LABELS) {
  const attrs = attributes && typeof attributes === "object" ? attributes : {};
  return meta
    .map(([key, zh]) => {
      const value = asNumber(attrs[key], 0);
      return `<div class="attr-cell">
        <label for="coc-attr-${escapeHtml(key)}">
          <span class="attr-code">${escapeHtml(key)}</span>
          <span class="attr-name">${escapeHtml(zh)}</span>
        </label>
        <input id="coc-attr-${escapeHtml(key)}" type="number" inputmode="numeric" min="1" max="99" step="1" value="${escapeHtml(value)}" data-coc-attr="${escapeHtml(key)}" aria-label="${escapeHtml(zh)} ${escapeHtml(key)}">
      </div>`;
    })
    .join("");
}

export function renderCocSkillSliders(
  skills = {},
  { order = COC_CORE_SKILL_ORDER, bases = {}, occupationSkills = [] } = {}
) {
  const values = skills && typeof skills === "object" ? skills : {};
  const occSet = new Set(asArray(occupationSkills).map((item) => String(item || "").trim()));
  return asArray(order)
    .map((name) => {
      const base = asNumber(bases[name] ?? 5, 5);
      const value = asNumber(values[name] ?? base, base);
      const maxVal = Math.max(90, Math.min(99, value));
      const fill = Math.max(0, Math.min(100, Math.round((value / maxVal) * 100)));
      const isOcc = occSet.has(String(name));
      return `<div class="skill-slider-row${isOcc ? " is-occ" : ""}" data-skill-row="${escapeHtml(name)}">
        <span class="skill-label" title="${escapeHtml(name)}">${escapeHtml(name)}${isOcc ? '<span class="skill-occ-tag">本职</span>' : ""}<span class="skill-base">${escapeHtml(base)}</span></span>
        <input type="range" min="1" max="${escapeHtml(maxVal)}" step="1" value="${escapeHtml(value)}" data-coc-skill="${escapeHtml(name)}" aria-label="${escapeHtml(name)} 技能值" style="--fill:${fill}%">
        <span class="skill-value${value > base ? " is-boosted" : ""}">${escapeHtml(value)}</span>
      </div>`;
    })
    .join("");
}

export const DND_ABILITY_LABELS = [
  ["STR", "力量"],
  ["DEX", "敏捷"],
  ["CON", "体质"],
  ["INT", "智力"],
  ["WIS", "感知"],
  ["CHA", "魅力"],
];

export function renderDndAbilitySteppers(attributes = {}, castingAbility = "", options = {}) {
  const attrs = attributes && typeof attributes === "object" ? attributes : {};
  const casting = String(castingAbility || "").toUpperCase();
  const bonuses = options && typeof options.bonuses === "object" && options.bonuses ? options.bonuses : {};
  const allowExtended = Boolean(options && options.allowExtended);
  const minScore = allowExtended ? 3 : 8;
  const maxScore = allowExtended ? 20 : 15;
  return DND_ABILITY_LABELS.map(([key, zh]) => {
    const raw = asNumber(attrs[key], 8);
    const baseScore = Math.max(minScore, Math.min(maxScore, raw));
    const bonus = asNumber(bonuses[key], 0);
    const totalScore = Math.min(20, baseScore + bonus);
    const mod = Math.floor((totalScore - 10) / 2);
    const isCasting = casting === key;
    return `<div class="ability-stepper${isCasting ? " is-casting" : ""}" data-ability="${escapeHtml(key)}">
      <div class="ability-stepper-head">
        <span class="ability-label">${escapeHtml(key)} <span class="ability-name-zh">${escapeHtml(zh)}</span></span>
        <span class="ability-head-right">
          ${bonus > 0 ? `<span class="racial-bonus-badge" title="种族/亚种加值 +${escapeHtml(bonus)}">+${escapeHtml(bonus)}</span>` : ""}
          ${isCasting ? '<span class="casting-star" title="职业施法主属性">★</span>' : ""}
        </span>
      </div>
      <div class="ability-stepper-controls">
        <button type="button" class="step-btn" data-ability-step="-1" data-ability-key="${escapeHtml(key)}" aria-label="降低 ${escapeHtml(key)}"${baseScore <= minScore ? " disabled" : ""}>−</button>
        <span class="ability-score" title="${bonus > 0 ? `基础 ${baseScore} + 种族 ${bonus} = ${totalScore}` : `属性 ${totalScore}`}">${escapeHtml(totalScore)}</span>
        <button type="button" class="step-btn" data-ability-step="1" data-ability-key="${escapeHtml(key)}" aria-label="提高 ${escapeHtml(key)}"${baseScore >= maxScore ? " disabled" : ""}>+</button>
      </div>
      <div class="ability-mods"><span>${bonus > 0 ? `基${baseScore} · 修正` : "修正"}</span><span class="ability-mod">${escapeHtml(formatSigned(mod))}</span></div>
    </div>`;
  }).join("");
}

export function renderDndSkillProficiencyPicker(skillChoices = {}, selectedSkills = [], skillCatalog = []) {
  const allowed = asArray(skillChoices?.from).map((s) => String(s || "").trim()).filter(Boolean);
  const limit = Math.max(0, asNumber(skillChoices?.count, 2));
  const selected = new Set(asArray(selectedSkills).map((s) => String(s || "").trim()));
  if (!allowed.length) {
    return '<div class="spell-checklist-empty">当前职业技能列表尚未载入…</div>';
  }
  const atLimit = limit > 0 && selected.size >= limit;
  return allowed
    .map((skillName) => {
      const info = dndSkillInfo(skillName, skillCatalog);
      const zh = info?.zh || skillName;
      const ability = info?.ability || "";
      const checked = selected.has(skillName);
      const disabled = !checked && atLimit;
      return `<label class="dnd-skill-opt${checked ? " is-checked" : ""}${disabled ? " is-disabled" : ""}">
        <input type="checkbox" data-dnd-skill-prof="${escapeHtml(skillName)}"${checked ? " checked" : ""}${disabled ? " disabled" : ""}>
        <span class="dnd-skill-opt-name">${escapeHtml(zh)}</span>
        ${ability ? `<span class="dnd-skill-opt-attr">${escapeHtml(ability)}</span>` : ""}
      </label>`;
    })
    .join("");
}

export function renderDndSpellChecklist(spells, knownIds = []) {
  const list = asArray(spells).filter((spell) => spell && typeof spell === "object");
  if (!list.length) {
    return '<div class="spell-checklist-empty">规则书法术尚未载入…</div>';
  }
  const known = new Set(asArray(knownIds).map(String));
  return list
    .map((spell) => {
      const id = String(spell.id ?? spell.spell_id ?? spell.name ?? "");
      const name = spell.name_zh || spell.zh_name || spell.name || id;
      const level = asNumber(spell.level, 0);
      const levelLabel = level === 0 ? "戏法" : `${level}环`;
      const school = spell.school || spell.school_zh || "";
      return `<label class="spell-option" title="${escapeHtml(spell.description || "")}">
        <input type="checkbox" data-dnd-spell="${escapeHtml(id)}"${known.has(id) ? " checked" : ""}>
        <span class="spell-option-copy">
          <span class="spell-option-name">${escapeHtml(name)}</span>
          <span class="spell-option-meta"><span class="spell-level-tag">${escapeHtml(levelLabel)}</span>${school ? ` · ${escapeHtml(school)}` : ""}</span>
        </span>
      </label>`;
    })
    .join("");
}

export function renderDerivedBar(raw, ruleset = "coc7e") {
  const d = unwrapDerived(raw);
  if (!d || !Object.keys(d).length) return emptyDerived();
  const pills = [];
  const hp = pick(d.hp, d.current_hp, d.hit_points);
  const maxHp = pick(d.max_hp, d.maximum_hp, d.hit_points_max);
  if (hp !== undefined || maxHp !== undefined) {
    pills.push(`<span class="derived-pill hp">HP <b>${escapeHtml(hp ?? "?")}${maxHp !== undefined ? ` / ${escapeHtml(maxHp)}` : ""}</b></span>`);
  }

  if (ruleset === "coc7e") {
    const san = pick(d.san, d.current_san);
    const maxSan = pick(d.max_san, d.sanity_max, d.maximum_san);
    if (san !== undefined || maxSan !== undefined) {
      pills.push(`<span class="derived-pill san">SAN <b>${escapeHtml(san ?? "?")}${maxSan !== undefined ? ` / ${escapeHtml(maxSan)}` : ""}</b></span>`);
    }
    const mp = pick(d.mp, d.current_mp, d.magic_points);
    const maxMp = pick(d.max_mp, d.maximum_mp);
    if (mp !== undefined || maxMp !== undefined) {
      pills.push(`<span class="derived-pill mp">MP <b>${escapeHtml(mp ?? "?")}${maxMp !== undefined ? ` / ${escapeHtml(maxMp)}` : ""}</b></span>`);
    }
    const db = pick(d.damage_bonus, d.db, d.damageBonus);
    if (db !== undefined) pills.push(`<span class="derived-pill">伤害加值 <b>${escapeHtml(db)}</b></span>`);
    const build = pick(d.build, d.build_value);
    if (build !== undefined) pills.push(`<span class="derived-pill">体格 <b>${escapeHtml(build)}</b></span>`);
    const luck = pick(d.luck, d.luck_current);
    if (luck !== undefined) pills.push(`<span class="derived-pill san">幸运 <b>${escapeHtml(luck)}</b></span>`);
  } else {
    const ac = pick(d.ac, d.armor_class);
    if (ac !== undefined) pills.push(`<span class="derived-pill gold">AC <b>${escapeHtml(ac)}</b></span>`);
    const speed = pick(d.speed, d.speed_ft, d.movement);
    if (speed !== undefined) pills.push(`<span class="derived-pill">速度 <b>${escapeHtml(speed)}尺</b></span>`);
    const init = pick(d.initiative, d.initiative_bonus);
    if (init !== undefined) pills.push(`<span class="derived-pill">先攻 <b>${formatSigned(init)}</b></span>`);
    const dc = pick(d.spell_save_dc, d.spellcasting_dc, d.spell_dc);
    if (dc !== undefined) pills.push(`<span class="derived-pill gold">法术豁免 DC <b>${escapeHtml(dc)}</b></span>`);
    const slots = spellSlotSummary(pick(d.max_spell_slots, d.spell_slots));
    if (slots) pills.push(`<span class="derived-pill mp">法术位 <b>${escapeHtml(slots)}</b></span>`);
    const prof = pick(d.proficiency_bonus, d.prof);
    if (prof !== undefined) pills.push(`<span class="derived-pill">熟练 <b>${formatSigned(prof)}</b></span>`);
  }
  return pills.join("") || emptyDerived();
}

/* ------------------------------------------------------------------ */
/* Player sheet                                                        */
/* ------------------------------------------------------------------ */

function renderSpellSlotGems(player) {
  const maxSlots = player && typeof player.max_spell_slots === "object" ? player.max_spell_slots : {};
  const current = player && typeof player.spell_slots === "object" ? player.spell_slots : {};
  const levels = Object.keys(maxSlots).sort((a, b) => Number(a) - Number(b));
  if (!levels.length) return "";
  const gems = [];
  for (const level of levels) {
    const total = asNumber(maxSlots[level], 0);
    if (total <= 0) continue;
    const left = asNumber(current[level], total);
    for (let i = 0; i < Math.min(total, 9); i += 1) {
      gems.push(`<span class="slot-gem${i < left ? " lit" : ""}" title="${escapeHtml(level)}环法术位 ${i < left ? "可用" : "已消耗"}"></span>`);
    }
  }
  if (!gems.length) return "";
  return `<span class="spell-slot-gems" role="img" aria-label="法术位">${gems.join("")}</span>`;
}

export function cocDamageBonusAndBuild(player) {
  const explicitDb = player?.damage_bonus ?? player?.db;
  const explicitBuild = player?.build;
  if (explicitDb !== undefined && explicitDb !== null && explicitBuild !== undefined && explicitBuild !== null) {
    return { db: String(explicitDb), build: Number(explicitBuild) };
  }
  const str = sheetAbilityRaw(player, "STR");
  const siz = sheetAbilityRaw(player, "SIZ");
  if (str === null || siz === null) return null;
  const total = str + siz;
  const table = [
    [64, "-2", -2],
    [84, "-1", -1],
    [124, "0", 0],
    [164, "+1D4", 1],
    [204, "+1D6", 2],
    [284, "+2D6", 3],
    [364, "+3D6", 4],
    [444, "+4D6", 5],
    [524, "+5D6", 6],
  ];
  for (const [maxSum, db, build] of table) {
    if (total <= maxSum) return { db, build };
  }
  return { db: "+6D6", build: 7 };
}

function renderDeathSaveDots(count, cls) {
  const filled = clamp(asNumber(count, 0), 0, 3);
  let out = "";
  for (let i = 0; i < 3; i += 1) {
    out += `<span class="death-dot ${cls}${i < filled ? " is-filled" : ""}" aria-hidden="true"></span>`;
  }
  return out;
}

export function renderPlayerSheet(
  player,
  { ruleset = "coc7e", spellCatalog = [], skillCatalog = [], ended = false, resting = false } = {}
) {
  if (!player || typeof player !== "object") {
    return `<div class="sheet-card"><div class="empty-card-hint">角色卡尚未载入。</div></div>`;
  }
  const status = statusInfo(player.status);
  const name = escapeHtml(player.name || "无名调查员");
  const occupation = player.occupation || player.class_name || player.class || "";
  const race = player.race || "";
  const isDnd = rulesetKey(ruleset) === "dnd5e";
  const subParts = [];
  if (occupation) subParts.push(escapeHtml(occupation));
  if (race) subParts.push(escapeHtml(race));
  if (isDnd && player.level) subParts.push(`Lv.${escapeHtml(player.level)}`);
  const sub = subParts.join('<span class="dot-sep">·</span>');
  const hpValue = asNumber(player.hp, 0);
  const hpMax = asNumber(player.max_hp, hpValue);
  const tempHp = Math.max(0, asNumber(player.temp_hp, 0));
  const conditions = asArray(player.conditions);
  const conditionHtml = conditions.length
    ? `<div class="condition-strip">${conditions
        .map((cond) => {
          if (typeof cond === "string") {
            return `<span class="condition-pill">${escapeHtml(cond)}</span>`;
          }
          const nameText = cond.condition || cond.name || "状态";
          const duration = cond.duration_turns ?? cond.duration;
          const concentration = cond.requires_concentration || cond.concentration;
          return `<span class="condition-pill">${concentration ? "◈ " : ""}${escapeHtml(nameText)}${duration !== undefined && duration !== null ? `<span class="condition-duration">·${escapeHtml(duration)}轮</span>` : ""}</span>`;
        })
        .join("")}</div>`
    : "";

  const stats = [
    renderStatBar({
      label: tempHp > 0 ? `生命 (+${tempHp} 临时)` : "生命",
      value: hpValue,
      max: hpMax,
      kind: "hp",
      icon: "❤",
    }),
  ];

  if (!isDnd) {
    const san = asNumber(player.san, 0);
    const maxSan = asNumber(player.max_san, san);
    stats.push(renderStatBar({ label: "理智", value: san, max: maxSan, kind: "san", icon: "◉" }));
  }

  const pills = [];
  if (!isDnd) {
    if (player.luck !== undefined && player.luck !== null) {
      pills.push(`<span class="mini-stat luck">幸运 <b>${escapeHtml(player.luck)}</b></span>`);
    }
    if (player.mp !== undefined && player.mp !== null) {
      pills.push(`<span class="mini-stat">MP <b>${escapeHtml(player.mp)}</b>${player.max_mp !== undefined ? ` / ${escapeHtml(player.max_mp)}` : ""}</span>`);
    }
    const dbInfo = cocDamageBonusAndBuild(player);
    if (dbInfo) {
      pills.push(`<span class="mini-stat db" title="伤害加值 / 体格">DB <b>${escapeHtml(dbInfo.db)}</b> · 体格 <b>${escapeHtml(dbInfo.build)}</b></span>`);
    }
    if (player.speed !== undefined && player.speed !== null && Number(player.speed) > 0) {
      pills.push(`<span class="mini-stat">MOV <b>${escapeHtml(player.speed)}</b></span>`);
    }
  } else {
    if (player.ac !== undefined && player.ac !== null) {
      pills.push(`<span class="mini-stat ac">🛡 AC <b>${escapeHtml(player.ac)}</b></span>`);
    }
    if (tempHp > 0) {
      pills.push(`<span class="mini-stat temp-hp">临时HP <b>+${escapeHtml(tempHp)}</b></span>`);
    }
    if (player.speed !== undefined && player.speed !== null) {
      pills.push(`<span class="mini-stat speed">速度 <b>${escapeHtml(player.speed)}尺</b></span>`);
    }
    const level = Math.max(1, asNumber(player.level, 1));
    const hitDice = player.hit_dice_remaining ?? player.hit_dice;
    if (hitDice !== undefined && hitDice !== null) {
      pills.push(`<span class="mini-stat hit-dice" title="短休可消耗生命骰回复生命">生命骰 <b>${escapeHtml(hitDice)} / ${escapeHtml(level)}</b></span>`);
    }
    const resMax = asNumber(player.class_resource_max ?? player.max_class_resource, 0);
    const resCur = asNumber(player.class_resource_current ?? player.class_resource, 0);
    if (resMax > 0) {
      const resName = String(player.class_resource_name || "职业资源");
      pills.push(`<span class="mini-stat class-res" title="${escapeHtml(resName)}">${escapeHtml(resName)} <b>${escapeHtml(resCur)}/${escapeHtml(resMax)}</b></span>`);
    }
    const gold = player.gold ?? 0;
    pills.push(`<span class="mini-stat gold">金币 <b>${escapeHtml(gold)} GP</b>${renderSpellSlotGems(player)}</span>`);
    if (player.xp !== undefined && player.xp !== null && Number(player.xp) > 0) {
      pills.push(`<span class="mini-stat xp">XP <b>${escapeHtml(player.xp)}</b></span>`);
    }
  }

  let concentrationHtml = "";
  if (isDnd && player.concentration) {
    const concText =
      typeof player.concentration === "object"
        ? player.concentration.spell_name || player.concentration.name || player.concentration.spell_id || "法术"
        : String(player.concentration);
    const concSpell = spellEntryById(spellCatalog, concText);
    const concLabel = (concSpell && (concSpell.name_zh || concSpell.zh_name || concSpell.name)) || concText;
    concentrationHtml = `<div class="concentration-banner" role="status"><span class="conc-icon">◈</span>专注维持中：<b>${escapeHtml(concLabel)}</b></div>`;
  }

  let deathSavesHtml = "";
  if (isDnd) {
    const dsObj = player.death_saves && typeof player.death_saves === "object" ? player.death_saves : null;
    const succ = asNumber(dsObj?.successes ?? dsObj?.success ?? player.death_saves_success, 0);
    const fail = asNumber(dsObj?.failures ?? dsObj?.failure ?? player.death_saves_failure, 0);
    if (hpValue <= 0 || succ > 0 || fail > 0 || status.cls === "is-dying") {
      deathSavesHtml = `<div class="death-saves-strip" aria-label="死亡豁免">
        <span class="death-saves-label">死亡豁免</span>
        <span class="death-saves-group">成功 ${renderDeathSaveDots(succ, "is-ok")}</span>
        <span class="death-saves-group">失败 ${renderDeathSaveDots(fail, "is-fail")}</span>
      </div>`;
    }
  }

  let restActionsHtml = "";
  if (isDnd) {
    const isDead = status.cls === "is-dead";
    const disabledAttr = ended || isDead || resting ? " disabled" : "";
    restActionsHtml = `<div class="sheet-rest-row" role="group" aria-label="休整恢复">
      <button type="button" class="btn btn-ghost btn-xs rest-btn" data-session-rest="short"${disabledAttr} title="消耗生命骰恢复生命，回复短休职业资源与魔契法术位">🏕 短休</button>
      <button type="button" class="btn btn-ghost btn-xs rest-btn" data-session-rest="long"${disabledAttr} title="回满生命、全部法术位、职业资源与至少一半生命骰">🌙 长休</button>
    </div>`;
  }

  const skills = skillEntries(player.skills)
    .filter((s) => !String(s.name).startsWith("save:"))
    .sort((a, b) => b.value - a.value);
  const skillHtml = skills.length
    ? `<details class="sheet-skills">
        <summary>核心技能速查 <span class="muted">${skills.length}</span></summary>
        <div class="skill-mini-grid">
          ${skills
            .map((s) => {
              const info = isDnd ? dndSkillInfo(s.name, skillCatalog) : null;
              const label = (info && info.zh) || s.label || s.name;
              const ability = (info && info.ability) || s.ability || "";
              const value = isDnd ? formatSigned(s.value) : s.value;
              return `<button type="button" class="skill-mini skill-inspect" data-skill-inspect="${escapeHtml(s.name)}" title="查看技能说明：${escapeHtml(label)}" aria-label="查看技能说明：${escapeHtml(label)}">
                <span class="skill-mini-name">${escapeHtml(label)}${ability ? ` <em class="muted">(${escapeHtml(ability)})</em>` : ""}</span>
                <span class="skill-mini-value">${escapeHtml(value)}</span>
              </button>`;
            })
            .join("")}
        </div>
      </details>`
    : "";

  let spellHtml = "";
  if (isDnd) {
    const chips = asArray(player.known_spells)
      .map((rawId) => {
        const id = String(rawId ?? "").trim();
        if (!id) return "";
        const spell = spellEntryById(spellCatalog, id);
        const label = (spell && (spell.name_zh || spell.zh_name || spell.name)) || id;
        const level = spell ? spellLevelLabel(spell.level) : "";
        return `<button type="button" class="spell-chip" data-spell-inspect="${escapeHtml(id)}" title="查看法术说明：${escapeHtml(label)}" aria-label="查看法术说明：${escapeHtml(label)}">
          <span class="spell-chip-name">${escapeHtml(label)}</span>${level ? `<span class="spell-chip-level">${escapeHtml(level)}</span>` : ""}
        </button>`;
      })
      .filter(Boolean);
    if (chips.length) {
      spellHtml = `<div class="sheet-spells">
        <div class="sheet-spells-label">已知法术</div>
        <div class="spell-chip-row">${chips.join("")}</div>
      </div>`;
    }
  }

  return `<section class="sheet-card" aria-label="主角人物卡">
    <div class="sheet-top">
      <div>
        <h2 class="sheet-name">${name}</h2>
        <div class="sheet-sub">${sub || escapeHtml(rulesetLabel(ruleset))}</div>
      </div>
      <span class="status-pill ${status.cls}">${escapeHtml(status.label)}</span>
    </div>
    <div class="stat-stack">${stats.join("")}</div>
    ${pills.length ? `<div class="sheet-pill-row">${pills.join("")}</div>` : ""}
    ${concentrationHtml}
    ${deathSavesHtml}
    ${conditionHtml}
    ${restActionsHtml}
    ${skillHtml}
    ${spellHtml}
    <div class="sheet-inspector hidden" id="sheet-inspector" aria-live="polite"></div>
  </section>`;
}

/* ------------------------------------------------------------------ */
/* Companion card                                                      */
/* ------------------------------------------------------------------ */

export function renderCompanionCard(companion, { ended = false, hoReveal = "", present = true } = {}) {
  if (!companion || typeof companion !== "object" || !companion.name) {
    return `<section class="companion-card" aria-label="AI 队友">
      <div class="empty-card-hint">本局未启用 AI 队友，或队友尚未登场。</div>
    </section>`;
  }
  const status = statusInfo(companion.status);
  const name = escapeHtml(companion.name);
  const role = escapeHtml(companion.role || "独立秘密身份 AI 队友");
  const alive = status.label === "存活";
  const isPresent = present && alive;
  const hp = asNumber(companion.hp, 0);
  const maxHp = asNumber(companion.max_hp, hp);
  const trust = asNumber(companion.trust, 50);
  const top = skillByName(companion.skills, ["力量", "图书馆", "急救", "侦查", "运动"]);
  const skillLine = top.length
    ? `<div class="companion-skill-line">${top.map((s) => `<b>${escapeHtml(s.label || s.name)}</b> ${escapeHtml(s.value)}`).join(" · ")}</div>`
    : "";
  const hoUnlocked = ended && !companion.ho_locked;
  const hoHtml = hoUnlocked
    ? `<div class="ho-pill is-unlocked">✦ 隐藏身份 HO 已揭晓 · 信任 ${escapeHtml(trust)}</div>${
        hoReveal ? `<div class="ho-reveal">${escapeHtml(hoReveal)}</div>` : ""
      }`
    : `<div class="ho-pill">🔒 隐藏身份 HO：结团揭晓</div>`;
  return `<section class="companion-card${hoUnlocked ? " is-unlocked" : ""}" aria-label="AI 队友 ${name}">
    <div class="companion-top">
      <span class="companion-avatar" aria-hidden="true">${escapeHtml(firstChar(companion.name))}</span>
      <div class="companion-meta">
        <div class="companion-name">${name}</div>
        <div class="companion-role">${role}</div>
      </div>
      <span class="presence-badge${isPresent ? "" : " is-away"}">${isPresent ? "在场" : "不在当前房间"}</span>
    </div>
    <div class="companion-stats">
      ${renderStatBar({ label: "生命", value: hp, max: maxHp, kind: "hp", compact: true })}
      ${skillLine}
      <div class="trust-row">
        ${renderStatBar({ label: "信任", value: trust, max: 100, kind: "trust", compact: true })}
      </div>
    </div>
    ${hoHtml}
    <button type="button" class="btn btn-teal btn-sm companion-delegate-btn" data-companion-delegate="1">让队友行动 / 顶在前面</button>
  </section>`;
}

/* ------------------------------------------------------------------ */
/* Inventory                                                           */
/* ------------------------------------------------------------------ */

export function describeItemEffect(item) {
  if (!item || typeof item !== "object") return "";
  if (typeof item.description === "string" && item.description.trim()) return item.description.trim();
  const effects = item.effects;
  if (typeof effects === "string" && effects.trim()) return effects.trim();
  if (effects && typeof effects === "object") {
    const parts = Object.entries(effects)
      .filter(([, value]) => value !== null && value !== undefined && value !== "")
      .map(([key, value]) => {
        const labelMap = {
          hp: "恢复生命",
          san: "恢复理智",
          mp: "恢复魔法",
          luck: "幸运",
          ac: "AC",
          damage: "伤害",
          heal: "治疗",
          light: "照明",
        };
        return `${labelMap[key] || key} ${value}`;
      });
    if (parts.length) return parts.join(" · ");
  }
  if (item.item_type && item.item_type !== "misc") return item.item_type;
  return "随身物品";
}

export function renderInventoryCard(items, { companionName = "" } = {}) {
  const list = asArray(items).filter((item) => item && typeof item === "object");
  const count = list.reduce((sum, item) => sum + Math.max(1, asNumber(item.quantity, 1)), 0);
  const rows = list.length
    ? list
        .map((item) => {
          const itemId = item.item_id ?? item.id ?? item.name ?? "";
          const name = escapeHtml(item.name || item.item_id || "未知物品");
          const qty = Math.max(1, asNumber(item.quantity, 1));
          const effect = escapeHtml(describeItemEffect(item));
          return `<div class="inventory-item" data-item-id="${escapeHtml(itemId)}">
            <div class="inventory-item-main">
              <div class="inventory-item-name">${name}${qty > 1 ? `<span class="item-qty">×${qty}</span>` : ""}</div>
              <div class="inventory-item-effect" title="${effect}">${effect}</div>
            </div>
            <div class="inventory-actions">
              <button type="button" class="item-action use" data-item-action="use" data-item-name="${escapeHtml(item.name || item.item_id || "")}">使用</button>
              <button type="button" class="item-action give" data-item-action="${companionName ? "give" : "drop"}" data-item-name="${escapeHtml(item.name || item.item_id || "")}" title="${companionName ? `交给${escapeHtml(companionName)}` : "放下物品"}">放下/交给队友</button>
            </div>
          </div>`;
        })
        .join("")
    : `<div class="empty-card-hint">背包空空如也。也许该去集市看看。</div>`;
  return `<section class="inventory-card" aria-label="随身背包">
    <div class="inventory-head"><h3>随身背包</h3><span class="inventory-count">${count} 件</span></div>
    <div class="inventory-list">${rows}</div>
  </section>`;
}

/* ------------------------------------------------------------------ */
/* Scene strip                                                         */
/* ------------------------------------------------------------------ */

export function renderExits(exits) {
  return asArray(exits)
    .map((exit) => {
      const roomId = exit.room_id ?? exit.to_room_id ?? exit.id ?? "";
      const name = exit.name || exit.to_room_id || "未知出口";
      const locked = Boolean(exit.locked);
      return `<button type="button" class="scene-chip exit${locked ? " is-locked" : ""}" data-exit-room="${escapeHtml(roomId)}" data-exit-name="${escapeHtml(name)}" data-locked="${locked ? "1" : "0"}" title="${locked ? "上锁" : "可前往"}">${locked ? "🔒" : "🚪"} ${escapeHtml(name)}</button>`;
    })
    .join("");
}

export function renderObjects(objects) {
  return asArray(objects)
    .map((object) => {
      const name = object.name || object.object_id || "可疑物件";
      const locked = Boolean(object.locked);
      const interacted = Boolean(object.interacted);
      return `<button type="button" class="scene-chip object${locked ? " is-locked" : ""}" data-object-name="${escapeHtml(name)}" data-object-id="${escapeHtml(object.object_id ?? "")}" title="${locked ? "似乎上锁了" : interacted ? "已查看" : "可调查"}">${locked ? "🔒" : "🔍"} ${escapeHtml(name)}</button>`;
    })
    .join("");
}

export function renderCombatPill(view) {
  if (!view || !view.in_combat) return "";
  const zones = view.zone_map && typeof view.zone_map === "object"
    ? Object.entries(view.zone_map)
        .map(([entity, zone]) => `${entity}:${zone}`)
        .join(" · ")
    : "";
  return `<span class="combat-pill">⚔ 战斗中${zones ? ` <span class="combat-zones">${escapeHtml(zones)}</span>` : ""}</span>`;
}

/* ------------------------------------------------------------------ */
/* Chronicle cards                                                     */
/* ------------------------------------------------------------------ */

export const STAGES = [
  { index: 1, label: "裁判判定" },
  { index: 2, label: "规则掷骰校验" },
  { index: 3, label: "状态落盘" },
  { index: 4, label: "剧情演绎" },
];

export function actorDisplay(actorId, companionName = "队友") {
  const id = String(actorId || "player");
  if (id === "companion") return `队友·${companionName || "队友"}`;
  return "你";
}

export function renderPlayerDeclaration({ text, actor = "player", companionName = "" } = {}) {
  const isCompanion = String(actor) === "companion";
  const label = isCompanion ? `你委托 ${actorDisplay(actor, companionName)}` : "你";
  return `<div class="chat-msg chat-msg-player is-right chronicle-player" data-msg-role="player">
    <div class="chat-avatar chat-avatar-player" aria-hidden="true">你</div>
    <div class="chat-body">
      <div class="chat-meta">
        <span class="chat-name chronicle-player-actor${isCompanion ? " is-companion" : ""}">${escapeHtml(label)}</span>
        <span class="chat-tag chat-tag-player">玩家</span>
      </div>
      <div class="chat-bubble chat-bubble-player chronicle-player-text">${escapeHtml(text || "")}</div>
    </div>
  </div>`;
}

export function normalizeStage(stage) {
  if (typeof stage === "number") return clamp(Math.round(stage), 1, 4);
  const raw = String(stage ?? "").toLowerCase();
  if (!raw) return 1;
  const num = Number(raw);
  if (Number.isFinite(num) && num >= 1 && num <= 4) return num;
  if (/(referee|judge|adjudicat|裁判|判定)/.test(raw)) return 1;
  if (/(dice|roll|verif|rule|validate|校验|掷骰)/.test(raw)) return 2;
  if (/(commit|state|persist|patch|落盘|状态)/.test(raw)) return 3;
  if (/(narrat|companion|token|story|演绎|叙事)/.test(raw)) return 4;
  return 1;
}

export function renderStageStepper(activeStage = 1, { allDone = false, idle = false } = {}) {
  const active = normalizeStage(activeStage);
  const nodes = STAGES.map((stage) => {
    const isDone = !idle && (allDone || stage.index < active);
    const isActive = !idle && !allDone && stage.index === active;
    return `<span class="step-node${isDone ? " is-done" : ""}${isActive ? " is-active" : ""}" data-step="${stage.index}">
      <span class="step-index">${isDone ? "✓" : stage.index}</span>
      <span class="step-label">${isActive ? "● " : ""}${stage.label}</span>
    </span>`;
  }).join('<span class="step-line" aria-hidden="true"></span>');
  const stateAttr = idle ? 0 : allDone ? 5 : active;
  return `<div class="stage-stepper" aria-label="回合处理进度" data-active-stage="${stateAttr}">${nodes}</div>`;
}

export function updateStageStepper(el, stage, { allDone = false, idle = false } = {}) {
  if (!el) return;
  el.outerHTML = renderStageStepper(stage, { allDone, idle });
}

export function renderStageSlot(activeStage = 1, { allDone = false, idle = false } = {}) {
  return `<div class="stage-slot" id="stage-slot" aria-live="polite" aria-label="回合处理进度槽位">${renderStageStepper(activeStage, { allDone, idle })}</div>`;
}

const TIER_INFO = {
  critical: { label: "大成功", cls: "tier-critical" },
  extreme: { label: "极难成功", cls: "tier-extreme" },
  hard: { label: "困难成功", cls: "tier-hard" },
  regular: { label: "普通成功", cls: "tier-success" },
  success: { label: "普通成功", cls: "tier-success" },
  fail: { label: "失败", cls: "tier-fail" },
  failure: { label: "失败", cls: "tier-fail" },
  fumble: { label: "大失败", cls: "tier-fumble" },
  auto_succeed: { label: "自动通过无需掷骰", cls: "tier-auto" },
  auto: { label: "自动通过无需掷骰", cls: "tier-auto" },
  hidden: { label: "暗骰", cls: "tier-auto" },
  hidden_check: { label: "暗骰", cls: "tier-auto" },
  require_check: { label: "需要检定", cls: "tier-auto" },
  reject_overreach: { label: "越权拦截", cls: "tier-fumble" },
  luck_spent: { label: "幸运改判成功", cls: "tier-success" },
  unknown: { label: "结果未知", cls: "tier-auto" },
};

export function tierInfo(tier) {
  const key = String(tier || "").toLowerCase();
  return TIER_INFO[key] || { label: tier ? String(tier) : "检定完成", cls: "tier-auto" };
}

function comparatorFor(data, ruleset) {
  if (data.comparator) return data.comparator;
  const kind = String(data.kind || data.check_kind || "").toLowerCase();
  const isD20 = /attack|save|d20/.test(kind) || (data.dice_expr && /d20/i.test(String(data.dice_expr)));
  if (isD20) return data.success === false ? "<" : "≥";
  return data.success === false ? ">" : "≤";
}

function normalizeDeltaEntries(stateDelta) {
  if (!stateDelta) return [];
  if (Array.isArray(stateDelta)) {
    return stateDelta
      .map((entry) => {
        if (typeof entry === "string") return { label: entry, cls: "" };
        if (!entry || typeof entry !== "object") return null;
        const label = entry.label || entry.description || entry.message || entry.text;
        if (label) return { label, cls: entry.kind || entry.type || "" };
        return { label: `${entry.stat || entry.key || "状态"} ${formatSigned(entry.delta ?? entry.value ?? 0)}`, cls: entry.stat || entry.key || "" };
      })
      .filter(Boolean);
  }
  if (typeof stateDelta === "object") {
    const map = {
      hp: "生命",
      san: "理智",
      mp: "魔法",
      luck: "幸运",
      gold: "金币",
      clue: "线索",
      item: "物品",
      spell_slot_1: "1环法术位",
      xp: "经验",
    };
    return Object.entries(stateDelta)
      .filter(([, value]) => value !== null && value !== undefined && value !== 0 && value !== "")
      .map(([key, value]) => {
        if (key === "clue" || key === "item" || key === "clues" || key === "items") {
          const list = Array.isArray(value) ? value : [value];
          return { label: `${key === "clue" || key === "clues" ? "获得线索" : "获得"}：${list.join("、")}`, cls: "delta-clue" };
        }
        const n = Number(value);
        const label = map[key] || key;
        if (Number.isFinite(n)) {
          const cls = key === "hp" && n < 0 ? "delta-hp" : key === "gold" ? "delta-gold" : n >= 0 ? "delta-positive" : "delta-negative";
          return { label: `${label} ${n >= 0 ? "+" : ""}${n}`, cls };
        }
        return { label: `${label}：${value}`, cls: "" };
      });
  }
  return [];
}

export function renderDiceCard(data = {}, { companionName = "" } = {}) {
  const ruleset = data.ruleset || "";
  const tier = data.tier || (data.success === true ? "success" : data.is_hidden ? "hidden" : "fail");
  const info = tierInfo(tier);
  const actorId = data.actor_id || data.actor || "player";
  const actorName = data.actor_name || "";
  const isCompanion = String(actorId) === "companion";
  const actorLabel = actorName || (isCompanion ? `队友·${companionName || "队友"}` : ruleset === "dnd5e" ? "主角" : "主角");
  const skill = data.skill_name || data.skill || data.label || data.check_name || (data.kind === "save" ? "豁免检定" : "检定");
  const checkName = data.check_type || data.label || `${ruleset === "dnd5e" ? "D&D" : "CoC"} ${skill}${data.kind === "save" ? "豁免" : "检定"}`;
  const expression = data.dice_expr || data.formula || data.expression || data.dice || "";
  const total = data.total ?? data.kept ?? data.roll ?? data.result;
  const target = data.target ?? data.dc ?? data.target_number ?? data.difficulty;
  const hidden = Boolean(data.is_hidden);
  const cls = info.cls.includes("fumble") ? " fumble" : data.success || ["critical", "extreme", "hard", "regular", "success", "auto_succeed"].includes(String(tier)) ? " success" : "";
  let formula = "";
  if (hidden) {
    formula = `<span class="dice-hidden-note">暗骰 · 结果不会直接展示（${escapeHtml(checkName)}）</span>`;
  } else {
    const comparator = comparatorFor(data, ruleset);
    const parts = [];
    if (expression) parts.push(escapeHtml(expression));
    if (total !== undefined && total !== null) parts.push(`= <b>${escapeHtml(total)}</b>`);
    if (target !== undefined && target !== null) parts.push(`${escapeHtml(comparator)} ${escapeHtml(target)}`);
    formula = `<span class="dice-formula">${parts.join(" ")}</span>`;
  }
  const deltas = normalizeDeltaEntries(data.state_delta ?? data.deltas ?? data.delta);
  const deltaHtml = deltas.length
    ? `<div class="dice-deltas">${deltas
        .map((delta) => `<span class="delta-chip ${escapeHtml(delta.cls)}">${escapeHtml(delta.label)}</span>`)
        .join("")}</div>`
    : "";
  return `<div class="dice-card chat-system-item${cls}" role="group" aria-label="规则掷骰结果">
    <div class="dice-head">
      <span class="actor-badge${isCompanion ? "" : " is-player"}">[${escapeHtml(actorLabel)}]</span>
      <span class="dice-check-name">${escapeHtml(checkName)}</span>
      <span class="tier-badge ${info.cls}">${escapeHtml(info.label)}</span>
    </div>
    <div class="dice-formula-row">${formula}</div>
    ${deltaHtml}
  </div>`;
}

export function renderVerifierNotice(data = {}) {
  const message = data.message || data.reason || data.text || data.detail || "规则校验拦截了这一步行动。";
  const severity = String(data.severity || data.kind || "").toLowerCase();
  const isAmber = /warn|amber|fail_forward|failforward/.test(severity);
  return `<div class="verifier-notice chat-system-item${isAmber ? " is-amber" : ""}" role="status">
    <span class="verifier-icon">${isAmber ? "⚠" : "🛡"}</span>
    <div class="verifier-copy">
      <div class="verifier-title">${isAmber ? "导演提示" : "规则校验拦截"}</div>
      <div class="verifier-text">${escapeHtml(message)}</div>
    </div>
  </div>`;
}

export function renderNarration(text, { streaming = false, elementId = "", speaker = "KP" } = {}) {
  const name = speaker || "KP";
  return `<div class="chat-msg chat-msg-gm is-left narration-card${streaming ? " is-streaming" : ""}" data-msg-role="gm" role="group" aria-label="${escapeHtml(name)} 的叙述"${elementId ? ` data-narration-id="${escapeHtml(elementId)}"` : ""}>
    <div class="chat-avatar chat-avatar-gm" aria-hidden="true">KP</div>
    <div class="chat-body">
      <div class="chat-meta">
        <span class="chat-name">${escapeHtml(name)}</span>
        <span class="chat-tag chat-tag-gm">GM</span>
      </div>
      <div class="chat-bubble chat-bubble-gm"><div class="narration-text">${escapeHtml(text || "")}</div></div>
    </div>
  </div>`;
}

export function renderCompanionDialogue(data = {}, { companionName = "" } = {}) {
  if (typeof data === "string") data = { text: data };
  const name = data.name || data.speaker || companionName || "队友";
  const text = data.public_speech ?? data.text ?? data.speech ?? data.dialogue ?? "";
  const avatar = firstChar(name);
  return `<div class="chat-msg chat-msg-companion is-left companion-dialogue" data-msg-role="companion" role="group" aria-label="${escapeHtml(name)} 的发言">
    <div class="chat-avatar chat-avatar-companion" aria-hidden="true">${escapeHtml(avatar)}</div>
    <div class="chat-body">
      <div class="chat-meta">
        <span class="chat-name companion-dialogue-speaker">${escapeHtml(name)}</span>
        <span class="chat-tag chat-tag-companion">队友</span>
      </div>
      <div class="chat-bubble chat-bubble-companion companion-dialogue-text">${escapeHtml(text)}</div>
    </div>
  </div>`;
}

export function renderCompanionAction(data = {}, { companionName = "" } = {}) {
  if (typeof data === "string") data = { text: data };
  const name = data.name || data.speaker || companionName || "队友";
  const text = data.text ?? data.public_speech ?? data.action ?? data.player_input ?? "";
  return `<div class="chat-msg chat-msg-companion is-left companion-action" data-msg-role="companion" data-companion-action="1" role="group" aria-label="${escapeHtml(name)} 的行动">
    <div class="chat-avatar chat-avatar-companion" aria-hidden="true">${escapeHtml(firstChar(name))}</div>
    <div class="chat-body">
      <div class="chat-meta">
        <span class="chat-name companion-action-speaker">${escapeHtml(name)}</span>
        <span class="chat-tag chat-tag-companion">队友行动</span>
      </div>
      <div class="chat-bubble chat-bubble-companion companion-action-text">${escapeHtml(text)}</div>
    </div>
  </div>`;
}

export function turnBannerState({
  companionEnabled = true,
  companionName = "队友",
  activeTurnActor = "player",
  turnPhase = "awaiting_player",
  inCombat = false,
} = {}) {
  const name = companionName || "队友";
  if (!inCombat) {
    return { hidden: true, cls: "is-hidden", text: "" };
  }
  if (companionEnabled && turnPhase === "companion_consulting") {
    return {
      hidden: false,
      cls: "is-combat is-consulting",
      text: `⚔ 战斗先攻轮 · ${name} 在小队框找你商量…`,
    };
  }
  if (
    companionEnabled &&
    (activeTurnActor === "companion" ||
      turnPhase === "companion_turn" ||
      turnPhase === "combat_turn")
  ) {
    return {
      hidden: false,
      cls: "is-combat is-companion",
      text: `⚔ 战斗先攻轮 · 轮到 ${name}`,
    };
  }
  return { hidden: false, cls: "is-combat is-player", text: "⚔ 战斗先攻轮 · 轮到你" };
}

export function renderTurnBanner(options = {}) {
  const info = turnBannerState(options);
  if (info.hidden) return "";
  return `<span class="turn-banner-dot" aria-hidden="true"></span><span class="turn-banner-text">${escapeHtml(info.text)}</span>`;
}

export function renderTurnHandoff(data = {}, { companionName = "" } = {}) {
  if (typeof data === "string") data = { message: data };
  const nextActor = String(data.next_actor || "");
  const nextName = String(data.next_name || "");
  const fallback =
    nextActor === "companion"
      ? `${nextName || companionName || "队友"}，你这边打算怎么做？`
      : "你这边呢，接下来怎么行动？";
  const message = String(data.message || fallback).trim();
  return renderNarration(message, { speaker: "KP" });
}

export function renderSquadChatMessage(msg = {}, { companionName = "", playerName = "你" } = {}) {
  if (!msg || typeof msg !== "object") return "";
  const text = String(msg.text || "").trim();
  if (!text) return "";
  const isCompanion = String(msg.sender || "player") === "companion";
  const name = String(msg.name || (isCompanion ? companionName || "队友" : playerName || "你"));
  return `<div class="squad-msg ${isCompanion ? "is-companion squad-msg-companion" : "is-player squad-msg-player"}">
    <span class="squad-msg-avatar ${isCompanion ? "squad-avatar-companion" : "squad-avatar-player"}" aria-hidden="true">${escapeHtml(isCompanion ? firstChar(name) : "你")}</span>
    <div class="squad-msg-body">
      <span class="squad-msg-name">${escapeHtml(name)}</span>
      <div class="squad-msg-bubble">${escapeHtml(text)}</div>
    </div>
  </div>`;
}

export function renderSquadChat(squadChat = [], { companionName = "", playerName = "你" } = {}) {
  const list = asArray(squadChat).filter((entry) => entry && typeof entry === "object");
  if (!list.length) {
    return `<div class="squad-empty">还没有小队讨论。同房间时随时在这里商量，绝不推进主回合。</div>`;
  }
  return list
    .map((entry) => renderSquadChatMessage(entry, { companionName, playerName }))
    .join("");
}

export function renderDirectorEvent(data = {}) {
  const text = data.text || data.message || data.description || data.directive || "";
  const title = data.title || data.clock_title || "";
  return `<div class="director-card chat-system-item" role="status">
    <span class="director-icon">🕯</span>
    <div class="director-copy">${title ? `<b>${escapeHtml(title)}</b> · ` : ""}${escapeHtml(text)}</div>
  </div>`;
}

export function renderNotice(text, { error = false } = {}) {
  return `<div class="chronicle-notice chat-system-item${error ? " chronicle-error" : ""}" role="${error ? "alert" : "status"}">${escapeHtml(text)}</div>`;
}

export function renderHistoryTurn(turn = {}, { companionName = "", ruleset = "coc7e" } = {}) {
  if (!turn || typeof turn !== "object") return "";
  const chunks = [];
  const seq = turn.turn_seq;
  if (seq !== undefined && seq !== null && Number(seq) > 0) {
    chunks.push(`<div class="chronicle-turn-divider" data-history-turn="${escapeHtml(seq)}">第 ${escapeHtml(seq)} 回合</div>`);
  }
  const playerInput = String(turn.player_input || "").trim();
  if (playerInput) {
    chunks.push(
      renderPlayerDeclaration({
        text: playerInput,
        actor: turn.acting_entity_id || "player",
        companionName,
      })
    );
  }
  const companionAction = String(turn.companion_action || "").trim();
  if (companionAction) {
    chunks.push(
      renderCompanionAction(
        { name: turn.companion_name || companionName, text: companionAction },
        { companionName }
      )
    );
  }
  for (const roll of asArray(turn.dice_rolls)) {
    if (roll && typeof roll === "object") {
      chunks.push(renderDiceCard({ ruleset, ...roll }, { companionName }));
    }
  }
  for (const notice of asArray(turn.verifier_notices)) {
    if (notice) chunks.push(renderVerifierNotice(typeof notice === "string" ? { message: notice } : notice));
  }
  const narration = String(turn.narration || "").trim();
  if (narration) {
    chunks.push(renderNarration(narration, { streaming: false }));
  }
  const speech = String(turn.companion_speech || "").trim();
  if (speech) {
    chunks.push(
      renderCompanionDialogue(
        { name: turn.companion_name || companionName, public_speech: speech },
        { companionName }
      )
    );
  }
  if (turn.turn_handoff && typeof turn.turn_handoff === "object") {
    chunks.push(renderTurnHandoff(turn.turn_handoff, { companionName }));
  }
  for (const ev of asArray(turn.director_events)) {
    if (ev && typeof ev === "object") {
      chunks.push(renderDirectorEvent(ev));
    }
  }
  return chunks.join("");
}

/* ------------------------------------------------------------------ */
/* Reaction bar                                                        */
/* ------------------------------------------------------------------ */

export function renderReactionBar(pending = {}) {
  const cost = asNumber(pending.luck_cost ?? pending.cost ?? 0, 0);
  const roll = pending.roll ?? pending.rolled ?? "?";
  const target = pending.target ?? pending.skill_value ?? "?";
  const canPush = pending.can_push !== false;
  const prompt =
    pending.prompt ||
    `检定差 ${cost} 点失败！是否花费 ${cost} 点幸运值强行成功，或孤注一掷再赌一次？`;
  return `<div class="reaction-banner" role="alertdialog" aria-label="幸运与孤注一掷抉择" data-reaction-pending="1">
    <div class="reaction-title">✦ ${escapeHtml(prompt)}</div>
    <div class="reaction-detail">掷骰 ${escapeHtml(roll)} · 目标 ${escapeHtml(target)} · 幸运消耗 ${escapeHtml(cost)}</div>
    <div class="reaction-buttons">
      <button type="button" class="btn btn-gold btn-sm" data-reaction="spend_luck">花费幸运成功</button>
      <button type="button" class="btn btn-crimson btn-sm" data-reaction="push_roll"${canPush ? "" : " disabled"}>孤注一掷（高风险重掷）</button>
      <button type="button" class="btn btn-ghost btn-sm" data-reaction="accept">接受失败（触发代价推进）</button>
    </div>
    <div class="reaction-pending-note">抉择完成前，普通行动会被暂时锁住。</div>
  </div>`;
}

/* ------------------------------------------------------------------ */
/* Smart action cards                                                  */
/* ------------------------------------------------------------------ */

const COC_CARD_SKILL_WORDS = Object.keys(COC_SKILL_BASE_FALLBACK);

const ACTION_NO_CHECK_WORDS = [
  "前往",
  "移动到",
  "离开",
  "走进",
  "走出",
  "回到",
  "背包",
  "行囊",
  "物品栏",
  "拿起",
  "放下",
  "交给",
  "递给",
  "收起",
  "闲聊",
  "打招呼",
  "自由交谈",
];

function actionCardText(card) {
  return [card.label, card.title, card.prompt, card.action_text, card.text, card.skill_name, card.skill]
    .filter((value) => value !== undefined && value !== null)
    .join(" ");
}

function cleanCardSkill(raw) {
  return String(raw || "")
    .replace(/^队友[·:：\s]*/u, "")
    .replace(/^(?:你委托|让)[^·。]{0,12}?用/u, "")
    .trim();
}

function findLongestKeyword(text, words) {
  let hit = "";
  for (const word of words) {
    const token = String(word || "");
    if (!token) continue;
    if (text.includes(token) && token.length > hit.length) hit = token;
  }
  return hit;
}

function findDndSkillWord(text) {
  const lower = text.toLowerCase();
  let hit = null;
  for (const [en, info] of Object.entries(DND_SKILL_ZH)) {
    if (lower.includes(en.toLowerCase()) || text.includes(info.zh)) {
      if (!hit || en.length > hit.name.length) hit = { name: en, zh: info.zh, ability: info.ability };
    }
  }
  return hit;
}

function normalizeAbilityCode(raw) {
  const value = String(raw || "").trim();
  if (!value) return "";
  const upper = value.toUpperCase();
  if (DND_ABILITY_ZH[upper]) return upper;
  const english = {
    STRENGTH: "STR",
    DEXTERITY: "DEX",
    CONSTITUTION: "CON",
    INTELLIGENCE: "INT",
    WISDOM: "WIS",
    CHARISMA: "CHA",
  }[upper];
  if (english) return english;
  const found = Object.entries(DND_ABILITY_ZH).find(([, zh]) => zh === value);
  return found ? found[0] : "";
}

function dndSkillModifierFromSheet(sheet, info) {
  if (!sheet || !info) return null;
  const wanted = new Set(
    [info.name, info.zh, info.name && info.name.toLowerCase()]
      .filter(Boolean)
      .map((value) => String(value).toLowerCase())
  );
  const found = skillEntries(sheet.skills).find(
    (entry) =>
      wanted.has(entry.name.toLowerCase()) || wanted.has(String(entry.label || "").toLowerCase())
  );
  if (found) return found.value;
  return sheetAbilityModifier(sheet, info.ability);
}

function buildCocCheckBadge(card, actorSheet, companionName = "", isCompanion = false) {
  const text = actionCardText(card);
  const explicit = cleanCardSkill(card.skill_name || card.skill);
  const sheetSkillNames = skillEntries(actorSheet.skills).map((entry) => entry.name);
  const skill =
    (explicit && cocSkillValue(actorSheet, explicit, null) !== null && explicit) ||
    findLongestKeyword(text, Array.from(new Set([...COC_CARD_SKILL_WORDS, ...sheetSkillNames]))) ||
    "";
  const prefix = isCompanion ? `${actorSheet.name || companionName || "队友"} ` : "";
  if (skill) {
    const value = cocSkillValue(actorSheet, skill, null);
    if (value === null) return null;
    const tiers = cocCheckTiers(value);
    return {
      text: `${prefix}${skill} ${tiers.normal} · 普通≤${tiers.normal} / 困难≤${tiers.hard}`,
    };
  }
  const ability = normalizeAbilityCode(card.ability);
  if (ability) {
    const raw = sheetAbilityRaw(actorSheet, ability);
    if (raw === null) return null;
    const tiers = cocCheckTiers(raw);
    return {
      text: `${prefix}${DND_ABILITY_ZH[ability]} ${tiers.normal} · 普通≤${tiers.normal} / 困难≤${tiers.hard}`,
    };
  }
  return null;
}

function buildDndCheckBadge(card, actorSheet, companionName = "", isCompanion = false) {
  const text = actionCardText(card);
  if (isCompanion) {
    const strMod = sheetAbilityModifier(actorSheet, "STR");
    const acRaw = actorSheet.ac;
    const ac = acRaw === null || acRaw === undefined || acRaw === "" ? NaN : Number(acRaw);
    const parts = [];
    if (strMod !== null) parts.push(`力量 ${formatSigned(strMod)}`);
    if (Number.isFinite(ac)) parts.push(`AC ${Math.floor(ac)}`);
    if (parts.length) {
      return { text: `${actorSheet.name || companionName || "队友"} ${parts.join(" / ")}`, companion: true };
    }
  }
  const explicitInfo = dndSkillInfo(cleanCardSkill(card.skill_name || card.skill), null);
  const info = explicitInfo || findDndSkillWord(text);
  const explicitAbility = normalizeAbilityCode(card.ability);
  const ability = explicitAbility || (!info ? normalizeAbilityCode(findLongestKeyword(text, Object.values(DND_ABILITY_ZH))) : "");
  const parts = [];
  if (ability) {
    const mod = sheetAbilityModifier(actorSheet, ability);
    if (mod !== null) parts.push(`${DND_ABILITY_ZH[ability]}加值 ${formatSigned(mod)}`);
  }
  if (info) {
    const mod = dndSkillModifierFromSheet(actorSheet, info);
    if (mod !== null) parts.push(`${info.zh} ${formatSigned(mod)}`);
  }
  if (parts.length) return { text: parts.join(" · ") };
  if (!explicitAbility && /施放|施法|法术|戏法|咒语/u.test(text)) {
    const attackRaw = actorSheet.spell_attack_bonus;
    const dcRaw = actorSheet.spell_save_dc;
    const attack = attackRaw === null || attackRaw === undefined || attackRaw === "" ? NaN : Number(attackRaw);
    const dc = dcRaw === null || dcRaw === undefined || dcRaw === "" ? NaN : Number(dcRaw);
    const spellParts = [];
    if (Number.isFinite(attack)) spellParts.push(`法术攻击 ${formatSigned(attack)}`);
    if (Number.isFinite(dc)) spellParts.push(`豁免 DC ${Math.floor(dc)}`);
    if (spellParts.length) return { text: spellParts.join(" · ") };
  }
  return null;
}

function actionCheckBadge(card, { ruleset = "coc7e", player = null, companion = null, companionName = "" } = {}) {
  const actorRaw = card.actor || card.actor_id || (String(card.skill_name || "").includes("队友") ? "companion" : "player");
  const isCompanion = String(actorRaw) === "companion";
  const actorSheet = isCompanion ? companion : player;
  if (!actorSheet || typeof actorSheet !== "object") {
    const fallbackText = actionCardText(card);
    return ACTION_NO_CHECK_WORDS.some((word) => fallbackText.includes(word))
      ? { text: "无需掷骰", none: true }
      : null;
  }
  const rs = rulesetKey(ruleset);
  const result =
    rs === "dnd5e"
      ? buildDndCheckBadge(card, actorSheet, companionName, isCompanion)
      : buildCocCheckBadge(card, actorSheet, companionName, isCompanion);
  if (result) {
    if (isCompanion) result.companion = true;
    return result;
  }
  const text = actionCardText(card);
  if (ACTION_NO_CHECK_WORDS.some((word) => text.includes(word))) {
    return { text: "无需掷骰", none: true };
  }
  return null;
}

export function renderActionCards(
  cards,
  { disabled = false } = {}
) {
  const list = asArray(cards).filter((card) => card && typeof card === "object");
  if (!list.length) {
    return `<div class="action-cards-empty">等待下一步线索与行动建议…</div>`;
  }
  return list
    .slice(0, 3)
    .map((card) => {
      const actionText = card.action_text || card.prompt || card.text || card.label || "继续调查";
      const actor = card.actor || card.actor_id || "player";
      return `<button type="button" class="action-card" data-action-text="${escapeHtml(actionText)}" data-action-actor="${escapeHtml(actor)}" title="${escapeHtml(actionText)}" aria-label="${escapeHtml(actionText)}"${disabled ? " disabled" : ""}>
        <span class="action-card-text">${escapeHtml(actionText)}</span>
      </button>`;
    })
    .join("");
}

/* ------------------------------------------------------------------ */
/* Crisis clocks                                                       */
/* ------------------------------------------------------------------ */

function polarPoint(cx, cy, radius, angleDeg) {
  const rad = (angleDeg * Math.PI) / 180;
  return { x: cx + radius * Math.cos(rad), y: cy + radius * Math.sin(rad) };
}

function donutSlicePath(cx, cy, outer, inner, startAngle, endAngle) {
  const sweep = endAngle - startAngle;
  const large = sweep > 180 ? 1 : 0;
  const p1 = polarPoint(cx, cy, outer, startAngle);
  const p2 = polarPoint(cx, cy, outer, endAngle);
  const p3 = polarPoint(cx, cy, inner, endAngle);
  const p4 = polarPoint(cx, cy, inner, startAngle);
  return [
    `M ${p1.x.toFixed(3)} ${p1.y.toFixed(3)}`,
    `A ${outer} ${outer} 0 ${large} 1 ${p2.x.toFixed(3)} ${p2.y.toFixed(3)}`,
    `L ${p3.x.toFixed(3)} ${p3.y.toFixed(3)}`,
    `A ${inner} ${inner} 0 ${large} 0 ${p4.x.toFixed(3)} ${p4.y.toFixed(3)}`,
    "Z",
  ].join(" ");
}

export function normalizeClocks(clocks) {
  if (Array.isArray(clocks)) return clocks.filter((c) => c && typeof c === "object");
  if (clocks && typeof clocks === "object") {
    return Object.entries(clocks)
      .filter(([, value]) => value && typeof value === "object")
      .map(([id, value]) => ({ clock_id: value.clock_id || id, ...value }));
  }
  return [];
}

export function clockVisibility(clock = {}) {
  const raw = String(clock.visibility || "").toLowerCase();
  if (raw === "public" || raw === "foggy" || raw === "hidden") return raw;
  if (clock.visible === false) return "hidden";
  return "public";
}

function renderFoggyClock(clock = {}) {
  return `<div class="clock-block clock-block-foggy" data-clock-id="${escapeHtml(clock.clock_id || clock.id || "")}" data-clock-visibility="foggy">
    <div class="clock-foggy-orb" aria-hidden="true">≈</div>
    <div class="clock-title">不安的气氛</div>
    <div class="clock-desc">某种异样正在暗中聚集，暂时看不清进展。</div>
  </div>`;
}

export function renderClock(clock = {}) {
  const ticks = clamp(asNumber(clock.ticks, 0), 0, 999);
  const maxTicks = Math.max(1, asNumber(clock.max_ticks ?? clock.max, 6));
  const shown = Math.min(ticks, maxTicks);
  const danger = shown / maxTicks >= 0.66;
  const step = 360 / maxTicks;
  const gap = maxTicks > 1 ? Math.min(1.6, step / 8) : 0;
  const slices = [];
  for (let i = 0; i < maxTicks; i += 1) {
    const start = i * step + gap;
    const end = (i + 1) * step - gap;
    const filled = i < shown;
    slices.push(
      `<path class="clock-slice ${filled ? "filled" : "empty"}" d="${donutSlicePath(48, 48, 42, 29, start, end)}"><title>第 ${i + 1} / ${maxTicks} 格${filled ? "（已填充）" : ""}</title></path>`
    );
  }
  const title = escapeHtml(clock.title || "危机时钟");
  const desc = escapeHtml(clock.description || "");
  return `<div class="clock-block" data-clock-id="${escapeHtml(clock.clock_id || clock.id || "")}">
    <div class="clock-svg-wrap">
      <svg viewBox="0 0 96 96" class="clock-svg${danger ? " is-danger" : ""}" role="img" aria-label="${title} ${shown} / ${maxTicks} 格">${slices.join("")}</svg>
      <div class="clock-center">
        <span class="clock-count${danger ? " is-danger" : ""}">${shown} / ${maxTicks}</span>
        <span class="clock-caption">格</span>
      </div>
    </div>
    <div class="clock-title">${title}</div>
    ${desc ? `<div class="clock-desc">${desc}</div>` : ""}
  </div>`;
}

export function renderClocks(clocks) {
  const list = normalizeClocks(clocks).filter(
    (clock) => clockVisibility(clock) !== "hidden" && clock.visible !== false
  );
  if (!list.length) {
    return `<div class="clocks-stack"><div class="clue-board-empty">本模组没有可见的危机时钟。</div></div>`;
  }
  return `<div class="clocks-stack">${list
    .map((clock) => (clockVisibility(clock) === "foggy" ? renderFoggyClock(clock) : renderClock(clock)))
    .join("")}</div>`;
}

/* ------------------------------------------------------------------ */
/* Clue board                                                          */
/* ------------------------------------------------------------------ */

export const CLUE_TIER_INFO = {
  surface: { label: "表层", cls: "tier-surface" },
  deep: { label: "深层", cls: "tier-deep" },
  truth: { label: "真相", cls: "tier-truth" },
};

export function clueTierInfo(tier) {
  return CLUE_TIER_INFO[String(tier || "").toLowerCase()] || { label: "线索", cls: "tier-surface" };
}

function normalizeRefNumber(value) {
  if (value === undefined || value === null || value === "") return null;
  if (typeof value === "number") return value;
  const match = String(value).match(/(\d+)/);
  return match ? Number(match[1]) : null;
}

export function renderClueBoard(clues, lockedCount = 0, { showLocked = true } = {}) {
  const list = asArray(clues).filter((clue) => clue && typeof clue === "object");
  const cards = list.map((clue) => {
    const tier = clueTierInfo(clue.tier || clue.clue_tier);
    const title = clue.title || clue.name || "未命名线索";
    const summary = clue.summary || clue.fact || clue.summary_text || clue.short_detail || clue.detail || "";
    const detail = String(summary || "");
    const shortDetail = detail.length > 180 ? `${detail.slice(0, 180)}…` : detail;
    const refNumber = normalizeRefNumber(clue.ref_turn ?? clue.turn_seq ?? clue.ref ?? clue.turn);
    const refHtml =
      refNumber !== null
        ? `<button type="button" class="clue-ref" data-ref-turn="${refNumber}" title="定位到第 ${refNumber} 回合">[ref:turn_${refNumber}]</button>`
        : `<span class="clue-ref">${escapeHtml(clue.clue_id || "")}</span>`;
    return `<article class="clue-card" data-clue-id="${escapeHtml(clue.clue_id || clue.id || "")}">
      <div class="clue-card-head">
        <span class="clue-title">${escapeHtml(title)}</span>
        <span class="clue-tier ${tier.cls}">${tier.label}</span>
      </div>
      <div class="clue-summary">${escapeHtml(shortDetail)}</div>
      <div class="clue-foot"><span></span>${refHtml}</div>
    </article>`;
  });
  const lockedTotal = Math.max(0, asNumber(lockedCount, 0));
  const lockedCards = [];
  if (showLocked) {
    for (let i = 0; i < Math.min(lockedTotal, 8); i += 1) {
      lockedCards.push(
        `<div class="clue-locked"><span class="lock-icon">🔒</span><span>未知线索 #${list.length + i + 1} — 尚未发掘</span></div>`
      );
    }
  }
  const body = cards.length || lockedCards.length
    ? [...cards, ...lockedCards].join("")
    : `<div class="clue-board-empty">尚未发现任何线索。调查房间、询问 NPC，或让队友帮忙。</div>`;
  return `<section class="clue-board-section" aria-label="侦探线索墙">
    <div class="inspector-section-title">
      <h3>侦探线索墙</h3>
      <span class="meta">${list.length} 已解锁${lockedTotal ? ` · ${lockedTotal} 隐藏` : ""}</span>
    </div>
    <div class="clue-board">${body}</div>
  </section>`;
}

/* ------------------------------------------------------------------ */
/* World facts ledger                                                  */
/* ------------------------------------------------------------------ */

const PREDICATE_LABELS = {
  in_room: "位于",
  room_connected: "连通",
  door_locked: "门锁",
  entity_status: "状态",
  has_item: "持有",
  witnessed: "目击",
  told: "告知",
  knows_fact: "知情",
  clue_unlocked: "线索解锁",
  npc_trust: "信任",
  active_buff: "状态效果",
  commitment: "承诺",
};

function factValueText(value) {
  if (value === null || value === undefined) return "";
  if (typeof value === "boolean") return value ? "是" : "否";
  if (typeof value === "object") {
    try {
      return JSON.stringify(value);
    } catch {
      return String(value);
    }
  }
  return String(value);
}

export function renderFactRow(fact = {}, { expired = false } = {}) {
  const predicate = fact.predicate || fact.key || "";
  const predicateLabel = fact.predicate_label || PREDICATE_LABELS[predicate] || predicate || "事实";
  const subject = fact.subject_id || fact.subject || fact.entity || "";
  const object = factValueText(fact.object_val ?? fact.object ?? fact.value);
  const fallbackLabel = fact.label || fact.description || fact.text;
  const main = fallbackLabel
    ? escapeHtml(fallbackLabel)
    : `${subject ? `<b>${escapeHtml(subject)}</b> · ` : ""}${escapeHtml(predicateLabel)}${object ? `：${escapeHtml(object)}` : ""}`;
  const from = fact.valid_from_turn ?? fact.from_turn ?? fact.valid_from;
  const to = fact.valid_to_turn ?? fact.to_turn ?? fact.valid_to;
  const validity = expired
    ? `Valid T${escapeHtml(from ?? "?")} → T${escapeHtml(to ?? "?")}`
    : from !== undefined && from !== null
      ? `Valid T${escapeHtml(from)} → 现在`
      : "";
  return `<div class="fact-row${expired ? " is-expired" : ""}" data-predicate="${escapeHtml(predicate)}">
    <span class="fact-dot" aria-hidden="true"></span>
    <span class="fact-main">${main}${validity ? `<span class="fact-validity">${validity}</span>` : ""}</span>
  </div>`;
}

export function renderFactsLedger(facts, { showExpired = false } = {}) {
  const isSplit = facts && !Array.isArray(facts) && (Array.isArray(facts.active) || Array.isArray(facts.expired));
  const active = asArray(isSplit ? facts.active : facts);
  const expired = asArray(isSplit ? facts.expired : []);
  const visible = showExpired ? [...active, ...expired.map((fact) => ({ ...fact, __expired: true }))] : active;
  const rows = visible.length
    ? visible
        .map((fact) => renderFactRow(fact, { expired: Boolean(fact.__expired) }))
        .join("")
    : `<div class="facts-empty">${showExpired && expired.length ? "暂无失效事实。" : "尚无已确认的世界事实。"}</div>`;
  return `<section class="facts-section" aria-label="世界事实账本">
    <div class="inspector-section-title">
      <h3>世界事实账本</h3>
      <label class="facts-toggle">
        <input type="checkbox" id="facts-show-expired"${showExpired ? " checked" : ""}>
        显示已失效历史事实
      </label>
    </div>
    <div class="facts-list">${rows}</div>
  </section>`;
}

/* ------------------------------------------------------------------ */
/* Timeline & cold history                                             */
/* ------------------------------------------------------------------ */

export function normalizeTimeline(turns) {
  const list = asArray(turns);
  const groups = new Map();
  list.forEach((turn, idx) => {
    if (!turn || typeof turn !== "object") return;
    const seq = asNumber(turn.turn_seq ?? turn.turn_number ?? turn.turn ?? idx + 1, idx + 1);
    if (!groups.has(seq)) {
      groups.set(seq, { raw: turn, seq, action: "", outcome: "", snippet: "", events: [] });
    }
    const group = groups.get(seq);
    const payload = turn.payload && typeof turn.payload === "object" ? turn.payload : turn;
    const eventType = String(turn.event_type || "");
    group.events.push(turn);
    if (!group.action) {
      const action = payload.player_input || payload.text || payload.action || turn.player_input || turn.action || "";
      if (action && (eventType === "player_action" || !eventType)) group.action = String(action);
    }
    if (!group.outcome) {
      const outcome =
        (eventType === "dice_roll" && (payload.tier || (payload.success ? "success" : "fail"))) ||
        (eventType === "referee_ruling" && payload.ruling_tier) ||
        payload.ruling_tier ||
        payload.tier ||
        turn.outcome ||
        turn.ruling_tier ||
        turn.tier ||
        turn.roll_outcome ||
        turn.result ||
        "";
      if (outcome) group.outcome = String(outcome);
    }
    if (!group.snippet) {
      let snippet = "";
      if (eventType === "narration") snippet = payload.narration || payload.text || "";
      else if (eventType === "clue_unlocked") snippet = `线索：${payload.title || payload.clue_id || ""}`;
      else if (eventType === "clock_tick") snippet = payload.text || (payload.title ? `时钟：${payload.title} ${payload.ticks ?? ""}/${payload.max_ticks ?? ""}` : "");
      else if (eventType === "director_trigger") snippet = payload.text || payload.reason || payload.kind || "";
      else if (eventType === "verifier_reject") snippet = payload.message || payload.code || "";
      else if (eventType === "op_applied") snippet = payload.description || payload.op || "";
      else if (eventType === "referee_ruling") snippet = payload.reject_message || payload.ruling_reason || "";
      else snippet = turn.narration_snippet || turn.narration || turn.outcome_summary || payload.summary || "";
      if (snippet) group.snippet = String(snippet);
    }
  });
  return Array.from(groups.values())
    .map((group) => ({
      raw: group.raw,
      seq: group.seq,
      action: group.action,
      outcome: group.outcome,
      snippet: group.snippet,
      events: group.events,
    }))
    .sort((a, b) => a.seq - b.seq);
}

export function renderTimeline(turns, { currentTurn = null } = {}) {
  const list = normalizeTimeline(turns);
  if (!list.length) {
    return `<div class="timeline-empty">尚无已完成的回合。每一次行动都会在此留下可回溯的脚印。</div>`;
  }
  return `<div class="timeline-list">${list
    .map((turn) => {
      const tier = turn.outcome ? tierInfo(turn.outcome) : null;
      const isCurrent = currentTurn !== null && Number(currentTurn) === turn.seq;
      return `<article class="timeline-item${isCurrent ? " is-highlighted" : ""}" data-turn-seq="${turn.seq}" id="timeline-turn-${turn.seq}">
        <div class="timeline-head">
          <span class="timeline-turn">#${escapeHtml(turn.seq)}</span>
          <span class="timeline-status">${tier ? escapeHtml(tier.label) : isCurrent ? "当前" : "已记录"}</span>
        </div>
        <div class="timeline-action">${escapeHtml(turn.action || turn.snippet || "（无行动摘要）")}</div>
        ${turn.snippet && turn.action && turn.snippet !== turn.action ? `<div class="timeline-outcome">${escapeHtml(turn.snippet.slice(0, 120))}</div>` : ""}
        <button type="button" class="timeline-fork-btn" data-fork-turn="${turn.seq}">↳ 从此回合分叉重玩</button>
      </article>`;
    })
    .join("")}</div>`;
}

export function highlightText(text, query) {
  const raw = String(text ?? "");
  const q = String(query ?? "").trim();
  if (!q) return escapeHtml(raw);
  const lower = raw.toLowerCase();
  const qLower = q.toLowerCase();
  let cursor = 0;
  let index = lower.indexOf(qLower, cursor);
  let out = "";
  let guard = 0;
  while (index !== -1 && guard < 200) {
    out += escapeHtml(raw.slice(cursor, index));
    out += `<mark>${escapeHtml(raw.slice(index, index + q.length))}</mark>`;
    cursor = index + q.length;
    index = lower.indexOf(qLower, cursor);
    guard += 1;
  }
  out += escapeHtml(raw.slice(cursor));
  return out;
}

export function renderHistoryResults(query, payload) {
  const results = asArray(payload && typeof payload === "object" && !Array.isArray(payload) ? payload.results : payload);
  if (!results.length) {
    return `<div class="history-no-results">没有匹配的冷历史记录。</div>`;
  }
  return results
    .map((result) => {
      if (typeof result === "string") result = { snippet: result };
      const snippet = result.snippet || result.text || result.content || "";
      const refNumber = normalizeRefNumber(result.ref_turn ?? result.turn_seq ?? result.ref ?? snippet);
      const refText = result.ref || (refNumber !== null ? `[ref:turn_${refNumber}]` : "");
      return `<button type="button" class="history-result" data-ref-turn="${refNumber ?? ""}">
        ${refText ? `<span class="history-result-ref">${escapeHtml(refText)}</span>` : ""}
        ${highlightText(snippet, query)}
      </button>`;
    })
    .join("");
}

/* ------------------------------------------------------------------ */
/* End-game debrief                                                    */
/* ------------------------------------------------------------------ */

export function endingKind(debrief = {}, fallbackId = "") {
  const raw = String(debrief.ending_kind || debrief.kind || debrief.ending_id || fallbackId || "").toLowerCase();
  if (/(true_end|true|good|best|真)/.test(raw)) return "true";
  if (/(bad_end|bad|worst|fail|坏)/.test(raw)) return "bad";
  return "normal";
}

const ENDING_META = {
  true: { label: "真结局", cls: "", pill: "TRUE END" },
  normal: { label: "普通结局", cls: "kind-normal", pill: "NORMAL END" },
  bad: { label: "坏结局", cls: "kind-bad", pill: "BAD END" },
};

const GROWTH_LABELS = {
  skills: "技能成长",
  skill_improvements: "技能成长",
  san_loss: "理智损失",
  sanity_loss: "理智损失",
  hp_gain: "生命上限",
  scars: "伤疤",
  scar: "伤疤",
  keepsakes: "遗物",
  keepsake: "遗物",
  notes: "结团札记",
  xp: "经验",
  level: "等级",
  luck: "幸运",
  growth_rolls: "成长掷骰",
};

function growthValueText(value) {
  if (Array.isArray(value)) {
    return value
      .map((item) => {
        if (item && typeof item === "object") {
          const name = item.name || item.skill || item.label || "";
          const delta = item.delta ?? item.value ?? item.gain ?? "";
          return `${name}${delta !== "" ? ` ${typeof delta === "number" && delta > 0 ? "+" : ""}${delta}` : ""}`.trim();
        }
        return String(item);
      })
      .filter(Boolean)
      .join("、");
  }
  if (value && typeof value === "object") {
    return Object.entries(value)
      .map(([k, v]) => `${k} ${typeof v === "number" && v > 0 ? `+${v}` : v}`)
      .join(" · ");
  }
  return String(value ?? "");
}

export function renderGrowth(growth) {
  if (!growth) return `<div class="debrief-empty">本局没有角色成长记录。</div>`;
  const rows = [];
  const scars = [];
  const keepsakes = [];
  const consume = (key, value) => {
    const label = GROWTH_LABELS[key] || key;
    if (key === "scars" || key === "scar") {
      asArray(value).forEach((v) => scars.push(String(typeof v === "object" ? v.name || v.label || JSON.stringify(v) : v)));
      return;
    }
    if (key === "keepsakes" || key === "keepsake") {
      asArray(value).forEach((v) => keepsakes.push(String(typeof v === "object" ? v.name || v.label || JSON.stringify(v) : v)));
      return;
    }
    const text = growthValueText(value);
    if (text) rows.push(`<div class="growth-row"><span>${escapeHtml(label)}</span><b>${escapeHtml(text)}</b></div>`);
  };
  if (Array.isArray(growth)) {
    growth.forEach((entry, idx) => {
      if (entry && typeof entry === "object") {
        Object.entries(entry).forEach(([key, value]) => consume(key, value));
      } else if (entry !== null && entry !== undefined) {
        rows.push(`<div class="growth-row"><span>成长 ${idx + 1}</span><b>${escapeHtml(String(entry))}</b></div>`);
      }
    });
  } else if (typeof growth === "object") {
    Object.entries(growth).forEach(([key, value]) => consume(key, value));
  } else {
    rows.push(`<div class="growth-row"><span>成长</span><b>${escapeHtml(String(growth))}</b></div>`);
  }
  const pillHtml = [
    ...scars.map((s) => `<span class="scar-pill">伤疤 · ${escapeHtml(s)}</span>`),
    ...keepsakes.map((k) => `<span class="keep-pill">遗物 · ${escapeHtml(k)}</span>`),
  ].join("");
  return `${rows.join("") || (pillHtml ? "" : `<div class="debrief-empty">本局没有角色成长记录。</div>`)}${pillHtml ? `<div class="scar-list">${pillHtml}</div>` : ""}`;
}

export function normalizeMonologues(value) {
  if (!value) return [];
  if (typeof value === "string") return [{ turn: null, text: value }];
  const list = asArray(value);
  return list
    .map((item) => {
      if (typeof item === "string") return { turn: null, text: item };
      if (!item || typeof item !== "object") return null;
      return {
        turn: item.turn ?? item.turn_seq ?? item.turn_number ?? null,
        text: item.text || item.monologue || item.content || item.private_monologue || item.inner_voice || "",
      };
    })
    .filter((item) => item && item.text);
}

export function buildDebriefMarkdown(debrief = {}) {
  if (debrief.chronicle_markdown) return String(debrief.chronicle_markdown);
  const title = debrief.ending_title || debrief.ending_name || "终幕";
  const lines = [`# MythLedger 结团战报 · ${title}`, ""];
  if (debrief.gm_truth) lines.push("## 幕后真相", "", String(debrief.gm_truth), "");
  if (debrief.companion_ho_reveal) lines.push("## 队友隐藏身份（HO）", "", String(debrief.companion_ho_reveal), "");
  const monologues = normalizeMonologues(debrief.companion_monologues);
  if (monologues.length) {
    lines.push("## 队友内心独白", "");
    monologues.forEach((m) => lines.push(m.turn !== null ? `### 第 ${m.turn} 回合` : "### 独白", "", m.text, ""));
  }
  if (debrief.growth) lines.push("## 角色成长", "", "```json", JSON.stringify(debrief.growth, null, 2), "```", "");
  return lines.join("\n");
}

export function buildRplgenScript(debrief = {}) {
  return String(debrief.rplgen_script || debrief.rplgen || buildDebriefMarkdown(debrief));
}

export function renderDebrief(debrief = {}, { endingId = "", companionName = "" } = {}) {
  if (!debrief || typeof debrief !== "object") {
    return `<div class="debrief-empty">复盘档案尚未生成。</div>`;
  }
  const kind = endingKind(debrief, endingId);
  const meta = ENDING_META[kind];
  const endingTitle = debrief.ending_title || debrief.ending_name || debrief.title || meta.label;
  const monologues = normalizeMonologues(debrief.companion_monologues);
  const highlights = asArray(debrief.highlight_events);
  const gmTruth = debrief.gm_truth || "";
  const hoRaw = debrief.companion_ho_reveal ?? debrief.companion_ho ?? "";
  const hoReveal =
    hoRaw && typeof hoRaw === "object"
      ? [hoRaw.name || companionName, hoRaw.role, hoRaw.private_ho || hoRaw.ho || hoRaw.reveal]
          .filter(Boolean)
          .join(" · ")
      : String(hoRaw || "");
  const companionLabel = companionName || (hoRaw && typeof hoRaw === "object" && hoRaw.name) || "AI 队友";
  return `<div class="debrief-panel" data-ending-kind="${kind}">
    <div class="ending-banner ${meta.cls}">
      <div class="ending-kicker">ENDGAME DEBRIEF · 真相解封</div>
      <div class="ending-title">${escapeHtml(endingTitle)}</div>
      <span class="ending-kind-pill">${meta.pill} · ${meta.label}</span>
    </div>

    <section class="debrief-section gold">
      <h3><span class="section-icon">🕯</span>幕后真相底稿</h3>
      <div class="debrief-prose">${gmTruth ? escapeHtml(gmTruth) : "（档案中没有留下幕后真相文本。）"}</div>
    </section>

    <section class="debrief-section teal">
      <h3><span class="section-icon">✦</span>${escapeHtml(companionLabel)} · 隐藏身份 HO</h3>
      ${hoReveal ? `<div class="debrief-prose">${escapeHtml(hoReveal)}</div>` : `<div class="debrief-empty">本局未启用独立秘密身份队友。</div>`}
      ${
        monologues.length
          ? `<div class="monologue-list">${monologues
              .map(
                (monologue) => `<div class="monologue-item">${monologue.turn !== null ? `<span class="monologue-turn">TURN ${escapeHtml(monologue.turn)} · 内心独白</span>` : ""}${escapeHtml(monologue.text)}</div>`
              )
              .join("")}</div>`
          : ""
      }
    </section>

    <section class="debrief-section">
      <h3><span class="section-icon">❖</span>角色成长结算 · 伤疤与遗物</h3>
      ${renderGrowth(debrief.growth)}
    </section>

    ${
      highlights.length
        ? `<section class="debrief-section">
            <h3><span class="section-icon">✧</span>本局高光</h3>
            <div class="highlight-list">${highlights
              .map((highlight) => {
                if (typeof highlight === "string") return `<div class="highlight-row"><span>${escapeHtml(highlight)}</span></div>`;
                const turn = highlight.turn ?? highlight.turn_seq ?? highlight.turn_number;
                const payload = highlight.payload && typeof highlight.payload === "object" ? highlight.payload : {};
                const text =
                  highlight.text ||
                  highlight.description ||
                  highlight.summary ||
                  highlight.narration ||
                  payload.text ||
                  payload.description ||
                  payload.summary ||
                  payload.title ||
                  payload.clue_id ||
                  payload.ruling_reason ||
                  payload.message ||
                  payload.kind ||
                  "";
                return `<div class="highlight-row">${turn !== undefined ? `<span class="highlight-ref">#${escapeHtml(turn)}</span>` : ""}<span>${escapeHtml(text)}</span></div>`;
              })
              .join("")}</div>
          </section>`
        : ""
    }

    <div class="debrief-actions">
      <button type="button" class="btn btn-ghost btn-sm" data-debrief-action="copy">复制结案长文（Markdown）</button>
      <button type="button" class="btn btn-ghost btn-sm" data-debrief-action="download">导出回声工坊剧本（RplGenScript）</button>
      <button type="button" class="btn btn-gold btn-sm btn-wide" data-debrief-action="save-vault">保存到角色档案馆</button>
    </div>
  </div>`;
}

/* ------------------------------------------------------------------ */
/* Toast                                                               */
/* ------------------------------------------------------------------ */

const TOAST_ICONS = {
  gold: "✦",
  teal: "◈",
  crimson: "⚔",
  amber: "⚠",
};

export function toast(message, { type = "gold", duration = 4200, title = "" } = {}) {
  if (typeof document === "undefined") return null;
  let container = document.getElementById("toast-container");
  if (!container) {
    container = document.createElement("div");
    container.id = "toast-container";
    container.className = "toast-container";
    document.body.appendChild(container);
  }
  const el = document.createElement("div");
  const tone = ["gold", "teal", "crimson", "amber"].includes(type) ? type : "gold";
  el.className = `toast toast-${tone}`;
  el.setAttribute("role", tone === "crimson" ? "alert" : "status");

  const icon = document.createElement("span");
  icon.className = "toast-icon";
  icon.setAttribute("aria-hidden", "true");
  icon.textContent = TOAST_ICONS[tone];

  const text = document.createElement("div");
  text.className = "toast-text";
  if (title) {
    const strong = document.createElement("strong");
    strong.textContent = title;
    text.appendChild(strong);
    text.appendChild(document.createElement("br"));
  }
  text.appendChild(document.createTextNode(String(message ?? "")));

  const close = document.createElement("button");
  close.type = "button";
  close.className = "toast-close";
  close.setAttribute("aria-label", "关闭提示");
  close.textContent = "×";

  const remove = () => {
    if (!el.isConnected) return;
    el.classList.add("is-leaving");
    window.setTimeout(() => el.remove(), 210);
  };
  close.addEventListener("click", remove);
  el.append(icon, text, close);
  container.appendChild(el);
  if (duration > 0) window.setTimeout(remove, duration);
  return el;
}

/* ------------------------------------------------------------------ */
/* Rulebook library                                                    */
/* ------------------------------------------------------------------ */

const RULEBOOK_COUNT_LABELS = Object.freeze({
  spells: "法术",
  monsters: "怪物",
  classes: "职业",
  races: "种族",
  subraces: "亚种",
  subclasses: "子职业",
  equipment: "装备",
  magic_items: "魔法物品",
  conditions: "状态",
  skills: "技能",
  weapons: "武器",
  armor: "护甲",
  items: "物品",
  occupations: "职业",
  rule_sections: "规则条文",
  rules: "规则",
  features: "特性",
  traits: "种族特性",
  entries: "条目",
  total_entries: "条目",
  page_count: "页",
  chunk_count: "片段",
  char_count: "字",
  damage_types: "伤害类型",
  magic_schools: "魔法学派",
  levels: "等级表",
  phobias: "恐惧症",
  manias: "躁狂症",
});

const RULE_CATEGORY_LABELS = Object.freeze({
  all: "全部",
  spell: "法术",
  monster: "怪物",
  class: "职业",
  race: "种族",
  class_race: "职业与种族",
  equipment: "装备武器",
  weapon: "装备武器",
  armor: "装备武器",
  magic_item: "魔法物品",
  condition: "状态与疯狂",
  rule: "规则条文",
  custom: "导入规则书",
  occupation: "职业",
  skill: "技能",
});

export const RULEBOOK_CATEGORY_LABELS = RULE_CATEGORY_LABELS;

export function ruleCategoryLabel(category) {
  const key = String(category || "").trim().toLowerCase();
  return RULE_CATEGORY_LABELS[key] || String(category || "规则");
}

export function ruleCategoryKey(category) {
  const raw = String(category || "").trim().toLowerCase();
  if (RULE_CATEGORY_LABELS[raw]) return raw === "weapon" || raw === "armor" ? "equipment" : raw;
  if (/法术|spell/.test(raw)) return "spell";
  if (/怪物|monster|creature/.test(raw)) return "monster";
  if (/职业与种族|class.?race/.test(raw)) return "class_race";
  if (/职业|class|occupation/.test(raw)) return "class";
  if (/种族|race/.test(raw)) return "race";
  if (/装备|武器|equipment|weapon|armor/.test(raw)) return "equipment";
  if (/魔法物品|magic/.test(raw)) return "magic_item";
  if (/状态|疯狂|condition|madness/.test(raw)) return "condition";
  if (/规则|条文|rule/.test(raw)) return "rule";
  if (/导入|自定义|custom/.test(raw)) return "custom";
  return "rule";
}

function rulebookBuiltin(rulebook) {
  const id = String(rulebook?.rulebook_id || rulebook?.id || "");
  return Boolean(rulebook?.builtin) || id.startsWith("builtin_") || id.startsWith("builtin-");
}

function countText(value) {
  if (value === null || value === undefined || value === "") return "";
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  const text = String(value).trim();
  return text || "";
}

const BUILTIN_COUNT_ORDER = Object.freeze({
  dnd5e: ["spells", "monsters", "classes", "races", "equipment", "magic_items", "rule_sections"],
  coc7e: ["occupations", "skills", "monsters", "spells", "weapons", "armor", "rule_sections"],
});

function rulebookCountsText(rulebook) {
  const counts = rulebook && typeof rulebook === "object" ? rulebook.counts : null;
  if (!counts || typeof counts !== "object" || Array.isArray(counts)) return "";
  const ruleset = String(rulebook.ruleset || "").toLowerCase() === "dnd5e" ? "dnd5e" : "coc7e";
  const curated = rulebookBuiltin(rulebook) ? BUILTIN_COUNT_ORDER[ruleset] : null;
  const keys = curated || Object.keys(counts).filter((key) => key !== "label");
  const parts = [];
  for (const key of keys) {
    const label = RULEBOOK_COUNT_LABELS[key];
    const text = countText(counts[key]);
    if (!label || !text || text === "0") continue;
    parts.push(`${label} ${text}`);
  }
  return parts.join(" · ");
}

function rulebookDate(value) {
  if (!value) return "";
  const text = String(value);
  const date = new Date(text);
  if (Number.isNaN(date.getTime())) return text;
  try {
    return date.toLocaleDateString("zh-CN", { year: "numeric", month: "2-digit", day: "2-digit" });
  } catch {
    return text.slice(0, 10);
  }
}

function rulebookMetaText(rulebook) {
  const bits = [];
  const pages = countText(rulebook?.page_count);
  const chunks = countText(rulebook?.chunk_count);
  const chars = countText(rulebook?.char_count);
  if (pages && pages !== "0") bits.push(`${pages} 页`);
  if (chunks && chunks !== "0") bits.push(`${chunks} 个片段`);
  if (chars && chars !== "0") bits.push(`${chars} 字`);
  const created = rulebookDate(rulebook?.created_at);
  if (created) bits.push(`导入于 ${created}`);
  if (!bits.length && rulebook?.filename) bits.push(String(rulebook.filename));
  return bits.join(" · ");
}

/** Built-in + imported rulebook shelf rows. All values are escaped. */
export function renderRulebookShelf(rulebooks) {
  const source = Array.isArray(rulebooks)
    ? rulebooks
    : rulebooks && Array.isArray(rulebooks.rulebooks)
      ? rulebooks.rulebooks
      : asArray(rulebooks);
  const list = source.filter((item) => item && typeof item === "object");
  if (!list.length) {
    return '<div class="rulebook-shelf-empty">规则书架暂时为空。导入一本 PDF / Markdown / TXT，或稍后重试。</div>';
  }
  return list
    .map((rulebook) => {
      const id = String(rulebook.rulebook_id || rulebook.id || "");
      const title = String(rulebook.title || rulebook.filename || "未命名规则书");
      const ruleset = String(rulebook.ruleset || "").toLowerCase() === "dnd5e" ? "dnd5e" : "coc7e";
      const builtin = rulebookBuiltin(rulebook);
      const counts = rulebookCountsText(rulebook);
      const meta = rulebookMetaText(rulebook);
      const filename = rulebook.filename ? String(rulebook.filename) : "";
      return `<article class="rulebook-shelf-row${builtin ? " is-builtin" : ""}" data-rulebook-id="${escapeHtml(id)}">
        <div class="rulebook-shelf-main">
          <div class="rulebook-shelf-title-row">
            <strong class="rulebook-shelf-title">${escapeHtml(title)}</strong>
            <span class="ruleset-pill" data-ruleset="${escapeHtml(ruleset)}">${escapeHtml(rulesetLabel(ruleset))}</span>
            ${builtin ? '<span class="rulebook-builtin-badge">内置</span>' : ""}
          </div>
          ${counts ? `<div class="rulebook-shelf-counts">${counts
            .split(" · ")
            .map((chip) => `<span class="rulebook-count-chip">${escapeHtml(chip)}</span>`)
            .join("")}</div>` : ""}
          <div class="rulebook-shelf-meta">${escapeHtml(meta || (builtin ? "随服务器内置，不可删除" : "已建立全文索引"))}${
            filename ? `<span class="rulebook-shelf-filename" title="${escapeHtml(filename)}">${escapeHtml(filename)}</span>` : ""
          }</div>
        </div>
        ${
          builtin
            ? '<span class="rulebook-shelf-lock" title="内置规则书不可删除">内置资料</span>'
            : `<button type="button" class="btn btn-ghost btn-xs rulebook-delete-btn" data-rulebook-delete="${escapeHtml(id)}" aria-label="删除规则书 ${escapeHtml(title)}">删除</button>`
        }
      </article>`;
    })
    .join("");
}

/* ------------------------- search result cards ------------------------- */

function detailValue(value) {
  if (value === null || value === undefined || value === "") return "";
  if (Array.isArray(value)) {
    return value
      .map((item) => {
        if (item && typeof item === "object") {
          const name = item.name || item.title || item.label || "";
          const desc = item.description || item.desc || item.text || item.summary || "";
          if (name && desc) return `${name}：${detailValue(desc)}`;
          if (name) return String(name);
          if (desc) return detailValue(desc);
          return "";
        }
        return String(item ?? "");
      })
      .filter(Boolean)
      .join("；");
  }
  if (typeof value === "object") {
    const name = value.name || value.title || value.label;
    const desc = value.description || value.desc || value.text || value.summary;
    if (name && desc) return `${name}：${detailValue(desc)}`;
    if (name) return String(name);
    if (desc) return detailValue(desc);
    return Object.entries(value)
      .map(([key, item]) => {
        const text = detailValue(item);
        return text ? `${key}：${text}` : "";
      })
      .filter(Boolean)
      .join("；");
  }
  return String(value);
}

function firstDetail(...values) {
  for (const value of values) {
    const text = detailValue(value);
    if (text) return text;
  }
  return "";
}

function renderDetailRows(rows) {
  const filled = asArray(rows).filter((row) => Array.isArray(row) && row[0] && detailValue(row[1]));
  if (!filled.length) return "";
  return `<dl class="rule-detail-grid">${filled
    .map(
      ([label, value]) =>
        `<div class="rule-detail-item"><dt>${escapeHtml(label)}</dt><dd>${escapeHtml(detailValue(value))}</dd></div>`
    )
    .join("")}</dl>`;
}

function renderDetailSections(sections) {
  const filled = asArray(sections).filter((section) => section && section.title && detailValue(section.body));
  if (!filled.length) return "";
  return filled
    .map(
      (section) =>
        `<section class="rule-detail-section"><h4>${escapeHtml(section.title)}</h4><p class="rule-detail-prose">${escapeHtml(
          detailValue(section.body)
        )}</p></section>`
    )
    .join("");
}

function resultDetailSource(result) {
  const raw = result?.details;
  if (raw && typeof raw === "object" && !Array.isArray(raw)) return raw;
  if (typeof raw === "string") return { text: raw };
  return {};
}

function ruleResultSourceLine(result) {
  const bits = [];
  if (result?.source_book) bits.push(String(result.source_book));
  const chapter = firstDetail(result?.chapter, result?.details?.chapter);
  if (chapter) bits.push(`章节 ${chapter}`);
  const page = firstDetail(result?.page_num, result?.page, result?.details?.page_num);
  if (page) bits.push(`p.${page}`);
  return bits.join(" · ");
}

function pickFrom(d, result, keys) {
  for (const key of keys) {
    const value = d && d[key] !== undefined && d[key] !== null ? d[key] : result ? result[key] : undefined;
    const text = detailValue(value);
    if (text) return text;
  }
  return "";
}

function boolText(value, yes, no) {
  if (value === true) return yes;
  if (value === false) return no;
  return "";
}

function spellLevelText(value) {
  if (value === null || value === undefined || value === "") return "";
  const level = Number(value);
  if (!Number.isFinite(level)) return String(value);
  return level === 0 ? "戏法（0 环）" : `${level} 环`;
}

function renderSpellResultDetails(result, d) {
  const isCoc =
    String(result?.ruleset || d?.ruleset || "").toLowerCase() === "coc7e" ||
    Boolean(d.mp_cost !== undefined || d.san_cost !== undefined || d.pow_cost !== undefined || result?.mp_cost !== undefined || result?.san_cost !== undefined);
  if (isCoc) {
    const powCost = d.pow_cost ?? result?.pow_cost;
    const rows = [
      ["类型", pickFrom(d, result, ["category"])],
      ["魔法消耗 MP", pickFrom(d, result, ["mp_cost"])],
      ["理智消耗 SAN", pickFrom(d, result, ["san_cost"])],
      ["永久意志消耗 POW", powCost && Number(powCost) > 0 ? String(powCost) : ""],
      ["施法时间", pickFrom(d, result, ["casting_time", "time"])],
      ["射程", pickFrom(d, result, ["range"])],
      ["持续时间", pickFrom(d, result, ["duration"])],
      ["来源", ruleResultSourceLine(result)],
    ];
    const sections = [
      { title: "法术效果", body: pickFrom(d, result, ["effect", "description", "full_description", "desc", "text"]) },
    ];
    return `${renderDetailRows(rows)}${renderDetailSections(sections)}`;
  }
  const rows = [
    ["环阶", spellLevelText(pickFrom(d, result, ["level", "spell_level"]))],
    ["学派", pickFrom(d, result, ["school_zh", "school"])],
    ["施法时间", pickFrom(d, result, ["casting_time", "time"])],
    ["射程", pickFrom(d, result, ["range"])],
    ["专注", boolText(d.concentration ?? result.concentration, "需要专注", "无需专注")],
    ["仪式", boolText(d.ritual ?? result.ritual, "可作仪式施放", "不能仪式施放")],
    ["持续时间", pickFrom(d, result, ["duration"])],
    ["成分", pickFrom(d, result, ["components"])],
    ["伤害", firstDetail(pickFrom(d, result, ["damage_dice"]), pickFrom(d, result, ["damage_type"]))],
    ["豁免", pickFrom(d, result, ["save_ability", "saving_throw"])],
    ["攻击类型", pickFrom(d, result, ["attack_type"])],
    ["可用职业", pickFrom(d, result, ["classes", "class_list"])],
    ["来源", ruleResultSourceLine(result)],
  ];
  const sections = [
    { title: "法术描述", body: pickFrom(d, result, ["description", "full_description", "desc", "text"]) },
    { title: "升环施法", body: pickFrom(d, result, ["higher_level", "at_higher_levels", "higher_levels"]) },
  ];
  return `${renderDetailRows(rows)}${renderDetailSections(sections)}`;
}

function formatCocAttacks(rawAttacks) {
  const list = asArray(rawAttacks);
  if (!list.length) return "";
  return list
    .map((atk) => {
      if (!atk || typeof atk !== "object") return String(atk || "");
      const name = atk.name || "攻击";
      const pct = atk.skill_pct !== undefined && atk.skill_pct !== null ? `${atk.skill_pct}%` : "";
      const dmg = atk.damage ? `伤害 ${atk.damage}` : "";
      const eff = atk.effect ? `（${atk.effect}）` : "";
      return [name, pct, dmg].filter(Boolean).join(" · ") + eff;
    })
    .filter(Boolean)
    .join("；");
}

function renderMonsterResultDetails(result, d) {
  const isCoc =
    String(result?.ruleset || d?.ruleset || "").toLowerCase() === "coc7e" ||
    Boolean(d.san_loss || d.armor_note || d.attacks_per_round !== undefined || d.mov !== undefined || result?.san_loss);
  if (isCoc) {
    const attrs = d.attributes && typeof d.attributes === "object" ? d.attributes : {};
    const armorVal = d.armor ?? result?.armor;
    const armorNote = pickFrom(d, result, ["armor_note"]);
    const armorText = [
      armorVal !== undefined && armorVal !== null && armorVal !== "" ? `${armorVal} 点` : "",
      armorNote,
    ]
      .filter(Boolean)
      .join(" · ");
    const rows = [
      ["类别", pickFrom(d, result, ["category"])],
      ["理智损失 SAN", pickFrom(d, result, ["san_loss"])],
      ["生命 HP", pickFrom(d, result, ["hp"])],
      ["魔法 MP", pickFrom(d, result, ["mp"])],
      ["护甲", armorText],
      ["移动力 MOV", pickFrom(d, result, ["mov"])],
      ["伤害加值 DB", pickFrom(d, result, ["db", "damage_bonus"])],
      ["体格 Build", pickFrom(d, result, ["build"])],
      ["闪避", pickFrom(d, result, ["dodge"])],
      ["每轮攻击", pickFrom(d, result, ["attacks_per_round"])],
      ["力量 STR", attrs.STR],
      ["体质 CON", attrs.CON],
      ["体型 SIZ", attrs.SIZ],
      ["敏捷 DEX", attrs.DEX],
      ["智力 INT", attrs.INT],
      ["意志 POW", attrs.POW],
      ["来源", ruleResultSourceLine(result)],
    ];
    const sections = [
      { title: "概述", body: pickFrom(d, result, ["description", "desc", "summary"]) },
      { title: "攻击方式", body: formatCocAttacks(d.attacks ?? result?.attacks) },
      { title: "技能", body: pickFrom(d, result, ["skills"]) },
      { title: "特殊规则", body: pickFrom(d, result, ["special_rules"]) },
    ];
    return `${renderDetailRows(rows)}${renderDetailSections(sections)}`;
  }
  const abilities = d.abilities && typeof d.abilities === "object" ? d.abilities : {};
  const readAbility = (code, name) => {
    const value = abilities[code] ?? abilities[name] ?? abilities[code.toLowerCase()];
    if (value !== undefined) return value;
    return d[code] ?? d[name.toLowerCase()] ?? result?.[code] ?? result?.[name.toLowerCase()];
  };
  const rows = [
    ["挑战等级 CR", pickFrom(d, result, ["challenge_rating", "cr"])],
    ["护甲 AC", pickFrom(d, result, ["ac", "armor_class"])],
    ["生命 HP", pickFrom(d, result, ["hp", "hit_points", "hit_points_roll"])],
    ["生命骰", pickFrom(d, result, ["hit_dice", "hit_points_roll"])],
    ["速度", pickFrom(d, result, ["speed"])],
    ["力量 STR", readAbility("STR", "strength")],
    ["敏捷 DEX", readAbility("DEX", "dexterity")],
    ["体质 CON", readAbility("CON", "constitution")],
    ["智力 INT", readAbility("INT", "intelligence")],
    ["感知 WIS", readAbility("WIS", "wisdom")],
    ["魅力 CHA", readAbility("CHA", "charisma")],
    ["感官", pickFrom(d, result, ["senses"])],
    ["语言", pickFrom(d, result, ["languages"])],
    ["来源", ruleResultSourceLine(result)],
  ];
  const sections = [
    { title: "概述", body: pickFrom(d, result, ["description", "desc", "summary"]) },
    { title: "特殊能力", body: pickFrom(d, result, ["special_abilities", "traits", "abilities_text"]) },
    { title: "动作", body: pickFrom(d, result, ["actions"]) },
    { title: "反应与传奇动作", body: pickFrom(d, result, ["reactions", "legendary_actions", "bonus_actions"]) },
  ];
  return `${renderDetailRows(rows)}${renderDetailSections(sections)}`;
}

function renderClassRaceResultDetails(result, d, category) {
  const isRace = category === "race" || (!pickFrom(d, result, ["hit_die", "spellcasting_ability"]) && Boolean(pickFrom(d, result, ["speed", "ability_bonuses"])));
  const rows = [
    ["类型", isRace ? "种族" : "职业"],
    ["生命骰", pickFrom(d, result, ["hit_die"])],
    ["施法主属性", pickFrom(d, result, ["spellcasting_ability", "casting_ability"])],
    ["豁免熟练", pickFrom(d, result, ["saving_throws"])],
    ["速度", pickFrom(d, result, ["speed"])],
    ["属性加值", pickFrom(d, result, ["ability_bonuses", "ability_bonus"])],
    ["体型", pickFrom(d, result, ["size"])],
    ["来源", ruleResultSourceLine(result)],
  ];
  const sections = [
    { title: "描述", body: pickFrom(d, result, ["description", "desc", "summary"]) },
    { title: "特性", body: pickFrom(d, result, ["features", "traits", "racial_traits"]) },
    { title: "子职业", body: pickFrom(d, result, ["subclasses", "subclass"]) },
    { title: "亚种", body: pickFrom(d, result, ["subraces", "subrace"]) },
  ];
  return `${renderDetailRows(rows)}${renderDetailSections(sections)}`;
}

function renderEquipmentResultDetails(result, d) {
  const rows = [
    ["类型", pickFrom(d, result, ["item_type", "category", "type"])],
    ["稀有度", pickFrom(d, result, ["rarity"])],
    ["伤害", pickFrom(d, result, ["damage_dice", "damage"])],
    ["伤害类型", pickFrom(d, result, ["damage_type"])],
    ["射程", pickFrom(d, result, ["range"])],
    ["价格", pickFrom(d, result, ["price_gold", "price", "cost"])],
    ["故障值", pickFrom(d, result, ["malfunction"])],
    ["使用技能", pickFrom(d, result, ["skill"])],
    ["防护值", pickFrom(d, result, ["protection", "armor_value"])],
    ["重量", pickFrom(d, result, ["weight"])],
    ["来源", ruleResultSourceLine(result)],
  ];
  const sections = [
    { title: "描述", body: pickFrom(d, result, ["description", "desc", "notes", "text", "summary"]) },
    { title: "效果", body: pickFrom(d, result, ["effects", "properties"]) },
  ];
  return `${renderDetailRows(rows)}${renderDetailSections(sections)}`;
}

function renderConditionResultDetails(result, d) {
  const rows = [
    ["分类", pickFrom(d, result, ["condition_type", "type", "category"])],
    ["来源", ruleResultSourceLine(result)],
  ];
  const sections = [
    { title: "机制", body: pickFrom(d, result, ["mechanics", "rules", "effects"]) },
    { title: "描述", body: pickFrom(d, result, ["description", "desc", "content", "text", "summary"]) },
  ];
  return `${renderDetailRows(rows)}${renderDetailSections(sections)}`;
}

function renderCustomResultDetails(result, d) {
  const rows = [
    ["来源规则书", pickFrom(d, result, ["source_book"]) || ruleResultSourceLine(result)],
    ["章节", pickFrom(d, result, ["chapter", "section"])],
    ["页码", pickFrom(d, result, ["page_num", "page"])],
    ["类别", pickFrom(d, result, ["category", "entry_type"])],
  ];
  const sections = [
    { title: "原文摘录", body: pickFrom(d, result, ["excerpt", "text", "content", "body", "description", "summary"]) },
  ];
  return `${renderDetailRows(rows)}${renderDetailSections(sections)}`;
}

function renderRuleOnlyResultDetails(result, d) {
  const rows = [["来源", ruleResultSourceLine(result)]];
  const sections = [
    { title: "规则内容", body: pickFrom(d, result, ["content", "desc", "text", "body", "description", "summary"]) },
    { title: "相关条目", body: pickFrom(d, result, ["related", "references"]) },
  ];
  return `${renderDetailRows(rows)}${renderDetailSections(sections)}`;
}

function renderGenericResultDetails(result, d) {
  const rows = [];
  if (d && typeof d === "object") {
    const fields = d.fields && typeof d.fields === "object" ? d.fields : d;
    for (const [key, value] of Object.entries(fields)) {
      if (key === "fields" || value === null || value === undefined) continue;
      const text = detailValue(value);
      if (text) rows.push([key, text]);
    }
  }
  if (result.summary) rows.unshift(["摘要", result.summary]);
  rows.push(["来源", ruleResultSourceLine(result)]);
  return renderDetailRows(rows);
}

export function renderRuleResultDetails(result, category) {
  const d = resultDetailSource(result);
  const key = ruleCategoryKey(category ?? result?.category);
  if (key === "spell") return renderSpellResultDetails(result, d);
  if (key === "monster") return renderMonsterResultDetails(result, d);
  if (key === "class" || key === "race" || key === "class_race") return renderClassRaceResultDetails(result, d, key);
  if (key === "equipment") return renderEquipmentResultDetails(result, d);
  if (key === "magic_item") return renderEquipmentResultDetails(result, d);
  if (key === "condition") return renderConditionResultDetails(result, d);
  if (key === "custom") return renderCustomResultDetails(result, d);
  if (key === "rule") return renderRuleOnlyResultDetails(result, d);
  return renderGenericResultDetails(result, d);
}

/** Expandable search result cards. All API strings are escaped. */
export function renderRulebookResults(results, { expanded = new Set(), emptyText = "" } = {}) {
  const source = Array.isArray(results)
    ? results
    : results && Array.isArray(results.results)
      ? results.results
      : asArray(results);
  const list = source.filter((item) => item && typeof item === "object");
  if (!list.length) {
    return `<div class="rulebook-library-empty">${
      emptyText
        ? escapeHtml(emptyText)
        : "没有找到匹配条目。试试「火球术」「Fireball」「哥布林」「重伤」，或切换上方的分类。"
    }</div>`;
  }
  const openKeys = expanded instanceof Set ? expanded : new Set(asArray(expanded).map(String));
  return list
    .map((result, index) => {
      const key = String(result.id ?? result.entry_id ?? `${result.title || result.zh_title || "rule"}-${index}`);
      const open = openKeys.has(key);
      const title = String(result.zh_title || result.title || result.name || "未命名条目");
      const original = result.zh_title && result.title && String(result.zh_title) !== String(result.title) ? String(result.title) : "";
      const category = ruleCategoryKey(result.category);
      const ruleset = String(result.ruleset || "").toLowerCase() === "dnd5e" ? "dnd5e" : "coc7e";
      const source = ruleResultSourceLine(result);
      const summary = String(result.summary || "").trim();
      const bodyId = `rule-result-body-${index}`;
      return `<article class="rule-result-card" data-rule-result-card="${escapeHtml(key)}" aria-expanded="${
        open ? "true" : "false"
      }">
        <button type="button" class="rule-result-toggle" data-rule-result-toggle="${escapeHtml(key)}" aria-expanded="${
        open ? "true" : "false"
      }" aria-controls="${bodyId}">
          <span class="rule-result-headings">
            <span class="rule-result-title">${escapeHtml(title)}</span>
            ${original ? `<span class="rule-result-original">${escapeHtml(original)}</span>` : ""}
            <span class="rule-result-badges">
              <span class="ruleset-pill" data-ruleset="${escapeHtml(ruleset)}">${escapeHtml(rulesetLabel(ruleset))}</span>
              <span class="rule-category-badge">${escapeHtml(ruleCategoryLabel(category))}</span>
            </span>
            ${source ? `<span class="rule-result-source">${escapeHtml(source)}</span>` : ""}
            ${summary ? `<span class="rule-result-summary">${escapeHtml(summary)}</span>` : ""}
          </span>
          <span class="rule-result-chevron" aria-hidden="true">${open ? "▾" : "▸"}</span>
        </button>
        <div class="rule-result-body${open ? "" : " hidden"}" id="${bodyId}">
          ${renderRuleResultDetails(result, category)}
        </div>
      </article>`;
    })
    .join("");
}

/* ---------------------- D&D spell picker ---------------------- */

function dndSpellId(spell) {
  return String(spell?.id ?? spell?.spell_id ?? spell?.index ?? spell?.name ?? "");
}

function dndSpellName(spell) {
  return String(spell?.name_zh || spell?.zh_name || spell?.name || dndSpellId(spell));
}

function dndSpellEnglishName(spell) {
  const name = String(spell?.name || "");
  return name && name !== dndSpellName(spell) ? name : "";
}

function dndSpellLevelMatches(level, filter) {
  const key = String(filter ?? "all").trim().toLowerCase();
  const n = Math.max(0, asNumber(level, 0));
  if (key === "all" || key === "" || key === "全部") return true;
  if (key === "0" || key === "cantrip" || key === "戏法") return n === 0;
  if (key === "1" || key === "1环" || key === "1 环") return n === 1;
  if (key === "2plus" || key === "2+" || key === "2环+" || key === "2 环+" || key === "2+") return n >= 2;
  return true;
}

function spellClassKeys(spell) {
  return asArray(spell?.classes)
    .map((item) => {
      if (item && typeof item === "object") return item.id || item.index || item.name || "";
      return item;
    })
    .map((item) => String(item || "").trim().toLowerCase())
    .filter(Boolean);
}

function dndSpellAvailable(spell, className) {
  const wanted = String(className || "").trim().toLowerCase();
  if (!wanted) return true;
  const classes = spellClassKeys(spell);
  if (!classes.length) return true;
  return classes.some((entry) => entry === wanted || entry.includes(wanted) || wanted.includes(entry));
}

/** Shared filter used by the builder list and its live counter. */
export function filterDndSpells(
  spells,
  {
    query = "",
    levelFilter = "all",
    availabilityFilter = "all",
    className = "",
    maxSpellLevel = null,
    allowCantrips = true,
  } = {}
) {
  if (maxSpellLevel !== null && maxSpellLevel !== undefined && Number(maxSpellLevel) < 0) {
    return [];
  }
  const needle = String(query || "").trim().toLowerCase();
  const maxLv = maxSpellLevel !== null && maxSpellLevel !== undefined ? Number(maxSpellLevel) : null;
  return asArray(spells).filter((spell) => {
    if (!spell || typeof spell !== "object") return false;
    const lv = Math.max(0, asNumber(spell.level, 0));
    if (maxLv !== null && Number.isFinite(maxLv)) {
      if (lv > maxLv) return false;
      if (lv === 0 && !allowCantrips) return false;
    }
    if (!dndSpellLevelMatches(lv, levelFilter)) return false;
    if (String(availabilityFilter || "all") === "class" && !dndSpellAvailable(spell, className)) return false;
    if (!needle) return true;
    const haystack = [
      dndSpellId(spell),
      spell.name,
      spell.name_zh,
      spell.zh_name,
      spell.school,
      spell.school_zh,
      spell.school_index,
      spell.casting_time,
      spell.description,
    ]
      .filter(Boolean)
      .join(" ")
      .toLowerCase();
    return haystack.includes(needle);
  });
}

/** Checkbox list for the D&D spellbook. Preserves `data-dnd-spell`. */
export function renderDndSpellPicker(spells, knownIds = [], options = {}) {
  const {
    query = "",
    levelFilter = "all",
    availabilityFilter = "all",
    className = "",
    maxSpellLevel = null,
    allowCantrips = true,
    emptyMessage = "",
  } = options || {};
  if (maxSpellLevel !== null && maxSpellLevel !== undefined && Number(maxSpellLevel) < 0) {
    return `<div class="spell-checklist-empty">${escapeHtml(emptyMessage || "该职业无初始法术。")}</div>`;
  }
  const filtered = filterDndSpells(spells, {
    query,
    levelFilter,
    availabilityFilter,
    className,
    maxSpellLevel,
    allowCantrips,
  });
  if (!filtered.length) {
    return `<div class="spell-checklist-empty">${escapeHtml(
      emptyMessage || "当前职业与等级下没有匹配的法术。换个关键词或调整环阶筛选。"
    )}</div>`;
  }
  const known = new Set(asArray(knownIds).map(String));
  return filtered
    .map((spell) => {
      const id = dndSpellId(spell);
      const name = dndSpellName(spell);
      const english = dndSpellEnglishName(spell);
      const level = Math.max(0, asNumber(spell.level, 0));
      const levelLabel = level === 0 ? "戏法" : `${level} 环`;
      const school = spell.school_zh || spell.school || spell.school_index || "";
      return `<label class="spell-option" title="${escapeHtml(spell.description || name)}">
        <input type="checkbox" data-dnd-spell="${escapeHtml(id)}"${known.has(id) ? " checked" : ""}>
        <span class="spell-option-copy">
          <span class="spell-option-name">${escapeHtml(name)}${
        english ? ` <span class="spell-option-en">${escapeHtml(english)}</span>` : ""
      }</span>
          <span class="spell-option-meta"><span class="spell-level-tag">${escapeHtml(levelLabel)}</span>${
        school ? ` · ${escapeHtml(school)}` : ""
      }</span>
        </span>
      </label>`;
    })
    .join("");
}

/* ---------------------- CoC occupations ---------------------- */

function occupationName(occupation) {
  if (typeof occupation === "string") return occupation.trim();
  return String(occupation?.name || occupation?.name_zh || occupation?.occupation || "").trim();
}

function occupationSkillName(value) {
  if (value && typeof value === "object") {
    return String(value.name || value.skill || value.label || "").trim();
  }
  return String(value || "").trim();
}

function occupationSkillNames(rawSkills) {
  if (Array.isArray(rawSkills)) return rawSkills.map(occupationSkillName).filter(Boolean);
  if (rawSkills && typeof rawSkills === "object") return Object.keys(rawSkills).filter(Boolean);
  return [];
}

function occupationSearchText(occur) {
  const skills = occupationSkillNames(occur?.occupation_skills);
  return [
    occur?.name,
    occur?.name_zh,
    occur?.name_en,
    occur?.description,
    occur?.occupation_id,
    ...skills,
  ]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
}

/** Normalized occupation metadata used by hints and the builder. */
export function cocOccupationInfo(occupation) {
  const raw = occupation && typeof occupation === "object" ? occupation : { name: occupation };
  const name = String(raw.name || raw.name_zh || raw.occupation || "").trim();
  const nameEn = String(raw.name_en || raw.name_en_us || "").trim();
  const description = String(raw.description || "").trim();
  let creditRating = "";
  const credit = raw.credit_rating ?? raw.credit ?? raw.creditRating;
  if (Array.isArray(credit) && credit.length >= 2) {
    creditRating = `${countText(credit[0]) || "?"}–${countText(credit[1]) || "?"}`;
  } else if (credit && typeof credit === "object") {
    creditRating = `${countText(credit.min) || "?"}–${countText(credit.max) || "?"}`;
  } else if (credit !== undefined && credit !== null && credit !== "") {
    creditRating = String(credit);
  }
  const formula = String(raw.skill_points_formula || raw.formula || raw.skill_points || "").trim();
  const rawSkills = raw.occupation_skills;
  let skills = [];
  if (Array.isArray(rawSkills)) {
    skills = rawSkills
      .map((entry) => {
        if (entry && typeof entry === "object") {
          return { name: occupationSkillName(entry), value: asNumber(entry.value ?? entry.points, 0) };
        }
        return { name: occupationSkillName(entry), value: 0 };
      })
      .filter((entry) => entry.name);
  } else if (rawSkills && typeof rawSkills === "object") {
    skills = Object.entries(rawSkills)
      .map(([skill, value]) => ({ name: String(skill), value: asNumber(value, 0) }))
      .filter((entry) => entry.name);
  }
  return {
    id: String(raw.occupation_id || raw.id || name),
    name: name || "未命名职业",
    nameEn,
    description,
    creditRating,
    formula,
    skills,
    skillNames: skills.map((entry) => entry.name),
  };
}

/** Filterable bilingual `<option>` list for CoC occupations. */
export function renderCocOccupationOptions(occupations, selected = "", filter = "") {
  const needle = String(filter || "").trim().toLowerCase();
  const normalized = asArray(occupations)
    .filter((item) => item && (typeof item === "string" || typeof item === "object"))
    .map((item) => (typeof item === "string" ? { name: item } : item))
    .filter((item) => occupationName(item));
  const seen = new Set();
  const filtered = normalized.filter((item) => {
    const name = occupationName(item);
    if (seen.has(name)) return false;
    seen.add(name);
    if (!needle) return true;
    return occupationSearchText(item).includes(needle);
  });
  const selectedName = String(selected || "").trim();
  if (!filtered.length) {
    return '<option value="" disabled>没有匹配的职业</option>';
  }
  return filtered
    .map((item) => {
      const name = occupationName(item);
      const english = String(item.name_en || "").trim();
      const label = english && english !== name ? `${name} · ${english}` : name;
      return `<option value="${escapeHtml(name)}"${name === selectedName ? " selected" : ""}>${escapeHtml(label)}</option>`;
    })
    .join("");
}

export const components = {
  escapeHtml,
  asArray,
  formatClock,
  rulesetLabel,
  DND_SKILL_ZH,
  DND_ABILITY_ZH,
  dndSkillInfo,
  cocSkillValue,
  cocCheckTiers,
  formatSigned,
  sheetAbilityRaw,
  sheetAbilityModifier,
  plainSkillDescription,
  spellEntryById,
  spellLevelLabel,
  rulesetKey,
  syncModelPill,
  modelPillState,
  renderModuleCard,
  renderModuleList,
  renderSessionRow,
  renderSessionList,
  renderStatBar,
  updateStatBar,
  renderDerivedBar,
  unwrapDerived,
  renderCocAttributeGrid,
  renderCocSkillSliders,
  renderCocOccupationOptions,
  cocOccupationInfo,
  renderDndAbilitySteppers,
  renderDndSkillProficiencyPicker,
  renderDndSpellChecklist,
  renderDndSpellPicker,
  filterDndSpells,
  cocDamageBonusAndBuild,
  renderHistoryTurn,
  renderRulebookShelf,
  renderRulebookResults,
  renderRuleResultDetails,
  ruleCategoryLabel,
  ruleCategoryKey,
  RULEBOOK_CATEGORY_LABELS,
  renderPlayerSheet,
  renderCompanionCard,
  renderInventoryCard,
  describeItemEffect,
  renderExits,
  renderObjects,
  renderCombatPill,
  renderPlayerDeclaration,
  renderStageStepper,
  renderStageSlot,
  updateStageStepper,
  renderDiceCard,
  renderVerifierNotice,
  renderNarration,
  renderCompanionDialogue,
  renderCompanionAction,
  renderTurnBanner,
  turnBannerState,
  renderTurnHandoff,
  renderSquadChatMessage,
  renderSquadChat,
  renderDirectorEvent,
  renderNotice,
  renderReactionBar,
  renderActionCards,
  renderClock,
  clockVisibility,
  renderClocks,
  renderClueBoard,
  renderFactsLedger,
  renderTimeline,
  renderHistoryResults,
  renderDebrief,
  renderGrowth,
  buildDebriefMarkdown,
  buildRplgenScript,
  endingKind,
  toast,
};

export default components;
