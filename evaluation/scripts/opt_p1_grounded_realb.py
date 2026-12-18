"""P1-4 grounded 提示词复核：用真实 deepseek 重跑生成段（付费，仅 22 题）。

目的：验证零 API 初筛的正向信号（跨文档 +30pt）在真实 LLM 下是否成立。
- 复用冻结 B 的检索结果与送达证据（rag_outputs.jsonl 的 retrieved + query_plan），不重跑检索。
- 消息结构与 run_b_eval.py 完全一致（temperature=0.0, max_tokens=900, 问题+<evidence> 格式），
  唯一变量 = system prompt 换成候选版（candidate_prompt.txt）。
- 22 题 = 12 dev 问题题 + 10 adversarial 空白题（验证拒答硬约束）。
- 断点续跑（cache），结果写 results/opt_p1_grounded_ab/real_b/，不改冻结产物。

用法（须用 .venv）：
    .venv/Scripts/python.exe evaluation/scripts/opt_p1_grounded_realb.py
"""
from __future__ import annotations

import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in __import__("sys").path:
    __import__("sys").path.insert(0, str(ROOT))

from app.config import DEFAULT_SETTINGS  # noqa: E402
from app.db import Database  # noqa: E402
from app.llm import generate_chat  # noqa: E402
from app.model_config import effective_settings  # noqa: E402
from evaluation.scripts.evaluate_b_retrieval import load_jsonl  # noqa: E402

AB = ROOT / "evaluation/results/opt_p1_grounded_ab"
RUN = ROOT / "evaluation/results/gold_v3_b_150"
OUT = AB / "real_b"
CACHE = OUT / "cache"
WS = "4d51dd35-0c0b-40b2-8d14-fcb31c67597e"


def build_evidence_text(retrieved):
    """与 run_b_eval.py 的 evidence_text 构造完全一致（用 retrieved 的 text）。"""
    return "\n\n".join(
        f"[{item['source_id']}] {item['document_name']} · {item['location']}\n{item['text']}"
        for item in retrieved
    )


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    CACHE.mkdir(parents=True, exist_ok=True)
    settings = effective_settings(Database(DEFAULT_SETTINGS.db_path), DEFAULT_SETTINGS, WS)
    prompt = (AB / "candidate_prompt.txt").read_text(encoding="utf-8").strip()

    gold = {r["id"]: r for r in load_jsonl(ROOT / "evaluation/datasets/marxism_v3/gold_v3.jsonl")}
    outs = {r["id"]: r for r in load_jsonl(RUN / "rag_outputs.jsonl")}
    # 22 题清单：12 问题题 + 10 空白题（来自 generate_packets，保持同一样本）
    packets = load_jsonl(AB / "generate_packets.jsonl")
    ids = [p["id"] for p in packets]

    results, errors = [], []
    for qid in ids:
        cache_path = CACHE / f"{qid}.json"
        if cache_path.exists():
            results.append(json.loads(cache_path.read_text(encoding="utf-8")))
            print("cache", qid, flush=True)
            continue
        g, o = gold[qid], outs[qid]
        plan = o.get("query_plan") or {}
        standalone = plan.get("standalone_query") or g["question"]
        # 复现 run_b_eval 的送达证据：retrieved 项补 source_id
        retrieved = []
        for idx, item in enumerate(o["retrieved"], start=1):
            r = dict(item)
            r["source_id"] = f"S{idx}"
            retrieved.append(r)
        evidence_text = build_evidence_text(retrieved)
        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": f"问题：{standalone}\n\n<evidence>\n{evidence_text}\n</evidence>"},
        ]
        t = time.perf_counter()
        try:
            res = generate_chat(settings=settings, messages=messages, temperature=0.0, max_tokens=900)
            answer = res.answer
            err = None
        except Exception as exc:
            answer, err = "", f"{type(exc).__name__}: {exc}"
            errors.append({"id": qid, "error": err})
        rec = {
            "id": qid,
            "task_type": g["task_type"],
            "question": g["question"],
            "answer": answer,
            "model": res.model if not err else None,
            "latency_ms": round((time.perf_counter() - t) * 1000, 1),
            "error": err,
            "prompt_sha256": __import__("hashlib").sha256(prompt.encode()).hexdigest(),
        }
        cache_path.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
        results.append(rec)
        print("gen", qid, g["task_type"], "chars", len(answer), "ms", rec["latency_ms"],
              ("ERR " + err[:60]) if err else "", flush=True)

    with open(OUT / "real_b_outputs.jsonl", "w", encoding="utf-8") as f:
        for r in results:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    meta = {
        "note": "真实 deepseek 复核：冻结检索上下文 + 候选提示词，仅重跑生成段",
        "model": settings.llm_model,
        "prompt": "candidate_prompt.txt",
        "prompt_sha256": __import__("hashlib").sha256(prompt.encode()).hexdigest(),
        "baseline_prompt_sha256": "0cd7aac8fab743ea2a78c10a037664630badaafdd63f3bce06a428bab37aeddf",
        "n": len(results), "errors": errors,
    }
    (OUT / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print("done", len(results), "errors", len(errors), flush=True)


if __name__ == "__main__":
    main()
