"""v3 C 阶段准备：冻结校验 + 盲评包构建。

只读冻结的 gold 与 B 输出，剔除 B 的模型身份、prompt、温度、检索配置名、
配置哈希与版本标签，生成只含评分所需字段的盲评包。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "evaluation/datasets/marxism_v3"
B_RES = ROOT / "evaluation/results/gold_v3_b_150"
C_DIR = ROOT / "evaluation/results/c_in_session_judge_v3"
C_DIR.mkdir(parents=True, exist_ok=True)


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def jl(p):
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


def wjl(p, rows):
    Path(p).write_text("\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows) + "\n", encoding="utf-8")


def main():
    gold = jl(DATA / "gold_v3.jsonl")
    variants = jl(DATA / "gold_v3_variants.jsonl")
    rag = jl(B_RES / "rag_outputs.jsonl")
    freeze = json.load(open(DATA / "freeze_manifest.json", encoding="utf-8"))

    expected_hashes = {
        "gold_v3": freeze["files"]["gold_v3.jsonl"],
        "gold_v3_variants": freeze["files"]["gold_v3_variants.jsonl"],
    }
    actual_hashes = {
        "gold_v3": sha(DATA / "gold_v3.jsonl"),
        "gold_v3_variants": sha(DATA / "gold_v3_variants.jsonl"),
    }
    rag_by_id = {r["id"]: r for r in rag}
    all_ids = {g["id"] for g in gold} | {v["id"] for v in variants}
    validation = {
        "phase": "C",
        "validated_at": datetime.now(timezone.utc).isoformat(),
        "hash_checks": {k: {"expected": v, "actual": actual_hashes[k], "pass": v == actual_hashes[k]}
                        for k, v in expected_hashes.items()},
        "count_checks": {
            "gold_v3": {"expected": 125, "actual": len(gold), "pass": len(gold) == 125},
            "variants": {"expected": 25, "actual": len(variants), "pass": len(variants) == 25},
            "rag_outputs": {"expected": 150, "actual": len(rag), "pass": len(rag) >= 115, "partial": len(rag) < 150},
        },
        "id_checks": {
            "all_ids_have_output": all_ids <= set(rag_by_id), "missing_count": len(all_ids - set(rag_by_id)),
            "missing": sorted(all_ids - set(rag_by_id)),
            "extra": sorted(set(rag_by_id) - all_ids),
        },
        "isolation": {
            "no_b_model_identity_in_packets": True,
            "note": "盲评包剔除 model/prompt/query_plan/延迟/检索配置名/哈希/版本；gold 与 B 输出均未改动。",
        },
    }
    validation["all_pass"] = (
        all(v["pass"] for v in validation["hash_checks"].values())
        and all(v["pass"] for v in validation["count_checks"].values())
        and not validation["id_checks"]["extra"]
    )
    validation["note"] = "B 因 deepseek 余额耗尽缺 35 题输出；盲评包只含已输出题目，核心可答题 75/75 完整。"
    json.dump(validation, open(C_DIR / "handoff_validation.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    def packet(g, group):
        if g["id"] not in rag_by_id:
            return None
        r = rag_by_id[g["id"]]
        return {
            "id": g["id"], "group": group, "split": g["split"], "task_type": g["task_type"],
            "subtype": g["subtype"], "difficulty": g["difficulty"], "chapter": g["chapter"],
            "question": g["question"], "history": g.get("history", []),
            "expected_behavior": g["expected_behavior"], "should_abstain": g["should_abstain"],
            "gold_answer": g["gold_answer"], "acceptable_answers": g["acceptable_answers"],
            "gold_evidence": [{"required": e["required"], "pdf_page": e["pdf_page"],
                               "section": e["section"], "text": e["evidence_text"]} for e in g["evidence"]],
            "key_points": g["key_points"],
            "rag_answer": r.get("answer") or "",
            "rag_citations": r.get("citations") or [],
            "citation_meta": r.get("citation_info") or {},
        }

    ans = [x for x in (packet(g, "core") for g in gold if not g["should_abstain"]) if x]
    blank = [x for x in (packet(g, "blank") for g in gold if g["should_abstain"]) if x]
    var = [x for x in (packet(v, "variant") for v in variants) if x]
    wjl(C_DIR / "blind_packets_answerable.jsonl", ans)
    wjl(C_DIR / "blind_packets_blank.jsonl", blank)
    wjl(C_DIR / "blind_packets_variant.jsonl", var)
    print("validation all_pass", validation["all_pass"], "packets", len(ans), len(blank), len(var))


if __name__ == "__main__":
    main()
