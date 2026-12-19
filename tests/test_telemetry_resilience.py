"""回归测试：监控埋点表缺失时，问答主链路仍应正常工作。

背景（2026-12-19）：生产 supabase 库缺少 V1.2 新增的 5 张表
（qa_queries / qa_events / message_feedback / badcase_queue / prompt_registry），
导致 record_qa_query 抛异常，流式问答被前端误判为"回答生成失败"并删除答案。

本测试模拟"新表不存在"的环境，确保埋点失败不再拖垮核心问答。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


NEW_TABLES = (
    "message_feedback",
    "qa_queries",
    "qa_events",
    "badcase_queue",
    "prompt_registry",
)


def _settings(tmp: Path) -> Settings:
    d = tmp / "data"
    return Settings(
        app_name="知汇 Test",
        app_env="test",
        host="127.0.0.1",
        port=8000,
        data_dir=d,
        db_path=d / "test.db",
        database_url="",
        s3_bucket="",
        s3_endpoint_url="",
        s3_region="auto",
        s3_access_key_id="",
        s3_secret_access_key="",
        upload_dir=d / "uploads",
        cookie_secure=False,
        cookie_samesite="lax",
        cors_allow_origins=(),
        session_ttl_hours=1,
        llm_base_url="http://127.0.0.1:9/v1",
        llm_api_key="",
        llm_model="",
        llm_timeout_seconds=1,
        ocr_backend="windows",
        ocr_language="",
        ocr_timeout_seconds=60,
        ocr_max_pages=20,
        seven_zip_path="",
        embedding_base_url="",
        embedding_api_key="",
        embedding_model="",
        embedding_timeout_seconds=1,
        collab_enabled=False,
        collab_port=8090,
        collab_ws_url="",
        collab_transport="websocket",
        collab_secret="test-secret",
        app_public_url="http://testserver",
        require_email_verification=False,
        smtp_host="",
        smtp_port=587,
        smtp_username="",
        smtp_password="",
        smtp_from="",
        smtp_use_tls=True,
        sms_webhook_url="",
        sms_api_key="",
        phone_code_ttl_seconds=300,
        trusted_proxy_headers=False,
        max_upload_bytes=100 * 1024 * 1024,
        model_encryption_key="test-model-encryption-key",
        embedding_backend="hash",
    )


def _drop_new_tables(db_path: Path) -> None:
    conn = sqlite3.connect(db_path)
    try:
        for table in NEW_TABLES:
            conn.execute(f"DROP TABLE IF EXISTS {table}")
        conn.commit()
    finally:
        conn.close()


def _upload_and_get_kb(client: TestClient) -> str:
    resp = client.post(
        "/api/auth/register",
        json={"email": "owner@example.com", "password": "password123"},
    )
    assert resp.status_code == 201, resp.text
    kb = client.get("/api/knowledge-bases").json()["items"][0]
    content = "项目代号：星河。\n项目发布日期是 2027 年 3 月 15 日。\n负责人是林晓。"
    up = client.post(
        f"/api/knowledge-bases/{kb['id']}/documents",
        files={"file": ("项目说明.txt", content.encode("utf-8"), "text/plain")},
    )
    assert up.status_code == 202, up.text
    job_id = up.json()["job_id"]
    import time

    for _ in range(50):
        job = client.get(f"/api/jobs/{job_id}").json()
        if job.get("status") in ("succeeded", "failed"):
            break
        time.sleep(0.1)
    return kb["id"]


def test_ask_non_stream_ok_without_telemetry_tables(tmp_path: Path) -> None:
    """非流式 ask：新表缺失仍应返回正常答案（不 500）。"""
    settings = _settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        kb_id = _upload_and_get_kb(client)
        _drop_new_tables(settings.db_path)

        resp = client.post(
            f"/api/knowledge-bases/{kb_id}/ask",
            json={"question": "项目什么时候发布？", "top_k": 5},
        )
        assert resp.status_code == 200, resp.text
        result = resp.json()
        assert result["generated_by"] == "local_extractive"
        assert "2027 年 3 月 15 日" in result["answer"]


def test_ask_stream_ok_without_telemetry_tables(tmp_path: Path) -> None:
    """流式问答：新表缺失仍应发出 completed（而非 error），答案不被前端吞掉。"""
    settings = _settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        kb_id = _upload_and_get_kb(client)
        _drop_new_tables(settings.db_path)

        conv = client.post(
            f"/api/knowledge-bases/{kb_id}/conversations", json={"title": "t"}
        ).json()
        resp = client.post(
            f"/api/conversations/{conv['id']}/messages/stream",
            json={"question": "项目什么时候发布？", "top_k": 5},
        )
        assert resp.status_code == 200, resp.text
        body = resp.text
        assert "event: error" not in body, body
        assert "event: completed" in body, body
        assert "2027 年 3 月 15 日" in body
