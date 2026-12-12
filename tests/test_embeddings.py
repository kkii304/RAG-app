from __future__ import annotations

from dataclasses import replace
import json

from app.answering import prepare_answer_context
from app.embeddings import (
    LOCAL_SOURCE,
    embed_texts,
    embedding_configured,
    embedding_model_label,
)


def test_local_bge_backend_uses_query_instruction(settings, monkeypatch):
    local_settings = replace(
        settings,
        embedding_backend="local",
        embedding_local_model="BAAI/bge-small-zh-v1.5",
        embedding_query_prefix="查询前缀：",
    )
    captured = {}

    class FakeModel:
        def encode(self, texts, **kwargs):
            captured["texts"] = texts
            captured["kwargs"] = kwargs
            return [[1.0, 0.0] for _ in texts]

    monkeypatch.setattr(
        "app.embeddings._load_local_model",
        lambda model_name, device: FakeModel(),
    )

    query_result = embed_texts(
        ["项目什么时候发布？"],
        local_settings,
        purpose="query",
    )
    document_result = embed_texts(
        ["项目计划正文。"],
        local_settings,
        purpose="document",
    )

    assert captured["texts"] == ["项目计划正文。"]
    assert query_result.source == document_result.source
    assert query_result.source.startswith("local:BAAI/bge-small-zh-v1.5:")
    assert captured["kwargs"]["normalize_embeddings"] is True

    embed_texts(
        ["需要改写的查询"],
        local_settings,
        purpose="query",
    )
    assert captured["texts"] == ["查询前缀：需要改写的查询"]


def test_local_bge_failure_falls_back_to_hash(settings, monkeypatch):
    local_settings = replace(
        settings,
        embedding_backend="local",
        embedding_local_model="BAAI/bge-small-zh-v1.5",
    )

    def fail(*args, **kwargs):
        raise OSError("model unavailable")

    monkeypatch.setattr("app.embeddings._load_local_model", fail)

    result = embed_texts(["测试文本"], local_settings)

    assert result.source == LOCAL_SOURCE
    assert "已降级为本地哈希向量" in result.warning


def test_embedding_configuration_reports_local_model(settings):
    local_settings = replace(
        settings,
        embedding_backend="local",
        embedding_local_model="BAAI/bge-small-zh-v1.5",
    )

    assert embedding_configured(local_settings) is True
    assert embedding_model_label(local_settings) == "BAAI/bge-small-zh-v1.5"


def test_old_embedding_source_is_reported_after_model_upgrade(
    settings,
    monkeypatch,
):
    local_settings = replace(
        settings,
        embedding_backend="local",
        embedding_local_model="BAAI/bge-small-zh-v1.5",
        query_rewrite_enabled=False,
    )

    class FakeModel:
        def encode(self, texts, **kwargs):
            return [[1.0, 0.0] for _ in texts]

    monkeypatch.setattr(
        "app.embeddings._load_local_model",
        lambda model_name, device: FakeModel(),
    )
    context = prepare_answer_context(
        settings=local_settings,
        chunks=[
            {
                "id": "old",
                "document_id": "d1",
                "document_name": "旧资料.md",
                "text": "项目发布日期。",
                "location": "全文",
                "search_tokens": json.dumps(["项目", "发布日期"]),
                "embedding": json.dumps([1.0, 0.0]),
                "embedding_source": "local_hash_v1",
            }
        ],
        question="项目什么时候发布？",
        top_k=3,
    )

    assert "旧 Embedding" in context["warning"]
