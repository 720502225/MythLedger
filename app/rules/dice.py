"""Deterministic / cryptographically fair dice roller for MythLedger.

* Unseeded rolls use :class:`secrets.SystemRandom` (OS CSPRNG, ``os.urandom``).
* Passing an integer ``seed`` makes every call reproducible for replay/tests.
* Returned dicts are directly valid inputs for ``models.DiceRollResult``.
"""

from __future__ import annotations

import random
import re
import secrets
from typing import Any

_DICE_EXPR_RE = re.compile(r"^\s*(\d*)\s*[dD]\s*(\d+)\s*(?:([+-])\s*(\d+)\s*)?$")
_MULTI_TERM_RE = re.compile(r"([+-]?)\s*(?:(\d*)\s*[dD]\s*(\d+)|(\d+))")
_CONST_EXPR_RE = re.compile(r"^\s*([+-]?\d+)\s*$")

_COC_CRITICAL_TIERS = {"critical", "extreme", "hard", "regular"}


def make_rng(seed: int | None = None) -> random.Random:
    """Return a deterministic RNG for an int seed, else a CSPRNG.

    ``secrets.SystemRandom`` is backed by the operating system CSPRNG and is
    suitable for real tabletop play where dice must not be predictable.
    """

    if seed is None:
        return secrets.SystemRandom()
    if isinstance(seed, bool):  # bool is an int subclass; keep it meaningful
        seed = int(seed)
    try:
        return random.Random(int(seed))
    except (TypeError, ValueError) as exc:  # pragma: no cover - defensive
        raise ValueError(f"seed must be an int, got {seed!r}") from exc


def _result(**kwargs: Any) -> dict[str, Any]:
    """Build a fully-populated DiceRollResult-compatible dict."""

    base: dict[str, Any] = {
        "dice_expr": "",
        "rolls": [],
        "kept": 0,
        "total": 0,
        "target": None,
        "tier": "",
        "success": False,
        "critical": False,
        "fumble": False,
        "actor_id": "player",
        "skill": None,
        "kind": "check",
        "is_hidden": False,
        "label": "",
        "details": {},
    }
    base.update(kwargs)
    return base


def _expr(count: int, sides: int, modifier: int) -> str:
    text = f"{count}d{sides}"
    if modifier:
        text += f"{modifier:+d}"
    return text


def roll_dice(count: int, sides: int, modifier: int = 0, *, seed: int | None = None) -> dict[str, Any]:
    """Roll ``count`` dice with ``sides`` sides and add ``modifier``."""

    count = int(count)
    sides = int(sides)
    modifier = int(modifier)
    if count < 1 or count > 200:
        raise ValueError("dice count must be between 1 and 200")
    if sides < 2 or sides > 1000:
        raise ValueError("dice sides must be between 2 and 1000")

    rng = make_rng(seed)
    rolls = [rng.randint(1, sides) for _ in range(count)]
    kept = sum(rolls)
    total = kept + modifier
    return _result(
        dice_expr=_expr(count, sides, modifier),
        rolls=rolls,
        kept=kept,
        total=total,
        details={"count": count, "sides": sides, "modifier": modifier},
    )


def roll_expression(expr: str, *, seed: int | None = None) -> dict[str, Any]:
    """Roll a single- or multi-term dice expression (e.g. ``2d6+3``, ``1d8+1d6+3``, ``2d6+1d4-1``).

    A bare integer (``"4"``) is accepted as a constant result.
    """

    if not isinstance(expr, str) or not expr.strip():
        raise ValueError("dice expression must be a non-empty string")
    cleaned = expr.strip()
    match = _DICE_EXPR_RE.match(cleaned)
    if match:
        count_text, sides_text, sign, mod_text = match.groups()
        count = int(count_text) if count_text else 1
        sides = int(sides_text)
        modifier = int(mod_text) * (-1 if sign == "-" else 1) if mod_text else 0
        result = roll_dice(count, sides, modifier, seed=seed)
        result["dice_expr"] = cleaned
        result["details"] = {
            "count": count,
            "sides": sides,
            "modifier": modifier,
            "raw_expression": cleaned,
        }
        return result

    constant = _CONST_EXPR_RE.match(cleaned)
    if constant:
        value = int(constant.group(1))
        return _result(
            dice_expr=cleaned,
            rolls=[],
            kept=value,
            total=value,
            details={"constant": value},
        )

    # Multi-term dice expression such as "1d8+1d6+3" or "2d6+1d4-1".
    compact = re.sub(r"\s+", "", cleaned)
    cursor = 0
    terms: list[tuple[str, int, int, int]] = []
    while cursor < len(compact):
        term_match = _MULTI_TERM_RE.match(compact, cursor)
        if not term_match or term_match.start() != cursor:
            raise ValueError(f"unsupported dice expression: {expr!r}")
        sign_str, count_text, sides_text, flat_text = term_match.groups()
        if cursor > 0 and not sign_str:
            raise ValueError(f"unsupported dice expression: {expr!r}")
        sign = -1 if sign_str == "-" else 1
        if sides_text is not None:
            count = int(count_text) if count_text else 1
            sides = int(sides_text)
            if count < 1 or count > 200:
                raise ValueError("dice count must be between 1 and 200")
            if sides < 2 or sides > 1000:
                raise ValueError("dice sides must be between 2 and 1000")
            terms.append(("dice", sign, count, sides))
        else:
            terms.append(("flat", sign, int(flat_text), 0))
        cursor = term_match.end()
    if not terms:
        raise ValueError(f"unsupported dice expression: {expr!r}")

    rng = make_rng(seed)
    all_rolls: list[int] = []
    dice_sum = 0
    modifier_sum = 0
    term_details: list[dict[str, Any]] = []
    for kind, sign, count, sides in terms:
        if kind == "dice":
            rolls = [rng.randint(1, sides) for _ in range(count)]
            subtotal = sum(rolls) * sign
            dice_sum += subtotal
            all_rolls.extend(rolls if sign > 0 else [-r for r in rolls])
            term_details.append({"kind": "dice", "sign": sign, "count": count, "sides": sides, "rolls": rolls})
        else:
            modifier_sum += sign * count
            term_details.append({"kind": "flat", "sign": sign, "value": count})
    total = dice_sum + modifier_sum
    return _result(
        dice_expr=cleaned,
        rolls=all_rolls,
        kept=dice_sum,
        total=total,
        details={
            "modifier": modifier_sum,
            "terms": term_details,
            "raw_expression": cleaned,
        },
    )


