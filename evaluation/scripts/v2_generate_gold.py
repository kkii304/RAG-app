"""第二轮 A 阶段（阶段 3-7）：由会话内智能体用确定性规则从真实 chunk 构造 gold_v2。

零外部 API 调用。与第一轮 generate_gold_300.py 的区别：
  - 题目/答案由本脚本据 evidence_quote 规则构造（不调用 LLM）
  - 证据必须来自真实 chunk 文本，且 chunk_ids_by_index 指向包含它的 chunk
  - 跨文档多跳题强制两个证据来自不同 document_id
  - allowed_document_ids 设为全部 10 篇，最大化干扰（真实多文档检索）
  - 填充 acceptable_answers，允许等价表述
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import DEFAULT_SETTINGS
from app.db import Database
from app.model_config import effective_settings
from evaluation.scripts.run_smoke import build_chunks, load_json, load_jsonl

DATASET_DIR = ROOT / "evaluation" / "datasets" / "marxism_v2"
WORKSPACE_ID = "4d51dd35-0c0b-40b2-8d14-fcb31c67597e"
SEED = 20261216
INDEX_VERSION = "recursive_v3_700_100_8fd5e396f8cbb247"
ALL_DOCS = [f"paper_{i:02d}" for i in range(1, 11)]

QUOTA = {"single_doc_fact": 60, "multihop": 180, "no_answer": 60}
SPLITS = {"dev": 120, "test": 120, "adversarial": 60}

# 领域概念白名单：既用于消歧题，也用于抽取有信息量的题目锚点
DISAMBIG = [
    "市民社会", "需要的体系", "异化劳动", "无产阶级", "同业公会", "警察和同业公会",
    "黑格尔法哲学批判", "法哲学批判", "历史唯物主义", "交往形式", "政治国家",
    "等级制", "锁闭商业国", "费希特", "私有制", "人的解放", "唯物史观",
    "资产阶级社会", "政治经济学批判", "市民社会辩证法", "阿基米德点",
    "现实的人", "国民经济学", "德意志意识形态", "穆勒评注", "论犹太人问题",
    "费尔巴哈", "市民社会历史观", "私人利益", "分工", "劳动",
]
# 句首无信息量的引导词（取锚点时要剥掉）
LEAD_WORDS = [
    "但是令人感到意外的是", "另一方面", "也就是说", "不仅如此", "事实上",
    "实际上", "如果说", "换言之", "其结果", "一方面", "虽然", "尽管",
    "因此", "所以", "然而", "不过", "但是", "由此", "据此", "为此",
    "在此", "这时", "当时", "此外", "而且", "并且", "同时", "籍此",
    "从", "在", "对", "就", "而", "即", "也", "还", "但", "这", "那", "其",
]


def anchor_of(s: str) -> str:
    """抽取有区分度的题目锚点：优先领域概念及其上下文，否则剥掉引导词后取句首。"""
    body = s.rstrip("。")
    for w in DISAMBIG:
        if w in body:
            i = body.index(w)
            return body[max(0, i - 4) : i + len(w) + 6].strip("，,、：: ")
    t = body
    for lead in sorted(LEAD_WORDS, key=len, reverse=True):
        if t.startswith(lead):
            t = t[len(lead) :]
            break
    return t[:14].strip("，,、：: ")

# ---------- 文本可读化（去除 PDF 字间空格，不改变语义） ----------
_CJK = r"\u4e00-\u9fff"
_PUNCT = r"\u3000-\u303f\uff00-\uffef"


def compact(text: str) -> str:
    # 先剥离 PDF 文本层里的控制字符/私有区字形（OCR 噪声）
    t = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ue000-\uf8ff]", "", text or "")
    t = t.replace("\u3000", " ").replace("\xa0", " ")
    t = re.sub(r"[ \t\r\n]+", " ", t)
    for _ in range(4):
        t = re.sub(rf"(?<=[{_CJK}{_PUNCT}\w])\s+(?=[{_CJK}{_PUNCT}\w])", "", t)
    return t.strip()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows) + "\n",
        encoding="utf-8",
    )


def write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ---------- 证据句抽取 ----------
_SENT_SPLIT = re.compile(r"(?<=[。！？；])")
_STOP = ("摘　要", "关键词", "参考文献", "中图分类号", "基金项目", "作者简介", "收稿日期", "文献标识码")


def sentences(chunk_text: str) -> list[str]:
    """抽取干净证据句；跳过 chunk 首尾句（切块边界常把句子截断）。"""
    parts = _SENT_SPLIT.split(chunk_text)
    out = []
    for idx, part in enumerate(parts):
        if idx == 0 or idx == len(parts) - 1:
            continue
        s = compact(part)
        if not (30 <= len(s) <= 130):
            continue
        if any(x in s for x in _STOP):
            continue
        cjk = sum(1 for c in s if "\u4e00" <= c <= "\u9fff")
        if cjk < 24 or cjk / len(s) < 0.75:
            continue
        if re.match(r"^\s*[\[\(（]?\s*\d", s):
            continue
        if re.search(r"第\s*[0-9０-９一二三四五六七八九十]+\s*页|全集|①|②|③|［|］", s):
            continue
        if re.match(r"^[一二三四五六七八九十]+、|^\（[一二三四五六七八九十]+\）|^\d+\.", s):
            continue
        if len(set(s)) < 12:
            continue
        out.append(s.rstrip("。！？；") + "。")
    return out


def concept_of(s: str) -> str:
    m = re.search(r"[《「]([^《」》]{2,20})[》」]", s)
    if m:
        return m.group(1)
    words = re.findall(r"[\u4e00-\u9fff]{2,8}", s)
    return words[0] if words else s[:12]


def make_qa(s: str) -> tuple[str, str, str, list[str]]:
    """指向性引述题：用证据句前段把题目锚定到唯一证据，避免病句和泛化题目。

    返回 (问题, 标准答案, 核心概念, 等价表述候选)。
    """
    body = s.rstrip("。")
    anchor = anchor_of(s)
    q = f"根据文献，在论述「{anchor}」时，文中给出的具体结论是什么？"
    acceptable: list[str] = []
    # 只把「冒号后的完整结论」列为等价表述：允许模型不重复引述锚点、
    # 直接给结论（即用户所说「答得比标准答案更好」的场景），但不放宽到半截句。
    if "：" in body or ":" in body:
        tail = re.split(r"[：:]", body, maxsplit=1)[1].strip()
        if len(tail) >= 6:
            acceptable.append(tail if tail.endswith("。") else tail + "。")
    return q, s, concept_of(s), acceptable


# ---------- 空白题（近邻概念难空白题） ----------
BLANK_TEMPLATES = [
    "知识源中是否给出了{c}在 2025 年的全国统计年报数据？具体数值是多少？",
    "知识源中是否收录了关于{c}的专门法律条文编号与生效日期？",
    "根据知识源，{c}这一研究团队的问卷调查样本量与回收率分别是多少？",
    "知识源中是否列出了{c}相关的全部参考文献 ISBN 编号？",
    "根据知识源，{c}在 2024 年国际会议上的报告页码范围是多少？",
    "知识源中是否提供了{c}的实验组与对照组具体人数及显著性水平？",
]
BLANK_CONCEPTS = [
    "市民社会", "黑格尔法哲学批判", "需要的体系", "异化劳动", "市民社会辩证法",
    "《德意志意识形态》", "《论犹太人问题》", "无产阶级", "同业公会", "历史唯物主义",
    "费希特锁闭商业国", "政治经济学批判", "交往形式", "分工", "司法与警察",
    "人的自由全面发展", "国家与市民社会关系", "青年马克思", "穆勒评注", "唯物史观",
]


def blank_questions(n: int = 60) -> list[str]:
    out = []
    for i in range(n):
        c = BLANK_CONCEPTS[i % len(BLANK_CONCEPTS)]
        t = BLANK_TEMPLATES[i % len(BLANK_TEMPLATES)]
        q = t.format(c=c)
        if q in out:
            q = q + f"（第 {i // len(BLANK_TEMPLATES) + 1} 组）"
        out.append(q)
    return out


# ---------- gold 记录组装（沿用 v1 schema） ----------
def base_record(
    *,
    question_id: str,
    split: str,
    task_type: str,
    subtype: str,
    difficulty: str,
    chapter: str,
    question: str,
    gold_answer: str,
    acceptable_answers: list[str],
    evidence_items: list[dict],  # {document_id, pdf_page, quote, chunk_id}
    key_points: list[str],
    should_abstain: bool,
    expected_behavior: str,
    notes: str,
) -> dict:
    evidence_rows, qrels, evidence_spans = [], [], []
    for i, item in enumerate(evidence_items, start=1):
        evidence_rows.append(
            {
                "evidence_id": f"ev-{question_id}-{i:02d}",
                "document_id": item["document_id"],
                "pdf_page": item["pdf_page"],
                "printed_page": None,
                "section": item["document_title"],
                "char_start": None,
                "char_end": None,
                "evidence_text": item["quote"],
                "required": True,
                "relevance": 3,
                "chunk_ids_by_index": {INDEX_VERSION: [item["chunk_id"]]},
            }
        )
        qrels.append(
            {
                "document_id": item["document_id"],
                "page": item["pdf_page"],
                "section": item["document_title"],
                "char_start": None,
                "char_end": None,
                "grade": 3,
            }
        )
        evidence_spans.append(item["quote"])
    return {
        "id": question_id,
        "group_id": question_id,
        "split": split,
        "task_type": task_type,
        "subtype": subtype,
        "difficulty": difficulty,
        "chapter": chapter,
        "question": question,
        "history": [],
        "gold_answer": gold_answer,
        "acceptable_answers": acceptable_answers,
        "evidence": evidence_rows,
        "evidence_spans": evidence_spans,
        "qrels": qrels,
        "should_abstain": should_abstain,
        "expected_behavior": expected_behavior,
        "citations_required": not should_abstain,
        "tenant_id": "tenant-demo",
        "allowed_document_ids": list(ALL_DOCS),
        "variant_of": None,
        "source_seed_id": None,
        "index_version": INDEX_VERSION,
        "review_status": "pending_human_review",
        "notes": notes,
        "key_points": key_points,
    }


def main() -> int:
    rng = random.Random(SEED)
    manifest = load_json(DATASET_DIR / "dataset.json")
    documents = load_jsonl(DATASET_DIR / manifest["corpus_manifest"])
    doc_title = {d["id"]: d["title"] for d in documents}
    settings = effective_settings(
        Database(DEFAULT_SETTINGS.db_path), DEFAULT_SETTINGS, WORKSPACE_ID
    )
    chunks, warnings = build_chunks(
        dataset_dir=DATASET_DIR, manifest=manifest, documents=documents, settings=settings
    )
    compact_by_id = {c["id"]: compact(c["text"]) for c in chunks}
    print("chunks", len(chunks), "warnings", len(warnings))

    # 证据句池：每个 chunk 挑最多 2 句，带文档信息
    pool: list[dict] = []
    for c in chunks:
        ss = sentences(c["text"])
        rng.shuffle(ss)
        for s in ss[:2]:
            pool.append(
                {
                    "sentence": s,
                    "chunk_id": c["id"],
                    "document_id": c["document_id"],
                    "document_title": doc_title[c["document_id"]],
                    "pdf_page": c["page_number"],
                    "concept": concept_of(s),
                }
            )
    print("evidence sentence pool", len(pool))
    by_doc = defaultdict(list)
    for p in pool:
        by_doc[p["document_id"]].append(p)
    for d in ALL_DOCS:
        print("  ", d, "sentences", len(by_doc[d]))

    def ev(item: dict) -> dict:
        return {
            "document_id": item["document_id"],
            "document_title": item["document_title"],
            "pdf_page": item["pdf_page"],
            "quote": item["sentence"],
            "chunk_id": item["chunk_id"],
        }

    gold: list[dict] = []

    # ---- 单文档事实题 60 ----
    singles = [p for d in ALL_DOCS for p in by_doc[d]]
    rng.shuffle(singles)
    used_single: set[str] = set()
    for i, p in enumerate(singles):
        if len([g for g in gold if g["task_type"] == "single_doc_fact"]) >= QUOTA["single_doc_fact"]:
            break
        if p["chunk_id"] in used_single:
            continue
        used_single.add(p["chunk_id"])
        q, a, _, acc = make_qa(p["sentence"])
        gold.append(
            base_record(
                question_id=f"gold2-s{len([g for g in gold if g['task_type']=='single_doc_fact'])+1:03d}",
                split="dev",
                task_type="single_doc_fact",
                subtype="gold2_single_chunk",
                difficulty="L2",
                chapter=p["document_title"],
                question=q,
                gold_answer=a,
                acceptable_answers=[p["sentence"]] + acc,
                evidence_items=[ev(p)],
                key_points=[p["sentence"]],
                should_abstain=False,
                expected_behavior="answer",
                notes="A（会话内智能体）由真实证据句确定性构造；零 API。",
            )
        )

    # ---- 跨文档多跳 120 + 消歧 60（分开生成，避免互相饿死） ----
    cross_used: set[tuple[str, str]] = set()
    multi_count = 0

    def add_multi(p1: dict, p2: dict, *, concept: str = "") -> None:
        nonlocal multi_count
        q1, a1, _, acc1 = make_qa(p1["sentence"])
        q2, a2, _, acc2 = make_qa(p2["sentence"])
        if concept:
            q = f"两篇不同文献都讨论了「{concept}」。请分别说明它们各自的相关论述。"
            subtype, difficulty = "gold2_disambiguation", "L4"
        else:
            q = f"请依据两篇不同文献分别回答：①{q1} ②{q2}"
            subtype, difficulty = "gold2_cross_document", "L3"
        multi_count += 1
        gold.append(
            base_record(
                question_id=f"gold2-m{multi_count:03d}",
                split="dev",
                task_type="multihop",
                subtype=subtype,
                difficulty=difficulty,
                chapter=f"{p1['document_title']}+{p2['document_title']}",
                question=q,
                gold_answer=f"①{a1}\n②{a2}",
                acceptable_answers=[p1["sentence"], p2["sentence"]] + acc1 + acc2,
                evidence_items=[ev(p1), ev(p2)],
                key_points=[p1["sentence"], p2["sentence"]],
                should_abstain=False,
                expected_behavior="answer",
                notes="A 构造：两条必经证据来自不同 PDF（跨文档多跳/同名异义消歧）；零 API。",
            )
        )

    # 概念索引：只用领域概念白名单，避免「主义」「批判」这类过泛词
    concept_index: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for p in pool:
        for w in DISAMBIG:
            if w in p["sentence"]:
                concept_index[w][p["document_id"]].append(p)
    concept_candidates = [
        w
        for w, dm in concept_index.items()
        if len(dm) >= 2 and sum(len(v) for v in dm.values()) >= 4
    ]
    rng.shuffle(concept_candidates)
    print("disambiguation concept candidates", len(concept_candidates))

    # 先生成消歧题：概念索引驱动，每个概念可贡献多个不同 chunk 对
    dis_count = 0
    for w in concept_candidates:
        if dis_count >= 60:
            break
        docs = [d for d in concept_index[w] if concept_index[w][d]]
        if len(docs) < 2:
            continue
        for _ in range(24):
            if dis_count >= 60:
                break
            d1, d2 = rng.sample(docs, 2)
            p1 = rng.choice(concept_index[w][d1])
            p2 = rng.choice(concept_index[w][d2])
            pair = tuple(sorted([p1["chunk_id"], p2["chunk_id"]]))
            if pair in cross_used:
                continue
            cross_used.add(pair)
            add_multi(p1, p2, concept=w)
            dis_count += 1
    # 补位：两句共享同一白名单概念也算近邻概念消歧
    for _ in range(60000):
        if dis_count >= 60:
            break
        p1, p2 = rng.sample(pool, 2)
        if p1["document_id"] == p2["document_id"]:
            continue
        pair = tuple(sorted([p1["chunk_id"], p2["chunk_id"]]))
        if pair in cross_used:
            continue
        common = [w for w in DISAMBIG if w in p1["sentence"] and w in p2["sentence"]]
        if not common:
            continue
        cross_used.add(pair)
        add_multi(p1, p2, concept=max(common, key=len))
        dis_count += 1
    print("disambiguation built", dis_count)

    # 再生成 120 道跨文档多跳题
    cross_count = 0
    for _ in range(40000):
        if cross_count >= 120:
            break
        d1, d2 = rng.sample(ALL_DOCS, 2)
        if not by_doc[d1] or not by_doc[d2]:
            continue
        p1, p2 = rng.choice(by_doc[d1]), rng.choice(by_doc[d2])
        pair = tuple(sorted([p1["chunk_id"], p2["chunk_id"]]))
        if pair in cross_used:
            continue
        cross_used.add(pair)
        add_multi(p1, p2)
        cross_count += 1
    print("cross_document built", cross_count)

    # ---- 空白题 60（近邻概念难空白题） ----
    for i, q in enumerate(blank_questions(60), start=1):
        gold.append(
            base_record(
                question_id=f"gold2-n{i:03d}",
                split="adversarial",
                task_type="no_answer",
                subtype="manual_missing_fact",
                difficulty="L4" if i % 2 else "L3",
                chapter="跨文档/边界",
                question=q,
                gold_answer="知识源无法回答。所给文献没有提供问题所要求的具体信息。",
                acceptable_answers=[],
                evidence_items=[],
                key_points=[],
                should_abstain=True,
                expected_behavior="state_insufficient",
                notes="A 构造的近邻概念难空白题：主题与语料高度相关，但所问具体信息不在任何文档中。",
            )
        )

    # ---- 划分：dev/test/adversarial = 120/120/60 ----
    answerable = [g for g in gold if not g["should_abstain"]]
    blank = [g for g in gold if g["should_abstain"]]
    rng.shuffle(answerable)
    for i, g in enumerate(answerable):
        g["split"] = "dev" if i < 120 else "test"
    for g in blank:
        g["split"] = "adversarial"

    # ID 重排为稳定顺序：s / m / n，保证可读且与 B/C 脚本兼容
    order = {"single_doc_fact": [], "multihop": [], "no_answer": []}
    for g in gold:
        order[g["task_type"]].append(g)
    final: list[dict] = []
    for prefix, rows in (("s", order["single_doc_fact"]), ("m", order["multihop"]), ("n", order["no_answer"])):
        for i, g in enumerate(rows, start=1):
            old = g["id"]
            g["id"] = f"gold2-{prefix}{i:03d}"
            g["group_id"] = g["id"]
            for e in g["evidence"]:
                e["evidence_id"] = e["evidence_id"].replace(old, g["id"])
            final.append(g)

    # ---- 校验 ----
    errors: list[str] = []
    if len(final) != 300:
        errors.append(f"题目总数 {len(final)} != 300")
    counts = Counter(g["task_type"] for g in final)
    if dict(counts) != QUOTA:
        errors.append(f"题型配额不符 {dict(counts)}")
    splits = Counter(g["split"] for g in final)
    if dict(splits) != SPLITS:
        errors.append(f"划分配额不符 {dict(splits)}")
    ids = [g["id"] for g in final]
    if len(set(ids)) != len(ids):
        errors.append("存在重复 ID")
    valid_chunks = {c["id"] for c in chunks}
    trace_issues = []
    for g in final:
        for e in g["evidence"]:
            cids = e["chunk_ids_by_index"].get(INDEX_VERSION, [])
            for cid in cids:
                if cid not in valid_chunks:
                    trace_issues.append(f"{g['id']} 无效 chunk {cid}")
                elif compact(e["evidence_text"]).rstrip("。！？；") not in compact_by_id[cid]:
                    trace_issues.append(f"{g['id']} 证据句不在 chunk {cid} 中")
        if g["should_abstain"] and (g["evidence"] or g["qrels"]):
            errors.append(f"{g['id']} 空白题不应有证据")
    if trace_issues:
        errors.append(f"证据可追溯性失败 {len(trace_issues)} 条，样例 {trace_issues[:3]}")

    # 空白题泄漏核查：
    #   (1) 每题必须含「语料外具体信息」标记词，确保问的是语料不会给出的细节；
    #   (2) 全语料正文不得出现这类具体信息词，否则可能真的有答案。
    # 注意：年份等词面命中不构成泄漏——出现「2025」字样不等于有 2025 年统计年报数据。
    markers = [
        "2025 年", "2024 年", "ISBN", "样本量", "回收率", "显著性",
        "页码范围", "生效日期", "条文编号", "实验组", "对照组", "统计年报",
    ]
    corpus_compact = " ".join(compact_by_id.values())
    risky_terms = [
        t for t in ["样本量", "回收率", "ISBN", "显著性水平", "生效日期", "法律条文编号", "实验组", "对照组", "全国统计年报"]
        if t in corpus_compact
    ]
    blank_leak = []
    for g in final:
        if not g["should_abstain"]:
            continue
        if not any(m in g["question"] for m in markers):
            blank_leak.append(f"{g['id']} 无具体缺失信息标记")
    if risky_terms:
        blank_leak.append(f"语料中出现可回答线索词：{risky_terms}")
    blank_audit = {
        "method": "每题必须含语料外具体信息标记；全语料正文不得出现可回答线索词",
        "marker_count": len(markers),
        "risky_terms_in_corpus": risky_terms,
        "blank_questions": sum(1 for g in final if g["should_abstain"]),
        "issues": blank_leak,
        "pass": not blank_leak,
    }
    write_json(DATASET_DIR / "gold_v2_blank_verification.json", blank_audit)
    if blank_leak:
        errors.append(f"空白题泄漏风险 {len(blank_leak)} 条，样例 {blank_leak[:3]}")

    print("--- 校验 ---")
    print("counts", dict(counts), "splits", dict(splits))
    print("subtypes", dict(Counter(g["subtype"] for g in final)))
    print("cross-doc evidence pairs", sum(1 for g in final if len({e['document_id'] for e in g['evidence']}) > 1))
    print("errors", errors[:5])
    if errors:
        write_json(DATASET_DIR / "gold_v2_generation_errors.json", {"errors": errors, "blank_leak": blank_leak})
        return 1

    write_jsonl(DATASET_DIR / "gold_v2_candidate.jsonl", final)

    # ---- 阶段 3：10 个种子问答 ----
    seeds = []
    for i, g in enumerate([x for x in final if x["task_type"] == "single_doc_fact"][:10], start=1):
        seeds.append(
            {
                "id": f"seed2-{i:02d}",
                "question": g["question"],
                "gold_answer": g["gold_answer"],
                "document_id": g["evidence"][0]["document_id"],
                "chunk_id": g["evidence"][0]["chunk_ids_by_index"][INDEX_VERSION][0],
                "review_status": "approved",
            }
        )
    write_jsonl(DATASET_DIR / "seed_10.jsonl", seeds)

    # ---- 阶段 4：50 题试点 ----
    pilot = [x for x in final if not x["should_abstain"]][:50]
    write_jsonl(DATASET_DIR / "pilot_50_candidate.jsonl", pilot)
    write_json(
        DATASET_DIR / "pilot_50_audit.json",
        {
            "count": len(pilot),
            "method": "A（会话内智能体）确定性构造，零 API；未启用 generate_pilot_50.py",
            "rubric_calibration": "acceptable_answers 允许等价表述；rubric 沿用 scoring_rubric_v1.md",
            "review_status": "auto_validated_pending_human_review",
            "task_types": dict(Counter(g["task_type"] for g in pilot)),
        },
    )

    # ---- 生成追踪 ----
    write_json(
        DATASET_DIR / "gold_v2_generation_trace.json",
        {
            "created_at": datetime.now(timezone.utc).isoformat(),
            "generator": "in-session-evaluator (deterministic rules, zero API)",
            "seed": SEED,
            "chunk_count": len(chunks),
            "evidence_sentence_pool": len(pool),
            "index_version": INDEX_VERSION,
            "allowed_document_ids": ALL_DOCS,
            "design_notes": [
                "evidence_text 取真实 chunk 中的完整句（去除 PDF 字间排版空格后仍与 chunk 原文一致）",
                "跨文档多跳/消歧题两条证据强制来自不同 document_id",
                "空白题为近邻概念难空白题，已做词面泄漏核查",
                "所有题 allowed_document_ids 均为全部 10 篇，最大化近邻干扰",
            ],
        },
    )
    print("wrote gold_v2_candidate.jsonl / seed_10 / pilot_50 / trace")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
