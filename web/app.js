/**
 * MythLedger application controller (zero-build ES module).
 * Orchestrates lobby, character builder, play workspace, SSE turns and debrief.
 */
import api, {
  ApiError,
  uuid,
  getModelConfig,
  saveModelConfig,
  effectiveModelMode,
  buildAskKpOverride,
  DEEPSEEK_PRESET,
} from "./api.js";
import C from "./components.js";

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
const byId = (id) => document.getElementById(id);

const DRAFT_ID = "default";
const DRAFT_DEBOUNCE_MS = 400;

const COC_ATTRIBUTE_META = [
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

const COC_CORE_SKILLS = ["侦查", "图书馆使用", "心理学", "话术", "聆听", "撬锁", "格斗", "急救"];
const COC_SKILL_BASE = {
  侦查: 25,
  图书馆使用: 20,
  心理学: 10,
  话术: 5,
  聆听: 20,
  撬锁: 1,
  格斗: 25,
  急救: 30,
};

const COC_DEFAULT_ATTRIBUTES = {
  STR: 55,
  CON: 60,
  SIZ: 55,
  DEX: 60,
  APP: 50,
  INT: 65,
  POW: 55,
  EDU: 70,
  LUCK: 55,
};
const COC_DEFAULT_SKILLS = {
  侦查: 45,
  图书馆使用: 50,
  心理学: 35,
  话术: 30,
  聆听: 40,
  撬锁: 15,
  格斗: 40,
  急救: 30,
};

const DND_ABILITIES = [
  ["STR", "力量"],
  ["DEX", "敏捷"],
  ["CON", "体质"],
  ["INT", "智力"],
  ["WIS", "感知"],
  ["CHA", "魅力"],
];

const DND_ABILITY_COST = { 8: 0, 9: 1, 10: 2, 11: 3, 12: 4, 13: 5, 14: 7, 15: 9 };
const DND_STANDARD_ARRAY = [15, 14, 13, 12, 10, 8];

const DND_CLASS_FALLBACK = [
  { id: "barbarian", name: "野蛮人 Barbarian", zh: "野蛮人", ability: "", caster_type: null, skill_choices: { count: 2, from: ["Animal Handling", "Athletics", "Intimidation", "Nature", "Perception", "Survival"] } },
  { id: "bard", name: "吟游诗人 Bard", zh: "吟游诗人", ability: "CHA", caster_type: "full", skill_choices: { count: 3, from: ["Acrobatics", "Animal Handling", "Arcana", "Athletics", "Deception", "History", "Insight", "Intimidation", "Investigation", "Medicine", "Nature", "Perception", "Performance", "Persuasion", "Religion", "Sleight of Hand", "Stealth", "Survival"] } },
  { id: "cleric", name: "牧师 Cleric", zh: "牧师", ability: "WIS", caster_type: "full", skill_choices: { count: 2, from: ["History", "Insight", "Medicine", "Persuasion", "Religion"] } },
  { id: "druid", name: "德鲁伊 Druid", zh: "德鲁伊", ability: "WIS", caster_type: "full", skill_choices: { count: 2, from: ["Arcana", "Animal Handling", "Insight", "Medicine", "Nature", "Perception", "Religion", "Survival"] } },
  { id: "fighter", name: "战士 Fighter", zh: "战士", ability: "", caster_type: null, skill_choices: { count: 2, from: ["Acrobatics", "Animal Handling", "Athletics", "History", "Insight", "Intimidation", "Perception", "Survival"] } },
  { id: "monk", name: "武僧 Monk", zh: "武僧", ability: "", caster_type: null, skill_choices: { count: 2, from: ["Acrobatics", "Athletics", "History", "Insight", "Religion", "Stealth"] } },
  { id: "paladin", name: "圣武士 Paladin", zh: "圣武士", ability: "CHA", caster_type: "half", skill_choices: { count: 2, from: ["Athletics", "Insight", "Intimidation", "Medicine", "Persuasion", "Religion"] } },
  { id: "ranger", name: "游侠 Ranger", zh: "游侠", ability: "WIS", caster_type: "half", skill_choices: { count: 3, from: ["Animal Handling", "Athletics", "Insight", "Investigation", "Nature", "Perception", "Stealth", "Survival"] } },
  { id: "rogue", name: "游荡者 Rogue", zh: "游荡者", ability: "", caster_type: null, skill_choices: { count: 4, from: ["Acrobatics", "Athletics", "Deception", "Insight", "Intimidation", "Investigation", "Perception", "Performance", "Persuasion", "Sleight of Hand", "Stealth"] } },
  { id: "sorcerer", name: "术士 Sorcerer", zh: "术士", ability: "CHA", caster_type: "full", skill_choices: { count: 2, from: ["Arcana", "Deception", "Insight", "Intimidation", "Persuasion", "Religion"] } },
  { id: "warlock", name: "邪术师 Warlock", zh: "邪术师", ability: "CHA", caster_type: "pact", skill_choices: { count: 2, from: ["Arcana", "Deception", "History", "Intimidation", "Investigation", "Nature", "Religion"] } },
  { id: "wizard", name: "法师 Wizard", zh: "法师", ability: "INT", caster_type: "full", skill_choices: { count: 2, from: ["Arcana", "History", "Insight", "Investigation", "Medicine", "Religion"] } },
];

const DND_RACE_FALLBACK = [
  { id: "human", name: "人类 Human", zh: "人类", speed: 30, ability_bonuses: { STR: 1, DEX: 1, CON: 1, INT: 1, WIS: 1, CHA: 1 }, subraces: [] },
  { id: "elf", name: "精灵 Elf", zh: "精灵", speed: 30, ability_bonuses: { DEX: 2 }, subraces: [{ id: "high-elf", name: "High Elf", name_zh: "高等精灵", ability_bonuses: { INT: 1 }, speed: 30 }] },
  { id: "dwarf", name: "矮人 Dwarf", zh: "矮人", speed: 25, ability_bonuses: { CON: 2 }, subraces: [{ id: "hill-dwarf", name: "Hill Dwarf", name_zh: "丘陵矮人", ability_bonuses: { WIS: 1 }, speed: 25 }] },
  { id: "halfling", name: "半身人 Halfling", zh: "半身人", speed: 25, ability_bonuses: { DEX: 2 }, subraces: [{ id: "lightfoot-halfling", name: "Lightfoot Halfling", name_zh: "轻足半身人", ability_bonuses: { CHA: 1 }, speed: 25 }] },
  { id: "dragonborn", name: "龙裔 Dragonborn", zh: "龙裔", speed: 30, ability_bonuses: { STR: 2, CHA: 1 }, subraces: [] },
  { id: "gnome", name: "侏儒 Gnome", zh: "侏儒", speed: 25, ability_bonuses: { INT: 2 }, subraces: [{ id: "rock-gnome", name: "Rock Gnome", name_zh: "岩石侏儒", ability_bonuses: { CON: 1 }, speed: 25 }] },
  { id: "half-elf", name: "半精灵 Half-Elf", zh: "半精灵", speed: 30, ability_bonuses: { CHA: 2 }, subraces: [] },
  { id: "half-orc", name: "半兽人 Half-Orc", zh: "半兽人", speed: 30, ability_bonuses: { STR: 2, CON: 1 }, subraces: [] },
  { id: "tiefling", name: "提夫林 Tiefling", zh: "提夫林", speed: 30, ability_bonuses: { INT: 1, CHA: 2 }, subraces: [] },
];

const DND_CLASS_PRIORITY = {
  barbarian: ["STR", "CON", "DEX", "WIS", "CHA", "INT"],
  bard: ["CHA", "DEX", "CON", "WIS", "INT", "STR"],
  cleric: ["WIS", "CON", "STR", "DEX", "CHA", "INT"],
  druid: ["WIS", "CON", "DEX", "INT", "CHA", "STR"],
  fighter: ["STR", "CON", "DEX", "WIS", "CHA", "INT"],
  monk: ["DEX", "WIS", "CON", "STR", "CHA", "INT"],
  paladin: ["STR", "CHA", "CON", "WIS", "DEX", "INT"],
  ranger: ["DEX", "WIS", "CON", "STR", "INT", "CHA"],
  rogue: ["DEX", "CON", "WIS", "CHA", "INT", "STR"],
  sorcerer: ["CHA", "CON", "DEX", "WIS", "INT", "STR"],
  warlock: ["CHA", "CON", "DEX", "WIS", "INT", "STR"],
  wizard: ["INT", "CON", "DEX", "WIS", "CHA", "STR"],
};

const DND_ABILITY_ZH = Object.fromEntries(DND_ABILITIES);

const COC_OCCUPATION_TIPS = [
  ["私家侦探", "优先侦查、心理学与话术，撬锁和聆听也别落下。"],
  ["记者", "话术、心理学、图书馆使用是饭碗，侦查保命。"],
  ["医生", "医学、急救、心理学最关键，格斗够自保即可。"],
  ["古董商", "估价、历史、图书馆使用、话术优先。"],
];
const COC_OCCUPATION_TIP_FALLBACK = "先把侦查与聆听点起来，再按职业补足话术和自保技能。";

const DND_CLASS_TIPS = [
  ["野蛮人", "力量与体质优先，狂暴时用力量推进近战。"],
  ["吟游诗人", "魅力是施法核心，敏捷与体质保命。"],
  ["牧师", "感知决定法术，体质撑生命与专注。"],
  ["德鲁伊", "感知决定法术，体质帮助维持专注。"],
  ["战士", "力量或敏捷二选一，体质永远不亏。"],
  ["武僧", "敏捷与感知并重，无甲防御靠这两项。"],
  ["圣武士", "魅力与力量并重，体质保命。"],
  ["游侠", "敏捷与感知优先，远程与自然法术都吃感知。"],
  ["游荡者", "敏捷是命根子，巧手与隐匿跟着涨。"],
  ["术士", "魅力最重要，敏捷决定 AC 与先攻。"],
  ["邪术师", "魅力是魔契施法核心，体质与敏捷保命。"],
  ["法师", "智力是法术核心，体质帮助专注。"],
];
const DND_CLASS_TIP_FALLBACK = "先满足职业主属性，再把体质补起来，生命和专注都会更稳。";

const state = {
  view: "lobby",
  modules: [],
  sessions: [],
  vault: [],
  catalogs: { coc7e: null, dnd5e: null },
  catalogPromises: { coc7e: null, dnd5e: null },
  selectedModuleId: null,
  builder: {
    ruleset: "coc7e",
    gmStyle: "group_kp",
    playMode: "companion",
    coc: {
      name: "陈默",
      occupation: "私家侦探",
      attributes: { ...COC_DEFAULT_ATTRIBUTES },
      skills: { ...COC_DEFAULT_SKILLS },
      companion: true,
      vault_id: null,
      inherited_skills: null,
      inherited_meta: null,
    },
    dnd: {
      name: "黎恩",
      class_id: "sorcerer",
      level: 1,
      race: "human",
      subrace: "",
      attributes: { STR: 8, DEX: 13, CON: 14, INT: 10, WIS: 12, CHA: 15 },
      skills: {},
      skill_proficiencies: ["Arcana", "Persuasion"],
      known_spells: ["fire-bolt", "magic-missile"],
      companion: true,
      vault_id: null,
      from_vault: false,
      inherited_sheet: null,
    },
  },
  derived: { coc: null, dnd: null },
  deriveSeq: { coc: 0, dnd: 0 },
  deriveTimer: null,
  session: null,
  sessionId: null,
  sessionVaultId: null,
  sessionEnded: false,
  debrief: null,
  debriefLoading: false,
  play: {
    acting: "player",
    streaming: false,
    sending: false,
    finishing: false,
    resting: false,
    pendingReaction: null,
    reactionSubmitting: false,
    narrationEl: null,
    narrationTextEl: null,
    stageEl: null,
    actions: [],
    abortController: null,
    squadCollapsed: false,
    squadSending: false,
    companionTurnActive: false,
    companionHasMore: false,
    companionSpotlightActions: 0,
    companionMaxSteps: 3,
    companionSpotlightTimer: null,
    seenCompanionAction: false,
    seenHandoff: false,
    seenCompanionConsult: false,
  },
  inspectorTab: "clues",
  mobilePane: "story",
  showExpiredFacts: false,
  historyQuery: "",
  draft: {
    loaded: false,
    saving: false,
    pending: false,
    timer: null,
    suppress: false,
  },
  modalReturnFocus: null,
  import: { file: null, result: null },
  askKp: { loading: false, threads: {} },
  rulebook: { open: false, searchSeq: 0, searchTimer: null },
  rulebooks: {
    loaded: false,
    list: [],
    coverage: null,
    loading: false,
    activeTab: "all",
    query: "",
    results: [],
    searchSeq: 0,
    expanded: new Set(),
    selectedFile: null,
    searchTimer: null,
  },
  builderFilters: {
    dndSpellQuery: "",
    dndSpellLevel: "all",
    dndSpellAvailability: "class",
    cocOccupationQuery: "",
  },
  healthOk: true,
  refreshDebriefFailed: false,
};

/* ------------------------------------------------------------------ */
/* Tiny utilities                                                      */
/* ------------------------------------------------------------------ */

function escape(value) {
  return C.escapeHtml(value);
}

function normalizeRuleset(value) {
  const raw = String(value || "").toLowerCase();
  if (raw.includes("dnd") || raw === "5e" || raw.includes("d&d")) return "dnd5e";
  return "coc7e";
}

function activeRuleset() {
  if (state.view === "play" && state.session?.ruleset) {
    return normalizeRuleset(state.session.ruleset);
  }
  return normalizeRuleset(state.builder.ruleset);
}

function unwrapCollection(data, keys = []) {
  if (Array.isArray(data)) return data;
  if (data && typeof data === "object") {
    for (const key of keys) {
      if (Array.isArray(data[key])) return data[key];
    }
    if (Array.isArray(data.items)) return data.items;
    if (Array.isArray(data.results)) return data.results;
    if (data.data) {
      if (Array.isArray(data.data)) return data.data;
      for (const key of keys) {
        if (Array.isArray(data.data[key])) return data.data[key];
      }
    }
  }
  return [];
}

function unwrapDraft(data) {
  if (!data || typeof data !== "object") return {};
  if (data.payload && typeof data.payload === "object") return data.payload;
  if (data.draft && typeof data.draft.payload === "object") return data.draft.payload;
  return data;
}

function errorMessage(error) {
  if (!error) return "发生了未知错误。";
  if (error instanceof ApiError) return error.message;
  if (error.message) return error.message;
  return String(error);
}

function toast(message, type = "gold", title = "", duration) {
  return C.toast(message, { type, title, duration });
}

function toastError(error, title = "行动失败") {
  const message = errorMessage(error);
  toast(message, "crimson", title);
  return message;
}

function setDraftStatus(text, mode = "saved") {
  const wrap = byId("draft-status");
  const label = byId("draft-status-text");
  if (label) label.textContent = text;
  if (wrap) {
    wrap.classList.remove("is-saving", "is-saved", "is-error");
    wrap.classList.add(mode === "saving" ? "is-saving" : mode === "error" ? "is-error" : "is-saved");
  }
}

function setGlobalLoading(show, text = "正在开桌…") {
  const el = byId("global-loading");
  const label = byId("global-loading-text");
  if (label) label.textContent = text;
  if (el) el.hidden = !show;
}

function selectedModule() {
  return state.modules.find((module) => String(module.id ?? module.module_id) === String(state.selectedModuleId)) || null;
}

function sessionModuleTitle() {
  return (
    state.session?.module_title ||
    state.session?.module?.title ||
    selectedModule()?.title ||
    state.session?.module_id ||
    "未知模组"
  );
}

function companionName() {
  return state.session?.companion?.name || (activeRuleset() === "dnd5e" ? "巴尔林" : "林澈");
}

function companionAvailable() {
  const companion = state.session?.companion;
  if (!companion) return false;
  return String(companion.status || "alive") === "alive" && !state.sessionEnded;
}

function companionEnabled() {
  const view = state.session;
  if (!view) return false;
  if (typeof view.companion_enabled === "boolean") {
    return view.companion_enabled && companionAvailable();
  }
  return companionAvailable();
}

function sessionSameRoom() {
  const view = state.session;
  if (!view) return true;
  if (typeof view.same_room === "boolean") return view.same_room;
  const roomId = view.current_room?.room_id || view.current_room_id || "";
  const compRoom = view.companion?.room_id || "";
  return !roomId || !compRoom || String(roomId) === String(compRoom);
}

function companionTurnPhase() {
  const view = state.session;
  if (!view) return "awaiting_player";
  return String(view.turn_phase || "awaiting_player");
}

function companionIsActing() {
  const view = state.session;
  if (!view) return false;
  return String(view.active_turn_actor || "player") === "companion";
}

function clearCompanionSpotlightTimer() {
  if (state.play.companionSpotlightTimer) {
    window.clearTimeout(state.play.companionSpotlightTimer);
    state.play.companionSpotlightTimer = null;
  }
}

function scheduleNextCompanionSpotlight() {
  clearCompanionSpotlightTimer();
  if (!state.play.companionHasMore) return;
  if (!state.sessionId || state.sessionEnded) return;
  if (state.play.pendingReaction || state.session?.status === "waiting_reaction") return;
  const timer = window.setTimeout(() => {
    state.play.companionSpotlightTimer = null;
    if (!state.play.companionHasMore) return;
    if (state.play.sending || state.play.streaming || state.play.finishing) return;
    runCompanionTurn({ forceAct: false });
  }, 900);
  state.play.companionSpotlightTimer = timer;
}

const GM_STYLE_LABELS = {
  group_kp: "活人网团 KP",
  tabletop_crisp: "干练面团 KP",
};

function normalizeGmStyle(value) {
  return value === "tabletop_crisp" ? "tabletop_crisp" : "group_kp";
}

function activeGmStyle() {
  if (state.sessionId && state.session?.gm_style) return normalizeGmStyle(state.session.gm_style);
  return normalizeGmStyle(state.builder.gmStyle);
}

function syncGmStyleControls() {
  const builderStyle = normalizeGmStyle(state.builder.gmStyle);
  const sessionStyle = activeGmStyle();
  const builderBox = byId("builder-gm-style");
  if (builderBox) {
    $$("[data-gm-style]", builderBox).forEach((btn) => {
      const active = normalizeGmStyle(btn.dataset.gmStyle) === builderStyle;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-checked", active ? "true" : "false");
    });
  }
  const topbarBox = byId("topbar-gm-style");
  if (topbarBox) {
    $$("[data-gm-style]", topbarBox).forEach((btn) => {
      const active = normalizeGmStyle(btn.dataset.gmStyle) === sessionStyle;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-checked", active ? "true" : "false");
    });
  }
  syncPlayModeControls();
}

function syncPlayModeControls() {
  const mode = state.builder.playMode === "solo" ? "solo" : "companion";
  const box = byId("builder-play-mode");
  if (!box) return;
  $$("[data-play-mode]", box).forEach((btn) => {
    const active = btn.dataset.playMode === mode;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-checked", active ? "true" : "false");
  });
}

function selectBuilderPlayMode(mode) {
  state.builder.playMode = mode === "solo" ? "solo" : "companion";
  syncPlayModeControls();
  queueDraftSave();
  toast(
    state.builder.playMode === "solo"
      ? "已切换为纯单人模式（无队友回合）。"
      : "已切换为带 AI 队友模式（你与队友轮流行动）。",
    "teal",
    "游玩模式"
  );
}

function selectBuilderGmStyle(style) {
  state.builder.gmStyle = normalizeGmStyle(style);
  syncGmStyleControls();
  queueDraftSave();
  toast(`KP 风格已设为「${GM_STYLE_LABELS[state.builder.gmStyle]}」。`, "teal", "KP 风格");
}

async function changeSessionGmStyle(style) {
  const next = normalizeGmStyle(style);
  if (!state.sessionId) {
    selectBuilderGmStyle(next);
    return;
  }
  if (state.session?.gm_style === next) return;
  const wasAtOpening =
    Number(state.session?.current_turn || 0) === 0 &&
    state.view === "play" &&
    !state.play.streaming;
  try {
    const view = await api.updateSessionSettings(state.sessionId, { gm_style: next });
    if (view && typeof view === "object") {
      state.session = view;
      renderSessionPanels(view);
    } else if (state.session) {
      state.session = { ...state.session, gm_style: next };
      syncGmStyleControls();
    }
    state.builder.gmStyle = next;
    const messages = view?.opening_messages || state.session?.opening_messages || [];
    const rerenderedOpening = Boolean(
      wasAtOpening && Number(state.session?.current_turn || 0) === 0 && messages.length
    );
    if (rerenderedOpening) {
      clearChronicle();
      const title = state.session?.module_title || selectedModule()?.title || "当前模组";
      appendDivider(`序章 · ${title}`);
      appendOpeningMessages(messages, { companionName: state.session?.companion?.name || "" });
      scrollChronicle(false);
    }
    toast(
      rerenderedOpening
        ? `已切换为「${GM_STYLE_LABELS[next]}」，开场已同步。`
        : `已切换为「${GM_STYLE_LABELS[next]}」，下一回合生效。`,
      "teal",
      "KP 风格"
    );
    queueDraftSave();
  } catch (error) {
    toastError(error, "切换 KP 风格失败");
    syncGmStyleControls();
  }
}

function debriefHoText() {
  const raw = state.debrief?.companion_ho_reveal ?? state.debrief?.companion_ho;
  if (!raw) return "";
  if (typeof raw === "string") return raw;
  if (typeof raw === "object") return String(raw.private_ho || raw.ho || raw.reveal || "");
  return "";
}

/* ------------------------------------------------------------------ */
/* Draft auto-save (debounced 400ms)                                   */
/* ------------------------------------------------------------------ */

function serializeDraft() {
  return {
    version: 2,
    selected_module_id: state.selectedModuleId,
    ruleset: state.builder.ruleset,
    gm_style: state.builder.gmStyle,
    play_mode: state.builder.playMode,
    builder: {
      ruleset: state.builder.ruleset,
      gm_style: state.builder.gmStyle,
      play_mode: state.builder.playMode,
      coc: {
        ...state.builder.coc,
        attributes: { ...state.builder.coc.attributes },
        skills: { ...state.builder.coc.skills },
      },
      dnd: {
        ...state.builder.dnd,
        attributes: { ...state.builder.dnd.attributes },
        skills: { ...state.builder.dnd.skills },
        skill_proficiencies: [...(state.builder.dnd.skill_proficiencies || [])],
        known_spells: [...state.builder.dnd.known_spells],
      },
    },
    active_session_id: state.sessionId,
    view: state.view,
    saved_at: new Date().toISOString(),
  };
}

function queueDraftSave() {
  if (state.draft.suppress) return;
  setDraftStatus("正在保存草稿…", "saving");
  if (state.draft.timer) window.clearTimeout(state.draft.timer);
  state.draft.timer = window.setTimeout(() => {
    state.draft.timer = null;
    flushDraft();
  }, DRAFT_DEBOUNCE_MS);
}

async function flushDraft() {
  if (!state.draft.loaded || state.draft.suppress) return;
  if (state.draft.saving) {
    state.draft.pending = true;
    return;
  }
  state.draft.saving = true;
  setDraftStatus("正在保存草稿…", "saving");
  try {
    await api.putDraft(DRAFT_ID, serializeDraft());
    setDraftStatus("草稿已自动保存", "saved");
  } catch (error) {
    setDraftStatus("草稿保存失败（稍后重试）", "error");
  } finally {
    state.draft.saving = false;
    if (state.draft.pending) {
      state.draft.pending = false;
      window.setTimeout(flushDraft, 20);
    }
  }
}

/* ------------------------------------------------------------------ */
/* Topbar context                                                      */
/* ------------------------------------------------------------------ */

function updateTopbarContext() {
  const ruleset = activeRuleset();
  const pill = byId("active-ruleset-pill");
  const titleEl = byId("active-module-title");
  const module = selectedModule();
  const hasContext = Boolean(module || state.sessionId);
  if (pill) {
    pill.hidden = !hasContext;
    pill.textContent = C.rulesetLabel(ruleset);
    pill.dataset.ruleset = ruleset;
  }
  if (titleEl) {
    titleEl.hidden = !hasContext;
    titleEl.textContent = state.sessionId ? sessionModuleTitle() : module?.title || "";
  }
  const navPlay = byId("nav-play");
  if (navPlay) navPlay.disabled = !state.sessionId;
  const endBtn = byId("btn-end-session");
  if (endBtn) {
    const active = Boolean(state.sessionId) && !state.sessionEnded;
    endBtn.classList.toggle("hidden", !active);
    endBtn.disabled = !active;
  }
  const askKpTop = byId("btn-ask-kp-top");
  if (askKpTop) askKpTop.classList.toggle("hidden", !state.sessionId);
  const builderPill = byId("builder-ruleset-pill");
  if (builderPill) builderPill.textContent = C.rulesetLabel(state.builder.ruleset);
  const gmStyleBox = byId("topbar-gm-style");
  if (gmStyleBox) {
    const showStyle = Boolean(state.sessionId) && state.view === "play";
    gmStyleBox.classList.toggle("hidden", !showStyle);
  }
  syncGmStyleControls();
}

/* ------------------------------------------------------------------ */
/* View switching                                                      */
/* ------------------------------------------------------------------ */

function switchView(view) {
  if (view === "play" && !state.sessionId) {
    toast("先选择模组并开始一桌，才能进入跑团桌台。", "amber");
    return;
  }
  state.view = view;
  const lobby = byId("view-lobby");
  const play = byId("view-play");
  if (lobby) lobby.classList.toggle("hidden", view !== "lobby");
  if (play) play.classList.toggle("hidden", view !== "play");
  const lobbyBtn = byId("nav-lobby");
  const playBtn = byId("nav-play");
  if (lobbyBtn) {
    lobbyBtn.classList.toggle("is-active", view === "lobby");
    lobbyBtn.setAttribute("aria-current", view === "lobby" ? "page" : "false");
  }
  if (playBtn) {
    playBtn.classList.toggle("is-active", view === "play");
    playBtn.setAttribute("aria-current", view === "play" ? "page" : "false");
  }
  if (view === "play") {
    applyMobilePane(state.mobilePane || "story");
    updateControls();
    if (state.session) renderSessionPanels(state.session);
  } else {
    renderLobbyLists();
    renderBuilder();
  }
  updateTopbarContext();
  syncAskKpForCurrentSession();
  queueDraftSave();
}

/* ------------------------------------------------------------------ */
/* Catalogs & derivations                                              */
/* ------------------------------------------------------------------ */

function ensureCatalog(ruleset) {
  const rs = normalizeRuleset(ruleset);
  if (state.catalogs[rs]) return Promise.resolve(state.catalogs[rs]);
  if (state.catalogPromises[rs]) return state.catalogPromises[rs];
  const request = typeof api.getRulesCatalog === "function"
    ? api.getRulesCatalog(rs).catch(() => api.getCatalog(rs))
    : api.getCatalog(rs);
  const promise = request
    .then((data) => {
      state.catalogs[rs] = data && typeof data === "object" ? data : {};
      if (state.view === "lobby" && state.builder.ruleset === rs) renderBuilder();
      else if (state.view === "play" && state.session && activeRuleset() === rs) {
        renderSessionPanels(state.session);
      }
      return state.catalogs[rs];
    })
    .catch((error) => {
      toast(`规则书 ${C.rulesetLabel(rs)} 载入失败：${errorMessage(error)}`, "amber", "规则库");
      return null;
    })
    .finally(() => {
      state.catalogPromises[rs] = null;
    });
  state.catalogPromises[rs] = promise;
  return promise;
}

function classList() {
  const catalog = state.catalogs.dnd5e;
  const raw = catalog && Array.isArray(catalog.classes) ? catalog.classes : [];
  const result = [];
  const seen = new Set();
  for (const item of raw) {
    if (!item || typeof item !== "object") continue;
    const id = String(item.id || item.class_id || item.index || item.key || item.name || "").trim();
    if (!id) continue;
    const fallback = DND_CLASS_FALLBACK.find((f) => f.id === id.toLowerCase());
    const nameEn = String(item.name_en || item.name || fallback?.name?.split(" ").slice(1).join(" ") || id);
    const nameZh = String(item.name_zh || item.name_zh_cn || item.zh || fallback?.zh || item.name || id);
    const primary = Array.isArray(item.primary_ability) ? item.primary_ability[0] : item.primary_ability;
    const ability = String(
      item.casting_ability || item.spellcasting_ability || primary || fallback?.ability || ""
    )
      .replace(/[^A-Za-z]/g, "")
      .toUpperCase();
    const skillChoices =
      item.skill_choices && Array.isArray(item.skill_choices.from) && item.skill_choices.from.length
        ? item.skill_choices
        : fallback?.skill_choices || { count: 2, from: [] };
    result.push({
      id,
      name: nameZh === nameEn ? nameZh : `${nameZh} ${nameEn}`,
      nameEn,
      zh: nameZh,
      ability: ability || "",
      caster_type: item.caster_type ?? fallback?.caster_type ?? (ability ? "full" : null),
      spell_slots: item.spell_slots && typeof item.spell_slots === "object" ? item.spell_slots : null,
      skill_choices: skillChoices,
    });
    seen.add(id.toLowerCase());
  }
  for (const fallback of DND_CLASS_FALLBACK) {
    if (!seen.has(fallback.id)) result.push({ ...fallback });
  }
  return result;
}

function classInfo(id) {
  const wanted = String(id || "").toLowerCase();
  return (
    classList().find((item) => String(item.id).toLowerCase() === wanted) ||
    DND_CLASS_FALLBACK.find((item) => item.id === wanted) ||
    classList()[0] ||
    DND_CLASS_FALLBACK[0]
  );
}

function classCastingAbility(id) {
  const info = classInfo(id);
  return String(info?.ability || "").toUpperCase();
}

function maxSpellLevelForClass(classId, level = 1) {
  const info = classInfo(classId);
  const ability = String(info?.ability || "").toUpperCase();
  if (!ability) return -1;
  const lv = Math.max(1, Math.min(20, Math.round(Number(level) || 1)));
  if (info?.spell_slots && typeof info.spell_slots === "object") {
    const row = info.spell_slots[String(lv)];
    if (row && typeof row === "object") {
      const levels = Object.entries(row)
        .filter(([, count]) => Number(count) > 0)
        .map(([k]) => Number(k))
        .filter((n) => Number.isFinite(n) && n > 0);
      if (levels.length) return Math.max(...levels);
      return -1;
    }
  }
  const casterType = String(info?.caster_type || "full").toLowerCase();
  if (casterType === "half") {
    if (lv < 2) return -1;
    return Math.min(5, Math.ceil(lv / 4));
  }
  if (casterType === "pact") {
    return Math.min(5, Math.ceil(lv / 2));
  }
  return Math.min(9, Math.ceil(lv / 2));
}

function classAllowsCantrips(classId) {
  const info = classInfo(classId);
  if (!info?.ability) return false;
  return String(info.caster_type || "full").toLowerCase() !== "half";
}

function normalizeSpeedValue(value, fallback = 30) {
  if (value === null || value === undefined || value === "") return fallback;
  if (typeof value === "number") return Number.isFinite(value) && value > 0 ? Math.round(value) : fallback;
  if (typeof value === "string") {
    const match = value.match(/\d+(?:\.\d+)?/);
    const speed = match ? Number(match[0]) : NaN;
    return Number.isFinite(speed) && speed > 0 ? Math.round(speed) : fallback;
  }
  if (typeof value === "object") {
    for (const key of ["walk", "speed", "ft", "feet", "value", "base"]) {
      if (value[key] !== undefined) {
        const speed = normalizeSpeedValue(value[key], 0);
        if (speed) return speed;
      }
    }
  }
  return fallback;
}

function normalizeBonusMap(raw) {
  const out = {};
  if (!raw) return out;
  if (Array.isArray(raw)) {
    for (const entry of raw) {
      if (!entry || typeof entry !== "object") continue;
      const code = String(entry.ability_score?.index || entry.ability_score?.name || entry.ability || "").toUpperCase().slice(0, 3);
      const val = Number(entry.bonus ?? entry.value ?? 0);
      if (code && Number.isFinite(val) && val !== 0) out[code] = (out[code] || 0) + val;
    }
    return out;
  }
  if (typeof raw === "object") {
    for (const [k, v] of Object.entries(raw)) {
      const code = String(k || "").toUpperCase().slice(0, 3);
      const val = Number(v);
      if (code && Number.isFinite(val) && val !== 0) out[code] = val;
    }
  }
  return out;
}

function raceList() {
  const catalog = state.catalogs.dnd5e;
  const raw = catalog && Array.isArray(catalog.races) ? catalog.races : [];
  const topSubraces = catalog && Array.isArray(catalog.subraces) ? catalog.subraces : [];
  const subsByParent = new Map();
  for (const sub of topSubraces) {
    if (!sub || typeof sub !== "object") continue;
    const parent = String(sub.parent_race || sub.race?.index || "").trim().toLowerCase();
    if (!parent) continue;
    if (!subsByParent.has(parent)) subsByParent.set(parent, []);
    subsByParent.get(parent).push({
      id: String(sub.id || sub.index || sub.name || ""),
      name: String(sub.name || sub.id || ""),
      name_zh: String(sub.name_zh || sub.zh_name || sub.name || sub.id || ""),
      speed: normalizeSpeedValue(sub.speed, 30),
      ability_bonuses: normalizeBonusMap(sub.ability_bonuses || sub.ability_bonuses_raw),
    });
  }
  const result = [];
  const seen = new Set();
  for (const item of raw) {
    if (!item || typeof item !== "object") continue;
    const id = String(item.id || item.race_id || item.index || item.key || item.name || "").trim();
    if (!id) continue;
    const key = id.toLowerCase();
    const fallback = DND_RACE_FALLBACK.find((f) => f.id === key);
    const nameEn = String(item.name_en || item.name || id);
    const nameZh = String(item.name_zh || item.name_zh_cn || item.zh || fallback?.zh || item.name || id);
    const speed = normalizeSpeedValue(item.speed ?? item.speed_ft ?? item.movement, fallback?.speed ?? 30);
    const abilityBonuses = normalizeBonusMap(item.ability_bonuses || item.ability_bonuses_raw);
    const finalBonuses = Object.keys(abilityBonuses).length ? abilityBonuses : { ...(fallback?.ability_bonuses || {}) };
    let subraces = Array.isArray(item.subraces) && item.subraces.length
      ? item.subraces.map((sub) => ({
          id: String(sub.id || sub.index || sub.name || ""),
          name: String(sub.name || sub.id || ""),
          name_zh: String(sub.name_zh || sub.zh_name || sub.name || sub.id || ""),
          speed: normalizeSpeedValue(sub.speed, speed),
          ability_bonuses: normalizeBonusMap(sub.ability_bonuses || sub.ability_bonuses_raw),
        }))
      : subsByParent.get(key) || (fallback?.subraces ? [...fallback.subraces] : []);
    subraces = subraces.filter((s) => s.id);
    result.push({
      id,
      name: nameZh === nameEn ? nameZh : `${nameZh} ${nameEn}`,
      nameEn,
      zh: nameZh,
      speed,
      ability_bonuses: finalBonuses,
      subraces,
    });
    seen.add(key);
  }
  for (const fallback of DND_RACE_FALLBACK) {
    if (!seen.has(fallback.id)) result.push({ ...fallback, subraces: [...(fallback.subraces || [])] });
  }
  return result;
}

function raceInfo(id) {
  const wanted = String(id || "").toLowerCase();
  return (
    raceList().find((item) => String(item.id).toLowerCase() === wanted) ||
    DND_RACE_FALLBACK.find((item) => item.id === wanted) ||
    raceList()[0] ||
    DND_RACE_FALLBACK[0]
  );
}

function selectedSubraceInfo() {
  const race = raceInfo(state.builder.dnd.race);
  const subs = Array.isArray(race?.subraces) ? race.subraces : [];
  if (!subs.length) return null;
  const wanted = String(state.builder.dnd.subrace || "").toLowerCase();
  return subs.find((s) => String(s.id).toLowerCase() === wanted) || null;
}

function dndRacialBonuses() {
  if (state.builder.dnd.from_vault) return {};
  const race = raceInfo(state.builder.dnd.race);
  const sub = selectedSubraceInfo();
  const total = {};
  for (const src of [race?.ability_bonuses, sub?.ability_bonuses]) {
    if (!src || typeof src !== "object") continue;
    for (const [k, v] of Object.entries(src)) {
      const n = Number(v);
      if (Number.isFinite(n) && n !== 0) total[k] = (total[k] || 0) + n;
    }
  }
  return total;
}

function dndEffectiveAttributes() {
  const base = state.builder.dnd.attributes || {};
  const bonuses = dndRacialBonuses();
  const out = {};
  for (const [key] of DND_ABILITIES) {
    const score = Number(base[key] ?? 8);
    const bonus = Number(bonuses[key] ?? 0);
    out[key] = Math.max(1, Math.min(20, score + bonus));
  }
  return out;
}

function pointBuyCostMap() {
  const catalog = state.catalogs.dnd5e;
  const raw = catalog?.point_buy_costs;
  const map = { ...DND_ABILITY_COST };
  if (raw && typeof raw === "object" && !Array.isArray(raw)) {
    for (const [score, cost] of Object.entries(raw)) {
      const n = Number(score);
      const c = Number(cost);
      if (Number.isFinite(n) && Number.isFinite(c)) map[n] = c;
    }
  } else if (Array.isArray(raw)) {
    for (const entry of raw) {
      if (entry && typeof entry === "object") {
        const n = Number(entry.score ?? entry.value);
        const c = Number(entry.cost);
        if (Number.isFinite(n) && Number.isFinite(c)) map[n] = c;
      }
    }
  }
  return map;
}

function pointBuyCost(score) {
  return pointBuyCostMap()[Number(score)] ?? 99;
}

function dndPointsUsed() {
  return DND_ABILITIES.reduce((sum, [key]) => sum + pointBuyCost(state.builder.dnd.attributes[key] ?? 8), 0);
}

function dndPointsRemaining() {
  return 27 - dndPointsUsed();
}

function cocSkillBase(name) {
  const rawName = String(name || "").trim();
  const attrs = state.builder.coc.attributes || {};
  if (rawName === "闪避" || rawName.toLowerCase() === "dodge") {
    return Math.floor((Number(attrs.DEX) || 50) / 2);
  }
  if (rawName === "母语" || rawName.startsWith("语言(母语)") || rawName.toLowerCase() === "language (own)") {
    return Number(attrs.EDU) || 50;
  }
  const catalog = state.catalogs.coc7e;
  if (catalog && Array.isArray(catalog.skills)) {
    const baseKey = rawName.replace(/[（(].*[)）]$/, "").trim();
    const found =
      catalog.skills.find((skill) => {
        const n = skill?.name_zh || skill?.name;
        return n === rawName || skill?.name_en === rawName;
      }) ||
      catalog.skills.find((skill) => {
        const n = String(skill?.name_zh || skill?.name || "");
        return n === baseKey || (baseKey && n.startsWith(`${baseKey}(`));
      });
    if (found) {
      if (found.base_attribute) {
        const attrVal = Number(attrs[String(found.base_attribute).toUpperCase()]) || 50;
        const div = Number(found.base_divisor) || 1;
        return Math.floor(attrVal / div);
      }
      const base = Number(found.base ?? found.base_value);
      if (Number.isFinite(base)) return base;
    }
  }
  if (rawName === "信用评级") return 0;
  if (rawName.startsWith("射击")) return 20;
  if (rawName.startsWith("格斗")) return 25;
  if (rawName.startsWith("技艺") || rawName.startsWith("艺术") || rawName.startsWith("科学") || rawName.startsWith("外语")) return 5;
  return COC_SKILL_BASE[rawName] ?? 5;
}

function cocOccupationSkillList() {
  const info = currentCocOccupationInfo();
  return C.asArray(info?.skillNames)
    .map((s) => String(s || "").trim())
    .filter((s) => s && !/^任意|自选/.test(s));
}

function cocDisplayedSkills() {
  const occSkills = cocOccupationSkillList();
  const inherited = state.builder.coc.inherited_skills || {};
  const inheritedNames = Object.keys(inherited).filter(
    (name) => Number(inherited[name]) > cocSkillBase(name)
  );
  const seen = new Set();
  const out = [];
  for (const name of [...occSkills, ...COC_CORE_SKILLS, ...inheritedNames]) {
    const clean = String(name || "").trim();
    if (!clean || seen.has(clean)) continue;
    seen.add(clean);
    out.push(clean);
  }
  return out;
}

function cocOccupationPoints() {
  const attrs = state.builder.coc.attributes || {};
  const info = currentCocOccupationInfo();
  const formula = String(info?.formula || "").trim();
  if (formula) {
    let total = 0;
    let matched = false;
    const regex = /\b(STR|CON|SIZ|DEX|APP|INT|POW|EDU|LUCK)\s*[×*x]\s*(\d+)/gi;
    let m;
    while ((m = regex.exec(formula)) !== null) {
      const attr = m[1].toUpperCase();
      const mult = Number(m[2]) || 0;
      total += (Number(attrs[attr]) || 0) * mult;
      matched = true;
    }
    if (matched && total > 0) return Math.max(40, Math.round(total));
  }
  const edu = Number(attrs.EDU) || 0;
  return Math.max(40, edu * 4);
}

function cocInterestPoints() {
  const intel = Number(state.builder.coc.attributes?.INT) || 0;
  return Math.max(20, intel * 2);
}

function cocSkillPool() {
  return cocOccupationPoints() + cocInterestPoints();
}

function cocInheritedFloor(name) {
  const inherited = state.builder.coc.inherited_skills;
  if (inherited && inherited[name] !== undefined) {
    return Math.max(cocSkillBase(name), Number(inherited[name]) || 0);
  }
  return cocSkillBase(name);
}

function cocUsedPoints() {
  const names = new Set([...cocDisplayedSkills(), ...Object.keys(state.builder.coc.skills || {})]);
  let sum = 0;
  for (const name of names) {
    const floor = cocInheritedFloor(name);
    const raw = state.builder.coc.skills[name];
    if (raw === undefined) continue;
    const value = Number(raw) || 0;
    sum += Math.max(0, value - floor);
  }
  return sum;
}

function clampCocSkillsToPool() {
  // Never slash Vault-inherited skills below their earned values.
  let excess = cocUsedPoints() - cocSkillPool();
  if (excess <= 0) return false;
  const names = Array.from(new Set([...cocDisplayedSkills(), ...Object.keys(state.builder.coc.skills || {})]));
  const entries = names
    .map((name) => {
      const floor = cocInheritedFloor(name);
      const value = Number(state.builder.coc.skills[name]) || floor;
      return { name, floor, value, spare: Math.max(0, value - floor) };
    })
    .filter((e) => e.spare > 0)
    .sort((a, b) => b.spare - a.spare);
  for (const entry of entries) {
    if (excess <= 0) break;
    const cut = Math.min(entry.spare, excess);
    if (cut > 0) {
      state.builder.coc.skills[entry.name] = entry.value - cut;
      excess -= cut;
    }
  }
  return true;
}

function buildCocDerivePayload() {
  const meta = state.builder.coc.inherited_meta || {};
  const mergedSkills = {};
  for (const name of cocDisplayedSkills()) {
    const val = state.builder.coc.skills[name];
    mergedSkills[name] = val !== undefined ? Number(val) : cocSkillBase(name);
  }
  for (const [name, val] of Object.entries(state.builder.coc.skills || {})) {
    if (mergedSkills[name] === undefined && Number.isFinite(Number(val))) {
      mergedSkills[name] = Number(val);
    }
  }
  const payload = {
    name: state.builder.coc.name || "无名调查员",
    occupation: state.builder.coc.occupation || "私家侦探",
    attributes: { ...state.builder.coc.attributes },
    skills: mergedSkills,
  };
  if (Array.isArray(meta.inventory) && meta.inventory.length) payload.inventory = meta.inventory;
  if (Number.isFinite(Number(meta.gold))) payload.gold = Number(meta.gold);
  if (Number.isFinite(Number(meta.san))) payload.san = Number(meta.san);
  if (Number.isFinite(Number(meta.max_san))) payload.max_san = Number(meta.max_san);
  if (Number.isFinite(Number(meta.hp))) payload.hp = Number(meta.hp);
  if (Number.isFinite(Number(meta.max_hp))) payload.max_hp = Number(meta.max_hp);
  if (Number.isFinite(Number(meta.luck))) payload.luck = Number(meta.luck);
  if (meta.notes) payload.notes = meta.notes;
  return payload;
}

function buildDndDerivePayload() {
  const level = Math.max(1, Math.min(20, Math.round(Number(state.builder.dnd.level) || 1)));
  const maxLv = maxSpellLevelForClass(state.builder.dnd.class_id, level);
  const known =
    maxLv < 0 && !state.builder.dnd.from_vault
      ? []
      : state.builder.dnd.known_spells.filter((id) => typeof id === "string" && id);
  const effectiveAttrs = dndEffectiveAttributes();
  const sub = selectedSubraceInfo();
  const payload = {
    name: state.builder.dnd.name || "无名冒险者",
    class_id: state.builder.dnd.class_id,
    class_name: classInfo(state.builder.dnd.class_id)?.name,
    race: sub?.id || state.builder.dnd.race,
    subrace: sub?.id || "",
    level,
    attributes: effectiveAttrs,
    base_attributes: { ...state.builder.dnd.attributes },
    skill_proficiencies: [...(state.builder.dnd.skill_proficiencies || [])],
    known_spells: known,
  };
  if (state.builder.dnd.from_vault && state.builder.dnd.inherited_sheet) {
    const inherited = state.builder.dnd.inherited_sheet;
    if (inherited.skills && typeof inherited.skills === "object" && Object.keys(inherited.skills).length) {
      payload.skills = { ...inherited.skills };
      payload.skills_are_modifiers = true;
    }
    if (Number.isFinite(Number(inherited.xp))) payload.xp = Number(inherited.xp);
    if (Number.isFinite(Number(inherited.gold))) payload.gold = Number(inherited.gold);
    if (Array.isArray(inherited.inventory) && inherited.inventory.length) payload.inventory = inherited.inventory;
    if (Number.isFinite(Number(inherited.max_hp))) payload.max_hp = Number(inherited.max_hp);
    if (Number.isFinite(Number(inherited.hp))) payload.hp = Number(inherited.hp);
  }
  return payload;
}

function scheduleDerive(ruleset = state.builder.ruleset) {
  const rs = normalizeRuleset(ruleset);
  if (state.deriveTimer) window.clearTimeout(state.deriveTimer);
  state.deriveTimer = window.setTimeout(() => {
    state.deriveTimer = null;
    deriveNow(rs);
  }, 280);
}

async function deriveNow(ruleset) {
  const rs = normalizeRuleset(ruleset);
  if (!selectedModule()) return;
  const seq = (state.deriveSeq[rs] || 0) + 1;
  state.deriveSeq[rs] = seq;
  try {
    const data = await api.derive(rs, rs === "dnd5e" ? buildDndDerivePayload() : buildCocDerivePayload());
    if (state.deriveSeq[rs] !== seq) return;
    state.derived[rs] = data;
    renderDerivedInto(rs, data);
  } catch (error) {
    if (state.deriveSeq[rs] !== seq) return;
    renderDerivedInto(rs, null, error);
  }
}

function renderDerivedInto(ruleset, data, error = null) {
  const rs = normalizeRuleset(ruleset);
  const container = byId(rs === "dnd5e" ? "dnd-derived" : "coc-derived");
  if (!container) return;
  if (error) {
    container.innerHTML = `<span class="derived-placeholder">派生失败：${escape(errorMessage(error))}</span>`;
    return;
  }
  if (!data) {
    container.innerHTML = `<span class="derived-placeholder">填写属性后，将实时计算派生数值。</span>`;
    return;
  }
  container.innerHTML = C.renderDerivedBar(data, rs);
}

async function deriveSheetForStart(ruleset) {
  const rs = normalizeRuleset(ruleset);
  await ensureCatalog(rs);
  if (rs === "dnd5e" && !state.builder.dnd.from_vault && dndPointsRemaining() < 0) {
    throw new Error(`27 点购买超额 ${Math.abs(dndPointsRemaining())} 点，请先调整属性。`);
  }
  const data = await api.derive(rs, rs === "dnd5e" ? buildDndDerivePayload() : buildCocDerivePayload());
  if (!data || typeof data !== "object" || !Object.keys(data).length) {
    throw new Error("派生角色卡返回为空，请检查属性是否合法。");
  }
  let sheet = data;
  if ((sheet.character && typeof sheet.character === "object") || (sheet.sheet && typeof sheet.sheet === "object")) {
    sheet = { ...data, ...(sheet.character || sheet.sheet) };
  }
  if (!sheet.ruleset) sheet.ruleset = rs;
  if (!sheet.name) sheet.name = rs === "dnd5e" ? state.builder.dnd.name : state.builder.coc.name;
  return sheet;
}

/* ------------------------------------------------------------------ */
/* Lobby rendering                                                     */
/* ------------------------------------------------------------------ */

function renderLobbyLists() {
  const moduleList = byId("module-list");
  if (moduleList) moduleList.innerHTML = C.renderModuleList(state.modules, state.selectedModuleId);
  const count = byId("module-count");
  if (count) count.textContent = `${state.modules.length} 个模组`;
  const sessionList = byId("session-list");
  if (sessionList) sessionList.innerHTML = C.renderSessionList(state.sessions);
  renderVaultOptions();
}

function renderVaultOptions() {
  const select = byId("vault-select");
  if (!select) return;
  const current = select.value;
  const options = ['<option value="">从角色档案馆继承</option>'];
  for (const entry of state.vault) {
    const id = entry.id ?? entry.vault_id ?? entry.character_id ?? "";
    if (!id) continue;
    const name = entry.name || entry.sheet?.name || "未命名角色";
    const ruleset = normalizeRuleset(entry.ruleset || entry.sheet?.ruleset);
    options.push(`<option value="${escape(id)}">${escape(name)} · ${C.rulesetLabel(ruleset)}</option>`);
  }
  select.innerHTML = options.join("");
  if (Array.from(select.options).some((option) => option.value === current)) select.value = current;
}

function renderBuilder() {
  const hasModule = Boolean(selectedModule());
  const empty = byId("builder-empty");
  const cocForm = byId("builder-coc");
  const dndForm = byId("builder-dnd");
  if (empty) empty.classList.toggle("hidden", hasModule);
  if (cocForm) cocForm.classList.toggle("hidden", !hasModule || state.builder.ruleset !== "coc7e");
  if (dndForm) dndForm.classList.toggle("hidden", !hasModule || state.builder.ruleset !== "dnd5e");
  const subtitle = byId("builder-subtitle");
  if (subtitle) {
    subtitle.textContent = hasModule
      ? `${selectedModule().title} · ${C.rulesetLabel(state.builder.ruleset)} · 规则已自动同步`
      : "选择左侧模组，规则集将自动同步";
  }
  if (!hasModule) {
    syncGmStyleControls();
    updateTopbarContext();
    return;
  }
  ensureCatalog(state.builder.ruleset);
  if (state.builder.ruleset === "coc7e") renderCocPanel();
  else renderDndPanel();
  syncPlayModeControls();
  updateTopbarContext();
}

function updateCocBuilderTip() {
  const el = byId("coc-builder-tip");
  if (!el) return;
  const wanted = String(state.builder.coc.occupation || "").trim();
  const found = COC_OCCUPATION_TIPS.find(
    ([label]) => wanted === label || wanted.includes(label) || label.includes(wanted)
  );
  el.textContent = found ? found[1] : COC_OCCUPATION_TIP_FALLBACK;
}

function updateDndBuilderTip() {
  const el = byId("dnd-builder-tip");
  if (!el) return;
  const info = classInfo(state.builder.dnd.class_id);
  const names = [state.builder.dnd.class_id, info?.zh, info?.name]
    .filter(Boolean)
    .map((value) => String(value));
  const found = DND_CLASS_TIPS.find(([label]) =>
    names.some((name) => name.includes(label) || label.includes(name) || name.toLowerCase() === label.toLowerCase())
  );
  el.textContent = found ? found[1] : DND_CLASS_TIP_FALLBACK;
}

function cocOccupationsRaw() {
  const catalog = state.catalogs.coc7e;
  const raw = catalog && Array.isArray(catalog.occupations) ? catalog.occupations : [];
  const list = raw
    .map((item) => (typeof item === "string" ? { name: item } : item))
    .filter((item) => item && (item.name || item.name_zh));
  if (list.length) return list;
  return [
    { name: "私家侦探", name_en: "Private Investigator", credit_rating: [20, 60], skill_points_formula: "EDU×2 + DEX×2" },
    { name: "记者", name_en: "Journalist" },
    { name: "医生", name_en: "Doctor" },
    { name: "古董商", name_en: "Antiquarian" },
  ];
}

function resolveCocOccupationName(preferred) {
  const wanted = String(preferred || "").trim();
  const list = cocOccupationsRaw();
  const found = list.find((item) => {
    const info = C.cocOccupationInfo(item);
    return (
      info.name === wanted ||
      info.nameEn.toLowerCase() === wanted.toLowerCase() ||
      info.id.toLowerCase() === wanted.toLowerCase()
    );
  });
  return found ? C.cocOccupationInfo(found).name : list[0] ? C.cocOccupationInfo(list[0]).name : wanted;
}

function currentCocOccupationInfo() {
  const wanted = String(state.builder.coc.occupation || "").trim();
  const list = cocOccupationsRaw();
  const found = list.find((item) => {
    const info = C.cocOccupationInfo(item);
    return (
      info.name === wanted ||
      info.nameEn.toLowerCase() === wanted.toLowerCase() ||
      info.id.toLowerCase() === wanted.toLowerCase()
    );
  });
  return found ? C.cocOccupationInfo(found) : C.cocOccupationInfo({ name: wanted });
}

function renderCocOccupationSelect() {
  const select = byId("coc-occupation");
  if (!select) return;
  const query = byId("coc-occupation-search");
  if (query && query !== document.activeElement) query.value = state.builderFilters.cocOccupationQuery;
  const options = C.renderCocOccupationOptions(
    cocOccupationsRaw(),
    state.builder.coc.occupation,
    state.builderFilters.cocOccupationQuery
  );
  select.innerHTML = options;
  const values = Array.from(select.options).map((option) => option.value);
  const current = String(state.builder.coc.occupation || "").trim();
  if (values.includes(current)) {
    select.value = current;
    return;
  }
  if (current) {
    const option = document.createElement("option");
    option.value = current;
    option.textContent = state.builderFilters.cocOccupationQuery
      ? `${current}（当前选择，未匹配筛选）`
      : `${current}（当前选择，规则书未收录）`;
    option.selected = true;
    select.insertBefore(option, select.firstChild || null);
    select.value = current;
    return;
  }
  const first = select.options[0]?.value || "";
  if (first) {
    state.builder.coc.occupation = first;
    select.value = first;
  }
}

function updateCocOccupationHint() {
  const el = byId("coc-occupation-hint");
  if (!el) return;
  const info = currentCocOccupationInfo();
  if (!info.name || info.name === "未命名职业") {
    el.innerHTML = '<span class="occupation-hint-empty">选择一个职业后，这里会显示信用评级、技能点公式与本职技能。</span>';
    return;
  }
  const chips = info.skills
    .slice(0, 8)
    .map(
      (skill) =>
        `<span class="occupation-skill-chip">${escape(skill.name)}${skill.value ? ` ${escape(skill.value)}` : ""}</span>`
    )
    .join("");
  const credit = info.creditRating ? `信用评级 ${info.creditRating}` : "信用评级见规则书";
  const formula = info.formula || "技能点公式见规则书";
  el.innerHTML = `<span class="occupation-hint-title">${escape(info.name)}${
    info.nameEn ? ` · ${escape(info.nameEn)}` : ""
  }</span>
    <span class="occupation-hint-line">${escape(credit)} · ${escape(formula)}</span>
    ${
      chips
        ? `<span class="occupation-hint-line">本职技能</span><span class="occupation-skill-chips">${chips}</span>`
        : '<span class="occupation-hint-line">本职技能数据尚未载入。</span>'
    }`;
}

function updateCompanionToggleCopy(ruleset) {
  const mod = selectedModule();
  const isDnd = normalizeRuleset(ruleset) === "dnd5e";
  const label = byId(isDnd ? "dnd-companion-label" : "coc-companion-label");
  const desc = byId(isDnd ? "dnd-companion-desc" : "coc-companion-desc");
  const toggle = byId(isDnd ? "dnd-companion-toggle" : "coc-companion-toggle");
  const hasCompanion = mod ? mod.has_companion !== false : true;
  const cname = String(mod?.companion_name || "").trim();
  const crole = String(mod?.companion_role || "").trim();
  if (!hasCompanion) {
    if (label) label.textContent = "本模组无预设独立 AI 队友";
    if (desc) desc.textContent = "此模组为纯单人探索配置，无需启用队友。";
    if (toggle) {
      toggle.checked = false;
      toggle.disabled = true;
    }
    return;
  }
  if (toggle) {
    toggle.disabled = false;
    toggle.checked = Boolean(isDnd ? state.builder.dnd.companion : state.builder.coc.companion);
  }
  if (label) {
    label.textContent = cname
      ? `启用独立秘密身份 AI 队友（${cname}）`
      : "启用独立秘密身份 AI 队友";
  }
  if (desc) {
    desc.textContent = crole
      ? `${crole} · 独立角色卡、隐藏目的与信任度。`
      : "TA 有自己的角色卡、隐藏目的与信任度。";
  }
}

function renderCocPanel() {
  const nameInput = byId("coc-name");
  if (nameInput && nameInput !== document.activeElement) nameInput.value = state.builder.coc.name;
  renderCocOccupationSelect();
  updateCocOccupationHint();
  updateCocBuilderTip();
  renderCocAttributes();
  renderCocSkills();
  updateCocPointsUI();
  renderDerivedInto("coc7e", state.derived.coc);
  updateCompanionToggleCopy("coc7e");
  scheduleDerive("coc7e");
}

function renderCocAttributes() {
  const grid = byId("coc-attrs");
  if (!grid) return;
  grid.innerHTML = C.renderCocAttributeGrid(state.builder.coc.attributes, COC_ATTRIBUTE_META);
}

function renderCocSkills() {
  const list = byId("coc-skills");
  if (!list) return;
  const order = cocDisplayedSkills();
  const occSkills = cocOccupationSkillList();
  const bases = {};
  order.forEach((name) => {
    const base = cocSkillBase(name);
    bases[name] = base;
    if (state.builder.coc.skills[name] === undefined) {
      state.builder.coc.skills[name] = base;
    }
  });
  list.innerHTML = C.renderCocSkillSliders(state.builder.coc.skills, {
    order,
    bases,
    occupationSkills: occSkills,
  });
}

function updateCocPointsUI() {
  const el = byId("coc-skill-points");
  if (!el) return;
  const occPool = cocOccupationPoints();
  const intPool = cocInterestPoints();
  const totalPool = occPool + intPool;
  const remaining = totalPool - cocUsedPoints();
  el.textContent = `剩余 ${remaining}（职业 ${occPool} + 兴趣 ${intPool}）`;
  el.classList.toggle("is-invalid", remaining < 0);
  el.classList.toggle("is-ok", remaining >= 0);
}

function updateCocSkillRow(name) {
  const row = $$(".skill-slider-row").find((el) => el.dataset && el.dataset.skillRow === name);
  if (!row) return;
  const base = cocSkillBase(name);
  const value = Number(state.builder.coc.skills[name]) || base;
  const maxVal = Math.max(90, Math.min(99, value));
  const input = row.querySelector("input[type=range]");
  const label = row.querySelector(".skill-value");
  if (input) {
    input.max = String(maxVal);
    input.value = String(value);
    input.style.setProperty("--fill", `${Math.round((value / maxVal) * 100)}%`);
  }
  if (label) {
    label.textContent = String(value);
    label.classList.toggle("is-boosted", value > base);
  }
}

function onCocAttributeInput(input) {
  const key = input.dataset.cocAttr;
  if (!key) return;
  const value = Math.max(1, Math.min(99, Math.round(Number(input.value) || 0)));
  state.builder.coc.attributes[key] = value;
  clampCocSkillsToPool();
  renderCocSkills();
  updateCocPointsUI();
  scheduleDerive("coc7e");
  queueDraftSave();
}

function onCocSkillInput(input) {
  const name = input.dataset.cocSkill;
  if (!name) return;
  const base = cocSkillBase(name);
  const floor = cocInheritedFloor(name);
  const sliderMax = Math.max(90, Math.min(99, floor));
  let value = Math.max(1, Math.min(sliderMax, Math.round(Number(input.value) || base)));
  const names = new Set([...cocDisplayedSkills(), ...Object.keys(state.builder.coc.skills || {})]);
  let otherUsed = 0;
  for (const skill of names) {
    if (skill === name) continue;
    const raw = state.builder.coc.skills[skill];
    if (raw === undefined) continue;
    otherUsed += Math.max(0, (Number(raw) || 0) - cocInheritedFloor(skill));
  }
  const maxValue = Math.min(sliderMax, floor + Math.max(0, cocSkillPool() - otherUsed));
  if (value > maxValue) {
    value = maxValue;
    toast("技能点不够了。先降低其他技能，或提高对应职业属性 / INT。", "amber");
  }
  state.builder.coc.skills[name] = value;
  updateCocSkillRow(name);
  updateCocPointsUI();
  scheduleDerive("coc7e");
  queueDraftSave();
}

function randomCocCharacter() {
  const roll = (n, sides) => {
    let total = 0;
    for (let i = 0; i < n; i += 1) total += Math.floor(Math.random() * sides) + 1;
    return total;
  };
  const attrs = {
    STR: roll(3, 6) * 5,
    CON: roll(3, 6) * 5,
    SIZ: (roll(2, 6) + 6) * 5,
    DEX: roll(3, 6) * 5,
    APP: roll(3, 6) * 5,
    INT: (roll(2, 6) + 6) * 5,
    POW: roll(3, 6) * 5,
    EDU: (roll(2, 6) + 6) * 5,
    LUCK: roll(3, 6) * 5,
  };
  state.builder.coc.attributes = attrs;
  clampCocSkillsToPool();
  renderCocAttributes();
  renderCocSkills();
  updateCocPointsUI();
  scheduleDerive("coc7e");
  queueDraftSave();
  toast("命运重新掷落。属性已随机生成。", "teal", "随机车卡");
}

/* ------------------------------------------------------------------ */
/* D&D builder                                                         */
/* ------------------------------------------------------------------ */

function dndSpellId(spell) {
  return String(spell?.id ?? spell?.spell_id ?? spell?.index ?? spell?.name ?? "");
}

function dndSpellName(spell) {
  return String(spell?.name_zh || spell?.zh_name || spell?.name || dndSpellId(spell));
}

function dndSpellList() {
  const catalog = state.catalogs.dnd5e;
  const spells = catalog && Array.isArray(catalog.spells) ? catalog.spells : [];
  return spells
    .filter((spell) => spell && typeof spell === "object")
    .sort((a, b) => {
      const levelDiff = Number(a.level ?? 0) - Number(b.level ?? 0);
      if (levelDiff) return levelDiff;
      return dndSpellName(a).localeCompare(dndSpellName(b), "zh-CN");
    });
}

function spellIdLookup(list = dndSpellList()) {
  const lookup = new Map();
  for (const spell of list) {
    const id = dndSpellId(spell);
    if (!id) continue;
    for (const variant of [id, id.replace(/[\s_]+/g, "-"), id.replace(/[\s-]+/g, "_")]) {
      lookup.set(variant.toLowerCase(), id);
    }
  }
  return lookup;
}

function canonicalKnownSpellIds(ids, lookup = spellIdLookup()) {
  const result = [];
  for (const raw of Array.isArray(ids) ? ids : []) {
    const found = lookup.get(String(raw || "").toLowerCase());
    if (found && !result.includes(found)) result.push(found);
  }
  return result;
}

function sanitizeKnownSpells() {
  const list = dndSpellList();
  if (!list.length) return;
  const maxLv = maxSpellLevelForClass(state.builder.dnd.class_id, state.builder.dnd.level);
  if (maxLv < 0) {
    if (!state.builder.dnd.from_vault) state.builder.dnd.known_spells = [];
    return;
  }
  const allowCantrips = classAllowsCantrips(state.builder.dnd.class_id);
  const validSpells = C.filterDndSpells(list, {
    availabilityFilter: "class",
    className: state.builder.dnd.class_id,
    maxSpellLevel: maxLv,
    allowCantrips,
  });
  const validIds = new Set(validSpells.map((s) => dndSpellId(s)));
  const lookup = spellIdLookup(list);
  const current = Array.isArray(state.builder.dnd.known_spells) ? state.builder.dnd.known_spells.map(String) : [];
  const kept = canonicalKnownSpellIds(current, lookup).filter((id) => validIds.has(id));
  if (kept.length) {
    state.builder.dnd.known_spells = kept;
    return;
  }
  const defaults = canonicalKnownSpellIds(
    ["fire-bolt", "fire_bolt", "magic-missile", "magic_missile", "shield", "cure-wounds", "sacred-flame", "eldritch-blast", "vicious-mockery", "produce-flame"],
    lookup
  )
    .filter((id) => validIds.has(id))
    .slice(0, 2);
  state.builder.dnd.known_spells = defaults.length ? defaults : Array.from(validIds).slice(0, 2);
}

function sanitizeDndSkillProficiencies() {
  const info = classInfo(state.builder.dnd.class_id);
  const choices = info?.skill_choices || { count: 2, from: [] };
  const allowed = new Set(C.asArray(choices.from));
  const limit = Math.max(0, Number(choices.count) || 2);
  const current = C.asArray(state.builder.dnd.skill_proficiencies)
    .map((s) => String(s || "").trim())
    .filter((s) => allowed.size === 0 || allowed.has(s));
  const unique = Array.from(new Set(current)).slice(0, limit);
  state.builder.dnd.skill_proficiencies = unique;
}

function renderDndSkillProficiencies() {
  const grid = byId("dnd-skill-profs");
  const counter = byId("dnd-skill-prof-count");
  const info = classInfo(state.builder.dnd.class_id);
  const choices = info?.skill_choices || { count: 2, from: [] };
  sanitizeDndSkillProficiencies();
  const selected = state.builder.dnd.skill_proficiencies || [];
  const limit = Math.max(0, Number(choices.count) || 2);
  if (counter) {
    counter.textContent = `已选 ${selected.length} / ${limit}`;
    counter.classList.toggle("is-ok", selected.length <= limit);
    counter.classList.toggle("is-invalid", selected.length > limit);
  }
  if (grid) {
    const skillCatalog = C.asArray(state.catalogs.dnd5e?.skills);
    grid.innerHTML = C.renderDndSkillProficiencyPicker(choices, selected, skillCatalog);
  }
}

function renderDndRacialBonusBar() {
  const bar = byId("dnd-racial-bonus-bar");
  if (!bar) return;
  if (state.builder.dnd.from_vault) {
    bar.innerHTML = `<span class="racial-bonus-chip">档案馆继承角色</span><span>保留原角色等级、经验、属性、技能与背包。</span>`;
    return;
  }
  const bonuses = dndRacialBonuses();
  const entries = Object.entries(bonuses).filter(([, v]) => Number(v) > 0);
  if (!entries.length) {
    bar.innerHTML = "";
    return;
  }
  const chips = entries
    .map(([k, v]) => `<span class="racial-bonus-chip">${escape(DND_ABILITY_ZH[k] || k)} ${escape(k)} +${escape(v)}</span>`)
    .join("");
  bar.innerHTML = `<span>种族/亚种属性加值已自动计入：</span>${chips}`;
}

function syncDndSpellFilterControls() {
  const search = byId("dnd-spell-search");
  const level = byId("dnd-spell-level-filter");
  const availability = byId("dnd-spell-availability");
  if (search && search !== document.activeElement) search.value = state.builderFilters.dndSpellQuery;
  if (level) level.value = state.builderFilters.dndSpellLevel;
  if (availability) availability.value = state.builderFilters.dndSpellAvailability;
}

function renderDndPanel() {
  const nameInput = byId("dnd-name");
  if (nameInput && nameInput !== document.activeElement) nameInput.value = state.builder.dnd.name;
  renderDndSelects();
  renderDndRacialBonusBar();
  updateDndBuilderTip();
  renderDndAbilities();
  renderDndPoints();
  renderCastingNote();
  renderDndSkillProficiencies();
  syncDndSpellFilterControls();
  renderDndSpells();
  updateDndSpeedBadge();
  renderDerivedInto("dnd5e", state.derived.dnd);
  updateCompanionToggleCopy("dnd5e");
  scheduleDerive("dnd5e");
}

function renderDndSelects() {
  const classes = classList();
  const classSelect = byId("dnd-class");
  if (classSelect) {
    const current = String(state.builder.dnd.class_id || "").toLowerCase();
    if (!classes.some((item) => String(item.id).toLowerCase() === current)) {
      state.builder.dnd.class_id = classes[0]?.id || "sorcerer";
    }
    classSelect.innerHTML = classes
      .map((item) => {
        const ability = String(item.ability || "").toUpperCase();
        const abilityZh = DND_ABILITY_ZH[ability] || ability;
        const tip = ability ? `施法主属性 ${abilityZh} ${ability}` : "非施法职业";
        return `<option value="${escape(item.id)}">${escape(item.name)} · ${escape(tip)}</option>`;
      })
      .join("");
    classSelect.value = state.builder.dnd.class_id;
  }
  const levelSelect = byId("dnd-level");
  if (levelSelect) {
    const lv = Math.max(1, Math.min(20, Math.round(Number(state.builder.dnd.level) || 1)));
    state.builder.dnd.level = lv;
    const baseOptions = [1, 2, 3, 4, 5];
    if (lv > 5 && !baseOptions.includes(lv)) baseOptions.push(lv);
    levelSelect.innerHTML = baseOptions
      .map((n) => `<option value="${n}"${n === lv ? " selected" : ""}>Lv.${n}</option>`)
      .join("");
    levelSelect.value = String(lv);
  }
  const races = raceList();
  const raceSelect = byId("dnd-race");
  if (raceSelect) {
    const current = String(state.builder.dnd.race || "").toLowerCase();
    if (!races.some((item) => String(item.id).toLowerCase() === current)) {
      state.builder.dnd.race = races[0]?.id || "human";
    }
    raceSelect.innerHTML = races
      .map((item) => {
        const bonusText = Object.entries(item.ability_bonuses || {})
          .map(([k, v]) => `${k}+${v}`)
          .join("/");
        return `<option value="${escape(item.id)}">${escape(item.name)} · ${escape(item.speed)}尺${bonusText ? ` · ${escape(bonusText)}` : ""}</option>`;
      })
      .join("");
    raceSelect.value = state.builder.dnd.race;
  }
  const subraceField = byId("dnd-subrace-field");
  const subraceSelect = byId("dnd-subrace");
  const currentRace = raceInfo(state.builder.dnd.race);
  const subraces = Array.isArray(currentRace?.subraces) ? currentRace.subraces : [];
  if (subraceField && subraceSelect) {
    if (subraces.length) {
      subraceField.classList.remove("hidden");
      const currentSub = String(state.builder.dnd.subrace || "").toLowerCase();
      if (!subraces.some((s) => String(s.id).toLowerCase() === currentSub)) {
        state.builder.dnd.subrace = subraces[0].id;
      }
      subraceSelect.innerHTML = subraces
        .map((sub) => {
          const bonusText = Object.entries(sub.ability_bonuses || {})
            .map(([k, v]) => `${k}+${v}`)
            .join("/");
          const label = sub.name_zh && sub.name_zh !== sub.name ? `${sub.name_zh} ${sub.name}` : sub.name_zh || sub.name;
          return `<option value="${escape(sub.id)}">${escape(label)}${bonusText ? ` (${escape(bonusText)})` : ""}</option>`;
        })
        .join("");
      subraceSelect.value = state.builder.dnd.subrace;
    } else {
      state.builder.dnd.subrace = "";
      subraceField.classList.add("hidden");
      subraceSelect.innerHTML = "";
    }
  }
}

function renderDndAbilities() {
  const grid = byId("dnd-abilities");
  if (!grid) return;
  grid.innerHTML = C.renderDndAbilitySteppers(
    state.builder.dnd.attributes,
    classCastingAbility(state.builder.dnd.class_id),
    {
      bonuses: dndRacialBonuses(),
      allowExtended: Boolean(state.builder.dnd.from_vault),
    }
  );
}

function renderDndPoints() {
  const el = byId("dnd-pointbuy-remaining");
  if (!el) return;
  if (state.builder.dnd.from_vault) {
    el.textContent = "已继承存档属性";
    el.classList.remove("is-invalid");
    el.classList.add("is-ok");
    return;
  }
  const remaining = dndPointsRemaining();
  el.textContent = `剩余 ${remaining} / 27`;
  el.classList.toggle("is-invalid", remaining < 0);
  el.classList.toggle("is-ok", remaining >= 0);
  const standardBtn = byId("btn-standard-array");
  if (standardBtn) standardBtn.disabled = false;
}

function renderCastingNote() {
  const note = byId("dnd-casting-note");
  if (!note) return;
  const info = classInfo(state.builder.dnd.class_id);
  const ability = classCastingAbility(state.builder.dnd.class_id);
  const className = info?.zh || info?.name || "职业";
  const maxLv = maxSpellLevelForClass(state.builder.dnd.class_id, state.builder.dnd.level);
  if (ability && maxLv >= 0) {
    const abilityZh = DND_ABILITY_ZH[ability] || ability;
    note.className = "casting-note";
    note.innerHTML = `<span class="star">★</span>${escape(className)} Lv.${escape(state.builder.dnd.level)} · 施法主属性 ${escape(abilityZh)} ${escape(ability)} · 最高可施放 ${escape(maxLv)} 环法术 <span class="muted">— 法术豁免 DC = 8 + 熟练加值 + ${escape(abilityZh)}调整值</span>`;
  } else if (ability && maxLv < 0) {
    note.className = "casting-note no-caster";
    note.textContent = `${className}在 2 级解锁施法，当前 1 级无初始法术（可将起始等级切到 Lv.2+ 选择法术）。`;
  } else {
    note.className = "casting-note no-caster";
    note.textContent = `${className}为非施法职业，无初始法术。你仍可进行武器攻击、职业特性与战术动作。`;
  }
}

function dndSpellFilterOptions() {
  const info = classInfo(state.builder.dnd.class_id);
  const lv = state.builder.dnd.level || 1;
  const maxLv = maxSpellLevelForClass(state.builder.dnd.class_id, lv);
  const allowCantrips = classAllowsCantrips(state.builder.dnd.class_id);
  let emptyMessage = "";
  if (!info?.ability) {
    emptyMessage = `${info?.zh || "该职业"}无初始法术。`;
  } else if (maxLv < 0) {
    emptyMessage = `${info?.zh || "该职业"}在 2 级才解锁施法，当前 1 级无初始法术。`;
  }
  return {
    query: state.builderFilters.dndSpellQuery,
    levelFilter: state.builderFilters.dndSpellLevel,
    availabilityFilter: state.builderFilters.dndSpellAvailability,
    className: state.builder.dnd.class_id,
    maxSpellLevel: maxLv,
    allowCantrips,
    emptyMessage,
  };
}

function matchingDndSpells() {
  return C.filterDndSpells(dndSpellList(), dndSpellFilterOptions());
}

function updateDndSpellCount(count = null) {
  const el = byId("dnd-spell-count");
  if (!el) return;
  const total = count === null ? matchingDndSpells().length : count;
  el.textContent = `共 ${total} 个法术 · 已选 ${state.builder.dnd.known_spells.length}`;
}

function renderDndSpells() {
  const container = byId("dnd-spells");
  if (!container) return;
  const filterRow = byId("dnd-spell-filter-row");
  const filterMeta = byId("dnd-spell-filter-meta");
  const options = dndSpellFilterOptions();
  if (options.maxSpellLevel < 0) {
    sanitizeKnownSpells();
    if (filterRow) filterRow.classList.add("hidden");
    if (filterMeta) filterMeta.classList.add("hidden");
    container.innerHTML = C.renderDndSpellPicker([], [], options);
    updateDndSpellCount(0);
    return;
  }
  if (filterRow) filterRow.classList.remove("hidden");
  if (filterMeta) filterMeta.classList.remove("hidden");
  const spells = dndSpellList();
  if (!spells.length) {
    container.innerHTML = '<div class="spell-checklist-empty">规则书法术尚未载入…</div>';
    updateDndSpellCount(0);
    return;
  }
  sanitizeKnownSpells();
  const matching = C.filterDndSpells(spells, options);
  container.innerHTML = C.renderDndSpellPicker(matching, state.builder.dnd.known_spells, options);
  updateDndSpellCount(matching.length);
}

function applyDndSpellFilters() {
  const search = byId("dnd-spell-search");
  const level = byId("dnd-spell-level-filter");
  const availability = byId("dnd-spell-availability");
  if (search) state.builderFilters.dndSpellQuery = search.value;
  if (level) state.builderFilters.dndSpellLevel = level.value;
  if (availability) state.builderFilters.dndSpellAvailability = availability.value;
  renderDndSpells();
}

function updateDndSpeedBadge() {
  const badge = byId("dnd-speed-badge");
  if (!badge) return;
  const sub = selectedSubraceInfo();
  const info = raceInfo(state.builder.dnd.race);
  badge.textContent = `${sub?.speed ?? info?.speed ?? 30} 尺`;
}

function onDndAbilityStep(button) {
  const key = button.dataset.abilityKey;
  const delta = Number(button.dataset.abilityStep);
  if (!key || !Number.isFinite(delta)) return;
  const current = Number(state.builder.dnd.attributes[key]) || 8;
  const minScore = state.builder.dnd.from_vault ? 3 : 8;
  const maxScore = state.builder.dnd.from_vault ? 20 : 15;
  const next = Math.max(minScore, Math.min(maxScore, current + delta));
  if (next === current) return;
  if (delta > 0 && !state.builder.dnd.from_vault) {
    const extra = pointBuyCost(next) - pointBuyCost(current);
    if (extra > dndPointsRemaining()) {
      toast("27 点购买预算不够了。先降低其他属性，或使用标准数组。", "amber", "点数不足");
      return;
    }
  }
  state.builder.dnd.attributes[key] = next;
  renderDndAbilities();
  renderDndPoints();
  scheduleDerive("dnd5e");
  queueDraftSave();
}

function applyStandardArray() {
  state.builder.dnd.from_vault = false;
  const id = String(state.builder.dnd.class_id || "").toLowerCase();
  const priority = DND_CLASS_PRIORITY[id] || DND_ABILITIES.map(([key]) => key);
  const attrs = {};
  priority.forEach((key, index) => {
    attrs[key] = DND_STANDARD_ARRAY[index] ?? 8;
  });
  for (const [key] of DND_ABILITIES) {
    if (attrs[key] === undefined) attrs[key] = 8;
  }
  state.builder.dnd.attributes = attrs;
  renderDndRacialBonusBar();
  renderDndAbilities();
  renderDndPoints();
  scheduleDerive("dnd5e");
  queueDraftSave();
  toast("已填入标准数组 15 / 14 / 13 / 12 / 10 / 8（种族加值自动叠加）。", "teal", "标准数组");
}

/* ------------------------------------------------------------------ */
/* Presets & vault inheritance                                         */
/* ------------------------------------------------------------------ */

function applyQuickPreset() {
  if (!selectedModule()) {
    toast("先选择一个模组，预设会按该模组规则集生成角色。", "amber");
    return;
  }
  if (state.builder.ruleset === "coc7e") {
    const occupation = resolveCocOccupationName("私家侦探");
    Object.assign(state.builder.coc, {
      name: "陈默",
      occupation,
      attributes: { ...COC_DEFAULT_ATTRIBUTES },
      skills: { ...COC_DEFAULT_SKILLS },
      companion: true,
      vault_id: null,
      inherited_skills: null,
      inherited_meta: null,
    });
    state.builderFilters.cocOccupationQuery = "";
    clampCocSkillsToPool();
    renderCocPanel();
    scheduleDerive("coc7e");
    toast(`调查员陈默已就绪：${occupation} · 侦查 45 / 图书馆 50 / 聆听 40。`, "teal", "一键预设开局");
  } else {
    const presetSpells = canonicalKnownSpellIds(["fire-bolt", "fire_bolt", "magic-missile", "magic_missile", "shield"]);
    const fallbackSpells = Array.from(new Set(spellIdLookup().values())).slice(0, 2);
    Object.assign(state.builder.dnd, {
      name: "黎恩",
      class_id: "sorcerer",
      level: 1,
      race: "human",
      subrace: "",
      attributes: { STR: 8, DEX: 13, CON: 14, INT: 10, WIS: 12, CHA: 15 },
      skills: {},
      skill_proficiencies: ["Arcana", "Persuasion"],
      known_spells: presetSpells.length ? presetSpells : fallbackSpells,
      companion: true,
      vault_id: null,
      from_vault: false,
      inherited_sheet: null,
    });
    renderDndPanel();
    scheduleDerive("dnd5e");
    toast("术士黎恩已就绪：魅力 15+1 ★，火焰箭、魔法飞弹与护盾在法术书中。", "teal", "一键预设开局");
  }
  const vaultSelect = byId("vault-select");
  if (vaultSelect) vaultSelect.value = "";
  queueDraftSave();
}

function parseVaultSheet(entry) {
  let sheet = entry.sheet_json ?? entry.sheet ?? entry.character_sheet ?? entry.character ?? {};
  if (typeof sheet === "string") {
    try {
      sheet = JSON.parse(sheet);
    } catch {
      sheet = {};
    }
  }
  return sheet && typeof sheet === "object" ? sheet : {};
}

function applyVaultEntry(entryId) {
  if (!entryId) {
    if (state.builder.ruleset === "coc7e") {
      state.builder.coc.vault_id = null;
      state.builder.coc.inherited_skills = null;
      state.builder.coc.inherited_meta = null;
    } else {
      state.builder.dnd.vault_id = null;
      state.builder.dnd.from_vault = false;
      state.builder.dnd.inherited_sheet = null;
      renderDndPanel();
    }
    return;
  }
  const entry = state.vault.find((item) => String(item.id ?? item.vault_id ?? item.character_id) === String(entryId));
  if (!entry) return;
  const vaultId = String(entry.id ?? entry.vault_id ?? entry.character_id);
  const sheet = parseVaultSheet(entry);
  const rs = normalizeRuleset(entry.ruleset || sheet.ruleset);
  if (rs !== state.builder.ruleset) {
    toast(`该档案属于 ${C.rulesetLabel(rs)}，当前模组使用 ${C.rulesetLabel(state.builder.ruleset)}，不能直接继承。`, "amber", "角色档案馆");
    const select = byId("vault-select");
    if (select) select.value = "";
    return;
  }
  if (rs === "coc7e") {
    state.builder.coc.vault_id = vaultId;
    state.builder.coc.name = sheet.name || entry.name || state.builder.coc.name;
    state.builder.coc.occupation = sheet.occupation || entry.class_or_occupation || state.builder.coc.occupation;
    if (sheet.attributes && typeof sheet.attributes === "object") {
      for (const [key] of COC_ATTRIBUTE_META) {
        if (sheet.attributes[key] !== undefined) {
          state.builder.coc.attributes[key] = Number(sheet.attributes[key]) || state.builder.coc.attributes[key];
        }
      }
    }
    const inheritedSkills = {};
    if (sheet.skills && typeof sheet.skills === "object") {
      const nextSkills = {};
      for (const [name, rawVal] of Object.entries(sheet.skills)) {
        const val = Number(rawVal);
        if (Number.isFinite(val)) {
          nextSkills[name] = Math.max(1, Math.min(99, Math.round(val)));
          inheritedSkills[name] = nextSkills[name];
        }
      }
      state.builder.coc.skills = nextSkills;
    }
    state.builder.coc.inherited_skills = inheritedSkills;
    state.builder.coc.inherited_meta = {
      inventory: Array.isArray(sheet.inventory) ? sheet.inventory : [],
      gold: sheet.gold,
      san: sheet.san,
      max_san: sheet.max_san,
      hp: sheet.hp,
      max_hp: sheet.max_hp,
      luck: sheet.luck,
      notes: sheet.notes || "",
    };
    renderCocPanel();
    scheduleDerive("coc7e");
  } else {
    state.builder.dnd.vault_id = vaultId;
    state.builder.dnd.from_vault = true;
    state.builder.dnd.inherited_sheet = {
      level: Math.max(1, Math.min(20, Math.round(Number(sheet.level) || 1))),
      xp: Number(sheet.xp ?? 0) || 0,
      gold: Number(sheet.gold ?? 0) || 0,
      inventory: Array.isArray(sheet.inventory) ? sheet.inventory : [],
      skills: sheet.skills && typeof sheet.skills === "object" ? { ...sheet.skills } : {},
      hp: sheet.hp,
      max_hp: sheet.max_hp,
    };
    state.builder.dnd.name = sheet.name || entry.name || state.builder.dnd.name;
    state.builder.dnd.level = state.builder.dnd.inherited_sheet.level;
    if (sheet.attributes && typeof sheet.attributes === "object") {
      for (const [key] of DND_ABILITIES) {
        if (sheet.attributes[key] !== undefined) {
          const score = Number(sheet.attributes[key]);
          if (Number.isFinite(score)) {
            state.builder.dnd.attributes[key] = Math.max(3, Math.min(20, Math.round(score)));
          }
        }
      }
    }
    const classRaw = String(sheet.class_name || sheet.class_id || entry.class_or_occupation || "");
    if (classRaw) {
      const match = classList().find(
        (item) =>
          String(item.id).toLowerCase() === classRaw.toLowerCase() ||
          item.name.toLowerCase().includes(classRaw.toLowerCase()) ||
          item.zh.toLowerCase() === classRaw.toLowerCase()
      );
      if (match) state.builder.dnd.class_id = match.id;
    }
    const raceRaw = String(sheet.race || "").trim();
    if (raceRaw) {
      const lowerRace = raceRaw.toLowerCase();
      let matchedRace = null;
      let matchedSub = "";
      for (const r of raceList()) {
        const subHit = C.asArray(r.subraces).find(
          (s) =>
            String(s.id).toLowerCase() === lowerRace ||
            String(s.name || "").toLowerCase() === lowerRace ||
            String(s.name_zh || "").toLowerCase() === lowerRace
        );
        if (subHit) {
          matchedRace = r;
          matchedSub = subHit.id;
          break;
        }
        if (
          String(r.id).toLowerCase() === lowerRace ||
          r.name.toLowerCase().includes(lowerRace) ||
          r.zh.toLowerCase() === lowerRace
        ) {
          matchedRace = r;
          break;
        }
      }
      if (matchedRace) {
        state.builder.dnd.race = matchedRace.id;
        state.builder.dnd.subrace = matchedSub;
      }
    }
    if (sheet.skills && typeof sheet.skills === "object") {
      state.builder.dnd.skills = { ...sheet.skills };
    }
    if (Array.isArray(sheet.known_spells)) {
      state.builder.dnd.known_spells = sheet.known_spells.map(String);
    }
    renderDndPanel();
    scheduleDerive("dnd5e");
  }
  queueDraftSave();
  toast(
    `已完整继承 ${sheet.name || entry.name || "档案馆角色"}${rs === "dnd5e" ? `（Lv.${state.builder.dnd.level}）` : ""} 的角色成长与装备。`,
    "teal",
    "角色档案馆"
  );
  const select = byId("vault-select");
  if (select) select.value = vaultId;
}

/* ------------------------------------------------------------------ */
/* Module selection & draft restoration                                */
/* ------------------------------------------------------------------ */

function selectModule(moduleId, { persist = true, scroll = false } = {}) {
  const module = state.modules.find((item) => String(item.id ?? item.module_id) === String(moduleId));
  if (!module) return;
  state.selectedModuleId = module.id ?? module.module_id;
  state.builder.ruleset = normalizeRuleset(module.ruleset);
  ensureCatalog("coc7e");
  ensureCatalog("dnd5e");
  renderLobbyLists();
  renderBuilder();
  updateTopbarContext();
  if (persist) queueDraftSave();
  if (scroll) {
    const target = byId("builder-title");
    if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
  }
}

function applyDraftPayload(payload) {
  if (!payload || typeof payload !== "object") return { activeSessionId: null };
  const builder = payload.builder && typeof payload.builder === "object" ? payload.builder : {};
  const coc = builder.coc || payload.coc;
  const dnd = builder.dnd || payload.dnd;
  if (coc && typeof coc === "object") {
    if (typeof coc.name === "string" && coc.name) state.builder.coc.name = coc.name;
    if (typeof coc.occupation === "string" && coc.occupation) state.builder.coc.occupation = coc.occupation;
    if (coc.vault_id) state.builder.coc.vault_id = String(coc.vault_id);
    if (coc.inherited_skills && typeof coc.inherited_skills === "object") {
      state.builder.coc.inherited_skills = { ...coc.inherited_skills };
    }
    if (coc.inherited_meta && typeof coc.inherited_meta === "object") {
      state.builder.coc.inherited_meta = { ...coc.inherited_meta };
    }
    if (coc.attributes && typeof coc.attributes === "object") {
      for (const [key] of COC_ATTRIBUTE_META) {
        const value = Number(coc.attributes[key]);
        if (Number.isFinite(value)) state.builder.coc.attributes[key] = value;
      }
    }
    if (coc.skills && typeof coc.skills === "object") {
      for (const [name, rawVal] of Object.entries(coc.skills)) {
        const value = Number(rawVal);
        if (Number.isFinite(value)) state.builder.coc.skills[name] = value;
      }
    }
    if (typeof coc.companion === "boolean") state.builder.coc.companion = coc.companion;
  }
  if (dnd && typeof dnd === "object") {
    if (typeof dnd.name === "string" && dnd.name) state.builder.dnd.name = dnd.name;
    if (typeof dnd.class_id === "string" && dnd.class_id) state.builder.dnd.class_id = dnd.class_id;
    if (Number.isFinite(Number(dnd.level))) {
      state.builder.dnd.level = Math.max(1, Math.min(20, Math.round(Number(dnd.level))));
    }
    if (typeof dnd.race === "string" && dnd.race) state.builder.dnd.race = dnd.race;
    if (typeof dnd.subrace === "string") state.builder.dnd.subrace = dnd.subrace;
    if (dnd.vault_id) state.builder.dnd.vault_id = String(dnd.vault_id);
    if (typeof dnd.from_vault === "boolean") state.builder.dnd.from_vault = dnd.from_vault;
    if (dnd.inherited_sheet && typeof dnd.inherited_sheet === "object") {
      state.builder.dnd.inherited_sheet = { ...dnd.inherited_sheet };
    }
    if (dnd.attributes && typeof dnd.attributes === "object") {
      const minScore = state.builder.dnd.from_vault ? 3 : 8;
      const maxScore = state.builder.dnd.from_vault ? 20 : 15;
      for (const [key] of DND_ABILITIES) {
        const value = Number(dnd.attributes[key]);
        if (Number.isFinite(value)) state.builder.dnd.attributes[key] = Math.max(minScore, Math.min(maxScore, value));
      }
    }
    if (dnd.skills && typeof dnd.skills === "object") state.builder.dnd.skills = { ...dnd.skills };
    if (Array.isArray(dnd.skill_proficiencies)) {
      state.builder.dnd.skill_proficiencies = dnd.skill_proficiencies.map(String);
    }
    if (Array.isArray(dnd.known_spells)) state.builder.dnd.known_spells = dnd.known_spells.map(String);
    if (typeof dnd.companion === "boolean") state.builder.dnd.companion = dnd.companion;
  }
  const ruleset = payload.ruleset || builder.ruleset;
  if (ruleset) state.builder.ruleset = normalizeRuleset(ruleset);
  const gmStyle = payload.gm_style ?? builder.gm_style;
  if (gmStyle === "group_kp" || gmStyle === "tabletop_crisp") state.builder.gmStyle = gmStyle;
  const playMode = payload.play_mode ?? builder.play_mode;
  if (playMode === "solo" || playMode === "companion") state.builder.playMode = playMode;
  clampCocSkillsToPool();
  return {
    selectedModuleId: payload.selected_module_id ?? payload.selectedModuleId ?? null,
    activeSessionId: payload.active_session_id ?? payload.activeSessionId ?? null,
  };
}

/* ------------------------------------------------------------------ */
/* Session lifecycle                                                   */
/* ------------------------------------------------------------------ */

function resetPlayState() {
  clearCompanionSpotlightTimer();
  state.play.acting = "player";
  state.play.streaming = false;
  state.play.sending = false;
  state.play.finishing = false;
  state.play.pendingReaction = null;
  state.play.reactionSubmitting = false;
  state.play.narrationEl = null;
  state.play.narrationTextEl = null;
  state.play.stageEl = null;
  state.play.actions = [];
  state.play.abortController = null;
  state.play.squadSending = false;
  state.play.companionTurnActive = false;
  state.play.companionHasMore = false;
  state.play.companionSpotlightActions = 0;
  state.play.companionMaxSteps = 3;
  state.play.companionSpotlightTimer = null;
  state.play.seenCompanionAction = false;
  state.play.seenHandoff = false;
  state.play.seenCompanionConsult = false;
  state.refreshDebriefFailed = false;
}

async function refreshSessions() {
  try {
    const data = await api.listSessions();
    state.sessions = unwrapCollection(data, ["sessions"]);
    const list = byId("session-list");
    if (list) list.innerHTML = C.renderSessionList(state.sessions);
  } catch {
    /* lobby list refresh is best effort */
  }
}

async function refreshVault() {
  try {
    const data = await api.getVault();
    state.vault = unwrapCollection(data, ["characters", "vault"]);
    renderVaultOptions();
  } catch {
    /* best effort */
  }
}

async function startSession(event) {
  if (event) event.preventDefault();
  const module = selectedModule();
  if (!module) {
    toast("请先选择一个模组。", "amber", "尚未选案");
    return;
  }
  if (state.builder.ruleset === "coc7e") {
    const nameInput = byId("coc-name");
    const occupation = byId("coc-occupation");
    if (nameInput) state.builder.coc.name = nameInput.value.trim() || "无名调查员";
    if (occupation) state.builder.coc.occupation = occupation.value || state.builder.coc.occupation;
    clampCocSkillsToPool();
  } else {
    const nameInput = byId("dnd-name");
    if (nameInput) state.builder.dnd.name = nameInput.value.trim() || "无名冒险者";
    if (!state.builder.dnd.from_vault && dndPointsRemaining() < 0) {
      toast(`27 点购买超额 ${Math.abs(dndPointsRemaining())} 点，请先调整六维属性。`, "crimson", "角色卡未完成");
      return;
    }
  }
  setGlobalLoading(true, "正在开桌…");
  try {
    const sheet = await deriveSheetForStart(state.builder.ruleset);
    const isDnd = state.builder.ruleset === "dnd5e";
    const soloMode = state.builder.playMode === "solo";
    const enabled =
      module.has_companion === false || soloMode
        ? false
        : isDnd
          ? state.builder.dnd.companion
          : state.builder.coc.companion;
    const vaultId = isDnd ? state.builder.dnd.vault_id : state.builder.coc.vault_id;
    const createPayload = {
      module_id: module.id ?? module.module_id,
      character_sheet: sheet,
      enable_companion: Boolean(enabled),
      companion_enabled: Boolean(enabled),
      allow_reaction_pause: true,
      gm_style: normalizeGmStyle(state.builder.gmStyle),
    };
    if (vaultId) createPayload.vault_id = vaultId;
    const data = await api.createSession(createPayload);
    const view = data?.session || data;
    const sessionId = data?.session_id || data?.id || view?.session_id || view?.id;
    if (!sessionId) throw new Error("服务器未返回会话 ID。");
    state.sessionId = sessionId;
    state.sessionVaultId = vaultId || view?.player_vault_id || null;
    state.session = view && view.session_id ? view : { ...(view || {}), session_id: sessionId };
    state.builder.gmStyle = normalizeGmStyle(state.session.gm_style || createPayload.gm_style);
    state.sessionEnded = String(state.session.status || "active") === "ended";
    state.debrief = null;
    resetPlayState();
    clearChronicle();
    appendDivider(`序章 · ${module.title || "未知模组"}`);
    const openingMessages = data?.opening_messages || view?.opening_messages || state.session?.opening_messages || [];
    if (!appendOpeningMessages(openingMessages, { companionName: state.session?.companion?.name || "" })) {
      if (data?.opening_narration) appendNarration(data.opening_narration);
      else appendNotice("序幕已拉开。描述你的第一步行动。");
    }
    const cards = data?.action_cards || state.session?.action_cards || [];
    state.play.actions = C.asArray(cards);
    renderSessionPanels(state.session);
    switchView("play");
    await refreshSessions();
    queueDraftSave();
    toast(`已进入《${module.title || "未知模组"}》。`, "teal", "开桌成功");
  } catch (error) {
    toastError(error, "开桌失败");
  } finally {
    setGlobalLoading(false);
  }
}

function renderRestoredChronicle(view, { heading = "" } = {}) {
  clearChronicle();
  const title = view?.module_title || selectedModule()?.title || "存档恢复";
  if (heading) appendDivider(heading);
  else appendDivider(`序章 · ${title}`);
  const compName = view?.companion?.name || companionName();
  let renderedOpening = appendOpeningMessages(view?.opening_messages, { companionName: compName });
  if (!renderedOpening && view?.opening_narration) {
    appendNarration(view.opening_narration);
    renderedOpening = true;
  }
  const history = C.asArray(view?.history);
  const ruleset = normalizeRuleset(view?.ruleset || state.builder.ruleset);
  if (history.length) {
    for (const turn of history) {
      const html = C.renderHistoryTurn(turn, { companionName: compName, ruleset });
      if (html) appendHtml(html);
    }
    appendDivider(`存档已恢复 · 第 ${view?.current_turn ?? history.length} 回合`);
  } else {
    if (!renderedOpening) {
      appendNotice(
        state.sessionEnded
          ? "本局已结团。幕后真相与队友 HO 已解锁，可在右侧「结团揭秘」查看。"
          : "调查仍在继续。场景、线索与世界事实已从快照恢复。"
      );
    }
  }
  if (state.sessionEnded) {
    appendNotice("本局已结团。幕后真相与队友 HO 已解锁，可在右侧「结团揭秘」查看。");
  } else if (state.play.pendingReaction) {
    appendNotice("有一项检定正在等待你的幸运 / 孤注一掷抉择。");
  }
  scrollChronicle(false);
}

async function openSession(sessionId, { silent = false } = {}) {
  if (!sessionId) return;
  if (!silent) setGlobalLoading(true, "正在调取存档…");
  try {
    const view = await api.getSession(sessionId);
    if (!view || typeof view !== "object") throw new Error("无法读取该存档。");
    state.sessionId = view.session_id || sessionId;
    state.sessionVaultId = view.player_vault_id || null;
    state.session = view;
    state.sessionEnded = String(view.status || "active") === "ended";
    if (view.gm_style) state.builder.gmStyle = normalizeGmStyle(view.gm_style);
    state.debrief = null;
    resetPlayState();
    state.play.pendingReaction = view.pending_reaction || null;
    state.play.actions = C.asArray(view.action_cards);
    const module = state.modules.find(
      (item) => String(item.id ?? item.module_id) === String(view.module_id)
    );
    if (module) {
      state.selectedModuleId = module.id ?? module.module_id;
      state.builder.ruleset = normalizeRuleset(module.ruleset || view.ruleset);
    } else if (view.ruleset) {
      state.builder.ruleset = normalizeRuleset(view.ruleset);
    }
    renderRestoredChronicle(view);
    renderSessionPanels(view);
    if (state.sessionEnded) {
      await ensureDebrief();
      setInspectorTab("debrief");
    }
    switchView("play");
    if (!silent) toast(`已恢复第 ${view.current_turn ?? 0} 回合的存档。`, "teal", "继续跑团");
    queueDraftSave();
  } catch (error) {
    toastError(error, "读取存档失败");
  } finally {
    if (!silent) setGlobalLoading(false);
  }
}

async function deleteSessionById(sessionId, title = "") {
  const id = String(sessionId || "").trim();
  if (!id) return;
  const label = title ? `《${title}》` : id.slice(0, 8);
  const confirmed = window.confirm(`确定要永久删除存档 ${label} 吗？该存档的回合记录与快照将一并清除。`);
  if (!confirmed) return;
  try {
    await api.deleteSession(id);
    if (String(state.sessionId || "") === id) {
      state.sessionId = null;
      state.sessionVaultId = null;
      state.session = null;
      state.sessionEnded = false;
      state.debrief = null;
      resetPlayState();
      clearChronicle();
      if (state.view === "play") switchView("lobby");
      updateTopbarContext();
      queueDraftSave();
    }
    await refreshSessions();
    toast(`已删除存档 ${label}。`, "teal", "存档管理");
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) {
      await refreshSessions();
      toast("该存档已不存在，已刷新列表。", "amber", "存档管理");
    } else {
      toastError(error, "删除存档失败");
    }
  }
}

