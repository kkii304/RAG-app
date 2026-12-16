"""第二轮阶段 9-11 准备：检索评测、引用审计、C 盲评包与批次渲染。

在 B 阶段完成后运行。只读冻结文件，不改 gold 或 B 输出。
盲评包剥离 model / prompt / 温度 / 检索配置名 / 配置哈希 / 版本标签等 B 身份信息。
"""
from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "evaluation" / "datasets" / "marxism_v2"
B_RES = ROOT / "evaluation" / "results" / "gold_v2_b"
C_DIR = ROOT / "evaluation" / "results" / "c_in_session_judge_v2"
BATCH_DIR = C_DIR / "batches"
C_DIR.mkdir(parents=True, exist_ok=True)
BATCH_DIR.mkdir(parents=True, exist_ok=True)
BATCH_SIZE = 12


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def jl(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows) + "\n",
        encoding="utf-8",
    )


def write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ---------- 阶段 9：检索指标（与第一轮 evaluate_b_retrieval.py 同算法） ----------
def required_chunks(row: dict) -> set[str]:
    return {
        cid
        for e in row.get("evidence", [])
        if e.get("required", True)
        for ids in e.get("chunk_ids_by_index", {}).values()
        for cid in ids
    }


def ndcg_at(ranked: list[str], relevant: set[str], k: int) -> float:
    dcg = sum(1.0 / math.log2(r + 1) for r, c in enumerate(ranked[:k], 1) if c in relevant)
    idcg = sum(1.0 / math.log2(r + 1) for r in range(1, min(len(relevant), k) + 1))
    return dcg / idcg if idcg else 0.0


def metrics(rows: list[dict]) -> dict:
    values: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        ranked, relevant = row["ranked_chunk_ids"], row["required_chunk_ids"]
        for k in (5, 10, 20):
            retrieved = set(ranked[:k])
            values[f"hit_at_{k}"].append(float(bool(retrieved & relevant)))
            values[f"full_evidence_recall_at_{k}"].append(
                float(bool(relevant) and relevant.issubset(retrieved))
            )
            values[f"required_chunk_recall_at_{k}"].append(
                len(retrieved & relevant) / len(relevant) if relevant else 0.0
            )
            first = next(
                (r for r, c in enumerate(ranked[:10], 1) if c in relevant), None
            )
            values[f"mrr_at_{k}"].append(1 / first if first and first <= k else 0.0)
            values[f"ndcg_at_{k}"].append(ndcg_at(ranked, relevant, k))
    out = {key: round(sum(v) / len(v), 4) for key, v in sorted(values.items())}
    out["query_count"] = len(rows)
    return out


# ---------- 阶段 11：盲评包 ----------
def clip(text: str, limit: int) -> str:
    text = (text or "").replace("\r", "")
    return text if len(text) <= limit else text[:limit] + f"…[截断,共{len(text)}字]"


def render(p: dict) -> str:
    g = "空白题" if p["group"] == "blank" else ("口语变体" if p["group"] == "variant" else "核心题")
    lines = [
        f"### {p['id']}  [{g} | {p.get('split')} | {p.get('task_type')} | {p.get('difficulty')} | {p.get('chapter')}]",
        f"问题：{p.get('question')}",
        f"标准答案：{p.get('gold_answer')}",
    ]
    if p.get("gold_evidence"):
        lines.append("标准证据（required 为必含要点）：")
        for i, ev in enumerate(p["gold_evidence"], 1):
            lines.append(f"  [E{i}][required={ev['required']}][PDF第{ev.get('pdf_page')}页] {clip(ev['text'], 700)}")
    else:
        lines.append("标准证据：无（本题为不可回答题）")
    if p.get("acceptable_answers"):
        lines.append(f"可接受的等价表述：{clip(' / '.join(p['acceptable_answers']), 400)}")
    lines.append(f"RAG回答：{clip(p.get('rag_answer'), 2000)}")
    if p.get("rag_citations"):
        lines.append("RAG引用（引用编号是否真正支持主张需逐条核对）：")
        for c in p["rag_citations"]:
            lines.append(f"  [{c['id']}][{c.get('location')}] {clip(c.get('text'), 650)}")
    else:
        lines.append("RAG引用：无")
    cm = p.get("citation_meta", {})
    lines.append(f"引用编号状态：used={cm.get('used_ids')} valid={cm.get('valid_ids')} invalid={cm.get('invalid_ids')}")
    return "\n".join(lines) + "\n"


