from __future__ import annotations

import csv
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

import pypdfium2 as pdfium
from docx import Document as DocxDocument
from docx.oxml.ns import qn
from docx.table import Table as DocxTable
from docx.text.paragraph import Paragraph as DocxParagraph
from openpyxl import load_workbook
from PIL import Image, UnidentifiedImageError
from pypdf import PdfReader
from pptx import Presentation

from .ocr import OcrUnavailable


MAX_UNITS_PER_FILE = 20_000
MAX_IMAGE_DIMENSION = 20_000

OcrFunction = Callable[[Path], str]


@dataclass
class ParsedUnit:
    text: str
    location: str
    unit_type: str = "text"
    heading_path: tuple[str, ...] = ()
    page_number: int | None = None
    slide_number: int | None = None
    sheet_name: str | None = None
    embedding_text: str | None = None
    table_header: str | None = None
    parent_text: str | None = None


@dataclass
class ParseResult:
    units: list[ParsedUnit] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def normalize_text(text: str) -> str:
    text = text.replace("\x00", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _ensure_unit_limit(units: list[ParsedUnit]) -> None:
    if len(units) > MAX_UNITS_PER_FILE:
        raise ValueError(f"文件结构过大：解析出 {len(units)} 个单元，超过 {MAX_UNITS_PER_FILE} 上限")


def _parse_pdf(path: Path, ocr_func: OcrFunction | None, max_ocr_pages: int) -> ParseResult:
    reader = PdfReader(str(path))
    if reader.is_encrypted:
        try:
            unlocked = reader.decrypt("")
        except Exception as exc:
            raise ValueError("PDF 已加密，当前无法读取") from exc
        if not unlocked:
            raise ValueError("PDF 已加密，当前无法读取")

    result = ParseResult()
    pages_needing_ocr = []
    for page_index, page in enumerate(reader.pages, start=1):
        text = normalize_text(page.extract_text() or "")
        if text:
            result.units.append(
                ParsedUnit(
                    text=text,
                    location=f"第 {page_index} 页",
                    unit_type="page",
                    page_number=page_index,
                )
            )
        else:
            pages_needing_ocr.append(page_index)
        _ensure_unit_limit(result.units)

    if pages_needing_ocr and ocr_func:
        if len(pages_needing_ocr) > max_ocr_pages:
            raise ValueError(
                f"需要 OCR 的页面有 {len(pages_needing_ocr)} 页，超过 {max_ocr_pages} 页上限"
            )
        pdf_document = pdfium.PdfDocument(str(path))
        try:
            for page_index in pages_needing_ocr:
                render = pdf_document[page_index - 1].render(scale=2)
                image = render.to_pil()
                temporary_path = None
                try:
                    with tempfile.NamedTemporaryFile(
                        suffix=".png",
                        delete=False,
                        dir=path.parent,
                    ) as temporary:
                        temporary_path = Path(temporary.name)
                    image.save(temporary_path, format="PNG")
                    text = normalize_text(ocr_func(temporary_path))
                    if text:
                        result.units.append(
                            ParsedUnit(
                                text=text,
                                location=f"第 {page_index} 页（OCR）",
                                unit_type="page",
                                page_number=page_index,
                            )
                        )
                        result.warnings.append(f"第 {page_index} 页由 OCR 识别")
                    else:
                        result.warnings.append(f"第 {page_index} 页 OCR 未识别出文字")
                except OcrUnavailable as exc:
                    result.warnings.append(f"第 {page_index} 页 OCR 失败：{exc}")
                finally:
                    if temporary_path:
                        temporary_path.unlink(missing_ok=True)
        finally:
            pdf_document.close()
    else:
        for page_index in pages_needing_ocr:
            result.warnings.append(f"第 {page_index} 页未提取到文本，可能是扫描页")

    if not result.units:
        raise ValueError("PDF 未提取到可检索文本，且 OCR 未识别出内容")
    return result


def _docx_heading_level(style_name: str) -> int | None:
    normalized = normalize_text(style_name).lower()
    if normalized in {"title", "标题"}:
        return 1
    match = re.search(r"(?:heading|标题)\s*([1-6])", normalized)
    return int(match.group(1)) if match else None


def _parse_docx(path: Path) -> ParseResult:
    document = DocxDocument(str(path))
    result = ParseResult()
    paragraph_index = 0
    table_index = 0
    heading_stack: list[str] = []
    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            paragraph = DocxParagraph(child, document)
            paragraph_index += 1
            text = normalize_text(paragraph.text)
            if not text:
                continue
            style = paragraph.style.name if paragraph.style else ""
            heading_level = _docx_heading_level(style)
            if heading_level is not None:
                heading_stack = heading_stack[: heading_level - 1]
                while len(heading_stack) < heading_level - 1:
                    heading_stack.append("")
                heading_stack.append(text)
                heading_path = tuple(value for value in heading_stack if value)
                unit_type = "heading"
            else:
                heading_path = tuple(value for value in heading_stack if value)
                unit_type = "paragraph"
            result.units.append(
                ParsedUnit(
                    text=text,
                    location=f"段落 {paragraph_index}",
                    unit_type=unit_type,
                    heading_path=heading_path,
                )
            )
        elif child.tag == qn("w:tbl"):
            table_index += 1
            table = DocxTable(child, document)
            rows: list[str] = []
            for row in table.rows:
                values = [normalize_text(cell.text) for cell in row.cells]
                if any(values):
                    rows.append(" | ".join(values))
            if rows:
                table_header = rows[0] if len(rows) > 1 else None
                body = rows[1:] if table_header else rows
                result.units.append(
                    ParsedUnit(
                        text="\n".join(body),
                        location=f"表格 {table_index}",
                        unit_type="table",
                        heading_path=tuple(
                            value for value in heading_stack if value
                        ),
                        table_header=table_header,
                    )
                )
        _ensure_unit_limit(result.units)

    if not result.units:
        raise ValueError("Word 文件未提取到可检索文本")
    return result


def _parse_pptx(path: Path) -> ParseResult:
    presentation = Presentation(str(path))
    result = ParseResult()
    for slide_index, slide in enumerate(presentation.slides, start=1):
        parts: list[str] = []
        title_shape = slide.shapes.title
        slide_title = (
            normalize_text(title_shape.text)
            if title_shape is not None and getattr(title_shape, "has_text_frame", False)
            else ""
        )
        heading_path = (slide_title,) if slide_title else ()
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False):
                text = normalize_text(shape.text)
                if text:
                    parts.append(text)
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    values = [normalize_text(cell.text) for cell in row.cells]
                    if any(values):
                        parts.append(" | ".join(values))
        if parts:
            result.units.append(
                ParsedUnit(
                    text="\n".join(parts),
                    location=f"第 {slide_index} 页幻灯片",
                    unit_type="slide",
                    heading_path=heading_path,
                    slide_number=slide_index,
                )
            )
        elif slide.has_notes_slide:
            notes = normalize_text(slide.notes_slide.notes_text_frame.text)
            if notes:
                result.units.append(
                    ParsedUnit(
                        text=notes,
                        location=f"第 {slide_index} 页演讲者备注",
                        unit_type="slide_notes",
                        heading_path=heading_path,
                        slide_number=slide_index,
                    )
                )
        _ensure_unit_limit(result.units)

    if not result.units:
        raise ValueError("PPT 文件未提取到可检索文本")
    return result


