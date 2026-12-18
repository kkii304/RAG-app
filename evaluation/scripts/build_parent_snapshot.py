"""物化 chunk_id -> parent_text 快照，供双口径检索评测复用（零 API）。

只用 v3 冻结语料与生产同款切块配置（settings 的 chunk_size/overlap），
产物 parent_text_snapshot.json 写入数据集目录。不改动任何冻结文件（新增文件）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import DEFAULT_SETTINGS  # noqa: E402
from app.db import Database  # noqa: E402
from app.model_config import effective_settings  # noqa: E402
from evaluation.scripts.run_smoke import build_chunks  # noqa: E402

DS = ROOT / "evaluation/datasets/marxism_v3"
WORKSPACE = "4d51dd35-0c0b-40b2-8d14-fcb31c67597e"


def main():
    settings = effective_settings(
        Database(DEFAULT_SETTINGS.db_path), DEFAULT_SETTINGS, WORKSPACE
    )
    manifest = json.load(open(DS / "dataset.json", encoding="utf-8"))
    documents = [
        json.loads(line)
        for line in (DS / manifest["corpus_manifest"]).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    chunks, warnings = build_chunks(
        dataset_dir=DS, manifest=manifest, documents=documents, settings=settings
    )
    import hashlib
    snapshot = {
        c["id"]: c.get("parent_text", "") or c.get("text", "") for c in chunks
    }
    out = DS / "parent_text_snapshot.json"
    out.write_text(
        json.dumps(snapshot, ensure_ascii=False), encoding="utf-8"
    )
    # 父块单元 hash：同 hash = 同一 parent_text = context_expand_parent 下的等价单元
    parent_unit = {
        c["id"]: hashlib.sha256(
            (c.get("parent_text", "") or c.get("text", "")).encode("utf-8")
        ).hexdigest()[:16]
        for c in chunks
    }
    unit_path = DS / "parent_unit_snapshot.json"
    unit_path.write_text(json.dumps(parent_unit, ensure_ascii=False), encoding="utf-8")
    distinct = len(set(parent_unit.values()))
    print("wrote", out, "chunks", len(snapshot),
          "nonempty_parent", sum(1 for v in snapshot.values() if v),
          "distinct_parent_units", distinct, "warnings", warnings[:3])


if __name__ == "__main__":
    main()
