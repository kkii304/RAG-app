"""P1 语义切块实验（零 API）：按相邻句语义相似度谷底断块，固定证据锚点 A/B 验证。

思路（与已证伪的"按小标题切块"完全不同）：
- 按句切分每个解析单元文本；用本地 bge-small-zh-v1.5 给相邻句打相似度；
- 在相似度谷底且累计长度接近 chunk_size 处断块（块内主题连贯、块长不固定 700）；
- 断出的"语义段"作为虚拟 ParsedUnit 交给生产 chunk_units，保证 parent_text/embedding_text 等元数据同构。

验证（决定性）：固定证据锚点 A/B —— 证据句文本不变，只换切块索引，比较软覆盖率与全证据达成率。
基线已知（base soft 0.4333 / full 0.24，来自 opt_p1_fixed_evidence_ab.py）。

三臂：
  base     : 生产字符硬切（复现冻结基线）
  semantic : 语义切块（相似度谷底断，目标块长 = chunk_size）
  semantic_w: 语义切块 + 更宽松断点（谷底阈值更低 → 块更长、更接近父窗口覆盖）

不改任何冻结产物与生产配置；结果写 results/opt_p1_semantic_chunk/。
用法（须用 .venv）：
    .venv/Scripts/python.exe -u evaluation/scripts/opt_p1_semantic_chunk.py
"""
from __future__ import annotations

import json
import re
import sys
import time
from dataclasses import replace
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.chunking import ChunkConfig, chunk_units  # noqa: E402
from app.config import DEFAULT_SETTINGS  # noqa: E402
from app.db import Database  # noqa: E402
from app.embeddings import embed_texts  # noqa: E402
from app.model_config import effective_settings  # noqa: E402
from app.parsing import ParseResult, ParsedUnit, parse_file  # noqa: E402
from app.retrieval import clear_retrieval_index_cache  # noqa: E402
from app.text import tokenize  # noqa: E402
from evaluation.scripts.evaluate_b_retrieval import load_jsonl  # noqa: E402
from evaluation.scripts.opt_p0_k_sweep import retrieve_ranklist  # noqa: E402
from evaluation.scripts.opt_p1_chunk_clean import CORPUS_ROOT  # noqa: E402
from evaluation.scripts.retrieval_metrics_dual import norm_text  # noqa: E402
from evaluation.scripts.opt_p1_fixed_evidence_ab import probe_coverage  # noqa: E402

DS = ROOT / "evaluation/datasets/marxism_v3"
RUN = ROOT / "evaluation/results/gold_v3_b_150"
OUT = ROOT / "evaluation/results/opt_p1_semantic_chunk"
WORKSPACE = "4d51dd35-0c0b-40b2-8d14-fcb31c67597e"

SENT_SPLIT = re.compile(r"(?<=[。！？!?；;])")


def split_sentences(text: str) -> list[str]:
    parts = [s.strip() for s in SENT_SPLIT.split(text)]
    return [s for s in parts if s]


def semantic_boundaries(sents: list[str], sims: np.ndarray, target: int,
                        valley_factor: float) -> list[int]:
    """返回断点索引列表（每段的起始句 idx），贪心：累计到 target 后在局部谷底断。"""
    if len(sents) <= 1:
        return [0]
    bounds = [0]
    start = 0
    lens = [len(s) for s in sents]
    total = sum(lens)
    if total <= target:
        return [0]
    n = len(sents)
    while start < n - 1:
        acc = 0
        i = start
        while i < n - 1 and acc < target:
            acc += lens[i]
            i += 1
        if i >= n - 1:
            break
        # 在 [start+1, i] 范围找相似度最低的相邻句界面作为断点（断在 i 与 i-1 之间）
        lo = max(start + 1, i - 3)
        hi = min(i, n - 1)
        candidates = range(lo, hi + 1)
        # sims[k] = sim(sents[k], sents[k+1])，界面 k 对应在句 k 之后断
        cut = min(candidates, key=lambda k: sims[k] if k < len(sims) else 1.0)
        # 太低阈值不强行断（避免碎片）；允许在谷底断
        if cut <= start:
            cut = i
        bounds.append(cut)
        start = cut
    return bounds