async function performRest(kind) {
  if (!state.sessionId || state.play.resting || state.play.streaming) return;
  if (state.sessionEnded) {
    toast("本局已结团，无法休整。", "amber");
    return;
  }
  if (activeRuleset() !== "dnd5e") {
    toast("短休与长休仅适用于 D&D 5e 规则集。", "amber");
    return;
  }
  if (state.play.pendingReaction || state.session?.status === "waiting_reaction") {
    toast("请先完成当前挂起的抉择。", "amber");
    return;
  }
  const restKind = kind === "long" ? "long" : "short";
  const label = restKind === "long" ? "长休" : "短休";
  state.play.resting = true;
  updateControls();
  try {
    const data = await api.restSession(state.sessionId, restKind);
    const view = data?.session || (await api.getSession(state.sessionId));
    if (view && typeof view === "object") {
      state.session = view;
      renderSessionPanels(view);
    }
    const summaryParts = [];
    if (data?.message) summaryParts.push(String(data.message));
    if (data?.healed || data?.hp_recovered) {
      summaryParts.push(`生命恢复 +${data.healed ?? data.hp_recovered}`);
    }
    if (data?.hit_dice_spent) summaryParts.push(`消耗生命骰 ${data.hit_dice_spent}`);
    if (data?.slots_restored) summaryParts.push("法术位已回复");
    if (data?.resources_restored) summaryParts.push("职业资源已回复");
    const desc =
      data?.narration ||
      data?.summary ||
      (summaryParts.length ? summaryParts.join(" · ") : `${label}完成，角色状态已更新。`);
    appendDirector({ title: `D&D ${label}`, text: desc });
    toast(`${label}完成！${summaryParts[0] || "状态已同步更新。"}`, "teal", label);
    await refreshSessions();
  } catch (error) {
    toastError(error, `${label}失败`);
  } finally {
    state.play.resting = false;
    if (state.session) renderSessionPanels(state.session);
    updateControls();
  }
}

