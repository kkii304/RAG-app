from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.answering import prepare_answer_context, select_used_citations
from app.config import DEFAULT_SETTINGS
from app.db import Database
from app.llm import SYSTEM_PROMPT as PROD_SYSTEM_PROMPT, generate_chat
from app.model_config import effective_settings
from evaluation.scripts.run_smoke import build_chunks, load_json, load_jsonl


DATASET_DIR = ROOT / "evaluation" / "datasets" / "marxism_v1"
RESULT_ROOT = ROOT / "evaluation" / "results"
PROMPT = """你是 RAG 评测中的答案生成器。只能依据 <evidence> 中提供的事实回答。

规则：
1. 不得使用模型固有知识补充教材事实。
2. 每个关键事实后标注对应引用，如 [S1]。
3. 证据不足时，明确回答“知识源无法回答”，并说明缺少什么信息。
4. 不得猜测年份、数量、人物、比例或结论。
5. 回答直接、简洁、完整，不输出推理过程。
6. 使用与问题相同的语言。
"""


def prompt_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write_json(path: Path, value: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="运行 B 的真实 RAG 评测")
    parser.add_argument("--workspace-id", required=True)
    parser.add_argument("--run-id", default="gold_v1_b")
    parser.add_argument("--top-k", type=int, default=20)
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=DATASET_DIR,
        help="数据集目录（默认 marxism_v1；第二轮用 marxism_v2）",
    )
    parser.add_argument(
        "--questions",
        type=Path,
        default=None,
        help="盲化问题清单；默认取 dataset-dir/questions_blind_all.jsonl",
    )
    parser.add_argument(
        "--system-prompt",
        choices=("eval", "prod"),
        default="eval",
        help="系统提示词：eval=冻结评测提示词（默认，复现历史输出）；prod=生产 app.llm.SYSTEM_PROMPT",
    )
    args = parser.parse_args()
    system_prompt = PROD_SYSTEM_PROMPT if args.system_prompt == "prod" else PROMPT

    run_dir = RESULT_ROOT / args.run_id
    cache_dir = run_dir / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)

    settings = effective_settings(
        Database(DEFAULT_SETTINGS.db_path),
        DEFAULT_SETTINGS,
        args.workspace_id,
    )
    settings = replace(settings, llm_timeout_seconds=180)
    ds_dir = args.dataset_dir
    questions_path = args.questions or (ds_dir / "questions_blind_all.jsonl")
    manifest = load_json(ds_dir / "dataset.json")
    documents = load_jsonl(ds_dir / manifest["corpus_manifest"])
    questions = load_jsonl(questions_path)
    chunks, warnings = build_chunks(
        dataset_dir=ds_dir,
        manifest=manifest,
        documents=documents,
        settings=settings,
    )
    chunks_by_id = {chunk["id"]: chunk for chunk in chunks}

    config = {
        "run_id": args.run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "workspace_id": args.workspace_id,
        "question_count": len(questions),
        "top_k": args.top_k,
        "strict_grounded": True,
        "generation_prompt_name": args.system_prompt,
        "generation_prompt_sha256": prompt_hash(system_prompt),
        "generation_model": settings.llm_model,
        "generation_temperature": 0.0,
        "embedding_backend": chunks[0]["embedding_source"] if chunks else None,
        "query_rewrite_enabled": settings.query_rewrite_enabled,
        "query_prf_enabled": settings.query_prf_enabled,
        "query_coverage_fusion_enabled": settings.query_coverage_fusion_enabled,
        "reranker": settings.retrieval_rerank_backend,
        "chunk_count": len(chunks),
        "warnings": warnings,
    }
    write_json(run_dir / "config.json", config)

    outputs: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    started_all = time.perf_counter()
    for index, question in enumerate(questions, start=1):
        cache_path = cache_dir / f"{question['id']}.json"
        if cache_path.exists():
            outputs.append(json.loads(cache_path.read_text(encoding="utf-8")))
            continue
        allowed_documents = set(question["allowed_document_ids"])
        allowed_chunks = [
            chunk
            for chunk in chunks
            if chunk["document_id"] in allowed_documents
        ]
        started = time.perf_counter()
        try:
            context = prepare_answer_context(
                settings=settings,
                chunks=allowed_chunks,
                question=question["question"],
                top_k=args.top_k,
                history=question.get("history") or None,
            )
            evidence = context["model_evidence"]
            evidence_text = "\n\n".join(
                (
                    f"[{item['source_id']}] {item['document_name']} · "
                    f"{item['location']}\n{item['text']}"
                )
                for item in evidence
            )
            result = generate_chat(
                settings=settings,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {
                        "role": "user",
                        "content": (
                            f"问题：{context['query_plan'].standalone_query}\n\n"
                            f"<evidence>\n{evidence_text}\n</evidence>"
                        ),
                    },
                ],
                temperature=0.0,
                max_tokens=900,
            )
            answer, citations, citation_info = select_used_citations(
                result.answer,
                context["citations"],
                context["evidence"],
            )
            output = {
                "id": question["id"],
                "question": question["question"],
                "answer": answer,
                "model": result.model,
                "strict_grounded": True,
                "query_plan": context["query_plan"].to_dict(),
                "retrieved": [
                    {
                        "id": item["id"],
                        "document_id": item["document_id"],
                        "document_name": item["document_name"],
                        "page": item.get("page_number"),
                        "location": item["location"],
                        "score": item.get("score"),
                        "text": item["text"],
                    }
                    for item in context["evidence"]
                ],
                "citations": citations,
                "citation_info": citation_info,
                "context_info": context["context_info"],
                "warning": context.get("warning", ""),
                "latency_ms": round((time.perf_counter() - started) * 1000, 2),
            }
            cache_path.write_text(
                json.dumps(output, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            outputs.append(output)
        except Exception as exc:
            failures.append({"id": question["id"], "error": str(exc)})
        if index % 10 == 0 or index == len(questions):
            print(
                json.dumps(
                    {
                        "processed": index,
                        "total": len(questions),
                        "completed": len(outputs),
                        "failures": len(failures),
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )

    outputs.sort(key=lambda item: item["id"])
    (run_dir / "rag_outputs.jsonl").write_text(
        "\n".join(
            json.dumps(row, ensure_ascii=False, separators=(",", ":"))
            for row in outputs
        )
        + "\n",
        encoding="utf-8",
    )
    summary = {
        "run_id": args.run_id,
        "question_count": len(questions),
        "completed_count": len(outputs),
        "failure_count": len(failures),
        "failures": failures,
        "elapsed_seconds": round(time.perf_counter() - started_all, 2),
        "avg_latency_ms": round(
            sum(item["latency_ms"] for item in outputs) / len(outputs),
            2,
        )
        if outputs
        else None,
    }
    write_json(run_dir / "run_summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
