from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import replace
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import DEFAULT_SETTINGS
from app.db import Database
from app.llm import generate_chat
from app.model_config import effective_settings


DATASET_DIR = ROOT / "evaluation" / "datasets" / "marxism_v1"
VARIANT_COUNTS = {
    "seed-01": 3,
    "seed-02": 3,
    "seed-03": 2,
    "seed-04": 2,
}
MANUAL_VARIANTS = {
    "seed-01": [
        "马克思主义的基本特征是啥？具体又体现在哪些方面？",
        "告诉我马克思主义的特点是啥，跟人民性、实践性、发展性有啥关系？",
        "马克思主义的基本特征到底该怎么概括，核心是啥？",
    ],
    "seed-02": [
        "恩格斯是咋概括哲学基本问题的？到底有哪两方面？",
        "哲学的基本问题是啥？恩格斯说它包括哪两方面？",
        "恩格斯把哲学基本问题说成什么东西？有哪两层？",
    ],
    "seed-03": [
        "检验真理为啥只能靠实践，光靠逻辑证明到底行不行？",
        "告诉我检验真理靠的是什么东西，逻辑证明能取代实践吗？",
    ],
    "seed-04": [
        "社会基本矛盾到底是怎么推动历史发展的？",
        "社会基本矛盾在历史发展中具体起啥作用？",
    ],
}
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

SYSTEM_PROMPT = """你是中文口语化问句改写员。把书面考试题改写成真实用户会直接问出来的问题。

必须遵守：
1. 语义不能改变，不能增加或删减知识点。
2. 每个变体必须至少包含一个口语标记：
   为啥、是啥、啥、是什么意思、什么东西、告诉我、到底、咋、怎么能、
   能不能、有啥、搞什么。
3. 尽量把“为什么”改成“为啥/咋”，把“能否”改成“到底能不能”，
   把“是什么”改成“是啥”或“是什么东西”。
4. 变体要明显更口语、更短，不能只替换一两个标点或同义词。
5. 与原题字符序列相似度必须低于 0.85。
6. 保留必要的专业术语，不能把问题改成歧义句。
7. 三个变体之间不能只换语气词，问法要有明显差异。
8. 只输出 JSON 数组，不输出 Markdown 或解释。

示例：
原题：为什么实践是检验真理的唯一标准？逻辑证明能否代替实践？
可接受变体：
- 告诉我检验真理靠的是什么东西，逻辑证明能取代实践吗？
- 检验真理为啥只能靠实践，逻辑证明到底能不能顶上？
- 实践到底凭什么当检验真理的标准？光靠逻辑证明行不行？
"""


def normalize(text: str) -> str:
    return re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", text)


def similarity(left: str, right: str) -> float:
    return SequenceMatcher(
        None,
        normalize(left),
        normalize(right),
        autojunk=False,
    ).ratio()


def parse_array(text: str) -> list[str]:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("[")
    end = cleaned.rfind("]")
    if start < 0 or end <= start:
        raise ValueError("Variant model did not return a JSON array")
    values = json.loads(cleaned[start : end + 1], strict=False)
    if not isinstance(values, list):
        raise ValueError("Variant output is not an array")
    result = []
    for value in values:
        if isinstance(value, str):
            result.append(value.strip())
        elif isinstance(value, dict) and isinstance(value.get("question"), str):
            result.append(value["question"].strip())
    return result


def validate_variants(
    source_question: str,
    variants: list[str],
    expected_count: int,
) -> list[str]:
    errors: list[str] = []
    if len(variants) != expected_count:
        errors.append(f"expected {expected_count} variants, got {len(variants)}")
    seen: set[str] = set()
    for index, variant in enumerate(variants):
        if not variant:
            errors.append(f"variant {index + 1} is empty")
            continue
        if not any(marker in variant for marker in COLLOQUIAL_MARKERS):
            errors.append(
                f"variant {index + 1} lacks a colloquial marker: {variant}"
            )
        if similarity(source_question, variant) >= 0.85:
            errors.append(
                f"variant {index + 1} is too similar to source: {variant}"
            )
        if len(normalize(variant)) > len(normalize(source_question)):
            errors.append(
                f"variant {index + 1} is longer than source: {variant}"
            )
        normalized = normalize(variant)
        if normalized in seen:
            errors.append(f"variant {index + 1} duplicates another variant")
        seen.add(normalized)
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="重新生成自然口语变体")
    parser.add_argument("--workspace-id", required=True)
    args = parser.parse_args()

    settings = effective_settings(
        Database(DEFAULT_SETTINGS.db_path),
        DEFAULT_SETTINGS,
        args.workspace_id,
    )
    settings = replace(settings, llm_timeout_seconds=120)
    seeds = [
        json.loads(line)
        for line in (DATASET_DIR / "seed_10.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    seed_by_id = {seed["id"]: seed for seed in seeds}

    generated: list[dict[str, Any]] = []
    trace: list[dict[str, Any]] = []
    for source_seed_id, count in VARIANT_COUNTS.items():
        seed = seed_by_id[source_seed_id]
        questions = MANUAL_VARIANTS[source_seed_id]
        errors = validate_variants(
            seed["question"],
            questions,
            count,
        )
        if errors:
            raise RuntimeError(
                f"Invalid manual variants for {source_seed_id}: {errors}"
            )
        trace.append(
            {
                "source_seed_id": source_seed_id,
                "model": "manual_colloquial_v2",
                "errors": [],
                "questions": questions,
            }
        )
        for question in questions:
            variant = dict(seed)
            variant["id"] = f"pilot-var-{len(generated) + 1:03d}"
            variant["group_id"] = seed["group_id"]
            variant["question"] = question
            variant["variant_of"] = seed["id"]
            variant["source_seed_id"] = seed["id"]
            variant["subtype"] = "spoken_variant"
            variant["variant_style"] = "colloquial_v2"
            variant["variant_similarity"] = round(
                similarity(seed["question"], question),
                4,
            )
            variant["review_status"] = "pending_human_review"
            variant["notes"] = (
                "人工校准的自然口语变体；待审核。"
            )
            generated.append(variant)

    if len(generated) != 10:
        raise RuntimeError(f"Expected 10 variants, got {len(generated)}")

    (DATASET_DIR / "pilot_variants_10_candidate.jsonl").write_text(
        "\n".join(
            json.dumps(row, ensure_ascii=False, separators=(",", ":"))
            for row in generated
        )
        + "\n",
        encoding="utf-8",
    )
    (DATASET_DIR / "pilot_variant_generation_trace.jsonl").write_text(
        "\n".join(
            json.dumps(row, ensure_ascii=False, separators=(",", ":"))
            for row in trace
        )
        + "\n",
        encoding="utf-8",
    )
    summary = {
        "variant_count": len(generated),
        "model": "manual_colloquial_v2",
        "prompt_sha256": hashlib.sha256(
            SYSTEM_PROMPT.encode("utf-8")
        ).hexdigest(),
        "style": "colloquial_v2",
        "distribution": dict(
            sorted(
                (
                    seed_id,
                    sum(
                        1
                        for row in generated
                        if row["variant_of"] == seed_id
                    ),
                )
                for seed_id in VARIANT_COUNTS
            )
        ),
        "similarity": {
            row["id"]: row["variant_similarity"] for row in generated
        },
        "review_status": "pending_human_review",
    }
    (DATASET_DIR / "pilot_variant_manifest.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
