"""Datalog NPC visibility (witnessed/revealed) + negotiated purchase tests.

Covers the DiceFrame-style leak: an NPC whose ``room_id`` was set to the
player's room without any witnessed performance fact must never show up in
``Director.action_cards`` or the public session NPC view.  Once a public
``witnessed``/narration event is written, the NPC becomes visible normally.
"""

from __future__ import annotations

from app.harness.director import Director
from app.harness.pipeline import TurnPipeline
from app.rules.models import CharacterState, NPCState, SessionState
from app.verifier.datalog import derive_visible_npcs
from app.verifier.validator import (
    check_narration_gold_consistency,
    dry_run,
)


def _module() -> dict:
    return {
        "id": "npc_visibility_test",
        "title": "NPC 可见性测试",
        "ruleset": "coc7e",
        "start_room": "lobby",
        "rooms": [
            {
                "room_id": "lobby",
                "name": "门厅",
                "description": "安静的旧门厅。",
                "exits": [{"to_room_id": "parlor", "name": "会客厅", "locked": False}],
                "objects": [],
            },
            {
                "room_id": "parlor",
                "name": "会客厅",
                "description": "昏暗的会客厅。",
                "exits": [{"to_room_id": "lobby", "name": "门厅", "locked": False}],
                "objects": [],
            },
        ],
        "npcs": [
            {
                "npc_id": "merchant",
                "name": "阿伦",
                "role": "商人",
                "room_id": "lobby",
                "status": "alive",
                "is_shopkeeper": True,
                "shop_items": [
                    {
                        "item_id": "revolver",
                        "name": "左轮手枪",
                        "price_gold": 25,
                        "quantity": 1,
                        "item_type": "weapon",
                    }
                ],
            },
            {
                "npc_id": "mira",
                "name": "米拉",
                "role": "神秘少女",
                "room_id": "parlor",
                "status": "alive",
                "description": "总是躲在帷幕后的少女。",
            },
            {
                "npc_id": "ghost",
                "name": "隐藏鬼影",
                "role": "幽灵",
                "room_id": "lobby",
                "status": "alive",
                "hidden": True,
            },
            {
                "npc_id": "sealed",
                "name": "未揭晓者",
                "role": "旁观者",
                "room_id": "lobby",
                "status": "alive",
                "revealed": False,
            },
        ],
        "clues": [],
        "clocks": [],
        "endings": [],
    }


def _state(*, room: str = "parlor", gold: int = 20) -> dict:
    return {
        "session_id": "vis_s1",
        "module_id": "npc_visibility_test",
        "ruleset": "coc7e",
        "status": "active",
        "turn_number": 3,
        "current_room_id": room,
        "player": {
            "actor_id": "player",
            "name": "调查员",
            "ruleset": "coc7e",
            "status": "alive",
            "hp": 10,
            "max_hp": 10,
            "gold": gold,
            "skills": {},
            "inventory": [],
        },
        "npcs": {
            "merchant": {
                "npc_id": "merchant",
                "name": "阿伦",
                "role": "商人",
                "room_id": "lobby",
                "status": "alive",
            },
            "mira": {
                "npc_id": "mira",
                "name": "米拉",
                "role": "神秘少女",
                "room_id": "parlor",
                "status": "alive",
            },
            "ghost": {
                "npc_id": "ghost",
                "name": "隐藏鬼影",
                "role": "幽灵",
                "room_id": "parlor",
                "status": "alive",
                "hidden": True,
            },
            "sealed": {
                "npc_id": "sealed",
                "name": "未揭晓者",
                "role": "旁观者",
                "room_id": "parlor",
                "status": "alive",
                "revealed": False,
            },
        },
        "flags": {},
    }


def _cards_blob(cards: list[dict]) -> str:
    return " ".join(str(card.get("action_text") or "") for card in cards)


def test_unwitnessed_npc_in_room_is_hidden_until_witnessed_event():
    module = _module()
    state = _state(room="parlor")
    # Mira's room_id == current room, but no witnessed performance fact yet.
    assert derive_visible_npcs(state, module, [], "player") == []
    cards = Director().action_cards(state, module)
    assert "米拉" not in _cards_blob(cards)

    # Hidden=True / revealed=False NPCs never auto-reveal from room_id alone.
    lobby_state = _state(room="lobby")
    visible_lobby = derive_visible_npcs(lobby_state, module, [], "player")
    assert "merchant" in visible_lobby
    assert "ghost" not in visible_lobby
    assert "sealed" not in visible_lobby

    # Public narration event that explicitly performs Mira makes her visible.
    events = [
        {
            "event_id": "ev_mira_1",
            "event_type": "narration",
            "visibility": "public",
            "location_id": "parlor",
            "witness_ids": ["player"],
            "payload": {"narration": "帷幕被掀开，米拉从阴影里走了出来。"},
        }
    ]
    visible = derive_visible_npcs(state, module, events, "player")
    assert "mira" in visible
    assert "ghost" not in visible
    assert "sealed" not in visible
    cards_after = Director().action_cards(state, module, events=events)
    blob = _cards_blob(cards_after)
    assert "米拉" in blob
    assert "隐藏鬼影" not in blob
    assert "未揭晓者" not in blob


