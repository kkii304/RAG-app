"""P1 rerank 大池真实验证（精简）：只对有 headroom 的题、候选池前40 打分（零 API）。

背景：rerank_ceiling.py 用集合运算给出理论上限——pool=100 时 33/75 题存在"完美 rerank
可救回"的空间。但真实 cross-encoder 能否兑现？本脚本做真实验证，规模受控：
- 只对 pool=100 下有 headroom 的题（约33题）打分；
- 每题只打分候选池前 40（必需块所在父块单元均在前100，绝大多数在前40）；
- 一次批量 predict，约 33×40=1320 对，CPU 数分钟可完成。

输出：真实 rerank@20 相对 baseline@20 的 parent FER 提升，与理论上界对比，
判断"放大候选池 + rerank"是否值得改生产配置。结果写 results/opt_p1_rerank/headroom.json。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import DEFAULT_SETTINGS  # noqa: E402
from app.db import Database  # noqa: E402
from app.model_config import effective_settings  # noqa: E402
from evaluation.scripts.evaluate_b_retrieval import load_jsonl, required_chunks  # noqa: E402
from evaluation.scripts.opt_p0_k_sweep import plan_from_dict, retrieve_ranklist  # noqa: E402
from evaluation.scripts.opt_p1_rerank_ab import agg  # noqa: E402
from evaluation.scripts.run_smoke import build_chunks  # noqa: E402

DS = ROOT / "evaluation/datasets/marxism_v3"
RUN = ROOT / "evaluation/results/gold_v3_b_150"
OUT = ROOT / "evaluation/results/opt_p1_rerank"
MODEL_DIR = ROOT / ".model_cache/bge-reranker-base"
WORKSPACE = "4d51dd35-0c0b-40b2-8d14-fcb31c67597e"
POOL = 100
SCORE_N = 40  # 每题只打分候选池前40


def main():
    settings = effective_settings(Database(DEFAULT_SETTINGS.db_path), DEFAULT_SETTINGS, WORKSPACE)
    manifest = json.loads((DS / "dataset.json").read_text(encoding="utf-8"))
    documents = load_jsonl(DS / manifest["corpus_manifest"])
    chunks, _ = build_chunks(dataset_dir=DS, manifest=manifest,
                             documents=documents, settings=settings)
    chunk_by_id = {c["id"]: c for c in chunks}
    snap = json.loads((DS / "parent_unit_snapshot.json").read_text(encoding="utf-8"))
    punit = snap.get("mapping", snap)

    gold = {r["id"]: r for r in load_jsonl(DS / "gold_v3.jsonl")}
    outputs = {r["id"]: r for r in load_jsonl(RUN / "rag_outputs.jsonl")}

    all_items = []
    for qid, row in gold.items():
        if row["task_type"] == "no_answer":
            continue
        out = outputs.get(qid)
        if not out or not out.get("query_plan"):
            continue
        plan = plan_from_dict(out["query_plan"])
        pool = retrieve_ranklist(settings, chunks, plan.queries, POOL)[:POOL]
        req = required_chunks(row)
        req_units = {punit.get(c) for c in req}
        def fer(ranked, k):
            units = {punit.get(c) for c in ranked[:k]}
            units.discard(None)
            return float(bool(req) and all(punit.get(c) in units for c in req))
        base20, ceil100 = fer(pool, 20), fer(pool, 100)
        all_items.append({"id": qid, "task_type": row["task_type"],
                          "standalone": plan.standalone_query or plan.original_query,
                          "pool": pool, "req": req,
                          "base20": base20, "headroom": ceil100 > base20})
    headroom_items = [it for it in all_items if it["headroom"]]
    print("total", len(all_items), "headroom", len(headroom_items), flush=True)

    def passage(cid):
        c = chunk_by_id.get(cid, {})
        return "\n".join(p for p in (
            str(c.get("document_name") or "").strip(),
            str(c.get("heading_path") or "").strip(),
            str(c.get("text") or "").strip(),
        ) if p)

    from sentence_transformers import CrossEncoder
    model = CrossEncoder(str(MODEL_DIR), local_files_only=True, device="cpu")

    pairs, owner = [], []
    for qi, it in enumerate(headroom_items):
        for cid in it["pool"][:SCORE_N]:
            pairs.append((it["standalone"], passage(cid)))
            owner.append((qi, cid))
    print("pairs", len(pairs), flush=True)
    t0 = time.time()
    scores = model.predict(pairs, batch_size=64, show_progress_bar=False)
    score_s = round(time.time() - t0, 2)
    print("scored in", score_s, "s", flush=True)

    by_q: dict[int, list[tuple[str, float]]] = {}
    for (qi, cid), sc in zip(owner, scores):
        by_q.setdefault(qi, []).append((cid, float(sc)))

    # 重组每题 top20：rerank 打分部分按分数排前，未打分部分(41-100)置后
    base_rows, rr_rows = [], []
    for qi, it in enumerate(headroom_items):
        scored = sorted(by_q[qi], key=lambda x: x[1], reverse=True)
        top = [cid for cid, _ in scored][:20]
        base_rows.append({"ranked": it["pool"], "req": it["req"], "task_type": it["task_type"]})
        rr_rows.append({"ranked": top, "req": it["req"], "task_type": it["task_type"]})

    b = agg(base_rows, punit)
    r = agg(rr_rows, punit)
    result = {
        "meta": {
            "note": "有 headroom 题上的真实 cross-encoder 大池重排验证（候选池前40打分）",
            "headroom_questions": len(headroom_items), "score_n": SCORE_N,
            "pairs": len(pairs), "score_s": score_s,
        },
        "baseline_on_headroom": b,
        "rerank_on_headroom": r,
        "saved_questions": sum(
            1 for br, rr in zip(base_rows, rr_rows)
            if (lambda f: f(rr) and not f(br))(
                lambda row: bool(row["req"]) and all(
                    (lambda u: u is not None and u in {punit.get(c) for c in row["ranked"][:20]})(punit.get(c))
                    for c in row["req"]))
        ),
    }
    (OUT / "headroom.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("baseline", b, flush=True)
    print("rerank  ", r, flush=True)
    print("saved", result["saved_questions"], "/", len(headroom_items), flush=True)
    print("wrote headroom.json", flush=True)


if __name__ == "__main__":
    main()
