from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from collections import defaultdict
from dataclasses import replace
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import numpy as np


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.chunking import ChunkConfig, chunk_units
from app.config import DEFAULT_SETTINGS
from app.db import Database
from app.embeddings import embed_texts
from app.llm import generate_chat
from app.model_config import effective_settings
from app.parsing import parse_file


PDF_PATH = Path("D:/评测文档/知识源_马原书.pdf")
DATASET_DIR = ROOT / "evaluation" / "datasets" / "marxism_v1"
DOCUMENT_ID = "marxism_textbook_2023"

CHAPTER_RANGES = {
    "导论": (10, 33),
    "第一章": (34, 77),
    "第二章": (78, 131),
    "第三章": (132, 190),
    "第四章": (191, 244),
    "第五章": (245, 286),
    "第六章": (287, 331),
    "第七章": (332, 359),
}
SINGLE_COUNTS = {
    "导论": 2,
    "第一章": 3,
    "第二章": 3,
    "第三章": 3,
    "第四章": 3,
    "第五章": 2,
    "第六章": 2,
    "第七章": 2,
}
CROSS_CHAPTER_PAIRS = [
    ("第一章", "第二章"),
    ("第三章", "第六章"),
    ("第四章", "第五章"),
    ("第六章", "第七章"),
]
EXCLUDED_CHUNK_MARKERS = (
    "学习目标",
    "学习要点",
    "课后思考题",
    "思考题",
    "复习思考题",
    "阅读文献",
    "本章小结",
    "后记",
)
BLANK_QUESTIONS = [
    {
        "question": "2035年中国实现按需分配的具体时间表和指标是什么？",
        "chapter": "第七章",
        "difficulty": "L4",
    },
    {
        "question": "人工智能在中国未来十年将替代多少比例的劳动岗位？",
        "chapter": "第一章+第三章",
        "difficulty": "L4",
    },
    {
        "question": "2050年全世界将有多少个社会主义国家？",
        "chapter": "第五章+第六章",
        "difficulty": "L4",
    },
    {
        "question": "当代中国大学生对中国特色社会主义共同理想的支持率是多少？",
        "chapter": "第七章",
        "difficulty": "L3",
    },
    {
        "question": "马克思写作《资本论》期间的年收入是多少？",
        "chapter": "第四章",
        "difficulty": "L4",
    },
    {
        "question": "2010年至2020年全世界共发生了多少次工人运动？",
        "chapter": "第六章",
        "difficulty": "L4",
    },
    {
        "question": "教材所分析的某资本主义企业2025年的剩余价值率是多少？",
        "chapter": "第四章",
        "difficulty": "L3",
    },
    {
        "question": "共产主义社会中的政治国家将在哪一年最终消亡？",
        "chapter": "第七章",
        "difficulty": "L4",
    },
    {
        "question": "中国当前的基尼系数是多少？",
        "chapter": "第三章+第五章",
        "difficulty": "L3",
    },
    {
        "question": "2026年全国最低工资标准是多少元？",
        "chapter": "第四章",
        "difficulty": "L3",
    },
]

GENERATION_PROMPT = """你是 RAG 评测集的 A 角色，只负责构造可追溯到证据的问题和标准答案。

规则：
1. 只能使用输入片段中的事实，不得使用模型记忆补充。
2. evidence_quote 必须逐字来自对应 chunk，不能改写，不能拼接多个不连续句子。
3. 标准答案要直接、完整回答问题，但不要无限制扩写。
4. 单 chunk 题只能依赖一个 chunk。
5. 多 chunk 题必须要求两个 chunk 的信息共同回答。
6. 空白题必须有近邻概念，但所问的具体年份、数量、人物、结论或比较结果不在输入片段中。
7. 只输出 JSON 数组，不输出 Markdown、解释或推理过程。

单/多 chunk 题输出字段：
{
  "question": "...",
  "gold_answer": "...",
  "difficulty": "L1|L2|L3|L4",
  "source_chunk_ids": ["本记录实际使用的 chunk ID"],
  "key_points": [
    {
      "point": "标准答案中的一个关键事实",
      "chunk_id": "输入中的 chunk ID",
      "evidence_quote": "chunk 中的逐字证据"
    }
  ]
}

空白题输出字段：
{
  "question": "...",
  "gold_answer": "知识源无法回答。教材没有提供所问的具体信息。",
  "difficulty": "L3|L4",
  "related_chunk_ids": ["..."],
  "missing_information": "所缺少的具体信息"
}
"""


