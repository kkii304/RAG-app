"""P0 验证：按父块覆盖口径重算 FER（零 API）。

系统 context_expand_parent=true，实际送给 LLM 的是 parent_text。若检索命中的块
其父块文本覆盖了 required chunk 的证据内容，则"语义上证据已进上下文"。
本实验加载 chunks，检查：对每个未召回的 required chunk，是否存在一个被检索到的块，
其 parent_text 包含该证据句（或该 required chunk 的文本）。

对比两种口径：
- strict_chunk（现行）：required chunk_id ∈ retrieved ids
- parent_text_coverage：证据句文本 ∈ 某检索块的 parent_text

若后者显著高于前者，说明 FER 被 chunk_id 口径低估，真正该优化的是切块/证据对齐。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import DEFAULT_SETTINGS  # noqa: E402
from app.db import Database  # noqa: E402
from app.model_config import effective_settings  # noqa: E402
from evaluation.scripts.evaluate_b_retrieval import load_jsonl, required_chunks  # noqa: E402
from evaluation.scripts.run_smoke import build_chunks  # noqa: E402

DS = ROOT / "evaluation/datasets/marxism_v3"
RUN = ROOT / "evaluation/results/gold_v3_b_150"
OUT = ROOT / "evaluation/results/opt_p0_k_sweep"
WORKSPACE = "4d51dd35-0c0b-40b2-8d14-fcb31c67597e"


def norm(s):
    return "".join(c for c in (s or "") if c not in " \t\n\r\xa0　")


def sample_in(text, sample, n=18):
    sample = norm(sample)
    text = norm(text)
    if len(sample) < n:
        return sample in text
    for i in range(0, len(sample) - n + 1, max(1, n // 2)):
        if sample[i:i + n] in text:
            return True
    return False


def main():
    settings = effective_settings(Database(DEFAULT_SETTINGS.db_path), DEFAULT_SETTINGS, WORKSPACE)
    t0 = time.time()
    manifest = json.load(open(DS / "dataset.json", encoding="utf-8"))
    documents = load_jsonl(DS / manifest["corpus_manifest"])
    chunks, _ = build_chunks(dataset_dir=DS, manifest=manifest, documents=documents, settings=settings)
    by_id = {c["id"]: c for c in chunks}
    print("chunks", len(chunks), "load_s", round(time.time() - t0, 1), flush=True)

    gold = {r["id"]: r for r in load_jsonl(DS / "gold_v3.jsonl")}
    outputs = {r["id"]: r for r in load_jsonl(RUN / "rag_outputs.jsonl")}

    strict_full = parent_full = total = 0
    rescued_examples = []
    for qid, row in gold.items():
        if row["task_type"] == "no_answer":
            continue
        out = outputs.get(qid)
        if not out:
            continue
        total += 1
        req = required_chunks(row)
        retrieved = out["retrieved"]
        retrieved_ids = {x["id"] for x in retrieved}
        strict_ok = bool(req) and req <= retrieved_ids

        # 被检索块的 parent_text 合并
        parent_text = norm("".join(
            by_id.get(x["id"], {}).get("parent_text", "") or "" for x in retrieved
        ))
        # 每个 required chunk 的证据句是否被父块覆盖
        ev_by_doc = {}
        for ev in row.get("evidence", []):
            ev_by_doc.setdefault(ev["document_id"], []).append(ev.get("evidence_text", ""))
        parent_ok = True
        for cid in req:
            doc = cid.split(":")[0]
            texts = ev_by_doc.get(doc, [])
            if not texts:
                continue
            if not any(sample_in(parent_text, t) for t in texts):
                parent_ok = False
                break
        if strict_ok:
            strict_full += 1
        if parent_ok:
            parent_full += 1
        if (not strict_ok) and parent_ok and len(rescued_examples) < 12:
            rescued_examples.append({"qid": qid, "question": row["question"][:60]})

    report = {
        "meta": {"note": "strict=required chunk_id 命中；parent=证据句文本被检索块父块覆盖",
                 "questions": total},
        "FER20_strict_chunk": round(strict_full / total, 4),
        "FER20_parent_text_coverage": round(parent_full / total, 4),
        "rescued_by_parent": parent_full - strict_full,
        "rescued_examples": rescued_examples,
    }
    with open(OUT / "parent_coverage_results.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: v for k, v in report.items() if k != "rescued_examples"},
                     ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
