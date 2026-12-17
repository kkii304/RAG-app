"""P1 优化实验（零 API）：字间空格清洗 + 按小标题切块，四臂 A/B 对照。

复用 B 阶段冻结的 query_plan，只重建 chunk 索引（文本清洗 / 切块边界），
重跑检索并用 evidence_text 重新映射证据，计算 FER@20 双口径。
切块复用生产 parse_file + chunk_units（base 臂精确复现冻结基线），
仅在切块前注入"清洗文本"和"按小标题合并页单元"两个开关。
不改任何冻结产物；结果写入独立实验目录。

四臂：
  base    : 原始文本 + 700 字硬切（应复现 strict FER@20=0.2533 / parent=0.3867）
  clean   : 字间空格清洗 + 700 字硬切
  heading : 原始文本 + 按小标题边界切块
  both    : 清洗 + 按小标题切块

用法：
    python evaluation/scripts/opt_p1_chunk_clean.py
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.chunking import ChunkConfig, chunk_units  # noqa: E402
from app.embeddings import embed_texts  # noqa: E402
from app.parsing import ParseResult, ParsedUnit, parse_file  # noqa: E402
from app.query_planning import QueryPlan  # noqa: E402
from app.retrieval import clear_retrieval_index_cache  # noqa: E402
from app.text import tokenize  # noqa: E402
from evaluation.scripts.evaluate_b_retrieval import load_jsonl  # noqa: E402
from evaluation.scripts.opt_p0_k_sweep import retrieve_ranklist  # noqa: E402
from evaluation.scripts.retrieval_metrics_dual import norm_text  # noqa: E402

DS = ROOT / "evaluation/datasets/marxism_v3"
RUN = ROOT / "evaluation/results/gold_v3_b_150"
OUT = ROOT / "evaluation/results/opt_p1_chunk_clean"
CORPUS_ROOT = ROOT.parent / "评测文档"


def parent_unit_of(text: str) -> str:
    return hashlib.sha256(norm_text(text).encode("utf-8")).hexdigest()[:16]


def clean_cjk_spaces(text: str) -> str:
    """折叠汉字之间的空格；保留中英文/数字边界的空格。"""
    return re.sub(r"(?<=[\u4e00-\u9fff])[ \t\u3000]+(?=[\u4e00-\u9fff])", "", text)


def group_units_by_heading(parsed: ParseResult, doc_id: str,
                           headings: list[dict]) -> ParseResult:
    """把同一小节的连续页合并成一个页单元，使 chunk_units 按小节切块。

    heading_index 中每个 heading 开启一个小节，直到下一个 heading；
    该小节覆盖的页合并为一个 ParsedUnit（heading_path 指向该小节），
    page_number 取小节起始页。无标题页归入前一小节或"全文"。
    """
    hs = sorted([h for h in headings if h["document_id"] == doc_id],
                key=lambda x: x["order"])
    if not hs:
        return parsed
    starts = {h["pdf_page"]: h["heading"] for h in hs}
    pages = sorted([u for u in parsed.units if u.page_number is not None],
                   key=lambda u: u.page_number)
    if not pages:
        return parsed
    sections: list[tuple[str, int, list[ParsedUnit]]] = []
    cur_heading, cur_start, cur_units = "全文", pages[0].page_number, []
    for u in pages:
        if u.page_number in starts:
            if cur_units:
                sections.append((cur_heading, cur_start, cur_units))
            cur_heading, cur_start, cur_units = starts[u.page_number], u.page_number, []
        cur_units.append(u)
    if cur_units:
        sections.append((cur_heading, cur_start, cur_units))

    merged: list[ParsedUnit] = []
    for heading, start_page, units in sections:
        text = "\n\n".join(u.text for u in units)
        u = ParsedUnit(
            text=text,
            location=f"第 {start_page} 页",
            unit_type="page",
            heading_path=(heading,),
            page_number=start_page,
        )
        u._pages = [x.page_number for x in units]  # 覆盖的所有页，供证据重映射
        merged.append(u)
    return ParseResult(units=merged, warnings=list(parsed.warnings))


def build_arm(documents, headings, settings, do_clean, by_heading):
    """构造一个臂的 chunks；返回 (chunks, unit_map)。unit_map: cid -> meta。"""
    cfg = ChunkConfig(chunk_size=settings.chunk_size, chunk_overlap=settings.chunk_overlap)
    chunks, unit_map = [], {}
    for doc in documents:
        src = CORPUS_ROOT / doc["path"]
        parsed = parse_file(src, src.suffix.lower())
        if do_clean:
            parsed = ParseResult(
                units=[ParsedUnit(
                    **{**vars(u), "text": clean_cjk_spaces(u.text)}
                ) for u in parsed.units],
                warnings=list(parsed.warnings),
            )
        if by_heading:
            parsed = group_units_by_heading(parsed, doc["id"], headings)
        # 切块前：每个 page_number（起始页）-> 该 unit 覆盖的所有页
        start_to_pages = {}
        for u in parsed.units:
            pages = getattr(u, "_pages", None) or (
                [u.page_number] if u.page_number is not None else []
            )
            start_to_pages[u.page_number] = pages
        units = chunk_units(parsed, document_name=str(doc["title"]),
                            ext=src.suffix.lower(), config=cfg)
        for idx, unit in enumerate(units):
            pages_of_unit = start_to_pages.get(unit.page_number,
                [unit.page_number] if unit.page_number else [])
            cid = f"{doc['id']}:{idx}"
            emb_text = unit.embedding_text or (
                f"{doc['title']}\n{unit.location}\n{unit.text}"
            )
            parent = unit.parent_text or ""
            chunks.append({
                "id": cid,
                "document_id": doc["id"],
                "text": unit.text,
                "parent_text": parent,
                "embedding_text": emb_text,
                "search_tokens": json.dumps(tokenize(emb_text), ensure_ascii=False),
                "embedding": "[]",
                "embedding_source": "pending",
            })
            unit_map[cid] = {
                "document_id": doc["id"],
                "pages": pages_of_unit,
                "heading": unit.heading_path,
                "norm_text": norm_text(unit.text),
            }
    t = time.time()
    emb = embed_texts([c["embedding_text"] for c in chunks], settings, purpose="document")
    for c, v in zip(chunks, emb.vectors):
        c["embedding"] = json.dumps(v, separators=(",", ":"))
        c["embedding_source"] = emb.source
    print(f"  embedded {len(chunks)} chunks in {round(time.time()-t,1)}s ({emb.source})", flush=True)
    return chunks, unit_map


def remap_required(row, unit_map):
    """复刻 v3_fix_evidence_chunks.pick_chunk：每个必需证据映射到唯一最匹配 chunk。

    限定在 (document_id, pdf_page) 的 chunk 池内，避免 overlap 块重复命中使 required 膨胀。
    这样 base 臂可精确复现冻结基线（strict FER@20=0.2533）。
    """
    by_doc_page = defaultdict(list)
    for cid, meta in unit_map.items():
        for p in meta["pages"]:
            by_doc_page[(meta["document_id"], p)].append(cid)
    req = set()
    for ev in row["evidence"]:
        if not ev.get("required", True):
            continue
        pool = by_doc_page.get((ev["document_id"], ev.get("pdf_page")), [])
        if not pool:
            continue
        needle = norm_text(ev.get("evidence_text", ""))[:24]
        if not needle:
            req.add(pool[0])
            continue
        scored = []
        for cid in pool:
            ct = unit_map[cid]["norm_text"]
            score = 1 if needle in ct else len(set(needle) & set(ct)) / max(1, len(set(needle)))
            scored.append((score, cid))
        scored.sort(reverse=True)
        req.add(scored[0][1])
    return req


def plan_from_dict(d):
    return QueryPlan(
        original_query=d["original_query"],
        standalone_query=d["standalone_query"],
        expansions=tuple(d.get("expansions", ())),
        warning=d.get("warning"), method=d.get("method", "frozen"),
    )


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    from app.config import DEFAULT_SETTINGS
    from app.db import Database
    from app.model_config import effective_settings
    workspace = "4d51dd35-0c0b-40b2-8d14-fcb31c67597e"
    settings = effective_settings(Database(DEFAULT_SETTINGS.db_path), DEFAULT_SETTINGS, workspace)

    manifest = json.load(open(DS / "dataset.json", encoding="utf-8"))
    documents = load_jsonl(DS / manifest["corpus_manifest"])
    headings = load_jsonl(DS / "heading_index.jsonl")
    gold = {r["id"]: r for r in load_jsonl(DS / "gold_v3.jsonl")}
    outputs = {r["id"]: r for r in load_jsonl(RUN / "rag_outputs.jsonl")}

    items = []
    for qid, row in gold.items():
        if row["task_type"] == "no_answer":
            continue
        out = outputs.get(qid)
        if not out or not out.get("query_plan"):
            continue
        items.append({"id": qid, "row": row, "plan": plan_from_dict(out["query_plan"])})
    print("evaluable", len(items), flush=True)

    ALL_ARMS = {
        "base": (False, False),
        "clean": (True, False),
        "heading": (False, True),
        "both": (True, True),
    }
    import os
    only = os.environ.get("P1_ARMS", "").strip()
    selected = [x for x in only.split(",") if x in ALL_ARMS] if only else list(ALL_ARMS)
    arms = [(name, *ALL_ARMS[name]) for name in selected]
    result = {"meta": {
        "note": "P1 零 API 四臂：清洗汉字间空格 / 按小标题切块；复用冻结 query_plan；证据用 evidence_text 重映射；FER 双口径",
        "evaluable": len(items),
        "settings": {"chunk_size": settings.chunk_size, "chunk_overlap": settings.chunk_overlap,
                     "lexical": settings.retrieval_lexical_weight, "vector": settings.retrieval_vector_weight},
    }, "arms": {}}

    for name, do_clean, by_heading in arms:
        t0 = time.time()
        print(f"=== arm {name} clean={do_clean} heading={by_heading} ===", flush=True)
        clear_retrieval_index_cache()
        chunks, unit_map = build_arm(documents, headings, settings, do_clean, by_heading)
        punit = {c["id"]: parent_unit_of(c["parent_text"]) for c in chunks}

        # 切块无关的"证据文本覆盖"口径：把 top20 检索块的 text+parent 拼成规范化大串，
        # 检查每条必需证据句的前 18 字是否出现在其中。不依赖 chunk_id，也不依赖
        # parent_unit 的划分方式，因此可跨切块策略公平比较。
        chunk_text_norm = {c["id"]: norm_text(c["text"] + "\n" + c["parent_text"])
                           for c in chunks}
        arm_rows = []
        for it in items:
            ranklist = retrieve_ranklist(settings, chunks, it["plan"].queries, 20)
            top20 = ranklist[:20]
            req = remap_required(it["row"], unit_map)
            req_units = {punit[c] for c in req if c in punit}
            rank_units = {punit[c] for c in top20 if c in punit}
            # 文本覆盖口径：用原始必需证据句
            container = "".join(chunk_text_norm.get(c, "") for c in top20)
            ev_probes = [norm_text(ev.get("evidence_text", ""))[:18]
                         for ev in it["row"]["evidence"] if ev.get("required", True)]
            ev_probes = [p for p in ev_probes if p]
            text_covered = bool(ev_probes) and all(p in container for p in ev_probes)
            arm_rows.append({
                "id": it["id"], "task_type": it["row"]["task_type"],
                "req_n": len(req),
                "strict": bool(req) and req <= set(top20),
                "parent": bool(req_units) and req_units <= rank_units,
                "text_covered": text_covered,
            })

        def agg(rows):
            n = len(rows)
            return {
                "n": n,
                "strict_fer@20": round(sum(r["strict"] for r in rows) / n, 4) if n else 0,
                "parent_fer@20": round(sum(r["parent"] for r in rows) / n, 4) if n else 0,
                "text_cover@20": round(sum(r["text_covered"] for r in rows) / n, 4) if n else 0,
                "avg_req": round(sum(r["req_n"] for r in rows) / n, 2) if n else 0,
            }
        summary = {
            "overall": agg(arm_rows),
            "by_task_type": {
                t: agg([r for r in arm_rows if r["task_type"] == t])
                for t in ("single_doc_fact", "multihop")
            },
            "chunks": len(chunks),
            "elapsed_s": round(time.time() - t0, 1),
        }
        result["arms"][name] = summary
        print(f"  {name}: strict {summary['overall']['strict_fer@20']} parent {summary['overall']['parent_fer@20']} "
              f"textcov {summary['overall']['text_cover@20']} "
              f"| single {summary['by_task_type']['single_doc_fact']['text_cover@20']} "
              f"multi {summary['by_task_type']['multihop']['text_cover@20']} "
              f"| chunks {len(chunks)} avg_req {summary['overall']['avg_req']} "
              f"| {summary['elapsed_s']}s", flush=True)

    with open(OUT / "chunk_clean_results.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print("wrote", OUT / "chunk_clean_results.json", flush=True)


if __name__ == "__main__":
    main()
