"""Eval 3: rulebook RAG head-to-head (BM25 vs bge-m3 vs BM25+bge-m3 RRF).

Corpus: MythLedger's real 2,770 built-in rule entries (D&D 5e SRD 2,317 +
CoC 7e 453).  Four fair retrieval groups on the same 60 stratified queries:

1. Pure BM25 without bilingual glossary (D&D glossary Chinese strings removed)
2. BM25 + Chinese/English glossary (MythLedger's current lightweight scheme,
   via ``app.rules.srd_data.search_rules``)
3. Pure BAAI/bge-m3 dense retrieval (in-memory NumPy exact cosine over 2,770 vectors)
4. BM25(glossary) + bge-m3 RRF hybrid (k=60)
"""
from __future__ import annotations

import gc
import re
import time
from pathlib import Path
from typing import Any

import numpy as np

from .bge import (
    BGEM3Embedder,
    EMBEDDING_DIM,
    exact_cosine_topk,
    load_or_embed,
)
from .common import BM25Index, CACHE_DIR, percentile
from .eval3_queries import QUERIES

_CJK_RE = re.compile(r"[㐀-鿿]+")


def _build_corpus() -> tuple[list[dict[str, Any]], list[str], list[str]]:
    import app.rules.srd_data as srd

    docs = list(srd._dnd_search_documents()) + list(srd._coc_search_documents())
    if len(docs) != 2770:
        raise RuntimeError(f"expected 2770 rule docs, got {len(docs)}")
    full_texts: list[str] = []
    no_glossary_texts: list[str] = []
    for doc in docs:
        full_texts.append(doc["text"])
        if doc.get("ruleset") == "dnd5e":
            stripped = _CJK_RE.sub(" ", doc["text"])
            no_glossary_texts.append(re.sub(r"\s+", " ", stripped).strip())
        else:
            no_glossary_texts.append(doc["text"])
    return docs, full_texts, no_glossary_texts


def _doc_key(doc: dict[str, Any]) -> str:
    return f"{doc.get('id')}::{doc.get('category')}"


def _result_key(result: dict[str, Any]) -> str:
    return f"{result.get('id')}::{result.get('category')}"


def _recall_mrr(top_keys: list[str], expected_key: str) -> tuple[bool, float]:
    if expected_key in top_keys:
        rank = top_keys.index(expected_key) + 1
        return True, 1.0 / rank
    return False, 0.0


def _evaluate_top5(top_keys: list[str], expected_key: str) -> dict[str, Any]:
    hit, mrr = _recall_mrr(list(top_keys[:5]), expected_key)
    return {"hit_at_5": hit, "mrr_at_5": round(mrr, 6),
            "top5": list(top_keys[:5])}


