"""C 阶段准备：交接校验 + 盲评输入包构建。

只读取冻结文件，不修改 gold 或 B 输出。生成的 blind_packets.jsonl
仅包含评分模型可见字段；B 的模型身份、prompt、温度、检索配置名、
配置 hash、版本标签等字段一律剔除。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "evaluation" / "datasets" / "marxism_v1"
B_RES = ROOT / "evaluation" / "results" / "gold_v1_b"
C_DIR = ROOT / "evaluation" / "results" / "c_in_session_judge"
C_DIR.mkdir(parents=True, exist_ok=True)

EXPECTED = {
    "gold_300": "c1efd2dc3459158b1723213b1771d243e6d670af55e7d020e1a2a605490a7ffb",
    "variants": "a35755ec1d21026054cf66a648af7e3815f3162b0c98d8dae0f7c82531db91bf",
    "rag_outputs": "5fb9de6df8ac692a399387ae1678d7cad87cc4ce5b097a94cd1400abb4160b21",
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows) + "\n",
        encoding="utf-8",
    )


def main() -> int:
    gold = load_jsonl(DATA / "gold_300.jsonl")
    variants = load_jsonl(DATA / "gold_variants_20_30.jsonl")
    rag = load_jsonl(B_RES / "rag_outputs.jsonl")

    actual = {
        "gold_300": sha256(DATA / "gold_300.jsonl"),
        "variants": sha256(DATA / "gold_variants_20_30.jsonl"),
        "rag_outputs": sha256(B_RES / "rag_outputs.jsonl"),
    }

    gold_ids = {g["id"] for g in gold}
    var_ids = {v["id"] for v in variants}
    rag_ids = {r["id"] for r in rag}
    expected_ids = gold_ids | var_ids

    validation = {
        "phase": "C",
        "validated_at": datetime.now(timezone.utc).isoformat(),
        "hash_checks": {
            k: {"expected": EXPECTED[k], "actual": actual[k], "pass": actual[k] == EXPECTED[k]}
            for k in EXPECTED
        },
        "count_checks": {
            "gold_300": {"expected": 300, "actual": len(gold), "pass": len(gold) == 300},
            "variants": {"expected": 22, "actual": len(variants), "pass": len(variants) == 22},
            "rag_outputs": {"expected": 322, "actual": len(rag), "pass": len(rag) == 322},
        },
        "id_checks": {
            "all_core_and_variant_ids_have_output": expected_ids <= rag_ids,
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
            "note": (
                "blind packets exclude model/prompt/temperature/retrieval config/hash/version; "
                "B outputs and gold were never modified; B was not re-run."
            ),
        },
    }
    validation["all_pass"] = (
        all(v["pass"] for v in validation["hash_checks"].values())
        and all(v["pass"] for v in validation["count_checks"].values())
        and validation["id_checks"]["all_core_and_variant_ids_have_output"]
        and not validation["id_checks"]["missing_output_ids"]
        and not validation["id_checks"]["extra_output_ids"]
    )
    (C_DIR / "handoff_validation.json").write_text(
        json.dumps(validation, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    rag_by_id = {r["id"]: r for r in rag}

    def required_evidence_texts(g: dict[str, Any]) -> list[dict[str, Any]]:
        out = []
        for ev in g.get("evidence", []):
            out.append(
                {
                    "required": bool(ev.get("required")),
                    "pdf_page": ev.get("pdf_page"),
                    "section": ev.get("section"),
                    "text": ev.get("evidence_text", ""),
                }
            )
        return out

    def build_packet(src: dict[str, Any], group: str) -> dict[str, Any] | None:
        rid = src["id"]
        if rid not in rag_by_id:
            return None
        out = rag_by_id[rid]
        packet: dict[str, Any] = {
            "id": rid,
            "group": group,
            "split": src.get("split"),
            "task_type": src.get("task_type"),
            "difficulty": src.get("difficulty"),
            "chapter": src.get("chapter"),
            "question": src.get("question"),
            "history": src.get("history", []),
            "expected_behavior": src.get("expected_behavior"),
            "should_abstain": bool(src.get("should_abstain")),
            "gold_answer": src.get("gold_answer"),
            "gold_evidence": required_evidence_texts(src),
            "rag_answer": out.get("answer"),
            "rag_citations": [
                {
                    "id": c.get("id"),
                    "location": c.get("location"),
                    "text": c.get("text", ""),
                }
                for c in out.get("citations", [])
            ],
            "citation_meta": {
                "used_ids": out.get("citation_info", {}).get("used_ids", []),
                "valid_ids": out.get("citation_info", {}).get("valid_ids", []),
                "invalid_ids": out.get("citation_info", {}).get("invalid_ids", []),
            },
        }
        if group == "variant":
            packet["variant_style"] = src.get("variant_style")
            packet["source_seed_id"] = src.get("source_seed_id")
        return packet

    answerable = [g for g in gold if g["expected_behavior"] == "answer"]
    blanks = [g for g in gold if g["expected_behavior"] != "answer"]

    answer_packets = [p for g in answerable if (p := build_packet(g, "core"))]
    blank_packets = [p for g in blanks if (p := build_packet(g, "blank"))]
    variant_packets = [p for v in variants if (p := build_packet(v, "variant"))]

    write_jsonl(C_DIR / "blind_packets_answerable.jsonl", answer_packets)
    write_jsonl(C_DIR / "blind_packets_blank.jsonl", blank_packets)
    write_jsonl(C_DIR / "blind_packets_variant.jsonl", variant_packets)

    assert len(answer_packets) == 240, len(answer_packets)
    assert len(blank_packets) == 60, len(blank_packets)
    assert len(variant_packets) == 22, len(variant_packets)

    # sanity: no forbidden keys leaked
    forbidden = {"model", "strict_grounded", "query_plan", "latency_ms", "config", "generation_model"}
    for p in answer_packets + blank_packets + variant_packets:
        assert not (forbidden & set(p)), forbidden & set(p)

    print(json.dumps({
        "validation_pass": validation["all_pass"],
        "packets": {
            "answerable": len(answer_packets),
            "blank": len(blank_packets),
            "variant": len(variant_packets),
        },
        "output_dir": str(C_DIR),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    raise SystemExit(main())
