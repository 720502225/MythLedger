"""Optional MySQL 8.4 parity tests.

These tests are skipped unless ``MYSQL_TEST_URL`` is explicitly provided.
They never contain credentials: the DSN comes only from the environment, e.g.

    MYSQL_TEST_URL='mysql+aiomysql://user:pass@127.0.0.1:3306/mythledger_test' \
        pytest tests/test_mysql_parity.py

The exact same repository exercise runs on MySQL and on a throw-away SQLite
file; both summaries must match.
"""

from __future__ import annotations

import json
import os

import pytest

MYSQL_URL = os.environ.get("MYSQL_TEST_URL", "").strip()

pytestmark = [
    pytest.mark.mysql,
    pytest.mark.skipif(
        not MYSQL_URL,
        reason="MYSQL_TEST_URL is not set (MySQL parity tests are opt-in)",
    ),
]


def _normalize_mysql_url(url: str) -> str:
    if url.startswith("mysql://"):
        return "mysql+aiomysql://" + url[len("mysql://") :]
    return url


PARITY_MODULE = {
    "id": "parity_mod",
    "title": "Parity Vault",
    "ruleset": "coc7e",
    "teaser": "A deterministic parity probe.",
    "recommended_skills": ["侦查", "图书馆使用"],
    "estimated_turns": 5,
    "gm_truth": "PARITY_SECRET_TRUTH",
    "start_room": "lobby",
    "rooms": [
        {
            "room_id": "lobby",
            "name": "Lobby",
            "description": "Stone floor.",
            "exits": [{"to_room_id": "office", "name": "Office", "locked": False}],
            "objects": [],
        },
        {
            "room_id": "office",
            "name": "Office",
            "description": "Dusty desk.",
            "exits": [{"to_room_id": "lobby", "name": "Lobby", "locked": False}],
            "objects": [],
        },
    ],
    "clues": [
        {
            "clue_id": "c1",
            "title": "Ledger",
            "summary": "The值班簿 records a midnight loan.",
            "tier": "surface",
            "is_core": True,
            "room_id": "lobby",
            "secret_keywords": ["PARITY_SECRET_TRUTH"],
        }
    ],
    "npcs": [],
    "clocks": [{"clock_id": "doom", "title": "Doom", "max_ticks": 6}],
    "endings": [
        {"ending_id": "true_end", "kind": "true_end", "title": "True", "summary": ""},
        {"ending_id": "normal_end", "kind": "normal_end", "title": "Normal", "summary": ""},
        {"ending_id": "bad_end", "kind": "bad_end", "title": "Bad", "summary": ""},
    ],
    "core_clue_ids": ["c1"],
    "starting_inventory": [],
    "fallback_storylets": [{"id": "fallback", "text": "The值班簿 falls open."}],
}


