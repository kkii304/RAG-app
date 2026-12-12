from __future__ import annotations

import hashlib
import json
import math
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Literal

from .config import Settings
from .text import tokenize


LOCAL_DIMENSION = 384
LOCAL_SOURCE = "local_hash_v1"
_MODEL_LOCK = threading.RLock()
EmbeddingPurpose = Literal["query", "document"]


@dataclass
class EmbeddingResult:
    vectors: list[list[float]]
    source: str
    warning: str | None = None


def _bucket(token: str) -> tuple[int, float]:
    digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
    value = int.from_bytes(digest, "big")
    return value % LOCAL_DIMENSION, 1.0 if (value >> 63) & 1 else -1.0


def local_embedding(text: str) -> list[float]:
    vector = [0.0] * LOCAL_DIMENSION
    tokens = tokenize(text)
    counts = {}
    for token in tokens:
        counts[token] = counts.get(token, 0) + 1
    for token, count in counts.items():
        index, sign = _bucket(token)
        weight = 1.0 + math.log(count)
        vector[index] += sign * weight
    norm = math.sqrt(sum(value * value for value in vector))
    if norm:
        vector = [value / norm for value in vector]
    return vector


def cosine_similarity(left: list[float], right: list[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    return sum(a * b for a, b in zip(left, right))


def _api_configured(settings: Settings) -> bool:
    return bool(
        settings.embedding_base_url
        and settings.embedding_api_key
        and settings.embedding_model
    )


def _resolved_backend(settings: Settings) -> str:
    backend = settings.embedding_backend.strip().lower()
    if backend == "auto":
        return "api" if _api_configured(settings) else "local"
    return backend


def embedding_configured(settings: Settings) -> bool:
    backend = _resolved_backend(settings)
    if backend == "api":
        return _api_configured(settings)
    if backend == "local":
        return bool(settings.embedding_local_model)
    return False


def embedding_model_label(settings: Settings) -> str:
    backend = _resolved_backend(settings)
    if backend == "api" and _api_configured(settings):
        return settings.embedding_model
    if backend == "local" and settings.embedding_local_model:
        return settings.embedding_local_model
    return "本地哈希向量"


@lru_cache(maxsize=2)
def _load_local_model(model_name: str, device: str):
    from sentence_transformers import SentenceTransformer

    try:
        return SentenceTransformer(
            model_name,
            device=device,
            local_files_only=True,
        )
    except Exception:
        return SentenceTransformer(model_name, device=device)


def _local_source(settings: Settings) -> str:
    identity = json.dumps(
        {
            "model": settings.embedding_local_model,
            "query_prefix": settings.embedding_query_prefix,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:8]
    return f"local:{settings.embedding_local_model}:{digest}"


def _local_embeddings(
    texts: list[str],
    settings: Settings,
    *,
    purpose: EmbeddingPurpose,
) -> list[list[float]]:
    inputs = (
        [f"{settings.embedding_query_prefix}{text}" for text in texts]
        if purpose == "query" and settings.embedding_query_prefix
        else texts
    )
    with _MODEL_LOCK:
        model = _load_local_model(
            settings.embedding_local_model,
            settings.embedding_local_device or "cpu",
        )
        vectors = model.encode(
            inputs,
            batch_size=32,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
    return [
        [float(value) for value in vector]
        for vector in vectors
    ]


def _api_embeddings(texts: list[str], settings: Settings) -> list[list[float]]:
    vectors: list[list[float]] = []
    for start in range(0, len(texts), 64):
        batch = texts[start : start + 64]
        payload = {
            "model": settings.embedding_model,
            "input": batch,
        }
        request = urllib.request.Request(
            f"{settings.embedding_base_url}/embeddings",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {settings.embedding_api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(
                request,
                timeout=settings.embedding_timeout_seconds,
            ) as response:
                data = json.loads(response.read().decode("utf-8"))
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Embedding 服务不可用：{exc}") from exc
        items = data.get("data") if isinstance(data, dict) else None
        if not isinstance(items, list) or len(items) != len(batch):
            raise RuntimeError("Embedding 服务返回格式不正确")
        items.sort(key=lambda item: item.get("index", 0))
        for item in items:
            vector = item.get("embedding")
            if not isinstance(vector, list) or not vector:
                raise RuntimeError("Embedding 服务返回空向量")
            vectors.append([float(value) for value in vector])
    return vectors


def embed_texts(
    texts: list[str],
    settings: Settings,
    *,
    purpose: EmbeddingPurpose = "document",
) -> EmbeddingResult:
    backend = _resolved_backend(settings)
    if backend == "api" and _api_configured(settings):
        try:
            return EmbeddingResult(
                vectors=_api_embeddings(texts, settings),
                source=f"api:{settings.embedding_model}",
            )
        except RuntimeError as exc:
            warning = str(exc)
            if settings.embedding_local_model:
                try:
                    return EmbeddingResult(
                        vectors=_local_embeddings(
                            texts,
                            settings,
                            purpose=purpose,
                        ),
                        source=_local_source(settings),
                        warning=warning + "，已降级为本地语义向量",
                    )
                except Exception as local_exc:
                    warning += f"；本地语义向量不可用：{local_exc}"
            return EmbeddingResult(
                vectors=[local_embedding(text) for text in texts],
                source=LOCAL_SOURCE,
                warning=warning + "，已降级为本地哈希向量",
            )
    if backend == "local":
        try:
            return EmbeddingResult(
                vectors=_local_embeddings(texts, settings, purpose=purpose),
                source=_local_source(settings),
            )
        except Exception as exc:
            return EmbeddingResult(
                vectors=[local_embedding(text) for text in texts],
                source=LOCAL_SOURCE,
                warning=f"本地语义向量不可用：{exc}，已降级为本地哈希向量",
            )
    return EmbeddingResult(
        vectors=[local_embedding(text) for text in texts],
        source=LOCAL_SOURCE,
        warning=(
            f"未知 Embedding backend：{backend}，已使用本地哈希向量"
            if backend not in {"hash"}
            else None
        ),
    )

