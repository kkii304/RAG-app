from __future__ import annotations

from dataclasses import replace
import json

from app.answering import prepare_answer_context
from app.llm import LlmResult
from app.query_planning import QueryPlan, build_query_plan


def test_query_plan_uses_original_without_llm(settings):
    plan = build_query_plan(
        settings=settings,
        question="项目什么时候发布？",
        history=[{"role": "user", "content": "我们在讨论新版项目。"}],
    )

    assert plan.original_query == "项目什么时候发布？"
    assert plan.standalone_query == plan.original_query
    assert plan.queries == (plan.original_query,)
    assert plan.warning is None


def test_local_plan_resolves_pronoun_from_history(settings):
    plan = build_query_plan(
        settings=settings,
        question="它的住宿上限是多少？",
        history=[
            {"role": "user", "content": "2026 年一线城市差旅住宿标准是什么？"},
            {"role": "assistant", "content": "一线城市住宿标准为 650 元。"},
        ],
    )

    assert plan.method == "local"
    assert "2026 年一线城市差旅住宿标准" in plan.standalone_query
    assert "它的住宿上限是多少" in plan.standalone_query
    assert plan.original_query == "它的住宿上限是多少？"


def test_local_plan_decomposes_compound_question(settings):
    plan = build_query_plan(
        settings=settings,
        question="星河项目负责人和人工智能期末考试地点分别是什么？",
    )

    assert plan.method == "local"
    assert "星河项目负责人" in plan.expansions
    assert any("人工智能期末考试地点" in query for query in plan.expansions)


def test_local_plan_adds_domain_aliases(settings):
    plan = build_query_plan(
        settings=settings,
        question="星河项目负责人是谁？",
    )

    assert plan.method == "local"
    assert any("项目经理" in query for query in plan.expansions)


def test_query_plan_rewrites_and_expands_with_history(settings, monkeypatch):
    configured = replace(
        settings,
        llm_base_url="https://llm.example.com/v1",
        llm_model="planner",
        llm_api_key="secret",
        query_expansion_count=2,
    )
    captured = {}

    def fake_generate_chat(*, settings, messages, temperature, max_tokens):
        captured["messages"] = messages
        captured["temperature"] = temperature
        captured["max_tokens"] = max_tokens
        return LlmResult(
            answer=json.dumps(
                {
                    "standalone_query": "新版项目什么时候正式发布？",
                    "expansions": [
                        "新版项目上线时间",
                        "新版项目正式发布日期",
                        "新版项目什么时候正式发布？",
                        "多余扩展",
                    ],
                },
                ensure_ascii=False,
            ),
            model="planner",
        )

    monkeypatch.setattr("app.query_planning.generate_chat", fake_generate_chat)
    plan = build_query_plan(
        settings=configured,
        question="它什么时候发布？",
        history=[
            {"role": "user", "content": "我们在讨论新版项目。"},
            {"role": "assistant", "content": "新版项目正在测试。"},
        ],
    )

    assert plan.standalone_query == "新版项目什么时候正式发布？"
    assert plan.expansions == ("新版项目上线时间", "新版项目正式发布日期")
    assert plan.queries[0] == "它什么时候发布？"
    assert "新版项目" in captured["messages"][1]["content"]
    assert captured["temperature"] == 0.0
    assert captured["max_tokens"] == 320


def test_query_plan_falls_back_on_invalid_json(settings, monkeypatch):
    configured = replace(
        settings,
        llm_base_url="https://llm.example.com/v1",
        llm_model="planner",
        llm_api_key="secret",
    )
    monkeypatch.setattr(
        "app.query_planning.generate_chat",
        lambda **kwargs: LlmResult(answer="not json", model="planner"),
    )

    plan = build_query_plan(settings=configured, question="项目负责人是谁？")

    assert plan.queries[0] == "项目负责人是谁？"
    assert "本地查询规划" in plan.warning
    assert "查询改写失败" in plan.warning


def test_query_expansion_can_recover_lexically_different_evidence(
    settings,
    monkeypatch,
):
    chunks = [
        {
            "id": "travel",
            "document_id": "d1",
            "document_name": "差旅制度.md",
            "text": "差旅报销将在审批完成后三个工作日到账。",
            "location": "全文",
            "search_tokens": json.dumps(
                ["差旅", "报销", "审批", "工作日", "到账"]
            ),
            "embedding": "[]",
            "embedding_source": "local_hash_v1",
        }
    ]
    monkeypatch.setattr(
        "app.answering.build_query_plan",
        lambda **kwargs: QueryPlan(
            original_query="这个要等几天？",
            standalone_query="差旅报销到账需要等几天？",
            expansions=("差旅报销多久到账",),
        ),
    )

    context = prepare_answer_context(
        settings=settings,
        chunks=chunks,
        question="这个要等几天？",
        top_k=3,
    )

    assert context["evidence"][0]["id"] == "travel"
    assert context["query_plan"].standalone_query == "差旅报销到账需要等几天？"
    assert "差旅报销多久到账" in context["evidence"][0]["query_matches"]
