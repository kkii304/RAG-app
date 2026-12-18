from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import platform
import re
import sys
import tempfile
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
from pypdf import PdfReader


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.chunking import ChunkConfig, chunk_units
from app.config import DEFAULT_SETTINGS
from app.ocr import OcrUnavailable, ocr_image
from app.parsing import normalize_text, parse_file


PRINTED_PAGE_PATTERN = re.compile(
    r"^\s*(\d{1,3})\s+"
    r"(导论|绪论|结束语|后记|参考文献|第[一二三四五六七八九十百]+章)"
)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def align_text(text: str) -> str:
    return re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", text)


def levenshtein_distance(left: str, right: str) -> int:
    if len(left) < len(right):
        left, right = right, left
    previous = list(range(len(right) + 1))
    for left_index, left_char in enumerate(left, start=1):
        current = [left_index]
        for right_index, right_char in enumerate(right, start=1):
            insertion = current[right_index - 1] + 1
            deletion = previous[right_index] + 1
            substitution = previous[right_index - 1] + (
                0 if left_char == right_char else 1
            )
            current.append(min(insertion, deletion, substitution))
        previous = current
    return previous[-1]


def infer_printed_page(text: str) -> int | None:
    for line in text.splitlines()[:12]:
        match = PRINTED_PAGE_PATTERN.match(line)
        if match:
            return int(match.group(1))
    for line in text.splitlines()[:6]:
        stripped = line.strip()
        if re.fullmatch(r"\d{1,3}", stripped):
            return int(stripped)
    return None