/* ------------------------------------------------------------------ */
/* Session panel rendering                                             */
/* ------------------------------------------------------------------ */

function renderSessionPanels(view) {
  if (!view || typeof view !== "object") return;
  state.session = view;
  state.sessionId = view.session_id || state.sessionId;
  const ruleset = normalizeRuleset(view.ruleset || state.builder.ruleset);
  state.sessionEnded = String(view.status || "active") === "ended";
  const player = view.player || {};
  const companion = view.companion || null;
  const room = view.current_room && typeof view.current_room === "object" ? view.current_room : {};

  const catalog = state.catalogs[ruleset] && typeof state.catalogs[ruleset] === "object" ? state.catalogs[ruleset] : {};
  const sheet = byId("player-sheet");
  if (sheet) {
    sheet.innerHTML = C.renderPlayerSheet(player, {
      ruleset,
      spellCatalog: C.asArray(catalog.spells),
      skillCatalog: C.asArray(catalog.skills),
      ended: state.sessionEnded,
      resting: state.play.resting,
    });
  }
  const dockRest = byId("dock-rest-group");
  if (dockRest) {
    const showRest = ruleset === "dnd5e" && !state.sessionEnded;
    dockRest.classList.toggle("hidden", !showRest);
  }
  const companionEl = byId("companion-card");
  if (companionEl) {
    const present =
      !room.room_id || !companion?.room_id || String(room.room_id) === String(companion.room_id);
    companionEl.innerHTML = C.renderCompanionCard(companion, {
      ended: state.sessionEnded,
      hoReveal: debriefHoText(),
      present,
    });
    if (state.sessionEnded) {
      const delegate = companionEl.querySelector("[data-companion-delegate]");
      if (delegate) delegate.remove();
    }
  }
  const inventory = byId("inventory-card");
  if (inventory) inventory.innerHTML = C.renderInventoryCard(player.inventory || player.items || [], { companionName: companionName() });

  const roomName = byId("scene-room-name");
  if (roomName) roomName.textContent = room.name || room.room_id || "未知房间";
  const roomDesc = byId("scene-room-desc");
  if (roomDesc) roomDesc.textContent = room.description || "";
  const clockBadge = byId("scene-clock");
  if (clockBadge) {
    const label = view.clock_label || C.formatClock(view.in_game_minutes);
    clockBadge.textContent = `🕒 ${label}`;
  }
  const combat = byId("scene-combat");
  if (combat) {
    const html = C.renderCombatPill(view);
    combat.innerHTML = html;
    combat.classList.toggle("hidden", !html);
  }
  const exits = byId("scene-exits");
  if (exits) exits.innerHTML = C.renderExits(room.exits || view.exits || []);
  const objects = byId("scene-objects");
  if (objects) objects.innerHTML = C.renderObjects(room.objects || view.objects || []);

  const clocks = byId("clock-container");
  if (clocks) clocks.innerHTML = C.renderClocks(view.clocks);
  const clues = byId("clue-board");
  if (clues) {
    const shownClues = C.asArray(view.clues);
    const lockedCount = view.locked_clue_count ?? Math.max(0, Number(view.total_clue_count || 0) - shownClues.length);
    clues.innerHTML = C.renderClueBoard(shownClues, lockedCount);
  }
  const facts = byId("facts-ledger");
  if (facts) facts.innerHTML = C.renderFactsLedger(view.facts, { showExpired: state.showExpiredFacts });
  const timeline = byId("timeline-list");
  if (timeline) timeline.innerHTML = C.renderTimeline(view.timeline, { currentTurn: view.current_turn });

  const debriefLocked = byId("debrief-locked");
  const debriefPanel = byId("debrief-panel");
  if (state.sessionEnded) {
    if (debriefLocked) debriefLocked.classList.add("hidden");
    if (debriefPanel) {
      if (state.debrief) {
        debriefPanel.classList.remove("hidden");
        debriefPanel.innerHTML = C.renderDebrief(state.debrief, {
          endingId: view.ending_id || state.debrief.ending_id,
          companionName: companion?.name || companionName(),
        });
      } else {
        debriefPanel.classList.remove("hidden");
        debriefPanel.innerHTML = `<div class="debrief-section"><h3>正在解密终幕档案…</h3><div class="debrief-empty">幕后真相、队友 HO 与独白即将展开。</div></div>`;
        ensureDebrief();
      }
    }
  } else {
    if (debriefLocked) debriefLocked.classList.remove("hidden");
    if (debriefPanel) {
      debriefPanel.classList.add("hidden");
      debriefPanel.innerHTML = "";
    }
  }

  if (view.pending_reaction) state.play.pendingReaction = view.pending_reaction;
  if (state.sessionEnded) {
    state.play.pendingReaction = null;
    const cards = byId("action-cards");
    if (cards) cards.innerHTML = `<div class="action-cards-empty">本局已结团。可查看右侧复盘，或从时间轴选择回合分叉重玩。</div>`;
  } else {
    renderActionDock(view.action_cards ?? state.play.actions);
  }
  if (state.play.pendingReaction && !state.sessionEnded) {
    renderReactionBanner(state.play.pendingReaction);
  }
  renderTurnIndicator(view);
  renderSquadPanel(view);
  updateTopbarContext();
  updateControls();
}

