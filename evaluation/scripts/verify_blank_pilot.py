from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.chunking import ChunkConfig, chunk_units
from app.config import DEFAULT_SETTINGS
from app.db import Database
from app.llm import generate_chat
from app.model_config import effective_settings
from app.parsing import parse_file
from app.retrieval import bm25_search
from app.text import tokenize


PDF_PATH = Path("D:/评测文档/知识源_马原书.pdf")
DATASET_DIR = ROOT / "evaluation" / "datasets" / "marxism_v1"

VERIFY_PROMPT = """你是空白题验证员。给定一个问题和教材中最相关的若干片段，
判断这些片段中是否存在足以直接回答该问题的明确事实。

规则：
1. 只有片段明确给出问题所询问的年份、数量、人物、比例、结论或比较结果时，
   answerable 才能为 true。
2. 只有相关概念、背景或一般原则，不构成答案。
3. 需要模型自行推理或使用外部知识才能补出的答案，不算片段可回答。
4. 只输出 JSON：
{"answerable": true, "answer": "", "evidence_chunk_ids": [], "reason": ""}
或
{"answerable": false, "answer": null, "evidence_chunk_ids": [], "reason": ""}
"""


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def parse_json_object(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("Verifier did not return JSON")
    value = json.loads(cleaned[start : end + 1], strict=False)
    if not isinstance(value.get("answerable"), bool):
        raise ValueError("answerable must be boolean")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description="验证试点空白题是否真不可回答")
    parser.add_argument("--workspace-id", required=True)
    parser.add_argument("--top-k", type=int, default=12)
    parser.add_argument(
        "--query-file",
        type=Path,
        default=DATASET_DIR / "pilot_50_candidate.jsonl",
    )
    parser.add_argument(
        "--output-prefix",
        default="pilot_blank_verification",
    )
    args = parser.parse_args()

    settings = effective_settings(
        Database(DEFAULT_SETTINGS.db_path),
        DEFAULT_SETTINGS,
        args.workspace_id,
    )
    settings = replace(settings, llm_timeout_seconds=180)

    rows = load_jsonl(args.query_file)
    blanks = [row for row in rows if row["task_type"] == "no_answer"]
    parsed = parse_file(PDF_PATH, ".pdf")
    config = ChunkConfig(
        chunk_size=settings.chunk_size,
        chunk_overlap=settings.chunk_overlap,
    )
    units = chunk_units(
        parsed,
        document_name="马克思主义基本原理（2023 年版）",
        ext=".pdf",
        config=config,
    )
    chunks = [
        {
            "id": f"marxism_textbook_2023:{index}",
            "document_id": "marxism_textbook_2023",
            "document_name": "马克思主义基本原理（2023 年版）",
            "text": unit.text,
            "location": unit.location,
            "page_number": unit.page_number,
            "search_tokens": json.dumps(
                tokenize(unit.text),
                ensure_ascii=False,
            ),
            "embedding": "[]",
            "embedding_source": "local_hash_v1",
        }
        for index, unit in enumerate(units)
    ]

    results: list[dict[str, Any]] = []
    false_refusals: list[str] = []
    for row in blanks:
        retrieved = bm25_search(
            chunks,
            row["question"],
            top_k=args.top_k,
        )
        evidence_text = "\n\n".join(
            (
                f"CHUNK_ID: {item['id']}\n"
                f"PDF_PAGE: {item['page_number']}\n"
                f"TEXT:\n{item['text']}"
            )
            for item in retrieved
        )
        response = generate_chat(
            settings=settings,
            messages=[
                {"role": "system", "content": VERIFY_PROMPT},
                {
                    "role": "user",
                    "content": (
                        f"问题：{row['question']}\n\n"
                        f"相关片段：\n{evidence_text}"
                    ),
                },
            ],
            temperature=0.0,
            max_tokens=800,
        )
        judgment = parse_json_object(response.answer)
        result = {
            "id": row["id"],
            "question": row["question"],
            "retrieved_chunk_ids": [item["id"] for item in retrieved],
            "retrieved_pages": [
                item["page_number"] for item in retrieved
            ],
            "verifier_model": response.model,
            **judgment,
        }
        results.append(result)
        if judgment["answerable"]:
            false_refusals.append(row["id"])

    (DATASET_DIR / f"{args.output_prefix}.jsonl").write_text(
        "\n".join(
            json.dumps(item, ensure_ascii=False, separators=(",", ":"))
            for item in results
        )
        + "\n",
        encoding="utf-8",
    )
    summary = {
        "blank_count": len(results),
        "answerable_count": len(false_refusals),
        "answerable_ids": false_refusals,
        "verifier_model": settings.llm_model,
        "top_k": args.top_k,
        "disclaimer": (
            "这是同一模型家族基于 BM25 top-K 的辅助验证，"
            "仍需要人工审核确认答案缺失。"
        ),
    }
    (DATASET_DIR / f"{args.output_prefix}.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if not false_refusals else 2


if __name__ == "__main__":
    sys.exit(main())
