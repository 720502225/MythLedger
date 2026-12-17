"""Canonical shared rules models for MythLedger (Pydantic v2).

These models are the cross-worker contract.  All state mutation in the
harness flows through the 20 atomic ops defined here and is executed by
``app.rules.executor``.  Every model is intentionally tolerant when reading
partial character sheets / module payloads (extra keys are ignored and most
fields carry safe defaults) while still serialising to an exact canonical
shape via ``model_dump(mode="json")``.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# ---------------------------------------------------------------------------
# Rulesets & atomic ops
# ---------------------------------------------------------------------------

RulesetKind = Literal["coc7e", "dnd5e"]

GM_STYLES: tuple[str, ...] = ("group_kp", "tabletop_crisp")
DEFAULT_GM_STYLE = "group_kp"

ClockVisibility = Literal["public", "foggy", "hidden"]
CLOCK_VISIBILITIES: tuple[str, ...] = ("public", "foggy", "hidden")


def infer_clock_visibility(
    clock_id: Any = "",
    title: Any = "",
    *,
    ruleset: Any = "",
    explicit: Any = None,
    visible: Any = None,
) -> str:
    """Choose a backward-compatible clock visibility when none is stored.

    CoC horror/crisis clocks hide their exact name and numeric progress by
    default; ordinary non-horror clocks remain public.
    """
    token = str(explicit or "").strip().lower()
    if token in CLOCK_VISIBILITIES:
        return token
    if visible is False:
        return "hidden"
    text = f"{clock_id or ''} {title or ''}".lower()
    horror_tokens = (
        "corbitt", "awakening", "awake", "haunt", "horror",
        "怨灵", "苏醒", "闹鬼", "恐怖", "厉鬼", "邪灵",
    )
    if any(item in text for item in horror_tokens):
        return "hidden"
    if str(ruleset or "").strip().lower() == "coc7e":
        return "foggy"
    return "public"

AtomicOpType = Literal[
    "roll_check",
    "modify_stat",
    "apply_condition",
    "remove_condition",
    "cast_srd_spell",
    "transfer_item",
    "purchase_item",
    "use_item",
    "move_entity",
    "unlock_door",
    "unlock_clue",
    "update_entity_status",
    "adjust_npc_relation",
    "advance_clock",
    "set_flag",
    "interact_object",
    "grant_item",
    "register_npc",
    "add_memory",
    "switch_spotlight",
]

ATOMIC_OPS: tuple[str, ...] = (
    "roll_check",
    "modify_stat",
    "apply_condition",
    "remove_condition",
    "cast_srd_spell",
    "transfer_item",
    "purchase_item",
    "use_item",
    "move_entity",
    "unlock_door",
    "unlock_clue",
    "update_entity_status",
    "adjust_npc_relation",
    "advance_clock",
    "set_flag",
    "interact_object",
    "grant_item",
    "register_npc",
    "add_memory",
    "switch_spotlight",
)


class AtomicOp(BaseModel):
    """One of the 20 orthogonal atomic state primitives.

    ``params`` carries the op-specific payload (for example
    ``skill_or_ability``/``dc_or_difficulty`` for ``roll_check`` or
    ``spell_id``/``slot_level``/``target_ids`` for ``cast_srd_spell``).
    """

    model_config = ConfigDict(extra="ignore")

    op: AtomicOpType
    actor_id: str = "player"
    target_id: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _fold_flat_fields_into_params(cls, data: Any) -> Any:
        """Tolerate LLM output that puts op payload fields at the top level."""

        if not isinstance(data, dict):
            return data
        known = {"op", "actor_id", "target_id", "params"}
        extras = {key: value for key, value in data.items() if key not in known}
        if not extras:
            return data
        raw_params = data.get("params")
        if raw_params is None:
            merged = dict(extras)
        elif isinstance(raw_params, dict):
            merged = {**extras, **raw_params}
        else:
            return data
        updated = dict(data)
        updated["params"] = merged
        return updated

    def param(self, *names: str, default: Any = None) -> Any:
        """Return the first present param among *names* (convenience)."""

        for name in names:
            if name in self.params and self.params[name] is not None:
                return self.params[name]
        return default


# Canonical alias used by RefereePlan.proposed_ops and the verifier.
ActionOp = AtomicOp


# ---------------------------------------------------------------------------
# Inventory / conditions
# ---------------------------------------------------------------------------


class InventoryItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    item_id: str = ""
    name: str = ""
    description: str = ""
    quantity: int = 1
    item_type: str = "misc"
    effects: dict[str, Any] = Field(default_factory=dict)
    consumable: bool = False
    equipped: bool = False
    charges: int | None = None


class ConditionState(BaseModel):
    model_config = ConfigDict(extra="ignore")

    condition: str = ""
    duration_turns: int | None = None
    requires_concentration: bool = False
    source_actor_id: str | None = None


# ---------------------------------------------------------------------------
# Actors
# ---------------------------------------------------------------------------


def _coerce_inventory_items(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (str, dict, InventoryItem)):
        value = [value]
    if not isinstance(value, (list, tuple, set)):
        return []
    result: list[Any] = []
    for raw in value:
        if isinstance(raw, InventoryItem):
            result.append(raw)
        elif isinstance(raw, str):
            result.append({"item_id": raw, "name": raw, "quantity": 1})
        elif isinstance(raw, dict):
            item = dict(raw)
            item_id = item.get("item_id") or item.get("id") or item.get("name") or ""
            item.setdefault("item_id", item_id)
            item.setdefault("name", item.get("name") or item_id)
            result.append(item)
    return result


def _coerce_conditions(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (str, dict, ConditionState)):
        value = [value]
    if not isinstance(value, (list, tuple, set)):
        return []
    result: list[Any] = []
    for raw in value:
        if isinstance(raw, ConditionState):
            result.append(raw)
        elif isinstance(raw, dict):
            result.append(raw)
        elif isinstance(raw, str):
            result.append({"condition": raw})
    return result


class CharacterState(BaseModel):
    """Player investigator / adventurer sheet (canonical fields)."""

    model_config = ConfigDict(extra="ignore")

    @field_validator("inventory", mode="before")
    @classmethod
    def _inventory_before(cls, value: Any) -> list[Any]:
        return _coerce_inventory_items(value)

    @field_validator("conditions", mode="before")
    @classmethod
    def _conditions_before(cls, value: Any) -> list[Any]:
        return _coerce_conditions(value)

    actor_id: str = "player"
    name: str = ""
    ruleset: str = "coc7e"
    occupation: str | None = None
    class_name: str | None = None
    race: str | None = None
    level: int = 1
    attributes: dict[str, Any] = Field(default_factory=dict)
    skills: dict[str, Any] = Field(default_factory=dict)
    hp: int = 0
    max_hp: int = 0
    san: int | None = None
    max_san: int | None = None
    mp: int | None = None
    max_mp: int | None = None
    luck: int | None = None
    gold: int = 0
    temp_hp: int = 0
    ac: int | None = None
    speed: int | None = None
    initiative: int | None = None
    inventory: list[InventoryItem] = Field(default_factory=list)
    conditions: list[ConditionState] = Field(default_factory=list)
    status: str = "alive"
    zone: str = "mid"
    spell_slots: dict[str, int] = Field(default_factory=dict)
    max_spell_slots: dict[str, int] = Field(default_factory=dict)
    concentration: str | None = None
    known_spells: list[str] = Field(default_factory=list)
    class_resource: int = 0
    max_class_resource: int = 0
    class_resource_name: str = ""
    class_resource_current: int | None = None
    class_resource_max: int | None = None
    xp: int = 0
    death_saves_success: int = 0
    death_saves_failure: int = 0
    death_saves: dict[str, int] = Field(default_factory=lambda: {"success": 0, "failure": 0})
    hit_dice_remaining: int = 1
    age: int | None = None
    armor: int = 0
    notes: str = ""

    @model_validator(mode="after")
    def _sync_resource_and_death_saves(self) -> CharacterState:
        if self.class_resource_max is not None and self.max_class_resource == 0:
            self.max_class_resource = max(0, int(self.class_resource_max))
        else:
            self.class_resource_max = max(0, int(self.max_class_resource))
        if self.class_resource_current is not None and self.class_resource == 0:
            self.class_resource = max(0, int(self.class_resource_current))
        else:
            self.class_resource_current = max(0, int(self.class_resource))

        ds = dict(self.death_saves or {})
        ds_s = int(ds.get("success", 0) or 0)
        ds_f = int(ds.get("failure", 0) or 0)
        if self.death_saves_success == 0 and ds_s > 0:
            self.death_saves_success = ds_s
        if self.death_saves_failure == 0 and ds_f > 0:
            self.death_saves_failure = ds_f
        self.death_saves = {
            "success": int(self.death_saves_success),
            "failure": int(self.death_saves_failure),
        }
        return self


class NPCState(BaseModel):
    model_config = ConfigDict(extra="ignore")

    actor_id: str = ""
    npc_id: str = ""
    name: str = ""
    role: str = ""
    description: str = ""
    room_id: str = ""
    status: str = "alive"
    attitude: str = "neutral"
    trust: int = 50
    hp: int = 8
    max_hp: int = 8
    ac: int = 12
    zone: str = "mid"
    skills: dict[str, Any] = Field(default_factory=dict)
    shop_items: list[Any] = Field(default_factory=list)
    weapons: list[dict[str, Any]] = Field(default_factory=list)
    attack_bonus: int | None = None
    damage_dice: str = ""
    damage_type: str = ""
    armor: int = 0
    resistances: list[str] = Field(default_factory=list)
    vulnerabilities: list[str] = Field(default_factory=list)
    immunities: list[str] = Field(default_factory=list)
    is_dynamic: bool = False
    # NPC visibility controls consumed by the Datalog visibility rules.
    # ``hidden=True`` is a hard blocker; ``revealed=False`` opts out of the
    # implicit start-room reveal until an explicit witnessed event occurs.
    hidden: bool = False
    revealed: bool | None = None

    @field_validator("damage_dice", "damage_type", mode="before")
    @classmethod
    def _coerce_none_str(cls, value: Any) -> str:
        return "" if value is None else str(value)

    @field_validator("weapons", "resistances", "vulnerabilities", "immunities", mode="before")
    @classmethod
    def _coerce_none_list(cls, value: Any) -> list[Any]:
        return [] if value is None else list(value)


class CompanionState(BaseModel):
    """AI companion public sheet.  Private HO is NEVER stored here."""

    model_config = ConfigDict(extra="ignore")

    actor_id: str = "companion"
    companion_id: str = "companion"
    name: str = ""
    role: str = ""
    personality: str = ""
    status: str = "alive"
    room_id: str = ""
    hp: int = 0
    max_hp: int = 0
    san: int | None = None
    max_san: int | None = None
    mp: int | None = None
    max_mp: int | None = None
    ac: int = 12
    speed: int = 30
    trust: int = 50
    skills: dict[str, Any] = Field(default_factory=dict)
    attributes: dict[str, Any] = Field(default_factory=dict)
    zone: str = "mid"
    inventory: list[InventoryItem] = Field(default_factory=list)
    conditions: list[ConditionState] = Field(default_factory=list)

    @field_validator("inventory", mode="before")
    @classmethod
    def _inventory_before(cls, value: Any) -> list[Any]:
        return _coerce_inventory_items(value)

    @field_validator("conditions", mode="before")
    @classmethod
    def _conditions_before(cls, value: Any) -> list[Any]:
        return _coerce_conditions(value)
    concentration: str | None = None
    spell_slots: dict[str, int] = Field(default_factory=dict)
    armor: int = 0
    class_name: str | None = None
    level: int = 1
    class_resource: int = 0
    max_class_resource: int = 0
    class_resource_name: str = ""

    @field_validator("class_resource_name", mode="before")
    @classmethod
    def _coerce_companion_str(cls, value: Any) -> str:
        return "" if value is None else str(value)


class InteractiveObjectState(BaseModel):
    model_config = ConfigDict(extra="ignore")

    object_id: str = ""
    name: str = ""
    description: str = ""
    locked: bool = False
    discovered: bool = True
    interacted: bool = False
    reveals_clue_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class ClockState(BaseModel):
    model_config = ConfigDict(extra="ignore")

    @model_validator(mode="before")
    @classmethod
    def _coerce_visibility(cls, data: Any) -> Any:
        if isinstance(data, dict):
            updated = dict(data)
            visibility = str(updated.get("visibility") or "").strip().lower()
            if visibility not in CLOCK_VISIBILITIES:
                updated["visibility"] = infer_clock_visibility(
                    updated.get("clock_id"),
                    updated.get("title"),
                    explicit=visibility,
                    visible=updated.get("visible"),
                )
            return updated
        return data

    clock_id: str = ""
    title: str = ""
    ticks: int = 0
    max_ticks: int = 6
    description: str = ""
    visible: bool = True
    visibility: ClockVisibility = "public"


class PendingReaction(BaseModel):
    model_config = ConfigDict(extra="ignore")

    kind: str = "coc_luck_push"
    turn_number: int = 0
    skill: str | None = None
    roll: int = 0
    target: int = 0
    luck_cost: int = 0
    can_push: bool = False
    prompt: str = ""
    stash: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Dice & execution results
# ---------------------------------------------------------------------------


class DiceRollResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    dice_expr: str = ""
    rolls: list[int] = Field(default_factory=list)
    kept: int = 0
    total: int = 0
    target: int | None = None
    tier: str = ""
    success: bool = False
    critical: bool = False
    fumble: bool = False
    actor_id: str = "player"
    skill: str | None = None
    kind: str = "check"
    is_hidden: bool = False
    label: str = ""
    details: dict[str, Any] = Field(default_factory=dict)


class OpExecutionResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    op: str = ""
    success: bool = False
    description: str = ""
    state_delta: dict[str, Any] = Field(default_factory=dict)
    public: bool = True
    roll: DiceRollResult | None = None
    error: str | None = None


# ---------------------------------------------------------------------------
# Session state
# ---------------------------------------------------------------------------


class SessionState(BaseModel):
    """Materialised session snapshot passed to the executor (mutated in place)."""

    model_config = ConfigDict(extra="ignore")

    @model_validator(mode="before")
    @classmethod
    def _coerce_collections(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        updated = dict(data)
        model_fields = {
            "player": CharacterState, "companion": CompanionState,
            "npcs": NPCState, "clocks": ClockState,
        }
        for field_name, expected in model_fields.items():
            value = updated.get(field_name)
            if value is not None and not isinstance(value, (dict, list, tuple, expected)):
                if hasattr(value, "model_dump"):
                    updated[field_name] = value.model_dump(mode="json")
        for field_name in ("npcs", "clocks"):
            value = updated.get(field_name)
            if isinstance(value, (list, tuple)):
                mapped: dict[str, Any] = {}
                for index, entry in enumerate(value):
                    if hasattr(entry, "model_dump") and not isinstance(entry, model_fields[field_name]):
                        entry = entry.model_dump(mode="json")
                    if isinstance(entry, dict):
                        key = (entry.get("npc_id") or entry.get("clock_id") or entry.get("actor_id")
                               or entry.get("id") or f"{field_name}_{index}")
                    else:
                        key = (getattr(entry, "npc_id", None) or getattr(entry, "clock_id", None)
                               or getattr(entry, "actor_id", None) or f"{field_name}_{index}")
                    mapped[str(key)] = entry
                updated[field_name] = mapped
            elif isinstance(value, dict):
                mapped = {}
                for key, entry in value.items():
                    if hasattr(entry, "model_dump") and not isinstance(entry, model_fields[field_name]):
                        entry = entry.model_dump(mode="json")
                    mapped[str(key)] = entry
                updated[field_name] = mapped
        if isinstance(updated.get("clocks"), dict):
            ruleset = str(updated.get("ruleset") or "")
            normalized_clocks = {}
            for key, entry in updated["clocks"].items():
                if isinstance(entry, dict):
                    entry = dict(entry)
                    visibility = str(entry.get("visibility") or "").strip().lower()
                    if visibility not in CLOCK_VISIBILITIES:
                        entry["visibility"] = infer_clock_visibility(
                            entry.get("clock_id") or key,
                            entry.get("title"),
                            ruleset=ruleset,
                            explicit=visibility,
                            visible=entry.get("visible"),
                        )
                normalized_clocks[str(key)] = entry
            updated["clocks"] = normalized_clocks
        gm_style = str(updated.get("gm_style") or "").strip()
        updated["gm_style"] = gm_style if gm_style in GM_STYLES else DEFAULT_GM_STYLE
        for field_name in ("discovered_clues", "unlocked_doors"):
            if updated.get(field_name) is None:
                updated[field_name] = []
        # Backward-compatible defaults for the fixed turn-order / squad-chat
        # state fields (old snapshots simply lack them).
        flags = updated.get("flags") if isinstance(updated.get("flags"), dict) else {}
        if updated.get("companion_enabled") is None:
            if "enable_companion" in flags:
                updated["companion_enabled"] = bool(flags.get("enable_companion"))
            else:
                updated["companion_enabled"] = True
        else:
            updated["companion_enabled"] = bool(updated.get("companion_enabled"))
        actor = str(updated.get("active_turn_actor") or "player").strip().lower()
        updated["active_turn_actor"] = actor if actor in {"player", "companion"} else "player"
        phase = str(updated.get("turn_phase") or "awaiting_player").strip().lower()
        updated["turn_phase"] = (
            phase
            if phase
            in {
                "awaiting_player",
                "companion_turn",
                "companion_consulting",
                "combat_turn",
            }
            else "awaiting_player"
        )
        spotlight = str(updated.get("spotlight_actor") or "").strip().lower()
        if spotlight not in {"player", "companion"}:
            spotlight = updated["active_turn_actor"]
        updated["spotlight_actor"] = spotlight
        for counter_name in ("player_spotlight_actions", "companion_spotlight_actions"):
            try:
                updated[counter_name] = max(0, int(updated.get(counter_name) or 0))
            except (TypeError, ValueError):
                updated[counter_name] = 0
        try:
            updated["companion_consult_count"] = max(
                0, int(updated.get("companion_consult_count") or 0)
            )
        except (TypeError, ValueError):
            updated["companion_consult_count"] = 0
        raw_chat = updated.get("squad_chat")
        if not isinstance(raw_chat, list):
            updated["squad_chat"] = []
        else:
            updated["squad_chat"] = [
                dict(entry) for entry in raw_chat if isinstance(entry, dict)
            ]
        return updated

    @field_validator("dynamic_rooms", mode="before")
    @classmethod
    def _coerce_dynamic_rooms(cls, value: Any) -> dict[str, dict[str, Any]]:
        if not isinstance(value, dict):
            return {}
        result: dict[str, dict[str, Any]] = {}
        for key, entry in value.items():
            if hasattr(entry, "model_dump"):
                try:
                    entry = entry.model_dump(mode="json")
                except TypeError:  # pragma: no cover - older pydantic signature
                    entry = entry.model_dump()
            if isinstance(entry, dict):
                result[str(key)] = dict(entry)
        return result

    session_id: str = ""
    module_id: str = ""
    ruleset: str = "coc7e"
    status: str = "active"
    turn_number: int = 0
    current_room_id: str = ""
    zone_map: dict[str, Any] = Field(default_factory=dict)
    in_combat: bool = False
    player: CharacterState = Field(default_factory=CharacterState)
    npcs: dict[str, NPCState] = Field(default_factory=dict)
    companion: CompanionState | None = None
    discovered_clues: list[Any] = Field(default_factory=list)
    unlocked_doors: list[Any] = Field(default_factory=list)
    room_objects: dict[str, Any] = Field(default_factory=dict)
    dynamic_rooms: dict[str, dict[str, Any]] = Field(default_factory=dict)
    clocks: dict[str, ClockState] = Field(default_factory=dict)
    flags: dict[str, Any] = Field(default_factory=dict)
    pending_reaction: PendingReaction | None = None
    ending_id: str | None = None
    in_game_minutes: int = 1380
    gm_style: str = DEFAULT_GM_STYLE
    companion_enabled: bool = True
    active_turn_actor: Literal["player", "companion"] = "player"
    turn_phase: Literal[
        "awaiting_player", "companion_turn", "companion_consulting", "combat_turn"
    ] = "awaiting_player"
    companion_consult_count: int = 0
    squad_chat: list[dict[str, Any]] = Field(default_factory=list)
    spotlight_actor: Literal["player", "companion"] = "player"
    player_spotlight_actions: int = 0
    companion_spotlight_actions: int = 0


# ---------------------------------------------------------------------------
# Compatibility aliases (architecture doc uses these names)
# ---------------------------------------------------------------------------

CharacterSheet = CharacterState
DiceResult = DiceRollResult
PlayerState = CharacterState

__all__ = [
    "ATOMIC_OPS",
    "CLOCK_VISIBILITIES",
    "ClockVisibility",
    "DEFAULT_GM_STYLE",
    "GM_STYLES",
    "infer_clock_visibility",
    "ActionOp",
    "AtomicOp",
    "AtomicOpType",
    "CharacterSheet",
    "CharacterState",
    "ClockState",
    "CompanionState",
    "ConditionState",
    "DiceResult",
    "DiceRollResult",
    "InteractiveObjectState",
    "InventoryItem",
    "NPCState",
    "OpExecutionResult",
    "PendingReaction",
    "PlayerState",
    "RulesetKind",
    "SessionState",
]