async def _exercise(db_url: str) -> dict:
    """Run module/session/event/snapshot/fork/history parity operations."""

    from app.memory.db import Database
    from app.memory.repository import Repository

    db = Database(db_url)
    await db.init()
    repo = Repository(db)
    try:
        # ---- Module CRUD -------------------------------------------------
        created_module = await repo.seed_module(PARITY_MODULE, is_builtin=False)
        assert created_module.id == "parity_mod"
        fetched_module = await repo.get_module("parity_mod")
        assert fetched_module is not None
        assert fetched_module.title == "Parity Vault"

        updated = dict(PARITY_MODULE)
        updated["title"] = "Parity Vault Updated"
        await repo.seed_module(updated, is_builtin=False)
        refetched = await repo.get_module("parity_mod")
        assert refetched is not None and refetched.title == "Parity Vault Updated"
        modules = await repo.list_modules()
        assert len([module for module in modules if module.id == "parity_mod"]) == 1

        # ---- Drafts ------------------------------------------------------
        saved_draft = await repo.save_draft("parity", {"step": 1, "name": "陈默"})
        assert saved_draft.get("payload", {}).get("step") == 1 or saved_draft.get("step") == 1
        loaded_draft = await repo.get_draft("parity")
        assert loaded_draft is not None

        # ---- Custom rulebook CRUD ----------------------------------------
        from app.memory.models import RulebookChunkRow, RulebookRow

        rulebook_meta = {
            "rulebook_id": "parity_rulebook",
            "title": "Parity Keeper Notes",
            "ruleset": "coc7e",
            "source_type": "md",
            "filename": "parity_keeper.md",
            "page_count": 3,
            "chapters": ["Chapter 1: Docks", "Chapter 2: Rites"],
        }
        rulebook_chunks = [
            {
                "chapter": "Chapter 1: Docks",
                "page_num": 1,
                "chunk_index": 0,
                "title": "Docks",
                "content": "The drowned dock reeks of brine. PARITY_RULEBOOK_KEY_ALPHA",
                "keywords": "dock brine PARITY_RULEBOOK_KEY_ALPHA",
            },
            {
                "chapter": "Chapter 2: Rites",
                "page_num": 2,
                "chunk_index": 1,
                "title": "Rites",
                "content": "The keeper rite opens with a bell. PARITY_RULEBOOK_KEY_BETA",
                "keywords": "rite bell PARITY_RULEBOOK_KEY_BETA",
            },
            {
                "chapter": "Chapter 2: Rites",
                "page_num": 2,
                "chunk_index": 2,
                "title": "Ruling",
                "content": "Outnumbered investigators gain a bonus die. PARITY_RULEBOOK_KEY_GAMMA",
                "keywords": "outnumbered bonus PARITY_RULEBOOK_KEY_GAMMA",
            },
        ]
        expected_char_count = sum(len(chunk["content"]) for chunk in rulebook_chunks)
        saved_rulebook = await repo.save_rulebook(rulebook_meta, rulebook_chunks)
        assert isinstance(saved_rulebook, RulebookRow)
        assert saved_rulebook.rulebook_id == "parity_rulebook"
        assert saved_rulebook.title == "Parity Keeper Notes"
        assert saved_rulebook.ruleset == "coc7e"
        assert saved_rulebook.source_type == "md"
        assert saved_rulebook.filename == "parity_keeper.md"
        assert saved_rulebook.page_count == 3
        assert saved_rulebook.chunk_count == 3
        assert saved_rulebook.char_count == expected_char_count
        saved_chapters = saved_rulebook.chapters_json or []
        if isinstance(saved_chapters, str):
            saved_chapters = json.loads(saved_chapters)
        assert list(saved_chapters) == ["Chapter 1: Docks", "Chapter 2: Rites"]

        fetched_rulebook = await repo.get_rulebook("parity_rulebook")
        assert fetched_rulebook is not None
        assert isinstance(fetched_rulebook, RulebookRow)
        assert fetched_rulebook.title == "Parity Keeper Notes"
        assert fetched_rulebook.chunk_count == 3

        listed_rulebooks = await repo.list_rulebooks()
        assert len([book for book in listed_rulebooks if book.rulebook_id == "parity_rulebook"]) == 1
        coc_rulebooks = await repo.list_rulebooks(ruleset="coc7e")
        dnd_rulebooks = await repo.list_rulebooks(ruleset="dnd5e")
        assert any(book.rulebook_id == "parity_rulebook" for book in coc_rulebooks)
        assert not any(book.rulebook_id == "parity_rulebook" for book in dnd_rulebooks)

        chunk_rows = await repo.list_rulebook_chunks(rulebook_id="parity_rulebook")
        assert len(chunk_rows) == 3
        assert all(isinstance(row, RulebookChunkRow) for row in chunk_rows)
        assert [row.chunk_index for row in chunk_rows] == [0, 1, 2]
        assert [row.page_num for row in chunk_rows] == [1, 2, 2]
        assert [row.title for row in chunk_rows] == ["Docks", "Rites", "Ruling"]
        assert all(row.rulebook_id == "parity_rulebook" for row in chunk_rows)
        assert all(row.ruleset == "coc7e" for row in chunk_rows)
        assert "PARITY_RULEBOOK_KEY_ALPHA" in chunk_rows[0].content
        assert "PARITY_RULEBOOK_KEY_BETA" in chunk_rows[1].keywords
        assert "PARITY_RULEBOOK_KEY_GAMMA" in chunk_rows[2].keywords
        assert [getattr(row, "source_book", None) for row in chunk_rows] == [
            "Parity Keeper Notes",
            "Parity Keeper Notes",
            "Parity Keeper Notes",
        ]

        filtered_chunks = await repo.list_rulebook_chunks(
            ruleset="coc7e", rulebook_id="parity_rulebook"
        )
        assert [row.chunk_index for row in filtered_chunks] == [0, 1, 2]
        assert await repo.list_rulebook_chunks(ruleset="dnd5e", rulebook_id="parity_rulebook") == []

        chunk_dicts = [repo.rulebook_chunk_to_dict(row) for row in chunk_rows]
        assert chunk_dicts[0]["page_num"] == 1
        assert chunk_dicts[0]["source_book"] == "Parity Keeper Notes"
        assert chunk_dicts[2]["chunk_index"] == 2
        assert "PARITY_RULEBOOK_KEY_GAMMA" in chunk_dicts[2]["content"]

        deleted_rulebook = await repo.delete_rulebook("parity_rulebook")
        assert deleted_rulebook is True
        assert await repo.get_rulebook("parity_rulebook") is None
        assert await repo.list_rulebook_chunks(rulebook_id="parity_rulebook") == []
        assert await repo.delete_rulebook("parity_rulebook") is False

        # ---- Session creation + snapshots + events ----------------------
        player_state = {
            "actor_id": "player",
            "name": "陈默",
            "ruleset": "coc7e",
            "hp": 12,
            "max_hp": 12,
            "san": 60,
            "max_san": 60,
            "gold": 10,
        }
        snapshot = {
            "player": player_state,
            "current_room_id": "lobby",
            "in_game_minutes": 1380,
            "npcs": {},
            "clocks": {"doom": {"clock_id": "doom", "title": "Doom", "ticks": 0, "max_ticks": 6}},
        }
        session = await repo.create_session(
            module_id="parity_mod",
            ruleset="coc7e",
            player_state=player_state,
            snapshot=snapshot,
            seed=1234,
        )
        assert session.status == "active"
        assert session.current_turn == 0
        listed = await repo.list_sessions(limit=10)
        assert any(row.id == session.id for row in listed)

        events_turn_1 = [
            {
                "event_type": "player_action",
                "actor_id": "player",
                "location_id": "lobby",
                "visibility": "public",
                "witness_ids_json": ["player"],
                "payload_json": {"player_input": "我调查染血的值班簿"},
            },
            {
                "event_type": "narration",
                "actor_id": "narrator",
                "location_id": "lobby",
                "visibility": "public",
                "witness_ids_json": ["player"],
                "payload_json": {"text": "值班簿上有一行被血洇开的签名。"},
            },
        ]
        facts = [
            {
                "predicate": "door_locked",
                "subject_id": "lobby",
                "object_val": "office",
                "meta_json": {"key_or_dc": "brass_key"},
            }
        ]
        state_turn_1 = dict(snapshot)
        state_turn_1["current_room_id"] = "office"
        state_turn_1["turn_number"] = 1
        committed = await repo.commit_turn(
            session.id,
            1,
            events=events_turn_1,
            state=state_turn_1,
            facts=facts,
            turn_summary="turn 1",
            ref_pointers=["[ref:turn_1]"],
        )
        assert committed.current_turn == 1
        assert committed.state_revision >= 1

        events = await repo.get_events(session.id, turn_seq=1, public_only=True)
        assert len(events) >= 2
        active_facts = await repo.get_active_facts(session.id)
        assert any(fact.get("predicate") == "door_locked" for fact in active_facts)

        snap1 = await repo.get_snapshot(session.id, 1)
        assert snap1 is not None
        assert snap1.get("current_room_id") == "office"
        turns = await repo.list_snapshot_turns(session.id)
        assert 1 in turns

        events_turn_2 = [
            {
                "event_type": "player_action",
                "actor_id": "player",
                "location_id": "office",
                "visibility": "public",
                "witness_ids_json": ["player"],
                "payload_json": {"player_input": "我翻开值班簿的第二页"},
            }
        ]
        state_turn_2 = dict(state_turn_1)
        state_turn_2["current_room_id"] = "lobby"
        state_turn_2["turn_number"] = 2
        await repo.commit_turn(
            session.id,
            2,
            events=events_turn_2,
            state=state_turn_2,
            turn_summary="turn 2",
        )
        assert 2 in await repo.list_snapshot_turns(session.id)

        # ---- Fork --------------------------------------------------------
        forked = await repo.fork_from_turn(session.id, 1)
        assert forked.id != session.id
        assert forked.forked_from_session_id == session.id
        assert forked.forked_at_turn == 1
        assert forked.current_turn == 1
        forked_snapshot = await repo.get_snapshot(forked.id, 1)
        assert forked_snapshot is not None

        # ---- Idempotency -------------------------------------------------
        cached = await repo.save_turn_request(session.id, "req-parity-1", {"ok": True, "n": 1})
        assert cached.get("ok") is True
        assert (await repo.get_turn_request(session.id, "req-parity-1") or {}).get("ok") is True

        # ---- Cold history ------------------------------------------------
        history = await repo.search_cold_history(session.id, "值班簿", limit=5)
        assert history, "cold-history search returned no results"
        for hit in history:
            assert "[ref:turn_" in str(hit.get("snippet") or "") or str(hit.get("ref", "")).startswith("turn_")

        # ---- Ending ------------------------------------------------------
        ended = await repo.set_status(
            session.id,
            "ended",
            ending_id="true_end",
            end_report={"gm_truth": "PARITY_SECRET_TRUTH", "chronicle_markdown": "# end"},
        )
        assert ended.status == "ended"
        assert ended.ending_id == "true_end"
        assert (ended.end_report_json or {}).get("gm_truth") == "PARITY_SECRET_TRUTH"

        return {
            "module_title": refetched.title,
            "module_count": len([module for module in modules if module.id == "parity_mod"]),
            "draft_step": (loaded_draft or {}).get("step")
            or (loaded_draft or {}).get("payload", {}).get("step"),
            "session_status": ended.status,
            "ending_id": ended.ending_id,
            "turn_count": committed.current_turn,
            "event_count": len(events),
            "has_snapshot": snap1 is not None,
            "snapshot_turns": sorted(await repo.list_snapshot_turns(session.id))[-2:],
            "forked_at": forked.forked_at_turn,
            "history_count": len(history),
            "history_ref": history[0].get("ref"),
            "idempotent": (await repo.get_turn_request(session.id, "req-parity-1") or {}).get("ok"),
            "rulebook": {
                "title": fetched_rulebook.title,
                "ruleset": fetched_rulebook.ruleset,
                "source_type": fetched_rulebook.source_type,
                "filename": fetched_rulebook.filename,
                "page_count": fetched_rulebook.page_count,
                "chunk_count": fetched_rulebook.chunk_count,
                "char_count": fetched_rulebook.char_count,
                "chapters": list(saved_chapters),
                "listed": len(
                    [book for book in listed_rulebooks if book.rulebook_id == "parity_rulebook"]
                ),
                "coc_filtered": any(
                    book.rulebook_id == "parity_rulebook" for book in coc_rulebooks
                ),
                "dnd_filtered_out": not any(
                    book.rulebook_id == "parity_rulebook" for book in dnd_rulebooks
                ),
                "chunk_indexes": [row.chunk_index for row in chunk_rows],
                "page_nums": [row.page_num for row in chunk_rows],
                "titles": [row.title for row in chunk_rows],
                "keywords": [row.keywords for row in chunk_rows],
                "source_books": [getattr(row, "source_book", None) for row in chunk_rows],
                "chunk_dict_page": chunk_dicts[0]["page_num"],
                "chunk_dict_source": chunk_dicts[0]["source_book"],
                "deleted": deleted_rulebook,
                "missing_after_delete": await repo.get_rulebook("parity_rulebook") is None,
                "remaining_chunks": len(
                    await repo.list_rulebook_chunks(rulebook_id="parity_rulebook")
                ),
                "delete_missing": await repo.delete_rulebook("parity_rulebook"),
            },
        }
    finally:
        try:
            await repo.close()
        finally:
            await db.dispose()


