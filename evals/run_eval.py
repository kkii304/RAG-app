from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.answering import answer_question
from app.config import DEFAULT_SETTINGS
from app.db import Database
from app.ingestion import ingest_path


DATASET = ROOT / "evals" / "datasets" / "seed_v1"
REPORT_DIR = ROOT / "evals" / "reports"


def run(dataset: Path = DATASET, top_k: int = 8) -> dict:
    queries = [
        json.loads(line)
        for line in (dataset / "queries.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    with tempfile.TemporaryDirectory(prefix="zhihui-eval-") as temporary:
        data_dir = Path(temporary)
        settings = replace(
            DEFAULT_SETTINGS,
            app_env="eval",
            data_dir=data_dir,
            db_path=data_dir / "eval.db",
            upload_dir=data_dir / "uploads",
            llm_api_key="",
            llm_model="",
            embedding_api_key="",
            embedding_model="",
            embedding_backend="hash",
        )
        settings.ensure_directories()
        database = Database(settings.db_path)
        database.initialize()
        user = database.create_user_with_defaults(
            email="eval@example.com",
            password_hash="unused",
        )
        for document_path in sorted(dataset.glob("*")):
            if document_path.name == "queries.jsonl" or not document_path.is_file():
                continue
            ingest_path(
                database=database,
                settings=settings,
                kb_id=user["kb_id"],
                user_id=user["id"],
                source_path=document_path,
                display_name=document_path.name,
                ext=document_path.suffix.lower(),
                keep_source=True,
            )

        chunks = database.list_chunks_for_kb(user["kb_id"])
        results = []
        category_stats: dict[str, list[float]] = defaultdict(list)
        for query in queries:
            response = answer_question(
                settings=settings,
                chunks=chunks,
                question=query["question"],
                top_k=top_k,
            )
            returned_docs = [citation["document_name"] for citation in response["citations"]]
            expected = set(query["expected_docs"])
            first_rank = next(
                (
                    rank
                    for rank, document_name in enumerate(returned_docs, start=1)
                    if document_name in expected
                ),
                None,
            )
            recall = bool(expected.intersection(returned_docs[:5]))
            reciprocal_rank = 1 / first_rank if first_rank else 0.0
            combined_text = response["answer"] + "\n" + "\n".join(
                citation["text"] for citation in response["citations"]
            )
            keyword_hit = all(
                keyword.lower() in combined_text.lower()
                for keyword in query.get("expected_keywords", [])
            )
            category_stats[query["category"]].append(float(recall))
            results.append(
                {
                    **query,
                    "returned_docs": returned_docs,
                    "recall_at_5": recall,
                    "reciprocal_rank": round(reciprocal_rank, 4),
                    "keyword_hit": keyword_hit,
                    "generated_by": response["generated_by"],
                }
            )

    summary = {
        "dataset": dataset.name,
        "document_count": len(list(dataset.glob("*"))) - 1,
        "query_count": len(results),
        "recall_at_5": round(sum(item["recall_at_5"] for item in results) / len(results), 4),
        "mrr": round(sum(item["reciprocal_rank"] for item in results) / len(results), 4),
        "keyword_hit_rate": round(
            sum(item["keyword_hit"] for item in results) / len(results),
            4,
        ),
        "by_category": {
            category: round(sum(values) / len(values), 4)
            for category, values in sorted(category_stats.items())
        },
    }
    return {"summary": summary, "results": results}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--top-k", type=int, default=8)
    args = parser.parse_args()
    report = run(top_k=args.top_k)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    report_path = REPORT_DIR / "seed_v1.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    print(f"Report: {report_path}")


if __name__ == "__main__":
    main()
