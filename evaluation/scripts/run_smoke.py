from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
import time
from collections import Counter
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.answering import answer_question
from app.chunking import ChunkConfig, chunk_units
from app.config import DEFAULT_SETTINGS
from app.db import Database
from app.embeddings import embed_texts
from app.model_config import effective_settings
from app.parsing import parse_file
from app.text import tokenize


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def normalize_text(text: str) -> str:
    return re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", text)


def text_ngrams(text: str, size: int = 4) -> set[str]:
    normalized = normalize_text(text)
    if len(normalized) <= size:
        return {normalized} if normalized else set()
    return {
        normalized[index : index + size]
        for index in range(len(normalized) - size + 1)
    }


def coverage(reference: str, candidate: str) -> float:
    reference_ngrams = text_ngrams(reference)
    if not reference_ngrams:
        return 0.0
    return len(reference_ngrams.intersection(text_ngrams(candidate))) / len(
        reference_ngrams
    )


def precision(reference: str, candidate: str) -> float:
    candidate_ngrams = text_ngrams(candidate)
    if not candidate_ngrams:
        return 0.0
    return len(candidate_ngrams.intersection(text_ngrams(reference))) / len(
        candidate_ngrams
    )


def build_chunks(
    *,
    dataset_dir: Path,
    manifest: dict[str, Any],
    documents: list[dict[str, Any]],
    settings: Any,
) -> tuple[list[dict[str, Any]], list[str]]:
    corpus_root = dataset_dir / str(manifest["corpus_root"])
    config = ChunkConfig(
        chunk_size=settings.chunk_size,
        chunk_overlap=settings.chunk_overlap,
    )
    chunks: list[dict[str, Any]] = []
    warnings: list[str] = []
    for document in documents:
        source_path = corpus_root / str(document["path"])
        parsed = parse_file(source_path, source_path.suffix.lower())
        warnings.extend(f"{document['id']}: {warning}" for warning in parsed.warnings)
        units = chunk_units(
            parsed,
            document_name=str(document["title"]),
            ext=source_path.suffix.lower(),
            config=config,
        )
        for index, unit in enumerate(units):
            embedding_text = unit.embedding_text or (
                f"{document['title']}\n{unit.location}\n{unit.text}"
            )
            chunks.append(
                {
                    "id": f"{document['id']}:{index}",
                    "document_id": document["id"],
                    "document_name": document["title"],
                    "text": unit.text,
                    "location": unit.location,
                    "page_number": unit.page_number,
                    "slide_number": unit.slide_number,
                    "sheet_name": unit.sheet_name,
                    "parent_text": unit.parent_text or "",
                    "embedding_text": embedding_text,
                    "search_tokens": json.dumps(
                        tokenize(embedding_text),
                        ensure_ascii=False,
                    ),
                    "embedding": "[]",
                    "embedding_source": "pending",
                }
            )
    embeddings = embed_texts(
        [str(chunk["embedding_text"]) for chunk in chunks],
        settings,
        purpose="document",
    )
    if embeddings.warning:
        warnings.append(embeddings.warning)
    for chunk, vector in zip(chunks, embeddings.vectors):
        chunk["embedding"] = json.dumps(vector, separators=(",", ":"))
        chunk["embedding_source"] = embeddings.source
    return chunks, warnings


def page_ndcg(
    retrieved_pages: list[int | None],
    relevant_pages: set[int],
    k: int,
) -> float:
    gains = [
        1.0 if page in relevant_pages else 0.0
        for page in retrieved_pages[:k]
    ]
    dcg = sum(
        gain / math.log2(rank + 1)
        for rank, gain in enumerate(gains, start=1)
    )
    ideal_count = min(len(relevant_pages), k)
    idcg = sum(
        1.0 / math.log2(rank + 1)
        for rank in range(1, ideal_count + 1)
    )
    return dcg / idcg if idcg else 0.0


def first_relevant_rank(
    retrieved_pages: list[int | None],
    relevant_pages: set[int],
    k: int,
) -> int | None:
    return next(
        (
            rank
            for rank, page in enumerate(retrieved_pages[:k], start=1)
            if page in relevant_pages
        ),
        None,
    )


