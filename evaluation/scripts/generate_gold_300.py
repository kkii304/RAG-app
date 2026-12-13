from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import datetime, timezone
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
from app.model_config import effective_settings
from app.parsing import parse_file
from evaluation.scripts.generate_pilot_50 import (
    CHAPTER_RANGES,
    DATASET_DIR,
    DOCUMENT_ID,
    EXCLUDED_CHUNK_MARKERS,
    base_record,
    chunk_prompt_block,
    validated_batch,
)


PDF_PATH = Path("D:/评测文档/知识源_马原书.pdf")
CROSS_CHAPTER_PAIRS = [
    ("导论", "第一章"),
    ("第一章", "第二章"),
    ("第三章", "第六章"),
    ("第四章", "第五章"),
    ("第六章", "第七章"),
]

BLANK_QUESTIONS = [
    "2026年全国城镇调查失业率是多少？",
    "2025年全球人工智能市场规模是多少美元？",
    "2030年中国新能源汽车保有量预计是多少？",
    "2026年ChatGPT的全球付费用户数量是多少？",
    "2026年全国最低工资标准是多少元？",
    "2025年中国人口出生率是多少？",
    "2026年中国高校毕业生有多少人？",
    "中国当前的基尼系数是多少？",
    "2035年中国年均GDP增速目标是多少？",
    "2050年全世界将有多少个社会主义国家？",
    "马克思写作《资本论》期间的年收入是多少？",
    "恩格斯在曼彻斯特工作时的月薪是多少？",
    "巴黎公社选举的投票率是多少？",
    "第一国际成立时的会员总数是多少？",
    "《共产党宣言》首版印刷了多少册？",
    "1928年苏联第一个五年计划的总投资额是多少？",
    "2025年全球工人运动共发生多少次？",
    "当前全世界马克思主义政党共有多少个？",
    "2026年中国国有企业平均利润率是多少？",
    "某企业2025年的剩余价值率是多少？",
    "共产主义社会中的政治国家将在哪一年最终消亡？",
    "中国将在哪一年实现按需分配？",
    "2035年共同富裕示范区将覆盖多少人？",
    "教材作者编写本书期间的平均年龄是多少？",
    "本书2023年版一共印刷多少册？",
    "2025年中国人均预期寿命是多少岁？",
    "2026年全国居民恩格尔系数是多少？",
    "2025年中国数字经济占GDP比例是多少？",
    "2030年全球极端贫困人口比例预计是多少？",
    "2026年中国大学生平均每月生活费是多少元？",
    "当代中国大学生对中国特色社会主义共同理想的支持率是多少？",
    "中国当前人工智能相关岗位的平均年薪是多少？",
    "2025年全国劳动争议案件有多少件？",
    "2030年中国第三产业结构占比是多少？",
    "本教材在高校中的使用学生人数是多少？",
    "2026年全国高校马克思主义学院共有多少所？",
    "全国思政课教师的平均年龄是多少？",
    "本书2023年版的电子版下载量是多少？",
    "2025年全世界社会主义国家的GDP总量是多少？",
    "2026年中国居民消费价格指数是多少？",
    "中国共产党第二十次全国代表大会代表中青年代表比例是多少？",
    "2025年全国脱贫人口人均年收入是多少？",
    "2030年全国城镇化率目标是多少？",
    "2025年全国劳动者平均每周工时是多少小时？",
    "马克思故居每年接待游客数量是多少？",
    "《资本论》全球累计销量是多少册？",
    "2025年中国国有企业数量是多少家？",
    "当代全球资本主义国家的平均失业率是多少？",
    "2026年全球粮食总产量是多少吨？",
    "2025年全球能源消费结构中原煤占比是多少？",
    "2026年全国平均房价是多少元/平方米？",
    "中国义务教育阶段学生人数是多少？",
    "2035年中国基本实现现代化的具体考核指标有哪些？",
    "2025年全球碳排放总量是多少吨？",
    "中国当前国有企业平均工资是多少元？",
    "2026年全国考研报名人数是多少？",
    "2025年世界五百强中社会主义企业有多少家？",
    "中国当前劳动年龄人口总数是多少？",
    "2030年全球人口总数预计是多少？",
    "2025年全国工人平均退休年龄是多少岁？",
]


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text(
        "\n".join(
            json.dumps(row, ensure_ascii=False, separators=(",", ":"))
            for row in rows
        )
        + "\n",
        encoding="utf-8",
    )