def build_semantic_units(doc, settings, target: int, valley_factor: float):
    """把文档解析单元重写为语义段虚拟单元（保留页/位置元数据）。"""
    src = CORPUS_ROOT / doc["path"]
    parsed = parse_file(src, src.suffix.lower())
    # 收集所有句子与来源单元（跨页拼接，按原文顺序）
    sents, owner = [], []
    for u in parsed.units:
        if u.unit_type == "table":
            # 表格单元不参与语义切块，原样保留
            continue
        for s in split_sentences(u.text):
            sents.append(s)
            owner.append(u)
    if not sents:
        return parsed

    emb = embed_texts(sents, settings, purpose="document")
    vecs = np.asarray(emb.vectors, dtype=np.float32)
    if vecs.shape[0] != len(sents):
        sims = np.zeros(max(0, len(sents) - 1), dtype=np.float32)
    else:
        norm = np.linalg.norm(vecs, axis=1, keepdims=True) + 1e-9
        vs = vecs / norm
        sims = np.sum(vs[:-1] * vs[1:], axis=1)

    bounds = semantic_boundaries(sents, sims, target, valley_factor)
    bounds = bounds + [len(sents)]
    new_units = []
    for a, b in zip(bounds[:-1], bounds[1:]):
        text = "".join(sents[a:b])
        if not text.strip():
            continue
        owners = owner[a:b]
        first = owners[0] if owners else None
        new_units.append(ParsedUnit(
            text=text,
            location=first.location if first else "全文",
            unit_type="content",
            heading_path=first.heading_path if first else (),
            page_number=first.page_number if first else None,
            slide_number=first.slide_number if first else None,
            sheet_name=first.sheet_name if first else None,
            table_header=None,
        ))
    # 表格单元补回
    for u in parsed.units:
        if u.unit_type == "table":
            new_units.append(u)
    return ParseResult(units=new_units, warnings=list(parsed.warnings))