def run_eval3() -> dict[str, Any]:
    import app.rules.srd_data as srd

    docs, full_texts, no_glossary_texts = _build_corpus()
    query_texts = [q["query"] for q in QUERIES]
    expected_keys = [
        q["expected"] if "::" in q["expected"] else f"{q['expected']}::{next((d['category'] for d in docs if d['id'] == q['expected']), '')}"
        for q in QUERIES
    ]
    known = {_doc_key(d) for d in docs}
    missing_truth = [k for k in expected_keys if k not in known]
    if missing_truth:
        raise RuntimeError(f"ground-truth keys missing from corpus: {missing_truth}")

    # --- vectors: real bge-m3 ONNX int8, cached to evals/.cache -----------
    vectors, vec_meta = load_or_embed(
        "eval3_rag_vectors_bge_m3",
        full_texts + query_texts,
        max_length=384,
        batch_size=16,
        threads=12,
    )
    doc_vectors = np.ascontiguousarray(vectors[: len(docs)], dtype=np.float32)
    query_vectors = np.ascontiguousarray(
        vectors[len(docs):], dtype=np.float32
    )
    vector_memory_mb = round(doc_vectors.nbytes / 1_000_000.0, 3)

    # Measure real bge-m3 single-query encoding latency (model loaded briefly).
    query_encode_ms: list[float] = []
    if vec_meta.get("cache_hit"):
        encoder = BGEM3Embedder(max_length=384, batch_size=1, threads=12)
        try:
            for text in query_texts:
                t0 = time.perf_counter()
                encoder.embed_texts([text])
                query_encode_ms.append((time.perf_counter() - t0) * 1000.0)
        finally:
            encoder.close()
            gc.collect()
    else:
        # Estimate from the real measured batch path is less precise; reload a
        # single-query encoder only for timing is not needed on first build:
        # we still obtain honest latency by timing a small batch below.
        encoder = BGEM3Embedder(max_length=384, batch_size=1, threads=12)
        try:
            for text in query_texts:
                t0 = time.perf_counter()
                encoder.embed_texts([text])
                query_encode_ms.append((time.perf_counter() - t0) * 1000.0)
        finally:
            encoder.close()
            gc.collect()

    # --- baseline index 1: pure BM25 without glossary ----------------------
    pure_bm25 = BM25Index(no_glossary_texts)
    doc_keys = [_doc_key(d) for d in docs]

    per_query_records: list[dict[str, Any]] = []
    methods = ("bm25_pure", "bm25_glossary", "bge_m3_dense", "bm25_bge_rrf")
    latencies: dict[str, list[float]] = {name: [] for name in methods}
    end_to_end: dict[str, list[float]] = {name: [] for name in methods}
    hits: dict[str, list[bool]] = {name: [] for name in methods}
    mrrs: dict[str, list[float]] = {name: [] for name in methods}
    category_hits: dict[str, dict[str, list[bool]]] = {
        name: {} for name in methods
    }

    def run_pure_bm25(query: str) -> list[str]:
        ranked = pure_bm25.search(query, top_k=50)
        return [doc_keys[idx] for idx, _score in ranked]

    def run_glossary_bm25(query: str, limit: int = 5) -> list[str]:
        results = srd.search_rules(query, ruleset=None, category="all", limit=limit)
        return [_result_key(item) for item in results]

    def run_dense(idx: int) -> list[str]:
        ranked = exact_cosine_topk(query_vectors[idx], doc_vectors, top_k=50)
        return [doc_keys[doc_idx] for doc_idx, _score in ranked]

    def run_hybrid(idx: int, query: str) -> list[str]:
        bm_ranked = run_glossary_bm25(query, limit=50)
        dense_ranked = run_dense(idx)
        fused: dict[str, float] = {}
        for rank, key in enumerate(bm_ranked, start=1):
            fused[key] = fused.get(key, 0.0) + 1.0 / (60.0 + rank)
        for rank, key in enumerate(dense_ranked, start=1):
            fused[key] = fused.get(key, 0.0) + 1.0 / (60.0 + rank)
        ranked = sorted(fused.items(), key=lambda pair: pair[1], reverse=True)
        return [key for key, _score in ranked[:50]]

    for idx, (query, expected_key) in enumerate(zip(QUERIES, expected_keys, strict=True)):
        # warm-up + repeated latency measurements (5 repeats per query)
        pure_results = run_pure_bm25(query["query"])
        gloss_results = run_glossary_bm25(query["query"], limit=5)
        dense_results = run_dense(idx)
        hybrid_results = run_hybrid(idx, query["query"])

        pure_ranked = pure_results
        dense_ranked50 = dense_results
        # For hybrid we need the ranked lists; recompute top5 from ranking above.
        bm_ranked50 = run_glossary_bm25(query["query"], limit=50)
        fused: dict[str, float] = {}
        for rank, key in enumerate(bm_ranked50, start=1):
            fused[key] = fused.get(key, 0.0) + 1.0 / (60.0 + rank)
        for rank, key in enumerate(dense_ranked50, start=1):
            fused[key] = fused.get(key, 0.0) + 1.0 / (60.0 + rank)
        hybrid_top = [key for key, _s in sorted(
            fused.items(), key=lambda pair: pair[1], reverse=True
        )[:5]]

        results_by_method = {
            "bm25_pure": pure_ranked[:5],
            "bm25_glossary": gloss_results[:5],
            "bge_m3_dense": dense_ranked50[:5],
            "bm25_bge_rrf": hybrid_top,
        }
        query_record: dict[str, Any] = {
            "id": query["id"], "category": query["category"],
            "query": query["query"], "expected": expected_key,
            "doc_rank_in_corpus": next(
                i for i, key in enumerate(doc_keys) if key == expected_key
            ),
        }
        for method, top_keys in results_by_method.items():
            evaluation = _evaluate_top5(top_keys, expected_key)
            query_record[method] = {
                "hit_at_5": evaluation["hit_at_5"],
                "mrr_at_5": evaluation["mrr_at_5"],
                "top5": evaluation["top5"],
            }
            hits[method].append(bool(evaluation["hit_at_5"]))
            mrrs[method].append(float(evaluation["mrr_at_5"]))
            category_hits[method].setdefault(query["category"], []).append(
                bool(evaluation["hit_at_5"])
            )
        per_query_records.append(query_record)

        # timings: 5 repetitions each
        encode_ms = query_encode_ms[idx]
        for _ in range(5):
            t0 = time.perf_counter()
            pure_bm25.search(query["query"], top_k=5)
            dt = (time.perf_counter() - t0) * 1000.0
            latencies["bm25_pure"].append(dt)
            end_to_end["bm25_pure"].append(dt)

            t0 = time.perf_counter()
            srd.search_rules(query["query"], ruleset=None, category="all", limit=5)
            dt = (time.perf_counter() - t0) * 1000.0
            latencies["bm25_glossary"].append(dt)
            end_to_end["bm25_glossary"].append(dt)

            t0 = time.perf_counter()
            exact_cosine_topk(query_vectors[idx], doc_vectors, top_k=5)
            dt = (time.perf_counter() - t0) * 1000.0
            latencies["bge_m3_dense"].append(dt)
            end_to_end["bge_m3_dense"].append(dt + encode_ms)

            t0 = time.perf_counter()
            bm50 = run_glossary_bm25(query["query"], limit=50)
            dense50 = exact_cosine_topk(query_vectors[idx], doc_vectors, top_k=50)
            dense_keys50 = [doc_keys[doc_idx] for doc_idx, _s in dense50]
            fused_local: dict[str, float] = {}
            for rank, key in enumerate(bm50, start=1):
                fused_local[key] = fused_local.get(key, 0.0) + 1.0 / (60.0 + rank)
            for rank, key in enumerate(dense_keys50, start=1):
                fused_local[key] = fused_local.get(key, 0.0) + 1.0 / (60.0 + rank)
            sorted(fused_local.items(), key=lambda pair: pair[1], reverse=True)[:5]
            dt = (time.perf_counter() - t0) * 1000.0
            latencies["bm25_bge_rrf"].append(dt)
            end_to_end["bm25_bge_rrf"].append(dt + encode_ms)

    base_summary: dict[str, Any] = {
        "corpus_size": len(docs),
        "corpus_breakdown": {"dnd5e_srd": 2317, "coc7e": 453},
        "queries": len(QUERIES),
        "categories": {"exact": 20, "paraphrase": 20, "cross_lingual": 20},
        "embedding_model": "BAAI/bge-m3 (Xenova ONNX int8, onnxruntime CPU, CLS pooling, 1024d)",
        "vector_cache": {
            "cache_hit": vec_meta.get("cache_hit"),
            "count": vec_meta.get("count"),
            "dim": vec_meta.get("dim"),
            "max_length": vec_meta.get("max_length"),
        },
        "vector_memory_mb": vector_memory_mb,
        "bge_query_encode_p95_ms": round(percentile(query_encode_ms, 95), 3),
        "bge_query_encode_mean_ms": round(
            sum(query_encode_ms) / max(1, len(query_encode_ms)), 3
        ),
        "methods": {},
    }
    for method in methods:
        method_summary: dict[str, Any] = {
            "recall_at_5_pct": round(100.0 * sum(hits[method]) / len(hits[method]), 2),
            "mrr_at_5": round(sum(mrrs[method]) / len(mrrs[method]), 4),
            "by_category_recall_at_5_pct": {
                category: round(100.0 * sum(values) / len(values), 2)
                for category, values in sorted(category_hits[method].items())
            },
            "retrieval_scoring_p95_ms": round(percentile(latencies[method], 95), 3),
            "end_to_end_p95_ms_incl_query_encode": round(
                percentile(end_to_end[method], 95), 3
            ),
        }
        base_summary["methods"][method] = method_summary

    notes = [
        "语料为项目内置真实规则库 2,770 条：D&D 5e SRD 2,317 条 + CoC 7e 453 条",
        "组1 纯 BM25 无双语术语表：D&D 文档剥离中文术语表字符，仅 CoC 原生中文保留；不做查询扩展",
        "组2 BM25 + 中英双语术语表：直接调用 MythLedger 当前 srd_data.search_rules"
        "（文档含 glossary zh_title/alias 与标题加权）",
        "组3/4 使用真实 BAAI/bge-m3（Xenova ONNX int8，CLS pooling + L2 归一化，"
        f"max_length={vec_meta.get('max_length')}），2770 条向量以 float32 驻留内存，"
        "NumPy 精确余弦点积（Exact Flat Search），不启动任何外部向量数据库容器",
        "RRF 混合检索：BM25 排名与 bge-m3 排名各取 Top-50，score=Σ1/(60+rank)，取 Top-5",
        f"向量内存占用 = {vector_memory_mb} MB（{len(docs)}×1024×4 bytes float32）",
        "单次检索 P95：每组 60 题×5 次重复计时；向量组端到端 = 查询向量编码 + 检索打分",
    ]
    return {
        "summary": base_summary,
        "notes": notes,
        "records": per_query_records,
        "query_encode_ms_samples": [round(v, 3) for v in query_encode_ms],
    }