/* ------------------------------------------------------------------ */
/* Turn indicator + persistent squad chat                              */
/* ------------------------------------------------------------------ */

function renderTurnIndicator(view = state.session) {
  const banner = byId("turn-banner");
  if (!banner) return;
  const enabled = Boolean(view?.companion_enabled) && companionAvailable();
  const options = {
    companionEnabled: enabled,
    companionName: companionName(),
    activeTurnActor: view?.active_turn_actor || "player",
    turnPhase: view?.turn_phase || "awaiting_player",
    inCombat: Boolean(view?.in_combat),
  };
  const info = C.turnBannerState(options);
  banner.className = `turn-banner ${info.cls}${info.hidden ? " hidden" : ""}`;
  banner.innerHTML = C.renderTurnBanner(options);
}

function renderSquadPanel(view = state.session) {
  const panel = byId("squad-panel");
  if (!panel) return;
  const available = Boolean(view?.companion_enabled) && companionAvailable();
  panel.classList.toggle("hidden", !available);
  if (!available) return;
  panel.classList.toggle("is-collapsed", Boolean(state.play.squadCollapsed));
  const collapseBtn = byId("btn-squad-collapse");
  if (collapseBtn) {
    collapseBtn.setAttribute("aria-expanded", state.play.squadCollapsed ? "false" : "true");
    collapseBtn.setAttribute("aria-label", state.play.squadCollapsed ? "展开小队沟通框" : "折叠小队沟通框");
    collapseBtn.textContent = state.play.squadCollapsed ? "›" : "‹";
  }
  const name = companionName();
  const title = byId("squad-title");
  if (title) title.textContent = `与 ${name} 的沟通`;
  const sameRoom = typeof view?.same_room === "boolean" ? view.same_room : sessionSameRoom();
  const playerRoom = view?.player_room_name || view?.current_room?.name || "当前房间";
  const compRoom = view?.companion_room_name || view?.companion?.room_id || "另一处";
  const badge = byId("squad-room-badge");
  if (badge) {
    badge.classList.toggle("is-split", !sameRoom);
    badge.textContent = sameRoom
      ? `同在「${playerRoom}」· 可随时商量`
      : `分头中 · 对方在「${compRoom}」，无法直接交谈`;
  }
  const consultBanner = byId("squad-consult-banner");
  const consulting = String(view?.turn_phase || "") === "companion_consulting" && sameRoom;
  if (consultBanner) consultBanner.classList.toggle("hidden", !consulting);
  const consultText = byId("squad-consult-text");
  if (consultText && consulting) {
    consultText.textContent = `轮到 ${name} 行动，${name} 先来跟你商量`;
  }
  const forceBtn = byId("btn-companion-force-act");
  if (forceBtn) {
    forceBtn.textContent = `商量好了，让${name}行动`;
    forceBtn.disabled = state.play.streaming || state.sessionEnded;
  }
  const lockNote = byId("squad-lock-note");
  if (lockNote) {
    lockNote.classList.toggle("hidden", sameRoom);
    if (!sameRoom) {
      lockNote.textContent = `你们不在同一房间，无法直接交谈（汇合后自动恢复）。${name} 在「${compRoom}」。`;
    }
  }
  const messagesEl = byId("squad-messages");
  if (messagesEl) {
    const chat = C.asArray(view?.squad_chat);
    let html = C.renderSquadChat(chat, {
      companionName: name,
      playerName: view?.player?.name || "你",
    });
    if (consulting && chat.length) {
      const last = chat[chat.length - 1];
      if (last && last.sender === "companion") {
        html = html.replace(
          /<div class="squad-msg is-companion([^"]*)"/,
          '<div class="squad-msg is-companion$1 is-highlight"'
        );
      }
    }
    messagesEl.innerHTML = html;
    messagesEl.scrollTop = messagesEl.scrollHeight;
  }
  const squadInput = byId("squad-chat-input");
  const squadSend = byId("btn-squad-send");
  const locked =
    !sameRoom || state.play.streaming || state.play.squadSending || state.sessionEnded || !available;
  if (squadInput) {
    squadInput.disabled = locked;
    squadInput.placeholder = sameRoom
      ? "在小队沟通框里随时商量（绝不推进回合）"
      : "你们不在同一房间，汇合后恢复沟通";
  }
  if (squadSend) squadSend.disabled = locked;
}

/* ------------------------------------------------------------------ */
/* Input/actor controls                                                */
/* ------------------------------------------------------------------ */

const DEFAULT_INPUT_PLACEHOLDER =
  "描述你的具体行动或对白（场外查信息可点「问 KP」）";
const DEFAULT_DOCK_HINT = "Enter 发送 · Shift+Enter 换行 · 骰子与校验均由服务器裁决";

function updateControls() {
  const ended = state.sessionEnded;
  const pending = Boolean(state.play.pendingReaction) || state.session?.status === "waiting_reaction";
  const sending = Boolean(state.play.sending);
  const busy = Boolean(state.play.sending || state.play.streaming);
  const hasSession = Boolean(state.sessionId);
  const inCombat = Boolean(state.session?.in_combat);
  const phase = companionTurnPhase();
  const companionTurnMode = companionEnabled() && companionIsActing();
  const companionWorking =
    companionTurnMode &&
    (phase === "companion_turn" || phase === "companion_consulting" || phase === "combat_turn");
  const consulting = companionTurnMode && phase === "companion_consulting";
  const combatWaitingCompanion = inCombat && companionWorking;
  const disabled = !hasSession || ended || pending || sending;
  const playerDisabled = disabled || combatWaitingCompanion;

  const input = byId("player-input");
  const send = byId("btn-send");
  const spinner = byId("send-spinner");
  const label = $(".send-label", send || document);
  if (input) {
    input.disabled = playerDisabled;
    input.placeholder = ended
      ? "本局已结团 — 请查看复盘，或从时间轴分叉重玩"
      : pending
        ? "请先完成上方的幸运 / 孤注一掷抉择…"
        : combatWaitingCompanion
          ? `战斗中轮到 ${companionName()} 行动…`
          : consulting
            ? `${companionName()} 在小队框找你商量，直接发话即可接回镜头`
            : companionWorking
              ? `${companionName()} 还在接着行动，你随时可以直接发话插嘴…`
              : DEFAULT_INPUT_PLACEHOLDER;
  }
  if (send) {
    send.disabled = playerDisabled;
    send.setAttribute("aria-busy", busy ? "true" : "false");
  }
  const askKpBtn = byId("btn-ask-kp");
  if (askKpBtn) askKpBtn.disabled = !hasSession;
  if (spinner) spinner.classList.toggle("hidden", !busy);
  if (label) label.textContent = busy ? "演绎中" : "发送";

  const actorCompanion = byId("actor-companion");
  if (actorCompanion) actorCompanion.disabled = !companionAvailable() || ended || sending;
  const actorPlayer = byId("actor-player");
  if (actorPlayer) actorPlayer.disabled = ended || combatWaitingCompanion;
  if (state.play.acting === "companion" && !companionAvailable()) {
    state.play.acting = "player";
  }
  $$(".actor-pill").forEach((button) => {
    button.classList.toggle("is-active", button.dataset.actor === state.play.acting);
  });
  $$("#action-cards .action-card").forEach((button) => {
    button.disabled = playerDisabled;
  });

  const squadInput = byId("squad-chat-input");
  const squadSend = byId("btn-squad-send");
  const sameRoom = sessionSameRoom();
  const squadLocked =
    !sameRoom || busy || state.play.squadSending || ended || pending || !companionEnabled();
  if (squadInput) {
    squadInput.disabled = squadLocked;
    squadInput.placeholder = sameRoom
      ? "在小队沟通框里随时商量（绝不推进回合）"
      : "你们不在同一房间，汇合后恢复沟通";
  }
  if (squadSend) squadSend.disabled = squadLocked;
  const forceBtn = byId("btn-companion-force-act");
  if (forceBtn) forceBtn.disabled = ended || sending || !sameRoom || !consulting;

  const hint = byId("dock-hint");
  if (hint) {
    const spotlightHintActive =
      hasSession &&
      !ended &&
      !inCombat &&
      companionEnabled() &&
      (Boolean(state.play.companionHasMore) || companionWorking);
    if (spotlightHintActive) {
      hint.textContent = consulting
        ? `${companionName()} 在小队沟通框找你商量，你随时可以直接发话…`
        : `${companionName()} 还在接着行动，你随时可以直接发话插嘴…`;
      hint.classList.add("is-spotlight-hint");
    } else {
      hint.textContent = DEFAULT_DOCK_HINT;
      hint.classList.remove("is-spotlight-hint");
    }
  }

  const characterPane = byId("pane-character");
  if (characterPane) {
    const inventory = characterPane.querySelectorAll(".item-action");
    inventory.forEach((button) => {
      button.disabled = ended || busy || combatWaitingCompanion;
    });
    const delegate = characterPane.querySelector("[data-companion-delegate]");
    if (delegate) delegate.disabled = ended || busy || !companionAvailable();
    const restButtons = characterPane.querySelectorAll("[data-session-rest]");
    restButtons.forEach((button) => {
      button.disabled =
        ended ||
        busy ||
        pending ||
        combatWaitingCompanion ||
        state.play.resting ||
        String(state.session?.player?.status || "") === "dead";
    });
  }
  $$("#dock-rest-group [data-session-rest]").forEach((button) => {
    button.disabled =
      ended ||
      busy ||
      pending ||
      combatWaitingCompanion ||
      state.play.resting ||
      String(state.session?.player?.status || "") === "dead";
  });
}

function setActing(actor) {
  const wanted = actor === "companion" ? "companion" : "player";
  if (wanted === "companion" && !companionAvailable()) {
    toast("当前没有在场的 AI 队友可以行动。", "amber");
    return;
  }
  state.play.acting = wanted;
  updateControls();
  const input = byId("player-input");
  if (input && !input.disabled) input.focus();
}

