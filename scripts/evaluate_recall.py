from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.answering import prepare_answer_context
from app.chunking import ChunkConfig, chunk_units
from app.config import DEFAULT_SETTINGS
from app.embeddings import embed_texts
from app.parsing import parse_file
from app.text import tokenize


def load_chunks(document_dir: Path) -> list[dict[str, object]]:
    chunks = []
    config = ChunkConfig()
    for path in sorted(document_dir.iterdir()):
        if not path.is_file() or path.name.startswith("queries"):
            continue
        parsed = parse_file(path, path.suffix.lower())
        for index, unit in enumerate(
            chunk_units(
                parsed,
                document_name=path.name,
                ext=path.suffix.lower(),
                config=config,
            )
        ):
            embedding_text = unit.embedding_text or (
                f"{path.name}\n{unit.location}\n{unit.text}"
            )
            chunks.append(
                {
                    "id": f"{path.name}:{index}",
                    "document_id": path.name,
                    "document_name": path.name,
                    "text": unit.text,
                    "location": unit.location,
                    "parent_text": unit.parent_text or "",
                    "embedding_text": embedding_text,
                    "search_tokens": json.dumps(
                        tokenize(embedding_text),
                        ensure_ascii=False,
                    ),
                    "embedding": json.dumps([]),
                    "embedding_source": "local_hash_v1",
                }
            )
    embeddings = embed_texts(
        [str(chunk["embedding_text"]) for chunk in chunks],
        DEFAULT_SETTINGS,
        purpose="document",
    )
    for chunk, vector in zip(chunks, embeddings.vectors):
        chunk["embedding"] = json.dumps(vector, separators=(",", ":"))
        chunk["embedding_source"] = embeddings.source
    return chunks


def evaluate(
    *,
    chunks: list[dict[str, object]],
    queries: list[dict[str, object]],
    top_k: int,
) -> dict[str, object]:
    results = {}
    for name, rewrite_enabled, original_weight, rewrite_weight, expansion_weight in [
        ("original_only", False, 2.0, 1.5, 1.0),
        ("local_balanced", True, 2.0, 1.5, 1.0),
        ("local_low_expansion", True, 2.0, 1.5, 0.5),
        ("local_original_focus", True, 3.0, 2.0, 0.5),
    ]:
        settings = replace(
            DEFAULT_SETTINGS,
            query_rewrite_enabled=rewrite_enabled,
            query_original_weight=original_weight,
            query_rewrite_weight=rewrite_weight,
            query_expansion_weight=expansion_weight,
            retrieval_rerank_backend="none",
        )
        recalls = []
        reciprocal_ranks = []
        keyword_hits = []
        methods = {}
        details = []
        for query in queries:
            context = prepare_answer_context(
                settings=settings,
                chunks=chunks,
                question=str(query["question"]),
                top_k=top_k,
                history=query.get("history"),
            )
            evidence = context["evidence"]
            expected_docs = set(query["expected_docs"])
            returned_docs = [item["document_name"] for item in evidence]
            recalls.append(float(bool(expected_docs.intersection(returned_docs))))
            first_rank = next(
                (
                    rank
                    for rank, name_value in enumerate(returned_docs, start=1)
                    if name_value in expected_docs
                ),
                None,
            )
            reciprocal_ranks.append(1 / first_rank if first_rank else 0.0)
            combined = "\n".join(item["text"] for item in evidence).lower()
            keyword_hits.append(
                float(
                    all(
                        keyword.lower() in combined
                        for keyword in query.get("expected_keywords", [])
                    )
                )
            )
            method = context["query_plan"].method
            methods[method] = methods.get(method, 0) + 1
            details.append(
                {
                    "id": query["id"],
                    "method": method,
                    "returned_docs": returned_docs,
                    "first_rank": first_rank,
                    "keyword_hit": bool(keyword_hits[-1]),
                    "queries": context["query_plan"].queries,
                }
            )
        count = max(len(queries), 1)
        results[name] = {
            f"recall_at_{top_k}": round(sum(recalls) / count, 4),
            "mrr": round(sum(reciprocal_ranks) / count, 4),
            f"keyword_hit_at_{top_k}": round(sum(keyword_hits) / count, 4),
            "methods": methods,
            "details": details,
        }
    return results


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument(
        "--document-dir",
        type=Path,
        default=ROOT / "evals" / "datasets" / "seed_v1",
    )
    parser.add_argument(
        "--queries",
        type=Path,
        default=ROOT / "evals" / "datasets" / "recall_v1" / "queries.jsonl",
    )
    args = parser.parse_args()
    chunks = load_chunks(args.document_dir)
    queries = [
        json.loads(line)
        for line in args.queries.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    report = {
        "query_count": len(queries),
        "chunk_count": len(chunks),
        "top_k": args.top_k,
        "results": evaluate(chunks=chunks, queries=queries, top_k=args.top_k),
    }
    report_path = ROOT / "evals" / "reports" / "recall_v1.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
