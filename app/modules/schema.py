"""Strict-but-forward-compatible Pydantic v2 schemas for playable modules.

The schema mirrors the locked cross-worker contract exactly
(``/tmp/mythledger_contract.md`` §2 and SPEC_HARNESS §2).  Unknown keys are
ignored so that hand-written or LLM-generated blueprints remain importable,
while structural invariants (unique ids, valid room references, existing
start room / core clues, ...) are enforced.  The blind-run compiler is
responsible for repairing or completing imported blueprints before they are
validated here; the static auditor never mutates a blueprint.
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

RulesetKind = Literal["coc7e", "dnd5e"]
ClueTier = Literal["surface", "deep", "truth"]
EndingKind = Literal["true_end", "normal_end", "bad_end"]

__all__ = [
    "RulesetKind",
    "ClueTier",
    "EndingKind",
    "ExitSpec",
    "ObjectSpec",
    "RoomSpec",
    "ClueSpec",
    "ShopItemSpec",
    "NPCBlueprint",
    "CompanionSpec",
    "ClockSpec",
    "EndingSpec",
    "OpeningMessage",
    "ModuleBlueprint",
    "module_to_dict",
]


class _BlueprintBase(BaseModel):
    """Shared model configuration: tolerant of future/unknown keys."""

    model_config = ConfigDict(
        extra="ignore",
        populate_by_name=True,
        str_strip_whitespace=True,
        validate_assignment=False,
    )


class ExitSpec(_BlueprintBase):
    to_room_id: str
    name: str = ""
    locked: bool = False
    lock_key_item_id: str | None = None
    lock_dc: int | None = None
    description: str = ""


class ObjectSpec(_BlueprintBase):
    object_id: str
    name: str
    description: str = ""
    locked: bool = False
    key_item_id: str | None = None
    lock_dc: int | None = None
    reveals_clue_id: str | None = None
    required_item_id: str | None = None
    one_shot: bool = True
    tags: list[str] = Field(default_factory=list)
    interaction_text: str | None = None
    yields_item: dict[str, Any] | None = None
    grants_item: dict[str, Any] | None = None
    grants_gold: int | None = None


class RoomSpec(_BlueprintBase):
    room_id: str
    name: str
    description: str = ""
    gm_notes: str = ""
    exits: list[ExitSpec] = Field(default_factory=list)
    objects: list[ObjectSpec] = Field(default_factory=list)


class ClueSpec(_BlueprintBase):
    clue_id: str
    title: str
    summary: str = ""
    detail: str = ""
    tier: ClueTier = "surface"
    is_core: bool = False
    room_id: str = ""
    prerequisite_clue_ids: list[str] = Field(default_factory=list)
    required_items: list[str] = Field(default_factory=list)
    secret_keywords: list[str] = Field(default_factory=list)
    gm_only: bool = True


class ShopItemSpec(_BlueprintBase):
    item_id: str
    name: str
    description: str = ""
    price_gold: int = 0
    quantity: int = 1
    item_type: str = "misc"
    effects: dict[str, Any] = Field(default_factory=dict)
    consumable: bool = False


class NPCBlueprint(_BlueprintBase):
    npc_id: str
    name: str
    role: str = ""
    description: str = ""
    room_id: str
    attitude: str = "neutral"
    trust: int = 50
    hp: int = 8
    max_hp: int = 8
    ac: int = 12
    zone: str = "mid"
    skills: dict[str, Any] = Field(default_factory=dict)
    secret: str = ""
    secret_keywords: list[str] = Field(default_factory=list)
    dialogue_hooks: list[str] = Field(default_factory=list)
    shop_items: list[ShopItemSpec] = Field(default_factory=list)
    is_shopkeeper: bool = False
    weapons: list[dict[str, Any]] = Field(default_factory=list)
    attack_bonus: int | None = None
    damage_dice: str | None = None
    damage_type: str | None = None
    armor: int = 0
    resistances: list[str] = Field(default_factory=list)
    vulnerabilities: list[str] = Field(default_factory=list)
    immunities: list[str] = Field(default_factory=list)


class CompanionSpec(_BlueprintBase):
    companion_id: str = "companion"
    name: str
    role: str = ""
    class_name: str | None = None
    level: int = 1
    class_resource_name: str | None = None
    class_resource: int = 0
    max_class_resource: int = 0
    personality: str = ""
    private_ho: str = ""
    secret_keywords: list[str] = Field(default_factory=list)
    attributes: dict[str, Any] = Field(default_factory=dict)
    skills: dict[str, Any] = Field(default_factory=dict)
    hp: int = 10
    max_hp: int = 10
    san: int | None = None
    max_san: int | None = None
    ac: int = 12
    armor: int = 0
    speed: int = 30
    trust: int = 50
    inventory: list[dict[str, Any]] = Field(default_factory=list)


class ClockSpec(_BlueprintBase):
    clock_id: str
    title: str
    max_ticks: int = Field(default=6, ge=1)
    start_ticks: int = Field(default=0, ge=0)
    description: str = ""
    on_full: str = "bad_end"


class OpeningMessage(_BlueprintBase):
    """One chat-style opening bubble (KP narration or companion line)."""

    role: Literal["kp", "companion"] = "kp"
    text: str
    speaker: str = ""


class EndingSpec(_BlueprintBase):
    ending_id: str
    kind: EndingKind
    title: str
    summary: str = ""
    require_flags: dict[str, Any] = Field(default_factory=dict)
    require_unlocked_clues: list[str] = Field(default_factory=list)
    require_clock_full: str | None = None
    hp_zero: bool = False
    san_zero: bool = False
    priority: int = 0


def _duplicates(values: list[str]) -> list[str]:
    seen: set[str] = set()
    dupes: list[str] = []
    for value in values:
        if value in seen and value not in dupes:
            dupes.append(value)
        seen.add(value)
    return dupes


class ModuleBlueprint(_BlueprintBase):
    """Complete structured module blueprint.

    Never expose this object's ``gm_truth`` / locked clues to the browser
    before a session ends.  The API layer is responsible for sanitisation.
    """

    id: str
    title: str
    ruleset: RulesetKind
    teaser: str = ""
    gm_truth: str = ""
    recommended_skills: list[str] = Field(default_factory=list)
    estimated_turns: int = 12
    start_room: str = ""
    opening_narration: str = ""
    opening_by_style: dict[str, list[OpeningMessage]] = Field(default_factory=dict)
    tone: str = ""
    rooms: list[RoomSpec] = Field(default_factory=list)
    clues: list[ClueSpec] = Field(default_factory=list)
    npcs: list[NPCBlueprint] = Field(default_factory=list)
    companion_template: CompanionSpec | None = None
    clocks: list[ClockSpec] = Field(default_factory=list)
    endings: list[EndingSpec] = Field(default_factory=list)
    fallback_storylets: list[dict[str, Any]] = Field(default_factory=list)
    core_clue_ids: list[str] = Field(default_factory=list)
    starting_inventory: list[dict[str, Any]] = Field(default_factory=list)
    start_minute: int = 1380

    @field_validator("ruleset", mode="before")
    @classmethod
    def _normalise_ruleset(cls, value: Any) -> Any:
        text = str(value or "").strip().lower()
        aliases = {
            "coc": "coc7e",
            "coc7": "coc7e",
            "coc7e": "coc7e",
            "dnd": "dnd5e",
            "d&d": "dnd5e",
            "dnd5": "dnd5e",
            "5e": "dnd5e",
            "dnd5e": "dnd5e",
        }
        return aliases.get(text, text)

    @field_validator("core_clue_ids")
    @classmethod
    def _dedupe_core_clues(cls, value: list[str]) -> list[str]:
        result: list[str] = []
        for clue_id in value:
            if clue_id and clue_id not in result:
                result.append(clue_id)
        return result

    @model_validator(mode="after")
    def _validate_references(self) -> ModuleBlueprint:
        problems: list[str] = []
        if not self.rooms:
            raise ValueError("blueprint requires at least one room")

        room_ids = [room.room_id for room in self.rooms]
        duplicate_rooms = _duplicates(room_ids)
        if duplicate_rooms:
            problems.append(f"duplicate room_id(s): {', '.join(duplicate_rooms)}")

        known_rooms = set(room_ids)
        if not self.start_room:
            problems.append("start_room is required")
        elif self.start_room not in known_rooms:
            problems.append(f"start_room '{self.start_room}' is not a defined room")

        for room in self.rooms:
            for exit_spec in room.exits:
                if exit_spec.to_room_id not in known_rooms:
                    problems.append(
                        f"room '{room.room_id}' exit points to unknown room "
                        f"'{exit_spec.to_room_id}'"
                    )
            object_ids = [obj.object_id for obj in room.objects]
            duplicate_objects = _duplicates(object_ids)
            if duplicate_objects:
                problems.append(
                    f"room '{room.room_id}' duplicate object_id(s): "
                    f"{', '.join(duplicate_objects)}"
                )

        clue_ids = [clue.clue_id for clue in self.clues]
        duplicate_clues = _duplicates(clue_ids)
        if duplicate_clues:
            problems.append(f"duplicate clue_id(s): {', '.join(duplicate_clues)}")
        known_clues = set(clue_ids)
        for clue in self.clues:
            if clue.room_id not in known_rooms:
                problems.append(
                    f"clue '{clue.clue_id}' references unknown room '{clue.room_id}'"
                )
            for prerequisite in clue.prerequisite_clue_ids:
                if prerequisite not in known_clues:
                    problems.append(
                        f"clue '{clue.clue_id}' has unknown prerequisite '{prerequisite}'"
                    )
        for room in self.rooms:
            for obj in room.objects:
                if obj.reveals_clue_id and obj.reveals_clue_id not in known_clues:
                    problems.append(
                        f"object '{obj.object_id}' reveals unknown clue "
                        f"'{obj.reveals_clue_id}'"
                    )

        npc_ids = [npc.npc_id for npc in self.npcs]
        duplicate_npcs = _duplicates(npc_ids)
        if duplicate_npcs:
            problems.append(f"duplicate npc_id(s): {', '.join(duplicate_npcs)}")
        for npc in self.npcs:
            if npc.room_id not in known_rooms:
                problems.append(
                    f"npc '{npc.npc_id}' references unknown room '{npc.room_id}'"
                )

        clock_ids = [clock.clock_id for clock in self.clocks]
        duplicate_clocks = _duplicates(clock_ids)
        if duplicate_clocks:
            problems.append(f"duplicate clock_id(s): {', '.join(duplicate_clocks)}")
        known_clocks = set(clock_ids)

        ending_ids = [ending.ending_id for ending in self.endings]
        duplicate_endings = _duplicates(ending_ids)
        if duplicate_endings:
            problems.append(f"duplicate ending_id(s): {', '.join(duplicate_endings)}")
        for ending in self.endings:
            for clue_id in ending.require_unlocked_clues:
                if clue_id not in known_clues:
                    problems.append(
                        f"ending '{ending.ending_id}' requires unknown clue '{clue_id}'"
                    )
            if ending.require_clock_full and ending.require_clock_full not in known_clocks:
                problems.append(
                    f"ending '{ending.ending_id}' requires unknown clock "
                    f"'{ending.require_clock_full}'"
                )

        for clue_id in self.core_clue_ids:
            if clue_id not in known_clues:
                problems.append(f"core_clue_ids references unknown clue '{clue_id}'")
        if self.companion_template is not None:
            template = self.companion_template
            if template.max_hp <= 0 or template.hp < 0:
                problems.append("companion_template has invalid hp values")

        if not (0 <= self.start_minute <= 1439):
            problems.append("start_minute must be within 0..1439")

        if problems:
            raise ValueError("; ".join(problems))

        # Mark declared core clues explicitly so consumers can rely on either
        # ``core_clue_ids`` or ``ClueSpec.is_core``.
        core_ids = set(self.core_clue_ids)
        for clue in self.clues:
            if clue.clue_id in core_ids and not clue.is_core:
                clue.is_core = True
        return self

    # -- Convenience lookups (small blueprints; no caches required) ----------
    @property
    def room_map(self) -> dict[str, RoomSpec]:
        return {room.room_id: room for room in self.rooms}

    @property
    def clue_map(self) -> dict[str, ClueSpec]:
        return {clue.clue_id: clue for clue in self.clues}

    @property
    def npc_map(self) -> dict[str, NPCBlueprint]:
        return {npc.npc_id: npc for npc in self.npcs}

    @property
    def ending_map(self) -> dict[str, EndingSpec]:
        return {ending.ending_id: ending for ending in self.endings}

    @property
    def clock_map(self) -> dict[str, ClockSpec]:
        return {clock.clock_id: clock for clock in self.clocks}

    def get_room(self, room_id: str) -> RoomSpec | None:
        return self.room_map.get(room_id)

    def get_clue(self, clue_id: str) -> ClueSpec | None:
        return self.clue_map.get(clue_id)

    def to_public_preview(self) -> dict[str, Any]:
        """Safe fields only; never includes truth, NPC secrets or clues."""
        return {
            "id": self.id,
            "title": self.title,
            "ruleset": self.ruleset,
            "teaser": self.teaser,
            "recommended_skills": list(self.recommended_skills),
            "estimated_turns": self.estimated_turns,
        }


def module_to_dict(module: Any) -> dict[str, Any]:
    """Normalise a ModuleBlueprint / Pydantic model / dict into a plain dict."""
    if module is None:
        return {}
    if isinstance(module, dict):
        return module
    dump = getattr(module, "model_dump", None)
    if callable(dump):
        try:
            return dump(mode="python")
        except TypeError:  # pragma: no cover - defensive for older models
            return dump()
    if hasattr(module, "__dict__"):
        return dict(vars(module))
    return {}