function renderActionDock(cards) {
  const container = byId("action-cards");
  if (!container) return;
  state.play.actions = C.asArray(cards);
  container.innerHTML = C.renderActionCards(state.play.actions, {
    companionName: companionName(),
    disabled: state.sessionEnded,
    ruleset: activeRuleset(),
    player: state.session?.player || null,
    companion: state.session?.companion || null,
  });
  updateControls();
}

/* ------------------------------------------------------------------ */
/* Chronicle feed                                                      */
/* ------------------------------------------------------------------ */

function chronicleEl() {
  return byId("chronicle");
}

function chronicleInner() {
  return byId("chronicle-inner");
}

function scrollChronicle(smooth = true) {
  const el = chronicleEl();
  if (!el) return;
  window.requestAnimationFrame(() => {
    el.scrollTo({ top: el.scrollHeight, behavior: smooth ? "smooth" : "auto" });
  });
}

function clearChronicle() {
  const inner = chronicleInner();
  if (inner) inner.innerHTML = "";
  state.play.narrationEl = null;
  state.play.narrationTextEl = null;
  state.play.stageEl = null;
  resetStageStepperIdle();
}

function appendHtml(html) {
  const inner = chronicleInner();
  if (!inner || !html) return null;
  inner.insertAdjacentHTML("beforeend", html);
  scrollChronicle();
  return inner.lastElementChild;
}

function appendDivider(text) {
  return appendHtml(`<div class="chronicle-turn-divider">${escape(text)}</div>`);
}

function appendNotice(text, { error = false } = {}) {
  return appendHtml(C.renderNotice(text, { error }));
}

function appendNarration(text, options = {}) {
  if (!text) return null;
  return appendHtml(C.renderNarration(text, { streaming: false, speaker: "KP", ...options }));
}

function ensureNarrationEl() {
  if (state.play.narrationEl && state.play.narrationEl.isConnected) return state.play.narrationTextEl;
  const inner = chronicleInner();
  if (!inner) return null;
  inner.insertAdjacentHTML("beforeend", C.renderNarration("", { streaming: true, speaker: "KP" }));
  const card = inner.lastElementChild;
  state.play.narrationEl = card;
  state.play.narrationTextEl = card ? card.querySelector(".narration-text") : null;
  return state.play.narrationTextEl;
}

function appendNarrationToken(text) {
  const chunk = String(text ?? "");
  if (!chunk) return;
  const target = ensureNarrationEl();
  if (!target) return;
  target.appendChild(document.createTextNode(chunk));
  scrollChronicle(false);
}

function finalizeNarration() {
  const card = state.play.narrationEl;
  const textEl = state.play.narrationTextEl;
  if (card && card.isConnected) {
    card.classList.remove("is-streaming");
    if (textEl && !textEl.textContent.trim()) card.remove();
  }
  state.play.narrationEl = null;
  state.play.narrationTextEl = null;
}

function stageSlotEl() {
  let slot = byId("stage-slot");
  if (slot) return slot;
  const dock = byId("action-dock");
  if (!dock || !dock.parentElement) return null;
  slot = document.createElement("div");
  slot.className = "stage-slot";
  slot.id = "stage-slot";
  slot.setAttribute("aria-live", "polite");
  slot.setAttribute("aria-label", "回合处理进度槽位");
  dock.parentElement.insertBefore(slot, dock);
  return slot;
}

function enforceSingleStageStepper(slot) {
  if (!slot) return;
  $$(".stage-stepper").forEach((el) => {
    if (!slot.contains(el)) el.remove();
  });
}

function renderStageIntoSlot(stage = 1, { allDone = false, idle = false } = {}) {
  const slot = stageSlotEl();
  if (!slot) return null;
  slot.innerHTML = C.renderStageStepper(stage, { allDone, idle });
  enforceSingleStageStepper(slot);
  const inner = chronicleInner();
  if (inner) inner.querySelectorAll(".stage-stepper").forEach((el) => el.remove());
  state.play.stageEl = slot.querySelector(".stage-stepper");
  return state.play.stageEl;
}

function beginStageStepper() {
  renderStageIntoSlot(1);
}

function resetStageStepperIdle() {
  renderStageIntoSlot(1, { idle: true });
}

function updateStageStep(stage, { allDone = false } = {}) {
  renderStageIntoSlot(stage, { allDone });
}

function stageFromEvent(data) {
  if (data == null) return null;
  if (typeof data === "number" || typeof data === "string") return data;
  if (typeof data !== "object") return null;
  return data.stage ?? data.step ?? data.stage_index ?? data.phase ?? data.name ?? data.status ?? null;
}

function appendDice(data) {
  if (!data) return;
  if (Array.isArray(data)) {
    data.forEach((roll) => appendDice(roll));
    return;
  }
  if (Array.isArray(data.dice_rolls)) {
    const rolls = data.dice_rolls;
    rolls.forEach((roll) => {
      if (roll && typeof roll === "object") {
        appendHtml(C.renderDiceCard(roll, { companionName: companionName() }));
      }
    });
    if (!rolls.length && data.auto_success) {
      appendHtml(
        C.renderDiceCard(
          {
            ruleset: state.session?.ruleset,
            tier: "auto_succeed",
            success: true,
            label: "自动通过无需掷骰",
            check_type: "自动判定 · 无需掷骰",
          },
          { companionName: companionName() }
        )
      );
    }
    const hiddenCount = Number(data.hidden_count || 0);
    if (hiddenCount > 0) {
      appendNotice(`暗骰 ×${hiddenCount}：隐藏检定的结果不会直接公开。`);
    }
    return;
  }
  if (typeof data === "object" && (data.skill || data.dice_expr || data.total || data.tier || data.is_hidden)) {
    appendHtml(C.renderDiceCard(data, { companionName: companionName() }));
  }
}

function appendVerifier(data) {
  if (!data) return;
  appendHtml(C.renderVerifierNotice(typeof data === "string" ? { message: data } : data));
}

function appendCompanion(data) {
  if (!data) return;
  let entry = data;
  if (typeof entry === "string") entry = { text: entry };
  const text = entry.public_speech ?? entry.text ?? entry.speech ?? entry.dialogue ?? "";
  if (!String(text || "").trim()) return;
  appendHtml(C.renderCompanionDialogue(entry, { companionName: companionName() }));
}

function appendCompanionAction(data) {
  if (!data) return;
  const entry = typeof data === "string" ? { text: data } : data;
  const text = entry.text ?? entry.public_speech ?? entry.action ?? entry.player_input ?? "";
  if (!String(text || "").trim()) return;
  appendHtml(C.renderCompanionAction(entry, { companionName: companionName() }));
}

function appendTurnHandoff(data) {
  if (!data) return;
  const entry = typeof data === "string" ? { message: data } : data;
  appendHtml(C.renderTurnHandoff(entry, { companionName: companionName() }));
}

function handleCompanionConsult(data) {
  if (!data || typeof data !== "object") return;
  clearCompanionSpotlightTimer();
  state.play.companionHasMore = false;
  const chat = Array.isArray(data.squad_chat) ? data.squad_chat : null;
  state.session = {
    ...(state.session || {}),
    squad_chat: chat || state.session?.squad_chat || [],
    turn_phase: data.turn_phase || "companion_consulting",
    active_turn_actor: data.active_turn_actor || "companion",
  };
  state.play.squadCollapsed = false;
  renderTurnIndicator(state.session);
  renderSquadPanel(state.session);
  updateControls();
  const input = byId("squad-chat-input");
  if (input && !input.disabled) input.focus();
  toast(
    String(data.message || `${companionName()} 在小队沟通框找你商量。`),
    "gold",
    companionName()
  );
}

function appendOpeningMessages(messages, { companionName: fallbackCompanion = "" } = {}) {
  const list = C.asArray(messages);
  if (!list.length) return false;
  const defaultCompanion = fallbackCompanion || companionName();
  let rendered = false;
  for (const raw of list) {
    if (!raw) continue;
    const msg = typeof raw === "string" ? { role: "kp", text: raw } : raw;
    const role = String(msg.role || "kp").toLowerCase();
    const text = String(msg.text ?? msg.public_speech ?? msg.speech ?? "").trim();
    if (!text) continue;
    if (role === "companion") {
      const speaker = String(msg.name || msg.speaker || defaultCompanion || "队友");
      appendHtml(
        C.renderCompanionDialogue(
          { name: speaker, public_speech: text },
          { companionName: speaker }
        )
      );
    } else {
      const speaker = String(msg.speaker || msg.name || "KP");
      appendNarration(text, { speaker });
    }
    rendered = true;
  }
  return rendered;
}

function appendDirector(data) {
  if (!data) return;
  appendHtml(C.renderDirectorEvent(typeof data === "string" ? { text: data } : data));
}

function appendRefereeRuling(data) {
  if (!data || typeof data !== "object") return;
  const tier = String(data.ruling_tier || data.tier || "");
  if (tier === "reject_overreach" || data.reject_message || data.rejected) {
    appendVerifier({
      title: "越权行动被拦截",
      message: data.reject_message || data.ruling_reason || "该行动超出了角色能力或世界规则允许的范围。",
    });
  }
}

function removeReactionBanner() {
  $$(".reaction-banner").forEach((el) => el.remove());
}

function renderReactionBanner(pending) {
  if (!pending || state.sessionEnded) return;
  state.play.pendingReaction = pending;
  removeReactionBanner();
  appendHtml(C.renderReactionBar(pending));
  updateControls();
  scrollChronicle();
}

function clearPendingReaction() {
  state.play.pendingReaction = null;
  removeReactionBanner();
  updateControls();
}

function extractNarrationChunk(data) {
  if (typeof data === "string") return data;
  if (!data || typeof data !== "object") return "";
  return (
    data.delta ??
    data.token ??
    data.text ??
    data.content ??
    data.narration_delta ??
    data.narration ??
    ""
  );
}

function extractActionCards(data) {
  if (Array.isArray(data)) return data;
  if (!data || typeof data !== "object") return [];
  return C.asArray(data.action_cards ?? data.actions ?? data.cards ?? []);
}

function extractSessionPatch(data) {
  if (!data || typeof data !== "object") return null;
  if (data.session && typeof data.session === "object") return data.session;
  if (data.view && typeof data.view === "object" && data.view.session_id) return data.view;
  if (data.session_view && typeof data.session_view === "object") return data.session_view;
  return null;
}

/* ------------------------------------------------------------------ */
/* Turn execution                                                      */
/* ------------------------------------------------------------------ */

function applyingSessionView(view) {
  if (!view || typeof view !== "object") return;
  state.session = view;
  state.sessionId = view.session_id || state.sessionId;
  state.sessionEnded = String(view.status || "active") === "ended";
  renderSessionPanels(view);
}

function applyStatePatch(data) {
  if (!data) return;
  const fullView = extractSessionPatch(data);
  if (fullView) {
    applyingSessionView(fullView);
  } else if (state.session && typeof data === "object") {
    const patch = data.patch && typeof data.patch === "object" ? data.patch : data.state && typeof data.state === "object" ? data.state : data;
    const allowed = [
      "player",
      "companion",
      "current_room",
      "in_combat",
      "zone_map",
      "in_game_minutes",
      "clock_label",
      "clocks",
      "clues",
      "locked_clue_count",
      "facts",
      "timeline",
      "action_cards",
      "pending_reaction",
      "status",
      "current_turn",
      "state_revision",
      "ending_id",
      "npcs",
      "companion_enabled",
      "active_turn_actor",
      "turn_phase",
      "spotlight_actor",
      "player_spotlight_actions",
      "companion_spotlight_actions",
      "max_spotlight_steps",
      "same_room",
      "player_room_name",
      "companion_room_name",
      "squad_chat",
    ];
    const next = { ...state.session };
    let changed = false;
    for (const key of allowed) {
      if (Object.prototype.hasOwnProperty.call(patch, key)) {
        next[key] = patch[key];
        changed = true;
      }
    }
    if (changed) {
      state.session = next;
      if (next.status === "waiting_reaction" && next.pending_reaction) {
        state.play.pendingReaction = next.pending_reaction;
      }
      renderSessionPanels(next);
    }
  }
  if (data && typeof data === "object") {
    if (data.director && typeof data.director === "object" && (data.director.text || data.director.message || data.director.description)) {
      appendDirector(data.director);
    }
    if (data.fail_forward && typeof data.fail_forward === "object") appendDirector(data.fail_forward);
    if (data.clock_tick && typeof data.clock_tick === "object") appendDirector(data.clock_tick);
    if (data.clue_unlocked) {
      const clue = data.clue_unlocked;
      const title = typeof clue === "string" ? clue : clue.title || clue.name || clue.clue_id || "新线索";
      appendNotice(`线索解锁：${title}`);
    }
  }
}

function handleStreamErrorEvent(data) {
  let message = "裁判或叙事引擎返回了错误。";
  if (typeof data === "string") message = data;
  else if (data && typeof data === "object") {
    message = data.message || data.error || data.detail || data.reason || message;
    if (typeof message === "object") message = errorMessage(message);
  }
  appendNotice(`回合错误：${message}`, { error: true });
  toast(message, "crimson", "回合错误");
}

function processDonePayload(data) {
  if (!data || typeof data !== "object") return;
  if (!state.play.seenDice && Array.isArray(data.dice_rolls) && data.dice_rolls.length) {
    state.play.seenDice = true;
    data.dice_rolls.forEach((roll) => appendDice(roll));
  }
  if (!state.play.seenDice && data.dice_roll && !Array.isArray(data.dice_rolls)) {
    state.play.seenDice = true;
    appendDice(data.dice_roll);
  }
  if (!state.play.sawToken && typeof data.narration === "string" && data.narration.trim()) {
    state.play.sawToken = true;
    appendNarration(data.narration);
  }
  if (!state.play.seenCompanion && data.companion) {
    state.play.seenCompanion = true;
    appendCompanion(data.companion);
  }
  if (!state.play.seenCompanionAction && data.companion_action) {
    state.play.seenCompanionAction = true;
    appendCompanionAction(data.companion_action);
  }
  if (!state.play.seenHandoff && data.turn_handoff) {
    state.play.seenHandoff = true;
    appendTurnHandoff(data.turn_handoff);
  }
  if (!state.play.seenCompanionConsult && data.decision === "consult" && data.message) {
    state.play.seenCompanionConsult = true;
    handleCompanionConsult(data);
  }
  if (data.ruling_tier) appendRefereeRuling(data);
  if (data.action_cards) renderActionDock(data.action_cards);
  if (data.pending_reaction) state.play.pendingReaction = data.pending_reaction;
  const fullView = extractSessionPatch(data);
  if (fullView) {
    state.session = fullView;
    state.sessionEnded = String(fullView.status || "active") === "ended";
  }
}

function createTurnEventHandler() {
  return (event) => {
    try {
      const data = event.data;
      if (event.originalEvent === "message" && (!data || typeof data !== "object")) return;
      switch (event.event) {
        case "stage": {
          const stage = stageFromEvent(data);
          if (stage !== null && stage !== undefined) {
            const allDone =
              data && typeof data === "object" ? Boolean(data.done) || String(data.status || "") === "done" : false;
            updateStageStep(stage, { allDone });
          }
          break;
        }
        case "dice":
          state.play.seenDice = true;
          appendDice(data);
          break;
        case "verifier_notice":
          appendVerifier(data);
          break;
        case "referee_ruling":
          appendRefereeRuling(data);
          break;
        case "token": {
          const chunk = extractNarrationChunk(data);
          if (chunk) {
            state.play.sawToken = true;
            appendNarrationToken(chunk);
          }
          break;
        }
        case "companion":
          state.play.seenCompanion = true;
          appendCompanion(data);
          break;
        case "companion_action":
          state.play.seenCompanionAction = true;
          appendCompanionAction(data);
          break;
        case "turn_handoff":
          state.play.seenHandoff = true;
          appendTurnHandoff(data);
          break;
        case "companion_consult":
          state.play.seenCompanionConsult = true;
          handleCompanionConsult(data);
          break;
        case "actions":
          renderActionDock(extractActionCards(data));
          break;
        case "state_patch":
          applyStatePatch(data);
          break;
        case "reaction_required":
          renderReactionBanner(data && typeof data === "object" ? data : {});
          break;
        case "error":
          handleStreamErrorEvent(data);
          break;
        case "done": {
          state.play.doneHandled = true;
          processDonePayload(data);
          state.play.finishPromise = state.play.companionTurnActive
            ? finishCompanionTurn(data)
            : finishTurn(data);
          break;
        }
        default:
          break;
      }
    } catch (error) {
      toast(`处理流事件失败：${errorMessage(error)}`, "amber", "事件解析");
    }
  };
}

async function finishTurn(doneData = null) {
  if (state.play.finishing) return;
  state.play.finishing = true;
  try {
    finalizeNarration();
    updateStageStep(4, { allDone: true });
    if (doneData) processDonePayload(doneData);
    let view = state.session;
    if (doneData && doneData.session && typeof doneData.session === "object") {
      view = doneData.session;
      state.session = view;
    }
    try {
      const fresh = await api.getSession(state.sessionId);
      if (fresh && typeof fresh === "object") view = fresh;
    } catch (error) {
      if (error instanceof ApiError && error.status === 404) {
        toast("该会话已不存在，请回到大厅选择存档。", "crimson");
      }
    }
    if (view) {
      state.session = view;
      state.sessionEnded = String(view.status || "active") === "ended";
      if (view.pending_reaction) state.play.pendingReaction = view.pending_reaction;
      renderSessionPanels(view);
    }
    state.play.streaming = false;
    if (state.sessionEnded) {
      state.play.pendingReaction = null;
      removeReactionBanner();
      await ensureDebrief();
      setInspectorTab("debrief");
      applyMobilePane("clues");
    } else if (state.play.pendingReaction || state.session?.status === "waiting_reaction") {
      renderReactionBanner(state.play.pendingReaction || state.session?.pending_reaction || {});
    } else {
      clearPendingReaction();
      const input = byId("player-input");
      if (input) {
        input.value = "";
        autoGrowTextarea(input);
      }
    }
    await refreshSessions();
    queueDraftSave();
  } finally {
    state.play.finishing = false;
    state.play.streaming = false;
    updateControls();
    await maybeAutoCompanionTurn();
  }
}

async function maybeAutoCompanionTurn() {
  if (!state.sessionId || state.sessionEnded) return false;
  if (state.play.streaming || state.play.companionTurnActive || state.play.finishing) return false;
  if (state.play.pendingReaction || state.session?.status === "waiting_reaction") return false;
  if (!companionEnabled()) return false;
  const phase = companionTurnPhase();
  const combatSwitch = Boolean(state.session?.in_combat) && companionIsActing();
  if (companionIsActing() && (phase === "companion_turn" || phase === "combat_turn" || combatSwitch)) {
    await runCompanionTurn({ forceAct: false });
    return true;
  }
  return false;
}

async function finishCompanionTurn(doneData = null) {
  if (state.play.finishing) return;
  state.play.finishing = true;
  let continueSpotlight = false;
  try {
    const liveView = state.session;
    const decision = String(
      doneData?.decision ||
        (String(liveView?.turn_phase || "") === "companion_consulting" ? "consult" : "act")
    );
    const consult =
      decision === "consult" ||
      (decision !== "yield" && String(liveView?.turn_phase || "") === "companion_consulting");
    const hasMore = Boolean(doneData && doneData.has_more_spotlight) && !consult;
    state.play.companionHasMore = hasMore;
    if (doneData && typeof doneData === "object") {
      if (doneData.companion_spotlight_actions !== undefined) {
        state.play.companionSpotlightActions =
          Number(doneData.companion_spotlight_actions) || 0;
      }
      if (doneData.max_spotlight_steps !== undefined) {
        state.play.companionMaxSteps = Number(doneData.max_spotlight_steps) || 3;
      }
    }
    finalizeNarration();
    if (consult) {
      const slot = stageSlotEl();
      if (slot) slot.innerHTML = "";
    } else {
      updateStageStep(4, { allDone: true });
    }
    if (doneData) processDonePayload(doneData);
    let view = state.session;
    if (doneData && doneData.session && typeof doneData.session === "object") {
      view = doneData.session;
      state.session = view;
    }
    try {
      const fresh = await api.getSession(state.sessionId);
      if (fresh && typeof fresh === "object") view = fresh;
    } catch {
      /* keep current view */
    }
    if (view) {
      state.session = view;
      state.sessionEnded = String(view.status || "active") === "ended";
      renderSessionPanels(view);
    }
    state.play.streaming = false;
    const currentlyConsulting =
      consult || String(state.session?.turn_phase || "") === "companion_consulting";
    continueSpotlight = Boolean(
      hasMore &&
        !consult &&
        !state.sessionEnded &&
        !state.play.pendingReaction &&
        state.session?.status !== "waiting_reaction"
    );
    if (state.sessionEnded) {
      state.play.pendingReaction = null;
      removeReactionBanner();
      await ensureDebrief();
      setInspectorTab("debrief");
      applyMobilePane("clues");
    } else if (state.play.pendingReaction || state.session?.status === "waiting_reaction") {
      renderReactionBanner(state.play.pendingReaction || state.session?.pending_reaction || {});
    } else if (currentlyConsulting) {
      state.play.squadCollapsed = false;
      renderSquadPanel(state.session);
      const squadInput = byId("squad-chat-input");
      if (squadInput && !squadInput.disabled) squadInput.focus();
    } else if (!continueSpotlight) {
      clearPendingReaction();
      const input = byId("player-input");
      if (input && !input.disabled) input.focus();
    }
    await refreshSessions();
    queueDraftSave();
  } finally {
    state.play.finishing = false;
    state.play.streaming = false;
    state.play.companionTurnActive = false;
    state.play.finishPromise = null;
    updateControls();
    if (continueSpotlight) {
      scheduleNextCompanionSpotlight();
    } else if (!state.play.companionHasMore) {
      clearCompanionSpotlightTimer();
    }
  }
}

async function runCompanionTurn({ forceAct = false, handoffFromPlayer = false } = {}) {
  if (!state.sessionId || state.play.streaming || state.sessionEnded) return;
  if (state.play.pendingReaction || state.session?.status === "waiting_reaction") return;
  if (!companionEnabled()) return;
  clearCompanionSpotlightTimer();
  state.play.companionHasMore = false;
  removeReactionBanner();
  state.play.seenDice = false;
  state.play.seenCompanion = false;
  state.play.seenCompanionAction = false;
  state.play.seenHandoff = false;
  state.play.seenCompanionConsult = false;
  state.play.sawToken = false;
  state.play.doneHandled = false;
  state.play.finishPromise = null;
  state.play.narrationEl = null;
  state.play.narrationTextEl = null;
  state.play.companionTurnActive = true;
  state.play.streaming = true;
  state.play.sending = true;
  beginStageStepper();
  updateControls();
  const controller = new AbortController();
  state.play.abortController = controller;
  const payload = {
    force_act: Boolean(forceAct),
    handoff_from_player: Boolean(handoffFromPlayer),
    stream: true,
    client_request_id: uuid(),
    llm_override: buildAskKpOverride(),
  };
  try {
    await api.streamCompanionTurn(state.sessionId, payload, {
      onEvent: createTurnEventHandler(),
      signal: controller.signal,
    });
    if (state.play.finishPromise) await state.play.finishPromise;
    else if (!state.play.doneHandled) {
      appendNotice("事件流已结束，正在同步队友行动…");
      await finishCompanionTurn();
    }
  } catch (error) {
    if (error && error.name === "AbortError") {
      toast("已中断队友行动。", "amber", "回合中止");
      await finishCompanionTurn();
      return;
    }
    if (error instanceof ApiError && error.status === 409) {
      const code = error.code || error.payload?.code;
      if (code === "turn_in_progress") {
        toast("当前回合仍在处理中，请稍候。", "amber", "回合锁");
        await finishCompanionTurn();
        return;
      }
    }
    appendNotice(`队友行动中断：${errorMessage(error)}`, { error: true });
    toastError(error, "队友行动失败");
    await finishCompanionTurn();
  } finally {
    state.play.abortController = null;
    state.play.streaming = false;
    state.play.sending = false;
    state.play.companionTurnActive = false;
    state.play.finishPromise = null;
    updateControls();
  }
}

async function sendSquadChat() {
  if (!state.sessionId || state.play.squadSending) return;
  if (!companionEnabled()) return;
  if (!sessionSameRoom()) {
    toast("你们不在同一房间，无法直接交谈。", "amber", "小队沟通");
    return;
  }
  if (state.play.streaming) {
    toast("当前回合还在结算，稍后再发。", "amber", "小队沟通");
    return;
  }
  const inputEl = byId("squad-chat-input");
  const message = String(inputEl?.value || "").trim();
  if (!message) return;
  state.play.squadSending = true;
  updateControls();
  try {
    const data = await api.sendSquadChat(state.sessionId, message, {
      llm_override: buildAskKpOverride(),
    });
    if (inputEl) {
      inputEl.value = "";
      autoGrowTextarea(inputEl);
    }
    state.session = {
      ...(state.session || {}),
      squad_chat: C.asArray(data?.squad_chat),
      same_room: data?.same_room ?? true,
      active_turn_actor: data?.active_turn_actor || state.session?.active_turn_actor || "player",
      turn_phase: data?.turn_phase || state.session?.turn_phase || "awaiting_player",
    };
    renderSessionPanels(state.session);
    const list = C.asArray(data?.squad_chat);
    const last = list.length ? list[list.length - 1] : null;
    if (last && last.sender === "companion" && last.text) {
      toast(String(last.text), "teal", companionName());
    }
  } catch (error) {
    if (error instanceof ApiError && error.status === 409) {
      const code = error.code || error.payload?.code;
      if (code === "different_rooms") {
        toast(error.message || "你们不在同一房间，无法直接交谈。", "amber", "小队沟通");
        try {
          const fresh = await api.getSession(state.sessionId);
          if (fresh && typeof fresh === "object") {
            state.session = fresh;
            renderSessionPanels(fresh);
          }
        } catch {
          /* keep view */
        }
        return;
      }
      if (code === "session_ended") {
        toast("本局已经结团。", "amber", "小队沟通");
        return;
      }
    }
    toastError(error, "小队沟通失败");
  } finally {
    state.play.squadSending = false;
    if (state.session) renderSquadPanel(state.session);
    updateControls();
  }
}

async function sendTurn(rawText, { actor = state.play.acting } = {}) {
  const text = String(rawText ?? "").trim();
  if (!text) return;
  clearCompanionSpotlightTimer();
  state.play.companionHasMore = false;
  if (!state.sessionId) {
    toast("还没有进行中的会话。先在开团大厅选一个模组吧。", "amber");
    return;
  }
  if (state.play.streaming) {
    toast("上一回合仍在演绎，请稍候。", "amber");
    return;
  }
  if (state.sessionEnded) {
    toast("本局已经结团，可从时间轴分叉重开。", "amber");
    return;
  }
  if (state.play.pendingReaction || state.session?.status === "waiting_reaction") {
    toast("请先做出幸运 / 孤注一掷抉择。", "amber");
    const banner = $(".reaction-banner");
    if (banner) banner.scrollIntoView({ behavior: "smooth", block: "center" });
    return;
  }
  const acting = actor === "companion" && companionAvailable() ? "companion" : "player";
  state.play.acting = acting;
  appendHtml(
    C.renderPlayerDeclaration({
      text,
      actor: acting,
      companionName: companionName(),
    })
  );
  state.play.seenDice = false;
  state.play.seenCompanion = false;
  state.play.seenCompanionAction = false;
  state.play.seenHandoff = false;
  state.play.seenCompanionConsult = false;
  state.play.sawToken = false;
  state.play.doneHandled = false;
  state.play.finishPromise = null;
  state.play.narrationEl = null;
  state.play.narrationTextEl = null;
  removeReactionBanner();
  beginStageStepper();
  state.play.streaming = true;
  state.play.sending = true;
  updateControls();
  const controller = new AbortController();
  state.play.abortController = controller;
  const payload = {
    client_request_id: uuid(),
    player_input: text,
    mode: acting === "companion" ? "delegate_companion" : "normal",
    preferred_actor_id: acting,
  };
  try {
    await api.streamTurn(state.sessionId, payload, {
      onEvent: createTurnEventHandler(),
      signal: controller.signal,
    });
    if (state.play.finishPromise) {
      await state.play.finishPromise;
      state.play.finishPromise = null;
    } else if (!state.play.doneHandled) {
      appendNotice("事件流已结束，正在同步裁判结果…");
      await finishTurn();
    }
  } catch (error) {
    if (error && error.name === "AbortError") {
      toast("已中断实时演绎。", "amber", "回合中止");
      await finishTurn();
      return;
    }
    if (error instanceof ApiError && error.status === 409) {
      const code = error.code || error.payload?.code;
      if (code === "waiting_reaction") {
        appendNotice("检定失败，幸运 / 孤注一掷抉择已挂起。");
        renderReactionBanner(error.pendingReaction || error.payload?.pending || {});
        state.play.streaming = false;
        updateControls();
        return;
      }
      if (code === "turn_in_progress") {
        toast("本回合仍在服务器处理中，请稍候再试。", "amber", "回合锁");
        await finishTurn();
        return;
      }
    }
    appendNotice(`回合中断：${errorMessage(error)}`, { error: true });
    toastError(error, "回合中断");
    await finishTurn();
  } finally {
    state.play.abortController = null;
    state.play.streaming = false;
    state.play.sending = false;
    if (!state.play.pendingReaction) updateControls();
  }
}

const REACTION_LABELS = {
  spend_luck: "花费幸运值强行成功",
  push_roll: "孤注一掷，高风险重掷",
  accept: "接受失败，让代价推进故事",
};

