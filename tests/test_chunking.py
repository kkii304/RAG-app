from __future__ import annotations

from docx import Document
import pytest

from app.chunking import ChunkConfig, chunk_units
from app.parsing import ParseResult, ParsedUnit, parse_file


def test_docx_parser_tracks_heading_hierarchy(tmp_path):
    path = tmp_path / "structured.docx"
    document = Document()
    document.add_heading("项目计划", level=1)
    document.add_heading("预算", level=2)
    document.add_paragraph("项目预算为十二万元。")
    document.save(path)

    parsed = parse_file(path, ".docx")

    assert parsed.units[0].heading_path == ("项目计划",)
    assert parsed.units[1].heading_path == ("项目计划", "预算")
    assert parsed.units[2].heading_path == ("项目计划", "预算")
    assert parsed.units[2].location == "段落 3"


def test_short_paragraphs_merge_within_one_heading():
    result = ParseResult(
        units=[
            ParsedUnit(
                text="项目计划",
                location="段落 1",
                unit_type="heading",
                heading_path=("项目计划",),
            ),
            ParsedUnit(
                text="项目目标是建设知识库。",
                location="段落 2",
                unit_type="paragraph",
                heading_path=("项目计划",),
            ),
            ParsedUnit(
                text="项目预算为十二万元。",
                location="段落 3",
                unit_type="paragraph",
                heading_path=("项目计划",),
            ),
        ]
    )

    chunks = chunk_units(
        result,
        document_name="项目计划.docx",
        ext=".docx",
        config=ChunkConfig(chunk_size=200, chunk_overlap=20),
    )

    assert len(chunks) == 1
    assert chunks[0].location == "段落 1-3"
    assert chunks[0].heading_path == ("项目计划",)
    assert "项目预算为十二万元" in chunks[0].text
    assert "章节：项目计划" in chunks[0].embedding_text


def test_pdf_pages_are_not_merged():
    result = ParseResult(
        units=[
            ParsedUnit(
                text="第一页内容。",
                location="第 1 页",
                unit_type="page",
                page_number=1,
            ),
            ParsedUnit(
                text="第二页内容。",
                location="第 2 页",
                unit_type="page",
                page_number=2,
            ),
        ]
    )

    chunks = chunk_units(result, document_name="资料.pdf", ext=".pdf")

    assert [chunk.page_number for chunk in chunks] == [1, 2]
    assert [chunk.location for chunk in chunks] == ["第 1 页", "第 2 页"]


def test_table_is_not_merged_with_body_paragraph():
    result = ParseResult(
        units=[
            ParsedUnit(
                text="预算说明。",
                location="段落 1",
                unit_type="paragraph",
                heading_path=("预算",),
            ),
            ParsedUnit(
                text="项目 | 金额\n服务器 | 120000",
                location="表格 1",
                unit_type="table",
                heading_path=("预算",),
            ),
        ]
    )

    chunks = chunk_units(
        result,
        document_name="预算.docx",
        ext=".docx",
        config=ChunkConfig(chunk_size=300, chunk_overlap=30),
    )

    assert len(chunks) == 2
    assert chunks[1].unit_type == "table_chunk"
    assert "服务器 | 120000" in chunks[1].text
    assert "预算说明" not in chunks[1].text


def test_long_text_splits_at_sentence_boundaries_within_size_limit():
    text = "第一句话。第二句话！第三句话？第四句话；第五句话，第六句话。" * 12
    result = ParseResult(
        units=[ParsedUnit(text=text, location="全文", unit_type="text")]
    )

    chunks = chunk_units(
        result,
        document_name="说明.txt",
        ext=".txt",
        config=ChunkConfig(chunk_size=80, chunk_overlap=15),
    )

    assert len(chunks) > 1
    assert all(len(chunk.text) <= 80 for chunk in chunks)
    assert all(
        chunk.text[-1] in "。！？；，"
        for chunk in chunks
    )


def test_markdown_headings_become_structured_context():
    text = "# 第一章\n正文一。\n\n## 1.1 节\n正文二。"
    result = ParseResult(
        units=[ParsedUnit(text=text, location="全文", unit_type="markdown")]
    )

    chunks = chunk_units(
        result,
        document_name="手册.md",
        ext=".md",
        config=ChunkConfig(chunk_size=120, chunk_overlap=20),
    )

    assert [chunk.heading_path for chunk in chunks] == [
        ("第一章",),
        ("第一章", "1.1 节"),
    ]
    assert chunks[0].location == "第一章"
    assert chunks[1].location == "第一章 > 1.1 节"
    assert "章节：第一章 > 1.1 节" in chunks[1].embedding_text


def test_chunking_is_deterministic():
    result = ParseResult(
        units=[
            ParsedUnit(
                text="第一段。" * 40,
                location="全文",
                unit_type="text",
            )
        ]
    )
    config = ChunkConfig(chunk_size=100, chunk_overlap=20)

    first = chunk_units(result, document_name="a.txt", ext=".txt", config=config)
    second = chunk_units(result, document_name="a.txt", ext=".txt", config=config)

    assert [(chunk.text, chunk.location) for chunk in first] == [
        (chunk.text, chunk.location) for chunk in second
    ]


def test_chunk_config_rejects_invalid_overlap():
    with pytest.raises(ValueError):
        ChunkConfig(chunk_size=100, chunk_overlap=100)


def test_chunk_config_rejects_unknown_strategy():
    with pytest.raises(ValueError):
        ChunkConfig(strategy="legacy")
