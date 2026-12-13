from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from pypdf import PdfReader


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def normalize_for_match(text: str) -> str:
    return re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", text)


def clean_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def merged_range_for(worksheet: Any, row: int, column: int) -> Any | None:
    for merged in worksheet.merged_cells.ranges:
        if merged.min_row <= row <= merged.max_row and merged.min_col <= column <= merged.max_col:
            return merged
    return None


def extract_qa_pairs(workbook_path: Path) -> list[dict[str, Any]]:
    workbook = load_workbook(workbook_path, read_only=False, data_only=True)
    worksheet = workbook["Sheet1"]
    pairs: list[dict[str, Any]] = []
    row = 2
    while row <= worksheet.max_row:
        question = worksheet.cell(row=row, column=2).value
        if question is None or not str(question).strip():
            row += 1
            continue

        question_range = merged_range_for(worksheet, row, 2)
        end_row = question_range.max_row if question_range else row
        answers: list[str] = []
        answer_rows: list[int] = []
        for answer_row in range(row, end_row + 1):
            answer = worksheet.cell(row=answer_row, column=3).value
            if answer is not None and str(answer).strip():
                answers.append(clean_text(str(answer)))
                answer_rows.append(answer_row)

        pairs.append(
            {
                "source_row": row,
                "answer_rows": answer_rows,
                "question": clean_text(str(question)),
                "answer": "\n".join(answers).strip(),
            }
        )
        row = end_row + 1
    return pairs


def find_evidence_page(answer: str, page_texts: dict[int, str]) -> int | None:
    pages = find_evidence_pages(answer, page_texts)
    return pages[0] if pages else None


def find_evidence_pages(answer: str, page_texts: dict[int, str]) -> list[int]:
    normalized_answer = normalize_for_match(answer)
    if not normalized_answer:
        return []
    window_size = 48
    step = 24
    windows = {
        normalized_answer[offset : offset + window_size]
        for offset in range(
            0,
            max(1, len(normalized_answer) - window_size + 1),
            step,
        )
        if len(normalized_answer[offset : offset + window_size]) >= 24
    }
    if not windows:
        windows = {normalized_answer}
    pages = sorted(
        page_number
        for page_number, page_text in page_texts.items()
        if any(window in page_text for window in windows)
    )
    if pages:
        return pages

    for length in (48, 36, 28, 20):
        candidate = normalized_answer[:length]
        if len(candidate) < 20:
            continue
        found = [
            page_number
            for page_number, page_text in page_texts.items()
            if candidate in page_text
        ]
        if found:
            return sorted(found)
    return []


def split_for_index(index: int, total: int) -> str:
    if index == total - 1:
        return "test"
    dev_count = max(1, min(total - 1, round(total * 0.6)))
    return "dev" if index < dev_count else "test"


