from __future__ import annotations

import re
from typing import Any

from .config import Settings
from .context_builder import build_llm_context, select_generation_history
from .security import redact_pii
from .llm import LlmUnavailable, generate_with_llm, llm_configured
from .embeddings import embed_texts
from .query_planning import QueryPlan, build_query_plan
from .reranking import rerank_results
from .retrieval import build_prf_query, hybrid_search


def normalize_answer_text(text: str) -> str:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    output: list[str] = []
    bullet_number = 0
    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            if output and output[-1] != "":
                output.append("")
            continue
        if re.fullmatch(r"[-*_]{3,}", line):
            continue
        line = re.sub(r"^#{1,6}\s*", "", line)
        line = (
            line.replace("**", "")
            .replace("*", "")
            .replace("__", "")
            .replace("`", "")
        )
        bullet = re.match(r"^[-*+]\s+(.+)$", line)
        if bullet:
            bullet_number += 1
            output.append(f"（{bullet_number}）{bullet.group(1).strip()}")
            continue
        if re.match(r"^[一二三四五六七八九十]+、", line) or re.match(
            r"^\d+\.\s*", line
        ):
            bullet_number = 0
        line = re.sub(r"^(\d+)\)\s*", r"\1. ", line)
        output.append(line)
    while output and output[-1] == "":
        output.pop()
    return "\n".join(output)


def _snippet(text: str, max_length: int = 520) -> str:
    compact = re.sub(r"\s+", " ", text).strip()
    if len(compact) <= max_length:
        return compact
    return compact[:max_length].rstrip() + "…"


