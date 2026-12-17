"""Tiny pure-Python forward-chaining Datalog engine.

The engine is intentionally small, dependency-free and guaranteed to
terminate: every predicate has a finite domain supplied by base facts, tuples
are de-duplicated in per-predicate sets, and both the number of fixed-point
rounds and the total fact count are hard-capped.  A typical session snapshot
infers in well under 5 ms.

Canonical rules (SPEC_ARCHITECTURE §7.2):
    room_connected / door_locked are symmetric
    can_move(E, A, B) :- in_room(E, A), room_connected(A, B),
                         not door_locked(A, B, _)
    can_move(E, A, B) :- in_room(E, A), door_locked(A, B, K), has_item(E, K)
    witnessed(E, V)   :- in_room(E, R), entity_status(E, alive),
                         event_in_room(V, R)
    knows(E, F)       :- witnessed(E, F)
    knows(Y, F)       :- knows(X, F), told(X, Y, F),
                         entity_status(X, alive), entity_status(Y, alive)
    visible_npc(A, N) :- witnessed_npc(A, N), in_room(A, R), in_room(N, R),
                         entity_status(A, alive), not npc_hidden(N)
"""
from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Iterable
from typing import Any

from .predicates import (
    CAN_MOVE,
    CLUE_UNLOCKED,
    DOOR_LOCKED,
    ENTITY_STATUS,
    EVENT_IN_ROOM,
    HAS_ITEM,
    IN_ROOM,
    IS_NPC,
    KNOWS,
    NPC_EVENT,
    NPC_HIDDEN,
    NPC_REVEALED,
    ROOM_CONNECTED,
    TOLD,
    VISIBLE_NPC,
    WITNESSED,
    WITNESSED_NPC,
    Fact,
    normalize_fact,
)

__all__ = ["DatalogEngine", "build_facts", "derive_visible_npcs", "derive_knows", "can_move"]


def _fact_label(value: Any) -> str:
    if isinstance(value, Fact):
        if len(value.args) == 1:
            return value.args[0]
        return "|".join(value.args)
    if isinstance(value, (tuple, list)):
        return "|".join(str(part) for part in value)
    return str(value)


