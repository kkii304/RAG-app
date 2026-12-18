from __future__ import annotations

import json
import re
from difflib import SequenceMatcher
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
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
    "有没有",
)

NEW_VARIANTS = {
    "seed-05": [
        "商品的价值到底是啥？它跟使用价值、交换价值是什么关系？",
        "商品价值是啥？它跟使用价值、交换价值有啥关系？",
    ],
    "seed-06": [
        "要素、供求、效用价值论各自错在啥地方？",
        "为啥说要素、供求、效用价值论都不对？",
    ],
    "seed-07": [
        "垄断到底是啥意思？",
        "告诉我垄断是什么东西？",
    ],
    "seed-08": [
        "“两个必然”和“两个决不会”到底该咋联系起来看？",
        "为啥理解“两个必然”还得结合“两个决不会”？",
    ],
    "seed-09": [
        "共产主义社会到底有啥特征？",
        "共产主义社会最突出特点是啥？",
    ],
    "seed-10": [
        "教材有没有说中国2035年就能实现按需分配？",
        "2035年按需分配会实现吗，教材里到底咋说的？",
    ],
}


def load_jsonl(path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def normalize(text: str) -> str:
    return re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", text)


def similarity(left: str, right: str) -> float:
    return SequenceMatcher(
        None,
        normalize(left),
        normalize(right),
        autojunk=False,
    ).ratio()


def validate(question: str, source: str) -> None:
    if not any(marker in question for marker in COLLOQUIAL_MARKERS):
        raise ValueError(f"Missing colloquial marker: {question}")
    source_length = len(normalize(source))
    maximum_length = source_length if source_length >= 10 else 12
    if len(normalize(question)) > maximum_length:
        raise ValueError(f"Variant is longer than source: {question}")
    if similarity(source, question) >= 0.85:
        raise ValueError(f"Variant is too similar: {question}")


def main() -> None:
    seeds = {
        row["id"]: row
        for row in load_jsonl(DATASET_DIR / "seed_10.jsonl")
    }
    pilot_variants = load_jsonl(
        DATASET_DIR / "pilot_variants_10_candidate.jsonl"
    )
    variants: list[dict] = []
    for row in pilot_variants:
        variant = dict(row)
        variant["origin_id"] = row["id"]
        variant["id"] = f"gold-var-{len(variants) + 1:03d}"
        variant["review_status"] = "pending_human_review"
        variants.append(variant)

    for seed_id, questions in NEW_VARIANTS.items():
        seed = seeds[seed_id]
        for question in questions:
            validate(question, seed["question"])
            variant = dict(seed)
            variant["id"] = f"gold-var-{len(variants) + 1:03d}"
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
            variant["notes"] = "人工校准的正式口语变体；待审核。"
            variants.append(variant)

    if not 20 <= len(variants) <= 30:
        raise RuntimeError(f"Expected 20-30 variants, got {len(variants)}")

    (DATASET_DIR / "gold_variants_20_30_candidate.jsonl").write_text(
        "\n".join(
            json.dumps(row, ensure_ascii=False, separators=(",", ":"))
            for row in variants
        )
        + "\n",
        encoding="utf-8",
    )
    manifest = {
        "variant_count": len(variants),
        "style": "colloquial_v2",
        "per_source": {
            seed_id: sum(
                1 for row in variants if row["variant_of"] == seed_id
            )
            for seed_id in seeds
        },
        "review_status": "pending_human_review",
    }
    (DATASET_DIR / "gold_variants_20_30_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
