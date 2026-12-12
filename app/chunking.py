from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

from langchain_text_splitters import (
    MarkdownHeaderTextSplitter,
    RecursiveCharacterTextSplitter,
)

from .parsing import ParseResult, ParsedUnit


CHUNK_STRATEGY = "recursive_v3"
PARENT_CONTEXT_SIZE = 2_400
CHUNK_SEPARATORS = [
    "\n\n",
    "\n",
    "。",
    "！",
    "？",
    "；",
    "，",
    ". ",
    "! ",
    "? ",
    "; ",
    " ",
    "",
]
MARKDOWN_HEADERS = [
    ("#", "h1"),
    ("##", "h2"),
    ("###", "h3"),
    ("####", "h4"),
    ("#####", "h5"),
    ("######", "h6"),
]


@dataclass(frozen=True)
class ChunkConfig:
    strategy: str = CHUNK_STRATEGY
    chunk_size: int = 700
    chunk_overlap: int = 100

    def __post_init__(self) -> None:
        if self.strategy != CHUNK_STRATEGY:
            raise ValueError(f"不支持的 chunk 策略：{self.strategy}")
        if self.chunk_size < 50:
            raise ValueError("CHUNK_SIZE 不能小于 50")
        if self.chunk_overlap < 0:
            raise ValueError("CHUNK_OVERLAP 不能小于 0")
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("CHUNK_OVERLAP 必须小于 CHUNK_SIZE")

    @property
    def config_hash(self) -> str:
        payload = json.dumps(
            {
                "strategy": self.strategy,
                "chunk_size": self.chunk_size,
                "chunk_overlap": self.chunk_overlap,
                "separators": CHUNK_SEPARATORS,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


@dataclass
class _Section:
    text: str = ""
    units: list[tuple[int, int, ParsedUnit]] = field(default_factory=list)
    heading_path: tuple[str, ...] = ()
    category: str = "content"
    table_header: str | None = None

    @property
    def first_unit(self) -> ParsedUnit | None:
        return self.units[0][2] if self.units else None


def _markdown_units(result: ParseResult) -> list[ParsedUnit]:
    if len(result.units) != 1 or result.units[0].unit_type != "markdown":
        return result.units

    splitter = MarkdownHeaderTextSplitter(
        headers_to_split_on=MARKDOWN_HEADERS,
        strip_headers=False,
    )
    documents = splitter.split_text(result.units[0].text)
    units: list[ParsedUnit] = []
    for document in documents:
        text = document.page_content.strip()
        if not text:
            continue
        heading_path = tuple(
            str(document.metadata[key]).strip()
            for _, key in MARKDOWN_HEADERS
            if document.metadata.get(key)
        )
        location = " > ".join(heading_path) if heading_path else "全文"
        units.append(
            ParsedUnit(
                text=text,
                location=location,
                unit_type="markdown_section",
                heading_path=heading_path,
            )
        )
    return units or result.units


def _group_category(unit: ParsedUnit) -> str:
    if unit.unit_type == "table":
        return f"table:{unit.location}"
    if unit.unit_type == "markdown_section":
        return f"markdown:{unit.location}"
    return "content"


def _group_key(unit: ParsedUnit) -> tuple[Any, ...]:
    return (
        unit.page_number,
        unit.slide_number,
        unit.sheet_name,
        unit.heading_path,
        _group_category(unit),
    )


def _build_sections(units: list[ParsedUnit]) -> list[_Section]:
    sections: list[_Section] = []
    current: _Section | None = None
    current_key: tuple[Any, ...] | None = None

    for unit in units:
        key = _group_key(unit)
        if current is None or key != current_key:
            current = _Section(
                heading_path=unit.heading_path,
                category=_group_category(unit),
                table_header=unit.table_header,
            )
            sections.append(current)
            current_key = key

        separator = "\n\n" if current.text else ""
        start = len(current.text) + len(separator)
        current.text += separator + unit.text
        current.units.append((start, start + len(unit.text), unit))

    return sections


def _paragraph_range(locations: list[str]) -> str | None:
    matches = [re.fullmatch(r"段落\s+(\d+)", value) for value in locations]
    if not matches or any(match is None for match in matches):
        return None
    numbers = [int(match.group(1)) for match in matches if match is not None]
    first, last = min(numbers), max(numbers)
    return f"段落 {first}" if first == last else f"段落 {first}-{last}"


def _sheet_row_range(locations: list[str]) -> str | None:
    parsed: list[tuple[str, int, int, int | None]] = []
    for value in locations:
        match = re.fullmatch(
            r"(工作表\s+.+?\s+第\s+)(\d+)(?:、(\d+)-(\d+))?(\s+行)",
            value,
        )
        if match is None:
            return None
        header = int(match.group(2))
        start = int(match.group(3) or header)
        end = int(match.group(4) or start)
        parsed.append((match.group(1), header, start, end))
    if not parsed or len({prefix for prefix, _, _, _ in parsed}) != 1:
        return None
    prefix = parsed[0][0]
    headers = {header for _, header, _, _ in parsed}
    data_start = min(start for _, _, start, _ in parsed)
    last = max(end for _, _, _, end in parsed)
    if len(headers) == 1 and data_start != next(iter(headers)):
        return f"{prefix}{next(iter(headers))}、{data_start}-{last} 行"
    return f"{prefix}{min(headers)}-{last} 行"


def _csv_row_range(locations: list[str]) -> str | None:
    parsed: list[tuple[int, int, int]] = []
    for value in locations:
        match = re.fullmatch(r"第\s+(\d+)(?:、(\d+)-(\d+))?\s+行", value)
        if match is None:
            return None
        header = int(match.group(1))
        start = int(match.group(2) or header)
        end = int(match.group(3) or start)
        parsed.append((header, start, end))
    if not parsed:
        return None
    headers = {header for header, _, _ in parsed}
    data_start = min(start for _, start, _ in parsed)
    last = max(end for _, _, end in parsed)
    if len(headers) == 1 and data_start != next(iter(headers)):
        return f"第 {next(iter(headers))}、{data_start}-{last} 行"
    return f"第 {min(headers)}-{last} 行"


def _merge_locations(units: list[ParsedUnit]) -> str:
    locations = list(dict.fromkeys(unit.location for unit in units if unit.location))
    if not locations:
        return "全文"
    if len(locations) == 1:
        return locations[0]
    return (
        _paragraph_range(locations)
        or _sheet_row_range(locations)
        or _csv_row_range(locations)
        or f"{locations[0]} 至 {locations[-1]}"
    )


def _units_for_span(
    section: _Section,
    start: int,
    end: int,
) -> list[ParsedUnit]:
    selected = [
        unit
        for unit_start, unit_end, unit in section.units
        if unit_end > start and unit_start < end
    ]
    if selected:
        return selected
    if not section.units:
        return []
    nearest = min(
        section.units,
        key=lambda value: min(abs(value[0] - start), abs(value[1] - end)),
    )
    return [nearest[2]]


def _embedding_text(
    *,
    document_name: str,
    heading_path: tuple[str, ...],
    location: str,
    text: str,
) -> str:
    parts = [
        document_name.strip(),
        f"章节：{' > '.join(heading_path)}" if heading_path else "",
        f"位置：{location}" if location else "",
        text,
    ]
    return "\n".join(part for part in parts if part)


def _parent_context(
    section: _Section,
    *,
    start: int,
    end: int,
) -> str:
    header = section.table_header or ""
    if len(section.text) <= PARENT_CONTEXT_SIZE:
        return "\n".join(part for part in (header, section.text) if part)
    center = (start + end) // 2
    left = max(0, center - PARENT_CONTEXT_SIZE // 2)
    right = min(len(section.text), left + PARENT_CONTEXT_SIZE)
    left = max(0, right - PARENT_CONTEXT_SIZE)
    return "\n".join(
        part for part in (header, section.text[left:right].strip()) if part
    )


def _split_section(
    section: _Section,
    *,
    document_name: str,
    config: ChunkConfig,
) -> list[ParsedUnit]:
    table_header = section.table_header or ""
    is_table = (
        section.category.startswith("table:")
        or bool(table_header)
        or (
            section.first_unit is not None
            and section.first_unit.unit_type == "row_block"
        )
    )
    body_size = max(50, config.chunk_size - len(table_header) - (1 if table_header else 0))
    body_overlap = min(config.chunk_overlap, body_size - 1)
    splitter = RecursiveCharacterTextSplitter(
        separators=CHUNK_SEPARATORS,
        keep_separator="end",
        is_separator_regex=False,
        strip_whitespace=True,
        chunk_size=body_size,
        chunk_overlap=body_overlap,
        length_function=len,
        add_start_index=True,
    )
    documents = splitter.create_documents([section.text]) if section.text else []
    chunks: list[ParsedUnit] = []
    if table_header and not documents:
        documents = splitter.create_documents([table_header])
        documents[0].metadata["start_index"] = 0
    for document in documents:
        body = document.page_content.strip()
        if not body:
            continue
        text = f"{table_header}\n{body}" if table_header and body != table_header else body
        start = int(document.metadata.get("start_index", 0))
        end = start + len(document.page_content)
        covered_units = _units_for_span(section, start, end)
        first = covered_units[0] if covered_units else section.first_unit
        if first is None:
            continue
        heading_path = section.heading_path or first.heading_path
        location = _merge_locations(covered_units)
        chunks.append(
            ParsedUnit(
                text=text,
                location=location,
                unit_type=(
                    "table_chunk"
                    if is_table
                    else "chunk"
                ),
                heading_path=heading_path,
                page_number=first.page_number,
                slide_number=first.slide_number,
                sheet_name=first.sheet_name,
                table_header=section.table_header,
                parent_text=_parent_context(section, start=start, end=end),
                embedding_text=_embedding_text(
                    document_name=document_name,
                    heading_path=heading_path,
                    location=location,
                    text=text,
                ),
            )
        )
    return chunks


def chunk_units(
    result: ParseResult,
    *,
    document_name: str = "",
    ext: str = "",
    config: ChunkConfig | None = None,
) -> list[ParsedUnit]:
    resolved_config = config or ChunkConfig()
    units = (
        _markdown_units(result)
        if ext.lower() == ".md"
        else list(result.units)
    )
    sections = _build_sections(units)
    chunks: list[ParsedUnit] = []
    for section in sections:
        chunks.extend(
            _split_section(
                section,
                document_name=document_name,
                config=resolved_config,
            )
        )
    return chunks
