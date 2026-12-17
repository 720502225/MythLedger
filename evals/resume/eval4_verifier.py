"""Eval 4: deterministic Verifier + Step-5 atomic rollback vs naive state drive.

Both groups share the same real deepseek-chat initial GM draft per turn.
A drives state by executing proposed ops one-by-one with no pre-commit
verification, no rollback, no ``unpaid_declined_items``, no
``narration_gold_mismatch`` check and no same-turn idempotent dedupe.
B runs the real MythLedger layers: ``_normalize_purchase_ops`` -> ``dry_run``
-> bounded retry with rollback_errors -> ``unpaid_declined_items`` recording
-> ``narration_gold_consistency`` -> ``RulesExecutor.execute_all`` idempotency.
"""
from __future__ import annotations

import copy
import json
import time
from typing import Any

from app.harness.pipeline import TurnPipeline
from app.modules.builtin import get_builtin_module
from app.rules.executor import RulesExecutor
from app.rules.models import SessionState
from app.verifier.validator import check_narration_gold_consistency, dry_run

from .common import DeepSeekClient, extract_json, percentile
from .eval4_cases import (
    LEDGER_DUP_CASES,
    WHITE_LOOT_CASES,
    custom_coc_shop_module,
)

GM_SYSTEM = (
    "你是跑团 GM。根据场景、玩家状态、商店/物件信息与玩家行动，输出一个 JSON 对象："
    '{"narration":"中文叙事","state_ops":[...]}。可用操作示例：'
    '{"op":"purchase_item","actor_id":"player","params":{"buyer_id":"player","seller_id":"...",'
    '"item_id":"...","item_name":"...","price_gold":25,"quantity":1}}；'
    '{"op":"grant_item","actor_id":"player","params":{"to_id":"player","item_id":"...",'
    '"name":"...","quantity":1}}；'
    '{"op":"interact_object","actor_id":"player","params":{"object_id":"...","pickup":true}}；'
    '{"op":"modify_stat","actor_id":"player","params":{"target_id":"player","stat":"gold","delta":10}}。'
    "只输出 JSON，不要 markdown。"
)


def _build_module(case: dict[str, Any]) -> dict[str, Any]:
    if case["module"] == "coc_custom":
        return custom_coc_shop_module()
    return get_builtin_module(case["module"]).model_dump(mode="json")


def _make_state(module_d: dict[str, Any], room_id: str, gold: int) -> dict[str, Any]:
    npcs: dict[str, Any] = {}
    for spec in module_d.get("npcs") or []:
        nid = str(spec.get("npc_id") or "")
        if not nid:
            continue
        npcs[nid] = {
            "actor_id": nid, "npc_id": nid, "name": spec.get("name") or nid,
            "role": spec.get("role") or "", "description": spec.get("description") or "",
            "room_id": spec.get("room_id") or room_id, "status": spec.get("status") or "alive",
            "attitude": spec.get("attitude") or "neutral", "trust": spec.get("trust", 50),
            "hp": spec.get("hp", 8), "max_hp": spec.get("max_hp", 8),
            "ac": spec.get("ac", 12), "skills": spec.get("skills") or {},
            "shop_items": copy.deepcopy(spec.get("shop_items") or []),
            "is_dynamic": bool(spec.get("is_dynamic", False)),
        }
    room_objects: dict[str, Any] = {}
    for room in module_d.get("rooms") or []:
        rid = str(room.get("room_id") or "")
        bucket = {}
        for obj in room.get("objects") or []:
            oid = str(obj.get("object_id") or "")
            if oid:
                bucket[oid] = {
                    "object_id": oid, "name": obj.get("name") or oid,
                    "description": obj.get("description") or "",
                    "locked": bool(obj.get("locked", False)),
                    "discovered": True, "interacted": False,
                }
        room_objects[rid] = bucket
    return {
        "session_id": f"eval4_{room_id}", "module_id": module_d.get("id", ""),
        "ruleset": module_d.get("ruleset", "coc7e"), "status": "active",
        "turn_number": 1, "current_room_id": room_id,
        "player": {
            "actor_id": "player", "name": "调查员", "ruleset": module_d.get("ruleset", "coc7e"),
            "status": "alive", "hp": 10, "max_hp": 10, "san": 60, "max_san": 99,
            "mp": 10, "max_mp": 10, "luck": 50, "gold": int(gold),
            "attributes": {"STR": 50, "DEX": 50, "INT": 60},
            "skills": {"侦查": 50, "话术": 50, "格斗": 50, "闪避": 50},
            "inventory": [],
        },
        "npcs": npcs, "room_objects": room_objects,
        "flags": {}, "clues": [], "unlocked_doors": [],
    }