def test_witnessed_flag_and_public_view_filtering():
    module = _module()
    state = SessionState(
        session_id="vis_s2",
        module_id="npc_visibility_test",
        ruleset="coc7e",
        current_room_id="parlor",
        player=CharacterState(
            actor_id="player", name="调查员", ruleset="coc7e", hp=10, max_hp=10, gold=20
        ),
        npcs={
            "mira": NPCState(
                actor_id="mira",
                npc_id="mira",
                name="米拉",
                role="神秘少女",
                room_id="parlor",
                status="alive",
            ),
            "ghost": NPCState(
                actor_id="ghost",
                npc_id="ghost",
                name="隐藏鬼影",
                role="幽灵",
                room_id="parlor",
                status="alive",
                hidden=True,
            ),
            "sealed": NPCState(
                actor_id="sealed",
                npc_id="sealed",
                name="未揭晓者",
                role="旁观者",
                room_id="parlor",
                status="alive",
                revealed=False,
            ),
        },
    )
    pipeline = TurnPipeline(repository=None, cache=None, settings=None)
    # No events -> public view excludes all unwitnessed/hidden NPCs.
    assert pipeline._public_npcs(state, module, events=[]) == []
    # Writing witnessed=[player, mira] via flags + a witnessed event.
    state.flags = {"witnessed": [["player", "mira"]]}
    assert "mira" in derive_visible_npcs(state, module, [], "player")
    public = pipeline._public_npcs(state, module, events=[])
    ids = [item["npc_id"] for item in public]
    assert ids == ["mira"]
    cards = Director().action_cards(state.model_dump(mode="json"), module)
    assert "米拉" in _cards_blob(cards)
    assert "隐藏鬼影" not in _cards_blob(cards)


def test_director_hidden_field_never_visible_even_with_narration():
    module = _module()
    state = _state(room="parlor")
    events = [
        {
            "event_id": "ev_hidden",
            "event_type": "narration",
            "visibility": "public",
            "location_id": "parlor",
            "witness_ids": ["player"],
            "payload": {"narration": "隐藏鬼影和未揭晓者同时现身，米拉也在场。"},
        }
    ]
    visible = derive_visible_npcs(state, module, events, "player")
    assert "mira" in visible
    assert "ghost" not in visible
    assert "sealed" not in visible


def test_negotiated_purchase_allowed_but_insufficient_gold_still_blocked():
    module = _module()
    state = _state(room="lobby", gold=20)
    op = {
        "op": "purchase_item",
        "actor_id": "player",
        "params": {
            "buyer_id": "player",
            "seller_id": "merchant",
            "item_id": "revolver",
            "item_name": "左轮手枪",
            "price_gold": 15,
            "quantity": 1,
            "negotiated": True,
        },
    }
    report = dry_run(state, [op], module)
    assert report.ok is True, report.errors

    # Same discount without the negotiated marker is still tampering.
    unmarked = {
        "op": "purchase_item",
        "actor_id": "player",
        "params": {
            "buyer_id": "player",
            "seller_id": "merchant",
            "item_id": "revolver",
            "item_name": "左轮手枪",
            "price_gold": 15,
            "quantity": 1,
        },
    }
    tampered = dry_run(state, [unmarked], module)
    assert tampered.ok is False
    assert "insufficient_gold" in {err.get("code") for err in tampered.errors}

    # GM-approved price is still hard-blocked when the buyer cannot pay it.
    short_state = _state(room="lobby", gold=10)
    too_expensive = {
        "op": "purchase_item",
        "actor_id": "player",
        "params": {
            "buyer_id": "player",
            "seller_id": "merchant",
            "item_id": "revolver",
            "item_name": "左轮手枪",
            "price_gold": 15,
            "quantity": 1,
            "gm_approved_discount": True,
        },
    }
    blocked = dry_run(short_state, [too_expensive], module)
    assert blocked.ok is False
    assert "insufficient_gold" in {err.get("code") for err in blocked.errors}


def test_unpaid_declined_guard_and_narration_gold_mismatch_still_strict():
    module = _module()
    state = _state(room="lobby", gold=20)
    state["flags"] = {
        "unpaid_declined_items": [
            {"item_id": "revolver", "name": "左轮手枪", "seller_id": "merchant"}
        ]
    }
    grant = {
        "op": "grant_item",
        "actor_id": "player",
        "params": {
            "to_id": "player",
            "item_id": "revolver",
            "name": "左轮手枪",
            "quantity": 1,
        },
    }
    report = dry_run(state, [grant], module)
    assert report.ok is False
    assert "unpaid_shop_item" in {err.get("code") for err in report.errors}

    mismatch = check_narration_gold_consistency(
        "你收下了酒保递来的 15 美元酬劳。", applied_gold_delta=0
    )
    assert mismatch is not None
    assert mismatch["code"] == "narration_gold_mismatch"
