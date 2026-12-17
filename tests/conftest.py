"""Shared pytest fixtures for MythLedger.

All tests run without network access and without real LLM keys:
* SQLite temp database (never MySQL) unless a MySQL URL is explicitly provided;
* in-memory Redis fallback (`REDIS_URL=memory://`);
* deterministic Mock LLM;
* no `LLM_API_KEY` / `OPENAI_API_KEY` in the environment before app import.
"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Safe test environment. This must run BEFORE any `app.*` import.
# ---------------------------------------------------------------------------
os.environ.pop("LLM_API_KEY", None)
os.environ.pop("OPENAI_API_KEY", None)
os.environ.pop("DEEPSEEK_API_KEY", None)
os.environ["STORAGE_BACKEND"] = "sqlite"
os.environ["REDIS_URL"] = "memory://"
os.environ["MOCK_LLM"] = "true"
os.environ["LLM_MODEL"] = "mock"
os.environ.pop("DATABASE_URL", None)

import httpx  # noqa: E402
import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "mysql: integration parity tests requiring MYSQL_TEST_URL"
    )


@pytest.fixture()
def settings(tmp_path: Path):
    """Fresh SQLite settings for a single test (fast, isolated)."""

    from app.config import Settings

    db_path = tmp_path / "mythledger_test.db"
    return Settings(
        storage_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{db_path.as_posix()}",
        sqlite_path=str(db_path),
        redis_url="memory://",
        mock_llm=True,
        llm_api_key=None,
    )


@pytest_asyncio.fixture()
async def app(settings):
    """Create the FastAPI app with a temp DB and enter its lifespan manually."""

    from app.main import create_app

    application = create_app(settings)
    async with application.router.lifespan_context(application):
        try:
            yield application
        finally:
            cache = getattr(application.state, "cache", None)
            if cache is not None and hasattr(cache, "close"):
                try:
                    await cache.close()
                except Exception:
                    pass
            db = getattr(application.state, "db", None)
            if db is not None and hasattr(db, "dispose"):
                try:
                    await db.dispose()
                except Exception:
                    pass


@pytest_asyncio.fixture()
async def client(app):
    transport = httpx.ASGITransport(app=app)
    timeout = httpx.Timeout(120.0, connect=30.0)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://testserver",
        timeout=timeout,
    ) as async_client:
        yield async_client


# ---------------------------------------------------------------------------
# Public-contract helpers (importable from tests: ``from conftest import ...``)
# ---------------------------------------------------------------------------


def unwrap_list(data: Any, *keys: str) -> list[Any]:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in keys:
            value = data.get(key)
            if isinstance(value, list):
                return value
        for container in ("data", "items", "results"):
            value = data.get(container)
            if isinstance(value, list):
                return value
            if isinstance(value, dict):
                for key in keys:
                    nested = value.get(key)
                    if isinstance(nested, list):
                        return nested
    return []


async def list_modules(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    response = await client.get("/api/v1/modules")
    assert response.status_code == 200, response.text
    return unwrap_list(response.json(), "modules")


async def pick_module(
    client: httpx.AsyncClient, ruleset: str = "coc7e", *, builtin_first: bool = True
) -> dict[str, Any]:
    modules = await list_modules(client)
    matching = [m for m in modules if str(m.get("ruleset", "")).lower() == ruleset.lower()]
    assert matching, f"no module for ruleset {ruleset!r}; modules={modules}"
    if builtin_first:
        for module in matching:
            if module.get("is_builtin") or module.get("builtin"):
                return module
    return matching[0]


def module_id(module: dict[str, Any]) -> str:
    return str(module.get("id") or module.get("module_id") or "")


def _unwrap_sheet(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {}
    for key in ("character", "sheet", "player"):
        nested = data.get(key)
        if isinstance(nested, dict):
            return nested
    return data


async def derive_sheet(
    client: httpx.AsyncClient,
    ruleset: str,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Ask the public derive endpoint for a fully valid CharacterState sheet."""

    if ruleset == "dnd5e":
        payload: dict[str, Any] = {
            "name": "测试冒险者",
            "class_id": "sorcerer",
            "race": "human",
            "level": 1,
            "attributes": {"STR": 8, "DEX": 13, "CON": 14, "INT": 10, "WIS": 12, "CHA": 15},
            "skills": {},
            "known_spells": ["fire_bolt", "magic_missile"],
        }
    else:
        payload = {
            "name": "测试调查员",
            "occupation": "私家侦探",
            "attributes": {
                "STR": 55,
                "CON": 60,
                "SIZ": 55,
                "DEX": 60,
                "APP": 50,
                "INT": 65,
                "POW": 55,
                "EDU": 70,
                "LUCK": 60,
            },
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
        }
    if overrides:
        payload.update(overrides)
    response = await client.post(f"/api/v1/rules/{ruleset}/derive", json=payload)
    assert response.status_code == 200, response.text
    sheet = _unwrap_sheet(response.json())
    assert isinstance(sheet, dict) and sheet, sheet
    sheet.setdefault("ruleset", ruleset)
    sheet.setdefault("name", payload["name"])
    return sheet


