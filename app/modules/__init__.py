"""Playable modules: strict blueprints, built-ins and the blind-run compiler."""
from __future__ import annotations

from app.verifier.module_audit import AuditReport, audit_blueprint, audit_module

from .builtin import BUILTIN_MODULES, get_builtin_module, get_builtin_modules
from .compiler import (
    compile_module,
    extract_text,
    public_preview,
    sanitize_public_preview,
)
from .openings import (
    resolve_opening_messages,
    resolve_opening_narration,
)
from .schema import (
    ClockSpec,
    ClueSpec,
    ClueTier,
    CompanionSpec,
    EndingKind,
    EndingSpec,
    ExitSpec,
    ModuleBlueprint,
    NPCBlueprint,
    ObjectSpec,
    OpeningMessage,
    RoomSpec,
    RulesetKind,
    ShopItemSpec,
    module_to_dict,
)

__all__ = [
    "RulesetKind",
    "ClueTier",
    "EndingKind",
    "ExitSpec",
    "ObjectSpec",
    "RoomSpec",
    "ClueSpec",
    "ShopItemSpec",
    "NPCBlueprint",
    "CompanionSpec",
    "ClockSpec",
    "EndingSpec",
    "OpeningMessage",
    "ModuleBlueprint",
    "module_to_dict",
    "BUILTIN_MODULES",
    "get_builtin_modules",
    "get_builtin_module",
    "resolve_opening_messages",
    "resolve_opening_narration",
    "AuditReport",
    "audit_blueprint",
    "audit_module",
    "compile_module",
    "extract_text",
    "public_preview",
    "sanitize_public_preview",
]
