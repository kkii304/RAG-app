"""真实 B 复核盲评包：A=冻结基线答案，B=真实 deepseek 按候选提示词生成。

与零 API 初筛同一盲化机制：R1/R2 随机隐藏版本，按 answer_key 要点逐点判定。
"""
from __future__ import annotations

import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AB = ROOT / "evaluation/results/opt_p1_grounded_ab"
REAL = AB / "real_b"


def main():
    key = json.load(open(AB / "answer_key.json", encoding="utf-8"))
    realb = {r["id"]: r for r in (json.loads(l) for l in
             (REAL / "real_b_outputs.jsonl").read_text(encoding="utf-8").splitlines() if l.strip())}
    rng = random.Random(20261218)
    items = []
    for r in key:
        if r["task_type"] == "no_answer" or r["id"] not in realb:
            continue
        qid = r["id"]
        pair = [("A", r["baseline_answer"]), ("B", realb[qid]["answer"])]
        rng.shuffle(pair)
        items.append({
            "id": qid, "task_type": r["task_type"], "question": r["question"],
            "key_points": r["key_points"],
            "r1_label": pair[0][0], "r1_answer": pair[0][1],
            "r2_label": pair[1][0], "r2_answer": pair[1][1],
        })
    with open(REAL / "blind_packet.json", "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    print("real-B blind items", len(items), flush=True)
    for it in items:
        print(it["id"], "R1", it["r1_label"], "R2", it["r2_label"], flush=True)


if __name__ == "__main__":
    main()
