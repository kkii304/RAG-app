from __future__ import annotations

import json

from app.embeddings import cosine_similarity, local_embedding
from app.retrieval import (
    bm25_search,
    build_prf_query,
    build_retrieval_index,
    clear_retrieval_index_cache,
    get_retrieval_index,
    hybrid_search,
    tokenize,
)


def test_chinese_bigram_tokenization():
    tokens = tokenize("项目发布日期是什么")
    assert "项目" in tokens
    assert "发布" in tokens
    assert "日期" in tokens


def test_bm25_ranks_matching_chunk_first():
    chunks = [
        {
            "id": "1",
            "document_id": "d1",
            "document_name": "课程.txt",
            "text": "这节课介绍学习方法。",
            "location": "全文",
            "search_tokens": '["学习", "方法"]',
        },
        {
            "id": "2",
            "document_id": "d2",
            "document_name": "制度.txt",
            "text": "差旅报销标准为每天三百元。",
            "location": "第 1 条",
            "search_tokens": '["差旅", "报销", "标准"]',
        },
    ]
    results = bm25_search(chunks, "差旅报销标准是多少", top_k=2)
    assert results
    assert results[0]["id"] == "2"


def test_local_embedding_is_normalized_and_deterministic():
    first = local_embedding("差旅报销标准")
    second = local_embedding("差旅报销标准")
    assert first == second
    assert abs(sum(value * value for value in first) - 1.0) < 1e-9
    assert cosine_similarity(first, second) > 0.999


def test_hybrid_search_can_rank_with_vector_signal():
    chunks = [
        {
            "id": "vector",
            "document_id": "d1",
            "document_name": "资料一.txt",
            "text": "完全不同的文字内容",
            "location": "全文",
            "search_tokens": "[]",
            "embedding": json.dumps([1.0, 0.0]),
            "embedding_source": "local_hash_v1",
        },
        {
            "id": "other",
            "document_id": "d2",
            "document_name": "资料二.txt",
            "text": "另一个段落",
            "location": "全文",
            "search_tokens": "[]",
            "embedding": json.dumps([0.0, 1.0]),
            "embedding_source": "local_hash_v1",
        },
    ]
    results = hybrid_search(
        chunks,
        "没有词面命中的问题",
        query_embedding=[1.0, 0.0],
        query_source="local_hash_v1",
        top_k=2,
    )
    assert results[0]["id"] == "vector"
    assert results[0]["vector_rank"] == 1


def test_hybrid_rrf_keeps_dense_only_semantic_result():
    chunks = [
        {
            "id": "lexical",
            "document_id": "d1",
            "document_name": "差旅制度.md",
            "text": "差旅报销标准。",
            "location": "全文",
            "search_tokens": json.dumps(["差旅", "报销", "标准"]),
            "embedding": json.dumps([0.0, 1.0]),
            "embedding_source": "local_hash_v1",
        },
        {
            "id": "semantic",
            "document_id": "d2",
            "document_name": "到账说明.md",
            "text": "审批后三个工作日到账。",
            "location": "全文",
            "search_tokens": json.dumps(["审批", "工作日", "到账"]),
            "embedding": json.dumps([1.0, 0.0]),
            "embedding_source": "local_hash_v1",
        },
    ]

    results = hybrid_search(
        chunks,
        "差旅报销",
        query_embedding=[1.0, 0.0],
        query_source="local_hash_v1",
        top_k=2,
    )

    semantic = next(item for item in results if item["id"] == "semantic")
    assert semantic["vector_rank"] == 1
    assert semantic["term_coverage"] == 0
    assert semantic["score"] > 0


def test_retrieval_index_is_cached_for_multiple_queries():
    chunks = [
        {
            "id": "one",
            "document_id": "d1",
            "document_name": "资料.md",
            "text": "项目发布计划。",
            "location": "全文",
            "search_tokens": json.dumps(["项目", "发布"]),
            "embedding": json.dumps([1.0, 0.0]),
            "embedding_source": "local_hash_v1",
        }
    ]
    clear_retrieval_index_cache()

    first = get_retrieval_index(chunks)
    second = get_retrieval_index(chunks)

    assert first is second


def test_large_retrieval_index_uses_usearch_ann(monkeypatch):
    chunks = [
        {
            "id": str(index),
            "document_id": f"d{index}",
            "document_name": f"资料{index}.md",
            "text": f"第 {index} 条资料。",
            "location": "全文",
            "search_tokens": "[]",
            "embedding": json.dumps(
                [1.0, float(index)] if index == 0 else [0.0, 1.0]
            ),
            "embedding_source": "local_hash_v1",
        }
        for index in range(3)
    ]
    monkeypatch.setattr("app.retrieval.ANN_MIN_CHUNKS", 1)

    index = build_retrieval_index(chunks)

    assert index.dense_backends["local_hash_v1"] == "usearch_hnsw"


def test_prf_uses_terms_from_top_seed_chunks():
    chunks = [
        {
            "id": "budget",
            "document_id": "d1",
            "document_name": "预算.md",
            "text": "OCR 和模型调用预算。",
            "location": "全文",
            "search_tokens": json.dumps(["OCR", "模型", "调用", "预算"]),
            "embedding": json.dumps([1.0, 0.0]),
            "embedding_source": "local_hash_v1",
        },
        {
            "id": "other",
            "document_id": "d2",
            "document_name": "资料.md",
            "text": "其他内容。",
            "location": "全文",
            "search_tokens": json.dumps(["其他", "内容"]),
            "embedding": json.dumps([0.0, 1.0]),
            "embedding_source": "local_hash_v1",
        },
    ]

    query = build_prf_query(
        chunks,
        [chunks[0]],
        "2027 年产品总预算是多少？",
        max_terms=4,
    )

    assert query is not None
    assert "OCR" in query


def test_rag_acronym_survives_generic_question_wording():
    chunks = [
        {
            "id": "rag",
            "document_id": "d1",
            "document_name": "RAG 知识库方案.md",
            "text": "RAG 使用向量检索召回资料，再把证据交给大模型生成回答。",
            "location": "第 1 段",
            "search_tokens": json.dumps(["rag", "向量", "检索", "大模型"]),
            "embedding": json.dumps(local_embedding("RAG 向量检索 大模型")),
            "embedding_source": "local_hash_v1",
        },
        {
            "id": "unrelated",
            "document_id": "d2",
            "document_name": "行政问题汇总.txt",
            "text": "办公室网络和门禁问题的处理流程。",
            "location": "全文",
            "search_tokens": json.dumps(["办公", "网络", "门禁", "问题", "流程"]),
            "embedding": json.dumps(local_embedding("办公室网络门禁问题")),
            "embedding_source": "local_hash_v1",
        },
    ]
    results = hybrid_search(chunks, "与RAG有关的问题", top_k=2)
    assert results[0]["id"] == "rag"
    assert results[0]["term_coverage"] > 0

