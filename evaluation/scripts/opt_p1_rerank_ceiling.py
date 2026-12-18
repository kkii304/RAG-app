"""P1 rerank 价值上界分析（零模型打分，秒级）：放大候选池能否为 rerank 创造 FER 空间（零 API）。

问题：pool=20 的干净 A/B 显示 rerank 对 FER@20 零贡献（因候选池=输出集合，重排不换集合）。
rerank 要产生 FER 收益，前提是大候选池里"存在"top20 之外的必需证据块，rerank 才能把它们挑进来。
本脚本不做 cross-encoder 打分，只算这个前提是否成立 —— 即"理想 rerank 上界"：

- 对每题，冻结 query_plan 检索出候选池 top P（P=20/50/100）。
- baseline@20 = 原序前20 的 parent_unit 集合是否集齐所有必需块（parent FER@20）。
- ceiling@20 = 整个候选池 top P 的 parent_unit 集合是否集齐所有必需块
  （= 假设有完美的 rerank 能把池内证据全挑进 top20，FER@20 能达到的上界）。
- 差距 ceiling - baseline = rerank 理论上可争取的空间；若两者相等，则 rerank 无论如何都不可能提升 FER@20。

这避免了对 7500 对做昂贵的 cross-encoder forward（CPU 上需数十分钟），
用确定性集合运算直接给决策上界。若上界空间为 0，则无需再跑真实 rerank。
不改冻结产物；结果写 results/opt_p1_rerank/rerank_ceiling.json。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import DEFAULT_SETTINGS  # noqa: E402
from app.db import Database  # noqa: E402
from app.model_config import effective_settings  # noqa: E402
from evaluation.scripts.evaluate_b_retrieval import load_jsonl, required_chunks  # noqa: E402
from evaluation.scripts.opt_p0_k_sweep import plan_from_dict, retrieve_ranklist  # noqa: E402
from evaluation.scripts.run_smoke import build_chunks  # noqa: E402

DS = ROOT / "evaluation/datasets/marxism_v3"
RUN = ROOT / "evaluation/results/gold_v3_b_150"
OUT = ROOT / "evaluation/results/opt_p1_rerank"
WORKSPACE = "4d51dd35-0c0b-40b2-8d14-fcb31c67597e"
TIERS = (20, 50, 100)


def mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    settings = effective_settings(Database(DEFAULT_SETTINGS.db_path), DEFAULT_SETTINGS, WORKSPACE)
    manifest = json.loads((DS / "dataset.json").read_text(encoding="utf-8"))
    documents = load_jsonl(DS / manifest["corpus_manifest"])
    chunks, _ = build_chunks(dataset_dir=DS, manifest=manifest,
                             documents=documents, settings=settings)
    snap = json.loads((DS / "parent_unit_snapshot.json").read_text(encoding="utf-8"))
    punit = snap.get("mapping", snap)

    gold = {r["id"]: r for r in load_jsonl(DS / "gold_v3.jsonl")}
    outputs = {r["id"]: r for r in load_jsonl(RUN / "rag_outputs.jsonl")}

    items = []
    for qid, row in gold.items():
        if row["task_type"] == "no_answer":
            continue
        out = outputs.get(qid)
        if not out or not out.get("query_plan"):
            continue
        plan = plan_from_dict(out["query_plan"])
        pool = retrieve_ranklist(settings, chunks, plan.queries, max(TIERS))[:max(TIERS)]
        items.append({"id": qid, "task_type": row["task_type"],
                      "pool": pool, "req": required_chunks(row)})
    print("evaluable", len(items), flush=True)

    def fer(ranked, req, k):
        units = {punit.get(c) for c in ranked[:k]}
        units.discard(None)
        return float(bool(req) and all(punit.get(c) in units for c in req))

    result = {"meta": {
        "note": "rerank 理论价值上界：baseline@20 vs 候选池全集的 parent FER@20 上界",
        "method": "零模型打分，确定性集合运算；理想 rerank 上界=候选池全集已集齐必需块的题占比",
        "evaluable": len(items), "tiers": list(TIERS),
    }, "tiers": {}}

    for p in TIERS:
        by_type = {}
        for tt in ("overall", "single_doc_fact", "multihop"):
            rows = items if tt == "overall" else [it for it in items if it["task_type"] == tt]
            base = [fer(it["pool"], it["req"], 20) for it in rows]
            ceil = [fer(it["pool"], it["req"], p) for it in rows]
            gain = sum(1 for b, c in zip(base, ceil) if c > b)
            by_type[tt] = {
                "n": len(rows),
                "baseline_parent_fer@20": round(mean(base), 4),
                "ceiling_parent_fer@20": round(mean(ceil), 4),
                "queries_with_headroom": gain,
                "headroom_rate": round(gain / len(rows), 4) if rows else 0,
            }
        result["tiers"][str(p)] = by_type
        print(f"pool={p}: overall baseline {by_type['overall']['baseline_parent_fer@20']} "
              f"-> ceiling {by_type['overall']['ceiling_parent_fer@20']} "
              f"(headroom {by_type['overall']['queries_with_headroom']}Q)", flush=True)

    (OUT / "rerank_ceiling.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    md = ["# P1 rerank 理论价值上界（零模型打分）\n",
          "rerank 要提升 FER@20，前提是候选池里存在 top20 之外的必需证据块。"
          "本分析用确定性集合运算给出「理想 rerank 上界」——不需要跑昂贵的 cross-encoder。\n",
          "| 候选池 | baseline parent FER@20 | 理想上界 | 有提升空间的题数 |",
          "|---:|---:|---:|---:|"]
    for p in TIERS:
        d = result["tiers"][str(p)]["overall"]
        md.append(f"| {p} | {d['baseline_parent_fer@20']} | {d['ceiling_parent_fer@20']} | "
                  f"{d['queries_with_headroom']}/{d['n']} |")
    md.append("")
    md.append("解读：上界与 baseline 的差距 = 即使完美 rerank（把池内所有必需块都挑进 top20）"
              "也最多能提升的 FER@20。若为 0，则该候选池下 rerank 对 FER 无任何可能贡献。\n")
    (OUT / "RERANK_CEILING_REPORT.md").write_text("\n".join(md), encoding="utf-8")
    print("wrote rerank_ceiling.json and RERANK_CEILING_REPORT.md", flush=True)


if __name__ == "__main__":
    main()