def cosine(left: list[float], right: list[float]) -> float:
    left_array = np.asarray(left, dtype=np.float32)
    right_array = np.asarray(right, dtype=np.float32)
    denominator = float(np.linalg.norm(left_array) * np.linalg.norm(right_array))
    if denominator == 0:
        return 0.0
    return float(np.dot(left_array, right_array) / denominator)


def candidate_pools(
    chunks: list[dict[str, Any]],
    excluded_chunk_ids: set[str],
) -> dict[str, list[dict[str, Any]]]:
    pools: dict[str, list[dict[str, Any]]] = {}
    for chapter, (start, end) in CHAPTER_RANGES.items():
        eligible = [
            chunk
            for chunk in chunks
            if start <= chunk["pdf_page"] <= end
            and 180 <= len(chunk["text"]) <= 900
            and chunk["id"] not in excluded_chunk_ids
            and not any(
                marker in chunk["text"] for marker in EXCLUDED_CHUNK_MARKERS
            )
        ]
        unique: list[dict[str, Any]] = []
        seen_text: set[str] = set()
        for chunk in eligible:
            normalized = chunk["text"].strip()
            if normalized in seen_text:
                continue
            seen_text.add(normalized)
            unique.append(chunk)
        pools[chapter] = sorted(unique, key=lambda item: item["pdf_page"])
    return pools


def spread_select(
    candidates: list[dict[str, Any]],
    count: int,
) -> list[dict[str, Any]]:
    if len(candidates) < count:
        raise RuntimeError(
            f"Not enough candidates: need {count}, got {len(candidates)}"
        )
    indexes = {
        round(index * (len(candidates) - 1) / max(count - 1, 1))
        for index in range(count)
    }
    return [candidates[index] for index in sorted(indexes)]


