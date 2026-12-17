"""Canonical world facts and the predicate registry for the verifier.

Facts are immutable ``(predicate, args...)`` tuples.  The canonical base
predicates are defined by SPEC_ARCHITECTURE §7.1; the derived predicates are
produced by the forward-chaining engine in ``datalog.py``.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

__all__ = [
    "Fact",
    "IN_ROOM",
    "ROOM_CONNECTED",
    "DOOR_LOCKED",
    "ENTITY_STATUS",
    "HAS_ITEM",
    "WITNESSED",
    "TOLD",
    "CLUE_UNLOCKED",
    "CAN_MOVE",
    "KNOWS",
    "EVENT_IN_ROOM",
    "NPC_REVEALED",
    "WITNESSED_NPC",
    "VISIBLE_NPC",
    "NPC_HIDDEN",
    "NPC_EVENT",
    "IS_NPC",
    "BASE_PREDICATES",
    "DERIVED_PREDICATES",
    "PREDICATE_ARITY",
    "PREDICATE_DESCRIPTIONS",
    "normalize_fact",
]

IN_ROOM = "in_room"
ROOM_CONNECTED = "room_connected"
DOOR_LOCKED = "door_locked"
ENTITY_STATUS = "entity_status"
HAS_ITEM = "has_item"
WITNESSED = "witnessed"
TOLD = "told"
CLUE_UNLOCKED = "clue_unlocked"
# Derived predicates.
CAN_MOVE = "can_move"
KNOWS = "knows"
# Internal event predicate: a public event happened in a room.
EVENT_IN_ROOM = "event_in_room"
# NPC visibility predicates: a player/companion can only see an NPC that has
# been formally revealed/witnessed (start-room resident, revealed_npcs, or a
# witnessed public appearance/interaction), never merely because room_id matches.
NPC_REVEALED = "npc_revealed"
WITNESSED_NPC = "witnessed_npc"
VISIBLE_NPC = "visible_npc"
# Internal helpers for NPC visibility derivation.
NPC_HIDDEN = "npc_hidden"
NPC_EVENT = "npc_event"
IS_NPC = "is_npc"

BASE_PREDICATES = (
    IN_ROOM,
    ROOM_CONNECTED,
    DOOR_LOCKED,
    ENTITY_STATUS,
    HAS_ITEM,
    WITNESSED,
    TOLD,
    CLUE_UNLOCKED,
)
DERIVED_PREDICATES = (CAN_MOVE, KNOWS, WITNESSED_NPC, VISIBLE_NPC)

PREDICATE_ARITY: dict[str, int | None] = {
    IN_ROOM: 2,
    ROOM_CONNECTED: 2,
    DOOR_LOCKED: 3,
    ENTITY_STATUS: 2,
    HAS_ITEM: 2,
    WITNESSED: 2,
    TOLD: 3,
    CLUE_UNLOCKED: 1,
    CAN_MOVE: 3,
    KNOWS: 2,
    EVENT_IN_ROOM: 2,
    NPC_REVEALED: 1,
    WITNESSED_NPC: 2,
    VISIBLE_NPC: 2,
    NPC_HIDDEN: 1,
    NPC_EVENT: 2,
    IS_NPC: 1,
}

PREDICATE_DESCRIPTIONS: dict[str, str] = {
    IN_ROOM: "entity_id, room_id - entity is physically located in the room",
    ROOM_CONNECTED: "room_a, room_b - symmetric room adjacency",
    DOOR_LOCKED: "room_a, room_b, key_or_dc - currently locked door/exit",
    ENTITY_STATUS: "entity_id, status - alive|dead|unconscious|fled|incapacitated",
    HAS_ITEM: "entity_id, item_id - entity carries the item",
    WITNESSED: "entity_id, event_or_fact - entity physically witnessed it",
    TOLD: "speaker_id, listener_id, fact - speaker explicitly shared the fact",
    CLUE_UNLOCKED: "clue_id - the clue is visible / no longer fog-of-war",
    CAN_MOVE: "entity_id, room_a, room_b - derived traversable movement",
    KNOWS: "entity_id, fact - derived epistemic knowledge",
    EVENT_IN_ROOM: "event_id, room_id - public event location (internal helper)",
    NPC_REVEALED: "npc_id - NPC has been formally revealed/witnessed",
    WITNESSED_NPC: "actor, npc_id - actor has formally witnessed this NPC",
    VISIBLE_NPC: "actor, npc_id - NPC is visible to actor in the same room",
    NPC_HIDDEN: "npc_id - NPC is marked hidden=True (never visible)",
    NPC_EVENT: "event_id, npc_id - event formally involves an NPC appearance/interaction",
    IS_NPC: "npc_id - entity is an NPC",
}


@dataclass(frozen=True, slots=True)
class Fact:
    """A single immutable Datalog fact."""

    predicate: str
    args: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        predicate = str(self.predicate or "")
        args = self.args
        if isinstance(args, str):  # tolerate Fact("predicate", "single-arg")
            args = (args,)
        elif not isinstance(args, tuple):
            args = tuple(args or ())
        object.__setattr__(self, "predicate", predicate)
        object.__setattr__(self, "args", tuple(str(arg) for arg in args))

    @classmethod
    def of(cls, predicate: str, *args: Any) -> Fact:
        return cls(str(predicate), tuple(str(arg) for arg in args))

    def key(self) -> tuple[str, tuple[str, ...]]:
        return (self.predicate, self.args)

    def as_dict(self) -> dict[str, Any]:
        return {"predicate": self.predicate, "args": list(self.args)}

    def __iter__(self):
        yield self.predicate
        yield from self.args

    def __str__(self) -> str:
        return f"{self.predicate}({', '.join(self.args)})"

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Fact({self.predicate!r}, {self.args!r})"


def normalize_fact(value: Any, *extra_args: Any) -> Fact:
    """Coerce a Fact / dict / (predicate, *args) tuple / predicate string."""
    if isinstance(value, Fact):
        if extra_args:
            return Fact(value.predicate, value.args + tuple(str(a) for a in extra_args))
        return value
    if isinstance(value, dict):
        predicate = value.get("predicate") or value.get("pred")
        if predicate is None:
            raise ValueError("fact dict requires a 'predicate' key")
        args = value.get("args")
        if args is None:
            tail = value.get("object_val", value.get("object"))
            subject = value.get("subject_id", value.get("subject"))
            args = [a for a in (subject, tail) if a is not None]
        if isinstance(args, str):
            args = (args,)
        return Fact(str(predicate), tuple(str(a) for a in (args or ())))
    if isinstance(value, (tuple, list)):
        if not value:
            raise ValueError("empty fact sequence")
        if extra_args:
            return Fact(str(value[0]), tuple(str(a) for a in value[1:]) + tuple(str(a) for a in extra_args))
        return Fact(str(value[0]), tuple(str(a) for a in value[1:]))
    return Fact(str(value), tuple(str(a) for a in extra_args))


def fact_stream(values: Iterable[Any] | None) -> Iterable[Fact]:
    """Yield normalized facts from an iterable, ignoring ``None`` entries."""
    if values is None:
        return
    for value in values:
        if value is None:
            continue
        try:
            yield normalize_fact(value)
        except (TypeError, ValueError):
            continue
