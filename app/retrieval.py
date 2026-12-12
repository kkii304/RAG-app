from __future__ import annotations

import hashlib
import json
import math
import re
import threading
from collections import Counter, OrderedDict
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np

from .embeddings import LOCAL_SOURCE, local_embedding
from .text import tokenize


GENERIC_QUERY_TOKENS = {
    "与",
    "和",
    "及",
    "或",
    "的",
    "了",
    "吗",
    "呢",
    "是",
    "有",
    "关于",
    "有关",
    "问题",
    "请问",
    "请",
    "一下",
    "告诉",
    "帮我",
    "什么",
    "如何",
    "怎么",
    "哪些",
    "是否",
    "可以",
    "介绍",
    "说明",
    "总结",
    "整理",
    "相关",
    "内容",
    "里面",
    "知识库",
    "资料",
    "文档",
    "回答",
    "需要",
    "想要",
    "知道",
    "查找",
    "搜索",
    "多少",
    "哪些",
    "about",
    "related",
    "question",
    "please",
    "what",
    "how",
    "which",
    "tell",
    "me",
    "the",
    "and",
    "or",
}
ANN_MIN_CHUNKS = 2_000
INDEX_CACHE_SIZE = 4
_INDEX_CACHE: OrderedDict[str, "RetrievalIndex"] = OrderedDict()
_INDEX_CACHE_LOCK = threading.RLock()


def significant_query_tokens(question: str) -> list[str]:
    tokens = list(dict.fromkeys(tokenize(question)))
    significant = [
        token
        for token in tokens
        if token.lower() not in GENERIC_QUERY_TOKENS
    ]
    return significant or tokens


def _term_weight(token: str) -> float:
    return 3.0 if any(character.isascii() for character in token) else 1.0


@dataclass
class RetrievalIndex:
    chunks: list[dict[str, Any]]
    token_counts: list[Counter[str]]
    token_lengths: list[int]
    document_frequency: Counter[str]
    average_length: float
    vectors_by_source: dict[str, np.ndarray]
    chunk_indexes_by_source: dict[str, list[int]]
    vectors_by_chunk_id: dict[str, np.ndarray]
    ann_indexes: dict[str, Any]
    dense_backends: dict[str, str]

    @property
    def size(self) -> int:
        return len(self.chunks)


def _index_fingerprint(chunks: list[dict[str, Any]]) -> str:
    digest = hashlib.sha256()
    for chunk in chunks:
        digest.update(str(chunk.get("id", "")).encode("utf-8"))
        digest.update(str(chunk.get("embedding_source", "")).encode("utf-8"))
        digest.update(str(chunk.get("document_name", "")).encode("utf-8"))
        digest.update(str(chunk.get("location", "")).encode("utf-8"))
        digest.update(str(chunk.get("parent_text", "")).encode("utf-8"))
        digest.update(str(chunk.get("text", "")).encode("utf-8"))
        digest.update(str(chunk.get("embedding", "")).encode("utf-8"))
    return digest.hexdigest()


def _parse_chunk_vector(chunk: dict[str, Any]) -> tuple[str, list[float]]:
    source = str(chunk.get("embedding_source") or LOCAL_SOURCE)
    try:
        stored = chunk.get("embedding")
        vector = json.loads(stored) if isinstance(stored, str) and stored else []
    except json.JSONDecodeError:
        vector = []
    if not vector:
        vector = local_embedding(
            f"{chunk.get('document_name', '')}\n{chunk.get('text', '')}"
        )
        source = LOCAL_SOURCE
    return source, [float(value) for value in vector]


