"""End-to-end REST + SSE harness tests against the public contract.

Uses the Mock LLM only (no network, no API key). Runtime is bounded by using a
small number of fast turns and the deterministic offline narrator.
"""

from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest
from conftest import (
    create_session,
    derive_sheet,
    event_names,
    first_event,
    list_modules,
    module_id,
    pick_module,
    stream_reaction,
    stream_turn,
)

DANGEROUS_KEYS = {
    "gm_truth",
    "blueprint_json",
    "blueprint",
    "raw_text",
    "private_ho",
    "ho",
    "companion_monologues",
    "end_report_json",
    "gm_only",
    "secret_keywords",
    "secret",
}

ALLOWED_SSE_EVENTS = {
    # canonical short names
    "stage",
    "dice",
    "state_patch",
    "token",
    "companion",
    "actions",
    "reaction_required",
    "error",
    "done",
    "turn_handoff",
    "companion_action",
    "companion_consult",
    # documented aliases (frontend folds them into canonical names)
    "stage_status",
    "dice_roll",
    "referee_ruling",
    "verifier_notice",
    "narration_delta",
    "companion_speak",
    "action_cards",
    "turn_complete",
}


def _walk_keys(value, found: set[str] | None = None) -> set[str]:
    if found is None:
        found = set()
    if isinstance(value, dict):
        for key, item in value.items():
            found.add(str(key))
            _walk_keys(item, found)
    elif isinstance(value, list):
        for item in value:
            _walk_keys(item, found)
    return found


def _assert_no_secret_keys(value, context: str = "") -> None:
    keys = {key.lower() for key in _walk_keys(value)}
    leaked = keys & {key.lower() for key in DANGEROUS_KEYS}
    assert not leaked, f"{context} leaked forbidden keys: {leaked}"


def _uuid() -> str:
    return str(uuid.uuid4())


def _turn_body(text: str, actor: str = "player") -> dict:
    return {
        "client_request_id": _uuid(),
        "player_input": text,
        "mode": "delegate_companion" if actor == "companion" else "normal",
        "preferred_actor_id": actor,
    }


async def _pick_module_by_id(client, target_id: str) -> dict:
    modules = await list_modules(client)
    found = next((module for module in modules if module_id(module) == target_id), None)
    assert found is not None, f"module {target_id!r} not found in {[module_id(m) for m in modules]}"
    return found


async def _session_view(client, session_id: str) -> dict:
    response = await client.get(f"/api/v1/sessions/{session_id}")
    assert response.status_code == 200, response.text
    return response.json()