async def create_session(
    client: httpx.AsyncClient,
    ruleset: str = "coc7e",
    *,
    module: dict[str, Any] | None = None,
    sheet: dict[str, Any] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    module = module or await pick_module(client, ruleset)
    sheet = sheet or await derive_sheet(client, ruleset)
    body = {
        "module_id": module_id(module),
        "character_sheet": sheet,
        "enable_companion": True,
        "allow_reaction_pause": True,
    }
    body.update(extra)
    response = await client.post("/api/v1/sessions", json=body)
    assert response.status_code in (200, 201), response.text
    data = response.json()
    assert data.get("session_id") or data.get("session"), data
    return data


def parse_sse_block(block: str) -> dict[str, Any] | None:
    event_name = "message"
    event_id: str | None = None
    data_lines: list[str] = []
    for line in block.split("\n"):
        if not line or line.startswith(":"):
            continue
        field, _, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if field == "event":
            event_name = value.strip()
        elif field == "data":
            data_lines.append(value)
        elif field == "id":
            event_id = value.strip()
    if not data_lines:
        return None
    raw = "\n".join(data_lines)
    try:
        data: Any = json.loads(raw)
    except ValueError:
        data = raw
    return {"event": event_name, "data": data, "id": event_id, "raw": raw}


async def collect_sse(response: httpx.Response) -> list[dict[str, Any]]:
    """Parse an SSE response from httpx into ordered ``{event,data,id}`` dicts."""

    events: list[dict[str, Any]] = []
    buffer = ""
    async for chunk in response.aiter_text():
        buffer += chunk.replace("\r\n", "\n")
        while "\n\n" in buffer:
            block, buffer = buffer.split("\n\n", 1)
            parsed = parse_sse_block(block)
            if parsed:
                events.append(parsed)
    if buffer.strip():
        parsed = parse_sse_block(buffer)
        if parsed:
            events.append(parsed)
    return events


async def stream_post(
    client: httpx.AsyncClient,
    path: str,
    body: dict[str, Any] | None = None,
    *,
    headers: dict[str, str] | None = None,
) -> tuple[int, list[dict[str, Any]], str]:
    """POST expecting SSE. Returns (status, events, raw text-ish)."""

    request_headers = {"Accept": "text/event-stream", **(headers or {})}
    async with client.stream("POST", path, json=body or {}, headers=request_headers) as response:
        status = response.status_code
        if status != 200:
            text = await response.aread()
            return status, [], text.decode("utf-8", errors="replace")
        events = await collect_sse(response)
        return status, events, ""


async def stream_turn(
    client: httpx.AsyncClient, session_id: str, payload: dict[str, Any]
) -> tuple[int, list[dict[str, Any]], str]:
    return await stream_post(client, f"/api/v1/sessions/{session_id}/turns", payload)


async def stream_reaction(
    client: httpx.AsyncClient, session_id: str, choice: str
) -> tuple[int, list[dict[str, Any]], str]:
    return await stream_post(
        client, f"/api/v1/sessions/{session_id}/reaction", {"choice": choice}
    )


def event_names(events: list[dict[str, Any]]) -> list[str]:
    return [str(event.get("event")) for event in events]


def events_of(events: list[dict[str, Any]], *names: str) -> list[dict[str, Any]]:
    wanted = set(names)
    return [event for event in events if event.get("event") in wanted]


def first_event(events: list[dict[str, Any]], *names: str) -> dict[str, Any] | None:
    for event in events:
        if event.get("event") in names:
            return event
    return None


async def close_async_iterator(iterator: AsyncIterator[Any]) -> None:
    aclose = getattr(iterator, "aclose", None)
    if aclose is not None:
        await aclose()
