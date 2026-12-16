"""第二轮阶段 0：冻结范围、记录语料哈希、建立 v2 数据集骨架与决议记录。

只读 D:/评测文档/ 下 10 篇中文 PDF，不修改任何第一轮冻结文件。
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pypdf import PdfReader

CORPUS_ROOT = Path("D:/评测文档")
DATASET_DIR = ROOT / "evaluation" / "datasets" / "marxism_v2"

# 第二轮纳入的 10 篇中文论文（顺序固定，决定 document_id）
INCLUDED = [
    "《德意志意识形态》中的市民社会概念(上)_韩立新.pdf",
    "从国家到市民社会_马克思思想的重要转变——以马克思《黑格尔法哲学批判》为研究中心_韩立新.pdf",
    "从国家到市民社会——《论犹太人问题》和《〈黑格尔法哲学批判〉导言》研究_韩立新.pdf",
    "再论马克思对黑格尔法哲学的批判_张双利.pdf",
    "论马克思对黑格尔市民社会辩证法的批判_黄志军.pdf",
    "青年马克思从国家批判到市民社会批判的转变研究.pdf",
    "马克思对黑格尔市民社会理论的批判与超越.pdf",
    "马克思市民社会概念的演变逻辑.pdf",
    "马克思法哲学批判的完成与“无产阶级”的出场_文兵.pdf",
    "黑格尔市民社会的结构与特征_张东辉.pdf",
]

EXCLUDED = [
    "知识源_马原书.pdf",
    "Hegel and the Failure of Civil Society.pdf",
    "alinated citizens.pdf",
]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def title_from(path: str) -> str:
    stem = Path(path).stem
    # 去掉作者后缀，保留论文主标题
    for sep in ("_", "——"):
        if sep in stem:
            head = stem.split(sep)[0]
            if len(head) >= 8:
                stem = head
                break
    return stem.strip()


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows) + "\n",
        encoding="utf-8",
    )


def main() -> int:
    DATASET_DIR.mkdir(parents=True, exist_ok=True)
    missing = [p for p in INCLUDED if not (CORPUS_ROOT / p).is_file()]
    if missing:
        print("MISSING:", missing)
        return 1

    documents = []
    for i, name in enumerate(INCLUDED, start=1):
        path = CORPUS_ROOT / name
        reader = PdfReader(str(path))
        n_pages = len(reader.pages)
        head = "".join((reader.pages[j].extract_text() or "") for j in range(min(3, n_pages)))
        cjk = sum(1 for c in head if "\u4e00" <= c <= "\u9fff")
        ascii_alpha = sum(1 for c in head if c.isascii() and c.isalpha())
        documents.append(
            {
                "id": f"paper_{i:02d}",
                "path": name,
                "format": "pdf",
                "title": title_from(name),
                "version": "v2",
                "sha256": sha256_file(path),
                "page_count": n_pages,
                "language": "zh-CN",
                "text_layer_sample_chars": len(head),
                "text_layer_cjk_chars": cjk,
                "text_layer_ascii_alpha": ascii_alpha,
                "ocr_engine": "",
                "ocr_created_at": str(reader.metadata.get("/CreationDate") or ""),
                "tenant_ids": ["tenant-demo"],
                "classification": "restricted",
                "notes": "第二轮新增知识源；PDF 保存在外部受控目录，仓库只保存清单与审计。",
            }
        )
        print(f"paper_{i:02d} pages={n_pages:3d} cjk={cjk:5d} sha={documents[-1]['sha256'][:12]}  {name[:40]}")

    write_jsonl(DATASET_DIR / "corpus_manifest.jsonl", documents)

    dataset = {
        "schema_version": 1,
        "name": "marxism_v2",
        "description": "第二轮 RAG 评测数据集：10 篇中文市民社会/黑格尔法哲学批判主题论文，重点考察跨文档多跳、同名异义消歧与近邻概念拒答。",
        "language": "zh-CN",
        "corpus_manifest": "corpus_manifest.jsonl",
        "queries": "gold_v2.jsonl",
        "corpus_root": "../../../../评测文档",
        "splits": ["dev", "test", "adversarial"],
        "confidentiality": "restricted",
    }
    (DATASET_DIR / "dataset.json").write_text(
        json.dumps(dataset, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    decisions = {
        "stage": 0,
        "status": "approved_and_started",
        "approved_by": "user",
        "baseline": "codex/rag-evaluation @ a21789f (ROUND1_SUMMARY.md)",
        "branch": "codex/rag-evaluation-v2",
        "roles": {"A": "in-session-evaluator", "B": "program + deepseek-chat", "C": "in-session-evaluator"},
        "corpus": {
            "root": str(CORPUS_ROOT),
            "included_count": len(INCLUDED),
            "included_total_pages": sum(d["page_count"] for d in documents),
            "excluded": EXCLUDED,
            "exclusion_reason": "马原书用户明确不再作为知识源；两篇英文文献用户决定本轮不纳入（跨语言实验延后至 ROUND2_PLAN.md 附录 A）",
            "text_layer": "10 篇全部有可提取中文文本层，无需全文 OCR；阶段 1 分层抽检 >=20 页确认无扫描页",
        },
        "quota": {
            "total_queries": 300,
            "variants": 22,
            "splits": {"dev": 120, "test": 120, "adversarial": 60},
            "task_types": {
                "single_doc_fact": 60,
                "multihop": 180,
                "no_answer": 60,
            },
            "multihop_subtypes": {
                "gold_cross_document": 120,
                "gold_disambiguation": 60,
            },
            "rationale": "与第一轮同枚举以便同系统对照；把跨文档多跳从 40% 提到 60%，其中 120 道为跨不同 PDF 的必经证据题、60 道为同名异义/近邻概念消歧题；空白题改为近邻概念难空白题。第一轮真正的跨章节多跳仅 40 题、@5 全证据召回 47.5%，是主要瓶颈。",
        },
        "parameters": {
            "chunk_size": 700,
            "chunk_overlap": 100,
            "embedding": "BAAI/bge-small-zh-v1.5 (local, cpu)",
            "top_k": 20,
            "reranker": "none",
            "retrieval": "lexical 1.0 / vector 1.5 / RRF k=60 / query_rewrite+PRF+coverage_fusion on",
            "rationale": "与第一轮完全一致，只换语料与题目，保证阶段 13 每次只改一个主要因素",
        },
        "scoring": {
            "rubric": "evaluation/configs/scoring_rubric_v1.md",
            "prompt": "evaluation/configs/c_judge_prompt_v1.md",
            "change": "沿用 v1（不新建 v2 prompt），但 gold 填充 acceptable_answers 以允许等价表述，避免把答得更好误判为无据补充",
        },
        "deepseek_api": {
            "configured_from": "workspace_model_configs (Fernet 加密)，非 .env",
            "workspace_id": "4d51dd35-0c0b-40b2-8d14-fcb31c67597e",
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "connectivity_probe": "1 次最小请求 (max_tokens=1) 成功，返回模型 deepseek-chat，0.27s",
            "estimated_calls_stage8": "300 题 × 2 次（query rewrite + 生成）+ 10% 重复样本 ≈ 660-690 次",
            "called_only_in_stage": 8,
        },
        "frozen": "第一轮 gold_300.jsonl / gold_variants_20_30.jsonl / gold_v1_b/rag_outputs.jsonl 及其哈希一律不动",
    }
    (DATASET_DIR / "decisions_stage0.json").write_text(
        json.dumps(decisions, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    print("---")
    print("documents", len(documents), "total_pages", sum(d["page_count"] for d in documents))
    print("wrote", DATASET_DIR)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
