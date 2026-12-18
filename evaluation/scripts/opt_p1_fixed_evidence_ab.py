"""P1 严格 A/B（零 API）：固定"证据文本"，只变检索索引，比较前20命中。

解决的问题：之前的四臂里，重切块后 chunk_id 指向的文本边界变了，
导致 strict/parent/text_cover 指标都随切块漂移，无法干净归因。

本脚本用"证据句文本"作为唯一锚点（切块无关）：
  对每个必需证据句，判断它是否出现在检索 top20 块的 (text+parent) 规范化文本里。
  只替换检索索引（base / clean / heading / both），证据锚点完全不变。
  这样任何差异都只来自"切块/清洗如何改变检索排序与上下文送达"。

另外补一个更宽松、更有区分度的口径：证据句的"片段覆盖率"——
  证据句按 12 字切片，统计有多少比例出现在 top20 文本里（软指标 0-1），
  避免"整句 18 字必须全中"过于严苛导致四臂都是 0。

用法：
    python evaluation/scripts/opt_p1_fixed_evidence_ab.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import evaluation.scripts.opt_p1_chunk_clean as C  # noqa: E402
from app.config import DEFAULT_SETTINGS  # noqa: E402
from app.db import Database  # noqa: E402
from app.model_config import effective_settings  # noqa: E402
from app.retrieval import clear_retrieval_index_cache  # noqa: E402
from evaluation.scripts.evaluate_b_retrieval import load_jsonl  # noqa: E402
from evaluation.scripts.opt_p0_k_sweep import retrieve_ranklist  # noqa: E402
from evaluation.scripts.retrieval_metrics_dual import norm_text  # noqa: E402

OUT = ROOT / "evaluation/results/opt_p1_chunk_clean"


def probe_coverage(container: str, probe: str, n: int = 12) -> float:
    """证据句 n 字切片的命中比例（软覆盖 0-1）。"""
    probe = norm_text(probe)
    if not probe:
        return 0.0
    if len(probe) <= n:
        return 1.0 if probe in container else 0.0
    hits = total = 0
    for i in range(0, len(probe) - n + 1, max(1, n // 2)):
        total += 1
        if probe[i:i + n] in container:
            hits += 1
    return hits / total if total else 0.0


def main():
    workspace = "4d51dd35-0c0b-40b2-8d14-fcb31c67597e"
    settings = effective_settings(Database(DEFAULT_SETTINGS.db_path), DEFAULT_SETTINGS, workspace)
    manifest = json.load(open(C.DS / "dataset.json", encoding="utf-8"))
    documents = load_jsonl(C.DS / manifest["corpus_manifest"])
    headings = load_jsonl(C.DS / "heading_index.jsonl")
    gold = {r["id"]: r for r in load_jsonl(C.DS / "gold_v3.jsonl")}
    outputs = {r["id"]: r for r in load_jsonl(C.RUN / "rag_outputs.jsonl")}

    items = []
    for qid, row in gold.items():
        if row["task_type"] == "no_answer":
            continue
        out = outputs.get(qid)
        if not out or not out.get("query_plan"):
            continue
        probes = [norm_text(e["evidence_text"])[:18]
                  for e in row["evidence"] if e.get("required", True)]
        probes = [p for p in probes if p]
        items.append({"id": qid, "task_type": row["task_type"],
                      "plan": C.plan_from_dict(out["query_plan"]),
                      "probes": probes})
    print("evaluable", len(items), flush=True)

    arms = [("base", False, False), ("clean", True, False),
            ("heading", False, True), ("both", True, True)]
    result = {"meta": {
        "note": "固定证据文本锚点，只变检索索引；软覆盖=证据句12字切片命中比例；全证据=所有必需证据软覆盖>=0.5",
        "evaluable": len(items),
    }, "arms": {}}

    for name, do_clean, by_heading in arms:
        t0 = time.time()
        clear_retrieval_index_cache()
        chunks, _ = C.build_arm(documents, headings, settings, do_clean, by_heading)
        # 每个检索块的可匹配文本（text + parent）
        corpus = {c["id"]: norm_text(c["text"] + "\n" + c.get("parent_text", "")) for c in chunks}
        per_q = []
        for it in items:
            ranklist = retrieve_ranklist(settings, chunks, it["plan"].queries, 20)[:20]
            blob = "\n".join(corpus.get(cid, "") for cid in ranklist)
            softs = [probe_coverage(blob, p) for p in it["probes"]]
            full = bool(softs) and all(s >= 0.5 for s in softs)
            per_q.append({"id": it["id"], "task_type": it["task_type"],
                          "soft": sum(softs) / len(softs) if softs else 0,
                          "full": full})

        def agg(rows):
            n = len(rows)
            return {
                "n": n,
                "mean_soft_coverage": round(sum(r["soft"] for r in rows) / n, 4) if n else 0,
                "full_evidence@20": round(sum(r["full"] for r in rows) / n, 4) if n else 0,
            }
        result["arms"][name] = {
            "overall": agg(per_q),
            "by_task_type": {
                t: agg([r for r in per_q if r["task_type"] == t])
                for t in ("single_doc_fact", "multihop")
            },
            "chunks": len(chunks), "elapsed_s": round(time.time() - t0, 1),
        }
        a = result["arms"][name]
        print(f"{name}: soft {a['overall']['mean_soft_coverage']} full {a['overall']['full_evidence@20']} "
              f"| single soft {a['by_task_type']['single_doc_fact']['mean_soft_coverage']} "
              f"multi soft {a['by_task_type']['multihop']['mean_soft_coverage']} "
              f"| {a['elapsed_s']}s", flush=True)

    with open(OUT / "fixed_evidence_ab.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print("wrote", OUT / "fixed_evidence_ab.json", flush=True)


if __name__ == "__main__":
    main()
