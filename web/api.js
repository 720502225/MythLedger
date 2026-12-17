/**
 * MythLedger API client — zero-build ES module.
 *
 * Security: the LLM API key lives ONLY in browser localStorage and is sent
 * ONLY through the X-LLM-API-Key request header. It is never placed in a URL,
 * JSON body, log or server-persisted field.
 */

export const API_BASE = "/api/v1";
export const HEALTH_URL = "/healthz";
export const SSE_ACCEPT = "text/event-stream";

export const MODEL_STORAGE_KEYS = Object.freeze({
  mode: "mythledger_llm_mode",
  base_url: "mythledger_llm_base_url",
  model: "mythledger_llm_model",
  referee_model: "mythledger_llm_referee_model",
  api_key: "mythledger_llm_api_key",
});

export const DEEPSEEK_PRESET = Object.freeze({
  base_url: "https://api.deepseek.com/v1",
  model: "deepseek-chat",
});

const DEFAULT_MODEL_CONFIG = Object.freeze({
  mode: "mock",
  base_url: "https://api.deepseek.com/v1",
  model: "deepseek-chat",
  referee_model: "",
  api_key: "",
});

/** Canonical short SSE names; all documented spec aliases fold into these. */
export const SSE_ALIAS_MAP = Object.freeze({
  stage_status: "stage",
  dice_roll: "dice",
  narration_delta: "token",
  companion_speak: "companion",
  action_cards: "actions",
  turn_complete: "done",
  session_state: "state_patch",
  state: "state_patch",
  session_patch: "state_patch",
});

export function normalizeEventName(name) {
  const raw = String(name || "").trim();
  if (!raw) return "message";
  return SSE_ALIAS_MAP[raw] || raw;
}

/* ------------------------------------------------------------------ */
/* Local storage (tolerant of privacy modes)                           */
/* ------------------------------------------------------------------ */

function readStorage(key, fallback = "") {
  try {
    const value = window.localStorage.getItem(key);
    return value === null ? fallback : value;
  } catch {
    return fallback;
  }
}

function writeStorage(key, value) {
  try {
    if (value === null || value === undefined || value === "") {
      window.localStorage.removeItem(key);
    } else {
      window.localStorage.setItem(key, String(value));
    }
    return true;
  } catch {
    return false;
  }
}

/** The persisted configuration (mode may be "real" even without a key). */
export function getModelConfig() {
  const mode = readStorage(MODEL_STORAGE_KEYS.mode, DEFAULT_MODEL_CONFIG.mode);
  return {
    mode: mode === "real" ? "real" : "mock",
    base_url: readStorage(MODEL_STORAGE_KEYS.base_url, DEFAULT_MODEL_CONFIG.base_url),
    model: readStorage(MODEL_STORAGE_KEYS.model, DEFAULT_MODEL_CONFIG.model),
    referee_model: readStorage(MODEL_STORAGE_KEYS.referee_model, ""),
    api_key: readStorage(MODEL_STORAGE_KEYS.api_key, ""),
  };
}

/** Persist model settings. Empty Referee model means "reuse the main model". */
export function saveModelConfig(config = {}) {
  const merged = { ...getModelConfig(), ...config };
  const next = {
    mode: merged.mode === "real" ? "real" : "mock",
    base_url: String(merged.base_url || "").trim(),
    model: String(merged.model || "").trim(),
    referee_model: String(merged.referee_model || "").trim(),
    api_key: String(merged.api_key || "").trim(),
  };
  writeStorage(MODEL_STORAGE_KEYS.mode, next.mode);
  writeStorage(MODEL_STORAGE_KEYS.base_url, next.base_url);
  writeStorage(MODEL_STORAGE_KEYS.model, next.model);
  writeStorage(MODEL_STORAGE_KEYS.referee_model, next.referee_model);
  writeStorage(MODEL_STORAGE_KEYS.api_key, next.api_key);
  return next;
}

/** Real LLM traffic is only possible with an explicit key in the browser. */
export function effectiveModelMode(config = getModelConfig()) {
  return config.mode === "real" && Boolean(config.api_key) ? "real" : "mock";
}

