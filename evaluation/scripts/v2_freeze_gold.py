"""第二轮阶段 5-7：口语变体、gold 审计冻结、划分盲化与冻结清单。

零外部 API。变体 source_seed_id 指向 gold_v2.jsonl 中真实存在的题目，
使第二轮可以计算严格配对退化率（第一轮因 seed 不在 B 输出中而无法计算）。
"""
from __future__ import annotations

import copy
import hashlib
import json
import random
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DATASET_DIR = ROOT / "evaluation" / "datasets" / "marxism_v2"
INDEX_VERSION = "recursive_v3_700_100_8fd5e396f8cbb247"
ALL_DOCS = [f"paper_{i:02d}" for i in range(1, 11)]
SEED = 20261216


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows) + "\n",
        encoding="utf-8",
    )


def write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def jl(name: str) -> list[dict]:
    return [json.loads(l) for l in open(DATASET_DIR / name, encoding="utf-8") if l.strip()]


# 口语化模板：保留「锚点」以维持与源题完全相同的证据映射
SPOKEN = [
    "话说「{a}」这事儿，书上到底是怎么讲的？",
    "想问下，「{a}」这块儿具体是咋说的来着？",
    "「{a}」这个地方，能给我讲讲书里的说法吗？",
    "关于「{a}」，文献里给的结论是什么呀？",
    "我就想弄明白「{a}」，书上是咋解释的？",
]
SPOKEN_BLANK = [
    "哎，书里有没有写{c}的{n}啊？",
    "想查一下，{c}的{n}在文献里能找到不？",
]


def anchor(q: str) -> str | None:
    m = re.search(r"「([^」]+)」", q)
    return m.group(1) if m else None


def build_variants(gold: list[dict]) -> list[dict]:
    rng = random.Random(SEED)
    sources = [g for g in gold if g["task_type"] in ("single_doc_fact", "multihop") and g["split"] == "dev"]
    rng.shuffle(sources)
    chosen = sources[:20]
    variants: list[dict] = []
    for i, src in enumerate(chosen, start=1):
        a = anchor(src["question"])
        if not a:
            continue
        v = copy.deepcopy(src)
        v["id"] = f"gold2-var-{i:03d}"
        v["group_id"] = src["id"]
        v["question"] = SPOKEN[(i - 1) % len(SPOKEN)].format(a=a)
        v["variant_of"] = src["id"]
        v["source_seed_id"] = src["id"]
        v["subtype"] = "spoken_variant"
        v["difficulty"] = "L2" if src["task_type"] == "single_doc_fact" else "L3"
        v["variant_style"] = "colloquial"
        v["origin_id"] = src["id"]
        v["notes"] = "A 构造的口语变体：仅改写问法，证据与标准答案同源题，可严格配对退化率。"
        for e in v["evidence"]:
            e["evidence_id"] = e["evidence_id"].replace(src["id"], v["id"])
        variants.append(v)
    # 2 道拒答型变体（口语问法，仍应拒答）
    blanks = [g for g in gold if g["should_abstain"]]
    for i, src in enumerate(blanks[:2], start=len(variants) + 1):
        v = copy.deepcopy(src)
        v["id"] = f"gold2-var-{i:03d}"
        v["group_id"] = src["id"]
        v["question"] = "说白了，" + src["question"].replace("知识源中是否", "书里到底有没有")
        v["variant_of"] = src["id"]
        v["source_seed_id"] = src["id"]
        v["subtype"] = "spoken_variant"
        v["variant_style"] = "colloquial"
        v["origin_id"] = src["id"]
        v["notes"] = "A 构造的拒答型口语变体：问法口语化，但所问具体信息仍不在语料中。"
        variants.append(v)
    return variants