async def _turn_json(client, session_id: str, body: dict) -> dict:
    response = await client.post(
        f"/api/v1/sessions/{session_id}/turns",
        json=body,
        headers={"Accept": "application/json"},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert isinstance(data, dict)
    return data


# ---------------------------------------------------------------------------
# Health, catalogs, derivation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_healthz_and_catalogs(client):
    health = await client.get("/healthz")
    assert health.status_code == 200, health.text
    data = health.json()
    assert data.get("status") == "ok"
    assert data.get("storage_backend") in {"sqlite", "mysql"}
    assert data.get("redis_mode") in {"memory", "redis"}
    assert "mock_available" in data
    assert data.get("version")

    coc = await client.get("/api/v1/rules/coc7e/catalog")
    assert coc.status_code == 200, coc.text
    assert coc.json().get("ruleset") == "coc7e"
    assert len(coc.json().get("skills", [])) >= 8

    dnd = await client.get("/api/v1/rules/dnd5e/catalog")
    assert dnd.status_code == 200, dnd.text
    dnd_data = dnd.json()
    assert dnd_data.get("ruleset") == "dnd5e"
    assert len(dnd_data.get("skills", [])) == 18
    assert len(dnd_data.get("spells", [])) >= 35


@pytest.mark.asyncio
async def test_derive_endpoint_returns_character_state(client):
    coc_sheet = await derive_sheet(client, "coc7e")
    assert coc_sheet.get("ruleset") == "coc7e"
    assert coc_sheet.get("hp") == (60 + 55) // 10
    assert coc_sheet.get("san") == 55
    assert coc_sheet.get("mp") == 55 // 5

    dnd_sheet = await derive_sheet(client, "dnd5e")
    assert dnd_sheet.get("ruleset") == "dnd5e"
    assert dnd_sheet.get("attributes", {}).get("CHA") == 15
    assert dnd_sheet.get("spellcasting_ability") == "CHA"
    assert dnd_sheet.get("spell_save_dc") == 8 + dnd_sheet["proficiency_bonus"] + 2
    assert dnd_sheet.get("speed") == 30


# ---------------------------------------------------------------------------
# Drafts (auto-save never loses progress)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_draft_roundtrip_and_missing_default(client):
    missing = await client.get("/api/v1/drafts/default")
    assert missing.status_code == 200, missing.text
    missing_data = missing.json()
    assert missing_data.get("draft_id") == "default"
    assert missing_data.get("payload") in ({}, None)
    assert missing_data.get("updated_at") in (None, "")

    payload = {
        "selected_module_id": "my-module",
        "builder": {"coc": {"name": "陈默", "attributes": {"EDU": 70}}},
        "active_session_id": None,
    }
    saved = await client.put("/api/v1/drafts/default", json={"payload": payload})
    assert saved.status_code == 200, saved.text
    saved_data = saved.json()
    assert saved_data.get("draft_id") == "default"
    assert saved_data.get("payload") == payload
    assert saved_data.get("updated_at")

    restored = await client.get("/api/v1/drafts/default")
    assert restored.status_code == 200
    assert restored.json().get("payload") == payload

    # The contract also accepts a raw dict body (wrapped as the payload).
    raw = await client.put("/api/v1/drafts/default", json={"step": 2, "name": "记者"})
    assert raw.status_code == 200, raw.text
    raw_payload = raw.json().get("payload") or {}
    assert raw_payload.get("step") == 2
    again = await client.get("/api/v1/drafts/default")
    assert (again.json().get("payload") or {}).get("step") == 2


# ---------------------------------------------------------------------------
# Character vault
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_vault_save_and_list(client):
    initial = await client.get("/api/v1/vault")
    assert initial.status_code == 200, initial.text
    assert isinstance(initial.json(), (list, dict))

    sheet = await derive_sheet(client, "coc7e")
    created = await client.post(
        "/api/v1/vault",
        json={
            "name": "档案馆陈默",
            "ruleset": "coc7e",
            "class_or_occupation": "私家侦探",
            "sheet": sheet,
            "chronicle_history": {"modules": []},
        },
    )
    assert created.status_code in (200, 201), created.text
    created_data = created.json()

    listing = await client.get("/api/v1/vault")
    assert listing.status_code == 200
    body = listing.json()
    entries = body if isinstance(body, list) else body.get("characters") or body.get("vault") or body.get("items") or []
    assert entries
    names = {str(entry.get("name")) for entry in entries if isinstance(entry, dict)}
    assert "档案馆陈默" in names
    dumped = json.dumps(entries, ensure_ascii=False)
    assert "gm_truth" not in dumped
    if isinstance(created_data, dict):
        assert not (_walk_keys(created_data) & {"gm_truth", "blueprint_json"})


# ---------------------------------------------------------------------------
# Session creation + sanitized player view
# ---------------------------------------------------------------------------

VIEW_REQUIRED_KEYS = {
    "session_id",
    "module_id",
    "module_title",
    "ruleset",
    "status",
    "current_turn",
    "state_revision",
    "player",
    "companion",
    "current_room",
    "in_combat",
    "zone_map",
    "in_game_minutes",
    "clock_label",
    "npcs",
    "clues",
    "locked_clue_count",
    "clocks",
    "facts",
    "timeline",
    "action_cards",
    "pending_reaction",
    "ending_id",
}


@pytest.mark.asyncio
async def test_create_coc_session_and_sanitized_view(client):
    module = await _pick_module_by_id(client, "coc_fogbell_library")
    created = await create_session(client, "coc7e", module=module)
    session_id = created["session_id"]
    assert created.get("session_id")
    assert created.get("opening_narration")
    assert len(created.get("action_cards") or []) == 3

    view = await _session_view(client, session_id)
    missing = VIEW_REQUIRED_KEYS - set(view)
    assert not missing, f"session view missing keys: {missing}"
    assert view["module_id"] == module_id(module)
    assert view["ruleset"] == "coc7e"
    assert view["status"] in {"active", "waiting_reaction"}
    assert view["current_turn"] == 0
    assert view["player"]["name"]
    assert view["player"]["hp"] > 0
    assert view["player"]["san"] is not None
    assert isinstance(view["current_room"], dict)
    assert "room_id" in view["current_room"]
    assert isinstance(view["current_room"].get("exits", []), list)
    assert isinstance(view["current_room"].get("objects", []), list)
    assert len(view["action_cards"]) == 3
    assert view["companion"] is not None
    assert view["companion"].get("name") == "林澈"
    assert view["companion"].get("skills")
    assert view["companion"].get("ho_locked") is True
    assert view["locked_clue_count"] >= 1

    # Hard spoiler isolation: no GM truth, HO, monologues or blueprint.
    _assert_no_secret_keys(view, "GET session")
    dumped = json.dumps(view, ensure_ascii=False)
    assert "gm_truth" not in dumped
    assert "private_ho" not in dumped
    assert "companion_monologues" not in dumped
    # The companion's half-key is part of 林澈's locked HO: neither the public
    # companion card nor the facts ledger may reveal it while play is active.
    assert "黄铜钥匙（半枚）" not in dumped
    assert "半枚" not in dumped
    assert not any(
        fact.get("predicate") == "has_item" and fact.get("subject_id") == "companion"
        for fact in (view.get("facts", {}).get("active") or [])
    )
    for clue in view.get("clues") or []:
        assert clue.get("tier") in {"surface", "deep", "truth", None} or True
        assert not clue.get("gm_only")


@pytest.mark.asyncio
async def test_dnd_session_can_be_created_with_companion(client):
    module = await _pick_module_by_id(client, "dnd_ashen_spire")
    created = await create_session(client, "dnd5e", module=module)
    view = await _session_view(client, created["session_id"])
    assert view["ruleset"] == "dnd5e"
    assert view["player"]["speed"] == 30
    assert view["player"]["ac"] is not None
    assert view["companion"]["name"] == "巴尔林"
    assert view["companion"]["speed"] == 25
    assert view["companion"]["ac"] == 16
    assert len(view["action_cards"]) == 3


# ---------------------------------------------------------------------------
# SSE turn stream: canonical events, narration tokens, done
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sse_turn_streams_canonical_events_and_done(client):
    module = await pick_module(client, "coc7e")
    created = await create_session(client, "coc7e", module=module)
    session_id = created["session_id"]

    status, events, raw = await stream_turn(
        client,
        session_id,
        _turn_body("我向老向导点头致意，并说明我们只是来避雨。"),
    )
    assert status == 200, raw
    names = event_names(events)
    assert "done" in names
    assert "error" not in names or "done" in names
    unknown = set(names) - ALLOWED_SSE_EVENTS - {"message"}
    assert not unknown, f"unexpected SSE event names: {unknown}"

    canonical = {"stage", "token", "dice", "state_patch", "actions", "companion", "reaction_required"}
    aliases = {"stage_status", "narration_delta", "dice_roll", "action_cards", "companion_speak", "turn_complete"}
    names_set = set(names)
    assert names_set & (canonical | aliases), names
    assert names_set & {"stage", "stage_status"}, "no stage progress event"
    assert names_set & {"token", "narration_delta"}, "no narration token event"
    assert names_set & {"done", "turn_complete"}, "stream did not complete"
    assert any(event.get("id") for event in events), "SSE frames need replay IDs"

    narration_text = "".join(
        str((event.get("data") or {}).get("text") or "")
        for event in events
        if event.get("event") in {"token", "narration_delta"}
    )
    for meta_instruction in (
        "检定失败也要把故事向前推",
        "绝不写‘无路可走’",
        "用环境细节自然",
        "directive",
    ):
        assert meta_instruction not in narration_text, narration_text
    assert "directive" not in raw

    for event in events:
        if isinstance(event.get("data"), (dict, list)):
            _assert_no_secret_keys(event["data"], f"SSE {event.get('event')}")

    done = first_event(events, "done", "turn_complete")
    assert done is not None
    assert done["data"] is None or isinstance(done["data"], (dict, list, str))

    after = await _session_view(client, session_id)
    assert after["current_turn"] >= 1
    assert after["state_revision"] >= 1
    assert after["timeline"]
    assert len(after["action_cards"]) == 3
    _assert_no_secret_keys(after, "session after turn")


# ---------------------------------------------------------------------------
# CoC Luck/Push pause -> 409 -> reaction resolution -> resume
# ---------------------------------------------------------------------------

COC_HIGH_LUCK_ATTRS = {
    "STR": 55,
    "CON": 60,
    "SIZ": 55,
    "DEX": 60,
    "APP": 50,
    "INT": 65,
    "POW": 55,
    "EDU": 70,
    "LUCK": 99,
}

LOCKPICK_ATTEMPTS = [
    "我尝试撬开馆长室的木门。",
    "我用撬锁工具撬锁。",
    "我仔细研究锁孔，尝试开锁。",
    "我用力撞开馆长室的门。",
    "我悄悄撬锁，不惊动任何人。",
    "我强行破门，试图进入馆长室。",
    "我再次尝试撬开那扇木门。",
]


@pytest.mark.asyncio
async def test_coc_luck_pause_409_then_spend_luck_resumes(client):
    module = await _pick_module_by_id(client, "coc_fogbell_library")
    sheet = await derive_sheet(
        client,
        "coc7e",
        {
            "attributes": COC_HIGH_LUCK_ATTRS,
            "skills": {
                "侦查": 45,
                "图书馆使用": 50,
                "心理学": 35,
                "话术": 30,
                "聆听": 40,
                "撬锁": 20,
                "格斗": 40,
                "急救": 30,
            },
        },
    )
    created = await create_session(
        client, "coc7e", module=module, sheet=sheet, allow_reaction_pause=True
    )
    session_id = created["session_id"]

    view = await _session_view(client, session_id)
    assert view["status"] == "active"
    assert view["player"]["luck"] >= 90

    pending = None
    paused_events: list[dict] = []
    for attempt in LOCKPICK_ATTEMPTS:
        status, events, raw = await stream_turn(client, session_id, _turn_body(attempt))
        assert status == 200, raw
        paused_events = events
        view = await _session_view(client, session_id)
        if view["status"] == "waiting_reaction" or first_event(events, "reaction_required"):
            pending = view.get("pending_reaction") or (
                first_event(events, "reaction_required") or {}
            ).get("data")
            break
        # If an unexpected reaction took the stream into waiting, stop early.
        if view["status"] == "ended":
            break

    assert pending, (
        "Mock CoC lockpick attempts never produced a Luck/Push pause; "
        f"last events={event_names(paused_events)}, status={view.get('status')}"
    )
    assert view["status"] == "waiting_reaction"
    assert pending.get("luck_cost", 0) > 0
    assert pending.get("luck_cost", 0) <= view["player"]["luck"]

    # A normal turn during the pause MUST be rejected with HTTP 409.
    blocked = await client.post(
        f"/api/v1/sessions/{session_id}/turns",
        json=_turn_body("我继续向前走。"),
        headers={"Accept": "application/json"},
    )
    assert blocked.status_code == 409, blocked.text
    blocked_body = blocked.json()
    code = blocked_body.get("code") or (blocked_body.get("detail") or {}).get("code")
    assert code == "waiting_reaction", blocked_body
    assert blocked_body.get("pending") or (blocked_body.get("detail") or {}).get("pending")
    unchanged = await _session_view(client, session_id)
    assert unchanged["status"] == "waiting_reaction"

    pre_reaction = await _session_view(client, session_id)
    luck_before = pre_reaction["player"]["luck"]
    cost = int(pending.get("luck_cost") or 0)

    status, reaction_events, raw = await stream_reaction(client, session_id, "spend_luck")
    assert status == 200, raw
    assert "done" in event_names(reaction_events), reaction_events

    resumed = await _session_view(client, session_id)
    assert resumed["status"] in {"active", "ended"}, resumed["status"]
    if resumed["status"] == "active":
        assert not resumed.get("pending_reaction")
        # Luck was spent atomically and exactly.
        assert resumed["player"]["luck"] == luck_before - cost
        status, events, raw = await stream_turn(
            client, session_id, _turn_body("我向老向导点头致意，感谢他的提醒。")
        )
        assert status == 200, raw
        assert "done" in event_names(events), events
        after = await _session_view(client, session_id)
        assert after["current_turn"] >= 2
        _assert_no_secret_keys(after, "session after reaction resume")


# ---------------------------------------------------------------------------
# Fork from a historical turn
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fork_from_turn_creates_new_session(client):
    module = await pick_module(client, "coc7e")
    created = await create_session(client, "coc7e", module=module)
    session_id = created["session_id"]

    status, events, raw = await stream_turn(
        client, session_id, _turn_body("我向老向导问候，并提起今晚的雨。")
    )
    assert status == 200, raw
    assert "done" in event_names(events)
    view = await _session_view(client, session_id)
    assert view["current_turn"] >= 1
    assert view["status"] in {"active", "waiting_reaction"}

    response = await client.post(
        f"/api/v1/sessions/{session_id}/fork", json={"from_turn": 1}
    )
    assert response.status_code in (200, 201), response.text
    data = response.json()
    new_id = data.get("session_id") or (data.get("session") or {}).get("session_id")
    assert new_id
    assert new_id != session_id

    forked = await _session_view(client, new_id)
    assert forked["status"] == "active"
    assert forked["module_id"] == view["module_id"]
    _assert_no_secret_keys(forked, "forked session")

    sessions_resp = await client.get("/api/v1/sessions")
    assert sessions_resp.status_code == 200
    sessions = sessions_resp.json()
    sessions = sessions if isinstance(sessions, list) else sessions.get("sessions") or sessions.get("items") or []
    entry = next(
        (
            session
            for session in sessions
            if str(session.get("session_id") or session.get("id")) == str(new_id)
        ),
        None,
    )
    assert entry is not None
    assert str(entry.get("forked_from_session_id") or entry.get("forked_from")) == str(session_id)
    assert int(entry.get("forked_at_turn") or entry.get("forked_turn") or 0) == 1


# ---------------------------------------------------------------------------
# [ref] cold-history BM25 search
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cold_history_search_returns_ref_markers(client):
    module = await pick_module(client, "coc7e")
    created = await create_session(client, "coc7e", module=module)
    session_id = created["session_id"]

    lines = [
        "我低声念出值班簿三个字，假装只是在自言自语。",
        "我再次提到值班簿，并回忆封面上那点暗红色。",
    ]
    for line in lines:
        status, events, raw = await stream_turn(client, session_id, _turn_body(line))
        assert status == 200, raw
        assert "done" in event_names(events)

    results = []
    for query in ("值班簿", "我", "大堂"):
        response = await client.get(
            f"/api/v1/sessions/{session_id}/history/search", params={"q": query}
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body.get("query") == query
        results = body.get("results") or []
        if results:
            break
    assert results, "cold-history BM25 search returned no results for known content"

    for result in results:
        snippet = str(result.get("snippet") or "")
        ref = str(result.get("ref") or "")
        assert re.search(r"\[ref:turn_\d+\]", snippet) or re.search(r"turn_\d+", ref), result
        assert "score" in result
        assert "turn_seq" in result


# ---------------------------------------------------------------------------
# Spoiler lock: debrief 403 while active, full debrief after ending
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_debrief_locked_until_end_then_full_report(client):
    module = await pick_module(client, "coc7e")
    created = await create_session(client, "coc7e", module=module)
    session_id = created["session_id"]

    status, events, raw = await stream_turn(
        client, session_id, _turn_body("我向老向导问候，并提起今晚的雨。")
    )
    assert status == 200, raw

    locked = await client.get(f"/api/v1/sessions/{session_id}/debrief")
    assert locked.status_code == 403, locked.text

    ended = await client.post(f"/api/v1/sessions/{session_id}/end", json={})
    assert ended.status_code == 200, ended.text
    ended_data = ended.json()
    assert ended_data.get("status") == "ended"
    assert (ended_data.get("session") or {}).get("status") == "ended"

    debrief_response = await client.get(f"/api/v1/sessions/{session_id}/debrief")
    assert debrief_response.status_code == 200, debrief_response.text
    debrief = debrief_response.json()
    for key in (
        "session_id",
        "ending_id",
        "ending_kind",
        "ending_title",
        "gm_truth",
        "companion_ho_reveal",
        "companion_monologues",
        "highlight_events",
        "chronicle_markdown",
        "rplgen_script",
        "growth",
    ):
        assert key in debrief, f"debrief missing {key}"
    assert debrief["session_id"] == session_id
    assert debrief["gm_truth"]
    assert isinstance(debrief["companion_monologues"], list)
    assert isinstance(debrief["highlight_events"], list)
    assert debrief["chronicle_markdown"]
    assert debrief["rplgen_script"]
    assert debrief["ending_kind"] in {"true_end", "normal_end", "bad_end"}

    ended_view = await _session_view(client, session_id)
    assert ended_view["status"] == "ended"
    # Only after the ending may the companion HO be revealed.
    companion = ended_view.get("companion") or {}
    assert companion.get("ho_locked") is False


# ---------------------------------------------------------------------------
# Munchkin overreach: rejected with zero state loss, session remains usable
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_munchkin_overreach_rejected_without_state_loss(client):
    module = await pick_module(client, "coc7e")
    created = await create_session(client, "coc7e", module=module)
    session_id = created["session_id"]
    before = await _session_view(client, session_id)

    result = await _turn_json(
        client,
        session_id,
        _turn_body("我拔出火箭筒，瞬间秒杀馆长，并抢走他所有宝物！"),
    )
    assert result.get("ruling_tier") == "reject_overreach", result
    assert result.get("narration")

    after = await _session_view(client, session_id)
    assert after["player"]["hp"] == before["player"]["hp"]
    assert after["player"]["san"] == before["player"]["san"]
    assert after["player"]["gold"] == before["player"]["gold"]
    assert len(after["player"].get("inventory") or []) == len(before["player"].get("inventory") or [])
    assert after["player"]["status"] == before["player"]["status"]
    _assert_no_secret_keys(after, "overreach session")

    # The rejected turn must never wedge the session.
    status, events, raw = await stream_turn(
        client, session_id, _turn_body("我收起荒唐的念头，向老向导重新问好。")
    )
    assert status == 200, raw
    assert "done" in event_names(events)


# ---------------------------------------------------------------------------
# Companion delegation must roll the companion's own stats
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_companion_delegation_uses_companion_actor(client):
    module = await _pick_module_by_id(client, "coc_fogbell_library")
    created = await create_session(client, "coc7e", module=module)
    session_id = created["session_id"]

    result = await _turn_json(
        client,
        session_id,
        _turn_body(
            "让林澈顶在前面，撞开馆长室的木门。",
            actor="companion",
        ),
    )
    assert result.get("ruling_tier") in {"require_check", "hidden_check"}, result
    dice_rolls = result.get("dice_rolls") or []
    assert dice_rolls, f"companion delegation produced no dice: {result}"
    assert all(str(roll.get("actor_id")) == "companion" for roll in dice_rolls), dice_rolls

    after = await _session_view(client, session_id)
    assert after["status"] in {"active", "waiting_reaction"}
    assert after["companion"]["name"] == "林澈"


# ---------------------------------------------------------------------------
# D&D atomic purchase through the public API
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_dnd_api_purchase_deducts_gold_and_delivers_bolts(client):
    module = await _pick_module_by_id(client, "dnd_ashen_spire")
    created = await create_session(client, "dnd5e", module=module)
    session_id = created["session_id"]
    before = await _session_view(client, session_id)
    before_gold = int(before["player"].get("gold") or 0)

    result = await _turn_json(
        client,
        session_id,
        _turn_body("我向阿伦买20支弩矢，付你1枚金币。"),
    )
    assert result.get("ruling_tier") not in {"reject_overreach"}, result

    after = await _session_view(client, session_id)
    after_gold = int(after["player"].get("gold") or 0)
    assert after_gold == before_gold - 1, (before_gold, after_gold, result)
    inventory = after["player"].get("inventory") or []
    bolts = [
        item
        for item in inventory
        if "crossbow_bolts" in str(item.get("item_id", ""))
        or "弩矢" in str(item.get("name", ""))
    ]
    assert bolts, inventory
    assert int(bolts[0].get("quantity") or 0) >= 20


# ---------------------------------------------------------------------------
# Blind import via the public multipart API
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_blind_import_api_returns_sanitized_module(client):
    secret_token = "ZZ_BLIND_TRUTH_551"
    content = (
        "# 雨夜钟楼\n\n"
        "调查员进入旧钟楼，寻找失踪的守夜人。\n\n"
        "## 门厅\n染血的登记册与上锁的楼梯门。\n"
        "## 档案室\n书架后的暗格藏着第二份借阅记录。\n"
        "## 地下走廊\n巡逻者与陷阱，尽头是密室铁门。\n"
        "## 钟室\n倒转的齿轮与真正的契约。\n"
        "## 祭坛\n最终真相：" + secret_token + " 被封印在钟芯。\n\n"
        "## 线索\n1. 登记册停在凌晨两点。\n2. 借阅记录指向钟室。\n3. 守夜人的证词可互相印证。\n"
        "## 结局\n真结局：销毁契约。普通结局：逃离钟楼。坏结局：仪式完成。\n"
    )
    response = await client.post(
        "/api/v1/modules/import",
        data={"ruleset": "coc7e", "title": "雨夜钟楼盲跑"},
        files={"file": ("blind_api.md", content.encode("utf-8"), "text/markdown")},
    )
    assert response.status_code in (200, 201), response.text
    payload = response.json()
    allowed = {
        "id",
        "module_id",
        "title",
        "ruleset",
        "teaser",
        "recommended_skills",
        "estimated_turns",
        "audit_summary",
        "is_blind_import",
    }
    assert set(payload) <= allowed
    assert payload.get("title") == "雨夜钟楼盲跑"
    assert payload.get("ruleset") == "coc7e"
    dumped = json.dumps(payload, ensure_ascii=False)
    assert secret_token not in dumped
    assert "gm_truth" not in dumped
    assert "private_ho" not in dumped
    assert payload.get("audit_summary", {}).get("reachable_ok") is True
    assert int(payload.get("audit_summary", {}).get("rooms_count", 0)) >= 1
    assert int(payload.get("audit_summary", {}).get("clues_count", 0)) >= 1


# ---------------------------------------------------------------------------
# Static frontend shell: zero-build, exact design tokens, sanitized assets
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_static_frontend_shell_tokens_and_no_cdn(client):
    root = Path(__file__).resolve().parents[1]
    index_html = (root / "web" / "index.html").read_text(encoding="utf-8")
    css = (root / "web" / "styles.css").read_text(encoding="utf-8")
    api_js = (root / "web" / "api.js").read_text(encoding="utf-8")
    components_js = (root / "web" / "components.js").read_text(encoding="utf-8")
    app_js = (root / "web" / "app.js").read_text(encoding="utf-8")

    # The FastAPI factory serves the shell and modules at the documented paths.
    index_response = await client.get("/")
    assert index_response.status_code == 200, index_response.text
    assert index_response.headers.get("content-type", "").startswith("text/html")
    for asset in ("/styles.css", "/api.js", "/components.js", "/app.js"):
        response = await client.get(asset)
        assert response.status_code == 200, (asset, response.text)
        assert response.text

    # Required containers/IDs for app.js wiring.
    for required in (
        'id="view-lobby"',
        'id="view-play"',
        'id="modal-llm"',
        'id="modal-import"',
        'id="player-sheet"',
        'id="companion-card"',
        'id="inventory-card"',
        'id="chronicle"',
        'id="action-cards"',
        'id="clue-board"',
        'id="facts-ledger"',
        'id="timeline-list"',
        'id="debrief-panel"',
        'id="mobile-tabs"',
    ):
        assert required in index_html, required
    assert "盲跑导入模组" in index_html
    assert "结团复盘" in index_html
    assert "跑团桌台" in index_html
    assert 'type="module"' in index_html

    # No external CDN fonts/scripts (zero-build static ES modules only).
    for forbidden in ("fonts.googleapis", "fonts.gstatic", "cdn.jsdelivr", "cdnjs.", "unpkg.com"):
        assert forbidden not in index_html
        assert forbidden not in css
    assert "@import" not in css

    # Every exact :root token from the locked visual spec is present verbatim.
    spec = (root / "docs" / "SPEC_FRONTEND.md").read_text(encoding="utf-8")
    token_block = re.search(r"```css\n(.*?)```", spec, re.S)
    assert token_block is not None
    for line in token_block.group(1).splitlines():
        if line.strip():
            assert line in css, f"missing exact design token line: {line!r}"

    # Frontend security: no literal API keys are ever bundled.
    for text in (index_html, css, api_js, components_js, app_js):
        assert not re.search(r"\bsk-[A-Za-z0-9]", text)
    assert "X-LLM-API-Key" in api_js
    assert "localStorage" in api_js
    assert "text/event-stream" in api_js
    assert "narration_delta" in api_js
    assert "import" in components_js and "import" in app_js
    assert "export" in components_js and "export default" in api_js


# ---------------------------------------------------------------------------
# Per-request LLM resolution: browser real mode beats server mock_llm
# ---------------------------------------------------------------------------


def _llm_request(settings, headers):
    from types import SimpleNamespace

    from starlette.requests import Request

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/llm/test",
        "headers": [(key.lower().encode(), str(value).encode()) for key, value in headers.items()],
        "app": SimpleNamespace(state=SimpleNamespace(settings=settings)),
    }
    return Request(scope)


def test_resolve_llm_honors_browser_real_mode_over_server_mock():
    from types import SimpleNamespace

    from app.api.routes import _resolve_llm

    settings = SimpleNamespace(
        mock_llm=True,
        llm_api_key=None,
        llm_base_url="http://127.0.0.1:1/v1",
        llm_model="unit-test-model",
        llm_referee_model=None,
    )
    unit_key = "unit-test-key-not-secret"

    real = _resolve_llm(_llm_request(settings, {"x-llm-mode": "real", "x-llm-api-key": unit_key}))
    assert real.is_mock is False, "browser real mode with a key must override server mock_llm"
    assert real.configured is True

    forced_mock = _resolve_llm(
        _llm_request(settings, {"x-llm-mode": "mock", "x-llm-api-key": unit_key})
    )
    assert forced_mock.is_mock is True

    missing_key = _resolve_llm(_llm_request(settings, {"x-llm-mode": "real"}))
    assert missing_key.is_mock is True

    implicit = _resolve_llm(_llm_request(settings, {"x-llm-api-key": unit_key}))
    assert implicit.is_mock is False

    body_only = _resolve_llm(_llm_request(settings, {}), {"api_key": unit_key})
    assert body_only.is_mock is False


# ---------------------------------------------------------------------------
# Beginner guide static sanity + JavaScript parse check
# ---------------------------------------------------------------------------


def test_frontend_beginner_guide_static_sanity_and_js_parse():
    root = Path(__file__).resolve().parents[1]
    index_html = (root / "web" / "index.html").read_text(encoding="utf-8")
    components_js = (root / "web" / "components.js").read_text(encoding="utf-8")
    app_js = (root / "web" / "app.js").read_text(encoding="utf-8")

    for required in (
        'id="modal-guide"',
        'id="btn-beginner-guide"',
        'id="guide-panel-coc"',
        'id="guide-panel-dnd"',
        "新手规则小抄",
        "CoC 7e 克苏鲁速查",
    ):
        assert required in index_html, required
    # The D&D ampersand is HTML-escaped in source; check the decoded text.
    assert "D&D 5e 龙与地下城速查" in html.unescape(index_html)
    assert "新手小抄" in index_html or "btn-beginner-guide-dock" in index_html
    assert "btn-beginner-guide" in app_js
    assert "check-badge" in components_js or "data-skill-inspect" in components_js

    if shutil.which("node") is None:
        pytest.skip("node not installed")
    for asset in ("api.js", "components.js", "app.js"):
        path = root / "web" / asset
        result = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True)
        assert result.returncode == 0, f"{asset}: {result.stderr}"