def evaluate_query(
    *,
    query: dict[str, Any],
    chunks: list[dict[str, Any]],
    settings: Any,
    top_k: int,
) -> dict[str, Any]:
    allowed_documents = set(query["allowed_document_ids"])
    query_chunks = [
        chunk
        for chunk in chunks
        if chunk["document_id"] in allowed_documents
    ]
    started = time.perf_counter()
    response = answer_question(
        settings=settings,
        chunks=query_chunks,
        question=query["question"],
        top_k=top_k,
        history=query.get("history") or None,
    )
    latency_ms = (time.perf_counter() - started) * 1000

    evidence = response["retrieval_results"]
    retrieved_pages = list(
        dict.fromkeys(
            item.get("page_number")
            for item in evidence
            if item.get("page_number") is not None
        )
    )
    relevant_pages = {
        int(qrel["page"])
        for qrel in query["qrels"]
        if qrel.get("page") is not None and qrel.get("grade", 0) > 0
    }
    first_rank = first_relevant_rank(retrieved_pages, relevant_pages, 10)
    coverage_at_k = (
        len(relevant_pages.intersection(retrieved_pages[:top_k]))
        / len(relevant_pages)
        if relevant_pages
        else 0.0
    )
    combined_evidence = "\n".join(
        str(item.get("text") or "") for item in evidence
    )
    gold_answer = str(query.get("gold_answer") or "")
    evidence_spans = [str(value) for value in query.get("evidence_spans") or []]

    citation_pages = {
        int(citation["page_number"])
        for citation in response["citations"]
        if citation.get("page_number") is not None
    }
    cited_page_hits = citation_pages.intersection(relevant_pages)
    answer_text = str(response.get("expanded_answer") or "")

    return {
        "id": query["id"],
        "split": query["split"],
        "task_type": query["task_type"],
        "question": query["question"],
        "gold_answer": gold_answer,
        "gold_pages": sorted(relevant_pages),
        "returned_pages": retrieved_pages,
        "returned_chunks": [
            {
                "id": item.get("id"),
                "location": item.get("location"),
                "page": item.get("page_number"),
                "score": item.get("score"),
            }
            for item in evidence
        ],
        "first_relevant_rank": first_rank,
        "hit_at_5": any(page in relevant_pages for page in retrieved_pages[:5]),
        "recall_at_k": round(coverage_at_k, 4),
        "mrr_at_10": round(1 / first_rank, 4) if first_rank else 0.0,
        "ndcg_at_10": round(page_ndcg(retrieved_pages, relevant_pages, 10), 4),
        "exact_evidence_present": all(
            normalize_text(span) in normalize_text(combined_evidence)
            for span in evidence_spans
        ),
        "best_span_coverage": round(
            max(
                (
                    coverage(span, combined_evidence)
                    for span in evidence_spans
                ),
                default=0.0,
            ),
            4,
        ),
        "answer_four_gram_coverage": round(
            coverage(gold_answer, answer_text),
            4,
        ),
        "answer_four_gram_precision": round(
            precision(gold_answer, answer_text),
            4,
        ),
        "answer_four_gram_f1": round(
            (
                2
                * coverage(gold_answer, answer_text)
                * precision(gold_answer, answer_text)
                / (
                    coverage(gold_answer, answer_text)
                    + precision(gold_answer, answer_text)
                )
                if coverage(gold_answer, answer_text)
                + precision(gold_answer, answer_text)
                > 0
                else 0.0
            ),
            4,
        ),
        "gold_answer_exact_match": (
            normalize_text(gold_answer) in normalize_text(answer_text)
        ),
        "citation_page_precision": round(
            len(cited_page_hits) / len(citation_pages)
            if citation_pages
            else 0.0,
            4,
        ),
        "citation_page_recall": round(
            len(cited_page_hits) / len(relevant_pages)
            if relevant_pages
            else 0.0,
            4,
        ),
        "citation_validity": not response["citation_info"]["invalid_ids"],
        "generated_by": response["generated_by"],
        "model": response.get("model"),
        "query_method": response["query_plan"]["method"],
        "planned_queries": response["query_plan"]["queries"],
        "latency_ms": round(latency_ms, 2),
        "context_chars": response["context_info"]["total_chars"],
        "warning": response.get("warning", ""),
        "rag_generated_answer": answer_text,
        "rag_full_response": response["answer"],
        "answer_preview": answer_text[:800],
    }


def mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    by_split: dict[str, list[dict[str, Any]]] = {}
    by_task: dict[str, list[dict[str, Any]]] = {}
    for result in results:
        by_split.setdefault(result["split"], []).append(result)
        by_task.setdefault(result["task_type"], []).append(result)

    def metrics(group: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "query_count": len(group),
            "hit_at_5": round(mean([float(item["hit_at_5"]) for item in group]), 4),
            "recall_at_k": round(mean([item["recall_at_k"] for item in group]), 4),
            "mrr_at_10": round(mean([item["mrr_at_10"] for item in group]), 4),
            "ndcg_at_10": round(mean([item["ndcg_at_10"] for item in group]), 4),
            "exact_evidence_rate": round(
                mean([float(item["exact_evidence_present"]) for item in group]),
                4,
            ),
            "span_coverage": round(
                mean([item["best_span_coverage"] for item in group]),
                4,
            ),
            "answer_four_gram_coverage": round(
                mean([item["answer_four_gram_coverage"] for item in group]),
                4,
            ),
            "answer_four_gram_precision": round(
                mean([item["answer_four_gram_precision"] for item in group]),
                4,
            ),
            "answer_four_gram_f1": round(
                mean([item["answer_four_gram_f1"] for item in group]),
                4,
            ),
            "gold_answer_exact_match": round(
                mean([float(item["gold_answer_exact_match"]) for item in group]),
                4,
            ),
            "citation_page_precision": round(
                mean([item["citation_page_precision"] for item in group]),
                4,
            ),
            "citation_page_recall": round(
                mean([item["citation_page_recall"] for item in group]),
                4,
            ),
            "citation_validity": round(
                mean([float(item["citation_validity"]) for item in group]),
                4,
            ),
            "latency_ms_avg": round(mean([item["latency_ms"] for item in group]), 2),
        }

    return {
        "overall": metrics(results),
        "by_split": {
            key: metrics(value) for key, value in sorted(by_split.items())
        },
        "by_task_type": {
            key: metrics(value) for key, value in sorted(by_task.items())
        },
        "query_methods": dict(
            sorted(Counter(item["query_method"] for item in results).items())
        ),
        "generation_modes": dict(
            sorted(Counter(item["generated_by"] for item in results).items())
        ),
    }


