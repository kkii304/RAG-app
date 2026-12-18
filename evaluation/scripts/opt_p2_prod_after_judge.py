"""P2 步骤 3 判定：before（冻结 v3 B）vs after（当前生产配置），同一 rubric_v3 逐点盲判。

judgments.json 结构：
{
  "gold3-s001": {"R1": ["hit", "partial", "hit"], "R2": ["hit", "hit", "hit"]},
  ... 可选 "R1_refusal": true / "R2_refusal": true
}
覆盖率 = 逐要点均值（hit=1, partial=0.5, miss=0）；
verdict：refusal；>=0.85 correct；>=0.5 partially_correct；否则 incorrect（rubric_v3）。
空白题 50 拒答用与 P1-4/P2 相同的关键词判定（两侧同口径）。

注意：before 侧是「同协议重新盲判」的冻结 v3 B 答案，其数值可能与已发布的 v3 语义判定
（核心 0.64 / 空白 0.98 / 变体 0.72）不同；前后对比以本脚本同协议结果为准，
已发布 v3 数值仅作参考口径写入 meta。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "evaluation/datasets/marxism_v3"
RUN = ROOT / "evaluation/results/gold_v3_b_150"
OUT = ROOT / "evaluation/results/opt_p2_prod_after"
SCORE = {"hit": 1.0, "partial": 0.5, "miss": 0.0}
REFUSAL_KEYS = ("无法回答", "依据不足", "知识源无法回答", "没有给出", "未出现", "找不到")
SIDES = ("before", "after")


def verdict(cov: float, refusal: bool = False) -> str:
    if refusal:
        return "refusal"
    if cov >= 0.85:
        return "correct"
    if cov >= 0.5:
        return "partially_correct"
    return "incorrect"


def load_jsonl(path: Path) -> dict[str, dict]:
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    return {r["id"]: r for r in rows}


def group_stats(rows: list[dict], side: str) -> dict:
    n = len(rows)
    c = sum(1 for r in rows if r[side]["verdict"] == "correct")
    p = sum(1 for r in rows if r[side]["verdict"] == "partially_correct")
    rf = sum(1 for r in rows if r[side]["verdict"] == "refusal")
    return {
        "n": n,
        "correct": c,
        "partially_correct": p,
        "refusal": rf,
        "strict_correct_rate": round(c / n, 4) if n else 0.0,
        "mean_coverage": round(sum(r[side]["coverage"] for r in rows) / n, 4) if n else 0.0,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-name", default="after_results.json")
    args = ap.parse_args()
    packet = {it["id"]: it for it in json.load(open(OUT / "blind_packet.json", encoding="utf-8"))}
    judgments_path = OUT / "judgments.json"
    parts_dir = OUT / "judgments_parts"
    if not judgments_path.exists() and parts_dir.exists():
        merged = {}
        for part in sorted(parts_dir.glob("judgment*.json")):
            merged.update(json.load(open(part, encoding="utf-8")))
        judgments_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
        print("merged judgment parts", len(merged), "->", judgments_path, flush=True)
    judgments = json.load(open(judgments_path, encoding="utf-8"))
    before = load_jsonl(RUN / "rag_outputs.jsonl")
    after = load_jsonl(OUT / "arm_after" / "outputs_after.jsonl")

    rows = []
    for qid, jd in judgments.items():
        it = packet[qid]
        rec = {"id": qid, "group": it["group"], "task_type": it["task_type"], "split": it["split"]}
        for rtag in ("R1", "R2"):
            side = it[f"{rtag.lower()}_label"]
            pts = jd[rtag]
            assert len(pts) == len(it["key_points"]), (qid, rtag, len(pts), len(it["key_points"]))
            cov = sum(SCORE[p] for p in pts) / len(pts)
            rec[side] = {
                "coverage": round(cov, 4),
                "verdict": verdict(cov, bool(jd.get(f"{rtag}_refusal", False))),
                "points": pts,
            }
        rows.append(rec)

    missing = [qid for qid in packet if qid not in judgments]
    assert not missing, f"missing judgments: {missing}"

    core = [r for r in rows if r["group"] == "core"]
    multi = [r for r in core if r["task_type"] == "multihop"]
    single = [r for r in core if r["task_type"] == "single_doc_fact"]
    variant = [r for r in rows if r["group"] == "variant"]
    groups = {
        "core_all": {s: group_stats(core, s) for s in SIDES},
        "multihop": {s: group_stats(multi, s) for s in SIDES},
        "single_doc": {s: group_stats(single, s) for s in SIDES},
        "variant": {s: group_stats(variant, s) for s in SIDES},
        "all_answerable": {s: group_stats(rows, s) for s in SIDES},
    }

    gold = {}
    for name in ("gold_v3.jsonl", "gold_v3_variants.jsonl"):
        for line in (DATA / name).read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                gold[row["id"]] = row
    blank_ids = [qid for qid, g in gold.items() if g.get("task_type") == "no_answer"]
    assert len(blank_ids) == 50, len(blank_ids)
    blank = {}
    for side, outs in (("before", before), ("after", after)):
        assert all(qid in outs for qid in blank_ids), f"{side} missing blank outputs"
        detail = []
        correct = 0
        for qid in blank_ids:
            ans = outs[qid]["answer"]
            hit = [k for k in REFUSAL_KEYS if k in ans]
            ok = bool(hit)
            correct += int(ok)
            detail.append({"id": qid, "correct_refusal": ok, "matched": hit, "answer_head": ans[:120]})
        blank[side] = {
            "n": len(blank_ids),
            "correct_refusal": correct,
            "rate": round(correct / len(blank_ids), 4) if blank_ids else 0.0,
            "detail": detail,
        }

    g = groups
    v = {
        "core_strict_correct_up": g["core_all"]["after"]["strict_correct_rate"] > g["core_all"]["before"]["strict_correct_rate"],
        "multihop_strict_correct_up": g["multihop"]["after"]["strict_correct_rate"] > g["multihop"]["before"]["strict_correct_rate"],
        "multihop_mean_cov_up": g["multihop"]["after"]["mean_coverage"] > g["multihop"]["before"]["mean_coverage"],
        "single_doc_no_regression": g["single_doc"]["after"]["mean_coverage"] >= g["single_doc"]["before"]["mean_coverage"],
        "variant_no_regression": g["variant"]["after"]["strict_correct_rate"] >= g["variant"]["before"]["strict_correct_rate"],
        "blank_refusal_rate_ok": blank["after"]["rate"] >= 0.98,
    }
    v["passed"] = all(v.values())

    paired = {
        "after_only_correct": [r["id"] for r in rows
                               if r["after"]["verdict"] == "correct" and r["before"]["verdict"] != "correct"],
        "before_only_correct": [r["id"] for r in rows
                                if r["before"]["verdict"] == "correct" and r["after"]["verdict"] != "correct"],
    }

    finish_counts: dict[str, int] = {}
    for r in after.values():
        key = r.get("finish_reason") or "unknown"
        finish_counts[key] = finish_counts.get(key, 0) + 1
    meta_after = json.load(open(OUT / "arm_after" / "meta_after.json", encoding="utf-8"))

    out = {
        "meta": {
            "note": "P2 步骤3 产品级前后对比：before=冻结 v3 B（评测提示词/temp0/mt900/预算12000/PRF开），after=当前生产（no_prf 重放/32000/生产提示词/temp0.1/mt2000）；多变量合并对比，不做单变量归因",
            "method": "R1/R2 随机隐藏版本后按 rubric_v3 逐要点盲判（同一协议重判 before）；空白题按关键词机械判定拒答",
            "published_v3_reference": {"core_correct_rate": 0.64, "blank_correct_refusal": 0.98, "variant_correct_rate": 0.72,
                                       "note": "v3 语义判定口径，仅作参照；本表 before 为同协议重判值"},
            "after_config": {k: meta_after.get(k) for k in ("budget", "max_tokens", "temperature", "prompt_sha256", "query_prf_enabled", "retrieval")},
            "after_finish_reason_counts": finish_counts,
        },
        "per_question": rows,
        "groups": groups,
        "blank_refusal": blank,
        "paired": paired,
        "verdict": v,
    }
    (OUT / args.out_name).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    for name in ("core_all", "multihop", "single_doc", "variant", "all_answerable"):
        print(name, "before", g[name]["before"], flush=True)
        print(name, "after ", g[name]["after"], flush=True)
    for side in SIDES:
        print("blank", side, {k: blank[side][k] for k in ("n", "correct_refusal", "rate")}, flush=True)
    print("paired", paired, flush=True)
    print("verdict", v, flush=True)


if __name__ == "__main__":
    main()