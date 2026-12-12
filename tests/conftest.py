from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    data_dir = tmp_path / "data"
    return Settings(
        app_name="知汇 Test",
        app_env="test",
        host="127.0.0.1",
        port=8000,
        data_dir=data_dir,
        db_path=data_dir / "test.db",
        database_url="",
        s3_bucket="",
        s3_endpoint_url="",
        s3_region="auto",
        s3_access_key_id="",
        s3_secret_access_key="",
        upload_dir=data_dir / "uploads",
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


@pytest.fixture
def client(settings: Settings) -> TestClient:
    with TestClient(create_app(settings)) as test_client:
        yield test_client


@pytest.fixture
def registered_client(client: TestClient) -> TestClient:
    response = client.post(
        "/api/auth/register",
        json={"email": "owner@example.com", "password": "password123"},
    )
    assert response.status_code == 201
    return client


@pytest.fixture
def default_kb(registered_client: TestClient) -> dict:
    response = registered_client.get("/api/knowledge-bases")
    assert response.status_code == 200
    return response.json()["items"][0]