/** UI status for the topbar model pill. */
export function modelStatus(config = getModelConfig()) {
  const connected = effectiveModelMode(config) === "real";
  if (!connected) {
    return {
      connected: false,
      mode: "mock",
      label: "离线演示模式（点此填 Key）",
      detail: "Mock 模式免费，无需 API Key",
    };
  }
  const modelName = config.model || "DeepSeek";
  const isDeepSeek = /deepseek/i.test(modelName);
  return {
    connected: true,
    mode: "real",
    label: `${isDeepSeek ? "DeepSeek" : modelName} 已连接`,
    detail: modelName,
  };
}

/** Headers carrying the per-request model configuration. */
export function buildModelHeaders(extraHeaders = {}, config = getModelConfig()) {
  const headers = { ...extraHeaders };
  if (effectiveModelMode(config) === "mock") {
    headers["X-LLM-Mode"] = "mock";
    return headers;
  }
  headers["X-LLM-Mode"] = "real";
  if (config.base_url) headers["X-LLM-Base-URL"] = config.base_url;
  if (config.model) headers["X-LLM-Model"] = config.model;
  if (config.referee_model) headers["X-LLM-Referee-Model"] = config.referee_model;
  if (config.api_key) headers["X-LLM-API-Key"] = config.api_key;
  return headers;
}

/** Body-level llm_override mirror for the read-only Ask-KP endpoint. */
export function buildAskKpOverride(config = getModelConfig()) {
  const mode = effectiveModelMode(config);
  return {
    mode,
    base_url: config.base_url || "",
    model: config.model || "",
    referee_model: config.referee_model || "",
    api_key: mode === "real" ? config.api_key || "" : "",
  };
}

/* ------------------------------------------------------------------ */
/* UUID / errors / base fetch                                          */
/* ------------------------------------------------------------------ */

/** RFC4122 v4 UUID with a graceful fallback for older WebViews. */
export function uuid() {
  try {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
      return crypto.randomUUID();
    }
  } catch {
    /* fall through */
  }
  const bytes = new Uint8Array(16);
  try {
    if (typeof crypto !== "undefined" && crypto.getRandomValues) {
      crypto.getRandomValues(bytes);
    } else {
      for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
    }
  } catch {
    for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
  }
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0"));
  return `${hex.slice(0, 4).join("")}-${hex.slice(4, 6).join("")}-${hex.slice(6, 8).join("")}-${hex.slice(8, 10).join("")}-${hex.slice(10, 16).join("")}`;
}

export class ApiError extends Error {
  constructor(message, { status = 0, code = "", payload = null, retryable = false } = {}) {
    super(message || "请求失败");
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.payload = payload;
    this.retryable = retryable;
  }

  get isNetworkError() {
    return this.status === 0;
  }

  get pendingReaction() {
    if (!this.payload || typeof this.payload !== "object") return null;
    if (this.payload.pending) return this.payload.pending;
    const detail = this.payload.detail;
    if (detail && typeof detail === "object" && detail.pending) return detail.pending;
    return null;
  }
}

function errorMessageFromPayload(payload, fallback) {
  if (payload == null) return fallback || "请求失败";
  if (typeof payload === "string") return payload || fallback;
  if (typeof payload === "object") {
    if (typeof payload.error === "string" && payload.error) return payload.error;
    if (typeof payload.message === "string" && payload.message) return payload.message;
    const detail = payload.detail;
    if (typeof detail === "string" && detail) return detail;
    if (Array.isArray(detail)) {
      const parts = detail
        .map((item) => (item && typeof item === "object" ? item.msg || item.message || "" : String(item)))
        .filter(Boolean);
      if (parts.length) return parts.join("；");
    }
    if (detail && typeof detail === "object") {
      if (typeof detail.message === "string") return detail.message;
      try {
        return JSON.stringify(detail);
      } catch {
        /* ignore */
      }
    }
  }
  return fallback || "请求失败";
}

async function readResponseBody(response) {
  let text = "";
  try {
    text = await response.text();
  } catch {
    return null;
  }
  if (!text) return null;
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("json") || text.trim().startsWith("{") || text.trim().startsWith("[")) {
    try {
      return JSON.parse(text);
    } catch {
      return text;
    }
  }
  return text;
}

async function errorFromResponse(response) {
  const payload = await readResponseBody(response);
  const code =
    (payload && typeof payload === "object" && (payload.code || (payload.detail && payload.detail.code))) || "";
  const message = errorMessageFromPayload(payload, response.statusText || `HTTP ${response.status}`);
  return new ApiError(message, {
    status: response.status,
    code: String(code || ""),
    payload,
    retryable: response.status === 429 || response.status >= 500,
  });
}