class DatalogEngine:
    """In-memory fixed-point forward-chaining engine."""

    MAX_FACTS = 20_000
    MAX_ROUNDS = 64

    def __init__(
        self,
        facts: Iterable[Any] | dict[str, Any] | None = None,
        *,
        max_facts: int | None = None,
        max_rounds: int | None = None,
    ) -> None:
        self._facts: dict[str, set[tuple[str, ...]]] = defaultdict(set)
        self._fact_count = 0
        self._dirty = True
        self._truncated = False
        self.max_facts = int(max_facts or self.MAX_FACTS)
        self.max_rounds = int(max_rounds or self.MAX_ROUNDS)
        if facts:
            self.add_facts(facts)

    # ------------------------------------------------------------------
    # Mutation
    # ------------------------------------------------------------------
    def add_fact(self, fact: Any, *args: Any) -> bool:
        """Add one fact. Accepts a Fact, dict, sequence or predicate + args."""
        try:
            normalized = normalize_fact(fact, *args)
        except (TypeError, ValueError):
            return False
        return self._insert(normalized.predicate, normalized.args)

    def add_facts(self, facts: Any) -> int:
        """Add many facts; returns the number of genuinely new tuples."""
        if facts is None:
            return 0
        count = 0
        if isinstance(facts, dict) and "predicate" in facts:
            return int(self.add_fact(facts))
        if isinstance(facts, dict):
            for predicate, rows in facts.items():
                if isinstance(rows, (list, tuple, set)):
                    if rows and all(isinstance(row, (list, tuple)) for row in rows):
                        for row in rows:
                            count += int(self.add_fact(predicate, *row))
                    else:
                        count += int(self.add_fact(predicate, *rows))
                else:
                    count += int(self.add_fact(predicate, rows))
            return count
        try:
            iterator = iter(facts)
        except TypeError:
            return 0
        for item in iterator:
            if item is None:
                continue
            try:
                normalized = normalize_fact(item)
            except (TypeError, ValueError):
                continue
            count += int(self._insert(normalized.predicate, normalized.args))
        return count

    def _insert(self, predicate: str, args: tuple[str, ...]) -> bool:
        if not predicate:
            return False
        bucket = self._facts.get(predicate)
        if bucket is None:
            bucket = set()
            self._facts[predicate] = bucket
        if args in bucket:
            return False
        if self._fact_count >= self.max_facts:
            self._truncated = True
            return False
        bucket.add(args)
        self._fact_count += 1
        self._dirty = True
        return True

    # ------------------------------------------------------------------
    # Fixed-point inference
    # ------------------------------------------------------------------
    def infer(self) -> int:
        """Run rules to a fixed point; returns number of derived facts added."""
        if not self._dirty:
            return 0
        total_added = 0
        for _ in range(self.max_rounds):
            derived = self._derive_round()
            added = 0
            for predicate, args in derived:
                if self._insert(predicate, args):
                    added += 1
            total_added += added
            if added == 0 or self._truncated:
                break
        self._dirty = False
        return total_added

    def _derive_round(self) -> set[tuple[str, tuple[str, ...]]]:
        derived: set[tuple[str, tuple[str, ...]]] = set()
        facts = self._facts

        # -- Symmetric room adjacency and door locks ---------------------
        for args in facts.get(ROOM_CONNECTED, ()):
            if len(args) >= 2:
                derived.add((ROOM_CONNECTED, (args[1], args[0])))
        for args in facts.get(DOOR_LOCKED, ()):
            if len(args) >= 3:
                derived.add((DOOR_LOCKED, (args[1], args[0], args[2])))

        entities_by_room: dict[str, set[str]] = defaultdict(set)
        for args in facts.get(IN_ROOM, ()):
            if len(args) >= 2:
                entities_by_room[args[1]].add(args[0])

        alive = {
            args[0]
            for args in facts.get(ENTITY_STATUS, ())
            if len(args) >= 2 and args[1] == "alive"
        }
        items_by_entity: dict[str, set[str]] = defaultdict(set)
        for args in facts.get(HAS_ITEM, ()):
            if len(args) >= 2:
                items_by_entity[args[0]].add(args[1])

        locked_pairs: set[tuple[str, str]] = set()
        for args in facts.get(DOOR_LOCKED, ()):
            if len(args) >= 2:
                locked_pairs.add((args[0], args[1]))
                locked_pairs.add((args[1], args[0]))

        # -- can_move -----------------------------------------------------
        adjacency: dict[str, set[str]] = defaultdict(set)
        for args in facts.get(ROOM_CONNECTED, ()):
            if len(args) >= 2:
                adjacency[args[0]].add(args[1])
                adjacency[args[1]].add(args[0])
        for room_a, neighbours in adjacency.items():
            for room_b in neighbours:
                if (room_a, room_b) not in locked_pairs:
                    for entity in entities_by_room.get(room_a, ()):
                        derived.add((CAN_MOVE, (entity, room_a, room_b)))
        # Holding the matching key also opens a locked door.
        for args in facts.get(DOOR_LOCKED, ()):
            if len(args) < 3 or not args[2]:
                continue
            room_a, room_b, key = args[0], args[1], args[2]
            for entity in entities_by_room.get(room_a, ()):
                if key in items_by_entity.get(entity, ()):
                    derived.add((CAN_MOVE, (entity, room_a, room_b)))

        # -- Same-room witnessing of public events ------------------------
        for args in facts.get(EVENT_IN_ROOM, ()):
            if len(args) < 2:
                continue
            event, room = args[0], args[1]
            for entity in entities_by_room.get(room, ()):
                if entity in alive:
                    derived.add((WITNESSED, (entity, event)))

        # -- knows closure (witnessed + multi-hop told) -------------------
        knows: set[tuple[str, str]] = set()
        for args in facts.get(KNOWS, ()):
            if len(args) >= 2:
                knows.add((args[0], args[1]))
        for args in facts.get(WITNESSED, ()):
            if len(args) >= 2:
                knows.add((args[0], args[1]))

        told_index: dict[tuple[str, str], set[str]] = defaultdict(set)
        for args in facts.get(TOLD, ()):
            if len(args) >= 3:
                told_index[(args[0], args[2])].add(args[1])

        queue: deque[tuple[str, str]] = deque(knows)
        visited: set[tuple[str, str]] = set(knows)
        while queue:
            speaker, fact_id = queue.popleft()
            if speaker not in alive:
                continue
            for listener in told_index.get((speaker, fact_id), ()):
                pair = (listener, fact_id)
                if pair in visited or listener not in alive:
                    continue
                visited.add(pair)
                knows.add(pair)
                queue.append(pair)
        for entity, fact_id in knows:
            derived.add((KNOWS, (entity, fact_id)))

        # -- NPC visibility -------------------------------------------------
        # An NPC is visible to an actor only when it has been formally
        # revealed/witnessed AND is in the same room.  Merely having
        # room_id == actor's room (e.g. the server silently moved an
        # unperformed NPC in) must NEVER make it visible.
        hidden_npcs = {args[0] for args in facts.get(NPC_HIDDEN, ()) if args}
        npc_entities = {args[0] for args in facts.get(IS_NPC, ()) if args}
        npc_entities.update(
            args[0] for args in facts.get(NPC_REVEALED, ()) if args
        )
        npc_entities.update(
            args[0] for args in facts.get(NPC_HIDDEN, ()) if args
        )
        actor_rooms: dict[str, set[str]] = defaultdict(set)
        entity_rooms: dict[str, set[str]] = defaultdict(set)
        for args in facts.get(IN_ROOM, ()):
            if len(args) >= 2:
                actor_rooms[args[0]].add(args[1])
                entity_rooms[args[0]].add(args[1])
        witnessed_pairs: set[tuple[str, str]] = set()
        for args in facts.get(WITNESSED, ()):
            if len(args) >= 2:
                witnessed_pairs.add((args[0], args[1]))
        for fact_type, fact_args in derived:
            if fact_type == WITNESSED and len(fact_args) >= 2:
                witnessed_pairs.add((fact_args[0], fact_args[1]))
        npc_events: dict[str, set[str]] = defaultdict(set)
        for args in facts.get(NPC_EVENT, ()):
            if len(args) >= 2:
                npc_entities.add(args[1])
                npc_events[args[0]].add(args[1])
        witnessed_npcs: set[tuple[str, str]] = set()
        for actor, fact_id in witnessed_pairs:
            if actor in hidden_npcs:
                continue
            if fact_id in npc_entities and fact_id not in hidden_npcs:
                witnessed_npcs.add((actor, fact_id))
            for npc_id in npc_events.get(fact_id, ()):
                if npc_id not in hidden_npcs:
                    witnessed_npcs.add((actor, npc_id))
        # Start-room residents / revealed_npcs / explicit reveal: any alive
        # actor sharing the same room sees the revealed NPC.
        revealed = {args[0] for args in facts.get(NPC_REVEALED, ()) if args}
        for npc_id in revealed:
            if npc_id in hidden_npcs:
                continue
            npc_rooms = entity_rooms.get(npc_id, set())
            if not npc_rooms:
                continue
            for actor in alive:
                if actor in hidden_npcs:
                    continue
                if actor_rooms.get(actor, set()) & npc_rooms:
                    witnessed_npcs.add((actor, npc_id))
        # NPC_HIDDEN is an absolute blocker (hidden=True never becomes visible).
        for actor, npc_id in witnessed_npcs:
            if npc_id in hidden_npcs:
                continue
            derived.add((WITNESSED_NPC, (actor, npc_id)))
            if (
                actor in alive
                and npc_id in npc_entities
                and actor_rooms.get(actor, set()) & entity_rooms.get(npc_id, set())
            ):
                derived.add((VISIBLE_NPC, (actor, npc_id)))

        return derived

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------
    def holds(self, predicate: Any, *args: Any) -> bool:
        """True if the (fully or partially instantiated) fact is entailed."""
        if isinstance(predicate, Fact):
            self.infer()
            return predicate.args in self._facts.get(predicate.predicate, ())
        self.infer()
        name = str(predicate)
        if not args:
            return bool(self._facts.get(name))
        if all(arg is not None for arg in args):
            return tuple(str(arg) for arg in args) in self._facts.get(name, ())
        return bool(self.query(name, *args))

    def query(self, predicate: Any = None, *pattern: Any) -> list[Fact]:
        """Return matching facts. ``None`` entries in the pattern are wildcards."""
        self.infer()
        if isinstance(predicate, Fact):
            found = predicate.args in self._facts.get(predicate.predicate, ())
            return [predicate] if found else []
        if predicate is None:
            results = [
                Fact(name, args)
                for name in sorted(self._facts)
                for args in self._facts[name]
            ]
            return sorted(results, key=lambda fact: (fact.predicate, fact.args))
        name = str(predicate)
        wanted = tuple(None if arg is None else str(arg) for arg in pattern)
        results: list[Fact] = []
        for args in self._facts.get(name, ()):
            if len(wanted) > len(args):
                continue
            if all(value is None or args[index] == value for index, value in enumerate(wanted)):
                results.append(Fact(name, args))
        return sorted(results, key=lambda fact: fact.args)

    def knows(self, entity_id: str, fact: Any = None) -> bool | set[str]:
        """``knows(entity)`` -> set of fact ids; ``knows(entity, fact)`` -> bool."""
        self.infer()
        entity = str(entity_id)
        pairs = self._facts.get(KNOWS, ())
        if fact is None:
            return {args[1] for args in pairs if args[0] == entity}
        return (entity, _fact_label(fact)) in pairs

    def knows_pairs(self) -> set[tuple[str, str]]:
        self.infer()
        return {(args[0], args[1]) for args in self._facts.get(KNOWS, ())}

    def visible_npcs(self, actor_id: str = "player") -> list[str]:
        """Return sorted NPC ids visible to ``actor_id`` in its current room."""
        self.infer()
        actor = str(actor_id)
        return sorted(
            {
                args[1]
                for args in self._facts.get(VISIBLE_NPC, ())
                if len(args) >= 2 and args[0] == actor
            }
        )

    def witnessed_npcs(self, actor_id: str = "player") -> list[str]:
        """Return sorted NPC ids formally witnessed by ``actor_id``."""
        self.infer()
        actor = str(actor_id)
        return sorted(
            {
                args[1]
                for args in self._facts.get(WITNESSED_NPC, ())
                if len(args) >= 2 and args[0] == actor
            }
        )

    def facts_of(self, predicate: str) -> list[Fact]:
        return self.query(predicate)

    @property
    def truncated(self) -> bool:
        return self._truncated

    def __len__(self) -> int:
        return self._fact_count

    def __contains__(self, fact: Any) -> bool:
        try:
            normalized = normalize_fact(fact)
        except (TypeError, ValueError):
            return False
        return normalized.args in self._facts.get(normalized.predicate, ())

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"DatalogEngine(facts={self._fact_count}, predicates={len(self._facts)})"