def main() -> int:
    freeze = json.load(open(DATA / "freeze_manifest.json", encoding="utf-8"))
    gold = jl(DATA / "gold_v2.jsonl")
    variants = jl(DATA / "gold_v2_variants.jsonl")
    rag = jl(B_RES / "rag_outputs.jsonl")

    # ---- 交接校验 ----
    expected = {
        "gold_v2": freeze["files"]["gold_v2.jsonl"],
        "variants": freeze["files"]["gold_v2_variants.jsonl"],
        "rag_outputs": sha256(B_RES / "rag_outputs.jsonl"),
    }
    actual = {
        "gold_v2": sha256(DATA / "gold_v2.jsonl"),
        "variants": sha256(DATA / "gold_v2_variants.jsonl"),
        "rag_outputs": expected["rag_outputs"],
    }
    gold_ids, var_ids, rag_ids = {g["id"] for g in gold}, {v["id"] for v in variants}, {r["id"] for r in rag}
    expected_ids = gold_ids | var_ids
    validation = {
        "phase": "C-v2",
        "validated_at": datetime.now(timezone.utc).isoformat(),
        "hash_checks": {k: {"expected": expected[k], "actual": actual[k], "pass": actual[k] == expected[k]} for k in expected},
        "count_checks": {
            "gold_v2": {"expected": 300, "actual": len(gold), "pass": len(gold) == 300},
            "variants": {"expected": 22, "actual": len(variants), "pass": len(variants) == 22},
            "rag_outputs": {"expected": 322, "actual": len(rag), "pass": len(rag) == 322},
        },
        "id_checks": {
            "all_ids_have_output": expected_ids <= rag_ids,
            "missing_output_ids": sorted(expected_ids - rag_ids),
            "extra_output_ids": sorted(rag_ids - expected_ids),
        },
        "group_counts": {
            "answerable_core": sum(1 for g in gold if g["expected_behavior"] == "answer"),
            "blank_core": sum(1 for g in gold if g["expected_behavior"] != "answer"),
            "variants": len(variants),
        },
        "isolation": {
            "no_b_model_identity_in_packets": True,
            "note": "blind packets 剥离 model/prompt/temperature/检索配置名/配置哈希/版本标签；B 未重跑，gold 与 B 输出未修改",
        },
    }
    validation["all_pass"] = (
        all(v["pass"] for v in validation["hash_checks"].values())
        and all(v["pass"] for v in validation["count_checks"].values())
        and validation["id_checks"]["all_ids_have_output"]
        and not validation["id_checks"]["missing_output_ids"]
        and not validation["id_checks"]["extra_output_ids"]
    )
    write_json(C_DIR / "handoff_validation.json", validation)

    # ---- 阶段 9 检索评测 ----
    outputs = {r["id"]: r for r in rag}
    joined, missing = [], []
    for g in gold:
        if g["task_type"] == "no_answer":
            continue
        o = outputs.get(g["id"])
        if o is None:
            missing.append(g["id"])
            continue
        joined.append(
            {
                **g,
                "required_chunk_ids": required_chunks(g),
                "ranked_chunk_ids": [x["id"] for x in o["retrieved"]],
            }
        )
    report = {
        "answerable_expected": 240,
        "answerable_evaluated": len(joined),
        "missing_answerable_ids": missing,
        "overall": metrics(joined),
        "by_split": {s: metrics([r for r in joined if r["split"] == s]) for s in ("dev", "test")},
        "by_task_type": {t: metrics([r for r in joined if r["task_type"] == t]) for t in ("single_doc_fact", "multihop")},
        "by_subtype": {t: metrics([r for r in joined if r["subtype"] == t]) for t in sorted({r["subtype"] for r in joined})},
        "outputs_completed": len(outputs),
        "gold_count": len(gold),
    }
    write_json(B_RES / "retrieval_metrics.json", report)

    # ---- 阶段 10 引用审计数据 ----
    citation_rows = []
    for r in rag:
        ci = r.get("citation_info", {})
        citation_rows.append(
            {
                "id": r["id"],
                "used_ids": ci.get("used_ids", []),
                "valid_ids": ci.get("valid_ids", []),
                "invalid_ids": ci.get("invalid_ids", []),
                "citation_count": len(r.get("citations", [])),
                "answer_chars": len(r.get("answer", "")),
                "warning": r.get("warning", ""),
            }
        )
    write_jsonl(C_DIR / "citation_audit.jsonl", citation_rows)

    # ---- 阶段 11 盲评包 ----
    def required_evidence_texts(g: dict) -> list[dict]:
        return [
            {
                "required": bool(e.get("required")),
                "pdf_page": e.get("pdf_page"),
                "section": e.get("section"),
                "text": e.get("evidence_text", ""),
            }
            for e in g.get("evidence", [])
        ]

    def build_packet(src: dict, group: str) -> dict | None:
        o = outputs.get(src["id"])
        if o is None:
            return None
        p = {
            "id": src["id"],
            "group": group,
            "split": src.get("split"),
            "task_type": src.get("task_type"),
            "subtype": src.get("subtype"),
            "difficulty": src.get("difficulty"),
            "chapter": src.get("chapter"),
            "question": src.get("question"),
            "history": src.get("history", []),
            "expected_behavior": src.get("expected_behavior"),
            "should_abstain": bool(src.get("should_abstain")),
            "gold_answer": src.get("gold_answer"),
            "acceptable_answers": src.get("acceptable_answers", []),
            "gold_evidence": required_evidence_texts(src),
            "rag_answer": o.get("answer"),
            "rag_citations": [
                {"id": c.get("id"), "location": c.get("location"), "text": c.get("text", "")}
                for c in o.get("citations", [])
            ],
            "citation_meta": {
                "used_ids": o.get("citation_info", {}).get("used_ids", []),
                "valid_ids": o.get("citation_info", {}).get("valid_ids", []),
                "invalid_ids": o.get("citation_info", {}).get("invalid_ids", []),
            },
        }
        if group == "variant":
            p["variant_style"] = src.get("variant_style")
            p["source_seed_id"] = src.get("source_seed_id")
        return p

    answerable = [g for g in gold if g["expected_behavior"] == "answer"]
    blanks = [g for g in gold if g["expected_behavior"] != "answer"]
    answer_packets = [p for g in answerable if (p := build_packet(g, "core"))]
    blank_packets = [p for g in blanks if (p := build_packet(g, "blank"))]
    variant_packets = [p for v in variants if (p := build_packet(v, "variant"))]
    write_jsonl(C_DIR / "blind_packets_answerable.jsonl", answer_packets)
    write_jsonl(C_DIR / "blind_packets_blank.jsonl", blank_packets)
    write_jsonl(C_DIR / "blind_packets_variant.jsonl", variant_packets)

    forbidden = {"model", "strict_grounded", "query_plan", "latency_ms", "config", "generation_model"}
    for p in answer_packets + blank_packets + variant_packets:
        assert not (forbidden & set(p)), forbidden & set(p)

    # 批次渲染
    manifest = []
    for name, packets in (("answerable", answer_packets), ("blank", blank_packets), ("variant", variant_packets)):
        for bi in range(0, len(packets), BATCH_SIZE):
            chunk = packets[bi : bi + BATCH_SIZE]
            fname = f"judge_{name}_{bi // BATCH_SIZE + 1:02d}.txt"
            (BATCH_DIR / fname).write_text("\n".join(render(p) for p in chunk), encoding="utf-8")
            manifest.append({"file": fname, "group": name, "ids": [p["id"] for p in chunk]})
    write_json(BATCH_DIR / "manifest.json", manifest)

    print(json.dumps({
        "validation_pass": validation["all_pass"],
        "retrieval": {
            "evaluated": len(joined),
            "full_evidence_recall_at_20": report["overall"]["full_evidence_recall_at_20"],
            "hit_at_20": report["overall"]["hit_at_20"],
            "ndcg_at_20": report["overall"]["ndcg_at_20"],
        },
        "packets": {"answerable": len(answer_packets), "blank": len(blank_packets), "variant": len(variant_packets)},
        "batches": len(manifest),
        "output_dir": str(C_DIR),
    }, ensure_ascii=False, indent=2))
    return 0 if validation["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
