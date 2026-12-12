from __future__ import annotations

from dataclasses import replace

from app.reranking import rerank_results


def test_cross_encoder_rerank_orders_candidates(settings, monkeypatch):
    rerank_settings = replace(
        settings,
        retrieval_rerank_backend="cross_encoder",
        retrieval_rerank_model="test-reranker",
    )
    captured_pairs = []

    class FakeCrossEncoder:
        def predict(self, pairs, **kwargs):
            del kwargs
            captured_pairs.extend(pairs)
            return [
                0.9 if "正确" in passage else 0.1
                for _, passage in pairs
            ]

    monkeypatch.setattr(
        "app.reranking._load_cross_encoder",
        lambda model_name: FakeCrossEncoder(),
    )
    items = [
        {
            "id": "wrong",
            "document_name": "资料.md",
            "heading_path": "无关章节",
            "text": "无关内容",
        },
        {
            "id": "right",
            "document_name": "资料.md",
            "heading_path": "正确章节",
            "text": "正确内容",
        },
    ]

    results, warning = rerank_results(
        settings=rerank_settings,
        question="测试问题",
        items=items,
        top_k=1,
    )

    assert warning is None
    assert results[0]["id"] == "right"
    assert results[0]["rerank_score"] == 0.9
    assert "正确章节" in captured_pairs[1][1]


def test_cross_encoder_failure_falls_back_to_original_order(settings, monkeypatch):
    rerank_settings = replace(
        settings,
        retrieval_rerank_backend="cross_encoder",
        retrieval_rerank_model="test-reranker",
    )

    def fail(model_name):
        raise OSError(f"{model_name} unavailable")

    monkeypatch.setattr("app.reranking._load_cross_encoder", fail)
    items = [
        {"id": "first", "text": "第一"},
        {"id": "second", "text": "第二"},
    ]

    results, warning = rerank_results(
        settings=rerank_settings,
        question="测试问题",
        items=items,
        top_k=2,
    )

    assert [item["id"] for item in results] == ["first", "second"]
    assert "Cross-encoder 重排不可用" in warning
