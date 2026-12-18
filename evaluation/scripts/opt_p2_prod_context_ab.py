"""P2 步骤 1：真实送模上下文预算 A/B（付费，deepseek，仅重跑生成段）。

设计（一次只改一个变量）：
- 复用冻结 B 的检索结果（rag_outputs.jsonl 的 retrieved + query_plan.standalone_query），不重跑检索。
- 用真实 `app.context_builder.build_llm_context` + 生产 `app.llm.generate_with_llm`
  （SYSTEM_PROMPT hash 773872df，temperature=0.1，max_tokens=900，`<source>`/`<question>` 消息格式），
  即生产回答链路的真实送模形态。
- 唯一变量：`context_max_chars` —— 臂 A = 12000（生产现状），臂 B = 32000（top20 父块基本全送达）。
- 断点续跑（每臂 cache/{id}.json，仅无 error 时落盘）；不改任何冻结产物。
- 默认 `--set screen` = dev 可答题 38 + 10 道空白题（复用 P1-4 同一样本，检验拒答硬约束）；
  `--set full` = 冻结 150 题全部（125 核心 + 25 口语变体）。

用法（须用主仓库 .venv，且通过环境变量指向主仓库 .env / data）：
    ZHIHUI_ENV_FILE="D:/知识库项目/.env" DATA_DIR="D:/知识库项目/data" \
      "D:/知识库项目/.venv/Scripts/python.exe" evaluation/scripts/opt_p2_prod_context_ab.py \
      --arms A,B --set screen
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import DEFAULT_SETTINGS  # noqa: E402
from app.context_builder import build_llm_context  # noqa: E402
from app.db import Database  # noqa: E402
from app.llm import LlmUnavailable, SYSTEM_PROMPT, build_payload, llm_configured, redact_secret  # noqa: E402
from app.model_config import effective_settings  # noqa: E402
from evaluation.scripts.evaluate_b_retrieval import load_jsonl  # noqa: E402

DATA = ROOT / "evaluation/datasets/marxism_v3"
RUN = ROOT / "evaluation/results/gold_v3_b_150"
OUT = ROOT / "evaluation/results/opt_p2_prod_context"
P1_AB = ROOT / "evaluation/results/opt_p1_grounded_ab"
WS = "4d51dd35-0c0b-40b2-8d14-fcb31c67597e"

ARMS = {
    "A": {"budget": 12000, "name": "prod_12000"},
    "B": {"budget": 32000, "name": "prod_32000"},
}


def load_all_gold() -> tuple[dict[str, dict], set[str]]:
    gold, core_ids = {}, set()
    for name in ("gold_v3.jsonl", "gold_v3_variants.jsonl"):
        for row in load_jsonl(DATA / name):
            gold[row["id"]] = row
            if name == "gold_v3.jsonl":
                core_ids.add(row["id"])
    return gold, core_ids


def selection(mode: str, gold: dict[str, dict], core_ids: set[str], outs: dict[str, dict]) -> list[str]:
    if mode == "screen":
        ids = [
            qid for qid, g in gold.items()
            if qid in core_ids and g.get("split") == "dev"
            and g.get("task_type") in {"single_doc_fact", "multihop"}
        ]
        packets = load_jsonl(P1_AB / "generate_packets.jsonl")
        blank_ids = [p["id"] for p in packets if p.get("task_type") == "no_answer"]
        for qid in blank_ids:
            assert gold[qid]["task_type"] == "no_answer", qid
        ids = ids + blank_ids
    elif mode == "full":
        ids = list(gold.keys())
    else:
        raise ValueError(mode)
    missing = [qid for qid in ids if qid not in outs]
    assert not missing, f"missing rag_outputs: {missing[:5]}"
    return ids


def prepare_evidence(out: dict, parent_text_snapshot: dict[str, str]) -> list[dict]:
    evidence = []
    for item in out["retrieved"]:
        ev = dict(item)
        ev["parent_text"] = parent_text_snapshot.get(item["id"], "")
        evidence.append(ev)
    return evidence


def post_chat_with_meta(settings, payload: dict) -> tuple[str, dict]:
    """与 app.llm._post_chat_payload 同一 POST 形态，额外返回 finish_reason / usage。"""
    if not llm_configured(settings):
        raise LlmUnavailable("未配置大模型")
    request = urllib.request.Request(
        f"{settings.llm_base_url}/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {settings.llm_api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=settings.llm_timeout_seconds) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:500]
        raise LlmUnavailable(
            redact_secret(f"模型服务返回错误 {exc.code}: {body}", settings.llm_api_key)
        ) from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise LlmUnavailable(
            redact_secret(f"模型服务暂不可用：{exc}", settings.llm_api_key)
        ) from exc
    try:
        choice = data["choices"][0]
        content = choice["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LlmUnavailable("模型返回格式不正确") from exc
    if not isinstance(content, str) or not content.strip():
        raise LlmUnavailable("模型没有返回有效内容")
    meta = {
        "finish_reason": choice.get("finish_reason"),
        "usage": data.get("usage"),
    }
    return content.strip(), meta


def run_arm(
    arm: str,
    ids: list[str],
    gold: dict[str, dict],
    outs: dict[str, dict],
    parent_text_snapshot: dict[str, str],
    settings,
    dry_run: bool,
    out_root: Path,
    max_tokens: int,
    temperature: float,
) -> None:
    arm_dir = out_root / ARM_DIRS[arm]
    cache = arm_dir / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    arm_settings = dataclasses.replace(settings, context_max_chars=ARMS[arm]["budget"])
    prompt_sha = hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest()

    records, errors, consecutive_errors = [], [], 0
    for qid in ids:
        cache_path = cache / f"{qid}.json"
        if cache_path.exists():
            rec = json.loads(cache_path.read_text(encoding="utf-8"))
            if not rec.get("error"):
                records.append(rec)
                continue
        g, o = gold[qid], outs[qid]
        plan = o.get("query_plan") or {}
        standalone = plan.get("standalone_query") or g["question"]
        evidence = prepare_evidence(o, parent_text_snapshot)
        blocks, info = build_llm_context(evidence, arm_settings)
        payload = build_payload(arm_settings, standalone, blocks, history=[])
        payload["temperature"] = temperature
        payload["max_tokens"] = max_tokens
        user_content = payload["messages"][1]["content"]
        meta = {
            "id": qid,
            "arm": arm,
            "arm_name": ARMS[arm]["name"],
            "budget": ARMS[arm]["budget"],
            "task_type": g.get("task_type"),
            "split": g.get("split"),
            "question": g["question"],
            "standalone_query": standalone,
            "prompt_sha256": prompt_sha,
            "context_info": info,
            "n_blocks": len(blocks),
            "user_chars": len(user_content),
        }
        if dry_run:
            records.append(meta)
            print("dry", arm, qid, g["task_type"], "blocks", len(blocks), "chars", len(user_content),
                  flush=True)
            continue
        t = time.perf_counter()
        usage_meta: dict = {}
        try:
            answer, usage_meta = post_chat_with_meta(arm_settings, payload)
            model, err = arm_settings.llm_model, None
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
        print("gen", arm, qid, g["task_type"], "chars", len(answer),
              "finish", rec["finish_reason"], "ms", rec["latency_ms"],
              ("ERR " + err[:120]) if err else "", flush=True)
        if consecutive_errors >= 3:
            print("stop arm", arm, "after 3 consecutive errors", flush=True)
            break

    if dry_run:
        total_chars = sum(r["user_chars"] for r in records)
        print("dry summary", arm, "n", len(records), "user_chars_total", total_chars,
              "avg", round(total_chars / len(records), 1) if records else 0, flush=True)
        return

    with open(arm_dir / f"outputs_{arm}.jsonl", "w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    meta = {
        "note": "P2 步骤1 送模上下文预算 A/B：冻结检索 + 真实 build_llm_context + 生产 SYSTEM_PROMPT/消息格式，仅改 context_max_chars",
        "arm": arm,
        "arm_name": ARMS[arm]["name"],
        "budget": ARMS[arm]["budget"],
        "item_budget": arm_settings.context_item_max_chars,
        "expand_parent": arm_settings.context_expand_parent,
        "model": arm_settings.llm_model,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "production_max_tokens": 900,
        "prompt": "app.llm.SYSTEM_PROMPT",
        "prompt_sha256": prompt_sha,
        "message_format": "production build_payload: <source id=... file=... location=...> + <question>",
        "dataset": "marxism_v3 frozen rag_outputs (generation-only re-run)",
        "n_requested": len(ids),
        "n_done": len(records),
        "errors": errors,
    }
    (arm_dir / f"meta_{arm}.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print("done", arm, "n", len(records), "errors", len(errors), flush=True)


ARM_DIRS = {"A": "arm_A_12000", "B": "arm_B_32000"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arms", default="A,B")
    ap.add_argument("--set", dest="mode", choices=["screen", "full"], default="screen")
    ap.add_argument("--ids", default="", help="explicit comma-separated ids (overrides --set)")
    ap.add_argument("--subdir", default="", help="output subdirectory under OUT (e.g. screen_mt2000)")
    ap.add_argument("--max-tokens", type=int, default=900, help="output cap; production hardcodes 900")
    ap.add_argument("--temperature", type=float, default=0.1)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    out_root = OUT / args.subdir if args.subdir else OUT
    out_root.mkdir(parents=True, exist_ok=True)

    gold, core_ids = load_all_gold()
    outs = {r["id"]: r for r in load_jsonl(RUN / "rag_outputs.jsonl")}
    parent_text_snapshot = json.load(open(DATA / "parent_text_snapshot.json", encoding="utf-8"))
    if args.ids:
        ids = [x.strip() for x in args.ids.split(",") if x.strip()]
        ids = [qid if qid in gold else f"gold3-{qid}" for qid in ids]
        missing = [qid for qid in ids if qid not in gold or qid not in outs]
        assert not missing, f"unknown ids: {missing}"
    else:
        ids = selection(args.mode, gold, core_ids, outs)
    base = effective_settings(Database(DEFAULT_SETTINGS.db_path), DEFAULT_SETTINGS, WS)
    print("selection", args.mode, "n", len(ids), "model", base.llm_model,
          "budget_base", base.context_max_chars, "item", base.context_item_max_chars,
          "expand", base.context_expand_parent,
          "max_tokens", args.max_tokens, "temperature", args.temperature,
          "out_root", out_root, flush=True)
    for arm in [a.strip() for a in args.arms.split(",") if a.strip()]:
        run_arm(arm, ids, gold, outs, parent_text_snapshot, base, args.dry_run, out_root,
                args.max_tokens, args.temperature)


if __name__ == "__main__":
    main()
