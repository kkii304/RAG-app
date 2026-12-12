from __future__ import annotations

import re
from typing import Any

from .config import Settings
from .context_builder import build_llm_context
from .llm import LlmUnavailable, generate_with_llm, llm_configured
from .embeddings import embed_texts
from .query_planning import QueryPlan, build_query_plan
from .reranking import rerank_results
from .retrieval import hybrid_search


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
    for index, item in enumerate(evidence[:3], start=1):
        lines.append(f"{index}. {_snippet(item['text'])} [S{index}]")
    lines.append("\n当前未配置大模型，以上为本地检索结果，没有进行额外的语言生成。")
    return "\n".join(lines)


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
    stale_embedding_count = sum(
        1
        for chunk in chunks
        if chunk.get("embedding")
        and chunk.get("embedding_source") != embedding.source
    )
    candidate_k = min(max(top_k * 3, 24), 60)
    merged: dict[str, dict[str, Any]] = {}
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
        if query_index == 0:
            query_weight = 2.0
        elif query_index == 1 and query_plan.standalone_query != query_plan.original_query:
            query_weight = 1.5
        else:
            query_weight = 1.0
        for rank, item in enumerate(query_results, start=1):
            entry = merged.setdefault(item["id"], dict(item))
            entry["rrf_score"] = entry.get("rrf_score", 0.0) + (
                query_weight / (60 + rank)
            )
            entry["best_hybrid_score"] = max(
                float(entry.get("best_hybrid_score", 0.0)),
                float(item.get("score", 0.0)),
            )
            matches = entry.setdefault("query_matches", [])
            if query not in matches:
                matches.append(query)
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
    evidence, rerank_warning = rerank_results(
        settings=settings,
        question=query_plan.standalone_query,
        items=ranked_candidates[:rerank_limit],
        top_k=top_k,
    )
    model_evidence, context_info = build_llm_context(evidence, settings)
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
        "context_info": context_info,
        "query_plan": query_plan,
        "warning": "；".join(
            value
            for value in (
                embedding.warning,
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
) -> tuple[str, list[dict[str, Any]]]:
    used_citations = {int(value) for value in re.findall(r"\[S(\d+)\]", answer)}
    valid_citations = [
        citation
        for index, citation in enumerate(citations, start=1)
        if index in used_citations
    ]
    if not valid_citations and evidence:
        answer = (
            answer.rstrip()
            + "\n\n资料依据：" + _snippet(evidence[0]["text"], max_length=420) + " [S1]"
        )
        valid_citations = citations[:1]
    return answer, valid_citations


def answer_question(
    *,
    settings: Settings,
    chunks: list[dict[str, Any]],
    question: str,
    top_k: int,
    history: list[dict[str, Any]] | None = None,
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
            "context_info": context_info,
            "query_plan": query_plan.to_dict(),
            "warning": embedding_warning,
        }

    if not llm_configured(settings):
        expanded_answer = normalize_answer_text(_extractive_answer(evidence))
        return {
            "answer": _combined_answer(retrieval_results, expanded_answer),
            "expanded_answer": expanded_answer,
            "retrieval_results": retrieval_results,
            "mode": "strict",
            "generated_by": "local_extractive",
            "model": None,
            "citations": citations,
            "context_info": context_info,
            "query_plan": query_plan.to_dict(),
            "warning": embedding_warning,
        }

    try:
        result = generate_with_llm(
            settings=settings,
            question=query_plan.standalone_query,
            evidence=model_evidence,
        )
        result.answer, valid_citations = select_used_citations(
            normalize_answer_text(result.answer),
            citations,
            evidence,
        )
        return {
            "answer": _combined_answer(retrieval_results, result.answer),
            "expanded_answer": result.answer,
            "retrieval_results": retrieval_results,
            "mode": "strict",
            "generated_by": "llm",
            "model": result.model,
            "citations": valid_citations,
            "context_info": context_info,
            "query_plan": query_plan.to_dict(),
            "warning": embedding_warning,
        }
    except LlmUnavailable as exc:
        expanded_answer = normalize_answer_text(_extractive_answer(evidence))
        return {
            "answer": _combined_answer(retrieval_results, expanded_answer),
            "expanded_answer": expanded_answer,
            "retrieval_results": retrieval_results,
            "mode": "strict",
            "generated_by": "local_extractive_fallback",
            "model": None,
            "citations": citations,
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