def write_json(path: Path, value: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def write_jsonl(path: Path, values: list[dict[str, Any]]) -> None:
    path.write_text(
        "\n".join(
            json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            for value in values
        )
        + "\n",
        encoding="utf-8",
    )


def import_dataset(
    *,
    workbook_path: Path,
    pdf_path: Path,
    output_dir: Path,
    dataset_name: str,
    tenant_id: str,
) -> dict[str, Any]:
    if output_dir.exists() and any(output_dir.iterdir()):
        raise FileExistsError(
            f"目标目录非空，拒绝覆盖：{output_dir}。请使用新的 --name。"
        )

    pairs = extract_qa_pairs(workbook_path)
    if not pairs:
        raise ValueError("Excel 中没有找到问答数据")
    empty_answers = [
        pair["source_row"] for pair in pairs if not pair["answer"]
    ]
    if empty_answers:
        raise ValueError(f"以下问题的答案为空：Excel 行 {empty_answers}")

    reader = PdfReader(str(pdf_path))
    page_texts = {
        page_number: normalize_for_match(page.extract_text() or "")
        for page_number, page in enumerate(reader.pages, start=1)
    }

    document_id = "marxism_textbook_2023"
    output_dir.mkdir(parents=True)
    corpus_root = Path(
        os.path.relpath(pdf_path.parent, start=output_dir)
    ).as_posix()

    manifest_document = {
        "id": document_id,
        "path": pdf_path.name,
        "format": "pdf",
        "title": "马克思主义基本原理（2023 年版）",
        "version": "2023",
        "effective_date": None,
        "tenant_ids": [tenant_id],
        "classification": "restricted",
        "sha256": sha256_file(pdf_path),
        "notes": "教材 PDF；评测问答对来自同一目录的 Excel。",
    }

    queries: list[dict[str, Any]] = []
    page_matches: list[dict[str, Any]] = []
    for index, pair in enumerate(pairs):
        evidence_pages = find_evidence_pages(pair["answer"], page_texts)
        query_id = f"marx-q{index + 1:03d}"
        queries.append(
            {
                "id": query_id,
                "split": split_for_index(index, len(pairs)),
                "task_type": "single_doc_fact",
                "question": pair["question"],
                "history": [],
                "tenant_id": tenant_id,
                "allowed_document_ids": [document_id],
                "qrels": [
                    {
                        "document_id": document_id,
                        "page": page,
                        "section": None,
                        "char_start": None,
                        "char_end": None,
                        "grade": 3,
                    }
                    for page in evidence_pages
                ],
                "evidence_spans": [pair["answer"]],
                "gold_answer": pair["answer"],
                "acceptable_answers": [],
                "should_abstain": False,
                "citations_required": True,
                "notes": (
                    f"由评测集.xlsx 第 {pair['source_row']} 行导入；"
                    f"答案合并自行 {pair['answer_rows']}；"
                    f"自动定位页码 {evidence_pages}。"
                ),
            }
        )
        page_matches.append(
            {
                "query_id": query_id,
                "question": pair["question"],
                "pages": evidence_pages,
                "source_row": pair["source_row"],
                "answer_rows": pair["answer_rows"],
            }
        )

    dataset = {
        "schema_version": 1,
        "name": dataset_name,
        "description": "马克思主义基本原理教材的首轮问答评测集。",
        "language": "zh-CN",
        "corpus_manifest": "corpus_manifest.jsonl",
        "queries": "queries.jsonl",
        "corpus_root": corpus_root,
        "splits": ["dev", "test"],
        "confidentiality": "restricted",
    }
    write_json(output_dir / "dataset.json", dataset)
    write_jsonl(output_dir / "corpus_manifest.jsonl", [manifest_document])
    write_jsonl(output_dir / "queries.jsonl", queries)
    write_json(
        output_dir / "import_report.json",
        {
            "dataset": dataset_name,
            "workbook": str(workbook_path.resolve()),
            "pdf": str(pdf_path.resolve()),
            "pdf_pages": len(reader.pages),
            "query_count": len(queries),
            "page_matches": page_matches,
        },
    )
    return {
        "output_dir": str(output_dir),
        "dataset": dataset_name,
        "query_count": len(queries),
        "pdf_pages": len(reader.pages),
        "matched_pages": sum(1 for item in page_matches if item["pages"]),
        "page_matches": page_matches,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="导入 Excel 问答对并关联 PDF 页码")
    parser.add_argument("--workbook", type=Path, required=True)
    parser.add_argument("--pdf", type=Path, required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "evaluation" / "datasets",
    )
    parser.add_argument("--tenant-id", default="tenant-demo")
    args = parser.parse_args()

    output_dir = args.output / args.name
    result = import_dataset(
        workbook_path=args.workbook,
        pdf_path=args.pdf,
        output_dir=output_dir,
        dataset_name=args.name,
        tenant_id=args.tenant_id,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["matched_pages"] != result["query_count"]:
        print(
            "WARNING: 有问题的证据页码未自动定位，需要在 queries.jsonl 中手工修订。",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
