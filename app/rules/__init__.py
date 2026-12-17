"""MythLedger rules engine public API.

Dependency-safe surface used by the API, harness, verifier and frontend:
canonical models, crypto/seeded dice, CoC 7e & D&D 5e calculators, SRD
catalog/BM25 access, and the deterministic 14-op executor.
"""

from __future__ import annotations

from typing import Any

from . import coc7e, dice, dnd5e, executor, models, srd_data
from .coc7e import (
    apply_coc_age_modifiers,
    build_pending_reaction,
    damage_bonus_build,
    derive_coc7e,
    growth_roll,
    luck_spend_cost,
    luck_spend_eligibility,
    parse_san_loss,
    push_eligible,
    push_roll,
    resolve_skill_target,
    san_check,
    skill_thresholds,
    spend_luck,
    temporary_madness_condition,
    temporary_madness_trigger,
)
from .coc7e import derive_stats as derive_coc_stats
from .coc7e import get_skill_value as coc_skill_value
from .coc7e import movement as coc_movement
from .dice import (
    coc_success,
    coc_tier,
    make_rng,
    roll_d20_dnd,
    roll_d100_coc,
    roll_dice,
    roll_expression,
)
from .dnd5e import (
    ability_modifier,
    actor_skill_modifier,
    actor_spellcasting,
    armor_class,
    calculate_ac,
    can_reach,
    concentration_check,
    concentration_dc,
    death_save_outcome,
    derive_dnd5e,
    is_standard_array,
    long_rest,
    normalize_zone,
    point_buy_cost,
    proficiency_bonus,
    resolve_class,
    resolve_race,
    roll_attack,
    roll_death_save,
    roll_saving_throw,
    short_rest,
    spell_attack_bonus,
    spell_save_dc,
    spell_slots_for,
    validate_point_buy,
    zone_distance,
)
from .dnd5e import roll_skill_check as dnd_roll_skill_check
from .executor import RulesExecutor, execute, execute_all, execute_op, execute_ops, tick_conditions
from .models import (
    ATOMIC_OPS,
    ActionOp,
    AtomicOp,
    AtomicOpType,
    CharacterSheet,
    CharacterState,
    ClockState,
    CompanionState,
    ConditionState,
    DiceResult,
    DiceRollResult,
    InteractiveObjectState,
    InventoryItem,
    NPCState,
    OpExecutionResult,
    PendingReaction,
    PlayerState,
    RulesetKind,
    SessionState,
)
from .srd_data import (
    class_resource_spec,
    get_catalog,
    get_class,
    get_coc_monster,
    get_coc_spell,
    get_item,
    get_occupation,
    get_race,
    get_skill,
    get_spell,
    list_coc_age_modifiers,
    list_coc_monsters,
    list_coc_spells,
    normalize_ruleset,
    search_srd,
    validate_skill_ability,
)


def derive_character(ruleset: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Dispatch to the authentic CoC 7e or D&D 5e derived-sheet builder."""

    key = normalize_ruleset(ruleset)
    if key == "coc7e":
        return derive_coc7e(payload or {})
    return derive_dnd5e(payload or {})


__all__ = [
    # submodules
    "coc7e", "dice", "dnd5e", "executor", "models", "srd_data",
    # models
    "ATOMIC_OPS", "ActionOp", "AtomicOp", "AtomicOpType", "CharacterSheet",
    "CharacterState", "ClockState", "CompanionState", "ConditionState",
    "DiceResult", "DiceRollResult", "InteractiveObjectState", "InventoryItem",
    "NPCState", "OpExecutionResult", "PendingReaction", "PlayerState",
    "RulesetKind", "SessionState",
    # dice
    "coc_success", "coc_tier", "make_rng", "roll_d100_coc", "roll_d20_dnd",
    "roll_dice", "roll_expression",
    # CoC
    "apply_coc_age_modifiers", "build_pending_reaction", "coc_movement", "coc_skill_value",
    "damage_bonus_build", "derive_coc7e", "derive_coc_stats", "growth_roll",
    "luck_spend_cost", "luck_spend_eligibility", "parse_san_loss",
    "push_eligible", "push_roll", "resolve_skill_target", "san_check",
    "skill_thresholds", "spend_luck", "temporary_madness_condition",
    "temporary_madness_trigger",
    # D&D
    "ability_modifier", "actor_skill_modifier", "actor_spellcasting",
    "armor_class", "calculate_ac", "can_reach", "concentration_check",
    "concentration_dc", "death_save_outcome", "derive_dnd5e",
    "dnd_roll_skill_check", "is_standard_array", "long_rest", "normalize_zone",
    "point_buy_cost", "proficiency_bonus", "resolve_class", "resolve_race",
    "roll_attack", "roll_death_save", "roll_saving_throw", "short_rest",
    "spell_attack_bonus", "spell_save_dc", "spell_slots_for",
    "validate_point_buy", "zone_distance",
    # SRD + derivation + executor
    "class_resource_spec", "get_catalog", "get_class", "get_coc_monster",
    "get_coc_spell", "get_item", "get_occupation", "get_race",
    "get_skill", "get_spell", "list_coc_age_modifiers", "list_coc_monsters",
    "list_coc_spells", "normalize_ruleset", "search_srd",
    "validate_skill_ability", "derive_character", "RulesExecutor",
    "execute", "execute_all", "execute_op", "execute_ops", "tick_conditions",
]