def build_retrieval_index(chunks: list[dict[str, Any]]) -> RetrievalIndex:
    token_counts: list[Counter[str]] = []
    token_lengths: list[int] = []
    document_frequency: Counter[str] = Counter()
    source_vectors: dict[str, list[tuple[int, list[float]]]] = {}
    for index, chunk in enumerate(chunks):
        try:
            tokens = json.loads(chunk.get("search_tokens") or "[]")
        except json.JSONDecodeError:
            tokens = []
        counts = Counter(tokens)
        token_counts.append(counts)
        token_lengths.append(len(tokens))
        document_frequency.update(counts.keys())
        source, vector = _parse_chunk_vector(chunk)
        source_vectors.setdefault(source, []).append((index, vector))

    vectors_by_source: dict[str, np.ndarray] = {}
    chunk_indexes_by_source: dict[str, list[int]] = {}
    vectors_by_chunk_id: dict[str, np.ndarray] = {}
    ann_indexes: dict[str, Any] = {}
    dense_backends: dict[str, str] = {}
    for source, entries in source_vectors.items():
        dimensions = {len(vector) for _, vector in entries}
        if len(dimensions) != 1:
            continue
        matrix = np.asarray([vector for _, vector in entries], dtype=np.float32)
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        matrix = np.divide(matrix, norms, out=np.zeros_like(matrix), where=norms > 0)
        vectors_by_source[source] = matrix
        chunk_indexes_by_source[source] = [index for index, _ in entries]
        for position, (chunk_index, _) in enumerate(entries):
            vectors_by_chunk_id[str(chunks[chunk_index]["id"])] = matrix[position]
        dense_backends[source] = "exact"
        if len(entries) >= ANN_MIN_CHUNKS:
            from usearch.index import Index

            ann = Index(
                ndim=matrix.shape[1],
                metric="cos",
                connectivity=16,
                expansion_add=128,
                expansion_search=64,
            )
            ann.add(
                np.arange(len(entries), dtype=np.uint64),
                matrix,
                copy=True,
            )
            ann_indexes[source] = ann
            dense_backends[source] = "usearch_hnsw"

    average_length = sum(token_lengths) / max(len(token_lengths), 1)
    return RetrievalIndex(
        chunks=chunks,
        token_counts=token_counts,
        token_lengths=token_lengths,
        document_frequency=document_frequency,
        average_length=average_length,
        vectors_by_source=vectors_by_source,
        chunk_indexes_by_source=chunk_indexes_by_source,
        vectors_by_chunk_id=vectors_by_chunk_id,
        ann_indexes=ann_indexes,
        dense_backends=dense_backends,
    )


def get_retrieval_index(chunks: list[dict[str, Any]]) -> RetrievalIndex:
    fingerprint = _index_fingerprint(chunks)
    with _INDEX_CACHE_LOCK:
        cached = _INDEX_CACHE.get(fingerprint)
        if cached is not None:
            _INDEX_CACHE.move_to_end(fingerprint)
            return cached
        built = build_retrieval_index(chunks)
        _INDEX_CACHE[fingerprint] = built
        while len(_INDEX_CACHE) > INDEX_CACHE_SIZE:
            _INDEX_CACHE.popitem(last=False)
        return built


def clear_retrieval_index_cache() -> None:
    with _INDEX_CACHE_LOCK:
        _INDEX_CACHE.clear()


def build_prf_query(
    chunks: list[dict[str, Any]],
    seeds: list[dict[str, Any]],
    original_query: str,
    *,
    max_terms: int = 6,
) -> str | None:
    if not seeds or max_terms <= 0:
        return None
    index = get_retrieval_index(chunks)
    positions = {
        str(chunk["id"]): position
        for position, chunk in enumerate(index.chunks)
    }
    query_tokens = set(significant_query_tokens(original_query))
    term_frequency: Counter[str] = Counter()
    term_documents = Counter()
    for seed in seeds:
        position = positions.get(str(seed["id"]))
        if position is None:
            continue
        tokens = {
            token
            for token in index.token_counts[position]
            if token not in GENERIC_QUERY_TOKENS
            and token not in query_tokens
            and len(token) >= 2
            and not token.isdigit()
        }
        term_frequency.update(tokens)
        term_documents.update(tokens)

    scored_terms = []
    for token, frequency in term_frequency.items():
        document_frequency = index.document_frequency[token]
        idf = math.log(
            (index.size + 1) / (document_frequency + 1)
        ) + 1.0
        scored_terms.append(
            (
                frequency * idf,
                term_documents[token],
                token,
            )
        )
    scored_terms.sort(reverse=True)
    selected: list[str] = []
    for _, _, token in scored_terms:
        if token in selected:
            continue
        selected.append(token)
        if len(selected) >= max_terms:
            break
    if not selected:
        return None
    return f"{original_query} {' '.join(selected)}"


