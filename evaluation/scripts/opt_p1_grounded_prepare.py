"""P1-4 grounded 提示词 A/B：生成盲评工作包（零 API）。

从冻结 B 输出复用检索结果与送达证据，不重跑检索、不调 LLM：
- 对照集：dev 集 12 道问题题（10 跨文档 + 2 误拒答），另取 adversarial 空白题若干作拒答硬约束校验。
- 送达证据：从 retrieved top20 用 parent_text_snapshot 补父块文本，复现 build_llm_context
  的 parent 展开与预算截断（context_max_chars=12000, item_max=3000），得到"LLM 当时实际看到的证据"。
- 导出盲包 generate_packets.jsonl（仅 id/question/证据块，隐藏答案与判定，供会话内智能体按两版提示词生成）。
- 导出对照键 answer_key.json（答案/判定/要点/错误归因，仅供判定时使用，不与生成者同视）。

产物写 results/opt_p1_grounded_ab/。不改任何冻结产物。
"""
from __future__ import annotations

import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DS = ROOT / "evaluation/datasets/marxism_v3"
RUN = ROOT / "evaluation/results/gold_v3_b_150"
CJ = ROOT / "evaluation/results/c_in_session_judge_v3"
OUT = ROOT / "evaluation/results/opt_p1_grounded_ab"


def load_jsonl(p):
    return [json.loads(l) for l in Path(p).read_text(encoding="utf-8").splitlines() if l.strip()]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    gold = {r["id"]: r for r in load_jsonl(DS / "gold_v3.jsonl")}
    outs = {r["id"]: r for r in load_jsonl(RUN / "rag_outputs.jsonl")}
    judg = {r["id"]: r for r in load_jsonl(CJ / "judgments.jsonl")}
    ptext = json.loads((DS / "parent_text_snapshot.json").read_text(encoding="utf-8"))

    # 对照集：dev 问题题；空白题取 adversarial 固定样本（seed 可复现，10 题）
    prob_ids = [i for i, g in gold.items()
                if g["split"] == "dev" and g["task_type"] != "no_answer"
                and judg.get(i, {}).get("verdict") in ("partially_correct", "refusal", "incorrect")]
    blank_all = [i for i, g in gold.items() if g["task_type"] == "no_answer" and i in judg]
    random.Random(20261218).shuffle(blank_all)
    blank_ids = blank_all[:10]
    ids = prob_ids + blank_ids

    def delivered(retrieved, max_chars=12000, item_max=3000):
        blocks, used, seen = [], 0, set()
        for idx, item in enumerate(retrieved, start=1):
            child = str(item.get("text") or "").strip()
            parent = str(ptext.get(item["id"], "") or "").strip()
            text = parent if len(parent) >= len(child) else child
            text = text[:item_max].strip()
            if not text:
                continue
            key = (item.get("document_id", ""), " ".join(text.split()))
            if key in seen:
                continue
            remain = max_chars - used
            if remain <= 0:
                break
            text = text[:remain]
            blocks.append({"source_id": f"S{idx}", "document_name": item.get("document_name", ""),
                           "location": item.get("location", ""), "text": text})
            seen.add(key)
            used += len(text)
        return blocks, used

    packets, key = [], []
    for i in ids:
        g, o, j = gold[i], outs[i], judg[i]
        blocks, used = delivered(o.get("retrieved", []))
        packets.append({
            "id": i,
            "task_type": g["task_type"],
            "question": g["question"],
            "is_blank": g["task_type"] == "no_answer",
            "evidence_blocks": blocks,
            "evidence_chars": used,
        })
        key.append({
            "id": i, "split": g["split"], "task_type": g["task_type"],
            "question": g["question"],
            "gold_answer": g.get("gold_answer", ""),
            "key_points": g.get("key_points", []),
            "acceptable_answers": g.get("acceptable_answers", []),
            "baseline_answer": o.get("answer", ""),
            "baseline_verdict": j.get("verdict"),
            "baseline_points_hit": j.get("points_hit"),
            "baseline_points_total": j.get("points_total"),
            "missing_points": j.get("missing_points", []),
            "errors": j.get("errors", []),
        })

    with open(OUT / "generate_packets.jsonl", "w", encoding="utf-8") as f:
        for p in packets:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
    with open(OUT / "answer_key.json", "w", encoding="utf-8") as f:
        json.dump(key, f, ensure_ascii=False, indent=2)

    print("packets", len(packets), "problem", len(prob_ids), "blank", len(blank_ids), flush=True)
    print("task types", {t: sum(1 for p in packets if p["task_type"] == t)
                         for t in ("single_doc_fact", "multihop", "no_answer")}, flush=True)
    print("evidence chars min/max", min(p["evidence_chars"] for p in packets),
          max(p["evidence_chars"] for p in packets), flush=True)
    print("wrote generate_packets.jsonl + answer_key.json", flush=True)


if __name__ == "__main__":
    main()
