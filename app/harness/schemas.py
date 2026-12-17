"""Shared, serializable DTOs for the MythLedger 4-stage harness.

Every model here is Pydantic v2 and supports ``model_dump(mode="json")``.
The canonical cross-worker contract lives in ``/tmp/mythledger_contract.md``.
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

try:  # Worker 2 owns app.rules.models
    from app.rules.models import ActionOp, AtomicOp
except Exception:  # pragma: no cover - import-order resilience during parallel build

    class AtomicOp(BaseModel):  # type: ignore[no-redef]
        model_config = ConfigDict(extra="allow")
        op: str = "roll_check"
        actor_id: str = "player"
        target_id: str | None = None
        params: dict[str, Any] = Field(default_factory=dict)

    ActionOp = AtomicOp  # type: ignore[assignment,misc]


# ---------------------------------------------------------------------------
# Referee
# ---------------------------------------------------------------------------
class RefereePlan(BaseModel):
    """Exact Stage-1 Referee output contract (SPEC_HARNESS §1)."""

    model_config = ConfigDict(extra="ignore")

    ruling_tier: Literal["auto_succeed", "reject_overreach", "require_check", "hidden_check"]
    ruling_reason: str = ""
    acting_entity_id: Literal["player", "companion"] = "player"
    reject_message: str | None = None
    proposed_ops: list[ActionOp] = Field(default_factory=list)
    companion_should_speak: bool = False
    companion_trigger_reason: str = ""
    in_game_minutes_elapsed: int = Field(ge=0, le=120, default=5)
    cold_history_query: str | None = None
    gm_guidance: str = ""
    is_ooc: bool = False


# Canonical alias required by the contract.
RefereeProposal = RefereePlan


class GMStoryResponse(BaseModel):
    """Stage-4 GM Story + State Change Proposal contract."""

    model_config = ConfigDict(extra="ignore")

    narration: str = ""
    state_ops: list[Any] = Field(default_factory=list)
    memory_note: str | None = None
    is_ooc: bool = False
    handoff_line: str | None = None


# Alias kept for callers that prefer the "plan" naming.
GMStoryPlan = GMStoryResponse


# ---------------------------------------------------------------------------
# Turn / companion / director DTOs
# ---------------------------------------------------------------------------
class TurnOutcome(BaseModel):
    model_config = ConfigDict(extra="ignore")

    turn_number: int = 0
    acting_entity_id: str = "player"
    player_input: str = ""
    ruling_tier: str = "auto_succeed"
    ruling_reason: str = ""
    reject_message: str | None = None
    proposed_ops: list[dict[str, Any]] = Field(default_factory=list)
    ops: list[dict[str, Any]] = Field(default_factory=list)
    op_results: list[dict[str, Any]] = Field(default_factory=list)
    dice_rolls: list[dict[str, Any]] = Field(default_factory=list)
    state_delta: dict[str, Any] = Field(default_factory=dict)
    descriptions: list[str] = Field(default_factory=list)
    success: bool | None = None
    failed_check: bool = False
    critical_failure: bool = False
    fumble: bool = False
    escalated: bool = False
    skill: str | None = None
    pushed: bool = False
    clue_unlocked: list[str] = Field(default_factory=list)
    clock_delta: int = 0
    in_game_minutes_elapsed: int = 5
    companion_stats: dict[str, Any] = Field(default_factory=dict)
    gm_guidance: str = ""
    is_ooc: bool = False
    rollback_retries: int = 0
    gm_ops: list[dict[str, Any]] = Field(default_factory=list)


class CompanionResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    public_speech: str = ""
    private_monologue: str = ""
    companion_id: str = "companion"
    name: str = ""
    ho_trigger: bool = False
    trust_delta: int = 0
    should_speak: bool = True


class ActionCard(BaseModel):
    model_config = ConfigDict(extra="ignore")

    label: str
    action_text: str
    skill_name: str | None = None
    success_chance_pct: int | None = None
    actor: Literal["player", "companion"] = "player"


class ValidationIssue(BaseModel):
    model_config = ConfigDict(extra="ignore")

    code: str = "invalid"
    message: str = ""
    op_index: int | None = None
    severity: str = "error"

    @classmethod
    def from_any(cls, item: Any) -> ValidationIssue:
        if isinstance(item, cls):
            return item
        if isinstance(item, dict):
            return cls(
                code=str(item.get("code") or "invalid"),
                message=str(item.get("message") or item.get("msg") or ""),
                op_index=item.get("op_index"),
                severity=str(item.get("severity") or "error"),
            )
        return cls(code="invalid", message=str(item))


class DryRunReport(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ok: bool = True
    errors: list[ValidationIssue] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @classmethod
    def from_any(cls, report: Any) -> DryRunReport:
        if report is None:
            return cls(ok=True)
        if isinstance(report, cls):
            return report
        if isinstance(report, dict):
            return cls(
                ok=bool(report.get("ok", not report.get("errors"))),
                errors=[ValidationIssue.from_any(e) for e in report.get("errors") or []],
                warnings=[str(w) for w in report.get("warnings") or []],
            )
        errors = [ValidationIssue.from_any(e) for e in (getattr(report, "errors", None) or [])]
        warnings = [str(w) for w in (getattr(report, "warnings", None) or [])]
        return cls(ok=bool(getattr(report, "ok", not errors)), errors=errors, warnings=warnings)

    def as_prompt(self) -> str:
        if not self.errors:
            return "No validation errors."
        return "\n".join(
            f"- op[{e.op_index}] {e.code}: {e.message}" for e in self.errors
        )


class EndGameReport(BaseModel):
    model_config = ConfigDict(extra="ignore")

    session_id: str = ""
    module_id: str = ""
    module_title: str = ""
    ending_id: str | None = None
    ending_kind: str = "normal_end"
    ending_title: str = ""
    ending_summary: str = ""
    gm_truth: str = ""
    companion_ho_reveal: dict[str, Any] = Field(default_factory=dict)
    companion_monologues: list[dict[str, Any]] = Field(default_factory=list)
    highlight_events: list[dict[str, Any]] = Field(default_factory=list)
    chronicle_markdown: str = ""
    rplgen_script: str = ""
    growth: dict[str, Any] = Field(default_factory=dict)
    turn_count: int = 0
    status: str = "ended"


# ---------------------------------------------------------------------------
# Small shared helpers (JSON conversion + module/sheet access)
# ---------------------------------------------------------------------------
def as_dict(obj: Any) -> dict[str, Any]:
    """Convert Pydantic models, ORM-ish objects or dicts to plain JSON dicts."""
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    dump = getattr(obj, "model_dump", None)
    if callable(dump):
        try:
            return dump(mode="json")
        except Exception:
            try:
                return dump()
            except Exception:
                return {}
    if hasattr(obj, "__dict__"):
        return {k: v for k, v in vars(obj).items() if not k.startswith("_")}
    return {}


def get_field(obj: Any, *names: str, default: Any = None) -> Any:
    """Read a field from a dict or an ORM/model object across naming variants."""
    for name in names:
        if isinstance(obj, dict) and name in obj:
            return obj[name]
        if hasattr(obj, name):
            value = getattr(obj, name)
            if value is not None:
                return value
    return default


def module_rooms(module: Any) -> list[dict[str, Any]]:
    rooms = get_field(module, "rooms", default=[]) or []
    return [as_dict(r) for r in rooms]


def module_clues(module: Any) -> list[dict[str, Any]]:
    clues = get_field(module, "clues", default=[]) or []
    return [as_dict(c) for c in clues]


def module_npcs(module: Any) -> list[dict[str, Any]]:
    npcs = get_field(module, "npcs", default=[]) or []
    return [as_dict(n) for n in npcs]


def module_clocks(module: Any) -> list[dict[str, Any]]:
    clocks = get_field(module, "clocks", default=[]) or []
    return [as_dict(c) for c in clocks]


def module_companion(module: Any) -> dict[str, Any]:
    return as_dict(get_field(module, "companion_template", default=None)) or {}


def module_endings(module: Any) -> list[dict[str, Any]]:
    endings = get_field(module, "endings", default=[]) or []
    return [as_dict(e) for e in endings]


def room_by_id(module: Any, room_id: str | None) -> dict[str, Any]:
    for room in module_rooms(module):
        if room.get("room_id") == room_id:
            return room
    return {}


def clue_by_id(module: Any, clue_id: str) -> dict[str, Any]:
    for clue in module_clues(module):
        if clue.get("clue_id") == clue_id:
            return clue
    return {}


# Multilingual skill aliases used for deterministic action-card probabilities.
SKILL_ALIASES: list[tuple[str, ...]] = [
    ("侦查", "侦察", "perception", "notice"),
    ("图书馆使用", "图书馆", "library use", "library", "investigation", "调查"),
    ("心理学", "psychology", "insight", "洞察"),
    ("话术", "persuasion", "说服", "交涉"),
    ("魅惑", "charm", "魅力"),
    ("威吓", "intimidation", "恐吓"),
    ("聆听", "listen", "hearing"),
    ("撬锁", "lockpick", "lockpicking", "locksmith", "sleight of hand", "巧手"),
    ("格斗", "fighting", "melee", "brawl", "近战"),
    ("射击", "firearms", "archery", "ranged", "远程"),
    ("闪避", "dodge", "acrobatics", "敏捷", "dexterity"),
    ("潜行", "stealth", "隐匿"),
    ("急救", "first aid", "medicine", "医疗"),
    ("力量", "strength", "athletics", "运动", "str"),
    ("神秘学", "occult", "arcana", "奥秘", "arcane"),
    ("历史", "history"),
    ("自然", "nature"),
    ("宗教", "religion"),
    ("生存", "survival"),
    ("表演", "performance", "演唱"),
    ("欺瞒", "deception", "欺骗"),
]


def skill_value(skills: Any, *candidates: str) -> int | None:
    """Look up a numeric skill/ability value with Chinese/English aliases."""
    if not isinstance(skills, dict):
        return None
    folded = {str(k).strip().casefold(): v for k, v in skills.items()}
    for cand in candidates:
        if cand is None:
            continue
        key = str(cand).strip().casefold()
        value = folded.get(key)
        if isinstance(value, (int, float)):
            return int(value)
    for cand in candidates:
        if cand is None:
            continue
        key = str(cand).strip().casefold()
        for group in SKILL_ALIASES:
            if key in {g.casefold() for g in group}:
                for alias in group:
                    value = folded.get(alias.casefold())
                    if isinstance(value, (int, float)):
                        return int(value)
    return None


def clamp_int(value: Any, low: int, high: int, default: int = 0) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def state_dynamic_rooms(state: Any) -> dict[str, dict[str, Any]]:
    """Return open-world dynamic rooms registered on a state object/dict."""

    state_d = as_dict(state)
    raw: Any = None
    if hasattr(state, "dynamic_rooms"):
        raw = getattr(state, "dynamic_rooms", None)
    if not raw:
        raw = state_d.get("dynamic_rooms")
    if not raw:
        flags = state_d.get("flags") or {}
        if isinstance(flags, dict):
            raw = flags.get("dynamic_rooms") or flags.get("_dynamic_rooms")
    if isinstance(raw, dict):
        result: dict[str, dict[str, Any]] = {}
        for key, value in raw.items():
            data = as_dict(value) if not isinstance(value, dict) else dict(value)
            room_id = str(data.get("room_id") or key or "")
            if room_id:
                data.setdefault("room_id", room_id)
                result[room_id] = data
        return result
    if isinstance(raw, list):
        result = {}
        for value in raw:
            data = as_dict(value) if not isinstance(value, dict) else dict(value)
            room_id = str(data.get("room_id") or "")
            if room_id:
                result[room_id] = data
        return result
    return {}


def resolve_room_spec(module: Any, state: Any, room_id: str | None) -> dict[str, Any]:
    """Resolve a room from authored module rooms or dynamic/open-world rooms."""

    module_d = as_dict(module)
    state_d = as_dict(state)
    rid = str(room_id or state_d.get("current_room_id") or "")
    spec = room_by_id(module_d, rid)
    if spec:
        return spec
    dynamic = state_dynamic_rooms(state)
    if rid and rid in dynamic:
        data = dict(dynamic[rid])
        if not data.get("name"):
            data["name"] = rid
        if not isinstance(data.get("exits"), list):
            data["exits"] = []
        if not isinstance(data.get("objects"), list):
            data["objects"] = []
        return data
    flags = state_d.get("flags") or {}
    if rid and isinstance(flags, dict):
        name = flags.get("room_name") or flags.get("current_room_name")
        if name:
            return {
                "room_id": rid,
                "name": str(name),
                "description": str(
                    flags.get("room_description")
                    or flags.get("current_room_description")
                    or ""
                ),
                "exits": flags.get("room_exits") or [],
                "objects": [],
            }
    return {}


__all__ = [
    "ActionCard",
    "ActionOp",
    "AtomicOp",
    "CompanionResponse",
    "DryRunReport",
    "EndGameReport",
    "GMStoryPlan",
    "GMStoryResponse",
    "RefereePlan",
    "RefereeProposal",
    "TurnOutcome",
    "ValidationIssue",
    "as_dict",
    "clamp_int",
    "clue_by_id",
    "get_field",
    "module_clocks",
    "module_clues",
    "module_companion",
    "module_endings",
    "module_npcs",
    "module_rooms",
    "resolve_room_spec",
    "room_by_id",
    "skill_value",
    "state_dynamic_rooms",
]
