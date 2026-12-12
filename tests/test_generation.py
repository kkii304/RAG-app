from __future__ import annotations

from dataclasses import replace

from app.answering import (
    _apply_query_coverage,
    build_local_answer,
    select_used_citations,
)
from app.context_builder import select_generation_history
from app.llm import build_payload


def test_generation_history_uses_latest_messages_within_budget(settings):
    history_settings = replace(
        settings,
        generation_history_messages=2,
        generation_history_max_chars=20,
    )
    history = [
        {"role": "user", "content": "很早以前的消息"},
        {"role": "user", "content": "最近的问题"},
        {"role": "assistant", "content": "最近的回答"},
    ]

    selected = select_generation_history(history, history_settings)

    assert selected == [
        {"role": "user", "content": "最近的问题"},
        {"role": "assistant", "content": "最近的回答"},
    ]


def test_prompt_contains_budgeted_conversation_history(settings):
    payload = build_payload(
        settings,
        question="它什么时候发布？",
        evidence=[
            {
                "document_name": "项目.md",
                "location": "全文",
                "text": "项目发布日期。",
            }
        ],
        history=[
            {"role": "user", "content": "我们在讨论星河项目。"},
            {"role": "assistant", "content": "星河项目正在测试。"},
        ],
    )

    user_content = payload["messages"][1]["content"]
    assert "<conversation>" in user_content
    assert "我们在讨论星河项目" in user_content
    assert "<evidence>" in user_content


def test_invalid_or_unsent_citations_are_removed():
    citations = [
        {
            "id": "S1",
            "document_id": "d1",
            "document_name": "资料.md",
            "location": "全文",
            "text": "证据一。",
        },
        {
            "id": "S2",
            "document_id": "d2",
            "document_name": "资料.md",
            "location": "全文",
            "text": "证据二。",
        },
    ]
    evidence = [
        {"text": "证据一。"},
        {"text": "证据二。"},
    ]

    answer, used, info = select_used_citations(
        "结论一 [S1]，错误引用 [S2] [S99]。",
        citations,
        evidence,
        allowed_source_ids={"S1"},
    )

    assert "[S1]" in answer
    assert "[S2]" not in answer
    assert "[S99]" not in answer
    assert [citation["id"] for citation in used] == ["S1"]
    assert info["invalid_ids"] == ["S2", "S99"]


def test_local_extractive_answer_uses_up_to_five_distinct_chunks():
    evidence = [
        {
            "document_id": "d1",
            "document_name": "资料一.md",
            "text": f"证据 {index}",
            "parent_text": (
                "重复父章节"
                if index in {0, 1}
                else f"父章节 {index}"
            ),
        }
        for index in range(7)
    ]

    answer = build_local_answer(evidence)

    assert "[S1]" in answer
    assert "[S2]" not in answer
    assert "[S3]" in answer
    assert "[S5]" in answer
    assert "[S6]" in answer
    assert "[S7]" not in answer


def test_query_coverage_keeps_one_result_for_each_subquery():
    candidates = [
        {"id": "main", "score": 0.9},
        {"id": "second", "score": 0.8},
        {"id": "coverage", "score": 0.1},
    ]

    selected = _apply_query_coverage(
        candidates,
        ["coverage", "main"],
        top_k=2,
    )

    assert {item["id"] for item in selected} == {"coverage", "main"}