async function submitReaction(choice) {
  if (!state.sessionId || state.play.reactionSubmitting) return;
  if (!["accept", "spend_luck", "push_roll"].includes(choice)) return;
  const pending = state.play.pendingReaction || state.session?.pending_reaction || {};
  state.play.reactionSubmitting = true;
  $$(".reaction-buttons button").forEach((button) => {
    button.disabled = true;
  });
  appendNotice(`你的抉择：${REACTION_LABELS[choice]}`);
  removeReactionBanner();
  state.play.pendingReaction = null;
  state.play.seenDice = false;
  state.play.seenCompanion = false;
  state.play.seenCompanionAction = false;
  state.play.seenHandoff = false;
  state.play.seenCompanionConsult = false;
  state.play.sawToken = false;
  state.play.doneHandled = false;
  state.play.finishPromise = null;
  state.play.narrationEl = null;
  state.play.narrationTextEl = null;
  beginStageStepper();
  if (choice === "push_roll") updateStageStep(2, { allDone: false });
  state.play.streaming = true;
  updateControls();
  const controller = new AbortController();
  state.play.abortController = controller;
  try {
    await api.resolveReaction(
      state.sessionId,
      { choice, client_request_id: uuid() },
      { onEvent: createTurnEventHandler(), signal: controller.signal }
    );
    if (state.play.finishPromise) {
      await state.play.finishPromise;
      state.play.finishPromise = null;
    } else if (!state.play.doneHandled) await finishTurn();
  } catch (error) {
    if (error && error.name === "AbortError") {
      toast("已中断复盘结算。", "amber");
      await finishTurn();
      return;
    }
    if (error instanceof ApiError && error.status === 409) {
      const code = error.code || error.payload?.code;
      if (code === "waiting_reaction") {
        renderReactionBanner(error.pendingReaction || error.payload?.pending || pending);
        state.play.streaming = false;
        return;
      }
    }
    appendNotice(`抉择结算失败：${errorMessage(error)}`, { error: true });
    toastError(error, "结算失败");
    await finishTurn();
  } finally {
    state.play.reactionSubmitting = false;
    state.play.abortController = null;
    state.play.streaming = false;
    updateControls();
  }
}

/* ------------------------------------------------------------------ */
/* Debrief, ending & fork                                              */
/* ------------------------------------------------------------------ */

function renderDebriefPanel(error = null) {
  if (!state.sessionEnded) return;
  const panel = byId("debrief-panel");
  const locked = byId("debrief-locked");
  if (locked) locked.classList.add("hidden");
  if (!panel) return;
  panel.classList.remove("hidden");
  if (state.debrief) {
    panel.innerHTML = C.renderDebrief(state.debrief, {
      endingId: state.session?.ending_id || state.debrief.ending_id,
      companionName: state.session?.companion?.name || companionName(),
    });
    return;
  }
  if (error) {
    panel.innerHTML = `<div class="debrief-section"><h3>终幕档案暂时无法解密</h3>
      <div class="debrief-empty">${escape(errorMessage(error))}</div>
      <div class="debrief-actions" style="margin-top:8px"><button type="button" class="btn btn-ghost btn-sm btn-wide" data-debrief-action="retry">重试解密</button></div>
    </div>`;
    return;
  }
  panel.innerHTML = `<div class="debrief-section"><h3>正在解密终幕档案…</h3>
    <div class="debrief-empty">幕后真相、队友 HO 与逐回合独白即将展开。</div></div>`;
}

async function ensureDebrief({ force = false } = {}) {
  if (!state.sessionId) return null;
  if (!state.sessionEnded && String(state.session?.status || "") !== "ended") return null;
  if (state.debrief && !force) {
    renderDebriefPanel();
    return state.debrief;
  }
  if (state.debriefLoading) return state.debrief;
  state.debriefLoading = true;
  try {
    const data = await api.getDebrief(state.sessionId);
    state.debrief = data && typeof data === "object" ? data : null;
    state.refreshDebriefFailed = false;
    renderDebriefPanel();
    renderSessionPanels(state.session);
    return state.debrief;
  } catch (error) {
    state.refreshDebriefFailed = true;
    renderDebriefPanel(error);
    if (error instanceof ApiError && error.status === 403) {
      toast("幕后真相仍处于防剧透锁定中。请先结团。", "amber", "防剧透锁定");
    } else {
      toastError(error, "终幕档案读取失败");
    }
    return null;
  } finally {
    state.debriefLoading = false;
  }
}

function openEndModal() {
  if (!state.sessionId) {
    toast("当前没有进行中的会话。", "amber");
    return;
  }
  if (state.sessionEnded) {
    toast("本局已经结团，可直接查看右侧复盘。", "amber");
    return;
  }
  openModal("modal-end");
}

async function confirmEndSession() {
  if (!state.sessionId || state.sessionEnded) return;
  const button = byId("btn-confirm-end");
  if (button) button.disabled = true;
  setGlobalLoading(true, "正在结团并封装真相…");
  try {
    const data = await api.endSession(state.sessionId, {});
    const view = data?.session || null;
    state.sessionEnded = true;
    state.play.pendingReaction = null;
    removeReactionBanner();
    if (view) state.session = view;
    else {
      try {
        state.session = await api.getSession(state.sessionId);
      } catch {
        /* keep prior view */
      }
    }
    state.debrief = data?.debrief || null;
    renderSessionPanels(state.session);
    closeModalById("modal-end");
    if (!state.debrief) await ensureDebrief();
    else renderDebriefPanel();
    setInspectorTab("debrief");
    applyMobilePane("clues");
    await refreshSessions();
    await refreshVault();
    queueDraftSave();
    toast("本局已结团。真相、HO 与独白现已解封。", "gold", "终幕");
  } catch (error) {
    toastError(error, "结团失败");
  } finally {
    setGlobalLoading(false);
    if (button) button.disabled = false;
  }
}

async function forkFromTurn(turnSeq) {
  if (!state.sessionId) return;
  const seq = Number(turnSeq);
  if (!Number.isFinite(seq) || seq < 0) return;
  const confirmed = window.confirm(`从第 ${seq} 回合分叉重玩？会创建一个全新的平行存档，原存档保持不变。`);
  if (!confirmed) return;
  setGlobalLoading(true, "正在从历史回合分叉…");
  try {
    const data = await api.forkSession(state.sessionId, seq);
    const view = data?.session && typeof data.session === "object" ? data.session : data;
    const newId = data?.session_id || data?.id || view?.session_id || view?.id;
    if (!newId) throw new Error("服务器未返回分叉会话 ID。");
    state.sessionId = newId;
    state.sessionEnded = false;
    state.debrief = null;
    resetPlayState();
    const opening = data?.opening_narration || view?.opening_narration || "";
    let fresh = view && view.session_id ? view : null;
    if (!fresh || !fresh.player) {
      try {
        fresh = await api.getSession(newId);
      } catch {
        /* keep view */
      }
    }
    state.session = fresh || view;
    state.sessionVaultId = state.session?.player_vault_id || state.sessionVaultId;
    if (Array.isArray(state.session?.history) && state.session.history.length) {
      renderRestoredChronicle(state.session, { heading: `分叉 · 自第 ${seq} 回合重新开始` });
    } else {
      clearChronicle();
      appendDivider(`分叉 · 自第 ${seq} 回合重新开始`);
      const openingMessages =
        data?.opening_messages || view?.opening_messages || state.session?.opening_messages || [];
      if (!appendOpeningMessages(openingMessages, { companionName: state.session?.companion?.name || "" })) {
        if (opening) appendNarration(opening);
        else appendNotice("时间线在此处分岔。命运重新流动，此前的真相只属于另一条世界线。");
      }
    }
    if (data?.action_cards) state.play.actions = C.asArray(data.action_cards);
    if (state.session) renderSessionPanels(state.session);
    switchView("play");
    await refreshSessions();
    queueDraftSave();
    toast(`已从第 ${seq} 回合分叉出全新存档。`, "teal", "悔棋成功");
  } catch (error) {
    toastError(error, "分叉失败");
  } finally {
    setGlobalLoading(false);
  }
}

/* ------------------------------------------------------------------ */
/* Inspector tabs, history search, mobile panes                        */
/* ------------------------------------------------------------------ */

function setInspectorTab(tab) {
  const wanted = ["clues", "timeline", "debrief"].includes(tab) ? tab : "clues";
  state.inspectorTab = wanted;
  $$(".inspector-tab").forEach((button) => {
    const active = button.dataset.inspectorTab === wanted;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-selected", active ? "true" : "false");
  });
  $$(".inspector-pane").forEach((pane) => {
    const id = pane.id.replace("inspector-", "");
    pane.classList.toggle("hidden", id !== wanted);
  });
  if (wanted === "debrief" && state.sessionEnded) ensureDebrief();
}

function applyMobilePane(pane) {
  const wanted = ["character", "story", "clues"].includes(pane) ? pane : "story";
  state.mobilePane = wanted;
  $$(".pane").forEach((el) => {
    el.classList.toggle("mobile-active", el.dataset.pane === wanted);
  });
  $$(".mobile-tab").forEach((button) => {
    button.classList.toggle("is-active", button.dataset.mobilePane === wanted);
  });
  if (wanted === "story") scrollChronicle(false);
}

function highlightTurn(seq) {
  const number = Number(seq);
  if (!Number.isFinite(number)) return;
  setInspectorTab("timeline");
  applyMobilePane("clues");
  const target = byId(`timeline-turn-${number}`);
  if (!target) {
    toast(`时间轴中没有第 ${number} 回合的记录。`, "amber");
    return;
  }
  $$(".timeline-item.is-highlighted").forEach((el) => el.classList.remove("is-highlighted"));
  target.classList.add("is-highlighted");
  target.scrollIntoView({ behavior: "smooth", block: "center" });
  window.setTimeout(() => target.classList.remove("is-highlighted"), 2400);
}

async function runHistorySearch(event) {
  if (event) event.preventDefault();
  if (!state.sessionId) {
    toast("还没有进行中的会话。", "amber");
    return;
  }
  const input = byId("history-search-input");
  const query = String(input?.value || "").trim();
  const container = byId("history-search-results");
  if (!query) {
    if (container) container.innerHTML = `<div class="history-no-results">输入一个关键词，检索已尘封的公开回合。</div>`;
    return;
  }
  const button = byId("btn-search-history");
  if (button) button.disabled = true;
  try {
    const data = await api.searchHistory(state.sessionId, query);
    state.historyQuery = query;
    if (container) container.innerHTML = C.renderHistoryResults(query, data);
  } catch (error) {
    if (container) container.innerHTML = `<div class="history-no-results">${escape(errorMessage(error))}</div>`;
    toastError(error, "冷历史检索失败");
  } finally {
    if (button) button.disabled = false;
  }
}

/* ------------------------------------------------------------------ */
/* Rulebook quick search                                               */
/* ------------------------------------------------------------------ */