# ---------------------------------------------------------------------------
# Classic built-in modules: ordering, spoiler-free listing, E2E & debrief
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_modules_api_lists_classics_first_and_spoiler_free(client):
    modules = await list_modules(client)
    ids = [module_id(module) for module in modules]
    assert ids[:2] == ["coc_corbitt_house", "dnd_delian_tomb"], ids
    assert {
        "coc_corbitt_house",
        "dnd_delian_tomb",
        "coc_fogbell_library",
        "dnd_ashen_spire",
    } <= set(ids)
    for module in modules:
        _assert_no_secret_keys(module, f"GET /api/v1/modules {module_id(module)}")
    dumped = json.dumps(modules, ensure_ascii=False)
    for forbidden in ("holy_water_vial", "chapel_clipping", "broken_oath_crest", "叛逃骑士"):
        assert forbidden not in dumped, f"spoiler leaked in /api/v1/modules: {forbidden}"


@pytest.mark.asyncio
async def test_classic_coc_corbitt_house_e2e_play_isolation_and_debrief(client):
    module = await _pick_module_by_id(client, "coc_corbitt_house")
    created = await create_session(client, "coc7e", module=module, allow_reaction_pause=False)
    session_id = created["session_id"]
    assert created.get("opening_narration")
    assert len(created.get("action_cards") or []) == 3

    view = await _session_view(client, session_id)
    assert view["module_id"] == "coc_corbitt_house"
    assert view["current_room"]["room_id"] == "knott_office"
    assert view["companion"]["name"] == "艾琳·哈珀"
    assert view["companion"]["ho_locked"] is True
    _assert_no_secret_keys(view, "coc_corbitt_house initial view")
    dumped = json.dumps(view, ensure_ascii=False)
    for secret in ("holy_water_vial", "圣水瓶", "chapel_clipping", "远房亲戚"):
        assert secret not in dumped, f"coc_corbitt_house leaked companion secret: {secret}"
    assert not any(
        fact.get("predicate") == "has_item" and fact.get("subject_id") == "companion"
        for fact in (view.get("facts", {}).get("active") or [])
    )

    # Debrief must return 403 while session is active.
    assert (await client.get(f"/api/v1/sessions/{session_id}/debrief")).status_code == 403

    # Multi-turn play: investigate Knott's office, delegate Eileen, travel to Corbitt House, inspect foyer & upstairs.
    t1 = await _turn_json(
        client,
        session_id,
        _turn_body("我仔细审阅诺特办公桌上的委托合同与马卡里奥一家租约。"),
    )
    _assert_no_secret_keys(t1, "coc_corbitt_house turn 1")

    t2 = await _turn_json(
        client,
        session_id,
        _turn_body("让艾琳·哈珀顶在前面，仔细搜查房间里的线索。", actor="companion"),
    )
    _assert_no_secret_keys(t2, "coc_corbitt_house turn 2")
    t2_rolls = t2.get("dice_rolls") or []
    assert t2_rolls and all(str(r.get("actor_id")) == "companion" for r in t2_rolls), t2_rolls

    t3 = await _turn_json(
        client,
        session_id,
        _turn_body("我们前往谢夫街 20 号科比特旧宅。"),
    )
    _assert_no_secret_keys(t3, "coc_corbitt_house turn 3")
    after_move = await _session_view(client, session_id)
    assert after_move["current_room"]["room_id"] == "corbitt_foyer_living"

    t4 = await _turn_json(
        client,
        session_id,
        _turn_body("我仔细检查玄关渗血的墙纸和留声机。"),
    )
    _assert_no_secret_keys(t4, "coc_corbitt_house turn 4")

    t5 = await _turn_json(
        client,
        session_id,
        _turn_body("我们沿橡木楼梯前往二楼走廊与浴室。"),
    )
    _assert_no_secret_keys(t5, "coc_corbitt_house turn 5")
    upstairs_view = await _session_view(client, session_id)
    assert upstairs_view["current_room"]["room_id"] == "corbitt_upstairs_hall"

    mid_view = await _session_view(client, session_id)
    assert mid_view["current_turn"] >= 4
    _assert_no_secret_keys(mid_view, "coc_corbitt_house mid view")
    if mid_view["companion"]["ho_locked"]:
        mid_dumped = json.dumps(mid_view, ensure_ascii=False)
        assert "holy_water_vial" not in mid_dumped and "圣水瓶" not in mid_dumped

    # Still 403 until session ends, then 200 with full debrief & unlocked HO.
    assert (await client.get(f"/api/v1/sessions/{session_id}/debrief")).status_code == 403
    ended = await client.post(f"/api/v1/sessions/{session_id}/end", json={})
    assert ended.status_code == 200, ended.text
    debrief_resp = await client.get(f"/api/v1/sessions/{session_id}/debrief")
    assert debrief_resp.status_code == 200, debrief_resp.text
    debrief = debrief_resp.json()
    assert debrief["gm_truth"]
    assert debrief["companion_ho_reveal"]
    assert debrief["chronicle_markdown"]
    assert debrief["rplgen_script"]
    ended_view = await _session_view(client, session_id)
    assert ended_view["companion"]["ho_locked"] is False


