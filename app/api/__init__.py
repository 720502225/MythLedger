"""FastAPI REST + SSE API package for MythLedger."""
from __future__ import annotations

from .schemas import (
    CreateSessionRequest,
    EndSessionRequest,
    ForkRequest,
    LLMTestRequest,
    ReactionRequest,
    TurnRequest,
    VaultSaveRequest,
)

__all__ = [
    "CreateSessionRequest",
    "EndSessionRequest",
    "ForkRequest",
    "LLMTestRequest",
    "ReactionRequest",
    "TurnRequest",
    "VaultSaveRequest",
    "router",
]


def __getattr__(name: str):
    if name == "router":
        from .routes import router

        return router
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