def _indexed_bm25_search(
    index: RetrievalIndex,
    question: str,
    top_k: int,
    *,
    query_tokens: list[str] | None = None,
) -> list[dict[str, Any]]:
    resolved_query_tokens = query_tokens or tokenize(question)
    query_counts = Counter(resolved_query_tokens)
    if not query_counts:
        return []
    total_docs = index.size
    k1 = 1.5
    b = 0.75
    compact_question = re.sub(r"\s+", "", question)
    ranked: list[dict[str, Any]] = []
    for chunk_index, chunk in enumerate(index.chunks):
        counts = index.token_counts[chunk_index]
        score = 0.0
        for token, query_frequency in query_counts.items():
            frequency = counts.get(token, 0)
            if not frequency:
                continue
            document_frequency = index.document_frequency[token]
            idf = math.log(
                1
                + (total_docs - document_frequency + 0.5)
                / (document_frequency + 0.5)
            )
            denominator = frequency + k1 * (
                1
                - b
                + b * index.token_lengths[chunk_index] / max(index.average_length, 1)
            )
            score += (
                idf
                * (frequency * (k1 + 1) / denominator)
                * (1 + math.log(query_frequency))
                * _term_weight(token)
            )

        compact_text = re.sub(r"\s+", "", str(chunk.get("text") or ""))
        if len(compact_question) >= 2 and compact_question in compact_text:
            score += 3.0
        document_name = str(chunk.get("document_name") or "")
        for token in resolved_query_tokens:
            if not any(character.isascii() for character in token):
                continue
            if re.search(
                rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])",
                compact_text.lower(),
            ):
                score += 14.0
            if re.search(
                rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])",
                document_name.lower(),
            ):
                score += 9.0
        if score > 0:
            result = dict(chunk)
            result["score"] = round(score, 6)
            ranked.append(result)
    ranked.sort(key=lambda item: item["score"], reverse=True)
    return ranked[:top_k]


def _indexed_dense_search(
    index: RetrievalIndex,
    query_embedding: list[float],
    query_source: str,
    top_k: int,
) -> list[tuple[float, dict[str, Any]]]:
    matrix = index.vectors_by_source.get(query_source)
    if matrix is None or matrix.shape[1] != len(query_embedding):
        return []
    query = np.asarray(query_embedding, dtype=np.float32)
    norm = float(np.linalg.norm(query))
    if norm <= 0:
        return []
    query = query / norm
    limit = min(max(top_k, 1), len(index.chunk_indexes_by_source[query_source]))
    ann = index.ann_indexes.get(query_source)
    if ann is not None:
        matches = ann.search(query, limit)
        scored = [
            (1.0 - float(distance), int(key))
            for key, distance in zip(matches.keys, matches.distances)
        ]
    else:
        scores = matrix @ query
        order = np.argsort(-scores)[:limit]
        scored = [(float(scores[position]), int(position)) for position in order]
    chunk_indexes = index.chunk_indexes_by_source[query_source]
    return [
        (score, index.chunks[chunk_indexes[position]])
        for score, position in scored
        if score > 0
    ]