def _row_text(values: Iterable[object]) -> str:
    parts = []
    for value in values:
        if value is None:
            continue
        text = normalize_text(str(value))
        if text:
            parts.append(text)
    return " | ".join(parts)


def _append_tabular_unit(
    result: ParseResult,
    *,
    rows: list[str],
    header: str | None,
    location: str,
    heading_path: tuple[str, ...],
    sheet_name: str | None = None,
) -> None:
    if rows:
        text = "\n".join(rows)
        table_header = header
    elif header:
        text = header
        table_header = None
    else:
        return
    result.units.append(
        ParsedUnit(
            text=text,
            location=location,
            unit_type="row_block",
            heading_path=heading_path,
            sheet_name=sheet_name,
            table_header=table_header,
        )
    )


def _parse_xlsx(path: Path) -> ParseResult:
    workbook = load_workbook(str(path), read_only=True, data_only=True)
    result = ParseResult()
    try:
        for sheet in workbook.worksheets:
            buffer: list[str] = []
            block_start: int | None = None
            header_row: int | None = None
            header_text: str | None = None
            for row_index, row in enumerate(sheet.iter_rows(values_only=True), start=1):
                text = _row_text(row)
                if not text:
                    continue
                rendered = f"第 {row_index} 行：{text}"
                if header_text is None:
                    header_row = row_index
                    header_text = rendered
                    continue
                buffer.append(rendered)
                if block_start is None:
                    block_start = row_index
                if len(buffer) >= 30:
                    _append_tabular_unit(
                        result,
                        rows=buffer,
                        header=header_text,
                        location=(
                            f"工作表 {sheet.title} 第 "
                            f"{header_row}、{block_start}-{row_index} 行"
                        ),
                        heading_path=(sheet.title,),
                        sheet_name=sheet.title,
                    )
                    buffer = []
                    block_start = None
                _ensure_unit_limit(result.units)
            if buffer or header_text:
                end_row = block_start + len(buffer) - 1 if buffer and block_start else header_row
                row_label = (
                    f"{header_row}、{block_start}-{end_row}"
                    if buffer and header_row is not None
                    else str(header_row)
                )
                _append_tabular_unit(
                    result,
                    rows=buffer,
                    header=header_text,
                    location=f"工作表 {sheet.title} 第 {row_label} 行",
                    heading_path=(sheet.title,),
                    sheet_name=sheet.title,
                )
    finally:
        workbook.close()

    if not result.units:
        raise ValueError("Excel 文件未提取到非空单元格")
    return result