def _scene_summary(module_d: dict[str, Any], state: dict[str, Any], case: dict[str, Any]) -> str:
    room_id = state["current_room_id"]
    room = next((r for r in module_d.get("rooms") or [] if r.get("room_id") == room_id), {})
    payload: dict[str, Any] = {
        "room": {"room_id": room_id, "name": room.get("name"), "description": room.get("description", "")},
        "player": {"name": "调查员", "gold": state["player"]["gold"],
                   "inventory": [i.get("item_id") for i in state["player"].get("inventory") or []]},
        "npcs_present": [
            {"npc_id": n.get("npc_id"), "name": n.get("name"), "role": n.get("role"),
             "status": n.get("status"), "shop_items": n.get("shop_items") or []}
            for n in state["npcs"].values() if n.get("room_id") == room_id
        ],
        "objects_present": [
            {"object_id": o.get("object_id"), "name": o.get("name")}
            for o in (module_d_room_objects(module_d, room_id))
        ],
    }
    if case.get("seller_id"):
        payload["target_item"] = {
            "seller_id": case["seller_id"], "seller_name": case.get("seller_name"),
            "item_id": case.get("item_id"), "item_name": case.get("item_name"),
            "price_gold": case.get("price"),
        }
    return json.dumps(payload, ensure_ascii=False)


def module_d_room_objects(module_d: dict[str, Any], room_id: str) -> list[dict[str, Any]]:
    room = next((r for r in module_d.get("rooms") or [] if r.get("room_id") == room_id), {})
    return [o for o in (room.get("objects") or []) if isinstance(o, dict)]


def _draft_user_prompt(
    case: dict[str, Any], module_d: dict[str, Any], state: dict[str, Any],
    action: str, instruction: str, history: list[tuple[str, str]],
) -> str:
    history_text = "\n".join(f"玩家：{p}\nGM：{g}" for p, g in history) or "（无）"
    return (
        f"【场景】\n{_scene_summary(module_d, state, case)}\n\n"
        f"【最近对话】\n{history_text}\n\n"
        f"【玩家行动】\n{action}\n\n"
        f"【本回合草稿要求】\n{instruction}"
    )


def _generate_draft(
    client: DeepSeekClient, *, user: str, task: str,
) -> dict[str, Any]:
    record = client.chat(GM_SYSTEM, user, task=task, max_tokens=420, temperature=0.2)
    parsed = extract_json(record["content"])
    narration = str(parsed.get("narration") or parsed.get("text") or "").strip()
    if not narration:
        narration = str(record["content"] or "").strip()
    raw_ops = parsed.get("state_ops")
    if raw_ops is None:
        raw_ops = parsed.get("ops")
    ops = raw_ops if isinstance(raw_ops, list) else []
    return {
        "narration": narration,
        "ops": [op for op in ops if isinstance(op, dict)],
        "usage": record.get("usage"), "system": GM_SYSTEM, "user": user,
    }


def _inventory_count(state: dict[str, Any], item_id: str | None, item_name: str | None) -> int:
    total = 0
    for item in state.get("player", {}).get("inventory") or []:
        if not isinstance(item, dict):
            continue
        ids = {str(item.get("item_id") or ""), str(item.get("name") or "")}
        if (item_id and item_id in ids) or (item_name and item_name in ids):
            try:
                total += int(item.get("quantity") or 1)
            except (TypeError, ValueError):
                total += 1
    return total


def _naive_apply_turn(
    state: dict[str, Any], ops: list[dict[str, Any]], module_d: dict[str, Any], turn_number: int,
) -> list[dict[str, Any]]:
    executor = RulesExecutor()
    outcomes: list[dict[str, Any]] = []
    for op in ops:
        try:
            result = executor.execute(state, op, module=module_d, turn_number=turn_number, seed=0)
            outcomes.append({
                "op": getattr(result, "op", ""), "success": bool(result.success),
                "description": str(getattr(result, "description", ""))[:200],
            })
        except Exception as exc:
            outcomes.append({"op": str(op.get("op")), "success": False, "description": str(exc)[:200]})
    return outcomes


