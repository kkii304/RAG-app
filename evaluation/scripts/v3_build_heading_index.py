"""v3 阶段 1-2：抽取 PDF 小标题并回填 chunk 的 heading_path 元数据。

注意：只改评测元数据（chunk_manifest.jsonl 的 heading_path、heading_index.jsonl），
不改 chunk_id / 文本 / 边界 / embedding，也不改 B 运行时的切块逻辑，
以保证被测系统与第一轮、v2 完全一致。
"""
import json
import re
import unicodedata
from pathlib import Path

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[2]
DS = ROOT / "evaluation/datasets/marxism_v3"
CORPUS_ROOT = (DS / "../../../../评测文档").resolve()


def jl(p):
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


def wj(p, rows):
    p.write_text("\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows) + "\n", encoding="utf-8")


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s)
    s = re.sub(r"[\s\u3000\x81-\x9f]", "", s)
    return s.strip()


P1 = re.compile(r"^[一二三四五六七八九十]{1,3}[、.．]")
P1D = re.compile(r"^\d{1,2}[.、．]")
P2 = re.compile(r"^[（(][一二三四五六七八九十]{1,3}[)）]")
P2D = re.compile(r"^\d{1,2}\.\d{1,2}[.、．]")
NOISE = re.compile(r"(摘要|关键词|中图分类号|文献标识码|文章编号|收稿日期|作者简介|参考文献|基金项目|doi|http|全集|出版社|学报)", re.I)


def level_of(s):
    if P2.match(s) or P2D.match(s):
        return 2
    if P1.match(s) or P1D.match(s):
        return 1
    return 0


def extract_headings(path, doc_id):
    reader = PdfReader(str(path))
    out = []
    for pno, page in enumerate(reader.pages, start=1):
        for raw in (page.extract_text() or "").splitlines():
            s = norm(raw)
            if not (4 <= len(s) <= 34) or NOISE.search(s):
                continue
            if level_of(s) == 0:
                continue
            if re.search(r"[。；，：？！]$", s):
                continue
            if re.match(r"^(19|20)\d{2}年|^第\d+卷|^\d{3,4}$", s):
                continue
            out.append({"document_id": doc_id, "pdf_page": pno, "heading": s, "level": level_of(s)})
    return out


# 4 篇 PDF 文本层极乱、无编号小节标题；按摘要与正文主题人工归纳标题，
# 只作评测元数据，题目证据仍落到具体 pdf_page 与文本片段。
MANUAL_HEADINGS = {
    "paper_04": [
        (1, "一、对黑格尔法哲学的双重批判", 1),
        (2, "二、家庭和市民社会与国家之间的关系", 1),
        (4, "三、对王权与君主立宪制的批判", 1),
        (5, "四、对行政权中介作用的批判", 1),
        (6, "五、对立法权与等级要素的批判", 1),
        (7, "六、普选制与市民社会的政治存在", 1),
    ],
    "paper_05": [
        (1, "一、黑格尔市民社会辩证法中的劳动概念", 1),
        (3, "二、劳动的消极方面是黑格尔市民社会辩证法的断裂点", 1),
        (5, "三、马克思对黑格尔市民社会概念的放弃与重构", 1),
        (6, "四、占有、承认与所有权", 1),
    ],
    "paper_09": [
        (2, "一、《论犹太人问题》与《导言》的写作时序", 1),
        (3, "二、理论就是实践：从自我意识到感性存在", 1),
        (4, "三、法哲学批判与德国现实的支点", 1),
        (5, "四、人格、类形式与长子继承制批判", 1),
        (6, "五、现实的人与感性活动", 1),
        (7, "六、青年黑格尔派与共产主义理论的接受", 1),
        (8, "七、无产阶级的出场及其特征", 1),
    ],
    "paper_10": [
        (1, "一、黑格尔市民社会体系的三个环节与主要特征", 1),
        (2, "二、市民社会概念的历史演变", 1),
        (3, "三、黑格尔对现代市民社会概念的确立", 1),
        (4, "四、需要的体系", 1),
        (6, "五、司法", 1),
        (9, "六、警察", 1),
        (10, "七、同业公会与国家的关系", 1),
    ],
}
BAD_HEADING = re.compile(r"^[（(][一二三四五六七八九十]{1,3}[)）]》")


def main():
    docs = jl(DS / "corpus_manifest.jsonl")
    headings = []
    for d in docs:
        rows = extract_headings(CORPUS_ROOT / d["path"], d["id"])
        rows = [r for r in rows if not BAD_HEADING.match(r["heading"])]  # 清理栏间残留伪标题
        for r in rows:
            r["heading_source"] = "auto"
        for page, heading, lv in MANUAL_HEADINGS.get(d["id"], []):
            rows.append({"document_id": d["id"], "pdf_page": page, "heading": heading,
                         "level": lv, "heading_source": "manual_topic"})
        headings.extend(rows)
        print(d["id"], len(rows), " | ".join(f"p{r['pdf_page']}:{r['heading']}" for r in rows[:4]))

    seen = set(); unique = []
    for r in headings:
        key = (r["document_id"], r["pdf_page"], r["heading"])
        if key in seen:
            continue
        seen.add(key); unique.append(r)
    # 篇内顺序与层级编号
    counts = {}
    for r in unique:
        k = r["document_id"]
        counts[k] = counts.get(k, 0) + 1
        r["order"] = counts[k]
    wj(DS / "heading_index.jsonl", unique)

    # 回填 chunk 的 heading_path：按页取最近的上级 + 本级标题
    by_doc = {}
    for r in unique:
        by_doc.setdefault(r["document_id"], []).append(r)
    chunks = jl(DS / "chunk_manifest.jsonl")
    for c in chunks:
        hs = [h for h in by_doc.get(c["document_id"], []) if h["pdf_page"] <= c["pdf_page"]]
        path = []
        for h in hs[-2:]:
            path.append(h["heading"])
        c["heading_path"] = path
    wj(DS / "chunk_manifest.jsonl", chunks)

    filled = sum(1 for c in chunks if c["heading_path"])
    out = {
        "method": "pypdf 文本层抽标题行（编号小节）+ 文本层混乱论文的人工主题归纳，按页回填 chunk",
        "auto_headings": sum(1 for r in unique if r["heading_source"] == "auto"),
        "manual_topic_headings": sum(1 for r in unique if r["heading_source"] == "manual_topic"),
        "heading_count": len(unique),
        "chunk_count": len(chunks),
        "chunks_with_heading": filled,
        "note": "heading_path 仅为评测元数据，不影响 B 的切块与检索；chunk_id/文本/embedding 与 v2 完全一致。",
        "per_document": {d: sum(1 for r in unique if r["document_id"] == d) for d in sorted(by_doc)},
    }
    (DS / "heading_index_audit.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("headings", len(unique), "chunks with heading", filled, "/", len(chunks))
    print("audit", DS / "heading_index_audit.json")


if __name__ == "__main__":
    main()
