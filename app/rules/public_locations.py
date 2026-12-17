"""Shared classification of open/public module locations.

Cross-city travel may jump straight to an unlocked public venue (library,
archive, asylum, city records, street-side office...) from another public
venue or an open-world dynamic room.  Private interiors, locked chambers and
secret rooms must still be entered through their authored exits.
"""
from __future__ import annotations

import re
from typing import Any

_PUBLIC_TOKENS = (
    "public", "library", "archive", "archives", "globe", "records", "asylum",
    "sanitarium", "hospital", "office", "chapel", "church", "inn", "tavern",
    "shop", "store", "market", "street", "square", "harbor", "harbour",
    "dock", "station", "museum", "university", "court", "exterior", "outside",
    "图书馆", "档案", "报社", "记录厅", "市政", "法院", "精神病院", "医院",
    "办公室", "教堂", "酒馆", "旅店", "商店", "枪店", "大街", "街头", "广场",
    "码头", "车站", "博物馆", "大学", "外坡", "院外", "门口",
)

_PRIVATE_TOKENS = (
    "secret", "hidden", "private", "cellar", "basement", "attic", "bedroom",
    "kitchen", "storage", "bathroom", "corridor", "hallway", "stairs",
    "stairway", "tomb", "crypt", "burial", "sanctum",
    "密室", "暗室", "隐藏", "夹墙", "地下室", "地窖", "主卧", "次卧", "卧室",
    "儿童房", "厨房", "储藏", "浴室", "走廊", "楼梯", "墓室", "石棺", "暗门",
)


def _text(value: Any) -> str:
    return str(value or "").strip().lower()


def _is_blocked_exit(spec: dict[str, Any]) -> bool:
    return bool(
        spec.get("locked")
        or spec.get("impassable")
        or spec.get("blocked")
        or spec.get("requires")
    )


def _iter_exits(room: dict[str, Any]):
    raw = room.get("exits") or []
    if isinstance(raw, dict):
        for dest, value in raw.items():
            spec = dict(value) if isinstance(value, dict) else {}
            spec.setdefault("to_room_id", dest)
            yield spec
        return
    if not isinstance(raw, (list, tuple)):
        return
    for value in raw:
        if isinstance(value, dict):
            yield value


def _room_public_hint(room_id: str, room: dict[str, Any]) -> bool:
    if bool(room.get("public") or room.get("is_public") or room.get("open_world")):
        return True
    haystack = f"{room_id} {_text(room.get('name'))}"
    if any(token in haystack for token in _PRIVATE_TOKENS):
        return False
    return any(token in haystack for token in _PUBLIC_TOKENS)


def public_module_room_ids(rooms: dict[str, dict[str, Any]]) -> set[str]:
    """Return module room ids reachable as open public destinations.

    The unlocked exit graph's 2-core forms the connected public street/venue
    network (so attached private rooms, dead-end bedrooms and locked cellars
    are peeled away).  Explicit public markers and unambiguous public venue
    names are also accepted, but never when the room is secret/interior or
    walled off exclusively by locked exits.
    """
    room_ids = {str(rid) for rid in rooms if str(rid)}
    if not room_ids:
        return set()
    pair_specs: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for rid in room_ids:
        room = rooms.get(rid) or {}
        if not isinstance(room, dict):
            continue
        for spec in _iter_exits(room):
            target = _text(
                spec.get("to_room_id")
                or spec.get("to")
                or spec.get("room_id")
                or spec.get("target_room_id")
            )
            if not target or target == rid or target not in room_ids:
                continue
            pair = (rid, target) if rid <= target else (target, rid)
            pair_specs.setdefault(pair, []).append(spec)
    adjacency: dict[str, set[str]] = {rid: set() for rid in room_ids}
    for (a, b), specs in pair_specs.items():
        if any(_is_blocked_exit(spec) for spec in specs):
            continue
        adjacency[a].add(b)
        adjacency[b].add(a)

    active = {rid for rid in room_ids if adjacency[rid]}
    changed = True
    while changed:
        changed = False
        for rid in list(active):
            if len(adjacency[rid] & active) < 2:
                active.remove(rid)
                changed = True
    public = set(active)

    for rid in room_ids:
        room = rooms.get(rid) or {}
        if not isinstance(room, dict):
            continue
        if not _room_public_hint(rid, room):
            continue
        neighbors = adjacency[rid]
        declared_neighbors = any(
            rid in pair for pair in pair_specs
        )
        if declared_neighbors and not neighbors:
            # All authored connections to this room are locked/impassable.
            continue
        public.add(rid)
    return public


def is_public_cross_move_allowed(
    from_room: str,
    to_room: str,
    module_room_ids: set[str],
    public_room_ids: set[str],
) -> bool:
    """Allow direct travel between open public venues / dynamic external rooms."""
    if not to_room or to_room not in module_room_ids or to_room not in public_room_ids:
        return False
    if from_room in module_room_ids:
        return from_room in public_room_ids
    # Dynamic / external / street location (not a module interior).
    return True


def normalize_room_key(value: Any) -> str:
    return re.sub(r"[\s_\-]+", "", _text(value))


__all__ = [
    "is_public_cross_move_allowed",
    "normalize_room_key",
    "public_module_room_ids",
]