# ---------------------------------------------------------------------------
# State / module adapters (accept SessionState or plain dicts)
# ---------------------------------------------------------------------------
def _to_dict(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        try:
            return dump(mode="python")
        except TypeError:  # pragma: no cover - defensive
            return dump()
    if hasattr(value, "__dict__"):
        return dict(vars(value))
    return {}


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        value = obj.get(key, default)
        return default if value is None else value
    value = getattr(obj, key, default)
    return default if value is None else value


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def _items_for(entity: dict[str, Any]) -> list[str]:
    """Return every item id/name carried by a serialized entity."""
    found: list[str] = []
    for record in _as_list(entity.get("inventory")):
        if isinstance(record, str):
            if record:
                found.append(record)
            continue
        data = _to_dict(record)
        item_id = data.get("item_id") or data.get("id")
        name = data.get("name")
        for candidate in (item_id, name):
            if candidate and str(candidate) not in found:
                found.append(str(candidate))
    return found


def _unlocked_door_tokens(state: dict[str, Any]) -> set[str]:
    tokens: list[Any] = []
    flags = _to_dict(state.get("flags"))
    for key in ("unlocked_doors", "doors_unlocked", "opened_doors"):
        tokens.extend(_as_list(state.get(key)))
        tokens.extend(_as_list(flags.get(key)))
    normalized: set[str] = set()
    for token in tokens:
        if isinstance(token, dict):
            data = _to_dict(token)
            room_a = data.get("room_a") or data.get("a") or data.get("from_room_id")
            room_b = data.get("room_b") or data.get("b") or data.get("to_room_id")
            if room_a and room_b:
                normalized.add(f"{room_a}|{room_b}")
                normalized.add(f"{room_b}|{room_a}")
            for key in ("key_item_id", "door_id", "token"):
                if data.get(key):
                    normalized.add(str(data[key]))
        elif token is not None:
            normalized.add(str(token))
    return normalized


def _door_is_open(state: dict[str, Any], room_a: str, room_b: str, exit_spec: dict[str, Any]) -> bool:
    tokens = _unlocked_door_tokens(state)
    if not tokens:
        return False
    for raw in tokens:
        cleaned = str(raw).strip()
        variants = {
            raw,
            cleaned,
            cleaned.replace("->", "|").replace("::", "|").replace(":", "|").replace("/", "|").replace(">", "|"),
        }
        for variant in variants:
            parts = [part for part in str(variant).split("|") if part]
            if len(parts) >= 2 and {parts[0], parts[-1]} == {room_a, room_b}:
                return True
        key_item = exit_spec.get("lock_key_item_id")
        if key_item and cleaned == str(key_item):
            return True
        if cleaned == str(exit_spec.get("to_room_id") or ""):
            return True
    return False


def _normalize_exit_spec(raw: Any) -> dict[str, Any]:
    """Normalize a static/dynamic exit declaration into canonical fields."""
    if isinstance(raw, str):
        return {"to_room_id": raw.strip(), "locked": False}
    if isinstance(raw, (list, tuple)):
        target = raw[0] if raw else ""
        spec: dict[str, Any] = {"to_room_id": str(target or "").strip()}
        if len(raw) > 1:
            spec["locked"] = bool(raw[1])
        return spec
    data = dict(_to_dict(raw))
    target = (
        data.get("to_room_id")
        or data.get("target_room_id")
        or data.get("room_id")
        or data.get("to")
        or data.get("target")
        or ""
    )
    data["to_room_id"] = str(target or "").strip()
    if "locked" not in data:
        data["locked"] = bool(data.get("is_locked") or data.get("door_locked") or False)
    if not data.get("lock_key_item_id"):
        key = data.get("key_item_id") or data.get("key") or data.get("lock_key")
        if key:
            data["lock_key_item_id"] = str(key)
    return data


def _iter_connection_specs(raw: Any) -> Iterable[dict[str, Any]]:
    """Yield exit specs from ``exits``/``connected_rooms``/``connections`` shapes."""
    if raw is None:
        return
    if isinstance(raw, dict):
        if any(
            key in raw
            for key in (
                "to_room_id", "target_room_id", "room_id", "to", "target",
                "locked", "is_locked", "door_locked", "lock_key_item_id",
                "key_item_id", "key", "name", "exits",
            )
        ):
            if "exits" in raw and len([k for k in raw if k == "exits"]) == 1:
                yield from _iter_connection_specs(raw.get("exits"))
                return
            yield _normalize_exit_spec(raw)
            return
        for target, value in raw.items():
            if isinstance(value, dict):
                spec = dict(value)
                spec.setdefault("to_room_id", target)
                yield _normalize_exit_spec(spec)
            elif isinstance(value, bool):
                yield {"to_room_id": str(target), "locked": value}
            else:
                yield {"to_room_id": str(value if value is not None else target)}
        return
    if isinstance(raw, (str, int)):
        yield _normalize_exit_spec(str(raw))
        return
    if isinstance(raw, (list, tuple)):
        if len(raw) == 2 and isinstance(raw[0], (str, int)) and isinstance(raw[1], bool):
            yield {"to_room_id": str(raw[0]), "locked": bool(raw[1])}
            return
        for item in raw:
            yield from _iter_connection_specs(item)


def _add_room_edge(
    engine: DatalogEngine, state_data: dict[str, Any], room_a: str, raw_exit: Any
) -> None:
    """Add symmetric adjacency and (when relevant) door-lock facts."""
    source = str(room_a or "").strip()
    if not source:
        return
    for spec in _iter_connection_specs(raw_exit):
        target = str(spec.get("to_room_id") or "").strip()
        if not target or target == source:
            continue
        engine.add_fact(ROOM_CONNECTED, source, target)
        engine.add_fact(ROOM_CONNECTED, target, source)
        if bool(spec.get("locked")) and not _door_is_open(state_data, source, target, spec):
            key = spec.get("lock_key_item_id") or spec.get("key_item_id") or spec.get("key")
            if key is None or str(key) == "":
                dc = spec.get("lock_dc")
                key = str(dc) if dc is not None and str(dc) != "" else "locked"
            engine.add_fact(DOOR_LOCKED, source, target, str(key))
            engine.add_fact(DOOR_LOCKED, target, source, str(key))


def _dynamic_room_entries(value: Any) -> list[tuple[str, dict[str, Any]]]:
    """Return ``(room_id, room_dict)`` pairs from dynamic_rooms shapes."""
    if value is None:
        return []
    entries: list[tuple[str, dict[str, Any]]] = []
    if isinstance(value, dict):
        if "room_id" in value or any(
            key in value for key in ("exits", "connected_rooms", "connections")
        ) and not any(isinstance(item, dict) for item in value.values()):
            room_id = str(value.get("room_id") or value.get("id") or "").strip()
            if room_id:
                entries.append((room_id, dict(value)))
            return entries
        for key, raw in value.items():
            if isinstance(raw, dict):
                data = dict(raw)
            elif isinstance(raw, str):
                data = {"name": raw}
            else:
                data = _to_dict(raw)
            room_id = str(data.get("room_id") or data.get("id") or key or "").strip()
            if room_id:
                entries.append((room_id, data))
        return entries
    for raw in _as_list(value):
        data = dict(raw) if isinstance(raw, dict) else _to_dict(raw)
        room_id = str(data.get("room_id") or data.get("id") or "").strip()
        if room_id:
            entries.append((room_id, data))
    return entries


def _add_world_record(engine: DatalogEngine, record: Any) -> None:
    data = _to_dict(record)
    predicate = str(data.get("predicate") or "")
    if not predicate:
        return
    subject = data.get("subject_id") or data.get("subject") or data.get("entity_id")
    obj = data.get("object_val") or data.get("object") or data.get("value")
    meta = _to_dict(data.get("meta_json") or data.get("meta"))
    if predicate in (KNOWS, "knows_fact"):
        event = meta.get("fact_id") or meta.get("event_id") or obj or subject
        if subject and event:
            engine.add_fact(KNOWS, subject, event)
    elif predicate == TOLD:
        speaker = meta.get("speaker_id") or subject
        listener = meta.get("listener_id") or obj
        fact = meta.get("fact_id") or data.get("fact_id")
        if speaker and listener and fact:
            engine.add_fact(TOLD, speaker, listener, fact)
    elif predicate == WITNESSED:
        event = meta.get("event_id") or meta.get("fact_id") or obj
        if subject and event:
            engine.add_fact(WITNESSED, subject, event)
    elif predicate == CLUE_UNLOCKED:
        clue = obj or subject
        if clue:
            engine.add_fact(CLUE_UNLOCKED, clue)
    elif predicate == DOOR_LOCKED:
        key = meta.get("key_item_id") or meta.get("key_or_dc") or "locked"
        if subject and obj:
            engine.add_fact(DOOR_LOCKED, subject, obj, key)
    elif predicate in (ROOM_CONNECTED, IN_ROOM, ENTITY_STATUS, HAS_ITEM):
        if subject and obj:
            engine.add_fact(predicate, subject, obj)


def _event_payload(event: dict[str, Any]) -> dict[str, Any]:
    payload = event.get("payload_json", event.get("payload"))
    if isinstance(payload, str):
        import json

        try:
            payload = json.loads(payload)
        except (TypeError, ValueError):
            payload = {}
    return _to_dict(payload)


def _parse_witness_ids(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        import json

        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return [value] if value else []
    return [str(item) for item in _as_list(value) if item is not None]


def _state_flags(state: dict[str, Any]) -> dict[str, Any]:
    return _to_dict(state.get("flags"))


def build_facts(state: Any, module: Any = None, events: Any = None) -> set[Fact]:
    """Materialise all canonical base facts for the current world state.

    ``state`` may be a ``SessionState`` or a plain dict; ``module`` may be a
    ``ModuleBlueprint`` or a plain dict.  Events are normalized as
    ``turn_events`` rows (``event_id``, ``visibility``, ``location_id``,
    ``witness_ids_json``, ``payload_json``, ...).
    """
    state_data = _to_dict(state)
    module_data = _to_dict(module)
    engine = DatalogEngine()
    flags = _state_flags(state_data)

    # -- Static world topology + door locks --------------------------------
    for room in _as_list(module_data.get("rooms")):
        room_data = _to_dict(room)
        room_id = str(_get(room_data, "room_id", "") or "")
        if not room_id:
            continue
        for exit_raw in _as_list(_get(room_data, "exits")):
            _add_room_edge(engine, state_data, room_id, exit_raw)
        for field in ("connected_rooms", "connections"):
            if _get(room_data, field) is not None:
                _add_room_edge(engine, state_data, room_id, _get(room_data, field))

    # -- Dynamic open-world rooms + locks ----------------------------------
    dynamic_rooms_raw = state_data.get("dynamic_rooms")
    if dynamic_rooms_raw is None:
        dynamic_rooms_raw = flags.get("dynamic_rooms")
    for dyn_key, dyn_data in _dynamic_room_entries(dynamic_rooms_raw):
        room_id = str(dyn_data.get("room_id") or dyn_data.get("id") or dyn_key or "").strip()
        if not room_id:
            continue
        for exit_raw in _as_list(dyn_data.get("exits")):
            _add_room_edge(engine, state_data, room_id, exit_raw)
        for field in ("connected_rooms", "connections"):
            if dyn_data.get(field) is not None:
                _add_room_edge(engine, state_data, room_id, dyn_data.get(field))

    # -- Static <-> dynamic location links (state.flags.dynamic_room_links) -
    links_raw = flags.get("dynamic_room_links")
    if links_raw is None:
        links_raw = state_data.get("dynamic_room_links")
    if isinstance(links_raw, dict):
        for static_room, raw_links in links_raw.items():
            room_key = str(static_room or "").strip()
            if not room_key:
                continue
            if isinstance(raw_links, dict) and any(
                key in raw_links
                for key in (
                    "to_room_id", "target_room_id", "room_id", "to", "target",
                    "locked", "name", "lock_key_item_id", "key_item_id", "key",
                )
            ):
                _add_room_edge(engine, state_data, room_key, raw_links)
                continue
            for raw in _as_list(raw_links):
                _add_room_edge(engine, state_data, room_key, raw)
    elif isinstance(links_raw, (list, tuple)):
        for raw in links_raw:
            if isinstance(raw, dict):
                data = dict(raw)
                source = (
                    data.get("from_room_id")
                    or data.get("room_id")
                    or data.get("room_a")
                    or data.get("static_room")
                    or data.get("from")
                )
                target = data.get("to_room_id") or data.get("target_room_id")
                if source and target:
                    data["to_room_id"] = target
                    _add_room_edge(engine, state_data, str(source), data)
            else:
                for spec in _iter_connection_specs(raw):
                    source = (
                        spec.get("from_room_id")
                        or spec.get("room_id")
                        or spec.get("room_a")
                        or spec.get("from")
                    )
                    target = spec.get("to_room_id") or spec.get("target_room_id")
                    if source and target:
                        _add_room_edge(
                            engine,
                            state_data,
                            str(source),
                            {**spec, "to_room_id": target},
                        )

    # -- Player ------------------------------------------------------------
    player = _to_dict(state_data.get("player"))
    if player:
        actor_id = str(player.get("actor_id") or "player")
        player_ids = {actor_id, "player"}
        room = str(
            state_data.get("current_room_id")
            or player.get("room_id")
            or player.get("room")
            or module_data.get("start_room")
            or ""
        )
        status = str(player.get("status") or "alive")
        for alias in player_ids:
            if alias and room:
                engine.add_fact(IN_ROOM, alias, room)
            engine.add_fact(ENTITY_STATUS, alias, status)
            for item_id in _items_for(player):
                engine.add_fact(HAS_ITEM, alias, item_id)

    # -- Companion ---------------------------------------------------------
    companion = _to_dict(state_data.get("companion"))
    if companion:
        actor_id = str(companion.get("actor_id") or "companion")
        companion_ids = {actor_id, "companion"}
        if companion.get("companion_id"):
            companion_ids.add(str(companion["companion_id"]))
        room = str(
            companion.get("room_id")
            or companion.get("room")
            or state_data.get("current_room_id")
            or ""
        )
        status = str(companion.get("status") or "alive")
        for alias in companion_ids:
            if alias and room:
                engine.add_fact(IN_ROOM, alias, room)
            engine.add_fact(ENTITY_STATUS, alias, status)
            for item_id in _items_for(companion):
                engine.add_fact(HAS_ITEM, alias, item_id)

    # -- NPCs (built-in + dynamically registered GM NPCs) ------------------
    npcs = state_data.get("npcs") or {}
    npc_rows: list[tuple[str | None, Any]] = []
    if isinstance(npcs, dict):
        npc_rows = [(str(key), value) for key, value in npcs.items()]
    else:
        npc_rows = [(None, value) for value in _as_list(npcs)]
    npc_inv_store = _to_dict(flags.get("npc_inventories"))
    if not npc_inv_store:
        npc_inv_store = _to_dict(state_data.get("npc_inventories"))
    start_room = str(module_data.get("start_room") or "")
    npc_aliases: dict[str, str] = {}
    known_npc_ids: set[str] = set()
    npc_hidden_ids: set[str] = set()
    npc_no_auto_reveal: set[str] = set()
    state_npc_tokens: set[str] = set()

    def _register_npc_alias(value: Any, npc_id: str) -> None:
        text = str(value or "").strip()
        if text:
            npc_aliases.setdefault(text.casefold(), npc_id)

    def _npc_reveal_fields(data: dict[str, Any]) -> tuple[bool, bool, bool]:
        """Return (hidden, revealed_false, revealed_true) for an NPC dict."""
        hidden = data.get("hidden") is True
        raw = data.get("revealed", None)
        return hidden, raw is False, raw is True

    for key, npc_raw in npc_rows:
        npc = _to_dict(npc_raw)
        npc_id = str(npc.get("npc_id") or npc.get("actor_id") or key or "")
        if not npc_id:
            continue
        known_npc_ids.add(npc_id)
        hidden, reveal_false, reveal_true = _npc_reveal_fields(npc)
        if hidden or reveal_false:
            npc_hidden_ids.add(npc_id)
        if reveal_false:
            npc_no_auto_reveal.add(npc_id)
        npc_ids = {npc_id, str(npc.get("actor_id") or npc_id)}
        if key:
            npc_ids.add(key)
        for alias in _as_list(npc.get("aliases")) + _as_list(npc.get("alias")):
            if alias:
                npc_ids.add(str(alias))
        for alias in npc_ids:
            _register_npc_alias(alias, npc_id)
            state_npc_tokens.add(alias.casefold())
        if npc.get("name"):
            _register_npc_alias(npc.get("name"), npc_id)
            state_npc_tokens.add(str(npc.get("name")).casefold())
        room = str(
            npc.get("room_id")
            or npc.get("room")
            or npc.get("location_id")
            or npc.get("location")
            or ""
        )
        status = str(npc.get("status") or "alive")
        npc_items = list(_items_for(npc))
        if npc_inv_store:
            for candidate in (
                npc_id,
                key or "",
                str(npc.get("actor_id") or ""),
                str(npc.get("name") or ""),
                *sorted(npc_ids),
            ):
                if candidate and candidate in npc_inv_store:
                    extra_inv = npc_inv_store[candidate]
                    npc_items.extend(_items_for({"inventory": extra_inv}))
                    break
        engine.add_fact(IS_NPC, npc_id)
        if hidden or reveal_false:
            engine.add_fact(NPC_HIDDEN, npc_id)
        elif reveal_true:
            engine.add_fact(NPC_REVEALED, npc_id)
        for alias in npc_ids:
            if alias and room:
                engine.add_fact(IN_ROOM, alias, room)
            engine.add_fact(ENTITY_STATUS, alias, status)
            for item_id in npc_items:
                engine.add_fact(HAS_ITEM, alias, item_id)

    # Materialize module-blueprint NPCs that are not in state.npcs yet and
    # collect their aliases (used to detect public narration appearances).
    module_start_npc_ids: list[str] = []
    for raw_npc in _as_list(module_data.get("npcs")):
        spec = _to_dict(raw_npc)
        mid = str(spec.get("npc_id") or spec.get("actor_id") or "")
        if not mid:
            continue
        known_npc_ids.add(mid)
        hidden, reveal_false, reveal_true = _npc_reveal_fields(spec)
        if hidden or reveal_false:
            npc_hidden_ids.add(mid)
            engine.add_fact(NPC_HIDDEN, mid)
        if reveal_false:
            npc_no_auto_reveal.add(mid)
        if reveal_true and not hidden:
            engine.add_fact(NPC_REVEALED, mid)
        spec_tokens = {
            str(v).strip()
            for v in (
                mid,
                spec.get("actor_id"),
                spec.get("name"),
                *_as_list(spec.get("aliases")),
                *_as_list(spec.get("alias")),
            )
            if v is not None and str(v).strip()
        }
        for token in spec_tokens:
            _register_npc_alias(token, mid)
        spec_room = str(
            spec.get("room_id")
            or spec.get("room")
            or spec.get("location_id")
            or ""
        )
        if spec_room and spec_room == start_room:
            module_start_npc_ids.append(mid)
        if any(token.casefold() in state_npc_tokens for token in spec_tokens):
            continue
        status = str(spec.get("status") or "alive")
        engine.add_fact(IS_NPC, mid)
        if spec_room:
            engine.add_fact(IN_ROOM, mid, spec_room)
        engine.add_fact(ENTITY_STATUS, mid, status)
        for item_id in _items_for(spec):
            engine.add_fact(HAS_ITEM, mid, item_id)
        for alias in spec_tokens:
            if alias != mid and spec_room:
                engine.add_fact(IN_ROOM, alias, spec_room)

    # Starting-room public resident NPCs are visible by default (unless the
    # NPC is explicitly hidden=True or revealed=False).
    for mid in module_start_npc_ids:
        if mid not in npc_hidden_ids and mid not in npc_no_auto_reveal:
            engine.add_fact(NPC_REVEALED, mid)

    def _resolve_npc_token(value: Any) -> str:
        text = str(value or "").strip()
        if not text:
            return ""
        folded = text.casefold()
        if folded in npc_aliases:
            return npc_aliases[folded]
        if folded in {nid.casefold() for nid in known_npc_ids}:
            for nid in known_npc_ids:
                if nid.casefold() == folded:
                    return nid
        for prefix in ("npc:", "npc_"):
            if folded.startswith(prefix):
                rest = folded[len(prefix):]
                if rest in npc_aliases:
                    return npc_aliases[rest]
        return ""

    # Explicit revealed_npcs set in state.flags (list/set/dict/string).
    revealed_raw = flags.get("revealed_npcs")
    if revealed_raw is None:
        revealed_raw = flags.get("revealed_npc_ids")
    reveal_tokens: list[Any] = []
    if isinstance(revealed_raw, dict):
        reveal_tokens.extend(k for k, v in revealed_raw.items() if v)
    elif isinstance(revealed_raw, str):
        reveal_tokens.extend(
            part.strip()
            for part in revealed_raw.replace("，", ",").split(",")
            if part.strip()
        )
    else:
        reveal_tokens.extend(_as_list(revealed_raw))
    for token in reveal_tokens:
        nid = _resolve_npc_token(token)
        if nid and nid not in npc_hidden_ids:
            engine.add_fact(NPC_REVEALED, nid)
    for nid in list(known_npc_ids):
        if nid in npc_hidden_ids:
            continue
        if flags.get(f"npc_revealed_{nid}") is True or flags.get(f"revealed_{nid}") is True:
            engine.add_fact(NPC_REVEALED, nid)

    # -- Clues -------------------------------------------------------------
    clue_entries: list[Any] = list(_as_list(state_data.get("discovered_clues")))
    for key in ("unlocked_clues", "discovered_clues", "clue_unlocked"):
        clue_entries.extend(_as_list(flags.get(key)))
    player_actor_id = str(player.get("actor_id") or "player") if player else "player"
    player_alive = str(player.get("status") or "alive") == "alive" if player else True
    for entry in clue_entries:
        clue_id = entry if isinstance(entry, str) else _get(_to_dict(entry), "clue_id")
        if clue_id:
            engine.add_fact(CLUE_UNLOCKED, str(clue_id))
            if player_alive:
                engine.add_fact(KNOWS, "player", str(clue_id))
                if player_actor_id != "player":
                    engine.add_fact(KNOWS, player_actor_id, str(clue_id))

    # -- Entity name -> canonical id resolver for told_facts / events ------
    name_to_id: dict[str, str] = {}
    if player and player.get("name"):
        name_to_id[str(player["name"]).strip().casefold()] = "player"
    if companion:
        comp_canonical = str(companion.get("actor_id") or "companion")
        if companion.get("name"):
            name_to_id[str(companion["name"]).strip().casefold()] = comp_canonical
        if companion.get("companion_id"):
            name_to_id[str(companion["companion_id"]).strip().casefold()] = comp_canonical
        for alias in _as_list(companion.get("aliases")):
            if alias:
                name_to_id[str(alias).strip().casefold()] = comp_canonical
    for key, npc_raw in npc_rows:
        npc_d = _to_dict(npc_raw)
        nid = str(npc_d.get("npc_id") or npc_d.get("actor_id") or key or "")
        if not nid:
            continue
        for alias in (
            npc_d.get("name"),
            nid,
            npc_d.get("actor_id"),
            key,
            *_as_list(npc_d.get("aliases")),
            *_as_list(npc_d.get("alias")),
        ):
            if alias:
                name_to_id[str(alias).strip().casefold()] = nid

    def _resolve_actor(raw_id: Any) -> str:
        text = str(raw_id or "").strip()
        if not text:
            return ""
        return name_to_id.get(text.casefold(), text)

    def _add_told_entry(entry: Any) -> None:
        if isinstance(entry, dict):
            data = _to_dict(entry)
            speaker = (
                data.get("speaker_id")
                or data.get("speaker")
                or data.get("from")
                or data.get("from_id")
                or data.get("actor_id")
            )
            listener = (
                data.get("listener_id")
                or data.get("listener")
                or data.get("to")
                or data.get("to_id")
                or data.get("npc_id")
                or data.get("target_id")
            )
            fact_id = (
                data.get("fact_id")
                or data.get("fact")
                or data.get("share_fact_id")
            )
        else:
            seq = _as_list(entry)
            speaker = seq[0] if seq else None
            listener = seq[1] if len(seq) > 1 else None
            fact_id = seq[2] if len(seq) > 2 else None
        sp = _resolve_actor(speaker)
        li = _resolve_actor(listener)
        if sp and li and fact_id:
            engine.add_fact(TOLD, sp, li, str(fact_id))

    # -- Optional active world-fact ledger carried in flags ----------------
    for key in ("facts", "world_facts", "active_facts"):
        for record in _as_list(flags.get(key)):
            _add_world_record(engine, record)
    for entry in _as_list(flags.get("witnessed")):
        if isinstance(entry, dict):
            data = _to_dict(entry)
            entity = data.get("entity_id") or data.get("entity")
            fact_id = data.get("fact_id") or data.get("event_id") or data.get("fact")
        else:
            entry = _as_list(entry)
            entity = entry[0] if entry else None
            fact_id = entry[1] if len(entry) > 1 else None
        if entity and fact_id:
            witnessed_actor = _resolve_actor(entity)
            engine.add_fact(WITNESSED, witnessed_actor, fact_id)
            npc_id = _resolve_npc_token(fact_id)
            if npc_id and npc_id not in npc_hidden_ids:
                engine.add_fact(WITNESSED, witnessed_actor, npc_id)
    for told_key in ("told", "told_facts"):
        for entry in _as_list(flags.get(told_key)):
            _add_told_entry(entry)
    for entry in _as_list(flags.get("known_facts")):
        if isinstance(entry, dict):
            data = _to_dict(entry)
            entity = data.get("entity_id") or data.get("entity")
            fact_id = data.get("fact_id") or data.get("fact")
        else:
            entry = _as_list(entry)
            entity = entry[0] if entry else None
            fact_id = entry[1] if len(entry) > 1 else None
        if entity and fact_id:
            engine.add_fact(KNOWS, entity, fact_id)

    # -- Turn events -------------------------------------------------------
    def _collect_npc_refs_into(target: set[str], value: Any) -> None:
        if value is None:
            return
        if isinstance(value, dict):
            for field in (
                "npc_id", "id", "actor_id", "target_npc_id",
                "seller_id", "name",
            ):
                if value.get(field) is not None:
                    _collect_npc_refs_into(target, value.get(field))
            return
        if isinstance(value, (list, tuple, set)):
            for item in value:
                _collect_npc_refs_into(target, item)
            return
        resolved = _resolve_npc_token(value)
        if resolved:
            target.add(resolved)

    for index, event_raw in enumerate(_as_list(events if events is not None else state_data.get("events"))):
        event = _to_dict(event_raw)
        event_id = str(
            event.get("event_id")
            or event.get("id")
            or event.get("turn_event_id")
            or f"event_{index}"
        )
        visibility = str(event.get("visibility") or "public").strip().lower()
        if visibility == "gm_only":
            continue
        room = str(
            event.get("location_id")
            or event.get("room_id")
            or event.get("location")
            or ""
        )
        witness_ids = _parse_witness_ids(
            event.get("witness_ids_json", event.get("witness_ids"))
        )
        actor_id = str(event.get("actor_id") or "")
        if visibility == "entity_only":
            if not witness_ids and actor_id:
                witness_ids = [actor_id]
        for witness_id in witness_ids:
            engine.add_fact(WITNESSED, _resolve_actor(witness_id), event_id)
        if visibility == "public" and room:
            engine.add_fact(EVENT_IN_ROOM, event_id, room)

        payload = _event_payload(event)
        state_delta = _to_dict(payload.get("state_delta"))
        event_type = str(event.get("event_type") or payload.get("event_type") or "")
        op_name = str(payload.get("op") or "")
        share_fact = (
            payload.get("share_fact_id")
            or event.get("share_fact_id")
            or state_delta.get("share_fact_id")
            or state_delta.get("shared_fact_id")
        )
        if not share_fact and (
            event_type in {"adjust_npc_relation", "told", "share_fact"}
            or op_name == "adjust_npc_relation"
        ):
            share_fact = (
                payload.get("fact_id")
                or state_delta.get("fact_id")
                or event.get("fact_id")
            )
        if share_fact:
            speaker = _resolve_actor(
                payload.get("speaker_id")
                or state_delta.get("from")
                or state_delta.get("speaker_id")
                or actor_id
                or payload.get("actor_id")
                or ""
            )
            listener = _resolve_actor(
                payload.get("listener_id")
                or payload.get("npc_id")
                or state_delta.get("to")
                or state_delta.get("listener_id")
                or state_delta.get("npc_id")
                or event.get("target_id")
                or ""
            )
            if speaker and listener:
                engine.add_fact(TOLD, speaker, listener, str(share_fact))
        for extra_told in _as_list(state_delta.get("told_facts")) + _as_list(
            state_delta.get("told")
        ):
            _add_told_entry(extra_told)
        if state_delta.get("told_fact"):
            _add_told_entry(state_delta.get("told_fact"))
        unlocked_clue = (
            payload.get("clue_id")
            or payload.get("unlock_clue_id")
            or payload.get("reveals_clue_id")
        )
        if unlocked_clue:
            engine.add_fact(CLUE_UNLOCKED, unlocked_clue)
            for witness_id in witness_ids:
                engine.add_fact(WITNESSED, _resolve_actor(witness_id), str(unlocked_clue))
        if event_type == "clue_unlocked" and not unlocked_clue and event.get("target_id"):
            engine.add_fact(CLUE_UNLOCKED, event.get("target_id"))
            for witness_id in witness_ids:
                engine.add_fact(
                    WITNESSED, _resolve_actor(witness_id), str(event.get("target_id"))
                )

        # NPC appearance/interaction facts: a public event only reveals an NPC
        # when it actually references/performs that NPC (explicit npc_id,
        # interaction target, or public narration naming them).
        npc_refs: set[str] = set()
        for field in ("npc_id", "target_npc_id", "seller_id"):
            _collect_npc_refs_into(npc_refs, payload.get(field))
            _collect_npc_refs_into(npc_refs, state_delta.get(field))
        for field in ("witnessed_npc_ids", "revealed_npcs", "npc_ids", "npcs"):
            _collect_npc_refs_into(npc_refs, payload.get(field))
        _collect_npc_refs_into(npc_refs, payload.get("npc"))
        npc_event_types = {
            "adjust_npc_relation", "npc_dialogue", "npc_interaction",
            "npc_appeared", "npc_revealed", "npc_entered", "npc_encounter",
            "witnessed_npc", "talk_npc", "interact_npc", "npc_speak",
            "npc_talk", "npc_action",
        }
        if event_type in npc_event_types or op_name in npc_event_types:
            _collect_npc_refs_into(npc_refs, event.get("actor_id"))
            _collect_npc_refs_into(npc_refs, event.get("target_id"))
            _collect_npc_refs_into(npc_refs, payload.get("actor_id"))
        if event_type == "narration":
            text_fields = ("narration", "text", "description")
        elif event_type in {
            "opening_message", "scene_description", "room_description",
            "npc_appearance", "npc_dialogue", "npc_speak",
        }:
            text_fields = ("text", "narration", "description", "public_speech")
        else:
            text_fields = ()
        appearance_text = " ".join(
            str(payload.get(field) or "")
            for field in text_fields
            if payload.get(field)
        ).casefold()
        if appearance_text:
            for alias_token, alias_npc_id in npc_aliases.items():
                if len(alias_token) >= 2 and alias_token in appearance_text:
                    npc_refs.add(alias_npc_id)
        for npc_id in npc_refs:
            if npc_id not in npc_hidden_ids:
                engine.add_fact(NPC_EVENT, event_id, npc_id)

    return {Fact(predicate, args) for predicate in engine._facts for args in engine._facts[predicate]}


def _build_engine(state: Any, module: Any, events: Any = None) -> DatalogEngine:
    engine = DatalogEngine()
    engine.add_facts(build_facts(state, module, events))
    engine.infer()
    return engine


def derive_knows(state: Any, module: Any = None, events: Any = None) -> set[tuple[str, str]]:
    """Return the full ``(entity_id, fact_id)`` knowledge relation."""
    return _build_engine(state, module, events).knows_pairs()


def derive_visible_npcs(
    state: Any,
    module: Any = None,
    events: Any = None,
    actor_id: str = "player",
) -> list[str]:
    """Return sorted NPC ids visible to ``actor_id`` via Datalog derivation."""
    return _build_engine(state, module, events).visible_npcs(str(actor_id))


def can_move(
    state: Any,
    module: Any,
    entity_id: str,
    from_room: str,
    to_room: str,
) -> bool:
    """Datalog-backed check that ``entity_id`` may traverse ``from -> to``."""
    start = str(from_room or "")
    destination = str(to_room or "")
    if not start or not destination:
        return False
    if start == destination:
        return True
    engine = _build_engine(state, module)
    if engine.holds(CAN_MOVE, str(entity_id), start, destination):
        return True
    # Some callers use a per-session custom player actor id while the rest of
    # the harness refers to "player"; try the canonical alias as a fallback.
    state_data = _to_dict(state)
    player = _to_dict(state_data.get("player"))
    if str(entity_id) == "player" and player.get("actor_id"):
        return bool(engine.holds(CAN_MOVE, str(player["actor_id"]), start, destination))
    if player.get("actor_id") and str(entity_id) == str(player.get("actor_id")):
        return bool(engine.holds(CAN_MOVE, "player", start, destination))
    return False
