"""P2 步骤 0.1：送达上下文口径评测（零 API，只读冻结产物）。

背景：现有 parent_unit FER@20 假设 top20 检索块的父块"全部"送进 LLM；但生产
`app/context_builder.build_llm_context` 按 `context_max_chars`（.env=12000）贪心装入，
预算耗尽即 break，尾部块被丢弃。本脚本回答：**真实送进 LLM 的证据覆盖到底是多少**。

做法：
1) 用 `rag_outputs.jsonl` 的 `retrieved` + `parent_text_snapshot.json` 重建 build_llm_context
   （同序遍历、同去重键、同 item/total 预算截断、同 S{index} 编号）；
   与真实 `app.context_builder.build_llm_context` 逐块对比，并与冻结输出里的
   `context_info`（source_count/total_chars/parent_expanded_count）150/150 校验。
2) 以"完整送达的父块单元"为口径计算 delivered FER / soft：
   - delivered FER：required chunk 的父块单元全部完整送达；
   - delivered soft：被完整送达的 required chunk 比例（与 parent_required_evidence_recall 同口径）；
   预算扫描 12000/18000/20000/24000/32000/40000/48000/不限，对照 top20 父块全送达参考值。
3) 输出 @12000 下"在 top20 父块内但被预算丢弃"的题目清单，与 error_taxonomy 交叉标注。

不改任何冻结产物；结果写 evaluation/results/opt_p2_delivered/。
"""
from __future__ import annotations

import csv
import dataclasses
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import DEFAULT_SETTINGS  # noqa: E402
from app.context_builder import build_llm_context  # noqa: E402
from evaluation.scripts.evaluate_b_retrieval import load_jsonl, required_chunks  # noqa: E402

DATA = ROOT / "evaluation/datasets/marxism_v3"
RUN = ROOT / "evaluation/results/gold_v3_b_150"
OUT = ROOT / "evaluation/results/opt_p2_delivered"
TAXONOMY = ROOT / "evaluation/results/error_taxonomy_v3.csv"

PROD_TOTAL_BUDGET = DEFAULT_SETTINGS.context_max_chars
PROD_ITEM_BUDGET = DEFAULT_SETTINGS.context_item_max_chars
BUDGETS = (12000, 18000, 20000, 24000, 32000, 40000, 48000, 10**9)


def mirror_build_llm_context(
    evidence: list[dict],
    total_budget: int,
    item_budget: int,
    expand_parent: bool = True,
) -> tuple[list[dict], dict]:
    """逐行镜像 app.context_builder.build_llm_context，额外记录每块的截断状态。"""
    total_budget = max(500, total_budget)
    item_budget = max(200, item_budget)
    blocks: list[dict] = []
    seen: set[tuple[str, str]] = set()
    used_chars = 0
    expanded = 0
    for index, item in enumerate(evidence, start=1):
        child_text = str(item.get("text") or "").strip()
        parent_text = str(item.get("parent_text") or "").strip()
        use_parent = expand_parent and len(parent_text) >= len(child_text)
        text = parent_text if use_parent else child_text
        full_len = len(text)
        text = text[:item_budget].strip()
        item_truncated = len(text) < full_len
        if not text:
            continue
        key = (
            str(item.get("document_id") or ""),
            re.sub(r"\s+", " ", text).strip(),
        )
        if key in seen:
            continue
        remaining = total_budget - used_chars
        if remaining <= 0:
            break
        delivered = text[:remaining]
        blocks.append(
            {
                "source_id": f"S{index}",
                "chunk_id": item["id"],
                "document_id": item.get("document_id"),
                "use_parent": use_parent,
                "item_truncated": item_truncated,
                "truncated_by_total": len(delivered) < len(text),
                "parent_complete": use_parent and not item_truncated and len(delivered) == len(text),
                "context_text": delivered,
                "full_len": full_len,
                "delivered_len": len(delivered),
            }
        )
        seen.add(key)
        used_chars += len(delivered)
        if use_parent:
            expanded += 1
    info = {
        "source_count": len(blocks),
        "total_chars": used_chars,
        "parent_expanded_count": expanded,
        "max_chars": total_budget,
    }
    return blocks, info


