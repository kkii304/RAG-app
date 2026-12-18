"""rerank 默认化前后延迟对照：同一批题，测 prepare_answer_context 耗时（零 API，不调 LLM）。

- 旧配置：settings 覆盖 backend=none, candidates=20
- 新配置：settings 覆盖 backend=cross_encoder, candidates=100（模型本地权重）
- 测 N 题的 prepare_answer_context 端到端（检索融合 + rerank），p50/p95/均值。

LLM 生成耗时两臂相同，故不重复调用；总端到端增量 = 此处增量。
结果写 results/opt_p1_rerank/rerank_latency.json。

用法（须用 .venv）：
    .venv/Scripts/python.exe evaluation/scripts/verify_rerank_latency.py
"""
from __future__ import annotations

import json
import sys
import time
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.answering import prepare_answer_context  # noqa: E402
from app.config import DEFAULT_SETTINGS  # noqa: E402
from app.db import Database  # noqa: E402
from app.model_config import effective_settings  # noqa: E402
from evaluation.scripts.evaluate_b_retrieval import load_jsonl  # noqa: E402
from evaluation.scripts.run_smoke import build_chunks  # noqa: E402

DS = ROOT / "evaluation/datasets/marxism_v3"
OUT = ROOT / "evaluation/results/opt_p1_rerank"
WORKSPACE = "4d51dd35-0c0b-40b2-8d14-fcb31c67597e"
N = 8


def pct(xs, q):
    s = sorted(xs)
    k = min(len(s) - 1, int(round((len(s) - 1) * q)))
    return round(s[k], 3)


def main():
    settings = effective_settings(Database(DEFAULT_SETTINGS.db_path), DEFAULT_SETTINGS, WORKSPACE)
    manifest = json.loads((DS / "dataset.json").read_text(encoding="utf-8"))
    documents = load_jsonl(DS / manifest["corpus_manifest"])
    chunks, _ = build_chunks(dataset_dir=DS, manifest=manifest,
                             documents=documents, settings=settings)
    gold = load_jsonl(DS / "gold_v3.jsonl")
    questions = [r["question"] for r in gold if r["task_type"] != "no_answer"][:N]

    old_settings = replace(settings, retrieval_rerank_backend="none",
                           retrieval_rerank_candidates=20)
    new_settings = replace(settings, retrieval_rerank_backend="cross_encoder",
                           retrieval_rerank_candidates=100)

    def measure(cfg, label):
        # 预热一次（加载模型 / 缓存），不计入统计——对应生产服务已预热状态
        prepare_answer_context(settings=cfg, chunks=chunks, question=questions[0], top_k=20)
        lat = []
        for q in questions:
            t = time.perf_counter()
            prepare_answer_context(settings=cfg, chunks=chunks, question=q, top_k=20)
            lat.append(round(time.perf_counter() - t, 3))
        stat = {"n": len(lat), "mean_s": round(sum(lat) / len(lat), 3),
                "p50_s": pct(lat, 0.5), "p95_s": pct(lat, 0.95),
                "min_s": min(lat), "max_s": max(lat), "per_query_s": lat}
        print(label, stat, flush=True)
        return stat

    print("measuring OLD (backend=none, candidates=20)...", flush=True)
    old = measure(old_settings, "OLD")
    print("measuring NEW (backend=cross_encoder, candidates=100)...", flush=True)
    new = measure(new_settings, "NEW")
    result = {
        "meta": {"note": "rerank 默认化延迟对照：prepare_answer_context（检索+rerank，不含 LLM 生成），零 API",
                 "n_questions": N, "warmed_up": True},
        "old_no_rerank": old, "new_with_rerank": new,
        "delta_mean_s": round(new["mean_s"] - old["mean_s"], 3),
        "delta_p95_s": round(new["p95_s"] - old["p95_s"], 3),
    }
    (OUT / "rerank_latency.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("wrote rerank_latency.json", flush=True)
    print("DELTA mean_s", result["delta_mean_s"], "p95_s", result["delta_p95_s"], flush=True)


if __name__ == "__main__":
    main()
