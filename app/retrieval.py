from __future__ import annotations

import json
import math
import re
from collections import Counter
from typing import Any, Literal

from .embeddings import LOCAL_SOURCE, cosine_similarity, local_embedding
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
) -> list[dict[str, Any]]:
    lexical_weight = max(0.0, lexical_weight)
    vector_weight = max(0.0, vector_weight)
    rrf_k = max(1, rrf_k)
    query_tokens = significant_query_tokens(question)
    candidate_k = max(top_k * 2, 30)
    lexical = bm25_search(
        chunks,
        question,
        top_k=candidate_k,
        query_tokens=query_tokens,
    )
    lexical_rank = {item["id"]: rank for rank, item in enumerate(lexical, start=1)}
    lexical_scores = {item["id"]: float(item.get("score", 0.0)) for item in lexical}

    if query_embedding is None:
        query_embedding = local_embedding(question)
        query_source = LOCAL_SOURCE

    vector_scored: list[tuple[float, dict[str, Any]]] = []
    for chunk in chunks:
        try:
            stored = chunk.get("embedding")
            vector = json.loads(stored) if isinstance(stored, str) and stored else []
        except json.JSONDecodeError:
            vector = []
        source = chunk.get("embedding_source") or LOCAL_SOURCE
        if source != query_source and query_source != LOCAL_SOURCE:
            score = 0.0
        else:
            if not vector:
                vector = local_embedding(
                    f"{chunk.get('document_name', '')}\n{chunk.get('text', '')}"
                )
            score = cosine_similarity(query_embedding, vector)
        if score > 0:
            vector_scored.append((score, chunk))
    vector_scored.sort(key=lambda item: item[0], reverse=True)
    vector_candidates = vector_scored[:candidate_k]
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
    return reranked[:top_k]