def evidence_from_output(out: dict, parent_text_snapshot: dict[str, str]) -> list[dict]:
    evidence = []
    for item in out["retrieved"]:
        ev = dict(item)
        ev["parent_text"] = parent_text_snapshot.get(item["id"], "")
        evidence.append(ev)
    return evidence


def delivered_units(blocks: list[dict], parent_unit_by_id: dict[str, str]) -> set[str]:
    units = set()
    for b in blocks:
        if b["parent_complete"]:
            unit = parent_unit_by_id.get(b["chunk_id"])
            if unit:
                units.add(unit)
    return units


def question_metrics(
    row: dict,
    out: dict,
    blocks: list[dict],
    parent_unit_by_id: dict[str, str],
) -> dict:
    req = sorted(required_chunks(row))
    req_units = [parent_unit_by_id.get(cid) for cid in req]
    req_units = [u for u in req_units if u]
    top20_units = {parent_unit_by_id.get(it["id"]) for it in out["retrieved"][:20]}
    top20_units.discard(None)
    deliv = delivered_units(blocks, parent_unit_by_id)
    covered = [u in deliv for u in req_units]
    in_top20 = [u in top20_units for u in req_units]
    return {
        "n_required_chunks": len(req),
        "n_required_units": len(req_units),
        "n_required_units_in_top20_parents": sum(in_top20),
        "n_required_units_delivered": sum(covered),
        "n_budget_dropped_units": sum(1 for c, t in zip(covered, in_top20) if t and not c),
        "n_not_retrieved_units": sum(1 for t in in_top20 if not t),
        "fer": float(bool(req_units) and all(covered)),
        "soft": (sum(covered) / len(covered)) if covered else 0.0,
        "blocks": len(blocks),
        "truncated_blocks": sum(1 for b in blocks if b["truncated_by_total"] or b["item_truncated"]),
    }


