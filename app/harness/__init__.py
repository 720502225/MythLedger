"""MythLedger 4-stage harness: Referee, Executor/Verifier glue, Director,
public Narrator and eyewitness-isolated Companion, orchestrated by TurnPipeline.
"""
from __future__ import annotations

from .schemas import (
    ActionCard,
    CompanionResponse,
    DryRunReport,
    EndGameReport,
    RefereePlan,
    RefereeProposal,
    TurnOutcome,
    ValidationIssue,
)

__all__ = [
    "ActionCard",
    "CompanionAI",
    "CompanionResponse",
    "Director",
    "DryRunReport",
    "EndGameReport",
    "Narrator",
    "Referee",
    "RefereePlan",
    "RefereeProposal",
    "TurnOutcome",
    "TurnPipeline",
    "ValidationIssue",
]


def __getattr__(name: str):
    if name == "Referee":
        from .referee import Referee

        return Referee
    if name == "Director":
        from .director import Director

        return Director
    if name == "Narrator":
        from .narrator import Narrator

        return Narrator
    if name == "CompanionAI":
        from .companion import CompanionAI

        return CompanionAI
    if name == "TurnPipeline":
        from .pipeline import TurnPipeline

        return TurnPipeline
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
