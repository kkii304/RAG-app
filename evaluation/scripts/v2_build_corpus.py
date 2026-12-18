"""第二轮阶段 1-2：语料解析抽检、切块、索引快照与证据映射。

关键：直接复用 B 运行时的 build_chunks，保证 chunk_id / 边界 / embedding_text
与阶段 8 完全一致，使 gold 的 chunk_ids_by_index 映射真实有效。
"""
from __future__ import annotations

import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pypdf import PdfReader

from app.chunking import ChunkConfig
from app.config import DEFAULT_SETTINGS
from app.db import Database
from app.model_config import effective_settings
from evaluation.scripts.run_smoke import build_chunks, load_json, load_jsonl

DATASET_DIR = ROOT / "evaluation" / "datasets" / "marxism_v2"
WORKSPACE_ID = "4d51dd35-0c0b-40b2-8d14-fcb31c67597e"


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows) + "\n",
        encoding="utf-8",
    )


def write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sample_pages(n: int, doc_offset: int) -> list[int]:
    """每篇分层采样：1/4、1/2、3/4、末页，再加一个错开页，保证合计 >=20。"""
    candidates = {
        1,
        max(1, n // 4),
        max(1, n // 2),
        max(1, 3 * n // 4),
        n,
        min(n, max(1, n // 3 + doc_offset % 3)),
    }
    return sorted(p for p in candidates if 1 <= p <= n)


def main() -> int:
    manifest = load_json(DATASET_DIR / "dataset.json")
    documents = load_jsonl(DATASET_DIR / manifest["corpus_manifest"])
    settings = effective_settings(
        Database(DEFAULT_SETTINGS.db_path), DEFAULT_SETTINGS, WORKSPACE_ID
    )
    corpus_root = DATASET_DIR / str(manifest["corpus_root"])
    print("corpus_root:", corpus_root.resolve())
    print("embedding_backend:", settings.embedding_backend, "model:", settings.embedding_local_model)

    # ---------- 阶段 1：文本层抽检（不使用 OCR，纯文本层读取） ----------
    ocr_rows: list[dict] = []
    page_rows: list[dict] = []
    empty_pages: list[str] = []
    for d_idx, doc in enumerate(documents):
        path = corpus_root / str(doc["path"])
        reader = PdfReader(str(path))
        n = len(reader.pages)
        texts = [(reader.pages[i].extract_text() or "") for i in range(n)]
        for i, text in enumerate(texts, start=1):
            stripped = text.strip()
            line_count = len([x for x in stripped.splitlines() if x.strip()])
            page_rows.append(
                {
                    "document_id": doc["id"],
                    "pdf_page": i,
                    "printed_page": None,
                    "status": "ok" if len(stripped) >= 100 else ("short" if stripped else "empty"),
                    "char_count": len(stripped),
                    "line_count": line_count,
                    "text_sha256": sha256_text(text),
                    "first_line": next((x.strip()[:40] for x in stripped.splitlines() if x.strip()), ""),
                    "last_line": next((x.strip()[-40:] for x in reversed(stripped.splitlines()) if x.strip()), ""),
                    "page_region": "body",
                }
            )
            if len(stripped) < 100:
                empty_pages.append(f"{doc['id']}:p{i}")
        for p in sample_pages(n, d_idx):
            row = next(r for r in page_rows if r["document_id"] == doc["id"] and r["pdf_page"] == p)
            ocr_rows.append(
                {
                    "document_id": doc["id"],
                    "pdf_page": p,
                    "text_layer_chars": row["char_count"],
                    "line_count": row["line_count"],
                    "has_text_layer": row["char_count"] >= 100,
                    "ocr_applied": False,
                    "scan_suspected": row["char_count"] < 100,
                }
            )
    write_jsonl(DATASET_DIR / "page_map.jsonl", page_rows)
    write_jsonl(DATASET_DIR / "ocr_sample.jsonl", ocr_rows)
    sampled_ok = sum(1 for r in ocr_rows if r["has_text_layer"])
    ocr_audit = {
        "method": "pypdf 文本层直接抽取；分层抽检确认无扫描页，未触发 OCR",
        "sampled_pages": len(ocr_rows),
        "sampled_with_text_layer": sampled_ok,
        "sampled_scan_suspected": [f"{r['document_id']}:p{r['pdf_page']}" for r in ocr_rows if r["scan_suspected"]],
        "low_text_pages_all": empty_pages,
        "gate_sampled_pages_at_least_20": len(ocr_rows) >= 20,
        "gate_no_scan_pages": all(r["has_text_layer"] for r in ocr_rows),
        "ocr_backend": settings.ocr_backend,
        "ocr_language": settings.ocr_language or "user_profile",
    }
    write_json(DATASET_DIR / "ocr_audit.json", ocr_audit)
    print("OCR audit: sampled", len(ocr_rows), "text_layer_ok", sampled_ok, "low_text_pages", len(empty_pages))

    # ---------- 阶段 2：切块 + 本地 embedding（与 B 完全同一函数） ----------
    chunks, warnings = build_chunks(
        dataset_dir=DATASET_DIR, manifest=manifest, documents=documents, settings=settings
    )
    print("chunks:", len(chunks), "warnings:", warnings[:5])
    cfg = ChunkConfig(chunk_size=settings.chunk_size, chunk_overlap=settings.chunk_overlap)
    index_version = f"{cfg.strategy}_{cfg.chunk_size}_{cfg.chunk_overlap}_{cfg.config_hash}"

    chunk_rows = []
    for chunk in chunks:
        chunk_rows.append(
            {
                "chunk_id": chunk["id"],
                "document_id": chunk["document_id"],
                "index_version": index_version,
                "pdf_page": chunk["page_number"],
                "location": chunk["location"],
                "heading_path": [],
                "unit_type": "chunk",
                "char_count": len(chunk["text"]),
                "text_sha256": sha256_text(chunk["text"]),
                "parent_char_count": len(chunk.get("parent_text") or ""),
                "parent_sha256": sha256_text(chunk.get("parent_text") or ""),
                "embedding_source": chunk["embedding_source"],
                "embedding_dim": len(json.loads(chunk["embedding"])) if chunk["embedding"] != "[]" else 0,
            }
        )
    write_jsonl(DATASET_DIR / "chunk_manifest.jsonl", chunk_rows)
    # 索引快照：供复现与证据映射核查，不改 B 运行时行为
    write_jsonl(
        DATASET_DIR / "chunk_embeddings.jsonl",
        [
            {
                "chunk_id": c["id"],
                "embedding_source": c["embedding_source"],
                "embedding_text_sha256": sha256_text(c["embedding_text"]),
                "embedding": c["embedding"],
                "search_tokens": c["search_tokens"],
            }
            for c in chunks
        ],
    )

    by_doc = Counter(r["document_id"] for r in chunk_rows)
    corpus_audit = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "dataset": "marxism_v2",
        "document_count": len(documents),
        "page_count": len(page_rows),
        "chunk_count": len(chunk_rows),
        "chunks_by_document": dict(sorted(by_doc.items())),
        "index_version": index_version,
        "embedding_source": chunks[0]["embedding_source"] if chunks else None,
        "embedding_dim": chunk_rows[0]["embedding_dim"] if chunk_rows else 0,
        "build_warnings": warnings,
        "gates": {
            "all_documents_have_chunks": all(by_doc.get(d["id"], 0) > 0 for d in documents),
            "ocr_sampled_no_scan_pages": ocr_audit["gate_no_scan_pages"],
            "ocr_sample_size_ok": ocr_audit["gate_sampled_pages_at_least_20"],
            "chunk_ids_unique": len({r["chunk_id"] for r in chunk_rows}) == len(chunk_rows),
            "all_embeddings_present": all(r["embedding_dim"] > 0 for r in chunk_rows),
        },
    }
    corpus_audit["all_pass"] = all(corpus_audit["gates"].values())
    write_json(DATASET_DIR / "corpus_audit.json", corpus_audit)

    # 证据→chunk_id 稳定映射（阶段 2 要求）
    write_json(
        DATASET_DIR / "evidence_mapping.json",
        {
            "index_version": index_version,
            "chunk_id_format": "{document_id}:{chunk_index}",
            "built_by": "evaluation/scripts/v2_build_corpus.py (run_smoke.build_chunks)",
            "same_as_stage8": True,
            "note": "gold 的 evidence.chunk_ids_by_index 必须使用此 index_version 对应的 chunk_id；B 运行时重新调用同一函数生成相同 chunk。",
        },
    )
    print("index_version:", index_version)
    print("all_pass:", corpus_audit["all_pass"], corpus_audit["gates"])
    return 0 if corpus_audit["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