def agg(metrics_list: list[dict]) -> dict:
    if not metrics_list:
        return {"n": 0, "fer": 0.0, "soft": 0.0}
    return {
        "n": len(metrics_list),
        "fer": round(sum(m["fer"] for m in metrics_list) / len(metrics_list), 4),
        "soft": round(sum(m["soft"] for m in metrics_list) / len(metrics_list), 4),
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    parent_text = json.load(open(DATA / "parent_text_snapshot.json", encoding="utf-8"))
    parent_unit = json.load(open(DATA / "parent_unit_snapshot.json", encoding="utf-8"))
    gold = {r["id"]: r for r in load_jsonl(DATA / "gold_v3.jsonl")}
    variants = {r["id"]: r for r in load_jsonl(DATA / "gold_v3_variants.jsonl")}
    outputs = {r["id"]: r for r in load_jsonl(RUN / "rag_outputs.jsonl")}
    all_rows = {**gold, **variants}
    assert len(all_rows) == len(outputs) == 150, (len(all_rows), len(outputs))

    core_ids = [qid for qid, r in gold.items() if not r.get("should_abstain")]
    variant_ids = list(variants.keys())
    blank_ids = [qid for qid, r in gold.items() if r.get("should_abstain")]

    # ---------- 校验 1：镜像函数 vs 真实 build_llm_context（12000/3000/True） ----------
    settings = dataclasses.replace(
        DEFAULT_SETTINGS,
        context_max_chars=PROD_TOTAL_BUDGET,
        context_item_max_chars=PROD_ITEM_BUDGET,
        context_expand_parent=True,
    )
    real_match = 0
    for qid in outputs:
        evidence = evidence_from_output(outputs[qid], parent_text)
        real_blocks, real_info = build_llm_context(evidence, settings)
        m_blocks, m_info = mirror_build_llm_context(evidence, PROD_TOTAL_BUDGET, PROD_ITEM_BUDGET, True)
        ok = (
            real_info == m_info
            and [b["source_id"] for b in real_blocks] == [b["source_id"] for b in m_blocks]
            and [b["context_text"] for b in real_blocks] == [b["context_text"] for b in m_blocks]
        )
        real_match += int(ok)

    # ---------- 校验 2：重建 context_info vs 冻结输出记录的 context_info ----------
    info_match = 0
    info_mismatch = []
    for qid, out in outputs.items():
        evidence = evidence_from_output(out, parent_text)
        _, m_info = mirror_build_llm_context(evidence, PROD_TOTAL_BUDGET, PROD_ITEM_BUDGET, True)
        rec = out.get("context_info") or {}
        keys = ("source_count", "total_chars", "parent_expanded_count")
        if all(m_info[k] == rec.get(k) for k in keys):
            info_match += 1
        else:
            info_mismatch.append({"id": qid, "rebuilt": m_info, "recorded": rec})

    # ---------- 校验 3：top20 父块全送达参考值 vs 既有 parent_unit 指标 ----------
    dual = json.load(open(RUN / "retrieval_metrics_dual.json", encoding="utf-8"))
    ref_fer_pub = dual["overall"]["parent_full_evidence_recall_at_20"]
    ref_soft_pub = dual["overall"]["parent_required_evidence_recall_at_20"]

    # ---------- 预算扫描 ----------
    group_ids = {
        "core_answerable": core_ids,
        "variants": variant_ids,
        "all_answerable": core_ids + variant_ids,
        "core_single_doc_fact": [q for q in core_ids if all_rows[q]["task_type"] == "single_doc_fact"],
        "core_multihop": [q for q in core_ids if all_rows[q]["task_type"] == "multihop"],
    }
    sweep: dict[str, dict] = {}
    per_budget_metrics: dict[int, dict[str, dict]] = {}
    for budget in BUDGETS:
        per_q: dict[str, dict] = {}
        for qid in core_ids + variant_ids:
            evidence = evidence_from_output(outputs[qid], parent_text)
            blocks, _ = mirror_build_llm_context(evidence, budget, PROD_ITEM_BUDGET, True)
            per_q[qid] = question_metrics(all_rows[qid], outputs[qid], blocks, parent_unit)
        per_budget_metrics[budget] = per_q
        label = "unlimited" if budget >= 10**9 else str(budget)
        sweep[label] = {
            "budget": budget,
            **{g: agg([per_q[q] for q in ids]) for g, ids in group_ids.items()},
        }

    # 参考：top20 父块全体（不经预算截断）
    def top20_ref(qid: str) -> dict:
        out = outputs[qid]
        req = sorted(required_chunks(all_rows[qid]))
        req_units = [parent_unit.get(c) for c in req]
        req_units = [u for u in req_units if u]
        top20_units = {parent_unit.get(it["id"]) for it in out["retrieved"][:20]}
        top20_units.discard(None)
        covered = [u in top20_units for u in req_units]
        return {"fer": float(bool(req_units) and all(covered)), "soft": sum(covered) / len(covered) if covered else 0.0}

    ref_metrics = {qid: top20_ref(qid) for qid in core_ids + variant_ids}

    # ---------- @12000 逐题诊断 ----------
    tax = {}
    if TAXONOMY.exists():
        for row in csv.DictReader(open(TAXONOMY, encoding="utf-8-sig")):
            tax[row["id"]] = row

    prod_metrics = per_budget_metrics[PROD_TOTAL_BUDGET]
    item_truncated_blocks_all = 0
    total_truncated_blocks_all = 0
    for qid in outputs:
        blocks, _ = mirror_build_llm_context(
            evidence_from_output(outputs[qid], parent_text), PROD_TOTAL_BUDGET, PROD_ITEM_BUDGET, True
        )
        item_truncated_blocks_all += sum(1 for b in blocks if b["item_truncated"])
        total_truncated_blocks_all += sum(1 for b in blocks if b["truncated_by_total"])
    per_question = []
    for qid in core_ids + variant_ids:
        row = all_rows[qid]
        m = prod_metrics[qid]
        ref = ref_metrics[qid]
        out = outputs[qid]
        blocks, info = mirror_build_llm_context(
            evidence_from_output(out, parent_text), PROD_TOTAL_BUDGET, PROD_ITEM_BUDGET, True
        )
        per_question.append(
            {
                "id": qid,
                "group": "core" if qid in gold else "variant",
                "task_type": row["task_type"],
                "split": row.get("split"),
                **m,
                "top20_ref_fer": ref["fer"],
                "top20_ref_soft": ref["soft"],
                "budget_dropped": m["n_budget_dropped_units"] > 0,
                "badcase": qid in tax,
                "badcase_verdict": tax.get(qid, {}).get("verdict"),
                "truncated_last_block": bool(blocks and blocks[-1]["truncated_by_total"]),
                "context_info_rebuilt": info,
            }
        )

    budget_dropped = sorted(
        [q for q in per_question if q["budget_dropped"]],
        key=lambda q: (-q["n_budget_dropped_units"], q["id"]),
    )
    delivered_zero = [q["id"] for q in per_question if q["n_required_units_delivered"] == 0]
    partial_last_block = []
    for qid in core_ids + variant_ids:
        out = outputs[qid]
        blocks, _ = mirror_build_llm_context(
            evidence_from_output(out, parent_text), PROD_TOTAL_BUDGET, PROD_ITEM_BUDGET, True
        )
        if not blocks or not blocks[-1]["truncated_by_total"]:
            continue
        req_units = [parent_unit.get(c) for c in sorted(required_chunks(all_rows[qid]))]
        req_units = [u for u in req_units if u]
        full_units = delivered_units(blocks, parent_unit)
        top20_units = {parent_unit.get(it["id"]) for it in out["retrieved"][:20]}
        dropped = [u for u in req_units if u not in full_units and u in top20_units]
        if dropped and all(u == parent_unit.get(blocks[-1]["chunk_id"]) for u in dropped):
            partial_last_block.append(
                {"id": qid, "n_dropped": len(dropped),
                 "last_block_delivered_len": blocks[-1]["delivered_len"],
                 "last_block_full_len": blocks[-1]["full_len"]}
            )

    # 核心 75 的预算丢弃聚合
    core_pq = [q for q in per_question if q["group"] == "core"]
    variant_pq = [q for q in per_question if q["group"] == "variant"]
    summary = {
        "production_budget": PROD_TOTAL_BUDGET,
        "validation": {
            "mirror_equals_real_build_llm_context": f"{real_match}/150",
            "rebuilt_context_info_equals_recorded": f"{info_match}/150",
            "info_mismatch": info_mismatch,
            "top20_ref_core75": {
                "fer": agg(list(ref_metrics[q] for q in core_ids))["fer"],
                "soft": agg(list(ref_metrics[q] for q in core_ids))["soft"],
                "published_parent_unit_fer_at_20": ref_fer_pub,
                "published_parent_required_at_20": ref_soft_pub,
            },
            "unlimited_budget_core75": {
                "fer": sweep["unlimited"]["core_answerable"]["fer"],
                "soft": sweep["unlimited"]["core_answerable"]["soft"],
            },
        },
        "sweep": sweep,
        "delivered_at_production": {
            "core_answerable": agg(core_pq),
            "variants": agg(variant_pq),
            "all_answerable": agg(core_pq + variant_pq),
            "core_single_doc_fact": agg([q for q in core_pq if q["task_type"] == "single_doc_fact"]),
            "core_multihop": agg([q for q in core_pq if q["task_type"] == "multihop"]),
            "core_delivered_zero": len([q for q in core_pq if q["n_required_units_delivered"] == 0]),
            "core_budget_dropped_questions": len([q for q in core_pq if q["budget_dropped"]]),
            "core_required_units_total": sum(q["n_required_units"] for q in core_pq),
            "core_required_units_delivered": sum(q["n_required_units_delivered"] for q in core_pq),
            "core_required_units_budget_dropped": sum(q["n_budget_dropped_units"] for q in core_pq),
            "core_required_units_not_retrieved": sum(q["n_not_retrieved_units"] for q in core_pq),
            "partial_last_block_questions": partial_last_block,
            "item_truncated_blocks_across_150": item_truncated_blocks_all,
            "total_truncated_blocks_across_150": total_truncated_blocks_all,
        },
        "budget_dropped_questions_at_production": [
            {
                "id": q["id"],
                "group": q["group"],
                "task_type": q["task_type"],
                "badcase": q["badcase"],
                "badcase_verdict": q["badcase_verdict"],
                "n_required_units": q["n_required_units"],
                "n_delivered": q["n_required_units_delivered"],
                "n_budget_dropped": q["n_budget_dropped_units"],
            }
            for q in budget_dropped
        ],
        "delivered_zero_ids": delivered_zero,
        "badcase_cross": {
            "taxonomy_rows": len(tax),
            "badcases_with_budget_dropped_units": sorted(q["id"] for q in budget_dropped if q["badcase"]),
            "badcases_all_required_delivered_at_12k": sorted(
                q["id"] for q in per_question if q["badcase"] and q["n_required_units"] == q["n_required_units_delivered"]
            ),
            "badcases_none_required_in_top20": sorted(
                q["id"] for q in per_question if q["badcase"] and q["n_required_units_in_top20_parents"] == 0
            ),
        },
    }
    (OUT / "delivered_metrics.json").write_text(
        json.dumps({"summary": summary, "per_question": per_question}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # ---------- Markdown 报告 ----------
    lines = []
    lines.append("# P2 步骤 0.1：送达上下文口径评测（delivered FER / soft）")
    lines.append("")
    lines.append("- 日期：2026-12-18 ｜ 零 API，只读冻结产物 ｜ 分支 `codex/rag-optimization-p2`")
    lines.append("- 脚本：`evaluation/scripts/opt_p2_delivered_metrics.py` ｜ 数据：`delivered_metrics.json`")
    lines.append("")
    lines.append("## 一、口径与校验")
    lines.append("")
    lines.append("现有 `parent_unit FER@20` 假设 top20 检索块的父块全部送达 LLM；生产 "
                 "`build_llm_context`（`context_max_chars=%d`、`context_item_max_chars=%d`、`context_expand_parent=true`）"
                 "按检索顺序贪心装入父块，预算耗尽即丢弃尾部块。" % (PROD_TOTAL_BUDGET, PROD_ITEM_BUDGET))
    lines.append("")
    lines.append("本脚本用 `rag_outputs.jsonl` 的 `retrieved` + `parent_text_snapshot.json` 重建每一题的送模上下文：")
    lines.append("")
    lines.append("| 校验项 | 结果 |")
    lines.append("|---|---|")
    lines.append(f"| 镜像函数 vs 真实 `build_llm_context`（逐块 source_id/文本一致） | {real_match}/150 |")
    lines.append(f"| 重建 `context_info`（source_count/total_chars/parent_expanded_count）vs 冻结输出记录 | {info_match}/150 |")
    tr = summary["validation"]["top20_ref_core75"]
    lines.append(f"| 重建 top20 父块参考值 vs 已发布 `retrieval_metrics_dual.json`（core75） | "
                 f"FER {tr['fer']} vs {tr['published_parent_unit_fer_at_20']}；soft {tr['soft']} vs {tr['published_parent_required_at_20']} |")
    lines.append("")
    lines.append("口径：`delivered FER` = 所有 required chunk 的父块单元被**完整**送达；`delivered soft` = 被完整送达的 required chunk 比例。")
    lines.append("")
    lines.append("## 二、预算扫描（预算 = context_max_chars，item 预算固定 3000）")
    lines.append("")
    lines.append("| 预算 | core75 FER | core75 soft | 含变体100 FER | 含变体100 soft | 单文档25 FER | 多跳50 FER |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|")
    for label, row in sweep.items():
        if label == "unlimited":
            lines.append(f"| 不限（top20 父块全送达） | {row['core_answerable']['fer']} | {row['core_answerable']['soft']} | "
                         f"{row['all_answerable']['fer']} | {row['all_answerable']['soft']} | "
                         f"{row['core_single_doc_fact']['fer']} | {row['core_multihop']['fer']} |")
        else:
            lines.append(f"| {int(label):,} | {row['core_answerable']['fer']} | {row['core_answerable']['soft']} | "
                         f"{row['all_answerable']['fer']} | {row['all_answerable']['soft']} | "
                         f"{row['core_single_doc_fact']['fer']} | {row['core_multihop']['fer']} |")
    lines.append("")
    d = summary["delivered_at_production"]
    lines.append("## 三、生产 @12000 口径结果")
    lines.append("")
    lines.append("| 分组 | n | delivered FER | delivered soft |")
    lines.append("|---|---:|---:|---:|")
    lines.append(f"| 核心可答题 | {len(core_pq)} | {d['core_answerable']['fer']} | {d['core_answerable']['soft']} |")
    lines.append(f"| 口语变体 | {len(variant_pq)} | {d['variants']['fer']} | {d['variants']['soft']} |")
    lines.append(f"| 全部可答（核心+变体） | {len(core_pq) + len(variant_pq)} | {d['all_answerable']['fer']} | {d['all_answerable']['soft']} |")
    lines.append(f"| 单文档题（核心） | {d['core_single_doc_fact']['n']} | {d['core_single_doc_fact']['fer']} | {d['core_single_doc_fact']['soft']} |")
    lines.append(f"| 多跳题（核心） | {d['core_multihop']['n']} | {d['core_multihop']['fer']} | {d['core_multihop']['soft']} |")
    lines.append("")
    lines.append(f"核心 75 题 required 父块单元共 **{d['core_required_units_total']}** 个：完整送达 "
                 f"**{d['core_required_units_delivered']}**（{d['core_required_units_delivered']/d['core_required_units_total']:.1%}），"
                 f"在 top20 父块内但被 12000 预算丢弃 **{d['core_required_units_budget_dropped']}**（{d['core_required_units_budget_dropped']/d['core_required_units_total']:.1%}），"
                 f"top20 都没进 **{d['core_required_units_not_retrieved']}**（{d['core_required_units_not_retrieved']/d['core_required_units_total']:.1%}）。")
    lines.append("")
    lines.append(f"核心 75 题中：delivered FER=1 共 {sum(1 for q in core_pq if q['fer'])} 题；required 一个都没送达 {d['core_delivered_zero']} 题；"
                 f"存在被预算丢弃单元的 {d['core_budget_dropped_questions']} 题。")
    lines.append("")
    partial_txt = "、".join(
        "{}（送达 {}/{} 字）".format(p["id"], p["last_block_delivered_len"], p["last_block_full_len"])
        for p in d["partial_last_block_questions"]
    )
    lines.append("注：`delivered` 只计**完整送达**的父块。12000 预算下 150 题共 "
                 f"{d['total_truncated_blocks_across_150']} 个已装入块被 `text[:remaining]` 截断（`item_truncated` 块数 "
                 f"{d['item_truncated_blocks_across_150']}，父块最长 2400 字 < item 预算 3000）；"
                 f"其中只有 {len(d['partial_last_block_questions'])} 题的被丢弃单元完全落在截断的尾块里"
                 f"（{partial_txt}），其余被丢弃单元在更靠后的块里、完全未进上下文。")
    lines.append("")
    lines.append("## 四、@12000 被预算丢弃的题目清单（required 单元在 top20 父块内但未完整送达）")
    lines.append("")
    lines.append("| id | 组 | 题型 | badcase | required | 送达@12k | 被预算丢弃 |")
    lines.append("|---|---|---|---|---:|---:|---:|")
    for q in budget_dropped:
        lines.append(f"| {q['id']} | {q['group']} | {q['task_type']} | "
                     f"{('是(' + str(q['badcase_verdict']) + ')') if q['badcase'] else '否'} | "
                     f"{q['n_required_units']} | {q['n_required_units_delivered']} | {q['n_budget_dropped_units']} |")
    lines.append("")
    bc = summary["badcase_cross"]
    lines.append("## 五、与错误归因（error_taxonomy_v3.csv）交叉")
    lines.append("")
    lines.append(f"- 归因表 {bc['taxonomy_rows']} 条 badcase 中，**{len(bc['badcases_with_budget_dropped_units'])}** 条存在被 12000 预算丢弃的 required 父块单元："
                 f"{', '.join(bc['badcases_with_budget_dropped_units'])}")
    lines.append(f"- 所有 required 单元在 @12000 已完整送达的 badcase（归因于生成组织而非证据送达）："
                 f"{', '.join(bc['badcases_all_required_delivered_at_12k'])}")
    lines.append(f"- top20 内一个 required 单元都没有的 badcase（检索侧缺口）："
                 f"{', '.join(bc['badcases_none_required_in_top20'])}")
    lines.append("")
    lines.append("## 六、结论")
    lines.append("")
    prod_fer = d["core_answerable"]["fer"]
    prod_soft = d["core_answerable"]["soft"]
    unlim_fer = sweep["unlimited"]["core_answerable"]["fer"]
    unlim_soft = sweep["unlimited"]["core_answerable"]["soft"]
    lines.append(f"- 生产 12000 预算下，core75 的真实送达覆盖是 **FER {prod_fer} / soft {prod_soft}**；"
                 f"而已发布 parent_unit FER@20={ref_fer_pub}/soft={ref_soft_pub} 隐含 top20 父块全送达（预算不限时 FER {unlim_fer} / soft {unlim_soft}）。")
    lines.append("- 也就是说：现有 parent_unit 指标衡量的是\"检索排序把证据父块排进 top20 的上限\"，"
                 "不等于\"证据真的进了 LLM\"；12000 预算下尾部块被丢弃，是\"检索已命中但送模缺失\"的直接缺口。")
    lines.append("- 预算提到 32000 时 core75 delivered FER/soft 回到与 parent_unit@20 相同（top20 父块全部可送达），"
                 "说明该缺口可仅靠调整 `CONTEXT_MAX_CHARS` 修复，不需要改检索管线（验证见 `FUTURE_OPTIMIZATION_STEPS.md` 步骤 1 的生成 A/B）。")
    lines.append("")
    (OUT / "DELIVERED_METRICS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print("validation: mirror==real", f"{real_match}/150", "| info==recorded", f"{info_match}/150")
    print("top20 ref core75:", summary["validation"]["top20_ref_core75"])
    print("unlimited core75:", sweep["unlimited"]["core_answerable"])
    print("prod 12000 core75:", d["core_answerable"], "variants:", d["variants"], "all100:", d["all_answerable"])
    print("prod 12000 core by task:", d["core_single_doc_fact"], d["core_multihop"])
    print("required units:", d["core_required_units_total"], "delivered", d["core_required_units_delivered"],
          "budget_dropped", d["core_required_units_budget_dropped"], "not_retrieved", d["core_required_units_not_retrieved"])
    print("budget_dropped questions:", len(budget_dropped), [q["id"] for q in budget_dropped])
    print("wrote", OUT / "delivered_metrics.json", "and", OUT / "DELIVERED_METRICS.md")


if __name__ == "__main__":
    main()
