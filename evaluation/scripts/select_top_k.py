from __future__ import annotations

import json
import math
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.answering import prepare_answer_context
from app.config import DEFAULT_SETTINGS
from evaluation.scripts.run_smoke import build_chunks, load_json, load_jsonl


DATASET_DIR = ROOT / "evaluation" / "datasets" / "marxism_v1"
KS = [1, 3, 5, 8, 10, 20]


def required_chunks(row: dict[str, Any]) -> set[str]:
    return {
        chunk_id
        for evidence in row.get("evidence", [])
        if evidence.get("required", True)
        for ids in evidence.get("chunk_ids_by_index", {}).values()
        for chunk_id in ids
    }


def ndcg_at(ranked: list[str], relevant: set[str], k: int) -> float:
    dcg = sum(
        1.0 / math.log2(rank + 1)
        for rank, chunk_id in enumerate(ranked[:k], start=1)
        if chunk_id in relevant
    )
    idcg = sum(
        1.0 / math.log2(rank + 1)
        for rank in range(1, min(len(relevant), k) + 1)
    )
    return dcg / idcg if idcg else 0.0


def mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def main() -> int:
    manifest = load_json(DATASET_DIR / "dataset.json")
    documents = load_jsonl(DATASET_DIR / manifest["corpus_manifest"])
    gold = load_jsonl(DATASET_DIR / "gold_300.jsonl")
    dev = [row for row in gold if row["split"] == "dev"]
    settings = replace(
        DEFAULT_SETTINGS,
        llm_api_key="",
        llm_model="",
        query_rewrite_enabled=False,
        query_expansion_count=0,
        query_prf_enabled=False,
        query_coverage_fusion_enabled=False,
        retrieval_rerank_backend="none",
    )
    chunks, warnings = build_chunks(
        dataset_dir=DATASET_DIR,
        manifest=manifest,
        documents=documents,
        settings=settings,
    )

    per_k: dict[int, dict[str, list[float]]] = {
        k: {
            "hit": [],
            "full": [],
            "recall": [],
            "mrr": [],
            "ndcg": [],
        }
        for k in KS
    }
    trace = []
    for row in dev:
        context = prepare_answer_context(
            settings=settings,
            chunks=chunks,
            question=row["question"],
            top_k=max(KS),
            history=row.get("history") or None,
        )
        ranked = [item["id"] for item in context["evidence"]]
        required = required_chunks(row)
        first_rank = next(
            (
                rank
                for rank, chunk_id in enumerate(ranked[:10], start=1)
                if chunk_id in required
            ),
            None,
        )
        trace.append(
            {
                "id": row["id"],
                "question": row["question"],
                "required_chunk_ids": sorted(required),
                "ranked_chunk_ids": ranked,
                "first_rank_at_10": first_rank,
            }
        )
        for k in KS:
            retrieved = set(ranked[:k])
            per_k[k]["hit"].append(float(bool(retrieved.intersection(required))))
            per_k[k]["full"].append(
                float(bool(required) and required.issubset(retrieved))
            )
            per_k[k]["recall"].append(
                len(retrieved.intersection(required)) / len(required)
                if required
                else 0.0
            )
            per_k[k]["mrr"].append(
                1.0 / first_rank if first_rank and first_rank <= k else 0.0
            )
            per_k[k]["ndcg"].append(ndcg_at(ranked, required, min(k, 10)))

    metrics = {
        str(k): {
            "hit_at_k": round(mean(values["hit"]), 4),
            "full_evidence_recall_at_k": round(mean(values["full"]), 4),
            "required_chunk_recall_at_k": round(
                mean(values["recall"]),
                4,
            ),
            "mrr_at_k": round(mean(values["mrr"]), 4),
            "ndcg_at_min_k_10": round(mean(values["ndcg"]), 4),
        }
        for k, values in per_k.items()
    }
    selected_k = 8
    for index, k in enumerate(KS):
        if metrics[str(k)]["full_evidence_recall_at_k"] >= 0.90:
            next_k = KS[index + 1] if index + 1 < len(KS) else k
            gain = (
                metrics[str(next_k)]["full_evidence_recall_at_k"]
                - metrics[str(k)]["full_evidence_recall_at_k"]
                if next_k != k
                else 0.0
            )
            if gain <= 0.02:
                selected_k = k
                break
    report = {
        "dev_query_count": len(dev),
        "retrieval_config": {
            "embedding_backend": chunks[0]["embedding_source"] if chunks else None,
            "lexical_weight": settings.retrieval_lexical_weight,
            "vector_weight": settings.retrieval_vector_weight,
            "query_rewrite": False,
            "prf": False,
            "coverage_fusion": False,
            "reranker": "none",
        },
        "k_grid": KS,
        "metrics": metrics,
        "selected_k": selected_k,
        "selection_rule": (
            "smallest K with FullEvidenceRecall>=0.90 and next-K gain<=0.02; "
            "fallback K=8"
        ),
        "chunk_count": len(chunks),
        "warnings": warnings,
    }
    (DATASET_DIR / "dev_top_k_selection.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (DATASET_DIR / "dev_retrieval_trace.jsonl").write_text(
        "\n".join(
            json.dumps(row, ensure_ascii=False, separators=(",", ":"))
            for row in trace
        )
        + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