def build_arm(documents, settings, mode: str):
    cfg = ChunkConfig(chunk_size=settings.chunk_size, chunk_overlap=settings.chunk_overlap)
    chunks = []
    for doc in documents:
        src = CORPUS_ROOT / doc["path"]
        if mode == "base":
            parsed = parse_file(src, src.suffix.lower())
        else:
            factor = 0.0 if mode == "semantic" else 0.15  # wide: 谷底阈值更低→块更长
            target = cfg.chunk_size if mode == "semantic" else int(cfg.chunk_size * 1.4)
            parsed = build_semantic_units(doc, settings, target, factor)
        units = chunk_units(parsed, document_name=str(doc["title"]),
                            ext=src.suffix.lower(), config=cfg)
        for idx, u in enumerate(units):
            emb_text = u.embedding_text or f"{doc['title']}\n{u.location}\n{u.text}"
            chunks.append({
                "id": f"{doc['id']}:{idx}",
                "document_id": doc["id"],
                "document_name": str(doc["title"]),
                "text": u.text,
                "parent_text": u.parent_text or "",
                "embedding_text": emb_text,
                "search_tokens": json.dumps(tokenize(emb_text), ensure_ascii=False),
                "embedding": "[]",
                "embedding_source": "pending",
            })
    t = time.time()
    emb = embed_texts([c["embedding_text"] for c in chunks], settings, purpose="document")
    for c, v in zip(chunks, emb.vectors):
        c["embedding"] = json.dumps(list(map(float, v)), separators=(",", ":"))
        c["embedding_source"] = emb.source
    print(f"  [{mode}] {len(chunks)} chunks, embedded in {round(time.time()-t,1)}s", flush=True)
    return chunks


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    settings = effective_settings(Database(DEFAULT_SETTINGS.db_path), DEFAULT_SETTINGS, WORKSPACE)
    manifest = json.loads((DS / "dataset.json").read_text(encoding="utf-8"))
    documents = load_jsonl(DS / manifest["corpus_manifest"])
    gold = {r["id"]: r for r in load_jsonl(DS / "gold_v3.jsonl")}
    outputs = {r["id"]: r for r in load_jsonl(RUN / "rag_outputs.jsonl")}

    items = []
    for qid, row in gold.items():
        if row["task_type"] == "no_answer":
            continue
        out = outputs.get(qid)
        if not out or not out.get("query_plan"):
            continue
        from evaluation.scripts.opt_p0_k_sweep import plan_from_dict
        probes = [norm_text(e["evidence_text"])[:18]
                  for e in row["evidence"] if e.get("required", True)]
        probes = [p for p in probes if p]
        items.append({"id": qid, "task_type": row["task_type"],
                      "queries": plan_from_dict(out["query_plan"]).queries,
                      "probes": probes})
    print("evaluable", len(items), flush=True)

    result = {"meta": {"note": "语义切块固定证据锚点 A/B（零 API，本地 bge 断句+检索）",
                       "evaluable": len(items)}, "arms": {}}
    for mode in ("base", "semantic", "semantic_w"):
        t0 = time.time()
        clear_retrieval_index_cache()
        chunks = build_arm(documents, settings, mode)
        corpus = {c["id"]: norm_text(c["text"] + "\n" + c.get("parent_text", "")) for c in chunks}
        per_q = []
        for it in items:
            ranklist = retrieve_ranklist(settings, chunks, it["queries"], 20)[:20]
            blob = "\n".join(corpus.get(cid, "") for cid in ranklist)
            softs = [probe_coverage(blob, p) for p in it["probes"]]
            full = bool(softs) and all(s >= 0.5 for s in softs)
            per_q.append({"id": it["id"], "task_type": it["task_type"],
                          "soft": sum(softs) / len(softs) if softs else 0,
                          "full": full})
        def agg(rows):
            n = len(rows)
            return {"n": n,
                    "mean_soft_coverage": round(sum(r["soft"] for r in rows)/n, 4) if n else 0,
                    "full_evidence@20": round(sum(r["full"] for r in rows)/n, 4) if n else 0}
        result["arms"][mode] = {
            "overall": agg(per_q),
            "by_task_type": {t: agg([r for r in per_q if r["task_type"] == t])
                             for t in ("single_doc_fact", "multihop")},
            "chunks": len(chunks), "elapsed_s": round(time.time() - t0, 1),
        }
        a = result["arms"][mode]
        print(f"{mode}: soft {a['overall']['mean_soft_coverage']} full {a['overall']['full_evidence@20']} "
              f"| single {a['by_task_type']['single_doc_fact']['mean_soft_coverage']} "
              f"multi {a['by_task_type']['multihop']['mean_soft_coverage']} "
              f"| chunks {a['chunks']} | {a['elapsed_s']}s", flush=True)

    (OUT / "semantic_chunk_ab.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    base = result["arms"]["base"]["overall"]
    sem = result["arms"]["semantic"]["overall"]
    wide = result["arms"]["semantic_w"]["overall"]
    passed = sem["mean_soft_coverage"] > base["mean_soft_coverage"] and \
             sem["full_evidence@20"] > base["full_evidence@20"]
    md = ["# P1 语义切块固定证据锚点 A/B（零 API）\n",
          f"证据句文本不变，只换切块索引；{len(items)} 题。\n",
          "| 臂 | 切块数 | 软覆盖率 | 全证据@20 | 单文档 soft | 多跳 soft |",
          "|---|---:|---:|---:|---:|---:|"]
    for mode in ("base", "semantic", "semantic_w"):
        a = result["arms"][mode]
        md.append(f"| {mode} | {a['chunks']} | {a['overall']['mean_soft_coverage']:.4f} | "
                  f"{a['overall']['full_evidence@20']:.4f} | "
                  f"{a['by_task_type']['single_doc_fact']['mean_soft_coverage']:.4f} | "
                  f"{a['by_task_type']['multihop']['mean_soft_coverage']:.4f} |")
    md.append(f"\n- 验收（semantic 软覆盖与全证据均高于 base）：**{'通过' if passed else '不通过'}**。\n")
    md.append("- 注：固定证据锚点 A/B 是切块实验唯一干净因果对比；常规 strict/parent FER 因切块边界变化不可跨臂比。\n")
    (OUT / "SEMANTIC_CHUNK_REPORT.md").write_text("\n".join(md), encoding="utf-8")
    print("wrote semantic_chunk_ab.json and SEMANTIC_CHUNK_REPORT.md", flush=True)
    print("VERDICT", "PASS" if passed else "FAIL", flush=True)


if __name__ == "__main__":
    main()
