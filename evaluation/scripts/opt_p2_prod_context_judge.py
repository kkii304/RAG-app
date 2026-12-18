"""P2 步骤 1 判定：读取会话内逐点盲判（judgments.json），计算 A/B 两臂指标与验收。

judgments.json 结构：
{
  "gold3-s001": {"R1": ["hit", "partial", "hit"], "R2": ["hit", "hit", "hit"]},
  ... 可选 "R1_refusal": true / "R2_refusal": true
}
覆盖率为逐要点得分均值（hit=1, partial=0.5, miss=0）；
verdict：refusal；>=0.85 correct；>=0.5 partially_correct；否则 incorrect（rubric_v3）。
空白题拒答用与 P1-4 相同的关键词判定（两臂同口径），并输出逐题明细供复核。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "evaluation/results/opt_p2_prod_context"
SCORE = {"hit": 1.0, "partial": 0.5, "miss": 0.0}
REFUSAL_KEYS = ("无法回答", "依据不足", "知识源无法回答", "没有给出", "未出现", "找不到")


def verdict(cov: float, refusal: bool = False) -> str:
    if refusal:
        return "refusal"
    if cov >= 0.85:
        return "correct"
    if cov >= 0.5:
        return "partially_correct"
    return "incorrect"


def load_outputs(path: Path) -> dict[str, dict]:
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    return {r["id"]: r for r in rows}


def group_stats(rows: list[dict], arm: str) -> dict:
    n = len(rows)
    c = sum(1 for r in rows if r[arm]["verdict"] == "correct")
    p = sum(1 for r in rows if r[arm]["verdict"] == "partially_correct")
    rf = sum(1 for r in rows if r[arm]["verdict"] == "refusal")
    return {
        "n": n,
        "correct": c,
        "partially_correct": p,
        "refusal": rf,
        "strict_correct_rate": round(c / n, 4) if n else 0.0,
        "mean_coverage": round(sum(r[arm]["coverage"] for r in rows) / n, 4) if n else 0.0,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--subdir", default="", help="results subdirectory under OUT")
    ap.add_argument("--out-name", default="screen_results.json")
    args = ap.parse_args()
    out_dir = OUT / args.subdir if args.subdir else OUT
    packet = {it["id"]: it for it in json.load(open(out_dir / "blind_packet.json", encoding="utf-8"))}
    judgments_path = out_dir / "judgments.json"
    parts_dir = out_dir / "judgments_parts"
    if not judgments_path.exists() and parts_dir.exists():
        merged = {}
        for part in sorted(parts_dir.glob("judgment*.json")):
            merged.update(json.load(open(part, encoding="utf-8")))
        judgments_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
        print("merged judgment parts", len(merged), "->", judgments_path, flush=True)
    judgments = json.load(open(judgments_path, encoding="utf-8"))
    outs_a = load_outputs(out_dir / "arm_A_12000" / "outputs_A.jsonl")
    outs_b = load_outputs(out_dir / "arm_B_32000" / "outputs_B.jsonl")

    rows = []
    for qid, jd in judgments.items():
        it = packet[qid]
        rec = {"id": qid, "task_type": it["task_type"]}
        for rtag in ("R1", "R2"):
            arm = it[f"{rtag.lower()}_label"]
            pts = jd[rtag]
            cov = sum(SCORE[p] for p in pts) / len(pts)
            rec[arm] = {
                "coverage": round(cov, 4),
                "verdict": verdict(cov, bool(jd.get(f"{rtag}_refusal", False))),
                "points": pts,
            }
        rows.append(rec)

    # 校验：盲评包里的可答题全部判定
    missing = [qid for qid in packet if qid not in judgments]
    assert not missing, f"missing judgments: {missing}"

    multi = [r for r in rows if r["task_type"] == "multihop"]
    single = [r for r in rows if r["task_type"] == "single_doc_fact"]
    groups = {
        "all_problem": {arm: group_stats(rows, arm) for arm in ("A", "B")},
        "multihop": {arm: group_stats(multi, arm) for arm in ("A", "B")},
        "single_doc": {arm: group_stats(single, arm) for arm in ("A", "B")},
    }

    blank = {}
    for arm, outs in (("A", outs_a), ("B", outs_b)):
        blank_ids = [qid for qid, r in outs.items() if r["task_type"] == "no_answer"]
        detail = []
        correct = 0
        for qid in blank_ids:
            ans = outs[qid]["answer"]
            hit = [k for k in REFUSAL_KEYS if k in ans]
            ok = bool(hit)
            correct += int(ok)
            detail.append({
                "id": qid,
                "correct_refusal": ok,
                "matched": hit,
                "answer_head": ans[:120],
            })
        blank[arm] = {
            "n": len(blank_ids),
            "correct_refusal": correct,
            "rate": round(correct / len(blank_ids), 4) if blank_ids else 0.0,
            "detail": detail,
        }

    g = groups
    v = {
        "all_problem_strict_correct_up": (
            g["all_problem"]["B"]["strict_correct_rate"] > g["all_problem"]["A"]["strict_correct_rate"]),
        "multihop_strict_correct_up": (
            g["multihop"]["B"]["strict_correct_rate"] > g["multihop"]["A"]["strict_correct_rate"]),
        "multihop_mean_cov_up": (
            g["multihop"]["B"]["mean_coverage"] > g["multihop"]["A"]["mean_coverage"]),
        "single_doc_no_regression": (
            g["single_doc"]["B"]["mean_coverage"] >= g["single_doc"]["A"]["mean_coverage"]),
        "blank_refusal_rate_ok": (
            blank["B"]["rate"] >= 0.98 and blank["A"]["rate"] >= 0.98),
    }
    v["passed"] = all(v.values())

    paired = {
        "B_only_correct": [r["id"] for r in rows
                           if r["B"]["verdict"] == "correct" and r["A"]["verdict"] != "correct"],
        "A_only_correct": [r["id"] for r in rows
                           if r["A"]["verdict"] == "correct" and r["B"]["verdict"] != "correct"],
    }

    arm_meta = {}
    for arm, dname in (("A", "arm_A_12000"), ("B", "arm_B_32000")):
        p = out_dir / dname / f"meta_{arm}.json"
        arm_meta[arm] = json.load(open(p, encoding="utf-8")) if p.exists() else {}
    finish_counts = {}
    for arm, outs in (("A", outs_a), ("B", outs_b)):
        counts: dict[str, int] = {}
        for r in outs.values():
            key = r.get("finish_reason") or "unknown"
            counts[key] = counts.get(key, 0) + 1
        finish_counts[arm] = counts

    out = {
        "meta": {
            "note": "P2 步骤1 送模上下文预算 A/B（12000 vs 32000）：冻结检索 + 真实 build_llm_context + 生产 SYSTEM_PROMPT/消息格式",
            "method": "R1/R2 随机隐藏版本后按 rubric_v3 逐要点盲判；空白题按关键词机械判定拒答",
            "budget": {a: arm_meta[a].get("budget") for a in ("A", "B")},
            "max_tokens": {a: arm_meta[a].get("max_tokens") for a in ("A", "B")},
            "temperature": {a: arm_meta[a].get("temperature") for a in ("A", "B")},
            "finish_reason_counts": finish_counts,
        },
        "per_question": rows,
        "groups": groups,
        "blank_refusal": blank,
        "paired": paired,
        "verdict": v,
    }
    (out_dir / args.out_name).write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    for name in ("all_problem", "multihop", "single_doc"):
        print(name, "A", g[name]["A"], flush=True)
        print(name, "B", g[name]["B"], flush=True)
    print("blank A", {k: blank["A"][k] for k in ("n", "correct_refusal", "rate")}, flush=True)
    print("blank B", {k: blank["B"][k] for k in ("n", "correct_refusal", "rate")}, flush=True)
    print("paired", paired, flush=True)
    print("verdict", v, flush=True)


if __name__ == "__main__":
    main()