def sample_pages(page_count: int, priority_pages: list[int]) -> list[int]:
    sampled = {
        1,
        max(1, page_count // 4),
        max(1, page_count // 2),
        max(1, 3 * page_count // 4),
        page_count,
    }
    sampled.update(
        page for page in priority_pages if 1 <= page <= page_count
    )
    target = 20
    if len(sampled) < target:
        stride = max(1, page_count // (target * 2))
        for page in range(1, page_count + 1, stride):
            sampled.add(page)
            if len(sampled) >= target:
                break
    return sorted(sampled)[:target]


def write_jsonl(path: Path, values: list[dict[str, Any]]) -> None:
    path.write_text(
        "\n".join(
            json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            for value in values
        )
        + "\n",
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="审计语料、OCR 和 chunk")
    parser.add_argument("--pdf", type=Path, required=True)
    parser.add_argument("--dataset-dir", type=Path, required=True)
    parser.add_argument("--document-id", default="marxism_textbook_2023")
    parser.add_argument(
        "--priority-pages",
        default="35,36,39,40,41,161,162,247,248,255,335,336",
    )
    parser.add_argument("--ocr-sample-size", type=int, default=20)
    parser.add_argument(
        "--verified-blank-pages",
        default="",
        help="已经通过渲染人工确认的空白 PDF 页码，逗号分隔。",
    )
    parser.add_argument("--body-page-start", type=int, default=10)
    parser.add_argument("--body-page-end", type=int, default=362)
    parser.add_argument("--printed-page-offset", type=int, default=9)
    parser.add_argument("--skip-ocr", action="store_true")
    args = parser.parse_args()

    pdf_path = args.pdf.resolve()
    dataset_dir = args.dataset_dir.resolve()
    dataset_dir.mkdir(parents=True, exist_ok=True)
    reader = PdfReader(str(pdf_path))
    page_texts: dict[int, str] = {}
    page_rows: list[dict[str, Any]] = []
    duplicate_groups: dict[str, list[int]] = {}
    status_counts: Counter[str] = Counter()

    for page_number, page in enumerate(reader.pages, start=1):
        text = normalize_text(page.extract_text() or "")
        page_texts[page_number] = text
        digest = sha256_text(text)
        if text:
            duplicate_groups.setdefault(digest, []).append(page_number)
        printed_page = infer_printed_page(text)
        char_count = len(text)
        if not text:
            status = "empty"
        elif char_count < 100:
            status = "short"
        else:
            status = "ok"
        status_counts[status] += 1
        page_rows.append(
            {
                "pdf_page": page_number,
                "printed_page": printed_page,
                "status": status,
                "char_count": char_count,
                "line_count": len(text.splitlines()),
                "text_sha256": digest,
                "first_line": text.splitlines()[0] if text else "",
                "last_line": text.splitlines()[-1] if text else "",
            }
        )
    for row in page_rows:
        pdf_page = row["pdf_page"]
        if (
            row["printed_page"] is None
            and args.body_page_start <= pdf_page <= args.body_page_end
        ):
            row["printed_page"] = pdf_page - args.printed_page_offset
        if pdf_page < args.body_page_start:
            row["page_region"] = "front_matter"
        elif pdf_page <= args.body_page_end:
            row["page_region"] = "body"
        else:
            row["page_region"] = "back_matter"

    priority_pages = [
        int(value.strip())
        for value in args.priority_pages.split(",")
        if value.strip()
    ]
    empty_pages = [
        row["pdf_page"] for row in page_rows if row["status"] == "empty"
    ]
    priority_pages.extend(empty_pages)
    sampled_pages = sample_pages(len(reader.pages), priority_pages)
    if args.ocr_sample_size > 0:
        sampled_pages = sampled_pages[: args.ocr_sample_size]

    ocr_rows: list[dict[str, Any]] = []
    ocr_errors: list[str] = []
    if not args.skip_ocr:
        document = pdfium.PdfDocument(str(pdf_path))
        try:
            with tempfile.TemporaryDirectory(prefix="zhihui-ocr-audit-") as temp:
                temp_dir = Path(temp)
                for page_number in sampled_pages:
                    page_text = align_text(page_texts[page_number])
                    try:
                        image = document[page_number - 1].render(scale=2).to_pil()
                        image_path = temp_dir / f"page-{page_number}.png"
                        image.save(image_path, format="PNG")
                        ocr_text = align_text(
                            ocr_image(image_path, DEFAULT_SETTINGS)
                        )
                        distance = levenshtein_distance(page_text, ocr_text)
                        denominator = max(len(page_text), len(ocr_text), 1)
                        cer = distance / denominator
                        sequence_ratio = difflib.SequenceMatcher(
                            None,
                            page_text[:5000],
                            ocr_text[:5000],
                            autojunk=False,
                        ).ratio()
                        ocr_rows.append(
                            {
                                "pdf_page": page_number,
                                "pdf_chars_aligned": len(page_text),
                                "ocr_chars_aligned": len(ocr_text),
                                "cer": round(cer, 4),
                                "sequence_similarity": round(sequence_ratio, 4),
                                "pdf_excerpt": page_text[:300],
                                "ocr_excerpt": ocr_text[:300],
                            }
                        )
                    except (OcrUnavailable, OSError, RuntimeError) as exc:
                        if not page_text and "没有识别出文字" in str(exc):
                            ocr_rows.append(
                                {
                                    "pdf_page": page_number,
                                    "pdf_chars_aligned": 0,
                                    "ocr_chars_aligned": 0,
                                    "cer": 0.0,
                                    "sequence_similarity": 1.0,
                                    "blank_page": True,
                                    "pdf_excerpt": "",
                                    "ocr_excerpt": "",
                                }
                            )
                        else:
                            ocr_errors.append(f"page {page_number}: {exc}")
        finally:
            document.close()

    duplicate_pages = {
        digest: pages
        for digest, pages in duplicate_groups.items()
        if len(pages) > 1 and pages[0] > 0
    }
    cer_values = [row["cer"] for row in ocr_rows]
    body_rows = [
        row
        for row in ocr_rows
        if row.get("pdf_chars_aligned", 0) >= 100
    ]
    body_cer_values = [row["cer"] for row in body_rows]
    similarity_values = [
        row["sequence_similarity"] for row in ocr_rows
    ]
    ocr_summary = {
        "sample_count": len(ocr_rows),
        "error_count": len(ocr_errors),
        "errors": ocr_errors,
        "cer_avg": round(sum(cer_values) / len(cer_values), 4)
        if cer_values
        else None,
        "cer_max": round(max(cer_values), 4) if cer_values else None,
        "body_sample_count": len(body_rows),
        "body_cer_avg": round(
            sum(body_cer_values) / len(body_cer_values),
            4,
        )
        if body_cer_values
        else None,
        "body_cer_max": round(max(body_cer_values), 4)
        if body_cer_values
        else None,
        "sequence_similarity_avg": round(
            sum(similarity_values) / len(similarity_values),
            4,
        )
        if similarity_values
        else None,
        "sequence_similarity_min": round(min(similarity_values), 4)
        if similarity_values
        else None,
        "ocr_backend": DEFAULT_SETTINGS.ocr_backend,
        "ocr_language": DEFAULT_SETTINGS.ocr_language or "user_profile",
    }
    verified_blank_pages = {
        int(value.strip())
        for value in args.verified_blank_pages.split(",")
        if value.strip()
    }

    parse_result = parse_file(pdf_path, ".pdf")
    chunk_config = ChunkConfig(
        chunk_size=DEFAULT_SETTINGS.chunk_size,
        chunk_overlap=DEFAULT_SETTINGS.chunk_overlap,
    )
    units = chunk_units(
        parse_result,
        document_name="马克思主义基本原理（2023 年版）",
        ext=".pdf",
        config=chunk_config,
    )
    index_version = (
        f"{chunk_config.strategy}_{chunk_config.chunk_size}_"
        f"{chunk_config.chunk_overlap}_{chunk_config.config_hash}"
    )
    chunk_rows: list[dict[str, Any]] = []
    for index, unit in enumerate(units):
        chunk_rows.append(
            {
                "chunk_id": f"{args.document_id}:{index}",
                "document_id": args.document_id,
                "index_version": index_version,
                "pdf_page": unit.page_number,
                "location": unit.location,
                "heading_path": list(unit.heading_path),
                "unit_type": unit.unit_type,
                "char_count": len(unit.text),
                "text_sha256": sha256_text(unit.text),
                "parent_char_count": len(unit.parent_text or ""),
                "parent_sha256": sha256_text(unit.parent_text or ""),
            }
        )
    pages_with_chunks = {
        int(row["pdf_page"])
        for row in chunk_rows
        if row.get("pdf_page") is not None
    }
    unverified_empty_pages = sorted(
        set(empty_pages) - verified_blank_pages
    )
    pages_without_chunks = sorted(
        set(range(1, len(reader.pages) + 1))
        - pages_with_chunks
        - verified_blank_pages
    )
    gates = {
        "all_empty_pages_verified": not unverified_empty_pages,
        "all_content_pages_have_chunks": not pages_without_chunks,
        "body_ocr_average_cer_at_most_0_03": (
            ocr_summary["body_cer_avg"] is not None
            and ocr_summary["body_cer_avg"] <= 0.03
        ),
        "body_ocr_max_cer_at_most_0_08": (
            ocr_summary["body_cer_max"] is not None
            and ocr_summary["body_cer_max"] <= 0.08
        ),
        "no_exact_duplicate_pages": not duplicate_pages,
        "body_printed_page_mapping_complete": all(
            row["printed_page"] is not None
            for row in page_rows
            if row["page_region"] == "body"
        ),
    }

    corpus_manifest = [
        {
            "id": args.document_id,
            "path": pdf_path.name,
            "format": "pdf",
            "title": "马克思主义基本原理（2023 年版）",
            "version": "2023",
            "sha256": sha256_file(pdf_path),
            "page_count": len(reader.pages),
            "ocr_engine": reader.metadata.get("/Producer", ""),
            "ocr_created_at": reader.metadata.get("/CreationDate", ""),
            "tenant_ids": ["tenant-demo"],
            "classification": "restricted",
            "notes": "PDF 保存在外部受控目录；仓库只保存审计和清单。",
        }
    ]
    write_jsonl(dataset_dir / "corpus_manifest.jsonl", corpus_manifest)
    write_jsonl(dataset_dir / "page_map.jsonl", page_rows)
    write_jsonl(dataset_dir / "chunk_manifest.jsonl", chunk_rows)
    (dataset_dir / "ocr_sample.jsonl").write_text(
        "\n".join(
            json.dumps(row, ensure_ascii=False, separators=(",", ":"))
            for row in ocr_rows
        )
        + "\n",
        encoding="utf-8",
    )
    (dataset_dir / "ocr_audit.json").write_text(
        json.dumps(
            {
                "summary": ocr_summary,
                "sampled_pages": sampled_pages,
                "pages": ocr_rows,
                "thresholds": {
                    "body_cer_avg_max": 0.03,
                    "body_cer_max_max": 0.08,
                },
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    audit = {
        "pdf": str(pdf_path),
        "pdf_sha256": corpus_manifest[0]["sha256"],
        "page_count": len(reader.pages),
        "metadata": dict(reader.metadata or {}),
        "page_status_counts": dict(sorted(status_counts.items())),
        "empty_pages": empty_pages,
        "verified_blank_pages": sorted(verified_blank_pages),
        "unverified_empty_pages": unverified_empty_pages,
        "short_pages": [
            row["pdf_page"] for row in page_rows if row["status"] == "short"
        ],
        "pages_with_printed_number": sum(
            1 for row in page_rows if row["printed_page"] is not None
        ),
        "printed_page_mapping": {
            "body_start_pdf_page": args.body_page_start,
            "body_end_pdf_page": args.body_page_end,
            "printed_page_offset": args.printed_page_offset,
            "body_pages_mapped": sum(
                1
                for row in page_rows
                if row["page_region"] == "body"
                and row["printed_page"] is not None
            ),
        },
        "duplicate_text_groups": list(duplicate_pages.values()),
        "sampled_pages": sampled_pages,
        "ocr": ocr_summary,
        "chunking": {
            "strategy": chunk_config.strategy,
            "chunk_size": chunk_config.chunk_size,
            "chunk_overlap": chunk_config.chunk_overlap,
            "config_hash": chunk_config.config_hash,
            "index_version": index_version,
            "parse_unit_count": len(parse_result.units),
            "chunk_count": len(chunk_rows),
            "pages_with_chunks": len(pages_with_chunks),
            "pages_without_chunks": pages_without_chunks,
            "parse_warnings": parse_result.warnings,
        },
        "gates": gates,
        "gate_passed": all(gates.values()),
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
        },
    }
    (dataset_dir / "corpus_audit.json").write_text(
        json.dumps(audit, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(audit, ensure_ascii=False, indent=2))
    return 0 if not ocr_errors and all(gates.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