function buildRulebookEntries() {
  const ruleset = activeRuleset();
  const catalogs = [state.catalogs[ruleset], state.catalogs[ruleset === "coc7e" ? "dnd5e" : "coc7e"]].filter(Boolean);
  const entries = [];
  for (const catalog of catalogs) {
    for (const skill of C.asArray(catalog.skills)) {
      if (!skill || typeof skill !== "object") continue;
      const name = skill.name_zh || skill.name;
      if (!name) continue;
      entries.push({
        name: String(name),
        kind: "技能",
        desc: skill.ability ? `主属性 ${skill.ability}` : skill.base !== undefined ? `基础值 ${skill.base}` : "",
        insert: `${name}检定：`,
      });
    }
    for (const spell of C.asArray(catalog.spells)) {
      if (!spell || typeof spell !== "object") continue;
      const name = spell.name_zh || spell.zh_name || spell.name;
      if (!name) continue;
      const level = Number(spell.level ?? 0);
      entries.push({
        name: String(name),
        kind: level === 0 ? "戏法" : `法术 ${level}环`,
        desc: spell.description || spell.desc || "",
        insert: `施放${name}`,
      });
    }
    const weaponGroups = C.asArray(catalog.weapons).length
      ? C.asArray(catalog.weapons)
      : C.asArray(catalog.equipment).filter(
          (item) =>
            item &&
            (item.category_index === "weapon" ||
              item.item_type === "weapon" ||
              Boolean(item.weapon_category) ||
              Boolean(item.damage_dice))
        );
    for (const weapon of weaponGroups) {
      if (!weapon || typeof weapon !== "object") continue;
      const name = weapon.name_zh || weapon.zh_name || weapon.name;
      if (!name) continue;
      const damage = weapon.damage_dice || (weapon.damage && typeof weapon.damage === "object" ? weapon.damage.damage_dice : "");
      entries.push({
        name: String(name),
        kind: "武器",
        desc: damage ? `伤害 ${damage} ${weapon.damage_type || ""}` : "",
        insert: `使用${name}`,
      });
    }
  }
  const seen = new Set();
  return entries.filter((entry) => {
    const key = `${entry.kind}:${entry.name}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

function quickRuleInsertText(result) {
  const title = String(result.zh_title || result.title || result.name || "").trim();
  const cat = C.ruleCategoryKey(result.category);
  if (cat === "spell") return `施放${title}`;
  if (cat === "skill") return `${title}检定：`;
  if (cat === "equipment" || cat === "magic_item") return `使用${title}`;
  return title ? `参考规则【${title}】：` : "";
}

function renderRulebookLocalStarter(container) {
  const entries = buildRulebookEntries().slice(0, 14);
  if (!entries.length) {
    container.innerHTML = '<div class="rulebook-empty">输入关键词可全文检索 2,693+ 条内置规则、CoC 神话生物/法术及导入 PDF。</div>';
    return;
  }
  container.innerHTML =
    '<div class="rulebook-empty" style="padding:4px 6px 8px;text-align:left">输入关键词实时检索全库（D&amp;D SRD + CoC 7e 神话 + 导入 PDF），或直接点选常用条目：</div>' +
    entries
      .map(
        (entry) => `<button type="button" class="rulebook-entry" data-rulebook-insert="${escape(entry.insert)}">
          <span class="rulebook-entry-name">${escape(entry.name)}<span class="rulebook-entry-kind">${escape(entry.kind)}</span></span>
          ${entry.desc ? `<span class="rulebook-entry-desc">${escape(String(entry.desc).slice(0, 140))}</span>` : ""}
        </button>`
      )
      .join("");
}

function scheduleQuickRulebookSearch(query = "", delay = 200) {
  if (state.rulebook.searchTimer) {
    window.clearTimeout(state.rulebook.searchTimer);
    state.rulebook.searchTimer = null;
  }
  const q = String(query || "").trim();
  if (!q) {
    renderRulebookResults("");
    return;
  }
  state.rulebook.searchTimer = window.setTimeout(() => {
    state.rulebook.searchTimer = null;
    renderRulebookResults(q);
  }, Math.max(0, delay));
}

async function renderRulebookResults(query = "") {
  const container = byId("rulebook-results");
  if (!container) return;
  const q = String(query || "").trim();
  const seq = (state.rulebook.searchSeq || 0) + 1;
  state.rulebook.searchSeq = seq;
  if (!q) {
    renderRulebookLocalStarter(container);
    return;
  }
  container.innerHTML = '<div class="rulebook-empty">正在检索全量规则库与导入 PDF…</div>';
  try {
    const data = await api.searchRules("", q, { category: "all", limit: 18 });
    if (seq !== state.rulebook.searchSeq) return;
    const results = C.asArray(data && typeof data === "object" ? data.results ?? data : data);
    if (!results.length) {
      container.innerHTML = '<div class="rulebook-empty">全库未找到匹配条目。试试「火球术」「哥布林」「深潜者」「重伤」或导入书关键词。</div>';
      return;
    }
    container.innerHTML = results
      .map((item) => {
        const title = String(item.zh_title || item.title || item.name || "未命名条目");
        const orig = item.zh_title && item.title && item.zh_title !== item.title ? ` (${item.title})` : "";
        const cat = C.ruleCategoryLabel(C.ruleCategoryKey(item.category));
        const rsLabel = C.rulesetLabel(normalizeRuleset(item.ruleset));
        const d = item.details && typeof item.details === "object" ? item.details : {};
        const desc =
          item.summary ||
          d.description ||
          d.effect ||
          d.desc ||
          d.content ||
          (d.san_loss ? `SAN 损失 ${d.san_loss} · HP ${d.hp ?? "?"} · 护甲 ${d.armor ?? 0}` : "") ||
          "";
        const sourceBits = [item.source_book, item.page_num ? `p.${item.page_num}` : ""].filter(Boolean).join(" · ");
        return `<button type="button" class="rulebook-entry" data-rulebook-insert="${escape(quickRuleInsertText(item))}">
          <span class="rulebook-entry-name">${escape(title + orig)}<span class="rulebook-entry-kind">${escape(rsLabel)} · ${escape(cat)}</span></span>
          ${desc ? `<span class="rulebook-entry-desc">${escape(String(desc).slice(0, 160))}</span>` : ""}
          ${sourceBits ? `<span class="rulebook-entry-source">${escape(sourceBits)}</span>` : ""}
        </button>`;
      })
      .join("");
  } catch {
    if (seq !== state.rulebook.searchSeq) return;
    const lower = q.toLowerCase();
    const fallback = buildRulebookEntries()
      .filter((entry) => entry.name.toLowerCase().includes(lower) || String(entry.desc || "").toLowerCase().includes(lower))
      .slice(0, 18);
    if (!fallback.length) {
      container.innerHTML = '<div class="rulebook-empty">检索暂不可用，且本地未命中。</div>';
      return;
    }
    container.innerHTML = fallback
      .map(
        (entry) => `<button type="button" class="rulebook-entry" data-rulebook-insert="${escape(entry.insert)}">
          <span class="rulebook-entry-name">${escape(entry.name)}<span class="rulebook-entry-kind">${escape(entry.kind)}</span></span>
          ${entry.desc ? `<span class="rulebook-entry-desc">${escape(String(entry.desc).slice(0, 140))}</span>` : ""}
        </button>`
      )
      .join("");
  }
}

function openRulebook() {
  state.rulebook.open = true;
  const popover = byId("rulebook-popover");
  if (popover) popover.classList.remove("hidden");
  const search = byId("rulebook-search");
  if (search) {
    search.value = "";
    search.focus();
  }
  renderRulebookResults("");
}

function closeRulebook() {
  state.rulebook.open = false;
  const popover = byId("rulebook-popover");
  if (popover) popover.classList.add("hidden");
}

/* ------------------------------------------------------------------ */
/* Full rulebook library                                               */
/* ------------------------------------------------------------------ */

function rulebookSearchRuleset() {
  const select = byId("rulebook-library-ruleset");
  const scope = String(select ? select.value || "all" : "all").toLowerCase();
  if (scope === "dnd5e" || scope === "coc7e") return scope;
  if (scope === "active") {
    if (state.view === "play" && state.session?.ruleset) return normalizeRuleset(state.session.ruleset);
    if (state.builder && state.builder.ruleset) return normalizeRuleset(state.builder.ruleset);
  }
  // Default: search every built-in rulebook plus every imported custom book.
  return "";
}

function renderRulebookLibraryShelf() {
  const shelf = byId("rulebook-library-shelf");
  const meta = byId("rulebook-library-shelf-meta");
  const rb = state.rulebooks;
  if (shelf) shelf.innerHTML = C.renderRulebookShelf(rb.list);
  if (meta) {
    const total = rb.coverage && Number(rb.coverage.total_entries);
    meta.textContent = rb.list.length
      ? `${rb.list.length} 本规则书${Number.isFinite(total) && total > 0 ? ` · ${total} 条可检索条目` : ""}`
      : "暂无规则书";
  }
}

async function loadRulebookLibrary({ force = false } = {}) {
  const rb = state.rulebooks;
  if (rb.loading) return;
  if (rb.loaded && !force) {
    renderRulebookLibraryShelf();
    return;
  }
  rb.loading = true;
  const shelf = byId("rulebook-library-shelf");
  const meta = byId("rulebook-library-shelf-meta");
  if (shelf) shelf.innerHTML = '<div class="rulebook-shelf-loading"><span class="spinner" aria-hidden="true"></span> 正在从档案室调取规则书…</div>';
  if (meta) meta.textContent = "正在载入…";
  try {
    const data = await api.listRulebooks();
    const raw = data && typeof data === "object" ? data : {};
    if (Array.isArray(raw.rulebooks)) rb.list = raw.rulebooks;
    else if (Array.isArray(raw.items)) rb.list = raw.items;
    else if (Array.isArray(raw)) rb.list = raw;
    else rb.list = [];
    rb.coverage = raw.coverage && typeof raw.coverage === "object" ? raw.coverage : null;
    rb.loaded = true;
    renderRulebookLibraryShelf();
  } catch (error) {
    rb.loaded = false;
    if (shelf) shelf.innerHTML = `<div class="rulebook-shelf-empty">规则书架载入失败：${escape(errorMessage(error))}</div>`;
    if (meta) meta.textContent = "载入失败";
    toastError(error, "规则书库");
  } finally {
    rb.loading = false;
  }
}

function renderRulebookLibraryIdle() {
  const container = byId("rulebook-library-results");
  const count = byId("rulebook-library-count");
  if (count) count.textContent = "";
  if (!container) return;
  const ruleset = rulebookSearchRuleset();
  const suggestions = ruleset === "dnd5e"
    ? ["火球术", "Fireball", "哥布林", "法师", "专注", "治疗药水"]
    : ruleset === "coc7e"
      ? ["图书馆使用", "重伤", "疯狂", "手枪", "克苏鲁", "信用评级"]
      : ["火球术", "Fireball", "哥布林", "重伤", "疯狂", "Library Use"];
  const rulesetText =
    ruleset === "dnd5e" ? "D&D 5e" : ruleset === "coc7e" ? "CoC 7e" : "全部规则集";
  container.innerHTML = `<div class="rulebook-library-idle">
    <p class="rulebook-idle-title">输入中文或 English 关键词，跨内置 SRD 与导入规则书全文检索。</p>
    <div class="rulebook-suggestion-chips">
      ${suggestions
        .map(
          (word) =>
            `<button type="button" class="rulebook-suggestion" data-rulebook-suggestion="${escape(word)}">${escape(word)}</button>`
        )
        .join("")}
    </div>
    <p class="rulebook-idle-note">当前规则集：${escape(rulesetText)}。切换分类可筛选法术、怪物、职业种族、装备、状态或导入规则书。</p>
  </div>`;
}

function renderRulebookLibraryResults(emptyText = "") {
  const container = byId("rulebook-library-results");
  const count = byId("rulebook-library-count");
  const results = state.rulebooks.results;
  if (count) count.textContent = results.length ? `${results.length} 条结果` : "";
  if (!container) return;
  container.innerHTML = C.renderRulebookResults(results, {
    expanded: state.rulebooks.expanded,
    emptyText:
      emptyText ||
      "没有找到匹配条目。试试「火球术」「Fireball」「哥布林」「重伤」，或切换上方分类。",
  });
}

function setRulebookTab(tab) {
  const allowed = new Set(["all", "spell", "monster", "class_race", "equipment", "condition", "rule", "custom"]);
  const next = allowed.has(String(tab)) ? String(tab) : "all";
  state.rulebooks.activeTab = next;
  state.rulebooks.expanded = new Set();
  $$("[data-rulebook-tab]").forEach((button) => {
    const active = button.dataset.rulebookTab === next;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-selected", active ? "true" : "false");
    button.tabIndex = active ? 0 : -1;
  });
  if (state.rulebooks.query) runRulebookLibrarySearch();
  else renderRulebookLibraryIdle();
}

function scheduleRulebookLibrarySearch(delay = 260) {
  const rb = state.rulebooks;
  const input = byId("rulebook-library-search");
  rb.query = String(input ? input.value : rb.query || "").trim();
  if (rb.searchTimer) window.clearTimeout(rb.searchTimer);
  rb.searchTimer = window.setTimeout(() => {
    rb.searchTimer = null;
    runRulebookLibrarySearch();
  }, Math.max(0, delay));
}

async function runRulebookLibrarySearch() {
  const rb = state.rulebooks;
  const input = byId("rulebook-library-search");
  rb.query = String(input ? input.value : rb.query || "").trim();
  if (rb.searchTimer) {
    window.clearTimeout(rb.searchTimer);
    rb.searchTimer = null;
  }
  const seq = rb.searchSeq + 1;
  rb.searchSeq = seq;
  if (!rb.query) {
    rb.results = [];
    renderRulebookLibraryIdle();
    return;
  }
  const container = byId("rulebook-library-results");
  if (container) {
    container.innerHTML = '<div class="rulebook-library-loading"><span class="spinner" aria-hidden="true"></span> 正在检索规则书…</div>';
  }
  try {
    const data = await api.searchRules(rulebookSearchRuleset(), rb.query, {
      category: rb.activeTab,
      limit: 30,
    });
    if (seq !== rb.searchSeq) return;
    rb.results = C.asArray(data && typeof data === "object" ? data.results ?? data : data);
    renderRulebookLibraryResults();
  } catch (error) {
    if (seq !== rb.searchSeq) return;
    rb.results = [];
    if (container) {
      container.innerHTML = `<div class="rulebook-library-empty">检索失败：${escape(errorMessage(error))}</div>`;
    }
    toastError(error, "规则搜索失败");
  }
}

function openRulebookLibrary() {
  closeRulebook();
  const rb = state.rulebooks;
  const search = byId("rulebook-library-search");
  if (search) search.value = rb.query || "";
  setRulebookTab(rb.activeTab);
  if (rb.loaded) renderRulebookLibraryShelf();
  else loadRulebookLibrary();
  openModal("modal-rulebook");
  window.setTimeout(() => {
    const field = byId("rulebook-library-search");
    if (field) field.focus();
  }, 60);
}

function closeRulebookLibrary() {
  closeModalById("modal-rulebook");
}

function toggleRulebookResult(key) {
  const wanted = String(key);
  const expanded = state.rulebooks.expanded;
  if (expanded.has(wanted)) expanded.delete(wanted);
  else expanded.add(wanted);
  const card = $$("[data-rule-result-card]").find((el) => el.dataset.ruleResultCard === wanted);
  if (!card) return;
  const button = card.querySelector("[data-rule-result-toggle]");
  const body = card.querySelector(".rule-result-body");
  const chevron = card.querySelector(".rule-result-chevron");
  const open = expanded.has(wanted);
  card.setAttribute("aria-expanded", open ? "true" : "false");
  if (button) button.setAttribute("aria-expanded", open ? "true" : "false");
  if (body) body.classList.toggle("hidden", !open);
  if (chevron) chevron.textContent = open ? "▾" : "▸";
}

function renderRulebookImportResult(data) {
  const el = byId("rulebook-import-result");
  if (!el) return;
  const info = data && typeof data === "object" ? data : {};
  const chapters = C.asArray(info.sample_chapters)
    .map((chapter) => {
      if (chapter && typeof chapter === "object") {
        return String(chapter.title || chapter.name || chapter.chapter || "");
      }
      return String(chapter || "");
    })
    .filter(Boolean);
  const pages = info.page_count ?? "?";
  const chunks = info.chunk_count ?? "?";
  el.classList.remove("hidden");
  el.innerHTML = `<div class="rulebook-import-result-head">
      <strong>${escape(info.title || "导入成功")}</strong>
      <span class="rulebook-count-chip">${escape(pages)} 页</span>
      <span class="rulebook-count-chip">${escape(chunks)} 个片段</span>
    </div>
    ${
      chapters.length
        ? `<div class="rulebook-sample-chapters">${chapters
            .slice(0, 8)
            .map((chapter) => `<span class="rulebook-chapter-chip">${escape(chapter)}</span>`)
            .join("")}</div>`
        : '<p class="muted">索引已建立，可立即在搜索框中检索新规则书。</p>'
    }`;
}

const RULEBOOK_IMPORT_EXTENSIONS = [".pdf", ".md", ".txt", ".markdown"];
const RULEBOOK_IMPORT_MAX_BYTES = 25 * 1024 * 1024;

function rulebookFileExtension(name) {
  const text = String(name || "");
  const dot = text.lastIndexOf(".");
  return dot === -1 ? "" : text.slice(dot).toLowerCase();
}

function clearRulebookFileSelection() {
  state.rulebooks.selectedFile = null;
  const fileInput = byId("rulebook-import-file");
  if (fileInput) fileInput.value = "";
  const filename = byId("rulebook-import-filename");
  if (filename) {
    filename.textContent = "尚未选择文件";
    filename.classList.remove("has-file");
  }
}

function acceptRulebookFile(file) {
  if (!file) return;
  const name = String(file.name || "未命名文件");
  const extension = rulebookFileExtension(name);
  if (!RULEBOOK_IMPORT_EXTENSIONS.includes(extension)) {
    clearRulebookFileSelection();
    toast("只支持 PDF、Markdown（.md / .markdown）与 TXT 规则书。", "amber", "规则书导入");
    return;
  }
  if (Number(file.size) > RULEBOOK_IMPORT_MAX_BYTES) {
    clearRulebookFileSelection();
    toast("文件超过 25 MB。请拆分规则书或先压缩体积后重试。", "amber", "规则书导入");
    return;
  }
  state.rulebooks.selectedFile = file;
  const filename = byId("rulebook-import-filename");
  if (filename) {
    const sizeMb = (Number(file.size) || 0) / (1024 * 1024);
    filename.textContent = `${name} · ${sizeMb.toFixed(sizeMb >= 1 ? 1 : 2)} MB`;
    filename.classList.add("has-file");
  }
  const status = byId("rulebook-import-status");
  if (status) {
    status.className = "import-status";
    status.textContent = "";
  }
  const result = byId("rulebook-import-result");
  if (result) {
    result.classList.add("hidden");
    result.innerHTML = "";
  }
}

async function doRulebookImport() {
  const rb = state.rulebooks;
  const button = byId("btn-rulebook-import");
  const status = byId("rulebook-import-status");
  if (!rb.selectedFile) {
    toast("请先选择 PDF、Markdown 或 TXT 规则书文件。", "amber", "规则书导入");
    if (status) {
      status.className = "import-status is-error";
      status.textContent = "请先选择规则书文件。";
    }
    return;
  }
  const ruleset = byId("rulebook-import-ruleset")?.value || "coc7e";
  const title = String(byId("rulebook-import-title")?.value || "").trim();
  if (button) button.disabled = true;
  if (status) {
    status.className = "import-status is-loading";
    status.textContent = "正在解析并建立索引…";
  }
  try {
    const data = await api.importRulebook({ file: rb.selectedFile, ruleset, title });
    const info = data && typeof data === "object" ? data : {};
    const importedTitle = info.title || title || rb.selectedFile.name || "规则书";
    const pages = info.page_count ?? 0;
    const chunks = info.chunk_count ?? 0;
    toast(`已导入《${importedTitle}》 · ${pages} 页 · ${chunks} 个片段`, "teal", "规则书库");
    if (status) {
      status.className = "import-status is-success";
      status.textContent = `导入成功：${importedTitle} · ${pages} 页 · ${chunks} 个片段`;
    }
    renderRulebookImportResult(info);
    clearRulebookFileSelection();
    const titleInput = byId("rulebook-import-title");
    if (titleInput) titleInput.value = "";
    await loadRulebookLibrary({ force: true });
    if (rb.query) runRulebookLibrarySearch();
    else renderRulebookLibraryIdle();
  } catch (error) {
    const message = errorMessage(error);
    const code = error && error.code ? `（${error.code}）` : "";
    if (status) {
      status.className = "import-status is-error";
      status.textContent = `导入失败：${message}${code}`;
    }
    toastError(error, "规则书导入失败");
  } finally {
    if (button) button.disabled = false;
  }
}

async function deleteRulebookById(rulebookId) {
  const id = String(rulebookId || "").trim();
  if (!id) return;
  const target = state.rulebooks.list.find(
    (item) => String(item.rulebook_id || item.id || "") === id
  );
  const label = target?.title || id;
  try {
    await api.deleteRulebook(id);
    toast(`已删除《${label}》`, "teal", "规则书库");
    state.rulebooks.expanded = new Set();
    state.rulebooks.results = [];
    await loadRulebookLibrary({ force: true });
    if (state.rulebooks.query) runRulebookLibrarySearch();
    else renderRulebookLibraryIdle();
  } catch (error) {
    if (error && error.status === 403) {
      toast("内置规则书不可删除。", "amber", "规则书库");
    } else if (error && error.status === 404) {
      toast("这本规则书已不存在，正在刷新书架。", "amber", "规则书库");
      await loadRulebookLibrary({ force: true });
    } else {
      toastError(error, "删除规则书失败");
    }
  }
}

/* ------------------------------------------------------------------ */
/* Left sheet inspector (skills & spells)                              */
/* ------------------------------------------------------------------ */

function sheetInspectorEl() {
  return byId("sheet-inspector");
}

function closeSheetInspector() {
  const el = sheetInspectorEl();
  if (!el) return;
  el.classList.add("hidden");
  el.innerHTML = "";
}

function showSheetInspector(html) {
  const el = sheetInspectorEl();
  if (!el) return;
  el.innerHTML = html;
  el.classList.remove("hidden");
  if (typeof el.scrollIntoView === "function") {
    try {
      el.scrollIntoView({ block: "nearest", behavior: "smooth" });
    } catch {
      /* ignore */
    }
  }
}

function dndSheetSkillModifier(player, key, info) {
  const skills = player && typeof player.skills === "object" ? player.skills : {};
  const wanted = new Set(
    [key, info?.name, info?.zh]
      .filter(Boolean)
      .map((value) => String(value).toLowerCase())
  );
  for (const [name, raw] of Object.entries(skills)) {
    const label = raw && typeof raw === "object" ? raw.label || raw.name : "";
    if (!wanted.has(name.toLowerCase()) && !wanted.has(String(label).toLowerCase())) continue;
    const value = raw && typeof raw === "object" ? raw.value ?? raw.modifier ?? raw.total : raw;
    if (value === null || value === undefined || value === "") continue;
    const n = Number(value);
    if (Number.isFinite(n)) return n;
  }
  return info?.ability ? C.sheetAbilityModifier(player, info.ability) : null;
}

function skillInspectorHtml(key, ruleset) {
  const catalog = state.catalogs[ruleset] && typeof state.catalogs[ruleset] === "object" ? state.catalogs[ruleset] : {};
  const player = state.session?.player || {};
  const isDnd = ruleset === "dnd5e";
  const info = isDnd ? C.dndSkillInfo(key, catalog.skills) : null;
  const label = (info && info.zh) || key;
  const description = C.plainSkillDescription(key, ruleset, catalog.skills);
  const stats = [];
  if (isDnd) {
    const modifier = dndSheetSkillModifier(player, key, info);
    if (modifier !== null) {
      stats.push(`检定 d20 ${C.formatSigned(modifier)}`);
      if (info?.ability) {
        const abilityMod = C.sheetAbilityModifier(player, info.ability);
        if (abilityMod !== null) {
          stats.push(`${C.DND_ABILITY_ZH[info.ability] || info.ability}加值 ${C.formatSigned(abilityMod)}`);
        }
      }
    }
  } else {
    const value = C.cocSkillValue(player, key, catalog.skills);
    if (value !== null) {
      const tiers = C.cocCheckTiers(value);
      stats.push(`普通≤${tiers.normal}`, `困难≤${tiers.hard}`, `极难≤${tiers.extreme}`);
    }
  }
  const starter = `我使用【${label}】仔细检查周围是否有隐藏线索。`;
  return `<div class="sheet-inspector-head">
      <span class="sheet-inspector-kicker">技能速查</span>
      <button type="button" class="icon-btn" data-sheet-inspector-close aria-label="收起技能说明">×</button>
    </div>
    <div class="sheet-inspector-title">${escape(label)}</div>
    <p class="sheet-inspector-desc">${escape(description)}</p>
    ${stats.length ? `<div class="sheet-inspector-stats">${stats.map((text) => `<span class="sheet-inspector-stat">${escape(text)}</span>`).join("")}</div>` : ""}
    <button type="button" class="btn btn-gold btn-xs sheet-inspector-insert" data-sheet-insert="${escape(starter)}">填入行动框</button>`;
}

function finiteNumberOrNaN(value) {
  if (value === null || value === undefined || value === "") return NaN;
  const n = Number(value);
  return Number.isFinite(n) ? n : NaN;
}

function spellMetaText(value) {
  return String(value || "")
    .replace(/^1 action$/i, "1 动作")
    .replace(/^1 bonus action$/i, "1 附赠动作")
    .replace(/^1 reaction$/i, "1 反应")
    .replace(/^Instantaneous$/i, "立即")
    .replace(/(\d+)\s*feet/gi, "$1 尺");
}

function spellInspectorHtml(id, ruleset, overrideSpell = null) {
  const catalog = state.catalogs[ruleset] && typeof state.catalogs[ruleset] === "object" ? state.catalogs[ruleset] : {};
  const player = state.session?.player || {};
  const spell = overrideSpell || C.spellEntryById(catalog.spells, id);
  if (!spell) {
    return `<div class="sheet-inspector-head">
        <span class="sheet-inspector-kicker">法术速查</span>
        <button type="button" class="icon-btn" data-sheet-inspector-close aria-label="收起法术说明">×</button>
      </div>
      <div class="sheet-inspector-title">${escape(id)}</div>
      <p class="sheet-inspector-desc">正在从规则库检索该法术详情…</p>`;
  }
  const name = spell.name_zh || spell.zh_name || spell.name || id;
  const level = C.spellLevelLabel(spell.level);
  const concentration = Boolean(spell.concentration);
  const ritual = Boolean(spell.ritual);
  const meta = [
    ["施法时间", spell.casting_time],
    ["射程", spell.range],
    ["持续时间", spell.duration],
    ["成分", Array.isArray(spell.components) ? spell.components.join(", ") : spell.components],
    ["伤害", [spell.damage_dice, spell.damage_type].filter(Boolean).join(" ")],
    ["豁免", spell.save_ability],
  ]
    .filter(([, value]) => value !== undefined && value !== null && String(value).trim() !== "")
    .map(([label, value]) => `<span class="sheet-inspector-stat"><em>${escape(label)}</em> ${escape(spellMetaText(value))}</span>`);
  const stats = [];
  let dc = finiteNumberOrNaN(player.spell_save_dc);
  let attack = finiteNumberOrNaN(player.spell_attack_bonus);
  if (!Number.isFinite(dc) || !Number.isFinite(attack)) {
    const ability = String(player.spellcasting_ability || classCastingAbility(player.class_id || player.class_name) || "").toUpperCase();
    const mod = ability ? C.sheetAbilityModifier(player, ability) : null;
    const prof = Number(player.proficiency_bonus ?? 2);
    if (mod !== null && Number.isFinite(prof)) {
      if (!Number.isFinite(dc)) dc = 8 + prof + mod;
      if (!Number.isFinite(attack)) attack = prof + mod;
    }
  }
  if (Number.isFinite(dc)) stats.push(`法术豁免 DC ${Math.floor(dc)}`);
  if (Number.isFinite(attack)) stats.push(`法术攻击 ${C.formatSigned(attack)}`);
  const descText = String(spell.description || spell.desc || spell.effect || spell.summary || "").trim();
  const higherText = String(spell.higher_level || spell.at_higher_levels || "").trim();
  const starter = `我准备施放法术【${name}】瞄准前方的威胁。`;
  return `<div class="sheet-inspector-head">
      <span class="sheet-inspector-kicker">法术速查</span>
      <button type="button" class="icon-btn" data-sheet-inspector-close aria-label="收起法术说明">×</button>
    </div>
    <div class="sheet-inspector-title">${escape(name)}<span class="sheet-inspector-level">${escape(level)}</span>${concentration ? '<span class="sheet-inspector-flag">专注</span>' : ""}${ritual ? '<span class="sheet-inspector-flag">仪式</span>' : ""}</div>
    ${meta.length ? `<div class="sheet-inspector-stats">${meta.join("")}</div>` : ""}
    <p class="sheet-inspector-desc">${escape(descText || "详见 SRD 5.1 规则书条目。")}</p>
    ${higherText ? `<p class="sheet-inspector-desc"><span class="muted">升环施法：</span>${escape(higherText)}</p>` : ""}
    ${stats.length ? `<div class="sheet-inspector-stats">${stats.map((text) => `<span class="sheet-inspector-stat is-live">${escape(text)}</span>`).join("")}</div>` : ""}
    <button type="button" class="btn btn-gold btn-xs sheet-inspector-insert" data-sheet-insert="${escape(starter)}">填入行动框</button>`;
}

function openSkillInspector(key) {
  if (!key) return;
  showSheetInspector(skillInspectorHtml(key, normalizeRuleset(state.session?.ruleset || state.builder.ruleset)));
}

async function openSpellInspector(id) {
  if (!id) return;
  const ruleset = normalizeRuleset(state.session?.ruleset || state.builder.ruleset);
  const catalog = state.catalogs[ruleset] && typeof state.catalogs[ruleset] === "object" ? state.catalogs[ruleset] : {};
  const localSpell = C.spellEntryById(catalog.spells, id);
  showSheetInspector(spellInspectorHtml(id, ruleset, localSpell));
  if (localSpell && String(localSpell.description || localSpell.desc || "").trim()) return;
  try {
    const query = localSpell?.name || String(id).replace(/[-_]+/g, " ");
    const data = await api.searchRules(ruleset, query, { category: "spell", limit: 3 });
    const hits = C.asArray(data?.results ?? data);
    if (!hits.length) return;
    const hit = hits[0];
    const d = hit.details && typeof hit.details === "object" ? hit.details : {};
    const merged = {
      ...(localSpell || {}),
      ...d,
      id: localSpell?.id || hit.id || id,
      name: d.name || localSpell?.name || hit.title || id,
      name_zh: d.zh_name || d.name_zh || localSpell?.name_zh || hit.zh_title || hit.title,
      description: d.description || d.desc || d.effect || hit.summary || localSpell?.description || "",
      higher_level: d.higher_level || localSpell?.higher_level || "",
      casting_time: d.casting_time || localSpell?.casting_time || "",
      range: d.range || localSpell?.range || "",
      duration: d.duration || localSpell?.duration || "",
      components: d.components || localSpell?.components || "",
      concentration: d.concentration ?? localSpell?.concentration ?? false,
      ritual: d.ritual ?? localSpell?.ritual ?? false,
      level: d.level ?? localSpell?.level ?? 0,
    };
    const inspector = sheetInspectorEl();
    if (inspector && !inspector.classList.contains("hidden")) {
      showSheetInspector(spellInspectorHtml(id, ruleset, merged));
    }
  } catch {
    /* keep local card */
  }
}

function fillInput(text) {
  const input = byId("player-input");
  if (!input) return;
  input.value = text;
  autoGrowTextarea(input);
  if (!input.disabled) input.focus();
}

function autoGrowTextarea(textarea) {
  if (!textarea) return;
  textarea.style.height = "auto";
  textarea.style.height = `${Math.min(textarea.scrollHeight || 36, 140)}px`;
}

/* ------------------------------------------------------------------ */
/* Beginner rules cheat-sheet modal                                    */
/* ------------------------------------------------------------------ */

function setBeginnerGuideTab(ruleset) {
  const wanted = normalizeRuleset(ruleset);
  $$("[data-guide-tab]").forEach((button) => {
    const active = normalizeRuleset(button.dataset.guideTab) === wanted;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-selected", active ? "true" : "false");
    button.tabIndex = active ? 0 : -1;
  });
  const cocPanel = byId("guide-panel-coc");
  const dndPanel = byId("guide-panel-dnd");
  if (cocPanel) cocPanel.classList.toggle("hidden", wanted !== "coc7e");
  if (dndPanel) dndPanel.classList.toggle("hidden", wanted !== "dnd5e");
}

function openBeginnerGuide(ruleset) {
  setBeginnerGuideTab(ruleset || activeRuleset());
  openModal("modal-guide");
}

/* ------------------------------------------------------------------ */
/* Ask KP (out-of-character, read-only)                                */
/* ------------------------------------------------------------------ */

const ASK_KP_STORAGE_PREFIX = "mythledger_ask_kp_";
const ASK_KP_QUICK_LABELS = {
  money: "我身上有多少钱和什么东西？",
  where: "我现在在哪？周围有什么人和物件？",
  clues: "目前已经查到哪些线索了？",
  rules_coc: "CoC 检定和孤注一掷怎么用？",
  rules_dnd: "D&D 5e 检定和优势/劣势怎么用？",
};

function askKpStorageKey(sessionId) {
  return `${ASK_KP_STORAGE_PREFIX}${String(sessionId || "").trim()}`;
}

function loadAskKpThread(sessionId) {
  const sid = String(sessionId || "").trim();
  if (!sid) return [];
  if (Array.isArray(state.askKp.threads[sid])) return state.askKp.threads[sid];
  let entries = [];
  try {
    const raw = window.sessionStorage.getItem(askKpStorageKey(sid));
    if (raw) {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) {
        entries = parsed.filter((item) => item && typeof item === "object");
      }
    }
  } catch {
    entries = [];
  }
  state.askKp.threads[sid] = entries;
  return entries;
}

function saveAskKpThread(sessionId, entries) {
  const sid = String(sessionId || "").trim();
  if (!sid) return;
  const list = Array.isArray(entries) ? entries.slice(-40) : [];
  state.askKp.threads[sid] = list;
  try {
    window.sessionStorage.setItem(askKpStorageKey(sid), JSON.stringify(list));
  } catch {
    /* memory-only fallback when sessionStorage is unavailable */
  }
}

function askKpRulesQuestion(ruleset = activeRuleset()) {
  return normalizeRuleset(ruleset) === "dnd5e"
    ? ASK_KP_QUICK_LABELS.rules_dnd
    : ASK_KP_QUICK_LABELS.rules_coc;
}

function syncAskKpQuickPrompts() {
  const rulesChip = byId("ask-kp-chip-rules");
  if (rulesChip) rulesChip.textContent = askKpRulesQuestion(activeRuleset());
  const quick = byId("ask-kp-quick");
  if (!quick) return;
  for (const key of ["money", "where", "clues"]) {
    const chip = quick.querySelector(`[data-ask-quick="${key}"]`);
    if (chip) chip.textContent = ASK_KP_QUICK_LABELS[key];
  }
}

function renderAskKpThread() {
  const container = byId("ask-kp-thread");
  if (!container) return;
  const sid = String(state.sessionId || "").trim();
  const entries = sid ? loadAskKpThread(sid) : [];
  if (!entries.length) {
    container.innerHTML = sid
      ? `<div class="ask-kp-empty">场外提问只在这里回答，不会写进主剧情框。可以问当前状态、眼前环境或规则用法。</div>`
      : `<div class="ask-kp-empty">先进入一局跑团，才能场外问 KP。</div>`;
  } else {
    container.innerHTML = entries
      .map((entry) => {
        const citations = C.asArray(entry.rule_citations);
        const citesHtml = citations.length
          ? `<details class="ask-kp-citations"><summary>规则依据（${citations.length}）</summary><ul>${citations
              .map((citation) => {
                const title = escape(citation?.title || citation?.source_book || "规则条目");
                const source = citation?.source_book ? ` · ${escape(citation.source_book)}` : "";
                const body = escape(citation?.text || "");
                return `<li><strong>${title}</strong>${source}${body ? `<div>${body}</div>` : ""}</li>`;
              })
              .join("")}</ul></details>`
          : "";
        const turnLabel = Number.isFinite(Number(entry.turn_seq))
          ? ` · 当前第 ${escape(Number(entry.turn_seq))} 回合`
          : "";
        return `<div class="ask-kp-item is-user"><div class="ask-kp-bubble">${escape(entry.question || "")}</div></div>
          <div class="ask-kp-item is-kp"><div class="ask-kp-meta">KP · 场外回答${turnLabel}</div><div class="ask-kp-bubble">${escape(entry.answer || "")}</div>${citesHtml}</div>`;
      })
      .join("");
  }
  if (state.askKp.loading) {
    container.insertAdjacentHTML(
      "beforeend",
      `<div class="ask-kp-item is-kp"><div class="ask-kp-bubble">KP 正在查看公开状态与规则…</div></div>`
    );
  }
  container.scrollTop = container.scrollHeight;
  const sendBtn = byId("btn-ask-kp-send");
  if (sendBtn) sendBtn.disabled = Boolean(state.askKp.loading);
}

function syncAskKpForCurrentSession() {
  syncAskKpQuickPrompts();
  const modal = byId("modal-ask-kp");
  if (modal && !modal.hidden) renderAskKpThread();
}

function openAskKpModal() {
  if (!state.sessionId) {
    toast("先进入一局跑团，才能场外问 KP。", "amber", "问 KP");
    return;
  }
  syncAskKpQuickPrompts();
  const status = byId("ask-kp-status");
  if (status) {
    status.textContent = "";
    status.className = "ask-kp-status";
  }
  renderAskKpThread();
  openModal("modal-ask-kp");
  window.setTimeout(() => {
    const input = byId("ask-kp-input");
    if (input) input.focus();
  }, 40);
}

async function sendAskKp(rawQuestion) {
  const question = String(rawQuestion ?? "").trim();
  if (!question) return;
  const sid = String(state.sessionId || "").trim();
  if (!sid) {
    toast("当前没有进行中的会话，无法场外问 KP。", "amber");
    return;
  }
  if (state.askKp.loading) return;
  state.askKp.loading = true;
  const status = byId("ask-kp-status");
  if (status) {
    status.textContent = "正在向 KP 场外提问…";
    status.className = "ask-kp-status";
  }
  const input = byId("ask-kp-input");
  if (input) input.value = "";
  renderAskKpThread();
  try {
    const data = await api.askKP(sid, question, {
      llm_override: buildAskKpOverride(),
    });
    const entries = loadAskKpThread(sid);
    entries.push({
      id: uuid(),
      question,
      answer: String(data?.answer || "KP 没有返回内容。"),
      rule_citations: C.asArray(data?.rule_citations),
      turn_seq: Number(data?.turn_seq),
      created_at: new Date().toISOString(),
    });
    saveAskKpThread(sid, entries);
    if (status && String(state.sessionId || "") === sid) {
      status.textContent = "";
      status.className = "ask-kp-status";
    }
  } catch (error) {
    if (status && String(state.sessionId || "") === sid) {
      status.textContent = `场外提问失败：${errorMessage(error)}`;
      status.className = "ask-kp-status is-error";
    }
    if (String(state.sessionId || "") === sid && input && !input.value) {
      input.value = question;
    }
  } finally {
    state.askKp.loading = false;
    renderAskKpThread();
  }
}

/* ------------------------------------------------------------------ */
/* Modal helpers                                                       */
/* ------------------------------------------------------------------ */

function openModal(id) {
  const el = byId(id);
  if (!el) return;
  state.modalReturnFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  el.hidden = false;
  document.body.classList.add("modal-open");
  window.setTimeout(() => {
    const focusable = el.querySelector("input:not([type=hidden]), select, textarea, button");
    if (focusable) focusable.focus();
  }, 30);
}

function closeModal(elOrId) {
  const el = typeof elOrId === "string" ? byId(elOrId) : elOrId;
  if (!el) return;
  el.hidden = true;
  if (!document.querySelector(".modal-overlay:not([hidden])")) {
    document.body.classList.remove("modal-open");
  }
  if (el.id === "modal-llm") queueDraftSave();
  if (state.modalReturnFocus && state.modalReturnFocus.isConnected) {
    try {
      state.modalReturnFocus.focus();
    } catch {
      /* ignore */
    }
  }
}

function closeModalById(id) {
  closeModal(byId(id));
}

/* ------------------------------------------------------------------ */
/* Model configuration modal                                           */
/* ------------------------------------------------------------------ */

function updateModelFormState() {
  const real = Boolean(byId("llm-mode-real")?.checked);
  for (const id of ["llm-base-url", "llm-model", "llm-referee-model", "llm-api-key"]) {
    const field = byId(id);
    if (field) field.disabled = !real;
  }
  const hint = byId("llm-test-result");
  if (hint && !hint.dataset.keep) {
    hint.textContent = real ? "真实模式：Key 只存于本机浏览器。" : "Mock 模式：无需 API Key，立刻可玩。";
    hint.className = "test-result";
  }
}

function openModelModal() {
  const config = getModelConfig();
  const mock = byId("llm-mode-mock");
  const real = byId("llm-mode-real");
  if (mock) mock.checked = config.mode !== "real";
  if (real) real.checked = config.mode === "real";
  const set = (id, value) => {
    const el = byId(id);
    if (el) el.value = value || "";
  };
  set("llm-base-url", config.base_url || DEEPSEEK_PRESET.base_url);
  set("llm-model", config.model || DEEPSEEK_PRESET.model);
  set("llm-referee-model", config.referee_model || "");
  set("llm-api-key", config.api_key || "");
  const result = byId("llm-test-result");
  if (result) {
    result.dataset.keep = "";
    result.className = "test-result";
  }
  updateModelFormState();
  openModal("modal-llm");
}

function readModelForm() {
  return {
    mode: byId("llm-mode-real")?.checked ? "real" : "mock",
    base_url: String(byId("llm-base-url")?.value || "").trim() || DEEPSEEK_PRESET.base_url,
    model: String(byId("llm-model")?.value || "").trim() || DEEPSEEK_PRESET.model,
    referee_model: String(byId("llm-referee-model")?.value || "").trim(),
    api_key: String(byId("llm-api-key")?.value || "").trim(),
  };
}

function applyDeepSeekPreset() {
  const base = byId("llm-base-url");
  const model = byId("llm-model");
  const referee = byId("llm-referee-model");
  if (base) base.value = DEEPSEEK_PRESET.base_url;
  if (model) model.value = DEEPSEEK_PRESET.model;
  if (referee) referee.value = "";
  const real = byId("llm-mode-real");
  if (real) real.checked = true;
  updateModelFormState();
  const result = byId("llm-test-result");
  if (result) {
    result.dataset.keep = "";
    result.textContent = "DeepSeek 预设已填入。裁判模型留空会自动复用主模型。";
    result.className = "test-result is-ok";
  }
  const key = byId("llm-api-key");
  if (key) key.focus();
}

async function testModelConnection() {
  const button = byId("btn-test-llm");
  const resultEl = byId("llm-test-result");
  const config = readModelForm();
  if (resultEl) {
    resultEl.dataset.keep = "1";
    resultEl.className = "test-result is-testing";
    resultEl.textContent = "正在测试连接…";
  }
  if (config.mode === "real" && !config.api_key) {
    if (resultEl) {
      resultEl.className = "test-result is-error";
      resultEl.textContent = "真实模式需要填写 API Key（仅保存在本机浏览器）。";
    }
    return;
  }
  if (button) button.disabled = true;
  try {
    const data = await api.testLLM(config);
    if (data && data.ok) {
      const latency = data.latency_ms ?? data.latency ?? "?";
      if (resultEl) {
        resultEl.className = "test-result is-ok";
        resultEl.textContent = `连接成功 · ${latency}ms · ${String(data.model_reply || "OK").slice(0, 80)}`;
      }
    } else {
      if (resultEl) {
        resultEl.className = "test-result is-error";
        resultEl.textContent = `连接失败：${errorMessage(data?.error || data?.message || "未知错误")}`;
      }
    }
  } catch (error) {
    if (resultEl) {
      resultEl.className = "test-result is-error";
      resultEl.textContent = `连接失败：${errorMessage(error)}`;
    }
  } finally {
    if (button) button.disabled = false;
  }
}

function saveModelSettings() {
  const config = readModelForm();
  saveModelConfig(config);
  C.syncModelPill();
  updateModelFormState();
  closeModalById("modal-llm");
  queueDraftSave();
  flushDraft();
  if (config.mode === "real" && !config.api_key) {
    toast("已保存。未填写 API Key，本局将安全回退到离线演示模式。", "amber", "模型配置");
  } else if (config.mode === "real") {
    toast("真实模型配置已保存。Key 只存在于本机浏览器。", "teal", "模型配置");
  } else {
    toast("已切换到离线演示模式（Mock）。", "gold", "模型配置");
  }
}

/* ------------------------------------------------------------------ */
/* Blind import modal                                                  */
/* ------------------------------------------------------------------ */

function openImportModal() {
  state.import.file = null;
  state.import.result = null;
  const fileInput = byId("import-file");
  if (fileInput) fileInput.value = "";
  const name = byId("import-file-name");
  if (name) {
    name.textContent = "尚未选择文件";
    name.classList.remove("has-file");
  }
  const result = byId("import-result");
  if (result) {
    result.classList.add("hidden");
    result.innerHTML = "";
  }
  const button = byId("btn-do-import");
  if (button) {
    button.disabled = false;
    button.textContent = "编译并盲跑";
  }
  openModal("modal-import");
}

function acceptImportFile(file) {
  if (!file) return;
  const name = String(file.name || "").toLowerCase();
  const allowed = [".md", ".txt", ".pdf"];
  if (!allowed.some((ext) => name.endsWith(ext))) {
    toast("仅支持 .md / .txt / .pdf 文件。", "amber", "文件格式");
    return;
  }
  if (Number(file.size || 0) > 25 * 1024 * 1024) {
    toast("文件过大（上限 25MB）。请精简原文后再试。", "amber", "文件过大");
    return;
  }
  state.import.file = file;
  const label = byId("import-file-name");
  if (label) {
    label.textContent = `${file.name} · ${(Number(file.size || 0) / 1024).toFixed(1)} KB`;
    label.classList.add("has-file");
  }
  const result = byId("import-result");
  if (result) result.classList.add("hidden");
}

function renderImportPreview(data) {
  const audit = data?.audit_summary && typeof data.audit_summary === "object" ? data.audit_summary : {};
  const id = data?.id ?? data?.module_id ?? "";
  const title = data?.title || "未命名盲跑模组";
  const ruleset = normalizeRuleset(data?.ruleset);
  const rooms = audit.rooms_count ?? data?.rooms_count ?? "—";
  const clues = audit.clues_count ?? data?.clues_count ?? "—";
  const reachable = audit.reachable_ok ?? data?.reachable_ok;
  const warnings = C.asArray(audit.warnings);
  const skills = C.asArray(data?.recommended_skills).slice(0, 5);
  const turns = data?.estimated_turns ?? "—";
  const reachableText =
    reachable === true ? "可达性校验通过" : reachable === false ? "可达性存在警告" : "可达性待复核";
  return `<div class="import-result" id="import-preview">
    <div class="import-result-head">
      <div>
        <div class="import-result-title">${escape(title)}</div>
        <div class="module-badges"><span class="badge-ruleset ${ruleset}">${C.rulesetLabel(ruleset)}</span><span class="badge-blind">盲跑已编译</span></div>
      </div>
      <span class="pill pill-teal">仅在后台编译</span>
    </div>
    <div class="import-stats">
      <span class="import-stat">房间 <b>${escape(rooms)}</b></span>
      <span class="import-stat">线索 <b>${escape(clues)}</b></span>
      <span class="import-stat">预计 <b>${escape(turns)}</b> 回合</span>
      <span class="import-stat${reachable === false ? " is-warn" : ""}">${escape(reachableText)}</span>
    </div>
    ${skills.length ? `<div class="module-skills">${skills.map((skill) => `<span class="skill-chip">${escape(skill)}</span>`).join("")}</div>` : ""}
    <div class="import-warnings">${warnings.length ? `审计提示：${warnings.map((w) => escape(String(w))).join("；")}` : "静态审计未发现结构性问题，3 线索冗余校验已完成。"}</div>
    <div class="import-actions">
      <button type="button" class="btn btn-gold btn-sm" data-imported-id="${escape(id)}">立刻用此模组开团</button>
    </div>
  </div>`;
}

async function doImportModule() {
  const file = state.import.file;
  if (!file) {
    toast("请先拖入或选择一个模组文件。", "amber");
    return;
  }
  const button = byId("btn-do-import");
  if (button) {
    button.disabled = true;
    button.textContent = "黑盒编译中…";
  }
  const ruleset = byId("import-ruleset")?.value || "coc7e";
  const title = String(byId("import-title")?.value || "").trim();
  const resultEl = byId("import-result");
  try {
    const data = await api.importModule({ file, ruleset, title });
    state.import.result = data;
    const previewModule = {
      id: data?.id ?? data?.module_id,
      title: data?.title || file.name,
      ruleset: normalizeRuleset(data?.ruleset || ruleset),
      teaser: data?.teaser || "一份刚刚从黑盒中编译完成的盲跑模组。",
      recommended_skills: C.asArray(data?.recommended_skills),
      estimated_turns: data?.estimated_turns,
      is_blind_import: true,
      audit_summary: data?.audit_summary,
    };
    const existing = state.modules.findIndex((module) => String(module.id ?? module.module_id) === String(previewModule.id));
    if (existing >= 0) state.modules.splice(existing, 1, { ...state.modules[existing], ...previewModule });
    else state.modules.unshift(previewModule);
    renderLobbyLists();
    if (resultEl) {
      resultEl.classList.remove("hidden");
      resultEl.innerHTML = renderImportPreview(data);
    }
    if (button) {
      button.disabled = false;
      button.textContent = "重新编译";
    }
    api
      .getModules()
      .then((fresh) => {
        const modules = unwrapCollection(fresh, ["modules"]);
        if (modules.length) {
          state.modules = modules;
          renderLobbyLists();
        }
      })
      .catch(() => {});
    toast("模组已在后台完成结构化编译。前端只显示脱敏预览。", "teal", "盲跑编译完成");
  } catch (error) {
    toastError(error, "盲跑编译失败");
    if (button) {
      button.disabled = false;
      button.textContent = "编译并盲跑";
    }
  }
}

function startImportedModule(moduleId) {
  if (!moduleId) return;
  selectModule(moduleId, { scroll: true });
  closeModalById("modal-import");
  toast("模组已就位。确认角色卡后，点击「开始跑团」。", "gold", "盲跑模组");
}

/* ------------------------------------------------------------------ */
/* Debrief actions                                                     */
/* ------------------------------------------------------------------ */

async function copyText(text) {
  const content = String(text || "");
  if (!content) return false;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(content);
      return true;
    }
  } catch {
    /* fall through to legacy copy */
  }
  try {
    const textarea = document.createElement("textarea");
    textarea.value = content;
    textarea.style.position = "fixed";
    textarea.style.opacity = "0";
    textarea.style.pointerEvents = "none";
    document.body.appendChild(textarea);
    textarea.select();
    const ok = document.execCommand("copy");
    textarea.remove();
    return ok;
  } catch {
    return false;
  }
}

function downloadText(filename, text) {
  const blob = new Blob([String(text || "")], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1500);
}

async function saveDebriefToVault(button) {
  const player = state.session?.player || {};
  if (!player.name) {
    toast("当前角色卡为空，无法保存。", "amber");
    return;
  }
  if (button) button.disabled = true;
  const existingVaultId = state.session?.player_vault_id || state.sessionVaultId || null;
  const payload = {
    name: player.name,
    ruleset: normalizeRuleset(state.session?.ruleset || player.ruleset),
    class_or_occupation: player.occupation || player.class_name || "",
    sheet: player,
    chronicle_history: {
      session_id: state.sessionId || "",
      module_title: sessionModuleTitle(),
      ending_id: state.debrief?.ending_id || state.session?.ending_id || "",
      ending_title: state.debrief?.ending_title || "",
      growth: state.debrief?.growth || null,
      highlights: C.asArray(state.debrief?.highlight_events).slice(0, 8),
    },
  };
  if (existingVaultId) {
    payload.id = existingVaultId;
    payload.vault_id = existingVaultId;
  }
  try {
    const saved = await api.saveVault(payload);
    if (saved && saved.id) {
      state.sessionVaultId = String(saved.id);
      if (state.session) state.session.player_vault_id = String(saved.id);
    }
    await refreshVault();
    if (button) {
      button.textContent = existingVaultId ? "已更新角色档案馆" : "已保存到角色档案馆";
      button.disabled = true;
    }
    toast(
      existingVaultId ? "已更新原有档案馆角色并追加本次结团履历。" : "角色卡与结团印记已写入档案馆。",
      "teal",
      "保存成功"
    );
  } catch (error) {
    if (button) button.disabled = false;
    toastError(error, "保存到档案馆失败");
  }
}

async function handleDebriefAction(action) {
  if (!action) return;
  if (action === "retry") {
    await ensureDebrief({ force: true });
    return;
  }
  if (action === "copy") {
    const text = state.debrief?.chronicle_markdown || C.buildDebriefMarkdown(state.debrief || {});
    const ok = await copyText(text);
    toast(ok ? "结案长文已复制到剪贴板。" : "复制失败，请检查浏览器剪贴板权限。", ok ? "teal" : "amber");
    return;
  }
  if (action === "download") {
    const text = C.buildRplgenScript(state.debrief || {});
    const suffix = String(state.sessionId || "session").slice(0, 8);
    downloadText(`mythledger-rplgen-${suffix}.txt`, text);
    toast("RplGenScript 已开始下载。", "teal", "导出战报");
    return;
  }
  if (action === "save-vault") {
    await saveDebriefToVault($('[data-debrief-action="save-vault"]'));
  }
}

/* ------------------------------------------------------------------ */
/* Delegated handlers                                                  */
/* ------------------------------------------------------------------ */

function handleGlobalClick(event) {
  const target = event.target;
  if (!(target instanceof Element)) return;

  if (state.rulebook.open) {
    if (!target.closest("#rulebook-popover") && !target.closest("#btn-rulebook")) closeRulebook();
  }

  const rulebookEntry = target.closest("[data-rulebook-insert]");
  if (rulebookEntry) {
    fillInput(rulebookEntry.dataset.rulebookInsert || "");
    closeRulebook();
    return;
  }

  const ruleResultToggle = target.closest("[data-rule-result-toggle]");
  if (ruleResultToggle) {
    event.preventDefault();
    toggleRulebookResult(ruleResultToggle.dataset.ruleResultToggle || "");
    return;
  }

  const ruleSuggestion = target.closest("[data-rulebook-suggestion]");
  if (ruleSuggestion) {
    event.preventDefault();
    const word = ruleSuggestion.dataset.rulebookSuggestion || "";
    const search = byId("rulebook-library-search");
    if (search) {
      search.value = word;
      search.focus();
    }
    state.rulebooks.query = word;
    runRulebookLibrarySearch();
    return;
  }

  const deleteRulebookButton = target.closest("[data-rulebook-delete]");
  if (deleteRulebookButton) {
    event.preventDefault();
    deleteRulebookById(deleteRulebookButton.dataset.rulebookDelete || "");
    return;
  }

  const inspectorClose = target.closest("[data-sheet-inspector-close]");
  if (inspectorClose) {
    event.preventDefault();
    closeSheetInspector();
    return;
  }

  const skillInspect = target.closest("[data-skill-inspect]");
  if (skillInspect) {
    event.preventDefault();
    openSkillInspector(skillInspect.dataset.skillInspect || "");
    return;
  }

  const spellInspect = target.closest("[data-spell-inspect]");
  if (spellInspect) {
    event.preventDefault();
    openSpellInspector(spellInspect.dataset.spellInspect || "");
    return;
  }

  const sheetInsert = target.closest("[data-sheet-insert]");
  if (sheetInsert) {
    event.preventDefault();
    if (window.matchMedia && window.matchMedia("(max-width: 1100px)").matches) applyMobilePane("story");
    fillInput(sheetInsert.dataset.sheetInsert || "");
    return;
  }

  const refButton = target.closest("[data-ref-turn]");
  if (refButton) {
    event.preventDefault();
    highlightTurn(refButton.dataset.refTurn);
    return;
  }

  const forkButton = target.closest("[data-fork-turn]");
  if (forkButton) {
    event.preventDefault();
    forkFromTurn(forkButton.dataset.forkTurn);
    return;
  }

  const debriefButton = target.closest("[data-debrief-action]");
  if (debriefButton) {
    event.preventDefault();
    handleDebriefAction(debriefButton.dataset.debriefAction);
    return;
  }

  const importedButton = target.closest("[data-imported-id]");
  if (importedButton) {
    event.preventDefault();
    startImportedModule(importedButton.dataset.importedId);
    return;
  }

  const reactionButton = target.closest("[data-reaction]");
  if (reactionButton) {
    event.preventDefault();
    if (!reactionButton.disabled) submitReaction(reactionButton.dataset.reaction);
    return;
  }

  const itemButton = target.closest("[data-item-action]");
  if (itemButton) {
    event.preventDefault();
    const name = itemButton.dataset.itemName || "";
    const action = itemButton.dataset.itemAction;
    if (action === "use") fillInput(`使用${name}`);
    else if (action === "give") fillInput(`把${name}交给${state.session?.companion?.name || "队友"}`);
    else fillInput(`放下${name}`);
    return;
  }

  const restButton = target.closest("[data-session-rest]");
  if (restButton && !restButton.disabled) {
    event.preventDefault();
    performRest(restButton.dataset.sessionRest);
    return;
  }

  const delegateButton = target.closest("[data-companion-delegate]");
  if (delegateButton) {
    event.preventDefault();
    setActing("companion");
    toast("行动权已交给队友。写下你想让 TA 做什么。", "teal", companionName());
    return;
  }

  const actionCard = target.closest(".action-card");
  if (actionCard && !actionCard.disabled) {
    event.preventDefault();
    sendTurn(actionCard.dataset.actionText || "", { actor: actionCard.dataset.actionActor || "player" });
  }
}

/* ------------------------------------------------------------------ */
/* Event wiring                                                        */
/* ------------------------------------------------------------------ */

function bindEvents() {
  byId("nav-lobby")?.addEventListener("click", () => switchView("lobby"));
  byId("nav-play")?.addEventListener("click", () => switchView("play"));
  byId("brand-home")?.addEventListener("click", (event) => {
    event.preventDefault();
    if (state.sessionId) switchView("lobby");
    else window.scrollTo({ top: 0, behavior: "smooth" });
  });

  byId("model-status-pill")?.addEventListener("click", openModelModal);
  byId("btn-beginner-guide")?.addEventListener("click", () => openBeginnerGuide());
  byId("btn-beginner-guide-dock")?.addEventListener("click", () => openBeginnerGuide());

  /* Ask KP (read-only out-of-character Q&A) */
  byId("btn-ask-kp")?.addEventListener("click", openAskKpModal);
  byId("btn-ask-kp-top")?.addEventListener("click", openAskKpModal);
  byId("ask-kp-quick")?.addEventListener("click", (event) => {
    const chip = event.target.closest("[data-ask-quick]");
    if (!chip || state.askKp.loading) return;
    sendAskKp(chip.textContent || "");
  });
  byId("btn-ask-kp-send")?.addEventListener("click", () => {
    const input = byId("ask-kp-input");
    sendAskKp(input?.value || "");
  });
  byId("ask-kp-input")?.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.isComposing) {
      event.preventDefault();
      sendAskKp(event.target.value || "");
    }
  });

  /* Rulebook library modal */
  byId("btn-rulebook-library")?.addEventListener("click", openRulebookLibrary);
  byId("btn-open-rulebook-library")?.addEventListener("click", (event) => {
    event.stopPropagation();
    openRulebookLibrary();
  });
  byId("rulebook-library-search")?.addEventListener("input", () => scheduleRulebookLibrarySearch(260));
  byId("rulebook-library-search")?.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      runRulebookLibrarySearch();
    }
  });
  byId("rulebook-library-ruleset")?.addEventListener("change", () => {
    state.rulebooks.expanded = new Set();
    if (state.rulebooks.query) runRulebookLibrarySearch();
    else renderRulebookLibraryIdle();
  });
  $$("[data-rulebook-tab]").forEach((button) => {
    button.addEventListener("click", () => setRulebookTab(button.dataset.rulebookTab));
  });
  const rulebookDropzone = byId("rulebook-dropzone");
  const rulebookFileInput = byId("rulebook-import-file");
  rulebookDropzone?.addEventListener("click", (event) => {
    if (event.target === rulebookFileInput) return;
    rulebookFileInput?.click();
  });
  rulebookDropzone?.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      rulebookFileInput?.click();
    }
  });
  ["dragenter", "dragover"].forEach((type) => {
    rulebookDropzone?.addEventListener(type, (event) => {
      event.preventDefault();
      rulebookDropzone.classList.add("is-dragover");
    });
  });
  ["dragleave", "dragend"].forEach((type) => {
    rulebookDropzone?.addEventListener(type, () => rulebookDropzone.classList.remove("is-dragover"));
  });
  rulebookDropzone?.addEventListener("drop", (event) => {
    event.preventDefault();
    rulebookDropzone.classList.remove("is-dragover");
    const file = event.dataTransfer?.files?.[0];
    if (file) acceptRulebookFile(file);
  });
  rulebookFileInput?.addEventListener("change", (event) => acceptRulebookFile(event.target.files?.[0]));
  byId("btn-rulebook-import")?.addEventListener("click", doRulebookImport);
  $$("[data-guide-tab]").forEach((button) => {
    button.addEventListener("click", () => setBeginnerGuideTab(button.dataset.guideTab));
  });
  byId("modal-guide")?.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    const tabs = $$("[data-guide-tab]");
    if (!tabs.length) return;
    event.preventDefault();
    const current = tabs.findIndex((tab) => tab.getAttribute("aria-selected") === "true");
    const step = event.key === "ArrowRight" ? 1 : -1;
    const next = tabs[(current + step + tabs.length) % tabs.length];
    setBeginnerGuideTab(next.dataset.guideTab);
    next.focus();
  });
  byId("btn-open-import")?.addEventListener("click", openImportModal);
  byId("btn-import-module")?.addEventListener("click", openImportModal);
  byId("btn-end-session")?.addEventListener("click", openEndModal);
  byId("btn-end-early")?.addEventListener("click", openEndModal);
  byId("btn-confirm-end")?.addEventListener("click", confirmEndSession);

  /* Lobby lists */
  byId("module-list")?.addEventListener("click", (event) => {
    const card = event.target.closest("[data-module-id]");
    if (card) selectModule(card.dataset.moduleId);
  });
  byId("session-list")?.addEventListener("click", (event) => {
    const del = event.target.closest("[data-session-delete]");
    if (del) {
      event.preventDefault();
      event.stopPropagation();
      deleteSessionById(del.dataset.sessionDelete, del.dataset.sessionTitle || "");
      return;
    }
    const open = event.target.closest("[data-session-open]");
    if (open) openSession(open.dataset.sessionOpen);
  });
  byId("vault-select")?.addEventListener("change", (event) => {
    applyVaultEntry(event.target.value);
  });
  byId("builder-gm-style")?.addEventListener("click", (event) => {
    const button = event.target.closest("[data-gm-style]");
    if (!button) return;
    selectBuilderGmStyle(button.dataset.gmStyle);
  });
  byId("builder-play-mode")?.addEventListener("click", (event) => {
    const button = event.target.closest("[data-play-mode]");
    if (!button) return;
    selectBuilderPlayMode(button.dataset.playMode);
  });
  byId("topbar-gm-style")?.addEventListener("click", (event) => {
    const button = event.target.closest("[data-gm-style]");
    if (!button) return;
    changeSessionGmStyle(button.dataset.gmStyle);
  });
  byId("btn-preset")?.addEventListener("click", applyQuickPreset);
  byId("btn-standard-array")?.addEventListener("click", applyStandardArray);
  byId("btn-random-coc")?.addEventListener("click", randomCocCharacter);

  /* CoC builder */
  byId("builder-coc")?.addEventListener("submit", startSession);
  byId("coc-name")?.addEventListener("input", (event) => {
    state.builder.coc.name = event.target.value;
    queueDraftSave();
  });
  byId("coc-occupation-search")?.addEventListener("input", (event) => {
    state.builderFilters.cocOccupationQuery = event.target.value;
    renderCocOccupationSelect();
    updateCocOccupationHint();
  });
  byId("coc-occupation")?.addEventListener("change", (event) => {
    state.builder.coc.occupation = event.target.value;
    renderCocOccupationSelect();
    updateCocBuilderTip();
    updateCocOccupationHint();
    clampCocSkillsToPool();
    renderCocSkills();
    updateCocPointsUI();
    scheduleDerive("coc7e");
    queueDraftSave();
  });
  byId("coc-attrs")?.addEventListener("input", (event) => {
    if (event.target.matches("[data-coc-attr]")) onCocAttributeInput(event.target);
  });
  byId("coc-skills")?.addEventListener("input", (event) => {
    if (event.target.matches("[data-coc-skill]")) onCocSkillInput(event.target);
  });
  const cocCompanion = byId("coc-companion-toggle");
  cocCompanion?.addEventListener("change", (event) => {
    state.builder.coc.companion = event.target.checked;
    const other = byId("dnd-companion-toggle");
    if (other) other.checked = event.target.checked;
    queueDraftSave();
  });

  /* D&D builder */
  byId("builder-dnd")?.addEventListener("submit", startSession);
  byId("dnd-name")?.addEventListener("input", (event) => {
    state.builder.dnd.name = event.target.value;
    queueDraftSave();
  });
  byId("dnd-class")?.addEventListener("change", (event) => {
    state.builder.dnd.class_id = event.target.value;
    updateDndBuilderTip();
    renderDndAbilities();
    renderCastingNote();
    renderDndSkillProficiencies();
    renderDndSpells();
    scheduleDerive("dnd5e");
    queueDraftSave();
  });
  byId("dnd-level")?.addEventListener("change", (event) => {
    const lv = Math.max(1, Math.min(20, Math.round(Number(event.target.value) || 1)));
    state.builder.dnd.level = lv;
    renderCastingNote();
    renderDndSpells();
    scheduleDerive("dnd5e");
    queueDraftSave();
  });
  byId("dnd-race")?.addEventListener("change", (event) => {
    state.builder.dnd.race = event.target.value;
    state.builder.dnd.subrace = "";
    renderDndSelects();
    renderDndRacialBonusBar();
    renderDndAbilities();
    updateDndSpeedBadge();
    scheduleDerive("dnd5e");
    queueDraftSave();
  });
  byId("dnd-subrace")?.addEventListener("change", (event) => {
    state.builder.dnd.subrace = event.target.value;
    renderDndRacialBonusBar();
    renderDndAbilities();
    updateDndSpeedBadge();
    scheduleDerive("dnd5e");
    queueDraftSave();
  });
  byId("dnd-skill-profs")?.addEventListener("change", (event) => {
    const input = event.target.closest("[data-dnd-skill-prof]");
    if (!input) return;
    const skillName = String(input.dataset.dndSkillProf || "").trim();
    if (!skillName) return;
    const info = classInfo(state.builder.dnd.class_id);
    const limit = Math.max(0, Number(info?.skill_choices?.count) || 2);
    const selected = new Set(C.asArray(state.builder.dnd.skill_proficiencies));
    if (input.checked) {
      if (limit > 0 && selected.size >= limit) {
        input.checked = false;
        toast(`该职业最多选择 ${limit} 项熟练技能。`, "amber");
        return;
      }
      selected.add(skillName);
    } else {
      selected.delete(skillName);
    }
    state.builder.dnd.skill_proficiencies = Array.from(selected);
    renderDndSkillProficiencies();
    scheduleDerive("dnd5e");
    queueDraftSave();
  });
  byId("dnd-abilities")?.addEventListener("click", (event) => {
    const button = event.target.closest("[data-ability-step]");
    if (button) onDndAbilityStep(button);
  });
  byId("dnd-spell-search")?.addEventListener("input", () => {
    state.builderFilters.dndSpellQuery = byId("dnd-spell-search")?.value || "";
    renderDndSpells();
  });
  byId("dnd-spell-level-filter")?.addEventListener("change", applyDndSpellFilters);
  byId("dnd-spell-availability")?.addEventListener("change", applyDndSpellFilters);
  byId("dnd-spells")?.addEventListener("change", (event) => {
    const input = event.target.closest("[data-dnd-spell]");
    if (!input) return;
    const id = String(input.dataset.dndSpell || "");
    if (!id) return;
    const known = new Set(state.builder.dnd.known_spells.map(String));
    if (input.checked) known.add(id);
    else known.delete(id);
    state.builder.dnd.known_spells = Array.from(known);
    updateDndSpellCount();
    scheduleDerive("dnd5e");
    queueDraftSave();
  });
  const dndCompanion = byId("dnd-companion-toggle");
  dndCompanion?.addEventListener("change", (event) => {
    state.builder.dnd.companion = event.target.checked;
    const other = byId("coc-companion-toggle");
    if (other) other.checked = event.target.checked;
    queueDraftSave();
  });

  /* Play interactions */
  byId("actor-toggle")?.addEventListener("click", (event) => {
    const button = event.target.closest("[data-actor]");
    if (button && !button.disabled) setActing(button.dataset.actor);
  });
  byId("btn-send")?.addEventListener("click", () => {
    const input = byId("player-input");
    sendTurn(input?.value || "", { actor: state.play.acting });
  });
  byId("player-input")?.addEventListener("input", (event) => autoGrowTextarea(event.target));
  byId("player-input")?.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      if (!event.target.disabled) sendTurn(event.target.value, { actor: state.play.acting });
    }
  });
  byId("scene-exits")?.addEventListener("click", (event) => {
    const chip = event.target.closest("[data-exit-name]");
    if (!chip) return;
    sendTurn(`前往${chip.dataset.exitName}`, { actor: "player" });
  });
  byId("scene-objects")?.addEventListener("click", (event) => {
    const chip = event.target.closest("[data-object-name]");
    if (!chip) return;
    fillInput(`调查${chip.dataset.objectName}`);
  });

  /* Persistent squad chat + companion turn controls */
  byId("squad-chat-form")?.addEventListener("submit", (event) => {
    event.preventDefault();
    sendSquadChat();
  });
  byId("squad-chat-input")?.addEventListener("input", (event) => autoGrowTextarea(event.target));
  byId("squad-chat-input")?.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      if (!event.target.disabled) sendSquadChat();
    }
  });
  byId("btn-squad-collapse")?.addEventListener("click", () => {
    state.play.squadCollapsed = !state.play.squadCollapsed;
    renderSquadPanel(state.session);
    updateControls();
  });
  byId("btn-companion-force-act")?.addEventListener("click", () => {
    clearCompanionSpotlightTimer();
    runCompanionTurn({ forceAct: true });
  });

  /* Inspector & mobile */
  $$(".inspector-tab").forEach((button) => {
    button.addEventListener("click", () => setInspectorTab(button.dataset.inspectorTab));
  });
  byId("facts-ledger")?.addEventListener("change", (event) => {
    if (event.target?.id !== "facts-show-expired") return;
    state.showExpiredFacts = Boolean(event.target.checked);
    const container = byId("facts-ledger");
    if (container) container.innerHTML = C.renderFactsLedger(state.session?.facts, { showExpired: state.showExpiredFacts });
  });
  byId("history-search-form")?.addEventListener("submit", runHistorySearch);
  byId("history-search-input")?.addEventListener("keydown", (event) => {
    if (event.key === "Enter") runHistorySearch(event);
  });
  byId("mobile-tabs")?.addEventListener("click", (event) => {
    const button = event.target.closest("[data-mobile-pane]");
    if (button) applyMobilePane(button.dataset.mobilePane);
  });
  byId("btn-close-rulebook")?.addEventListener("click", closeRulebook);
  byId("btn-rulebook")?.addEventListener("click", (event) => {
    event.stopPropagation();
    if (state.rulebook.open) closeRulebook();
    else openRulebook();
  });
  byId("rulebook-search")?.addEventListener("input", (event) => scheduleQuickRulebookSearch(event.target.value, 200));

  /* Model modal */
  $$('input[name="llm-mode"]').forEach((radio) => radio.addEventListener("change", updateModelFormState));
  byId("btn-deepseek-preset")?.addEventListener("click", applyDeepSeekPreset);
  byId("btn-test-llm")?.addEventListener("click", testModelConnection);
  byId("btn-save-llm")?.addEventListener("click", saveModelSettings);

  /* Import modal */
  const dropZone = byId("import-drop-zone");
  const fileInput = byId("import-file");
  dropZone?.addEventListener("click", () => fileInput?.click());
  dropZone?.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      fileInput?.click();
    }
  });
  ["dragenter", "dragover"].forEach((type) => {
    dropZone?.addEventListener(type, (event) => {
      event.preventDefault();
      dropZone.classList.add("is-dragover");
    });
  });
  ["dragleave", "dragend"].forEach((type) => {
    dropZone?.addEventListener(type, () => dropZone.classList.remove("is-dragover"));
  });
  dropZone?.addEventListener("drop", (event) => {
    event.preventDefault();
    dropZone.classList.remove("is-dragover");
    const file = event.dataTransfer?.files?.[0];
    if (file) acceptImportFile(file);
  });
  fileInput?.addEventListener("change", (event) => acceptImportFile(event.target.files?.[0]));
  byId("btn-do-import")?.addEventListener("click", doImportModule);

  /* Modal dismiss */
  $$(".modal-overlay").forEach((overlay) => {
    overlay.addEventListener("mousedown", (event) => {
      if (event.target === overlay) closeModal(overlay);
    });
  });
  $$("[data-close-modal]").forEach((button) => {
    button.addEventListener("click", () => closeModal(button.closest(".modal-overlay")));
  });

  document.addEventListener("click", handleGlobalClick);
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    const openModalEl = Array.from(document.querySelectorAll(".modal-overlay")).find((el) => !el.hidden);
    if (openModalEl) {
      closeModal(openModalEl);
      return;
    }
    if (state.rulebook.open) closeRulebook();
    const inspector = byId("sheet-inspector");
    if (inspector && !inspector.classList.contains("hidden")) closeSheetInspector();
  });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden" && state.draft.loaded) flushDraft();
  });
}

/* ------------------------------------------------------------------ */
/* Startup                                                             */
/* ------------------------------------------------------------------ */

async function loadInitialData() {
  state.draft.suppress = true;
  setDraftStatus("正在载入草稿…", "saving");
  const [modulesResult, sessionsResult, vaultResult, draftResult] = await Promise.allSettled([
    api.getModules(),
    api.listSessions(),
    api.getVault(),
    api.getDraft(DRAFT_ID),
  ]);

  if (modulesResult.status === "fulfilled") {
    state.modules = unwrapCollection(modulesResult.value, ["modules"]);
  } else {
    toastError(modulesResult.reason, "模组库载入失败");
  }
  if (sessionsResult.status === "fulfilled") {
    state.sessions = unwrapCollection(sessionsResult.value, ["sessions"]);
  }
  if (vaultResult.status === "fulfilled") {
    state.vault = unwrapCollection(vaultResult.value, ["characters", "vault"]);
  }
  let restored = { selectedModuleId: null, activeSessionId: null };
  if (draftResult.status === "fulfilled") {
    const payload = unwrapDraft(draftResult.value);
    restored = applyDraftPayload(payload);
  } else {
    setDraftStatus("草稿服务暂不可用", "error");
  }

  let selectedId = restored.selectedModuleId;
  const hasSelected = state.modules.some(
    (module) => String(module.id ?? module.module_id) === String(selectedId)
  );
  if (!hasSelected) selectedId = state.modules[0] ? state.modules[0].id ?? state.modules[0].module_id : null;
  state.selectedModuleId = selectedId;
  const module = selectedModule();
  if (module) state.builder.ruleset = normalizeRuleset(module.ruleset);

  state.draft.loaded = true;
  state.draft.suppress = false;
  renderLobbyLists();
  renderBuilder();
  updateTopbarContext();
  C.syncModelPill();
  setInspectorTab("clues");
  applyMobilePane("story");

  if (restored.activeSessionId) {
    try {
      await openSession(restored.activeSessionId, { silent: true });
    } catch {
      /* openSession already surfaces its own errors */
    }
  }

  ensureCatalog("coc7e");
  ensureCatalog("dnd5e");

  api
    .health()
    .then((health) => {
      state.healthOk = health?.status === "ok";
      if (!state.healthOk) toast("健康检查未通过，部分功能可能不可用。", "amber", "服务器状态");
    })
    .catch(() => {
      state.healthOk = false;
      toast("无法连接后端 /healthz，请确认 FastAPI 已启动。", "crimson", "离线");
    });

  if (state.draft.timer) {
    window.clearTimeout(state.draft.timer);
    state.draft.timer = null;
  }
  await flushDraft();
  if (state.view === "lobby") setDraftStatus("草稿已自动保存", "saved");
}

let initialized = false;

async function init() {
  if (initialized) return;
  initialized = true;
  bindEvents();
  C.syncModelPill();
  try {
    await loadInitialData();
  } catch (error) {
    toastError(error, "初始化失败");
    renderLobbyLists();
    renderBuilder();
  }
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", init, { once: true });
} else {
  init();
}
