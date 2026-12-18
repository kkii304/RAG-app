"""P2 步骤 3：当前生产配置「优化后」单臂 150 题（产品级前后对比的 after 臂）。

与冻结 v3 B（优化前基线）对比的口径：
- before：冻结 gold_v3_b_150/rag_outputs.jsonl 的答案（评测提示词 0cd7aac8、temp 0、
  max_tokens 900、预算 12000、PRF 开启检索）——多变量合并对比，不做单变量归因。
- after（本脚本）：当前生产全部落地参数——
  检索 = 冻结 query_plan 去掉 PRF query 的本地重放（零 API，rerank=none，coverage fusion 开）；
  上下文 = 真实 build_llm_context，CONTEXT_MAX_CHARS=32000；
  生成 = 生产 SYSTEM_PROMPT（773872df）+ build_payload，temp 0.1，max_tokens 2000。

两阶段：
  --phase retrieval  零 API：150 题 no_prf 检索重放 + prod_prf 重放保真校验（对冻结 retrieved）
  --phase generate   付费：150 次 deepseek 调用，cache/{id}.json 断点续跑，连续 3 错自动停

用法（须用主仓库 .venv，且通过环境变量指向主仓库 .env / data）：
    ZHIHUI_ENV_FILE="D:/知识库项目/.env" DATA_DIR="D:/知识库项目/data" \
      "D:/知识库项目/.venv/Scripts/python.exe" evaluation/scripts/opt_p2_prod_after.py --phase all
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import DEFAULT_SETTINGS  # noqa: E402
from app.context_builder import build_llm_context  # noqa: E402
from app.db import Database  # noqa: E402
from app.embeddings import embed_texts  # noqa: E402
from app.llm import SYSTEM_PROMPT, build_payload  # noqa: E402
from app.model_config import effective_settings  # noqa: E402
from evaluation.scripts.evaluate_b_retrieval import load_jsonl  # noqa: E402
from evaluation.scripts.opt_p2_prf_ablation import replay_top_k, to_retrieved  # noqa: E402
from evaluation.scripts.opt_p2_prod_context_ab import (  # noqa: E402
    post_chat_with_meta,
    prepare_evidence,
)
from evaluation.scripts.run_smoke import build_chunks  # noqa: E402

DS = ROOT / "evaluation/datasets/marxism_v3"
RUN = ROOT / "evaluation/results/gold_v3_b_150"
OUT = ROOT / "evaluation/results/opt_p2_prod_after"
WS = "4d51dd35-0c0b-40b2-8d14-fcb31c67597e"


def load_all_gold() -> dict[str, dict]:
    gold = {}
    for name in ("gold_v3.jsonl", "gold_v3_variants.jsonl"):
        for row in load_jsonl(DS / name):
            gold[row["id"]] = row
    return gold


def phase_retrieval(settings, gold: dict[str, dict], outs: dict[str, dict]) -> None:
    manifest = json.loads((DS / "dataset.json").read_text(encoding="utf-8"))
    documents = load_jsonl(DS / manifest["corpus_manifest"])
    chunks, warnings = build_chunks(
        dataset_dir=DS, manifest=manifest, documents=documents, settings=settings
    )
    print("chunks", len(chunks), "warnings", len(warnings), flush=True)
    ids = list(outs.keys())
    assert len(ids) == 150, len(ids)

    unique_queries: list[str] = []
    seen: set[str] = set()
    for qid in ids:
        plan = outs[qid].get("query_plan") or {}
        for q in plan.get("queries") or []:
            if q and q not in seen:
                seen.add(q)
                unique_queries.append(q)
    emb = embed_texts(unique_queries, settings, purpose="query")
    query_vectors = {
        q: emb.vectors[i] for i, q in enumerate(unique_queries) if i < len(emb.vectors)
    }
    print("queries", len(unique_queries), "embed_source", emb.source, flush=True)

    fidelity = {"exact_set": 0, "top10_prefix": 0, "overlap_sum": 0}
    prf_repro = {"checked": 0, "matched": 0, "mismatched_ids": []}
    no_prf_changed = 0
    rows = []
    for i, qid in enumerate(ids, start=1):
        plan = outs[qid].get("query_plan") or {}
        ev_prf, meta_prf = replay_top_k(settings, chunks, plan, True, query_vectors, emb.source)
        ev_no, _ = replay_top_k(settings, chunks, plan, False, query_vectors, emb.source)
        frozen_ids = [x["id"] for x in outs[qid]["retrieved"]]
        prf_ids = [x["id"] for x in ev_prf]
        no_ids = [x["id"] for x in ev_no]
        if set(prf_ids) == set(frozen_ids):
            fidelity["exact_set"] += 1
        if prf_ids[:10] == frozen_ids[:10]:
            fidelity["top10_prefix"] += 1
        fidelity["overlap_sum"] += len(set(prf_ids) & set(frozen_ids))
        if no_ids != prf_ids:
            no_prf_changed += 1
        if meta_prf.get("prf_reproduced") is not None:
            prf_repro["checked"] += 1
            if meta_prf["prf_reproduced"]:
                prf_repro["matched"] += 1
            else:
                prf_repro["mismatched_ids"].append(qid)
        rows.append({
            "id": qid,
            "retrieved": to_retrieved(ev_no),
            "query_plan": plan,
            "standalone_query": plan.get("standalone_query") or gold[qid]["question"],
        })
        if i % 25 == 0 or i == len(ids):
            print("replayed", i, "/", len(ids),
                  "exact_set", fidelity["exact_set"],
                  "prf_repro", prf_repro["matched"], "/", prf_repro["checked"], flush=True)

    with open(OUT / "top20_no_prf_150.jsonl", "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    meta = {
        "note": "当前生产检索重放（零 API）：冻结 query_plan 去掉 PRF query，150 题（125 核心 + 25 变体）",
        "n": len(ids),
        "chunks": len(chunks),
        "embedding_source": emb.source,
        "rerank_backend": settings.retrieval_rerank_backend,
        "coverage_fusion": settings.query_coverage_fusion_enabled,
        "replay_fidelity_prod_prf_vs_frozen": {
            "exact_set": fidelity["exact_set"],
            "top10_prefix": fidelity["top10_prefix"],
            "mean_overlap": round(fidelity["overlap_sum"] / len(ids), 3),
        },
        "prf_repro_check": prf_repro,
        "no_prf_changed_vs_prod_prf": no_prf_changed,
    }
    (OUT / "replay_fidelity.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print("retrieval done", json.dumps(meta["replay_fidelity_prod_prf_vs_frozen"]), flush=True)


def phase_generate(
    settings,
    gold: dict[str, dict],
    ids: list[str],
    dry_run: bool,
    max_tokens: int,
    temperature: float,
) -> None:
    assert settings.context_max_chars == 32000, settings.context_max_chars
    assert not settings.query_prf_enabled
    assert settings.retrieval_rerank_backend in {"", "none", "off"}
    no_prf = {r["id"]: r for r in load_jsonl(OUT / "top20_no_prf_150.jsonl")}
    parent_text = json.load(open(DS / "parent_text_snapshot.json", encoding="utf-8"))
    arm_dir = OUT / "arm_after"
    cache = arm_dir / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    prompt_sha = hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest()

    records, errors, consecutive_errors = [], [], 0
    for qid in ids:
        cache_path = cache / f"{qid}.json"
        if cache_path.exists():
            rec = json.loads(cache_path.read_text(encoding="utf-8"))
            if not rec.get("error"):
                records.append(rec)
                continue
        g, o = gold[qid], no_prf[qid]
        evidence = prepare_evidence(o, parent_text)
        blocks, info = build_llm_context(evidence, settings)
        payload = build_payload(settings, o["standalone_query"], blocks, history=[])
        payload["temperature"] = temperature
        payload["max_tokens"] = max_tokens
        user_content = payload["messages"][1]["content"]
        meta = {
            "id": qid,
            "arm": "after",
            "task_type": g.get("task_type"),
            "split": g.get("split"),
            "question": g["question"],
            "standalone_query": o["standalone_query"],
            "prompt_sha256": prompt_sha,
            "context_info": info,
            "n_blocks": len(blocks),
            "user_chars": len(user_content),
        }
        if dry_run:
            records.append(meta)
            print("dry", qid, g["task_type"], "blocks", len(blocks),
                  "chars", len(user_content), flush=True)
            continue
        t = time.perf_counter()
        usage_meta: dict = {}
        try:
            answer, usage_meta = post_chat_with_meta(settings, payload)
            model, err = settings.llm_model, None
            consecutive_errors = 0
        except Exception as exc:  # noqa: BLE001
            answer, model, err = "", None, f"{type(exc).__name__}: {exc}"
            errors.append({"id": qid, "error": err})
            consecutive_errors += 1
        rec = dict(meta)
        rec.update({
            "answer": answer,
            "model": model,
            "finish_reason": usage_meta.get("finish_reason"),
            "usage": usage_meta.get("usage"),
            "latency_ms": round((time.perf_counter() - t) * 1000, 1),
            "error": err,
        })
        if not err:
            cache_path.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
            records.append(rec)
        print("gen", qid, g["task_type"], "chars", len(answer),
              "finish", rec["finish_reason"], "ms", rec["latency_ms"],
              ("ERR " + err[:120]) if err else "", flush=True)
        if consecutive_errors >= 3:
            print("stop after 3 consecutive errors", flush=True)
            break

    if dry_run:
        total = sum(r["user_chars"] for r in records)
        print("dry summary n", len(records), "user_chars_total", total,
              "avg", round(total / len(records), 1) if records else 0, flush=True)
        return

    with open(arm_dir / "outputs_after.jsonl", "w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    meta = {
        "note": "P2 步骤3 当前生产配置 after 臂：no_prf 检索重放 + build_llm_context 32000 + 生产 SYSTEM_PROMPT + max_tokens 2000",
        "retrieval": "frozen query_plan minus PRF, local replay (zero API), rerank=none, coverage fusion on",
        "budget": settings.context_max_chars,
        "item_budget": settings.context_item_max_chars,
        "expand_parent": settings.context_expand_parent,
        "query_prf_enabled": settings.query_prf_enabled,
        "model": settings.llm_model,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "prompt": "app.llm.SYSTEM_PROMPT",
        "prompt_sha256": prompt_sha,
        "message_format": "production build_payload: <source id=... file=... location=...> + <question>",
        "n_requested": len(ids),
        "n_done": len(records),
        "errors": errors,
    }
    (arm_dir / "meta_after.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print("done n", len(records), "errors", len(errors), flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", choices=["retrieval", "generate", "all"], default="all")
    ap.add_argument("--ids", default="", help="explicit comma-separated ids for generate (probe/resume)")
    ap.add_argument("--max-tokens", type=int, default=2000)
    ap.add_argument("--temperature", type=float, default=0.1)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)

    gold = load_all_gold()
    outs = {r["id"]: r for r in load_jsonl(RUN / "rag_outputs.jsonl")}
    settings = effective_settings(Database(DEFAULT_SETTINGS.db_path), DEFAULT_SETTINGS, WS)
    print("settings: budget", settings.context_max_chars, "prf", settings.query_prf_enabled,
          "rerank", settings.retrieval_rerank_backend, "model", settings.llm_model, flush=True)

    if args.phase in {"retrieval", "all"}:
        phase_retrieval(settings, gold, outs)
    if args.phase in {"generate", "all"}:
        if args.ids:
            ids = [x.strip() for x in args.ids.split(",") if x.strip()]
            ids = [qid if qid in gold else f"gold3-{qid}" for qid in ids]
            assert all(qid in gold for qid in ids), ids
        else:
            ids = list(outs.keys())
        phase_generate(settings, gold, ids, args.dry_run, args.max_tokens, args.temperature)


if __name__ == "__main__":
    main()