def git_commit() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def write_report(
    path: Path,
    *,
    dataset_name: str,
    variant: str,
    embedding_backend: str,
    summary: dict[str, Any],
    parse_warnings: list[str],
) -> None:
    overall = summary["overall"]
    lines = [
        f"# RAG Smoke Report: {dataset_name}",
        "",
        f"- Variant: `{variant}`",
        f"- Embedding backend request: `{embedding_backend}`",
        f"- Query count: {overall['query_count']}",
        f"- Hit@5: {overall['hit_at_5']:.2%}",
        f"- Recall@K: {overall['recall_at_k']:.2%}",
        f"- MRR@10: {overall['mrr_at_10']:.2%}",
        f"- nDCG@10: {overall['ndcg_at_10']:.2%}",
        f"- Citation page precision: {overall['citation_page_precision']:.2%}",
        f"- Citation page recall: {overall['citation_page_recall']:.2%}",
        f"- Average latency: {overall['latency_ms_avg']:.2f} ms",
        "",
        "## Split Results",
        "",
        "| Split | Queries | Hit@5 | Recall@K | MRR@10 | nDCG@10 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for split, values in summary["by_split"].items():
        lines.append(
            f"| {split} | {values['query_count']} | "
            f"{values['hit_at_5']:.2%} | {values['recall_at_k']:.2%} | "
            f"{values['mrr_at_10']:.2%} | {values['ndcg_at_10']:.2%} |"
        )
    lines.extend(["", "## Parse Warnings", ""])
    if parse_warnings:
        lines.extend(f"- {warning}" for warning in parse_warnings)
    else:
        lines.append("- None")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="运行 RAG 检索冒烟评测")
    parser.add_argument(
        "--dataset",
        type=Path,
        default=ROOT / "evaluation" / "datasets" / "business_smoke_v1",
    )
    parser.add_argument(
        "--variant",
        choices=["original", "current"],
        default="current",
    )
    parser.add_argument(
        "--embedding-backend",
        choices=["configured", "hash"],
        default="configured",
    )
    parser.add_argument("--top-k", type=int, default=8)
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="仅运行前 N 道题；0 表示全部。",
    )
    parser.add_argument(
        "--workspace-id",
        default="",
        help="从该工作区读取加密的 LLM/Embedding 配置；不传则仅使用环境配置。",
    )
    parser.add_argument(
        "--output-root",
        type=Path,
        default=ROOT / "evaluation" / "results",
    )
    args = parser.parse_args()

    dataset_dir = args.dataset.resolve()
    manifest = load_json(dataset_dir / "dataset.json")
    documents = load_jsonl(dataset_dir / str(manifest["corpus_manifest"]))
    queries = load_jsonl(dataset_dir / str(manifest["queries"]))
    if args.limit > 0:
        queries = queries[: args.limit]

    settings = DEFAULT_SETTINGS
    if args.workspace_id:
        database = Database(settings.db_path)
        settings = effective_settings(
            database,
            settings,
            args.workspace_id,
        )
    if args.embedding_backend == "hash":
        settings = replace(settings, embedding_backend="hash")
    if args.variant == "original":
        settings = replace(
            settings,
            query_rewrite_enabled=False,
            query_expansion_count=0,
            query_prf_enabled=False,
            query_coverage_fusion_enabled=False,
            retrieval_rerank_backend="none",
        )
    if not args.workspace_id:
        settings = replace(settings, llm_api_key="", llm_model="")

    started = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    output_dir = (
        args.output_root
        / f"{started}_{manifest['name']}_{args.variant}_{args.embedding_backend}"
    )
    output_dir.mkdir(parents=True, exist_ok=False)

    chunk_started = time.perf_counter()
    chunks, warnings = build_chunks(
        dataset_dir=dataset_dir,
        manifest=manifest,
        documents=documents,
        settings=settings,
    )
    chunk_seconds = time.perf_counter() - chunk_started

    results = [
        evaluate_query(
            query=query,
            chunks=chunks,
            settings=settings,
            top_k=args.top_k,
        )
        for query in queries
    ]
    summary = summarize(results)

    run_config = {
        "dataset": manifest["name"],
        "dataset_dir": str(dataset_dir),
        "commit": git_commit(),
        "variant": args.variant,
        "requested_embedding_backend": args.embedding_backend,
        "effective_embedding_backend": (
            chunks[0]["embedding_source"] if chunks else "none"
        ),
        "top_k": args.top_k,
        "chunk_count": len(chunks),
        "chunk_seconds": round(chunk_seconds, 3),
        "document_count": len(documents),
        "query_count": len(queries),
        "query_rewrite_enabled": settings.query_rewrite_enabled,
        "query_prf_enabled": settings.query_prf_enabled,
        "query_coverage_fusion_enabled": settings.query_coverage_fusion_enabled,
        "reranker": settings.retrieval_rerank_backend,
        "llm_configured": bool(
            settings.llm_api_key
            and settings.llm_model
            and settings.llm_base_url
        ),
        "llm_model": settings.llm_model or None,
        "workspace_id": args.workspace_id or None,
    }
    (output_dir / "config.json").write_text(
        json.dumps(run_config, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (output_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (output_dir / "per_query.jsonl").write_text(
        "\n".join(
            json.dumps(result, ensure_ascii=False, separators=(",", ":"))
            for result in results
        )
        + "\n",
        encoding="utf-8",
    )
    write_report(
        output_dir / "report.md",
        dataset_name=manifest["name"],
        variant=args.variant,
        embedding_backend=args.embedding_backend,
        summary=summary,
        parse_warnings=warnings,
    )

    print(json.dumps(run_config, ensure_ascii=False, indent=2))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"Report: {output_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
