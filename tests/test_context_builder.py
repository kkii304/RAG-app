from __future__ import annotations

from dataclasses import replace

from app.context_builder import build_llm_context
from app.llm import build_payload


def test_parent_context_is_expanded_deduplicated_and_bounded(settings):
    context_settings = replace(
        settings,
        context_expand_parent=True,
        context_max_chars=500,
        context_item_max_chars=300,
    )
    parent = "父章节上下文。" * 60
    evidence = [
        {
            "id": "one",
            "document_id": "doc-1",
            "document_name": "制度.md",
            "location": "章节 A",
            "text": "第一个命中片段。",
            "parent_text": parent,
        },
        {
            "id": "two",
            "document_id": "doc-1",
            "document_name": "制度.md",
            "location": "章节 A",
            "text": "同章节的第二个片段。",
            "parent_text": parent,
        },
        {
            "id": "three",
            "document_id": "doc-2",
            "document_name": "其他.md",
            "location": "全文",
            "text": "其他文档的片段。",
            "parent_text": "其他文档上下文。",
        },
    ]

    blocks, info = build_llm_context(evidence, context_settings)

    assert len(blocks) == 2
    assert blocks[0]["source_id"] == "S1"
    assert blocks[1]["source_id"] == "S3"
    assert blocks[0]["context_text"].startswith("父章节上下文")
    assert info["parent_expanded_count"] == 2
    assert info["total_chars"] <= 500


def test_prompt_uses_expanded_context_and_original_source_id(settings):
    payload = build_payload(
        settings,
        question="测试问题",
        evidence=[
            {
                "source_id": "S3",
                "document_name": "制度.md",
                "location": "章节 A",
                "text": "子片段原文。",
                "context_text": "扩展后的父章节上下文。",
            }
        ],
    )

    content = payload["messages"][1]["content"]
    assert 'id="S3"' in content
    assert "扩展后的父章节上下文" in content
    assert "子片段原文" not in content