def _decode_text(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("无法识别文本编码")


def _parse_csv(path: Path) -> ParseResult:
    text = _decode_text(path)
    rows = list(csv.reader(text.splitlines()))
    result = ParseResult()
    buffer: list[str] = []
    block_start: int | None = None
    header_row: int | None = None
    header_text: str | None = None
    for row_index, row in enumerate(rows, start=1):
        rendered = " | ".join(normalize_text(cell) for cell in row if normalize_text(cell))
        if not rendered:
            continue
        line = f"第 {row_index} 行：{rendered}"
        if header_text is None:
            header_row = row_index
            header_text = line
            continue
        buffer.append(line)
        if block_start is None:
            block_start = row_index
        if len(buffer) >= 30:
            _append_tabular_unit(
                result,
                rows=buffer,
                header=header_text,
                location=f"第 {header_row}、{block_start}-{row_index} 行",
                heading_path=(),
            )
            buffer = []
            block_start = None
        _ensure_unit_limit(result.units)
    if buffer or header_text:
        end_row = block_start + len(buffer) - 1 if buffer and block_start else header_row
        row_label = (
            f"{header_row}、{block_start}-{end_row}"
            if buffer and header_row is not None
            else str(header_row)
        )
        _append_tabular_unit(
            result,
            rows=buffer,
            header=header_text,
            location=f"第 {row_label} 行",
            heading_path=(),
        )
    if not result.units:
        raise ValueError("CSV 文件没有可读取内容")
    return result


def _parse_text(path: Path, ext: str) -> ParseResult:
    text = normalize_text(_decode_text(path))
    if not text:
        raise ValueError("文本文件为空")
    return ParseResult(
        units=[
            ParsedUnit(
                text=text,
                location="全文",
                unit_type="markdown" if ext == ".md" else "text",
            )
        ]
    )


def _parse_image(path: Path, ocr_func: OcrFunction | None) -> ParseResult:
    if not ocr_func:
        raise ValueError("图片需要 OCR，但当前未启用 OCR")
    try:
        with Image.open(path) as image:
            width, height = image.size
            if width > MAX_IMAGE_DIMENSION or height > MAX_IMAGE_DIMENSION:
                raise ValueError(f"图片尺寸 {width}×{height} 超过 20000 像素上限")
            image.load()
            normalized = image.convert("RGB")
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("图片损坏或格式无法识别") from exc

    with tempfile.NamedTemporaryFile(
        suffix=".png",
        delete=False,
        dir=path.parent,
    ) as temporary:
        temporary_path = Path(temporary.name)
    try:
        normalized.save(temporary_path, format="PNG")
        text = normalize_text(ocr_func(temporary_path))
    finally:
        temporary_path.unlink(missing_ok=True)
    if not text:
        raise ValueError("图片 OCR 未识别出文字")
    return ParseResult(
        units=[ParsedUnit(text=text, location="图片全文（OCR）", unit_type="image")],
        warnings=["内容由 OCR 识别，可能存在少量字符误差"],
    )


def parse_file(
    path: Path,
    ext: str,
    *,
    ocr_func: OcrFunction | None = None,
    max_ocr_pages: int = 300,
) -> ParseResult:
    ext = ext.lower()
    if ext == ".pdf":
        return _parse_pdf(path, ocr_func, max_ocr_pages)
    if ext == ".docx":
        return _parse_docx(path)
    if ext == ".pptx":
        return _parse_pptx(path)
    if ext == ".xlsx":
        return _parse_xlsx(path)
    if ext == ".csv":
        return _parse_csv(path)
    if ext in {".txt", ".md"}:
        return _parse_text(path, ext)
    if ext in {".png", ".jpg", ".jpeg", ".webp"}:
        return _parse_image(path, ocr_func)
    raise ValueError(f"暂不支持 {ext} 格式")