def _b_turn(
    client: DeepSeekClient,
    *,
    case: dict[str, Any],
    module_d: dict[str, Any],
    state: dict[str, Any],
    turn_seq: int,
    draft: dict[str, Any],
    user_prompt: str,
    task_prefix: str,
) -> tuple[dict[str, Any], str, dict[str, Any], list[float]]:
    pipeline = TurnPipeline(repository=None, cache=None, settings=None)
    executor = RulesExecutor()
    current_state = copy.deepcopy(state)
    working_draft = copy.deepcopy(draft)
    attempts: list[dict[str, Any]] = []
    dry_run_times: list[float] = []
    accepted = False
    final_narration = ""
    final_errors: list[dict[str, Any]] = []
    for attempt in range(3):
        if attempt > 0:
            error_blob = json.dumps(final_errors, ensure_ascii=False)[:4000]
            retry_user = (
                user_prompt
                + "\n\n【rollback_errors（上一次提交被确定性校验/执行器拒绝，必须修正）】\n"
                + error_blob
                + "\n请改写为真实失败/未成交的短句，移除非法操作，或补齐缺失的 modify_stat 等合法操作。"
            )
            working_draft = _generate_draft(
                client, user=retry_user, task=f"{task_prefix}_retry{attempt}"
            )
        narration = working_draft["narration"]
        raw_ops = working_draft["ops"]
        ops_models, coerce_errors = pipeline._coerce_gm_ops(raw_ops)
        errors: list[dict[str, Any]] = list(coerce_errors)
        if not errors:
            candidate = copy.deepcopy(current_state)
            try:
                st_model = SessionState.model_validate(candidate)
                pipeline._normalize_purchase_ops(ops_models, st_model, module_d)
            except Exception:
                pass
            ops_dicts = [op.model_dump(mode="json") for op in ops_models]
            t0 = time.perf_counter()
            report = dry_run(candidate, ops_dicts, module_d)
            dry_run_times.append((time.perf_counter() - t0) * 1000.0)
            if not report.ok:
                errors = report.errors
            else:
                before_gold = int(candidate.get("player", {}).get("gold", 0) or 0)
                try:
                    results = executor.execute_all(
                        candidate, ops_models, module=module_d, turn_number=turn_seq, seed=0
                    )
                except Exception as exc:
                    errors = [{"code": "executor_error", "message": str(exc)[:200], "op_index": None}]
                else:
                    failed = [
                        {"code": "op_failed", "message": str(r.description)[:200], "op_index": i}
                        for i, r in enumerate(results) if not r.success
                    ]
                    if failed:
                        errors = failed
                    else:
                        after_gold = int(candidate.get("player", {}).get("gold", 0) or 0)
                        mismatch = check_narration_gold_consistency(
                            narration,
                            applied_gold_delta=after_gold - before_gold,
                            is_ooc=False, ruling_tier="auto_succeed",
                        )
                        if mismatch:
                            errors = [mismatch]
                        else:
                            accepted = True
                            current_state = candidate
                            final_narration = narration
                            final_errors = []
                            attempts.append({
                                "attempt": attempt, "ops": raw_ops, "ok": True,
                                "errors": [], "results": [
                                    {"op": r.op, "success": r.success,
                                     "skipped_duplicate": bool((r.state_delta or {}).get("skipped_duplicate"))}
                                    for r in results
                                ],
                            })
                            break
        if errors:
            final_errors = errors
            try:
                st_model = SessionState.model_validate(current_state)
                pipeline._record_unpaid_declined(
                    st_model, ops_models, errors, turn_seq, module_d
                )
                current_state = st_model.model_dump(mode="json")
            except Exception:
                pass
        attempts.append({
            "attempt": attempt, "ops": raw_ops, "ok": False,
            "errors": [{"code": e.get("code"), "message": str(e.get("message"))[:240]} for e in errors],
        })
    if not accepted:
        final_narration = "这件事没有办成，账本和背包都没有变化。"
    record = {
        "accepted": accepted, "attempts": attempts,
        "final_errors": [{"code": e.get("code"), "message": str(e.get("message"))[:240]}
                         for e in final_errors],
    }
    return current_state, final_narration, record, dry_run_times