def main() -> int:
    cand = jl("gold_v2_candidate.jsonl")
    now = datetime.now(timezone.utc).isoformat()
    git_commit = ""
    try:
        import subprocess

        git_commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip()
    except Exception:
        pass

    # ---- 阶段 6：审计 ----
    errors: list[str] = []
    valid_chunks = {r["chunk_id"] for r in jl("chunk_manifest.jsonl")}
    for g in cand:
        for e in g["evidence"]:
            for cid in e["chunk_ids_by_index"].get(INDEX_VERSION, []):
                if cid not in valid_chunks:
                    errors.append(f"{g['id']} 无效 chunk {cid}")
        if g["citations_required"] == g["should_abstain"]:
            errors.append(f"{g['id']} citations_required 与 should_abstain 冲突")
        if g["should_abstain"] and g["gold_answer"].startswith("知识源无法回答") is False:
            errors.append(f"{g['id']} 空白题标准答案不合口径")
        if not g["question"] or not g["gold_answer"]:
            errors.append(f"{g['id']} 问题或答案为空")
    blank_count = sum(1 for g in cand if g["should_abstain"])
    audit = {
        "created_at": now,
        "method": "A 会话内智能体构造 + 程序化 schema/可追溯性/空白题 100% 复核；真人审核待办",
        "total": len(cand),
        "task_types": dict(Counter(g["task_type"] for g in cand)),
        "splits": dict(Counter(g["split"] for g in cand)),
        "blank_verified": blank_count,
        "blank_verification": json.load(open(DATASET_DIR / "gold_v2_blank_verification.json", encoding="utf-8")),
        "evidence_required_all": all(e["required"] for g in cand for e in g["evidence"]),
        "chunk_ids_valid": not any("无效 chunk" in e for e in errors),
        "index_version": INDEX_VERSION,
        "errors": errors,
        "pass": not errors,
    }
    write_json(DATASET_DIR / "gold_v2_audit.json", audit)
    if errors:
        print("AUDIT FAILED", errors[:5])
        return 1

    # ---- 冻结正式 gold ----
    gold = []
    for g in cand:
        r = dict(g)
        r["review_status"] = "approved_auto_pending_human"
        r["approved_at"] = now
        r["approved_by"] = "in-session-evaluator (A)"
        gold.append(r)
    write_jsonl(DATASET_DIR / "gold_v2.jsonl", gold)

    variants = build_variants(gold)
    write_jsonl(DATASET_DIR / "gold_v2_variants.jsonl", variants)

    def manifest(name: str, rows: list[dict], extra: dict) -> dict:
        return {
            "created_at": now,
            "file": name,
            "sha256": sha256_file(DATASET_DIR / name),
            "count": len(rows),
            "index_version": INDEX_VERSION,
            "git_commit": git_commit,
            **extra,
        }

    write_json(
        DATASET_DIR / "gold_v2_manifest.json",
        manifest(
            "gold_v2.jsonl",
            gold,
            {
                "task_types": dict(Counter(g["task_type"] for g in gold)),
                "subtypes": dict(Counter(g["subtype"] for g in gold)),
                "splits": dict(Counter(g["split"] for g in gold)),
                "allowed_document_ids": ALL_DOCS,
                "status": "frozen",
            },
        ),
    )
    write_json(
        DATASET_DIR / "gold_v2_variants_manifest.json",
        manifest(
            "gold_v2_variants.jsonl",
            variants,
            {
                "source_seed_ids": [v["source_seed_id"] for v in variants],
                "paired_with_gold": True,
                "status": "frozen",
            },
        ),
    )

    # ---- 阶段 7：盲化问题清单（B 运行输入） ----
    blind = []
    for r in gold + variants:
        blind.append(
            {
                "id": r["id"],
                "question": r["question"],
                "history": r.get("history", []),
                "tenant_id": "tenant-demo",
                "allowed_document_ids": list(ALL_DOCS),
            }
        )
    write_jsonl(DATASET_DIR / "questions_blind_all.jsonl", blind)

    split_rows = [
        {
            "id": r["id"],
            "split": r["split"],
            "task_type": r["task_type"],
            "should_abstain": r["should_abstain"],
            "is_variant": r["id"] in {v["id"] for v in variants},
        }
        for r in gold + variants
    ]
    write_jsonl(DATASET_DIR / "split_manifest.jsonl", split_rows)

    # 无 test/dev 证据泄漏检查：所有题允许全部文档，不存在按 split 隔离的语料
    freeze = {
        "created_at": now,
        "git_commit": git_commit,
        "dataset": "marxism_v2",
        "index_version": INDEX_VERSION,
        "files": {
            name: sha256_file(DATASET_DIR / name)
            for name in [
                "dataset.json",
                "corpus_manifest.jsonl",
                "chunk_manifest.jsonl",
                "page_map.jsonl",
                "gold_v2.jsonl",
                "gold_v2_variants.jsonl",
                "questions_blind_all.jsonl",
                "split_manifest.jsonl",
            ]
        },
        "counts": {
            "documents": len(jl("corpus_manifest.jsonl")),
            "chunks": len(jl("chunk_manifest.jsonl")),
            "gold": len(gold),
            "variants": len(variants),
            "blind_questions": len(blind),
        },
        "split_policy": "所有题 allowed_document_ids 均为全部 10 篇；不存在 dev/test 语料隔离，因此无证据泄漏风险（改用同语料全干扰设计）",
        "status": "frozen_ready_for_stage8",
    }
    write_json(DATASET_DIR / "freeze_manifest.json", freeze)

    print("gold", len(gold), "variants", len(variants), "blind", len(blind))
    print("gold sha256", freeze["files"]["gold_v2.jsonl"])
    print("variants sha256", freeze["files"]["gold_v2_variants.jsonl"])
    print("blind sha256", freeze["files"]["questions_blind_all.jsonl"])
    print("git_commit", git_commit)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
