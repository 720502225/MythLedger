"""Real ``BAAI/bge-m3`` ONNX (int8 quantized) CPU embedder + vector cache.

The model files live in ``evals/.cache/bge_m3/`` (Xenova/bge-m3 ONNX int8
conversion of BAAI/bge-m3, CLS pooling, L2-normalized, 1024 dims).  Embeddings
are cached to ``evals/.cache/`` so repeated eval runs do not reload the model.
Exact cosine similarity is always computed in-memory with NumPy.
"""
from __future__ import annotations

import gc
import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np

from .common import CACHE_DIR

MODEL_DIR = CACHE_DIR / "bge_m3"
MODEL_FILE = MODEL_DIR / "model_int8.onnx"
TOKENIZER_FILE = MODEL_DIR / "tokenizer.json"
MODEL_TAG = "BAAI/bge-m3::Xenova-onnx-int8::cls::l2"
EMBEDDING_DIM = 1024


def model_available() -> bool:
    return MODEL_FILE.exists() and TOKENIZER_FILE.exists()


class BGEM3Embedder:
    """Quantized ONNX runtime CPU inference for BAAI/bge-m3."""

    def __init__(
        self,
        *,
        max_length: int = 512,
        batch_size: int = 16,
        threads: int = 12,
    ) -> None:
        if not model_available():
            raise RuntimeError(
                f"bge-m3 ONNX files missing under {MODEL_DIR}; expected "
                "model_int8.onnx and tokenizer.json"
            )
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.max_length = int(max_length)
        self.batch_size = int(batch_size)
        self.tokenizer = Tokenizer.from_file(str(TOKENIZER_FILE))
        self.tokenizer.enable_truncation(max_length=self.max_length)
        self.tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
        options = ort.SessionOptions()
        options.intra_op_num_threads = int(threads)
        options.inter_op_num_threads = 1
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.session = ort.InferenceSession(
            str(MODEL_FILE),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        self._input_names = {item.name for item in self.session.get_inputs()}

    def embed_texts(self, texts: list[str]) -> np.ndarray:
        count = len(texts)
        if count == 0:
            return np.zeros((0, EMBEDDING_DIM), dtype=np.float32)
        order = sorted(range(count), key=lambda idx: len(str(texts[idx] or "")))
        vectors = np.zeros((count, EMBEDDING_DIM), dtype=np.float32)
        for start in range(0, count, self.batch_size):
            batch_indices = order[start : start + self.batch_size]
            batch_texts = [str(texts[idx] or "") for idx in batch_indices]
            encodings = self.tokenizer.encode_batch(batch_texts)
            input_ids = np.asarray(
                [enc.ids for enc in encodings], dtype=np.int64
            )
            attention = np.asarray(
                [enc.attention_mask for enc in encodings], dtype=np.int64
            )
            feed: dict[str, Any] = {
                "input_ids": input_ids,
                "attention_mask": attention,
            }
            if "token_type_ids" in self._input_names:
                feed["token_type_ids"] = np.zeros_like(input_ids)
            output = self.session.run(None, feed)[0]
            cls = np.asarray(output[:, 0, :], dtype=np.float32)
            norms = np.linalg.norm(cls, axis=1, keepdims=True)
            cls = cls / np.maximum(norms, 1e-12)
            for row, original_idx in enumerate(batch_indices):
                vectors[original_idx] = cls[row]
        return vectors

    def close(self) -> None:
        try:
            del self.session
            del self.tokenizer
        finally:
            gc.collect()


def _texts_fingerprint(texts: list[str], tag: str, max_length: int) -> str:
    digest = hashlib.sha256()
    digest.update(tag.encode("utf-8"))
    digest.update(f"::maxlen={max_length}::n={len(texts)}::".encode("utf-8"))
    for text in texts:
        digest.update(str(text or "").encode("utf-8"))
        digest.update(b"\x1f")
    return digest.hexdigest()


def load_or_embed(
    cache_stem: str,
    texts: list[str],
    *,
    max_length: int = 512,
    batch_size: int = 16,
    threads: int = 12,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Return normalized float32 vectors, reusing a matching disk cache."""
    tag = f"{MODEL_TAG}::cache={cache_stem}"
    fingerprint = _texts_fingerprint(texts, tag, max_length)
    cache_dir = Path(CACHE_DIR)
    cache_dir.mkdir(parents=True, exist_ok=True)
    npy_path = cache_dir / f"{cache_stem}.npy"
    meta_path = cache_dir / f"{cache_stem}.meta.json"
    if npy_path.exists() and meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if meta.get("fingerprint") == fingerprint:
                vectors = np.load(npy_path).astype(np.float32, copy=False)
                if vectors.shape == (len(texts), EMBEDDING_DIM):
                    meta["cache_hit"] = True
                    return vectors, meta
        except Exception:
            pass
    embedder = BGEM3Embedder(
        max_length=max_length, batch_size=batch_size, threads=threads
    )
    try:
        vectors = embedder.embed_texts(texts)
    finally:
        embedder.close()
    np.save(npy_path, vectors)
    meta = {
        "model": MODEL_TAG,
        "cache_stem": cache_stem,
        "cache_hit": False,
        "count": len(texts),
        "dim": EMBEDDING_DIM,
        "dtype": "float32",
        "max_length": max_length,
        "fingerprint": fingerprint,
        "bytes": int(vectors.nbytes),
    }
    meta_path.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return vectors, meta


def exact_cosine_topk(
    query_vector: np.ndarray,
    matrix: np.ndarray,
    top_k: int = 5,
) -> list[tuple[int, float]]:
    """Exact flat search: normalized dot product via NumPy."""
    q = np.asarray(query_vector, dtype=np.float32).reshape(-1)
    scores = matrix @ q
    top = np.argpartition(-scores, min(top_k, len(scores) - 1))[:top_k]
    ordered = sorted(
        ((int(idx), float(scores[int(idx)])) for idx in top),
        key=lambda pair: pair[1],
        reverse=True,
    )
    return ordered[:top_k]
