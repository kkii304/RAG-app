"""双口径检索评测：strict chunk_id 命中 + parent_text 内容覆盖。

背景：现行 FER 按 required chunk_id 严格匹配计分，但生产 context_expand_parent=true
会把检索块的父块文本送进 LLM。当证据句与检索块不在同一 chunk 时，strict 口径判"未召回"，
而实际上证据内容已进上下文。本模块同时报两个口径，避免用错误指标指挥优化。

口径定义：
- strict_* ：沿用 evaluate_b_retrieval.metrics（required chunk_id ⊆ retrieved ids）
- parent_* ：每个 required 证据句的文本，是否出现在"检索到块的 parent_text 并集"里
  - parent_full_evidence_recall_at_k：证据句全部被父块覆盖
  - parent_required_evidence_recall_at_k：被覆盖的证据句比例（软指标）
  - 逐题按同一 k 截断（只用前 k 个检索块的 parent_text）

父块来源：物化快照 parent_text_snapshot.json（由 build_parent_snapshot.py 生成），
键为 chunk_id，值为 parent_text。缺失快照时回退为空串（parent 口径退化为 strict 的近似）。
不改任何冻结产物。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from evaluation.scripts.evaluate_b_retrieval import metrics as strict_metrics


def norm_text(s: str) -> str:
    return "".join(c for c in (s or "") if c not in " \t\n\r\xa0　")


def sample_covered(container: str, sample: str, n: int = 12, threshold: float = 0.5) -> bool:
    """证据样本是否被容器文本覆盖。

    归一化后按 n 字片段滑窗，统计命中比例 >= threshold 即判覆盖。
    比单片段 any 判定更稳健：短证据句或带轻微字词差异时不会假阴性，
    同时要求半数以上片段命中，避免偶然几个字重合就误判。
    """
    container, sample = norm_text(container), norm_text(sample)
    if not sample:
        return False
    if len(sample) <= n:
        return sample in container
    hits = total = 0
    for i in range(0, len(sample) - n + 1, max(1, n // 2)):
        total += 1
        if sample[i:i + n] in container:
            hits += 1
    return total > 0 and hits / total >= threshold


def parent_metrics(
    rows: list[dict[str, Any]],
    parent_unit_by_id: dict[str, str],
    ks: tuple[int, ...] = (5, 10, 20),
) -> dict[str, Any]:
    """按"父块单元等价"口径计算证据召回（确定性，无文本模糊匹配）。

    生产 context_expand_parent=true 时，检索命中块的 parent_text 会被完整送进 LLM。
    因此若 required chunk 与某个检索块属于同一父块单元（parent_text 相同，即 hash 相同），
    该证据内容等价于已进上下文。这是 context_expand_parent 的精确语义，
    避免字符模糊匹配带来的假阴/假阳。

    - parent_full_evidence_recall_at_k：所有 required chunk 的父块单元都在 top-k 检索块的父块单元中
    - parent_required_evidence_recall_at_k：命中的 required chunk 比例（软指标）
    """
    from collections import defaultdict

    vals: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        ranked = row["ranked_chunk_ids"]
        req = row["required_chunk_ids"]
        for k in ks:
            retrieved_units = {
                parent_unit_by_id.get(cid) for cid in ranked[:k]
            }
            retrieved_units.discard(None)
            if not req:
                vals[f"parent_full_evidence_recall_at_{k}"].append(0.0)
                vals[f"parent_required_evidence_recall_at_{k}"].append(0.0)
                continue
            covered = [
                parent_unit_by_id.get(cid) in retrieved_units for cid in req
            ]
            vals[f"parent_full_evidence_recall_at_{k}"].append(float(all(covered)))
            vals[f"parent_required_evidence_recall_at_{k}"].append(
                sum(covered) / len(covered)
            )
    out = {key: round(sum(v) / len(v), 4) if v else 0.0 for key, v in vals.items()}
    out["query_count"] = len(rows)
    return out


def build_rows(gold: dict[str, dict], outputs: dict[str, dict]) -> tuple[list[dict], list[str]]:
    """构造双口径评测共用的 rows。"""
    from evaluation.scripts.evaluate_b_retrieval import required_chunks

    rows, missing = [], []
    for qid, row in gold.items():
        if row.get("task_type") == "no_answer":
            continue
        out = outputs.get(qid)
        if out is None:
            missing.append(qid)
            continue
        ev_by_doc: dict[str, list[str]] = {}
        text_by_chunk: dict[str, list[str]] = {}
        for ev in row.get("evidence", []):
            if not ev.get("required", True):
                continue
            etext = ev.get("evidence_text", "")
            ev_by_doc.setdefault(ev["document_id"], []).append(etext)
            # 该 evidence 覆盖的所有 chunk 都关联它自己的证据句
            for ids in ev.get("chunk_ids_by_index", {}).values():
                for cid in ids:
                    text_by_chunk.setdefault(cid, []).append(etext)
        rows.append({
            **row,
            "required_chunk_ids": required_chunks(row),
            "ranked_chunk_ids": [item["id"] for item in out["retrieved"]],
            "evidence_texts_by_doc": ev_by_doc,
            "evidence_text_by_chunk": text_by_chunk,
        })
    return rows, missing


def dual_report(
    gold: dict[str, dict],
    outputs: dict[str, dict],
    parent_unit_by_id: dict[str, str],
    note: str = "",
) -> dict[str, Any]:
    rows, missing = build_rows(gold, outputs)

    def group(rs: list[dict]) -> dict[str, Any]:
        strict = strict_metrics(rs)
        parent = parent_metrics(rs, parent_unit_by_id)
        return {**strict, **parent}

    return {
        "note": note or "双口径：strict=chunk_id 严格匹配；parent=证据句被检索块父块文本覆盖",
        "answerable_expected": sum(1 for g in gold.values() if g.get("task_type") != "no_answer"),
        "answerable_evaluated": len(rows),
        "missing_answerable_ids": missing,
        "overall": group(rows),
        "by_split": {
            s: group([r for r in rows if r.get("split") == s]) for s in ("dev", "test")
        },
        "by_task_type": {
            t: group([r for r in rows if r.get("task_type") == t])
            for t in ("single_doc_fact", "multihop")
        },
        "outputs_completed": len(outputs),
        "gold_count": len(gold),
    }
