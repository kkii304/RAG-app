from __future__ import annotations

import threading
from functools import lru_cache
from typing import Any

from .config import Settings


_RERANK_MODEL_LOCK = threading.RLock()


@lru_cache(maxsize=2)
def _load_cross_encoder(model_name: str):
    from sentence_transformers import CrossEncoder

    try:
        return CrossEncoder(model_name, local_files_only=True)
    except Exception:
        return CrossEncoder(model_name, device="cpu")


def _rerank_passage(item: dict[str, Any]) -> str:
    heading = str(item.get("heading_path") or "").strip()
    return "\n".join(
        part
        for part in (
            str(item.get("document_name") or "").strip(),
            heading,
            str(item.get("text") or "").strip(),
        )
        if part
    )


def rerank_results(
    *,
    settings: Settings,
    question: str,
    items: list[dict[str, Any]],
    top_k: int,
) -> tuple[list[dict[str, Any]], str | None]:
    backend = settings.retrieval_rerank_backend.strip().lower()
    if backend in {"", "none", "off"} or not items:
        return items[:top_k], None
    if backend != "cross_encoder":
        return items[:top_k], f"未知 Rerank backend：{backend}，已跳过重排"
    try:
        with _RERANK_MODEL_LOCK:
            model = _load_cross_encoder(settings.retrieval_rerank_model)
            scores = model.predict(
                [(question, _rerank_passage(item)) for item in items],
                batch_size=8,
                show_progress_bar=False,
            )
    except Exception as exc:
        return items[:top_k], f"Cross-encoder 重排不可用：{exc}"

    reranked = []
    for item, score in zip(items, scores):
        result = dict(item)
        result["rerank_score"] = round(float(score), 8)
        reranked.append(result)
    reranked.sort(key=lambda item: item["rerank_score"], reverse=True)
    return reranked[:top_k], None
