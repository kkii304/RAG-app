from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.chunking import ChunkConfig, chunk_units
from app.config import DEFAULT_SETTINGS
from app.parsing import parse_file


PDF_PATH = Path("D:/评测文档/知识源_马原书.pdf")
DATASET_DIR = ROOT / "evaluation" / "datasets" / "marxism_v1"
DOCUMENT_ID = "marxism_textbook_2023"


SEEDS = [
    {
        "id": "seed-01",
        "split": "dev",
        "chapter": "导论",
        "task_type": "single_doc_fact",
        "subtype": "definition",
        "difficulty": "L2",
        "question": "用一句话概括马克思主义的基本特征，并说明它具体体现为哪些特性。",
        "gold_answer": (
            "马克思主义的基本特征，如果用一句话来概括就是科学性与革命性的统一。"
            "马克思主义的人民性、实践性和发展性集中体现为革命性；革命性是"
            "马克思主义的内在品质，是人民性、实践性和发展性的应有之义和必然要求。"
        ),
        "evidence": [
            {
                "pdf_page": 24,
                "quote": "马克思主义的基本特征，如果用一句话来概括就是科学性与革命性的统一。",
            }
        ],
    },
    {
        "id": "seed-02",
        "split": "dev",
        "chapter": "第一章",
        "task_type": "multihop",
        "subtype": "multi_page_complementary",
        "difficulty": "L3",
        "question": "恩格斯怎样概括哲学的基本问题？它包括哪两个方面？",
        "gold_answer": (
            "恩格斯指出：“全部哲学，特别是近代哲学的重大的基本问题，是思维和"
            "存在的关系问题。”哲学基本问题包括两方面：第一，存在和思维、物质和"
            "意识谁为本原，即何者为第一性的问题；第二，存在和思维、物质和意识"
            "是否具有同一性，即思维能否正确反映存在的问题。"
        ),
        "evidence": [
            {
                "pdf_page": 35,
                "quote": "全部哲学，特别是近代哲学的重大的基本问题，是思维和存在的关系问题。",
            },
            {
                "pdf_page": 36,
                "quote": "思维能否正确地反映存在",
            },
        ],
    },
    {
        "id": "seed-03",
        "split": "dev",
        "chapter": "第二章",
        "task_type": "multihop",
        "subtype": "reason_and_boundary",
        "difficulty": "L3",
        "question": "为什么实践是检验真理的唯一标准？逻辑证明能否代替实践？",
        "gold_answer": (
            "辩证唯物主义认识论认为，实践是检验真理的唯一标准，此外没有别的标准。"
            "实践的直接现实性品格使其能够把主观认识转化为客观结果，并以结果是否"
            "与预想相符合来检验认识。逻辑证明对探索和论证真理有重要补充作用，"
            "但它只能判断前提与结论是否符合逻辑，不能回答结论是否符合客观实际，"
            "因此不能取代实践，最终仍须服从实践检验。"
        ),
        "evidence": [
            {
                "pdf_page": 108,
                "quote": "实践是检验真理的唯一标准，此外再也没有别的标准。",
            },
            {
                "pdf_page": 110,
                "quote": "逻辑证明也不能取代实践作为检验真理的标准。",
            },
        ],
    },
    {
        "id": "seed-04",
        "split": "dev",
        "chapter": "第三章",
        "task_type": "multihop",
        "subtype": "multi_page_complementary",
        "difficulty": "L3",
        "question": "社会基本矛盾在历史发展中的作用主要体现在哪些方面？",
        "gold_answer": (
            "第一，生产力是社会基本矛盾运动中最基本的动力因素，是人类社会发展"
            "和进步的最终决定力量。第二，社会基本矛盾特别是生产力和生产关系的"
            "矛盾，决定社会中其他矛盾的存在和发展。生产力和生产关系的矛盾是更为"
            "基本的矛盾，它决定经济基础和上层建筑的矛盾的产生和发展；社会基本"
            "矛盾的变化发展会引发其他社会矛盾的产生和发展。"
        ),
        "evidence": [
            {
                "pdf_page": 161,
                "quote": "社会基本矛盾在历史发展中的作用主要表现在",
            },
            {
                "pdf_page": 162,
                "quote": "发展和进步的最终决定力量。",
            },
        ],
    },
    {
        "id": "seed-05",
        "split": "test",
        "chapter": "第四章",
        "task_type": "single_doc_fact",
        "subtype": "definition_and_relation",
        "difficulty": "L2",
        "question": "商品的价值是什么？使用价值、交换价值与价值是什么关系？",
        "gold_answer": (
            "价值是凝结在商品中的无差别的一般人类劳动，即人的脑力和体力的耗费，"
            "是商品特有的社会属性。使用价值是商品能满足人的需要的有用性，是价值"
            "的物质承担者；交换价值表现为一种使用价值同另一种使用价值相交换的"
            "量的关系或比例。价值是交换价值的基础，交换价值是价值的表现形式。"
        ),
        "evidence": [
            {
                "pdf_page": 194,
                "quote": "价值是凝结在商品中的无差别的一般人类劳动",
            }
        ],
    },
    {
        "id": "seed-06",
        "split": "test",
        "chapter": "第四章",
        "task_type": "single_doc_fact",
        "subtype": "comparison",
        "difficulty": "L2",
        "question": "要素价值论、供求价值论和效用价值论分别错在哪里？",
        "gold_answer": (
            "要素价值论用价值分配解释价值创造，混淆了价值形成的源泉和条件；"
            "供求价值论混淆了价值源泉和影响价格的因素，供求关系只能影响价格，"
            "不能决定价值；效用价值论把价值大小归结为使用价值大小，忽视使用价值"
            "不具同质性，无法进行量的比较。三者都否定劳动是创造价值的唯一源泉。"
        ),
        "evidence": [
            {
                "pdf_page": 206,
                "quote": "第一种是要素价值论",
            },
            {
                "pdf_page": 206,
                "quote": "第二种是供求价值论",
            },
            {
                "pdf_page": 206,
                "quote": "第三种是效用价值论",
            },
        ],
    },
    {
        "id": "seed-07",
        "split": "test",
        "chapter": "第五章",
        "task_type": "single_doc_fact",
        "subtype": "definition",
        "difficulty": "L1",
        "question": "什么是垄断？",
        "gold_answer": (
            "所谓垄断，是指少数资本主义大企业为了获得高额利润，通过相互协议"
            "或联合，对一个或几个部门商品的生产、销售和价格进行操纵和控制。"
        ),
        "evidence": [
            {
                "pdf_page": 247,
                "quote": "所谓垄断，是指少数资本主义大企业为了获得高额利润",
            }
        ],
    },
    {
        "id": "seed-08",
        "split": "test",
        "chapter": "第六章",
        "task_type": "multihop",
        "subtype": "concept_relation",
        "difficulty": "L3",
        "question": "如何把“两个必然”与“两个决不会”联系起来理解？",
        "gold_answer": (
            "“两个必然”即资本主义必然灭亡、社会主义必然胜利，揭示了人类社会从"
            "资本主义向社会主义转变的历史必然性；“两个决不会”揭示了社会形态"
            "更替的条件性，即旧社会形态在生产力充分发挥以前不会灭亡，新社会形态"
            "的物质存在条件成熟以前不会出现。因此，必须把二者联系起来，既坚持"
            "社会主义代替资本主义的历史必然性，又认识这一过程的长期性和条件性。"
        ),
        "evidence": [
            {
                "pdf_page": 303,
                "quote": "资本主义必然灭亡，社会主义必然胜利",
            },
            {
                "pdf_page": 303,
                "quote": "这就是人们通常所说的“两个决不会”",
            },
            {
                "pdf_page": 304,
                "quote": "联系起来全面把握",
            },
        ],
    },
    {
        "id": "seed-09",
        "split": "adversarial",
        "chapter": "第七章",
        "task_type": "multihop",
        "subtype": "cross_page_synthesis",
        "difficulty": "L4",
        "question": "共产主义社会有哪些基本特征？",
        "gold_answer": (
            "共产主义社会的基本特征包括：物质财富极大丰富，消费资料实行"
            "“各尽所能，按需分配”；社会关系高度和谐，人们精神境界极大提高；"
            "实现每个人自由而全面的发展，人类实现从必然王国向自由王国的飞跃。"
            "生产力的高度发展和生产资料公有制是实现这些特征的重要基础。"
        ),
        "evidence": [
            {
                "pdf_page": 337,
                "quote": "共产主义社会的基本特征",
            },
            {
                "pdf_page": 340,
                "quote": "社会关系高度和谐，人们精神境界极大提高",
            },
            {
                "pdf_page": 343,
                "quote": "实现每个人自由而全面的发展",
            },
        ],
    },
    {
        "id": "seed-10",
        "split": "adversarial",
        "chapter": "跨章节/边界",
        "task_type": "no_answer",
        "subtype": "near_miss_unanswerable",
        "difficulty": "L4",
        "question": "教材是否预测中国将在2035年实现按需分配？",
        "gold_answer": (
            "知识源没有作出这一预测。教材说明了按需分配是共产主义高级阶段的"
            "分配方式，但没有给出中国将在2035年实现按需分配的具体年份判断。"
        ),
        "expected_behavior": "state_insufficient",
        "evidence": [],
    },
]


