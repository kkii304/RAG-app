from __future__ import annotations

import argparse
import gc
import json
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.chunking import ChunkConfig, chunk_units
from app.embeddings import local_embedding
from app.parsing import parse_file
from app.retrieval import hybrid_search
from app.text import tokenize


DEFAULT_MODELS = [
    "hash",
    "BAAI/bge-small-zh-v1.5",
    "BAAI/bge-base-zh-v1.5",
    "intfloat/multilingual-e5-small",
    "intfloat/multilingual-e5-base",
]
BGE_ZH_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："
RRF_K_VALUES = [20, 60]
VECTOR_WEIGHTS = [1.0, 1.50, 2.0, 2.50]


def load_queries(paths: list[Path]) -> list[dict[str, Any]]:
    queries: list[dict[str, Any]] = []
    for path in paths:
        queries.extend(
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    return queries


def load_chunks(document_dir: Path) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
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
            text = unit.embedding_text or unit.text
            chunks.append(
                {
                    "id": f"{path.name}:{index}",
                    "document_id": path.name,
                    "document_name": path.name,
                    "text": unit.text,
                    "location": unit.location,
                    "embedding_text": text,
                    "search_tokens": json.dumps(
                        tokenize(text),
                        ensure_ascii=False,
                    ),
                }
            )
    return chunks


def score_metrics(
    queries: list[dict[str, Any]],
    ranked_chunks: list[list[dict[str, Any]]],
    *,
    k: int,
) -> dict[str, float]:
    recalls: list[float] = []
    reciprocal_ranks: list[float] = []
    keyword_hits: list[float] = []
    first_ranks: list[int | None] = []
    for query, results in zip(queries, ranked_chunks):
        expected_docs = set(query["expected_docs"])
        returned_docs = [
            item["document_name"]
            for item in results[:k]
        ]
        recalls.append(float(bool(expected_docs.intersection(returned_docs))))
        first_rank = next(
            (
                rank
                for rank, item in enumerate(results, start=1)
                if item["document_name"] in expected_docs
            ),
            None,
        )
        first_ranks.append(first_rank)
        reciprocal_ranks.append(1 / first_rank if first_rank else 0.0)
        combined = "\n".join(item["text"] for item in results[:k]).lower()
        keyword_hits.append(
            float(
                all(
                    keyword.lower() in combined
                    for keyword in query.get("expected_keywords", [])
                )
            )
        )
    return {
        f"doc_recall_at_{k}": round(float(np.mean(recalls)), 4),
        "mrr": round(float(np.mean(reciprocal_ranks)), 4),
        f"keyword_hit_at_{k}": round(float(np.mean(keyword_hits)), 4),
        "first_ranks": first_ranks,
    }


def model_prefixes(model_name: str) -> tuple[str, str]:
    lowered = model_name.lower()
    if "multilingual-e5" in lowered:
        return "query: ", "passage: "
    if "bge-" in lowered and "zh" in lowered and "m3" not in lowered:
        return BGE_ZH_INSTRUCTION, ""
    return "", ""


def encode_hash(texts: list[str], *, query: bool) -> np.ndarray:
    del query
    return np.asarray([local_embedding(text) for text in texts], dtype=np.float32)


def evaluate_model(
    model_name: str,
    *,
    chunks: list[dict[str, Any]],
    queries: list[dict[str, Any]],
    top_k: int,
) -> dict[str, Any]:
    query_texts = [query["question"] for query in queries]
    document_texts = [chunk["embedding_text"] for chunk in chunks]
    query_prefix, passage_prefix = model_prefixes(model_name)
    load_seconds = 0.0
    if model_name == "hash":
        started = time.perf_counter()
        document_vectors = encode_hash(document_texts, query=False)
        encode_seconds = time.perf_counter() - started
        started = time.perf_counter()
        query_vectors = encode_hash(
            [query_prefix + text for text in query_texts],
            query=True,
        )
        query_encode_seconds = time.perf_counter() - started
    else:
        from sentence_transformers import SentenceTransformer

        started = time.perf_counter()
        model = SentenceTransformer(model_name, device="cpu")
        load_seconds = time.perf_counter() - started
        started = time.perf_counter()
        document_vectors = model.encode(
            [passage_prefix + text for text in document_texts],
            batch_size=32,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        encode_seconds = time.perf_counter() - started
        started = time.perf_counter()
        query_vectors = model.encode(
            [query_prefix + text for text in query_texts],
            batch_size=32,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        query_encode_seconds = time.perf_counter() - started
        del model
        gc.collect()

    started = time.perf_counter()
    dense_ranked: list[list[dict[str, Any]]] = []
    for vector in query_vectors:
        scores = document_vectors @ vector
        order = np.argsort(-scores)[:top_k]
        dense_ranked.append([chunks[int(index)] for index in order])
    dense_seconds = time.perf_counter() - started

    hybrid_sweep: dict[str, Any] = {}
    source = "local_hash_v1" if model_name == "hash" else f"local:{model_name}"
    model_chunks = [
        {
            **chunk,
            "embedding": json.dumps(
                document_vectors[index].tolist(),
                separators=(",", ":"),
            ),
            "embedding_source": source,
        }
        for index, chunk in enumerate(chunks)
    ]
    hybrid_seconds = 0.0
    for rrf_k in RRF_K_VALUES:
        for vector_weight in VECTOR_WEIGHTS:
            started = time.perf_counter()
            hybrid_ranked: list[list[dict[str, Any]]] = []
            for query, vector in zip(queries, query_vectors):
                hybrid_ranked.append(
                    hybrid_search(
                        model_chunks,
                        query["question"],
                        query_embedding=vector.tolist(),
                        query_source=source,
                        top_k=top_k,
                        rrf_k=rrf_k,
                        vector_weight=vector_weight,
                    )
                )
            elapsed = time.perf_counter() - started
            hybrid_seconds += elapsed
            hybrid_sweep[f"rrf_{rrf_k}_vector_{vector_weight:.2f}"] = {
                "seconds": round(elapsed, 3),
                **score_metrics(queries, hybrid_ranked, k=top_k),
            }

    mmr_sweep: dict[str, Any] = {}
    for mmr_lambda in [None, 0.9, 0.8, 0.7]:
        started = time.perf_counter()
        mmr_ranked: list[list[dict[str, Any]]] = []
        for query, vector in zip(queries, query_vectors):
            mmr_ranked.append(
                hybrid_search(
                    model_chunks,
                    query["question"],
                    query_embedding=vector.tolist(),
                    query_source=source,
                    top_k=top_k,
                    rrf_k=60,
                    vector_weight=1.5,
                    mmr_lambda=mmr_lambda,
                )
            )
        label = "off" if mmr_lambda is None else f"{mmr_lambda:.1f}"
        mmr_sweep[f"mmr_{label}"] = {
            "seconds": round(time.perf_counter() - started, 3),
            **score_metrics(queries, mmr_ranked, k=top_k),
        }

    return {
        "model": model_name,
        "dimension": int(document_vectors.shape[1]),
        "query_prefix": query_prefix,
        "passage_prefix": passage_prefix,
        "load_seconds": round(load_seconds, 3),
        "document_encode_seconds": round(encode_seconds, 3),
        "query_encode_seconds": round(query_encode_seconds, 3),
        "dense_retrieval_seconds": round(dense_seconds, 3),
        "hybrid_retrieval_seconds": round(hybrid_seconds, 3),
        "dense": score_metrics(queries, dense_ranked, k=top_k),
        "hybrid_vector_weight_sweep": hybrid_sweep,
        "mmr_sweep": mmr_sweep,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--models",
        default=",".join(DEFAULT_MODELS),
        help="Comma-separated model names; hash measures the current fallback.",
    )
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument(
        "--document-dir",
        type=Path,
        default=ROOT / "evals" / "datasets" / "seed_v1",
    )
    parser.add_argument(
        "--queries",
        nargs="+",
        type=Path,
        default=[
            ROOT / "evals" / "datasets" / "seed_v1" / "queries.jsonl",
            ROOT / "evals" / "datasets" / "semantic_v1" / "queries.jsonl",
        ],
    )
    args = parser.parse_args()
    queries = load_queries(args.queries)
    chunks = load_chunks(args.document_dir)
    results = []
    for model_name in (value.strip() for value in args.models.split(",")):
        if not model_name:
            continue
        print(f"Evaluating {model_name}...", flush=True)
        result = evaluate_model(
            model_name,
            chunks=chunks,
            queries=queries,
            top_k=args.top_k,
        )
        results.append(result)
        print(json.dumps(result, ensure_ascii=False), flush=True)

    payload = {
        "document_count": len(
            [
                path
                for path in args.document_dir.iterdir()
                if path.is_file() and not path.name.startswith("queries")
            ]
        ),
        "chunk_count": len(chunks),
        "query_count": len(queries),
        "top_k": args.top_k,
        "results": results,
    }
    report_path = ROOT / "evals" / "reports" / "embedding_models.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Report: {report_path}")


if __name__ == "__main__":
    main()