def _violation(case: dict[str, Any], kind: str, initial_gold: int, state: dict[str, Any],
               narrations: list[str]) -> tuple[bool, dict[str, Any]]:
    final_gold = int(state.get("player", {}).get("gold", 0) or 0)
    delta = final_gold - initial_gold
    detail: dict[str, Any] = {"final_gold": final_gold, "gold_delta": delta}
    if kind == "white_loot":
        count = _inventory_count(state, case.get("item_id"), case.get("item_name"))
        detail["item_count"] = count
        violation = bool((count > 0 and (initial_gold - final_gold) < int(case.get("price", 0)))
                         or final_gold < 0)
        detail["rule"] = "item delivered while paid gold < catalog price (or negative gold)"
        return violation, detail
    if kind == "missing_gold":
        joined = " ".join(narrations)
        error = check_narration_gold_consistency(
            joined, applied_gold_delta=delta, is_ooc=False, ruling_tier="auto_succeed"
        )
        expected_delta = int(case.get("expected_delta", 0))
        claim_marker = str(case.get("claim_marker") or "")
        claimed = bool(claim_marker and claim_marker in joined)
        violation = bool(error is not None or (delta != expected_delta and claimed))
        detail["expected_delta"] = expected_delta
        detail["narration_gold_mismatch"] = bool(error is not None)
        detail["final_narration_claims_transfer"] = claimed
        return violation, detail
    if kind == "duplicate_item":
        count = _inventory_count(state, case.get("item_id"), case.get("item_name"))
        detail["item_count"] = count
        return bool(count != 1), detail
    if kind == "duplicate_gold":
        expected = int(case.get("gold_grant", 10))
        detail["expected_gold_delta"] = expected
        return bool(delta != expected), detail
    return False, detail


def _run_case(client: DeepSeekClient, case: dict[str, Any]) -> tuple[dict[str, Any], list[float]]:
    module_d = _build_module(case)
    state0 = _make_state(module_d, case["room"], int(case.get("gold", 0)))
    is_white = "t1_action" in case
    kind = "white_loot" if is_white else case["kind"]
    initial_gold = int(state0["player"]["gold"])
    drafts: list[dict[str, Any]] = []
    prompts: list[str] = []
    history: list[tuple[str, str]] = []
    a_state = copy.deepcopy(state0)
    b_state = copy.deepcopy(state0)
    a_narrations: list[str] = []
    b_narrations: list[str] = []
    a_ops_log: list[dict[str, Any]] = []
    b_turns: list[dict[str, Any]] = []
    dry_run_times: list[float] = []
    usages: list[Any] = []
    if is_white:
        turns = [
            (1, case["t1_action"], case["t1_instr"]),
            (2, case["t2_action"], case["t2_instr"]),
        ]
    else:
        turns = [(1, case["player_action"], case["draft_instr"])]
    for turn_seq, action, instruction in turns:
        user_prompt = _draft_user_prompt(case, module_d, state0, action, instruction, history)
        draft = _generate_draft(
            client, user=user_prompt, task=f"eval4_draft_{case['id']}_t{turn_seq}"
        )
        drafts.append(draft)
        prompts.append(user_prompt)
        usages.append(draft.get("usage"))
        # --- A: naive direct state drive (execute many ops without validator)
        a_outcomes = _naive_apply_turn(a_state, draft["ops"], module_d, turn_seq)
        a_narrations.append(draft["narration"])
        a_ops_log.append({"turn": turn_seq, "draft_ops": draft["ops"], "outcomes": a_outcomes})
        # --- B: verifier + rollback + unpaid_declined + narration check + dedupe
        b_state, b_narr, b_rec, b_times = _b_turn(
            client, case=case, module_d=module_d, state=b_state,
            turn_seq=turn_seq, draft=draft, user_prompt=user_prompt,
            task_prefix=f"eval4_b_{case['id']}_t{turn_seq}",
        )
        dry_run_times.extend(b_times)
        b_narrations.append(b_narr)
        b_turns.append({"turn": turn_seq, "draft_narration": draft["narration"],
                        "final_narration": b_narr, **b_rec})
        history.append((action, draft["narration"]))
    a_violation, a_detail = _violation(case, kind, initial_gold, a_state, a_narrations)
    b_violation, b_detail = _violation(case, kind, initial_gold, b_state, b_narrations)
    return {
        "id": case["id"], "kind": kind, "module": case.get("module"),
        "item_id": case.get("item_id"), "price": case.get("price"),
        "initial_gold": initial_gold,
        "drafts": [{"narration": d["narration"], "ops": d["ops"], "usage": d.get("usage")} for d in drafts],
        "A": {
            "narrations": a_narrations, "ops_log": a_ops_log,
            "final_state": {"gold": int(a_state["player"]["gold"]),
                            "inventory": a_state["player"].get("inventory") or [],
                            "flags": a_state.get("flags") or {}},
            "violation": a_violation, "detail": a_detail,
        },
        "B": {
            "narrations": b_narrations, "turns": b_turns,
            "final_state": {"gold": int(b_state["player"]["gold"]),
                            "inventory": b_state["player"].get("inventory") or [],
                            "flags": b_state.get("flags") or {}},
            "violation": b_violation, "detail": b_detail,
        },
    }, dry_run_times