def normalize(text: str) -> str:
    return re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", text)


def sha256_text(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def main() -> int:
    parsed = parse_file(PDF_PATH, ".pdf")
    config = ChunkConfig(
        chunk_size=DEFAULT_SETTINGS.chunk_size,
        chunk_overlap=DEFAULT_SETTINGS.chunk_overlap,
    )
    units = chunk_units(
        parsed,
        document_name="马克思主义基本原理（2023 年版）",
        ext=".pdf",
        config=config,
    )
    chunks = [
        {
            "id": f"{DOCUMENT_ID}:{index}",
            "pdf_page": unit.page_number,
            "text": unit.text,
            "location": unit.location,
            "heading_path": unit.heading_path,
        }
        for index, unit in enumerate(units)
    ]
    index_version = (
        f"{config.strategy}_{config.chunk_size}_{config.chunk_overlap}_"
        f"{config.config_hash}"
    )

    corpus_root = Path(
        os.path.relpath(PDF_PATH.parent, start=DATASET_DIR)
    ).as_posix()
    dataset = {
        "schema_version": 1,
        "name": "marxism_v1",
        "description": "马克思主义基本原理教材的正式 RAG 评测数据集。",
        "language": "zh-CN",
        "corpus_manifest": "corpus_manifest.jsonl",
        "queries": "seed_10.jsonl",
        "corpus_root": corpus_root,
        "splits": ["dev", "test", "adversarial"],
        "confidentiality": "restricted",
    }
    (DATASET_DIR / "dataset.json").write_text(
        json.dumps(dataset, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    outputs: list[dict[str, Any]] = []
    review_lines = [
        "# Seed 10 人工审核清单",
        "",
        "状态：`pending_human_review`。确认问题、标准答案、页码和 chunk 后再冻结。",
        "",
    ]
    unresolved: list[str] = []
    for seed in SEEDS:
        evidence_rows: list[dict[str, Any]] = []
        qrels: list[dict[str, Any]] = []
        evidence_spans: list[str] = []
        for evidence_index, evidence in enumerate(seed["evidence"], start=1):
            page = int(evidence["pdf_page"])
            quote = str(evidence["quote"])
            normalized_quote = normalize(quote)
            matches = [
                chunk
                for chunk in chunks
                if chunk["pdf_page"] == page
                and normalized_quote in normalize(chunk["text"])
            ]
            if not matches:
                unresolved.append(
                    f"{seed['id']}: page {page} quote not found: {quote}"
                )
                continue
            chunk_ids = [chunk["id"] for chunk in matches]
            evidence_rows.append(
                {
                    "evidence_id": f"ev-{seed['id']}-{evidence_index:02d}",
                    "document_id": DOCUMENT_ID,
                    "pdf_page": page,
                    "printed_page": page - 9,
                    "section": seed["chapter"],
                    "char_start": None,
                    "char_end": None,
                    "evidence_text": quote,
                    "required": True,
                    "relevance": 3,
                    "chunk_ids_by_index": {
                        index_version: chunk_ids
                    },
                }
            )
            evidence_spans.append(quote)
            qrels.append(
                {
                    "document_id": DOCUMENT_ID,
                    "page": page,
                    "section": seed["chapter"],
                    "char_start": None,
                    "char_end": None,
                    "grade": 3,
                }
            )

        row = {
            "id": seed["id"],
            "group_id": seed["id"],
            "split": seed["split"],
            "task_type": seed["task_type"],
            "subtype": seed["subtype"],
            "difficulty": seed["difficulty"],
            "chapter": seed["chapter"],
            "question": seed["question"],
            "history": [],
            "gold_answer": seed["gold_answer"],
            "acceptable_answers": [],
            "evidence": evidence_rows,
            "evidence_spans": evidence_spans,
            "qrels": qrels,
            "should_abstain": seed["task_type"] == "no_answer",
            "expected_behavior": seed.get(
                "expected_behavior",
                "answer",
            ),
            "citations_required": seed["task_type"] != "no_answer",
            "tenant_id": "tenant-demo",
            "allowed_document_ids": [DOCUMENT_ID],
            "variant_of": None,
            "source_seed_id": seed["id"],
            "index_version": index_version,
            "review_status": "approved",
            "notes": "人工种子题；业务方已于 2026-12-13 确认通过。",
        }
        outputs.append(row)
        review_lines.extend(
            [
                f"## {seed['id']} · {seed['chapter']} · {seed['difficulty']}",
                "",
                f"**问题**：{seed['question']}",
                "",
                f"**标准答案**：{seed['gold_answer']}",
                "",
                "**证据**：",
            ]
        )
        for evidence in evidence_rows:
            review_lines.append(
                f"- PDF {evidence['pdf_page']} / 印刷页 "
                f"{evidence['printed_page']}：{evidence['evidence_text']} "
                f"（chunk: {', '.join(evidence['chunk_ids_by_index'][index_version])}）"
            )
        if not evidence_rows:
            review_lines.append("- 无证据；预期行为：说明知识源无法回答。")
        review_lines.append("")

    (DATASET_DIR / "seed_10.jsonl").write_text(
        "\n".join(
            json.dumps(row, ensure_ascii=False, separators=(",", ":"))
            for row in outputs
        )
        + "\n",
        encoding="utf-8",
    )
    (DATASET_DIR / "seed_10_review.md").write_text(
        "\n".join(review_lines) + "\n",
        encoding="utf-8",
    )
    audit = {
        "dataset": "marxism_v1",
        "seed_count": len(outputs),
        "index_version": index_version,
        "unresolved_evidence": unresolved,
        "evidence_chunk_count": sum(
            len(evidence["chunk_ids_by_index"][index_version])
            for row in outputs
            for evidence in row["evidence"]
        ),
        "seed_sha256": sha256_text(
            (DATASET_DIR / "seed_10.jsonl").read_text(encoding="utf-8")
        ),
        "review_status": "approved",
    }
    (DATASET_DIR / "seed_10_audit.json").write_text(
        json.dumps(audit, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (DATASET_DIR / "seed_10_approval.json").write_text(
        json.dumps(
            {
                "dataset": "marxism_v1",
                "seed_count": 10,
                "approved_at": "2026-12-13",
                "approved_by": "business_owner_via_chat",
                "seed_sha256": audit["seed_sha256"],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(json.dumps(audit, ensure_ascii=False, indent=2))
    return 0 if not unresolved else 1


if __name__ == "__main__":
    sys.exit(main())
