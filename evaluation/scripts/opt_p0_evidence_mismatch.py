"""P0 根因诊断：全证据召回低，是检索失败还是证据标注/切块错配？（零 API）

假设：gold 的 required chunk_id 指向某个特定块，但同一证据文本可能落在相邻块，
或检索到了同一文档/同一小节的其它块，导致"语义上找到了、按 chunk_id 判定却算没召回"。

方法：对每个"未召回"的 required chunk，取其 evidence_text，在冻结 B 输出的 retrieved
文本的父子块里做字符级包含/高重叠匹配，统计：
- exact_in_retrieved: 证据句原文在检索到的块里
- same_document: 检索结果里有同 document_id 的块
- fuzzy_overlap: 证据句与检索块有较长公共子串

输出错配比例，判断 FER@20 是否被低估（数据标注问题）还是真实检索问题。
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evaluation.scripts.evaluate_b_retrieval import load_jsonl, required_chunks  # noqa: E402

DS = ROOT / "evaluation/datasets/marxism_v3"
RUN = ROOT / "evaluation/results/gold_v3_b_150"
OUT = ROOT / "evaluation/results/opt_p0_k_sweep"


def norm(s: str) -> str:
    return "".join(c for c in (s or "") if c not in " \t\n\r\xa0　")


def longest_common_substr(a: str, b: str) -> int:
    # 仅需判断是否有较长公共子串，用滑动窗口近似（取证据句 20 字片段是否出现在检索文本）
    if len(a) < 20:
        return len(a) if a in b else 0
    step = 10
    hit = 0
    for i in range(0, len(a) - 20 + 1, step):
        if a[i:i + 20] in b:
            hit += 20
    return hit


def main():
    gold = {r["id"]: r for r in load_jsonl(DS / "gold_v3.jsonl")}
    outputs = {r["id"]: r for r in load_jsonl(RUN / "rag_outputs.jsonl")}
    stat = Counter()
    examples = []
    total_missing = 0

    for qid, row in gold.items():
        if row["task_type"] == "no_answer":
            continue
        out = outputs.get(qid)
        if not out:
            continue
        retrieved_ids = {x["id"] for x in out["retrieved"]}
        retrieved_text = norm("".join(x.get("text", "") for x in out["retrieved"]))
        retrieved_docs = {x["document_id"] for x in out["retrieved"]}
        req = required_chunks(row)
        missing = req - retrieved_ids
        total_missing += len(missing)
        # 证据文本按 document_id 分组
        ev_by_doc = {}
        for ev in row.get("evidence", []):
            if ev.get("document_id") in {c.split(":")[0] for c in missing}:
                ev_by_doc.setdefault(ev["document_id"], []).append(norm(ev.get("evidence_text", "")))
        for cid in missing:
            doc = cid.split(":")[0]
            texts = ev_by_doc.get(doc, [])
            if any(t and t in retrieved_text for t in texts):
                stat["exact_in_retrieved_text"] += 1
                cls = "exact_in_retrieved_text"
            elif doc in retrieved_docs:
                # 同文档被检索到，检查公共子串
                lcs = max((longest_common_substr(t, retrieved_text) for t in texts), default=0)
                if lcs >= 40:
                    stat["fuzzy_overlap_same_doc"] += 1
                    cls = "fuzzy_overlap_same_doc"
                else:
                    stat["same_doc_no_text"] += 1
                    cls = "same_doc_no_text"
            else:
                stat["doc_not_retrieved"] += 1
                cls = "doc_not_retrieved"
            if len(examples) < 25:
                examples.append({"qid": qid, "chunk": cid, "class": cls,
                                 "question": row["question"][:55]})

    report = {
        "meta": {"note": "对 FER@20 未召回的 required chunk 做文本级匹配，区分真检索失败与标注/切块错配",
                 "total_missing_required_chunks": total_missing},
        "classes": dict(stat),
        "rates": {k: round(v / total_missing, 4) for k, v in stat.items()} if total_missing else {},
        "examples": examples,
    }
    with open(OUT / "evidence_mismatch_results.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print("total missing", total_missing, "classes", dict(stat), flush=True)
    print("rates", report["rates"], flush=True)


if __name__ == "__main__":
    main()
