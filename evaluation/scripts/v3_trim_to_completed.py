"""v3 收尾：用户决定丢弃未跑完的 35 题，题库裁剪为 B 已产出结果的 115 题。

从 gold_v3 / variants / questions_blind_all 中去掉无 B 输出的题目，
更新冻结哈希与审计；不改动任何 rag_outputs 或已冻结的判定依据。
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DS = ROOT / "evaluation/datasets/marxism_v3"
B = ROOT / "evaluation/results/gold_v3_b_150"


def jl(p):
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


def wj(p, rows):
    p.write_text("\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows) + "\n", encoding="utf-8")


def main():
    done = {r["id"] for r in jl(B / "rag_outputs.jsonl")}
    gold = [g for g in jl(DS / "gold_v3.jsonl") if g["id"] in done]
    variants = [v for v in jl(DS / "gold_v3_variants.jsonl") if v["id"] in done]
    removed = (125 - len(gold), 25 - len(variants))

    wj(DS / "gold_v3.jsonl", gold)
    wj(DS / "gold_v3_variants.jsonl", variants)
    wj(DS / "questions_blind_all.jsonl", [
        {"id": g["id"], "question": g["question"], "history": [], "tenant_id": "tenant-demo",
         "allowed_document_ids": g["allowed_document_ids"]} for g in gold + variants
    ])

    def sha(p):
        return hashlib.sha256(p.read_bytes()).hexdigest()

    freeze = json.load(open(DS / "freeze_manifest.json", encoding="utf-8"))
    for fn in ["gold_v3.jsonl", "gold_v3_variants.jsonl", "questions_blind_all.jsonl"]:
        freeze["files"][fn] = sha(DS / fn)
    freeze["question_count"] = len(gold)
    freeze["variant_count"] = len(variants)
    freeze["trimmed_at"] = datetime.now(timezone.utc).isoformat()
    freeze["note"] = (f"用户决定丢弃未跑完的 {removed[0] + removed[1]} 题；题库裁剪为 B 已产出的 "
                      f"{len(gold)} 核心 + {len(variants)} 变体 = {len(gold) + len(variants)} 题。")
    (DS / "freeze_manifest.json").write_text(json.dumps(freeze, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    audit = json.load(open(DS / "gold_v3_audit.json", encoding="utf-8"))
    audit.update({
        "question_count": len(gold), "variant_count": len(variants),
        "single_doc": sum(1 for g in gold if g["task_type"] == "single_doc_fact"),
        "multihop": sum(1 for g in gold if g["task_type"] == "multihop"),
        "no_answer": sum(1 for g in gold if g["task_type"] == "no_answer"),
        "split": dict(Counter(g["split"] for g in gold + variants)),
        "removed_core": removed[0], "removed_variants": removed[1],
        "note": "基于 B 已完成输出裁剪；未跑完题目不纳入评测与报告。",
    })
    (DS / "gold_v3_audit.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("kept", len(gold), "+", len(variants), "=", len(gold) + len(variants), "removed", removed)
    print("types", Counter(g["task_type"] for g in gold), "split", dict(Counter(g["split"] for g in gold + variants)))


if __name__ == "__main__":
    main()