def normalize(text: str) -> str:
    return re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", text)


def prompt_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse_json_array(text: str) -> list[dict[str, Any]]:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("[")
    end = cleaned.rfind("]")
    if start < 0 or end <= start:
        raise ValueError("A did not return a JSON array")
    value = json.loads(cleaned[start : end + 1], strict=False)
    if not isinstance(value, list):
        raise ValueError("A response is not an array")
    return value


def chunk_prompt_block(chunk: dict[str, Any]) -> str:
    return (
        f"CHUNK_ID: {chunk['id']}\n"
        f"章节: {chunk['chapter']}\n"
        f"PDF_PAGE: {chunk['pdf_page']}\n"
        f"文本:\n{chunk['text']}\n"
    )


def select_chapter_pool(
    chunks: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    pools: dict[str, list[dict[str, Any]]] = {}
    for chapter, (start, end) in CHAPTER_RANGES.items():
        eligible = [
            chunk
            for chunk in chunks
            if start <= chunk["pdf_page"] <= end
            and 180 <= len(chunk["text"]) <= 900
            and not any(marker in chunk["text"] for marker in EXCLUDED_CHUNK_MARKERS)
        ]
        by_page: dict[int, dict[str, Any]] = {}
        for chunk in eligible:
            current = by_page.get(chunk["pdf_page"])
            if current is None or len(chunk["text"]) > len(current["text"]):
                by_page[chunk["pdf_page"]] = chunk
        candidates = sorted(by_page.values(), key=lambda item: item["pdf_page"])
        desired = max(10, SINGLE_COUNTS[chapter] + 7)
        if len(candidates) < desired:
            chosen = candidates
        else:
            selected_indexes = {
                round(index * (len(candidates) - 1) / (desired - 1))
                for index in range(desired)
            }
            chosen = [candidates[index] for index in sorted(selected_indexes)]
        pools[chapter] = chosen
    return pools


def choose_single_chunks(
    pools: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    for chapter, count in SINGLE_COUNTS.items():
        pool = pools[chapter]
        indexes = [
            round(index * (len(pool) - 1) / max(count - 1, 1))
            for index in range(count)
        ]
        selected.extend(pool[index] for index in indexes)
    return selected


def cosine(left: list[float], right: list[float]) -> float:
    left_array = np.asarray(left, dtype=np.float32)
    right_array = np.asarray(right, dtype=np.float32)
    denominator = float(np.linalg.norm(left_array) * np.linalg.norm(right_array))
    if denominator == 0:
        return 0.0
    return float(np.dot(left_array, right_array) / denominator)


def choose_multi_pairs(
    *,
    pools: dict[str, list[dict[str, Any]]],
    singles: list[dict[str, Any]],
    embeddings: dict[str, list[float]],
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    used = {chunk["id"] for chunk in singles}
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for chapter in CHAPTER_RANGES:
        remaining = [
            chunk for chunk in pools[chapter] if chunk["id"] not in used
        ]
        candidates = []
        for left_index in range(len(remaining)):
            for right_index in range(left_index + 1, len(remaining)):
                left = remaining[left_index]
                right = remaining[right_index]
                score = cosine(
                    embeddings[left["id"]],
                    embeddings[right["id"]],
                )
                candidates.append((score, left, right))
        candidates.sort(key=lambda item: item[0], reverse=True)
        for _, left, right in candidates:
            if left["id"] in used or right["id"] in used:
                continue
            pairs.append((left, right))
            used.update({left["id"], right["id"]})
            if sum(
                1
                for pair in pairs
                if pair[0]["chapter"] == chapter
            ) >= 2:
                break
        if len(pairs) < 2 * (
            list(CHAPTER_RANGES).index(chapter) + 1
        ):
            raise RuntimeError(f"Not enough chunks to create pairs for {chapter}")

    for left_chapter, right_chapter in CROSS_CHAPTER_PAIRS:
        remaining_left = [
            chunk
            for chunk in pools[left_chapter]
            if chunk["id"] not in used
        ]
        remaining_right = [
            chunk
            for chunk in pools[right_chapter]
            if chunk["id"] not in used
        ]
        candidates = [
            (
                cosine(embeddings[left["id"]], embeddings[right["id"]]),
                left,
                right,
            )
            for left in remaining_left
            for right in remaining_right
        ]
        if not candidates:
            raise RuntimeError(
                f"No cross-chapter chunks left for {left_chapter}/{right_chapter}"
            )
        _, left, right = max(candidates, key=lambda item: item[0])
        pairs.append((left, right))
        used.update({left["id"], right["id"]})
    return pairs


def generate_batch(
    *,
    settings: Any,
    batch_type: str,
    payload: str,
    expected_count: int,
    trace: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    user_prompt = (
        f"批次类型：{batch_type}\n"
        f"请生成恰好 {expected_count} 条记录。\n\n"
        f"{payload}"
    )
    full_prompt = GENERATION_PROMPT + "\n" + user_prompt
    cache_key = prompt_hash(full_prompt)
    cache_dir = DATASET_DIR / "pilot_generation_cache"
    cache_path = cache_dir / f"{cache_key}.json"
    if cache_path.exists():
        records = json.loads(cache_path.read_text(encoding="utf-8"))
        trace.append(
            {
                "created_at": datetime.now(timezone.utc).isoformat(),
                "batch_type": batch_type,
                "attempt": 1,
                "model": "cached",
                "prompt_sha256": cache_key,
                "expected_count": expected_count,
                "returned_count": len(records),
                "cached": True,
            }
        )
        return records
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            result = generate_chat(
                settings=settings,
                messages=[
                    {"role": "system", "content": GENERATION_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.1,
                max_tokens=4_000,
            )
            records = parse_json_array(result.answer)
            cache_dir.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(
                json.dumps(records, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            trace.append(
                {
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "batch_type": batch_type,
                    "attempt": attempt + 1,
                    "model": result.model,
                    "prompt_sha256": cache_key,
                    "expected_count": expected_count,
                    "returned_count": len(records),
                    "raw_response": result.answer,
                }
            )
            if len(records) == expected_count:
                return records
            last_error = ValueError(
                f"Expected {expected_count}, got {len(records)}"
            )
        except Exception as exc:
            last_error = exc
    raise RuntimeError(f"{batch_type} generation failed: {last_error}")


def validate_key_points(
    record: dict[str, Any],
    supplied_chunks: list[dict[str, Any]],
) -> list[str]:
    errors: list[str] = []
    key_points = record.get("key_points")
    if not isinstance(key_points, list) or not key_points:
        return ["key_points is empty"]
    supplied = {chunk["id"]: chunk for chunk in supplied_chunks}
    for index, point in enumerate(key_points):
        if not isinstance(point, dict):
            errors.append(f"key_points[{index}] is not an object")
            continue
        chunk_id = point.get("chunk_id")
        quote = point.get("evidence_quote")
        if chunk_id not in supplied:
            errors.append(f"unknown chunk_id {chunk_id}")
            continue
        if not isinstance(quote, str) or not normalize(quote):
            errors.append(f"empty quote for {chunk_id}")
            continue
        if normalize(quote) not in normalize(supplied[chunk_id]["text"]):
            candidates = [
                value.strip()
                for value in re.split(r"(?<=[。！？；\n])", supplied[chunk_id]["text"])
                if len(normalize(value)) >= 12
            ]
            best = max(
                candidates,
                key=lambda value: SequenceMatcher(
                    None,
                    normalize(quote),
                    normalize(value),
                    autojunk=False,
                ).ratio(),
                default="",
            )
            ratio = (
                SequenceMatcher(
                    None,
                    normalize(quote),
                    normalize(best),
                    autojunk=False,
                ).ratio()
                if best
                else 0.0
            )
            if ratio >= 0.8:
                point["evidence_quote"] = best
            else:
                errors.append(
                    f"quote not found in {chunk_id} and no close exact "
                    f"sentence (best={ratio:.4f}): {quote}"
                )
    return errors


def validated_batch(
    *,
    settings: Any,
    batch_type: str,
    payload: str,
    expected_count: int,
    trace: list[dict[str, Any]],
    batch: list[Any],
) -> list[dict[str, Any]]:
    feedback = ""
    for _ in range(3):
        records = generate_batch(
            settings=settings,
            batch_type=batch_type,
            payload=payload + feedback,
            expected_count=expected_count,
            trace=trace,
        )
        errors: list[str] = []
        if batch_type == "single_chunk":
            known_ids = {chunk["id"] for chunk in batch}
            used_ids: set[str] = set()
            for record in records:
                record_errors = validate_key_points(record, batch)
                errors.extend(record_errors)
                if record_errors:
                    continue
                source_ids = record.get("source_chunk_ids")
                if not isinstance(source_ids, list) or not source_ids:
                    errors.append("single chunk record lacks source_chunk_ids")
                    continue
                used = set(source_ids)
                key_point_ids = {
                    point.get("chunk_id")
                    for point in record.get("key_points", [])
                }
                if key_point_ids != used:
                    errors.append(
                        "single source_chunk_ids must match key point chunk IDs"
                    )
                if len(used) != 1:
                    errors.append("single chunk record must use exactly one chunk")
                    continue
                chunk_id = next(iter(used))
                if chunk_id not in known_ids:
                    errors.append(f"unknown chunk_id {chunk_id}")
                if chunk_id in used_ids:
                    errors.append(f"duplicate single chunk record for {chunk_id}")
                used_ids.add(chunk_id)
            if used_ids != known_ids:
                errors.append("single batch did not cover all supplied chunks exactly once")
        elif batch_type == "multi_chunk":
            pair_sets = [
                frozenset({pair[0]["id"], pair[1]["id"]})
                for pair in batch
            ]
            used_pairs: set[frozenset[str]] = set()
            for record in records:
                all_chunks = [chunk for pair in batch for chunk in pair]
                pair_errors = validate_key_points(record, all_chunks)
                errors.extend(pair_errors)
                if pair_errors:
                    continue
                source_ids = record.get("source_chunk_ids")
                if not isinstance(source_ids, list) or not source_ids:
                    errors.append("multi chunk record lacks source_chunk_ids")
                    continue
                key_point_ids = frozenset(
                    point.get("chunk_id")
                    for point in record.get("key_points", [])
                )
                used_ids = frozenset(source_ids)
                if key_point_ids != used_ids:
                    errors.append(
                        "multi source_chunk_ids must match key point chunk IDs"
                    )
                    continue
                if used_ids not in pair_sets:
                    errors.append("multi chunk record does not match a supplied pair")
                    continue
                if used_ids in used_pairs:
                    errors.append("duplicate record for a multi chunk pair")
                used_pairs.add(used_ids)
            if used_pairs != set(pair_sets):
                errors.append("multi batch did not cover every pair exactly once")
        elif batch_type == "blank":
            pair_sets = [
                frozenset({pair[0]["id"], pair[1]["id"]})
                for pair in batch
            ]
            used_pairs: set[frozenset[str]] = set()
            for record in records:
                if not isinstance(record.get("related_chunk_ids"), list):
                    errors.append("blank question lacks related_chunk_ids")
                    continue
                if not isinstance(record.get("question"), str):
                    errors.append("blank question is missing")
                    continue
                related = frozenset(record["related_chunk_ids"])
                matching = [
                    pair_set for pair_set in pair_sets if related.intersection(pair_set)
                ]
                if not matching:
                    errors.append("blank question does not match a supplied pair")
                    continue
                pair_set = matching[0]
                if pair_set in used_pairs:
                    errors.append("duplicate blank record for a pair")
                used_pairs.add(pair_set)
            if used_pairs != set(pair_sets):
                errors.append("blank batch did not cover every pair exactly once")
        elif batch_type == "variants":
            for record in records:
                if not record.get("source_seed_id"):
                    errors.append("variant lacks source_seed_id")
                if not str(record.get("question") or "").strip():
                    errors.append("variant question is empty")
        if not errors:
            return records
        feedback = (
            "\n\n上一次输出未通过自动检查，必须修正后重新输出完整 JSON 数组：\n- "
            + "\n- ".join(errors[:12])
        )
    raise RuntimeError(
        f"{batch_type} batch validation failed after retries: {errors}"
    )


def base_record(
    *,
    question_id: str,
    split: str,
    task_type: str,
    subtype: str,
    difficulty: str,
    chapter: str,
    question: str,
    gold_answer: str,
    evidence_chunks: list[dict[str, Any]],
    key_points: list[dict[str, Any]],
    should_abstain: bool,
    expected_behavior: str,
    index_version: str,
    notes: str,
) -> dict[str, Any]:
    evidence_rows = []
    qrels = []
    evidence_spans: list[str] = []
    for chunk_index, chunk in enumerate(evidence_chunks, start=1):
        quotes = [
            str(point["evidence_quote"])
            for point in key_points
            if point.get("chunk_id") == chunk["id"]
        ]
        if not quotes:
            continue
        evidence_spans.extend(quotes)
        evidence_rows.append(
            {
                "evidence_id": f"ev-{question_id}-{chunk_index:02d}",
                "document_id": DOCUMENT_ID,
                "pdf_page": chunk["pdf_page"],
                "printed_page": chunk["pdf_page"] - 9,
                "section": chapter,
                "char_start": None,
                "char_end": None,
                "evidence_text": "\n".join(quotes),
                "required": True,
                "relevance": 3,
                "chunk_ids_by_index": {
                    index_version: [chunk["id"]],
                },
            }
        )
        qrels.append(
            {
                "document_id": DOCUMENT_ID,
                "page": chunk["pdf_page"],
                "section": chapter,
                "char_start": None,
                "char_end": None,
                "grade": 3,
            }
        )
    return {
        "id": question_id,
        "group_id": question_id,
        "split": split,
        "task_type": task_type,
        "subtype": subtype,
        "difficulty": difficulty,
        "chapter": chapter,
        "question": question,
        "history": [],
        "gold_answer": gold_answer,
        "acceptable_answers": [],
        "evidence": evidence_rows,
        "evidence_spans": evidence_spans,
        "qrels": qrels,
        "should_abstain": should_abstain,
        "expected_behavior": expected_behavior,
        "citations_required": not should_abstain,
        "tenant_id": "tenant-demo",
        "allowed_document_ids": [DOCUMENT_ID],
        "variant_of": None,
        "source_seed_id": None,
        "index_version": index_version,
        "review_status": "pending_human_review",
        "notes": notes,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 50 题试点和 10 个变体")
    parser.add_argument("--workspace-id", required=True)
    args = parser.parse_args()

    settings = effective_settings(
        Database(DEFAULT_SETTINGS.db_path),
        DEFAULT_SETTINGS,
        args.workspace_id,
    )
    settings = replace(settings, llm_timeout_seconds=180)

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
    index_version = (
        f"{config.strategy}_{config.chunk_size}_{config.chunk_overlap}_"
        f"{config.config_hash}"
    )
    chunks: list[dict[str, Any]] = []
    for index, unit in enumerate(units):
        chapter = next(
            (
                name
                for name, (start, end) in CHAPTER_RANGES.items()
                if unit.page_number is not None
                and start <= unit.page_number <= end
            ),
            "其他",
        )
        chunks.append(
            {
                "id": f"{DOCUMENT_ID}:{index}",
                "pdf_page": unit.page_number,
                "text": unit.text,
                "chapter": chapter,
            }
        )

    pools = select_chapter_pool(chunks)
    singles = choose_single_chunks(pools)
    needed_for_embedding = {
        chunk["id"]: chunk
        for pool in pools.values()
        for chunk in pool
    }
    embedding = embed_texts(
        [needed_for_embedding[chunk_id]["text"] for chunk_id in needed_for_embedding],
        settings,
        purpose="document",
    )
    embeddings = {
        chunk_id: vector
        for chunk_id, vector in zip(needed_for_embedding, embedding.vectors)
    }
    multi_pairs = choose_multi_pairs(
        pools=pools,
        singles=singles,
        embeddings=embeddings,
    )

    trace: list[dict[str, Any]] = []
    pilot: list[dict[str, Any]] = []

    for selected_chunk in singles:
        batch = [selected_chunk]
        payload = "\n---\n".join(chunk_prompt_block(chunk) for chunk in batch)
        records = validated_batch(
            settings=settings,
            batch_type="single_chunk",
            payload=payload,
            expected_count=len(batch),
            trace=trace,
            batch=batch,
        )
        records_by_chunk = {
            record["source_chunk_ids"][0]: record
            for record in records
        }
        for chunk in batch:
            record = records_by_chunk[chunk["id"]]
            question_id = f"pilot-{len(pilot) + 1:03d}"
            pilot.append(
                base_record(
                    question_id=question_id,
                    split="dev",
                    task_type="single_doc_fact",
                    subtype="generated_single_chunk",
                    difficulty=str(record.get("difficulty") or "L2"),
                    chapter=chunk["chapter"],
                    question=str(record["question"]).strip(),
                    gold_answer=str(record["gold_answer"]).strip(),
                    evidence_chunks=[chunk],
                    key_points=record["key_points"],
                    should_abstain=False,
                    expected_behavior="answer",
                    index_version=index_version,
                    notes="A 生成的 50 题试点；待审核。",
                )
            )

    for selected_pair in multi_pairs:
        batch = [selected_pair]
        payload_parts = []
        for pair_index, pair in enumerate(batch, start=1):
            payload_parts.append(
                f"PAIR {pair_index}\n"
                + chunk_prompt_block(pair[0])
                + "\n---\n"
                + chunk_prompt_block(pair[1])
            )
        payload = (
            "每组包含两个 chunk。每条问题必须同时使用两个 chunk 的信息。\n\n"
            + "\n\n=====\n\n".join(payload_parts)
        )
        records = validated_batch(
            settings=settings,
            batch_type="multi_chunk",
            payload=payload,
            expected_count=len(batch),
            trace=trace,
            batch=batch,
        )
        records_by_pair = {
            frozenset(record["source_chunk_ids"]): record
            for record in records
        }
        for pair in batch:
            record = records_by_pair[frozenset({pair[0]["id"], pair[1]["id"]})]
            question_id = f"pilot-{len(pilot) + 1:03d}"
            pilot.append(
                base_record(
                    question_id=question_id,
                    split="dev",
                    task_type="multihop",
                    subtype="generated_multi_chunk",
                    difficulty=str(record.get("difficulty") or "L3"),
                    chapter=(
                        pair[0]["chapter"]
                        if pair[0]["chapter"] == pair[1]["chapter"]
                        else f"{pair[0]['chapter']}+{pair[1]['chapter']}"
                    ),
                    question=str(record["question"]).strip(),
                    gold_answer=str(record["gold_answer"]).strip(),
                    evidence_chunks=list(pair),
                    key_points=record["key_points"],
                    should_abstain=False,
                    expected_behavior="answer",
                    index_version=index_version,
                    notes="A 生成的 50 题试点；待审核。",
                )
            )

    for blank in BLANK_QUESTIONS:
        question_id = f"pilot-{len(pilot) + 1:03d}"
        row = base_record(
            question_id=question_id,
            split="adversarial",
            task_type="no_answer",
            subtype="manual_near_miss",
            difficulty=blank["difficulty"],
            chapter=blank["chapter"],
            question=blank["question"],
            gold_answer=(
                "知识源无法回答。教材没有提供问题所要求的具体信息。"
            ),
            evidence_chunks=[],
            key_points=[],
            should_abstain=True,
            expected_behavior="state_insufficient",
            index_version=index_version,
            notes="A 按明确缺失信息规则构造的试点空白题。",
        )
        row["related_chunk_ids"] = []
        pilot.append(row)

    if len(pilot) != 50:
        raise RuntimeError(f"Expected 50 pilot questions, got {len(pilot)}")

    seeds = [
        json.loads(line)
        for line in (DATASET_DIR / "seed_10.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    dev_seeds = [seed for seed in seeds if seed["split"] == "dev"]
    variant_counts = [3, 3, 2, 2]
    payload = "\n\n".join(
        (
            f"SEED_ID: {seed['id']}\n"
            f"CHAPTER: {seed['chapter']}\n"
            f"QUESTION: {seed['question']}\n"
            f"GOLD_ANSWER: {seed['gold_answer']}\n"
            f"生成 {count} 个更短、更口语化但语义等价的问题变体。"
        )
        for seed, count in zip(dev_seeds, variant_counts)
    )
    variant_records = validated_batch(
        settings=settings,
        batch_type="variants",
        payload=(
            f"{payload}\n\n"
            "输出每条记录字段：source_seed_id、question。"
        ),
        expected_count=sum(variant_counts),
        trace=trace,
        batch=dev_seeds,
    )
    variants: list[dict[str, Any]] = []
    variants_by_seed = defaultdict(list)
    for record in variant_records:
        source_seed_id = record.get("source_seed_id")
        question = str(record.get("question") or "").strip()
        if source_seed_id not in {seed["id"] for seed in dev_seeds} or not question:
            raise RuntimeError(f"Invalid variant record: {record}")
        variants_by_seed[source_seed_id].append(question)
    seed_by_id = {seed["id"]: seed for seed in dev_seeds}
    for seed_id, count in zip(
        [seed["id"] for seed in dev_seeds],
        variant_counts,
    ):
        seed = seed_by_id[seed_id]
        for question in variants_by_seed[seed_id][:count]:
            variant = dict(seed)
            variant["id"] = f"pilot-var-{len(variants) + 1:03d}"
            variant["group_id"] = seed["group_id"]
            variant["question"] = question
            variant["variant_of"] = seed["id"]
            variant["source_seed_id"] = seed["id"]
            variant["subtype"] = "spoken_variant"
            variant["review_status"] = "pending_human_review"
            variant["notes"] = "基于已批准 dev 种子生成的口语变体；待审核。"
            variants.append(variant)
    if len(variants) != 10:
        raise RuntimeError(f"Expected 10 variants, got {len(variants)}")

    for row in pilot:
        question_norm = normalize(row["question"])
        answer_norm = normalize(row["gold_answer"])
        if answer_norm and answer_norm in question_norm:
            row["review_status"] = "auto_failed_answer_leak"

    def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
        path.write_text(
            "\n".join(
                json.dumps(row, ensure_ascii=False, separators=(",", ":"))
                for row in rows
            )
            + "\n",
            encoding="utf-8",
        )

    write_jsonl(DATASET_DIR / "pilot_50_candidate.jsonl", pilot)
    write_jsonl(DATASET_DIR / "pilot_variants_10_candidate.jsonl", variants)
    write_jsonl(DATASET_DIR / "pilot_generation_trace.jsonl", trace)
    manifest = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "workspace_id": args.workspace_id,
        "model": settings.llm_model,
        "temperature": 0.1,
        "index_version": index_version,
        "prompt_sha256": prompt_hash(GENERATION_PROMPT),
        "single_chunk_count": 20,
        "multi_chunk_count": 20,
        "blank_count": 10,
        "variant_count": 10,
        "review_status": "pending_human_review",
    }
    (DATASET_DIR / "pilot_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
