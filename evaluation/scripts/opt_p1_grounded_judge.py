"""汇总 grounded A/B 盲评判定（会话内智能体按 rubric_v3 要点覆盖率逐题判定）。

判定依据：blind_packet.json 的 R1/R2 随机标签（隐藏版本），按 key_points 逐点核对
hit/partial/miss，覆盖率=(hit+0.5partial)/total，verdict: ≥0.85 correct / 0.5-0.85 partial / <0.5 incorrect；
整体拒答的可答题记 refusal。判定完成后按 r*_label 映射回 A/B 汇总。

下方 JUDGMENTS 是会话内判定者对 12 题的逐点判定（每点 hit/partial/miss + verdict），
判定者在判定时仅看问题/要点/两版答案文本，不看版本身份与基线判定。
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "evaluation/results/opt_p1_grounded_ab"

# 会话内逐点判定：{qid: {"R1":[要点判列表], "R2":[...]}}
# 要点顺序与 blind_packet.json 的 key_points 一致；hit=1, partial=0.5, miss=0
JUDGMENTS = {
    "gold3-m003": {"R1": ["hit", "partial"], "R2": ["hit", "partial"]},
    "gold3-m011": {"R1": ["partial", "miss", "miss"], "R2": ["hit", "hit", "miss"]},
    "gold3-m015": {"R1": ["hit", "miss"], "R2": ["hit", "partial"]},
    "gold3-m017": {"R1": ["partial", "hit", "hit"], "R2": ["hit", "hit", "hit"]},
    "gold3-s019": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
    "gold3-s023": {"R1": ["miss", "miss"], "R2": ["hit", "hit"], "R1_refusal": True},
    "gold3-m025": {"R1": ["partial", "hit"], "R2": ["hit", "hit"]},
    "gold3-m033": {"R1": ["hit"], "R2": ["hit"]},
    "gold3-m043": {"R1": ["hit", "miss"], "R2": ["hit", "hit"]},
    "gold3-m045": {"R1": ["miss", "miss"], "R2": ["hit", "hit"], "R1_refusal": True},
    "gold3-m047": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
    "gold3-m049": {"R1": ["partial", "hit"], "R2": ["hit", "hit"]},
}
SCORE = {"hit": 1.0, "partial": 0.5, "miss": 0.0}


def verdict(cov, is_refusal=False):
    if is_refusal:
        return "refusal"
    if cov >= 0.85:
        return "correct"
    if cov >= 0.5:
        return "partially_correct"
    return "incorrect"


def main():
    packet = {it["id"]: it for it in json.load(open(OUT / "blind_packet.json", encoding="utf-8"))}
    rows = []
    for qid, jd in JUDGMENTS.items():
        it = packet[qid]
        rec = {"id": qid, "task_type": it["task_type"]}
        for rtag in ("R1", "R2"):
            label = it[f"{rtag.lower()}_label"]  # 'A' or 'B'
            pts = jd[rtag]
            cov = sum(SCORE[p] for p in pts) / len(pts)
            v = verdict(cov, jd.get(f"{rtag}_refusal", False))
            rec[label] = {"coverage": round(cov, 4), "verdict": v, "points": pts}
        rows.append(rec)

    def group(rs, version, key):
        n = len(rs)
        corr = sum(1 for r in rs if r[version]["verdict"] == "correct")
        part = sum(1 for r in rs if r[version]["verdict"] == "partially_correct")
        refu = sum(1 for r in rs if r[version]["verdict"] == "refusal")
        return {"n": n, "correct": corr, "partially_correct": part, "refusal": refu,
                "strict_correct_rate": round(corr / n, 4) if n else 0,
                "lenient_correct_rate": round((corr + part) / n, 4) if n else 0,
                "mean_coverage": round(sum(r[version]["coverage"] for r in rs) / n, 4) if n else 0}

    multi = [r for r in rows if r["task_type"] == "multihop"]
    single = [r for r in rows if r["task_type"] == "single_doc_fact"]
    report = {
        "meta": {
            "note": "grounded 提示词 A/B 零 API 初筛：会话内智能体按 rubric_v3 要点覆盖率盲评",
            "method": "A=冻结基线答案, B=会话内按候选提示词生成; R1/R2 随机隐藏版本后逐点判定",
            "caveat": "B 答案由会话内智能体生成(非零成本LLM)，为主观模拟；A 为生产真实输出；结论为初筛，需真实 B 复核。",
            "n_questions": len(rows),
        },
        "per_question": rows,
        "groups": {
            "all_problem": {v: group(rows, v, None) for v in ("A", "B")},
            "multihop": {v: group(multi, v, None) for v in ("A", "B")},
            "single_doc": {v: group(single, v, None) for v in ("A", "B")},
        },
    }
    with open(OUT / "ab_results.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    # 验收判定
    g = report["groups"]
    a_all, b_all = g["all_problem"]["A"], g["all_problem"]["B"]
    a_m, b_m = g["multihop"]["A"], g["multihop"]["B"]
    a_s, b_s = g["single_doc"]["A"], g["single_doc"]["B"]
    verdict_out = {
        # 主判据：严格正确率（correct，rubric 覆盖率>=0.85）——宽松口径把 partial 也算对，不敏感
        "multihop_strict_correct_up": b_m["strict_correct_rate"] > a_m["strict_correct_rate"],
        "multihop_mean_cov_up": b_m["mean_coverage"] > a_m["mean_coverage"],
        "single_doc_no_regression": b_s["mean_coverage"] >= a_s["mean_coverage"],
        "no_new_refusal": b_all["refusal"] <= a_all["refusal"],
    }
    verdict_out["passed"] = all(verdict_out.values())
    report["verdict"] = verdict_out
    with open(OUT / "ab_results.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print("all_problem A", a_all, flush=True)
    print("all_problem B", b_all, flush=True)
    print("multihop A", a_m, flush=True)
    print("multihop B", b_m, flush=True)
    print("single A", a_s, flush=True)
    print("single B", b_s, flush=True)
    print("verdict", verdict_out, flush=True)


if __name__ == "__main__":
    main()
