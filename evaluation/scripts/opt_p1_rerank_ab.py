"""P1 语义 rerank 干净 A/B：固定候选池，只变 cross-encoder 是否重排。（零 API）

阻塞已解除：bge-reranker-base 权重从 modelscope 下载到本地 .model_cache，
SHA256 校验通过，CrossEncoder 本地加载成功。

设计（遵循 EVALUATION_ROADMAP.md P1-3 验收）：
- 两臂共用同一冻结候选池：复用冻结 query_plan 检索(rerank 关闭)得到融合 ranking，取 top20
  （= retrieval_rerank_candidates=20，与生产一致）；唯一变量是是否用 cross-encoder 重排。
- baseline = 候选池原序 top20；rerank = 对候选池按 standalone_query 用 cross-encoder 打分重排 top20。
- 评估双口径：strict chunk_id FER@20/nDCG@20 + parent_unit FER@20（生产送达口径）+ 软证据召回。
- 分组：overall / single_doc_fact / multihop；验收=parent FER@20 与 nDCG@20 同时提升且单文档不回退。
- 延迟：记录模型加载耗时、逐 query rerank 耗时 p50/p95（不含检索，检索两臂共用）。
- 不改任何冻结产物；结果写入独立目录 results/opt_p1_rerank/。

用法（须用 .venv）：
    .venv/Scripts/python.exe evaluation/scripts/opt_p1_rerank_ab.py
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
from evaluation.scripts.evaluate_b_retrieval import load_jsonl, required_chunks, ndcg_at  # noqa: E402
from evaluation.scripts.opt_p0_k_sweep import plan_from_dict, retrieve_ranklist  # noqa: E402
from evaluation.scripts.run_smoke import build_chunks  # noqa: E402

DS = ROOT / "evaluation/datasets/marxism_v3"
RUN = ROOT / "evaluation/results/gold_v3_b_150"
OUT = ROOT / "evaluation/results/opt_p1_rerank"
MODEL_DIR = ROOT / ".model_cache/bge-reranker-base"
WORKSPACE = "4d51dd35-0c0b-40b2-8d14-fcb31c67597e"
POOL = 20  # = retrieval_rerank_candidates


def mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def pct(xs, q):
    if not xs:
        return 0.0
    s = sorted(xs)
    k = min(len(s) - 1, int(round((len(s) - 1) * q)))
    return round(s[k], 4)


def agg(rows, parent_unit_by_id):
    """返回 strict / parent 双口径 FER@20、软召回、nDCG@20。"""
    fer_s, fer_p, soft, ndcg = [], [], [], []
    for r in rows:
        top = r["ranked"][:20]
        req = r["req"]
        fer_s.append(float(bool(req) and req <= set(top)))
        units = {parent_unit_by_id.get(c) for c in top}
        units.discard(None)
        fer_p.append(float(bool(req) and all(parent_unit_by_id.get(c) in units for c in req)))
        soft.append(sum(parent_unit_by_id.get(c) in units for c in req) / len(req) if req else 0.0)
        ndcg.append(ndcg_at(top, req, 20))
    return {
        "n": len(rows),
        "strict_fer@20": round(mean(fer_s), 4),
        "parent_fer@20": round(mean(fer_p), 4),
        "parent_soft_recall@20": round(mean(soft), 4),
        "ndcg@20": round(mean(ndcg), 4),
    }


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    settings = effective_settings(Database(DEFAULT_SETTINGS.db_path), DEFAULT_SETTINGS, WORKSPACE)
    manifest = json.loads((DS / "dataset.json").read_text(encoding="utf-8"))
    documents = load_jsonl(DS / manifest["corpus_manifest"])
    chunks, _ = build_chunks(dataset_dir=DS, manifest=manifest,
                             documents=documents, settings=settings)
    chunk_by_id = {c["id"]: c for c in chunks}

    # 父块单元快照（parent_unit 口径，确定性）：{chunk_id: unit_hash}
    snap = json.loads((DS / "parent_unit_snapshot.json").read_text(encoding="utf-8"))
    parent_unit_by_id = snap.get("mapping", snap)
    if not any(cid in parent_unit_by_id for cid in chunk_by_id):
        raise RuntimeError("parent_unit_snapshot 结构与预期不符")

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
        # 冻结检索候选池（rerank 关闭）——两臂共用
        pool = retrieve_ranklist(settings, chunks, plan.queries, POOL)[:POOL]
        items.append({
            "id": qid,
            "task_type": row["task_type"],
            "standalone": plan.standalone_query or plan.original_query,
            "pool": pool,
            "req": required_chunks(row),
        })
    print("evaluable", len(items), "pool", POOL, flush=True)

    # baseline 结果（原序）
    base_rows = [{"ranked": it["pool"], "req": it["req"], "task_type": it["task_type"]}
                 for it in items]

    # rerank：加载 cross-encoder（本地），逐 query 重排候选池
    from sentence_transformers import CrossEncoder
    t0 = time.time()
    model = CrossEncoder(str(MODEL_DIR), local_files_only=True, device="cpu")
    load_s = round(time.time() - t0, 2)
    print("model loaded in", load_s, "s", flush=True)

    def passage(cid):
        c = chunk_by_id.get(cid, {})
        return "\n".join(p for p in (
            str(c.get("document_name") or "").strip(),
            str(c.get("heading_path") or "").strip(),
            str(c.get("text") or "").strip(),
        ) if p)

    rerank_rows, latencies = [], []
    for it in items:
        pairs = [(it["standalone"], passage(cid)) for cid in it["pool"]]
        t = time.time()
        scores = model.predict(pairs, batch_size=16, show_progress_bar=False)
        latencies.append(time.time() - t)
        order = sorted(range(len(it["pool"])),
                       key=lambda i: float(scores[i]), reverse=True)
        reranked = [it["pool"][i] for i in order][:20]
        rerank_rows.append({"ranked": reranked, "req": it["req"],
                            "task_type": it["task_type"]})

    def group_by(rows, tt):
        return [r for r in rows if r["task_type"] == tt]

    def report_arm(rows):
        return {
            "overall": agg(rows, parent_unit_by_id),
            "single_doc": agg(group_by(rows, "single_doc_fact"), parent_unit_by_id),
            "multihop": agg(group_by(rows, "multihop"), parent_unit_by_id),
        }

    base_rep, rerank_rep = report_arm(base_rows), report_arm(rerank_rows)

    # 逐题变化：parent FER@20 由 0->1 / 1->0 的题数
    flip_gain = flip_loss = 0
    for br, rr in zip(base_rows, rerank_rows):
        def pf(r):
            units = {parent_unit_by_id.get(c) for c in r["ranked"][:20]}
            units.discard(None)
            return bool(r["req"]) and all(parent_unit_by_id.get(c) in units for c in r["req"])
        b, a = pf(br), pf(rr)
        if a and not b:
            flip_gain += 1
        elif b and not a:
            flip_loss += 1

    result = {
        "meta": {
            "note": "P1 语义 rerank 干净 A/B：固定冻结检索候选池 top20，唯一变量=cross-encoder 重排",
            "model": str(MODEL_DIR),
            "evaluable": len(items), "pool": POOL,
            "settings": {"rerank_backend_in_prod": settings.retrieval_rerank_backend,
                         "rerank_candidates": settings.retrieval_rerank_candidates},
            "load_s": load_s,
            "rerank_latency_s": {
                "p50": pct(latencies, 0.5), "p95": pct(latencies, 0.95),
                "mean": round(mean(latencies), 4),
            },
            "flip_parent_fer@20": {"gain": flip_gain, "loss": flip_loss},
        },
        "baseline": base_rep,
        "rerank": rerank_rep,
    }

    # 验收判定
    b, r = base_rep["overall"], rerank_rep["overall"]
    bs, rs = base_rep["single_doc"], rerank_rep["single_doc"]
    verdict = {
        "parent_fer_up": r["parent_fer@20"] > b["parent_fer@20"],
        "ndcg_up": r["ndcg@20"] > b["ndcg@20"],
        "single_doc_no_regression": rs["parent_fer@20"] >= bs["parent_fer@20"],
    }
    verdict["passed"] = all(verdict.values())
    result["verdict"] = verdict

    (OUT / "rerank_ab.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    md = ["# P1 语义 rerank 干净 A/B 结果\n",
          f"模型：`bge-reranker-base`（本地，SHA 校验通过）；加载 {load_s}s；"
          f"逐 query rerank 延迟 p50 {result['meta']['rerank_latency_s']['p50']}s / "
          f"p95 {result['meta']['rerank_latency_s']['p95']}s。\n",
          f"固定冻结检索候选池 top{POOL}（{len(items)} 道可答题），唯一变量=cross-encoder 重排。\n",
          "## 双口径对比（top20）\n",
          "| 分组 | 口径 | baseline | rerank | Δ |\n|---|---|---:|---:|---:|"]
    for grp in ("overall", "single_doc", "multihop"):
        for k in ("parent_fer@20", "strict_fer@20", "ndcg@20", "parent_soft_recall@20"):
            bv, rv = base_rep[grp][k], rerank_rep[grp][k]
            md.append(f"| {grp} | {k} | {bv} | {rv} | {round(rv-bv,4):+} |")
    md.append("")
    md.append(f"- parent FER@20 由 0→1 的题：{flip_gain}；1→0 的题：{flip_loss}\n")
    md.append("## 验收判定\n")
    md.append(f"- parent FER@20 提升：{'✅' if verdict['parent_fer_up'] else '❌'}")
    md.append(f"- nDCG@20 提升：{'✅' if verdict['ndcg_up'] else '❌'}")
    md.append(f"- 单文档题不回退：{'✅' if verdict['single_doc_no_regression'] else '❌'}")
    md.append(f"- **总判定：{'通过' if verdict['passed'] else '未通过'}**\n")
    (OUT / "RERANK_REPORT.md").write_text("\n".join(md), encoding="utf-8")

    print("baseline overall", base_rep["overall"], flush=True)
    print("rerank  overall", rerank_rep["overall"], flush=True)
    print("verdict", verdict, flush=True)
    print("wrote", OUT / "rerank_ab.json", "and RERANK_REPORT.md", flush=True)


if __name__ == "__main__":
    main()