def _mmr_rerank(
    candidates: list[dict[str, Any]],
    index: RetrievalIndex,
    *,
    mmr_lambda: float,
    limit: int,
) -> list[dict[str, Any]]:
    if not candidates:
        return []
    lambda_value = min(max(mmr_lambda, 0.0), 1.0)
    max_relevance = max(float(item.get("score", 0.0)) for item in candidates) or 1.0
    remaining = list(candidates)
    selected: list[dict[str, Any]] = []
    selected_vectors: list[np.ndarray] = []
    while remaining and len(selected) < limit:
        best_item = None
        best_score = float("-inf")
        best_vector = None
        for item in remaining:
            vector = index.vectors_by_chunk_id.get(str(item["id"]))
            redundancy = (
                max(float(vector @ selected_vector) for selected_vector in selected_vectors)
                if vector is not None and selected_vectors
                else 0.0
            )
            relevance = float(item.get("score", 0.0)) / max_relevance
            mmr_score = lambda_value * relevance - (1.0 - lambda_value) * redundancy
            if mmr_score > best_score:
                best_item = item
                best_score = mmr_score
                best_vector = vector
        if best_item is None:
            break
        best_item["mmr_score"] = round(best_score, 8)
        selected.append(best_item)
        remaining.remove(best_item)
        if best_vector is not None:
            selected_vectors.append(best_vector)
    return selected


def bm25_search(
    chunks: list[dict[str, Any]],
    question: str,
    top_k: int = 8,
    *,
    query_tokens: list[str] | None = None,
) -> list[dict[str, Any]]:
    if not chunks:
        return []

    resolved_query_tokens = query_tokens or tokenize(question)
    query_counts = Counter(resolved_query_tokens)
    if not query_counts:
        return []

    parsed_chunks: list[tuple[dict[str, Any], list[str]]] = []
    for chunk in chunks:
        try:
            tokens = json.loads(chunk.get("search_tokens") or "[]")
        except json.JSONDecodeError:
            tokens = []
        parsed_chunks.append((chunk, tokens))

    total_docs = len(parsed_chunks)
    average_length = sum(len(tokens) for _, tokens in parsed_chunks) / max(total_docs, 1)
    doc_freq = Counter()
    for _, tokens in parsed_chunks:
        doc_freq.update(set(tokens))

    k1 = 1.5
    b = 0.75
    ranked: list[dict[str, Any]] = []
    compact_question = re.sub(r"\s+", "", question)

    for chunk, tokens in parsed_chunks:
        counts = Counter(tokens)
        score = 0.0
        for token, query_frequency in query_counts.items():
            frequency = counts.get(token, 0)
            if not frequency:
                continue
            idf = math.log(1 + (total_docs - doc_freq[token] + 0.5) / (doc_freq[token] + 0.5))
            denominator = frequency + k1 * (1 - b + b * len(tokens) / max(average_length, 1))
            score += (
                idf
                * (frequency * (k1 + 1) / denominator)
                * (1 + math.log(query_frequency))
                * _term_weight(token)
            )

        compact_text = re.sub(r"\s+", "", chunk["text"])
        if len(compact_question) >= 2 and compact_question in compact_text:
            score += 3.0
        document_name = str(chunk.get("document_name") or "")
        for token in resolved_query_tokens:
            if any(character.isascii() for character in token):
                if re.search(
                    rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])",
                    compact_text.lower(),
                ):
                    score += 14.0
                if re.search(
                    rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])",
                    document_name.lower(),
                ):
                    score += 9.0

        if score > 0:
            result = dict(chunk)
            result["score"] = round(score, 6)
            ranked.append(result)

    ranked.sort(key=lambda item: item["score"], reverse=True)
    return ranked[:top_k]