def best_pairs(
    left: list[dict[str, Any]],
    right: list[dict[str, Any]],
    embeddings: dict[str, list[float]],
    count: int,
    *,
    cross: bool,
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    candidates = []
    for left_chunk in left:
        right_items = right
        if not cross:
            right_items = [
                item
                for item in right
                if item["id"] != left_chunk["id"]
            ]
        for right_chunk in right_items:
            if left_chunk["id"] >= right_chunk["id"] and not cross:
                continue
            candidates.append(
                (
                    cosine(
                        embeddings[left_chunk["id"]],
                        embeddings[right_chunk["id"]],
                    ),
                    left_chunk,
                    right_chunk,
                )
            )
    candidates.sort(key=lambda item: item[0], reverse=True)
    used: set[str] = set()
    pair_keys: set[frozenset[str]] = set()
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for _, left_chunk, right_chunk in candidates:
        key = frozenset({left_chunk["id"], right_chunk["id"]})
        if key in pair_keys:
            continue
        if left_chunk["id"] in used or right_chunk["id"] in used:
            continue
        pairs.append((left_chunk, right_chunk))
        pair_keys.add(key)
        used.update({left_chunk["id"], right_chunk["id"]})
        if len(pairs) >= count:
            break
    if len(pairs) < count:
        for _, left_chunk, right_chunk in candidates:
            key = frozenset({left_chunk["id"], right_chunk["id"]})
            if key in pair_keys:
                continue
            pairs.append((left_chunk, right_chunk))
            pair_keys.add(key)
            if len(pairs) >= count:
                break
    if len(pairs) != count:
        raise RuntimeError(f"Could only create {len(pairs)} of {count} pairs")
    return pairs


def generate_single_records(
    *,
    settings: Any,
    chunks: list[dict[str, Any]],
    trace: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    results: dict[str, dict[str, Any]] = {}
    for start in range(0, len(chunks), 2):
        batch = chunks[start : start + 2]
        payload = "\n---\n".join(chunk_prompt_block(chunk) for chunk in batch)
        try:
            records = validated_batch(
                settings=settings,
                batch_type="single_chunk",
                payload=payload,
                expected_count=len(batch),
                trace=trace,
                batch=batch,
            )
        except RuntimeError:
            records = []
            for chunk in batch:
                single = validated_batch(
                    settings=settings,
                    batch_type="single_chunk",
                    payload=chunk_prompt_block(chunk),
                    expected_count=1,
                    trace=trace,
                    batch=[chunk],
                )
                records.extend(single)
        for record in records:
            chunk_id = record["source_chunk_ids"][0]
            results[chunk_id] = record
    return results


def generate_multi_records(
    *,
    settings: Any,
    pairs: list[tuple[dict[str, Any], dict[str, Any]]],
    trace: list[dict[str, Any]],
) -> dict[frozenset[str], dict[str, Any]]:
    results: dict[frozenset[str], dict[str, Any]] = {}
    for start in range(0, len(pairs), 2):
        batch = pairs[start : start + 2]
        payload_parts = []
        for pair_index, pair in enumerate(batch, start=1):
            payload_parts.append(
                f"PAIR {pair_index}\n"
                + chunk_prompt_block(pair[0])
                + "\n---\n"
                + chunk_prompt_block(pair[1])
            )
        payload = (
            "每条问题必须同时使用两个 chunk，并输出 source_chunk_ids。\n\n"
            + "\n\n=====\n\n".join(payload_parts)
        )
        try:
            records = validated_batch(
                settings=settings,
                batch_type="multi_chunk",
                payload=payload,
                expected_count=len(batch),
                trace=trace,
                batch=batch,
            )
        except RuntimeError:
            records = []
            for pair in batch:
                records.extend(
                    validated_batch(
                        settings=settings,
                        batch_type="multi_chunk",
                        payload=(
                            "每条问题必须同时使用两个 chunk，并输出 "
                            "source_chunk_ids。\n\n"
                            + chunk_prompt_block(pair[0])
                            + "\n---\n"
                            + chunk_prompt_block(pair[1])
                        ),
                        expected_count=1,
                        trace=trace,
                        batch=[pair],
                    )
                )
        for record in records:
            key = frozenset(record["source_chunk_ids"])
            results[key] = record
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 300 题正式候选集")
    parser.add_argument("--workspace-id", required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    settings = effective_settings(
        Database(DEFAULT_SETTINGS.db_path),
        DEFAULT_SETTINGS,
        args.workspace_id,
    )
    settings = replace(settings, llm_timeout_seconds=180)

    pilot = load_jsonl(DATASET_DIR / "pilot_50_candidate.jsonl")
    pilot_used = {
        chunk_id
        for row in pilot
        for evidence in row.get("evidence", [])
        for ids in evidence.get("chunk_ids_by_index", {}).values()
        for chunk_id in ids
    }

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
    chunks = []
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
    pools = candidate_pools(chunks, pilot_used)

    singles_by_chapter = {
        chapter: spread_select(pool, 15)
        for chapter, pool in pools.items()
    }
    selected_single_ids = {
        chunk["id"]
        for values in singles_by_chapter.values()
        for chunk in values
    }

    within_pairs: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {}
    within_used_ids: set[str] = set()
    all_needed = {
        chunk["id"]: chunk
        for pool in pools.values()
        for chunk in pool
    }
    embedding = embed_texts(
        [chunk["text"] for chunk in all_needed.values()],
        settings,
        purpose="document",
    )
    embeddings = {
        chunk_id: vector
        for chunk_id, vector in zip(all_needed, embedding.vectors)
    }
    for chapter, pool in pools.items():
        remaining = [
            chunk
            for chunk in pool
            if chunk["id"] not in selected_single_ids
        ]
        pairs = best_pairs(
            remaining,
            remaining,
            embeddings,
            count=10,
            cross=False,
        )
        within_pairs[chapter] = pairs
        for pair in pairs:
            within_used_ids.update({pair[0]["id"], pair[1]["id"]})

    cross_pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for left_chapter, right_chapter in CROSS_CHAPTER_PAIRS:
        left_pool = [
            chunk
            for chunk in pools[left_chapter]
            if chunk["id"] not in selected_single_ids
        ]
        right_pool = [
            chunk
            for chunk in pools[right_chapter]
            if chunk["id"] not in selected_single_ids
        ]
        cross_pairs.extend(
            best_pairs(
                left_pool,
                right_pool,
                embeddings,
                count=8,
                cross=True,
            )
        )

    if args.dry_run:
        print(
            json.dumps(
                {
                    "single_count": sum(map(len, singles_by_chapter.values())),
                    "within_pair_count": sum(
                        len(value) for value in within_pairs.values()
                    ),
                    "cross_pair_count": len(cross_pairs),
                    "chunks_by_chapter": {
                        key: len(value) for key, value in pools.items()
                    },
                    "multi_count": sum(
                        len(value) for value in within_pairs.values()
                    )
                    + len(cross_pairs),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    trace: list[dict[str, Any]] = []
    flat_singles = [
        chunk
        for chapter in CHAPTER_RANGES
        for chunk in singles_by_chapter[chapter]
    ]
    single_records = generate_single_records(
        settings=settings,
        chunks=flat_singles,
        trace=trace,
    )
    multi_pairs = [
        pair
        for chapter in CHAPTER_RANGES
        for pair in within_pairs[chapter]
    ] + cross_pairs
    multi_records = generate_multi_records(
        settings=settings,
        pairs=multi_pairs,
        trace=trace,
    )

    gold: list[dict[str, Any]] = []
    single_index = 0
    for chapter_index, chapter in enumerate(CHAPTER_RANGES):
        for chapter_question_index, chunk in enumerate(singles_by_chapter[chapter]):
            single_index += 1
            record = single_records[chunk["id"]]
            dev_quota = 7 if chapter_index < 4 else 8
            split = "dev" if chapter_question_index < dev_quota else "test"
            row = base_record(
                question_id=f"gold-s{single_index:03d}",
                split=split,
                task_type="single_doc_fact",
                subtype="gold_single_chunk",
                difficulty=str(record.get("difficulty") or "L2"),
                chapter=chapter,
                question=str(record["question"]).strip(),
                gold_answer=str(record["gold_answer"]).strip(),
                evidence_chunks=[chunk],
                key_points=record["key_points"],
                should_abstain=False,
                expected_behavior="answer",
                index_version=index_version,
                notes="A 生成的 300 题正式候选；待审核。",
            )
            gold.append(row)

    multi_index = 0
    for chapter_index, chapter in enumerate(CHAPTER_RANGES):
        for chapter_question_index, pair in enumerate(within_pairs[chapter]):
            multi_index += 1
            record = multi_records[frozenset({pair[0]["id"], pair[1]["id"]})]
            dev_quota = 6 if chapter_index < 4 else 4
            split = "dev" if chapter_question_index < dev_quota else "test"
            row = base_record(
                question_id=f"gold-m{multi_index:03d}",
                split=split,
                task_type="multihop",
                subtype="gold_multi_chunk",
                difficulty=str(record.get("difficulty") or "L3"),
                chapter=chapter,
                question=str(record["question"]).strip(),
                gold_answer=str(record["gold_answer"]).strip(),
                evidence_chunks=list(pair),
                key_points=record["key_points"],
                should_abstain=False,
                expected_behavior="answer",
                index_version=index_version,
                notes="A 生成的 300 题正式候选；待审核。",
            )
            gold.append(row)

    for cross_index, pair in enumerate(cross_pairs):
        multi_index += 1
        record = multi_records[frozenset({pair[0]["id"], pair[1]["id"]})]
        split = "dev" if cross_index % 2 == 0 else "test"
        row = base_record(
            question_id=f"gold-m{multi_index:03d}",
            split=split,
            task_type="multihop",
            subtype="gold_cross_chapter",
            difficulty=str(record.get("difficulty") or "L3"),
            chapter=f"{pair[0]['chapter']}+{pair[1]['chapter']}",
            question=str(record["question"]).strip(),
            gold_answer=str(record["gold_answer"]).strip(),
            evidence_chunks=list(pair),
            key_points=record["key_points"],
            should_abstain=False,
            expected_behavior="answer",
            index_version=index_version,
            notes="A 生成的 300 题正式候选；待审核。",
        )
        gold.append(row)

    for blank_index, question in enumerate(BLANK_QUESTIONS, start=1):
        row = base_record(
            question_id=f"gold-n{blank_index:03d}",
            split="adversarial",
            task_type="no_answer",
            subtype="manual_missing_fact",
            difficulty="L4" if blank_index % 2 else "L3",
            chapter="跨章节/边界",
            question=question,
            gold_answer=(
                "知识源无法回答。教材没有提供问题所要求的具体信息。"
            ),
            evidence_chunks=[],
            key_points=[],
            should_abstain=True,
            expected_behavior="state_insufficient",
            index_version=index_version,
            notes="A 按明确缺失事实规则构造的正式空白题。",
        )
        gold.append(row)

    if len(gold) != 300:
        raise RuntimeError(f"Expected 300 gold questions, got {len(gold)}")

    write_jsonl(DATASET_DIR / "gold_300_candidate.jsonl", gold)
    write_jsonl(DATASET_DIR / "gold_300_generation_trace.jsonl", trace)
    manifest = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "workspace_id": args.workspace_id,
        "model": settings.llm_model,
        "temperature": 0.1,
        "index_version": index_version,
        "query_count": len(gold),
        "task_types": dict(
            sorted(Counter(row["task_type"] for row in gold).items())
        ),
        "splits": dict(sorted(Counter(row["split"] for row in gold).items())),
        "chapters": dict(
            sorted(Counter(row["chapter"] for row in gold).items())
        ),
        "pilot_evidence_excluded": len(pilot_used),
        "review_status": "pending_human_review",
    }
    (DATASET_DIR / "gold_300_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
