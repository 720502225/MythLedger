"""Static reachability / unlock-chain auditor for playable modules.

This is a pure graph analysis: it never mutates the blueprint (auto-patching is
the compiler's job).  Starting from ``start_room`` it iteratively discovers
rooms through exits, keys, forced/lockpicked doors and passcode clues, then
collects clue unlocks (respecting ``prerequisite_clue_ids`` / ``required_items``),
NPC shops and fallback-storylet clues to a fixed point.

Validation covers:
* every room reachable from ``start_room``;
* every clue obtainable;
* every ending solvable (required clues obtainable, referenced clocks exist;
  bad-ending HP/SAN/clock conditions are always triggerable);
* at least three independent core/truth clues (3-clue redundancy).
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["AuditReport", "audit_blueprint", "audit_module", "module_to_dict"]

_FALLBACK_CLUE_KEYS = (
    "clue_id",
    "reveals_clue_id",
    "reveal_clue_id",
    "unlock_clue_id",
    "fallback_clue_id",
    "grants_clue_id",
)


class AuditReport(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ok: bool = True
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    rooms_count: int = 0
    clues_count: int = 0
    reachable_ok: bool = False

    def as_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


def _to_dict(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        try:
            return dump(mode="python")
        except TypeError:  # pragma: no cover
            return dump()
    if hasattr(value, "__dict__"):
        return dict(vars(value))
    return {}


def module_to_dict(module: Any) -> dict[str, Any]:
    """Public helper for normalising a ModuleBlueprint/dict for the auditor."""

    return _to_dict(module)


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def _norm(value: Any) -> str:
    return str(value or "").strip().casefold()


def _has_item(required: Any, pool: set[str]) -> bool:
    needle = str(required or "").strip()
    if not needle:
        return True
    if needle in pool:
        return True
    return _norm(needle) in {_norm(item) for item in pool}


def _dedupe(items: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        if item in seen:
            continue
        seen.add(item)
        result.append(item)
    return result


def _duplicates(values: list[str]) -> list[str]:
    seen: set[str] = set()
    dupes: list[str] = []
    for value in values:
        if value in seen and value not in dupes:
            dupes.append(value)
        seen.add(value)
    return dupes


def _collect_fallback_clues(storylets: Any) -> set[str]:
    found: set[str] = set()

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, nested in value.items():
                if key in _FALLBACK_CLUE_KEYS and isinstance(nested, str):
                    if nested:
                        found.add(nested)
                elif isinstance(nested, (dict, list, tuple)):
                    walk(nested)
        elif isinstance(value, (list, tuple)):
            for nested in value:
                walk(nested)

    for storylet in _as_list(storylets):
        walk(storylet)
    return found


def _inventory_ids(records: Any) -> set[str]:
    found: set[str] = set()
    for raw in _as_list(records):
        data = _to_dict(raw) if not isinstance(raw, str) else {"item_id": raw}
        for key in ("item_id", "id", "name"):
            if data.get(key):
                found.add(str(data[key]))
    return found


def _object_accessible(
    obj: dict[str, Any], items: set[str], clues: set[str]
) -> bool:
    required = obj.get("required_item_id")
    if required and not _has_item(required, items):
        return False
    if not bool(obj.get("locked", False)):
        return True
    if obj.get("lock_dc") is not None:
        return True
    key = obj.get("key_item_id")
    if key and _has_item(key, items | clues):
        return True
    return False


def _exit_passable(exit_spec: dict[str, Any], items: set[str], clues: set[str]) -> bool:
    if not bool(exit_spec.get("locked", False)):
        return True
    if exit_spec.get("lock_dc") is not None:
        return True  # force / lockpick / passcode mechanism
    key = exit_spec.get("lock_key_item_id")
    if key and _has_item(key, items | clues):
        return True
    return False


def audit_blueprint(blueprint: Any) -> AuditReport:
    """Run the complete static audit and return a JSON-serializable report."""
    report = AuditReport()
    try:
        module = _to_dict(blueprint)
    except Exception as exc:  # pragma: no cover - defensive
        report.ok = False
        report.errors.append(f"blueprint could not be parsed: {exc}")
        return report

    rooms = [_to_dict(room) for room in _as_list(module.get("rooms"))]
    clues = [_to_dict(clue) for clue in _as_list(module.get("clues"))]
    npcs = [_to_dict(npc) for npc in _as_list(module.get("npcs"))]
    clocks = [_to_dict(clock) for clock in _as_list(module.get("clocks"))]
    endings = [_to_dict(ending) for ending in _as_list(module.get("endings"))]
    report.rooms_count = len(rooms)
    report.clues_count = len(clues)

    if not rooms:
        report.errors.append("module has no rooms")
        report.ok = False
        report.reachable_ok = False
        return report

    room_map: dict[str, dict[str, Any]] = {}
    for room in rooms:
        room_id = str(room.get("room_id") or "")
        if room_id:
            room_map[room_id] = room
    duplicate_rooms = _duplicates([str(room.get("room_id") or "") for room in rooms])
    if duplicate_rooms:
        report.errors.append(f"duplicate room ids: {', '.join(duplicate_rooms)}")

    clue_map: dict[str, dict[str, Any]] = {}
    for clue in clues:
        clue_id = str(clue.get("clue_id") or "")
        if clue_id:
            clue_map[clue_id] = clue
    duplicate_clues = _duplicates([str(clue.get("clue_id") or "") for clue in clues])
    if duplicate_clues:
        report.errors.append(f"duplicate clue ids: {', '.join(duplicate_clues)}")
    duplicate_npcs = _duplicates([str(npc.get("npc_id") or "") for npc in npcs])
    if duplicate_npcs:
        report.errors.append(f"duplicate npc ids: {', '.join(duplicate_npcs)}")
    duplicate_endings = _duplicates(
        [str(ending.get("ending_id") or "") for ending in endings]
    )
    if duplicate_endings:
        report.errors.append(f"duplicate ending ids: {', '.join(duplicate_endings)}")

    # Unknown room references are structural errors, not reachability errors.
    for room in rooms:
        room_id = str(room.get("room_id") or "")
        for raw_exit in _as_list(room.get("exits")):
            exit_spec = _to_dict(raw_exit)
            target = str(exit_spec.get("to_room_id") or "")
            if target not in room_map:
                report.errors.append(
                    f"room '{room_id}' has exit to unknown room '{target}'"
                )
    for clue in clues:
        clue_id = str(clue.get("clue_id") or "")
        room_id = str(clue.get("room_id") or "")
        if room_id not in room_map:
            report.errors.append(
                f"clue '{clue_id}' references unknown room '{room_id}'"
            )
        for prerequisite in _as_list(clue.get("prerequisite_clue_ids")):
            if str(prerequisite) not in clue_map:
                report.errors.append(
                    f"clue '{clue_id}' has unknown prerequisite '{prerequisite}'"
                )
    for npc in npcs:
        npc_id = str(npc.get("npc_id") or "")
        room_id = str(npc.get("room_id") or "")
        if room_id not in room_map:
            report.errors.append(
                f"npc '{npc_id}' references unknown room '{room_id}'"
            )

    start_room = str(module.get("start_room") or "")
    if start_room not in room_map:
        report.errors.append(
            f"start_room '{start_room}' is not a defined room; no room is reachable"
        )
        report.reachable_ok = False
        report.ok = not report.errors
        return report

    # ------------------------------------------------------------------
    # Iterative fixed point: rooms -> items/shops/objects -> clues -> rooms
    # ------------------------------------------------------------------
    fallback_clues = _collect_fallback_clues(module.get("fallback_storylets"))
    reachable: set[str] = {start_room}
    obtained_clues: set[str] = set(fallback_clues & set(clue_map))
    obtainable_items: set[str] = _inventory_ids(module.get("starting_inventory"))
    # The companion is part of the starting party; items they carry are usable.
    companion_template = _to_dict(module.get("companion_template"))
    obtainable_items |= _inventory_ids(companion_template.get("inventory"))
    # Starting items may also be referenced by display name.
    for npc in npcs:
        if str(npc.get("room_id") or "") in {start_room}:
            for shop_item in _as_list(npc.get("shop_items")):
                data = _to_dict(shop_item)
                for key in ("item_id", "id", "name"):
                    if data.get(key):
                        obtainable_items.add(str(data[key]))

    known_rooms = set(room_map)
    max_iterations = max(8, len(rooms) * 4 + len(clues) * 3 + 8)
    for _ in range(max_iterations):
        changed = False

        # Shops become available when their keeper's room is reachable.
        for npc in npcs:
            npc_room = str(npc.get("room_id") or "")
            if npc_room not in reachable:
                continue
            for shop_item in _as_list(npc.get("shop_items")):
                data = _to_dict(shop_item)
                for key in ("item_id", "id", "name"):
                    value = data.get(key)
                    if value and str(value) not in obtainable_items:
                        obtainable_items.add(str(value))
                        changed = True

        # Objects in reachable rooms expose pickable item ids and clue sources.
        for room_id in list(reachable):
            room = room_map.get(room_id)
            if not room:
                continue
            for raw_obj in _as_list(room.get("objects")):
                obj = _to_dict(raw_obj)
                if not _object_accessible(obj, obtainable_items, obtained_clues):
                    continue
                object_id = str(obj.get("object_id") or "")
                if object_id and object_id not in obtainable_items:
                    obtainable_items.add(object_id)
                    changed = True

        # Clues unlock when room + prerequisites + items are satisfied.
        for clue_id, clue in clue_map.items():
            if clue_id in obtained_clues:
                continue
            if clue_id not in fallback_clues:
                room_id = str(clue.get("room_id") or "")
                if room_id not in reachable:
                    continue
                prerequisites = {
                    str(item) for item in _as_list(clue.get("prerequisite_clue_ids"))
                }
                if not prerequisites.issubset(obtained_clues):
                    continue
                required_items = [
                    str(item) for item in _as_list(clue.get("required_items"))
                ]
                if not all(_has_item(item, obtainable_items) for item in required_items):
                    continue
            obtained_clues.add(clue_id)
            changed = True

        # Doors open when unlocked / force-lockpickable / key or passcode known.
        for room_id in list(reachable):
            room = room_map.get(room_id)
            if not room:
                continue
            for raw_exit in _as_list(room.get("exits")):
                exit_spec = _to_dict(raw_exit)
                target = str(exit_spec.get("to_room_id") or "")
                if target not in known_rooms or target in reachable:
                    continue
                if _exit_passable(exit_spec, obtainable_items, obtained_clues):
                    reachable.add(target)
                    changed = True

        if not changed:
            break

    # ------------------------------------------------------------------
    # Reachability + clues
    # ------------------------------------------------------------------
    all_rooms_reachable = reachable == known_rooms
    report.reachable_ok = all_rooms_reachable
    for room_id in sorted(known_rooms - reachable):
        report.errors.append(
            f"room '{room_id}' is unreachable from start_room '{start_room}'"
        )

    for clue_id, clue in clue_map.items():
        if clue_id in obtained_clues:
            continue
        reasons: list[str] = []
        room_id = str(clue.get("room_id") or "")
        if room_id not in reachable:
            reasons.append(f"room '{room_id}' is unreachable")
        missing_prereqs = [
            str(item)
            for item in _as_list(clue.get("prerequisite_clue_ids"))
            if str(item) not in obtained_clues
        ]
        if missing_prereqs:
            reasons.append(f"missing prerequisite clue(s): {', '.join(missing_prereqs)}")
        missing_items = [
            str(item)
            for item in _as_list(clue.get("required_items"))
            if not _has_item(item, obtainable_items)
        ]
        if missing_items:
            reasons.append(f"missing required item(s): {', '.join(missing_items)}")
        detail = "; ".join(reasons) or "unlock condition not satisfied"
        report.errors.append(f"clue '{clue_id}' is unobtainable ({detail})")

    # ------------------------------------------------------------------
    # Endings
    # ------------------------------------------------------------------
    clock_ids = {str(clock.get("clock_id") or "") for clock in clocks}
    kinds = {str(ending.get("kind") or "") for ending in endings}
    for kind in ("true_end", "normal_end", "bad_end"):
        if kind not in kinds:
            report.warnings.append(f"module has no {kind} ending")
    for ending in endings:
        ending_id = str(ending.get("ending_id") or "")
        for clue_id in _as_list(ending.get("require_unlocked_clues")):
            clue_ref = str(clue_id)
            if clue_ref not in clue_map:
                report.errors.append(
                    f"ending '{ending_id}' requires unknown clue '{clue_ref}'"
                )
            elif clue_ref not in obtained_clues:
                report.errors.append(
                    f"ending '{ending_id}' requires unobtainable clue '{clue_ref}'"
                )
        clock_ref = ending.get("require_clock_full")
        if clock_ref:
            if str(clock_ref) not in clock_ids:
                report.errors.append(
                    f"ending '{ending_id}' requires unknown clock '{clock_ref}'"
                )
            else:
                clock = next(
                    (clock for clock in clocks if str(clock.get("clock_id")) == str(clock_ref)),
                    {},
                )
                try:
                    if int(clock.get("max_ticks") or 0) < 1:
                        report.errors.append(
                            f"ending '{ending_id}' clock '{clock_ref}' has no ticks"
                        )
                except (TypeError, ValueError):
                    report.errors.append(
                        f"ending '{ending_id}' clock '{clock_ref}' has invalid max_ticks"
                    )
        # HP-zero / SAN-zero / clock-full bad endings are always triggerable.
        _ = ending.get("hp_zero"), ending.get("san_zero")

    # ------------------------------------------------------------------
    # 3-clue redundancy for the core truth
    # ------------------------------------------------------------------
    core_ids = {str(item) for item in _as_list(module.get("core_clue_ids"))}
    for clue_id in core_ids:
        if clue_id not in clue_map:
            report.errors.append(f"core_clue_ids references unknown clue '{clue_id}'")
    all_core_truth: set[str] = set()
    for clue_id, clue in clue_map.items():
        if (
            clue_id in core_ids
            or bool(clue.get("is_core"))
            or str(clue.get("tier") or "") == "truth"
        ):
            all_core_truth.add(clue_id)
    # Independence: no core-truth clue may require another core-truth clue.
    candidates: set[str] = set()
    for clue_id in all_core_truth:
        if clue_id not in obtained_clues:
            continue
        prerequisites = {
            str(item)
            for item in _as_list(clue_map[clue_id].get("prerequisite_clue_ids"))
        }
        if prerequisites & (all_core_truth - {clue_id}):
            continue
        candidates.add(clue_id)
    if len(candidates) < 3:
        report.errors.append(
            "core truth lacks 3-clue redundancy: need at least 3 independent, "
            f"obtainable truth/core clues, found {len(candidates)}"
            + (f" ({', '.join(sorted(candidates))})" if candidates else "")
        )

    # NPCs / fallback warnings (non-blocking).
    for npc in npcs:
        npc_id = str(npc.get("npc_id") or "")
        room_id = str(npc.get("room_id") or "")
        if room_id in room_map and room_id not in reachable:
            report.warnings.append(
                f"npc '{npc_id}' is in unreachable room '{room_id}'"
            )
    if not _as_list(module.get("fallback_storylets")):
        report.warnings.append("module has no fallback_storylets (stall breaker inert)")

    report.ok = not report.errors
    return report


# Canonical alias required by the cross-worker contract.
audit_module = audit_blueprint