@pytest.mark.asyncio
async def test_mysql_repository_parity_with_sqlite(tmp_path):
    pytest.importorskip("aiomysql")
    pytest.importorskip("aiosqlite")

    sqlite_path = tmp_path / "parity.db"
    sqlite_url = f"sqlite+aiosqlite:///{sqlite_path.as_posix()}"
    sqlite_summary = await _exercise(sqlite_url)

    mysql_url = _normalize_mysql_url(MYSQL_URL)
    mysql_summary = await _exercise(mysql_url)

    # Everything observable through the repository must match.
    assert mysql_summary == sqlite_summary
    assert mysql_summary["forked_at"] == 1
    assert mysql_summary["history_count"] >= 1
    assert mysql_summary["event_count"] >= 2
    assert mysql_summary["has_snapshot"] is True


@pytest.mark.asyncio
async def test_mysql_facts_and_session_status_roundtrip():
    pytest.importorskip("aiomysql")

    from app.memory.db import Database
    from app.memory.repository import Repository

    db = Database(_normalize_mysql_url(MYSQL_URL))
    await db.init()
    repo = Repository(db)
    try:
        assert await db.ping() is True
        await repo.seed_module(PARITY_MODULE, is_builtin=False)
        session = await repo.create_session(
            module_id="parity_mod",
            ruleset="coc7e",
            player_state={"actor_id": "player", "name": "Parity", "ruleset": "coc7e", "hp": 5, "max_hp": 5},
            snapshot={"current_room_id": "lobby"},
        )
        await repo.commit_turn(
            session.id,
            1,
            events=[
                {
                    "event_type": "clock_tick",
                    "actor_id": "director",
                    "location_id": "lobby",
                    "visibility": "public",
                    "witness_ids_json": ["player"],
                    "payload_json": {"clock_id": "doom", "ticks": 1},
                }
            ],
            state={"current_room_id": "lobby", "turn_number": 1},
            facts=[
                {"predicate": "in_room", "subject_id": "player", "object_val": "lobby", "meta_json": {}}
            ],
        )
        facts = await repo.get_active_facts(session.id)
        assert any(fact.get("predicate") == "in_room" for fact in facts)
        assert (await repo.get_snapshot(session.id)) is not None
    finally:
        try:
            await repo.close()
        finally:
            await db.dispose()