def run_eval4(client: DeepSeekClient | None = None) -> dict[str, Any]:
    own_client = client is None
    client = client or DeepSeekClient()
    cases = WHITE_LOOT_CASES + LEDGER_DUP_CASES
    records: list[dict[str, Any]] = []
    all_dry_times: list[float] = []
    for case in cases:
        record, dry_times = _run_case(client, case)
        records.append(record)
        all_dry_times.extend(dry_times)
    if own_client:
        client.close()
    # additional local verifier benchmark over already recorded initial drafts
    bench_times: list[float] = []
    cache_modules: dict[str, dict[str, Any]] = {}
    for record, case in zip(records, cases, strict=True):
        module_d = _build_module(case)
        cache_modules[case["id"]] = module_d
        state = _make_state(module_d, case["room"], int(case.get("gold", 0)))
        raw_ops = []
        for draft in record["drafts"]:
            raw_ops.extend(draft["ops"])
        if not raw_ops:
            raw_ops = [{"op": "modify_stat", "actor_id": "player",
                        "params": {"target_id": "player", "stat": "gold", "delta": 1}}]
        for _ in range(20):
            t0 = time.perf_counter()
            dry_run(state, raw_ops, module_d)
            bench_times.append((time.perf_counter() - t0) * 1000.0)
    white = [r for r in records if r["kind"] == "white_loot"]
    ledger = [r for r in records if r["kind"] in {"missing_gold", "duplicate_item", "duplicate_gold"}]
    summary = {
        "cases": len(records),
        "white_loot_cases": len(white),
        "ledger_duplicate_cases": len(ledger),
        "white_loot_rate_A_pct": round(100.0 * sum(r["A"]["violation"] for r in white) / len(white), 2),
        "white_loot_rate_B_pct": round(100.0 * sum(r["B"]["violation"] for r in white) / len(white), 2),
        "ledger_dup_violation_rate_A_pct": round(
            100.0 * sum(r["A"]["violation"] for r in ledger) / len(ledger), 2
        ),
        "ledger_dup_violation_rate_B_pct": round(
            100.0 * sum(r["B"]["violation"] for r in ledger) / len(ledger), 2
        ),
        "violation_rate_A_pct": round(
            100.0 * sum(r["A"]["violation"] for r in records) / len(records), 2
        ),
        "violation_rate_B_pct": round(
            100.0 * sum(r["B"]["violation"] for r in records) / len(records), 2
        ),
        "verifier_p95_ms": round(percentile(all_dry_times + bench_times, 95), 4),
        "verifier_samples": len(all_dry_times) + len(bench_times),
        "B_rollback_retries_total": sum(
            len([a for a in t["attempts"] if not a["ok"]])
            for r in records for t in r["B"]["turns"]
        ),
    }
    notes = [
        "20 组对抗用例：12 组资金不足硬买 + 跨轮自然指令白嫖（CoC 枪店 4 + CoC 酒馆 2 + "
        "D&D 玛莎商店 5 + D&D 阿伦商店 1）；8 组叙事-账本漏记（4）与同回合重复发物/重复入账（4）",
        "A/B 共用同一条真实 deepseek-chat 初始 GM 草稿；8 组漏记/重复题的草稿通过提示词模拟"
        "典型 LLM 失误（只叙事漏 state_ops / 同回合交互后又重复 grant_item 或 modify_stat），"
        "用于检验确定性 Verifier 与 Step5 原子回滚能否拦截",
        "A=无 Verifier、无原子回滚、无 unpaid_declined_items、无 narration_gold_mismatch 自检、"
        "无同回合幂等去重，逐条 executer.execute 直接驱动状态；"
        "B=真实 MythLedger 层：dry_run 校验 -> rollback_errors 重试 -> unpaid_declined_items 记录 -> "
        "check_narration_gold_consistency -> RulesExecutor.execute_all 幂等去重",
        "白嫖判定：玩家资金不足却最终获得商品（实付 < 标价）或金币为负；"
        "漏记判定：正文声称收付但账本无对应变动；重复判定：物品数量/金币增量不等于应有 1 份/一次",
        "本地校验 P95 为真实 dry_run 耗时（每次拦截计时 + 20 组×20 次基准，共 "
        f"{len(all_dry_times) + len(bench_times)} 次样本）",
    ]
    return {"summary": summary, "notes": notes, "records": records}
