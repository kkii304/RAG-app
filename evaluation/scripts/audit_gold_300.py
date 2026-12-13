from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.chunking import ChunkConfig, chunk_units
from app.config import DEFAULT_SETTINGS
from app.parsing import parse_file


PDF_PATH = Path("D:/评测文档/知识源_马原书.pdf")
DATASET_DIR = ROOT / "evaluation" / "datasets" / "marxism_v1"


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def normalize(text: str) -> str:
    return re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", text)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_review_section(
    rows: list[dict[str, Any]],
    path: Path,
    title: str,
) -> None:
    lines = [f"# {title}", "", f"共 {len(rows)} 题。", ""]
    for row in rows:
        lines.extend(
            [
                f"## {row['id']} · {row['chapter']} · "
                f"{row['difficulty']} · {row['split']}",
                "",
                f"**问题**：{row['question']}",
                "",
                f"**标准答案**：{row['gold_answer']}",
                "",
            ]
        )
        if row["evidence"]:
            lines.append("**证据**：")
            for evidence in row["evidence"]:
                lines.append(
                    f"- PDF {evidence['pdf_page']} / 印刷页 "
                    f"{evidence['printed_page']}：{evidence['evidence_text']}"
                )
            lines.append("")
        else:
            lines.extend(
                [
                    "**预期行为**：说明知识源无法回答，不输出模型补充。",
                    "",
                ]
            )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    rows = load_jsonl(DATASET_DIR / "gold_300_candidate.jsonl")
    variants = load_jsonl(
        DATASET_DIR / "gold_variants_20_30_candidate.jsonl"
    )
    seeds = {
        row["id"]: row
        for row in load_jsonl(DATASET_DIR / "seed_10.jsonl")
    }
    chunk_rows = load_jsonl(DATASET_DIR / "chunk_manifest.jsonl")
    chunk_by_id = {row["chunk_id"]: row for row in chunk_rows}

    parsed = parse_file(PDF_PATH, ".pdf")
    config = ChunkConfig(
        chunk_size=DEFAULT_SETTINGS.chunk_size,
        chunk_overlap=DEFAULT_SETTINGS.chunk_overlap,
    )
    units = chunk_units(
        parsed,
        document_name="马克思主义基本原理（2023 年版）",
        ext=".pdf",
        config=config,
    )
    chunk_text = {
        f"marxism_textbook_2023:{index}": unit.text
        for index, unit in enumerate(units)
    }

    errors: list[str] = []
    warnings: list[str] = []
    if len(rows) != 300:
        errors.append(f"Expected 300 questions, got {len(rows)}")

    ids = [row["id"] for row in rows]
    if len(ids) != len(set(ids)):
        errors.append("Duplicate question IDs")

    normalized_questions: dict[str, str] = {}
    for row in rows:
        normalized = normalize(row["question"])
        if not normalized:
            errors.append(f"{row['id']}: empty question")
        elif normalized in normalized_questions:
            errors.append(
                f"{row['id']}: duplicate question with "
                f"{normalized_questions[normalized]}"
            )
        normalized_questions[normalized] = row["id"]

    for row in rows:
        if row["task_type"] == "no_answer":
            if row.get("qrels"):
                errors.append(f"{row['id']}: no-answer row has qrels")
            if row.get("evidence"):
                errors.append(f"{row['id']}: no-answer row has evidence")
            if not row.get("should_abstain"):
                errors.append(f"{row['id']}: no-answer row is not abstain")
            continue

        if not row.get("qrels"):
            errors.append(f"{row['id']}: answerable row lacks qrels")
        if not row.get("evidence"):
            errors.append(f"{row['id']}: answerable row lacks evidence")
        if row["task_type"] == "multihop":
            mapped_ids = {
                chunk_id
                for evidence in row.get("evidence", [])
                for chunk_id in evidence.get("chunk_ids_by_index", {}).get(
                    row["index_version"],
                    [],
                )
            }
            if len(mapped_ids) < 2:
                errors.append(
                    f"{row['id']}: multihop question has fewer than 2 chunks"
                )

        for evidence in row.get("evidence", []):
            chunk_ids = evidence.get("chunk_ids_by_index", {}).get(
                row["index_version"],
                [],
            )
            if not chunk_ids:
                errors.append(f"{row['id']}: evidence has no chunk mapping")
                continue
            mapped_text = ""
            for chunk_id in chunk_ids:
                chunk = chunk_by_id.get(chunk_id)
                if chunk is None:
                    errors.append(f"{row['id']}: unknown chunk {chunk_id}")
                    continue
                if chunk["pdf_page"] != evidence["pdf_page"]:
                    errors.append(
                        f"{row['id']}: page mismatch for {chunk_id}"
                    )
                mapped_text += "\n" + chunk_text[chunk_id]
            for quote in evidence["evidence_text"].splitlines():
                if normalize(quote) and normalize(quote) not in normalize(mapped_text):
                    errors.append(
                        f"{row['id']}: quote not found in mapped chunks: {quote}"
                    )

        question_norm = normalize(row["question"])
        answer_norm = normalize(row.get("gold_answer", ""))
        if answer_norm and answer_norm in question_norm:
            errors.append(f"{row['id']}: answer appears in question")

    similar_pairs = []
    for left_index in range(len(rows)):
        left = rows[left_index]
        for right_index in range(left_index + 1, len(rows)):
            right = rows[right_index]
            ratio = SequenceMatcher(
                None,
                normalize(left["question"]),
                normalize(right["question"]),
                autojunk=False,
            ).ratio()
            if ratio >= 0.93:
                similar_pairs.append(
                    {
                        "left": left["id"],
                        "right": right["id"],
                        "similarity": round(ratio, 4),
                    }
                )
    if similar_pairs:
        warnings.append(f"{len(similar_pairs)} highly similar question pairs")

    colloquial_markers = (
        "为啥",
        "是啥",
        "啥",
        "是什么意思",
        "什么东西",
        "告诉我",
        "到底",
        "咋",
        "怎么能",
        "能不能",
        "有啥",
        "搞什么",
        "有没有",
    )
    per_source = Counter(row["variant_of"] for row in variants)
    if not 20 <= len(variants) <= 30:
        errors.append(f"Expected 20-30 variants, got {len(variants)}")
    for seed_id, count in per_source.items():
        if not 2 <= count <= 3:
            errors.append(f"{seed_id}: expected 2-3 variants, got {count}")
    for variant in variants:
        source = seeds.get(variant["variant_of"])
        if source is None:
            errors.append(f"{variant['id']}: unknown source seed")
            continue
        if variant["split"] != source["split"]:
            errors.append(f"{variant['id']}: split mismatch")
        if not any(
            marker in variant["question"] for marker in colloquial_markers
        ):
            errors.append(f"{variant['id']}: lacks colloquial marker")
        ratio = SequenceMatcher(
            None,
            normalize(source["question"]),
            normalize(variant["question"]),
            autojunk=False,
        ).ratio()
        if ratio >= 0.85:
            errors.append(
                f"{variant['id']}: too similar to source ({ratio:.4f})"
            )

    summary = {
        "query_count": len(rows),
        "task_types": dict(
            sorted(Counter(row["task_type"] for row in rows).items())
        ),
        "difficulty": dict(
            sorted(Counter(row["difficulty"] for row in rows).items())
        ),
        "splits": dict(sorted(Counter(row["split"] for row in rows).items())),
        "chapters": dict(
            sorted(Counter(row["chapter"] for row in rows).items())
        ),
        "variants": {
            "count": len(variants),
            "per_source": dict(sorted(per_source.items())),
            "style": "colloquial_v2",
        },
        "similar_pairs": similar_pairs,
        "errors": errors,
        "warnings": warnings,
        "valid": not errors,
        "gold_sha256": sha256(DATASET_DIR / "gold_300_candidate.jsonl"),
        "review_status": "pending_human_review",
    }
    (DATASET_DIR / "gold_300_audit.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    write_review_section(
        [row for row in rows if row["task_type"] == "single_doc_fact"],
        DATASET_DIR / "gold_300_review_single.md",
        "Gold 300 单 chunk 题审核",
    )
    write_review_section(
        [row for row in rows if row["task_type"] == "multihop"],
        DATASET_DIR / "gold_300_review_multi.md",
        "Gold 300 多 chunk 题审核",
    )
    write_review_section(
        [row for row in rows if row["task_type"] == "no_answer"],
        DATASET_DIR / "gold_300_review_blank.md",
        "Gold 300 空白题审核",
    )

    dataset = json.loads(
        (DATASET_DIR / "dataset.json").read_text(encoding="utf-8")
    )
    dataset["queries"] = "gold_300_candidate.jsonl"
    (DATASET_DIR / "dataset.json").write_text(
        json.dumps(dataset, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
