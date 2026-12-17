"""Persistence and cache layer for MythLedger.

Exports are lazy so that importing ``app.memory`` never forces a database or
redis dependency at module import time (useful for pure unit tests).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from app.memory.cache import Cache, create_cache
    from app.memory.db import Database, get_database
    from app.memory.models import (
        Base,
        CharacterVault,
        Draft,
        Module,
        Session,
        SessionSnapshot,
        TurnEvent,
        TurnRequest,
        WorldFactEdge,
    )
    from app.memory.repository import Repository

__all__ = [
    "Base",
    "Cache",
    "CharacterVault",
    "Database",
    "Draft",
    "Module",
    "Repository",
    "Session",
    "SessionSnapshot",
    "TurnEvent",
    "TurnRequest",
    "WorldFactEdge",
    "create_cache",
    "get_database",
]

_LAZY = {
    "Base": ("app.memory.models", "Base"),
    "Module": ("app.memory.models", "Module"),
    "CharacterVault": ("app.memory.models", "CharacterVault"),
    "Draft": ("app.memory.models", "Draft"),
    "Session": ("app.memory.models", "Session"),
    "TurnEvent": ("app.memory.models", "TurnEvent"),
    "WorldFactEdge": ("app.memory.models", "WorldFactEdge"),
    "SessionSnapshot": ("app.memory.models", "SessionSnapshot"),
    "TurnRequest": ("app.memory.models", "TurnRequest"),
    "Database": ("app.memory.db", "Database"),
    "get_database": ("app.memory.db", "get_database"),
    "Repository": ("app.memory.repository", "Repository"),
    "Cache": ("app.memory.cache", "Cache"),
    "create_cache": ("app.memory.cache", "create_cache"),
}


def __getattr__(name: str):
    target = _LAZY.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr = target
    from importlib import import_module

    return getattr(import_module(module_name), attr)