def _retrieval_results(
    evidence: list[dict[str, Any]],
    citations: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return [
        {
            "id": citation["id"],
            "document_id": citation["document_id"],
            "document_name": citation["document_name"],
            "location": citation["location"],
            "text": evidence[index]["text"],
            "page_number": evidence[index].get("page_number"),
            "slide_number": evidence[index].get("slide_number"),
            "sheet_name": evidence[index].get("sheet_name"),
            "score": evidence[index].get("score"),
        }
        for index, citation in enumerate(citations)
    ]


def _combined_answer(
    retrieval_results: list[dict[str, Any]],
    expanded_answer: str,
) -> str:
    retrieval_text = "\n\n".join(
        f"[{item['id']}] {item['document_name']} · {item['location']}\n{item['text']}"
        for item in retrieval_results
    )
    return (
        f"【检索原文】\n{retrieval_text or '未检索到相关资料。'}"
        f"\n\n【模型补充回答】\n{expanded_answer}"
    )


def _extractive_answer(evidence: list[dict[str, Any]]) -> str:
    if not evidence:
        return "当前知识库中没有找到足够依据回答这个问题。"
    lines = ["以下是从你的知识库中检索到的相关内容："]
    selected: list[tuple[int, dict[str, Any]]] = []
    seen: set[tuple[str, str]] = set()
    for index, item in enumerate(evidence, start=1):
        key = (
            str(item.get("document_id") or item.get("document_name")),
            str(item.get("parent_text") or item.get("text")),
        )
        if key in seen:
            continue
        seen.add(key)
        selected.append((index, item))
        if len(selected) >= 5:
            break
    for answer_index, (citation_index, item) in enumerate(selected, start=1):
        lines.append(
            f"{answer_index}. {_snippet(item['text'])} [S{citation_index}]"
        )
    lines.append("\n当前未配置大模型，以上为本地检索结果，没有进行额外的语言生成。")
    return "\n".join(lines)


def _merge_query_results(
    merged: dict[str, dict[str, Any]],
    results: list[dict[str, Any]],
    *,
    query: str,
    weight: float,
) -> None:
    for rank, item in enumerate(results, start=1):
        entry = merged.setdefault(item["id"], dict(item))
        entry["rrf_score"] = entry.get("rrf_score", 0.0) + (
            weight / (60 + rank)
        )
        entry["best_hybrid_score"] = max(
            float(entry.get("best_hybrid_score", 0.0)),
            float(item.get("score", 0.0)),
        )
        matches = entry.setdefault("query_matches", [])
        if query not in matches:
            matches.append(query)


def _apply_query_coverage(
    candidates: list[dict[str, Any]],
    coverage_ids: list[str],
    *,
    top_k: int,
) -> list[dict[str, Any]]:
    by_id = {item["id"]: item for item in candidates}
    selected_ids = [
        value
        for value in dict.fromkeys(coverage_ids)
        if value in by_id
    ][:top_k]
    for item in candidates:
        if len(selected_ids) >= top_k:
            break
        if item["id"] not in selected_ids:
            selected_ids.append(item["id"])
    selected = set(selected_ids)
    return [
        item
        for item in candidates
        if item["id"] in selected
    ][:top_k]


def prepare_answer_context(
    *,
    settings: Settings,
    chunks: list[dict[str, Any]],
    question: str,
    top_k: int,
    history: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    query_plan = build_query_plan(
        settings=settings,
        question=question,
        history=history,
    )
    queries = list(query_plan.queries)
    embedding = embed_texts(queries, settings, purpose="query")
    embedding_warnings = [embedding.warning]
    stale_embedding_count = sum(
        1
        for chunk in chunks
        if chunk.get("embedding")
        and chunk.get("embedding_source") != embedding.source
    )
    candidate_k = min(
        max(top_k * 3, settings.retrieval_multi_query_candidates),
        100,
    )
    merged: dict[str, dict[str, Any]] = {}
    results_by_query: list[list[dict[str, Any]]] = []
    for query_index, query in enumerate(queries):
        query_embedding = (
            embedding.vectors[query_index]
            if query_index < len(embedding.vectors)
            else None
        )
        query_results = hybrid_search(
            chunks,
            query,
            query_embedding=query_embedding,
            query_source=embedding.source,
            top_k=candidate_k,
            lexical_weight=settings.retrieval_lexical_weight,
            vector_weight=settings.retrieval_vector_weight,
            rrf_k=settings.retrieval_rrf_k,
        )
        results_by_query.append(query_results)
        if query_index == 0:
            query_weight = settings.query_original_weight
        elif query_index == 1 and query_plan.standalone_query != query_plan.original_query:
            query_weight = settings.query_rewrite_weight
        else:
            query_weight = settings.query_expansion_weight
        _merge_query_results(
            merged,
            query_results,
            query=query,
            weight=query_weight,
        )

    initial_query_count = len(queries)
    prf_query = None
    if settings.query_prf_enabled and results_by_query[0]:
        prf_query = build_prf_query(
            chunks,
            results_by_query[0][: max(1, settings.query_prf_seed_count)],
            query_plan.standalone_query,
            max_terms=max(1, settings.query_prf_max_terms),
        )
        if prf_query and prf_query not in queries:
            prf_embedding = embed_texts(
                [prf_query],
                settings,
                purpose="query",
            )
            embedding_warnings.append(prf_embedding.warning)
            prf_results = hybrid_search(
                chunks,
                prf_query,
                query_embedding=(
                    prf_embedding.vectors[0]
                    if prf_embedding.vectors
                    else None
                ),
                query_source=prf_embedding.source,
                top_k=candidate_k,
                lexical_weight=settings.retrieval_lexical_weight,
                vector_weight=settings.retrieval_vector_weight,
                rrf_k=settings.retrieval_rrf_k,
            )
            results_by_query.append(prf_results)
            _merge_query_results(
                merged,
                prf_results,
                query=prf_query,
                weight=settings.query_prf_weight,
            )
            query_plan = QueryPlan(
                original_query=query_plan.original_query,
                standalone_query=query_plan.standalone_query,
                expansions=(*query_plan.expansions, prf_query),
                warning=query_plan.warning,
                method=query_plan.method,
            )
    ranked_candidates = sorted(
        merged.values(),
        key=lambda item: (
            float(item.get("rrf_score", 0.0)),
            float(item.get("best_hybrid_score", 0.0)),
        ),
        reverse=True,
    )
    for item in ranked_candidates:
        item["score"] = round(float(item.pop("rrf_score", 0.0)), 8)
        item["hybrid_score"] = round(
            float(item.get("best_hybrid_score", 0.0)),
            8,
        )
    rerank_limit = min(
        max(top_k, settings.retrieval_rerank_candidates),
        100,
    )
    coverage_ids = [
        results[0]["id"]
        for results in results_by_query[1:initial_query_count]
        if results
    ]
    rerank_pool = list(ranked_candidates[:rerank_limit])
    existing_ids = {item["id"] for item in rerank_pool}
    for coverage_id in coverage_ids:
        if coverage_id in existing_ids:
            continue
        coverage_item = next(
            (
                item
                for item in ranked_candidates
                if item["id"] == coverage_id
            ),
            None,
        )
        if coverage_item is not None:
            rerank_pool.append(coverage_item)
            existing_ids.add(coverage_id)
    reranked_candidates, rerank_warning = rerank_results(
        settings=settings,
        question=query_plan.standalone_query,
        items=rerank_pool,
        top_k=min(len(rerank_pool), rerank_limit + len(coverage_ids)),
    )
    if settings.query_coverage_fusion_enabled:
        evidence = _apply_query_coverage(
            reranked_candidates,
            coverage_ids,
            top_k=top_k,
        )
    else:
        evidence = reranked_candidates[:top_k]
    model_evidence, context_info = build_llm_context(evidence, settings)
    generation_history = select_generation_history(history, settings)
    citations = [
        {
            "id": f"S{index}",
            "document_id": item["document_id"],
            "document_name": item["document_name"],
            "location": item["location"],
            "text": item["text"],
            "page_number": item.get("page_number"),
            "slide_number": item.get("slide_number"),
            "sheet_name": item.get("sheet_name"),
            "score": item["score"],
        }
        for index, item in enumerate(evidence, start=1)
    ]
    return {
        "evidence": evidence,
        "citations": citations,
        "retrieval_results": _retrieval_results(evidence, citations),
        "model_evidence": model_evidence,
        "generation_history": generation_history,
        "context_info": context_info,
        "query_plan": query_plan,
        "warning": "；".join(
            value
            for value in (
                *embedding_warnings,
                query_plan.warning,
                rerank_warning,
                (
                    f"{stale_embedding_count} 个 chunk 使用了旧 Embedding，"
                    "请重建索引后才能启用新的语义检索"
                    if stale_embedding_count
                    else None
                ),
            )
            if value
        ),
    }


def build_local_answer(evidence: list[dict[str, Any]]) -> str:
    return _extractive_answer(evidence)


def select_used_citations(
    answer: str,
    citations: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
    allowed_source_ids: set[str] | None = None,
) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    citation_ids = {citation["id"] for citation in citations}
    allowed = allowed_source_ids or citation_ids
    used_citations = {
        int(value)
        for value in re.findall(r"\[S(\d+)\]", answer)
    }
    invalid_ids = [
        f"S{index}"
        for index in sorted(used_citations)
        if f"S{index}" not in citation_ids or f"S{index}" not in allowed
    ]

    def replace_citation(match: re.Match[str]) -> str:
        source_id = f"S{match.group(1)}"
        return match.group(0) if source_id in allowed and source_id in citation_ids else ""

    answer = re.sub(r"\[S(\d+)\]", replace_citation, answer)
    valid_ids = {
        f"S{index}"
        for index in used_citations
        if f"S{index}" in citation_ids and f"S{index}" in allowed
    }
    valid_citations = [
        citation
        for citation in citations
        if citation["id"] in valid_ids
    ]
    fallback_applied = False
    fallback_citation = next(
        (citation for citation in citations if citation["id"] in allowed),
        None,
    )
    if not valid_citations and evidence and fallback_citation is not None:
        fallback_index = citations.index(fallback_citation)
        answer = (
            answer.rstrip()
            + "\n\n资料依据："
            + _snippet(evidence[fallback_index]["text"], max_length=420)
            + f" [{fallback_citation['id']}]"
        )
        valid_citations = [fallback_citation]
        fallback_applied = True
    return answer, valid_citations, {
        "used_ids": sorted(f"S{index}" for index in used_citations),
        "valid_ids": sorted(citation["id"] for citation in valid_citations),
        "invalid_ids": invalid_ids,
        "fallback_applied": fallback_applied,
    }


def _answer_question_inner(
    *,
    settings: Settings,
    chunks: list[dict[str, Any]],
    question: str,
    top_k: int,
    history: list[dict[str, Any]] | None = None,
    system_prompt: str | None = None,
) -> dict[str, Any]:
    context = prepare_answer_context(
        settings=settings,
        chunks=chunks,
        question=question,
        top_k=top_k,
        history=history,
    )
    evidence = context["evidence"]
    citations = context["citations"]
    retrieval_results = context["retrieval_results"]
    model_evidence = context["model_evidence"]
    generation_history = context["generation_history"]
    context_info = context["context_info"]
    query_plan: QueryPlan = context["query_plan"]
    embedding_warning = context["warning"]

    if not evidence:
        expanded_answer = "当前知识库中没有找到足够依据回答这个问题。"
        return {
            "answer": _combined_answer([], expanded_answer),
            "expanded_answer": expanded_answer,
            "retrieval_results": [],
            "mode": "strict",
            "generated_by": "none",
            "model": None,
            "citations": [],
            "citation_info": {
                "used_ids": [],
                "valid_ids": [],
                "invalid_ids": [],
                "fallback_applied": False,
            },
            "context_info": context_info,
            "query_plan": query_plan.to_dict(),
            "warning": embedding_warning,
        }

    if not llm_configured(settings):
        expanded_answer = normalize_answer_text(_extractive_answer(evidence))
        expanded_answer, valid_citations, citation_info = select_used_citations(
            expanded_answer,
            citations,
            evidence,
        )
        return {
            "answer": _combined_answer(retrieval_results, expanded_answer),
            "expanded_answer": expanded_answer,
            "retrieval_results": retrieval_results,
            "mode": "strict",
            "generated_by": "local_extractive",
            "model": None,
            "citations": valid_citations,
            "citation_info": citation_info,
            "context_info": context_info,
            "query_plan": query_plan.to_dict(),
            "warning": embedding_warning,
        }

    try:
        result = generate_with_llm(
            settings=settings,
            question=query_plan.standalone_query,
            evidence=model_evidence,
            history=generation_history,
            system_prompt=system_prompt,
        )
        result.answer, valid_citations, citation_info = select_used_citations(
            normalize_answer_text(result.answer),
            citations,
            evidence,
            allowed_source_ids={
                str(item.get("source_id"))
                for item in model_evidence
                if item.get("source_id")
            },
        )
        return {
            "answer": _combined_answer(retrieval_results, result.answer),
            "expanded_answer": result.answer,
            "retrieval_results": retrieval_results,
            "mode": "strict",
            "generated_by": "llm",
            "model": result.model,
            "citations": valid_citations,
            "citation_info": citation_info,
            "context_info": context_info,
            "query_plan": query_plan.to_dict(),
            "warning": embedding_warning,
        }
    except LlmUnavailable as exc:
        expanded_answer = normalize_answer_text(_extractive_answer(evidence))
        expanded_answer, valid_citations, citation_info = select_used_citations(
            expanded_answer,
            citations,
            evidence,
        )
        return {
            "answer": _combined_answer(retrieval_results, expanded_answer),
            "expanded_answer": expanded_answer,
            "retrieval_results": retrieval_results,
            "mode": "strict",
            "generated_by": "local_extractive_fallback",
            "model": None,
            "citations": valid_citations,
            "citation_info": citation_info,
            "context_info": context_info,
            "query_plan": query_plan.to_dict(),
            "warning": "；".join(
                value
                for value in (
                    embedding_warning,
                    f"模型调用失败，已降级为本地检索：{exc}",
                )
                if value
            ),
        }


def answer_question(
    *,
    settings: Settings,
    chunks: list[dict[str, Any]],
    question: str,
    top_k: int,
    history: list[dict[str, Any]] | None = None,
    system_prompt: str | None = None,
) -> dict[str, Any]:
    """对外入口：在原答案链路上叠加输出侧 PII 脱敏（V1.2）。"""
    result = _answer_question_inner(
        settings=settings,
        chunks=chunks,
        question=question,
        top_k=top_k,
        history=history,
        system_prompt=system_prompt,
    )
    if getattr(settings, "pii_redaction_enabled", True):
        for key in ("answer", "expanded_answer"):
            if isinstance(result.get(key), str):
                result[key] = redact_pii(result[key])
    return result