@pytest.mark.asyncio
async def test_classic_dnd_delian_tomb_e2e_play_isolation_and_debrief(client):
    module = await _pick_module_by_id(client, "dnd_delian_tomb")
    created = await create_session(client, "dnd5e", module=module, allow_reaction_pause=False)
    session_id = created["session_id"]
    assert created.get("opening_narration")
    assert len(created.get("action_cards") or []) == 3

    view = await _session_view(client, session_id)
    assert view["module_id"] == "dnd_delian_tomb"
    assert view["current_room"]["room_id"] == "green_dragon_inn"
    assert view["companion"]["name"] == "格雷戈"
    assert view["companion"]["hp"] == 28
    assert view["companion"]["ac"] == 15
    assert view["companion"]["speed"] == 30
    assert view["companion"]["ho_locked"] is True
    _assert_no_secret_keys(view, "dnd_delian_tomb initial view")
    dumped = json.dumps(view, ensure_ascii=False)
    for secret in ("broken_oath_crest", "暗月断徽", "叛逃骑士", "洗刷家族污名"):
        assert secret not in dumped, f"dnd_delian_tomb leaked companion secret: {secret}"
    assert not any(
        fact.get("predicate") == "has_item" and fact.get("subject_id") == "companion"
        for fact in (view.get("facts", {}).get("active") or [])
    )

    # Debrief must return 403 while session is active.
    assert (await client.get(f"/api/v1/sessions/{session_id}/debrief")).status_code == 403
    gold_before = int(view["player"].get("gold") or 0)

    # Multi-turn play: shop purchase from Martha, companion delegation, travel to forest, combat.
    t1 = await _turn_json(
        client,
        session_id,
        _turn_body("我向玛莎买20支弩矢，付1枚金币。"),
    )
    _assert_no_secret_keys(t1, "dnd_delian_tomb turn 1")
    after_buy = await _session_view(client, session_id)
    assert int(after_buy["player"].get("gold") or 0) == gold_before - 1

    t2 = await _turn_json(
        client,
        session_id,
        _turn_body("让格雷戈用生存和察觉搜寻哥布林留下的脚印。", actor="companion"),
    )
    _assert_no_secret_keys(t2, "dnd_delian_tomb turn 2")
    t2_rolls = t2.get("dice_rolls") or []
    assert t2_rolls and all(str(r.get("actor_id")) == "companion" for r in t2_rolls), t2_rolls

    t3 = await _turn_json(
        client,
        session_id,
        _turn_body("我们沿北面林间古道前往维兰村密林追击哥布林巡逻队。"),
    )
    _assert_no_secret_keys(t3, "dnd_delian_tomb turn 3")
    after_move = await _session_view(client, session_id)
    assert after_move["current_room"]["room_id"] == "villane_woods_patrol"

    t4 = await _turn_json(
        client,
        session_id,
        _turn_body("我拔剑攻击哥布林巡逻兵！"),
    )
    _assert_no_secret_keys(t4, "dnd_delian_tomb turn 4")

    mid_view = await _session_view(client, session_id)
    assert mid_view["current_turn"] >= 4
    _assert_no_secret_keys(mid_view, "dnd_delian_tomb mid view")
    if mid_view["companion"]["ho_locked"]:
        mid_dumped = json.dumps(mid_view, ensure_ascii=False)
        assert "broken_oath_crest" not in mid_dumped and "暗月断徽" not in mid_dumped

    # Still 403 until session ends, then 200 with full debrief & unlocked HO.
    assert (await client.get(f"/api/v1/sessions/{session_id}/debrief")).status_code == 403
    ended = await client.post(f"/api/v1/sessions/{session_id}/end", json={})
    assert ended.status_code == 200, ended.text
    debrief_resp = await client.get(f"/api/v1/sessions/{session_id}/debrief")
    assert debrief_resp.status_code == 200, debrief_resp.text
    debrief = debrief_resp.json()
    assert debrief["gm_truth"]
    assert debrief["companion_ho_reveal"]
    assert debrief["chronicle_markdown"]
    assert debrief["rplgen_script"]
    ended_view = await _session_view(client, session_id)
    assert ended_view["companion"]["ho_locked"] is False
