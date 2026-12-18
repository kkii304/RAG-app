"""v3 A 阶段修正：把证据文本精确映射到包含它的 chunk（而非整页所有 chunk）。

原因：v3_generate_gold.py 初版按"证据所在页的所有 chunk"映射，导致一个 39 字证据
句映射到整页 3 个 chunk，FullEvidenceRecall@20 被人为压低。本脚本从 PDF 重建
chunk 文本，用归一化后的证据句定位到唯一最匹配 chunk，只改证据 chunk 映射，
不改问题、答案、B 输出或 C 判定。
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import DEFAULT_SETTINGS
from app.db import Database
from app.model_config import effective_settings
from evaluation.scripts.run_smoke import build_chunks, load_json, load_jsonl

DATA = ROOT / "evaluation/datasets/marxism_v3"
WORKSPACE_ID = "4d51dd35-0c0b-40b2-8d14-fcb31c67597e"
INDEX_VERSION = "recursive_v3_700_100_8fd5e396f8cbb247"


def norm(t):
    return re.sub(r"[^\u4e00-\u9fff0-9A-Za-z]", "", t or "")


def main():
    manifest = load_json(DATA / "dataset.json")
    docs = load_jsonl(DATA / manifest["corpus_manifest"])
    settings = effective_settings(Database(DEFAULT_SETTINGS.db_path), DEFAULT_SETTINGS, WORKSPACE_ID)
    chunks, _ = build_chunks(dataset_dir=DATA, manifest=manifest, documents=docs, settings=settings)
    by_doc_page = {}
    for c in chunks:
        by_doc_page.setdefault((c["document_id"], c["page_number"]), []).append(c)

    def pick_chunk(doc, page, evidence_text):
        pool = by_doc_page.get((doc, page), [])
        if not pool:
            return []
        needle = norm(evidence_text)[:24]
        if not needle:
            return [pool[0]["id"]]
        scored = []
        for c in pool:
            ct = norm(c["text"])
            score = 1 if needle in ct else (len(set(needle) & set(ct)) / max(1, len(set(needle))))
            scored.append((score, c["id"]))
        scored.sort(reverse=True)
        return [scored[0][1]] if scored[0][0] > 0 else [pool[0]["id"]]

    for fn in ["gold_v3.jsonl", "gold_v3_variants.jsonl"]:
        rows = load_jsonl(DATA / fn)
        changed = 0
        for g in rows:
            for e in g.get("evidence", []):
                old = e["chunk_ids_by_index"].get(INDEX_VERSION, [])
                new = pick_chunk(e["document_id"], e["pdf_page"], e["evidence_text"])
                if new != old:
                    changed += 1
                e["chunk_ids_by_index"] = {INDEX_VERSION: new}
        (DATA / fn).write_text("\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows) + "\n", encoding="utf-8")
        print(fn, "evidence remapped", changed)

    import hashlib
    freeze = json.load(open(DATA / "freeze_manifest.json", encoding="utf-8"))
    for fn in ["gold_v3.jsonl", "gold_v3_variants.jsonl"]:
        freeze["files"][fn] = hashlib.sha256((DATA / fn).read_bytes()).hexdigest()
    freeze["note"] = "v3 题库冻结；证据 chunk 映射修正为单一最匹配 chunk（句子级证据）；原 v1/v2 冻结文件未改动。"
    (DATA / "freeze_manifest.json").write_text(json.dumps(freeze, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("freeze hashes updated")


if __name__ == "__main__":
    main()
