"""The 4-stage MythLedger turn pipeline.

Stage 1 history-free Referee -> Stage 2 deterministic validator + executor ->
Stage 3 atomic event-sourced commit + Director -> Stage 4 public narration and
eyewitness-isolated companion, then sanitised view / action cards / idempotency.

SSE-shaped async generators yield ``{"event": name, "data": dict}`` frames.
"""
from __future__ import annotations

import copy
import inspect
import json
import logging
import re
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from app.modules.openings import (
    resolve_opening_messages,
    resolve_opening_narration,
)
from app.rules.models import (
    DEFAULT_GM_STYLE,
    GM_STYLES,
    AtomicOp,
    CharacterState,
    ClockState,
    CompanionState,
    InteractiveObjectState,
    NPCState,
    PendingReaction,
    SessionState,
    infer_clock_visibility,
)

from .companion import CompanionAI
from .director import Director
from .narrator import Narrator
from .referee import (
    Referee,
    has_player_substantive_action,
    is_ooc_query,
    is_pure_spotlight_handoff,
)
from .schemas import (
    CompanionResponse,
    DryRunReport,
    EndGameReport,
    GMStoryResponse,
    RefereePlan,
    TurnOutcome,
    as_dict,
    clamp_int,
    clue_by_id,
    get_field,
    module_clocks,
    module_clues,
    module_companion,
    module_endings,
    module_npcs,
    module_rooms,
    resolve_room_spec,
    room_by_id,
    state_dynamic_rooms,
)

logger = logging.getLogger(__name__)

MAX_REPAIR_PASSES = 1
_NARRATION_EVENT_INDEX = 900
_COMPANION_EVENT_INDEX = 920
_HANDOFF_EVENT_INDEX = 950
_END_EVENT_INDEX = 960
_SPLIT_COMPANION_RE = re.compile(
    r"(你留(在|下|这)|留在这|留在这里|别跟(来|着)|分头|兵分两路|独自|我自己|一个人|"
    r"你先(留|待|守)|你在这(等|待)|原地等|在这等着)"
)
_MAX_SPOTLIGHT_STEPS = 3
_YIELD_TO_COMPANION_RE = re.compile(
    r"(交给(?:你|队友|他|她)|交给你了|交给你|你来(?:吧|看看|查|问|说|试|上|处理|接手|接手)|"
    r"轮到(?:你|队友|他|她)|你先(?:来|上|看看|查|问)|换你|该你了|你上吧|你试试|"
    r"我先这样|我这边(?:完了|先这样|就这样|告一段落)|先这样|看完了|弄完了|查完了|"
    r"你来接手|你接手|剩下的交给|你先来)"
)
_MECHANIC_HINTS = (
    "法术", "施法", "火球", "咒", "检定", "豁免", "药水", "购买", "买",
    "装备", "攻击", "战斗", "幸运", "孤注", "理智", "san", "骰", "检定",
    "spell", "cast", "save", "check", "potion", "buy", "equip", "attack",
)

_ASK_KP_RULES_HINTS = (
    "规则", "检定", "技能", "法术", "武器", "装备", "孤注一掷", "孤注",
    "幸运", "理智", "豁免", "优势", "劣势", "先攻", "伤害", "治疗", "药水",
    "专注", "法术位", "职业", "种族", "属性", "难度", "怎么用", "怎么算",
    "如何判定", "骰子", "投骰", "判定", "check", "save", "advantage",
    "disadvantage", "spell", "weapon", "rule", "pushed", "how to",
)

_ASK_KP_SPOILER_PATTERNS = (
    r"藏在哪|藏在什么|藏身|躲在哪|藏在什么地方|躲在哪里",
    r"暗门|暗室|密室|夹墙|隐藏房间",
    r"秘密|真相|内幕|幕后|真实身份|身世|私密|隐瞒|瞒着|瞒了我|私藏",
    r"剧透|未解锁|全部线索|所有线索|隐藏线索|隐藏的线索|gm_only|gm truth|private_ho",
    r"凶手是谁|真凶|最终boss|最终boss是谁|结局是什么|密码|暗号|答案是什么|弱点|怕什么|怎么杀|怎么打败|怎么赢",
    r"(?:沃尔特[·\s]*)?科比特(?!旧宅|宅).{0,6}(?:藏在|在哪|在哪里|位置|尸|睡|住)",
    r"沃尔特.{0,6}(?:藏在|在哪|位置|尸|睡|住)",
)

_ASK_KP_REFUSAL = (
    "这属于还没在游戏里查出来的内容，场外我不能提前剧透。"
    "你们继续在场景里实际查看、问人，自然会知道答案。"
)


def _has_any_str(text: str, tokens: tuple[str, ...]) -> bool:
    return any(token in text for token in tokens)


def _ask_kp_is_rules_question(text: str) -> bool:
    lower = str(text or "").lower()
    return any(token in lower for token in _ASK_KP_RULES_HINTS)


def _ask_kp_is_spoiler_question(text: str, module_d: dict[str, Any], present_names: set[str]) -> bool:
    raw = str(text or "")
    if not raw.strip():
        return False
    for pattern in _ASK_KP_SPOILER_PATTERNS:
        try:
            if re.search(pattern, raw, flags=re.IGNORECASE):
                return True
        except re.error:
            continue
    if re.search(r"在哪|哪里|位置|藏|躲", raw):
        for spec in module_npcs(module_d):
            name = str(spec.get("name") or "").strip()
            bare = re.split(r"[（(]", name, maxsplit=1)[0].strip()
            for candidate in {name, bare}:
                if len(candidate) >= 2 and candidate not in present_names and candidate in raw:
                    return True
    return False


# ---------------------------------------------------------------------------
# Structured pipeline errors (routes map these to HTTP status + JSON code)
# ---------------------------------------------------------------------------
class PipelineError(Exception):
    code = "pipeline_error"
    status_code = 400

    def __init__(
        self,
        message: str = "",
        *,
        code: str | None = None,
        status_code: int | None = None,
        extra: dict[str, Any] | None = None,
        pending: Any = None,
    ):
        self.message = message or self.code
        if code:
            self.code = code
        if status_code is not None:
            self.status_code = status_code
        self.extra = extra or {}
        self.pending = pending
        super().__init__(self.message)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"code": self.code, "message": self.message}
        data.update(self.extra)
        if self.pending is not None:
            data["pending"] = self.pending
        return data


class SessionNotFound(PipelineError):
    code = "session_not_found"
    status_code = 404


class ModuleNotFound(PipelineError):
    code = "module_not_found"
    status_code = 404


class TurnBusy(PipelineError):
    code = "turn_in_progress"
    status_code = 409


class WaitingReactionError(PipelineError):
    code = "waiting_reaction"
    status_code = 409


class NotWaitingReaction(PipelineError):
    code = "no_pending_reaction"
    status_code = 409


class DebriefLocked(PipelineError):
    code = "debrief_locked"
    status_code = 403


class InvalidRequest(PipelineError):
    code = "invalid_request"
    status_code = 422


# ---------------------------------------------------------------------------
# Small shared helpers
# ---------------------------------------------------------------------------
def _ev(event: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"event": event, "data": data or {}}


def _jsonable(value: Any) -> Any:
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))
    except Exception:
        return as_dict(value)


def _deep_copy(value: Any) -> Any:
    return copy.deepcopy(value)


