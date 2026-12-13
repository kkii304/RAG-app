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
COLLOQUIAL_MARKERS = (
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
)


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def normalize(text: str) -> str:
    return re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", text)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def main() -> int:
    pilot = load_jsonl(DATASET_DIR / "pilot_50_candidate.jsonl")
    variants = load_jsonl(DATASET_DIR / "pilot_variants_10_candidate.jsonl")
    seeds = load_jsonl(DATASET_DIR / "seed_10.jsonl")
    seed_by_id = {seed["id"]: seed for seed in seeds}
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
    if len(pilot) != 50:
        errors.append(f"Expected 50 pilot questions, got {len(pilot)}")
    if len(variants) != 10:
        errors.append(f"Expected 10 variants, got {len(variants)}")

    all_rows = pilot + variants
    ids = [row["id"] for row in all_rows]
    if len(ids) != len(set(ids)):
        errors.append("Duplicate question IDs")

    normalized_questions: dict[str, str] = {}
    for row in all_rows:
        normalized = normalize(row["question"])
        if normalized in normalized_questions:
            errors.append(
                f"Duplicate normalized question: {row['id']} and "
                f"{normalized_questions[normalized]}"
            )
        normalized_questions[normalized] = row["id"]

    for row in pilot:
        if row["task_type"] == "no_answer":
            if row.get("qrels"):
                errors.append(f"{row['id']}: no-answer row has qrels")
            if row.get("evidence"):
                errors.append(f"{row['id']}: no-answer row has evidence")
            if not row.get("should_abstain"):
                errors.append(f"{row['id']}: no-answer row is not marked abstain")
            continue

        if not row.get("qrels"):
            errors.append(f"{row['id']}: answerable row lacks qrels")
        if not row.get("evidence"):
            errors.append(f"{row['id']}: answerable row lacks evidence")
        for evidence in row.get("evidence", []):
            index_version = row["index_version"]
            chunk_ids = evidence.get("chunk_ids_by_index", {}).get(
                index_version,
                [],
            )
            if not chunk_ids:
                errors.append(f"{row['id']}: evidence has no current chunk mapping")
                continue
            mapped_text = ""
            for chunk_id in chunk_ids:
                chunk = chunk_by_id.get(chunk_id)
                if chunk is None:
                    errors.append(f"{row['id']}: unknown chunk {chunk_id}")
                    continue
                if chunk["pdf_page"] != evidence["pdf_page"]:
                    errors.append(
                        f"{row['id']}: chunk {chunk_id} page mismatch"
                    )
                mapped_text += "\n" + chunk_text[chunk_id]
            for quote in evidence["evidence_text"].splitlines():
                if normalize(quote) and normalize(quote) not in normalize(mapped_text):
                    errors.append(
                        f"{row['id']}: evidence quote not found in mapped chunks: "
                        f"{quote}"
                    )

    for variant in variants:
        source = seed_by_id.get(variant["variant_of"])
        if source is None:
            errors.append(f"{variant['id']}: unknown source seed")
            continue
        if variant["split"] != source["split"]:
            errors.append(f"{variant['id']}: variant/source split mismatch")
        if variant["question"] == source["question"]:
            errors.append(f"{variant['id']}: variant duplicates source question")
        if not any(
            marker in variant["question"] for marker in COLLOQUIAL_MARKERS
        ):
            errors.append(f"{variant['id']}: variant lacks colloquial marker")
        similarity = SequenceMatcher(
            None,
            normalize(source["question"]),
            normalize(variant["question"]),
            autojunk=False,
        ).ratio()
        if similarity >= 0.85:
            errors.append(
                f"{variant['id']}: variant is too similar to source "
                f"({similarity:.4f})"
            )

    for row in all_rows:
        question_norm = normalize(row["question"])
        answer_norm = normalize(row.get("gold_answer", ""))
        if answer_norm and answer_norm in question_norm:
            errors.append(f"{row['id']}: answer text appears in question")

    similar_pairs = []
    for left_index in range(len(all_rows)):
        for right_index in range(left_index + 1, len(all_rows)):
            left = all_rows[left_index]
            right = all_rows[right_index]
            ratio = SequenceMatcher(
                None,
                normalize(left["question"]),
                normalize(right["question"]),
                autojunk=False,
            ).ratio()
            if ratio >= 0.9:
                similar_pairs.append(
                    {
                        "left": left["id"],
                        "right": right["id"],
                        "similarity": round(ratio, 4),
                    }
                )
    if similar_pairs:
        warnings.append(f"{len(similar_pairs)} highly similar question pairs")

    answerable = [
        row for row in pilot if row["task_type"] != "no_answer"
    ]
    blank = [row for row in pilot if row["task_type"] == "no_answer"]
    audit = {
        "pilot_count": len(pilot),
        "variant_count": len(variants),
        "answerable_count": len(answerable),
        "blank_count": len(blank),
        "task_types": dict(
            sorted(Counter(row["task_type"] for row in pilot).items())
        ),
        "difficulty": dict(
            sorted(Counter(row["difficulty"] for row in pilot).items())
        ),
        "chapters": dict(
            sorted(Counter(row["chapter"] for row in pilot).items())
        ),
        "splits": dict(sorted(Counter(row["split"] for row in pilot).items())),
        "variant_sources": dict(
            sorted(Counter(row["variant_of"] for row in variants).items())
        ),
        "similar_pairs": similar_pairs,
        "errors": errors,
        "warnings": warnings,
        "valid": not errors,
        "pilot_sha256": sha256_text(
            (DATASET_DIR / "pilot_50_candidate.jsonl").read_text(
                encoding="utf-8"
            )
        ),
        "variants_sha256": sha256_text(
            (DATASET_DIR / "pilot_variants_10_candidate.jsonl").read_text(
                encoding="utf-8"
            )
        ),
        "review_status": "pending_human_review",
    }
    (DATASET_DIR / "pilot_50_audit.json").write_text(
        json.dumps(audit, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    lines = [
        "# 50 题试点人工审核清单",
        "",
        "自动审计状态：**PASS**" if audit["valid"] else "自动审计状态：**FAIL**",
        "",
        "试点为 dev/adversarial 数据，不占用正式 test 集。",
        "",
    ]
    for row in pilot:
        lines.extend(
            [
                f"## {row['id']} · {row['chapter']} · "
                f"{row['difficulty']} · {row['task_type']}",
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
    lines.append("# 10 个口语变体")
    lines.append("")
    for row in variants:
        lines.extend(
            [
                f"## {row['id']} · 来源 {row['variant_of']}",
                "",
                f"**问题**：{row['question']}",
                "",
                f"**标准答案**：{row['gold_answer']}",
                "",
            ]
        )
    (DATASET_DIR / "pilot_50_review.md").write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )

    dataset = json.loads(
        (DATASET_DIR / "dataset.json").read_text(encoding="utf-8")
    )
    dataset["queries"] = "pilot_50_candidate.jsonl"
    (DATASET_DIR / "dataset.json").write_text(
        json.dumps(dataset, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    print(json.dumps(audit, ensure_ascii=False, indent=2))
    return 0 if audit["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
