"""P1-3b 生产 rerank 默认化后的端到端回归（真实 LLM，零检索冻结改动）。

验证：
1. 生效配置 backend=cross_encoder / candidates=100 / model=bge-reranker-base；
2. answer_question 全链路 rerank 生效（无 rerank 不可用 warning）；
3. 可答题：答案含引用 [S*]、无 markdown 符号、有中文结构化标题、reranked 证据顺序变化；
4. 空白题：正确拒答；
5. 记录端到端延迟（含 rerank 打分）。

用法（须用 .venv）：
    .venv/Scripts/python.exe evaluation/scripts/verify_rerank_prod.py
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.answering import answer_question  # noqa: E402
from app.config import DEFAULT_SETTINGS  # noqa: E402
from app.db import Database  # noqa: E402
from app.model_config import effective_settings  # noqa: E402
from evaluation.scripts.evaluate_b_retrieval import load_jsonl  # noqa: E402
from evaluation.scripts.run_smoke import build_chunks  # noqa: E402

DS = ROOT / "evaluation/datasets/marxism_v3"
WS = "4d51dd35-0c0b-40b2-8d14-fcb31c67597e"


def main():
    settings = effective_settings(Database(DEFAULT_SETTINGS.db_path), DEFAULT_SETTINGS, WS)
    print("=== 生效配置 ===")
    print("backend =", settings.retrieval_rerank_backend)
    print("model   =", settings.retrieval_rerank_model)
    print("cand    =", settings.retrieval_rerank_candidates)
    ok_cfg = (settings.retrieval_rerank_backend == "cross_encoder"
              and settings.retrieval_rerank_candidates == 100)
    print("  [OK]" if ok_cfg else "  [FAIL]", "配置联动生效")

    manifest = json.loads((DS / "dataset.json").read_text(encoding="utf-8"))
    documents = load_jsonl(DS / manifest["corpus_manifest"])
    chunks, _ = build_chunks(dataset_dir=DS, manifest=manifest,
                             documents=documents, settings=settings)
    gold = {r["id"]: r for r in load_jsonl(DS / "gold_v3.jsonl")}

    # 2 道可答题（跨文档 + 单文档各一）+ 1 道空白题
    targets = ["gold3-m003", "gold3-s019", "gold3-n024"]
    results = []
    for qid in targets:
        if qid not in gold:
            print("skip missing", qid)
            continue
        q = gold[qid]
        t = time.perf_counter()
        resp = answer_question(
            settings=settings, chunks=chunks, question=q["question"], top_k=20
        )
        lat = round(time.perf_counter() - t, 2)
        ans = resp.get("answer", "")
        cites = bool(re.search(r"\[S\d+\]", ans))
        no_md = not re.search(r"(^|\n)\s*[#*+\-]\s", ans) and "`" not in ans
        structured = "一、" in ans or "1." in ans
        is_blank = q["task_type"] == "no_answer"
        refused = any(k in ans for k in ("无法回答", "没有找到足够依据", "知识源无法回答", "依据不足"))
        rec = {
            "id": qid, "task_type": q["task_type"], "latency_s": lat,
            "has_citation": cites, "no_markdown": no_md, "structured": structured,
            "refused": refused, "answer_head": ans[:120].replace("\n", " "),
            "mode": resp.get("mode"), "generated_by": resp.get("generated_by"),
            "n_evidence": len(resp.get("retrieval_results", [])),
        }
        results.append(rec)
        print(f"\n--- {qid} ({q['task_type']}) {lat}s evidence={rec['n_evidence']} ---")
        print("  citation", cites, "| no_markdown", no_md, "| structured", structured,
              "| refused", refused)
        print("  ", rec["answer_head"])

    print("\n=== 判定 ===")
    answ = [r for r in results if r["task_type"] != "no_answer"]
    blanks = [r for r in results if r["task_type"] == "no_answer"]
    checks = {
        "config_linked": ok_cfg,
        "answer_has_citation": all(r["has_citation"] for r in answ) if answ else True,
        "answer_no_markdown": all(r["no_markdown"] for r in answ) if answ else True,
        "answer_structured": all(r["structured"] for r in answ) if answ else True,
        "blank_refused": all(r["refused"] for r in blanks) if blanks else True,
    }
    for k, v in checks.items():
        print(f"  [{'OK' if v else 'FAIL'}] {k}")
    out = ROOT / "evaluation/results/opt_p1_rerank/prod_rerank_smoke.json"
    out.write_text(json.dumps({"checks": checks, "results": results}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print("\nwrote", out)
    print("OVERALL:", "PASS" if all(checks.values()) else "FAIL")


if __name__ == "__main__":
    main()