def coc_tier(total: int, skill: int) -> str:
    """Official CoC 7e success tiers for a 1D100 roll vs a skill value."""

    total = int(total)
    skill = int(skill)
    if total == 1 or (skill >= 50 and 1 <= total <= 5):
        return "critical"
    if total == 100 or (skill < 50 and 96 <= total <= 100):
        return "fumble"
    if skill > 0 and total <= skill // 5:
        return "extreme"
    if skill > 0 and total <= skill // 2:
        return "hard"
    if total <= skill:
        return "regular"
    return "fail"


def coc_success(tier: str) -> bool:
    return tier in _COC_CRITICAL_TIERS


def _coc_candidate_total(tens: int, units: int) -> int:
    total = tens * 10 + units
    # Percentile dice: 00 + 0 reads as 100, but 30 + 0 reads as 30.
    return 100 if total == 0 else total


def roll_d100_coc(
    skill: int,
    *,
    bonus_penalty: int = 0,
    seed: int | None = None,
) -> dict[str, Any]:
    """Roll 1D100 with CoC bonus (positive) / penalty (negative) tens dice.

    ``bonus_penalty`` is clamped to ``-2..+2``.  Bonus dice keep the lowest
    resulting percentile value, penalty dice keep the highest.  Only the tens
    die is duplicated; the units die is always a single d10 (0-9).
    """

    skill = int(skill)
    bp = max(-2, min(2, int(bonus_penalty or 0)))
    rng = make_rng(seed)

    tens_dice = [rng.randint(0, 9) for _ in range(1 + abs(bp))]
    units = rng.randint(0, 9)
    candidates = [_coc_candidate_total(t, units) for t in tens_dice]
    if bp > 0:
        total = min(candidates)
    elif bp < 0:
        total = max(candidates)
    else:
        total = candidates[0]

    tier = coc_tier(total, skill)
    label = ""
    if bp:
        label = f"{'奖励' if bp > 0 else '惩罚'}骰×{abs(bp)}"
    return _result(
        dice_expr="1d100",
        rolls=candidates,
        kept=total,
        total=total,
        target=skill,
        tier=tier,
        success=coc_success(tier),
        critical=(tier == "critical"),
        fumble=(tier == "fumble"),
        label=label,
        details={
            "bonus_penalty": bp,
            "tens_candidates": tens_dice,
            "units": units,
            "skill": skill,
            "thresholds": {
                "extreme": skill // 5,
                "hard": skill // 2,
                "regular": skill,
            },
        },
    )


_ADV_ALIASES = {
    "advantage": "advantage",
    "adv": "advantage",
    "a": "advantage",
    "优势": "advantage",
    "有利": "advantage",
    "disadvantage": "disadvantage",
    "disadv": "disadvantage",
    "dis": "disadvantage",
    "d": "disadvantage",
    "劣势": "disadvantage",
    "不利": "disadvantage",
    "normal": "normal",
    "none": "normal",
    "flat": "normal",
    "普通": "normal",
    "": "normal",
}


def roll_d20_dnd(
    *,
    modifier: int = 0,
    advantage: str = "normal",
    dc: int | None = None,
    seed: int | None = None,
) -> dict[str, Any]:
    """Roll a d20 (possibly with advantage/disadvantage) against an optional DC."""

    modifier = int(modifier or 0)
    mode = _ADV_ALIASES.get(str(advantage or "normal").strip().lower(), "normal")
    rng = make_rng(seed)
    dice_count = 1 if mode == "normal" else 2
    rolls = [rng.randint(1, 20) for _ in range(dice_count)]
    if mode == "advantage":
        kept = max(rolls)
    elif mode == "disadvantage":
        kept = min(rolls)
    else:
        kept = rolls[0]
    total = kept + modifier
    target = int(dc) if dc is not None else None
    success = bool(total >= target) if target is not None else False
    tier = ""
    if dc is not None:
        tier = "success" if success else "failure"
    label = {"advantage": "优势", "disadvantage": "劣势"}.get(mode, "")
    details = {
        "advantage": mode,
        "natural": kept,
        "modifier": modifier,
        "dc": target,
        "all_rolls": rolls,
    }
    return _result(
        dice_expr=f"1d20{modifier:+d}" if modifier else "1d20",
        rolls=rolls,
        kept=kept,
        total=total,
        target=target,
        tier=tier,
        success=success,
        critical=(kept == 20),
        fumble=(kept == 1),
        label=label,
        details=details,
    )


__all__ = [
    "coc_success",
    "coc_tier",
    "make_rng",
    "roll_d100_coc",
    "roll_d20_dnd",
    "roll_dice",
    "roll_expression",
]
