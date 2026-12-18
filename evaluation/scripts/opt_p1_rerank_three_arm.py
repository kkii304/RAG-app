"""P1-3b rerank 严格三臂 A/B —— 聚焦 headroom 子集（零 API）。

目的：分离"扩池效应"与"rerank 效应"，回答 opt_p1_rerank_ab.py（pool=20，
rerank 无用武之地）与 headroom.json（扩池+rerank 合计 +8pt）之间的归因缺口。

三臂（候选池均来自冻结 query_plan 的本地检索，零 API）：
  臂1 现状基线  : retrieve_ranklist(top_k=20)[:20]   —— 生产 top_k=20 行为（候选池内部 candidate_k=60）
  臂2 纯扩池    : retrieve_ranklist(top_k=100)[:20]  —— 候选池 100，不 rerank，仍截 top20
  臂3 扩池+rerank: 臂2 的 pool 前 40 经 cross-encoder 重排，截 top20

聚焦集：与 rerank_ceiling.py / headroom.py 一致的 headroom 题
（pool100 下 base@20 失败但 ceil@100 成功），便于与已有结论交叉验证。

效应分离：纯扩池 = 臂2 - 臂1；纯 rerank = 臂3 - 臂2；总 = 臂3 - 臂1。
评估：strict/parent FER@20、nDCG@20，分组 overall/single_doc/multihop；
延迟：cross-encoder 打分耗时（CPU）。不改冻结产物，结果写 results/opt_p1_rerank/three_arm.json。

用法（须用 .venv）：
    .venv/Scripts/python.exe -u evaluation/scripts/opt_p1_rerank_three_arm.py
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
SCORE_N = 40  # 每题打分候选池前 40（必需块绝大多数在此范围）


def groups(rows):
    return {
        "overall": agg(rows, PUNIT),
        "single_doc": agg([r for r in rows if r["task_type"] == "single_doc_fact"], PUNIT),
        "multihop": agg([r for r in rows if r["task_type"] == "multihop"], PUNIT),
    }


def delta(a, b, keys=("parent_fer@20", "strict_fer@20", "ndcg@20")):
    return {k: round(b[k] - a[k], 4) for k in keys}


PUNIT = {}

def main():
    global PUNIT
    OUT.mkdir(parents=True, exist_ok=True)
    settings = effective_settings(Database(DEFAULT_SETTINGS.db_path), DEFAULT_SETTINGS, WORKSPACE)
    manifest = json.loads((DS / "dataset.json").read_text(encoding="utf-8"))
    documents = load_jsonl(DS / manifest["corpus_manifest"])
    chunks, _ = build_chunks(dataset_dir=DS, manifest=manifest,
                             documents=documents, settings=settings)
    chunk_by_id = {c["id"]: c for c in chunks}
    snap = json.loads((DS / "parent_unit_snapshot.json").read_text(encoding="utf-8"))
    PUNIT = snap.get("mapping", snap)

    gold = {r["id"]: r for r in load_jsonl(DS / "gold_v3.jsonl")}
    outputs = {r["id"]: r for r in load_jsonl(RUN / "rag_outputs.jsonl")}

    def fer(ranked, req, k):
        units = {PUNIT.get(c) for c in ranked[:k]}
        units.discard(None)
        return float(bool(req) and all(PUNIT.get(c) in units for c in req))

    all_items = []
    for qid, row in gold.items():
        if row["task_type"] == "no_answer":
            continue
        out = outputs.get(qid)
        if not out or not out.get("query_plan"):
            continue
        plan = plan_from_dict(out["query_plan"])
        pool20 = retrieve_ranklist(settings, chunks, plan.queries, 20)[:20]   # 臂1
        pool100 = retrieve_ranklist(settings, chunks, plan.queries, 100)[:100]  # 臂2/3
        req = required_chunks(row)
        all_items.append({
            "id": qid, "task_type": row["task_type"],
            "standalone": plan.standalone_query or plan.original_query,
            "pool20": pool20, "pool100": pool100, "req": req,
            "headroom": fer(pool100, req, 100) > fer(pool100, req, 20),
        })
    headroom_items = [it for it in all_items if it["headroom"]]
    print("evaluable", len(all_items), "headroom", len(headroom_items), flush=True)

    def passage(cid):
        c = chunk_by_id.get(cid, {})
        return "\n".join(p for p in (
            str(c.get("document_name") or "").strip(),
            str(c.get("heading_path") or "").strip(),
            str(c.get("text") or "").strip(),
        ) if p)

    from sentence_transformers import CrossEncoder
    t_load = time.time()
    model = CrossEncoder(str(MODEL_DIR), local_files_only=True, device="cpu")
    load_s = round(time.time() - t_load, 2)

    pairs, owner = [], []
    for qi, it in enumerate(headroom_items):
        for cid in it["pool100"][:SCORE_N]:
            pairs.append((it["standalone"], passage(cid)))
            owner.append((qi, cid))
    print("pairs", len(pairs), flush=True)
    t_score = time.time()
    scores = model.predict(pairs, batch_size=64, show_progress_bar=False)
    score_s = round(time.time() - t_score, 2)
    print("scored in", score_s, "s", flush=True)

    by_q = {}
    for (qi, cid), sc in zip(owner, scores):
        by_q.setdefault(qi, []).append((cid, float(sc)))

    arm1, arm2, arm3 = [], [], []
    details = []
    for qi, it in enumerate(headroom_items):
        rk1 = it["pool20"]
        rk2 = it["pool100"][:20]
        scored = sorted(by_q[qi], key=lambda x: x[1], reverse=True)
        rk3 = [cid for cid, _ in scored][:20]  # 未打分部分(41-100)置后，等价于池内重排
        for rk, rows in ((rk1, arm1), (rk2, arm2), (rk3, arm3)):
            rows.append({"ranked": rk, "req": it["req"], "task_type": it["task_type"]})
        details.append({
            "id": it["id"], "task_type": it["task_type"],
            "arm1_parent": fer(rk1, it["req"], 20),
            "arm2_parent": fer(rk2, it["req"], 20),
            "arm3_parent": fer(rk3, it["req"], 20),
        })

    arms = {
        "arm1_baseline_pool20": groups(arm1),
        "arm2_pool100_no_rerank": groups(arm2),
        "arm3_pool100_plus_rerank": groups(arm3),
    }
    effects = {}
    for grp in ("overall", "single_doc", "multihop"):
        a, b, c = (arms[k][grp] for k in
                   ("arm1_baseline_pool20", "arm2_pool100_no_rerank", "arm3_pool100_plus_rerank"))
        effects[grp] = {
            "pure_pool_gain_arm2_minus_arm1": delta(a, b),
            "pure_rerank_gain_arm3_minus_arm2": delta(b, c),
            "total_gain_arm3_minus_arm1": delta(a, c),
        }

    result = {
        "meta": {
            "note": "P1-3b 严格三臂分离（聚焦 headroom 子集，零 API，本地 cross-encoder）",
            "focus": "headroom 题（pool100 下 base@20 失败但 ceil@100 成功）",
            "n_headroom": len(headroom_items), "n_evaluable": len(all_items),
            "score_n": SCORE_N, "pairs": len(pairs),
            "model": str(MODEL_DIR), "device": "cpu",
            "model_load_s": load_s, "score_s": score_s,
            "ms_per_pair": round(score_s * 1000 / max(len(pairs), 1), 2),
            "arms": {
                "arm1": "retrieve_ranklist(top_k=20)[:20] —— 生产行为，候选池内部 candidate_k=60",
                "arm2": "retrieve_ranklist(top_k=100)[:20] —— 候选池100，无 rerank",
                "arm3": "臂2 pool 前40 经 cross-encoder 重排截 top20",
            },
        },
        "arms": arms,
        "effects": effects,
        "details": details,
    }
    (OUT / "three_arm.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    md = ["# P1-3b rerank 严格三臂分离（聚焦 headroom 子集）\n",
          "零 API：本地检索 + 本地 cross-encoder；候选池均来自冻结 query_plan。"
          f"聚焦 {len(headroom_items)} 道 headroom 题（便于与 headroom.json / ceiling 交叉验证）。\n",
          f"打分 {len(pairs)} 对，耗时 {score_s}s（CPU，{result['meta']['ms_per_pair']} ms/对），"
          f"模型加载 {load_s}s。\n",
          "## 一、三臂结果（parent_unit FER@20 / strict FER@20 / nDCG@20）\n",
          "| 分组 | 臂1 基线(pool20) | 臂2 扩池(pool100) | 臂3 扩池+rerank |",
          "|---|---:|---:|---:|"]
    for grp, gname in (("overall", "overall"), ("single_doc", "单文档"), ("multihop", "多跳")):
        vals = []
        for k in ("arm1_baseline_pool20", "arm2_pool100_no_rerank", "arm3_pool100_plus_rerank"):
            m = arms[k][grp]
            vals.append(f"{m['parent_fer@20']:.4f} / {m['strict_fer@20']:.4f} / {m['ndcg@20']:.4f}")
        md.append(f"| {gname} | {' | '.join(vals)} |")
    md.append("\n## 二、效应分离\n")
    md.append("| 分组 | 纯扩池(臂2−臂1) parent | 纯 rerank(臂3−臂2) parent | 合计(臂3−臂1) parent |\n"
              "|---|---:|---:|---:|")
    for grp, gname in (("overall", "overall"), ("single_doc", "单文档"), ("multihop", "多跳")):
        e = effects[grp]
        md.append(f"| {gname} | "
                  f"{e['pure_pool_gain_arm2_minus_arm1']['parent_fer@20']:+.4f} | "
                  f"{e['pure_rerank_gain_arm3_minus_arm2']['parent_fer@20']:+.4f} | "
                  f"{e['total_gain_arm3_minus_arm1']['parent_fer@20']:+.4f} |")
    md.append("\n## 三、判定\n")
    e = effects["overall"]
    pr = e["pure_rerank_gain_arm3_minus_arm2"]["parent_fer@20"]
    sd = effects["single_doc"]["pure_rerank_gain_arm3_minus_arm2"]["parent_fer@20"]
    nd = e["pure_rerank_gain_arm3_minus_arm2"]["ndcg@20"]
    ok = pr > 0 and sd >= 0
    md.append(f"- 纯 rerank 对 parent FER@20 的独立增益：**{pr:+.4f}**；"
              f"单文档纯 rerank 增益：{sd:+.4f}；nDCG：{nd:+.4f}。\n")
    md.append(f"- 验收（臂3 相对臂2 有独立显著增益且单文档不回退）："
              f"**{'通过' if ok else '不通过'}**。\n")
    md.append("- 注：本实验聚焦 headroom 子集（基线必然失败题），绝对值为条件口径，"
              "用于效应归因，不代表全量 parent FER。全量折算见 RERANK_DECISION.md。\n")
    (OUT / "THREE_ARM_REPORT.md").write_text("\n".join(md), encoding="utf-8")
    print("arm1", arms["arm1_baseline_pool20"]["overall"], flush=True)
    print("arm2", arms["arm2_pool100_no_rerank"]["overall"], flush=True)
    print("arm3", arms["arm3_pool100_plus_rerank"]["overall"], flush=True)
    print("effects overall", effects["overall"], flush=True)
    print("wrote three_arm.json and THREE_ARM_REPORT.md", flush=True)


if __name__ == "__main__":
    main()
