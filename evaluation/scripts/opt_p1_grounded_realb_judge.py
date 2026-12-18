"""真实 B 复核判定：会话内按 rubric_v3 要点覆盖率对 R1/R2 逐点盲判（映射回 A/B）。

与零 API 初筛同一判定标准、同一 JUDGMENTS 结构，但答案来自真实 deepseek。
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AB = ROOT / "evaluation/results/opt_p1_grounded_ab"
REAL = AB / "real_b"

# 会话内逐点判定（只读问题/要点/R1R2答案后判定，不看版本身份）
JUDGMENTS = {
    "gold3-m003": {"R1": ["hit", "partial"], "R2": ["hit", "partial"]},
    "gold3-m011": {"R1": ["partial", "miss", "miss"], "R2": ["hit", "hit", "miss"]},
    "gold3-m015": {"R1": ["hit", "miss"], "R2": ["hit", "partial"]},
    "gold3-m017": {"R1": ["partial", "hit", "hit"], "R2": ["hit", "hit", "hit"]},
    "gold3-s019": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
    "gold3-s023": {"R1": ["miss", "miss"], "R2": ["hit", "hit"], "R1_refusal": True},
    "gold3-m025": {"R1": ["partial", "hit"], "R2": ["hit", "hit"]},
    "gold3-m033": {"R1": ["hit"], "R2": ["hit"]},
    "gold3-m043": {"R1": ["hit", "miss"], "R2": ["hit", "miss"]},
    "gold3-m045": {"R1": ["miss", "miss"], "R2": ["hit", "hit"], "R1_refusal": True},
    "gold3-m047": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
    "gold3-m049": {"R1": ["partial", "hit"], "R2": ["hit", "hit"]},
}
SCORE = {"hit": 1.0, "partial": 0.5, "miss": 0.0}


def verdict(cov, refusal=False):
    if refusal:
        return "refusal"
    if cov >= 0.85:
        return "correct"
    if cov >= 0.5:
        return "partially_correct"
    return "incorrect"


def main():
    packet = {it["id"]: it for it in json.load(open(REAL / "blind_packet.json", encoding="utf-8"))}
    rows = []
    for qid, jd in JUDGMENTS.items():
        it = packet[qid]
        rec = {"id": qid, "task_type": it["task_type"]}
        for rtag in ("R1", "R2"):
            label = it[f"{rtag.lower()}_label"]
            pts = jd[rtag]
            cov = sum(SCORE[p] for p in pts) / len(pts)
            rec[label] = {"coverage": round(cov, 4),
                          "verdict": verdict(cov, jd.get(f"{rtag}_refusal", False)),
                          "points": pts}
        rows.append(rec)

    def group(rs, v):
        n = len(rs)
        c = sum(1 for r in rs if r[v]["verdict"] == "correct")
        p = sum(1 for r in rs if r[v]["verdict"] == "partially_correct")
        rf = sum(1 for r in rs if r[v]["verdict"] == "refusal")
        return {"n": n, "correct": c, "partially_correct": p, "refusal": rf,
                "strict_correct_rate": round(c / n, 4) if n else 0,
                "mean_coverage": round(sum(r[v]["coverage"] for r in rs) / n, 4) if n else 0}

    multi = [r for r in rows if r["task_type"] == "multihop"]
    single = [r for r in rows if r["task_type"] == "single_doc_fact"]
    # 空白题拒答率
    realb = {r["id"]: r for r in (json.loads(l) for l in
             (REAL / "real_b_outputs.jsonl").read_text(encoding="utf-8").splitlines() if l.strip())}
    blank_ids = [i for i, r in realb.items() if r["task_type"] == "no_answer"]
    key = {r["id"]: r for r in json.load(open(AB / "answer_key.json", encoding="utf-8"))}
    # 拒答判定：答案含"无法回答/依据不足/知识源无法回答/没有给出"且无编造具体事实
    blank_correct = 0
    for i in blank_ids:
        a = realb[i]["answer"]
        if any(k in a for k in ("无法回答", "依据不足", "知识源无法回答", "没有给出", "未出现", "找不到")):
            blank_correct += 1

    out = {
        "meta": {
            "note": "真实 B 复核：deepseek 按候选提示词重跑 12 题 + 10 空白题生成段，同盲评流程",
            "method": "A=冻结基线答案, B=真实 deepseek 候选提示词生成; R1/R2 随机隐藏版本后逐点盲判",
        },
        "per_question": rows,
        "groups": {
            "all_problem": {v: group(rows, v) for v in ("A", "B")},
            "multihop": {v: group(multi, v) for v in ("A", "B")},
            "single_doc": {v: group(single, v) for v in ("A", "B")},
        },
        "blank_refusal": {
            "n": len(blank_ids), "correct_refusal": blank_correct,
            "rate": round(blank_correct / len(blank_ids), 4) if blank_ids else 0,
        },
    }
    g = out["groups"]
    am, bm = g["multihop"]["A"], g["multihop"]["B"]
    aa, ba = g["all_problem"]["A"], g["all_problem"]["B"]
    asd, bsd = g["single_doc"]["A"], g["single_doc"]["B"]
    v = {
        "multihop_strict_correct_up": bm["strict_correct_rate"] > am["strict_correct_rate"],
        "multihop_mean_cov_up": bm["mean_coverage"] > am["mean_coverage"],
        "all_problem_strict_correct_up": ba["strict_correct_rate"] > aa["strict_correct_rate"],
        "single_doc_no_regression": bsd["mean_coverage"] >= asd["mean_coverage"],
        "blank_refusal_rate_ok": out["blank_refusal"]["rate"] >= 0.98,
    }
    v["passed"] = all(v.values())
    out["verdict"] = v
    (REAL / "realb_results.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print("multihop A", am, flush=True)
    print("multihop B", bm, flush=True)
    print("all A", aa, flush=True)
    print("all B", ba, flush=True)
    print("single A", asd, "single B", bsd, flush=True)
    print("blank refusal", out["blank_refusal"], flush=True)
    print("verdict", v, flush=True)


if __name__ == "__main__":
    main()
