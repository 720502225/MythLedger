"""Run the 5 resume-grade live evals with real deepseek-chat + BAAI/bge-m3.

Usage:
    unset http_proxy https_proxy all_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY
    export NO_PROXY=127.0.0.1,localhost,api.deepseek.com
    .venv/bin/python evals/run_resume_evals.py
    .venv/bin/python evals/run_resume_evals.py --evals 1,2,4,5

All metrics are written to ``evals/resume_eval_results.json`` and
``evals/RESUME_EVAL_REPORT.md``.  The API key is read only from the
``LIVE_TEST_DEEPSEEK_KEY`` environment variable and is never logged or stored.
The replay PDF for Evals 1 & 2 is read from ``MYTHLEDGER_REPLAY_PDF``
(default: ``<repo>/漫游仙境LOG.pdf``).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from evals.resume.common import (
    DEEPSEEK_MODEL,
    REPORT_MD,
    RESULTS_JSON,
    DeepSeekClient,
    write_json,
)
from evals.resume.pdf_log import PDF_PATH
from evals.resume.reporting import render_report

BGE_DESC = "BAAI/bge-m3 (Xenova ONNX int8, onnxruntime CPU, CLS pooling, 1024d, exact NumPy cosine)"


def _print_summary(name: str, result: dict[str, Any]) -> None:
    summary = result.get("summary") or {}
    print(f"[{name}] {json.dumps(_short_summary(summary), ensure_ascii=False)}", flush=True)


def _short_summary(summary: dict[str, Any]) -> dict[str, Any]:
    keys = [
        "recall_accuracy_A_pct", "recall_accuracy_B_pct",
        "dead_resurrection_rate_A_pct", "dead_resurrection_rate_B_pct",
        "memory_recall_p95_ms", "accuracy_A_pct", "accuracy_B_pct", "accuracy_C_pct",
        "avg_prompt_tokens_B", "avg_prompt_tokens_C", "prompt_token_savings_B_to_C_pct",
        "violation_rate_A_pct", "violation_rate_B_pct", "verifier_p95_ms",
        "total_leak_rate_A_pct", "total_leak_rate_B_pct", "datalog_p95_ms",
        "vector_memory_mb", "bge_query_encode_p95_ms",
    ]
    out = {key: summary[key] for key in keys if key in summary}
    if "methods" in summary:
        out["methods"] = {
            name: {
                "recall_at_5_pct": vals.get("recall_at_5_pct"),
                "mrr_at_5": vals.get("mrr_at_5"),
                "retrieval_scoring_p95_ms": vals.get("retrieval_scoring_p95_ms"),
            }
            for name, vals in summary["methods"].items()
        }
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MythLedger resume live eval suite")
    parser.add_argument("--evals", default="1,2,3,4,5",
                        help="comma-separated eval ids to run (default all)")
    parser.add_argument("--out-json", default=str(RESULTS_JSON))
    parser.add_argument("--out-md", default=str(REPORT_MD))
    args = parser.parse_args(argv)
    selected = [part.strip() for part in str(args.evals).split(",") if part.strip()]
    out_json = Path(args.out_json)
    out_md = Path(args.out_md)
    results: dict[str, Any] = {}
    if out_json.exists() and set(selected) != {"1", "2", "3", "4", "5"}:
        try:
            results = json.loads(out_json.read_text(encoding="utf-8"))
        except Exception:
            results = {}

    started = time.time()
    needs_llm = any(part in {"1", "2", "4", "5"} for part in selected)
    client: DeepSeekClient | None = None
    if needs_llm:
        # Constructing the client validates LIVE_TEST_DEEPSEEK_KEY presence only.
        client = DeepSeekClient()
    try:
        if "1" in selected:
            from evals.resume.eval1_memory import run_eval1

            t0 = time.time()
            results["eval1"] = run_eval1(client)
            print(f"Eval 1 done in {time.time() - t0:.1f}s", flush=True)
            _print_summary("eval1", results["eval1"])
        if "2" in selected:
            from evals.resume.eval2_ref import run_eval2

            t0 = time.time()
            results["eval2"] = run_eval2(client)
            print(f"Eval 2 done in {time.time() - t0:.1f}s", flush=True)
            _print_summary("eval2", results["eval2"])
        if "3" in selected:
            from evals.resume.eval3_rag import run_eval3

            t0 = time.time()
            results["eval3"] = run_eval3()
            print(f"Eval 3 done in {time.time() - t0:.1f}s", flush=True)
            _print_summary("eval3", results["eval3"])
        if "4" in selected:
            from evals.resume.eval4_verifier import run_eval4

            t0 = time.time()
            results["eval4"] = run_eval4(client)
            print(f"Eval 4 done in {time.time() - t0:.1f}s", flush=True)
            _print_summary("eval4", results["eval4"])
        if "5" in selected:
            from evals.resume.eval5_epistemic import run_eval5

            t0 = time.time()
            results["eval5"] = run_eval5(client)
            print(f"Eval 5 done in {time.time() - t0:.1f}s", flush=True)
            _print_summary("eval5", results["eval5"])
    finally:
        if client is not None:
            if "usage" in results:
                pass
            client.close()

    results["generated_at"] = datetime.now(UTC).isoformat()
    results["environment"] = {
        "llm_model": DEEPSEEK_MODEL,
        "embedding_model": BGE_DESC,
        "pdf_path": PDF_PATH.name,
        "pdf_pages": 143,
        "python": os.sys.version.split()[0],
        "note": "Eval 1 基于 143 页实录 + 注入 5 条 NPC 死亡事件；全部指标来自真实运行脚本",
    }
    if needs_llm and client is not None:
        results["llm_usage_totals"] = {
            "model": client.model,
            "calls": len(client.calls),
            "usage": client.usage,
        }
    results["elapsed_seconds"] = round(time.time() - started, 1)
    write_json(out_json, results)
    out_md.write_text(render_report(results), encoding="utf-8")
    print(f"wrote {out_json}")
    print(f"wrote {out_md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
