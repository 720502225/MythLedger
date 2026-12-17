"""Request/response DTOs for the MythLedger HTTP API (Pydantic v2)."""
from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


class LLMTestRequest(ApiModel):
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    referee_model: str | None = None


class DeriveRequest(ApiModel):
    model_config = ConfigDict(extra="allow")

    name: str | None = None


class CreateSessionRequest(ApiModel):
    module_id: str
    character_sheet: dict[str, Any] = Field(default_factory=dict)
    vault_id: str | None = None
    seed: int | None = None
    enable_companion: bool = True
    companion_enabled: bool = True
    allow_reaction_pause: bool = True
    gm_style: Literal["group_kp", "tabletop_crisp"] = "group_kp"


class SquadChatRequest(ApiModel):
    message: str = ""
    llm_override: dict[str, Any] | None = None


class SquadChatResponse(ApiModel):
    reply: str = ""
    squad_chat: list[dict[str, Any]] = Field(default_factory=list)
    same_room: bool = True
    active_turn_actor: Literal["player", "companion"] = "player"
    turn_phase: Literal["awaiting_player", "companion_turn", "companion_consulting", "combat_turn"] = (
        "awaiting_player"
    )
    mutated: bool = False


class CompanionTurnRequest(ApiModel):
    force_act: bool = False
    handoff_from_player: bool = False
    stream: bool = True
    llm_override: dict[str, Any] | None = None
    seed: int | None = None
    client_request_id: str | None = None


class SessionSettingsRequest(ApiModel):
    gm_style: Literal["group_kp", "tabletop_crisp"]


class TurnRequest(ApiModel):
    client_request_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    player_input: str = ""
    mode: Literal["normal", "delegate_companion"] = "normal"
    preferred_actor_id: Literal["player", "companion"] | None = None
    seed: int | None = None


class ReactionRequest(ApiModel):
    choice: Literal["accept", "spend_luck", "push_roll"]
    client_request_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    seed: int | None = None


class ForkRequest(ApiModel):
    from_turn: int = 0


class RestRequest(ApiModel):
    kind: Literal["short", "long"] = "short"
    hit_dice: int | None = None
    seed: int | None = None


class VaultSaveRequest(ApiModel):
    model_config = ConfigDict(extra="allow")

    id: str | None = None
    vault_id: str | None = None
    name: str = ""
    ruleset: str = "coc7e"
    class_or_occupation: str = ""
    sheet_json: dict[str, Any] | None = None
    sheet: dict[str, Any] | None = None
    chronicle_history_json: list[Any] | None = None
    chronicle_history: list[Any] | dict[str, Any] | None = None


class EndSessionRequest(ApiModel):
    save_vault: bool = False


class DraftEnvelope(ApiModel):
    payload: dict[str, Any] = Field(default_factory=dict)


class ErrorBody(ApiModel):
    code: str
    message: str = ""
    pending: dict[str, Any] | None = None


class SessionView(ApiModel):
    """HTTP session view.

    Extra fields are preserved so adding view keys never gets silently dropped.
    ``opening_messages`` is explicitly declared so FastAPI always serializes it.
    """

    model_config = ConfigDict(extra="allow")

    session_id: str = ""
    module_id: str = ""
    module_title: str = ""
    ruleset: str = ""
    status: str = ""
    current_turn: int = 0
    state_revision: int = 0
    gm_style: str = "group_kp"
    opening_narration: str = ""
    opening_messages: list[dict[str, Any]] = Field(default_factory=list)
    history: list[dict[str, Any]] = Field(default_factory=list)
    action_cards: list[Any] = Field(default_factory=list)
    companion_enabled: bool = True
    active_turn_actor: Literal["player", "companion"] = "player"
    turn_phase: Literal["awaiting_player", "companion_turn", "companion_consulting", "combat_turn"] = (
        "awaiting_player"
    )
    same_room: bool = True
    player_room_name: str = ""
    companion_room_name: str = ""
    squad_chat: list[dict[str, Any]] = Field(default_factory=list)
    spotlight_actor: Literal["player", "companion"] = "player"
    player_spotlight_actions: int = 0
    companion_spotlight_actions: int = 0
    max_spotlight_steps: int = 3


class CreateSessionResponse(ApiModel):
    """Response for ``POST /api/v1/sessions``."""

    model_config = ConfigDict(extra="allow")

    session_id: str = ""
    session: SessionView | None = None
    opening_narration: str = ""
    opening_messages: list[dict[str, Any]] = Field(default_factory=list)
    action_cards: list[Any] = Field(default_factory=list)
    companion_enabled: bool = True
    active_turn_actor: Literal["player", "companion"] = "player"
    turn_phase: Literal["awaiting_player", "companion_turn", "companion_consulting", "combat_turn"] = (
        "awaiting_player"
    )
    same_room: bool = True
    player_room_name: str = ""
    companion_room_name: str = ""
    squad_chat: list[dict[str, Any]] = Field(default_factory=list)
    spotlight_actor: Literal["player", "companion"] = "player"
    player_spotlight_actions: int = 0
    companion_spotlight_actions: int = 0
    max_spotlight_steps: int = 3


class SessionSettingsResponse(SessionView):
    """Response for ``PATCH /api/v1/sessions/{id}/settings``."""


class HistorySearchResponse(ApiModel):
    query: str
    results: list[dict[str, Any]] = Field(default_factory=list)


class AskKPRequest(ApiModel):
    """Out-of-character question to the KP; strictly read-only."""

    question: str = ""
    llm_override: dict[str, Any] | None = None


class AskKPResponse(ApiModel):
    answer: str = ""
    rule_citations: list[dict[str, Any]] = Field(default_factory=list)
    turn_seq: int = 0
    mutated: bool = False


class HealthResponse(ApiModel):
    status: str = "ok"
    storage_backend: str = "sqlite"
    redis_mode: str = "memory"
    mock_available: bool = True
    version: str = "1.0.0"


__all__ = [
    "AskKPRequest",
    "AskKPResponse",
    "CompanionTurnRequest",
    "CreateSessionRequest",
    "CreateSessionResponse",
    "DraftEnvelope",
    "EndSessionRequest",
    "ErrorBody",
    "ForkRequest",
    "HealthResponse",
    "HistorySearchResponse",
    "LLMTestRequest",
    "ReactionRequest",
    "RestRequest",
    "SessionSettingsRequest",
    "SessionSettingsResponse",
    "SessionView",
    "SquadChatRequest",
    "SquadChatResponse",
    "TurnRequest",
    "VaultSaveRequest",
]
