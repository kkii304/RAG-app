"""生成 grounded A/B 盲评包：A=冻结基线答案，B=会话内按候选提示词生成。

两版答案随机指派 R01/R02 标签、隐藏版本身份；判定者按 answer_key 的要点逐题核对覆盖率。
盲评包写 blind_packet.json，判定结果由会话内智能体填 judgments_blind.json。
"""
from __future__ import annotations

import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "evaluation/results/opt_p1_grounded_ab"


def main():
    key = json.load(open(OUT / "answer_key.json", encoding="utf-8"))
    B = json.load(open(OUT / "generated_answers_b.json", encoding="utf-8"))["answers"]
    answers = {r["id"]: r for r in key}
    rng = random.Random(20261218)

    items = []
    for r in key:
        if r["task_type"] == "no_answer":
            continue
        qid = r["id"]
        a_text = r["baseline_answer"]
        b_text = B[qid]
        pair = [("A", a_text), ("B", b_text)]
        rng.shuffle(pair)
        items.append({
            "id": qid,
            "task_type": r["task_type"],
            "question": r["question"],
            "key_points": r["key_points"],
            "r1_label": pair[0][0], "r1_answer": pair[0][1],
            "r2_label": pair[1][0], "r2_answer": pair[1][1],
        })
    with open(OUT / "blind_packet.json", "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    print("blind items", len(items), flush=True)
    for it in items[:3]:
        print(it["id"], "R1=", it["r1_label"], "R2=", it["r2_label"], flush=True)
    print("wrote blind_packet.json", flush=True)


if __name__ == "__main__":
    main()