def hybrid_search(
    chunks: list[dict[str, Any]],
    question: str,
    *,
    query_embedding: list[float] | None = None,
    query_source: str = LOCAL_SOURCE,
    top_k: int = 8,
    fusion_mode: Literal["rrf", "weighted"] = "rrf",
    lexical_weight: float = 1.0,
    vector_weight: float = 1.5,
    rrf_k: int = 60,
    weighted_vector_weight: float = 0.16,
    mmr_lambda: float | None = None,
) -> list[dict[str, Any]]:
    lexical_weight = max(0.0, lexical_weight)
    vector_weight = max(0.0, vector_weight)
    rrf_k = max(1, rrf_k)
    query_tokens = significant_query_tokens(question)
    candidate_k = max(top_k * 2, 30)
    retrieval_index = get_retrieval_index(chunks)
    lexical = _indexed_bm25_search(
        retrieval_index,
        question,
        candidate_k,
        query_tokens=query_tokens,
    )
    lexical_rank = {item["id"]: rank for rank, item in enumerate(lexical, start=1)}
    lexical_scores = {item["id"]: float(item.get("score", 0.0)) for item in lexical}

    if query_embedding is None:
        query_embedding = local_embedding(question)
        query_source = LOCAL_SOURCE

    vector_candidates = _indexed_dense_search(
        retrieval_index,
        query_embedding,
        query_source,
        candidate_k,
    )
    vector_rank = {
        item[1]["id"]: rank for rank, item in enumerate(vector_candidates, start=1)
    }

    merged: dict[str, dict[str, Any]] = {}
    for item in lexical:
        merged[item["id"]] = dict(item)
    for score, item in vector_candidates:
        merged.setdefault(item["id"], dict(item))
    vector_scores = {item["id"]: score for score, item in vector_candidates}
    max_lexical = max(lexical_scores.values(), default=0.0)
    max_vector = max(vector_scores.values(), default=0.0)
    total_query_weight = sum(_term_weight(token) for token in query_tokens) or 1.0
    reranked = []
    for item in merged.values():
        try:
            tokens = json.loads(item.get("search_tokens") or "[]")
        except json.JSONDecodeError:
            tokens = []
        token_set = set(tokens)
        text = re.sub(r"\s+", "", str(item.get("text") or ""))
        document_name = str(item.get("document_name") or "").lower()
        matched_weight = 0.0
        title_weight = 0.0
        for token in query_tokens:
            weight = _term_weight(token)
            if token in token_set or token.lower() in text.lower():
                matched_weight += weight
            if token.lower() in document_name:
                title_weight += weight
        coverage = matched_weight / total_query_weight
        title_coverage = title_weight / total_query_weight
        lexical_normalized = (
            lexical_scores.get(item["id"], 0.0) / max_lexical if max_lexical else 0.0
        )
        vector_normalized = (
            max(0.0, vector_scores.get(item["id"], 0.0)) / max_vector
            if max_vector
            else 0.0
        )
        if fusion_mode == "weighted":
            score = (
                lexical_normalized * 0.62
                + coverage * 0.24
                + title_coverage * 0.18
                + vector_normalized * weighted_vector_weight
            )
            if coverage == 0 and query_tokens:
                score -= 0.12
        else:
            lexical_rrf = lexical_rank.get(item["id"])
            vector_rrf = vector_rank.get(item["id"])
            score = (
                (
                    lexical_weight / (rrf_k + lexical_rrf)
                    if lexical_rrf
                    else 0.0
                )
                + (
                    vector_weight / (rrf_k + vector_rrf)
                    if vector_rrf
                    else 0.0
                )
                + coverage * 0.01
                + title_coverage * 0.01
            )
        item["score"] = round(max(score, 0.0), 8)
        item["lexical_rank"] = lexical_rank.get(item["id"])
        item["vector_rank"] = vector_rank.get(item["id"])
        item["lexical_score"] = round(
            lexical_scores.get(item["id"], 0.0),
            8,
        )
        item["vector_score"] = round(
            vector_scores.get(item["id"], 0.0),
            8,
        )
        item["term_coverage"] = round(coverage, 4)
        reranked.append(item)
    reranked.sort(key=lambda item: item["score"], reverse=True)
    if mmr_lambda is not None:
        reranked = _mmr_rerank(
            reranked,
            retrieval_index,
            mmr_lambda=mmr_lambda,
            limit=top_k,
        )
    return reranked[:top_k]