def _num(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def clock_label(minutes: Any) -> str:
    minutes = _num(minutes, 1380)
    hours = (minutes // 60) % 24
    mins = minutes % 60
    return f"{hours:02d}:{mins:02d}"


def _normalize_gm_style(value: Any) -> str:
    style = str(value or DEFAULT_GM_STYLE).strip().lower()
    return style if style in GM_STYLES else DEFAULT_GM_STYLE


# Natural KP turn-handoff fallbacks distilled from real TRPG log cadence.
# Rotated by gm_style + turn number when the GM does not supply handoff_line.
_HANDOFF_FALLBACK_LINES: dict[str, dict[str, tuple[str, ...]]] = {
    "group_kp": {
        "companion": (
            "你这边先告一段落，{name}呢，打算做什么？",
            "你这边完了，{name}要做什么？",
            "{name}，到你这边了，准备干嘛？",
            "{name}这边，打算怎么行动？",
        ),
        "player": (
            "{prev}这边完了，到你了，准备干嘛？",
            "{prev}这边先告一段落，你呢，打算做什么？",
            "{prev}处理完了，你这边怎么说？",
            "到你这边了，准备干嘛？",
        ),
    },
    "tabletop_crisp": {
        "companion": (
            "{name}，你这边打算怎么做？",
            "{name}，接下来怎么行动？",
            "到{name}了，打算怎么做？",
            "{name}，你这边呢？",
        ),
        "player": (
            "{prev}处理完了，你这边呢？",
            "你这边呢，接下来怎么行动？",
            "{prev}这边结束了。你打算怎么做？",
            "到你了，怎么行动？",
        ),
    },
}

_HANDOFF_ROBOT_RE = re.compile(
    r"(接下来轮到|轮到你行动|轮到[^，。！？,.!?]{0,16}行动|"
    r"请[^，。！？,.!?]{0,16}(?:提交|输入|开始|选择)[^，。！？,.!?]{0,10}|"
    r"请[^，。！？,.!?]{0,12}行动|"
    r"行动阶段|当前回合|下一回合|回合开始|回合结束|等待玩家|玩家请|"
    r"系统公告|系统提示)",
    re.IGNORECASE,
)
_HANDOFF_PROTOCOL_RE = re.compile(
    r"(state_ops|handoff_line|memory_note|narration|ruling_tier|is_ooc|"
    r"json|narration_delta|state_patch|```|[{}]|\*{2,}|#{2,})",
    re.IGNORECASE,
)


def _clock_visibility(clock: Any) -> str:
    data = as_dict(clock) if not isinstance(clock, dict) else clock
    return infer_clock_visibility(
        data.get("clock_id"),
        data.get("title"),
        explicit=data.get("visibility"),
        visible=data.get("visible"),
    )


def _public_clock_view(clock: Any) -> dict[str, Any]:
    """Player-facing clock projection; hidden/foggy clocks never leak numbers."""
    data = as_dict(clock) if not isinstance(clock, dict) else dict(clock)
    visibility = _clock_visibility(data)
    if visibility == "hidden":
        return {
            "clock_id": str(data.get("clock_id") or ""),
            "visibility": "hidden",
            "visible": False,
        }
    if visibility == "foggy":
        return {
            "clock_id": str(data.get("clock_id") or ""),
            "visibility": "foggy",
            "visible": True,
        }
    return {
        **data,
        "visibility": "public",
        "visible": bool(data.get("visible", True)),
    }


def _clock_omen_text(clock: Any) -> str | None:
    data = as_dict(clock) if not isinstance(clock, dict) else clock
    visibility = _clock_visibility(data)
    ticks = _num(data.get("ticks"), 0)
    max_ticks = max(1, _num(data.get("max_ticks"), 6))
    if visibility == "hidden":
        if ticks * 4 < max_ticks * 3 and ticks < max_ticks:
            return None
        return "四周忽然安静得不正常，远处传来一声闷响，空气冷了几分。"
    if visibility == "foggy":
        return "空气里泛起一阵说不清的滞涩感。"
    return None


def _event(
    event_type: str,
    payload: dict[str, Any] | None = None,
    *,
    visibility: str = "public",
    actor_id: str | None = None,
    location_id: str | None = None,
    witness_ids: list[str] | None = None,
    event_index: int | None = None,
    turn_seq: int | None = None,
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "event_type": event_type,
        "actor_id": actor_id,
        "location_id": location_id,
        "visibility": visibility,
        "witness_ids": list(witness_ids or []),
        "payload": payload or {},
    }
    if event_index is not None:
        event["event_index"] = int(event_index)
    if turn_seq is not None:
        event["turn_seq"] = int(turn_seq)
    return event


def _witness_ids(state: SessionState, room_id: str | None) -> list[str]:
    """All alive entities physically present in ``room_id`` (Datalog rule 2)."""
    found: list[str] = []
    if not room_id:
        return found
    player = state.player
    if player.status == "alive" and state.current_room_id == room_id:
        found.append(player.actor_id or "player")
    companion = state.companion
    if companion and companion.status == "alive" and companion.room_id == room_id:
        found.append(companion.actor_id or "companion")
    for npc in state.npcs.values():
        if npc.status == "alive" and npc.room_id == room_id:
            found.append(npc.npc_id or npc.actor_id)
    return sorted({str(item) for item in found if item})


def _merge_delta(target: dict[str, Any], source: Any) -> dict[str, Any]:
    data = as_dict(source) if not isinstance(source, dict) else source
    for key, value in data.items():
        if isinstance(value, (int, float)) and isinstance(target.get(key), (int, float)):
            target[key] = target[key] + value
        else:
            target[key] = value
    return target


def _public_object_grants(
    spec: dict[str, Any], dynamic: dict[str, Any]
) -> tuple[dict[str, Any] | None, int, bool]:
    """Return (grants_item, grants_gold, picked_up) for a visible room object."""

    grants_item: dict[str, Any] | None = None
    for source in (spec, dynamic):
        if not isinstance(source, dict):
            continue
        for key in ("grants_item", "yields_item"):
            value = source.get(key)
            if isinstance(value, dict) and (
                value.get("item_id") or value.get("name")
            ):
                grants_item = dict(value)
                break
        if grants_item is not None:
            break
    grants_gold = 0
    for source in (spec, dynamic):
        if isinstance(source, dict) and source.get("grants_gold") is not None:
            try:
                grants_gold = max(0, int(_num(source.get("grants_gold"), 0)))
            except (TypeError, ValueError):
                grants_gold = 0
            break
    picked_up = bool(dynamic.get("picked_up", False)) if isinstance(dynamic, dict) else False
    return grants_item, grants_gold, picked_up


def _module_blueprint(module_row: Any) -> dict[str, Any]:
    if module_row is None:
        return {}
    blueprint = get_field(module_row, "blueprint_json", default=None)
    if isinstance(blueprint, dict) and blueprint:
        if not blueprint.get("id"):
            blueprint.setdefault("id", get_field(module_row, "id", default=""))
        if not blueprint.get("title"):
            blueprint.setdefault("title", get_field(module_row, "title", default=""))
        if not blueprint.get("ruleset"):
            blueprint.setdefault("ruleset", get_field(module_row, "ruleset", default="coc7e"))
        return blueprint
    if hasattr(module_row, "model_dump"):
        return module_row.model_dump(mode="json")
    return as_dict(module_row)


def _public_pending(pending: Any) -> dict[str, Any] | None:
    data = as_dict(pending)
    if not data:
        return None
    return {
        "kind": data.get("kind", "coc_luck_push"),
        "turn_number": data.get("turn_number"),
        "skill": data.get("skill"),
        "roll": data.get("roll"),
        "target": data.get("target"),
        "luck_cost": data.get("luck_cost", 0),
        "can_push": bool(data.get("can_push", False)),
        "prompt": data.get("prompt", ""),
    }


def _pending_prompt(skill: str | None, roll: int, target: int, luck_cost: int, can_push: bool) -> str:
    skill_text = f"{skill}检定" if skill else "检定"
    parts = []
    if luck_cost > 0:
        parts.append(f"花费 {luck_cost} 点幸运值强行成功")
    if can_push:
        parts.append("孤注一掷（高风险重掷）")
    parts.append("接受失败（触发代价推进）")
    return f"{skill_text}投出 {roll}，目标 {target}，失败了。" + "，或".join(parts) + "？"


# ===========================================================================
# TurnPipeline
# ===========================================================================
class TurnPipeline:
    """Orchestrates the four stages, pause/resume, fork and end-game debrief."""

    def __init__(self, repository: Any, cache: Any, settings: Any = None):
        self.repository = repository
        self.repo = repository
        self.cache = cache
        self.settings = settings
        self.director = Director()

    # ------------------------------------------------------------------
    # Public streaming entrypoints
    # ------------------------------------------------------------------
    async def stream_turn(
        self, session_id: str, request: dict[str, Any], *, llm: Any, seed: int | None = None
    ) -> AsyncIterator[dict[str, Any]]:
        lock_token: str | None = None
        request_data = self._normalize_request(request, reaction=False)
        try:
            cached = await self._idempotent(session_id, request_data["client_request_id"])
            if cached:
                async for frame in self._replay_cached(cached):
                    yield frame
                return
            session = await self._require_session(session_id)
            if session.status == "waiting_reaction":
                raise WaitingReactionError(
                    "The session is paused awaiting a reaction choice.",
                    pending=_public_pending(session.pending_reaction_json),
                )
            if session.status == "ended":
                raise PipelineError("The session has already ended.", code="session_ended", status_code=409)
            lock_token = await self._acquire(session_id)
            cached = await self._idempotent(session_id, request_data["client_request_id"])
            if cached:
                async for frame in self._replay_cached(cached):
                    yield frame
                return
            async for frame in self._execute_turn(
                session, request_data, llm=llm, seed=seed or request_data.get("seed")
            ):
                yield frame
        except PipelineError as exc:
            yield _ev("error", exc.to_dict())
            yield _ev("done", {"session_id": session_id, "status": "error", "error": exc.to_dict()})
        except Exception as exc:  # never crash the SSE stream
            logger.exception("Turn pipeline failed for session %s", session_id)
            error = {"code": "turn_failed", "message": f"{type(exc).__name__}: {exc}"[:500]}
            yield _ev("error", error)
            yield _ev("done", {"session_id": session_id, "status": "error", "error": error})
        finally:
            if lock_token:
                await self._release(session_id, lock_token)

    async def stream_reaction(
        self, session_id: str, request: dict[str, Any], *, llm: Any, seed: int | None = None
    ) -> AsyncIterator[dict[str, Any]]:
        lock_token: str | None = None
        request_data = self._normalize_request(request, reaction=True)
        try:
            cached = await self._idempotent(session_id, request_data["client_request_id"])
            if cached:
                async for frame in self._replay_cached(cached):
                    yield frame
                return
            session = await self._require_session(session_id)
            if session.status != "waiting_reaction" or not isinstance(
                session.pending_reaction_json, dict
            ):
                raise NotWaitingReaction("There is no pending reaction for this session.")
            lock_token = await self._acquire(session_id)
            cached = await self._idempotent(session_id, request_data["client_request_id"])
            if cached:
                async for frame in self._replay_cached(cached):
                    yield frame
                return
            async for frame in self._resume_turn(
                session, request_data, llm=llm, seed=seed or request_data.get("seed")
            ):
                yield frame
        except PipelineError as exc:
            yield _ev("error", exc.to_dict())
            yield _ev("done", {"session_id": session_id, "status": "error", "error": exc.to_dict()})
        except Exception as exc:
            logger.exception("Reaction pipeline failed for session %s", session_id)
            error = {"code": "reaction_failed", "message": f"{type(exc).__name__}: {exc}"[:500]}
            yield _ev("error", error)
            yield _ev("done", {"session_id": session_id, "status": "error", "error": error})
        finally:
            if lock_token:
                await self._release(session_id, lock_token)

    async def send_squad_chat(
        self,
        session_id: str,
        message: str | dict[str, Any] = "",
        *,
        llm: Any = None,
        llm_override: dict[str, Any] | None = None,
        seed: int | None = None,
    ) -> dict[str, Any]:
        """Free-form squad chat that never advances turns or world state."""
        del llm_override, seed
        if isinstance(message, dict):
            payload = message
            text = str(payload.get("message") or payload.get("text") or "").strip()[:1000]
        else:
            text = str(message or "").strip()[:1000]
        if not text:
            raise InvalidRequest("消息不能为空。", code="empty_message")
        lock_token: str | None = None
        try:
            lock_token = await self._acquire(session_id)
            session = await self._require_session(session_id)
            if str(session.status) == "ended":
                raise PipelineError(
                    "本局已经结团，无法继续小队沟通。",
                    code="session_ended",
                    status_code=409,
                )
            if str(session.status) == "waiting_reaction":
                raise WaitingReactionError(
                    "The session is paused awaiting a reaction choice.",
                    pending=_public_pending(session.pending_reaction_json),
                )
            module_row, module_d, _state_d, state = await self._load_context(session)
            companion = state.companion
            if (
                not state.companion_enabled
                or companion is None
                or str(companion.status or "alive") != "alive"
            ):
                raise PipelineError(
                    "当前没有存活的 AI 队友，无法进行小队沟通。",
                    code="companion_unavailable",
                    status_code=409,
                )
            player_room = str(state.current_room_id or "")
            companion_room = str(companion.room_id or "")
            player_room_name = self._room_display_name(
                module_d, state, player_room
            ) or player_room
            companion_room_name = self._room_display_name(
                module_d, state, companion_room
            ) or companion_room
            if player_room != companion_room:
                companion_label = companion.name or "队友"
                raise PipelineError(
                    f"你们不在同一房间，无法直接交谈"
                    f"（你在「{player_room_name}」，{companion_label}在「{companion_room_name}」）。",
                    code="different_rooms",
                    status_code=409,
                    extra={
                        "same_room": False,
                        "player_room_name": player_room_name,
                        "companion_room_name": companion_room_name,
                    },
                )
            events = await self._session_events_safe(session_id, limit=500)
            persisted_npcs: list[Any] = []
            list_npcs = getattr(self.repo, "list_session_npcs", None)
            if callable(list_npcs):
                try:
                    persisted_npcs = await list_npcs(session_id)
                except Exception:
                    persisted_npcs = []
            main_context = self._squad_public_context(
                state, module_d, events, persisted_npcs=persisted_npcs
            )
            knows = self._companion_known_facts(state, module_d, events)
            reply = await CompanionAI(llm).squad_reply(
                state.model_dump(mode="json"),
                module_d,
                text,
                squad_chat=list(state.squad_chat or []),
                main_context=main_context,
                knows=knows,
                events=events,
                gm_style=_normalize_gm_style(
                    getattr(state, "gm_style", DEFAULT_GM_STYLE)
                ),
            )
            reply = str(reply or "").strip()
            seq = int(session.current_turn or 0)
            now_iso = datetime.now(UTC).isoformat()
            chat = [
                dict(entry)
                for entry in (state.squad_chat or [])
                if isinstance(entry, dict)
            ]
            player_name = str(state.player.name or "你")
            chat.append(
                {
                    "id": f"sq_{uuid.uuid4().hex[:16]}",
                    "sender": "player",
                    "name": player_name,
                    "text": text,
                    "room_id": player_room,
                    "turn_seq": seq,
                    "created_at": now_iso,
                }
            )
            if reply:
                chat.append(
                    {
                        "id": f"sq_{uuid.uuid4().hex[:16]}",
                        "sender": "companion",
                        "name": str(companion.name or "队友"),
                        "text": reply,
                        "room_id": companion_room,
                        "turn_seq": seq,
                        "created_at": datetime.now(UTC).isoformat(),
                    }
                )
            state.squad_chat = chat
            self._sync_squad_told_edges(state, companion)
            await self._persist_state_without_turn(session_id, state)
            view = await self.build_session_view(session_id, use_cache=False)
            return {
                "reply": reply,
                "squad_chat": [dict(entry) for entry in state.squad_chat],
                "same_room": True,
                "active_turn_actor": str(
                    view.get("active_turn_actor", state.active_turn_actor)
                ),
                "turn_phase": str(view.get("turn_phase", state.turn_phase)),
                "mutated": False,
            }
        finally:
            if lock_token:
                await self._release(session_id, lock_token)

    async def stream_companion_turn(
        self,
        session_id: str,
        request: dict[str, Any] | None = None,
        *,
        llm: Any = None,
        seed: int | None = None,
        force_act: bool | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        data = dict(request) if isinstance(request, dict) else dict(as_dict(request))
        if force_act is not None:
            data["force_act"] = bool(force_act)
        force_act = bool(data.get("force_act", data.get("force_action", False)))
        seed_value = seed if seed is not None else data.get("seed")
        lock_token: str | None = None
        try:
            lock_token = await self._acquire(session_id)
            session = await self._require_session(session_id)
            if session.status == "waiting_reaction":
                raise WaitingReactionError(
                    "The session is paused awaiting a reaction choice.",
                    pending=_public_pending(session.pending_reaction_json),
                )
            if session.status == "ended":
                raise PipelineError(
                    "The session has already ended.",
                    code="session_ended",
                    status_code=409,
                )
            module_row, module_d, _state_d, state = await self._load_context(session)
            companion = state.companion
            if (
                not state.companion_enabled
                or companion is None
                or str(companion.status or "alive") != "alive"
            ):
                raise PipelineError(
                    "当前没有可行动的 AI 队友。",
                    code="companion_unavailable",
                    status_code=409,
                )
            was_companion_turn = str(state.active_turn_actor or "player") == "companion"
            state_changed_for_handoff = False
            if not was_companion_turn:
                # Player handed the spotlight over (handoff_from_player / awaiting_player).
                state.active_turn_actor = "companion"
                state.spotlight_actor = "companion"
                state.player_spotlight_actions = 0
                state.companion_spotlight_actions = 0
                state.turn_phase = (
                    "combat_turn" if bool(state.in_combat) else "companion_turn"
                )
                state.companion_consult_count = 0
                state_changed_for_handoff = True
            else:
                state.spotlight_actor = "companion"
                if str(state.turn_phase or "") == "awaiting_player":
                    state.turn_phase = (
                        "combat_turn" if bool(state.in_combat) else "companion_turn"
                    )
                    state_changed_for_handoff = True
            same_room = self._companion_same_room(state)
            can_consult = bool(
                same_room
                and not force_act
                and int(state.companion_consult_count or 0) < 1
            )
            events = await self._session_events_safe(session_id, limit=500)
            persisted_npcs: list[Any] = []
            list_npcs = getattr(self.repo, "list_session_npcs", None)
            if callable(list_npcs):
                try:
                    persisted_npcs = await list_npcs(session_id)
                except Exception:
                    persisted_npcs = []
            main_context = self._squad_public_context(
                state, module_d, events, persisted_npcs=persisted_npcs
            )
            knows = self._companion_known_facts(state, module_d, events)
            companion_name = str(companion.name or "队友")
            spotlight_step = max(0, int(state.companion_spotlight_actions or 0)) + 1
            in_combat = bool(state.in_combat)
            last_outcome = self._last_companion_outcome(events, companion)
            companion_flags = state.flags or {}
            spotlight_mode = str(
                companion_flags.get("spotlight_mode") or ""
            ).strip().lower()
            if spotlight_mode not in {"assist", "scene_cut", "yield"}:
                spotlight_mode = ""
            spotlight_reason = str(
                companion_flags.get("spotlight_reason") or ""
            ).strip()[:200]
            decision = await CompanionAI(llm).decide_turn(
                state.model_dump(mode="json"),
                module_d,
                main_context,
                list(state.squad_chat or []),
                same_room=same_room,
                can_consult=can_consult,
                force_act=force_act,
                knows=knows,
                events=events,
                gm_style=_normalize_gm_style(
                    getattr(state, "gm_style", DEFAULT_GM_STYLE)
                ),
                spotlight_step=spotlight_step,
                max_spotlight_steps=_MAX_SPOTLIGHT_STEPS,
                in_combat=in_combat,
                last_companion_outcome=last_outcome,
                spotlight_mode=spotlight_mode,
                spotlight_reason=spotlight_reason,
            )
            decision_kind = str(decision.get("decision") or "act").strip().lower()
            if decision_kind not in {"act", "consult", "yield"}:
                decision_kind = "act"
            message = str(decision.get("message") or "").strip()
            if decision_kind == "consult" and not can_consult:
                decision_kind = "act"
            if decision_kind == "yield" and spotlight_step <= 1:
                decision_kind = "act"
            if decision_kind == "consult" and not message:
                decision_kind = "act"
            if decision_kind == "act" and not message:
                message = "我在房间里四处查看一遍，留意有没有异常的痕迹。"
            if decision_kind == "consult":
                chat = [
                    dict(entry)
                    for entry in (state.squad_chat or [])
                    if isinstance(entry, dict)
                ]
                chat.append(
                    {
                        "id": f"sq_{uuid.uuid4().hex[:16]}",
                        "sender": "companion",
                        "name": companion_name,
                        "text": message,
                        "room_id": str(companion.room_id or state.current_room_id or ""),
                        "turn_seq": int(session.current_turn or 0),
                        "created_at": datetime.now(UTC).isoformat(),
                    }
                )
                state.squad_chat = chat
                state.turn_phase = "companion_consulting"
                state.spotlight_actor = "companion"
                state.companion_consult_count = (
                    int(state.companion_consult_count or 0) + 1
                )
                state.active_turn_actor = "companion"
                await self._persist_state_without_turn(session_id, state)
                view = await self.build_session_view(session_id, use_cache=False)
                payload = {
                    "session_id": session_id,
                    "status": str(session.status or "active"),
                    "turn_seq": int(session.current_turn or 0),
                    "decision": "consult",
                    "consulted": True,
                    "message": message,
                    "name": companion_name,
                    "companion_name": companion_name,
                    "reason": str(decision.get("reason") or ""),
                    "squad_chat": [dict(entry) for entry in state.squad_chat],
                    "same_room": same_room,
                    "active_turn_actor": "companion",
                    "turn_phase": "companion_consulting",
                    "has_more_spotlight": False,
                    "companion_spotlight_actions": max(
                        0, int(state.companion_spotlight_actions or 0)
                    ),
                    "max_spotlight_steps": _MAX_SPOTLIGHT_STEPS,
                    "in_combat": bool(state.in_combat),
                    "mutated": False,
                    "session": view,
                }
                yield _ev("companion_consult", payload)
                yield _ev(
                    "state_patch",
                    {
                        "session_id": session_id,
                        "session": view,
                        "state_revision": view.get("state_revision"),
                    },
                )
                yield _ev("done", payload)
                return
            if decision_kind == "yield":
                state.spotlight_actor = "companion"
                handoff = self._apply_turn_handoff(
                    state,
                    acting="companion",
                    handoff_line=None,
                    module_d=module_d,
                    turn_seq=int(session.current_turn or 0),
                )
                await self._persist_state_without_turn(session_id, state)
                view = await self.build_session_view(session_id, use_cache=False)
                handoff_payload = handoff or {
                    "next_actor": "player",
                    "next_name": "你",
                    "prev_name": companion_name,
                    "message": f"{companion_name}这边先停一下，你来接手吧。",
                }
                payload = {
                    "session_id": session_id,
                    "status": str(session.status or "active"),
                    "turn_seq": int(session.current_turn or 0),
                    "decision": "yield",
                    "message": str(handoff_payload.get("message") or ""),
                    "name": companion_name,
                    "companion_name": companion_name,
                    "reason": str(decision.get("reason") or ""),
                    "squad_chat": [dict(entry) for entry in state.squad_chat],
                    "same_room": same_room,
                    "active_turn_actor": "player",
                    "turn_phase": "awaiting_player",
                    "turn_handoff": handoff_payload,
                    "has_more_spotlight": False,
                    "companion_spotlight_actions": max(
                        0, int(state.companion_spotlight_actions or 0)
                    ),
                    "max_spotlight_steps": _MAX_SPOTLIGHT_STEPS,
                    "in_combat": bool(state.in_combat),
                    "mutated": False,
                    "session": view,
                }
                yield _ev("turn_handoff", handoff_payload)
                yield _ev(
                    "state_patch",
                    {
                        "session_id": session_id,
                        "session": view,
                        "state_revision": view.get("state_revision"),
                    },
                )
                yield _ev("done", payload)
                return
            if state_changed_for_handoff:
                await self._persist_state_without_turn(session_id, state)
            action_name = companion_name
            yield _ev(
                "companion_action",
                {
                    "text": message,
                    "player_input": message,
                    "actor_id": "companion",
                    "acting_entity_id": "companion",
                    "name": action_name,
                    "autonomous": True,
                    "decision_reason": str(decision.get("reason") or ""),
                },
            )
            action_request: dict[str, Any] = {
                "player_input": message,
                "acting_entity_id": "companion",
                "mode": "companion_turn",
                "delegated": True,
                "companion_autonomous": True,
                "companion_continue_after": bool(decision.get("continue_after", False)),
                "client_request_id": str(
                    data.get("client_request_id") or uuid.uuid4().hex
                ),
                "seed": seed_value,
            }
            async for frame in self._execute_turn(
                session, action_request, llm=llm, seed=seed_value
            ):
                yield frame
        except PipelineError as exc:
            yield _ev("error", exc.to_dict())
            yield _ev("done", {"session_id": session_id, "status": "error", "error": exc.to_dict()})
        except Exception as exc:
            logger.exception("Companion turn pipeline failed for session %s", session_id)
            error = {
                "code": "companion_turn_failed",
                "message": f"{type(exc).__name__}: {exc}"[:500],
            }
            yield _ev("error", error)
            yield _ev("done", {"session_id": session_id, "status": "error", "error": error})
        finally:
            if lock_token:
                await self._release(session_id, lock_token)

    async def run_companion_turn(
        self,
        session_id: str,
        request: dict[str, Any] | None = None,
        *,
        llm: Any = None,
        seed: int | None = None,
        force_act: bool | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        async for frame in self.stream_companion_turn(
            session_id,
            request,
            llm=llm,
            seed=seed,
            force_act=force_act,
        ):
            yield frame

    async def run_turn(
        self,
        session_id: str,
        request: dict[str, Any] | None = None,
        *,
        llm: Any = None,
        seed: int | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Compatibility alias for :meth:`stream_turn`."""
        async for frame in self.stream_turn(
            session_id, request or {}, llm=llm, seed=seed
        ):
            yield frame

    # ------------------------------------------------------------------
    # Request / cache / lock helpers
    # ------------------------------------------------------------------
    def _normalize_request(self, request: Any, *, reaction: bool) -> dict[str, Any]:
        data = request if isinstance(request, dict) else as_dict(request)
        client_request_id = str(data.get("client_request_id") or data.get("request_id") or uuid.uuid4().hex)
        if reaction:
            choice = str(data.get("choice") or "").strip().lower()
            if choice not in {"accept", "spend_luck", "push_roll"}:
                raise InvalidRequest("choice must be accept, spend_luck or push_roll")
            return {
                "choice": choice,
                "client_request_id": client_request_id,
                "seed": data.get("seed"),
            }
        player_input = str(data.get("player_input") or "").strip()[:2000]
        if not player_input:
            player_input = "我环顾四周，观察当前的处境。"
        actor = str(data.get("preferred_actor_id") or data.get("acting_entity_id") or "player").lower()
        mode = str(data.get("mode") or "normal").lower()
        delegated = mode == "delegate_companion" or actor == "companion"
        return {
            "player_input": player_input,
            "acting_entity_id": "companion" if delegated else "player",
            "mode": "delegate_companion" if delegated else "normal",
            "delegated": delegated,
            "client_request_id": client_request_id,
            "seed": data.get("seed"),
        }

    async def _idempotent(self, session_id: str, request_id: str) -> dict[str, Any] | None:
        if not request_id:
            return None
        try:
            if self.cache is not None:
                cached = await self.cache.get_idempotent(session_id, request_id)
                if isinstance(cached, dict) and cached:
                    return cached
        except Exception:
            logger.debug("Cache idempotency lookup failed", exc_info=True)
        try:
            cached = await self.repo.get_turn_request(session_id, request_id)
            return cached if isinstance(cached, dict) and cached else None
        except Exception:
            return None

    async def _save_idempotent(
        self, session_id: str, request_id: str, response: dict[str, Any]
    ) -> None:
        if not request_id:
            return
        try:
            if self.cache is not None:
                await self.cache.set_idempotent(session_id, request_id, response)
        except Exception:
            logger.debug("Cache idempotency store failed", exc_info=True)
        try:
            await self.repo.save_turn_request(session_id, request_id, response)
        except Exception:
            logger.warning("DB idempotency store failed", exc_info=True)

    async def _acquire(self, session_id: str) -> str:
        token = None
        if self.cache is not None:
            try:
                token = await self.cache.acquire_lock(session_id)
            except Exception:
                logger.warning("Lock acquisition error; continuing without cache lock", exc_info=True)
                token = "unlocked"
        if not token:
            raise TurnBusy("Another turn is already running for this session.")
        return token

    async def _release(self, session_id: str, token: str) -> None:
        if not token or token == "unlocked" or self.cache is None:
            return
        try:
            await self.cache.release_lock(session_id, token)
        except Exception:
            logger.warning("Token-verified lock release failed", exc_info=True)

    async def _replay_cached(self, cached: dict[str, Any]) -> AsyncIterator[dict[str, Any]]:
        yield _ev("stage", {"stage": 1, "label": "裁判判定", "status": "cached", "cached": True})
        session = cached.get("session")
        if isinstance(session, dict) and session:
            yield _ev(
                "state_patch",
                {"session": session, "state_revision": session.get("state_revision"), "cached": True},
            )
        actions = cached.get("action_cards") or (session or {}).get("action_cards") or []
        if actions:
            yield _ev("actions", {"action_cards": actions, "cached": True})
        yield _ev("done", {**cached, "cached": True})

    async def _require_session(self, session_id: str) -> Any:
        session = await self.repo.get_session(session_id)
        if session is None:
            raise SessionNotFound(f"session {session_id!r} not found")
        return session

    async def _load_context(self, session: Any) -> tuple[Any, dict[str, Any], dict[str, Any], SessionState]:
        module_row = await self.repo.get_module(session.module_id)
        if module_row is None:
            raise ModuleNotFound(f"module {session.module_id!r} not found")
        module_d = _module_blueprint(module_row)
        state_d = await self.repo.get_snapshot(session.id)
        if not isinstance(state_d, dict) or not state_d:
            raise PipelineError("session snapshot is missing", code="snapshot_missing", status_code=500)
        state_d = _jsonable(state_d)
        state_d["session_id"] = session.id
        state_d["module_id"] = session.module_id
        state_d["ruleset"] = session.ruleset
        state = SessionState.model_validate(state_d)
        return module_row, module_d, state_d, state

    # ------------------------------------------------------------------
    # Step 1: context assembly helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _extract_explicit_refs(text: Any) -> list[int]:
        raw = str(text or "")
        found: list[int] = []
        for pattern in (
            r"\[ref:\s*turn_(\d+)\]",
            r"\[ref:\s*(\d+)\]",
            r"\bturn[_-]?(\d+)\b",
            r"\bref\s*[:：]\s*(\d+)",
        ):
            for match in re.finditer(pattern, raw, re.IGNORECASE):
                try:
                    turn = int(match.group(1))
                except (TypeError, ValueError):
                    continue
                if turn > 0 and turn not in found:
                    found.append(turn)
        return found

    @staticmethod
    def _normalize_cold_pointers(raw: Any) -> list[dict[str, Any]]:
        pointers: list[dict[str, Any]] = []
        if not isinstance(raw, list):
            return pointers
        for entry in raw:
            data = as_dict(entry) if not isinstance(entry, dict) else dict(entry)
            if not data:
                continue
            turn = _num(data.get("turn_seq"), 0)
            ref = str(data.get("ref") or (f"turn_{turn}" if turn else "")).strip()
            marker = f"[ref:{ref}]" if ref and not ref.startswith("[ref:") else ref
            pointer = str(data.get("pointer") or "").strip()
            if pointer and "[ref:" not in pointer and marker:
                pointer = f"{marker} {pointer}".strip()
            pointers.append(
                {
                    "turn_seq": turn or data.get("turn_seq"),
                    "ref": ref,
                    "ref_marker": marker,
                    "summary": str(data.get("summary") or data.get("text") or "")[:240],
                    "pointer": pointer or (f"{marker} {str(data.get('summary') or '')}".strip()),
                }
            )
        return pointers

    def _normalize_cold_hit(self, raw: Any, *, fallback_turn: int | None = None) -> dict[str, Any] | None:
        data = as_dict(raw) if not isinstance(raw, dict) else dict(raw)
        if not data:
            return None
        turn = _num(data.get("turn_seq"), fallback_turn or 0)
        ref = str(data.get("ref") or (f"turn_{turn}" if turn else "")).strip()
        marker = f"[ref:{ref}]" if ref and not ref.startswith("[ref:") else ref
        excerpt = (
            data.get("excerpt")
            or data.get("narration")
            or data.get("text")
            or data.get("content")
            or data.get("snippet")
            or ""
        )
        snippet = str(data.get("snippet") or "")
        if not snippet and excerpt:
            snippet = f"{marker} {str(excerpt)[:240]}".strip()
        elif marker and "[ref:" not in snippet:
            snippet = f"{marker} {snippet}".strip()
        return {
            "turn_seq": turn or data.get("turn_seq"),
            "ref": ref,
            "ref_marker": marker,
            "snippet": snippet,
            "excerpt": str(excerpt),
            "narration": str(data.get("narration") or excerpt),
            "player_input": str(data.get("player_input") or ""),
            "score": data.get("score"),
        }

    async def _embed_query_text(self, text: str, llm: Any = None) -> list[float] | None:
        query = str(text or "").strip()
        if not query:
            return None
        result: Any = None
        try:
            from app.llm.client import embed_text

            result = embed_text(query)
            if inspect.isawaitable(result):
                result = await result
        except Exception:
            result = None
        if result is None and llm is not None:
            embed_fn = getattr(llm, "embed_text", None)
            if callable(embed_fn):
                try:
                    result = embed_fn(query)
                    if inspect.isawaitable(result):
                        result = await result
                except Exception:
                    result = None
        if isinstance(result, (list, tuple)) and result:
            try:
                vector = [float(value) for value in result]
            except (TypeError, ValueError):
                return None
            return vector if vector else None
        return None

    async def _collect_cold_history(
        self,
        session_id: str,
        player_input: str,
        turn_seq: int,
        *,
        cold_query: str | None = None,
        prefill: bool | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        pointers: list[dict[str, Any]] = []
        excerpts: list[dict[str, Any]] = []
        list_pointers = getattr(self.repo, "list_cold_history_pointers", None)
        if callable(list_pointers):
            try:
                raw_pointers = await list_pointers(session_id, exclude_recent=6)
                pointers = self._normalize_cold_pointers(raw_pointers)
            except Exception:
                pointers = []
        if turn_seq <= 1:
            return pointers, excerpts
        seen_turns: set[int] = set()
        explicit_refs = self._extract_explicit_refs(player_input)
        get_turn = getattr(self.repo, "get_turn_by_ref", None)
        if callable(get_turn):
            for ref_turn in explicit_refs[:5]:
                try:
                    turn_data = await get_turn(session_id, ref_turn)
                except Exception:
                    turn_data = None
                hit = self._normalize_cold_hit(turn_data, fallback_turn=ref_turn)
                if hit is not None:
                    hit["source"] = "explicit_ref"
                    excerpts.append(hit)
                    if isinstance(hit.get("turn_seq"), int):
                        seen_turns.add(hit["turn_seq"])
        should_prefill = (
            self._should_prefill_cold_history(player_input)
            if prefill is None
            else bool(prefill)
        )
        search_query = ""
        if cold_query and str(cold_query).strip():
            search_query = str(cold_query).strip()
        elif should_prefill or explicit_refs:
            search_query = str(player_input or "").strip()
        if search_query:
            search_fn = getattr(self.repo, "search_cold_history", None)
            hits: list[Any] = []
            if callable(search_fn):
                try:
                    hits = await search_fn(session_id, search_query, 5)
                except TypeError:
                    try:
                        hits = await search_fn(session_id, search_query, limit=5)
                    except Exception:
                        hits = []
                except Exception:
                    hits = []
            for raw_hit in hits or []:
                hit = self._normalize_cold_hit(raw_hit)
                if hit is None:
                    continue
                turn_value = hit.get("turn_seq")
                if isinstance(turn_value, int) and turn_value in seen_turns:
                    continue
                hit["source"] = "cold_query" if cold_query else "prefill_hint"
                excerpts.append(hit)
                if isinstance(turn_value, int):
                    seen_turns.add(turn_value)
                if len(excerpts) >= 8:
                    break
        return pointers[-20:], excerpts[:8]

    async def _enrich_turn_context_cold_history(
        self,
        context: dict[str, Any],
        session_id: str,
        player_input: str,
        turn_seq: int,
        cold_query: str | None,
    ) -> list[dict[str, Any]]:
        pointers, excerpts = await self._collect_cold_history(
            session_id,
            player_input,
            turn_seq,
            cold_query=cold_query,
            prefill=True,
        )
        existing_pointers = list(context.get("cold_history_pointers") or [])
        seen_pointers = {
            (p.get("ref") or p.get("turn_seq")) for p in existing_pointers if isinstance(p, dict)
        }
        for pointer in pointers:
            key = pointer.get("ref") or pointer.get("turn_seq")
            if key in seen_pointers:
                continue
            seen_pointers.add(key)
            existing_pointers.append(pointer)
        context["cold_history_pointers"] = existing_pointers[-20:]
        existing_excerpts = list(context.get("cold_history_excerpts") or [])
        seen_turns = {
            e.get("turn_seq") for e in existing_excerpts if isinstance(e, dict) and e.get("turn_seq")
        }
        seen_refs = {
            e.get("ref") for e in existing_excerpts if isinstance(e, dict) and e.get("ref")
        }
        new_hits: list[dict[str, Any]] = []
        for hit in excerpts:
            key_turn = hit.get("turn_seq")
            key_ref = hit.get("ref")
            if key_turn in seen_turns or key_ref in seen_refs:
                continue
            existing_excerpts.append(hit)
            new_hits.append(hit)
            if key_turn is not None:
                seen_turns.add(key_turn)
            if key_ref:
                seen_refs.add(key_ref)
        context["cold_history_excerpts"] = existing_excerpts[:8]
        return new_hits

    async def _memory_recall(
        self,
        session_id: str,
        state: SessionState,
        query_text: str,
        *,
        llm: Any = None,
        limit: int = 6,
    ) -> list[dict[str, Any]]:
        query = str(query_text or "").strip()
        embedding = await self._embed_query_text(query, llm=llm)
        raw: Any = None
        search_fn = getattr(self.repo, "search_memories", None)
        if callable(search_fn):
            try:
                raw = await search_fn(
                    session_id, query, query_embedding=embedding, limit=limit
                )
            except TypeError:
                try:
                    raw = await search_fn(session_id, query, embedding, limit)
                except Exception:
                    raw = None
            except Exception:
                raw = None
        if raw is None:
            notes = (state.flags or {}).get("memory_notes") or []
            rows: list[Any] = []
            if isinstance(notes, list):
                for index, entry in enumerate(notes):
                    if isinstance(entry, str):
                        rows.append({"content": entry, "tags": [], "turn_seq": index})
                    elif isinstance(entry, dict):
                        rows.append(entry)
            query_low = query.lower()
            if query_low:
                rows.sort(
                    key=lambda entry: (
                        0 if query_low in str(as_dict(entry).get("content") or "").lower() else 1
                    )
                )
            raw = rows[-limit:]
        memories: list[dict[str, Any]] = []
        for item in raw or []:
            data = as_dict(item) if not isinstance(item, dict) else dict(item)
            if not data:
                continue
            content = str(
                data.get("content") or data.get("text") or data.get("memory") or ""
            ).strip()
            if not content:
                continue
            turn_seq = data.get("turn_seq")
            memories.append(
                {
                    "content": content[:1200],
                    "tags": [str(tag) for tag in (data.get("tags") or [])][:8],
                    "turn_seq": turn_seq,
                    "score": data.get("score"),
                    "embedding_similarity": data.get("embedding_similarity"),
                    "ref": f"[ref:turn_{turn_seq}]" if turn_seq else None,
                }
            )
            if len(memories) >= limit:
                break
        return memories

    @staticmethod
    def _public_player_context(state: SessionState) -> dict[str, Any]:
        player = state.player
        inventory: list[dict[str, Any]] = []
        for item in player.inventory or []:
            data = item.model_dump(mode="json") if hasattr(item, "model_dump") else as_dict(item)
            inventory.append(
                {
                    "item_id": data.get("item_id", ""),
                    "name": data.get("name", ""),
                    "description": data.get("description", ""),
                    "quantity": int(_num(data.get("quantity"), 1) or 1),
                    "item_type": data.get("item_type", "misc"),
                    "effects": data.get("effects") or {},
                    "equipped": bool(data.get("equipped", False)),
                    "consumable": bool(data.get("consumable", False)),
                    "charges": data.get("charges"),
                }
            )
        conditions = []
        for condition in player.conditions or []:
            data = (
                condition.model_dump(mode="json")
                if hasattr(condition, "model_dump")
                else as_dict(condition)
            )
            if data:
                conditions.append(data)
        action_slots = {
            "spell_slots": dict(player.spell_slots or {}),
            "max_spell_slots": dict(player.max_spell_slots or {}),
            "class_resource": player.class_resource,
            "max_class_resource": player.max_class_resource,
            "class_resource_name": player.class_resource_name,
            "concentration": player.concentration,
        }
        return {
            "actor_id": player.actor_id or "player",
            "name": player.name,
            "ruleset": player.ruleset,
            "occupation": player.occupation,
            "class_name": player.class_name,
            "race": player.race,
            "level": player.level,
            "status": player.status,
            "zone": player.zone,
            "hp": player.hp,
            "max_hp": player.max_hp,
            "san": player.san,
            "max_san": player.max_san,
            "mp": player.mp,
            "max_mp": player.max_mp,
            "luck": player.luck,
            "gold": int(_num(player.gold, 0)),
            "carried_gold": int(_num(player.gold, 0)),
            "gold_note": "当前随身现金（含开局自带零钱与已领取款项）；桌上未领取物件不计入。",
            "ac": player.ac,
            "speed": player.speed,
            "temp_hp": player.temp_hp,
            "attributes": dict(player.attributes or {}),
            "skills": dict(player.skills or {}),
            "conditions": conditions,
            "status_effects": conditions,
            "inventory": inventory,
            "spell_slots": dict(player.spell_slots or {}),
            "max_spell_slots": dict(player.max_spell_slots or {}),
            "known_spells": list(player.known_spells or []),
            "concentration": player.concentration,
            "action_slots": action_slots,
        }

    @staticmethod
    def _normalize_shop_items(raw_items: Any) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for raw in raw_items or []:
            data = as_dict(raw) if not isinstance(raw, dict) else dict(raw)
            if not data and isinstance(raw, str):
                data = {"item_id": raw, "name": raw}
            if not data:
                continue
            items.append(
                {
                    "item_id": data.get("item_id") or data.get("id") or data.get("name") or "",
                    "name": data.get("name") or data.get("item_name") or data.get("item_id") or "",
                    "description": data.get("description", ""),
                    "price_gold": _num(data.get("price_gold", data.get("price", 0)), 0),
                    "quantity": int(_num(data.get("quantity"), 1) or 1),
                    "item_type": data.get("item_type", "misc"),
                    "effects": data.get("effects") or {},
                    "consumable": bool(data.get("consumable", False)),
                }
            )
        return items

    def _public_npcs_context(
        self,
        state: SessionState,
        module_d: dict[str, Any],
        persisted_rows: list[Any] | None = None,
        *,
        visible_npc_ids: set[str] | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        module_map: dict[str, dict[str, Any]] = {}
        for spec in module_npcs(module_d):
            nid = str(spec.get("npc_id") or spec.get("actor_id") or "")
            if nid:
                module_map[nid] = spec
        persisted_map: dict[str, dict[str, Any]] = {}
        for row in persisted_rows or []:
            data = as_dict(row) if not isinstance(row, dict) else dict(row)
            nid = str(data.get("npc_id") or data.get("actor_id") or "")
            if not nid:
                continue
            persisted_state = as_dict(data.get("state") or data.get("state_json"))
            persisted_map[nid] = {**persisted_state, **data}
        live_map: dict[str, dict[str, Any]] = {}
        if isinstance(state.npcs, dict):
            for key, npc in state.npcs.items():
                data = (
                    npc.model_dump(mode="json")
                    if hasattr(npc, "model_dump")
                    else as_dict(npc)
                )
                nid = str(data.get("npc_id") or data.get("actor_id") or key or "")
                if nid:
                    if hasattr(npc, "is_dynamic"):
                        data["is_dynamic"] = bool(getattr(npc, "is_dynamic", False))
                    live_map[nid] = data
        ordered_ids = list(module_map.keys())
        for nid in list(live_map.keys()) + list(persisted_map.keys()):
            if nid not in ordered_ids:
                ordered_ids.append(nid)
        npcs: list[dict[str, Any]] = []
        shop_catalog: list[dict[str, Any]] = []
        current_room = str(state.current_room_id or "")
        for nid in ordered_ids:
            spec = module_map.get(nid) or {}
            persisted = persisted_map.get(nid) or {}
            live = live_map.get(nid) or {}
            merged = {**spec, **persisted, **live}
            merged["npc_id"] = nid
            merged["actor_id"] = merged.get("actor_id") or nid
            merged["status"] = str(merged.get("status") or "alive")
            merged["room_id"] = str(merged.get("room_id") or spec.get("room_id") or "")
            merged["attitude"] = str(merged.get("attitude") or "neutral")
            merged["name"] = merged.get("name") or nid
            merged["role"] = merged.get("role") or ""
            is_dynamic = bool(
                live.get("is_dynamic")
                or persisted.get("is_dynamic")
                or spec.get("is_dynamic")
                or (nid not in module_map)
            )
            visible_ok = visible_npc_ids is None or any(
                token in visible_npc_ids
                for token in (
                    nid,
                    str(merged.get("actor_id") or ""),
                    str(merged.get("name") or ""),
                )
                if token
            )
            present = bool(
                merged["room_id"] == current_room
                and merged["status"].lower() in {"alive", "active", ""}
                and visible_ok
            )
            shop_items = self._normalize_shop_items(merged.get("shop_items"))
            entry = {
                "npc_id": nid,
                "name": merged["name"],
                "role": merged["role"],
                "description": merged.get("description", ""),
                "room_id": merged["room_id"],
                "status": merged["status"],
                "attitude": merged["attitude"],
                "trust": merged.get("trust", 50),
                "hp": merged.get("hp"),
                "max_hp": merged.get("max_hp"),
                "ac": merged.get("ac"),
                "zone": merged.get("zone", "mid"),
                "skills": merged.get("skills") or {},
                "shop_items": shop_items,
                "is_dynamic": is_dynamic,
                "present_in_current_room": present,
                "present": present,
            }
            npcs.append(entry)
            if present:
                for item in shop_items:
                    catalog_item = dict(item)
                    catalog_item["seller_id"] = nid
                    catalog_item["seller_name"] = merged["name"]
                    shop_catalog.append(catalog_item)
        return npcs, shop_catalog

    @staticmethod
    def _public_companion_context(
        state: SessionState, scene_room_id: str | None = None
    ) -> dict[str, Any] | None:
        companion = state.companion
        if companion is None:
            return None
        data = companion.model_dump(mode="json")
        reference_room = str(scene_room_id or state.current_room_id or "")
        return {
            "companion_id": data.get("companion_id", "companion"),
            "name": data.get("name", ""),
            "role": data.get("role", ""),
            "personality": data.get("personality", ""),
            "status": data.get("status", "alive"),
            "room_id": data.get("room_id"),
            "hp": data.get("hp"),
            "max_hp": data.get("max_hp"),
            "san": data.get("san"),
            "max_san": data.get("max_san"),
            "mp": data.get("mp"),
            "max_mp": data.get("max_mp"),
            "ac": data.get("ac"),
            "speed": data.get("speed"),
            "trust": data.get("trust", 50),
            "skills": data.get("skills") or {},
            "attributes": data.get("attributes") or {},
            "zone": data.get("zone", "mid"),
            "conditions": data.get("conditions") or [],
            "inventory": data.get("inventory") or [],
            "present": bool(str(data.get("room_id") or "") == reference_room),
            "present_in_current_room": bool(
                str(data.get("room_id") or "") == reference_room
            ),
        }

    @staticmethod
    def _scene_room_id(state: SessionState, acting: str | None = "player") -> str:
        if acting == "companion" and state.companion is not None:
            return str(state.companion.room_id or state.current_room_id or "")
        return str(state.current_room_id or "")

    @staticmethod
    def _room_display_name(
        module_d: dict[str, Any], state: SessionState, room_id: Any
    ) -> str:
        rid = str(room_id or "")
        if not rid:
            return ""
        spec = room_by_id(module_d, rid)
        if spec and spec.get("name"):
            return str(spec["name"])
        dynamic = state_dynamic_rooms(state)
        if rid in dynamic and isinstance(dynamic[rid], dict) and dynamic[rid].get("name"):
            return str(dynamic[rid]["name"])
        if rid == str(state.current_room_id or ""):
            resolved = resolve_room_spec(module_d, state, rid)
            if resolved.get("name"):
                return str(resolved["name"])
        return rid

    @staticmethod
    def _companion_same_room(state: SessionState) -> bool:
        companion = state.companion
        if companion is None:
            return False
        return str(companion.room_id or "") == str(state.current_room_id or "")

    @staticmethod
    def _companion_name_aliases(companion: Any) -> list[str]:
        if companion is None:
            return []
        full = str(getattr(companion, "name", "") or "").strip()
        if not full:
            return []
        aliases = [full]
        for sep in ("·", "•", "・", " ", "-"):
            if sep in full:
                short = full.split(sep, 1)[0].strip()
                if short and short not in aliases:
                    aliases.append(short)
        return aliases

    def _player_yielded_to_companion(self, player_input: str, companion: Any) -> bool:
        text = str(player_input or "").strip()
        if not text:
            return False
        if _YIELD_TO_COMPANION_RE.search(text):
            return True
        for name in self._companion_name_aliases(companion):
            if not name or name not in text:
                continue
            escaped = re.escape(name)
            if re.search(rf"(让|叫|请|交给|轮到|由|换|该|问|跟|带)\s*{escaped}", text):
                return True
            if text.startswith(name) or re.match(rf"^(?:那|好|行)?[，,、\s]*{escaped}", text):
                return True
            after = text.split(name, 1)[1] if name in text else ""
            if re.match(r"^[，,、\s]*(?:你|去|来|看看|查查|问问|试|上|帮|处理|接|继续)", after):
                return True
            if re.search(r"(你来|你去|你去看|你查|你问|你试试|你上|帮忙|接手|负责|处理|看看|查查|问问)", after):
                return True
        return False

    @staticmethod
    def _turn_player_failure_level(results: list[Any] | None) -> str:
        """Return '' | 'fail' | 'fumble' for the player's failed check(s)."""
        level = ""
        for result in results or []:
            roll = getattr(result, "roll", None)
            if roll is None and isinstance(result, dict):
                roll = result.get("roll")
            if roll is None:
                continue
            data = (
                roll.model_dump(mode="json")
                if hasattr(roll, "model_dump")
                else as_dict(roll)
            )
            if not isinstance(data, dict) or not data:
                continue
            actor = str(data.get("actor_id") or "player").strip().casefold()
            if actor == "companion":
                continue
            tier = str(data.get("tier") or "").strip().lower()
            if bool(data.get("fumble")) or tier in {"fumble", "critical_failure"}:
                return "fumble"
            if (
                data.get("success") is False
                or tier in {"fail", "failure"}
            ):
                level = "fail"
        return level

    @staticmethod
    def _turn_had_player_failure(results: list[Any] | None) -> bool:
        return bool(TurnPipeline._turn_player_failure_level(results))

    @staticmethod
    def _turn_san_drop(state: SessionState, pre_san: Any) -> int:
        try:
            before = int(pre_san) if pre_san is not None else None
        except (TypeError, ValueError):
            before = None
        current = getattr(state.player, "san", None)
        if before is None or current is None:
            return 0
        try:
            return max(0, before - int(current))
        except (TypeError, ValueError):
            return 0

    def _player_handoff_decision(
        self,
        state: SessionState,
        *,
        acting: str,
        player_input: str = "",
        is_ooc: bool = False,
        results: list[Any] | None = None,
        old_room: str | None = None,
        pre_san: Any = None,
    ) -> tuple[bool, str]:
        """Decide fallback player -> companion handoff and its spotlight mode.

        Position rule: ``assist`` (same-room check retry / lend a hand) requires
        both characters in the same room.  Cross-room ordinary failures never
        hand off; cross-room fumbles / big SAN drops cut scenes (``scene_cut``)
        without moving anyone.
        """
        if acting != "player":
            return False, ""
        if str(state.status or "active") == "ended":
            return False, ""
        if not bool(getattr(state, "companion_enabled", True)):
            return False, ""
        companion = state.companion
        if companion is None or str(companion.status or "alive") != "alive":
            return False, ""
        if is_ooc:
            state.spotlight_actor = "player"
            state.active_turn_actor = "player"
            state.turn_phase = "awaiting_player"
            return False, ""
        same_room = str(companion.room_id or "") == str(state.current_room_id or "")
        turn_mode = "yield" if same_room else "scene_cut"
        if bool(getattr(state, "in_combat", False)):
            return True, turn_mode
        state.player_spotlight_actions = max(
            0, int(state.player_spotlight_actions or 0)
        ) + 1
        if self._player_yielded_to_companion(player_input, companion):
            return True, turn_mode
        failure_level = self._turn_player_failure_level(results)
        san_drop = self._turn_san_drop(state, pre_san)
        if same_room:
            if failure_level or san_drop >= 3:
                return True, "assist"
        elif failure_level == "fumble" or san_drop >= 3:
            return True, "scene_cut"
        room_changed = bool(
            old_room
            and str(state.current_room_id or "")
            and str(old_room) != str(state.current_room_id)
        )
        if room_changed and state.player_spotlight_actions >= 2:
            return True, turn_mode
        if state.player_spotlight_actions >= _MAX_SPOTLIGHT_STEPS:
            return True, turn_mode
        state.spotlight_actor = "player"
        state.active_turn_actor = "player"
        state.turn_phase = "awaiting_player"
        state.companion_consult_count = 0
        return False, ""

    def _should_handoff_to_companion(
        self,
        state: SessionState,
        *,
        acting: str,
        player_input: str = "",
        is_ooc: bool = False,
        results: list[Any] | None = None,
        old_room: str | None = None,
        pre_san: Any = None,
    ) -> bool:
        """Natural player -> companion spotlight handoff (never on every beat)."""
        should, _mode = self._player_handoff_decision(
            state,
            acting=acting,
            player_input=player_input,
            is_ooc=is_ooc,
            results=results,
            old_room=old_room,
            pre_san=pre_san,
        )
        return should

    def _companion_action_has_crisis(
        self, state: SessionState, results: list[Any] | None = None
    ) -> bool:
        if bool(getattr(state, "in_combat", False)):
            return True
        companion = state.companion
        if companion is not None and str(companion.status or "alive") != "alive":
            return True
        if str(state.player.status or "alive") != "alive":
            return True
        for result in results or []:
            roll = getattr(result, "roll", None)
            if roll is None and isinstance(result, dict):
                roll = result.get("roll")
            if roll is None:
                continue
            data = (
                roll.model_dump(mode="json")
                if hasattr(roll, "model_dump")
                else as_dict(roll)
            )
            if not isinstance(data, dict):
                continue
            tier = str(data.get("tier") or "").strip().lower()
            if bool(data.get("fumble")) or tier in {"fumble", "critical_failure"}:
                return True
        return False

    def _predict_gm_handoff_target(
        self,
        state: SessionState,
        *,
        acting: str,
        player_input: str,
        is_ooc: bool,
        results: list[Any] | None,
        old_room: str | None,
        pre_san: Any,
        request: dict[str, Any],
    ) -> dict[str, str] | None:
        """Only tell the GM about a next actor when a handoff is actually planned."""
        if str(state.status or "active") == "ended":
            return None
        companion = state.companion
        alive = bool(
            companion is not None and str(companion.status or "alive") == "alive"
        )
        if acting == "player":
            if not bool(getattr(state, "companion_enabled", True)) or not alive:
                return None
            if is_ooc:
                return None
            probe = _deep_copy(state)
            will_handoff = self._should_handoff_to_companion(
                probe,
                acting=acting,
                player_input=player_input,
                is_ooc=is_ooc,
                results=results,
                old_room=old_room,
                pre_san=pre_san,
            )
            if not will_handoff:
                return None
            name = str(companion.name or "队友") if companion is not None else "队友"
            return {"next_actor": "companion", "next_name": name, "prev_name": "你"}
        if acting == "companion" and request.get("companion_autonomous"):
            step = max(0, int(state.companion_spotlight_actions or 0)) + 1
            will_continue = (
                not bool(getattr(state, "in_combat", False))
                and step < _MAX_SPOTLIGHT_STEPS
                and bool(request.get("companion_continue_after"))
                and not self._companion_action_has_crisis(state, results)
            )
            if will_continue:
                return None
            prev_name = str(companion.name or "队友") if companion is not None else "队友"
            return {"next_actor": "player", "next_name": "你", "prev_name": prev_name}
        return self._preview_turn_handoff_target(state, acting=acting)

    def _last_companion_outcome(
        self, events: list[dict[str, Any]], companion: Any
    ) -> str:
        if not events:
            return ""
        comp_ids = {"companion"}
        if companion is not None:
            for raw in (
                getattr(companion, "actor_id", None),
                getattr(companion, "companion_id", None),
                getattr(companion, "name", None),
            ):
                token = str(raw or "").strip().casefold()
                if token:
                    comp_ids.add(token)

        def _payload(event: dict[str, Any]) -> dict[str, Any]:
            return as_dict(event.get("payload_json") or event.get("payload") or {})

        def _is_public(event: dict[str, Any]) -> bool:
            visibility = str(event.get("visibility") or "public").strip().lower()
            return visibility in {"", "public"}

        def _is_comp_action(event: dict[str, Any]) -> bool:
            event_type = str(event.get("event_type") or "")
            payload = _payload(event)
            if event_type == "companion_action":
                return True
            if event_type == "player_action":
                actor = str(
                    payload.get("actor_id") or payload.get("acting_entity_id") or ""
                ).strip().casefold()
                return actor in comp_ids or bool(payload.get("companion_autonomous"))
            return False

        last_turn = 0
        for event in events:
            if not _is_public(event) or not _is_comp_action(event):
                continue
            turn = _num(event.get("turn_seq"), 0)
            if turn > last_turn:
                last_turn = turn
        if last_turn <= 0:
            return ""
        dice_parts: list[str] = []
        clue_parts: list[str] = []
        narration = ""
        for event in events:
            if not _is_public(event) or _num(event.get("turn_seq"), 0) != last_turn:
                continue
            event_type = str(event.get("event_type") or "")
            payload = _payload(event)
            if event_type == "dice_roll":
                if bool(payload.get("is_hidden")):
                    continue
                skill = str(
                    payload.get("skill_name")
                    or payload.get("skill")
                    or payload.get("label")
                    or "检定"
                )
                tier = str(payload.get("tier") or "").strip().lower()
                if tier == "critical":
                    result = "大成功"
                elif tier == "fumble":
                    result = "大失败"
                elif tier in {"fail", "failure"} or payload.get("success") is False:
                    result = "失败"
                elif payload.get("success") is True:
                    result = "成功"
                else:
                    continue
                dice_parts.append(f"{skill}{result}")
            elif event_type == "clue_unlocked":
                title = str(payload.get("title") or payload.get("clue_id") or "").strip()
                if title:
                    clue_parts.append(title)
            elif event_type == "narration":
                text = str(payload.get("narration") or payload.get("text") or "").strip()
                if text:
                    narration = text
        parts: list[str] = []
        if dice_parts:
            parts.append("检定：" + "、".join(dice_parts[:4]))
        if clue_parts:
            parts.append("线索：" + "、".join(clue_parts[:3]))
        if narration:
            parts.append("KP结算：" + narration[:180])
        return ("上一动 " + "；".join(parts)) if parts else ""

    @staticmethod
    def _preview_turn_handoff_target(
        state: SessionState, *, acting: str
    ) -> dict[str, str] | None:
        """Predict who acts next without mutating state (for GM handoff context)."""
        companion = state.companion
        alive = bool(
            companion is not None and str(companion.status or "alive") == "alive"
        )
        if str(state.status or "active") == "ended":
            return None
        if acting == "companion":
            prev_name = (
                str(companion.name)
                if companion is not None and companion.name
                else "队友"
            )
            return {
                "next_actor": "player",
                "next_name": "你",
                "prev_name": prev_name,
            }
        if bool(state.companion_enabled) and alive and companion is not None:
            name = str(companion.name or "队友")
            return {
                "next_actor": "companion",
                "next_name": name,
                "prev_name": "你",
            }
        return None

    def _sanitize_handoff_line(
        self,
        raw: Any,
        *,
        state: SessionState,
        module_d: dict[str, Any] | None = None,
    ) -> str | None:
        """Keep only short, natural, spoiler-free KP handoff lines."""
        if not isinstance(raw, str):
            return None
        text = re.sub(r"\s+", " ", raw).strip()
        text = text.strip("`\"'“”‘’「」『』")
        if not text:
            return None
        if len(text) < 6 or len(text) > 32:
            return None
        if _HANDOFF_ROBOT_RE.search(text) or _HANDOFF_PROTOCOL_RE.search(text):
            return None
        if module_d is not None:
            try:
                from app.verifier import scan_epistemic_leak

                if scan_epistemic_leak(
                    text, module_d, state.model_dump(mode="json")
                ):
                    return None
            except Exception:
                pass
        return text

    @staticmethod
    def _extract_spotlight_switch(
        ops: list[Any] | None,
        results: list[Any] | None = None,
    ) -> dict[str, str] | None:
        """Return the last successful GM switch_spotlight directive, if any."""
        def _field(obj: Any, key: str, default: Any = None) -> Any:
            if isinstance(obj, dict):
                return obj.get(key, default)
            return getattr(obj, key, default)

        selected: dict[str, str] | None = None
        for result in results or []:
            if str(_field(result, "op", "") or "") != "switch_spotlight":
                continue
            if not bool(_field(result, "success", False)):
                continue
            delta = as_dict(_field(result, "state_delta", {}) or {})
            info = delta.get("spotlight_switched")
            if not isinstance(info, dict):
                continue
            to = str(info.get("to") or "").strip().lower()
            if to not in {"player", "companion"}:
                continue
            mode = str(info.get("mode") or "scene_cut").strip().lower()
            if mode not in {"assist", "scene_cut", "yield"}:
                mode = "scene_cut"
            selected = {
                "to": to,
                "mode": mode,
                "reason": str(info.get("reason") or ""),
            }
        if selected is not None:
            return selected
        for op in ops or []:
            if str(_field(op, "op", "") or "") != "switch_spotlight":
                continue
            params = as_dict(_field(op, "params", {}) or {})
            to = str(params.get("to") or "").strip().lower()
            if to not in {"player", "companion"}:
                continue
            mode = str(params.get("mode") or "scene_cut").strip().lower()
            if mode not in {"assist", "scene_cut", "yield"}:
                mode = "scene_cut"
            selected = {
                "to": to,
                "mode": mode,
                "reason": str(params.get("reason") or ""),
            }
        return selected

    def _apply_turn_handoff(
        self,
        state: SessionState,
        *,
        acting: str,
        handoff_line: str | None = None,
        module_d: dict[str, Any] | None = None,
        turn_seq: int | None = None,
        expected_next_actor: str | None = None,
        expected_next_name: str | None = None,
        spotlight_mode: str | None = None,
        spotlight_reason: str = "",
    ) -> dict[str, Any] | None:
        """Persist a turn handoff and synchronise spotlight bookkeeping."""
        target = self._preview_turn_handoff_target(state, acting=acting)
        if target is None:
            state.active_turn_actor = "player"
            state.spotlight_actor = "player"
            state.turn_phase = "awaiting_player"
            state.companion_consult_count = 0
            state.companion_spotlight_actions = 0
            flags = dict(state.flags or {})
            flags["spotlight_mode"] = ""
            flags["spotlight_reason"] = ""
            state.flags = flags
            return None
        next_actor = target["next_actor"]
        next_name = target["next_name"]
        if next_actor == "companion":
            state.active_turn_actor = "companion"
            state.spotlight_actor = "companion"
            state.turn_phase = (
                "combat_turn" if bool(getattr(state, "in_combat", False)) else "companion_turn"
            )
        else:
            state.active_turn_actor = "player"
            state.spotlight_actor = "player"
            state.turn_phase = "awaiting_player"
        state.player_spotlight_actions = 0
        state.companion_spotlight_actions = 0
        state.companion_consult_count = 0
        flags = dict(state.flags or {})
        if next_actor == "companion" and spotlight_mode:
            flags["spotlight_mode"] = spotlight_mode
            flags["spotlight_reason"] = str(spotlight_reason or "")
        elif next_actor == "player":
            flags["spotlight_mode"] = ""
            flags["spotlight_reason"] = ""
        state.flags = flags
        message = None
        if handoff_line:
            prediction_matches = (
                expected_next_actor is None or expected_next_actor == next_actor
            ) and (
                not expected_next_name or expected_next_name == next_name
            )
            if prediction_matches:
                message = self._sanitize_handoff_line(
                    handoff_line, state=state, module_d=module_d
                )
        if not message:
            style = _normalize_gm_style(
                getattr(state, "gm_style", DEFAULT_GM_STYLE)
            )
            lines = _HANDOFF_FALLBACK_LINES.get(style) or _HANDOFF_FALLBACK_LINES[
                "group_kp"
            ]
            pool = lines["companion" if next_actor == "companion" else "player"]
            seq = int(turn_seq if turn_seq is not None else (state.turn_number or 0))
            template = pool[max(0, seq - 1) % len(pool)] if pool else ""
            message = template.format(
                name=next_name,
                prev=target.get("prev_name") or "队友",
            )
        return {
            "next_actor": next_actor,
            "next_name": next_name,
            "message": message,
        }

    async def _session_events_safe(
        self, session_id: str, *, public_only: bool = False, limit: int = 500
    ) -> list[dict[str, Any]]:
        try:
            events = await self.repo.get_events(
                session_id, public_only=public_only, limit=limit
            )
            return list(events or [])
        except Exception:
            return []

    @staticmethod
    def _parse_event_witnesses(event: dict[str, Any]) -> list[str]:
        raw = event.get("witness_ids_json")
        if raw is None:
            raw = event.get("witness_ids")
        if raw is None:
            return []
        if isinstance(raw, str):
            text = raw.strip()
            if text.startswith("["):
                try:
                    parsed = json.loads(text)
                    if isinstance(parsed, list):
                        return [str(item) for item in parsed if item]
                except Exception:
                    pass
            return [text] if text else []
        if isinstance(raw, (list, tuple, set)):
            return [str(item) for item in raw if item]
        return [str(raw)] if raw else []

    def _companion_known_facts(
        self,
        state: SessionState,
        module_d: dict[str, Any],
        events: list[dict[str, Any]],
    ) -> set[tuple[str, str]]:
        try:
            from app.verifier.datalog import derive_knows

            pairs = derive_knows(state, module_d, events)
        except Exception:
            return set()
        companion = state.companion
        allowed = {"companion"}
        if companion is not None:
            for raw in (
                companion.actor_id,
                companion.companion_id,
                companion.name,
            ):
                token = str(raw or "").strip().casefold()
                if token:
                    allowed.add(token)
        return {
            (str(pair[0]), str(pair[1]))
            for pair in pairs
            if str(pair[0]).strip().casefold() in allowed
        }

    def _squad_public_context(
        self,
        state: SessionState,
        module_d: dict[str, Any],
        events: list[dict[str, Any]],
        *,
        persisted_npcs: list[Any] | None = None,
    ) -> dict[str, Any]:
        companion = state.companion
        if companion is None:
            return {}
        comp_room = str(companion.room_id or state.current_room_id or "")
        derived = self._state_derived_context(
            state,
            module_d,
            persisted_npcs=persisted_npcs,
            scene_room_id=comp_room,
            events=events,
            actor_id="companion",
        )
        comp_id = str(companion.actor_id or "companion")
        comp_name = str(companion.name or "")
        recent: list[dict[str, Any]] = []
        for event in events or []:
            if str(event.get("visibility") or "public") != "public":
                continue
            event_type = str(event.get("event_type") or "")
            if event_type not in {
                "narration",
                "player_action",
                "companion_action",
                "dice_roll",
                "clue_unlocked",
                "companion_speak",
                "director_trigger",
                "turn_handoff",
            }:
                continue
            witnesses = self._parse_event_witnesses(event)
            if witnesses:
                if comp_id not in witnesses and (
                    not comp_name or comp_name not in witnesses
                ):
                    continue
            else:
                location = str(event.get("location_id") or "")
                if location != comp_room:
                    continue
            payload = as_dict(
                event.get("payload_json") or event.get("payload")
            )
            text = ""
            if event_type == "narration":
                text = str(payload.get("narration") or payload.get("text") or "")
            elif event_type in {"player_action", "companion_action"}:
                raw_text = str(
                    payload.get("text") or payload.get("player_input") or ""
                )
                if event_type == "player_action" and payload.get("actor_id") == "companion":
                    text = f"队友行动：{raw_text}"
                elif event_type == "companion_action":
                    text = f"{payload.get('name') or comp_name or '队友'}行动：{raw_text}"
                else:
                    text = f"玩家行动：{raw_text}"
            elif event_type == "companion_speak":
                text = str(
                    payload.get("public_speech")
                    or payload.get("speech")
                    or payload.get("text")
                    or ""
                )
            elif event_type == "dice_roll":
                label = str(
                    payload.get("label")
                    or payload.get("skill")
                    or payload.get("skill_name")
                    or "检定"
                )
                result = str(payload.get("tier") or "")
                if payload.get("success") is True and not result:
                    result = "成功"
                if payload.get("success") is False and not result:
                    result = "失败"
                text = f"检定：{label} {result}".strip()
            elif event_type == "clue_unlocked":
                text = f"线索：{payload.get('title') or payload.get('clue_id') or ''}"
            elif event_type == "director_trigger":
                text = str(payload.get("text") or "")
            elif event_type == "turn_handoff":
                text = str(payload.get("message") or "")
            text = text.strip()
            if text:
                recent.append(
                    {
                        "turn_seq": event.get("turn_seq"),
                        "event_type": event_type,
                        "text": text[:320],
                    }
                )
        recent = recent[-8:]
        present_npcs: list[dict[str, Any]] = []
        for npc in derived.get("npcs") or []:
            data = as_dict(npc) if not isinstance(npc, dict) else npc
            if str(data.get("room_id") or "") != comp_room:
                continue
            if str(data.get("status") or "alive").lower() not in {"alive", "active", ""}:
                continue
            present_npcs.append(
                {
                    "npc_id": data.get("npc_id") or data.get("actor_id") or "",
                    "name": data.get("name") or "",
                    "role": data.get("role") or "",
                    "attitude": data.get("attitude") or "neutral",
                    "description": data.get("description") or "",
                    "present_in_current_room": True,
                }
            )
        player_room_name = self._room_display_name(
            module_d, state, state.current_room_id
        )
        companion_room_name = self._room_display_name(module_d, state, comp_room)
        known_pairs = self._companion_known_facts(state, module_d, events)
        known_fact_ids = {str(pair[1]) for pair in known_pairs}
        known_clues = []
        for clue in derived.get("discovered_clues") or []:
            data = as_dict(clue) if not isinstance(clue, dict) else clue
            clue_id = str(data.get("clue_id") or "")
            if not clue_id:
                continue
            if clue_id not in known_fact_ids:
                continue
            known_clues.append(data)
        return {
            "room": derived.get("room") or {},
            "visible_objects": derived.get("visible_objects") or [],
            "present_npcs": present_npcs,
            "recent_public_turns": recent,
            "recent_events_summary": "\n".join(item["text"] for item in recent),
            "known_clues": known_clues,
            "player_room_name": player_room_name,
            "companion_room_name": companion_room_name,
            "same_room": str(comp_room) == str(state.current_room_id or ""),
        }

    @staticmethod
    def _sync_squad_told_edges(state: SessionState, companion: Any) -> None:
        clue_ids: list[str] = []
        for entry in state.discovered_clues or []:
            if isinstance(entry, dict):
                cid = entry.get("clue_id") or entry.get("id")
            else:
                cid = entry
            if cid:
                clue_ids.append(str(cid))
        if not clue_ids:
            return
        flags = dict(state.flags or {})
        existing = list(flags.get("told_facts") or [])
        seen: set[tuple[str, str, str]] = set()
        for item in existing:
            if isinstance(item, dict):
                seen.add(
                    (
                        str(item.get("from") or item.get("speaker") or ""),
                        str(item.get("to") or item.get("listener") or ""),
                        str(item.get("fact") or item.get("fact_id") or ""),
                    )
                )
            elif isinstance(item, (list, tuple)) and len(item) >= 3:
                seen.add((str(item[0]), str(item[1]), str(item[2])))
        comp_id = str(getattr(companion, "actor_id", "") or "companion")
        changed = False
        for clue_id in dict.fromkeys(clue_ids):
            for source, target in (("player", comp_id), (comp_id, "player")):
                key = (source, target, clue_id)
                if key in seen:
                    continue
                seen.add(key)
                existing.append(
                    {"from": source, "to": target, "fact": clue_id}
                )
                changed = True
        if changed:
            flags["told_facts"] = existing
            state.flags = flags

    async def _persist_state_without_turn(
        self, session_id: str, state: SessionState
    ) -> None:
        payload = state.model_dump(mode="json")
        updater = getattr(self.repo, "update_snapshot_state", None)
        if callable(updater):
            await updater(session_id, payload)
        else:
            turns_fn = getattr(self.repo, "list_snapshot_turns", None)
            turns = await turns_fn(session_id) if callable(turns_fn) else []
            turn_seq = turns[-1] if turns else int(state.turn_number or 0)
            await self.repo.save_snapshot(session_id, turn_seq, payload)
        if self.cache is not None:
            try:
                await self.cache.delete_view(session_id)
            except Exception:
                logger.debug("View cache delete failed", exc_info=True)

    def _known_barriers_for_context(
        self, state: SessionState, module_d: dict[str, Any]
    ) -> list[dict[str, Any]]:
        unlocked_pairs = self._unlocked_door_pairs(state)
        rooms: list[dict[str, Any]] = []
        for room in module_rooms(module_d):
            rooms.append(room)
        for rid, dyn in state_dynamic_rooms(state).items():
            data = dict(dyn)
            data.setdefault("room_id", rid)
            rooms.append(data)
        seen: set[tuple[str, str, str]] = set()
        barriers: list[dict[str, Any]] = []
        for room in rooms:
            rid = str(room.get("room_id") or "")
            raw_exits = room.get("exits") or []
            if isinstance(raw_exits, dict):
                exit_list = []
                for dest, raw in raw_exits.items():
                    data = {**as_dict(raw), "to_room_id": as_dict(raw).get("to_room_id") or dest}
                    exit_list.append(data)
            elif isinstance(raw_exits, list):
                exit_list = [as_dict(exit_spec) for exit_spec in raw_exits]
            else:
                exit_list = []
            for exit_spec in exit_list:
                to_room = str(exit_spec.get("to_room_id") or "")
                if not to_room:
                    continue
                effective_locked = bool(exit_spec.get("locked", False)) and frozenset(
                    {rid, to_room}
                ) not in unlocked_pairs
                blocked = bool(
                    exit_spec.get("impassable")
                    or exit_spec.get("blocked")
                    or exit_spec.get("requires")
                )
                if not effective_locked and not blocked:
                    continue
                key = (rid, to_room, str(exit_spec.get("name") or to_room))
                if key in seen:
                    continue
                seen.add(key)
                barriers.append(
                    {
                        "from_room_id": rid,
                        "to_room_id": to_room,
                        "name": exit_spec.get("name") or to_room,
                        "locked": effective_locked,
                        "lock_key_item_id": exit_spec.get("lock_key_item_id")
                        or exit_spec.get("key_item_id"),
                        "lock_dc": exit_spec.get("lock_dc"),
                        "reason": "locked_door" if effective_locked else "impassable",
                        "description": exit_spec.get("description", ""),
                    }
                )
        return barriers

    @staticmethod
    def _public_module_for_gm(
        module_d: dict[str, Any], dynamic_rooms: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        try:
            return Narrator(None, module_d)._sanitize_public_module(
                module_d, dynamic_rooms or {}
            )
        except Exception:
            return {
                "id": module_d.get("id", ""),
                "title": module_d.get("title", ""),
                "ruleset": module_d.get("ruleset", ""),
                "start_room": module_d.get("start_room", ""),
                "rooms": [
                    {
                        "room_id": r.get("room_id"),
                        "name": r.get("name"),
                        "description": r.get("description", ""),
                        "exits": r.get("exits") or [],
                        "objects": r.get("objects") or [],
                    }
                    for r in module_rooms(module_d)
                ],
                "npcs": [],
                "companion_template": None,
            }

    def _state_derived_context(
        self,
        state: SessionState,
        module_d: dict[str, Any],
        persisted_npcs: list[Any] | None = None,
        *,
        scene_room_id: str | None = None,
        events: list[dict[str, Any]] | None = None,
        actor_id: str = "player",
    ) -> dict[str, Any]:
        player = self._public_player_context(state)
        try:
            from app.verifier.datalog import derive_visible_npcs

            visible_npc_ids = set(
                derive_visible_npcs(
                    state,
                    module_d,
                    events if events is not None else [],
                    str(actor_id or "player"),
                )
            )
        except Exception:
            visible_npc_ids = set()
        npcs, shop_catalog = self._public_npcs_context(
            state, module_d, persisted_npcs, visible_npc_ids=visible_npc_ids
        )
        dynamic_rooms = state_dynamic_rooms(state)
        current_room_id = str(scene_room_id or state.current_room_id or "")
        room_spec = resolve_room_spec(module_d, state, current_room_id)
        unlocked_pairs = self._unlocked_door_pairs(state)
        raw_exits = room_spec.get("exits") or []
        exits: list[dict[str, Any]] = []
        if isinstance(raw_exits, dict):
            exit_iter: list[dict[str, Any]] = []
            for dest, raw in raw_exits.items():
                data = {**as_dict(raw), "to_room_id": as_dict(raw).get("to_room_id") or dest}
                exit_iter.append(data)
        elif isinstance(raw_exits, list):
            exit_iter = [as_dict(x) for x in raw_exits]
        else:
            exit_iter = []
        for exit_spec in exit_iter:
            to_room = str(exit_spec.get("to_room_id") or "")
            if not to_room:
                continue
            locked = bool(exit_spec.get("locked", False)) and frozenset(
                {current_room_id, to_room}
            ) not in unlocked_pairs
            exits.append(
                {
                    "to_room_id": to_room,
                    "name": exit_spec.get("name") or to_room,
                    "locked": locked,
                    "lock_key_item_id": exit_spec.get("lock_key_item_id")
                    or exit_spec.get("key_item_id"),
                    "lock_dc": exit_spec.get("lock_dc"),
                    "description": exit_spec.get("description", ""),
                }
            )
        live_raw = (state.room_objects or {}).get(current_room_id) or {}
        live_map: dict[str, dict[str, Any]] = {}
        if isinstance(live_raw, dict):
            for key, value in live_raw.items():
                data = as_dict(value)
                live_map[str(data.get("object_id") or key)] = data
        elif isinstance(live_raw, list):
            for value in live_raw:
                data = as_dict(value)
                live_map[str(data.get("object_id") or "")] = data
        objects: list[dict[str, Any]] = []
        for raw_obj in room_spec.get("objects") or []:
            spec = as_dict(raw_obj)
            object_id = str(spec.get("object_id") or "")
            if not object_id:
                continue
            live_obj = live_map.get(object_id) or {}
            if live_obj.get("discovered") is False:
                continue
            grants_item, grants_gold, picked_up = _public_object_grants(
                spec, live_obj
            )
            entry = {
                "object_id": object_id,
                "name": spec.get("name") or live_obj.get("name") or object_id,
                "description": spec.get("description", ""),
                "locked": bool(live_obj.get("locked", spec.get("locked", False))),
                "interacted": bool(live_obj.get("interacted", False)),
                "picked_up": picked_up,
                "unclaimed": not picked_up,
                "lock_dc": spec.get("lock_dc"),
                "required_item_id": spec.get("required_item_id"),
            }
            if grants_gold > 0:
                entry["grants_gold"] = grants_gold
                if not picked_up:
                    entry["unclaimed_gold"] = grants_gold
            if grants_item is not None:
                item_meta = {
                    "item_id": grants_item.get("item_id") or "",
                    "name": grants_item.get("name") or grants_item.get("item_id") or "",
                }
                entry["grants_item"] = item_meta
                if not picked_up:
                    entry["unclaimed_item"] = item_meta
            objects.append(entry)
        room = {
            "room_id": current_room_id,
            "name": room_spec.get("name")
            or (state.flags or {}).get("room_name")
            or current_room_id,
            "description": room_spec.get("description", ""),
        }
        clocks: list[dict[str, Any]] = []
        for clock in (state.clocks or {}).values():
            data = (
                clock.model_dump(mode="json")
                if hasattr(clock, "model_dump")
                else as_dict(clock)
            )
            if not data:
                continue
            visibility = _clock_visibility(data)
            if visibility == "public":
                clocks.append(
                    {
                        "clock_id": data.get("clock_id"),
                        "title": data.get("title", ""),
                        "description": data.get("description", ""),
                        "ticks": clamp_int(data.get("ticks", 0), 0, 99, 0),
                        "max_ticks": clamp_int(data.get("max_ticks", 6), 1, 99, 6),
                        "visible": bool(data.get("visible", True)),
                        "visibility": "public",
                    }
                )
            else:
                # Hidden/foggy clocks keep their name and exact progress out
                # of the GM Story context as well as the player UI.
                clocks.append(
                    {
                        "clock_id": data.get("clock_id"),
                        "title": "",
                        "description": "",
                        "ticks": None,
                        "max_ticks": None,
                        "visible": visibility != "hidden",
                        "visibility": visibility,
                    }
                )
        discovered_ids = self._clue_ids(state)
        discovered_clues: list[dict[str, Any]] = []
        for clue in module_clues(module_d):
            cid = str(clue.get("clue_id") or "")
            if cid and cid in discovered_ids:
                discovered_clues.append(
                    {
                        "clue_id": cid,
                        "title": clue.get("title", ""),
                        "summary": clue.get("summary", ""),
                        "tier": clue.get("tier", "surface"),
                        "is_core": bool(clue.get("is_core", False)),
                        "room_id": clue.get("room_id", ""),
                    }
                )
        for cid in sorted(discovered_ids - {c.get("clue_id") for c in discovered_clues}):
            discovered_clues.append({"clue_id": cid, "title": cid, "summary": "", "tier": "surface"})
        valid_clues: list[dict[str, Any]] = []
        clue_locator_by_id: dict[str, str] = {}
        for raw_obj in room_spec.get("objects") or []:
            obj_spec = as_dict(raw_obj)
            reveals = str(obj_spec.get("reveals_clue_id") or "").strip()
            if reveals and reveals not in clue_locator_by_id:
                locator_name = str(
                    obj_spec.get("name") or obj_spec.get("object_id") or reveals
                )
                clue_locator_by_id[reveals] = f"调查「{locator_name}」"
        for clue in module_clues(module_d):
            cid = str(clue.get("clue_id") or "")
            if not cid or cid in discovered_ids:
                continue
            if str(clue.get("room_id") or "") != current_room_id:
                continue
            valid_clues.append(
                {
                    "clue_id": cid,
                    "room_id": current_room_id,
                    "locator": clue_locator_by_id.get(cid, "调查当前房间"),
                }
            )
        valid_clue_ids = [entry["clue_id"] for entry in valid_clues]
        companion = self._public_companion_context(state, current_room_id)
        public_state = self._narrator_public_state(
            state, module_d, visible_npc_ids=visible_npc_ids
        )
        if scene_room_id:
            public_state = dict(public_state)
            public_state["current_room_id"] = current_room_id
            public_state["companion"] = companion
        module_public = self._public_module_for_gm(module_d, dynamic_rooms)
        npc_map = {str(entry.get("npc_id")): entry for entry in npcs}
        state_public = {
            "session_id": state.session_id,
            "module_id": state.module_id,
            "ruleset": state.ruleset,
            "status": state.status,
            "turn_number": int(state.turn_number or 0),
            "current_room_id": current_room_id,
            "in_game_minutes": int(state.in_game_minutes or 1380),
            "player": player,
            "npcs": npc_map,
            "companion": companion,
            "discovered_clues": [c.get("clue_id") for c in discovered_clues],
            "unlocked_doors": list(state.unlocked_doors or []),
            "dynamic_rooms": dynamic_rooms,
            "clocks": clocks,
            "flags": {},
        }
        return {
            "player": player,
            "gold": player.get("gold", 0),
            "carried_gold": player.get("gold", 0),
            "inventory": player.get("inventory", []),
            "npcs": npcs,
            "shop_catalog": shop_catalog,
            "companion": companion,
            "room": room,
            "current_room_id": current_room_id,
            "current_room_name": room["name"],
            "current_room_description": room["description"],
            "visible_exits": exits,
            "visible_objects": objects,
            "known_barriers": self._known_barriers_for_context(state, module_d),
            "active_clocks": clocks,
            "discovered_clues": discovered_clues,
            "valid_clue_ids": valid_clue_ids,
            "valid_clues": valid_clues,
            "gm_style": _normalize_gm_style(getattr(state, "gm_style", DEFAULT_GM_STYLE)),
            "public_state": public_state,
            "module": module_public,
            "state": state_public,
            "dynamic_rooms": dynamic_rooms,
            "unlocked_doors": list(state.unlocked_doors or []),
            "in_game_minutes": int(state.in_game_minutes or 1380),
            "scene_room_id": current_room_id,
            "same_room": bool(self._companion_same_room(state)),
            "player_room_id": str(state.current_room_id or ""),
            "companion_room_id": (
                str(state.companion.room_id or "")
                if state.companion is not None
                else ""
            ),
            "spotlight_mode": str(
                (state.flags or {}).get("spotlight_mode") or ""
            ),
            "visible_npc_ids": sorted(visible_npc_ids),
        }

    async def _assemble_turn_context(
        self,
        session: Any,
        module_d: dict[str, Any],
        state: SessionState,
        *,
        player_input: str = "",
        acting: str = "player",
        turn_seq: int = 0,
        facts: list[Any] | None = None,
        rules_snippets: list[dict[str, Any]] | None = None,
        recent_public_turns: list[dict[str, Any]] | None = None,
        llm: Any = None,
    ) -> dict[str, Any]:
        session_id = getattr(session, "id", None) or str(session or "")
        seq = turn_seq or int(state.turn_number or 0)
        recent = recent_public_turns
        datalog_events: list[dict[str, Any]] = []
        if session_id:
            try:
                datalog_events = await self.repo.get_events(
                    session_id,
                    max_turn=max(0, seq - 1),
                    limit=500,
                )
            except Exception:
                datalog_events = []
        if recent is None and session_id:
            recent = self._recent_public_turns(datalog_events or [])
        recent = list(recent or [])[-6:]
        persisted_npcs: list[Any] = []
        if session_id:
            list_npcs = getattr(self.repo, "list_session_npcs", None)
            if callable(list_npcs):
                try:
                    persisted_npcs = await list_npcs(session_id)
                except Exception:
                    persisted_npcs = []
        state_fields = self._state_derived_context(
            state,
            module_d,
            persisted_npcs=persisted_npcs,
            scene_room_id=self._scene_room_id(state, acting),
            events=datalog_events,
            actor_id="companion" if str(acting) == "companion" else "player",
        )
        query = str(player_input or "").strip()
        recent_text = " ".join(
            str(turn.get("text") or "") for turn in recent[-2:] if isinstance(turn, dict)
        )
        if not query or len(query) < 3 or query in {"继续", "然后", "接着", "下一步", "接着来"}:
            query = f"{query} {recent_text[:220]}".strip() or recent_text[:300]
        memories: list[dict[str, Any]] = []
        if session_id:
            memories = await self._memory_recall(
                session_id, state, query, llm=llm, limit=6
            )
        pointers: list[dict[str, Any]] = []
        excerpts: list[dict[str, Any]] = []
        if session_id and seq > 1:
            pointers, excerpts = await self._collect_cold_history(
                session_id, player_input, seq
            )
        snippets = (
            list(rules_snippets or [])[:5]
            if rules_snippets is not None
            else self._rules_snippets(player_input, state.ruleset)[:5]
        )
        unpaid = []
        raw_unpaid = (state.flags or {}).get("unpaid_declined_items")
        if isinstance(raw_unpaid, list):
            for entry in raw_unpaid:
                data = as_dict(entry) if not isinstance(entry, dict) else entry
                if data:
                    unpaid.append(
                        {
                            key: data.get(key)
                            for key in ("item_id", "name", "seller_id", "turn_seq")
                            if data.get(key) is not None
                        }
                    )
        context: dict[str, Any] = {
            "turn_number": seq,
            "module_id": module_d.get("id", state.module_id),
            "module_title": module_d.get("title", ""),
            "ruleset": state.ruleset,
            "player_input": str(player_input or ""),
            "acting_entity_id": str(acting or "player"),
            "is_ooc": is_ooc_query(str(player_input or "")),
            "memory_entries": memories,
            "cold_history_pointers": pointers,
            "cold_history_excerpts": excerpts,
            "rules_snippets": snippets,
            "recent_public_turns": recent,
            "unpaid_declined_items": unpaid,
            "fail_forward": None,
            "_datalog_events": datalog_events,
        }
        context.update(state_fields)
        return context

    def _refresh_turn_context_from_state(
        self,
        context: dict[str, Any],
        state: SessionState,
        module_d: dict[str, Any],
    ) -> dict[str, Any]:
        if not isinstance(context, dict):
            context = {}
        existing_npcs = context.get("npcs") if isinstance(context.get("npcs"), list) else []
        acting = str(context.get("acting_entity_id") or "player")
        scene_room_id = self._scene_room_id(state, acting)
        state_fields = self._state_derived_context(
            state,
            module_d,
            persisted_npcs=existing_npcs,
            scene_room_id=scene_room_id,
            events=context.get("_datalog_events") or [],
            actor_id="companion" if str(acting) == "companion" else "player",
        )
        context.update(state_fields)
        context["scene_room_id"] = scene_room_id
        context["is_ooc"] = bool(
            context.get("is_ooc") or is_ooc_query(str(context.get("player_input") or ""))
        )
        unpaid = []
        raw_unpaid = (state.flags or {}).get("unpaid_declined_items")
        if isinstance(raw_unpaid, list):
            for entry in raw_unpaid:
                data = as_dict(entry) if not isinstance(entry, dict) else entry
                if data:
                    unpaid.append(
                        {
                            key: data.get(key)
                            for key in ("item_id", "name", "seller_id", "turn_seq")
                            if data.get(key) is not None
                        }
                    )
        context["unpaid_declined_items"] = unpaid
        return context

    # ------------------------------------------------------------------
    # Session creation
    # ------------------------------------------------------------------
    async def create_session(
        self,
        module_id: str | dict[str, Any] | None = None,
        character_sheet: dict[str, Any] | None = None,
        *,
        vault_id: str | None = None,
        seed: int | None = None,
        enable_companion: bool = True,
        companion_enabled: bool | None = None,
        allow_reaction_pause: bool = True,
        gm_style: str | None = None,
        llm: Any = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        if companion_enabled is not None:
            enable_companion = bool(companion_enabled)
        if isinstance(module_id, dict):
            payload = module_id
            module_id = payload.get("module_id") or payload.get("module")
            character_sheet = payload.get("character_sheet") or payload.get("sheet") or character_sheet
            vault_id = payload.get("vault_id", vault_id)
            seed = payload.get("seed", seed)
            if "companion_enabled" in payload:
                enable_companion = bool(payload.get("companion_enabled"))
            elif "enable_companion" in payload:
                enable_companion = bool(payload.get("enable_companion", enable_companion))
            allow_reaction_pause = bool(payload.get("allow_reaction_pause", allow_reaction_pause))
            gm_style = payload.get("gm_style", gm_style)
        if gm_style is None:
            gm_style = kwargs.get("gm_style", DEFAULT_GM_STYLE)
        gm_style = str(gm_style or DEFAULT_GM_STYLE).strip().lower()
        if gm_style not in GM_STYLES:
            raise InvalidRequest(
                f"gm_style must be one of {', '.join(GM_STYLES)}", code="invalid_gm_style"
            )
        module_id = str(module_id or "").strip()
        if not module_id:
            raise InvalidRequest("module_id is required")
        if vault_id and not character_sheet:
            try:
                vault_row = await self.repo.get_character(vault_id)
                if vault_row is not None:
                    character_sheet = _jsonable(get_field(vault_row, "sheet_json", default={}))
            except Exception:
                logger.debug("Vault inheritance lookup failed", exc_info=True)
        if not isinstance(character_sheet, dict) or not character_sheet:
            raise InvalidRequest("character_sheet is required")
        module_row = await self.repo.get_module(module_id)
        if module_row is None:
            raise ModuleNotFound(f"module {module_id!r} not found")
        module_d = _module_blueprint(module_row)
        ruleset = str(get_field(module_row, "ruleset", default=module_d.get("ruleset", "coc7e")))
        state = self._initial_state(
            module_d,
            character_sheet,
            ruleset=ruleset,
            seed=seed,
            enable_companion=enable_companion,
            allow_reaction_pause=allow_reaction_pause,
            gm_style=gm_style,
        )
        row = await self.repo.create_session(
            module_id=module_id,
            ruleset=ruleset,
            player_state=state.player.model_dump(mode="json"),
            snapshot=state.model_dump(mode="json"),
            player_vault_id=vault_id,
            seed=seed,
        )
        state.session_id = row.id
        sync_npcs = getattr(self.repo, "sync_session_npcs", None)
        if callable(sync_npcs):
            try:
                await sync_npcs(row.id, state.npcs, 0)
            except Exception:
                logger.debug("Initial session_npcs sync failed", exc_info=True)
        companion_name = ""
        if state.companion is not None:
            companion_name = str(getattr(state.companion, "name", "") or "").strip()
        if not companion_name:
            template = module_d.get("companion_template") or {}
            if isinstance(template, dict):
                companion_name = str(template.get("name") or "").strip()
        opening = resolve_opening_narration(module_d, module_id=module_id)
        if not opening:
            teaser = str(module_d.get("teaser") or module_d.get("title") or "").strip()
            opening = (
                f"你站在{room_by_id(module_d, state.current_room_id).get('name', '故事的开端')}。"
                f"{teaser[:120]}\n\n空气里有某种尚未说出口的东西。你准备从哪里开始？"
            )
        opening_messages = resolve_opening_messages(
            module_d,
            module_id=module_id,
            gm_style=gm_style,
            companion_name=companion_name,
            include_companion=state.companion is not None,
        )
        if not opening_messages and opening:
            opening_messages = [{"role": "kp", "text": opening}]
        await self._append_opening_messages(
            row.id, state, opening_messages, gm_style=gm_style, replace=False
        )
        cards = self.director.action_cards(state.model_dump(mode="json"), module_d)
        view = await self.build_session_view(row.id, use_cache=False)
        if self.cache is not None:
            try:
                await self.cache.set_view(row.id, view)
                await self.cache.set_json(
                    f"ml:opening:{row.id}",
                    {
                        "opening_narration": opening,
                        "opening_messages": opening_messages,
                        "gm_style": gm_style,
                    },
                    1800,
                )
            except Exception:
                logger.debug("View cache warm failed", exc_info=True)
        result: dict[str, Any] = {
            "session_id": row.id,
            "session": view,
            "opening_narration": opening,
            "opening_messages": opening_messages,
            "action_cards": cards,
        }
        for key in (
            "companion_enabled",
            "active_turn_actor",
            "turn_phase",
            "same_room",
            "player_room_name",
            "companion_room_name",
            "squad_chat",
            "spotlight_actor",
            "player_spotlight_actions",
            "companion_spotlight_actions",
            "max_spotlight_steps",
        ):
            if isinstance(view, dict) and key in view:
                result[key] = view[key]
        return result

    async def _append_opening_messages(
        self,
        session_id: str,
        state: SessionState,
        messages: list[dict[str, Any]],
        *,
        gm_style: str,
        replace: bool,
    ) -> None:
        if not messages:
            return
        companion_name = ""
        companion_id = "companion"
        if state.companion is not None:
            companion_name = str(getattr(state.companion, "name", "") or "").strip()
            companion_id = str(
                getattr(state.companion, "companion_id", "") or "companion"
            )
        witnesses = _witness_ids(state, state.current_room_id)
        events: list[dict[str, Any]] = []
        for index, raw in enumerate(messages):
            if not isinstance(raw, dict):
                continue
            role = str(raw.get("role") or "kp").strip().lower()
            text = str(raw.get("text") or "").strip()
            if not text:
                continue
            if role == "companion":
                speaker = str(
                    raw.get("speaker") or raw.get("name") or companion_name or "队友"
                ).strip()
                events.append(
                    _event(
                        "opening_message",
                        {
                            "role": "companion",
                            "text": text,
                            "speaker": speaker,
                            "name": speaker,
                            "companion_id": companion_id,
                            "style": gm_style,
                        },
                        actor_id="companion",
                        location_id=state.current_room_id,
                        witness_ids=witnesses,
                        event_index=index,
                        turn_seq=0,
                    )
                )
            else:
                speaker = str(raw.get("speaker") or "KP").strip() or "KP"
                events.append(
                    _event(
                        "opening_message",
                        {
                            "role": "kp",
                            "text": text,
                            "speaker": speaker,
                            "style": gm_style,
                        },
                        actor_id="narrator",
                        location_id=state.current_room_id,
                        witness_ids=witnesses,
                        event_index=index,
                        turn_seq=0,
                    )
                )
        if not events:
            return
        try:
            if replace:
                replacer = getattr(self.repo, "replace_opening_events", None)
                if callable(replacer):
                    await replacer(session_id, events, turn_seq=0)
                else:
                    await self.repo.append_events(session_id, 0, events)
            else:
                append = getattr(self.repo, "append_events", None)
                if callable(append):
                    await append(session_id, 0, events)
        except Exception:
            logger.warning("Opening message events write failed", exc_info=True)

    def _build_player(self, ruleset: str, sheet: dict[str, Any]) -> CharacterState:
        payload = _jsonable(sheet)
        payload.setdefault("ruleset", ruleset)
        payload["actor_id"] = "player"
        if payload.get("max_hp") and isinstance(payload.get("attributes"), dict):
            try:
                return CharacterState.model_validate(payload)
            except Exception:
                pass
        derived: dict[str, Any] = {}
        try:
            from app.rules import derive_character

            derived = derive_character(ruleset, payload) or {}
        except Exception:
            try:
                from app.rules.coc7e import derive_coc7e

                derived = derive_coc7e(payload) if ruleset == "coc7e" else {}
            except Exception:
                derived = {}
            if not derived:
                try:
                    from app.rules.dnd5e import derive_dnd5e  # type: ignore

                    derived = derive_dnd5e(payload) if ruleset == "dnd5e" else {}
                except Exception:
                    derived = {}
        if not isinstance(derived, dict) or not derived:
            raise InvalidRequest("character_sheet could not be derived for this ruleset")
        merged = {**payload, **derived}
        merged["actor_id"] = "player"
        merged["ruleset"] = ruleset
        try:
            return CharacterState.model_validate(merged)
        except Exception as exc:
            raise InvalidRequest(f"invalid character_sheet: {exc}") from exc

    def _initial_state(
        self,
        module_d: dict[str, Any],
        character_sheet: dict[str, Any],
        *,
        ruleset: str,
        seed: int | None,
        enable_companion: bool,
        allow_reaction_pause: bool,
        gm_style: str = DEFAULT_GM_STYLE,
    ) -> SessionState:
        rooms = module_rooms(module_d)
        start_room = str(module_d.get("start_room") or (rooms[0].get("room_id") if rooms else "") or "")
        player = self._build_player(ruleset, character_sheet)
        starting_inventory = module_d.get("starting_inventory") or []
        if starting_inventory:
            inventory = [item.model_dump(mode="json") for item in player.inventory]
            existing_ids = {str(item.get("item_id")) for item in inventory}
            for item in starting_inventory:
                item = as_dict(item) if not isinstance(item, dict) else item
                if item and str(item.get("item_id") or item.get("name")) not in existing_ids:
                    inventory.append(item)
            player = CharacterState.model_validate(
                {**player.model_dump(mode="json"), "inventory": inventory}
            )
        npcs: dict[str, NPCState] = {}
        room_objects: dict[str, Any] = {}
        for spec in module_npcs(module_d):
            npc_id = str(spec.get("npc_id") or "")
            if not npc_id:
                continue
            npcs[npc_id] = NPCState.model_validate(
                {
                    **spec,
                    "actor_id": npc_id,
                    "npc_id": npc_id,
                    "room_id": spec.get("room_id") or start_room,
                    "status": spec.get("status", "alive"),
                }
            )
        for room in rooms:
            room_id = str(room.get("room_id") or "")
            objects: dict[str, Any] = {}
            for obj in room.get("objects") or []:
                obj = as_dict(obj)
                object_id = str(obj.get("object_id") or "")
                if not object_id:
                    continue
                objects[object_id] = InteractiveObjectState.model_validate(
                    {
                        "object_id": object_id,
                        "name": obj.get("name") or object_id,
                        "description": obj.get("description", ""),
                        "locked": bool(obj.get("locked", False)),
                        "discovered": True,
                        "interacted": False,
                        "reveals_clue_id": obj.get("reveals_clue_id"),
                        "metadata": {"lock_dc": obj.get("lock_dc"), "key_item_id": obj.get("key_item_id")},
                    }
                )
            room_objects[room_id] = objects
        clocks: dict[str, ClockState] = {}
        for spec in module_clocks(module_d):
            clock_id = str(spec.get("clock_id") or "")
            if not clock_id:
                continue
            clock_title = str(spec.get("title") or clock_id)
            clocks[clock_id] = ClockState(
                clock_id=clock_id,
                title=clock_title,
                ticks=clamp_int(spec.get("start_ticks", 0), 0, 99, 0),
                max_ticks=clamp_int(spec.get("max_ticks", 6), 1, 99, 6),
                description=str(spec.get("description") or ""),
                visible=bool(spec.get("visible", True)),
                visibility=infer_clock_visibility(
                    clock_id,
                    clock_title,
                    ruleset=ruleset,
                    explicit=spec.get("visibility"),
                    visible=spec.get("visible", True),
                ),
            )
        companion = None
        if enable_companion:
            companion = self._initial_companion(module_d, start_room)
        start_minute = clamp_int(module_d.get("start_minute", 1380), 0, 100_000, 1380)
        return SessionState(
            session_id="",
            module_id=str(module_d.get("id") or ""),
            ruleset=ruleset,
            status="active",
            turn_number=0,
            current_room_id=start_room,
            zone_map={},
            in_combat=False,
            player=player,
            npcs=npcs,
            companion=companion,
            discovered_clues=[],
            unlocked_doors=[],
            room_objects=room_objects,
            clocks=clocks,
            flags={
                "enable_companion": bool(enable_companion),
                "allow_reaction_pause": bool(allow_reaction_pause),
                "seed": seed,
                "_last_clue_turn": 0,
                "_stall_count": 0,
                "_clock_minute_marker": start_minute,
            },
            pending_reaction=None,
            ending_id=None,
            in_game_minutes=start_minute,
            gm_style=gm_style if gm_style in GM_STYLES else DEFAULT_GM_STYLE,
            companion_enabled=bool(enable_companion),
            active_turn_actor="player",
            turn_phase="awaiting_player",
            companion_consult_count=0,
            squad_chat=[],
            spotlight_actor="player",
            player_spotlight_actions=0,
            companion_spotlight_actions=0,
        )

    def _initial_companion(self, module_d: dict[str, Any], start_room: str) -> CompanionState | None:
        template = module_companion(module_d)
        if not template or not template.get("name"):
            return None
        data = {
            "actor_id": "companion",
            "companion_id": template.get("companion_id", "companion"),
            "name": template.get("name", ""),
            "role": template.get("role", ""),
            "personality": template.get("personality", ""),
            "status": "alive",
            "room_id": start_room,
            "hp": clamp_int(template.get("hp", 10), 0, 999, 10),
            "max_hp": clamp_int(template.get("max_hp", 10), 1, 999, 10),
            "san": template.get("san"),
            "max_san": template.get("max_san"),
            "ac": clamp_int(template.get("ac", 12), 1, 99, 12),
            "speed": clamp_int(template.get("speed", 30), 0, 999, 30),
            "trust": clamp_int(template.get("trust", 50), 0, 100, 50),
            "skills": template.get("skills") or {},
            "attributes": template.get("attributes") or {},
            "inventory": template.get("inventory") or [],
        }
        try:
            return CompanionState.model_validate(data)
        except Exception:
            logger.warning("Companion template failed validation", exc_info=True)
            return None

    # ------------------------------------------------------------------
    # Strictly sanitised session view
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # Read-only out-of-character "ask KP" endpoint
    # ------------------------------------------------------------------
    def _ask_kp_public_context(
        self,
        state: SessionState,
        module_d: dict[str, Any],
        events: list[dict[str, Any]],
    ) -> dict[str, Any]:
        player = self._public_player_context(state)
        inventory = [
            {
                "name": str(item.get("name") or item.get("item_id") or ""),
                "quantity": int(_num(item.get("quantity"), 1) or 1),
                "item_type": str(item.get("item_type") or "misc"),
                "description": str(item.get("description") or "")[:240],
            }
            for item in (player.get("inventory") or [])
            if str(item.get("name") or item.get("item_id") or "").strip()
        ]
        public_player = {
            key: player.get(key)
            for key in (
                "name", "ruleset", "occupation", "class_name", "race", "level",
                "status", "hp", "max_hp", "san", "max_san", "mp", "max_mp",
                "luck", "gold", "ac", "speed", "temp_hp", "attributes", "skills",
                "conditions", "known_spells", "spell_slots", "max_spell_slots",
                "class_resource", "max_class_resource", "class_resource_name",
                "concentration",
            )
        }
        public_player["inventory"] = inventory
        carried_gold = int(_num(player.get("gold"), 0))
        public_player["gold"] = carried_gold
        public_player["carried_gold"] = carried_gold
        public_player["gold_note"] = (
            "当前随身现金（含开局自带零钱与已经领取的预付款/报酬）；"
            "桌上尚未领取的物件与现金不计入，需要交互收下后才会入账。"
        )
        room = self._public_room(state, module_d)
        public_objects = []
        for obj in room.get("objects") or []:
            entry = {
                "name": obj.get("name", ""),
                "description": obj.get("description", "")[:240],
                "locked": bool(obj.get("locked", False)),
                "interacted": bool(obj.get("interacted", False)),
                "picked_up": bool(obj.get("picked_up", False)),
                "unclaimed": bool(obj.get("unclaimed", not obj.get("picked_up", False))),
            }
            if obj.get("grants_gold") is not None:
                entry["grants_gold"] = int(_num(obj.get("grants_gold"), 0))
            if obj.get("unclaimed_gold") is not None:
                entry["unclaimed_gold"] = int(_num(obj.get("unclaimed_gold"), 0))
            if isinstance(obj.get("grants_item"), dict):
                entry["grants_item"] = {
                    "item_id": obj["grants_item"].get("item_id", ""),
                    "name": obj["grants_item"].get("name", ""),
                }
            if isinstance(obj.get("unclaimed_item"), dict):
                entry["unclaimed_item"] = {
                    "item_id": obj["unclaimed_item"].get("item_id", ""),
                    "name": obj["unclaimed_item"].get("name", ""),
                }
            public_objects.append(entry)
        public_room = {
            "room_id": room.get("room_id"),
            "name": room.get("name"),
            "description": room.get("description", ""),
            "objects": public_objects,
            "exits": [
                {
                    "name": item.get("name", ""),
                    "locked": bool(item.get("locked", False)),
                }
                for item in (room.get("exits") or [])
            ],
        }
        present_npcs = []
        for npc in self._public_npcs(state, module_d, events=events):
            status = str(npc.get("status") or "alive").lower()
            if status not in {"alive", "active", ""}:
                continue
            present_npcs.append(
                {
                    "name": npc.get("name", ""),
                    "role": npc.get("role", ""),
                    "status": npc.get("status", "alive"),
                    "attitude": npc.get("attitude", "neutral"),
                    "description": str(npc.get("description") or "")[:240],
                    "shop_items": [
                        {
                            "name": item.get("name", ""),
                            "price_gold": item.get("price_gold", 0),
                        }
                        for item in (npc.get("shop_items") or [])
                    ],
                }
            )
        companion_ctx = self._public_companion_context(state)
        present_companion = None
        if (
            companion_ctx
            and str(companion_ctx.get("status") or "alive").lower() in {"alive", "active", ""}
            and companion_ctx.get("present_in_current_room")
        ):
            present_companion = {
                "name": companion_ctx.get("name", ""),
                "role": companion_ctx.get("role", ""),
                "status": companion_ctx.get("status", "alive"),
            }
        clues = self._public_clues(state, module_d, events)
        unlocked_clues = [
            {
                "title": str(clue.get("title") or ""),
                "summary": str(clue.get("summary") or ""),
                "tier": str(clue.get("tier") or "surface"),
                "ref": clue.get("ref"),
            }
            for clue in clues
        ]
        recent = []
        for turn in self._recent_public_turns(events or [])[-4:]:
            recent.append(
                {
                    "turn_seq": int(_num(turn.get("turn_seq"), 0)),
                    "text": str(turn.get("text") or "")[:350],
                }
            )
        return {
            "session_id": state.session_id,
            "rule_set": state.ruleset,
            "turn_seq": int(state.turn_number or 0),
            "in_game_minutes": int(state.in_game_minutes or 1380),
            "clock_label": clock_label(state.in_game_minutes),
            "gm_style": _normalize_gm_style(getattr(state, "gm_style", DEFAULT_GM_STYLE)),
            "player": public_player,
            "carried_gold": carried_gold,
            "gold_note": public_player["gold_note"],
            "current_room": public_room,
            "present_npcs": present_npcs,
            "present_companion": present_companion,
            "unlocked_clues": unlocked_clues,
            "recent_public_turns": recent,
        }

    def _ask_kp_rule_citations(self, question: str, ruleset: str) -> list[dict[str, Any]]:
        q = str(question or "").strip()
        if not q:
            return []
        lower = q.lower()
        extras: list[str] = []
        generic = False
        if ruleset == "dnd5e":
            if _has_any_str(lower, ("检定", "check", "技能", "属性", "熟练")):
                generic = True
                extras.extend(["属性检定", "技能检定", "Ability Checks", "Skills"])
            if _has_any_str(lower, ("优势", "劣势", "advantage", "disadv")):
                generic = True
                extras.extend(["优势 劣势", "Advantage and Disadvantage"])
            if "豁免" in lower or "save" in lower:
                generic = True
                extras.extend(["豁免检定", "Saving Throws"])
            if _has_any_str(lower, ("法术", "施法", "spell")):
                extras.append("Spellcasting")
        else:
            if _has_any_str(lower, ("孤注", "push")):
                generic = True
                extras.extend(["孤注一掷", "Pushed Rolls"])
            if _has_any_str(lower, ("检定", "check", "技能")):
                generic = True
                extras.extend(["核心检定", "成功等级", "技能检定"])
            if "幸运" in lower or "luck" in lower:
                generic = True
                extras.append("幸运")
            if _has_any_str(lower, ("理智", "san", "疯狂")):
                generic = True
                extras.extend(["理智", "疯狂"])
        query = " ".join([q] + extras).strip()
        try:
            from app.rules import srd_data

            primary = srd_data.search_rules(query, ruleset=ruleset, category="rule", limit=6)
            fallback = srd_data.search_rules(query, ruleset=ruleset, category="all", limit=6)
        except Exception:
            logger.debug("Ask-KP rule search failed", exc_info=True)
            return []

        def score_of(item: Any) -> float:
            try:
                return float(as_dict(item).get("score") or 0.0)
            except (TypeError, ValueError):
                return 0.0

        primary_list = [as_dict(item) for item in (primary or [])]
        fallback_list = [as_dict(item) for item in (fallback or [])]
        if generic and primary_list and score_of(primary_list[0]) >= 5.0:
            ordered = primary_list + sorted(fallback_list, key=score_of, reverse=True)
        else:
            ordered = sorted(primary_list + fallback_list, key=score_of, reverse=True)
        citations: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in ordered:
            title = str(item.get("zh_title") or item.get("title") or "").strip()
            details = as_dict(item.get("details"))
            text = str(
                item.get("summary")
                or item.get("content")
                or details.get("summary")
                or details.get("content")
                or ""
            ).strip()
            if not title and not text:
                continue
            key = str(item.get("id") or item.get("title") or title)
            if key in seen:
                continue
            seen.add(key)
            citations.append(
                {
                    "title": title or str(item.get("title") or ""),
                    "text": text[:600],
                    "source_book": str(item.get("source_book") or details.get("source_book") or ""),
                    "page_num": item.get("page_num", details.get("page_num")),
                    "category": str(item.get("category") or ""),
                    "ruleset": str(item.get("ruleset") or ruleset),
                    "score": round(score_of(item), 2),
                }
            )
            if len(citations) >= 3:
                break
        return citations

    def _ask_kp_guard_answer(
        self,
        answer: str,
        module_d: dict[str, Any],
        state: SessionState,
    ) -> str:
        text = str(answer or "").strip()
        if not text:
            return ""
        state_json = state.model_dump(mode="json")
        try:
            from app.verifier import redact_epistemic_leak, scan_epistemic_leak

            if scan_epistemic_leak(text, module_d, state_json):
                text = redact_epistemic_leak(text, module_d, state_json)
        except Exception:
            logger.debug("Ask-KP epistemic scan failed", exc_info=True)
        try:
            discovered = self._clue_ids(state)
            for clue in module_clues(module_d):
                cid = str(clue.get("clue_id") or "")
                if cid in discovered:
                    continue
                title = str(clue.get("title") or "").strip()
                if len(title) >= 4 and title in text:
                    text = text.replace(title, "〔未解锁内容已屏蔽〕")
        except Exception:
            pass
        text = re.sub(r"\s+", " ", text).strip()
        return text[:900]

    def _ask_kp_deterministic_answer(
        self,
        question: str,
        context: dict[str, Any],
        ruleset: str,
        citations: list[dict[str, Any]],
    ) -> str:
        lower = str(question or "").lower()
        player = context.get("player") or {}
        gold = int(_num(player.get("gold"), 0))
        currency = "美元" if ruleset == "coc7e" else "金币"
        inventory = list(player.get("inventory") or [])
        item_names: list[str] = []
        for item in inventory:
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            qty = int(_num(item.get("quantity"), 1) or 1)
            item_names.append(f"{name}×{qty}" if qty > 1 else name)
        inventory_text = "、".join(item_names) if item_names else "什么都没有"

        money_intent = _has_any_str(
            lower,
            (
                "多少钱", "多少美元", "多少金币", "现金", "美元", "金币", "资金",
                "身上有多少钱", "gold", "money", "how much",
            ),
        )
        inv_intent = _has_any_str(
            lower,
            (
                "背包", "行囊", "物品栏", "身上有", "带着", "带了什么", "有什么东西",
                "什么东西", "随身物品", "装备", "道具", "inventory", "bag", "pack", "items",
            ),
        )
        where_intent = _has_any_str(
            lower,
            (
                "在哪", "哪里", "位置", "周围", "附近", "当前地点", "什么地方",
                "这儿是", "这里是什么", "在场", "有什么人", "有谁", "谁在",
                "where am i", "where are we", "surroundings", "who is here",
            ),
        )
        clue_intent = _has_any_str(
            lower,
            ("线索", "查到", "查获", "发现了什么", "调查进展", "已知线索", "clue", "clues"),
        )
        rules_intent = _ask_kp_is_rules_question(question)
        parts: list[str] = []

        room = context.get("current_room") or {}
        unclaimed_gold_items: list[tuple[str, int]] = []
        for obj in room.get("objects") or []:
            if not isinstance(obj, dict) or obj.get("picked_up"):
                continue
            amount = int(_num(obj.get("unclaimed_gold", 0), 0))
            if amount > 0:
                unclaimed_gold_items.append(
                    (str(obj.get("name") or "桌上物件"), amount)
                )

        if money_intent and inv_intent:
            parts.append(
                f"你现在随身带着 {gold} {currency}（当前随身现金），背包里有：{inventory_text}。"
            )
        elif money_intent:
            parts.append(f"你现在随身带着 {gold} {currency}（当前随身现金）。")
        elif inv_intent:
            parts.append(f"你的背包里有：{inventory_text}。")
        if money_intent and unclaimed_gold_items:
            desk = "、".join(
                f"「{name}」里尚未领取的 {amount} {currency}"
                for name, amount in unclaimed_gold_items
            )
            parts.append(f"桌上还有{desk}，收下后才会加进随身现金。")

        if where_intent:
            room = context.get("current_room") or {}
            room_name = str(room.get("name") or room.get("room_id") or "当前房间")
            objects = [
                str(obj.get("name") or "").strip()
                for obj in (room.get("objects") or [])
                if str(obj.get("name") or "").strip()
            ]
            people = [
                str(npc.get("name") or "").strip()
                for npc in (context.get("present_npcs") or [])
                if str(npc.get("name") or "").strip()
            ]
            companion = context.get("present_companion") or {}
            if companion.get("name"):
                people.append(str(companion.get("name")))
            where_text = f"你现在在「{room_name}」。"
            where_text += (
                "眼前能看到的物件有：" + "、".join(objects) + "。"
                if objects
                else "眼前没看到什么特别的物件。"
            )
            where_text += (
                "在场的人有：" + "、".join(people) + "。"
                if people
                else "周围没有其他活人。"
            )
            parts.append(where_text)

        if clue_intent:
            clues = list(context.get("unlocked_clues") or [])
            if clues:
                pieces = []
                for clue in clues[:6]:
                    title = str(clue.get("title") or "").strip()
                    summary = str(clue.get("summary") or "").strip()
                    if title and summary:
                        pieces.append(f"{title}（{summary[:60]}）")
                    elif title:
                        pieces.append(title)
                tail = f"等共 {len(clues)} 条" if len(clues) > 6 else ""
                parts.append("目前已查到 " + str(len(clues)) + " 条线索：" + "；".join(pieces) + tail + "。")
            else:
                parts.append("目前还没有查到已解锁的线索。")

        if rules_intent:
            if ruleset == "coc7e":
                if _has_any_str(lower, ("检定", "孤注", "check", "push")) or not citations:
                    rule_text = (
                        "CoC 7e 的检定掷百分骰（d100），不超过技能值算普通成功，"
                        "不超过一半算困难成功、五分之一算极难成功；失败后可以花幸运补差额，"
                        "或孤注一掷重掷一次，但必须说明新做法，再失败代价会升级"
                        "（大失败和隐藏检定不能推）。"
                    )
                else:
                    rule_text = "规则库里的相关条目：" + "；".join(
                        f"{c.get('title')}——{str(c.get('text') or '')[:90]}" for c in citations[:2]
                    ) + "。"
            else:
                if _has_any_str(lower, ("检定", "优势", "劣势", "豁免", "check", "advantage", "disadv", "save")) or not citations:
                    rule_text = (
                        "D&D 5e 的检定掷 d20，加上对应属性调整值和熟练加值，达到或超过 DC 即成功；"
                        "优势/劣势是掷两颗 d20 取高/取低，二者同时存在时互相抵消。"
                        "豁免检定同理；D&D 5e 没有 CoC 的孤注一掷机制。"
                    )
                else:
                    rule_text = "规则库里的相关条目：" + "；".join(
                        f"{c.get('title')}——{str(c.get('text') or '')[:90]}" for c in citations[:2]
                    ) + "。"
            parts.append(rule_text)

        if not parts:
            room = context.get("current_room") or {}
            room_name = str(room.get("name") or room.get("room_id") or "当前房间")
            objects = [
                str(obj.get("name") or "").strip()
                for obj in (room.get("objects") or [])
                if str(obj.get("name") or "").strip()
            ]
            people = [
                str(npc.get("name") or "").strip()
                for npc in (context.get("present_npcs") or [])
                if str(npc.get("name") or "").strip()
            ]
            companion = context.get("present_companion") or {}
            if companion.get("name"):
                people.append(str(companion.get("name")))
            summary = (
                f"你现在在「{room_name}」，随身带着 {gold} {currency}（当前随身现金），"
                f"背包里有：{inventory_text}。"
                f"眼前能看到：{'、'.join(objects) if objects else '没什么特别的物件'}；"
                f"在场的人：{'、'.join(people) if people else '没有其他活人'}。"
            )
            if (context.get("unlocked_clues") or []):
                summary += f"已查到 {len(context.get('unlocked_clues') or [])} 条线索。"
            parts.append(summary)
        return " ".join(parts)

    async def ask_kp(
        self,
        session_id: str,
        question: str,
        *,
        llm: Any = None,
        llm_override: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Answer an out-of-character question with zero state mutation."""

        q = str(question or "").strip()[:2000]
        if not q:
            raise InvalidRequest("question is required", code="invalid_request")
        session = await self._require_session(session_id)
        _module_row, module_d, _state_d, state = await self._load_context(session)
        try:
            raw_events = await self.repo.get_events(session_id, public_only=True, limit=1000)
        except Exception:
            raw_events = []
        events = [
            event
            for event in (raw_events or [])
            if str(event.get("visibility") or "public").strip().lower() == "public"
        ]
        context = self._ask_kp_public_context(state, module_d, events)
        ruleset_raw = str(
            getattr(session, "ruleset", "") or state.ruleset or module_d.get("ruleset") or ""
        ).lower()
        ruleset = "dnd5e" if ruleset_raw.startswith("dnd") else "coc7e"
        turn_seq = int(getattr(session, "current_turn", 0) or state.turn_number or 0)
        present_names = {
            str(npc.get("name") or "") for npc in (context.get("present_npcs") or [])
        }
        companion = context.get("present_companion") or {}
        if companion.get("name"):
            present_names.add(str(companion.get("name")))
        if _ask_kp_is_spoiler_question(q, module_d, present_names):
            refusal = self._ask_kp_guard_answer(_ASK_KP_REFUSAL, module_d, state)
            return {
                "answer": refusal or _ASK_KP_REFUSAL,
                "rule_citations": [],
                "turn_seq": turn_seq,
                "mutated": False,
            }
        rules_intent = _ask_kp_is_rules_question(q)
        citations = self._ask_kp_rule_citations(q, ruleset) if rules_intent else []

        resolved_llm = llm
        if resolved_llm is None and isinstance(llm_override, dict):
            try:
                from app.llm.client import build_llm_client

                override_mode = str(llm_override.get("mode") or "").strip().lower()
                override_key = str(llm_override.get("api_key") or "").strip() or None
                force_mock = override_mode == "mock" or (
                    not override_key and override_mode != "real"
                )
                resolved_llm = build_llm_client(
                    api_key=override_key,
                    base_url=llm_override.get("base_url"),
                    model=llm_override.get("model"),
                    referee_model=llm_override.get("referee_model"),
                    force_mock=force_mock,
                )
            except Exception:
                resolved_llm = None

        use_mock = (
            resolved_llm is None
            or bool(getattr(resolved_llm, "is_mock", False))
            or not bool(getattr(resolved_llm, "configured", True))
        )
        answer = ""
        if not use_mock:
            gm_style = str(context.get("gm_style") or DEFAULT_GM_STYLE)
            style_hint = (
                "group_kp（像中文跑团群里的真人 KP，自然口语但克制）"
                if gm_style == "group_kp"
                else "tabletop_crisp（像面团 KP，简洁干脆）"
            )
            system = (
                "你是 MythLedger 的场外答疑 KP（守秘人/地下城主），"
                "只回答玩家关于当前公开状态、眼前环境、已解锁线索和规则用法的场外提问。\n"
                "硬性规则：\n"
                "1. 只能使用用户消息里给出的【公开只读上下文】；严禁编造、猜测或泄露任何 "
                "gm_only 真相、未解锁线索、隐藏时钟进度、队友私密 HO、幕后剧情或未来事件。\n"
                "2. 如果玩家索要未公开或剧透信息，直接简短拒绝，不要暗示。\n"
                "3. 用平实直白的中文 1~3 句直接回答；不写散文、不讲故事、不推进剧情、"
                "不要求掷骰、不描写新事件。\n"
                f"4. 当前 KP 风格：{style_hint}。\n"
                '5. 只输出一个 JSON 对象：{"answer": "..."}。'
            )
            prompt_context = dict(context)
            prompt_context["rule_snippets"] = citations
            user_prompt = (
                "【玩家场外问题】\n"
                + q
                + "\n\n【公开只读上下文（仅可引用这些）】\n"
                + json.dumps(prompt_context, ensure_ascii=False, default=str)[:14000]
            )
            try:
                response = await resolved_llm.complete_json(
                    system, user_prompt, task="ask_kp"
                )
                if isinstance(response, dict) and response.get("ok") is not False:
                    answer = str(
                        response.get("answer")
                        or response.get("text")
                        or response.get("message")
                        or ""
                    ).strip()
            except Exception:
                logger.debug("Ask-KP LLM call failed", exc_info=True)
                answer = ""
        if not answer:
            answer = self._ask_kp_deterministic_answer(q, context, ruleset, citations)
        answer = self._ask_kp_guard_answer(answer, module_d, state)
        if not answer:
            answer = _ASK_KP_REFUSAL
        return {
            "answer": answer,
            "rule_citations": citations if rules_intent else [],
            "turn_seq": turn_seq,
            "mutated": False,
        }

    async def build_session_view(self, session_id: str, *, use_cache: bool = True) -> dict[str, Any]:
        if use_cache and self.cache is not None:
            try:
                cached = await self.cache.get_view(session_id)
            except Exception:
                cached = None
            if isinstance(cached, dict) and cached:
                return cached
        session = await self._require_session(session_id)
        view = await self._compose_view(session)
        if self.cache is not None:
            try:
                await self.cache.set_view(session_id, view)
            except Exception:
                logger.debug("View cache write failed", exc_info=True)
        return view

    async def _compose_view(self, session: Any) -> dict[str, Any]:
        module_row, module_d, state_d, state = await self._load_context(session)
        try:
            ledger = await self.repo.get_fact_ledger(session.id, limit=500)
        except Exception:
            logger.debug("Fact ledger unavailable", exc_info=True)
            ledger = {"active": [], "expired": []}
        try:
            events = await self.repo.get_events(session.id, limit=800)
        except Exception:
            events = []
        public_events = [e for e in events if str(e.get("visibility") or "public") == "public"]
        active = ledger.get("active") or []
        if not active:
            try:
                active = self._derive_active_facts(state, module_d, public_events)
            except Exception:
                active = []
        facts = {
            "active": [
                fact
                for fact in (self._public_fact(item, state) for item in active)
                if fact is not None
            ],
            "expired": [
                fact
                for fact in (
                    self._public_fact(item, state) for item in (ledger.get("expired") or [])
                )
                if fact is not None
            ],
        }
        cards = self.director.action_cards(
            state.model_dump(mode="json"), module_d, events=events
        )
        player = state.player.model_dump(mode="json")
        companion = self._public_companion(state, module_d, str(session.status))
        room = self._public_room(state, module_d)
        clues = self._public_clues(state, module_d, events)
        gm_style = _normalize_gm_style(getattr(state, "gm_style", DEFAULT_GM_STYLE))
        companion_ok = bool(
            state.companion is not None and state.companion.status == "alive"
        )
        companion_enabled = bool(state.companion_enabled and state.companion is not None)
        same_room = self._companion_same_room(state)
        player_room_name = self._room_display_name(
            module_d, state, state.current_room_id
        )
        companion_room_name = (
            self._room_display_name(module_d, state, state.companion.room_id)
            if state.companion is not None
            else ""
        )
        active_turn_actor = (
            state.active_turn_actor if companion_enabled and companion_ok else "player"
        )
        turn_phase = (
            state.turn_phase if companion_enabled and companion_ok else "awaiting_player"
        )
        spotlight_actor = (
            state.spotlight_actor if companion_enabled and companion_ok else "player"
        )
        player_spotlight_actions = (
            max(0, int(state.player_spotlight_actions or 0))
            if companion_enabled and companion_ok
            else 0
        )
        companion_spotlight_actions = (
            max(0, int(state.companion_spotlight_actions or 0))
            if companion_enabled and companion_ok
            else 0
        )
        if active_turn_actor == "companion" and turn_phase == "awaiting_player":
            turn_phase = "companion_turn"
        if active_turn_actor == "player" and turn_phase != "awaiting_player":
            turn_phase = "awaiting_player"
        spotlight_actor = (
            "companion" if active_turn_actor == "companion" else "player"
        )
        opening_messages = self._public_opening_messages(public_events)
        if not opening_messages and int(session.current_turn or 0) == 0:
            companion_name = ""
            if state.companion is not None:
                companion_name = str(
                    getattr(state.companion, "name", "") or ""
                ).strip()
            if not companion_name:
                template = module_d.get("companion_template") or {}
                if isinstance(template, dict):
                    companion_name = str(template.get("name") or "").strip()
            opening_messages = resolve_opening_messages(
                module_d,
                module_id=str(session.module_id or ""),
                gm_style=gm_style,
                companion_name=companion_name,
                include_companion=state.companion is not None,
            )
        opening_narration = resolve_opening_narration(
            module_d, module_id=session.module_id
        )
        if not opening_narration:
            opening_narration = "\n\n".join(
                str(item.get("text") or "")
                for item in opening_messages
                if str(item.get("role") or "kp") == "kp"
            ).strip()
        return {
            "session_id": session.id,
            "module_id": session.module_id,
            "module_title": str(get_field(module_row, "title", default=module_d.get("title", ""))),
            "ruleset": session.ruleset,
            "status": str(session.status),
            "current_turn": int(session.current_turn or 0),
            "state_revision": int(session.state_revision or 0),
            "player": player,
            "companion": companion,
            "current_room": room,
            "in_combat": bool(state.in_combat),
            "zone_map": state.zone_map or {},
            "in_game_minutes": int(state.in_game_minutes or 1380),
            "clock_label": clock_label(state.in_game_minutes),
            "npcs": self._public_npcs(state, module_d, events=events),
            "clues": clues,
            "locked_clue_count": max(0, len(module_clues(module_d)) - len(clues)),
            "gm_style": gm_style,
            "opening_narration": opening_narration,
            "opening_messages": opening_messages,
            "clocks": [
                _public_clock_view(clock) for clock in state.clocks.values()
            ],
            "facts": facts,
            "timeline": self._public_timeline(public_events),
            "action_cards": cards,
            "pending_reaction": _public_pending(session.pending_reaction_json)
            if session.status == "waiting_reaction"
            else None,
            "ending_id": session.ending_id or state.ending_id,
            "companion_enabled": companion_enabled,
            "active_turn_actor": active_turn_actor,
            "turn_phase": turn_phase,
            "spotlight_actor": spotlight_actor,
            "player_spotlight_actions": player_spotlight_actions,
            "companion_spotlight_actions": companion_spotlight_actions,
            "max_spotlight_steps": _MAX_SPOTLIGHT_STEPS,
            "same_room": same_room,
            "player_room_name": player_room_name,
            "companion_room_name": companion_room_name,
            "squad_chat": [
                dict(entry)
                for entry in (state.squad_chat or [])
                if isinstance(entry, dict)
            ],
        }

    @staticmethod
    def _unlocked_door_pairs(state: SessionState) -> set[frozenset[str]]:
        pairs: set[frozenset[str]] = set()
        raw_list = list(state.unlocked_doors or [])
        raw_list.extend((state.flags or {}).get("unlocked_doors") or [])
        for entry in raw_list:
            if isinstance(entry, dict):
                pair = str(entry.get("pair") or "")
                if not pair and entry.get("to_room_id"):
                    pair = f"{state.current_room_id}|{entry.get('to_room_id')}"
            else:
                pair = str(entry)
            if "|" in pair:
                a, b = pair.split("|", 1)
                pairs.add(frozenset({a, b}))
        return pairs

    def _public_room(self, state: SessionState, module_d: dict[str, Any]) -> dict[str, Any]:
        room_spec = resolve_room_spec(module_d, state, state.current_room_id)
        live = (state.room_objects or {}).get(state.current_room_id) or {}
        live_map: dict[str, dict[str, Any]] = {}
        if isinstance(live, dict):
            for key, value in live.items():
                data = as_dict(value)
                live_map[str(data.get("object_id") or key)] = data
        elif isinstance(live, list):
            for value in live:
                data = as_dict(value)
                live_map[str(data.get("object_id"))] = data
        objects: list[dict[str, Any]] = []
        for spec in room_spec.get("objects") or []:
            spec = as_dict(spec)
            object_id = str(spec.get("object_id") or "")
            dynamic = live_map.get(object_id) or {}
            if dynamic.get("discovered") is False:
                continue
            grants_item, grants_gold, picked_up = _public_object_grants(
                spec, dynamic
            )
            entry = {
                "object_id": object_id,
                "name": spec.get("name") or dynamic.get("name") or object_id,
                "description": spec.get("description", ""),
                "locked": bool(dynamic.get("locked", spec.get("locked", False))),
                "interacted": bool(dynamic.get("interacted", False)),
                "picked_up": picked_up,
                "unclaimed": not picked_up,
            }
            if grants_gold > 0:
                entry["grants_gold"] = grants_gold
                if not picked_up:
                    entry["unclaimed_gold"] = grants_gold
            if grants_item is not None:
                item_meta = {
                    "item_id": grants_item.get("item_id") or "",
                    "name": grants_item.get("name") or grants_item.get("item_id") or "",
                }
                entry["grants_item"] = item_meta
                if not picked_up:
                    entry["unclaimed_item"] = item_meta
            objects.append(entry)
        unlocked_pairs = self._unlocked_door_pairs(state)
        exits = []
        for raw_spec in room_spec.get("exits") or []:
            spec = as_dict(raw_spec)
            to_room = str(spec.get("to_room_id") or "")
            is_open = frozenset({str(state.current_room_id or ""), to_room}) in unlocked_pairs
            exits.append(
                {
                    "room_id": spec.get("to_room_id"),
                    "to_room_id": spec.get("to_room_id"),
                    "name": spec.get("name") or spec.get("to_room_id"),
                    "locked": bool(spec.get("locked", False)) and not is_open,
                }
            )
        return {
            "room_id": state.current_room_id,
            "name": room_spec.get("name") or state.current_room_id,
            "description": room_spec.get("description", ""),
            "exits": exits,
            "objects": objects,
        }

    def _public_companion(
        self, state: SessionState, module_d: dict[str, Any], status: str
    ) -> dict[str, Any] | None:
        companion = state.companion
        if companion is None:
            return None
        data = companion.model_dump(mode="json")
        public = {
            "companion_id": data.get("companion_id", "companion"),
            "name": data.get("name", ""),
            "role": data.get("role", ""),
            "personality": data.get("personality", ""),
            "status": data.get("status", "alive"),
            "room_id": data.get("room_id"),
            "hp": data.get("hp"),
            "max_hp": data.get("max_hp"),
            "san": data.get("san"),
            "max_san": data.get("max_san"),
            "mp": data.get("mp"),
            "max_mp": data.get("max_mp"),
            "ac": data.get("ac"),
            "speed": data.get("speed"),
            "zone": data.get("zone", "mid"),
            "trust": data.get("trust", 50),
            "skills": data.get("skills") or {},
            "attributes": data.get("attributes") or {},
            "conditions": data.get("conditions") or [],
            "present": data.get("room_id") == state.current_room_id,
            "ho_locked": status != "ended",
        }
        if status == "ended":
            template = module_companion(module_d)
            public["private_ho"] = template.get("private_ho", "")
            public["inventory"] = data.get("inventory") or []
            public["ho_locked"] = False
        return public

    def _public_clues(
        self, state: SessionState, module_d: dict[str, Any], events: list[dict[str, Any]] | None = None
    ) -> list[dict[str, Any]]:
        discovered: set[str] = set()
        for entry in state.discovered_clues or []:
            if isinstance(entry, dict):
                clue_id = entry.get("clue_id")
            else:
                clue_id = str(entry)
            if clue_id:
                discovered.add(str(clue_id))
        refs: dict[str, int] = {}
        for event in events or []:
            if event.get("event_type") != "clue_unlocked":
                continue
            payload = as_dict(event.get("payload_json") or event.get("payload"))
            clue_id = str(payload.get("clue_id") or "")
            if clue_id and clue_id not in refs:
                refs[clue_id] = _num(event.get("turn_seq"))
        clues: list[dict[str, Any]] = []
        for clue in module_clues(module_d):
            clue_id = str(clue.get("clue_id") or "")
            if clue_id in discovered:
                clues.append(
                    {
                        "clue_id": clue_id,
                        "title": clue.get("title", ""),
                        "summary": clue.get("summary", ""),
                        "tier": clue.get("tier", "surface"),
                        "is_core": bool(clue.get("is_core", False)),
                        "room_id": clue.get("room_id", ""),
                        "ref": f"turn_{refs[clue_id]}" if clue_id in refs else None,
                    }
                )
        return clues

    def _public_npcs(
        self,
        state: SessionState,
        module_d: dict[str, Any],
        events: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        try:
            from app.verifier.datalog import derive_visible_npcs

            visible_ids = set(
                derive_visible_npcs(state, module_d, events or [], "player")
            )
        except Exception:
            visible_ids = set()
        npcs: list[dict[str, Any]] = []
        for npc in state.npcs.values():
            if npc.room_id != state.current_room_id:
                continue
            identifiers = {
                str(npc.npc_id or ""),
                str(npc.actor_id or ""),
            }
            if not (identifiers & visible_ids):
                continue
            npcs.append(
                {
                    "npc_id": npc.npc_id,
                    "name": npc.name,
                    "role": npc.role,
                    "description": npc.description,
                    "room_id": npc.room_id,
                    "status": npc.status,
                    "attitude": npc.attitude,
                    "trust": npc.trust,
                    "hp": npc.hp,
                    "max_hp": npc.max_hp,
                    "ac": npc.ac,
                    "zone": npc.zone,
                    "skills": npc.skills or {},
                    "shop_items": npc.shop_items or [],
                    "is_dynamic": bool(getattr(npc, "is_dynamic", False)),
                }
            )
        return npcs

    def _public_fact(self, fact: Any, state: SessionState) -> dict[str, Any] | None:
        fact = as_dict(fact)
        predicate = str(fact.get("predicate") or "")
        allowed = {
            "in_room",
            "entity_status",
            "door_locked",
            "room_connected",
            "has_item",
            "clue_unlocked",
            "npc_trust",
            "active_buff",
            "commitment",
        }
        if predicate not in allowed:
            return None
        subject = str(fact.get("subject_id") or "")
        present_ids = {
            state.player.actor_id or "player",
            *(npc.npc_id for npc in state.npcs.values() if npc.room_id == state.current_room_id),
        }
        if state.companion and state.companion.room_id == state.current_room_id:
            present_ids.add(state.companion.actor_id or "companion")
        if predicate in {"in_room", "entity_status", "npc_trust"} and subject not in present_ids:
            return None
        # Companion inventory is private while the HO is locked (the built-in
        # investigators carry objects that would pre-empt their HO reveal).
        if predicate == "has_item" and subject != (state.player.actor_id or "player"):
            return None
        meta = as_dict(fact.get("meta_json") or fact.get("meta"))
        safe_meta = {
            str(key): value
            for key, value in meta.items()
            if str(key) in {"room_id", "name", "label", "status", "attitude", "value", "source", "item_name", "clue_id", "clock_id", "turn"}
        }
        return {
            "predicate": predicate,
            "subject_id": subject,
            "object_val": fact.get("object_val", ""),
            "meta": safe_meta,
            "valid_from_turn": fact.get("valid_from_turn"),
            "valid_to_turn": fact.get("valid_to_turn"),
        }

    @staticmethod
    def _public_opening_messages(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = []
        for event in events or []:
            if str(event.get("event_type") or "") != "opening_message":
                continue
            if _num(event.get("turn_seq"), 0) != 0:
                continue
            payload = as_dict(event.get("payload_json") or event.get("payload"))
            text = str(payload.get("text") or "").strip()
            if not text:
                continue
            role = str(payload.get("role") or "kp").strip().lower()
            if role not in {"kp", "companion"}:
                role = "kp"
            item: dict[str, Any] = {"role": role, "text": text}
            speaker = str(
                payload.get("speaker") or payload.get("name") or ""
            ).strip()
            if speaker:
                item["speaker"] = speaker
                item["name"] = speaker
            if payload.get("style"):
                item["style"] = str(payload.get("style"))
            messages.append(item)
        return messages

    def _public_timeline(self, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        timeline: list[dict[str, Any]] = []
        for event in events:
            if str(event.get("visibility") or "public") != "public":
                continue
            event_type = str(event.get("event_type") or "")
            if event_type == "opening_message":
                continue
            payload = self._public_event_payload(event_type, as_dict(event.get("payload_json") or event.get("payload")))
            timeline.append(
                {
                    "turn_seq": event.get("turn_seq"),
                    "event_index": event.get("event_index"),
                    "event_type": event_type,
                    "actor_id": event.get("actor_id"),
                    "location_id": event.get("location_id"),
                    "visibility": "public",
                    "payload": payload,
                    "created_at": event.get("created_at"),
                }
            )
        return timeline

    @staticmethod
    def _public_director_event(value: Any, fallback_kind: str) -> dict[str, Any] | None:
        """Public (player-facing) subset of a Director event.

        ``directive`` is an LLM instruction and must never reach the browser.
        """

        data = as_dict(value)
        if not data or data.get("active") is False:
            return None
        text = str(data.get("text") or data.get("message") or "").strip()
        title = str(data.get("title") or "").strip()
        if not text and not title:
            return None
        public = {
            "kind": str(data.get("kind") or fallback_kind),
            "text": text[:600],
        }
        if title:
            public["title"] = title[:120]
        if data.get("reason"):
            public["reason"] = str(data.get("reason"))[:80]
        if isinstance(data.get("cost"), dict) and data["cost"]:
            public["cost"] = {
                key: data["cost"][key]
                for key in ("clock_ticks", "noise", "cost")
                if key in data["cost"]
            }
        return public

    def _public_event_payload(self, event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
        keys_by_type = {
            "player_action": ("text", "player_input", "actor_id", "mode", "acting_entity_id"),
            "companion_action": ("text", "player_input", "actor_id", "acting_entity_id", "name", "autonomous"),
            "turn_handoff": ("next_actor", "next_name", "message"),
            "referee_ruling": ("ruling_tier", "ruling_reason", "reject_message", "acting_entity_id", "companion_should_speak"),
            "dice_roll": ("label", "dice_expr", "rolls", "total", "target", "tier", "success", "critical", "fumble", "actor_id", "skill", "kind"),
            "op_applied": ("op", "description", "state_delta", "success"),
            "verifier_reject": ("code", "message", "errors"),
            "director_trigger": ("kind", "text", "reason", "title", "clock_id", "ticks", "clue_id", "reveal_clue_id", "storylet_id"),
            "clock_tick": ("clock_id", "title", "ticks", "max_ticks", "delta"),
            "clue_unlocked": ("clue_id", "title", "summary", "tier", "method"),
            "narration": ("narration", "text", "audit"),
            "companion_speak": ("public_speech", "speech", "name", "companion_id"),
            "opening_message": ("role", "text", "speaker", "name", "companion_id", "style"),
            "session_ended": ("ending_id", "ending_kind", "ending_title", "summary"),
        }
        allowed = keys_by_type.get(event_type, tuple(payload.keys()))
        return {key: payload.get(key) for key in allowed if key in payload}

    async def update_session_settings(
        self, session_id: str, *, gm_style: str | None = None
    ) -> dict[str, Any]:
        """Persist runtime session settings (currently the KP speaking style)."""
        if gm_style is None:
            raise InvalidRequest("gm_style is required", code="invalid_gm_style")
        style = str(gm_style).strip().lower()
        if style not in GM_STYLES:
            raise InvalidRequest(
                f"gm_style must be one of {', '.join(GM_STYLES)}",
                code="invalid_gm_style",
            )
        token = await self._acquire(session_id)
        try:
            session = await self._require_session(session_id)
            module_row, module_d, _state_d, state = await self._load_context(session)
            state.gm_style = style
            state_payload = state.model_dump(mode="json")
            updater = getattr(self.repo, "update_snapshot_state", None)
            if callable(updater):
                await updater(session_id, state_payload)
            else:
                turns_fn = getattr(self.repo, "list_snapshot_turns", None)
                turns = await turns_fn(session_id) if callable(turns_fn) else []
                turn_seq = turns[-1] if turns else int(session.current_turn or 0)
                await self.repo.save_snapshot(session_id, turn_seq, state_payload)
            pending = getattr(session, "pending_reaction_json", None)
            if isinstance(pending, dict):
                updated_pending = _deep_copy(pending)
                stash = updated_pending.get("stash")
                if isinstance(stash, dict):
                    for key in ("state", "pre_state"):
                        if isinstance(stash.get(key), dict):
                            stash[key]["gm_style"] = style
                update_session = getattr(self.repo, "update_session", None)
                if callable(update_session):
                    try:
                        await update_session(
                            session_id, pending_reaction_json=updated_pending
                        )
                    except Exception:
                        logger.debug("Pending reaction settings sync failed", exc_info=True)
            at_opening = int(session.current_turn or 0) == 0
            messages: list[dict[str, Any]] = []
            if at_opening:
                companion_name = ""
                if state.companion is not None:
                    companion_name = str(
                        getattr(state.companion, "name", "") or ""
                    ).strip()
                if not companion_name:
                    template = module_d.get("companion_template") or {}
                    if isinstance(template, dict):
                        companion_name = str(template.get("name") or "").strip()
                messages = resolve_opening_messages(
                    module_d,
                    module_id=str(getattr(module_row, "id", "") or session.module_id),
                    gm_style=style,
                    companion_name=companion_name,
                    include_companion=state.companion is not None,
                )
                await self._append_opening_messages(
                    session_id,
                    state,
                    messages,
                    gm_style=style,
                    replace=True,
                )
            if self.cache is not None:
                try:
                    await self.cache.delete_view(session_id)
                    if at_opening:
                        await self.cache.set_json(
                            f"ml:opening:{session_id}",
                            {
                                "opening_narration": resolve_opening_narration(
                                    module_d,
                                    module_id=str(
                                        getattr(module_row, "id", "") or session.module_id
                                    ),
                                ),
                                "opening_messages": messages if at_opening else [],
                                "gm_style": style,
                            },
                            1800,
                        )
                except Exception:
                    logger.debug("View cache delete failed", exc_info=True)
            return await self.build_session_view(session_id, use_cache=False)
        finally:
            await self._release(session_id, token)

    # ------------------------------------------------------------------
    # Fork / history / debrief / end
    # ------------------------------------------------------------------
    async def fork_session(self, session_id: str, from_turn: int | None = None, **kwargs: Any) -> dict[str, Any]:
        if from_turn is None:
            from_turn = kwargs.get("turn_number") or kwargs.get("turn_seq") or 0
        try:
            turn = clamp_int(from_turn, 0, 100_000, 0)
        except Exception as exc:
            raise InvalidRequest("from_turn must be an integer") from exc
        await self._require_session(session_id)
        try:
            row = await self.repo.fork_from_turn(session_id, turn)
        except ValueError as exc:
            raise InvalidRequest(str(exc)) from exc
        if self.cache is not None:
            try:
                await self.cache.delete_view(row.id)
            except Exception:
                pass
        view = await self.build_session_view(row.id, use_cache=False)
        return {
            "session_id": row.id,
            "session": view,
            "forked_from_session_id": row.forked_from_session_id,
            "forked_at_turn": row.forked_at_turn,
        }

    async def search_history(
        self, session_id: str, query: str = "", *, limit: int = 3, **kwargs: Any
    ) -> dict[str, Any]:
        await self._require_session(session_id)
        q = str(query or kwargs.get("q") or "").strip()
        results = await self.repo.search_cold_history(session_id, q, clamp_int(limit, 1, 20, 3))
        return {"query": q, "results": results}

    async def get_debrief(self, session_id: str) -> dict[str, Any]:
        session = await self._require_session(session_id)
        if session.status != "ended":
            raise DebriefLocked("The end-game debrief is locked until the session ends.")
        report = session.end_report_json
        if isinstance(report, dict) and report:
            return report
        _, module_d, state_d, state = await self._load_context(session)
        ending = self._ending_for_end(state, module_d)
        report = await self._build_end_report(session, state, module_d, ending)
        try:
            await self.repo.save_end_report(session_id, report, ending_id=ending.get("ending_id"))
        except Exception:
            logger.warning("Failed to persist reconstructed debrief", exc_info=True)
        return report

    async def end_session(
        self,
        session_id: str,
        *,
        save_vault: bool = False,
        llm: Any = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        body = body or {}
        save_vault = bool(body.get("save_vault", save_vault))
        session = await self._require_session(session_id)
        if session.status == "ended" and isinstance(session.end_report_json, dict) and session.end_report_json:
            view = await self.build_session_view(session_id, use_cache=False)
            return {"status": "ended", "session": view, "debrief": session.end_report_json}
        _, module_d, state_d, state = await self._load_context(session)
        ending = self._ending_for_end(state, module_d)
        growth = self._growth(state, module_d, session)
        report = await self._build_end_report(session, state, module_d, ending, growth=growth)
        state.status = "ended"
        state.ending_id = ending.get("ending_id")
        turn_seq = max(int(session.current_turn or 0), int(state.turn_number or 0))
        state.turn_number = turn_seq
        ended_event = _event(
            "session_ended",
            {
                "ending_id": ending.get("ending_id"),
                "ending_kind": ending.get("kind"),
                "ending_title": ending.get("title"),
                "summary": ending.get("summary"),
            },
            actor_id="player",
            location_id=state.current_room_id,
            witness_ids=_witness_ids(state, state.current_room_id),
            event_index=_END_EVENT_INDEX,
            turn_seq=turn_seq,
        )
        try:
            await self.repo.append_events(session_id, turn_seq, [ended_event])
        except Exception:
            logger.warning("Failed to append session_ended event", exc_info=True)
        await self.repo.save_snapshot(
            session_id,
            turn_seq,
            state.model_dump(mode="json"),
            turn_summary="session ended",
            ref_pointers=[f"[ref:turn_{turn_seq}]"],
        )
        await self.repo.set_status(
            session_id, "ended", ending_id=ending.get("ending_id"), end_report=report
        )
        if save_vault or session.player_vault_id:
            try:
                await self._write_vault(session, state, report)
            except Exception:
                logger.warning("Vault write-back failed", exc_info=True)
        if self.cache is not None:
            try:
                await self.cache.delete_view(session_id)
            except Exception:
                pass
        view = await self.build_session_view(session_id, use_cache=False)
        return {"status": "ended", "session": view, "debrief": report}

    async def rest_session(
        self,
        session_id: str,
        kind: str = "short",
        *,
        hit_dice: int = 1,
        seed: int | None = None,
    ) -> dict[str, Any]:
        """Execute a deterministic D&D 5e short or long rest and persist state."""
        kind_norm = str(kind or "short").strip().lower()
        if kind_norm not in {"short", "long"}:
            raise InvalidRequest("kind 必须是 short 或 long。", code="invalid_request", status_code=422)
        token = await self._acquire(session_id)
        try:
            session = await self._require_session(session_id)
            if session.status == "ended":
                raise InvalidRequest("本局已经结团，无法再进行休整。", code="session_ended", status_code=409)
            if session.status == "waiting_reaction":
                raise InvalidRequest("请先完成当前挂起的检定抉择。", code="waiting_reaction", status_code=409)
            if str(session.ruleset or "").lower() != "dnd5e":
                raise InvalidRequest(
                    "短休与长休仅适用于 D&D 5e 规则集。", code="rest_not_supported", status_code=422
                )
            _, module_d, _state_d, state = await self._load_context(session)
            if state.in_combat:
                raise InvalidRequest("战斗中无法进行休整。", code="in_combat", status_code=409)
            if state.player.status == "dead":
                raise InvalidRequest("已阵亡角色无法通过休整复活。", code="actor_dead", status_code=409)

            from app.rules import dnd5e as dnd_rules

            turn_seq = int(session.current_turn or 0) + 1
            state.turn_number = turn_seq
            seed_val = seed if seed is not None else (state.flags or {}).get("seed")
            if kind_norm == "short":
                rest_result = dnd_rules.short_rest(
                    state.player, hit_dice=max(0, int(hit_dice)), seed=seed_val
                )
                elapsed = 60
                summary_text = (
                    f"{state.player.name}完成了一次短休（消耗 {rest_result.get('hit_dice_spent', 0)} 枚生命骰，"
                    f"恢复 {rest_result.get('healed', 0)} 点生命值，当前 HP {state.player.hp}/{state.player.max_hp}）。"
                )
            else:
                rest_result = dnd_rules.long_rest(state.player)
                elapsed = 480
                summary_text = (
                    f"{state.player.name}完成了一次长休（HP 回满至 {state.player.hp}/{state.player.max_hp}，"
                    f"法术位与职业资源已恢复，当前生命骰 {rest_result.get('hit_dice_remaining', 0)}）。"
                )
                if state.companion is not None and state.companion.status == "alive":
                    state.companion.hp = state.companion.max_hp
            state.in_game_minutes = _num(state.in_game_minutes, 1380) + elapsed

            location = state.current_room_id
            witnesses = _witness_ids(state, location)
            events = [
                _event(
                    "player_action",
                    {
                        "text": "短休" if kind_norm == "short" else "长休",
                        "player_input": "短休" if kind_norm == "short" else "长休",
                        "actor_id": "player",
                        "mode": "rest",
                        "acting_entity_id": "player",
                    },
                    actor_id="player",
                    location_id=location,
                    witness_ids=witnesses,
                    turn_seq=turn_seq,
                ),
                _event(
                    "op_applied",
                    {
                        "op": f"{kind_norm}_rest",
                        "description": summary_text,
                        "state_delta": _jsonable(rest_result),
                        "success": True,
                    },
                    actor_id="player",
                    location_id=location,
                    witness_ids=witnesses,
                    turn_seq=turn_seq,
                ),
                _event(
                    "narration",
                    {"narration": summary_text, "text": summary_text, "audit": "clean"},
                    actor_id="narrator",
                    location_id=location,
                    witness_ids=witnesses,
                    event_index=_NARRATION_EVENT_INDEX,
                    turn_seq=turn_seq,
                ),
            ]
            await self.repo.commit_turn(
                session_id,
                turn_seq,
                events=events,
                state=state.model_dump(mode="json"),
                facts=self._derive_active_facts(state, module_d, events),
                turn_summary=f"T{turn_seq} | {kind_norm}_rest | {summary_text[:80]}",
                ref_pointers=self._ref_pointers(turn_seq),
                session_status=state.status,
                pending_reaction=None,
                ending_id=state.ending_id,
                end_report=None,
            )
            if self.cache is not None:
                try:
                    await self.cache.delete_view(session_id)
                except Exception:
                    pass
            view = await self.build_session_view(session_id, use_cache=False)
            return {
                "session_id": session_id,
                "kind": kind_norm,
                "turn_seq": turn_seq,
                "status": state.status,
                "rest_result": _jsonable(rest_result),
                "summary": summary_text,
                "session": view,
            }
        finally:
            await self._release(session_id, token)

    # ------------------------------------------------------------------
    # Stage 1 + 2: referee, deterministic validation, execution
    # ------------------------------------------------------------------
    def _stage(self, stage: int, key: str, label: str, status: str, **extra: Any) -> dict[str, Any]:
        return {"stage": stage, "key": key, "label": label, "status": status, **extra}

    def _rules_snippets(self, text: str, ruleset: str) -> list[dict[str, Any]]:
        """Retrieve relevant rules snippets while filtering low-score chat noise.

        ``search_rules`` spans the full built-in SRD/CoC compendium plus any
        custom rulebook chunks registered at startup or after an import.
        """

        query = str(text or "").strip()
        if not query:
            return []
        try:
            from app.rules import srd_data

            search_fn = getattr(srd_data, "search_rules", None)
            if callable(search_fn):
                results = search_fn(
                    query, ruleset=ruleset, category="all", limit=5
                )
            else:  # graceful fallback during a rolling upgrade
                legacy = getattr(srd_data, "search_srd", None)
                results = (
                    legacy(query, ruleset=ruleset, top_k=5)
                    if callable(legacy)
                    else []
                )
            if not isinstance(results, list):
                return []
            q_lower = query.casefold()
            has_mechanic_hint = any(hint in q_lower for hint in _MECHANIC_HINTS)
            min_score = 1.2 if has_mechanic_hint else 2.2
            filtered: list[dict[str, Any]] = []
            for item in results[:5]:
                data = as_dict(item)
                score = data.get("score")
                category = str(data.get("category") or "").lower()
                haystack = (
                    str(data.get("title") or "")
                    + " "
                    + str(data.get("text") or data.get("summary") or "")
                ).casefold()
                is_exact_or_custom = category == "custom" or (len(q_lower) >= 2 and q_lower in haystack)
                if is_exact_or_custom or score is None:
                    filtered.append(data)
                    continue
                try:
                    if float(score) >= min_score:
                        filtered.append(data)
                except (TypeError, ValueError):
                    filtered.append(data)
            return filtered[:5]
        except Exception:
            logger.debug("Rules snippet retrieval failed", exc_info=True)
            return []

    def _dry_run(
        self, state: SessionState, ops: list[Any], module_d: dict[str, Any], ruleset: str
    ) -> Any:
        from .schemas import DryRunReport, ValidationIssue  # noqa: F401

        try:
            from app.verifier.validator import dry_run

            report = dry_run(state, list(ops), module_d, ruleset=ruleset)
            return DryRunReport.from_any(report)
        except Exception as exc:
            logger.warning("Verifier dry-run error; failing closed", exc_info=True)
            return DryRunReport(
                ok=False,
                errors=[
                    ValidationIssue(
                        code="verifier_error",
                        message=f"确定性校验器异常，本次提案未通过安全校验：{exc}"[:300],
                    )
                ],
                warnings=["verifier_error"],
            )

    def _execute_all(
        self,
        state: SessionState,
        ops: list[Any],
        module_d: dict[str, Any],
        turn_number: int,
        seed: int | None,
    ) -> list[Any]:
        from app.rules.models import OpExecutionResult

        execute_all = None
        try:
            from app.rules.executor import execute_all as _execute_all  # type: ignore

            execute_all = _execute_all
        except Exception:
            try:
                from app.rules import execute_all as _execute_all  # type: ignore

                execute_all = _execute_all
            except Exception:
                execute_all = None
        if execute_all is not None:
            try:
                raw = execute_all(
                    state, list(ops), module=module_d, turn_number=turn_number, seed=seed
                )
            except TypeError:
                raw = execute_all(state, list(ops), module=module_d, turn_number=turn_number)
        else:
            try:
                from app.rules.executor import RulesExecutor

                executor = RulesExecutor()
                try:
                    raw = executor.execute_all(
                        state, list(ops), module=module_d, turn_number=turn_number, seed=seed
                    )
                except TypeError:
                    raw = executor.execute_all(state, list(ops), module=module_d)
            except Exception as exc:
                raise PipelineError(
                    f"rules executor unavailable: {exc}", code="executor_unavailable", status_code=500
                ) from exc
        results: list[Any] = []
        for item in raw or []:
            if isinstance(item, OpExecutionResult):
                results.append(item)
                continue
            data = as_dict(item)
            try:
                results.append(OpExecutionResult.model_validate(data))
            except Exception:
                logger.debug("Dropping malformed op result", exc_info=True)
        return results

    def _strip_companion_move_ops(
        self, ops: list[Any], state: SessionState, acting: str = "player"
    ) -> list[Any]:
        """Drop GM-issued companion moves on player turns; the engine auto-follows.

        During a companion's own autonomous turn companion movement is allowed
        (the player must stay put).
        """
        companion = state.companion
        if companion is None:
            return ops
        if acting == "companion":
            # Companion acting on their own: allow moving the companion, but
            # never let the GM drag the player along.
            filtered: list[Any] = []
            player_tokens = {
                "player",
                "pc",
                "主角",
                "你",
                str(getattr(state.player, "actor_id", "") or ""),
                str(getattr(state.player, "name", "") or ""),
            }
            player_tokens = {t for t in player_tokens if t}
            for op in ops:
                op_name = str(getattr(op, "op", "") or "").strip().lower()
                if op_name != "move_entity":
                    filtered.append(op)
                    continue
                params = dict(getattr(op, "params", {}) or {})
                entity_ref = str(params.get("entity_id") or "").strip()
                actor_ref = str(getattr(op, "actor_id", "") or "").strip()
                if not entity_ref:
                    entity_ref = actor_ref or "companion"
                if entity_ref in player_tokens or actor_ref in player_tokens:
                    logger.debug(
                        "Dropping GM player move_entity op during companion turn: %s",
                        params,
                    )
                    continue
                filtered.append(op)
            return filtered
        aliases = {"companion", "ally", "队友", "同伴", "伙伴"}
        for raw in (
            "companion",
            getattr(companion, "companion_id", ""),
            getattr(companion, "actor_id", ""),
            getattr(companion, "name", ""),
        ):
            token = str(raw or "").strip()
            if token:
                aliases.add(token)
                aliases.add(token.casefold())
        filtered = []
        for op in ops:
            op_name = str(getattr(op, "op", "") or "").strip().lower()
            if op_name != "move_entity":
                filtered.append(op)
                continue
            params = dict(getattr(op, "params", {}) or {})
            entity_ref = str(params.get("entity_id") or "").strip()
            actor_ref = str(getattr(op, "actor_id", "") or "").strip()
            if not entity_ref:
                entity_ref = actor_ref or "player"
            tokens = {entity_ref, entity_ref.casefold(), actor_ref, actor_ref.casefold()}
            if tokens & aliases:
                logger.debug(
                    "Dropping GM companion move_entity op (auto-follow handles it): %s",
                    params,
                )
                continue
            filtered.append(op)
        return filtered

    def _strip_companion_action_ops(
        self, ops: list[Any], state: SessionState, acting: str = "player"
    ) -> list[Any]:
        """On player turns never let the GM act for the companion.

        Companion movement/action/clue ops belong to the companion's own
        autonomous turn; during the player's turn the KP may only narrate the
        player's declaration and must not pre-act or pre-roll for the teammate.
        """
        if acting == "companion" or state.companion is None:
            return ops
        companion = state.companion
        aliases = {"companion", "ally", "队友", "同伴", "伙伴"}
        for raw in (
            "companion",
            getattr(companion, "companion_id", ""),
            getattr(companion, "actor_id", ""),
            getattr(companion, "name", ""),
        ):
            token = str(raw or "").strip()
            if token:
                aliases.add(token)
                aliases.add(token.casefold())
                if "·" in token:
                    aliases.add(token.split("·", 1)[0].strip())
        blocked = {
            "interact_object",
            "unlock_clue",
            "move_entity",
            "unlock_door",
            "roll_check",
        }
        filtered: list[Any] = []
        for op in ops:
            op_name = str(getattr(op, "op", "") or "").strip().lower()
            if op_name not in blocked:
                filtered.append(op)
                continue
            params = dict(getattr(op, "params", {}) or {})
            refs = {
                str(getattr(op, "actor_id", "") or "").strip(),
                str(getattr(op, "target_id", "") or "").strip(),
                str(params.get("entity_id") or "").strip(),
                str(params.get("actor_id") or "").strip(),
            }
            refs |= {ref.casefold() for ref in refs if ref}
            if refs & aliases:
                logger.debug(
                    "Dropping GM companion %s op during player turn: %s",
                    op_name,
                    params,
                )
                continue
            filtered.append(op)
        return filtered

    def _normalize_purchase_ops(
        self, ops: list[Any], state: SessionState, module_d: dict[str, Any]
    ) -> None:
        """Ground purchase ops in the seller's real shop catalog.

        LLMs and the deterministic mock often propose a canonical item id
        (``crossbow_bolts``) while the module sells a bundle
        (``crossbow_bolts_20`` priced 1 GP for 20). Align identity and keep the
        real quantity for execution; validation uses a bundle-level copy so the
        verifier's catalog total cannot multiply a bundle price by quantity.
        """
        for op in ops:
            if str(getattr(op, "op", "")) != "purchase_item":
                continue
            params = dict(getattr(op, "params", {}) or {})
            seller = str(params.get("seller_id") or getattr(op, "target_id", "") or "")
            shop: list[dict[str, Any]] = []
            npc = state.npcs.get(seller) if seller else None
            if npc is not None and npc.shop_items:
                shop = [as_dict(item) for item in npc.shop_items]
            if not shop:
                for spec in module_npcs(module_d):
                    if seller in {str(spec.get("npc_id")), str(spec.get("name"))}:
                        shop = [as_dict(item) for item in (spec.get("shop_items") or [])]
                        break
            if not shop:
                continue
            reference = str(params.get("item_id") or params.get("item_name") or "")
            matched = self._match_shop_item(reference, shop)
            if not matched:
                continue
            params["item_id"] = matched.get("item_id") or params.get("item_id")
            params["item_name"] = matched.get("name") or params.get("item_name")
            params.setdefault("description", matched.get("description", ""))
            params.setdefault("item_type", matched.get("item_type", "misc"))
            params.setdefault("effects", matched.get("effects") or {})
            params.setdefault("consumable", matched.get("consumable", False))
            proposed = _num(params.get("price_gold"), 0)
            shop_price = _num(matched.get("price_gold"), 0)
            quantity = max(1, _num(params.get("quantity"), 1))
            bundle_qty = max(1, _num(matched.get("quantity"), 1))
            if quantity == bundle_qty:
                minimum_total = shop_price
            else:
                minimum_total = round((shop_price / bundle_qty) * quantity, 2)
            negotiated = bool(params.get("negotiated")) or bool(
                params.get("gm_approved_discount")
            )
            if negotiated and params.get("price_gold") is not None:
                # Preserve the GM-adjudicated bargain; the deterministic
                # verifier still enforces non-negative price and sufficient gold.
                params["price_gold"] = max(0.0, proposed)
            else:
                params["price_gold"] = max(proposed, minimum_total)
            op.params = params

    def _match_shop_item(
        self, reference: str, shop: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        ref = re.sub(r"[\s_\-（）()【】\[\]0-9]+", "", str(reference or "")).casefold()
        if not ref:
            return None
        best = None
        best_score = 0
        for item in shop:
            for alias in (item.get("item_id"), item.get("name")):
                text = re.sub(r"[\s_\-（）()【】\[\]0-9]+", "", str(alias or "")).casefold()
                if not text:
                    continue
                if text == ref:
                    score = 1000 + len(text)
                elif ref in text or text in ref:
                    score = 100 + min(len(text), len(ref))
                else:
                    continue
                if score > best_score:
                    best, best_score = item, score
        return best

    def _validation_ops(self, ops: list[Any]) -> list[Any]:
        copies: list[Any] = []
        for op in ops:
            try:
                clone = op.model_copy(deep=True)
            except Exception:
                clone = op
            if str(getattr(clone, "op", "")) == "purchase_item":
                params = dict(getattr(clone, "params", {}) or {})
                if not bool(params.get("unit_price", False)):
                    params["quantity"] = 1
                clone.params = params
            copies.append(clone)
        return copies

    def _apply_elapsed(self, state: SessionState, plan: RefereePlan) -> int:
        elapsed = clamp_int(plan.in_game_minutes_elapsed, 0, 120, 5)
        has_advance = any(
            str(getattr(op, "op", "")) == "advance_clock" for op in plan.proposed_ops
        )
        if not has_advance:
            state.in_game_minutes = _num(state.in_game_minutes, 1380) + elapsed
        return clamp_int(state.in_game_minutes, 0, 100_000, 1380)

    def _collect_rolls(self, results: list[Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        public: list[dict[str, Any]] = []
        hidden: list[dict[str, Any]] = []
        for result in results:
            roll = getattr(result, "roll", None)
            if roll is None:
                continue
            data = roll.model_dump(mode="json") if hasattr(roll, "model_dump") else as_dict(roll)
            if data.get("is_hidden"):
                hidden.append(data)
            elif data.get("public", True):
                public.append(data)
        return public, hidden

    @staticmethod
    def _companion_public_dice_summary(
        public_rolls: list[dict[str, Any]],
    ) -> list[dict[str, str]]:
        """Compact player-visible dice results for the companion prompt.

        Only receives rolls already filtered as public (never hidden/GM-only).
        """
        summary: list[dict[str, str]] = []
        for roll in public_rolls or []:
            if not isinstance(roll, dict) or roll.get("is_hidden") or roll.get("hidden"):
                continue
            visibility = str(roll.get("visibility") or "").strip().lower()
            if visibility and visibility != "public":
                continue
            tier = str(roll.get("tier") or "").strip().lower()
            if tier == "critical" or roll.get("critical"):
                result = "大成功"
            elif tier == "fumble" or roll.get("fumble"):
                result = "大失败"
            elif tier in {"fail", "failure"}:
                result = "失败"
            elif tier in {"extreme", "hard", "regular", "success"}:
                result = "成功"
            elif roll.get("success") is True:
                result = "成功"
            elif roll.get("success") is False:
                result = "失败"
            else:
                continue
            skill = str(
                roll.get("skill_name")
                or roll.get("skill")
                or roll.get("skill_or_ability")
                or roll.get("label")
                or "检定"
            ).strip()[:24]
            actor = "队友" if str(roll.get("actor_id") or "") == "companion" else "玩家"
            summary.append({"actor": actor, "check": skill or "检定", "result": result})
        return summary[:6]

    def _guard_companion_public_speech(
        self,
        speech: str,
        *,
        state: SessionState,
        module_d: dict[str, Any],
        gm_style: str,
        ho_revealed: bool = False,
    ) -> str:
        """Defence-in-depth epistemic guard for companion public speech."""
        text = str(speech or "").strip()
        if not text:
            return ""
        audit_state = state.model_dump(mode="json")
        if ho_revealed:
            flags = dict(as_dict(audit_state.get("flags")))
            flags["companion_ho_revealed"] = True
            audit_state["flags"] = flags
        leaked = False
        try:
            from app.verifier import scan_epistemic_leak

            leaked = bool(scan_epistemic_leak(text, module_d, audit_state))
        except Exception:
            leaked = False
        if not leaked:
            try:
                template = module_companion(module_d)
                terms = CompanionAI(None)._collect_forbidden_terms(
                    template,
                    module_d,
                    audit_state,
                    bool(ho_revealed),
                    bool(ho_revealed),
                )
                lowered = text.casefold()
                leaked = any(
                    str(term).casefold() in lowered for term in terms if term
                )
            except Exception:
                leaked = False
        if leaked:
            style = _normalize_gm_style(gm_style)
            return (
                "先别急着下结论，等查清楚再说。"
                if style == "tabletop_crisp"
                else "先别急着下结论，咱们查清楚再说。"
            )
        return text

    def _roll_dicts(self, results: list[Any]) -> list[dict[str, Any]]:
        rolls: list[dict[str, Any]] = []
        for result in results or []:
            roll = getattr(result, "roll", None)
            if roll is None:
                continue
            data = (
                roll.model_dump(mode="json")
                if hasattr(roll, "model_dump")
                else as_dict(roll)
            )
            if not data:
                continue
            data["is_hidden"] = bool(data.get("is_hidden", False))
            skill = data.get("skill_or_ability") or data.get("skill")
            if skill is not None:
                data.setdefault("skill", skill)
                data["skill_or_ability"] = skill
            data.setdefault("actor_id", "player")
            data.setdefault("tier", "")
            data.setdefault("kind", "skill")
            if "success" not in data:
                data["success"] = bool(getattr(roll, "success", False))
            rolls.append(data)
        return rolls

    def _record_turn_rolls(
        self, state: SessionState, results: list[Any]
    ) -> list[dict[str, Any]]:
        flags = dict(state.flags or {})
        rolls = self._roll_dicts(results)
        flags["_turn_rolls"] = rolls
        flags["_turn_checks"] = [
            {
                "skill": r.get("skill_or_ability") or r.get("skill"),
                "kind": r.get("kind"),
                "actor_id": r.get("actor_id"),
                "success": r.get("success"),
                "tier": r.get("tier"),
                "is_hidden": r.get("is_hidden"),
            }
            for r in rolls
        ]
        flags.pop("turn_roll_results", None)
        state.flags = flags
        return rolls

    def _clear_turn_rolls(self, state: SessionState) -> None:
        flags = dict(state.flags or {})
        flags["_turn_rolls"] = []
        flags["_turn_checks"] = []
        flags.pop("turn_roll_results", None)
        flags.pop("_is_ooc_turn", None)
        state.flags = flags

    def _sanitize_referee_plan(
        self, plan: RefereePlan, player_input: str
    ) -> RefereePlan:
        update: dict[str, Any] = {}
        is_ooc = bool(getattr(plan, "is_ooc", False) or is_ooc_query(player_input))
        tier = plan.ruling_tier
        ops = list(plan.proposed_ops or [])
        if is_ooc:
            update.update(
                {
                    "ruling_tier": "auto_succeed",
                    "proposed_ops": [],
                    "in_game_minutes_elapsed": 0,
                    "is_ooc": True,
                    "gm_guidance": plan.gm_guidance
                    or "直接依据当前上下文回答元问题，不改动世界状态、不推进时钟",
                }
            )
            return plan.model_copy(update=update)
        if tier in {"auto_succeed", "reject_overreach"}:
            ops = []
        else:
            filtered: list[Any] = []
            for op in ops:
                if str(getattr(op, "op", "")) != "roll_check":
                    continue
                if tier == "hidden_check":
                    params = dict(getattr(op, "params", {}) or {})
                    if not bool(params.get("is_hidden")):
                        params["is_hidden"] = True
                        try:
                            op = op.model_copy(update={"params": params})
                        except Exception:
                            pass
                filtered.append(op)
            ops = filtered
            if tier == "require_check" and any(
                bool(as_dict(getattr(op, "params", {})).get("is_hidden")) for op in ops
            ):
                update["ruling_tier"] = "hidden_check"
        update["proposed_ops"] = ops
        update["is_ooc"] = False
        return plan.model_copy(update=update)

    def _restrict_referee_plan_to_player(self, plan: RefereePlan) -> RefereePlan:
        """Ensure a player-owned declaration never rolls/acts for the companion."""
        ops = [
            op
            for op in (plan.proposed_ops or [])
            if str(getattr(op, "op", "")) == "roll_check"
            and str(getattr(op, "actor_id", "") or "player").strip().lower()
            != "companion"
        ]
        update: dict[str, Any] = {
            "acting_entity_id": "player",
            "companion_should_speak": False,
            "companion_trigger_reason": "",
        }
        if plan.ruling_tier in {"require_check", "hidden_check"} and not ops:
            update.update(
                {
                    "ruling_tier": "auto_succeed",
                    "proposed_ops": [],
                    "in_game_minutes_elapsed": 0,
                    "gm_guidance": (
                        plan.gm_guidance
                        or "只结算玩家自己的行动；严禁替队友行动、决定或掷骰。"
                    ),
                }
            )
        else:
            update["proposed_ops"] = ops
        return plan.model_copy(update=update)

    def _should_pause(
        self, state: SessionState, plan: RefereePlan, results: list[Any]
    ) -> dict[str, Any] | None:
        if state.ruleset != "coc7e" or plan.ruling_tier != "require_check":
            return None
        if not (state.flags or {}).get("allow_reaction_pause", True):
            return None
        for result in results:
            roll = getattr(result, "roll", None)
            if roll is None:
                continue
            actor = str(getattr(roll, "actor_id", "player"))
            if actor != "player":
                continue
            if getattr(roll, "is_hidden", False) or getattr(roll, "success", False):
                continue
            if getattr(roll, "fumble", False):
                continue
            target = getattr(roll, "target", None)
            total = _num(getattr(roll, "total", 0))
            if target is None or total <= _num(target):
                continue
            cost = max(0, total - _num(target))
            luck = _num(state.player.luck, 0) if state.player.luck is not None else 0
            push_used = (state.flags or {}).get("_push_turn") == state.turn_number
            return {
                "roll": roll,
                "roll_total": total,
                "target": _num(target),
                "luck_cost": cost,
                "can_luck": state.player.luck is not None and luck >= cost,
                "can_push": not push_used,
                "skill": getattr(roll, "skill", None),
            }
        return None

    @staticmethod
    def _redact_public_text(
        text: str | None, module_d: dict[str, Any], state: SessionState
    ) -> str | None:
        if not text:
            return text
        try:
            from app.verifier import redact_epistemic_leak

            return redact_epistemic_leak(str(text), module_d, state.model_dump(mode="json"))
        except Exception:
            return text

    @staticmethod
    def _strip_invalid_ops(ops: list[Any], bad_indices: set[int]) -> list[Any]:
        if not bad_indices:
            return list(ops)
        dropped_roll = any(
            index in bad_indices and str(getattr(op, "op", "")) == "roll_check"
            for index, op in enumerate(ops)
        )
        kept: list[Any] = []
        for index, op in enumerate(ops):
            if index in bad_indices:
                continue
            op_name = str(getattr(op, "op", ""))
            if dropped_roll:
                if op_name == "unlock_clue":
                    continue
                if op_name == "unlock_door":
                    params = as_dict(getattr(op, "params", {}))
                    method = str(params.get("method") or "key").lower()
                    if method not in {"key", "钥匙"}:
                        continue
            kept.append(op)
        return kept

    @staticmethod
    def _should_prefill_cold_history(player_input: str) -> bool:
        return bool(
            re.search(
                r"(回忆|之前|刚才|上次|记得|前面|曾经|那时候|\[ref:)",
                str(player_input or ""),
                re.IGNORECASE,
            )
        )

    @staticmethod
    def _collect_turn_usage(llm: Any) -> dict[str, Any]:
        is_mock = bool(getattr(llm, "is_mock", False))
        consume_fn = getattr(llm, "consume_usage", None)
        if callable(consume_fn):
            usage = as_dict(consume_fn())
            if usage:
                usage["is_mock"] = is_mock
                return usage
        last = as_dict(getattr(llm, "last_usage", None))
        if last:
            prompt_tokens = int(last.get("prompt_tokens") or 0)
            completion_tokens = int(last.get("completion_tokens") or 0)
            total_tokens = int(last.get("total_tokens") or (prompt_tokens + completion_tokens))
            details = as_dict(last.get("prompt_tokens_details"))
            cached = last.get("prompt_cache_hit_tokens")
            if cached is None:
                cached = details.get("cached_tokens")
            return {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": total_tokens,
                "prompt_cache_hit_tokens": int(cached or 0),
                "is_mock": is_mock,
            }
        return {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "prompt_cache_hit_tokens": 0,
            "is_mock": is_mock,
        }

    # ------------------------------------------------------------------
    # Step 4/5: atomic GM Story + state commit helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _known_atomic_ops() -> set[str]:
        try:
            from app.rules.models import ATOMIC_OPS

            return set(ATOMIC_OPS)
        except Exception:
            return {
                "roll_check", "modify_stat", "apply_condition", "remove_condition",
                "cast_srd_spell", "transfer_item", "purchase_item", "use_item",
                "move_entity", "unlock_door", "unlock_clue", "update_entity_status",
                "adjust_npc_relation", "advance_clock", "set_flag", "interact_object",
                "grant_item", "register_npc", "add_memory",
            }

    def _coerce_gm_ops(
        self, raw_ops: Any
    ) -> tuple[list[AtomicOp], list[dict[str, Any]]]:
        if raw_ops is None:
            return [], []
        if isinstance(raw_ops, dict):
            if "state_ops" in raw_ops or "ops" in raw_ops:
                raw_ops = raw_ops.get("state_ops") or raw_ops.get("ops") or []
            else:
                raw_ops = [raw_ops]
        if isinstance(raw_ops, str):
            try:
                parsed_ops = json.loads(raw_ops)
            except Exception:
                parsed_ops = []
            raw_ops = parsed_ops if isinstance(parsed_ops, list) else []
        if not isinstance(raw_ops, (list, tuple)):
            return [], [
                {
                    "code": "malformed_ops",
                    "message": "state_ops must be a list of atomic operations.",
                    "op_index": None,
                }
            ]
        known = self._known_atomic_ops()
        ops: list[AtomicOp] = []
        errors: list[dict[str, Any]] = []
        for index, item in enumerate(raw_ops):
            if hasattr(item, "model_dump") and not isinstance(item, dict):
                try:
                    item = item.model_dump(mode="json")
                except Exception:
                    item = as_dict(item)
            if isinstance(item, str):
                try:
                    item = json.loads(item)
                except Exception:
                    errors.append(
                        {
                            "code": "malformed_op",
                            "message": "操作不是合法的 JSON 对象。",
                            "op_index": index,
                        }
                    )
                    continue
            if not isinstance(item, dict):
                errors.append(
                    {
                        "code": "malformed_op",
                        "message": "操作必须是包含 op 与 params 的对象。",
                        "op_index": index,
                    }
                )
                continue
            op_name = str(
                item.get("op") or item.get("type") or item.get("action") or ""
            ).strip().lower()
            if not op_name:
                errors.append(
                    {
                        "code": "missing_operation",
                        "message": "操作缺少 op 字段。",
                        "op_index": index,
                    }
                )
                continue
            if known and op_name not in known:
                errors.append(
                    {
                        "code": "unknown_operation",
                        "message": f"未知原子操作 '{op_name}'。",
                        "op_index": index,
                        "op": op_name,
                    }
                )
                continue
            params = item.get("params")
            if not isinstance(params, dict):
                params = item.get("parameters") if isinstance(item.get("parameters"), dict) else {}
            params = dict(params)
            for key, value in item.items():
                if key in {"op", "type", "action", "actor_id", "target_id", "params", "parameters", "args"}:
                    continue
                params.setdefault(key, value)
            raw_actor = str(item.get("actor_id") or "player")
            target = item.get("target_id")
            if target is None and isinstance(params.get("target_id"), str):
                target = params.get("target_id")
            candidate = {
                "op": op_name,
                "actor_id": raw_actor,
                "target_id": str(target) if target is not None else None,
                "params": params,
            }
            try:
                ops.append(AtomicOp.model_validate(candidate))
            except Exception as exc:
                errors.append(
                    {
                        "code": "malformed_op",
                        "message": f"操作校验失败：{exc}"[:300],
                        "op_index": index,
                        "op": op_name,
                    }
                )
        return ops, errors

    @staticmethod
    def _rollback_errors_from_report(report: Any, ops: list[Any]) -> list[dict[str, Any]]:
        errors: list[dict[str, Any]] = []
        raw_errors = getattr(report, "errors", None)
        if raw_errors is None and isinstance(report, dict):
            raw_errors = report.get("errors")
        for issue in raw_errors or []:
            data = issue.model_dump(mode="json") if hasattr(issue, "model_dump") else as_dict(issue)
            if not isinstance(data, dict):
                data = {"code": "invalid", "message": str(issue)}
            idx = data.get("op_index")
            entry = {
                "code": str(data.get("code") or "invalid"),
                "message": str(data.get("message") or data.get("msg") or ""),
                "op_index": idx,
            }
            if isinstance(idx, int) and 0 <= idx < len(ops):
                op = ops[idx]
                try:
                    entry["op"] = op.model_dump(mode="json") if hasattr(op, "model_dump") else as_dict(op)
                except Exception:
                    pass
            errors.append(entry)
        return errors

    def _sanitize_rollback_errors(
        self,
        errors: list[dict[str, Any]],
        module_d: dict[str, Any],
        state: SessionState,
    ) -> list[dict[str, Any]]:
        def redact(value: Any) -> Any:
            if isinstance(value, str):
                return self._redact_public_text(value, module_d, state) or value
            if isinstance(value, dict):
                return {key: redact(item) for key, item in value.items()}
            if isinstance(value, list):
                return [redact(item) for item in value]
            return value

        cleaned: list[dict[str, Any]] = []
        for error in errors or []:
            data = as_dict(error) if not isinstance(error, dict) else dict(error)
            if not isinstance(data, dict):
                cleaned.append({"code": "invalid", "message": str(error)[:300]})
                continue
            entry: dict[str, Any] = {
                "code": str(data.get("code") or "invalid"),
                "message": redact(str(data.get("message") or ""))[:400],
                "op_index": data.get("op_index"),
            }
            if data.get("op") is not None:
                entry["op"] = redact(data.get("op"))
            cleaned.append(entry)
        return cleaned

    def _record_unpaid_declined(
        self,
        state: SessionState,
        ops: list[Any],
        errors: list[dict[str, Any]],
        turn_seq: int,
        module_d: dict[str, Any],
    ) -> list[dict[str, Any]]:
        added: list[dict[str, Any]] = []
        insufficient_indices: set[int] = set()
        has_insufficient = False
        for error in errors or []:
            code = str(error.get("code") or "").lower()
            message = str(error.get("message") or "")
            if "insufficient_gold" in code or "金币不足" in message or "insufficient_gold" in message.lower():
                has_insufficient = True
                idx = error.get("op_index")
                if isinstance(idx, int):
                    insufficient_indices.add(idx)
        if not has_insufficient:
            return added
        candidate_ops: list[tuple[int, Any]] = []
        for index, op in enumerate(ops or []):
            if str(getattr(op, "op", "")) != "purchase_item":
                continue
            if insufficient_indices and index not in insufficient_indices:
                continue
            candidate_ops.append((index, op))
        if not candidate_ops:
            # Error lost its op index: record every purchase op in the failed proposal.
            for index, op in enumerate(ops or []):
                if str(getattr(op, "op", "")) == "purchase_item":
                    candidate_ops.append((index, op))
        existing = list((state.flags or {}).get("unpaid_declined_items") or [])
        existing_keys = {
            (
                str(entry.get("item_id") or entry.get("name") or "").strip().lower(),
                str(entry.get("seller_id") or "").strip().lower(),
            )
            for entry in existing
            if isinstance(entry, dict)
        }
        for _idx, op in candidate_ops:
            params = as_dict(getattr(op, "params", {}))
            item_id = str(
                params.get("item_id") or params.get("item") or params.get("item_name") or ""
            ).strip()
            item_name = str(params.get("item_name") or params.get("name") or item_id).strip()
            seller_id = str(
                params.get("seller_id") or getattr(op, "target_id", "") or ""
            ).strip()
            if not item_id and not item_name:
                continue
            key = (item_id.lower(), seller_id.lower())
            if key in existing_keys:
                continue
            existing_keys.add(key)
            record = {
                "item_id": item_id or item_name,
                "name": item_name or item_id,
                "seller_id": seller_id,
                "turn_seq": turn_seq,
            }
            existing.append(record)
            added.append(record)
        if existing:
            flags = dict(state.flags or {})
            flags["unpaid_declined_items"] = existing
            state.flags = flags
        return added

    @staticmethod
    def _split_narration_sentences(text: str) -> list[str]:
        raw = str(text or "")
        if not raw:
            return []
        chunks: list[str] = []
        buffer = ""
        terminators = "。！？!?…；;\n"
        for char in raw:
            buffer += char
            if char in terminators or len(buffer) >= 180:
                chunks.append(buffer)
                buffer = ""
        if buffer:
            chunks.append(buffer)
        return [chunk for chunk in chunks if chunk]

    def _prepare_verified_narration(
        self,
        raw_text: str,
        narrator: Narrator,
        audit_state: Any,
    ) -> dict[str, Any]:
        raw = self._clean_narration(str(raw_text or "").strip())
        if not raw:
            return {
                "chunks": [],
                "final": "",
                "leaks": [],
                "status": "clean",
                "ok": True,
            }
        leaks: list[str] = []

        def merge_leaks(values: Any) -> None:
            for value in values or []:
                text = str(value)
                if text and text not in leaks:
                    leaks.append(text)

        # Scan the full text first so secrets split across chunks are caught
        # before any SSE token can escape.
        full_audit = narrator.audit_text(raw, audit_state)
        merge_leaks(full_audit.get("leaks"))
        base_text = (
            str(full_audit.get("redacted") or raw)
            if full_audit.get("leaks")
            else raw
        )
        audited_chunks: list[str] = []
        for chunk in self._split_narration_sentences(base_text):
            if not chunk:
                continue
            chunk_audit = narrator.audit_text(chunk, audit_state)
            chunk_leaks = list(chunk_audit.get("leaks") or [])
            merge_leaks(chunk_leaks)
            redacted_chunk = (
                str(chunk_audit.get("redacted") or chunk)
                if chunk_leaks
                else chunk
            )
            if redacted_chunk:
                audited_chunks.append(redacted_chunk)
        final_text = "".join(audited_chunks)
        post = narrator.audit_text(final_text, audit_state)
        post_leaks = list(post.get("leaks") or [])
        if post_leaks:
            merge_leaks(post_leaks)
            final_text = str(post.get("redacted") or final_text)
            audited_chunks = []
            for chunk in self._split_narration_sentences(final_text):
                chunk_audit = narrator.audit_text(chunk, audit_state)
                merge_leaks(chunk_audit.get("leaks"))
                redacted_chunk = (
                    str(chunk_audit.get("redacted") or chunk)
                    if chunk_audit.get("leaks")
                    else chunk
                )
                if redacted_chunk:
                    audited_chunks.append(redacted_chunk)
            final_text = "".join(audited_chunks)
        return {
            "chunks": audited_chunks,
            "final": final_text,
            "leaks": leaks,
            "status": "clean" if not leaks else "leak_redacted",
            "ok": not leaks,
        }

    def _safe_fallback_narration(
        self,
        state: SessionState,
        module_d: dict[str, Any],
        plan: RefereePlan,
        errors: list[dict[str, Any]],
    ) -> str:
        room = resolve_room_spec(module_d, state, state.current_room_id)
        room_name = (
            room.get("name")
            or (state.flags or {}).get("room_name")
            or state.current_room_id
            or "现场"
        )
        blob = " ".join(
            f"{error.get('code', '')} {error.get('message', '')}"
            for error in errors or []
            if isinstance(error, dict)
        ).lower()
        if plan.ruling_tier == "reject_overreach" and plan.reject_message:
            first = str(plan.reject_message)
        elif any(token in blob for token in ("insufficient_gold", "金币不足", "买不起")):
            first = "钱不够，这次没买成；货还在原处。"
        elif any(
            token in blob
            for token in ("unpaid", "白嫖", "shop", "theft", "steal", "未付款", "shopkeeper")
        ):
            first = "没付钱，东西不能拿走；你什么也没拿到。"
        elif any(token in blob for token in ("locked", "barrier", "connect", "room", "door", "上锁", "不连通")):
            first = "门锁着或路不通，你没能过去。"
        elif any(token in blob for token in ("dead", "死亡", "resurrect", "复活", "已死亡")):
            first = "死者没有回应，事情没有改变。"
        elif any(token in blob for token in ("item", "持有", "consume", "grant", "物品")):
            first = "手边的材料或物品没能让行动成立，事情没发生。"
        elif any(token in blob for token in ("epistemic", "leak", "secret", "秘密")):
            first = "你没有说漏不该出口的东西。"
        else:
            first = "这次没成功，局面没有变化。"
        return f"{first}你还在{room_name}。"

    async def _collect_final_memories(
        self,
        state: SessionState,
        base_memory_notes: list[Any],
        accepted_ops: list[Any],
        accepted_results: list[Any],
        memory_note: str | None,
        turn_seq: int,
        module_d: dict[str, Any],
        llm: Any = None,
    ) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []

        def baseline_key(entry: Any) -> tuple[str, tuple[str, ...]]:
            data = as_dict(entry) if not isinstance(entry, dict) else entry
            if not isinstance(data, dict):
                return (str(entry or ""), ())
            return (
                str(data.get("content") or data.get("text") or "").strip(),
                tuple(str(tag) for tag in (data.get("tags") or [])),
            )

        baseline_keys = {baseline_key(entry) for entry in base_memory_notes or []}
        if memory_note and str(memory_note).strip():
            entries.append(
                {"content": str(memory_note).strip(), "tags": ["gm", "memory_note"]}
            )
        raw_notes = (state.flags or {}).get("memory_notes")
        if isinstance(raw_notes, list):
            for entry in raw_notes:
                data = as_dict(entry) if not isinstance(entry, dict) else entry
                if not isinstance(data, dict):
                    continue
                content = str(data.get("content") or data.get("text") or "").strip()
                if not content:
                    continue
                key = baseline_key(data)
                if key in baseline_keys:
                    continue
                tags = list(data.get("tags") or []) or ["op", "add_memory"]
                entries.append(
                    {
                        "content": content,
                        "tags": tags,
                        "turn_seq": data.get("turn_seq") or turn_seq,
                    }
                )
        for result in accepted_results or []:
            if str(getattr(result, "op", "")) != "add_memory":
                continue
            delta = as_dict(getattr(result, "state_delta", None))
            for extra in delta.get("memory_notes") or []:
                data = as_dict(extra) if not isinstance(extra, dict) else extra
                content = str(data.get("content") or "").strip()
                if content:
                    entries.append(
                        {
                            "content": content,
                            "tags": list(data.get("tags") or []) or ["op", "add_memory"],
                            "turn_seq": data.get("turn_seq") or turn_seq,
                        }
                    )
        narrator = Narrator(llm, module_d)
        state_dump = state.model_dump(mode="json")
        final: list[dict[str, Any]] = []
        seen_content: set[str] = set()
        for entry in entries:
            content = str(entry.get("content") or "").strip()
            if not content or content in seen_content:
                continue
            seen_content.add(content)
            audit = narrator.audit_text(content, state_dump)
            cleaned = str(audit.get("redacted") or content) if audit.get("leaks") else content
            cleaned = str(cleaned or "").strip()
            if not cleaned:
                continue
            try:
                embedding = await self._embed_query_text(cleaned, llm=llm)
            except Exception:
                embedding = None
            tags = [str(tag) for tag in (entry.get("tags") or [])]
            if not tags:
                tags = ["gm", "memory_note"]
            final.append(
                {
                    "turn_seq": turn_seq,
                    "content": cleaned[:1200],
                    "tags": tags,
                    "embedding": embedding,
                }
            )
            if len(final) >= 8:
                break
        return final

    def _pure_handoff_line(self, state: SessionState, companion_name: str) -> str:
        style = _normalize_gm_style(getattr(state, "gm_style", DEFAULT_GM_STYLE))
        name = str(companion_name or "队友").strip() or "队友"
        if style == "tabletop_crisp":
            return f"好，先切到{name}这边。"
        return f"行，{name}这边呢，打算先看什么？"

    async def _execute_pure_handoff_turn(
        self,
        *,
        session: Any,
        module_row: Any,
        module_d: dict[str, Any],
        state: SessionState,
        player_input: str,
        turn_seq: int,
        request: dict[str, Any],
        llm: Any,
        old_room: str | None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Deterministic zero-LLM player handoff: one short KP line, spotlight switch only."""
        del module_row
        companion = state.companion
        companion_name = str(companion.name if companion is not None else "队友")
        same_room = self._companion_same_room(state)
        mode = "yield" if same_room else "scene_cut"
        reason = (
            "玩家主动交棒让位，由队友本人决定下一步"
            if same_room
            else "玩家主动交棒让位，切镜头到队友支线"
        )
        handoff_line = self._pure_handoff_line(state, companion_name)
        state.session_id = session.id
        state.turn_number = turn_seq
        state.status = "active"
        state.pending_reaction = None
        self._clear_turn_rolls(state)
        location = str(self._scene_room_id(state, "player") or old_room or "")
        handoff = self._apply_turn_handoff(
            state,
            acting="player",
            handoff_line=handoff_line,
            module_d=module_d,
            turn_seq=turn_seq,
            expected_next_actor="companion",
            expected_next_name=companion_name,
            spotlight_mode=mode,
            spotlight_reason=reason,
        ) or {
            "next_actor": "companion",
            "next_name": companion_name,
            "message": handoff_line,
        }
        # Guarantee spotlight bookkeeping even if handoff preview diverged.
        state.active_turn_actor = "companion"
        state.spotlight_actor = "companion"
        state.turn_phase = (
            "combat_turn" if bool(getattr(state, "in_combat", False)) else "companion_turn"
        )
        flags = dict(state.flags or {})
        flags["spotlight_mode"] = mode
        flags["spotlight_reason"] = reason
        state.flags = flags
        player_location = str(old_room or location)
        witnesses = _witness_ids(state, location)
        events = [
            _event(
                "player_action",
                {
                    "text": player_input,
                    "player_input": player_input,
                    "actor_id": "player",
                    "mode": request.get("mode", "normal"),
                    "acting_entity_id": "player",
                    "resumed": False,
                    "reaction_choice": None,
                    "is_ooc": False,
                },
                actor_id="player",
                location_id=player_location,
                witness_ids=_witness_ids(state, player_location),
            ),
            _event(
                "referee_ruling",
                {
                    "ruling_tier": "auto_succeed",
                    "ruling_reason": "玩家纯交棒让位给队友，不替队友掷骰或行动。",
                    "reject_message": None,
                    "acting_entity_id": "player",
                    "companion_should_speak": False,
                    "is_ooc": False,
                },
                actor_id="player",
                location_id=location,
                witness_ids=witnesses,
            ),
            _event(
                "turn_handoff",
                handoff,
                actor_id="narrator",
                location_id=location,
                witness_ids=witnesses,
                event_index=_HANDOFF_EVENT_INDEX,
                turn_seq=turn_seq,
            ),
        ]
        state_delta = {
            "spotlight_switched": {
                "to": "companion",
                "mode": mode,
                "reason": reason,
            }
        }
        plan = RefereePlan(
            ruling_tier="auto_succeed",
            ruling_reason="玩家纯交棒让位给队友，不替队友掷骰或行动。",
            acting_entity_id="player",
            proposed_ops=[],
            reject_message=None,
            companion_should_speak=False,
            companion_trigger_reason="",
            in_game_minutes_elapsed=0,
            is_ooc=False,
            gm_guidance=(
                "玩家只是把焦点交给队友：只说一句简短自然的交棒话，"
                "不要替队友行动或决定；由队友在接下来的独立回合亲自申报行动。"
            ),
        )
        turn_summary = f"#{turn_seq} 玩家交棒给{companion_name}：{player_input[:80]}"
        ref_pointers = self._ref_pointers(turn_seq)
        await self._commit_turn_atomic(
            session.id,
            turn_seq,
            events=events,
            state=state.model_dump(mode="json"),
            facts=None,
            turn_summary=turn_summary,
            ref_pointers=ref_pointers,
            session_status="active",
            pending_reaction=None,
            ending_id=state.ending_id,
            end_report=None,
            npcs=state.npcs,
            memories=None,
        )
        yield _ev("stage", self._stage(1, "referee", "裁判判定", "completed"))
        yield _ev(
            "referee_ruling",
            {
                "ruling_tier": "auto_succeed",
                "ruling_reason": plan.ruling_reason,
                "acting_entity_id": "player",
                "reject_message": None,
                "companion_should_speak": False,
                "companion_trigger_reason": "",
                "in_game_minutes_elapsed": 0,
                "is_ooc": False,
                "op_types": [],
                "repaired": False,
            },
        )
        yield _ev("stage", self._stage(2, "validator", "规则掷骰校验", "completed"))
        yield _ev("stage", self._stage(3, "commit", "状态落盘", "completed"))
        async for frame in self._finish_stream(
            session=session,
            module_d=module_d,
            state=state,
            plan=plan,
            results=[],
            player_input=player_input,
            acting="player",
            turn_seq=turn_seq,
            request=request,
            companion_response=None,
            new_clue_ids=[],
            state_delta=state_delta,
            verifier_payload={
                "repaired": False,
                "repairs": [],
                "errors": [],
                "rollback_errors": [],
                "rollback_retries": 0,
            },
            resumed=False,
            reaction_choice=None,
            turn_summary=turn_summary,
            ref_pointers=ref_pointers,
            director_result={},
            cold_history_hits=[],
            llm=llm,
            final_narration="",
            turn_usage=None,
            is_ooc=False,
            rollback_retries=0,
            gm_ops=[],
            turn_handoff=handoff,
        ):
            yield frame

    async def _commit_turn_atomic(self, session_id: str, turn_seq: int, **kwargs: Any) -> Any:
        commit_fn = self.repo.commit_turn
        drop_names: set[str] = set()
        try:
            signature = inspect.signature(commit_fn)
            params = signature.parameters
            has_var_kw = any(
                param.kind == inspect.Parameter.VAR_KEYWORD for param in params.values()
            )
            if not has_var_kw:
                drop_names = {key for key in kwargs if key not in params}
        except Exception:
            drop_names = set()
        for key in drop_names:
            kwargs.pop(key, None)
        return await commit_fn(session_id, turn_seq, **kwargs)

    async def _execute_turn(
        self,
        session: Any,
        request: dict[str, Any],
        *,
        llm: Any,
        seed: int | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        module_row, module_d, state_d, state = await self._load_context(session)
        turn_seq = int(session.current_turn or 0) + 1
        state.turn_number = turn_seq
        state.status = "active"
        self._clear_turn_rolls(state)
        player_input = request["player_input"]
        acting = request["acting_entity_id"]
        requested_acting = acting
        if acting == "player":
            if bool(getattr(state, "in_combat", False)) and (
                str(state.active_turn_actor or "player") == "companion"
                or str(state.spotlight_actor or "player") == "companion"
                or str(state.turn_phase or "") in {"companion_turn", "combat_turn"}
            ):
                raise PipelineError(
                    "战斗中轮到队友先攻行动，请等待队友完成这一拍。",
                    code="not_player_turn",
                    status_code=409,
                )
            if not bool(getattr(state, "in_combat", False)) and (
                str(state.spotlight_actor or "player") == "companion"
                or str(state.active_turn_actor or "player") == "companion"
                or str(state.turn_phase or "") == "companion_consulting"
            ):
                # Player interrupts freely in non-combat and retakes the spotlight.
                state.companion_spotlight_actions = 0
                state.spotlight_actor = "player"
                state.active_turn_actor = "player"
                state.companion_consult_count = 0
        pre_player_san = state.player.san
        old_room = (
            self._scene_room_id(state, acting)
            if acting == "companion"
            else state.current_room_id
        )
        if (
            acting == "player"
            and not is_ooc_query(player_input)
            and bool(getattr(state, "companion_enabled", True))
            and state.companion is not None
            and str(state.companion.status or "alive") == "alive"
            and is_pure_spotlight_handoff(
                player_input, str(state.companion.name or "")
            )
        ):
            async for frame in self._execute_pure_handoff_turn(
                session=session,
                module_row=module_row,
                module_d=module_d,
                state=state,
                player_input=player_input,
                turn_seq=turn_seq,
                request=request,
                llm=llm,
                old_room=old_room,
            ):
                yield frame
            return
        seed_value = seed if seed is not None else (state.flags or {}).get("seed")
        reset_usage = getattr(llm, "reset_usage", None)
        if callable(reset_usage):
            reset_usage()

        yield _ev("stage", self._stage(1, "referee", "裁判判定", "running"))
        try:
            facts = await self.repo.get_active_facts(session.id)
        except Exception:
            facts = []
        snippets = self._rules_snippets(player_input, state.ruleset)
        turn_context = await self._assemble_turn_context(
            session,
            module_d,
            state,
            player_input=player_input,
            acting=acting,
            turn_seq=turn_seq,
            facts=facts,
            rules_snippets=snippets,
            llm=llm,
        )
        referee_state = state.model_dump(mode="json")
        if acting == "companion" and state.companion is not None:
            referee_state["current_room_id"] = self._scene_room_id(state, "companion")
        referee_state["active_facts"] = facts[:120]
        referee_state["dynamic_rooms"] = turn_context.get("dynamic_rooms") or {}
        referee = Referee(llm)
        plan = await referee.propose(
            referee_state,
            module_d,
            player_input,
            acting,
            rules_snippets=snippets,
            cold_history_excerpts=turn_context.get("cold_history_excerpts") or None,
            memory_entries=turn_context.get("memory_entries") or None,
            turn_context=turn_context,
        )
        if plan.cold_history_query and turn_seq > 1:
            new_hits = await self._enrich_turn_context_cold_history(
                turn_context,
                session.id,
                player_input,
                turn_seq,
                plan.cold_history_query,
            )
            if new_hits and plan.ruling_tier != "reject_overreach":
                try:
                    requery_plan = await referee.propose(
                        referee_state,
                        module_d,
                        player_input,
                        acting,
                        rules_snippets=snippets,
                        cold_history_excerpts=turn_context.get("cold_history_excerpts") or None,
                        memory_entries=turn_context.get("memory_entries") or None,
                        turn_context=turn_context,
                    )
                    if requery_plan is not None:
                        plan = requery_plan
                except Exception:
                    pass
        plan = self._sanitize_referee_plan(plan, player_input)
        if requested_acting == "player":
            comp_name = (
                str(state.companion.name or "")
                if state.companion is not None
                else ""
            )
            if is_pure_spotlight_handoff(
                player_input, comp_name
            ) or has_player_substantive_action(player_input, comp_name):
                plan = self._restrict_referee_plan_to_player(plan)
        if plan.acting_entity_id == "companion":
            acting = "companion"
            if state.companion is not None:
                referee_state["current_room_id"] = self._scene_room_id(state, "companion")
                turn_context = self._refresh_turn_context_from_state(
                    turn_context, state, module_d
                )

        def _redact_plan(current: RefereePlan) -> RefereePlan:
            clean_reason = self._redact_public_text(current.ruling_reason, module_d, state) or ""
            clean_reject = self._redact_public_text(current.reject_message, module_d, state)
            clean_guidance = self._redact_public_text(current.gm_guidance, module_d, state) or ""
            if (
                clean_reason != current.ruling_reason
                or clean_reject != current.reject_message
                or clean_guidance != current.gm_guidance
            ):
                return current.model_copy(
                    update={
                        "ruling_reason": clean_reason,
                        "reject_message": clean_reject,
                        "gm_guidance": clean_guidance,
                    }
                )
            return current

        plan = _redact_plan(plan)
        is_ooc = bool(getattr(plan, "is_ooc", False) or is_ooc_query(player_input))
        if is_ooc:
            plan = plan.model_copy(update={"is_ooc": True, "in_game_minutes_elapsed": 0})

        roll_ops: list[Any] = []
        if plan.ruling_tier in {"require_check", "hidden_check"}:
            roll_ops = [
                op for op in plan.proposed_ops if str(getattr(op, "op", "")) == "roll_check"
            ]
        results: list[Any] = []
        step_repair_errors: list[dict[str, Any]] = []
        repaired = False
        if roll_ops and not is_ooc:
            report = self._dry_run(
                state, self._validation_ops(roll_ops), module_d, state.ruleset
            )
            if not report.ok:
                repaired = True
                orig_errors = [
                    issue.model_dump(mode="json") for issue in report.errors
                ]
                step_repair_errors = orig_errors
                repaired_plan: RefereePlan | None = None
                try:
                    repaired_plan = await referee.propose(
                        referee_state,
                        module_d,
                        player_input,
                        acting,
                        rules_snippets=snippets,
                        repair_errors=orig_errors,
                        cold_history_excerpts=turn_context.get("cold_history_excerpts") or None,
                        memory_entries=turn_context.get("memory_entries") or None,
                        turn_context=turn_context,
                    )
                except Exception:
                    repaired_plan = None
                if repaired_plan is not None:
                    repaired_plan = self._sanitize_referee_plan(
                        repaired_plan, player_input
                    )
                    repaired_plan = _redact_plan(repaired_plan)
                if repaired_plan is not None and repaired_plan.ruling_tier == "reject_overreach":
                    plan = repaired_plan
                    roll_ops = []
                elif repaired_plan is not None and repaired_plan.ruling_tier in {
                    "require_check",
                    "hidden_check",
                }:
                    candidate_rolls = [
                        op
                        for op in repaired_plan.proposed_ops
                        if str(getattr(op, "op", "")) == "roll_check"
                    ]
                    report2 = (
                        self._dry_run(
                            state,
                            self._validation_ops(candidate_rolls),
                            module_d,
                            state.ruleset,
                        )
                        if candidate_rolls
                        else DryRunReport(ok=True)
                    )
                    if report2.ok and candidate_rolls:
                        plan = repaired_plan
                        roll_ops = candidate_rolls
                    else:
                        bad = {
                            issue.op_index
                            for issue in report2.errors
                            if issue.op_index is not None
                        }
                        valid_ops = [
                            op
                            for index, op in enumerate(candidate_rolls)
                            if index not in bad
                        ]
                        if valid_ops and self._dry_run(
                            state,
                            self._validation_ops(valid_ops),
                            module_d,
                            state.ruleset,
                        ).ok:
                            plan = repaired_plan.model_copy(
                                update={"proposed_ops": valid_ops}
                            )
                            roll_ops = valid_ops
                        else:
                            plan = repaired_plan.model_copy(
                                update={
                                    "ruling_tier": "auto_succeed",
                                    "proposed_ops": [],
                                    "gm_guidance": repaired_plan.gm_guidance
                                    or "检定提案未通过确定性校验，由 GM 按常规行动叙述。",
                                }
                            )
                            roll_ops = []
                        step_repair_errors = [
                            issue.model_dump(mode="json") for issue in report2.errors
                        ] or orig_errors
                elif repaired_plan is not None:
                    plan = repaired_plan
                    roll_ops = []
                else:
                    bad = {
                        issue.op_index
                        for issue in report.errors
                        if issue.op_index is not None
                    }
                    valid_ops = [
                        op for index, op in enumerate(roll_ops) if index not in bad
                    ]
                    if valid_ops and self._dry_run(
                        state,
                        self._validation_ops(valid_ops),
                        module_d,
                        state.ruleset,
                    ).ok:
                        plan = plan.model_copy(update={"proposed_ops": valid_ops})
                        roll_ops = valid_ops
                    else:
                        plan = plan.model_copy(
                            update={
                                "ruling_tier": "auto_succeed",
                                "proposed_ops": [],
                                "gm_guidance": plan.gm_guidance
                                or "检定提案未通过确定性校验，由 GM 按常规行动叙述。",
                            }
                        )
                        roll_ops = []
                plan = _redact_plan(plan)
                if plan.acting_entity_id == "companion":
                    acting = "companion"
                    if state.companion is not None:
                        referee_state["current_room_id"] = self._scene_room_id(
                            state, "companion"
                        )
                        turn_context = self._refresh_turn_context_from_state(
                            turn_context, state, module_d
                        )
                if plan.is_ooc:
                    is_ooc = True
                    plan = plan.model_copy(update={"in_game_minutes_elapsed": 0})
        yield _ev("stage", self._stage(1, "referee", "裁判判定", "completed"))
        yield _ev(
            "referee_ruling",
            {
                "ruling_tier": plan.ruling_tier,
                "ruling_reason": plan.ruling_reason,
                "acting_entity_id": plan.acting_entity_id,
                "reject_message": plan.reject_message,
                "companion_should_speak": plan.companion_should_speak,
                "companion_trigger_reason": plan.companion_trigger_reason,
                "in_game_minutes_elapsed": plan.in_game_minutes_elapsed,
                "is_ooc": bool(plan.is_ooc),
                "op_types": [str(getattr(op, "op", "")) for op in plan.proposed_ops],
                "repaired": repaired,
            },
        )
        if repaired and not step_repair_errors:
            yield _ev(
                "verifier_notice",
                {
                    "code": "verifier_repair",
                    "message": "裁判检定提案已通过一次自动修复。",
                    "repaired": True,
                },
            )
        elif step_repair_errors:
            yield _ev(
                "verifier_notice",
                {
                    "code": "verifier_repair",
                    "message": "裁判检定提案已按确定性校验反馈修正。",
                    "errors": step_repair_errors,
                    "repaired": True,
                },
            )

        pre_clue_ids = self._clue_ids(state)
        if plan.ruling_tier != "reject_overreach":
            if turn_seq > 1 and not is_ooc:
                try:
                    from app.rules.executor import tick_conditions

                    tick_conditions(state, turn_number=turn_seq)
                except Exception:
                    logger.debug("tick_conditions skipped", exc_info=True)
            yield _ev("stage", self._stage(2, "validator", "规则掷骰校验", "running"))
            if roll_ops and not is_ooc:
                try:
                    results = self._execute_all(
                        state, roll_ops, module_d, turn_seq, seed_value
                    )
                except Exception as exc:
                    logger.warning("Roll check execution raised", exc_info=True)
                    yield _ev(
                        "verifier_notice",
                        {
                            "code": "execution_error",
                            "message": f"规则执行异常：{exc}"[:300],
                        },
                    )
                    results = []
            if not is_ooc:
                self._apply_elapsed(state, plan)
            self._record_turn_rolls(state, results)
            yield _ev("stage", self._stage(2, "validator", "规则掷骰校验", "completed"))
        else:
            results = []
            self._record_turn_rolls(state, [])

        public_rolls, hidden_rolls = self._collect_rolls(results)
        if public_rolls or hidden_rolls or plan.proposed_ops:
            yield _ev(
                "dice",
                {
                    "dice_rolls": public_rolls,
                    "hidden_count": len(hidden_rolls),
                    "auto_success": not public_rolls and not hidden_rolls,
                    "ruling_tier": plan.ruling_tier,
                },
            )

        pause = self._should_pause(state, plan, results)
        if pause is not None and (pause["can_luck"] or pause["can_push"]):
            async for frame in self._pause_turn(
                session,
                state,
                plan,
                results,
                request,
                turn_seq,
                seed_value,
                old_room,
                pause,
                pre_state=state_d,
                turn_context=turn_context,
            ):
                yield frame
            return

        async for frame in self._finalize_turn(
            session=session,
            module_row=module_row,
            module_d=module_d,
            state=state,
            plan=plan,
            results=results,
            player_input=player_input,
            acting=acting,
            turn_seq=turn_seq,
            seed=seed_value,
            old_room=old_room,
            request=request,
            verifier_errors=step_repair_errors,
            pre_clue_ids=pre_clue_ids,
            cold_history_hits=turn_context.get("cold_history_excerpts") or [],
            llm=llm,
            turn_context=turn_context,
            pre_player_san=pre_player_san,
        ):
            yield frame

    # ------------------------------------------------------------------
    # CoC Luck / Push pause + resume
    # ------------------------------------------------------------------
    async def _pause_turn(
        self,
        session: Any,
        state: SessionState,
        plan: RefereePlan,
        results: list[Any],
        request: dict[str, Any],
        turn_seq: int,
        seed: int | None,
        old_room: str | None,
        pause: dict[str, Any],
        *,
        pre_state: dict[str, Any],
        turn_context: dict[str, Any] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        public_rolls, _hidden = self._collect_rolls(results)
        prompt = _pending_prompt(
            pause.get("skill"),
            pause["roll_total"],
            pause["target"],
            pause["luck_cost"],
            bool(pause["can_push"]),
        )
        pending = PendingReaction(
            kind="coc_luck_push",
            turn_number=turn_seq,
            skill=pause.get("skill"),
            roll=pause["roll_total"],
            target=pause["target"],
            luck_cost=pause["luck_cost"],
            can_push=bool(pause["can_push"]),
            prompt=prompt,
            stash={
                "plan": plan.model_dump(mode="json"),
                "state": state.model_dump(mode="json"),
                "pre_state": pre_state,
                "results": [
                    result.model_dump(mode="json") if hasattr(result, "model_dump") else as_dict(result)
                    for result in results
                ],
                "player_input": request["player_input"],
                "acting_entity_id": request["acting_entity_id"],
                "mode": request.get("mode", "normal"),
                "delegated": bool(request.get("delegated", False)),
                "seed": seed,
                "turn_seq": turn_seq,
                "old_room": old_room,
                "dice_rolls": public_rolls,
                "turn_context": turn_context or {},
            },
        )
        await self.repo.update_session(
            session.id,
            status="waiting_reaction",
            pending_reaction_json=pending.model_dump(mode="json"),
        )
        if self.cache is not None:
            try:
                await self.cache.delete_view(session.id)
            except Exception:
                pass
        view = await self.build_session_view(session.id, use_cache=False)
        public_pending = _public_pending(pending.model_dump(mode="json"))
        yield _ev(
            "reaction_required",
            {
                "session_id": session.id,
                "turn_seq": turn_seq,
                **(public_pending or {}),
            },
        )
        yield _ev(
            "state_patch",
            {
                "session_id": session.id,
                "state_revision": view.get("state_revision"),
                "session": view,
                "pending_reaction": public_pending,
            },
        )
        result = {
            "session_id": session.id,
            "turn_seq": turn_seq,
            "status": "waiting_reaction",
            "ruling_tier": plan.ruling_tier,
            "narration": "",
            "dice_rolls": public_rolls,
            "companion": None,
            "action_cards": view.get("action_cards", []),
            "pending_reaction": public_pending,
            "session": view,
            "state_delta": {},
            "is_ooc": bool(getattr(plan, "is_ooc", False)),
            "rollback_retries": 0,
        }
        await self._save_idempotent(session.id, request["client_request_id"], result)
        yield _ev("done", result)

    def _mark_roll_success(self, results: list[Any], luck_cost: int) -> None:
        for result in results:
            roll = getattr(result, "roll", None)
            if roll is None:
                continue
            if (
                getattr(roll, "actor_id", "player") == "player"
                and not getattr(roll, "success", False)
                and not getattr(roll, "is_hidden", False)
                and not getattr(roll, "fumble", False)
            ):
                roll.success = True
                roll.tier = "luck"
                details = dict(getattr(roll, "details", {}) or {})
                details["luck_spent"] = luck_cost
                roll.details = details
                result.description = (result.description or "") + "（花费幸运改为成功）"
                break

    async def _resume_turn(
        self,
        session: Any,
        request: dict[str, Any],
        *,
        llm: Any,
        seed: int | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        from app.rules.models import OpExecutionResult

        pending = as_dict(session.pending_reaction_json)
        stash = as_dict(pending.get("stash"))
        if not stash:
            raise PipelineError(
                "pending reaction stash is missing", code="reaction_stash_missing", status_code=500
            )
        module_row = await self.repo.get_module(session.module_id)
        if module_row is None:
            raise ModuleNotFound(f"module {session.module_id!r} not found")
        module_d = _module_blueprint(module_row)
        reset_usage = getattr(llm, "reset_usage", None)
        if callable(reset_usage):
            reset_usage()
        plan = RefereePlan.model_validate(stash.get("plan") or {})
        choice = request["choice"]
        seed_value = seed if seed is not None else stash.get("seed")
        turn_seq = _num(stash.get("turn_seq") or pending.get("turn_number"), int(session.current_turn or 0) + 1)
        player_input = str(stash.get("player_input") or "")
        acting = str(stash.get("acting_entity_id") or "player")
        old_room = stash.get("old_room")
        yield _ev(
            "stage",
            self._stage(1, "referee", "裁判判定", "completed", resumed=True, choice=choice),
        )
        yield _ev(
            "referee_ruling",
            {
                "ruling_tier": plan.ruling_tier,
                "ruling_reason": plan.ruling_reason,
                "acting_entity_id": plan.acting_entity_id,
                "reject_message": plan.reject_message,
                "companion_should_speak": plan.companion_should_speak,
                "is_ooc": bool(plan.is_ooc),
                "resumed": True,
                "reaction_choice": choice,
            },
        )
        results = [
            OpExecutionResult.model_validate(item) for item in (stash.get("results") or [])
        ]
        escalated = False
        if choice == "accept":
            # Do NOT rerun Step 3 dice; reuse the exact stashed roll outcome.
            state = SessionState.model_validate(stash.get("state") or {})
            self._record_turn_rolls(state, results)
        elif choice == "spend_luck":
            state = SessionState.model_validate(stash.get("state") or {})
            cost = _num(pending.get("luck_cost"), 0)
            luck = state.player.luck
            if luck is None or _num(luck) < cost:
                raise InvalidRequest(
                    "幸运值不足，无法花费幸运强行成功。", code="not_enough_luck", status_code=409
                )
            state.player.luck = _num(luck) - cost
            self._mark_roll_success(results, cost)
            self._record_turn_rolls(state, results)
        else:  # push_roll: reroll only the CoC check, never re-run Referee/plugins
            state = SessionState.model_validate(stash.get("pre_state") or stash.get("state") or {})
            self._clear_turn_rolls(state)
            push_ops = [
                op
                for op in plan.proposed_ops
                if str(getattr(op, "op", "")) == "roll_check"
            ]
            push_seed = _num(seed_value, _num((state.flags or {}).get("seed"), 0)) + 7919
            results = self._execute_all(state, push_ops, module_d, turn_seq, push_seed)
            state.flags["_push_turn"] = turn_seq
            state.flags["_pushed_this_turn"] = True
            escalated = True
            self._apply_elapsed(state, plan)
            self._record_turn_rolls(state, results)
        state.session_id = session.id
        state.module_id = session.module_id
        state.ruleset = session.ruleset
        state.turn_number = turn_seq
        state.status = "active"
        state.pending_reaction = None
        pre_state_d = as_dict(stash.get("pre_state") or stash.get("state") or {})
        pre_player_san = as_dict(pre_state_d.get("player") or {}).get("san")
        pre_clue_ids = self._clue_ids(stash.get("pre_state") or stash.get("state") or {})
        public_rolls, hidden_rolls = self._collect_rolls(results)
        turn_context = stash.get("turn_context")
        if isinstance(turn_context, dict) and turn_context:
            turn_context = _deep_copy(turn_context)
            turn_context["player_input"] = player_input
            turn_context["acting_entity_id"] = acting
            turn_context["turn_number"] = turn_seq
            self._refresh_turn_context_from_state(turn_context, state, module_d)
        else:
            turn_context = await self._assemble_turn_context(
                session,
                module_d,
                state,
                player_input=player_input,
                acting=acting,
                turn_seq=turn_seq,
                llm=llm,
            )
        yield _ev("stage", self._stage(2, "validator", "规则掷骰校验", "completed", resumed=True))
        yield _ev(
            "dice",
            {
                "dice_rolls": public_rolls,
                "hidden_count": len(hidden_rolls),
                "resumed": True,
                "choice": choice,
                "auto_success": choice == "spend_luck",
            },
        )
        async for frame in self._finalize_turn(
            session=session,
            module_row=module_row,
            module_d=module_d,
            state=state,
            plan=plan,
            results=results,
            player_input=player_input,
            acting=acting,
            turn_seq=turn_seq,
            seed=seed_value,
            old_room=old_room,
            request=request,
            resumed=True,
            reaction_choice=choice,
            escalated=escalated,
            pre_clue_ids=pre_clue_ids,
            cold_history_hits=turn_context.get("cold_history_excerpts") or [],
            llm=llm,
            turn_context=turn_context,
            pre_player_san=pre_player_san,
        ):
            yield frame

    def _clue_ids(self, state_or_dict: Any) -> set[str]:
        if isinstance(state_or_dict, dict):
            entries = state_or_dict.get("discovered_clues") or []
        else:
            entries = getattr(state_or_dict, "discovered_clues", None) or []
        result: set[str] = set()
        for entry in entries:
            if isinstance(entry, dict):
                clue_id = entry.get("clue_id")
            else:
                clue_id = entry
            if clue_id:
                result.add(str(clue_id))
        return result

    def _auto_follow_companion(
        self,
        state: SessionState,
        old_room: str | None,
        player_input: str | None = None,
    ) -> bool:
        """Move an alive, trusting companion along when the player changes rooms."""
        comp = state.companion
        if comp is None or not old_room or str(old_room) == str(state.current_room_id):
            return False
        if comp.status != "alive":
            return False
        if str(comp.room_id or "") != str(old_room):
            return False
        if _num(comp.trust, 50) < 30:
            return False
        if player_input and _SPLIT_COMPANION_RE.search(str(player_input)):
            # Player explicitly asked to split up ("你留在这，我先去…"):
            # never drag the companion across rooms.
            return False
        comp.room_id = state.current_room_id
        return True

    def _sync_combat_and_counterattack(
        self,
        state: SessionState,
        module_d: dict[str, Any],
        plan: RefereePlan,
        results: list[Any],
        old_room: str | None,
        turn_seq: int,
        seed: int | None,
    ) -> dict[str, Any]:
        """Maintain live ``state.in_combat`` lifecycle and resolve hostile counter-attacks."""
        from app.rules import dice as dice_mod
        from app.rules.models import DiceRollResult, OpExecutionResult

        delta: dict[str, Any] = {}
        attack_occurred = False
        for op in plan.proposed_ops:
            op_name = str(getattr(op, "op", ""))
            params = as_dict(getattr(op, "params", {}))
            target_id = getattr(op, "target_id", None) or params.get("target_id")
            is_offensive = (
                (op_name == "roll_check" and str(params.get("kind") or "") in {"attack", "spell_attack"})
                or (op_name == "cast_srd_spell" and target_id and str(target_id) in state.npcs)
                or (
                    op_name == "modify_stat"
                    and str(params.get("stat") or "") == "hp"
                    and _num(params.get("delta"), 0) < 0
                    and target_id
                    and str(target_id) in state.npcs
                )
            )
            if is_offensive:
                attack_occurred = True
                if target_id and str(target_id) in state.npcs:
                    npc_obj = state.npcs[str(target_id)]
                    if npc_obj.status == "alive":
                        npc_obj.attitude = "hostile"
                        state.in_combat = True
        for res in results:
            roll = getattr(res, "roll", None)
            if roll is not None and str(getattr(roll, "kind", "")) in {"attack", "spell_attack"}:
                attack_occurred = True

        hostiles = [
            npc
            for npc in state.npcs.values()
            if npc.room_id == state.current_room_id
            and npc.status == "alive"
            and str(npc.attitude or "").lower() == "hostile"
        ]
        if not hostiles:
            if state.in_combat:
                state.in_combat = False
                delta["combat_ended"] = True
            return delta

        if attack_occurred:
            state.in_combat = True
        if not state.in_combat or plan.ruling_tier == "reject_overreach":
            return delta
        if state.player.status != "alive":
            return delta
        # Do not counter-attack on a non-attack room arrival turn unless already in combat in same room.
        if str(old_room or "") != str(state.current_room_id or "") and not attack_occurred:
            return delta

        attacker = hostiles[0]
        npc_spec = next(
            (spec for spec in module_npcs(module_d) if str(spec.get("npc_id")) == str(attacker.npc_id)),
            {},
        )
        atk_seed = (int(seed) + turn_seq * 131 + 17) if isinstance(seed, int) else None
        dmg_seed = (int(seed) + turn_seq * 131 + 29) if isinstance(seed, int) else None

        if state.ruleset == "dnd5e":
            atk_bonus = _num(
                getattr(attacker, "attack_bonus", None)
                if getattr(attacker, "attack_bonus", None) is not None
                else npc_spec.get("attack_bonus"),
                3,
            )
            dmg_expr = str(
                getattr(attacker, "damage_dice", None)
                or npc_spec.get("damage_dice")
                or "1d6+1"
            )
            try:
                from app.rules.executor import _actor_ac

                raw_temp_ac = (state.flags or {}).get("temp_ac_bonus")
                if isinstance(raw_temp_ac, (int, float)):
                    target_ac = max(10, _num(state.player.ac, 12) + int(raw_temp_ac))
                else:
                    target_ac = max(
                        10,
                        int(
                            _actor_ac(
                                state.player, state, kind="player", turn_number=turn_seq
                            )
                        ),
                    )
            except Exception:
                raw_temp_ac = (state.flags or {}).get("temp_ac_bonus")
                bonus_ac = 0
                if isinstance(raw_temp_ac, dict):
                    entry = raw_temp_ac.get(state.player.actor_id or "player") or raw_temp_ac.get("player")
                    if isinstance(entry, dict):
                        expires = entry.get("expires_turn")
                        if expires is None or _num(expires, 0) >= turn_seq:
                            bonus_ac = _num(entry.get("value"), 0)
                    elif isinstance(entry, (int, float)):
                        bonus_ac = int(entry)
                elif isinstance(raw_temp_ac, (int, float)):
                    bonus_ac = int(raw_temp_ac)
                target_ac = max(10, _num(state.player.ac, 12) + bonus_ac)
            d20_res = dice_mod.roll_d20_dnd(
                modifier=atk_bonus, advantage="normal", dc=target_ac, seed=atk_seed
            )
            raw_die = int(d20_res["kept"])
            total = int(d20_res["total"])
            crit = raw_die == 20
            fumble = raw_die == 1
            hit = (not fumble) and (crit or total >= target_ac)
            dmg = 0
            desc = f"{attacker.name}反击（1d20+{atk_bonus}={total} vs AC {target_ac}）"
            if hit:
                rolled_dmg = dice_mod.roll_expression(dmg_expr, seed=dmg_seed)
                dmg = max(1, int(rolled_dmg["total"]) * (2 if crit else 1))
                remaining = dmg
                if _num(state.player.temp_hp, 0) > 0:
                    absorbed = min(_num(state.player.temp_hp, 0), remaining)
                    state.player.temp_hp = _num(state.player.temp_hp, 0) - absorbed
                    remaining -= absorbed
                if remaining > 0:
                    state.player.hp = max(0, _num(state.player.hp, 0) - remaining)
                    if state.player.hp <= 0:
                        state.player.status = "unconscious"
                    if state.player.concentration:
                        try:
                            from app.rules import dnd5e as dnd_rules

                            conc = dnd_rules.concentration_check(
                                state.player, remaining, seed=dmg_seed
                            )
                            if not conc.get("maintained", True):
                                state.player.concentration = None
                                desc += "，专注被打断"
                        except Exception:
                            pass
                desc += f"，命中造成 {dmg} 点伤害（剩余 HP {state.player.hp}/{state.player.max_hp}）。"
            else:
                desc += "，未命中。"
            counter_roll = DiceRollResult(
                label=f"{attacker.name} 反击",
                dice_expr=f"1d20+{atk_bonus}",
                rolls=[raw_die],
                kept=raw_die,
                total=total,
                target=target_ac,
                tier="critical" if crit else ("success" if hit else ("fumble" if fumble else "failure")),
                success=hit,
                critical=crit,
                fumble=fumble,
                actor_id=attacker.npc_id,
                skill="attack",
                kind="attack",
                details={"damage": dmg, "counterattack": True},
            )
            results.append(
                OpExecutionResult(
                    op="roll_check",
                    success=hit,
                    roll=counter_roll,
                    state_delta={"player_hp": state.player.hp, "counterattack_damage": dmg},
                    description=desc,
                )
            )
        else:
            skills = attacker.skills or npc_spec.get("skills") or {}
            skill_pct = _num(
                skills.get("格斗") or skills.get("Fighting") or skills.get("射击"),
                45,
            )
            dmg_expr = str(
                getattr(attacker, "damage_dice", None)
                or npc_spec.get("damage_dice")
                or "1d4"
            )
            d100_res = dice_mod.roll_d100_coc(skill_pct, bonus_penalty=0, seed=atk_seed)
            total = int(d100_res["kept"])
            hit = bool(d100_res["success"])
            crit = bool(d100_res["critical"])
            fumble = bool(d100_res["fumble"])
            dmg = 0
            desc = f"{attacker.name}反击（d100={total} / {skill_pct}）"
            if hit:
                rolled_dmg = dice_mod.roll_expression(dmg_expr, seed=dmg_seed)
                dmg = max(1, int(rolled_dmg["total"]))
                try:
                    from app.rules import coc7e as coc_rules

                    apply_fn = getattr(coc_rules, "apply_coc_damage", None)
                    if callable(apply_fn):
                        dmg_info = apply_fn(state.player, dmg, seed=dmg_seed)
                        dmg = int(dmg_info.get("final_damage", dmg))
                    else:
                        state.player.hp = max(0, _num(state.player.hp, 0) - dmg)
                        if state.player.hp <= 0:
                            state.player.status = "unconscious"
                except Exception:
                    state.player.hp = max(0, _num(state.player.hp, 0) - dmg)
                    if state.player.hp <= 0:
                        state.player.status = "unconscious"
                desc += f"，命中造成 {dmg} 点伤害（剩余 HP {state.player.hp}/{state.player.max_hp}）。"
            else:
                desc += "，被你躲开。"
            counter_roll = DiceRollResult(
                label=f"{attacker.name} 反击",
                dice_expr="1d100",
                rolls=[total],
                kept=total,
                total=total,
                target=skill_pct,
                tier="critical" if crit else ("regular" if hit else ("fumble" if fumble else "failure")),
                success=hit,
                critical=crit,
                fumble=fumble,
                actor_id=attacker.npc_id,
                skill="格斗",
                kind="attack",
                details={"damage": dmg, "counterattack": True},
            )
            results.append(
                OpExecutionResult(
                    op="roll_check",
                    success=hit,
                    roll=counter_roll,
                    state_delta={"player_hp": state.player.hp, "counterattack_damage": dmg},
                    description=desc,
                )
            )
        delta["in_combat"] = True
        delta["counterattack_by"] = attacker.npc_id
        return delta

    def _transfer_companion_ho_item(
        self, state: SessionState, module_d: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Hand over the companion's private HO item (e.g. brass_key) once trust unlocks it."""
        comp = state.companion
        if comp is None or not comp.inventory:
            return None
        door_keys: set[str] = set()
        for room in module_rooms(module_d):
            for exit_spec in room.get("exits") or []:
                key = as_dict(exit_spec).get("lock_key_item_id")
                if key:
                    door_keys.add(str(key))
        chosen = None
        for item in comp.inventory:
            if str(item.item_id or "") in door_keys:
                chosen = item
                break
        if chosen is None:
            for item in comp.inventory:
                if str(item.item_type or "") in {"key", "quest", "misc"}:
                    chosen = item
                    break
        if chosen is None:
            return None
        transferred = chosen.model_copy(deep=True)
        transferred.quantity = 1
        if chosen.quantity > 1:
            chosen.quantity -= 1
        else:
            comp.inventory = [i for i in comp.inventory if i is not chosen]
        existing = next(
            (i for i in state.player.inventory if i.item_id == transferred.item_id),
            None,
        )
        if existing is not None:
            existing.quantity += 1
        else:
            state.player.inventory = list(state.player.inventory) + [transferred]
        return transferred.model_dump(mode="json")

    async def _run_gm_story_transaction(
        self,
        *,
        state: SessionState,
        module_d: dict[str, Any],
        plan: RefereePlan,
        turn_context: dict[str, Any],
        roll_dicts: list[dict[str, Any]],
        player_input: str,
        acting: str,
        turn_seq: int,
        seed: int | None,
        llm: Any,
        narrator: Narrator,
        handoff_target: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        is_ooc = bool(getattr(plan, "is_ooc", False) or is_ooc_query(player_input))
        verdict_payload = {
            "ruling_tier": plan.ruling_tier,
            "ruling_reason": plan.ruling_reason,
            "reject_message": plan.reject_message,
            "gm_guidance": plan.gm_guidance,
            "is_ooc": is_ooc,
            "acting_entity_id": plan.acting_entity_id,
            "companion_should_speak": plan.companion_should_speak,
            "companion_trigger_reason": plan.companion_trigger_reason,
            "in_game_minutes_elapsed": plan.in_game_minutes_elapsed,
            "player_input": player_input,
        }
        base_state = state
        base_memory_notes = _deep_copy((base_state.flags or {}).get("memory_notes") or [])
        base_rolls = _deep_copy(
            (base_state.flags or {}).get("_turn_rolls") or roll_dicts or []
        )
        accepted: dict[str, Any] | None = None
        last_errors: list[dict[str, Any]] = []
        rollback_retries = 0
        for attempt in range(3):
            attempt_context = _deep_copy(turn_context or {})
            attempt_context["player_input"] = player_input
            attempt_context["acting_entity_id"] = acting
            attempt_context["turn_number"] = turn_seq
            attempt_context["is_ooc"] = is_ooc
            attempt_context["next_turn_actor"] = (
                handoff_target["next_actor"] if handoff_target else ""
            )
            attempt_context["next_turn_name"] = (
                handoff_target["next_name"] if handoff_target else ""
            )
            self._refresh_turn_context_from_state(
                attempt_context, base_state, module_d
            )
            try:
                story = await narrator.generate_story(
                    attempt_context,
                    verdict=verdict_payload,
                    dice_results=base_rolls,
                    rollback_errors=last_errors,
                    audit_state=base_state.model_dump(mode="json"),
                    llm=llm,
                )
            except Exception:
                logger.warning("GM Story generation failed", exc_info=True)
                story = GMStoryResponse(narration="", state_ops=[], memory_note=None, is_ooc=is_ooc)
            narration_raw = str(getattr(story, "narration", "") or "")
            memory_note = getattr(story, "memory_note", None)
            handoff_line_raw = getattr(story, "handoff_line", None)
            raw_ops = list(getattr(story, "state_ops", None) or [])
            if is_ooc:
                raw_ops = []
                memory_note = None
            elif plan.ruling_tier == "reject_overreach":
                raw_ops = []
            atomic_ops, errors = self._coerce_gm_ops(raw_ops)
            if atomic_ops:
                atomic_ops = self._strip_companion_move_ops(
                    atomic_ops, base_state, acting=acting
                )
                atomic_ops = self._strip_companion_action_ops(
                    atomic_ops, base_state, acting=acting
                )
            candidate = _deep_copy(base_state)
            candidate_flags = dict(candidate.flags or {})
            candidate_flags["_turn_rolls"] = _deep_copy(base_rolls)
            candidate.flags = candidate_flags
            exec_results: list[Any] = []
            attempt_ok = False
            if not errors:
                self._normalize_purchase_ops(atomic_ops, candidate, module_d)
                report = self._dry_run(
                    candidate,
                    self._validation_ops(atomic_ops),
                    module_d,
                    candidate.ruleset,
                )
                if not report.ok:
                    errors = self._rollback_errors_from_report(report, atomic_ops)
                elif atomic_ops:
                    try:
                        exec_results = self._execute_all(
                            candidate, atomic_ops, module_d, turn_seq, seed
                        )
                    except Exception as exc:
                        errors.append(
                            {
                                "code": "execution_error",
                                "message": f"规则执行异常：{exc}"[:300],
                                "op_index": None,
                            }
                        )
                        exec_results = []
                    else:
                        for index, result in enumerate(exec_results):
                            if bool(getattr(result, "success", False)):
                                continue
                            message = str(
                                getattr(result, "description", "")
                                or getattr(result, "error", "")
                                or "操作执行失败"
                            )
                            code = (
                                "insufficient_gold"
                                if ("金币不足" in message or "insufficient_gold" in message.lower())
                                else "execution_failed"
                            )
                            error_entry = {
                                "code": code,
                                "message": message[:300],
                                "op_index": index,
                            }
                            if index < len(atomic_ops):
                                try:
                                    error_entry["op"] = atomic_ops[index].model_dump(mode="json")
                                except Exception:
                                    pass
                            errors.append(error_entry)
                if not errors:
                    try:
                        applied_gold_delta = int(
                            getattr(candidate.player, "gold", 0) or 0
                        ) - int(getattr(base_state.player, "gold", 0) or 0)
                    except (TypeError, ValueError):
                        applied_gold_delta = 0
                    from app.verifier.validator import check_narration_gold_consistency

                    gold_mismatch = check_narration_gold_consistency(
                        narration_raw,
                        applied_gold_delta=applied_gold_delta,
                        is_ooc=is_ooc,
                        ruling_tier=plan.ruling_tier,
                    )
                    if gold_mismatch is not None:
                        errors.append(gold_mismatch)
                    else:
                        attempt_ok = True
            if attempt_ok:
                accepted = {
                    "state": candidate,
                    "ops": atomic_ops,
                    "results": exec_results,
                    "narration": narration_raw,
                    "memory_note": memory_note,
                    "handoff_line": handoff_line_raw,
                }
                rollback_retries = attempt
                break
            self._record_unpaid_declined(
                base_state, atomic_ops, errors, turn_seq, module_d
            )
            last_errors = self._sanitize_rollback_errors(
                errors
                or [
                    {
                        "code": "invalid_gm_output",
                        "message": "GM 未给出合法状态操作。",
                        "op_index": None,
                    }
                ],
                module_d,
                base_state,
            )
            rollback_retries = min(attempt + 1, 2)
            if attempt >= 2:
                break
        if accepted is None:
            # Safe zero-op fallback: discard illegal narration/ops/memory_note.
            fallback_narration = self._safe_fallback_narration(
                base_state, module_d, plan, last_errors
            )
            return {
                "accepted": False,
                "state": base_state,
                "ops": [],
                "results": [],
                "narration": fallback_narration,
                "memory_note": None,
                "handoff_line": None,
                "handoff_target": handoff_target,
                "rollback_errors": last_errors,
                "rollback_retries": rollback_retries,
                "base_memory_notes": base_memory_notes,
            }
        return {
            "accepted": True,
            "state": accepted["state"],
            "ops": accepted["ops"],
            "results": accepted["results"],
            "narration": accepted["narration"],
            "memory_note": accepted["memory_note"],
            "handoff_line": accepted.get("handoff_line"),
            "handoff_target": handoff_target,
            "rollback_errors": last_errors,
            "rollback_retries": rollback_retries,
            "base_memory_notes": base_memory_notes,
        }

    async def _build_turn_events_and_companion(
        self,
        *,
        session: Any,
        state: SessionState,
        module_d: dict[str, Any],
        plan: RefereePlan,
        accepted_ops: list[Any],
        results: list[Any],
        player_input: str,
        acting: str,
        turn_seq: int,
        old_room: str | None,
        request: dict[str, Any],
        resumed: bool,
        reaction_choice: str | None,
        director_result: dict[str, Any],
        storylet: dict[str, Any] | None,
        new_clue_ids: list[str],
        companion_followed: bool,
        combat_delta: dict[str, Any],
        llm: Any = None,
        is_ooc: bool = False,
        verifier_diagnostic: dict[str, Any] | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any], CompanionResponse | None, list[dict[str, Any]]]:
        location = self._scene_room_id(state, acting)
        witnesses = _witness_ids(state, location)
        old_witnesses = _witness_ids(state, old_room)
        events: list[dict[str, Any]] = []
        companion_autonomous = bool(
            acting == "companion" and request.get("companion_autonomous")
        )
        action_target = "companion" if acting == "companion" else "player"
        action_event_type = (
            "companion_action" if companion_autonomous else "player_action"
        )
        action_payload: dict[str, Any] = {
            "text": player_input,
            "player_input": player_input,
            "actor_id": action_target,
            "mode": request.get("mode", "normal"),
            "acting_entity_id": acting,
            "resumed": resumed,
            "reaction_choice": reaction_choice,
            "is_ooc": bool(is_ooc),
        }
        if companion_autonomous:
            action_payload["name"] = (
                state.companion.name
                if state.companion is not None
                else "队友"
            )
            action_payload["autonomous"] = True
        events.append(
            _event(
                action_event_type,
                action_payload,
                actor_id=acting,
                location_id=old_room,
                witness_ids=old_witnesses,
            )
        )
        events.append(
            _event(
                "referee_ruling",
                {
                    "ruling_tier": plan.ruling_tier,
                    "ruling_reason": plan.ruling_reason,
                    "reject_message": plan.reject_message,
                    "acting_entity_id": plan.acting_entity_id,
                    "companion_should_speak": plan.companion_should_speak,
                    "is_ooc": bool(is_ooc),
                },
                actor_id=acting,
                location_id=location,
                witness_ids=witnesses,
            )
        )
        public_rolls, hidden_rolls = self._collect_rolls(results)
        for roll in hidden_rolls:
            events.append(
                _event(
                    "dice_roll",
                    roll,
                    visibility="gm_only",
                    actor_id=str(roll.get("actor_id") or acting),
                    location_id=location,
                    witness_ids=witnesses,
                )
            )
        for roll in public_rolls:
            events.append(
                _event(
                    "dice_roll",
                    roll,
                    actor_id=str(roll.get("actor_id") or acting),
                    location_id=location,
                    witness_ids=witnesses,
                )
            )
        if verifier_diagnostic:
            events.append(
                _event(
                    "verifier_reject",
                    verifier_diagnostic,
                    visibility="gm_only",
                    actor_id=acting,
                    location_id=location,
                    witness_ids=witnesses,
                )
            )
        state_delta: dict[str, Any] = {}
        if companion_followed:
            state_delta["companion_moved_to"] = state.current_room_id
        if combat_delta:
            _merge_delta(state_delta, combat_delta)
        for result in results:
            roll = getattr(result, "roll", None)
            roll_data = (
                roll.model_dump(mode="json")
                if roll is not None and hasattr(roll, "model_dump")
                else as_dict(roll)
                if roll is not None
                else {}
            )
            hidden = bool(roll_data.get("is_hidden", False))
            payload: dict[str, Any] = {
                "op": getattr(result, "op", ""),
                "description": getattr(result, "description", ""),
                "state_delta": getattr(result, "state_delta", {}) or {},
                "success": bool(getattr(result, "success", False)),
            }
            if roll is not None and not hidden:
                payload["roll"] = roll_data
            events.append(
                _event(
                    "op_applied",
                    payload,
                    visibility="public"
                    if (getattr(result, "public", True) and not hidden)
                    else "gm_only",
                    actor_id=str(roll_data.get("actor_id") or acting),
                    location_id=location,
                    witness_ids=witnesses,
                )
            )
            if not hidden and getattr(result, "public", True):
                _merge_delta(state_delta, getattr(result, "state_delta", {}) or {})
        if new_clue_ids:
            state_delta["clue_unlocked"] = new_clue_ids
            for clue_id in new_clue_ids:
                spec = clue_by_id(module_d, clue_id)
                events.append(
                    _event(
                        "clue_unlocked",
                        {
                            "clue_id": clue_id,
                            "title": spec.get("title", ""),
                            "summary": spec.get("summary", ""),
                            "tier": spec.get("tier", "surface"),
                            "method": "storylet"
                            if storylet and storylet.get("reveal_clue_id") == clue_id
                            else "action",
                        },
                        actor_id=acting,
                        location_id=location,
                        witness_ids=witnesses,
                    )
                )
        fail_forward = director_result.get("fail_forward")
        if fail_forward:
            events.append(
                _event(
                    "director_trigger",
                    {"kind": "fail_forward", **as_dict(fail_forward)},
                    actor_id="director",
                    location_id=location,
                    witness_ids=witnesses,
                )
            )
        if storylet:
            events.append(
                _event(
                    "director_trigger",
                    {"kind": "storylet", **as_dict(storylet)},
                    actor_id="director",
                    location_id=location,
                    witness_ids=witnesses,
                )
            )
        if director_result.get("clock_ticks"):
            state_delta["clock_ticks"] = director_result.get("clock_ticks")
            for clock in director_result.get("clocks") or []:
                if not clock.get("last_tick_reason"):
                    continue
                visibility = _clock_visibility(clock)
                if visibility == "public":
                    events.append(
                        _event(
                            "clock_tick",
                            {
                                "clock_id": clock.get("clock_id"),
                                "title": clock.get("title", ""),
                                "ticks": clock.get("ticks"),
                                "max_ticks": clock.get("max_ticks"),
                                "delta": director_result.get("clock_ticks"),
                            },
                            actor_id="director",
                            location_id=location,
                            witness_ids=witnesses,
                        )
                    )
                else:
                    omen = _clock_omen_text(clock)
                    if omen:
                        events.append(
                            _event(
                                "director_trigger",
                                {"kind": "clock_omen", "text": omen},
                                actor_id="director",
                                location_id=location,
                                witness_ids=witnesses,
                            )
                        )

        companion_response: CompanionResponse | None = None
        companion = state.companion
        companion_present = bool(
            companion
            and companion.status == "alive"
            and companion.room_id == state.current_room_id
        )
        addressed = bool(companion and companion.name and companion.name in player_input)
        clue_unlocked = bool(new_clue_ids)
        combat_happened = (
            bool(getattr(state, "in_combat", False))
            or any(
                str(as_dict(getattr(result, "roll", None)).get("kind") or "")
                in ("attack", "spell_attack")
                for result in results
            )
            or any(
                str(getattr(op, "op", "")) == "cast_srd_spell"
                for op in accepted_ops or []
            )
        )
        # Legacy in-line companion commentary is disabled in the new round-based
        # companion mode (companion_enabled=True): the companion now gets its own
        # dedicated turn and squad-chat box instead of interjecting here.
        legacy_companion_speak = bool(
            not bool(getattr(state, "companion_enabled", True))
            and not request.get("companion_autonomous")
            and acting != "companion"
        )
        triggered = bool(
            legacy_companion_speak
            and companion_present
            and not is_ooc
            and plan.ruling_tier != "reject_overreach"
            and (
                plan.companion_should_speak
                or acting == "companion"
                or request.get("delegated")
                or addressed
                or bool(plan.companion_trigger_reason)
                or bool(
                    storylet
                    and companion
                    and companion.name
                    and companion.name in str(storylet.get("text") or "")
                )
                or clue_unlocked
                or combat_happened
                or bool(public_rolls)
            )
        )
        historical_events: list[dict[str, Any]] = []
        if turn_seq > 1:
            try:
                historical_events = await self.repo.get_events(
                    session.id, max_turn=max(0, turn_seq - 1), limit=500
                )
            except Exception:
                historical_events = []
        all_events_for_epistemic = list(historical_events) + list(events)
        if triggered and companion is not None:
            knows: Any = set()
            try:
                from app.verifier.datalog import derive_knows

                knows = derive_knows(state, module_d, all_events_for_epistemic)
            except Exception:
                knows = set()
            try:
                companion_response = await CompanionAI(llm).respond(
                    state.model_dump(mode="json"),
                    module_d,
                    all_events_for_epistemic,
                    knows,
                    player_input,
                    delegated=bool(
                        acting == "companion" or request.get("delegated") or addressed
                    ),
                    gm_style=_normalize_gm_style(
                        getattr(state, "gm_style", DEFAULT_GM_STYLE)
                    ),
                    dice_summary=self._companion_public_dice_summary(public_rolls),
                )
            except Exception:
                logger.warning("Companion response failed; continuing", exc_info=True)
                companion_response = None
            if companion_response and (
                companion_response.public_speech or companion_response.private_monologue
            ):
                if companion_response.trust_delta:
                    companion.trust = clamp_int(
                        companion.trust + companion_response.trust_delta,
                        0,
                        100,
                        companion.trust,
                    )
                if (
                    companion_response.ho_trigger
                    and _num(companion.trust, 0) >= 60
                    and not (state.flags or {}).get("companion_ho_revealed")
                ):
                    state.flags = dict(state.flags or {})
                    state.flags["companion_ho_revealed"] = True
                    handed_item = self._transfer_companion_ho_item(state, module_d)
                    if handed_item is not None:
                        item_name = handed_item.get("name") or handed_item.get("item_id")
                        state_delta["ho_item_transferred"] = handed_item.get("item_id")
                        events.append(
                            _event(
                                "op_applied",
                                {
                                    "op": "transfer_item",
                                    "description": f"{companion.name}将私藏的「{item_name}」郑重交给了你。",
                                    "state_delta": {
                                        "ho_item_transferred": handed_item.get("item_id"),
                                        "companion_ho_revealed": True,
                                    },
                                    "success": True,
                                },
                                actor_id=companion.actor_id or "companion",
                                location_id=location,
                                witness_ids=witnesses,
                            )
                        )
                if companion_response.public_speech:
                    companion_response.public_speech = self._guard_companion_public_speech(
                        companion_response.public_speech,
                        state=state,
                        module_d=module_d,
                        gm_style=_normalize_gm_style(
                            getattr(state, "gm_style", DEFAULT_GM_STYLE)
                        ),
                        ho_revealed=bool(
                            (state.flags or {}).get("companion_ho_revealed")
                            or (
                                companion_response.ho_trigger
                                and _num(companion.trust, 0) >= 60
                            )
                        ),
                    )
                if companion_response.public_speech:
                    events.append(
                        _event(
                            "companion_speak",
                            {
                                "public_speech": companion_response.public_speech,
                                "speech": companion_response.public_speech,
                                "name": companion_response.name or companion.name,
                                "companion_id": companion_response.companion_id,
                            },
                            actor_id=companion.actor_id or "companion",
                            location_id=location,
                            witness_ids=witnesses,
                        )
                    )
                if companion_response.private_monologue:
                    events.append(
                        _event(
                            "companion_speak",
                            {
                                "private_monologue": companion_response.private_monologue,
                                "companion_id": companion_response.companion_id,
                                "turn_seq": turn_seq,
                            },
                            visibility="entity_only",
                            actor_id=companion.actor_id or "companion",
                            location_id=location,
                            witness_ids=[str(companion.companion_id or "companion")],
                        )
                    )
        return events, state_delta, companion_response, historical_events

    async def _finalize_turn(
        self,
        *,
        session: Any,
        module_row: Any,
        module_d: dict[str, Any],
        state: SessionState,
        plan: RefereePlan,
        results: list[Any],
        player_input: str,
        acting: str,
        turn_seq: int,
        seed: int | None,
        old_room: str | None,
        request: dict[str, Any],
        verifier_errors: list[dict[str, Any]] | None = None,
        resumed: bool = False,
        reaction_choice: str | None = None,
        escalated: bool = False,
        pre_clue_ids: set[str] | None = None,
        cold_history_hits: list[dict[str, Any]] | None = None,
        llm: Any = None,
        turn_context: dict[str, Any] | None = None,
        pre_player_san: Any = None,
    ) -> AsyncIterator[dict[str, Any]]:
        step_verifier_errors = list(verifier_errors or [])
        state.session_id = session.id
        state.turn_number = turn_seq
        state.pending_reaction = None
        original_room = old_room or self._scene_room_id(state, acting)
        is_ooc = bool(getattr(plan, "is_ooc", False) or is_ooc_query(player_input))
        if not is_ooc and (state.flags or {}).get("_is_ooc_turn"):
            flags = dict(state.flags or {})
            flags.pop("_is_ooc_turn", None)
            state.flags = flags
        if not turn_context:
            turn_context = await self._assemble_turn_context(
                session,
                module_d,
                state,
                player_input=player_input,
                acting=acting,
                turn_seq=turn_seq,
                llm=llm,
            )
        else:
            turn_context = _deep_copy(turn_context)
            turn_context["player_input"] = player_input
            turn_context["acting_entity_id"] = acting
            turn_context["turn_number"] = turn_seq
            turn_context["is_ooc"] = is_ooc
            self._refresh_turn_context_from_state(turn_context, state, module_d)
        if results:
            self._record_turn_rolls(state, results)
        else:
            flags = dict(state.flags or {})
            flags.setdefault("_turn_rolls", [])
            state.flags = flags
        roll_dicts = list(
            (state.flags or {}).get("_turn_rolls") or self._roll_dicts(results)
        )
        narrator = Narrator(llm, module_d)
        predicted_handoff_target = self._predict_gm_handoff_target(
            state,
            acting=acting,
            player_input=player_input,
            is_ooc=is_ooc,
            results=results,
            old_room=original_room,
            pre_san=pre_player_san,
            request=request,
        )
        yield _ev("stage", self._stage(3, "commit", "状态落盘", "running"))
        txn = await self._run_gm_story_transaction(
            state=state,
            module_d=module_d,
            plan=plan,
            turn_context=turn_context,
            roll_dicts=roll_dicts,
            player_input=player_input,
            acting=acting,
            turn_seq=turn_seq,
            seed=seed,
            llm=llm,
            narrator=narrator,
            handoff_target=predicted_handoff_target,
        )
        state = txn["state"]
        accepted_ops = list(txn.get("ops") or [])
        accepted_results = list(txn.get("results") or [])
        rollback_errors = list(txn.get("rollback_errors") or [])
        rollback_retries = int(txn.get("rollback_retries") or 0)
        accepted = bool(txn.get("accepted"))
        memory_note = txn.get("memory_note")
        gm_handoff_line = txn.get("handoff_line")
        handoff_target = txn.get("handoff_target")
        if not isinstance(handoff_target, dict):
            handoff_target = {}
        base_memory_notes = list(txn.get("base_memory_notes") or [])
        narration_source = str(txn.get("narration") or "")
        if not narration_source.strip():
            narration_source = self._fallback_narration(
                state,
                module_d,
                plan,
                {"descriptions": [], "dice_rolls": [], "failed_check": False},
            )
        state.session_id = session.id
        state.turn_number = turn_seq
        state.pending_reaction = None
        combined_results = list(results) + list(accepted_results)

        companion_followed = (
            False
            if acting == "companion" or request.get("companion_autonomous")
            else self._auto_follow_companion(state, original_room, player_input)
        )
        combat_plan = plan.model_copy(update={"proposed_ops": accepted_ops})
        combat_delta = self._sync_combat_and_counterattack(
            state, module_d, combat_plan, combined_results, original_room, turn_seq, seed
        )
        flags = dict(state.flags or {})
        last_clue_turn = _num(flags.get("_last_clue_turn"), 0)
        stalls = _num(flags.get("_stall_count"), 0)

        failed_rolls = []
        for result in combined_results:
            roll = getattr(result, "roll", None)
            if (
                roll is not None
                and not getattr(roll, "success", False)
                and not getattr(roll, "is_hidden", False)
            ):
                failed_rolls.append(roll)
        failed_check = bool(failed_rolls)
        fumble = any(bool(getattr(roll, "fumble", False)) for roll in failed_rolls)
        main_skill = getattr(failed_rolls[0], "skill", None) if failed_rolls else None
        descriptions = [
            str(getattr(result, "description", "") or "")
            for result in combined_results
            if not bool(getattr(getattr(result, "roll", None), "is_hidden", False))
        ]
        descriptions = [text for text in descriptions if text]
        if plan.ruling_tier == "reject_overreach" and plan.reject_message:
            descriptions.append(plan.reject_message)
        outcome = TurnOutcome(
            turn_number=turn_seq,
            acting_entity_id=acting,
            player_input=player_input,
            ruling_tier=plan.ruling_tier,
            ruling_reason=plan.ruling_reason,
            reject_message=plan.reject_message,
            proposed_ops=[op.model_dump(mode="json") for op in plan.proposed_ops],
            ops=[op.model_dump(mode="json") for op in accepted_ops],
            gm_ops=[op.model_dump(mode="json") for op in accepted_ops],
            op_results=[
                result.model_dump(mode="json")
                if hasattr(result, "model_dump")
                else as_dict(result)
                for result in combined_results
            ],
            dice_rolls=self._collect_rolls(combined_results)[0],
            descriptions=descriptions,
            success=not failed_check,
            failed_check=failed_check,
            critical_failure=fumble,
            fumble=fumble,
            escalated=escalated,
            pushed=bool(flags.get("_pushed_this_turn")),
            skill=main_skill,
            in_game_minutes_elapsed=plan.in_game_minutes_elapsed,
            gm_guidance=plan.gm_guidance,
            is_ooc=is_ooc,
            rollback_retries=rollback_retries,
        )
        director_result = await self.director.evaluate(
            state.model_dump(mode="json"),
            module_d,
            outcome,
            last_clue_turn=last_clue_turn,
            stalls=stalls,
        )
        for clock in director_result.get("clocks") or []:
            clock_id = str(clock.get("clock_id") or "")
            if not clock_id:
                continue
            try:
                state.clocks[clock_id] = ClockState.model_validate(clock)
            except Exception:
                continue
        if not is_ooc and director_result.get("minute_marker") is not None:
            flags["_clock_minute_marker"] = director_result["minute_marker"]
        storylet = None if is_ooc else (director_result.get("storylet") or None)
        reveal_ref = None
        if storylet:
            sid = str(storylet.get("storylet_id") or storylet.get("id") or "").strip()
            if sid:
                fired_list = list(flags.get("_fired_storylets") or [])
                if sid not in fired_list:
                    fired_list.append(sid)
                flags["_fired_storylets"] = fired_list
            reveal_ref = (
                storylet.get("reveal_clue_id")
                or storylet.get("clue_id")
                or storylet.get("reveals_clue_id")
            )
        if reveal_ref and not is_ooc:
            reveal_id = str(reveal_ref)
            if reveal_id not in self._clue_ids(state):
                state.discovered_clues = list(state.discovered_clues or []) + [reveal_id]
        ending = None if is_ooc else director_result.get("ending")
        if ending and state.status != "ended":
            state.status = "ended"
            state.ending_id = ending.get("ending_id")
        new_clue_ids = sorted(self._clue_ids(state) - set(pre_clue_ids or set()))
        if is_ooc:
            flags["_stall_count"] = stalls
        elif new_clue_ids:
            flags["_last_clue_turn"] = turn_seq
            flags["_stall_count"] = 0
        else:
            flags["_stall_count"] = stalls + 1
        state.flags = flags

        verifier_diagnostic = None
        if not accepted:
            verifier_diagnostic = {
                "code": "rollback_fallback",
                "message": "提案未通过确定性校验或执行，已完整回滚并采用安全零操作结果。",
                "errors": [
                    {
                        key: error.get(key)
                        for key in ("code", "message", "op_index")
                        if error.get(key) is not None
                    }
                    for error in rollback_errors[:6]
                    if isinstance(error, dict)
                ],
                "rollback_retries": rollback_retries,
            }
        events, state_delta, companion_response, historical_events = (
            await self._build_turn_events_and_companion(
                session=session,
                state=state,
                module_d=module_d,
                plan=plan,
                accepted_ops=accepted_ops,
                results=combined_results,
                player_input=player_input,
                acting=acting,
                turn_seq=turn_seq,
                old_room=original_room,
                request=request,
                resumed=resumed,
                reaction_choice=reaction_choice,
                director_result=director_result,
                storylet=storylet,
                new_clue_ids=new_clue_ids,
                companion_followed=companion_followed,
                combat_delta=combat_delta,
                llm=llm,
                is_ooc=is_ooc,
                verifier_diagnostic=verifier_diagnostic,
            )
        )
        report: dict[str, Any] | None = None
        if state.status == "ended":
            growth = self._growth(state, module_d, session)
            report = await self._build_end_report(
                session,
                state,
                module_d,
                ending or self._ending_for_end(state, module_d),
                growth=growth,
                extra_events=events,
            )
        turn_summary_base = self._turn_summary(
            turn_seq, player_input, plan, descriptions, new_clue_ids, director_result
        )
        ref_pointers = self._ref_pointers(turn_seq)
        final_memories = await self._collect_final_memories(
            state,
            base_memory_notes,
            accepted_ops,
            accepted_results,
            memory_note,
            turn_seq,
            module_d,
            llm=llm,
        )

        audit_state_dict = state.model_dump(mode="json")
        yield _ev("stage", self._stage(4, "narration", "剧情演绎", "running"))
        prepared = self._prepare_verified_narration(
            narration_source, narrator, audit_state_dict
        )
        if not prepared.get("final"):
            fallback_text = self._fallback_narration(
                state,
                module_d,
                plan,
                {
                    "descriptions": descriptions,
                    "dice_rolls": self._collect_rolls(combined_results)[0],
                    "failed_check": failed_check,
                },
            )
            prepared = self._prepare_verified_narration(
                fallback_text, narrator, audit_state_dict
            )
        final_narration = str(prepared.get("final") or "")
        for chunk in prepared.get("chunks") or []:
            yield _ev("token", {"text": chunk, "token": chunk})
        if prepared.get("leaks"):
            yield _ev(
                "verifier_notice",
                {
                    "code": "epistemic_leak_redacted",
                    "message": "叙述触及未解锁秘密，已进行确定性脱敏。",
                    "leak_count": len(prepared.get("leaks") or []),
                },
            )
        turn_usage = self._collect_turn_usage(llm)
        scene_location = self._scene_room_id(state, acting)
        narration_event = _event(
            "narration",
            {
                "narration": final_narration,
                "text": final_narration,
                "audit": prepared.get("status", "clean"),
                "usage": turn_usage,
                "is_ooc": bool(is_ooc),
            },
            actor_id="narrator",
            location_id=scene_location,
            witness_ids=_witness_ids(state, scene_location),
            event_index=_NARRATION_EVENT_INDEX,
            turn_seq=turn_seq,
        )
        events.append(narration_event)
        expected_next_actor = handoff_target.get("next_actor")
        expected_next_name = handoff_target.get("next_name")
        explicit_switch = self._extract_spotlight_switch(
            accepted_ops, accepted_results
        )
        turn_handoff: dict[str, Any] | None = None
        if acting == "player":
            if explicit_switch and explicit_switch["to"] == "companion":
                # GM explicitly called switch_spotlight: respect the tool result.
                state.active_turn_actor = "companion"
                state.spotlight_actor = "companion"
                state.turn_phase = (
                    "combat_turn"
                    if bool(getattr(state, "in_combat", False))
                    else "companion_turn"
                )
                state.player_spotlight_actions = 0
                state.companion_spotlight_actions = 0
                state.companion_consult_count = 0
                turn_handoff = self._apply_turn_handoff(
                    state,
                    acting=acting,
                    handoff_line=gm_handoff_line,
                    module_d=module_d,
                    turn_seq=turn_seq,
                    expected_next_actor=expected_next_actor,
                    expected_next_name=expected_next_name,
                    spotlight_mode=explicit_switch["mode"],
                    spotlight_reason=explicit_switch["reason"],
                )
            elif explicit_switch and explicit_switch["to"] == "player":
                state.spotlight_actor = "player"
                state.active_turn_actor = "player"
                state.turn_phase = "awaiting_player"
                state.companion_consult_count = 0
                turn_handoff = None
            else:
                should_handoff, handoff_mode = self._player_handoff_decision(
                    state,
                    acting=acting,
                    player_input=player_input,
                    is_ooc=is_ooc,
                    results=combined_results,
                    old_room=original_room,
                    pre_san=pre_player_san,
                )
                if should_handoff:
                    turn_handoff = self._apply_turn_handoff(
                        state,
                        acting=acting,
                        handoff_line=gm_handoff_line,
                        module_d=module_d,
                        turn_seq=turn_seq,
                        expected_next_actor=expected_next_actor,
                        expected_next_name=expected_next_name,
                        spotlight_mode=handoff_mode,
                    )
                else:
                    state.spotlight_actor = "player"
                    state.active_turn_actor = "player"
                    state.turn_phase = "awaiting_player"
                    state.companion_consult_count = 0
        elif acting == "companion" and request.get("companion_autonomous"):
            if explicit_switch and explicit_switch["to"] == "player":
                # GM explicitly called switch_spotlight(to="player"): end the
                # companion spotlight immediately and hand back to the player.
                state.spotlight_actor = "player"
                state.active_turn_actor = "player"
                state.turn_phase = "awaiting_player"
                state.companion_spotlight_actions = 0
                state.companion_consult_count = 0
                flags = dict(state.flags or {})
                flags["spotlight_mode"] = ""
                flags["spotlight_reason"] = ""
                state.flags = flags
                turn_handoff = self._apply_turn_handoff(
                    state,
                    acting=acting,
                    handoff_line=gm_handoff_line,
                    module_d=module_d,
                    turn_seq=turn_seq,
                    expected_next_actor=expected_next_actor,
                    expected_next_name=expected_next_name,
                )
            else:
                state.companion_spotlight_actions = (
                    max(0, int(state.companion_spotlight_actions or 0)) + 1
                )
                continue_after = bool(request.get("companion_continue_after"))
                crisis = self._companion_action_has_crisis(state, combined_results)
                can_continue = bool(
                    not bool(getattr(state, "in_combat", False))
                    and str(state.status or "active") != "ended"
                    and state.companion_spotlight_actions < _MAX_SPOTLIGHT_STEPS
                    and continue_after
                    and not crisis
                )
                if can_continue:
                    state.spotlight_actor = "companion"
                    state.active_turn_actor = "companion"
                    state.turn_phase = "companion_turn"
                    state.companion_consult_count = 0
                    turn_handoff = None
                else:
                    turn_handoff = self._apply_turn_handoff(
                        state,
                        acting=acting,
                        handoff_line=gm_handoff_line,
                        module_d=module_d,
                        turn_seq=turn_seq,
                        expected_next_actor=expected_next_actor,
                        expected_next_name=expected_next_name,
                    )
        else:
            turn_handoff = self._apply_turn_handoff(
                state,
                acting=acting,
                handoff_line=gm_handoff_line,
                module_d=module_d,
                turn_seq=turn_seq,
                expected_next_actor=expected_next_actor,
                expected_next_name=expected_next_name,
            )
        if turn_handoff:
            events.append(
                _event(
                    "turn_handoff",
                    turn_handoff,
                    actor_id="narrator",
                    location_id=scene_location,
                    witness_ids=_witness_ids(state, scene_location),
                    event_index=_HANDOFF_EVENT_INDEX,
                    turn_seq=turn_seq,
                )
            )
        turn_summary = (turn_summary_base + f" | {final_narration[:80]}").strip()
        all_events_for_facts = list(historical_events) + list(events)
        try:
            facts_to_commit = self._derive_active_facts(
                state, module_d, all_events_for_facts
            )
        except Exception:
            facts_to_commit = []
        try:
            await self._commit_turn_atomic(
                session.id,
                turn_seq,
                events=events,
                state=state.model_dump(mode="json"),
                facts=facts_to_commit,
                turn_summary=turn_summary,
                ref_pointers=ref_pointers,
                session_status=state.status
                if state.status in {"active", "ended"}
                else "active",
                pending_reaction=None,
                ending_id=state.ending_id,
                end_report=report,
                npcs=state.npcs,
                memories=final_memories,
            )
        except Exception as exc:
            raise PipelineError(
                f"atomic turn commit failed: {exc}", code="commit_failed", status_code=500
            ) from exc
        yield _ev("stage", self._stage(3, "commit", "状态落盘", "completed"))
        verifier_payload = {
            "repaired": bool(step_verifier_errors),
            "repairs": step_verifier_errors,
            "errors": rollback_errors
            if (not accepted or rollback_retries)
            else step_verifier_errors,
            "rollback_errors": rollback_errors,
            "rollback_retries": rollback_retries,
        }
        async for frame in self._finish_stream(
            session=session,
            module_d=module_d,
            state=state,
            plan=plan,
            results=combined_results,
            player_input=player_input,
            acting=acting,
            turn_seq=turn_seq,
            request=request,
            companion_response=companion_response,
            new_clue_ids=new_clue_ids,
            state_delta=state_delta,
            verifier_payload=verifier_payload,
            resumed=resumed,
            reaction_choice=reaction_choice,
            turn_summary=turn_summary,
            ref_pointers=ref_pointers,
            director_result=director_result,
            cold_history_hits=cold_history_hits,
            llm=llm,
            final_narration=final_narration,
            turn_usage=turn_usage,
            is_ooc=is_ooc,
            rollback_retries=rollback_retries,
            gm_ops=[op.model_dump(mode="json") for op in accepted_ops],
            turn_handoff=turn_handoff,
        ):
            yield frame
    async def _finish_stream(
        self,
        *,
        session: Any,
        module_d: dict[str, Any],
        state: SessionState,
        plan: RefereePlan,
        results: list[Any],
        player_input: str,
        acting: str,
        turn_seq: int,
        request: dict[str, Any],
        companion_response: CompanionResponse | None,
        new_clue_ids: list[str],
        state_delta: dict[str, Any],
        verifier_payload: dict[str, Any] | None = None,
        resumed: bool = False,
        reaction_choice: str | None = None,
        turn_summary: str = "",
        ref_pointers: list[str] | None = None,
        director_result: dict[str, Any] | None = None,
        cold_history_hits: list[dict[str, Any]] | None = None,
        llm: Any = None,
        final_narration: str = "",
        turn_usage: dict[str, Any] | None = None,
        is_ooc: bool = False,
        rollback_retries: int = 0,
        gm_ops: list[dict[str, Any]] | None = None,
        turn_handoff: dict[str, Any] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        director_result = director_result or {}
        public_rolls, _hidden_rolls = self._collect_rolls(results)
        try:
            events_for_cards = await self.repo.get_events(session.id, limit=800)
        except Exception:
            events_for_cards = []
        cards = self.director.action_cards(
            state.model_dump(mode="json"), module_d, events=events_for_cards
        )
        companion_payload = None
        if companion_response and companion_response.public_speech:
            companion_payload = {
                "name": companion_response.name
                or (state.companion.name if state.companion else ""),
                "public_speech": companion_response.public_speech,
                "speech": companion_response.public_speech,
                "companion_id": companion_response.companion_id,
                "trust_delta": companion_response.trust_delta,
                "turn_seq": turn_seq,
            }
            yield _ev("companion", companion_payload)
        if self.cache is not None:
            try:
                await self.cache.delete_view(session.id)
            except Exception:
                pass
        view = await self.build_session_view(session.id, use_cache=False)
        if self.cache is not None:
            try:
                await self.cache.set_view(session.id, view)
            except Exception:
                pass
        usage_payload = (
            dict(turn_usage)
            if isinstance(turn_usage, dict)
            else self._collect_turn_usage(llm)
        )
        verifier = dict(verifier_payload or {})
        verifier.setdefault("repaired", False)
        verifier.setdefault("repairs", [])
        verifier.setdefault("errors", [])
        verifier.setdefault("rollback_errors", [])
        verifier["rollback_retries"] = int(rollback_retries or 0)
        result = {
            "session_id": session.id,
            "turn_seq": turn_seq,
            "status": state.status,
            "ruling_tier": plan.ruling_tier,
            "narration": final_narration,
            "dice_rolls": public_rolls,
            "companion": companion_payload,
            "action_cards": cards,
            "pending_reaction": None,
            "session": view,
            "state_delta": state_delta,
            "resumed": resumed,
            "reaction_choice": reaction_choice,
            "verifier": verifier,
            "rollback_retries": int(rollback_retries or 0),
            "is_ooc": bool(is_ooc),
            "gm_ops": list(gm_ops or []),
            "usage": usage_payload,
            "turn_handoff": turn_handoff,
        }
        if request.get("companion_autonomous"):
            companion_name = (
                str(state.companion.name)
                if state.companion is not None and state.companion.name
                else "队友"
            )
            result["decision"] = "act"
            result["companion_action"] = {
                "text": player_input,
                "player_input": player_input,
                "actor_id": "companion",
                "acting_entity_id": "companion",
                "name": companion_name,
                "autonomous": True,
            }
            result["has_more_spotlight"] = bool(
                str(state.active_turn_actor or "player") == "companion"
                and str(state.spotlight_actor or "player") == "companion"
                and not bool(getattr(state, "in_combat", False))
            )
            result["companion_spotlight_actions"] = max(
                0, int(state.companion_spotlight_actions or 0)
            )
            result["max_spotlight_steps"] = _MAX_SPOTLIGHT_STEPS
            result["in_combat"] = bool(getattr(state, "in_combat", False))
        await self._save_idempotent(
            session.id, request.get("client_request_id", ""), result
        )
        yield _ev("stage", self._stage(4, "narration", "剧情演绎", "completed"))
        patch: dict[str, Any] = {
            "session_id": session.id,
            "turn_seq": turn_seq,
            "state_revision": view.get("state_revision"),
            "session": view,
            "state_delta": state_delta,
        }
        public_fail_forward = self._public_director_event(
            director_result.get("fail_forward"), "fail_forward"
        )
        if public_fail_forward and not is_ooc:
            patch["fail_forward"] = public_fail_forward
        public_storylet = self._public_director_event(
            director_result.get("storylet"), "storylet"
        )
        if public_storylet and not is_ooc:
            patch["director"] = public_storylet
        ticked = [
            clock
            for clock in (director_result.get("clocks") or [])
            if isinstance(clock, dict) and _num(clock.get("ticks"), 0) > 0
        ]
        if ticked and int(director_result.get("clock_ticks") or 0) > 0 and not is_ooc:
            public_ticked = [c for c in ticked if _clock_visibility(c) == "public"]
            if public_ticked:
                clock = public_ticked[0]
                clock_title = str(clock.get("title") or "危机时钟")
                patch["clock_tick"] = {
                    "clock_id": clock.get("clock_id"),
                    "title": clock_title,
                    "text": f"{clock_title}推进至 {clock.get('ticks')} / {clock.get('max_ticks')}。",
                    "ticks": clock.get("ticks"),
                    "max_ticks": clock.get("max_ticks"),
                }
            else:
                for clock in ticked:
                    omen = _clock_omen_text(clock)
                    if not omen:
                        continue
                    patch.setdefault("director", {
                        "kind": "clock_omen",
                        "text": omen,
                    })
                    break
        yield _ev("state_patch", patch)
        if turn_handoff:
            yield _ev("turn_handoff", turn_handoff)
        yield _ev("actions", {"action_cards": cards})
        yield _ev("done", result)
    def _recent_public_turns(self, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        grouped: dict[int, str] = {}
        for event in events:
            turn = _num(event.get("turn_seq"), 0)
            payload = as_dict(event.get("payload_json") or event.get("payload"))
            text = ""
            if event.get("event_type") == "narration":
                text = str(payload.get("narration") or payload.get("text") or "")
            elif event.get("event_type") in {"player_action", "companion_action"}:
                text = str(payload.get("text") or payload.get("player_input") or "")
            if text and (turn not in grouped or len(text) > len(grouped[turn])):
                grouped[turn] = text
        turns = sorted(grouped.keys())[-6:]
        return [{"turn_seq": turn, "text": grouped[turn][:600]} for turn in turns]

    def _narrator_public_state(
        self,
        state: SessionState,
        module_d: dict[str, Any],
        *,
        visible_npc_ids: set[str] | None = None,
    ) -> dict[str, Any]:
        room = resolve_room_spec(module_d, state, state.current_room_id)
        live = (state.room_objects or {}).get(state.current_room_id) or {}
        live_map: dict[str, dict[str, Any]] = {}
        if isinstance(live, dict):
            for key, value in live.items():
                data = as_dict(value)
                live_map[str(data.get("object_id") or key)] = data
        elif isinstance(live, list):
            for value in live:
                data = as_dict(value)
                live_map[str(data.get("object_id") or "")] = data
        objects = []
        for spec in room.get("objects") or []:
            spec = as_dict(spec)
            object_id = str(spec.get("object_id") or "")
            dynamic = live_map.get(object_id) or {}
            if dynamic.get("discovered") is False:
                continue
            grants_item, grants_gold, picked_up = _public_object_grants(
                spec, dynamic
            )
            entry = {
                "object_id": object_id,
                "name": spec.get("name") or object_id,
                "description": spec.get("description", ""),
                "locked": bool(dynamic.get("locked", spec.get("locked", False))),
                "interacted": bool(dynamic.get("interacted", False)),
                "picked_up": picked_up,
                "unclaimed": not picked_up,
            }
            if grants_gold > 0:
                entry["grants_gold"] = grants_gold
                if not picked_up:
                    entry["unclaimed_gold"] = grants_gold
            if grants_item is not None:
                item_meta = {
                    "item_id": grants_item.get("item_id") or "",
                    "name": grants_item.get("name") or grants_item.get("item_id") or "",
                }
                entry["grants_item"] = item_meta
                if not picked_up:
                    entry["unclaimed_item"] = item_meta
            objects.append(entry)
        discovered = []
        for clue in module_clues(module_d):
            if clue.get("clue_id") in self._clue_ids(state):
                discovered.append(
                    {
                        "title": clue.get("title", ""),
                        "summary": clue.get("summary", ""),
                        "tier": clue.get("tier", "surface"),
                    }
                )
        npcs = [
            {
                "name": npc.name,
                "role": npc.role,
                "status": npc.status,
                "attitude": npc.attitude,
                "is_dynamic": bool(getattr(npc, "is_dynamic", False)),
                "room_id": npc.room_id,
            }
            for npc in state.npcs.values()
            if npc.room_id == state.current_room_id
            and str(npc.status or "alive") in {"alive", "active", ""}
            and (
                visible_npc_ids is None
                or npc.npc_id in visible_npc_ids
                or str(npc.actor_id or "") in visible_npc_ids
            )
        ]
        companion = state.companion
        unlocked_pairs = self._unlocked_door_pairs(state)
        raw_exits = room.get("exits") or []
        exit_iter: list[dict[str, Any]] = []
        if isinstance(raw_exits, dict):
            for dest, raw in raw_exits.items():
                exit_iter.append(
                    {**as_dict(raw), "to_room_id": as_dict(raw).get("to_room_id") or dest}
                )
        elif isinstance(raw_exits, list):
            exit_iter = [as_dict(spec) for spec in raw_exits]
        exits = []
        for spec in exit_iter:
            to_room = str(spec.get("to_room_id") or "")
            is_open = frozenset({str(state.current_room_id or ""), to_room}) in unlocked_pairs
            exits.append(
                {
                    "to_room_id": to_room,
                    "name": spec.get("name") or to_room,
                    "locked": bool(spec.get("locked", False)) and not is_open,
                }
            )
        room_name = room.get("name") or state.current_room_id or ""
        room_description = room.get("description", "")
        player_inventory = [
            item.model_dump(mode="json") if hasattr(item, "model_dump") else as_dict(item)
            for item in (state.player.inventory or [])
        ]
        return {
            "turn_number": int(state.turn_number or 0),
            "current_room_id": state.current_room_id,
            "current_room_name": room_name,
            "current_room_description": room_description,
            "room_name": room_name,
            "room_description": room_description,
            "in_game_minutes": int(state.in_game_minutes or 1380),
            "player": {
                "name": state.player.name,
                "status": state.player.status,
                "hp": state.player.hp,
                "max_hp": state.player.max_hp,
                "san": state.player.san,
                "max_san": state.player.max_san,
                "luck": state.player.luck,
                "gold": state.player.gold,
                "carried_gold": state.player.gold,
                "inventory": player_inventory,
            },
            "companion": (
                {
                    "name": companion.name,
                    "role": companion.role,
                    "status": companion.status,
                    "hp": companion.hp,
                    "max_hp": companion.max_hp,
                    "room_id": companion.room_id,
                    "trust": companion.trust,
                    "present": bool(companion.room_id == state.current_room_id),
                }
                if companion
                else None
            ),
            "discovered_clues": discovered,
            "clocks": [
                {
                    "title": clock.title if _clock_visibility(clock) == "public" else "",
                    "ticks": clock.ticks if _clock_visibility(clock) == "public" else None,
                    "max_ticks": clock.max_ticks if _clock_visibility(clock) == "public" else None,
                    "visible": bool(getattr(clock, "visible", True)),
                    "visibility": _clock_visibility(clock),
                }
                for clock in state.clocks.values()
            ],
            "visible_exits": exits,
            "visible_objects": objects,
            "exits": exits,
            "objects": objects,
            "npcs": npcs,
            "unlocked_doors": list(state.unlocked_doors or []),
            "dynamic_rooms": state_dynamic_rooms(state),
        }

    def _clean_narration(self, text: str) -> str:
        """Strip protocol/ruling tags that must never surface as prose."""
        cleaned = re.sub(
            r"\b(?:auto_succeed|reject_overreach|require_check|hidden_check|"
            r"state_patch|narration_delta|turn_complete|dice_roll|stage_status)\b",
            "",
            str(text or ""),
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
        lines = [line.strip() for line in cleaned.splitlines()]
        return "\n".join(line for line in lines if line).strip()

    def _fallback_narration(
        self, state: SessionState, module_d: dict[str, Any], plan: RefereePlan, outcomes: dict[str, Any]
    ) -> str:
        room = resolve_room_spec(module_d, state, state.current_room_id)
        room_name = room.get("name") or state.current_room_id or "现场"
        if plan.ruling_tier == "reject_overreach" and plan.reject_message:
            return f"{plan.reject_message}\n\n{room_name}里的空气重新沉下来，你还有别的选择。"
        descriptions = outcomes.get("descriptions") or []
        body = "；".join(str(item)[:70] for item in descriptions[:2])
        first = f"{room_name}里，你的行动落下回声。" + (f"{body}。" if body else "光线与尘埃缓慢移动。")
        second = str(
            (outcomes.get("fail_forward") or {}).get("text")
            if isinstance(outcomes.get("fail_forward"), dict)
            else "远处传来新的动静，像有什么正在等待你的下一步。"
        )
        return f"{first}\n\n{second[:120]}"

    # ------------------------------------------------------------------
    # Facts, summaries, endings, growth
    # ------------------------------------------------------------------
    def _derive_active_facts(
        self, state: SessionState, module_d: dict[str, Any], events: list[dict[str, Any]] | None
    ) -> list[dict[str, Any]]:
        facts: list[dict[str, Any]] = []
        seen: set[tuple[str, str, str]] = set()

        def add(predicate: str, subject_id: Any, object_val: Any, meta: dict[str, Any] | None = None) -> None:
            subject = str(subject_id or "")
            if not subject:
                return
            value = "" if object_val is None else str(object_val)
            fingerprint = (predicate, subject, value)
            if fingerprint in seen:
                return
            seen.add(fingerprint)
            facts.append(
                {
                    "predicate": predicate,
                    "subject_id": subject,
                    "object_val": value,
                    "meta_json": _jsonable(meta or {}),
                }
            )

        player = state.player
        player_id = player.actor_id or "player"
        add("in_room", player_id, state.current_room_id)
        add("entity_status", player_id, player.status)
        for item in player.inventory:
            add(
                "has_item",
                player_id,
                item.item_id or item.name,
                {"name": item.name, "quantity": item.quantity},
            )
        for condition in player.conditions:
            add("active_buff", player_id, condition.condition)
        companion = state.companion
        if companion is not None:
            companion_id = companion.actor_id or "companion"
            add("in_room", companion_id, companion.room_id)
            add("entity_status", companion_id, companion.status)
            add("npc_trust", companion_id, companion.trust)
            for item in companion.inventory or []:
                add(
                    "has_item",
                    companion_id,
                    item.item_id or item.name,
                    {"name": item.name, "quantity": item.quantity},
                )
        for npc in state.npcs.values():
            npc_id = npc.npc_id or npc.actor_id
            add("in_room", npc_id, npc.room_id)
            add("entity_status", npc_id, npc.status)
            add("npc_trust", npc_id, npc.trust)
        for clue_id in sorted(self._clue_ids(state)):
            add("clue_unlocked", clue_id, clue_id)
        unlocked_pairs: set[frozenset[str]] = set()
        for entry in state.unlocked_doors or []:
            if isinstance(entry, dict):
                pair = entry.get("pair") or ""
                if not pair and entry.get("to_room_id"):
                    pair = f"{state.current_room_id}|{entry.get('to_room_id')}"
            else:
                pair = str(entry)
            if "|" in pair:
                a, b = pair.split("|", 1)
                unlocked_pairs.add(frozenset({a, b}))
        for room in module_rooms(module_d):
            room_id = str(room.get("room_id") or "")
            for exit_spec in room.get("exits") or []:
                exit_spec = as_dict(exit_spec)
                to_room = str(exit_spec.get("to_room_id") or "")
                if not room_id or not to_room:
                    continue
                pair = frozenset({room_id, to_room})
                add("room_connected", room_id, to_room)
                add("room_connected", to_room, room_id)
                if exit_spec.get("locked", False) and pair not in unlocked_pairs:
                    add(
                        "door_locked",
                        f"{room_id}|{to_room}",
                        "locked",
                        {"lock_dc": exit_spec.get("lock_dc"), "key_item_id": exit_spec.get("lock_key_item_id")},
                    )
        try:
            from app.verifier.datalog import derive_knows

            knows = derive_knows(state, module_d, events or [])
            for item in knows or []:
                if isinstance(item, dict):
                    entity = item.get("entity") or item.get("subject_id")
                    fact = item.get("fact") or item.get("object_val")
                elif isinstance(item, (tuple, list)) and len(item) >= 2:
                    entity, fact = item[0], " ".join(str(part) for part in item[1:])
                else:
                    continue
                add("knows_fact", entity, fact)
        except Exception:
            logger.debug("derive_knows unavailable", exc_info=True)
        return facts

    def _turn_summary(
        self,
        turn_seq: int,
        player_input: str,
        plan: RefereePlan,
        descriptions: list[str],
        new_clue_ids: list[str],
        director_result: dict[str, Any] | None,
        narration: str = "",
    ) -> str:
        parts = [f"T{turn_seq}", player_input[:50], plan.ruling_tier]
        if descriptions:
            parts.append(descriptions[0][:60])
        if new_clue_ids:
            parts.append(f"线索+{len(new_clue_ids)}")
        if director_result and director_result.get("fail_forward"):
            parts.append("fail-forward")
        if director_result and director_result.get("ending"):
            parts.append("ending")
        if narration:
            parts.append(narration[:70])
        return " | ".join(part for part in parts if part)

    def _ref_pointers(self, turn_seq: int) -> list[str]:
        if turn_seq > 0 and turn_seq % 8 == 0:
            return [f"[ref:turn_{max(1, turn_seq - 7)}-{turn_seq}]"]
        return [f"[ref:turn_{turn_seq}]"]

    def _ending_for_end(self, state: SessionState, module_d: dict[str, Any]) -> dict[str, Any]:
        clocks = [clock.model_dump(mode="json") for clock in state.clocks.values()]
        try:
            ending = self.director._evaluate_ending(
                state.model_dump(mode="json"), module_d, clocks
            )
        except Exception:
            ending = None
        if ending:
            return ending
        if state.ending_id:
            for spec in module_endings(module_d):
                if spec.get("ending_id") == state.ending_id:
                    return {
                        "ending_id": spec.get("ending_id"),
                        "kind": spec.get("kind", "normal_end"),
                        "title": spec.get("title", ""),
                        "summary": spec.get("summary", ""),
                        "priority": clamp_int(spec.get("priority", 0), -999, 999, 0),
                        "auto_triggered": False,
                    }
        normal = [spec for spec in module_endings(module_d) if spec.get("kind") == "normal_end"]
        normal.sort(key=lambda spec: -clamp_int(spec.get("priority", 0), -999, 999, 0))
        if normal:
            spec = normal[0]
            return {
                "ending_id": spec.get("ending_id"),
                "kind": "normal_end",
                "title": spec.get("title", ""),
                "summary": spec.get("summary", ""),
                "priority": clamp_int(spec.get("priority", 0), -999, 999, 0),
                "auto_triggered": True,
            }
        return {
            "ending_id": "early_end",
            "kind": "normal_end",
            "title": "提前结团",
            "summary": "你选择在此刻收束这段故事，余下的谜团留在雾里。",
            "priority": 0,
            "auto_triggered": True,
        }

    def _growth(
        self, state: SessionState, module_d: dict[str, Any], session: Any
    ) -> dict[str, Any]:
        ruleset = state.ruleset
        player = state.player
        growth: dict[str, Any] = {
            "ruleset": ruleset,
            "growth_rolls": [],
            "scars": [],
            "keepsakes": [],
            "xp_before": player.xp,
            "xp_after": player.xp,
            "level_before": player.level,
            "level_after": player.level,
        }
        seed_base = abs(hash(str(session.id))) % 1_000_000
        if ruleset == "coc7e":
            skills = dict(player.skills or {})
            recommended = [str(name) for name in (module_d.get("recommended_skills") or [])]
            numeric = {
                str(name): _num(value)
                for name, value in skills.items()
                if isinstance(value, (int, float))
            }
            candidates: list[str] = []
            for name in recommended:
                if name in numeric:
                    candidates.append(name)
            for name, _value in sorted(numeric.items(), key=lambda pair: -pair[1]):
                if name not in candidates:
                    candidates.append(name)
            for index, skill in enumerate(candidates[:5]):
                value = numeric.get(skill, 0)
                try:
                    from app.rules.coc7e import growth_roll

                    result = as_dict(growth_roll(value, seed=seed_base + index))
                except Exception:
                    import random

                    rng = random.Random(seed_base + index)
                    die = rng.randint(1, 100)
                    gain = rng.randint(1, 10) if die > value else 0
                    result = {
                        "skill": skill,
                        "roll": die,
                        "before": value,
                        "gain": gain,
                        "after": value + gain,
                        "improved": gain > 0,
                    }
                if not result.get("skill"):
                    result["skill"] = skill
                gain = _num(result.get("gain") or result.get("increase") or 0)
                after = _num(result.get("after") or result.get("new_value") or value + gain)
                if gain > 0:
                    skills[skill] = after
                growth["growth_rolls"].append(
                    {
                        "skill": skill,
                        "roll": result.get("roll"),
                        "before": value,
                        "gain": gain,
                        "after": after,
                        "improved": gain > 0,
                    }
                )
            player.skills = skills
        else:
            xp_gain = 300
            player.xp = _num(player.xp, 0) + xp_gain
            threshold = max(300, _num(player.level, 1) * 300)
            level_before = player.level
            level_after = min(20, max(_num(player.level, 1), player.xp // threshold + 1))
            if level_after > level_before:
                player.level = level_after
                player.max_hp = _num(player.max_hp, 0) + 4 * (level_after - level_before)
                player.hp = player.max_hp
            growth.update(
                {
                    "xp_gain": xp_gain,
                    "xp_after": player.xp,
                    "level_after": player.level,
                    "milestone": level_after > level_before,
                }
            )
        return growth

    async def _build_end_report(
        self,
        session: Any,
        state: SessionState,
        module_d: dict[str, Any],
        ending: dict[str, Any] | None,
        *,
        growth: dict[str, Any] | None = None,
        extra_events: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        ending = ending or self._ending_for_end(state, module_d)
        try:
            all_events = await self.repo.get_events(session.id, limit=5000)
        except Exception:
            all_events = []
        if extra_events:
            all_events = list(all_events) + list(extra_events)
        monologues: list[dict[str, Any]] = []
        seen_monologues: set[tuple[Any, str]] = set()
        highlights: list[dict[str, Any]] = []
        public_events: list[dict[str, Any]] = []
        interesting = {
            "clue_unlocked",
            "clock_tick",
            "director_trigger",
            "session_ended",
            "verifier_reject",
        }
        for event in all_events:
            event_type = str(event.get("event_type") or "")
            visibility = str(event.get("visibility") or "public")
            payload = as_dict(event.get("payload_json") or event.get("payload"))
            if event_type == "companion_speak" and visibility == "entity_only":
                text = str(payload.get("private_monologue") or "")
                key = (event.get("turn_seq"), text)
                if text and key not in seen_monologues:
                    seen_monologues.add(key)
                    monologues.append(
                        {
                            "turn_seq": event.get("turn_seq"),
                            "companion_id": payload.get("companion_id", "companion"),
                            "private_monologue": text,
                        }
                    )
                continue
            if visibility != "public":
                continue
            public_events.append(event)
            include = event_type in interesting
            if event_type == "dice_roll" and (payload.get("fumble") or payload.get("critical")):
                include = True
            if event_type == "referee_ruling" and payload.get("ruling_tier") in {
                "reject_overreach",
                "hidden_check",
            }:
                include = True
            if include:
                highlights.append(
                    {
                        "turn_seq": event.get("turn_seq"),
                        "event_type": event_type,
                        "payload": self._public_event_payload(event_type, payload),
                    }
                )
        highlights = highlights[-40:]
        template = module_companion(module_d)
        ho_reveal: dict[str, Any] = {}
        if template:
            ho_reveal = {
                "companion_id": template.get("companion_id", "companion"),
                "name": template.get("name", ""),
                "role": template.get("role", ""),
                "personality": template.get("personality", ""),
                "private_ho": template.get("private_ho", ""),
                "secret_keywords": template.get("secret_keywords") or [],
                "final_trust": (
                    state.companion.trust if state.companion is not None else template.get("trust", 50)
                ),
            }
        module_title = str(module_d.get("title") or get_field(session, "module_id", default=""))
        growth = growth or {
            "ruleset": state.ruleset,
            "growth_rolls": [],
            "scars": [],
            "keepsakes": [],
            "xp_after": state.player.xp,
            "level_after": state.player.level,
        }
        chronicle = self._chronicle_markdown(
            session, state, module_d, ending, ho_reveal, public_events, growth
        )
        rplgen = self._rplgen_script(session, state, module_d, ending, public_events, ho_reveal)
        report = EndGameReport(
            session_id=str(getattr(session, "id", "")),
            module_id=str(getattr(session, "module_id", "")),
            module_title=module_title,
            ending_id=ending.get("ending_id"),
            ending_kind=str(ending.get("kind") or "normal_end"),
            ending_title=str(ending.get("title") or ""),
            ending_summary=str(ending.get("summary") or ""),
            gm_truth=str(module_d.get("gm_truth") or ""),
            companion_ho_reveal=ho_reveal,
            companion_monologues=monologues,
            highlight_events=highlights,
            chronicle_markdown=chronicle,
            rplgen_script=rplgen,
            growth=growth,
            turn_count=_num(getattr(session, "current_turn", 0) or state.turn_number, 0),
            status="ended",
        )
        return report.model_dump(mode="json")

    def _chronicle_markdown(
        self,
        session: Any,
        state: SessionState,
        module_d: dict[str, Any],
        ending: dict[str, Any],
        ho_reveal: dict[str, Any],
        events: list[dict[str, Any]],
        growth: dict[str, Any],
    ) -> str:
        title = str(module_d.get("title") or "MythLedger")
        lines = [
            f"# {title} — 结团战报",
            "",
            f"- 会话：`{getattr(session, 'id', '')}`",
            f"- 规则：{state.ruleset}",
            f"- 回合数：{_num(getattr(session, 'current_turn', 0) or state.turn_number, 0)}",
            f"- 结局：{ending.get('kind', 'normal_end')} / {ending.get('title', '')}",
            "",
            "## 结局",
            str(ending.get("summary") or ""),
            "",
            "## 角色",
            f"{state.player.name}（{state.player.occupation or state.player.class_name or '冒险者'}）"
            f" — HP {state.player.hp}/{state.player.max_hp}",
            "",
            "## 已解锁线索",
        ]
        clues = self._public_clues(state, module_d, [])
        if clues:
            for clue in clues:
                lines.append(f"- [{clue.get('tier')}] {clue.get('title')}：{clue.get('summary')}")
        else:
            lines.append("- 无")
        lines.extend(["", "## 关键事件"])
        for event in events[-60:]:
            event_type = event.get("event_type")
            payload = as_dict(event.get("payload_json") or event.get("payload"))
            if event_type == "player_action":
                lines.append(f"- T{event.get('turn_seq')} 玩家：{str(payload.get('text') or payload.get('player_input') or '')[:160]}")
            elif event_type == "narration":
                lines.append(f"- T{event.get('turn_seq')} 旁白：{str(payload.get('narration') or payload.get('text') or '')[:200]}")
            elif event_type == "clue_unlocked":
                lines.append(f"- T{event.get('turn_seq')} 线索：{payload.get('title', payload.get('clue_id', ''))}")
            elif event_type == "clock_tick":
                lines.append(f"- T{event.get('turn_seq')} 时钟：{payload.get('title', '')} {payload.get('ticks', '')}/{payload.get('max_ticks', '')}")
            elif event_type == "session_ended":
                lines.append(f"- T{event.get('turn_seq')} 终幕：{payload.get('ending_title', '')}")
        lines.extend(["", "## 幕后真相", str(module_d.get("gm_truth") or _safe(ho_reveal.get("private_ho")))])
        if ho_reveal:
            lines.extend(
                [
                    "",
                    "## AI 队友隐藏身份（HO）",
                    f"- {ho_reveal.get('name')}（{ho_reveal.get('role')}）",
                    f"- 隐藏目标：{ho_reveal.get('private_ho')}",
                    f"- 最终信任度：{ho_reveal.get('final_trust')}",
                ]
            )
        lines.extend(["", "## 角色成长"])
        rolls = growth.get("growth_rolls") or []
        if rolls:
            for roll in rolls:
                lines.append(
                    f"- {roll.get('skill')}: 1D100={roll.get('roll')}，{roll.get('before')} → {roll.get('after')}"
                    + ("（成长）" if roll.get("improved") else "")
                )
        else:
            lines.append(
                f"- XP {growth.get('xp_before', 0)} → {growth.get('xp_after', 0)}；"
                f"等级 {growth.get('level_before', 1)} → {growth.get('level_after', 1)}"
            )
        return "\n".join(lines) + "\n"

    def _rplgen_script(
        self,
        session: Any,
        state: SessionState,
        module_d: dict[str, Any],
        ending: dict[str, Any],
        events: list[dict[str, Any]],
        ho_reveal: dict[str, Any],
    ) -> str:
        lines = [
            "# RplGenScript (Echo Workshop export)",
            f"session_id: {json.dumps(str(getattr(session, 'id', '')), ensure_ascii=False)}",
            f"title: {json.dumps(str(module_d.get('title') or ''), ensure_ascii=False)}",
            f"ruleset: {state.ruleset}",
            f"ending: {json.dumps(str(ending.get('ending_id') or ''), ensure_ascii=False)}",
            "cast:",
            f"  - {json.dumps(state.player.name or 'player', ensure_ascii=False)} as player",
        ]
        if ho_reveal.get("name"):
            lines.append(
                f"  - {json.dumps(str(ho_reveal.get('name')), ensure_ascii=False)} as companion "
                f"# HO: {json.dumps(str(ho_reveal.get('private_ho') or ''), ensure_ascii=False)}"
            )
        lines.append("scenes:")
        count = 0
        for event in events:
            if count >= 100:
                break
            event_type = event.get("event_type")
            payload = as_dict(event.get("payload_json") or event.get("payload"))
            text = ""
            actor = "narrator"
            if event_type == "player_action":
                text = str(payload.get("text") or payload.get("player_input") or "")
                actor = "player"
            elif event_type == "narration":
                text = str(payload.get("narration") or payload.get("text") or "")
            elif event_type == "companion_speak":
                text = str(payload.get("public_speech") or payload.get("speech") or "")
                actor = "companion"
            if not text:
                continue
            lines.extend(
                [
                    f"  - turn: {_num(event.get('turn_seq'), 0)}",
                    f"    actor: {actor}",
                    f"    line: {json.dumps(text[:400], ensure_ascii=False)}",
                ]
            )
            count += 1
        return "\n".join(lines) + "\n"

    async def _write_vault(
        self, session: Any, state: SessionState, report: dict[str, Any]
    ) -> None:
        player = state.player
        growth = as_dict(report.get("growth"))
        entry = {
            "session_id": str(getattr(session, "id", "")),
            "module_id": str(getattr(session, "module_id", "")),
            "module_title": report.get("module_title", ""),
            "ending_id": report.get("ending_id"),
            "ending_kind": report.get("ending_kind"),
            "ending_title": report.get("ending_title"),
            "turn_count": report.get("turn_count", 0),
            "scars": growth.get("scars") or [],
            "keepsakes": growth.get("keepsakes") or [],
            "growth": {
                "xp_after": growth.get("xp_after"),
                "level_after": growth.get("level_after"),
                "growth_rolls": growth.get("growth_rolls") or [],
            },
        }
        vault_id = get_field(session, "player_vault_id", default=None)
        chronicle: list[Any] = []
        if vault_id:
            try:
                existing = await self.repo.get_character(vault_id)
                if existing is not None:
                    chronicle = list(get_field(existing, "chronicle_history_json", default=[]) or [])
            except Exception:
                chronicle = []
        chronicle.append(entry)
        payload = {
            "name": player.name,
            "ruleset": state.ruleset,
            "class_or_occupation": player.class_name or player.occupation or "",
            "sheet_json": player.model_dump(mode="json"),
            "chronicle_history_json": chronicle,
        }
        if vault_id:
            payload["id"] = vault_id
        row = await self.repo.create_character(payload)
        if not vault_id and getattr(row, "id", None):
            try:
                await self.repo.update_session(session.id, player_vault_id=row.id)
            except Exception:
                pass


def _safe(value: Any) -> str:
    return str(value or "")


__all__ = ["ModuleNotFound", "PipelineError", "SessionNotFound", "TurnPipeline", "WaitingReactionError"]