function resolveUrl(path) {
  const raw = String(path || "");
  if (/^https?:\/\//i.test(raw) || raw.startsWith("//")) return raw;
  if (raw.startsWith("/api/") || raw === "/healthz") return raw;
  return `${API_BASE}${raw.startsWith("/") ? raw : `/${raw}`}`;
}

/**
 * Central JSON fetch with model headers and normalized errors.
 * Returns parsed JSON (or text for non-JSON responses).
 */
export async function apiFetch(path, options = {}) {
  const {
    method = "GET",
    json,
    body,
    headers = {},
    signal,
    credentials = "same-origin",
    cache = "no-store",
    modelConfig,
  } = options;

  const finalHeaders = buildModelHeaders({ Accept: "application/json", ...headers }, modelConfig || getModelConfig());
  let finalBody = body;
  if (json !== undefined) {
    finalHeaders["Content-Type"] = "application/json";
    finalBody = JSON.stringify(json);
  }

  let response;
  try {
    response = await fetch(resolveUrl(path), {
      method,
      headers: finalHeaders,
      body: finalBody,
      credentials,
      signal,
      cache,
    });
  } catch (error) {
    if (error && error.name === "AbortError") throw error;
    throw new ApiError("无法连接 MythLedger 服务器，请确认后端正在运行。", {
      status: 0,
      code: "network_error",
      retryable: true,
    });
  }

  if (!response.ok) throw await errorFromResponse(response);
  if (response.status === 204) return null;
  return readResponseBody(response);
}

/* ------------------------------------------------------------------ */
/* SSE parser                                                          */
/* ------------------------------------------------------------------ */

/**
 * Parse an SSE ReadableStream. Handles `event:`, `data:` (multi-line) and
 * `id:` fields, `[DONE]`, comments, CRLF and the canonical + alias names.
 */
export async function consumeSSE(response, onEvent, { signal } = {}) {
  if (!response || !response.body) {
    throw new ApiError("服务器未返回可读取的事件流。", { status: 0, code: "empty_stream" });
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let lastCanonicalName = null;
  let lastCanonicalRaw = null;

  const dispatch = (block) => {
    if (!block || !block.trim()) return;
    let eventName = "message";
    let id = null;
    const dataLines = [];
    for (const line of block.split(/\r?\n/)) {
      if (!line || line.startsWith(":")) continue;
      const colon = line.indexOf(":");
      const field = colon === -1 ? line : line.slice(0, colon);
      let value = colon === -1 ? "" : line.slice(colon + 1);
      if (value.startsWith(" ")) value = value.slice(1);
      if (field === "event") eventName = value.trim();
      else if (field === "data") dataLines.push(value);
      else if (field === "id") id = value.trim();
    }
    const dataText = dataLines.join("\n");
    if (dataText === "[DONE]") {
      if (typeof onEvent === "function") onEvent({ event: "done", originalEvent: eventName, data: {}, id, raw: dataText });
      return;
    }
    if (!dataText && eventName === "message") return;
    const canonicalName = normalizeEventName(eventName);
    const isAlias = Object.prototype.hasOwnProperty.call(SSE_ALIAS_MAP, eventName);
    // The server emits canonical + alias frames for the same event; consume
    // each logical event once while still accepting alias-only streams.
    if (isAlias && canonicalName === lastCanonicalName && dataText === lastCanonicalRaw) return;
    lastCanonicalName = canonicalName;
    lastCanonicalRaw = dataText;
    let data = dataText;
    if (dataText) {
      try {
        data = JSON.parse(dataText);
      } catch {
        data = dataText;
      }
    }
    if (typeof onEvent === "function") {
      onEvent({ event: canonicalName, originalEvent: eventName, data, id, raw: dataText });
    }
  };

  try {
    for (;;) {
      if (signal && signal.aborted) {
        try {
          await reader.cancel();
        } catch {
          /* ignore */
        }
        break;
      }
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      for (;;) {
        const match = buffer.match(/\r?\n\r?\n/);
        if (!match || match.index === undefined) break;
        const block = buffer.slice(0, match.index);
        buffer = buffer.slice(match.index + match[0].length);
        dispatch(block);
      }
    }
    buffer += decoder.decode();
    if (buffer.trim()) dispatch(buffer);
  } catch (error) {
    if (error && (error.name === "AbortError" || (signal && signal.aborted))) {
      throw error.name === "AbortError" ? error : new DOMException("Aborted", "AbortError");
    }
    throw new ApiError("剧情流意外中断，请重试本回合。", { status: 0, code: "stream_error", payload: error });
  } finally {
    try {
      reader.releaseLock();
    } catch {
      /* ignore */
    }
  }
}

/** POST an SSE turn. Falls back transparently to a buffered JSON response. */
async function postStream(path, payload, { onEvent, signal, headers = {} } = {}) {
  const finalHeaders = buildModelHeaders(
    { Accept: SSE_ACCEPT, "Content-Type": "application/json", ...headers },
    getModelConfig()
  );
  let response;
  try {
    response = await fetch(resolveUrl(path), {
      method: "POST",
      headers: finalHeaders,
      body: JSON.stringify(payload && typeof payload === "object" ? payload : {}),
      credentials: "same-origin",
      signal,
      cache: "no-store",
    });
  } catch (error) {
    if (error && error.name === "AbortError") throw error;
    throw new ApiError("无法连接 MythLedger 服务器，请检查后端是否运行。", {
      status: 0,
      code: "network_error",
      retryable: true,
    });
  }

  if (!response.ok) throw await errorFromResponse(response);
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("text/event-stream")) {
    await consumeSSE(response, onEvent, { signal });
    return { streamed: true };
  }
  const data = await readResponseBody(response);
  if (typeof onEvent === "function") {
    const eventName = normalizeEventName(
      (data && typeof data === "object" && (data.event || data.type)) || "done"
    );
    onEvent({ event: eventName, originalEvent: "json", data, id: null, raw: "" });
  }
  return { streamed: false, json: data };
}

const enc = (value) => encodeURIComponent(String(value ?? ""));

export const api = {
  /* Health */
  health() {
    return apiFetch(HEALTH_URL);
  },

  /* LLM (key travels ONLY as X-LLM-API-Key) */
  testLLM(overrides = {}) {
    const config = { ...getModelConfig(), ...overrides };
    const body = {
      base_url: config.base_url,
      model: config.model,
    };
    if (config.referee_model) body.referee_model = config.referee_model;
    return apiFetch("/llm/test", {
      method: "POST",
      json: body,
      modelConfig: config,
    });
  },

  /* Rules */
  getCatalog(ruleset) {
    return apiFetch(`/rules/${enc(ruleset)}/catalog`);
  },

  getRulesCatalog(ruleset) {
    return apiFetch(`/rules/catalog?ruleset=${enc(ruleset)}`);
  },

  searchRules(ruleset, query, { category = "all", limit = 20 } = {}) {
    const params = [];
    const rs = String(ruleset ?? "").trim();
    const q = String(query ?? "").trim();
    if (rs && rs !== "all") params.push(`ruleset=${enc(rs)}`);
    if (q) params.push(`q=${enc(q)}`);
    params.push(`category=${enc(category || "all")}`);
    params.push(`limit=${enc(limit)}`);
    return apiFetch(`/rules/search?${params.join("&")}`);
  },

  derive(ruleset, payload) {
    return apiFetch(`/rules/${enc(ruleset)}/derive`, { method: "POST", json: payload });
  },

  /* Rulebook library */
  listRulebooks() {
    return apiFetch("/rulebooks");
  },

  async importRulebook(formDataOrOptions = {}) {
    let form;
    const looksLikeFormData =
      typeof FormData !== "undefined" &&
      (formDataOrOptions instanceof FormData ||
        (formDataOrOptions &&
          typeof formDataOrOptions.get === "function" &&
          typeof formDataOrOptions.append === "function"));
    if (looksLikeFormData) {
      form = formDataOrOptions;
      if (!form.get("file")) {
        throw new ApiError("请先选择 .pdf / .md / .txt 规则书文件。", { code: "missing_file" });
      }
    } else {
      const { file, ruleset = "coc7e", title = "" } = formDataOrOptions || {};
      if (!file) {
        throw new ApiError("请先选择 .pdf / .md / .txt 规则书文件。", { code: "missing_file" });
      }
      form = new FormData();
      form.append("file", file, file.name || "rulebook.pdf");
      form.append("ruleset", String(ruleset || "coc7e"));
      if (title && String(title).trim()) form.append("title", String(title).trim());
    }
    return apiFetch("/rulebooks/import", { method: "POST", body: form });
  },

  deleteRulebook(rulebookId) {
    const id = String(rulebookId ?? "").trim();
    if (!id) {
      return Promise.reject(new ApiError("缺少规则书 ID，无法删除。", { code: "missing_rulebook_id" }));
    }
    return apiFetch(`/rulebooks/${enc(id)}`, { method: "DELETE" });
  },

  /* Modules */
  getModules() {
    return apiFetch("/modules");
  },

  async importModule({ file, ruleset = "coc7e", title = "" } = {}) {
    if (!file) throw new ApiError("请先选择 .md / .txt / .pdf 模组文件。", { code: "missing_file" });
    const form = new FormData();
    form.append("file", file, file.name || "module.md");
    form.append("ruleset", ruleset);
    if (title && String(title).trim()) form.append("title", String(title).trim());
    return apiFetch("/modules/import", { method: "POST", body: form });
  },

  deleteModule(moduleId) {
    const id = String(moduleId ?? "").trim();
    if (!id) return Promise.reject(new ApiError("缺少模组 ID。", { code: "missing_module_id" }));
    return apiFetch(`/modules/${enc(id)}`, { method: "DELETE" });
  },

  /* Drafts */
  getDraft(draftId = "default") {
    return apiFetch(`/drafts/${enc(draftId)}`);
  },

  putDraft(draftId, payload) {
    return apiFetch(`/drafts/${enc(draftId)}`, {
      method: "PUT",
      json: { payload: payload && typeof payload === "object" ? payload : {} },
    });
  },

  /* Character vault */
  getVault() {
    return apiFetch("/vault");
  },

  saveVault(payload) {
    return apiFetch("/vault", { method: "POST", json: payload || {} });
  },

  deleteVaultEntry(characterId) {
    const id = String(characterId ?? "").trim();
    if (!id) return Promise.reject(new ApiError("缺少角色档案 ID。", { code: "missing_vault_id" }));
    return apiFetch(`/vault/${enc(id)}`, { method: "DELETE" });
  },

  /* Sessions */
  listSessions(limit = 20) {
    return apiFetch(`/sessions?limit=${enc(limit)}`);
  },

  createSession(payload) {
    return apiFetch("/sessions", { method: "POST", json: payload });
  },

  getSession(sessionId) {
    return apiFetch(`/sessions/${enc(sessionId)}`);
  },

  updateSessionSettings(sessionId, settings = {}) {
    const id = String(sessionId ?? "").trim();
    if (!id) return Promise.reject(new ApiError("缺少存档 ID。", { code: "missing_session_id" }));
    return apiFetch(`/sessions/${enc(id)}/settings`, {
      method: "PATCH",
      json: settings && typeof settings === "object" ? settings : {},
    });
  },

  deleteSession(sessionId) {
    const id = String(sessionId ?? "").trim();
    if (!id) return Promise.reject(new ApiError("缺少存档 ID。", { code: "missing_session_id" }));
    return apiFetch(`/sessions/${enc(id)}`, { method: "DELETE" });
  },

  restSession(sessionId, kind = "short", extra = {}) {
    return apiFetch(`/sessions/${enc(sessionId)}/rest`, {
      method: "POST",
      json: { kind: kind === "long" ? "long" : "short", ...(extra || {}) },
    });
  },

  streamTurn(sessionId, payload, options = {}) {
    return postStream(`/sessions/${enc(sessionId)}/turns`, payload, options);
  },

  /** Explicit buffered JSON fallback (Accept: application/json). */
  sendTurnJSON(sessionId, payload, options = {}) {
    return apiFetch(`/sessions/${enc(sessionId)}/turns`, {
      method: "POST",
      json: payload,
      headers: { Accept: "application/json" },
      signal: options.signal,
    });
  },

  sendSquadChat(sessionId, message, options = {}) {
    const id = String(sessionId ?? "").trim();
    if (!id) {
      return Promise.reject(new ApiError("缺少存档 ID，无法小队沟通。", { code: "missing_session_id" }));
    }
    return apiFetch(`/sessions/${enc(id)}/squad-chat`, {
      method: "POST",
      json: {
        message: String(message ?? ""),
        llm_override: options.llm_override || buildAskKpOverride(),
      },
      signal: options.signal,
    });
  },

  streamCompanionTurn(sessionId, payload = {}, options = {}) {
    const id = String(sessionId ?? "").trim();
    if (!id) {
      return Promise.reject(new ApiError("缺少存档 ID，无法推进队友回合。", { code: "missing_session_id" }));
    }
    return postStream(`/sessions/${enc(id)}/companion-turn`, payload, options);
  },

  sendCompanionTurnJSON(sessionId, payload = {}, options = {}) {
    const id = String(sessionId ?? "").trim();
    if (!id) {
      return Promise.reject(new ApiError("缺少存档 ID，无法推进队友回合。", { code: "missing_session_id" }));
    }
    return apiFetch(`/sessions/${enc(id)}/companion-turn`, {
      method: "POST",
      json: { stream: false, ...(payload || {}) },
      headers: { Accept: "application/json" },
      signal: options.signal,
    });
  },

  resolveReaction(sessionId, payload, options = {}) {
    return postStream(`/sessions/${enc(sessionId)}/reaction`, payload, options);
  },

  /** Read-only out-of-character question to the KP (never mutates state). */
  askKP(sessionId, question, options = {}) {
    const id = String(sessionId ?? "").trim();
    if (!id) {
      return Promise.reject(new ApiError("缺少存档 ID，无法场外提问。", { code: "missing_session_id" }));
    }
    const text = String(question ?? "").trim();
    if (!text) {
      return Promise.reject(new ApiError("请先输入要问 KP 的问题。", { code: "empty_question" }));
    }
    const payload = {
      question: text,
      llm_override: options.llm_override || buildAskKpOverride(),
    };
    return apiFetch(`/sessions/${enc(id)}/ask-kp`, {
      method: "POST",
      json: payload,
      signal: options.signal,
    });
  },

  forkSession(sessionId, fromTurn) {
    return apiFetch(`/sessions/${enc(sessionId)}/fork`, {
      method: "POST",
      json: { from_turn: Number(fromTurn) },
    });
  },

  searchHistory(sessionId, query, limit = 5) {
    return apiFetch(`/sessions/${enc(sessionId)}/history/search?q=${enc(query)}&limit=${enc(limit)}`);
  },

  endSession(sessionId, payload = {}) {
    return apiFetch(`/sessions/${enc(sessionId)}/end`, { method: "POST", json: payload });
  },

  getDebrief(sessionId) {
    return apiFetch(`/sessions/${enc(sessionId)}/debrief`);
  },
};

/* Friendly short aliases used by app.js and external embedders. */
api.llmTest = api.testLLM;
api.catalog = api.getCatalog;
api.rulesCatalog = api.getRulesCatalog;
api.searchRules = api.searchRules;
api.deriveStats = api.derive;
api.modules = api.getModules;
api.import = api.importModule;
api.rulebooks = { list: api.listRulebooks, import: api.importRulebook, delete: api.deleteRulebook };
api.drafts = { get: api.getDraft, put: api.putDraft };
api.vault = { list: api.getVault, save: api.saveVault, delete: api.deleteVaultEntry };
api.sessions = {
  list: api.listSessions,
  create: api.createSession,
  get: api.getSession,
  settings: api.updateSessionSettings,
  delete: api.deleteSession,
  rest: api.restSession,
};
api.rest = api.restSession;
api.turnStream = api.streamTurn;
api.turnJSON = api.sendTurnJSON;
api.squadChat = api.sendSquadChat;
api.companionTurn = api.streamCompanionTurn;
api.companionTurnJSON = api.sendCompanionTurnJSON;
api.reaction = api.resolveReaction;
api.askKp = api.askKP;
api.fork = api.forkSession;
api.history = api.searchHistory;
api.end = api.endSession;
api.debrief = api.getDebrief;

/* Standalone named exports for embedders that prefer tree-shakeable calls. */
export function listRulebooks() {
  return api.listRulebooks();
}

export function importRulebook(formDataOrOptions) {
  return api.importRulebook(formDataOrOptions);
}

export function deleteRulebook(rulebookId) {
  return api.deleteRulebook(rulebookId);
}

export function getRulesCatalog(ruleset) {
  return api.getRulesCatalog(ruleset);
}

export function searchRules(ruleset, query, options) {
  return api.searchRules(ruleset, query, options);
}

export default api;
