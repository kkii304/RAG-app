from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DATASET_DIR = ROOT / "evaluation" / "datasets" / "marxism_v1"
RUN_DIR = ROOT / "evaluation" / "results" / "gold_v1_b"


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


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


def metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    values: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        for k in (5, 10, 20):
            ranked = row["ranked_chunk_ids"]
            relevant = row["required_chunk_ids"]
            retrieved = set(ranked[:k])
            values[f"hit_at_{k}"].append(
                float(bool(retrieved.intersection(relevant)))
            )
            values[f"full_evidence_recall_at_{k}"].append(
                float(bool(relevant) and relevant.issubset(retrieved))
            )
            values[f"required_chunk_recall_at_{k}"].append(
                len(retrieved.intersection(relevant)) / len(relevant)
                if relevant
                else 0.0
            )
            first_rank = next(
                (
                    rank
                    for rank, chunk_id in enumerate(ranked[:10], start=1)
                    if chunk_id in relevant
                ),
                None,
            )
            values[f"mrr_at_{k}"].append(
                1 / first_rank if first_rank and first_rank <= k else 0.0
            )
            values[f"ndcg_at_{k}"].append(ndcg_at(ranked, relevant, k))
    result = {key: round(mean(items), 4) for key, items in sorted(values.items())}
    result["query_count"] = len(rows)
    return result


def main() -> None:
    gold = {
        row["id"]: row for row in load_jsonl(DATASET_DIR / "gold_300.jsonl")
    }
    outputs = {
        row["id"]: row
        for row in load_jsonl(RUN_DIR / "rag_outputs.jsonl")
    }
    joined = []
    missing_answerable = []
    for question_id, row in gold.items():
        if row["task_type"] == "no_answer":
            continue
        output = outputs.get(question_id)
        if output is None:
            missing_answerable.append(question_id)
            continue
        required = required_chunks(row)
        joined.append(
            {
                **row,
                "required_chunk_ids": required,
                "ranked_chunk_ids": [
                    item["id"] for item in output["retrieved"]
                ],
            }
        )
    by_split = {
        split: [row for row in joined if row["split"] == split]
        for split in ("dev", "test")
    }
    by_task = {
        task: [row for row in joined if row["task_type"] == task]
        for task in ("single_doc_fact", "multihop")
    }
    report = {
        "answerable_expected": 240,
        "answerable_evaluated": len(joined),
        "missing_answerable_ids": missing_answerable,
        "overall": metrics(joined),
        "by_split": {
            split: metrics(rows) for split, rows in by_split.items()
        },
        "by_task_type": {
            task: metrics(rows) for task, rows in by_task.items()
        },
        "outputs_completed": len(outputs),
        "gold_count": len(gold),
    }
    (RUN_DIR / "retrieval_metrics.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
